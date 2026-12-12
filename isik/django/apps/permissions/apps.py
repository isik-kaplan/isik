from django.apps import AppConfig
from django.db.models.signals import post_migrate

from isik._internal.translation import gettext_lazy


def write_after_migrating(sender, using, **kwargs):
    """`migrate` writes the declared permissions - `ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS']`'s."""
    from contextlib import nullcontext

    from isik.django.apps.permissions import conf
    from isik.django.apps.permissions.rows import sync_permissions

    ignore = conf.setting("DELETING_STALE") or nullcontext
    sync_permissions(conf.vocabulary().by_name.values(), ignore=ignore, using=using)


class PermissionsConfig(AppConfig):
    """
    Wires the declared permissions in: Django's own aren't written, and the declared ones are after each `migrate`.
    A project doing it in its own `ready()` - writing a realm's each, say - calls `disconnect_default_permissions()`
    and `sync_permissions()` itself instead of installing the app.
    """

    name = "isik.django.apps.permissions"
    label = "isik_permissions"
    verbose_name = gettext_lazy("Permissions")

    def ready(self):
        from isik.django.apps.permissions import checks  # noqa: F401 - registers the checks
        from isik.django.apps.permissions.rows import disconnect_default_permissions

        disconnect_default_permissions()
        # Bound to the app: post_migrate is sent once for each app with models.
        post_migrate.connect(write_after_migrating, sender=self, dispatch_uid="isik_permissions_write")
