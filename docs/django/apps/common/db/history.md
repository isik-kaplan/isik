# history

`track_events(**kwargs)` is a class decorator around `pghistory.track()`, pre-configured with
insert/update/delete event trackers so a model's history table always records all three without
repeating that setup at each call site. Extra `kwargs` pass straight through to
`pghistory.track()`.

- `trackers=[...]` records pghistory's own trackers instead of the three - each with a condition of
  its own (`UpdateEvent(condition=pghistory.AnyChange("name"))`). A condition comparing several columns
  on a `BaseModel` takes isik's [conditions](conditions.md), which leave `updated_at` and `version` out.
- `condition=` is the condition of the default update event alone, keeping insert and delete. Not
  with `trackers`, which carry their own - both is a `TypeError`.
- The event table is append-only: it refuses updates and deletes (pghistory's `append_only`, its
  trigger named `append_only`) and a `TRUNCATE` (`ProtectTruncate`, named `protect_truncate`) -
  `APPEND_ONLY_TRIGGERS` has both names. `append_only=EditableHistory(reason=...)` leaves a model's out,
  saying why - listed by `manage.py exemptions`; nothing else does, and pghistory's `PGHISTORY_APPEND_ONLY`
  isn't read. `isik.E030` refuses any event model of the project's - tracked here or by a bare
  `pghistory.track()` - whose table lacks the two, unless it says why. Something that must rewrite events - erasing a person, a test's backdating - steps
  past them with `pgtrigger.ignore()`, and a test's flush goes through on its own (see
  [the pytest plugin](README.md)).
- The event model is marked as isik's: `generated_models("event")` lists it (see
  [generated models](../generated.md)).

```python
from isik.django.apps.common.db import track_events

@track_events()
class Widget(BaseModel):
    name = models.CharField(max_length=100)
    count = models.IntegerField(default=0)
```

### A model `track_events()`'s defaults don't fit - `track_history()`

