import csv
from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured

from isik.django import tabular as tabular_module
from isik.django.apps.tasks.choices import RunState
from isik.django.apps.tasks.starting import Refused as StartRefused
from isik.django.apps.tasks.starting import start, start_as_system
from isik.django.permissions import all_of
from isik.django.tabular import (
    Column,
    Joined,
    Numbered,
    Refused,
    Related,
    declare_table,
    formula_safe,
    table_task,
)
from tests.django.apps.tasks.conftest import Person
from tests.testapp.models import EmailUser


SEE_EMAIL = "testapp:see:emails"
EXPORT = "testapp:export:people"


@pytest.fixture(autouse=True)
def tables(monkeypatch):
    monkeypatch.setattr(tabular_module, "tables", {})
    return tabular_module.tables


def user(name, manager=None, **fields):
    return EmailUser.objects.create(username=name, email=f"{name}@example.com", manager=manager, **fields)


@pytest.fixture
def people(db):
    boss = user("boss", first_name="Big", last_name="Boss")
    for name in ("ann", "bea", "cid", "=dan"):
        user(name, manager=boss)
    team = Group.objects.create(name="team")
    boss.groups.add(team, Group.objects.create(name="+ops"))
    return boss


def table(**options):
    options.setdefault("rows", lambda user, filters: EmailUser.objects.filter(manager__isnull=True, **filters))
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
                fields=[Column("username", "username"), Column("email", "email")],
                layout=Numbered(most=2, rest=Joined("; ")),
                queryset=lambda: EmailUser.objects.order_by("username"),
            ),
            Related(
                "groups",
                "Groups",
                fields=[Column("name", "name")],
                layout=Joined(", "),
                queryset=lambda: Group.objects.order_by("name"),
            ),
        ],
        **options,
    )


class TestRefused:
    def test_travels_with_its_keys(self):
        import pickle

        again = pickle.loads(pickle.dumps(Refused("No.", keys=["a"])))
        assert (str(again), again.keys) == ("No.", ["a"])


class TestFormulaSafe:
    @pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
    def test_a_text_starting_a_formula(self, start):
        assert formula_safe(f"{start}1") == f"'{start}1"

    def test_anything_else_as_it_is(self):
        assert (formula_safe("a=1"), formula_safe(-1), formula_safe("")) == ("a=1", -1, "")


