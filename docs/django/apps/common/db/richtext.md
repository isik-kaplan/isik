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
attachment_storages=None, variables=(), snapshot_when=None, **json_field_options)` - a `JSONField`:

- `format` - a `Format`. Unset, it's the one `ISIK['DJANGO']['RICHTEXT']['FORMAT']` names (a dotted path to a
  `Format` instance), else `Tiptap()`.
- `attachment_libraries` - given, its documents' images show attachments of those libraries
  ([attachments](../../attachments/README.md#the-fields-showing-them), with `attachment_storage`,
  `attachment_upload_to` and `attachment_storages`): `validate()` refuses an image showing one that doesn't exist, or one in none of them, and each save
  writes the row's `AttachmentUse` rows.
- `variables`, `snapshot_when` - the [variables](#variables) its documents show.

Neither the format nor the attachment options shape the column, so none is written to a migration - a schema file
moving moves no migration.

`validate()` - run by `full_clean()`, so by every save of a `BaseModel` - refuses a value of another shape or format,
a document its schema refuses, and one showing a variable the field doesn't declare (code `variable`). `field.to_markdown(value)`, `field.from_markdown(text)`, `field.to_text(value)`
and `field.references(value, kind)` are the format's, through the stored value.

## Variables

```python
from isik.common.utils.functional import returns
from isik.django.apps.common.db.richtext import RichTextField, Variable

body = RichTextField(
    variables=[
        Variable("company", label=_("Company name"), value=returns(settings.COMPANY_NAME), snapshot=True),
        Variable("version", label=_("Version"), value=lambda text: text.version.number, source="version.number"),
    ],
    snapshot_when=lambda text: text.version.status == Status.PUBLISHED,
)
```

A document shows a variable as an inline atom node, `{"type": "variable", "attrs": {"name": "company"}}` - the
schema's `variable` node, with `name`, `value` and `source` attributes, each defaulting to null (`Variable` from
`@isikk/core/richtext/tiptap`). Saved, each variable node keeps its `name` alone.

`Variable(name, *, label, value, source=None, snapshot=False)`:

- `name` - a letter or `_`, then letters, digits and `_`.
- `value` - a function of the row: `returns(x)` for a value the row doesn't change. With no row - a document being
  written - it's called with None, unless `source` is given; one failing with None is refused naming the variable,
  asking for `source`.
- `source` - where its value comes from (`"version.number"`), given in its place where there's no row.
- `snapshot` - its value frozen the first time the row is saved with `snapshot_when(row)` true, or
  `field.freeze(row)` is called, and kept from then on.

A field with a variable that freezes adds a companion column, `<field>_variables` - `{"frozen_at": ..., "values":
{name: value}}`, a `JSONField` written as the row is saved with it (a `save(update_fields=...)` leaving it out freezes
nothing) - and needs `snapshot_when`. Each frozen value is a JSON value (dates and decimals as Django's JSON encoder
writes them).

- `field.freeze(row)` - freezes `row`'s snapshot variables into its companion column, unsaved: True where it froze
  them, False where they were frozen already or the field freezes none. For a row that freezes as something else is
  saved - a document's texts as their version is published.
- `field.variable_values(row)` - each variable, `{name, label, snapshot, value, source, frozen_at}`: a frozen one's
  value as it froze, else its value for the row; with `row` None, one with a `source` has no value.
- `field.render_json(row, value=None)` - `value` (unset, the row's) with each variable node's `value` and `source`
  given - still a document of its format, for an editor to render. `row` None renders a document no row holds.
- `field.render_markdown(row)`, `field.render_text(row)` - the row's document with each value in its place; a
  variable with no value is `{{name}}`.
- `RichTextVariablesField(field_name)` (`isik.django.apps.common.db.richtext.drf`) - a read-only serializer field
  giving `variable_values(row)`.

## Formats

A `Format` checks a document, writes it as Markdown and reads it back, gives its plain text, and lists what it refers
to:

| method | what it does |
|---|---|
| `check(doc)` | raises `ValidationError` unless `doc` is a document of the format |
| `to_markdown(doc)` | `doc` as Markdown - `ValueError` on what has no Markdown form, never dropping it |
| `from_markdown(text, variables=())` | the document the Markdown `text` is - each `{{name}}` of `variables` a variable |
| `to_text(doc)` | its plain text, each block a paragraph - for search and a plain download |
| `references(doc, kind)` | `"attachment"`: each attachment its images show; a node's name: each such node's `id` (`"mention"`) |
| `variables(doc)` | the name of each variable it shows - None for one naming none |

`ProseMirror(schema_path=None, names=None, markdown=None, attachment_attr="attachment")` - documents of a ProseMirror
schema: plain ProseMirror, Milkdown, Remirror. `Tiptap(...)` is the same under Tiptap's names (`bulletList`,
`codeBlock`, `bold`, `italic`, ...), tagged `"tiptap"`.

- `schema_path` - the schema file; unset, `ISIK['DJANGO']['RICHTEXT']['SCHEMA_PATH']`. It's ProseMirror's schema
  spec as JSON, exported by the frontend's build (`writeProseMirrorSchema(await exportTiptapSchema(extensions), path)`
  from `@isikk/core/node`), without what only a browser reads. Documents are checked with prosemirror-py's `Node.from_json()` and `check()` - its content rules included.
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
- A variable is written as its value, else `{{name}}` - read back to one where the field declares the name. Two
  braces in text are escaped, `\{{`, so they read back as text.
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
