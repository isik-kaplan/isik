import uuid

import pghistory
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django_filters.rest_framework import CharFilter
from pghistory.models import Events
from rest_framework import serializers
from rest_framework.permissions import BasePermission
from rest_framework.routers import SimpleRouter
from rest_framework.test import APIRequestFactory

from isik.django.apps.common.db import UUIDPrimaryKeyModel
from isik.django.apps.common.db.history import event_model_for
from isik.django.drf.pagination import PageNumberPagination
from isik.django.drf.viewsets import ViewSetRegistryExemption
from isik.django.drf.viewsets import history as history_viewset_module
from isik.django.drf.viewsets.base import BaseModelViewSet
from isik.django.drf.viewsets.history import HistoryMixin, context_field_filter, context_filter, forget_history_classes
from tests.testapp.models import Comment, ContextTrackedWidget, EmailUser, TimestampedNote, Widget


pytestmark = pytest.mark.django_db


class WidgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Widget
        fields = ["id", "name", "count"]


class WidgetViewSet(HistoryMixin, BaseModelViewSet):
    model = Widget
    endpoint = "widgets"
    serializer_class = WidgetSerializer
    exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")


@pytest.fixture
def alice(django_user_model):
    return django_user_model.objects.create_user(username="alice", email="alice@example.com", password="x")


@pytest.fixture
def superuser(django_user_model):
    return django_user_model.objects.create_superuser(username="root", email="root@example.com", password="x")


def call_history(viewset_cls, widget, **query_params):
    request = APIRequestFactory().get(f"/widgets/{widget.pk}/history/", query_params)
    return viewset_cls.as_view({"get": "history"})(request, pk=widget.pk)


def call_history_list(viewset_cls, user=None, **query_params):
    request = APIRequestFactory().get("/widgets/history/", query_params)
    if user is not None:
        request.user = user
    return viewset_cls.as_view({"get": "history_list"})(request)


@pytest.fixture(autouse=True)
def _reset_widget_viewset_history_caches():
    # WidgetViewSet/ContextTrackedWidgetViewSet are module-level, so history_filterset_class/
    # history_serializer_class's classproperty caching (build once, reuse for the class's whole
    # lifetime - correct in production) would otherwise mean default_history_filters()/
    # generic_history_serializer() only ever actually runs once per interpreter, on whichever test
    # happens to touch it first - invisible under a normal test run, but it means a tool that
    # reruns pytest in the same process never re-exercises either function after that first call,
    # and different tests against the same module-level viewset would silently share one build.
    # Reset before every test.
    forget_history_classes(WidgetViewSet, ContextTrackedWidgetViewSet)


