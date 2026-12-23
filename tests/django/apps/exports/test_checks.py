"""isik.E036 - an export that can't be written, or would leave a person's data out or a secret in."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group

from isik.django.apps.exports import checks
from isik.django.apps.exports.checks import export_problems, exports_can_work, setting_problems
from isik.django.apps.exports.registry import exported
from isik.django.conf import isik_areas


AREA = "ISIK['DJANGO']['EXPORTS']"
SET = {
    "MODEL": "testapp.DataExport",
    "STORAGE": "exports",
    "EVERY": timedelta(days=1),
    "KEEP_FOR": timedelta(days=7),
    "EXPORTED": "tests.testapp.exported",
}


def exports_setting(settings, **given):
    isik_areas(settings).EXPORTS = {**SET, **given}


def test_each_problem_an_error(registered):
    from django.core.checks import Error

    del registered["testapp.Parcel"]

    assert exports_can_work(None) == [
        Error(problem, hint="See isik.django.apps.exports.", id="isik.E036") for problem in export_problems()
    ]
    assert len(exports_can_work(None)) == 1


def test_a_setting_that_isnt_a_dict(settings):
    from isik.django.apps.exports import conf

    isik_areas(settings).EXPORTS = ["MODEL"]

    assert conf.configured() == {}


def test_none_as_the_test_project_sets_it():
    assert export_problems() == []
    assert exports_can_work(None) == []


class TestTheSetting:
    def test_keys_it_doesnt_know(self, settings):
        exports_setting(settings, EVERYTHING=1, ALL=2)

        assert setting_problems() == [f"{AREA} has keys it doesn't know: ALL, EVERYTHING."]

    def test_required_keys_missing(self, settings):
        isik_areas(settings).EXPORTS = {"MODEL": "testapp.DataExport", "EVERY": None}

        assert setting_problems() == [f"{AREA} is missing STORAGE, EVERY, KEEP_FOR."]

    def test_a_model_that_isnt_an_export(self, settings, monkeypatch):
        monkeypatch.setattr(checks, "get_export_model", lambda: Group)

        assert setting_problems() == ["auth.Group isn't an AbstractDataExport."]

    def test_no_model_yet(self, monkeypatch):
        monkeypatch.setattr(checks, "get_export_model", lambda: None)

        assert setting_problems() == []

    def test_a_storage_that_isnt_one(self, settings):
        exports_setting(settings, STORAGE="vault")

        assert setting_problems() == [f"{AREA}['STORAGE'] names 'vault', which isn't in STORAGES."]

    @pytest.mark.parametrize(
        "given", [timedelta(0), lambda: "anything", "tests.django.apps.exports.test_exporting.two_hours"]
    )
    def test_periods(self, settings, given):
        exports_setting(settings, GIVE_UP_AFTER=given)

        assert setting_problems() == []

    @pytest.mark.parametrize("given", [timedelta(seconds=-1), 7])
    def test_a_period_that_isnt_one(self, settings, given):
        exports_setting(settings, KEEP_FOR=given)

        assert setting_problems() == [
            f"{AREA}['KEEP_FOR'] is a timedelta of none or more - or a callable answering one, or its dotted path."
        ]

    def test_a_period_that_cant_be_imported(self, settings):
        exports_setting(settings, EVERY="tests.nowhere.every")

        (problem,) = setting_problems()
        assert problem.startswith(f"{AREA}['EVERY'] can't be imported: ")

    @pytest.mark.parametrize("given", ["tests.nowhere.Backend", "builtins.len"])
    def test_a_backend_that_cant_be_made(self, settings, given):
        exports_setting(settings, BACKEND=given)

        (problem,) = setting_problems()
        assert problem.startswith(f"{AREA}['BACKEND'] can't be made: ")

    def test_a_backend_that_writes_nothing(self, settings):
        exports_setting(settings, BACKEND="builtins.object")

        assert setting_problems() == [f"{AREA}['BACKEND'] has no write(export, out)."]

    def test_secret_fields_that_cant_be_imported(self, settings):
        exports_setting(settings, SECRET_FIELDS=["tests.nowhere.Field"])

        (problem,) = setting_problems()
        assert problem.startswith(f"{AREA}['SECRET_FIELDS'] can't be imported: ")


class TestTheRegistry:
    def test_the_user_model_unregistered(self, registered):
        del registered["testapp.EmailUser"]

        assert export_problems() == [
            "testapp.EmailUser isn't registered - register it with exported(testapp.EmailUser).",
            "testapp.EmailUser keys to the user model (manager) and isn't registered - a person's rows there would be "
            "left out of their export. Register it with exported(), or exported(testapp.EmailUser, nothing=True).",
        ]

    def test_a_model_keyed_to_a_person_unregistered(self, registered):
        del registered["testapp.Parcel"]

        assert export_problems() == [
            "testapp.Parcel keys to the user model (sender, recipient) and isn't registered - a person's rows there "
            "would be left out of their export. Register it with exported(), or exported(testapp.Parcel, nothing=True)."
        ]

    def test_a_model_that_isnt_one(self, registered):
        exported("testapp.Nowhere", nothing=True)

        assert export_problems() == ["App 'testapp' doesn't have a 'Nowhere' model."]

    def test_a_lookup_that_cant_be_made(self, registered):
        exported("testapp.Parcel")

        assert export_problems() == ["testapp.Parcel has 2 keys to the user model - name the person's with via=."]

    def test_fields_it_doesnt_have(self, registered):
        exported("testapp.Upload", fields=["owner", "colour"], secret=["shape"])

        assert export_problems() == [
            "testapp.Upload has no field colour, which its exported() names.",
            "testapp.Upload has no field shape, which its exported() names.",
        ]

    def test_a_secret_unnamed(self, registered):
        exported("testapp.Upload")

        assert export_problems() == [
            "testapp.Upload.api_password holds a secret - name it in exported()'s secret= to leave it out, or in "
            "fields= to export it."
        ]

    @pytest.mark.parametrize("fields", [["api_password"], ["id"]])
    def test_a_secret_kept_or_left_out_by_fields(self, registered, fields):
        exported("testapp.Upload", fields=fields)

        assert export_problems() == []

    def test_a_field_of_a_secret_class(self, settings, registered):
        exports_setting(settings, SECRET_FIELDS=["django.db.models.EmailField"])

        assert export_problems() == [
            "testapp.EmailUser.email holds a secret - name it in exported()'s secret= to leave it out, or in fields= "
            "to export it."
        ]

    def test_serialized_or_holding_nothing_unchecked(self, registered):
        exported("testapp.Upload", serialize=dict)
        exported("testapp.Parcel", nothing=True)

        assert export_problems() == []
