"""Carrying rows across an upgrade - in SQL, never rendering a state's models."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from isik.django.apps.common.db.upgrading import CopyHolderLabels, CopyNamedBy
from tests.testapp.models import Memo


BEFORE = ("isik_references", "0001_initial")
AFTER = ("isik_references", "0002_holder_label")


@pytest.fixture
def migrated_back(transactional_db):
    executor = MigrationExecutor(connection)
    executor.migrate([BEFORE])
    yield executor
    executor = MigrationExecutor(connection)
    executor.migrate([AFTER])


def test_a_reference_use_keeps_its_holder_and_saver(migrated_back):
    alice = get_user_model().objects.create(username="alice", email="alice@example.com")
    old = migrated_back.loader.project_state(BEFORE).apps.get_model("isik_references", "ReferenceUse")
    kept = old.objects.create(
        holder_type_id=ContentType.objects.get_for_model(Memo).pk,
        holder_id="m",
        field="body",
        kind="widget",
        target_id="w",
        named_by_id=alice.pk,
    )
    nobody = old.objects.create(
        holder_type_id=ContentType.objects.get_for_model(Memo).pk, holder_id="n", field="body", kind="w", target_id="x"
    )

    MigrationExecutor(connection).migrate([AFTER])

    with connection.cursor() as cursor:
        cursor.execute("SELECT id, holder_label, named_by_id FROM isik_reference_use ORDER BY holder_id")
        assert cursor.fetchall() == [(kept.pk, "testapp.memo", str(alice.pk)), (nobody.pk, "testapp.memo", None)]


class TestAnOperation:
    def test_is_written_as_it_was_given(self):
        assert CopyHolderLabels("ReferenceUse").deconstruct() == ("CopyHolderLabels", ["referenceuse"], {})
        assert CopyNamedBy("referenceuse", into="x").deconstruct() == ("CopyNamedBy", ["referenceuse"], {"into": "x"})

    def test_says_what_it_does(self):
        assert CopyHolderLabels("use").describe() == "Copy use's holder types into its holder labels"
        assert CopyNamedBy("use", into="x").describe() == "Copy use's named_by into x"

    def test_leaves_the_state_be(self):
        state = object()
        assert CopyHolderLabels("use").state_forwards("app", state) is None

    @pytest.mark.parametrize(
        ("options", "setting", "allowed", "table"),
        [
            ({}, None, True, "app_use"),
            ({"db_table": "t"}, None, True, "t"),
            ({"db_table": "t", "swappable": "ISIK_TEST_USE"}, "app.Use", True, "t"),
            ({"db_table": "t", "swappable": "ISIK_TEST_USE"}, None, True, "t"),
            ({"db_table": "t", "swappable": "ISIK_TEST_USE"}, "other.Use", True, None),
            ({"db_table": "t"}, None, False, None),
        ],
    )
    def test_reads_its_table_from_the_state(self, settings, monkeypatch, options, setting, allowed, table):
        from types import SimpleNamespace

        from isik.django.apps.common.db import upgrading

        if setting is not None:
            settings.ISIK_TEST_USE = setting
        asked = []

        def allow_migrate(alias, app_label, **hints):
            asked.append((alias, app_label, hints))
            return allowed

        monkeypatch.setattr(upgrading.router, "allow_migrate", allow_migrate)
        state = SimpleNamespace(models={("app", "use"): SimpleNamespace(options=options)})
        editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))

        assert CopyHolderLabels("use")._table("app", editor, state) == table
        assert asked in ([], [("default", "app", {"model_name": "use"})])

    def test_runs_nothing_where_its_table_isnt_here(self, monkeypatch):
        ran = []
        operation = CopyHolderLabels("use")
        monkeypatch.setattr(operation, "_table", lambda *args: None)
        editor = type("Editor", (), {"execute": lambda self, sql: ran.append(sql)})()

        operation.database_forwards("app", editor, None, None)
        operation.database_backwards("app", editor, None, None)

        assert ran == []
