from django.apps import AppConfig

from isik._internal.translation import gettext_lazy
from isik.django.apps.exports.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class ExportsConfig(AppConfig):
    name = "isik.django.apps.exports"
    label = "isik_exports"
    verbose_name = gettext_lazy("Exports")

    def ready(self):
        from django.db.models.signals import post_delete

        from isik.django.apps.exports import checks  # noqa: F401 - registers the checks
        from isik.django.apps.exports.exporting import delete_zip
        from isik.django.apps.exports.registry import import_exported_module, register_isiks_own
        from isik.django.apps.exports.swapping import get_export_model

        register_isiks_own()
        import_exported_module()
        if get_export_model() is not None:
            post_delete.connect(delete_zip, sender=get_export_model())
