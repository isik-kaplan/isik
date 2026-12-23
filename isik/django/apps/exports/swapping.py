"""
The export model's swappable setting and its getter. The model is always the project's own (`AbstractDataExport`),
named by `ISIK['DJANGO']['EXPORTS']['MODEL']` - there's none until it declares one.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


EXPORT_MODEL = "ISIK_EXPORTS_MODEL"


def set_defaults():
    """Gives `ISIK_EXPORTS_MODEL` what `ISIK['DJANGO']['EXPORTS']` names."""
    give_swappable_settings("EXPORTS", (EXPORT_MODEL,))


def get_export_model():
    """The project's export model - None when it declares none."""
    name = getattr(settings, EXPORT_MODEL, None)
    return apps.get_model(name) if name else None
