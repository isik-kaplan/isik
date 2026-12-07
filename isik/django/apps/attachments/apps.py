from django.apps import AppConfig

from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class AttachmentsConfig(AppConfig):
    name = "isik.django.apps.attachments"
    label = "isik_attachments"
    verbose_name = gettext_lazy("Attachments")

    def ready(self):
        from isik.django.apps.attachments.libraries import import_libraries_module

        import_libraries_module()
