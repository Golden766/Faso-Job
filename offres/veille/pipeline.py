"""Le parcours complet d'une annonce collectee.

C'est ici que les etapes s'enchainent dans l'ordre :

1. **collecte** : le texte et l'adresse de l'annonce sont recuperes ;
2. **conservation** : une ligne est ecrite avec la provenance et le
   contenu original ;
3. **extraction** : l'intelligence artificielle propose les informations ;
4. **classement** : l'annonce est classee dans une categorie qui existe
   deja ;
5. **doublons** : le catalogue est passe en revue ;
6. **brouillon** : si l'extraction a reussi, une offre est creee en
   attente de l'equipe ; sinon l'annonce reste detectee avec son erreur.

Deux regles ne bougent pas :

- le brouillon est cree en `draft`, jamais en `published` ;
- rien n'est supprime : un doublon est signale, pas efface.
"""

import logging
import time
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from ..models import (
    Category,
    CollectedAnnouncement,
    Offer,
    Source,
    VeilleRun,
)
from . import collectors, dedup, ia
from .schema import EXTRACT_FIELDS
from .sections import split_sections

logger = logging.getLogger(__name__)


class PipelineError(Exception):
    """Erreur survenue pendant le traitement d'une annonce."""


class PipelineBusy(PipelineError):
    """Une collecte est déjà en cours pour cette source."""


LOCK_MAX_AGE = timedelta(minutes=30)
MAX_RETRIES = 1


def acquire_source_lock(source):
    """Verrouille une source pour éviter les collectes simultanées."""
    if source is None:
        return True

    now = timezone.now()
    stale_before = now - LOCK_MAX_AGE
    acquired = Source.objects.filter(pk=source.pk).filter(
        Q(collection_locked_at__isnull=True)
        | Q(collection_locked_at__lt=stale_before)
    ).update(collection_locked_at=now)
    if acquired:
        source.collection_locked_at = now
        return True
    return False


def release_source_lock(source):
    """Libère le verrou après un passage terminé."""
    if source is not None:
        source.collection_locked_at = None
        source.save(update_fields=['collection_locked_at'])


def unique_slug(title, fallback='offre'):
    """Construit un identifiant d URL unique.

    L'identifiant d'une offre est unique : deux annonces de meme
    intitule doivent pouvoir coexister. Un suffixe est ajoute au
    besoin, comme le fait deja la creation d offre a partir d une
    proposition.
    """
    base = slugify(title or '') or fallback
    slug = base
    suffix = 1
    while Offer.objects.filter(slug=slug).exists():
        slug = '%s-%s' % (base, suffix)
        suffix += 1
    return slug


def _category_names():
    """Noms des categories deja enregistrees."""
    return list(Category.objects.values_list('name', flat=True))


def _find_category(name):
    """Retrouve une categorie a partir de son nom."""
    if not name:
        return None
    return Category.objects.filter(name__iexact=name).first()


def _parse_date(value):
    """Lit une date au format AAAA-MM-JJ."""
    from datetime import date as date_class

    try:
        return date_class.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _parse_time(value):
    """Lit une heure au format HH:MM."""
    from datetime import time as time_class

    try:
        return time_class.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _parse_decimal(value):
    if value in (None, ''):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if amount < 0:
        return None
    return amount


def _traceability_payload(
    extraction, item, extracted, structured, draft_created=False
):
    """Construit la trace complete de l'extraction.

    L'equipe doit pouvoir comparer l'annonce d'origine, la reponse
    brute du modele, les champs valides, ceux qui ont ete transmis au
    brouillon et ceux qui manquent. Aucune de ces informations n'est
    publique.
    """
    empty = (None, '', [], {})
    missing = [
        key for key, _label in EXTRACT_FIELDS
        if extracted.get(key) in empty
    ]
    transferred = []
    if draft_created:
        transferred = [
            key for key, _label in EXTRACT_FIELDS
            if key != 'published_at' and extracted.get(key) not in empty
        ]
    announcement_only = [
        key for key in ('published_at',)
        if extracted.get(key) not in empty
    ]
    uncertain = getattr(extraction, 'uncertain_fields', [])
    if not isinstance(uncertain, (list, tuple)):
        uncertain = []

    return {
        'raw': extraction.raw or '',
        'fields': extracted,
        'structured': structured or {},
        'sections': split_sections(getattr(item, 'text', '') or ''),
        'transferred': transferred,
        'announcement_only': announcement_only,
        'missing': missing,
        'uncertain_fields': list(uncertain),
        'source_url': getattr(item, 'url', '') or '',
        'final_url': getattr(item, 'final_url', '') or '',
        'canonical_url': getattr(item, 'canonical_url', '') or '',
        'limitations': list(getattr(item, 'limitations', []) or []),
        'paywalled': bool(getattr(item, 'paywalled', False)),
        'js_required': bool(getattr(item, 'js_required', False)),
    }


