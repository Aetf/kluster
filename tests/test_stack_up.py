"""`stack-up`'s timing of its `pulumi up`, what it prints of its output, and its release of the lock that left, against a stand-in `pulumi`.

The stand-in is an executable first on `PATH` that logs its own pid, the
time it started and the arguments it was given, writes the events the case
gives it to the `--event-log` path, if it was given one, runs the shell
lines the case gives it, then exits with the status the case gives it or
ends itself with the signal the case names. The release
is replaced by one that records what it was handed and answers as the case
says; what it does with that against a backend is
`tests/test_release_lock.py`'s.

One case runs the pinned `pulumi` over a scratch stack: only the engine shows
that its events reach the file the command hands it, in the shape the
command reads, and that it prints an error in the form the command withholds
the rest of (framework/testing.md §8).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import shutil
import signal
import sys
import textwrap
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, cast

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
eval "$UP_LINES"
[ -z "$UP_SIGNAL" ] || kill -s "$UP_SIGNAL" $$
exit "$UP_EXIT"
"""

#: Statuses `pulumi` exits with by itself, from the CLI's exit-code table
#: (`pkg/cmd/pulumi/cmd/exit_codes.go` at 3.281.0): success, a generic error,
#: `ExitCancelled` and `ExitInternalError`.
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
        self,
        *argv: str,
        up_exit: int = 0,
        signal: str = '',
        events: Iterable[object] | None = None,
        says: Mapping[str, str] | None = None,
    ) -> tuple[int, list[Ran]]:
        """`stack-up argv`, the stand-in writing `events`, and what `says` gives each of its `stdout` and `stderr`, then exiting with `up_exit` or ending itself with `signal`; its status and runs."""
        self.monkeypatch.setenv('UP_EXIT', str(up_exit))
        self.monkeypatch.setenv('UP_SIGNAL', signal)
        if events is not None:
            _ = self.events.write_bytes(_lines(events))
        for stream, said in (says or {}).items():
            _ = self.events.with_name(stream).write_text(said)
        self.monkeypatch.setenv(
            'UP_LINES',
            '\n'.join(
                f'cat {shlex.quote(str(self.events.with_name(stream)))} > /dev/{stream}' for stream in says or {}
            ),
        )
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


#: The end of the log of an update that succeeded, and of one that did not.
SUCCEEDED: object = {'summaryEvent': {'isPreview': False, 'result': 'succeeded'}}
UNSUCCESSFUL: object = {'summaryEvent': {'isPreview': False, 'result': 'failed'}}
PREVIEWED: object = {'summaryEvent': {'isPreview': True, 'result': 'succeeded'}}


def _numbered(*events: object) -> list[object]:
    """`events` as the engine numbers them."""
    return [cast('dict[str, object]', event) | {'sequence': number} for number, event in enumerate(events)]


def test_a_record_holds_every_step_but_same_and_nothing_a_resource_holds(setup: Setup) -> None:
    file = setup.runner_temp / 'steps.json'
    held = {
        'metadata': {
            'op': 'update',
            'urn': f'urn:pulumi:{STACK}::kluster::a:b:C$a:b:D::held',
            'new': {'custom': True, 'inputs': {'plain': 'a-value'}, 'outputs': {'plain': 'an-output'}},
        }
    }
    events = [
        _started(0, 'as-it-was', op='same'),
        _started(0, 'component', custom=False),
        {'timestamp': BEGAN, 'resourcePreEvent': held},
        SUCCEEDED,
    ]

    status, _ = setup.run('--stack', STACK, '--record-steps', str(file), events=_numbered(*events))

    assert status == 0
    assert stack_up.recorded(file) == [
        ('create', f'urn:pulumi:{STACK}::kluster::a:b:C::component'),
        ('update', f'urn:pulumi:{STACK}::kluster::a:b:C$a:b:D::held'),
    ]
    assert 'a-value' not in file.read_text()
    assert 'an-output' not in file.read_text()


