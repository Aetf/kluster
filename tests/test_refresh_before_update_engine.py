"""`refresh-before-update` against the pinned `pulumi`: what the `up` after it hands a provider's update.

The command stands in for the engine's own refresh before an update, for a
resource type whose provider builds its update from a value it reads from
the stack's state (`kluster.scripts.refresh_before_update`). What that detour
leans on is the engine's, and no mock shows it: that a targeted, written
refresh records the provider's answer for the resources it selects, and
reads no other custom resource and writes none of their inputs or outputs,
even under a program that changes one; that the `up` after it hands the
provider's `update` the state the refresh wrote; and that a selected resource the program no
longer declares stays in the state through a refresh that runs the program.

The program registers two resources, served by a stand-in provider plugin of
the case's own named after the census entry's package (framework/testing.md
§8): `set`, of the census entry's type, created with an empty `backends`
output, and `other`, of a type outside the census, whose one input the case
may change. The plugin's `read`
answers `set`'s `backends` with what the case says the provider holds now,
and `other` with a value of its own, so a refresh of either changes its
state; and its `update` logs the `backends` the engine handed it from state.
Every method that acts appends a line to a log, which is how the case knows
what reached the provider.

The command runs as `main` of its module, in a process of its own started in
the project, with the release of the lock answered with success: a case's
backend is a directory, where `pulumi` deletes its own lock. Every command
leads a POSIX session of its own that ends with it (`process_sessions`).
"""

from __future__ import annotations

import json
import shutil
import subprocess as sp
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import process_sessions
import pytest
from scratch_projects import ScratchProject, copied, scratch_project

from kluster.scripts import refresh_before_update

#: How long one case may take: its project's set-up and every command it runs
#: against the engine. On 24 cores at a load average of about 16, under the
#: suite's four workers, the slowest case took 3 s, its module's state
#: included. Twice `COMMAND_TIMEOUT`, so a stalled command fails
#: naming itself before this fires; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one command may take before the case fails naming it: a
#: stop-loss, many times the whole case as measured, and below the case bound.
COMMAND_TIMEOUT = 120

