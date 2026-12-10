from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from offres.models import OfferReport


class Command(BaseCommand):
    help = 'Supprime les preuves de signalement apres la duree de conservation.'

    def handle(self, *args, **options):
        days = int(getattr(settings, 'EVIDENCE_RETENTION_DAYS', 365))
        cutoff = timezone.now() - timezone.timedelta(days=days)
        deleted = 0
        for report in OfferReport.objects.exclude(evidence='').filter(created_at__lt=cutoff):
            if report.evidence:
                report.evidence.delete(save=False)
                report.evidence = ''
                report.save(update_fields=['evidence'])
                deleted += 1
        self.stdout.write(self.style.SUCCESS(f'{deleted} preuve(s) supprimee(s).'))
