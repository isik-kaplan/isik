"""isik.E014 and isik.W004 - every notifications setting and declaration that can't work."""

import dataclasses

import pgtrigger
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.apps import apps
from django.db import DatabaseError
from django.db.models import Value

from isik.django.apps.common.checks import Check, CheckOption
from isik.django.apps.notifications import checks, conf, kinds
from isik.django.apps.notifications.audiences import Audience, Field, Subscribers
from isik.django.apps.notifications.channels import Channel, ChannelName, registered
from isik.django.apps.notifications.channels.webhook import WebhookChannel
from isik.django.apps.notifications.checks import (
    kind_problems,
    notification_problems,
    retired_problems,
    setting_problems,
)
from isik.django.apps.notifications.exemptions import SharedEndpoints
from isik.django.apps.notifications.kinds import Kind
from isik.django.apps.notifications.models import Notice, NoticeKindPolicy, Policy, Scope, Source
from isik.django.apps.notifications.partitions import Connection
from isik.django.conf import isik_areas
from tests.testapp.models import WidgetEvent


def _key_pem(curve):
    """A private key's PEM - on `curve`, or RSA's for None."""
    key = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        if curve is None
        else ec.generate_private_key(curve)
    )
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def test_the_test_project_has_none():
    assert notification_problems() == []