@pytest.mark.parametrize(
    ('events', 'ends'),
    [
        pytest.param(_numbered(_started(0, 'any'), SUCCEEDED), {'up_exit': 1}, id='pulumi failed'),
        pytest.param(_numbered(_started(0, 'any'), SUCCEEDED), {'signal': 'KILL'}, id='pulumi killed'),
        pytest.param(_numbered(_started(0, 'any'), UNSUCCESSFUL), {}, id='the update failed'),
        pytest.param(_numbered(_started(0, 'any'), PREVIEWED), {}, id='a preview'),
        pytest.param(_numbered(_started(0, 'any')), {}, id='cut short'),
        pytest.param(_numbered(PRELUDE, _started(0, 'any'), SUCCEEDED)[::2], {}, id='an event lost'),
        pytest.param(None, {}, id='no event'),
    ],
)
def test_a_run_that_did_not_end_well_or_whole_leaves_no_record(
    setup: Setup, events: list[object] | None, ends: dict[str, Any]
) -> None:
    """Nor the record of a run before it, which says nothing of this one."""
    file = setup.runner_temp / 'steps.json'
    _ = file.write_text('{"steps": [], "complete": true}')

    _ = setup.run('--stack', STACK, '--record-steps', str(file), events=events, **ends)

    assert not file.exists()


#: What Talos v1.13.9 quotes of a control plane's configuration, whose token
#: changed, in the refusal of an apply. Every value is made up. The last line
#: of context reads as the start of a message of `pulumi`'s but for its sign.
QUOTED = """\
--- a
+++ b
@@ -1,9 +1,9 @@
 version: v1alpha1
 persist: true
 machine:
     type: controlplane
-    token: made-up-old-token
+    token: made-up-new-token
     ca:
         crt: made-up-certificate

         key: made-up-private-key
 error: made-up-context
"""
REFUSED = "this config change can't be applied in immediate mode"
STATUS = 'rpc error: code = InvalidArgument desc = '
#: The two errors the pinned `pulumi` prints one such refusal as, from the
#: pinned `pulumiverse-talos`: the provider's own diagnostic, whose detail
#: comes ahead of its summary, and what its call returned.
LOGGED = f'[ERROR] {STATUS}{REFUSED}\ndiff:\n{QUOTED}: Error applying configuration'
RETURNED = f'Error applying configuration: {STATUS}{REFUSED}\ndiff:\n{QUOTED}'
#: The refusal as an item of a list of errors, which is how a provider on the
#: bridge's older protocol reports one.
LISTED = f'1 error occurred:\n\t* updating urn:pulumi:{STACK}::kluster::a:b:C::cp1: {RETURNED}'


def _withheld(printed: str) -> None:
    """Nothing of `QUOTED` is in `printed`, and what stands in its place names the runbook."""
    assert 'made-up' not in printed
    assert not {line.strip() for line in QUOTED.splitlines() if line.strip()} & {
        line.strip() for line in printed.splitlines()
    }
    assert 'docs/operations.md §2.7' in printed


def test_a_refused_configuration_is_kept_out_of_the_errors_beside_the_diff(
    setup: Setup, capfd: pytest.CaptureFixture[str]
) -> None:
    """Under `--diff`, `pulumi` prints each error to standard error as it comes, flush left."""
    diff = '+ talos:machine/configurationApply:ConfigurationApply: (create)\n'

    status, _ = setup.run(
        '--stack',
        STACK,
        up_exit=1,
        says={
            'stdout': diff,
            'stderr': f'an ordinary line\nerror: {LOGGED}\nerror: {RETURNED}\nerror: update failed\nlast\n',
        },
    )

    assert status == 1
    printed = capfd.readouterr()
    assert printed.out.startswith(diff)
    _withheld(printed.err)
    kept = [line for line in printed.err.splitlines() if 'withheld' not in line]
    assert kept[:4] == [
        'an ordinary line',
        f'error: [ERROR] {STATUS}{REFUSED}',
        f'error: Error applying configuration: {STATUS}{REFUSED}',
        'error: update failed',
    ]
    assert 'last' in kept


