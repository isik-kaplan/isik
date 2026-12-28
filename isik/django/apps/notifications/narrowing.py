"""
A partition's narrowing of the kinds' policies - each one's `channels`, lowered where the partition's
`AbstractKindNarrowing` rows say so. Every reader of a kind's policies inside a partition reads them through
here - the fan-out, the preferences, a subscription or endpoint kind being written, and the trigger guarding
them - so none of them tells a person something another doesn't.

The rows are read unqualified, so the narrowing is the one of the partition the connection is in.
"""

from isik.django.apps.notifications.audience.swapping import get_kind_narrowing_model
from isik.django.apps.notifications.choices import NARROWING, Policy
from isik.django.apps.notifications.triggers import literal


ORDER = [policy.value for policy in NARROWING]


def narrowed(policy, narrowing):
    """`policy`, lowered to `narrowing` where that's lower - a mandatory or never policy, or no narrowing, left
    as it is."""
    if narrowing is None or policy not in ORDER[1:]:
        return policy
    return min(policy, narrowing, key=ORDER.index)


def narrowed_sql(policy, narrowing):
    """`narrowed()` in SQL, over two SQL expressions - `narrowing` null where there's none."""
    on, off, never = literal(Policy.DEFAULT_ON), literal(Policy.DEFAULT_OFF), literal(Policy.NEVER)
    return (
        f"CASE WHEN {policy} = {on} THEN COALESCE({narrowing}, {policy}) "
        f"WHEN {policy} = {off} AND {narrowing} = {never} THEN {never} ELSE {policy} END"
    )


def narrowings():
    """{(kind id, channel): policy} - every narrowing of the partition the connection is in: one row a kind and
    channel at most, so read whole."""
    rows = get_kind_narrowing_model()._default_manager.values_list("kind_id", "channel", "policy")
    return {(kind_id, channel): policy for kind_id, channel, policy in rows}


def effective_channels(kind_id, channels, found):
    """A kind's `channels` as they apply where `found` - `narrowings()` - was read."""
    return {channel: narrowed(policy, found.get((kind_id, channel))) for channel, policy in channels.items()}
