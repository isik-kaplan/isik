import csv
from datetime import UTC, date, datetime
from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django.utils import translation
from rest_framework.viewsets import GenericViewSet

from isik.django import tabular as tabular_module
from isik.django.apps.tasks.choices import RunState
from isik.django.apps.tasks.starting import Refused as StartRefused
from isik.django.apps.tasks.starting import start, start_as_system
from isik.django.permissions import all_of
from isik.django.tabular import (
    JOINED,
    NUMBERED,
    Column,
    Refused,
    Related,
    declare_table,
    formula_safe,
    render_value,
    table_task,
)
from isik.django.tabular_drf import viewset_rows
from tests.django.apps.tasks.conftest import Person
from tests.testapp.models import EmailUser


SEE_EMAIL = "testapp:see:emails"
EXPORT = "testapp:export:people"
REPORTS = ["reports.username", "reports.email"]


@pytest.fixture(autouse=True)
def tables(monkeypatch):
    monkeypatch.setattr(tabular_module, "tables", {})
    return tabular_module.tables


def user(name, manager=None, **fields):
    return EmailUser.objects.create(username=name, email=f"{name}@example.com", manager=manager, **fields)


@pytest.fixture
def people(db):
    boss = user("boss", first_name="Big", last_name="Boss")
    for name in ("ann", "bea", "cid", "=and"):
        user(name, manager=boss)
    team = Group.objects.create(name="team")
    boss.groups.add(team, Group.objects.create(name="+ops"))
    return boss


def bosses(user, filters):
    return EmailUser.objects.filter(manager__isnull=True)


def table(**options):
    options.setdefault("rows", bosses)
    return declare_table(
        "people",
        model=EmailUser,
        title="People",
        columns=[
            Column("username", "Username"),
            Column("manager__username", "Manager"),
            Column("name", "Name", value=lambda row: row.get_full_name()),
            Column("email", "Email", may_see=SEE_EMAIL),
            Related(
                "reports",
                "Report",
                fields=[Column("username", "username"), Column("email", "email", may_see=SEE_EMAIL)],
                separator="; ",
                most=2,
                queryset=lambda: EmailUser.objects.order_by("username"),
            ),
            Related(
                "groups",
                "Groups",
                fields=[Column("name", "name")],
                layouts=[JOINED],
                queryset=lambda: Group.objects.order_by("name"),
            ),
        ],
        **options,
    )


def laid(people_table, keys=None, numbered=(), queryset=None):
    items = people_table.choose(None, keys, numbered)
    return people_table.laid_out(items, queryset if queryset is not None else people_table.queryset_for(None))


class TestRefused:
    def test_travels_with_its_keys(self):
        import pickle

        again = pickle.loads(pickle.dumps(Refused("No.", keys=["a"])))
        assert (str(again), again.keys) == ("No.", ["a"])


class TestFormulaSafe:
    @pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
    def test_a_text_starting_a_formula(self, start):
        assert formula_safe(f"{start}1x") == f"'{start}1x"

    @pytest.mark.parametrize("number", ["+4915112345678", "-12", "+1 (555) 010-99.1", "-.5"])
    def test_a_number_like_text_as_it_is(self, number):
        assert formula_safe(number) == number

    @pytest.mark.parametrize("text", ["+", "-()", "+1+1", "=1", "@1", "\t1", "+1 a"])
    def test_a_sign_with_anything_but_digits(self, text):
        assert formula_safe(text) == f"'{text}"

    def test_anything_else_as_it_is(self):
        assert (formula_safe("a=1"), formula_safe(-1), formula_safe("")) == ("a=1", -1, "")


class TestRenderValue:
    def test_each_kind(self, settings):
        settings.TIME_ZONE = "Europe/Berlin"
        with translation.override("en"):
            assert [
                render_value(each)
                for each in (None, True, False, datetime(2026, 12, 27, 1, 20, tzinfo=UTC), date(2026, 12, 27), 3, "a")
            ] == ["", "Yes", "No", "2026-12-27T02:20:00", "2026-12-27", "3", "a"]

    def test_a_naive_time_as_it_is(self):
        assert render_value(datetime(2026, 12, 27, 1, 20)) == "2026-12-27T01:20:00"

    def test_a_columns_own(self, people):
        column = Column("is_active", "Active", render=lambda value: "on" if value else "off")
        assert (column.cell(people), Column("is_active", "Active").cell(people)) == ("on", "Yes")


