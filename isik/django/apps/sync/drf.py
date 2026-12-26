"""
The sync endpoints - `SyncViewSet`, which a project routes - and what a synced model's own REST API needs:
`ClientPrimaryKeyMixin`, creating a row under the id its client made, and `PerEntryThrottle`, marking a throttle
push runs for every entry.

    router = SimpleRouter(trailing_slash=False)
    router.register("sync", SyncViewSet, basename="sync")   # /sync/capabilities, /sync/changes, /sync/push
"""

import hashlib

from django.db import IntegrityError, transaction
from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.common.utils.exemptions import makes_own_exemptions
from isik.django.apps.common.atomic import not_atomic
from isik.django.apps.idempotency.drf import IdempotencyMixin, NoIdempotencyKey
from isik.django.apps.sync import conf
from isik.django.apps.sync.choices import PushMethod
from isik.django.apps.sync.feed import CursorExpired, Feed
from isik.django.apps.sync.push import ETAG
from isik.django.drf.viewsets.base import BaseViewSet
from isik.django.drf.viewsets.preconditions import matches
from isik.django.public_names import SYNC_PROTOCOL_HEADER


IF_NONE_MATCH = "If-None-Match"
# The protocol versions this server speaks.
PROTOCOLS = (1,)


class ProtocolUnsupported(Exception):
    """A request naming no protocol version this server speaks - answered 400, naming those it does."""


class PrimaryKeyTaken(APIException):
    """A create naming an id a row has already - 409."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = gettext_lazy("A row with this id exists already.")
    default_code = "primary_key_taken"


class ClientPrimaryKeyMixin:
    """
    A model serializer creating its row under the id the client sends - so a client offline makes the row's id
    itself, and refers to the row by it in the writes it queues after. The id is optional on a create: one not sent
    is made as ever. An id a row has already is refused with 409, `primary_key_taken`. After the create, the id
    is read-only, as before.
    """

    # What the id's field keeps of the model field's own - and nothing that makes it read-only, nor the unique
    # validator: an id taken is a 409 the create answers, not a 400.
    client_primary_key_kwargs = ("label", "help_text")

    def get_fields(self):
        fields = super().get_fields()
        pk = self.Meta.model._meta.pk
        if self.instance is None and pk.name in fields:
            fields[pk.name] = self.build_client_primary_key(pk)
        return fields

    def build_client_primary_key(self, pk):
        """The field taking the id on a create - the model field's own, writable and optional."""
        field_class, kwargs = self.build_standard_field(pk.name, pk)
        kept = {name: value for name, value in kwargs.items() if name in self.client_primary_key_kwargs}
        return field_class(required=False, **kept)

    def create(self, validated_data):
        model = self.Meta.model
        pk = validated_data.get(model._meta.pk.name)
        try:
            # A savepoint of its own: an id taken fails the insert, not the request.
            with transaction.atomic():
                return super().create(validated_data)
        except IntegrityError:
            if pk is not None and model._default_manager.filter(pk=pk).exists():
                raise PrimaryKeyTaken() from None
            raise


class ClientPrimaryKeySchema(OpenApiSerializerExtension):
    """
    A `ClientPrimaryKeyMixin` serializer's schema: its id required in a response - every row read back has one -
    and optional in a request, a create's to send or leave out. With `COMPONENT_SPLIT_REQUEST` off one component
    describes both, and the id in it is optional, as a request takes it.
    """

    target_class = ClientPrimaryKeyMixin
    match_subclasses = True

    def map_serializer(self, auto_schema, direction):
        schema = auto_schema._map_serializer(self.target, direction, bypass_extensions=True)
        pk = self.target.Meta.model._meta.pk.name
        if direction == "response" and spectacular_settings.COMPONENT_SPLIT_REQUEST and pk in schema["properties"]:
            schema["required"] = sorted({*schema.get("required", ()), pk})
        return schema


class PerEntryThrottle:
    """
    Marks a throttle that guards a cost each write runs up - a text sent, a paid API called - so push runs it for
    every entry, against the person's real rate: an entry over it is answered 429, and the push goes on. Push runs
    none of a view's other throttles, which would count each entry as a request; its own scope counts entries.

        class TextsThrottle(PerEntryThrottle, UserRateThrottle):
            scope = "texts"
    """


