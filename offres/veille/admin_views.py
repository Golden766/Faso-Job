"""Le Centre de veille : la page ou l'equipe traite les annonces collectees.

Cette page regroupe les six listes attendues :

- les annonces detectees ;
- les annonces a verifier ;
- les doublons potentiels ;
- les annonces rejetees ;
- les sources surveillees ;
- l'historique des collectes.

Elle permet aussi de declencher une collecte : une source, un lien
colle ou un texte colle.

**Rien n'est publie depuis cette page.** Le Centre de veille prepare des
brouillons ; la publication reste une decision de l'equipe, prise dans
la liste des offres.
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from urllib.parse import urlparse

from ..models import (
    CollectedAnnouncement,
    Offer,
    Source,
    SourceProposal,
    VeilleRun,
)
from . import decouverte_admin, decouverte_ia, pipeline
from .ia import get_adapter
from .scheduling import activation_instructions

# Nom de la source qui regroupe les annonces saisies a la main.
SOURCE_MANUELLE_LIEN = 'Saisie manuelle — lien'
SOURCE_MANUELLE_TEXTE = 'Saisie manuelle — texte'

# Noms lisibles des sites d'emploi connus. Un domaine inconnu garde son
# nom d'hote : mieux vaut un nom technique qu'une fausse identification.
SOURCE_SITE_NAMES = {
    'emploisburkina.bf': 'Emplois Burkina',
    'www.emploisburkina.bf': 'Emplois Burkina',
    'emploisburkina.com': 'Emplois Burkina',
    'www.emploisburkina.com': 'Emplois Burkina',
    'umo-interim.com': 'UMO Interim',
    'www.umo-interim.com': 'UMO Interim',
}


def _site_host(url):
    """Nom d'hote d'une adresse, sans « www. »."""
    try:
        host = (urlparse(url).hostname or '').lower().strip('.')
    except ValueError:
        return ''
    if host.startswith('www.'):
        host = host[4:]
    return host


def _site_name(url):
    """Nom lisible du site qui publie l'annonce."""
    host = _site_host(url)
    if not host:
        return ''
    return SOURCE_SITE_NAMES.get(host) or SOURCE_SITE_NAMES.get('www.' + host) or host


def _source_for_url(url):
    """Retrouve ou cree la source correspondant au domaine d'un lien.

    Une source creee ici est une simple reference : elle n'est pas
    surveillee. La surveillance reste une decision distincte.
    """
    host = _site_host(url)
    name = _site_name(url)
    if not host:
        return None

    candidates = Source.objects.filter(url__icontains=host).order_by('pk')
    for source in candidates:
        if _site_host(source.url) == host:
            return source

    source = Source.objects.filter(name=name, url='').first()
    if source is not None:
        return source

    parsed = urlparse(url)
    origin = '%s://%s/' % (parsed.scheme or 'https', parsed.netloc)
    return Source.objects.create(
        name=name or host,
        url=origin[:200],
        description=(
            'Source identifiee depuis un lien d annonce colle par l equipe. '
            'Reference non surveillee : la collecte automatique reste a '
            'decider.'
        ),
        organization_type=Source.ORGANIZATION_JOB_SITE,
        collection_method=Source.COLLECTION_METHOD_MANUAL_URL,
        status=Source.STATUS_TO_REVIEW,
        is_watched=False,
        is_verified=False,
    )


def _manual_source(collection_method, name):
    """Source de saisie manuelle, creee au besoin.

    Les annonces saisies a la main sont rattachees a une source comme
    les autres : la provenance reste lisible.
    """
    source, _created = Source.objects.get_or_create(
        name=name,
        collection_method=collection_method,
        defaults={
            'description': 'Annonces saisies a la main par l equipe de Faso Job.',
        },
    )
    return source


def _chosen_source(request, fallback_method, fallback_name):
    """Source choisie dans le formulaire, ou source de saisie manuelle."""
    source_id = (request.POST.get('source_id') or '').strip()
    if source_id:
        source = Source.objects.filter(pk=source_id).first()
        if source is not None:
            return source
    return _manual_source(fallback_method, fallback_name)


def _announcement(pk):
    """Annonce collectee identifiee."""
    return CollectedAnnouncement.objects.filter(pk=pk).first()


