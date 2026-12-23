"""The overlay's roster and the network declared from it, asserted without Central.

Two things are checked here, and the rule program is neither of them: it arrives
as a parameter and has its own suite (`test_flow_rules.py`).

The roster is asserted as invariants, and here that is the *only* way. The
roster is static code, so nothing can break one of its invariants at runtime
that these cases did not already catch -- which is why the program itself checks
none of them (rfc-002 §10.2).

The declaration is asserted against the roster rather than against a fixture of
its own, because a member exists for one reason: an entry exists.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
from itertools import pairwise
from pathlib import Path
from typing import Any, final

import pulumi
import pulumi_zerotier as zerotier
import pytest
import pytest_asyncio
from mock_monitor import Declaration, Recorder, declaring, run_with

from kluster import conventions
from kluster.components import overlay as overlay_module

#: The name the `physical` stack declares the overlay under.
NAME = conventions.CLUSTER_NAME
NETWORK_ID = '0123456789abcdef'
API_TOKEN = 'a-central-token'

ROOT = Path(__file__).parent.parent

#: The project the `physical` stack runs in, as `Pulumi.yaml` names it, so the
#: fixture's URNs are the ones a run of the real program records.
PROJECT = re.findall(r'^name: (\S+)$', (ROOT / 'Pulumi.yaml').read_text(), re.MULTILINE)[0]

#: The ceremony, whose step 2 creates the gateway's member by a run targeted at
#: that member alone (physical/gateway.md §2.5).
CEREMONY = ROOT / 'docs' / 'physical' / 'gateway.md'

NETWORK = 'zerotier:index/network:Network'
MEMBER = 'zerotier:index/member:Member'


@final
@dataclass(frozen=True)
class Program:
    """A rule program that says nothing but which node address it was rendered over, for whom."""

    members: Sequence[str]

    def render(self, node_ids: Mapping[str, str]) -> str:
        return ''.join(f'# {name}\naccept ztsrc {node_ids[name]};\n' for name in self.members) + 'accept;\n'


#: The rule program the fixture hands the component. It is a sentinel rather
#: than the real thing: what these cases are about is that the component
#: carries what it is given, filled in with the node addresses of the members
#: it names and composed no further, and the program's own content is
#: `test_flow_rules.py`'s subject. It names a generated member, whose address
#: the component mints, and an enrolled one, whose address the roster records.
RULES = Program(members=(conventions.overlay.MEMBER_CI_DNS, conventions.overlay.MEMBER_HOMELAB))

#: The managed DNS the fixture hands the component, a sentinel for the same
#: reason as `RULES`: the case is that the network carries the object it was
#: given, and what the real one says is `test_conventions`' subject. Two
#: servers, so that a component keeping only the first is told apart from one
#: keeping the list.
DNS = conventions.overlay.ManagedDns(
    domain='handed.example', servers=(IPv4Address('192.0.2.1'), IPv4Address('192.0.2.2'))
)


class Central(Recorder):
    """The two identifiers Central computes: a node's identity, and the network's id."""

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'zerotier:index/identity:Identity':
            return {'identityId': f'{args.name}-node', 'publicKey': 'public', 'privateKey': 'private'}
        if args.typ == 'zerotier:index/network:Network':
            return {'networkId': NETWORK_ID}
        return {}


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def stack() -> Central:
    """The network declared once, the way the `physical` stack declares it."""
    pulumi.runtime.set_all_config({f'{PROJECT}:{overlay_module.API_TOKEN}': API_TOKEN})
    monitor = await run_with(Central(), stack='physical', project=PROJECT)
    async with declaring():
        _ = overlay_module.Overlay(
            NAME,
            network_id=NETWORK_ID,
            flow_rules=RULES,
            roster=conventions.overlay.ROSTER,
            managed_routes=conventions.overlay.MANAGED_ROUTES,
            dns=DNS,
        )
    return monitor


def fixture_declarations(stack: Central, prefix: str) -> list[Declaration]:
    """The fixture's overlay's own declarations whose type starts with `prefix`, which must be some.

    The module's recorder holds every overlay its cases declare, so a claim
    about the fixture's run reads the declarations under the fixture's name,
    which every child carries (style/pulumi.md).
    """
    ours = [d for d in stack.declared if d.typ.startswith(prefix) and d.name.startswith(f'{NAME}-')]
    assert ours, f'the fixture declared nothing typed {prefix}'
    return ours


##
## The roster
##


def test_every_member_is_named_identified_and_placed_exactly_once() -> None:
    """Three uniqueness rules, and each of them is a different collision.

    Two entries under one name would publish two `*.zt` records with the same
    label; two under one node id would declare two members of the same device,
    the second overwriting the first in Central; two at one address would leave
    a flow rule and a DNS record naming a machine that is not the one the
    reader meant.
    """
    names = [entry.name for entry in conventions.overlay.ROSTER]
    node_ids = [
        entry.node_id for entry in conventions.overlay.ROSTER if isinstance(entry, conventions.overlay.EnrolledMember)
    ]
    addresses = [entry.address for entry in conventions.overlay.ROSTER]

    assert len(set(names)) == len(names)
    assert len(set(node_ids)) == len(node_ids)
    assert len(set(addresses)) == len(addresses)


def test_every_enrolled_node_id_is_ten_hexadecimal_digits() -> None:
    """The shape a ZeroTier node identifier has, and the only guard on it.

    An enrolled id reaches the roster by being read off a device and typed in
    — step 2 of the bring-up ceremony does exactly that for the gateway — so a
    transcription slip is the realistic mistake, and Central answers one with a
    member that authorizes no device at all.
    """
    for entry in conventions.overlay.ROSTER:
        if isinstance(entry, conventions.overlay.EnrolledMember):
            assert re.fullmatch(r'[0-9a-f]{10}', entry.node_id), entry.name


def test_every_member_is_placed_inside_the_overlays_own_subnet() -> None:
    """An address outside it is not on this network at all.

    ZeroTier assigns statically out of the network's managed range, so an entry
    numbered outside it is one Central would reject — and, before that, one the
    confinement rules would name to no effect.
    """
    for entry in conventions.overlay.ROSTER:
        assert entry.address in conventions.overlay.SUBNET, entry.name


def gateway_faults(roster: Iterable[conventions.overlay.RosterEntry]) -> set[str]:
    """Which ways the gateway entries `roster` holds are wrong: `address`, `role`, or none.

    Two things the gateway's entry must say. The device's SSH, the
    controller's API and the next hop of the default route all derive
    from `conventions.overlay.UDM`, so an entry at any
    other address would point all three somewhere the member is not. And the
    gateway is infrastructure: an entry carrying the permissive default role
    would put the box every tunnel runs through on the same footing as a phone.
    """
    faults: set[str] = set()
    for entry in roster:
        if entry.name != conventions.overlay.MEMBER_UDM:
            continue
        if entry.address != conventions.overlay.UDM:
            faults.add('address')
        if entry.role != conventions.overlay.Role.INFRA:
            faults.add('role')
    return faults


def test_the_gateway_entry_is_infrastructure_at_the_address_every_client_dials() -> None:
    """`gateway_faults` over the roster as it stands, which carries the entry.

    The case below is what shows the check refuses a bad entry.
    """
    assert conventions.overlay.member(conventions.overlay.MEMBER_UDM)
    assert gateway_faults(conventions.overlay.ROSTER) == set()


def test_the_gateway_check_refuses_an_entry_at_another_address_or_in_another_role() -> None:
    """The check applied to constructed rosters holding a gateway entry, good or bad.

    Each bad entry is wrong in one way only and is reported for that way, and
    the good one is reported for nothing, so a check that refused every entry
    fails here as surely as one that refused none. Every roster also holds a
    member that is not the gateway and would fail both checks if it were, so
    a check that forgot which entry it is about fails too.
    """
    laptop = conventions.overlay.EnrolledMember(
        name='a-laptop',
        node_id='abcdef0123',
        address=conventions.overlay.UDM + 2,
        role=conventions.overlay.Role.PERSONAL,
    )
    good = conventions.overlay.EnrolledMember(
        name=conventions.overlay.MEMBER_UDM,
        node_id='0123456789',
        address=conventions.overlay.UDM,
        role=conventions.overlay.Role.INFRA,
    )
    elsewhere = replace(good, address=conventions.overlay.UDM + 1)
    permissive = replace(good, role=conventions.overlay.Role.PERSONAL)

    assert gateway_faults([laptop, good]) == set()
    assert gateway_faults([laptop, elsewhere]) == {'address'}
    assert gateway_faults([laptop, permissive]) == {'role'}


def test_the_two_continuous_integration_identities_are_generated_and_confined() -> None:
    """One identity per stack that joins, each carrying the `ci` role.

    Sharing one identity between two jobs would flap it, since a node maps to
    one endpoint at a time. The role says what the member is; the flow rules
    confine each identity by its node address rather than by the tag, so the
    tag grants and withholds nothing.
    """
    generated = [
        entry for entry in conventions.overlay.ROSTER if isinstance(entry, conventions.overlay.GeneratedMember)
    ]

    assert [entry.name for entry in generated] == list(conventions.overlay.CI_MEMBERS)
    assert all(entry.role == conventions.overlay.Role.CI for entry in generated)
    assert [entry.name for entry in conventions.overlay.ROSTER if entry.role == conventions.overlay.Role.CI] == list(
        conventions.overlay.CI_MEMBERS
    )


def test_the_roster_stays_within_what_multicast_reaches() -> None:
    """Local discovery stops finding members past the multicast limit.

    The limit is a declared field rather than a default, so the constraint is
    on the record; this is the half that notices when the roster grows past it.
    """
    assert len(conventions.overlay.ROSTER) <= overlay_module.MULTICAST_LIMIT


##
## The declaration
##


def test_the_network_is_adopted_by_the_id_it_was_handed_protected_and_wholly_declared(stack: Central) -> None:
    """Three options on one registration, and each is a different outage.

    The network predates the program: without `import_` the first run creates
    a second network nobody is a member of, and the roster's members are
    upserted onto the wrong one. Without `protect` a replace -- a delete and a
    create under a new id -- or a `destroy` of the stack takes the overlay
    down with every member on it. And nothing is ignored, because an adopted
    resource graduates to declared (style/pulumi.md) and no field the provider
    takes belongs to another owner: an `ignore_changes` here would leave a
    field Central holds that no declaration states.
    """
    request = stack.options_of(f'{NAME}-network', NETWORK)

    assert request.importId == NETWORK_ID
    assert request.protect is True
    assert list(request.ignoreChanges) == []


def test_the_pinned_provider_has_no_argument_for_the_mtu() -> None:
    """The tripwire of the MTU Central holds by hand (physical/gateway.md §2.8).

    The argument upstream proposes defaults to 2800 and is sent on every
    update (§2.8), so a bump to a release that ships it so overwrites the
    value at Central. This turns red on the bump, before anything is applied.
    `routes`, which `Overlay` declares, is the control: a signature that names
    no argument would hide `mtu` from this case.
    """
    parameters = inspect.signature(zerotier.NetworkArgs.__init__).parameters

    assert 'routes' in parameters, (
        '`NetworkArgs` no longer names its arguments in its signature, so this case cannot see `mtu` arrive: '
        'read the arguments the SDK takes some other way'
    )
    assert 'mtu' not in parameters, (
        'the pinned zerotier provider now takes `mtu` on `Network`, and a network that does not declare it takes '
        'whatever the provider then sends: declare `conventions.overlay.MTU` on the network in `Overlay`, in the same '
        'change as the bump, and delete what docs/physical/gateway.md §2.8 lists as held by hand, this case included'
    )


def test_the_network_carries_the_census_routes_and_stamps_no_via_of_its_own(stack: Central) -> None:
    """The route table is the census, target and via, and nothing the census lacks.

    The network is adopted with its routes declared in full, so the list here
    is what Central holds after the update -- a route added or a `via` stamped
    by the component would be one the census never decided, and a route the
    census carries but the component drops would be one the update deletes at
    Central. `via` is present exactly where the census names a member: the
    overlay's own route carries none, and a `via` written onto it would make
    every member's address depend on a next hop.
    """
    network = stack.inputs_of(f'{NAME}-network')

    assert network['routes'] == [
        {'target': str(route.target)} | ({} if route.via is None else {'via': str(route.via)})
        for route in conventions.overlay.MANAGED_ROUTES
    ]
    assert network['private'] is True
    assert network['enableBroadcast'] is True


def test_the_route_that_places_every_roster_address_is_one_with_no_via() -> None:
    """The controller's condition for handing a member its address, held on the census.

    A member's static assignment is pushed only when some route's target
    contains it, and with the prefix length of the longest such route
    (`EmbeddedNetworkController.cpp`, at the 1.16.2 release the repository's
    ZeroTier action pins). A via-less route is the one ZeroTier installs on
    the member's own interface for the network's subnet. So every placed
    address has to fall under a via-less route that no route with a `via` is
    longer than: the default route contains every address, and were it the
    longest match the member would be handed its address as a `/0`. Held over
    the roster, not over the subnet constant: what has to be true is that
    every placed member is covered, whatever the table's targets are.
    """
    routes = conventions.overlay.MANAGED_ROUTES
    assert [route for route in routes if route.via is None], 'no via-less route: no member would have a subnet'

    for entry in conventions.overlay.ROSTER:
        holding = [route for route in routes if entry.address in route.target]
        assert holding, entry.name
        longest = max(route.target.prefixlen for route in holding)
        assert [route for route in holding if route.target.prefixlen == longest and route.via is None], entry.name


#: The default route: the tunnel, the one route a device installs only by its
#: own setting.
DEFAULT = IPv4Network('0.0.0.0/0')


def home_prefixes() -> tuple[IPv4Network, ...]:
    """Every IPv4 prefix the home is addressed from: its networks, and the `lan` pool the gateway learns over BGP."""
    return (*(network.v4 for network in conventions.SITE_NETWORKS), conventions.LAN_POOL.v4)


def route_faults(
    routes: Iterable[conventions.overlay.ManagedRoute], roster: Iterable[conventions.overlay.RosterEntry]
) -> set[str]:
    """Which ways a route table breaks the overlay's rule: `home`, `not-default`, `next-hop`, `tunnel`, or none.

    The rule (physical/gateway.md §2.2): no managed route names a home
    prefix; the one route with a `via` is the default route, the tunnel; and
    its next hop is the gateway's entry, the one member that routes for the
    home.

    -   `home`: a route other than the default route overlaps a home prefix.
        Every member that takes the routes would install it, at home as well
        as away, and send that part of the home through the gateway's
        ZeroTier process whether it asked to or not.
    -   `not-default`: a route with a `via` that is not the default route. A
        member installs such a route under `allowManaged`, which is on by
        default, so it is a data path every member takes rather than one a
        device opens by its own setting.
    -   `next-hop`: the default route goes via an address that is not the
        gateway entry's, a member that is no router for the home.
    -   `tunnel`: there is no default route, so the escape hatch does not
        exist.
    """
    routes = tuple(routes)
    gateways = {entry.address for entry in roster if entry.name == conventions.overlay.MEMBER_UDM}
    faults: set[str] = set()
    for route in routes:
        if route.target != DEFAULT and any(route.target.overlaps(home) for home in home_prefixes()):
            faults.add('home')
        if route.via is not None and route.target != DEFAULT:
            faults.add('not-default')
        if route.target == DEFAULT and route.via not in gateways:
            faults.add('next-hop')
    if not any(route.target == DEFAULT for route in routes):
        faults.add('tunnel')
    return faults


def test_no_route_names_the_home_and_the_tunnel_goes_through_the_gateway() -> None:
    """`route_faults` over the census as it stands, with the roster it is declared against.

    The case below is what shows the check refuses each way of breaking it.
    """
    assert route_faults(conventions.overlay.MANAGED_ROUTES, conventions.overlay.ROSTER) == set()


def test_the_route_check_refuses_each_way_of_breaking_the_rule() -> None:
    """The check applied to constructed tables, each wrong in one way and reported for that way.

    Each table starts from the census, so a check that refused the census's
    own rows fails here as surely as one that refused nothing. A home prefix
    is caught whether the route sits inside one (a single VLAN) or merely
    covers one (a supernet of the site), and with a `via` or without one.
    """
    overlay = conventions.overlay
    homelab = overlay.member(overlay.MEMBER_HOMELAB)
    census = overlay.MANAGED_ROUTES
    vlan = conventions.CONTAINER_VLAN.v4
    supernet = vlan.supernet(new_prefix=8)
    tunnel = tuple(route for route in census if route.target == DEFAULT)
    assert tunnel, 'the census has no default route to build the cases from'

    assert route_faults((*census, overlay.ManagedRoute(vlan, overlay.UDM)), overlay.ROSTER) == {'home', 'not-default'}
    assert route_faults((*census, overlay.ManagedRoute(supernet, overlay.UDM)), overlay.ROSTER) == {
        'home',
        'not-default',
    }
    assert route_faults((*census, overlay.ManagedRoute(vlan, None)), overlay.ROSTER) == {'home'}
    assert route_faults((*census, overlay.ManagedRoute(IPv4Network('100.64.0.0/24'), overlay.UDM)), overlay.ROSTER) == {
        'not-default'
    }
    assert route_faults(
        tuple(route if route.target != DEFAULT else replace(route, via=homelab.address) for route in census),
        overlay.ROSTER,
    ) == {'next-hop'}
    assert route_faults(census, tuple(entry for entry in overlay.ROSTER if entry.name != overlay.MEMBER_UDM)) == {
        'next-hop'
    }
    assert route_faults(tuple(route for route in census if route.target != DEFAULT), overlay.ROSTER) == {'tunnel'}


def test_every_next_hop_is_an_address_the_roster_places() -> None:
    """A route via an address no member holds is a route to nothing.

    The gateway's entry is what answers for the next hop of the default
    route, so a roster without it, or one placing it elsewhere, makes every
    device that opens the tunnel lose its whole network while every run still
    applies clean.
    """
    placed = {entry.address for entry in conventions.overlay.ROSTER}

    for route in conventions.overlay.MANAGED_ROUTES:
        assert route.via is None or route.via in placed, route


def test_the_network_carries_the_rules_it_was_handed_and_composes_none(stack: Central) -> None:
    """Policy is the caller's, and the component is the delivery of it.

    What confines a run is a fact about how continuous integration reaches this
    site, not about ZeroTier, so it is composed where those facts live and
    passed in whole (rfc-002 §6). A component that reached for the roster or
    the resolver census itself would be a second place the policy is decided.
    What the component adds is the one thing only it holds, the node address of
    each member the program names: the one its identity resource minted for a
    generated member, and the one the roster records for an enrolled one.
    """
    minted = f'{NAME}-identity-{conventions.overlay.MEMBER_CI_DNS}-node'
    enrolled = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB)
    assert isinstance(enrolled, conventions.overlay.EnrolledMember)

    assert stack.inputs_of(f'{NAME}-network')['flowRules'] == RULES.render(
        {conventions.overlay.MEMBER_CI_DNS: minted, conventions.overlay.MEMBER_HOMELAB: enrolled.node_id}
    )


@pytest.mark.asyncio
async def test_a_program_naming_a_member_the_roster_lacks_is_refused_before_anything_is_declared(
    stack: Central,
) -> None:
    """A member with no node address would render as a member with no rules.

    For a confined identity that is the fallthrough's reach, so the component
    refuses the program by the name it could not place, and does so before its
    first resource: a refused network leaves nothing half-declared behind.
    """
    declared = len(stack.declared)

    # Inside the barrier, so whatever the component scheduled before refusing
    # has landed by the time the count is read below.
    async with declaring():
        with pytest.raises(ValueError, match='nobody-at-all'):
            _ = overlay_module.Overlay(
                'refused',
                network_id=NETWORK_ID,
                flow_rules=Program(members=('nobody-at-all',)),
                roster=conventions.overlay.ROSTER,
                managed_routes=conventions.overlay.MANAGED_ROUTES,
                dns=DNS,
            )
    assert len(stack.declared) == declared


def test_the_network_carries_the_managed_dns_it_was_handed_and_composes_none(stack: Central) -> None:
    """One block, the caller's, spelled the way the provider takes it.

    The domain and the servers are decided in `conventions` because the `dns`
    stack answers under the same domain; a component that read the resolver
    census or the domain for itself would be a second place that decision is
    made. Exactly one element, because the provider folds the whole list into
    the network's single DNS setting and a second element would overwrite
    the first rather than push a second domain.
    """
    assert stack.inputs_of(f'{NAME}-network')['dns'] == [
        {'domain': DNS.domain, 'servers': [str(server) for server in DNS.servers]}
    ]


def test_the_members_declared_are_exactly_the_roster_and_nothing_else_is_consulted(stack: Central) -> None:
    """A member exists because an entry exists, and for no other reason.

    There is no configured mapping the roster could be short against, so a
    device whose entry has not been written yet declares nothing and costs
    nothing, which is how the gateway's identity can follow its own delivery.
    """
    members = fixture_declarations(stack, MEMBER)
    declared_members = {declaration.name for declaration in members}
    assert len(declared_members) == len(members), 'a member name answers to more than one declaration'

    assert declared_members == {f'{NAME}-member-{entry.name}' for entry in conventions.overlay.ROSTER}
    assert str(conventions.overlay.UDM) in {route.get('via') for route in stack.inputs_of(f'{NAME}-network')['routes']}


def test_no_member_is_handed_an_address_the_roster_did_not_choose(stack: Central) -> None:
    """A pool assignment would move a member the rules and records name.

    Both derived IPv6 schemes are off for the same reason, and because a
    continuous-integration member with an address in a family its drop rules
    cannot see would eat its own neighbor discovery.
    """
    network = stack.inputs_of(f'{NAME}-network')
    assert network['assignIpv6s'] == [{'rfc4193': False, 'sixplane': False, 'zerotier': False}]

    members = [declaration.inputs for declaration in fixture_declarations(stack, MEMBER)]
    assert len(members) == len(conventions.overlay.ROSTER)
    for member in members:
        assert member['noAutoAssignIps'] is True
        assert member['authorized'] is True
        assert len(member['ipAssignments']) == 1


def declared_pools(network: Mapping[str, Any]) -> list[tuple[IPv4Address, IPv4Address]]:
    """The assignment pools a network declaration carries, as first and last address."""
    return [(IPv4Address(pool['start']), IPv4Address(pool['end'])) for pool in network['assignmentPools']]


def pooled(address: IPv4Address, pools: Iterable[tuple[IPv4Address, IPv4Address]]) -> bool:
    """Whether Central could hand `address` out of `pools`."""
    return any(start <= address <= end for start, end in pools)


def test_no_pool_holds_an_address_the_roster_places_or_the_gateways(stack: Central) -> None:
    """A member authorized outside the roster draws its address from the pools.

    That member is the legacy cluster's CI job, which authorizes itself at
    Central (physical/gateway.md §2.1). A pool holding a placed address could
    hand it the gateway's -- the next hop of the default route -- a CI
    identity's, or a person's.
    The pools stay among the subnet's host addresses: an address past the
    subnet is one no member's interface route covers, so a legacy job holding
    one would be unreachable from every other member.
    And there is at least one, because the provider's field is optional and
    computed, so an empty list can read as no declaration and keep whatever
    pools Central already holds.
    """
    pools = declared_pools(stack.inputs_of(f'{NAME}-network'))
    assert pools, 'no pool declared: Central would keep the pools it has'

    first = conventions.overlay.SUBNET.network_address + 1
    last = conventions.overlay.SUBNET.broadcast_address - 1
    for start, end in pools:
        assert first <= start <= end <= last, (start, end)

    for entry in conventions.overlay.ROSTER:
        assert not pooled(entry.address, pools), entry.name


def test_the_gateways_address_is_out_of_the_pools_whether_or_not_its_entry_is_recorded() -> None:
    """The routes reserve the gateway's address on their own, as their next hop.

    The roster without a gateway entry is built to show that the routes
    reserve the address on their own; it is not a roster the program takes,
    `Overlay` refusing routes via an address no entry places. The one with
    the entry is beside it, so the reservation is shown to hold either way.
    """
    overlay = conventions.overlay
    without = tuple(entry for entry in overlay.ROSTER if entry.address != overlay.UDM)
    gateway = overlay.EnrolledMember(
        name=overlay.MEMBER_UDM, node_id='0a1b2c3d4e', address=overlay.UDM, role=overlay.Role.INFRA
    )
    for roster in (without, (*without, gateway)):
        pools = overlay.assignment_pools(roster, overlay.MANAGED_ROUTES)
        assert not pooled(overlay.UDM, [(pool.start, pool.end) for pool in pools])


def test_the_pools_and_the_placed_addresses_together_cover_the_subnets_hosts_exactly() -> None:
    """The pools are every host address the roster leaves, not merely some safe ones.

    A pool short of that is still safe, but it is fewer addresses for the
    legacy jobs than the definition promises (physical/gateway.md §2.1). The
    roster is built here, with entries at the first host address, beside the
    last, and at two adjacent addresses, where a range is most easily lost or
    left inverted.
    """
    overlay = conventions.overlay
    first = overlay.SUBNET.network_address + 1
    last = overlay.SUBNET.broadcast_address - 1
    addresses = (first, first + 1000, first + 1001, last - 1)
    roster = tuple(
        overlay.EnrolledMember(name=f'a-device-{n}', node_id=f'{n:010x}', address=address, role=overlay.Role.PERSONAL)
        for n, address in enumerate(addresses)
    )
    pools = [(pool.start, pool.end) for pool in overlay.assignment_pools(roster, overlay.MANAGED_ROUTES)]

    assert all(start <= end for start, end in pools)
    ordered = sorted(pools)
    assert all(a_end < b_start for (_, a_end), (b_start, _) in pairwise(ordered)), 'pools overlap'
    placed = {*addresses, overlay.UDM}
    assert not any(pooled(address, pools) for address in placed)
    assert sum(int(end) - int(start) + 1 for start, end in pools) + len(placed) == int(last) - int(first) + 1


def test_the_pools_follow_the_subnet_the_routes_give_and_leave_out_every_next_hop() -> None:
    """The subnet is the one the routes hand the network, not a copy the census keeps beside them.

    A second caller with a network of its own -- physical/gateway.md §2.4.1's
    probe, over a scratch subnet -- hands routes that name neither the
    census's subnet nor its gateway, and its pools are drawn from what it
    handed.
    """
    overlay = conventions.overlay
    subnet = IPv4Network('10.145.0.0/16')
    hop = IPv4Address('10.145.1.1')
    routes = (overlay.ManagedRoute(subnet, None), overlay.ManagedRoute(IPv4Network('10.1.5.0/24'), hop))
    member = overlay.EnrolledMember(
        name='a-device', node_id='0a0a0a0a0a', address=IPv4Address('10.145.0.101'), role=overlay.Role.PERSONAL
    )

    pools = [(pool.start, pool.end) for pool in overlay.assignment_pools((member,), routes)]

    assert all(start in subnet and end in subnet for start, end in pools)
    assert not pooled(member.address, pools)
    assert not pooled(hop, pools)
    assert sum(int(end) - int(start) + 1 for start, end in pools) + len({member.address, hop}) == len(
        list(subnet.hosts())
    )


@pytest.mark.parametrize(
    'via_less',
    [(), (IPv4Network('10.144.0.0/16'), IPv4Network('10.145.0.0/16'))],
    ids=['none', 'several'],
)
@pytest.mark.asyncio
async def test_routes_giving_no_one_subnet_are_refused_before_anything_is_declared(
    stack: Central, via_less: tuple[IPv4Network, ...]
) -> None:
    """The pools are drawn from the route with no `via`, so routes holding none, or several, are refused by them.

    Without one there is no subnet to draw from; with several the pools would
    be drawn from whichever was read first. The refusal names the routes it
    found, and comes before the component's first resource.
    """
    hops = tuple(route for route in conventions.overlay.MANAGED_ROUTES if route.via is not None)
    routes = (*hops, *(conventions.overlay.ManagedRoute(target, None) for target in via_less))
    declared = len(stack.declared)

    async with declaring():
        with pytest.raises(ValueError, match=re.escape(str([str(target) for target in via_less]))):
            _ = overlay_module.Overlay(
                'unsubnetted',
                network_id=NETWORK_ID,
                flow_rules=RULES,
                roster=conventions.overlay.ROSTER,
                managed_routes=routes,
                dns=DNS,
            )
    assert len(stack.declared) == declared


@pytest.mark.asyncio
async def test_a_route_via_an_address_the_roster_does_not_place_is_refused_before_anything_is_declared(
    stack: Central,
) -> None:
    """A device that opens the tunnel sends everything to its next hop, so one nobody holds is a tunnel into nothing.

    The roster handed in is the census less the gateway's entry, which is the
    roster a bring-up has before its ceremony records that entry: the default
    route still names the gateway's address, and nothing would answer there. The refusal names the routes, and comes before the component's
    first resource.
    """
    without = tuple(entry for entry in conventions.overlay.ROSTER if entry.name != conventions.overlay.MEMBER_UDM)
    declared = len(stack.declared)

    async with declaring():
        with pytest.raises(ValueError, match=re.escape(f'via {conventions.overlay.UDM}')):
            _ = overlay_module.Overlay(
                'unrouted',
                network_id=NETWORK_ID,
                flow_rules=RULES,
                roster=without,
                managed_routes=conventions.overlay.MANAGED_ROUTES,
                dns=DNS,
            )
    assert len(stack.declared) == declared


@pytest.mark.asyncio
async def test_a_member_added_inside_a_pool_takes_its_address_out_of_the_pools(stack: Central) -> None:
    """The pools follow the roster the component is handed, not a copy of their own.

    The entry this case adds sits at an address the fixture's pools hold, so a
    pool written down once, or read from somewhere other than the roster
    handed in, would still hold it.
    """
    pools = declared_pools(stack.inputs_of(f'{NAME}-network'))
    address = pools[-1][0]
    newcomer = conventions.overlay.EnrolledMember(
        name='a-device-inside-a-pool', node_id='abcdef0123', address=address, role=conventions.overlay.Role.PERSONAL
    )
    async with declaring():
        _ = overlay_module.Overlay(
            'grown',
            network_id=NETWORK_ID,
            flow_rules=RULES,
            roster=(*conventions.overlay.ROSTER, newcomer),
            managed_routes=conventions.overlay.MANAGED_ROUTES,
            dns=DNS,
        )

    assert pooled(address, pools)
    assert not pooled(address, declared_pools(stack.inputs_of('grown-network')))


def test_every_member_carries_a_declared_role_and_the_generated_ones_their_own_id(stack: Central) -> None:
    """The tag is the only thing that distinguishes a run from a laptop.

    A member declared without one would inherit the permissive default, which
    is exactly the hole the roster exists to close.
    """
    for entry in conventions.overlay.ROSTER:
        member = stack.inputs_of(f'{NAME}-member-{entry.name}')
        assert member['tags'] == [[conventions.overlay.TAG_ROLE_ID, entry.role]], entry.name
        assert member['name'] == entry.name

    ci = conventions.overlay.MEMBER_CI_PHYSICAL
    assert stack.inputs_of(f'{NAME}-member-{ci}')['memberId'] == f'{NAME}-identity-{ci}-node'


@pytest.mark.asyncio
async def test_an_enrolled_member_carries_the_id_and_address_its_own_entry_holds(stack: Central) -> None:
    """An enrolled member's id is the one its device minted, straight off the roster entry.

    There is nowhere else it could come from, so the member is one this case
    adds to the roster rather than one the census happens to hold.
    """
    owned = conventions.overlay.EnrolledMember(
        name='a-device-of-this-case',
        node_id='0123456789',
        address=IPv4Address(max(int(entry.address) for entry in conventions.overlay.ROSTER) + 1),
        role=conventions.overlay.Role.PERSONAL,
    )
    async with declaring():
        _ = overlay_module.Overlay(
            'enrolled',
            network_id=NETWORK_ID,
            flow_rules=RULES,
            roster=(*conventions.overlay.ROSTER, owned),
            managed_routes=conventions.overlay.MANAGED_ROUTES,
            dns=DNS,
        )

    member = stack.inputs_of(f'enrolled-member-{owned.name}')
    assert member['memberId'] == owned.node_id
    assert member['ipAssignments'] == [str(owned.address)]


def gateway_member_target() -> str:
    """The URN the ceremony's step 2 runs `physical up` against, read off gateway.md."""
    blocks = [
        block
        for block in re.findall(r'```sh\n(.*?)```', CEREMONY.read_text(), re.DOTALL)
        if 'physical up -t "$URN"' in block
    ]
    assert len(blocks) == 1, blocks
    (urn,) = re.findall(r"^\s*URN='([^']*)'$", blocks[0], re.MULTILINE)
    return urn


