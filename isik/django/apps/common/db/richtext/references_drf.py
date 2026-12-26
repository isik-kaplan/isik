"""
`ReferenceViewSet` - what a writer may name in a rich text field, for its editor's picker. A project routes it:

    router.register("references", ReferenceViewSet, basename="reference")

    GET references/?field=app_label.Model.field
        [{"kind", "label", "mentions": [{"opens", "closes"}], "typed": [{"pattern"}], "shows": [{"key", "label"}],
          "filters": [{"name", "label", "type", "multiple", "choices": [{"value", "label"}] | null}]}]
    GET references/search/?field=&q=&kind=&kind=&cursor=&<kind>.<filter>=
        {"groups": [{"kind", "label", "shows": [...], "results": [{"id", "text", "hint"?}], "next"}]}
    GET references/<kind>/<id>/?field=
        {"shows": [{"key", "label", "text", "href"}]}
    POST references/typed/?field=  {"texts": [...]}
        {"matches": [{"text", "kind", "id", "show", "shown": {"text", "href"}}]}

Each answer holds only what the asking user may find - a kind whose viewset refuses them is left out of the kinds,
and searched by hand gives an empty group. Search pages are `page_size` long - unset, DRF's `PAGE_SIZE`. Who may
ask is `permission_classes`, a signed-in user unless the project sets its own.

A kind's `typed` patterns are for `new RegExp(pattern, "u")`, each matched against a whole text the writer typed.
`typed/` answers each of its `texts` - at most `typed_limit`, which a project sets to post it - that names exactly one
row the user may find, by a pattern matching it whole; a text naming none, several, or rows of two kinds is left out,
`show` the kind's first and `shown` that show's text and address.
"""

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.settings import api_settings

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.common.utils.exemptions import makes_own_exemptions
from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.idempotency.drf import IdempotencyMixin, NoIdempotencyKey
from isik.django.drf.viewsets.base import BaseViewSet


FIELD = OpenApiParameter(
    "field", OpenApiTypes.STR, required=True, description="The rich text field, app_label.Model.field."
)


class ReferenceMentionSerializer(serializers.Serializer):
    opens = serializers.CharField(help_text=gettext_lazy("What opens the picker."))
    closes = serializers.CharField(allow_null=True, help_text=gettext_lazy("What closes it - null for nothing."))


class ReferenceShowSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()


class ReferenceTypedSerializer(serializers.Serializer):
    pattern = serializers.CharField(
        help_text=gettext_lazy('For new RegExp(pattern, "u"), matched against a whole text.')
    )


class ReferenceChoiceSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class ReferenceFilterSerializer(serializers.Serializer):
    name = serializers.CharField(help_text=gettext_lazy("Passed to a search as <kind>.<name>."))
    label = serializers.CharField()
    type = serializers.ChoiceField(referencing.ReferenceFilterType.choices)
    multiple = serializers.BooleanField(help_text=gettext_lazy("Whether it takes several values."))
    choices = ReferenceChoiceSerializer(
        many=True, allow_null=True, help_text=gettext_lazy("A choice's values - null where it isn't one, or its rows'.")
    )


class ReferenceKindSerializer(serializers.Serializer):
    kind = serializers.CharField()
    label = serializers.CharField()
    mentions = ReferenceMentionSerializer(many=True)
    typed = ReferenceTypedSerializer(many=True)
    shows = ReferenceShowSerializer(many=True, help_text=gettext_lazy("The first is the default."))
    filters = ReferenceFilterSerializer(many=True)


class ReferenceOptionSerializer(serializers.Serializer):
    id = serializers.CharField()
    text = serializers.CharField()
    hint = serializers.CharField(
        required=False, help_text=gettext_lazy("Telling it apart from another of the same text.")
    )


class ReferenceGroupSerializer(serializers.Serializer):
    kind = serializers.CharField()
    label = serializers.CharField()
    shows = ReferenceShowSerializer(many=True)
    results = ReferenceOptionSerializer(many=True)
    next = serializers.CharField(
        allow_null=True, help_text=gettext_lazy("The cursor of the next page - null for none.")
    )


