"""
Concrete models used only to exercise isik's Django helpers against a real
database - a real BaseModel subclass, a real many-to-many through a
non-auto_created table, and a real AutoGenericForeignKey.
"""

import pgtrigger
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Now
from django.utils import timezone
from django_lifecycle import (
    AFTER_CREATE,
    AFTER_DELETE,
    AFTER_SAVE,
    AFTER_UPDATE,
    BEFORE_CREATE,
    BEFORE_DELETE,
    BEFORE_SAVE,
    BEFORE_UPDATE,
    hook,
)

from isik.common.utils.functional import returns
from isik.django.apps.accounts.bases import DeletableAccount
from isik.django.apps.attachments.fields import AttachmentField
from isik.django.apps.billing.bases import AbstractSubscription
from isik.django.apps.common.db import (
    BaseModel,
    ContextField,
    DatabaseTimestampsModel,
    EnumField,
    FullCleanOnSaveModel,
    ReprModel,
    UUIDPrimaryKeyModel,
    VersionedModel,
    object_stream_index,
    track_events,
    track_history,
    with_choice_rules,
)
from isik.django.apps.common.db.concurrency import ConcurrencyParts, ConcurrencyToken
from isik.django.apps.common.db.constraints import as_condition, no_database_form, python_only_validator
from isik.django.apps.common.db.richtext import RichTextField, Variable
from isik.django.apps.common.db.richtext.references import Mention, Referenced
from isik.django.apps.common.db.scopes import ScopedForeignKey, ScopedModel
from isik.django.apps.common.fields.encrypted import EncryptedField, RefusePlaintext
from isik.django.apps.common.fields.generic_foreign_key import AutoGenericForeignKey
from isik.django.apps.common.forcing import declare_force_source
from isik.django.apps.exports.bases import AbstractDataExport
from isik.django.apps.features.bases import ERASE, AbstractOverrides
from isik.django.apps.features.effects import AbstractFeatureEffect, Combine, effect_field
from isik.django.apps.feedback.bookmarks import UserBookmarkMixin, bookmarks
from isik.django.apps.feedback.comments import UserCommentMixin, comments
from isik.django.apps.feedback.notes import UserNoteMixin, notes
from isik.django.apps.feedback.votes import UserVoteMixin, votes
from isik.django.apps.notifications.audience.bases import AbstractForceableSubscription
from isik.django.apps.notifications.audiences import Field, Subscribers
from isik.django.apps.notifications.channels import Channel
from isik.django.apps.notifications.kinds import declare_kind, notifies
from isik.django.apps.notifications.models import Policy, Source
from isik.django.apps.notifications.partitions import Follow
from isik.django.apps.sync.declarations import Memberships, syncs
from isik.django.apps.tags.tags import AbstractTag, TaggableMixin, tags
from isik.django.apps.tasks.bases import AbstractTask, AbstractTaskRun
from isik.django.apps.templated_fields import TemplateCharField, TemplatePolicy, TemplateTextField
from tests.testapp.exemptions import NoComment, NoHelpText
from tests.testapp.libraries import LEGAL, SHARED


@as_condition(lambda field, validator: models.Q(**{f"{field.name}__gte": 0}))
def positive_only(value):
    """A custom validator that knows its own SQL, so a constraint follows it to the column."""
    if value < 0:
        raise ValidationError("Must be positive.")


@no_database_form("It asks the clock, and a column cannot be re-judged every time it is read.")
def not_in_the_future(value):
    """A custom validator no column could hold, for the other half of the same rule."""
    if value and value > timezone.now():
        raise ValidationError("Must not be in the future.")


class EmailUser(
    DeletableAccount,
    UserVoteMixin,
    UserBookmarkMixin,
    UserNoteMixin,
    UserCommentMixin,
    UUIDPrimaryKeyModel,
    AbstractUser,
):
    """A real AUTH_USER_MODEL with USERNAME_FIELD != "username"."""

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]

    email = models.EmailField(unique=True)
    manager = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="reports")

    class Meta:
        app_label = "testapp"


