"""
A project's CHANGELOG.md and its release notes, read, checked and rolled together.

- CHANGELOG.md is the developers' record, in Keep a Changelog 1.1's form: "## [Unreleased]" first, then
  "## [X.Y.Z] - YYYY-MM-DD" newest first, each release's "- " entries under "### Added" and the other KINDS.
- RELEASE_NOTES/<lang>.md is what people are shown, one file per language, en.md always: the same headings,
  with "- " notes straight under each release.

In both, a line indented two spaces carries on the entry above it, and link definitions and blank lines are
skipped. Anything else under a heading is refused with its line. Standard library only: a project's version
script runs it with no extras installed.
"""

import re
from datetime import date
from itertools import zip_longest

from isik._internal.translation import gettext as _


KINDS = ("added", "changed", "deprecated", "removed", "fixed", "security")
UNRELEASED = "Unreleased"
CHANGELOG = "CHANGELOG.md"
ENGLISH = "en"
# The longest release note Google Play takes.
STORE_LIMIT = 500

RELEASE = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>.+))?$")
SECTION = re.compile(r"^### (?P<kind>.+)$")
ENTRY = re.compile(r"^- (?P<text>.+)$")
CONTINUED = re.compile(r"^ {2,}(?P<text>\S.*)$")
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LINK_DEFINITION = re.compile(r"^\[[^\]]+\]: \S+$")

# Entries shown as plain text: links keep their words, code and emphasis lose their marks.
INLINE = [
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),
    (re.compile(r"`([^`]+)`"), r"\1"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])"), r"\1"),
    (re.compile(r"(?<!\w)_([^_\s][^_]*)_(?!\w)"), r"\1"),
]


def notes_file(lang):
    """The release notes file of `lang`, as messages name it."""
    return f"RELEASE_NOTES/{lang}.md"


def _at(file, line, message):
    if line is None:
        return _("%(file)s: %(message)s") % {"file": file, "message": message}
    return _("%(file)s line %(line)s: %(message)s") % {"file": file, "line": line, "message": message}


class ChangelogError(ValueError):
    """What's wrong with `file` - at `line`, where it's one line's fault, else None."""

    def __init__(self, message, *, file, line=None):
        super().__init__(_at(file, line, message))
        self.file = file
        self.line = line


def version_key(version):
    """`version`'s numbers, ordering versions as numbers - 1.10.0 after 1.9.0."""
    return tuple(int(part) for part in version.split("."))


def plain(text):
    """`text` without its Markdown marks: a link's words, code and emphasis unmarked."""
    for pattern, replacement in INLINE:
        text = pattern.sub(replacement, text)
    return text


def store_text(notes):
    """A release's notes as an app store takes them: a "• " line each."""
    return "\n".join("• " + note for note in notes)


def parse(text):
    """CHANGELOG.md's releases, [Unreleased] first - each `{version, date, sections: [{kind, entries}]}`, its
    sections in KINDS' order."""
    return [
        {
            "version": each["version"],
            "date": each["date"],
            "sections": [{"kind": kind, "entries": each["kinds"][kind]} for kind in KINDS if kind in each["kinds"]],
        }
        for each in _read(text, CHANGELOG, sectioned=True)
    ]


def parse_notes(text, lang=ENGLISH):
    """RELEASE_NOTES/<lang>.md's releases, [Unreleased] first - each `{version, date, notes}`."""
    return [
        {"version": each["version"], "date": each["date"], "notes": each["notes"]}
        for each in _read(text, notes_file(lang))
    ]


def shown_notes(text, lang=ENGLISH):
    """The released notes, newest first, as people read them: without [Unreleased], in plain text."""
    return [
        {**each, "notes": [plain(note) for note in each["notes"]]}
        for each in parse_notes(text, lang)
        if each["version"] != UNRELEASED
    ]


