import fcntl
import os
import tempfile
from pathlib import Path

import pytest
from django.contrib.admin.sites import AdminSite
from hypothesis import HealthCheck, settings


# mutmut tests each mutant in its own fork()ed child process (see its __main__.py's main mutation
# loop) - a hypothesis-decorated test ends up running under a "different executor" than the one
# that ran it during mutmut's baseline/stats-collection pass in the parent, which is exactly what
# Hypothesis's differing_executors check exists to flag as a potential correctness issue. Here it's
# an artifact of the mutation-testing harness's own process model, not the tests - selected only
# via --hypothesis-profile=mutation (see pytest_add_cli_args in [tool.mutmut]), never the default.
settings.register_profile("mutation", suppress_health_check=[HealthCheck.differing_executors])


# mutmut runs up to `max_children` mutants concurrently, each its own fork()ed child process, all
# inheriting the identical settings.DATABASES from the parent. Left alone, every database-touching
# mutant running concurrently would derive and race to set up the exact same test database -
# pytest-django already ships this fix for pytest-xdist workers (django_db_modify_db_settings
# suffixes the name by worker id), but mutmut isn't xdist, so that path never engages. Claim one of
# a small, stable pool of suffixed names via a file lock instead, so concurrent children land on
# distinct databases - each slot's database is still migrated once and reused via --reuse-db by
# whichever later mutant next lands on that slot, not recreated per mutant.
_MUTMUT_DB_LOCKS_DIR = Path(tempfile.gettempdir()) / "isik-mutmut-db-locks"


@pytest.fixture(scope="session")
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix):
    # pytest-django's own suffix runs first: under xdist each worker gets its database, as without this override.
    mutant_under_test = os.environ.get("MUTANT_UNDER_TEST")
    if not mutant_under_test:
        # Not a mutmut mutant child (either plain pytest, or mutmut's own single-shot baseline/
        # stats run in the parent process) - nothing concurrent to isolate from.
        yield
        return

    from django.conf import settings as django_settings

    _MUTMUT_DB_LOCKS_DIR.mkdir(exist_ok=True)
    pool_size = (os.cpu_count() or 4) * 2
    lock_file = None
    slot = None
    for candidate in range(pool_size):
        f = open(_MUTMUT_DB_LOCKS_DIR / f"slot-{candidate}.lock", "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            continue
        lock_file, slot = f, candidate
        break

    if lock_file is None:
        # Pool exhausted - shouldn't happen at 2x cpu count, but fall back to the unsuffixed
        # default rather than hang; worst case reintroduces the race this exists to prevent.
        yield
        return

    for db_settings in django_settings.DATABASES.values():
        test_name = db_settings.get("TEST", {}).get("NAME")
        if not test_name:
            if db_settings["ENGINE"] == "django.db.backends.sqlite3":
                continue
            test_name = f"test_{db_settings['NAME']}"
        if test_name == ":memory:":
            continue
        db_settings.setdefault("TEST", {})
        db_settings["TEST"]["NAME"] = f"{test_name}_mutmut{slot}"

    try:
        yield
    finally:
        fcntl.flock(lock_file, fcntl.LOCK_UN)
        lock_file.close()


# _claimed_related_names is a process-global registry (isik.django.apps.common._model_makers),
# used by every X() maker to catch two attachments fighting over the same reverse-accessor name.
# mutmut runs each mutant in its own fork()ed child, which inherits whatever the parent's own
# single "clean tests" pass already claimed - a test building a fixed-name model under
# @isolate_apps (not uuid-suffixed) can then find its own related_name looks "already claimed" by
# that stale, inherited entry regardless of what the mutation under test actually did, silently
# masking the mutation instead of exercising it. Reset before every test so each one always starts
# from a genuinely empty registry, not whatever the parent process happened to leave behind.
def _throwaway(model):
    """A model a test built for itself: defined in a test module, and not the one Django's registry holds."""
    from django.apps import apps

    if not model.__module__.startswith("tests.") or model.__module__ == "tests.testapp.models":
        return False
    try:
        return apps.get_model(model._meta.label) is not model
    except LookupError:
        return True


def _pgid_wide_for_throwaway_models():
    """
    A throwaway model's Postgres function names, hashed wider than pgtrigger's five hex digits. Those are a
    million names, and every trigger a test's own model registers is checked against every function name in the
    run - the project's own models' among them, which nothing forgets - so a few hundred random model names a run
    make an unlucky one, refused as "already in use", a matter of time. A real model's name is pgtrigger's own:
    its migrations name it.
    """
    import hashlib

    import pgtrigger

    narrow = pgtrigger.Trigger.get_pgid

    def get_pgid(self, model):
        if not _throwaway(model):
            return narrow(self, model)
        return f"pgtrigger_{self.name}_{hashlib.sha1(self.get_uri(model).encode()).hexdigest()[:12]}"[:63].lower()

    pgtrigger.Trigger.get_pgid = get_pgid


_pgid_wide_for_throwaway_models()


@pytest.fixture(autouse=True)
def _forget_triggers_registered_by_the_test():
    # A test building a model of its own (isolate_apps, a fresh uuid name) registers its triggers in
    # pgtrigger's process-wide registry, which nothing empties. Each Postgres function name carries only a
    # 5-hex-digit hash, so across a run - and mutmut runs the suite twice in one process - two of those
    # throwaway models eventually hash alike and the second is refused. Forget them once the test is over;
    # popped rather than deleted, which would also edit the throwaway model's Meta.
    from pgtrigger.registry import _registry

    before = set(_registry)
    yield
    for uri in set(_registry) - before:
        _registry.pop(uri)


@pytest.fixture(autouse=True)
def _reset_claimed_related_names():
    from isik.django.apps.common import _model_makers

    _model_makers._claimed_related_names.clear()


def memoized():
    """Every function isik memoizes - tests/test_mutation_tooling.py checks none is missing."""
    from isik.cli import commands
    from isik.django.apps.common.db import models
    from isik.django.apps.common.db.richtext import formats
    from isik.django.apps.notifications import drf as notifications
    from isik.django.apps.notifications.channels import push
    from isik.django.apps.permissions import conf as permissions
    from isik.django.apps.tasks import drf as tasks
    from isik.django.apps.templated_fields import engine
    from isik.django.apps.templated_fields.policy import TemplatePolicy

    return [
        commands._command_class,
        models._primary_key_function,
        formats.load_schema,
        notifications.inbox_item_serializer,
        notifications.subscription_serializer,
        notifications.kind_narrowing_serializer,
        notifications.endpoint_serializer,
        notifications.delivery_serializer,
        notifications.device_serializer,
        push.client,
        push.web_client,
        permissions._vocabulary_of,
        tasks.run_serializer_class,
        engine._build_environment,
        engine._compile,
        TemplatePolicy.VARIABLES_ONLY.__func__,
        TemplatePolicy.STANDARD.__func__,
        TemplatePolicy.PERMISSIVE.__func__,
    ]


@pytest.fixture(autouse=True)
def _empty_memoized_caches():
    # A cache sits in front of mutmut's dispatch (scripts/mutmut_decorators.py), so a mutant of a
    # memoized function is only tested if its cache starts empty, rather than answered from what the
    # original computed in the process mutmut forked it from.
    for function in memoized():
        function.cache_clear()


@pytest.fixture
def admin_site():
    return AdminSite()


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser(username="admin", email="admin@example.com", password="password")