class TestDeclaring:
    def test_registers_it(self, tables):
        people = table()
        assert tables == {"people": people}

    def test_a_name_twice(self):
        table()
        with pytest.raises(ImproperlyConfigured, match="^A table called people is declared already.$"):
            table()

    @pytest.mark.parametrize("keys", [("a", "a"), ("a.b",)])
    def test_a_key_twice_or_with_a_dot(self, keys):
        with pytest.raises(
            ImproperlyConfigured, match=f"^people has two columns called {keys[-1]}, or one with a dot.$"
        ):
            declare_table("people", model=EmailUser, title="People", columns=[Column(key, "A") for key in keys])

    def test_a_related_column_reading_nothing(self):
        with pytest.raises(ImproperlyConfigured, match="^Related reports reads no fields.$"):
            Related("reports", "Reports", fields=[], most=1)

    @pytest.mark.parametrize("layouts", [[], ["one"], [JOINED, "one"]])
    def test_a_related_columns_layouts(self, layouts):
        with pytest.raises(ImproperlyConfigured, match="^Related reports's layouts are joined, numbered or both.$"):
            Related("reports", "Reports", fields=[Column("a", "A")], layouts=layouts, most=1)

    @pytest.mark.parametrize("most", [None, 0, -1, 1.5, True])
    def test_numbered_up_to_at_least_one(self, most):
        with pytest.raises(ImproperlyConfigured, match="^Related reports is numbered up to most=, 1 or more.$"):
            Related("reports", "Reports", fields=[Column("a", "A")], most=most)

    def test_joined_alone_needs_no_most(self):
        related = Related("reports", "Reports", fields=[Column("a", "A")], layouts=[JOINED])
        assert (related.most, related.separator, related.layouts) == (None, ", ", (JOINED,))

    def test_a_permission_is_a_requirement(self):
        assert Column("a", "A", may_see=["x:y:z"]).may_see == all_of("x:y:z")
        assert Related("r", "R", fields=[Column("a", "A")], most=1, may_see="x:y:z").may_see == all_of("x:y:z")


class TestChoosing:
    def test_what_a_person_may_export(self):
        people = table()

        assert [each.key for each in people.offered(Person())] == [
            "username",
            "manager__username",
            "name",
            "reports",
            "groups",
        ]
        assert people.offered_keys(Person()) == [
            "username",
            "manager__username",
            "name",
            "reports.username",
            "groups.name",
        ]
        assert len(people.offered_keys(Person(SEE_EMAIL))) == 7
        assert len(people.offered_keys(None)) == 7

    def test_the_keys_in_their_order_once_a_related_ones_fields_together(self):
        items = table().choose(None, ["reports.email", "username", "reports.email", "groups.name", "reports.username"])

        assert [each.key if isinstance(each, Column) else each.related.key for each in items] == [
            "reports",
            "username",
            "groups",
        ]
        assert [each.key for each in items[0].fields] == ["email", "username"]
        assert (items[0].layout, items[2].layout) == (JOINED, JOINED)

    def test_every_one_offered_for_none(self):
        assert len(table().choose(Person(), None)) == 5

    def test_numbered(self):
        items = table().choose(None, ["reports.username"], numbered=["reports", "reports"])
        assert items[0].layout == NUMBERED

    @pytest.mark.parametrize(
        ("keys", "missing"),
        [
            (["username", "age", "size"], ["age", "size"]),
            (["reports.age"], ["reports.age"]),
            (["reports"], ["reports"]),
            (["username.x"], ["username.x"]),
            (["age.x"], ["age.x"]),
        ],
    )
    def test_a_key_the_table_hasnt(self, keys, missing):
        with pytest.raises(Refused, match=f"^people has no column {', '.join(missing)}.$") as refused:
            table().choose(Person(), keys)
        assert refused.value.keys == missing

    @pytest.mark.parametrize("keys", [["email"], ["reports.email"], ["email", "username", "reports.email"]])
    def test_a_key_hidden_from_them(self, keys):
        hidden = [key for key in keys if "email" in key]
        with pytest.raises(Refused, match=f"^You may not export {', '.join(hidden)}.$") as refused:
            table().choose(Person(), keys)
        assert refused.value.keys == hidden

    @pytest.mark.parametrize(
        ("keys", "numbered", "wrong"),
        [
            (["username"], ["reports"], ["reports"]),
            (["groups.name"], ["groups"], ["groups"]),
            (["username"], ["age"], ["age"]),
            (["username"], ["reports", "age"], ["reports", "age"]),
        ],
    )
    def test_a_layout_it_cant_take(self, keys, numbered, wrong):
        with pytest.raises(Refused, match=f"^{', '.join(wrong)} can't be laid out so.$") as refused:
            table().choose(None, keys, numbered)
        assert refused.value.keys == wrong

    def test_joined_where_only_numbered_is_allowed(self):
        people = declare_table(
            "numbered_only",
            model=EmailUser,
            title="N",
            columns=[Related("reports", "R", fields=[Column("username", "u")], layouts=[NUMBERED], most=1)],
        )
        with pytest.raises(Refused, match="^reports can't be laid out so.$"):
            people.choose(None, ["reports.username"])
        assert people.choose(None, ["reports.username"], ["reports"])[0].layout == NUMBERED

    def test_as_data_in_groups(self):
        people = declare_table(
            "grouped",
            model=EmailUser,
            title="Grouped",
            columns=[
                Column("username", "Username"),
                Column("email", "Email", group="Contact", may_see=SEE_EMAIL),
                Related(
                    "reports",
                    "Reports",
                    fields=[Column("username", "username"), Column("email", "email", may_see=SEE_EMAIL)],
                    most=3,
                    group="Team",
                ),
                Column("first_name", "First name"),
                Column("last_name", "Last name", group="Contact"),
            ],
        )

        assert people.as_data(Person()) == {
            "name": "grouped",
            "title": "Grouped",
            "groups": [
                {
                    "label": "",
                    "columns": [{"key": "username", "label": "Username"}, {"key": "first_name", "label": "First name"}],
                },
                {
                    "label": "Team",
                    "columns": [
                        {
                            "key": "reports",
                            "label": "Reports",
                            "fields": [{"key": "reports.username", "label": "username"}],
                            "layouts": ["joined", "numbered"],
                        }
                    ],
                },
                {"label": "Contact", "columns": [{"key": "last_name", "label": "Last name"}]},
            ],
        }


