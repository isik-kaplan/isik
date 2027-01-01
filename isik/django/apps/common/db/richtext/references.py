"""
References in a rich text document - an inline `reference` node naming one row of a registered model,
`{"type": "reference", "attrs": {"kind": "document", "id": "...", "show": "link", "text": "Privacy Policy"}}`:

    @referenceable("document", label=_("Document"))
    class DocumentReference(Reference):
        model = Document
        search = ["title", "key"]
        shows = {
            "link": Show(lambda document: Link(document.title, document.url), label=_("Title, linked")),
            "version": Show(lambda document: document.current_version().label, label=_("Version number")),
        }

    body = RichTextField(references=["document", Referenced("person", mention="+")], snapshot_when=...)

A `Reference` is the kind's declaration, each part a default a subclass replaces:

- `model`, and who finds which of its rows: `queryset(user)` - unset, nobody - or `viewset`, a viewset of the
  project's own whose `list` is asked as the user, its permissions, its `get_queryset()`, its filters and its
  `search_fields` deciding; `filters` fixes some of that viewset's filters. `search` - field names - is searched
  where given.
- `shows` - each way a row is shown, by key, a `Show` of a function of the row giving its text or a `Link(text,
  href)` - a bare function is a `Show` labelled by its name. The first is the default.
- `mention` - how a writer types one: `"@"`, `Mention("[[", closes="]]")`, or a list of them.
- `typed` - a `Typed`, or a list of them: a pattern that, typed whole, names a row without a pick, the row looked up
  in a field - `Typed(r"ORD-([0-9]+)", field="number")` - or by `find(rows, texts)`. See `typed`.
- `visible(reader, targets)` - which of the rows a reader may see shown, by default those they may find - or
  `visible_to(reader, target)` for one at a time. A reader who may not gets the node's last known text, unlinked -
  or `hidden_text`, where that is set, so a confidential title never reaches them.
- `resolve(ids)` - the rows of `ids`, one query for a whole document. `text(target)` - a row's text in a search.

The document holds each reference's kind, id, show and last known text, and nothing else: a writer's text is
replaced with the row's on save by `prepared_value()`, which also refuses naming a row the writer may not find -
the rich text serializer field does both. A frozen show - one of a field with `snapshot_when`, unless it says
`frozen=False` - keeps its text and address as they were the moment its row froze.

Where a row's references find their rows - a schema, a tenant - is
`ISIK['DJANGO']['RICHTEXT']['REFERENCES_WHERE'](row)`, and `REFERENCES_ENTER(where)` the context manager reading
there: reading, saving, freezing and the actions enter the holding row's where around reading its targets. One
raising `TargetsGone` as it's entered makes that where's rows found nowhere. What has no row - a writer's search, a
new row's save - reads where the code already is.

Kinds are registered as the module `ISIK['DJANGO']['RICHTEXT']['REFERENCES']` names is imported, once every app is
ready.
"""

import base64
import binascii
import inspect
import re
import unicodedata
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from django.apps import apps
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.db import models
from django.dispatch import Signal
from django.http import Http404, HttpRequest, QueryDict
from django.utils import translation
from django.utils.module_loading import import_string

from isik._internal.translation import gettext as _
from isik.django.apps.common.db.richtext.typed import Typed, typed_of
from isik.django.conf import django_setting


NODE = "reference"
ATTRS = ("kind", "id", "show", "text")
KIND = re.compile(r"[a-z][a-z0-9_]*")

# Every kind registered - see `RichTextField(references=...)`.
EVERY_REFERENCE = "__every__"

# kind: the Reference declaring it.
references = {}

# Sent beside a reference's actions, as each runs - `sender` its `Reference`, with `target` and `by`.
referenced = Signal()
no_longer_referenced = Signal()


class TargetsGone(Exception):
    """Raised by `REFERENCES_ENTER`'s context manager as it's entered: the rows there are found nowhere."""


def _hook(key):
    value = django_setting("RICHTEXT", key)
    return import_string(value) if isinstance(value, str) else value


def where_of(row):
    """Where `row`'s references find their rows - `REFERENCES_WHERE(row)`; None, where the code already is."""
    hook = _hook("REFERENCES_WHERE")
    return None if hook is None or row is None else hook(row)


@contextmanager
def targets_in(where):
    """
    Reads inside `where` - `REFERENCES_ENTER(where)` entered, for a where not None. Yields whether its rows are
    there: False where entering raised `TargetsGone`.
    """
    with ExitStack() as stack:
        there = True
        if where is not None:
            try:
                stack.enter_context(_hook("REFERENCES_ENTER")(where))
            except TargetsGone:
                there = False
        yield there


class Moment(Enum):
    """When a reference's actions run for a row: as it's saved, or once its field has frozen."""

    SAVE = "save"
    SNAPSHOT = "snapshot"


class OnDelete(Enum):
    """What deleting a row a text names does: nothing - the text keeps its last known text - or refused."""

    KEEP = "keep"
    REFUSE = "refuse"


@dataclass(frozen=True)
class By:
    """Who an action is for: the `row` whose rich text `field` names the target, saved by `user` - None for none."""

    row: object
    field: object
    user: object


_acting = ContextVar("isik_references_acting", default=None)


