"""A person deleting their own account: asked for, cancelled by signing back in, swept, then erased or anonymized."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import Client, TestCase
from django.utils import timezone

from isik.django.apps.accounts import deletion, tasks
from isik.django.apps.accounts.deletion import cancel_pending_deletion, request_deletion, sweep_deletions
from isik.django.apps.accounts.signals import account_deleted, account_deletion_cancelled, account_deletion_requested
from isik.django.apps.features.operations import set_setting
from isik.django.apps.notifications.audience.helpers import subscribe
from isik.django.apps.notifications.audience.models import Subscription
from isik.django.apps.notifications.models import (
    Delivery,
    DeliveryAttempt,
    EmailDelivery,
    InboxDelivery,
    Notice,
    PushDelivery,
)
from isik.django.apps.tasks.declarations import NOTHING_DONE
from isik.django.conf import isik_areas
from tests.django.apps.notifications import kind_named
from tests.testapp.models import (
    Desk,
    EmailUser,
    ForceableSubscription,
    TrackedTicket,
    Upload,
    UserOverrides,
    Widget,
    WidgetEvent,
)


pytestmark = pytest.mark.django_db


@pytest.fixture
def alice():
    return EmailUser.objects.create_user(username="alice", email="alice@example.com", password="pw", first_name="Al")


@pytest.fixture
def heard():
    sent = []

    def receiver(signal, sender, **kwargs):
        sent.append((signal, sender, kwargs))

    signals = (account_deletion_requested, account_deletion_cancelled, account_deleted)
    for signal in signals:
        signal.connect(receiver)
    yield sent
    for signal in signals:
        signal.disconnect(receiver)


def anonymizing(settings):
    isik_areas(settings).ACCOUNTS = {
        **isik_areas(settings).ACCOUNTS,
        "DELETION_BACKEND": "isik.django.apps.accounts.backends.Anonymize",
    }


def three_days():
    """A DELETION_AFTER a project keeps where it can change it - by its dotted path."""
    return timedelta(days=3)


def after(settings, value):
    isik_areas(settings).ACCOUNTS = {**isik_areas(settings).ACCOUNTS, "DELETION_AFTER": value}


class TestAskedOfACallable:
    @pytest.mark.parametrize("given", [three_days, "tests.django.apps.accounts.test_deletion.three_days"])
    def test_deleted_after_what_it_answers(self, alice, settings, given):
        after(settings, given)
        before = timezone.now()

        deletes_at = request_deletion(alice)

        assert before + timedelta(days=3) <= deletes_at <= timezone.now() + timedelta(days=3)

    def test_asked_at_each_request(self, alice, settings):
        days = iter([1, 2])
        after(settings, lambda: timedelta(days=next(days)))
        bob = EmailUser.objects.create_user(username="bob", email="bob@example.com", password="pw")

        first, second = request_deletion(alice), request_deletion(bob)

        # Asked twice, a day apart in what it answered - so the second deletes a day after the first.
        assert timedelta(hours=23) < second - first < timedelta(hours=25)

    @pytest.mark.parametrize("answer", [14, None, timedelta(seconds=-1)])
    def test_an_answer_that_isnt_a_period_deletes_nothing(self, alice, settings, answer):
        after(settings, lambda: answer)

        with pytest.raises(ImproperlyConfigured) as refused:
            request_deletion(alice)

        assert str(refused.value) == (
            f"ISIK['DJANGO']['ACCOUNTS']['DELETION_AFTER'] answered {answer!r} - it answers a timedelta of none "
            "or more."
        )
        alice.refresh_from_db()
        assert alice.deletes_at is None

    def test_none_is_at_once(self, alice, settings):
        after(settings, lambda: timedelta(0))

        assert request_deletion(alice) <= timezone.now()


class TestAsked:
    def test_deleted_after_deletion_after_and_signed_out(self, alice, heard):
        client = Client()
        client.force_login(alice)
        before = timezone.now()

        deletes_at = request_deletion(alice)

        alice.refresh_from_db()
        assert before + timedelta(days=14) <= deletes_at <= timezone.now() + timedelta(days=14)
        assert (alice.deletes_at, alice.is_pending_deletion) == (deletes_at, True)
        assert alice.session_epoch is not None
        request = HttpRequest()
        request.session = client.session
        assert get_user(request).is_authenticated is False
        assert heard == [
            (account_deletion_requested, EmailUser, {"user": alice, "deletes_at": deletes_at, "first": True})
        ]

    def test_asking_again_keeps_the_first_date_and_signs_out_again(self, alice, heard):
        first = request_deletion(alice)
        epoch = alice.session_epoch

        assert request_deletion(alice) == first
        assert alice.session_epoch != epoch
        assert [kwargs["first"] for _signal, _sender, kwargs in heard] == [True, False]

    def test_until_then_a_session_is_signed_as_django_signs_it(self, alice):
        assert alice.get_session_auth_hash() == AbstractBaseUser.get_session_auth_hash(alice)
        request_deletion(alice)
        assert alice.get_session_auth_hash() != AbstractBaseUser.get_session_auth_hash(alice)
        assert alice.get_session_auth_hash() == alice.get_session_auth_hash()

    def test_none_pending(self, alice):
        assert (alice.deletes_at, alice.is_pending_deletion) == (None, False)


class TestCancelled:
    def test_by_signing_back_in(self, alice, heard):
        request_deletion(alice)
        heard.clear()

        assert cancel_pending_deletion(alice) is True
        alice.refresh_from_db()
        assert alice.deletes_at is None
        assert heard == [(account_deletion_cancelled, EmailUser, {"user": alice})]

    def test_only_the_pending_deletion_is_written(self, alice):
        request_deletion(alice)
        EmailUser.objects.filter(pk=alice.pk).update(first_name="Alice")

        cancel_pending_deletion(alice)

        assert EmailUser.objects.values_list("first_name", "deletes_at").get(pk=alice.pk) == ("Alice", None)

    def test_with_none_pending(self, alice, heard):
        assert cancel_pending_deletion(alice) is False
        assert heard == []


class TestSwept:
    def test_each_account_whose_time_has_come(self, alice):
        bob = EmailUser.objects.create(username="bob", email="bob@example.com")
        carol = EmailUser.objects.create(username="carol", email="carol@example.com")
        request_deletion(alice)
        request_deletion(bob)
        EmailUser.objects.filter(pk=bob.pk).update(deletes_at=timezone.now() + timedelta(days=30))

        assert sweep_deletions(timezone.now() + timedelta(days=15)) == 1
        assert set(EmailUser.objects.values_list("username", flat=True)) == {"bob", "carol"}
        assert carol.deletes_at is None

    def test_now_unless_told(self, alice):
        request_deletion(alice)
        EmailUser.objects.filter(pk=alice.pk).update(deletes_at=timezone.now() - timedelta(seconds=1))

        assert sweep_deletions() == 1

    def test_the_task(self, alice):
        assert tasks.sweep_deletions() is NOTHING_DONE
        request_deletion(alice)
        EmailUser.objects.filter(pk=alice.pk).update(deletes_at=timezone.now() - timedelta(seconds=1))
        assert tasks.sweep_deletions() == 1


class TestErased:
    def test_the_row_what_cascades_and_their_history(self, alice, heard):
        subscribe(alice, "parcel_shipped")
        forced = ForceableSubscription.objects.create(user=alice, kind=kind_named("parcel_shipped"))
        forced.enabled = False
        forced.save()
        set_setting(alice, "theme", "dark")
        assert ForceableSubscription.pgh_event_model.objects.filter(pgh_obj_id=forced.pk).exists()

        with TestCase.captureOnCommitCallbacks(execute=True):
            deletion.delete_account(alice)

        assert not EmailUser.objects.filter(pk=alice.pk).exists()
        assert not Subscription.objects.exists()
        assert not ForceableSubscription.objects.exists()
        assert not ForceableSubscription.pgh_event_model.objects.filter(pgh_obj_id=forced.pk).exists()
        assert not UserOverrides.objects.exists()
        assert heard == [(account_deleted, EmailUser, {"user_id": alice.pk})]

    def test_a_registered_models_rows_go_with_their_history(self, alice):
        widget = Widget.objects.create(name="Al's", owner=alice)
        others = Widget.objects.create(name="Bo's")

        deletion.delete_account(alice)

        assert list(Widget.objects.all()) == [others]
        assert not WidgetEvent.objects.filter(pgh_obj_id=widget.pk).exists()
        assert WidgetEvent.objects.filter(pgh_obj_id=others.pk).exists()


@pytest.fixture
def bob():
    return EmailUser.objects.create_user(username="bob", email="bob@example.com", password="pw")


def ticket(holder, **fields):
    return TrackedTicket.objects.create(desk=Desk.objects.create(name="front"), holder=holder, title="Al's", **fields)


def events_of(row):
    """The labels of `row`'s history, oldest first - its own, or its proxy's."""
    return list(
        type(row)
        .pgh_event_model.objects.filter(pgh_obj_id=row.pk)
        .order_by("pgh_id")
        .values_list("pgh_label", flat=True)
    )


def gone(row):
    """`row`, deleted before the account is - its history left."""
    type(row).objects.filter(pk=row.pk).delete()
    return row


class TestTheirHistory:
    def test_a_proxys_goes_with_the_row(self, alice, bob):
        theirs, others = ticket(alice), ticket(bob)

        deletion.delete_account(alice)

        assert (events_of(theirs), events_of(others)) == ([], ["insert"])

    def test_a_row_gone_before_takes_its_history_with_the_account(self, alice, bob):
        forced = ForceableSubscription.objects.create(user=alice, kind=kind_named("parcel_shipped"))
        rows = [gone(ticket(alice)), gone(Widget.objects.create(name="Al's", owner=alice)), gone(forced)]
        others = gone(ticket(bob))

        deletion.delete_account(alice)

        assert [events_of(row) for row in rows] == [[], [], []]
        assert events_of(others) == ["insert"]

    def test_a_row_someone_elses_now_keeps_theirs(self, alice, bob):
        widget = Widget.objects.create(name="Al's", owner=alice)
        widget.owner = bob
        widget.save()

        deletion.delete_account(alice)

        assert list(WidgetEvent.objects.values_list("owner_id", flat=True)) == [bob.pk]

    def test_a_key_the_history_leaves_out_finds_none(self, alice, bob, monkeypatch):
        from isik.django.apps.accounts import erasures

        monkeypatch.setitem(
            erasures.erasures, "testapp.Ticket", erasures.Erasure(model="testapp.Ticket", via="reviewer", delete=True)
        )
        reviewed = gone(ticket(bob, reviewer=alice))

        deletion.delete_account(alice)

        assert events_of(reviewed) == ["insert"]

    def test_a_lookup_through_a_key_reaches_them(self, alice, monkeypatch):
        from isik.django.apps.accounts import erasures

        monkeypatch.setitem(
            erasures.erasures, "testapp.Widget", erasures.Erasure(model="testapp.Widget", via="owner__pk")
        )
        widget = gone(Widget.objects.create(name="Al's", owner=alice))

        deletion.delete_account(alice)

        assert events_of(widget) == []

    def test_a_key_set_null_keeps_it(self, alice, monkeypatch):
        from isik.django.apps.accounts import erasures

        monkeypatch.delitem(erasures.erasures, "testapp.Widget")
        widget = gone(Widget.objects.create(name="Al's", owner=alice))

        deletion.delete_account(alice)

        assert events_of(widget) == ["insert", "delete"]

    def test_anonymized_a_deleted_registrations_row_gone_before_takes_it(self, alice, settings, monkeypatch):
        from isik.django.apps.accounts import erasures

        anonymizing(settings)
        monkeypatch.setitem(
            erasures.erasures, "testapp.Widget", erasures.Erasure(model="testapp.Widget", via="owner", delete=True)
        )
        widget = gone(Widget.objects.create(name="Al's", owner=alice))

        deletion.delete_account(alice)

        assert events_of(widget) == []

    def test_anonymized_a_row_no_longer_theirs_takes_it_and_theirs_keep_it_set(self, alice, bob, settings):
        anonymizing(settings)
        kept = Widget.objects.create(name="Al's", owner=alice)
        deleted = gone(Widget.objects.create(name="Al's old", owner=alice))
        given = Widget.objects.create(name="Al's given", owner=alice)
        given.owner = bob
        given.save()
        cascading = gone(ticket(alice))

        deletion.delete_account(alice)

        assert events_of(deleted) == []
        assert list(WidgetEvent.objects.filter(pgh_obj_id=given.pk).values_list("owner_id", flat=True)) == [bob.pk]
        assert set(WidgetEvent.objects.filter(pgh_obj_id=kept.pk).values_list("name", flat=True)) == {
            "a deleted person's widget of 0"
        }
        # Only Erase follows a CASCADE key: the tombstone stays, and what it did.
        assert events_of(cascading) == ["insert"]


def deliveries(alice):
    """One delivery of each kind naming alice - by id on each channel, by address alone - and one naming bob."""
    notice = Notice.objects.create(kind=kind_named("parcel_reminder"), variant="daily", snapshot={})

    made_count = iter(range(100))

    def delivery(channel, child, **fields):
        made = Delivery.objects.create(notice=notice, channel=channel, target_key=f"{channel}:{next(made_count)}")
        child.objects.create(delivery=made, **fields)
        return made

    theirs = [
        delivery("email", EmailDelivery, address="other@example.com", user_id=str(alice.pk)),
        delivery("email", EmailDelivery, address="ALICE@example.com"),
        delivery("inbox", InboxDelivery, user_id=str(alice.pk)),
        delivery("push", PushDelivery, device_id="d1", user_id=str(alice.pk)),
    ]
    DeliveryAttempt.objects.create(
        delivery=theirs[1],
        attempt_no=1,
        error="550 alice@example.com unknown",
        succeeded=False,
        started_at=timezone.now(),
        duration_ms=1,
    )
    # Another address, naming nobody - someone else's.
    delivery("email", EmailDelivery, address="carol@example.com")
    # The address was bob's before it was alice's - his row, though it's her address now.
    others = delivery("email", EmailDelivery, address="alice@example.com", user_id="bob")
    return notice, others


class TestTheirDeliveries:
    @pytest.mark.parametrize("anonymized", [False, True])
    def test_go_whole_in_either_mode(self, alice, settings, anonymized):
        if anonymized:
            anonymizing(settings)
        notice, others = deliveries(alice)

        deletion.delete_account(alice)

        assert set(EmailDelivery.objects.values_list("address", "user_id")) == {
            ("carol@example.com", None),
            ("alice@example.com", "bob"),
        }
        assert others in Delivery.objects.all()
        assert not InboxDelivery.objects.exists()
        assert not PushDelivery.objects.exists()
        assert not DeliveryAttempt.objects.exists()
        assert Notice.objects.get() == notice

    def test_with_no_address_only_by_id(self, alice):
        EmailUser.objects.filter(pk=alice.pk).update(email="")
        alice.email = ""
        notice = Notice.objects.create(kind=kind_named("parcel_reminder"), variant="daily", snapshot={})
        blank = Delivery.objects.create(notice=notice, channel="email", target_key="email:blank")
        EmailDelivery.objects.create(delivery=blank, address="")

        deletion.delete_account(alice)

        assert list(Delivery.objects.all()) == [blank]


class TestAnonymized:
    def test_a_tombstone_left(self, alice, settings):
        anonymizing(settings)
        request_deletion(alice)
        signed_out_with = alice.session_epoch

        deletion.delete_account(alice)

        tombstone = EmailUser.objects.get(pk=alice.pk)
        assert (tombstone.email, tombstone.username, tombstone.first_name, tombstone.last_name) == (
            f"deleted-{alice.pk}@example.invalid",
            f"deleted-{alice.pk}",
            "",
            "",
        )
        assert (tombstone.has_usable_password(), tombstone.is_active, tombstone.deletes_at) == (False, False, None)
        assert tombstone.session_epoch not in (None, signed_out_with)

    def test_registered_rows_deleted_or_kept_with_their_fields_set_in_their_history_too(self, alice, settings):
        anonymizing(settings)
        widget = Widget.objects.create(name="Al's", owner=alice)
        widget.count = 3
        widget.save()
        subscribe(alice, "parcel_shipped")

        deletion.delete_account(alice)

        widget.refresh_from_db()
        assert (widget.owner_id, widget.name, widget.count) == (alice.pk, "a deleted person's widget of 3", 3)
        assert set(WidgetEvent.objects.filter(pgh_obj_id=widget.pk).values_list("name", flat=True)) == {
            "a deleted person's widget of 3"
        }
        assert not Subscription.objects.exists()

    def test_a_registration_naming_neither_leaves_its_rows_be(self, alice, settings, monkeypatch):
        from isik.django.apps.accounts import erasures

        anonymizing(settings)
        monkeypatch.setitem(erasures.erasures, "testapp.Widget", erasures.Erasure(model="testapp.Widget", via="owner"))
        widget = Widget.objects.create(name="Al's", owner=alice)

        deletion.delete_account(alice)

        widget.refresh_from_db()
        assert (widget.owner_id, widget.name) == (alice.pk, "Al's")

    def test_a_field_the_history_doesnt_copy_is_set_on_the_row_alone(self, alice):
        from isik.django.apps.accounts.backends import _scrub_history

        widget = Widget.objects.create(name="Al's", owner=alice)

        _scrub_history(Widget, widget.pk, {"not_a_column": "x"})

        assert set(WidgetEvent.objects.filter(pgh_obj_id=widget.pk).values_list("name", flat=True)) == {"Al's"}


class TestTheSessionHash:
    def test_signed_with_the_password_and_epoch(self, alice):
        import uuid

        from django.utils.crypto import salted_hmac

        alice.session_epoch = uuid.UUID(int=7)

        assert (
            alice.get_session_auth_hash()
            == salted_hmac(
                "isik.django.apps.accounts.bases.DeletableAccount.get_session_auth_hash",
                f"{alice.password}:{alice.session_epoch}",
                algorithm="sha256",
            ).hexdigest()
        )


class TestWrittenAlone:
    def test_asking_writes_only_the_deletion_and_epoch(self, alice):
        EmailUser.objects.filter(pk=alice.pk).update(first_name="Alice")

        request_deletion(alice)

        assert EmailUser.objects.get(pk=alice.pk).first_name == "Alice"


def test_the_user_rows_own_history_is_scrubbed_with_what_was_set(alice, settings, monkeypatch):
    from isik.django.apps.accounts import backends

    anonymizing(settings)
    scrubbed = []
    monkeypatch.setattr(backends, "_scrub_history", lambda model, pk, values: scrubbed.append((model, pk, values)))

    deletion.delete_account(alice)

    assert scrubbed == [
        (
            EmailUser,
            alice.pk,
            {
                "email": f"deleted-{alice.pk}@example.invalid",
                "username": f"deleted-{alice.pk}",
                "first_name": "",
                "last_name": "",
            },
        )
    ]


def test_a_delete_nothing_protects_ignores_no_trigger(alice, monkeypatch):
    """pgtrigger.ignore() naming nothing would ignore every trigger - a delete with no protection to pass names none."""
    import pgtrigger

    from isik.django.apps.accounts import backends

    ignored = []
    real = pgtrigger.ignore

    def ignore(*names):
        ignored.append(names)
        return real(*names)

    monkeypatch.setattr(backends.pgtrigger, "ignore", ignore)
    upload = Upload.objects.create(owner=alice, file="uploads/a.txt")

    backends._delete(Upload.objects.filter(pk=upload.pk))

    # _erase_history's own, which stands every trigger aside on the history tables alone.
    assert ignored == [()]