class TestLayingOut:
    def test_numbered_as_wide_as_the_rows_need_and_the_rest(self, people, django_assert_num_queries):
        people_table = table()
        items = people_table.choose(None, [*REPORTS, "groups.name"], ["reports"])
        with django_assert_num_queries(1):
            items = people_table.laid_out(items, people_table.queryset_for(None))

        assert (items[0].numbered, items[0].rest) == (2, True)
        assert people_table.header(items) == [
            "Report 1: username",
            "Report 1: email",
            "Report 2: username",
            "Report 2: email",
            "Report, the rest: username",
            "Report, the rest: email",
            "Groups",
        ]

    def test_without_the_rest_where_no_row_needs_it(self, db):
        boss = user("boss")
        user("ann", manager=boss)
        people_table = table()

        items = laid(people_table, ["reports.username"], ["reports"])
        assert (people_table.header(items), list(people_table.lines(items, bosses(None, "")))) == (
            ["Report 1"],
            [["ann"]],
        )

    def test_counting_the_related_rows_its_queryset_reads(self, people):
        people_table = declare_table(
            "counted",
            model=EmailUser,
            title="C",
            columns=[
                Related(
                    "reports",
                    "R",
                    fields=[Column("username", "u")],
                    most=9,
                    queryset=lambda: EmailUser.objects.filter(username__in=["ann", "bea"]),
                )
            ],
            rows=bosses,
        )

        assert laid(people_table, numbered=["reports"])[0].numbered == 2

    def test_counting_every_related_row_without_a_queryset(self, people):
        people_table = declare_table(
            "every",
            model=EmailUser,
            title="E",
            columns=[Related("groups", "G", fields=[Column("name", "n")], most=1)],
            rows=bosses,
        )

        items = laid(people_table, numbered=["groups"])
        assert (items[0].numbered, items[0].rest) == (1, True)

    @pytest.mark.parametrize("ordered", [True, False])
    def test_counting_two_relations_at_once(self, people, ordered):
        def related(key, label, model):
            queryset = (lambda: model.objects.order_by("pk")) if ordered else None
            return Related(key, label, fields=[Column("pk", "pk")], most=9, queryset=queryset)

        people_table = declare_table(
            "both",
            model=EmailUser,
            title="B",
            columns=[related("reports", "R", EmailUser), related("groups", "G", Group)],
            rows=bosses,
        )

        items = laid(people_table, numbered=["reports", "groups"])
        assert [each.numbered for each in items] == [4, 2]

    def test_none_wide_where_no_row_has_any(self, people):
        people_table = table(rows=lambda user, filters: EmailUser.objects.filter(username="ann"))

        items = laid(people_table, ["username", "reports.username"], ["reports"])
        assert (people_table.header(items), list(people_table.lines(items, people_table.queryset_for(None)))) == (
            ["Username"],
            [["ann"]],
        )

    def test_nothing_numbered_nothing_counted(self, people, django_assert_num_queries):
        people_table = table()
        items = people_table.choose(None, ["username"])
        with django_assert_num_queries(0):
            assert people_table.laid_out(items, people_table.queryset_for(None)) == items

    def test_one_field_joined_and_several(self):
        people_table = table()
        assert people_table.header(people_table.choose(None, ["reports.username", "groups.name"])) == [
            "Report",
            "Groups",
        ]
        assert people_table.header(people_table.choose(None, REPORTS)) == ["Report: username", "Report: email"]


class TestAMainField:
    def related(self, **options):
        return Related(
            "reports",
            "Report",
            fields=[Column("username", "name"), Column("email", "email")],
            most=1,
            main="username",
            **options,
        )

    def test_names_the_row_and_the_others_follow(self, people):
        people_table = declare_table("mained", model=EmailUser, title="M", columns=[self.related()], rows=bosses)

        assert people_table.header(laid(people_table, numbered=["reports"])) == [
            "Report 1",
            "Report 1 email",
            "Report, the rest",
            "Report, the rest email",
        ]
        assert people_table.header(laid(people_table, ["reports.email", "reports.username"])) == [
            "Report email",
            "Report",
        ]
        assert people_table.header(laid(people_table, ["reports.email"])) == ["Report email"]

    def test_offered_by_its_own_label(self):
        people_table = declare_table("mained", model=EmailUser, title="M", columns=[self.related()])
        assert people_table.as_data(None)["groups"][0]["columns"][0]["fields"][0] == {
            "key": "reports.username",
            "label": "name",
        }

    def test_one_of_its_fields(self):
        with pytest.raises(ImproperlyConfigured, match="^Related reports's main is none of its fields: age.$"):
            Related("reports", "Report", fields=[Column("username", "name")], most=1, main="age")


