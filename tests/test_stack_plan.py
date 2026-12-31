"""`stack-plan`'s answer from each exit and each record of its previews, against a stand-in `pulumi`.

The stand-in is an executable first on `PATH` that answers as the pinned CLI
does, from a scenario the case writes: the JSON preview prints the scenario's
document, writes its event log (and optional saved plan), and exits with its
status; the plain `--diff` preview (run on a resource step whose diff the
event log does not give, or under `--save-plan`) exits with the plain status.
It replays no event log: the diff printed from one is
`tests/test_stack_plan_engine.py`'s to hold. Each refuses `--event-log` as an
unknown flag unless `PULUMI_DEBUG_COMMANDS` is `true`, as the pinned CLI does.
The document and the events are the shapes `pulumi preview --json --show-sames`
and its event log have at the pinned release; `tests/test_stack_plan_engine.py`
holds the command to the real ones.
A run the scenario gives a behavior rather than a status runs until it is
stopped, as the pinned CLI does on a program or a provider call that does
not return (`BEHAVIORS`), writes its pid and its plugin's beside the
scenario once it is ready for a signal, and writes a file there for each
signal it takes.

A case about a grace or a bound runs `preview` in this process, on deadlines
that come when the case says (`_Deadlines`): the bound once the run is ready,
a grace once the run has taken the asking before it. The cases that start the
command as its console script and signal it reach no deadline.

`local-stack-plan` runs a stand-in of its own, over a scratch repository with
a workspace.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace

import pinned_tools
import process_sessions
import pytest
import waiting
from memory_forge import Remote, repositories, run

from kluster.lib import Refused, bundle, pulumi_engine, stack_environment, versions, workstation
from kluster.scripts import manual_run
from kluster.scripts.credentials import workstation as credential_slots
from kluster.scripts.stack_plan import cli, event_log, guard, local, preview, words
from kluster.scripts.stack_plan import digest as stack_digest

STAND_IN = f"""\
#!{sys.executable}
import json
import os
import signal
import subprocess
import sys

scenario = json.loads(open(os.environ['STACK_PLAN_SCENARIO']).read())
args = sys.argv[1:]
written = os.environ['STACK_PLAN_SCENARIO']


def behave(behavior):
    if behavior == 'reads the terminal':
        if not sys.stdin.read(1):
            print('error: passphrase must be set with PULUMI_CONFIG_PASSPHRASE', file=sys.stderr)
            sys.exit(255)
        sys.exit(0)
    plugin = None
    if behavior != 'stuck':
        plugin = subprocess.Popen(
            [sys.executable, '-c', 'import time\\nwhile True: time.sleep(60)'], process_group=0
        )
    ends_on = {{'cancels on one signal': 1, 'cancels on the second signal': 2, 'drops the second asking': 3}}
    # Blocked and waited for, not handled under a sleep: a signal that lands
    # after Python last looked for one, and before the sleep starts, would not
    # be taken until the sleep ends.
    askings = {{signal.SIGINT, signal.SIGTERM}}
    signal.pthread_sigmask(signal.SIG_BLOCK, askings)
    with open(written + '.pid.part', 'w') as pids:
        json.dump({{'pulumi': os.getpid(), 'plugin': None if plugin is None else plugin.pid}}, pids)
    os.rename(written + '.pid.part', written + '.pid')
    asked = 0
    while asked != ends_on.get(behavior):
        signal.sigwait(askings)
        asked += 1
        open(f'{{written}}.asked.{{asked}}', 'w').close()
    os.killpg(plugin.pid, signal.SIGKILL)
    plugin.wait()
    sys.exit(1)


asked = scenario['json' if '--json' in args else 'plain']
with open(written + '.calls', 'a') as calls:
    calls.write(('json' if '--json' in args else 'plain') + '\\n')
if '--event-log' in args and os.environ.get('PULUMI_DEBUG_COMMANDS') != 'true':
    print('error: unknown flag: --event-log', file=sys.stderr)
    sys.exit(1)
if isinstance(asked['status'], str):
    behave(asked['status'])
if '--save-plan' in args and asked.get('plan') is not None:
    with open(args[args.index('--save-plan') + 1], 'w') as saved:
        saved.write(asked['plan'])
if '--event-log' in args and asked['events'] is not None:
    with open(args[args.index('--event-log') + 1], 'w') as log:
        log.writelines(json.dumps(event | {{'sequence': n}}) + '\\n' for n, event in enumerate(asked['events']))
sys.stdout.write(asked['document'])
sys.exit(asked['status'])
"""

STACK = 'physical'
URN = 'urn:pulumi:physical::kluster::pulumi-python:dynamic:Resource::first'
STACK_URN = 'urn:pulumi:physical::kluster::pulumi:pulumi:Stack::kluster-physical'

#: A resource's state as the JSON preview serializes it, with nothing that
#: differs between the two sides of a `same` step.
STATE: dict[str, object] = {
    'urn': URN,
    'custom': True,
    'type': 'pulumi-python:dynamic:Resource',
    'inputs': {'value': 'as it was', 'token': '[secret]'},
    'parent': STACK_URN,
    'provider': 'urn:pulumi:physical::kluster::pulumi:providers:pulumi-python::default::0d0c',
    'propertyDependencies': {'value': [], 'token': []},
    'created': '2026-11-17T10:03:00.787207002Z',
    'modified': '2026-11-17T10:03:00.787207002Z',
}


#: The key the pinned CLI's events mark a secret, an asset or an archive with.
SIG_KEY = '4dabf18193072939515e22adb298388d'


def secret(ciphertext: str = '[secret]') -> dict[str, str]:
    """A secret as the pinned CLI's event log carries it: the secret signature, and what it shows of the value."""
    return {SIG_KEY: '1b47061264138c4ac30d75fd1eb44270', 'ciphertext': ciphertext}


def outputs_event(urn: str, old: dict[str, object] | None, new: dict[str, object] | None) -> dict[str, object]:
    return {
        'resOutputsEvent': {
            'metadata': {
                'op': 'same',
                'urn': urn,
                'old': None if old is None else {'outputs': old},
                'new': None if new is None else {'outputs': new},
            }
        }
    }


#: The outputs event of the resource `STATE` is, the same on both sides.
RESOURCE_OUTPUTS = outputs_event(URN, {'value': 'as it was'}, {'value': 'as it was'})

SUMMARY: dict[str, object] = {'summaryEvent': {'resourceChanges': {'same': 2}}}


def _unchanged() -> list[dict[str, object]]:
    """The event log of a preview that finds the resource and the stack as they are."""
    return [RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}), SUMMARY]


#: What a run the scenario gives no status does, as the pinned CLI does. Each
#: that takes a signal writes `.asked.<n>` beside the scenario as it takes its
#: n-th.
BEHAVIORS = {
    #: Ends on the first SIGINT or SIGTERM, stopping its plugin: a `pulumi`
    #: whose program does not return. SIGHUP, which it does not handle, kills
    #: it and leaves the plugin.
    'cancels on one signal',
    #: Cancels on the first SIGINT or SIGTERM and keeps waiting; ends on the
    #: second, stopping its plugin: a `pulumi` waiting on a provider call that
    #: does not return.
    'cancels on the second signal',
    #: As `cancels on the second signal`, but takes the second asking for
    #: part of the first and ends on the third: a `pulumi` sent two askings
    #: microseconds apart, which it counts as one.
    'drops the second asking',
    #: Takes every SIGINT and SIGTERM and answers none, and starts no plugin:
    #: only a kill ends it.
    'stuck',
    #: Reads its standard input, and fails at once, naming what it wanted, at its end.
    'reads the terminal',
}


#: A valid saved update plan holding only `same` steps (changes no resource).
SAVED_PLAN = json.dumps({'resourcePlans': {STACK_URN: {'steps': ['same']}, URN: {'steps': ['same']}}})


