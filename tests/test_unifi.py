"""The cluster's network on the gateway and the rules around it, against mocks.

Firewall rules are the worst thing to review from a diff: the interesting
properties are relationships between rules — which one is evaluated first,
which one names a moving target, which one is missing — and none of those are
visible in a rendered resource. So the suite asserts them directly:

-   the census is *exactly* the design's, because a custom policy on a pair
    it orders that nobody declared is drift and a rule declared beyond the
    census is the same thing arriving the other way;
-   the drop is preceded by its allow, and both precede the predefined
    policies of the pair, which is the difference between a tightened VLAN
    and a severed television — and on the way *into* the cluster zone the
    order is the other way round, the IoT drop ahead of the zone-wide allow
    that would otherwise answer for it;
-   the replies to what the cluster opens pass the drops of the way back, and
    what the IoT VLAN opens does not: both are read off the declared policies
    in rank, as the pair evaluates them;
-   the home opens nothing to an overlay address, and answers what a member
    opened into it;
-   the PS4 is refused DNS everywhere but to the home's networks over IPv4,
    and that is all that is refused, to it alone;
-   a policy is made after the one ranked ahead of it, so no apply leaves a
    drop or a refusal in force without the allow in front of it;
-   the pool is named through address groups and never as a literal;
-   no policy hands a subnet to a field that takes single addresses: the
    provider refuses it at preview, which no mock does;
-   the IoT rules are sourced from the IoT VLAN alone, by the controller's
    network object and so whichever of the VLAN's prefixes a device sends
    from, not from the internal zone at large, which is what keeps the rest
    of the internal side's own access to the cluster intact;
-   what the gateway routes onto the IoT VLAN, which that object does not
    hold, meets a drop of its own on both pairs;
-   the cluster VLAN is a network object with no DHCP server, alone in a zone
    of its own, and everything that names the worker names that zone;
-   the peer's IPv4 forward exists only once the application runs on the
    worker;
-   the home site's front is open in both families — to the worker's IPv4
    address on v4 and to the whole cluster zone on v6 — and so is the ssh of
    each host the internet reaches, at the host; dynamic DNS lives outside the
    controller;
-   an allow asks for its return leg wherever the controller lets it:
    everywhere but toward `External`, whose reverse pair already holds the
    controller's return-only policy, and toward `Gateway`, whose reply is the
    device's own traffic and admitted by the controller's predefined accept;
    a drop never asks for one, and neither does an allow that is a return leg
    itself;
-   no two rows open the same port and transport at the device's WAN
    address, so neither a forward nor the mapping this repository asks the
    gateway for takes the gateway's own overlay member off its port, or the
    other's;
-   the site's gateway settings, adopted, never hand the provider an input
    it refuses on this controller, and every other input is owned or
    ignored;
-   the provider release the console-held UPnP opt-in answers is the one
    pinned, the tripwire of that layer.

No controller is contacted: the boundary is Pulumi's mock monitor, which
answers the zone and network lookups and hands back the inputs each resource
was given.
"""

import inspect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Interface, IPv6Address, ip_address, ip_network
from itertools import pairwise, product
from pathlib import Path
from typing import Any, Literal

import invented_hosts
import pulumi
import pulumi_unifi as unifi_provider
import pytest
import pytest_asyncio
import yaml
from mock_monitor import declaring, run_with
from unifi_controller import NETWORK_LOOKUP, ZONE_LOOKUP, Controller, zone_id

import kluster.components.gateway.unifi as unifi
from kluster import conventions
from kluster.components import talos
from kluster.providers import unifi_zone_policy_order

NAME = 'kluster'
API_URL = 'https://gateway.invalid'
API_KEY = 'unifi-api-key'
SITE = 'default'


@pytest_asyncio.fixture(autouse=True)
async def mocks() -> Controller:
    pulumi.runtime.set_all_config({f'kluster:{unifi.API_KEY}': API_KEY})
    return await run_with(Controller(site=SITE), stack='physical')


POLICY = 'unifi:index/firewallZonePolicy:FirewallZonePolicy'
ORDER = 'pulumi-python:dynamic/unifi_zone_policy_order:ZonePolicyOrder'
FORWARD = 'unifi:index/portForward:PortForward'
RESERVATION = 'unifi:index/user:User'
SETTINGS = 'unifi:index/settingUsg:SettingUsg'

#: What every IoT rule is sourced from: the VLAN's network object.
IOT = conventions.gateway.UNIFI_NETWORK_IOT_ID


def _policy_pairs(mocks: Controller) -> dict[str, tuple[str, str]]:
    """Each declared zone policy's id, and the zone pair it is declared on."""
    return {
        f'{name}_id': (inputs['source']['zoneId'], inputs['destination']['zoneId'])
        for name, inputs in mocks.by_name(POLICY).items()
    }


async def _holds_its_own_family(group: unifi_provider.FirewallGroup) -> None:
    """A group's every member is a network of the family its type holds.

    A v4 CIDR quietly accepted into the v6 group would produce a rule that
    matches nothing and reads as if it matches everything.
    """
    kind = await group.type.future()
    assert kind is not None
    family = {'address-group': 4, 'ipv6-address-group': 6}[kind]
    members = await group.members.future()
    assert members
    assert {ip_network(member).version for member in members} == {family}


def build(
    static_hosts: Mapping[str, IPv4Address | IPv6Address] | None = None,
    *,
    peer_on_worker: bool = True,
) -> unifi.SiteFirewall:
    """The whole census, with the application on the worker."""
    return unifi.SiteFirewall(
        NAME,
        api_url=API_URL,
        site=SITE,
        peer_on_worker=peer_on_worker,
        static_hosts={} if static_hosts is None else static_hosts,
    )


@pytest.mark.asyncio
async def test_the_census_is_exactly_the_designed_set(mocks: Controller) -> None:
    """Nothing beyond the census, and nothing missing from it.

    The design's sentence is that a custom policy on a census pair that is
    not a row of the census is drift; this is that sentence as an assertion,
    in the one direction a program can make it — that the program declares the
    census and stops there. The other direction is the order's own refusal
    (`test_unifi_zone_policy_order.py`).
    """
    async with declaring():
        with invented_hosts.standing_in():
            build()
            declared_census = unifi.census()

    by_type = {typ: sorted(mocks.names(typ)) for typ in mocks.types}

    # Every policy is placed by exactly one order resource, the one for its
    # own zone pair, and an order places nothing that is not declared: a
    # policy whose position is whatever creation produced is a policy the
    # design does not actually own. The exception is a pair shared with the
    # console, which has no order: one there would refuse what stands on it.
    pairs = _policy_pairs(mocks)
    orders = mocks.by_name(ORDER)
    placed = [policy for inputs in orders.values() for policy in inputs['policy_ids']]
    shared = [
        f'{NAME}-{policy.key}_id'
        for row in declared_census
        if isinstance(row, unifi.Pair) and row.order is None
        for policy in row.policies
    ]
    assert sorted([*placed, *shared]) == sorted(pairs)
    for name, inputs in orders.items():
        assert {pairs[policy] for policy in inputs['policy_ids']} == {
            (inputs['source_zone_id'], inputs['destination_zone_id'])
        }, name
    # One network and one zone, both the cluster's: the pool is deliberately
    # neither, and no other network on the site is this program's to declare.
    assert len(by_type['unifi:index/network:Network']) == 1
    assert len(by_type['unifi:index/firewallZone:FirewallZone']) == 1
    # A forward per forward row, the conditional forward's condition met, the
    # site's settings once for the port-mapping row, and a client per
    # reservation row: the device's forwards, settings and reservations are
    # the census's, and nothing else.
    assert by_type.get(FORWARD, []) == sorted(
        f'{NAME}-{row.key}' for row in declared_census if isinstance(row, unifi.Forward)
    )
    assert by_type.get(SETTINGS, []) == [
        f'{NAME}-{row.key}' for row in declared_census if isinstance(row, unifi.PortMapping)
    ]
    assert by_type.get(RESERVATION, []) == sorted(
        f'{NAME}-{row.key}' for row in declared_census if isinstance(row, unifi.Reservation)
    )
    assert 'unifi:index/dnsRecord:DnsRecord' not in by_type
    assert 'unifi:index/dynamicDns:DynamicDns' not in by_type


