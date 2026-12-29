import types
import uuid

import pgtrigger
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, connection, connections, models, transaction
from django.db.backends.signals import connection_created
from django.dispatch.dispatcher import _make_id
from django.test.utils import isolate_apps

from isik.django.apps.common.db import history as history_module
from isik.django.apps.common.db import track_events, track_history
from isik.django.apps.common.db.history import (
    HISTORY_KEY_SETTING,
    event_model_for,
    hashed_columns_trigger,
    hashed_history_problems,
    history_digest,
    set_history_key,
)
from isik.django.conf import override_isik
from tests.testapp.models import Vault


pytestmark = pytest.mark.django_db

KEY = "history digest test key"


def events_of(vault):
    return list(Vault.pgh_event_model.objects.filter(pgh_obj_id=vault.pk).order_by("pgh_id"))


def digest(vault, column, value, key=KEY):
    return history_digest(Vault._meta.db_table, column, vault.pk, value, key)


def key_set(on=connection):
    with on.cursor() as cursor:
        cursor.execute("SELECT current_setting(%s, true)", [HISTORY_KEY_SETTING])
        return cursor.fetchone()[0]


class TestDigests:
    @pytest.fixture(autouse=True)
    def built_now(self):
        # The trigger the code builds today, not the one its migration installed.
        _attrs, trigger = hashed_columns_trigger(Vault, ["code", "pin", "token"])
        trigger.install(Vault.pgh_event_model)

    def test_an_event_keeps_each_hashed_columns_keyed_digest_and_the_rest_as_it_is(self):
        token = uuid.uuid4()
        vault = Vault.objects.create(label="front", code="12345678", pin=4321, token=token)
        [event] = events_of(vault)
        assert event.label == "front"
        assert (event.code, event.pin, event.token) == (
            digest(vault, "code", "12345678"),
            digest(vault, "pin", 4321),
            digest(vault, "token", token),
        )

    def test_null_stays_null(self):
        [event] = events_of(Vault.objects.create(label="empty"))
        assert (event.code, event.pin, event.token) == (None, None, None)

    def test_one_rows_value_keeps_its_digest_another_rows_doesnt_share_it(self):
        first, second = Vault.objects.create(label="a", code="same"), Vault.objects.create(label="b", code="same")
        first.label = "c"
        first.save()
        inserted, updated = events_of(first)
        assert inserted.code == updated.code
        assert inserted.code != events_of(second)[0].code

    @pytest.mark.parametrize("key", ["k" * 64, "k" * 65, "ключ"])
    def test_a_key_of_any_length_is_hmacs(self, key):
        with override_isik(DJANGO={"HISTORY": {"DIGEST_KEY": key}}), transaction.atomic():
            set_history_key(connection, local=True)
            [event] = events_of(Vault.objects.create(label="a", code="x"))
        assert event.code == digest(event.pgh_obj, "code", "x", key=key)

    def test_a_write_its_history_cant_key_is_refused(self):
        with pytest.raises(DatabaseError) as raised, transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config(%s, '', true)", [HISTORY_KEY_SETTING])
            Vault.objects.create(label="a", code="x")
        assert str(raised.value).splitlines()[0] == (
            "isik.history_key is unset, so there is nothing to key a hashed column's digest by"
        )
        assert not Vault.objects.exists()


class TestTheKey:
    def test_every_connection_has_it(self):
        assert key_set() == KEY

    def test_its_receiver_is_connected_once_under_its_uid(self):
        keyed = [ref() for key, ref, *_ in connection_created.receivers if key == ("isik_history_key", _make_id(None))]

        assert keyed == [history_module._set_history_key]

    def test_its_never_in_the_statements_text(self):
        set_history_key(connection)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid = cursor.fetchone()[0]
        other = connection.get_new_connection(connection.get_connection_params())
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT query FROM pg_stat_activity WHERE pid = %s", [pid])
                [(query,)] = cursor.fetchall()
        finally:
            other.close()
        assert "SELECT pg_backend_pid()" in query
        set_history_key(connection)
        other = connection.get_new_connection(connection.get_connection_params())
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT query FROM pg_stat_activity WHERE pid = %s", [pid])
                [(query,)] = cursor.fetchall()
        finally:
            other.close()
        assert query == "SELECT set_config($1, $2, $3)"

    def test_local_holds_for_the_transaction_alone(self):
        # A connection of its own, in autocommit - the test's own is inside the test's transaction.
        connections.settings["own"] = connections["default"].settings_dict
        own = connections["own"]
        own.connect()
        try:
            with override_isik(DJANGO={"HISTORY": {"DIGEST_KEY": "another"}}):
                with transaction.atomic(using="own"):
                    set_history_key(own, local=True)
                    assert key_set(own) == "another"
                assert key_set(own) == KEY
        finally:
            own.close()
            del connections["own"]
            del connections.settings["own"]

    def test_without_one_configured_nothing_is_set(self):
        with override_isik(DJANGO={"HISTORY": {"DIGEST_KEY": ""}}), transaction.atomic():
            set_history_key(connection, local=True)
            assert key_set() == KEY

    def test_a_connection_to_another_database_isnt_given_it(self, monkeypatch):
        called = []
        monkeypatch.setattr(history_module, "set_history_key", called.append)
        history_module._set_history_key(None, types.SimpleNamespace(vendor="sqlite"))
        history_module._set_history_key(None, connection)
        assert called == [connection]


