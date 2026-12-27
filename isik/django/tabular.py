"""
Tables of a model's rows a person exports. The table declares the columns each person may see; the person chooses
which, and how each related one is laid out. Every cell is safe to open in a spreadsheet:

    people = declare_table(
        "people",
        model=User,
        title=_("People"),
        rows=viewset_rows("people.views.PersonViewSet"),
        chunk_size=500,
        columns=[
            Column("email", _("Email")),
            Column("team__name", _("Team")),
            Column("name", _("Name"), value=lambda user: user.get_full_name()),
            Column("salary", _("Salary"), may_see=Permission.PEOPLE_SEE_SALARY),
            Related(
                "labellings",
                _("Label"),
                fields=[Column("label__name", _("name")), Column("added_by__email", _("added by"))],
                separator="; ",
                most=20,
                queryset=lambda: Labelling.objects.order_by("created_at"),
            ),
        ],
    )

    people.preview(user, ["email", "labellings.label__name"], numbered=["labellings"], count=5)
    people.write_csv(out, user, ["email", "labellings.label__name"], numbered=["labellings"])
    table_task("people.export_table", people, title=_("Export people"), secret=[],
               filename=lambda run: f"people-{run.created_at:%Y-%m-%d}.csv", may_start=Permission.PEOPLE_EXPORT_PEOPLE)

A column's key is a field path (`team__name`, read through `select_related`) or, with `value=`, a name of the
table's own - its value then read by `value(row)`, which names what it reads in `select_related` and
`prefetch_related`. A column's `group` - a label, "" for none - says what it's offered beside (`Table.as_data()`).

A related column's field has a key of its own, the relation's and the field's: `labellings.label__name`. A person
chooses its fields, and lays them out joined - a column per field, its rows' values one after another, `separator`
between - or numbered: a column per field for each related row, as many as the row with the most has up to `most`,
and a last column joining the rest where a row has more. Its `layouts` say which a person may choose. Related rows
are prefetched, in `queryset()`'s order where it's given. `main` names the field that names a related row: its
heading is the related column's alone ("Label 1"), the others' follow it ("Label 1 added by"); without it, each
field's heading follows a colon ("Label 1: added by") where more than one is chosen. A table reads its rows in a
fixed number of queries, whatever their number.

A value is written as its column's `render(value)` says - by default `render_value()`.
"""

import csv
import re
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import reduce
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.db.models import Count, Max, Prefetch, Q
from django.utils import timezone, translation

from isik._internal.translation import gettext as _
from isik.django.permissions import Requirement, requirement_of


# What a spreadsheet reads as the start of a formula - a text cell starting with one is written after a "'".
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
# A text no spreadsheet reads as a formula that calls anything - a phone number: a sign, digits, spaces and ().-
NUMBER_LIKE = re.compile(r"[+-]?[\d ().-]*\d[\d ().-]*")

JOINED = "joined"
NUMBERED = "numbered"


def formula_safe(value):
    """
    `value` as a spreadsheet reads it as text: a text starting a formula after a "'" - unless it's only a sign,
    digits, spaces and ().-, which call nothing; anything else as it is.
    """
    if not isinstance(value, str) or not value.startswith(FORMULA_STARTS) or NUMBER_LIKE.fullmatch(value):
        return value
    return f"'{value}"


def render_value(value):
    """
    A cell's text: "" for None; Yes or No; a time in the current time zone and a date, in ISO form without an
    offset; anything else as its text.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if isinstance(value, datetime):
        return (timezone.localtime(value) if timezone.is_aware(value) else value).replace(tzinfo=None).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _requirement(value):
    return None if value is None else requirement_of(value)


@dataclass(frozen=True)
class Column:
    """
    One column: `key`, its `label`, and `value(row)` - else the field path `key` names - written as `render(value)`
    says. `may_see`: what a person must hold to export it; None, anybody who may export the table.
    """

    key: str
    label: str
    value: object = None
    may_see: Requirement = None
    select_related: tuple = ()
    prefetch_related: tuple = ()
    group: str = ""
    render: object = render_value

    def __post_init__(self):
        object.__setattr__(self, "may_see", _requirement(self.may_see))

    def read(self, row):
        """This column's value of `row` - None where a relation on its path is empty."""
        if self.value is not None:
            return self.value(row)
        return reduce(lambda found, name: None if found is None else getattr(found, name), self.key.split("__"), row)

    def cell(self, row):
        """This column's cell of `row`: its value, written."""
        return self.render(self.read(row))

    def selects(self):
        """The relations to follow in the rows' query - a field path's, and those `value` reads."""
        through = self.key.rsplit("__", 1)[0] if self.value is None and "__" in self.key else None
        return (*self.select_related, *([through] if through else []))


