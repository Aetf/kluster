"""`stack-plan` and `kluster.lib.state_only` against the pinned `pulumi`, whose previews both read.

What the two read has a shape only the engine can produce: the saved plan
and the event log of a preview for the command, the JSON document's states
and the event log's outputs for the reading. So each case runs the CLI
`mise.toml` pins over a `file://` backend and a `PULUMI_HOME` of the case's
own (framework/testing.md §8). A state several cases start from is made once,
and each runs over a copy of it.

The changes that no step carries are `PROGRAM`'s: one resource, component or
stack output for each, and a resource, `gathered`, that depends on several
`part`s, some through `depends_on` and some through its input, whose state
therefore lists several members in each of its dependency fields. The
program reads the change a case makes from `PROBE_CHANGE`, so a baseline `up`
and the changed program are the same file under two environments.

Each change of `STATE_ONLY` is one an `up` writes and the preview plans no
step for (the program registers it, the state does not hold it yet), and one
plan makes them all. The command lets that plan through, the reading names
each field under its own resource, and after an `up` held to the plan the
reading finds nothing to write: a field the comparison could never settle
would otherwise have the operator driver ask on every run.

The module also holds the layer's tripwire (style/README.md, "A workaround
for an upstream defect is a layer of its own"): the bare preview under
`--expect-no-changes` still exits 0 on those changes, which is the
defect the reading answers. A release that refuses one turns that case red,
and the removal condition in `kluster.lib.state_only`'s docstring is then
what to read. The driver counts the steps of its refreshed preview as the
engine's `HasChanges` does, which is what `--expect-no-changes` refuses on.

One case runs another program, `WAITING`, whose provider call never returns,
and no command: it asks `pulumi` itself to stop, twice, and holds that no
process of the run is left, which is what `kluster.scripts.stack_plan.preview`
rests its stop on. Only the real CLI shows what a run asked to stop does with
its plugins; the stand-in of `tests/test_stack_plan.py` copies it, and holds
when the command asks.

The cases over `LEAVING` run a program that can leave behind what
the engine's summary does not count: a replaced resource's old copy, whose
delete the command reads as a step and its guard refuses, and the operations
of a state-only plan other than `same`, which the guard lets through.

The command runs as its console script, the one `pyproject.toml` installs,
and every command leads a POSIX session of its own that ends with it
(`process_sessions`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess as sp
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import process_sessions
import pytest
import waiting
from scratch_projects import ScratchProject, copied, scratch_project

from kluster.lib import state_only
from kluster.scripts.stack_plan import cli

#: How long one case may take: its project's set-up and every command it runs
#: against the engine. On 24 cores at a load average of about 16, under the
#: suite's four workers, the slowest case took 6 s, its module's state
#: included. Twice `COMMAND_TIMEOUT`, so a stalled command fails naming
#: itself before this fires; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one command -- a `pulumi` run, or the whole of `stack-plan` -- may
#: take before the case fails naming it: a stop-loss, many times the whole case
#: as measured, and below the case bound.
COMMAND_TIMEOUT = 120

pytestmark = [
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

#: The console script, installed beside the interpreter the suite runs on.
STACK_PLAN = Path(sys.executable).parent / 'stack-plan'

STACK = 'probe'

#: The secrets the program registers, as an input and as a stack output, and
#: the one its component registers under `PROBE_CHANGE=component output made
#: secret`, which nothing the command prints may carry.
SECRET_INPUT = 'an-input-nobody-may-read'
SECRET_OUTPUT = 'an-output-nobody-may-read'
SECRET_COMPONENT_OUTPUT = 'a-component-output-nobody-may-read'

#: What the program refuses to run with under `PROBE_CHANGE=refused`.
REFUSAL = 'the program names this reason'

#: The resources are the engine's own `Stash`, which no plugin serves, so a run
#: starts none.
PROGRAM = f"""\
import os

import pulumi

CHANGE = os.environ.get('PROBE_CHANGE', '')

if CHANGE == 'refused':
    raise pulumi.RunError({REFUSAL!r})


def changed(change):
    return CHANGE in ('state only', change)


