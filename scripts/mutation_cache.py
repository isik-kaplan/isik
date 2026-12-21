"""
Keep `mutants/` between runs, and throw away only what a change could have made wrong.

mutmut keeps a stored verdict wherever the function it mutates is unchanged, re-traces only tests it
has never seen, and copies a file into `mutants/` only when no copy is there. Run after run that is
fast, and wrong in four ways that all read as a clean or an ordinary result:

- A test edited in place keeps its old trace - mutmut knows tests by name, not by content - and every
  kill it earned is kept, earned or not. A weakened test leaves its kills standing.
- A changed module is never re-traced either. A function the map has no tests for is marked "no tests"
  without running anything, so new code reached by an existing test reads as untested, and an
  unchanged function a new caller reaches keeps whatever it was marked before.
- A kill earned through code that has since changed is kept: mutmut only re-tests a function whose own
  body changed, never one whose callee did.
- A deleted file's copy stays in `mutants/`, where the suite runs, so a deleted test still runs and a
  deleted module still imports.

So before each run this compares every file that can reach a run - what mutmut copies into `mutants/`
and what decides how it mutates - against a hash of each taken before the last one, and then:

- Any change resets every stored verdict that is not a kill. That costs almost nothing: mutmut marks a
  mutant whose function still has no tests "no tests" again without running it, and survivors and
  timeouts are what a run is for. Narrowing this is how an unchanged function's stale "no tests"
  survives a change that gave it tests.
- A changed or deleted test, and a changed or deleted source module, make every test that touched them
  stale: those tests leave the stats map, so mutmut re-traces them. A test module is hashed in units -
  each test function and Test* class, and the rest of the file - so an edit to one test makes only its
  own tests stale, and an edit to an import, a fixture or a helper makes the whole file's stale.
- A kill is reset when the test that earned it is stale, as the kill log `tests/mutation_ordering.py`
  writes names it: a test that is unchanged and reached no changed code fails the mutant the same way
  again. A kill the log doesn't name is reset when any stale test reached its function.
- A deleted file's copy goes from `mutants/`, and a changed module's copy too, so mutmut regenerates it
  whatever the file times say. Its `.meta` stays: that is where mutmut keeps each unchanged function's
  verdict.
- Anything else that changed - shared test code, settings, migrations, a non-Python file the package
  carries, the dependencies, the config, this tooling - can change what any test does, so the whole of
  `mutants/` goes and the run starts cold. So does a missing baseline or stats map, and `--full`.

What it still can't see: a test that reaches new code only through something the trace doesn't
record - module-level code, or a framework calling a function registered at import time - without
touching any changed function. Its new code reads as "no tests" until the next full run, which errs
toward a run that is red, never toward one that is green.
"""

import ast
import fnmatch
import hashlib
import json
import shutil
import tomllib
from pathlib import Path

from mutmut.utils.format_utils import get_module_from_key, mangled_name_from_mutant_name


BASELINE = "mutation-baseline.json"
STATS = "mutmut-stats.json"
# tests/mutation_ordering.py's log, written from inside `mutants/`: which test killed each mutant.
KILLS = "mutation-kills.jsonl"
# The same log as a cold start keeps it: for ordering only, since none of the verdicts it names are left.
PRIOR = "mutation-kills-prior.jsonl"
# Never a change to a run: generated from the sources, and read only by tests skipped under mutmut - the catalog
# checks in tests/test_translations.py. Translation at run time reads .mo files, never the template.
UNWATCHED = ("*.pot",)
# mutmut's own reading of its exit codes - mutmut.stats.status_by_exit_code - for the two it calls killed.
KILLED = frozenset({1, 3})


def _mutmut_config(root):
    return tomllib.loads((root / "pyproject.toml").read_text())["tool"]["mutmut"]


def watched(root):
    """What can change a run: the sources and tests mutmut copies, the config, the lockfile, this tooling."""
    return [*_mutmut_config(root)["source_paths"], "tests", "scripts", "pyproject.toml", "uv.lock"]


def _units(source):
    """{name: hash} for each test function and Test* class of a test module, and "" for the rest of it."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"": hashlib.sha256(source).hexdigest()}
    units, rest = {}, []
    for node in tree.body:
        is_unit = (isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")) or (
            isinstance(node, ast.ClassDef) and node.name.startswith("Test")
        )
        # ast.dump leaves out positions and comments, so moving a test or rewording a comment changes nothing.
        (units.setdefault(node.name, []) if is_unit else rest).append(ast.dump(node))
    units[""] = rest
    return {name: hashlib.sha256("\n".join(dumps).encode()).hexdigest() for name, dumps in units.items()}


def fingerprint(root):
    """
    {key: content hash} for every watched file, bytecode caches and UNWATCHED left out. A file's key is its path
    relative to root; a test module is split into units - "path::name" for each test function and Test* class,
    "path" for everything else in it - so a change to one test makes only that test stale.
    """
    hashes = {}
    for entry in watched(root):
        base = root / entry
        for path in [base] if base.is_file() else sorted(base.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if (
                path.is_file()
                and "__pycache__" not in path.parts
                and not any(fnmatch.fnmatch(relative, pattern) for pattern in UNWATCHED)
            ):
                if is_test_module(relative):
                    for name, digest in _units(path.read_bytes()).items():
                        hashes[f"{relative}::{name}" if name else relative] = digest
                else:
                    hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def is_source_module(root, path):
    """A file mutmut mutates: Python under a source path that `do_not_mutate` doesn't exclude."""
    config = _mutmut_config(root)
    return (
        path.endswith(".py")
        and any(path.startswith(f"{source}/") for source in config["source_paths"])
        and not any(fnmatch.fnmatch(path, pattern) for pattern in config.get("do_not_mutate", []))
    )


