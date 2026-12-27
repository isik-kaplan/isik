"""
Tables of a model's rows a person exports - the columns each may see, their related rows laid out in columns, and
every cell safe to open in a spreadsheet:

    people = declare_table(
        "people",
        model=User,
        title=_("People"),
        rows=lambda user, filters: User.objects.filter(is_active=True),
        columns=[
            Column("email", _("Email")),
            Column("team__name", _("Team")),
            Column("name", _("Name"), value=lambda user: user.get_full_name()),
            Column("salary", _("Salary"), may_see=Permission.PEOPLE_SEE_SALARY),
            Related(
                "phones",
                _("Phone"),
                fields=[Column("number", _("number")), Column("kind", _("kind"))],
                layout=Numbered(most=3, rest=Joined("; ")),
            ),
            Related("tags", _("Tags"), fields=[Column("name", _("name"))], layout=Joined(", ")),
        ],
    )

    people.preview(user, ["email", "phones"], count=5)
    people.write_csv(out, user, ["email", "phones"])
    table_task("people.export_table", people, title=_("Export people"), secret=[], filename="people.csv",
               may_start=Permission.PEOPLE_EXPORT_PEOPLE)

A column's `group` - a label, "" for none - says what it's offered beside (`Table.as_data()`). A column's key is a
field path (`team__name`, read through `select_related`) or, with `value=`, a name of the
table's own - its value then read by `value(row)`, which names what it reads in `select_related` and
`prefetch_related`. A related column's rows are prefetched, in `queryset()`'s order where it's given: a table reads
its rows in a fixed number of queries, whatever their number.
"""

import csv
from dataclasses import dataclass, field
from functools import reduce
from io import StringIO

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Prefetch

from isik._internal.translation import gettext as _
from isik.django.permissions import Requirement, requirement_of


# What a spreadsheet reads as the start of a formula - a text cell starting with one is written after a "'".
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def formula_safe(value):
    """`value` as a spreadsheet reads it as text: a text starting a formula after a "'"; anything else as it is."""
    return f"'{value}" if isinstance(value, str) and value.startswith(FORMULA_STARTS) else value


def _text(value):
    return "" if value is None else str(value)


def _requirement(value):
    return None if value is None else requirement_of(value)


@dataclass(frozen=True)
class Column:
    """
    One column: `key`, its `label`, and `value(row)` - else the field path `key` names. `may_see`: what a person
    must hold to export it; None, anybody who may export the table.
    """

    key: str
    label: str
    value: object = None
    may_see: Requirement = None
    select_related: tuple = ()
    prefetch_related: tuple = ()
    group: str = ""

    def __post_init__(self):
        object.__setattr__(self, "may_see", _requirement(self.may_see))

    def read(self, row):
        """This column's value of `row` - None where a relation on its path is empty."""
        if self.value is not None:
            return self.value(row)
        return reduce(lambda found, name: None if found is None else getattr(found, name), self.key.split("__"), row)

    def selects(self):
        """The relations to follow in the rows' query - a field path's, and those `value` reads."""
        through = self.key.rsplit("__", 1)[0] if self.value is None and "__" in self.key else None
        return (*self.select_related, *([through] if through else []))


@dataclass(frozen=True)
class Joined:
    """A related column's rows in one column, each value joined by `separator`."""

    separator: str


@dataclass(frozen=True)
class Numbered:
    """
    A related column's rows one each in numbered columns, the first `most` of them - and, with `rest`, a last
    column joining the others.
    """

    most: int
    rest: Joined = None

    def __post_init__(self):
        if not isinstance(self.most, int) or self.most < 1:
            raise ImproperlyConfigured(_("Numbered(most=) is how many numbered columns: 1 or more."))


