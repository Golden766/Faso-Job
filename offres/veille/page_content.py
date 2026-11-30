"""Lecture utile d'une page d'annonce.

Une page d'emploi contient beaucoup de choses qui ne sont pas
l'annonce : menus, publicites, commentaires, annonces voisines, boutons
de partage. Ce module isole le contenu de l'annonce avant l'extraction.

Ordre de priorite :

1. les donnees structurees Schema.org `JobPosting` (JSON-LD) ;
2. le contenu principal de la page (`main`, `article`, bloc d'offre) ;
3. les titres et le texte brut, en dernier recours.

Le module ne contourne rien : une page reservee aux abonnes, bloquee
par un CAPTCHA ou construite uniquement en JavaScript est signalee
comme telle. La veille ne force pas l'acces.
"""

import json
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .schema import (
    clean_country,
    clean_currency,
    clean_date,
    clean_decimal_amount,
    clean_text,
    clean_text_or_list,
    clean_time,
    clean_work_mode,
    normalize,
)

# Balises qui ne portent jamais le contenu de l'annonce.
_PARASITE_TAGS = (
    'script',
    'style',
    'noscript',
    'nav',
    'footer',
    'aside',
    'form',
    'iframe',
    'svg',
    'canvas',
    'button',
    'input',
    'select',
    'textarea',
    'template',
)

# Fragments de classes ou d'identifiants qui designent un element
# parasite. La comparaison se fait sur des mots separes pour ne pas
# ecarter un bloc « job-content » par exemple.
_PARASITE_WORDS = {
    'menu',
    'navbar',
    'navigation',
    'sidebar',
    'footer',
    'header',
    'cookie',
    'cookies',
    'consent',
    'banner',
    'pub',
    'pubs',
    'ads',
    'advert',
    'advertisement',
    'sponsor',
    'sponsors',
    'share',
    'sharing',
    'social',
    'comment',
    'comments',
    'related',
    'recommended',
    'recommendation',
    'newsletter',
    'breadcrumb',
    'pagination',
    'modal',
    'popup',
    'overlay',
    'subscribe',
    'subscription',
    'abonnement',
    'login',
    'connexion',
    'search',
    'recherche',
}

_MAIN_SELECTORS = (
    'main',
    '[role="main"]',
    'article',
    '.job-detail',
    '.job-details',
    '.job-description',
    '.job-offer',
    '.offre-detail',
    '.offre',
    '.job',
    '.entry-content',
    '.post-content',
    '.content',
)

_PAYWALL_MARKERS = (
    'abonnez vous',
    'reserve aux abonnes',
    'reservee aux abonnes',
    'contenu reserve',
    'article reserve',
    'acces reserve',
    'pour lire la suite',
    'se connecter pour lire',
    'connectez vous pour lire',
    'deja abonne',
    'exclusif abonnes',
    'offre premium',
    'contenu premium',
)

_JS_MARKERS = (
    'vous devez activer javascript',
    'activer javascript',
    'javascript est requis',
    'javascript est necessaire',
)


class PageContent:
    """Ce qu'une page d'annonce contient reellement."""

    def __init__(
        self,
        url='',
        final_url='',
        canonical_url='',
        title='',
        text='',
        structured=None,
        limitations=None,
        paywalled=False,
        js_required=False,
        site_name='',
    ):
        self.url = url
        self.final_url = final_url or url
        self.canonical_url = canonical_url
        self.title = title
        self.text = text
        self.structured = structured or {}
        self.limitations = limitations or []
        self.paywalled = paywalled
        self.js_required = js_required
        self.site_name = site_name

    @property
    def is_readable(self):
        """Indique si la page contient du texte analysable."""
        return bool(self.text.strip())

    def __repr__(self):
        return '<PageContent %s %s>' % (
            len(self.text),
            self.url or self.final_url,
        )


def parse_html(html):
    """Prepare le HTML pour la lecture."""
    try:
        return BeautifulSoup(html, 'lxml')
    except Exception:
        return BeautifulSoup(html, 'html.parser')


def html_to_text(value):
    """Rend un fragment HTML sous forme de texte lisible."""
    if not isinstance(value, str):
        return ''
    soup = parse_html(value)
    for tag in soup(_PARASITE_TAGS):
        tag.decompose()
    return clean_text(soup.get_text('\n', strip=True), 20000)


def _types(value):
    """Liste des types Schema.org d'un objet JSON-LD."""
    raw = value.get('@type') if isinstance(value, dict) else None
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return []


def _walk_json_ld(data):
    """Parcourt un document JSON-LD et rend chaque objet."""
    if isinstance(data, list):
        for item in data:
            yield from _walk_json_ld(item)
        return
    if not isinstance(data, dict):
        return
    yield data
    graph = data.get('@graph')
    if isinstance(graph, (list, dict)):
        yield from _walk_json_ld(graph)


