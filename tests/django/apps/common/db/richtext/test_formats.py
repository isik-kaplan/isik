"""The formats: checking a document, its Markdown each way, its plain text and what it refers to."""

import os

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError

from isik.django.apps.common.db.richtext import Format, ProseMirror, Tiptap, markdown
from isik.django.apps.common.db.richtext import formats as formats_module
from isik.django.apps.common.db.richtext.formats import load_schema, resolve_format
from isik.django.conf import isik_areas


FIXTURES = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "fixtures")
TIPTAP_SCHEMA = os.path.join(FIXTURES, "richtext_tiptap_schema.json")
PROSEMIRROR_SCHEMA = os.path.join(FIXTURES, "richtext_prosemirror_schema.json")
TIPTAP = Tiptap(schema_path=TIPTAP_SCHEMA)
PROSEMIRROR = ProseMirror(schema_path=PROSEMIRROR_SCHEMA)


def doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


def paragraph(*nodes):
    return {"type": "paragraph", "content": list(nodes)}


def text(value, *marks):
    node = {"type": "text", "text": value}
    return {**node, "marks": list(marks)} if marks else node


def items(name, *paragraphs):
    return [{"type": name, "content": [paragraph(text(each))]} for each in paragraphs]


class TestChecking:
    def test_a_document_of_its_schema_passes(self):
        TIPTAP.check(doc(paragraph(text("hi"))))

    @pytest.mark.parametrize("value", [None, [], "doc", {"type": "paragraph"}, {"content": []}])
    def test_anything_but_a_doc_object_is_refused(self, value):
        with pytest.raises(ValidationError) as refused:
            TIPTAP.check(value)

        assert refused.value.messages == ["A Tiptap document is a JSON object of type doc."]
        assert refused.value.code == "invalid_document"

    def test_what_its_schema_refuses_is_refused(self):
        with pytest.raises(ValidationError) as refused:
            PROSEMIRROR.check(doc({"type": "nothing"}))

        assert refused.value.messages[0].startswith("Not a ProseMirror document: ")
        assert "nothing" in refused.value.messages[0]
        assert refused.value.code == "invalid_document"

    def test_nesting_its_schema_forbids_is_refused(self):
        # from_json alone takes it - check() is what walks the content rules.
        with pytest.raises(ValidationError):
            TIPTAP.check(doc({"type": "bulletList", "content": [paragraph(text("loose"))]}))

    def test_parse_gives_the_checked_node(self):
        assert TIPTAP.parse(doc(paragraph(text("hi")))).text_content == "hi"


class TestTheSchema:
    def test_read_once_per_path(self):
        assert load_schema(TIPTAP_SCHEMA) is load_schema(TIPTAP_SCHEMA)

    def test_a_format_given_none_reads_the_setting(self, settings):
        isik_areas(settings).RICHTEXT = {"SCHEMA_PATH": PROSEMIRROR_SCHEMA}

        assert ProseMirror().schema is load_schema(PROSEMIRROR_SCHEMA)

    def test_its_own_path_wins(self, settings):
        isik_areas(settings).RICHTEXT = {"SCHEMA_PATH": PROSEMIRROR_SCHEMA}

        assert TIPTAP.schema is load_schema(TIPTAP_SCHEMA)

    def test_none_anywhere_is_refused(self, settings):
        isik_areas(settings).RICHTEXT = {}

        with pytest.raises(ImproperlyConfigured) as refused:
            _ = Tiptap().schema

        assert str(refused.value) == (
            "Tiptap has no schema - give it schema_path=, or set ISIK['DJANGO']['RICHTEXT']['SCHEMA_PATH']."
        )


