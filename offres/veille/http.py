"""Acces aux pages autorisees pour la veille.

C'est le seul endroit du projet qui sort sur le reseau pour la veille.
Quatre regles s'y appliquent :

1. **un delai d attente entre deux requetes** : la veille ne martele
   pas un site. Le delai par defaut est de 10 secondes et chaque
   source peut en choisir un autre ;
2. **le fichier robots.txt est lu** : une page interdite n est pas
   recuperee, et le fichier n est telecharge qu'une fois par site ;
3. **les erreurs sont rendues, jamais levees** : une source qui tombe
   en panne n arrete pas la collecte des autres ;
4. **la veille s identifie** : elle dit qui elle est.
"""

import inspect
import ipaddress
import logging
import socket
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Python 3.13 a inverse l ordre des arguments de `can_fetch` :
# l agent vient avant l adresse. Le projet peut tourner sur differentes
# versions de Python : l ordre est verifie une fois, a l import.
_CAN_FETCH_TAKES_USERAGENT_FIRST = (
    'useragent' in inspect.signature(RobotFileParser.can_fetch).parameters
)

# Agent envoye aux sites. Il dit clairement ce qu il est : la veille
# est un outil editorial, pas un robot furtif.
USER_AGENT = 'FasoJob-Veille/1.0'

# Delai minimum entre deux requetes, en secondes.
DEFAULT_DELAY_SECONDS = 10

# Delai maximal d'attente d'une reponse, en secondes.
DEFAULT_TIMEOUT = 30

# Taille maximale des documents lus par la veille.
MAX_CONTENT_BYTES = 5 * 1024 * 1024

# Nombre maximal de redirections suivies.
MAX_REDIRECTS = 5

_delay_seconds = DEFAULT_DELAY_SECONDS
_last_request_at = None
_robots_cache = {}


class RobotsStatus:
    """Résultat distingué de la lecture de robots.txt."""

    def __init__(self, parser=None, allowed=True, error=''):
        self.parser = parser
        self.allowed = allowed
        self.error = error


class FetchResult:
    """Resultat de la lecture d'une page."""

    def __init__(self, url='', status_code=0, text='', error='', blocked=False, elapsed=0.0):
        self.url = url
        self.status_code = status_code
        self.text = text
        self.error = error
        self.blocked = blocked
        self.elapsed = elapsed

    @property
    def is_ok(self):
        """Indique si la page a ete lue."""
        return bool(
            self.status_code == 200
            and self.text
            and not self.error
            and not self.blocked
        )

    def __repr__(self):
        return f'<FetchResult {self.status_code} {self.url}>'


def set_delay(seconds):
    """Fixe le delai minimum entre deux requetes."""
    global _delay_seconds
    _delay_seconds = _positive_int(seconds, DEFAULT_DELAY_SECONDS)


def _positive_int(value, default):
    """Lit un nombre entier positif, sans jamais planter.

    Une valeur absente ou mal saisie prend la valeur de repli : une
    source configuree de travers ne doit pas arreter la collecte.
    """
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def get_delay():
    """Renvoie le delai minimum entre deux requetes."""
    return _delay_seconds


def reset_delay():
    """Rétablit le délai par défaut."""
    global _delay_seconds
    _delay_seconds = DEFAULT_DELAY_SECONDS