class TestTheSettings:
    def test_unknown_keys(self, settings):
        isik_areas(settings).NOTIFICATIONS = {
            "PROJECT_NAME": "Testapp",
            "RETRIES": 3,
            "COLOR": "red",
            # Each swappable model it names is a key it knows.
            "NOTICE_MODEL": "isik_notifications.Notice",
            "DEVICE_MODEL": "isik_notifications_audience.Device",
        }

        assert setting_problems() == ["ISIK['DJANGO']['NOTIFICATIONS'] has keys it doesn't know: COLOR, RETRIES."]

    @pytest.mark.parametrize(
        ("configured", "problem"),
        [
            (
                {"RECORD_ATTEMPTS": "some"},
                "ISIK['DJANGO']['NOTIFICATIONS']['RECORD_ATTEMPTS'] is one of all, failures or none.",
            ),
            ({"MAX_ATTEMPTS": 0}, "ISIK['DJANGO']['NOTIFICATIONS']['MAX_ATTEMPTS'] is at least 1."),
            ({"BACKOFF": ()}, "ISIK['DJANGO']['NOTIFICATIONS']['BACKOFF'] names at least one delay."),
            (
                {"PARTITIONS": list},
                "ISIK['DJANGO']['NOTIFICATIONS'] sets one of PARTITIONS and IN_PARTITION - set both, or neither.",
            ),
            (
                {"IN_PARTITION": "contextlib.nullcontext"},
                "ISIK['DJANGO']['NOTIFICATIONS'] sets one of PARTITIONS and IN_PARTITION - set both, or neither.",
            ),
            (
                {"CHANNELS": (Channel.INBOX, ChannelName("fax"), ChannelName("pigeon"))},
                "ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] names channels nothing registered: fax, pigeon.",
            ),
            (
                {"CHANNELS": ("inbox", Channel.EMAIL, "webhook")},
                "ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] names inbox, webhook by plain text - name each as "
                "Channel.EMAIL does, or by the ChannelName register_channel() returned.",
            ),
        ],
    )
    def test_each_invalid_value(self, settings, configured, problem):
        isik_areas(settings).NOTIFICATIONS = {"PROJECT_NAME": "Testapp", **configured}

        assert problem in setting_problems()

    def test_valid_edges(self, settings):
        isik_areas(settings).NOTIFICATIONS = {
            "PROJECT_NAME": "Testapp",
            "RECORD_ATTEMPTS": "all",
            "MAX_ATTEMPTS": 1,
            "BACKOFF": (1,),
            "PARTITIONS": list,
            "IN_PARTITION": "contextlib.nullcontext",
        }

        assert setting_problems() == []

    def test_webhooks_need_a_signature_header(self, settings):
        isik_areas(settings).NOTIFICATIONS = {}

        assert setting_problems() == [
            "The webhook channel signs with X-<PROJECT_NAME>-Signature - set "
            "ISIK['DJANGO']['NOTIFICATIONS']['PROJECT_NAME'], "
            "or name the header in SIGNATURE['header']."
        ]

    def test_a_named_header_needs_no_project_name(self, settings):
        isik_areas(settings).NOTIFICATIONS = {"SIGNATURE": {"header": "Webhook-Signature"}}

        assert setting_problems() == []

    def test_no_kind_sent_by_webhook_needs_no_header(self, settings, declaring):
        isik_areas(settings).NOTIFICATIONS = {}
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.EMAIL)))

        assert setting_problems() == []
        assert "webhook" in conf.setting("CHANNELS")

    def test_set_nothing_at_all_with_no_webhook_kinds(self, settings, declaring):
        del isik_areas(settings).NOTIFICATIONS
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.EMAIL)))

        assert notification_problems() == []

    @pytest.mark.parametrize("name", ["Acme Corp", "Açme", "Acme/Corp", "Acme:"])
    def test_a_project_name_a_header_cant_hold(self, settings, name):
        isik_areas(settings).NOTIFICATIONS = {"PROJECT_NAME": name}

        assert setting_problems() == [
            f"ISIK['DJANGO']['NOTIFICATIONS']['PROJECT_NAME'] {name!r} can't be part of a header name - use letters, "
            f"digits and -."
        ]

    @pytest.mark.parametrize("name", ["Acme", "acme-corp", "Acme.io", "A_1"])
    def test_a_project_name_that_fits(self, settings, name):
        isik_areas(settings).NOTIFICATIONS = {"PROJECT_NAME": name}

        assert setting_problems() == []

    @pytest.mark.parametrize(
        ("push", "problems"),
        [
            (
                {},
                [
                    "A kind is sent on push, and ISIK['DJANGO']['NOTIFICATIONS']['PUSH'] holds no APNS, FCM or WEB "
                    "credentials."
                ],
            ),
            (
                {"APNS": {}, "GCM": {}, "WNS": {}},
                ["ISIK['DJANGO']['NOTIFICATIONS']['PUSH'] has keys it doesn't know: GCM, WNS."],
            ),
            (
                {"APNS": {"TEAM_ID": "T", "KEY": ""}, "FCM": {}},
                [
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS'] is missing KEY_ID, KEY, TOPIC.",
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['FCM'] is missing CREDENTIALS.",
                ],
            ),
            ({"APNS": {"TEAM_ID": "T", "KEY_ID": "K", "KEY": "pem", "TOPIC": "com.acme"}}, []),
            ({"APNS": {"TEAM_ID": "T", "TOPIC": "com.acme", "KEYS": {"sandbox": {"KEY_ID": "K", "KEY": "pem"}}}}, []),
            (
                {"APNS": {"KEYS": {"production": {"KEY_ID": "K", "KEY": "pem"}}}},
                ["ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS'] is missing TEAM_ID, TOPIC."],
            ),
            (
                {
                    "APNS": {
                        "TEAM_ID": "T",
                        "TOPIC": "c",
                        "KEY": "pem",
                        "KEYS": {"sandbox": {"KEY_ID": "K", "KEY": "p"}},
                    }
                },
                [
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS'] holds KEYS beside KEY_ID or KEY - one key for "
                    "both environments, or one for each."
                ],
            ),
            (
                {
                    "APNS": {
                        "TEAM_ID": "T",
                        "TOPIC": "c",
                        "KEY_ID": "K",
                        "KEYS": {"sandbox": {"KEY_ID": "K", "KEY": "p"}},
                    }
                },
                [
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS'] holds KEYS beside KEY_ID or KEY - one key for "
                    "both environments, or one for each."
                ],
            ),
            (
                {"APNS": {"TEAM_ID": "T", "TOPIC": "c", "KEYS": {}}},
                ["ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS']['KEYS'] holds no key."],
            ),
            (
                {
                    "APNS": {
                        "TEAM_ID": "T",
                        "TOPIC": "c",
                        "KEYS": {"staging": {}, "dev": {}, "sandbox": {"KEY": "p"}, "production": {"KEY_ID": ""}},
                    }
                },
                [
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS']['KEYS'] has environments it doesn't know: dev, "
                    "staging.",
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS']['KEYS']['production'] is missing KEY_ID, KEY.",
                    "ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['APNS']['KEYS']['sandbox'] is missing KEY_ID.",
                ],
            ),
            ({"FCM": {"CREDENTIALS": {"client_email": "x"}}}, []),
            (
                {"WEB": {"SUBJECT": ""}},
                ["ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['WEB'] is missing VAPID_KEY, SUBJECT."],
            ),
            ({"WEB": {"VAPID_KEY": _key_pem(ec.SECP256R1()), "SUBJECT": "mailto:push@acme.example"}}, []),
            *(
                (
                    {"WEB": {"VAPID_KEY": key, "SUBJECT": "mailto:push@acme.example"}},
                    ["ISIK['DJANGO']['NOTIFICATIONS']['PUSH']['WEB']['VAPID_KEY'] isn't a P-256 private key's PEM."],
                )
                for key in ("not a key", _key_pem(ec.SECP384R1()), _key_pem(None))
            ),
        ],
        ids=[
            "none",
            "unknown",
            "missing",
            "apns",
            "apns-keys",
            "apns-keys-missing",
            "apns-key-and-keys",
            "apns-key-id-and-keys",
            "apns-no-keys",
            "apns-keys-wrong",
            "fcm",
            "web-missing",
            "web",
            "web-not-pem",
            "web-p384",
            "web-rsa",
        ],
    )
    def test_push_needs_a_services_credentials(self, settings, declaring, push, problems):
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX, Channel.PUSH), "PUSH": push}
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.PUSH, every=(Channel.INBOX, Channel.PUSH))))

        assert setting_problems() == problems

    def test_push_problems_are_told_beside_the_rest(self, settings, declaring):
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX, Channel.PUSH), "RECORD_ATTEMPTS": "some"}
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.PUSH, every=(Channel.INBOX, Channel.PUSH))))

        assert setting_problems() == [
            "ISIK['DJANGO']['NOTIFICATIONS']['RECORD_ATTEMPTS'] is one of all, failures or none.",
            "A kind is sent on push, and ISIK['DJANGO']['NOTIFICATIONS']['PUSH'] holds no APNS, FCM or WEB "
            "credentials.",
        ]

    def test_no_kind_sent_by_push_needs_no_credentials(self, settings, declaring):
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX, Channel.PUSH), "PUSH": {"GCM": {}}}
        declaring(shipped(channels=sent_on(Channel.INBOX, every=(Channel.INBOX, Channel.PUSH))))

        assert setting_problems() == []

    def test_the_audience_without_the_ledger(self, monkeypatch):
        installed = {checks.AUDIENCE_APP}
        monkeypatch.setattr(apps, "is_installed", lambda name: name in installed)

        assert setting_problems() == [
            "isik.django.apps.notifications.audience is installed without isik.django.apps.notifications."
        ]


