"""`stack-plan` against the pinned `pulumi`: a change no step carries reads as one an `up` would write.

The command's comparison reads two surfaces of a real preview -- the JSON
document's states and the event log's outputs -- whose shape only the engine
can produce, so each case runs the CLI `mise.toml` pins over a `file://`
backend and a `PULUMI_HOME` of the case's own (framework/testing.md §8),
against a program of stand-ins: two dynamic resources, `first` and `second`,
a component, `holder`, that registers an output, a stack output, and a
resource, `gathered`, that depends on several `part`s, some through
`depends_on` and some through its input, whose state therefore lists several
members in each of its dependency fields, and one, `read`, that the program
reads by its id rather than creates, so a preview carries a `read` step beside
the `same` ones. The
program reads the change a case makes from `PROBE_CHANGE`, so a baseline `up`
and the changed program are the same file under two environments.

Each change below is one an `up` writes and the preview plans no step for
(the program registers it, the state does not hold it yet), and each is
expressed without a provider plugin from the registry. After an `up` of the
changed program, the command reads it as nothing to write: a field the
comparison could never settle would otherwise ask for an approval on every
run.

The module also holds the layer's tripwire (style/README.md, "A workaround
for an upstream defect is a layer of its own"): the bare preview under
`--expect-no-changes` still exits 0 on each of those changes, which is the
defect the command answers. A release that refuses one turns that case red,
and the removal condition in `kluster.lib.state_only`'s docstring is then
what to read. The tripwire is the operator driver's too: the driver counts
the steps of its refreshed preview as the engine's `HasChanges` does, which
is what `--expect-no-changes` refuses on.

One case runs another program, `WAITING`, whose provider call never returns,
and no command: it asks `pulumi` itself to stop, twice, and holds that no
process of the run is left, which is what `kluster.scripts.stack_plan.preview`
rests its stop on. Only the real CLI shows what a run asked to stop does with
its plugins; the stand-in of `tests/test_stack_plan.py` copies it, and holds
when the command asks.

Two cases run a program of their own, `LEAVING`, which can leave behind what
the engine's summary does not count: a replaced resource's old copy, whose
delete the command reads as a step and its guard refuses, and the operations
of a state-only plan other than `same`, which the guard lets through.

Two functions hold the diff a reviewer reads, which the command prints from
the event log of its one preview (`kluster.scripts.stack_plan.replay`).
`CHANGING` creates, updates, replaces and deletes over properties of each
shape, under a provider that says which of them differ and one that does not,
and what the command prints is held to what `pulumi preview --diff` prints,
so a release that changes either is red. The other damages a real log, by an event lost and by a value
the CLI drops as it reads it.

One case holds the word that a plan leaves the stack's outputs as they are
(`kluster.scripts.stack_plan.words`), over `PUBLISHING`: which outputs the
engine shows as known beside a step is the engine's to say.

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
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

import process_sessions
import pytest
import waiting
from scratch_projects import scratch_project

from kluster.lib import Refused, pulumi_engine, state_only
from kluster.scripts.stack_plan import cli, replay

#: How long one case may take: its project's set-up and every command it runs
#: against the engine. On 24 cores at a load average between 5 and 12, with the
#: module's cases spread over six workers, the slowest case took 20 s, its
#: set-up included. Twice `COMMAND_TIMEOUT`, so a stalled command fails naming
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

PROGRAM = f"""\
import os

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider

CHANGE = os.environ.get('PROBE_CHANGE', '')

if CHANGE == 'refused':
    raise pulumi.RunError({REFUSAL!r})


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))


class Stand(Resource):
    def __init__(self, name, props, opts=None):
        super().__init__(Provider(), name, props, opts)


