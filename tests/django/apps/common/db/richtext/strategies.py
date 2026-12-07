"""Documents of a format, as JSON, each one CommonMark can hold - for the Markdown round trip."""

import string

from hypothesis import strategies as st


# The variables a document's fields declare - each read back from its {{name}}.
VARIABLES = ["company", "help"]
WORD = st.text(string.ascii_letters + string.digits, min_size=1, max_size=6)
# Text with no mark: what Markdown would read as markup included, so each has to be escaped.
PLAIN = st.text(string.ascii_letters + string.digits + " *_`[]<>#&;!-+=.()\\|~1{}", min_size=1, max_size=12)


def _words(draw):
    return " ".join(draw(st.lists(WORD, min_size=1, max_size=3)))


def _trimmed(draw):
    # Markdown drops a paragraph's leading and trailing spaces, and a line's after a hard break.
    text = draw(PLAIN).strip()
    return text or draw(WORD)


@st.composite
def spans(draw, names, code_alone, depth=0):
    """A run of inline content as nested spans - (marks, leaf) pairs, the marks of each span around it."""
    kinds = ["text", "text", "variable"] + (["mark"] if depth < 2 else [])
    kind = draw(st.sampled_from(kinds + (["code"] if depth == 0 or not code_alone else [])))
    if kind == "text":
        return [([], {"type": names["text"], "text": _trimmed(draw)})]
    if kind == "variable":
        return [([], {"type": names["variable"], "attrs": {"name": draw(st.sampled_from(VARIABLES))}})]
    if kind == "code":
        return [([{"type": names["code"]}], {"type": names["text"], "text": _words(draw)})]
    mark = draw(
        st.sampled_from(
            [
                {"type": names["em"]},
                {"type": names["strong"]},
                {"type": names["link"], "attrs": {"href": f"https://example.com/{draw(WORD)}", "title": None}},
                {"type": names["link"], "attrs": {"href": f"https://example.com/{draw(WORD)}", "title": draw(WORD)}},
            ]
        )
    )
    inner = []
    for index, child in enumerate(draw(st.lists(spans(names, code_alone, depth + 1), min_size=1, max_size=2))):
        # Marked text holds words alone - a mark's delimiters beside a space or punctuation aren't read as one.
        child = [
            (marks, {**leaf, "text": _words(draw)}) if not marks and "text" in leaf else (marks, leaf)
            for marks, leaf in child
        ]
        # A space between two spans - a delimiter between a letter and a link's ")" or code's "`" closes nothing.
        inner.extend([([], {"type": names["text"], "text": " "})] * bool(index) + child)
    # A mark holds no mark of its kind - a link no link.
    return [
        ([mark, *marks] if all(each["type"] != mark["type"] for each in marks) else marks, leaf)
        for marks, leaf in inner
    ]


@st.composite
def inline(draw, names, inline_image, code_alone, breaks=True):
    nodes = []
    for index in range(draw(st.integers(1, 3))):
        if breaks and index and draw(st.booleans()):
            nodes.append({"type": names["hard_break"]})
        elif index:
            nodes.append({"type": names["text"], "text": " "})
        if inline_image and draw(st.integers(0, 4)) == 0:
            nodes.append(draw(image(names)))
            continue
        for marks, leaf in draw(spans(names, code_alone)):
            nodes.append({**leaf, "marks": marks} if marks else leaf)
    return nodes


@st.composite
def image(draw, names):
    attrs = {"alt": draw(st.none() | WORD), "title": draw(st.none() | WORD)}
    if draw(st.booleans()):
        attrs["attachment"] = draw(WORD)
    else:
        attrs["src"] = f"https://example.com/{draw(WORD)}.png"
    return {"type": names["image"], "attrs": attrs}


@st.composite
def block(draw, names, inline_image, code_alone, depth=0):
    kinds = ["paragraph", "paragraph", "heading", "code_block", "horizontal_rule"]
    if not inline_image:
        kinds.append("image")
    if depth < 2:
        kinds += ["blockquote", "bullet_list", "ordered_list"]
    kind = draw(st.sampled_from(kinds))
    if kind == "paragraph":
        return {"type": names["paragraph"], "content": draw(inline(names, inline_image, code_alone))}
    if kind == "heading":
        level = draw(st.integers(1, 6))
        # A hard break in a heading is a setext heading's, levels 1 and 2 alone.
        content = draw(inline(names, inline_image, code_alone, breaks=level <= 2))
        return {"type": "heading", "attrs": {"level": level}, "content": content}
    if kind == "code_block":
        text = draw(st.text(string.ascii_letters + " `*#\n", max_size=20))
        node = {"type": names["code_block"], "attrs": {names["code_block.language"]: draw(st.none() | WORD)}}
        return {**node, "content": [{"type": "text", "text": text}]} if text else node
    if kind == "horizontal_rule":
        return {"type": names["horizontal_rule"]}
    if kind == "image":
        return draw(image(names))
    children = st.lists(block(names, inline_image, code_alone, depth + 1), min_size=1, max_size=2)
    if kind == "blockquote":
        return {"type": "blockquote", "content": draw(children)}
    items = [
        {
            "type": names["list_item"],
            "content": [
                {"type": names["paragraph"], "content": draw(inline(names, inline_image, code_alone))},
                *draw(st.lists(block(names, inline_image, code_alone, depth + 1), max_size=1)),
            ],
        }
        for _ in range(draw(st.integers(1, 3)))
    ]
    if kind == "bullet_list":
        return {"type": names["bullet_list"], "content": items}
    start = draw(st.integers(1, 20))
    return {"type": names["ordered_list"], "attrs": {names["ordered_list.start"]: start}, "content": items}


@st.composite
def documents(draw, names, inline_image, code_alone):
    return {"type": "doc", "content": draw(st.lists(block(names, inline_image, code_alone), min_size=1, max_size=4))}
