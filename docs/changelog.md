# isik.changelog

A project's two records of its releases, read, checked and released together. It uses the standard library only,
so a version script can run it with bare `isik` installed.

- **CHANGELOG.md** is the developers' record, in [Keep a Changelog 1.1](https://keepachangelog.com/en/1.1.0/)'s
  form: `## [Unreleased]` first, then `## [X.Y.Z] - YYYY-MM-DD` newest first, with each release's `- ` entries
  under `### Added`, `### Changed`, `### Deprecated`, `### Removed`, `### Fixed` and `### Security` (`KINDS`).
- **RELEASE_NOTES/<lang>.md** is what people are shown, one file per language, with `en.md` always present. It has
  the same headings, with `- ` notes straight under each release.

In both, a line indented two or more spaces carries on the entry above it. Link definitions (`[1.0.0]: https://…`),
blank lines and anything before the first heading are skipped. Anything else under a heading raises
`ChangelogError`, a `ValueError` whose `file` and `line` say where.

```markdown
# What's new

## [Unreleased]

- Search finds what you typed with accents too.

## [1.2.0] - 2026-12-01

- Dark mode.
- Faster sign-in, with **one tap**.
```

## Reading

- `parse(text)`: CHANGELOG.md's releases, `[Unreleased]` first, each
  `{"version", "date", "sections": [{"kind", "entries"}]}` with its sections in `KINDS`' order. `[Unreleased]`'s
  date is None.
- `parse_notes(text, lang="en")`: a notes file's releases, each `{"version", "date", "notes"}`. `lang` names the
  file in errors.
- `shown_notes(text, lang="en")`: the released notes, without `[Unreleased]`, each note in plain text. This is
  the shape to serve.
- `plain(text)`: an entry without its Markdown marks. A link keeps its words, and code, `**bold**`, `*em*` and
  `_em_` lose their marks; `snake_case` and `2*3*4` stay as written.
- `store_text(notes)`: a release's notes as an app store takes them, a `• ` line each. `STORE_LIMIT` is 500,
  Google Play's limit.
- `version_key(version)`: a version's numbers, so `1.10.0` sorts after `1.9.0`.

## Checking and releasing

`notes_texts` is each notes file's text by language: `{"en": …, "tr": …}`.

- `problems(changelog_text, notes_texts, version)`: everything wrong with releasing `version`, each message naming
  its file, or `[]`. Every file must parse and have an `[Unreleased]` heading, and its newest release must be
  `version` and list something. Every notes file must list CHANGELOG.md's releases with the same dates, `en` must
  be there, and no release's store text may run over `STORE_LIMIT`. An empty `[Unreleased]` is fine. `version`
  None is a project not released yet: every file holds `[Unreleased]` and no release, the rest checked the same -
  and once a release is dated, the version is named, so a released project is never checked as unreleased.
- `release_all(changelog_text, notes_texts, version, today)`: the texts with every `[Unreleased]` released as
  `version` on `today` (a `date`). Each `[Unreleased]` heading line becomes `## [version] - today`, with a fresh
  `## [Unreleased]` and a blank line inserted above it; the rest of each text stays as it was, line endings
  included. It returns `(changelog_text, notes_texts)` and writes no files. It raises `ChangelogError` when a
  file doesn't parse, has no `[Unreleased]` or nothing under it (translations included, so none falls behind),
  when `version` isn't newer than a file's newest release or `today` is before its date, or when `en` is missing.

```python
from datetime import date
from pathlib import Path

from isik.changelog import problems, release_all

notes = {path.stem: path.read_text() for path in Path("RELEASE_NOTES").glob("*.md")}
changelog, notes = release_all(Path("CHANGELOG.md").read_text(), notes, "1.3.0", date.today())
assert problems(changelog, notes, "1.3.0") == []
```
