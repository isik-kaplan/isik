"""
Staff setting a kind's policy on a channel its declaration's `admin_may_set` lists: refused elsewhere, kept by
a migrate, applied while the declaration allows it, and followed by everything that reads the row's channels.
"""

import dataclasses
import json
from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command

from isik.django.apps.notifications import kinds
from isik.django.apps.notifications.audience.swapping import get_endpoint_kind_model, get_endpoint_model
from isik.django.apps.notifications.channels import Channel, ChannelName, registered
from isik.django.apps.notifications.channels.webhook import WebhookChannel
from isik.django.apps.notifications.checks import kind_problems, kind_text_problems
from isik.django.apps.notifications.models import NoticeKindPolicy, Policy
from isik.django.apps.notifications.signals import endpoint_kinds_restored, endpoint_kinds_withdrawn
from isik.django.apps.notifications.sync import (
    allowed_policies,
    clear_channel_policy,
    mirror_kinds,
    set_channel_policy,
)
from isik.django.conf import isik_areas
from tests.django.apps.notifications import kind_named


pytestmark = pytest.mark.django_db

EVERY = [Policy.MANDATORY, Policy.DEFAULT_ON, Policy.DEFAULT_OFF, Policy.NEVER]


def shipped(**changes):
    return dataclasses.replace(kinds.get_kind("parcel_shipped"), **changes)


def row():
    return NoticeKindPolicy.objects.get(name="parcel_shipped")


@pytest.fixture
def settable(declaring):
    """parcel_shipped, staff free on webhook and the inbox."""
    kind = shipped(admin_may_set={Channel.WEBHOOK: tuple(EVERY), Channel.INBOX: (Policy.MANDATORY,)})
    declaring(kind)
    mirror_kinds()
    return kind


@pytest.fixture
def heard():
    """What endpoint_kinds_withdrawn and endpoint_kinds_restored said."""
    said = []

    def receiver(signal, kind, endpoint_ids, **kwargs):
        said.append((signal, kind, endpoint_ids))

    for signal in (endpoint_kinds_withdrawn, endpoint_kinds_restored):
        signal.connect(receiver)
    yield said
    for signal in (endpoint_kinds_withdrawn, endpoint_kinds_restored):
        signal.disconnect(receiver)


