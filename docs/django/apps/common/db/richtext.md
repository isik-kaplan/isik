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

A field with a variable that freezes - or taking references with `snapshot_when` - adds a companion column, `<field>_variables` - `{"frozen_at": ..., "values":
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
- `field.render_markdown(row, reader=None)`, `field.render_text(row, reader=None)` - the row's document with each
  value in its place; a variable with no value is `{{name}}`.
- `RichTextVariablesField(field_name)` (`isik.django.apps.common.db.richtext.drf`) - a read-only serializer field
  giving `variable_values(row)`.

## References

A document names rows of registered models - a person, a document - each as an inline `reference` node:

```json
{"type": "reference", "attrs": {"kind": "document", "id": "0190...", "show": "link", "text": "Privacy Policy"}}
```

The node holds the kind, the row's id (always a string), the way it's shown and its last known text - never an
address, and nothing else: a node with any other attribute is refused (`invalid_reference`).

```python
from isik.django.apps.common.db.richtext.references import Link, Mention, Reference, Referenced, Show, referenceable


@referenceable("document", label=_("Document"))
class DocumentReference(Reference):
    model = Document
    search = ["title", "key"]
    shows = {
        "link": Show(lambda document: Link(document.title, document.url), label=_("Title, linked")),
        "version": Show(lambda document: document.current_version().label, label=_("Version number")),
    }

    def queryset(self, user):
        return Document.objects.filter(published=True)


@referenceable("person", label=_("Person"))
class PersonReference(Reference):
    viewset = UserViewSet
    filters = {"is_active": "true"}
    hidden_text = _("Someone")
    shows = {"name": lambda person: person.get_full_name()}

    def hint(self, person):
        return person.email


