"""The attachments and documents the project's own - uses, freezing and drafts all on its tables, never isik's."""

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, connection, transaction

from isik.django.apps.attachments.files import rename_attachment, store_attachment
from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model, get_membership_model
from isik.django.apps.attachments.uses import uses_of
from isik.django.apps.documents.swapping import get_document_model, get_document_text_model, get_document_version_model
from tests_swapped.owned import models as owned


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


def body(attachment):
    image = {"type": "image", "attrs": {"attachment": str(attachment.pk)}}
    return {"format": "tiptap", "doc": {"type": "doc", "content": [image]}}


def test_the_getters_are_the_project_s_and_isik_s_have_no_tables():
    assert get_attachment_model() is owned.Attachment
    assert get_membership_model() is owned.AttachmentMembership
    assert get_attachment_use_model() is owned.AttachmentUse
    assert (get_document_model(), get_document_version_model(), get_document_text_model()) == (
        owned.LegalDocument,
        owned.LegalVersion,
        owned.LegalText,
    )
    tables = set(connection.introspection.table_names())
    isiks = {"isik_attachment", "isik_attachment_membership", "isik_attachment_use", "isik_document"}
    assert not isiks & tables


def test_a_text_s_uses_are_the_project_s_and_its_published_version_frozen():
    attachment = store_attachment(ContentFile(b"png", name="a.png"), libraries=["legal"])
    assert isinstance(attachment, owned.Attachment)
    assert owned.Attachment.objects.get().unused_since is not None
    draft = owned.LegalDocument.objects.create(kind="legal", key="terms").new_draft()
    text = owned.LegalText.objects.create(version=draft, language="en", body=body(attachment))

    assert list(uses_of(text).values_list("attachment_id", flat=True)) == [attachment.pk]
    # The triggers keep the project's own tables: a use clears its unused_since, a rename its memberships' names.
    assert owned.Attachment.objects.get().unused_since is None
    rename_attachment(attachment, "b.png")
    assert list(owned.AttachmentMembership.objects.values_list("library", "name")) == [("legal", "b.png")]

    draft.publish()
    text.language = "tr"
    with pytest.raises(IntegrityError, match="frozen"), transaction.atomic():
        text.save()

    second = draft.new_draft()
    assert [each.language for each in second.texts.all()] == ["en"]
    assert owned.LegalVersion.pgh_event_model.objects.filter(pgh_obj=draft, status="published").exists()


def test_a_key_is_unique_in_its_kind_alone():
    owned.LegalDocument.objects.create(kind="legal", key="terms")
    owned.LegalDocument.objects.create(kind="help", key="terms")

    with pytest.raises(ValidationError):
        owned.LegalDocument.objects.create(kind="legal", key="terms")
    with pytest.raises(IntegrityError, match="owned_one_key_per_kind"), transaction.atomic():
        owned.LegalDocument.objects.bulk_create([owned.LegalDocument(kind="legal", key="terms")])


def variables_body():
    named = [{"type": "variable", "attrs": {"name": "label"}}, {"type": "variable", "attrs": {"name": "status"}}]
    return {"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "paragraph", "content": named}]}}


def test_publishing_freezes_each_text_s_variables_as_published_and_a_new_draft_freezes_its_own():
    draft = owned.LegalDocument.objects.create(kind="legal", key="terms").new_draft()
    text = owned.LegalText.objects.create(version=draft, language="en", body=variables_body())
    assert owned.LegalText.objects.get(pk=text.pk).body_variables is None

    draft.publish()
    second = draft.new_draft()

    assert owned.LegalText.objects.get(pk=text.pk).body_variables["values"] == {"label": "1", "status": "published"}
    copied = second.texts.get()
    assert copied.body_variables is None
    second.publish()
    assert owned.LegalText.objects.get(pk=copied.pk).body_variables["values"] == {"label": "2", "status": "published"}
    assert str(owned.LegalText._meta.get_field("body_variables").verbose_name) == "body's frozen variables"
