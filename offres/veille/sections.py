"""Reconnaissance des rubriques d'une annonce.

Les sites d'emploi n'ecrivent pas leurs titres de rubrique de la meme
facon : « Missions », « Missions principales », « Activites », « Profil
recherche », « Dossier de candidature »... Ce module ramene ces titres
a un petit nombre de rubriques connues, puis separe le contenu.

Deux usages :

- **aider le modele** : les rubriques reconnues lui sont montrees pour
  qu'il sache ou chercher ;
- **corriger sans inventer** : si le modele a laisse un champ vide, le
  contenu ecrit sous une rubrique explicite peut le remplir. Si le
  modele a melange les documents avec les missions, le bloc des
  documents est retire des missions.

Aucune valeur n'est deduite : seuls des textes explicitement places
sous une rubrique sont repris.
"""

import re

from .schema import clean_text, normalize

# Chaque rubrique Faso Job et les titres qui la designent sur les sites.
SECTION_ALIASES = {
    'description': (
        'description',
        'description du poste',
        'description de l offre',
        'presentation',
        'presentation du poste',
        'contexte',
        'contexte du poste',
        'a propos du poste',
    ),
    'missions': (
        'missions',
        'missions du poste',
        'missions principales',
        'missions et responsabilites',
        'missions et taches',
        'activites',
        'activites principales',
        'attributions',
        'taches',
        'taches principales',
        'responsabilites',
    ),
    'required_profile': (
        'profil',
        'profil recherche',
        'profil requis',
        'profil du candidat',
        'profil souhaite',
        'qualifications',
        'qualifications requises',
        'qualites',
        'qualites requises',
    ),
    'required_skills': (
        'competences',
        'competences requises',
        'competences techniques',
        'competences professionnelles',
        'savoir faire',
        'savoir-faire',
        'skills',
        'aptitudes',
    ),
    'required_education': (
        'formation',
        'formation requise',
        'diplome',
        'diplomes',
        'diplome requis',
        'niveau d etudes',
        'niveau d etude',
        'education',
    ),
    'experience_required': (
        'experience',
        'experience requise',
        'experience professionnelle',
        'experience demandee',
    ),
    'required_documents': (
        'documents',
        'documents a fournir',
        'documents requis',
        'documents demandes',
        'dossier',
        'dossier de candidature',
        'dossier a fournir',
        'pieces a fournir',
        'pieces jointes',
        'pieces du dossier',
        'liste des documents',
    ),
    'schedule': (
        'horaires',
        'horaire',
        'horaires de travail',
        'temps de travail',
        'duree du travail',
    ),
    'location': (
        'lieu',
        'lieu du poste',
        'lieu de travail',
        'localisation',
        'localite',
    ),
    'employment_type': (
        'type de contrat',
        'type d contrat',
        'contrat',
        'nature du contrat',
        'type d offre',
        'type d opportunite',
    ),
    'salary': (
        'salaire',
        'salaire propose',
        'remuneration',
        'remuneration proposee',
        'traitement',
    ),
    'deadline': (
        'date limite',
        'date limite de candidature',
        'date de cloture',
        'cloture',
        'candidature avant',
    ),
    'application': (
        'candidature',
        'comment postuler',
        'modalites de candidature',
        'mode de candidature',
        'postuler',
        'pour postuler',
        'envoi de la candidature',
    ),
}

# Champs qu'une rubrique explicite peut remplir lorsque le modele les a
# laisses vides. Les coordonnees ne sont jamais remplies ainsi : elles
# demandent une validation plus stricte.
FALLBACK_FIELDS = (
    'description',
    'missions',
    'required_profile',
    'required_skills',
    'required_education',
    'experience_required',
    'required_documents',
    'schedule',
    'location',
    'employment_type',
)

_BULLET = re.compile(r'^\s*(?:[-*•–—]|\d+[.)])\s*')
_TRAILING_COLON = re.compile(r'\s*:\s*$')
_INLINE = re.compile(r'^\s*(?P<head>[^:]{2,90}?)\s*:\s*(?P<body>.+)$')

# Dans une liste de documents, ces intitules sont des pieces a fournir,
# pas des titres de rubrique. Sans cette exception, « Diplome » serait
# pris pour une rubrique « niveau d etudes » et couperait la liste.
_DOCUMENT_ITEMS = {
    'cv',
    'curriculum vitae',
    'diplome',
    'diplomes',
    'lettre de motivation',
    'attestation',
    'attestations',
    'photo',
    'photos',
    'copie',
    'copies',
    'certificat',
    'certificats',
    'extrait de naissance',
    'casier judiciaire',
    'references',
    'reference',
}

