from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from kombu.utils.json import dumps

from isik.django.apps.tasks import declarations
from isik.django.apps.tasks.choices import Log
from isik.django.apps.tasks.declarations import (
    EVERYWHERE,
    HIDDEN,
    NOTHING_DONE,
    PER_PERSON,
    STARTER_ONLY,
    Bounds,
    adopt_task,
    declaration_of,
    declare_task,
    import_declarations_module,
    json_safe,
    may,
)
from isik.django.conf import override_isik
from isik.django.permissions import all_of, any_of
from tests.testapp import declared_tasks


DAY = timedelta(days=1)


def nothing():
    return None


class TestDeclaring:
    def test_a_declared_task_is_a_celery_task_by_its_name(self, registry):
        @declare_task("testapp.made", title="Made", secret=[], celery={"max_retries": 7})
        def made():
            return 1

        assert (made.name, made.max_retries, made()) == ("testapp.made", 7, 1)
        assert declaration_of("testapp.made").adopted is False

    def test_its_declaration_holds_what_it_was_given(self, registry):
        declare_task(
            "testapp.made",
            title="Made",
            description="Makes.",
            secret=("token",),
            may_start="a:b:c",
            may_see=["a:b:c", "d:e:f"],
            may_cancel=any_of("a:b:c", "d:e:f"),
            may_download="g:h:i",
            may_configure="j:k:l",
            keep_runs_for=DAY,
            keep_runs_for_bounds=(DAY, None),
        )(nothing)

        made = declaration_of("testapp.made")
        assert (made.title, made.description, made.secret) == ("Made", "Makes.", ("token",))
        assert (made.may_start, made.may_see) == (all_of("a:b:c"), all_of("a:b:c", "d:e:f"))
        assert (made.may_cancel, made.may_download, made.may_configure) == (
            any_of("a:b:c", "d:e:f"),
            all_of("g:h:i"),
            all_of("j:k:l"),
        )
        assert made.keep_runs_for_bounds == Bounds(DAY, None)

    def test_its_defaults(self, registry):
        declare_task("testapp.made", title="Made", secret=[])(nothing)

        made = declaration_of("testapp.made")
        assert (made.may_start, made.may_see, made.may_cancel, made.may_configure) == (None, None, None, None)
        assert (made.may_download, made.log, made.locked, made.files) == (STARTER_ONLY, Log.ALWAYS, False, False)
        assert made.log_choices == (Log.ALWAYS, Log.WHEN_USEFUL, Log.FAILURES)
        assert (made.keep_runs_for, made.keep_files_for, made.keep_run_forever) == (None, None, False)
        assert (made.description, made.one_at_a_time, made.on_done, made.on_failed) == ("", None, None, None)

    @pytest.mark.parametrize("option", [{"files": True}, {"may_start": "a:b:c"}])
    def test_a_run_to_be_found_again_offers_no_failures_only(self, registry, option):
        assert adopt_task("testapp.made", title="Made", secret=[], **option).log_choices == (
            Log.ALWAYS,
            Log.WHEN_USEFUL,
        )

    def test_failures_only_is_no_choice_beside_files(self, registry):
        with pytest.raises(ImproperlyConfigured, match=r"^testapp\.made keeps failures runs"):
            adopt_task("testapp.made", title="Made", secret=[], files=True, log_choices=(Log.ALWAYS, Log.FAILURES))

    def test_adopting_a_librarys(self, registry):
        adopted = adopt_task("library.send", title="Send", secret=["key"], log=Log.FAILURES)

        assert declaration_of("library.send") is adopted
        assert (adopted.adopted, adopted.secret, adopted.log) == (True, ("key",), Log.FAILURES)

    def test_a_name_declared_twice_is_refused(self, registry):
        with pytest.raises(ImproperlyConfigured, match=r"^A task called testapp\.tidy is declared already\.$"):
            adopt_task("testapp.tidy", title="Tidy", secret=[])

    def test_secret_is_required(self, registry):
        with pytest.raises(ImproperlyConfigured, match=r"^testapp\.made declares no secret= - name the arguments"):
            adopt_task("testapp.made", title="Made", secret=None)
        assert "testapp.made" not in registry

    @pytest.mark.parametrize("log", [Log.NEVER, Log.FAILURES])
    @pytest.mark.parametrize("option", [{"files": True}, {"may_start": "a:b:c"}])
    def test_a_log_keeping_few_runs_refuses_files_and_starting(self, registry, log, option):
        with pytest.raises(ImproperlyConfigured, match=rf"^testapp\.made keeps {log} runs, so it can't take files="):
            adopt_task("testapp.made", title="Made", secret=[], log=log, **option)

    def test_staff_never_choose_never(self, registry):
        with pytest.raises(ImproperlyConfigured, match=r"^testapp\.made lets staff choose Log\.NEVER"):
            adopt_task("testapp.made", title="Made", secret=[], log_choices=(Log.ALWAYS, Log.NEVER))

    @pytest.mark.parametrize("period", ["keep_runs_for", "keep_files_for"])
    def test_a_period_outside_its_own_bounds_is_refused(self, registry, period):
        with pytest.raises(ImproperlyConfigured, match=rf"^testapp\.made's {period} is outside its own bounds\.$"):
            adopt_task("testapp.made", title="Made", secret=[], **{period: DAY, f"{period}_bounds": (2 * DAY, None)})

    def test_forever_is_outside_a_most(self, registry):
        with pytest.raises(ImproperlyConfigured, match="outside its own bounds"):
            adopt_task("testapp.made", title="Made", secret=[], keep_runs_for_bounds=Bounds(most=DAY))

    def test_the_project_declares_its_own_in_its_declarations_module(self):
        assert declaration_of("testapp.export_people").title == "Export people"
        assert declaration_of("isik.tasks.clean_up").adopted is True


