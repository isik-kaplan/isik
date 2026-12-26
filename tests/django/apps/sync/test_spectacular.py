"""x-sync on each synced model's component - the protocol's models.json, from isik's own schema."""

import dataclasses
import json
from pathlib import Path

import pytest
from drf_spectacular.generators import SchemaGenerator

from isik.django.apps.sync import declarations
from isik.django.apps.sync.spectacular import add_sync_extensions, column_type, indexed_of, x_sync
from tests.testapp.models import SyncBoard, SyncTask


MODELS = json.loads((Path(__file__).resolve().parents[3] / "protocol" / "sync" / "v1" / "models.json").read_text())


def generated(urlconf="tests.testapp.sync_urls"):
    generator = SchemaGenerator(urlconf=urlconf)
    schema = generator.get_schema(request=None, public=True)
    return add_sync_extensions(schema, generator, None, True)["components"]["schemas"]


@pytest.mark.parametrize("name", sorted(MODELS))
def test_each_synced_component_says_what_the_protocol_s_models_say(name):
    found = next(schema["x-sync"] for schema in generated().values() if schema.get("x-sync", {}).get("model") == name)

    assert {**found, "hash": MODELS[name]["hash"]} == MODELS[name]
    assert len(found["hash"]) == 64


def test_the_hash_moves_with_what_it_covers():
    a = x_sync(SyncTask.synced, "/a/", {"id": "uuid"})
    b = x_sync(SyncTask.synced, "/b/", {"id": "uuid"})

    assert a["hash"] != b["hash"]
    assert a["hash"] == x_sync(SyncTask.synced, "/a/", {"id": "uuid"})["hash"]


def test_a_relation_s_column_is_json():
    board = next(schema for schema in generated().values() if schema.get("x-sync", {}).get("model") == "boards")

    assert board["x-sync"]["columns"] == {"id": "uuid", "owner": "uuid", "teams": "json", "color": "string"}
    assert SyncBoard.synced.name == "boards"


def test_a_model_routed_nowhere_gets_none():
    schemas = generated("tests.testapp.sync_urls_without_tasks")

    assert [schema["x-sync"]["model"] for schema in schemas.values() if "x-sync" in schema] == ["projects"]


def test_a_model_routed_with_no_retrieve_gets_none():
    schemas = generated("tests.testapp.sync_urls_creating_only")

    assert [schema for schema in schemas.values() if "x-sync" in schema] == []


def test_a_model_changed_and_never_created_gets_its_detail_s_collection():
    changing = [
        schema["x-sync"] for schema in generated("tests.testapp.sync_urls_changing_only").values() if "x-sync" in schema
    ]
    every = next(
        schema["x-sync"] for schema in generated().values() if schema.get("x-sync", {}).get("model") == "tasks"
    )

    assert changing == [every]
    assert every["path"] == "/api/tasks/"


def test_a_document_with_no_synced_model_routed_is_left_as_it_is():
    generator = type("Generator", (), {"endpoints": []})()

    assert add_sync_extensions({"paths": {}}, generator, None, True) == {"paths": {}}


COMPONENTS = {
    "StateEnum": {"enum": ["a", "b"], "type": "string"},
    "NullEnum": {"enum": [None]},
    "CountEnum": {"enum": [1, 2], "type": "integer"},
}


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        ({"type": "string", "format": "uuid"}, "uuid"),
        ({"type": "string", "format": "date-time"}, "datetime"),
        ({"type": "string", "format": "date"}, "date"),
        ({"type": "string", "format": "email"}, "string"),
        ({"type": "integer", "format": "int64"}, "integer"),
        ({"type": "number", "format": "double"}, "number"),
        ({"type": "boolean"}, "boolean"),
        ({"type": "object"}, "json"),
        ({"type": "array", "items": {}}, "json"),
        ({}, "json"),
        ({"type": ["string", "null"]}, "string"),
        ({"type": ["null", "integer"]}, "integer"),
        ({"type": ["null"]}, "json"),
        ({"$ref": "#/components/schemas/StateEnum"}, "string"),
        ({"allOf": [{"$ref": "#/components/schemas/StateEnum"}]}, "string"),
        ({"oneOf": [{"$ref": "#/components/schemas/StateEnum"}, {"$ref": "#/components/schemas/NullEnum"}]}, "string"),
        ({"anyOf": [{"type": "integer"}, {"type": "null"}]}, "integer"),
        ({"oneOf": [{"$ref": "#/components/schemas/StateEnum"}, {"$ref": "#/components/schemas/CountEnum"}]}, "json"),
    ],
)
def test_a_column_s_type(schema, expected):
    assert column_type(schema, COMPONENTS) == expected