def shipped(**changes):
    return dataclasses.replace(kinds.get_kind("parcel_shipped"), **changes)


def sent_on(*channels, every=(Channel.INBOX, Channel.EMAIL, Channel.WEBHOOK)):
    """{channel: Policy} - each of `channels` default-on, and the rest of `every` channel never."""
    return dict.fromkeys(every, Policy.NEVER) | dict.fromkeys(channels, Policy.DEFAULT_ON)


class Spanning(Audience):
    spans_partitions = True


class Annotating(Audience):
    def __init__(self, *names):
        self.names = names

    def annotations(self):
        return {name: Value(True) for name in self.names}

    def __str__(self):
        return f"Annotating({', '.join(self.names)})"


class Owners(Annotating):
    def __init__(self):
        super().__init__("is_owner")


class TestTheKinds:
    def test_audiences_annotating_the_user_row_under_one_name(self, declaring):
        declaring(
            shipped(audience=Annotating("is_owner", "is_staff")),
            shipped(name="parcel_routed", audience=Annotating("is_owner")),
            shipped(name="parcel_flagged", audience=Annotating("is_staff", "holds")),
            kinds.get_kind("parcel_receipt"),
        )

        assert kind_problems() == [
            "The audiences Annotating(is_owner), Annotating(is_owner, is_staff) each annotate the user row as "
            "is_owner.",
            "The audiences Annotating(is_owner, is_staff), Annotating(is_staff, holds) each annotate the user row as "
            "is_staff.",
        ]

    def test_one_audience_on_many_kinds_annotating_alike(self, declaring):
        declaring(shipped(audience=Owners()), shipped(name="parcel_routed", audience=Owners()))

        assert kind_problems() == []

    def test_two_audience_classes_named_alike_annotating_alike(self, declaring):
        declaring(shipped(audience=Owners()), shipped(name="parcel_routed", audience=Annotating("is_owner")))

        assert kind_problems() == [
            "The audiences Annotating(is_owner), Annotating(is_owner) each annotate the user row as is_owner."
        ]

    def test_one_declared_twice(self, declaring):
        reminder = kinds.get_kind("parcel_reminder")
        declaring(reminder, reminder, shipped(), shipped())

        assert kind_problems() == [
            "parcel_reminder is declared more than once.",
            "parcel_shipped is declared more than once.",
        ]

    def test_a_policy_not_a_policy(self, declaring):
        declaring(
            shipped(channels={Channel.INBOX: "sometimes", Channel.EMAIL: None, Channel.WEBHOOK: Policy.MANDATORY})
        )

        assert kind_problems() == ["parcel_shipped gives inbox, email something other than a Policy."]

    @pytest.mark.parametrize("channels", [("inbox", "email", "webhook"), None, "inbox"])
    def test_channels_not_a_mapping(self, declaring, channels):
        declaring(shipped(channels=channels))

        # Nothing else of it is read while its channels are anything but declared.
        assert kind_problems() == [f"parcel_shipped's channels are {{channel: Policy}}, not {channels!r}."]
        assert (shipped(channels=channels).enabled_channels, shipped(channels=channels).policy_on("inbox")) == (
            (),
            Policy.NEVER,
        )

    def test_a_channel_named_by_plain_text(self, declaring):
        declaring(shipped(channels={"inbox": Policy.DEFAULT_ON, Channel.EMAIL: Policy.NEVER, "webhook": Policy.NEVER}))

        assert kind_problems() == [
            "parcel_shipped's channels name inbox, webhook by plain text - name each as Channel.EMAIL does, or by the "
            "ChannelName register_channel() returned."
        ]

    def test_a_configured_channel_it_says_nothing_of(self, declaring):
        declaring(shipped(channels={Channel.INBOX: Policy.DEFAULT_ON}))

        assert kind_problems() == [
            "parcel_shipped says nothing of email, webhook - its channels name every channel "
            "ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] turns on that CHANNEL_DEFAULTS and CHANNEL_FORCED don't, "
            "Policy.NEVER where it never goes out."
        ]

    @pytest.mark.parametrize("policy", [Policy.DEFAULT_ON, Policy.DEFAULT_OFF])
    def test_a_choice_on_a_channel_no_person_chooses_on(self, declaring, policy):
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.EMAIL) | {"webhook": policy}))

        assert kind_problems() == [
            "parcel_shipped leaves webhook to each person's choice, and no person chooses there - Policy.MANDATORY "
            "or Policy.NEVER."
        ]

    def test_a_choice_on_a_channel_the_settings_dont_turn_on_is_told_as_that_alone(self, declaring, settings):
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX,)}
        declaring(shipped(channels={Channel.INBOX: Policy.DEFAULT_ON, Channel.WEBHOOK: Policy.DEFAULT_ON}))

        assert kind_problems() == [
            "parcel_shipped names webhook, which ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] doesn't turn on."
        ]

    def test_each_channel_no_person_chooses_on_is_named(self, declaring, settings, monkeypatch):
        pager = ChannelName("pager")
        monkeypatch.setitem(registered, pager, WebhookChannel)
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX, Channel.WEBHOOK, pager)}
        declaring(
            shipped(
                channels={
                    Channel.INBOX: Policy.DEFAULT_ON,
                    Channel.WEBHOOK: Policy.DEFAULT_ON,
                    pager: Policy.DEFAULT_OFF,
                }
            )
        )

        assert kind_problems() == [
            "parcel_shipped leaves webhook, pager to each person's choice, and no person chooses there - "
            "Policy.MANDATORY or Policy.NEVER."
        ]

    def test_channel_problems_are_told_beside_the_rest_for_every_kind(self, declaring):
        broken = shipped(channels=None)
        declaring(broken, broken, dataclasses.replace(broken, name="other"))

        assert kind_problems() == [
            "parcel_shipped is declared more than once.",
            "parcel_shipped's channels are {channel: Policy}, not None.",
            "other's channels are {channel: Policy}, not None.",
        ]

    @pytest.mark.parametrize("policy", [Policy.MANDATORY, Policy.NEVER])
    def test_a_channel_no_person_chooses_on_takes_what_no_one_chooses(self, declaring, policy):
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.EMAIL) | {"webhook": policy}))

        assert kind_problems() == []

    @pytest.mark.parametrize("fax", ["tests.nowhere.FaxChannel", None])
    def test_a_channel_that_cant_be_loaded_is_left_to_the_settings_check(self, declaring, settings, monkeypatch, fax):
        # One that can't be imported, or that nothing registered: CHANNELS' own check names it.
        if fax is None:
            monkeypatch.delitem(registered, "push")
        else:
            monkeypatch.setitem(registered, "push", fax)
        isik_areas(settings).NOTIFICATIONS = {"CHANNELS": (Channel.INBOX, Channel.PUSH)}
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.PUSH, every=(Channel.INBOX, Channel.PUSH))))

        assert kind_problems() == []

    def test_a_push_carrying_what_the_snapshot_doesnt(self, declaring):
        reason = kinds.PushDataField(reason="the status opens the right tab in the app, and says nothing private")
        content = kinds.PushContent(data={"status": reason, "tracking_secret": reason, "weight": reason})
        declaring(shipped(push=content), dataclasses.replace(kinds.get_kind("parcel_reminder"), push=content))

        assert kind_problems() == ["parcel_shipped's push carries tracking_secret, weight, which its snapshot doesn't."]

    def test_a_single_partition_kind_whose_audience_spans_them(self, declaring):
        declaring(shipped(audience=Spanning()))

        assert kind_problems() == ["parcel_shipped is single-partition, and its audience Spanning spans partitions."]

    def test_a_cross_partition_kind_with_no_partitions(self, declaring, settings):
        declaring(shipped(scope=Scope.CROSS_PARTITION, audience=Spanning()))

        assert kind_problems() == [
            "parcel_shipped is cross-partition, and ISIK['DJANGO']['NOTIFICATIONS'] declares no partitions."
        ]
        isik_areas(settings).NOTIFICATIONS = {
            "PARTITIONS": list,
            "IN_PARTITION": "contextlib.nullcontext",
            "DEFAULT_PARTITION": Connection(),
        }
        assert kind_problems() == []

    def test_a_channel_the_settings_dont_turn_on(self, declaring, settings):
        isik_areas(settings).NOTIFICATIONS = {"PROJECT_NAME": "Testapp", "CHANNELS": (Channel.INBOX,)}
        # Never sent there, too: what it names is what the settings turn on, and nothing more.
        declaring(shipped(channels=sent_on(Channel.INBOX, Channel.EMAIL)))

        assert kind_problems() == [
            "parcel_shipped names email, webhook, which ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] doesn't turn on."
        ]

    def test_a_kind_on_a_ledger_or_event_model(self, declaring):
        declaring(
            shipped(model=Notice, snapshot=(), audience=Subscribers()),
            dataclasses.replace(shipped(), name="w", model=WidgetEvent, snapshot=(), audience=Subscribers()),
        )

        problems = kind_problems()
        assert (
            "parcel_shipped is declared on isik_notifications.Notice - a ledger or event model, which records "
            "changes rather than making them."
        ) in problems
        assert (
            "w is declared on testapp.WidgetEvent - a ledger or event model, which records changes rather than "
            "making them."
        ) in problems

    def test_a_snapshot_column_the_model_hasnt(self, declaring):
        declaring(shipped(snapshot=("status", "colour", "recipient")))

        assert kind_problems() == ["parcel_shipped's snapshot names colour, which testapp.Parcel has no column for."]

    def test_an_audience_reading_what_the_snapshot_doesnt_carry(self, declaring):
        declaring(shipped(snapshot=("status",), audience=Field("recipient", "sender")))

        assert kind_problems() == [
            "parcel_shipped's audience reads recipient, sender from its snapshot, which doesn't carry them - add "
            "them to snapshot, or read the live row with at=LIVE."
        ]

    def test_reading_the_live_row_needs_no_snapshot(self, declaring):
        from isik.django.apps.notifications.audiences import LIVE

        declaring(shipped(snapshot=("status",), audience=Field("recipient", at=LIVE)))

        assert kind_problems() == []

    def test_a_trigger_kind_with_no_trigger(self, declaring):
        declaring(dataclasses.replace(shipped(), name="unregistered"))

        assert kind_problems() == ["unregistered has no trigger registered."]

    def test_an_application_kind_isnt_read_for_a_model(self, declaring):
        declaring(Kind(name="app", audience=Field("x"), channels=sent_on(Channel.INBOX), source=Source.APPLICATION))

        assert kind_problems() == []


