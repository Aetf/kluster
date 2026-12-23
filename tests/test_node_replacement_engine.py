"""The recovery's control-plane replacement, run as the runbook writes it over the pinned `pulumi`.

The recovery of a fleet that booted without the balancer in apid's
certificate gives one control plane a new instance in a run of its own, and
bootstraps in the next (physical/gateway-cutover.md §5). The second run is
safe only if no predecessor is left beside the new instance: two instances
of one name that both booted a rendering stating it remove each other's
etcd member while the next run bootstraps. So run 1 terminates the old
instance before the program creates the new one, and leaves no pending
delete in the state, which a preview does not show.

The case runs the CLI `mise.toml` pins over a `file://` backend and a
`PULUMI_HOME` of its own (`scratch_projects`), against a program of stand-ins
that registers under the physical stack's own URNs -- project `kluster-py`,
stack `physical` -- and in its dependency shape:

-   `NodeLoadBalancer`: one backend set per forwarded port and family.
-   `CloudNodes`: one instance per control plane, and one balancer backend per
    node, per forwarded port and per family, each naming its backend set and
    its instance's id (`components/cloud/nodes.py`). Each stand-in declares
    the options the real fleet registers under its type and name
    (`fleet_registrations`), so the instances are protected as the fleet's
    are.
-   `TalosDay1`: one configuration apply per node, naming the node's private
    address and depending on every backend (`stacks/physical.py`).
-   `Gateway` and `Overlay`: a device file, and the overlay's network adopted
    by id and protected with a member on it, as the window leaves them.

The state is the one the failed first form leaves: everything but Talos day 1
applied. The run is the runbook's run-1 block as written, under a `ci-stack`
that names the scratch stack and confirms each `refresh` and `up`, and a
`credentials` that stands in for the cloud: its `terminate` marks an
instance gone and its `read` reports it.

The stand-in provider is a plugin of the case's own: an instance's id is
fresh on every create, as a cloud's is, so a new instance moves the backends
that name it; an instance the cloud terminated reads back without an ID; and
every create, update and delete appends a line to a log, as every
termination does, which is how the case knows what the run did and in what
order.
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
import pytest_asyncio
from fleet_registrations import fleet_options
from scratch_projects import scratch_project

#: How long the case may take: its project's set-up and every command it runs.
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

#: The cutover runbook, whose step 5 carries the recovery.
RUNBOOK = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway-cutover.md'

PROJECT = 'kluster-py'
STACK = 'physical'

PROVIDER = """\
import os
import pathlib
import sys
import uuid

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
#: The ids of what the cloud no longer holds, one a line, as the stand-in
#: `credentials` writes them.
GONE = pathlib.Path(os.environ['PROBE_GONE'])
INSTANCE = 'oci:Core/instance:Instance'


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
        props = dict(request.properties)
        if kind(request.urn) == INSTANCE:
            props['private_ip'] = PropertyValue(f'10.20.0.{len(name(request.urn))}')
            resource_id = f'{name(request.urn)}-{uuid.uuid4().hex[:8]}'
        else:
            resource_id = name(request.urn)
        log(f'create {kind(request.urn)} {name(request.urn)} {resource_id}')
        return CreateResponse(resource_id=resource_id, properties=props)

    async def read(self, request):
        log(f'read {kind(request.urn)} {request.resource_id}')
        if request.resource_id in GONE.read_text().split():
            return ReadResponse(resource_id=None)
        props = request.properties or {'name': PropertyValue('adopted')}
        inputs = request.inputs or {'name': PropertyValue('adopted')}
        return ReadResponse(resource_id=request.resource_id, properties=props, inputs=inputs)

    async def update(self, request):
        log(f'update {kind(request.urn)} {name(request.urn)}')
        return UpdateResponse(properties=dict(request.news))

    async def delete(self, request):
        log(f'delete {kind(request.urn)} {name(request.urn)} {request.resource_id}')


main(sys.argv[1:], '0.0.1', StandIn())
"""

PROGRAM = """\
import json
import os
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider

LOG = pathlib.Path(os.environ['PROBE_LOG'])
#: Each fleet stand-in's options, as the real fleet registers them under its
#: type and name (`fleet_registrations`).
OPTIONS = json.loads(os.environ['PROBE_OPTIONS'])
NODES = ('cp1', 'cp2', 'cp3')
#: Two of the ports the balancer forwards, each on both families, as
#: `components/cloud/nodes.py` names a backend: the field alone for IPv4.
FORWARDS = ('kubernetes', 'talos', 'kubernetes-ipv6', 'talos-ipv6')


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


