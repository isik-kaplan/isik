"""Rich text: `RichTextField`, the editor formats it holds - `Tiptap`, `ProseMirror`, or a `Format` of a project's
own - and the `Variable`s its documents show. On the `richtext` extra."""

from isik._internal import check_extra


check_extra("richtext", "prosemirror")
check_extra("richtext", "markdown_it")

from isik.django.apps.common.db.richtext.fields import RichTextField  # noqa: E402
from isik.django.apps.common.db.richtext.formats import Format, ProseMirror, Tiptap  # noqa: E402
from isik.django.apps.common.db.richtext.variables import Variable  # noqa: E402


__all__ = [
    "Format",
    "ProseMirror",
    "RichTextField",
    "Tiptap",
    "Variable",
]
