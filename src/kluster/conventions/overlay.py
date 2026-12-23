"""The overlay: its subnet, its roles, its MTU, the routes it carries, its roster, its managed DNS.

The ZeroTier network every unattended run reaches the home site over, and a
person's way into the home audience from away (physical/gateway.md §2).

Read qualified — `conventions.overlay.ROSTER` — because "the overlay" is what
tells an address, a member or a route apart from the site's own
(rfc-002 §3.1).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum
from ipaddress import IPv4Address, IPv4Network
from typing import final

from kluster.conventions.dns import ZONE_PRIMARY
from kluster.conventions.gateway import RESOLVERS

#: The network this program adopts, as ZeroTier Central minted it. An identity
#: rather than a setting: it is what the network *is*, it is stable, and
#: changing it means adopting a different network. It is not a secret either —
#: joining takes an authorized member, not knowledge of the id — so the
#: administration token beside it stays configuration and this does not
#: (rfc-002 §11). The gateway's daemon is given it in two places
#: (`OverlayDaemon` in `components/gateway/container.py`): as its initial
#: state, the network it joins, placed only into a state directory that holds
#: nothing; and as the name of the settings file it is given on every
#: deployment. So a daemon that has already run does not follow a change: it
#: stays on the network it joined, the settings it is given then name a
#: network it is not a member of, so the one it is on runs on the daemon's
#: defaults, and it is moved onto the new network by hand.
NETWORK_ID = '83048a0632b6ba9b'

SUBNET = IPv4Network('10.144.0.0/16')

#: The MTU the network hands every member's overlay interface, chosen so that
#: a full frame crosses a cellular path in one UDP packet (physical/gateway.md
#: §2.8). Central holds it by hand: the pinned provider has no argument for it,
#: so `Overlay` does not declare it. A change here therefore reaches no member
#: until §2.8's request sets it at Central.
MTU = 1280

#: Static managed overlay addresses. The UDM is the next hop of the default
#: route, the tunnel a device opens into the home (`MANAGED_ROUTES`); each CI identity is confined by the flow rules
#: to the destinations its own stack needs, named by its node address rather
#: than by its role tag, because a tag is a credential the member pushes and a
#: member holding a leaked identity could withhold it
#: (`components/overlay/flow_rules.py`). There is one identity per *stack* that
#: joins, not one per kind of run: ZeroTier maps a node to one endpoint at a
#: time, so two jobs sharing an identity would flap it (physical/gateway.md
#: §2.6).
UDM = IPv4Address('10.144.1.1')
CI_PHYSICAL = IPv4Address('10.144.2.1')
CI_DNS = IPv4Address('10.144.2.2')

#: The UDP port the gateway's member takes ZeroTier's own traffic on, which is
#: the one port its daemon binds. It is ZeroTier's default, the port the
#: daemon bound before it was pinned, so pinning it moves nothing a peer
#: already knows. Two declarations read it: the daemon's `local.conf`, which
#: pins it (`OverlayDaemon` in `components/gateway/container.py`), and the
#: census row that admits it from the internet, the WAN-local allow
#: (`components/gateway/unifi.py`, physical/gateway.md §4.2 rule 7). That
#: traffic runs underneath the overlay rather than on it, so no flow rule
#: reads the port.
UDM_PORT = 9993

#: The UDP port the homelab host's member is reached on from the internet:
#: the port its daemon binds as its third port and asks the gateway to map,
#: the same number outside, through the gateway's NAT-PMP or UPnP on the
#: server LAN (physical/gateway.md §4.2 rule 8). The daemon pushes the mapped
#: WAN address and port to its peers beside its bound ones, so a runner's
#: first packet toward this port reaches the member. The number is not
#: `UDM_PORT`, which the gateway's own daemon binds on the WAN address. The
#: mapped port is this one while no other device on the server LAN holds it
#: at the WAN address, and the first free one above it otherwise. Two
#: declarations name it: the host's `local.conf`, which fixes the third port
#: at it and belongs to the host's aconfmgr change-set
#: (physical/homelab-host.md §4), whose line names this constant; and the
#: census row for the gateway's UPnP service, which names it as the one
#: mapping this repository asks for (`components/gateway/unifi.py`). A change
#: lands on the host first and here second.
HOMELAB_PORT = 9994

#: The tag the roles are carried in on the network.
TAG_ROLE_ID = 1000


@final
class Role(IntEnum):
    """What a member is on the network, as the value of its role tag.

    The role says what a member is here as, and Central shows it; the flow
    rules do not read it. A tag is a credential the member itself pushes to
    its peers, so a rule on it confines only a member that cooperates, and the
    rules name each member they confine by its node address instead
    (`components/overlay/flow_rules.py`). `PERSONAL` is the tag's own default,
    and nothing rides on it, because no rule reads a tag.
    """

    PERSONAL = 0
    INFRA = 1
    CI = 2


#: The identity the `physical` stack's runs join with, as the roster names it.
MEMBER_CI_PHYSICAL = 'ci-physical'

#: The identity the `dns` stack's runs join with, as the roster names it.
MEMBER_CI_DNS = 'ci-dns'

#: The two identities that exist only for continuous integration, one per
#: stack that joins the overlay during a run (physical/gateway.md §2.6).
CI_MEMBERS = (MEMBER_CI_PHYSICAL, MEMBER_CI_DNS)


@final
@dataclass(frozen=True)
class ManagedDns:
    """What the network pushes to a member that applies it: a domain, and who answers for it.

    ZeroTier's own term for the setting `allowDNS` admits. How far the push
    reaches is the platform's: Windows and macOS install a resolver scoped to
    `domain`, so names under it go to `servers` and names outside it are
    untouched; the Android app in its Network DNS mode sends every query to
    `servers`; the Linux client applies nothing. Applying it is the device's
    own setting, which the controller neither reads nor sets, so no field
    here says which members apply it (physical/gateway.md §2.7).
    """

    #: The search domain, and the scope of the resolver a desktop that applies
    #: the block installs.
    domain: str
    #: The resolvers, in the order the member tries them. Addresses rather
    #: than names, because they are what the push carries.
    servers: tuple[IPv4Address, ...]


#: The one managed-DNS block the network pushes: the tunnel's resolver
#: (physical/gateway.md §2.7). A device applies it only while it holds the
#: tunnel, the default route via the gateway (`MANAGED_ROUTES`), and is then
#: answered as a home client is. The servers are the site's own resolvers at
#: their container-VLAN addresses, the ones every home lease names: they are
#: containers on the gateway and not members, so they have no overlay address,
#: and they are reached through the tunnel or from home and by no route of
#: their own. The domain is the primary zone, the one the home-only names sit
#: directly under, so that a desktop's scoped resolver covers them. What a
#: client keeps of the list is bounded by the client's `ZT_MAX_DNS_SERVERS`,
#: held in `test_conventions`.
MANAGED_DNS = ManagedDns(domain=ZONE_PRIMARY, servers=tuple(resolver.address for resolver in RESOLVERS))

#: The gateway, as the roster names it. Its node id is minted by the overlay
#: daemon's first run, and that daemon is a container this program delivers, so
#: the id exists only once the bring-up has delivered it. Step 2 of the ceremony
#: reads it off the device and records it as a commit, and a replacement device
#: mints another and repeats the step (physical/gateway.md §2.5, §3).
MEMBER_UDM = 'udm'

#: The homelab host, as the roster names it. It is the one member the flow
#: rules and the libvirt session look up rather than take from a constant: the
#: session reaches it member to member, at the overlay address it was assigned
#: before this program existed.
MEMBER_HOMELAB = 'Aetf-Arch-Homelab'


@final
@dataclass(frozen=True)
class EnrolledMember:
    """A member that minted its own identity before this program saw it.

    A node id is minted by the device the daemon runs on and never changes, so
    it is an identity rather than a setting — it is recorded here beside the
    address ZeroTier Central assigned, not read from stack configuration. The
    role is neither: it is a decision.
    """

    #: What ZeroTier Central shows the member as. Display names are what they
    #: are — several contain spaces — and DNS normalizes rather than renames
    #: (`dns.base.overlay_label`).
    name: str
    #: The ten hexadecimal digits the device's daemon minted.
    node_id: str
    #: The overlay address the member holds.
    address: IPv4Address
    #: What the member is here as, carried as its role tag.
    role: Role
    #: Why the member is on the network, shown as its description in Central.
    note: str = ''


@final
@dataclass(frozen=True)
class GeneratedMember:
    """A member whose identity this program creates in state.

    It carries no node id for the same reason it is here at all: the id is an
    output of the resource that mints the key material, so writing one down
    would be writing down a value the run has yet to produce.
    """

    name: str
    #: The overlay address this program hands the member.
    address: IPv4Address
    role: Role
    note: str = ''


#: One entry of the roster. Two shapes rather than one with optional fields:
#: a generated member carrying a node id is a combination that cannot be
#: declared instead of one something has to refuse.
RosterEntry = EnrolledMember | GeneratedMember


#: Every member this program admits to the overlay. The order is the order the
#: design lists them in: the infrastructure the overlay exists to reach, then
#: the identities that reach it unattended, then the people.
#:
#: The table is a convention rather than one stack's data because two stacks
#: decide from it and neither owns it. `physical` declares the membership from
#: it, one authorized member per entry, and `dns` publishes the `*.zt` host
#: block from it, one A record per entry (`dns.base.overlay_records`). A
#: member is therefore admitted and named by the same declaration, so a member
#: with no record is not a state either stack can be in; a device that leaves
#: the overlay leaves this tuple, and both go with it.
#:
#: It is a census by construction. A member the flow rules do not name by its
#: node address falls through to their final `accept`, a personal device's
#: reach, and this program admits no member the table lacks. The one admission
#: it does not make is the legacy cluster's CI, which authorizes a fresh
#: identity per job at Central itself and reaches that `accept` as an accepted
#: residual until that cluster retires (threat-model.md §2.9); such a member
#: draws its address from `assignment_pools`.
#:
#: The gateway's entry is the one a bring-up records rather than starts from:
#: the ceremony read its node id off the device (`MEMBER_UDM`), and the entry
#: is what declares its member, the one that answers for the next hop of the
#: default route, and publishes its `udm.zt` record.
ROSTER: tuple[RosterEntry, ...] = (
    EnrolledMember(
        name=MEMBER_UDM,
        node_id='537a9626fa',
        address=UDM,
        role=Role.INFRA,
        note='the gateway: the next hop of the tunnel into the home',
    ),
    EnrolledMember(
        name=MEMBER_HOMELAB,
        node_id='c3755c24d1',
        address=IPv4Address('10.144.180.10'),
        role=Role.INFRA,
        note='the homelab host: a plain member and the recovery side-door, never a router',
    ),
    EnrolledMember(
        name='Aetf-Arch-VPS',
        node_id='fb6c235c67',
        address=IPv4Address('10.144.160.212'),
        role=Role.INFRA,
        note='the legacy deployment, retiring in Wave F',
    ),
    EnrolledMember(
        name='haos',
        node_id='788d26ad08',
        address=IPv4Address('10.144.84.129'),
        role=Role.INFRA,
        note='home automation, reachable while the cluster is not',
    ),
    GeneratedMember(
        name=MEMBER_CI_PHYSICAL,
        address=CI_PHYSICAL,
        role=Role.CI,
        note='the physical stack: plan, apply, and its drift check',
    ),
    GeneratedMember(
        name=MEMBER_CI_DNS,
        address=CI_DNS,
        role=Role.CI,
        note="the dns stack: the resolvers' rewrites, their drift check, and a join proof",
    ),
    EnrolledMember(
        name='Aetf-Arch-XPS', node_id='0d83052605', address=IPv4Address('10.144.175.24'), role=Role.PERSONAL
    ),
    EnrolledMember(
        name='Aetf-Win-XPS', node_id='02af51aec9', address=IPv4Address('10.144.188.195'), role=Role.PERSONAL
    ),
    EnrolledMember(
        name='Aetf-Handheld', node_id='d57f65f742', address=IPv4Address('10.144.117.120'), role=Role.PERSONAL
    ),
    EnrolledMember(name='PC-Homelab', node_id='3383aa0836', address=IPv4Address('10.144.147.56'), role=Role.PERSONAL),
    EnrolledMember(name='OnePlus6T', node_id='ecd8be1a4e', address=IPv4Address('10.144.164.143'), role=Role.PERSONAL),
    EnrolledMember(name='Pixel 7 Pro', node_id='f80515f135', address=IPv4Address('10.144.0.120'), role=Role.PERSONAL),
    EnrolledMember(name='S26 Ultra', node_id='1aaec45044', address=IPv4Address('10.144.92.151'), role=Role.PERSONAL),
)


def member(name: str) -> RosterEntry:
    """The roster entry a member name stands for.

    Raises:
        ValueError: no member of that name is declared.
    """
    for entry in ROSTER:
        if entry.name == name:
            return entry
    raise ValueError(f'{name} is not on the overlay roster')


@final
@dataclass(frozen=True)
class AssignmentPool:
    """A range Central hands a member's address out of, both ends included, as Central spells one."""

    start: IPv4Address
    end: IPv4Address