@dataclass(frozen=True)
class Related:
    """
    The rows `key` relates a row to - a reverse foreign key or a many-to-many - each read by `fields`, in
    `queryset()`'s order where it's given; joined with `separator`, or numbered up to `most`, as `layouts` allow.
    """

    key: str
    label: str
    fields: tuple
    separator: str = ", "
    most: int = None
    layouts: tuple = (JOINED, NUMBERED)
    may_see: Requirement = None
    queryset: object = None
    group: str = ""
    main: str = None

    def __post_init__(self):
        object.__setattr__(self, "fields", tuple(self.fields))
        if self.main is not None and self.main not in [each.key for each in self.fields]:
            raise ImproperlyConfigured(
                _("Related %(key)s's main is none of its fields: %(main)s.") % {"key": self.key, "main": self.main}
            )
        object.__setattr__(self, "layouts", tuple(self.layouts))
        object.__setattr__(self, "may_see", _requirement(self.may_see))
        if not self.fields:
            raise ImproperlyConfigured(_("Related %(key)s reads no fields.") % {"key": self.key})
        if not self.layouts or set(self.layouts) - {JOINED, NUMBERED}:
            raise ImproperlyConfigured(_("Related %(key)s's layouts are joined, numbered or both.") % {"key": self.key})
        if NUMBERED in self.layouts and (
            isinstance(self.most, bool) or not isinstance(self.most, int) or self.most < 1
        ):
            raise ImproperlyConfigured(_("Related %(key)s is numbered up to most=, 1 or more.") % {"key": self.key})

    def field_key(self, each):
        return f"{self.key}.{each.key}"

    def prefetch(self, fields, model):
        """How its rows - related to `model`'s - are read: one query, following what `fields` read."""
        if self.queryset is not None:
            queryset = self.queryset()
        else:
            queryset = model._meta.get_field(self.key).related_model._default_manager.all()
        selects = [path for each in fields for path in each.selects()]
        if selects:
            queryset = queryset.select_related(*selects)
        return Prefetch(
            self.key, queryset=queryset.prefetch_related(*[path for each in fields for path in each.prefetch_related])
        )

    def count(self):
        """How many related rows a row has - of `queryset()`'s where it's given."""
        if self.queryset is None:
            return Count(self.key, distinct=True)
        return Count(self.key, distinct=True, filter=Q(**{f"{self.key}__in": self.queryset().values("pk")}))


@dataclass(frozen=True)
class Laid:
    """
    The fields of a related column a person chose, laid out joined or numbered - `numbered` related rows wide, and
    a column of the rest where a row has more.
    """

    related: Related
    fields: tuple
    layout: str
    numbered: int = 0
    rest: bool = False

    def header(self):
        if self.layout == JOINED:
            return [self._name(each) for each in self.fields]
        cells = [self._name(each, number) for number in range(1, self.numbered + 1) for each in self.fields]
        return cells + ([self._name(each, rest=True) for each in self.fields] if self.rest else [])

    def _name(self, each, number=None, rest=False):
        if rest:
            related = _("%(related)s, the rest") % {"related": self.related.label}
        elif number is not None:
            related = _("%(related)s %(number)s") % {"related": self.related.label, "number": number}
        else:
            related = str(self.related.label)
        main = self.related.main
        if each.key == main or (main is None and len(self.fields) == 1):
            return related
        if main is not None:
            return _("%(related)s %(field)s") % {"related": related, "field": each.label}
        return _("%(related)s: %(field)s") % {"related": related, "field": each.label}

    def _joined(self, rows, each):
        return self.related.separator.join(each.cell(row) for row in rows)

    def cells(self, row):
        rows = list(getattr(row, self.related.key).all())
        if self.layout == JOINED:
            return [self._joined(rows, each) for each in self.fields]
        cells = []
        for index in range(self.numbered):
            cells += [each.cell(rows[index]) if index < len(rows) else "" for each in self.fields]
        return cells + ([self._joined(rows[self.numbered :], each) for each in self.fields] if self.rest else [])