def _read(text, file, *, sectioned=False):
    releases, entries = [], None
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.rstrip()
        heading = RELEASE.match(line)
        if heading:
            release = _release(file, number, heading, releases)
            releases.append(release)
            entries = None if sectioned else release["notes"]
            continue
        if not releases or not line or LINK_DEFINITION.match(line):
            continue
        section = SECTION.match(line)
        if section and sectioned:
            kinds, heading_kind = releases[-1]["kinds"], section.group("kind")
            kind = heading_kind.strip().lower()
            if kind not in KINDS:
                raise ChangelogError(
                    _("%(kind)r isn't one of %(kinds)s") % {"kind": heading_kind, "kinds": ", ".join(KINDS)},
                    file=file,
                    line=number,
                )
            if kind in kinds:
                current = releases[-1]["version"]
                raise ChangelogError(
                    _("%(version)s has two %(kind)s sections") % {"version": current, "kind": kind},
                    file=file,
                    line=number,
                )
            entries = kinds[kind] = []
            continue
        entry, continued = ENTRY.match(line), CONTINUED.match(line)
        if entry and entries is not None:
            entries.append(entry.group("text").strip())
        elif continued and entries:
            entries[-1] += " " + continued.group("text")
        elif sectioned:
            raise ChangelogError(
                _("expected a '### Kind' heading, a '- ' entry or a blank line"), file=file, line=number
            )
        else:
            raise ChangelogError(_("expected a '- ' note or a blank line"), file=file, line=number)
    return releases


def _release(file, number, heading, releases):
    version, day = heading.group("version"), heading.group("date")
    made = {"version": version, "date": None, "kinds": {}, "notes": []}
    if version == UNRELEASED:
        if day is not None:
            raise ChangelogError(_("[Unreleased] takes no date"), file=file, line=number)
        if releases:
            raise ChangelogError(_("[Unreleased] comes before every release"), file=file, line=number)
        return made
    if not VERSION.match(version):
        raise ChangelogError(_("%(version)r isn't MAJOR.MINOR.PATCH") % {"version": version}, file=file, line=number)
    if day is None or not DATE.match(day) or not _is_date(day):
        raise ChangelogError(
            _("[%(version)s] needs a date as YYYY-MM-DD") % {"version": version}, file=file, line=number
        )
    released = [each for each in releases if each["version"] != UNRELEASED]
    newer = released[-1]["version"] if released else None
    if released and version_key(version) >= version_key(newer):
        raise ChangelogError(
            _("%(version)s comes after %(newer)s; newest goes first") % {"version": version, "newer": newer},
            file=file,
            line=number,
        )
    if released and day > released[-1]["date"]:
        raise ChangelogError(
            _("%(version)s is dated after %(newer)s") % {"version": version, "newer": newer},
            file=file,
            line=number,
        )
    made["date"] = day
    return made


def _is_date(day):
    try:
        date.fromisoformat(day)
    except ValueError:
        return False
    return True


def _changed(release):
    return any(section["entries"] for section in release["sections"])


def _noted(release):
    return bool(release["notes"])


def _files(changelog_text, notes_texts):
    """Each file's name, text, reader and whether a release of it lists anything - CHANGELOG.md first."""
    yield CHANGELOG, changelog_text, parse, _changed
    for lang in sorted(notes_texts):
        yield notes_file(lang), notes_texts[lang], (lambda text, lang=lang: parse_notes(text, lang)), _noted


def problems(changelog_text, notes_texts, version):
    """Everything wrong with releasing `version` as the files stand - each naming its file - or [] when CHANGELOG.md
    and every RELEASE_NOTES/<lang>.md (`notes_texts`, by language, en among them) parse, each has an [Unreleased]
    heading and its newest release is `version` listing something, the notes list CHANGELOG.md's releases on its
    dates, and no release's store text runs over STORE_LIMIT. `version` None is a project not released yet: every file
    holds [Unreleased] and no release - once one is released, it names its version."""
    found, changelog = [], None
    if ENGLISH not in notes_texts:
        found.append(_at(notes_file(ENGLISH), None, _("the English release notes are required")))
    for file, text, reader, filled in _files(changelog_text, notes_texts):
        try:
            releases = reader(text)
        except ChangelogError as error:
            found.append(str(error))
            continue
        found.extend(_at(file, None, problem) for problem in _release_problems(releases, version, filled))
        if file == CHANGELOG:
            changelog = releases
            continue
        if changelog is not None:
            found.extend(_at(file, None, problem) for problem in _dating_problems(releases, changelog))
        found.extend(_at(file, None, problem) for problem in _store_problems(releases))
    return found