@track_events()
class Widget(BaseModel):
    name = models.CharField(max_length=100)
    # Declined at the column on purpose: the skippable-validator suite lifts this one, and a CHECK
    # cannot be lifted. The pair with CleanedNote below is what shows both halves of that choice.
    count = models.IntegerField(
        default=0,
        validators=[
            python_only_validator(
                positive_only,
                reason="SkipFieldValidators lifts this one, and a CHECK constraint cannot be lifted.",
            )
        ],
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        app_label = "testapp"


@track_events(
    context_fields=[
        ContextField(
            "actor",
            context_key="user",
            cast="uuid",
            field=models.ForeignKey(
                settings.AUTH_USER_MODEL, null=True, on_delete=models.DO_NOTHING, db_constraint=False, related_name="+"
            ),
        ),
        # No FK target of its own on purpose - stands in for a value with nowhere to point (e.g.
        # a schema/tenant name string rather than a row), still stamped the same way.
        ContextField("actor_schema", context_key="schema", cast="text", field=models.TextField(null=True)),
        ContextField(
            "tenant",
            context_key="organization",
            cast="uuid",
            field=models.ForeignKey(
                settings.AUTH_USER_MODEL, null=True, on_delete=models.DO_NOTHING, db_constraint=False, related_name="+"
            ),
        ),
    ],
    meta={"indexes": [models.Index(fields=["tenant", "actor"], name="ctx_widget_tenant_actor_idx")]},
)
class ContextTrackedWidget(BaseModel):
    """Exercises `ContextField` - real, indexed `actor`/`actor_schema`/`tenant` columns on its
    event model, stamped from pghistory's own request context instead of a JSON lookup, plus a
    composite index across two of them (`meta={"indexes": [...]}` composes with `context_fields=`
    for free - both just feed the same `create_event_model()` call)."""

    name = models.CharField(max_length=100)

    class Meta:
        app_label = "testapp"


class WidgetProfile(BaseModel):
    """Reverse-O2O counterpart to Widget, for exercising FlattenedOneToOneMixin against a real
    one-to-one relation instead of a hand-built one."""

    widget = models.OneToOneField(Widget, on_delete=models.CASCADE, related_name="profile")
    bio = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        app_label = "testapp"

    def clean(self):
        # An object-level check, invisible to DRF's automatic per-field validation - exercises
        # FlattenedOneToOneMixin's Django ValidationError -> DRF ValidationError translation for
        # a failure that can only surface via full_clean(), not serializer.is_valid().
        if self.bio == "banned":
            raise ValidationError({"bio": "This bio is not allowed."})


class WidgetSettings(BaseModel):
    """Second reverse-O2O counterpart to Widget - only used to exercise
    FlattenedOneToOneMixin's field-name-collision check against two independent accessors."""

    widget = models.OneToOneField(Widget, on_delete=models.CASCADE, related_name="settings")
    bio = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        app_label = "testapp"


class Tag(BaseModel):
    label = models.CharField(max_length=100)

    class Meta:
        app_label = "testapp"


class WidgetTag(UUIDPrimaryKeyModel):
    """Explicit through model - not auto_created, unlike a plain ManyToManyField's default."""

    widget = models.ForeignKey(Widget, on_delete=models.CASCADE)
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE)
    note = models.CharField(max_length=100, blank=True)

    class Meta:
        app_label = "testapp"


class TaggedWidget(BaseModel):
    name = models.CharField(max_length=100)
    tags = models.ManyToManyField(Tag, through=WidgetTag, related_name="tagged_widgets")

    class Meta:
        app_label = "testapp"


class Note(BaseModel):
    body = models.CharField(max_length=200)
    target = AutoGenericForeignKey(limit_models_to=[Widget])

    class Meta:
        app_label = "testapp"


class Comment(BaseModel):
    """A real on_delete=PROTECT relationship, for exercising ProtectedDestroyMixin against a
    genuine ProtectedError instead of a hand-built one."""

    body = models.CharField(max_length=200)
    widget = models.ForeignKey(Widget, on_delete=models.PROTECT, related_name="comments")

    class Meta:
        app_label = "testapp"


class Recorder(BaseModel):
    """Records the order lifecycle hooks fire in, to pin down BaseModel.save()'s contract."""

    STR = "Recorder<{self.name}>"

    name = models.CharField(max_length=100)
    slug = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        app_label = "testapp"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hook_log = []

    @hook(BEFORE_CREATE)
    def _before_create(self):
        self.hook_log.append("before_create")

    @hook(AFTER_CREATE)
    def _after_create(self):
        self.hook_log.append("after_create")

    @hook(BEFORE_UPDATE)
    def _before_update(self):
        self.hook_log.append("before_update")

    @hook(AFTER_UPDATE)
    def _after_update(self):
        self.hook_log.append("after_update")

    @hook(BEFORE_SAVE)
    def _before_save(self):
        self.hook_log.append("before_save")
        # Deliberately mutates a field the caller didn't pass to update() - exercises
        # BaseModel.update_fields widening around hook-driven side effects.
        self.slug = self.name.lower()

    @hook(AFTER_SAVE)
    def _after_save(self):
        self.hook_log.append("after_save")

    @hook(BEFORE_DELETE)
    def _before_delete(self):
        self.hook_log.append("before_delete")

    @hook(AFTER_DELETE)
    def _after_delete(self):
        self.hook_log.append("after_delete")


