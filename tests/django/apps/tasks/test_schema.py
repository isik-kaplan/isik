"""What drf-spectacular reads of the tasks app's API and a table's preview - the types a client is made from."""

import pytest
from django.test import override_settings
from django.urls import include, path
from drf_spectacular.drainage import GENERATOR_STATS
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import patched_settings

from isik.django.drf.spectacular import enum_name_overrides
from isik.django.drf.viewsets.preconditions import precondition_problems
from tests.django.apps.tasks import tabular_views, urls


pytestmark = pytest.mark.django_db

PATTERNS = [path("", include(urls.urlpatterns)), path("", include(tabular_views.urlpatterns))]


class Routes:
    urlpatterns = PATTERNS


@pytest.fixture(autouse=True)
def fresh_overrides():
    from drf_spectacular import plumbing

    plumbing._load_enum_name_overrides.cache_clear()
    yield
    plumbing._load_enum_name_overrides.cache_clear()


def schema(**options):
    rest_framework = {"DEFAULT_SCHEMA_CLASS": "isik.django.drf.spectacular.AutoSchema", **options}
    with (
        override_settings(REST_FRAMEWORK=rest_framework),
        patched_settings({"ENUM_NAME_OVERRIDES": enum_name_overrides()}),
    ):
        return SchemaGenerator(patterns=PATTERNS).get_schema(request=None, public=True)


def test_generated_with_no_warning():
    GENERATOR_STATS.reset()

    schema()

    assert (dict(GENERATOR_STATS._warn_cache), dict(GENERATOR_STATS._error_cache)) == ({}, {})


def test_writes_to_one_object_say_why_they_ask_no_if_match():
    assert [problem for problem in precondition_problems(Routes) if "Task" in problem] == []


def test_a_task_every_key_typed():
    components = schema()["components"]["schemas"]

    assert set(components["TaskRead"]["required"]) == {
        "name",
        "title",
        "description",
        "declared",
        "may_start",
        "may_configure",
        "locked",
        "files",
        "one_at_a_time",
        "takes",
        "log",
        "keep_runs_for",
        "keep_files_for",
    }
    assert set(components["TaskPeriod"]["properties"]) == {"effective", "code", "least", "most", "forever_allowed"}
    assert components["TaskPeriod"]["properties"]["effective"]["oneOf"][1] == {"type": "string", "enum": ["forever"]}


def test_a_run_says_what_may_be_done_and_its_parent():
    run = schema()["components"]["schemas"]["TaskRun"]["properties"]

    assert run["may"] == {
        "type": "array",
        "items": {"$ref": "#/components/schemas/TaskRunActionEnum"},
        "readOnly": True,
    }
    assert (run["parent_id"]["nullable"], run["has_file"]["type"]) == (True, "boolean")
    assert (run["partition"]["type"], run["partition"]["nullable"], run["partition"]["readOnly"]) == (
        "string",
        True,
        True,
    )


def test_each_body_and_answer():
    paths = schema()["paths"]

    def body(route, method):
        return paths[route][method].get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")

    assert body("/task-runs/", "post") == {"$ref": "#/components/schemas/TaskStart"}
    assert body("/tasks/{name}/", "patch") == {"$ref": "#/components/schemas/PatchedTask"}
    assert (body("/task-runs/{id}/cancel/", "post"), body("/task-runs/{id}/run-again/", "post")) == (None, None)
    assert list(paths["/task-runs/{id}/download/"]["get"]["responses"]["200"]["content"]) == [
        "application/octet-stream"
    ]
    assert paths["/tasks/{name}/"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TaskRead"
    }


def test_a_tables_columns_and_preview_named_by_their_viewset():
    paths = schema()["paths"]
    components = schema()["components"]["schemas"]

    def answer(route):
        return paths[route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]

    assert answer("/people/columns/") == {"$ref": "#/components/schemas/PersonColumns"}
    assert answer("/people/preview/") == {"$ref": "#/components/schemas/PersonPreview"}
    assert set(components["PersonPreview"]["properties"]) == {"header", "rows", "total"}
    preview = {parameter["name"]: parameter["schema"] for parameter in paths["/people/preview/"]["get"]["parameters"]}
    assert preview["tabular_columns"] == {"type": "array", "items": {"type": "string"}}
    assert preview["tabular_numbered"] == {"type": "array", "items": {"type": "string"}}
    assert preview["tabular_rows"] == {"type": "integer", "minimum": 1}