class ReferenceSearchSerializer(serializers.Serializer):
    groups = ReferenceGroupSerializer(many=True)


class ReferenceShownSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    text = serializers.CharField(allow_null=True, help_text=gettext_lazy("Null where it has nothing to show yet."))
    href = serializers.CharField(allow_null=True, help_text=gettext_lazy("Where it links - null for no link."))


class ReferenceTargetSerializer(serializers.Serializer):
    shows = ReferenceShownSerializer(many=True)


class ReferenceTextsSerializer(serializers.Serializer):
    texts = serializers.ListField(child=serializers.CharField(trim_whitespace=False, allow_blank=True))


class ReferenceSeenSerializer(serializers.Serializer):
    text = serializers.CharField(allow_null=True)
    href = serializers.CharField(allow_null=True)


class ReferenceMatchSerializer(serializers.Serializer):
    text = serializers.CharField(help_text=gettext_lazy("The text as it was sent."))
    kind = serializers.CharField()
    id = serializers.CharField()
    show = serializers.CharField()
    shown = ReferenceSeenSerializer()


class ReferenceMatchesSerializer(serializers.Serializer):
    matches = ReferenceMatchSerializer(many=True)


@makes_own_exemptions
def _own_exemptions():
    # isik's own, recorded at this line and left out of a project's listing and budgets.
    return {"typed": NoIdempotencyKey(reason="reads which rows its texts name and writes nothing")}


