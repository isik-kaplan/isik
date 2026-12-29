"""
isik's beat scheduler - `CELERY_BEAT_SCHEDULER = "isik.django.apps.scheduling.scheduler:Scheduler"`. Its schedule is
the declared tasks, each in every partition `PARTITIONS` names for it, as `state.effective()` says - paused ones left
out - read again every `beat_max_loop_interval`, so what staff change, and a partition come or gone, reaches beat
within it. A partition's run carries `PARTITION_HEADER`; a partition without its row gets one as it's read. Each
task's last run is kept on its row, so a restart keeps its clock. At its start it reconciles the rows
(`state.reconcile(restart=True)`), and refuses a beat schedule of the Celery app's own beside the declarations, and a
declaration naming a task Celery doesn't have. With `HEARTBEAT` set, it touches that
file after each tick, so a container's healthcheck reads beat's liveness from the file's age - a tick comes at least
every `beat_max_loop_interval`.
"""

import pathlib
import time

from isik._internal import check_extra


check_extra("scheduling", "celery")

from celery import beat  # noqa: E402
from django.core.exceptions import ImproperlyConfigured  # noqa: E402
from django.db import close_old_connections  # noqa: E402

from isik._internal.translation import gettext as _  # noqa: E402
from isik.django.apps.scheduling import conf, state  # noqa: E402
from isik.django.apps.scheduling.swapping import get_task_state_model  # noqa: E402
from isik.django.scheduling import declared_tasks  # noqa: E402


class Scheduler(beat.Scheduler):
    def setup_schedule(self):
        self._refuse_what_cant_run()
        state.reconcile(restart=True)
        self.data = {}
        self._read()

    def _refuse_what_cant_run(self):
        if self.app.conf.beat_schedule:
            raise ImproperlyConfigured(
                _(
                    "The Celery app has a beat schedule of its own beside isik's scheduler: %(names)s - declare each "
                    "with scheduled_task()."
                )
                % {"names": ", ".join(sorted(self.app.conf.beat_schedule))}
            )
        self.app.loader.import_default_modules()
        unknown = sorted(task.task for task in declared_tasks().values() if task.task not in self.app.tasks)
        if unknown:
            raise ImproperlyConfigured(
                _("Scheduled tasks name Celery tasks that don't exist: %(tasks)s.") % {"tasks": ", ".join(unknown)}
            )

    def tick(self):
        # Beat's loop calls it bare - its parameters are Celery's internal defaults.
        interval = super().tick()
        heartbeat = conf.configured().get("HEARTBEAT")
        if heartbeat:
            pathlib.Path(heartbeat).touch()
        return interval

    def reserve(self, entry):
        """The entry's next run, as Celery's - with its last run written to its row, for a restart to read back."""
        new = super().reserve(entry)
        close_old_connections()
        name, partition = self._keys[new.name]
        get_task_state_model()._default_manager.filter(name=name, partition=partition).update(
            last_run_at=new.last_run_at
        )
        return new

    def _read(self):
        """
        The schedule, as the declarations and the rows say now - each entry's last run kept, and at a start read
        from its row.
        """
        close_old_connections()
        tasks = declared_tasks()
        wanted = [(name, partition) for name, task in tasks.items() for partition in state.partitions(task)]
        saved = state.rows()
        missing = [key for key in wanted if key not in saved]
        if missing:
            saved = state.add_rows(missing)
        entries, keys = {}, {}
        for name, partition in wanted:
            task, row = tasks[name], saved[name, partition]
            current = state.effective(task, saved.get((name, None)), row if partition is not None else None)
            if current.paused or current.schedule is None:
                continue
            key = name if partition is None else f"{name}@{partition}"
            previous = self.data.get(key)
            entries[key] = self.Entry(
                name=key,
                task=task.task,
                schedule=current.schedule,
                args=task.args,
                kwargs=task.kwargs,
                options=task.options_in(partition),
                last_run_at=previous.last_run_at if previous is not None else row.last_run_at,
                app=self.app,
            )
            keys[key] = name, partition
        self.data, self._keys = entries, keys
        self._read_at = time.monotonic()

    @property
    def schedule(self):
        if time.monotonic() - self._read_at >= self.max_interval:
            self._read()
        return self.data
