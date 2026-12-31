"""A scheduled task in each partition PARTITIONS names: a row of its own there, a beat entry, and its runs."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from celery import current_app
from celery.app.task import Context
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from isik.django.apps.scheduling import runs, state
from isik.django.apps.scheduling import scheduler as module
from isik.django.apps.scheduling.scheduler import Scheduler
from isik.django.apps.scheduling.swapping import get_task_state_model
from isik.django.conf import isik_areas
from isik.django.scheduling import PARTITION_HEADER, RUN_HEADER, Source, partition_of
from tests.django.apps.scheduling.conftest import CLEANUP, row_of
from tests.django.apps.scheduling.test_runs import fails
from tests.django.apps.scheduling.test_scheduler import isiks_tasks  # noqa: F401 - autouse


pytestmark = pytest.mark.django_db

SWEEP = "isik.features.sweep"
HEADERS = {RUN_HEADER: CLEANUP, PARTITION_HEADER: "acme"}


def cleanup_in(*names):
    """PARTITIONS running CLEANUP deployment-wide and in `names`, every other task deployment-wide alone."""
    return lambda task: [None, *names] if task.name == CLEANUP else [None]


@pytest.fixture
def scheduling(settings):
    def configure(**hooks):
        isik_areas(settings).SCHEDULING = {**isik_areas(settings).SCHEDULING, **hooks}

    return configure


@pytest.fixture
def in_acme(scheduling):
    scheduling(PARTITIONS=cleanup_in("acme"))


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(module, "close_old_connections", lambda: None)
    now = {"at": 1000.0}
    monkeypatch.setattr(module.time, "monotonic", lambda: now["at"])
    return now


@pytest.fixture
def started(rows, clock, monkeypatch):
    monkeypatch.setattr(current_app.conf, "beat_schedule", {})
    return Scheduler(app=current_app, max_interval=60)


def model():
    return get_task_state_model()._default_manager


class TestTheRows:
    def test_one_per_partition_and_one_deployment_wide(self, rows):
        model().create(name=CLEANUP, partition="acme")
        for partition in (None, "acme"):
            with pytest.raises(ValidationError, match="A task has one row per partition, and one deployment-wide."):
                model().create(name=CLEANUP, partition=partition)
            with pytest.raises(IntegrityError), transaction.atomic():
                model().bulk_create([get_task_state_model()(name=CLEANUP, partition=partition)])

    def test_its_history_says_which(self, rows):
        state.pause(CLEANUP, partition="acme")

        event = get_task_state_model().pgh_event_model.objects.filter(pgh_obj=row_of(CLEANUP, "acme")).last()
        assert (event.partition, event.paused) == ("acme", True)

    def test_add_rows_seeds_each_missing_one_and_leaves_one_there_be(self, rows, changed):
        changed(CLEANUP, paused=True)
        model().create(name=SWEEP, partition="acme", every=timedelta(hours=2))

        saved = state.add_rows([(CLEANUP, "acme"), (SWEEP, "acme")])

        assert saved[CLEANUP, "acme"].paused is True
        assert saved[SWEEP, "acme"].every == timedelta(hours=2)
        assert saved[SWEEP, None] == rows[SWEEP]

    def test_forget_partition_deletes_its_rows_alone(self, rows):
        state.add_rows([(CLEANUP, "acme"), (SWEEP, "acme"), (CLEANUP, "other")])

        assert state.forget_partition("acme") == 2
        assert set(state.rows()) - {(name, None) for name in rows} == {(CLEANUP, "other")}

    def test_forget_partition_takes_one(self, rows):
        with pytest.raises(ValueError, match="^forget_partition\\(\\) deletes a partition's rows - the deployment"):
            state.forget_partition(None)


class TestTheHooks:
    def test_partitions_default_to_deployment_wide(self, rows):
        assert state.partitions(state.task_of(CLEANUP)) == [None]

    def test_partitions_by_dotted_path(self, scheduling):
        scheduling(PARTITIONS="tests.django.apps.scheduling.test_partitions.acme_and_deployment")

        assert state.partitions(state.task_of(CLEANUP)) == [None, "acme"]

    def test_effective_is_the_partitions_row_else_the_deployments(self, rows):
        task, deployment = state.task_of(CLEANUP), rows[CLEANUP]
        own = model().create(name=CLEANUP, partition="acme", every=timedelta(hours=2))

        assert state.effective(task, deployment, own).every == timedelta(hours=2)
        assert state.effective(task, deployment, None) == state.effective_state(task, deployment)

    @pytest.mark.parametrize("deployment_given", [{"every": timedelta(hours=3)}, {"crontab": "0 4 * * *"}, {}])
    def test_a_partitions_row_giving_no_schedule_runs_the_deployments(self, rows, deployment_given):
        task = state.task_of(CLEANUP)
        deployment = model().get(name=CLEANUP, partition=None)
        for field, value in deployment_given.items():
            setattr(deployment, field, value)
        own = model().create(name=CLEANUP, partition="acme", paused=True, on_restart="database")

        current = state.effective(task, deployment, own)

        expected = state.effective_state(task, deployment)
        assert (current.every, current.crontab) == (expected.every, expected.crontab)
        assert (current.paused, current.on_restart) == (True, Source.DATABASE)

    def test_a_partitions_crontab_is_its_own(self, rows):
        task, deployment = state.task_of(CLEANUP), rows[CLEANUP]
        deployment.every, deployment.crontab = timedelta(hours=3), None
        own = model().create(name=CLEANUP, partition="acme", crontab="0 5 * * *")

        assert (state.effective(task, deployment, own).every, state.effective(task, deployment, own).crontab) == (
            None,
            "0 5 * * *",
        )

    def test_effective_state_hook(self, rows, scheduling):
        seen = []

        def forced(task, deployment_row, partition_row):
            seen.append((task.name, deployment_row, partition_row))
            return state.declared_state(task)

        scheduling(EFFECTIVE_STATE=forced)
        task = state.task_of(CLEANUP)

        assert state.effective(task, rows[CLEANUP], None) == state.declared_state(task)
        assert seen == [(CLEANUP, rows[CLEANUP], None)]

    def test_writable_default_and_hook(self, rows, scheduling):
        task = state.task_of(CLEANUP)
        acme = state.add_rows([(CLEANUP, "acme")])[(CLEANUP, "acme")]
        assert state.writable(task, acme) is True
        scheduling(WRITABLE=lambda task, row: (task.name, row.partition) == (CLEANUP, None) and 1)

        assert state.writable(task, rows[CLEANUP]) is True
        assert state.writable(task, acme) is False
        assert state.writable(state.task_of(SWEEP), rows[SWEEP]) is False


def acme_and_deployment(task):
    return [None, "acme"]


class TestTheVerbs:
    def test_each_changes_its_partitions_row_alone(self, rows, sent):
        state.pause(CLEANUP, partition="acme")
        assert (row_of(CLEANUP, "acme").paused, row_of(CLEANUP).paused) == (True, False)
        state.resume(CLEANUP, partition="acme")
        state.reschedule(CLEANUP, every=timedelta(hours=2), partition="acme")
        state.set_on_restart(CLEANUP, Source.DATABASE, partition="acme")
        own = row_of(CLEANUP, "acme")
        assert (own.paused, own.every, own.on_restart) == (False, timedelta(hours=2), "database")
        state.reset(CLEANUP, partition="acme")
        state.reset_at_restart(CLEANUP, partition="acme")
        own = row_of(CLEANUP, "acme")
        assert (own.every, own.on_restart) == (None, "code")
        assert row_of(CLEANUP) == rows[CLEANUP]
        assert (row_of(CLEANUP).every, row_of(CLEANUP).on_restart) == (None, None)

    def test_run_now_sends_it_in_its_partition(self, rows, sent, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            state.run_now(CLEANUP, partition="acme")

        assert sent == [("testapp.cleanup", {"headers": HEADERS})]
        assert row_of(CLEANUP, "acme").run_by_hand_at is not None
        assert row_of(CLEANUP).run_by_hand_at is None

    @pytest.mark.parametrize(
        ("verb", "args"),
        [
            (state.pause, ()),
            (state.resume, ()),
            (state.run_now, ()),
            (state.reset, ()),
            (state.set_on_restart, (Source.DATABASE,)),
            (state.reset_at_restart, ()),
        ],
    )
    def test_a_partition_not_writable_is_refused(self, rows, scheduling, verb, args):
        scheduling(WRITABLE=lambda task, row: task.name != CLEANUP or row.partition is None)

        with pytest.raises(state.NotAllowed, match=f"^{CLEANUP} can't be changed in acme.$"):
            verb(CLEANUP, *args, partition="acme")
        assert (CLEANUP, "acme") not in state.rows()

    def test_nor_the_deployment(self, rows, scheduling):
        scheduling(WRITABLE=lambda task, row: row.partition is not None)

        with pytest.raises(state.NotAllowed, match=f"^{CLEANUP} can't be changed in the deployment.$"):
            state.reschedule(CLEANUP, every=timedelta(hours=1))

    def test_it_sees_the_row_locked_for_the_change(self, rows, scheduling):
        seen = []

        def lock(task, row):
            seen.append((row.pk is not None, row.paused))
            return not row.paused

        scheduling(WRITABLE=lock)
        state.pause(CLEANUP, partition="acme")

        with pytest.raises(state.NotAllowed):
            state.resume(CLEANUP, partition="acme")
        assert seen == [(True, False), (True, True)]
        assert row_of(CLEANUP, "acme").paused is True

    def test_the_declaration_is_asked_first(self, rows, scheduling):
        scheduling(WRITABLE=lambda task, row: False)

        with pytest.raises(state.NotAllowed, match="declaration doesn't let staff"):
            state.reschedule(SWEEP, every=timedelta(hours=1), partition="acme")


@pytest.fixture
def sent(monkeypatch):
    sent = []
    monkeypatch.setattr(
        current_app,
        "send_task",
        lambda name, **kwargs: sent.append((name, kwargs["headers"] and {"headers": kwargs["headers"]})),
    )
    return sent


class TestReconciling:
    def test_a_code_task_in_a_partition_is_set_back_at_a_start(self, rows, caplog):
        state.pause(CLEANUP, partition="acme")

        changed = state.reconcile(restart=True)

        assert changed == {f"{CLEANUP} in acme": ["schedule and pause set back to the code's at the scheduler's start"]}
        assert row_of(CLEANUP, "acme").paused is False
        assert f"{CLEANUP} in acme: schedule and pause" in caplog.text

    def test_rows_of_a_task_nothing_declares_are_left_be(self, rows):
        model().create(name="gone", partition="acme", paused=True)

        assert state.reconcile(restart=True) == {}
        assert row_of("gone", "acme").paused is True

    def test_only_deployment_rows_are_given(self, rows, in_acme):
        model().all().delete()

        state.reconcile(restart=False)

        assert {partition for _name, partition in state.rows()} == {None}


class TestBeat:
    def test_an_entry_per_partition_sent_with_its_header(self, rows, clock, in_acme, monkeypatch):
        monkeypatch.setattr(current_app.conf, "beat_schedule", {})
        schedule = Scheduler(app=current_app, max_interval=60).schedule

        assert schedule[f"{CLEANUP}@acme"].options == {"headers": HEADERS}
        assert schedule[f"{CLEANUP}@acme"].task == "testapp.cleanup"
        assert schedule[CLEANUP].options == {"headers": {RUN_HEADER: CLEANUP}}
        assert f"{SWEEP}@acme" not in schedule
        assert row_of(CLEANUP, "acme").paused is False

    def test_a_partition_only_task(self, rows, clock, scheduling, monkeypatch):
        monkeypatch.setattr(current_app.conf, "beat_schedule", {})
        scheduling(PARTITIONS=lambda task: ["acme"] if task.name == CLEANUP else [None])

        schedule = Scheduler(app=current_app, max_interval=60).schedule

        assert f"{CLEANUP}@acme" in schedule
        assert CLEANUP not in schedule

    def test_as_its_partitions_row_says(self, started, clock, in_acme):
        state.set_on_restart(CLEANUP, Source.DATABASE, partition="acme")
        state.pause(CLEANUP, partition="acme")
        clock["at"] += 60

        assert f"{CLEANUP}@acme" not in started.schedule
        assert CLEANUP in started.schedule

    def test_as_effective_state_says(self, rows, clock, scheduling, monkeypatch):
        monkeypatch.setattr(current_app.conf, "beat_schedule", {})
        given = []

        def hourly_in_acme(task, deployment_row, partition_row):
            given.append((task.name, deployment_row.partition, partition_row and (partition_row.partition,)))
            every = timedelta(hours=1) if partition_row is not None else task.every
            return state.State(every, None if partition_row is not None else task.crontab, False, task.on_restart)

        scheduling(PARTITIONS=cleanup_in("acme"), EFFECTIVE_STATE=hourly_in_acme)
        schedule = Scheduler(app=current_app, max_interval=60).schedule

        assert schedule[f"{CLEANUP}@acme"].schedule.run_every == timedelta(hours=1)
        assert (CLEANUP, None, ("acme",)) in given
        # The deployment-wide entry is given no partition row - None, not its own.
        assert (CLEANUP, None, None) in given

    def test_a_row_is_written_only_where_missing(self, started, clock, in_acme):
        clock["at"] += 60
        assert f"{CLEANUP}@acme" in started.schedule
        clock["at"] += 60

        with CaptureQueriesContext(connection) as queries:
            assert f"{CLEANUP}@acme" in started.schedule

        assert not [query for query in queries if "INSERT" in query["sql"] or "UPDATE" in query["sql"]]

    def test_a_partition_gone_drops_out_and_its_row_stays(self, started, clock, scheduling, in_acme):
        clock["at"] += 60
        assert f"{CLEANUP}@acme" in started.schedule
        scheduling(PARTITIONS=cleanup_in())
        clock["at"] += 60

        assert f"{CLEANUP}@acme" not in started.schedule
        assert row_of(CLEANUP, "acme") is not None

    def test_its_last_run_is_its_partitions(self, rows, clock, in_acme, monkeypatch):
        monkeypatch.setattr(current_app.conf, "beat_schedule", {})
        scheduler = Scheduler(app=current_app, max_interval=60)

        new = scheduler.reserve(scheduler.schedule[f"{CLEANUP}@acme"])

        assert row_of(CLEANUP, "acme").last_run_at == new.last_run_at
        assert row_of(CLEANUP).last_run_at is None
        assert Scheduler(app=current_app, max_interval=60).schedule[f"{CLEANUP}@acme"].last_run_at == new.last_run_at


class TestARun:
    def test_the_partition_its_sent_in(self):
        assert partition_of(SimpleNamespace(request=Context(id="i", **HEADERS))) == "acme"
        assert partition_of(SimpleNamespace(request=Context(id="i", **{RUN_HEADER: CLEANUP}))) is None
        assert partition_of(SimpleNamespace(request=Context(id="i", headers=None))) is None

    def test_one_is_written_to_its_partitions_row(self, rows):
        from tests.testapp.scheduled_tasks import cleanup

        state.add_rows([(CLEANUP, "acme")])
        result = cleanup.apply(kwargs={"days": 7}, headers=HEADERS)

        assert (row_of(CLEANUP, "acme").last_task_id, row_of(CLEANUP, "acme").last_outcome) == (result.id, "succeeded")
        assert row_of(CLEANUP).last_task_id is None

    def test_one_failing_before_its_work_is_written_there(self, rows):
        # A task base entering the partition first and failing there ends the run as a body raising before its work.
        state.add_rows([(CLEANUP, "acme")])
        fails.apply(headers=HEADERS)

        own = row_of(CLEANUP, "acme")
        assert (own.last_outcome, own.last_error) == ("failed", "ValueError: no disk")
        assert own.last_started_at is not None
        assert row_of(CLEANUP).last_started_at is None

    def test_runs_started_reads_the_partition(self, rows):
        state.add_rows([(CLEANUP, "acme")])
        task = SimpleNamespace(request=Context(id="i", **HEADERS))

        runs.started(sender=None, task_id="t-1", task=task)

        assert row_of(CLEANUP, "acme").last_task_id == "t-1"


class KeyedClient(APIClient):
    def generic(self, method, path, *args, headers=None, **kwargs):
        if method in ("POST", "PATCH"):
            headers = {"Idempotency-Key": str(uuid.uuid4()), **(headers or {})}
        return super().generic(method, path, *args, headers=headers, **kwargs)


@pytest.fixture
def client(staff, rows):
    client = KeyedClient()
    client.force_authenticate(staff)
    return client


class TestThePartitionsAPI:
    def test_lists_its_rows_added_as_its_listed(self, client, in_acme):
        response = client.get("/acme-tasks/")

        assert [(each["name"], each["partition"]) for each in response.json()] == [(CLEANUP, "acme")]
        assert (CLEANUP, "acme") in state.rows()
        assert client.get("/acme-tasks/").json()[0]["name"] == CLEANUP

    def test_a_partition_not_running_it_lists_nothing(self, client):
        assert client.get("/acme-tasks/").json() == []
        assert {partition for _name, partition in state.rows()} == {None}

    def test_its_actions_change_its_row(self, client, in_acme):
        client.get("/acme-tasks/")

        response = client.post(f"/acme-tasks/{CLEANUP}/pause/")

        assert response.status_code == 200
        assert (response.json()["partition"], response.json()["saved"]["paused"]) == ("acme", True)
        assert row_of(CLEANUP).paused is False

    def test_effective_is_the_partitions(self, client, in_acme, scheduling):
        state.reschedule(CLEANUP, every=timedelta(hours=3))
        client.get("/acme-tasks/")

        assert client.get(f"/acme-tasks/{CLEANUP}/").json()["effective"]["every"] == 3 * 3600
        state.reschedule(CLEANUP, every=timedelta(hours=1), partition="acme")
        assert client.get(f"/acme-tasks/{CLEANUP}/").json()["effective"]["every"] == 3600

    def test_one_query_reads_every_deployment_row(self, client, scheduling):
        scheduling(PARTITIONS=lambda task: [None, "acme"])
        client.get("/acme-tasks/")

        with CaptureQueriesContext(connection) as queries:
            client.get("/acme-tasks/")

        deployment_reads = [query for query in queries if '"partition" IS NULL' in query["sql"]]
        assert len(deployment_reads) == 1

    def test_its_effective_hook_gets_no_partition_row_deployment_wide(self, client, scheduling):
        given = []

        def recorded(task, deployment_row, partition_row):
            given.append(partition_row)
            return state.declared_state(task)

        scheduling(EFFECTIVE_STATE=recorded)

        assert client.get(f"/scheduled-tasks/{CLEANUP}/").status_code == 200
        assert given == [None]

    def test_not_writable_there_is_a_403(self, client, in_acme, scheduling):
        scheduling(WRITABLE=lambda task, row: task.name != CLEANUP or row.partition is None)
        client.get("/acme-tasks/")

        assert client.get(f"/acme-tasks/{CLEANUP}/").json()["writable"] is False
        response = client.post(f"/acme-tasks/{CLEANUP}/pause/")
        assert response.status_code == 403
        assert response.json()["detail"] == f"{CLEANUP} can't be changed in acme."
