"""
Markdown for a `ProseMirror` format's documents, in Python alone - written from a document's JSON, read with
markdown-it-py's CommonMark parser into the format's schema. Modelled on prosemirror-markdown's defaults:
paragraphs, headings, block quotes, bullet and ordered lists, code blocks, horizontal rules, hard breaks and images;
emphasis, strong, code and links.

A node or mark with no Markdown form of its own is written by the format's `markdown=` hook for it, or refused with
`ValueError` - never dropped. An empty paragraph - a blank line in the editor - has no Markdown form, and is left
out. An image showing an attachment is written `![alt](attachment:<id>)`, and read back to one. A variable is
written as its value, else `{{name}}` - read back to one where its field declares the name. A reference is written
as its text, linked where it's resolved to an address - or, for the round trip, `[text](ref:kind/id#show)`, each
part percent-encoded, read back to one.
"""

import re
from urllib.parse import quote, unquote

from markdown_it import MarkdownIt
from prosemirror.model import Mark

from isik._internal.translation import gettext as _
from isik.django.apps.common.db.richtext.variables import NAME, variable_text


ATTACHMENT_SCHEME = "attachment:"
REFERENCE_SCHEME = "ref:"
_REFERENCE = re.compile(r"ref:([^/#]+)/([^/#]+)#([^/#]+)")
# A reference's parts are percent-encoded but for unreserved characters.
_KEPT = ""

_VARIABLE = re.compile(r"\{\{(" + NAME.pattern + r")\}\}")
# Escaped wherever they're written: each would otherwise open emphasis, code, a link or an autolink.
_ALWAYS = re.compile(r"([\\`*_\[\]<])")
# Two braces would open a variable.
_BRACES = re.compile(r"\{(?=\{)")
# An entity reference - `&amp;` - read as the character it names unless its `&` is escaped.
_ENTITY = re.compile(r"&(?=#?[A-Za-z0-9]+;)")
# At a line's start: a heading, a list item, a block quote, a setext underline or a thematic break - an ordered
# item's number is kept from being one by escaping what follows it, a digit having no escape.
_LINE_START = re.compile(r"^([#+\-=>])")
_CLOSING = re.compile(r"(\\*)(#+)$")
_NUMBERED = re.compile(r"^(\d+)([.)])")


def _escape(text):
    return _BRACES.sub(r"\\{", _ENTITY.sub(r"\\&", _ALWAYS.sub(r"\\\1", text)))


def _escape_line(text):
    """`text` escaped, at a line's start."""
    return _NUMBERED.sub(r"\1\\\2", _LINE_START.sub(r"\\\1", _escape(text)))


