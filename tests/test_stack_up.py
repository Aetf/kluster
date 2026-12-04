"""`stack-up`'s release of the lock its `pulumi up` left, against a stand-in `pulumi` and a recorded release.

The stand-in is an executable first on `PATH` that logs its own pid, the
time it started and the arguments it was given, then exits with the status
the case gives it or ends itself with the signal the case names. The release
is replaced by one that records what it was handed and answers as the case
says; what it does with that against a backend is
`tests/test_release_lock.py`'s.
"""

from __future__ import annotations

import datetime as dt
import os
import shlex
import signal
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from kluster.lib import Refused
from kluster.lib.state_backend import table
from kluster.scripts import stack_up
from kluster.scripts.state_backend import locks

STACK = 'apps'

PULUMI_STAND_IN = """#!/bin/sh
printf '%s %s %s\\n' "$$" "$(date +%s.%N)" "$*" >> "$STAND_IN_LOG"
[ -z "$UP_SIGNAL" ] || kill -s "$UP_SIGNAL" $$
exit "$UP_EXIT"
"""

#: Statuses `pulumi` exits with by itself, from the exit-code table of the
#: pinned CLI (`pkg/cmd/pulumi/cmd/exit_codes.go` at 3.274.1): success, a
#: generic error, `ExitCancelled` and `ExitInternalError`.
PULUMI_EXITS = (0, 1, 8, 255)


@dataclass(frozen=True)
class Ran:
    """One run of the stand-in: the pid it ran as, the time it started, and the arguments it was given."""

    pid: int
    started: float
    arguments: list[str]


@dataclass
class Releases:
    """The release `stack-up` calls, answering `answered`, and what each call was handed."""

    answered: bool = True
    calls: list[tuple[str, locks.Start]] = field(default_factory=list)

    def __call__(self, stack: str, start: locks.Start, bundle: Path) -> bool:
        self.calls.append((stack, start))
        return self.answered


@dataclass(frozen=True)
class Setup:
    log: Path
    releases: Releases
    monkeypatch: pytest.MonkeyPatch

    def run(self, *argv: str, up_exit: int = 0, signal: str = '') -> tuple[int, list[Ran]]:
        """`stack-up argv` with the stand-in exiting with `up_exit`, or ending itself with `signal`; its status and runs."""
        self.monkeypatch.setenv('UP_EXIT', str(up_exit))
        self.monkeypatch.setenv('UP_SIGNAL', signal)
        status = stack_up.main(list(argv))
        runs = [line.split(' ', 2) for line in self.log.read_text().splitlines()]
        return status, [Ran(int(pid), float(started), shlex.split(rest)) for pid, started, rest in runs]


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    pulumi = bin_dir / 'pulumi'
    _ = pulumi.write_text(PULUMI_STAND_IN)
    pulumi.chmod(0o755)
    log = tmp_path / 'log'
    log.touch()
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('STAND_IN_LOG', str(log))
    releases = Releases()
    monkeypatch.setattr(stack_up, 'release', releases)
    return Setup(log=log, releases=releases, monkeypatch=monkeypatch)


@pytest.mark.parametrize('up_exit', PULUMI_EXITS)
def test_an_up_that_exits_by_itself_has_the_lock_its_pulumi_took_released(setup: Setup, up_exit: int) -> None:
    """A `pulumi` reports a failed delete of its own lock as a diagnostic, and exits as its update made it.

    So the release is handed the stack applied, the pid that `pulumi` ran
    as and a time no later than its start, after a success as after a
    failure, and the command keeps the status `pulumi` gave.
    """
    status, (ran,) = setup.run('--stack', STACK, '--yes', '--diff', up_exit=up_exit)

    assert status == up_exit
    ((stack, start),) = setup.releases.calls
    assert (stack, start.pid) == (STACK, ran.pid)
    assert start.at <= dt.datetime.fromtimestamp(ran.started, tz=dt.UTC)


def test_every_argument_reaches_pulumi_up_as_given(setup: Setup) -> None:
    """The step's line reads as the `pulumi up` it runs: what the step passes is what `pulumi up` is given."""
    _, (ran,) = setup.run(
        '--stack', STACK, '--yes', '--diff', '--parallel', '4', '--plan', '/runner-temp/physical.plan.json'
    )

    assert ran.arguments == [
        'up',
        '--stack',
        STACK,
        '--yes',
        '--diff',
        '--parallel',
        '4',
        '--plan',
        '/runner-temp/physical.plan.json',
    ]


def test_an_up_a_signal_ended_leaves_its_lock_to_the_hand_procedure(setup: Setup) -> None:
    """A killed apply never tried its own delete, and may have hung where the next one would (framework/ci.md §3.3).

    The command exits as a shell reports a command a signal ended.
    """
    status, _ = setup.run('--stack', STACK, signal='KILL')

    assert status == 128 + 9
    assert setup.releases.calls == []


@pytest.mark.parametrize('up_exit', [0, 4])
def test_a_lock_left_uncleared_fails_the_step_by_name(
    setup: Setup, up_exit: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """The next `up` refuses on a lock left behind, so a release that could not finish fails the apply that took it."""
    setup.releases.answered = False

    status, _ = setup.run('--stack', STACK, up_exit=up_exit)

    assert status == (up_exit or 1)
    assert f'::error::the lock this run took on {STACK} may be left' in capsys.readouterr().out


def test_an_up_a_signal_python_has_no_name_for_ended_exits_as_a_shell_reports_it(setup: Setup) -> None:
    """A real-time signal has no `signal.Signals` member, and ends the command no differently."""
    realtime = signal.SIGRTMIN + 6
    status, _ = setup.run('--stack', STACK, signal=str(realtime))

    assert status == 128 + realtime
    assert setup.releases.calls == []


def test_a_release_that_raises_fails_the_step_by_name_and_keeps_pulumis_status(
    setup: Setup,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Whatever stopped the release, the lock may be left, and the next `up` refuses on it."""

    def raising(stack: str, start: locks.Start, bundle: Path) -> bool:
        raise PermissionError(f'{bundle} cannot be read')

    monkeypatch.setattr(stack_up, 'release', raising)

    status, _ = setup.run('--stack', STACK, up_exit=4)

    assert status == 4
    assert f'::error::the lock this run took on {STACK} may be left' in capsys.readouterr().out
    assert 'PermissionError' in caplog.text


@pytest.mark.parametrize('refusal', [table.StateError, Refused])
def test_a_release_refused_says_so_in_one_line_and_keeps_pulumis_status(
    setup: Setup,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    refusal: type[Exception],
) -> None:
    """A release refused, as one with no client bundle in the slot is, is its sentence and not a traceback."""

    def refused(stack: str, start: locks.Start, bundle: Path) -> bool:
        raise refusal(f'no client bundle at {bundle}')

    monkeypatch.setattr(stack_up, 'release', refused)

    status, _ = setup.run('--stack', STACK, up_exit=0)

    assert status == 1
    assert f'::error::the lock this run took on {STACK} may be left' in capsys.readouterr().out
    [record] = [record for record in caplog.records if 'no client bundle at' in record.getMessage()]
    assert record.exc_info is None
