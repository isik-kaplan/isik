"""
`AbstractReferenceUse` - that one row's rich text names another row - for a project owning its uses: subclass it
with `class Meta(AbstractReferenceUse.Meta)`, which brings its constraint along, and name the model in
`ISIK['DJANGO']['REFERENCES']['USE_MODEL']`.
"""

from django.conf import settings
from django.db import models
from django.db.models.signals import class_prepared

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.constraints import fitted_name
from isik.django.apps.common.db.models import BaseModel


class AbstractReferenceUse(BaseModel):
    """
    That one row's rich text field names a row of a kind - written by the row's saves, never deleted while the row is
    there: a reference the text stops naming is marked removed, keeping whether its actions ran.
    """

    holder_type = models.ForeignKey(
        "contenttypes.ContentType",
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("The model of the row naming it."),
        db_comment="The model of the row whose rich text names the target.",
        verbose_name=gettext_lazy("holder type"),
    )
    holder_id = models.CharField(
        max_length=64,
        help_text=gettext_lazy("The primary key of the row naming it."),
        db_comment="The primary key, as text, of the row whose rich text names the target.",
        verbose_name=gettext_lazy("holder id"),
    )
    field = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The rich text field naming it."),
        db_comment="The name of the rich text field naming the target.",
        verbose_name=gettext_lazy("field"),
    )
    kind = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The kind of reference."),
        db_comment="The kind the reference is registered as - its target's model is the kind's.",
        verbose_name=gettext_lazy("kind"),
    )
    target_id = models.CharField(
        max_length=64,
        help_text=gettext_lazy("The primary key of the row named."),
        db_comment="The primary key, as text, of the row named.",
        verbose_name=gettext_lazy("target id"),
    )
    named_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=gettext_lazy("Who saved the text naming it - none where nobody signed in did."),
        db_comment="The user who saved the text naming the target, as last named; null for none or one deleted.",
        verbose_name=gettext_lazy("named by"),
    )
    removed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("Since when the text no longer names it - none while it does."),
        db_comment="When the text stopped naming the target; null while it names it.",
        verbose_name=gettext_lazy("removed at"),
    )
    acted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its 'referenced' action ran - none until it has."),
        db_comment="When the reference's when_referenced ran for this use; null until it has.",
        verbose_name=gettext_lazy("acted at"),
    )
    unacted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its 'no longer referenced' action ran - none until it has."),
        db_comment="When the reference's when_no_longer_referenced ran for this use; null until it has.",
        verbose_name=gettext_lazy("unacted at"),
    )

    class Meta:
        abstract = True
        constraints = [
            # Its index answers "what does this row name" too - a holder's columns lead it.
            models.UniqueConstraint(
                fields=["holder_type", "holder_id", "field", "kind", "target_id"],
                name="%(app_label)s_%(class)s_once",
                violation_error_message=gettext_lazy("A field names each row once."),
            )
        ]


def _index_its_targets(sender, **kwargs):
    # On every concrete use, named after its table - `<table>_named`, fitted inside the 30 characters an index name
    # may have: what names a row, asked as it's deleted and for its "used in".
    if sender._meta.abstract or sender._meta.proxy or not issubclass(sender, AbstractReferenceUse):
        return
    name = fitted_name(sender._meta.db_table, "named", limit=models.Index.max_name_length)
    # A new list, recorded where a migration's state is read from - see the attachment use's.
    sender._meta.indexes = [*sender._meta.indexes, models.Index(fields=["kind", "target_id"], name=name)]
    sender._meta.original_attrs["indexes"] = sender._meta.indexes


class_prepared.connect(_index_its_targets, dispatch_uid="isik_reference_use_index")
