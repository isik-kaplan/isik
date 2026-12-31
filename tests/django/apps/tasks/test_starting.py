from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from isik.django.apps.tasks.choices import RunState
from isik.django.apps.tasks.declarations import EVERYWHERE, PER_PERSON, adopt_task
from isik.django.apps.tasks.runs import BY_HAND_HEADER, PARTITION_HEADER
from isik.django.apps.tasks.starters import STARTER_HEADER, Starter
from isik.django.apps.tasks.starting import (
    Refused,
    cancel,
    check_download,
    check_see,
    may_do,
    run_again,
    start,
    start_as_system,
    started_by,
)
from isik.django.permissions import all_of, any_of
from tests.django.apps.tasks.conftest import Person
from tests.django.apps.tasks.test_runs import tasks_area
from tests.testapp.declared_tasks import CONFIGURE, EXPORT, SEE


def refusal(call, *args, **kwargs):
    with pytest.raises(Refused) as refused:
        call(*args, **kwargs)
    return str(refused.value), refused.value.code, refused.value.missing


@pytest.fixture
def alice():
    return Person(EXPORT, name="Alice")


class TestStarting:
    def test_writes_its_run_queued_and_sends_it_once_committed(
        self, runs, celery, alice, django_capture_on_commit_callbacks
    ):
        impersonator = Person(name="Bob")
        with tasks_area(PARTITION=lambda: "acme"), django_capture_on_commit_callbacks(execute=True):
            run = start(
                "testapp.export_people", by=alice, kwargs={"columns": ["name"]}, via="app", impersonator=impersonator
            )
            assert celery.sent == []

        assert runs.get() == run
        assert (run.state, run.via, run.partition, run.queued_at is not None) == (RunState.QUEUED, "app", "acme", True)
        assert (run.person_id, run.person_name, run.impersonator_id, run.impersonator_name) == (
            str(alice.pk),
            "Alice",
            str(impersonator.pk),
            "Bob",
        )
        assert run.input == {"columns": ["name"]}
        starter = Starter(
            via="app",
            person_id=str(alice.pk),
            person_name="Alice",
            impersonator_id=str(impersonator.pk),
            impersonator_name="Bob",
        )
        assert celery.sent == [
            (
                "testapp.export_people",
                {
                    "kwargs": {"columns": ["name"]},
                    "task_id": run.task_id,
                    "headers": {STARTER_HEADER: starter.as_header(), PARTITION_HEADER: "acme", BY_HAND_HEADER: True},
                },
            )
        ]

    def test_without_kwargs(self, runs, celery, alice):
        assert start("testapp.tidy", by=alice, via="app").input == {}

    def test_refused_without_its_permission(self, runs, celery):
        assert refusal(start, "testapp.export_people", by=Person(SEE), via="app") == (
            "You may not start testapp.export_people.",
            "start_not_allowed",
            all_of(EXPORT),
        )
        assert not runs.exists()

    def test_any_of_its_permissions(self, runs, celery):
        start("testapp.tidy", by=Person(SEE), via="app")
        assert refusal(start, "testapp.tidy", by=Person(CONFIGURE), via="app")[2] == any_of(EXPORT, SEE)

    def test_nobody_starts_a_task_without_may_start(self, runs, celery):
        assert refusal(start, "testapp.ping", by=Person(superuser=True), via="app") == (
            "You may not start testapp.ping.",
            "start_not_allowed",
            None,
        )

    def test_a_superuser_holds_every_permission(self, runs, celery):
        assert start("testapp.export_people", by=Person(superuser=True), via="app").state == RunState.QUEUED

    def test_refused_for_a_task_nobody_declared(self, runs, celery, alice):
        assert refusal(start, "testapp.nothing", by=alice, via="app")[:2] == (
            "No task called testapp.nothing is declared.",
            "task_unknown",
        )
        assert refusal(start_as_system, "testapp.nothing")[1] == "task_unknown"

    def test_may_start_if_asked_after_its_permission_of_a_superuser_too(self, registry, runs, celery):
        asked = []

        def only_small(user, kwargs):
            asked.append((user.name, kwargs))
            return kwargs.get("size", 0) < 10

        adopt_task("testapp.sized", title="Sized", secret=[], may_start=EXPORT, may_start_if=only_small)
        admin = Person(superuser=True, name="Admin")

        start("testapp.sized", by=admin, kwargs={"size": 1}, via="app")
        assert refusal(start, "testapp.sized", by=admin, kwargs={"size": 10}, via="app") == (
            "testapp.sized can't be started with this now.",
            "start_refused",
            None,
        )
        refusal(start, "testapp.sized", by=Person(), kwargs={"size": 1}, via="app")
        assert asked == [("Admin", {"size": 1}), ("Admin", {"size": 10})]

    def test_one_at_a_time_of_a_superuser_too(self, runs, celery):
        admin = Person(superuser=True)
        first = start("testapp.export_people", by=admin, via="app")

        assert refusal(start, "testapp.export_people", by=admin, via="app") == (
            "A run of testapp.export_people is under way.",
            "task_running",
            None,
        )
        runs.filter(pk=first.pk).update(state=RunState.SUCCEEDED, finished_at=timezone.now())
        start("testapp.export_people", by=admin, via="app")

    def test_as_the_system_holds_no_rule(self, runs, celery):
        start_as_system("testapp.export_people", kwargs={"columns": []})
        run = start_as_system("testapp.ping", via="command")

        assert (run.via, run.person_id, runs.count()) == ("command", None, 2)
        assert start_as_system("testapp.tidy").via == "code"


