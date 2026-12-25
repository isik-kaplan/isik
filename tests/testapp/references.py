"""The test project's rich text references - widgets, found by their owner, and people, found by a viewset."""

from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import mixins, serializers
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import GenericViewSet

from isik.django.apps.common.db.richtext.references import Link, Reference, Show, referenceable
from isik.django.apps.common.db.richtext.typed import Typed
from tests.testapp.models import Widget


@referenceable("widget", label=_("Widget"))
class WidgetReference(Reference):
    model = Widget
    search = ["name"]
    typed = Typed(r"W-([0-9]+)", field="count")
    shows = {
        "link": Show(lambda widget: Link(widget.name, f"/widgets/{widget.pk}/"), label=_("Name, linked")),
        "count": Show(lambda widget: str(widget.count) if widget.count else None, label=_("Count")),
        "live": Show(lambda widget: widget.name, label=_("Name"), frozen=False),
    }

    def queryset(self, user):
        return Widget.objects.filter(owner_id=getattr(user, "pk", None))


class PersonSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ["id", "username"]


class PersonViewSet(mixins.ListModelMixin, GenericViewSet):
    queryset = get_user_model().objects.all()
    serializer_class = PersonSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = {"is_active": ["exact"], "is_staff": ["exact"], "date_joined": ["gte"]}
    search_fields = ["username", "email"]


def people_named(rows, texts):
    """Each person of `rows` a text of `texts` - "~" and their username - names."""
    named = {text[1:]: text for text in texts}
    return [(named[person.username], person) for person in rows.filter(username__in=named)]


@referenceable("person", label=_("Person"))
class PersonReference(Reference):
    viewset = PersonViewSet
    filters = {"is_active": "true"}
    hidden_text = _("Someone")
    typed = [Typed(r"~[a-z]+", find=lambda rows, texts: people_named(rows, texts))]
    shows = {
        "name": lambda person: person.username,
        "profile": Show(lambda person: Link(person.username, f"/people/{person.pk}/"), label=_("Profile")),
    }

    def hint(self, person):
        return person.email or None
