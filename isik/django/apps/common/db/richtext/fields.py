"""
`RichTextField` - a JSON column holding one editor document, tagged with its format:

    body = RichTextField(format=Tiptap(schema_path="frontend/tiptap-schema.json"), attachments=True)

    {"format": "tiptap", "doc": {"type": "doc", "content": [...]}}

The field's `validate()` - run by `full_clean()` - refuses a value of another format or one its schema refuses.
Given `attachments=True`, it also refuses an image showing an attachment that doesn't exist, and each save writes
which attachments the row's document shows into the attachments app's `AttachmentUse` rows.
"""

from django.core.exceptions import ValidationError
from django.db import models

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.richtext.formats import resolve_format


class RichTextField(models.JSONField):
    """
    A JSON column holding a document of `format` - a `Format` (`Tiptap`, `ProseMirror`), or unset for the one
    `ISIK['DJANGO']['RICHTEXT']['FORMAT']` names, else `Tiptap()`. Neither the format nor `attachments` shapes the
    column, so neither is written to a migration.
    """

    description = gettext_lazy("A rich text document")

    def __init__(self, *args, format=None, attachments=False, **kwargs):
        self.given_format = format
        self.attachments = attachments
        super().__init__(*args, **kwargs)

    @property
    def format(self):
        return resolve_format(self.given_format)

    def contribute_to_class(self, cls, name, *args, **kwargs):
        super().contribute_to_class(cls, name, *args, **kwargs)
        if self.attachments and not cls._meta.abstract:
            from isik.django.apps.attachments.uses import follow

            follow(cls, self)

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
            from isik.django.apps.attachments.uses import missing_attachments

            missing = missing_attachments(self.format.references(doc, "attachment"))
            if missing:
                raise ValidationError(
                    _("It shows attachments that don't exist: %(ids)s.") % {"ids": ", ".join(missing)},
                    code="missing_attachment",
                )

    def to_markdown(self, value):
        return self.format.to_markdown(self.doc(value))

    def from_markdown(self, text):
        """The value - as this field stores it - of the Markdown `text`."""
        return self.wrap(self.format.from_markdown(text))

    def to_text(self, value):
        return self.format.to_text(self.doc(value))

    def references(self, value, kind):
        return self.format.references(self.doc(value), kind)