def assignment_pools(roster: Iterable[RosterEntry], routes: Iterable[ManagedRoute]) -> tuple[AssignmentPool, ...]:
    """The ranges Central draws an address from: the subnet's hosts less every address placed here.

    No roster member draws from them, each being placed, so what does is a
    member something other than this program authorized at Central: the legacy
    cluster's CI jobs, until that cluster retires (physical/gateway.md §2.1).
    Central picks such a member's address out of the pools, so a pool holding a
    placed address could hand it out — the gateway's, the next hop of the
    default route; a CI identity's, which its runs send from; or a
    person's. So the pools are derived rather than written down, from the two
    things the network is declared with: the subnet is the target of the one
    route with no `via` (`ManagedRoute`), and what is left out is every address
    `roster` places and every route's `via`. The gateway's address is therefore
    left out by the routes that name it as their next hop as well as by its
    entry, so a roster short of that entry leaves no way to hand it out.

    The result is never empty while the roster leaves an address free, and that
    matters: the provider's field is optional and computed, so an empty list
    can read as no declaration at all, which keeps the pools Central holds.

    Raises:
        ValueError: `routes` holds no route without a `via`, or more than one,
            so there is no one subnet to draw from.
    """
    routes = tuple(routes)
    subnets = [route.target for route in routes if route.via is None]
    if len(subnets) != 1:
        raise ValueError(
            f'the pools are drawn from the one route with no via, and the routes hold {[str(s) for s in subnets]}'
        )
    (subnet,) = subnets
    first = subnet.network_address + 1
    last = subnet.broadcast_address - 1
    reserved = {entry.address for entry in roster} | {route.via for route in routes if route.via is not None}
    pools: list[AssignmentPool] = []
    start = first
    for address in sorted(reserved):
        if not first <= address <= last:
            continue
        if address > start:
            pools.append(AssignmentPool(start=start, end=address - 1))
        start = address + 1
    if start <= last:
        pools.append(AssignmentPool(start=start, end=last))
    return tuple(pools)


