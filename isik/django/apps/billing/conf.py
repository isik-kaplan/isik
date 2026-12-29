"""
`ISIK['DJANGO']['BILLING']`, the setting the billing app reads:

    ISIK['DJANGO']['BILLING'] = {
        "BACKEND": "isik.django.apps.billing.revenuecat.RevenueCat",
        "OPTIONS": {"SECRETS": [env("REVENUECAT_WEBHOOK_SECRET")]},
        "ENTITLEMENTS": {"pro": "pro"},
        "PRODUCTS": {"acme_pro_lifetime": ["pro"]},
        "LEEWAY": timedelta(days=1),
        "PERIODS": {"acme_pro_monthly": "monthly", "acme_pro_yearly": "yearly"},
        "SUBSCRIPTION_MODEL": "billing.Subscription",
    }

BACKEND, ENTITLEMENTS, LEEWAY and SUBSCRIPTION_MODEL are required while the app is installed. Keys this module
doesn't know are refused by a system check, `isik.E035`.
"""

from django.utils.module_loading import import_string

from isik.django.conf import django_area


# SUBSCRIPTION_MODEL - the project's subscription model, "app_label.Model" - is read by swapping.py.
KEYS = (
    # The backend turning the provider's webhooks into billing events, by its dotted path - a BillingBackend.
    "BACKEND",
    # The backend's own options, a dict - RevenueCat's SECRETS, say.
    "OPTIONS",
    # {the store's entitlement: the declared feature it grants}.
    "ENTITLEMENTS",
    # {product: [the declared features it grants]} - for an event naming no entitlements.
    "PRODUCTS",
    # How long past the store's expiry a grant lasts - a timedelta, so a renewal told late doesn't cut a payer off.
    "LEEWAY",
    # {product: its period} - what a subscription's period says, for display, as BillingBackend.period() reads it.
    "PERIODS",
    "SUBSCRIPTION_MODEL",
)
REQUIRED = ("BACKEND", "ENTITLEMENTS", "LEEWAY", "SUBSCRIPTION_MODEL")


def configured():
    """`ISIK['DJANGO']['BILLING']` as the project set it."""
    area = django_area("BILLING")
    return area if isinstance(area, dict) else {}


def setting(name):
    """`name`'s value, or None where it isn't set - OPTIONS, PRODUCTS and PERIODS an empty dict."""
    return configured().get(name, {} if name in ("OPTIONS", "PRODUCTS", "PERIODS") else None)


def backend():
    """The BACKEND, imported - None where it isn't set."""
    path = setting("BACKEND")
    return import_string(path) if isinstance(path, str) else path