class TestTheRows:
    def test_each_cell_formula_safe_in_a_fixed_number_of_queries(self, people, django_assert_num_queries):
        people_table = table()
        items = laid(people_table, numbered=["reports"])
        with django_assert_num_queries(3):
            lines = list(people_table.lines(items, people_table.queryset_for(None)))

        assert lines == [
            [
                "boss",
                "",
                "Big Boss",
                "boss@example.com",
                "'=and",
                "'=and@example.com",
                "ann",
                "ann@example.com",
                "bea; cid",
                "bea@example.com; cid@example.com",
                "'+ops, team",
            ]
        ]

    def test_fewer_related_rows_than_numbered_columns(self, people):
        people_table = table(rows=lambda user, filters: EmailUser.objects.order_by("username"))
        user("eve", manager=people.reports.get(username="ann"))

        items = laid(people_table, ["username", "reports.username"], ["reports"])
        assert list(people_table.lines(items, people_table.queryset_for(None)))[:2] == [
            ["'=and", "", "", ""],
            ["ann", "eve", "", ""],
        ]

    def test_a_field_path_through_a_relation(self, people, django_assert_num_queries):
        people_table = table(rows=lambda user, filters: EmailUser.objects.filter(username="ann"))
        items = people_table.choose(None, ["manager__username"])
        with django_assert_num_queries(1):
            assert list(people_table.lines(items, people_table.queryset_for(None))) == [["boss"]]

    def test_a_value_names_what_it_reads(self, people, django_assert_num_queries):
        people_table = declare_table(
            "managers",
            model=EmailUser,
            title="Managers",
            columns=[
                Column(
                    "boss", "Boss", value=lambda row: row.manager and row.manager.username, select_related=("manager",)
                ),
                Column("groups", "Groups", value=lambda row: len(row.groups.all()), prefetch_related=("groups",)),
            ],
        )
        items = people_table.choose(None)
        with django_assert_num_queries(2):
            lines = list(people_table.lines(items, EmailUser.objects.order_by("username")))
        assert lines == [["boss", "0"], ["boss", "0"], ["boss", "0"], ["", "2"], ["boss", "0"]]

    def test_related_rows_following_what_their_fields_read(self, people, django_assert_num_queries):
        people_table = declare_table(
            "teams",
            model=EmailUser,
            title="Teams",
            columns=[
                Related(
                    "reports",
                    "Report",
                    fields=[
                        Column("manager__username", "manager"),
                        Column("n", "n", value=lambda row: len(row.groups.all()), prefetch_related=("groups",)),
                    ],
                    separator=",",
                    layouts=[JOINED],
                    queryset=lambda: EmailUser.objects.order_by("username"),
                ),
            ],
            rows=lambda user, filters: EmailUser.objects.filter(username="boss"),
        )
        items = people_table.choose(None)
        # The rows, their related rows following manager, and those rows' groups.
        with django_assert_num_queries(3):
            lines = list(people_table.lines(items, people_table.queryset_for(None)))
        assert lines == [["boss,boss,boss,boss", "0,0,0,0"]]

    def test_related_rows_without_a_queryset(self, people, django_assert_num_queries):
        people_table = declare_table(
            "unordered",
            model=EmailUser,
            title="Unordered",
            columns=[Related("groups", "Groups", fields=[Column("name", "name")], layouts=[JOINED])],
            rows=lambda user, filters: EmailUser.objects.filter(username="boss"),
        )
        items = people_table.choose(None)
        with django_assert_num_queries(2):
            [[cell]] = list(people_table.lines(items, people_table.queryset_for(None)))
        assert sorted(cell.split(", ")) == ["+ops", "team"]

    @pytest.mark.parametrize("ordered", [True, False])
    def test_a_related_rows_query_following_what_its_fields_read(self, ordered):
        queryset = (lambda: EmailUser.objects.order_by("username")) if ordered else None
        fields = [Column("manager__username", "m"), Column("n", "n", value=lambda row: 0, prefetch_related=("groups",))]

        prefetch = Related("reports", "R", fields=fields, most=1, queryset=queryset).prefetch(fields, EmailUser)
        plain = Related("reports", "R", fields=fields, most=1, queryset=queryset).prefetch([], EmailUser)

        assert (prefetch.prefetch_through, prefetch.queryset.model) == ("reports", EmailUser)
        assert prefetch.queryset.query.select_related == {"manager": {}}
        assert prefetch.queryset._prefetch_related_lookups == ("groups",)
        assert (plain.queryset.query.select_related, plain.queryset._prefetch_related_lookups) == (False, ())
        assert prefetch.queryset.query.order_by == (("username",) if ordered else ())

    def test_rows_asked_with_no_filters_as_none_given(self, people):
        asked = []
        people_table = table(rows=lambda user, filters: asked.append(filters) or EmailUser.objects.all())

        people_table.queryset_for(None)
        people_table.queryset_for(None, "search=a")

        assert asked == ["", "search=a"]

    def test_a_field_paths_relation_followed_to_its_last(self):
        assert Column("manager__manager__username", "M").selects() == ("manager__manager",)

    def test_a_related_columns_fields_kept_as_a_tuple(self):
        fields = [Column("username", "u")]
        assert Related("reports", "R", fields=fields, most=1).fields == tuple(fields)

    def test_numbered_as_wide_as_its_most_without_a_rest(self, people):
        people_table = declare_table(
            "wide",
            model=EmailUser,
            title="Wide",
            columns=[Related("reports", "Report", fields=[Column("username", "username")], most=4)],
            rows=bosses,
        )

        [item] = laid(people_table, ["reports.username"], ["reports"])

        assert (item.numbered, item.rest) == (4, False)

    def test_every_row_of_the_model_without_rows(self, people):
        people_table = declare_table("all", model=EmailUser, title="All", columns=[Column("username", "U")])
        assert people_table.queryset_for(None).count() == 5

    def test_in_chunks(self, people, django_assert_num_queries):
        people_table = table(chunk_size=1)
        items = people_table.choose(None, ["username", "groups.name"])
        # Each chunk of one row reads its related rows by itself: one query for the rows, one a row.
        with django_assert_num_queries(6):
            assert len(list(people_table.lines(items, EmailUser.objects.all()))) == 5


