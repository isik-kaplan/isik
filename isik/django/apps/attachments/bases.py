"""
The attachment models' abstract bases - `AbstractAttachment`, `AbstractAttachmentMembership` and
`AbstractAttachmentUse` - for a project to own the tables: subclass each and name it in
`ISIK['DJANGO']['ATTACHMENTS']` (`ATTACHMENT_MODEL`, `MEMBERSHIP_MODEL`, `USE_MODEL`). Who uploaded, renamed or
moved a file is its history's to say - `@track_events(exclude=AbstractAttachment.BOOKKEEPING_FIELDS)` on the
project's own.
"""

from django.core.files.storage import storages
from django.db import models
from django.db.models.functions import Lower, Now
from django.db.models.signals import class_prepared

from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.swapping import ATTACHMENT_MODEL, model_name
from isik.django.apps.attachments.triggers import NamedAsItsAttachment, NameKeptByMemberships, UnusedSince
from isik.django.apps.common.db.constraints import fitted_name
from isik.django.apps.common.db.models import BaseModel


class AbstractAttachment(BaseModel):
    """
    One stored file, in the libraries its memberships say. Its bytes are in the storage `storage` names (a
    `settings.STORAGES` alias), at `path` - where the field uploading it put them - and never overwritten: a new
    image is a new attachment, so what a row showed stays what it shows. `unused_since` is a bookkeeping field the
    database keeps: when its last use went, or it was stored - null while anything shows it.
    """

    BOOKKEEPING_FIELDS = ("unused_since",)

    name = models.CharField(
        max_length=255,
        help_text=gettext_lazy("Its file name, as people see it."),
        db_comment="The file's name - unique in each library it's in, ignoring case, and the last part of its path.",
        verbose_name=gettext_lazy("name"),
    )
    alt = models.TextField(
        blank=True,
        default="",
        help_text=gettext_lazy("What it shows, for a screen reader - an image may say it otherwise."),
        db_comment="The file's alt text - each rich text image may give its own.",
        verbose_name=gettext_lazy("alt text"),
    )
    storage = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The storage holding its bytes."),
        db_comment="The settings.STORAGES alias of the storage holding the file's bytes.",
        verbose_name=gettext_lazy("storage"),
    )
    path = models.CharField(
        max_length=1024,
        help_text=gettext_lazy("Where its storage keeps its bytes."),
        db_comment="The file's name in its storage - unique there.",
        verbose_name=gettext_lazy("path"),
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
    unused_since = models.DateTimeField(
        null=True,
        blank=True,
        db_default=Now(),
        editable=False,
        help_text=gettext_lazy("Since when nothing shows it - none while something does."),
        db_comment="When the file's last use went, or it was stored; null while a use shows it. Kept by its uses' "
        "trigger - writing it isn't a change to the row.",
        verbose_name=gettext_lazy("unused since"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["storage", "path"],
                name="%(app_label)s_%(class)s_path",
                violation_error_message=gettext_lazy("A storage keeps one file at each path."),
            )
        ]
        triggers = [NameKeptByMemberships(name="name_kept_by_memberships")]

    def __str__(self):
        return self.name

    @property
    def file_storage(self):
        """The storage holding its bytes."""
        return storages[self.storage]

    @property
    def url(self):
        """The URL its storage serves it at - signed and short-lived, where the storage signs."""
        return self.file_storage.url(self.path)

    def open(self, mode="rb"):
        """Its bytes, as a file from its storage."""
        return self.file_storage.open(self.path, mode)


class AbstractAttachmentMembership(BaseModel):
    """
    That one library holds an attachment. `name` is the attachment's, kept by the database, so a library's names
    are unique - ignoring case - whatever writes.
    """

    attachment = models.ForeignKey(
        model_name(ATTACHMENT_MODEL),
        on_delete=models.CASCADE,
        related_name="memberships",
        related_query_name="memberships",
        help_text=gettext_lazy("The attachment the library holds."),
        db_comment="The attachment the library holds - deleting it takes it out of each.",
        verbose_name=gettext_lazy("attachment"),
    )
    library = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The library holding it."),
        db_comment="The key of a library declared in code.",
        verbose_name=gettext_lazy("library"),
    )
    name = models.CharField(
        max_length=255,
        editable=False,
        help_text=gettext_lazy("The attachment's name."),
        db_comment="The attachment's name, kept by triggers - a library's names are unique, ignoring case.",
        verbose_name=gettext_lazy("name"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["attachment", "library"],
                name="%(app_label)s_%(class)s_once",
                violation_error_message=gettext_lazy("A library holds an attachment once."),
            ),
            models.UniqueConstraint(
                "library",
                Lower("name"),
                name="%(app_label)s_%(class)s_name",
                violation_error_message=gettext_lazy("The library has a file of that name already."),
            ),
        ]
        triggers = [NamedAsItsAttachment(name="named_as_its_attachment")]


class AbstractAttachmentUse(BaseModel):
    """
    That one row shows an attachment - its rich text's image, or an attachment field - written by the row's saves
    and removed with the row. An attachment in use can't be deleted.
    """

    attachment = models.ForeignKey(
        model_name(ATTACHMENT_MODEL),
        on_delete=models.PROTECT,
        related_name="uses",
        related_query_name="uses",
        help_text=gettext_lazy("The attachment shown."),
        db_comment="The attachment the row shows - one in use can't be deleted.",
        verbose_name=gettext_lazy("attachment"),
    )
    holder_type = models.ForeignKey(
        "contenttypes.ContentType",
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("The model of the row showing it."),
        db_comment="The model of the row showing the attachment.",
        verbose_name=gettext_lazy("holder type"),
    )
    holder_id = models.CharField(
        max_length=64,
        help_text=gettext_lazy("The primary key of the row showing it."),
        db_comment="The primary key, as text, of the row showing the attachment.",
        verbose_name=gettext_lazy("holder id"),
    )
    field = models.CharField(
        max_length=100,
        help_text=gettext_lazy("The field showing it."),
        db_comment="The name of the rich text or attachment field showing the attachment.",
        verbose_name=gettext_lazy("field"),
    )

    class Meta:
        abstract = True
        constraints = [
            # Its index answers "what does this row show" too - a holder's columns lead it.
            models.UniqueConstraint(
                fields=["holder_type", "holder_id", "field", "attachment"],
                name="%(app_label)s_%(class)s_once",
                violation_error_message=gettext_lazy("A field shows each attachment once."),
            )
        ]
        triggers = [UnusedSince(name="unused_since")]


def _index_its_attachments(sender, **kwargs):
    # On every concrete use, named after its table - `<table>_shown`, fitted inside the 30 characters an index name
    # may have: what shows an attachment, asked as one is deleted or its library checked.
    if sender._meta.abstract or sender._meta.proxy or not issubclass(sender, AbstractAttachmentUse):
        return
    name = fitted_name(sender._meta.db_table, "shown", limit=models.Index.max_name_length)
    # A new list, recorded where a migration's state is read from - see the notifications ledger's.
    sender._meta.indexes = [*sender._meta.indexes, models.Index(fields=["attachment"], name=name)]
    sender._meta.original_attrs["indexes"] = sender._meta.indexes


class_prepared.connect(_index_its_attachments, dispatch_uid="isik_attachment_use_index")