class Holder(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('probe:index:Holder', name)
        self.register_outputs({{
            'held': 'changed' if changed('component output') else 'as it was',
            'marked': pulumi.Output.secret({SECRET_COMPONENT_OUTPUT!r})
            if changed('component output made secret')
            else 'as it was',
        }})


holder = Holder('holder')
first = pulumi.Stash(
    'first',
    input={{
        'value': 'changed' if CHANGE == 'input' else 'as it was',
        'token': pulumi.Output.secret({SECRET_INPUT!r}),
    }},
)

for change, options in {{
    'protect': pulumi.ResourceOptions(protect=True),
    'retain on delete': pulumi.ResourceOptions(retain_on_delete=True),
    'depends on': pulumi.ResourceOptions(depends_on=[first]),
    'deleted with': pulumi.ResourceOptions(deleted_with=first),
    'moved under a parent by an alias': pulumi.ResourceOptions(
        parent=holder, aliases=[pulumi.Alias(parent=pulumi.ROOT_STACK_RESOURCE)]
    ),
    'ignore changes': pulumi.ResourceOptions(ignore_changes=['input']),
    'replace on changes': pulumi.ResourceOptions(replace_on_changes=['input']),
    'additional secret outputs': pulumi.ResourceOptions(additional_secret_outputs=['output']),
    'custom timeouts': pulumi.ResourceOptions(custom_timeouts=pulumi.CustomTimeouts(create='5m')),
}}.items():
    pulumi.Stash(change, input='as it was', opts=options if changed(change) else None)

if changed('renamed by an alias'):
    pulumi.Stash('renamed', input='as it was', opts=pulumi.ResourceOptions(aliases=[pulumi.Alias(name='named')]))
else:
    pulumi.Stash('named', input='as it was')

parts = [pulumi.Stash(f'part-{{number}}', input=str(number)) for number in range(8)]
pulumi.Stash(
    'gathered',
    input=pulumi.Output.all(*(part.urn for part in parts[4:])).apply(' '.join),
    opts=pulumi.ResourceOptions(depends_on=parts[:4]),
)

pulumi.export('exported', 'changed' if changed('stack output') else 'as it was')
pulumi.export('token', pulumi.Output.secret({SECRET_OUTPUT!r}))
if changed('stack output added'):
    pulumi.export('added', 'new')
"""

#: Every change of the program that a `same` step carries, by the name the
#: program reads it under, as the resource the plan names it at and the field
#: of the state that moves.
STATE_ONLY = {
    'protect': ('protect', 'protect'),
    'retain on delete': ('retain on delete', 'retainOnDelete'),
    'depends on': ('depends on', 'dependencies'),
    'deleted with': ('deleted with', 'deletedWith'),
    'renamed by an alias': ('renamed', 'urn'),
    'moved under a parent by an alias': ('moved under a parent by an alias', 'parent'),
    'ignore changes': ('ignore changes', 'ignoreChanges'),
    'replace on changes': ('replace on changes', 'replaceOnChanges'),
    'additional secret outputs': ('additional secret outputs', 'additionalSecretOutputs'),
    'custom timeouts': ('custom timeouts', 'customTimeouts.create'),
    'stack output': (f'probe-{STACK}', 'outputs.exported'),
    'stack output added': (f'probe-{STACK}', 'outputs.added'),
    'component output': ('holder', 'outputs.held'),
    'component output made secret': ('holder', 'outputs.marked'),
}
#: Every change of `STATE_ONLY` at once.
ALL = 'state only'


@dataclass
class Engine:
    """One scratch project and its backend, and the commands a case runs against it."""

    project: Path
    env: dict[str, str]

    @property
    def saved(self) -> Path:
        """Where the command saves this stack's plan, outside the project."""
        return self.project.with_name('saved.plan.json')

    def up_held_to_saved(self, change: str) -> None:
        """The `up` that the deploy chain runs behind a plan the command let through."""
        held = self.pulumi(
            *('up', '--yes', '--skip-preview', '--stack', STACK, '--plan', str(self.saved)), change=change
        )
        assert held.returncode == 0, held.stdout + held.stderr

    def written(self, change: str = '') -> state_only.Fields | state_only.Stepped:
        """What `state_only` reads that an `up` would write, off the preview it asks for."""
        events = self.project.with_name('events.jsonl')
        logging = replace(self, env=self.env | state_only.ENVIRONMENT)
        previewed = logging.pulumi(*state_only.arguments(events), '--stack', STACK, change=change)
        return state_only.answer(previewed.returncode, previewed.stdout, events)

    def pulumi(self, *args: str, change: str = '') -> sp.CompletedProcess[str]:
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args],
            cwd=self.project,
            env=self.env | {'PROBE_CHANGE': change},
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    def up(self, change: str = '') -> None:
        applied = self.pulumi('up', '--yes', '--skip-preview', '--stack', STACK, change=change)
        assert applied.returncode == 0, applied.stdout + applied.stderr

    def stack_plan(self, change: str = '', *flags: str) -> sp.CompletedProcess[str]:
        """The command, its plan saved to `saved`."""
        return process_sessions.run(
            [str(STACK_PLAN), '--stack', STACK, '--save-plan', str(self.saved), *flags],
            cwd=self.project,
            env=self.env | {'PROBE_CHANGE': change},
            text=True,
            timeout=COMMAND_TIMEOUT,
        )


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _initialized(scratch: ScratchProject) -> Engine:
    """`scratch`'s stack, initialized and never applied."""
    engine = Engine(project=scratch.directory, env=scratch.env)
    # The backend in hand is its own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.pulumi('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    return engine


