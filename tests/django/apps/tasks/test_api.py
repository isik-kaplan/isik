"""The tasks over REST - each person offered what their permissions let them, and refused the rest."""

import uuid
from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from isik.django.apps.tasks.choices import Log, RunState
from isik.django.apps.tasks.mirror import mirror_tasks
from isik.django.apps.tasks.starting import start, start_as_system
from isik.django.conf import isik_with, override_isik
from tests.testapp.declared_tasks import CONFIGURE, EXPORT, SEE
from tests.testapp.models import EmailUser


pytestmark = pytest.mark.django_db
DAY = 24 * 60 * 60


class KeyedClient(APIClient):
    """Every write under a key of its own - the API asks for it."""

    def generic(self, method, path, *args, headers=None, **kwargs):
        if method in ("POST", "PATCH"):
            headers = {"Idempotency-Key": str(uuid.uuid4()), **(headers or {})}
        return super().generic(method, path, *args, headers=headers, **kwargs)


@pytest.fixture(autouse=True)
def urls(settings, monkeypatch):
    settings.ROOT_URLCONF = "tests.django.apps.tasks.urls"
    settings.ISIK = isik_with(DJANGO={"IDEMPOTENCY": {"CLAIM_MODEL": "idempotency_by_reference.IdempotencyClaim"}})
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)
    monkeypatch.setattr(
        EmailUser, "has_perm", lambda self, name, obj=None: self.is_superuser or name in getattr(self, "granted", ())
    )


@pytest.fixture(autouse=True)
def mirrored(tasks):
    mirror_tasks()


def signed_in(*granted, name="alice", superuser=False):
    user = EmailUser.objects.create(
        username=name, email=f"{name}@example.com", first_name=name.title(), is_superuser=superuser
    )
    user.granted = set(granted)
    client = KeyedClient()
    client.force_authenticate(user)
    client.user = user
    return client


def refusal(response):
    return response.status_code, response.data["code"], response.data.get("missing")


