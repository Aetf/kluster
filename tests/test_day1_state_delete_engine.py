"""Steps 1 and 2 of operations.md §3.5 over the pinned `pulumi` and the `physical` program's own graph.

Step 1 takes the day-1 chain out of `physical`'s state with one `pulumi
state delete`, and what stands in front of the loss rests on what that
command does: it takes every URN it is given or none, runs no program and
calls no provider, and refuses where a resource it is not given depends on
one it is. Each step records ahead what its command leaves, and holds the
state to it, so what the CLI writes has to be what the step said.

**The state is made from what the program registers.** The program runs under
the mock monitor (`physical_installation`), and each registration becomes a
resource of a checkpoint with the URN the engine gives it, its parent, its
dependencies, the resources it is deleted or replaced with, its provider, its
protection and its hooks. So the graph the command judges is the program's: a
declaration outside the chain that comes to depend on it fails here, in the
refusal that would meet the drill.

The steps themselves are what runs, as `drill rebuild` runs them, over a `file://`
backend and a `PULUMI_HOME` of the case's own (`scratch_projects`), a copy of
one import of that state. Only
`pulumi` is real: every other command the run starts answers with success.
The project's program writes a file if anything runs it.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
import pytest_asyncio
import yaml
from engine_urns import PROJECT, engine_urns
from mock_monitor import declaring
from physical_installation import install
from scratch_projects import PASSPHRASE, ScratchProject, copied, scratch_project

from kluster.scripts.drill import cli, readings, record, scope, steps, tools
from kluster.scripts.drill.record import Verdict
from kluster.scripts.drill.tools import Completed, Mode
from kluster.stacks import physical

#: How long one case may take: its project's set-up and every command it runs.
#: Twice `COMMAND_TIMEOUT`, so a stalled command fails naming itself first; a
#: stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one command may take before the case fails naming it: a stop-loss,
#: many times a command as measured, below the case bound.
COMMAND_TIMEOUT = 120

pytestmark = [
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

#: When step 0 of the rebuild is recorded as passed: any date, which nothing compares.
PASSED_AT = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

#: What the project's program writes, for a case to read that nothing ran it.
RAN = 'the-program-ran'
PROGRAM = f"""\
import pathlib

pathlib.Path({RAN!r}).touch()
"""

#: The provider the engine registers for a dynamic resource, which names none itself.
DYNAMIC = f'urn:pulumi:{steps.PHYSICAL}::{PROJECT}::pulumi:providers:pulumi-python::default'

#: A secret as an export under `--show-secrets` prints it, which an import encrypts.
SECRET = {'4dabf18193072939515e22adb298388d': '1b47061264138c4ac30d75fd1eb44270', 'plaintext': '"a secret"'}

#: When every resource was made, which an edit of the state leaves as it is.
MADE = '2026-09-01T08:00:00.123456789Z'

type Resource = dict[str, Any]


def _identifier(name: str) -> str:
    return f'{name}-id'


def _checkpoint(registrations: Mapping[str, Any]) -> list[Resource]:
    """Every registration as the resource a checkpoint holds of it, in the order they were made."""
    urns = engine_urns(registrations)

    def provider(request: Any) -> dict[str, str]:
        if not request.custom or request.type.startswith('pulumi:providers:'):
            return {}
        if not request.provider:
            return {'provider': f'{DYNAMIC}::{_identifier("default")}'}
        declared = request.provider.rpartition('::')[0]
        return {'provider': f'{urns[declared]}::{_identifier(registrations[declared].name)}'}

    made: list[Resource] = [
        {'urn': DYNAMIC, 'custom': True, 'type': 'pulumi:providers:pulumi-python', 'id': _identifier('default')}
    ]
    for urn, request in registrations.items():
        resource: Resource = {'urn': urns[urn], 'custom': request.custom, 'type': request.type, **provider(request)}
        if request.custom:
            resource |= {
                'id': _identifier(request.name),
                'outputs': {'name': request.name, 'secret': SECRET},
                'created': MADE,
                'modified': MADE,
            }
        if request.parent:
            resource['parent'] = urns[request.parent]
        if request.dependencies:
            resource['dependencies'] = [urns[each] for each in request.dependencies]
        if inputs := {key: [urns[each] for each in held.urns] for key, held in request.propertyDependencies.items()}:
            resource['propertyDependencies'] = inputs
        if request.deletedWith:
            resource['deletedWith'] = urns[request.deletedWith]
        if request.replace_with:
            resource['replaceWith'] = [urns[each] for each in request.replace_with]
        if request.protect:
            resource['protect'] = True
        if request.hooks.before_delete:
            resource['resourceHooks'] = {'BEFORE_DELETE': list(request.hooks.before_delete)}
        made.append(resource)
    return made


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared(tmp_path_factory: pytest.TempPathFactory) -> list[Resource]:
    """What the `physical` program registers, as a checkpoint's resources."""
    with pytest.MonkeyPatch.context() as patch:
        recorded = await install(patch, tmp_path_factory.mktemp('checkout'))
        async with declaring():
            await physical.main()
    return _checkpoint(recorded.registrations)


