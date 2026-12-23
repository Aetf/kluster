"""The bring-up's targeted applies, with their targets read from the runbook, run by the pinned `pulumi`.

Two targeted runs, each made with the targets its runbook writes, and what
each leaves behind is something no mock can show.

Step 3 of the cutover window (docs/physical/gateway-cutover.md §4) is the
`physical` stack's first apply, restricted by `--target`. The overlay network
declares `import_`, and a targeted run imports such a resource whether or not
it is targeted, and only then holds it to every resource it depends on, its
parent among them (framework/pulumi.md §1.4). So the
window's targets name what that adoption depends on as well, and what the
window rests on is that its `up`, with exactly the runbook's targets, leaves a
checkpoint the next command can load and writes nothing to the network or to
a member.

Step 2 of the ceremony (docs/physical/gateway.md §2.5) creates the gateway's
member by a run targeting it alone, so that the member exists, and can be read
answering, before the run with no targets writes the routes that name it as
their next hop. What that step rests on is that a resource outside the targets
and already in state is stepped over with the outputs state holds: the member
takes the network's id from the adopted network, and the run creates the member
without updating the network, which the run with no targets then does. The
case reaches step 2's state as the runbook does, through step 5's first run,
which excludes the network and its dependents and writes nothing to it or to a
member.

Both cases run the CLI `mise.toml` pins
over a `file://` backend and a `PULUMI_HOME` of its own, against a program of
stand-ins that registers under the physical stack's own URNs -- project
`kluster-py`, stack `physical` -- so each runbook's targets are read from the
runbook and passed as they are:

-   `Gateway`: a component with stand-in device files two levels deep, as
    `components/gateway/` declares its children.
-   `Overlay`: the overlay's dependency shape (`components/overlay/`). A
    `zerotier` provider built as the component's sibling, one generated
    identity per CI member, the network adopted by id and protected, with its
    flow rules rendered over the identities' node addresses, one member per
    identity, and the gateway's member, on a node id the program spells out as
    an enrolled entry does.

The overlay's resources are served by a stand-in `zerotier` provider plugin of
the case's own, because the engine imports one of them: an import's `Read`
carries neither inputs nor state, so a dynamic provider has nothing to find
itself in (framework/testing.md §8). The plugin's `read` answers the import
the way Central would, and every method of it that acts appends a line to a
log, which is how the case knows what reached "Central". The project around
the program is `scratch_projects`', and every command leads a POSIX session of
its own that ends with it (`process_sessions`), so a `pulumi` stopped at its
bound takes its plugins with it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess as sp
from dataclasses import dataclass
from pathlib import Path

import process_sessions
import pytest
from scratch_projects import scratch_project

#: How long one case may take: its project's set-up and every command it runs
#: against the engine. On 24 cores at a load average of 10 the case took 7 s.
#: Twice `COMMAND_TIMEOUT`, so a stalled command fails naming itself before
#: this fires; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one `pulumi` command may take before the case fails naming it: a
#: stop-loss, many times the whole case as measured, and below the case bound.
COMMAND_TIMEOUT = 120

pytestmark = [
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

#: The cutover runbook, whose step 3 is the window's targeted `up`.
RUNBOOK = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway-cutover.md'

#: The ceremony, whose step 2 is the `up` targeting the gateway's member alone.
CEREMONY = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway.md'

#: The project and stack the runbook's URNs name.
PROJECT = 'kluster-py'
STACK = 'physical'

PROVIDER = """\
import hashlib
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
NETWORK = 'zerotier:index/network:Network'
IDENTITY = 'zerotier:index/identity:Identity'
#: What Central holds for the network before the stack's first run with no targets.
CENTRAL = {'name': 'adopted', 'flow_rules': 'accept;'}


def log(line):
    with LOG.open('a') as handle:
        handle.write(line + '\\n')


def kind(urn):
    return urn.split('::')[2].split('$')[-1]


def name(urn):
    return urn.split('::')[3]


