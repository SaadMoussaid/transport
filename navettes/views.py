from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone
from django.db.models import Count, Q, Avg
from django.views.decorators.http import require_POST
import json
import random
import math

from .models import Navette, Trajet, Arret, User, Notification, Horaire, TrajetArret
from .forms import NavetteForm, TrajetForm, ArretForm, HoraireForm, RegisterForm


def is_admin(user):
    return user.is_authenticated and user.is_admin()


# ─── AUTH ──────────────────────────────────────────────────────────────────────

def login_view(request):
    if request.user.is_authenticated:
        if request.user.role == 'parent':
            return redirect('parent_dashboard')
        return redirect('dashboard')
    if request.method == 'POST':
        username = request.POST['username']
        password = request.POST['password']
        user = authenticate(request, username=username, password=password)
        if user:
            if user.role == 'parent':
                profile = getattr(user, 'parent_profile', None)
                if not profile or not profile.verified:
                    messages.error(request, 'Votre compte parent doit être vérifié par un administrateur avant connexion.')
                    return render(request, 'registration/login.html')
            login(request, user)
            messages.success(request, f'Bienvenue, {user.get_full_name() or user.username} !')
            if user.role == 'parent':
                return redirect('parent_dashboard')
            return redirect('dashboard')
        messages.error(request, 'Identifiants incorrects.')
    return render(request, 'registration/login.html')


def register_view(request):
    if request.user.is_authenticated:
        if request.user.role == 'parent':
            return redirect('parent_dashboard')
        return redirect('dashboard')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, 'Compte créé avec succès !')
        return redirect('dashboard')
    return render(request, 'registration/register.html', {'form': form})


def logout_view(request):
    logout(request)
    return redirect('login')


# ─── DASHBOARD ─────────────────────────────────────────────────────────────────

@login_required
def dashboard(request):
    navettes = Navette.objects.select_related('trajet', 'conducteur').all()
    stats = {
        'total_navettes': navettes.count(),
        'en_service': navettes.filter(statut='en_service').count(),
        'hors_service': navettes.filter(statut='hors_service').count(),
        'maintenance': navettes.filter(statut='maintenance').count(),
        'total_trajets': Trajet.objects.filter(actif=True).count(),
        'total_arrets': Arret.objects.filter(actif=True).count(),
    }
    notifications = Notification.objects.filter(lu=False).order_by('-created_at')[:5]
    horaires_today = Horaire.objects.filter(actif=True).select_related('trajet', 'navette')[:10]
    return render(request, 'navettes/dashboard.html', {
        'navettes': navettes,
        'stats': stats,
        'notifications': notifications,
        'horaires': horaires_today,
    })


# ─── SUIVI EN TEMPS RÉEL ───────────────────────────────────────────────────────

@login_required
def carte(request):
    navettes = Navette.objects.filter(
        statut='en_service'
    ).select_related('trajet').all()
    trajets = Trajet.objects.filter(actif=True).prefetch_related('arrets').all()
    return render(request, 'navettes/carte.html', {
        'navettes': navettes,
        'trajets': trajets,
    })


@login_required
def api_positions(request):
    """API JSON pour positions en temps réel (polling)."""
    navettes = Navette.objects.filter(statut='en_service').values(
        'id', 'immatriculation', 'latitude', 'longitude',
        'vitesse_kmh', 'cap', 'statut', 'trajet__nom', 'capacite',
    )
    data = []
    for n in navettes:
        eta = None
        data.append({
            'id': n['id'],
            'immatriculation': n['immatriculation'],
            'lat': n['latitude'],
            'lng': n['longitude'],
            'vitesse': round(n['vitesse_kmh'], 1),
            'cap': n['cap'],
            'statut': n['statut'],
            'trajet': n['trajet__nom'],
            'capacite': n['capacite'],
            'eta': eta,
        })
    return JsonResponse({'navettes': data, 'timestamp': timezone.now().isoformat()})


