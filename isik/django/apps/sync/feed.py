"""
The feed: one page of a person's changes after a cursor - `Feed(request, cursor, limit, snapshots).page()`.

A cursor is opaque to the client and signed here: the log position the person has been served up to, the
snapshot being served, if one is, with the last row of it served, and the model snapshots asked for and not yet
begun. A missing cursor starts a full snapshot of every row the person sees, read at the watermark - the feed
then goes on from there. A scope granted starts a snapshot of the scope; `snapshot=<model>` one of the model.
Snapshots are served whole before the log goes on, so no live change interleaves with one.
"""

from collections import OrderedDict

from django.core import signing
from django.db.models import Q

from isik.django.apps.sync import conf
from isik.django.apps.sync.choices import ROW_OPERATIONS, SCOPE_OPERATIONS, Operation
from isik.django.apps.sync.declarations import scopes_of, synced_here
from isik.django.apps.sync.log import IN_ORDER, Position, horizon, last_position, warn_of_lag, watermark
from isik.django.apps.sync.reading import Reader
from isik.django.apps.sync.swapping import get_sync_log_model


CURSOR_SALT = "isik.django.apps.sync.cursor"


class CursorExpired(Exception):
    """The cursor is before what pruning removed - or isn't one this server made."""


def _signer(namespace):
    return signing.Signer(salt=CURSOR_SALT if namespace is None else f"{CURSOR_SALT}:{namespace}")


def encode_cursor(state, namespace=None):
    """
    A cursor holding `state`, signed in `namespace` - with no timestamp, unlike `signing.dumps()`'s: the same state is
    the same cursor whenever it's made, so a page served again the same is the same page.
    """
    return _signer(namespace).sign_object(state)


def decode_cursor(cursor, namespace=None):
    """The state a cursor holds - `CursorExpired` for one not signed here, in `namespace`."""
    try:
        return _signer(namespace).unsign_object(cursor)
    except signing.BadSignature:
        raise CursorExpired() from None


def framing(op, snapshot):
    """A snapshot's `snapshot_begin` or `snapshot_end`."""
    return {"op": op, "scope": snapshot["scope"], "model": snapshot["model"]}


def _snapshot(scope=None, model=None):
    return {"scope": scope, "model": model, "after": None}


