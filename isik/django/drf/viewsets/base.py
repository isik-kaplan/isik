from rest_framework.viewsets import GenericViewSet, ModelViewSet

from isik.common.utils.required_attributes import REQUIRED, RequiredAttributesMixin
from isik.django.apps.idempotency.drf import IdempotencyMixin
from isik.django.drf.viewsets.action_serializer_class import ActionSerializerClassMixin
from isik.django.drf.viewsets.filterset import FilterSetMixin
from isik.django.drf.viewsets.guarded_fields import GuardedFieldsMixin
from isik.django.drf.viewsets.missing_permissions import MissingPermissionsMixin
from isik.django.drf.viewsets.ordering import DeclaredOrderingMixin, ReverseOrderingMixin
from isik.django.drf.viewsets.preconditions import PreconditionMixin
from isik.django.drf.viewsets.protected_destroy import ProtectedDestroyMixin
from isik.django.drf.viewsets.registry import ViewSetRegistryMixin
from isik.django.drf.viewsets.request_policies import RequestPoliciesMixin


class BaseViewSet(
    RequestPoliciesMixin, ActionSerializerClassMixin, GuardedFieldsMixin, MissingPermissionsMixin, GenericViewSet
):
    """
    Everything isik adds to a viewset that isn't about a model - for a viewset over something that
    isn't one of your models (a third-party library's tokens, a computed resource), which should
    still be held to the same request-level rules: RequestPoliciesMixin (`request_policies`, run on
    every request), ActionSerializerClassMixin (`serializer_class_action_map`), GuardedFieldsMixin
    (`guarding(..., fields=[...])` permissions, on every write path), MissingPermissionsMixin (a refusal's
    `missing` permissions, where the project shows them).

    No routes of its own, as `GenericViewSet` has none - declare actions, or add DRF's mixins.
    """


class BaseModelViewSet(
    RequiredAttributesMixin,
    IdempotencyMixin,
    PreconditionMixin,
    ViewSetRegistryMixin,
    ProtectedDestroyMixin,
    ReverseOrderingMixin,
    DeclaredOrderingMixin,
    FilterSetMixin,
    BaseViewSet,
    ModelViewSet,
):
    """
    `BaseViewSet` plus everything that is about a model - see each mixin's own docstring for what it
    adds: IdempotencyMixin (an `Idempotency-Key` on every write - POST, PUT, PATCH, DELETE),
    PreconditionMixin (`ETag` / `If-Match` on every write to one object), RequiredAttributesMixin
    (`model`/`endpoint`/`serializer_class` must be set explicitly, fails fast at class-definition
    time otherwise), ViewSetRegistryMixin (model -> viewset lookup),
    ProtectedDestroyMixin (a clean 400 instead of a 500 on ProtectedError), ReverseOrderingMixin
    (`-field` ordering for free), DeclaredOrderingMixin (`?ordering=` values that map to a real field
    or expression other than their own name, via `declared_ordering`), FilterSetMixin
    (`filterset_class` built from `filterset_fields`/`declared_filters`).

    `model` is the source of truth for the queryset - not `serializer_class.Meta.model` - so it
    has to be set even though the serializer already implies it, matching the "required
    explicit" choice made for `endpoint` too. `model`/`endpoint`/`serializer_class` buy the model
    surface and nothing else: a request-level rule belongs in `BaseViewSet`'s `request_policies`.

    The two write guards need the request in a transaction (`ATOMIC_REQUESTS`), an idempotency claims
    app installed (`isik.django.apps.idempotency.by_reference` or `.with_body`), and an authenticated
    caller for a write. A view opts out of one with `idempotent_methods = ()` or
    `precondition_methods = ()`, or exempts single actions with `idempotency_exempt_actions` /
    `precondition_exempt_actions` - which the coverage checks list with their reasons, where an opted-out
    view is listed as uncovered.

    Pick and compose the individual mixins directly instead, if a project doesn't want all of this.
    """

    required_attributes = ["model", "endpoint", "serializer_class"]
    model = REQUIRED
    endpoint = REQUIRED
    serializer_class = REQUIRED

    def get_queryset(self):
        return self.model.objects.all()
