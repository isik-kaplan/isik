"""
Variables in a rich text document - an inline `variable` node naming one, `{"type": "variable", "attrs": {"name":
"company"}}`, its value the row's:

    body = RichTextField(
        variables=[
            Variable("company", label=_("Company name"), value=returns(settings.COMPANY_NAME), snapshot=True),
            Variable("version", label=_("Version"), value=lambda text: text.version.number, source="version.number"),
        ],
        snapshot_when=lambda text: text.version.status == Status.PUBLISHED,
    )

- `value` - a function of the row giving the variable's value: `returns(x)` for one the row doesn't change.
  Without a row - a document being written - it's called with None, unless `source` says where the value comes
  from: shown in its place.
- `snapshot=True` - its value frozen the first time the row is saved with `snapshot_when(row)` true, kept in the
  field's companion column `<field>_variables` - `{"frozen_at": ..., "values": {name: value}}` - each frozen value a
  JSON value. Unset, it's the row's value each time.

A document stores each variable by its name alone; `field.render_json(row)` gives it with each one's `value` and
`source` too, and `to_markdown()` and `to_text()` of that write each value in its place - `{{name}}` for one
without. A document naming a variable its field doesn't declare is refused at `full_clean()`.
"""

import re

from django.core.exceptions import ImproperlyConfigured
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone
from django.utils.text import format_lazy

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy


NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def variable_text(attrs):
    """A variable node's text - its value, else `{{name}}`."""
    value = attrs.get("value")
    return f"{{{{{attrs.get('name')}}}}}" if value is None else str(value)


class Variable:
    """A value a document shows by name - see the module."""

    def __init__(self, name, *, label, value, source=None, snapshot=False):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ImproperlyConfigured(
                _("A variable's name is a letter or _ and then letters, digits and _ - not %(name)r.") % {"name": name}
            )
        if not callable(value):
            raise ImproperlyConfigured(
                _("The variable %(name)s's value is a function of the row - returns(%(value)r) for a fixed one.")
                % {"name": name, "value": value}
            )
        self.name = name
        self.label = label
        self.value = value
        self.source = source
        self.snapshot = snapshot

    def __repr__(self):
        return f"Variable({self.name!r})"

    def resolved(self, row):
        """Its value for `row` - None naming none, where its value is its `source`'s, or its value without a row."""
        if row is None and self.source is not None:
            return None
        try:
            return self.value(row)
        except Exception as error:
            if row is not None:
                raise
            raise ImproperlyConfigured(
                _(
                    "The variable %(name)s has no value without a row - %(error)s. Give it source= to say where its "
                    "value comes from."
                )
                % {"name": self.name, "error": f"{type(error).__name__}: {error}"}
            ) from error


def declared(variables, snapshot_when):
    """`variables` by name, refused where two share a name or one freezes with nothing saying when."""
    by_name = {}
    for variable in variables:
        if variable.name in by_name:
            raise ImproperlyConfigured(_("Two variables are called %(name)s.") % {"name": variable.name})
        by_name[variable.name] = variable
    if snapshot_when is None and any(variable.snapshot for variable in variables):
        raise ImproperlyConfigured(
            _("%(names)s freeze - give the field snapshot_when=, saying when.")
            % {"names": ", ".join(variable.name for variable in variables if variable.snapshot)}
        )
    return by_name


class VariableSnapshotField(models.JSONField):
    """
    A rich text field's companion column - its frozen variables' values, `{"frozen_at": ..., "values": {...}}` - written
    as its row is first saved with the field's `snapshot_when(row)` true, and never after.
    """

    def __init__(self, *args, rich_text=None, **kwargs):
        self.rich_text = rich_text
        kwargs.setdefault("encoder", DjangoJSONEncoder)
        kwargs.setdefault("null", True)
        kwargs.setdefault("blank", True)
        kwargs.setdefault("editable", False)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        # As a JSONField: its freezing is its rich text field's, in the code.
        return name, "django.db.models.JSONField", args, kwargs

    def pre_save(self, model_instance, add):
        frozen = getattr(model_instance, self.attname)
        if frozen is None and self.rich_text.snapshot_when(model_instance):
            frozen = {
                "frozen_at": timezone.now().isoformat(),
                "values": {
                    variable.name: variable.resolved(model_instance)
                    for variable in self.rich_text.variables.values()
                    if variable.snapshot
                },
            }
            setattr(model_instance, self.attname, frozen)
        return frozen


def snapshot_field(rich_text, name):
    """The companion column of the rich text field `name` freezing variables."""
    return VariableSnapshotField(
        rich_text=rich_text,
        help_text=format_lazy(
            gettext_lazy("The values of {field}'s frozen variables, and when they froze."), field=name
        ),
        db_comment=f"The values of {name}'s frozen variables as they froze, and when - written once.",
    )
