"""
`mutmut run`, with decorated functions mutated too - see `mutmut_decorators.py` - and `mutants/` kept
between runs, so a run re-tests only what a change could have affected - see `mutation_cache.py`.

    uv run python scripts/mutation_run.py                 # every mutant a change could have affected
    uv run python scripts/mutation_run.py --full          # every mutant, from nothing
    uv run python scripts/mutation_run.py "isik.common.*" # some
    uv run python scripts/mutation_run.py --shard 2/6     # one of six, as CI runs them - see mutation_shards.py
    uv run python scripts/mutation_run.py --stats-only    # only the map of tests every shard starts from
    uv run python scripts/mutation_run.py --map DIR       # this run's map from DIR, once the cache is refreshed

Run by path, not `-m scripts.mutation_run`, so `scripts` isn't imported as a package from this
checkout into every child mutmut forks from it.
"""

import shutil
import sys
from pathlib import Path

import mutation_cache
import mutation_shards
import mutmut_decorators


def main(argv):
    argv = list(argv)
    full = "--full" in argv
    if full:
        argv.remove("--full")
    stats_only = "--stats-only" in argv
    if stats_only and "--shard" in argv:
        raise SystemExit("--stats-only builds the map every shard starts from - it isn't one of them.")
    if stats_only:
        argv.remove("--stats-only")
        mutation_shards.stop_after_stats()
    if "--shard" in argv:
        at = argv.index("--shard")
        mutation_shards.install(*mutation_shards.parse(argv[at + 1]))
        del argv[at : at + 2]
    taken_map = None
    if "--map" in argv:
        at = argv.index("--map")
        taken_map = Path(argv[at + 1])
        del argv[at : at + 2]
    mutmut_decorators.install()
    print(mutation_cache.refresh(full=full))
    if taken_map is not None:
        # After the refresh, which judges the stored verdicts by the map they were earned under: a CI shard's own
        # last run's. The map built for this checkout then replaces it.
        shutil.copyfile(taken_map / mutation_cache.STATS, Path("mutants") / mutation_cache.STATS)
    from mutmut.__main__ import cli

    try:
        return cli(["run", *argv], standalone_mode=False) or 0
    except mutation_shards.StatsCollected:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