@pytest.mark.django_db
class TestUnmirroredKinds:
    MESSAGE = (
        "{kind} is declared, and the database has no policy row for it - nothing writes its notices until migrate "
        "writes one, as the migrate this is shown by will."
    )

    @pytest.fixture
    def unmirrored(self):
        with pgtrigger.ignore("isik_notifications.NoticeKindPolicy:protect_policy_delete"):
            NoticeKindPolicy.objects.filter(name__in=["parcel_shipped", "parcel_flagged"]).delete()

    def test_a_declared_kind_with_no_row(self, unmirrored):
        NoticeKindPolicy.objects.filter(name="parcel_reminder").update(status="retired")

        assert checks.unmirrored_problems(["default"]) == [
            self.MESSAGE.format(kind="parcel_flagged"),
            self.MESSAGE.format(kind="parcel_shipped"),
        ]

    def test_every_one_mirrored_is_quiet(self):
        assert checks.unmirrored_problems(["default"]) == []

    def test_without_databases_nothing_is_read(self, unmirrored):
        assert checks.unmirrored_problems(None) == []

    def test_a_database_not_migrated_has_no_rows_to_miss(self, unmirrored, monkeypatch):
        def broken(*args, **kwargs):
            raise DatabaseError("no such table")

        monkeypatch.setattr(NoticeKindPolicy.objects, "using", broken)

        assert checks.unmirrored_problems(["default"]) == []

    def test_the_check_reports_them_as_warnings(self, unmirrored):
        messages = checks.notifications_can_work(app_configs=None, databases=["default"])

        hint = "See isik.django.apps.notifications."
        assert [(message.id, message.msg, message.hint) for message in messages if message.id == "isik.W009"] == [
            ("isik.W009", self.MESSAGE.format(kind="parcel_flagged"), hint),
            ("isik.W009", self.MESSAGE.format(kind="parcel_shipped"), hint),
        ]