class Post(TaggableMixin, BaseModel):
    """Exercises votes()/bookmarks()/notes()/comments()/tags() - a plain-text host for the
    feedback+tags apps, including votes() attached to comments via extra_fields rather than
    automatically, and two independent tags() dimensions to exercise multi-attachment."""

    title = models.CharField(max_length=100)

    # `comments` is declared before `votes`/`bookmarks`/`notes` deliberately: it calls votes()
    # again for its own extra_fields, and `votes = votes(...)` below would otherwise shadow the
    # imported function within this same class body once assigned.
    comments = comments(
        user_related_name="post_comments",
        extra_fields={"votes": votes(user_related_name="post_comment_votes")},
        threaded=True,
        track_edits=True,
        max_depth=2,
    )
    votes = votes(user_related_name="post_votes")
    bookmarks = bookmarks(user_related_name="post_bookmarks")
    notes = notes(user_related_name="post_notes", base_model=BaseModel)
    # Two independent tag pools on the same host - target_related_name must differ (the default
    # "tags" would otherwise clash between them on Post's own reverse-accessor namespace).
    topics = tags(related_name="posts_with_topic")
    labels = tags(related_name="posts_with_label", target_related_name="label_object_tags")

    class Meta:
        app_label = "testapp"


class Article(BaseModel):
    """A second, separate commentable host - real AUTH_USER_MODEL FK related_names must not clash
    with Post's, and this one opts into tiptap=True instead of plain text."""

    title = models.CharField(max_length=100)

    comments = comments(
        user_related_name="article_comments",
        tiptap=True,
        comment_min_length=1,
        comment_max_length=280,
    )

    class Meta:
        app_label = "testapp"


class Thread(TaggableMixin, BaseModel):
    """Every maker bound to a model written here instead of one it builds - `model=`, `tag_model=`,
    `through_model=` - the hand-written counterpart of Post, run through the same behaviour."""

    title = models.CharField(max_length=100)

    comments = comments(model="testapp.ThreadComment", max_depth=2)
    votes = votes(model="testapp.ThreadVote")
    bookmarks = bookmarks(model="testapp.ThreadBookmark")
    notes = notes(model="testapp.ThreadNote")
    topics = tags(related_name="threads_with_topic", tag_model="testapp.SharedTag", through_model="testapp.ThreadTopic")

    class Meta:
        app_label = "testapp"


class ThreadComment(BaseModel):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="thread_comments")
    body = models.TextField()
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="replies")
    edited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "testapp"


class ThreadVote(BaseModel):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="thread_votes")
    value = models.SmallIntegerField(choices=[(1, "up"), (-1, "down")])

    class Meta:
        app_label = "testapp"
        constraints = [models.UniqueConstraint(fields=["thread", "user"], name="one_thread_vote_per_user")]


class ThreadBookmark(BaseModel):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="bookmarks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="thread_bookmarks")

    class Meta:
        app_label = "testapp"
        unique_together = [("thread", "user")]


class ThreadNote(BaseModel):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="notes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="thread_notes")
    body = models.CharField(max_length=500)

    class Meta:
        app_label = "testapp"


class SharedTag(AbstractTag):
    """A tag pool of the project's own - any host's tags() can use it."""

    class Meta:
        app_label = "testapp"


class ThreadTopic(UUIDPrimaryKeyModel):
    tag = models.ForeignKey(SharedTag, on_delete=models.CASCADE)
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="topic_links")

    class Meta:
        app_label = "testapp"
        constraints = [models.UniqueConstraint(fields=["tag", "thread"], name="one_thread_topic_per_tag")]


class MultiVoteHost(BaseModel):
    """Two independent votes() attachments on the same host, real-DB backed - proves any maker
    (not just tags()) supports multiple attachments via the field= disambiguation mechanism."""

    upvotes = votes(user_related_name="multi_host_upvotes", target_related_name="upvotes")
    helpfulness = votes(user_related_name="multi_host_helpfulness", target_related_name="helpfulness")

    class Meta:
        app_label = "testapp"


def default_text_context(obj, request=None):
    return {"title": obj.title, "me": getattr(request, "me", None)}


class TemplatedPost(BaseModel):
    """Exercises TemplateCharField/TemplateTextField - templated_fields is a plain custom field
    type (no per-attachment generated model, unlike the feedback/tags makers above)."""

    title = models.CharField(max_length=100)
    default_text = TemplateTextField(available=default_text_context, blank=True)
    greeting = TemplateCharField(
        max_length=200, available=default_text_context, policy=TemplatePolicy.VARIABLES_ONLY(), blank=True
    )

    class Meta:
        app_label = "testapp"


class TimestampedNote(DatabaseTimestampsModel):
    """Only the database-kept timestamps - Django's own integer pk, no full_clean on save, no repr."""

    text = models.CharField(max_length=50, blank=True)

    class Meta:
        app_label = "testapp"


