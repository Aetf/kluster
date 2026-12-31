"""The stack dispatch is the one place a run's blast radius is decided, so an
unknown stack must fail rather than silently declare nothing, and a known one
must run its own program and import no other. And the one door to another
stack's outputs opens on what the census of reads holds."""

import importlib
import sys

import process_sessions
import pytest
import pytest_asyncio
from mock_monitor import Recorder, run_with

from kluster import conventions, stacks
from kluster.lib.stacks import reference

#: A stack name the census does not carry, which is what the refusal is about.
UNKNOWN_STACK = 'dev'

#: The entrypoint's import, as `__main__.py` makes it. It prints every stack
#: program's module that came with it.
ENTRYPOINT = """\
import sys

import kluster.main
from kluster import stacks

print(' '.join(sorted(name for name in sys.modules if name.startswith(f'{stacks.__name__}.'))))
"""


@pytest_asyncio.fixture
async def selected_stack_is_unknown() -> Recorder:
    return await run_with(Recorder(), stack=UNKNOWN_STACK, preview=True)


@pytest.mark.parametrize('name', list(conventions.STACK_NAMES))
def test_each_stack_runs_the_program_named_after_it(name: conventions.STACK_NAMES) -> None:
    """`pulumi up -s apps` declares the applications, and nothing that belongs to another stack.

    Each program is the module the stack is named for, so the dispatch is held
    to the package's own layout rather than to a second copy of itself: a
    case wired to a neighbor's program would run that neighbor's resources
    under the wrong stack's state.
    """
    own = importlib.import_module(f'{stacks.__name__}.{name.replace("-", "_")}')

    assert stacks.program(name) is own.main


def test_the_entrypoint_loads_no_program_before_a_stack_is_selected() -> None:
    """What the entrypoint or the dispatch imports at its head, the run of every stack imports.

    It is asked in a process of its own, because this one holds whichever
    programs the cases before it imported.
    """
    entered = process_sessions.run([sys.executable, '-c', ENTRYPOINT], check=True, text=True, timeout=50)

    assert entered.stdout.split() == []


@pytest.mark.asyncio
async def test_an_unknown_stack_is_refused(selected_stack_is_unknown: Recorder) -> None:
    with pytest.raises(ValueError, match='no program for stack') as refused:
        await stacks.run_selected()

    assert all(name in str(refused.value) for name in conventions.STACK_NAMES)


@pytest.mark.parametrize(
    ('reader', 'read'),
    [(conventions.STACK_NAMES.dns, conventions.STACK_NAMES.apps), (UNKNOWN_STACK, conventions.STACK_NAMES.physical)],
)
@pytest.mark.asyncio
async def test_a_read_the_readers_row_does_not_name_is_refused(reader: str, read: str) -> None:
    """The deploy chain orders applies by the census, so a read outside it would be of outputs still moving."""
    _ = await run_with(Recorder(), stack=reader)

    with pytest.raises(ValueError, match=f'{reader} reads the outputs of {read}'):
        _ = reference(read)
