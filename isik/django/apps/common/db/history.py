import copy
import hashlib
import hmac
from contextvars import ContextVar
from dataclasses import dataclass

import pghistory
import pgtrigger
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models.fields.related import lazy_related_operation
from django.utils.module_loading import import_string
from pghistory.core import DeleteEvent, InsertEvent, UpdateEvent
from pghistory.middleware import HistoryMiddleware

from isik._internal.translation import gettext as _
from isik.common.utils.exemptions import Exemption
from isik.common.utils.sentinel import Sentinel
from isik.django.apps.common.db.constraints import fitted_name
from isik.django.apps.common.db.triggers import ProtectTruncate
from isik.django.apps.common.generated import mark_generated
from isik.django.conf import django_setting


_NOT_GIVEN = Sentinel("TRACK_EVENTS_NOT_GIVEN")

_INFERRED_CASTS = {
    models.UUIDField: "uuid",
    models.BooleanField: "boolean",
    models.BigIntegerField: "bigint",
    models.BigAutoField: "bigint",
    models.SmallIntegerField: "integer",
    models.IntegerField: "integer",
    models.AutoField: "integer",
    models.SlugField: "text",
    models.TextField: "text",
    models.CharField: "text",
}

# The metadata of the pghistory context HistoryContextMiddleware opened: the live dict itself, which
# pghistory keeps adding to (DRF's authenticated user arrives after the middleware has run). A
# ContextVar rather than a thread-local, because an async server runs many requests on one thread.
_open_history_context = ContextVar("isik_open_history_context", default=None)


@dataclass(frozen=True)
class ContextField:
    """
    One concrete, indexed column on a tracked model's event table, stamped from pghistory's own
    request-scoped context (`pghistory.context()`/`HistoryMiddleware`) at insert time - a real,
    indexable column instead of a `pgh_context__<key>` JSON lookup done at query time. Pass one
    or more to `track_events(context_fields=[...])`.

        track_events(
            context_fields=[
                ContextField("actor", context_key="user", cast="uuid", field=models.ForeignKey(
                    settings.AUTH_USER_MODEL, null=True, on_delete=models.DO_NOTHING, db_constraint=False,
                )),
                # A multi-tenant setup: "tenant" lives only in the shared public schema, unlike
                # "actor" above which is local to whichever tenant schema this migrates into.
                ContextField("tenant", context_key="organization", cast="uuid", field=models.ForeignKey(
                    "organizations.Organization", null=True, on_delete=models.DO_NOTHING, db_constraint=False,
                )),
            ],
            # Composes for free - meta= and context_fields= both just feed the same
            # pghistory.track()/create_event_model() call, nothing isik-specific about it.
            meta={"indexes": [models.Index(fields=["tenant", "actor"], name="widget_event_tenant_actor_idx")]},
        )

    `name` is the field's attribute name on the event model, same as any other model field -
    indexing needs nothing isik-specific: a plain `db_index=True` on the field for a single-column
    index (skip it if a `Meta.indexes` entry below already covers that field as its leftmost
    column - redundant otherwise), or `meta={"indexes": [...]}` above for a composite one.

    `on_delete=models.DO_NOTHING, db_constraint=False` (mirroring pghistory's own default for
    `pgh_obj`/`pgh_context`) is usually what you want on a `ForeignKey` here: an event row is a
    historical record, and it shouldn't vanish or block a delete just because the actor/tenant it
    once pointed to is gone.

    `context_key` is the key read out of whatever `pghistory.context(**metadata)`/
    `HistoryMiddleware.get_context()` attached - defaults to `name`.

    `cast` is the Postgres type the extracted JSON value is cast to before assignment. Inferred
    for a handful of self-contained field types (UUID/int/bigint/text/bool); required for
    `ForeignKey` - the related model may not be loaded yet when this runs (this can execute at
    import time, before `INSTALLED_APPS` has finished loading), so it can't be resolved for you -
    and for anything else outside that short list.
    """

    name: str
    field: models.Field
    context_key: str | None = None
    cast: str | None = None

    def resolved_context_key(self):
        return self.context_key or self.name

    def resolved_cast(self):
        if self.cast:
            return self.cast
        for field_type, cast in _INFERRED_CASTS.items():
            if isinstance(self.field, field_type):
                return cast
        raise TypeError(
            _(
                "ContextField(%(name)r) needs cast= - can't infer a Postgres type for "
                "%(field)r (only %(inferred)s are inferred; "
                "ForeignKey always needs an explicit cast)."
            )
            % {"name": self.name, "field": self.field, "inferred": ", ".join(t.__name__ for t in _INFERRED_CASTS)}
        )

    def column(self):
        # A copy - set_attributes_from_name() is also what Field.contribute_to_class() calls
        # when this same field instance is actually attached to the event model (in
        # context_fields_trigger() below), and doing it here first, just to read the
        # resulting column name for the trigger SQL, must not disturb that later, real attach.
        probe = copy.copy(self.field)
        probe.set_attributes_from_name(self.name)
        return probe.column


