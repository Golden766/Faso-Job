"""Middleware de double authentification pour l administration.

Tant qu un membre de l equipe n a pas saisi son code TOTP dans la session
courante, l'acces a l'administration est dirige vers l'ecran de
verification. Un mot de passe vole ne suffit donc plus a publier une
annonce ou a modifier la liste noire.

Le middleware laisse passer :

- les ecran de connexion et de deconnexion ;
- l'ecran de verification lui-meme ;
- l'ecran d'activation (pour pouvoir activer sa protection) ;
- les comptes qui n'ont pas active la double authentification.
"""

from django.shortcuts import redirect
from django.urls import reverse
from django.core.cache import cache

# Chemins exempts de verification. Le middleware s execute avant la
# resolution des URL : on compare donc les chemins, pas les noms de vue.
EXEMPT_PATHS = (
    '/admin/securite/verification/',
    '/admin/login/',
    '/admin/logout/',
)


class TwoFactorRequiredMiddleware:
    """Exige un code TOTP valide pour chaque session d'administration."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == '/admin/login/' and request.method == 'POST':
            ip = request.META.get('REMOTE_ADDR') or 'unknown'
            username = request.POST.get('username', '')
            key = f'admin_login_attempts:{ip}:{username}'
            attempts = cache.get(key, 0)
            if attempts >= 10:
                return redirect(
                    f'{reverse("admin:login")}'
                    '?error=trop_essais'
                )

        if self._must_verify(request):
            return redirect(
                f'{reverse("two_factor_verify")}?next={request.get_full_path()}'
            )
        response = self.get_response(request)
        if request.path == '/admin/login/' and request.method == 'POST':
            ip = request.META.get('REMOTE_ADDR') or 'unknown'
            username = request.POST.get('username', '')
            key = f'admin_login_attempts:{ip}:{username}'
            if getattr(request, 'user', None) and request.user.is_authenticated:
                cache.delete(key)
            else:
                attempts = cache.get(key, 0)
                cache.set(key, attempts + 1, 15 * 60)
        return response

    def _must_verify(self, request):
        from .models import TwoFactorDevice

        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or not user.is_staff:
            return False

        # Seule l administration est protegee : le site public reste
        # accessible, la verification n concerne que le personnel.
        if not request.path.startswith('/admin/'):
            return False

        # Seul l'ecran de verification reste exempt. Les reglages restent
        # accessibles avant activation, mais exigent une verification lorsque
        # l'appareil est deja actif.
        if request.path in EXEMPT_PATHS:
            return False

        if request.path.startswith('/static/') or request.path.startswith('/media/'):
            return False

        device = TwoFactorDevice.objects.filter(user=user, is_active=True).first()
        if device is None:
            # La protection n'est pas activee pour ce compte.
            return False

        if request.session.get('two_factor_verified_user_id') == user.pk:
            return False

        return True
