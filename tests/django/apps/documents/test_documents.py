"""Documents: labelled versions, drafts that change freely, published versions frozen - texts and all."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.test.utils import isolate_apps

from isik.django.apps.common.db.richtext.variables import VariableSnapshotField
from isik.django.apps.documents import bases
from isik.django.apps.documents.choices import Status
from isik.django.apps.documents.models import Document, DocumentText, DocumentVersion
from isik.django.apps.documents.swapping import (
    get_document_model,
    get_document_text_model,
    get_document_version_model,
)
from isik.django.apps.documents.versioning import INTEGER, SEMVER


pytestmark = pytest.mark.django_db


def body(words):
    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": words}]}
    return {"format": "tiptap", "doc": {"type": "doc", "content": [paragraph]}}


@pytest.fixture
def document():
    return Document.objects.create(key="terms")


def refused():
    return pytest.raises(IntegrityError, match="frozen")


def test_the_getters_are_isik_s_unswapped():
    assert (get_document_model(), get_document_version_model(), get_document_text_model()) == (
        Document,
        DocumentVersion,
        DocumentText,
    )


class TestDrafts:
    def test_a_document_s_drafts_are_labelled_on(self, document):
        first = document.new_draft(note="first")
        second = document.new_draft(label="", requires_reacceptance=False)

        assert (first.label, first.note, first.status, first.requires_reacceptance) == (
            "1",
            "first",
            Status.DRAFT,
            True,
        )
        assert (second.label, second.note, second.requires_reacceptance) == ("2", "", False)
        assert second.texts.count() == 0
        assert DocumentVersion.objects.get(pk=second.pk).requires_reacceptance is False

    def test_a_label_given_is_its_scheme_s_and_comes_after_every_version_drafts_too(self, document):
        document.new_draft(label="3")

        with pytest.raises(ValidationError) as refused:
            document.new_draft(label="03")
        assert refused.value.code == "label"
        for label in ("3", "2"):
            with pytest.raises(ValidationError) as refused:
                document.new_draft(label=label)
            assert refused.value.messages == [f"A new version comes after every other - {label} doesn't come after 3."]
            assert refused.value.code == "label_not_higher"

        assert document.new_draft(label="10").label == "10"
        with pytest.raises(ValidationError, match="9 doesn't come after 10"):
            document.new_draft(label="9")
        assert document.new_draft().label == "11"

    def test_a_scheme_labelling_by_hand_takes_the_draft_s_label(self, document, monkeypatch):
        assert document.version_scheme() is INTEGER
        monkeypatch.setattr(Document, "version_scheme", lambda self: SEMVER)

        with pytest.raises(ValidationError) as refused:
            document.new_draft()
        first = document.new_draft(label="1.9.0")
        second = first.new_draft(note="minor", label="1.10.0", requires_reacceptance=False)

        assert refused.value.messages == ["terms's versions are labelled by hand - give the draft its label."]
        assert refused.value.code == "label_required"
        assert (second.label, second.note, second.requires_reacceptance) == ("1.10.0", "minor", False)
        with pytest.raises(ValidationError, match="1.10.0-rc.1 doesn't come after 1.10.0"):
            document.new_draft(label="1.10.0-rc.1")

    def test_a_draft_from_a_version_copies_its_texts(self, document):
        first = document.new_draft()
        DocumentText.objects.create(version=first, language="en", body=body("Hello"))
        DocumentText.objects.create(version=first, language="tr", body=body("Merhaba"))
        first.publish()

        second = first.new_draft(note="fix typo")

        assert (second.label, second.note, second.status, second.requires_reacceptance) == (
            "2",
            "fix typo",
            Status.DRAFT,
            True,
        )
        assert second.new_draft().note == ""
        assert sorted((text.language, text.body) for text in second.texts.all()) == [
            ("en", body("Hello")),
            ("tr", body("Merhaba")),
        ]
        assert first.texts.count() == 2

    def test_a_draft_changes_and_goes_freely(self, document):
        draft = document.new_draft()
        text = DocumentText.objects.create(version=draft, language="en", body=body("a"))

        draft.note = "changed"
        draft.save()
        text.body = body("b")
        text.save()
        draft.delete()

        assert not DocumentVersion.objects.exists()
        assert not DocumentText.objects.exists()

    def test_one_label_per_document(self, document):
        document.new_draft()

        with pytest.raises(Exception, match="one version of each label"):
            DocumentVersion.objects.create(document=document, label="1")

    def test_one_text_per_language(self, document):
        draft = document.new_draft()
        DocumentText.objects.create(version=draft, language="en", body=body("a"))

        with pytest.raises(Exception, match="one text in each language"):
            DocumentText.objects.create(version=draft, language="en", body=body("b"))


class TestPublished:
    @pytest.fixture
    def published(self, document):
        version = document.new_draft()
        DocumentText.objects.create(version=version, language="en", body=body("a"))
        version.publish()
        return version

    def test_publishing_freezes_it(self, published):
        assert DocumentVersion.objects.get().status == Status.PUBLISHED

        published.note = "changed"
        with refused(), transaction.atomic():
            published.save()
        with refused(), transaction.atomic():
            DocumentVersion.objects.filter(pk=published.pk).update(status=Status.DRAFT)

    def test_publishing_freezes_each_text_s_rich_text_seen_published_saving_those_it_froze(self, document, monkeypatch):
        version = document.new_draft()
        DocumentText.objects.create(version=version, language="en", body=body("a"))
        DocumentText.objects.create(version=version, language="tr", body=body("b"))
        seen = []

        class Freezing:
            snapshot_name = "body"

            def freeze(self, text):
                seen.append((text.language, text.version is version, text.version.status))
                text.body = body(f"frozen {text.language}")
                frozen = text.language == "en"
                # A column it didn't freeze stays as it was - only what it froze is saved.
                text.language = text.language.upper()
                return frozen

        monkeypatch.setattr(bases, "_rich_text_fields", lambda model: [Freezing()] if model is DocumentText else [])
        version.publish()

        assert sorted(seen) == [("en", True, Status.PUBLISHED), ("tr", True, Status.PUBLISHED)]
        assert DocumentVersion.objects.get().status == Status.PUBLISHED
        assert sorted((text.language, text.body) for text in DocumentText.objects.all()) == [
            ("en", body("frozen en")),
            ("tr", body("b")),
        ]

    def test_it_cant_be_deleted(self, published):
        with refused(), transaction.atomic():
            published.delete()

    def test_its_texts_are_frozen(self, published):
        text = published.texts.get()

        text.body = body("b")
        with refused(), transaction.atomic():
            text.save()
        with refused(), transaction.atomic():
            DocumentText.objects.create(version=published, language="tr", body=body("c"))
        with refused(), transaction.atomic():
            text.delete()

    def test_a_draft_s_text_cant_move_into_it(self, document, published):
        draft = document.new_draft()
        text = DocumentText.objects.create(version=draft, language="tr", body=body("x"))

        with refused(), transaction.atomic():
            DocumentText.objects.filter(pk=text.pk).update(version=published)


class TestCopying:
    def test_a_text_s_rich_text_fields(self):
        assert bases._rich_text_fields(DocumentText) == [DocumentText._meta.get_field("body")]

    @isolate_apps("tests.testapp")
    def test_a_copy_carries_neither_frozen_variables_nor_what_it_leaves_out(self):
        class Copied(models.Model):
            kept = models.TextField()
            left = models.TextField()
            frozen = VariableSnapshotField(rich_text=None)

            class Meta:
                app_label = "testapp"

        assert bases._copied_fields(Copied, "left") == ["kept"]


class TestCurrent:
    def test_the_published_one_labelled_highest(self, document):
        assert document.current_version() is None

        first = document.new_draft(label="9")
        assert document.current_version() is None

        first.publish()
        second = document.new_draft()
        second.publish()
        document.new_draft()

        assert second.label == "10"
        assert document.current_version() == second
        assert set(document.published_versions()) == {first, second}

    def test_by_its_scheme_s_order(self, document, monkeypatch):
        monkeypatch.setattr(Document, "version_scheme", lambda self: SEMVER)
        for label in ("1.0.0-rc.1", "1.0.0", "1.1.0-beta"):
            document.new_draft(label=label).publish()

        assert document.current_version().label == "1.1.0-beta"


class TestItsText:
    @pytest.fixture
    def version(self, document, settings):
        settings.LANGUAGE_CODE = "en-us"
        version = document.new_draft()
        for language in ("en", "pt", "de-AT"):
            DocumentText.objects.create(version=version, language=language, body=body(language))
        return version

    @pytest.mark.parametrize(
        ("language", "found"),
        [("pt", "pt"), ("pt-br", "pt"), ("PT-BR", "pt"), ("de-at", "de-AT"), ("fr", "en"), ("en-gb", "en")],
    )
    def test_in_a_language_its_base_or_the_site_s(self, version, language, found):
        assert version.text(language).language == found

    def test_none_when_neither_is_there(self, document, settings):
        settings.LANGUAGE_CODE = "ja"
        version = document.new_draft()
        DocumentText.objects.create(version=version, language="pt", body=body("pt"))

        assert version.text("fr") is None

    def test_the_site_s_own_language_before_its_base(self, document, settings):
        settings.LANGUAGE_CODE = "pt-br"
        version = document.new_draft()
        for language in ("pt", "pt-br"):
            DocumentText.objects.create(version=version, language=language, body=body(language))

        assert version.text("fr").language == "pt-br"


class TestTheTriggers:
    def test_each_reads_its_model_s_tables(self):
        from isik.django.apps.documents.triggers import FrozenOncePublished, FrozenWithVersion

        version_sql = FrozenOncePublished(name="f").get_func(DocumentVersion)
        text_sql = FrozenWithVersion(name="f").get_func(DocumentText)

        assert version_sql == (
            "IF OLD.\"status\" = 'published' THEN RAISE EXCEPTION 'isik_documents.DocumentVersion: a published "
            "version is frozen.' USING ERRCODE = 'check_violation'; END IF; IF TG_OP = 'DELETE' THEN RETURN OLD; "
            "END IF; RETURN NEW;"
        )
        published = (
            'EXISTS (SELECT 1 FROM "isik_document_version" WHERE "id" = {row}."version_id" '
            "AND \"status\" = 'published')"
        )
        raise_ = (
            "RAISE EXCEPTION 'isik_documents.DocumentText: the text of a published version is frozen.' "
            "USING ERRCODE = 'check_violation';"
        )
        assert text_sql == (
            f"IF TG_OP <> 'INSERT' AND {published.format(row='OLD')} THEN {raise_} END IF; "
            f"IF TG_OP <> 'DELETE' AND {published.format(row='NEW')} THEN {raise_} END IF; "
            "IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; RETURN NEW;"
        )


class TestTheSettings:
    def test_one_set_already_is_kept(self, settings):
        from isik.django.apps.documents.swapping import set_defaults

        settings.ISIK_DOCUMENTS_TEXT_MODEL = "owned.Text"
        set_defaults()

        assert settings.ISIK_DOCUMENTS_TEXT_MODEL == "owned.Text"

    def test_each_from_isik_s_setting_else_isik_s_own(self, settings):
        from isik.django.apps.documents.swapping import model_name, set_defaults

        for name in ("ISIK_DOCUMENTS_DOCUMENT_MODEL", "ISIK_DOCUMENTS_VERSION_MODEL", "ISIK_DOCUMENTS_TEXT_MODEL"):
            delattr(settings, name)
        settings.ISIK = {"DJANGO": {"DOCUMENTS": {"VERSION_MODEL": "owned.Version"}}}
        set_defaults()

        assert settings.ISIK_DOCUMENTS_VERSION_MODEL == "owned.Version"
        assert model_name("ISIK_DOCUMENTS_DOCUMENT_MODEL") == "isik_documents.Document"
        assert model_name("ISIK_DOCUMENTS_TEXT_MODEL") == "isik_documents.DocumentText"


class TestATextOfAProjectsOwnVersion:
    @isolate_apps("tests.testapp")
    def test_its_trigger_reads_the_version_it_keys_to(self, settings):
        from django.db import models

        from isik.django.apps.documents.triggers import FrozenWithVersion

        class Edition(models.Model):
            status = models.CharField(max_length=20, db_column="state")

            class Meta:
                app_label = "testapp"
                db_table = "edition"

        class Page(models.Model):
            version = models.ForeignKey(Edition, on_delete=models.CASCADE, db_column="edition")

            class Meta:
                app_label = "testapp"

        sql = FrozenWithVersion(name="f").get_func(Page)

        assert 'FROM "edition" WHERE "id" = OLD."edition" AND "state" = \'published\'' in sql

    @isolate_apps("tests.testapp")
    def test_one_swapped_out_names_isik_s_version_table(self, settings):
        from django.db import models

        from isik.django.apps.documents.triggers import FrozenWithVersion

        settings.TESTAPP_PAGE_MODEL = "testapp.Elsewhere"

        class Edition(models.Model):
            status = models.CharField(max_length=20)

            class Meta:
                app_label = "testapp"
                db_table = "edition"

        class Page(models.Model):
            version = models.ForeignKey(Edition, on_delete=models.CASCADE)

            class Meta:
                app_label = "testapp"
                swappable = "TESTAPP_PAGE_MODEL"

        sql = FrozenWithVersion(name="f").get_func(Page)

        assert 'FROM "isik_document_version" WHERE "id" = OLD."version_id"' in sql