@admin.site.admin_view
def veille_dashboard_view(request):
    """Page unique du Centre de veille."""
    if not request.user.is_superuser:
        raise PermissionDenied
    context = admin.site.each_context(request)

    if request.method == 'POST':
        return _handle_action(request)

    adapter = get_adapter()

    status_filter = (request.GET.get('source_status') or '').strip()
    authorization_filter = (request.GET.get('source_authorization') or '').strip()
    source_rows = Source.objects.annotate(
        offre_exploitable_count=Count(
            'collected_announcements',
            filter=Q(
                collected_announcements__status=CollectedAnnouncement.STATUS_DRAFT_CREATED,
                collected_announcements__offer__isnull=False,
            ),
            distinct=True,
        ),
        annonce_count=Count(
            'collected_announcements',
            distinct=True,
        ),
        doublon_count=Count(
            'collected_announcements',
            filter=~Q(collected_announcements__duplicate_status=CollectedAnnouncement.DUPLICATE_NONE),
            distinct=True,
        ),
        run_error_count=Count(
            'veille_runs',
            filter=Q(veille_runs__status=VeilleRun.STATUS_FAILURE),
            distinct=True,
        ),
    ).order_by('name')
    if status_filter in dict(Source.STATUS_CHOICES):
        source_rows = source_rows.filter(status=status_filter)
    if authorization_filter in dict(Source.AUTHORIZATION_CHOICES):
        source_rows = source_rows.filter(authorization_status=authorization_filter)

    contexte = {
        'title': 'Centre de veille',
        'active_section': 'veille',
        'ai_configured': adapter.is_configured(),
        'ai_model': adapter.model if adapter.is_configured() else '',
        'ai_provider': adapter.name if adapter.is_configured() else '',
        'annonces_detectees': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_DETECTED
        ).select_related('source')[:20],
        'annonces_a_verifier': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_DRAFT_CREATED,
            offer__isnull=False,
            offer__status=Offer.STATUS_DRAFT,
        ).select_related('offer', 'source')[:20],
        'doublons': CollectedAnnouncement.objects.filter(
            duplicate_status__in=[
                CollectedAnnouncement.DUPLICATE_SUSPECTED,
                CollectedAnnouncement.DUPLICATE_CONFIRMED,
            ]
        ).select_related('duplicate_of', 'source')[:20],
        'rejetees': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_REJECTED
        ).select_related('source')[:20],
        'sources': Source.objects.all().order_by('name'),
        'sources_surveillees': source_rows,
        'source_status_filter': status_filter,
        'source_authorization_filter': authorization_filter,
        'source_status_choices': Source.STATUS_CHOICES,
        'source_authorization_choices': Source.AUTHORIZATION_CHOICES,
        'runs': VeilleRun.objects.select_related('source').order_by('-started_at')[:20],
        'propositions': SourceProposal.objects.filter(
            status=SourceProposal.STATUS_PENDING
        ).select_related('reviewed_by')[:20],
        'propositions_refusees': SourceProposal.objects.filter(
            status=SourceProposal.STATUS_REFUSED
        ).count(),
        'moteur_recherche': decouverte_ia.moteur_recherche_disponible(),
        'instructions': activation_instructions(),
        'compteurs': _counters(),
        'offres_liste_url': '/admin/offres/offer/',
    }
    context.update(contexte)
    return render(request, 'admin/veille.html', context)


def _counters():
    """Compteurs affiches en tete de page."""
    return {
        'offres_exploitables': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_DRAFT_CREATED,
            offer__isnull=False,
        ).count(),
        'annonces_trouvees': CollectedAnnouncement.objects.exclude(
            raw_content=''
        ).count(),
        'detectees': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_DETECTED
        ).count(),
        'a_verifier': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_DRAFT_CREATED,
            offer__isnull=False,
            offer__status=Offer.STATUS_DRAFT,
        ).count(),
        'doublons': CollectedAnnouncement.objects.filter(
            duplicate_status__in=[
                CollectedAnnouncement.DUPLICATE_SUSPECTED,
                CollectedAnnouncement.DUPLICATE_CONFIRMED,
            ]
        ).count(),
        'rejetees': CollectedAnnouncement.objects.filter(
            status=CollectedAnnouncement.STATUS_REJECTED
        ).count(),
        'surveillees': sum(
            1 for source in Source.objects.filter(is_watched=True)
            if source.is_watchable
        ),
        'actives': sum(
            1 for source in Source.objects.filter(is_watched=True)
            if source.is_watchable
        ),
        'pending': Source.objects.filter(
            status__in=[
                Source.STATUS_DISCOVERED,
                Source.STATUS_TO_REVIEW,
                Source.STATUS_PENDING,
            ]
        ).count(),
        'suspendues': Source.objects.filter(
            status=Source.STATUS_SUSPENDED
        ).count(),
        'en_erreur': Source.objects.filter(
            status=Source.STATUS_ERROR
        ).count(),
        'collectes': VeilleRun.objects.count(),
    }


