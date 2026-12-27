"""
Each run of a project's Celery tasks, written down: who started it and how, its input with secrets hidden, how far it
is, what it came to, and a file it keeps - and starting, cancelling, running again and downloading by hand, as each
task's declaration lets a person.

Declare the tasks (`declarations.declare_task()`, `adopt_task()`), name the project's task and run models and the rest
in `ISIK['DJANGO']['TASKS']` (`conf`), and route `drf.TaskViewSet` and `drf.TaskRunViewSet`. See
docs/django/apps/tasks/README.md.
"""