def test_indexed_as_declared_or_off_the_model(monkeypatch):
    columns = {"id": "uuid", "owner": "uuid", "title": "string", "done": "boolean"}
    declared = dataclasses.replace(SyncTask.synced, indexed=(("title",),))

    assert indexed_of(declared, columns) == [["title"]]
    assert indexed_of(SyncTask.synced, columns) == [["owner"], ["done", "title"]]
    assert declarations


def nullable_count():
    return {"type": "integer", "nullable": True}


SYNC_COMPONENTS = {
    "SyncCapabilities": {
        "type": "object",
        "properties": {"protocol": {"type": "integer"}, "push": {"$ref": "#/components/schemas/SyncPushLimits"}},
        "required": ["protocol", "push"],
    },
    "SyncChanges": {
        "type": "object",
        "properties": {
            "changes": {"type": "array", "items": {}},
            "cursor": {"type": "string"},
            "has_more": {"type": "boolean"},
        },
        "required": ["changes", "cursor", "has_more"],
    },
    "SyncPush": {
        "type": "object",
        "properties": {"entries": {"type": "array", "items": {"$ref": "#/components/schemas/SyncPushEntry"}}},
        "required": ["entries"],
    },
    "SyncPushEntry": {
        "type": "object",
        "properties": {
            "key": {"type": "string", "description": "The entry's Idempotency-Key."},
            "method": {"$ref": "#/components/schemas/MethodEnum"},
            "model": {"type": "string", "description": "The synced model's name, as the feed calls it."},
            "id": {"type": "string"},
            "body": {"type": "object", "additionalProperties": {}},
            "if_match": {"type": "string", "description": "The entry's If-Match."},
        },
        "required": ["id", "key", "method", "model"],
    },
    "SyncPushLimits": {
        "type": "object",
        "properties": {"backend": {"type": "string"}, "max_entries": nullable_count(), "max_bytes": nullable_count()},
        "required": ["backend", "max_bytes", "max_entries"],
    },
    "SyncPushResult": {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "status": {"type": "integer", "description": "The entry's REST status."},
            "etag": {"type": "string", "description": "The row's version, with a 2xx or a 412."},
            "data": {"description": "The row, with a 2xx."},
            "current": {"description": "The row as it is now, with a 412."},
            "errors": {"description": "The REST error body, with any other."},
        },
        "required": ["key", "status"],
    },
    "SyncPushResults": {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {"$ref": "#/components/schemas/SyncPushResult"},
                "description": "One per entry, in entry order.",
            }
        },
        "required": ["results"],
    },
    "SyncPushTooLarge": {
        "type": "object",
        "properties": {"code": {"type": "string"}, "max_entries": nullable_count(), "max_bytes": nullable_count()},
        "required": ["code", "max_bytes", "max_entries"],
    },
    "SyncRefusal": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
}


def answered(operation):
    return {
        code: answer.get("content", {}).get("application/json", {}).get("schema", answer["description"])
        for code, answer in operation["responses"].items()
    }


def test_the_sync_endpoints_are_described_without_a_warning():
    from drf_spectacular.drainage import GENERATOR_STATS

    GENERATOR_STATS.reset()
    schema = SchemaGenerator(urlconf="tests.testapp.sync_urls").get_schema(request=None, public=True)
    components = schema["components"]["schemas"]
    changes = schema["paths"]["/sync/changes"]["get"]
    push = schema["paths"]["/sync/push"]["post"]

    assert not GENERATOR_STATS
    assert {name: each for name, each in components.items() if name.startswith("Sync")} == SYNC_COMPONENTS
    assert answered(schema["paths"]["/sync/capabilities"]["get"]) == {
        "200": {"$ref": "#/components/schemas/SyncCapabilities"}
    }
    assert [(each["name"], each["schema"], each["description"]) for each in changes["parameters"]] == [
        ("cursor", {"type": "string"}, "Where the last page ended - unset, the start."),
        ("limit", {"type": "integer"}, "The most changes a page holds."),
        ("snapshot", {"type": "array", "items": {"type": "string"}}, "A model to snapshot again."),
    ]
    assert answered(changes) == {
        "200": {"$ref": "#/components/schemas/SyncChanges"},
        "304": "The page If-None-Match names, unchanged.",
        "410": {"$ref": "#/components/schemas/SyncRefusal"},
    }
    assert push["requestBody"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/SyncPush"}
    assert answered(push) == {
        "200": {"$ref": "#/components/schemas/SyncPushResults"},
        "413": {"$ref": "#/components/schemas/SyncPushTooLarge"},
    }