@contextmanager
def acting(user):
    """Saves inside it are `user`'s - the `by.user` of the actions they set off, and their uses' `named_by`."""
    token = _acting.set(user)
    try:
        yield user
    finally:
        _acting.reset(token)


def acting_user():
    """The user saves are being made by - see `acting()` - None outside it."""
    return _acting.get()


@dataclass(frozen=True)
class Link:
    """A show's text, linked to `href` - an http(s) address, or a path of this site."""

    text: str
    href: str


@dataclass(frozen=True)
class Mention:
    """How a reference is typed in an editor - a literal opening, and a literal closing where it has one."""

    opens: str
    closes: str | None = None


class Show:
    """
    One way a reference shows its row - `value`, a function of the row giving its text or a `Link`, None where it has
    none yet. `frozen` - unset, frozen where its field freezes; False, always the row's as it is now.
    """

    def __init__(self, value, *, label=None, frozen=None):
        if not callable(value):
            raise ImproperlyConfigured(
                _("A show is a function of the row giving its text or a Link - not %(value)r.") % {"value": value}
            )
        self.value = value
        self.label = label if label is not None else getattr(value, "__name__", "").replace("_", " ")
        self.frozen = frozen

    def __repr__(self):
        return f"Show({self.label!r})"


class Referenced:
    """
    A field's own terms for one kind it takes: `mention` and `typed` instead of the kind's, `filters` fixed on top
    of the kind's, and `narrow(queryset, user)` - the rows the writer may find, narrowed for this field.
    """

    def __init__(self, kind, *, mention=None, typed=None, filters=None, narrow=None):
        self.kind = kind
        self.mention = mention
        self.typed = typed
        self.filters = dict(filters or {})
        self.narrow = narrow

    def __repr__(self):
        return f"Referenced({self.kind!r})"


def mentions_of(mention):
    """`mention` - a string, a `Mention`, or a list of them - as a list of `Mention`s."""
    given = mention if isinstance(mention, (list, tuple)) else [mention]
    return [each if isinstance(each, Mention) else Mention(each) for each in given]


class Reference:
    """A kind of row a document can name - see the module."""

    kind = None
    label = None
    model = None
    viewset = None
    filters = {}
    search = None
    shows = {}
    mention = "@"
    typed = None
    hidden_text = None
    when = None
    act_again = False
    on_delete = OnDelete.KEEP

    def __repr__(self):
        return f"<Reference {self.kind}>"

    def when_referenced(self, target, by):
        """Runs once a row's text names `target` - see `when` and `act_again` - after the save commits."""

    def when_no_longer_referenced(self, target, by):
        """Runs once a row's text stops naming `target` it had acted on, after the save commits."""

    def acts(self):
        """Whether it declares what only kept uses do - actions, when they run, or what deleting a target does."""
        return (
            type(self).when_referenced is not Reference.when_referenced
            or type(self).when_no_longer_referenced is not Reference.when_no_longer_referenced
            or self.when is not None
            or self.act_again
            or self.on_delete is not OnDelete.KEEP
        )

    def declared(self, name):
        """Its `name` as declared - a function given as `when` or `on_delete` is one of the row, not a method."""
        value = inspect.getattr_static(self, name)
        return value.__func__ if isinstance(value, staticmethod) else value

    def moment(self, field):
        """When its actions run for `field`'s rows - its `when`, else the field's snapshot where it has one."""
        when = self.declared("when")
        if when is not None:
            return when
        return Moment.SNAPSHOT if field.snapshot_when is not None else Moment.SAVE

    def due(self, field, row):
        """Whether its "referenced" action runs for `row`'s `field` now."""
        moment = self.moment(field)
        if moment is Moment.SAVE:
            return True
        if moment is Moment.SNAPSHOT:
            return getattr(row, field.snapshot_name) is not None
        return bool(moment(row))

    @property
    def target_model(self):
        """The model it names rows of - its `model`, else its viewset's queryset's."""
        if self.model is not None:
            return self.model
        queryset = getattr(self.viewset, "queryset", None)
        return None if queryset is None else queryset.model

    def queryset(self, user):
        """The rows `user` may find - None leaves it to `viewset`, and without one nobody finds any."""
        return None

    def finds_by_queryset(self):
        return type(self).queryset is not Reference.queryset

    def declared_shows(self):
        """Its shows, by key - each a `Show`."""
        return {key: show if isinstance(show, Show) else Show(show) for key, show in self.shows.items()}

    def mentions(self):
        return mentions_of(self.mention)

    def matching(self, rows, q):
        """`rows` that a search for `q` finds - by default, those holding it in one of `search`'s fields."""
        matched = models.Q()
        for name in self.search or ():
            matched |= models.Q(**{f"{name}__icontains": q})
        return rows.filter(matched)

    def searches_itself(self):
        """Whether it searches its rows itself - given `search`, or its own `matching()` - rather than its viewset."""
        return self.search is not None or type(self).matching is not Reference.matching

    def resolve(self, ids):
        """{str(pk): row} of the rows of `ids` that exist."""
        key = self.target_model._meta.pk
        valid = []
        for each in ids:
            try:
                valid.append(key.to_python(each))
            except ValidationError:
                continue
        return {str(row.pk): row for row in self.target_model._default_manager.filter(pk__in=valid)}

    def text(self, target):
        """`target`'s text in a search's results - its first show's, else the row as a string."""
        shows = list(self.declared_shows().values())
        if shows:
            shown = shows[0].value(target)
            if shown is not None:
                return shown.text if isinstance(shown, Link) else str(shown)
        return str(target)

    def hint(self, target):
        """A second line telling `target` apart from another of the same text - None for none."""
        return None

    def visible(self, reader, targets, *, auth=None, base=None):
        """
        The pks (as strings) of `targets` that `reader` - a user, maybe anonymous - may see shown; `auth` and `base`,
        the asking request's, for the viewset asked - see `findable()`.
        """
        if type(self).visible_to is not Reference.visible_to:
            return {str(target.pk) for target in targets if self.visible_to(reader, target)}
        if not targets:
            return set()
        found = findable(self, reader, ids=[target.pk for target in targets], auth=auth, base=base)
        return {str(pk) for pk in found.values_list("pk", flat=True)}

    def visible_to(self, reader, target):
        """Whether `reader` may see `target` shown - by default, whether they may find it."""
        return str(target.pk) in self.visible(reader, [target])