class Overlay(pulumi.ComponentResource):
    def __init__(self, name):
        provider = pulumi.ProviderResource('zerotier', f'{name}-zerotier', {})
        super().__init__('kluster:overlay:Overlay', name, None, pulumi.ResourceOptions(providers=[provider]))
        child = pulumi.ResourceOptions(parent=self)
        network = pulumi.CustomResource(
            'zerotier:index/network:Network',
            f'{name}-network',
            {'name': 'adopted'},
            pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(import_='feedc0de00000001', protect=True)),
        )
        pulumi.CustomResource('zerotier:index/member:Member', f'{name}-member-udm', {'network_id': network.id}, child)
        self.register_outputs({})


def registered(typ, name, opts):
    return pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(**OPTIONS[f'{typ}::{name}']))


class Instance(pulumi.CustomResource):
    private_ip: pulumi.Output[str]

    def __init__(self, name, opts):
        typ = 'oci:Core/instance:Instance'
        # `displayName`, as the bridged provider records it in the state.
        super().__init__(typ, name, {'displayName': name, 'private_ip': None}, registered(typ, name, opts))


class NodeLoadBalancer(pulumi.ComponentResource):
    def __init__(self, name, provider):
        super().__init__('kluster:cloud:NodeLoadBalancer', name, None, pulumi.ResourceOptions(providers=[provider]))
        typ = 'oci:NetworkLoadBalancer/backendSet:BackendSet'
        child = pulumi.ResourceOptions(parent=self)
        self.backend_sets = {
            forward: pulumi.CustomResource(typ, f'{name}-nlb-{forward}', {'name': forward}, registered(typ, f'{name}-nlb-{forward}', child))
            for forward in FORWARDS
        }
        self.register_outputs({})


class CloudNodes(pulumi.ComponentResource):
    def __init__(self, name, provider, balancer):
        super().__init__('kluster:cloud:CloudNodes', name, None, pulumi.ResourceOptions(providers=[provider]))
        child = pulumi.ResourceOptions(parent=self)
        self.instances = {node: Instance(f'{name}-{node}', child) for node in NODES}
        self.backends = [
            pulumi.CustomResource(
                'oci:NetworkLoadBalancer/backend:Backend',
                f'{name}-nlb-{forward}-{node}',
                {'backend_set_name': balancer.backend_sets[forward].id, 'target_id': instance.id},
                registered('oci:NetworkLoadBalancer/backend:Backend', f'{name}-nlb-{forward}-{node}', child),
            )
            for forward in FORWARDS
            for node, instance in self.instances.items()
        ]
        self.register_outputs({})


class TalosDay1(pulumi.ComponentResource):
    def __init__(self, name, nodes):
        provider = pulumi.ProviderResource('talos', f'{name}-talos', {})
        super().__init__('kluster:talos:TalosDay1', name, None, pulumi.ResourceOptions(providers=[provider]))
        for node, instance in nodes.instances.items():
            pulumi.CustomResource(
                'talos:machine/configurationApply:ConfigurationApply',
                f'{name}-{node}-config',
                {'node': instance.private_ip},
                pulumi.ResourceOptions(parent=self, depends_on=nodes.backends),
            )
        self.register_outputs({})


Gateway('kluster')
Overlay('kluster')
oci = pulumi.ProviderResource('oci', 'kluster-oci', {})
nodes = CloudNodes('kluster', oci, NodeLoadBalancer('kluster', oci))
# The failed first form applied everything but day 1, which failed at its
# first apply and left nothing in the state.
if os.environ.get('PROBE_STAGE') != 'tonight':
    TalosDay1('kluster', nodes)
"""

#: The types the recovery's first run must write nothing to: Talos, which it
#: leaves out, the gateway's device files, and the overlay.
UNTOUCHED = ('talos:', 'device-file', 'zerotier:')

INSTANCE = 'oci:Core/instance:Instance'

#: The runbook's `mise x uv -- uv run ci-stack physical`, for the scratch
#: stack: every command names the stack, and an `up` or a `refresh` is
#: confirmed, as the operator confirms it once its preview has been read.
#: Every other tool the block reaches through `mise` runs as it does there.
#: Beside it, the cloud's own tools: `credentials derived oci-physical terminate` marks each instance
#: gone, which the stand-in provider then reads back without an ID, and logs
#: the termination; `read` reports what it marked.
STAND_INS = """\
set -e
mise() {
    if [ "${*:1:7}" != 'x uv -- uv run ci-stack physical' ]; then
        command mise "$@"
        return
    fi
    shift 7
    if [ "$1" = up ] || [ "$1" = refresh ]; then
        command=$1
        shift
        pulumi --non-interactive "$command" --yes --skip-preview "$@" --stack physical
    else
        pulumi --non-interactive "$@" --stack physical
    fi
}
credentials() {
    [ "$1 $2" = 'derived oci-physical' ] || return 2
    verb=$3
    shift 3
    for id in "$@"; do
        case "$verb" in
            terminate) echo "$id" >> "$PROBE_GONE"; echo "terminate $id" >> "$PROBE_LOG"; echo "$id TERMINATED" ;;
            read) if grep -qxF "$id" "$PROBE_GONE"; then echo "$id TERMINATED"; else echo "$id RUNNING"; fi ;;
            *) return 2 ;;
        esac
    done
}
"""


def run_1_block() -> str:
    """The runbook's block that gives `cp3` a new instance: the one `up` that names `cp3`'s instance."""
    blocks = [
        block
        for block in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL)
        if 'ci-stack physical up' in block and 'Instance::kluster-cp3' in block
    ]
    assert len(blocks) == 1, blocks
    return blocks[0]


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

    def shell(self, script: str) -> sp.CompletedProcess[str]:
        return process_sessions.run(
            ['bash', '-c', STAND_INS + script], cwd=self.project, env=self.env, text=True, timeout=COMMAND_TIMEOUT
        )

    def log(self) -> list[str]:
        return self.log_file.read_text().splitlines() if self.log_file.exists() else []


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


@pytest_asyncio.fixture
async def options() -> str:
    """The fleet's registered options, as the program reads them."""
    return json.dumps(await fleet_options())