@dataclass
class Scenario:
    """What the stand-in answers: the JSON preview's document, events, status and plan, and the plain preview's status."""

    #: The plain preview's exit status, or one of `BEHAVIORS`.
    plain: int | str = 0
    #: The JSON preview's exit status, or one of `BEHAVIORS`.
    status: int | str = 0
    old: dict[str, object] = field(default_factory=lambda: dict(STATE))
    new: dict[str, object] = field(default_factory=lambda: dict(STATE))
    #: The JSON preview's event log's lines, its summary included; `None` writes no log.
    events: list[dict[str, object]] | None = field(default_factory=_unchanged)
    #: The plain preview's, likewise.
    plain_events: list[dict[str, object]] | None = field(default_factory=_unchanged)
    #: The JSON preview's document as printed; `None` prints the steps of `old` and `new`.
    document: str | None = None
    #: The update plan written when `--save-plan` is passed to the JSON preview; `None` writes no plan file.
    plan: str | None = SAVED_PLAN
    #: The update plan written when `--save-plan` is passed to the plain preview; `None` writes no plan file.
    plain_plan: str | None = SAVED_PLAN

    def write(self, path: Path) -> None:
        document = self.document
        if document is None:
            document = json.dumps(
                {
                    'steps': [{'op': 'same', 'urn': URN, 'oldState': self.old, 'newState': self.new}],
                    'changeSummary': {'same': 2},
                }
            )
        path.with_name(f'{path.name}.calls').unlink(missing_ok=True)
        _ = path.write_text(
            json.dumps(
                {
                    'plain': {
                        'status': self.plain,
                        'document': '',
                        'events': self.plain_events,
                        'plan': self.plain_plan,
                    },
                    'json': {'status': self.status, 'document': document, 'events': self.events, 'plan': self.plan},
                }
            )
        )


def _calls(scenario: Path) -> list[str]:
    """The previews the stand-in ran for `scenario`, each `'json'` or `'plain'`, in order."""
    path = scenario.with_name(f'{scenario.name}.calls')
    return path.read_text().splitlines() if path.exists() else []


@dataclass
class Plan:
    """What one run of the command answered, and what it printed on each stream."""

    status: int
    out: str
    err: str


#: How long a case waits on the command or the stand-in: a stop-loss, which nothing asserts on.
WAIT = 30

#: The console script, installed beside the interpreter the suite runs on.
STACK_PLAN = Path(sys.executable).parent / 'stack-plan'

#: The command as a case that signals it starts it: with SIGHUP at its
#: default, whatever this process inherited. A suite launched under `nohup`
#: hands its children SIGHUP ignored, which the command keeps ignoring.
COMMAND = ['env', '--default-signal=HUP', str(STACK_PLAN), '--stack', STACK]


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The stand-in first on `PATH`, answering the scenario at the path returned."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    stand_in = bin_dir / 'pulumi'
    _ = stand_in.write_text(STAND_IN)
    stand_in.chmod(0o755)
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('STACK_PLAN_SCENARIO', str(tmp_path / 'scenario.json'))
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    monkeypatch.delenv('PULUMI_DEBUG_COMMANDS', raising=False)
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    monkeypatch.delenv('GITHUB_OUTPUT', raising=False)
    scenario = tmp_path / 'scenario.json'
    yield scenario
    # A case that fails leaves what it started: the run, and its plugin.
    written = _ready(scenario)
    if written.exists():
        for pid in json.loads(written.read_text()).values():
            if pid is not None:
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


@pytest.fixture
def plan(stand_in: Path, capfd: pytest.CaptureFixture[str]) -> Callable[[Scenario], Plan]:
    """Run `stack-plan --stack physical` in this process against the stand-in answering `scenario`."""

    def run(scenario: Scenario) -> Plan:
        scenario.write(stand_in)
        _ = capfd.readouterr()
        status = cli.main(['--stack', STACK])
        captured = capfd.readouterr()
        return Plan(status=status, out=captured.out, err=captured.err)

    return run


def test_a_same_step_whose_copied_and_relocated_fields_alone_differ_would_write_nothing(
    plan: Callable[[Scenario], Plan], stand_in: Path
) -> None:
    """`id` and `outputs` are copied from the old state, and a registration's position moves with every edit."""
    old = STATE | {'id': 'stand-in', 'outputs': {'value': 'as it was'}, 'sourcePosition': 'project:///a.py#1'}
    new = STATE | {'sourcePosition': 'project:///a.py#9', 'stackTrace': [{'sourcePosition': 'project:///a.py#9'}]}

    planned = plan(Scenario(old=old, new=new, plain=1))

    assert planned.status == cli.NOTHING, planned.out + planned.err
    assert _calls(stand_in) == ['json']


def test_a_state_only_plan_runs_a_single_json_preview(plan: Callable[[Scenario], Plan], stand_in: Path) -> None:
    """`STATE_ONLY` does not run a second `--diff` preview."""
    planned = plan(Scenario(new=STATE | {'protect': True}, plain=1))

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err
    assert _calls(stand_in) == ['json']


def test_a_step_the_event_log_names_otherwise_is_shown_by_a_second_preview(
    plan: Callable[[Scenario], Plan], stand_in: Path
) -> None:
    """What the document does not name is left out of the diff, so a diff printed from that log would lack the step."""
    document = json.dumps({'steps': [{'op': 'update', 'urn': URN, 'oldState': STATE, 'newState': STATE}]})

    logged: list[dict[str, object]] = [
        {kind: {'metadata': {'op': 'changed', 'urn': URN}}} for kind in ('resourcePreEvent', 'resOutputsEvent')
    ]

    planned = plan(Scenario(status=cli.REFUSED, plain=cli.REFUSED, document=document, events=[*logged, SUMMARY]))

    assert planned.status == cli.STEP, planned.out + planned.err
    assert _calls(stand_in) == ['json', 'plain']


DEFAULT_PROVIDER = 'urn:pulumi:physical::kluster::pulumi:providers:command::default_1_1_0'
EXPLICIT_PROVIDER = 'urn:pulumi:physical::kluster::pulumi:providers:command::command'


def test_default_provider_outputs_are_ignored_while_explicit_provider_outputs_are_state_only(
    plan: Callable[[Scenario], Plan],
) -> None:
    """Pulumi mirrors `Pulumi.yaml` `config:` into default providers' outputs; explicit providers stay compared."""
    default_only = plan(
        Scenario(
            events=[
                RESOURCE_OUTPUTS,
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}),
                outputs_event(DEFAULT_PROVIDER, {'versions:other': '1.0'}, {'versions:other': '2.0'}),
                SUMMARY,
            ]
        )
    )
    explicit = plan(
        Scenario(
            events=[
                RESOURCE_OUTPUTS,
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}),
                outputs_event(EXPLICIT_PROVIDER, {'endpoint': 'a'}, {'endpoint': 'b'}),
                SUMMARY,
            ]
        )
    )

    assert default_only.status == cli.NOTHING, default_only.out + default_only.err
    assert explicit.status == cli.STATE_ONLY, explicit.out + explicit.err
    assert EXPLICIT_PROVIDER in explicit.out


