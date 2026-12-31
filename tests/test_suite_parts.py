"""The parts of a suite run each of its modules once, by the split `pytest_collect_file` of `tests/conftest.py` makes.

CI runs one part in each of several jobs, and a module that fell to none of
them would go unrun with every job green. The hook is pytest's to call, so it
is held in child runs, under this directory's `conftest`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import process_sessions

ROOT = Path(__file__).parent.parent

#: A suite of a few modules, one directory among them, whose count the parts do not divide.
MODULES = ('test_a', 'test_b', 'test_c', 'inner/test_d', 'inner/test_e', 'test_f', 'test_g')
PARTS = 3

#: A stop-loss on each child run, which nothing asserts on; the three stay below the per-case bound.
TIMEOUT = 18


def test_the_parts_together_run_every_module_once(tmp_path: Path) -> None:
    (tmp_path / 'inner').mkdir()
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    for module in MODULES:
        (tmp_path / f'{module}.py').write_text('def test_it() -> None: ...\n')

    ran: list[str] = []
    for part in range(PARTS):
        run = process_sessions.run(
            [
                *(sys.executable, '-m', 'pytest', '-c', 'pytest.ini', '-p', 'conftest', '-p', 'no:cacheprovider'),
                *('-q', '--collect-only', f'--part={part}/{PARTS}'),
            ],
            cwd=tmp_path,
            env={**os.environ, 'PYTHONPATH': str(ROOT / 'tests')},
            text=True,
            timeout=TIMEOUT,
        )
        assert run.returncode == 0, run.stdout + run.stderr
        ran += [line for line in run.stdout.splitlines() if '::' in line]

    assert sorted(ran) == sorted(f'{module}.py::test_it' for module in MODULES)
