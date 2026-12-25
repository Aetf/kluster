"""The node fleet's shape.

The properties asserted here are the ones a later `pulumi diff` cannot show
because they are structural -- that no two nodes share an availability
domain, for instance, that the dedicated VIP is attached to its node's
primary private IP, which carries no ephemeral address beside it, that every port the
balancer forwards answers on both of its addresses, or that moving a
management port renames nothing that state or the balancer keys on.
"""

import base64
import hashlib
import ipaddress
import re
from collections import Counter
from itertools import product
from typing import Any, cast

import pulumi
import pulumi_oci as oci
import pytest
import pytest_asyncio
from mock_monitor import (
    Declaration,
    Recorder,
    declaring,
    decline_every_invoke,
    root_of,
    run_with,
    the_run_failed_with,
    the_run_failed_with_each,
)

from kluster import conventions
from kluster.components.cloud.nodes import (
    CloudNodes,
    Forwarded,
    NodeLoadBalancer,
    management_ports,
    user_data,
)
from kluster.conventions.routes import Balancer, Dedicated, Exposure, Port, SiteForward, Vip
from kluster.stacks import physical

COMPARTMENT_ID = 'ocid1.compartment.test'
SUBNET_ID = 'ocid1.subnet.test'


def vnic_of(instance_id: str) -> str:
    """The primary VNIC the account reads back for an instance: one of its own, so a lookup that crossed nodes shows."""
    return f'ocid1.vnic.oc1.phx.{instance_id}'


#: The prefix every VNIC's GUA is read back from.
GUA_PREFIX = ipaddress.IPv6Network('2001:db8:1::/64')


def gua_of(vnic_id: str) -> str:
    """The one GUA the account reads back for a VNIC, as a function of the VNIC's id alone.

    Not a counter of the VNICs read so far: the lookups run on the SDK's
    executor threads, so a count would hand a VNIC a different address on a
    different run, and two first reads at once could hand two VNICs one. The
    interface id is the id's digest, which no call order changes.
    """
    interface = int.from_bytes(hashlib.sha256(vnic_id.encode()).digest()[:8])
    return str(GUA_PREFIX.network_address + interface)


def primary_of(vnic_id: str) -> str:
    """The primary private IP the account reads back for a VNIC: one of its own, so a lookup that crossed nodes shows."""
    return f'ocid1.privateip.oc1.phx.{vnic_id}.primary'


def secondary_of(vnic_id: str) -> str:
    """A secondary private IP on the same VNIC, listed ahead of the primary so a lookup that ignored the flag picks it."""
    return f'ocid1.privateip.oc1.phx.{vnic_id}.secondary'


#: The instance id the mock answers the dedicated VIP's node with.
VIP_NODE_ID = 'kluster-cp1_id'

LB_ADDRESS = '203.0.113.10'
LB_ADDRESS_V6 = '2001:db8::10'
LB_ADDRESS_PRIVATE = '10.0.0.10'

#: What a dual-stack balancer reads back as: a public address of each family
#: and the private one it holds in its own subnet. The private entry is listed
#: first so a property that filtered on nothing but the family would pick it.
LB_IP_ADDRESSES = [
    {'ipAddress': LB_ADDRESS_PRIVATE, 'isPublic': False, 'ipVersion': 'IPV4'},
    {'ipAddress': LB_ADDRESS, 'isPublic': True, 'ipVersion': 'IPV4'},
    {'ipAddress': LB_ADDRESS_V6, 'isPublic': True, 'ipVersion': 'IPV6'},
]


#: A component name whose balancer reads back with the IPv4 alone, standing in
#: for a provider that has not handed out the second family.
SINGLE_STACK = 'lb-v4-only'


#: A region of three availability domains, each offering the three fault
#: domains OCI names the same way in every AD. Three of each is the smallest
#: region where spreading across ADs first and filling one AD first give
#: different fleets.
AVAILABILITY_DOMAINS = [f'ZRbp:PHX-AD-{n}' for n in (1, 2, 3)]
FAULT_DOMAINS = [f'FAULT-DOMAIN-{n}' for n in (1, 2, 3)]