`track_history(*trackers, context_fields=(), append_only=None, **kwargs)` is `pghistory.track()` as you'd
call it - its trackers (pghistory's own when none), its table name, its options - with what isik holds every
history to: `context_fields`, a `ContextField` named like a tracked field refused, and the event table
append-only by the same default. `track_events()` is `track_history()` with its defaults added, so the two
can't drift apart.

```python
from isik.django.apps.common.db import track_history

@track_history(pghistory.UpdateEvent(condition=pghistory.AnyChange("ip")), context_fields=CONTEXT_FIELDS)
class TrackedSession(Session):
    class Meta:
        proxy = True
```

A bare `pghistory.track()` gets none of that - pghistory alone never refuses a `TRUNCATE` - and `isik.E030`
refuses its event model until its table refuses both; tracking it with `track_history()` instead does.

- Generates a `WidgetEvent` history model with a `pgh_label` (`"insert"`/`"update"`/`"delete"`)
  and `pgh_obj`/`pgh_obj_id` columns, populated by real Postgres triggers on `Widget` — requires
  `pghistory` and a Postgres backend; nothing fires without a real database.
- Names the event table after its table, `<table>_event` - pghistory's own name is the model's, the app
  label repeated, and stays put when the table it records is renamed. `meta={"db_table": ...}` names it
  otherwise.
- Gives the event table a `(pgh_obj, -pgh_id)` index (`object_stream_index(table)`, named `<table>_stream`) unless
  `obj_field=None` leaves it without a `pgh_obj`. Reading one object's history finds each event's
  predecessor with `pgh_obj_id = X AND pgh_id < N`, and on pghistory's own single-column `pgh_obj`
  index a page of history costs the square of the object's event count. Indexes passed in
  `meta={"indexes": [...]}` are kept next to it.

`history_index_problems(app_configs)` names each event model of those apps with a `pgh_obj` but no
`(pgh_obj, -pgh_id)` index - one `pghistory.track()` made directly, say. The system check `isik.E008`
reports them for the project's own apps (see [checks](../checks.md)).

`event_model_for(model)` returns that generated Event model - `event_model_for(Widget) is
WidgetEvent` - raising `ImproperlyConfigured` if `model` was never tracked. `isik.django.drf`'s
`generic_history_serializer()`/`HistoryMixin` (see
[drf/serializers/history.md](../../../drf/serializers/history.md)/
[drf/viewsets/history.md](../../../drf/viewsets/history.md)) are built on top of it.

`history_middleware_installed()` is `True` if `pghistory.middleware.HistoryMiddleware` (or a
subclass) is in `settings.MIDDLEWARE` - that's what stamps `user`/`url` into pghistory's context,
so tracked events carry an actor. Used by `HistoryMixin` to add actor filtering/serialization only
when it'll actually have data.

`open_history_context()` returns a copy of the pghistory context
[`HistoryContextMiddleware`](../middleware/history.md) opened for the request being served, or `None`
outside one. pghistory itself publishes no way to read the open context. It's read when called, so
it includes everything added since the request started: the `request.user` DRF authenticates in the
view, and any `pghistory.context(key=...)` a view adds. It's what
[`HistoryContextTask`](../../../celery/README.md) uses to carry a request's cause to a worker.

## A secret's change without its value - `hashed=`

`track_events(hashed=["code"])` (or `track_history(hashed=...)`) keeps a digest of each named column in its events
in place of the value: the history shows that it changed, never what it was or became. `exclude=` would hide the
change too.

```python
@track_events(hashed=["recovery_code", "pin"])
class Account(BaseModel):
    recovery_code = models.CharField(max_length=16)
    pin = models.IntegerField(null=True)
```

- The digest is HMAC-SHA256, in hex, of the table, the column, the row's primary key and the value, each
  length-prefixed. It's keyed by `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']`, which isn't stored in the database, so a
  dump can't be searched for a guessed value. Because the row is part of it, two rows holding one value don't show
  that they do. One row's events still compare, so its changes are listed. A NULL stays NULL.
- The event table's trigger (`digest_hashed_columns`) computes it, so every write is covered, whoever makes it.
  The key reaches Postgres as the session setting `isik.history_key`, which isik sets on every new connection.
  Without it the trigger refuses the event, and with it the write it records. `isik.E039` reports a hashed
  history while `DIGEST_KEY` is unset.
- The key is sent bound on the server (psycopg 3), so `pg_stat_activity` and a statement log show a placeholder, not
  the key. A server logging bound parameters (`log_parameter_max_length`) logs it.
- Behind a pooler sharing one connection between sessions - pgbouncer's transaction pooling - the session that
  writes isn't always the one the key was set on, and its writes are refused. `set_history_key(connection,
  local=True)` sets it for the transaction alone. Call it at the start of each transaction that writes a hashed
  history.
- A hashed field is a text, UUID or integer field, whose value reads as the same text in every session, on a history
  with a `pgh_obj`. Its event column is text.
- Rotating the key leaves one row's digests before and after the rotation unlike each other: its first change after
  it is listed whether or not the value changed.
- Events recorded before a column was hashed keep its values; the migration changes the column's type, not them.
- `history_digest(table, column, pk, value, key)` is the digest of `value`, to tell whether an event held it.
- [`generic_history_serializer()`](../../../drf/serializers/history.md) lists a hashed column's change as
  `[None, None]` without being told to, and never shows the digest.

A column the row itself keeps enciphered ([`EncryptedField`](../fields/encrypted.md)) needs none of this: its events
copy the ciphertext.

## Real, indexed columns from context - `ContextField`

pghistory's own `pgh_context` is JSON, joined off a shared table, and unindexed by default - fine
for the occasional `/history/` lookup, too slow as a real, frequent filter (e.g. "everything this
actor created"). `ContextField` stamps a genuine, indexable column on the event model instead,
from the same request-scoped context `pghistory.context()`/`HistoryMiddleware` already populate -
no separate middleware needed.

```python
from isik.django.apps.common.db import ContextField, track_events