class _Writer:
    def __init__(self, format, references, round_trip):
        self.format = format
        self.resolved = {(each["kind"], each["id"], each["show"]): each for each in references or ()}
        self.round_trip = round_trip
        self.names = format.names
        self.roles = {name: role for role, name in format.names.items() if "." not in role}

    def role(self, node):
        return self.roles.get(node["type"])

    def blocks(self, nodes):
        written, previous = [], None
        for node in nodes:
            # Lists of a kind in a row are told apart by their markers, each the other's - one list otherwise.
            alternate = previous == (node["type"], False)
            block = self.block(node, alternate)
            if block is not None:
                written.append(block)
            previous = (node["type"], alternate)
        return "\n\n".join(written)

    def block(self, node, alternate):
        role, attrs, content = self.role(node), node.get("attrs") or {}, node.get("content") or []
        if role == "paragraph":
            return self.inline(content) or None
        if role == "heading":
            return self.heading(attrs["level"], content)
        if role == "blockquote":
            return _prefix(self.blocks(content), "> ", "> ", ">")
        if role in ("bullet_list", "ordered_list"):
            return self.list(role, attrs, content, alternate)
        if role == "code_block":
            text = "".join(child["text"] for child in content)
            fence = "`" * max([3, *(len(run) + 1 for run in re.findall(r"`+", text))])
            language = attrs.get(self.names["code_block.language"]) or ""
            return f"{fence}{language}\n{text}\n{fence}" if text else f"{fence}{language}\n{fence}"
        if role == "horizontal_rule":
            return "---"
        if role == "image":
            return self.image(attrs)
        return self.hooked(node)

    def heading(self, level, content):
        text = self.inline(content)
        if "\n" in text:
            # Only a setext heading - its text underlined - runs over lines, and only at levels 1 and 2.
            if level > 2:
                raise ValueError(
                    _("A level %(level)s heading holding a hard break has no Markdown form.") % {"level": level}
                )
            return f"{text}\n{'=' if level == 1 else '-'}"
        # A heading's closing #s would be read as part of its line, not its text - each escaped once: one escaped
        # already, at the line's start, follows an odd run of backslashes.
        return "#" * level + " " + _CLOSING.sub(_closing_escaped, text)

    def list(self, role, attrs, items, alternate):
        start = attrs.get(self.names["ordered_list.start"]) or 1
        written = []
        for number, item in enumerate(items, start):
            if role == "bullet_list":
                # "-" would make "- ---", an item holding a rule, a rule itself.
                marker = "+ " if alternate else "* "
            else:
                marker = f"{number}{')' if alternate else '.'} "
            written.append(_prefix(self.blocks(item.get("content") or []), marker, " " * len(marker), ""))
        return "\n".join(written)

    def inline(self, nodes):
        out, active = [], []
        every = [[mark for mark in node.get("marks") or [] if mark["type"] != self.names["code"]] for node in nodes]
        for index, node in enumerate(nodes):
            marks = every[index]
            coded = len(marks) != len(node.get("marks") or [])
            kept = next((at for at, mark in enumerate(active) if mark not in marks), len(active))
            for mark in reversed(active[kept:]):
                out.append(self.close(mark))
            active = active[:kept]
            for mark in sorted(marks, key=lambda mark, at=index: self.order(every, at, mark)):
                if mark not in active:
                    out.append(self.open(mark))
                    active.append(mark)
            role = self.role(node)
            if role == "text":
                text = node["text"]
                starts_line = not out or out[-1].endswith("\n")
                out.append(_code_span(text) if coded else (_escape_line if starts_line else _escape)(text))
            elif role == "hard_break":
                out.append("\\\n")
            elif role == "image":
                out.append(self.image(node.get("attrs") or {}))
            elif role == "variable":
                out.append(self.variable(node.get("attrs") or {}))
            elif role == "reference":
                linked = any(self.roles.get(mark["type"]) == "link" for mark in active)
                out.append(self.reference(node.get("attrs") or {}, linked))
            else:
                out.append(self.hooked(node))
        out.extend(self.close(mark) for mark in reversed(active))
        return "".join(out)

    def order(self, every, index, mark):
        """
        Where `mark` opens among the node's: the mark running on longest first, outermost - so it needn't close and
        open again around another - and of two running as long, a link: `[*a*](u)` reads back where `*[a](u)*`
        beside a letter doesn't.
        """
        return -_extent(every, index, mark), self.roles.get(mark["type"]) != "link"

    def open(self, mark):
        role = self.roles.get(mark["type"])
        if role == "em":
            return "*"
        if role == "strong":
            return "**"
        if role == "link":
            return "["
        return self.hooked_mark(mark)[0]

    def close(self, mark):
        role, attrs = self.roles.get(mark["type"]), mark.get("attrs") or {}
        if role == "em":
            return "*"
        if role == "strong":
            return "**"
        if role == "link":
            return f"]({_destination(attrs.get('href') or '')}{_title(attrs.get('title'))})"
        return self.hooked_mark(mark)[1]

    def image(self, attrs):
        attachment = attrs.get(self.format.attachment_attr)
        source = f"{ATTACHMENT_SCHEME}{attachment}" if attachment is not None else attrs.get("src") or ""
        alt = _escape(attrs.get("alt") or "")
        return f"![{alt}]({_destination(source)}{_title(attrs.get('title'))})"

    def variable(self, attrs):
        value = attrs.get("value")
        return variable_text(attrs) if value is None else _escape(variable_text(attrs))

    def reference(self, attrs, linked):
        key = (attrs.get("kind"), attrs.get("id"), attrs.get("show"))
        if self.round_trip:
            if linked:
                raise ValueError(_("A reference inside a link has no Markdown form to read back."))
            kind, id, show = (quote(str(part), safe=_KEPT) for part in key)
            text = _escape(attrs.get("text") or "")
            return f"[{text}]({REFERENCE_SCHEME}{kind}/{id}#{show})"
        resolved = self.resolved.get(key, {})
        text = _escape(resolved.get("text", attrs.get("text")) or "")
        href = resolved.get("href")
        return f"[{text}]({_destination(href)})" if href and not linked else text

    def hooked(self, node):
        name = node["type"]
        hook = self.format.markdown.get(name)
        if hook is None:
            raise ValueError(
                _("%(name)s has no Markdown form - give the format markdown={%(name)r: ...}.") % {"name": name}
            )
        return hook(node)

    def hooked_mark(self, mark):
        name = mark["type"]
        hook = self.format.markdown.get(name)
        if hook is None:
            raise ValueError(
                _("The mark %(name)s has no Markdown form - give the format markdown={%(name)r: (before, after)}.")
                % {"name": name}
            )
        return hook


