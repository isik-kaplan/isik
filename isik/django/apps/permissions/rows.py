"""
The `auth_permission` rows the declared permissions are kept in - each under `auth.Permission`'s own content type,
standing in for the model none of them is about (the column takes no null), its codename the permission's name.
"""

from contextlib import nullcontext

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models.signals import post_migrate

from isik._internal.translation import gettext as _


# What django.contrib.auth connects its create_permissions under.
CREATE_PERMISSIONS = "django.contrib.auth.management.create_permissions"

# Whether this process stopped it already.
_stopped = set()


# The rows under the sentinel, by its natural key - never a cached id, which is one realm's where a project keeps a
# content type table in each.
UNDER_SENTINEL = {"content_type__app_label": "auth", "content_type__model": "permission"}


def sentinel(using=DEFAULT_DB_ALIAS):
    """The content type the rows are under - `auth.Permission`'s own, made where it's missing."""
    # Read afresh: the cache is per database, and a realm's table may differ from the one it was filled from.
    ContentType.objects.clear_cache()
    return ContentType.objects.db_manager(using).get_for_model(Permission)


def rows_named(names, using=DEFAULT_DB_ALIAS):
    """The rows of `names` - to grant them to a person or a group."""
    return Permission.objects.using(using).filter(**UNDER_SENTINEL, codename__in=[str(name) for name in names])


def names_of(grants):
    """
    The names of `grants` - a person's or a group's permissions, as granted - sorted. Read off the rows, rather than
    `get_user_permissions()`, which answers every one for a superuser.
    """
    return sorted(permission.codename for permission in grants.all())


def sync_permissions(declarations, *, ignore=nullcontext, using=DEFAULT_DB_ALIAS):
    """
    Writes `declarations` into `auth_permission`: a row for each one without, its label where it changed, and the
    rows of those no longer declared deleted, inside `ignore()`. Rows under any other content type are left alone.
    A project declaring permissions per realm passes `vocabulary.for_realm(realm)`.
    """
    under = sentinel(using)
    rows = Permission.objects.using(using)
    existing = {row.codename: row for row in rows.filter(content_type=under)}
    declared = {str(declaration): declaration for declaration in declarations}
    for name, declaration in declared.items():
        row = existing.get(name)
        if row is None:
            rows.create(content_type=under, codename=name, name=str(declaration.label))
        elif row.name != str(declaration.label):
            # Only the label: a project's trigger may hold a row's codename and content type as they are.
            row.name = str(declaration.label)
            row.save(using=using, update_fields=["name"])
    stale = [row.pk for name, row in existing.items() if name not in declared]
    if stale:
        # A savepoint inside: a delete refused rolls back to it before ignore() closes.
        with ignore(), transaction.atomic(using=using):
            rows.filter(pk__in=stale).delete()


def disconnect_default_permissions():
    """
    Stops `migrate` writing Django's own permissions - an add, change, delete and view one per model. Raises
    `ImproperlyConfigured` where Django's receiver isn't there to stop (django.contrib.auth installed after this
    app, or its receiver renamed), so they're never written unnoticed; a second call, once it's stopped, passes.
    """
    if post_migrate.disconnect(dispatch_uid=CREATE_PERMISSIONS):
        _stopped.add(CREATE_PERMISSIONS)
    elif CREATE_PERMISSIONS not in _stopped:
        raise ImproperlyConfigured(
            _(
                "Nothing is connected to post_migrate as %(uid)s, so Django's own permissions would be written - "
                "install django.contrib.auth before the app disconnecting it."
            )
            % {"uid": CREATE_PERMISSIONS}
        )