class TestPreviewAndCsv:
    def test_a_preview_of_the_first_rows_and_how_many_the_export_has(self, people):
        people_table = table(
            rows=lambda user, filters: EmailUser.objects.filter(manager__isnull=filters == "").order_by("username")
        )

        assert people_table.preview(Person(), ["username"], count=2, filters="reports") == {
            "header": ["Username"],
            "rows": [["'=and"], ["ann"]],
            "total": 4,
        }

    def test_numbered_as_wide_as_the_previewed_rows_need(self, people):
        people_table = table(rows=lambda user, filters: EmailUser.objects.order_by("username"))
        user("eve", manager=people.reports.get(username="=and"))

        preview = people_table.preview(None, ["username", "reports.username"], numbered=["reports"], count=2)
        assert preview == {"header": ["Username", "Report 1"], "rows": [["'=and", "eve"], ["ann", ""]], "total": 6}

    def test_a_preview_of_rows_given(self, people):
        given = EmailUser.objects.filter(username="ann")
        assert table().preview(None, ["username"], count=5, queryset=given)["rows"] == [["ann"]]

    def test_a_preview_as_the_person_asking(self, people):
        people_table = table(rows=lambda user, filters: EmailUser.objects.filter(first_name=user.name))
        user("liddell", first_name="Alice Liddell")

        assert people_table.preview(Person(), ["username"], count=5)["rows"] == [["liddell"]]
        with pytest.raises(Refused, match="^You may not export email.$"):
            people_table.preview(Person(), ["email"], count=5)

    def test_csv_and_how_far_it_is(self, people):
        out, told = StringIO(), []
        people_table = table(rows=lambda user, filters: EmailUser.objects.order_by("username"), chunk_size=2)

        written = people_table.write_csv(
            out, Person(), ["username", "groups.name"], progress=lambda done, total: told.append((done, total))
        )

        assert list(csv.reader(StringIO(out.getvalue())))[:2] == [["Username", "Groups"], ["'=and", ""]]
        assert (written, told) == ({"rows": 5, "columns": 2}, [(2, 5), (4, 5), (5, 5)])

    def test_csv_without_chunks_tells_once(self, people):
        told = []
        table().write_csv(StringIO(), None, ["username"], progress=lambda done, total: told.append((done, total)))
        assert told == [(1, 1)]

    def test_csv_numbered(self, people):
        out = StringIO()
        table().write_csv(out, None, ["reports.username"], numbered=["reports"])
        assert list(csv.reader(StringIO(out.getvalue()))) == [
            ["Report 1", "Report 2", "Report, the rest"],
            ["'=and", "ann", "bea; cid"],
        ]

    def test_csv_refused_a_column(self, people):
        with pytest.raises(Refused):
            table().write_csv(StringIO(), Person(), ["email"])