@login_required
@require_POST
def api_simuler_mouvement(request):
    """Simule le déplacement GPS de toutes les navettes en service."""
    navettes = Navette.objects.filter(statut='en_service')
    updated = []
    for navette in navettes:
        # Simulation: mouvement aléatoire autour de la position
        navette.vitesse_kmh = random.uniform(20, 60)
        navette.cap = (navette.cap + random.uniform(-15, 15)) % 360
        delta_lat = (navette.vitesse_kmh / 3600) * math.cos(math.radians(navette.cap)) * 0.005
        delta_lng = (navette.vitesse_kmh / 3600) * math.sin(math.radians(navette.cap)) * 0.005
        navette.latitude = round(navette.latitude + delta_lat, 6)
        navette.longitude = round(navette.longitude + delta_lng, 6)
        navette.save(update_fields=['latitude', 'longitude', 'vitesse_kmh', 'cap', 'derniere_mise_a_jour'])
        updated.append(navette.immatriculation)
    return JsonResponse({'updated': updated, 'count': len(updated)})


# ─── NAVETTES ──────────────────────────────────────────────────────────────────

@login_required
def liste_navettes(request):
    q = request.GET.get('q', '')
    statut = request.GET.get('statut', '')
    navettes = Navette.objects.select_related('trajet', 'conducteur').all()
    if q:
        navettes = navettes.filter(
            Q(immatriculation__icontains=q) | Q(modele__icontains=q)
        )
    if statut:
        navettes = navettes.filter(statut=statut)
    return render(request, 'navettes/liste_navettes.html', {
        'navettes': navettes, 'q': q, 'statut': statut,
        'statuts': Navette.STATUTS,
    })


@login_required
def detail_navette(request, pk):
    navette = get_object_or_404(Navette, pk=pk)
    notifications = navette.notifications.order_by('-created_at')[:10]
    horaires = navette.horaires.select_related('trajet').all()
    return render(request, 'navettes/detail_navette.html', {
        'navette': navette, 'notifications': notifications, 'horaires': horaires,
    })


@login_required
@user_passes_test(is_admin)
def ajouter_navette(request):
    form = NavetteForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        navette = form.save()
        messages.success(request, f'Navette {navette.immatriculation} ajoutée.')
        return redirect('liste_navettes')
    return render(request, 'navettes/form_navette.html', {'form': form, 'titre': 'Ajouter une navette'})


@login_required
@user_passes_test(is_admin)
def modifier_navette(request, pk):
    navette = get_object_or_404(Navette, pk=pk)
    form = NavetteForm(request.POST or None, instance=navette)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Navette mise à jour.')
        return redirect('detail_navette', pk=pk)
    return render(request, 'navettes/form_navette.html', {
        'form': form, 'navette': navette, 'titre': 'Modifier la navette'
    })


@login_required
@user_passes_test(is_admin)
def supprimer_navette(request, pk):
    navette = get_object_or_404(Navette, pk=pk)
    if request.method == 'POST':
        navette.delete()
        messages.success(request, 'Navette supprimée.')
        return redirect('liste_navettes')
    return render(request, 'navettes/confirmer_suppression.html', {'objet': navette, 'type': 'navette'})


@login_required
@user_passes_test(is_admin)
@require_POST
def changer_statut_navette(request, pk):
    navette = get_object_or_404(Navette, pk=pk)
    data = json.loads(request.body)
    nouveau_statut = data.get('statut')
    if nouveau_statut in dict(Navette.STATUTS):
        navette.statut = nouveau_statut
        navette.save(update_fields=['statut'])
        return JsonResponse({'success': True, 'statut': navette.get_statut_display()})
    return JsonResponse({'success': False, 'error': 'Statut invalide'}, status=400)


# ─── TRAJETS ───────────────────────────────────────────────────────────────────

@login_required
def liste_trajets(request):
    trajets = Trajet.objects.prefetch_related('arrets').annotate(
        nb_navettes=Count('navettes')
    ).filter(actif=True)
    return render(request, 'navettes/liste_trajets.html', {'trajets': trajets})


@login_required
def detail_trajet(request, pk):
    trajet = get_object_or_404(Trajet, pk=pk)
    arrets_ordonnes = TrajetArret.objects.filter(trajet=trajet).select_related('arret').order_by('ordre')
    horaires = trajet.horaires.select_related('navette').filter(actif=True)
    navettes_actives = trajet.navettes.filter(statut='en_service')
    return render(request, 'navettes/detail_trajet.html', {
        'trajet': trajet,
        'arrets_ordonnes': arrets_ordonnes,
        'horaires': horaires,
        'navettes_actives': navettes_actives,
    })


