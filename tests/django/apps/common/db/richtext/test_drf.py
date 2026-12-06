"""A rich text value through a serializer: refused as its model field refuses it."""

import pytest
from rest_framework import serializers

from isik.django.apps.common.db.richtext import RichTextField, Tiptap
from isik.django.apps.common.db.richtext.drf import RichTextModelSerializerMixin, RichTextSerializerField
from isik.django.apps.documents.models import DocumentText


DOC = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "hi"}]}]}


class TextSerializer(RichTextModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = DocumentText
        fields = ["language", "body"]


def body_errors(value):
    serializer = TextSerializer(data={"language": "en", "body": value})
    serializer.is_valid()
    return serializer.errors.get("body")


@pytest.mark.django_db
class TestOnAModelSerializer:
    def test_each_rich_text_field_is_one(self):
        serializer = TextSerializer()
        field = serializer.fields["body"]

        assert isinstance(field, RichTextSerializerField)
        assert field.model_field is DocumentText._meta.get_field("body")
        assert field.parent is serializer

    def test_a_document_of_its_format_passes(self):
        assert body_errors({"format": "tiptap", "doc": DOC}) is None

    def test_another_shape_is_a_400(self):
        assert body_errors(DOC) == ['A rich text value is {"format": "tiptap", "doc": {...}}.']

    def test_one_its_schema_refuses_is_a_400(self):
        [error] = body_errors({"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "nothing"}]}})

        assert error.startswith("Not a Tiptap document: ")

    def test_one_showing_a_missing_attachment_is_a_400(self):
        image = {"type": "doc", "content": [{"type": "image", "attrs": {"attachment": "gone"}}]}

        assert body_errors({"format": "tiptap", "doc": image}) == ["It shows attachments that don't exist: gone."]


def test_given_a_field_it_checks_by_that_one():
    field = RichTextSerializerField(model_field=RichTextField(format=Tiptap(), null=True), allow_null=True)
    field.bind("body", serializers.Serializer())

    assert field.run_validation(None) is None
    with pytest.raises(serializers.ValidationError):
        field.run_validation({"format": "prosemirror", "doc": DOC})
