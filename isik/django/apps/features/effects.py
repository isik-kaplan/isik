"""
Feature effects: values that follow from the features a holder holds - a storage quota, how many days of history -
kept as rows staff edit, so tuning them needs no release.

Each topic is a model of the project's own, a subclass of `AbstractFeatureEffect` with a column per value, each made
by `effect_field()`:

    class Storage(AbstractFeatureEffect):
        quota_gb = effect_field(models.PositiveIntegerField(verbose_name="quota (GB)"), baseline=5, combine=Combine.MAX)
        formats = effect_field(
            ArrayField(models.CharField(max_length=10), verbose_name="formats"), baseline=["pdf"], combine=Combine.UNION
        )

A row is a feature's: what holding it changes, one row a feature, each column null where it changes nothing. The row
of no feature, if staff add one, changes the baseline - the value of a column nobody's features set, else the
`baseline` its declaration gives. Free is holding nothing, never a feature.

A holder's value of a column, `for_holder()`:

1. its plans - the features it holds that aren't add-ons - combine by the column's `combine`: the largest
   (`Combine.MAX`), the smallest (`MIN`), any true (`ANY`), every item (`UNION`);
2. the baseline fills a column no plan sets - so a plan may lower a value as well as raise it;
3. each add-on it holds - `declare_feature(..., adds=True)` - then adds its own value on top: a number is added, a
   list's items joined, a boolean or-ed. An add-on's number is always a delta, a `MIN` column's too.

It reads the features in force for the holder - `resolution.held_features()`, live grants, a set: two grants of one
feature in force together count once, so a trial running into a subscription never doubles an add-on. A holder
`HOLDS_EVERY_FEATURE` names gets every plan and no add-on.

Changing a row changes the value for everybody holding its feature, at once: no grant moves, and `settle()` has
nothing to do. That is the point - staff tune what a plan gives. For a value staff set for one holder, a setting is
the tool: `declare_setting(..., own=OnOverrides(), holder_may_change=False)`. An effect is for a value that follows
from what a holder holds.
"""

import enum
import operator

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models
from django.db.models.signals import class_prepared

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.models import UUIDPrimaryKeyModel
from isik.django.apps.features import declarations
from isik.django.apps.features.resolution import held_features, holds_every_feature
from isik.django.apps.features.swapping import FEATURE_MODEL, model_name


class Combine(enum.Enum):
    """How a column's values from several plans make one."""

    MAX = "max"
    MIN = "min"
    ANY = "any"
    UNION = "union"


def _union(values):
    return list(dict.fromkeys(item for value in values for item in value))


COMBINED = {Combine.MAX: max, Combine.MIN: min, Combine.ANY: any, Combine.UNION: _union}
# What an add-on does to the value its holder's plans give - keyed by the column's combine, which says its kind.
ADDED = {
    Combine.MAX: operator.add,
    Combine.MIN: operator.add,
    Combine.ANY: operator.or_,
    Combine.UNION: lambda value, more: _union([value, more]),
}


def effect_field(field, *, baseline, combine):
    """
    `field` as an effect's column: null where a row changes nothing, `baseline` its value where nobody's features set
    it, `combine` how several plans' values make one. `Combine.ANY` is for a `BooleanField`, `Combine.UNION` for an
    `ArrayField`, `MAX` and `MIN` for anything else that orders and adds. The baseline is code's: give it here, not as
    the field's default.
    """
    if field.has_default() or field.has_db_default():
        raise ImproperlyConfigured(_("An effect's column takes its baseline as baseline=, not as a default."))
    fits = {
        Combine.ANY: isinstance(field, models.BooleanField),
        Combine.UNION: isinstance(field, ArrayField),
    }.get(combine, not isinstance(field, models.BooleanField | ArrayField))
    if not fits:
        raise ImproperlyConfigured(
            _("%(combine)s can't combine a %(field)s.") % {"combine": combine.name, "field": type(field).__name__}
        )
    try:
        field.clean(baseline, None)
    except ValidationError as error:
        raise ImproperlyConfigured(
            _("The baseline %(baseline)r isn't a value of the column: %(error)s")
            % {"baseline": baseline, "error": " ".join(error.messages)}
        ) from None
    field.null = field.blank = True
    field.baseline, field.combine = baseline, combine
    return field


def _name(feature):
    """A feature's name, from its name, its `FeatureName` or its row - whose `str()` is its name."""
    return str(feature)


def _adds(name):
    declared = declarations.features.get(name)
    return declared is not None and declared.adds


