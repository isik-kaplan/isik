"""Each scheduled task's last run, as a worker runs it: started, finished, and how it ended - on its row alone."""

from types import SimpleNamespace

import pytest
from celery import shared_task
from celery.app.task import Context
from celery.exceptions import Retry

from isik.django.apps.scheduling import runs
from isik.django.scheduling import RUN_HEADER
from tests.django.apps.scheduling.conftest import CLEANUP, row_of


pytestmark = pytest.mark.django_db

SWEEP = "isik.features.sweep"


@shared_task(name="tests.scheduling.fails")
def fails():
    raise ValueError("no disk")


def task_sent_as(name, **request):
    """A Celery task running as a worker runs one whose message names the scheduled task `name`."""
    return SimpleNamespace(request=Context(id="ignored", **({RUN_HEADER: name} | request)))


def ran(task, task_id, state="SUCCESS", retval=None, name=CLEANUP):
    sent = task_sent_as(name)
    runs.started(sender=task, task_id=task_id, task=sent)
    runs.finished(sender=task, task_id=task_id, task=sent, retval=retval, state=state)


class TestARun:
    def test_one_beat_sends_is_written_to_its_row(self, rows):
        from tests.testapp.scheduled_tasks import cleanup

        result = cleanup.apply(kwargs={"days": 7}, headers={RUN_HEADER: CLEANUP})

        row = row_of(CLEANUP)
        assert (row.last_task_id, row.last_outcome, row.last_error) == (result.id, "succeeded", None)
        assert row.last_started_at <= row.last_finished_at

    def test_one_failing_says_what_it_raised(self, rows):
        fails.apply(headers={RUN_HEADER: CLEANUP})

        row = row_of(CLEANUP)
        assert (row.last_outcome, row.last_error) == ("failed", "ValueError: no disk")
        assert row.last_finished_at is not None

    def test_the_task_sent_from_elsewhere_is_no_run_of_it(self, rows):
        from tests.testapp.scheduled_tasks import cleanup

        cleanup.apply()
        cleanup.apply(headers={"trace": "t"})

        row = row_of(CLEANUP)
        assert (row.last_task_id, row.last_started_at, row.last_finished_at) == (None, None, None)

    def test_only_its_own_row(self, rows):
        ran("t", "1")

        other = row_of(SWEEP)
        assert (other.last_task_id, other.last_started_at, other.last_outcome) == (None, None, None)

    def test_it_changes_neither_the_row_nor_its_history(self, rows):
        before = row_of(CLEANUP)
        events = before.events.count()

        ran("t", "1", state="FAILURE", retval=ValueError("x"))

        after = row_of(CLEANUP)
        assert (after.updated_at, after.events.count()) == (before.updated_at, events)
        assert after.last_outcome == "failed"


class TestHowItEnded:
    @pytest.mark.parametrize(
        ("state", "outcome"),
        [
            ("SUCCESS", "succeeded"),
            ("FAILURE", "failed"),
            ("RETRY", "retried"),
            ("IGNORED", "ignored"),
            ("REJECTED", "rejected"),
        ],
    )
    def test_celery_s_state_at_its_end(self, rows, state, outcome):
        ran("t", "1", state=state)

        assert row_of(CLEANUP).last_outcome == outcome

    def test_retried_says_why(self, rows):
        ran("t", "1", state="RETRY", retval=Retry("again", when=10))

        assert row_of(CLEANUP).last_error == "Retry: again"

    def test_an_error_without_a_message_is_its_class(self, rows):
        ran("t", "1", state="FAILURE", retval=KeyError())

        assert row_of(CLEANUP).last_error == "KeyError"

    def test_a_value_returned_is_no_error(self, rows):
        ran("t", "1", retval="done")

        assert row_of(CLEANUP).last_error is None


class TestOverlapping:
    def test_a_start_clears_the_last_end(self, rows):
        ran("t", "1", state="FAILURE", retval=ValueError("x"))

        runs.started(sender="t", task_id="2", task=task_sent_as(CLEANUP))

        row = row_of(CLEANUP)
        assert (row.last_task_id, row.last_finished_at, row.last_outcome, row.last_error) == ("2", None, None, None)
        assert row.last_started_at is not None

    def test_an_earlier_run_ending_late_leaves_the_later_one_be(self, rows):
        sent = task_sent_as(CLEANUP)
        runs.started(sender="t", task_id="slow", task=sent)
        runs.started(sender="t", task_id="next", task=sent)
        started = row_of(CLEANUP).last_started_at

        runs.finished(sender="t", task_id="slow", task=sent, retval=None, state="SUCCESS")

        row = row_of(CLEANUP)
        assert (row.last_task_id, row.last_started_at, row.last_finished_at, row.last_outcome) == (
            "next",
            started,
            None,
            None,
        )

        runs.finished(sender="t", task_id="next", task=sent, retval=None, state="SUCCESS")

        assert row_of(CLEANUP).last_outcome == "succeeded"


class TestTheScheduledTaskARunIs:
    def test_its_message_header_as_a_worker_reads_it(self):
        assert runs.scheduled_task_of(task_sent_as(CLEANUP)) == CLEANUP

    def test_its_headers_as_apply_gives_them(self):
        task = SimpleNamespace(request=Context(id="x", headers={RUN_HEADER: CLEANUP}))

        assert runs.scheduled_task_of(task) == CLEANUP

    def test_none_without_one(self):
        assert runs.scheduled_task_of(SimpleNamespace(request=Context(id="x"))) is None
        assert runs.scheduled_task_of(SimpleNamespace(request=Context(id="x", headers={"trace": "t"}))) is None
