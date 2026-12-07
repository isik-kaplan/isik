"""The attachment models isik ships - swapped out by `ISIK['DJANGO']['ATTACHMENTS']` for a project owning them, see
`bases.py`."""

from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.bases import AbstractAttachment, AbstractAttachmentMembership, AbstractAttachmentUse
from isik.django.apps.attachments.swapping import ATTACHMENT_MODEL, MEMBERSHIP_MODEL, USE_MODEL


class Attachment(AbstractAttachment):
    class Meta(AbstractAttachment.Meta):
        db_table = "isik_attachment"
        swappable = ATTACHMENT_MODEL
        verbose_name = gettext_lazy("attachment")
        verbose_name_plural = gettext_lazy("attachments")


class AttachmentMembership(AbstractAttachmentMembership):
    class Meta(AbstractAttachmentMembership.Meta):
        db_table = "isik_attachment_membership"
        swappable = MEMBERSHIP_MODEL
        verbose_name = gettext_lazy("attachment membership")
        verbose_name_plural = gettext_lazy("attachment memberships")


class AttachmentUse(AbstractAttachmentUse):
    class Meta(AbstractAttachmentUse.Meta):
        db_table = "isik_attachment_use"
        swappable = USE_MODEL
        verbose_name = gettext_lazy("attachment use")
        verbose_name_plural = gettext_lazy("attachment uses")
