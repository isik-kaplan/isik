"""
Typed references - a pattern that, typed whole, names a row without a pick: `Typed(r"ORD-([0-9]+)", field="number")`.

A pattern runs in Python on the server and in JavaScript in the writer's editor, so it is held to what both read alike
and match fast: literals, classes (`[...]`, ranges and `^`), alternation, groups - numbered, or `(?:...)` - and
repeats, lazy ones too. No `.`, no class escapes such as `\\d`, no anchors, lookarounds, backreferences, named groups
or flags. It can't match empty text, and at each choice it makes - a repeat going on or stopping, which alternative it
is in - the next character decides, so a text is matched in time linear in its length. `javascript` is the pattern
rewritten for `new RegExp(javascript, "u")`, matched against a whole text.
"""

import re
from re import _constants as sre
from re import _parser

from django.core.exceptions import ImproperlyConfigured, ValidationError

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy


LAST = 0x10FFFF
CHARACTERS = (sre.LITERAL, sre.NOT_LITERAL, sre.IN)
REPEATS = (sre.MAX_REPEAT, sre.MIN_REPEAT)
REFUSED = {
    sre.ANY: gettext_lazy("a dot (.)"),
    sre.AT: gettext_lazy("an anchor"),
    sre.CATEGORY: gettext_lazy("a class escape such as \\d"),
    sre.ASSERT: gettext_lazy("a lookaround"),
    sre.ASSERT_NOT: gettext_lazy("a lookaround"),
    sre.GROUPREF: gettext_lazy("a backreference"),
    sre.GROUPREF_EXISTS: gettext_lazy("a conditional group"),
    sre.POSSESSIVE_REPEAT: gettext_lazy("a possessive repeat"),
    sre.ATOMIC_GROUP: gettext_lazy("an atomic group"),
}
# Escaped wherever they stand - each is syntax in a JavaScript pattern, and "-" in a class.
SYNTAX = set("^$\\.*+?()[]{}|/")


class Typed:
    """
    A pattern a writer types whole to name a row - `pattern`, and how its rows are found: `field`, a field of the
    kind's model its group 1 (or the whole match, without a group) is looked up in, or `find(rows, texts)`, giving a
    `(text, row)` pair for each row of `rows` - those the writer may find - a text of `texts` names.
    """

    def __init__(self, pattern, *, find=None, field=None):
        if (find is None) == (field is None):
            raise ImproperlyConfigured(_("A Typed finds its rows by find= or by field= - exactly one of them."))
        self.pattern = pattern
        self.javascript = javascript_of(pattern)
        self.compiled = re.compile(pattern)
        self.find = find
        self.field = field

    def __repr__(self):
        return f"Typed({self.pattern!r})"

    def pairs(self, rows, matches):
        """`(text, row)` for each row of `rows` a text names - `matches` {text: its match}."""
        if self.find is not None:
            return self.find(rows, list(matches))
        column = rows.model._meta.get_field(self.field)
        values = {}
        for text, match in matches.items():
            raw = match.group(1) if match.re.groups else match.group(0)
            try:
                values[text] = column.clean(raw, None)
            except ValidationError:
                continue
        if not values:
            return []
        found = {}
        for row in rows.filter(**{f"{self.field}__in": set(values.values())}):
            found.setdefault(getattr(row, column.attname), []).append(row)
        return [(text, row) for text, value in values.items() for row in found.get(value, ())]


def typed_of(typed):
    """`typed` - a `Typed`, a list of them, or None - as a list."""
    if typed is None:
        return []
    return list(typed) if isinstance(typed, (list, tuple)) else [typed]


def javascript_of(pattern):
    """`pattern` rewritten for JavaScript - refused unless it keeps to what the module says."""
    if not isinstance(pattern, str):
        raise ImproperlyConfigured(_("A typed pattern is a string - not %(pattern)r.") % {"pattern": pattern})
    try:
        parsed = _parser.parse(pattern)
    except re.error as error:
        raise ImproperlyConfigured(
            _("%(pattern)r is no pattern: %(error)s") % {"pattern": pattern, "error": error}
        ) from error
    try:
        if parsed.state.flags & ~sre.SRE_FLAG_UNICODE:
            raise _Refused(_("it sets flags"))
        if parsed.state.groupdict:
            raise _Refused(_("it names a group"))
        items = list(parsed)
        _check(items, [])
        if _first(items)[1]:
            raise _Refused(_("it can match empty text"))
    except _Refused as refused:
        raise ImproperlyConfigured(
            _("%(pattern)r can't be typed - %(why)s; see Typed.") % {"pattern": pattern, "why": refused.why}
        ) from None
    return _written(items)


class _Refused(Exception):
    def __init__(self, why):
        self.why = why


