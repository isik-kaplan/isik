"""
A partition's narrowing of a kind's policy on a channel: lowering an on-unless-turned-off or off-unless-turned-on
policy, never raising one nor touching a mandatory or never one - read alike by the fan-out, the preferences, a
subscription or endpoint kind being written, and the trigger guarding them.
"""

import pytest
from django.db import IntegrityError, connection, transaction

from isik.django.apps.notifications import kinds, pipeline
from isik.django.apps.notifications.audience.helpers import (
    ChannelNotChosen,
    ChannelNotNarrowed,
    KindIsMandatory,
    NarrowingRaises,
    narrow,
    subscribe,
)
from isik.django.apps.notifications.audience.swapping import (
    get_endpoint_kind_model,
    get_endpoint_model,
    get_kind_narrowing_model,
    get_subscription_model,
)
from isik.django.apps.notifications.drf import kind_states
from isik.django.apps.notifications.models import Notice, NoticeKindPolicy, Policy
from isik.django.apps.notifications.narrowing import effective_channels, narrowed, narrowed_sql, narrowings
from isik.django.apps.notifications.triggers import literal
from tests.django.apps.notifications import kind_named


pytestmark = pytest.mark.django_db

ON, OFF, NEVER, MANDATORY = (
    policy.value for policy in (Policy.DEFAULT_ON, Policy.DEFAULT_OFF, Policy.NEVER, Policy.MANDATORY)
)

# {(the kind's policy, the narrowing): the policy that applies}
LOWERED = {
    (MANDATORY, None): MANDATORY,
    (MANDATORY, ON): MANDATORY,
    (MANDATORY, OFF): MANDATORY,
    (MANDATORY, NEVER): MANDATORY,
    (ON, None): ON,
    (ON, ON): ON,
    (ON, OFF): OFF,
    (ON, NEVER): NEVER,
    (OFF, None): OFF,
    (OFF, ON): OFF,
    (OFF, OFF): OFF,
    (OFF, NEVER): NEVER,
    (NEVER, None): NEVER,
    (NEVER, ON): NEVER,
    (NEVER, OFF): NEVER,
    (NEVER, NEVER): NEVER,
}


def narrowed_to(name, channel, policy):
    return get_kind_narrowing_model().objects.create(kind=kind_named(name), channel=channel, policy=policy)


class TestTheRule:
    @pytest.mark.parametrize(("policy", "narrowing"), list(LOWERED))
    def test_a_narrowing_lowers_a_chosen_policy_and_nothing_else(self, policy, narrowing):
        assert narrowed(policy, narrowing) == LOWERED[policy, narrowing]

    @pytest.mark.parametrize(("policy", "narrowing"), [*LOWERED, (None, NEVER)])
    def test_the_sql_answers_as_python_does(self, policy, narrowing):
        def sql(value):
            return "NULL::text" if value is None else literal(value)

        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {narrowed_sql(sql(policy), sql(narrowing))}")
            (answer,) = cursor.fetchone()

        assert answer == narrowed(policy, narrowing)


class TestReadingThem:
    def test_every_one_of_the_partition(self):
        shipped = narrowed_to("parcel_shipped", "email", OFF)
        flagged = narrowed_to("parcel_flagged", "inbox", NEVER)

        assert narrowings() == {(shipped.kind_id, "email"): OFF, (flagged.kind_id, "inbox"): NEVER}

    def test_a_kinds_channels_as_they_apply(self):
        narrowed_to("parcel_shipped", "email", NEVER)
        kind = kind_named("parcel_shipped")

        assert effective_channels(kind.pk, kind.channels, narrowings()) == {**kind.channels, "email": NEVER}
        assert effective_channels(kind.pk, kind.channels, {}) == kind.channels


class TestTheRows:
    def test_one_a_kind_and_channel(self):
        narrowed_to("parcel_shipped", "email", OFF)

        with pytest.raises(IntegrityError, match="isik_kind_narrowing_once"), transaction.atomic():
            narrowed_to("parcel_shipped", "email", NEVER)
        narrowed_to("parcel_shipped", "inbox", NEVER)

    def test_never_mandatory(self):
        with pytest.raises(IntegrityError, match="isik_kind_narrowing_policy"):
            narrowed_to("parcel_shipped", "email", MANDATORY)

    def test_reads_as_its_kind_channel_and_policy(self):
        row = narrowed_to("parcel_shipped", "email", OFF)

        assert str(row) == f"{row.kind_id}:email:default_off"


def chosen(name, *users):
    kind = kinds.get_kind(name)
    notice = Notice(kind=kind_named(name), snapshot={})
    audience = type("Them", (), {"recipients": lambda self, notice: list(users)})()
    return pipeline.chosen_users(notice, kinds.Kind(name=kind.name, audience=audience, channels=kind.channels))


class TestWhatIsSent:
    def test_follows_the_narrowing(self, alice, bob):
        subscribe(bob, "parcel_shipped", channel="inbox")
        narrowed_to("parcel_shipped", "inbox", OFF)
        narrowed_to("parcel_shipped", "email", NEVER)

        assert chosen("parcel_shipped", alice, bob) == {"inbox": [bob], "webhook": [alice, bob]}

    def test_reads_the_subscriptions_where_only_a_narrowing_leaves_a_choice(self, alice, bob):
        NoticeKindPolicy.objects.filter(name="parcel_shipped").update(channels={"inbox": ON})
        subscribe(bob, "parcel_shipped", channel="inbox")
        narrowed_to("parcel_shipped", "inbox", OFF)

        assert chosen("parcel_shipped", alice, bob) == {"inbox": [bob]}