def _release_problems(releases, version, filled):
    if not releases or releases[0]["version"] != UNRELEASED:
        yield _("there's no [Unreleased] heading")
    released = [each for each in releases if each["version"] != UNRELEASED]
    if version is None:
        if released:
            yield _("%(newest)s is released, so the version is named") % {"newest": released[0]["version"]}
    elif not released:
        yield _("there's no release; the newest should be %(version)s") % {"version": version}
    elif released[0]["version"] != version:
        yield _("the newest release is %(newest)s, not %(version)s") % {
            "newest": released[0]["version"],
            "version": version,
        }
    elif not filled(released[0]):
        yield _("%(version)s lists nothing") % {"version": version}


def _dated(releases):
    return [f"{each['version']} - {each['date']}" for each in releases if each["version"] != UNRELEASED]


def _dating_problems(releases, changelog):
    for listed, expected in zip_longest(_dated(releases), _dated(changelog)):
        if listed != expected:
            yield _("it has %(listed)s where %(changelog)s has %(expected)s") % {
                "listed": listed or _("nothing"),
                "changelog": CHANGELOG,
                "expected": expected or _("nothing"),
            }
            return


def _store_problems(releases):
    for each in releases:
        if each["version"] == UNRELEASED:
            continue
        length = len(store_text([plain(note) for note in each["notes"]]))
        if length > STORE_LIMIT:
            yield _("%(version)s's store text is %(length)s characters, over %(limit)s") % {
                "version": each["version"],
                "length": length,
                "limit": STORE_LIMIT,
            }


def release_all(changelog_text, notes_texts, version, today):
    """CHANGELOG.md and every RELEASE_NOTES/<lang>.md with their [Unreleased] released as `version` on `today` (a
    date) - each heading renamed, a fresh empty [Unreleased] above it, the rest of the text untouched. Returns
    `(changelog_text, notes_texts)`; raises ChangelogError where a file doesn't parse, has nothing unreleased, or
    has a release `version` isn't newer than, or where en is missing."""
    if not VERSION.match(version):
        raise ChangelogError(_("%(version)r isn't MAJOR.MINOR.PATCH") % {"version": version}, file=CHANGELOG)
    if ENGLISH not in notes_texts:
        raise ChangelogError(_("the English release notes are required"), file=notes_file(ENGLISH))
    for file, text, reader, filled in _files(changelog_text, notes_texts):
        _releasable(file, reader(text), version, filled)
    rolled = _rolled(changelog_text, version, today)
    rolled_notes = {lang: _rolled(text, version, today) for lang, text in notes_texts.items()}
    # Read back: a release dated before the one it follows is refused as in any file.
    for _file, text, reader, _filled in _files(rolled, rolled_notes):
        reader(text)
    return rolled, rolled_notes


def _releasable(file, releases, version, filled):
    if not releases or releases[0]["version"] != UNRELEASED:
        raise ChangelogError(_("there's no [Unreleased] heading"), file=file)
    if not filled(releases[0]):
        raise ChangelogError(_("[Unreleased] lists nothing to release"), file=file)
    newest = releases[1]["version"] if len(releases) > 1 else None
    if newest is not None and version_key(version) <= version_key(newest):
        raise ChangelogError(
            _("%(version)s isn't newer than %(newest)s") % {"version": version, "newest": newest},
            file=file,
        )


def _rolled(text, version, today):
    lines = text.splitlines(keepends=True)
    at = next(index for index, line in enumerate(lines) if RELEASE.match(line.rstrip()))
    # Never the last line: what it releases follows it.
    ending = lines[at][len(lines[at].rstrip("\r\n")) :]
    lines[at : at + 1] = ["## [Unreleased]" + ending, ending, f"## [{version}] - {today.isoformat()}" + ending]
    return "".join(lines)
