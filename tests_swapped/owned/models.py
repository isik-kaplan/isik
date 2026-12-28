"""
Every notifications, features, sync, scheduling, attachments and documents model, the project's own - empty
subclasses of isik's bases, under tables of their own.
"""

import pgtrigger
from django.conf import settings
from django.db import models

from isik.django.apps.attachments.bases import AbstractAttachment, AbstractAttachmentMembership, AbstractAttachmentUse
from isik.django.apps.attachments.libraries import EVERY_LIBRARY
from isik.django.apps.common.db.fields import redeclare
from isik.django.apps.common.db.history import track_events
from isik.django.apps.common.db.models import DatabaseTimestampsModel, UUIDPrimaryKeyModel
from isik.django.apps.common.db.richtext import RichTextField, Variable
from isik.django.apps.documents.bases import AbstractDocument, AbstractDocumentText, AbstractDocumentVersion
from isik.django.apps.documents.choices import Status
from isik.django.apps.features import bases as features
from isik.django.apps.features.audiences import HolderPeople
from isik.django.apps.notifications import bases
from isik.django.apps.notifications.audience import bases as audience
from isik.django.apps.notifications.audiences import Field
from isik.django.apps.notifications.channels import Channel
from isik.django.apps.notifications.kinds import declare_kind, notifies
from isik.django.apps.notifications.models import Policy
from isik.django.apps.references.bases import AbstractReferenceUse
from isik.django.apps.scheduling.bases import AbstractScheduledTaskState
from isik.django.apps.sync.bases import AbstractSyncLogEntry
from isik.django.apps.sync.declarations import Memberships, syncs


def table(name):
    return type("Meta", (), {"db_table": f"owned_{name}"})


@track_events()
class KindPolicy(bases.AbstractNoticeKindPolicy):
    Meta = table("kind_policy")


class Notice(bases.AbstractNotice):
    Meta = table("notice")


class FanOutShard(bases.AbstractFanOutShard):
    Meta = table("fan_out_shard")


class Delivery(bases.AbstractDelivery):
    Meta = table("delivery")


class WebhookDelivery(bases.AbstractWebhookDelivery):
    Meta = table("webhook_delivery")


class EmailDelivery(bases.AbstractEmailDelivery):
    Meta = table("email_delivery")


class InboxDelivery(bases.AbstractInboxDelivery):
    Meta = table("inbox_delivery")


class PushDelivery(bases.AbstractPushDelivery):
    Meta = table("push_delivery")


class DeliveryAttempt(bases.AbstractDeliveryAttempt):
    Meta = table("delivery_attempt")


def _user():
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")


def _kind():
    return models.ForeignKey(KindPolicy, on_delete=models.CASCADE, related_name="+")


class Subscription(audience.AbstractSubscription):
    user = _user()
    kind = _kind()
    Meta = table("subscription")


class InboxItem(audience.AbstractInboxItem):
    user = _user()
    kind = _kind()
    Meta = table("inbox_item")


class Endpoint(audience.AbstractEndpoint):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        related_name="+",
        help_text="Whose endpoint it is.",
    )

    Meta = table("endpoint")


class EndpointKind(audience.AbstractEndpointKind):
    endpoint = models.ForeignKey(Endpoint, on_delete=models.CASCADE, related_name="kinds")
    kind = _kind()
    Meta = table("endpoint_kind")


class Device(audience.AbstractDevice):
    user = _user()
    Meta = table("device")


class KindNarrowing(audience.AbstractKindNarrowing):
    kind = _kind()
    Meta = table("kind_narrowing")


PACKAGE_LOST = declare_kind(
    "package_lost", variants=("stolen", "misplaced"), label="Package lost", message="%(label)s is lost."
)


@notifies(
    PACKAGE_LOST,
    on=pgtrigger.Update,
    variants={"stolen": pgtrigger.Q(new__state="stolen"), "misplaced": pgtrigger.Q(new__state="misplaced")},
    snapshot=["label", "owner"],
    audience=Field("owner"),
    channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.DEFAULT_ON) | {Channel.WEBHOOK: Policy.MANDATORY},
)
class Package(UUIDPrimaryKeyModel):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    label = models.CharField(max_length=50)
    state = models.CharField(max_length=20, default="moving")