class TestTheFormats:
    def test_each_tags_its_documents(self):
        assert (Format.tag, ProseMirror.tag, Tiptap.tag) == (None, "prosemirror", "tiptap")

    def test_tiptap_reads_tiptaps_names(self):
        assert {key: Tiptap.NAMES[key] for key in ("bullet_list", "em", "strong", "ordered_list.start")} == {
            "bullet_list": "bulletList",
            "em": "italic",
            "strong": "bold",
            "ordered_list.start": "start",
        }

    def test_names_given_rename_over_its_own(self):
        renamed = ProseMirror(names={"em": "italic"})

        assert renamed.names["em"] == "italic"
        assert renamed.names["strong"] == "strong"
        assert ProseMirror.NAMES["em"] == "em"

    def test_equal_when_built_alike(self):
        assert Tiptap(schema_path="a") == Tiptap(schema_path="a")
        assert Tiptap(schema_path="a") != Tiptap(schema_path="b")
        assert Tiptap(schema_path="a") != ProseMirror(schema_path="a")
        assert hash(Tiptap(schema_path="a")) == hash(Tiptap(schema_path="a"))
        assert hash(Tiptap(schema_path="a")) != hash(Tiptap(schema_path="b"))
        assert hash(Tiptap(schema_path="a")) != hash(ProseMirror(schema_path="a"))

    def test_its_options_are_kept(self):
        hook = {"mention": str}
        format = Tiptap(schema_path="a", markdown=hook, attachment_attr="file")

        assert (format.schema_path, format.markdown, format.attachment_attr) == ("a", hook, "file")
        assert format.markdown is not hook
        assert Tiptap().attachment_attr == "attachment"
        assert Tiptap().markdown == {}

    def test_unset_its_the_setting_s_else_tiptap(self, settings):
        given = Tiptap(schema_path="x")
        assert resolve_format(given) is given

        isik_areas(settings).RICHTEXT = {}
        assert resolve_format(None) == Tiptap()

        isik_areas(settings).RICHTEXT = {"FORMAT": "tests.django.apps.common.db.richtext.test_formats.PROSEMIRROR"}
        assert resolve_format(None) is PROSEMIRROR