# Character sets, each a sorted list of (first, last) ranges apart from each other.


def _union(*sets):
    merged = []
    for first, last in sorted(each for ranges in sets for each in ranges):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _complement(ranges):
    left, start = [], 0
    for first, last in ranges:
        if first > start:
            left.append((start, first - 1))
        start = last + 1
    if start <= LAST:
        left.append((start, LAST))
    return left


def _overlap(one, other):
    return any(first <= last_other and first_other <= last for first, last in one for first_other, last_other in other)


def _characters(op, av):
    if op is sre.LITERAL:
        return [(av, av)]
    if op is sre.NOT_LITERAL:
        return _complement([(av, av)])
    ranges, negated = [], False
    for item, value in av:
        if item is sre.NEGATE:
            negated = True
        elif item is sre.LITERAL:
            ranges.append((value, value))
        elif item is sre.RANGE:
            ranges.append(value)
        else:
            raise _Refused(_("it uses %(what)s") % {"what": REFUSED[item]})
    ranges = _union(ranges)
    return _complement(ranges) if negated else ranges


# What a run of items starts with, and whether it can match nothing.


def _first(items):
    starts = []
    for op, av in items:
        chars, empty = _first_of(op, av)
        starts = _union(starts, chars)
        if not empty:
            return starts, False
    return starts, True


def _first_of(op, av):
    if op in CHARACTERS:
        return _characters(op, av), False
    if op is sre.SUBPATTERN:
        return _first(av[3])
    if op is sre.BRANCH:
        firsts = [_first(branch) for branch in av[1]]
        return _union(*(chars for chars, _empty in firsts)), any(empty for _chars, empty in firsts)
    if op in REPEATS:
        chars, empty = _first(av[2])
        return chars, empty or av[0] == 0
    raise _Refused(_("it uses %(what)s") % {"what": REFUSED[op]})


def _check(items, after):
    """Refuses `items` - followed by what starts with `after` - where the next character doesn't decide a choice."""
    for index, (op, av) in enumerate(items):
        starts, empty = _first(items[index + 1 :])
        follows = _union(starts, after) if empty else starts
        if op is sre.SUBPATTERN:
            if av[1] or av[2]:
                raise _Refused(_("it sets flags"))
            _check(av[3], follows)
        elif op is sre.BRANCH:
            seen = []
            for branch in av[1]:
                _check(branch, follows)
                chars, can_be_empty = _first(branch)
                chars = _union(chars, follows) if can_be_empty else chars
                if _overlap(seen, chars):
                    raise _Refused(_("two alternatives of %(part)s start alike") % {"part": _written_item(op, av)})
                seen = _union(seen, chars)
        elif op in REPEATS:
            low, high, body = av
            chars, empty = _first(body)
            _check(body, _union(chars, follows) if high > 1 else follows)
            if empty:
                raise _Refused(_("%(part)s repeats what can match empty text") % {"part": _written_item(op, av)})
            if low != high and _overlap(chars, follows):
                raise _Refused(
                    _("%(part)s starts like what follows it, so it can't tell where it stops")
                    % {"part": _written_item(op, av)}
                )
        else:
            _first_of(op, av)


# Written for JavaScript.


def _literal(code, in_class=False):
    character = chr(code)
    if character in SYNTAX or (in_class and character == "-"):
        return "\\" + character
    if 0x20 < code < 0x7F:
        return character
    return f"\\u{{{code:x}}}"


def _written(items):
    return "".join(_written_item(op, av) for op, av in items)


def _written_item(op, av):
    if op is sre.LITERAL:
        return _literal(av)
    if op is sre.NOT_LITERAL:
        return f"[^{_literal(av, True)}]"
    if op is sre.IN:
        written = []
        for item, value in av:
            if item is sre.NEGATE:
                written.append("^")
            elif item is sre.LITERAL:
                written.append(_literal(value, True))
            else:
                written.append(f"{_literal(value[0], True)}-{_literal(value[1], True)}")
        return f"[{''.join(written)}]"
    if op is sre.SUBPATTERN:
        # Python's parser keeps a group of its own only where it's numbered - or flagged, refused above.
        return f"({_written(av[3])})"
    if op is sre.BRANCH:
        return f"(?:{'|'.join(_written(branch) for branch in av[1])})"
    low, high, body = av
    repeated = _written(body)
    if not (len(body) == 1 and body[0][0] in (*CHARACTERS, sre.SUBPATTERN, sre.BRANCH)):
        repeated = f"(?:{repeated})"
    if low == high:
        bound = f"{{{low}}}"
    else:
        bound = f"{{{low},}}" if high is sre.MAXREPEAT else f"{{{low},{high}}}"
    return repeated + bound + ("?" if op is sre.MIN_REPEAT else "")
