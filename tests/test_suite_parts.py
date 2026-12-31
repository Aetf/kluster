"""A case that ends its worker fails once, and the cases after it in its module still run.

`xdist` hands a unit of cases that a lost worker leaves to another one, the
case that it was lost in included. `suite_parts.LongestFirst` leaves that one
out, or it would end one worker after another. The scheduler is `xdist`'s to
call, so it is held in a child run, under this directory's `conftest`, on one
worker, which has the module whole.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import process_sessions

ROOT = Path(__file__).parent.parent

CHILD = """
import os


def test_before() -> None: ...


def test_that_ends_its_worker() -> None:
    os._exit(1)


def test_after() -> None: ...


def test_last() -> None: ...
"""

#: A stop-loss on the child run, below the per-case bound.
TIMEOUT = 50


def test_a_case_that_ends_its_worker_fails_once_and_the_others_run(tmp_path: Path) -> None:
    (tmp_path / 'test_child.py').write_text(CHILD)
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')

    run = process_sessions.run(
        [sys.executable, '-m', 'pytest', '-c', 'pytest.ini', '-p', 'conftest', '-n', '1', '-q', 'test_child.py'],
        cwd=tmp_path,
        env={**os.environ, 'PYTHONPATH': str(ROOT / 'tests')},
        text=True,
        timeout=TIMEOUT,
    )

    assert '1 failed, 3 passed' in run.stdout, run.stdout + run.stderr
    assert 'test_that_ends_its_worker' in run.stdout