class TestHistoryMixin:
    def test_returns_events_newest_first(self):
        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)
        widget.update(count=3)

        response = call_history(WidgetViewSet, widget)

        assert response.status_code == 200
        assert [event["action"] for event in response.data] == ["update", "update", "insert"]
        assert [event["count"] for event in response.data] == [3, 2, 1]

    def test_uses_history_serializer_class_for_the_history_action(self):
        view = WidgetViewSet()
        view.action = "history"
        assert view.get_serializer_class() is WidgetViewSet.history_serializer_class
        view.action = "retrieve"
        assert view.get_serializer_class() is WidgetSerializer

    def test_get_object_runs_so_permission_filtering_applies(self):
        widget = Widget.objects.create(name="bolt", count=1)

        class ScopedViewSet(WidgetViewSet):
            model = Widget
            endpoint = "scoped-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            def get_queryset(self):
                return self.model.objects.none()

        response = call_history(ScopedViewSet, widget)
        assert response.status_code == 404

    def test_raises_on_an_untracked_model(self):
        class CommentSerializer(serializers.ModelSerializer):
            class Meta:
                model = Comment
                fields = ["id", "body"]

        class CommentViewSet(HistoryMixin, BaseModelViewSet):
            model = Comment
            endpoint = "comments"
            serializer_class = CommentSerializer
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        comment = Comment.objects.create(body="hi", widget=Widget.objects.create(name="bolt", count=1))
        with pytest.raises(ImproperlyConfigured, match="has no @track_events"):
            call_history(CommentViewSet, comment)

    def test_filters_by_action(self):
        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)

        response = call_history(WidgetViewSet, widget, action="insert")

        assert [event["action"] for event in response.data] == ["insert"]

    def test_action_choices_are_exactly_insert_update_delete(self):
        action_filter = WidgetViewSet.history_filterset_class.base_filters["action"]
        assert action_filter.extra["choices"] == [("insert", "insert"), ("update", "update"), ("delete", "delete")]

    def test_filters_by_created_after_and_created_before(self):
        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)
        far_future = "2999-01-01T00:00:00Z"
        far_past = "2000-01-01T00:00:00Z"

        assert call_history(WidgetViewSet, widget, created_after=far_future).data == []
        assert call_history(WidgetViewSet, widget, created_before=far_past).data == []
        assert len(call_history(WidgetViewSet, widget, created_after=far_past).data) == 2
        # created_before has to be an inclusive range (lookup_expr="lte"), not an exact match -
        # far_future never equals a real event timestamp, so an exact match would wrongly find 0.
        assert len(call_history(WidgetViewSet, widget, created_before=far_future).data) == 2

    def test_actor_filter_is_absent_by_default(self):
        assert "actor" not in WidgetViewSet.history_filterset_class.base_filters

    def test_actor_filter_is_present_when_history_middleware_is_installed(self):
        class MiddlewareWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "mw-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        with override_settings(MIDDLEWARE=["pghistory.middleware.HistoryMiddleware"]):
            assert "actor" in MiddlewareWidgetViewSet.history_filterset_class.base_filters

    def test_actor_id_reflects_the_pghistory_context_user_and_is_filterable(self):
        class ActorWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "actor-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        with override_settings(MIDDLEWARE=["pghistory.middleware.HistoryMiddleware"]):
            widget = Widget.objects.create(name="bolt", count=1)
            actor = uuid.uuid4()
            with pghistory.context(user=actor):
                widget.update(count=2)

            response = call_history(ActorWidgetViewSet, widget)
            actor_by_action = {event["action"]: event["actor_id"] for event in response.data}
            assert actor_by_action == {"insert": None, "update": str(actor)}

            filtered = call_history(ActorWidgetViewSet, widget, actor=actor)
            assert [event["action"] for event in filtered.data] == ["update"]

    def test_extra_history_filters_adds_without_dropping_the_built_ins(self):
        class OrgWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "org-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            extra_history_filters = {"org_id": context_filter("org_id")}

        base_filters = OrgWidgetViewSet.history_filterset_class.base_filters
        assert "org_id" in base_filters
        assert "action" in base_filters

    def test_extra_history_filters_overrides_a_built_in_of_the_same_name(self):
        class RenamedActionFilterViewSet(WidgetViewSet):
            model = Widget
            endpoint = "renamed-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            extra_history_filters = {"action": CharFilter(field_name="pgh_label", lookup_expr="icontains")}

        filterset_field = RenamedActionFilterViewSet.history_filterset_class.base_filters["action"]
        assert isinstance(filterset_field, CharFilter)

    def test_history_filterset_class_is_cached_per_class(self):
        assert WidgetViewSet.history_filterset_class is WidgetViewSet.history_filterset_class

    def test_forgotten_both_are_built_again_every_view_when_none_is_named(self):
        class Again(WidgetViewSet):
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        class AgainBelow(Again):
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        def built():
            return [
                (view.history_filterset_class, view.history_serializer_class)
                for view in (WidgetViewSet, ContextTrackedWidgetViewSet, AgainBelow)
            ]

        before = built()
        forget_history_classes(WidgetViewSet)
        named = built()
        forget_history_classes()
        after = built()

        assert named[0][0] is not before[0][0] and named[0][1] is not before[0][1]
        assert named[1:] == before[1:]
        assert all(a[0] is not b[0] and a[1] is not b[1] for a, b in zip(after, named, strict=True))

    def test_history_filterset_class_is_named_for_what_it_is_over_every_event(self):
        built = WidgetViewSet.history_filterset_class

        assert (built.__name__, built.Meta.__name__) == ("AutoHistoryFilterSet", "Meta")
        assert (built.Meta.model, built.Meta.fields) == (Events, [])
        assert built._meta.model is Events

    def test_an_actor_context_field_filters_on_its_own_column(self):
        # Before django-filter's metaclass would fill a missing field_name in from the key.
        assert ContextTrackedWidgetViewSet.default_history_filters()["actor"].field_name == "actor"

    def test_history_serializer_class_is_cached_per_class(self):
        assert WidgetViewSet.history_serializer_class is WidgetViewSet.history_serializer_class

    def test_filters_combine(self):
        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)
        widget.update(count=3)

        response = call_history(WidgetViewSet, widget, action="update", created_after="2000-01-01T00:00:00Z")

        assert [event["count"] for event in response.data] == [3, 2]

    def test_default_history_filters_overridden_wholesale_replaces_the_built_ins(self):
        class MinimalFilterWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "minimal-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            @classmethod
            def default_history_filters(cls):
                return {"action": CharFilter(field_name="pgh_label")}

        base_filters = MinimalFilterWidgetViewSet.history_filterset_class.base_filters
        assert set(base_filters) == {"action"}

    def test_pagination_wraps_the_response_when_a_pagination_class_is_set(self):
        class PaginatedWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "paginated-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            pagination_class = PageNumberPagination

        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)

        request = APIRequestFactory().get(f"/widgets/{widget.pk}/history/", {"page_size": 1})
        response = PaginatedWidgetViewSet.as_view({"get": "history"})(request, pk=widget.pk)

        assert response.status_code == 200
        assert response.data.keys() == {"count", "page_size", "total_pages", "results"}
        assert response.data["count"] == 2
        assert len(response.data["results"]) == 1

    def test_router_generates_both_history_urls(self):
        router = SimpleRouter()
        router.register(WidgetViewSet.endpoint, WidgetViewSet, basename="widget")
        urls_by_name = {url.name: str(url.pattern) for url in router.urls}

        assert urls_by_name["widget-history"] == r"^widgets/(?P<pk>[^/.]+)/history/$"
        assert urls_by_name["widget-history-list"] == r"^widgets/history/$"

    def test_history_works_with_a_custom_lookup_field(self):
        # history()'s signature used to hardcode pk=None, so a viewset with a custom lookup_field
        # raised TypeError before reaching a line of it - a 500, not a 4xx.
        class SlugWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "slug-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            lookup_field = "name"

        widget = Widget.objects.create(name="bolt", count=1)

        request = APIRequestFactory().get(f"/slug-widgets/{widget.name}/history/")
        response = SlugWidgetViewSet.as_view({"get": "history"})(request, name=widget.name)

        assert response.status_code == 200
        assert response.data[0]["action"] == "insert"

    def test_invalid_filter_value_raises_instead_of_silently_filtering_nothing(self):
        widget = Widget.objects.create(name="bolt", count=1)

        response = call_history(WidgetViewSet, widget, created_after="not-a-date")

        assert response.status_code == 400
        assert "created_after" in response.data

    def test_a_column_the_serializer_hides_is_left_out_of_both_endpoints(self, superuser, alice):
        # WidgetSerializer shows id/name/count - not owner, created_at or updated_at.
        widget = Widget.objects.create(name="bolt", count=1, owner=alice)
        widget.update(count=5)

        for response in (call_history(WidgetViewSet, widget), call_history_list(WidgetViewSet, user=superuser)):
            update, insert = response.data
            assert set(insert) == {"event_id", "event_created_at", "action", "changes", "id", "name", "count"}
            assert update["changes"] == {"count": [1, 5]}

    def test_an_update_that_changed_only_hidden_columns_is_not_listed(self, alice):
        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(owner=alice)
        widget.update(count=2)

        assert [event["action"] for event in call_history(WidgetViewSet, widget).data] == ["update", "insert"]

    def test_updated_at_restamping_itself_is_not_a_change_worth_listing(self, alice):
        class StampShowingViewSet(WidgetViewSet):
            endpoint = "stamp-showing-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            class serializer_class(serializers.ModelSerializer):
                class Meta:
                    model = Widget
                    fields = ["id", "name", "count", "updated_at"]

        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(owner=alice)  # a hidden column - think of a sign-in's last_login
        widget.save()  # nothing at all
        widget.update(count=2)

        update, insert = call_history(StampShowingViewSet, widget).data
        assert (update["action"], insert["action"]) == ("update", "insert")
        assert set(update["changes"]) == {"count", "updated_at"}

    def test_history_ignores_change_of_leaves_out_an_update_to_only_those_fields(self):
        class CountIgnoringViewSet(WidgetViewSet):
            endpoint = "count-ignoring-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_ignores_change_of = ["count"]

        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(count=2)
        widget.update(name="nut", count=3)

        update, insert = call_history(CountIgnoringViewSet, widget).data
        assert update["changes"] == {"name": ["bolt", "nut"], "count": [2, 3]}

    def test_inserts_and_deletes_are_always_listed(self, superuser):
        widget = Widget.objects.create(name="bolt", count=1)
        widget_id = str(widget.pk)
        widget.delete()

        response = call_history_list(WidgetViewSet, user=superuser, object_id=widget_id)

        assert [event["action"] for event in response.data] == ["delete", "insert"]

    def test_history_shows_change_of_lists_a_hidden_change_without_its_value(self, alice):
        class OwnerChangesViewSet(WidgetViewSet):
            endpoint = "owner-changes-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_shows_change_of = ["owner"]

        widget = Widget.objects.create(name="bolt", count=1)
        widget.update(owner=alice)

        update, _insert = call_history(OwnerChangesViewSet, widget).data
        assert update["changes"] == {"owner": [None, None]}
        assert "owner" not in update
        assert "owner_id" not in update

    def test_history_follows_the_serializer_retrieve_uses(self):
        class DetailSerializer(serializers.ModelSerializer):
            class Meta:
                model = Widget
                fields = ["id", "name"]

        class DetailWidgetViewSet(WidgetViewSet):
            endpoint = "detail-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            serializer_class_action_map = {"retrieve": DetailSerializer, "list": WidgetSerializer}

        widget = Widget.objects.create(name="bolt", count=1)

        assert DetailWidgetViewSet.history_source_serializer() is DetailSerializer
        assert "count" not in call_history(DetailWidgetViewSet, widget).data[0]

    def test_history_falls_back_to_serializer_class(self):
        assert WidgetViewSet.history_source_serializer() is WidgetSerializer

    def test_history_source_serializer_is_overridable(self):
        class NameOnlySerializer(serializers.Serializer):
            name = serializers.CharField()

        class NameOnlyWidgetViewSet(WidgetViewSet):
            endpoint = "name-only-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            @classmethod
            def history_source_serializer(cls):
                return NameOnlySerializer

        widget = Widget.objects.create(name="bolt", count=1)

        assert call_history(NameOnlyWidgetViewSet, widget).data[0]["name"] == "bolt"
        assert "count" not in call_history(NameOnlyWidgetViewSet, widget).data[0]

    def test_the_history_renders_with_the_viewsets_context(self):
        class NameWithMethod(serializers.CharField):
            def to_representation(self, value):
                return f"{value} via {self.context['request'].method}"

        class RequestAwareSerializer(serializers.ModelSerializer):
            name = NameWithMethod()

            class Meta:
                model = Widget
                fields = ["id", "name"]

        class RequestAwareWidgetViewSet(WidgetViewSet):
            endpoint = "request-aware-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            serializer_class = RequestAwareSerializer

        widget = Widget.objects.create(name="bolt", count=1)

        assert call_history(RequestAwareWidgetViewSet, widget).data[0]["name"] == "bolt via GET"