@pytest.mark.django_db
class TestRetiredKinds:
    def test_a_declared_kind_the_database_retired(self):
        NoticeKindPolicy.objects.filter(name__in=["parcel_shipped", "parcel_flagged"]).update(status="retired")
        NoticeKindPolicy.objects.create(name="undeclared", channels={}, scope="single_partition", source="trigger")
        NoticeKindPolicy.objects.filter(name="undeclared").update(status="retired")

        assert retired_problems(["default"]) == [
            "parcel_flagged is declared, and retired - its trigger writes nothing. Remove its declaration.",
            "parcel_shipped is declared, and retired - its trigger writes nothing. Remove its declaration.",
        ]

    def test_without_databases_nothing_is_read(self):
        NoticeKindPolicy.objects.filter(name="parcel_shipped").update(status="retired")

        assert retired_problems(None) == []

    def test_a_database_not_migrated_has_none(self, monkeypatch):
        def broken(*args, **kwargs):
            raise DatabaseError("no such table")

        monkeypatch.setattr(NoticeKindPolicy.objects, "using", broken)

        assert retired_problems(["default"]) == []

    def test_the_check_reports_them_as_warnings(self, settings):
        NoticeKindPolicy.objects.filter(name="parcel_shipped").update(status="retired")
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "COLOR": "red"}

        messages = checks.notifications_can_work(app_configs=None, databases=["default"])

        assert [(message.id, message.msg) for message in messages] == [
            ("isik.E014", "ISIK['DJANGO']['NOTIFICATIONS'] has keys it doesn't know: COLOR."),
            (
                "isik.W004",
                "parcel_shipped is declared, and retired - its trigger writes nothing. Remove its declaration.",
            ),
        ]
        assert {message.hint for message in messages} == {"See isik.django.apps.notifications."}


