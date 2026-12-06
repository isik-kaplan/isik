"""
The document models' swappable settings, and the getters reading them - `get_document_model()`,
`get_document_version_model()` and `get_document_text_model()`. Each setting names an `"app_label.Model"`; unset,
it names the model isik ships. A project owning one subclasses its abstract base (`bases.py`) and names it in
`ISIK['DJANGO']['DOCUMENTS']` - `DOCUMENT_MODEL`, `VERSION_MODEL`, `TEXT_MODEL`.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


DOCUMENT_MODEL = "ISIK_DOCUMENTS_DOCUMENT_MODEL"
VERSION_MODEL = "ISIK_DOCUMENTS_VERSION_MODEL"
TEXT_MODEL = "ISIK_DOCUMENTS_TEXT_MODEL"

DEFAULTS = {
    DOCUMENT_MODEL: "isik_documents.Document",
    VERSION_MODEL: "isik_documents.DocumentVersion",
    TEXT_MODEL: "isik_documents.DocumentText",
}


def set_defaults():
    """Gives each swappable setting what `ISIK['DJANGO']['DOCUMENTS']` names, else its default."""
    give_swappable_settings("DOCUMENTS", DEFAULTS)
    for name, default in DEFAULTS.items():
        if not hasattr(settings, name):
            setattr(settings, name, default)


def model_name(setting):
    """The `"app_label.Model"` the swappable `setting` names - for a key to it, declared at class definition."""
    return getattr(settings, setting)


def get_document_model():
    """The document model: `ISIK_DOCUMENTS_DOCUMENT_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, DOCUMENT_MODEL))


def get_document_version_model():
    """The document version model: `ISIK_DOCUMENTS_VERSION_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, VERSION_MODEL))


def get_document_text_model():
    """The document text model: `ISIK_DOCUMENTS_TEXT_MODEL`'s, else isik's."""
    return apps.get_model(getattr(settings, TEXT_MODEL))
