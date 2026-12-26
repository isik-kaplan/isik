"""CHANGELOG.md and RELEASE_NOTES/<lang>.md read, checked and released together."""

from datetime import date

import pytest

from isik.changelog import (
    KINDS,
    STORE_LIMIT,
    ChangelogError,
    notes_file,
    parse,
    parse_notes,
    plain,
    problems,
    release_all,
    shown_notes,
    store_text,
    version_key,
)


FULL = """# Changelog

Some words about it.

## [Unreleased]

### Fixed

- Pending fix.

## [1.10.0] - 2026-03-02

### Security

- Locked a door.

### Added

- First, with a `code` mark
  carried onto a second line.
- Second, with a [link](https://example.com).

### Changed

## [1.9.0] - 2026-03-02

### Removed

- Old thing.

[1.10.0]: https://example.com/compare
"""

NOTES = """# What's new

## [Unreleased]

- Pending note.

## [1.10.0] - 2026-03-02

- A **bold** note
  on two lines.
- Another, with a [link](https://example.com).

## [1.9.0] - 2026-03-02

[1.10.0]: https://example.com/compare
"""


def changelog(*releases, unreleased="- Pending."):
    """A CHANGELOG.md with `unreleased` under [Unreleased]'s Added and each (version, date) releasing one fix."""
    text = "# Changelog\n\n## [Unreleased]\n\n### Added\n\n" + unreleased + "\n"
    for version, day in releases:
        text += f"\n## [{version}] - {day}\n\n### Fixed\n\n- Fixed in {version}.\n"
    return text


def notes(*releases, unreleased="- Pending."):
    text = "# What's new\n\n## [Unreleased]\n\n" + unreleased + "\n"
    for version, day in releases:
        text += f"\n## [{version}] - {day}\n\n- New in {version}.\n"
    return text


