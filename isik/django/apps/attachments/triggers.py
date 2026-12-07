"""
The triggers keeping what the attachment tables say of each other true, whatever writes:

- `NamedAsItsAttachment` on a membership - its `name` is its attachment's, so a library's names are unique.
- `NameKeptByMemberships` on an attachment - renaming it renames its memberships, refused where a library has the
  name already.
- `UnusedSince` on a use - its attachment's `unused_since` cleared while anything shows it, and stamped as the
  last use goes.

Each reads its tables and columns off the models. A model swapped out - isik's own, in a project owning it - never
has a table, so its trigger names isik's own tables, and the shipped migration stays the one it matches.
"""

import pgtrigger
from django.apps import apps
from django.db import connection

from isik.django.apps.attachments import swapping


def _quoted(name):
    return connection.ops.quote_name(name)


def _model(model, setting, getter):
    """The model `setting` names beside `model` - isik's own for a model swapped out, else the project's."""
    return apps.get_model(swapping.DEFAULTS[setting]) if model._meta.swapped else getter()


def _column(model, name):
    return _quoted(model._meta.get_field(name).column)


class NamedAsItsAttachment(pgtrigger.Trigger):
    """Sets a membership's `name` to its attachment's as it's written."""

    when = pgtrigger.Before
    operation = pgtrigger.Insert | pgtrigger.Update

    def get_func(self, model):
        attachments = _model(model, swapping.ATTACHMENT_MODEL, swapping.get_attachment_model)
        return (
            f"NEW.{_column(model, 'name')} := (SELECT {_column(attachments, 'name')} "
            f"FROM {_quoted(attachments._meta.db_table)} "
            f"WHERE {_quoted(attachments._meta.pk.column)} = NEW.{_column(model, 'attachment')}); "
            "RETURN NEW;"
        )


class NameKeptByMemberships(pgtrigger.Trigger):
    """Renames an attachment's memberships as it's renamed."""

    when = pgtrigger.After
    operation = pgtrigger.UpdateOf("name")

    def get_func(self, model):
        memberships = _model(model, swapping.MEMBERSHIP_MODEL, swapping.get_membership_model)
        return (
            f"UPDATE {_quoted(memberships._meta.db_table)} SET {_column(memberships, 'name')} = "
            f"NEW.{_column(model, 'name')} "
            f"WHERE {_column(memberships, 'attachment')} = NEW.{_quoted(model._meta.pk.column)}; "
            "RETURN NULL;"
        )


class UnusedSince(pgtrigger.Trigger):
    """Clears the attachment a use is added to's `unused_since`, and stamps it as its last use goes."""

    when = pgtrigger.After
    operation = pgtrigger.Insert | pgtrigger.Update | pgtrigger.Delete

    def get_func(self, model):
        attachments = _model(model, swapping.ATTACHMENT_MODEL, swapping.get_attachment_model)
        table, key = _quoted(attachments._meta.db_table), _quoted(attachments._meta.pk.column)
        since = _column(attachments, "unused_since")
        column = _column(model, "attachment")
        uses = _quoted(model._meta.db_table)
        return (
            f"IF TG_OP <> 'INSERT' AND NOT EXISTS (SELECT 1 FROM {uses} WHERE {column} = OLD.{column}) THEN "
            f"UPDATE {table} SET {since} = clock_timestamp() WHERE {key} = OLD.{column}; END IF; "
            f"IF TG_OP <> 'DELETE' THEN UPDATE {table} SET {since} = NULL WHERE {key} = NEW.{column}; END IF; "
            "RETURN NULL;"
        )