def context_fields_trigger(context_fields):
    """
    `context_fields` -> (the event model's `attrs` for those fields, the one trigger that stamps
    all of them) - what `track_events()` adds to its `pghistory.track()` call, for a project calling
    `pghistory.track()` itself to add the same. Combined into a single `BEFORE INSERT` trigger rather
    than one per field - one trigger firing is cheaper than several, and there's no ordering to get
    wrong between them.

    `current_setting('pghistory.context_metadata', true)` is the Postgres session variable
    `pghistory.context()`/`HistoryMiddleware` already populate before every statement (also what
    `pghistory.ContextJSONField` denormalization reads) - not documented public API, but reading
    it needs no separate middleware of our own.
    """
    if not context_fields:
        return {}, None

    attrs = {cf.name: cf.field for cf in context_fields}
    # Recorded on the generated event model so generic_history_serializer()/HistoryMixin can tell
    # when one of these real columns already covers a name they'd otherwise reserve for themselves
    # (currently just actor_id) - a real, indexed column and their own JSON-derived fallback are the
    # same fact, and the real one should win rather than collide with or get shadowed by it.
    attrs["pgh_context_field_names"] = frozenset(
        f"{cf.name}_id" if isinstance(cf.field, models.ForeignKey) else cf.name for cf in context_fields
    )
    # The ContextField instances themselves, not just their resolved names - HistoryMixin's
    # context_field_filter() needs the original (unattached) Field back to build a filter over it.
    attrs["pgh_context_fields"] = tuple(context_fields)
    assignments = "\n".join(
        f"NEW.\"{cf.column()}\" = (NULLIF(current_setting('pghistory.context_metadata', true), '')"
        f"::jsonb ->> '{cf.resolved_context_key()}')::{cf.resolved_cast()};"
        for cf in context_fields
    )
    trigger = pgtrigger.Trigger(
        name="stamp_context_fields",
        when=pgtrigger.Before,
        operation=pgtrigger.Insert,
        func=f"{assignments}\nRETURN NEW;",
    )
    return attrs, trigger


# The session setting a hashed column's digest is keyed by - set_history_key() sets it.
HISTORY_KEY_SETTING = "isik.history_key"
# The fields a hashed column can be: those whose value reads as the same text in every session.
_HASHABLE = (models.CharField, models.TextField, models.UUIDField, models.IntegerField)
# HMAC's block and pads (RFC 2104), for SHA-256.
_BLOCK, _INNER_PAD, _OUTER_PAD = 64, 0x36, 0x5C


def _part(text):
    """`text` length-prefixed, so no two sequences of parts run together into the same message."""
    return f"{len(text)}:{text}"