@login_required
@user_passes_test(is_admin)
def ajouter_trajet(request):
    form = TrajetForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        trajet = form.save()
        messages.success(request, f'Trajet "{trajet.nom}" créé.')
        return redirect('liste_trajets')
    return render(request, 'navettes/form_trajet.html', {'form': form, 'titre': 'Créer un trajet'})


@login_required
@user_passes_test(is_admin)
def modifier_trajet(request, pk):
    trajet = get_object_or_404(Trajet, pk=pk)
    form = TrajetForm(request.POST or None, instance=trajet)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Trajet mis à jour.')
        return redirect('detail_trajet', pk=pk)
    return render(request, 'navettes/form_trajet.html', {'form': form, 'titre': 'Modifier le trajet', 'trajet': trajet})


# ─── ARRÊTS ────────────────────────────────────────────────────────────────────

@login_required
def liste_arrets(request):
    arrets = Arret.objects.filter(actif=True).annotate(nb_trajets=Count('trajets'))
    return render(request, 'navettes/liste_arrets.html', {'arrets': arrets})


@login_required
@user_passes_test(is_admin)
def ajouter_arret(request):
    form = ArretForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        arret = form.save()
        messages.success(request, f'Arrêt "{arret.nom}" ajouté.')
        return redirect('liste_arrets')
    return render(request, 'navettes/form_arret.html', {'form': form, 'titre': 'Ajouter un arrêt'})


# ─── HORAIRES ──────────────────────────────────────────────────────────────────

@login_required
def horaires(request):
    trajet_id = request.GET.get('trajet')
    jour = request.GET.get('jour')
    horaires_qs = Horaire.objects.select_related('trajet', 'navette').filter(actif=True)
    if trajet_id:
        horaires_qs = horaires_qs.filter(trajet_id=trajet_id)
    if jour:
        horaires_qs = horaires_qs.filter(jour=jour)
    trajets = Trajet.objects.filter(actif=True)
    return render(request, 'navettes/horaires.html', {
        'horaires': horaires_qs,
        'trajets': trajets,
        'jours': Horaire.JOURS,
        'trajet_selectionne': trajet_id,
        'jour_selectionne': jour,
    })


# ─── NOTIFICATIONS ─────────────────────────────────────────────────────────────

@login_required
def notifications(request):
    notifs = Notification.objects.order_by('-created_at')[:50]
    return render(request, 'navettes/notifications.html', {'notifications': notifs})


@login_required
@require_POST
def marquer_lu(request, pk):
    notif = get_object_or_404(Notification, pk=pk)
    notif.lu = True
    notif.save()
    return JsonResponse({'success': True})


@login_required
@user_passes_test(is_admin)
@require_POST
def envoyer_notification(request):
    data = json.loads(request.body)
    notif = Notification.objects.create(
        titre=data['titre'],
        message=data['message'],
        type_notification=data.get('type', 'info'),
    )
    if data.get('navette_id'):
        notif.navette_id = data['navette_id']
        notif.save()
    return JsonResponse({'success': True, 'id': notif.id})


# ─── STATISTIQUES (admin) ──────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def statistiques(request):
    stats = {
        'navettes_par_statut': list(
            Navette.objects.values('statut').annotate(count=Count('id'))
        ),
        'trajets_actifs': Trajet.objects.filter(actif=True).count(),
        'total_arrets': Arret.objects.filter(actif=True).count(),
        'notifications_non_lues': Notification.objects.filter(lu=False).count(),
    }
    return render(request, 'navettes/statistiques.html', {'stats': stats})


@login_required
def parent_dashboard(request):
    # Accessible aux parents et aux admins
    if request.user.role == 'parent':
        profile = getattr(request.user, 'parent_profile', None)
        if not profile or not profile.verified:
            messages.error(request, "Votre compte parent doit être vérifié par un administrateur.")
            return redirect('login')
    elif not request.user.is_superuser:
        messages.error(request, "Accès refusé.")
        return redirect('dashboard')

    profile = getattr(request.user, 'parent_profile', None)
    children = []
    if profile:
        children = profile.children.select_related('current_navette').all()
    children_info = []
    for child in children:
        navette = getattr(child, 'current_navette', None)
        children_info.append({
            'child': child,
            'navette': navette,
        })
    return render(request, 'navettes/parent_dashboard.html', {'children_info': children_info})