class SyncPushThrottle(SimpleRateThrottle):
    """Push's own throttle: the backend's `THROTTLE_SCOPE`, counting each entry pushed as a request."""

    def __init__(self, scope):
        self.scope = scope
        super().__init__()

    def allow_request(self, request, view):
        self.key = self.cache_format % {"scope": self.scope, "ident": request.user.pk}
        self.history = self.cache.get(self.key, [])
        self.now = self.timer()
        while self.history and self.history[-1] <= self.now - self.duration:
            self.history.pop()
        count = view.entry_count(request)
        if len(self.history) + count > self.num_requests:
            return self.throttle_failure()
        for _entry in range(count):
            self.throttle_success()
        return True


class SyncPushEntrySerializer(serializers.Serializer):
    key = serializers.CharField(help_text=gettext_lazy("The entry's Idempotency-Key."))
    method = serializers.ChoiceField(choices=PushMethod.choices)
    model = serializers.CharField(help_text=gettext_lazy("The synced model's name, as the feed calls it."))
    id = serializers.CharField()
    body = serializers.DictField(required=False)
    if_match = serializers.CharField(required=False, help_text=gettext_lazy("The entry's If-Match."))


class SyncPushSerializer(serializers.Serializer):
    entries = SyncPushEntrySerializer(many=True)


class SyncPushResultSerializer(serializers.Serializer):
    key = serializers.CharField()
    status = serializers.IntegerField(help_text=gettext_lazy("The entry's REST status."))
    etag = serializers.CharField(required=False, help_text=gettext_lazy("The row's version, with a 2xx or a 412."))
    data = serializers.JSONField(required=False, help_text=gettext_lazy("The row, with a 2xx."))
    current = serializers.JSONField(required=False, help_text=gettext_lazy("The row as it is now, with a 412."))
    errors = serializers.JSONField(required=False, help_text=gettext_lazy("The REST error body, with any other."))


class SyncPushResultsSerializer(serializers.Serializer):
    results = SyncPushResultSerializer(many=True, help_text=gettext_lazy("One per entry, in entry order."))


class SyncPushLimitsSerializer(serializers.Serializer):
    backend = serializers.CharField()
    max_entries = serializers.IntegerField(allow_null=True)
    max_bytes = serializers.IntegerField(allow_null=True)


class SyncCapabilitiesSerializer(serializers.Serializer):
    protocol = serializers.IntegerField()
    push = SyncPushLimitsSerializer()


class SyncChangesSerializer(serializers.Serializer):
    changes = serializers.ListField(child=serializers.JSONField())
    cursor = serializers.CharField()
    has_more = serializers.BooleanField()


class SyncRefusalSerializer(serializers.Serializer):
    code = serializers.CharField()


class SyncPushTooLargeSerializer(SyncRefusalSerializer):
    max_entries = serializers.IntegerField(allow_null=True)
    max_bytes = serializers.IntegerField(allow_null=True)


@makes_own_exemptions
def _own_exemptions():
    # isik's own, recorded at this line and left out of a project's listing and budgets.
    return {
        "push": NoIdempotencyKey(
            reason="each entry carries its own Idempotency-Key, which its write honors - a push is no write itself"
        ),
    }


def page_etag(body):
    """The ETag of a page of the feed: its body's digest - a page served again the same is the same."""
    return f'"{hashlib.sha256(JSONRenderer().render(body)).hexdigest()}"'


