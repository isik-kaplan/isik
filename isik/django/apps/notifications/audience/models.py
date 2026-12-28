"""The audience models isik ships - each swapped out by its `ISIK_NOTIFICATIONS_*_MODEL` setting."""

from django.conf import settings
from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.notifications.audience.bases import (
    AbstractDevice,
    AbstractEndpoint,
    AbstractEndpointKind,
    AbstractInboxItem,
    AbstractKindNarrowing,
    AbstractSubscription,
)
from isik.django.apps.notifications.audience.swapping import ENDPOINT_MODEL, KIND_NARROWING_MODEL, endpoint_model_name
from isik.django.apps.notifications.swapping import KIND_POLICY_MODEL, model_name


def _kind():
    return models.ForeignKey(
        model_name(KIND_POLICY_MODEL),
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=gettext_lazy("kind"),
        help_text=gettext_lazy("The kind it's for."),
        db_comment="The kind it's for.",
    )


def _user():
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=gettext_lazy("user"),
        help_text=gettext_lazy("The user it's for."),
        db_comment="The user it's for.",
    )


class Subscription(AbstractSubscription):
    user = _user()
    kind = _kind()

    class Meta(AbstractSubscription.Meta):
        db_table = "isik_subscription"
        swappable = "ISIK_NOTIFICATIONS_SUBSCRIPTION_MODEL"
        verbose_name = gettext_lazy("subscription")
        verbose_name_plural = gettext_lazy("subscriptions")


class InboxItem(AbstractInboxItem):
    user = _user()
    kind = _kind()

    class Meta(AbstractInboxItem.Meta):
        db_table = "isik_inbox_item"
        swappable = "ISIK_NOTIFICATIONS_INBOX_ITEM_MODEL"
        verbose_name = gettext_lazy("inbox item")
        verbose_name_plural = gettext_lazy("inbox items")


class Endpoint(AbstractEndpoint):
    class Meta(AbstractEndpoint.Meta):
        db_table = "isik_endpoint"
        swappable = ENDPOINT_MODEL
        verbose_name = gettext_lazy("endpoint")
        verbose_name_plural = gettext_lazy("endpoints")


class EndpointKind(AbstractEndpointKind):
    endpoint = models.ForeignKey(
        endpoint_model_name(),
        on_delete=models.CASCADE,
        related_name="kinds",
        help_text=gettext_lazy("The endpoint wanting the kind."),
        db_comment="The endpoint wanting the kind.",
        verbose_name=gettext_lazy("endpoint"),
        related_query_name="kinds",
    )
    kind = _kind()

    class Meta(AbstractEndpointKind.Meta):
        db_table = "isik_endpoint_kind"
        swappable = "ISIK_NOTIFICATIONS_ENDPOINT_KIND_MODEL"
        verbose_name = gettext_lazy("endpoint kind")
        verbose_name_plural = gettext_lazy("endpoint kinds")


class Device(AbstractDevice):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("Whose device it is."),
        db_comment="The user signed in on the device.",
        verbose_name=gettext_lazy("user"),
    )

    class Meta(AbstractDevice.Meta):
        db_table = "isik_device"
        swappable = "ISIK_NOTIFICATIONS_DEVICE_MODEL"
        verbose_name = gettext_lazy("device")
        verbose_name_plural = gettext_lazy("devices")


class KindNarrowing(AbstractKindNarrowing):
    kind = _kind()

    class Meta(AbstractKindNarrowing.Meta):
        db_table = "isik_kind_narrowing"
        swappable = KIND_NARROWING_MODEL
        verbose_name = gettext_lazy("kind narrowing")
        verbose_name_plural = gettext_lazy("kind narrowings")