class TestListingTasks:
    def test_those_a_person_may_start_see_or_configure(self):
        assert [task["name"] for task in signed_in(SEE).get("/tasks/").data] == [
            "testapp.export_people",
            "testapp.tidy",
        ]
        assert [task["name"] for task in signed_in(CONFIGURE, name="bob").get("/tasks/").data] == [
            "testapp.export_people"
        ]
        assert signed_in(name="carol").get("/tasks/").data == []

    def test_each_as_its_declaration_and_staff_say(self, tasks):
        tasks.filter(name="testapp.export_people").update(keep_files_for=timedelta(days=2), log=Log.WHEN_USEFUL)

        export = signed_in(EXPORT).get("/tasks/testapp.export_people/").data

        assert export == {
            "name": "testapp.export_people",
            "title": "Export people",
            "declared": True,
            "description": "Writes everyone out.",
            "may_start": True,
            "may_configure": False,
            "locked": False,
            "files": True,
            "one_at_a_time": "per_person",
            "takes": [
                {"name": "columns", "required": True, "secret": False},
                {"name": "token", "required": False, "secret": True},
                {"name": "fail", "required": False, "secret": False},
                {"name": "nothing", "required": False, "secret": False},
            ],
            "log": {"effective": Log.WHEN_USEFUL, "code": Log.ALWAYS, "choices": [Log.ALWAYS, Log.WHEN_USEFUL]},
            "keep_runs_for": {
                "effective": 90 * DAY,
                "code": 90 * DAY,
                "least": None,
                "most": None,
                "forever_allowed": True,
            },
            "keep_files_for": {
                "effective": 2 * DAY,
                "code": 7 * DAY,
                "least": DAY,
                "most": 30 * DAY,
                "forever_allowed": False,
            },
        }

    def test_forever(self, registry):
        from isik.django.apps.tasks.declarations import adopt_task

        adopt_task("testapp.kept", title="Kept", secret=[], may_see=SEE)
        mirror_tasks()

        kept = signed_in(SEE).get("/tasks/testapp.kept/").data
        assert kept["keep_runs_for"] == {
            "effective": "forever",
            "code": "forever",
            "least": None,
            "most": None,
            "forever_allowed": True,
        }
        assert (kept["may_start"], kept["one_at_a_time"], kept["takes"]) == (False, None, [])

    def test_one_at_a_time_by_input(self, registry):
        from isik.django.apps.tasks.declarations import EVERYWHERE, adopt_task

        adopt_task("testapp.by_input", title="By input", secret=[], may_see=SEE, one_at_a_time=["a"])
        adopt_task("testapp.everywhere", title="Everywhere", secret=[], may_see=SEE, one_at_a_time=EVERYWHERE)
        mirror_tasks()
        client = signed_in(SEE)

        assert client.get("/tasks/testapp.by_input/").data["one_at_a_time"] == ["a"]
        assert client.get("/tasks/testapp.everywhere/").data["one_at_a_time"] == "everywhere"

    def test_an_undeclared_one_where_may_see_lets_them(self, tasks):
        tasks.create(name="library.task")

        client = signed_in(SEE)
        assert "library.task" not in [task["name"] for task in client.get("/tasks/").data]
        with override_isik(DJANGO={"TASKS": {"MAY_SEE": SEE}}):
            data = client.get("/tasks/library.task/").data
        assert data == {
            "name": "library.task",
            "title": "",
            "declared": False,
            "description": "",
            "may_start": False,
            "may_configure": False,
            "locked": True,
            "files": False,
            "one_at_a_time": None,
            "takes": [],
            "log": {"effective": "never", "code": None, "choices": []},
            "keep_runs_for": None,
            "keep_files_for": None,
        }

    def test_a_tasks_may_see_from_the_project(self):
        with override_isik(DJANGO={"TASKS": {"MAY_SEE": CONFIGURE}}):
            names = [task["name"] for task in signed_in(CONFIGURE).get("/tasks/").data]
        assert "testapp.ping" in names

    def test_read_in_a_fixed_number_of_queries(self, django_assert_num_queries):
        client = signed_in(SEE, CONFIGURE)
        client.get("/tasks/testapp.export_people/")

        # The task's row inside the request's transaction - its log and periods read off that row.
        with django_assert_num_queries(3):
            assert client.get("/tasks/testapp.export_people/").status_code == 200

    def test_one_not_offered_is_not_found(self):
        assert signed_in(SEE).get("/tasks/testapp.ping/").status_code == 404

    def test_a_retired_one_isnt_offered(self, tasks):
        tasks.filter(name="testapp.tidy").update(retired_at=timezone.now())

        assert [task["name"] for task in signed_in(SEE).get("/tasks/").data] == ["testapp.export_people"]