def test_the_tasks_listed_whole_under_a_projects_pagination_and_filters(monkeypatch):
    from rest_framework.filters import OrderingFilter
    from rest_framework.generics import GenericAPIView
    from rest_framework.pagination import PageNumberPagination

    # A project's defaults, as DRF reads them - into GenericAPIView, once, as it's imported.
    monkeypatch.setattr(GenericAPIView, "pagination_class", PageNumberPagination)
    monkeypatch.setattr(GenericAPIView, "filter_backends", [OrderingFilter])
    paths = schema(PAGE_SIZE=2)["paths"]

    listed = paths["/tasks/"]["get"]
    assert listed["responses"]["200"]["content"]["application/json"]["schema"] == {
        "type": "array",
        "items": {"$ref": "#/components/schemas/TaskRead"},
    }
    assert "parameters" not in listed
    runs = paths["/task-runs/"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert runs == {"$ref": "#/components/schemas/PaginatedTaskRunList"}


def test_a_tables_answers_and_query_typed_in_full():
    from rest_framework.routers import SimpleRouter
    from rest_framework.viewsets import GenericViewSet

    from isik.django.tabular_drf import TabularMixin
    from tests.testapp.models import EmailUser

    # Made here, so its schema is written while the test runs.
    class ThingViewSet(TabularMixin, GenericViewSet):
        queryset = EmailUser.objects.all()
        export_permission = "testapp:export:people"

    router = SimpleRouter()
    router.register("things", ThingViewSet, basename="things")
    with override_settings(REST_FRAMEWORK={"DEFAULT_SCHEMA_CLASS": "isik.django.drf.spectacular.AutoSchema"}):
        described = SchemaGenerator(patterns=router.urls).get_schema(request=None, public=True)

    components = described["components"]["schemas"]
    assert {name: value for name, value in components.items() if name.startswith("Thing")} == {
        "ThingColumns": {
            "properties": {
                "groups": {"items": {"$ref": "#/components/schemas/ThingColumnsGroup"}, "type": "array"},
                "name": {"type": "string"},
                "title": {"type": "string"},
            },
            "required": ["groups", "name", "title"],
            "type": "object",
        },
        "ThingColumnsColumn": {
            "properties": {
                "fields": {"items": {"$ref": "#/components/schemas/ThingColumnsField"}, "type": "array"},
                "key": {"type": "string"},
                "label": {"type": "string"},
                "layouts": {"items": {"$ref": "#/components/schemas/LayoutsEnum"}, "type": "array"},
            },
            "required": ["key", "label"],
            "type": "object",
        },
        "ThingColumnsField": {
            "properties": {"key": {"type": "string"}, "label": {"type": "string"}},
            "required": ["key", "label"],
            "type": "object",
        },
        "ThingColumnsGroup": {
            "properties": {
                "columns": {"items": {"$ref": "#/components/schemas/ThingColumnsColumn"}, "type": "array"},
                "label": {"type": "string"},
            },
            "required": ["columns", "label"],
            "type": "object",
        },
        "ThingPreview": {
            "properties": {
                "header": {"items": {"type": "string"}, "type": "array"},
                "rows": {"items": {"items": {"type": "string"}, "type": "array"}, "type": "array"},
                "total": {"type": "integer"},
            },
            "required": ["header", "rows", "total"],
            "type": "object",
        },
    }
    assert components["LayoutsEnum"]["enum"] == ["joined", "numbered"]
    assert described["paths"]["/things/preview/"]["get"]["parameters"] == [
        {
            "explode": True,
            "in": "query",
            "name": "tabular_columns",
            "schema": {"items": {"type": "string"}, "type": "array"},
        },
        {
            "explode": True,
            "in": "query",
            "name": "tabular_numbered",
            "schema": {"items": {"type": "string"}, "type": "array"},
        },
        {"in": "query", "name": "tabular_rows", "schema": {"minimum": 1, "type": "integer"}},
    ]
    assert [
        described["paths"][route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        for route in ("/things/columns/", "/things/preview/")
    ] == [{"$ref": "#/components/schemas/ThingColumns"}, {"$ref": "#/components/schemas/ThingPreview"}]


def test_a_tabular_view_made_reads_nothing_else_of_itself():
    from django.utils.functional import classproperty

    from isik.django.drf.viewsets import ViewSetRegistryExemption

    read = []

    class Watched(tabular_views.PersonViewSet):
        exempt_from_registry = ViewSetRegistryExemption(reason="a test's own class, defined again on every run")

        @classproperty
        def watched(cls):
            read.append(cls)

    assert read == []
    # Its own copies, described - never the view's it was made from.
    assert Watched.columns is not tabular_views.PersonViewSet.columns
    assert Watched.preview is not tabular_views.PersonViewSet.preview
