from django.apps import AppConfig

from isik._internal.translation import gettext_lazy
from isik.django.apps.references.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class ReferencesConfig(AppConfig):
    name = "isik.django.apps.references"
    label = "isik_references"
    verbose_name = gettext_lazy("References")

    def ready(self):
        from isik.django.apps.common.apps import import_references
        from isik.django.apps.references.uses import watch_targets

        # The kinds are registered as the common app is ready - whichever of the two is first.
        import_references()
        watch_targets()