class TestCancelling:
    def test_a_queued_run_ends_now_and_is_revoked(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")

        cancelled = cancel(run, alice)

        assert (cancelled.state, cancelled.finished_at is not None, cancelled.cancel_asked_at is not None) == (
            RunState.CANCELLED,
            True,
            True,
        )
        assert celery.revoked == [run.task_id]

    def test_a_running_one_is_asked_to_stop(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")
        runs.filter(pk=run.pk).update(state=RunState.RUNNING)

        cancelled = cancel(run, Person(SEE))

        assert (cancelled.state, cancelled.cancel_asked_at is not None, celery.revoked) == (RunState.RUNNING, True, [])

    def test_refused_to_another_without_may_cancel(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")

        assert refusal(cancel, run, Person(EXPORT)) == (
            "You may not cancel this run.",
            "cancel_not_allowed",
            all_of(SEE),
        )

    def test_a_finished_run(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")
        runs.filter(pk=run.pk).update(state=RunState.SUCCEEDED, finished_at=timezone.now())
        run.refresh_from_db()

        assert refusal(cancel, run, alice)[:2] == ("The run is finished.", "run_finished")

    def test_a_run_of_a_task_no_longer_declared_by_its_starter_alone(self, registry, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")
        del registry["testapp.export_people"]

        assert refusal(cancel, run, Person(SEE))[1] == "cancel_not_allowed"
        assert cancel(run, alice).state == RunState.CANCELLED


class TestRunningAgain:
    def test_its_input_by_whoever_asks(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, kwargs={"found": 3}, via="app")

        again = run_again(run, Person(SEE, name="Bob"), via="api")

        assert (again.input, again.person_name, again.via, again.task_id != run.task_id) == (
            {"found": 3},
            "Bob",
            "api",
            True,
        )

    def test_refused_where_its_input_is_hidden(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, kwargs={"columns": [], "token": "s"}, via="app")

        assert refusal(run_again, run, alice, via="app")[:2] == (
            "This run's input is hidden, so it can't be run again.",
            "input_hidden",
        )
        runs.filter(pk=run.pk).update(input=None, input_hidden=True)
        run.refresh_from_db()
        assert refusal(run_again, run, alice, via="app")[1] == "input_hidden"

    def test_refused_to_who_may_not_start_it(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, kwargs={"columns": []}, via="app")

        assert refusal(run_again, run, Person(SEE), via="app")[1] == "start_not_allowed"

    def test_a_run_without_input(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        runs.filter(pk=run.pk).update(input=None)
        run.refresh_from_db()

        assert run_again(run, alice, via="app").input == {}

    def test_asked_of_may_start_if_with_its_input(self, registry, runs, celery):
        asked = []
        adopt_task(
            "testapp.sized",
            title="Sized",
            secret=[],
            may_start=EXPORT,
            may_start_if=lambda user, kwargs: asked.append(kwargs) or True,
        )
        alice = Person(EXPORT)
        run = start("testapp.sized", by=alice, kwargs={"size": 1}, via="app")
        asked.clear()

        run_again(run, alice, via="app")
        runs.filter(pk=run.pk).update(input=None)
        run.refresh_from_db()
        run_again(run, alice, via="app")

        assert asked == [{"size": 1}, {"size": 1}, {}, {}]


class TestSeeing:
    def test_its_starter_and_who_holds_may_see(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")

        check_see(run, alice)
        check_see(run, Person(SEE))
        assert refusal(check_see, run, Person(EXPORT)) == ("You may not see this run.", "run_not_visible", all_of(SEE))

    def test_nobody_else_where_nothing_lets_them(self, runs, celery):
        run = start_as_system("testapp.ping")

        assert refusal(check_see, run, Person(superuser=True))[1:] == ("run_not_visible", None)

    def test_started_by(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")

        assert (
            started_by(run, alice),
            started_by(run, Person()),
            started_by(start_as_system("testapp.ping"), alice),
        ) == (
            True,
            False,
            False,
        )


class TestDownloading:
    def with_file(self, run):
        from django.core.files.base import ContentFile

        run.file.save("people.csv", ContentFile(b"x"), save=True)
        return run

    def test_its_starter_alone_by_default(self, runs, celery, alice):
        run = self.with_file(start("testapp.export_people", by=alice, via="app"))

        check_download(run, alice)
        assert refusal(check_download, run, Person(superuser=True)) == (
            "Only who started it downloads its file.",
            "download_not_allowed",
            None,
        )

    def test_who_holds_may_download(self, registry, runs, celery, alice):
        adopt_task("testapp.shared", title="Shared", secret=[], may_start=EXPORT, files=True, may_download=SEE)
        run = self.with_file(start("testapp.shared", by=alice, via="app"))

        check_download(run, Person(SEE))
        assert refusal(check_download, run, Person(EXPORT)) == (
            "You may not download this run's file.",
            "download_not_allowed",
            all_of(SEE),
        )

    def test_a_task_no_longer_declared_by_its_starter_alone(self, registry, runs, celery, alice):
        run = self.with_file(start("testapp.export_people", by=alice, via="app"))
        del registry["testapp.export_people"]

        check_download(run, alice)
        assert refusal(check_download, run, Person(SEE))[1] == "download_not_allowed"

    def test_a_run_without_a_file(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")

        assert refusal(check_download, run, alice)[:2] == ("This run keeps no file.", "no_file")


class TestOneAtATimeChoices:
    def test_per_person(self, registry, runs, celery):
        adopt_task("testapp.mine", title="Mine", secret=[], may_start=EXPORT, one_at_a_time=PER_PERSON)
        alice, bob = Person(EXPORT), Person(EXPORT)
        start("testapp.mine", by=alice, via="app")

        start("testapp.mine", by=bob, via="app")
        assert refusal(start, "testapp.mine", by=alice, via="app")[1] == "task_running"

    def test_per_input(self, registry, runs, celery):
        adopt_task("testapp.each", title="Each", secret=[], may_start=EXPORT, one_at_a_time=("team", "kind"))
        alice = Person(EXPORT)
        start("testapp.each", by=alice, kwargs={"team": 1, "kind": "a"}, via="app")

        start("testapp.each", by=alice, kwargs={"team": 2, "kind": "a"}, via="app")
        start("testapp.each", by=alice, kwargs={"team": 1}, via="app")
        assert refusal(start, "testapp.each", by=Person(EXPORT), kwargs={"team": 1, "kind": "a"}, via="app")[1] == (
            "task_running"
        )

    def test_everywhere(self, registry, runs, celery):
        adopt_task("testapp.one", title="One", secret=[], may_start=EXPORT, one_at_a_time=EVERYWHERE)
        start("testapp.one", by=Person(EXPORT), via="app")

        assert refusal(start, "testapp.one", by=Person(EXPORT), via="app")[1] == "task_running"


class TestAStartsFilePeriod:
    def test_kept_on_the_run(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app", keep_files_for=timedelta(days=2))

        assert (run.keep_file_for, run.keep_file_forever) == (timedelta(days=2), False)

    def test_forever_where_the_bounds_allow_it(self, registry, runs, celery, alice):
        adopt_task("testapp.open_files", title="Open", secret=[], may_start=EXPORT, files=True)

        run = start("testapp.open_files", by=alice, via="app", keep_files_for=None)
        assert (run.keep_file_for, run.keep_file_forever) == (None, True)
        assert refusal(start, "testapp.export_people", by=alice, via="app", keep_files_for=None)[:2] == (
            "testapp.export_people doesn't keep a file that long, or that short.",
            "keep_files_for_refused",
        )

    def test_refused_for_a_task_keeping_no_file(self, runs, celery, alice):
        assert refusal(start, "testapp.tidy", by=alice, via="app", keep_files_for=timedelta(days=1))[:2] == (
            "testapp.tidy keeps no file.",
            "keeps_no_file",
        )

    def test_unset_its_tasks(self, runs, celery, alice):
        run = start("testapp.export_people", by=alice, via="app")
        assert (run.keep_file_for, run.keep_file_forever) == (None, False)


class TestTheProjectsMay:
    def test_lets_others_see_and_cancel(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        other = Person(CONFIGURE)

        assert refusal(check_see, run, other)[1] == "run_not_visible"
        with tasks_area(MAY_SEE=CONFIGURE, MAY_CANCEL=CONFIGURE):
            check_see(run, other)
            assert cancel(run, other).state == RunState.CANCELLED


class TestTheProjectsMayCancelIf:
    def test_is_asked_of_the_run_and_the_person(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        asked = []

        def allows(given, user):
            asked.append((given, user))
            return given.partition != "console"

        with tasks_area(MAY_CANCEL_IF=allows):
            runs.filter(pk=run.pk).update(partition="console")
            run.refresh_from_db()
            assert refusal(cancel, run, alice) == ("This run can't be cancelled by you.", "cancel_refused", None)
            assert may_do(run, alice) == ["run_again"]
            assert asked[0] == (run, alice)
            runs.filter(pk=run.pk).update(partition="acme")
            run.refresh_from_db()
            assert cancel(run, alice).state == RunState.CANCELLED

    def test_isnt_asked_of_who_may_not_cancel(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")

        with tasks_area(MAY_CANCEL_IF="tests.django.apps.tasks.test_starting.never"):
            assert refusal(cancel, run, Person())[1] == "cancel_not_allowed"
            assert refusal(cancel, run, alice)[1] == "cancel_refused"


def never(run, user):
    return False


class TestMayDo:
    def test_what_each_check_allows(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, kwargs={"found": 1}, via="app")

        assert may_do(run, alice) == ["cancel", "run_again"]
        assert may_do(run, Person()) == []
        run.file.save("x.csv", ContentFile(b"x"), save=True)
        runs.filter(pk=run.pk).update(state=RunState.SUCCEEDED, finished_at=timezone.now())
        run.refresh_from_db()
        assert may_do(run, alice) == ["run_again", "download"]

    def test_that_run_alone(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        other = start("testapp.tidy", by=alice, via="app")

        cancel(run, alice)

        other.refresh_from_db()
        assert (other.state, other.cancel_asked_at) == (RunState.QUEUED, None)

    def test_a_stale_run_finished_meanwhile_isnt_cancelled(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        runs.filter(pk=run.pk).update(state=RunState.SUCCEEDED, finished_at=timezone.now())

        assert refusal(cancel, run, alice)[:2] == ("The run is finished.", "run_finished")


class TestImpersonating:
    def test_running_again_names_who_really_did(self, runs, celery, alice):
        run = start("testapp.tidy", by=alice, via="app")
        staff = Person(name="Staff")

        again = run_again(run, alice, via="app", impersonator=staff)

        assert (again.person_name, again.impersonator_name) == ("Alice", "Staff")