pytestmark = [
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

STACK = 'scratch'

#: A census entry's type, which `set` is registered under, and the package
#: the stand-in plugin serves.
SELECTED = refresh_before_update.CENSUS[0].token
PACKAGE = SELECTED.split(':')[0]
#: A type of the same package outside the census.
UNSELECTED = f'{PACKAGE}:index/standIn:StandIn'

#: What the provider holds for `set`'s `backends` once something beside the
#: stack has changed them.
HELD = 'node-a,node-b,node-c'

PROVIDER = """\
import os
import pathlib
import sys

from pulumi.provider.experimental.property_value import PropertyValue
from pulumi.provider.experimental.provider import (
    CheckResponse,
    ConfigureResponse,
    CreateResponse,
    DiffResponse,
    Provider,
    ReadResponse,
    UpdateResponse,
)
from pulumi.provider.experimental.server import main

LOG = pathlib.Path(os.environ['PROBE_LOG'])
SELECTED = {selected!r}


def log(line):
    with LOG.open('a') as handle:
        handle.write(line + '\\n')


def name(urn):
    return urn.split('::')[3]


def kind(urn):
    return urn.split('::')[2].split('$')[-1]


def value(properties, key):
    return properties.get(key, PropertyValue(None)).value


class StandIn(Provider):
    async def configure(self, request):
        return ConfigureResponse(accept_secrets=True, supports_preview=False, accept_outputs=True, accept_resources=True)

    async def check(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff(self, request):
        changed = value(request.new_inputs, 'policy') != value(request.old_state, 'policy')
        return DiffResponse(changes=changed, diffs=['policy'] if changed else [])

    async def create(self, request):
        log(f'create {{name(request.urn)}}')
        props = dict(request.properties)
        if kind(request.urn) == SELECTED:
            props['backends'] = PropertyValue('')
        else:
            props['seen'] = PropertyValue('created')
        return CreateResponse(resource_id=name(request.urn), properties=props)

    async def read(self, request):
        log(f'read {{name(request.urn)}}')
        props = dict(request.properties)
        if kind(request.urn) == SELECTED:
            props['backends'] = PropertyValue(os.environ.get('PROBE_HELD', ''))
        else:
            props['seen'] = PropertyValue('read')
        return ReadResponse(resource_id=request.resource_id, properties=props, inputs=request.inputs)

    async def update(self, request):
        log(f'update {{name(request.urn)}} {{value(request.olds, "backends")}}')
        return UpdateResponse(properties=dict(request.olds) | dict(request.news))

    async def delete(self, request):
        log(f'delete {{name(request.urn)}}')


main(sys.argv[1:], '0.0.1', StandIn())
"""

#: `set` while `PROBE_DECLARE_SET` is not `false`, its one input `PROBE_POLICY`;
#: `other` always.
PROGRAM = """\
import os

import pulumi


class StandIn(pulumi.CustomResource):
    def __init__(self, token, name, props):
        super().__init__(token, name, props)


if os.environ.get('PROBE_DECLARE_SET') != 'false':
    StandIn({selected!r}, 'set', {{'policy': os.environ.get('PROBE_POLICY', 'first'), 'backends': None}})
StandIn({unselected!r}, 'other', {{'policy': os.environ.get('PROBE_OTHER_POLICY', 'fixed'), 'seen': None}})
"""

#: `refresh-before-update`, its release answered with success.
RELEASED = (
    'import sys; from kluster.scripts import refresh_before_update as command; '
    'command.stack_up.release = lambda stack, start, bundle: True; '
    'sys.exit(command.main(sys.argv[1:]))'
)

#: The step's options, as `deploy.yml` passes them.
OPTIONS = ('--run-program', '--yes', '--skip-preview')


@dataclass
class Engine:
    """One scratch project and its backend, and the commands a case runs against it."""

    project: Path
    env: dict[str, str]
    log_file: Path

    def run(self, argv: list[str], program: dict[str, str]) -> sp.CompletedProcess[str]:
        return process_sessions.run(argv, cwd=self.project, env=self.env | program, text=True, timeout=COMMAND_TIMEOUT)

    def pulumi(self, *args: str, program: dict[str, str] | None = None) -> sp.CompletedProcess[str]:
        return self.run(['pulumi', '--non-interactive', *args, '--stack', STACK], program or {})

    def command(self, program: dict[str, str]) -> sp.CompletedProcess[str]:
        return self.run([sys.executable, '-c', RELEASED, '--stack', STACK, *OPTIONS], program)

    def log(self) -> list[str]:
        return self.log_file.read_text().splitlines() if self.log_file.exists() else []

    def state(self) -> dict[str, tuple[object, object]]:
        """Every custom resource of the stack by the name its URN ends in, with the inputs and outputs state records.

        Those are what a provider's read answers. The rest of a record is the
        engine's, and a run of the program registers it again.
        """
        return {
            str(resource['urn']).rsplit('::', 1)[1]: (resource.get('inputs'), resource.get('outputs'))
            for resource in self._resources()
            if resource.get('custom')
        }

    def urns(self) -> list[str]:
        return [str(resource['urn']) for resource in self._resources()]

    def _resources(self) -> list[dict[str, object]]:
        exported = self.pulumi('stack', 'export')
        assert exported.returncode == 0, _ran(exported)
        return cast('list[dict[str, object]]', json.loads(exported.stdout)['deployment']['resources'])


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _engine(scratch: ScratchProject) -> Engine:
    log_file = scratch.directory.parent / 'engine.log'
    return Engine(project=scratch.directory, env=scratch.env | {'PROBE_LOG': str(log_file)}, log_file=log_file)


@pytest.fixture(scope='module')
def applied(tmp_path_factory: pytest.TempPathFactory) -> ScratchProject:
    """The program's stack after a first `up`."""
    assert UNSELECTED not in refresh_before_update.BY_TOKEN
    scratch = scratch_project(
        tmp_path_factory.mktemp('applied'),
        PROGRAM.format(selected=SELECTED, unselected=UNSELECTED),
        providers={PACKAGE: PROVIDER.format(selected=SELECTED)},
    )
    engine = _engine(scratch)
    # The backend in hand is the module's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.run(['pulumi', '--non-interactive', 'stack', 'ls', '--all', '--json'], {})
    assert listed.returncode == 0, _ran(listed)
    assert json.loads(listed.stdout) == []
    initialized = engine.run(['pulumi', '--non-interactive', 'stack', 'init', STACK], {})
    assert initialized.returncode == 0, _ran(initialized)
    first = engine.pulumi('up', '--yes', '--skip-preview')
    assert first.returncode == 0, _ran(first)
    return scratch


@pytest.fixture
def launched(tmp_path: Path, applied: ScratchProject) -> Engine:
    """The case's own copy of `applied`, the provider holding `HELD` for `set`, which the state does not record."""
    engine = _engine(copied(applied, tmp_path))
    engine.env['PROBE_HELD'] = HELD
    return engine


def test_the_up_after_the_command_hands_the_update_what_the_refresh_read(launched: Engine) -> None:
    """The set's update is sent from what the provider holds, and the other type keeps its inputs and outputs.

    `set` was created with no backends, so the state records none, and the
    provider now holds three. The command runs under a program that changes
    `other`'s input too, as the merge an apply runs for differs from the
    state. After the command, an `up` hands `set`'s `update` the provider's
    three; and `other`, whose read would change its state and whose declared
    input differs from it, is not read, keeps the inputs and outputs it had,
    and is updated by that `up`, which a record the refresh had rewritten to
    the declared input would plan nothing for.
    """
    engine = launched
    other = engine.state()['other']
    merged = {'PROBE_POLICY': 'second', 'PROBE_OTHER_POLICY': 'changed'}

    ran = engine.command(merged)

    assert ran.returncode == 0, _ran(ran)
    assert engine.state()['other'] == other
    assert 'read other' not in engine.log()

    before = len(engine.log())
    updated = engine.pulumi('up', '--yes', '--skip-preview', program=merged)

    assert updated.returncode == 0, _ran(updated)
    applied = engine.log()[before:]
    assert f'update set {HELD}' in applied, applied
    assert [line for line in applied if line.startswith('update other ')], applied


def test_a_state_with_no_resource_of_the_census_is_not_refreshed(launched: Engine) -> None:
    """A refresh with no target acts on the whole stack, so with nothing selected none runs, and the command passes."""
    engine = launched
    (selected,) = [urn for urn in engine.urns() if f'::{SELECTED}::' in urn]
    dropped = engine.pulumi('state', 'delete', selected, '--yes')
    assert dropped.returncode == 0, _ran(dropped)
    other = engine.state()['other']
    before = len(engine.log())

    ran = engine.command({'PROBE_DECLARE_SET': 'false'})

    assert ran.returncode == 0, _ran(ran)
    assert engine.log()[before:] == []
    assert engine.state()['other'] == other


def test_a_selected_resource_the_program_no_longer_declares_stays_in_the_state(launched: Engine) -> None:
    """A refresh that runs the program keeps a targeted resource the program dropped: its delete is the `up`'s to plan.

    A set whose port left the census is this case: the step runs ahead of
    the `up` that deletes it.
    """
    engine = launched

    ran = engine.command({'PROBE_DECLARE_SET': 'false'})

    assert ran.returncode == 0, _ran(ran)
    assert 'set' in engine.state()
