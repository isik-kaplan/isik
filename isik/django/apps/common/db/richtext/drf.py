"""
`RichTextSerializerField` - a rich text value in a serializer, refused as its model field's `validate()` refuses it -
and `RichTextModelSerializerMixin`, giving every `RichTextField` of a `ModelSerializer`'s model one:

    class PageSerializer(RichTextModelSerializerMixin, BaseModelSerializer):
        class Meta:
            model = Page
            fields = ["id", "body"]
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.serializers import ModelSerializer

from isik.django.apps.common.db.richtext.fields import RichTextField


class RichTextSerializerField(serializers.JSONField):
    """
    A `{"format": ..., "doc": {...}}` value, checked by `model_field` - a `RichTextField` - or, unset, by the field of
    the serializer's model it's bound to: a 400 for a document of another format, one its schema refuses, or one
    showing attachments that don't exist.
    """

    def __init__(self, *, model_field=None, **kwargs):
        self.model_field = model_field
        super().__init__(**kwargs)

    def bind(self, field_name, parent):
        super().bind(field_name, parent)
        if self.model_field is None:
            self.model_field = parent.Meta.model._meta.get_field(self.source)

    def run_validation(self, data=serializers.empty):
        value = super().run_validation(data)
        if value is None:
            return value
        try:
            self.model_field.validate(value, None)
        except DjangoValidationError as refused:
            raise serializers.ValidationError(refused.messages) from refused
        return value


class RichTextModelSerializerMixin:
    """Mix in before `ModelSerializer` - it wins the `serializer_field_mapping` lookup - so each `RichTextField` of the
    model is a `RichTextSerializerField`."""

    serializer_field_mapping = {**ModelSerializer.serializer_field_mapping, RichTextField: RichTextSerializerField}