class TestWhatStaffMaySet:
    def test_each_listed_with_its_own_in_policy_order(self, settable):
        assert settable.allowed_policies(Channel.WEBHOOK) == tuple(EVERY)
        assert allowed_policies("parcel_shipped", Channel.INBOX) == (Policy.MANDATORY, Policy.DEFAULT_ON)
        assert allowed_policies(row(), Channel.INBOX) == (Policy.MANDATORY, Policy.DEFAULT_ON)

    def test_none_on_a_channel_it_doesn_t_list(self, settable):
        assert allowed_policies("parcel_shipped", Channel.EMAIL) == ()

    def test_none_on_a_channel_not_turned_on(self, declaring):
        declaring(shipped(admin_may_set={Channel.PUSH: (Policy.MANDATORY,)}))

        assert kind_problems() == []
        assert allowed_policies("parcel_shipped", Channel.PUSH) == ()

    def test_none_on_a_forced_channel(self, settings, settable):
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "CHANNEL_FORCED": {Channel.WEBHOOK: Policy.MANDATORY},
        }

        assert allowed_policies("parcel_shipped", Channel.WEBHOOK) == ()

    def test_none_of_a_kind_no_longer_declared(self, settable):
        assert allowed_policies("parcel_gone", Channel.WEBHOOK) == ()

    def test_none_of_a_kind_declaring_what_isn_t_a_mapping(self):
        assert shipped(admin_may_set=[Channel.WEBHOOK]).allowed_policies(Channel.WEBHOOK) == ()

    def test_none_of_a_kind_declaring_nothing(self):
        assert kinds.get_kind("parcel_shipped").admin_may_set == {}
        assert allowed_policies("parcel_shipped", Channel.WEBHOOK) == ()

    def test_a_channel_staff_may_send_it_on_needs_what_it_s_sent_with(self, declaring):
        never = dict.fromkeys((Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER)
        kind = shipped(channels=never, admin_may_set={Channel.INBOX: (Policy.MANDATORY,)})
        declaring(kind)

        assert kind.enabled_channels == ()
        assert kind.reachable_channels == (Channel.INBOX,)

    def test_a_channel_staff_may_only_turn_off_isn_t_reachable(self, declaring):
        never = dict.fromkeys((Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER)
        kind = shipped(channels=never, admin_may_set={Channel.INBOX: (Policy.NEVER,)})

        assert kind.reachable_channels == ()


class TestSetting:
    def test_writes_the_choice_and_the_policy_in_effect_once(self, settable, django_assert_num_queries):
        with django_assert_num_queries(4):  # the savepoint, select for update, the update, and its release
            set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.DEFAULT_OFF)

        assert (row().admin_channels, row().channels) == (
            {"webhook": "default_off"},
            {"inbox": "default_on", "email": "default_on", "webhook": "default_off"},
        )
        assert row().events.count() == 2

    def test_takes_the_row(self, settable):
        returned = set_channel_policy(row(), Channel.INBOX, "mandatory")

        assert returned.channels["inbox"] == "mandatory"

    def test_a_locked_channel_is_refused(self, settable):
        with pytest.raises(ValidationError) as error:
            set_channel_policy("parcel_shipped", Channel.EMAIL, Policy.NEVER)

        assert (error.value.code, error.value.messages) == (
            "channel_locked",
            ["Staff can't set parcel_shipped's policy on email."],
        )
        assert row().admin_channels == {}

    def test_a_policy_it_doesn_t_allow_is_refused(self, settable):
        with pytest.raises(ValidationError) as error:
            set_channel_policy("parcel_shipped", Channel.INBOX, Policy.NEVER)

        assert (error.value.code, error.value.messages) == (
            "policy_not_allowed",
            ["parcel_shipped can't be sent on inbox under never."],
        )

    def test_the_same_choice_again_writes_nothing(self, settable, django_assert_num_queries):
        set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)

        with django_assert_num_queries(3):  # the savepoint, select for update, and its release
            set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)

    def test_clearing_puts_back_the_declared_policy(self, settable):
        set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)
        set_channel_policy("parcel_shipped", Channel.INBOX, Policy.MANDATORY)

        clear_channel_policy("parcel_shipped", Channel.WEBHOOK)

        assert (row().admin_channels, row().channels["webhook"]) == ({"inbox": "mandatory"}, "mandatory")

    def test_clearing_what_s_not_set_writes_nothing(self, settable):
        assert clear_channel_policy("parcel_shipped", Channel.WEBHOOK).admin_channels == {}
        assert row().events.count() == 1

    def test_clearing_a_kind_no_longer_declared_keeps_its_channels(self, settable, declaring):
        NoticeKindPolicy.objects.filter(name="parcel_shipped").update(admin_channels={"webhook": "never"})
        declaring()

        cleared = clear_channel_policy("parcel_shipped", Channel.WEBHOOK)

        assert (cleared.admin_channels, cleared.channels["webhook"]) == ({}, "mandatory")


class TestTheWebhook:
    @pytest.fixture
    def subscribed(self):
        endpoint = get_endpoint_model().objects.create(url="https://hooks.example/a", secret="s")
        get_endpoint_kind_model().objects.create(endpoint=endpoint, kind=kind_named("parcel_shipped"))
        return str(endpoint.pk)

    def test_off_and_back_withdraws_and_restores(self, settable, subscribed, heard, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)
        with django_capture_on_commit_callbacks(execute=True):
            set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.DEFAULT_OFF)
        with django_capture_on_commit_callbacks(execute=True):
            clear_channel_policy("parcel_shipped", Channel.WEBHOOK)

        assert heard == [
            (endpoint_kinds_withdrawn, "parcel_shipped", [subscribed]),
            (endpoint_kinds_restored, "parcel_shipped", [subscribed]),
        ]
        assert get_endpoint_kind_model().objects.count() == 1


class TestTheMirror:
    def test_keeps_staff_s_choice(self, settable):
        set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)

        mirror_kinds()

        assert (row().admin_channels, row().channels["webhook"]) == ({"webhook": "never"}, "never")

    def test_a_choice_no_longer_allowed_stays_stored_and_ignored_until_it_is(self, settable, declaring):
        set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)
        declaring(shipped(admin_may_set={}))

        mirror_kinds()
        assert (row().admin_channels, row().channels["webhook"]) == ({"webhook": "never"}, "mandatory")

        declaring(settable)
        mirror_kinds()
        assert row().channels["webhook"] == "never"

    def test_a_channel_turned_on_later_takes_the_choice_stored(self, settings, declaring):
        NoticeKindPolicy.objects.filter(name="parcel_shipped").update(admin_channels={"push": "never"})
        declaring(shipped(admin_may_set={Channel.PUSH: (Policy.NEVER,)}))
        mirror_kinds()
        assert "push" not in row().channels

        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "CHANNELS": (Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK, Channel.PUSH),
            "CHANNEL_DEFAULTS": {Channel.PUSH: Policy.MANDATORY},
        }
        mirror_kinds()
        assert row().channels["push"] == "never"