@pytest.mark.asyncio
@pytest.mark.parametrize('peer_on_worker', [True, False])
async def test_every_address_group_is_named_by_a_declared_policy(mocks: Controller, peer_on_worker: bool) -> None:
    """A group exists because a rule names it, so none sits on the controller naming nothing.

    Checked with the conditional row absent too: a group only a conditional
    row named would otherwise outlive it.
    """
    async with declaring():
        build(peer_on_worker=peer_on_worker)

    named = {
        side.get('ipGroupId')
        for inputs in mocks.by_name(POLICY).values()
        for side in (inputs['source'], inputs['destination'])
    }
    groups = {f'{name}_id' for name in mocks.names('unifi:index/firewallGroup:FirewallGroup')}
    assert groups
    assert groups <= named, sorted(groups - named)


@pytest.mark.asyncio
async def test_every_policy_is_declared_in_force(mocks: Controller) -> None:
    """A disabled policy is still on the census, still in its pair's order, and matches nothing.

    Every other case here reads a policy's shape — its zones, its sources, its
    rank — and a policy switched off keeps all of them. For a drop that is the
    worst way to be wrong: the carve-out reads as in force while the IoT VLAN
    keeps reaching whatever it was meant to be kept from.
    """
    async with declaring():
        build()

    policies = mocks.by_name('unifi:index/firewallZonePolicy:FirewallZonePolicy')

    # A loop is only a claim about what it visits. Which policies there are is
    # the census case's to pin; this one only refuses to pass by visiting none.
    assert policies, 'the build declared no zone policy'
    for name, inputs in policies.items():
        assert inputs.get('enabled') is True, name


@pytest.mark.asyncio
async def test_only_an_allow_away_from_external_and_the_gateway_asks_for_a_return_leg(mocks: Controller) -> None:
    """The return flag follows the action and the destination zone, because the controller's own return policy does.

    Every zone but `External` itself gets a predefined `External → <zone>`
    `Allow Return Traffic`, and the controller refuses a flagged allow to
    `External` for asking for a second one (Aetf/kluster-ops#709). So an
    allow to `External` that sets the flag fails the apply. An allow to
    `Gateway` is answered by the device's own traffic toward the WAN, which
    the controller's predefined chain accepts whole (Aetf/kluster-ops#881),
    so its flag would ask for a policy nothing needs on a pair the
    controller has not been read to take one on. Between the
    cluster zone and `Internal` the flag is the only thing that admits the
    reply, because the reverse pair is a predefined block, so an allow there
    without it admits a request and drops its answer. A drop has no answer
    to admit, and the controller's refusal of a flagged policy toward
    `External` was measured on allows only. An allow of return traffic alone
    is the other allow's answer, so it has no answer of its own to ask for.
    """
    async with declaring():
        build()

    policies = mocks.by_name(POLICY)
    # A loop is only a claim about what it visits; which policies there are is
    # the census case's to pin. This one refuses to pass with either half
    # unvisited.
    assert any(inputs['action'] == 'ALLOW' for inputs in policies.values()), 'the build declared no allow'
    assert any(inputs['action'] == 'BLOCK' for inputs in policies.values()), 'the build declared no drop'
    answered = {zone_id(unifi.ZONE_EXTERNAL), zone_id(unifi.ZONE_GATEWAY)}
    assert {inputs['destination']['zoneId'] for inputs in policies.values()} >= answered, (
        'the build declared no allow toward a zone whose reverse pair answers for it'
    )
    for name, inputs in policies.items():
        asks = (
            inputs['action'] == 'ALLOW'
            and inputs['destination']['zoneId'] not in answered
            and inputs['connectionStateType'] != 'RESPOND_ONLY'
        )
        assert inputs.get('autoAllowReturnTraffic') is (True if asks else None), name


@pytest.mark.asyncio
async def test_the_cluster_vlan_is_a_network_object_the_gateway_terminates() -> None:
    """The opposite decision from the pool, and the reason nodes are policeable.

    The pool is deliberately no object, because an object would fight the host
    routes the cluster advertises. The VLAN is one for the mirror-image reason:
    a subnet the controller has an object for is a subnet a policy can name,
    and the population sharing the untagged LAN has no object of its own.
    """
    firewall = build()

    # The controller spells the addressing as its own interface address plus
    # the prefix, so this field carries the gateway and the subnet at once.
    subnet = await firewall.network.subnet.future()
    assert subnet is not None
    assert IPv4Interface(subnet).ip == conventions.CLUSTER_VLAN.require_gateway()
    assert IPv4Interface(subnet).network == conventions.CLUSTER_VLAN.v4
    # `vlan-only` would describe a VLAN the gateway does not terminate, which
    # is a VLAN with no default route, no BGP peer and no zone.
    assert await firewall.network.purpose.future() == 'corporate'


@pytest.mark.asyncio
async def test_the_cluster_vlan_hands_out_no_leases() -> None:
    """Every node states its own address, so a lease is a second opinion.

    Three other places treat the worker's address as a constant — the FRR
    neighbor statement, the port forward and the node day 1's apid calls
    name — and a
    DHCP server on this VLAN is exactly the thing that could hand out a
    different one.
    """
    firewall = build()

    assert await firewall.network.dhcp_enabled.future() is False
    assert await firewall.network.dhcp_v6_enabled.future() is False
    # IPv6 is not switched off with it: the design's worker GUA is a SLAAC
    # address formed from what this network advertises, which needs the
    # delegated prefix and the router advertisements that carry it.
    assert await firewall.network.ipv6_ra_enable.future() is True


@pytest.mark.asyncio
async def test_the_cluster_vlan_takes_its_ipv6_from_the_delegated_prefix_within_a_range() -> None:
    """The network advertises a /64 of the delegated prefix, which /64 being the firmware's to assign."""
    firewall = build()

    assert await firewall.network.ipv6_interface_type.future() == 'pd'
    assert await firewall.network.ipv6_pd_interface.future() == 'wan'
    # The controller refuses a delegated network with no range, and reads each
    # bound as an address.
    start = IPv6Address(await firewall.network.ipv6_pd_start.future())
    stop = IPv6Address(await firewall.network.ipv6_pd_stop.future())
    assert start < stop


@pytest.mark.asyncio
async def test_the_cluster_sits_alone_in_a_zone_this_program_creates() -> None:
    """A zone of its own is what makes the nodes separately policeable.

    The stock zones are looked up because they are the controller's; this
    one is declared because it exists for the cluster. Membership is stated
    once, from the network — the controller takes the association from either
    end, and two ends managing it fight over it.
    """
    firewall = build()

    assert await firewall.network.firewall_zone_id.future() == f'{NAME}-zone_id'
    assert await firewall.zone.networks.future() is None


@pytest.mark.asyncio
async def test_the_new_zone_declares_the_egress_its_nodes_cannot_work_without() -> None:
    """The egress a new zone is given by default, declared rather than relied on.

    A zone the controller has just been told about reaches `External` through
    a predefined `Allow All Traffic`, so this policy opens nothing the default
    has not. It is declared because the cluster relies on it: a node's control
    plane is in a cloud region, and a node that cannot leave the site cannot
    join the cluster it is a member of.
    """
    firewall = build()

    assert await firewall.policies['cluster-egress'].action.future() == 'ALLOW'
    source = await firewall.policies['cluster-egress'].source.future()
    destination = await firewall.policies['cluster-egress'].destination.future()
    assert source is not None and destination is not None
    assert source.zone_id == f'{NAME}-zone_id'
    assert destination.zone_id == zone_id(unifi.ZONE_EXTERNAL)
    # The whole zone, both families and every protocol: what a node reaches on
    # the internet is not a decision the gateway is in a position to make.
    assert source.ips is None
    assert await firewall.policies['cluster-egress'].ip_version.future() == 'BOTH'
    assert await firewall.policies['cluster-egress'].protocol.future() == 'all'