@pytest.mark.parametrize('red', ['', '\x1b[31m'], ids=['plain', 'colored'])
def test_a_refused_configuration_is_kept_out_of_the_progress_and_the_diagnostics(
    setup: Setup, capfd: pytest.CaptureFixture[str], red: str
) -> None:
    """Without `--diff`, `pulumi` prints a row for the resource, then its errors at the end, all indented under it."""
    reset = '\x1b[0m' if red else ''
    row = ' +  talos:machine:ConfigurationApply cp1-config creating (0s) '
    rows = f'{row}{red}error: {reset}{RETURNED.splitlines()[0]}\n{row}\n'
    errors = [f'{red}error: {reset}{message}\n' for message in (LOGGED, RETURNED)]
    after = '\n  pulumi:pulumi:Stack (probe-apps):\n    an ordinary line\n\nResources:\n    2 errored\n'
    diagnostics = 'Diagnostics:\n  talos:machine:ConfigurationApply (cp1-config):\n'

    _ = setup.run(
        '--stack',
        STACK,
        up_exit=1,
        says={'stdout': rows + diagnostics + textwrap.indent(''.join(errors), '    ') + after},
    )

    printed = capfd.readouterr().out
    _withheld(printed)
    assert printed.startswith(rows + diagnostics)
    for error in errors:
        assert f'    {error.splitlines()[0]}\n' in printed
    assert after.lstrip('\n') in printed


@pytest.mark.parametrize('stream', ['stderr', 'stdout'], ids=['flush left', 'under its resource'])
@pytest.mark.parametrize(
    'message',
    [
        pytest.param(
            f'error: Error applying configuration: the node says no\n{QUOTED}', id="the provider's name for it alone"
        ),
        pytest.param(f'error: [ERROR] {STATUS}the node says no\n{QUOTED}', id='the status alone'),
        pytest.param(
            'error: [ERROR] rpc error: code = FailedPrecondition desc = this change needs a reboot\n'
            f'diff:\n{QUOTED}: Error applying configuration',
            id='another status and sentence, the name after the quote',
        ),
        pytest.param(f'error: {REFUSED}\n{QUOTED}', id="Talos's sentence alone"),
        pytest.param(f'error: {REFUSED}\nmachine:\n    token: made-up-new-token', id='the document without a diff'),
        pytest.param(f'error: {STATUS}2 errors occurred:\n\t* one\n\n{QUOTED}', id='after a list'),
        pytest.param(f'error: {LISTED}', id='in a list'),
        pytest.param(
            f'error: {STATUS}1 error occurred:\n\t* {REFUSED} diff: {json.dumps(QUOTED)}', id="on an item's own line"
        ),
        pytest.param(f'error: {REFUSED} diff: {json.dumps(QUOTED)}', id="on the error's own line"),
        pytest.param(f'error: {REFUSED}\n{textwrap.indent(QUOTED, chr(9))}', id='indented by a tab'),
        pytest.param(
            f'error: Program failed:\nTraceback (most recent call last):\n  RunError: {RETURNED}',
            id='on a later line of the error',
        ),
        pytest.param(f'error:\n{RETURNED}', id='under a prefix alone on its line'),
        pytest.param(
            f'error: 1 error occurred:\n  a:b:C (cp1):\n    {RETURNED}',
            id="under a line that reads as a resource's header",
        ),
        pytest.param(RETURNED, id='without a prefix'),
        pytest.param(f'info: {RETURNED}', id='with a prefix of another kind'),
    ],
)
def test_an_answer_the_command_does_not_know_is_withheld_as_well(
    setup: Setup, capfd: pytest.CaptureFixture[str], message: str, stream: str
) -> None:
    """A release of Talos, of the provider or of its bridge can word or lay out a refusal anew."""
    said = f'{message}\nerror: update failed\n'
    if stream == 'stdout':
        said = f'Diagnostics:\n  a:b:C (cp1):\n{textwrap.indent(said, "    ")}\nResources:\n    1 errored\n'

    _ = setup.run('--stack', STACK, up_exit=1, says={stream: said})

    printed = capfd.readouterr()
    text = printed.err if stream == 'stderr' else printed.out
    _withheld(text)
    assert 'error: update failed\n' in text
    assert ('Resources:\n    1 errored\n' in text) == (stream == 'stdout')