def _json_ld_objects(soup):
    """Tous les objets JSON-LD lisibles d'une page."""
    objects = []
    for script in soup.find_all('script'):
        script_type = (script.get('type') or '').lower()
        if 'ld+json' not in script_type:
            continue
        raw = script.string or script.get_text() or ''
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        objects.extend(_walk_json_ld(data))
    return objects


def _first_job_posting(soup):
    """Premier objet `JobPosting` de la page, ou None."""
    for item in _json_ld_objects(soup):
        if any('jobposting' in value.lower() for value in _types(item)):
            return item
    return None


def _string_value(value):
    """Rend un texte a partir d'une valeur Schema.org simple ou composee."""
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        parts = [_string_value(item) for item in value]
        return ' ; '.join(part for part in parts if part)
    if isinstance(value, dict):
        for key in ('name', 'description', 'credentialCategory', 'value', 'text'):
            if value.get(key) not in (None, ''):
                return _string_value(value.get(key))
    return ''


def _address_parts(job_location):
    """Ville et pays d'un `jobLocation` Schema.org."""
    locations = job_location if isinstance(job_location, list) else [job_location]
    for location in locations:
        if not isinstance(location, dict):
            continue
        address = location.get('address')
        if isinstance(address, str):
            return address.strip(), ''
        if not isinstance(address, dict):
            continue
        locality = _string_value(address.get('addressLocality'))
        region = _string_value(address.get('addressRegion'))
        country = _string_value(address.get('addressCountry'))
        place = ', '.join(part for part in (locality, region) if part)
        return place, country
    return '', ''


def _salary_parts(base_salary):
    """Montants, devise et precision d'un `baseSalary` Schema.org."""
    if not isinstance(base_salary, dict):
        return None, None, '', ''
    currency = clean_currency(_string_value(base_salary.get('currency')))
    value = base_salary.get('value')
    minimum = maximum = None
    note = ''
    if isinstance(value, dict):
        minimum = clean_decimal_amount(
            value.get('minValue') or value.get('value')
        )
        maximum = clean_decimal_amount(
            value.get('maxValue') or value.get('value')
        )
        note = _string_value(value.get('unitText'))
    else:
        minimum = maximum = clean_decimal_amount(value)
        note = _string_value(base_salary.get('description'))
    if not note:
        note = _string_value(base_salary.get('description'))
    return minimum, maximum, currency, clean_text(note, 200)


def structured_job_posting(soup):
    """Transforme un `JobPosting` en champs Faso Job.

    Seules les informations ecrites dans les donnees structurees sont
    reprises. Une valeur absente reste absente.
    """
    posting = _first_job_posting(soup)
    if not posting:
        return {}

    location, country = _address_parts(posting.get('jobLocation'))
    salary_min, salary_max, currency, salary_note = _salary_parts(
        posting.get('baseSalary')
    )
    valid_through = _string_value(posting.get('validThrough'))
    location_type = _string_value(posting.get('jobLocationType'))
    work_mode = ''
    if 'telecommute' in normalize(location_type):
        work_mode = 'remote'

    structured = {
        'title': clean_text(_string_value(posting.get('title')), 250),
        'company_name': clean_text(
            _string_value(posting.get('hiringOrganization')), 200
        ),
        'description': html_to_text(_string_value(posting.get('description'))),
        'location': clean_text(location, 200),
        'employment_country': clean_country(country),
        'employment_type': clean_text(
            _string_value(posting.get('employmentType')), 100
        ),
        'work_mode': clean_work_mode(work_mode) if work_mode else '',
        'published_at': clean_date(_string_value(posting.get('datePosted'))),
        'deadline': clean_date(valid_through),
        'deadline_time': clean_time(valid_through),
        'salary_min': salary_min,
        'salary_max': salary_max,
        'salary_currency': currency,
        'salary_note': salary_note,
        'required_education': clean_text(
            _string_value(posting.get('educationRequirements')), 120
        ),
        'experience_required': clean_text(
            _string_value(posting.get('experienceRequirements')), 120
        ),
        'required_skills': clean_text_or_list(
            posting.get('skills'), 20000
        ),
    }
    return {
        key: value
        for key, value in structured.items()
        if value not in (None, '', [], {})
    }


def _element_words(element):
    """Mots de classe et d'identifiant d'un element."""
    values = []
    values.extend(element.get('class') or [])
    values.append(element.get('id') or '')
    return {
        word
        for value in values
        for word in re.split(r'[^a-z0-9]+', str(value).lower())
        if word
    }