class TestConfiguring:
    def test_within_its_choices_and_bounds(self, tasks):
        client = signed_in(CONFIGURE)

        response = client.patch(
            "/tasks/testapp.export_people/", {"log": Log.WHEN_USEFUL, "keep_files_for": 2 * DAY}, format="json"
        )

        assert (
            response.status_code,
            response.data["log"]["effective"],
            response.data["keep_files_for"]["effective"],
        ) == (
            200,
            Log.WHEN_USEFUL,
            2 * DAY,
        )
        row = tasks.get(name="testapp.export_people")
        assert (row.log, row.keep_files_for.days, row.keep_files_forever) == (Log.WHEN_USEFUL, 2, False)
        assert response.data["may_configure"] is True

    def test_forever_and_back_to_the_declarations(self, tasks):
        client = signed_in(CONFIGURE)

        forever = client.patch("/tasks/testapp.export_people/", {"keep_runs_for": "forever"}, format="json")
        row = tasks.get(name="testapp.export_people")
        assert (forever.data["keep_runs_for"]["effective"], row.keep_runs_for, row.keep_runs_forever) == (
            "forever",
            None,
            True,
        )

        back = client.patch("/tasks/testapp.export_people/", {"keep_runs_for": None, "log": None}, format="json")
        row.refresh_from_db()
        assert (back.data["keep_runs_for"]["effective"], row.keep_runs_for, row.keep_runs_forever, row.log) == (
            90 * DAY,
            None,
            False,
            None,
        )

    def test_outside_them(self):
        response = signed_in(CONFIGURE).patch(
            "/tasks/testapp.export_people/",
            {"log": Log.FAILURES, "keep_files_for": 60 * DAY, "keep_runs_for": None},
            format="json",
        )

        assert response.status_code == 400
        assert {key: [str(each) for each in value] for key, value in response.data.items()} == {
            "log": ["failures isn't one this task's runs may be kept by."],
            "keep_files_for": ["Outside what this task allows."],
        }

    def test_zero_seconds_read_and_bounded_like_any(self, registry):
        from isik.django.apps.tasks.declarations import adopt_task

        adopt_task(
            "testapp.bounded",
            title="Bounded",
            secret=[],
            may_configure=CONFIGURE,
            keep_runs_for=timedelta(days=2),
            keep_runs_for_bounds=(timedelta(days=1), timedelta(days=3)),
        )
        mirror_tasks()

        response = signed_in(CONFIGURE).patch("/tasks/testapp.bounded/", {"keep_runs_for": 0}, format="json")

        assert (response.status_code, [str(each) for each in response.data["keep_runs_for"]]) == (
            400,
            ["Outside what this task allows."],
        )

    def test_forever_where_the_bounds_end(self):
        response = signed_in(CONFIGURE).patch(
            "/tasks/testapp.export_people/", {"keep_files_for": "forever"}, format="json"
        )

        assert (response.status_code, set(response.data)) == (400, {"keep_files_for"})

    @pytest.mark.parametrize("value", ["2", -1, True, 1.5, "always"])
    def test_a_period_it_cant_read(self, value):
        response = signed_in(CONFIGURE).patch("/tasks/testapp.export_people/", {"keep_runs_for": value}, format="json")

        assert (response.status_code, [str(each) for each in response.data["keep_runs_for"]]) == (
            400,
            ['Whole seconds, 0 or more, or "forever".'],
        )

    def test_refused_without_may_configure(self):
        with_missing = isik_with(
            DJANGO={
                "IDEMPOTENCY": {"CLAIM_MODEL": "idempotency_by_reference.IdempotencyClaim"},
                "DRF": {
                    "SHOWS_MISSING_PERMISSIONS": lambda request, view: (
                        request.user.is_authenticated and view.action == "partial_update"
                    )
                },
            }
        )
        client = signed_in(SEE)
        from django.test import override_settings

        with override_settings(ISIK=with_missing):
            response = client.patch("/tasks/testapp.export_people/", {"log": Log.ALWAYS}, format="json")

        assert refusal(response) == (
            403,
            "configure_not_allowed",
            {"all_of": [{"name": CONFIGURE, "title": CONFIGURE}]},
        )
        assert response.data["detail"] == "You may not change this task."

    def test_missing_shown_only_where_the_project_says(self):
        response = signed_in(SEE).patch("/tasks/testapp.export_people/", {"log": Log.ALWAYS}, format="json")

        assert refusal(response) == (403, "configure_not_allowed", None)

    def test_nobody_where_nothing_lets_them(self, registry):
        from isik.django.apps.tasks.declarations import adopt_task

        adopt_task("testapp.open", title="Open", secret=[], may_see=SEE)
        mirror_tasks()

        response = signed_in(SEE, superuser=True).patch("/tasks/testapp.open/", {"log": Log.ALWAYS}, format="json")
        assert refusal(response) == (403, "configure_not_allowed", None)

    def test_nobody_where_locked(self, registry):
        from isik.django.apps.tasks.declarations import adopt_task

        adopt_task("testapp.locked", title="Locked", secret=[], may_configure=CONFIGURE, locked=True)
        mirror_tasks()
        client = signed_in(CONFIGURE)

        assert client.get("/tasks/testapp.locked/").data["may_configure"] is False
        response = client.patch("/tasks/testapp.locked/", {"log": Log.ALWAYS}, format="json")
        assert refusal(response) == (409, "task_locked", None)
        assert response.data["detail"] == "This task can't be changed."