def referenceable(kind, *, label):
    """Registers the `Reference` subclass it decorates as the kind `kind`, labelled `label`."""

    def register(cls):
        if not isinstance(kind, str) or not KIND.fullmatch(kind):
            raise ImproperlyConfigured(
                _("A reference's kind is a lowercase letter and then lowercase letters, digits and _ - not %(kind)r.")
                % {"kind": kind}
            )
        if kind in references:
            raise ImproperlyConfigured(_("Two references are registered as %(kind)s.") % {"kind": kind})
        cls.kind = kind
        cls.label = label
        references[kind] = cls()
        return cls

    return register


def safe_href(href, where):
    """`href`, refused unless an http(s) address or a path of this site."""
    if isinstance(href, str) and not any(unicodedata.category(each)[0] in ("C", "Z") for each in href):
        if href.startswith("/") and not href.startswith("//") and "\\" not in href:
            return href
        parts = urlsplit(href)
        if parts.scheme in ("http", "https") and parts.netloc and "\\" not in href:
            return href
    raise ImproperlyConfigured(
        _("%(where)s links to %(href)r - a link is an http(s) address or a path of this site.")
        % {"where": where, "href": href}
    )


def shown(reference, key, target):
    """`target` shown as `reference`'s show `key` - `{"text", "href"}`, or None where it shows nothing yet."""
    value = reference.declared_shows()[key].value(target)
    if value is None:
        return None
    if isinstance(value, Link):
        return {"text": str(value.text), "href": safe_href(value.href, f"{reference.kind}'s show {key}")}
    return {"text": str(value), "href": None}


# Nodes.


def walk(node, visit):
    visit(node)
    for child in node.get("content") or ():
        walk(child, visit)


def node_name(field):
    """The reference node's name in `field`'s format."""
    return field.format.names[NODE]


def nodes_of(doc, name):
    """Each node of `doc` called `name` - a reference's, see `node_name()` - in order."""
    found = []
    walk(doc, lambda node: node.get("type") == name and found.append(node))
    return found


def key_of(node):
    attrs = node.get("attrs") or {}
    return attrs.get("kind"), attrs.get("id"), attrs.get("show")


def with_texts(node, text_of, name):
    """`node` with each reference's - each node called `name` - `text` `text_of(its (kind, id, show))`."""
    node = dict(node)
    if node.get("type") == name:
        attrs = dict(node["attrs"])
        attrs["text"] = text_of(key_of(node))
        node["attrs"] = attrs
    if isinstance(node.get("content"), list):
        node["content"] = [with_texts(child, text_of, name) for child in node["content"]]
    return node


def refusal(message, code, kind, id, **more):
    """A reference's refusal - `message` formatted by its params, the reference's `kind` and `id` and `more`."""
    return ValidationError(message, code=code, params={"kind": kind, "id": id, **more})


# A field's kinds.


def taken(field):
    """{kind: `Referenced`} of the kinds `field` takes, registered ones only."""
    given = field.reference_kinds
    if given == EVERY_REFERENCE:
        given = list(references)
    terms = {}
    for each in given:
        each = each if isinstance(each, Referenced) else Referenced(each)
        if each.kind in references:
            terms[each.kind] = each
    return terms


def field_mentions(reference, terms):
    return mentions_of(terms.mention) if terms.mention is not None else reference.mentions()


def field_typed(reference, terms):
    """The `Typed`s a field's writer types `reference`'s rows by - its `terms`' own, else the kind's."""
    return typed_of(terms.typed if terms.typed is not None else reference.typed)


def typed_matches(field, texts, user, *, auth=None, base=None):
    """
    {text: (kind, row)} of each of `texts` that names exactly one row `user` may find, through a `Typed` of a kind
    `field` takes - one matching it whole. A text naming no row, several, or rows of two kinds is left out.
    """
    named = {}
    for kind, terms in taken(field).items():
        reference = references[kind]
        for typed in field_typed(reference, terms):
            matches = {}
            for text in texts:
                match = typed.compiled.fullmatch(text) if "\x00" not in text else None
                if match is not None:
                    matches[text] = match
            if not matches:
                continue
            rows = findable(reference, user, terms=terms, auth=auth, base=base)
            for text, row in typed.pairs(rows, matches):
                named.setdefault(text, {})[(kind, str(row.pk))] = row
    found = {}
    for text in texts:
        rows = named.get(text, {})
        if len(rows) == 1:
            (((kind, _id), row),) = rows.items()
            found[text] = (kind, row)
    return found