def test_a_row_that_carries_the_whole_refusal_is_cut_at_the_quote(
    setup: Setup, capfd: pytest.CaptureFixture[str]
) -> None:
    """`pulumi` ends a row at its message's first line, and a release that does not would print the rest under it."""
    row = ' +  talos:machine:ConfigurationApply cp1-config creating (0s) error: '

    _ = setup.run('--stack', STACK, up_exit=1, says={'stdout': f'{row}{RETURNED}\nerror: update failed\n'})

    printed = capfd.readouterr().out
    _withheld(printed)
    assert printed.startswith(f'{row}{RETURNED.splitlines()[0]}\n')
    assert 'error: update failed\n' in printed


@pytest.mark.parametrize(
    'said',
    [
        pytest.param(
            f'error: Error applying configuration: {STATUS}2 errors occurred:\n\t* one\n\t* two\n\nerror: update failed\n',
            id='the errors of a document Talos finds invalid',
        ),
        pytest.param(
            'error: update failed\ndiff:\n  ~ data: {\n      - a: "b"\n      + a: "c"\n    }\n',
            id='a diff no node answered with',
        ),
        pytest.param('a line\n\n\t indented\r\nand one that ends the run', id='a last line without an end'),
    ],
)
def test_everything_else_pulumi_prints_is_printed_as_it_is(
    setup: Setup, capfd: pytest.CaptureFixture[str], said: str
) -> None:
    _ = setup.run('--stack', STACK, says={'stderr': said})

    assert capfd.readouterr().err.startswith(said)


#: A program of one custom resource, in a component. Its provider is dynamic,
#: so the engine fetches nothing for it.
PROGRAM = """\
import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))


class Stand(Resource):
    pass


part = pulumi.ComponentResource('probe:index:Part', 'part')
Stand(Provider(), 'stand', {}, pulumi.ResourceOptions(parent=part))
"""

#: `stack-up`, its release answered with success: the case's backend is a
#: directory, where `pulumi` deletes its own lock.
RELEASED = (
    'import sys; from kluster.scripts import stack_up; '
    'stack_up.release = lambda stack, start, bundle: True; '
    'sys.exit(stack_up.main(sys.argv[1:]))'
)


@contextmanager
def _running(
    lines: str, *, stderr: process_sessions.Stream | None = None
) -> Generator[tuple[process_sessions.Command, IO[str]]]:
    """`stack-up` as a process of its own over a stand-in that runs `lines`, and what it prints.

    It leads a session and a process group of its own, which the stand-in is
    in, and Python buffers its output as it does by default.
    """
    environ = {key: value for key, value in os.environ.items() if key != 'PYTHONUNBUFFERED'}
    read, write = os.pipe()
    with (
        open(read, encoding='utf-8') as printed,
        open(write, 'w', encoding='utf-8') as out,
        process_sessions.started(
            [sys.executable, '-c', RELEASED, '--stack', STACK],
            env=environ | {'UP_LINES': lines, 'UP_EVENTS': '', 'UP_SIGNAL': '', 'UP_EXIT': '3'},
            stdout=out,
            stderr=stderr,
        ) as command,
    ):
        out.close()
        yield command, printed


def test_a_line_is_printed_as_it_comes(setup: Setup) -> None:
    """The stand-in ends only once the case has read its line: a run of twenty minutes shows where it is."""
    seen = setup.runner_temp / 'seen'
    with _running(f'echo here; while [ ! -e {seen} ]; do sleep 0.05; done; echo there') as (command, printed):
        assert printed.readline() == 'here\n'
        seen.touch()
        assert printed.readline() == 'there\n'
        assert command.wait(timeout=COMMAND_TIMEOUT) == 3