class TestStarting:
    def test_a_run_by_whoever_asks(self, celery, runs):
        client = signed_in(EXPORT)

        response = client.post(
            "/task-runs/", {"task": "testapp.export_people", "kwargs": {"columns": ["name"]}}, format="json"
        )

        assert response.status_code == 201
        run = runs.get()
        assert (response.data["id"], response.data["state"], response.data["via"]) == (
            str(run.pk),
            RunState.QUEUED,
            "request",
        )
        assert (run.person_id, run.person_name, run.input) == (str(client.user.pk), "Alice", {"columns": ["name"]})
        assert response.data["has_file"] is False

    def test_a_retried_start_is_the_same_run(self, celery, runs):
        client = signed_in(EXPORT)
        key = {"Idempotency-Key": str(uuid.uuid4())}

        first = client.post("/task-runs/", {"task": "testapp.tidy"}, format="json", headers=key)
        again = client.post("/task-runs/", {"task": "testapp.tidy"}, format="json", headers=key)

        assert (again.status_code, again.data["id"], again["Idempotent-Replayed"]) == (201, first.data["id"], "true")
        assert runs.count() == 1

    def test_a_body_it_cant_read(self, celery, runs):
        response = signed_in(EXPORT).post("/task-runs/", {"kwargs": {}}, format="json")

        assert (response.status_code, list(response.data)) == (400, ["task"])
        assert runs.count() == 0

    def test_without_kwargs(self, celery, runs):
        assert signed_in(EXPORT).post("/task-runs/", {"task": "testapp.tidy"}, format="json").status_code == 201

    def test_refused(self, celery, runs):
        client = signed_in(EXPORT)
        client.post("/task-runs/", {"task": "testapp.export_people"}, format="json")

        assert refusal(client.post("/task-runs/", {"task": "testapp.export_people"}, format="json")) == (
            409,
            "task_running",
            None,
        )
        assert refusal(signed_in(name="bob").post("/task-runs/", {"task": "testapp.export_people"}, format="json"))[
            :2
        ] == (
            403,
            "start_not_allowed",
        )
        assert refusal(client.post("/task-runs/", {"task": "testapp.nothing"}, format="json"))[:2] == (
            404,
            "task_unknown",
        )


