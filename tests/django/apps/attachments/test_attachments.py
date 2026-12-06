"""Attachments: storing a file once, the uses each rich text writes, and sweeping the unused."""

import hashlib
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.db.models import ProtectedError
from django.db.models.signals import post_delete, post_save
from django.test.utils import CaptureQueriesContext

from isik.django.apps.attachments import files, uses
from isik.django.apps.attachments.bases import attachment_path
from isik.django.apps.attachments.files import store_attachment, sweep_unused_attachments
from isik.django.apps.attachments.models import Attachment, AttachmentUse
from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model
from isik.django.apps.attachments.uses import attachment_use_drift, missing_attachments, sync_uses, uses_of
from isik.django.apps.documents.models import Document, DocumentText


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def stored(content=b"bytes", name="a.png"):
    return store_attachment(ContentFile(content, name=name), content_type="image/png")


def body(*attachments):
    images = [{"type": "image", "attrs": {"attachment": str(each)}} for each in attachments]
    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": "x"}]}
    return {"format": "tiptap", "doc": {"type": "doc", "content": [paragraph, *images]}}


def text(*attachments, language="en"):
    version = Document.objects.create(key=f"doc-{language}-{len(attachments)}").new_draft()
    return DocumentText.objects.create(version=version, language=language, body=body(*attachments))


def shown(holder):
    return sorted(str(pk) for pk in uses_of(holder).values_list("attachment_id", flat=True))


class TestTheModels:
    def test_the_getters_are_isik_s_unswapped(self):
        assert get_attachment_model() is Attachment
        assert get_attachment_use_model() is AttachmentUse

    def test_a_file_is_stored_by_its_bytes(self):
        attachment = Attachment(sha256="ab" + "c" * 62)

        assert attachment_path(attachment, "Photo.PNG") == f"attachments/ab/ab{'c' * 62}.png"
        assert attachment_path(attachment, "noext") == f"attachments/ab/ab{'c' * 62}"


class TestStoring:
    def test_a_file_is_stored_with_what_it_is(self, media):
        attachment = stored(b"hello")

        assert attachment.sha256 == hashlib.sha256(b"hello").hexdigest()
        assert attachment.size == 5
        assert attachment.content_type == "image/png"
        assert attachment.file.name == attachment_path(attachment, "a.png")
        assert (media / attachment.file.name).read_bytes() == b"hello"
        assert Attachment.objects.get().pk == attachment.pk

    def test_the_same_bytes_are_stored_once(self, django_assert_num_queries):
        first = stored(b"same", name="one.png")

        with django_assert_num_queries(1):
            assert stored(b"same", name="two.jpg") == first
        assert Attachment.objects.count() == 1

    def test_its_size_counts_every_chunk(self):
        assert stored(b"x" * (ContentFile.DEFAULT_CHUNK_SIZE + 1)).size == ContentFile.DEFAULT_CHUNK_SIZE + 1

    def test_its_content_type_is_the_upload_s_else_octet_stream(self):
        upload = SimpleUploadedFile("a.txt", b"one", content_type="text/plain")

        assert store_attachment(upload).content_type == "text/plain"
        assert store_attachment(ContentFile(b"two", name="b")).content_type == "application/octet-stream"

    def test_bytes_stored_meanwhile_by_another_upload_are_that_one(self, monkeypatch, media):
        other = stored(b"raced")
        real = Attachment.objects.filter

        class Missed:
            def first(self):
                return None

        # The first look misses the other upload's row; the insert then meets it.
        calls = []
        monkeypatch.setattr(
            Attachment.objects,
            "filter",
            lambda *args, **kwargs: (calls.append(1), Missed())[1] if not calls else real(*args, **kwargs),
        )

        assert store_attachment(ContentFile(b"raced", name="b.png")) == other
        assert sorted(path.name for path in media.rglob("*") if path.is_file()) == [other.file.name.split("/")[-1]]

    def test_a_save_refused_for_anything_else_is_raised(self, monkeypatch, media):
        with pytest.raises(ValidationError) as refused:
            store_attachment(ContentFile(b"x", name="a.png"), content_type="t" * 300)

        assert "content_type" in refused.value.message_dict
        assert not Attachment.objects.exists()
        assert [path for path in media.rglob("*") if path.is_file()] == []