class TestTheReviewsChecks:
    def test_the_ledger_without_the_audience(self, monkeypatch):
        installed = {checks.LEDGER_APP}
        monkeypatch.setattr(apps, "is_installed", lambda name: name in installed)

        assert "isik.django.apps.notifications is installed without isik.django.apps.notifications.audience." in (
            setting_problems()
        )

    @pytest.mark.parametrize("allowed", ["10.0.0.0/8", ["not a network"], 3])
    def test_private_targets_that_arent_networks(self, settings, allowed):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "ALLOW_PRIVATE_TARGETS": allowed}

        assert setting_problems() == [
            "ISIK['DJANGO']['NOTIFICATIONS']['ALLOW_PRIVATE_TARGETS'] is True, False, or networks such as "
            '"10.1.0.0/16".'
        ]

    @pytest.mark.parametrize("allowed", [True, False, ["10.1.0.0/16", "fd00::/8"], ()])
    def test_private_targets_that_are(self, settings, allowed):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "ALLOW_PRIVATE_TARGETS": allowed}

        assert setting_problems() == []

    def test_an_email_kind_without_its_templates(self, declaring):
        declaring(dataclasses.replace(shipped(), name="no_templates"))

        assert checks._template_problems() == [
            "no_templates is sent by email, and there's no template notifications/no_templates/subject.txt.",
            "no_templates is sent by email, and there's no template notifications/no_templates/body.txt.",
        ]

    def test_a_kind_not_sent_by_email_needs_none(self, declaring):
        declaring(dataclasses.replace(shipped(), name="no_templates", channels=sent_on(Channel.INBOX)))

        assert checks._template_problems() == []

    def test_a_sender_of_the_projects_needs_none(self, declaring, settings):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "EMAIL_SENDER": print}
        declaring(dataclasses.replace(shipped(), name="no_templates"))

        assert checks._template_problems() == []

    def test_the_default_sender_without_djangos_template_backend(self, settings):
        settings.TEMPLATES = [{"BACKEND": "django.template.backends.jinja2.Jinja2", "DIRS": [], "APP_DIRS": False}]

        assert checks._template_problems() == [
            "The default EMAIL_SENDER renders its templates with Django's template backend, which TEMPLATES doesn't "
            "include - add it, or set EMAIL_SENDER to a sender of your own."
        ]

    def test_an_exemption_for_a_field_the_snapshot_doesnt_carry(self, declaring):
        from isik.django.apps.notifications.kinds import SensitiveSnapshotField

        declaring(
            shipped(
                sensitive={
                    "tracking_secret": SensitiveSnapshotField(
                        reason="shown to the parcel's sender alone, and never mailed"
                    )
                }
            )
        )

        assert kind_problems() == [
            "parcel_shipped says why its snapshot carries tracking_secret, which it doesn't carry."
        ]