class TestRuns:
    def test_listing_a_persons_own_and_those_they_may_see(self, celery, runs):
        alice = signed_in(EXPORT)
        bob = signed_in(EXPORT, SEE, name="bob")
        carol = signed_in(EXPORT, name="carol")
        mine = start("testapp.export_people", by=alice.user, via="app")
        start_as_system("testapp.ping")
        start_as_system("testapp.tidy")

        assert [run["id"] for run in alice.get("/task-runs/").data] == [str(mine.pk)]
        assert [run["id"] for run in bob.get("/task-runs/").data] == [str(mine.pk)]
        assert carol.get("/task-runs/").data == []

    def test_filtering_by_task_and_state(self, celery, runs):
        alice = signed_in(EXPORT)
        tidy = start("testapp.tidy", by=alice.user, via="app")
        export = start("testapp.export_people", by=alice.user, via="app")
        runs.filter(pk=export.pk).update(state=RunState.RUNNING)

        assert [run["id"] for run in alice.get("/task-runs/?task_name=testapp.tidy").data] == [str(tidy.pk)]
        assert [run["id"] for run in alice.get("/task-runs/?state=running").data] == [str(export.pk)]
        assert len(alice.get("/task-runs/?task_name=").data) == 2

    def test_a_page_at_a_time_under_a_projects_pagination(self, celery, runs, monkeypatch):
        from rest_framework.pagination import PageNumberPagination

        from isik.django.apps.tasks.drf import TaskRunViewSet

        monkeypatch.setattr(
            TaskRunViewSet, "pagination_class", type("Pages", (PageNumberPagination,), {"page_size": 1})
        )
        alice = signed_in(EXPORT)
        first = start("testapp.tidy", by=alice.user, via="app")
        second = start("testapp.tidy", by=alice.user, via="app")

        page = alice.get("/task-runs/").data
        assert (page["count"], [run["id"] for run in page["results"]]) == (2, [str(second.pk)])
        assert [run["id"] for run in alice.get("/task-runs/?page=2").data["results"]] == [str(first.pk)]

    def test_newest_first(self, celery, runs):
        alice = signed_in(EXPORT)
        first = start("testapp.tidy", by=alice.user, via="app")
        second = start("testapp.tidy", by=alice.user, via="app")

        assert [run["id"] for run in alice.get("/task-runs/").data] == [str(second.pk), str(first.pk)]

    def test_retrieving_one(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.tidy", by=alice.user, via="app")

        assert alice.get(f"/task-runs/{run.pk}/").data["task_name"] == "testapp.tidy"
        assert signed_in(name="bob").get(f"/task-runs/{run.pk}/").status_code == 404

    def test_cancelling(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.export_people", by=alice.user, via="app")

        response = alice.post(f"/task-runs/{run.pk}/cancel/")
        assert (response.status_code, response.data["state"]) == (200, RunState.CANCELLED)
        assert refusal(alice.post(f"/task-runs/{run.pk}/cancel/")) == (409, "run_finished", None)

    def test_cancelling_refused(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.export_people", by=alice.user, via="app")
        bob = signed_in(EXPORT, SEE, name="bob")
        runs.filter(pk=run.pk).update(state=RunState.RUNNING)

        assert bob.post(f"/task-runs/{run.pk}/cancel/").status_code == 200
        carol = signed_in(EXPORT, name="carol")
        assert carol.post(f"/task-runs/{run.pk}/cancel/").status_code == 404

    def test_running_again(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.tidy", by=alice.user, kwargs={"found": 2}, via="app")

        response = alice.post(f"/task-runs/{run.pk}/run-again/")

        assert (response.status_code, response.data["input"], response.data["via"]) == (201, {"found": 2}, "request")

    def test_running_again_refused(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.export_people", by=alice.user, kwargs={"token": "s"}, via="app")

        assert refusal(alice.post(f"/task-runs/{run.pk}/run-again/")) == (409, "input_hidden", None)

    def test_downloading(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.export_people", by=alice.user, via="app")

        assert refusal(alice.get(f"/task-runs/{run.pk}/download/")) == (404, "no_file", None)
        run.file.save("people.csv", ContentFile(b"name\n"), save=True)
        response = alice.get(f"/task-runs/{run.pk}/download/")
        assert (response.status_code, b"".join(response.streaming_content)) == (200, b"name\n")
        assert alice.get(f"/task-runs/{run.pk}/").data["has_file"] is True
        assert response["Content-Disposition"] == 'attachment; filename="people.csv"'
        assert refusal(signed_in(SEE, name="bob").get(f"/task-runs/{run.pk}/download/")) == (
            403,
            "download_not_allowed",
            None,
        )


class TestStartingWithMore:
    def test_a_files_period(self, celery, runs):
        response = signed_in(EXPORT).post(
            "/task-runs/", {"task": "testapp.export_people", "keep_files_for": 2 * DAY}, format="json"
        )

        assert response.status_code == 201
        assert runs.get().keep_file_for == timedelta(days=2)

    def test_a_files_period_refused(self, celery, runs):
        response = signed_in(EXPORT).post("/task-runs/", {"task": "testapp.tidy", "keep_files_for": DAY}, format="json")

        assert refusal(response) == (400, "keeps_no_file", None)

    def test_who_really_did_it(self, celery, runs, monkeypatch):
        from isik.django.apps.tasks.drf import TaskRunViewSet

        staff = EmailUser.objects.create(username="staff", email="staff@example.com", first_name="Staff")
        monkeypatch.setattr(
            TaskRunViewSet, "impersonator", lambda self, request: staff if request.user.is_authenticated else None
        )
        alice = signed_in(EXPORT)

        first = alice.post("/task-runs/", {"task": "testapp.tidy"}, format="json").data
        again = alice.post(f"/task-runs/{first['id']}/run-again/").data

        assert (first["impersonator_name"], again["impersonator_name"]) == ("Staff", "Staff")

    def test_nobody_really_did_it_but_them_by_default(self, celery, runs):
        assert (
            signed_in(EXPORT).post("/task-runs/", {"task": "testapp.tidy"}, format="json").data["impersonator_id"]
            is None
        )


class TestARunsMayAndParent:
    def test_what_the_caller_may_do(self, celery, runs):
        alice = signed_in(EXPORT)
        run = start("testapp.tidy", by=alice.user, kwargs={"found": 1}, via="app")

        assert alice.get(f"/task-runs/{run.pk}/").data["may"] == ["cancel", "run_again"]

    def test_the_run_that_sent_it_where_kept(self, celery, runs, django_assert_max_num_queries):
        alice = signed_in(EXPORT)
        parent = start("testapp.tidy", by=alice.user, via="app")
        child = start("testapp.tidy", by=alice.user, via="app")
        orphan = start("testapp.tidy", by=alice.user, via="app")
        runs.filter(pk=child.pk).update(parent_task_id=parent.task_id)
        runs.filter(pk=orphan.pk).update(parent_task_id="gone")

        with django_assert_max_num_queries(3):
            listed = {run["id"]: run["parent_id"] for run in alice.get("/task-runs/").data}

        assert listed == {str(parent.pk): None, str(child.pk): str(parent.pk), str(orphan.pk): None}

    def test_read_alone_too(self, celery, runs):
        from isik.django.apps.tasks.drf import run_serializer_class

        alice = signed_in(EXPORT)
        parent = start("testapp.tidy", by=alice.user, via="app")
        child = start("testapp.tidy", by=alice.user, via="app")
        runs.filter(pk=child.pk).update(parent_task_id=parent.task_id)
        child.refresh_from_db()
        request = type("Request", (), {"user": alice.user})()

        assert run_serializer_class()(child, context={"request": request}).data["parent_id"] == str(parent.pk)
        assert run_serializer_class()(parent, context={"request": request}).data["parent_id"] is None
        runs.filter(pk=child.pk).update(parent_task_id="not-kept")
        child.refresh_from_db()
        assert run_serializer_class()(child, context={"request": request}).data["parent_id"] is None

    def test_its_partition_read(self, celery, runs):
        from isik.django.apps.tasks.drf import run_serializer_class

        alice = signed_in(EXPORT)
        run = start("testapp.tidy", by=alice.user, via="app")
        request = type("Request", (), {"user": alice.user})()

        assert run_serializer_class()(run, context={"request": request}).data["partition"] is None
        runs.filter(pk=run.pk).update(partition="acme")
        run.refresh_from_db()
        assert run_serializer_class()(run, context={"request": request}).data["partition"] == "acme"


class TestUndeclaredRuns:
    def test_listed_where_may_see_lets_them(self, runs, tasks):
        from isik.django.apps.tasks.runs import new_run
        from isik.django.apps.tasks.starters import Starter

        new_run("library.task", "t-1", Starter(via="code")).save()
        client = signed_in(SEE)

        assert client.get("/task-runs/").data == []
        with override_isik(DJANGO={"TASKS": {"MAY_SEE": SEE}}):
            assert [run["task_name"] for run in client.get("/task-runs/").data] == ["library.task"]
            start("testapp.tidy", by=client.user, via="app")
            assert [run["task_name"] for run in client.get("/task-runs/").data] == ["testapp.tidy", "library.task"]

    def test_never_configured(self, tasks):
        tasks.create(name="library.task")
        client = signed_in(SEE, superuser=True)

        with override_isik(DJANGO={"TASKS": {"MAY_SEE": SEE}}):
            response = client.patch("/tasks/library.task/", {"log": Log.ALWAYS}, format="json")
        assert refusal(response) == (409, "task_locked", None)
