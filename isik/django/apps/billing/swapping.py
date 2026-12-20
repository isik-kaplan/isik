"""
The subscription model's swappable setting and its getter. The model is always the project's own
(`AbstractSubscription`), named by `ISIK['DJANGO']['BILLING']['SUBSCRIPTION_MODEL']` - there's none until it
declares one.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


SUBSCRIPTION_MODEL = "ISIK_BILLING_SUBSCRIPTION_MODEL"


def set_defaults():
    """Gives `ISIK_BILLING_SUBSCRIPTION_MODEL` what `ISIK['DJANGO']['BILLING']` names."""
    give_swappable_settings("BILLING", (SUBSCRIPTION_MODEL,))


def get_subscription_model():
    """The project's subscription model - None when it declares none."""
    name = getattr(settings, SUBSCRIPTION_MODEL, None)
    return apps.get_model(name) if name else None
