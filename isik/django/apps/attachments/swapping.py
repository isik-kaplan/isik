"""
The attachment models' swappable settings, and the getters reading them - `get_attachment_model()` and
`get_attachment_use_model()`. Each setting names an `"app_label.Model"`; unset, it names the model isik ships. A
project owning one subclasses its abstract base (`bases.py`) and names it in `ISIK['DJANGO']['ATTACHMENTS']` -
`ATTACHMENT_MODEL`, `USE_MODEL`.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


ATTACHMENT_MODEL = "ISIK_ATTACHMENTS_ATTACHMENT_MODEL"
USE_MODEL = "ISIK_ATTACHMENTS_USE_MODEL"

DEFAULTS = {ATTACHMENT_MODEL: "isik_attachments.Attachment", USE_MODEL: "isik_attachments.AttachmentUse"}


def set_defaults():
    """Gives each swappable setting what `ISIK['DJANGO']['ATTACHMENTS']` names, else its default."""
    give_swappable_settings("ATTACHMENTS", DEFAULTS)
    for name, default in DEFAULTS.items():
        if not hasattr(settings, name):
            setattr(settings, name, default)


def model_name(setting):
    """The `"app_label.Model"` the swappable `setting` names - for a key to it, declared at class definition."""
    return getattr(settings, setting)


def get_attachment_model():
    """The attachment model: `ISIK_ATTACHMENTS_ATTACHMENT_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, ATTACHMENT_MODEL))


def get_attachment_use_model():
    """The model saying which row's text shows which attachment: `ISIK_ATTACHMENTS_USE_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, USE_MODEL))