class TestWritingMarkdown:
    @pytest.mark.parametrize(
        ("blocks", "markdown"),
        [
            ([paragraph(text("a")), paragraph(text("b"))], "a\n\nb"),
            ([{"type": "heading", "attrs": {"level": 3}, "content": [text("Title")]}], "### Title"),
            ([{"type": "heading", "content": [text("Title")]}], "# Title"),
            ([{"type": "heading", "attrs": {"level": 2}, "content": [text("Ends ##")]}], "## Ends \\#\\#"),
            ([{"type": "heading", "content": [text("#")]}], "# \\#"),
            ([{"type": "heading", "content": [text("##")]}], "# \\#\\#"),
            ([{"type": "heading", "content": [text("a\\#")]}], "# a\\\\\\#"),
            ([{"type": "blockquote", "content": [paragraph(text("a")), paragraph(text("b"))]}], "> a\n>\n> b"),
            ([{"type": "bulletList", "content": items("listItem", "a", "b")}], "* a\n* b"),
            ([{"type": "orderedList", "attrs": {"start": 3}, "content": items("listItem", "a", "b")}], "3. a\n4. b"),
            ([{"type": "orderedList", "attrs": {"start": None}, "content": items("listItem", "a")}], "1. a"),
            ([{"type": "codeBlock", "attrs": {"language": "py"}, "content": [text("x = 1")]}], "```py\nx = 1\n```"),
            ([{"type": "codeBlock", "content": [text("a ``` b")]}], "````\na ``` b\n````"),
            ([{"type": "codeBlock"}], "```\n```"),
            ([{"type": "horizontalRule"}], "---"),
            (
                [{"type": "image", "attrs": {"src": "https://x.y/a.png", "alt": "A", "title": "T"}}],
                '![A](https://x.y/a.png "T")',
            ),
            ([{"type": "image", "attrs": {"attachment": "abc", "alt": None}}], "![](attachment:abc)"),
            ([{"type": "image", "attrs": {}}], "![](<>)"),
            ([paragraph()], ""),
        ],
    )
    def test_each_block(self, blocks, markdown):
        assert TIPTAP.to_markdown(doc(*blocks)) == markdown

    def test_a_list_item_s_blocks_are_indented_under_it(self):
        item = {"type": "listItem", "content": [paragraph(text("a")), paragraph(text("b"))]}

        assert TIPTAP.to_markdown(doc({"type": "orderedList", "content": [item]})) == "1. a\n\n   b"

    def test_lists_of_a_kind_in_a_row_take_turns_at_markers(self):
        bullets = {"type": "bulletList", "content": items("listItem", "a")}
        numbers = {"type": "orderedList", "content": items("listItem", "a")}

        assert TIPTAP.to_markdown(doc(bullets, bullets, bullets)) == "* a\n\n+ a\n\n* a"
        assert TIPTAP.to_markdown(doc(numbers, numbers)) == "1. a\n\n1) a"
        assert TIPTAP.to_markdown(doc(bullets, numbers)) == "* a\n\n1. a"

    @pytest.mark.parametrize(
        ("nodes", "markdown"),
        [
            ([text("a", {"type": "italic"})], "*a*"),
            ([text("a", {"type": "bold"})], "**a**"),
            ([text("a`b", {"type": "code"})], "``a`b``"),
            ([text("`a", {"type": "code"})], "`` `a ``"),
            ([text("a ", {"type": "code"})], "` a  `"),
            ([text("a", {"type": "link", "attrs": {"href": "https://x.y", "title": None}})], "[a](https://x.y)"),
            ([text("a", {"type": "link", "attrs": {"href": "u", "title": 'say "hi"'}})], '[a](u "say \\"hi\\"")'),
            ([text("a", {"type": "link", "attrs": {"href": "a b(c)", "title": None}})], "[a](<a b(c)>)"),
            ([text("a", {"type": "link", "attrs": {"href": "<x>", "title": None}})], "[a](<%3Cx%3E>)"),
            ([text("a", {"type": "link", "attrs": {"href": "a\\b", "title": "t\\"}})], '[a](a\\\\b "t\\\\")'),
            ([text("a", {"type": "link", "attrs": {"href": None, "title": None}})], "[a](<>)"),
            ([text("a"), {"type": "hardBreak"}, text("b")], "a\\\nb"),
            ([text("a", {"type": "bold"}), text("b", {"type": "bold"}, {"type": "italic"})], "**a*b***"),
            ([text("a", {"type": "bold"}, {"type": "italic"}), text("b", {"type": "bold"})], "***a*b**"),
            (
                [text("a"), text("b", {"type": "bold"}, {"type": "italic"}), text("c", {"type": "bold"})],
                "a***b*c**",
            ),
            (
                [text("a", {"type": "italic"}, {"type": "link", "attrs": {"href": "u", "title": None}})],
                "[*a*](u)",
            ),
        ],
    )
    def test_inline(self, nodes, markdown):
        assert TIPTAP.to_markdown(doc(paragraph(*nodes))) == markdown

    def test_an_inline_image(self):
        image = {"type": "image", "attrs": {"src": "s", "alt": "a [b]", "title": None}}

        assert PROSEMIRROR.to_markdown(doc(paragraph(text("x "), image))) == "x ![a \\[b\\]](s)"

    @pytest.mark.parametrize(
        ("value", "markdown"),
        [
            ("a*b_c`d[e]f<g>h\\i", "a\\*b\\_c\\`d\\[e\\]f\\<g>h\\\\i"),
            ("&amp; & &#35; &x", "\\&amp; & \\&#35; &x"),
            ("# a", "\\# a"),
            ("+ a", "\\+ a"),
            ("- a", "\\- a"),
            ("= a", "\\= a"),
            ("> a", "\\> a"),
            ("12. a", "12\\. a"),
            ("3) a", "3\\) a"),
            ("a # + - = > 1. b", "a # + - = > 1. b"),
        ],
    )
    def test_text_is_escaped(self, value, markdown):
        assert TIPTAP.to_markdown(doc(paragraph(text(value)))) == markdown

    def test_an_image_s_alt_is_no_line_start(self):
        image = {"type": "image", "attrs": {"src": "s", "alt": "# a"}}

        assert PROSEMIRROR.to_markdown(doc(paragraph(image))) == "![# a](s)"
        assert TIPTAP.to_markdown(doc(image)) == "![# a](s)"

    @pytest.mark.parametrize(("value", "markdown"), [("X", "`X`"), ("ab`", "`` ab` ``"), ("`ab", "`` `ab ``")])
    def test_code_is_padded_only_beside_a_backtick_or_space(self, value, markdown):
        assert TIPTAP.to_markdown(doc(paragraph(text(value, {"type": "code"})))) == markdown

    def test_a_node_may_share_an_attribute_s_name(self):
        format = ProseMirror(names={"paragraph": "order"})

        assert markdown.write(format, doc({"type": "order", "content": [text("hi")]})) == "hi"

    def test_a_code_block_s_texts_run_together(self):
        assert markdown.write(TIPTAP, doc({"type": "codeBlock", "content": [text("a"), text("b")]})) == "```\nab\n```"

    def test_an_ordered_list_with_no_first_number_starts_at_one(self):
        assert markdown.write(TIPTAP, doc({"type": "orderedList", "content": items("listItem", "a")})) == "1. a"

    def test_a_line_after_a_hard_break_is_escaped_as_a_line(self):
        assert TIPTAP.to_markdown(doc(paragraph(text("a"), {"type": "hardBreak"}, text("# b")))) == "a\\\n\\# b"

    def test_text_after_a_mark_opens_is_no_line_start(self):
        assert TIPTAP.to_markdown(doc(paragraph(text("# a", {"type": "bold"})))) == "**# a**"
        image = {"type": "image", "attrs": {"src": "s"}}
        assert PROSEMIRROR.to_markdown(doc(paragraph(image, text("# a")))) == "![](s)# a"

    @pytest.mark.parametrize("title", ["#", "##", "a\\#", "a\\\\##", "Ends ##"])
    def test_a_heading_s_closing_hashes_read_back_as_its_text(self, title):
        written = doc({"type": "heading", "attrs": {"level": 1}, "content": [text(title)]})

        assert TIPTAP.from_markdown(TIPTAP.to_markdown(written)) == written

    def test_a_setext_heading_holds_a_hard_break(self):
        def heading(level):
            return {
                "type": "heading",
                "attrs": {"level": level},
                "content": [text("a"), {"type": "hardBreak"}, text("b")],
            }

        assert TIPTAP.to_markdown(doc(heading(1))) == "a\\\nb\n="
        assert TIPTAP.to_markdown(doc(heading(2))) == "a\\\nb\n-"
        with pytest.raises(ValueError) as refused:
            TIPTAP.to_markdown(doc(heading(3)))
        assert str(refused.value) == "A level 3 heading holding a hard break has no Markdown form."

    def test_a_node_with_no_markdown_form_is_refused(self):
        mention = {"type": "mention", "attrs": {"id": "7"}}

        with pytest.raises(ValueError) as refused:
            TIPTAP.to_markdown(doc(paragraph(text("hi "), mention)))

        assert str(refused.value) == "mention has no Markdown form - give the format markdown={'mention': ...}."

    def test_a_hook_writes_it(self):
        format = Tiptap(schema_path=TIPTAP_SCHEMA, markdown={"mention": lambda node: f"@{node['attrs']['id']}"})

        assert format.to_markdown(doc(paragraph(text("hi "), {"type": "mention", "attrs": {"id": "7"}}))) == "hi @7"

    def test_a_block_with_no_markdown_form_is_refused_or_hooked(self):
        made = {"type": "paragraph", "content": [text("x")]}
        format = Tiptap(schema_path=TIPTAP_SCHEMA, names={"paragraph": "para"})
        hooked = Tiptap(schema_path=TIPTAP_SCHEMA, names={"paragraph": "para"}, markdown={"paragraph": lambda n: "P"})

        with pytest.raises(ValueError):
            format.to_markdown(doc(made))
        assert hooked.to_markdown(doc(made)) == "P"

    def test_a_mark_with_no_markdown_form_is_refused_or_hooked(self):
        underlined = doc(paragraph(text("a", {"type": "underline"})))
        hooked = Tiptap(schema_path=TIPTAP_SCHEMA, markdown={"underline": ("<u>", "</u>")})

        with pytest.raises(ValueError) as refused:
            TIPTAP.to_markdown(underlined)
        assert str(refused.value) == (
            "The mark underline has no Markdown form - give the format markdown={'underline': (before, after)}."
        )
        assert hooked.to_markdown(underlined) == "<u>a</u>"

    def test_a_document_its_schema_refuses_is_refused_first(self):
        with pytest.raises(ValidationError):
            TIPTAP.to_markdown(doc({"type": "nothing"}))