class AbstractFeatureEffect(UUIDPrimaryKeyModel):
    """What holding a feature changes in one topic - a column per value, see the module's docstring."""

    feature = models.ForeignKey(
        model_name(FEATURE_MODEL),
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text=gettext_lazy("The feature whose effect this is - none for the baseline, what holding nothing gives."),
        db_comment="The feature whose effect this is. Null for the baseline row, what holding nothing gives.",
        verbose_name=gettext_lazy("feature"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["feature"], nulls_distinct=False, name="%(app_label)s_%(class)s_one_per_feature"
            )
        ]

    @classmethod
    def effect_fields(cls):
        """Its columns `effect_field()` made, in order."""
        return [field for field in cls._meta.concrete_fields if hasattr(field, "combine")]

    def sets(self):
        """{column: value} for each column this row sets - the rest it leaves to the baseline, or to other plans."""
        values = {field.name: getattr(self, field.attname) for field in self.effect_fields()}
        return {name: value for name, value in values.items() if value is not None}

    @classmethod
    def row_of(cls, feature):
        """`feature`'s row - by name, `FeatureName` or row; the baseline row for None - or None while there's none."""
        rows = cls._default_manager.all()
        if feature is None:
            return rows.filter(feature__isnull=True).first()
        return rows.filter(feature__name=_name(feature)).first()

    @classmethod
    def for_feature(cls, feature):
        """{column: value} for each column `feature`'s row sets - empty while it has no row."""
        row = cls.row_of(feature)
        return {} if row is None else row.sets()

    @classmethod
    def resolve(cls, plans, add_ons=(), baseline=None):
        """
        {column: value} from the rows of `plans` combined, `baseline` - the baseline row, or None - filling what
        none sets, and the rows of `add_ons` added on top.
        """
        values = {}
        for field in cls.effect_fields():
            name = field.attname
            given = [getattr(row, name) for row in plans if getattr(row, name) is not None]
            own = None if baseline is None else getattr(baseline, name)
            # Combined even when only the baseline gives it - one value combines to itself, a list to its items.
            value = COMBINED[field.combine](given or [field.baseline if own is None else own])
            for row in add_ons:
                if getattr(row, name) is not None:
                    value = ADDED[field.combine](value, getattr(row, name))
            values[field.name] = value
        return values

    @classmethod
    def for_holder(cls, holder):
        """
        {column: value} for `holder` - its plans combined, the baseline filling the rest, its add-ons on top. Over
        the distinct features in force for it, never its grants: two grants of one feature count once.
        """
        held = held_features(holder)
        rows = list(
            cls._default_manager.select_related("feature").filter(
                models.Q(feature__isnull=True) | models.Q(feature__name__in=held)
            )
        )
        baseline = next((row for row in rows if row.feature_id is None), None)
        rows = [row for row in rows if row.feature_id is not None]
        plans = [row for row in rows if not _adds(row.feature.name)]
        add_ons = [] if holds_every_feature(holder) else [row for row in rows if _adds(row.feature.name)]
        return cls.resolve(plans, add_ons, baseline)


# Every concrete effect model, by "<app_label>.<model_name>".
effects = {}


def _register(sender, **kwargs):
    if issubclass(sender, AbstractFeatureEffect) and not sender._meta.abstract and not sender._meta.proxy:
        effects[sender._meta.label_lower] = sender


class_prepared.connect(_register, dispatch_uid="isik_features_effects")


def _labels(model):
    return {field.name: str(field.verbose_name) for field in model.effect_fields()}


def summary(feature, complete=False):
    """
    What `feature` gives: `{"effects": {key: {label, fields, changed, values}}, "settings": [...], "unlocks":
    [...]}`. `changed` names the columns its row sets; `values` is, for a plan, every column as holding it alone
    gives it, and for an add-on, what it adds. An effect it has no row in is left out, unless `complete`. `settings`
    names the settings it unlocks, `unlocks` labels what it unlocks in code alone.
    """
    name = _name(feature)
    listed = {}
    for key, model in effects.items():
        row = model.row_of(name)
        if row is None and not complete:
            continue
        changed = {} if row is None else row.sets()
        values = changed if _adds(name) else model.resolve([] if row is None else [row], (), model.row_of(None))
        listed[key] = {
            "label": str(model._meta.verbose_name),
            "fields": _labels(model),
            "changed": list(changed),
            "values": values,
        }
    declared = declarations.features.get(name)
    return {
        "effects": listed,
        "settings": declarations.settings_unlocked_by(name),
        "unlocks": [] if declared is None else [str(label) for label in declared.unlocks],
    }


def summary_for(holder):
    """{key: {label, fields, values}} - every effect's values for `holder`."""
    return {
        key: {"label": str(model._meta.verbose_name), "fields": _labels(model), "values": model.for_holder(holder)}
        for key, model in effects.items()
    }


def unlocks_anything(feature):
    """
    Whether holding `feature` changes anything: it unlocks a setting, code checks it (`HasFeature`,
    `requires_feature()`), it declares `unlocks`, or it has a row in an effect. For a grant's `clean()` that refuses
    a grant changing nothing.
    """
    name = _name(feature)
    declared = declarations.features.get(name)
    return (
        bool(declarations.settings_unlocked_by(name))
        or name in declarations.checked
        or bool(declared is not None and declared.unlocks)
        or any(model._default_manager.filter(feature__name=name).exists() for model in effects.values())
    )