class TestDeclaring:
    def test_registers_it(self, tables):
        people = table()
        assert tables == {"people": people}

    def test_a_name_twice(self):
        table()
        with pytest.raises(ImproperlyConfigured, match="^A table called people is declared already.$"):
            table()

    def test_a_key_twice(self):
        with pytest.raises(ImproperlyConfigured, match="^people has two columns called a.$"):
            declare_table("people", model=EmailUser, title="People", columns=[Column("a", "A"), Column("a", "B")])

    def test_a_related_column_reading_nothing(self):
        with pytest.raises(ImproperlyConfigured, match="^Related reports reads no fields.$"):
            Related("reports", "Reports", fields=[], layout=Joined(","))

    def test_a_related_columns_layout(self):
        with pytest.raises(ImproperlyConfigured, match="^Related reports's layout is Joined or Numbered.$"):
            Related("reports", "Reports", fields=[Column("a", "A")], layout="one")

    @pytest.mark.parametrize("most", [0, -1, 1.5])
    def test_numbered_at_least_one(self, most):
        with pytest.raises(ImproperlyConfigured, match="^Numbered"):
            Numbered(most=most)

    def test_a_permission_is_a_requirement(self):
        assert Column("a", "A", may_see=["x:y:z"]).may_see == all_of("x:y:z")
        assert Related("r", "R", fields=[Column("a", "A")], layout=Joined(","), may_see="x:y:z").may_see == all_of(
            "x:y:z"
        )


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
        assert len(people.offered(Person(SEE_EMAIL))) == 6
        assert len(people.offered(None)) == 6

    def test_the_keys_in_their_order_once(self):
        assert [each.key for each in table().chosen(Person(), ["groups", "username", "groups"])] == [
            "groups",
            "username",
        ]

    def test_every_one_offered_for_none(self):
        assert len(table().chosen(Person(), None)) == 5

    def test_a_key_the_table_hasnt(self):
        with pytest.raises(Refused, match="^people has no column age, size.$") as refused:
            table().chosen(Person(), ["username", "age", "size"])
        assert refused.value.keys == ["age", "size"]

    def test_a_key_hidden_from_them(self):
        with pytest.raises(Refused, match="^You may not export email.$") as refused:
            table().chosen(Person(), ["email"])
        assert refused.value.keys == ["email"]

    def test_as_data_in_groups(self):
        people = declare_table(
            "grouped",
            model=EmailUser,
            title="Grouped",
            columns=[
                Column("username", "Username"),
                Column("email", "Email", group="Contact", may_see=SEE_EMAIL),
                Related(
                    "reports", "Reports", fields=[Column("username", "username")], layout=Joined(","), group="Team"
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
                {"label": "Team", "columns": [{"key": "reports", "label": "Reports", "fields": ["username"]}]},
                {"label": "Contact", "columns": [{"key": "last_name", "label": "Last name"}]},
            ],
        }


class TestTheHeader:
    def test_each_column_and_related_ones_laid_out(self):
        people = table()
        assert people.header(people.chosen(None)) == [
            "Username",
            "Manager",
            "Name",
            "Email",
            "Report 1: username",
            "Report 1: email",
            "Report 2: username",
            "Report 2: email",
            "Report, the rest: username",
            "Report, the rest: email",
            "Groups",
        ]

    def test_one_field_numbered_without_the_rest(self):
        related = Related("reports", "Report", fields=[Column("username", "u")], layout=Numbered(most=2))
        assert related.header() == ["Report 1", "Report 2"]

    def test_one_field_with_the_rest_and_several_joined(self):
        one = Related("reports", "Report", fields=[Column("username", "u")], layout=Numbered(most=1, rest=Joined(",")))
        several = Related("reports", "Report", fields=[Column("a", "a"), Column("b", "b")], layout=Joined(","))
        assert (one.header(), several.header()) == (["Report 1", "Report, the rest"], ["Report: a", "Report: b"])


class TestTheRows:
    def test_each_cell_formula_safe_in_a_fixed_number_of_queries(self, people, django_assert_num_queries):
        people_table = table()
        with django_assert_num_queries(3):
            lines = list(people_table.lines(people_table.chosen(None), people_table.queryset_for(None)))

        assert lines == [
            [
                "boss",
                "",
                "Big Boss",
                "boss@example.com",
                "'=dan",
                "'=dan@example.com",
                "ann",
                "ann@example.com",
                "bea; cid",
                "bea@example.com; cid@example.com",
                "'+ops, team",
            ]
        ]

    def test_fewer_related_rows_than_numbered_columns(self, db):
        boss = user("boss")
        user("ann", manager=boss)
        people = table()

        assert list(people.lines(people.chosen(None, ["reports"]), people.queryset_for(None))) == [
            ["ann", "ann@example.com", "", "", "", ""]
        ]

    def test_a_field_path_through_a_relation(self, people, django_assert_num_queries):
        people_table = table(rows=lambda user, filters: EmailUser.objects.filter(username="ann"))
        with django_assert_num_queries(1):
            assert list(
                people_table.lines(people_table.chosen(None, ["manager__username"]), people_table.queryset_for(None))
            ) == [["boss"]]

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
        with django_assert_num_queries(2):
            lines = list(people_table.lines(people_table.chosen(None), EmailUser.objects.order_by("username")))
        assert lines == [["boss", "0"], ["boss", "0"], ["boss", "0"], ["", "2"], ["boss", "0"]]

    def test_related_rows_unordered_and_following_what_their_fields_read(self, people, django_assert_num_queries):
        people_table = declare_table(
            "teams",
            model=EmailUser,
            title="Teams",
            columns=[
                Related(
                    "reports",
                    "Report",
                    fields=[Column("manager__username", "manager")],
                    layout=Joined(","),
                    queryset=lambda: EmailUser.objects.order_by("username"),
                ),
                Related(
                    "groups",
                    "Groups",
                    fields=[
                        Column("n", "n", value=lambda group: len(group.user_set.all()), prefetch_related=("user_set",))
                    ],
                    layout=Joined(","),
                    queryset=lambda: Group.objects.all(),
                ),
            ],
            rows=lambda user, filters: EmailUser.objects.filter(username="boss"),
        )
        with django_assert_num_queries(4):
            lines = list(people_table.lines(people_table.chosen(None), people_table.queryset_for(None)))
        assert lines == [["boss,boss,boss,boss", "1,1"]]

    def test_numbered_without_the_rest_and_a_related_field_prefetching(self, people, django_assert_num_queries):
        people_table = declare_table(
            "numbered",
            model=EmailUser,
            title="Numbered",
            columns=[
                Related(
                    "reports",
                    "Report",
                    fields=[
                        Column(
                            "groups", "groups", value=lambda row: len(row.groups.all()), prefetch_related=("groups",)
                        )
                    ],
                    layout=Numbered(most=1),
                    queryset=lambda: EmailUser.objects.order_by("username"),
                )
            ],
            rows=lambda user, filters: EmailUser.objects.filter(username="boss"),
        )
        with django_assert_num_queries(3):
            assert list(people_table.lines(people_table.chosen(None), people_table.queryset_for(None))) == [["0"]]

    def test_every_row_of_the_model_without_rows(self, people):
        people_table = declare_table("all", model=EmailUser, title="All", columns=[Column("username", "U")])
        assert people_table.queryset_for(None).count() == 5

    def test_in_chunks(self, people, django_assert_num_queries):
        people_table = table(chunk_size=1)
        # Each chunk of one row reads its related rows by itself: one query for the rows, two a row.
        with django_assert_num_queries(11):
            assert len(list(people_table.lines(people_table.chosen(None), EmailUser.objects.all()))) == 5


class TestPreviewAndCsv:
    def test_a_preview_of_the_first_rows(self, people):
        people_table = table(rows=lambda user, filters: EmailUser.objects.filter(**filters).order_by("username"))

        assert people_table.preview(Person(), ["username"], count=2, filters={"manager__isnull": False}) == {
            "header": ["Username"],
            "rows": [["'=dan"], ["ann"]],
        }

    def test_csv(self, people):
        out = StringIO()
        table().write_csv(out, Person(), ["username", "groups"])

        assert list(csv.reader(StringIO(out.getvalue()))) == [["Username", "Groups"], ["boss", "'+ops, team"]]

    def test_csv_refused_a_column(self, people):
        with pytest.raises(Refused):
            table().write_csv(StringIO(), Person(), ["email"])


class TestATableTask:
    def test_writes_its_csv_as_the_runs_file(self, registry, runs, people, celery):
        export = table_task("testapp.export_table_1", table(), title="Export", secret=[], filename="people.csv")

        export.apply(kwargs={"columns": ["username", "email"]}, task_id="t-1")

        run = runs.get()
        assert (run.state, run.result, run.file.read()) == (
            RunState.SUCCEEDED,
            {"columns": ["username", "email"]},
            b"Username,Email\r\nboss,boss@example.com\r\n",
        )
        assert export.name == "testapp.export_table_1"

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

    def test_starting_one_with_a_column_they_may_not(self, registry, runs, people, celery):
        asked = []
        table_task(
            "testapp.export_table_3",
            table(),
            title="Export",
            secret=[],
            filename="p.csv",
            may_start=EXPORT,
            may_start_if=lambda user, kwargs: asked.append(kwargs) or True,
        )

        with pytest.raises(StartRefused):
            start("testapp.export_table_3", by=Person(EXPORT), kwargs={"columns": ["email"]}, via="app")
        start("testapp.export_table_3", by=Person(EXPORT), kwargs={"columns": ["username"]}, via="app")
        assert asked == [{"columns": ["username"]}]

    def test_by_the_system_every_column(self, registry, runs, people, celery):
        export = table_task("testapp.export_table_4", table(), title="Export", secret=[], filename="p.csv")
        run = start_as_system("testapp.export_table_4")

        export.apply(task_id=run.task_id)

        assert runs.get().file.read().startswith(b"Username,Manager,Name,Email,")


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

        assert response.data == {"header": ["Username"], "rows": [["ann"], ["'=dan"]]}

    def test_at_most_preview_most_rows(self, client):
        assert len(client.get("/people/preview/?tabular_rows=50").data["rows"]) == 3
        assert len(client.get("/people/preview/?tabular_rows=2").data["rows"]) == 2

    @pytest.mark.parametrize("rows", ["0", "x"])
    def test_a_number_of_rows_it_cant_read(self, client, rows):
        response = client.get(f"/people/preview/?tabular_rows={rows}")
        assert (response.status_code, response.data["code"]) == (400, "preview_rows_invalid")

    def test_a_column_they_may_not_export(self, client):
        response = client.get("/people/preview/?tabular_columns=email&tabular_columns=age")
        assert (response.status_code, response.data["code"], response.data["columns"]) == (
            403,
            "columns_refused",
            ["age"],
        )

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
        assert runs.get().file.read() == b"Username\r\nann\r\n'=dan\r\n"

    def test_the_systems_export_reads_as_nobody(self, registry, runs, people, celery, declared):
        export = table_task("testapp.export_table_6", declared, title="Export", secret=[], filename="p.csv")
        run = start_as_system("testapp.export_table_6", kwargs={"columns": ["username"]})

        export.apply(kwargs=run.input, task_id=run.task_id)

        assert runs.get().file.read() == b"Username\r\nboss\r\n"