class StandIn(Provider):
    async def configure(self, request):
        return ConfigureResponse(accept_secrets=True, supports_preview=False, accept_outputs=True, accept_resources=True)

    async def check(self, request):
        return CheckResponse(inputs=request.new_inputs)

    async def diff(self, request):
        changed = [key for key, value in request.new_inputs.items() if request.old_state.get(key) != value]
        return DiffResponse(changes=bool(changed), diffs=changed)

    async def create(self, request):
        log(f'create {kind(request.urn)} {name(request.urn)}')
        props = dict(request.properties)
        if kind(request.urn) == IDENTITY:
            # Minted locally, as `zerotier_identity` mints a key pair.
            node = hashlib.sha256(name(request.urn).encode()).hexdigest()[:10]
            props['identity_id'] = PropertyValue(node)
            props['private_key'] = PropertyValue(f'{node}:secret-half', is_secret=True)
            return CreateResponse(resource_id=node, properties=props)
        return CreateResponse(resource_id=name(request.urn), properties=props)

    async def read(self, request):
        log(f'read {kind(request.urn)} {request.resource_id}')
        if kind(request.urn) == NETWORK:
            inputs = {key: PropertyValue(value) for key, value in CENTRAL.items()}
            props = dict(inputs) | {'network_id': PropertyValue(request.resource_id)}
            return ReadResponse(resource_id=request.resource_id, properties=props, inputs=inputs)
        return ReadResponse(resource_id=request.resource_id, properties=request.properties, inputs=request.inputs)

    async def update(self, request):
        log(f'update {kind(request.urn)} {name(request.urn)}')
        network_id = request.olds.get('network_id', PropertyValue(None))
        return UpdateResponse(properties=dict(request.news) | {'network_id': network_id})

    async def delete(self, request):
        log(f'delete {kind(request.urn)} {name(request.urn)}')


main(sys.argv[1:], '0.0.1', StandIn())
"""

PROGRAM = """\
import os
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider

LOG = pathlib.Path(os.environ['PROBE_LOG'])
ROSTER = ('ci-physical', 'ci-dns')
#: The gateway's entry: a name and the node id its daemon minted.
GATEWAY = ('udm', 'feedc0de01')
NETWORK_ID = 'feedc0de00000001'


def log(line):
    with LOG.open('a') as handle:
        handle.write(line + '\\n')


class DeviceFileProvider(ResourceProvider):
    def create(self, props):
        log(f'create device-file {props["path"]}')
        return CreateResult(id_=props['path'], outs=dict(props))


class DeviceFile(Resource):
    def __init__(self, name, props, opts):
        super().__init__(DeviceFileProvider(), name, props, opts)


class Container(pulumi.ComponentResource):
    def __init__(self, name, opts):
        super().__init__('kluster:gateway:Container', name, None, opts)
        DeviceFile(f'{name}-nspawn', {'path': f'machines/{name}.nspawn'}, pulumi.ResourceOptions(parent=self))
        self.register_outputs({})