class ModifiedColumnNote(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    """The timestamps with `updated_at` stored in a column named otherwise - the trigger must follow it."""

    text = models.CharField(max_length=50, blank=True)
    updated_at = models.DateTimeField(db_default=Now(), db_column="Modified", editable=False)

    class Meta:
        app_label = "testapp"


class ExemptedNote(UUIDPrimaryKeyModel):
    """A field skipping two documentation rules - its migration writes each exemption as the call that made it."""

    text = models.CharField(
        max_length=50,
        help_text=NoHelpText(reason="the model's own name already says what the text is"),
        db_comment=NoComment(reason="a scratch column the tests write and read straight back"),
    )

    class Meta:
        app_label = "testapp"


class CleanedNote(FullCleanOnSaveModel, ReprModel):
    """Validated on save and given a repr, with neither a UUID pk nor database timestamps.

    The enforced half of the pair: its `count` carries `positive_only` bare, so the rule reaches the
    column and a write going nowhere near `full_clean()` is refused anyway.
    """

    class Kind(models.TextChoices):
        BOLT = "bolt", "Bolt"
        NUT = "nut", "Nut"

    STR = "note of {self.count}"

    count = models.IntegerField(default=0, validators=[positive_only])
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.BOLT)
    # A rule no column could hold, so the field carries the validator and no constraint.
    seen_at = models.DateTimeField(null=True, blank=True, validators=[not_in_the_future])

    class Meta:
        app_label = "testapp"


class VersionedWidget(VersionedModel, BaseModel):
    """Both tokens at once - `version` is the one used, since a `VersionedModel` names it first."""

    name = models.CharField(max_length=100)

    class Meta:
        app_label = "testapp"


class VersionedNote(VersionedModel):
    """Only the version - Django's own integer pk, no timestamps, the version column named otherwise."""

    text = models.CharField(max_length=50, blank=True)
    version = models.PositiveBigIntegerField(db_default=1, db_column="Revision", editable=False)

    class Meta:
        app_label = "testapp"


class RevisionedNote(UUIDPrimaryKeyModel):
    """A token isik doesn't keep, declared - kept by a trigger of the model's own."""

    text = models.CharField(max_length=50, blank=True)
    revision = models.BigIntegerField(default=1)
    concurrency_field = ConcurrencyToken("revision", reason="moved on by one by this model's own bump_revision trigger")

    class Meta:
        app_label = "testapp"
        triggers = [
            pgtrigger.Trigger(
                name="bump_revision",
                when=pgtrigger.Before,
                operation=pgtrigger.Update,
                func="NEW.revision = OLD.revision + 1; RETURN NEW;",
            )
        ]


class StuckNote(UUIDPrimaryKeyModel):
    """A token declared but kept by nothing - what assert_concurrency_field_changes() is there to catch."""

    text = models.CharField(max_length=50, blank=True)
    revision = models.BigIntegerField(default=1)
    concurrency_field = ConcurrencyToken(
        "revision", reason="declared wrongly on purpose, so the test helper refuses it"
    )

    class Meta:
        app_label = "testapp"


class Team(BaseModel):
    """A version covering two relations: one with an auto-created through table, one with its own fields."""

    name = models.CharField(max_length=50)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="teams")
    labels = models.ManyToManyField(Tag, through="TeamLabel", related_name="teams")
    concurrency_relations = ("members", "labels", "notes", "charter", "badges")

    class Meta:
        app_label = "testapp"


class TeamNote(UUIDPrimaryKeyModel):
    """Rows pointing at a team - a reverse foreign key its version covers."""

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="notes")
    text = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class TeamBadge(BaseModel):
    """Rows pointing at a team that carry triggers of their own - a BaseModel's - which its lock mustn't copy."""

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="badges")
    title = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class WidgetProxy(Widget):
    """A proxy of a BaseModel - its table's triggers are its concrete model's, registered once."""

    class Meta:
        proxy = True
        app_label = "testapp"


class TeamCharter(UUIDPrimaryKeyModel):
    """At most one per team - a reverse one-to-one its version covers."""

    team = models.OneToOneField(Team, on_delete=models.CASCADE, related_name="charter")
    text = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class TeamLabel(UUIDPrimaryKeyModel):
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE)
    # No default - an add() must say it, through_defaults.
    weight = models.IntegerField()

    class Meta:
        app_label = "testapp"


class Squad(VersionedModel, BaseModel):
    """The column strategy: a member joining or leaving moves `version` itself - and `updated_at` with it."""

    name = models.CharField(max_length=50)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="squads")
    concurrency_relations = ("members", "posts")
    concurrency_strategy = "column"

    class Meta:
        app_label = "testapp"