class OwnedWhileTheCallerOwnedItViewSet(WidgetViewSet):
    endpoint = "owned-widgets"
    exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
    history_list_permission_classes = [BasePermission]
    history_shows_change_of = ["owner"]

    def scope_history(self, events):
        if self.request.user.is_staff:
            return events
        return events.filter(pgh_data__owner_id=str(self.request.user.pk))


class TestScopeHistory:
    @pytest.fixture
    def handed_over(self, alice, django_user_model):
        bob = django_user_model.objects.create_user(username="bob", email="bob@example.com", password="x")
        widget = Widget.objects.create(name="bolt", count=1, owner=alice)
        widget.update(count=2)
        widget.update(owner=bob)
        widget.update(count=3)
        return widget, bob

    def call(self, widget, user, **query_params):
        request = APIRequestFactory().get(f"/widgets/{widget.pk}/history/", query_params)
        request.user = user
        return OwnedWhileTheCallerOwnedItViewSet.as_view({"get": "history"})(request, pk=widget.pk)

    def test_sees_every_event_by_default(self, handed_over):
        widget, _bob = handed_over

        assert [event["count"] for event in call_history(WidgetViewSet, widget).data] == [3, 2, 1]

    def test_narrows_the_per_object_endpoint(self, alice, handed_over):
        widget, bob = handed_over

        assert [event["count"] for event in self.call(widget, alice).data] == [2, 1]
        assert [event["count"] for event in self.call(widget, bob).data] == [3, 2]

    def test_narrows_the_cross_object_endpoint(self, alice, handed_over):
        widget, _bob = handed_over

        response = call_history_list(OwnedWhileTheCallerOwnedItViewSet, user=alice)

        assert [event["count"] for event in response.data] == [2, 1]

    def test_returning_everything_for_some_callers_works(self, superuser, handed_over):
        widget, _bob = handed_over

        assert [event["count"] for event in self.call(widget, superuser).data] == [3, 2, 2, 1]

    def test_query_filters_apply_on_top_of_it(self, alice, handed_over):
        widget, _bob = handed_over

        assert [event["action"] for event in self.call(widget, alice, action="insert").data] == ["insert"]

    def test_an_overridden_get_history_queryset_is_still_scoped(self, alice, handed_over):
        class OverridingViewSet(OwnedWhileTheCallerOwnedItViewSet):
            endpoint = "overriding-owned-widgets"

            def get_history_queryset(self, obj):
                return super().get_history_queryset(obj).filter(pgh_label="update")

        widget, _bob = handed_over
        request = APIRequestFactory().get(f"/widgets/{widget.pk}/history/")
        request.user = alice

        response = OverridingViewSet.as_view({"get": "history"})(request, pk=widget.pk)

        assert [event["count"] for event in response.data] == [2]