class TestOneAtATime:
    @pytest.mark.parametrize("rule", [EVERYWHERE, PER_PERSON, None])
    def test_its_choices(self, registry, rule):
        assert adopt_task("testapp.one", title="One", secret=[], one_at_a_time=rule).one_at_a_time is rule

    def test_per_input_by_argument_names(self, registry):
        assert adopt_task("testapp.one", title="One", secret=[], one_at_a_time=["a", "b"]).one_at_a_time == ("a", "b")

    @pytest.mark.parametrize("rule", [True, [], ["a", 1], "a"])
    def test_anything_else(self, registry, rule):
        with pytest.raises(ImproperlyConfigured, match=r"^testapp\.one's one_at_a_time is EVERYWHERE, PER_PERSON or"):
            adopt_task("testapp.one", title="One", secret=[], one_at_a_time=rule)

    def test_reads_as_its_name(self):
        assert (repr(EVERYWHERE), repr(PER_PERSON)) == ("EVERYWHERE", "PER_PERSON")


class TestMay:
    def test_the_declarations_own(self):
        assert may("testapp.export_people", "may_see") == all_of(declared_tasks.SEE)

    def test_else_the_projects(self):
        with override_isik(DJANGO={"TASKS": {"MAY_SEE": ["x:y:z"], "MAY_CANCEL": "c:a:n", "MAY_CONFIGURE": "c:o:n"}}):
            assert may("testapp.tidy", "may_see") == all_of("x:y:z")
            assert may("testapp.tidy", "may_cancel") == all_of("c:a:n")
            assert may("testapp.tidy", "may_configure") == all_of("c:o:n")
            assert may("library.task", "may_see") == all_of("x:y:z")
            assert may("library.task", "may_configure") is None

    def test_else_nobody(self):
        assert may("testapp.tidy", "may_see") is None