class ReferenceViewSet(IdempotencyMixin, BaseViewSet):
    """See the module."""

    permission_classes = [IsAuthenticated]
    idempotency_exempt_actions = _own_exemptions()
    page_size = None
    typed_limit = None
    # It pages and searches each kind itself, by its own rules.
    filter_backends = []
    pagination_class = None

    def _field(self):
        from isik.django.apps.common.db.richtext.fields import RichTextField

        given = self.request.query_params.get("field") or ""
        try:
            label, name = given.rsplit(".", 1)
            field = apps.get_model(label)._meta.get_field(name)
            if isinstance(field, RichTextField) and field.takes_references:
                return field
        except (ValueError, LookupError, FieldDoesNotExist):
            pass
        raise ValidationError({"field": [_("%(field)r is no rich text field taking references.") % {"field": given}]})

    def _asking(self):
        return {"auth": self.request.auth, "base": self.request._request}

    def _shows(self, reference):
        return [{"key": key, "label": str(show.label)} for key, show in reference.declared_shows().items()]

    @extend_schema(
        parameters=[FIELD],
        responses=ReferenceKindSerializer(many=True),
    )
    def list(self, request):
        field = self._field()
        kinds = []
        for kind, terms in referencing.taken(field).items():
            reference = referencing.references[kind]
            filters = referencing.writer_filters(reference, request.user, terms, **self._asking())
            if filters is None:
                continue
            kinds.append(
                {
                    "kind": kind,
                    "label": str(reference.label),
                    "mentions": [
                        {"opens": mention.opens, "closes": mention.closes}
                        for mention in referencing.field_mentions(reference, terms)
                    ],
                    "typed": [{"pattern": each.javascript} for each in referencing.field_typed(reference, terms)],
                    "shows": self._shows(reference),
                    "filters": [{"name": name, **terms} for name, terms in filters.items()],
                }
            )
        return Response(kinds)

    @extend_schema(
        parameters=[
            FIELD,
            OpenApiParameter("q", OpenApiTypes.STR, description="What to search for."),
            OpenApiParameter(
                "kind", OpenApiTypes.STR, many=True, description="The kinds to search - unset, every one."
            ),
            OpenApiParameter("cursor", OpenApiTypes.STR, description="The page after - with exactly one kind."),
        ],
        responses=ReferenceSearchSerializer,
    )
    @action(detail=False, methods=["get"])
    def search(self, request):
        field = self._field()
        taken = referencing.taken(field)
        params = request.query_params
        kinds = params.getlist("kind") or list(taken)
        unknown = [kind for kind in kinds if kind not in taken]
        if unknown:
            raise ValidationError(
                {
                    "kind": [
                        _("%(field)s takes no reference of %(kinds)s.")
                        % {"field": field.name, "kinds": ", ".join(unknown)}
                    ]
                }
            )
        cursor = params.get("cursor")
        if cursor is not None and len(kinds) != 1:
            raise ValidationError({"cursor": [_("A cursor pages one kind - name exactly one.")]})
        size = self.page_size or api_settings.PAGE_SIZE
        if not size:
            raise ImproperlyConfigured(
                _("ReferenceViewSet pages its search by page_size, else DRF's PAGE_SIZE - set one.")
            )
        given = {}
        for name in params:
            if "." in name:
                kind, filter = name.split(".", 1)
                given.setdefault(kind, {})[filter] = params.getlist(name)
        groups = []
        for kind in kinds:
            reference, terms = referencing.references[kind], taken[kind]
            group = {
                "kind": kind,
                "label": str(reference.label),
                "shows": self._shows(reference),
                "results": [],
                "next": None,
            }
            groups.append(group)
            allowed = referencing.writer_filters(reference, request.user, terms, **self._asking())
            if allowed is None:
                continue
            filters = given.get(kind, {})
            for name in filters:
                if name not in allowed:
                    raise ValidationError(
                        {f"{kind}.{name}": [_("%(kind)s has no filter %(name)s.") % {"kind": kind, "name": name}]}
                    )
            rows = referencing.findable(
                reference, request.user, terms=terms, q=params.get("q") or None, filters=filters, **self._asking()
            ).order_by("pk")
            if cursor is not None:
                try:
                    after = reference.target_model._meta.pk.to_python(referencing.after_cursor(cursor))
                except Exception as error:
                    raise ValidationError({"cursor": [_("That's no cursor.")]}) from error
                rows = rows.filter(pk__gt=after)
            # One row past the page where there's more.
            page = list(rows[: size + 1])
            for row in page[:size]:
                result = {"id": str(row.pk), "text": reference.text(row)}
                hint = reference.hint(row)
                if hint is not None:
                    result["hint"] = str(hint)
                group["results"].append(result)
            if len(page) == size + 1:
                group["next"] = referencing.cursor_of(page[size - 1].pk)
        return Response({"groups": groups})

    @extend_schema(
        parameters=[
            FIELD,
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH, description="The reference's kind."),
            OpenApiParameter("target", OpenApiTypes.STR, OpenApiParameter.PATH, description="The row's id."),
        ],
        responses=ReferenceTargetSerializer,
    )
    @action(detail=False, methods=["get"], url_path=r"(?P<kind>[a-z][a-z0-9_]*)/(?P<target>[^/.]+)")
    def target(self, request, kind, target):
        field = self._field()
        taken = referencing.taken(field)
        if kind not in taken:
            raise NotFound()
        reference = referencing.references[kind]
        row = referencing.findable(reference, request.user, terms=taken[kind], ids=[target], **self._asking()).first()
        if row is None:
            raise NotFound()
        shows = []
        for key, show in reference.declared_shows().items():
            seen = referencing.shown(reference, key, row) or {"text": None, "href": None}
            shows.append({"key": key, "label": str(show.label), **seen})
        return Response({"shows": shows})

    @extend_schema(parameters=[FIELD], request=ReferenceTextsSerializer, responses=ReferenceMatchesSerializer)
    @action(detail=False, methods=["post"])
    def typed(self, request):
        field = self._field()
        if not self.typed_limit:
            raise ImproperlyConfigured(_("ReferenceViewSet answers at most typed_limit texts at once - set it."))
        given = ReferenceTextsSerializer(data=request.data)
        given.is_valid(raise_exception=True)
        texts = given.validated_data["texts"]
        if len(texts) > self.typed_limit:
            raise ValidationError({"texts": [_("At most %(limit)d texts at once.") % {"limit": self.typed_limit}]})
        matches = []
        for text, (kind, row) in referencing.typed_matches(
            field, dict.fromkeys(texts), request.user, **self._asking()
        ).items():
            reference = referencing.references[kind]
            show = next(iter(reference.declared_shows()))
            seen = referencing.shown(reference, show, row) or {"text": None, "href": None}
            matches.append({"text": text, "kind": kind, "id": str(row.pk), "show": show, "shown": seen})
        return Response({"matches": matches})