@pytest.fixture
def tonight(tmp_path: Path, options: str) -> Engine:
    """The stack the failed first form leaves: the fleet, the gateway and the adopted network, and no day 1."""
    log_file = tmp_path / 'engine.log'
    gone = tmp_path / 'gone'
    _ = gone.write_text('')
    scratch = scratch_project(
        tmp_path, PROGRAM, name=PROJECT, providers=dict.fromkeys(('oci', 'talos', 'zerotier'), PROVIDER)
    )
    env = scratch.env | {'PROBE_LOG': str(log_file), 'PROBE_OPTIONS': options, 'PROBE_GONE': str(gone)}
    engine = Engine(project=scratch.directory, env=env, log_file=log_file)
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr
    applied = process_sessions.run(
        ['pulumi', '--non-interactive', 'up', '--yes', '--skip-preview'],
        cwd=engine.project,
        env=engine.env | {'PROBE_STAGE': 'tonight'},
        text=True,
        timeout=COMMAND_TIMEOUT,
    )
    assert applied.returncode == 0, _ran(applied)
    return engine


def instances_of(name: str, log: list[str]) -> list[int]:
    """How many instances of `name` the cloud holds after each line of the log: the program's creates and deletes, and the terminations."""
    live: set[str] = set()
    counts: list[int] = []
    for line in log:
        match line.split(' '):
            case ['create', typ, created, resource_id] if typ == INSTANCE and created == name:
                live.add(resource_id)
            case ['delete', typ, deleted, resource_id] if typ == INSTANCE and deleted == name:
                live.discard(resource_id)
            case ['terminate', resource_id]:
                live.discard(resource_id)
            case _:
                pass
        counts.append(len(live))
    return counts


def test_the_recoverys_first_run_gives_cp3_a_new_instance_only_once_the_old_is_gone(tonight: Engine) -> None:
    """Run 1, as the runbook spells it, over tonight's stack.

    The cloud never holds two instances named `kluster-cp3`, and the program
    deletes no instance: the old one is terminated outside it before the new
    one is created. The run leaves no pending delete, every backend named for
    `cp3` names the new instance, and the new instance is protected, as the
    program declares it. It writes nothing to Talos, the gateway or the
    overlay.
    """
    before = len(tonight.log())

    replaced = tonight.shell(run_1_block())

    assert replaced.returncode == 0, _ran(replaced)
    log = tonight.log()
    counts = instances_of('kluster-cp3', log)
    assert counts[before - 1] == 1, log[:before]
    assert max(counts) == 1, log
    assert counts[-1] == 1, log
    written = [line for line in log[before:] if line.split(' ')[0] in {'create', 'update', 'delete'}]
    assert not [line for line in written if line.startswith(f'delete {INSTANCE} ')], written
    assert not [line for line in written if line.split(' ')[1].startswith(UNTOUCHED)], written
    exported = tonight.pulumi('stack', 'export')
    assert exported.returncode == 0, exported.stderr
    resources = json.loads(exported.stdout)['deployment']['resources']
    assert [resource['urn'] for resource in resources if resource.get('delete')] == []
    (replacement,) = [
        resource for resource in resources if resource['type'] == INSTANCE and resource['urn'].endswith('::kluster-cp3')
    ]
    assert replacement.get('protect') is True
    assert f'create {INSTANCE} kluster-cp3 {replacement["id"]}' in written, written
    backends = [resource for resource in resources if re.search(r'Backend::kluster-nlb-.*-cp3$', resource['urn'])]
    assert backends
    assert {resource['inputs']['target_id'] for resource in backends} == {replacement['id']}