class Oci(Recorder):
    """What the account reads back: the balancer's addresses, the node's VNIC, and the region's domains."""

    def __init__(
        self,
        availability_domains: list[str] = AVAILABILITY_DOMAINS,
        ipv6_addresses: list[str] | None = None,
        marked_primary: int = 1,
    ) -> None:
        super().__init__()
        #: The ADs the region offers, which a case narrows to stand in for a
        #: smaller region.
        self.availability_domains: list[str] = availability_domains
        #: What every VNIC reads back as its IPv6 addresses, where a case
        #: stands in for one that does not hold exactly its own one.
        self.ipv6_addresses: list[str] | None = ipv6_addresses
        #: Otherwise each VNIC's one GUA (`gua_of`), as each VNIC read it back.
        self.guas: dict[str, str] = {}
        #: How many private IPs each VNIC marks primary, beside its one
        #: secondary, where a case stands in for a VNIC that does not mark one.
        self.marked_primary: int = marked_primary

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'oci:NetworkLoadBalancer/networkLoadBalancer:NetworkLoadBalancer':
            v4_only = args.name.startswith(SINGLE_STACK)
            return {'ipAddresses': LB_IP_ADDRESSES[:2] if v4_only else LB_IP_ADDRESSES}
        return {}

    def answer(self, args: pulumi.runtime.MockCallArgs) -> dict[str, Any]:
        match args.token:
            case 'oci:Core/getVnicAttachments:getVnicAttachments':
                instance_id = str(cast('dict[str, Any]', args.args)['instanceId'])
                return {'vnicAttachments': [{'vnicId': vnic_of(instance_id)}]}
            case 'oci:Core/getVnic:getVnic':
                vnic_id = str(cast('dict[str, Any]', args.args)['vnicId'])
                gua = self.guas.setdefault(vnic_id, gua_of(vnic_id))
                held = [gua] if self.ipv6_addresses is None else self.ipv6_addresses
                return {'ipv6addresses': held}
            case 'oci:Core/getPrivateIps:getPrivateIps':
                vnic_id = str(cast('dict[str, Any]', args.args)['vnicId'])
                primaries = [primary_of(vnic_id) + '-again' * count for count in range(self.marked_primary)]
                return {
                    'privateIps': [
                        {'id': secondary_of(vnic_id), 'isPrimary': False},
                        *({'id': primary, 'isPrimary': True} for primary in primaries),
                    ]
                }
            case 'oci:Identity/getAvailabilityDomains:getAvailabilityDomains':
                return {'availabilityDomains': [{'name': name} for name in self.availability_domains]}
            case 'oci:Identity/getFaultDomains:getFaultDomains':
                # Only for an AD the region has: a lookup that named another
                # would be reading a region that is not this one.
                assert cast('dict[str, Any]', args.args)['availabilityDomain'] in self.availability_domains
                return {'faultDomains': [{'name': name} for name in FAULT_DOMAINS]}
            case _:
                return {}


@pytest_asyncio.fixture(autouse=True)
async def monitor() -> Oci:
    return await run_with(Oci(), stack='physical')


async def placements() -> list[tuple[str, str]]:
    """The order the stack hands its nodes placements in, read off the region the monitor answers for.

    The stack's own function rather than a list written to match it: the fleet
    below is declared from what the program would give it, so a change to the
    order reaches these cases instead of passing beside them.
    """
    cloud = oci.Provider('placements-oci', region='us-phoenix-1')
    return await physical._placements(COMPARTMENT_ID, cloud)  # pyright: ignore[reportPrivateUsage]


#: Each node's machine config, distinct per node so a value that reached the
#: wrong node, or an input carrying it that a case cannot find, shows.
MACHINE_CONFIGS = {'cp1': 'config-1', 'cp2': 'config-2', 'cp3': 'config-3'}

#: The image every node launches from.
IMAGE_ID = 'ocid1.image.test'

INSTANCE = 'oci:Core/instance:Instance'


def build_balancer(name: str = 'lb') -> NodeLoadBalancer:
    return NodeLoadBalancer(name, compartment_id=COMPARTMENT_ID, subnet_id=SUBNET_ID)


def build_nodes(placements: list[tuple[str, str]], dedicated_vip_node: str = 'cp1') -> CloudNodes:
    return CloudNodes(
        'kluster',
        compartment_id=COMPARTMENT_ID,
        subnet_id=SUBNET_ID,
        image_id=IMAGE_ID,
        machine_configs=MACHINE_CONFIGS,
        ocpus=1,
        memory_gb=8,
        boot_volume_gb=50,
        placements=placements,
        dedicated_vip_node=dedicated_vip_node,
        load_balancer=build_balancer('kluster'),
    )


@pytest_asyncio.fixture
async def nodes(monitor: Oci) -> CloudNodes:
    """The fleet as the stack declares it; only one case varies its placements."""
    return build_nodes(await placements())


@pytest.fixture
def balancer(monitor: Oci) -> NodeLoadBalancer:
    return build_balancer()


@pytest.mark.asyncio
async def test_no_two_nodes_share_an_availability_domain(nodes: CloudNodes) -> None:
    """An AD is the independent failure domain, and A1 capacity is per-AD (nodes.md §5)."""
    domains = [await instance.availability_domain.future() for instance in nodes.instances.values()]

    assert len(set(domains)) == len(domains) == 3