@pytest.mark.asyncio
async def test_the_cluster_zone_talks_to_the_home_in_both_directions() -> None:
    """The two directions between the new zone and the stock internal one.

    Outward carries the recorded workload dependencies — the home-automation
    API among them — and inward is the trusted VLANs reaching the nodes
    directly. Both are whole-zone, both families, every protocol: what a node's
    workloads may call is decided where those workloads are declared, and
    narrowing it here would put that decision behind a gateway credential.
    """
    firewall = build()

    outward = firewall.policies['cluster-internal']
    assert await outward.action.future() == 'ALLOW'
    source = await outward.source.future()
    destination = await outward.destination.future()
    assert source is not None and destination is not None
    assert source.zone_id == f'{NAME}-zone_id'
    assert destination.zone_id == zone_id(unifi.ZONE_INTERNAL)
    assert source.ips is None and destination.ips is None

    inward = firewall.policies['internal-cluster']
    assert await inward.action.future() == 'ALLOW'
    source = await inward.source.future()
    destination = await inward.destination.future()
    assert source is not None and destination is not None
    assert source.zone_id == zone_id(unifi.ZONE_INTERNAL)
    assert destination.zone_id == f'{NAME}-zone_id'
    # No source literal: the carve-out is a separate drop ahead of it, not a
    # narrowing of this one, so that what it excludes is a rule of its own.
    assert source.ips is None

    for policy in (outward, inward):
        assert await policy.ip_version.future() == 'BOTH'
        assert await policy.protocol.future() == 'all'


@pytest.mark.asyncio
async def test_the_iot_vlan_is_carved_out_of_the_way_into_the_cluster() -> None:
    """The node subnet is what the LAN's least-trusted population loses.

    apid, the kubelet and the BGP session live on it, and every recorded
    IoT-originated dependency — a television reaching the media VIP, Home
    Assistant reaching the pool — targets the pool instead, so this drop
    severs nothing known. Sourced from the
    VLAN and not from the internal zone at large, or it would take the
    operator's own machines with it.
    """
    firewall = build()

    families = (
        (firewall.policies['iot-cluster-v4'], 'IPV4'),
        (firewall.policies['iot-cluster-v6'], 'IPV6'),
    )
    for policy, version in families:
        assert await policy.action.future() == 'BLOCK'
        assert await policy.ip_version.future() == version
        assert await policy.protocol.future() == 'all'
        source = await policy.source.future()
        destination = await policy.destination.future()
        assert source is not None and destination is not None
        assert source.zone_id == zone_id(unifi.ZONE_INTERNAL)
        assert source.network_ids == [IOT]
        assert source.ips is None
        # The whole zone on the far side: the node subnet *is* a network
        # object, so unlike the pool it needs no group to be named.
        assert destination.zone_id == f'{NAME}-zone_id'
        assert destination.ips is None
        assert destination.ip_group_id is None


@pytest.mark.asyncio
async def test_the_pinhole_lands_in_the_cluster_zone_rather_than_the_internal_one() -> None:
    """The rule targets the cluster zone whole (compiled onto `UBIOS_ALL_NETv6_br7`), not the internal one.

    A rule pointing at the internal zone would admit traffic into a zone the
    worker is not in; pinning a literal address would go stale on every ISP
    delegated prefix rotation. Targeting the cluster zone matches every host on
    the cluster VLAN across rotations without an apply.
    """
    firewall = build()

    assert 'peer-v6' in firewall.policies
    destination = await firewall.policies['peer-v6'].destination.future()
    assert destination is not None
    assert destination.zone_id == f'{NAME}-zone_id'
    assert destination.ips is None
    assert destination.ip_group_id is None


@pytest.mark.asyncio
async def test_the_pool_is_named_by_group_and_the_groups_are_single_family() -> None:
    """One subnet, two groups, because a group holds one address family.

    The consequence worth guarding is the failure mode: a v4 CIDR quietly
    accepted into the v6 group would produce a rule that matches nothing and
    reads as if it matches everything.
    """
    firewall = build()

    for group in (firewall.groups['pool-v4'], firewall.groups['pool-v6']):
        await _holds_its_own_family(group)

    for policy in (firewall.policies['iot-pool-v4'], firewall.policies['iot-pool-v6']):
        destination = await policy.destination.future()
        assert destination is not None
        # Through the group, never as a literal: the pool is not a network
        # object on the controller and never will be.
        assert destination.ip_group_id is not None
        assert not destination.ips


@pytest.mark.asyncio
async def test_only_the_media_vip_is_reachable_from_the_iot_vlan() -> None:
    """The firewall names the media VIP and no application.

    Which applications the IoT VLAN may consume is decided by attaching a
    route to the media Gateway. If any application address ever appeared
    here, that decision would have moved into the firewall and every
    membership change would become a gateway credential's problem.
    """
    firewall = build()

    for policy, vip in (
        (firewall.policies['iot-media-v4'], conventions.LAN_POOL.media_vip.v4),
        (firewall.policies['iot-media-v6'], conventions.LAN_POOL.media_vip.v6),
    ):
        assert await policy.action.future() == 'ALLOW'
        destination = await policy.destination.future()
        assert destination is not None
        assert destination.ips == [str(vip)]
        assert await policy.protocol.future() == 'tcp'


@pytest.mark.asyncio
async def test_every_pool_rule_is_sourced_from_the_iot_vlan_alone() -> None:
    """The drop must not reach the rest of the internal side.

    The home VLANs share the internal zone, so a rule that named the zone
    instead of the VLAN would cut the homelab host off from the cluster's own
    service addresses. The media allow names the VLAN as the drop does: a
    device sending from an address the drop holds and the allow does not
    would lose the media VIP.
    """
    firewall = build()

    for key in ('iot-media-v4', 'iot-pool-v4', 'iot-media-v6', 'iot-pool-v6'):
        source = await firewall.policies[key].source.future()
        assert source is not None
        assert source.network_ids == [IOT], key
        assert source.ips is None, key


@pytest.mark.asyncio
async def test_no_policy_hands_a_subnet_to_a_field_of_single_addresses(mocks: Controller) -> None:
    """Every `ips` entry, source or destination, is one address.

    The pinned provider validates each entry as a single IPv4 or IPv6 address
    and refuses the whole resource at preview when one is a CIDR; the mock
    monitor accepts anything. A subnet goes through its network object or an
    address group instead, and this holds that every policy the census
    declares, today's and the next one alike, keeps to that.
    """
    async with declaring():
        build()

    policies = mocks.by_name('unifi:index/firewallZonePolicy:FirewallZonePolicy')

    assert policies, 'the build declared no zone policy'
    checked = 0
    for name, inputs in policies.items():
        for side in ('source', 'destination'):
            entries: list[str] = inputs[side].get('ips') or []
            for entry in entries:
                try:
                    ip_address(entry)
                except ValueError:
                    pytest.fail(f'{name} {side}.ips holds {entry!r}, which is not one address')
                checked += 1
    # The census does carry literals — the media VIP, the worker's address —
    # so a pass that read no entry at all is a pass that checked nothing.
    assert checked, 'no policy carried an ips entry to check'


