"""The bring-up's targeted applies of the overlay, with their targets read from the runbook, run by the pinned `pulumi`.

Two runs of the ceremony (docs/physical/gateway.md §2.5) are restricted by
`--target`, and what each writes and leaves behind is something no mock can
show.

Step 1 makes the overlay network, by a run whose targets are the network and
what it depends on. The engine refuses a target that depends on a resource
outside the targets, so what the step rests on is that its targets name every
one, and no member, since a member is an admission.

Step 2, on a replacement device, replaces the gateway's member by a run
targeting it alone. What it rests on is that a resource outside the targets
and already in state is stepped over with the outputs state holds: the member
takes the network's id from the network, and the run deletes the old device's
member and creates the new one's without touching the network.

The case makes both in the order the runbook does, with the run that has no
targets between them, which creates every member. It runs the CLI `mise.toml`
pins over a `file://` backend and a `PULUMI_HOME` of its own, against a
program of stand-ins that registers under the physical stack's own URNs --
project `kluster-py`, stack `physical` -- so the runbook's targets are read
from the runbook and passed as they are:

-   `Gateway`: a component with a stand-in device file, outside every target.
-   `Overlay`: the overlay's dependency shape (`components/overlay/`). A
    `zerotier` provider built as the component's sibling, one generated
    identity per CI member, the network, protected, with its flow rules
    rendered over the identities' node addresses, one member per identity, and
    the gateway's member, on a node id the program spells out as an enrolled
    entry does.

The overlay's resources are served by a stand-in `zerotier` provider plugin of
the case's own. It mints the network's id as it creates it, as Central does,
and every method of it that acts appends a line to a log, which is how the
case knows what reached "Central". The project around the program is
`scratch_projects`', and every command leads a POSIX session of its own that
ends with it (`process_sessions`), so a `pulumi` stopped at its bound takes its
plugins with it.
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

#: The ceremony, whose steps 1 and 2 hold the two targeted runs.
CEREMONY = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway.md'

#: The project and stack the ceremony's URNs name.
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
    UpdateResponse,
)
from pulumi.provider.experimental.server import main

LOG = pathlib.Path(os.environ['PROBE_LOG'])
NETWORK = 'zerotier:index/network:Network'
IDENTITY = 'zerotier:index/identity:Identity'
#: The id Central gives the network as it creates it.
NETWORK_ID = 'feedc0de00000001'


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
        if kind(request.urn) == NETWORK:
            props['network_id'] = PropertyValue(NETWORK_ID)
            return CreateResponse(resource_id=NETWORK_ID, properties=props)
        return CreateResponse(resource_id=name(request.urn), properties=props)

    async def update(self, request):
        log(f'update {kind(request.urn)} {name(request.urn)}')
        return UpdateResponse(properties=dict(request.olds) | dict(request.news))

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
#: The gateway's entry: a name and the node id its daemon minted, another one
#: on a replacement device.
GATEWAY = ('udm', os.environ['PROBE_GATEWAY_NODE'])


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


class Gateway(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('kluster:gateway:Gateway', name, None, None)
        DeviceFile(f'{name}-udm-boot', {'path': 'on_boot.d/udm-boot'}, pulumi.ResourceOptions(parent=self))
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
        replaced = pulumi.ResourceOptions(replace_on_changes=['member_id'], delete_before_replace=True)
        super().__init__(
            'zerotier:index/member:Member', name, props, pulumi.ResourceOptions.merge(opts, replaced)
        )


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
            pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(protect=True)),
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

NETWORK = 'zerotier:index/network:Network'
MEMBER = 'zerotier:index/member:Member'
IDENTITY = 'zerotier:index/identity:Identity'

#: The CI identities of the program's overlay, as it names them.
IDENTITIES = {'kluster-identity-ci-physical', 'kluster-identity-ci-dns'}
#: The members of the program's overlay, as it names them: one per CI identity,
#: and the gateway's.
GATEWAY_MEMBER = 'kluster-member-udm'
MEMBERS = {'kluster-member-ci-physical', 'kluster-member-ci-dns', GATEWAY_MEMBER}


def blocks(command: str) -> list[str]:
    """The ceremony's code blocks that hold `command`."""
    found = re.findall(r'```sh\n(.*?)```', CEREMONY.read_text(), re.DOTALL)
    return [block for block in found if command in block]


def network_targets() -> list[str]:
    """The `-t` arguments of the ceremony's step 1, the `up` that makes the network."""
    (block,) = [block for block in blocks('ci-stack physical up') if '::kluster-network' in block]
    return re.findall(r"-t '([^']*)'", block)


def gateway_member_target() -> str:
    """The one target of the ceremony's step 2 on a replacement device, the `up` that replaces the gateway's member."""
    (block,) = blocks('ci-stack physical up -t "$URN"')
    (urn,) = re.findall(r"^\s*URN='([^']*)'$", block, re.MULTILINE)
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

    def device_replaced(self) -> None:
        """The gateway's entry holds the node id a replacement device minted."""
        self.env['PROBE_GATEWAY_NODE'] = 'feedc0de02'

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
    """The program's stack, initialized and never applied, as `physical` is before the ceremony."""
    log_file = tmp_path / 'engine.log'
    scratch = scratch_project(tmp_path, PROGRAM, name=PROJECT, providers={'zerotier': PROVIDER})
    environment = scratch.env | {'PROBE_LOG': str(log_file), 'PROBE_GATEWAY_NODE': 'feedc0de01'}
    engine = Engine(project=scratch.directory, env=environment, log_file=log_file)
    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.pulumi('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    return engine


def test_the_ceremonys_targeted_runs_make_the_network_alone_and_replace_the_gateways_member_alone(
    fresh: Engine,
) -> None:
    """Step 1's `up` over a stack with no state, the run with no targets, and step 2's `up` for a new device.

    A target set that misses a dependency of the network is refused, so step
    1's has to name the component and the identities the rules are rendered
    over, and it admits nobody. The run with no targets then creates every
    member on the network state holds, and writes nothing to the network. With
    the gateway's entry on another node id, step 2's one target is accepted
    only if the engine steps the network over with the outputs in state, and
    what reaches Central is that member's delete and its create, in that
    order.
    """
    targets = [argument for target in network_targets() for argument in ('--target', target)]

    made = fresh.pulumi('up', '--yes', '--skip-preview', *targets)

    assert made.returncode == 0, _ran(made)
    assert sorted(writes(fresh.log())) == sorted(
        [*(f'create {IDENTITY} {identity}' for identity in IDENTITIES), f'create {NETWORK} kluster-network']
    )

    before = len(fresh.log())
    joined = fresh.pulumi('up', '--yes', '--skip-preview')

    assert joined.returncode == 0, _ran(joined)
    central = [line for line in writes(fresh.log()[before:]) if line.split(' ')[1] in {NETWORK, MEMBER}]
    assert sorted(central) == sorted(f'create {MEMBER} {member}' for member in MEMBERS)

    fresh.device_replaced()
    target = gateway_member_target()
    previewed = fresh.pulumi('preview', '--target', target)
    assert previewed.returncode == 0, _ran(previewed)
    before = len(fresh.log())
    replaced = fresh.pulumi('up', '--yes', '--skip-preview', '--target', target)

    assert replaced.returncode == 0, _ran(replaced)
    gateway = f'{MEMBER} {GATEWAY_MEMBER}'
    assert writes(fresh.log()[before:]) == [f'delete {gateway}', f'create {gateway}']
