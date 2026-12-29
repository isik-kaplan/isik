# db

- [concurrency](concurrency.md) — `ConcurrencyToken`, `concurrency_relations`, `with_concurrency_etags`, `concurrency_token_problems`, `assert_concurrency_field_changes`, `concurrency_etag` - the field a row's version is read from
- [conditions](conditions.md) — `AnyChange`, `AnyDontChange`, `AllChange`, `AllDontChange`, `kept_field_condition_problems` - trigger conditions leaving `version` and `updated_at` out
- [constraints](constraints.md) — `as_condition`, `no_database_form`, `python_only_validator` - a validator's rule at the column; `fitted_name`, `identifier_problems`
- [scopes](scopes.md) — `ScopedModel`, `ScopedForeignKey`, `ScopedForeignKeyConstraint`, `scoped_key_problems` - rows the database keeps in one scope, a key of two columns referencing its target's scope and id
- [choices](choices.md) — `EnumField`, `with_choice_rules`, `ChoiceRules` - a field's retired values and the moves between its values, held in Python and at the column
- [names](names.md) — `declared_name_problems` - each name a model leaves Django to generate: table, indexes, related names, join tables, verbose names
- [fields](fields.md) — `redeclare`, `if_unset` - a field an abstract base declares, declared again as the model's own with only what's given changed
- [history](history.md) — `track_events`, `ContextField`, `context_fields_trigger`, `event_model_for`, `history_index_problems`, `history_middleware_installed`, `open_history_context` - pghistory-backed model history
- [lookups](lookups.md) — registers the `length` field lookup
- [models](models.md) — `BaseModel`, `VersionedModel`, `database_kept_fields`, `bookkeeping_fields`, `touch_rows`, `new_primary_key`, `uuid7`, `meta_inheritance_problems`
- [richtext](richtext.md) — `RichTextField`, `Format`, `ProseMirror`, `Tiptap` - an editor's document in a JSON column, checked and written as Markdown (`richtext` extra)
- [orm](orm.md) — `starts_with`, `get_object_or_none`, `with_python_defaults`
- `triggers.py` — `ProtectTruncate` (a BEFORE TRUNCATE trigger refusing every `TRUNCATE`, `pgtrigger.ignore()` aside), `allow_truncate()`, `ignore_triggers(*uris)` - `pgtrigger.ignore()` around a savepoint of its own, so a write inside that a trigger refuses raises its own error and leaves the transaction usable, where `pgtrigger.ignore()` alone ends in "current transaction is aborted" - and `flushing_through_truncate_protection()` for a test's flush - isik's pytest plugin opens it for the whole session wherever a table refuses a `TRUNCATE`, so a `transaction=True` test needs nothing in `conftest.py` (under `unittest`, open it around the run yourself). A table whose rows a `pgtrigger.Protect` keeps from a DELETE wants one beside it - `isik.E015` holds a project's to it. Its twin can't carry the delete protection's condition: a TRUNCATE fires one statement trigger with no row to read, so it refuses the whole table
- `documentation.py` — `documentation_problems(app_configs, inherited_from_libraries)`: fields without `help_text` or `db_comment`, what the system check `isik.E010` reports (see [checks](../checks.md))
