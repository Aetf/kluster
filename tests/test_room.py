"""`room.take`: a command waits for its units and for memory, first come first served, and never where it is alone.

The machine is a pool of four units in a case's own directory, with as much
memory as the case says. Another command is another holder of the same locks,
which this process can be as well, and a pause does what the case scripted.
"""

from __future__ import annotations

import fcntl
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts import room
from kluster.scripts.dispatch import products

POOL = 4
PLENTY = 1000.0
BOUND = 30.0

#: What says that a command runs in the room of the one above it, which this run's own is taken for unless it is unset.
IN_A_ROOM = (room.HELD, room.GATE_RUN_HELD)


class _Machine:
    """`room`'s machine and its `time`: each pause does the next thing a case scripted, and one past the last fails it."""

    def __init__(self) -> None:
        self.available = PLENTY
        self.events: list[Callable[[], object]] = []

    def sleep(self, _seconds: float) -> None:
        assert self.events, 'it waits, and nothing is left to happen'
        self.events.pop(0)()

    def monotonic(self) -> float:
        return 0


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Machine:
    machine = _Machine()
    for held in IN_A_ROOM:
        monkeypatch.delenv(held, raising=False)
    monkeypatch.setattr(room, 'lock_directory', lambda: tmp_path)
    monkeypatch.setattr(room, 'pool_size', lambda: POOL)
    monkeypatch.setattr(room, 'available_gib', lambda: machine.available)
    monkeypatch.setattr(room, 'time', machine)
    return machine


def _end(held: list[int]) -> None:
    for file in held:
        os.close(file)