class Gateway(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('kluster:gateway:Gateway', name, None, None)
        DeviceFile(f'{name}-udm-boot', {'path': 'on_boot.d/udm-boot'}, pulumi.ResourceOptions(parent=self))
        Container(f'{name}-caddy', pulumi.ResourceOptions(parent=self))
        self.register_outputs({})


class Identity(pulumi.CustomResource):
    identity_id: pulumi.Output[str]
    private_key: pulumi.Output[str]

    def __init__(self, name, opts):
        super().__init__('zerotier:index/identity:Identity', name, {'identity_id': None, 'private_key': None}, opts)


class Network(pulumi.CustomResource):
    network_id: pulumi.Output[str]

    def __init__(self, name, flow_rules, opts):
        props = {'name': 'kluster', 'flow_rules': flow_rules, 'network_id': None}
        super().__init__('zerotier:index/network:Network', name, props, opts)


class Member(pulumi.CustomResource):
    def __init__(self, name, network_id, member_id, opts):
        props = {'network_id': network_id, 'member_id': member_id}
        super().__init__('zerotier:index/member:Member', name, props, opts)


class Overlay(pulumi.ComponentResource):
    def __init__(self, name):
        provider = pulumi.ProviderResource('zerotier', f'{name}-zerotier', {})
        super().__init__('kluster:overlay:Overlay', name, None, pulumi.ResourceOptions(providers=[provider]))
        child = pulumi.ResourceOptions(parent=self)
        self.identities = {member: Identity(f'{name}-identity-{member}', child) for member in ROSTER}
        rules = pulumi.Output.all(*(identity.identity_id for identity in self.identities.values())).apply(
            lambda ids: ' '.join(f'drop not chr ztsrc {node};' for node in ids)
        )
        self.network = Network(
            f'{name}-network',
            rules,
            pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(import_=NETWORK_ID, protect=True)),
        )
        for member, identity in self.identities.items():
            Member(f'{name}-member-{member}', self.network.network_id, identity.identity_id, child)
        gateway, node = GATEWAY
        Member(f'{name}-member-{gateway}', self.network.network_id, node, child)
        self.register_outputs({})


Gateway('kluster')
overlay = Overlay('kluster')
for member, identity in overlay.identities.items():
    pulumi.export(f'ci_identity_{member}', pulumi.Output.secret(identity.private_key))