def process_item(source, item, adapter=None, category_names=None):
    """Traite une annonce trouvee, du texte brut au brouillon.

    Renvoie la ligne `CollectedAnnouncement` creee. Elle porte la trace
    de tout ce qui a ete fait, y compris les echecs.
    """
    content_hash = collectors.content_hash(item.text)
    provenance_url = item.url or (source.url if source else '')

    # Une annonce deja collectee ne cree pas un second brouillon : la
    # trace suffit, et le catalogue reste propre.
    previous = dedup.already_collected(content_hash)
    if previous is not None:
        return CollectedAnnouncement.objects.create(
            source=source,
            source_name=source.name if source else '',
            source_url=provenance_url,
            collection_method=source.collection_method if source else '',
            collected_at=timezone.now(),
            raw_content=item.text,
            content_hash=content_hash,
            status=CollectedAnnouncement.STATUS_DUPLICATE,
            duplicate_status=CollectedAnnouncement.DUPLICATE_CONFIRMED,
            duplicate_of=previous.offer,
            duplicate_reasons=(
                'Annonce deja collectee le %s.'
                % timezone.localtime(previous.collected_at).strftime('%d/%m/%Y')
            ),
        )

    announcement = CollectedAnnouncement.objects.create(
        source=source,
        source_name=source.name if source else '',
        source_url=provenance_url,
        collection_method=source.collection_method if source else '',
        collected_at=timezone.now(),
        raw_content=item.text,
        content_hash=content_hash,
        status=CollectedAnnouncement.STATUS_DETECTED,
    )

    # --- Extraction ------------------------------------------------------
    extracted = {}
    structured = getattr(item, 'structured_data', None) or {}
    extraction = ia.extract_announcement(
        item.text, adapter=adapter, structured=structured
    )
    announcement.ai_provider = extraction.provider
    announcement.ai_model = extraction.model
    uncertain_fields = getattr(extraction, 'uncertain_fields', [])
    announcement.uncertain_fields = (
        uncertain_fields
        if isinstance(uncertain_fields, list)
        else []
    )

    if extraction.is_ok:
        extracted = extraction.data
        announcement.extraction_status = CollectedAnnouncement.EXTRACTION_DONE
        announcement.ai_prompt_version = ia.PROMPT_VERSION
        if extracted.get('published_at'):
            announcement.source_published_at = _parse_date(extracted['published_at'])
    else:
        announcement.extraction_status = CollectedAnnouncement.EXTRACTION_FAILED
        announcement.error_message = extraction.error

    announcement.extracted_data = _traceability_payload(
        extraction, item, extraction.data, structured
    )

    # --- Classement ------------------------------------------------------
    names = category_names if category_names is not None else _category_names()
    category = None
    if extracted and names:
        classification = ia.classify_announcement(extracted, names, adapter=adapter)
        if classification.is_ok:
            category = _find_category(classification.data.get('category'))
            if classification.data.get('category') and category is None:
                announcement.error_message = (
                    announcement.error_message
                    + ' Categorie proposee sans suite : « %s ».'
                    % classification.data.get('category')
                ).strip()

    # --- Doublons --------------------------------------------------------
    matches = dedup.find_duplicates(extracted, source_url=provenance_url)
    if matches:
        best_offer, best_score, _best_reasons = matches[0]
        announcement.duplicate_status = CollectedAnnouncement.DUPLICATE_SUSPECTED
        announcement.duplicate_of = best_offer
        announcement.duplicate_score = best_score
        announcement.duplicate_reasons = dedup.summarize(matches)

    announcement.save()

    # --- Brouillon -------------------------------------------------------
    if not extraction.is_ok:
        return announcement

    offer = _create_draft(source, item, extracted, category)
    announcement.offer = offer
    announcement.status = CollectedAnnouncement.STATUS_DRAFT_CREATED
    announcement.extracted_data = _traceability_payload(
        extraction, item, extracted, structured, draft_created=True
    )
    announcement.save(update_fields=['offer', 'status', 'extracted_data'])

    return announcement


