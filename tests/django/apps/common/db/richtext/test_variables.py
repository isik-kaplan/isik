"""Variables in rich text - declared on the field, stored by name, frozen once, given their values as rendered."""

import os
from datetime import datetime

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models
from django.test.utils import isolate_apps
from rest_framework import serializers

from isik.common.utils.functional import returns
from isik.django.apps.common.db.richtext import ProseMirror, RichTextField, Tiptap, Variable
from isik.django.apps.common.db.richtext.drf import RichTextVariablesField
from isik.django.apps.common.db.richtext.variables import VariableSnapshotField, variable_text
from tests.testapp.models import Notice


FIXTURES = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "fixtures")
TIPTAP = Tiptap(schema_path=os.path.join(FIXTURES, "richtext_tiptap_schema.json"))
PROSEMIRROR = ProseMirror(schema_path=os.path.join(FIXTURES, "richtext_prosemirror_schema.json"))


def variable(name, **attrs):
    return {"type": "variable", "attrs": {"name": name, **attrs}}


def body(*inline):
    return {"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "paragraph", "content": list(inline)}]}}


def text(value):
    return {"type": "text", "text": value}


def field():
    return Notice._meta.get_field("body")


class TestDeclaring:
    @pytest.mark.parametrize("name", ["", "1st", "a-b", "a b", None])
    def test_a_name_that_s_no_identifier_is_refused(self, name):
        with pytest.raises(ImproperlyConfigured) as refused:
            Variable(name, label="X", value=returns(1))

        assert str(refused.value) == (
            f"A variable's name is a letter or _ and then letters, digits and _ - not {name!r}."
        )

    def test_a_value_that_s_no_function_is_refused(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            Variable("x", label="X", value="Acme")

        assert str(refused.value) == (
            "The variable x's value is a function of the row - returns('Acme') for a fixed one."
        )

    def test_what_it_holds(self):
        made = Variable("_a1", label="A", value=returns(1), source="a.b", snapshot=True)

        assert (made.name, made.label, made.value(None), made.source, made.snapshot) == ("_a1", "A", 1, "a.b", True)
        assert repr(made) == "Variable('_a1')"
        assert Variable("b", label="B", value=returns(1)).source is None
        assert Variable("b", label="B", value=returns(1)).snapshot is False

    def test_two_of_a_name_are_refused(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            RichTextField(format=TIPTAP, variables=[Variable("a", label="A", value=returns(1))] * 2)

        assert str(refused.value) == "Two variables are called a."

    def test_one_freezing_asks_when(self):
        freezing = [
            Variable("a", label="A", value=returns(1), snapshot=True),
            Variable("b", label="B", value=returns(1)),
            Variable("c", label="C", value=returns(1), snapshot=True),
        ]
        with pytest.raises(ImproperlyConfigured) as refused:
            RichTextField(format=TIPTAP, variables=freezing)

        assert str(refused.value) == "a, c freeze - give the field snapshot_when=, saying when."
        assert RichTextField(format=TIPTAP, variables=freezing, snapshot_when=returns(True)).freezes is True
        assert RichTextField(format=TIPTAP, variables=freezing[1:2]).freezes is False
        assert RichTextField(format=TIPTAP).variables == {}

    def test_its_value_with_no_row(self):
        assert Variable("a", label="A", value=returns("x")).resolved(None) == "x"
        assert Variable("a", label="A", value=lambda row: row.x, source="x").resolved(None) is None

    def test_one_needing_a_row_with_none_says_so(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            Variable("number", label="N", value=lambda row: row.version.number).resolved(None)

        assert str(refused.value) == (
            "The variable number has no value without a row - AttributeError: 'NoneType' object has no attribute "
            "'version'. Give it source= to say where."
        )
        assert isinstance(refused.value.__cause__, AttributeError)

    def test_one_failing_for_a_row_raises_as_it_does(self):
        with pytest.raises(AttributeError):
            Variable("number", label="N", value=lambda row: row.version.number).resolved(Notice())

    def test_a_variable_s_text(self):
        assert variable_text({"name": "a", "value": 3}) == "3"
        assert variable_text({"name": "a", "value": ""}) == ""
        assert variable_text({"name": "a", "value": None}) == "{{a}}"
        assert variable_text({"name": "a"}) == "{{a}}"


class TestTheCompanionColumn:
    def test_a_field_freezing_adds_it(self):
        companion = Notice._meta.get_field("body_variables")

        assert isinstance(companion, VariableSnapshotField)
        assert companion.rich_text is field()
        assert (companion.null, companion.blank, companion.editable) == (True, True, False)
        assert str(companion.verbose_name) == "body's frozen variables"
        assert str(companion.help_text) == "The values of body's frozen variables, and when they froze."
        assert companion.db_comment == "The values of body's frozen variables as they froze, and when - written once."
        assert field().snapshot_name == "body_variables"

    def test_it_goes_into_a_migration_as_a_json_field(self):
        name, path, args, kwargs = Notice._meta.get_field("body_variables").deconstruct()

        assert path == "django.db.models.JSONField"
        assert "rich_text" not in kwargs
        assert kwargs["encoder"].__name__ == "DjangoJSONEncoder"

    @isolate_apps("tests.testapp")
    def test_none_for_a_field_freezing_nothing_and_an_abstract_model_s_children_each_add_their_own(self):
        def freezing():
            return RichTextField(
                format=TIPTAP,
                variables=[Variable("a", label="A", value=returns(1), snapshot=True)],
                snapshot_when=published,
            )

        def published(row):
            return True

        class Live(models.Model):
            body = RichTextField(format=TIPTAP, variables=[Variable("a", label="A", value=returns(1))])

            class Meta:
                app_label = "testapp"

        class Base(models.Model):
            body = freezing()

            class Meta:
                abstract = True
                app_label = "testapp"

        class Child(Base):
            class Meta:
                app_label = "testapp"

        assert [each.name for each in Live._meta.get_fields()] == ["id", "body"]
        assert [each.name for each in Base._meta.get_fields()] == ["body"]
        assert [each.name for each in Child._meta.get_fields()] == ["id", "body", "body_variables"]
        companion = Child._meta.get_field("body_variables")
        assert companion.rich_text is Child._meta.get_field("body")
        assert Child._meta.get_field("body").snapshot_when is published
        assert str(companion.verbose_name) == "body's frozen variables"
        assert str(companion.help_text) == "The values of body's frozen variables, and when they froze."
        assert companion.db_comment == "The values of body's frozen variables as they froze, and when - written once."
        assert (companion.null, companion.blank, companion.editable) == (True, True, False)
        assert companion.encoder.__name__ == "DjangoJSONEncoder"
        assert VariableSnapshotField("Frozen", rich_text=None).verbose_name == "Frozen"


@pytest.mark.django_db
class TestFreezing:
    def test_freezing_writes_the_row_s_values_unsaved_once(self):
        notice = Notice.objects.create(company="Acme")

        assert field().freeze(notice) is True
        frozen = notice.body_variables
        notice.company = "Other"
        assert field().freeze(notice) is False

        assert frozen["values"] == {"company": "Acme"}
        assert datetime.fromisoformat(frozen["frozen_at"]) <= datetime.now().astimezone()
        assert notice.body_variables is frozen
        assert Notice.objects.get().body_variables is None

    @isolate_apps("tests.testapp")
    def test_a_field_freezing_nothing_freezes_nothing(self):
        class Live(models.Model):
            body = RichTextField(format=TIPTAP, variables=[Variable("a", label="A", value=returns(1))])

            class Meta:
                app_label = "testapp"

        assert Live._meta.get_field("body").freeze(Live()) is False

    def test_once_as_it_s_first_saved_published_never_after(self):
        notice = Notice.objects.create(company="Acme", body=body(variable("company")))
        assert Notice.objects.get().body_variables is None

        notice.published = True
        notice.save()
        frozen = Notice.objects.get().body_variables
        notice.company = "Other"
        notice.save()

        assert frozen["values"] == {"company": "Acme"}
        assert datetime.fromisoformat(frozen["frozen_at"]) <= datetime.now().astimezone()
        assert Notice.objects.get().body_variables == frozen
        assert notice.body_variables == frozen

    def test_a_save_not_writing_it_freezes_nothing(self):
        notice = Notice.objects.create(company="Acme")
        notice.published = True
        notice.save(update_fields=["published"])

        assert Notice.objects.get().body_variables is None

    def test_a_document_stores_each_variable_by_its_name_alone(self):
        notice = Notice.objects.create(
            body=body(text("Hi "), variable("company", value="Acme", source="company"), variable("help"))
        )

        stored = Notice.objects.get().body
        assert stored == body(text("Hi "), {"type": "variable", "attrs": {"name": "company"}}, variable("help"))
        assert notice.body == stored

    def test_a_value_that_s_no_document_is_saved_as_it_is(self):
        Notice.objects.create(body=["not", "one"])
        Notice.objects.create(body={"format": "tiptap"})

        assert sorted(map(str, Notice.objects.values_list("body", flat=True))) == [
            "['not', 'one']",
            "{'format': 'tiptap'}",
        ]

    def test_a_node_that_s_no_object_and_content_that_s_no_list_are_left_alone(self):
        odd = {"type": "doc", "content": [{"type": "paragraph", "content": "x"}, "y"]}

        notice = Notice.objects.create(body={"format": "tiptap", "doc": odd})

        assert notice.body["doc"] == odd


@pytest.mark.django_db
class TestValues:
    def test_each_with_no_row(self):
        assert field().variable_values(None) == [
            {"name": "company", "label": "Company", "snapshot": True, "value": None, "source": "company",
             "frozen_at": None},
            {"name": "help", "label": "Help line", "snapshot": False, "value": "help@example.com", "source": None,
             "frozen_at": None},
        ]  # fmt: skip

    def test_each_for_a_row_and_a_frozen_one_as_it_froze(self):
        notice = Notice.objects.create(company="Acme")
        assert [each["value"] for each in field().variable_values(notice)] == ["Acme", "help@example.com"]

        notice.published = True
        notice.save()
        notice.company = "Other"
        company, help_line = field().variable_values(notice)

        assert (company["value"], company["frozen_at"]) == ("Acme", notice.body_variables["frozen_at"])
        assert (help_line["value"], help_line["frozen_at"]) == ("help@example.com", None)

    def test_one_declared_after_the_freeze_is_the_row_s(self):
        notice = Notice(company="Acme", body_variables={"frozen_at": "2026-01-01T00:00:00+00:00", "values": {}})

        assert field().variable_values(notice)[0]["value"] == "Acme"
        assert field().variable_values(notice)[0]["frozen_at"] is None


@pytest.mark.django_db
class TestValidating:
    def test_a_variable_it_doesn_t_declare_is_refused(self):
        notice = Notice(
            company="Acme", body=body(variable("company"), variable("zeta"), variable("alpha"), variable(None))
        )

        with pytest.raises(ValidationError) as refused:
            notice.full_clean()

        assert refused.value.error_dict["body"][0].code == "variable"
        assert refused.value.message_dict == {"body": ["body has no variable called None, alpha, zeta."]}

    def test_its_own_pass(self):
        Notice(company="Acme", body=body(variable("company"), text(" "), variable("help"))).full_clean()

    def test_a_field_declaring_none_refuses_each(self):
        with pytest.raises(ValidationError) as refused:
            RichTextField(format=TIPTAP).validate(body(variable("a")), None)

        assert refused.value.code == "variable"


@pytest.mark.django_db
class TestRendering:
    def test_the_document_with_each_value(self):
        notice = Notice.objects.create(company="Acme", body=body(text("By "), variable("company"), variable("gone")))

        assert field().render_json(notice) == body(
            text("By "),
            variable("company", value="Acme", source="company"),
            variable("gone", value=None, source=None),
        )

    def test_a_document_no_row_holds(self):
        preview = body(variable("company"), variable("help"))

        assert field().render_json(None, preview) == body(
            variable("company", value=None, source="company"), variable("help", value="help@example.com", source=None)
        )

    def test_a_document_given_for_a_row(self):
        notice = Notice(company="Acme", body=body(variable("help")))

        assert field().render_json(notice, body(variable("company"))) == body(
            variable("company", value="Acme", source="company")
        )

    def test_as_markdown_and_text(self):
        notice = Notice(company="*Acme*", body=body(text("By "), variable("company"), text(" - "), variable("help")))

        assert field().render_markdown(notice) == "By \\*Acme\\* - help@example.com"
        assert field().render_text(notice) == "By *Acme* - help@example.com"

    def test_one_without_a_value_as_its_name(self):
        assert field().to_markdown(body(variable("company"), text(" "), variable("x", value=""))) == "{{company}} "
        assert field().to_text(body(variable("company"))) == "{{company}}"
        assert field().render_text(Notice(body=body(variable("company")))) == ""


class TestMarkdown:
    @pytest.mark.parametrize("format", [TIPTAP, PROSEMIRROR], ids=["tiptap", "prosemirror"])
    def test_a_declared_name_reads_back_as_its_variable(self, format):
        doc = {
            "type": "doc",
            "content": [
                {
                    "type": "paragraph",
                    "content": [variable("company"), text(" and {{other}} {{ "), variable("help"), text("!")],
                }
            ],
        }

        written = format.to_markdown(doc)
        read = format.from_markdown(written, ["company", "help"])

        assert written == "{{company}} and \\{{other}} \\{{ {{help}}!"
        assert read == {
            "type": "doc",
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        variable("company", value=None, source=None),
                        text(" and {{other}} {{ "),
                        variable("help", value=None, source=None),
                        text("!"),
                    ],
                }
            ],
        }

    def test_braces_in_text_are_text(self):
        doc = {"type": "doc", "content": [{"type": "paragraph", "content": [text("{{company}} {x} {{")]}]}

        written = TIPTAP.to_markdown(doc)

        assert written == "\\{{company}} {x} \\{{"
        assert TIPTAP.from_markdown(written, ["company"]) == doc

    def test_marked_text_escapes_and_variables_keep_their_marks(self):
        bold = [{"type": "bold"}]
        doc = {
            "type": "doc",
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "a * ", "marks": bold},
                        {**variable("company", value=None, source=None), "marks": bold},
                    ],
                }
            ],
        }

        written = TIPTAP.to_markdown(doc)

        assert written == "**a \\* {{company}}**"
        assert TIPTAP.from_markdown(written, ["company"]) == doc

    def test_undeclared_names_are_text(self):
        assert TIPTAP.from_markdown("{{company}}") == {
            "type": "doc",
            "content": [{"type": "paragraph", "content": [text("{{company}}")]}],
        }

    def test_through_the_field_its_own_names(self):
        assert field().from_markdown("{{company}} {{nope}}") == body(
            variable("company", value=None, source=None), text(" {{nope}}")
        )

    def test_a_document_s_variables(self):
        doc = body(variable("a"), {"type": "variable"}, {"type": "mention", "attrs": {"id": "x"}})["doc"]

        assert TIPTAP.variables(doc) == ["a", None]
        assert TIPTAP.references(doc, "mention") == ["x"]


@pytest.mark.django_db
class TestOverRest:
    def test_each_variable_of_the_row(self):
        class NoticeSerializer(serializers.ModelSerializer):
            variables = RichTextVariablesField("body")

            class Meta:
                model = Notice
                fields = ["company", "variables"]

        notice = Notice.objects.create(company="Acme")

        assert NoticeSerializer(notice).data["variables"] == field().variable_values(notice)
        assert NoticeSerializer().fields["variables"].read_only is True
        assert RichTextVariablesField("body", label="Values").label == "Values"
        assert NoticeSerializer(data={"company": "x", "variables": []}).is_valid() is True