class Feed:
    """One page of `request`'s person's feed - see the module."""

    def __init__(self, request, cursor, limit, snapshots):
        self.request = request
        self.user = request.user
        self.scopes = scopes_of(self.user)
        self.synced = synced_here(request)
        namespace = conf.hook("CURSOR_NAMESPACE")
        self.namespace = None if namespace is None else namespace(request)
        self.cursor = cursor
        # How many more row changes this page carries - None for no end.
        self.budget = limit
        self.snapshots = snapshots
        self.changes = []
        self.readers = {}

    def reader(self, name):
        if name not in self.readers:
            self.readers[name] = Reader(self.synced[name], self.request, self.scopes)
        return self.readers[name]

    def _spend(self, count):
        if self.budget is not None:
            self.budget -= count

    def page(self):
        """`{changes, cursor, has_more}`."""
        self.below = watermark()
        warn_of_lag()
        if self.cursor is None:
            start = Position.before(self.below)
            state = {"p": [start.xid, start.seq], "queue": []}
            self.state = state
            self._open(_snapshot())
        else:
            state = decode_cursor(self.cursor, self.namespace)
            cut = horizon()
            if cut is not None and Position(*state["p"]) < cut:
                raise CursorExpired()
        self.state = state
        for name in self.snapshots:
            pending = state["queue"] + ([state["open"]["model"]] if state["open"] else [])
            if name in self.synced and name not in pending:
                state["queue"].append(name)
        has_more = self._serve()
        return {
            "changes": self.changes,
            "cursor": encode_cursor(state, self.namespace),
            "has_more": has_more,
            "remaining": self._remaining(),
        }

    def _remaining(self):
        """
        At most how many row changes are still to come after this page, outside any snapshot: the log's entries of
        the person's scopes past the cursor, below the watermark - one count over the log, which collapsing and
        rows the person can't see only make more than are served. None past the end of the feed.
        """
        rows = Q(op__in=ROW_OPERATIONS) & (Q(scope__in=self.scopes) | Q(old_scope__in=self.scopes))
        past = Position(*self.state["p"]).after()
        return get_sync_log_model()._default_manager.filter(rows, past, xid__lt=self.below).count()

    def _open(self, snapshot):
        """Opens `snapshot`, its `snapshot_begin` saying how many rows it serves - counted now, never again."""
        self.state["open"] = snapshot
        total = sum(reader.count(scope_ids) for _, reader, scope_ids in self._covered(snapshot))
        self.changes.append({**framing("snapshot_begin", snapshot), "total": total})

    def _covered(self, snapshot):
        """(model name, its reader, the scope ids it's read in) for each model `snapshot` covers, in name order."""
        scope = snapshot["scope"]
        for name, synced in self.synced.items():
            prefix = f"{synced.kind}:"
            if snapshot["model"] not in (None, name) or (scope is not None and not scope.startswith(prefix)):
                continue
            reader = self.reader(name)
            yield name, reader, reader.scope_ids if scope is None else [scope.removeprefix(prefix)]

    def _serve(self):
        """
        Serves the page - the open snapshot, each snapshot asked for, then the log - as far as it goes: True when
        it stopped with more to serve. Each step is taken once: none goes round again.
        """
        state = self.state
        if state["open"] is not None and self._serve_snapshot():
            return True
        queued = state["queue"]
        for at, name in enumerate(queued):
            state["queue"] = queued[at + 1 :]
            self._open(_snapshot(model=name))
            if self._serve_snapshot():
                return True
        return self._scan()

    def _serve_snapshot(self):
        """Serves the open snapshot as far as the page goes - True when rows of it are left for the next."""
        snapshot = self.state["open"]
        scope = snapshot["scope"]
        if scope is not None and scope not in self.scopes:
            # Revoked while it was served: closed with no end - the scope_revoked the log holds ends it.
            self.state["open"] = None
            return False
        after_name, after_id = snapshot["after"] or (None, None)
        for name, reader, scope_ids in self._covered(snapshot):
            if after_name is not None and name < after_name:
                continue
            found, more = reader.page(after_id if name == after_name else None, self.budget, scope_ids)
            self.changes.extend(found)
            self._spend(len(found))
            if found:
                snapshot["after"] = [name, found[-1]["id"]]
            if more:
                return True
        self.changes.append(framing("snapshot_end", snapshot))
        self.state["open"] = None
        return False

    def _visible(self):
        rows = Q(op__in=ROW_OPERATIONS) & (Q(scope__in=self.scopes) | Q(old_scope__in=self.scopes))
        # Only a scope's entries name a member.
        return rows | Q(member=str(self.user.pk))

    def _scan(self):
        """
        Serves the log after the cursor, below the watermark, as far as the page goes - each scope granted followed
        by its snapshot - in one pass: True when it stopped with more to serve.
        """
        position = Position(*self.state["p"])
        entries = get_sync_log_model()._default_manager.filter(self._visible(), position.after(), xid__lt=self.below)
        # {("row", model, id): (model, id)} and {("scope", seq): [change, ...]}, in the order they're served - a
        # row at its last change, a scope with the snapshot a grant opens.
        served = OrderedDict()
        for entry in entries.order_by(*IN_ORDER).iterator():
            position = Position.of(entry)
            if entry.op in SCOPE_OPERATIONS:
                self.state["p"] = [position.xid, position.seq]
                events = served[("scope", entry.seq)] = [{"op": entry.op, "scope": entry.scope}]
                if entry.op == Operation.SCOPE_GRANTED and self._snapshot_into(events, entry.scope):
                    self._emit(served)
                    return True
                continue
            key = ("row", entry.model, entry.object_id)
            if key in served:
                served.move_to_end(key)
            elif entry.model in self.synced:
                if self.budget == 0:
                    self._emit(served)
                    return True
                served[key] = (entry.model, entry.object_id)
                self._spend(1)
            self.state["p"] = [position.xid, position.seq]
        # The end: on to the last entry below the watermark, those of scopes the person isn't in too.
        position = max(position, last_position(self.below) or position)
        self.state["p"] = [position.xid, position.seq]
        self._emit(served)
        return False

    def _snapshot_into(self, changes, scope):
        """
        Opens the snapshot of the scope just granted, its changes into `changes` - True when rows of it are left for
        the next page, which goes on from the grant.
        """
        kept, self.changes = self.changes, changes
        try:
            self._open(_snapshot(scope=scope))
            return self._serve_snapshot()
        finally:
            self.changes = kept

    def _emit(self, served):
        ids = {}
        for key, served_as in served.items():
            if key[0] == "row":
                ids.setdefault(served_as[0], []).append(served_as[1])
        current = {name: self.reader(name).changes(each) for name, each in ids.items()}
        for key, served_as in served.items():
            if key[0] == "scope":
                self.changes.extend(served_as)
                continue
            name, object_id = served_as
            self.changes.append(current[name].get(object_id) or {"op": "delete", "model": name, "id": object_id})