body = RichTextField(
    references=["document", Referenced("person", mention=["@", Mention("[[", closes="]]")])],
    snapshot_when=lambda text: text.version.status == Status.PUBLISHED,
)
```

The module `ISIK['DJANGO']['RICHTEXT']['REFERENCES']` names - a dotted path - is imported once every app is ready,
registering its kinds. A `Reference`'s parts are each a default a subclass replaces:

| part | default | what it is |
|---|---|---|
| `model` | its viewset's queryset's | the model it names rows of |
| `queryset(user)` | nobody finds anything | the rows `user` may find - wins over `viewset` |
| `viewset` | none | a viewset of the project's whose `list` decides who finds what (below) |
| `filters` | none | that viewset's filters, fixed - a writer can't lift them |
| `search` | the viewset's `search_fields` | field names searched (`icontains`) for what's typed |
| `matching(rows, q)` | `search`'s fields | the rows a search for `q` finds - a reference with it searches its rows itself |
| `shows` | - | each way a row is shown, by key: a `Show` of a function of the row giving its text, a `Link(text, href)`, or None for nothing yet; a bare function is a `Show` labelled by its name. The first is the default |
| `mention` | `"@"` | how a writer types one: a string, `Mention(opens, closes=None)`, or a list |
| `typed` | none | a `Typed`, or a list: a pattern that, typed whole, names a row without a pick (below) |
| `hidden_text` | none | the text a reader who may not see the row gets instead of its last known one |
| `visible(reader, targets, *, auth=None, base=None)` | the rows `reader` may find, asked of its viewset with the asking request's `auth` and attributes (`base`) | which rows a reader sees shown - or override `visible_to(reader, target)` for one at a time |
| `resolve(ids)` | one query | `{str(pk): row}` of the rows that exist |
| `text(target)`, `hint(target)` | its first show's text; none | a row's line in a search, and a second one telling two apart |
| `when_referenced(target, by)`, `when_no_longer_referenced(target, by)` | nothing | its actions - see [references](../../references/README.md) |
| `when` | the field's snapshot, else each save | when its "referenced" action runs: `Moment.SAVE`, `Moment.SNAPSHOT`, or a function of the row |
| `act_again` | `False` | whether naming a row anew runs its actions again |
| `on_delete` | `OnDelete.KEEP` | deleting a row a text names: kept, `OnDelete.REFUSE`d, or a function of the target and its uses |

`RichTextField(references=...)` names the kinds a field takes - kinds, `Referenced(kind, mention=, typed=, filters=,
narrow=)` for a field's own terms (its own mentions and typed patterns, more fixed filters, `narrow(queryset, user)`), or
`EVERY_REFERENCE`. A `Show(..., frozen=False)` is always the row's as it is now; any other show of a field with
`snapshot_when` freezes. `RichTextField(language=lambda text: text.language)` - a function of the row giving a
language code - works its shows out in the row's language as it saves, freezes and is read, a text per language
showing a translated title in its own; unset, the active language.

### Typed

`Typed(pattern, field=)` or `Typed(pattern, find=)` (`isik.django.apps.common.db.richtext.typed`) - a pattern a writer
types whole, `ORD-1042`, to name a row without picking it:

```python
typed = Typed(r"ORD-([0-9]+)", field="number")
typed = Typed(r"~[a-z]+", find=lambda rows, texts: [(text, row) for row in rows for text in texts if ...])
```

`field` names a field of the kind's model: the pattern's group 1 - the whole match, without a group - goes through
that field's `clean()` and is looked up there, so `ORD-01042` finds number 1042, and a value the field refuses (one its
column can't hold among them) finds nothing. `find(rows, texts)` is given the rows the writer may find and the texts
the pattern matched, and gives a `(text, row)` pair for each row a text names. A text naming no row, several, or rows of
two kinds names none.

The pattern runs in Python on the server and in JavaScript in the editor, so `Typed` refuses one that the two read
differently or that could match slowly: it holds literals, classes (`[...]`, ranges, `^`), alternation, groups -
numbered, or `(?:...)` - and repeats, lazy ones too. No `.`, class escapes such as `\d`, anchors, lookarounds,
backreferences, named groups or flags; nothing that can match empty text. And at each choice it makes - a repeat going
on or stopping, which alternative it is in - the next character decides: `[0-9]{1,5}[0-9]{1,5}`, `(a+)+` and
`x(?:a|b)?b` are refused, each refusal naming the part at fault, and a text is matched in time linear in its length.
`typed.javascript` is the pattern rewritten for `new RegExp(javascript, "u")`, each literal written as JavaScript
reads it.

The editor finds the texts: a whole token, with `_`, `-` and `@` beside it - and `.` or `,` before a digit - counting
as part of it, so `ORD-10-5` names nothing unless a pattern takes it whole.

### Who finds what

A reference with `viewset` asks that viewset's `list` as the writer: its `initial()` runs - authentication, its
permissions, any guard a project put there - all but its throttles, then `filter_queryset(get_queryset())` with its
search and filters. A `NotFound`, `PermissionDenied` or `NotAuthenticated` means the writer finds none of that kind;
any other error surfaces. The viewset runs under the asking request's address, so one reading a key from it -
`/projects/<pk>/members/` - can't be named: a reference to it uses `queryset(user)`.

### Saving

`prepared_value(field, value, user, stored=None)` refuses naming a row the writer may not find and writes each
reference's text from its row. Only a (kind, id, show) new against `stored` is checked, so a colleague's document stays
saveable; one the writer may not find keeps its stored text, and showing it another way names it anew. Each refusal
is a `ValidationError` with `params` `kind` and `id`: `reference_not_found` - a row missing or not findable alike -
`unknown_kind`, `unknown_show`. `full_clean()` checks the nodes' shape, kind and show alone - it has no user.

A field with `snapshot_when` freezes each frozen show's text and address into its companion column, `"references":
[{kind, id, show, text, href}]` beside `"values"`, as it freezes variables. A show that gives None or raises when its
row would freeze refuses the save, and `full_clean()`, with `nothing_to_freeze` (`params` `kind`, `id`, `show`).

### Reading

`field.resolved_references(row, reader=None)` - each distinct (kind, id, show), `{kind, id, show, text, href,
hidden}`, as `reader` (unset, anonymous) sees it. A row the reader may see is its show now, or as it froze. One they
may not - or that's gone - is its last known text, unlinked, or `hidden_text` with `hidden: true`; a frozen show keeps
its frozen words either way, linked only while the reader may follow it. An address is an
http(s) one or a path of this site, refused otherwise when a show gives one. `field.render_markdown(row, reader)` and
`field.render_text(row, reader)` read the same way.

`to_markdown(value)` writes each reference as its text, linked where `references=` (resolved) link it;
`to_markdown(value, round_trip=True)` writes `[text](ref:kind/id#show)`, each part percent-encoded, which
`from_markdown()` reads back to one - it passes the same refusal as a node through `prepared_value()`.

### Where

A row's references may name rows living elsewhere - another schema, a tenant's database:

```python
ISIK["DJANGO"]["RICHTEXT"] = {
    ...,
    "REFERENCES_WHERE": "ops.tenancy.partition_of",   # f(row) -> where its references' rows are, None for here
    "REFERENCES_ENTER": "ops.tenancy.in_schema",      # f(where) -> a context manager reading there
}
```

Reading, saving (`prepared_value(row=...)`), freezing and the actions each enter the holding row's where around
reading its references' rows - and working out their shows. A page of rows is read once for each where its rows
have. A context manager raising `TargetsGone` as it's entered makes that where's rows found nowhere: a reader gets
each reference's last known text, unlinked, as for a row that's gone; a save refuses a reference it names anew and
keeps the texts of those it held; freezing refuses with `nothing_to_freeze`; an action stays due, for
`reference_use_drift(repair=True)` to run once its rows are there again. What has no row - a writer's search, a new
row's save - reads where the code already is. `isik.E037` refuses a `REFERENCES_WHERE` without a
`REFERENCES_ENTER`, and either that can't be imported or isn't callable.

### Over REST

- `RichTextSerializerField` refuses and writes references as `prepared_value()` does, for the asking user, each
  refusal `{"message", "code", "kind", "id"}` (and `"show"`); it gives each reader a document whose references read as
  they see them - a hidden one's stored text never leaves the server.
- `RichTextReferencesField(field_name)` - a read-only serializer field giving `resolved_references(row, reader)`.
- A list (`many=True`) reads its page's references together: each kind's rows found and checked once for every row
  it holds - a list or a queryset already read - the same queries for 2 rows as for 100, each row still in its own
  language with its own frozen shows. `resolve_page([(field, row), ...], reader)` does the same outside DRF.
- `RichTextModelSerializerMixin.save()` saves inside `acting(request.user)`, so its actions' `by.user` is the asking
  user. isik's `exception_handler` gives a refusal's items as they are.
- `ReferenceViewSet` (`isik.django.apps.common.db.richtext.references_drf`) - the picker's endpoints, routed by the
  project (`router.register("references", ReferenceViewSet, basename="reference")`); `permission_classes` a signed-in
  user, `page_size` DRF's `PAGE_SIZE` unless set, and `typed_limit` - set by the project - the most texts `typed/`
  takes at once. It carries `IdempotencyMixin`, `typed/` exempt as it writes nothing:

```
GET references/?field=app_label.Model.field
    [{"kind", "label", "mentions": [{"opens", "closes"}], "typed": [{"pattern"}], "shows": [{"key", "label"}],
      "filters": [{"name", "label", "type", "multiple", "choices": [{"value", "label"}] | null}]}]
GET references/search/?field=&q=&kind=&kind=&cursor=&<kind>.<filter>=
    {"groups": [{"kind", "label", "shows", "results": [{"id", "text", "hint"?}], "next"}]}
GET references/<kind>/<id>/?field=
    {"shows": [{"key", "label", "text", "href"}]}
POST references/typed/?field=  {"texts": [...]}
    {"matches": [{"text", "kind", "id", "show", "shown": {"text", "href"}}]}
```

Each answer is typed in the OpenAPI schema - `ReferenceKind`, `ReferenceMention`, `ReferenceTyped`, `ReferenceShow`,
`ReferenceFilter`, `ReferenceChoice`, `ReferenceSearch`, `ReferenceGroup`, `ReferenceOption`, `ReferenceTarget`,
`ReferenceShown`, `ReferenceTexts`, `ReferenceMatches`, `ReferenceMatch`, `ReferenceSeen`. A kind the writer may not
list is left out of the kinds, and searched by hand gives an empty group. `filters` are the
viewset's filterset's, less those fixed; a name a kind doesn't list is a 400. A cursor pages one kind.

A filter's `type` - a `ReferenceFilterType`, `ReferenceFilterTypeEnum` in a schema named by `enum_name_overrides()` -
is `"choice"` - a `ChoiceFilter`, `TypedChoiceFilter`, a multiple one (`"multiple": true`), and
those of rows: `ModelChoiceFilter`, `ModelMultipleChoiceFilter`, `AllValuesFilter`, `AllValuesMultipleFilter` -
`"boolean"` for a `BooleanFilter`, passed `true` or `false`, and `"text"` for any other. `choices` are a choice's own,
read from a filterset built for the asking request - a callable's read anew, `null_label`'s among them as `"null"`,
groups flattened, the empty one left out; a choice of rows has none (`null`), as its rows may be many or the writer's
to not see. `typed/` answers each of `texts` - at most `typed_limit`, a 400 past it, and a text sent twice answered
once - that names one row the writer may find through a kind's `typed`, `text` as sent, `show` the kind's first and
`shown` its text and address (both null where it shows nothing yet). Each pattern that matched a text is one query.

`isik.E037` refuses a reference that names no model, shows nothing, searches nothing or a field its model hasn't,
fixes a filter its viewset doesn't declare, types by what isn't a `Typed` or looks a pattern up in a field its model
hasn't, or names a viewset with no `list` or another model; a mention opening or
closing with nothing, a space, `{{` or `}}`; a field taking a kind not registered, closing a mention with what opens
one, or whose schema has no `reference` node; a `when` or `on_delete` that's neither its enum nor a function, a
reference acting on uses without `isik.django.apps.references` installed, and one acting once a field freezes that never
does. `isik.W011` warns of a reference nobody can find a row of.

## Formats

A `Format` checks a document, writes it as Markdown and reads it back, gives its plain text, and lists what it refers
to:

| method | what it does |
|---|---|
| `check(doc)` | raises `ValidationError` unless `doc` is a document of the format |
| `to_markdown(doc, references=None, round_trip=False)` | `doc` as Markdown - `ValueError` on what has no Markdown form, never dropping it; references as their text, linked where `references` link them, or `[text](ref:kind/id#show)` for the round trip |
| `from_markdown(text, variables=())` | the document the Markdown `text` is - each `{{name}}` of `variables` a variable, each `[text](ref:kind/id#show)` a reference |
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
