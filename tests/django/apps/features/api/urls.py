from django.urls import path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.routers import SimpleRouter
from rest_framework.views import APIView

from isik.django.apps.features.drf import (
    FeatureEffectViewSet,
    FeatureSummaryViewSet,
    FeatureViewSet,
    HasFeature,
    SettingViewSet,
)


class WebhookGate(APIView):
    """Only with the webhooks feature - what HasFeature gates."""

    permission_classes = [HasFeature("webhooks")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response({"ok": True})


class WebhooksOffered(BasePermission):
    """A pricing page's rule: anyone may read the summary of a feature on offer - here, by the feature's row."""

    def has_permission(self, request, view):
        return True

    def has_object_permission(self, request, view, obj):
        return obj.name == "webhooks"


class OfferedSummaries(FeatureSummaryViewSet):
    permission_classes = [WebhooksOffered]


router = SimpleRouter()
router.register("features", FeatureViewSet, basename="feature")
router.register("settings", SettingViewSet, basename="setting")
router.register("feature-effects", FeatureEffectViewSet, basename="feature-effect")
router.register("feature-summaries", FeatureSummaryViewSet, basename="feature-summary")
router.register("offered", OfferedSummaries, basename="offered")

urlpatterns = [*router.urls, path("webhooks/", WebhookGate.as_view())]