class Refused(Exception):
    """A column a person may not export, that the table hasn't, or laid out as it can't be - each key named."""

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

    def _sees(self, user, each):
        return user is None or each.may_see is None or each.may_see.held_by(user)

    def offered(self, user):
        """The columns `user` may export, in order - all of them for no person (the system)."""
        return [each for each in self.columns if self._sees(user, each)]

    def _fields(self, user, related):
        return [each for each in related.fields if self._sees(user, each)]

    def offered_keys(self, user):
        """The keys `user` may choose, in order: a column's, and each related field's."""
        keys = []
        for each in self.offered(user):
            if isinstance(each, Related):
                keys += [each.field_key(one) for one in self._fields(user, each)]
            else:
                keys.append(each.key)
        return keys

    def as_data(self, user):
        """
        What `user` is offered of it: its name, title, and the columns they may export by key and label - a related
        one with its fields and layouts - in their groups, each group where its first column is.
        """
        groups = {}
        for each in self.offered(user):
            column = {"key": each.key, "label": str(each.label)}
            if isinstance(each, Related):
                column["fields"] = [
                    {"key": each.field_key(one), "label": str(one.label)} for one in self._fields(user, each)
                ]
                column["layouts"] = list(each.layouts)
            groups.setdefault(str(each.group), []).append(column)
        return {
            "name": self.name,
            "title": str(self.title),
            "groups": [{"label": label, "columns": columns} for label, columns in groups.items()],
        }

    def choose(self, user, keys=None, numbered=()):
        """
        The columns `keys` name - every one `user` may export for None - in their order, a related column's fields
        together where its first is; those `numbered` names numbered, the rest joined. Raises `Refused` for a key
        the table hasn't, one `user` may not export, or a layout a related column doesn't allow.
        """
        offered = self.offered_keys(user)
        keys = offered if keys is None else list(dict.fromkeys(keys))
        unknown = [key for key in keys if not self._known(key)]
        if unknown:
            raise Refused(
                _("%(table)s has no column %(keys)s.") % {"table": self.name, "keys": ", ".join(unknown)}, keys=unknown
            )
        hidden = [key for key in keys if key not in offered]
        if hidden:
            raise Refused(_("You may not export %(keys)s.") % {"keys": ", ".join(hidden)}, keys=hidden)
        numbered = list(dict.fromkeys(numbered or ()))
        items = self._items(keys, numbered)
        chosen = [each.related.key for each in items if isinstance(each, Laid)]
        wrong = [key for key in numbered if key not in chosen or NUMBERED not in self.by_key[key].layouts]
        wrong += [key for key in chosen if key not in numbered and JOINED not in self.by_key[key].layouts]
        if wrong:
            raise Refused(_("%(keys)s can't be laid out so.") % {"keys": ", ".join(wrong)}, keys=wrong)
        return items

    def _known(self, key):
        own, _dot, related_field = key.partition(".")
        found = self.by_key.get(own)
        if not related_field:
            return isinstance(found, Column)
        return isinstance(found, Related) and any(each.key == related_field for each in found.fields)

    def _items(self, keys, numbered):
        items, fields = [], {}
        for key in keys:
            own, _dot, related_field = key.partition(".")
            if not related_field:
                items.append(self.by_key[own])
                continue
            if own not in fields:
                fields[own] = []
                items.append(own)
            fields[own].append(next(each for each in self.by_key[own].fields if each.key == related_field))
        return [
            Laid(self.by_key[each], tuple(fields[each]), NUMBERED if each in numbered else JOINED)
            if isinstance(each, str)
            else each
            for each in items
        ]

    def laid_out(self, items, queryset):
        """`items` with each numbered related column as wide as the rows of `queryset` need - one query for all."""
        numbered = [each for each in items if isinstance(each, Laid) and each.layout == NUMBERED]
        if not numbered:
            return items
        counted = self.model._default_manager.filter(pk__in=queryset.values("pk")).annotate(
            **{f"count_{index}": each.related.count() for index, each in enumerate(numbered)}
        )
        most = counted.aggregate(**{f"most_{index}": Max(f"count_{index}") for index in range(len(numbered))})
        widths = {each.related.key: most[f"most_{index}"] or 0 for index, each in enumerate(numbered)}
        return [
            replace(
                each,
                numbered=min(widths[each.related.key], each.related.most),
                rest=widths[each.related.key] > each.related.most,
            )
            if each in numbered
            else each
            for each in items
        ]

    def header(self, items):
        """The header cells of laid-out `items`."""
        cells = []
        for each in items:
            cells += each.header() if isinstance(each, Laid) else [str(each.label)]
        return cells

    def query(self, items, queryset):
        """
        `queryset` following every relation `items` read, and no other - the relations a list read for its own
        answers are left out.
        """
        columns = [each for each in items if isinstance(each, Column)]
        selects = [path for each in columns for path in each.selects()]
        prefetches = [path for each in columns for path in each.prefetch_related]
        prefetches += [each.related.prefetch(each.fields, self.model) for each in items if isinstance(each, Laid)]
        queryset = queryset.select_related(None).prefetch_related(None)
        if selects:
            queryset = queryset.select_related(*selects)
        return queryset.prefetch_related(*prefetches)

    def lines(self, items, queryset):
        """Each row of `queryset` as its cells of laid-out `items`, formula-safe."""
        queryset = self.query(items, queryset)
        for row in queryset.iterator(chunk_size=self.chunk_size) if self.chunk_size else queryset:
            cells = []
            for each in items:
                cells += each.cells(row) if isinstance(each, Laid) else [each.cell(row)]
            yield [formula_safe(cell) for cell in cells]

    def queryset_for(self, user, filters=None):
        """The rows `user` exports: `rows(user, filters)`, else every one of the model's."""
        if self.rows is not None:
            return self.rows(user, filters or "")
        return self.model._default_manager.all()

    def preview(self, user, keys=None, *, count, numbered=(), filters=None, queryset=None):
        """
        The first `count` rows `user` would export of `keys`, numbered columns as wide as those rows need, and
        `total`, how many rows the export has: {"header": [...], "rows": [[...], ...], "total": n}. `queryset`: the
        rows, where the caller has them; else `queryset_for(user, filters)`.
        """
        items = self.choose(user, keys, numbered)
        rows = self.queryset_for(user, filters) if queryset is None else queryset
        first = rows[:count]
        items = self.laid_out(items, first)
        return {"header": self.header(items), "rows": list(self.lines(items, first)), "total": rows.count()}

    def write_csv(self, out, user, keys=None, *, numbered=(), filters=None, progress=None):
        """
        Writes the rows `user` exports of `keys` to `out`, a text file, as CSV under its header - telling
        `progress(done, total)` after each `chunk_size` rows, and at the end. Returns {"rows": n, "columns": n}.
        """
        items = self.choose(user, keys, numbered)
        rows = self.queryset_for(user, filters)
        total = rows.count()
        items = self.laid_out(items, rows)
        header = self.header(items)
        writer = csv.writer(out)
        writer.writerow(header)
        done = 0
        for line in self.lines(items, rows):
            writer.writerow(line)
            done += 1
            if progress is not None and self.chunk_size and done % self.chunk_size == 0:
                progress(done, total)
        if progress is not None:
            progress(done, total)
        return {"rows": done, "columns": len(header)}