def node_problems(field, doc):
    """What's wrong with `doc`'s reference nodes for `field`, as `ValidationError`s - their shape, kind and show."""
    problems = []
    terms = taken(field)
    for node in nodes_of(doc, node_name(field)):
        attrs = node.get("attrs") or {}
        kind, id, show = attrs.get("kind"), attrs.get("id"), attrs.get("show")
        extra = sorted(set(attrs) - set(ATTRS))
        if extra:
            problems.append(
                refusal(
                    _("A reference holds kind, id, show and text - not %(attrs)s."),
                    "invalid_reference",
                    kind,
                    id,
                    attrs=", ".join(extra),
                )
            )
        elif not isinstance(id, str) or not id or not isinstance(attrs.get("text", ""), (str, type(None))):
            problems.append(refusal(_("A reference's id and text are strings."), "invalid_reference", kind, id))
        elif kind not in terms:
            problems.append(
                refusal(_("%(field)s takes no reference of %(kind)r."), "unknown_kind", kind, id, field=field.name)
            )
        elif show not in references[kind].declared_shows():
            problems.append(
                refusal(
                    _("A %(kind)s is shown no way called %(show)r."),
                    "unknown_show",
                    kind,
                    id,
                    show=show,
                )
            )
    return problems


# Finding.


class _Hidden(Exception):
    """The viewset refused the asking user - nothing found."""


# What a search's request holds of its own - everything else of the asking request, what middleware set included,
# it carries over.
_ITS_OWN = frozenset(
    {
        "method",
        "POST",
        "FILES",
        "_post",
        "_files",
        "_body",
        "_stream",
        "_read_started",
        "environ",
        "content_type",
        "content_params",
        # A test client's forced login - the search is the given user's.
        "_force_auth_user",
        "_force_auth_token",
    }
)


def _viewset_rows(reference, user, *, auth=None, params=None, base=None):
    """
    The rows `reference`'s viewset lists for `user`, asked as its `list` with the query `params` - its `initial()`
    run but its throttles, its permissions and its filters deciding. Raises `_Hidden` where it refuses the user.
    """
    from rest_framework.exceptions import NotAuthenticated, NotFound, PermissionDenied
    from rest_framework.request import ForcedAuthentication

    http = HttpRequest()
    http.method = "GET"
    if base is not None:
        http.__dict__.update({name: value for name, value in vars(base).items() if name not in _ITS_OWN})
        http.META = dict(base.META)
        http.path = http.path_info = base.path
        http.resolver_match = base.resolver_match
    http.GET = QueryDict(mutable=True)
    for name, value in (params or {}).items():
        http.GET.setlist(name, value if isinstance(value, list) else [value])
    view = reference.viewset()
    view.action_map = {"get": "list"}
    view.kwargs = dict(http.resolver_match.kwargs) if http.resolver_match is not None else {}
    view.get_authenticators = lambda: [ForcedAuthentication(user, auth)]
    # The search's own throttles hold - not the viewset's.
    view.throttle_classes = ()
    request = view.initialize_request(http)
    view.request = request
    try:
        view.initial(request)
        return view, view.filter_queryset(view.get_queryset())
    except (NotFound, PermissionDenied, NotAuthenticated, Http404, DjangoPermissionDenied) as refused:
        raise _Hidden from refused
    except KeyError as missing:
        raise ImproperlyConfigured(
            _(
                "%(viewset)s reads %(key)s from its address, which a reference's search has none of - a viewset "
                "under another's address is named by queryset(user) instead."
            )
            % {"viewset": reference.viewset.__name__, "key": missing}
        ) from missing


def search_backend(viewset):
    """The `SearchFilter` among `viewset`'s filter backends - None for none."""
    from rest_framework.filters import SearchFilter

    return next((each for each in viewset.filter_backends if issubclass(each, SearchFilter)), None)


def filterset_of(view, queryset):
    """The filterset class `view` filters `queryset` by - None where none of its backends is django-filter's."""
    from django_filters.rest_framework import DjangoFilterBackend

    backend = next((each for each in view.filter_backends if issubclass(each, DjangoFilterBackend)), None)
    return None if backend is None else backend().get_filterset_class(view, queryset)


def fixed_filters(reference, terms=None):
    return {**reference.filters, **(terms.filters if terms is not None else {})}