def _is_parasite(element):
    """Indique si un element est un decor de page, pas l'annonce."""
    if element.name in _PARASITE_TAGS:
        return True
    # Un bloc qui porte le titre de l'annonce n'est pas un decor, meme
    # si sa classe contient « header » (frequent : « job-header »).
    if element.name in ('h1', 'h2', 'h3') or element.find('h1'):
        return False
    role = (element.get('role') or '').lower()
    if role in (
        'navigation',
        'banner',
        'contentinfo',
        'complementary',
        'search',
        'dialog',
    ):
        return True
    if element.get('aria-hidden') == 'true':
        return True
    return bool(_element_words(element) & _PARASITE_WORDS)


def _remove_parasites(soup):
    """Retire menus, publicites, commentaires et blocs sans rapport."""
    for element in list(soup.find_all(True)):
        if element.parent is None:
            continue
        if _is_parasite(element):
            element.decompose()


def _text_length(element):
    return len(element.get_text(' ', strip=True)) if element else 0


def _main_element(soup):
    """Choisit le bloc qui porte le plus probablement l'annonce."""
    candidates = []
    for selector in _MAIN_SELECTORS:
        candidates.extend(soup.select(selector))

    # Un bloc explicitement principal l'emporte, meme s'il est plus
    # court qu'un article voisin.
    for selector in ('main', '[role="main"]'):
        found = soup.select_one(selector)
        if found and _text_length(found) >= 80:
            return found

    if candidates:
        best = max(candidates, key=_text_length)
        if _text_length(best) >= 80:
            return best
    return soup.body or soup


def _page_title(soup, main, structured):
    """Titre de l'annonce, du plus fiable au moins fiable."""
    if structured.get('title'):
        return structured['title']
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
        if title:
            return title
    if main:
        heading = main.find('h1')
        if heading:
            title = heading.get_text(' ', strip=True)
            if title:
                return title
    heading = soup.find('h1')
    if heading:
        title = heading.get_text(' ', strip=True)
        if title:
            return title
    return ''


def _canonical_url(soup, base_url):
    """Adresse canonique declaree par la page, si elle existe."""
    for link in soup.find_all('link', href=True):
        rel = link.get('rel') or []
        if isinstance(rel, str):
            rel = [rel]
        if any('canonical' in str(value).lower() for value in rel):
            return urljoin(base_url, link['href'].strip())
    return ''


def _site_name(soup):
    """Nom du site declare par la page."""
    for attrs in (
        {'property': 'og:site_name'},
        {'name': 'application-name'},
        {'name': 'apple-mobile-web-app-title'},
    ):
        meta = soup.find('meta', attrs=attrs)
        if meta and meta.get('content'):
            return meta['content'].strip()
    return ''


def _limitations(soup, text, structured, script_count=None, has_roots=None):
    """Signale un paywall ou une page construite en JavaScript."""
    limitations = []
    paywalled = False
    js_required = False

    wanted = normalize(text)
    if any(marker in wanted for marker in _PAYWALL_MARKERS):
        paywalled = True
        limitations.append(
            'La page annonce un contenu reserve aux abonnes : seule la '
            'partie publique a ete lue, sans contournement.'
        )

    if script_count is None:
        script_count = len(soup.find_all('script'))
    if has_roots is None:
        has_roots = bool(soup.select('#root, #app, #__next, [data-reactroot]'))
    if any(marker in wanted for marker in _JS_MARKERS):
        js_required = True
    elif len(text) < 200 and (script_count >= 3 or has_roots):
        js_required = True
    if js_required:
        limitations.append(
            'La page semble construite en JavaScript : le texte lisible '
            'est incomplet. Un navigateur sans interface serait necessaire.'
        )

    if structured and not text:
        limitations.append(
            'Le texte visible est vide : seules les donnees structurees '
            'Schema.org ont ete lues.'
        )
    return limitations, paywalled, js_required


def extract_page_content(html, url='', final_url=''):
    """Lit une page d'annonce et isole son contenu utile."""
    soup = parse_html(html or '')
    structured = structured_job_posting(soup)
    canonical = _canonical_url(soup, final_url or url)
    site_name = _site_name(soup)
    script_count = len(soup.find_all('script'))
    has_roots = bool(soup.select('#root, #app, #__next, [data-reactroot]'))

    _remove_parasites(soup)
    main = _main_element(soup)
    title = _page_title(soup, main, structured)
    text = clean_text(main.get_text('\n', strip=True), 20000)
    if len(text) < 80 and structured.get('description'):
        text = structured['description']

    limitations, paywalled, js_required = _limitations(
        soup, text, structured, script_count=script_count, has_roots=has_roots
    )

    return PageContent(
        url=url,
        final_url=final_url or url,
        canonical_url=canonical,
        title=clean_text(title, 250),
        text=text,
        structured=structured,
        limitations=limitations,
        paywalled=paywalled,
        js_required=js_required,
        site_name=site_name,
    )