class TestReadingMarkdown:
    @pytest.mark.parametrize(
        ("markdown", "blocks"),
        [
            ("a\nb", [paragraph(text("a b"))]),
            ("    code\n", [{"type": "codeBlock", "attrs": {"language": None}, "content": [text("code")]}]),
            ("```\n```", [{"type": "codeBlock", "attrs": {"language": None}}]),
            ("```  py  \nx\n```", [{"type": "codeBlock", "attrs": {"language": "py"}, "content": [text("x")]}]),
            ("***", [{"type": "horizontalRule"}]),
            (
                "![a](attachment:abc)",
                [{"type": "image", "attrs": {"src": None, "alt": "a", "title": None, "attachment": "abc"}}],
            ),
            (
                "x ![](s) y",
                [
                    paragraph(text("x ")),
                    {"type": "image", "attrs": {"src": "s", "alt": None, "title": None, "attachment": None}},
                    paragraph(text(" y")),
                ],
            ),
            ("![](s)", [{"type": "image", "attrs": {"src": "s", "alt": None, "title": None, "attachment": None}}]),
            ("2. a", [{"type": "orderedList", "attrs": {"start": 2}, "content": items("listItem", "a")}]),
            ("[a](u)", [paragraph(text("a", {"type": "link", "attrs": {"href": "u", "title": None}}))]),
            ("[a](<a b>)", [paragraph(text("a", {"type": "link", "attrs": {"href": "a b", "title": None}}))]),
        ],
    )
    def test_each(self, markdown, blocks):
        assert TIPTAP.from_markdown(markdown) == doc(*blocks)

    def test_html_is_text(self):
        assert TIPTAP.from_markdown("<b>hi</b>\n\n<div>\nx\n</div>") == doc(
            paragraph(text("<b>hi</b>")), paragraph(text("<div> x </div>"))
        )

    def test_a_line_break_inside_a_mark_carries_it(self):
        assert TIPTAP.from_markdown("*a\nb*") == doc(paragraph(text("a b", {"type": "italic"})))

    def test_an_image_with_no_source_has_an_empty_one(self):
        assert TIPTAP.from_markdown("![a]()")["content"][0]["attrs"]["src"] == ""

    def test_nothing_is_an_empty_doc(self):
        assert TIPTAP.from_markdown("") == {"type": "doc"}

    def test_a_paragraph_holding_an_image_amid_text_keeps_it_inline_where_images_are(self):
        image = {"type": "image", "attrs": {"src": "s", "alt": None, "title": None, "attachment": None}}

        assert PROSEMIRROR.from_markdown("![](s)") == doc(paragraph(image))

    def test_markup_the_schema_has_no_node_for_is_refused(self, tmp_path):
        bare = tmp_path / "schema.json"
        bare.write_text('{"nodes": {"doc": {"content": "paragraph+"}, "paragraph": {"content": "text*"}, "text": {}}}')
        format = ProseMirror(schema_path=str(bare))

        with pytest.raises(ValueError) as node:
            format.from_markdown("---")
        with pytest.raises(ValueError) as mark:
            format.from_markdown("*a*")

        assert str(node.value) == "The schema has no horizontal_rule node for Markdown's horizontal_rule."
        assert str(mark.value) == "The schema has no em mark for Markdown's em."
        assert format.from_markdown("a") == doc(paragraph({"type": "text", "text": "a"}))
        with pytest.raises(ValueError, match="^The schema has no image node for Markdown's image.$"):
            format.from_markdown("![](s)")

    def test_markup_with_no_node_to_read_into_is_refused(self, monkeypatch):
        from markdown_it.token import Token

        from isik.django.apps.common.db.richtext import markdown

        reader = markdown._Reader(TIPTAP, ())
        monkeypatch.setattr(markdown.MarkdownIt, "parse", lambda self, text: [Token("html_block", "", 0)])
        with pytest.raises(ValueError) as block:
            reader.read("x")
        with pytest.raises(ValueError) as closed:
            reader.closed("table", Token("table_close", "table", -1), [], [])
        with pytest.raises(ValueError) as inline:
            reader.inline([Token("s_open", "s", 1)])

        assert str(block.value) == "Markdown's html_block has no node to read into."
        assert str(closed.value) == "Markdown's table has no node to read into."
        assert str(inline.value) == "Markdown's s_open has no node to read into."


