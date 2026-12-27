"""
Who started a run and how - a `Starter`, taken when the task is sent and carried in its message (`STARTER_HEADER`),
so a retry and each task it sends keep it:

- `start()` names it - the person, and `via`, what they started it from.
- A scheduled task beat sends is started `via="schedule"`, naming the schedule.
- A task sent while another runs is started `via="task"` by whoever started that one.
- Anything else is `STARTER(context)`'s - by default `starter_of_context()`: the person the history context open
  where it's sent names (`HistoryContextMiddleware`), `via="request"`, or nobody, `via="code"`.

A person is kept as values - their pk and their name then - never a key to the user model: a run outlives an
account, and an erased person's name is taken off it (`runs.forget_person()`).
"""

from dataclasses import asdict, dataclass, fields, replace

from django.contrib.auth import get_user_model

from isik.django.apps.common.db.history import open_history_context
from isik.django.apps.tasks import conf
from isik.django.scheduling import RUN_HEADER


STARTER_HEADER = "isik_task_starter"


@dataclass(frozen=True)
class Starter:
    """
    Who started a run and how: `person_id`/`person_name` - who acted, or None; `impersonator_id`/`impersonator_name`
    - who acted as them, where somebody did; `via` - what it was started from, a value of the project's naming
    beside isik's own ("schedule", "task", "request", "code"); `schedule` - the scheduled task that sent it.
    """

    via: str
    person_id: str = None
    person_name: str = ""
    impersonator_id: str = None
    impersonator_name: str = ""
    schedule: str = None

    def as_header(self):
        return asdict(self)

    @classmethod
    def from_header(cls, value):
        # A message a newer release sent may carry keys this one doesn't know.
        known = {each.name for each in fields(cls)}
        return cls(**{key: each for key, each in value.items() if key in known})


def display_name(user):
    """What `user` is called on a run: their full name, else their username - the text either way."""
    full = user.get_full_name() if hasattr(user, "get_full_name") else ""
    return full or str(user)


def person(user):
    """`user` as a starter's (pk, name) - (None, "") for nobody."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None, ""
    return str(user.pk), display_name(user)


def starter_of_context(context):
    """
    The default `STARTER`: the person the history `context` names (its "user"), started via "request" - or, with no
    context open, nobody, via "code".
    """
    if context is None:
        return Starter(via="code")
    user_id = context.get("user")
    user = None if user_id is None else get_user_model()._default_manager.filter(pk=user_id).first()
    person_id, person_name = person(user)
    return Starter(via="request", person_id=person_id, person_name=person_name)


def starter_for(headers, running=None):
    """
    The starter of a task sent with `headers` - from inside `running`, the task a worker runs now, where one is.
    """
    if STARTER_HEADER in headers:
        return Starter.from_header(headers[STARTER_HEADER])
    if headers.get(RUN_HEADER):
        return Starter(via="schedule", schedule=headers[RUN_HEADER])
    carried = (running.request.headers or {}).get(STARTER_HEADER) if running is not None else None
    if carried is not None:
        return replace(Starter.from_header(carried), via="task", schedule=None)
    return conf.setting("STARTER")(open_history_context())