@pytest.mark.asyncio
async def test_every_availability_domain_is_used_once_before_any_is_used_twice(monitor: Oci) -> None:
    """An AD is the independent failure domain, and a fault domain only the tiebreak (nodes.md §5).

    Read over every prefix of the order, because a fleet takes the first
    placements and is any size: at no length may one AD hold two nodes while
    another holds none. In a region whose ADs each offer the same fault
    domains, as OCI's do, the whole order is every pairing once, so a fleet
    larger than the ADs is spread across fault domains rather than stacked on
    one.
    """
    order = await placements()

    assert sorted(order) == sorted(product(AVAILABILITY_DOMAINS, FAULT_DOMAINS))
    for length in range(1, len(order) + 1):
        taken = Counter(domain for domain, _ in order[:length])
        counts = [taken[domain] for domain in AVAILABILITY_DOMAINS]
        assert max(counts) - min(counts) <= 1, f'the first {length} placements are {order[:length]}'


@pytest.mark.asyncio
async def test_a_single_ad_region_spreads_across_fault_domains_instead() -> None:
    """The fleet the stack declares in a region of one AD, from the order the stack computes for it."""
    _ = await run_with(Oci(AVAILABILITY_DOMAINS[:1]), stack='physical')

    nodes = build_nodes(await placements())

    domains = [await instance.fault_domain.future() for instance in nodes.instances.values()]
    assert len(set(domains)) == 3


@pytest.mark.asyncio
async def test_each_node_boots_the_machine_config_it_was_given(nodes: CloudNodes) -> None:
    """Read back the way Talos's `oracle` platform reads it: base64-decoded, strictly.

    A value that does not decode is no configuration to Talos, and the node
    boots into maintenance mode instead.
    """
    metadata = {node: await instance.metadata.future() for node, instance in nodes.instances.items()}

    decoded = {
        node: base64.b64decode((fields or {}).get('user_data') or '', validate=True).decode()
        for node, fields in metadata.items()
    }
    assert decoded == MACHINE_CONFIGS


def carries(value: object, config: str) -> bool:
    """Whether one input leaf is `config` -- a launch input's value -- as given or base64-encoded."""
    if not isinstance(value, str):
        return False
    if value == config:
        return True
    try:
        return base64.b64decode(value, validate=True).decode() == config
    except ValueError:
        return False


