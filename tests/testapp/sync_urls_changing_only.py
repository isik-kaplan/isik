"""Tasks' REST API reading and changing rows alone - a synced model its clients never create."""

from django.urls import path

from tests.testapp import sync_views as views


urlpatterns = [
    path("api/tasks/<uuid:pk>/", views.TaskViewSet.as_view({"get": "retrieve", "patch": "partial_update"})),
]