class SquadPost(UUIDPrimaryKeyModel):
    squad = models.ForeignKey(Squad, on_delete=models.CASCADE, related_name="posts")
    text = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class Roster(BaseModel):
    """ConcurrencyParts: the version is the token and what concurrency_parts() reads - here, its tags."""

    name = models.CharField(max_length=50)
    tags = models.ManyToManyField(Tag, related_name="rosters")
    # Named so the tags' table locks the row, as the parts read them.
    concurrency_relations = ("tags",)
    concurrency_strategy = ConcurrencyParts(reason="its tags are read by concurrency_parts(), and nothing else counts")

    class Meta:
        app_label = "testapp"

    def concurrency_parts(self):
        return sorted(self.tags.values_list("label", flat=True))


@track_events()
class Shelf(BaseModel):
    """A history built from several streams - its own, its items', its labels'."""

    name = models.CharField(max_length=50)
    # Pointing at another shelf: references() alone would take in the child shelves' events too.
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")

    class Meta:
        app_label = "testapp"

    def __str__(self):
        return f"shelf {self.name}"


@track_events()
class ShelfItem(UUIDPrimaryKeyModel):
    shelf = models.ForeignKey(Shelf, on_delete=models.CASCADE, related_name="items")
    # Named like the shelf's own column, and a secret its shelf's readers mustn't see.
    name = models.CharField(max_length=50)
    title = models.CharField(max_length=50, blank=True)
    secret = models.CharField(max_length=50, blank=True)

    class Meta:
        app_label = "testapp"


@track_events()
class ShelfLabel(UUIDPrimaryKeyModel):
    shelf = models.ForeignKey(Shelf, on_delete=models.CASCADE, related_name="labels")
    # A second key to the same model - references() would match it as well as the declared path.
    moved_from = models.ForeignKey(Shelf, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="+")

    class Meta:
        app_label = "testapp"


@track_events()
class Box(BaseModel):
    """A history of two streams that each point at the owner once - references() alone is exact."""

    name = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


@track_events()
class BoxItem(UUIDPrimaryKeyModel):
    box = models.ForeignKey(Box, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class Site(BaseModel):
    """Many domains, exactly one of them primary - a singleton among a to-many relation."""

    name = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class SiteDomain(BaseModel):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="domains")
    domain = models.CharField(max_length=100, unique=True)
    is_primary = models.BooleanField(default=False)
    note = models.CharField(max_length=50, null=True, blank=True)

    class Meta:
        app_label = "testapp"
        constraints = [
            models.UniqueConstraint(
                fields=["site"],
                condition=models.Q(is_primary=True),
                name="one_primary_domain",
                violation_error_message="A site has one primary domain.",
            ),
        ]


# The test project's vocabulary of kinds - parcel_routed aside, declared by name where it's written, as a
# one-file project would.
PARCEL_SHIPPED = declare_kind(
    "parcel_shipped",
    label="Parcel shipped",
    description="A parcel you sent or will receive is on its way.",
    message="Your parcel is %(status)s.",
)
PARCEL_FLAGGED = declare_kind(
    "parcel_flagged",
    variants=("lost", "damaged"),
    label="Parcel flagged",
    message="A parcel you sent is %(status)s.",
    title="A parcel was %(status)s",
)
PARCEL_REMINDER = declare_kind(
    "parcel_reminder",
    variants=("daily", "weekly"),
    audience=Subscribers,
    channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.DEFAULT_OFF) | {Channel.WEBHOOK: Policy.NEVER},
    label="Parcel reminders",
    # One sentence per variant: a callable message is given the variant beside the data.
    message=lambda data, variant: f"Your {variant} reminder: {data.get('name', 'your parcel')}.",
    title=lambda data, variant: f"{variant.capitalize()} reminder",
)
# Who forces a subscription or a setting on someone: staff, with a reason worth reading and shown to the
# person; an account review staff can't lift and the person isn't told the reason of; an automated one.
STAFF = declare_force_source("staff", label="Staff", shows_reason_to_holder=True)
REVIEW = declare_force_source("account_review", label="Account review", operator_may_release=False)
AUTOMATED = declare_force_source("automated", label="Automated", reason_floor=5, shows_reason_to_holder=True)
# Telling a person staff forced or released one of their subscriptions - never through the forced kind.
SUBSCRIPTION_FORCED = declare_kind(
    "subscription_forced",
    audience=Field("user"),
    channels={Channel.INBOX: Policy.MANDATORY} | dict.fromkeys((Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER),
    label="Notification settings changed",
    message="Staff changed your notification settings.",
)
# An email its sender sends itself - a password reset, say - and the ledger only records.
PARCEL_RECEIPT = declare_kind("parcel_receipt", variants=("signed",), source=Source.RECORDED, label="Parcel receipts")


@notifies(
    PARCEL_SHIPPED,
    on=pgtrigger.Update,
    condition=pgtrigger.Q(new__status="shipped") & ~pgtrigger.Q(old__status="shipped"),
    snapshot=["status", "recipient", "sender"],
    previous=True,
    audience=Field("recipient"),
    channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.DEFAULT_ON) | {Channel.WEBHOOK: Policy.MANDATORY},
)
@notifies(
    "parcel_routed",
    label="Parcel routed",
    message="A parcel was routed.",
    on=pgtrigger.Insert,
    condition=pgtrigger.Q(new__status="routed"),
    snapshot=["sender"],
    audience=Field("sender"),
    channels={Channel.INBOX: Policy.MANDATORY} | dict.fromkeys((Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER),
    # Its partition read through the sender - here, their username.
    partition=Follow("sender", "username"),
)
@notifies(
    PARCEL_FLAGGED,
    on=pgtrigger.Insert | pgtrigger.Update,
    variants={"lost": pgtrigger.Q(new__status="lost"), "damaged": pgtrigger.Q(new__status="damaged")},
    snapshot=["status", "sender"],
    audience=Field("sender"),
    channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.DEFAULT_OFF) | {Channel.WEBHOOK: Policy.MANDATORY},
)
class Parcel(BaseModel):
    """A row notices are written about: two trigger-sourced kinds, one with variants, and a column none carries."""

    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(max_length=20, default="packed")
    tracking_secret = models.CharField(max_length=50, blank=True, default="")

    class Meta:
        app_label = "testapp"