@dataclass
class Estate:
    """A checkout whose `pulumi` is the pinned one over a backend of its own, and the drill run from it."""

    checkout: Path
    env: dict[str, str]
    #: How the drill's `pulumi state` runs, where a case has it end another way than the command does.
    edit: Callable[[Callable[[], Completed]], Completed] = field(default=lambda real: real())
    edits: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])
    said: list[str] = field(default_factory=list[str])
    #: What the operator answers every question.
    answer: str = ''

    def pulumi(self, *args: str) -> Completed:
        ran = process_sessions.run(
            ['pulumi', *args], cwd=self.checkout, env=self.env, text=True, timeout=COMMAND_TIMEOUT
        )
        return Completed(args, ran.returncode, ran.stdout, ran.stderr)

    def state(self) -> list[Resource]:
        """Every resource of the state, its secrets readable, since each write of the state encrypts them anew."""
        exported = self.pulumi('stack', 'export', '--show-secrets', '--stack', steps.PHYSICAL)
        assert exported.ok, exported.err
        return cast('list[Resource]', json.loads(exported.out)['deployment']['resources'])

    def stored(self) -> bytes:
        """The state as the backend's file holds it, which a command that takes nothing leaves byte for byte."""
        (held,) = (self.checkout.parent / 'state' / '.pulumi' / 'stacks').rglob(f'{steps.PHYSICAL}.json')
        return held.read_bytes()

    def opened_over(self, resources: Sequence[Resource]) -> None:
        """The stack's state replaced by `resources`, and step 0 of a rebuild passed over it."""
        imported = self.checkout / 'imported.json'
        # The stack's own passphrase provider, which encrypts the secrets of an import.
        own = yaml.safe_load((self.checkout / f'Pulumi.{steps.PHYSICAL}.yaml').read_text())['encryptionsalt']
        deployment = {
            'secrets_providers': {'type': 'passphrase', 'state': {'salt': own}},
            'resources': list(resources),
        }
        _ = imported.write_text(json.dumps({'version': 3, 'deployment': deployment}))
        done = self.pulumi('stack', 'import', '--file', str(imported), '--stack', steps.PHYSICAL)
        assert done.ok, done.err
        export = self.pulumi('stack', 'export', '--show-secrets', '--stack', steps.PHYSICAL)
        kept = self.record()
        for kind, reading in (
            (readings.PROTECTED, readings.protected(export)),
            (readings.OUTSIDE, readings.outside(export, scope.SCOPE)),
        ):
            kept.keep_baseline(kind.name, kind.keep(cast('Any', reading)))
        kept.started('0', PASSED_AT)
        kept.ended('0', Verdict.PASS, PASSED_AT)

    def __call__(
        self, argv: Sequence[str], *, env: Mapping[str, str], cwd: Path, mode: Mode, stdin: str | None = None
    ) -> Completed:
        del cwd, mode, stdin
        # A preview runs the program, and this project's declares nothing.
        if argv[0] != 'pulumi' or argv[1] == 'preview':
            return Completed(tuple(argv), 0)
        assert env['PULUMI_BACKEND_URL'] == self.env['PULUMI_BACKEND_URL']
        if argv[1] != 'state':
            return self.pulumi(*argv[1:])
        self.edits.append(tuple(argv))
        return self.edit(lambda: self.pulumi(*argv[1:]))

    def step(self, key: str) -> int:
        return cli.rebuild(
            self.checkout,
            key,
            base=self.env,
            helm=self.checkout / 'helm',
            ask=lambda _: self.answer,
            say=self.said.append,
            exec=self,
            physical=lambda: PASSPHRASE,
            require_main=lambda _: None,
            sitting=steps.Sitting(background=lambda *_, **__: cast('tools.Background', _Recorder())),
        )

    def record(self) -> record.Record:
        return record.Record.open(self.checkout / record.DIRECTORY)


