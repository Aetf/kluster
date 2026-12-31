"""`typecheck` runs the check in its own environment and under its heap, and fails a run that emptied its type cache.

A run that kept its cache exits as the check did.

The exits are read against a stand-in: a Python process printing what
basedpyright prints. The environment is read on the real check, over a tree
made for it, and the heap `main` hands the check on the Node basedpyright runs
on. The last case runs the real check over a generated tree
that outgrows a small heap in a few seconds, as a full run of this tree
outgrows Node's default one: the pinned
basedpyright run on it under that heap prints the line `typecheck` looks for,
and still drops the report of a stale ignore. That case is the tripwire of the layer `typecheck` holds: when
the defect is fixed upstream, it fails and names the layer to remove.

Node counts its young generation, 192 MiB by default, into the limit
basedpyright measures against, so with a small old space it runs out before
basedpyright's threshold of 0.857 of the limit is reached. The tree's runs
take that share out with `--max-semi-space-size=1`.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import venv
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts import typecheck


def checker(*lines: str, status: int = 0) -> list[str]:
    """A command that prints `lines` and exits with `status`, as basedpyright would."""
    return [sys.executable, '-c', f'print(*{lines!r}, sep="\\n"); raise SystemExit({status})']


EVICTION_LINE = f'{typecheck.EVICTION}. Used 3738MB out of 4288MB.'

#: An old space the generated tree outgrows.
SMALL_HEAP_MB = 120
#: Takes the young generation's share out of the heap limit (module docstring).
SMALL_YOUNG_GENERATION = '--max-semi-space-size=1'
#: One run over the generated tree takes about three seconds.
STOP_LOSS = 45

#: The stale ignore the removal case plants, and the report basedpyright makes of it.
STALE_IGNORE = 'X: int = 1  # pyright: ignore[reportAttributeAccessIssue]\n'
UNNECESSARY = 'Unnecessary "# pyright: ignore"'


def outgrown_tree(root: Path) -> Path:
    """A project of 81 files that outgrows `SMALL_HEAP_MB`, whose `f0.py` carries a stale ignore.

    Every other file imports `f0`, so a file checked before an eviction is
    parsed again after it, which is the file whose report goes missing.
    """
    _ = (root / 'pyrightconfig.json').write_text(
        '{"typeCheckingMode": "standard", "reportUnnecessaryTypeIgnoreComment": "error"}'
    )
    _ = (root / 'f0.py').write_text(STALE_IGNORE)
    cls = 'class C{j}:\n    def m(self, a: int, b: str) -> dict[str, list[int]]:\n        return {{b: [a, {j}]}}\n'
    body = ''.join(cls.format(j=j) + f'v{j} = C{j}().m({j}, "x")\n' for j in range(40))
    for i in range(1, 81):
        _ = (root / f'f{i}.py').write_text(f'from f0 import X\n\n{body}Y = X\n')
    return root


@pytest.mark.parametrize('status', [0, 1, 3])
def test_a_run_that_kept_its_cache_exits_as_the_check_did(status: int, capsys: pytest.CaptureFixture[str]) -> None:
    lines = ('/repo/src/a.py', '  /repo/src/a.py:3:1 - error: oops', '1 error, 0 warnings, 0 notes')
    assert typecheck.check(checker(*lines, status=status), os.environ) == status
    assert capsys.readouterr().out.splitlines() == list(lines)


def test_a_clean_run_that_emptied_its_cache_fails(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    lines = ('Found 376 source files', EVICTION_LINE, EVICTION_LINE, '0 errors, 0 warnings, 0 notes')
    assert typecheck.check(checker(*lines), os.environ) == typecheck.EVICTED
    assert capsys.readouterr().out.splitlines() == list(lines)
    assert 'emptied its type cache 2 times,' in caplog.text


def test_a_run_logs_the_peak_resident_memory_of_the_check() -> None:
    """The peak is the check's: a stand-in holding `held` MiB peaks above it, and not far above it.

    `main` runs in an interpreter of its own, as the gate runs it: the peak
    Linux reports for the check also counts the peak of the process it was
    started from, which a test process would set (`check`).
    """
    held = 256
    holder = (sys.executable, '-c', f'held = b"x" * ({held} << 20)')
    program = f'from kluster.scripts import typecheck as t; t.COMMAND = {holder!r}; raise SystemExit(t.main([]))'
    run = process_sessions.run([sys.executable, '-c', program], timeout=STOP_LOSS, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    peak = re.search(r'peaked at (\d+) MiB resident', run.stderr)
    assert peak, run.stderr
    assert held <= int(peak[1]) < held + 128


def test_a_failed_run_that_emptied_its_cache_keeps_the_checks_status(caplog: pytest.LogCaptureFixture) -> None:
    assert typecheck.check(checker(EVICTION_LINE, '1 error, 0 warnings, 0 notes', status=1), os.environ) == 1
    assert 'emptied its type cache once,' in caplog.text


def test_a_stray_venv_does_not_change_the_environment_the_check_reads(tmp_path: Path) -> None:
    """An import only this environment has resolves, though the project's root holds an empty `.venv`."""
    venv.create(tmp_path / '.venv', symlinks=True)
    _ = (tmp_path / 'pyrightconfig.json').write_text('{"typeCheckingMode": "standard"}')
    _ = (tmp_path / 'module.py').write_text('import pytest\n\nX = pytest.approx(1.0)\n')
    run = process_sessions.run([*typecheck.COMMAND, '-p', str(tmp_path)], timeout=STOP_LOSS, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


#: In place of basedpyright, the Node it runs on: it prints the limit of its
#: heap, in MiB, and the line of an eviction.
NODE = (
    sys.executable,
    '-m',
    'nodejs_wheel',
    '-e',
    f'console.log(v8.getHeapStatistics().heap_size_limit / 2 ** 20); console.log({EVICTION_LINE!r})',
)


@pytest.mark.parametrize('caller', [SMALL_YOUNG_GENERATION, f'{SMALL_YOUNG_GENERATION} --max-old-space-size=4096'])
def test_main_hands_the_check_its_heap_over_the_callers_and_fails_an_eviction(caller: str) -> None:
    """`HEAP_MB` is the limit whether or not the caller names a larger one, and the caller's young generation is kept.

    The limit Node gives is the two together, and a young generation of
    `SMALL_YOUNG_GENERATION` is a few MiB where Node's own is far larger.
    """
    program = (
        'from kluster.scripts import typecheck as t; '
        f't.HEAP_MB = {SMALL_HEAP_MB}; t.COMMAND = {NODE!r}; raise SystemExit(t.main([]))'
    )
    run = process_sessions.run(
        [sys.executable, '-c', program],
        env={**os.environ, 'NODE_OPTIONS': caller},
        timeout=STOP_LOSS,
        text=True,
    )
    assert run.returncode == typecheck.EVICTED, run.stdout + run.stderr
    assert SMALL_HEAP_MB <= float(run.stdout.splitlines()[0]) <= SMALL_HEAP_MB + 4


def test_basedpyright_still_drops_the_report_after_an_eviction(tmp_path: Path) -> None:
    """While this passes, the layer is needed. When it fails, remove the layer that `kluster.scripts.typecheck` lists."""
    tree = outgrown_tree(tmp_path)

    def run(heap_mb: int) -> subprocess.CompletedProcess[str]:
        options = f'{SMALL_YOUNG_GENERATION} --max-old-space-size={heap_mb}'
        command = [*typecheck.COMMAND, '-p', str(tree)]
        return process_sessions.run(command, env={**os.environ, 'NODE_OPTIONS': options}, timeout=STOP_LOSS, text=True)

    kept = run(typecheck.HEAP_MB).stdout
    assert typecheck.EVICTION not in kept and UNNECESSARY in kept, (
        f"the fixture's ignore is not one basedpyright reports:\n{kept}"
    )
    evicted = run(SMALL_HEAP_MB)
    # At the start of a line, where `check` looks for it.
    assert any(line.startswith(typecheck.EVICTION) for line in evicted.stdout.splitlines()), (
        f'the fixture no longer outgrows {SMALL_HEAP_MB} MiB: resize it'
    )
    assert evicted.returncode in (0, 1), (
        f'the run at {SMALL_HEAP_MB} MiB ended without a verdict (exit {evicted.returncode}): resize the fixture'
    )
    assert UNNECESSARY not in evicted.stdout, (
        'basedpyright reported a stale ignore in a file it parsed again after emptying its type cache: '
        'the defect is fixed, so remove the layer that kluster.scripts.typecheck lists'
    )
