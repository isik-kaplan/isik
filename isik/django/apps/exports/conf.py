"""
`ISIK['DJANGO']['EXPORTS']`, the setting the exports app reads:

    ISIK['DJANGO']['EXPORTS'] = {
        "MODEL": "privacy.DataExport",
        "STORAGE": "private",
        "EVERY": timedelta(days=1),
        "KEEP_FOR": "privacy.site_decides.export_kept_for",
        "EXPORTED": "privacy.exported",
        "SECRET_FIELDS": ["encrypted_fields.fields.EncryptedCharField"],
    }

MODEL, STORAGE, EVERY and KEEP_FOR are required while the app is installed. EVERY, KEEP_FOR and GIVE_UP_AFTER are each
a timedelta, or a callable taking nothing and answering one, or its dotted path - asked each time they're needed, for a
period a project keeps where staff change it. Keys this module doesn't know are refused by a system check, `isik.E036`.
"""

from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from isik._internal.translation import gettext as _
from isik.django.conf import django_area


AREA = "ISIK['DJANGO']['EXPORTS']"
# MODEL - the project's export model, "app_label.Model" - is read by swapping.py.
KEYS = (
    "MODEL",
    # The storage alias the zips are written to - a private one: a zip is a person's data.
    "STORAGE",
    # The shortest time between one asker's exports of a person - the person's own, or staff's for them.
    "EVERY",
    # How long a ready zip is kept before the sweep deletes it.
    "KEEP_FOR",
    # How long a build may run before the sweep calls it failed - None, unless set, for never.
    "GIVE_UP_AFTER",
    # What writes a zip: a class or its dotted path - backends.Zip unless set, or a subclass of it.
    "BACKEND",
    # The module registering the project's models with exported(); imported when it's ready.
    "EXPORTED",
    # Field classes, or their dotted paths, whose values are secrets - left out unless a registration names them.
    "SECRET_FIELDS",
)
REQUIRED = ("MODEL", "STORAGE", "EVERY", "KEEP_FOR")
PERIODS = ("EVERY", "KEEP_FOR", "GIVE_UP_AFTER")
DEFAULTS = {"BACKEND": "isik.django.apps.exports.backends.Zip", "SECRET_FIELDS": ()}


def configured():
    """`ISIK['DJANGO']['EXPORTS']` as the project set it."""
    area = django_area("EXPORTS")
    return area if isinstance(area, dict) else {}


def setting(name):
    """`name`'s value: the project's, else its default, else None."""
    return configured().get(name, DEFAULTS.get(name))


def _imported(value):
    return import_string(value) if isinstance(value, str) else value


def period_hook(name):
    """The period `name` as given - a timedelta, a callable, or None - imported when it's a dotted path."""
    return _imported(setting(name))


def period(name):
    """
    The period `name` now: its timedelta, or what its callable answers - refused unless a timedelta of none or more.
    None where it's unset.
    """
    value = period_hook(name)
    value = value() if callable(value) else value
    if value is not None and (not isinstance(value, timedelta) or value < timedelta(0)):
        raise ImproperlyConfigured(
            _("%(area)s['%(name)s'] answered %(value)r - it answers a timedelta of none or more.")
            % {"area": AREA, "name": name, "value": value}
        )
    return value


def backend():
    """The BACKEND, made."""
    return _imported(setting("BACKEND"))()


def secret_fields():
    """The SECRET_FIELDS classes, imported."""
    return tuple(_imported(each) for each in setting("SECRET_FIELDS"))