@track_events()
class ForceableSubscription(AbstractForceableSubscription):
    """A subscription staff can force - the model a project opting in subclasses, tracked as it must be."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", help_text="Whose.")
    kind = models.ForeignKey(
        "isik_notifications.NoticeKindPolicy", on_delete=models.CASCADE, related_name="+", help_text="Which kind."
    )


@track_events()
class UserOverrides(AbstractOverrides):
    """A user's settings - the overrides model a project owns, tracked as it must be, reachable from the user."""

    holder = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=ERASE,
        related_name="setting_overrides",
        help_text="Whose settings these are.",
        db_comment="The holder these settings are of. Erased with the holder.",
    )


class StorageEffect(AbstractFeatureEffect):
    """What a feature changes about storage - a column for each way columns combine."""

    quota_gb = effect_field(
        models.PositiveIntegerField(help_text="Storage, in GB.", db_comment="Storage, in GB.", verbose_name="quota"),
        baseline=5,
        combine=Combine.MAX,
    )
    wait_seconds = effect_field(
        models.PositiveIntegerField(
            help_text="The wait before an export.", db_comment="The wait before an export.", verbose_name="wait"
        ),
        baseline=60,
        combine=Combine.MIN,
    )
    public_links = effect_field(
        models.BooleanField(
            help_text="Whether links may be public.", db_comment="Whether links may be public.", verbose_name="links"
        ),
        baseline=False,
        combine=Combine.ANY,
    )
    formats = effect_field(
        ArrayField(
            models.CharField(max_length=10),
            help_text="The export formats.",
            db_comment="The export formats.",
            verbose_name="formats",
        ),
        baseline=["pdf"],
        combine=Combine.UNION,
    )


class Campaign(UUIDPrimaryKeyModel):
    """A scope rows belong to - the second boundary a project keeps inside its tenant's schema."""

    name = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class CampaignScoped(ScopedModel):
    """The base of every row belonging to a campaign."""

    scope_field = "campaign"
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="+", help_text="Its campaign.")

    class Meta:
        abstract = True


class Attempt(UUIDPrimaryKeyModel, CampaignScoped):
    """A row in a campaign, others in it key to."""

    door = models.CharField(max_length=20)

    class Meta:
        app_label = "testapp"


class AttemptResponse(UUIDPrimaryKeyModel, CampaignScoped):
    """A row keyed to an attempt in its own campaign - the database refuses one in another."""

    attempt = ScopedForeignKey(
        Attempt,
        on_delete=models.PROTECT,
        related_name="responses",
        help_text="The attempt it answers.",
        db_comment="The attempt it answers - in its campaign.",
        deferrable=models.Deferrable.DEFERRED,
    )
    follow_up = ScopedForeignKey(
        Attempt, on_delete=models.SET_NULL, null=True, related_name="+", help_text="The attempt it led to."
    )
    answer = models.CharField(max_length=20)

    class Meta:
        app_label = "testapp"


class Code(UUIDPrimaryKeyModel, CampaignScoped):
    """A row in a campaign of one kind - a key to it can hold its kind too."""

    kind = models.CharField(max_length=10, help_text="What it codes.")

    class Meta:
        app_label = "testapp"
        constraints = [
            models.UniqueConstraint(fields=["campaign", "id", "kind"], name="testapp_code_id_kind_in_scope"),
        ]


