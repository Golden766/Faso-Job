# Faso Job

Plateforme Django monolithique de consultation, proposition, vérification et
signalement d'offres d'emploi au Burkina Faso.

## Installation locale

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py runserver
```

## Production

Configurer obligatoirement :

- `DJANGO_ENV=production`
- `SECRET_KEY`
- `TWO_FACTOR_KEY`
- `ALLOWED_HOSTS`
- `USE_POSTGRES=True`
- `DATABASE_URL` ou les variables `DB_*`
- `BACKUP_ROOT`
- `EMAIL_*`
- `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`,
  `CSRF_COOKIE_SECURE=True` et `SECURE_HSTS_SECONDS` après validation HTTPS

Puis exécuter :

```powershell
python manage.py migrate
python manage.py createcachetable
python manage.py collectstatic --noinput
python manage.py check --deploy
gunicorn plateforme_offres.wsgi:application --bind 0.0.0.0:8000
```

Les fichiers `media/` ne doivent pas être servis directement par le serveur
web public. Les sauvegardes doivent rester hors des dossiers statiques.

## Tests

```powershell
python manage.py test
```
