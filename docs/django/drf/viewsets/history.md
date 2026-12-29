# history

`HistoryMixin` adds two endpoints to a `BaseModelViewSet` for a model tracked with
[`@track_events()`](../../apps/common/db/history.md), both paginated (via the viewset's own
`pagination_class`), newest first, using an auto-built serializer over the model's history (see
[`generic_history_serializer()`](../serializers/history.md)). No other configuration required -
everything is resolved from `self.model` and the viewset's own serializer.

**The history shows what the resource shows.** It follows the serializer `retrieve` uses
(`serializer_class_action_map["retrieve"]`, else `serializer_class`): each of its fields that
renders one tracked column appears under the same name, rendered the same way, and nothing else
does. A column that serializer leaves out stays out of the history, and an update that changed only
such columns isn't listed at all - so a field nobody thought about is hidden, never served.

```python
class WidgetViewSet(HistoryMixin, BaseModelViewSet):
    model = Widget
    endpoint = "widgets"
    serializer_class = WidgetSerializer

router.register(WidgetViewSet.endpoint, WidgetViewSet, basename="widget")
```

- `GET /widgets/3/history/` - one object's history, governed by the viewset's own permissions
  same as any other detail action (`history()` calls `self.get_object()` first, so
  `get_queryset()`/permission filtering applies before any events are returned).
- `GET /widgets/history/` - history across every instance of the model, restricted to
  superusers for now (`IsSuperUser`) - override `history_list_permission_classes` to change that.

```
GET /widgets/3/history/?action=update&created_after=2026-08-01T00:00:00Z
GET /widgets/history/?object_id=3&action=update

[
  {"event_id": 12, "event_created_at": "2026-08-09T10:00:00Z", "action": "update",
   "changes": {"count": [0, 5]}, "id": "...", "name": "New name", "count": 5}
]
```

- Filtering is built in on `action` (insert/update/delete), `created_after`/`created_before`
  (`pgh_created_at` range), `object_id` (which instance - redundant but harmless on the
  per-object endpoint, the main point of it on the cross-object one), and `actor` (pghistory's
  context user). `actor_id`'s *value* is annotated from `pgh_context` JSON unless the model was
  tracked with an `actor` [`ContextField`](../../apps/common/db/history.md#real-indexed-columns-from-context---contextfield),
  in which case that real column is used instead and the annotation is skipped - and the `actor`
  *filter* follows the same precedent: it filters on that real column via `context_field_filter()`
  when an `actor` `ContextField` exists (no `HistoryMiddleware` needed - a `ContextField` is
  stamped by `pghistory.context()` directly), else on `pgh_context` JSON via `context_filter()` if
  `HistoryMiddleware` (or a subclass) is installed, else it's omitted entirely. A value that fails
  a filter's own validation (e.g. `?created_after=not-a-date`) raises a 400 naming it rather than
  silently filtering on whatever else was valid. The `actor` filter is typed after what it compares:
  over an `actor` `ContextField`, after the column itself (a key to a UUID pk takes a UUID); over the
  JSON, after the user model's pk (a number for an integer pk, a UUID - compared as the text pghistory
  stores - otherwise). `context_field_filter()` is typed after its column the same way;
  `context_filter()` defaults to an integer-typed filter. Either takes `filter_cls` to pick another.
- `extra_history_filters` is your own extension point, merged on top of the built-ins - a matching
  key overrides one, a new key just adds one. `context_filter(key)` builds a filter over a key in
  pghistory's context JSON, without needing to know the `pgh_context__<key>` field-name
  convention; `context_field_filter(event_model, name)` does the same for a `ContextField`'s own
  real column instead (needs `event_model_for(cls.model)` - pghistory's aggregate `Events` model
  has no way to reference a single tracked model's real column directly, not even via
  `pghistory.ProxyField`, so this resolves matching rows against the concrete event model first):

  ```python
  class OrgWidgetViewSet(HistoryMixin, BaseModelViewSet):
      ...
      extra_history_filters = {"org_id": context_filter("org_id")}
      # Or, if "org_id" is a ContextField on Widget's event model:
      # extra_history_filters = {"org_id": context_field_filter(event_model_for(Widget), "org_id")}
  ```

- Override `default_history_filters()` instead to replace the built-in set entirely -
  `extra_history_filters` still layers on top of whatever that returns.