class _Recorder:
    """The peak recorder the drill runs beside its steps, which runs until it is stopped."""

    def ended(self) -> str | None:
        return None

    def identity(self) -> tuple[int, str] | None:
        return None

    def stop(self) -> None:
        return None


@pytest.fixture(scope='module')
def opened(tmp_path_factory: pytest.TempPathFactory, declared: list[Resource]) -> tuple[ScratchProject, str]:
    """`physical` as the program declares it, with step 0 of a rebuild passed, and its state as JSON."""
    scratch = scratch_project(tmp_path_factory.mktemp('opened'), PROGRAM, name=PROJECT)
    estate = Estate(scratch.directory, scratch.env)
    initialized = estate.pulumi('stack', 'init', steps.PHYSICAL)
    assert initialized.ok, initialized.err
    estate.opened_over(declared)
    return scratch, json.dumps(estate.state())


@pytest.fixture
def estate(tmp_path: Path, opened: tuple[ScratchProject, str]) -> Estate:
    """The case's own copy of `opened`."""
    scratch = copied(opened[0], tmp_path)
    return Estate(scratch.directory, scratch.env)


@pytest.fixture
def before(opened: tuple[ScratchProject, str]) -> list[Resource]:
    """Every resource of the state `estate` starts from, its secrets readable."""
    return json.loads(opened[1])


def _chain(resources: Sequence[Resource]) -> list[str]:
    return scope.DAY1.of([each['urn'] for each in resources])


@pytest.mark.parametrize('case', ['a seventh depends on one', 'one is protected', 'one is gone by then'])
def test_a_delete_that_cannot_take_the_six_takes_none(estate: Estate, before: list[Resource], case: str) -> None:
    chain = _chain(before)
    match case:
        case 'a seventh depends on one':
            seventh = {'urn': f'{DYNAMIC.rpartition("::")[0]}::seventh', 'custom': True, 'id': 'seventh-id'}
            estate.opened_over(
                [*before, seventh | {'type': 'pulumi:providers:pulumi-python', 'dependencies': [chain[0]]}]
            )
        case 'one is protected':
            estate.opened_over([each | {'protect': True} if each['urn'] == chain[-1] else each for each in before])
        case _:
            pass
    found: list[bytes] = []

    def delete(real: Callable[[], Completed]) -> Completed:
        if case == 'one is gone by then':
            # The one no other depends on, taken by somebody else once the drill has listed the six.
            (last,) = [urn for urn in chain if ':Kubeconfig::' in urn]
            assert estate.pulumi('state', 'delete', last, '--yes', '--stack', steps.PHYSICAL).ok
        found.append(estate.stored())
        return real()

    estate.edit = delete

    assert estate.step('1') == cli.STOPPED

    assert len(estate.edits) == 1
    assert [estate.stored()] == found


def test_the_chain_leaves_the_state_the_program_declares_and_nothing_else_does(
    estate: Estate, before: list[Resource]
) -> None:
    """Steps 1 and 2, each going on from a stop behind its command.

    The drill ends once the command has made its edit, ahead of its reading of
    the state that left, and the step run again passes over it.
    """
    chain, disks = _chain(before), scope.DISKS.of([each['urn'] for each in before])

    def ended(real: Callable[[], Completed]) -> Completed:
        assert real().ok
        raise KeyboardInterrupt

    for step in ('1', '2'):
        estate.edit = ended
        assert estate.step(step) == cli.STOPPED
        estate.edit = lambda real: real()
        assert estate.step(step) == cli.DONE, estate.said

    assert estate.state() == [
        {key: value for key, value in each.items() if key != 'protect'} if each['urn'] in disks else each
        for each in before
        if each['urn'] not in chain
    ]
    assert len(chain) == scope.DAY1.count
    # The hook whose delete the engine refuses to run without the program, and the program that did not run.
    assert [each['urn'] for each in before if each.get('resourceHooks')] == [
        each['urn'] for each in before if each['urn'].endswith(f'::{scope.WORKER_DISK}')
    ]
    assert not (estate.checkout / RAN).exists()


def test_a_stand_down_puts_the_chain_back_as_it_was(estate: Estate, before: list[Resource]) -> None:
    def failed(real: Callable[[], Completed]) -> Completed:
        done = real()
        assert done.ok
        return Completed(done.argv, 255, done.out, 'error: the backend did not answer')

    estate.edit, estate.answer = failed, steps.STAND_DOWN

    assert estate.step('1') == cli.STOPPED

    assert estate.state() == before
