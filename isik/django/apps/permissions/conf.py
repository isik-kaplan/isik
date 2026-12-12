"""
`ISIK['DJANGO']['PERMISSIONS']`, what the permissions app reads - a dict of the keys below, each None where it isn't
set. Keys this module doesn't know are refused by a system check.
"""

from functools import cache

from django.utils.module_loading import import_string

from isik.django.conf import django_area


KEYS = (
    # The project's PermissionDeclarations class, by its dotted path - what the app writes after migrate, and what
    # PermissionsBackend answers by.
    "DECLARATIONS",
    # f() -> a context manager entered around deleting the rows no longer declared - one letting a delete past a
    # trigger refusing it, say - by its dotted path. None enters nothing.
    "DELETING_STALE",
)


def configured():
    """`ISIK['DJANGO']['PERMISSIONS']` as the project set it."""
    return django_area("PERMISSIONS") or {}


def setting(name):
    """`name`'s value - a dotted path imported - or None where it isn't set."""
    value = configured().get(name)
    return import_string(value) if isinstance(value, str) else value


def vocabulary():
    """
    The `PermissionVocabulary` of `DECLARATIONS` - raising `ImproperlyConfigured` where none is named, or it can't be
    one.
    """
    return _vocabulary_of(configured().get("DECLARATIONS"))


@cache
def _vocabulary_of(declarations):
    from django.core.exceptions import ImproperlyConfigured

    from isik._internal.translation import gettext as _
    from isik.django.apps.permissions.declarations import PermissionDeclarations, PermissionVocabulary

    if declarations is None:
        raise ImproperlyConfigured(
            _(
                "ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] names no PermissionDeclarations class - name the "
                "project's."
            )
        )
    try:
        found = import_string(declarations) if isinstance(declarations, str) else declarations
    except ImportError as error:
        raise ImproperlyConfigured(
            _("ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] can't be imported - %(error)s.") % {"error": error}
        ) from error
    if not (isinstance(found, type) and issubclass(found, PermissionDeclarations)):
        raise ImproperlyConfigured(
            _("ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] is %(found)r, not a PermissionDeclarations class.")
            % {"found": found}
        )
    return PermissionVocabulary(found.declared())