- `history_shows_change_of = ["password"]` lists hidden fields whose changes should still be
  listed, as `"changes": {"password": [None, None]}` - the history says the password changed at
  14:02, never either hash. A name that isn't tracked, or that the serializer already shows, raises
  `ImproperlyConfigured`.
- `updated_at` doesn't list an update on its own: `BaseModel`'s trigger bumps it on every save, so
  otherwise a sign-in's `last_login` write, or a `save()` that changed nothing, would be listed. Any
  `auto_now` field is treated the same. They're still shown, and in `changes` beside a real change.
  `history_ignores_change_of = ["revision"]` adds fields of your own - see
  [`ignores_change_of=`](../serializers/history.md#changes-that-dont-count---ignores_change_of).
- Override the `history_source_serializer()` classmethod when the history should follow another
  serializer than the one `retrieve` uses.
- A serializer that drops fields per request (in `__init__`, from its context) isn't followed: the
  history shows the fields the class declares.
- `history_component_prefix = "Staff"` goes in front of the generated serializer's name, and so of
  its schema component (`StaffWidgetHistory` rather than `WidgetHistory`). A second `HistoryMixin`
  viewset over the same model needs one. Without it, the two components collide and the schema keeps
  only one of their shapes. The default, `""`, leaves the names as they were.
- `scope_history(self, events)` narrows the events both endpoints return, per request. Who may
  reach an object is still the viewset's own business (`get_queryset()`, permissions); this is for
  rules about the events themselves. Every history query passes through it, including one from an
  overridden `get_history_queryset()`/`get_all_history_queryset()`, and the query filters apply on
  top of it:

  ```python
  def scope_history(self, events):
      if self.request.user.is_staff:
          return events
      # only what happened while the caller owned it - a snapshot is the row after the change,
      # so the event that hands an object over belongs to its new owner; a snapshot holds a UUID as
      # its text
      return events.filter(pgh_data__owner_id=str(self.request.user.pk))
      # or only what the caller did (needs HistoryMiddleware):
      # return events.filter(pgh_context__user=str(self.request.user.pk))
  ```

- `history_list_scoped_to_queryset = True` restricts `GET <endpoint>/history/` to events for
  objects `self.get_queryset()` would return, instead of every instance of the model regardless of
  scope (the default, unaffected unless you opt in). Turn it on when a viewset's `get_queryset()`
  is itself the security boundary (e.g. scoped to the caller's own organization) rather than
  `history_list_permission_classes` alone - without it, the cross-object endpoint answers for
  objects the per-object one would 404 on.
- `history_filterset_class`/`history_serializer_class` are `classproperty`s cached on the class
  (same pattern as `FilterSetMixin.filterset_class`), not rebuilt on every request. Override the
  `history_serializer_cache_key()` classmethod when the history differs by something the class alone
  doesn't say - a schema per surface, a language - and each key gets its own serializer.
  `forget_history_classes(*view_classes)` - every `HistoryMixin` view when none are named - makes them
  build both again when next read. Call it before each test, so each test runs what it builds (an
  override of `default_history_filters()`) itself rather than the first test of the process for all:

  ```python
  @pytest.fixture(autouse=True)
  def fresh_history_classes():
      forget_history_classes()
  ```
- `history_serializer_bases = (ActorLabelSerializer,)` mixes serializer classes of your own into the
  one built - fields every row shows that isik doesn't, read from `context["history_page"]`:

  ```python
  class ActorLabelSerializer(serializers.Serializer):
      actor_label = serializers.SerializerMethodField()

      def get_actor_label(self, event) -> str | None:
          return self.context["history_page"]["actors"].get(event.actor_id)


  class WidgetViewSet(HistoryMixin, BaseModelViewSet):
      history_serializer_bases = (ActorLabelSerializer,)

      def history_page_context(self, rows):
          actors = ...  # one lookup for the page's actors
          return {**super().history_page_context(rows), "actors": actors}
  ```

  The class keeps the built one's name, so its schema component does too, and is cached with it
  under `history_serializer_cache_key()`. Over several streams, a field it adds stays as it declares
  it - only the owner's own fields are null on another stream's row.
- `history_page_context(rows)` is what a page's rows need resolved once rather than once each,
  handed to the serializer as `context["history_page"]` (`rows` is the page, read into a list).
  Override it with `super()` to add your own - the actors' names, say. Over one stream it's `{}`;
  over several, see below.
- Wired through `get_serializer_class()` (the hook drf-spectacular's `AutoSchema` already reads),
  so schema generation picks up both actions' real field types with no extra `@extend_schema`
  needed - the remaining gaps (list-vs-single response typing, a unique operation id per action,
  the built-in filters showing up as query parameters) are fixed by
  [`isik.django.drf.spectacular.AutoSchema`](../spectacular.md), opt-in via `DEFAULT_SCHEMA_CLASS`.
- Once an object is deleted, `GET <endpoint>/{pk}/history/` 404s permanently (`get_object()` can
  no longer find the row) even though the delete event itself is recorded - `GET
  <endpoint>/history/?object_id=<pk>` still reaches it, since that endpoint doesn't require the
  object to still exist.
- `history()`'s own lookup works with a custom `lookup_field`/`lookup_url_kwarg` - it reads the
  object through `self.get_object()`, not a hardcoded `pk`.
- `history_list_permission_classes` is enforced from `check_permissions()`, not `get_permissions()`
  - deliberately, so a subclass overriding `get_permissions()` wholesale for unrelated reasons
  (a far more commonly overridden hook) can't silently drop this enforcement the way it would if
  it lived there.

## A history built from several streams - `history_also`

An object's history can take in other models' events, declared as parts of it - a site's
domains, a shelf's items. Each part is a tracked model and the field pointing at the owner:

```python
class ShelfViewSet(HistoryMixin, BaseModelViewSet):
    model = Shelf
    endpoint = "shelves"
    serializer_class = ShelfSerializer
    history_also = {
        "items": HistoryStream(ShelfItem, path="shelf", serializer=ShelfItemSerializer),
        "labels": HistoryStream(ShelfLabel, path="shelf"),
    }
    history_detail = {"labels": ("tag", "label")}
```

```
GET /shelves/3/history/

[
  {"event_id": 41, "action": "insert", "part": "labels", "subject_id": "3", "subject_label": "shelf kitchen",
   "detail": "fragile", "changes": null, "id": null, "name": null, ...},
  {"event_id": 40, "action": "update", "part": "items", "subject_id": "3", "subject_label": "shelf kitchen",
   "detail": null, "changes": {"title": ["Cup", "Mug"]}, "id": null, "name": null, ...},
  {"event_id": 39, "action": "update", "part": "shelf", ..., "changes": {"name": ["pantry", "kitchen"]}, ...}
]
```

- **Declared, never derived.** A model's history is its own stream (under its model name) plus
  exactly what `history_also` names - `history_parts()` returns them all.
- **Each row is shown through its own stream's serializer.** `HistoryStream(serializer=...)` is
  what of a part's columns its rows show, in `changes`, under that serializer's names; a part
  without one shows none of them, and an update changing only what it hides isn't listed. The
  owner's own fields are null on a part's row - never a part's column passed off as the owner's.
- **Every row says what it's about:** `part` (the stream's key), `subject_id` (the owner's id)
  and `subject_label` (its `str()`, read through `get_queryset()`, so a subject the caller can't see
  - or one that's gone - stays unnamed), and `detail`: for a part `history_detail` names, the
  attribute of the row its foreign key points at (`("tag", "label")` - the label's tag's `label`).
- **Scoped to the declared paths.** pghistory's `references()` matches every column pointing at the
  owner's model; when a stream has more than one (a self foreign key on the owner, a part pointing
  at it twice), each row is also narrowed to its declared path, so a child shelf's events aren't its
  parent's.
- **Ordered by time** across streams (`-pgh_created_at`, then `-pgh_id`); one stream keeps `-pgh_id`.
- **Filters:** `part` narrows to the streams it names, one or several (`?part=items&part=labels`, an
  array in the schema); `object_id` is the object a row is about - on the
  cross-object endpoint, every stream's rows for that owner. A value that isn't a key is a 400.
- **Refused when the view is first routed** (`ImproperlyConfigured`, naming each problem): a stream
  that isn't a `HistoryStream`, a model that isn't tracked, a `path` that isn't a foreign key or
  one-to-one to the view's model, one its history doesn't record, a key taking the owner's own
  stream's name; a `history_detail` naming no stream, not a `(foreign key, attribute)` pair, or an
  attribute the pointed-at model doesn't have. `history_part_problems(view)` lists them.
- The schema documents `part`, `subject_id`, `subject_label` and `detail` as strings, `changes` as
  an object, and the owner's fields as nullable - without a drf-spectacular warning.
