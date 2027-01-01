"""
Migration operations carrying rows across an isik upgrade - in isik's migrations, and a project's own for a model
it owns. Each works in SQL on the state's table, never rendering the state's models: a swapped model names a
project's app the state may not hold yet.

0.93.0 - a use of an attachment or a reference names its row's model by `holder_label`, its lower-case
`app_label.model`, in place of a `holder_type` key to `ContentType`, and a reference's use its saver by
`named_by_id`, the user's primary key as text, in place of a `named_by` key. Between adding the new fields and
removing the old:

    CopyHolderLabels("referenceuse"),
    CopyNamedBy("referenceuse", into="named_by_text"),
"""

from django.conf import settings
from django.db import router
from django.db.migrations.operations.base import Operation


class _Copy(Operation):
    reversible = True
    reduces_to_sql = True

    def __init__(self, model_name):
        self.model_name = model_name.lower()

    def deconstruct(self):
        return self.__class__.__qualname__, [self.model_name], {}

    def state_forwards(self, app_label, state):
        # Rows change, the state doesn't.
        pass

    def _table(self, app_label, schema_editor, state):
        # The model's table - None where the model is swapped for a project's, or migrated elsewhere.
        model = state.models[app_label, self.model_name]
        swappable = model.options.get("swappable")
        chosen = getattr(settings, swappable, None) if swappable else None
        if chosen is not None and chosen.lower() != f"{app_label}.{self.model_name}":
            return None
        if not router.allow_migrate(schema_editor.connection.alias, app_label, model_name=self.model_name):
            return None
        return model.options.get("db_table") or f"{app_label}_{self.model_name}"

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        table = self._table(app_label, schema_editor, from_state)
        if table is not None:
            schema_editor.execute(self.sql(schema_editor.quote_name(table), schema_editor.quote_name))

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        # The old columns come back empty - what they held isn't kept.
        pass


class CopyHolderLabels(_Copy):
    """Fills each row's `holder_label` from its `holder_type`'s content type."""

    def sql(self, table, quote):
        return (
            f"UPDATE {table} SET holder_label = type.app_label || '.' || type.model "
            f"FROM {quote('django_content_type')} AS type WHERE type.id = {table}.holder_type_id"
        )

    def describe(self):
        return f"Copy {self.model_name}'s holder types into its holder labels"


class CopyNamedBy(_Copy):
    """Fills each row's `into` with its `named_by` user's primary key, as text."""

    def __init__(self, model_name, into):
        super().__init__(model_name)
        self.into = into

    def deconstruct(self):
        return self.__class__.__qualname__, [self.model_name], {"into": self.into}

    def sql(self, table, quote):
        return f"UPDATE {table} SET {quote(self.into)} = named_by_id::text"

    def describe(self):
        return f"Copy {self.model_name}'s named_by into {self.into}"