@final
@dataclass(frozen=True)
class ManagedRoute:
    """One route the network carries: what it reaches, and which member forwards for it.

    A route is `{target, via}` on the network and nothing more: `via` names a
    member, and that member forwards only because forwarding is configured on
    the device itself (physical/gateway.md §2.2). `via=None` is the route
    ZeroTier itself installs on every member's interface, the one for the
    network's own subnet -- and it is what makes an address an address: the
    controller pushes a member's static assignment only when some route's
    target contains it, with that route's netmask, so a network without one
    hands every member no address at all.
    """

    target: IPv4Network
    via: IPv4Address | None


#: The whole route table the network carries, and the only one: the network is
#: adopted with its routes declared in full, so what is absent here is deleted
#: at Central. First the overlay's own subnet, with no `via`, which is what
#: keeps every member addressed; then the default route via the gateway, which
#: is the tunnel: a device that opens it sends everything outside its own
#: connected subnets to the gateway and is a home client, at home or away.
#: Only a device's own setting installs it -- `allowDefault` on a desktop,
#: Route Via ZeroTier on Android -- so a member that has not opted in takes
#: nothing but the subnet, and no route names a home prefix
#: (physical/gateway.md §2.2). A route only one run needs is that run's own,
#: installed by the step that joins it, not a row here (framework/ci.md §2).
#: The legacy cluster's pod subnet is not here either: its flannel, in
#: `host-gw` mode over the overlay interface, installs that route on the
#: homelab host itself.
MANAGED_ROUTES: tuple[ManagedRoute, ...] = (
    ManagedRoute(SUBNET, None),
    ManagedRoute(IPv4Network('0.0.0.0/0'), UDM),
)