_ALIAS_INDEX = {}
for _field, _aliases in SECTION_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_INDEX[normalize(_alias)] = _field


def _heading_field(line):
    """Renvoie la rubrique designee par une ligne, ou une chaine vide."""
    text = _BULLET.sub('', line or '').strip()
    text = _TRAILING_COLON.sub('', text).strip()
    if not text or len(text) > 90:
        return ''
    wanted = normalize(text)
    if not wanted:
        return ''
    if wanted in _ALIAS_INDEX:
        return _ALIAS_INDEX[wanted]
    # Un titre un peu plus long (« Missions principales du poste ») reste
    # reconnaissable si l'alias complet ouvre la ligne.
    for alias, field in _ALIAS_INDEX.items():
        if len(alias.split()) >= 2 and wanted.startswith(alias + ' '):
            return field
    return ''


def _looks_like_document_item(line):
    """Indique si une ligne est une piece du dossier, pas un titre."""
    text = _BULLET.sub('', line or '').strip()
    if not text or text.endswith(':'):
        return False
    return normalize(text) in _DOCUMENT_ITEMS


def split_sections(text):
    """Separe un texte d'annonce en rubriques reconnues.

    Renvoie un dictionnaire `{rubrique: contenu}`. Les lignes qui ne
    suivent aucune rubrique connue sont ignorees : elles restent dans le
    texte original, que l'equipe peut toujours consulter.
    """
    sections = {}
    current = ''
    buffer = []

    def flush():
        if current and buffer:
            content = clean_text('\n'.join(buffer))
            if content:
                sections[current] = clean_text(
                    (sections.get(current, '') + '\n' + content).strip()
                )
        buffer.clear()

    for raw_line in (text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = raw_line.strip()
        if not line:
            if current:
                buffer.append('')
            continue

        if current == 'required_documents' and _looks_like_document_item(line):
            buffer.append(line)
            continue

        field = _heading_field(line)
        if field:
            flush()
            current = field
            continue

        inline = _INLINE.match(line)
        if inline:
            inline_field = _heading_field(inline.group('head'))
            if inline_field:
                flush()
                body = clean_text(inline.group('body'))
                if body:
                    sections[inline_field] = clean_text(
                        (sections.get(inline_field, '') + '\n' + body).strip()
                    )
                current = ''
                continue

        if current:
            buffer.append(line)

    flush()
    return sections


def section_hint(text):
    """Resume les rubriques reconnues, pour eclairer le modele.

    Seuls les titres sont resumes : le contenu est deja dans l'annonce
    transmise. Le modele sait ainsi que « Activites » signifie
    « missions », sans qu'on lui souffle de valeur.
    """
    sections = split_sections(text)
    if not sections:
        return ''
    return '\n'.join(
        '%s : rubrique reconnue' % field
        for field in sections
    )


def _lines_without_block(text, block):
    """Retire d'un texte les lignes qui composent un bloc connu."""
    if not text or not block:
        return text
    block_lines = {
        normalize(line)
        for line in block.splitlines()
        if normalize(line)
    }
    if not block_lines:
        return text
    kept = []
    for line in text.splitlines():
        wanted = normalize(line)
        if wanted and wanted in block_lines:
            continue
        kept.append(line)
    return clean_text('\n'.join(kept))


def apply_section_fallbacks(extracted, text):
    """Complete les champs vides et separe les documents des missions.

    La fonction ne remplace jamais une valeur proposee par le modele :
    elle ne remplit que les champs restes vides. Elle retire aussi des
    missions le bloc des documents lorsque celui-ci y a ete recopie.
    """
    if not isinstance(extracted, dict):
        return extracted or {}

    sections = split_sections(text)
    if not sections:
        return extracted

    for field in FALLBACK_FIELDS:
        if not extracted.get(field) and sections.get(field):
            extracted[field] = clean_text(sections[field])

    documents = sections.get('required_documents') or ''
    if documents:
        if not extracted.get('required_documents'):
            extracted['required_documents'] = clean_text(documents)
        if extracted.get('missions'):
            extracted['missions'] = _lines_without_block(
                extracted['missions'], documents
            )

    skills = sections.get('required_skills') or ''
    if skills and extracted.get('missions'):
        extracted['missions'] = _lines_without_block(
            extracted['missions'], skills
        )

    return extracted