def _create_draft(source, item, extracted, category):
    """Cree le brouillon d offre.

    Le brouillon n'est jamais publie : il attend une decision humaine.
    Les deux verifications de publication restent a false : sans coche
    de l equipe, l offre ne peut pas passer en publiee.
    """
    extracted = extracted or {}

    title = (
        extracted.get('title')
        or item.title
        or (source.name if source else '')
        or 'Annonce collectee'
    )

    offer = Offer(
        title=title[:250],
        slug=unique_slug(title),
        company_name=(extracted.get('company_name') or '')[:200],
        employer_kind=(
            extracted.get('employer_kind') or Offer.EMPLOYER_COMPANY
        ),
        location=(extracted.get('location') or '')[:200],
        employment_country=(
            extracted.get('employment_country') or 'BF'
        )[:80],
        work_mode=(extracted.get('work_mode') or Offer.WORK_MODE_UNKNOWN),
        is_remote=(
            extracted.get('work_mode') == Offer.WORK_MODE_REMOTE
            or extracted.get('work_mode') == Offer.WORK_MODE_HYBRID
        ),
        remote_eligible_countries=(
            extracted.get('remote_eligible_countries') or []
        ),
        remote_accepts_burkina_faso=(
            'BF' in (extracted.get('remote_eligible_countries') or [])
        ),
        employment_type=(extracted.get('employment_type') or '')[:100],
        description=extracted.get('description') or '',
        missions=extracted.get('missions') or '',
        required_profile=extracted.get('required_profile') or '',
        required_skills=extracted.get('required_skills') or '',
        required_education=(extracted.get('required_education') or '')[:120],
        experience_required=(extracted.get('experience_required') or '')[:120],
        salary_min=_parse_decimal(extracted.get('salary_min')),
        salary_max=_parse_decimal(extracted.get('salary_max')),
        salary_currency=(extracted.get('salary_currency') or '')[:10],
        salary_note=(extracted.get('salary_note') or '')[:200],
        schedule=(extracted.get('schedule') or '')[:120],
        deadline=_parse_date(extracted.get('deadline')),
        deadline_time=_parse_time(extracted.get('deadline_time')),
        application_method=extracted.get('application_method') or '',
        application_url=extracted.get('application_url') or '',
        application_email=extracted.get('application_email') or '',
        application_phone=extracted.get('application_phone') or '',
        whatsapp_number=extracted.get('whatsapp_number') or '',
        application_instructions=extracted.get('application_instructions') or '',
        required_documents=extracted.get('required_documents') or '',
        category=category,
        source=source,
        source_url=(getattr(item, 'url', '') or '')[:500],
        status=Offer.STATUS_DRAFT,
        is_published=False,
        is_source_confirmed=False,
        is_employer_verified=False,
    )
    offer.save()
    return offer


def _process_collection(source, collection, adapter=None, category_names=None):
    """Traite les annonces d'un passage de collecte."""
    announcements = []
    for item in collection.items:
        try:
            announcements.append(
                process_item(
                    source,
                    item,
                    adapter=adapter,
                    category_names=category_names,
                )
            )
        except Exception as error:
            # Une annonce qui pose probleme ne doit pas arreter les
            # autres : l erreur est notee, la collecte continue.
            logger.exception('Traitement impossible pour une annonce')
            announcements.append(
                CollectedAnnouncement.objects.create(
                    source=source,
                    source_name=source.name if source else '',
                    source_url=item.url or '',
                    collection_method=source.collection_method if source else '',
                    collected_at=timezone.now(),
                    raw_content=item.text,
                    content_hash=collectors.content_hash(item.text),
                    status=CollectedAnnouncement.STATUS_DETECTED,
                    error_message='Traitement impossible : %s' % error,
                )
            )
    return announcements