def _handle_action(request):
    """Traite une action demandee depuis le Centre de veille."""
    action = (request.POST.get('action') or '').strip()

    if action == 'collect_source':
        return _collect_source(request)
    if action == 'collect_url':
        return _collect_url(request)
    if action == 'collect_text':
        return _collect_text(request)
    if action == 'discover_sources':
        return _discover_sources(request)
    if action == 'accept_proposal':
        return _accept_proposal(request)
    if action == 'refuse_proposal':
        return _refuse_proposal(request)
    if action == 'reject_announcement':
        return _reject_announcement(request)
    if action == 'confirm_duplicate':
        return _set_duplicate(request, CollectedAnnouncement.DUPLICATE_CONFIRMED)
    if action == 'dismiss_duplicate':
        return _set_duplicate(request, CollectedAnnouncement.DUPLICATE_DISMISSED)
    if action == 'mark_reviewed':
        return _mark_reviewed(request)
    if action == 'suspend_source':
        return _suspend_source(request)
    if action == 'resume_source':
        return _resume_source(request)
    if action == 'approve_source':
        return _approve_source(request)
    if action == 'refuse_source':
        return _refuse_source(request)

    messages.warning(request, 'Action inconnue.')
    return redirect('admin-veille')


def _collect_source(request):
    """Declenche la collecte d'une source surveillee."""
    source = Source.objects.filter(pk=request.POST.get('source_id')).first()
    if source is None:
        messages.error(request, 'Source introuvable.')
        return redirect('admin-veille')

    if not source.is_watchable:
        if source.status == Source.STATUS_SUSPENDED:
            motif = 'la source est suspendue'
        elif source.status == Source.STATUS_REFUSED:
            motif = 'la source a été refusée'
        elif source.status == Source.STATUS_ERROR:
            motif = 'la source est en erreur technique : %s' % (
                source.last_error or 'aucun motif détaillé'
            )
        elif source.authorization_status != Source.AUTHORIZATION_AUTHORIZED:
            motif = 'l’autorisation de collecte n’est pas approuvée'
        elif not (source.authorization_note or '').strip():
            motif = 'l’autorisation écrite est manquante'
        elif source.collection_method not in Source.WATCHABLE_METHODS:
            motif = 'le mode de collecte n’est pas automatisable'
        else:
            motif = 'l’approbation administrative ou la surveillance est manquante'
        messages.error(request, '« %s » ne peut pas être collectée : %s.' % (
            source.name,
            motif,
        ))
        return redirect('admin-veille')

    try:
        run = pipeline.collect_and_process(source)
    except pipeline.PipelineBusy as error:
        messages.warning(request, str(error))
        return redirect('admin-veille')
    tone = messages.ERROR if run.error_count else messages.SUCCESS
    messages.add_message(request, tone, run.message)
    return redirect('admin-veille')


def _suspend_source(request):
    """Suspend une source sans supprimer son historique."""
    source = Source.objects.filter(pk=request.POST.get('source_id')).first()
    if source is None:
        messages.error(request, 'Source introuvable.')
        return redirect('admin-veille')

    source.status = Source.STATUS_SUSPENDED
    source.is_watched = False
    source.last_error = (
        (request.POST.get('reason') or '').strip()
        or 'Source suspendue par l’équipe éditoriale.'
    )
    source.save(update_fields=['status', 'is_watched', 'last_error'])
    messages.warning(
        request,
        '« %s » a été suspendue : aucune collecte automatique ne sera lancée.'
        % source.name,
    )
    return redirect('admin-veille')


def _approve_source(request):
    """Approuve une source et conserve la preuve de validation."""
    source = Source.objects.filter(pk=request.POST.get('source_id')).first()
    if source is None:
        messages.error(request, 'Source introuvable.')
        return redirect('admin-veille')

    note = (request.POST.get('authorization_note') or '').strip()
    if not note:
        messages.error(
            request,
            'Une autorisation écrite est obligatoire pour approuver cette source.',
        )
        return redirect('admin-veille')

    evidence = (request.POST.get('authorization_evidence') or '').strip()
    source.status = Source.STATUS_APPROVED
    source.authorization_status = Source.AUTHORIZATION_AUTHORIZED
    source.authorization_note = note
    source.authorization_evidence = evidence or note
    source.authorized_by = request.user
    source.authorized_at = timezone.now()
    source.last_checked_at = timezone.now()
    source.last_error = ''
    source.save(update_fields=[
        'status',
        'authorization_status',
        'authorization_note',
        'authorization_evidence',
        'authorized_by',
        'authorized_at',
        'last_checked_at',
        'last_error',
    ])
    messages.success(
        request,
        '« %s » a été approuvée. Vous pouvez maintenant activer sa surveillance.'
        % source.name,
    )
    return redirect('admin-veille')