class TestSecretLookingSnapshots:
    def test_each_field_that_looks_secret_is_warned_about(self, declaring):
        declaring(shipped(snapshot=("status", "tracking_secret", "api_token", "password_hint")))

        assert checks.sensitive_snapshot_warnings() == [
            f"parcel_shipped's snapshot carries {name}, which looks secret - the snapshot is copied into the ledger "
            f"and every channel. Leave it out, or say why with "
            f"sensitive={{{name!r}: SensitiveSnapshotField(reason=...)}}."
            for name in ("tracking_secret", "api_token", "password_hint")
        ]

    def test_one_with_its_reason_isnt(self, declaring):
        from isik.django.apps.notifications.kinds import SensitiveSnapshotField

        reason = SensitiveSnapshotField(reason="only the last four characters, shown to the owner")
        declaring(shipped(snapshot=("status", "tracking_secret"), sensitive={"tracking_secret": reason}))

        assert checks.sensitive_snapshot_warnings() == []

    def test_an_application_kind_carries_what_its_raiser_gives_it(self, declaring):
        declaring(Kind(name="app", audience=Subscribers(), channels=sent_on(Channel.INBOX), source=Source.APPLICATION))

        assert checks.sensitive_snapshot_warnings() == []

    def test_the_check_warns(self, declaring):
        declaring(shipped(snapshot=("status", "recipient", "tracking_secret")))

        assert [message.id for message in checks.notifications_can_work(app_configs=None)] == ["isik.W005"]

    def test_a_reason_is_a_typed_exemption_never_a_string(self):
        from django.core.exceptions import ImproperlyConfigured

        from isik.django.apps.notifications.kinds import notifies

        with pytest.raises(ImproperlyConfigured, match="takes a SensitiveSnapshotField"):
            notifies(
                "k",
                audience=Subscribers(),
                channels=sent_on(Channel.INBOX),
                on=pgtrigger.Update,
                sensitive={"secret": "it's fine"},
            )


@pytest.mark.django_db
def test_a_kind_on_the_user_model_carries_no_password_unless_named(alice):
    from isik.django.apps.notifications.models import Notice

    # The test project's kinds name their snapshot; none names a password, so no notice ever holds one.
    for notice in Notice.objects.all():
        assert "password" not in notice.snapshot
    assert all("password" not in kind.snapshot for kind in kinds.kinds().values())


class TestTheVocabulary:
    def test_the_test_projects_agrees_with_what_it_writes(self):
        assert checks._vocabulary_problems() == []

    def test_a_declared_kind_nothing_writes(self, monkeypatch):
        monkeypatch.setattr(kinds, "vocabulary", [*kinds.vocabulary, kinds.KindName("orphan")])

        assert checks._vocabulary_problems() == [
            "orphan is declared, and nothing writes it - give a model @notifies(orphan, ...), or declare_kind() its "
            "audience and policy."
        ]

    def test_variants_written_that_arent_declared_or_the_reverse(self, monkeypatch):
        others = [name for name in kinds.vocabulary if name != "parcel_flagged"]
        monkeypatch.setattr(kinds, "vocabulary", [*others, kinds.KindName("parcel_flagged", ("lost", "stolen"))])

        assert checks._vocabulary_problems() == [
            "parcel_flagged writes the variants damaged, lost, and declares lost, stolen."
        ]

    def test_a_kind_with_variants_declared_writing_none(self, monkeypatch):
        others = [name for name in kinds.vocabulary if name != "parcel_shipped"]
        monkeypatch.setattr(kinds, "vocabulary", [*others, kinds.KindName("parcel_shipped", ("x",))])

        assert checks._vocabulary_problems() == ["parcel_shipped writes the variants none, and declares x."]

    def test_a_name_declared_twice(self, monkeypatch):
        monkeypatch.setattr(kinds, "vocabulary", [*kinds.vocabulary, kinds.KindName("parcel_shipped")])

        assert checks._vocabulary_problems() == ["parcel_shipped is declared in the vocabulary more than once."]

    def test_its_problems_are_the_kinds(self, monkeypatch):
        monkeypatch.setattr(kinds, "vocabulary", [*kinds.vocabulary, kinds.KindName("orphan")])

        assert kind_problems()[0].startswith("orphan is declared, and nothing writes it")


class TestRequiringDeclaredKinds:
    def test_off_a_bare_name_is_taken(self):
        assert checks._undeclared_problems() == []

    def test_on_a_bare_name_is_refused(self, settings):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "REQUIRE_DECLARED_KINDS": True}

        assert checks._undeclared_problems() == [
            "parcel_routed is a bare name - declare it with declare_kind() in your kinds module, and pass that."
        ]
        assert "parcel_routed is a bare name" in kind_problems()[0]


