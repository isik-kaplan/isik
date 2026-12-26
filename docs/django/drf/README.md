# drf

DRF (Django REST Framework) helpers: error translation, filters, pagination, permissions, ad hoc schema builders, plus serializer/viewset mixin subfolders.

- [coverage.md](coverage.md) - `routed_actions`, `routed_views`, `request_policy_coverage`, `precondition_coverage`: which routed views carry a rule, which are exempt and why, which say nothing
- [error_handling.md](error_handling.md) - `drf_validation_error` and its `django_to_drf_validation_error` decorator, and an `exception_handler` that keeps each error's code and answers a Django `ValidationError` with a 400
- [filters.md](filters.md) - `make_filters`, a lookup-expression dict builder
- [pagination.md](pagination.md) - `PageNumberPagination` with `total_pages`/`page_size`
- [permissions.md](permissions.md) - `ReadOnly`, `is_owner`, `user_property`, `object_property`, `guarding` (field- and action-scoped permissions), `all_of`/`any_of` requirements, a refusal's `missing` permissions, and other permission factories
- [schema.md](schema.md) - `FakeSerializer`/`FakeErrorSerializer` for ad hoc response shapes
- [spectacular.md](spectacular.md) - `AutoSchema` fixing `HistoryMixin`/`ConditionalSerializerMixin`/`PreconditionMixin`/`IdempotencyMixin`'s schema gaps, `enum_name_overrides()`, and `SpectacularAPIView` pinned to one language
- [serializers/](serializers/README.md) - `BaseSerializer`/`BaseModelSerializer`, model↔serializer registry, conditional include/only/exclude, create-only fields, Meta-combining, request context helpers, the concurrency-token field, `ScopedRelatedField` (a `ScopedForeignKey` on the wire)
- [utils/](utils/README.md) - current-user defaults, lazy relation fields, related-count field
- [viewsets/](viewsets/README.md) - `BaseViewSet`/`BaseModelViewSet`, request policies, per-action serializer class, filterset/ordering wiring, protected-destroy handling, model↔viewset registry, ETag / If-Match preconditions
