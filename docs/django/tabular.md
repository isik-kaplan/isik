# Tabular exports

`isik.django.tabular` declares a table of a model's rows that a person exports as CSV. The table declares the
columns and who may see each. The person chooses which columns to export, and how each related column is laid out.
`isik.django.tabular_drf` adds `columns/` and `preview/` to a list viewset. The export runs as a task of the
[tasks app](apps/tasks/README.md) (`tasks` extra).

```python
from isik.django.tabular import Column, Related, declare_table, table_task
from isik.django.tabular_drf import viewset_rows

people = declare_table(
    "people",
    model=User,
    title=_("People"),
    rows=viewset_rows("people.views.PersonViewSet"),
    chunk_size=500,
    columns=[
        Column("email", _("Email")),
        Column("team__name", _("Team"), group=_("Work")),
        Column("name", _("Name"), value=lambda user: user.get_full_name()),
        Column("salary", _("Salary"), may_see=Permission.PEOPLE_SEE_SALARY),
        Column("joined_at", _("Joined"), render=lambda value: f"{value:%d.%m.%Y}"),
        Related(
            "labellings",
            _("Label"),
            fields=[Column("label__name", _("name")), Column("added_by__email", _("added by"))],
            separator="; ",
            most=20,
            main="label__name",
            queryset=lambda: Labelling.objects.order_by("created_at"),
        ),
    ],
)

table_task(
    "people.export_table",
    people,
    title=_("Export people"),
    secret=[],
    filename=lambda run: f"people-{run.created_at:%Y-%m-%d}.csv",
    language=lambda user: user.language if user else None,
    may_start=Permission.PEOPLE_EXPORT_PEOPLE,
)
```

## Columns

- `Column(key, label, value=None, may_see=None, select_related=(), prefetch_related=(), group="", render=...)`:
  - `key` is a field path, such as `team__name`, read through `select_related`.
  - With `value=`, `key` is a name of the table's own, and `value(row)` reads the cell. The relations it reads go
    in `select_related` and `prefetch_related`.
  - `may_see` is what a person must hold to export the column: a permission's name, a list of them, or
    `all_of()`/`any_of()`. With None, anyone who may export the table may export it.
  - `render(value)` writes the cell. The default is `render_value()`:
    - None is written as "";
    - a boolean as Yes or No, translated;
    - a time in the current time zone, and a date, in ISO form without an offset;
    - anything else as its text.
- `Related(key, label, fields, separator=", ", most=None, layouts=("joined", "numbered"), may_see=None,
  queryset=None, group="")`: the rows `key` relates a row to, through a reverse foreign key or a many-to-many.
  - Each related field has a key of its own, the relation's and the field's: `labellings.label__name`.
  - A person lays the related rows out in one of two ways. `layouts` says which are allowed:
    - `joined`: one column per field, with the rows' values one after another and `separator` between them;
    - `numbered`: a column per field for each related row, as many as the row with the most has, up to `most`.
      One more column per field joins the rest, only where some row has more.
  - `main` names the field that names a related row. Its heading is the related column's alone ("Label 1"), and the
    other fields' headings follow it ("Label 1 added by"). Without `main`, where more than one field is chosen,
    each heading follows a colon ("Label 1: added by"). The picker (`as_data()`) shows each field's own label.
  - Related rows are prefetched, in `queryset()`'s order where it is given.

A table reads its rows in a fixed number of queries, however many there are, following only the relations its chosen columns read: what a list viewset's queryset selects or prefetches for its own answers is left out. With `chunk_size`, it reads that many
rows at a time. Every text cell is formula-safe (`formula_safe()`): one that starts a formula (`=`, `+`, `-`, `@`, a
tab or a carriage return) is written after a `'`. A text of only a sign, digits, spaces and `().-` is left as it
is, such as a phone number.

## A table

- `Table.as_data(user)`: the columns `user` may export, by key and label, in their groups. Each group sits where its
  first column is. A related column lists the fields `user` may see, and its `layouts`.
- `Table.choose(user, keys=None, numbered=())`: the columns `keys` name, in their order. With None, every column
  `user` may export. `numbered` names the related columns laid out numbered; the rest are joined. It raises
  `Refused`, naming each key in `keys`, for:
  - a key the table doesn't have;
  - a key `user` may not export;
  - a layout a related column doesn't allow.
- `Table.preview(user, keys, *, count, numbered=(), filters=None, queryset=None)`: returns
  `{"header", "rows", "total"}`. It holds the first `count` rows, with numbered columns as wide as those rows need,
  and how many rows the export has.
- `Table.write_csv(out, user, keys, *, numbered=(), filters=None, progress=None)`: writes the CSV. It calls
  `progress(done, total)` after each chunk and at the end, and returns `{"rows", "columns"}`.

`rows(user, filters)` gives the rows `user` exports. Without it, the table exports every row of the model.

## Exporting

`table_task(name, table, *, title, secret, filename, language=None, may_start_if=None, **options)` declares a
task with `files` set:

- A run takes `columns`, `numbered` and `filters`, and writes its rows to a temporary file a chunk at a time.
- It reports its progress as it goes, so a person can stop it.
- It keeps the file as the run's file, called `filename` or `filename(run)`.
- It writes in `language(user)`'s language where `language` is given, else in the worker's.
- A person may start it only for columns and layouts they may export. This is checked before `may_start_if`.
- Their run exports what they may export at the time it runs.
- The result is `{"rows": n, "columns": n}`.

## Over a list viewset

```python
class PersonViewSet(TabularMixin, BaseModelViewSet):
    table = "people"
    export_permission = Permission.PEOPLE_EXPORT_PEOPLE
    preview_most = 20
```

- `GET <list>/columns/` answers `Table.as_data()`.
- `GET <list>/preview/?tabular_columns=email&tabular_columns=labellings.label__name&tabular_numbered=labellings&tabular_rows=5&<the list's own query>`
  previews the list's own rows, with its filters and search applied, up to `preview_most` of them.

Both actions need `export_permission`. Without it they are refused, with `missing` where the project shows it. A
column the caller may not export is a 403 `columns_refused` that names the column under `columns`.

drf-spectacular names the answers after the viewset, such as `PersonColumns` and `PersonPreview`.

The export is started like any task:

```
POST task-runs/ {"task": "people.export_table", "kwargs": {"columns": [...], "numbered": [...], "filters": "<the list's query string>"}}
```

`viewset_rows(viewset)` reads the export's rows in the worker through the same viewset, as the person who started
it. For an export the system started, it reads them as an anonymous user.