class TestParsing:
    def test_reads_every_release_with_its_sections_in_keep_a_changelogs_order(self):
        assert KINDS == ("added", "changed", "deprecated", "removed", "fixed", "security")
        assert parse(FULL) == [
            {"version": "Unreleased", "date": None, "sections": [{"kind": "fixed", "entries": ["Pending fix."]}]},
            {
                "version": "1.10.0",
                "date": "2026-03-02",
                "sections": [
                    {
                        "kind": "added",
                        "entries": [
                            "First, with a `code` mark carried onto a second line.",
                            "Second, with a [link](https://example.com).",
                        ],
                    },
                    {"kind": "changed", "entries": []},
                    {"kind": "security", "entries": ["Locked a door."]},
                ],
            },
            {"version": "1.9.0", "date": "2026-03-02", "sections": [{"kind": "removed", "entries": ["Old thing."]}]},
        ]

    def test_reads_the_notes_straight_under_each_release(self):
        assert parse_notes(NOTES) == [
            {"version": "Unreleased", "date": None, "notes": ["Pending note."]},
            {
                "version": "1.10.0",
                "date": "2026-03-02",
                "notes": ["A **bold** note on two lines.", "Another, with a [link](https://example.com)."],
            },
            {"version": "1.9.0", "date": "2026-03-02", "notes": []},
        ]

    def test_shows_people_the_released_notes_in_plain_text(self):
        assert shown_notes(NOTES) == [
            {
                "version": "1.10.0",
                "date": "2026-03-02",
                "notes": ["A bold note on two lines.", "Another, with a link."],
            },
            {"version": "1.9.0", "date": "2026-03-02", "notes": []},
        ]

    def test_an_empty_file_or_one_with_no_releases_has_none(self):
        assert parse("") == []
        assert parse("# Changelog\n\nNothing yet.\n- not an entry\n") == []
        assert parse_notes("") == []

    def test_a_lone_continuation_needs_an_entry_and_trailing_spaces_change_nothing(self):
        assert parse("## [Unreleased]\n### Added\n- One\n   two\n")[0]["sections"][0]["entries"] == ["One two"]
        assert parse("## [Unreleased]   \n### Added  \n- One\n")[0]["sections"][0]["kind"] == "added"
        assert parse("## [Unreleased]\n### ADDED\n- One\n")[0]["sections"][0]["kind"] == "added"
        assert parse("## [Unreleased]\n### Added\n-  One \n")[0]["sections"][0]["entries"] == ["One"]

    @pytest.mark.parametrize(
        ("text", "line", "message"),
        [
            ("## [Unreleased] - 2026-01-01\n", 1, "[Unreleased] takes no date"),
            ("## [1.0.0] - 2026-01-01\n## [Unreleased]\n", 2, "[Unreleased] comes before every release"),
            ("## [one] - 2026-01-01\n", 1, "'one' isn't MAJOR.MINOR.PATCH"),
            ("## [1.0] - 2026-01-01\n", 1, "'1.0' isn't MAJOR.MINOR.PATCH"),
            ("## [1.0.0.1] - 2026-01-01\n", 1, "'1.0.0.1' isn't MAJOR.MINOR.PATCH"),
            ("## [1.0.0]\n", 1, "[1.0.0] needs a date as YYYY-MM-DD"),
            ("## [1.0.0] - 2026-13-01\n", 1, "[1.0.0] needs a date as YYYY-MM-DD"),
            ("## [1.0.0] - 20260101\n", 1, "[1.0.0] needs a date as YYYY-MM-DD"),
            ("## [1.0.0] - 2026-01-01x\n", 1, "[1.0.0] needs a date as YYYY-MM-DD"),
            ("## [1.0.0] - x2026-01-01\n", 1, "[1.0.0] needs a date as YYYY-MM-DD"),
            ("## [1.0.0] - 2026-01-01\n## [1.0.0] - 2026-01-01\n", 2, "1.0.0 comes after 1.0.0; newest goes first"),
            ("## [1.0.0] - 2026-01-01\n## [1.1.0] - 2026-01-01\n", 2, "1.1.0 comes after 1.0.0; newest goes first"),
            ("## [1.1.0] - 2026-01-01\n## [1.0.0] - 2026-01-02\n", 2, "1.0.0 is dated after 1.1.0"),
            (
                "## [Unreleased]\n### Tweaked\n",
                2,
                "'Tweaked' isn't one of added, changed, deprecated, removed, fixed, security",
            ),
            ("## [Unreleased]\n### Added\n### added\n", 3, "Unreleased has two added sections"),
            ("## [Unreleased]\n- Loose entry\n", 2, "expected a '### Kind' heading, a '- ' entry or a blank line"),
            (
                "## [Unreleased]\n### Added\n  orphan\n",
                3,
                "expected a '### Kind' heading, a '- ' entry or a blank line",
            ),
            (
                "## [Unreleased]\n### Added\n- Entry\nStray\n",
                4,
                "expected a '### Kind' heading, a '- ' entry or a blank line",
            ),
        ],
    )
    def test_refuses_what_keep_a_changelog_does_not_allow_naming_the_line(self, text, line, message):
        with pytest.raises(ChangelogError) as refused:
            parse(text)

        assert (refused.value.file, refused.value.line) == ("CHANGELOG.md", line)
        assert str(refused.value) == f"CHANGELOG.md line {line}: {message}"

    @pytest.mark.parametrize(
        ("text", "line"),
        [
            ("## [Unreleased]\n### Added\n- Note\n", 2),
            ("## [Unreleased]\n  orphan\n", 2),
            ("## [Unreleased]\n- Note\nStray\n", 3),
        ],
    )
    def test_refuses_anything_but_notes_under_a_release_naming_its_file(self, text, line):
        with pytest.raises(ChangelogError) as refused:
            parse_notes(text, "tr")

        assert (refused.value.file, refused.value.line) == ("RELEASE_NOTES/tr.md", line)
        assert str(refused.value) == f"RELEASE_NOTES/tr.md line {line}: expected a '- ' note or a blank line"

    def test_the_notes_are_checked_as_the_changelog_is(self):
        with pytest.raises(ChangelogError, match=r"^RELEASE_NOTES/en.md line 2: 1.1.0 comes after 1.0.0"):
            parse_notes("## [1.0.0] - 2026-01-01\n## [1.1.0] - 2026-01-01\n")
        with pytest.raises(ChangelogError, match=r"^RELEASE_NOTES/en.md line 1: \[Unreleased\] takes no date$"):
            shown_notes("## [Unreleased] - 2026-01-01\n")
        with pytest.raises(ChangelogError, match=r"^RELEASE_NOTES/tr.md line 1: \[Unreleased\] takes no date$"):
            shown_notes("## [Unreleased] - 2026-01-01\n", "tr")


