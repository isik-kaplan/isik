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
from django.utils import timezone

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.django.apps.attachments.fields import ShowsAttachments
from isik.django.apps.common.db.richtext.formats import resolve_format
from isik.django.apps.common.db.richtext.variables import declared, snapshot_field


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
        variables=(),
        snapshot_when=None,
        **kwargs,
    ):
        self.given_format = format
        self.variables = declared(variables, snapshot_when)
        self.snapshot_when = snapshot_when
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

    @property
    def freezes(self):
        """Whether it freezes variables - into its companion column, `<name>_variables`."""
        return any(variable.snapshot for variable in self.variables.values())

    @property
    def snapshot_name(self):
        return f"{self.name}_variables"

    def contribute_to_class(self, cls, name, *args, **kwargs):
        super().contribute_to_class(cls, name, *args, **kwargs)
        if self.attachments:
            self.follow_uses(cls)
        # An abstract model's children each add their own, as their copy of it is added.
        if self.freezes and not cls._meta.abstract:
            cls.add_to_class(self.snapshot_name, snapshot_field(self, name))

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
        undeclared = sorted({str(name) for name in self.format.variables(doc)} - set(self.variables))
        if undeclared:
            raise ValidationError(
                _("%(field)s has no variable called %(names)s.") % {"field": self.name, "names": ", ".join(undeclared)},
                code="variable",
            )

    def pre_save(self, model_instance, add):
        # Each variable stored by its name alone - its value is the row's, given as it's rendered.
        value = super().pre_save(model_instance, add)
        if isinstance(value, dict) and "doc" in value:
            value = {**value, "doc": self._with_variables(value["doc"], lambda attrs: {"name": attrs.get("name")})}
            setattr(model_instance, self.attname, value)
        return value

    def _with_variables(self, node, attrs_of):
        """`node` with each variable's attrs `attrs_of(its attrs)`."""
        if not isinstance(node, dict):
            return node
        node = dict(node)
        if node.get("type") == self.format.names["variable"]:
            node["attrs"] = attrs_of(node.get("attrs") or {})
        if isinstance(node.get("content"), list):
            node["content"] = [self._with_variables(child, attrs_of) for child in node["content"]]
        return node

    def freeze(self, row):
        """
        Freezes `row`'s snapshot variables into its companion column, unsaved - True where it froze them, False where
        they were frozen already or it freezes none.
        """
        if not self.freezes or getattr(row, self.snapshot_name) is not None:
            return False
        values = {name: variable.resolved(row) for name, variable in self.variables.items() if variable.snapshot}
        setattr(row, self.snapshot_name, {"frozen_at": timezone.now().isoformat(), "values": values})
        return True

    def variable_values(self, row):
        """
        Each variable for `row` - `{name, label, snapshot, value, source, frozen_at}`: a frozen one's frozen value,
        else its value for the row. Without a row, one with a `source` has none.
        """
        frozen = getattr(row, self.snapshot_name) if row is not None and self.freezes else None
        values = []
        for variable in self.variables.values():
            thawed = not (variable.snapshot and frozen is not None and variable.name in frozen["values"])
            values.append(
                {
                    "name": variable.name,
                    "label": str(variable.label),
                    "snapshot": variable.snapshot,
                    "value": variable.resolved(row) if thawed else frozen["values"][variable.name],
                    "source": variable.source,
                    "frozen_at": None if thawed else frozen["frozen_at"],
                }
            )
        return values

    def render_json(self, row, value=None):
        """
        `value` - unset, `row`'s - with each variable's `value` and `source` given: still a document of its format,
        written in Markdown or text with each value in its place. `row` None renders a document no row holds yet.
        """
        value = getattr(row, self.attname) if value is None else value
        values = {each["name"]: each for each in self.variable_values(row)}

        def given(attrs):
            name = attrs.get("name")
            known = values.get(name, {})
            return {"name": name, "value": known.get("value"), "source": known.get("source")}

        return {**value, "doc": self._with_variables(self.doc(value), given)}

    def render_markdown(self, row):
        """`row`'s document as Markdown, each variable's value in its place."""
        return self.to_markdown(self.render_json(row))

    def render_text(self, row):
        """`row`'s document as plain text, each variable's value in its place."""
        return self.to_text(self.render_json(row))

    def shown(self, instance):
        value = getattr(instance, self.attname)
        return set() if value is None else set(self.references(value, "attachment"))

    def to_markdown(self, value):
        return self.format.to_markdown(self.doc(value))

    def from_markdown(self, text):
        """The value - as this field stores it - of the Markdown `text`, each `{{name}}` of its variables one."""
        return self.wrap(self.format.from_markdown(text, self.variables))

    def to_text(self, value):
        return self.format.to_text(self.doc(value))

    def references(self, value, kind):
        return self.format.references(self.doc(value), kind)
