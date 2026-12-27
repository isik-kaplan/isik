from datetime import timedelta
from types import SimpleNamespace

import pytest
from celery import shared_task
from django.utils import timezone

from isik.django.apps.accounts.signals import account_deleted
from isik.django.apps.tasks import runs as recording
from isik.django.apps.tasks.choices import Log, RunState
from isik.django.apps.tasks.declarations import HIDDEN, declare_task
from isik.django.apps.tasks.runs import (
    BY_HAND_HEADER,
    PARTITION_HEADER,
    attach_file,
    current_run,
    effective_log,
    effective_period,
    forget_person,
    progress,
    published,
    revoked,
)
from isik.django.apps.tasks.starters import STARTER_HEADER, Starter
from isik.django.conf import override_isik
from tests.testapp import declared_tasks
from tests.testapp.declared_tasks import export_people, ping, quiet, tidy


DAY = timedelta(days=1)
ALICE = Starter(via="app", person_id="1", person_name="Alice", impersonator_id="2", impersonator_name="Bob")


def headers_of(name, task_id="t-1", **more):
    return {"task": name, "id": task_id, **more}


def tasks_area(**keys):
    return override_isik(
        DJANGO={
            "TASKS": {
                "TASK_MODEL": "testapp.Task",
                "RUN_MODEL": "testapp.TaskRun",
                "UNDECLARED": Log.NEVER,
                "STORAGE": "task_files",
                **keys,
            }
        }
    )


def nothing():
    return None


@shared_task(name="testapp.undeclared")
def undeclared(secret):
    return secret


class TestPublished:
    def test_gives_the_message_its_starter_and_partition(self, runs):
        headers = headers_of("testapp.quiet")
        with tasks_area(STARTER=lambda context: ALICE, PARTITION=lambda: "acme"):
            published(headers=headers, body=((), {}, {}))

        assert (headers[STARTER_HEADER], headers[PARTITION_HEADER]) == (ALICE.as_header(), "acme")

    def test_no_partition_without_the_hook(self, runs):
        headers = headers_of("testapp.quiet")
        published(headers=headers, body=((), {}, {}))

        assert headers[PARTITION_HEADER] is None

    def test_keeps_a_partition_given(self, runs):
        headers = headers_of("testapp.quiet", **{PARTITION_HEADER: "given"})
        with tasks_area(PARTITION=lambda: "acme"):
            published(headers=headers, body=((), {}, {}))

        assert headers[PARTITION_HEADER] == "given"

    def test_writes_a_run_of_a_task_keeping_every_run_queued(self, runs, tasks):
        headers = headers_of("testapp.export_people", **{STARTER_HEADER: ALICE.as_header(), "parent_id": "t-0"})
        with tasks_area(PARTITION=lambda: "acme"):
            published(headers=headers, body=((["name"],), {"token": "s"}, {}))

        run = runs.get(task_id="t-1")
        assert (run.task_name, run.state, run.partition, run.parent_task_id) == (
            "testapp.export_people",
            RunState.QUEUED,
            "acme",
            "t-0",
        )
        assert (run.via, run.person_id, run.person_name, run.impersonator_id, run.impersonator_name) == (
            "app",
            "1",
            "Alice",
            "2",
            "Bob",
        )
        assert (run.input, run.input_hidden, run.queued_at is not None) == (
            {"columns": ["name"], "token": HIDDEN},
            False,
            True,
        )
        assert tasks.filter(name="testapp.export_people").exists()

    def test_a_run_published_again_is_written_once(self, runs):
        for _attempt in range(2):
            published(headers=headers_of("testapp.export_people"), body=(([],), {}, {}))

        assert runs.count() == 1

    def test_a_body_it_cant_read_is_no_input(self, runs):
        published(headers=headers_of("testapp.tidy", **{BY_HAND_HEADER: True}), body="opaque")

        assert runs.get().input == {}

    def test_a_task_keeping_useful_runs_only_where_a_person_started_it(self, runs):
        published(headers=headers_of("testapp.tidy", "t-1"), body=((), {}, {}))
        published(headers=headers_of("testapp.tidy", "t-2", **{BY_HAND_HEADER: True}), body=((), {}, {}))

        assert list(runs.values_list("task_id", flat=True)) == ["t-2"]

    @pytest.mark.parametrize("name", ["testapp.ping", "testapp.quiet", "testapp.undeclared"])
    def test_nothing_written_of_a_task_keeping_fewer(self, runs, name):
        published(headers=headers_of(name, **{BY_HAND_HEADER: True}), body=((), {}, {}))

        assert not runs.exists()