@pytest.fixture(scope='module')
def applied(tmp_path_factory: pytest.TempPathFactory) -> ScratchProject:
    """A stack after its first `up` of the unchanged program."""
    scratch = scratch_project(tmp_path_factory.mktemp('applied'), PROGRAM)
    _initialized(scratch).up()
    return scratch


@pytest.fixture
def launched(tmp_path: Path, applied: ScratchProject) -> Engine:
    """The case's own copy of `applied`."""
    scratch = copied(applied, tmp_path)
    return Engine(project=scratch.directory, env=scratch.env)


def test_an_unchanged_program_would_write_nothing_whatever_order_its_dependencies_come_in(launched: Engine) -> None:
    """`gathered`'s dependencies come in a fresh order on every registration, and are the same members."""
    assert launched.written() == state_only.Fields(())


def test_an_input_change_is_a_resource_step_and_named_in_the_digest(launched: Engine) -> None:
    """The digest reads the engine's own event log, whose shape is the engine's to move."""
    on_actions = replace(launched, env=launched.env | {'GITHUB_ACTIONS': 'true'})

    planned = on_actions.stack_plan('input')

    assert planned.returncode == cli.STEP, _ran(planned)
    assert re.search(r'^::notice title=the probe plan::.*first$', planned.stdout, re.M), _ran(planned)


def test_a_change_no_step_carries_is_read_and_let_through_until_an_up_writes_it(launched: Engine) -> None:
    """Each change is read at its resource, with no secret, and lands by an `up` held to the plan the command saved."""
    written = launched.written(ALL)
    planned = launched.stack_plan(ALL)

    assert isinstance(written, state_only.Fields)
    named = {(change.urn.rpartition('::')[2], change.field) for change in written.changes}
    assert {change for change, field in STATE_ONLY.items() if field not in named} == set(), named
    assert planned.returncode == cli.HELD, _ran(planned)
    for secret in (SECRET_INPUT, SECRET_OUTPUT, SECRET_COMPONENT_OUTPUT):
        assert secret not in state_only.section(STACK, written.changes)
        assert secret not in _ran(planned)

    launched.up_held_to_saved(ALL)

    assert launched.written(ALL) == state_only.Fields(())


def test_the_bare_preview_still_exits_0_on_a_change_no_step_carries(launched: Engine) -> None:
    """The defect `kluster.lib.state_only` answers: the preview's own exit counts steps alone.

    It exits 0 on every change of `STATE_ONLY` at once, which it could not
    where it refused one. Only where it does not is each asked by itself, for
    the failure to name.
    """

    def refuses(change: str) -> bool:
        previewed = launched.pulumi('preview', '--stack', STACK, '--expect-no-changes', change=change)
        return previewed.returncode != 0

    refused = [change for change in STATE_ONLY if refuses(change)] if refuses(ALL) else []

    assert refused == [], (
        f'the pinned `pulumi preview --expect-no-changes` now refuses {refused}: '
        'read the removal condition in the docstring of kluster.lib.state_only. A release that refuses '
        'every change of STATE_ONLY is the one that removes the layer; one that refuses some of them leaves '
        'the reading answering for the rest, and the tripwire lists only those.'
    )