class TestHistoryList:
    def test_superuser_can_access(self, superuser):
        Widget.objects.create(name="bolt", count=1)
        response = call_history_list(WidgetViewSet, user=superuser)
        assert response.status_code == 200

    def test_regular_user_is_denied(self, alice):
        response = call_history_list(WidgetViewSet, user=alice)
        assert response.status_code == 403

    def test_anonymous_user_is_denied(self):
        response = call_history_list(WidgetViewSet)
        assert response.status_code == 403

    def test_returns_events_across_every_instance(self, superuser):
        first = Widget.objects.create(name="bolt", count=1)
        second = Widget.objects.create(name="nut", count=1)

        response = call_history_list(WidgetViewSet, user=superuser)

        object_ids = {event["id"] for event in response.data}
        assert object_ids == {str(first.pk), str(second.pk)}

    def test_filters_by_object_id(self, superuser):
        first = Widget.objects.create(name="bolt", count=1)
        Widget.objects.create(name="nut", count=1)

        response = call_history_list(WidgetViewSet, user=superuser, object_id=str(first.pk))

        assert [event["id"] for event in response.data] == [str(first.pk)]

    def test_object_id_combines_with_action(self, superuser):
        first = Widget.objects.create(name="bolt", count=1)
        first.update(count=2)
        Widget.objects.create(name="nut", count=1)

        response = call_history_list(WidgetViewSet, user=superuser, object_id=str(first.pk), action="update")

        assert [event["count"] for event in response.data] == [2]

    def test_reaches_history_for_a_deleted_object(self, superuser):
        widget = Widget.objects.create(name="bolt", count=1)
        widget_id = str(widget.pk)
        widget.delete()

        response = call_history_list(WidgetViewSet, user=superuser, object_id=widget_id)

        assert [event["action"] for event in response.data] == ["delete", "insert"]

    def test_uses_history_serializer_class(self):
        view = WidgetViewSet()
        view.action = "history_list"
        assert view.get_serializer_class() is WidgetViewSet.history_serializer_class

    def test_context_field_actor_id_wins_over_the_pgh_context_json_annotation(self):
        # ContextTrackedWidget's "actor" ContextField already puts a real, typed actor_id column
        # on its event model - _history_base_queryset() must not also annotate one from JSON on
        # top of it (see isik/django/drf/viewsets/history.py).
        class ContextTrackedWidgetSerializer(serializers.ModelSerializer):
            class Meta:
                model = ContextTrackedWidget
                fields = ["id", "name"]

        class ContextTrackedWidgetViewSet(HistoryMixin, BaseModelViewSet):
            model = ContextTrackedWidget
            endpoint = "context-widgets"
            serializer_class = ContextTrackedWidgetSerializer
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        alice = EmailUser.objects.create(username="alice", email="alice@example.com")
        with override_settings(MIDDLEWARE=["pghistory.middleware.HistoryMiddleware"]):
            with pghistory.context(user=alice.pk):
                widget = ContextTrackedWidget.objects.create(name="bolt")

            response = call_history(ContextTrackedWidgetViewSet, widget)

        assert response.data[0]["actor_id"] == str(alice.pk)

    def test_history_base_queryset_omits_the_actor_id_annotation_when_a_context_field_covers_it(self):
        class ContextTrackedWidgetSerializer(serializers.ModelSerializer):
            class Meta:
                model = ContextTrackedWidget
                fields = ["id", "name"]

        class ContextTrackedWidgetViewSet(HistoryMixin, BaseModelViewSet):
            model = ContextTrackedWidget
            endpoint = "annotation-ctx-widgets"
            serializer_class = ContextTrackedWidgetSerializer
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        with override_settings(MIDDLEWARE=["pghistory.middleware.HistoryMiddleware"]):
            queryset = ContextTrackedWidgetViewSet()._history_base_queryset()

        assert "actor_id" not in queryset.query.annotations

    def test_history_base_queryset_still_annotates_actor_id_when_nothing_covers_it(self):
        with override_settings(MIDDLEWARE=["pghistory.middleware.HistoryMiddleware"]):
            queryset = WidgetViewSet()._history_base_queryset()

        assert "actor_id" in queryset.query.annotations

    def test_history_list_permission_classes_is_overridable(self, alice):
        class OpenHistoryWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "open-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_list_permission_classes = [BasePermission]

        Widget.objects.create(name="bolt", count=1)
        response = call_history_list(OpenHistoryWidgetViewSet, user=alice)
        assert response.status_code == 200

    def test_check_permissions_passes_the_real_view_to_history_list_permission_classes(self):
        class DenyIfViewMissing(BasePermission):
            def has_permission(self, request, view):
                return view is not None

        class ViewAwareWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "view-aware-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_list_permission_classes = [DenyIfViewMissing]

        Widget.objects.create(name="bolt", count=1)
        response = call_history_list(ViewAwareWidgetViewSet)
        assert response.status_code == 200

    def test_check_permissions_propagates_the_denying_permissions_message_and_code(self):
        class DenyWithCustomMessage(BasePermission):
            message = "computer says no"
            code = "no_soup_for_you"

            def has_permission(self, request, view):
                return False

        class MessageWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "message-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_list_permission_classes = [DenyWithCustomMessage]
            # Empty, so permission_denied() below can't take its "unauthenticated" branch (which
            # raises a bare NotAuthenticated, discarding message/code) - the point of this test is
            # that branch, not authentication.
            authentication_classes = []

        response = call_history_list(MessageWidgetViewSet)

        assert response.status_code == 403
        assert str(response.data["detail"]) == "computer says no"
        assert response.data["detail"].code == "no_soup_for_you"

    def test_check_permissions_falls_through_to_super_for_other_actions(self):
        class RequiresRealRequestPermission(BasePermission):
            def has_permission(self, request, view):
                return request is not None

        class GatedWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "gated-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            permission_classes = [RequiresRealRequestPermission]

        widget = Widget.objects.create(name="bolt", count=1)
        response = call_history(GatedWidgetViewSet, widget)
        assert response.status_code == 200

    def test_history_list_permission_survives_a_get_permissions_override(self, alice):
        class OverridesGetPermissionsWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "overrides-get-permissions-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            def get_permissions(self):
                return []  # wide open, for unrelated reasons - doesn't call super()

        Widget.objects.create(name="bolt", count=1)
        response = call_history_list(OverridesGetPermissionsWidgetViewSet, user=alice)
        assert response.status_code == 403

    def test_history_list_is_unscoped_by_default_even_with_a_narrowing_get_queryset(self, superuser):
        class NarrowWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "narrow-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

            def get_queryset(self):
                return self.model.objects.none()

        first = Widget.objects.create(name="bolt", count=1)
        second = Widget.objects.create(name="nut", count=1)

        response = call_history_list(NarrowWidgetViewSet, user=superuser)

        object_ids = {event["id"] for event in response.data}
        assert object_ids == {str(first.pk), str(second.pk)}

    def test_history_list_scoped_to_queryset_restricts_to_get_queryset(self, superuser):
        class ScopedListWidgetViewSet(WidgetViewSet):
            model = Widget
            endpoint = "scoped-list-widgets"
            exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")
            history_list_scoped_to_queryset = True

            def get_queryset(self):
                return self.model.objects.filter(name="bolt")

        visible = Widget.objects.create(name="bolt", count=1)
        Widget.objects.create(name="nut", count=1)

        response = call_history_list(ScopedListWidgetViewSet, user=superuser)

        object_ids = {event["id"] for event in response.data}
        assert object_ids == {str(visible.pk)}


class ContextTrackedWidgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContextTrackedWidget
        fields = ["id", "name"]


class ContextTrackedWidgetViewSet(HistoryMixin, BaseModelViewSet):
    model = ContextTrackedWidget
    endpoint = "ctx-filter-widgets"
    serializer_class = ContextTrackedWidgetSerializer
    exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")


class TestContextFieldFilter:
    def test_default_actor_filter_prefers_the_real_column_over_json_when_a_context_field_covers_it(self, superuser):
        # No HistoryMiddleware anywhere in this test - a ContextField's real column doesn't need
        # it (unlike context_filter()'s pgh_context JSON lookup, which does).
        alice = EmailUser.objects.create(username="alice", email="alice@example.com")
        bob = EmailUser.objects.create(username="bob", email="bob@example.com")
        with pghistory.context(user=alice.pk):
            alice_widget = ContextTrackedWidget.objects.create(name="bolt")
        with pghistory.context(user=bob.pk):
            ContextTrackedWidget.objects.create(name="nut")

        response = call_history_list(ContextTrackedWidgetViewSet, user=superuser, actor=alice.pk)

        assert [event["id"] for event in response.data] == [str(alice_widget.pk)]

    def test_default_actor_filter_rejects_a_non_integer_value(self, superuser):
        response = call_history_list(ContextTrackedWidgetViewSet, user=superuser, actor="not-an-int")
        assert response.status_code == 400

    def test_context_field_filter_works_for_a_field_other_than_actor(self, superuser):
        alice = EmailUser.objects.create(username="alice", email="alice@example.com")
        bob = EmailUser.objects.create(username="bob", email="bob@example.com")
        with pghistory.context(organization=alice.pk):
            alice_widget = ContextTrackedWidget.objects.create(name="bolt")
        with pghistory.context(organization=bob.pk):
            ContextTrackedWidget.objects.create(name="nut")

        class TenantWidgetViewSet(ContextTrackedWidgetViewSet):
            endpoint = "tenant-ctx-filter-widgets"
            extra_history_filters = {"tenant": context_field_filter(event_model_for(ContextTrackedWidget), "tenant")}

        response = call_history_list(TenantWidgetViewSet, user=superuser, tenant=alice.pk)

        assert [event["id"] for event in response.data] == [str(alice_widget.pk)]

    def test_context_field_helper_skips_non_matching_fields_before_finding_one(self):
        event_model = event_model_for(ContextTrackedWidget)
        found = history_viewset_module._context_field(event_model, "tenant")
        assert found is not None
        assert found.name == "tenant"

    def test_context_field_helper_returns_none_for_an_unknown_name(self):
        event_model = event_model_for(ContextTrackedWidget)
        assert history_viewset_module._context_field(event_model, "nonexistent") is None

    def test_context_field_helper_returns_none_when_event_model_has_no_context_fields_at_all(self):
        # Widget is tracked with no context_fields= at all, so its event model never gets a
        # pgh_context_fields attribute in the first place - getattr's own default must cover that.
        event_model = event_model_for(Widget)
        assert history_viewset_module._context_field(event_model, "actor") is None

    def test_context_field_filter_defaults_field_name_to_the_context_field_name(self):
        event_model = event_model_for(ContextTrackedWidget)
        built = context_field_filter(event_model, "tenant")
        assert built.field_name == "tenant"