@not_atomic(
    "push commits each entry in a transaction of its own, so a long push holds no transaction open - which would "
    "hold the feed back for everyone - and the feed reads the log in statements of its own"
)
class SyncViewSet(IdempotencyMixin, BaseViewSet):
    """
    The sync endpoints, isik's sync protocol version 1:

    - `GET capabilities` - `{protocol, push: {backend, max_entries, max_bytes}}`.
    - `GET changes?cursor=&limit=&snapshot=` - a page of the person's changes, `{changes, cursor, has_more}`, with
      an `ETag`: `If-None-Match` naming it answers 304. A cursor past retention is answered 410.
    - `POST push` - `{entries: [...]}`, answered `{results: [...]}` - 413 for one holding more than the backend's
      limits.

    Every request names its protocol version in `ISIK['DJANGO']['SYNC']['PROTOCOL_HEADER']` (`Sync-Protocol`), and
    a missing or unknown one is refused with 400. Every response names it too. A person must be authenticated -
    401 otherwise.
    """

    permission_classes = [IsAuthenticated]
    idempotency_exempt_actions = _own_exemptions()

    def get_authenticate_header(self, request):
        # 401, never 403, for a person not authenticated: the protocol pauses a client on a 401.
        return super().get_authenticate_header(request) or 'Session realm="api"'

    def check_permissions(self, request):
        # After authentication and before throttling, which reads a push's body.
        super().check_permissions(request)
        if request.headers.get(SYNC_PROTOCOL_HEADER.value()) not in [str(protocol) for protocol in PROTOCOLS]:
            raise ProtocolUnsupported()
        if self.action == "push":
            # Read before anything parses it: its size is held to MAX_BYTES.
            self.pushed_bytes = len(request._request.body)

    def handle_exception(self, exc):
        if isinstance(exc, ProtocolUnsupported):
            return Response(
                {"code": "sync_protocol_unsupported", "supported": list(PROTOCOLS)}, status=status.HTTP_400_BAD_REQUEST
            )
        if isinstance(exc, CursorExpired):
            return Response({"code": "sync_cursor_expired"}, status=status.HTTP_410_GONE)
        return super().handle_exception(exc)

    @property
    def default_response_headers(self):
        return {**super().default_response_headers, SYNC_PROTOCOL_HEADER.value(): str(PROTOCOLS[-1])}

    def get_throttles(self):
        if self.action != "push":
            return super().get_throttles()
        scope = conf.push_backend().throttle_scope
        return [] if scope is None else [SyncPushThrottle(scope)]

    def entry_count(self, request):
        """How many entries a push holds, for push's throttle - one for a body that holds none."""
        entries = request.data.get("entries") if isinstance(request.data, dict) else None
        return len(entries) if isinstance(entries, list) and entries else 1

    @extend_schema(responses=SyncCapabilitiesSerializer)
    @action(detail=False, methods=["get"])
    def capabilities(self, request):
        backend = conf.push_backend()
        return Response(
            {
                "protocol": PROTOCOLS[-1],
                "push": {
                    "backend": backend.advertised_name,
                    "max_entries": backend.max_entries,
                    "max_bytes": backend.max_bytes,
                },
            }
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("cursor", OpenApiTypes.STR, description="Where the last page ended - unset, the start."),
            OpenApiParameter("limit", OpenApiTypes.INT, description="The most changes a page holds."),
            OpenApiParameter("snapshot", OpenApiTypes.STR, many=True, description="A model to snapshot again."),
        ],
        responses={
            200: SyncChangesSerializer,
            304: OpenApiResponse(description="The page If-None-Match names, unchanged."),
            410: SyncRefusalSerializer,
        },
    )
    @action(detail=False, methods=["get"])
    def changes(self, request):
        limit = request.query_params.get("limit")
        if limit is not None:
            if not limit.isdigit() or int(limit) < 1:
                raise ValidationError({"limit": [_("A whole number of at least 1.")]})
            limit = int(limit)
        most = conf.setting("PAGE_LIMIT")
        if most is not None:
            limit = most if limit is None else min(limit, most)
        cursor = request.query_params.get("cursor")
        body = Feed(request, cursor, limit, request.query_params.getlist("snapshot")).page()
        etag = page_etag(body)
        header = request.headers.get(IF_NONE_MATCH)
        if header is not None and matches(header, etag):
            return Response(status=status.HTTP_304_NOT_MODIFIED, headers={ETAG: etag})
        return Response(body, headers={ETAG: etag})

    @extend_schema(
        request=SyncPushSerializer, responses={200: SyncPushResultsSerializer, 413: SyncPushTooLargeSerializer}
    )
    @action(detail=False, methods=["post"])
    def push(self, request):
        backend = conf.push_backend()
        pushed = SyncPushSerializer(data=request.data)
        pushed.is_valid(raise_exception=True)
        entries = pushed.validated_data["entries"]
        too_many = backend.max_entries is not None and len(entries) > backend.max_entries
        too_big = backend.max_bytes is not None and self.pushed_bytes > backend.max_bytes
        if too_many or too_big:
            return Response(
                {"code": "sync_push_too_large", "max_entries": backend.max_entries, "max_bytes": backend.max_bytes},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        return Response({"results": backend.run(request, [dict(entry) for entry in entries])})