class TestThePreferences:
    def test_show_the_narrowed_policy_and_whether_its_left_to_the_person(self, alice):
        narrowed_to("parcel_shipped", "inbox", OFF)
        narrowed_to("parcel_shipped", "email", NEVER)

        (states,) = kind_states(alice, ["parcel_shipped"]).values()

        assert {channel: (state["policy"], state["may_change"]) for channel, state in states.items()} == {
            "inbox": (OFF, True),
            "email": (NEVER, False),
            "webhook": (MANDATORY, False),
        }


class TestSubscribing:
    def test_to_a_channel_narrowed_to_never_is_refused(self, alice):
        narrowed_to("parcel_shipped", "email", NEVER)

        with pytest.raises(ChannelNotChosen):
            subscribe(alice, "parcel_shipped", channel="email")
        subscribe(alice, "parcel_shipped", channel="inbox")

    def test_to_a_kind_narrowed_to_never_on_every_chosen_channel_is_refused(self, alice):
        narrowed_to("parcel_shipped", "inbox", NEVER)
        narrowed_to("parcel_shipped", "email", NEVER)

        with pytest.raises(KindIsMandatory):
            subscribe(alice, "parcel_shipped")


class TestTheGuard:
    def subscribed(self, user, name, channel):
        return get_subscription_model().objects.create(user=user, kind=kind_named(name), channel=channel)

    def test_refuses_a_subscription_on_a_channel_narrowed_to_never(self, alice):
        narrowed_to("parcel_shipped", "email", NEVER)

        with pytest.raises(IntegrityError, match="leaves no choice on that channel"):
            self.subscribed(alice, "parcel_shipped", "email")

    def test_takes_one_on_a_channel_narrowed_to_another_choice(self, alice):
        narrowed_to("parcel_shipped", "email", OFF)

        assert self.subscribed(alice, "parcel_shipped", "email").channel == "email"

    def test_reads_only_the_kinds_own_narrowing_on_the_channel(self, alice):
        narrowed_to("parcel_flagged", "email", NEVER)
        narrowed_to("parcel_shipped", "inbox", NEVER)

        assert self.subscribed(alice, "parcel_shipped", "email").channel == "email"

    def test_refuses_an_endpoint_kind_narrowed_off_the_webhook(self):
        NoticeKindPolicy.objects.filter(name="parcel_reminder").update(channels={"inbox": OFF, "webhook": ON})
        endpoint = get_endpoint_model().objects.create(url="https://hooks.example/a", secret="s")
        get_endpoint_kind_model().objects.create(endpoint=endpoint, kind=kind_named("parcel_reminder"), variant="daily")
        narrowed_to("parcel_reminder", "webhook", NEVER)

        with pytest.raises(IntegrityError, match="is not sent on webhook"):
            get_endpoint_kind_model().objects.create(
                endpoint=endpoint, kind=kind_named("parcel_reminder"), variant="weekly"
            )


class TestNarrowing:
    def test_sets_the_policy_and_replaces_the_one_before(self):
        first = narrow("parcel_shipped", "email", OFF)
        again = narrow(kind_named("parcel_shipped"), "email", NEVER)

        assert again.pk == first.pk
        assert list(get_kind_narrowing_model().objects.values_list("channel", "policy")) == [("email", NEVER)]

    def test_to_the_kinds_own_policy(self):
        assert narrow(kinds.get_kind("parcel_flagged"), "inbox", OFF).policy == OFF

    @pytest.mark.parametrize("policy", [MANDATORY, "sometimes"])
    def test_refuses_a_policy_it_doesnt_narrow_to(self, policy):
        with pytest.raises(ValueError, match=f"^{policy!r} isn't a policy a kind is narrowed to\\.$"):
            narrow("parcel_shipped", "email", policy)

    def test_refuses_a_kind_that_doesnt_exist(self):
        with pytest.raises(ValueError, match="^No kind is called nothing\\.$"):
            narrow("nothing", "email", NEVER)

    @pytest.mark.parametrize(
        ("name", "channel"), [("parcel_shipped", "webhook"), ("parcel_reminder", "webhook"), ("parcel_shipped", "fax")]
    )
    def test_refuses_a_channel_the_kind_leaves_no_choice_on(self, name, channel):
        with pytest.raises(
            ChannelNotNarrowed,
            match=f"^{name} leaves no choice on {channel} - it's mandatory there, or never sent there\\.$",
        ) as refused:
            narrow(name, channel, NEVER)

        assert refused.value.code == "channel_not_narrowed"

    def test_refuses_raising_a_policy(self):
        with pytest.raises(
            NarrowingRaises, match="^parcel_flagged is default_off on inbox, and a narrowing only lowers it\\.$"
        ) as refused:
            narrow("parcel_flagged", "inbox", ON)

        assert refused.value.code == "narrowing_raises"
        assert not get_kind_narrowing_model().objects.exists()
