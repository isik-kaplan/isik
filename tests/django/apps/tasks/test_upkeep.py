from datetime import timedelta

import pgtrigger
import pytest
from django.core.files.base import ContentFile
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from isik.django.apps.tasks.bases import locked_columns
from isik.django.apps.tasks.choices import Log, RunState
from isik.django.apps.tasks.declarations import NOTHING_DONE, adopt_task
from isik.django.apps.tasks.mirror import mirror_tasks
from isik.django.apps.tasks.starting import start_as_system
from isik.django.apps.tasks.sweeps import clean_up, sweep
from isik.django.apps.tasks.tasks import clean_up as clean_up_task
from isik.django.apps.tasks.tasks import sweep as sweep_task
from tests.django.apps.tasks.test_runs import tasks_area
from tests.testapp.models import TaskRun


NOW = timezone.now()
DAY = timedelta(days=1)


def finished(runs, name, days_ago, **fields):
    run = start_as_system(name)
    at = NOW - days_ago * DAY
    runs.filter(pk=run.pk).update(state=RunState.SUCCEEDED, finished_at=at, updated_at=at, **fields)
    run.refresh_from_db()
    return run


def refused(statement, match="^pgtrigger: Cannot"):
    with pytest.raises(DatabaseError, match=match), transaction.atomic():
        statement()


class TestNames:
    def test_a_task_and_a_run_read_as(self, tasks, celery):
        run = start_as_system("testapp.tidy")

        assert (str(tasks.get(name="testapp.tidy")), str(run)) == ("testapp.tidy", f"testapp.tidy {run.task_id}")


class TestMirroring:
    def test_every_declared_task_has_its_row(self, tasks):
        tasks.all().delete()
        mirror_tasks()

        row = tasks.get(name="testapp.export_people")
        assert (row.title, row.declared, row.retired_at) == ("Export people", True, None)

    def test_a_task_no_longer_declared_is_retired_and_one_declared_again_isnt(self, registry, tasks):
        adopt_task("testapp.gone", title="Gone", secret=[])
        mirror_tasks()
        del registry["testapp.gone"]
        tasks.create(name="library.seen")

        mirror_tasks()
        assert tasks.get(name="testapp.gone").retired_at is not None
        assert tasks.get(name="library.seen").retired_at is None
        retired = tasks.get(name="testapp.gone").retired_at
        mirror_tasks()
        assert tasks.get(name="testapp.gone").retired_at == retired

        adopt_task("testapp.gone", title="Back", secret=[])
        mirror_tasks()
        assert (tasks.get(name="testapp.gone").retired_at, tasks.get(name="testapp.gone").title) == (None, "Back")

    def test_without_a_task_model_nothing(self, monkeypatch, db):
        monkeypatch.setattr("isik.django.apps.tasks.mirror.get_task_model", lambda: None)
        assert mirror_tasks() is None