class TestText:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("A [link](https://x.y) here", "A link here"),
            ("A [link]() here", "A link here"),
            ("Run `make`", "Run make"),
            ("**Bold** and *soft* and _also_", "Bold and soft and also"),
            ("snake_case_name and 2*3*4 stay", "snake_case_name and 2*3*4 stay"),
            ("a *b* c and *d*", "a b c and d"),
            ("_a_ and _b_", "a and b"),
            ("[a](x) and [b](y), `c` and `d`, **e** and **f**", "a and b, c and d, e and f"),
            ("Nothing to strip.", "Nothing to strip."),
        ],
    )
    def test_plain_keeps_the_words_and_drops_the_marks(self, text, expected):
        assert plain(text) == expected

    def test_versions_order_by_number_not_by_text(self):
        assert version_key("1.10.0") > version_key("1.9.0")
        assert version_key("2.0.0") == (2, 0, 0)

    def test_a_store_takes_a_bullet_line_per_note(self):
        assert store_text(["One.", "Two."]) == "• One.\n• Two."
        assert store_text([]) == ""
        assert STORE_LIMIT == 500
        assert notes_file("tr") == "RELEASE_NOTES/tr.md"


class TestProblems:
    def test_none_when_the_newest_release_is_the_version_in_every_file(self):
        both = [("1.1.0", "2026-02-01"), ("1.0.0", "2026-01-01")]

        assert problems(changelog(*both), {"en": notes(*both), "tr": notes(*both)}, "1.1.0") == []
        # Nothing waiting to be released is fine.
        assert problems(changelog(*both, unreleased=""), {"en": notes(*both, unreleased="")}, "1.1.0") == []

    def test_names_each_file_that_doesnt_parse_and_checks_the_rest(self):
        found = problems(
            "## [Unreleased]\n- Loose\n",
            {"en": "## [Unreleased]\n### Added\n", "tr": notes(("1.0.0", "2026-01-01"))},
            "1.0.0",
        )

        assert found == [
            "CHANGELOG.md line 2: expected a '### Kind' heading, a '- ' entry or a blank line",
            "RELEASE_NOTES/en.md line 2: expected a '- ' note or a blank line",
        ]
        assert problems(
            changelog(("1.0.0", "2026-01-01")),
            {"en": notes(("1.0.0", "2026-01-01")), "tr": "## [Unreleased]\n### Added\n"},
            "1.0.0",
        ) == ["RELEASE_NOTES/tr.md line 2: expected a '- ' note or a blank line"]

    def test_the_english_notes_are_required(self):
        assert problems(changelog(("1.0.0", "2026-01-01")), {}, "1.0.0") == [
            "RELEASE_NOTES/en.md: the English release notes are required"
        ]

    def test_each_file_needs_an_unreleased_heading(self):
        released = "## [1.0.0] - 2026-01-01\n\n### Fixed\n\n- Fix.\n"

        assert problems(released, {"en": "## [1.0.0] - 2026-01-01\n- Note.\n"}, "1.0.0") == [
            "CHANGELOG.md: there's no [Unreleased] heading",
            "RELEASE_NOTES/en.md: there's no [Unreleased] heading",
        ]
        assert problems("", {"en": ""}, "1.0.0") == [
            "CHANGELOG.md: there's no [Unreleased] heading",
            "CHANGELOG.md: there's no release; the newest should be 1.0.0",
            "RELEASE_NOTES/en.md: there's no [Unreleased] heading",
            "RELEASE_NOTES/en.md: there's no release; the newest should be 1.0.0",
        ]

    def test_the_newest_release_must_be_the_version_and_list_something(self):
        assert problems(changelog(("1.0.0", "2026-01-01")), {"en": notes(("1.0.0", "2026-01-01"))}, "1.1.0") == [
            "CHANGELOG.md: the newest release is 1.0.0, not 1.1.0",
            "RELEASE_NOTES/en.md: the newest release is 1.0.0, not 1.1.0",
        ]
        empty_changelog = (
            "## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n\n### Fixed\n\n## [0.9.0] - 2026-01-01\n### Fixed\n- Fix.\n"
        )
        empty_notes = "## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n\n## [0.9.0] - 2026-01-01\n- Note.\n"
        assert problems(empty_changelog, {"en": empty_notes}, "1.0.0") == [
            "CHANGELOG.md: 1.0.0 lists nothing",
            "RELEASE_NOTES/en.md: 1.0.0 lists nothing",
        ]

    def test_a_project_not_released_yet(self):
        assert problems(changelog(), {"en": notes(), "tr": notes()}, None) == []
        assert problems(changelog(unreleased=""), {"en": notes(unreleased="")}, None) == []

    def test_not_released_yet_still_checks_the_rest(self):
        assert problems("", {"en": "## [Unreleased]\n### Added\n"}, None) == [
            "CHANGELOG.md: there's no [Unreleased] heading",
            "RELEASE_NOTES/en.md line 2: expected a '- ' note or a blank line",
        ]
        assert problems(changelog(), {}, None) == ["RELEASE_NOTES/en.md: the English release notes are required"]

    def test_once_released_the_version_is_named(self):
        both = [("1.1.0", "2026-02-01"), ("1.0.0", "2026-01-01")]

        assert problems(changelog(*both), {"en": notes(*both)}, None) == [
            "CHANGELOG.md: 1.1.0 is released, so the version is named",
            "RELEASE_NOTES/en.md: 1.1.0 is released, so the version is named",
        ]

    def test_every_notes_file_lists_the_changelogs_releases_on_its_dates(self):
        both = [("1.1.0", "2026-02-01"), ("1.0.0", "2026-01-01")]

        assert problems(
            changelog(*both),
            {
                "en": notes(("1.1.0", "2026-02-01"), ("1.0.0", "2026-01-02")),
                "de": notes(("1.1.0", "2026-02-01")),
                "tr": notes(*both, ("0.9.0", "2025-12-01")),
            },
            "1.1.0",
        ) == [
            "RELEASE_NOTES/de.md: it has nothing where CHANGELOG.md has 1.0.0 - 2026-01-01",
            "RELEASE_NOTES/en.md: it has 1.0.0 - 2026-01-02 where CHANGELOG.md has 1.0.0 - 2026-01-01",
            "RELEASE_NOTES/tr.md: it has 0.9.0 - 2025-12-01 where CHANGELOG.md has nothing",
        ]

    def test_the_dates_go_unchecked_while_the_changelog_doesnt_parse(self):
        assert problems("## [Unreleased]\n- Loose\n", {"en": notes(("1.0.0", "2026-01-01"))}, "1.0.0") == [
            "CHANGELOG.md line 2: expected a '### Kind' heading, a '- ' entry or a blank line"
        ]

    def test_no_releases_store_text_runs_over_the_limit_in_any_language(self):
        both = [("1.0.0", "2026-01-01")]
        # Marks don't count: a store gets plain text.
        fits = "- [" + "x" * (STORE_LIMIT - 2) + "](https://example.com)"
        over = "- " + "x" * (STORE_LIMIT - 1)
        text = "## [Unreleased]\n" + over + "\n\n## [1.0.0] - 2026-01-01\n"

        assert problems(changelog(*both), {"en": text + fits + "\n"}, "1.0.0") == []
        assert problems(changelog(*both), {"en": text + over + "\n"}, "1.0.0") == [
            "RELEASE_NOTES/en.md: 1.0.0's store text is 501 characters, over 500"
        ]