class Holder(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('probe:index:Holder', name)
        held = {{
            'component output': 'changed',
            'component output made secret': pulumi.Output.secret({SECRET_COMPONENT_OUTPUT!r}),
        }}.get(CHANGE, 'as it was')
        self.register_outputs({{'held': held}})


holder = Holder('holder')

first_options = {{
    'protect': pulumi.ResourceOptions(protect=True),
    'retain on delete': pulumi.ResourceOptions(retain_on_delete=True),
    'renamed by an alias': pulumi.ResourceOptions(aliases=[pulumi.Alias(name='first')]),
    'moved under a parent by an alias': pulumi.ResourceOptions(
        parent=holder, aliases=[pulumi.Alias(parent=pulumi.ROOT_STACK_RESOURCE)]
    ),
    'ignore changes': pulumi.ResourceOptions(ignore_changes=['value']),
    'replace on changes': pulumi.ResourceOptions(replace_on_changes=['value']),
    'additional secret outputs': pulumi.ResourceOptions(additional_secret_outputs=['value']),
    'custom timeouts': pulumi.ResourceOptions(custom_timeouts=pulumi.CustomTimeouts(create='5m')),
}}.get(CHANGE)
first = Stand(
    'renamed' if CHANGE == 'renamed by an alias' else 'first',
    {{
        'value': 'changed' if CHANGE == 'input' else 'as it was',
        'token': pulumi.Output.secret({SECRET_INPUT!r}),
    }},
    first_options,
)

second_options = {{
    'depends on': pulumi.ResourceOptions(depends_on=[first]),
    'deleted with': pulumi.ResourceOptions(deleted_with=first),
}}.get(CHANGE)
Stand('second', {{'value': 'as it was'}}, second_options)

Stand('read', {{'value': 'as it was'}}, pulumi.ResourceOptions(id='stand-in'))

parts = [Stand(f'part-{{number}}', {{'value': str(number)}}) for number in range(8)]
Stand(
    'gathered',
    {{'value': pulumi.Output.all(*(part.urn for part in parts[4:])).apply(' '.join)}},
    pulumi.ResourceOptions(depends_on=parts[:4]),
)

pulumi.export('exported', 'changed' if CHANGE == 'stack output' else 'as it was')
pulumi.export('token', pulumi.Output.secret({SECRET_OUTPUT!r}))
if CHANGE == 'stack output added':
    pulumi.export('added', 'new')
"""

#: Every change of the program that a `same` step carries, by the name the
#: program reads it under.
STATE_ONLY = [
    'protect',
    'retain on delete',
    'depends on',
    'deleted with',
    'renamed by an alias',
    'moved under a parent by an alias',
    'ignore changes',
    'replace on changes',
    'additional secret outputs',
    'custom timeouts',
    'stack output',
    'stack output added',
    'component output',
]


@dataclass
class Engine:
    """One scratch project and its backend, and the commands a case runs against it."""

    project: Path
    env: dict[str, str]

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

    def stack_plan(
        self, change: str = '', *flags: str, saved: Path | None = None, state_only_saved: Path | None = None
    ) -> sp.CompletedProcess[str]:
        """The command, saving the plan via `--save-plan` or `--save-state-only-plan` where given."""
        plan_flags: tuple[str, ...] = ()
        if saved is not None:
            plan_flags = ('--save-plan', str(saved))
        elif state_only_saved is not None:
            plan_flags = ('--save-state-only-plan', str(state_only_saved))
        return process_sessions.run(
            [str(STACK_PLAN), '--stack', STACK, *plan_flags, *flags],
            cwd=self.project,
            env=self.env | {'PROBE_CHANGE': change},
            text=True,
            timeout=COMMAND_TIMEOUT,
        )


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


@pytest.fixture
def launched(tmp_path: Path) -> Engine:
    """A fresh stack after its first `up` of the unchanged program."""
    scratch = scratch_project(tmp_path, PROGRAM)
    engine = Engine(project=scratch.directory, env=scratch.env)
    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.pulumi('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    engine.up()
    return engine


def test_an_unchanged_program_would_write_nothing_whatever_order_its_dependencies_come_in(launched: Engine) -> None:
    """`gathered`'s dependencies come in a fresh order on every registration, and are the same members."""
    planned = launched.stack_plan()

    assert planned.returncode == cli.NOTHING, _ran(planned)


def test_unrelated_project_config_mirror_is_nothing_and_state_only_plan_saves_and_applies(
    launched: Engine, tmp_path: Path
) -> None:
    """Adding an unrelated `Pulumi.yaml` `config: versions:*` entry is `NOTHING`, while `protect` saves and applies."""
    project_yaml = launched.project / 'Pulumi.yaml'
    project_yaml.write_text(project_yaml.read_text() + '\nconfig:\n  versions:unrelated-stack:\n    value: "1.2.3"\n')
    saved = tmp_path / 'state-only.plan.json'

    nothing = launched.stack_plan(state_only_saved=saved)

    assert nothing.returncode == cli.NOTHING, _ran(nothing)
    assert not saved.exists(), 'a NOTHING plan must not leave a saved plan file behind'

    state_only_plan = launched.stack_plan('protect', state_only_saved=saved)

    assert state_only_plan.returncode == cli.STATE_ONLY, _ran(state_only_plan)
    assert saved.exists(), 'a STATE_ONLY plan with --save-state-only-plan must keep its guarded plan file'

    applied = launched.pulumi('up', '--yes', '--stack', STACK, '--plan', str(saved), change='protect')
    again = launched.stack_plan('protect', state_only_saved=saved)

    assert applied.returncode == 0, _ran(applied)
    assert again.returncode == cli.NOTHING, _ran(again)
    assert not saved.exists()


def test_an_input_change_is_a_resource_step_and_named_in_the_digest(launched: Engine) -> None:
    """The digest reads the engine's own event log, whose shape is the engine's to move."""
    on_actions = replace(launched, env=launched.env | {'GITHUB_ACTIONS': 'true'})

    planned = on_actions.stack_plan('input')

    assert planned.returncode == cli.STEP, _ran(planned)
    assert re.search(r'^::notice title=the probe plan::.*first$', planned.stdout, re.M), _ran(planned)


@pytest.mark.parametrize('change', STATE_ONLY)
def test_a_change_no_step_carries_is_a_state_only_rewrite_until_an_up_writes_it(launched: Engine, change: str) -> None:
    planned = launched.stack_plan(change)

    assert planned.returncode == cli.STATE_ONLY, _ran(planned)

    launched.up(change)
    again = launched.stack_plan(change)

    assert again.returncode == cli.NOTHING, _ran(again)


@pytest.mark.parametrize('change', STATE_ONLY)
def test_the_bare_preview_still_exits_0_on_a_change_no_step_carries(launched: Engine, change: str) -> None:
    """The defect `stack-plan` and the operator driver answer: the preview's own exit counts steps alone."""
    previewed = launched.pulumi('preview', '--stack', STACK, '--expect-no-changes', change=change)

    assert previewed.returncode == 0, (
        f'the pinned `pulumi preview --expect-no-changes` now refuses {change!r} (exit {previewed.returncode}): '
        'read the removal condition in the docstring of kluster.lib.state_only. A release that refuses '
        'every change of STATE_ONLY is the one that removes the layer; one that refuses some of them leaves '
        'the command answering for the rest, and the tripwire lists only those.'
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


def test_a_plan_that_rewrites_a_secret_prints_no_secret(launched: Engine) -> None:
    """A component output turned secret is a line of the plan, beside a secret input and a secret stack output."""
    planned = launched.stack_plan('component output made secret')

    assert planned.returncode == cli.STATE_ONLY, _ran(planned)
    for secret in (SECRET_INPUT, SECRET_OUTPUT, SECRET_COMPONENT_OUTPUT):
        assert secret not in _ran(planned)


#: A provider plugin that holds nothing: every call answers with what it was
#: given. The version a resource names in its options is its default
#: provider's, so the program moves that version with no plugin of another.
PLUGIN = """\
from pulumi.provider.experimental.provider import (
    CheckResponse,
    ConfigureResponse,
    CreateResponse,
    DiffResponse,
    Provider,
)
from pulumi.provider.experimental.server import main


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
        return DiffResponse(changes=False)

    async def create(self, request):
        return CreateResponse(resource_id='stand-in', properties=request.properties)


main('stand', '1.0.0', Stand())
"""

#: A program whose `box` is replaced when its `PROBE_GENERATION` moves, the
#: old one deleted after the new one is created or, under `PROBE_DELETE_FIRST`,
#: before. The provider refuses the call `PROBE_REFUSES` names, which cuts the
#: replacement there. A refresh reads each resource as the state holds it,
#: but for the fields `PROBE_READS` gives. Under `PROBE_CHANGE=no resource` the
#: program drops the box and a resource it read, protects another and moves its
#: package's version; under `protect` it does the protecting alone.
LEAVING = """\
import json
import os

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, ReadResult, Resource, ResourceProvider

CHANGED = os.environ.get('PROBE_CHANGE') == 'no resource'


class Provider(ResourceProvider):
    def create(self, props):
        if os.environ.get('PROBE_REFUSES') == 'create':
            raise Exception('the create does not go through')
        return CreateResult(id_=props['generation'], outs=dict(props))

    def diff(self, _id, olds, news):
        moved = ['generation'] if olds.get('generation') != news.get('generation') else []
        first = 'PROBE_DELETE_FIRST' in os.environ
        return DiffResult(changes=bool(moved), replaces=moved, delete_before_replace=first)

    def read(self, id_, props):
        return ReadResult(id_, dict(props) | json.loads(os.environ.get('PROBE_READS', '{}')))

    def delete(self, _id, _props):
        if os.environ.get('PROBE_REFUSES') == 'delete':
            raise Exception('the delete does not go through')


class Stand(Resource):
    def __init__(self, name, generation, opts=None):
        super().__init__(Provider(), name, {'generation': generation}, opts)


class Packaged(pulumi.CustomResource):
    def __init__(self, name, opts):
        super().__init__('stand:index:Packaged', name, {'value': 'as it was'}, opts)


if not CHANGED:
    Stand('box', os.environ.get('PROBE_GENERATION', 'first'))
    Stand('read', 'first', pulumi.ResourceOptions(id='first'))
protected = CHANGED or os.environ.get('PROBE_CHANGE') == 'protect'
Packaged('packaged', pulumi.ResourceOptions(protect=protected, version='1.1.0' if CHANGED else '1.0.0'))
"""


def _cut(tmp_path: Path, refuses: str, environment: dict[str, str]) -> Engine:
    """A stack of `LEAVING` whose box is replaced under `environment`, cut where its provider refuses `refuses`."""
    scratch = scratch_project(tmp_path, LEAVING, providers={'stand': PLUGIN})
    engine = Engine(project=scratch.directory, env=scratch.env)
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    engine.up()
    replaced = {'PROBE_GENERATION': 'second'} | environment
    cut = replace(engine, env=engine.env | replaced | {'PROBE_REFUSES': refuses})
    applied = cut.pulumi('up', '--yes', '--skip-preview', '--stack', STACK)
    assert applied.returncode != 0, _ran(applied)
    return replace(engine, env=engine.env | replaced)


def test_a_replaced_resources_left_over_old_copy_is_a_step_until_an_up_deletes_it(tmp_path: Path) -> None:
    """The preview's own exit does not count that delete, and the plan it saves allows it."""
    engine = _cut(tmp_path, 'delete', {})
    saved = tmp_path / 'plan.json'

    bare = engine.pulumi('preview', '--stack', STACK, '--expect-no-changes', '--save-plan', str(saved))
    planned = engine.stack_plan()
    guarded = engine.stack_plan(saved=saved)

    assert bare.returncode == 0, _ran(bare)
    assert planned.returncode == cli.STEP, _ran(planned)
    # The old copy shares its URN with the new one, and its id tells it apart.
    assert '[id=first]' in planned.stdout.partition('delete-replaced')[2], _ran(planned)
    assert guarded.returncode == cli.STEP, _ran(guarded)

    engine.up()
    again = engine.stack_plan()

    assert again.returncode == cli.NOTHING, _ran(again)


@pytest.mark.parametrize('program', [(), ('--run-program',)], ids=['refresh', 'refresh by the program'])
def test_a_refreshed_plan_is_refused_for_an_old_copy_or_a_hand_edit_and_for_nothing_less(
    tmp_path: Path, program: tuple[str, ...]
) -> None:
    """An output the provider alone moved is no step, nor is a rewrite of state: neither is a finding every day."""
    engine = _cut(tmp_path, 'delete', {})
    saved = tmp_path / 'plan.json'

    def refreshed(engine: Engine, change: str = '') -> sp.CompletedProcess[str]:
        return engine.stack_plan(change, '--refresh', *program, saved=saved)

    def reading(**fields: str) -> Engine:
        return replace(engine, env=engine.env | {'PROBE_READS': json.dumps(fields)})

    left = refreshed(engine)
    assert left.returncode == cli.STEP, _ran(left)
    assert '[id=first]' in left.stdout.partition('delete-replaced')[2], _ran(left)

    engine.up()
    moved = refreshed(reading(observed='by the provider'))
    rewritten = refreshed(engine, 'protect')
    edited = refreshed(reading(generation='by hand'))

    assert moved.returncode == cli.HELD, _ran(moved)
    assert rewritten.returncode == cli.HELD, _ran(rewritten)
    assert edited.returncode == cli.STEP, _ran(edited)


def test_a_state_only_plan_of_every_kind_is_let_through_and_lands(tmp_path: Path) -> None:
    """The plan holds each operation but `same` that changes no resource, short of a read resource's old copy's.

    An `up` held to it writes the state, after which nothing is left to write.
    """
    engine = _cut(tmp_path, 'create', {'PROBE_DELETE_FIRST': 'true'})
    saved = tmp_path / 'plan.json'
    change = 'no resource'

    planned = engine.stack_plan(change)
    guarded = engine.stack_plan(change, saved=saved)

    assert planned.returncode == cli.STATE_ONLY, _ran(planned)
    assert guarded.returncode == cli.HELD, _ran(guarded)
    allowed = {
        step for resource in json.loads(saved.read_text())['resourcePlans'].values() for step in resource['steps']
    }
    assert allowed == {'same', 'create', 'delete', 'discard', 'remove-pending-replace'}

    applied = engine.pulumi('up', '--yes', '--stack', STACK, '--plan', str(saved), change=change)
    again = engine.stack_plan(change)

    assert applied.returncode == 0, _ran(applied)
    assert again.returncode == cli.NOTHING, _ran(again)


#: A provider plugin that says which properties of a resource differ, each by
#: its path, down to the key of a map that is no secret. It replaces a resource
#: whose `generation` moves.
SAYING = """\
from pulumi.provider.experimental.property_value import PropertyValueType
from pulumi.provider.experimental.provider import (
    CheckResponse,
    ConfigureResponse,
    CreateResponse,
    DiffResponse,
    PropertyDiff,
    PropertyDiffKind,
    Provider,
)
from pulumi.provider.experimental.server import main


def differing(old, new, at=''):
    found = {}
    for key in {*old, *new}:
        path = f'{at}["{key}"]'
        before, after = old.get(key), new.get(key)
        if before is None:
            found[path] = PropertyDiffKind.ADD
        elif after is None:
            found[path] = PropertyDiffKind.DELETE
        elif not before.is_secret and before.type == after.type == PropertyValueType.MAP:
            found |= differing(before.value, after.value, path)
        elif before != after:
            found[path] = PropertyDiffKind.UPDATE
    return found


class Saying(Provider):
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
        found = differing(request.old_state, request.new_inputs)
        return DiffResponse(
            changes=bool(found),
            replaces=['generation'] if '["generation"]' in found else [],
            detailed_diff={path: PropertyDiff(kind, False) for path, kind in found.items()},
        )

    async def create(self, request):
        return CreateResponse(resource_id='stand-in', properties=request.properties)


main('saying', '1.0.0', Saying())
"""

#: What every secret of `CHANGING` holds, ahead of its own place in the program.
UNREADABLE = 'nobody-may-read'

#: A program that creates, updates, replaces and deletes once `PROBE_CHANGE` is
#: set, under a dynamic provider, which does not say what differs, and under `SAYING`.
#: Its secrets are at the top of the inputs, inside a map and a list, around a
#: map, unknown, and in the stack's outputs.
CHANGING = f"""\
import os

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider

CHANGED = bool(os.environ.get('PROBE_CHANGE'))
MOVED = 'changed' if CHANGED else 'as it was'


def secret(place):
    return pulumi.Output.secret(f'{UNREADABLE}-{{place}}-{{MOVED}}')


class Silent(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))

    def diff(self, _id, olds, news):
        moved = [key for key in {{*olds, *news}} if not key.startswith('__') and olds.get(key) != news.get(key)]
        return DiffResult(changes=bool(moved), replaces=[key for key in moved if key == 'generation'])


class Dynamic(Resource):
    def __init__(self, name, props, opts=None):
        super().__init__(Silent(), name, props, opts)


class Packaged(pulumi.CustomResource):
    def __init__(self, name, props, opts=None):
        super().__init__('saying:index:Packaged', name, props, opts)


def shapes():
    return {{
        'plain': MOVED,
        'kept': 'as it was',
        'text': '\\n'.join(['one', 'two', 'three', 'four', MOVED]),
        'number': 2 if CHANGED else 1.5,
        'token': secret('top'),
        'map': {{'token': secret('map'), 'beside': MOVED, 'a.dotted/key': {{'token': secret('deep'), 'on': CHANGED}}}},
        'list': [secret('list'), MOVED, {{'on': CHANGED}}],
        'whole': pulumi.Output.secret({{'token': f'{UNREADABLE}-whole-{{MOVED}}', 'on': CHANGED}}),
        'added' if CHANGED else 'dropped': {{'token': secret('one side'), 'beside': 'x'}},
    }}


for kind in (Dynamic, Packaged):
    name = kind.__name__.lower()
    kind(f'{{name}}-updated', shapes())
    kind(f'{{name}}-replaced', shapes() | {{'generation': MOVED}})
    kind(f'{{name}}-secret-alone', {{'token': secret('alone')}})
    # A package that moves to another version brings a default provider of its own, which a preview does not show.
    version = '1.1.0' if CHANGED and kind is Packaged else None
    kind(f'{{name}}-protected', {{'kept': 'as it was'}}, pulumi.ResourceOptions(protect=CHANGED, version=version))
    later = kind(f'{{name}}-created', shapes()).id if CHANGED else 'known'
    if not CHANGED:
        kind(f'{{name}}-deleted', shapes())
    kind(f'{{name}}-unknown', {{'of': later, 'map': {{'of': later}}, 'token': pulumi.Output.secret(later)}})

pulumi.log.warn('what the program says')
pulumi.export('plain', MOVED)
pulumi.export('token', secret('output'))
pulumi.export('map', {{'token': secret('output map'), 'list': [secret('output list'), CHANGED], 'beside': MOVED}})
pulumi.export('later', later)
"""

#: Where a part of a printed diff starts: a step, the stack's outputs, or the
#: counts. A step's line names its operation.
PART = re.compile(r'^(?: .*: \(([a-z-]+)\)(?: \S+)?| *--outputs:--|Resources:)$', re.MULTILINE)


def _parts(printed: str) -> list[str]:
    """The parts of a printed diff, without the line that opens it, sorted: the engine plans the steps in no fixed order."""
    starts = [found.start() for found in PART.finditer(printed)]
    return sorted(printed[start:end].rstrip() for start, end in pairwise([*starts, None]))


def test_the_diff_printed_from_the_event_log_is_the_native_one_and_holds_no_secret(tmp_path: Path) -> None:
    scratch = scratch_project(tmp_path, CHANGING, providers={'saying': SAYING})
    engine = Engine(project=scratch.directory, env=scratch.env)
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    engine.up()

    planned = engine.stack_plan('changed')
    native = engine.pulumi(
        *('preview', '--stack', STACK, '--diff', '--show-replacement-steps', '--show-full-output'), change='changed'
    )

    assert planned.returncode == cli.STEP, _ran(planned)
    assert native.returncode == 0, _ran(native)
    # The line that opens what a preview prints: this diff is of no second one.
    assert 'Previewing' not in planned.stdout, _ran(planned)
    # The program makes each of these steps, or the comparison below holds less than it says.
    operations = {found[1] for found in PART.finditer(native.stdout) if found[1] is not None}
    assert operations == {'same', 'create', 'update', 'delete', 'replace', 'create-replacement', 'delete-replaced'}
    assert _parts(planned.stdout) == _parts(native.stdout)
    assert 'what the program says' in planned.stderr
    assert UNREADABLE not in _ran(planned)


def _without_the_stacks_outputs(lines: list[str]) -> list[str]:
    """The log without the event of the stack's outputs. It has another such event, from the stack's registration."""
    ends = [
        line
        for line in lines
        if (ended := json.loads(line).get(pulumi_engine.STEP_OUTPUTS)) is not None
        and ended['metadata']['type'] == pulumi_engine.STACK_TYPE
    ]
    assert len(ends) == 2, ends
    return [line for line in lines if line != ends[1]]


def _with_a_value_of_a_later_release(lines: list[str]) -> list[str]:
    """The log with a property of a kind the CLI does not know: it drops every property beside it, and exits 0."""
    unknown = json.dumps({pulumi_engine.SIGNATURE_KEY: 'a kind of a later release'})
    damaged = [line.replace('"as it was"', unknown) for line in lines]
    assert damaged != lines
    return damaged


@pytest.mark.parametrize('damaged', [_without_the_stacks_outputs, _with_a_value_of_a_later_release])
def test_an_event_log_a_property_would_be_missing_from_is_refused(
    launched: Engine, tmp_path: Path, damaged: Callable[[list[str]], list[str]]
) -> None:
    engine = replace(launched, env=launched.env | state_only.ENVIRONMENT)
    events = tmp_path / 'events.jsonl'
    previewed = engine.pulumi(*state_only.arguments(events), '--stack', STACK, change='input')
    assert previewed.returncode == state_only.REFUSED, _ran(previewed)
    replay.show(STACK, previewed.stdout, events, env=engine.env, cwd=engine.project)

    lines = damaged(events.read_text().splitlines(keepends=True))
    log = tmp_path / 'damaged' / 'events.jsonl'
    log.parent.mkdir()
    _ = log.write_text(''.join(lines))

    with pytest.raises(Refused):
        replay.show(STACK, previewed.stdout, log, env=engine.env, cwd=engine.project)


#: A program that exports the identifier of each of its resources. Under
#: `PROBE_CHANGE=kept` it updates one and makes another that it does not export,
#: and under `moved` it replaces one and exports a new one beside that.
PUBLISHING = """\
import os

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider

CHANGE = os.environ.get('PROBE_CHANGE', '')


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='given', outs=dict(props))

    def diff(self, _id, olds, news):
        moved = [key for key in ('value', 'generation') if olds.get(key) != news.get(key)]
        return DiffResult(changes=bool(moved), replaces=[key for key in moved if key == 'generation'])


class Stand(Resource):
    def __init__(self, name, value='as it was', generation='first'):
        super().__init__(Provider(), name, {'value': value, 'generation': generation})


pulumi.export('updated', Stand('updated', value=CHANGE).id)
pulumi.export('replaced', {'id': Stand('replaced', generation='second' if CHANGE == 'moved' else 'first').id})
if CHANGE == 'kept':
    Stand('beside')
if CHANGE == 'moved':
    pulumi.export('new', Stand('new').id)
"""


def test_a_plan_keeps_the_outputs_unless_it_replaces_or_adds_a_resource_they_name(tmp_path: Path) -> None:
    scratch = scratch_project(tmp_path, PUBLISHING)
    said = tmp_path / 'said'
    engine = Engine(project=scratch.directory, env=scratch.env | {'GITHUB_OUTPUT': str(said)})
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    engine.up()

    kept = engine.stack_plan('kept')

    assert kept.returncode == cli.STEP, _ran(kept)
    assert said.read_text() == 'outputs=kept\n', _ran(kept)

    said.unlink()
    moved = engine.stack_plan('moved')

    assert moved.returncode == cli.STEP, _ran(moved)
    assert not said.exists(), said.read_text()
    assert 'unknown: new, replaced\n' in moved.stderr


#: A program whose one resource's provider, asked to diff it while
#: `PROBE_WAITING` names a file, writes that file and never answers: a
#: preview of it waits on a provider call that does not return, the run a
#: single SIGINT or SIGTERM cancels without ending.
WAITING = """\
import os
import pathlib
import time

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))

    def diff(self, _id, olds, news):
        if waiting := os.environ.get('PROBE_WAITING'):
            pathlib.Path(waiting).write_text('waiting')
            while True:
                time.sleep(60)
        return DiffResult(changes=False)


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
    scratch = scratch_project(tmp_path, WAITING)
    engine = Engine(project=scratch.directory, env=scratch.env)
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    engine.up()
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
