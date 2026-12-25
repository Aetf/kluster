"""A drill under `tests/live/` runs on its opt-in alone, however a run comes to it (testing.md §5).

Each case is a child pytest over a stand-in under its `tmp_path`: a copy of
`tests/live/conftest.py` beside a drill that only leaves a file behind, and an
ordinary module next to them. No case names a drill of `tests/live/` itself.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import process_sessions
import pytest

if TYPE_CHECKING:
    import subprocess

TESTS = Path(__file__).parent

OPT_IN = 'RUN_LIVE_DRILLS'

#: A stop-loss on each child run, below the per-case bound.
TIMEOUT = 50

#: Leaves `<name>.imported` and `<name>.ran` in the directory the child runs in.
MODULE = """
from pathlib import Path

Path('{name}.imported').touch()


def test_leaves_a_trace() -> None:
    Path('{name}.ran').touch()
"""


@pytest.fixture
def stand_in(tmp_path: Path) -> Path:
    (tmp_path / 'live').mkdir()
    (tmp_path / 'live' / 'conftest.py').write_text((TESTS / 'live' / 'conftest.py').read_text())
    (tmp_path / 'live' / 'test_drill.py').write_text(MODULE.format(name='drill'))
    (tmp_path / 'test_unit.py').write_text(MODULE.format(name='unit'))
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    return tmp_path


def _run(directory: Path, *arguments: str, opt_in: bool) -> subprocess.CompletedProcess[str]:
    """A child pytest in `directory`, under this directory's `conftest`, which closes the file layer a drill runs in."""
    env = {name: value for name, value in os.environ.items() if name != OPT_IN}
    if opt_in:
        env[OPT_IN] = '1'
    return process_sessions.run(
        [sys.executable, '-m', 'pytest', '-c', 'pytest.ini', '-p', 'conftest', '-p', 'no:cacheprovider', *arguments],
        cwd=directory,
        env={**env, 'PYTHONPATH': str(TESTS)},
        text=True,
        timeout=TIMEOUT,
    )


def _traces(directory: Path) -> set[str]:
    return {path.name for pattern in ('*.imported', '*.ran') for path in directory.glob(pattern)}


def test_a_named_drill_is_refused_aloud_and_never_imported(stand_in: Path) -> None:
    run = _run(stand_in, 'test_unit.py', 'live/test_drill.py', opt_in=False)

    assert run.returncode != 0
    assert OPT_IN in run.stdout, run.stdout + run.stderr
    assert not _traces(stand_in) & {'drill.imported', 'drill.ran', 'unit.ran'}


def test_a_run_that_walks_into_the_drills_passes_over_them_in_silence(stand_in: Path) -> None:
    run = _run(stand_in, opt_in=False)

    assert run.returncode == 0, run.stdout + run.stderr
    assert _traces(stand_in) == {'unit.imported', 'unit.ran'}
    assert 'test_drill' not in run.stdout


def test_a_named_drill_runs_with_the_opt_in(stand_in: Path) -> None:
    run = _run(stand_in, 'live/test_drill.py', opt_in=True)

    assert run.returncode == 0, run.stdout + run.stderr
    assert _traces(stand_in) == {'drill.imported', 'drill.ran'}
