"""Carrying rows across an upgrade - in SQL, never rendering a state's models."""

from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection

from isik.django.apps.common.db.upgrading import CopyHolderLabels, CopyNamedBy
from tests.testapp.models import Memo


def probed(*operations):
    """Runs `operations` on a table standing in for a use model's, mid-upgrade - returns its rows."""
    state = SimpleNamespace(models={("app", "probe"): SimpleNamespace(options={"db_table": "upgrading_probe"})})
    with connection.schema_editor() as editor:
        for operation in operations:
            operation.database_forwards("app", editor, state, state)
    with connection.cursor() as cursor:
        cursor.execute("SELECT holder_label, named_by_text FROM upgrading_probe ORDER BY id")
        return cursor.fetchall()


@pytest.fixture
def probe(db):
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE upgrading_probe (id int PRIMARY KEY, holder_type_id int, holder_label varchar(200), "
            "named_by_id uuid, named_by_text varchar(64))"
        )
    return connection


def test_a_use_keeps_its_holder_and_saver(probe):
    alice = get_user_model().objects.create(username="alice", email="alice@example.com")
    memo = ContentType.objects.get_for_model(Memo).pk
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO upgrading_probe (id, holder_type_id, named_by_id) VALUES (1, %s, %s), (2, %s, NULL)",
            [memo, alice.pk, memo],
        )

    rows = probed(CopyHolderLabels("probe"), CopyNamedBy("probe", into="named_by_text"))

    assert rows == [("testapp.memo", str(alice.pk)), ("testapp.memo", None)]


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

        assert ran == []

    def test_refuses_migrating_back(self):
        assert (CopyHolderLabels("use").reversible, CopyNamedBy("use", into="x").reversible) == (False, False)