#: Each ordering resource, the zone pair it orders, and the policies it puts
#: ahead of that pair's predefined rules: every pair the census orders but
#: the inward one, which ranks its drops ahead of its allow — the reverse of the
#: pool pair — and has a case of its own below. For these the claim is one, and
#: it is the same for every one of them.
ORDERINGS = [
    ('iot-pool-order', zone_id(unifi.ZONE_INTERNAL), zone_id(unifi.ZONE_EXTERNAL)),
    ('peer-order', zone_id(unifi.ZONE_EXTERNAL), f'{NAME}-zone_id'),
    ('overlay-member-order', zone_id(unifi.ZONE_EXTERNAL), zone_id(unifi.ZONE_GATEWAY)),
    ('cluster-egress-order', f'{NAME}-zone_id', zone_id(unifi.ZONE_EXTERNAL)),
    ('cluster-internal-order', f'{NAME}-zone_id', zone_id(unifi.ZONE_INTERNAL)),
    ('internal-gateway-order', zone_id(unifi.ZONE_INTERNAL), zone_id(unifi.ZONE_GATEWAY)),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(('key', 'source', 'destination'), ORDERINGS)
async def test_a_pair_evaluates_its_declared_policies_before_its_predefined_ones(
    mocks: Controller, key: str, source: str, destination: str
) -> None:
    """Order is declared rather than inherited from creation order.

    Every pair carries a predefined accept or deny of its own, and it would
    otherwise answer first -- which makes a declared policy behind it a
    resource that changes nothing. None of this is observable in the policy
    resources themselves, which is why it is asserted here.
    """
    async with declaring():
        order = build().orders[key]
    on_pair = {policy for policy, pair in _policy_pairs(mocks).items() if pair == (source, destination)}

    placed = await order.policy_ids.future()
    assert on_pair
    assert placed is not None
    assert set(placed) == on_pair
    assert await order.source_zone_id.future() == source
    assert await order.destination_zone_id.future() == destination


@pytest.mark.asyncio
async def test_the_iot_drop_precedes_the_allow_that_would_otherwise_answer_for_it() -> None:
    """Inward, the order is the reverse of the pool pair's, and it has to be.

    On the pool pair the enumerated allow comes first because the drop behind
    it is the broad one. Here the broad rule is the *allow* — the whole
    internal zone into the cluster — so a drop declared after it never
    matches, and the carve-out reads as if it were in force while the IoT
    VLAN keeps reaching apid.
    """
    firewall = build()

    order = firewall.orders['internal-cluster-order']
    assert await order.policy_ids.future() == [
        f'{NAME}-cluster-replies_id',
        f'{NAME}-iot-cluster-v4_id',
        f'{NAME}-iot-cluster-v6_id',
        f'{NAME}-iot-routed-cluster-v6_id',
        f'{NAME}-internal-cluster_id',
    ]
    assert await order.source_zone_id.future() == zone_id(unifi.ZONE_INTERNAL)
    assert await order.destination_zone_id.future() == f'{NAME}-zone_id'


@dataclass(frozen=True)
class Packet:
    """A packet entering a pair, as far as the census's policies tell one from another."""

    family: str
    #: The network object or the address group that holds its source, or the
    #: MAC it was sent from; `None` for a source no policy names.
    source: str | None
    #: Whether connection tracking holds it as part of a connection the other
    #: side opened. Anything else is a new connection or an invalid packet.
    answers: bool
    #: The address group that holds its destination, for a case about one part
    #: of the far zone; `None` for a case about the whole of it.
    destination: str | None = None
    #: The transport and the port it goes to; `None` for a case about every one.
    transport: str | None = None
    port: int | None = None


def _sources(inputs: Mapping[str, Any]) -> set[str]:
    """The network objects, the address group and the MACs a policy's source names."""
    source = inputs['source']
    return {
        *source.get('networkIds', ()),
        *source.get('clientMacs', ()),
        *filter(None, [source.get('ipGroupId')]),
    }


def _matches(inputs: Mapping[str, Any], packet: Packet) -> bool:
    """Whether a policy applies to a packet.

    For a packet to the whole far zone, a drop narrowed there counts as
    covering the zone and an allow narrowed there as covering nothing, so that
    a narrow row never reads as a safe one. For a packet to one address group,
    a policy narrowed to anything else does not apply. An allow narrowed by
    protocol or port covers nothing, whichever packet it is asked about. For a
    packet of one transport to one port, a drop or a refusal of both is not
    narrowed by them, and one of another transport or port does not apply.
    """
    if inputs['ipVersion'] not in ('BOTH', packet.family):
        return False
    if inputs['connectionStateType'] == 'RESPOND_ONLY' and not packet.answers:
        return False
    if (named := _sources(inputs)) and packet.source not in named:
        return False
    if packet.transport is not None and packet.transport not in TRANSPORTS[inputs['protocol']]:
        return False
    far_side = inputs['destination']
    if inputs['action'] == 'ALLOW' and (inputs['protocol'] != 'all' or far_side.get('port')):
        return False
    narrowing = {key for key in ('ipGroupId', 'ips', 'port') if far_side.get(key)}
    if packet.port is not None and 'port' in narrowing:
        if far_side['port'] != packet.port:
            return False
        narrowing.remove('port')
    if not narrowing:
        return True
    if packet.destination is not None:
        return far_side.get('ipGroupId') == packet.destination
    return inputs['action'] != 'ALLOW'


def _verdict(ranked: Sequence[Mapping[str, Any]], packet: Packet) -> str | None:
    """The action of the first policy that applies; `None` hands it to the pair's predefined policies."""
    return next((inputs['action'] for inputs in ranked if _matches(inputs, packet)), None)


def _ranked(mocks: Controller) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Each pair's declared policies, in the rank its order gives them, and the one policy of a pair that has none."""
    policies = mocks.by_name(POLICY)
    alone = {(inputs['source']['zoneId'], inputs['destination']['zoneId']): [inputs] for inputs in policies.values()}
    return alone | {
        (inputs['source_zone_id'], inputs['destination_zone_id']): [
            policies[policy.removesuffix('_id')] for policy in inputs['policy_ids']
        ]
        for inputs in mocks.by_name(ORDER).values()
    }


@pytest.mark.asyncio
async def test_a_reply_to_what_the_cluster_opens_survives_the_drops_of_the_way_back(mocks: Controller) -> None:
    """An allow out of the cluster is an allow only if its answer comes back.

    The answer enters the reverse pair, and it is the pair's rank that decides
    it: a stateless drop ranked ahead of the controller's `(Return)` takes the
    reply to a request the census admitted. So every source the reverse pair
    names is asked about, in each family, against the policies in rank. The
    reply passes by being answered first or by no drop matching it.
    """
    async with declaring():
        build()

    ranked = _ranked(mocks)
    cluster = f'{NAME}-zone_id'
    allows = [
        pair
        for pair, policies in ranked.items()
        if pair[0] == cluster and any(inputs['action'] == 'ALLOW' for inputs in policies)
    ]
    # A loop is only a claim about what it visits: the case is about a way
    # back that holds a drop, and at least one must.
    assert any(
        inputs['action'] == 'BLOCK'
        for source, destination in allows
        for inputs in ranked.get((destination, source), [])
    ), 'no way back out of the cluster holds a drop'
    for source, destination in allows:
        way_back = ranked.get((destination, source), [])
        for named in {None, *(it for inputs in way_back for it in _sources(inputs))}:
            for family in ('IPV4', 'IPV6'):
                reply = Packet(family=family, source=named, answers=True)
                assert _verdict(way_back, reply) != 'BLOCK', (source, destination, reply)


@pytest.mark.asyncio
async def test_the_iot_vlan_opens_nothing_into_the_cluster_past_the_replies(mocks: Controller) -> None:
    """The row that lets replies through is whole-zone and ahead of the drops, so its state match is the carve-out.

    Without it that row is an allow of everything from the internal zone,
    ranked first, and the drops behind it match nothing.
    """
    async with declaring():
        build()

    ranked = _ranked(mocks)[zone_id(unifi.ZONE_INTERNAL), f'{NAME}-zone_id']

    for family in ('IPV4', 'IPV6'):
        assert _verdict(ranked, Packet(family=family, source=IOT, answers=False)) == 'BLOCK', family
        assert _verdict(ranked, Packet(family=family, source=None, answers=False)) == 'ALLOW', family


@pytest.mark.asyncio
async def test_what_is_routed_onto_the_iot_vlan_reaches_neither_the_cluster_nor_the_pool(mocks: Controller) -> None:
    """A device behind a router on the VLAN sends from a prefix the VLAN's network object does not hold.

    The gateway routes the replies back to it, so without a drop of its own
    it opens connections the VLAN's devices may not.
    """
    async with declaring():
        firewall = build()

    group = firewall.groups['iot-routed-v6']
    await _holds_its_own_family(group)
    assert await group.members.future() == [str(prefix) for prefix in conventions.IOT_VLAN.routed_v6]
    packet = Packet(family='IPV6', source=f'{NAME}-iot-routed-v6_id', answers=False)
    ranked = _ranked(mocks)
    for destination in (f'{NAME}-zone_id', zone_id(unifi.ZONE_EXTERNAL)):
        assert _verdict(ranked[zone_id(unifi.ZONE_INTERNAL), destination], packet) == 'BLOCK', destination


@pytest.mark.asyncio
async def test_home_assistant_reaches_the_whole_pool_ahead_of_the_iot_drops(mocks: Controller) -> None:
    """Its integrations reach every VIP, raw or proxied, while the rest of its VLAN meets the drop.

    The allow is sourced from Home Assistant's own address and nothing else,
    so the VLAN it shares with untrusted devices is not widened with it; and
    it ranks ahead of every drop, since a drop ranked first answers its
    packets before the allow is reached. The address is a bare literal: the
    source's `ips` holds single addresses, as the destination's does.
    """
    async with declaring():
        build()

    ranked = _ranked(mocks)[zone_id(unifi.ZONE_INTERNAL), zone_id(unifi.ZONE_EXTERNAL)]
    drops = [rank for rank, inputs in enumerate(ranked) if inputs['action'] == 'BLOCK']
    assert drops
    home_assistant = conventions.HOME_ASSISTANT
    for family, address, pool in (
        ('IPV4', str(home_assistant.v4), 'pool-v4'),
        ('IPV6', str(home_assistant.v6), 'pool-v6'),
    ):
        # The bare address: the provider's plan-time validator refuses a prefix in `ips`.
        allows = [
            rank
            for rank, inputs in enumerate(ranked)
            if inputs['action'] == 'ALLOW' and inputs['source'].get('ips') == [address]
        ]
        assert len(allows) == 1, family
        inputs = ranked[allows[0]]
        assert allows[0] < min(drops), family
        assert inputs['ipVersion'] == family
        assert inputs['protocol'] == 'all'
        assert not _sources(inputs)
        assert inputs['destination'].get('ipGroupId') == f'{NAME}-{pool}_id'
        assert not inputs['destination'].get('port')


@pytest.mark.asyncio
async def test_the_home_opens_nothing_to_an_overlay_address_and_answers_what_a_member_opened(
    mocks: Controller,
) -> None:
    """A new connection is refused and not dropped, a reply passes, and nothing else on the pair is touched.

    A reply is what carries the overlay's tunnel and the runs that dial the
    resolvers, and a refusal ranked ahead of it would end both. The pair also
    carries the home's own way to the internet.
    """
    async with declaring():
        firewall = build()

    group = firewall.groups['overlay-v4']
    await _holds_its_own_family(group)
    members = [ip_network(member) for member in await group.members.future() or []]
    for entry in conventions.overlay.ROSTER:
        assert any(entry.address in member for member in members), entry.name

    ranked = _ranked(mocks)[zone_id(unifi.ZONE_INTERNAL), zone_id(unifi.ZONE_EXTERNAL)]
    overlay = f'{NAME}-overlay-v4_id'
    for source in (None, IOT):
        opened = Packet(family='IPV4', source=source, answers=False, destination=overlay)
        reply = Packet(family='IPV4', source=source, answers=True, destination=overlay)
        assert _verdict(ranked, opened) == 'REJECT', source
        assert _verdict(ranked, reply) == 'ALLOW', source
        for answers in (False, True):
            elsewhere = Packet(family='IPV4', source=source, answers=answers, destination='the internet')
            assert _verdict(ranked, elsewhere) is None, elsewhere


@pytest.mark.asyncio
async def test_the_ps4_asks_the_homes_resolvers_over_ipv4_and_no_other(mocks: Controller) -> None:
    """Everywhere else its DNS is refused at once, from either interface, and nothing but its DNS is.

    The resolvers block Sony's names for the PS4 by its IPv4 addresses, so
    IPv4 to the home's networks is the one way left open, and with it shut too
    the PS4 resolves no name at all. The pairs carry the whole home, so a row
    that lost its source would take DNS from every device.
    """
    async with declaring():
        build()

    ranked = _ranked(mocks)
    for far, family, transport in product(
        (unifi.ZONE_INTERNAL, unifi.ZONE_EXTERNAL, unifi.ZONE_GATEWAY), ('IPV4', 'IPV6'), ('tcp', 'udp')
    ):
        policies = ranked[zone_id(unifi.ZONE_INTERNAL), zone_id(far)]
        query = Packet(
            family=family,
            source=None,
            answers=False,
            destination='a resolver',
            transport=transport,
            port=unifi.DNS_PORT,
        )
        for other in (None, IOT):
            assert _verdict(policies, replace(query, source=other)) is None, (far, query, other)
        answered = (far, family) == (unifi.ZONE_INTERNAL, 'IPV4')
        for interface in conventions.PS4:
            asked = replace(query, source=interface.mac)
            assert _verdict(policies, asked) == (None if answered else 'REJECT'), (far, asked)
            assert _verdict(policies, replace(asked, port=443)) is None, (far, asked)


def test_a_pair_shared_with_the_console_holds_one_policy() -> None:
    """With no order nothing ranks one against another, and a policy that is replaced lands behind the rest."""
    first, second = (unifi.Policy(key, key, key, 'BLOCK', 'BOTH', 'all') for key in ('first', 'second'))
    _ = unifi.Pair(None, unifi.Zone.INTERNAL, unifi.Zone.INTERNAL, (first,))
    with pytest.raises(ValueError, match='shared with the console'):
        _ = unifi.Pair(None, unifi.Zone.INTERNAL, unifi.Zone.INTERNAL, (first, second))


@pytest.mark.asyncio
async def test_each_policy_waits_for_the_one_ranked_ahead_of_it(mocks: Controller) -> None:
    """The controller ranks a new policy last, so until the order is written a pair's rank is the order they were made in.

    A drop or a refusal made first answers for the allow in front of it, and
    stays in force alone where the controller then refuses that allow.
    """
    async with declaring():
        with invented_hosts.standing_in():
            firewall = build()
            census = unifi.census()

    pairs = [row for row in census if isinstance(row, unifi.Pair)]
    assert any(len(pair.policies) > 1 for pair in pairs), 'no pair of the census ranks one policy behind another'
    for pair in pairs:
        for ahead, behind in pairwise(pair.policies):
            waits = mocks.depends_on(f'{NAME}-{behind.key}', POLICY)
            assert await firewall.policies[ahead.key].urn.future() in waits, behind.key


def test_a_policy_naming_one_family_is_of_that_family_alone() -> None:
    """A group or a literal holds one family, so on a policy of the other, or of both, it matches nothing.

    Such a policy reads as narrowed to that address and narrows nothing in
    the family it does not hold, which for a drop is a hole and for an allow
    a rule that answers nothing.
    """
    home_assistant = conventions.HOME_ASSISTANT
    _ = unifi.Policy('fits', 'fits', 'fits', 'ALLOW', 'IPV4', 'all', source=home_assistant.v4)
    mismatched: tuple[Literal['IPV6', 'BOTH'], ...] = ('IPV6', 'BOTH')
    for version in mismatched:
        with pytest.raises(ValueError, match='names an IPv'):
            _ = unifi.Policy('x', 'x', 'x', 'ALLOW', version, 'all', source=home_assistant.v4)
        with pytest.raises(ValueError, match='names an IPv'):
            _ = unifi.Policy('x', 'x', 'x', 'ALLOW', version, 'all', destination=home_assistant.v4)
    with pytest.raises(ValueError, match='names an IPv'):
        _ = unifi.Policy('x', 'x', 'x', 'ALLOW', 'IPV4', 'all', destination=unifi.POOL_V6)
    with pytest.raises(ValueError, match='names an IPv'):
        _ = unifi.Policy('x', 'x', 'x', 'BLOCK', 'BOTH', 'all', source=unifi.IOT_ROUTED_V6)


def test_a_policy_that_names_a_network_is_of_one_family_and_names_one_whose_id_is_recorded() -> None:
    """A policy of both families would be rendered with the network's IPv6 set in the IPv4 rules, which no mock shows."""
    _ = unifi.Policy('fits', 'fits', 'fits', 'BLOCK', 'IPV6', 'all', source=conventions.IOT_VLAN)
    with pytest.raises(ValueError, match='both families'):
        _ = unifi.Policy('x', 'x', 'x', 'BLOCK', 'BOTH', 'all', source=conventions.IOT_VLAN)
    with pytest.raises(ValueError, match="'x' names the container network"):
        _ = unifi.Policy('x', 'x', 'x', 'BLOCK', 'IPV6', 'all', source=conventions.CONTAINER_VLAN)
    with pytest.raises(ValueError, match="'x' names the container network"):
        _ = unifi.Policy('x', 'x', 'x', 'ALLOW', 'IPV6', 'tcp', destination=conventions.CONTAINER_VLAN)


@pytest.mark.asyncio
async def test_the_pool_rules_are_declared_on_the_uplink_pair() -> None:
    """The pool sits in no zone ipset, so its traffic is classified as uplink.

    This is the one piece of measured device behavior the whole IoT half
    depends on. Declaring these rules on the internal-to-internal pair would
    produce resources that apply to nothing.
    """
    firewall = build()

    for policy in (
        firewall.policies['iot-media-v4'],
        firewall.policies['iot-media-v6'],
        firewall.policies['iot-pool-v4'],
        firewall.policies['iot-pool-v6'],
        firewall.policies['iot-routed-pool-v6'],
    ):
        source = await policy.source.future()
        destination = await policy.destination.future()
        assert source is not None and destination is not None
        assert source.zone_id == zone_id(unifi.ZONE_INTERNAL)
        assert destination.zone_id == zone_id(unifi.ZONE_EXTERNAL)


@pytest.mark.asyncio
async def test_both_halves_of_the_peer_flow_name_the_same_port_and_host() -> None:
    """The pinhole and the forward are one flow in two address families.

    A peer that reaches the same endpoint over IPv4 and IPv6 sees one
    participant; a mismatch between the two halves is invisible until a
    transfer is slow for reasons nobody can name.
    """
    firewall = build()

    assert 'peer-v6' in firewall.policies
    assert 'peer-v4' in firewall.forwards
    pinhole = await firewall.policies['peer-v6'].destination.future()
    assert pinhole is not None

    # The same port on both halves -- the provider hands the v6 side a number
    # and the v4 side a string, so each is read as the number it names.
    dst_port = await firewall.forwards['peer-v4'].dst_port.future()
    fwd_port = await firewall.forwards['peer-v4'].fwd_port.future()
    assert dst_port is not None
    assert fwd_port is not None
    assert pinhole.port is not None
    assert int(dst_port) == int(fwd_port) == int(pinhole.port)

    # The port and transports the census row states, on both halves.
    (peer,) = (row for row in conventions.routes.ports() if isinstance(row.internet, conventions.routes.SiteForward))
    assert int(dst_port) == peer.port
    protocol = {'tcp+udp': 'tcp_udp', 'tcp': 'tcp', 'udp': 'udp'}[peer.transports.value]
    assert await firewall.policies['peer-v6'].protocol.future() == protocol
    assert await firewall.forwards['peer-v4'].protocol.future() == protocol

    # The v4 half forwards to the worker's static LAN address; the v6 half
    # admits the cluster zone whole so delegated prefix rotations leave it in force.
    assert pinhole.zone_id == f'{NAME}-zone_id'
    assert pinhole.ips is None
    assert pinhole.ip_group_id is None
    assert pinhole.network_ids is None
    assert await firewall.policies['peer-v6'].ip_version.future() == 'IPV6'
    assert await firewall.forwards['peer-v4'].fwd_ip.future() == str(
        talos.STATIC_ADDRESSES[conventions.HOMELAB_NODE].address.ip
    )
    assert await firewall.forwards['peer-v4'].src_ip.future() == 'any'


#: The transports a row's protocol opens a port on; `all` opens one on each.
TRANSPORTS: Mapping[str, tuple[str, ...]] = {
    'tcp': ('tcp',),
    'udp': ('udp',),
    'tcp_udp': ('tcp', 'udp'),
    'all': ('tcp', 'udp'),
}


def _wan_openings(
    census: Sequence[unifi.Pair | unifi.Forward | unifi.PortMapping | unifi.Reservation],
) -> list[tuple[str, str, int | None]]:
    """Each port a row opens at the device's own WAN address: the key that opens it, the transport and the port.

    Those are the forwards, which take a port of that address and send it
    elsewhere; the mappings this repository asks the gateway's port-mapping
    service for, which do the same; and the allows from `External` to
    `Gateway`, which admit it to the device itself. A port of `None` is every
    port. Every row is read, a conditional one included, since a condition
    met later is the same collision arriving then.
    """
    openings: list[tuple[str, str, int | None]] = []
    for row in census:
        if isinstance(row, unifi.Forward):
            openings += [(row.key, transport, row.port) for transport in TRANSPORTS[row.protocol]]
        elif isinstance(row, unifi.PortMapping):
            openings += [
                (mapping.key, transport, mapping.port)
                for mapping in row.requested
                for transport in TRANSPORTS[mapping.protocol]
            ]
        elif isinstance(row, unifi.Pair) and (row.source, row.destination) == (unifi.Zone.EXTERNAL, unifi.Zone.GATEWAY):
            openings += [
                (policy.key, transport, policy.port)
                for policy in row.policies
                if policy.action == 'ALLOW'
                for transport in TRANSPORTS[policy.protocol]
            ]
    return openings


def test_no_two_rows_open_the_same_port_at_the_wan_address() -> None:
    """A port of the WAN address answers one row, so nothing sent elsewhere takes the gateway's overlay member off its port.

    The gateway's daemon holds the WAN address itself and binds the one port
    the WAN-local allow admits (`conventions.overlay.UDM_PORT`). A forward on
    the same port and transport would rewrite every packet to that port
    toward another host before the device's own socket saw it, and nothing
    would report it: the allow would read as in force while the member was
    relayed. Two forwards on one port is the same collision between hosts.

    The homelab host's mapping is held to it as well
    (`conventions.overlay.HOMELAB_PORT`), because the gateway's port-mapping
    daemon does not catch the collision: its in-use check reads the device's
    own sockets and the rules at the top of `PREROUTING`, and the
    controller's forwards sit in chains of their own. So a mapping on a
    forward's port would stand beside the forward with nothing refusing it.
    On the gateway's own port it would be refused, and the host's daemon
    would take the next port up, a working mapping on a port no reader
    names.
    """
    rows = unifi.census()
    openings = _wan_openings(rows)
    # A loop is only a claim about what it visits: the collisions this case
    # exists for are between an allow and what sends a port elsewhere, on one
    # transport, so both must be here, sharing one, the mapping among them.
    elsewhere = {row.key for row in rows if isinstance(row, unifi.Forward)} | {
        mapping.key for row in rows if isinstance(row, unifi.PortMapping) for mapping in row.requested
    }
    assert {key for key, _, _ in openings} >= elsewhere, 'a forward or a mapping opens nothing'
    assert {transport for key, transport, _ in openings if key in elsewhere} & {
        transport for key, transport, _ in openings if key not in elsewhere
    }, 'nothing sent elsewhere shares a transport with an allow to the gateway'

    for index, (key, transport, port) in enumerate(openings):
        for other, other_transport, other_port in openings[index + 1 :]:
            if key == other or transport != other_transport:
                continue
            assert port is not None and other_port is not None and port != other_port, (
                f'{key} and {other} both open {transport} {port or "every port"} at the WAN address'
            )


@pytest.mark.asyncio
async def test_the_peer_ports_forward_waits_for_the_application_to_run_on_the_worker() -> None:
    """With `peer_on_worker` off, the component declares no forward of the peer port (physical/gateway.md §4.2 rule 6).

    The IPv6 allow (`peer-v6`) is untouched by the flag: it targets the whole
    `cluster` zone rather than stealing the single WAN IPv4 port from another
    network.
    """
    async with declaring():
        firewall = build(peer_on_worker=False)

    assert 'peer-v4' not in firewall.forwards
    assert 'front-v4' in firewall.forwards
    assert 'peer-v6' in firewall.policies


@pytest.mark.asyncio
async def test_the_home_front_is_open_in_both_families_where_its_gateway_answers(mocks: Controller) -> None:
    """The forward targets the worker's IPv4 address and the IPv6 allow admits the cluster zone whole, on HTTPS.

    One family opened elsewhere, or not at all, is out for whoever has that
    family alone, and everybody else falls back to the other without a word.
    Scoping `front-v6` to the cluster zone rather than a literal GUA keeps it
    in force across ISP delegated prefix rotations without an apply.
    """
    async with declaring():
        firewall = build(peer_on_worker=False)

    forward = mocks.by_name(FORWARD)[f'{NAME}-front-v4']
    allow = mocks.by_name(POLICY)[f'{NAME}-front-v6']
    assert forward['fwdIp'] == str(conventions.HOMELAB_NODE_IPV4)
    assert allow['destination']['zoneId'] == f'{NAME}-zone_id'
    assert allow['destination'].get('ips') is None
    assert allow['destination'].get('ipGroupId') is None
    assert allow['destination'].get('networkIds') is None
    assert int(forward['dstPort']) == int(forward['fwdPort']) == int(allow['destination']['port'])
    assert int(forward['dstPort']) == conventions.GATEWAY_PORTS.https
    # The port is TCP's alone, in either family: the redirect's port and a UDP
    # listener are not opened with it.
    assert forward['protocol'] == allow['protocol'] == 'tcp'
    assert allow['ipVersion'] == 'IPV6'
    assert 'front-v6' in firewall.policies


@pytest.mark.asyncio
async def test_the_firewall_declares_no_unifi_dynamic_dns_entries(mocks: Controller) -> None:
    """Dynamic DNS is handled by `kluster-ddns` outside the controller, never by UniFi's `DynamicDns`."""
    async with declaring():
        with invented_hosts.standing_in():
            _ = build()

    assert mocks.by_name('unifi:index/dynamicDns:DynamicDns') == {}


@pytest.mark.asyncio
async def test_a_hosts_ssh_is_open_in_both_families_and_each_leads_to_the_host(mocks: Controller) -> None:
    """One port, the host's own number at both ends: a forward to its address, and an allow toward its network.

    The allow names the network and no address, so a new prefix from the
    internet provider leaves it in force.
    """
    async with declaring():
        with invented_hosts.standing_in():
            _ = build()

    forwards = mocks.by_name(FORWARD)
    policies = mocks.by_name(POLICY)
    for host in invented_hosts.SSH_HOSTS:
        assert host.internet_ssh is not None
        forward = forwards[f'{NAME}-ssh-{host.label}-v4']
        allow = policies[f'{NAME}-ssh-{host.label}-v6']
        assert forward['fwdIp'] == str(host.at.v4)
        assert (
            int(forward['dstPort']) == int(forward['fwdPort']) == int(allow['destination']['port']) == host.internet_ssh
        )
        assert forward['protocol'] == allow['protocol'] == 'tcp'
        assert allow['ipVersion'] == 'IPV6'
        assert allow['source']['zoneId'] == zone_id(unifi.ZONE_EXTERNAL)
        assert allow['destination']['zoneId'] == zone_id(unifi.ZONE_INTERNAL)
        assert allow['destination']['networkIds'] == [unifi.CONTROLLER_NETWORKS[host.at.network]]


@pytest.mark.asyncio
async def test_ssh_is_opened_to_the_hosts_that_set_internet_ssh_and_to_no_other() -> None:
    async with declaring():
        with invented_hosts.standing_in():
            firewall = build()

    opened = {key for key in (*firewall.forwards, *firewall.policies) if key.startswith('ssh-')}
    assert opened == {f'ssh-{host.label}-{family}' for host in invented_hosts.SSH_HOSTS for family in ('v4', 'v6')}


@pytest.mark.asyncio
async def test_no_host_ssh_entry_declares_no_empty_order_and_no_ssh_rules(mocks: Controller) -> None:
    """When no host sets `internet_ssh`, rule 10 declares no empty `host-ssh-order` pair and no ssh rules."""
    closed = tuple(host for host in invented_hosts.HOSTS if host.internet_ssh is None)
    assert closed

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.hosts, 'HOSTS', closed)
        async with declaring():
            firewall = build()

    assert 'host-ssh-order' not in firewall.orders
    assert f'{NAME}-host-ssh-order' not in mocks.by_name(ORDER)
    assert not any(key.startswith('ssh-') for key in firewall.forwards)
    assert not any(key.startswith('ssh-') for key in firewall.policies)


