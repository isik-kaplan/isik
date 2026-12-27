"""A person's export: asked for, refused, written, failed, given up on, swept, downloaded, and deleted with them."""

import io
import json
import logging
import uuid
import zipfile
from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.test import Client
from django.urls import path
from django.utils import timezone

from isik.django.apps.accounts import deletion
from isik.django.apps.exports import conf, exporting, tasks
from isik.django.apps.exports.bases import ExportStatus
from isik.django.apps.exports.exporting import (
    ExportRefused,
    build_export,
    may_download,
    request_export,
    sweep_exports,
)
from isik.django.apps.exports.signals import export_failed, export_ready
from isik.django.apps.exports.views import download
from isik.django.apps.tasks.declarations import NOTHING_DONE
from isik.django.conf import isik_areas
from tests.testapp.models import DataExport, EmailUser, Parcel, Upload, Widget


pytestmark = pytest.mark.django_db
urlpatterns = [path("exports/<str:pk>/", download)]


@pytest.fixture
def heard():
    sent = []

    def receiver(signal, sender, **kwargs):
        sent.append((signal, sender, kwargs["export"].status))

    for signal in (export_ready, export_failed):
        signal.connect(receiver)
    yield sent
    for signal in (export_ready, export_failed):
        signal.disconnect(receiver)


def exports_setting(settings, **given):
    isik_areas(settings).EXPORTS = {**isik_areas(settings).EXPORTS, **given}


def asked(user, asked_by=None, *, capture):
    with capture(execute=True):
        export = request_export(user, asked_by=asked_by)
    export.refresh_from_db()
    return export


def zip_of(export):
    with export.file.open("rb") as file:
        archive = zipfile.ZipFile(io.BytesIO(file.read()))
    return {name: archive.read(name) for name in archive.namelist()}


class TestWritten:
    def test_ready_kept_for_keep_for_and_said(self, alice, heard, django_capture_on_commit_callbacks):
        before = timezone.now()

        export = asked(alice, capture=django_capture_on_commit_callbacks)

        assert export.status == ExportStatus.READY
        assert export.file.name == f"exports/{export.pk}.zip"
        assert before <= export.started_at <= export.ready_at <= timezone.now()
        assert export.expires_at == export.ready_at + timedelta(days=7)
        assert (export.asked_by, export.error) == (None, "")
        assert heard == [(export_ready, DataExport, ExportStatus.READY)]

    def test_each_topic_a_json_file_with_the_page_and_the_files(self, alice, bob, django_capture_on_commit_callbacks):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"hello", name="notes.txt"), api_password="s3")
        Upload.objects.create(owner=bob, file=ContentFile(b"bob's", name="bob.txt"))
        sent = Parcel.objects.create(sender=alice, recipient=bob)
        received = Parcel.objects.create(sender=bob, recipient=alice)
        Widget.objects.create(name="Al's", owner=alice)

        files = zip_of(asked(alice, capture=django_capture_on_commit_callbacks))

        stored = posixpath_name(upload.file.name)
        assert files[f"files/testapp.upload/{upload.pk}/file/{stored}"] == b"hello"
        assert [name for name in files if name.startswith("files/")] == [
            f"files/testapp.upload/{upload.pk}/file/{stored}"
        ]
        assert b"<h1>Your data</h1>" in files["index.html"]
        (account,) = json.loads(files["testapp.emailuser.json"])
        assert account["email"] == "alice@example.com"
        assert account["manager"] is None
        assert "password" not in account
        assert "session_epoch" not in account
        (uploaded,) = json.loads(files["testapp.upload.json"])
        assert uploaded == {"id": str(upload.pk), "owner": "you", "file": stored}
        parcels = json.loads(files["testapp.parcel.json"])
        assert {(row["id"], row["sender"], row["recipient"]) for row in parcels} == {
            (str(sent.pk), "you", None),
            (str(received.pk), None, "you"),
        }
        assert [row["name"] for row in json.loads(files["testapp.widget.json"])] == ["Al's"]
        assert "testapp.datexport.json" not in files

    def test_only_a_queued_one(self, alice, django_capture_on_commit_callbacks):
        export = asked(alice, capture=django_capture_on_commit_callbacks)
        ready_at = export.ready_at

        again = build_export(export.pk)

        assert (again.status, again.ready_at) == (ExportStatus.READY, ready_at)

    def test_by_the_task(self, alice):
        export = DataExport.objects.create(user=alice)

        tasks.build(str(export.pk))

        export.refresh_from_db()
        assert export.status == ExportStatus.READY