@track_events(
    context_fields=[
        ContextField("actor", context_key="user", cast="uuid", field=models.ForeignKey(
            settings.AUTH_USER_MODEL, null=True, on_delete=models.DO_NOTHING, db_constraint=False,
        )),
    ],
    # Composes for free - meta= and context_fields= both feed the same pghistory.track() call.
    meta={"indexes": [models.Index(fields=["actor"], name="widget_event_actor_idx")]},
)
class Widget(BaseModel):
    ...
```

- `name` is the field's attribute name on the event model, same as any other field - indexing
  needs nothing isik-specific: `db_index=True` on the field, or a `Meta.indexes` entry above.
- `context_key` is the key read out of `pghistory.context(**metadata)` - defaults to `name`.
- `cast` is the Postgres type the extracted value is cast to; inferred for UUID/int/bigint/text/
  bool, required for `ForeignKey` (the related model may not be loaded yet when this runs).
- `on_delete=models.DO_NOTHING, db_constraint=False` mirrors pghistory's own default for
  `pgh_obj`/`pgh_context` - an event row is a historical record and shouldn't vanish or block a
  delete just because the actor/tenant it once pointed to is gone.
- Outside any `pghistory.context()`/`HistoryMiddleware` block (a management command, a Celery
  task with no context set), the column is just `NULL` - give it `null=True`.

Name a context field `"actor"` (as above) and `generic_history_serializer()`/`HistoryMixin` treat
its `actor_id` column as the real thing rather than a name collision with their own JSON-derived
`actor_id` - the real, typed column wins and the JSON annotation is skipped, instead of raising
`ImproperlyConfigured`. `HistoryMixin`'s built-in `actor` *filter* follows the same precedent, and
any other `ContextField` is filterable the same way via
[`context_field_filter()`](../../../drf/viewsets/history.md).

A `ContextField` named like a field the history tracks (`name`, or `name_id` for a foreign key) is
refused with `ImproperlyConfigured` naming each one: the event model would hold the context's value
where the row's own was, and every event would lose it.

`context_fields_trigger(context_fields)` returns `(attrs, trigger)` - the event model's columns for
those context fields and the trigger stamping them - for a project building an event model with
`pghistory.track()` itself rather than through `track_events()`.

## A column on the context table - `AddContextColumn`

pghistory keeps one context row per request (or task, or `pghistory.context()` block), and every event row the
request writes points at it through `pgh_context`. A key of its metadata - a request id, a correlation id, a
tenant - becomes a real, typed, indexed column of that table with `AddContextColumn`, a migration operation
in a migration of the project's own:

```python
from isik.django.apps.common.db import AddContextColumn

class Migration(migrations.Migration):
    dependencies = [("yourapp", "0006_..."), ("pghistory", "0006_delete_aggregateevent")]
    operations = [
        AddContextColumn("request_id", "uuid"),
        AddContextColumn("correlation_id", "uuid"),
        AddContextColumn("tenant", "text", key="schema", index=False),
    ]
```

- The column is generated by Postgres from the row's metadata, on every write of the row - pghistory writes
  its rows as it always does.
- `column_type` is `"uuid"` or `"text"`. A value a `"uuid"` column can't read is held there as NULL, and the
  metadata keeps it as written - the write goes through.
- `key` is the metadata key it reads, `name` unless given; `index=False` leaves it unindexed.
- Reversed, the column and its index go. Adding one rewrites the context table once.

`context_rows(request_id=...)` reads one: the context rows whose column holds the value, as a queryset of
pghistory's `Context`, for filtering any event model by -
`WidgetEvent.objects.filter(pgh_context__in=context_rows(correlation_id=...))`. One column per call.

A column on each event table instead - for filtering one model's events by it - is a [`ContextField`](#real-indexed-columns-from-context---contextfield).
