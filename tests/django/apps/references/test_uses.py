"""Which rows' texts name which rows - written as they're saved - and what naming them does: actions, run once,
what deleting a row named does, and setting the uses right."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection, models, transaction
from django.db.models import ProtectedError
from django.db.models.signals import post_delete, post_save
from django.test.utils import isolate_apps
from django.utils import timezone, translation

from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.common.db.richtext.references import By, Moment, OnDelete, Reference, acting
from isik.django.apps.references import swapping
from isik.django.apps.references import uses as using
from isik.django.apps.references.models import ReferenceUse
from isik.django.apps.references.uses import holders_of, reference_use_drift, uses_in, uses_of
from isik.django.conf import isik_areas
from tests.django.apps.common.db.richtext.wheres import INSIDE
from tests.testapp.models import Memo, Widget, WidgetNote
from tests.testapp.references import WidgetReference


pytestmark = pytest.mark.django_db
FIELD = Memo._meta.get_field("body")


def reference(kind, id, show="link", text=None):
    return {"type": "reference", "attrs": {"kind": kind, "id": str(id), "show": show, "text": text}}


def body(*inline):
    return {"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "paragraph", "content": list(inline)}]}}


@pytest.fixture
def alice():
    return get_user_model().objects.create(username="alice", email="alice@example.com")


@pytest.fixture
def gadget(alice):
    return Widget.objects.create(name="Gadget", count=3, owner=alice)


@pytest.fixture
def other(alice):
    return Widget.objects.create(name="Other", count=1, owner=alice)


@pytest.fixture
def heard(monkeypatch):
    """Each action run, as (which, target, by) - and each signal sent beside it."""
    ran, sent = [], []

    def when_referenced(self, target, by):
        ran.append(("referenced", target, by))

    def when_no_longer_referenced(self, target, by):
        ran.append(("no longer", target, by))

    monkeypatch.setattr(WidgetReference, "when_referenced", when_referenced)
    monkeypatch.setattr(WidgetReference, "when_no_longer_referenced", when_no_longer_referenced)

    def listen(signal, name):
        def receiver(sender, target, by, **kwargs):
            sent.append((name, sender, target))
            assert isinstance(by, By)

        signal.connect(receiver, weak=False)
        return receiver

    receivers = [
        (referencing.referenced, listen(referencing.referenced, "referenced")),
        (referencing.no_longer_referenced, listen(referencing.no_longer_referenced, "no longer")),
    ]
    yield type("Heard", (), {"ran": ran, "sent": sent})
    for signal, receiver in receivers:
        signal.disconnect(receiver)


def live(row):
    return sorted((use.kind, use.target_id) for use in uses_in(row) if use.removed_at is None)


class TestTheUses:
    def test_a_save_writes_what_its_text_names(self, alice, gadget, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True), acting(alice):
            memo = Memo.objects.create(body=body(reference("widget", gadget.pk), reference("person", alice.pk, "name")))

        [widget, person] = sorted(uses_in(memo), key=lambda use: use.kind, reverse=True)
        assert (widget.kind, widget.target_id, widget.field, widget.named_by_id) == (
            "widget",
            str(gadget.pk),
            "body",
            str(alice.pk),
        )
        assert (person.kind, person.target_id) == ("person", str(alice.pk))
        assert (widget.removed_at, widget.acted_at, widget.unacted_at) == (None, None, None)

    def test_named_by_nobody_outside_a_signed_in_user(self, gadget):
        with acting(AnonymousUser()):
            anonymous = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        unnamed = Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert [use.named_by_id for use in uses_in(anonymous)] == [None]
        assert [use.named_by_id for use in uses_in(unnamed)] == [None]

    def test_removed_and_named_again(self, alice, gadget, other):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk), reference("widget", other.pk)))
        memo.body = body(reference("widget", other.pk))
        memo.save()

        [gone] = uses_in(memo).filter(target_id=str(gadget.pk))
        assert gone.removed_at is not None
        assert live(memo) == [("widget", str(other.pk))]

        memo.body = body(reference("widget", gadget.pk, "count"), reference("widget", other.pk))
        with acting(alice):
            memo.save()

        assert uses_in(memo).count() == 2
        assert uses_in(memo).get(target_id=str(gadget.pk)).named_by_id == str(alice.pk)
        assert uses_in(memo).get(target_id=str(other.pk)).named_by_id is None
        assert len(live(memo)) == 2

    def test_only_kinds_the_field_takes(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk), reference("thing", "1")))

        assert live(memo) == [("widget", str(gadget.pk))]
        assert using._kinds_of(type(memo)) == []

    def test_an_empty_text_names_nothing(self):
        assert uses_in(Memo.objects.create()).count() == 0

    def test_ids_as_the_key_writes_them(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", str(gadget.pk).upper())))

        assert live(memo) == [("widget", str(gadget.pk))]

    def test_gone_with_their_row(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        memo.delete()

        assert ReferenceUse.objects.count() == 0

    def test_a_fixture_s_rows_write_none(self, gadget):
        memo = Memo(body=body(reference("widget", gadget.pk)))
        memo.save_base(raw=True)

        assert uses_in(memo).count() == 0

    def test_none_without_the_app(self, monkeypatch, gadget):
        monkeypatch.setattr(using, "keeps_uses", lambda: False)

        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        ReferenceUse.objects.create(
            holder_label=using.label_of(memo), holder_id=str(memo.pk), field="body", kind="widget", target_id="1"
        )
        memo.delete()

        assert ReferenceUse.objects.count() == 1

    def test_the_uses_of_a_row(self, gadget, other):
        kept = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        dropped = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        Memo.objects.create(body=body(reference("widget", other.pk)))
        dropped.body = None
        dropped.save()

        assert [use.holder_id for use in uses_of(gadget)] == [str(kept.pk)]
        assert uses_in(kept, "body").count() == 1
        assert uses_in(kept, "other").count() == 0

    def test_only_their_holder_s_and_kind_s(self, gadget, other):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        note = WidgetNote.objects.create(widget=other)
        for holder_label, kind in ((using.label_of(note), "widget"), (using.label_of(memo), "person")):
            ReferenceUse.objects.create(
                holder_label=holder_label, holder_id=str(memo.pk), field="body", kind=kind, target_id=str(gadget.pk)
            )

        assert uses_in(memo).count() == 2
        assert sorted(use.kind for use in uses_of(gadget)) == ["widget", "widget"]

    def test_one_written_meanwhile(self, monkeypatch, gadget):
        memo = Memo.objects.create()
        signed_in = using._signed_in

        def meanwhile(user):
            ReferenceUse.objects.create(
                holder_label=using.label_of(memo),
                holder_id=str(memo.pk),
                field="body",
                kind="widget",
                target_id=str(gadget.pk),
            )
            return signed_in(user)

        monkeypatch.setattr(using, "_signed_in", meanwhile)
        memo.body = body(reference("widget", gadget.pk))
        memo.save()

        assert live(memo) == [("widget", str(gadget.pk))]

    def test_their_holders(self, gadget, django_assert_num_queries):
        memos = [Memo.objects.create(body=body(reference("widget", gadget.pk))) for _each in range(2)]
        note = WidgetNote.objects.create(widget=gadget, body=body(reference("widget", gadget.pk)))
        gone = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        uses = list(uses_of(gadget).order_by("created_at"))
        Memo.objects.filter(pk=gone.pk)._raw_delete(using="default")
        using.label_of(Memo), using.label_of(WidgetNote)

        with django_assert_num_queries(2):
            held = holders_of(uses)

        assert [holder for _use, holder in held] == [*memos, note]
        assert [use for use, _holder in held] == uses[:3]

    def test_holders_of_a_model_gone(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        [use] = uses_in(memo)
        use.holder_label = "gone.gone"

        assert holders_of([use]) == []
        [kept] = uses_in(memo)
        assert holders_of([use, kept]) == [(kept, memo)]


class TestTheActions:
    def test_on_publishing_once(self, heard, alice, gadget, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        assert heard.ran == []

        memo.published = True
        with django_capture_on_commit_callbacks(execute=True), acting(alice):
            memo.save()
        with django_capture_on_commit_callbacks(execute=True):
            memo.save()

        [(which, target, by)] = heard.ran
        assert (which, target) == ("referenced", gadget)
        assert (by.row, by.field, by.user) == (memo, FIELD, alice)
        assert heard.sent == [("referenced", WidgetReference, gadget)]
        assert uses_in(memo).get().acted_at is not None

    def test_no_longer_and_not_again(self, heard, gadget, django_capture_on_commit_callbacks):
        memo = Memo(body=body(reference("widget", gadget.pk)), published=True)
        for text in (body(reference("widget", gadget.pk)), None, body(reference("widget", gadget.pk)), None):
            memo.body = text
            with django_capture_on_commit_callbacks(execute=True):
                memo.save()

        assert [which for which, _target, _by in heard.ran] == ["referenced", "no longer"]
        assert [name for name, _sender, _target in heard.sent] == ["referenced", "no longer"]

    def test_again_where_it_acts_again(self, monkeypatch, heard, gadget, django_capture_on_commit_callbacks):
        monkeypatch.setattr(WidgetReference, "act_again", True)
        memo = Memo(published=True)
        for text in (body(reference("widget", gadget.pk)), None, body(reference("widget", gadget.pk))):
            memo.body = text
            with django_capture_on_commit_callbacks(execute=True):
                memo.save()

        assert [which for which, _target, _by in heard.ran] == ["referenced", "no longer", "referenced"]

    def test_as_saved(self, monkeypatch, heard, gadget, django_capture_on_commit_callbacks):
        monkeypatch.setattr(WidgetReference, "when", Moment.SAVE)

        with django_capture_on_commit_callbacks(execute=True):
            Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert [which for which, _target, _by in heard.ran] == ["referenced"]

    def test_when_a_function_says(self, monkeypatch, heard, gadget, django_capture_on_commit_callbacks):
        monkeypatch.setattr(WidgetReference, "when", lambda memo: memo.body is not None and not memo.published)

        with django_capture_on_commit_callbacks(execute=True):
            Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)
            Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert [which for which, _target, _by in heard.ran] == ["referenced"]

    def test_a_field_without_a_snapshot_acts_as_saved(self, heard, gadget, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            note = WidgetNote.objects.create(widget=gadget, body=body(reference("widget", gadget.pk)))

        [(which, _target, by)] = heard.ran
        assert (which, by.row, by.user) == ("referenced", note, None)

    def test_a_state_that_s_over_runs_nothing(self, heard, gadget, django_capture_on_commit_callbacks):
        memo = Memo(body=body(reference("widget", gadget.pk)), published=True)
        with django_capture_on_commit_callbacks(execute=False) as hooks:
            memo.save()
            memo.body = None
            memo.save()
        for hook in hooks:
            hook()

        assert heard.ran == []

    def test_one_failing_stops_no_other(
        self, monkeypatch, caplog, heard, gadget, other, django_capture_on_commit_callbacks
    ):
        def when_referenced(self, target, by):
            if target == gadget:
                raise RuntimeError("down")
            heard.ran.append(("referenced", target, by))

        monkeypatch.setattr(WidgetReference, "when_referenced", when_referenced)

        with django_capture_on_commit_callbacks(execute=True):
            memo = Memo.objects.create(
                body=body(reference("widget", gadget.pk), reference("widget", other.pk)), published=True
            )

        assert [target for _which, target, _by in heard.ran] == [other]
        assert caplog.messages == [f"The referenced action of widget for {using.label_of(Memo)} {memo.pk} failed."]
        assert uses_in(memo).get(target_id=str(gadget.pk)).acted_at is None
        assert uses_in(memo).get(target_id=str(other.pk)).acted_at is not None
        assert reference_use_drift() == [
            f"testapp.Memo {memo.pk}'s body has widget {gadget.pk}'s referenced action to run."
        ]

        monkeypatch.setattr(WidgetReference, "when_referenced", lambda self, target, by: heard.ran.append((target, by)))
        assert reference_use_drift(repair=True)
        assert heard.ran[-1] == (gadget, By(memo, FIELD, None))
        assert reference_use_drift() == []

    def test_a_row_named_that_s_gone(self, monkeypatch, heard, django_capture_on_commit_callbacks):
        monkeypatch.setattr(WidgetReference, "when", Moment.SAVE)

        with django_capture_on_commit_callbacks(execute=True):
            memo = Memo.objects.create(body=body(reference("widget", "0190b3f2-0000-7000-8000-000000000000")))

        assert heard.ran == []
        assert using.act(Memo, memo.pk, "body", None) == []
        assert reference_use_drift() == []

    def test_a_claim_another_took_first(self, heard, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)
        [use] = uses_in(memo)
        by = By(memo, FIELD, None)
        widget = referencing.references["widget"]

        assert using._run(use, "referenced", widget, by) is True
        assert using._run(use, "referenced", widget, by) is False
        assert len(heard.ran) == 1

    def test_a_kind_no_longer_registered(self, monkeypatch, heard, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)
        monkeypatch.delitem(referencing.references, "widget")

        assert using.act(Memo, memo.pk, "body", None) == []
        assert reference_use_drift()

    def test_a_row_deleted_before_its_hook(self):
        assert using.act(Memo, "0190b3f2-0000-7000-8000-000000000000", "body", None) == []

    def test_what_ran(self, monkeypatch, heard, gadget, other):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)

        assert using.act(Memo, memo.pk, "body", None) == [("referenced", "widget", str(gadget.pk))]
        assert using.act(Memo, memo.pk, "body", None) == []

        memo.body = None
        memo.save()
        assert using.act(Memo, memo.pk, "body", None) == [("no longer", "widget", str(gadget.pk))]

        def when_referenced(self, target, by):
            raise RuntimeError("down")

        monkeypatch.setattr(WidgetReference, "when_referenced", when_referenced)
        memo.body = body(reference("widget", other.pk))
        memo.save()
        assert using.act(Memo, memo.pk, "body", None) == []

    def test_only_its_field_s_and_registered_kinds(self, heard, gadget):
        memo = Memo.objects.create(published=True)
        for kind, field in (("aaa", "body"), ("widget", "summary"), ("widget", "body")):
            ReferenceUse.objects.create(
                holder_label=using.label_of(memo),
                holder_id=str(memo.pk),
                field=field,
                kind=kind,
                target_id=str(gadget.pk),
            )

        assert using.act(Memo, memo.pk, "body", None) == [("referenced", "widget", str(gadget.pk))]
        [(_which, _target, by)] = heard.ran
        assert by.field is FIELD

    def test_a_hook_that_fails_fails_nothing_else(self, monkeypatch, gadget, django_capture_on_commit_callbacks):
        def act(*args):
            raise RuntimeError("down")

        monkeypatch.setattr(using, "act", act)

        with django_capture_on_commit_callbacks(execute=True):
            memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert live(memo) == [("widget", str(gadget.pk))]


class TestDeletingWhatsNamed:
    @pytest.fixture
    def refusing(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "on_delete", OnDelete.REFUSE)
        using.watch_targets()

    def test_refused_while_a_text_names_it(self, refusing, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))

        # Refused inside the delete's transaction - a savepoint of its own lets this one go on.
        with pytest.raises(ProtectedError) as refused, transaction.atomic():
            gadget.delete()

        assert str(refused.value.args[0]) == f"{gadget} is named in rich text, so it can't be deleted."
        assert refused.value.protected_objects == set(uses_in(memo))
        assert Widget.objects.filter(pk=gadget.pk).exists()

        with pytest.raises(ProtectedError), transaction.atomic():
            Widget.objects.filter(pk=gadget.pk).delete()

        memo.body = None
        memo.save()
        gadget.delete()

    def test_only_uses_naming_it_count(self, refusing, gadget, other):
        Memo.objects.create(body=body(reference("widget", other.pk)))
        memo = Memo.objects.create()
        ReferenceUse.objects.create(
            holder_label=using.label_of(memo),
            holder_id=str(memo.pk),
            field="body",
            kind="person",
            target_id=str(gadget.pk),
        )

        gadget.delete()

    def test_watched_only_where_it_does_something(self, monkeypatch):
        def watched():
            return ("isik_references_widget", id(Widget)) in [key for key, *_rest in post_delete.receivers]

        post_delete.disconnect(sender=Widget, dispatch_uid="isik_references_widget")
        using.watch_targets()
        assert watched() is False

        monkeypatch.setattr(WidgetReference, "on_delete", OnDelete.REFUSE)
        using.watch_targets()
        assert watched() is True
        post_delete.disconnect(sender=Widget, dispatch_uid="isik_references_widget")

    def test_a_text_deleted_with_it_doesn_t_count(self, refusing, gadget):
        WidgetNote.objects.create(widget=gadget, body=body(reference("widget", gadget.pk)))

        gadget.delete()

        assert ReferenceUse.objects.count() == 0

    def test_its_own_way(self, monkeypatch, gadget):
        told = []
        monkeypatch.setattr(WidgetReference, "on_delete", lambda target, uses: told.append((target.pk, list(uses))))
        using.watch_targets()
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        pk = gadget.pk

        gadget.delete()

        assert told == [(pk, list(uses_in(memo)))]

    def test_kept_by_default(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, text="Gadget")))
        gadget.delete()

        assert live(memo) == [("widget", str(memo.body["doc"]["content"][0]["content"][0]["attrs"]["id"]))]

    def test_nothing_without_the_app(self, monkeypatch, refusing, gadget):
        Memo.objects.create(body=body(reference("widget", gadget.pk)))
        monkeypatch.setattr(using, "keeps_uses", lambda: False)

        gadget.delete()

    def test_a_kind_with_no_model_isn_t_watched(self, monkeypatch):
        monkeypatch.setitem(
            referencing.references, "bare", type("Bare", (Reference,), {"on_delete": OnDelete.REFUSE})()
        )

        using.watch_targets()


class TestDrift:
    def test_none(self, gadget):
        Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert reference_use_drift() == []

    def test_a_text_written_around_its_save(self, gadget, other):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        Memo.objects.filter(pk=memo.pk).update(body=body(reference("widget", other.pk)))

        assert reference_use_drift(repair=True) == [
            f"testapp.Memo {memo.pk}'s body names other rows than its uses say."
        ]
        assert live(memo) == [("widget", str(other.pk))]
        assert reference_use_drift() == []

    def test_uses_of_a_row_gone(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        Memo.objects.create()
        Memo.objects.filter(pk=memo.pk)._raw_delete(using="default")

        assert reference_use_drift() == [f"testapp.Memo {memo.pk} is gone, and its body's uses are still there."]
        reference_use_drift(repair=True)
        assert ReferenceUse.objects.count() == 0

    def test_a_limit(self, gadget, other):
        for widget in (gadget, other):
            memo = Memo.objects.create(body=body(reference("widget", widget.pk)))
            Memo.objects.filter(pk=memo.pk).update(body=None)
        WidgetNote.objects.filter(pk=WidgetNote.objects.create(widget=gadget).pk).update(
            body=body(reference("widget", gadget.pk))
        )

        assert len(reference_use_drift()) == 3
        assert len(reference_use_drift(limit=1)) == 1
        assert len(reference_use_drift(limit=2)) == 2

    def test_a_model_it_can_t_ask(self, monkeypatch, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        Memo.objects.filter(pk=memo.pk).update(body=None)
        note = WidgetNote.objects.create(widget=gadget)
        WidgetNote.objects.filter(pk=note.pk).update(body=body(reference("widget", gadget.pk)))
        monkeypatch.setattr(Memo._meta, "managed", False)

        assert reference_use_drift() == [f"testapp.WidgetNote {note.pk}'s body names other rows than its uses say."]

    def test_uses_of_another_field_or_a_kind_gone(self, gadget, other):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        gone = Memo.objects.create()
        for holder, field, kind, target, removed_at in (
            (memo, "summary", "widget", other, None),
            (gone, "summary", "widget", gadget, None),
            (memo, "body", "aaa", gadget, timezone.now()),
        ):
            ReferenceUse.objects.create(
                holder_label=using.label_of(Memo),
                holder_id=str(holder.pk),
                field=field,
                kind=kind,
                target_id=str(target.pk),
                removed_at=removed_at,
                acted_at=timezone.now(),
            )
        Memo.objects.filter(pk=gone.pk)._raw_delete(using="default")

        assert reference_use_drift() == []


class TestReading:
    def test_a_frozen_show_outlives_its_row(self, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, text="Gadget")))
        gadget.name = "Renamed"
        gadget.save()
        memo.published = True
        memo.save()
        gadget.delete()

        [read] = FIELD.resolved_references(memo, alice)

        assert (read["text"], read["href"], read["hidden"]) == ("Renamed", None, False)

    def test_a_frozen_show_to_one_who_may_not_see_it(self, monkeypatch, alice, gadget):
        bob = get_user_model().objects.create(username="bob", email="bob@example.com")
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)

        [read] = FIELD.resolved_references(memo, bob)
        assert (read["text"], read["href"], read["hidden"]) == ("Gadget", None, False)

        monkeypatch.setattr(WidgetReference, "hidden_text", "A widget")
        [read] = FIELD.resolved_references(memo, bob)
        assert (read["text"], read["href"], read["hidden"]) == ("A widget", None, True)

        [read] = FIELD.resolved_references(memo, alice)
        assert (read["text"], read["href"]) == ("Gadget", f"/widgets/{gadget.pk}/")

    def test_a_frozen_show_of_a_kind_gone(self, monkeypatch, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)), published=True)
        monkeypatch.delitem(referencing.references, "widget")

        [read] = FIELD.resolved_references(memo, alice)

        assert (read["text"], read["href"]) == ("Gadget", None)


class TestTheLanguage:
    @pytest.fixture
    def spoken(self, monkeypatch):
        shows = {**WidgetReference.shows, "spoken": lambda widget: translation.get_language()}
        monkeypatch.setattr(WidgetReference, "shows", shows)

    def test_the_row_s(self, spoken, alice, gadget):
        note = WidgetNote.objects.create(
            widget=gadget, language="tr", body=body(reference("widget", gadget.pk, "spoken"))
        )
        field = WidgetNote._meta.get_field("body")

        with translation.override("en"):
            [read] = field.resolved_references(note, alice)
            prepared = referencing.prepared_value(field, note.body, alice, row=note)
            assert field.render_text(note, alice) == "tr"

        assert read["text"] == "tr"
        assert prepared["doc"]["content"][0]["content"][0]["attrs"]["text"] == "tr"

    def test_frozen_in_it(self, monkeypatch, spoken, gadget):
        monkeypatch.setattr(FIELD, "language", lambda memo: "tr")

        with translation.override("en"):
            memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "spoken")), published=True)

        assert memo.body_variables["references"][0]["text"] == "tr"

    def test_the_active_one_unset(self, spoken, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "spoken")))

        with translation.override("tr"):
            assert FIELD.resolved_references(memo, alice)[0]["text"] == "tr"


class TestDeclaring:
    def test_what_acts(self, monkeypatch):
        assert Reference().acts() is False
        for name, value in [
            ("when_referenced", lambda self, target, by: None),
            ("when_no_longer_referenced", lambda self, target, by: None),
            ("when", Moment.SAVE),
            ("act_again", True),
            ("on_delete", OnDelete.REFUSE),
        ]:
            acting_kind = type("Acting", (Reference,), {name: value})()
            assert acting_kind.acts() is True, name

    def test_its_moment(self):
        reference = Reference()
        note_field = WidgetNote._meta.get_field("body")

        assert reference.moment(FIELD) is Moment.SNAPSHOT
        assert reference.moment(note_field) is Moment.SAVE
        reference.when = Moment.SAVE
        assert reference.moment(FIELD) is Moment.SAVE
        assert reference.due(FIELD, Memo()) is True
        reference.when = Moment.SNAPSHOT
        assert reference.due(FIELD, Memo()) is False
        assert reference.due(FIELD, Memo(body_variables={"references": []})) is True
        reference.when = lambda memo: memo.published
        assert reference.due(FIELD, Memo(published=True)) is True
        assert reference.due(FIELD, Memo()) is False

    def test_the_default_actions_do_nothing(self, gadget):
        by = By(None, FIELD, None)

        assert Reference().when_referenced(gadget, by) is None
        assert Reference().when_no_longer_referenced(gadget, by) is None

    def test_acting(self, alice):
        assert referencing.acting_user() is None
        with acting(alice) as user:
            assert user is alice
            assert referencing.acting_user() is alice
        assert referencing.acting_user() is None

    def test_a_search_of_its_own(self, monkeypatch, alice, gadget, other):
        def matching(self, rows, q):
            return rows.filter(count=int(q))

        monkeypatch.setattr(WidgetReference, "search", None)
        monkeypatch.setattr(WidgetReference, "matching", matching)
        widget = referencing.references["widget"]

        assert widget.searches_itself() is True
        assert list(referencing.findable(widget, alice, q="3")) == [gadget]
        assert referencing.declaration_problems() == []
        assert Reference().searches_itself() is False


class TestChecks:
    def test_actions_run_by_a_moment_or_a_function(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "on_delete", lambda target, uses: None)
        for when in (Moment.SAVE, lambda memo: True):
            monkeypatch.setattr(WidgetReference, "when", when)
            assert referencing.declaration_problems() == []

    def test_what_runs_its_actions(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "when", "later")
        monkeypatch.setattr(WidgetReference, "on_delete", "cascade")

        assert referencing.declaration_problems() == [
            "The reference widget acts when 'later' - a Moment, or a function of the row.",
            "The reference widget's on_delete is 'cascade' - an OnDelete, or a function of the target and its uses.",
        ]

    def test_actions_without_the_app(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "act_again", True)
        from django.apps import apps

        installed = apps.is_installed
        monkeypatch.setattr(
            apps, "is_installed", lambda name: name != "isik.django.apps.references" and installed(name)
        )

        assert referencing.declaration_problems() == [
            "The reference widget acts on its uses, which only isik.django.apps.references in INSTALLED_APPS keeps."
        ]

    def test_acting_once_frozen_on_a_field_that_never_freezes(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "when", Moment.SNAPSHOT)

        assert referencing.field_problems("f", WidgetNote._meta.get_field("body")) == [
            "f (widget) acts once the field freezes, and it never freezes - give it snapshot_when."
        ]
        assert referencing.field_problems("f", FIELD) == []


def test_the_app_registers_and_watches(monkeypatch):
    from django.apps import apps

    calls = []
    monkeypatch.setattr("isik.django.apps.common.apps.import_references", lambda: calls.append("imported"))
    monkeypatch.setattr(using, "watch_targets", lambda: calls.append("watched"))

    apps.get_app_config("isik_references").ready()

    assert calls == ["imported", "watched"]


def test_its_index(django_db_setup):
    with connection.cursor() as cursor:
        indexes = connection.introspection.get_constraints(cursor, ReferenceUse._meta.db_table)

    assert indexes["isik_reference_use_named"]["columns"] == ["kind", "target_id"]


class TestFollowing:
    @isolate_apps("tests.testapp")
    def test_a_model_taking_references(self, monkeypatch):
        from isik.django.apps.common.db.richtext.fields import RichTextField

        monkeypatch.setattr(using, "FOLLOWED", [])

        class Held(models.Model):
            body = RichTextField(references=["widget"], language=str.upper, null=True)
            plain = RichTextField(null=True)

            class Meta:
                app_label = "testapp"

        class Unheld(models.Model):
            class Meta:
                app_label = "testapp"

        field = Held._meta.get_field("body")
        try:
            assert using.FOLLOWED == [(Held, field)]
            assert field.language is str.upper
            for signal, receiver in ((post_save, using._saved), (post_delete, using._deleted)):
                keys = [key for key, *_rest in signal.receivers]
                assert (id(receiver), id(Held)) in keys
                assert (id(receiver), id(Unheld)) not in keys
        finally:
            post_save.disconnect(using._saved, sender=Held)
            post_delete.disconnect(using._deleted, sender=Held)

    @isolate_apps("tests.testapp")
    def test_neither_an_abstract_model_nor_a_migration_s(self, monkeypatch):
        from django.db.migrations.state import StateApps

        from isik.django.apps.common.db.richtext.fields import RichTextField

        monkeypatch.setattr(using, "FOLLOWED", [])

        class Base(models.Model):
            body = RichTextField(references=["widget"], null=True)

            class Meta:
                app_label = "testapp"
                abstract = True

        class Rendered(models.Model):
            class Meta:
                app_label = "testapp"

        monkeypatch.setattr(Rendered._meta, "apps", StateApps.__new__(StateApps))
        RichTextField(references=["widget"], null=True).contribute_to_class(Rendered, "body")

        assert using.FOLLOWED == []


class TestTheSetting:
    @pytest.fixture(autouse=True)
    def restored(self, settings):
        settings.ISIK_REFERENCES_USE_MODEL = settings.ISIK_REFERENCES_USE_MODEL

    def test_isik_s_own(self, settings):
        del settings.ISIK_REFERENCES_USE_MODEL

        swapping.set_defaults()

        assert settings.ISIK_REFERENCES_USE_MODEL == "isik_references.ReferenceUse"

    def test_a_project_s_own_kept(self, settings):
        settings.ISIK_REFERENCES_USE_MODEL = "ops.Use"

        swapping.set_defaults()

        assert settings.ISIK_REFERENCES_USE_MODEL == "ops.Use"


class TestTheIndex:
    def test_on_each_concrete_use(self, monkeypatch):
        from isik.django.apps.references.bases import AbstractReferenceUse, _index_its_targets

        monkeypatch.setattr(ReferenceUse._meta, "indexes", [])
        monkeypatch.setattr(ReferenceUse._meta, "original_attrs", {})

        _index_its_targets(ReferenceUse)
        _index_its_targets(AbstractReferenceUse)
        _index_its_targets(Widget)

        [index] = ReferenceUse._meta.indexes
        assert (index.name, index.fields) == ("isik_reference_use_named", ["kind", "target_id"])
        assert ReferenceUse._meta.original_attrs["indexes"] == [index]
        assert AbstractReferenceUse._meta.indexes == []
        assert Widget._meta.indexes == [] or all(
            each.name != "isik_reference_use_named" for each in Widget._meta.indexes
        )

    def test_named_within_an_index_s_length(self, monkeypatch):
        from isik.django.apps.references.bases import _index_its_targets

        monkeypatch.setattr(ReferenceUse._meta, "indexes", [])
        monkeypatch.setattr(ReferenceUse._meta, "original_attrs", {})
        monkeypatch.setattr(ReferenceUse._meta, "db_table", "a_project_s_reference_use_kept")

        _index_its_targets(ReferenceUse)

        [index] = ReferenceUse._meta.indexes
        assert len(index.name) <= models.Index.max_name_length

    @isolate_apps("isik.django.apps.references")
    def test_not_on_a_proxy(self):
        class Proxied(ReferenceUse):
            class Meta:
                proxy = True
                app_label = "isik_references"

        assert Proxied._meta.indexes == []


class TestWhere:
    @pytest.fixture
    def acted_in(self, monkeypatch):
        seen = []
        monkeypatch.setattr(
            WidgetReference, "when_referenced", lambda self, target, by: seen.append((target, INSIDE.get()))
        )
        return seen

    def test_an_action_runs_in_its_holders_where(self, wheres, acted_in, gadget, django_capture_on_commit_callbacks):
        memo = Memo(body=body(reference("widget", gadget.pk)), published=True)
        wheres[str(memo.pk)] = "a"

        with django_capture_on_commit_callbacks(execute=True):
            memo.save()

        assert acted_in == [(gadget, "a")]

    def test_in_a_gone_where_it_waits_for_a_repair(self, wheres, acted_in, gadget, django_capture_on_commit_callbacks):
        memo = Memo(body=body(reference("widget", gadget.pk)), published=True)
        wheres[str(memo.pk)] = "a"
        with django_capture_on_commit_callbacks() as callbacks:
            memo.save()
        wheres[str(memo.pk)] = "gone"
        for callback in callbacks:
            callback()

        assert (acted_in, uses_in(memo).get().acted_at) == ([], None)
        assert reference_use_drift(repair=True) == []
        wheres[str(memo.pk)] = "b"
        assert reference_use_drift(repair=True) == [
            f"testapp.Memo {memo.pk}'s body has widget {gadget.pk}'s referenced action to run."
        ]
        assert acted_in == [(gadget, "b")]

    def test_the_projects_fields_on_each_use(self, settings, gadget, other):
        moment, asked = timezone.now(), []

        def fields(row):
            asked.append(row)
            return {"unacted_at": moment}

        areas = isik_areas(settings)
        areas.REFERENCES = {**getattr(areas, "REFERENCES", {}), "USE_FIELDS": fields}
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk), reference("widget", other.pk)))
        ReferenceUse.objects.update(unacted_at=None)
        memo.body = body(reference("widget", gadget.pk))
        memo.save()
        named = ReferenceUse.objects.get(target_id=str(gadget.pk))
        named.removed_at = timezone.now()
        named.save()
        ReferenceUse.objects.update(unacted_at=None)
        memo.save()

        assert ReferenceUse.objects.get(target_id=str(gadget.pk)).unacted_at == moment
        assert ReferenceUse.objects.get(target_id=str(other.pk)).unacted_at is None
        ReferenceUse.objects.update(unacted_at=None)
        memo.body = None
        memo.save()
        assert ReferenceUse.objects.get(target_id=str(gadget.pk)).unacted_at == moment
        assert ReferenceUse.objects.get(target_id=str(other.pk)).unacted_at is None
        assert {each.pk for each in asked} == {memo.pk}

    def test_by_its_dotted_path(self, settings, gadget):
        isik_areas(settings).REFERENCES = {"USE_FIELDS": f"{__name__}.fields_of"}

        Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert ReferenceUse.objects.get().unacted_at is not None


def fields_of(row):
    return [("unacted_at", timezone.now())]


class TestDriftScoped:
    def test_the_holders_given_alone(self, gadget, other):
        memos = [Memo.objects.create(body=body(reference("widget", gadget.pk))) for _each in range(2)]
        Memo.objects.filter(pk__in=[memo.pk for memo in memos]).update(body=body(reference("widget", other.pk)))
        note = WidgetNote.objects.create(widget=gadget)
        WidgetNote.objects.filter(pk=note.pk).update(body=body(reference("widget", gadget.pk)))

        assert reference_use_drift(holders=[Memo.objects.filter(pk=memos[0].pk)]) == [
            f"testapp.Memo {memos[0].pk}'s body names other rows than its uses say."
        ]
        assert len(reference_use_drift(holders=[Memo])) == 2
        assert reference_use_drift(holders=[WidgetNote]) == [
            f"testapp.WidgetNote {note.pk}'s body names other rows than its uses say."
        ]

    def test_the_uses_given_alone(self, gadget, other):
        mine = Memo.objects.create(body=body(reference("widget", gadget.pk)))
        theirs = Memo.objects.create(body=body(reference("widget", other.pk)))
        ReferenceUse.objects.filter(holder_id=str(theirs.pk)).update(holder_id="gone")
        scope = ReferenceUse.objects.filter(holder_id=str(mine.pk))

        assert reference_use_drift(repair=True, holders=[Memo.objects.filter(pk=mine.pk)], uses=scope) == []
        assert ReferenceUse.objects.filter(holder_id="gone").exists()
        assert reference_use_drift(holders=[Memo.objects.filter(pk=mine.pk)], uses=ReferenceUse.objects.none()) == [
            f"testapp.Memo {mine.pk}'s body names other rows than its uses say."
        ]
        assert list(uses_in(mine, uses=ReferenceUse.objects.none())) == []
        assert reference_use_drift(holders=[Memo.objects.filter(pk=mine.pk)], uses=ReferenceUse.objects.all()) == [
            "testapp.Memo gone is gone, and its body's uses are still there."
        ]

    def test_a_holder_outside_the_rows_walked_isnt_gone(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk)))

        assert reference_use_drift(repair=True, holders=[Memo.objects.none()]) == []
        assert uses_in(memo).exists()