def test_save_state_only_plan_guards_on_state_only_and_unlinks_otherwise(
    stand_in: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--save-state-only-plan` keeps a guarded plan on `STATE_ONLY` and removes it on every other outcome."""
    saved = tmp_path / 'physical.plan.json'

    def run_saved(scenario: Scenario) -> Plan:
        scenario.write(stand_in)
        _ = capfd.readouterr()
        status = cli.main(['--stack', STACK, '--save-state-only-plan', str(saved)])
        captured = capfd.readouterr()
        return Plan(status=status, out=captured.out, err=captured.err)

    # NOTHING: unlinks saved plan, runs 1 preview.
    nothing = run_saved(Scenario(plain=1))
    assert nothing.status == cli.NOTHING, nothing.out + nothing.err
    assert not saved.exists()
    assert _calls(stand_in) == ['json']

    # STATE_ONLY with guarded plan: leaves plan on disk, runs 1 preview.
    state_only = run_saved(Scenario(new=STATE | {'protect': True}, plain=1))
    assert state_only.status == cli.STATE_ONLY, state_only.out + state_only.err
    assert saved.exists()
    assert _calls(stand_in) == ['json']

    # STEP (counted): unlinks saved plan, runs 2 previews.
    stepped = run_saved(Scenario(status=cli.REFUSED, plain=cli.REFUSED))
    assert stepped.status == cli.STEP, stepped.out + stepped.err
    assert not saved.exists()
    assert _calls(stand_in) == ['json', 'plain']

    # STEP (uncounted): unlinks saved plan, runs 2 previews.
    uncounted = run_saved(
        Scenario(document=json.dumps({'steps': [{'op': 'delete-replaced', 'urn': URN, 'oldState': STATE}]}))
    )
    assert uncounted.status == cli.STEP, uncounted.out + uncounted.err
    assert not saved.exists()
    assert _calls(stand_in) == ['json', 'plain']

    # STATE_ONLY whose saved plan allows a disallowed step: unlinks, runs --diff, annotates on Actions, returns STEP.
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    bad_plan = json.dumps({'resourcePlans': {STACK_URN: {'steps': ['same']}, URN: {'steps': ['update']}}})
    refused = run_saved(
        Scenario(
            new=STATE | {'protect': True},
            plan=bad_plan,
            events=[RESOURCE_OUTPUTS, step_event('update', 'first'), SUMMARY],
        )
    )
    assert refused.status == cli.STEP, refused.out + refused.err
    assert not saved.exists()
    assert _calls(stand_in) == ['json', 'plain']
    assert f'::notice title=the {STACK} plan::' in refused.out
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)

    # STATE_ONLY whose saved plan is missing or unreadable: unlinks, returns NO_ANSWER.
    missing = run_saved(Scenario(new=STATE | {'protect': True}, plan=None))
    assert missing.status == cli.NO_ANSWER, missing.out + missing.err
    assert not saved.exists()

    corrupt = run_saved(Scenario(new=STATE | {'protect': True}, plan='not-json'))
    assert corrupt.status == cli.NO_ANSWER, corrupt.out + corrupt.err
    assert not saved.exists()

    # Failed / Unreadable JSON preview: unlinks saved plan, returns NO_ANSWER.
    failed = run_saved(Scenario(status=255, document='', events=None))
    assert failed.status == cli.NO_ANSWER, failed.out + failed.err
    assert not saved.exists()

    unreadable = run_saved(Scenario(document='not-json'))
    assert unreadable.status == cli.NO_ANSWER, unreadable.out + unreadable.err
    assert not saved.exists()


@pytest.mark.parametrize(
    'case',
    [
        'counted step whose diff preview fails',
        'uncounted step whose diff preview fails',
        'guard-refused saved plan whose diff preview fails',
    ],
)
def test_a_failed_diff_preview_after_step_returns_no_answer_without_annotation(
    stand_in: Path,
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """If the follow-up `--diff` preview fails, return `NO_ANSWER` so the job does not gate with no diff."""
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    saved = tmp_path / 'physical.plan.json'
    if case == 'counted step whose diff preview fails':
        scenario = Scenario(status=cli.REFUSED, events=[step_event('update', 'first'), SUMMARY], plain=255)
        save_plan_flag = False
    elif case == 'uncounted step whose diff preview fails':
        scenario = Scenario(
            document=json.dumps({'steps': [{'op': 'delete-replaced', 'urn': URN, 'oldState': STATE}]}),
            events=[step_event('delete-replaced', 'first'), SUMMARY],
            plain=1,
        )
        save_plan_flag = False
    else:
        scenario = Scenario(
            new=STATE | {'protect': True},
            plan=json.dumps({'resourcePlans': {STACK_URN: {'steps': ['same']}, URN: {'steps': ['update']}}}),
            events=[RESOURCE_OUTPUTS, step_event('update', 'first'), SUMMARY],
            plain=255,
        )
        save_plan_flag = True

    scenario.write(stand_in)
    _ = capfd.readouterr()
    argv = ['--stack', STACK, *(('--save-state-only-plan', str(saved)) if save_plan_flag else ())]
    status = cli.main(argv)
    captured = capfd.readouterr()

    assert status == cli.NO_ANSWER, captured.out + captured.err
    assert '::notice' not in captured.out
    assert not saved.exists()
    assert _calls(stand_in) == ['json', 'plain']


@pytest.mark.parametrize(
    'extra',
    [
        ['--save-plan', 'a.json', '--save-state-only-plan', 'b.json'],
        ['--save-state-only-plan', 'b.json', '--refresh'],
        ['--save-state-only-plan', 'b.json', '--run-program'],
    ],
)
def test_save_state_only_plan_rejects_incompatible_flags(extra: list[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        _ = cli.main(['--stack', STACK, *extra])

    assert exited.value.code == 2


@pytest.mark.parametrize(
    ('urn', 'operation', 'refused'),
    [
        pytest.param(URN, 'an-operation-of-a-later-release', True, id='an operation no release names today'),
        pytest.param(DEFAULT_PROVIDER, 'update', False, id='a default provider'),
        pytest.param(EXPLICIT_PROVIDER, 'update', True, id='a provider the program declares'),
    ],
)
def test_the_guard_refuses_an_operation_it_does_not_know_to_change_no_resource(
    urn: str, operation: str, refused: bool
) -> None:
    saved = json.dumps({'resourcePlans': {STACK_URN: {'steps': ['same']}, urn: {'steps': ['same', operation]}}})

    assert guard.refused(saved) == ([f'{operation} {urn}'] if refused else [])


@pytest.mark.parametrize(
    'saved',
    [
        pytest.param('', id='empty'),
        pytest.param('{"manifest": {}}', id='no resource'),
        pytest.param(
            json.dumps({'resourcePlans': {URN: {'operations': ['same']}}}), id='operations under another name'
        ),
        pytest.param(json.dumps({'resourcePlans': {URN: {'steps': []}}}), id='no operation'),
    ],
)
def test_the_guard_refuses_a_saved_plan_that_does_not_say_what_it_allows(saved: str) -> None:
    with pytest.raises(Refused):
        _ = guard.refused(saved)


#: The CLI's exits other than success and `--expect-no-changes`'s
#: refusal (sdk/go/common/util/cmdutil/exit.go at v3.281.0): an error, a
#: configuration error, an authentication error, a resource error, a policy
#: violation, a stack not found, a cancel, a timeout, an internal error.
FAILURES = [1, 2, 3, 4, 5, 6, 8, 9, 255]


@pytest.mark.parametrize('status', FAILURES)
def test_a_first_preview_that_fails_is_no_answer(plan: Callable[[Scenario], Plan], status: int) -> None:
    """Whatever it exits with, and whatever a second preview would say."""
    planned = plan(Scenario(status=status, new=STATE | {'protect': True}))

    assert planned.status not in (cli.NOTHING, cli.STEP, cli.STATE_ONLY)


def test_a_step_only_the_json_preview_plans_is_a_step(plan: Callable[[Scenario], Plan]) -> None:
    planned = plan(Scenario(status=cli.REFUSED))

    assert planned.status == cli.STEP, planned.out + planned.err


def test_a_json_preview_that_fails_is_no_answer_and_prints_its_diagnostics(plan: Callable[[Scenario], Plan]) -> None:
    """The pinned CLI writes such a failure into the document and nothing on standard error."""
    message = 'error: Program failed with an unhandled exception: RuntimeError: the program raised this'
    document = json.dumps({'steps': [], 'diagnostics': [{'message': message + '\n', 'severity': 'error'}]})

    planned = plan(Scenario(status=255, document=document, events=None))

    assert planned.status not in (cli.NOTHING, cli.STEP, cli.STATE_ONLY)
    assert message in planned.out + planned.err


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({}, {'protect': True}, id='an option set'),
        pytest.param({'protect': True}, {}, id='an option cleared'),
        pytest.param({}, {'aFieldOfALaterRelease': 'anything'}, id='a field no release names today'),
        pytest.param({'retainOnDelete': 1}, {'retainOnDelete': True}, id='a value equal only in Python'),
        pytest.param({'deletedWith': None}, {}, id='a null against an absent field'),
    ],
)
def test_a_state_field_the_program_moved_is_a_state_only_rewrite(
    plan: Callable[[Scenario], Plan], old: dict[str, object], new: dict[str, object]
) -> None:
    planned = plan(Scenario(old=STATE | old, new=STATE | new))

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({'dependencies': ['a', 'b', 'c']}, {'dependencies': ['c', 'a', 'b']}, id='dependencies'),
        pytest.param(
            {'propertyDependencies': {'value': ['a', 'b'], 'token': []}},
            {'propertyDependencies': {'value': ['b', 'a'], 'token': []}},
            id='the dependencies of an input',
        ),
        pytest.param(
            {'propertyDependencies': {'value': ['a'], 'token': []}},
            {'propertyDependencies': {'value': ['a']}},
            id='an input that depends on nothing, left out',
        ),
    ],
)
def test_the_same_dependencies_written_another_way_would_write_nothing(
    plan: Callable[[Scenario], Plan], old: dict[str, object], new: dict[str, object]
) -> None:
    """The engine lists a set's members in no fixed order, so a converged stack lists them afresh on every preview.

    Whether an input with no members is listed at all is the release's that
    wrote the state.
    """
    planned = plan(Scenario(old=STATE | old, new=STATE | new))

    assert planned.status == cli.NOTHING, planned.out + planned.err


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({'dependencies': ['a', 'b']}, {'dependencies': ['b', 'c', 'a']}, id='a dependency added'),
        pytest.param({'dependencies': ['a', 'b', 'c']}, {'dependencies': ['c', 'a']}, id='a dependency removed'),
        pytest.param(
            {'propertyDependencies': {'value': ['a'], 'token': []}},
            {'propertyDependencies': {'value': ['b', 'a'], 'token': []}},
            id='a dependency of an input added',
        ),
        pytest.param(
            {'propertyDependencies': {'value': ['a', 'b'], 'token': []}},
            {'propertyDependencies': {'value': ['b'], 'token': []}},
            id='a dependency of an input removed',
        ),
    ],
)
def test_a_dependency_added_or_removed_is_a_state_only_rewrite(
    plan: Callable[[Scenario], Plan], old: dict[str, object], new: dict[str, object]
) -> None:
    planned = plan(Scenario(old=STATE | old, new=STATE | new))

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err


def test_the_plan_names_each_resource_and_each_field_it_rewrites(plan: Callable[[Scenario], Plan]) -> None:
    """A map field is opened a level, so its line names the key that moved."""
    planned = plan(
        Scenario(
            new=STATE | {'protect': True, 'customTimeouts': {'create': 300}},
            events=[
                RESOURCE_OUTPUTS,
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.2'}),
                SUMMARY,
            ],
        )
    )

    lines = planned.out.splitlines()
    assert planned.status == cli.STATE_ONLY, planned.out + planned.err
    stripped = [line.strip() for line in lines]
    at_resource, at_stack = stripped.index(URN), stripped.index(STACK_URN)
    under_resource = lines[at_resource + 1 : at_stack] if at_resource < at_stack else lines[at_resource + 1 :]
    under_stack = lines[at_stack + 1 : at_resource] if at_stack < at_resource else lines[at_stack + 1 :]
    assert any('protect' in line and 'true' in line for line in under_resource), lines
    assert any('customTimeouts.create' in line and '300' in line for line in under_resource), lines
    assert any('outputs.address' in line and '10.0.5.1' in line and '10.0.5.2' in line for line in under_stack), lines


def test_an_output_differs_by_the_last_event_of_its_resource(plan: Callable[[Scenario], Plan]) -> None:
    """The first event of a resource is its registration; the last holds the outputs the program registers."""
    planned = plan(
        Scenario(
            events=[
                RESOURCE_OUTPUTS,
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}),
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.2'}),
                SUMMARY,
            ]
        )
    )

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err


def test_an_output_that_differed_before_its_last_event_would_write_nothing(plan: Callable[[Scenario], Plan]) -> None:
    planned = plan(
        Scenario(
            events=[
                RESOURCE_OUTPUTS,
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {}),
                outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}),
                SUMMARY,
            ]
        )
    )

    assert planned.status == cli.NOTHING, planned.out + planned.err


def test_a_secret_prints_as_the_clis_placeholder_whatever_its_event_carries(plan: Callable[[Scenario], Plan]) -> None:
    carried = 'what-the-event-carried-beside-the-signature'

    planned = plan(
        Scenario(
            events=[RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'token': 'plain'}, {'token': secret(carried)}), SUMMARY]
        )
    )

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err
    assert carried not in planned.out + planned.err
    assert SIG_KEY not in planned.out + planned.err
    assert any('outputs.token' in line and '[secret]' in line for line in planned.out.splitlines())


@pytest.mark.parametrize(
    'scenario',
    [
        pytest.param(Scenario(document='Previewing update (physical):'), id='a document that is not JSON'),
        pytest.param(Scenario(document=json.dumps({'changeSummary': {'same': 2}})), id='a document with no steps'),
        pytest.param(Scenario(events=None), id='no event log'),
        pytest.param(
            Scenario(document=json.dumps({'steps': [{'op': 'same', 'urn': URN}]})), id='a step with neither state'
        ),
        pytest.param(
            Scenario(events=[outputs_event(STACK_URN, {}, {}), SUMMARY]), id='a step whose outputs event the log lost'
        ),
        pytest.param(
            Scenario(
                events=[RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'})]
            ),
            id='an event log cut short of its summary',
        ),
    ],
)
def test_a_record_that_does_not_say_what_an_up_writes_is_no_answer(
    plan: Callable[[Scenario], Plan], scenario: Scenario
) -> None:
    planned = plan(scenario)

    assert planned.status not in (cli.NOTHING, cli.STEP, cli.STATE_ONLY)


# -- The words a later `up` stands down on -------------------------------------


def _stacks_outputs(old: dict[str, object], new: dict[str, object]) -> list[dict[str, object]]:
    """The log of a preview whose program registers `new` where the state holds `old`."""
    return [RESOURCE_OUTPUTS, outputs_event(STACK_URN, old, old), outputs_event(STACK_URN, old, new), SUMMARY]


KEPT = _stacks_outputs({'address': '10.0.5.1'}, {'address': '10.0.5.1'})


@pytest.mark.parametrize(
    ('scenario', 'given', 'word'),
    [
        pytest.param(Scenario(events=KEPT), cli.NOTHING, 'outputs=kept\n', id='nothing to write'),
        pytest.param(Scenario(events=KEPT, status=7, plain=7), cli.STEP, 'outputs=kept\n', id='a step'),
        pytest.param(Scenario(events=KEPT, status=7, plain=1), cli.NO_ANSWER, '', id='its diff could not be shown'),
        pytest.param(Scenario(events=KEPT, status=1), cli.NO_ANSWER, '', id='the preview failed'),
    ],
)
def test_a_plan_gives_a_word_only_beside_an_answer(
    plan: Callable[[Scenario], Plan],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Scenario,
    given: int,
    word: str,
) -> None:
    said = tmp_path / 'said'
    said.touch()
    monkeypatch.setenv('GITHUB_OUTPUT', str(said))

    planned = plan(scenario)

    assert planned.status == given, planned.out + planned.err
    assert said.read_text() == word


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({'a': 'was'}, {'a': 'is'}, id='changed'),
        pytest.param({'a': 1}, {'a': True}, id='equal to Python alone'),
        pytest.param({'a': 'was'}, {'a': 'was', 'b': 'new'}, id='added'),
        pytest.param({'a': 'was', 'b': 'was'}, {'a': 'was'}, id='gone'),
        pytest.param({'a': {'b': words.UNKNOWN}}, {'a': {'b': words.UNKNOWN}}, id='unknown on both sides'),
        pytest.param({'a': [secret()]}, {'a': [secret()]}, id='a secret'),
        pytest.param({}, {}, id='none'),
    ],
)
def test_outputs_not_shown_to_be_kept_give_no_word(old: dict[str, object], new: dict[str, object]) -> None:
    with pytest.raises(Refused):
        _ = words.outputs(_stacks_outputs(old, new))


def test_a_log_without_what_the_program_registers_gives_no_word_of_the_outputs() -> None:
    """The event of the stack's registration repeats the outputs of the state, whatever the program registers."""
    with pytest.raises(Refused):
        _ = words.outputs([outputs_event(STACK_URN, {'a': 'was'}, {'a': 'was'}), SUMMARY])


RUNNERS = 'kluster:apps:Runners$kubernetes:helm.sh/v4:Chart::runners'


def _planned(resource: str, provider: str | None = None, *, op: str = 'same', **state: object) -> event_log.Event:
    """The event that opens a step on `resource`, a URN from the types on, kept by `provider` where it is no component."""
    kept: dict[str, object] = {}
    if provider is not None:
        kept = {'custom': True, 'provider': f'urn:pulumi:apps::kluster::pulumi:providers:{provider}::named::0d0c'}
    urn = f'urn:pulumi:apps::kluster::{resource}'
    return {'resourcePreEvent': {'metadata': {'op': op, 'urn': urn, 'new': kept | state}}}


def _object(token: str, version: str, kind: str, metadata: object, *, op: str = 'same') -> event_log.Event:
    inputs = {'apiVersion': version, 'kind': kind, 'metadata': metadata}
    return _planned(f'{token}::an-object', 'kubernetes', op=op, inputs=inputs)


CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
JOB = 'kubernetes:batch/v1:Job'

#: One resource of each kind that asks the cluster nothing.
QUIET = [
    _planned('pulumi:pulumi:Stack::kluster-apps'),
    _planned('kluster:apps:Runners::runners'),
    _planned('pulumi:providers:kubernetes::named', custom=True, inputs={'version': words.KUBERNETES_READ}),
    _planned('pulumi:pulumi:StackReference::physical', op='read', custom=True),
    _planned('kluster:apps:Blog$cloudflare:index/dnsRecord:DnsRecord::a-record', 'cloudflare'),
    _planned('random:index/randomPassword:RandomPassword::a-password', 'random'),
    _object(CONFIG_MAP, 'v1', 'ConfigMap', {'annotations': {'pulumi.com/autonamed': 'true'}}),
    _object('crds:cilium.io/v2:CiliumNetworkPolicy', 'cilium.io/v2', 'CiliumNetworkPolicy', {'name': 'a-policy'}),
]


def test_a_plan_of_objects_alone_does_not_read_the_cluster() -> None:
    assert words.reads_cluster('apps', QUIET) == 'false'


@pytest.mark.parametrize(
    'asking',
    [
        pytest.param(_planned('kluster:apps:Other$kubernetes:helm.sh/v4:Chart::other'), id='a chart nobody read'),
        pytest.param(_planned('kubernetes:yaml/v2:ConfigGroup::a-group'), id='a YAML group'),
        pytest.param(_planned('kubernetes:helm.sh/v3:Release::a-release', 'kubernetes', inputs={}), id='a release'),
        pytest.param(_object(CONFIG_MAP, 'v1', 'ConfigMap', {}, op='read'), id='an object that is read'),
        pytest.param(_object(CONFIG_MAP, 'v1', 'ConfigMap', {}, op='update'), id='an object tried on the server'),
        pytest.param(_object(f'{CONFIG_MAP}Patch', 'v1', 'ConfigMap', {}), id='a patch'),
        pytest.param(
            _object(JOB, 'batch/v1', 'Job', {'annotations': {'pulumi.com/replaceUnready': 'true'}}), id='replaceUnready'
        ),
        pytest.param(_object(JOB, 'batch/v1', 'Job', {'annotations': secret()}), id='annotations that are secret'),
        pytest.param(_object(JOB, 'batch/v1', 'Job', secret()), id='metadata that is secret'),
        pytest.param(_object(JOB, 'batch/v1', 'Job', words.UNKNOWN), id='metadata that is unknown'),
        pytest.param(
            _planned('pulumi:providers:kubernetes::newer', custom=True, inputs={'version': '99.0.0'}),
            id='a Kubernetes provider nobody read',
        ),
        pytest.param(_planned('pulumi:providers:kubernetes::other', custom=True), id='a provider of no version'),
        pytest.param(_planned('aws:s3/bucket:Bucket::a-bucket', 'aws'), id='another package'),
        pytest.param(_planned('pulumi-python:dynamic:Resource::d', 'pulumi-python'), id='a dynamic provider'),
        pytest.param(_planned(f'{CONFIG_MAP}::an-object', custom=True), id='a resource that names no provider'),
    ],
)
def test_a_resource_not_known_to_leave_the_cluster_alone_counts_as_reading(asking: event_log.Event) -> None:
    with pytest.raises(Refused, match='may ask the cluster'):
        _ = words.reads_cluster('apps', [*QUIET, asking])


#: The event log of a preview on the pinned CLI, of a stack that is as its
#: program declares it, without its diagnostics: a plain object and one of the
#: package `crds`, kept by the real Kubernetes provider, which rendered them to
#: files, and the release of that provider.
EXTENDED = Path(__file__).parent / 'data' / 'events' / 'apps-with-an-extension.jsonl'
EXTENDED_UNDER = '4.35.2'


def test_a_real_log_of_a_program_that_extends_its_provider_gives_both_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine logs the extension as a step of no resource."""
    monkeypatch.setattr(words, 'KUBERNETES_READ', EXTENDED_UNDER)
    logged = EXTENDED.read_text()
    assert pulumi_engine.EXTEND_PARAMETERIZE in logged
    events = event_log.read(logged)

    assert words.outputs(events) == 'kept'
    assert words.reads_cluster('apps', events) == 'false'


@pytest.mark.parametrize('op', ['same', 'a later operation'])
def test_any_other_step_of_no_resource_is_refused(op: str) -> None:
    nameless: event_log.Event = {'resourcePreEvent': {'metadata': {'op': op, 'urn': '', 'old': None, 'new': None}}}

    with pytest.raises(Refused):
        _ = words.reads_cluster('apps', [*QUIET, nameless])


def test_a_chart_that_was_read_counts_as_quiet_only_at_the_digest_that_was_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bump of the chart takes the word away until somebody has read the new one."""
    (chart,) = [chart for chart in words.CHARTS if chart.resource == RUNNERS]
    pinned = versions.Versions(versions.read_versions(stack='apps')).chart[chart.pin].digest
    assert pinned is not None
    planned = [*QUIET, _planned(RUNNERS)]

    monkeypatch.setattr(words, 'CHARTS', (replace(chart, digest=pinned),))
    assert words.reads_cluster('apps', planned) == 'false'

    monkeypatch.setattr(words, 'CHARTS', (replace(chart, digest=f'sha256:{"0" * 64}'),))
    with pytest.raises(Refused, match='may ask the cluster'):
        _ = words.reads_cluster('apps', planned)


def test_a_state_only_plan_annotates_the_run_on_github_actions(
    plan: Callable[[Scenario], Plan], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workflow command on a line of its own, which the runner turns into an annotation on the run page."""
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')

    planned = plan(Scenario(new=STATE | {'protect': True}))

    assert planned.status == cli.STATE_ONLY, planned.out + planned.err
    assert any(line.startswith('::notice::') for line in planned.out.splitlines())


# --------------------------------------------------------------------------
# The digest of a plan with a resource step: one annotation of the job.
# --------------------------------------------------------------------------


def step_event(op: str, name: str, kind: str = 'oci:Core/instance:Instance') -> dict[str, object]:
    """A planned step as the pinned CLI's event log opens it, with a value of the resource beside it."""
    urn = f'urn:pulumi:physical::kluster::kluster:cloud:CloudNodes${kind}::{name}'
    return {'resourcePreEvent': {'metadata': {'op': op, 'urn': urn, 'new': {'inputs': {'shape': PROPERTY}}}}}


PROPERTY = 'a-value-of-a-property'

#: The steps of a replacement, as the engine plans one that creates first.
REPLACEMENT = ('create-replacement', 'replace', 'delete-replaced')

#: A default provider's step, which a release of its package brings.
PROVIDER_STEP: dict[str, object] = {'resourcePreEvent': {'metadata': {'op': 'create', 'urn': DEFAULT_PROVIDER}}}


@pytest.fixture
def digest_of(
    plan: Callable[[Scenario], Plan], monkeypatch: pytest.MonkeyPatch
) -> Callable[[Scenario], list[str] | None]:
    """Run the command on GitHub Actions, and return the lines of its digest, as the runner reads them, or `None`.

    `GITHUB_EVENT_PATH` is the case's to set: with none, no push started the run.
    """
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.delenv('GITHUB_EVENT_PATH', raising=False)

    def run(scenario: Scenario) -> list[str] | None:
        planned = plan(scenario)
        assert planned.status == cli.STEP, planned.out + planned.err
        opening = f'::notice title=the {STACK} plan::'
        written = [line.removeprefix(opening) for line in planned.out.splitlines() if line.startswith(opening)]
        if not written:
            return None
        (message,) = written
        # The order the runner unescapes in (`ActionCommand.UnescapeData`).
        return message.replace('%0D', '\r').replace('%0A', '\n').replace('%25', '%').split('\n')

    return run


def _stepped(*events: dict[str, object]) -> Scenario:
    """A plan whose JSON preview refuses the steps `events` opens."""
    return Scenario(status=cli.REFUSED, events=[*events, SUMMARY], plain=cli.REFUSED)


def test_a_digest_counts_and_names_each_resource_the_plan_changes_and_no_other(
    digest_of: Callable[[Scenario], list[str] | None],
) -> None:
    """A replacement is one change, whichever steps the engine makes it of."""
    digest = digest_of(
        _stepped(
            step_event('update', 'node-a'),
            step_event('update', 'node-b'),
            step_event('same', 'untouched'),
            step_event('read', 'looked-up'),
            PROVIDER_STEP,
            *(step_event(op, 'node-c') for op in REPLACEMENT),
        )
    )

    assert digest is not None
    assert '替换 1 个' in digest[0]
    assert '更新 2 个' in digest[0]
    (replaced,) = (line for line in digest if 'node-c' in line)
    assert replaced.startswith('替换 Instance')
    (updated,) = (line for line in digest if 'node-a' in line)
    assert updated.startswith('更新 Instance')
    assert 'node-b' in updated
    for left_out in ('untouched', 'looked-up', 'default'):
        assert left_out not in '\n'.join(digest)


def test_a_digest_holds_no_value_of_a_property(digest_of: Callable[[Scenario], list[str] | None]) -> None:
    """The run's annotations are public."""
    digest = digest_of(_stepped(step_event('update', 'node-a'), *(step_event(op, 'node-b') for op in REPLACEMENT)))

    assert digest is not None
    assert PROPERTY not in '\n'.join(digest)


def test_a_digest_says_a_replacement_ahead_of_an_update(digest_of: Callable[[Scenario], list[str] | None]) -> None:
    """A digest that is too long loses its end, so what can lose data is said first."""
    digest = digest_of(_stepped(step_event('update', 'node-a'), *(step_event(op, 'node-b') for op in REPLACEMENT)))

    assert digest is not None
    replaced, updated = (line for line in digest if 'node-' in line)
    assert 'node-b' in replaced
    assert 'node-a' in updated


def test_a_digest_of_a_replacement_warns_that_data_may_be_lost(
    digest_of: Callable[[Scenario], list[str] | None],
) -> None:
    digest = digest_of(_stepped(*(step_event(op, 'node-a') for op in REPLACEMENT)))

    assert digest is not None
    assert any('数据' in line for line in digest)


def test_a_step_the_previews_exit_does_not_count_is_said_from_its_log(
    digest_of: Callable[[Scenario], list[str] | None],
) -> None:
    digest = digest_of(
        Scenario(
            document=json.dumps({'steps': [{'op': 'delete-replaced', 'urn': URN, 'oldState': STATE}]}),
            events=[step_event('delete-replaced', 'left-over'), SUMMARY],
        )
    )

    assert digest is not None
    assert any('left-over' in line for line in digest)


def test_a_digest_too_long_drops_updates_before_a_delete_and_counts_them(
    digest_of: Callable[[Scenario], list[str] | None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the push carries stays, and the counts are of the whole plan."""
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(_push(tmp_path, tmp_path, [('a' * 40, 'the one commit')])))
    updated = [f'a-resource-with-a-name-of-some-length-{number:03}' for number in range(100)]

    digest = digest_of(_stepped(*(step_event('update', name) for name in updated), step_event('delete', 'the-deleted')))

    assert digest is not None
    whole = '\n'.join(digest)
    assert len(whole) <= stack_digest.LENGTH
    assert '更新 100 个' in digest[0]
    assert 'the-deleted' in whole
    assert 'the one commit' in whole
    named = sum(name in whole for name in updated)
    assert 0 < named < len(updated)
    assert any(f'{len(updated) - named} 个' in line for line in digest[1:])


def test_an_old_copy_left_from_an_earlier_replacement_is_said_beside_the_next(
    digest_of: Callable[[Scenario], list[str] | None],
) -> None:
    digest = digest_of(_stepped(*(step_event(op, 'node-c') for op in (*REPLACEMENT, 'delete-replaced'))))

    assert digest is not None
    assert '替换 1 个' in digest[0]
    assert '删除旧副本 1 个' in digest[0]


@pytest.mark.parametrize('address', ['10.20.0.16', '10.20.0.16:22', 'fd00:10:20::16'])
def test_an_address_in_a_name_is_left_out(digest_of: Callable[[Scenario], list[str] | None], address: str) -> None:
    digest = digest_of(_stepped(step_event('update', f'route-{address}/a')))

    assert digest is not None
    assert any('route-' in line for line in digest)
    assert address.removesuffix(':22') not in '\n'.join(digest)


def _push(directory: Path, repository: Path, commits: list[tuple[str, str]]) -> Path:
    """The event of a push of `commits`, each its id and its message, as the runner writes it for a job."""
    event = directory / 'event.json'
    _ = event.write_text(
        json.dumps(
            {
                'repository': {'clone_url': str(repository)},
                'commits': [{'id': commit, 'message': message} for commit, message in commits],
            }
        )
    )
    return event


def test_a_plan_with_a_step_says_which_pull_requests_the_push_carries(
    digest_of: Callable[[Scenario], list[str] | None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pull request's commits are those up to its head, which the forge names over git."""
    forge = tmp_path / 'forge'
    _ = run(tmp_path, 'git', 'init', '--quiet', str(forge))
    identity = ('-c', 'user.name=A Person', '-c', 'user.email=person@example.invalid')
    commits: list[tuple[str, str]] = []
    for subject in ('nodes: larger', 'dns: one of two', 'dns: a literal %0A', 'pushed by hand'):
        message = f'{subject}\n\nWhy it is so.'
        _ = run(forge, 'git', *identity, 'commit', '--quiet', '--allow-empty', '--message', message)
        commits.append((run(forge, 'git', 'rev-parse', 'HEAD').strip(), message))
    # 1149 was closed and opened again as 1153 at the same head, and git lists 7 after both.
    for number, (head, _message) in {1149: commits[0], 1153: commits[0], 7: commits[0], 9: commits[2]}.items():
        _ = run(forge, 'git', 'update-ref', f'refs/pull/{number}/head', head)
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(_push(tmp_path, forge, commits)))

    digest = digest_of(_stepped(step_event('update', 'node-a')))

    assert digest is not None
    first, second, third = digest[-3:]
    assert first == '#1153 nodes: larger'
    assert second.startswith('#9 dns: a literal %0A')
    assert '2' in second.removeprefix('#9 dns: a literal %0A')
    assert third == 'pushed by hand'
    assert '数据' not in '\n'.join(digest)


def test_a_forge_that_does_not_answer_leaves_the_commits_their_titles(
    digest_of: Callable[[Scenario], list[str] | None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = _push(tmp_path, tmp_path / 'no-repository', [('a' * 40, 'nodes: larger'), ('b' * 40, 'dns: moved')])
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))

    digest = digest_of(_stepped(step_event('update', 'node-a')))

    assert digest is not None
    assert digest[-2:] == ['nodes: larger', 'dns: moved']


def test_a_log_that_says_no_step_leaves_the_answer_a_step_with_no_digest(
    digest_of: Callable[[Scenario], list[str] | None],
) -> None:
    assert digest_of(Scenario(status=cli.REFUSED, events=[step_event('update', 'node-a')], plain=cli.REFUSED)) is None


def test_a_digest_the_output_cannot_carry_leaves_the_answer_a_step(stand_in: Path, tmp_path: Path) -> None:
    """The command as it is installed, since `pytest`'s own capture carries any character."""
    _stepped(step_event('update', 'node-a')).write(stand_in)
    event = _push(tmp_path, tmp_path / 'no-repository', [('a' * 40, 'nodes: \ud800')])
    on_actions = {'GITHUB_ACTIONS': 'true', 'GITHUB_EVENT_PATH': str(event)}

    planned = process_sessions.run(COMMAND, env=os.environ | on_actions, text=True, timeout=WAIT)

    assert planned.returncode == cli.STEP, planned.stdout + planned.stderr
    assert '::notice' not in planned.stdout


@dataclass(frozen=True)
class Hung:
    """A run of the stand-in that is waiting for a signal: its pid, and its plugin's where it started one."""

    pulumi: int
    plugin: int | None

    def gone(self) -> bool:
        return all(_gone(pid) for pid in (self.pulumi, self.plugin) if pid is not None)


def _ready(scenario: Path) -> Path:
    """The file the stand-in writes its pids to once it is ready for a signal."""
    return scenario.with_name(f'{scenario.name}.pid')


def _asked(scenario: Path, nth: int) -> Path:
    """The file the stand-in writes as it takes its `nth` signal."""
    return scenario.with_name(f'{scenario.name}.asked.{nth}')


def _until(condition: Callable[[], bool], failure: str) -> Iterator[None]:
    """Yield until `condition` holds, and fail with `failure` at the stop-loss."""
    # The wait of the code under test paces these looks, which `waiting.until` would do itself.
    stop_loss = time.monotonic() + WAIT  # noqa: TID251 -- hang guard: the deadline of a poll
    while not condition():
        assert time.monotonic() < stop_loss, failure  # noqa: TID251 -- hang guard: the deadline of a poll
        yield


def _written(path: Path) -> Iterator[None]:
    return _until(path.exists, f'the stand-in never wrote {path.name}')


def _wait_for(path: Path) -> None:
    _ = waiting.until(path.exists, f'the stand-in writes {path.name}', within=WAIT)


def _hung(scenario: Path) -> Hung:
    """The stand-in's run, once it is ready for a signal."""
    written = _ready(scenario)
    _wait_for(written)
    pids = json.loads(written.read_text())
    return Hung(pulumi=pids['pulumi'], plugin=pids['plugin'])


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _started(scenario: Scenario, stand_in: Path) -> AbstractContextManager[process_sessions.Command]:
    scenario.write(stand_in)
    return process_sessions.started(COMMAND, env=os.environ)


@pytest.mark.parametrize('signum', [signal.SIGTERM, signal.SIGINT, signal.SIGHUP], ids=lambda signum: signum.name)
def test_a_signal_that_ends_the_command_ends_its_run_and_the_runs_plugins_first(
    stand_in: Path, signum: signal.Signals
) -> None:
    """SIGHUP among them, which the CLI does not handle and is passed on as SIGTERM."""
    with _started(Scenario(status='cancels on one signal'), stand_in) as command:
        hung = _hung(stand_in)

        os.kill(command.pid, signum)

        assert command.wait(timeout=WAIT) == -signum
        assert hung.gone()


def test_a_second_signal_asks_the_run_again_rather_than_killing_it(stand_in: Path) -> None:
    """A run killed outright would leave its plugin; asked again, it stops the plugin itself."""
    with _started(Scenario(status='cancels on the second signal'), stand_in) as command:
        hung = _hung(stand_in)
        os.kill(command.pid, signal.SIGTERM)
        _wait_for(_asked(stand_in, 1))

        os.kill(command.pid, signal.SIGTERM)

        assert command.wait(timeout=WAIT) == -signal.SIGTERM
        assert hung.gone()


class _Deadlines:
    """`preview.Deadline` in the case's hands: each deadline a wait makes comes when its script ends, not with time.

    The scripts are the deadlines' in the order the wait makes them. A
    script goes on to its next `yield` each time the wait reads its deadline,
    so what it does between two of them -- a signal to this process, say --
    lands inside the wait. A deadline past the last script has come as it is
    made, and `durations`, how long each was made for, shows it. A script
    that fails at its stop-loss fails the wait with it, and every deadline
    has come from then on, so the wait's own way out kills the run.
    """

    def __init__(self, *scripts: Iterator[None]) -> None:
        self.durations: list[float] = []
        self._scripts = iter(scripts)
        self._failed = False

    def __call__(self, seconds: float) -> SimpleNamespace:
        self.durations.append(seconds)
        script = next(self._scripts, iter(()))
        return SimpleNamespace(left=lambda: self._left(script))

    def _left(self, script: Iterator[None]) -> float:
        if self._failed:
            return 0.0
        try:
            next(script)
        except StopIteration:
            return 0.0
        except AssertionError:
            self._failed = True
            raise
        return 1.0


def _install(monkeypatch: pytest.MonkeyPatch, *scripts: Iterator[None]) -> _Deadlines:
    """Put `preview`'s waits on `scripts`, for a run whose output is not captured.

    A step is of no length, so a wait that did not hold to its deadline
    leaves the run no time to answer before the kill. A step of no length
    never reads a captured run's output, nor sees that run end.
    """
    deadlines = _Deadlines(*scripts)
    monkeypatch.setattr(preview, 'Deadline', deadlines)
    monkeypatch.setattr(preview, 'STEP', 0)
    return deadlines


def _never() -> Iterator[None]:
    """The script of a deadline the run ends ahead of."""
    return _until(lambda: False, 'the run never ended')


def _graces(scenario: Path, behavior: str) -> tuple[Iterator[None], Iterator[None]]:
    """The two graces of a run asked by the command alone: each comes once the run has taken the asking before it."""
    return _written(_asked(scenario, 1)), _written(_asked(scenario, 2)) if behavior == 'stuck' else _never()


def test_a_second_signal_does_not_bring_the_kill_forward(stand_in: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run takes the second asking for part of the first, and ends on the one sent at `GRACE`, not on a kill."""

    def signalled_once_ready() -> Iterator[None]:
        yield from _written(_ready(stand_in))
        signal.raise_signal(signal.SIGTERM)
        yield from _never()

    def signalled_again_once_asked() -> Iterator[None]:
        yield from _written(_asked(stand_in, 1))
        signal.raise_signal(signal.SIGTERM)
        yield from _written(_asked(stand_in, 2))

    deadlines = _install(monkeypatch, signalled_once_ready(), signalled_again_once_asked(), _never())
    Scenario(plain='drops the second asking').write(stand_in)

    with pytest.raises(preview.Signalled) as signalled:
        _ = preview.run(['preview', '--stack', STACK])

    assert signalled.value.signum == signal.SIGTERM
    assert _hung(stand_in).gone()
    assert deadlines.durations == [preview.TIMEOUT, preview.GRACE, preview.GRACE]


class _SignalInsideTheWaitLock:
    """`Popen`'s wait lock, with a SIGTERM handled the moment a timed wait has taken it.

    CPython's timed `Popen.wait` takes the lock with `acquire(False)` and
    releases it in a `finally` that starts on the next line, so a handler
    that raised there would leave it held and the child unreapable for good.
    This lock runs the handler installed for SIGTERM at exactly that point,
    once the stand-in is ready for the signal, as a signal landing there would.
    An exception the handler raises is recorded in `raised` and goes on, with
    the lock released first, so a handler that raises fails the case by name
    rather than leaving the run unreapable.
    """

    def __init__(self, ready: Path, raised: list[BaseException]) -> None:
        self._lock = threading.Lock()
        self._ready = ready
        self._fired = False
        self._raised = raised

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        taken = self._lock.acquire(blocking, timeout)
        if taken and not blocking and not self._fired and self._ready.exists():
            self._fired = True
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler), 'the run installed no handler for SIGTERM'
            try:
                handler(signal.SIGTERM, None)
            except BaseException as exc:
                self._lock.release()
                self._raised.append(exc)
                raise
        return taken

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()


def test_a_signal_handled_inside_the_wait_still_lets_the_run_be_reaped(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The handler raises nothing into `Popen`'s locking, so the run ends on the signal and is reaped."""
    raised: list[BaseException] = []
    monkeypatch.setattr(
        subprocess,
        'threading',
        SimpleNamespace(Lock=lambda: _SignalInsideTheWaitLock(_ready(stand_in), raised)),
    )
    Scenario(plain='cancels on one signal').write(stand_in)

    with pytest.raises(preview.Signalled) as signalled:
        _ = preview.run(['preview', '--stack', STACK])

    assert raised == []
    assert signalled.value.signum == signal.SIGTERM
    assert _hung(stand_in).gone()


def test_a_signal_the_run_does_not_answer_is_sent_again_once_the_grace_has_passed(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run keeps waiting on the first asking, and ends on the one sent at `GRACE`."""

    def signalled_once_ready() -> Iterator[None]:
        yield from _written(_ready(stand_in))
        signal.raise_signal(signal.SIGTERM)
        yield from _never()

    deadlines = _install(monkeypatch, signalled_once_ready(), _written(_asked(stand_in, 1)), _never())
    Scenario(plain='cancels on the second signal').write(stand_in)

    with pytest.raises(preview.Signalled) as signalled:
        _ = preview.run(['preview', '--stack', STACK])

    assert signalled.value.signum == signal.SIGTERM
    assert _hung(stand_in).gone()
    assert deadlines.durations == [preview.TIMEOUT, preview.GRACE, preview.GRACE]


def test_a_signal_the_command_was_started_ignoring_stays_ignored(stand_in: Path) -> None:
    """As `nohup` starts it: a SIGHUP then a SIGTERM, delivered in that order, and the command dies of the SIGTERM."""
    Scenario(status='cancels on one signal').write(stand_in)
    with process_sessions.started(
        ['env', '--ignore-signal=HUP', str(STACK_PLAN), '--stack', STACK], env=os.environ
    ) as command:
        hung = _hung(stand_in)

        os.kill(command.pid, signal.SIGHUP)
        os.kill(command.pid, signal.SIGTERM)

        assert command.wait(timeout=WAIT) == -signal.SIGTERM
        assert hung.gone()


def test_a_signal_during_the_json_run_leaves_no_event_log_behind(stand_in: Path, tmp_path: Path) -> None:
    """The command dies of the signal once its temporary directory is gone."""
    temporary = tmp_path / 'tmp'
    temporary.mkdir()
    Scenario(status='cancels on one signal').write(stand_in)
    with process_sessions.started(COMMAND, env=os.environ | {'TMPDIR': str(temporary)}) as command:
        hung = _hung(stand_in)

        os.kill(command.pid, signal.SIGTERM)

        assert command.wait(timeout=WAIT) == -signal.SIGTERM
        assert hung.gone()
        assert list(temporary.iterdir()) == []


def test_a_run_that_reads_the_terminal_reads_nothing_and_fails_at_once(stand_in: Path) -> None:
    """Started with a terminal that never answers -- a pipe nothing writes to -- the command still ends, with no answer."""
    Scenario(status='reads the terminal').write(stand_in)
    with process_sessions.started(COMMAND, env=os.environ, stdin=process_sessions.PIPE) as command:
        assert command.wait(timeout=WAIT) == cli.NO_ANSWER


@pytest.mark.parametrize('behavior', ['cancels on the second signal', 'stuck'])
def test_a_run_still_going_at_its_bound_is_stopped_and_no_answer(
    monkeypatch: pytest.MonkeyPatch, stand_in: Path, tmp_path: Path, behavior: str
) -> None:
    """Asked twice, `GRACE` apart, so it stops its plugins; killed past the second asking where it answers neither."""
    deadlines = _install(monkeypatch, _written(_ready(stand_in)), *_graces(stand_in, behavior))
    Scenario(plain=behavior).write(stand_in)

    status = cli.main(['--stack', STACK, '--save-plan', str(tmp_path / 'plan.json')])

    assert status == cli.NO_ANSWER
    assert _hung(stand_in).gone()
    assert deadlines.durations == [preview.TIMEOUT, preview.GRACE, preview.GRACE]


def test_a_deadline_comes_once_the_clock_has_moved_by_its_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deadline `preview` counts down where it ships, on a clock the case moves."""
    now = 100.0
    monkeypatch.setattr(preview, 'time', SimpleNamespace(monotonic=lambda: now))
    deadline = preview.Deadline(preview.GRACE)

    now += preview.GRACE - 1
    assert deadline.left() > 0

    now += 1
    assert deadline.left() <= 0


class _CommandFailed(Exception):
    """An exception of the command's own, raised into its wait on a run."""


@pytest.mark.parametrize('behavior', ['cancels on the second signal', 'stuck'])
def test_an_exception_that_leaves_the_wait_stops_the_run_before_it_goes_on(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch, behavior: str
) -> None:
    """Stopped as a run at its bound is: asked twice, `GRACE` apart, and killed past the second where it answers neither."""

    def fails_once_ready() -> Iterator[None]:
        yield from _written(_ready(stand_in))
        raise _CommandFailed

    deadlines = _install(monkeypatch, fails_once_ready(), *_graces(stand_in, behavior))
    Scenario(plain=behavior).write(stand_in)

    with pytest.raises(_CommandFailed):
        _ = preview.run(['preview', '--stack', STACK])

    assert _hung(stand_in).gone()
    assert deadlines.durations == [preview.TIMEOUT, preview.GRACE, preview.GRACE]


# --------------------------------------------------------------------------
# `local-stack-plan`: a workspace's program under the primary's slots.
# --------------------------------------------------------------------------

#: A `pulumi` whose program writes a working file where `physical`'s does. It
#: records where it ran and what it was given, then plans a step, or has the
#: command told to stop and ends when that reaches it.
WORKING = f"""\
#!{sys.executable}
import json
import os
import signal
import sys

os.makedirs('.credentials/libvirt', exist_ok=True)
open('.credentials/libvirt/identity', 'w').close()
with open(os.environ['STARTED'], 'w') as started:
    json.dump({{'cwd': os.getcwd(), 'env': dict(os.environ)}}, started)
if os.environ.get('SIGNALLED'):
    signal.pthread_sigmask(signal.SIG_BLOCK, {{signal.SIGTERM}})
    os.kill(os.getppid(), signal.SIGTERM)
    signal.sigwait({{signal.SIGTERM}})
    sys.exit(1)
sys.exit({cli.REFUSED})
"""


@dataclass(frozen=True)
class Checkouts:
    """A forge, the primary checkout of it, whose slots are filled, and a workspace of the primary outside it."""

    remote: Remote
    primary: Path
    workspace: Path
    #: What `WORKING` records of its start.
    started: Path

    def primarys_working_copy(self) -> str:
        """The commit the primary's `@` is, read without a snapshot of it."""
        return run(
            self.workspace, 'jj', '--ignore-working-copy', 'log', '--no-graph', '-r', 'default@', '-T', 'commit_id'
        )


@pytest.fixture
def checkouts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Checkouts:
    pinned_tools.require('jj')
    remote, primary = repositories(tmp_path, monkeypatch)
    workspace = tmp_path / 'elsewhere'
    _ = run(primary, 'jj', 'workspace', 'add', '-r', 'main', str(workspace))
    slots = workstation.slots(primary)
    (slots / credential_slots.BUNDLE).mkdir(parents=True)
    _ = (slots / credential_slots.BUNDLE / bundle.URL_FILE).write_text('file:///the-estates-backend\n')
    _ = (slots / credential_slots.PHYSICAL_PASSPHRASE).write_text('physicals-own-passphrase\n')
    program = tmp_path / 'bin' / 'pulumi'
    program.parent.mkdir()
    _ = program.write_text(WORKING)
    program.chmod(0o755)
    monkeypatch.setenv('PATH', f'{program.parent}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('STARTED', str(tmp_path / 'started.json'))
    # What a shell exported names another backend and another passphrase.
    monkeypatch.setenv(stack_environment.BACKEND_URL_ENV, 'file:///another-backend')
    monkeypatch.setenv(stack_environment.PASSPHRASE_ENV, 'a-passphrase-a-shell-exported')
    return Checkouts(remote=remote, primary=primary, workspace=workspace, started=tmp_path / 'started.json')


def test_a_workspaces_program_runs_under_the_primarys_slots_and_leaves_no_working_file(
    checkouts: Checkouts,
) -> None:
    before = checkouts.primarys_working_copy()

    status = local.run(STACK, checkout=checkouts.workspace, base=os.environ)

    assert status == cli.STEP
    started = json.loads(checkouts.started.read_text())
    assert started['cwd'] == str(checkouts.workspace)
    assert started['env'][stack_environment.BACKEND_URL_ENV] == 'file:///the-estates-backend'
    assert started['env'][stack_environment.PASSPHRASE_ENV] == 'physicals-own-passphrase'
    assert not workstation.slots(checkouts.workspace).exists()
    assert checkouts.primarys_working_copy() == before


def test_a_plan_told_to_stop_leaves_no_working_file_in_the_workspace(
    checkouts: Checkouts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('SIGNALLED', '1')

    with pytest.raises(preview.Signalled):
        _ = local.run(STACK, checkout=checkouts.workspace, base=os.environ)

    assert checkouts.started.exists()
    assert not workstation.slots(checkouts.workspace).exists()


def test_a_workspace_behind_the_forges_main_is_refused_before_a_preview(checkouts: Checkouts) -> None:
    _ = checkouts.remote.commit('main', 'landed.txt', 'landed\n')

    with pytest.raises(manual_run.CheckRefused, match="the forge's main"):
        _ = local.run(STACK, checkout=checkouts.workspace, base=os.environ)

    assert not checkouts.started.exists()
