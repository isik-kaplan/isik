"""The choices the ledger's columns hold - and a kind's declaration names."""

from django.db import models

from isik._internal.translation import gettext_lazy


class KindStatus(models.TextChoices):
    """Whether a kind still writes notices. When one was retired is in its policy row's history."""

    ACTIVE = "active", gettext_lazy("Active")
    RETIRED = "retired", gettext_lazy("Retired")


class Policy(models.TextChoices):
    """
    Who gets a kind on one channel: everyone its audience names, everyone but those opting out, only those opting
    in - or no one, the kind never going out on it.
    """

    MANDATORY = "mandatory", gettext_lazy("Mandatory")
    DEFAULT_ON = "default_on", gettext_lazy("On unless turned off")
    DEFAULT_OFF = "default_off", gettext_lazy("Off unless turned on")
    NEVER = "never", gettext_lazy("Never")


# The policies a person chooses within - on unless they turn it off, or off unless they turn it on.
CHOSEN = (Policy.DEFAULT_ON, Policy.DEFAULT_OFF)

# The policies a partition narrows a kind to, lowest first.
NARROWING = (Policy.NEVER, Policy.DEFAULT_OFF, Policy.DEFAULT_ON)


class Scope(models.TextChoices):
    """Whether a kind's audience lives in one partition or is spread over many."""

    SINGLE_PARTITION = "single_partition", gettext_lazy("One partition")
    CROSS_PARTITION = "cross_partition", gettext_lazy("Many partitions")


class Source(models.TextChoices):
    """
    What writes a kind's notices: a trigger on its model, the application calling raise_notice(), or
    record_email() recording an email its caller sent.
    """

    TRIGGER = "trigger", gettext_lazy("A trigger")
    APPLICATION = "application", gettext_lazy("The application")
    RECORDED = "recorded", gettext_lazy("A record of an email sent")


class DeliveryState(models.TextChoices):
    PENDING = "pending", gettext_lazy("Pending")
    SENDING = "sending", gettext_lazy("Sending")
    SENT = "sent", gettext_lazy("Sent")
    ABANDONED = "abandoned", gettext_lazy("Abandoned")


class ShardState(models.TextChoices):
    PENDING = "pending", gettext_lazy("Pending")
    CLAIMED = "claimed", gettext_lazy("Claimed")
    FINISHED = "finished", gettext_lazy("Finished")
    ABANDONED = "abandoned", gettext_lazy("Abandoned")


class Platform(models.TextChoices):
    """
    The service a device's pushes go through - Apple's for an iOS token, Firebase's for an FCM one, and the
    browser's own push service for a web push subscription.
    """

    APNS = "apns", gettext_lazy("Apple Push Notification service")
    FCM = "fcm", gettext_lazy("Firebase Cloud Messaging")
    WEB = "web", gettext_lazy("Web Push")


class PushEnvironment(models.TextChoices):
    """Which APNs a device's token was issued by: a development build's sandbox, or production."""

    PRODUCTION = "production", gettext_lazy("Production")
    SANDBOX = "sandbox", gettext_lazy("Sandbox")
