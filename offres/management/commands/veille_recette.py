"""Recette sûre d'une source réelle de veille.

Cette commande lit une source sans collecter les offres ni modifier la base.
Elle sert à valider une première source avant toute surveillance élargie.
"""

from django.core.management.base import BaseCommand, CommandError

from offres.models import Source
from offres.veille import collectors, http


class Command(BaseCommand):
    help = 'Teste une source réelle sans collecter ni modifier les données.'

    def add_arguments(self, parser):
        parser.add_argument('--source', default='', help='Nom de la source enregistrée.')
        parser.add_argument('--url', default='', help='URL à tester directement.')
        parser.add_argument(
            '--minimum',
            type=int,
            default=2,
            help='Nombre minimal de blocs répétés pour proposer un sélecteur.',
        )

    def handle(self, *args, **options):
        url = (options.get('url') or '').strip()
        source_name = (options.get('source') or '').strip()
        source = None

        if not url and source_name:
            source = Source.objects.filter(name__iexact=source_name).first()
            if source is None:
                raise CommandError('Aucune source nommée « %s ».' % source_name)
            url = (
                (source.watch_config or {}).get('url')
                if isinstance(source.watch_config, dict)
                else ''
            ) or source.url

        if not url:
            raise CommandError(
                'Indiquez --url ou --source avec une adresse enregistrée.'
            )

        if source is not None:
            self.stdout.write('Source : %s' % source.name)
            self.stdout.write('Etat : %s' % source.get_status_display())
            self.stdout.write(
                'Autorisation : %s'
                % source.get_authorization_status_display()
            )
            self.stdout.write(
                'Collecte surveillée : %s'
                % ('oui' if source.is_watched else 'non')
            )
            self.stdout.write(
                'Méthode : %s'
                % (source.get_collection_method_display() or 'non définie')
            )
            if not source.authorization_note:
                self.stdout.write(
                    self.style.WARNING(
                        'Autorisation écrite : manquante'
                    )
                )
            else:
                self.stdout.write('Autorisation écrite : présente')

        self.stdout.write('URL testée : %s' % url)
        fetch = http.fetch(url)
        if not fetch.is_ok:
            raise CommandError(
                'Lecture impossible : %s' % (
                    fetch.error or 'réponse HTTP non exploitable'
                )
            )

        self.stdout.write(self.style.SUCCESS('Lisibilité : page lue'))
        if source is not None:
            self.stdout.write(
                'Automatisation autorisée : %s'
                % ('oui' if source.is_watchable else 'non')
            )

        minimum = max(1, int(options['minimum'] or 2))
        proposals = collectors.candidate_selectors(
            fetch.text,
            minimum=minimum,
        )
        if not proposals:
            self.stdout.write(
                self.style.WARNING(
                    'Sélecteur : aucun bloc répétitif trouvé'
                )
            )
            return

        self.stdout.write('Sélecteurs possibles :')
        for selector, count, sample in proposals[:10]:
            self.stdout.write(
                '  %d élément(s) — %s'
                % (count, selector)
            )
            first_line = next(
                (
                    line.strip()[:110]
                    for line in (sample or '').splitlines()
                    if line.strip()
                ),
                '',
            )
            if first_line:
                safe_line = first_line.encode(
                    'ascii',
                    errors='replace',
                ).decode('ascii')
                self.stdout.write('      %s' % safe_line)
