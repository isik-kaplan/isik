"""
The editor formats a `RichTextField` holds - each an object the field is given, not a field subclass:

    RichTextField(format=Tiptap(schema_path="frontend/tiptap-schema.json"))

A format checks a document against its editor's schema, writes it as Markdown and reads it back, gives its plain
text, and lists what it refers to - the attachments its images show, the people it mentions. `ProseMirror` is any
ProseMirror schema under prosemirror-markdown's node and mark names (plain ProseMirror, Milkdown, Remirror);
`Tiptap` is the same under Tiptap's.

The schema file is the frontend's own, exported by its build: ProseMirror's schema spec, without the parts only a
browser reads (`parseDOM`, `toDOM`). Only `content`, `group`, `marks`, `inline`, `atom` and `attrs` matter here.
"""

import functools
import json
from abc import ABC, abstractmethod

from django.core.exceptions import ImproperlyConfigured, ValidationError
from prosemirror.model import Node, Schema

from isik._internal.translation import gettext as _
from isik.django.apps.common.db.richtext import markdown
from isik.django.apps.common.db.richtext.variables import variable_text
from isik.django.conf import django_setting


@functools.lru_cache
def load_schema(schema_path):
    """The ProseMirror schema the JSON file at `schema_path` holds - read once per path."""
    with open(schema_path) as file:
        return Schema(json.load(file))


class Format(ABC):
    """
    One editor's documents. `tag` is stored beside each document - `{"format": "tiptap", "doc": {...}}` - so a
    column says which format it holds.
    """

    tag = None

    @abstractmethod
    def check(self, doc):
        """Raises `ValidationError` unless `doc` is a document of this format."""

    @abstractmethod
    def to_markdown(self, doc, *, references, round_trip):
        """
        `doc` as Markdown - raising `ValueError` on what has no Markdown form, never dropping it. Each reference is
        its text, linked where `references` - `[{kind, id, show, text, href}]` - link it; `round_trip=True` writes
        each as `[text](ref:kind/id#show)` instead, which `from_markdown()` reads back to one.
        """

    @abstractmethod
    def from_markdown(self, text, variables=()):
        """
        The document the Markdown `text` is - each `{{name}}` of `variables` a variable, each `[text](ref:kind/id#show)`
        a reference.
        """

    @abstractmethod
    def to_text(self, doc):
        """`doc`'s plain text - each block on a paragraph of its own."""

    @abstractmethod
    def references(self, doc, kind):
        """What `doc` refers to of `kind`: `"attachment"` - each attachment its images show - or a node's name,
        each of those nodes' `id`."""

    @abstractmethod
    def variables(self, doc):
        """The name of each variable `doc` shows - None for one naming none."""