def test_two_hosts_on_one_port_of_the_home_are_refused() -> None:
    """IPv4 gives the home one address, where the second forward of a port would never be reached."""
    first, second, *_ = invented_hosts.SSH_HOSTS
    assert first.internet_ssh is not None
    other = conventions.hosts.Host('other', at=second.at, overlay=second.overlay, internet_ssh=first.internet_ssh)

    with pytest.raises(ValueError, match=f'{first.label} and other both take port {first.internet_ssh}'):
        _ = conventions.hosts.ssh_entries((first, other))


@pytest.mark.asyncio
async def test_every_roaming_hosts_home_interfaces_are_reserved_as_site_devices(mocks: Controller) -> None:
    """Every `RoamingHost` home `SiteDevice` has a matching DHCP reservation on the controller, and unrecorded networks are refused."""
    roaming_devices = [
        device
        for host in conventions.hosts.validated()
        if isinstance(host, conventions.hosts.RoamingHost)
        for device in host.home
    ]
    assert roaming_devices

    async with declaring():
        _ = build()

    users = mocks.by_name(RESERVATION).values()
    declared = {
        (user['mac'], user['fixedIp'], user['networkId'], user['allowExisting'], user['skipForgetOnDestroy'])
        for user in users
    }
    for device in roaming_devices:
        assert (
            device.mac,
            str(device.v4),
            unifi.CONTROLLER_NETWORKS[device.network],
            True,
            True,
        ) in declared

    with pytest.raises(ValueError, match='does not record'):
        _ = unifi.Reservation(
            key='off-recorded',
            name='off-recorded',
            note='unrecorded network',
            host=conventions.SiteDevice(
                network=conventions.CONTAINER_VLAN,
                v4=conventions.CONTAINER_VLAN.v4[10],
                mac='02:00:5e:00:00:99',
            ),
        )