class TestNotices:
    def listing(self, *args):
        out = StringIO()
        call_command("notices", *args, stdout=out)
        return out.getvalue()

    def test_shows_what_staff_may_set_and_what_they_did(self, settable):
        set_channel_policy("parcel_shipped", Channel.WEBHOOK, Policy.NEVER)

        listed = json.loads(self.listing("--format", "json"))

        [kind] = [each for each in listed["kinds"] if each["kind"] == "parcel_shipped"]
        assert kind["admin_may_set"] == {"inbox": ["mandatory", "default_on"], "webhook": EVERY}
        assert kind["set_by_staff"] == {"webhook": "never"}
        assert listed["pending"] == []
        assert "  set_by_staff: webhook=never\n" in self.listing()


class TestDeclaring:
    def test_on_an_application_kind(self):
        name = kinds.declare_kind(
            "parcel_lost_admin_test",
            audience=kinds.get_kind("parcel_shipped").audience,
            channels={Channel.INBOX: Policy.MANDATORY},
            admin_may_set={Channel.INBOX: [Policy.NEVER]},
        )
        try:
            assert kinds.get_kind(name).admin_may_set == {Channel.INBOX: (Policy.NEVER,)}
        finally:
            kinds.declared[:] = [each for each in kinds.declared if each.name != name]
            kinds.vocabulary[:] = [each for each in kinds.vocabulary if each != name]

    def test_what_isn_t_a_mapping_kept_for_the_check(self):
        from isik.django.apps.notifications.kinds import _admin_may_set

        assert _admin_may_set([Channel.INBOX]) == [Channel.INBOX]
        assert _admin_may_set({Channel.INBOX: Policy.NEVER}) == {Channel.INBOX: Policy.NEVER}
        assert _admin_may_set({Channel.INBOX: [Policy.NEVER]}) == {Channel.INBOX: (Policy.NEVER,)}

    def test_not_on_a_recorded_kind(self):
        with pytest.raises(ImproperlyConfigured, match="recorded"):
            kinds.declare_kind(
                "parcel_recorded_admin_test",
                source=kinds.Source.RECORDED,
                admin_may_set={Channel.EMAIL: [Policy.NEVER]},
            )


class TestTheChecks:
    def test_other_than_a_mapping(self, declaring):
        declaring(shipped(admin_may_set=[Channel.WEBHOOK]))

        assert kind_problems() == ["parcel_shipped's admin_may_set is {channel: [Policy, ...]}, not ['webhook']."]

    def test_a_channel_by_plain_text_and_what_isn_t_a_policy(self, declaring):
        declaring(
            shipped(
                admin_may_set={
                    "webhook": (Policy.NEVER,),
                    "sms": (Policy.NEVER,),
                    Channel.INBOX: ("sometimes",),
                    Channel.EMAIL: (),
                    ChannelName("fax"): Policy.NEVER,
                }
            )
        )

        assert kind_problems() == [
            "parcel_shipped's admin_may_set names webhook, sms by plain text - name each as Channel.EMAIL does, or by "
            "the ChannelName register_channel() returned.",
            "parcel_shipped's admin_may_set gives inbox, email, fax something other than a list of Policy.",
        ]

    def test_a_choice_where_no_person_chooses(self, settings, monkeypatch, declaring):
        pager, beeper = ChannelName("pager"), ChannelName("beeper")
        for each in (pager, beeper):
            monkeypatch.setitem(registered, each, WebhookChannel)
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "CHANNELS": (Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK, pager, beeper),
            "CHANNEL_DEFAULTS": {pager: Policy.NEVER, beeper: Policy.NEVER},
        }
        declaring(
            shipped(
                admin_may_set={
                    Channel.WEBHOOK: (Policy.DEFAULT_ON,),
                    pager: (Policy.MANDATORY,),
                    Channel.INBOX: (Policy.DEFAULT_OFF,),
                    Channel.PUSH: (Policy.DEFAULT_OFF,),
                    beeper: (Policy.DEFAULT_ON,),
                }
            )
        )

        assert kind_problems() == [
            "parcel_shipped's admin_may_set leaves webhook, beeper to each person's choice, and no person chooses "
            "there - Policy.MANDATORY or Policy.NEVER."
        ]

    def test_a_channel_it_may_be_sent_on_needs_its_content(self, declaring, monkeypatch):
        never = dict.fromkeys((Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER)
        declaring(shipped(channels=never, admin_may_set={Channel.INBOX: (Policy.MANDATORY,)}))
        monkeypatch.setattr(kinds, "text_of", lambda name: kinds.KindText(label="Shipped"))

        assert "parcel_shipped is sent to the inbox with no message" in " ".join(kind_text_problems())
