"""
`RichTextField` - a JSON column holding one editor document, tagged with its format:

    body = RichTextField(
        format=Tiptap(schema_path="frontend/tiptap-schema.json"), attachment_libraries=[LEGAL, SHARED]
    )

    {"format": "tiptap", "doc": {"type": "doc", "content": [...]}}

The field's `validate()` - run by `full_clean()` - refuses a value of another format or one its schema refuses.
Given `attachment_libraries`, its images show attachments (the attachments app's - see its `fields.py` for
`attachment_libraries`, `attachment_storage`, `attachment_upload_to` and `attachment_storages`): it refuses an
image showing one that doesn't exist or isn't in those libraries, and each save writes which attachments the row's
document shows into its `AttachmentUse` rows.
"""

from django.core.exceptions import ValidationError
from django.db import models

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.fields import ShowsAttachments
from isik.django.apps.common.db.richtext.formats import resolve_format


class RichTextField(ShowsAttachments, models.JSONField):
    """
    A JSON column holding a document of `format` - a `Format` (`Tiptap`, `ProseMirror`), or unset for the one
    `ISIK['DJANGO']['RICHTEXT']['FORMAT']` names, else `Tiptap()` - its images showing attachments of
    `attachment_libraries`, when given. Neither the format nor the attachment options shape the column, so none is
    written to a migration.
    """

    description = gettext_lazy("A rich text document")

    def __init__(
        self,
        *args,
        format=None,
        attachment_libraries=None,
        attachment_storage="default",
        attachment_upload_to=None,
        attachment_storages=None,
        **kwargs,
    ):
        self.given_format = format
        self.hold(
            attachment_libraries=attachment_libraries,
            attachment_storage=attachment_storage,
            attachment_upload_to=attachment_upload_to,
            attachment_storages=attachment_storages,
        )
        super().__init__(*args, **kwargs)

    @property
    def attachments(self):
        """Whether its images show attachments - given `attachment_libraries`."""
        return self.attachment_libraries is not None

    @property
    def format(self):
        return resolve_format(self.given_format)

    def contribute_to_class(self, cls, name, *args, **kwargs):
        super().contribute_to_class(cls, name, *args, **kwargs)
        if self.attachments:
            self.follow_uses(cls)

    def wrap(self, doc):
        """`doc` as this field stores it - tagged with its format."""
        return {"format": self.format.tag, "doc": doc}

    def doc(self, value):
        """The document `value` - as this field stores it - holds, refusing a value of another format."""
        tag = self.format.tag
        if not isinstance(value, dict) or set(value) != {"format", "doc"} or value["format"] != tag:
            raise ValidationError(
                _('A rich text value is {"format": "%(tag)s", "doc": {...}}.') % {"tag": tag},
                code="invalid_rich_text",
            )
        return value["doc"]

    def validate(self, value, model_instance):
        super().validate(value, model_instance)
        if value is None:
            return
        doc = self.doc(value)
        self.format.check(doc)
        if self.attachments:
            self.refuse_outside(self.format.references(doc, "attachment"))

    def shown(self, instance):
        value = getattr(instance, self.attname)
        return set() if value is None else set(self.references(value, "attachment"))

    def to_markdown(self, value):
        return self.format.to_markdown(self.doc(value))

    def from_markdown(self, text):
        """The value - as this field stores it - of the Markdown `text`."""
        return self.wrap(self.format.from_markdown(text))

    def to_text(self, value):
        return self.format.to_text(self.doc(value))

    def references(self, value, kind):
        return self.format.references(self.doc(value), kind)
