"""
The reference use model's swappable setting, and the getter reading it - `get_reference_use_model()`. The setting
names an `"app_label.Model"`; unset, it names the model isik ships. A project owning it subclasses
`AbstractReferenceUse` (`bases.py`) and names it in `ISIK['DJANGO']['REFERENCES']['USE_MODEL']`.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


USE_MODEL = "ISIK_REFERENCES_USE_MODEL"

DEFAULTS = {USE_MODEL: "isik_references.ReferenceUse"}


def set_defaults():
    """Gives the swappable setting what `ISIK['DJANGO']['REFERENCES']` names, else its default."""
    give_swappable_settings("REFERENCES", DEFAULTS)
    if not hasattr(settings, USE_MODEL):
        setattr(settings, USE_MODEL, DEFAULTS[USE_MODEL])


def get_reference_use_model():
    """The model saying which row's rich text names which row: `ISIK_REFERENCES_USE_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, USE_MODEL))