def test_a_program_that_refuses_is_reported_by_its_own_reason_alone(launched: Engine) -> None:
    """The CLI's `pulumi-language-python-exec` catches what a program raises by names it takes from the locked SDK.

    Where that SDK is older than the CLI and lacks one, the run ends on the
    handler's own `AttributeError`, which names the wrong fault.
    """
    planned = launched.stack_plan('refused')

    assert planned.returncode == cli.NO_ANSWER, _ran(planned)
    assert f'error: {REFUSAL}' in _ran(planned)
    assert 'Traceback' not in _ran(planned), _ran(planned)


#: The provider plugin of `LEAVING`, which holds nothing: a create answers with
#: what it was given. A `Box` is replaced when its `generation` moves, the old
#: one deleted after the new one is created or, under `PROBE_DELETE_FIRST`,
#: before. The plugin refuses the call `PROBE_REFUSES` names, which cuts the
#: replacement there. A refresh reads each resource as the state holds it,
#: but for the fields `PROBE_READS` gives a `Box`. The version a resource names in
#: its options is its default provider's, so the program moves that version
#: with no plugin of another.
PLUGIN = """\
import json
import os

from pulumi.provider.experimental.property_value import PropertyValue
from pulumi.provider.experimental.provider import (
    CheckResponse,
    ConfigureResponse,
    CreateResponse,
    DiffResponse,
    Provider,
    ReadResponse,
)
from pulumi.provider.experimental.server import main


def refused(call):
    if os.environ.get('PROBE_REFUSES') == call:
        raise Exception(f'the {call} does not go through')


class Stand(Provider):
    async def configure(self, request):
        return ConfigureResponse(
            accept_secrets=True, supports_preview=False, accept_outputs=False, accept_resources=True
        )

    async def check_config(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff_config(self, request):
        return DiffResponse(changes=False)

    async def check(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff(self, request):
        moved = request.old_state.get('generation') != request.new_inputs.get('generation')
        return DiffResponse(
            changes=moved,
            replaces=['generation'] if moved else [],
            delete_before_replace='PROBE_DELETE_FIRST' in os.environ,
        )

    async def create(self, request):
        refused('create')
        generation = request.properties.get('generation')
        resource_id = 'stand-in' if generation is None else generation.value
        return CreateResponse(resource_id=resource_id, properties=request.properties)

    async def read(self, request):
        read = json.loads(os.environ.get('PROBE_READS', '{}')) if '::box' in request.urn else {}
        properties = dict(request.properties) | {key: PropertyValue(value) for key, value in read.items()}
        return ReadResponse(resource_id=request.resource_id, properties=properties, inputs=request.inputs)

    async def delete(self, request):
        refused('delete')


main('stand', '1.0.0', Stand())
"""

#: Under `PROBE_CHANGE=no resource` the program drops the box and one of two
#: resources it read, protects another and moves its package's version; under `protect`
#: it does the protecting alone.
LEAVING = """\
import os

import pulumi

CHANGE = os.environ.get('PROBE_CHANGE')
CHANGED = CHANGE == 'no resource'


class Stand(pulumi.CustomResource):
    def __init__(self, kind, name, props, version='1.0.0', **options):
        super().__init__(f'stand:index:{kind}', name, props, pulumi.ResourceOptions(version=version, **options))


VERSION = '1.1.0' if CHANGED else '1.0.0'

if not CHANGED:
    Stand('Box', 'box', {'generation': os.environ.get('PROBE_GENERATION', 'first')})
    Stand('Box', 'read', {'generation': 'first'}, id='first')
Stand('Box', 'read on', {'generation': 'first'}, VERSION, id='first')
Stand('Packaged', 'packaged', {'value': 'as it was'}, VERSION, protect=CHANGED or CHANGE == 'protect')
"""


