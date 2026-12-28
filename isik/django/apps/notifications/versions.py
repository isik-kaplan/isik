"""
Webhook versions: one number for the shape of everything a project's webhooks carry. Each endpoint keeps the version
it's on until its owner moves it, and is sent each kind's data in that version's shape.

Version 1 is the shape a project starts with. A change to a kind's data raises the version, declared beside the kinds
with a step down for each kind it changes - a function turning that kind's data, in the new version's shape, into the
one before:

    webhook_change(
        2,
        note=_("invoice_voided: amount is {value, currency}, and was a number"),
        down={INVOICE_VOIDED: lambda data, variant: {**data, "amount": data["amount"]["value"]}},
    )

The current version is the highest declared - 1 while none is. A delivery is sent at the version its endpoint was on
when the delivery was made, on every attempt: its data, and its previous data, stepped down through each change
above that version. A kind a change doesn't name passes through it unchanged.

`retire_webhook_versions(below=N)` retires the versions under N - an endpoint can't be moved to one, their steps
down may be deleted, and `raise_endpoint_versions()` moves the endpoints on one up in a data migration. A delivery
made at a retired version isn't sent.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class WebhookChange:
    """One raise of the webhook version: what changed, and each changed kind's step down to the version before."""

    version: int
    note: str
    down: dict = field(default_factory=dict)


# Every change, in the order declared - a version declared twice is in here twice, for the check to report.
declared = []
# The oldest version kept, as retire_webhook_versions() last said.
retired_below = [1]


def webhook_change(version, *, note, down):
    """Declares `version`: `note` says what changed, `down` is `{kind: f(data, variant) -> the version before's}`."""
    change = WebhookChange(version, note, {str(kind): step for kind, step in dict(down).items()})
    declared.append(change)
    return change


def retire_webhook_versions(*, below):
    """Retires every version under `below`: none can be chosen again, and none is sent."""
    retired_below[:] = [below]


def changes():
    """Each declared change, oldest first."""
    return sorted(declared, key=lambda change: change.version)


def current_version():
    """The highest version declared - 1 while none is."""
    return max((change.version for change in declared), default=1)


def oldest_version():
    """The oldest version still kept."""
    return retired_below[0]


def stepped_down(kind, variant, data, version):
    """`kind`'s `data`, in the current version's shape, stepped down to `version`'s."""
    for change in reversed(changes()):
        if change.version > version and str(kind) in change.down:
            data = change.down[str(kind)](data, variant)
    return data


def raise_endpoint_versions(to):
    """
    A data migration's operation moving every endpoint on a version under `to` to `to` - run before
    `retire_webhook_versions(below=to)` ships:

        operations = [migrations.RunPython(raise_endpoint_versions(3), migrations.RunPython.noop)]
    """

    def run(apps, schema_editor):
        from isik.django.apps.notifications.audience.swapping import endpoint_model_name

        endpoints = apps.get_model(endpoint_model_name())
        endpoints._default_manager.filter(webhook_version__lt=to).update(webhook_version=to)

    return run