class TestARunKeptAlways:
    def test_written_from_its_start_to_its_end(self, runs):
        export_people.apply((["name"],), {"token": "s"}, task_id="t-1")

        run = runs.get(task_id="t-1")
        assert (run.state, run.attempts, run.result, run.error) == (RunState.SUCCEEDED, 1, {"columns": ["name"]}, "")
        assert (run.input, run.via, run.person_id) == ({"columns": ["name"], "token": HIDDEN}, "code", None)
        assert run.started_at <= run.finished_at
        assert (run.progress_done, run.progress_total, run.progress_note) == (1, 2, "writing")
        assert declared_tasks.CALLED == [("done", "t-1")]

    def test_a_failure(self, runs):
        export_people.apply((["name"],), {"fail": True}, task_id="t-1")

        run = runs.get(task_id="t-1")
        assert (run.state, run.error, run.result, run.finished_at is not None) == (
            RunState.FAILED,
            "ValueError: no people",
            None,
            True,
        )
        assert declared_tasks.CALLED == [("failed", "t-1")]

    def test_nothing_done(self, runs):
        export_people.apply((["name"],), {"nothing": True}, task_id="t-1")

        assert (runs.get().state, runs.get().result) == (RunState.NOTHING_DONE, None)
        assert declared_tasks.CALLED == [("done", "t-1")]

    def test_a_queued_run_runs_on(self, runs):
        published(
            headers=headers_of("testapp.export_people", **{STARTER_HEADER: ALICE.as_header()}), body=(([],), {}, {})
        )
        export_people.apply(([],), task_id="t-1", headers={STARTER_HEADER: ALICE.as_header()})

        run = runs.get()
        assert (run.state, run.person_name, run.attempts) == (RunState.SUCCEEDED, "Alice", 1)

    def test_its_starter_and_partition_read_from_the_message(self, runs):
        export_people.apply(([],), task_id="t-1", headers={STARTER_HEADER: ALICE.as_header(), PARTITION_HEADER: "acme"})

        run = runs.get()
        assert (run.person_name, run.impersonator_name, run.partition) == ("Alice", "Bob", "acme")

    def test_a_run_asked_to_stop_stops_where_it_says_how_far_it_is(self, runs):
        published(headers=headers_of("testapp.export_people"), body=(([],), {}, {}))
        runs.update(cancel_asked_at="2026-12-27T10:00Z")
        export_people.apply(([],), task_id="t-1")

        run = runs.get()
        assert (run.state, run.error, run.progress_done) == (
            RunState.CANCELLED,
            "Cancelled: testapp.export_people was asked to stop.",
            None,
        )
        assert declared_tasks.CALLED == []

    def test_a_run_finished_already_is_left_as_it_is(self, runs):
        published(headers=headers_of("testapp.export_people"), body=(([],), {}, {}))
        revoked(request=SimpleNamespace(id="t-1"))
        export_people.apply(([],), task_id="t-1")

        assert (runs.get().state, runs.get().attempts) == (RunState.CANCELLED, 0)
        assert declared_tasks.CALLED == []

    def test_its_callback_called_once(self, registry, runs):
        called = []

        @declare_task("testapp.once", title="Once", secret=[], on_done=called.append)
        def once():
            return 1

        once.apply(task_id="t-1")
        once.apply(task_id="t-1")

        assert called == [runs.get()]

    def test_staff_keeping_fewer_runs(self, registry, runs, tasks):
        @declare_task("testapp.plain", title="Plain", secret=[])
        def plain(fail=False):
            if fail:
                raise ValueError

        tasks.create(name="testapp.plain", log=Log.FAILURES)
        plain.apply(task_id="t-1")
        plain.apply(kwargs={"fail": True}, task_id="t-2")

        assert list(runs.values_list("task_id", flat=True)) == ["t-2"]