def findable(reference, user, *, terms=None, q=None, filters=None, ids=None, auth=None, base=None):
    """
    The rows of `reference` `user` may find, through `terms` (a field's `Referenced`) - searched for `q`, narrowed by
    the writer's `filters` and to `ids` where given. None of them where its viewset refuses the user.
    """
    user = user if user is not None else AnonymousUser()
    itself = reference.searches_itself()
    if reference.finds_by_queryset():
        rows = reference.queryset(user)
    elif reference.viewset is not None:
        params = {**(filters or {}), **fixed_filters(reference, terms)}
        if q and not itself:
            params[search_backend(reference.viewset).search_param] = q
        try:
            _view, rows = _viewset_rows(reference, user, auth=auth, params=params, base=base)
        except _Hidden:
            return reference.target_model._default_manager.none()
    else:
        return reference.target_model._default_manager.none()
    if q and itself:
        rows = reference.matching(rows, q)
    if terms is not None and terms.narrow is not None:
        rows = terms.narrow(rows, user)
    if ids is not None:
        key = reference.target_model._meta.pk
        valid = []
        for each in ids:
            try:
                valid.append(key.to_python(each))
            except ValidationError:
                continue
        rows = rows.filter(pk__in=valid)
    return rows


def writer_filters(reference, user, terms=None, *, auth=None, base=None):
    """
    {name: `{"label", "type", "multiple", "choices"}`} of the filters a writer may pass for `reference` - its viewset's
    filterset's, less those it and the field fix. None where the viewset refuses the user. See `filter_terms()`.
    """
    if reference.viewset is None or reference.finds_by_queryset():
        return {}
    try:
        view, rows = _viewset_rows(reference, user if user is not None else AnonymousUser(), auth=auth, base=base)
    except _Hidden:
        return None
    filterset = filterset_of(view, rows)
    if filterset is None:
        return {}
    fixed = fixed_filters(reference, terms)
    built = filterset(request=view.request)
    return {name: filter_terms(each) for name, each in built.filters.items() if name not in fixed}


class ReferenceFilterType(models.TextChoices):
    """How a writer's control for a filter is drawn - see `filter_terms()`."""

    CHOICE = "choice", _("Choice")
    BOOLEAN = "boolean", _("Boolean")
    TEXT = "text", _("Text")


def filter_terms(each):
    """
    A filter's terms for a writer's control - its `label`; its `type`, a `ReferenceFilterType`; whether it takes
    `multiple` values; and its `choices`, `[{"value", "label"}]`, for a choice of its own declaring - None for any
    other, those of rows (a model's, or every value a column holds) among them.
    """
    from django_filters import filters

    label = str(each.label)
    multiple = isinstance(each, filters.MultipleChoiceFilter)
    of_rows = (
        filters.ModelChoiceFilter,
        filters.ModelMultipleChoiceFilter,
        filters.AllValuesFilter,
        filters.AllValuesMultipleFilter,
    )
    if isinstance(each, of_rows):
        return {"label": label, "type": ReferenceFilterType.CHOICE, "multiple": multiple, "choices": None}
    if isinstance(each, (filters.ChoiceFilter, filters.TypedChoiceFilter, filters.MultipleChoiceFilter)):
        choices = []
        for value, text in each.field.choices:
            pairs = text if isinstance(text, list) else [(value, text)]
            choices.extend({"value": str(one), "label": str(said)} for one, said in pairs if one != "")
        return {"label": label, "type": ReferenceFilterType.CHOICE, "multiple": multiple, "choices": choices}
    kind = ReferenceFilterType.BOOLEAN if isinstance(each, filters.BooleanFilter) else ReferenceFilterType.TEXT
    return {"label": label, "type": kind, "multiple": False, "choices": None}


# Cursors over pk.


def cursor_of(pk):
    return base64.urlsafe_b64encode(str(pk).encode()).decode().rstrip("=")


def after_cursor(cursor):
    """The pk `cursor` follows - ValueError for one that isn't a cursor."""
    try:
        # Padding past what it needs is ignored.
        return base64.urlsafe_b64decode(cursor + "==").decode()
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise ValueError from error


# Saving.


def in_language(field, row):
    """Where `row`'s shows are worked out: `field`'s `language` of the row, else the active one."""
    if row is None or field.language is None:
        return nullcontext()
    return translation.override(field.language(row))


def prepared_value(field, value, user, *, stored=None, auth=None, base=None, row=None):
    """
    `value` - a rich text value of `field` - with each reference's text the row's, as `user` saves it over `stored`
    (the row's value before, None for a new row) in `row`'s language - see `in_language()`. Raises `ValidationError`
    for each reference new to it - a (kind, id, show) `stored` hasn't - that `user` may not find. One `user` may not
    find, already in `stored`, keeps its text.
    """
    with in_language(field, row), targets_in(where_of(row)) as there:
        return _prepared(field, value, user, stored=stored, auth=auth, base=base, there=there)


def _prepared(field, value, user, *, stored, auth, base, there):
    if value is None or not field.takes_references:
        return value
    name = node_name(field)
    doc = field.doc(value)
    before = {}
    if stored is not None:
        for node in nodes_of(field.doc(stored), name):
            before.setdefault(key_of(node), (node.get("attrs") or {}).get("text"))
    terms = taken(field)
    by_kind = {}
    for node in nodes_of(doc, name):
        kind, id, _show = key_of(node)
        by_kind.setdefault(kind, set()).add(id)
    found, problems = {}, []
    for kind, ids in by_kind.items():
        reference = references[kind]
        rows = findable(reference, user, terms=terms[kind], ids=sorted(ids), auth=auth, base=base) if there else ()
        found[kind] = {str(row.pk): row for row in rows}
    texts = {}
    for node in nodes_of(doc, name):
        key = kind, id, show = key_of(node)
        if key in texts:
            continue
        target = found[kind].get(str(normalized_id(references[kind], id)))
        if target is None:
            if key not in before:
                problems.append(refusal(_("There's no %(kind)s %(id)s to name."), "reference_not_found", kind, id))
            texts[key] = before.get(key)
        else:
            seen = shown(references[kind], show, target)
            texts[key] = seen["text"] if seen is not None else before.get(key) or ""
    if problems:
        raise ValidationError(problems)
    return field.wrap(with_texts(doc, texts.__getitem__, name))