#: The input of the site's gateway settings the pinned provider refuses on a
#: controller above 7.0 wherever it is configured (`ModifyPlan` of
#: `unifi_setting_usg`, filipowm/terraform-provider-unifi v1.1.0), as the
#: site's is.
GATED = 'multicastDnsEnabled'


@pytest.mark.asyncio
async def test_the_adopted_settings_never_hand_the_provider_an_input_it_refuses(mocks: Controller) -> None:
    """An adopted object's inputs are owned or ignored, and one the provider refuses is neither.

    An ignored input reaches the provider as configuration, at the value the
    import recorded, so the gated one would fail the settings' plan, and with
    it the whole `physical` plan. Every other input of the resource is the
    console's, ignored, or the census's, declared: one in neither is a field
    the next write sends at whatever the plan holds.
    """
    async with declaring():
        build()

    (settings,) = mocks.of_type(SETTINGS)
    ignored = set(mocks.options_of(settings.name, SETTINGS).ignoreChanges)
    declared = {key for key, value in settings.inputs.items() if value is not None}
    # Every input of the SDK's input type, by the name the engine knows it by.
    inputs = {
        str(vars(member.fget)['_pulumi_name'])
        for member in vars(unifi_provider.SettingUsgArgs).values()
        if isinstance(member, property)
    }
    assert GATED in inputs, 'the SDK no longer has the input, so nothing gates it'
    assert GATED not in ignored | declared
    assert ignored & declared == set()
    assert inputs - {GATED} == ignored | declared