class TestCleaningUp:
    def test_deletes_finished_runs_past_their_tasks_keep_runs_for(self, runs, celery):
        old = finished(runs, "testapp.export_people", 91)
        recent = finished(runs, "testapp.export_people", 89)
        kept = finished(runs, "testapp.export_people", 91, keep_forever=True)
        unfinished = start_as_system("testapp.export_people")
        forever = finished(runs, "testapp.tidy", 1000)

        assert clean_up(NOW) == {"runs": 1}
        assert set(runs.values_list("pk", flat=True)) == {recent.pk, kept.pk, unfinished.pk, forever.pk}
        assert not runs.filter(pk=old.pk).exists()

    def test_every_tasks_whatever_their_order(self, registry, runs, tasks, celery):
        adopt_task("testapp.short", title="Short", secret=[], keep_runs_for=DAY)
        mirror_tasks()
        tasks.create(name="library.anything")
        finished(runs, "testapp.export_people", 91)
        finished(runs, "testapp.short", 2)

        assert clean_up(NOW) == {"runs": 2}

    def test_each_tasks_row_read_once(self, runs, tasks, celery, django_assert_num_queries):
        finished(runs, "testapp.export_people", 91)

        # The tasks, each one's period read off its row; the one keeping runs for a time - its runs' files, its
        # runs deleted inside a savepoint of their own, and the trigger it ignores put back.
        with django_assert_num_queries(6):
            assert clean_up(NOW) == {"runs": 1}

    def test_staffs_forever(self, runs, tasks, celery):
        finished(runs, "testapp.export_people", 91)
        tasks.filter(name="testapp.export_people").update(keep_runs_forever=True)

        assert clean_up(NOW)["runs"] == 0

    def test_staffs_forever_not_where_the_bounds_end(self, registry, runs, tasks, celery):
        from isik.django.apps.tasks.declarations import adopt_task

        adopt_task("testapp.short", title="Short", secret=[], keep_runs_for=DAY, keep_runs_for_bounds=(None, 9 * DAY))
        finished(runs, "testapp.short", 2)
        tasks.filter(name="testapp.short").update(keep_runs_forever=True)

        assert clean_up(NOW)["runs"] == 1

    def test_staffs_keep_runs_for(self, runs, tasks, celery):
        finished(runs, "testapp.export_people", 11)
        tasks.filter(name="testapp.export_people").update(keep_runs_for=10 * DAY)

        assert clean_up(NOW)["runs"] == 1

    def test_deletes_a_deleted_runs_file_and_files_past_their_time(self, runs, celery):
        storage = TaskRun._meta.get_field("file").storage
        old = finished(runs, "testapp.export_people", 91)
        old.file.save("old.csv", ContentFile(b"x"), save=True)
        due = finished(runs, "testapp.export_people", 1, file_expires_at=NOW - DAY)
        due.file.save("due.csv", ContentFile(b"x"), save=True)
        later = finished(runs, "testapp.export_people", 1, file_expires_at=NOW + DAY)
        later.file.save("later.csv", ContentFile(b"x"), save=True)
        names = (old.file.name, due.file.name, later.file.name)

        assert clean_up(NOW) == {"runs": 1}
        assert sweep(NOW) == {"files": 1, "lost": 0}
        assert [storage.exists(name) for name in names] == [False, False, True]
        due.refresh_from_db()
        assert (due.file.name, due.file_expires_at) == ("", None)

    def test_calls_a_run_unfinished_past_lost_after_lost(self, runs, celery):
        stale = start_as_system("testapp.export_people")
        ended = finished(runs, "testapp.tidy", 9)
        later = timezone.now() + 2 * DAY

        assert sweep(later)["lost"] == 0
        with tasks_area(LOST_AFTER=3 * DAY):
            assert sweep(later)["lost"] == 0
        with tasks_area(LOST_AFTER=DAY):
            assert sweep(later)["lost"] == 1

        stale.refresh_from_db()
        assert (stale.state, stale.finished_at) == (RunState.LOST, later)
        ended.refresh_from_db()
        assert ended.state == RunState.SUCCEEDED

    def test_deleting_only_the_files_runs_kept(self, runs, celery, monkeypatch):
        storage = TaskRun._meta.get_field("file").storage
        deleted = []
        monkeypatch.setattr(storage, "delete", deleted.append)
        old = finished(runs, "testapp.export_people", 91)
        old.file.save("old.csv", ContentFile(b"x"), save=True)
        finished(runs, "testapp.export_people", 91, file="")
        finished(runs, "testapp.export_people", 91, file=None)
        due = finished(runs, "testapp.export_people", 1, file_expires_at=NOW - DAY)
        due.file.save("due.csv", ContentFile(b"x"), save=True)
        finished(runs, "testapp.export_people", 1, file="", file_expires_at=NOW - DAY)
        finished(runs, "testapp.export_people", 1, file=None, file_expires_at=NOW - DAY)
        before = due.updated_at

        assert (clean_up(NOW), sweep(NOW)) == ({"runs": 3}, {"files": 1, "lost": 0})
        assert deleted == [old.file.name, due.file.name]
        due.refresh_from_db()
        assert due.updated_at > before

    def test_now_by_default(self, runs, celery):
        finished(runs, "testapp.export_people", 91)
        assert clean_up()["runs"] == 1
        assert sweep() == {"files": 0, "lost": 0}

    def test_the_scheduled_task_did_nothing_where_nothing_was_due(self, runs, celery):
        assert clean_up_task() is NOTHING_DONE
        finished(runs, "testapp.export_people", 91)
        assert clean_up_task() == {"runs": 1}

    def test_the_sweep_did_nothing_where_nothing_was_due(self, runs, celery):
        assert sweep_task() is NOTHING_DONE
        assert sweep() == {"files": 0, "lost": 0}
        stale = start_as_system("testapp.export_people")
        with tasks_area(LOST_AFTER=timedelta(0)):
            assert sweep_task() == {"files": 0, "lost": 1}
        assert stale.task_id


class TestTheDatabasesRules:
    def test_a_run_is_deleted_by_the_clean_up_alone(self, runs, celery):
        run = finished(runs, "testapp.export_people", 1)

        refused(runs.filter(pk=run.pk).delete)
        with pgtrigger.ignore("testapp.TaskRun:protect_run_delete"):
            runs.filter(pk=run.pk).delete()
        assert not runs.exists()

    def test_never_one_kept_forever(self, runs, celery):
        run = finished(runs, "testapp.export_people", 1, keep_forever=True)

        with pgtrigger.ignore("testapp.TaskRun:protect_run_delete"):
            refused(runs.filter(pk=run.pk).delete)

    def test_a_finished_runs_record_is_kept_as_it_ended(self, runs, celery):
        run = finished(runs, "testapp.export_people", 1)

        for change in ({"state": RunState.FAILED}, {"error": "x"}, {"keep_forever": True}, {"task_name": "x"}):
            refused(lambda change=change: runs.filter(pk=run.pk).update(**change))
        runs.filter(pk=run.pk).update(person_id=None, person_name="", input={}, result=None, file_expires_at=None)

    def test_an_unfinished_one_changes(self, runs, celery):
        run = start_as_system("testapp.export_people")
        runs.filter(pk=run.pk).update(state=RunState.RUNNING, progress_done=3)

    def test_no_truncating(self, runs, celery):
        start_as_system("testapp.export_people")
        with pytest.raises(Exception, match="Cannot"), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'TRUNCATE "{TaskRun._meta.db_table}"')

    def test_the_locked_columns(self):
        columns = locked_columns(TaskRun)
        assert {"state", "result_id"} & set(columns) == {"state"}
        assert not {"person_id", "person_name", "input", "result", "file", "updated_at"} & set(columns)

    def test_only_code_keeps_no_runs(self, tasks):
        row = tasks.create(name="testapp.x")
        refused(lambda: tasks.filter(pk=row.pk).update(log=Log.NEVER), "log_never_from_code")

    def test_a_run_ends_exactly_when_finished(self, runs, celery):
        run = start_as_system("testapp.export_people")
        refused(lambda: runs.filter(pk=run.pk).update(finished_at=NOW), "finished_when_finished")