@dataclass(frozen=True)
class Related:
    """
    The rows `key` relates a row to - a reverse foreign key or a many-to-many - each read by `fields`, laid out by
    `layout` (`Joined` or `Numbered`), in `queryset()`'s order where it's given.
    """

    key: str
    label: str
    fields: tuple
    layout: object
    may_see: Requirement = None
    queryset: object = None
    group: str = ""

    def __post_init__(self):
        object.__setattr__(self, "fields", tuple(self.fields))
        object.__setattr__(self, "may_see", _requirement(self.may_see))
        if not self.fields:
            raise ImproperlyConfigured(_("Related %(key)s reads no fields.") % {"key": self.key})
        if not isinstance(self.layout, (Joined, Numbered)):
            raise ImproperlyConfigured(_("Related %(key)s's layout is Joined or Numbered.") % {"key": self.key})

    def _named(self, field_column, number=None):
        if len(self.fields) == 1 and number is None:
            return str(self.label)
        if len(self.fields) == 1:
            return _("%(related)s %(number)s") % {"related": self.label, "number": number}
        if number is None:
            return _("%(related)s: %(field)s") % {"related": self.label, "field": field_column.label}
        return _("%(related)s %(number)s: %(field)s") % {
            "related": self.label,
            "number": number,
            "field": field_column.label,
        }

    def _rest_named(self, field_column):
        if len(self.fields) == 1:
            return _("%(related)s, the rest") % {"related": self.label}
        return _("%(related)s, the rest: %(field)s") % {"related": self.label, "field": field_column.label}

    def header(self):
        """This related column's header cells."""
        if isinstance(self.layout, Joined):
            return [self._named(each) for each in self.fields]
        numbered = [self._named(each, number) for number in range(1, self.layout.most + 1) for each in self.fields]
        rest = [self._rest_named(each) for each in self.fields] if self.layout.rest is not None else []
        return numbered + rest

    def _joined(self, rows, field_column, separator):
        return separator.join(_text(field_column.read(row)) for row in rows)

    def cells(self, row):
        """`row`'s cells of this related column."""
        related = list(getattr(row, self.key).all())
        if isinstance(self.layout, Joined):
            return [self._joined(related, each, self.layout.separator) for each in self.fields]
        cells = []
        for index in range(self.layout.most):
            cells += [each.read(related[index]) if index < len(related) else None for each in self.fields]
        if self.layout.rest is not None:
            rest = related[self.layout.most :]
            cells += [self._joined(rest, each, self.layout.rest.separator) for each in self.fields]
        return cells

    def prefetch(self):
        """How its rows are read: one query, following what its fields read."""
        queryset = self.queryset() if self.queryset is not None else None
        selects = [path for each in self.fields for path in each.selects()]
        prefetches = [path for each in self.fields for path in each.prefetch_related]
        if queryset is not None and selects:
            queryset = queryset.select_related(*selects)
        if queryset is not None and prefetches:
            queryset = queryset.prefetch_related(*prefetches)
        return Prefetch(self.key, queryset=queryset)


class Refused(Exception):
    """A column a person may not export, or that the table hasn't - each key named."""

    def __init__(self, message, *, keys=()):
        super().__init__(message)
        self.keys = keys

    def __reduce__(self):
        # A worker's result is pickled - with its keys, which aren't among its arguments.
        return type(self), (self.args[0],), {"keys": self.keys}