def test_the_ceremonys_one_target_is_the_member_of_the_gateways_node(stack: Central) -> None:
    """The run that creates the gateway's member names that member and nothing else.

    A target the program does not declare is refused by the engine, which is
    safe: the run stops, and a stale URN fails before it writes anything. One
    that names another member creates the wrong member, and it passes, so the
    reading that follows it would find nothing answering at the address the
    `physical` identity's legs and the default route name (physical/gateway.md
    §2.5). So the
    target the ceremony's command names is read here as a URN the overlay
    declares, and that declaration is the member whose node id is the gateway
    entry's.
    """
    urn = gateway_member_target()
    gateway = conventions.overlay.member(conventions.overlay.MEMBER_UDM)
    assert isinstance(gateway, conventions.overlay.EnrolledMember)

    declared = f'::{NAME}-member-{gateway.name}'
    assert urn in stack.registrations, [known for known in stack.registrations if known.endswith(declared)]
    request = stack.registrations[urn]
    assert request.type == MEMBER
    assert stack.inputs_of(request.name, MEMBER)['memberId'] == gateway.node_id


def test_the_central_credential_belongs_to_a_provider_of_its_own(stack: Central) -> None:
    """The token administers the whole account, Central minting nothing smaller.

    Giving it to a provider instance rather than to the run at large is what
    bounds the resources it can reach to the ones declared here.
    """
    settings = stack.inputs_of(f'{NAME}-zerotier')
    token = settings['zerotierCentralToken']

    assert isinstance(token, dict), 'the token is classified as a secret, so it is never plain text in state'
    assert token['value'] == API_TOKEN