class CodedAttempt(UUIDPrimaryKeyModel, CampaignScoped):
    """A row keyed to a code in its campaign, holding the code's kind - the database keeps the two agreeing."""

    kind = models.CharField(max_length=10, help_text="Its code's kind.")
    code = ScopedForeignKey(
        Code, on_delete=models.PROTECT, to_fields=("id", "kind"), related_name="attempts", help_text="Its code."
    )
    follow_kind = models.CharField(max_length=10, null=True, blank=True, help_text="Its follow-up code's kind.")
    follow_code = ScopedForeignKey(
        Code,
        on_delete=models.SET_NULL,
        null=True,
        to_fields=("id", "kind"),
        from_fields=("follow_code_id", "follow_kind"),
        related_name="+",
        help_text="The code it led to.",
    )

    class Meta:
        app_label = "testapp"


class Stage(models.TextChoices):
    DRAFT = "draft", "Draft"
    REVIEW = "review", "In review"
    PUBLISHED = "published", "Published"


class Manuscript(UUIDPrimaryKeyModel, FullCleanOnSaveModel):
    """A row whose choices are held to how they change: a retired stage, the moves between stages, a level."""

    stage = EnumField(
        Stage,
        default=Stage.DRAFT,
        retired=("legacy",),
        transitions={
            Stage.DRAFT: {Stage.REVIEW},
            Stage.REVIEW: {Stage.PUBLISHED, Stage.DRAFT},
            "legacy": {Stage.PUBLISHED},
        },
    )
    level = with_choice_rules(
        models.IntegerField(choices=[(1, "Low"), (2, "High")], null=True, blank=True),
        transitions={None: {1}, 1: {2}, 2: {1, None}},
    )
    title = models.CharField(max_length=20, blank=True)

    class Meta:
        app_label = "testapp"


# The models the sync protocol's fixtures sync - tasks and projects scoped by their owner, notes by a team.


class SyncTeam(UUIDPrimaryKeyModel):
    name = models.CharField(max_length=100, blank=True, help_text="The team's name.", db_comment="The team's name.")


class SyncTeamMembership(UUIDPrimaryKeyModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sync_team_memberships",
        help_text="Who is in the team.",
        db_comment="Who is in the team.",
    )
    team = models.ForeignKey(
        SyncTeam,
        on_delete=models.CASCADE,
        related_name="sync_memberships",
        help_text="The team.",
        db_comment="The team.",
    )
    active = models.BooleanField(
        default=True,
        help_text="Whether it puts its user in the team.",
        db_comment="Whether it puts its user in the team.",
    )


@syncs("projects", scope="owner")
class SyncProject(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="synced_projects",
        help_text="Whose project it is.",
        db_comment="Whose project it is.",
    )
    name = models.CharField(max_length=100, help_text="The project's name.", db_comment="The project's name.")


@syncs("tasks", scope="owner")
class SyncTask(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="synced_tasks",
        help_text="Whose task it is.",
        db_comment="Whose task it is.",
    )
    title = models.CharField(max_length=100, help_text="What to do.", db_comment="What to do.")
    done = models.BooleanField(default=False, help_text="Whether it's done.", db_comment="Whether it's done.")
    project = models.ForeignKey(
        SyncProject,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sync_tasks",
        help_text="The project it's part of.",
        db_comment="The project it's part of.",
    )

    class Meta:
        indexes = [models.Index(fields=["done", "title"], name="testapp_synctask_done_title")]


@syncs(
    "notes",
    scope="team",
    kind="team",
    memberships=Memberships("testapp.SyncTeamMembership", user="user", scope="team", condition=models.Q(active=True)),
)
class SyncNote(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    team = models.ForeignKey(
        SyncTeam,
        on_delete=models.CASCADE,
        related_name="sync_notes",
        help_text="The team's note.",
        db_comment="The team.",
    )
    body = models.TextField(blank=True, help_text="What it says.", db_comment="What it says.")


@syncs("boards", scope="owner")
class SyncBoard(UUIDPrimaryKeyModel, DatabaseTimestampsModel):
    """A synced row whose version covers a relation - its teams."""

    concurrency_relations = ("teams",)

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sync_boards",
        help_text="Whose board it is.",
        db_comment="Whose board it is.",
    )
    teams = models.ManyToManyField(SyncTeam, blank=True, related_name="sync_boards", help_text="Its teams.")
    color = models.CharField(
        max_length=10,
        choices=[("red", "Red"), ("blue", "Blue")],
        default="red",
        help_text="Its color.",
        db_comment="Its color.",
    )


class Brochure(UUIDPrimaryKeyModel):
    """A row showing a file through an attachment field - its cover from the legal or shared library."""

    cover = AttachmentField(
        attachment_libraries=[LEGAL, SHARED],
        null=True,
        blank=True,
        help_text="Its cover image.",
        db_comment="The attachment its cover shows.",
    )


