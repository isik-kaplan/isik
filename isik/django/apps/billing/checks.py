"""
The billing app's system check - `isik.E035` (`Check.BILLING`): a setting the app can't work with - see
`setting_problems()`.
"""

from datetime import timedelta

from django.apps import apps
from django.core.checks import Error, Tags

from isik._internal.translation import gettext as _
from isik.django.apps.billing import conf
from isik.django.apps.billing.backends import BillingBackend
from isik.django.apps.billing.bases import AbstractSubscription
from isik.django.apps.billing.swapping import get_subscription_model
from isik.django.apps.common.checks import Check, isik_check
from isik.django.apps.features import conf as features_conf
from isik.django.apps.features import declarations


AREA = "ISIK['DJANGO']['BILLING']"


def setting_problems():
    """What's wrong with `ISIK['DJANGO']['BILLING']`, one sentence each."""
    configured = conf.configured()
    problems = []
    unknown = sorted(set(configured) - set(conf.KEYS))
    if unknown:
        problems.append(_("%(area)s has keys it doesn't know: %(keys)s.") % {"area": AREA, "keys": ", ".join(unknown)})
    missing = [key for key in conf.REQUIRED if configured.get(key) is None]
    if missing:
        problems.append(_("%(area)s is missing %(keys)s.") % {"area": AREA, "keys": ", ".join(missing)})
    if not apps.is_installed("isik.django.apps.inbound"):
        problems.append(_("The billing app receives its webhooks through isik.django.apps.inbound - install it."))
    return (
        problems
        + _backend_problems()
        + _entitlement_problems()
        + _product_problems()
        + _leeway_problems()
        + _model_problems()
    )


def _backend_problems():
    try:
        backend = conf.backend()
    except ImportError as error:
        return [_("%(area)s['BACKEND'] can't be imported - %(error)s.") % {"area": AREA, "error": error}]
    if backend is None:
        return []
    if not (isinstance(backend, type) and issubclass(backend, BillingBackend)):
        return [_("%(area)s['BACKEND'] is %(found)r, not a BillingBackend.") % {"area": AREA, "found": backend}]
    if backend.name not in features_conf.setting("GRANT_SOURCES"):
        return [
            _("%(area)s['BACKEND'] grants from %(name)s, which isn't one of GRANT_SOURCES.")
            % {"area": AREA, "name": backend.name}
        ]
    return []


def _entitlement_problems():
    entitlements = conf.setting("ENTITLEMENTS")
    if entitlements is None:
        return []
    if not isinstance(entitlements, dict):
        return [_("%(area)s['ENTITLEMENTS'] isn't a dict.") % {"area": AREA}]
    undeclared = sorted({feature for feature in entitlements.values() if feature not in declarations.features})
    if undeclared:
        return [
            _("%(area)s['ENTITLEMENTS'] names features that aren't declared: %(names)s.")
            % {"area": AREA, "names": ", ".join(map(str, undeclared))}
        ]
    return []


def _product_problems():
    products = conf.setting("PRODUCTS")
    if not isinstance(products, dict) or not all(isinstance(each, (list, tuple)) for each in products.values()):
        return [_("%(area)s['PRODUCTS'] isn't a dict of lists of features.") % {"area": AREA}]
    undeclared = sorted(
        {feature for each in products.values() for feature in each if feature not in declarations.features}
    )
    if undeclared:
        return [
            _("%(area)s['PRODUCTS'] names features that aren't declared: %(names)s.")
            % {"area": AREA, "names": ", ".join(map(str, undeclared))}
        ]
    return []


def _leeway_problems():
    leeway = conf.setting("LEEWAY")
    if leeway is None or (isinstance(leeway, timedelta) and leeway >= timedelta(0)):
        return []
    return [_("%(area)s['LEEWAY'] isn't a timedelta of zero or more.") % {"area": AREA}]


def _model_problems():
    model = get_subscription_model()
    if model is None or issubclass(model, AbstractSubscription):
        return []
    return [_("%(model)s isn't an AbstractSubscription.") % {"model": model._meta.label}]


@isik_check(Check.BILLING, Tags.models)
def billing_can_work(options, **kwargs):
    """The billing setting - see `setting_problems()`."""
    hint = _("See isik.django.apps.billing.")
    return [Error(problem, hint=hint, id="isik.E035") for problem in setting_problems()]