def posixpath_name(name):
    return name.rsplit("/", 1)[-1]


class TestFailed:
    @pytest.fixture
    def broken(self, monkeypatch):
        def write(self, export, out):
            raise RuntimeError("the disk is full " + "x" * 300)

        monkeypatch.setattr("isik.django.apps.exports.backends.Zip.write", write)

    def test_said_briefly_with_the_rest_logged(self, alice, heard, broken, caplog, django_capture_on_commit_callbacks):
        with caplog.at_level(logging.ERROR, logger="isik.django.apps.exports.exporting"):
            export = asked(alice, capture=django_capture_on_commit_callbacks)

        assert export.status == ExportStatus.FAILED
        assert export.error == ("RuntimeError: the disk is full " + "x" * 300)[:255]
        assert len(export.error) == 255
        assert (export.file.name, export.ready_at, export.expires_at) == ("", None, None)
        assert heard == [(export_failed, DataExport, ExportStatus.FAILED)]
        assert caplog.records[0].getMessage() == f"The export {export.pk} couldn't be written."
        assert caplog.records[0].exc_info[0] is RuntimeError

    def test_before_anything_is_written(self, alice, settings, monkeypatch, django_capture_on_commit_callbacks):
        exports_setting(settings, KEEP_FOR=lambda: "a week")
        monkeypatch.setattr("isik.django.apps.exports.backends.Zip.write", lambda *args: pytest.fail("written"))

        export = asked(alice, capture=django_capture_on_commit_callbacks)

        assert export.status == ExportStatus.FAILED
        assert export.error.startswith("ImproperlyConfigured: ")

    def test_once_written_its_zip_deleted(self, alice, monkeypatch, django_capture_on_commit_callbacks):
        finish = exporting._finish

        def refused_when_ready(export, status, **fields):
            if status == ExportStatus.READY:
                raise RuntimeError("the database went away")
            return finish(export, status, **fields)

        monkeypatch.setattr(exporting, "_finish", refused_when_ready)

        export = asked(alice, capture=django_capture_on_commit_callbacks)

        assert (export.status, export.error) == (ExportStatus.FAILED, "RuntimeError: the database went away")
        assert not DataExport._meta.get_field("file").storage.exists(f"exports/{export.pk}.zip")

    def test_given_up_on_while_written(self, alice, heard, monkeypatch, django_capture_on_commit_callbacks):
        written = exporting.conf.backend().write

        def write(self, export, out):
            written(export, out)
            DataExport.objects.filter(pk=export.pk).update(status=ExportStatus.FAILED, error="given up")

        monkeypatch.setattr("isik.django.apps.exports.backends.Zip.write", write)

        export = asked(alice, capture=django_capture_on_commit_callbacks)

        assert (export.status, export.error, export.file.name) == (ExportStatus.FAILED, "given up", "")
        assert not DataExport._meta.get_field("file").storage.exists(f"exports/{export.pk}.zip")
        assert heard == []


