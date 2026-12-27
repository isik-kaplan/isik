from types import SimpleNamespace

import pytest

from isik.django.apps.common.db.history import _open_history_context
from isik.django.apps.tasks.starters import (
    STARTER_HEADER,
    Starter,
    display_name,
    person,
    starter_for,
    starter_of_context,
)
from isik.django.conf import override_isik
from isik.django.scheduling import RUN_HEADER
from tests.django.apps.tasks.conftest import Person
from tests.testapp.models import EmailUser


ALICE = Starter(via="app", person_id="1", person_name="Alice", impersonator_id="2", impersonator_name="Bob")


def running(headers):
    return SimpleNamespace(request=SimpleNamespace(headers=headers))


class TestStarter:
    def test_travels_as_a_header_and_back(self):
        assert Starter.from_header(ALICE.as_header()) == ALICE

    def test_as_a_header_is_plain_json(self):
        assert Starter(via="schedule", schedule="nightly").as_header() == {
            "via": "schedule",
            "person_id": None,
            "person_name": "",
            "impersonator_id": None,
            "impersonator_name": "",
            "schedule": "nightly",
        }

    def test_a_header_with_keys_it_doesnt_know_keeps_those_it_does(self):
        assert Starter.from_header({"via": "app", "later": 1}) == Starter(via="app")


class TestPerson:
    def test_a_signed_in_persons_pk_and_name(self):
        alice = Person(name="Alice Liddell")
        assert person(alice) == (str(alice.pk), "Alice Liddell")

    @pytest.mark.parametrize("user", [None, SimpleNamespace(is_authenticated=False)])
    def test_nobody(self, user):
        assert person(user) == (None, "")

    def test_a_name_without_a_full_name_is_its_text(self):
        class Named:
            def __str__(self):
                return "alice"

        class Unnamed(Named):
            def get_full_name(self):
                return ""

        assert (display_name(Named()), display_name(Unnamed())) == ("alice", "alice")


class TestStarterOfContext:
    def test_no_context_is_code(self):
        assert starter_of_context(None) == Starter(via="code")

    @pytest.mark.django_db
    def test_the_contexts_user_by_request(self):
        alice = EmailUser.objects.create(username="alice", email="alice@example.com", first_name="Al", last_name="L")

        assert starter_of_context({"user": alice.pk}) == Starter(
            via="request", person_id=str(alice.pk), person_name="Al L"
        )

    @pytest.mark.django_db
    def test_a_context_without_a_user_or_with_one_gone(self):
        assert starter_of_context({"url": "/"}) == Starter(via="request")
        assert starter_of_context({"user": 404}) == Starter(via="request")


class TestStarterFor:
    def test_the_header_given(self):
        assert starter_for({STARTER_HEADER: ALICE.as_header(), RUN_HEADER: "nightly"}) == ALICE

    def test_a_schedules_run(self):
        assert starter_for({RUN_HEADER: "nightly"}, running({STARTER_HEADER: ALICE.as_header()})) == Starter(
            via="schedule", schedule="nightly"
        )

    def test_from_inside_a_run_its_starter_by_task(self):
        parent = Starter(via="schedule", schedule="nightly", person_id="1", person_name="Alice")

        assert starter_for({}, running({STARTER_HEADER: parent.as_header()})) == Starter(
            via="task", person_id="1", person_name="Alice"
        )

    def test_from_inside_a_run_without_one_the_hooks(self):
        assert starter_for({}, running(None)) == Starter(via="code")

    def test_the_hook_reads_the_open_context(self):
        token = _open_history_context.set({"url": "/"})
        try:
            assert starter_for({}) == Starter(via="request")
        finally:
            _open_history_context.reset(token)

    def test_the_projects_hook(self):
        with override_isik(DJANGO={"TASKS": {"STARTER": lambda context: Starter(via="admin")}}):
            assert starter_for({}) == Starter(via="admin")