@pytest.fixture(scope='module')
def left(tmp_path_factory: pytest.TempPathFactory) -> ScratchProject:
    """A stack of `LEAVING` after its first `up`."""
    scratch = scratch_project(tmp_path_factory.mktemp('left'), LEAVING, providers={'stand': PLUGIN})
    _initialized(scratch).up()
    return scratch


def _cut(scratch: ScratchProject, refuses: str, **environment: str) -> Engine:
    """`scratch`'s box replaced under `environment`, cut where its provider refuses `refuses`."""
    engine = Engine(project=scratch.directory, env=scratch.env | {'PROBE_GENERATION': 'second'} | environment)
    cut = replace(engine, env=engine.env | {'PROBE_REFUSES': refuses})
    applied = cut.pulumi('up', '--yes', '--skip-preview', '--stack', STACK)
    assert applied.returncode != 0, _ran(applied)
    return engine


@pytest.fixture(scope='module')
def left_over(tmp_path_factory: pytest.TempPathFactory, left: ScratchProject) -> Engine:
    """The stack of `left` whose box was replaced and its old copy not deleted; its cases only preview it."""
    return _cut(copied(left, tmp_path_factory.mktemp('left-over')), 'delete')


def test_a_replaced_resources_left_over_old_copy_is_a_step_the_previews_own_exit_does_not_count(
    left_over: Engine,
) -> None:
    bare = left_over.pulumi('preview', '--stack', STACK, '--expect-no-changes')
    planned = left_over.stack_plan()

    assert bare.returncode == 0, _ran(bare)
    assert planned.returncode == cli.STEP, _ran(planned)
    # The old copy shares its URN with the new one, and its id tells it apart.
    assert '[id=first]' in planned.stdout.partition('delete-replaced')[2], _ran(planned)


@pytest.mark.parametrize('program', [(), ('--run-program',)], ids=['refresh', 'refresh by the program'])
def test_a_refreshed_plan_is_refused_for_an_old_copy_or_a_hand_edit_and_for_nothing_less(
    left: ScratchProject, left_over: Engine, tmp_path: Path, program: tuple[str, ...]
) -> None:
    """An output the provider alone moved is no step, nor is a rewrite of state: neither is a finding every day."""
    whole = copied(left, tmp_path / 'whole')

    def refreshed(engine: Engine, change: str = '', **reads: str) -> sp.CompletedProcess[str]:
        reading = replace(engine, env=engine.env | {'PROBE_READS': json.dumps(reads)})
        return reading.stack_plan(change, '--refresh', *program)

    engine = Engine(project=whole.directory, env=whole.env)
    old_copy = refreshed(left_over)
    less = refreshed(engine, 'protect', observed='by the provider')
    edited = refreshed(engine, generation='by hand')

    assert old_copy.returncode == cli.STEP, _ran(old_copy)
    assert '[id=first]' in old_copy.stdout.partition('delete-replaced')[2], _ran(old_copy)
    assert less.returncode == cli.HELD, _ran(less)
    assert edited.returncode == cli.STEP, _ran(edited)


def test_a_state_only_plan_of_every_kind_is_let_through_and_lands(left: ScratchProject, tmp_path: Path) -> None:
    """The plan holds each operation but `same` that changes no resource, short of a read resource's old copy's.

    An `up` held to it writes the state, after which nothing is left to write.
    """
    engine = _cut(copied(left, tmp_path), 'create', PROBE_DELETE_FIRST='true')
    change = 'no resource'

    planned = engine.stack_plan(change)

    assert planned.returncode == cli.HELD, _ran(planned)
    allowed = {
        step
        for resource in json.loads(engine.saved.read_text())['resourcePlans'].values()
        for step in resource['steps']
    }
    assert allowed == {'same', 'create', 'delete', 'discard', 'remove-pending-replace'}

    engine.up_held_to_saved(change)

    assert engine.written(change) == state_only.Fields(())


