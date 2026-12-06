from django.apps import AppConfig

from isik._internal.translation import gettext_lazy
from isik.django.apps.documents.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class DocumentsConfig(AppConfig):
    name = "isik.django.apps.documents"
    label = "isik_documents"
    verbose_name = gettext_lazy("Documents")