def is_test_module(path):
    """A file of tests pytest collects - anything else under tests/ is shared by them."""
    return path.startswith("tests/") and Path(path).name.startswith("test_") and path.endswith(".py")


def module_of(path):
    """The dotted module a source file is - the prefix of its functions' keys in the stats map."""
    module = Path(path).with_suffix("").as_posix().replace("/", ".")
    return module.removesuffix(".__init__")


def _start_cold(mutants, current, reason):
    log = mutants / KILLS
    kept = log.read_bytes() if log.exists() else None
    shutil.rmtree(mutants, ignore_errors=True)
    mutants.mkdir()
    if kept is not None:
        (mutants / PRIOR).write_bytes(kept)
    (mutants / BASELINE).write_text(json.dumps(current, indent=4, sort_keys=True))
    return f"full run: {reason}"


def _remove_copies(mutants, paths):
    """Remove each path's copy and mutmut's data for it, then any directory that leaves empty."""
    for path in paths:
        for copy in (mutants / path, mutants / f"{path}.meta", mutants / f"{path}.spans"):
            copy.unlink(missing_ok=True)
        parent = (mutants / path).parent
        while parent != mutants and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


def _killers(mutants):
    """{mutant: the test that last killed it}, from the kill log - a kill with no line is judged by its reach."""
    killers = {}
    log = mutants / KILLS
    for line in log.read_text().splitlines() if log.exists() else []:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:  # a line a killed run left half-written
            continue
        killers[row["mutant"]] = row["test"]
    return killers


def _reset_verdicts(mutants, traced, stale_tests):
    """
    Unset every verdict that isn't a kill, and every kill a stale test could have earned: its killer's if the log
    names one - an unchanged test that reached no changed code fails the same way again - or else any test that
    reached its function. Returns the count.
    """
    killers = _killers(mutants)
    reset = 0
    for meta_path in sorted(mutants.rglob("*.meta")):
        meta = json.loads(meta_path.read_text())
        verdicts = meta["exit_code_by_key"]
        stale = [
            key
            for key, exit_code in verdicts.items()
            if exit_code is not None
            and (
                exit_code not in KILLED
                or (
                    {killers[key]}
                    if key in killers
                    # The same lookup mutmut makes for a mutant's tests in `_run`.
                    else traced.get(mangled_name_from_mutant_name(key.replace("__init__.", "")), set())
                )
                & stale_tests
            )
        ]
        if stale:
            verdicts.update(dict.fromkeys(stale))
            meta_path.write_text(json.dumps(meta, indent=4))
            reset += len(stale)
    return reset


def _in_unit(test, key):
    """Whether a test id is one of a unit's tests - "path::name" covers name, name[...] and name::..."""
    return test == key or test.startswith((f"{key}[", f"{key}::"))


def refresh(root=Path("."), *, full=False):
    """Make `mutants/` safe for a bare `mutmut run` to reuse, and say what was kept."""
    mutants = root / "mutants"
    current = fingerprint(root)
    if full:
        return _start_cold(mutants, current, "asked for")
    try:
        stored = json.loads((mutants / BASELINE).read_text())
        stats = json.loads((mutants / STATS).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return _start_cold(mutants, current, "no earlier run to build on")

    changed_keys = sorted(key for key in stored.keys() | current.keys() if stored.get(key) != current.get(key))
    if not changed_keys:
        return "nothing changed: every stored verdict stands"
    changed = sorted({key.partition("::")[0] for key in changed_keys})
    shared = [path for path in changed if not is_source_module(root, path) and not is_test_module(path)]
    if shared:
        return _start_cold(mutants, current, f"{shared[0]} changed, which any test can depend on")

    # A test module's own key covers everything in it that isn't a unit: its imports, fixtures and helpers.
    changed_tests = {path for path in changed_keys if is_test_module(path)}
    changed_units = [key for key in changed_keys if "::" in key]
    changed_modules = {module_of(path) for path in changed if is_source_module(root, path)}
    traced = {key: set(tests) for key, tests in stats["tests_by_mangled_function_name"].items()}
    known_tests = set(stats["duration_by_test"]).union(*traced.values())
    stale_tests = {
        test
        for test in known_tests
        if test.partition("::")[0] in changed_tests or any(_in_unit(test, key) for key in changed_units)
    }
    stale_tests |= {
        test for key, tests in traced.items() if get_module_from_key(key) in changed_modules for test in tests
    }

    _remove_copies(mutants, [path for path in changed if path not in current])
    for path in changed:
        if path in current and is_source_module(root, path):
            (mutants / path).unlink(missing_ok=True)
    reset = _reset_verdicts(mutants, traced, stale_tests)

    # Dropped from both: mutmut re-traces a test missing from duration_by_test, and a re-trace only adds
    # to tests_by_mangled_function_name - the stale test's old edges would stay beside its new ones.
    stats["tests_by_mangled_function_name"] = {key: sorted(tests - stale_tests) for key, tests in traced.items()}
    stats["duration_by_test"] = {
        test: duration for test, duration in stats["duration_by_test"].items() if test not in stale_tests
    }
    (mutants / STATS).write_text(json.dumps(stats, indent=4))
    (mutants / BASELINE).write_text(json.dumps(current, indent=4, sort_keys=True))
    return (
        f"{len(changed)} file(s) changed: {reset} verdict(s) reset, "
        f"{len(stale_tests)} test(s) to re-trace, every other verdict kept"
    )
