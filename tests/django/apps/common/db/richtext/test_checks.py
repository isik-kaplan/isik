"""isik.E032 - a rich text field whose format or attachments can't work."""

import sys

from isik.django.apps.common import checks
from isik.django.apps.common.checks import rich_text_problems
from isik.django.apps.documents.models import DocumentText
from isik.django.conf import isik_areas


BODY = DocumentText._meta.get_field("body")


def test_the_test_project_has_none():
    assert rich_text_problems() == []


def test_none_where_nothing_imported_the_field(monkeypatch):
    monkeypatch.delitem(sys.modules, "isik.django.apps.common.db.richtext.fields")

    assert rich_text_problems() == []


def test_a_format_that_isnt_one(monkeypatch):
    monkeypatch.setattr(BODY, "given_format", "tiptap")

    assert rich_text_problems() == ["isik_documents.DocumentText.body's format is 'tiptap', not a Format."]


def test_a_format_setting_that_doesnt_import(settings):
    isik_areas(settings).RICHTEXT = {"FORMAT": "no.such.FORMAT"}

    problems = sorted(rich_text_problems())

    assert [problem.split(" ", 1)[0] for problem in problems] == [
        "isik_documents.DocumentText.body's",
        "testapp.Memo.body's",
        "testapp.Notice.body's",
        "testapp.WidgetNote.body's",
    ]
    assert all(" format doesn't import: " in problem for problem in problems)


def test_attachments_with_no_attachments_app(monkeypatch):
    real = checks.apps.is_installed
    monkeypatch.setattr(checks.apps, "is_installed", lambda name: name != "isik.django.apps.attachments" and real(name))

    assert rich_text_problems() == [
        "isik_documents.DocumentText.body shows attachments, and isik.django.apps.attachments isn't installed."
    ]


def test_wired_as_e032(monkeypatch):
    monkeypatch.setattr(checks, "rich_text_problems", lambda: ["one", "two"])
    options = checks.check_options(checks.Check.RICH_TEXT)
    hint = "See RichTextField (isik.django.apps.common.db.richtext)."

    assert [(m.id, m.msg, m.hint) for m in checks.every_rich_text_field_can_work(options)] == [
        ("isik.E032", "one", hint),
        ("isik.E032", "two", hint),
    ]
