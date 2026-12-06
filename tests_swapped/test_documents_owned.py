"""The attachments and documents the project's own - uses, freezing and drafts all on its tables, never isik's."""

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, connection, transaction

from isik.django.apps.attachments.files import store_attachment
from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model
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
    assert get_attachment_use_model() is owned.AttachmentUse
    assert (get_document_model(), get_document_version_model(), get_document_text_model()) == (
        owned.LegalDocument,
        owned.LegalVersion,
        owned.LegalText,
    )
    tables = set(connection.introspection.table_names())
    assert not {"isik_attachment", "isik_attachment_use", "isik_document", "isik_document_version"} & tables


def test_a_text_s_uses_are_the_project_s_and_its_published_version_frozen():
    attachment = store_attachment(ContentFile(b"png", name="a.png"))
    assert isinstance(attachment, owned.Attachment)
    draft = owned.LegalDocument.objects.create(kind="legal", key="terms").new_draft()
    text = owned.LegalText.objects.create(version=draft, language="en", body=body(attachment))

    assert list(uses_of(text).values_list("attachment_id", flat=True)) == [attachment.pk]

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