class TestARunRetried:
    def test_is_one_run_tried_again(self, registry, runs):
        @declare_task("testapp.flaky", title="Flaky", secret=[], celery={"bind": True, "max_retries": 3})
        def flaky(self):
            if self.request.retries < 1:
                raise self.retry(countdown=0)
            return "done"

        flaky.apply(task_id="t-1")

        run = runs.get()
        assert (run.state, run.attempts, run.result) == (RunState.SUCCEEDED, 2, "done")


class TestARunKeptWhenUseful:
    def test_its_end_written_down(self, runs):
        tidy.apply((3,), task_id="t-1")

        run = runs.get()
        assert (run.state, run.result, run.started_at, run.attempts) == (RunState.SUCCEEDED, 3, None, 0)

    def test_nothing_done_isnt(self, runs):
        tidy.apply((0,), task_id="t-1")

        assert not runs.exists()

    def test_one_not_written_isnt_for_another_written(self, runs):
        published(headers=headers_of("testapp.tidy", "t-0", **{BY_HAND_HEADER: True}), body=((), {}, {}))
        tidy.apply((0,), task_id="t-1")

        assert list(runs.values_list("task_id", flat=True)) == ["t-0"]

    def test_one_a_person_started_from_its_start(self, runs):
        published(headers=headers_of("testapp.tidy", **{BY_HAND_HEADER: True}), body=((), {}, {}))
        tidy.apply((0,), task_id="t-1")

        run = runs.get()
        assert (run.state, run.attempts, run.started_at is not None) == (RunState.NOTHING_DONE, 1, True)


class TestARunKeptOnFailure:
    def test_one_succeeding_isnt(self, runs):
        ping.apply(task_id="t-1")

        assert not runs.exists()

    def test_one_failing_is(self, runs):
        ping.apply(kwargs={"fail": True}, task_id="t-1")

        assert (runs.get().state, runs.get().error) == (RunState.FAILED, "RuntimeError: down")


class TestNoRunKept:
    def test_whatever_it_comes_to(self, runs):
        quiet.apply(task_id="t-1")

        assert not runs.exists()

    def test_an_undeclared_tasks_by_the_setting(self, runs):
        undeclared.apply(("s3cret",), task_id="t-1")
        assert not runs.exists()

        with tasks_area(UNDECLARED=Log.ALWAYS):
            undeclared.apply(("s3cret",), task_id="t-2")

        run = runs.get()
        assert (run.state, run.input, run.input_hidden, run.result) == (RunState.SUCCEEDED, None, True, HIDDEN)


class TestAnErrorWithoutAMessage:
    def test_is_its_class(self, registry, runs):
        @declare_task("testapp.blank", title="Blank", secret=[])
        def blank():
            raise KeyError

        blank.apply(task_id="t-1")

        assert runs.get().error == "KeyError"


class TestRevoked:
    def test_an_unfinished_run_is_cancelled(self, runs):
        published(headers=headers_of("testapp.export_people"), body=(([],), {}, {}))
        revoked(request=SimpleNamespace(id="t-1"))

        run = runs.get()
        assert (run.state, run.finished_at is not None) == (RunState.CANCELLED, True)

    def test_that_run_alone_and_never_one_finished(self, runs):
        for task_id in ("t-1", "t-2", "t-3"):
            published(headers=headers_of("testapp.export_people", task_id=task_id), body=(([],), {}, {}))
        runs.filter(task_id="t-3").update(state=RunState.SUCCEEDED, finished_at=timezone.now())

        revoked(request=SimpleNamespace(id="t-1"))
        revoked(request=SimpleNamespace(id="t-3"))

        assert dict(runs.values_list("task_id", "state")) == {
            "t-1": RunState.CANCELLED,
            "t-2": RunState.QUEUED,
            "t-3": RunState.SUCCEEDED,
        }


class TestSentFromARunningTask:
    def test_carries_its_starter(self, runs, monkeypatch):
        from isik.django.apps.tasks import runs as module
        from isik.django.apps.tasks.starters import STARTER_HEADER, Starter

        header = Starter(via="app", person_id="1", person_name="Alice").as_header()
        running = SimpleNamespace(request=SimpleNamespace(id="t-0", headers={STARTER_HEADER: header}))
        monkeypatch.setattr(module, "current_task", running)
        headers = headers_of("testapp.export_people")

        published(headers=headers, body=(([],), {}, {}))

        assert Starter.from_header(headers[STARTER_HEADER]) == Starter(via="task", person_id="1", person_name="Alice")