class TestRefused:
    def test_while_one_is_on_its_way(self, alice):
        DataExport.objects.create(user=alice, status=ExportStatus.BUILDING)

        with pytest.raises(ExportRefused) as refused:
            request_export(alice)

        assert (refused.value.reason, refused.value.retry_at) == ("in_progress", None)
        assert str(refused.value) == "An export of this person is already on its way."

    def test_while_one_is_on_its_way_for_staff_too(self, alice, bob):
        DataExport.objects.create(user=alice)

        with pytest.raises(ExportRefused) as refused:
            request_export(alice, asked_by=bob)

        assert refused.value.reason == "in_progress"

    def test_one_queued_between_the_look_and_the_write(self, alice, monkeypatch):
        queued = DataExport.objects.create(user=alice)
        DataExport.objects.filter(pk=queued.pk).update(created_at=timezone.now() - timedelta(days=2))
        monkeypatch.setattr(exporting, "UNDER_WAY", ())

        with pytest.raises(ExportRefused) as refused:
            request_export(alice)

        assert refused.value.reason == "in_progress"
        assert DataExport.objects.count() == 1

    def test_within_every_of_the_last_asked_alike(self, alice, bob):
        last = DataExport.objects.create(user=alice, status=ExportStatus.EXPIRED)
        DataExport.objects.filter(pk=last.pk).update(created_at=timezone.now() - timedelta(hours=20))
        last.refresh_from_db()

        with pytest.raises(ExportRefused) as refused:
            request_export(alice)

        assert (refused.value.reason, refused.value.retry_at) == ("too_soon", last.created_at + timedelta(days=1))
        assert str(refused.value) == "An export was made too recently - ask again later."

    def test_a_newer_one_counts(self, alice):
        for hours in (30, 2):
            made = DataExport.objects.create(user=alice, status=ExportStatus.READY)
            DataExport.objects.filter(pk=made.pk).update(created_at=timezone.now() - timedelta(hours=hours))

        with pytest.raises(ExportRefused):
            request_export(alice)

    def test_staffs_within_every_of_staffs(self, alice, bob):
        DataExport.objects.create(user=alice, asked_by=bob, by_staff=True, status=ExportStatus.READY)

        with pytest.raises(ExportRefused) as refused:
            request_export(alice, asked_by=bob)

        assert refused.value.reason == "too_soon"


