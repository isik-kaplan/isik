"""
The attachment libraries, declared in code - like the permission vocabulary, so nothing names a library that isn't
there. The project declares each in the module `ISIK['DJANGO']['ATTACHMENTS']['LIBRARIES']` names:

    LEGAL = declare_library(
        "legal",
        label=_("Legal documents"),
        add_permission="documents.manage_legal",
        content_types=["image/png", "image/jpeg"],
        max_size=5 * 1024 * 1024,
        sweep_after=timedelta(days=1),
    )
    SHARED = declare_library("shared", label=_("Shared"), add_permission="attachments.add_shared")

A file sits in any number of libraries, and each library's rules hold for it: it's of each one's content types and
within each one's size, adding it to a library or taking it out asks that library's permission, and it's swept once
unused only where every library it's in sweeps, after the longest of their delays.
"""

from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured

from isik._internal.translation import gettext as _


@dataclass(frozen=True)
class Library:
    """
    One declared library. Each rule left None holds nothing back: `add_permission` - the permission adding a file
    to it and taking one out asks of a person - `content_types`, `max_size` in bytes, and `sweep_after`, how long a
    file in it stays unused before it's swept (None keeps it).
    """

    key: str
    label: object = None
    add_permission: str | None = None
    content_types: tuple | None = None
    max_size: int | None = None
    sweep_after: timedelta | None = None

    def __str__(self):
        return self.key


class _EveryLibrary:
    """Every declared library - what a field allowing any of them is given."""

    def __repr__(self):
        return "EVERY_LIBRARY"


EVERY_LIBRARY = _EveryLibrary()

# Every declared library, by key, in the order declared.
libraries = {}


def declare_library(key, *, label=None, add_permission=None, content_types=None, max_size=None, sweep_after=None):
    """Declares the library `key` and returns it. A key declared twice is refused."""
    if key in libraries:
        raise ImproperlyConfigured(_("A library called %(key)s is declared already.") % {"key": key})
    libraries[key] = Library(
        key,
        label=label,
        add_permission=add_permission,
        content_types=None if content_types is None else tuple(content_types),
        max_size=max_size,
        sweep_after=sweep_after,
    )
    return libraries[key]


def import_libraries_module():
    """Imports the module `ISIK['DJANGO']['ATTACHMENTS']['LIBRARIES']` names, declaring the project's libraries."""
    from importlib import import_module

    from isik.django.conf import django_setting

    module = django_setting("ATTACHMENTS", "LIBRARIES")
    if module:
        import_module(module)


def library(key):
    """The library declared as `key` - a `Library` or its key - refusing one never declared."""
    try:
        return libraries[str(key)]
    except KeyError:
        raise ImproperlyConfigured(_("No library called %(key)s is declared.") % {"key": key}) from None


def keys_of(allowed):
    """The keys of the libraries `allowed` names - a list of libraries or keys, or `EVERY_LIBRARY`."""
    if allowed is EVERY_LIBRARY:
        return set(libraries)
    return {library(each).key for each in allowed}