class TestANewRun:
    def test_its_schedule_and_kept_forever_as_declared(self, registry, db):
        declare_task("testapp.forever", title="Forever", secret=[], keep_run_forever=True)(nothing)

        run = recording.new_run("testapp.forever", "t-1", Starter(via="schedule", schedule="nightly"))

        assert (run.schedule, run.keep_forever) == ("nightly", True)
        assert recording.new_run("testapp.export_people", "t-2", ALICE).keep_forever is False


class TestProgress:
    def test_outside_a_run_is_nothing(self, runs):
        progress(1, 2)
        assert current_run() is None

    def test_the_note_is_cut_to_its_column(self, registry, runs):
        @declare_task("testapp.noted", title="Noted", secret=[])
        def noted():
            progress(1, note="x" * 300)

        noted.apply(task_id="t-1")

        assert len(runs.get().progress_note) == 255

    def test_without_a_note_none(self, registry, runs):
        @declare_task("testapp.unnoted", title="Unnoted", secret=[])
        def unnoted():
            progress(1)

        unnoted.apply(task_id="t-1")

        assert (runs.get().progress_done, runs.get().progress_note) == (1, "")

    def test_running_while_it_runs(self, registry, runs):
        @declare_task("testapp.watched", title="Watched", secret=[])
        def watched():
            return current_run().state

        assert watched.apply(task_id="t-1").get() == RunState.RUNNING

    def test_of_a_run_not_written_down_is_nothing(self, registry, runs):
        @declare_task("testapp.unseen", title="Unseen", secret=[], log=Log.NEVER)
        def unseen():
            progress(1)
            return current_run()

        assert unseen.apply(task_id="t-1").get() is None


class TestAttachingAFile:
    def test_kept_until_its_task_says(self, runs):
        export_people.apply((["name"],), task_id="t-1")

        run = runs.get()
        assert run.file.name.startswith(f"tasks/testapp.export_people/{run.pk}/people")
        assert run.file.read() == b"name\nalice\n"
        assert run.file_expires_at - run.finished_at < timedelta(days=7)
        assert run.file_expires_at - run.finished_at > timedelta(days=7) - timedelta(minutes=1)

    def test_bytes_and_files_too(self, registry, runs):
        from django.core.files.base import ContentFile

        @declare_task("testapp.filed", title="Filed", secret=[], files=True)
        def filed():
            attach_file(b"raw", "a.bin")
            return attach_file(ContentFile(b"whole"), "b.bin").file_expires_at

        assert filed.apply(task_id="t-1").get() is None
        assert runs.get().file.read() == b"whole"

    def test_text_as_utf_8(self, registry, runs):
        @declare_task("testapp.texted", title="Texted", secret=[], files=True)
        def texted():
            attach_file("çay", "a.txt")

        texted.apply(task_id="t-1")

        assert runs.get().file.read() == "çay".encode()

    def test_refused_for_a_task_without_files(self, registry, runs):
        @declare_task("testapp.fileless", title="Fileless", secret=[])
        def fileless():
            attach_file("x", "x.txt")

        result = fileless.apply(task_id="t-1")

        assert str(result.result) == "Only a run of a task declared with files= keeps a file."

    def test_refused_outside_a_run(self):
        with pytest.raises(ValueError, match="files="):
            attach_file("x", "x.txt")