class TestUses:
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

    def test_a_deleted_text_takes_its_uses(self):
        holder = text(stored(b"1").pk)

        holder.delete()

        assert AttachmentUse.objects.count() == 0

    def test_a_cascade_takes_them_too(self):
        holder = text(stored(b"1").pk)

        holder.version.delete()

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
            holder_type=ContentType.objects.get_for_model(Document),
            holder_id=holder.pk,
            field="body",
        )

        assert shown(holder) == [str(one.pk)]

    def test_a_save_writes_its_field_s_uses_alone(self):
        holder = text(stored(b"1").pk)
        other = AttachmentUse.objects.create(
            attachment=stored(b"2"),
            holder_type=ContentType.objects.get_for_model(holder),
            holder_id=holder.pk,
            field="other",
        )

        holder.save()

        assert uses_of(holder, "other").get() == other

    def test_one_field_s_uses_alone(self):
        holder = text(stored(b"1").pk)

        assert uses_of(holder, "body").count() == 1
        assert uses_of(holder, "other").count() == 0

    def test_an_attachment_in_use_cant_be_deleted(self):
        attachment = stored(b"1")
        text(attachment.pk)

        with pytest.raises(ProtectedError):
            attachment.delete()

    def test_a_text_showing_an_attachment_that_doesnt_exist_is_refused(self):
        version = Document.objects.create(key="k").new_draft()

        with pytest.raises(ValidationError) as refused:
            DocumentText.objects.create(version=version, language="en", body=body("not-an-id", "0" * 32))

        assert refused.value.message_dict == {
            "body": ["It shows attachments that don't exist: 00000000000000000000000000000000, not-an-id."]
        }
        assert refused.value.error_dict["body"][0].code == "missing_attachment"

    def test_missing_attachments_are_those_naming_none(self):
        real = stored(b"1")

        assert missing_attachments([str(real.pk), "nope", "1" * 32]) == ["1" * 32, "nope"]
        assert missing_attachments([]) == []


class TestDrift:
    def test_none_when_they_agree(self):
        text(stored(b"1").pk)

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

    def test_another_field_s_uses_are_not_its_own(self):
        holder = text(stored(b"1").pk)
        holder_type = ContentType.objects.get_for_model(holder)
        AttachmentUse.objects.create(
            attachment=stored(b"2"), holder_type=holder_type, holder_id=holder.pk, field="other"
        )
        AttachmentUse.objects.create(attachment=stored(b"3"), holder_type=holder_type, holder_id="gone", field="other")

        assert attachment_use_drift() == []

    def test_another_model_s_uses_are_not_its_own(self):
        holder_type = ContentType.objects.get_for_model(Document)
        AttachmentUse.objects.create(attachment=stored(b"1"), holder_type=holder_type, holder_id="gone", field="body")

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


class TestSweeping:
    def test_an_unused_old_attachment_goes_with_its_file(self, media, django_capture_on_commit_callbacks):
        attachment = stored(b"old")
        path = media / attachment.file.name

        with django_capture_on_commit_callbacks(execute=True):
            assert sweep_unused_attachments(timedelta(0)) == 1

        assert not Attachment.objects.exists()
        assert not path.exists()

    def test_rows_another_sweep_holds_are_skipped(self):
        stored(b"old")

        with CaptureQueriesContext(connection) as queries:
            sweep_unused_attachments(timedelta(0))

        assert any("SKIP LOCKED" in query["sql"] for query in queries)

    def test_a_young_one_stays(self):
        stored(b"young")

        assert sweep_unused_attachments(timedelta(hours=1)) == 0
        assert Attachment.objects.count() == 1

    def test_one_in_use_stays(self, django_capture_on_commit_callbacks):
        attachment = stored(b"used")
        text(attachment.pk)
        stored(b"unused")

        with django_capture_on_commit_callbacks(execute=True):
            assert sweep_unused_attachments(timedelta(0)) == 1

        assert list(Attachment.objects.all()) == [attachment]

    def test_its_files_go_only_once_it_commits(self, media, django_capture_on_commit_callbacks):
        path = media / stored(b"old").file.name

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            sweep_unused_attachments(timedelta(0))

        assert path.exists()
        callbacks[0]()
        assert not path.exists()


def test_a_use_is_written_once_per_text_and_attachment():
    holder = text(stored(b"1").pk)
    use = AttachmentUse.objects.get()

    with pytest.raises(IntegrityError):
        AttachmentUse.objects.bulk_create(
            [AttachmentUse(attachment=use.attachment, holder_type=use.holder_type, holder_id=holder.pk, field="body")]
        )


def test_storing_reads_through_files_module():
    assert files.store_attachment is store_attachment


class TestTheSettings:
    def test_one_set_already_is_kept(self, settings):
        from isik.django.apps.attachments.swapping import set_defaults

        settings.ISIK_ATTACHMENTS_ATTACHMENT_MODEL = "owned.File"
        set_defaults()

        assert settings.ISIK_ATTACHMENTS_ATTACHMENT_MODEL == "owned.File"

    def test_each_from_isik_s_setting_else_isik_s_own(self, settings):
        from isik.django.apps.attachments.swapping import model_name, set_defaults

        del settings.ISIK_ATTACHMENTS_ATTACHMENT_MODEL
        del settings.ISIK_ATTACHMENTS_USE_MODEL
        settings.ISIK = {"DJANGO": {"ATTACHMENTS": {"USE_MODEL": "owned.Use"}}}
        set_defaults()

        assert settings.ISIK_ATTACHMENTS_USE_MODEL == "owned.Use"
        assert model_name("ISIK_ATTACHMENTS_ATTACHMENT_MODEL") == "isik_attachments.Attachment"