#: The project file whose `packages:` block pins the bridged providers.
PROJECT_FILE = Path(__file__).parent.parent / 'Pulumi.yaml'

#: The `filipowm/unifi` release at which the provider's update of a network
#: was read to write the fields it does not model at zero: the reason the
#: server LAN's UPnP opt-in is held in the console (physical/gateway.md §4.2
#: rule 8).
ZEROING_READ_AT = ('filipowm/unifi', '1.1.0')


def test_the_console_held_opt_in_stands_on_the_provider_release_it_was_read_at() -> None:
    """The console-held layer's tripwire: a pin that moves off the release the zeroing was read at turns this red.

    The layer answers a defect of the provider, which a release may fix,
    and a bump that touches only the pin and its SDK previews empty, since
    nothing in the census updates a network. So the bump is held here
    until someone has read what an update of the server LAN's network sends
    at the new pin.
    """
    parameters = yaml.safe_load(PROJECT_FILE.read_text())['packages']['unifi']['parameters']

    assert tuple(parameters) == ZEROING_READ_AT, (
        f"the unifi provider is pinned at {parameters}, and the server LAN's UPnP opt-in is held in the "
        f'console because {ZEROING_READ_AT} writes the fields a network update does not model at zero. '
        'First read again the body an update of the Default network sends at the new pin (a run of the '
        'pinned engine and provider against a stand-in controller serving its recorded document): if it '
        'still zeroes them, move ZEROING_READ_AT; if it does not, remove the layer physical/gateway.md '
        '§4.2 rule 8 lists and declare the opt-in.'
    )