"""

#: The types whose create, update or delete would be a write to Central the
#: window does not make: the network, which only step 5 converges, and a
#: member, which is an admission.
UNWRITTEN = ('zerotier:index/network:Network', 'zerotier:index/member:Member')

NETWORK = 'zerotier:index/network:Network'
MEMBER = 'zerotier:index/member:Member'

#: The members of the program's overlay, as it names them: one per CI identity,
#: and the gateway's.
CI_MEMBERS = ('kluster-member-ci-physical', 'kluster-member-ci-dns')
GATEWAY_MEMBER = 'kluster-member-udm'


def step_3_targets() -> list[str]:
    """The `-t` arguments of the runbook's one targeted `ci-stack physical up`, the window's step 3."""
    blocks = [
        block
        for block in (found.lstrip() for found in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL))
        if block.startswith('mise x uv -- uv run ci-stack physical up') and ' -t ' in block
    ]
    assert len(blocks) == 1, blocks
    return re.findall(r"-t '([^']*)'", blocks[0])


def step_5_first_form() -> list[str]:
    """The arguments of the runbook's step 5 `ci-stack physical up` that leaves out the overlay's network and members."""
    blocks = [
        block
        for block in (found.lstrip() for found in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL))
        if block.startswith('mise x uv -- uv run ci-stack physical up') and '--exclude ' in block
    ]
    assert len(blocks) == 1, blocks
    excluded = re.findall(r"--exclude '([^']*)'", blocks[0])
    assert excluded, blocks[0]
    flags = ['--exclude-dependents'] if '--exclude-dependents' in blocks[0] else []
    return [argument for urn in excluded for argument in ('--exclude', urn)] + flags


def gateway_member_target() -> str:
    """The one target of the ceremony's step 2, the `up` that creates the gateway's member."""
    blocks = [
        block
        for block in re.findall(r'```sh\n(.*?)```', CEREMONY.read_text(), re.DOTALL)
        if 'ci-stack physical up -t "$URN"' in block
    ]
    assert len(blocks) == 1, blocks
    (urn,) = re.findall(r"^\s*URN='([^']*)'$", blocks[0], re.MULTILINE)
    return urn


def writes(log: list[str]) -> list[str]:
    """The lines of `log` that are a create, an update or a delete, each `<verb> <type> <name>`."""
    return [line for line in log if line.split(' ')[0] in {'create', 'update', 'delete'}]


@dataclass
class Engine:
    """One scratch project and its backend, and the commands a case runs against it."""

    project: Path
    env: dict[str, str]
    log_file: Path

    def pulumi(self, *args: str) -> sp.CompletedProcess[str]:
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args], cwd=self.project, env=self.env, text=True, timeout=COMMAND_TIMEOUT
        )

    def log(self) -> list[str]:
        return self.log_file.read_text().splitlines() if self.log_file.exists() else []


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


@pytest.fixture
def fresh(tmp_path: Path) -> Engine:
    """The program's stack, initialized and never applied, as `physical` is before the window."""
    log_file = tmp_path / 'engine.log'
    scratch = scratch_project(tmp_path, PROGRAM, name=PROJECT, providers={'zerotier': PROVIDER})
    engine = Engine(project=scratch.directory, env=scratch.env | {'PROBE_LOG': str(log_file)}, log_file=log_file)
    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.pulumi('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    return engine


def test_the_windows_targeted_up_leaves_a_stack_the_next_command_loads_and_writes_no_network_or_member(
    fresh: Engine,
) -> None:
    """Step 3's `up`, with the runbook's targets, over a stack with no state.

    The network is outside the targets and is imported all the same, and a
    target set that misses its parent or an identity its flow rules are
    rendered over fails this `up` after the import has run: the checkpoint is
    written with the network beside a parent or a dependency the run never
    created, and every later command refuses to load it. So the `up` has to pass, nothing may
    have created, updated or deleted the network or a member, and a preview
    with the same targets afterwards has to load the checkpoint and pass.
    """
    targets = [argument for target in step_3_targets() for argument in ('--target', target)]

    applied = fresh.pulumi('up', '--yes', '--skip-preview', *targets)

    assert applied.returncode == 0, _ran(applied)
    written = [line for line in fresh.log() if line.split(' ')[0] in {'create', 'update', 'delete'}]
    assert not [line for line in written if line.split(' ')[1] in UNWRITTEN], written

    again = fresh.pulumi('preview', *targets)

    assert again.returncode == 0, _ran(again)


def test_the_ceremonys_up_creates_the_gateways_member_alone_and_the_run_with_no_targets_the_rest(
    fresh: Engine,
) -> None:
    """Step 2's `up`, with its one target, over the stack the window and step 5's first run leave.

    Step 5's first run is the runbook's, leaving out the overlay's network
    and its dependents, and it writes nothing to the network or to a member.
    The member's network id is an output of the network, which the window
    adopted and which this run leaves out, so the run is accepted only if the
    engine steps the network over with the outputs in state rather than
    refusing a target that depends on it. What reaches Central is one member's
    create and no write to the network: the routes the network carries are not
    written by this run. The `up` with no targets that follows writes the
    network and creates the other members, and leaves the gateway's member as
    step 2 made it.
    """
    window = [argument for target in step_3_targets() for argument in ('--target', target)]
    adopted = fresh.pulumi('up', '--yes', '--skip-preview', *window)
    assert adopted.returncode == 0, _ran(adopted)
    gateway = f'{MEMBER} {GATEWAY_MEMBER}'

    before = len(fresh.log())
    rest = fresh.pulumi('up', '--yes', '--skip-preview', *step_5_first_form())

    assert rest.returncode == 0, _ran(rest)
    assert writes(fresh.log()[before:]) == []

    target = gateway_member_target()
    previewed = fresh.pulumi('preview', '--target', target)
    assert previewed.returncode == 0, _ran(previewed)
    before = len(fresh.log())
    created = fresh.pulumi('up', '--yes', '--skip-preview', '--target', target)

    assert created.returncode == 0, _ran(created)
    assert writes(fresh.log()[before:]) == [f'create {gateway}']

    before = len(fresh.log())
    converged = fresh.pulumi('up', '--yes', '--skip-preview')

    assert converged.returncode == 0, _ran(converged)
    written = writes(fresh.log()[before:])
    assert f'update {NETWORK} kluster-network' in written, written
    assert {line for line in written if line.startswith(f'create {MEMBER} ')} == {
        f'create {MEMBER} {member}' for member in CI_MEMBERS
    }
    assert not [line for line in written if line.endswith(gateway)], written