class TestEffective:
    def test_log_staffs_choice_within_the_choices(self, tasks):
        row = tasks.create(name="testapp.export_people", log=Log.WHEN_USEFUL)

        assert effective_log("testapp.export_people") == Log.WHEN_USEFUL
        assert effective_log("testapp.export_people", row) == Log.WHEN_USEFUL

    def test_log_the_declarations_without_a_row_or_a_choice(self, tasks):
        assert effective_log("testapp.export_people") == Log.ALWAYS
        tasks.create(name="testapp.export_people")
        assert effective_log("testapp.export_people") == Log.ALWAYS

    def test_log_the_declarations_where_locked_or_outside_the_choices(self, registry, tasks):
        tasks.create(name="isik.tasks.clean_up", log=Log.ALWAYS)
        tasks.create(name="testapp.narrow", log=Log.FAILURES)
        declare_task("testapp.narrow", title="Narrow", secret=[], log_choices=(Log.ALWAYS,))(nothing)

        assert effective_log("isik.tasks.clean_up") == Log.WHEN_USEFUL
        assert effective_log("testapp.narrow") == Log.ALWAYS

    def test_log_of_an_undeclared_task(self, db):
        with tasks_area(UNDECLARED=Log.FAILURES):
            assert effective_log("library.something") == Log.FAILURES

    def test_period_staffs_within_the_bounds(self, tasks):
        tasks.create(name="testapp.export_people", keep_files_for=2 * DAY)
        assert effective_period("testapp.export_people", "keep_files_for") == 2 * DAY

    def test_period_the_declarations_outside_the_bounds_or_unset(self, tasks):
        row = tasks.create(name="testapp.export_people", keep_files_for=60 * DAY)
        assert effective_period("testapp.export_people", "keep_files_for", row) == 7 * DAY
        assert effective_period("testapp.export_people", "keep_runs_for", row) == 90 * DAY

    def test_period_the_declarations_where_locked(self, registry, tasks):
        declare_task("testapp.fixed", title="Fixed", secret=[], keep_runs_for=DAY, locked=True)(nothing)
        tasks.create(name="testapp.fixed", keep_runs_for=2 * DAY)

        assert effective_period("testapp.fixed", "keep_runs_for") == DAY

    def test_period_of_an_undeclared_task_is_none(self, db):
        assert effective_period("library.something", "keep_runs_for") is None


class TestForgettingAPerson:
    def finished_run(self, task_id, starter):
        published(
            headers=headers_of("testapp.export_people", task_id, **{STARTER_HEADER: starter.as_header()}),
            body=(([],), {"token": "s"}, {}),
        )
        export_people.apply(([],), task_id=task_id)

    def test_takes_them_off_every_run_they_started_or_acted_in(self, runs):
        self.finished_run("t-1", ALICE)
        self.finished_run("t-2", Starter(via="app", person_id="2", person_name="Bob"))
        self.finished_run(
            "t-3",
            Starter(via="app", person_id="3", person_name="Carol", impersonator_id="1", impersonator_name="Alice"),
        )

        assert forget_person(1) == 2

        assert list(
            runs.order_by("task_id").values_list("person_id", "person_name", "impersonator_id", "impersonator_name")
        ) == [
            (None, "", "2", "Bob"),
            ("2", "Bob", None, ""),
            ("3", "Carol", None, ""),
        ]
        assert runs.get(task_id="t-1").input == {"columns": [], "token": HIDDEN}

    def test_the_projects_hook_changes_their_runs_input_and_result(self, runs):
        self.finished_run("t-1", ALICE)
        asked = []

        def forget(run, person_id):
            asked.append((run.task_id, person_id))
            return {"input": {"columns": "gone"}}

        with tasks_area(FORGET=forget):
            forget_person("1")

        run = runs.get()
        assert (run.input, run.result, asked) == ({"columns": "gone"}, {"columns": []}, [("t-1", "1")])

    def test_the_projects_hook_changes_their_runs_result(self, runs):
        self.finished_run("t-1", ALICE)

        with tasks_area(FORGET=lambda run, person_id: {"result": "gone"}):
            forget_person("1")

        run = runs.get()
        assert (run.input, run.result, run.person_id) == ({"columns": [], "token": HIDDEN}, "gone", None)

    def test_when_their_account_is_deleted(self, runs):
        self.finished_run("t-1", ALICE)

        account_deleted.send(sender=None, user_id="1")

        assert runs.get().person_id is None


class TestTheRecorderAlone:
    def test_a_message_without_a_starter_is_read_as_sent_now(self, runs, monkeypatch):
        task = SimpleNamespace(
            name="testapp.export_people",
            request=SimpleNamespace(id="t-1", headers=None, args=None, kwargs=None, parent_id="t-0"),
        )
        run = recording._written(task, state=RunState.RUNNING)

        assert (run.via, run.parent_task_id, run.input) == ("code", "t-0", {})