def hashed_columns_trigger(model, hashed):
    """
    `hashed` - field names of `model` - -> (the event model's `attrs` for them, the one trigger replacing each in an
    event with its digest), what `track_history(hashed=...)` adds to its `pghistory.track()` call.

    The digest is HMAC-SHA256 (hex) of the table, the column, the row's primary key and the value, each
    length-prefixed: keyed by the session setting `isik.history_key` (`set_history_key()`), so a dump of the database
    can't be searched for a guessed value, and by row, so two rows holding one value don't show it. A NULL stays NULL.
    Without the key set, the event - and the write it records - is refused.
    """
    if not hashed:
        return {}, None
    fields = [model._meta.get_field(name) for name in hashed]
    table = model._meta.concrete_model._meta.db_table
    attrs = {
        field.name: models.TextField(
            null=field.null,
            blank=field.blank,
            db_column=field.db_column,
            verbose_name=field.verbose_name,
            help_text=field.help_text,
            db_comment=field.db_comment,
        )
        for field in fields
    }
    attrs["pgh_hashed_fields"] = frozenset(hashed)
    digests = "\n".join(
        f'IF NEW."{field.column}" IS NOT NULL THEN\n'
        f'    NEW."{field.column}" := encode(sha256(_outer || sha256(_inner || convert_to('
        f"'{_part(table)}{_part(field.column)}' || length(NEW.pgh_obj_id::text) || ':' || NEW.pgh_obj_id::text"
        f" || length(NEW.\"{field.column}\") || ':' || NEW.\"{field.column}\", 'UTF8'))), 'hex');\n"
        "END IF;"
        for field in fields
    )
    func = f"""
        _key := convert_to(COALESCE(current_setting('{HISTORY_KEY_SETTING}', true), ''), 'UTF8');
        IF _key = ''::bytea THEN
            RAISE EXCEPTION '{HISTORY_KEY_SETTING} is unset, so there is nothing to key a hashed column''s digest by';
        END IF;
        IF length(_key) > {_BLOCK} THEN
            _key := sha256(_key);
        END IF;
        _key := _key || decode(repeat('00', {_BLOCK} - length(_key)), 'hex');
        _inner := _key;
        _outer := _key;
        FOR _i IN 0..{_BLOCK - 1} LOOP
            _inner := set_byte(_inner, _i, get_byte(_key, _i) # {_INNER_PAD});
            _outer := set_byte(_outer, _i, get_byte(_key, _i) # {_OUTER_PAD});
        END LOOP;
        {digests}
        RETURN NEW;
    """
    trigger = pgtrigger.Trigger(
        name="digest_hashed_columns",
        when=pgtrigger.Before,
        operation=pgtrigger.Insert,
        declare=[("_key", "bytea"), ("_inner", "bytea"), ("_outer", "bytea")],
        func=func,
    )
    return attrs, trigger


def history_digest(table, column, pk, value, key):
    """The digest `hashed_columns_trigger()` keeps of `value`, in `column` of `table`'s row `pk` - to tell whether
    an event held a value, without the event holding it."""
    message = "".join(_part(str(part)) for part in (table, column, pk, value))
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def set_history_key(connection, *, local=False):
    """
    Sets `connection`'s `isik.history_key` to `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']` - isik does it on every new
    connection. `local=True` sets it for the transaction alone, for a connection a pooler shares between sessions
    (pgbouncer's transaction pooling), where a session setting reaches only the session that set it.

    Sent bound on the server, so the key isn't in the statement's text - `pg_stat_activity` and a statement log show
    the placeholder. A server logging bound parameters (`log_parameter_max_length`) logs it.
    """
    import psycopg

    key = django_setting("HISTORY", "DIGEST_KEY")
    if not key:
        return
    connection.ensure_connection()
    with psycopg.Cursor(connection.connection) as cursor:
        cursor.execute("SELECT set_config(%s, %s, %s)", [HISTORY_KEY_SETTING, key, local])


def _set_history_key(sender, connection, **kwargs):
    if connection.vendor == "postgresql":
        set_history_key(connection)


def hashed_history_problems(app_configs):
    """
    Each event model of `app_configs` keeping a digest of a column while `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']`
    is unset - every write it records would be refused. The system check `isik.E039` reports them.
    """
    if django_setting("HISTORY", "DIGEST_KEY"):
        return []
    labels = {config.label for config in app_configs}
    return [
        _(
            "%(model)s keeps digests of %(fields)s, and ISIK['DJANGO']['HISTORY']['DIGEST_KEY'] is unset - every "
            "write it records would be refused."
        )
        % {"model": model._meta.label, "fields": ", ".join(sorted(model.pgh_hashed_fields))}
        for model in apps.get_models()
        if getattr(model, "pgh_hashed_fields", None) and model._meta.app_label in labels
    ]