def _closing_escaped(run):
    backslashes, hashes = run.group(1), run.group(2)
    if len(backslashes) % 2:
        return backslashes + "#" + "\\#" * (len(hashes) - 1)
    return backslashes + "\\#" * len(hashes)


def _extent(every, index, mark):
    """How many nodes from `index` on carry `mark`, `every` being each node's marks."""
    # The empty marks after the last node end every run.
    return next(count for count, marks in enumerate([*every[index:], ()]) if mark not in marks)


def _prefix(text, first, rest, blank):
    """`text` with `first` before its first line and `rest` before each other - `blank` before an empty one."""
    head, *tail = text.split("\n")
    return "\n".join([first + head, *(rest + line if line else blank for line in tail)])


def _code_span(text):
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * (longest + 1)
    # A space each side when it starts or ends with a backtick or a space, which CommonMark strips back off.
    padded = f" {text} " if text[:1] in "` " or text[-1:] in "` " else text
    return f"{ticks}{padded}{ticks}"


def _destination(url):
    if not url or re.search(r"[\s()<>]", url):
        return "<" + url.replace("<", "%3C").replace(">", "%3E") + ">"
    return url.replace("\\", "\\\\")


def _title(title):
    if not title:
        return ""
    return ' "' + title.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write(format, doc, references=None, round_trip=False):
    """
    The Markdown `doc` - a document of `format`, as JSON - is: each reference linked where `references` link it, or
    written for `round_trip`.
    """
    return _Writer(format, references, round_trip).blocks(doc.get("content") or [])


