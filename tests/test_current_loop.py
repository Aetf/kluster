"""A plain case finds no event loop of another case's, nor one its module shares, whatever ran before it.

`conftest` unsets the thread's current loop before each case is set up and
keeps a shared loop from becoming it, so a plain case that makes a Pulumi
output fails in every order rather than in some (framework/testing.md §2).
The property is about what one case finds of what others left, so it is held
in a child run of cases in order, under this directory's `conftest`, as
`tests/test_tracked_outputs.py` holds its own.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import process_sessions

ROOT = Path(__file__).parent.parent

#: Each case that asks for a loop does so right after one was left current:
#: by the case before it, or by the shared loop its own set-up makes. The last
#: has a loop of its own, on which a plain fixture makes an output, and a
#: runner of a wider scope set up after the case's own, as `loop_scope='class'`
#: makes one here, takes nothing from it.
CHILD = """
import asyncio

import pulumi
import pytest
import pytest_asyncio


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def shared() -> None: ...


@pytest_asyncio.fixture(loop_scope='class')
async def on_a_wider_loop_set_up_late() -> None: ...


@pytest_asyncio.fixture
async def own() -> None: ...


def make_an_output() -> pulumi.Output[str]:
    return pulumi.CustomResource('test:index:Thing', 'thing').urn


@pytest.fixture
def loop_of_an_output(own: None, on_a_wider_loop_set_up_late: None) -> asyncio.AbstractEventLoop:
    return asyncio.ensure_future(make_an_output().future()).get_loop()


def test_a_case_leaves_a_loop_current() -> None:
    asyncio.set_event_loop(asyncio.new_event_loop())


def test_the_next_case_is_refused_an_output() -> None:
    with pytest.raises(RuntimeError, match='no current event loop'):
        make_an_output()


def test_a_case_beside_a_shared_loop_is_refused_an_output(shared: None) -> None:
    with pytest.raises(RuntimeError, match='no current event loop'):
        make_an_output()


@pytest.mark.asyncio
async def test_a_plain_fixture_makes_an_output_on_the_cases_own_loop(
    loop_of_an_output: asyncio.AbstractEventLoop,
) -> None:
    assert loop_of_an_output is asyncio.get_running_loop()
"""

#: The child's configuration: none of `pyproject.toml`'s, so that it runs its
#: cases in order in one process whatever the parent's options are.
CONFIGURATION = '[pytest]\nasyncio_default_fixture_loop_scope = function\n'

#: A stop-loss on the child run, below the per-case bound.
TIMEOUT = 50


def test_a_plain_case_finds_no_loop_but_its_own(tmp_path: Path) -> None:
    (tmp_path / 'test_child.py').write_text(CHILD)
    (tmp_path / 'pytest.ini').write_text(CONFIGURATION)
    environment = {**os.environ, 'PYTHONPATH': str(ROOT / 'tests')}

    run = process_sessions.run(
        [
            sys.executable,
            '-m',
            'pytest',
            '-c',
            str(tmp_path / 'pytest.ini'),
            '-p',
            'conftest',
            '-p',
            'no:cacheprovider',
            '-q',
            str(tmp_path / 'test_child.py'),
        ],
        cwd=tmp_path,
        env=environment,
        text=True,
        timeout=TIMEOUT,
        check=False,
    )

    assert run.returncode == 0, run.stdout + run.stderr
    assert '4 passed' in run.stdout, run.stdout