class TestPlainText:
    def test_each_block_a_paragraph_of_its_own(self):
        value = doc(
            {"type": "heading", "attrs": {"level": 1}, "content": [text("Title")]},
            paragraph(text("a ", {"type": "bold"}), text("b"), {"type": "hardBreak"}, text("c")),
            {"type": "bulletList", "content": items("listItem", "one", "two")},
        )

        assert TIPTAP.to_text(value) == "Title\n\na b\nc\n\none\n\ntwo"

    def test_an_image_has_none(self):
        assert TIPTAP.to_text(doc({"type": "image", "attrs": {"src": "s"}}, paragraph(text("a")))) == "a"
        image = {"type": "image", "attrs": {"src": "s"}}
        assert PROSEMIRROR.to_text(doc(paragraph(text("a"), image, text("b")))) == "ab"


class TestReferences:
    def test_attachments_are_its_images_attachment_ids(self):
        value = doc(
            {"type": "image", "attrs": {"attachment": "a1"}},
            {"type": "image", "attrs": {"src": "elsewhere"}},
            {"type": "blockquote", "content": [{"type": "image", "attrs": {"attachment": "a2"}}]},
        )

        assert TIPTAP.references(value, "attachment") == ["a1", "a2"]

    def test_its_attachment_attribute_names_them(self):
        format = Tiptap(schema_path=TIPTAP_SCHEMA, attachment_attr="file")

        assert format.references(doc({"type": "image", "attrs": {"file": "f", "attachment": "a"}}), "attachment") == [
            "f"
        ]

    def test_any_other_kind_is_a_node_s_ids(self):
        value = doc(paragraph({"type": "mention", "attrs": {"id": "u1"}}, {"type": "mention"}, text("x")))

        assert TIPTAP.references(value, "mention") == ["u1"]

    def test_read_from_any_shape_unchecked(self):
        assert TIPTAP.references({"content": ["junk", {"type": "image", "attrs": None}]}, "attachment") == []
        assert TIPTAP.references(None, "attachment") == []


def test_the_module_reads_its_schema_through_load_schema():
    assert formats_module.load_schema is load_schema