class TestReleasing:
    def test_moves_each_unreleased_under_the_version_and_leaves_a_fresh_one_above(self):
        rolled, rolled_notes = release_all(
            changelog(("1.0.0", "2026-01-01")),
            {"en": notes(("1.0.0", "2026-01-01")), "tr": notes(("1.0.0", "2026-01-01"), unreleased="- Yeni.")},
            "1.1.0",
            date(2026, 2, 1),
        )

        assert rolled == (
            "# Changelog\n\n## [Unreleased]\n\n## [1.1.0] - 2026-02-01\n\n### Added\n\n- Pending.\n\n"
            "## [1.0.0] - 2026-01-01\n\n### Fixed\n\n- Fixed in 1.0.0.\n"
        )
        assert rolled_notes == {
            lang: f"# What's new\n\n## [Unreleased]\n\n## [1.1.0] - 2026-02-01\n\n- {note}\n\n"
            "## [1.0.0] - 2026-01-01\n\n- New in 1.0.0.\n"
            for lang, note in [("en", "Pending."), ("tr", "Yeni.")]
        }
        assert problems(rolled, rolled_notes, "1.1.0") == []

    def test_keeps_the_texts_own_line_endings_and_a_first_release(self):
        rolled, rolled_notes = release_all(
            "## [Unreleased]   \r\n### Fixed\r\n- Fix.\r\n",
            {"en": "## [Unreleased]\n- Note.\n"},
            "0.1.0",
            date(2026, 1, 1),
        )

        assert rolled == "## [Unreleased]\r\n\r\n## [0.1.0] - 2026-01-01\r\n### Fixed\r\n- Fix.\r\n"
        assert rolled_notes == {"en": "## [Unreleased]\n\n## [0.1.0] - 2026-01-01\n- Note.\n"}

    def test_a_text_without_a_final_newline_keeps_its_end(self):
        rolled, rolled_notes = release_all(
            "## [Unreleased]\n### Fixed\n- Fix.\n", {"en": "- x\n## [Unreleased]\n- Note."}, "0.1.0", date(2026, 1, 1)
        )

        assert rolled_notes == {"en": "- x\n## [Unreleased]\n\n## [0.1.0] - 2026-01-01\n- Note."}

    @pytest.mark.parametrize(
        ("changelog_text", "notes_texts", "version", "message"),
        [
            (changelog(), {"en": notes()}, "1.0", "CHANGELOG.md: '1.0' isn't MAJOR.MINOR.PATCH"),
            (changelog(), {"tr": notes()}, "1.0.0", "RELEASE_NOTES/en.md: the English release notes are required"),
            ("", {"en": notes()}, "1.0.0", "CHANGELOG.md: there's no [Unreleased] heading"),
            (
                changelog(),
                {"en": "## [1.0.0] - 2026-01-01\n"},
                "1.0.0",
                "RELEASE_NOTES/en.md: there's no [Unreleased] heading",
            ),
            (changelog(unreleased=""), {"en": notes()}, "1.0.0", "CHANGELOG.md: [Unreleased] lists nothing to release"),
            (
                changelog(),
                {"en": notes(unreleased="")},
                "1.0.0",
                "RELEASE_NOTES/en.md: [Unreleased] lists nothing to release",
            ),
            (
                changelog(),
                {"en": notes(), "tr": notes(unreleased="")},
                "1.0.0",
                "RELEASE_NOTES/tr.md: [Unreleased] lists nothing to release",
            ),
            (
                changelog(("1.0.0", "2026-01-01")),
                {"en": notes()},
                "1.0.0",
                "CHANGELOG.md: 1.0.0 isn't newer than 1.0.0",
            ),
            (
                changelog(),
                {"en": notes(("1.10.0", "2026-01-01"))},
                "1.9.0",
                "RELEASE_NOTES/en.md: 1.9.0 isn't newer than 1.10.0",
            ),
            (
                changelog(("1.0.0", "2026-03-01")),
                {"en": notes()},
                "1.1.0",
                "CHANGELOG.md line 11: 1.0.0 is dated after 1.1.0",
            ),
            (
                changelog(),
                {"en": "## [Unreleased]\n### Added\n"},
                "1.0.0",
                "RELEASE_NOTES/en.md line 2: expected a '- ' note",
            ),
        ],
    )
    def test_refuses_naming_the_file(self, changelog_text, notes_texts, version, message):
        with pytest.raises(ChangelogError) as refused:
            release_all(changelog_text, notes_texts, version, date(2026, 2, 1))

        assert str(refused.value).startswith(message)

    def test_refuses_a_date_before_the_newest_release_in_the_notes_too(self):
        with pytest.raises(ChangelogError) as refused:
            release_all(changelog(), {"en": notes(("1.0.0", "2026-03-01"))}, "1.1.0", date(2026, 2, 1))

        assert str(refused.value) == "RELEASE_NOTES/en.md line 9: 1.0.0 is dated after 1.1.0"