class TestWhatMayLeak:
    def test_a_secrets_value_is_hidden_wherever_it_shows(self, registry, runs):
        @declare_task("testapp.leaky", title="Leaky", secret=["token"])
        def leaky(token, fail=False):
            if fail:
                raise ValueError(f"bad token {token}")
            return {"said": [f"token={token}", 1], "token": token}

        leaky.apply(("s3cret",), task_id="t-1")
        leaky.apply(kwargs={"token": "s3cret", "fail": True}, task_id="t-2")

        assert runs.get(task_id="t-1").result == {"said": ["token=[hidden]", 1], "token": "[hidden]"}
        assert runs.get(task_id="t-2").error == "ValueError: bad token [hidden]"

    def test_an_empty_secret_hides_nothing(self, registry, runs):
        @declare_task("testapp.empty", title="Empty", secret=["token"])
        def empty(token=""):
            return "plain"

        empty.apply(task_id="t-1")
        empty.apply(kwargs={"token": ""}, task_id="t-2")

        assert list(runs.order_by("task_id").values_list("result", flat=True)) == ["plain", "plain"]

    def test_only_a_secrets_value_is_hidden(self, registry, runs):
        @declare_task("testapp.open", title="Open", secret=["token"])
        def opened(token, label):
            return label

        opened.apply(("s3cret", "shown"), task_id="t-1")

        assert runs.get().result == "shown"

    def test_arguments_its_signature_doesnt_take(self, registry, runs):
        @declare_task("testapp.loose", title="Loose", secret=["token"])
        def loose(**given):
            return given["token"]

        loose.apply(kwargs={"token": "s3cret"}, task_id="t-1")

        assert runs.get().result == HIDDEN

    def test_an_undeclared_tasks_error_is_its_class(self, runs):
        @shared_task(name="testapp.undeclared_failing")
        def failing(secret):
            raise ValueError(secret)

        with tasks_area(UNDECLARED=Log.ALWAYS):
            failing.apply(("s3cret",), task_id="t-1")

        assert runs.get().error == "ValueError"


class TestACallbackFailing:
    def test_leaves_its_run_finished_and_is_logged(self, registry, runs, caplog):
        def broken(run):
            raise RuntimeError("callback")

        @declare_task("testapp.called", title="Called", secret=[], on_done=broken)
        def called():
            return 1

        called.apply(task_id="t-1")

        assert (runs.get().state, runs.get().result) == (RunState.SUCCEEDED, 1)
        assert "testapp.called's callback failed for run t-1." in caplog.messages


class TestAFilesPeriod:
    def declared(self):
        @declare_task(
            "testapp.filed_for",
            title="Filed for",
            secret=[],
            files=True,
            keep_files_for=DAY,
            keep_files_for_bounds=(DAY, 9 * DAY),
        )
        def filed_for(keep=None):
            run = attach_file("x", "x.txt", keep_for=keep) if keep else attach_file("x", "x.txt")
            return str(run.file_expires_at - run.updated_at)[:6]

        return filed_for

    def test_given_by_the_run(self, registry, runs):
        filed_for = self.declared()

        assert filed_for.apply(kwargs={"keep": 3 * DAY}, task_id="t-1").get() == "3 days"

    def test_refused_outside_its_bounds(self, registry, runs):
        filed_for = self.declared()

        result = filed_for.apply(kwargs={"keep": 10 * DAY}, task_id="t-1")
        assert str(result.result) == "testapp.filed_for doesn't keep a file that long, or that short."

    def test_as_its_starter_chose(self, registry, runs, celery):
        from isik.django.apps.tasks.starting import start_as_system

        filed_for = self.declared()
        run = start_as_system("testapp.filed_for")
        runs.filter(pk=run.pk).update(keep_file_for=2 * DAY)

        assert filed_for.apply(task_id=run.task_id).get() == "2 days"

    def test_forever_as_its_starter_chose(self, registry, runs, celery):
        from isik.django.apps.tasks.starting import start_as_system

        self.declared()
        declare_task("testapp.filed_forever", title="F", secret=[], files=True)(filed_forever)
        run = start_as_system("testapp.filed_forever")
        runs.filter(pk=run.pk).update(keep_file_forever=True)

        from celery import current_app

        current_app.tasks["testapp.filed_forever"].apply(task_id=run.task_id)
        assert runs.get(pk=run.pk).file_expires_at is None

    def test_else_its_tasks(self, registry, runs):
        filed_for = self.declared()

        assert filed_for.apply(task_id="t-1").get() == "1 day,"


def filed_forever():
    attach_file("x", "x.txt")