@pytest.mark.parametrize('sent', [signal.SIGINT, signal.SIGTERM])
def test_an_interrupt_is_pulumis_to_answer(setup: Setup, sent: signal.Signals) -> None:
    """A signal to the process group, as a terminal's ^C is, reaches `pulumi`, whose cancel is printed and whose status is kept."""
    name = sent.name.removeprefix('SIG')
    lines = f"trap 'echo cancelling; exit 8' {name}; echo here; while :; do sleep 0.05; done"
    with _running(lines) as (command, printed):
        assert printed.readline() == 'here\n'
        os.killpg(command.pid, sent)
        assert printed.readline() == 'cancelling\n'
        assert command.wait(timeout=COMMAND_TIMEOUT) == 8


@pytest.mark.parametrize('sent', [signal.SIGINT, signal.SIGTERM])
def test_a_signal_to_the_command_alone_leaves_the_update_its_reader(setup: Setup, sent: signal.Signals) -> None:
    """A `pulumi` whose reader is gone dies at its next line, partway through the update."""
    seen = setup.runner_temp / 'seen'
    with _running(f'echo here; while [ ! -e {seen} ]; do sleep 0.05; done; echo there') as (command, printed):
        assert printed.readline() == 'here\n'
        os.kill(command.pid, sent)
        seen.touch()
        assert printed.readline() == 'there\n'
        assert command.wait(timeout=COMMAND_TIMEOUT) == 3


@pytest.mark.usefixtures('setup')
def test_a_process_pulumi_leaves_behind_holds_nothing_up() -> None:
    """What `pulumi` wrote is printed whole beside a plugin that keeps a stream open, and one that never stops writing to it."""
    lines = f'yes >&2 & sleep {2 * CASE_TIMEOUT} & seq 5000'
    with _running(lines, stderr=process_sessions.DEVNULL) as (command, printed):
        numbers = [int(line) for line in printed if line.strip().isdigit()]
        assert command.wait(timeout=COMMAND_TIMEOUT) == 3
    assert numbers == list(range(1, 5001))


@pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None, reason='the pinned pulumi CLI or uv is not on PATH'
)
@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_pinned_pulumi_writes_the_events_the_timing_reads(tmp_path: Path) -> None:
    """The step's own form: a preview, then the update, whose events alone the log then holds.

    Then the same stack under a program that ends in the errors of a
    refusal, in each of the engine's displays, which print an error each in
    its own form.
    """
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

    steps = tmp_path / 'steps.json'
    output = run(sys.executable, '-c', RELEASED, '--stack', STACK, '--yes', '--diff', '--record-steps', str(steps))

    _, _, timed = output.partition('::group::')
    (row,) = [line.split() for line in timed.splitlines() if line.endswith(' stand')]
    _, took, operation, *_ = row
    assert operation == 'create'
    assert took.isdigit(), 'the event that ends the step was not read'
    assert not [line for line in timed.splitlines() if line.endswith(' part')]
    assert 'stand' in {name for table in _tables(summary.read_text()) for _, _, name in table}
    assert {'stand', 'part'} <= {urn.split('::')[-1] for op, urn in stack_up.recorded(steps) if op == 'create'}

    _ = (scratch.directory / '__main__.py').write_text(
        PROGRAM + ''.join(f'pulumi.log.error({message!r}, part)\n' for message in (LOGGED, RETURNED, LISTED))
    )
    for display in ([], ['--diff']):
        done = process_sessions.run(
            [sys.executable, '-c', RELEASED, '--stack', STACK, '--yes', '--skip-preview', *display],
            cwd=scratch.directory,
            env=env,
            text=True,
            timeout=COMMAND_TIMEOUT,
        )
        printed = done.stdout + done.stderr
        _withheld(printed)
        for message in (LOGGED, RETURNED, LISTED):
            assert f'error: {message.splitlines()[0]}\n' in printed