def _lockable(path: Path, how: int = fcntl.LOCK_EX) -> bool:
    """Whether another command could take the lock at `path` this instant."""
    with path.open('a') as file:
        try:
            fcntl.flock(file, how | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def test_a_unit_is_one_commands_at_a_time(machine: _Machine) -> None:
    first = room.take(3)
    second = room.take(1)
    machine.events = [lambda: _end(second), lambda: _end(first)]

    _ = room.take(2)

    assert machine.events == []


def test_free_units_wait_for_memory_and_a_command_alone_does_not(machine: _Machine) -> None:
    machine.available = 0
    # It asks for more than there is, and has the whole pool.
    alone = room.take(POOL + 1)
    _end(alone)

    _ = room.take(1)
    # The unit of the first is counted as well, since nothing says that it has taken any of its memory yet.
    machine.available = 3 * room.UNIT_GIB - 0.1

    def freed() -> None:
        machine.available = 3 * room.UNIT_GIB

    machine.events = [lambda: None, freed]
    _ = room.take(2)

    assert machine.events == []


def test_nobody_passes_the_one_that_waits(machine: _Machine, tmp_path: Path) -> None:
    queue = tmp_path / 'room.queue'
    first = room.take(3)
    behind: list[bool] = []
    # There is a unit left for a smaller one, which has to come by the queue first.
    machine.events = [lambda: behind.append(_lockable(queue)), lambda: _end(first)]

    _ = room.take(2)

    assert behind == [False]
    assert _lockable(queue)


@pytest.mark.parametrize('held', IN_A_ROOM)
def test_what_a_command_starts_runs_in_its_room(machine: _Machine, monkeypatch: pytest.MonkeyPatch, held: str) -> None:
    _ = room.take(POOL)
    monkeypatch.setenv(held, 'the directory')
    assert room.take(1) == []
    assert machine.events == []


#: A small pool in the directory `ROOM`, for a program that has a command of the gate's take its room there.
SMALL_POOL = f"""
import fcntl, os
from pathlib import Path
from kluster.scripts import room

room.lock_directory = lambda: Path(os.environ['ROOM'])
room.pool_size = lambda: {POOL}


def taken() -> int:
    count = 0
    for unit in Path(os.environ['ROOM']).glob('room.unit.*'):
        with unit.open() as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                count += 1
    return count
"""


def _gate_command(tmp_path: Path, *argv: str) -> str:
    """What a command of the gate's prints, run beside `SMALL_POOL` as `small_pool` and with no room of a run above it."""
    (tmp_path / 'small_pool.py').write_text(SMALL_POOL)
    (tmp_path / 'room').mkdir()
    environment = {name: value for name, value in os.environ.items() if name not in IN_A_ROOM}
    path = os.pathsep.join([str(tmp_path), str(Path(__file__).parent)])
    run = process_sessions.run(
        [sys.executable, *argv],
        cwd=tmp_path,
        env={**environment, 'ROOM': str(tmp_path / 'room'), 'PYTHONPATH': path},
        text=True,
        timeout=BOUND,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    return run.stdout


@pytest.mark.parametrize(('workers', 'units'), [(2, 2), (1, 0)])
def test_pytest_has_a_unit_for_each_worker_while_its_cases_run(tmp_path: Path, workers: int, units: int) -> None:
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    (tmp_path / 'test_child.py').write_text(
        f'import small_pool\n\n\ndef test_child() -> None:\n    assert small_pool.taken() == {units}\n'
        # What a case starts runs in the room of its run.
        '    assert small_pool.room.take(1) == []\n'
    )
    plugins = ('-p', 'small_pool', '-p', 'conftest')
    _ = _gate_command(tmp_path, '-m', 'pytest', '-c', 'pytest.ini', *plugins, '-n', str(workers), 'test_child.py')


def test_the_type_check_has_its_room_while_it_runs(tmp_path: Path) -> None:
    program = (
        'import sys, small_pool; from kluster.scripts import typecheck; '
        "typecheck.COMMAND = (sys.executable, '-c', 'import small_pool; print(small_pool.taken())'); "
        'raise SystemExit(typecheck.main([]))'
    )
    # It asks for more than this pool has.
    assert _gate_command(tmp_path, '-c', program).split() == [str(POOL)]


def test_a_gate_run_of_an_older_checkout_is_seen_and_sees(machine: _Machine, tmp_path: Path) -> None:
    machine.available = 0
    place = (tmp_path / room.GATE_RUN[0]).open('w')
    fcntl.flock(place, fcntl.LOCK_SH)
    machine.events = [place.close]

    _ = room.take(1)

    assert machine.events == []
    # It shares what is free, and takes what is not for a heavy command that runs.
    assert [_lockable(tmp_path / name, fcntl.LOCK_SH) for name in room.GATE_RUN].count(False) == 1


def test_a_killed_command_leaves_its_room(machine: _Machine, tmp_path: Path) -> None:
    program = (
        'import sys; from pathlib import Path; from kluster.scripts import room; '
        f'room.lock_directory = lambda: Path(sys.argv[1]); room.pool_size = lambda: {POOL}; '
        'held = room.take(1); print("runs", flush=True); sys.stdin.read()'
    )
    environment = {name: value for name, value in os.environ.items() if name not in IN_A_ROOM}
    with process_sessions.started(
        [sys.executable, '-c', program, str(tmp_path)],
        env=environment,
        stdin=process_sessions.PIPE,
        stdout=process_sessions.PIPE,
        text=True,
    ) as command:
        assert command.stdout is not None
        assert command.stdout.readline() == 'runs\n'
        unit = tmp_path / 'room.unit.0'
        assert not _lockable(unit)

        os.kill(command.pid, signal.SIGKILL)
        assert command.wait(timeout=BOUND) == -signal.SIGKILL
        assert _lockable(unit)


def test_a_machine_that_holds_no_dispatch_has_room_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for held in IN_A_ROOM:
        monkeypatch.delenv(held, raising=False)
    monkeypatch.setattr(products, 'ROOT', tmp_path / 'absent' / 'dispatch')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))

    # Of this machine's own size, and alone in that directory.
    assert len(room.take(1)) == 2