# The features app with an organization as the holder, and every model of it the project's own.


class Organization(UUIDPrimaryKeyModel):
    name = models.CharField(max_length=50)
    seat_limit = models.PositiveIntegerField(default=5)


class Membership(UUIDPrimaryKeyModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")


class Feature(features.AbstractFeature):
    Meta = table("feature")


@track_events()
class FeatureGrant(features.AbstractFeatureGrant):
    holder = models.ForeignKey(
        Organization,
        on_delete=features.ERASE,
        related_name="feature_grants",
        help_text="Who the feature is granted to.",
        db_comment="The holder the feature is granted to. Erased with the holder.",
    )

    Meta = table("feature_grant")


class SweepCursor(features.AbstractSweepCursor):
    Meta = table("sweep_cursor")


@track_events()
class OrganizationOverrides(features.AbstractOverrides):
    Meta = table("organization_overrides")


FEATURE_GRANTED = declare_kind("feature_granted", label="Feature granted", message="%(feature)s is yours.")

notifies(
    FEATURE_GRANTED,
    on=pgtrigger.Insert,
    snapshot=["holder", "feature"],
    audience=HolderPeople(),
    channels={Channel.INBOX: Policy.MANDATORY} | dict.fromkeys((Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER),
)(FeatureGrant)


# The sync log the project's own, and a model synced by organization into it.


class SyncLogEntry(AbstractSyncLogEntry):
    Meta = table("sync_log")


@syncs("folders", scope="organization", memberships=Memberships(Membership, user="user", scope="organization"))
class Folder(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="folders")
    name = models.CharField(max_length=50)


# The scheduled task state the project's own, as the scheduling README has it.


@track_events(exclude=AbstractScheduledTaskState.BOOKKEEPING_FIELDS)
class ScheduledTaskState(AbstractScheduledTaskState):
    class Meta(AbstractScheduledTaskState.Meta):
        db_table = "owned_scheduled_task_state"


# The attachments and documents the project's own - its documents tracked, as a project's legal pages are.


@track_events(exclude=AbstractAttachment.BOOKKEEPING_FIELDS)
class Attachment(AbstractAttachment):
    class Meta(AbstractAttachment.Meta):
        db_table = "owned_attachment"


class AttachmentMembership(AbstractAttachmentMembership):
    class Meta(AbstractAttachmentMembership.Meta):
        db_table = "owned_attachment_membership"


class AttachmentUse(AbstractAttachmentUse):
    class Meta(AbstractAttachmentUse.Meta):
        db_table = "owned_attachment_use"


class ReferenceUse(AbstractReferenceUse):
    class Meta(AbstractReferenceUse.Meta):
        db_table = "owned_reference_use"


class LegalDocument(AbstractDocument):
    # Documents of several kinds, each kind's keys its own.
    kind = models.CharField(
        max_length=20, help_text="What sort of document it is - legal, help.", db_comment="legal, help."
    )
    key = redeclare(
        AbstractDocument.key, unique=False, db_comment="The document's name in code - one per name in each kind."
    )

    class Meta(AbstractDocument.Meta):
        db_table = "owned_legal_document"
        constraints = [models.UniqueConstraint(fields=["kind", "key"], name="owned_one_key_per_kind")]


@track_events()
class LegalVersion(AbstractDocumentVersion):
    class Meta(AbstractDocumentVersion.Meta):
        db_table = "owned_legal_version"


class LegalText(AbstractDocumentText):
    # Each text names its document's version, frozen as the version's published.
    body = RichTextField(
        attachment_libraries=EVERY_LIBRARY,
        variables=[
            Variable("label", label="Version", value=lambda text: text.version.label, snapshot=True, source="label"),
            Variable("status", label="Status", value=lambda text: text.version.status, snapshot=True, source="status"),
        ],
        snapshot_when=lambda text: text.version.status == Status.PUBLISHED,
        help_text="What it says.",
        db_comment="The text, as its editor's document.",
        verbose_name="body",
    )

    class Meta(AbstractDocumentText.Meta):
        db_table = "owned_legal_text"
