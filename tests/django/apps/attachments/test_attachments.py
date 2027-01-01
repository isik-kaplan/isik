"""Attachments: files in libraries, each library's rules, the uses each field writes, and sweeping the unused."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, models, transaction
from django.db.models import ProtectedError
from django.db.models.signals import post_delete, post_save
from django.test.utils import CaptureQueriesContext, isolate_apps
from django.utils import timezone

from isik.django.apps.attachments import files, libraries, uses
from isik.django.apps.attachments.fields import AttachmentField
from isik.django.apps.attachments.files import (
    add_to_library,
    delete_attachment,
    libraries_of,
    remove_from_library,
    rename_attachment,
    store_attachment,
    sweep_after,
    sweep_unused_attachments,
    upload_path,
)
from isik.django.apps.attachments.libraries import EVERY_LIBRARY, Library, declare_library, keys_of, library
from isik.django.apps.attachments.models import Attachment, AttachmentMembership, AttachmentUse
from isik.django.apps.attachments.swapping import (
    get_attachment_model,
    get_attachment_use_model,
    get_membership_model,
)
from isik.django.apps.attachments.uses import (
    allowed_libraries,
    attachment_problems,
    attachment_use_drift,
    sync_uses,
    uses_of,
)
from isik.django.apps.documents.models import Document, DocumentText
from tests.testapp.libraries import DRAFTS, LEGAL, SHARED
from tests.testapp.models import Brochure


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "private": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "private"), "base_url": "/private/"},
        },
    }
    return tmp_path


def stored(content=b"bytes", name=None, libraries=(SHARED,), content_type="image/png", **options):
    name = name or f"{content.decode()}.png"
    return store_attachment(ContentFile(content, name=name), libraries=libraries, content_type=content_type, **options)


def person(*permissions):
    return SimpleNamespace(has_perm=lambda permission: permission in permissions)


def body(*attachments):
    images = [{"type": "image", "attrs": {"attachment": str(each)}} for each in attachments]
    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": "x"}]}
    return {"format": "tiptap", "doc": {"type": "doc", "content": [paragraph, *images]}}


def text(*attachments, language="en"):
    version = Document.objects.create(key=f"doc-{language}-{len(attachments)}").new_draft()
    return DocumentText.objects.create(version=version, language=language, body=body(*attachments))


def shown(holder):
    return sorted(str(pk) for pk in uses_of(holder).values_list("attachment_id", flat=True))


def files_in(root):
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())


def refused(code):
    return pytest.raises(ValidationError, check=lambda error: error.code == code)


class TestTheModels:
    def test_the_getters_are_isik_s_unswapped(self):
        assert (get_attachment_model(), get_membership_model(), get_attachment_use_model()) == (
            Attachment,
            AttachmentMembership,
            AttachmentUse,
        )

    def test_its_bytes_through_its_storage(self, media):
        attachment = stored(b"hello", storage="private")

        assert str(attachment) == "hello.png"
        assert attachment.url == f"/private/attachments/{attachment.pk}/hello.png"
        with attachment.open() as file:
            assert file.read() == b"hello"
        with attachment.open("r") as file:
            assert file.read() == "hello"
        assert (media / "private" / attachment.path).read_bytes() == b"hello"


class TestLibraries:
    def test_one_declared_twice_is_refused(self):
        with pytest.raises(ImproperlyConfigured) as error:
            declare_library("legal")

        assert str(error.value) == "A library called legal is declared already."

    def test_each_rule_as_declared(self, monkeypatch):
        monkeypatch.setattr(libraries, "libraries", {})

        declared = declare_library(
            "x", label="X", add_permission="p", content_types=["a/b"], max_size=5, sweep_after=timedelta(1)
        )

        assert declared == Library("x", "X", "p", ("a/b",), 5, timedelta(1))
        assert libraries.libraries == {"x": declared}
        assert declare_library("y") == Library("y")
        assert str(declared) == "x"

    def test_one_never_declared_is_refused(self):
        with pytest.raises(ImproperlyConfigured, match="No library called nope is declared."):
            library("nope")

    def test_a_library_or_its_key(self):
        assert library("legal") is LEGAL
        assert library(LEGAL) is LEGAL
        assert keys_of([LEGAL, "shared"]) == {"legal", "shared"}
        assert keys_of(EVERY_LIBRARY) == {"legal", "shared", "drafts"}
        assert repr(EVERY_LIBRARY) == "EVERY_LIBRARY"

    def test_the_project_s_module_is_imported(self, settings, monkeypatch):
        from isik.django.conf import isik_areas

        imported = []
        monkeypatch.setattr("importlib.import_module", imported.append)
        libraries.import_libraries_module()
        isik_areas(settings).ATTACHMENTS = {}
        libraries.import_libraries_module()

        assert imported == ["tests.testapp.libraries"]


class TestStoring:
    def test_a_file_is_stored_with_what_it_is(self, media):
        attachment = stored(b"hello", alt="A greeting")

        saved = Attachment.objects.get()
        assert (saved.pk, saved.name, saved.alt, saved.size, saved.content_type) == (
            attachment.pk,
            "hello.png",
            "A greeting",
            5,
            "image/png",
        )
        assert (saved.storage, saved.path) == ("default", f"attachments/{attachment.pk}/hello.png")
        assert files_in(media) == [saved.path]
        assert libraries_of(saved) == {"shared"}

    def test_its_name_is_the_files_unless_given(self):
        assert stored(b"x", name="dir/photo.png").name == "photo.png"
        assert stored(b"y", name="a.png", libraries=[DRAFTS]).name == "a.png"
        assert store_attachment(ContentFile(b"z", name="z.png"), libraries=[], name="given.png").name == "given.png"

    def test_its_path_where_it_s_put(self):
        attachment = stored(b"x", upload_to="covers")
        called = stored(b"y", upload_to=lambda attachment, name: f"by-name/{name}")

        assert attachment.path == f"covers/{attachment.pk}/x.png"
        assert called.path == "by-name/y.png"
        assert upload_path("u", SimpleNamespace(pk="id"), "n") == "u/id/n"

    def test_its_content_type_is_the_upload_s_else_octet_stream(self):
        upload = SimpleUploadedFile("a.txt", b"one", content_type="text/plain")

        assert store_attachment(upload, libraries=[]).content_type == "text/plain"
        assert store_attachment(ContentFile(b"two", name="b"), libraries=[]).content_type == "application/octet-stream"

    @pytest.mark.parametrize("name", ["a/b.png", "a\\b.png", ".", ".."])
    def test_a_name_that_isn_t_one_is_refused(self, name, media):
        with refused("invalid_name"):
            store_attachment(ContentFile(b"x", name="x.png"), libraries=[], name=name)

        assert files_in(media) == []

    def test_in_each_library_it_s_put_in(self):
        attachment = stored(b"x", libraries=[LEGAL, "shared"])

        assert libraries_of(attachment) == {"legal", "shared"}
        assert sorted(attachment.memberships.values_list("library", "name")) == [
            ("legal", "x.png"),
            ("shared", "x.png"),
        ]

    def test_a_type_a_library_doesn_t_hold_is_refused(self, media):
        with refused("content_type") as error:
            stored(b"x", libraries=[SHARED, LEGAL], content_type="image/gif")

        assert error.value.message == "The library legal holds image/png, image/jpeg - not image/gif."
        assert (Attachment.objects.count(), files_in(media)) == (0, [])

    def test_a_file_too_big_for_a_library_is_refused(self, media):
        assert stored(b"x" * 1000, name="x.png", libraries=[LEGAL]).size == 1000

        with refused("size") as error:
            stored(b"y" * 1001, name="y.png", libraries=[LEGAL])

        assert error.value.message == "The library legal holds files of 1000 bytes at most - this is 1001."
        assert Attachment.objects.count() == 1

    def test_a_person_asks_each_library_s_permission(self, media):
        with pytest.raises(PermissionDenied, match="Changing what the library legal holds asks testapp.add_legal."):
            stored(b"x", libraries=[SHARED, LEGAL], by=person())

        assert files_in(media) == []
        assert stored(b"y", libraries=[LEGAL], by=person("testapp.add_legal")).size == 1
        assert stored(b"z", libraries=[SHARED], by=person()).size == 1

    def test_a_name_a_library_has_is_refused_ignoring_case(self, media):
        first = stored(b"x", name="Logo.png", libraries=[LEGAL])

        with refused("name_taken") as error:
            stored(b"y", name="logo.PNG", libraries=[SHARED, LEGAL])

        assert error.value.message == "The library legal has a file called logo.PNG already."
        assert list(Attachment.objects.all()) == [first]
        assert files_in(media) == [first.path]
        assert stored(b"z", name="logo.png", libraries=[SHARED]).name == "logo.png"


class TestTheDatabaseHoldsTheNames:
    def test_a_membership_s_name_is_its_attachment_s(self):
        attachment = stored(b"x", libraries=[])

        AttachmentMembership.objects.bulk_create(
            [AttachmentMembership(attachment=attachment, library="shared", name="whatever")]
        )

        assert AttachmentMembership.objects.get().name == "x.png"

    def test_a_rename_renames_its_memberships(self):
        attachment = stored(b"x", libraries=[SHARED, LEGAL])

        Attachment.objects.filter(pk=attachment.pk).update(name="y.png")

        assert set(attachment.memberships.values_list("name", flat=True)) == {"y.png"}

    def test_a_library_s_names_are_unique_whatever_writes(self):
        stored(b"x", name="a.png")
        other = stored(b"y", name="b.png")

        with pytest.raises(IntegrityError), transaction.atomic():
            Attachment.objects.filter(pk=other.pk).update(name="A.PNG")

    def test_a_library_holds_one_once(self):
        attachment = stored(b"x")

        with pytest.raises(IntegrityError), transaction.atomic():
            AttachmentMembership.objects.bulk_create([AttachmentMembership(attachment=attachment, library="shared")])

    def test_a_storage_keeps_one_file_at_each_path(self):
        attachment = stored(b"x")

        with pytest.raises(IntegrityError), transaction.atomic():
            Attachment.objects.bulk_create(
                [Attachment(name="n", storage="default", path=attachment.path, content_type="t", size=1)]
            )


class TestJoiningAndLeaving:
    def test_a_file_joins_a_library_under_its_rules(self):
        attachment = stored(b"x")

        add_to_library(attachment, LEGAL, by=person("testapp.add_legal"))

        assert libraries_of(attachment) == {"shared", "legal"}

    def test_joining_asks_its_permission_and_holds_its_rules(self):
        attachment = stored(b"x", content_type="image/gif")
        stored(b"y", name="X.png", libraries=[DRAFTS])

        with pytest.raises(PermissionDenied):
            add_to_library(attachment, LEGAL, by=person())
        with refused("content_type"):
            add_to_library(attachment, LEGAL)
        with refused("name_taken"):
            add_to_library(stored(b"z", name="x.PNG"), DRAFTS)
        with pytest.raises(ImproperlyConfigured):
            add_to_library(attachment, "nope")

        assert libraries_of(attachment) == {"shared"}

    def test_a_file_leaves_a_library(self):
        attachment = stored(b"x", libraries=[SHARED, LEGAL])

        remove_from_library(attachment, LEGAL, by=person("testapp.add_legal"))
        remove_from_library(attachment, "shared")

        assert libraries_of(attachment) == set()
        assert Attachment.objects.filter(pk=attachment.pk).exists()

    def test_leaving_asks_its_permission(self):
        attachment = stored(b"x", libraries=[LEGAL])

        with pytest.raises(PermissionDenied):
            remove_from_library(attachment, LEGAL, by=person())

        assert libraries_of(attachment) == {"legal"}

    def test_leaving_is_refused_while_a_use_reaches_it_through_that_library_alone(self):
        attachment = stored(b"x", libraries=[LEGAL, DRAFTS])
        brochure = Brochure.objects.create(cover=attachment)

        remove_from_library(attachment, DRAFTS)
        with refused("in_use") as error:
            remove_from_library(attachment, LEGAL)

        assert error.value.message == (
            f"Something reaches it through the library legal alone: testapp.Brochure {brochure.pk}'s cover shows it."
        )
        assert libraries_of(attachment) == {"legal"}

    def test_a_use_of_a_model_no_longer_installed_reaches_nothing(self):
        attachment = stored(b"x", libraries=[LEGAL, DRAFTS])
        Brochure.objects.create(cover=attachment)
        AttachmentUse.objects.update(holder_label="gone.brochure")

        remove_from_library(attachment, DRAFTS)
        remove_from_library(attachment, LEGAL)

        assert libraries_of(attachment) == set()

    def test_a_use_reaching_it_through_another_library_lets_it_leave(self):
        attachment = stored(b"x", libraries=[LEGAL, SHARED])
        Brochure.objects.create(cover=attachment)

        remove_from_library(attachment, LEGAL)

        assert libraries_of(attachment) == {"shared"}

    def test_leaving_locks_the_attachment(self):
        attachment = stored(b"x", libraries=[SHARED, DRAFTS])

        with CaptureQueriesContext(connection) as queries:
            remove_from_library(attachment, DRAFTS)

        assert any("FOR UPDATE" in query["sql"] for query in queries)


class TestRenaming:
    def test_its_name_and_path_and_bytes_move(self, media, django_capture_on_commit_callbacks):
        attachment = stored(b"hello", libraries=[SHARED, LEGAL])
        old = attachment.path

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            rename_attachment(attachment, "Greeting.png", by=person("testapp.add_legal"))

        saved = Attachment.objects.get()
        assert (saved.name, saved.path) == ("Greeting.png", f"attachments/{attachment.pk}/Greeting.png")
        assert (attachment.name, attachment.path) == (saved.name, saved.path)
        assert set(saved.memberships.values_list("name", flat=True)) == {"Greeting.png"}
        assert files_in(media) == sorted([old, saved.path])
        assert (media / saved.path).read_bytes() == b"hello"
        for callback in callbacks:
            callback()
        assert files_in(media) == [saved.path]

    def test_it_asks_each_library_s_permission_and_a_free_name(self, media):
        attachment = stored(b"x", libraries=[SHARED, LEGAL])
        stored(b"y", name="taken.png", libraries=[LEGAL])

        with pytest.raises(PermissionDenied):
            rename_attachment(attachment, "new.png", by=person())
        with refused("name_taken"):
            rename_attachment(attachment, "TAKEN.png")
        with refused("invalid_name"):
            rename_attachment(attachment, "a/b")

        assert Attachment.objects.get(pk=attachment.pk).name == "x.png"
        assert len(files_in(media)) == 2

    def test_its_own_name_in_another_case_is_free(self, media):
        attachment = stored(b"x")

        rename_attachment(attachment, "X.png")

        assert Attachment.objects.get().name == "X.png"

    def test_it_writes_its_name_and_path_alone(self, media):
        attachment = stored(b"x")
        Attachment.objects.filter(pk=attachment.pk).update(alt="Kept")

        rename_attachment(attachment, "y.png")

        assert (Attachment.objects.get().name, Attachment.objects.get().alt) == ("y.png", "Kept")

    def test_a_rename_refused_by_the_database_leaves_it_as_it_was(self, media, monkeypatch):
        attachment = stored(b"x")
        stored(b"y", name="taken.png")
        monkeypatch.setattr(files, "_name_free", lambda *args: None)

        with pytest.raises(IntegrityError):
            rename_attachment(attachment, "taken.png")

        assert (attachment.name, attachment.path) == ("x.png", f"attachments/{attachment.pk}/x.png")
        assert Attachment.objects.get(pk=attachment.pk).name == "x.png"
        assert attachment.path in files_in(media)
        assert f"attachments/{attachment.pk}/taken.png" not in files_in(media)


class TestDeleting:
    def test_one_unused_goes_with_its_bytes_once_that_commits(self, media, django_capture_on_commit_callbacks):
        attachment = stored(b"x", libraries=[LEGAL])

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            delete_attachment(attachment, by=person("testapp.add_legal"))

        assert not Attachment.objects.exists()
        assert not AttachmentMembership.objects.exists()
        assert files_in(media) == [attachment.path]
        callbacks[0]()
        assert files_in(media) == []

    def test_it_asks_each_library_s_permission(self):
        attachment = stored(b"x", libraries=[SHARED, LEGAL])

        with pytest.raises(PermissionDenied):
            delete_attachment(attachment, by=person())

        assert Attachment.objects.exists()

    def test_one_in_use_is_refused(self):
        attachment = stored(b"x")
        holder = text(attachment.pk)

        with refused("in_use") as error:
            delete_attachment(attachment)

        assert error.value.message == f"Something shows it: isik_documents.DocumentText {holder.pk}'s body shows it."

    def test_each_one_showing_it_named(self):
        attachment = stored(b"x")
        holders = [text(attachment.pk, language=language) for language in ("en", "tr")]

        with refused("in_use") as error:
            delete_attachment(attachment)

        lines = [f"isik_documents.DocumentText {holder.pk}'s body shows it." for holder in holders]
        assert error.value.message in {
            f"Something shows it: {' '.join(lines)}",
            f"Something shows it: {' '.join(lines[::-1])}",
        }
        with pytest.raises(ProtectedError):
            attachment.delete()


class TestUnusedSince:
    def unused_since(self, attachment):
        return Attachment.objects.get(pk=attachment.pk).unused_since

    def test_stamped_as_it_s_stored_and_cleared_while_it_s_shown(self):
        attachment = stored(b"x")
        stamped = self.unused_since(attachment)

        brochure = Brochure.objects.create(cover=attachment)
        assert stamped is not None
        assert self.unused_since(attachment) is None

        text(attachment.pk)
        brochure.delete()
        assert self.unused_since(attachment) is None

        DocumentText.objects.get().delete()
        assert self.unused_since(attachment) > stamped

    def test_a_use_moved_to_another_attachment(self):
        one, two = stored(b"1"), stored(b"2")
        brochure = Brochure.objects.create(cover=one)

        brochure.cover = two
        brochure.save()

        assert self.unused_since(one) is not None
        assert self.unused_since(two) is None
        AttachmentUse.objects.filter(attachment=two).update(attachment=one)
        assert self.unused_since(one) is None
        assert self.unused_since(two) is not None

    def test_it_moves_neither_the_row_nor_its_etag(self):
        attachment = stored(b"x")
        before = Attachment.objects.get(pk=attachment.pk).updated_at

        Brochure.objects.create(cover=attachment)

        assert Attachment.objects.get(pk=attachment.pk).updated_at == before


class TestSweeping:
    def aged(self, attachment, by):
        Attachment.objects.filter(pk=attachment.pk).update(unused_since=timezone.now() - by)
        return attachment

    def sweep(self, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            return sweep_unused_attachments()

    def test_how_long_each_libraries_files_stay(self):
        assert sweep_after([]) == timedelta(0)
        assert sweep_after(["drafts"]) == timedelta(0)
        assert sweep_after(["legal", "drafts"]) == timedelta(days=1)
        assert sweep_after(["legal", "shared"]) is None
        assert sweep_after(["legal", "nope"]) is None

    def test_one_in_no_library_goes_at_once_with_its_bytes(self, media, django_capture_on_commit_callbacks):
        attachment = stored(b"x", libraries=[])
        drafted = stored(b"y", libraries=[DRAFTS])

        assert self.sweep(django_capture_on_commit_callbacks) == 2

        assert not Attachment.objects.filter(pk__in=[attachment.pk, drafted.pk]).exists()
        assert files_in(media) == []

    def test_one_stays_its_libraries_longest_delay(self, django_capture_on_commit_callbacks):
        young = self.aged(stored(b"young", libraries=[LEGAL, DRAFTS]), timedelta(hours=23))
        old = self.aged(stored(b"old", libraries=[LEGAL, DRAFTS]), timedelta(days=1, seconds=1))

        assert self.sweep(django_capture_on_commit_callbacks) == 1

        assert list(Attachment.objects.all()) == [young]
        assert not Attachment.objects.filter(pk=old.pk).exists()

    def test_one_goes_the_moment_its_delay_ends(self, monkeypatch, django_capture_on_commit_callbacks):
        moment = timezone.now()
        monkeypatch.setattr(timezone, "now", lambda: moment)
        attachment = stored(b"due", libraries=[LEGAL, DRAFTS])
        Attachment.objects.filter(pk=attachment.pk).update(unused_since=moment - timedelta(days=1))

        assert self.sweep(django_capture_on_commit_callbacks) == 1

    def test_a_library_keeping_its_files_keeps_it(self, django_capture_on_commit_callbacks):
        self.aged(stored(b"kept", libraries=[LEGAL, SHARED]), timedelta(days=30))
        self.aged(stored(b"shared"), timedelta(days=30))

        assert self.sweep(django_capture_on_commit_callbacks) == 0
        assert Attachment.objects.count() == 2

    def test_a_library_never_declared_keeps_it(self, django_capture_on_commit_callbacks):
        attachment = stored(b"x", libraries=[DRAFTS])
        AttachmentMembership.objects.create(attachment=attachment, library="gone", name="x.png")

        assert self.sweep(django_capture_on_commit_callbacks) == 0

    def test_one_in_use_stays(self, django_capture_on_commit_callbacks):
        attachment = stored(b"x", libraries=[DRAFTS])
        Brochure.objects.create(cover=stored(b"y", libraries=[LEGAL, DRAFTS]))
        Brochure.objects.create(cover=attachment)

        assert self.sweep(django_capture_on_commit_callbacks) == 0

    def test_rows_another_sweep_holds_are_skipped(self):
        stored(b"x", libraries=[])

        with CaptureQueriesContext(connection) as queries:
            sweep_unused_attachments()

        assert any("SKIP LOCKED" in query["sql"] for query in queries)

    def test_its_bytes_go_only_once_it_commits(self, media, django_capture_on_commit_callbacks):
        attachment = stored(b"x", libraries=[])

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            sweep_unused_attachments()

        assert files_in(media) == [attachment.path]
        callbacks[0]()
        assert files_in(media) == []


class TestARichTextsUses:
    def test_a_saved_text_writes_what_it_shows(self):
        one, two = stored(b"1"), stored(b"2")

        holder = text(one.pk, two.pk)

        assert shown(holder) == sorted([str(one.pk), str(two.pk)])
        assert set(uses_of(holder).values_list("field", flat=True)) == {"body"}

    def test_a_change_writes_it_again(self):
        one, two, three = stored(b"1"), stored(b"2"), stored(b"3")
        holder = text(one.pk, two.pk)
        kept = uses_of(holder).get(attachment=two)

        holder.body = body(two.pk, three.pk)
        holder.save()

        assert shown(holder) == sorted([str(two.pk), str(three.pk)])
        assert uses_of(holder).get(attachment=two).pk == kept.pk

    def test_an_id_s_spelling_is_the_attachment(self):
        one = stored(b"1")

        holder = text(str(one.pk).upper())

        assert shown(holder) == [str(one.pk)]

    def test_a_null_document_shows_none(self):
        holder = text(stored(b"1").pk)

        holder.body = None
        sync_uses(holder, DocumentText._meta.get_field("body"))

        assert shown(holder) == []

    def test_a_deleted_text_takes_its_uses_a_cascade_too(self):
        text(stored(b"1").pk).delete()
        text(stored(b"2").pk, language="tr").version.delete()

        assert AttachmentUse.objects.count() == 0

    def test_each_row_its_own(self):
        one, two = stored(b"1"), stored(b"2")

        first, second = text(one.pk), text(two.pk, language="tr")

        assert (shown(first), shown(second)) == ([str(one.pk)], [str(two.pk)])

    def test_another_model_s_row_of_the_same_key_is_another_holder(self):
        one = stored(b"1")
        holder = text(one.pk)
        AttachmentUse.objects.create(
            attachment=stored(b"2"),
            holder_label=Document._meta.label_lower,
            holder_id=holder.pk,
            field="body",
        )

        assert shown(holder) == [str(one.pk)]

    def test_a_save_writes_its_field_s_uses_alone(self):
        holder = text(stored(b"1").pk)
        other = AttachmentUse.objects.create(
            attachment=stored(b"2"),
            holder_label=holder._meta.label_lower,
            holder_id=holder.pk,
            field="other",
        )

        holder.save()

        assert uses_of(holder, "other").get() == other
        assert uses_of(holder, "body").count() == 1

    def test_a_text_showing_attachments_that_don_t_exist_is_refused(self):
        version = Document.objects.create(key="k").new_draft()

        with pytest.raises(ValidationError) as error:
            DocumentText.objects.create(version=version, language="en", body=body("not-an-id", "0" * 32))

        assert error.value.message_dict == {
            "body": ["It shows attachments that don't exist: 00000000000000000000000000000000, not-an-id."]
        }

    def test_a_text_showing_one_in_none_of_its_libraries_is_refused(self):
        homeless = stored(b"1", libraries=[])
        version = Document.objects.create(key="k").new_draft()

        with pytest.raises(ValidationError) as error:
            DocumentText.objects.create(version=version, language="en", body=body(homeless.pk))

        assert error.value.message_dict == {
            "body": [f"It shows attachments in none of drafts, legal, shared: {homeless.pk}."]
        }


class TestTheProblemsOfShowing:
    def test_none_for_files_it_may_show(self):
        assert attachment_problems([stored(b"1").pk], {"shared"}) == []

    def test_each_kind_once(self):
        legal, private = stored(b"1", libraries=[LEGAL]), stored(b"2", storage="private")
        homeless = stored(b"3", libraries=[])

        assert attachment_problems(["nope", legal.pk, private.pk, homeless.pk], {"shared"}, {"default", "public"}) == [
            "It shows attachments that don't exist: nope.",
            f"It shows attachments in none of shared: {', '.join(sorted([str(legal.pk), str(homeless.pk)]))}.",
            f"It shows attachments kept outside default, public: {private.pk}.",
        ]

    def test_a_field_allowing_no_library(self):
        assert attachment_problems([stored(b"1").pk], set()) == [
            f"It shows attachments in none of no library: {Attachment.objects.get().pk}."
        ]

    def test_each_one_kept_outside_named(self):
        first, second = stored(b"1", storage="private"), stored(b"2", storage="private")

        assert attachment_problems([first.pk, second.pk], {"shared"}, {"default"}) == [
            f"It shows attachments kept outside default: {', '.join(sorted([str(first.pk), str(second.pk)]))}."
        ]

    def test_any_storage_unless_given(self):
        assert attachment_problems([stored(b"1", storage="private").pk], {"shared"}) == []


class TestAnAttachmentField:
    def test_a_saved_row_writes_its_use(self):
        attachment = stored(b"1")

        brochure = Brochure.objects.create(cover=attachment)

        assert shown(brochure) == [str(attachment.pk)]
        assert uses_of(brochure).get().field == "cover"

    def test_none_writes_none_and_a_change_moves_it(self):
        one, two = stored(b"1"), stored(b"2")
        brochure = Brochure.objects.create()
        assert shown(brochure) == []

        brochure.cover = one
        brochure.save()
        brochure.cover = two
        brochure.save()

        assert shown(brochure) == [str(two.pk)]

    def test_one_in_none_of_its_libraries_is_refused(self):
        drafted = stored(b"1", libraries=[DRAFTS])

        with pytest.raises(ValidationError) as error:
            Brochure(cover=drafted).full_clean()

        assert error.value.message_dict == {"cover": [f"It shows attachments in none of legal, shared: {drafted.pk}."]}

    @isolate_apps("tests.testapp")
    @pytest.mark.parametrize(
        "add",
        [
            lambda made, model: made.contribute_to_class(model, "extra", True),
            lambda made, model: made.contribute_to_class(model, "extra", private_only=True),
        ],
        ids=["positional", "keyword"],
    )
    def test_added_as_its_model_says(self, add, monkeypatch):
        monkeypatch.setattr(uses, "FOLLOWED", [])

        class Held(models.Model):
            class Meta:
                app_label = "testapp"

        made = AttachmentField()
        add(made, Held)

        assert made in Held._meta.private_fields
        assert made not in Held._meta.local_fields

    def test_it_protects_what_it_shows(self):
        attachment = stored(b"1")
        brochure = Brochure.objects.create(cover=attachment)

        with pytest.raises(ProtectedError):
            attachment.delete()
        brochure.delete()
        assert AttachmentUse.objects.count() == 0

    def test_what_it_takes_and_what_goes_into_a_migration(self):
        field = AttachmentField(
            attachment_libraries=["legal"],
            attachment_storage="private",
            attachment_upload_to="covers",
            attachment_storages=["public"],
        )
        field.set_attributes_from_name("cover")

        assert (field.attachment_storage, field.attachment_upload_to, field.attachment_storages) == (
            "private",
            "covers",
            {"private", "public"},
        )
        unset = AttachmentField()
        assert (unset.attachment_storage, unset.attachment_upload_to, unset.attachment_storages) == (
            "default",
            "attachments",
            None,
        )
        assert field.allowed_libraries() == {"legal"}
        name, path, args, kwargs = field.deconstruct()
        assert path == "isik.django.apps.attachments.fields.AttachmentField"
        assert kwargs == {"related_name": "+", "to": "isik_attachments.attachment"}
        assert AttachmentField(related_name="covers").remote_field.related_name == "covers"
        assert AttachmentField().allowed_libraries() == {"legal", "shared", "drafts"}

    def test_a_field_stores_into_its_storage_and_its_libraries_alone(self, media):
        field = Brochure._meta.get_field("cover")
        private = AttachmentField(
            attachment_libraries=[SHARED], attachment_storage="private", attachment_upload_to="covers"
        )
        private.set_attributes_from_name("cover")

        attachment = field.store(
            ContentFile(b"x", name="x.png"), attachment_libraries=[LEGAL], alt="a", content_type="image/png"
        )
        elsewhere = private.store(
            ContentFile(b"y", name="y.png"), attachment_libraries=[SHARED], name="z.png", by=person()
        )
        with refused("library") as error:
            field.store(ContentFile(b"z", name="z.png"), attachment_libraries=[LEGAL, DRAFTS])
        with refused("library") as both:
            private.store(ContentFile(b"z", name="z.png"), attachment_libraries=[LEGAL, DRAFTS])
        with pytest.raises(PermissionDenied):
            field.store(
                ContentFile(b"z", name="z.png"), attachment_libraries=[LEGAL], content_type="image/png", by=person()
            )

        assert (attachment.storage, attachment.path, attachment.alt) == (
            "default",
            f"attachments/{attachment.pk}/x.png",
            "a",
        )
        assert (elsewhere.storage, elsewhere.path, elsewhere.name, elsewhere.alt) == (
            "private",
            f"covers/{elsewhere.pk}/z.png",
            "z.png",
            "",
        )
        assert error.value.message == "cover shows files of legal, shared - not drafts."
        assert both.value.message == "cover shows files of shared - not drafts, legal."
        assert Attachment.objects.count() == 2

    def test_one_shown_from_a_storage_it_doesn_t_allow_is_refused(self):
        field = AttachmentField(attachment_libraries=[SHARED], attachment_storage="private", attachment_storages=[])

        field.refuse_outside([stored(b"1", storage="private").pk])
        with pytest.raises(ValidationError) as error:
            field.refuse_outside([stored(b"2").pk, stored(b"3", storage="private").pk, "gone"])

        assert [each.code for each in error.value.error_list] == ["attachment", "attachment"]

    def test_its_shown_ids(self):
        attachment = stored(b"1")

        assert Brochure._meta.get_field("cover").shown(Brochure(cover=attachment)) == {attachment.pk}
        assert Brochure._meta.get_field("cover").shown(Brochure()) == set()


class TestTheLibrariesAUseAllows:
    def test_its_field_s(self):
        assert allowed_libraries(Brochure, "cover") == {"legal", "shared"}
        assert allowed_libraries(DocumentText, "body") == {"legal", "shared", "drafts"}

    def test_every_one_for_a_field_or_model_gone_or_a_plain_one(self):
        assert allowed_libraries(Brochure, "gone") == {"legal", "shared", "drafts"}
        assert allowed_libraries(None, "cover") == {"legal", "shared", "drafts"}
        assert allowed_libraries(Brochure, "id") == {"legal", "shared", "drafts"}


class TestDrift:
    def test_none_when_they_agree(self):
        text(stored(b"1").pk)
        Brochure.objects.create(cover=stored(b"2"))

        assert attachment_use_drift() == []

    def test_a_text_changed_behind_its_saves(self):
        one, two = stored(b"1"), stored(b"2")
        holder = text(one.pk)
        DocumentText.objects.filter(pk=holder.pk).update(body=body(two.pk))

        assert attachment_use_drift() == [
            f"isik_documents.DocumentText {holder.pk}'s body shows other attachments than its uses say."
        ]
        assert shown(holder) == [str(one.pk)]

        assert len(attachment_use_drift(repair=True)) == 1
        assert shown(holder) == [str(two.pk)]
        assert attachment_use_drift() == []

    def test_another_field_s_or_model_s_uses_are_not_its_own(self):
        holder = text(stored(b"1").pk)
        holder_label = holder._meta.label_lower
        # Each in no library: outside any, were it the field's or the model's own.
        AttachmentUse.objects.create(
            attachment=stored(b"2", libraries=[]), holder_label=holder_label, holder_id=holder.pk, field="x"
        )
        AttachmentUse.objects.create(attachment=stored(b"3"), holder_label=holder_label, holder_id="gone", field="x")
        AttachmentUse.objects.create(
            attachment=stored(b"4", libraries=[]),
            holder_label=Document._meta.label_lower,
            holder_id="g",
            field="body",
        )

        assert attachment_use_drift() == []

    def test_uses_of_a_row_that_s_gone(self):
        text(stored(b"kept").pk, language="tr")
        holder = text(stored(b"1").pk)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM isik_document_text WHERE id = %s", [holder.pk])

        assert attachment_use_drift() == [
            f"isik_documents.DocumentText {holder.pk} is gone, and its body's uses are still there."
        ]
        assert AttachmentUse.objects.count() == 2

        attachment_use_drift(repair=True)

        assert AttachmentUse.objects.count() == 1

    def test_a_file_moved_out_of_its_field_s_libraries(self):
        attachment = stored(b"1", libraries=[LEGAL])
        brochure = Brochure.objects.create(cover=attachment)
        AttachmentMembership.objects.filter(attachment=attachment).update(library="drafts")

        stored(b"elsewhere", libraries=[LEGAL])

        assert attachment_use_drift(repair=True) == [
            f"testapp.Brochure {brochure.pk}'s cover shows {attachment.pk}, in none of its libraries."
        ]
        assert attachment_use_drift() != []

    def test_each_file_outside_in_holder_and_file_order(self):
        holders = [text(stored(language.encode()).pk, language=language) for language in ("en", "tr")]
        files = [stored(f"out{each}".encode(), libraries=[]) for each in range(3)]
        for holder, shown_files in ((holders[1], files[:1]), (holders[0], files[1:])):
            for each in reversed(shown_files):
                AttachmentUse.objects.create(
                    attachment=each, holder_label=holder._meta.label_lower, holder_id=holder.pk, field="body"
                )

        found = [line for line in attachment_use_drift() if "in none of" in line]

        label = "isik_documents.DocumentText"
        assert found == [
            f"{label} {holders[0].pk}'s body shows {files[1].pk}, in none of its libraries.",
            f"{label} {holders[0].pk}'s body shows {files[2].pk}, in none of its libraries.",
            f"{label} {holders[1].pk}'s body shows {files[0].pk}, in none of its libraries.",
        ]

    def test_a_library_never_declared(self):
        attachment = stored(b"1")
        for key in ("old", "older"):
            AttachmentMembership.objects.create(attachment=attachment, library=key, name="x")

        assert attachment_use_drift() == [
            "The library old holds files, and isn't declared.",
            "The library older holds files, and isn't declared.",
        ]

    def test_a_swapped_or_unmanaged_model_is_skipped(self, monkeypatch):
        class Unmanaged:
            class _meta:  # noqa: N801
                swapped = None
                managed = False

        class Swapped:
            class _meta:  # noqa: N801
                swapped = "owned.Text"
                managed = True

        holder = text(stored(b"1").pk)
        DocumentText.objects.filter(pk=holder.pk).update(body=body())
        monkeypatch.setattr(
            uses, "FOLLOWED", [(Unmanaged, None), (Swapped, None), (DocumentText, DocumentText._meta.get_field("body"))]
        )

        assert len(attachment_use_drift()) == 1


class TestFollowing:
    def test_a_model_s_saves_and_deletes_reach_each_field_it_follows(self, monkeypatch):
        class Holder:
            pass

        class Other:
            pass

        synced, removed = [], []
        body, title = SimpleNamespace(name="body"), SimpleNamespace(name="title")
        monkeypatch.setattr(uses, "FOLLOWED", [])
        monkeypatch.setattr(uses, "sync_uses", lambda instance, field: synced.append((instance, field.name)))
        monkeypatch.setattr(uses, "uses_of", lambda instance: SimpleNamespace(delete=lambda: removed.append(instance)))
        try:
            uses.follow(Holder, body)
            uses.follow(Holder, title)
            uses.follow(Other, body)
            post_save.send(Holder, instance="row")
            post_delete.send(Holder, instance="row")
        finally:
            for model in (Holder, Other):
                post_save.disconnect(uses._saved, sender=model)
                post_delete.disconnect(uses._deleted, sender=model)

        assert uses.FOLLOWED == [(Holder, body), (Holder, title), (Other, body)]
        assert synced == [("row", "body"), ("row", "title")]
        assert removed == ["row"]

    def test_other_models_signals_are_left_alone(self, monkeypatch):
        class Holder:
            pass

        class Unfollowed:
            pass

        monkeypatch.setattr(uses, "FOLLOWED", [])
        try:
            uses.follow(Holder, SimpleNamespace(name="body"))

            assert (post_save.has_listeners(Unfollowed), post_delete.has_listeners(Unfollowed)) == (False, False)
        finally:
            post_save.disconnect(uses._saved, sender=Holder)
            post_delete.disconnect(uses._deleted, sender=Holder)

    def test_an_abstract_model_s_field_is_not_followed(self, monkeypatch):
        followed = []
        monkeypatch.setattr(uses, "follow", lambda model, field: followed.append(model))
        field = AttachmentField()

        field.follow_uses(SimpleNamespace(_meta=SimpleNamespace(abstract=True)))
        field.follow_uses(concrete := SimpleNamespace(_meta=SimpleNamespace(abstract=False, apps=None)))

        assert followed == [concrete]


def test_a_use_is_written_once_per_field_and_attachment():
    holder = text(stored(b"1").pk)
    use = AttachmentUse.objects.get()

    with pytest.raises(IntegrityError):
        AttachmentUse.objects.bulk_create(
            [AttachmentUse(attachment=use.attachment, holder_label=use.holder_label, holder_id=holder.pk, field="body")]
        )


class TestTheSettings:
    def test_one_set_already_is_kept(self, settings):
        from isik.django.apps.attachments.swapping import set_defaults

        settings.ISIK_ATTACHMENTS_ATTACHMENT_MODEL = "owned.File"
        set_defaults()

        assert settings.ISIK_ATTACHMENTS_ATTACHMENT_MODEL == "owned.File"

    def test_each_from_isik_s_setting_else_isik_s_own(self, settings):
        from isik.django.apps.attachments.swapping import model_name, set_defaults

        for name in ("ATTACHMENT", "MEMBERSHIP", "USE"):
            delattr(settings, f"ISIK_ATTACHMENTS_{name}_MODEL")
        settings.ISIK = {"DJANGO": {"ATTACHMENTS": {"USE_MODEL": "owned.Use"}}}
        set_defaults()

        assert settings.ISIK_ATTACHMENTS_USE_MODEL == "owned.Use"
        assert model_name("ISIK_ATTACHMENTS_ATTACHMENT_MODEL") == "isik_attachments.Attachment"
        assert model_name("ISIK_ATTACHMENTS_MEMBERSHIP_MODEL") == "isik_attachments.AttachmentMembership"


class TestTheTriggers:
    def test_each_reads_its_models_tables(self):
        from isik.django.apps.attachments.triggers import NamedAsItsAttachment, NameKeptByMemberships, UnusedSince

        assert NamedAsItsAttachment(name="t").get_func(AttachmentMembership) == (
            'NEW."name" := (SELECT "name" FROM "isik_attachment" WHERE "id" = NEW."attachment_id"); RETURN NEW;'
        )
        assert NameKeptByMemberships(name="t").get_func(Attachment) == (
            'UPDATE "isik_attachment_membership" SET "name" = NEW."name" WHERE "attachment_id" = NEW."id"; RETURN NULL;'
        )
        assert UnusedSince(name="t").get_func(AttachmentUse) == (
            'IF TG_OP <> \'INSERT\' AND NOT EXISTS (SELECT 1 FROM "isik_attachment_use" WHERE "attachment_id" = '
            'OLD."attachment_id") THEN UPDATE "isik_attachment" SET "unused_since" = clock_timestamp() WHERE "id" = '
            'OLD."attachment_id"; END IF; IF TG_OP <> \'DELETE\' THEN UPDATE "isik_attachment" SET '
            '"unused_since" = NULL WHERE "id" = NEW."attachment_id"; END IF; RETURN NULL;'
        )

    def test_a_project_s_own_reads_its_own_and_one_swapped_out_isik_s(self, settings, monkeypatch):
        from isik.django.apps.attachments import triggers

        project = SimpleNamespace(_meta=SimpleNamespace(swapped=None))
        swapped = SimpleNamespace(_meta=SimpleNamespace(swapped="owned.File"))
        monkeypatch.setattr(triggers.apps, "get_model", lambda label: f"isik's {label}")

        settings.ISIK_ATTACHMENTS_USE_MODEL = "owned.Use"

        assert triggers._model(project, triggers.swapping.USE_MODEL) == "isik's owned.Use"
        assert triggers._model(swapped, triggers.swapping.USE_MODEL) == "isik's isik_attachments.AttachmentUse"


def test_an_attachment_field_left_empty_asks_nothing():
    Brochure._meta.get_field("cover").validate(None, Brochure())


class TestAUsesIndex:
    def test_isik_s_own_is_named_after_its_table(self):
        from isik.django.apps.attachments.models import AttachmentUse

        assert [(index.fields, index.name) for index in AttachmentUse._meta.indexes] == [
            (["attachment"], "isik_attachment_use_shown")
        ]

    @isolate_apps("tests.testapp")
    def test_one_on_a_long_table_is_fitted_inside_django_s_limit(self):
        from isik.django.apps.attachments.bases import AbstractAttachmentUse

        class Use(AbstractAttachmentUse):
            attachment = models.ForeignKey("isik_attachments.Attachment", on_delete=models.PROTECT)

            class Meta(AbstractAttachmentUse.Meta):
                app_label = "testapp"
                db_table = "attachments_attachmentuse"

        (index,) = Use._meta.indexes
        assert index.fields == ["attachment"]
        assert index.name.endswith("_shown")
        assert len(index.name) == 30
        assert Use._meta.original_attrs["indexes"] is Use._meta.indexes

    @isolate_apps("tests.testapp")
    def test_an_abstract_or_proxy_one_and_other_models_get_none(self):
        from isik.django.apps.attachments.bases import AbstractAttachmentUse
        from isik.django.apps.attachments.models import AttachmentUse

        class Base(AbstractAttachmentUse):
            class Meta(AbstractAttachmentUse.Meta):
                app_label = "testapp"
                abstract = True

        class Proxy(AttachmentUse):
            class Meta:
                app_label = "testapp"
                proxy = True

        class Other(models.Model):
            class Meta:
                app_label = "testapp"

        assert (Base._meta.indexes, Proxy._meta.indexes, Other._meta.indexes) == ([], [], [])
