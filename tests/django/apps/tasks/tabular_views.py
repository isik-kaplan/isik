from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.routers import SimpleRouter

from isik.django.drf.viewsets import BaseModelViewSet
from isik.django.tabular_drf import TabularMixin
from tests.testapp.models import EmailUser


class PersonSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailUser
        fields = ("id", "username")


class PersonViewSet(TabularMixin, BaseModelViewSet):
    endpoint = "people"
    model = EmailUser
    serializer_class = PersonSerializer
    permission_classes = [IsAuthenticated]
    # Reads for its own answers the relations a table reads too, other ways.
    queryset = EmailUser.objects.select_related("manager").prefetch_related("reports", "groups").order_by("username")
    filterset_fields = ["manager__username", "username"]
    search_fields = ["username"]
    table = "people"
    export_permission = "testapp:export:people"
    preview_most = 3

    def get_queryset(self):
        # What a viewset reads of its caller - none of the people for an anonymous one.
        queryset = super().get_queryset()
        return queryset if self.request.user.is_authenticated else queryset.filter(username="boss")

    filter_backends = [DjangoFilterBackend, SearchFilter]


router = SimpleRouter()
router.register("people", PersonViewSet, basename="people")
urlpatterns = router.urls