class TestATableTask:
    def test_writes_its_csv_as_the_runs_file(self, registry, runs, people, celery):
        export = table_task("testapp.export_table_1", table(), title="Export", secret=[], filename="people.csv")

        export.apply(kwargs={"columns": ["username", "email"]}, task_id="t-1")

        run = runs.get()
        assert (run.state, run.result, run.file.read(), run.progress_done, run.progress_total) == (
            RunState.SUCCEEDED,
            {"rows": 1, "columns": 2},
            b"Username,Email\r\nboss,boss@example.com\r\n",
            1,
            1,
        )
        assert run.file.name.endswith("people.csv")
        assert export.name == "testapp.export_table_1"

    def test_its_filename_by_its_run(self, registry, runs, people, celery):
        export = table_task(
            "testapp.export_table_7",
            table(),
            title="Export",
            secret=[],
            filename=lambda run: f"people-{run.task_id}.csv",
        )

        export.apply(kwargs={"columns": ["username"], "numbered": []}, task_id="t-7")

        assert runs.get().file.name.endswith("people-t-7.csv")

    def test_in_its_starters_language(self, registry, runs, people, celery):
        people_table = declare_table(
            "spoken",
            model=EmailUser,
            title="Spoken",
            columns=[Column("language", "Language", value=lambda row: translation.get_language())],
            rows=bosses,
        )
        asked = []
        export = table_task(
            "testapp.export_table_8",
            people_table,
            title="Export",
            secret=[],
            filename="p.csv",
            language=lambda user: asked.append(user) or "de",
            may_start=EXPORT,
        )
        people.is_superuser = True
        run = start("testapp.export_table_8", by=people, via="app")

        export.apply(task_id=run.task_id)
        export.apply(task_id="t-8")

        assert [run.file.read() for run in runs.order_by("created_at")] == [b"Language\r\nde\r\n"] * 2
        assert asked == [people, None]

    @override_settings(LANGUAGE_CODE="en")
    def test_else_the_workers(self, registry, runs, people, celery):
        people_table = declare_table(
            "spoken",
            model=EmailUser,
            title="Spoken",
            columns=[Column("language", "Language", value=lambda row: translation.get_language())],
            rows=bosses,
        )
        export = table_task("testapp.export_table_9", people_table, title="Export", secret=[], filename="p.csv")

        with translation.override("fr"):
            export.apply(task_id="t-9")

        assert runs.get().file.read() == b"Language\r\nfr\r\n"

    def test_stopped_where_it_says_how_far_it_is(self, registry, runs, people, celery):
        from django.utils import timezone

        export = table_task("testapp.export_table_10", table(chunk_size=1), title="Export", secret=[], filename="p.csv")
        run = start_as_system("testapp.export_table_10")
        runs.filter(pk=run.pk).update(cancel_asked_at=timezone.now())

        export.apply(task_id=run.task_id)

        assert (runs.get().state, bool(runs.get().file)) == (RunState.CANCELLED, False)

    def test_a_persons_run_exports_what_they_may(self, registry, runs, people, celery, monkeypatch):
        monkeypatch.setattr(EmailUser, "has_perm", lambda self, name, obj=None: name in getattr(self, "granted", ()))
        export = table_task(
            "testapp.export_table_2", table(), title="Export", secret=[], filename="p.csv", may_start=EXPORT
        )
        people.granted = {EXPORT}
        run = start("testapp.export_table_2", by=people, kwargs={"columns": ["username"]}, via="app")

        export.apply(kwargs={"columns": ["username"]}, task_id=run.task_id)
        result = export.apply(
            kwargs={"columns": ["email"]},
            task_id="t-2",
            headers={"isik_task_starter": {"via": "app", "person_id": str(people.pk)}},
        )

        assert runs.get(pk=run.pk).file.read() == b"Username\r\nboss\r\n"
        assert str(result.result) == "You may not export email."

    def test_starting_one_with_a_column_or_layout_they_may_not(self, registry, runs, people, celery):
        asked = []
        table_task(
            "testapp.export_table_3",
            table(),
            title="Export",
            secret=[],
            filename="p.csv",
            may_start=EXPORT,
            may_start_if=lambda user, kwargs: asked.append((user, kwargs)) or True,
        )
        starter = Person(EXPORT)

        with pytest.raises(StartRefused):
            start("testapp.export_table_3", by=Person(EXPORT), kwargs={"columns": ["email"]}, via="app")
        with pytest.raises(StartRefused):
            start(
                "testapp.export_table_3",
                by=Person(EXPORT),
                kwargs={"columns": ["groups.name"], "numbered": ["groups"]},
                via="app",
            )
        start("testapp.export_table_3", by=starter, kwargs={"columns": ["username"]}, via="app")
        assert asked == [(starter, {"columns": ["username"]})]

    def test_numbered_as_its_starter_chose(self, registry, runs, people, celery):
        export = table_task("testapp.export_table_11", table(), title="Export", secret=[], filename="p.csv")

        export.apply(kwargs={"columns": ["username", "reports.username"], "numbered": ["reports"]}, task_id="t-11")

        assert runs.get().file.read() == (
            b'Username,Report 1,Report 2,"Report, the rest"\r\nboss,\'=and,ann,bea; cid\r\n'
        )

    def test_its_title_and_its_functions_name(self, registry):
        export = table_task("testapp.exports.people", table(), title="Export", secret=[], filename="p.csv")

        assert (registry["testapp.exports.people"].title, export.run.__name__, export.run.__qualname__) == (
            "Export",
            "people",
            "people",
        )

    def test_by_the_system_every_column(self, registry, runs, people, celery):
        export = table_task("testapp.export_table_4", table(), title="Export", secret=[], filename="p.csv")
        run = start_as_system("testapp.export_table_4")

        export.apply(task_id=run.task_id)

        assert runs.get().file.read().startswith(b"Username,Manager,Name,Email,Report: username,Report: email,")


