"""isik.E035: a billing setting the app can't work with."""

from datetime import timedelta

import pytest

from isik.django.apps.billing import checks, swapping
from isik.django.apps.billing.checks import billing_can_work, setting_problems
from isik.django.conf import isik_areas


AREA = "ISIK['DJANGO']['BILLING']"


@pytest.fixture
def billing(settings):
    def configure(**changes):
        isik_areas(settings).BILLING = {**isik_areas(settings).BILLING, **changes}

    return configure


def test_the_test_projects_works():
    assert setting_problems() == []
    assert billing_can_work(None) == []


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"COLOUR": 1, "SHADE": 2}, f"{AREA} has keys it doesn't know: COLOUR, SHADE."),
        ({"ENTITLEMENTS": None, "BACKEND": None}, f"{AREA} is missing BACKEND, ENTITLEMENTS."),
        ({"BACKEND": "isik.nowhere.Backend"}, f"{AREA}['BACKEND'] can't be imported - No module named 'isik.nowhere'."),
        (
            {"BACKEND": "datetime.timedelta"},
            f"{AREA}['BACKEND'] is <class 'datetime.timedelta'>, not a BillingBackend.",
        ),
        ({"BACKEND": timedelta(1)}, f"{AREA}['BACKEND'] is datetime.timedelta(days=1), not a BillingBackend."),
        ({"ENTITLEMENTS": ["pro"]}, f"{AREA}['ENTITLEMENTS'] isn't a dict."),
        (
            {"ENTITLEMENTS": {"pro": "webhooks", "a": "ghost", "b": "ghost", "c": "attic"}},
            f"{AREA}['ENTITLEMENTS'] names features that aren't declared: attic, ghost.",
        ),
        ({"PRODUCTS": ["webhooks"]}, f"{AREA}['PRODUCTS'] isn't a dict of lists of features."),
        ({"PRODUCTS": {"a": "webhooks"}}, f"{AREA}['PRODUCTS'] isn't a dict of lists of features."),
        (
            {"PRODUCTS": {"a": ["webhooks", "ghost"], "b": ("attic", "ghost")}},
            f"{AREA}['PRODUCTS'] names features that aren't declared: attic, ghost.",
        ),
        ({"LEEWAY": 1}, f"{AREA}['LEEWAY'] isn't a timedelta of zero or more."),
        ({"LEEWAY": timedelta(seconds=-1)}, f"{AREA}['LEEWAY'] isn't a timedelta of zero or more."),
    ],
    ids=[
        "unknown-keys",
        "missing-keys",
        "backend-unimportable",
        "backend-not-a-backend-class",
        "backend-not-a-class",
        "entitlements-not-a-dict",
        "entitlements-undeclared",
        "products-not-a-dict",
        "products-not-lists",
        "products-undeclared",
        "leeway-not-a-timedelta",
        "leeway-negative",
    ],
)
def test_a_setting_it_cant_work_with(billing, changes, problem):
    billing(**changes)

    assert setting_problems() == [problem]


def test_a_zero_leeway_is_fine(billing):
    billing(LEEWAY=timedelta(0))
    assert setting_problems() == []


def test_a_backend_granting_from_a_source_not_declared(settings):
    isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "GRANT_SOURCES": ("manual",)}

    assert setting_problems() == [f"{AREA}['BACKEND'] grants from revenuecat, which isn't one of GRANT_SOURCES."]


def test_without_the_inbound_app(monkeypatch):
    monkeypatch.setattr(checks.apps, "is_installed", lambda name: name != "isik.django.apps.inbound")

    assert setting_problems() == [
        "The billing app receives its webhooks through isik.django.apps.inbound - install it."
    ]


def test_a_subscription_model_that_isnt_one(monkeypatch):
    from tests.testapp.models import Widget

    monkeypatch.setattr(checks, "get_subscription_model", lambda: Widget)

    assert setting_problems() == ["testapp.Widget isn't an AbstractSubscription."]


def test_without_a_subscription_model(monkeypatch, settings):
    monkeypatch.delattr(settings, swapping.SUBSCRIPTION_MODEL)

    assert swapping.get_subscription_model() is None
    assert checks._model_problems() == []


def test_the_check_reports_each(billing):
    billing(COLOUR=1)

    (error,) = billing_can_work(None)
    assert (error.msg, error.id, error.hint) == (
        f"{AREA} has keys it doesn't know: COLOUR.",
        "isik.E035",
        "See isik.django.apps.billing.",
    )


@pytest.mark.parametrize("billing_setting", [None, "billing", {}])
def test_none_set(settings, billing_setting):
    isik_areas(settings).BILLING = billing_setting

    assert setting_problems() == [f"{AREA} is missing BACKEND, ENTITLEMENTS, LEEWAY, SUBSCRIPTION_MODEL."]


def test_a_leeway_left_out(settings):
    billing = dict(isik_areas(settings).BILLING)
    del billing["LEEWAY"]
    isik_areas(settings).BILLING = billing

    assert setting_problems() == [f"{AREA} is missing LEEWAY."]
