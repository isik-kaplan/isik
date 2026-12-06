"""
The attachment models' abstract bases - `AbstractAttachment` and `AbstractAttachmentUse` - for a project to own the
tables: subclass each and name it in `ISIK['DJANGO']['ATTACHMENTS']` (`ATTACHMENT_MODEL`, `USE_MODEL`). Who uploaded
a file is its history's to say - `@track_events()` on the project's own.
"""

import os

from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.swapping import ATTACHMENT_MODEL, model_name
from isik.django.apps.common.db.models import BaseModel


def attachment_path(attachment, filename):
    """Where a file is stored: by its bytes' SHA-256, under its own extension - `attachments/ab/ab12...ef.png`."""
    extension = os.path.splitext(filename)[1].lower()
    return f"attachments/{attachment.sha256[:2]}/{attachment.sha256}{extension}"


class AbstractAttachment(BaseModel):
    """One stored file, held once however often it's uploaded - `sha256` says which bytes it is."""

    file = models.FileField(
        upload_to=attachment_path,
        max_length=255,
        help_text=gettext_lazy("The stored file."),
        db_comment="The stored file's name in its storage.",
        verbose_name=gettext_lazy("file"),
    )
    content_type = models.CharField(
        max_length=255,
        help_text=gettext_lazy("The file's media type."),
        db_comment="The file's media type, as uploaded - image/png.",
        verbose_name=gettext_lazy("content type"),
    )
    size = models.PositiveBigIntegerField(
        help_text=gettext_lazy("The file's size in bytes."),
        db_comment="The file's size in bytes.",
        verbose_name=gettext_lazy("size"),
    )
    sha256 = models.CharField(
        max_length=64,
        unique=True,
        help_text=gettext_lazy("The SHA-256 of the file's bytes."),
        db_comment="The SHA-256 of the file's bytes, in hex - the same bytes are stored once.",
        verbose_name=gettext_lazy("SHA-256"),
    )

    class Meta:
        abstract = True


class AbstractAttachmentUse(BaseModel):
    """
    That one row's rich text shows an attachment - written by the row's saves, from what its document refers to, and
    removed with the row. An attachment in use can't be deleted.
    """

    attachment = models.ForeignKey(
        model_name(ATTACHMENT_MODEL),
        on_delete=models.PROTECT,
        related_name="uses",
        related_query_name="uses",
        help_text=gettext_lazy("The attachment shown."),
        db_comment="The attachment the text shows - one in use can't be deleted.",
        verbose_name=gettext_lazy("attachment"),
    )
    holder_type = models.ForeignKey(
        "contenttypes.ContentType",
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("The model of the row whose text shows it."),
        db_comment="The model of the row whose rich text shows the attachment.",
        verbose_name=gettext_lazy("holder type"),
    )
    holder_id = models.CharField(
        max_length=64,
        help_text=gettext_lazy("The primary key of the row whose text shows it."),
        db_comment="The primary key, as text, of the row whose rich text shows the attachment.",
        verbose_name=gettext_lazy("holder id"),
    )
    field = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The rich text field showing it."),
        db_comment="The name of the rich text field whose document shows the attachment.",
        verbose_name=gettext_lazy("field"),
    )

    class Meta:
        abstract = True
        constraints = [
            # Its index answers "what does this row's text show" too - a holder's columns lead it.
            models.UniqueConstraint(
                fields=["holder_type", "holder_id", "field", "attachment"],
                name="%(app_label)s_%(class)s_once",
                violation_error_message=gettext_lazy("A text shows each attachment once."),
            )
        ]