def normalized_id(reference, id):
    """`id` as `reference`'s model's key writes it - as given where it's none."""
    try:
        return reference.target_model._meta.pk.to_python(id)
    except ValidationError:
        return id


def frozen_references(field, row):
    """
    `row`'s frozen shows, as they'd freeze now in its language - `[{kind, id, show, text, href}]` - refused with
    `nothing_to_freeze` for one with nothing to show yet.
    """
    with in_language(field, row), targets_in(where_of(row)) as there:
        return _frozen(field, row, there)


def _frozen(field, row, there):
    name = node_name(field)
    value = getattr(row, field.attname)
    if value is None:
        return []
    terms = taken(field)
    keys = []
    for node in nodes_of(field.doc(value), name):
        key = key_of(node)
        if key not in keys and key[0] in terms and references[key[0]].declared_shows().get(key[2]):
            if references[key[0]].declared_shows()[key[2]].frozen is not False:
                keys.append(key)
    targets = {}
    for kind in {key[0] for key in keys}:
        ids = sorted({key[1] for key in keys if key[0] == kind})
        targets[kind] = references[kind].resolve(ids) if there else {}
    frozen, problems = [], []
    for kind, id, show in keys:
        target = targets[kind].get(str(normalized_id(references[kind], id)))
        try:
            seen = None if target is None else shown(references[kind], show, target)
        except ImproperlyConfigured:
            raise
        except Exception:
            seen = None
        if seen is None:
            problems.append(
                refusal(
                    _("The %(kind)s %(id)s has nothing to show as %(show)s yet, so it can't freeze."),
                    "nothing_to_freeze",
                    kind,
                    id,
                    show=show,
                )
            )
        else:
            frozen.append({"kind": kind, "id": id, "show": show, **seen})
    if problems:
        raise ValidationError(problems)
    return frozen


def named(field, row):
    """{(kind, target id as its key writes it)} of the rows `row`'s `field` names - of kinds the field takes."""
    value = getattr(row, field.attname)
    if value is None:
        return set()
    terms = taken(field)
    return {
        (kind, str(normalized_id(references[kind], id)))
        for kind, id, _show in map(key_of, nodes_of(field.doc(value), node_name(field)))
        if kind in terms
    }


# Reading.


def resolved_references(field, row, reader, value=None, *, auth=None, base=None):
    """
    Each reference of `row`'s `field` - or of `value` - as `reader` sees it, in `row`'s language:
    `[{kind, id, show, text, href, hidden}]`, one per distinct (kind, id, show). `auth` and `base` - the asking
    request's - go to each reference's `visible()`.
    """
    return resolve_page([(field, row, value)], reader, auth=auth, base=base)[0]


def resolve_page(entries, reader, *, auth=None, base=None):
    """
    `resolved_references()` of each `(field, row)` - or `(field, row, value)` - of `entries`, in their order: each
    kind's rows found and checked for `reader` once for all the rows of one where - see `where_of()` - each row read in
    its own language. `auth` and `base` - the asking request's - go to each reference's `visible()`.
    """
    reader = reader if reader is not None else AnonymousUser()
    named = [(entry[0], entry[1], _named_in(*entry)) for entry in entries]
    groups = {}
    for index, (_field, row, _each) in enumerate(named):
        groups.setdefault(where_of(row), []).append(index)
    page = [None] * len(named)
    for where, indexes in groups.items():
        with targets_in(where) as there:
            targets, visible = _found(reader, [named[index][2] for index in indexes], there, auth=auth, base=base)
            for index in indexes:
                field, row, each = named[index]
                with in_language(field, row):
                    page[index] = _entries(*each, targets, visible)
    return page


def _found(reader, named, there, *, auth, base):
    # Each kind's rows the keys `named` name, and which of them `reader` may see - none where they aren't `there`.
    wanted = {}
    for keys, _stored, _frozen in named:
        for kind, id, _show in keys:
            if kind in references:
                wanted.setdefault(kind, set()).add(id)
    targets, visible = {}, {}
    for kind, ids in wanted.items():
        reference = references[kind]
        targets[kind] = reference.resolve(sorted(ids)) if there else {}
        shown = list(targets[kind].values())
        visible[kind] = reference.visible(reader, shown, auth=auth, base=base) if there else set()
    return targets, visible


