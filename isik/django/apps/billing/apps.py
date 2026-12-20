from django.apps import AppConfig

from isik._internal.translation import gettext_lazy
from isik.django.apps.billing.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class BillingConfig(AppConfig):
    name = "isik.django.apps.billing"
    label = "isik_billing"
    verbose_name = gettext_lazy("Billing")

    def ready(self):
        from isik.django.apps.billing import checks  # noqa: F401 - registers the checks
        from isik.django.apps.billing.backends import declare_backend_source

        declare_backend_source()