##
## The provider
##


def test_every_resource_is_signed_by_the_overlays_own_provider(stack: Central) -> None:
    """Inherited from the component, never re-plumbed onto a child.

    The network, the two generated identities and every member are children of
    the component that built the provider, so each takes it from its parent's
    provider map. Nothing below names it.
    """
    overlay_resources = fixture_declarations(stack, 'zerotier:index/')
    for declaration in overlay_resources:
        assert f'{NAME}-zerotier' in declaration.provider, f'{declaration.name} is not signed by the provider'


def test_a_member_whose_node_id_changes_is_deleted_before_its_successor_is_created(stack: Central) -> None:
    """Rotating an identity removes the old member from Central rather than leaving it authorized.

    The provider updates a member's node id in place, which would authorize the
    new node and leave the old one's record authorized and out of state. The
    flow rules name only the node ids they are rendered over, so for a
    continuous-integration identity that old record would be an authorized
    member no rule confines — what rotating a leaked identity is meant to end.
    A new node id therefore replaces the member, and the old record is deleted
    first: the enrolled members the same way, a new node id being a new device.
    """
    for member in (
        conventions.overlay.MEMBER_CI_DNS,
        conventions.overlay.MEMBER_CI_PHYSICAL,
        conventions.overlay.MEMBER_HOMELAB,
    ):
        request = stack.options_of(f'{NAME}-member-{member}', MEMBER)

        assert list(request.replaceOnChanges) == ['memberId'], member
        assert request.deleteBeforeReplace is True, member
        assert request.deleteBeforeReplaceDefined is True, member