def _refuse_unhashable(cls, hashed, fields, exclude, obj_field):
    if not hashed:
        return
    if obj_field is None:
        raise ImproperlyConfigured(
            _("%(model)s's history has no pgh_obj to key a hashed column's digest by - hashed= needs one.")
            % {"model": cls.__name__}
        )
    for name in hashed:
        field = next((each for each in cls._meta.concrete_fields if each.name == name), None)
        tracked = field is not None and (fields is None or name in fields) and name not in (exclude or ())
        if not tracked or field.is_relation or not isinstance(field, _HASHABLE):
            raise ImproperlyConfigured(
                _(
                    "%(model)s's history can't hash %(field)r - hashed= takes tracked text, UUID and integer fields, "
                    "whose value reads as the same text in every session."
                )
                % {"model": cls.__name__, "field": name}
            )


def object_stream_index(table):
    """
    `(pgh_obj, -pgh_id)` - what reading one object's history needs. Each event's predecessor is found
    with `pgh_obj_id = X AND pgh_id < N`; on pghistory's own single-column `pgh_obj` index, a page of a
    stream costs the square of the stream's length. `track_events()` adds it to every event table
    that has a stream. Named after `table`, the event table's: `<table>_stream`, fitted inside Django's
    30 characters an index name may have.
    """
    return models.Index(
        fields=["pgh_obj", "-pgh_id"], name=fitted_name(table, "stream", limit=models.Index.max_name_length)
    )


def _context_field_names(context_field):
    """The names a ContextField takes on its event model: its own, and its column's for a foreign key."""
    names = {context_field.name}
    if isinstance(context_field.field, models.ForeignKey):
        names.add(f"{context_field.name}_id")
    return names


def _refuse_colliding_context_fields(cls, context_fields, fields, exclude):
    tracked = [
        field
        for field in cls._meta.concrete_fields
        if (fields is None or field.name in fields) and field.name not in (exclude or ())
    ]
    taken = {name for field in tracked for name in (field.name, field.attname)}
    colliding = sorted(name for context_field in context_fields for name in _context_field_names(context_field) & taken)
    if colliding:
        # The event model would get the context field in place of the tracked column, and every event
        # would record the context's value where the row's was - the row's own value lost.
        raise ImproperlyConfigured(
            _(
                "%(model)s's history has ContextFields named like its own tracked fields: %(names)s - name them "
                "otherwise, or leave those fields out of the history."
            )
            % {"model": cls.__name__, "names": ", ".join(colliding)}
        )


# The triggers keeping an event table track_events() makes append-only, by name: pghistory's own, refusing an update
# or a delete, and the ProtectTruncate beside it.
APPEND_ONLY_TRIGGERS = ("append_only", "protect_truncate")

# Where a history that can be edited keeps why, on its event model.
EDITABLE_HISTORY = "isik_editable_history"


class EditableHistory(
    Exemption,
    rule="isik.django.history.editable",
    why=(
        "A history whose events can be updated, deleted or truncated records what someone left there, not what "
        "happened."
    ),
):
    """Why a model's history can be edited - `track_history(append_only=EditableHistory(reason=...))`."""


def _append_only(append_only):
    """Whether a history is append-only: unless it's an `EditableHistory`, saying why not."""
    if append_only is None:
        return True
    if isinstance(append_only, EditableHistory):
        return False
    raise TypeError(
        _("append_only takes EditableHistory(reason=...) - a history is append-only unless it says why it isn't.")
    )


def history_append_only_problems(app_configs):
    """
    Each event model of `app_configs` - tracked by isik or by a bare `pghistory.track()` - whose table doesn't refuse
    an update, a delete and a TRUNCATE of its events (`APPEND_ONLY_TRIGGERS`), and doesn't say why with an
    `EditableHistory`. The system check `isik.E030` reports them.
    """
    labels = {config.label for config in app_configs}
    triggers = {}
    for model, trigger in pgtrigger.registered():
        triggers.setdefault(model, set()).add(trigger.name)
    return [
        _(
            "%(model)s's history can be edited - its table refuses no update, delete or TRUNCATE of its events. Track "
            "it with track_events() or track_history(), or say why with append_only=EditableHistory(reason=...)."
        )
        % {"model": model._meta.label}
        for model in apps.get_models()
        if getattr(model, "pgh_tracked_model", None) is not None
        and model._meta.app_label in labels
        and model._meta.managed
        and not model._meta.proxy
        and getattr(model, EDITABLE_HISTORY, None) is None
        and not set(APPEND_ONLY_TRIGGERS) <= triggers.get(model, set())
    ]