class TestAllowed:
    def test_once_every_has_passed(self, alice):
        last = DataExport.objects.create(user=alice, status=ExportStatus.READY)
        DataExport.objects.filter(pk=last.pk).update(created_at=timezone.now() - timedelta(days=1, seconds=1))

        assert request_export(alice).status == ExportStatus.QUEUED

    def test_after_a_failed_one(self, alice):
        DataExport.objects.create(user=alice, status=ExportStatus.FAILED)

        assert request_export(alice).status == ExportStatus.QUEUED

    def test_the_person_after_staff(self, alice, bob):
        DataExport.objects.create(user=alice, asked_by=bob, by_staff=True, status=ExportStatus.READY)

        assert request_export(alice).asked_by is None

    def test_staff_after_the_person(self, alice, bob):
        DataExport.objects.create(user=alice, status=ExportStatus.READY)

        assert request_export(alice, asked_by=bob).asked_by == bob

    def test_another_persons_last_counts_for_nothing(self, alice, bob):
        DataExport.objects.create(user=bob, status=ExportStatus.READY)

        assert request_export(alice).user == alice

    def test_every_asked_each_time(self, alice, settings):
        exports_setting(settings, EVERY="tests.django.apps.exports.test_exporting.no_time")
        DataExport.objects.create(user=alice, status=ExportStatus.READY)

        assert request_export(alice).status == ExportStatus.QUEUED

    def test_written_once_the_request_commits(self, alice, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks() as callbacks:
            export = request_export(alice)

        assert export.status == ExportStatus.QUEUED
        assert len(callbacks) == 1


def no_time():
    return timedelta(0)


class TestPeriods:
    @pytest.mark.parametrize(
        "given", [timedelta(hours=2), lambda: timedelta(hours=2), "tests.django.apps.exports.test_exporting.two_hours"]
    )
    def test_a_period_or_what_answers_one(self, settings, given):
        exports_setting(settings, EVERY=given)

        assert conf.period("EVERY") == timedelta(hours=2)

    def test_none_unset(self):
        assert conf.period("GIVE_UP_AFTER") is None

    @pytest.mark.parametrize("answer", [timedelta(seconds=-1), 3600])
    def test_refused_unless_a_period_of_none_or_more(self, settings, answer):
        exports_setting(settings, EVERY=lambda: answer)

        with pytest.raises(ImproperlyConfigured) as refused:
            conf.period("EVERY")

        assert str(refused.value) == (
            f"ISIK['DJANGO']['EXPORTS']['EVERY'] answered {answer!r} - it answers a timedelta of none or more."
        )

    def test_zero_is_a_period(self, settings):
        exports_setting(settings, EVERY=timedelta(0))

        assert conf.period("EVERY") == timedelta(0)


def two_hours():
    return timedelta(hours=2)


class TestSwept:
    def ready(self, user, expires_at):
        export = DataExport.objects.create(user=user, status=ExportStatus.READY, expires_at=expires_at)
        export.file.save(f"exports/{export.pk}.zip", ContentFile(b"zip"), save=True)
        return export

    def test_expired_zips_deleted(self, alice, bob):
        now = timezone.now()
        due, kept = self.ready(alice, now), self.ready(bob, now + timedelta(seconds=1))

        assert sweep_exports(now) == (1, 0)

        due.refresh_from_db()
        kept.refresh_from_db()
        assert (due.status, due.file.name) == (ExportStatus.EXPIRED, "")
        assert not DataExport._meta.get_field("file").storage.exists(f"exports/{due.pk}.zip")
        assert (kept.status, kept.file.name) == (ExportStatus.READY, f"exports/{kept.pk}.zip")

    def test_now_unless_told(self, alice):
        self.ready(alice, timezone.now() - timedelta(seconds=1))

        assert sweep_exports() == (1, 0)

    def test_builds_given_up_after_give_up_after(self, alice, bob, settings, heard, django_capture_on_commit_callbacks):
        exports_setting(settings, GIVE_UP_AFTER=timedelta(hours=1))
        now = timezone.now()
        stuck = DataExport.objects.create(user=alice, status=ExportStatus.BUILDING, started_at=now - timedelta(hours=1))
        running = DataExport.objects.create(
            user=bob, status=ExportStatus.BUILDING, started_at=now - timedelta(minutes=59)
        )

        with django_capture_on_commit_callbacks(execute=True):
            assert sweep_exports(now) == (0, 1)

        stuck.refresh_from_db()
        running.refresh_from_db()
        assert (stuck.status, stuck.error) == (
            ExportStatus.FAILED,
            "TimeoutError: It wasn't written within GIVE_UP_AFTER.",
        )
        assert running.status == ExportStatus.BUILDING
        assert heard == [(export_failed, DataExport, ExportStatus.FAILED)]

    def test_never_given_up_unless_set(self, alice):
        DataExport.objects.create(
            user=alice, status=ExportStatus.BUILDING, started_at=timezone.now() - timedelta(days=99)
        )

        assert sweep_exports() == (0, 0)

    def test_by_the_task(self, alice):
        self.ready(alice, timezone.now())

        assert tasks.sweep() == (1, 0)

    def test_by_the_task_with_nothing_to_do(self):
        assert tasks.sweep() is NOTHING_DONE


class TestDownloaded:
    @pytest.fixture
    def ready(self, alice, django_capture_on_commit_callbacks):
        return asked(alice, capture=django_capture_on_commit_callbacks)

    def test_by_the_person(self, alice, ready):
        assert may_download(alice, ready)

    @pytest.mark.parametrize("who", [None, AnonymousUser()])
    def test_by_no_one_signed_in(self, ready, who):
        assert not may_download(who, ready)

    def test_by_no_one_else(self, bob, ready):
        assert not may_download(bob, ready)

    @pytest.mark.parametrize("status", [ExportStatus.QUEUED, ExportStatus.EXPIRED])
    def test_only_while_ready(self, alice, ready, status):
        ready.status = status

        assert not may_download(alice, ready)

    def test_only_with_its_zip(self, alice, ready):
        ready.file = ""

        assert not may_download(alice, ready)

    def test_only_until_it_expires(self, alice, ready):
        ready.expires_at = timezone.now()

        assert not may_download(alice, ready)

    def test_the_view_streams_it(self, alice, ready, settings):
        settings.ROOT_URLCONF = __name__
        client = Client()
        client.force_login(alice)

        response = client.get(f"/exports/{ready.pk}/")

        assert response.status_code == 200
        assert response["Content-Disposition"] == f'attachment; filename="export-{ready.ready_at:%Y-%m-%d}.zip"'
        assert b"".join(response.streaming_content)[:2] == b"PK"

    @pytest.mark.parametrize("pk", ["someone-else", "missing", "not-an-id"])
    def test_the_view_says_nothing_to_anyone_else(self, alice, bob, ready, settings, pk):
        settings.ROOT_URLCONF = __name__
        client = Client()
        client.force_login(bob)
        given = {"someone-else": ready.pk, "missing": uuid.uuid4(), "not-an-id": "not-an-id"}[pk]

        assert client.get(f"/exports/{given}/").status_code == 404


class TestDeleted:
    def test_its_zip_once_the_delete_commits(self, alice, django_capture_on_commit_callbacks):
        export = asked(alice, capture=django_capture_on_commit_callbacks)
        storage, name = DataExport._meta.get_field("file").storage, export.file.name

        with django_capture_on_commit_callbacks(execute=True):
            export.delete()
            assert storage.exists(name)

        assert not storage.exists(name)

    def test_with_none_written(self, alice, django_capture_on_commit_callbacks):
        export = DataExport.objects.create(user=alice)

        with django_capture_on_commit_callbacks() as callbacks:
            export.delete()

        assert callbacks == []

    @pytest.mark.parametrize("anonymized", [False, True])
    def test_with_the_persons_account(self, alice, settings, anonymized, django_capture_on_commit_callbacks):
        if anonymized:
            isik_areas(settings).ACCOUNTS = {
                **isik_areas(settings).ACCOUNTS,
                "DELETION_BACKEND": "isik.django.apps.accounts.backends.Anonymize",
            }
        name = asked(alice, capture=django_capture_on_commit_callbacks).file.name

        with django_capture_on_commit_callbacks(execute=True):
            deletion.delete_account(alice)

        assert not DataExport.objects.exists()
        assert not DataExport._meta.get_field("file").storage.exists(name)


def test_it_reads_as_whose_and_where(alice):
    assert str(DataExport(user=alice)) == f"{alice.pk} queued"


def frozen(monkeypatch, at):
    monkeypatch.setattr(exporting.timezone, "now", lambda: at)


class TestEdges:
    def test_allowed_the_moment_every_has_passed(self, alice, monkeypatch):
        last = DataExport.objects.create(user=alice, status=ExportStatus.READY)
        last.refresh_from_db()
        frozen(monkeypatch, last.created_at + timedelta(days=1))

        assert request_export(alice).status == ExportStatus.QUEUED

    def test_another_persons_one_on_its_way_holds_nothing(self, alice, bob):
        DataExport.objects.create(user=bob)

        assert request_export(alice).user == alice

    def test_downloaded_no_longer_the_moment_it_expires(self, alice, monkeypatch, django_capture_on_commit_callbacks):
        export = asked(alice, capture=django_capture_on_commit_callbacks)
        frozen(monkeypatch, export.expires_at)

        assert not may_download(alice, export)

    def test_only_the_export_asked_for_is_written(self, alice, bob):
        mine, theirs = DataExport.objects.create(user=alice), DataExport.objects.create(user=bob)

        build_export(mine.pk)

        theirs.refresh_from_db()
        assert theirs.status == ExportStatus.QUEUED

    def test_every_due_zip_swept_and_none_but_ready_ones(self, alice, bob):
        now = timezone.now()
        for user in (alice, bob):
            TestSwept.ready(None, user, now)
        DataExport.objects.create(user=alice, status=ExportStatus.FAILED, expires_at=now)

        assert sweep_exports(now) == (2, 0)
        assert DataExport.objects.filter(status=ExportStatus.FAILED).count() == 1

    def test_swept_as_of_now_given(self, alice):
        export = TestSwept.ready(None, alice, timezone.now())

        assert sweep_exports(timezone.now() - timedelta(hours=1)) == (0, 0)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY

    def test_every_stuck_build_given_up(self, alice, bob, settings, django_assert_num_queries):
        exports_setting(settings, GIVE_UP_AFTER=timedelta(hours=1))
        long_ago = timezone.now() - timedelta(days=1)
        for user in (alice, bob):
            DataExport.objects.create(user=user, status=ExportStatus.BUILDING, started_at=long_ago)
        # A ready one, begun long ago, isn't a build: none of its queries are made.
        done = DataExport.objects.create(user=alice, status=ExportStatus.READY, started_at=long_ago)
        DataExport.objects.filter(pk=done.pk).update(created_at=long_ago)

        with django_assert_num_queries(8):
            assert sweep_exports() == (0, 2)


class TestFindings:
    def test_one_never_picked_up_given_up_on(self, alice, bob, settings, heard, django_capture_on_commit_callbacks):
        exports_setting(settings, GIVE_UP_AFTER=timedelta(hours=1))
        now = timezone.now()
        lost = DataExport.objects.create(user=alice)
        waiting = DataExport.objects.create(user=bob)
        DataExport.objects.filter(pk=lost.pk).update(created_at=now - timedelta(hours=1))
        DataExport.objects.filter(pk=waiting.pk).update(created_at=now - timedelta(minutes=59))

        with django_capture_on_commit_callbacks(execute=True):
            assert sweep_exports(now) == (0, 1)

        lost.refresh_from_db()
        waiting.refresh_from_db()
        assert (lost.status, lost.error) == (
            ExportStatus.FAILED,
            "TimeoutError: It wasn't written within GIVE_UP_AFTER.",
        )
        assert waiting.status == ExportStatus.QUEUED
        assert heard == [(export_failed, DataExport, ExportStatus.FAILED)]
        assert request_export(alice).status == ExportStatus.QUEUED

    def test_staffs_stays_staffs_once_their_account_is_gone(self, alice, bob):
        carol = EmailUser.objects.create_user(username="carol", email="carol@example.com", password="pw")
        staffs = request_export(alice, asked_by=bob)
        DataExport.objects.filter(pk=staffs.pk).update(status=ExportStatus.READY)
        bob.delete()
        staffs.refresh_from_db()

        assert (staffs.asked_by, staffs.by_staff) == (None, True)
        assert request_export(alice).by_staff is False
        DataExport.objects.filter(user=alice, by_staff=False).update(status=ExportStatus.READY)
        with pytest.raises(ExportRefused) as refused:
            request_export(alice, asked_by=carol)
        assert refused.value.reason == "too_soon"

    def test_a_zip_that_cant_be_deleted_holds_back_no_other(self, alice, bob, monkeypatch, caplog):
        now = timezone.now()
        # The one that can't be deleted comes first - those after it are deleted all the same.
        stuck, due = TestSwept.ready(None, alice, now - timedelta(seconds=1)), TestSwept.ready(None, bob, now)
        storage = DataExport._meta.get_field("file").storage
        delete = storage.delete

        def refuse_one(name):
            if name == stuck.file.name:
                raise OSError("the bucket refused")
            delete(name)

        monkeypatch.setattr(storage, "delete", refuse_one)

        with caplog.at_level(logging.ERROR, logger="isik.django.apps.exports.exporting"):
            assert sweep_exports(now) == (1, 0)

        stuck.refresh_from_db()
        due.refresh_from_db()
        assert (stuck.status, stuck.file.name) == (ExportStatus.READY, f"exports/{stuck.pk}.zip")
        assert due.status == ExportStatus.EXPIRED
        assert caplog.records[0].getMessage() == f"The export {stuck.pk}'s zip couldn't be deleted."
        assert caplog.records[0].exc_info[0] is OSError


def test_building_while_its_zip_is_written(alice, monkeypatch, django_capture_on_commit_callbacks):
    written = exporting.conf.backend().write
    seen = []

    def write(self, export, out):
        seen.append(DataExport.objects.get(pk=export.pk).status)
        written(export, out)

    monkeypatch.setattr("isik.django.apps.exports.backends.Zip.write", write)

    asked(alice, capture=django_capture_on_commit_callbacks)

    assert seen == [ExportStatus.BUILDING]
