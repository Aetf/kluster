"""`gate-run`: two places for heavy commands, and a second command only where the machine has room.

The places are a case's own directory, and another holder is what the kernel
sees of one, whatever command it is: an `flock` on a file of `PLACES`. A wait
runs on `_Waits`, which does what a case scripts for each pause.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts import gate_run
from kluster.scripts.dispatch import products
from kluster.scripts.gate_run import Host

GIB = 2**30
ROOMY = Host(available=100 * GIB, load=1, cores=24)

#: `gate-run` on the places of the directory it is given, run as a program since it becomes its command.
PROGRAM = (
    'import sys; from pathlib import Path; from kluster.scripts import gate_run; '
    'sys.exit(gate_run.run(Path(sys.argv[1]), sys.argv[2:]))'
)
BOUND = 30.0


class _Waits:
    """`gate_run`'s `time`: each pause does the next thing the case scripted, and one past the last fails the case."""

    def __init__(self, *events: Callable[[], object]) -> None:
        self.events = list(events)

    def sleep(self, _seconds: float) -> None:
        assert self.events, 'it waits, and nothing is left to happen'
        self.events.pop(0)()


def _waits(monkeypatch: pytest.MonkeyPatch, *events: Callable[[], object]) -> _Waits:
    waits = _Waits(*events)
    monkeypatch.setattr(gate_run, 'time', waits)
    return waits


def _nothing() -> None:
    pass


def _hold(directory: Path, name: str) -> Callable[[], None]:
    """Take the place `name` as another holder does, or raise `BlockingIOError`; what comes back gives it up."""
    file = (directory / name).open('w')
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise
    return file.close


def test_a_third_command_waits_until_one_of_the_two_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    _, second = (_hold(tmp_path, name) for name in gate_run.PLACES)
    said: list[int] = []
    waits = _waits(monkeypatch, lambda: said.append(len(caplog.records)), _nothing, second)

    _ = gate_run.take(tmp_path, lambda: ROOMY)

    assert waits.events == []
    # The wait is announced before its first pause, and not again at each one.
    assert said == [1] == [len(caplog.records)]


def test_two_commands_leave_no_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = _waits(monkeypatch)
    for _ in range(2):
        _ = gate_run.take(tmp_path, lambda: ROOMY)

    for name in gate_run.PLACES:
        with pytest.raises(BlockingIOError):
            _ = _hold(tmp_path, name)


SHORT = {
    'a machine too small for two': Host(available=12 * GIB, load=0, cores=4),
    'a load past the cores': ROOMY._replace(load=30),
    'no word of its memory': ROOMY._replace(available=None),
}


@pytest.mark.parametrize('short', SHORT.values(), ids=SHORT)
@pytest.mark.parametrize(('taken', 'free'), [gate_run.PLACES, gate_run.PLACES[::-1]])
def test_a_short_machine_runs_one_command_after_another(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    short: Host,
    taken: str,
    free: str,
) -> None:
    caplog.set_level(logging.INFO)
    waits = _waits(
        monkeypatch,
        # The one that waits holds no place, or two that wait would wait for each other.
        lambda: _hold(tmp_path, free)(),
        _hold(tmp_path, taken),
    )

    _ = gate_run.take(tmp_path, lambda: short)

    assert waits.events == []
    # It says that it waits, and then what the machine lacked as it started.
    assert short.lacks() in caplog.messages[-1]
    assert len(caplog.messages) == 2


def test_a_second_command_starts_once_the_machine_has_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host = [SHORT['a load past the cores']]
    _ = _hold(tmp_path, gate_run.PLACES[0])
    waits = _waits(monkeypatch, _nothing, lambda: host.append(ROOMY))

    _ = gate_run.take(tmp_path, lambda: host[-1])

    assert waits.events == []


def test_memory_is_what_the_kernel_calls_available_and_what_the_arc_gives_back(tmp_path: Path) -> None:
    assert gate_run.read_host(tmp_path).available is None
    _ = (tmp_path / 'meminfo').write_text('MemTotal:       16000000 kB\n')
    assert gate_run.read_host(tmp_path).available is None

    _ = (tmp_path / 'meminfo').write_text(
        'MemTotal:       16000000 kB\nMemFree:          500000 kB\nMemAvailable:    3000 kB\n'
    )
    assert gate_run.read_host(tmp_path).available == 3000 * 1024

    arcstats = tmp_path / 'spl/kstat/zfs/arcstats'
    arcstats.parent.mkdir(parents=True)
    _ = arcstats.write_text(
        '9 1 0x01 147 39984 5310586216 198012345\n'
        'name                            type data\n'
        'c                               4    9000\n'
        'c_min                           4    1000\n'
        'c_max                           4    20000\n'
        'size                            4    5000\n'
        'compressed_size                 4    4000\n'
    )
    assert gate_run.read_host(tmp_path).available == 3000 * 1024 + 4000


def test_a_killed_command_gives_its_place_back(tmp_path: Path) -> None:
    argv = [sys.executable, '-c', PROGRAM, str(tmp_path), 'cat']
    with process_sessions.started(
        argv, stdin=process_sessions.PIPE, stdout=process_sessions.PIPE, text=True
    ) as command:
        assert command.stdin is not None
        assert command.stdout is not None
        _ = command.stdin.write('running\n')
        command.stdin.flush()
        assert command.stdout.readline() == 'running\n'
        with pytest.raises(BlockingIOError):
            _ = _hold(tmp_path, gate_run.PLACES[0])

        os.kill(command.pid, signal.SIGKILL)
        assert command.wait(timeout=BOUND) == -signal.SIGKILL
        _hold(tmp_path, gate_run.PLACES[0])()


def test_a_command_under_another_shares_its_place(tmp_path: Path) -> None:
    # Three deep, so that one with a place of its own waits for ever, whatever room this machine has.
    gate = [sys.executable, '-c', PROGRAM, str(tmp_path)]
    assert process_sessions.run([*gate, *gate, *gate, 'true'], timeout=BOUND).returncode == 0


def test_a_command_meets_the_signals_it_would_without_gate_run(tmp_path: Path) -> None:
    argv = [sys.executable, '-c', PROGRAM, str(tmp_path), 'sh', '-c', 'kill -PIPE $$']
    assert process_sessions.run(argv, timeout=BOUND).returncode == -signal.SIGPIPE


def test_a_machine_that_holds_no_dispatch_has_places_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(products, 'ROOT', tmp_path / 'absent' / 'dispatch')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    _ = _waits(monkeypatch)

    _ = gate_run.take(gate_run.lock_directory(), lambda: ROOMY)