@dataclass(frozen=True)
class Table:
    """A table of `model`'s rows: built by `declare_table()`."""

    name: str
    model: object
    title: str
    columns: tuple
    rows: object = None
    chunk_size: int = None
    by_key: dict = field(default_factory=dict, compare=False, repr=False)

    def offered(self, user):
        """The columns `user` may export, in order - all of them for no person (the system)."""
        return [each for each in self.columns if user is None or each.may_see is None or each.may_see.held_by(user)]

    def chosen(self, user, keys=None):
        """
        The columns `keys` name, in their order - every one `user` may export for None - raising `Refused` for a key
        the table hasn't, or that `user` may not export.
        """
        if keys is None:
            return self.offered(user)
        unknown = [key for key in keys if key not in self.by_key]
        if unknown:
            raise Refused(
                _("%(table)s has no column %(keys)s.") % {"table": self.name, "keys": ", ".join(unknown)}, keys=unknown
            )
        offered = {each.key for each in self.offered(user)}
        hidden = [key for key in keys if key not in offered]
        if hidden:
            raise Refused(_("You may not export %(keys)s.") % {"keys": ", ".join(hidden)}, keys=hidden)
        return [self.by_key[key] for key in dict.fromkeys(keys)]

    def as_data(self, user):
        """
        What `user` is offered of it: its name, title, and the columns they may export by key and label - a related
        one with its fields' labels - in their groups, each group where its first column is.
        """
        groups = {}
        for each in self.offered(user):
            column = {"key": each.key, "label": str(each.label)}
            if isinstance(each, Related):
                column["fields"] = [str(one.label) for one in each.fields]
            groups.setdefault(str(each.group), []).append(column)
        return {
            "name": self.name,
            "title": str(self.title),
            "groups": [{"label": label, "columns": columns} for label, columns in groups.items()],
        }

    def header(self, chosen):
        """The header cells of `chosen` columns."""
        cells = []
        for each in chosen:
            cells += each.header() if isinstance(each, Related) else [str(each.label)]
        return cells

    def query(self, chosen, queryset):
        """`queryset` following every relation `chosen` columns read."""
        selects = [path for each in chosen if isinstance(each, Column) for path in each.selects()]
        prefetches = [path for each in chosen if isinstance(each, Column) for path in each.prefetch_related]
        prefetches += [each.prefetch() for each in chosen if isinstance(each, Related)]
        if selects:
            queryset = queryset.select_related(*selects)
        return queryset.prefetch_related(*prefetches) if prefetches else queryset

    def lines(self, chosen, queryset):
        """Each row of `queryset` as its cells of `chosen` columns, formula-safe."""
        queryset = self.query(chosen, queryset)
        for row in queryset.iterator(chunk_size=self.chunk_size) if self.chunk_size else queryset:
            cells = []
            for each in chosen:
                cells += each.cells(row) if isinstance(each, Related) else [each.read(row)]
            yield [formula_safe(_text(cell)) for cell in cells]

    def queryset_for(self, user, filters=None):
        """The rows `user` exports: `rows(user, filters)`, else every one of the model's."""
        if self.rows is not None:
            return self.rows(user, filters or {})
        return self.model._default_manager.all()

    def preview(self, user, keys=None, *, count, filters=None):
        """The first `count` rows `user` would export of `keys`: {"header": [...], "rows": [[...], ...]}."""
        chosen = self.chosen(user, keys)
        queryset = self.queryset_for(user, filters)[:count]
        return {"header": self.header(chosen), "rows": list(self.lines(chosen, queryset))}

    def write_csv(self, out, user, keys=None, *, filters=None):
        """Writes the rows `user` exports of `keys` to `out`, a text file, as CSV under its header."""
        chosen = self.chosen(user, keys)
        writer = csv.writer(out)
        writer.writerow(self.header(chosen))
        writer.writerows(self.lines(chosen, self.queryset_for(user, filters)))


# Every declared table, by its name.
tables = {}


def declare_table(name, *, model, title, columns, rows=None, chunk_size=None):
    """
    Declares the table `name` of `model`'s rows - `columns` of `Column` and `Related`, each key once - read by
    `rows(user, filters)` where it's given; `chunk_size` rows at a time where it's given, else all at once. Returns
    the `Table`.
    """
    if name in tables:
        raise ImproperlyConfigured(_("A table called %(name)s is declared already.") % {"name": name})
    by_key = {}
    for each in columns:
        if each.key in by_key:
            raise ImproperlyConfigured(
                _("%(table)s has two columns called %(key)s.") % {"table": name, "key": each.key}
            )
        by_key[each.key] = each
    table = Table(
        name=name, model=model, title=title, columns=tuple(columns), rows=rows, chunk_size=chunk_size, by_key=by_key
    )
    tables[name] = table
    return table


def table_task(name, table, *, title, secret, filename, may_start_if=None, **options):
    """
    Declares the task `name` exporting `table` as CSV - kept as its run's file, `filename` - with `declare_task()`'s
    options, `files` set. A run takes `columns` (the keys, every one offered for none) and `filters`, both written
    down as its input. A person starting it may export the columns chosen (`Table.chosen()`) - asked before
    `may_start_if` - and their run exports what they may, read as it runs.
    """
    from isik.django.apps.tasks.declarations import declare_task
    from isik.django.apps.tasks.runs import attach_file, current_run

    def may_export(user, kwargs):
        try:
            table.chosen(user, kwargs.get("columns"))
        except Refused:
            return False
        return may_start_if is None or may_start_if(user, kwargs)

    def export(columns=None, filters=None):
        out = StringIO()
        table.write_csv(out, _starter(current_run()), columns, filters=filters)
        attach_file(out.getvalue(), filename)
        return {"columns": columns}

    export.__name__ = export.__qualname__ = name.rsplit(".", 1)[-1]
    return declare_task(name, title=title, secret=secret, files=True, may_start_if=may_export, **options)(export)


def _starter(run):
    """The person who started `run` - None for nobody, the system: a run they started, exporting what they may."""
    from django.contrib.auth import get_user_model

    if run is None or run.person_id is None:
        return None
    return get_user_model()._default_manager.get(pk=run.person_id)
