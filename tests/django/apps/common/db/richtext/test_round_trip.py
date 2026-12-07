"""Each document CommonMark can hold is the document its Markdown reads back as - in either format's names."""

import os

import pytest
from hypothesis import HealthCheck, given, settings

from isik.django.apps.common.db.richtext import ProseMirror, Tiptap
from tests.django.apps.common.db.richtext.strategies import VARIABLES, documents


FIXTURES = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "fixtures")
TIPTAP = Tiptap(schema_path=os.path.join(FIXTURES, "richtext_tiptap_schema.json"))
PROSEMIRROR = ProseMirror(schema_path=os.path.join(FIXTURES, "richtext_prosemirror_schema.json"))


def rebuilt(node):
    """`node` built again through its schema, which joins neighbouring text of the same marks, as an editor does."""
    if node.is_text:
        return node.type.schema.text(node.text, node.marks)
    return node.type.create(node.attrs, [rebuilt(child) for child in node.children], node.marks)


# Tiptap's images are blocks, and its code mark excludes every other; prosemirror-markdown's are inline, and its code
# mark takes others.
@pytest.mark.parametrize(
    ("format", "inline_image", "code_alone"),
    [(TIPTAP, False, True), (PROSEMIRROR, True, False)],
    ids=["tiptap", "prosemirror"],
)
def test_markdown_reads_back_as_the_document(format, inline_image, code_alone):
    @settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(documents(format.names, inline_image, code_alone))
    def round_trip(doc):
        doc = rebuilt(format.parse(doc)).to_json()
        markdown = format.to_markdown(doc)
        assert format.from_markdown(markdown, VARIABLES) == doc, markdown

    round_trip()
