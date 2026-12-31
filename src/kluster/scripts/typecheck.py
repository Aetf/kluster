"""`typecheck`: the gate's type check, basedpyright over the tree under a heap it does not exhaust.

    mise x uv -- uv run typecheck

It runs basedpyright with the project's configuration, `--pythonpath` naming
the interpreter it runs in itself, and `--stats`, under a Node heap limit of
`HEAP_MB`, prints everything basedpyright prints as it prints it, and exits
with basedpyright's own status, but for one case: a run that logged `EVICTION`
and was otherwise clean exits `EVICTED`. Every run then logs its peak resident
memory beside the heap at which basedpyright empties its type cache, so each
run reads the margin the tree has left under `HEAP_MB`.

`--pythonpath` is what makes the environment `uv run` chose the one imports
resolve in. Without it, and with no environment configured, basedpyright takes
`.venv/bin/python` in the project's root wherever that file exists, ahead of
the first `python3` on `PATH`. A `uv run` in a workspace that keeps its
environment elsewhere (docs/framework/dispatch.md §1.2), but without
`UV_PROJECT_ENVIRONMENT`, leaves such a `.venv`, and the check would read it,
stale or empty, with nothing in its output naming it.

basedpyright empties its type cache when its Node heap nears its limit, and a
file it parses again after that loses one report, and only that one:
`reportUnnecessaryTypeIgnoreComment` (`pyproject.toml`, beside that setting).
A run that empties the cache is complete for type errors and incomplete for
stale ignores, and its exit status does not say which files it skipped.
Node's default heap stops growing with the host's memory at an old space of
4096 MiB, so every runner, CI's included, gets at most a 4288 MB limit, and a
full run of this tree empties the cache several times over under it. Under
`HEAP_MB` a full run empties nothing, with room for the tree to grow. The
limit is a ceiling rather than an allocation: a run's resident memory is set
by the tree, and the heap Node lets the tree's garbage fill before collecting
it, which grows with the limit. A tree that outgrows it fails here by name,
which is why the run is judged by its log as well as by its status; the peak
each run logs is what shows it coming. basedpyright also empties the cache
once it holds too many entries, whatever the heap (`EVICTION_RATIO`), which
no heap cures and no line a run prints shows coming.

`--stats` is what makes basedpyright print the line: it raises the CLI's log
level to the one the line is logged at, as `--verbose` does, without the
hundreds of lines of import resolution `--verbose` adds. What it does add is
a table of timings after the summary.

The heap and the eviction check are one workaround layer, for a basedpyright
defect whose symptom microsoft/pyright#5202 describes. The layer is `HEAP_MB`,
`EVICTION_RATIO`, `EVICTION`, `EVICTED`, `environment`, `--stats` in `COMMAND`,
and all of `check` but the run of its command; every case of
`tests/test_typecheck.py` but the one over a stray `.venv`; and the sentences
that say the gate's check runs under a heap (AGENTS.md's gate bullet, the Types
step of `checks.yml`, the comment beside `reportUnnecessaryTypeIgnoreComment`
in `pyproject.toml`). The room a run takes, `UNITS`, is sized for `HEAP_MB` and
is measured again with the layer.
The layer goes once basedpyright reports an unnecessary ignore in a file it
parsed again, which is when the removal case in `tests/test_typecheck.py`
fails. An emptied cache then costs time and loses nothing, `main` runs
`COMMAND` and returns its status, and keeping a heap for speed is a separate
decision.

The script is not the layer, and stays. `--pythonpath` answers no defect, and
a command line cannot name the interpreter `uv run` gives it, so the
`typecheck` entry in `[project.scripts]`, the command lines that run it, the
exception in `tests/test_script_imports.py` and the case over a stray `.venv`
stay with it.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence

from kluster.scripts import room

log = logging.getLogger(__name__)

#: The Node heap limit a run gets, in MiB (`--max-old-space-size`). The margin
#: the tree grows into is the heap at which basedpyright empties its type cache,
#: `EVICTION_RATIO` of this limit, less a run's peak, which every run logs; the
#: limit is raised when that peak nears the point. It stays inside the memory of
#: the runner CI's type check runs on, GitHub's standard Linux runner for a
#: public repository, 16 GB (GitHub's "GitHub-hosted runners" reference,
#: "Standard GitHub-hosted runners for public repositories"): a run at the point
#: of eviction holds about 11 GiB with what Node keeps beside its heap, which
#: leaves the runner its own, so a tree that outgrows the limit is stopped by
#: the eviction check and not by the runner running out of memory.
HEAP_MB = 12288

#: The units of the machine's room a run takes (`kluster.scripts.room`): above its peak today, which every run logs,
#: and half a GiB short of what it holds at the point of eviction.
UNITS = 6

#: The share of the heap limit past which basedpyright empties its type cache:
#: it adds 5% to the heap it has used and empties the cache once that passes 0.9
#: of the limit (`_handleMemoryHighUsage`, `packages/pyright-internal/src/analyzer/program.ts`,
#: and `getUsedHeapRatio`, `cacheManager.ts`). The limit it reads also counts
#: Node's young generation, which `HEAP_MB` leaves out, so the point this gives
#: is a little early. It empties the cache as well, whatever the heap, once the
#: cache holds more than 0.9 of 2^24 entries, which a larger heap does not cure;
#: no line a run prints says how near that is. The line an eviction prints tells
#: the two apart: a heap it reports below this share of the limit it reports
#: means the entry count set it off.
EVICTION_RATIO = 0.9 / 1.05

#: How the line basedpyright logs each time it empties its type cache begins,
#: at the start of the line, before the heap it had used and its limit
#: (`CacheManager.emptyCache`, `packages/pyright-internal/src/analyzer/cacheManager.ts`).
EVICTION = 'Emptying type cache to avoid heap overflow'

#: The exit of a run that emptied its type cache and was otherwise clean: none
#: of basedpyright's `ExitStatus` values (0 to 4, in
#: `packages/pyright-internal/src/pyright.ts`). Node's own exits pass through
#: the launcher too, so the ERROR line, not the number, is what names an
#: eviction.
EVICTED = 5

#: The type check the gate runs: the project's configuration, the whole tree,
#: imports resolved in the environment this runs in, and the log level that
#: prints `EVICTION`.
COMMAND = (sys.executable, '-m', 'basedpyright', '--pythonpath', sys.executable, '--stats')


def build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog='typecheck',
        description=(
            "Type-check the tree with basedpyright under the project's configuration and a heap the tree does not "
            'exhaust, and fail a run that empties its type cache anyway, which drops the report of '
            'unnecessary `# pyright: ignore` comments.'
        ),
        epilog=f"exit status: basedpyright's own; {EVICTED} when it was 0 and the run emptied its type cache.",
    )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    _ = build_parser().parse_args(argv)
    _ = room.take(UNITS)
    log.info(
        'type-checking the tree with basedpyright under a %d MiB heap; a run takes one to two minutes, '
        'and basedpyright prints how long it took after its summary',
        HEAP_MB,
    )
    return check(COMMAND, environment(os.environ))


def environment(caller: Mapping[str, str]) -> dict[str, str]:
    """`caller` with the Node heap limit set to `HEAP_MB`, over any limit `NODE_OPTIONS` already names.

    The caller's other Node options stay. Node takes the last of two limits, so
    the one added here is the one a run gets.
    """
    options = f'{caller.get("NODE_OPTIONS", "")} --max-old-space-size={HEAP_MB}'.strip()
    return {**caller, 'NODE_OPTIONS': options}


def check(command: Sequence[str], env: Mapping[str, str]) -> int:
    """Run `command`, print its output as it comes, and return its status, or `EVICTED` for a clean run that evicted.

    It logs the run's peak resident memory, `command`'s and that of the
    processes it waited for, `node` among them, beside the heap at which
    basedpyright empties its type cache. The resident memory holds the heap
    and what Node keeps beside it, so it overstates the heap, and the margin it
    gives errs short. Linux also counts into a started process's peak the peak
    of the process that started it, here this one, which is small beside the
    check.
    """
    evictions = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env) as checker:
        for line in checker.stdout or ():
            _ = sys.stdout.write(line)
            _ = sys.stdout.flush()
            if line.startswith(EVICTION):
                evictions += 1
        _, wait_status, usage = os.wait4(checker.pid, 0)
        status = checker.returncode = os.waitstatus_to_exitcode(wait_status)
    log.info(
        'basedpyright peaked at %d MiB resident; it empties its type cache once its heap passes about %d MiB',
        usage.ru_maxrss // 1024,
        HEAP_MB * EVICTION_RATIO,
    )
    if not evictions:
        return status
    log.error(
        'basedpyright emptied its type cache %s, so files it parsed again went unchecked for unnecessary '
        '`# pyright: ignore` comments. Where the heap that line reports is past %.3f of the limit it reports, '
        'the tree needs a larger heap than the one it ran under (NODE_OPTIONS %r), which is HEAP_MB in '
        'kluster.scripts.typecheck; below it, the type cache passed the count of entries basedpyright allows, '
        'which no heap cures',
        'once' if evictions == 1 else f'{evictions} times',
        EVICTION_RATIO,
        env.get('NODE_OPTIONS', ''),
    )
    return status or EVICTED