class TestOverAListViewset:
    @pytest.fixture(autouse=True)
    def urls(self, settings, monkeypatch):
        settings.ROOT_URLCONF = "tests.django.apps.tasks.tabular_views"
        monkeypatch.setattr(EmailUser, "has_perm", lambda self, name, obj=None: name in getattr(self, "granted", ()))

    @pytest.fixture
    def client(self, people):
        from rest_framework.test import APIClient

        people.granted = {EXPORT}
        client = APIClient()
        client.force_authenticate(people)
        return client

    @pytest.fixture(autouse=True)
    def declared(self):
        from isik.django.tabular_drf import viewset_rows

        return table(rows=viewset_rows("tests.django.apps.tasks.tabular_views.PersonViewSet"))

    def test_the_columns_a_caller_may_export(self, client):
        data = client.get("/people/columns/").data

        assert [column["key"] for column in data["groups"][0]["columns"]] == [
            "username",
            "manager__username",
            "name",
            "reports",
            "groups",
        ]

    def test_a_preview_of_the_lists_own_rows(self, client):
        response = client.get("/people/preview/?tabular_columns=username&manager__username=boss&search=n")

        assert response.data == {"header": ["Username"], "rows": [["ann"], ["'=and"]], "total": 2}

    def test_a_preview_numbered(self, client):
        response = client.get(
            "/people/preview/?tabular_columns=username&tabular_columns=reports.username&tabular_numbered=reports"
            "&username=boss"
        )

        assert response.data == {
            "header": ["Username", "Report 1", "Report 2", "Report, the rest"],
            "rows": [["boss", "'=and", "ann", "bea; cid"]],
            "total": 1,
        }

    def test_at_most_preview_most_rows(self, client):
        assert len(client.get("/people/preview/?tabular_rows=50").data["rows"]) == 3
        assert len(client.get("/people/preview/?tabular_rows=2").data["rows"]) == 2
        assert len(client.get("/people/preview/?tabular_rows=1").data["rows"]) == 1

    @pytest.mark.parametrize("rows", ["0", "x"])
    def test_a_number_of_rows_it_cant_read(self, client, rows):
        response = client.get(f"/people/preview/?tabular_rows={rows}")
        assert (response.status_code, response.data["code"], response.data["detail"]) == (
            400,
            "preview_rows_invalid",
            "tabular_rows is a number of rows, 1 or more.",
        )

    def test_a_column_they_may_not_export(self, client):
        response = client.get("/people/preview/?tabular_columns=email&tabular_columns=age")
        numbered = client.get("/people/preview/?tabular_columns=groups.name&tabular_numbered=groups")
        assert (numbered.status_code, numbered.data["columns"]) == (403, ["groups"])
        assert (response.status_code, response.data["code"], response.data["columns"], response.data["detail"]) == (
            403,
            "columns_refused",
            ["age"],
            "people has no column age.",
        )
        hidden = client.get("/people/preview/?tabular_columns=email")
        assert (hidden.status_code, hidden.data["columns"]) == (403, ["email"])

    def test_refused_without_the_export_permission(self, client, people):
        from isik.django.conf import override_isik

        people.granted = set()
        with override_isik(DJANGO={"DRF": {"SHOWS_MISSING_PERMISSIONS": lambda request, view: True}}):
            response = client.get("/people/columns/")

        assert (response.status_code, response.data["missing"]) == (
            403,
            {"all_of": [{"name": EXPORT, "title": EXPORT}]},
        )
        assert client.get("/people/").status_code == 200
        assert client.get("/people/preview/").status_code == 403

    def test_a_preview_of_the_rows_the_list_reads_for_its_caller(self, client, monkeypatch):
        from tests.django.apps.tasks.tabular_views import PersonViewSet

        monkeypatch.setattr(PersonViewSet, "get_queryset", lambda self: EmailUser.objects.filter(username="ann"))

        assert client.get("/people/preview/?tabular_columns=username").data["rows"] == [["ann"]]

    def test_without_an_export_permission_or_a_preview_most(self, client, monkeypatch):
        from tests.django.apps.tasks.tabular_views import PersonViewSet

        monkeypatch.setattr(PersonViewSet, "preview_most", None)
        with pytest.raises(ImproperlyConfigured, match="^PersonViewSet names no preview_most.$"):
            client.get("/people/preview/")
        monkeypatch.setattr(PersonViewSet, "export_permission", None)
        with pytest.raises(ImproperlyConfigured, match="^PersonViewSet names no export_permission for its table.$"):
            client.get("/people/columns/")

    def test_a_table_given_whole(self, client, monkeypatch, declared):
        from tests.django.apps.tasks.tabular_views import PersonViewSet

        monkeypatch.setattr(PersonViewSet, "table", declared)
        assert client.get("/people/columns/").status_code == 200

    def test_the_export_reads_the_same_rows_as_its_starter(self, registry, runs, people, celery, declared):
        export = table_task(
            "testapp.export_table_5", declared, title="Export", secret=[], filename="p.csv", may_start=EXPORT
        )
        people.granted = {EXPORT}
        run = start(
            "testapp.export_table_5",
            by=people,
            kwargs={"columns": ["username"], "filters": "manager__username=boss&search=n"},
            via="app",
        )

        export.apply(kwargs=run.input, task_id=run.task_id)

        assert runs.get().error == ""
        assert runs.get().file.read() == b"Username\r\nann\r\n'=and\r\n"

    def test_the_systems_export_reads_as_nobody(self, registry, runs, people, celery, declared):
        export = table_task("testapp.export_table_6", declared, title="Export", secret=[], filename="p.csv")
        run = start_as_system("testapp.export_table_6", kwargs={"columns": ["username"]})

        export.apply(kwargs=run.input, task_id=run.task_id)

        assert runs.get().file.read() == b"Username\r\nboss\r\n"