def _refuse_source(request):
    """Refuse une source et empêche toute collecte automatique."""
    source = Source.objects.filter(pk=request.POST.get('source_id')).first()
    if source is None:
        messages.error(request, 'Source introuvable.')
        return redirect('admin-veille')

    reason = (request.POST.get('reason') or '').strip()
    source.status = Source.STATUS_REFUSED
    source.authorization_status = Source.AUTHORIZATION_REFUSED
    source.is_watched = False
    source.last_error = reason or 'Source refusée par l’équipe éditoriale.'
    source.save(update_fields=[
        'status',
        'authorization_status',
        'is_watched',
        'last_error',
    ])
    messages.warning(
        request,
        '« %s » a été refusée : elle ne sera jamais collectée automatiquement.'
        % source.name,
    )
    return redirect('admin-veille')

def _resume_source(request):
    """Reprise manuelle d'une source approuvée et autorisée."""
    source = Source.objects.filter(pk=request.POST.get('source_id')).first()
    if source is None:
        messages.error(request, 'Source introuvable.')
        return redirect('admin-veille')

    if (
        source.authorization_status != Source.AUTHORIZATION_AUTHORIZED
        or not (source.authorization_note or '').strip()
    ):
        messages.error(
            request,
            '« %s » ne peut pas être reprise : autorisation écrite ou preuve manquante.'
            % source.name,
        )
        return redirect('admin-veille')

    if source.collection_method not in Source.WATCHABLE_METHODS:
        messages.error(
            request,
            '« %s » ne peut pas être reprise : son mode de collecte n’est pas automatisable.'
            % source.name,
        )
        return redirect('admin-veille')

    source.status = Source.STATUS_APPROVED
    source.is_watched = True
    source.last_error = ''
    source.last_checked_at = timezone.now()
    source.save(update_fields=[
        'status',
        'is_watched',
        'last_error',
        'last_checked_at',
    ])
    messages.success(
        request,
        '« %s » a été remise en surveillance.' % source.name,
    )
    return redirect('admin-veille')


def _collect_url(request):
    """Traite un lien d annonce colle par l'equipe.

    La source est identifiee par le domaine du lien : le site d'origine
    reste lisible sur le brouillon. Une source inconnue est creee comme
    simple reference, jamais comme source surveillee.
    """
    url = (request.POST.get('url') or '').strip()
    if not url:
        messages.error(request, 'Indiquez le lien de l annonce.')
        return redirect('admin-veille')

    source_id = (request.POST.get('source_id') or '').strip()
    source = Source.objects.filter(pk=source_id).first() if source_id else None
    if source is None:
        source = _source_for_url(url)
    if source is None:
        source = _manual_source(
            Source.COLLECTION_METHOD_MANUAL_URL, SOURCE_MANUELLE_LIEN
        )

    announcements = pipeline.collect_and_process_url(source, url)
    _report(request, announcements, messages)
    return redirect('admin-veille')


def _collect_text(request):
    """Traite un texte d annonce colle par l'equipe."""
    text = (request.POST.get('text') or '').strip()
    if not text:
        messages.error(request, 'Collez le texte de l annonce.')
        return redirect('admin-veille')

    source = _chosen_source(
        request, Source.COLLECTION_METHOD_MANUAL_TEXT, SOURCE_MANUELLE_TEXTE
    )
    announcements = pipeline.collect_and_process_text(source, text)
    _report(request, announcements, messages)
    return redirect('admin-veille')


def _report(request, announcements, messages_module):
    """Rend compte du traitement des annonces saisies."""
    if not announcements:
        messages_module.warning(request, 'Aucune annonce n a pu etre traitee.')
        return

    crees = [
        a for a in announcements
        if a.status == CollectedAnnouncement.STATUS_DRAFT_CREATED
    ]
    doublons = [
        a for a in announcements
        if a.duplicate_status != CollectedAnnouncement.DUPLICATE_NONE
    ]
    echecs = [
        a for a in announcements
        if a.extraction_status == CollectedAnnouncement.EXTRACTION_FAILED
    ]

    if crees:
        messages_module.success(
            request,
            '%d brouillon(s) cree(s) : ils attendent la validation dans la '
            'liste des offres.' % len(crees),
        )
    if doublons:
        messages_module.warning(
            request,
            '%d annonce(s) ressemble(nt) a une offre deja connue.' % len(doublons),
        )
    if echecs:
        messages_module.warning(
            request,
            '%d annonce(s) n ont pas pu etre analysees : aucun brouillon '
            'incomplet n a ete cree. Consultez les annonces detectees et '
            'leur erreur.' % len(echecs),
        )


