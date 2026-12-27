import json

import pghistory
from celery import Task, current_task
from celery.utils import uuid
from django.db import transaction
from pghistory import config

from isik.django.apps.common.db.history import open_history_context
from isik.django.conf import django_setting


class HistoryContextTask(Task):
    """
    A Celery task base whose rows name whoever caused them. A task runs in a worker with no request,
    so without this every row it writes has an empty pghistory context - including rows a person
    plainly caused.

        @shared_task(base=HistoryContextTask)
        def provision(organization_id): ...

    On dispatch, the cause is read from `open_history_context()` (so `HistoryContextMiddleware` has
    to be installed) and put in the message headers. In the worker, the task body runs inside a
    `pghistory.context()` holding that cause plus `worker_history_context()`. Headers rather than
    arguments, so no task signature changes and the cause stays out of the arguments a failure logs.

    - Only `carried_history_keys` travel. The request's `url` is not the task, and copying it would
      claim something false. Add your own `get_context()` keys here as they apply.
    - A task sent from inside a running one carries that one's cause on, so the rows its children write name who
      asked for the first.
    - `caused_by` is `"request"` for a task dispatched while serving one, and `"system"` otherwise
      (a beat schedule, a shell), because "nobody asked" and "we lost who asked" would otherwise be
      the same empty value. A message without the header, sent before this was deployed or by a
      producer that doesn't set it, runs as `"system"` too.
    - A caller's own `headers=` are kept, and a caller setting `history_context_header` itself wins.
    - The cause travels as `header_safe()` makes it: written the way pghistory will store it anyway,
      so a broker that encodes headers strictly (AMQP takes no `UUID`) carries it, and the row a
      worker writes is the row the request would have written.
    - Run inside a request (`task_always_eager`, or the task called directly), the body runs in that
      request's context untouched: its rows are the request's.
    - `dispatch_on_commit = True` (or the setting `ISIK['DJANGO']['HISTORY']['TASK_DISPATCH_ON_COMMIT']`) sends the
      message once the dispatching transaction commits, so a worker never reads a row its request hasn't
      committed, or rolled back. The call still returns an `AsyncResult`, its id chosen up front. On
      by default; `dispatch_on_commit = False` (or the setting False) sends it at once, and a task
      dispatched outside any transaction is sent at once either way.
    """

    history_context_header = "isik_history_context"
    carried_history_keys = ("user",)
    # None defers to ISIK['DJANGO']['HISTORY']['TASK_DISPATCH_ON_COMMIT'], which is True unless set.
    dispatch_on_commit = None

    def history_cause(self):
        """
        What the message carries of who asked for it - read when the task is dispatched: the request's, else that
        of the task running here, which a task it sends is caused by too, else the system's.
        """
        opened = open_history_context()
        if opened is not None:
            return {**self._carried(opened), "caused_by": "request"}
        # current_task is a proxy: false outside a running task, never None.
        running = current_task if current_task and current_task.request.id else None
        carried = (running.request.headers or {}).get(self.history_context_header) if running is not None else None
        if carried:
            return {**self._carried(carried), "caused_by": carried.get("caused_by", "system")}
        return {"caused_by": "system"}

    def _carried(self, context):
        return {key: context[key] for key in self.carried_history_keys if key in context}

    def worker_history_context(self):
        """
        Added to the context in the worker, over the cause. The task's name by default, because "a
        person did this" and "a worker did this because a person asked" are different claims.
        Override to add what only the worker knows, such as the build that is running the task.
        """
        return {"task": self.name}

    def header_safe(self, cause):
        """
        `cause` as plain JSON values, through the encoder pghistory stores its context with - a
        `UUID` user pk becomes the string its row would hold anyway. AMQP refuses a `UUID`, a
        `Decimal` or a `datetime` in a header outright, and every broker carries strings. Override
        for values pghistory's encoder doesn't know either.
        """
        return json.loads(json.dumps(cause, cls=config.json_encoder()))

    def dispatches_on_commit(self):
        """`dispatch_on_commit`, else `ISIK['DJANGO']['HISTORY']['TASK_DISPATCH_ON_COMMIT']`, else True."""
        if self.dispatch_on_commit is not None:
            return self.dispatch_on_commit
        return django_setting("HISTORY", "TASK_DISPATCH_ON_COMMIT", True)

    def apply_async(self, args=None, kwargs=None, **options):
        # The cause is read now, while the request that asked is still being served - not when the
        # message is sent, which may be after it.
        cause = self.header_safe(self.history_cause())
        options["headers"] = {self.history_context_header: cause, **(options.get("headers") or {})}
        if not self.dispatches_on_commit():
            return super().apply_async(args, kwargs, **options)
        # Sent once the transaction commits, so a worker never reads a row the request hasn't committed
        # - or one it rolled back. The id is chosen now, so the caller still gets a result to follow.
        task_id = options.setdefault("task_id", uuid())
        transaction.on_commit(lambda: super(HistoryContextTask, self).apply_async(args, kwargs, **options))
        return self.AsyncResult(task_id)

    def __call__(self, *args, **kwargs):
        if open_history_context() is not None:
            # Running inside a request - eagerly, or called directly - so the rows it writes are the
            # request's, and already name its cause. pghistory would fold a context opened here into
            # the request's and never take it back out, leaving every later row of that request
            # claiming to be this task's.
            return super().__call__(*args, **kwargs)
        headers = self.request.headers or {}
        cause = headers.get(self.history_context_header) or {"caused_by": "system"}
        with pghistory.context(**{**cause, **self.worker_history_context()}):
            return super().__call__(*args, **kwargs)