def track_history(*trackers, context_fields=(), append_only=None, hashed=(), **kwargs):
    """
    `pghistory.track()` as called - its trackers (pghistory's own when none), its table name and options -
    with what isik holds every history to, for a model `track_events()`'s own defaults don't fit (a proxy
    over another app's model, a tracker set of its own):

        @track_history(UpdateEvent(condition=pghistory.AnyChange("name")), context_fields=CONTEXT_FIELDS)
        class TrackedSession(Session):
            class Meta:
                proxy = True

    - `context_fields` - each a real, indexed column of the event table (`ContextField`). One named like a
      field the history tracks is refused: the event model would hold the context's value where the row's
      was.
    - `append_only` - the event table refuses updates and deletes (pghistory's own option, its trigger
      `append_only`) and a TRUNCATE (`ProtectTruncate`, `protect_truncate`) - both named in
      `APPEND_ONLY_TRIGGERS`. `EditableHistory(reason=...)` leaves them out, saying why - it's listed by
      `manage.py exemptions`, and the event model carries it, which `isik.E030` reads. Nothing else does:
      pghistory's `PGHISTORY_APPEND_ONLY` isn't read, a history that can be edited isn't one.

    - `hashed` - tracked fields whose events keep a digest of the value in its place (`hashed_columns_trigger()`):
      the history shows that it changed, never what it was. A text, UUID or integer field, on a history with a
      `pgh_obj`. Needs `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']` (`isik.E039`). Events recorded before a column was
      hashed keep its values.

    The event model is marked as isik's (`generated_models("event")`).
    """

    def track_model_history(cls):
        _refuse_colliding_context_fields(cls, context_fields, kwargs.get("fields"), kwargs.get("exclude"))
        _refuse_unhashable(
            cls, hashed, kwargs.get("fields"), kwargs.get("exclude"), kwargs.get("obj_field", _NOT_GIVEN)
        )
        options = dict(kwargs)
        meta = dict(options.get("meta", {}))
        for attrs, trigger in (context_fields_trigger(context_fields), hashed_columns_trigger(cls, hashed)):
            if attrs:
                options["attrs"] = {**attrs, **options.get("attrs", {})}
            if trigger:
                meta["triggers"] = [*meta.get("triggers", []), trigger]
        options["append_only"] = _append_only(append_only)
        if options["append_only"]:
            # pghistory's append_only refuses updates and deletes; a TRUNCATE would still empty the table at once.
            meta["triggers"] = [*meta.get("triggers", []), ProtectTruncate(name=APPEND_ONLY_TRIGGERS[1])]
        else:
            options["attrs"] = {**options.get("attrs", {}), EDITABLE_HISTORY: append_only}
        if meta:
            options["meta"] = meta
        tracked = pghistory.track(*trackers, **options)(cls)
        for event_model in tracked.pgh_event_models.values():
            mark_generated(event_model, "event")
        return tracked

    return track_model_history


def track_events(*, trackers=None, condition=None, context_fields=(), append_only=None, **kwargs):
    """
    `track_history()` with isik's own defaults: an event on every insert, update and delete, the event
    table named after its model's (`<table>_event`), and the `(pgh_obj, -pgh_id)` stream index
    (`object_stream_index()`). `context_fields`, `append_only` and `hashed` are `track_history()`'s.

    - `trackers` - the events to record, in place of insert/update/delete: pghistory's own trackers,
      with conditions of their own (`UpdateEvent(condition=pghistory.AnyChange("name"))`).
    - `condition` - the condition of the default update event alone, keeping the other two. Not with
      `trackers`, which carry their own.
    """
    if trackers is not None and condition is not None:
        raise TypeError(
            _("track_events takes trackers= or condition=, not both - a tracker carries its own condition.")
        )
    if trackers is None:
        update = UpdateEvent() if condition is None else UpdateEvent(condition=condition)
        trackers = [InsertEvent(), update, DeleteEvent()]

    def track_model_history(cls):
        options = dict(kwargs)
        # The event table follows the name its table was given - pghistory's own is the model's name, the
        # app label repeated, and stays put when the table it records is renamed.
        meta = {"db_table": f"{cls._meta.db_table}_event", **options.get("meta", {})}
        # obj_field=None is an event table with no pgh_obj, so no stream to index.
        if options.get("obj_field", _NOT_GIVEN) is not None:
            meta["indexes"] = [*meta.get("indexes", []), object_stream_index(meta["db_table"])]
        options["meta"] = meta
        return track_history(*trackers, context_fields=context_fields, append_only=append_only, **options)(cls)

    return track_model_history


