"""How versions are labelled - whole numbers counting on, or semantic versions given by hand."""

import random

import pytest
from django.core.exceptions import ValidationError

from isik.django.apps.documents.versioning import INTEGER, SEMVER, VersionScheme


class TestIntegers:
    @pytest.mark.parametrize("label", ["1", "9", "10", "120"])
    def test_whole_numbers_from_one(self, label):
        INTEGER.validate(label)

    @pytest.mark.parametrize("label", ["", "0", "01", "-1", "1.0", "a", " 1", "1 "])
    def test_anything_else_is_refused(self, label):
        with pytest.raises(ValidationError) as refused:
            INTEGER.validate(label)

        assert refused.value.messages == [f"A version is a whole number from 1 - 1, 2, 3 - not {label!r}."]
        assert refused.value.code == "label"

    def test_they_sort_by_value(self):
        assert sorted(["10", "9", "1"], key=INTEGER.sort_key) == ["1", "9", "10"]

    def test_each_draft_the_one_after_the_highest(self):
        assert INTEGER.next([]) == "1"
        assert INTEGER.next(["2", "10", "9"]) == "11"


class TestSemanticVersions:
    @pytest.mark.parametrize(
        "label",
        ["0.0.0", "1.2.3", "10.20.30", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-0.3.7", "1.0.0-x.7.z.92", "1.0.0-x-y"],
    )
    def test_major_minor_patch_and_a_prerelease(self, label):
        SEMVER.validate(label)

    @pytest.mark.parametrize(
        "label",
        ["", "1", "1.2", "v1.2.3", "01.2.3", "1.02.3", "1.2.03", "1.2.3-", "1.2.3-01", "1.2.3-a..b", "1.2.3+build"],
    )
    def test_anything_else_is_refused(self, label):
        with pytest.raises(ValidationError) as refused:
            SEMVER.validate(label)

        assert refused.value.messages == [
            f"A version is MAJOR.MINOR.PATCH, a -prerelease after it if any - 1.4.0, 2.0.0-rc.1 - not {label!r}."
        ]
        assert refused.value.code == "label"

    def test_they_sort_by_precedence(self):
        ordered = [
            "0.9.0",
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0-rc.1",
            "1.0.0",
            "1.9.0",
            "1.10.0",
            "1.10.1",
            "2.0.0-0",
            "2.0.0",
        ]
        shuffled = random.Random(0).sample(ordered, len(ordered))

        assert sorted(shuffled, key=SEMVER.sort_key) == ordered

    def test_each_draft_s_label_is_given(self):
        assert SEMVER.next([]) is None
        assert SEMVER.next(["1.0.0"]) is None


@pytest.mark.parametrize(("method", "argument"), [("validate", "1"), ("sort_key", "1"), ("next", [])])
def test_a_scheme_of_a_project_s_own_says_each(method, argument):
    with pytest.raises(NotImplementedError):
        getattr(VersionScheme(), method)(argument)