@pytest.mark.asyncio
async def test_the_controller_credential_is_an_api_key_on_a_bounded_provider(mocks: Controller) -> None:
    """A key of its own, on a provider built for these resources alone.

    Read off the wire rather than off the resource, because a provider's
    settings are serialized as strings and the strings are what the run
    carries.
    """
    async with declaring():
        build()

    settings = mocks.inputs_of(f'{NAME}-unifi')

    assert settings['apiUrl'] == API_URL
    assert settings['site'] == SITE

    key = settings['apiKey']
    assert isinstance(key, dict), 'the key is classified as a secret, so it is never plain text in state'
    assert key['value'] == API_KEY

    # No password and no user name: the API key is the whole credential, and
    # a local administrator's password would authenticate far more than this.
    assert 'password' not in settings
    assert 'username' not in settings


@pytest.mark.asyncio
async def test_an_empty_roll_declares_no_static_host() -> None:
    """The hosts' zone is DHCP-derived; a static entry is an exception.

    Every service is reached by its public name through the split-horizon
    rewrites, so a host entry here would be a second naming plane to keep in
    step with the first. Which entries there are is the stack program's census
    (`stacks.physical.GATEWAY_STATIC_HOSTS`); what this pins is that an empty
    roll declares nothing rather than falling back to one of the component's
    own.
    """
    assert build().static_hosts == {}


@pytest.mark.asyncio
async def test_a_static_host_is_typed_by_the_family_of_its_address() -> None:
    """The exception the census does not use, exercised so it works the day it is.

    The record type is the whole of what the component decides here, and it
    decides it from the address rather than from a second argument.
    """
    firewall = build(
        {
            'printer.home.arpa': IPv4Address('192.168.80.9'),
            'sensor.iot.home.arpa': IPv6Address('fd1a:665f:8bcb:90::9'),
        }
    )

    assert set(firewall.static_hosts) == {'printer.home.arpa', 'sensor.iot.home.arpa'}
    assert await firewall.static_hosts['printer.home.arpa'].type.future() == 'A'
    assert await firewall.static_hosts['printer.home.arpa'].record.future() == '192.168.80.9'
    assert await firewall.static_hosts['sensor.iot.home.arpa'].type.future() == 'AAAA'
    assert await firewall.static_hosts['sensor.iot.home.arpa'].record.future() == 'fd1a:665f:8bcb:90::9'


##
## The controller connection
##


@pytest.mark.asyncio
async def test_the_controller_key_is_read_where_the_provider_is_built() -> None:
    """The key that can rewrite the home\'s firewall reaches no signature.

    It authorizes changes to the site\'s policy and nothing in the program but
    the two sessions it opens has a use for it, so it is read at the line that
    builds the provider, as the order\'s provider reads it in its `configure`,
    rather than threaded through a signature (rfc-002 §8.1). What is still an
    argument is the endpoint: which address the controller answers on is a site
    fact the stack derives, not a credential.
    """
    firewall = build()
    assert await firewall.provider.api_key.future() == API_KEY
    assert 'api_key' not in inspect.signature(unifi.SiteFirewall.__init__).parameters
    assert 'api_key' not in inspect.signature(unifi.controller_provider).parameters


@pytest.mark.asyncio
async def test_whether_the_controller_is_verified_is_the_programs_decision(mocks: Controller) -> None:
    """The certificate check is an input the provider is always given.

    Omitted, the provider takes it from `UNIFI_INSECURE` in the environment of
    whoever runs the program, so one run would verify and the next would not,
    and no preview would show which. What the input is set to is the ruling
    `unifi.ALLOW_INSECURE` records, with why; this holds that the ruling, and
    not the runner, is what reaches the provider.
    """
    async with declaring():
        build()

    settings = mocks.inputs_of(f'{NAME}-unifi')

    assert 'allowInsecure' in settings, "omitted, the runner's environment decides"


@pytest.mark.asyncio
async def test_every_controller_resource_and_lookup_is_signed_by_it(mocks: Controller) -> None:
    """One provider, inherited by the whole subtree and by the zone lookups.

    The zone, the networks, the site's settings, the address groups, the
    policies, the port forward and the reservation are children of the
    component that built the provider, so each takes it from its parent
    rather than naming it. The zone lookups are
    invokes, which inherit only through a parent -- so they name one, and the
    provider they end up signing with is the same one.
    """
    async with declaring():
        _ = build()

    controller = [d for d in mocks.declared if d.typ.startswith('unifi:index/')]
    assert controller, 'the build declared no controller resources at all'
    for declaration in controller:
        assert f'{NAME}-unifi' in declaration.provider, f'{declaration.name} is not signed by the provider'
    assert f'{NAME}-unifi' in mocks.called_through(ZONE_LOOKUP)
    assert f'{NAME}-unifi' in mocks.called_through(NETWORK_LOOKUP)


@pytest.mark.asyncio
async def test_an_order_dials_the_controller_the_provider_dials(mocks: Controller) -> None:
    """An order is not signed by the provider, so it declares the same door itself.

    A dynamic resource takes nothing from a provider resource, so the address,
    the site and the certificate posture are its own inputs. They come from the
    arguments `SiteFirewall` builds its provider from and from the same
    `ALLOW_INSECURE`, so the two sessions cannot disagree about where the
    controller is or whether it is verified. The key is neither: it is read in
    the provider's `configure` and is no property of any resource.
    """
    async with declaring():
        build()

    orders = mocks.by_name(ORDER)
    settings = mocks.inputs_of(f'{NAME}-unifi')

    assert orders, 'the build declared no order'
    for name, inputs in orders.items():
        assert inputs['api_url'] == settings['apiUrl'], name
        assert inputs['site'] == settings['site'], name
        assert str(inputs['allow_insecure']).lower() == settings['allowInsecure'], name
        assert API_KEY not in str(inputs), name


def test_the_orders_session_opens_with_the_key_the_provider_is_built_with() -> None:
    """One key with two readers, each naming it, since a provider imports nothing above it.

    A difference is a run whose order fails to configure, for a key the stack
    never held.
    """
    assert unifi.API_KEY == unifi_zone_policy_order.API_KEY_CONFIG