class Recording(GenericViewSet):
    """A list viewset writing down what it was made with, its rows those of the person it's asked as."""

    seen = []

    def get_queryset(self):
        request = self.request
        Recording.seen.append(
            (self.action, self.args, self.kwargs, self.format_kwarg, request.query_params.dict(), request.user)
        )
        return EmailUser.objects.filter(pk=request.user.pk) if request.user.is_authenticated else EmailUser.objects

    def filter_queryset(self, queryset):
        return queryset.order_by("username")


class TestViewsetRows:
    @pytest.fixture(autouse=True)
    def cleared(self):
        Recording.seen = []

    def test_as_the_person_through_the_lists_own_query(self, people):
        rows = viewset_rows("tests.django.apps.tasks.test_tabular.Recording")

        assert list(rows(people, "a=1")) == [people]
        assert Recording.seen == [("list", (), {}, None, {"a": "1"}, people)]

    def test_as_nobody_and_with_no_query(self, people):
        assert [row.username for row in viewset_rows(Recording)(None, None)][:2] == ["=and", "ann"]
        [(_, _, _, _, query, anonymous)] = Recording.seen
        assert (query, anonymous.is_authenticated) == ({}, False)


class TestOverAListReadingTheSameRelations:
    @pytest.fixture(autouse=True)
    def urls(self, settings, monkeypatch):
        settings.ROOT_URLCONF = "tests.django.apps.tasks.tabular_views"
        monkeypatch.setattr(EmailUser, "has_perm", lambda self, name, obj=None: name in getattr(self, "granted", ()))

    @pytest.fixture
    def client(self, people):
        from rest_framework.test import APIClient

        people.granted = {EXPORT}
        client = APIClient()
        client.force_authenticate(people)
        return client

    @pytest.fixture(autouse=True)
    def declared(self):
        from isik.django.tabular_drf import viewset_rows

        return table(rows=viewset_rows("tests.django.apps.tasks.tabular_views.PersonViewSet"))

    @pytest.mark.parametrize("numbered", ["", "&tabular_numbered=reports"])
    def test_a_preview_reads_them_its_own_way(self, client, numbered):
        response = client.get(
            f"/people/preview/?tabular_columns=reports.username&tabular_columns=groups.name&username=boss{numbered}"
        )

        assert response.status_code == 200
        assert response.data["rows"][0][-1] == "'+ops, team"

    @pytest.mark.parametrize("numbered", [[], ["reports"]])
    def test_so_does_the_export(self, registry, runs, people, celery, declared, numbered):
        export = table_task(
            f"testapp.export_prefetching_{len(numbered)}",
            declared,
            title="Export",
            secret=[],
            filename="p.csv",
            may_start=EXPORT,
        )
        people.granted = {EXPORT}
        kwargs = {"columns": ["reports.username", "groups.name"], "numbered": numbered, "filters": "username=boss"}
        run = start(f"testapp.export_prefetching_{len(numbered)}", by=people, kwargs=kwargs, via="app")

        export.apply(kwargs=run.input, task_id=run.task_id)

        assert runs.get().error == ""
        assert list(csv.reader(StringIO(runs.get().file.read().decode())))[1][-1] == "'+ops, team"

    def test_without_its_own_relations(self, people, declared, django_assert_num_queries):
        from tests.django.apps.tasks.tabular_views import PersonViewSet

        people_table = declared
        items = people_table.choose(None, ["username"])
        with django_assert_num_queries(1):
            assert len(list(people_table.lines(items, PersonViewSet.queryset.all()))) == 5
