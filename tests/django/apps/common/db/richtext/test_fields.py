"""RichTextField: the value it stores, what its validate() refuses, and its format's work through it."""

import os

import pytest
from django.core.exceptions import ValidationError
from django.db import models
from django.test.utils import isolate_apps

from isik.django.apps.common.db.richtext import ProseMirror, RichTextField, Tiptap
from isik.django.conf import isik_areas


FIXTURES = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "fixtures")
TIPTAP = Tiptap(schema_path=os.path.join(FIXTURES, "richtext_tiptap_schema.json"))
DOC = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Hi *there*"}]}]}


def field(**kwargs):
    made = RichTextField(format=TIPTAP, **kwargs)
    made.set_attributes_from_name("body")
    return made


class TestTheValue:
    def test_wrapped_with_its_format_s_tag(self):
        assert field().wrap(DOC) == {"format": "tiptap", "doc": DOC}
        assert RichTextField(format=ProseMirror()).wrap(DOC) == {"format": "prosemirror", "doc": DOC}

    def test_its_doc_read_back(self):
        assert field().doc({"format": "tiptap", "doc": DOC}) is DOC

    @pytest.mark.parametrize(
        "value",
        [
            DOC,
            "text",
            {"format": "prosemirror", "doc": DOC},
            {"format": "tiptap"},
            {"doc": DOC},
            {"format": "tiptap", "doc": DOC, "extra": 1},
        ],
    )
    def test_anything_else_is_refused(self, value):
        with pytest.raises(ValidationError) as refused:
            field().doc(value)

        assert refused.value.messages == ['A rich text value is {"format": "tiptap", "doc": {...}}.']
        assert refused.value.code == "invalid_rich_text"


class TestValidating:
    def test_a_document_of_its_format_passes(self):
        field().validate({"format": "tiptap", "doc": DOC}, None)

    def test_one_its_schema_refuses_is_refused(self):
        with pytest.raises(ValidationError) as refused:
            field().validate({"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "nothing"}]}}, None)

        assert refused.value.code == "invalid_document"

    def test_a_value_of_another_shape_is_refused(self):
        with pytest.raises(ValidationError) as refused:
            field().validate(DOC, None)

        assert refused.value.code == "invalid_rich_text"

    def test_none_is_left_to_null(self):
        field(null=True, blank=True).validate(None, None)
        with pytest.raises(ValidationError) as refused:
            field().validate(None, None)
        assert refused.value.code == "null"


class TestItsFormat:
    def test_given_its_used(self):
        assert field().format is TIPTAP

    def test_unset_its_the_project_s(self, settings):
        isik_areas(settings).RICHTEXT = {"FORMAT": "tests.django.apps.common.db.richtext.test_fields.TIPTAP"}

        assert RichTextField().format is TIPTAP

    def test_where_its_uploads_go(self):
        given = RichTextField(
            format=TIPTAP, attachment_storage="private", attachment_upload_to="files", attachment_storages=["public"]
        )
        unset = RichTextField(format=TIPTAP)

        assert (given.attachment_storage, given.attachment_upload_to, given.attachment_storages) == (
            "private",
            "files",
            {"private", "public"},
        )
        assert (unset.attachment_storage, unset.attachment_upload_to, unset.attachment_storages) == (
            "default",
            "attachments",
            None,
        )

    def test_neither_it_nor_its_attachment_options_go_into_a_migration(self):
        name, path, args, kwargs = RichTextField(
            format=TIPTAP,
            attachment_libraries=["legal"],
            attachment_storage="private",
            attachment_upload_to="files",
            attachment_storages=["public"],
            null=True,
        ).deconstruct()

        assert path == "isik.django.apps.common.db.richtext.fields.RichTextField"
        assert kwargs == {"null": True}

    def test_its_work_through_the_value(self):
        value = {"format": "tiptap", "doc": DOC}

        assert field().to_markdown(value) == "Hi \\*there\\*"
        assert field().from_markdown("Hi \\*there\\*") == value
        assert field().to_text(value) == "Hi *there*"
        image = {"type": "doc", "content": [{"type": "image", "attrs": {"attachment": "a"}}]}
        assert field().references({"format": "tiptap", "doc": image}, "attachment") == ["a"]

    def test_a_verbose_name_given_first_is_kept(self):
        assert RichTextField("Body text").verbose_name == "Body text"

    def test_validating_passes_the_row_on(self, monkeypatch):
        seen = []
        monkeypatch.setattr(models.JSONField, "validate", lambda field, value, row: seen.append(row))

        field().validate({"format": "tiptap", "doc": DOC}, "row")

        assert seen == ["row"]

    def test_described(self):
        assert str(RichTextField.description) == "A rich text document"


class TestFollowingAttachments:
    def test_a_model_a_migration_s_state_renders_is_not(self, monkeypatch):
        from django.apps import apps
        from django.db.migrations.state import ProjectState

        from isik.django.apps.attachments import uses

        monkeypatch.setattr(uses, "FOLLOWED", [])

        rendered = ProjectState.from_apps(apps).apps

        assert rendered.get_model("testapp", "Brochure")._meta.get_field("cover").attachment_libraries
        assert rendered.get_model("isik_documents", "DocumentText")._meta.get_field("body")
        assert uses.FOLLOWED == []

    @isolate_apps("tests.testapp")
    def test_a_concrete_model_s_field_is_followed(self, monkeypatch):
        from isik.django.apps.attachments import uses

        followed = []
        monkeypatch.setattr(uses, "follow", lambda model, field: followed.append((model, field.name)))

        class Held(models.Model):
            body = RichTextField(format=TIPTAP, attachment_libraries=["legal"])

            class Meta:
                app_label = "testapp"

        class Abstract(models.Model):
            body = RichTextField(format=TIPTAP, attachment_libraries=["legal"])

            class Meta:
                abstract = True
                app_label = "testapp"

        class Plain(models.Model):
            body = RichTextField(format=TIPTAP)

            class Meta:
                app_label = "testapp"

        assert followed == [(Held, "body")]
        assert Held._meta.get_field("body") in Held._meta.local_fields
        assert Held._meta.get_field("body").attachments is True
        assert Plain._meta.get_field("body").attachments is False

    @isolate_apps("tests.testapp")
    @pytest.mark.parametrize(
        "add",
        [
            lambda made, model: made.contribute_to_class(model, "extra", True),
            lambda made, model: made.contribute_to_class(model, "extra", private_only=True),
        ],
        ids=["positional", "keyword"],
    )
    def test_added_as_its_model_says(self, add):
        class Held(models.Model):
            class Meta:
                app_label = "testapp"

        made = RichTextField(format=TIPTAP)
        add(made, Held)

        assert made in Held._meta.private_fields
        assert made not in Held._meta.local_fields