#: A provider plugin whose `diff` of one resource answers only once it is
#: asked for another's as well. The bound on the wait is a stop-loss: a `diff`
#: that nobody joins fails the preview, rather than holding it to the bound of
#: the command.
MEETING_PLUGIN = """\
import asyncio

from pulumi.provider.experimental.provider import (
    CheckResponse,
    ConfigureResponse,
    CreateResponse,
    DiffResponse,
    Provider,
)
from pulumi.provider.experimental.server import main

both = asyncio.Barrier(2)


class Meeting(Provider):
    async def configure(self, request):
        return ConfigureResponse(
            accept_secrets=True, supports_preview=False, accept_outputs=False, accept_resources=True
        )

    async def check_config(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff_config(self, request):
        return DiffResponse(changes=False)

    async def check(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff(self, request):
        await asyncio.wait_for(both.wait(), 30)
        return DiffResponse(changes=False)

    async def create(self, request):
        return CreateResponse(resource_id='stand-in', properties=request.properties)


main('meeting', '1.0.0', Meeting())
"""

MEETING = """\
import pulumi

for name in ('one', 'other'):
    pulumi.CustomResource('meeting:index:Meeting', name, {'value': 'as it was'})
"""


def test_the_diffs_of_a_plan_are_asked_side_by_side(tmp_path: Path) -> None:
    """The switch the command sets does what it is set for: neither `diff` answers before both are asked."""
    engine = _initialized(scratch_project(tmp_path, MEETING, providers={'meeting': MEETING_PLUGIN}))
    engine.up()

    planned = engine.stack_plan()

    assert planned.returncode == cli.HELD, _ran(planned)


#: A program whose one resource's provider, asked to check it, writes the file
#: `PROBE_WAITING` names and never answers: a preview of it waits on a
#: provider call that does not return, the run a single SIGINT or SIGTERM
#: cancels without ending.
WAITING = """\
import os
import pathlib
import signal

from pulumi.dynamic import Resource, ResourceProvider


class Provider(ResourceProvider):
    def check(self, _olds, _news):
        pathlib.Path(os.environ['PROBE_WAITING']).write_text('waiting')
        while True:
            signal.pause()


class Stand(Resource):
    def __init__(self, name, props):
        super().__init__(Provider(), name, props)


Stand('waits', {'value': 'as it was'})
"""


#: What the pinned CLI prints as it takes the first asking: the event the
#: second asking waits for, since one sent before it may count as part of the
#: first.
ACKNOWLEDGED = 'send SIGTERM again'


def test_a_run_asked_twice_to_stop_leaves_no_process_behind(tmp_path: Path) -> None:
    """The run waits on a provider call, so it ends only on a second asking, and stops its plugins as it does.

    Whatever is left in the POSIX session of `pulumi` once it has died is a
    process of the run: its language host or its provider.
    """
    engine = _initialized(scratch_project(tmp_path, WAITING))
    asked, printed = tmp_path / 'asked', tmp_path / 'printed'
    with printed.open('w') as output:
        # `process_sessions.members` reads the session from the leader's own
        # `Popen`, and `process_sessions.end` ends the session after the case.
        run = sp.Popen(  # noqa: TID251 -- the case reads the session once its leader has died
            ['pulumi', 'preview', '--stack', STACK, '--diff', '--expect-no-changes'],
            cwd=engine.project,
            env=engine.env | {'PROBE_WAITING': str(asked)},
            stdin=sp.DEVNULL,
            stdout=output,
            stderr=sp.STDOUT,
            start_new_session=True,
        )
    try:
        _ = waiting.until(
            asked.exists, 'the preview reaches the provider call', within=COMMAND_TIMEOUT, explain=printed.read_text
        )

        os.killpg(run.pid, signal.SIGTERM)
        _ = waiting.until(
            printed.read_text,
            f'`pulumi` prints {ACKNOWLEDGED!r} on the first asking',
            within=COMMAND_TIMEOUT,
            holds=lambda said: ACKNOWLEDGED in said,
        )
        os.killpg(run.pid, signal.SIGTERM)

        _ = run.wait(timeout=COMMAND_TIMEOUT)
        assert [str(member) for member in process_sessions.members(run)] == []
    finally:
        _ = process_sessions.end(run)