def _finish_run(run, collection, announcements):
    """Consigne le resultat d'un passage de collecte."""
    run.found_count = collection.count
    run.created_count = len(
        [
            a
            for a in announcements
            if a.status == CollectedAnnouncement.STATUS_DRAFT_CREATED
        ]
    )
    run.duplicate_count = len(
        [
            a
            for a in announcements
            if a.duplicate_status != CollectedAnnouncement.DUPLICATE_NONE
        ]
    )
    run.error_count = len(collection.errors) + len(
        [
            a
            for a in announcements
            if a.extraction_status == CollectedAnnouncement.EXTRACTION_FAILED
        ]
    )

    finished = timezone.now()
    run.finished_at = finished
    run.duration_seconds = max(0, int((finished - run.started_at).total_seconds()))

    if run.error_count and run.created_count:
        run.status = VeilleRun.STATUS_PARTIAL
    elif run.error_count:
        run.status = VeilleRun.STATUS_FAILURE
    else:
        run.status = VeilleRun.STATUS_SUCCESS

    message = '%d annonce(s) trouvee(s), %d brouillon(s) cree(s)' % (
        run.found_count,
        run.created_count,
    )
    if run.duplicate_count:
        message += ', %d doublon(s) signale(s)' % run.duplicate_count
    if run.error_count:
        message += ', %d erreur(s)' % run.error_count
    run.message = message[:255]

    run.save()
    return run


def collect_and_process(
    source, triggered_by='manual', adapter=None, category_names=None
):
    """Collecte une source et traite les annonces trouvees.

    Renvoie le passage de collecte (`VeilleRun`), avec ses compteurs.
    """
    if not acquire_source_lock(source):
        raise PipelineBusy(
            'Une collecte est déjà en cours pour cette source.'
        )

    run = None
    try:
        run = VeilleRun.objects.create(
            source=source,
            triggered_by=triggered_by,
            status=VeilleRun.STATUS_RUNNING,
            started_at=timezone.now(),
        )

        collection = collectors.collect_source(source)
        retry_count = 0
        if collection.errors and MAX_RETRIES:
            time.sleep(1)
            retry_collection = collectors.collect_source(source)
            retry_count = 1
            if retry_collection.count or not retry_collection.errors:
                collection = retry_collection

        run.retry_count = retry_count
        announcements = _process_collection(
            source, collection, adapter=adapter, category_names=category_names
        )
        _finish_run(run, collection, announcements)

        if source is not None:
            source.last_collected_at = timezone.now()
            source.last_status = run.status
            source.retry_count = retry_count
            source.next_retry_at = None
            if run.status == VeilleRun.STATUS_FAILURE:
                source.last_error = (
                    '; '.join(collection.errors)
                    or 'La collecte a échoué.'
                )[:500]
                source.status = Source.STATUS_ERROR
            elif source.status == Source.STATUS_ERROR:
                source.status = Source.STATUS_APPROVED
                source.last_error = ''
            source.save(update_fields=[
                'last_collected_at',
                'last_status',
                'retry_count',
                'next_retry_at',
                'last_error',
                'status',
            ])

        return run
    finally:
        release_source_lock(source)


def collect_and_process_text(source, text, adapter=None, category_names=None):
    """Traite un texte d annonce saisi a la main."""
    collection = collectors.collect_text(text)
    return _process_collection(
        source, collection, adapter=adapter, category_names=category_names
    )


def collect_and_process_url(source, url, adapter=None, category_names=None):
    """Traite une page d annonce dont l adresse a ete saisie."""
    collection = collectors.collect_url(url)
    return _process_collection(
        source, collection, adapter=adapter, category_names=category_names
    )