class ProseMirror(Format):
    """
    Documents of a ProseMirror schema, read from the JSON file at `schema_path` - unset, the one
    `ISIK['DJANGO']['RICHTEXT']['SCHEMA_PATH']` names.

    `names` renames what Markdown reads and writes - `{"bullet_list": "bulletList"}` - over `NAMES`, prosemirror-
    markdown's. `markdown` writes what has none of its own: a node's name to a function of the node (its JSON)
    returning its Markdown, a mark's name to the `(before, after)` strings around its text. `attachment_attr` is the
    image attribute holding an attachment's id, written to Markdown as `attachment:<id>`.
    """

    tag = "prosemirror"

    NAMES = {
        "doc": "doc",
        "text": "text",
        "paragraph": "paragraph",
        "heading": "heading",
        "blockquote": "blockquote",
        "bullet_list": "bullet_list",
        "ordered_list": "ordered_list",
        "list_item": "list_item",
        "code_block": "code_block",
        "horizontal_rule": "horizontal_rule",
        "hard_break": "hard_break",
        "image": "image",
        "em": "em",
        "strong": "strong",
        "code": "code",
        "link": "link",
        "variable": "variable",
        "reference": "reference",
        # Attributes: an ordered list's first number, a code block's language.
        "ordered_list.start": "order",
        "code_block.language": "params",
    }

    def __init__(self, *, schema_path=None, names=None, markdown=None, attachment_attr="attachment"):
        self.schema_path = schema_path
        self.names = {**self.NAMES, **(names or {})}
        self.markdown = dict(markdown or {})
        self.attachment_attr = attachment_attr

    def __eq__(self, other):
        return type(self) is type(other) and vars(self) == vars(other)

    def __hash__(self):
        return hash((type(self), self.schema_path))

    @property
    def schema(self):
        path = self.schema_path or django_setting("RICHTEXT", "SCHEMA_PATH")
        if not path:
            raise ImproperlyConfigured(
                _("%(format)s has no schema - give it schema_path=, or set ISIK['DJANGO']['RICHTEXT']['SCHEMA_PATH'].")
                % {"format": type(self).__name__}
            )
        return load_schema(path)

    def parse(self, doc):
        """`doc` as the schema's `Node`, checked - raising `ValidationError` on anything the schema refuses."""
        top = self.names["doc"]
        if not isinstance(doc, dict) or doc.get("type") != top:
            raise ValidationError(
                _("A %(format)s document is a JSON object of type %(doc)s.")
                % {"format": type(self).__name__, "doc": top},
                code="invalid_document",
            )
        try:
            node = Node.from_json(self.schema, doc)
            node.check()
        except Exception as error:
            raise ValidationError(
                _("Not a %(format)s document: %(error)s") % {"format": type(self).__name__, "error": error},
                code="invalid_document",
            ) from error
        return node

    def check(self, doc):
        self.parse(doc)

    def to_markdown(self, doc, *, references=None, round_trip=False):
        return markdown.write(self, self.parse(doc).to_json(), references=references, round_trip=round_trip)

    def from_markdown(self, text, variables=()):
        return markdown.read(self, text, variables).to_json()

    def to_text(self, doc):
        blocks = []
        self.parse(doc).descendants(lambda node, *_: _collect_text(node, blocks, self.names))
        return "\n\n".join(blocks)

    def references(self, doc, kind):
        found = []
        name, attr = (self.names["image"], self.attachment_attr) if kind == "attachment" else (kind, "id")
        _walk(doc, lambda node: node.get("type") == name and found.append((node.get("attrs") or {}).get(attr)))
        return [each for each in found if each is not None]

    def variables(self, doc):
        found = []
        name = self.names["variable"]
        _walk(doc, lambda node: node.get("type") == name and found.append((node.get("attrs") or {}).get("name")))
        return found


class Tiptap(ProseMirror):
    """`ProseMirror` under Tiptap's node and mark names."""

    tag = "tiptap"

    NAMES = {
        **ProseMirror.NAMES,
        "bullet_list": "bulletList",
        "ordered_list": "orderedList",
        "list_item": "listItem",
        "code_block": "codeBlock",
        "horizontal_rule": "horizontalRule",
        "hard_break": "hardBreak",
        "em": "italic",
        "strong": "bold",
        "ordered_list.start": "start",
        "code_block.language": "language",
    }


def _collect_text(node, blocks, names):
    if node.is_textblock:
        text = []
        node.for_each(lambda child, *_: text.append(_inline_text(child, names)))
        blocks.append("".join(text))
    # Into each block holding blocks, never into a block of text.
    return not node.is_textblock


def _inline_text(node, names):
    if node.type.name == names["hard_break"]:
        return "\n"
    if node.type.name == names["variable"]:
        return variable_text(node.attrs)
    if node.type.name == names["reference"]:
        return node.attrs.get("text") or ""
    return node.text or ""


def _walk(node, visit):
    if isinstance(node, dict):
        visit(node)
        for child in node.get("content") or ():
            _walk(child, visit)


def resolve_format(format):
    """`format` - a `Format`, or None for the one `ISIK['DJANGO']['RICHTEXT']['FORMAT']` names (a dotted path to
    one), else `Tiptap()`."""
    if format is not None:
        return format
    path = django_setting("RICHTEXT", "FORMAT")
    if path is None:
        return Tiptap()
    from django.utils.module_loading import import_string

    return import_string(path)