def paths_carrying(inputs: object, config: str, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Every property path under `inputs` whose leaf carries `config`."""
    if isinstance(inputs, dict):
        fields = cast('dict[str, object]', inputs)
        return [found for key, value in fields.items() for found in paths_carrying(value, config, (*path, key))]
    if isinstance(inputs, list):
        items = cast('list[object]', inputs)
        return [
            found for index, item in enumerate(items) for found in paths_carrying(item, config, (*path, str(index)))
        ]
    return [path] if carries(inputs, config) else []


#: A property path the engine parses: a name, a quoted key, an index or `*`
#: first, then any number of `.name`, `["key"]`, `[index]` or `[*]`. The
#: engine skips an `ignore_changes` entry it cannot parse, and an empty one
#: resets nothing, both without failing the run, so an entry outside this
#: ignores nothing at all.
PROPERTY_PATH = re.compile(
    r'(?:[^.\[\]"]+|\["[^"]*"\]|\[(?:\d+|\*)\])(?:\.[^.\[\]"]+|\.?\["[^"]*"\]|\.?\[(?:\d+|\*)\])*'
)


def segments(path: str) -> tuple[str, ...]:
    """A property path as the engine reads one: dotted names, and keys, indices or `*` in brackets.

    Refused where the engine would not parse it, rather than read as whatever
    fragments of it look like names: `metadata[user_data]` would otherwise
    read as `metadata.user_data`, and the empty path as one above every input.
    """
    if not PROPERTY_PATH.fullmatch(path):
        raise ValueError(f'the engine cannot parse {path!r} and ignores nothing for it')
    return tuple(
        name or key or index for name, key, index in re.findall(r'([^.\[\]"]+)|\["([^"]*)"\]|\[(\d+|\*)\]', path)
    )


def ignored(path: tuple[str, ...], ignore_changes: list[str]) -> bool:
    """Whether an `ignore_changes` entry names `path` or a property above it."""
    return any(
        len(entry) <= len(path) and all(part in ('*', field) for part, field in zip(entry, path, strict=False))
        for entry in map(segments, ignore_changes)
    )


@pytest.mark.asyncio
async def test_a_launch_input_change_after_launch_reaches_no_input_of_the_instance(
    monitor: Oci, nodes: CloudNodes
) -> None:
    """Every input that carries a node's machine config or its image is one the engine ignores on an update.

    Both are read only at launch, and another owner keeps a running node
    current. The config is first-boot input: Talos reads it from the metadata
    service only while STATE holds none, and a change after launch reaches the
    node through `ConfigurationApply`; the provider plans a changed
    `user_data` as a replacement of the instance, an etcd member. A new
    release reaches a running node by `talosctl upgrade`; the provider
    updates a changed image in place by rebuilding the boot volume, which
    restarts the node with no STATE on its launch-time `user_data`. Each is
    found by its value rather than by the option list, so one moving to
    another input, or reaching a second one, is held too; and a value found
    nowhere fails rather than passing over nothing.

    A replacement is created from the program's values of ignored inputs,
    a targeted one included, so a rebuilt node boots the current image and
    config.
    """
    for instance in nodes.instances.values():
        _ = await instance.urn.future()

    for node, config in MACHINE_CONFIGS.items():
        inputs = monitor.inputs_of(f'kluster-{node}', INSTANCE)
        ignore_changes = list(monitor.options_of(f'kluster-{node}', INSTANCE).ignoreChanges)
        for launch_input, value in {'machine config': config, 'image': IMAGE_ID}.items():
            carrying = paths_carrying(inputs, value)
            assert carrying, f'no input of {node} carries its {launch_input}'
            assert [path for path in carrying if not ignored(path, ignore_changes)] == [], (
                node,
                launch_input,
                ignore_changes,
            )


def test_user_data_is_standard_base64_of_the_utf8_bytes() -> None:
    """The standard alphabet, padded, over UTF-8 -- what Go's `base64.StdEncoding` decodes.

    The sample is chosen so its encoding carries the one character the two
    alphabets disagree on (`/`, where the URL-safe one has `_`), padding, and
    a character outside ASCII.
    """
    assert user_data('ü?>~') == 'w7w/Pn4='


@pytest.mark.asyncio
async def test_the_vip_is_the_primary_private_ip_of_its_node_which_launches_without_an_ephemeral_one(
    monitor: Oci, nodes: CloudNodes
) -> None:
    """Every pod on the node leaves by the reserved address, and a Service at the node's own address is reached there.

    The address is mapped onto the private IP the node's primary VNIC marks
    primary, read off that node's own VNIC; and since a private IP carries
    one public IP, that node alone launches without an ephemeral one, which
    OCI would refuse the reserved address beside.
    """
    assert await nodes.reserved_ip.private_ip_id.future() == primary_of(vnic_of(VIP_NODE_ID))
    # The address waits for its own node alone, and the launch inputs of every
    # node are read.
    for instance in nodes.instances.values():
        _ = await instance.urn.future()
    launched_bare = {
        node
        for node in nodes.instances
        if monitor.inputs_of(f'kluster-{node}', INSTANCE)['createVnicDetails']['assignPublicIp'] == 'false'
    }
    assert launched_bare == {'cp1'}


@pytest.mark.asyncio
@pytest.mark.parametrize('marked', [0, 2], ids=['none', 'two'])
async def test_a_vnic_without_exactly_one_primary_private_ip_is_refused(marked: int) -> None:
    """Guessing would point the reserved address at a private IP the node may not answer on."""
    _ = await run_with(Oci(marked_primary=marked), stack='physical')
    nodes = build_nodes(await placements())

    with pytest.raises(ValueError) as failed:
        _ = await nodes.reserved_ip.private_ip_id.future()
    # The output fails with the SDK's exception around the program's own, and
    # the run fails on that one, as the deployment would.
    assert await the_run_failed_with(ValueError) is root_of(failed.value, ValueError)


#: The balancer and a reserved address, as each is registered.
NLB = 'oci:NetworkLoadBalancer/networkLoadBalancer:NetworkLoadBalancer'
PUBLIC_IP = 'oci:Core/publicIp:PublicIp'


@pytest.mark.asyncio
async def test_the_balancer_is_created_on_an_address_reserved_for_it_alone(monitor: Oci) -> None:
    """The balancer names the component's own reserved address, and nothing else is handed that address.

    An address holds one assignment. The fleet declares a second one, the
    dedicated VIP's, so a balancer handed that one shows here, and so does
    anything else that names the balancer's. The provider replaces a balancer
    that is handed an address after its creation, and every listener, set and
    backend with it, so the engine ignores the input that carries it.
    """
    async with declaring():
        nodes = build_nodes(await placements())
    (balancer,) = monitor.of_type(NLB)
    (reserved,) = [it for it in monitor.of_type(PUBLIC_IP) if it.name.startswith(balancer.name)]
    address_id = f'{reserved.name}_id'

    assert address_id != await nodes.reserved_ip.id.future()
    assert reserved.inputs['lifetime'] == 'RESERVED'
    assert 'privateIpId' not in reserved.inputs, 'the address is pointed at something before a balancer takes it'
    holders = [
        (declaration.name, path)
        for declaration in monitor.declared
        for path in paths_carrying(declaration.inputs, address_id)
    ]
    assert [holder for holder, _ in holders] == [balancer.name]
    ignore_changes = list(monitor.options_of(balancer.name, NLB).ignoreChanges)
    assert [path for _, path in holders if not ignored(path, ignore_changes)] == [], ignore_changes


@pytest.mark.asyncio
async def test_a_dedicated_vip_on_a_node_without_a_machine_config_is_refused() -> None:
    """There is no instance to map it onto, so no address a workload could be scheduled beside."""
    with pytest.raises(ValueError):
        _ = build_nodes(await placements(), dedicated_vip_node='cp4')


@pytest.mark.asyncio
async def test_a_vnic_lookup_the_engine_declines_leaves_the_vip_unknown_rather_than_crashing() -> None:
    """The unknown degrades the one input, and nothing surfaces as a traceback.

    Awaiting the lookup through `resolve` is what puts it under the rule every
    other awaited value in the component follows (framework/pulumi.md §1.2):
    an unknown aborts the coroutine, that input alone becomes unknown, and the
    rest of the resource is declared as it would have been. Awaited directly,
    the same answer is a `None` for an `assert` to trip over -- a traceback on
    a run that may have converged everything it was asked to.

    A preview, because the mock's readback in an update turns an unknown
    resource input into a known `None` (framework/testing.md §3.3), which is
    exactly the difference this case exists to see; the abort itself does not
    ask which kind of run it is in.
    """
    _ = await run_with(Oci(), stack='physical', preview=True)
    # Read before the invokes are declined: the placements are the stack
    # program's lookups, and the one declined here is the component's.
    order = await placements()
    decline_every_invoke()

    nodes = build_nodes(order)

    assert await nodes.reserved_ip.private_ip_id.is_known() is False
    assert await nodes.reserved_ip.display_name.is_known() is True


def balancer_rows() -> list[Forwarded]:
    """What the balancer fronts besides the management ports: the Gateways' ports, and the raw ports at the balancer.

    Read when a case runs, so a patched census reaches it.
    """
    gateway_ports = conventions.GATEWAY_PORTS
    return [
        *(
            Forwarded(field, port, conventions.Transports.TCP, handed_on=True)
            for field, port in zip(gateway_ports._fields, gateway_ports, strict=True)
        ),
        *(
            Forwarded(row.name, row.port, row.transports, handed_on=True)
            for row in conventions.routes.ports()
            if isinstance(row.internet, Balancer)
        ),
    ]


def forwarded_names() -> set[str]:
    """What the balancer forwards, by name: the management ports' fields, the Gateway ports' and the raw ports'."""
    return {*conventions.ManagementPorts._fields, *(row.name for row in balancer_rows())}


@pytest.mark.asyncio
async def test_every_node_backs_every_backend_set_once(monkeypatch: pytest.MonkeyPatch) -> None:
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    backend_sets = {it.inputs['name'] for it in declared if it.typ == BACKEND_SET}
    backed = Counter(it.inputs['backendSetName'] for it in declared if it.typ == BACKEND)

    assert len(backend_sets) == len(forwarded_names()) * 2
    assert backed == dict.fromkeys(backend_sets, 3)


@pytest.mark.asyncio
async def test_a_backend_reaches_its_node_on_the_family_of_its_set(monitor: Oci, nodes: CloudNodes) -> None:
    """An IPv4 backend names the instance; an IPv6 one names the node's own GUA.

    An instance OCID stands for the primary VNIC's primary private IP, which is
    IPv4, so an IPv6 backend set can only be told the address. Each backend is
    paired with the node its name carries, so an address that belongs to
    another node -- the same VNIC read for every node, or each node handed its
    neighbor's -- fails on the backend that carries it.
    """
    for backend in nodes.backends:
        _ = await backend.urn.future()
    backends = monitor.of_type(BACKEND)
    assert len(backends) == len(forwarded_names()) * len(nodes.instances) * 2
    # Two VNICs reading back one address would let a node handed its
    # neighbor's pass below.
    assert len(set(monitor.guas.values())) == len(nodes.instances), monitor.guas
    for it in backends:
        node = it.name.rsplit('-', 1)[1]
        instance_id = str(await nodes.instances[node].id.future())
        if str(it.inputs['backendSetName']).endswith('-ipv6'):
            assert 'targetId' not in it.inputs, it.name
            assert it.inputs['ipAddress'] == monitor.guas[vnic_of(instance_id)], it.name
        else:
            assert 'ipAddress' not in it.inputs, it.name
            assert it.inputs['targetId'] == instance_id, it.name


@pytest.mark.asyncio
@pytest.mark.parametrize('held', [[], ['2001:db8:1::a', '2001:db8:1::b']], ids=['none', 'two'])
async def test_a_node_without_exactly_one_ipv6_address_is_refused(held: list[str]) -> None:
    """Guessing would put a wrong address, or no address, in a backend set."""
    _ = await run_with(Oci(ipv6_addresses=held), stack='physical')
    nodes = build_nodes(await placements())

    # A backend the refusal reaches fails whole, its every output with it, so
    # each is read: every backend of an IPv6 set refuses, on every node, and
    # none of an IPv4 set, which is told the instance instead.
    refusals: dict[str, ValueError] = {}
    for backend in nodes.backends:
        try:
            _ = await backend.ip_address.future()
        except ValueError as error:
            # The output fails with the SDK's exception around the program's own.
            refusals[backend.pulumi_resource_name] = root_of(error, ValueError)
    of_ipv6_sets = [
        backend.pulumi_resource_name for backend in nodes.backends if '-ipv6-' in backend.pulumi_resource_name
    ]
    assert len(of_ipv6_sets) == len(forwarded_names()) * len(nodes.instances)
    assert sorted(refusals) == sorted(of_ipv6_sets)
    # And the run fails on each, as the deployment would: every backend's own
    # registration meets the refusal its output carries, and nothing else.
    failed_with = await the_run_failed_with_each(ValueError)
    assert {id(it) for it in failed_with} == {id(it) for it in refusals.values()}


@pytest.mark.asyncio
async def test_each_node_exports_the_gua_its_own_vnic_holds(monitor: Oci, nodes: CloudNodes) -> None:
    """What `physical` publishes for the `internet` pool is each node's own address, keyed by that node."""
    assert set(nodes.guas) == {'cp1', 'cp2', 'cp3'}
    for node, gua in nodes.guas.items():
        instance_id = str(await nodes.instances[node].id.future())
        assert await gua.future() == monitor.guas[vnic_of(instance_id)], node
    # Two VNICs reading back one address would let a node handed its
    # neighbor's pass above.
    assert len(set(monitor.guas.values())) == len(nodes.guas), monitor.guas


@pytest.mark.asyncio
async def test_the_balancer_publishes_a_public_address_of_each_family(balancer: NodeLoadBalancer) -> None:
    """Both addresses of the cluster's front, and neither of them the private one.

    The balancer is declared dual-stack, so the front's name in `dns` takes an
    A and an AAAA from here; the address list it reads them out of also holds
    the balancer's private address, which is not either of them.
    """
    assert await balancer.address.future() == LB_ADDRESS
    assert await balancer.address_v6.future() == LB_ADDRESS_V6


@pytest.mark.asyncio
async def test_a_family_the_provider_never_handed_out_is_refused(monitor: Oci) -> None:
    """An address that never arrived must not become an empty DNS record."""
    balancer = build_balancer(SINGLE_STACK)

    assert await balancer.address.future() == LB_ADDRESS
    with pytest.raises(ValueError) as refused:
        _ = await balancer.address_v6.future()
    # And the run fails on it, as a deployment would at its end.
    assert await the_run_failed_with(ValueError) is refused.value


#: The types everything declared per forwarded port is registered under.
BACKEND_SET = 'oci:NetworkLoadBalancer/backendSet:BackendSet'
LISTENER = 'oci:NetworkLoadBalancer/listener:Listener'
BACKEND = 'oci:NetworkLoadBalancer/backend:Backend'


async def declared_fleet(ports: conventions.ManagementPorts, monkeypatch: pytest.MonkeyPatch) -> Oci:
    """The fleet and its balancer declared under `ports`, as the run recorded them."""
    recorder = await run_with(Oci(), stack='physical')
    monkeypatch.setattr(conventions, 'MANAGEMENT_PORTS', ports)
    order = await placements()
    async with declaring():
        _ = build_nodes(order)
    return recorder


async def declared_per_port(ports: conventions.ManagementPorts, monkeypatch: pytest.MonkeyPatch) -> list[Declaration]:
    """The fleet and its balancer declared under `ports`, read back per management port."""
    recorder = await declared_fleet(ports, monkeypatch)
    return [it for it in recorder.declared if it.typ in {BACKEND_SET, LISTENER, BACKEND}]


def every_name(declarations: list[Declaration]) -> list[tuple[str, str, Any, Any, Any]]:
    """Every name a per-port resource carries: logical, OCI, and the backend set's it points at."""
    return sorted(
        (
            it.typ,
            it.name,
            it.inputs.get('name'),
            it.inputs.get('defaultBackendSetName'),
            it.inputs.get('backendSetName'),
        )
        for it in declarations
    )


def forwarded_ports(declarations: list[Declaration]) -> set[int]:
    """The ports the listeners and backends were declared on."""
    return {int(it.inputs['port']) for it in declarations if it.typ in {LISTENER, BACKEND}}


def family_of(declaration: Declaration) -> str:
    """The family a listener or a backend set answers on: its `ip_version`, which every one states."""
    return str(declaration.inputs['ipVersion'])


@pytest.mark.asyncio
async def test_every_port_the_balancer_forwards_is_served_on_each_family_it_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both of the anchor's addresses answer on every port either of them does.

    The families are read off the balancer's own `nlb_ip_version`, the
    declaration that decides which public addresses it holds and so which the
    `dns` stack's anchor publishes. A listener answers on one family and
    forwards only to a backend set of that family, so serving a port means a
    listener of the family, pointing at a backend set of the same family, which
    every node backs.
    """
    recorder = await declared_fleet(conventions.MANAGEMENT_PORTS, monkeypatch)
    declared = [it for it in recorder.declared if it.typ in {BACKEND_SET, LISTENER, BACKEND}]
    (balancer,) = recorder.of_type('oci:NetworkLoadBalancer/networkLoadBalancer:NetworkLoadBalancer')
    families = set(str(balancer.inputs['nlbIpVersion']).split('_AND_'))
    backend_sets = {it.inputs['name']: it for it in declared if it.typ == BACKEND_SET}
    backed = Counter(it.inputs['backendSetName'] for it in declared if it.typ == BACKEND)

    served: set[tuple[int, str]] = set()
    for listener in (it for it in declared if it.typ == LISTENER):
        backend_set = backend_sets[listener.inputs['defaultBackendSetName']]
        assert family_of(backend_set) == family_of(listener), listener.name
        assert backed[backend_set.inputs['name']] == 3, listener.name
        served.add((int(listener.inputs['port']), family_of(listener)))

    # The ports are the censuses', so an empty fleet cannot pass this.
    assert forwarded_ports(declared) == {*conventions.MANAGEMENT_PORTS, *(row.port for row in balancer_rows())}
    assert served == set(product(forwarded_ports(declared), families))


@pytest.mark.asyncio
async def test_moving_a_management_port_renames_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name is an identity in state and, for a backend set or a listener, immutable on the balancer.

    The census lets a port's number be edited (`ManagementPorts`), so a name
    spliced from the number would turn that edit into a delete and a create of
    the cluster endpoint's backend sets and listeners -- the stable address
    the management APIs are reached on. Named after the field, the edit
    changes inputs and no name.
    """
    census = conventions.MANAGEMENT_PORTS
    moved = conventions.ManagementPorts(*(port + 1 for port in census))
    declared = await declared_per_port(census, monkeypatch)
    redeclared = await declared_per_port(moved, monkeypatch)

    # The edit reached the declarations; without it, equal names prove nothing.
    rows = {row.port for row in balancer_rows()}
    assert forwarded_ports(declared) == {*census, *rows}
    assert forwarded_ports(redeclared) == {*moved, *rows}
    assert every_name(redeclared) == every_name(declared)
    # Unchanged is not enough: an index is as stable as a field. Each name
    # carries the field or the row of the port it serves, and the family
    # after it on any family but IPv4's.
    for it in declared:
        named = it.inputs.get('backendSetName') or it.inputs.get('defaultBackendSetName') or it.inputs['name']
        field = named.removesuffix('-ipv6')
        assert field in forwarded_names(), it.name
        assert f'-{named}' in it.name, it.name
    # And the name on the balancer is the field itself, or the field and the family.
    assert {it.inputs['name'] for it in declared if it.typ in {BACKEND_SET, LISTENER}} == {
        *forwarded_names(),
        *(f'{field}-ipv6' for field in forwarded_names()),
    }


@pytest.mark.asyncio
async def test_a_balancer_row_yields_a_listener_and_a_backend_set_per_family_named_after_the_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named after the row and never its number, as the management ports are after their field.

    Each listener of a row answers on the row's port and forwards to the
    row's backend set of its own family.
    """
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    listeners = {it.inputs['name']: it for it in declared if it.typ == LISTENER}
    backend_sets = {it.inputs['name']: it for it in declared if it.typ == BACKEND_SET}

    assert balancer_rows()
    for row in balancer_rows():
        for name, family in ((row.name, 'IPV4'), (f'{row.name}-ipv6', 'IPV6')):
            listener, backend_set = listeners[name], backend_sets[name]
            assert int(listener.inputs['port']) == row.port, name
            assert listener.inputs['defaultBackendSetName'] == name, name
            assert family_of(listener) == family_of(backend_set) == family, name


#: A raw port at the balancer served on UDP alone, which no census row is
#: today.
UDP_ONLY = Port('udp-only', 3478, conventions.Transports.UDP, internet=Balancer())


@pytest.fixture
def with_udp_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The census with `UDP_ONLY` added."""
    monkeypatch.setattr(
        conventions.routes, 'EXPOSURES', {**conventions.routes.EXPOSURES, 'udp-only': Exposure(ports=(UDP_ONLY,))}
    )


@pytest.mark.usefixtures('with_udp_only')
@pytest.mark.asyncio
async def test_a_set_the_node_answers_checks_its_port_and_every_other_asks_the_node_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A health check reads the thing its layer chooses among (architecture.md §3.2).

    A management port ends at a listener of the node's own, so its set checks
    that port over TCP and states that it fails closed. Every other port is
    handed on to a pod, so its set asks the node's Gateway the node check, on
    the Gateways' `http` port, and fails open, the added row's set among them.
    """
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    backend_sets = {str(it.inputs['name']): it for it in declared if it.typ == BACKEND_SET}
    management = dict(management_ports())

    # Both halves of the partition are populated, the added row among them.
    assert {name.removesuffix('-ipv6') for name in backend_sets} == forwarded_names()
    assert UDP_ONLY.name in forwarded_names()
    assert set(management) < forwarded_names()
    for name, backend_set in backend_sets.items():
        checker = backend_set.inputs['healthChecker']
        field = name.removesuffix('-ipv6')
        if field in management:
            assert checker == {'protocol': 'TCP', 'port': management[field]}, name
            assert backend_set.inputs['isFailOpen'] is False, name
        else:
            assert checker['protocol'] == 'HTTP', name
            assert checker['port'] == conventions.GATEWAY_PORTS.http, name
            assert checker['urlPath'] == conventions.NODE_CHECK_PATH, name
            assert backend_set.inputs['isFailOpen'] is True, name


#: A raw port of each front, and one on a home Gateway alone: the balancer
#: forwards the first and nothing of the other three.
EACH_FRONT = {
    'at-the-balancer': Exposure(
        ports=(Port('at-the-balancer', 4001, conventions.Transports.TCP, internet=Balancer()),)
    ),
    'dedicated': Exposure(ports=(Port('dedicated', 4002, conventions.Transports.TCP, internet=Dedicated()),)),
    'site-forwarded': Exposure(
        ports=(Port('site-forwarded', 4003, conventions.Transports.TCP_AND_UDP, internet=SiteForward()),)
    ),
    'at-home': Exposure(ports=(Port('at-home', 4004, conventions.Transports.TCP, lan=Vip('at-home')),)),
}


@pytest.mark.asyncio
async def test_the_balancer_forwards_a_raw_port_whose_front_it_is_and_no_other(monkeypatch: pytest.MonkeyPatch) -> None:
    """A port at the dedicated node's address, through the site's forward, or on a home Gateway alone has no listener.

    A listener for one would forward to three nodes, none of which answers on
    its port at the address the balancer reaches it on. What the balancer
    forwards beyond the management and Gateway ports is the one raw port
    whose front it is.
    """
    monkeypatch.setattr(conventions.routes, 'EXPOSURES', EACH_FRONT)
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    names = {str(it.inputs['name']) for it in declared if it.typ in {BACKEND_SET, LISTENER}}
    cluster_ports = {*conventions.MANAGEMENT_PORTS, *conventions.GATEWAY_PORTS}
    cluster_names = {*conventions.ManagementPorts._fields, *conventions.GatewayPorts._fields}

    assert forwarded_ports(declared) - cluster_ports == {4001}
    assert {name.removesuffix('-ipv6') for name in names} - cluster_names == {'at-the-balancer'}
    assert {'at-the-balancer', 'at-the-balancer-ipv6'} <= names


@pytest.mark.asyncio
async def test_the_listener_protocol_follows_the_rows_transports(monkeypatch: pytest.MonkeyPatch) -> None:
    """A port served on TCP and UDP is one listener carrying both (OCI: Managing listeners).

    A listener of TCP alone would leave the UDP half of such a port -- the
    syncthing protocol's -- answered by nothing on the balancer.
    """
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    protocols = {it.inputs['name']: it.inputs['protocol'] for it in declared if it.typ == LISTENER}
    expected = {conventions.Transports.TCP: 'TCP', conventions.Transports.TCP_AND_UDP: 'TCP_AND_UDP'}

    # Both kinds the census holds are exercised, or the case says nothing of one.
    assert {row.transports for row in balancer_rows()} == set(expected)
    for row in balancer_rows():
        assert protocols[row.name] == protocols[f'{row.name}-ipv6'] == expected[row.transports], row.name
    for field in conventions.ManagementPorts._fields:
        assert protocols[field] == protocols[f'{field}-ipv6'] == 'TCP', field


@pytest.mark.usefixtures('with_udp_only')
@pytest.mark.asyncio
async def test_a_row_served_on_udp_alone_yields_a_udp_listener_on_each_family(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its sets ask the node check like every set the node hands on, so nothing about its transport is refused."""
    declared = await declared_per_port(conventions.MANAGEMENT_PORTS, monkeypatch)
    listeners = {str(it.inputs['name']): it for it in declared if it.typ == LISTENER}

    for name in (UDP_ONLY.name, f'{UDP_ONLY.name}-ipv6'):
        assert listeners[name].inputs['protocol'] == 'UDP', name
        assert int(listeners[name].inputs['port']) == UDP_ONLY.port, name
