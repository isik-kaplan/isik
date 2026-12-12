from contextlib import nullcontext

import pytest
from django.apps import apps as installed
from django.core.exceptions import ImproperlyConfigured
from django.db.models.signals import post_migrate

from isik.django.apps.common.checks import Check, CheckOption
from isik.django.apps.permissions import apps, checks, conf, rows
from isik.django.apps.permissions.apps import PermissionsConfig, write_after_migrating
from isik.django.conf import isik_areas
from tests.django.apps.permissions.declared import Permission as Declared
from tests.django.apps.permissions.declared import deleting


DECLARED = "tests.django.apps.permissions.declared.Permission"


class TestTheSettings:
    def test_unset_name_nothing(self):
        assert (conf.setting("DECLARATIONS"), conf.setting("DELETING_STALE")) == (None, None)

    def test_a_dotted_path_is_imported(self, settings):
        isik_areas(settings).PERMISSIONS = {"DELETING_STALE": "tests.django.apps.permissions.declared.deleting"}

        assert conf.setting("DELETING_STALE") is deleting

    def test_the_vocabulary_of_the_declarations_named(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": DECLARED}

        assert tuple(conf.vocabulary().by_name.values()) == Declared.declared()
        assert conf.vocabulary() is conf.vocabulary()

    def test_the_vocabulary_of_a_class_given_itself(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": Declared}

        assert tuple(conf.vocabulary().by_name.values()) == Declared.declared()

    def test_no_vocabulary_with_nothing_named(self):
        with pytest.raises(
            ImproperlyConfigured,
            match=(
                r"^ISIK\['DJANGO'\]\['PERMISSIONS'\]\['DECLARATIONS'\] names no PermissionDeclarations class - "
                r"name the project's\.$"
            ),
        ):
            conf.vocabulary()

    @pytest.mark.parametrize(
        "named",
        [
            "tests.django.apps.permissions.declared.NOT_DECLARATIONS",
            "tests.django.apps.permissions.declared.PermissionDeclaration",
        ],
    )
    def test_no_vocabulary_of_anything_else(self, settings, named):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": named}

        with pytest.raises(
            ImproperlyConfigured,
            match=r"^ISIK\['DJANGO'\]\['PERMISSIONS'\]\['DECLARATIONS'\] is .+, not a PermissionDeclarations class\.$",
        ):
            conf.vocabulary()


class TestTheCheck:
    def problems(self):
        return checks.setting_problems()

    def test_passes_declarations_that_can_be_a_vocabulary(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": DECLARED}

        assert self.problems() == []
        assert checks.permissions_can_work(None) == []

    def test_refuses_keys_it_doesnt_know(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": DECLARED, "B": 1, "A": 2}

        assert self.problems() == ["ISIK['DJANGO']['PERMISSIONS'] has keys it doesn't know: A, B."]

    def test_refuses_a_path_that_cant_be_imported(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": DECLARED, "DELETING_STALE": "nowhere.at_all"}

        (problem,) = self.problems()
        assert problem.startswith("ISIK['DJANGO']['PERMISSIONS']['DELETING_STALE'] can't be imported - ")

    def test_refuses_declarations_that_cant_be_imported(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": "nowhere.at_all"}

        assert self.problems() == [
            "ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] can't be imported - No module named 'nowhere'."
        ]

    def test_refuses_declarations_that_cant_be_a_vocabulary(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": "tests.django.apps.permissions.declared.Broken"}

        assert self.problems() == ["a:a:a requires b:b:b, which isn't declared."]

    def test_refuses_naming_nothing(self):
        assert self.problems() == [
            "ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] names no PermissionDeclarations class - name the project's."
        ]

    def test_as_isik_e034(self, settings):
        (error,) = checks.permissions_can_work(None)

        assert (error.msg, error.id, error.hint) == (
            "ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS'] names no PermissionDeclarations class - name the project's.",
            "isik.E034",
            "See isik.django.apps.permissions.",
        )

    def test_can_be_turned_off(self, settings):
        isik_areas(settings).CHECKS = {Check.PERMISSIONS: {CheckOption.ENABLED: False}}

        assert checks.permissions_can_work(None) == []


class TestTheApp:
    def test_is_isik_permissions(self):
        config = PermissionsConfig("isik.django.apps.permissions", apps)

        assert (config.label, str(config.verbose_name)) == ("isik_permissions", "Permissions")

    def test_ready_stops_djangos_own_and_writes_after_migrating(self, monkeypatch):
        stopped = []
        monkeypatch.setattr(rows, "disconnect_default_permissions", lambda: stopped.append(True))
        config = PermissionsConfig("isik.django.apps.permissions", apps)
        try:
            config.ready()

            (receiver,) = [entry for entry in post_migrate.receivers if entry[0][0] == "isik_permissions_write"]
            assert stopped == [True]
            assert receiver[0][1] == id(config)
        finally:
            post_migrate.disconnect(sender=config, dispatch_uid="isik_permissions_write")

    def test_writes_the_declared_after_migrating(self, settings, monkeypatch):
        written = []
        monkeypatch.setattr(rows, "sync_permissions", lambda *args, **kwargs: written.append((args, kwargs)))
        isik_areas(settings).PERMISSIONS = {
            "DECLARATIONS": DECLARED,
            "DELETING_STALE": "tests.django.apps.permissions.declared.deleting",
        }

        write_after_migrating(sender=None, using="other")

        ((args, kwargs),) = written
        assert tuple(args[0]) == Declared.declared()
        assert kwargs == {"ignore": deleting, "using": "other"}

    def test_ignores_nothing_unless_told(self, settings, monkeypatch):
        written = []
        monkeypatch.setattr(rows, "sync_permissions", lambda *args, **kwargs: written.append(kwargs["ignore"]))
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": DECLARED}

        write_after_migrating(sender=None, using="default")

        assert written == [nullcontext]


def test_not_installed_in_the_test_project():
    # Django's own permissions are what the rest of the suite asks about.
    assert not installed.is_installed("isik.django.apps.permissions")
