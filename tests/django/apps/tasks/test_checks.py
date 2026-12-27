from django.core.checks import Error

from isik.django.apps.tasks.checks import task_problems, tasks_can_work
from isik.django.apps.tasks.declarations import adopt_task
from isik.django.conf import override_isik
from tests.testapp.models import Widget


AREA = {"TASK_MODEL": "testapp.Task", "RUN_MODEL": "testapp.TaskRun", "UNDECLARED": "never", "STORAGE": "task_files"}


def problems(**area):
    # The area as given, whole - override_isik would lay it over the test settings'.
    with override_isik(DJANGO={"TASKS": None}), override_isik(DJANGO={"TASKS": area}):
        return task_problems()


class TestTheTasksApp:
    def test_works_as_set(self):
        assert task_problems() == []
        assert problems(**AREA) == []

    def test_keys_it_doesnt_know(self):
        assert problems(**AREA, LATER=1, EARLIER=2) == [
            "ISIK['DJANGO']['TASKS'] has keys it doesn't know: EARLIER, LATER."
        ]

    def test_what_it_needs(self):
        assert problems(STORAGE="task_files", TASK_MODEL="testapp.Task") == [
            "ISIK['DJANGO']['TASKS'] is missing RUN_MODEL, UNDECLARED."
        ]

    def test_models_of_the_wrong_base(self, monkeypatch):
        monkeypatch.setattr("isik.django.apps.tasks.checks.get_task_model", lambda: Widget)
        monkeypatch.setattr("isik.django.apps.tasks.checks.get_run_model", lambda: Widget)

        assert task_problems() == ["testapp.Widget isn't an AbstractTask.", "testapp.Widget isn't an AbstractTaskRun."]

    def test_no_models_yet(self, monkeypatch):
        monkeypatch.setattr("isik.django.apps.tasks.checks.get_task_model", lambda: None)
        monkeypatch.setattr("isik.django.apps.tasks.checks.get_run_model", lambda: None)

        assert task_problems() == []

    def test_undeclared_not_a_log(self):
        assert problems(**{**AREA, "UNDECLARED": "sometimes"}) == [
            "ISIK['DJANGO']['TASKS']['UNDECLARED'] is 'sometimes', not a Log."
        ]

    def test_a_storage_not_in_storages(self):
        assert problems(**{**AREA, "STORAGE": "elsewhere"}) == [
            "ISIK['DJANGO']['TASKS']['STORAGE'] names 'elsewhere', which isn't in STORAGES."
        ]

    def test_files_kept_with_no_storage(self):
        area = {key: value for key, value in AREA.items() if key != "STORAGE"}
        assert problems(**area) == [
            "testapp.export_people keep files, and ISIK['DJANGO']['TASKS'] names no STORAGE for them."
        ]

    def test_every_task_keeping_files_named(self, registry):
        adopt_task("testapp.more_files", title="More", secret=[], files=True)
        area = {key: value for key, value in AREA.items() if key != "STORAGE"}
        assert problems(**area) == [
            "testapp.export_people, testapp.more_files keep files, "
            "and ISIK['DJANGO']['TASKS'] names no STORAGE for them."
        ]

    def test_no_area_at_all(self, registry):
        registry.clear()
        with override_isik(DJANGO={"TASKS": None}):
            assert task_problems() == ["ISIK['DJANGO']['TASKS'] is missing TASK_MODEL, RUN_MODEL, UNDECLARED."]


class TestTheCheck:
    def test_an_error_each(self):
        with override_isik(DJANGO={"TASKS": {**AREA, "LATER": 1}}):
            assert tasks_can_work(None) == [
                Error(
                    "ISIK['DJANGO']['TASKS'] has keys it doesn't know: LATER.",
                    hint="See isik.django.apps.tasks.",
                    id="isik.E038",
                )
            ]
