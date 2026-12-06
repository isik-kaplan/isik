"""
The triggers freezing a published document version - `FrozenOncePublished` on the version, `FrozenWithVersion` on
its texts. Each reads its tables and columns off the model, so a project's own models carry them as they are.
"""

import pgtrigger
from django.apps import apps
from django.db import connection

from isik.django.apps.documents import swapping
from isik.django.apps.documents.choices import Status


def _quoted(name):
    return connection.ops.quote_name(name)


class FrozenOncePublished(pgtrigger.Trigger):
    """Refuses any change to a published version, and its deletion - a draft changes and goes freely."""

    when = pgtrigger.Before
    operation = pgtrigger.Update | pgtrigger.Delete

    def get_func(self, model):
        status = _quoted(model._meta.get_field("status").column)
        return (
            f"IF OLD.{status} = '{Status.PUBLISHED}' THEN "
            f"RAISE EXCEPTION '{model._meta.label}: a published version is frozen.' USING ERRCODE = 'check_violation'; "
            "END IF; "
            "IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; RETURN NEW;"
        )


class FrozenWithVersion(pgtrigger.Trigger):
    """Refuses adding, changing or deleting a text of a published version."""

    when = pgtrigger.Before
    operation = pgtrigger.Insert | pgtrigger.Update | pgtrigger.Delete

    def get_func(self, model):
        column = _quoted(model._meta.get_field("version").column)
        # A model swapped out - isik's own, in a project owning it - never has a table, so its trigger stays as isik
        # shipped it, naming isik's version table, and the shipped migration stays the one it matches.
        versions = (
            apps.get_model(swapping.DEFAULTS[swapping.VERSION_MODEL])
            if model._meta.swapped
            else model._meta.get_field("version").related_model
        )
        table = _quoted(versions._meta.db_table)
        key = _quoted(versions._meta.pk.column)
        status = _quoted(versions._meta.get_field("status").column)
        refuse = (
            f"RAISE EXCEPTION '{model._meta.label}: the text of a published version is frozen.' "
            "USING ERRCODE = 'check_violation';"
        )

        def published(row):
            return f"EXISTS (SELECT 1 FROM {table} WHERE {key} = {row}.{column} AND {status} = '{Status.PUBLISHED}')"

        return (
            f"IF TG_OP <> 'INSERT' AND {published('OLD')} THEN {refuse} END IF; "
            f"IF TG_OP <> 'DELETE' AND {published('NEW')} THEN {refuse} END IF; "
            "IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; RETURN NEW;"
        )
