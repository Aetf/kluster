"""`gate-run`: a command starts once the machine has room for it and for what those that run may still take.

The commands are a case's own directory, and the machine is a `_Machine`,
whose clock moves only as the case moves it. A command that has started lives
as long as its `Ticket`'s lock is held, and an elder is what the kernel sees of
one: an exclusive `flock` on a file of `PLACES`.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import sys
from collections.abc import Callable, Collection
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts import gate_run
from kluster.scripts.dispatch import products
from kluster.scripts.gate_run import HEAVY, PATIENCE, PLACES, SPARE_GIB, Host, Need, Ticket

LIGHT = Need(1, 1)

#: `gate-run` on the commands of the directory it is given, run as a program since it becomes its command.
PROGRAM = (
    'import sys; from pathlib import Path; from kluster.scripts import gate_run; '
    'sys.exit(gate_run.run(Path(sys.argv[1]), sys.argv[2:]))'
)
BOUND = 30.0


class _Machine:
    """A machine whose state a case sets; each pause does the next thing it scripted, and one past the last fails it."""

    def __init__(self, *, available: float | None = 1000, cores: int = 24, stalled: str = '') -> None:
        self.available = available
        self.cores = cores
        #: What something waits for all the time, if anything.
        self.stalled = stalled
        #: What each running command holds.
        self.held = 0.0
        self.clock = 1000.0
        self.events: list[Callable[[], object]] = []

    def read(self, pids: Collection[int]) -> Host:
        return Host(
            self.available, self.cores, {self.stalled: 100} if self.stalled else {}, dict.fromkeys(pids, self.held)
        )

    def now(self) -> float:
        return self.clock

    def pause(self) -> None:
        assert self.events, 'it waits, and nothing is left to happen'
        self.events.pop(0)()

    def pass_time(self, seconds: float) -> None:
        self.clock += seconds


def _came(directory: Path, machine: _Machine, need: Need) -> Ticket:
    """A command that has come, a second after the one before it."""
    machine.pass_time(1)
    return Ticket(directory, f'one of {need}', need, machine)


def _started(directory: Path, machine: _Machine, need: Need) -> Ticket:
    ticket = _came(directory, machine, need)
    assert ticket.start() == ''
    return ticket


def _end(ticket: Ticket) -> None:
    for lock in ticket.locks:
        os.close(lock)


def _elder(directory: Path, name: str) -> Callable[[], None]:
    """Take the place `name` as an elder does, or raise `BlockingIOError`; what comes back gives it up."""
    file = (directory / name).open('w')
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise
    return file.close


def _free_places(directory: Path) -> int:
    """How many places an elder finds free."""
    free = 0
    for name in PLACES:
        try:
            _elder(directory, name)()
        except BlockingIOError:
            continue
        free += 1
    return free


def test_what_has_just_started_is_counted_before_it_has_grown(tmp_path: Path) -> None:
    # Room for two heavy commands and a light one, and it stays free to the eye, as none of them has taken any yet.
    machine = _Machine(available=2 * HEAVY.gib + LIGHT.gib + SPARE_GIB)
    for _ in range(2):
        _ = _started(tmp_path, machine, HEAVY)

    assert _came(tmp_path, machine, HEAVY).start()
    # A light one passes the heavy one that there is no room for.
    _ = _started(tmp_path, machine, LIGHT)
    assert _came(tmp_path, machine, LIGHT).start()


def test_what_a_running_command_holds_is_not_counted_twice(tmp_path: Path) -> None:
    machine = _Machine()
    _ = _started(tmp_path, machine, HEAVY)
    machine.held = 8
    machine.available = HEAVY.gib - machine.held + SPARE_GIB + HEAVY.gib

    _ = _started(tmp_path, machine, HEAVY)


def test_a_command_past_its_need_lends_no_room(tmp_path: Path) -> None:
    machine = _Machine()
    _ = _started(tmp_path, machine, HEAVY)
    machine.held = HEAVY.gib + 5
    machine.available = SPARE_GIB + HEAVY.gib - 1

    assert _came(tmp_path, machine, HEAVY).start()


def test_cores_go_round_once(tmp_path: Path) -> None:
    machine = _Machine(cores=8)
    first = _started(tmp_path, machine, Need(1, 6))
    waits = _came(tmp_path, machine, Need(1, 4))
    assert waits.start()
    _ = _started(tmp_path, machine, Need(1, 2))

    _end(first)
    assert waits.start() == ''


def test_a_command_that_waited_long_is_passed_no_more(tmp_path: Path) -> None:
    machine = _Machine(available=HEAVY.gib + SPARE_GIB + 5)
    first = _started(tmp_path, machine, HEAVY)
    heavy = _came(tmp_path, machine, HEAVY)
    assert heavy.start()
    light = _started(tmp_path, machine, LIGHT)

    machine.pass_time(PATIENCE)
    assert heavy.start()
    newer = _came(tmp_path, machine, LIGHT)
    assert newer.start()
    # Nor does it lose the room that comes free to one that comes to look first.
    machine.available = HEAVY.gib + SPARE_GIB
    _end(first)
    _end(light)
    assert newer.start()
    assert heavy.start() == ''


def test_what_waits_starts_in_the_order_it_came(tmp_path: Path) -> None:
    machine = _Machine(available=HEAVY.gib + SPARE_GIB)
    runs = _started(tmp_path, machine, HEAVY)
    # So many that no other order of their files is theirs by chance.
    waiting = [_came(tmp_path, machine, HEAVY) for _ in range(7)]

    while waiting:
        _end(runs)
        for later in reversed(waiting[1:]):
            assert later.start()
        runs = waiting.pop(0)
        assert runs.start() == ''


def test_what_waits_starts_together_once_there_is_room_for_all(tmp_path: Path) -> None:
    machine = _Machine(available=HEAVY.gib + SPARE_GIB)
    runs = _started(tmp_path, machine, HEAVY)
    waiting = [_came(tmp_path, machine, LIGHT) for _ in range(3)]
    assert all(light.start() for light in waiting)

    _end(runs)
    # Whichever comes to look first.
    assert [light.start() for light in reversed(waiting)] == [''] * 3


def test_a_stopped_command_holds_nobody_up(tmp_path: Path) -> None:
    machine = _Machine(available=HEAVY.gib + SPARE_GIB)
    runs = _started(tmp_path, machine, HEAVY)
    stopped = _came(tmp_path, machine, HEAVY)
    newer = _came(tmp_path, machine, HEAVY)
    _end(runs)
    # The room is kept for its next try, which does not come.
    assert newer.start()

    machine.pass_time(gate_run.LAPSE)
    assert newer.start() == ''
    # Continued, it is the first of those that wait again.
    assert stopped.start()
    newest = _came(tmp_path, machine, HEAVY)
    _end(newer)
    assert newest.start()
    assert stopped.start() == ''


SHORT: dict[str, Callable[[], _Machine]] = {
    'a machine too small for two': lambda: _Machine(available=LIGHT.gib + SPARE_GIB),
    'a machine with a single core': lambda: _Machine(cores=1),
    'a machine that waits for cores': lambda: _Machine(stalled='cores'),
    'a machine that waits for memory': lambda: _Machine(stalled='memory'),
    'no word of its memory': lambda: _Machine(available=None),
}


@pytest.mark.parametrize('short', SHORT.values(), ids=SHORT)
def test_a_short_machine_runs_one_command_after_another(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, short: Callable[[], _Machine]
) -> None:
    machine = short()
    caplog.set_level(logging.INFO)
    first = _started(tmp_path, machine, LIGHT)
    second = _came(tmp_path, machine, LIGHT)
    said: list[int] = []
    machine.events = [lambda: said.append(len(caplog.records)), lambda: None, lambda: _end(first)]

    gate_run.wait(second, machine)

    assert machine.events == []
    # The wait is announced before its first pause, and not again at each one.
    assert said == [1] == [len(caplog.records)]


def test_an_elder_counts_as_a_heavy_command(tmp_path: Path) -> None:
    room = 2 * HEAVY.gib + SPARE_GIB
    machine = _Machine(available=room - 1)
    elder_ends = _elder(tmp_path, PLACES[0])
    heavy = _came(tmp_path, machine, HEAVY)

    assert heavy.start()
    _ = _started(tmp_path, machine, LIGHT)
    elder_ends()
    machine.available = room
    assert heavy.start() == ''


@pytest.mark.skipif(sys.platform != 'linux', reason='the kernel says who holds a lock in /proc/locks')
def test_what_an_elder_holds_is_not_counted_twice(tmp_path: Path) -> None:
    machine = _Machine(available=2 * HEAVY.gib + SPARE_GIB - 8)
    _ = _elder(tmp_path, PLACES[0])
    machine.held = 8

    _ = _started(tmp_path, machine, HEAVY)


def test_an_elder_finds_no_idle_machine_while_a_command_runs(tmp_path: Path) -> None:
    machine = _Machine()
    first = _started(tmp_path, machine, LIGHT)
    # One that waits, or that came and looked, keeps no place.
    machine.stalled = 'cores'
    waits = _came(tmp_path, machine, LIGHT)
    assert waits.start()
    assert _free_places(tmp_path) == 1

    machine.stalled = ''
    assert waits.start() == ''
    _end(first)
    assert _free_places(tmp_path) == 1


def test_an_elder_starts_beside_no_more_than_one_heavy_command(tmp_path: Path) -> None:
    machine = _Machine()
    _ = _started(tmp_path, machine, LIGHT)
    _ = _started(tmp_path, machine, HEAVY)
    assert _free_places(tmp_path) == 0


NEEDS = {
    'mise x uv -- uv run typecheck': HEAVY.cores,
    'timeout 600 mise x uv -- uv run pytest tests/test_age.py -n 0': 1,
    'pytest -n12': 12,
    '/venv/bin/python3.12 -m pytest --numprocesses=2 -n 3 -q': 3,
}


@pytest.mark.parametrize(('command', 'cores'), NEEDS.items(), ids=NEEDS)
def test_a_command_line_says_the_need(command: str, cores: int) -> None:
    assert gate_run.need_of(command.split()).cores == cores


def test_a_run_of_pytest_has_the_workers_of_its_options(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)
    suite = gate_run.need_of(['pytest'])
    assert suite.cores > 1
    assert suite.gib > gate_run.need_of(['pytest', '-n', '0']).gib

    monkeypatch.setenv('PYTEST_ADDOPTS', '-n 9')
    assert gate_run.need_of(['pytest']).cores == 9


@pytest.mark.parametrize('command', ['sh gate.sh pytest -n 0', 'env PYTEST_ADDOPTS=-n12 pytest'])
def test_what_is_not_known_to_be_light_is_heavy(command: str) -> None:
    assert gate_run.need_of(command.split()) == HEAVY


def test_memory_is_what_the_kernel_calls_available_and_what_the_arc_gives_back(tmp_path: Path) -> None:
    machine = gate_run.ThisMachine(tmp_path)
    assert machine.read(()).available is None
    _ = (tmp_path / 'meminfo').write_text('MemTotal:       16000000 kB\n')
    assert machine.read(()).available is None

    _ = (tmp_path / 'meminfo').write_text(
        f'MemTotal:       16000000 kB\nMemFree:          500000 kB\nMemAvailable:    {3 * 2**20} kB\n'
    )
    assert machine.read(()).available == 3

    arcstats = tmp_path / 'spl/kstat/zfs/arcstats'
    arcstats.parent.mkdir(parents=True)
    _ = arcstats.write_text(
        '9 1 0x01 147 39984 5310586216 198012345\n'
        'name                            type data\n'
        'c                               4    9000\n'
        f'c_min                           4    {2**30}\n'
        'c_max                           4    20000\n'
        f'size                            4    {5 * 2**30}\n'
        'compressed_size                 4    4000\n'
    )
    assert machine.read(()).available == 7


def test_a_stall_is_the_time_in_which_something_waited_for_cores_or_memory(tmp_path: Path) -> None:
    (tmp_path / 'pressure').mkdir()
    for file, some in (('cpu', 12.5), ('memory', 2.5), ('io', 60)):
        _ = (tmp_path / 'pressure' / file).write_text(
            f'some avg10={some:.2f} avg60=3.01 avg300=2.58 total=1068\nfull avg10=1.00 avg60=0.00 avg300=0.00 total=0\n'
        )
    # One reader of a slow disk is most of the third, and holds nobody up.
    assert sorted(gate_run.ThisMachine(tmp_path).read(()).stalled.values()) == [2.5, 12.5]


def test_a_command_holds_what_the_processes_under_it_hold(tmp_path: Path) -> None:
    for pid, parent, gib in ((10, 1, 1), (11, 10, 2), (12, 11, 4), (20, 1, 8)):
        (tmp_path / str(pid)).mkdir()
        _ = (tmp_path / str(pid) / 'status').write_text(
            f'Name:\tnode\nPid:\t{pid}\nPPid:\t{parent}\nVmRSS:\t   99999999 kB\nRssAnon:\t   {gib * 2**20} kB\n'
        )
    assert gate_run.ThisMachine(tmp_path).read({10, 30}).held == {10: 7, 30: 0}


def test_a_killed_command_is_gone(tmp_path: Path) -> None:
    machine = _Machine(available=0)
    argv = [sys.executable, '-c', PROGRAM, str(tmp_path), 'cat']
    with process_sessions.started(
        argv, stdin=process_sessions.PIPE, stdout=process_sessions.PIPE, text=True
    ) as command:
        assert command.stdin is not None
        assert command.stdout is not None
        _ = command.stdin.write('running\n')
        command.stdin.flush()
        assert command.stdout.readline() == 'running\n'
        waits = _came(tmp_path, machine, LIGHT)
        assert waits.start()

        os.kill(command.pid, signal.SIGKILL)
        assert command.wait(timeout=BOUND) == -signal.SIGKILL
        assert waits.start() == ''


def test_a_command_under_another_shares_its_room(tmp_path: Path) -> None:
    # One that waited for room of its own beside the one above it, on a machine too small for two, would wait for ever.
    gate = [sys.executable, '-c', PROGRAM, str(tmp_path)]
    assert process_sessions.run([*gate, *gate, 'true'], timeout=BOUND).returncode == 0
    assert len(list(tmp_path.glob(f'{gate_run.FILES}*'))) == 1


def test_a_command_meets_the_signals_it_would_without_gate_run(tmp_path: Path) -> None:
    argv = [sys.executable, '-c', PROGRAM, str(tmp_path), 'sh', '-c', 'kill -PIPE $$']
    assert process_sessions.run(argv, timeout=BOUND).returncode == -signal.SIGPIPE


def test_a_machine_that_holds_no_dispatch_has_a_directory_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(products, 'ROOT', tmp_path / 'absent' / 'dispatch')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))

    _ = _started(gate_run.lock_directory(), _Machine(), HEAVY)