class TestAContextFieldFilterIsTypedAfterItsColumn:
    def events_keyed_to(self, target, cast):
        """An event model whose `actor` column is a key to `target`, and `note` is text."""
        from django.db import models
        from django.test.utils import isolate_apps

        from isik.django.apps.common.db import ContextField, track_events

        with isolate_apps("tests.testapp"):
            meta = type("Meta", (), {"app_label": "testapp"})
            yield track_events(
                context_fields=[
                    ContextField(
                        "actor",
                        context_key="user",
                        cast=cast,
                        field=models.ForeignKey(
                            target, null=True, on_delete=models.DO_NOTHING, db_constraint=False, related_name="+"
                        ),
                    ),
                    ContextField("note", cast="text", field=models.TextField(null=True)),
                ]
            )(type(f"Actor{uuid.uuid4().hex[:8]}", (UUIDPrimaryKeyModel,), {"__module__": __name__, "Meta": meta}))

    @pytest.fixture
    def uuid_actor_events(self):
        yield from self.events_keyed_to(Widget, "uuid")

    @pytest.fixture
    def integer_actor_events(self):
        # A key to a model of a project's own keyed by an integer - which isik's own models never are.
        yield from self.events_keyed_to(TimestampedNote, "bigint")

    def test_a_key_to_a_uuid_pk_takes_a_uuid(self, uuid_actor_events):
        from django_filters import UUIDFilter

        built = context_field_filter(event_model_for(uuid_actor_events), "actor")

        assert isinstance(built, UUIDFilter)
        assert built.field_name == "actor"

    def test_a_key_to_an_integer_pk_takes_a_number(self, integer_actor_events):
        from django_filters import NumberFilter

        assert isinstance(context_field_filter(event_model_for(integer_actor_events), "actor"), NumberFilter)

    def test_a_text_column_takes_text(self, uuid_actor_events):
        assert isinstance(context_field_filter(event_model_for(uuid_actor_events), "note"), CharFilter)

    def test_a_filter_class_given_wins(self, uuid_actor_events):
        built = context_field_filter(event_model_for(uuid_actor_events), "actor", filter_cls=CharFilter)

        assert isinstance(built, CharFilter)
        assert built.field_name == "actor"

    def test_the_built_in_actor_filter_follows_it(self, uuid_actor_events):
        from django_filters import UUIDFilter

        class UuidActorViewSet(HistoryMixin):
            model = uuid_actor_events

        assert isinstance(UuidActorViewSet.default_history_filters()["actor"], UUIDFilter)
