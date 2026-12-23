"""
`AbstractDataExport` - one export of a person's data, the project's own model: who it's of, who asked, and where its
zip is while it's kept.
"""

from django.conf import settings
from django.core.files.storage import storages
from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.models import UUIDPrimaryKeyModel
from isik.django.apps.exports import conf


class ExportStatus(models.TextChoices):
    """Where an export is."""

    QUEUED = "queued", gettext_lazy("queued")
    BUILDING = "building", gettext_lazy("building")
    READY = "ready", gettext_lazy("ready")
    FAILED = "failed", gettext_lazy("failed")
    EXPIRED = "expired", gettext_lazy("expired")


# An export still on its way - one a person may have at a time.
UNDER_WAY = (ExportStatus.QUEUED, ExportStatus.BUILDING)


def export_storage():
    """The storage STORAGE names - read when a file is, so a project's setting holds without a migration."""
    return storages[conf.setting("STORAGE")]


class AbstractDataExport(UUIDPrimaryKeyModel):
    """One export of a person's data, and its zip while it's kept."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("Whose data it is."),
        db_comment="The person whose data it is - the only one who may download it. Deleted with them.",
        verbose_name=gettext_lazy("user"),
    )
    asked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=gettext_lazy("The staff member who asked for it, or none."),
        db_comment="The staff member who asked for it for the person - null when the person asked, or once that "
        "staff member's account is deleted. by_staff says which.",
        verbose_name=gettext_lazy("asked by"),
    )
    by_staff = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether staff asked for it, not the person."),
        db_comment="Whether staff asked for it for the person - kept when asked_by's account is deleted.",
        verbose_name=gettext_lazy("by staff"),
    )
    status = models.CharField(
        max_length=16,
        choices=ExportStatus.choices,
        default=ExportStatus.QUEUED,
        help_text=gettext_lazy("queued, building, ready, failed or expired."),
        db_comment="queued, building (a worker is writing it), ready, failed, or expired (its zip deleted).",
        verbose_name=gettext_lazy("status"),
    )
    file = models.FileField(
        storage=export_storage,
        blank=True,
        help_text=gettext_lazy("The zip, while it's kept."),
        db_comment="The zip's name in STORAGE while it's ready; empty before and after.",
        verbose_name=gettext_lazy("file"),
    )
    error = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=gettext_lazy("Why it failed, briefly."),
        db_comment="The failure's class and a short text - its traceback is logged, never kept here.",
        verbose_name=gettext_lazy("error"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text=gettext_lazy("When it was asked for."),
        db_comment="When it was asked for.",
        verbose_name=gettext_lazy("created at"),
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When a worker began writing it."),
        db_comment="When a worker began writing it - GIVE_UP_AFTER counts from here. Null until then.",
        verbose_name=gettext_lazy("started at"),
    )
    ready_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its zip was written."),
        db_comment="When its zip was written. Null unless it was.",
        verbose_name=gettext_lazy("ready at"),
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its zip is deleted."),
        db_comment="When the sweep deletes its zip - ready_at plus KEEP_FOR. Null unless it was written.",
        verbose_name=gettext_lazy("expires at"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(status__in=UNDER_WAY),
                name="%(app_label)s_%(class)s_one_under_way",
                violation_error_message=gettext_lazy("An export of this person is already on its way."),
            )
        ]

    def __str__(self):
        return f"{self.user_id} {self.status}"