def _discover_sources(request):
    """Lance la decouverte des sources et enregistre les propositions.

    La demande peut prendre quelques minutes : chaque adresse verifiee
    respecte le delai de dix secondes. Le nombre d adresses verifiees
    est limite pour que la page ne reste pas bloquee trop longtemps.
    """
    demande = (request.POST.get('demande') or '').strip()
    if not demande:
        messages.error(request, "Indiquez ce que l'assistant doit chercher.")
        return redirect('admin-veille')

    try:
        maximum = int(request.POST.get('maximum') or 8)
    except (TypeError, ValueError):
        maximum = 8
    maximum = max(1, min(maximum, decouverte_admin.MAXIMUM_PAR_LANCEMENT))

    propositions, textes = decouverte_admin.lancer_decouverte(
        demande, maximum=maximum
    )

    for texte in textes:
        messages.warning(request, texte)

    if propositions:
        messages.success(
            request,
            '%d source(s) proposee(s) : autorisez ou refusez les ci-dessous.'
            % len(propositions),
        )
    return redirect('admin-veille')


def _accept_proposal(request):
    """Autorise une proposition : la source entre dans la veille."""
    proposition = SourceProposal.objects.filter(
        pk=request.POST.get('proposal_id')
    ).first()
    if proposition is None:
        messages.error(request, 'Proposition introuvable.')
        return redirect('admin-veille')

    note = (request.POST.get('authorization_note') or '').strip()

    if proposition.needs_motivation and not note:
        messages.error(
            request,
            "La reprise n'est pas etablie par le site : indiquez pourquoi vous "
            "autorisez cette source.",
        )
        return redirect('admin-veille')

    accepte, motif = decouverte_admin.accepter(proposition, request.user, note)
    if accepte:
        messages.success(
            request,
            'Source autorisee : elle rejoint la collecte automatique.',
        )
    else:
        messages.warning(request, motif)
    return redirect('admin-veille')


def _refuse_proposal(request):
    """Refuse une proposition."""
    proposition = SourceProposal.objects.filter(
        pk=request.POST.get('proposal_id')
    ).first()
    if proposition is None:
        messages.error(request, 'Proposition introuvable.')
        return redirect('admin-veille')

    if decouverte_admin.refuser(proposition, request.user):
        messages.success(request, 'Source refusee.')
    else:
        messages.warning(request, 'Cette proposition a deja ete traitee.')
    return redirect('admin-veille')


def _reject_announcement(request):
    """Rejette une annonce collectee."""
    announcement = _announcement(request.POST.get('announcement_id'))
    if announcement is None:
        messages.error(request, 'Annonce introuvable.')
        return redirect('admin-veille')

    announcement.status = CollectedAnnouncement.STATUS_REJECTED
    announcement.mark_reviewed(request.user)
    announcement.save(update_fields=['status', 'reviewed_by', 'reviewed_at'])

    messages.success(request, 'Annonce rejetee.')
    return redirect('admin-veille')


def _set_duplicate(request, status):
    """Confirme ou ecarte un doublon potentiel."""
    announcement = _announcement(request.POST.get('announcement_id'))
    if announcement is None:
        messages.error(request, 'Annonce introuvable.')
        return redirect('admin-veille')

    announcement.duplicate_status = status
    announcement.mark_reviewed(request.user)
    announcement.save(
        update_fields=['duplicate_status', 'reviewed_by', 'reviewed_at']
    )

    if status == CollectedAnnouncement.DUPLICATE_CONFIRMED:
        messages.success(request, 'Doublon confirme.')
    else:
        messages.success(request, 'Doublon ecarte : l annonce reste a verifier.')
    return redirect('admin-veille')


def _mark_reviewed(request):
    """Note qu'une annonce a ete examinee."""
    announcement = _announcement(request.POST.get('announcement_id'))
    if announcement is None:
        messages.error(request, 'Annonce introuvable.')
        return redirect('admin-veille')

    announcement.mark_reviewed(request.user)
    messages.success(request, 'Annonce notee comme examinee.')
    return redirect('admin-veille')