def _named_in(field, row, value=None):
    # The (kind, id, show) keys its document names, in order, each one's stored text, and its frozen ones.
    value = getattr(row, field.attname) if value is None and row is not None else value
    keys, stored, frozen = [], {}, {}
    if value is None:
        return keys, stored, frozen
    for node in nodes_of(field.doc(value), node_name(field)):
        key = key_of(node)
        if key not in stored:
            keys.append(key)
            stored[key] = (node.get("attrs") or {}).get("text") or ""
    snapshot = getattr(row, field.snapshot_name, None)
    for each in (snapshot or {}).get("references", ()):
        frozen[(each["kind"], each["id"], each["show"])] = each
    return keys, stored, frozen


def _entries(keys, stored, frozen, targets, visible):
    entries = []
    for key in keys:
        kind, id, show = key
        reference = references.get(kind)
        target = targets[kind].get(str(normalized_id(reference, id))) if reference is not None else None
        entry = {"kind": kind, "id": id, "show": show, "text": stored[key], "href": None, "hidden": False}
        seen = target is not None and str(target.pk) in visible[kind]
        if not seen and reference is not None and reference.hidden_text is not None:
            entry.update(text=str(reference.hidden_text), hidden=True)
        elif key in frozen:
            # Its words as they froze, gone target or not - its address only while the reader may follow it.
            entry.update(text=frozen[key]["text"], href=frozen[key]["href"] if seen else None)
        elif seen and show in reference.declared_shows():
            seen = shown(reference, show, target)
            if seen is not None:
                entry.update(seen)
        entries.append(entry)
    return entries


def as_read(field, value, entries):
    """`value` with each reference's text the one `entries` give its reader."""
    if value is None:
        return value
    texts = {(each["kind"], each["id"], each["show"]): each["text"] for each in entries}
    return {**value, "doc": with_texts(field.doc(value), texts.__getitem__, node_name(field))}


# Checks.


def mention_problems(where, mentions):
    """What's wrong with `mentions` - typed by whoever writes - one sentence each."""
    problems = []
    for mention in mentions:
        opens, closes = mention.opens, mention.closes
        if not isinstance(opens, str) or not opens or any(each.isspace() for each in opens):
            problems.append(
                _("%(where)s opens a mention with %(opens)r - one or more signs, no space.")
                % {"where": where, "opens": opens}
            )
        elif opens.startswith("{{"):
            problems.append(
                _("%(where)s opens a mention with %(opens)r - {{ opens a variable.") % {"where": where, "opens": opens}
            )
        if closes is not None and (not isinstance(closes, str) or not closes or any(each.isspace() for each in closes)):
            problems.append(
                _("%(where)s closes a mention with %(closes)r - one or more signs, no space.")
                % {"where": where, "closes": closes}
            )
        elif closes == "}}":
            problems.append(_("%(where)s closes a mention with }} - it closes a variable.") % {"where": where})
    return problems


def typed_problems(where, model, typed):
    """What's wrong with `typed` - a kind's or a field's - for rows of `model`, one sentence each."""
    problems = []
    for each in typed_of(typed):
        if not isinstance(each, Typed):
            problems.append(
                _("%(where)s types %(typed)r - a Typed, or a list of them.") % {"where": where, "typed": each}
            )
            continue
        if each.field is None:
            continue
        try:
            model._meta.get_field(each.field)
        except FieldDoesNotExist:
            problems.append(
                _("%(where)s looks %(pattern)r up in %(field)s, which %(model)s has no field for.")
                % {"where": where, "pattern": each.pattern, "field": each.field, "model": model._meta.label}
            )
    return problems


def _filter_problems(where, reference, names):
    if not names:
        return []
    if reference.viewset is None or reference.finds_by_queryset():
        return [_("%(where)s fixes filters, which only a viewset's search has.") % {"where": where}]
    view = reference.viewset()
    model = reference.target_model
    queryset = getattr(reference.viewset, "queryset", None)
    try:
        filterset = filterset_of(view, queryset if queryset is not None else model._default_manager.none())
    except Exception as error:
        return [_("%(where)s's viewset gives no filterset: %(error)s") % {"where": where, "error": error}]
    declared = set(filterset.base_filters) if filterset is not None else set()
    unknown = sorted(set(names) - declared)
    if unknown:
        return [
            _("%(where)s fixes filters %(viewset)s doesn't declare: %(names)s.")
            % {"where": where, "viewset": reference.viewset.__name__, "names": ", ".join(unknown)}
        ]
    return []


def where_problems():
    """What's wrong with `REFERENCES_WHERE` and `REFERENCES_ENTER`, one sentence each."""
    problems, given = [], {}
    for key in ("REFERENCES_WHERE", "REFERENCES_ENTER"):
        try:
            given[key] = _hook(key)
        except ImportError:
            problems.append(_("ISIK['DJANGO']['RICHTEXT']['%(key)s'] can't be imported.") % {"key": key})
            continue
        if given[key] is not None and not callable(given[key]):
            problems.append(_("ISIK['DJANGO']['RICHTEXT']['%(key)s'] isn't callable.") % {"key": key})
    if given.get("REFERENCES_WHERE") is not None and "REFERENCES_ENTER" in given and given["REFERENCES_ENTER"] is None:
        problems.append(_("ISIK['DJANGO']['RICHTEXT'] gives REFERENCES_WHERE and no REFERENCES_ENTER to read there."))
    return problems