class TestEndpointOwners:
    URLS = "tests.django.apps.notifications.api.urls"

    def test_a_view_scoping_by_an_owner_the_channel_doesnt(self):
        assert checks.endpoint_owner_problems(self.URLS) == [
            f"{view} scopes endpoints by 'url', and ISIK['DJANGO']['NOTIFICATIONS']['ENDPOINT_OWNER_FIELD'] is None - "
            f"set it to "
            "'url', or each endpoint is sent notices its owner isn't told of."
            for view in ("OwnedEndpointViewSet", "OwnedDeliveryViewSet")
        ]

    def test_the_same_owner_on_both(self, settings):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "ENDPOINT_OWNER_FIELD": "url"}

        assert checks.endpoint_owner_problems(self.URLS) == []

    def test_without_rest_framework_theres_no_view(self, monkeypatch):
        monkeypatch.setattr(apps, "is_installed", lambda name: name != "rest_framework")

        assert checks.endpoint_owner_problems(self.URLS) == []

    def test_the_check_reports_them_over_its_urlconfs(self, monkeypatch, settings):
        isik_areas(settings).CHECKS = {Check.NOTIFICATIONS: {CheckOption.URLCONFS: [self.URLS]}}
        monkeypatch.setattr(checks, "endpoint_owner_problems", lambda urlconf: [f"scoped in {urlconf}"])

        messages = checks.notifications_can_work(app_configs=None)

        assert ("isik.E014", f"scoped in {[self.URLS]}", "See isik.django.apps.notifications.") in [
            (message.id, message.msg, message.hint) for message in messages
        ]


class TestSharedEndpoints:
    WARNING = (
        "testapp.Parcel is keyed to the user model by sender, recipient, and "
        "ISIK['DJANGO']['NOTIFICATIONS']['ENDPOINT_OWNER_FIELD'] is unset - so every endpoint is sent every user's "
        "notices of its kinds. Set it to the owner's key, and each endpoint is sent only the notices whose audience "
        "holds its owner - one owned by an account no audience holds, an application's, is sent nothing. Or say why "
        "they're the deployment's with ENDPOINTS_SHARED=SharedEndpoints(reason=...)."
    )

    @pytest.fixture
    def keyed_to_users(self, settings):
        # Parcel stands in for an endpoint model a project owns, with keys to the user model.
        settings.ISIK_NOTIFICATIONS_ENDPOINT_MODEL = "testapp.Parcel"
        return settings

    def test_isiks_own_endpoint_names_no_user(self):
        assert checks.shared_endpoint_warnings() == []

    def test_an_endpoint_keyed_to_users(self, keyed_to_users):
        assert checks.shared_endpoint_warnings() == [self.WARNING]
        assert ("isik.W008", self.WARNING, "See isik.django.apps.notifications.") in [
            (message.id, message.msg, message.hint) for message in checks.notifications_can_work(app_configs=None)
        ]

    def test_not_once_its_owner_is_named(self, keyed_to_users):
        isik_areas(keyed_to_users).NOTIFICATIONS = {
            **isik_areas(keyed_to_users).NOTIFICATIONS,
            "ENDPOINT_OWNER_FIELD": "sender",
        }

        assert checks.shared_endpoint_warnings() == []

    def test_not_once_a_reason_says_theyre_shared(self, keyed_to_users):
        isik_areas(keyed_to_users).NOTIFICATIONS = {
            **isik_areas(keyed_to_users).NOTIFICATIONS,
            "ENDPOINTS_SHARED": SharedEndpoints(reason="sender is who registered it, an audit column, not an owner"),
        }

        assert checks.shared_endpoint_warnings() == []
        assert checks.setting_problems() == []

    def test_not_without_the_audience_app(self, keyed_to_users, monkeypatch):
        monkeypatch.setattr(apps, "is_installed", lambda name: name != checks.AUDIENCE_APP)

        assert checks.shared_endpoint_warnings() == []

    def test_a_reason_is_typed(self, keyed_to_users):
        isik_areas(keyed_to_users).NOTIFICATIONS = {
            **isik_areas(keyed_to_users).NOTIFICATIONS,
            "ENDPOINTS_SHARED": "they're ours",
        }

        assert checks.setting_problems() == [
            "ISIK['DJANGO']['NOTIFICATIONS'].ENDPOINTS_SHARED takes a SharedEndpoints(reason=...), not a bare string."
        ]


def test_a_channel_that_cant_be_loaded_is_found_at_startup(settings, monkeypatch):
    monkeypatch.setitem(registered, "fax", "tests.nowhere.FaxChannel")
    isik_areas(settings).NOTIFICATIONS = {
        **isik_areas(settings).NOTIFICATIONS,
        "CHANNELS": (Channel.INBOX, ChannelName("fax")),
    }

    assert checks.setting_problems() == [
        "ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS'] turns on fax, which can't be loaded: No module named "
        "'tests.nowhere'"
    ]


def test_a_channel_registered_by_class_is_loaded_too(settings, monkeypatch):
    from isik.django.apps.notifications.channels.inbox import InboxChannel

    monkeypatch.setitem(registered, "fax", InboxChannel)
    isik_areas(settings).NOTIFICATIONS = {
        **isik_areas(settings).NOTIFICATIONS,
        "CHANNELS": (Channel.INBOX, ChannelName("fax")),
    }

    assert checks.setting_problems() == []
