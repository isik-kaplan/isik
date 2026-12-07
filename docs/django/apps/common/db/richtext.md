# richtext

`isik.django.apps.common.db.richtext` (`isik[richtext]`) - `RichTextField`, a JSON column holding one editor
document, and the formats it holds: `Tiptap`, `ProseMirror`, or a `Format` of the project's own.

```python
from isik.django.apps.common.db.richtext import RichTextField, Tiptap

class Page(BaseModel):
    body = RichTextField(
        format=Tiptap(schema_path="frontend/tiptap-schema.json"), attachment_libraries=[LEGAL, SHARED]
    )
```

The column holds the editor's JSON tagged with its format - `{"format": "tiptap", "doc": {...}}` - so a column
says which format it holds. `field.wrap(doc)` makes that value, and `field.doc(value)` reads the document back.

## RichTextField

`RichTextField(format=None, attachment_libraries=None, attachment_storage="default", attachment_upload_to=None,
attachment_storages=None, **json_field_options)` - a `JSONField`:

- `format` - a `Format`. Unset, it's the one `ISIK['DJANGO']['RICHTEXT']['FORMAT']` names (a dotted path to a
  `Format` instance), else `Tiptap()`.
- `attachment_libraries` - given, its documents' images show attachments of those libraries
  ([attachments](../../attachments/README.md#the-fields-showing-them), with `attachment_storage`,
  `attachment_upload_to` and `attachment_storages`): `validate()` refuses an image showing one that doesn't exist, or one in none of them, and each save
  writes the row's `AttachmentUse` rows.

Neither the format nor the attachment options shape the column, so none is written to a migration - a schema file
moving moves no migration.

`validate()` - run by `full_clean()`, so by every save of a `BaseModel` - refuses a value of another shape or format,
and a document its schema refuses. `field.to_markdown(value)`, `field.from_markdown(text)`, `field.to_text(value)`
and `field.references(value, kind)` are the format's, through the stored value.

## Formats

A `Format` checks a document, writes it as Markdown and reads it back, gives its plain text, and lists what it refers
to:

| method | what it does |
|---|---|
| `check(doc)` | raises `ValidationError` unless `doc` is a document of the format |
| `to_markdown(doc)` | `doc` as Markdown - `ValueError` on what has no Markdown form, never dropping it |
| `from_markdown(text)` | the document the Markdown `text` is |
| `to_text(doc)` | its plain text, each block a paragraph - for search and a plain download |
| `references(doc, kind)` | `"attachment"`: each attachment its images show; a node's name: each such node's `id` (`"mention"`) |

`ProseMirror(schema_path=None, names=None, markdown=None, attachment_attr="attachment")` - documents of a ProseMirror
schema: plain ProseMirror, Milkdown, Remirror. `Tiptap(...)` is the same under Tiptap's names (`bulletList`,
`codeBlock`, `bold`, `italic`, ...), tagged `"tiptap"`.

- `schema_path` - the schema file; unset, `ISIK['DJANGO']['RICHTEXT']['SCHEMA_PATH']`. It's ProseMirror's schema
  spec as JSON, exported by the frontend's build (`writeProseMirrorSchema(await exportTiptapSchema(extensions), path)` from `@isikk/core/node`), without what only a browser
  reads. Documents are checked with prosemirror-py's `Node.from_json()` and `check()` - its content rules included.
- `names` - renames what Markdown reads and writes, over the format's `NAMES`: `{"em": "italic"}`. Two attributes
  are named there too: `ordered_list.start` and `code_block.language`.
- `markdown` - writes what has no Markdown form of its own: a node's name to a function of the node's JSON returning
  its Markdown, a mark's name to the `(before, after)` strings around its text.
- `attachment_attr` - the image attribute holding an attachment's id.

## Markdown

Written and read in Python alone - markdown-it-py's CommonMark parser, no Node at runtime. Modelled on
prosemirror-markdown: paragraphs, headings, block quotes, bullet and ordered lists, code blocks, horizontal rules,
hard breaks and images; emphasis, strong, code and links.

- An image showing an attachment is written `![alt](attachment:<id>)`, and read back to one.
- A node or mark with no Markdown form is written by its `markdown=` hook, or refused with `ValueError`.
- An empty paragraph - a blank line in the editor - has no Markdown form, and is left out.
- A hard break in a heading is a setext heading's, levels 1 and 2; at 3 to 6 it's refused.
- Where the schema's images are blocks (Tiptap's), one amid text in Markdown splits its paragraph.
- Text is escaped where Markdown would read it as markup; two lists of a kind in a row take turns at markers.

A document whose marks CommonMark can hold - which a property test generates in both formats' names - reads back as
itself. Emphasis whose delimiter sits between a letter and a link's or a code span's own punctuation is beyond
CommonMark, and reads back as text.

`isik.E032` refuses a `RichTextField` whose format isn't a `Format`, or names one that doesn't import, and one showing
attachments while the attachments app isn't installed ([checks](../checks.md)).