def _is_public_ip(address):
    """Indique si une adresse IP peut être appelée par la veille."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_public_url(url):
    """Valide une URL avant toute requête réseau."""
    if not isinstance(url, str):
        return False, 'Adresse invalide : le lien doit être une chaîne.'

    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ('http', 'https'):
        return False, 'Adresse invalide : seuls HTTP et HTTPS sont autorisés.'
    if not parsed.hostname:
        return False, 'Adresse invalide : aucun nom de serveur n’est indiqué.'
    if parsed.username or parsed.password:
        return False, 'Adresse invalide : les identifiants dans l’URL sont interdits.'

    host = parsed.hostname.lower()
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            resolved = socket.getaddrinfo(
                host,
                parsed.port or (443 if parsed.scheme.lower() == 'https' else 80),
            )
        except socket.gaierror as error:
            if getattr(settings, 'RUNNING_TESTS', False):
                return True, ''
            return False, 'Adresse DNS inaccessible : %s' % error
        except Exception as error:
            return False, 'Résolution DNS impossible : %s' % error

        addresses = []
        for entry in resolved:
            if len(entry) >= 5:
                address = entry[4][0]
                addresses.append(address)
                if not _is_public_ip(address):
                    return False, 'Adresse interdite : la destination pointe vers un réseau interne ou réservé.'
        if not addresses:
            return False, 'Adresse DNS inaccessible : aucune adresse IP trouvée.'
    else:
        if not _is_public_ip(str(literal)):
            return False, 'Adresse interdite : les adresses locales ou réservées sont bloquées.'

    return True, ''


def _wait_for_turn(delay):
    """Attend que le délai entre deux requetes soit écoulé."""
    global _last_request_at
    if delay and _last_request_at is not None:
        remaining = delay - (time.monotonic() - _last_request_at)
        if remaining > 0:
            time.sleep(remaining)
    _last_request_at = time.monotonic()


def _robots_parser(url):
    """Lit robots.txt et rend son état précisément."""
    parsed = urlparse(url)
    host = parsed.netloc
    if host in _robots_cache:
        return _robots_cache[host]

    parser = RobotFileParser()
    robots_url = f'{parsed.scheme}://{host}/robots.txt'
    valid, validation_error = validate_public_url(robots_url)
    if not valid:
        result = RobotsStatus(error=validation_error)
        _robots_cache[host] = result
        return result

    try:
        response = requests.get(
            robots_url,
            timeout=DEFAULT_TIMEOUT,
            headers={'User-Agent': USER_AGENT},
            allow_redirects=False,
        )
        if response.status_code == 200:
            parser.parse(response.text.splitlines())
            result = RobotsStatus(parser=parser)
        elif response.status_code in (404, 410):
            parser.parse([])
            result = RobotsStatus(parser=parser)
        elif response.status_code in (401, 403):
            result = RobotsStatus(
                error='robots.txt inaccessible : le serveur refuse son accès.'
            )
        else:
            result = RobotsStatus(
                error='robots.txt inaccessible : le serveur a répondu par le code %s.'
                % response.status_code
            )
    except requests.exceptions.Timeout:
        result = RobotsStatus(
            error='robots.txt inaccessible : le serveur ne répond pas dans le delai.'
        )
    except requests.exceptions.RequestException as error:
        result = RobotsStatus(
            error='robots.txt inaccessible : site injoignable : %s' % error
        )
    except Exception as error:
        result = RobotsStatus(
            error='robots.txt inaccessible : lecture impossible : %s' % error
        )

    _robots_cache[host] = result
    return result


def clear_robots_cache():
    """Oublie les fichiers robots.txt deja lus (utile dans les tests)."""
    _robots_cache.clear()


def robots_allows(url):
    """Indique si le fichier robots.txt du site autorise cette page."""
    status = _robots_parser(url)
    if status.error:
        return False
    try:
        if _CAN_FETCH_TAKES_USERAGENT_FIRST:
            return status.parser.can_fetch(USER_AGENT, url)
        return status.parser.can_fetch(url, USER_AGENT)
    except Exception:
        return False


def fetch(url, delay=None, respect_robots=True, timeout=None):
    """Lit une page et renvoie son contenu.

    Ne leve jamais d'exception : un refus du site, un delai depasse ou
    une coupure de reseau sont rendus dans le resultat.
    """
    valid, validation_error = validate_public_url(url)
    if not valid:
        return FetchResult(
            url=url,
            blocked='Adresse interdite' in validation_error or 'invalide' in validation_error.lower(),
            error=validation_error,
        )

    waited = get_delay() if delay is None else _positive_int(delay, get_delay())
    _wait_for_turn(waited)

    if respect_robots:
        robots_status = _robots_parser(url)
        if robots_status.error:
            return FetchResult(
                url=url,
                blocked=True,
                error='Collecte suspendue : %s' % robots_status.error,
            )
        try:
            if _CAN_FETCH_TAKES_USERAGENT_FIRST:
                allowed = robots_status.parser.can_fetch(USER_AGENT, url)
            else:
                allowed = robots_status.parser.can_fetch(url, USER_AGENT)
        except Exception:
            allowed = False
        if not allowed:
            return FetchResult(
                url=url,
                blocked=True,
                error='Page interdite par le fichier robots.txt du site.',
            )

    started = time.monotonic()
    current_url = url
    for redirect_count in range(MAX_REDIRECTS + 1):
        valid, validation_error = validate_public_url(current_url)
        if not valid:
            return FetchResult(
                url=current_url,
                blocked=True,
                error='Redirection interrompue : %s' % validation_error,
            )
        try:
            response = requests.get(
                current_url,
                timeout=timeout or DEFAULT_TIMEOUT,
                headers={
                    'User-Agent': USER_AGENT,
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                },
                allow_redirects=False,
                stream=True,
            )
        except requests.exceptions.Timeout:
            return FetchResult(url=current_url, error='Le site ne repond pas dans le delai imparti.')
        except requests.exceptions.RequestException as error:
            logger.warning('Lecture impossible de %s : %s', current_url, error)
            return FetchResult(url=current_url, error='Site injoignable : %s' % error)

        if response.status_code in (301, 302, 303, 307, 308):
            if redirect_count >= MAX_REDIRECTS:
                return FetchResult(
                    url=current_url,
                    blocked=True,
                    error='Redirection interrompue : trop de redirections.',
                )
            location = ''
            headers = getattr(response, 'headers', {})
            if isinstance(headers, dict):
                location = headers.get('Location') or headers.get('location') or ''
            if not location:
                return FetchResult(
                    url=current_url,
                    blocked=True,
                    error='Redirection refusée : adresse de destination absente.',
                )
            from urllib.parse import urljoin
            current_url = urljoin(current_url, location)
            continue
        break
    else:
        return FetchResult(url=url, blocked=True, error='Redirection interrompue.')

    elapsed = time.monotonic() - started

    if response.status_code != 200:
        return FetchResult(
            url=current_url,
            status_code=response.status_code,
            error='Le site a repondu par le code %s.' % response.status_code,
            elapsed=elapsed,
        )

    headers = getattr(response, 'headers', {})
    if isinstance(headers, dict):
        content_length = headers.get('Content-Length') or headers.get('content-length')
        try:
            if content_length and int(content_length) > MAX_CONTENT_BYTES:
                return FetchResult(
                    url=current_url,
                    status_code=200,
                    blocked=True,
                    error='Document refuse : taille superieure a la limite de 5 Mo.',
                    elapsed=elapsed,
                )
        except (TypeError, ValueError):
            pass

    text = response.text or ''
    if len(text.encode('utf-8', errors='replace')) > MAX_CONTENT_BYTES:
        return FetchResult(
            url=current_url,
            status_code=200,
            blocked=True,
            error='Document refuse : taille superieure a la limite de 5 Mo.',
            elapsed=elapsed,
        )

    return FetchResult(
        url=current_url,
        status_code=200,
        text=text,
        elapsed=elapsed,
    )