def history_swapped_with(tracked, setting):
    """
    Keys `tracked`'s history to the model the swappable `setting` names - as a key to a swappable model is written -
    where its history is swapped out with it. pghistory keys an event model to the very class it tracks, which a
    project swapping that class out can't relate to its setting: its migrations would want the key changed, for a
    table it never creates.
    """
    event = tracked.pgh_event_model
    if event._meta.swapped:
        key = event._meta.get_field("pgh_obj")

        def key_to(event, swapped_in):
            key.remote_field.model = swapped_in
            key.__dict__.pop("related_model", None)

        lazy_related_operation(key_to, event, getattr(settings, setting))
    return tracked


def event_model_for(model):
    """
    The Event model django-pghistory generated for `model` via `@track_events()`.

        event_model_for(Widget).objects.filter(pgh_obj_id=widget.pk)

    Raises ImproperlyConfigured if `model` isn't tracked, or is tracked under more than one Event
    model (`pghistory.track()` applied more than once with different labels).
    """
    if "pgh_event_model" not in dir(model):
        raise ImproperlyConfigured(_("%(model)s has no @track_events() history to serve.") % {"model": model.__name__})
    try:
        return model.pgh_event_model
    except ValueError as e:
        raise ImproperlyConfigured(str(e)) from e


def history_middleware_installed():
    """
    True if `pghistory.middleware.HistoryMiddleware` (or a subclass) is in `settings.MIDDLEWARE` -
    that's what stamps `user`/`url` into pghistory's context, so tracked events carry an actor.
    """
    for path in settings.MIDDLEWARE:
        try:
            middleware_cls = import_string(path)
        except ImportError:
            continue
        if isinstance(middleware_cls, type) and issubclass(middleware_cls, HistoryMiddleware):
            return True
    return False


def open_history_context():
    """
    A copy of the pghistory context `HistoryContextMiddleware` opened for the request being served,
    or `None` outside one - what a Celery task dispatched from here needs to know who asked for it.

    Read when called, not when the request started: pghistory adds to an open context as the request
    goes on (DRF authenticating `request.user`, a view calling `pghistory.context(key=...)`), and
    this sees all of it.
    """
    metadata = _open_history_context.get()
    return None if metadata is None else dict(metadata)


def _has_stream_index(event_model):
    wanted = (["pgh_obj", "-pgh_id"], ["pgh_obj_id", "-pgh_id"])
    return any(list(index.fields) in wanted for index in event_model._meta.indexes)


def history_index_problems(app_configs):
    """
    Each event model in `app_configs` with an object stream (`pgh_obj`) but no `(pgh_obj, -pgh_id)`
    index, one sentence each - without it a page of one object's history costs the square of its
    length, see `object_stream_index()`. `track_events()` adds it; an event model `pghistory.track()`
    made directly needs it in its `meta`. The system check `isik.E008` reports them.
    """
    from pghistory.models import Event

    problems = []
    for config in app_configs:
        for model in config.get_models():
            if not issubclass(model, Event) or model._meta.proxy:
                continue
            if "pgh_obj" in {field.name for field in model._meta.fields} and not _has_stream_index(model):
                problems.append(
                    _(
                        "%(model)s has no (pgh_obj, -pgh_id) index - a page of one object's history costs the "
                        "square of its length. Track it with track_events(), or add object_stream_index(<its table>) "
                        "to its meta's indexes."
                    )
                    % {"model": model._meta.label}
                )
    return problems