def declaration_problems():
    """What's wrong with each registered reference, and with where they're read, one sentence each."""
    problems = where_problems()
    for kind, reference in sorted(references.items()):
        where = _("The reference %(kind)s") % {"kind": kind}
        model = reference.target_model
        if model is None:
            problems.append(
                _("%(where)s names no model - give it model, or a viewset with a queryset.") % {"where": where}
            )
            continue
        queryset = getattr(reference.viewset, "queryset", None)
        if reference.model is not None and queryset is not None and queryset.model is not reference.model:
            problems.append(
                _("%(where)s names %(model)s, and its viewset lists %(listed)s.")
                % {"where": where, "model": reference.model._meta.label, "listed": queryset.model._meta.label}
            )
        try:
            if not reference.declared_shows():
                problems.append(_("%(where)s shows its rows no way - give it shows.") % {"where": where})
        except ImproperlyConfigured as error:
            problems.append(f"{where}: {error}")
        problems.extend(mention_problems(where, reference.mentions()))
        problems.extend(typed_problems(where, model, reference.typed))
        for name in reference.search or ():
            try:
                model._meta.get_field(name.split("__")[0])
            except FieldDoesNotExist:
                problems.append(
                    _("%(where)s searches %(name)s, which %(model)s has no field for.")
                    % {"where": where, "name": name, "model": model._meta.label}
                )
        if reference.viewset is not None and not callable(getattr(reference.viewset, "list", None)):
            problems.append(
                _("%(where)s's viewset %(viewset)s has no list.")
                % {"where": where, "viewset": reference.viewset.__name__}
            )
        elif not reference.searches_itself() and reference.finds_by_queryset():
            problems.append(
                _("%(where)s finds rows by queryset(user) and searches nothing - give it search.") % {"where": where}
            )
        elif not reference.searches_itself() and reference.viewset is not None:
            if not getattr(reference.viewset, "search_fields", None) or search_backend(reference.viewset) is None:
                problems.append(
                    _(
                        "%(where)s searches nothing - give it search, or its viewset search_fields and a SearchFilter "
                        "backend."
                    )
                    % {"where": where}
                )
        problems.extend(_filter_problems(where, reference, reference.filters))
        problems.extend(_action_problems(where, reference))
    return problems


def _action_problems(where, reference):
    problems = []
    when, on_delete = reference.declared("when"), reference.declared("on_delete")
    if not (when is None or isinstance(when, Moment) or callable(when)):
        problems.append(
            _("%(where)s acts when %(when)r - a Moment, or a function of the row.") % {"where": where, "when": when}
        )
    if not (isinstance(on_delete, OnDelete) or callable(on_delete)):
        problems.append(
            _("%(where)s's on_delete is %(on_delete)r - an OnDelete, or a function of the target and its uses.")
            % {"where": where, "on_delete": on_delete}
        )
    if reference.acts() and not apps.is_installed("isik.django.apps.references"):
        problems.append(
            _("%(where)s acts on its uses, which only isik.django.apps.references in INSTALLED_APPS keeps.")
            % {"where": where}
        )
    return problems


def field_problems(where, field):
    """What's wrong with the rich text field `field`'s references, one sentence each."""
    problems = []
    given = field.reference_kinds
    if given != EVERY_REFERENCE:
        for each in given:
            kind = each.kind if isinstance(each, Referenced) else each
            if kind not in references:
                problems.append(
                    _("%(field)s takes the reference %(kind)r, which isn't registered.")
                    % {"field": where, "kind": kind}
                )
    terms = taken(field)
    every = []
    for kind, each in terms.items():
        mentions = field_mentions(references[kind], each)
        if each.mention is not None:
            problems.extend(mention_problems(f"{where} ({kind})", mentions))
        if references[kind].target_model is not None:
            problems.extend(typed_problems(f"{where} ({kind})", references[kind].target_model, each.typed))
        problems.extend(_filter_problems(f"{where} ({kind})", references[kind], each.filters))
        if references[kind].moment(field) is Moment.SNAPSHOT and field.snapshot_when is None:
            problems.append(
                _("%(field)s (%(kind)s) acts once the field freezes, and it never freezes - give it snapshot_when.")
                % {"field": where, "kind": kind}
            )
        every.extend(mentions)
    openings = {mention.opens for mention in every if isinstance(mention.opens, str) and mention.opens}
    for mention in every:
        clash = sorted(
            opens for opens in openings if isinstance(mention.closes, str) and mention.closes.startswith(opens)
        )
        if clash:
            problems.append(
                _("%(field)s closes a mention with %(closes)r, which opens one again (%(opens)s).")
                % {"field": where, "closes": mention.closes, "opens": ", ".join(clash)}
            )
    try:
        nodes = field.format.schema.nodes
    except Exception:
        return problems
    name = node_name(field)
    if name not in nodes:
        problems.append(
            _("%(field)s takes references, and its schema has no %(name)s node.") % {"field": where, "name": name}
        )
    return problems


def declaration_warnings():
    """Each registered reference nobody can find a row of - one sentence each."""
    return [
        _("The reference %(kind)s finds nothing for anyone - give it a viewset, or queryset(user).") % {"kind": kind}
        for kind, reference in sorted(references.items())
        if reference.viewset is None and not reference.finds_by_queryset()
    ]