class TestBounds:
    @pytest.mark.parametrize(
        ("bounds", "value", "holds"),
        [
            (Bounds(), None, True),
            (Bounds(), DAY, True),
            (Bounds(DAY, 3 * DAY), DAY, True),
            (Bounds(DAY, 3 * DAY), 3 * DAY, True),
            (Bounds(DAY, 3 * DAY), DAY / 2, False),
            (Bounds(DAY, 3 * DAY), 4 * DAY, False),
            (Bounds(DAY, 3 * DAY), None, False),
            (Bounds(least=DAY), None, True),
            (Bounds(most=DAY), DAY / 2, True),
        ],
    )
    def test_holds(self, bounds, value, holds):
        assert bounds.holds(value) is holds


class TestHiddenInput:
    def test_each_argument_by_name_the_secret_hidden(self):
        export = declaration_of("testapp.export_people")
        task = declared_tasks.export_people

        assert export.hidden_input(task, (["name"],), {"token": "s3cret"}) == {"columns": ["name"], "token": HIDDEN}

    def test_arguments_its_signature_doesnt_take_are_kept_by_place(self):
        tidy = declaration_of("testapp.tidy")

        assert tidy.hidden_input(declared_tasks.tidy, (1, 2), {"other": 3}) == {"0": 1, "1": 2, "other": 3}


class TestArguments:
    def test_through_args_and_kwargs_by_name(self):
        from isik.django.apps.tasks.declarations import arguments

        def run(first, *rest, token=None, **more):
            return None

        task = type("Task", (), {"run": staticmethod(run)})
        assert arguments(task, (1, 2, 3), {"token": "t", "extra": 4}) == {
            "first": 1,
            "0": 2,
            "1": 3,
            "token": "t",
            "extra": 4,
        }

    def test_without_a_task_by_place_and_name(self):
        from isik.django.apps.tasks.declarations import arguments

        assert arguments(None, (1,), {"a": 2}) == {"0": 1, "a": 2}

    def test_a_secret_taken_by_kwargs_is_hidden(self, registry):
        loose = adopt_task("testapp.loose_input", title="Loose", secret=["token"])

        def run(**given):
            return None

        task = type("Task", (), {"run": staticmethod(run)})
        assert loose.hidden_input(task, (), {"token": "s", "a": 1}) == {"token": HIDDEN, "a": 1}


class TestJsonSafe:
    def test_json_values_as_they_are_and_the_rest_as_text(self):
        value = {"a": (1, 2.5, None, True), 3: {"b": DAY}, "c": "x"}

        assert json_safe(value) == {"a": [1, 2.5, None, True], "3": {"b": "1 day, 0:00:00"}, "c": "x"}


class TestNothingDone:
    def test_reads_as_its_name(self):
        assert (repr(NOTHING_DONE), repr(STARTER_ONLY)) == ("NOTHING_DONE", "STARTER_ONLY")
        assert (repr(EVERYWHERE), repr(PER_PERSON)) == ("EVERYWHERE", "PER_PERSON")
        assert repr(declarations._Marker("ANY")) == "ANY"

    def test_a_result_backend_stores_nothing_done_as_null(self):
        assert dumps({"result": [NOTHING_DONE]}) == '{"result": [null]}'


class TestImportingTheDeclarations:
    def test_imports_the_module_named(self, monkeypatch):
        imported = []
        monkeypatch.setattr("isik.django.apps.tasks.declarations.import_module", imported.append)

        import_declarations_module()
        with override_isik(DJANGO={"TASKS": {"DECLARATIONS": None}}):
            import_declarations_module()

        assert imported == ["tests.testapp.declared_tasks"]


@pytest.mark.parametrize("found", [0, (0, 0), {"a": 0, "b": 0}, (), {}])
def test_nothing_found_is_nothing_done(found):
    assert declarations.done_or_nothing(found) is declarations.NOTHING_DONE


@pytest.mark.parametrize("found", [1, (0, 1), (1, 0), {"a": 0, "b": 2}])
def test_anything_found_is_what_was_found(found):
    assert declarations.done_or_nothing(found) == found