class Memo(UUIDPrimaryKeyModel):
    """A row whose rich text names widgets and people - its shows frozen as it's published."""

    published = models.BooleanField(default=False, help_text="Whether it's published.", db_comment="Published.")
    body = RichTextField(
        references=["widget", Referenced("person", mention=[Mention("@"), Mention("[[", closes="]]")])],
        snapshot_when=lambda memo: memo.published,
        null=True,
        blank=True,
        help_text="Its text.",
        db_comment="Its text, as the editor's JSON.",
    )


class WidgetNote(UUIDPrimaryKeyModel):
    """A note on a widget, gone with it - whose rich text names widgets, its own too, in its own language."""

    widget = models.ForeignKey(
        Widget, on_delete=models.CASCADE, related_name="notes", help_text="Its widget.", db_comment="Its widget."
    )
    language = models.CharField(max_length=8, default="en", help_text="Its language.", db_comment="Its language.")
    body = RichTextField(
        references=["widget"],
        language=lambda note: note.language,
        null=True,
        blank=True,
        help_text="Its text.",
        db_comment="Its text, as the editor's JSON.",
    )


class Notice(UUIDPrimaryKeyModel):
    """A row whose rich text shows variables - its company's name frozen as it's published, its help line live."""

    company = models.CharField(max_length=100, default="", help_text="Its company's name.", db_comment="Its company.")
    published = models.BooleanField(default=False, help_text="Whether it's published.", db_comment="Published.")
    body = RichTextField(
        variables=[
            Variable("company", label="Company", value=lambda notice: notice.company, source="company", snapshot=True),
            Variable("help", label="Help line", value=returns("help@example.com")),
        ],
        snapshot_when=lambda notice: notice.published,
        null=True,
        blank=True,
        help_text="Its text.",
        db_comment="Its text, as the editor's JSON.",
    )


def export_test_storage():
    """Where the test project keeps uploads - the exports' storage, in memory."""
    from django.core.files.storage import storages

    return storages["exports"]


class Subscription(AbstractSubscription):
    """A store subscription - the subscription model a project owns."""


class DataExport(AbstractDataExport):
    """An export of a person's data - the export model a project owns."""


class Upload(UUIDPrimaryKeyModel):
    """A file a person uploaded, and a secret of theirs an export leaves out."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, help_text="Who uploaded it.", db_comment="Its uploader."
    )
    file = models.FileField(
        upload_to="uploads", storage=export_test_storage, help_text="The file.", db_comment="Its file."
    )
    api_password = models.CharField(max_length=64, default="", help_text="A secret.", db_comment="A secret.")


class Task(AbstractTask):
    """A task that runs - the task model a project owns."""

    class Meta(AbstractTask.Meta):
        db_table = "testapp_task"


class TaskRun(AbstractTaskRun):
    """One run of a task - the run model a project owns."""

    class Meta(AbstractTaskRun.Meta):
        db_table = "testapp_task_run"


@track_events()
class Poster(BaseModel):
    """An array column in a history - its serializer field is a ListField with a child."""

    name = models.CharField(max_length=50)
    sizes = ArrayField(models.CharField(max_length=10), default=list, blank=True)

    class Meta:
        app_label = "testapp"


@track_events()
class Desk(BaseModel):
    """Where tickets are filed - an object whose history takes in a proxy's."""

    name = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


class Ticket(UUIDPrimaryKeyModel):
    """A person's row, keyed to them with CASCADE - its history kept on a proxy alone."""

    desk = models.ForeignKey(Desk, on_delete=models.CASCADE, related_name="+")
    holder = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    title = models.CharField(max_length=50)

    class Meta:
        app_label = "testapp"


@track_history(exclude=["reviewer"], meta={"indexes": [object_stream_index("testapp_trackedticketevent")]})
class TrackedTicket(Ticket):
    """A proxy tracked over a model untracked itself - another app's, say - its reviewer left out."""

    class Meta:
        proxy = True
        app_label = "testapp"


@track_events(hashed=["code", "pin", "token"])
class Vault(UUIDPrimaryKeyModel):
    """A row whose history keeps digests of its secrets - code shorter than its digest - and its label as it is."""

    label = models.CharField(max_length=50)
    code = models.CharField(max_length=8, null=True, blank=True)
    pin = models.IntegerField(null=True, blank=True)
    token = models.UUIDField(null=True, blank=True)

    class Meta:
        app_label = "testapp"


class Credential(UUIDPrimaryKeyModel):
    """A secret enciphered by its field, its column refusing a value arriving in the clear; a note that may go clear."""

    password = EncryptedField(blank=True)
    note = EncryptedField(blank=True, plaintext_without_a_key=True)

    class Meta:
        app_label = "testapp"
        triggers = [RefusePlaintext(name="password_enciphered", field="password")]
