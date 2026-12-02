"""Filtres de présentation pour les gabarits publics.

Ils ne modifient aucune valeur métier : le formatage sert uniquement
l'affichage des montants et de la date de publication.
"""

from decimal import Decimal, InvalidOperation

from django import template
from django.utils import timezone
from django.utils.timesince import timesince

register = template.Library()


@register.filter
def montant(value):
    """150000 -> « 150 000 » (séparateur de milliers français)."""
    if value is None or value == '':
        return ''
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return value
    return format(number, ',.0f').replace(',', ' ')


@register.filter
def publication(value):
    """« Publié à l'instant » la première minute, puis « Publié il y a … »."""
    if not value:
        return ''
    now = timezone.now()
    try:
        seconds = (now - value).total_seconds()
    except TypeError:
        return ''
    if seconds < 60:
        return "Publié à l'instant"
    return f"Publié il y a {timesince(value, now)}"
