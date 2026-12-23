"""`stack-up`'s timing of its `pulumi up`, and its release of the lock that left, against a stand-in `pulumi`.

The stand-in is an executable first on `PATH` that logs its own pid, the
time it started and the arguments it was given, writes the events the case
gives it to the `--event-log` path, if it was given one, then exits with the status the case gives
it or ends itself with the signal the case names. The release
is replaced by one that records what it was handed and answers as the case
says; what it does with that against a backend is
`tests/test_release_lock.py`'s.

One case runs the pinned `pulumi` over a scratch stack: only the engine shows
that its events reach the file the command hands it, in the shape the
command reads (framework/testing.md §8).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import shutil
import signal
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import process_sessions
import pytest
from scratch_projects import scratch_project

from kluster.lib import Refused
from kluster.lib.state_backend import table
from kluster.scripts import stack_up
from kluster.scripts.state_backend import locks

STACK = 'apps'

PULUMI_STAND_IN = """#!/bin/sh
printf '%s %s %s\\n' "$$" "$(date +%s.%N)" "$*" >> "$STAND_IN_LOG"
while [ $# -gt 0 ] && [ "$1" != --event-log ]; do shift; done
if [ $# -gt 0 ]; then
  stat -L -c %a "$2" > "$EVENT_LOG_SEEN"
  readlink "$2" >> "$EVENT_LOG_SEEN"
  [ -z "$UP_EVENTS" ] || cat "$UP_EVENTS" > "$2"
fi
[ -z "$UP_SIGNAL" ] || kill -s "$UP_SIGNAL" $$
exit "$UP_EXIT"
"""

#: Statuses `pulumi` exits with by itself, from the exit-code table of the
#: pinned CLI (`pkg/cmd/pulumi/cmd/exit_codes.go` at 3.274.1): success, a
#: generic error, `ExitCancelled` and `ExitInternalError`.
PULUMI_EXITS = (0, 1, 8, 255)

#: When the events of a case begin, in Unix seconds.
BEGAN = 1_700_000_000
#: The event the engine opens a preview or an update with.
PRELUDE: object = {'timestamp': BEGAN, 'preludeEvent': {'config': {}}}

#: How long the case that runs the pinned CLI may take, its project's set-up
#: included, and how long each command of it. On four cores beside one other
#: worker the case took 4 s. Stop-losses, which nothing asserts on, and the
#: command's below the case's, so a stalled command fails naming itself.
CASE_TIMEOUT = 240
COMMAND_TIMEOUT = 120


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
    #: The job's: its temporary directory and its summary.
    runner_temp: Path
    summary: Path
    #: What the stand-in saw of the file it was handed: its mode, and what the path it was given resolves to.
    event_log_seen: Path
    #: The events the stand-in writes, in a directory that is no part of the job's.
    events: Path

    def run(
        self, *argv: str, up_exit: int = 0, signal: str = '', events: Iterable[object] | None = None
    ) -> tuple[int, list[Ran]]:
        """`stack-up argv`, the stand-in writing `events`, then exiting with `up_exit` or ending itself with `signal`; its status and runs."""
        self.monkeypatch.setenv('UP_EXIT', str(up_exit))
        self.monkeypatch.setenv('UP_SIGNAL', signal)
        if events is not None:
            _ = self.events.write_bytes(_lines(events))
        self.monkeypatch.setenv('UP_EVENTS', '' if events is None else str(self.events))
        status = stack_up.main(list(argv))
        runs = [line.split(' ', 2) for line in self.log.read_text().splitlines()]
        return status, [Ran(int(pid), float(started), shlex.split(rest)) for pid, started, rest in runs]


def _lines(events: Iterable[object]) -> bytes:
    """`events` as the engine's log holds them, one JSON object to a line."""
    return b''.join(json.dumps(event).encode() + b'\n' for event in events)


def _event(kind: str, at: int, name: str, *, op: str, custom: bool, **body: object) -> object:
    """A step event `at` seconds after `BEGAN`; `body` is what it carries beside its metadata.

    A delete's resource has no new state, so the engine describes it under
    `old` alone.
    """
    state = {'custom': True} if custom else {}
    old, new = (state, None) if op == 'delete' else (None, state)
    metadata = {
        'op': op,
        'urn': f'urn:pulumi:{STACK}::kluster::a:b:C::{name}',
        'type': 'a:b:C',
        'old': old,
        'new': new,
    }
    return {'timestamp': BEGAN + at, kind: {'metadata': metadata, **body}}


def _started(at: int, name: str, *, op: str = 'create', custom: bool = True, **body: object) -> object:
    return _event('resourcePreEvent', at, name, op=op, custom=custom, **body)


def _ended(at: int, name: str, *, op: str = 'create', custom: bool = True, **body: object) -> object:
    return _event('resOutputsEvent', at, name, op=op, custom=custom, **body)


def _timed(*events: object) -> stack_up.Timing:
    timed = stack_up.timing(stack_up.moments(_lines(events).splitlines()))
    assert timed is not None
    return timed


def _spans(timed: stack_up.Timing) -> list[tuple[str, int, int]]:
    return [(step.name, step.start, step.end) for step in timed.steps]


@pytest.fixture
def setup(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Setup:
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
    runner_temp = tmp_path / 'runner-temp'
    runner_temp.mkdir()
    summary = tmp_path / 'summary.md'
    summary.touch()
    event_log_seen = tmp_path / 'event-log-seen'
    monkeypatch.setenv('RUNNER_TEMP', str(runner_temp))
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    monkeypatch.setenv('EVENT_LOG_SEEN', str(event_log_seen))
    return Setup(
        log=log,
        releases=releases,
        monkeypatch=monkeypatch,
        runner_temp=runner_temp,
        summary=summary,
        event_log_seen=event_log_seen,
        events=tmp_path_factory.mktemp('events') / 'events.jsonl',
    )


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
    """The step's line reads as the `pulumi up` it runs: what the step passes is what `pulumi up` is given, beside its event log."""
    _, (ran,) = setup.run(
        '--stack', STACK, '--yes', '--diff', '--parallel', '4', '--plan', '/runner-temp/physical.plan.json'
    )

    flag = ran.arguments.index('--event-log')
    assert ran.arguments[:flag] + ran.arguments[flag + 2 :] == [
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


@pytest.mark.parametrize(
    ('up_exit', 'signal', 'expected'),
    [
        pytest.param(0, '', 0, id='passed'),
        pytest.param(4, '', 4, id='failed'),
        pytest.param(0, 'KILL', 137, id='killed'),
    ],
)
def test_an_up_leaves_its_timing_in_the_log_and_the_summary_however_it_ended(
    setup: Setup, capfd: pytest.CaptureFixture[str], up_exit: int, signal: str, expected: int
) -> None:
    """The apply whose timing matters most can be the one that failed, and its status stays `pulumi`'s."""
    status, _ = setup.run(
        '--stack', STACK, up_exit=up_exit, signal=signal, events=[_started(0, 'slow-one'), _ended(615, 'slow-one')]
    )

    assert status == expected
    for left in (capfd.readouterr().out, setup.summary.read_text()):
        row = next(line for line in left.splitlines() if 'slow-one' in line)
        assert '615' in row
        assert 'create' in row
        assert 'a:b:C' in row


def test_the_steps_are_timed_from_the_updates_first_event() -> None:
    """A failed step ends too, and one the events never end runs to the last of them."""
    timed = _timed(
        PRELUDE,
        _started(2, 'passes'),
        _started(3, 'fails', op='update'),
        _event('resOpFailedEvent', 7, 'fails', op='update', custom=True, status=1, steps=1),
        _ended(9, 'passes'),
        _started(10, 'hangs'),
        {'timestamp': BEGAN + 40, 'cancelEvent': {}},
    )

    assert _spans(timed) == [('passes', 2, 9), ('fails', 3, 7), ('hangs', 10, 40)]
    assert [step.name for step in timed.steps if not step.ended] == ['hangs']
    assert timed.duration == 40


def test_only_an_updates_steps_on_custom_resources_are_timed() -> None:
    """A preview's step does no work, a `same` leaves its resource alone, and a component's step spans its children's."""
    timed = _timed(
        _started(0, 'previewed', planning=True),
        _ended(5, 'previewed', planning=True),
        _started(10, 'component', custom=False),
        _started(11, 'kept', op='same'),
        _ended(12, 'kept', op='same'),
        _started(12, 'created'),
        _ended(15, 'created'),
        _started(16, 'deleted', op='delete'),
        _ended(18, 'deleted', op='delete'),
        _ended(20, 'component', custom=False),
    )

    assert _spans(timed) == [('created', 2, 5), ('deleted', 6, 8)]
    assert timed.duration == 10


def test_a_stretch_with_one_step_alone_in_flight_is_named_by_that_step() -> None:
    """`long` is alone before and after `short` runs beside it, and the instant of `none` parts no stretch."""
    timed = _timed(
        _started(0, 'long'),
        _started(4, 'none'),
        _ended(4, 'none'),
        _started(10, 'short'),
        _ended(15, 'short'),
        _ended(30, 'long'),
        _started(50, 'last'),
        _ended(60, 'last'),
    )

    assert [(each.step.name, each.start, each.end) for each in stack_up.alone(timed.steps)] == [
        ('long', 0, 10),
        ('long', 15, 30),
        ('last', 50, 60),
    ]


def _tables(markdown: str) -> list[list[tuple[str, str, str]]]:
    """The first two cells and the name of every row of each table of `markdown`."""
    tables: list[list[tuple[str, str, str]]] = []
    ahead = ''
    for line in markdown.splitlines():
        cells = [cell.strip() for cell in line.strip('|').split('|')]
        if line.startswith('| ---'):
            tables.append([])
        elif line.startswith('|') and ahead.startswith('|'):
            tables[-1].append((cells[0], cells[1], cells[-1].strip('`')))
        ahead = line
    return tables


def test_the_summary_names_the_slowest_steps_and_the_longest_stretches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each table leads with the longest and stops at its cut, and a step that never ended is marked as one.

    `first` is the second slowest, but alone for less time than `second`,
    because `beside` runs with it.
    """
    monkeypatch.setattr(stack_up, 'SUMMARIZED', 2)
    timed = _timed(
        _started(0, 'first'),
        _started(5, 'beside'),
        _ended(30, 'first'),
        _ended(30, 'beside'),
        _started(30, 'second'),
        _ended(50, 'second'),
        _started(50, 'third'),
        _ended(53, 'third'),
        _started(60, 'hangs'),
        {'timestamp': BEGAN + 160, 'cancelEvent': {}},
    )

    summary = stack_up.summary(STACK, timed)

    assert _tables(summary) == [
        [('100+', '60', 'hangs'), ('30', '0', 'first')],
        [('100', '60', 'hangs'), ('20', '30', 'second')],
    ]
    # Every stretch counts in the total, those past the cut included.
    assert '128 s' in summary


@pytest.mark.parametrize(
    'events',
    [
        pytest.param(
            [_started(0, 'kept', op='same'), _ended(0, 'kept', op='same')], id='an update that changes nothing'
        ),
        pytest.param(
            [PRELUDE, _started(0, 'previewed', planning=True)],
            id='a run that failed in its preview',
        ),
    ],
)
def test_a_run_with_no_step_to_time_leaves_no_table(
    setup: Setup, capfd: pytest.CaptureFixture[str], events: list[object]
) -> None:
    _ = setup.run('--stack', STACK, events=events)

    assert setup.summary.read_text() == ''
    assert '::group::' not in capfd.readouterr().out


def test_an_up_with_nowhere_to_log_its_events_runs_untimed(setup: Setup, caplog: pytest.LogCaptureFixture) -> None:
    """The timing decides nothing, so the apply it cannot time still runs, and its lock is released."""
    setup.monkeypatch.setenv('RUNNER_TEMP', str(setup.runner_temp / 'missing'))

    status, (ran,) = setup.run('--stack', STACK, '--yes', up_exit=4)

    assert status == 4
    assert ran.arguments == ['up', '--stack', STACK, '--yes']
    assert len(setup.releases.calls) == 1
    assert [record.levelname for record in caplog.records] == ['WARNING']


#: A value no part of a run's output may repeat.
SECRET = 'a-value-only-the-event-log-may-hold'


def _with_secret(last: object) -> list[object]:
    """Events that carry `SECRET` wherever the engine puts a program's or a provider's text, ending in `last`."""
    state = {'custom': True, 'id': SECRET, 'inputs': {'password': SECRET}, 'outputs': {'password': SECRET}}
    metadata = {
        'op': 'update',
        'urn': f'urn:pulumi:{STACK}::kluster::a:b:C::holder',
        'type': 'a:b:C',
        'old': state,
        'new': state,
        'provider': SECRET,
        'detailedDiff': {SECRET: {'diffKind': 'update'}},
    }
    return [
        {'timestamp': BEGAN, 'preludeEvent': {'config': {'kluster:password': SECRET}}},
        {'timestamp': BEGAN, 'resourcePreEvent': {'metadata': metadata}},
        {'timestamp': BEGAN + 1, 'diagnosticEvent': {'message': SECRET, 'severity': 'error'}},
        {'timestamp': BEGAN + 2, 'stdoutEvent': {'message': SECRET}},
        {'timestamp': BEGAN + 3, 'resOutputsEvent': {'metadata': metadata}},
        last,
    ]


@pytest.mark.parametrize(
    ('last', 'read'),
    [
        pytest.param({'timestamp': BEGAN + 4, 'cancelEvent': {}}, True, id='a log that reads'),
        pytest.param({'timestamp': SECRET}, False, id='a log whose reading fails on the secret'),
    ],
)
def test_no_value_an_event_carries_outlives_the_run(
    setup: Setup,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    last: object,
    read: bool,
) -> None:
    """The secret is in neither stream, no log record, and no file the run left, whether its events could be read or not."""
    status, _ = setup.run('--stack', STACK, events=_with_secret(last))

    assert status == 0
    assert ('holder' in setup.summary.read_text()) == read
    streams = capfd.readouterr()
    assert SECRET not in streams.out + streams.err + caplog.text
    left = [path for path in tmp_path.rglob('*') if path.is_file()]
    assert setup.summary in left
    assert [path for path in left if SECRET.encode() in path.read_bytes()] == []


def test_a_log_cut_short_in_an_event_is_timed_up_to_it() -> None:
    """A `pulumi` killed while it writes an event leaves a last line that is none."""
    whole = _lines([_started(0, 'created'), _ended(3, 'created')])

    timed = stack_up.timing(stack_up.moments([*whole.splitlines(), b'{"timestamp": 17']))

    assert timed is not None
    assert _spans(timed) == [('created', 0, 3)]


def test_the_event_log_is_private_and_has_no_name_to_be_left_under(setup: Setup) -> None:
    """The file is gone with its last holder, so a kill of the command leaves it no more than a clean end does."""
    _ = setup.run('--stack', STACK, events=[_started(0, 'any')])

    mode, path = setup.event_log_seen.read_text().splitlines()
    assert mode == '600'
    assert path.startswith(f'{setup.runner_temp}/')
    assert path.endswith(' (deleted)')


#: A program of one custom resource, whose create waits a second, in a
#: component. Its provider is dynamic, so the engine fetches nothing for it.
PROGRAM = """\
import time

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider


class Provider(ResourceProvider):
    def create(self, props):
        time.sleep(1)
        return CreateResult(id_='stand-in', outs=dict(props))


class Stand(Resource):
    pass


part = pulumi.ComponentResource('probe:index:Part', 'part')
Stand(Provider(), 'slow-stand', {}, pulumi.ResourceOptions(parent=part))
"""

#: `stack-up`, its release answered with success: the case's backend is a
#: directory, where `pulumi` deletes its own lock.
RELEASED = (
    'import sys; from kluster.scripts import stack_up; '
    'stack_up.release = lambda stack, start, bundle: True; '
    'sys.exit(stack_up.main(sys.argv[1:]))'
)


@pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None, reason='the pinned pulumi CLI or uv is not on PATH'
)
@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_pinned_pulumi_writes_the_events_the_timing_reads(tmp_path: Path) -> None:
    """The step's own form: a preview, then the update, whose events alone the log then holds."""
    scratch = scratch_project(tmp_path, PROGRAM)
    summary = tmp_path / 'summary.md'
    env = scratch.env | {'GITHUB_STEP_SUMMARY': str(summary), 'RUNNER_TEMP': scratch.env['TMPDIR']}

    def run(*argv: str) -> str:
        done = process_sessions.run(argv, cwd=scratch.directory, env=env, text=True, timeout=COMMAND_TIMEOUT)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    assert json.loads(run('pulumi', '--non-interactive', 'stack', 'ls', '--all', '--json')) == []
    _ = run('pulumi', '--non-interactive', 'stack', 'init', STACK)

    output = run(sys.executable, '-c', RELEASED, '--stack', STACK, '--yes', '--diff')

    _, _, timed = output.partition('::group::')
    (row,) = [line.split() for line in timed.splitlines() if line.endswith(' slow-stand')]
    _, took, operation, *_ = row
    assert operation == 'create'
    assert int(took) >= 1
    assert not [line for line in timed.splitlines() if line.endswith(' part')]
    assert 'slow-stand' in summary.read_text()