class TestDeclaring:
    @pytest.mark.parametrize(
        ("options", "name"),
        [
            ({}, "when"),
            ({}, "owner"),
            ({}, "missing"),
            ({"exclude": ["secret"]}, "secret"),
            ({"fields": ["label"]}, "secret"),
        ],
    )
    @isolate_apps("tests.testapp")
    def test_only_a_tracked_text_uuid_or_integer_field_is_hashed(self, options, name):
        class Hashing(models.Model):
            label = models.CharField(max_length=5)
            secret = models.CharField(max_length=5)
            when = models.DateTimeField()
            owner = models.ForeignKey("testapp.EmailUser", on_delete=models.CASCADE)

            class Meta:
                app_label = "testapp"

        with pytest.raises(ImproperlyConfigured) as raised:
            track_history(hashed=[name], **options)(Hashing)
        assert str(raised.value) == (
            f"Hashing's history can't hash '{name}' - hashed= takes tracked text, UUID and integer fields, whose value "
            "reads as the same text in every session."
        )

    @isolate_apps("tests.testapp")
    def test_a_history_without_pgh_obj_has_nothing_to_key_by(self):
        class Unkeyed(models.Model):
            secret = models.CharField(max_length=5)

            class Meta:
                app_label = "testapp"

        with pytest.raises(ImproperlyConfigured) as raised:
            track_events(hashed=["secret"], obj_field=None)(Unkeyed)
        assert str(raised.value) == (
            "Unkeyed's history has no pgh_obj to key a hashed column's digest by - hashed= needs one."
        )

    @isolate_apps("tests.testapp")
    def test_a_tracked_text_uuid_or_integer_field_is(self):
        model_name = f"FreshHashing{uuid.uuid4().hex[:8]}"
        attrs = {
            "label": models.CharField(max_length=5),
            "secret": models.CharField(max_length=5),
            "number": models.IntegerField(),
            "__module__": __name__,
            "Meta": type("Meta", (), {"app_label": "testapp"}),
        }
        tracked = track_history(hashed=["secret", "number"], fields=["secret", "number"])(
            type(model_name, (models.Model,), attrs)
        )
        event_model = event_model_for(tracked)
        assert event_model.pgh_hashed_fields == {"secret", "number"}
        assert isinstance(event_model._meta.get_field("number"), models.TextField)
        assert "digest_hashed_columns" in {trigger.name for trigger in event_model._meta.triggers}

    def test_nothing_hashed_adds_nothing(self):
        assert hashed_columns_trigger(Vault, []) == ({}, None)

    @isolate_apps("tests.testapp")
    def test_each_event_column_is_text_described_as_its_field(self):
        class Described(models.Model):
            secret = models.CharField(
                "the secret", max_length=5, null=True, blank=True, db_column="hidden", help_text="h", db_comment="c"
            )
            number = models.IntegerField()

            class Meta:
                app_label = "testapp"

        attrs, trigger = hashed_columns_trigger(Described, ["secret", "number"])

        def described(field):
            return field.null, field.blank, field.db_column, field.verbose_name, field.help_text, field.db_comment

        assert type(attrs["secret"]) is models.TextField
        assert described(attrs["secret"]) == (True, True, "hidden", "the secret", "h", "c")
        assert described(attrs["number"]) == (False, False, None, "number", "", None)
        assert attrs["pgh_hashed_fields"] == {"secret", "number"}
        assert (trigger.name, trigger.when, trigger.operation) == (
            "digest_hashed_columns",
            pgtrigger.Before,
            pgtrigger.Insert,
        )
        # Postgres reads either case; what the migration records is this one.
        assert trigger.declare == [("_key", "bytea"), ("_inner", "bytea"), ("_outer", "bytea")]
        assert trigger.func.count("END IF;") == 2 + 2

    def test_the_event_column_is_text_documented_as_the_tracked_one(self):
        code = Vault.pgh_event_model._meta.get_field("code")
        assert isinstance(code, models.TextField)
        assert (code.null, code.blank, code.max_length) == (True, True, None)
        assert Vault.pgh_event_model.pgh_hashed_fields == {"code", "pin", "token"}

    def test_a_hashed_history_without_a_key_is_reported(self, settings):
        from django.apps import apps

        configs = [apps.get_app_config("testapp")]
        assert hashed_history_problems(configs) == []
        with override_isik(DJANGO={"HISTORY": {"DIGEST_KEY": ""}}):
            [problem] = hashed_history_problems(configs)
            assert hashed_history_problems([apps.get_app_config("auth")]) == []
        assert problem == (
            "testapp.VaultEvent keeps digests of code, pin, token, and ISIK['DJANGO']['HISTORY']['DIGEST_KEY'] is "
            "unset - every write it records would be refused."
        )
