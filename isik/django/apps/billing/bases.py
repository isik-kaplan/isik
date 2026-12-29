"""
`AbstractSubscription` - a subscription as its store last told of it, the project's own model: what an account
screen shows. It never decides access - the feature grants the billing app settles do.
"""

from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.models import UUIDPrimaryKeyModel
from isik.django.apps.features.swapping import HOLDER_MODEL, model_name


class AbstractSubscription(UUIDPrimaryKeyModel):
    """One store subscription: whose it is, what was bought, and whether and until when it runs."""

    holder = models.ForeignKey(
        model_name(HOLDER_MODEL),
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("Whose subscription it is."),
        db_comment="The holder the subscription's features are granted to. Deleted with the holder.",
        verbose_name=gettext_lazy("holder"),
    )
    reference = models.CharField(
        max_length=255,
        unique=True,
        help_text=gettext_lazy("What the store knows the subscription by."),
        db_comment="The store's id for the subscription - its original transaction - and its grants' reference.",
        verbose_name=gettext_lazy("reference"),
    )
    product = models.CharField(
        max_length=255,
        help_text=gettext_lazy("The product bought."),
        db_comment="The store's id for the product bought.",
        verbose_name=gettext_lazy("product"),
    )
    period = models.CharField(
        max_length=64,
        blank=True,
        help_text=gettext_lazy("How often it renews, as ISIK['DJANGO']['BILLING']['PERIODS'] names it."),
        db_comment="The product's period from ISIK['DJANGO']['BILLING']['PERIODS'], or empty where it names none.",
        verbose_name=gettext_lazy("period"),
    )
    store = models.CharField(
        max_length=32,
        blank=True,
        help_text=gettext_lazy("The store that sold it."),
        db_comment="The store that sold it, as the provider names it - empty until an event names one.",
        verbose_name=gettext_lazy("store"),
    )
    renews = models.BooleanField(
        help_text=gettext_lazy("Whether it renews at its end."),
        db_comment="Whether the store renews it at expires_at - false once cancelled, expired or refunded.",
        verbose_name=gettext_lazy("renews"),
    )
    in_trial = models.BooleanField(
        help_text=gettext_lazy("Whether the period it's in is a free trial."),
        db_comment="Whether the period it's in is a free trial.",
        verbose_name=gettext_lazy("in trial"),
    )
    billing_issue = models.BooleanField(
        help_text=gettext_lazy("Whether the store couldn't charge for it."),
        db_comment="Whether the store couldn't charge its renewal and is retrying.",
        verbose_name=gettext_lazy("billing issue"),
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its period ends, as the store says."),
        db_comment="When its period ends, as the store says - its grants last LEEWAY longer. Null for never.",
        verbose_name=gettext_lazy("expires at"),
    )
    last_event_at = models.DateTimeField(
        help_text=gettext_lazy("When the store's last event about it happened."),
        db_comment="When the last event applied to it happened - an older one, arriving late, changes nothing.",
        verbose_name=gettext_lazy("last event at"),
    )

    class Meta:
        abstract = True

    def __str__(self):
        return self.reference