class _Reader:
    def __init__(self, format, variables):
        self.format = format
        self.schema = format.schema
        self.names = format.names
        self.variables = set(variables)

    def node_type(self, role):
        name = self.names[role]
        if name not in self.schema.nodes:
            raise ValueError(
                _("The schema has no %(name)s node for Markdown's %(role)s.") % {"name": name, "role": role}
            )
        return self.schema.nodes[name]

    def mark(self, role, attrs=None):
        name = self.names[role]
        if name not in self.schema.marks:
            raise ValueError(
                _("The schema has no %(name)s mark for Markdown's %(role)s.") % {"name": name, "role": role}
            )
        return self.schema.mark(name, attrs)

    def make(self, role, attrs=None, content=None, marks=None):
        node_type = self.node_type(role)
        known = {key: value for key, value in (attrs or {}).items() if key in node_type.attrs}
        return node_type.create(known or None, content, marks)

    def read(self, text):
        parser = MarkdownIt("commonmark", {"html": False})
        # An escaped character apart from the text around it - `\{{name}}` being no variable.
        parser.disable("text_join")
        # A link's destination as written - markdown-it would percent-encode it.
        parser.normalizeLink = lambda url: url
        stack = [(None, [])]
        for token in parser.parse(text):
            kind = token.type
            if kind.endswith("_open"):
                stack.append((token, []))
            elif kind.endswith("_close"):
                opened, content = stack.pop()
                self.closed(kind.removesuffix("_close"), opened, content, stack[-1][1])
            elif kind == "inline":
                stack[-1][1].extend(self.inline(token.children or []))
            elif kind in ("fence", "code_block"):
                code = token.content.removesuffix("\n")
                # An indented block's info is empty.
                language = token.info.strip() or None
                stack[-1][1].append(
                    self.make(
                        "code_block",
                        {self.names["code_block.language"]: language},
                        [self.schema.text(code)] if code else None,
                    )
                )
            elif kind == "hr":
                stack[-1][1].append(self.make("horizontal_rule"))
            else:
                raise ValueError(_("Markdown's %(kind)s has no node to read into.") % {"kind": kind})
        return self.make("doc", None, stack[0][1])

    def closed(self, kind, token, content, parent):
        if kind == "paragraph":
            # A schema with no image node holds no image here - one in the Markdown is refused as it's read.
            image = self.schema.nodes.get(self.names["image"])
            if image is None or not image.is_block:
                parent.append(self.make("paragraph", None, content))
                return
            # Where images are blocks, one amid text splits its paragraph.
            run = []
            for node in content:
                if node.type is image:
                    if run:
                        parent.append(self.make("paragraph", None, run))
                    parent.append(node)
                    run = []
                else:
                    run.append(node)
            if run or not content:
                parent.append(self.make("paragraph", None, run))
        elif kind == "heading":
            parent.append(self.make("heading", {"level": int(token.tag[1:])}, content))
        elif kind == "blockquote":
            parent.append(self.make("blockquote", None, content))
        elif kind == "bullet_list":
            parent.append(self.make("bullet_list", None, content))
        elif kind == "ordered_list":
            start = token.attrGet("start") or 1
            parent.append(self.make("ordered_list", {self.names["ordered_list.start"]: start}, content))
        elif kind == "list_item":
            parent.append(self.make("list_item", None, content))
        else:
            raise ValueError(_("Markdown's %(kind)s has no node to read into.") % {"kind": kind})

    def inline(self, tokens):
        nodes, marks = [], []
        # The (kind, id, show) and text of a reference being read - its link's text.
        reading = None
        for token in tokens:
            kind = token.type
            if reading is not None:
                if kind == "link_close":
                    reading[1].append("")
                    nodes.append(self.reference(reading, Mark.set_from(marks)))
                    reading = None
                else:
                    reading[1].append(token.content or "")
                continue
            if kind == "link_open" and _REFERENCE.fullmatch(token.attrGet("href")):
                reading = (_REFERENCE.fullmatch(token.attrGet("href")).groups(), [])
                continue
            if kind == "text":
                nodes.extend(self.text(token.content, Mark.set_from(marks)))
            elif kind == "text_special":
                nodes.append(self.schema.text(token.content, Mark.set_from(marks)))
            elif kind == "softbreak":
                nodes.append(self.schema.text(" ", Mark.set_from(marks)))
            elif kind == "hardbreak":
                nodes.append(self.make("hard_break"))
            elif kind == "code_inline":
                nodes.append(self.schema.text(token.content, Mark.set_from([*marks, self.mark("code")])))
            elif kind in ("em_open", "strong_open"):
                marks.append(self.mark(kind.removesuffix("_open")))
            elif kind == "link_open":
                marks.append(self.mark("link", {"href": token.attrGet("href"), "title": token.attrGet("title")}))
            elif kind in ("em_close", "strong_close", "link_close"):
                marks.pop()
            elif kind == "image":
                nodes.append(self.image(token))
            else:
                raise ValueError(_("Markdown's %(kind)s has no node to read into.") % {"kind": kind})
        return nodes

    def text(self, content, marks):
        """`content`'s text, each `{{name}}` of a declared variable a variable."""
        nodes, at = [], 0
        for found in _VARIABLE.finditer(content):
            if found.group(1) in self.variables:
                if found.start() > at:
                    nodes.append(self.schema.text(content[at : found.start()], marks))
                nodes.append(self.make("variable", {"name": found.group(1)}, marks=marks))
                at = found.end()
        if at < len(content):
            nodes.append(self.schema.text(content[at:], marks))
        return nodes

    def reference(self, reading, marks):
        (kind, id, show), text = reading
        attrs = {"kind": unquote(kind), "id": unquote(id), "show": unquote(show), "text": "".join(text)}
        return self.make("reference", attrs, marks=marks)

    def image(self, token):
        source = token.attrGet("src") or ""
        attrs = {"alt": token.content or None, "title": token.attrGet("title")}
        if source.startswith(ATTACHMENT_SCHEME):
            attrs[self.format.attachment_attr] = source.removeprefix(ATTACHMENT_SCHEME)
        else:
            attrs["src"] = source
        return self.make("image", attrs)


def read(format, text, variables=()):
    """The document of `format` the Markdown `text` is, as the schema's `Node` - each `{{name}}` of `variables` a
    variable."""
    return _Reader(format, variables).read(text)