# Every declared table, by its name.
tables = {}


def declare_table(name, *, model, title, columns, rows=None, chunk_size=None):
    """
    Declares the table `name` of `model`'s rows - `columns` of `Column` and `Related`, each key once and without a
    dot - read by `rows(user, filters)` where it's given; `chunk_size` rows at a time where it's given, else all at
    once. Returns the `Table`.
    """
    if name in tables:
        raise ImproperlyConfigured(_("A table called %(name)s is declared already.") % {"name": name})
    by_key = {}
    for each in columns:
        if each.key in by_key or "." in each.key:
            raise ImproperlyConfigured(
                _("%(table)s has two columns called %(key)s, or one with a dot.") % {"table": name, "key": each.key}
            )
        by_key[each.key] = each
    table = Table(
        name=name, model=model, title=title, columns=tuple(columns), rows=rows, chunk_size=chunk_size, by_key=by_key
    )
    tables[name] = table
    return table


def table_task(name, table, *, title, secret, filename, language=None, may_start_if=None, **options):
    """
    Declares the task `name` exporting `table` as CSV - kept as its run's file, `filename` or `filename(run)` -
    with `declare_task()`'s options, `files` set. A run takes `columns` (the keys, every one offered for none),
    `numbered` and `filters`, written down as its input, and writes its rows to a temporary file a chunk at a time,
    saying how far it is - so it can be stopped. It's written in `language(user)` where that's given, else the
    worker's. A person starting it may export what they chose (`Table.choose()`) - asked before `may_start_if` - and
    their run exports what they may, read as it runs. Its result: {"rows": n, "columns": n}.
    """
    from isik.django.apps.tasks.declarations import declare_task
    from isik.django.apps.tasks.runs import attach_file, current_run, progress

    def may_export(user, kwargs):
        try:
            table.choose(user, kwargs.get("columns"), kwargs.get("numbered"))
        except Refused:
            return False
        return may_start_if is None or may_start_if(user, kwargs)

    def export(columns=None, numbered=None, filters=None):
        run = current_run()
        user = _starter(run)
        with tempfile.TemporaryFile() as raw:
            # UTF-8, each line ended as the csv module ends it - on every platform.
            out = SimpleNamespace(write=lambda text: raw.write(text.encode()))
            with translation.override(language(user) if language is not None else translation.get_language()):
                done = table.write_csv(out, user, columns, numbered=numbered, filters=filters, progress=progress)
            attach_file(File(raw), filename(run) if callable(filename) else filename)
        return done

    export.__name__ = export.__qualname__ = name.rpartition(".")[2]
    return declare_task(name, title=title, secret=secret, files=True, may_start_if=may_export, **options)(export)


def _starter(run):
    """The person who started `run` - None for nobody, the system: a run they started, exporting what they may."""
    from django.contrib.auth import get_user_model

    if run is None or run.person_id is None:
        return None
    return get_user_model()._default_manager.get(pk=run.person_id)
