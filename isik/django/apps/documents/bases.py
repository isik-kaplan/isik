"""
The document models' abstract bases - `AbstractDocument`, `AbstractDocumentVersion` and `AbstractDocumentText` -
for a project to own the tables: subclass each and name it in `ISIK['DJANGO']['DOCUMENTS']` (`DOCUMENT_MODEL`,
`VERSION_MODEL`, `TEXT_MODEL`). Who published a version, and when, is its history's to say - `@track_events()` on
the project's own.

A document is a key - `terms`, `privacy` - with numbered versions, each a draft until it's published and frozen from
then on, and each holding one text per language.
"""

from django.conf import settings
from django.db import models, transaction
from django.db.models import Max

from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.libraries import EVERY_LIBRARY
from isik.django.apps.common.db.models import BaseModel
from isik.django.apps.common.db.richtext.fields import RichTextField
from isik.django.apps.common.db.richtext.variables import VariableSnapshotField
from isik.django.apps.common.db.triggers import ProtectTruncate
from isik.django.apps.documents.choices import Status
from isik.django.apps.documents.swapping import DOCUMENT_MODEL, VERSION_MODEL, model_name
from isik.django.apps.documents.triggers import FrozenOncePublished, FrozenWithVersion


def _copied_fields(model, *leaving_out):
    """
    The names of `model`'s columns a copy carries: every one but its key, its kept timestamps, its rich text's frozen
    variables - a copy freezes its own - and `leaving_out`.
    """
    skipped = {*BaseModel.FIELDS, *leaving_out}
    return [
        field.name
        for field in model._meta.concrete_fields
        if not field.primary_key and field.name not in skipped and not isinstance(field, VariableSnapshotField)
    ]


def _rich_text_fields(model):
    return [field for field in model._meta.concrete_fields if isinstance(field, RichTextField)]


class AbstractDocument(BaseModel):
    """One document - `terms`, `privacy` - whose versions say what it says."""

    key = models.SlugField(
        max_length=200,
        unique=True,
        help_text=gettext_lazy("What the document is called in code - terms, privacy."),
        db_comment="The document's name in code - terms, privacy - one row per name.",
        verbose_name=gettext_lazy("key"),
    )

    class Meta:
        abstract = True

    def published_versions(self):
        return self.versions.filter(status=Status.PUBLISHED)

    def current_version(self):
        """The version in force: the published one numbered highest. A project's own model says otherwise by
        overriding it - from an effective date of its own, say."""
        return self.published_versions().order_by("-number").first()

    def new_draft(self, note=""):
        """A new draft version of it, numbered after its last, holding no text."""
        with transaction.atomic():
            # Two drafts started at once take numbers one after the other.
            type(self)._default_manager.select_for_update().get(pk=self.pk)
            last = self.versions.aggregate(last=Max("number"))["last"] or 0
            return self.versions.create(number=last + 1, note=note)


class AbstractDocumentVersion(BaseModel):
    """One numbered version of a document - a draft until it's published, and frozen from then on."""

    document = models.ForeignKey(
        model_name(DOCUMENT_MODEL),
        on_delete=models.CASCADE,
        related_name="versions",
        related_query_name="versions",
        help_text=gettext_lazy("The document it's a version of."),
        db_comment="The document this is a version of.",
        verbose_name=gettext_lazy("document"),
    )
    number = models.PositiveIntegerField(
        help_text=gettext_lazy("Which version of its document it is."),
        db_comment="Which version of its document this is - one of each number per document.",
        verbose_name=gettext_lazy("number"),
    )
    note = models.TextField(
        blank=True,
        help_text=gettext_lazy("What changed in it."),
        db_comment="What changed in this version, for whoever reads the versions.",
        verbose_name=gettext_lazy("note"),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        help_text=gettext_lazy("Whether it's a draft or published."),
        db_comment="draft - editable and deletable - or published, frozen from then on.",
        verbose_name=gettext_lazy("status"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["document", "number"],
                name="%(app_label)s_%(class)s_number",
                violation_error_message=gettext_lazy("A document has one version of each number."),
            )
        ]
        triggers = [FrozenOncePublished(name="frozen_once_published"), ProtectTruncate(name="protect_truncate")]

    def publish(self):
        """
        Publishes the draft - frozen from then on, its texts too - first freezing each text's snapshot variables, as
        `field.freeze(text)` of each of its rich text fields.
        """
        self.status = Status.PUBLISHED
        with transaction.atomic():
            # Each text frozen as it's seen published, before the version's row is - then refusing any change.
            for text in self.texts.all():
                text.version = self
                frozen = [field.snapshot_name for field in _rich_text_fields(type(text)) if field.freeze(text)]
                if frozen:
                    text.save(update_fields=frozen)
            self.save()

    def text(self, language):
        """
        Its text in `language` - else in the language's base (`pt` for `pt-br`), else in `settings.LANGUAGE_CODE`
        or its base, else None.
        """
        texts = {text.language.lower(): text for text in self.texts.all()}
        for wanted in (language, settings.LANGUAGE_CODE):
            wanted = wanted.lower()
            for candidate in (wanted, wanted.split("-")[0]):
                if candidate in texts:
                    return texts[candidate]
        return None

    def new_draft(self, note=""):
        """A new draft version of its document, numbered after the last, holding a copy of each of its texts."""
        with transaction.atomic():
            draft = self.document.new_draft(note=note)
            for text in self.texts.all():
                model = type(text)
                model._default_manager.create(
                    version=draft, **{name: getattr(text, name) for name in _copied_fields(model, "version")}
                )
        return draft


class AbstractDocumentText(BaseModel):
    """One version's text in one language - frozen once the version is published."""

    version = models.ForeignKey(
        model_name(VERSION_MODEL),
        on_delete=models.CASCADE,
        related_name="texts",
        related_query_name="texts",
        help_text=gettext_lazy("The version it's the text of."),
        db_comment="The document version this is a text of - frozen once that's published.",
        verbose_name=gettext_lazy("version"),
    )
    language = models.CharField(
        max_length=35,
        help_text=gettext_lazy("The language it's in - en, pt-br."),
        db_comment="The language of the text, a language code - en, pt-br. One text per language per version.",
        verbose_name=gettext_lazy("language"),
    )
    body = RichTextField(
        attachment_libraries=EVERY_LIBRARY,
        help_text=gettext_lazy("What it says."),
        db_comment="The text, as its editor's document - {format, doc} - in ISIK['DJANGO']['RICHTEXT']['FORMAT'].",
        verbose_name=gettext_lazy("body"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["version", "language"],
                name="%(app_label)s_%(class)s_language",
                violation_error_message=gettext_lazy("A version has one text in each language."),
            )
        ]
        triggers = [FrozenWithVersion(name="frozen_with_version"), ProtectTruncate(name="protect_truncate")]
