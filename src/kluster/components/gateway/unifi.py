"""The cluster's network on the gateway, and the firewall census around it (physical/gateway.md §4.2).

-   **The cluster VLAN is a network object in a zone of its own**, so a
    policy can name its population apart from everything else the internal
    zone holds.
-   **`census()` is the rule census, and a pair it orders is its whole**: a
    custom policy there that it does not declare is drift. Each row is a zone
    pair with its policies, a port forward, the gateway's UPnP and NAT-PMP
    service, or a fixed-IP reservation, and `SiteFirewall` declares what the
    rows say, the address groups a row names included, and beside them only
    how long the gateway keeps a UDP flow (`UDP_FLOW_SECONDS`).
-   **Every pair of the census's own carries a `ZonePolicyOrder`**, the row's
    order, through `kluster.providers.unifi_zone_policy_order`
    (`policy_order`). A pair shared with the console carries none.
-   **A row that adopts a controller object owns the fields it states**, and
    every other input of the resource stays the console's (`adopt`).
-   **A site network a policy is about is named as the controller's network
    object, what no network object holds through an address group, and a
    single host as a literal**, each policy of one family. The `lan` pool and
    the overlay's subnet are the second kind, and are named on the internal →
    external pair, where their traffic is classified (physical/gateway.md
    §4.1).
-   **A device held whatever address it sends from is named by the MACs of its
    interfaces**, which match in both families (physical/gateway.md §4.2).

The controller's API key belongs to a dedicated local administrator, is never
the SSH credential, and never reaches the environment that deploys
applications (declarative/physical.md §4). The connection does not verify the
controller's certificate (`ALLOW_INSECURE`).
"""

from __future__ import annotations

import enum
import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Any, Literal

import pulumi
import pulumi_unifi as unifi

from kluster import conventions
from kluster.providers.unifi_bgp import BgpConfiguration
from kluster.providers.unifi_zone_policy_order import ZonePolicyOrder
from putils import Component, own_provider_opts, with_provider

__all__ = ('SiteFirewall', 'census', 'controller_provider', 'policy_order', 'return_flag', 'site_bgp')

#: The predefined zones of a UniFi OS 9 controller, looked up by name rather
#: than by id: an id is per-site state, a name is stock. What each holds is
#: physical/gateway.md §4.1.
ZONE_INTERNAL = 'Internal'
ZONE_EXTERNAL = 'External'
ZONE_GATEWAY = 'Gateway'

#: The port the media Gateway serves, the one thing the IoT VLAN may reach in
#: the pool (physical/gateway.md §4.2 rule 1).
MEDIA_PORT = 443

#: The port a resolver answers on, over UDP and over TCP, the one thing the PS4
#: is refused (physical/gateway.md §4.2 rule 12).
DNS_PORT = 53

#: The cluster network object's purpose, addressing and IPv6 range, each the
#: controller's spelling (physical/gateway.md §4.2, "The cluster network
#: object"): a routed LAN the gateway holds an address on; that address with
#: the prefix; and the range the controller requires of a delegated network.
NETWORK_PURPOSE = 'corporate'
CLUSTER_SUBNET = f'{conventions.CLUSTER_VLAN.require_gateway()}/{conventions.CLUSTER_VLAN.v4.prefixlen}'
DELEGATED_RANGE = ('::2', '::7d1')

#: The WAN the gateway's UPnP and NAT-PMP service maps ports on, by the
#: controller's name for it: the primary WAN, `WAN`, "Internet 1", which
#: carries the uplink. The second port, `WAN2`, carries none
#: (physical/gateway.md §3, "The uplink's own record of a window").
UPNP_WAN = 'WAN'

#: How long the gateway keeps a UDP flow that carries nothing, in seconds, in
#: both families and both of the kernel's states: a flow with one exchange or
#: no answer, and a stream. It is the time in which a peer outside can still
#: reach a device at home at the address and port the device last sent from.
#:
#: It has to outlive the time between two contacts of an overlay member at
#: home with ZeroTier's roots, since a peer's first packet comes by a root
#: (physical/gateway.md §2.6). At ZeroTier 1.16.2 a contact comes every 224 s,
#: looked at every 5 s (`_PingPeersThatNeedPing` and
#: `ZT_PATH_HEARTBEAT_PERIOD`), and a member drops a path itself after 243 s
#: of silence (`ZT_PEER_PATH_EXPIRATION`). Those are read again in
#: `node/Node.cpp` and `node/Constants.hpp` when the release moves. 300 is
#: above both, and the least that RFC 4787 recommends to a NAT (REQ-5).
UDP_FLOW_SECONDS = 300

#: How many times the provider may re-attempt a request the controller failed
#: transiently, held low because the controller's login rate limit is
#: account-wide (declarative/physical.md §4).
HTTP_MAX_RETRIES = 2

#: Where the controller's API key is read: a dedicated local administrator's
#: key, never the SSH credential, read at the line that opens a session with
#: it and handed to nothing (style/pulumi.md, "Layering").
API_KEY = 'unifiApiKey'

#: Whether the provider skips verifying the controller's certificate: it does,
#: since nothing narrower exists, and the input is passed explicitly because
#: the provider reads `UNIFI_INSECURE` from the environment of whoever runs the
#: program whenever it is omitted. Why, and the residual it leaves, is
#: cluster/architecture.md §5.1 and §4.1. The order's session and the BGP
#: configuration's take the same posture (`policy_order`, `site_bgp`).
ALLOW_INSECURE = True


def controller_provider(
    name: str,
    *,
    api_url: str,
    site: str,
    opts: pulumi.ResourceOptions | None = None,
) -> unifi.Provider:
    """The provider every call to the controller is made through.

    One construction, because it is a security posture rather than a list of
    arguments: whatever builds a provider here builds the one the stack runs,
    a probe of the construction included (physical/gateway-cutover.md §3). The
    key is read here, at the line that builds the provider, and no caller
    handles it (style/pulumi.md, "Layering").
    """
    return unifi.Provider(
        name,
        api_url=api_url,
        api_key=pulumi.Config().require_secret(API_KEY),
        site=site,
        http_max_retries=HTTP_MAX_RETRIES,
        allow_insecure=ALLOW_INSECURE,
        opts=opts,
    )


def policy_order(
    name: str,
    *,
    api_url: str,
    site: str,
    source_zone_id: pulumi.Input[str],
    destination_zone_id: pulumi.Input[str],
    policies: Sequence[unifi.FirewallZonePolicy],
    opts: pulumi.ResourceOptions | None = None,
) -> ZonePolicyOrder:
    """The rank of one zone pair: `policies` first, in this order, and nothing else custom on the pair.

    One construction for the reason `controller_provider` is one, and the one
    line the order's layer touches here.
    """
    return ZonePolicyOrder(
        name,
        api_url=api_url,
        allow_insecure=ALLOW_INSECURE,
        site=site,
        source_zone_id=source_zone_id,
        destination_zone_id=destination_zone_id,
        policy_ids=[policy.id for policy in policies],
        opts=opts,
    )


def site_bgp(
    name: str,
    *,
    api_url: pulumi.Input[str],
    site: pulumi.Input[str],
    config: pulumi.Input[str],
    description: str,
    file_name: str,
    opts: pulumi.ResourceOptions | None = None,
) -> BgpConfiguration:
    """The site's BGP configuration: `config`, switched on, written through the controller's API key.

    One construction for the reason `policy_order` is one, and the one line
    the configuration's layer touches here (`kluster.providers.unifi_bgp`).
    """
    return BgpConfiguration(
        name,
        api_url=api_url,
        allow_insecure=ALLOW_INSECURE,
        site=site,
        config=config,
        description=description,
        file_name=file_name,
        opts=opts,
    )


def adopt[R: pulumi.CustomResource](
    resource: Callable[..., R],
    args: type,
    name: str,
    *,
    import_id: str,
    owned: Mapping[str, Any],
    refused: Mapping[str, str],
    opts: pulumi.ResourceOptions,
) -> R:
    """`resource`, adopted from the controller's object `import_id`: the inputs in `owned` declared, every other input of `args` ignored.

    The ignored list is the keyword inputs of `args`, the resource's own input
    type in the SDK, less `owned` and `refused`, and is never written out, so a
    field a regenerated SDK adds is the console's from the start. `owned`
    holds what the resource requires stated as well, at the value the
    controller holds. `refused` is the inputs the provider refuses to be
    handed on this controller, each with its reason: neither owned nor
    ignored. A `refused` input the SDK does not have, and one also owned, are
    refused here.

    Every adopting row of the census goes through this one construction, so
    no adoption owns a field it does not state (physical/gateway.md §4.2).
    """
    inputs = [
        parameter.name
        for parameter in inspect.signature(args).parameters.values()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    ]
    if unknown := sorted(set(refused) - set(inputs)):
        raise ValueError(f'{args.__name__} has no input {unknown}, so nothing refuses it')
    if both := sorted(set(refused) & set(owned)):
        raise ValueError(f'{both} is owned and refused at once')
    ignored = [field for field in inputs if field not in owned and field not in refused]
    return resource(
        name,
        **owned,
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(import_=import_id, ignore_changes=ignored)),
    )


class Zone(enum.Enum):
    """The zones a policy is declared between.

    The controller's own are looked up by name (`ZONE_INTERNAL`,
    `ZONE_EXTERNAL`, `ZONE_GATEWAY`); the cluster's is the one `SiteFirewall`
    creates.
    """

    INTERNAL = enum.auto()
    EXTERNAL = enum.auto()
    GATEWAY = enum.auto()
    CLUSTER = enum.auto()


#: What a zone policy does with a packet it matches. `BLOCK` drops it without
#: an answer and `REJECT` answers the sender that it was refused.
type Action = Literal['ALLOW', 'BLOCK', 'REJECT']


def return_flag(
    action: Action,
    destination: Zone,
    connection_state: Literal['ALL', 'RESPOND_ONLY'] = 'ALL',
) -> Literal[True] | None:
    """A zone policy's `auto_allow_return_traffic`: how an allow admits its return leg.

    Set, the controller creates a `<name> (Return)` allow on the reverse pair
    beside the policy. It is set on an allow, except one to `External` or to
    `Gateway`, whose return leg is a predefined policy of the controller's, and
    one of `RESPOND_ONLY`, which is a return leg itself. A drop and a refusal
    set nothing.
    Why each exception holds, and what rests on the predefined policies, is
    physical/gateway.md §4.2, "An allow admits its return leg".
    """
    if action != 'ALLOW' or destination in (Zone.EXTERNAL, Zone.GATEWAY):
        return None
    if connection_state == 'RESPOND_ONLY':
        return None
    return True


@dataclass(frozen=True)
class AddressGroup:
    """Subnets no network object of the controller holds, as a policy names them: a group, of one family.

    `key` is the resource's name after the component's, and so part of its
    URN: changing it replaces the group on the controller.
    """

    key: str
    #: What the console shows.
    name: str
    subnets: tuple[IPv4Network, ...] | tuple[IPv6Network, ...]

    @property
    def version(self) -> int:
        return self.subnets[0].version

    @property
    def kind(self) -> str:
        return 'address-group' if self.version == 4 else 'ipv6-address-group'


#: The `lan` pool, which has no controller object of its own: a group is the
#: only thing a policy can name it by. Its names are the site's
#: (`conventions.LAN_POOL`), because the pool is.
POOL_V4 = AddressGroup('pool-v4', conventions.LAN_POOL.group_v4, (conventions.LAN_POOL.v4,))
POOL_V6 = AddressGroup('pool-v6', conventions.LAN_POOL.group_v6, (conventions.LAN_POOL.v6,))

#: What the gateway routes onto the IoT VLAN beyond the VLAN's own prefixes,
#: which a policy sourced from the VLAN's network object does not match
#: (physical/gateway.md §4.2).
IOT_ROUTED_V6 = AddressGroup(
    'iot-routed-v6', f'{conventions.CLUSTER_NAME}-iot-routed-v6', conventions.IOT_VLAN.routed_v6
)

#: The overlay's subnet, which has no controller object either: the overlay
#: assigns no IPv6 address, so it is one group (physical/gateway.md §2.2).
OVERLAY_V4 = AddressGroup('overlay-v4', f'{conventions.CLUSTER_NAME}-overlay', (conventions.overlay.SUBNET,))


def _site_forwarded() -> conventions.routes.Port:
    """The raw port the site's forward and pinhole open, which the exposure census publishes at the home site's front.

    Any other number of such rows is refused: the rows below are written for
    one, landing on the worker and waiting on the bulk-transfer application
    (`needs_peer_on_worker`), and another would take a forward, a pinhole and
    a condition of its own.
    """
    rows = [row for row in conventions.routes.ports() if isinstance(row.internet, conventions.routes.SiteForward)]
    if len(rows) != 1:
        raise ValueError(
            f'the site forwards one raw port to the worker, and the census has {[row.name for row in rows]}'
        )
    return rows[0]


#: The bulk-transfer application's peer port, which the pinhole and the
#: forward open on its port and transports.
PEER = _site_forwarded()

#: How a firewall row names a raw port's transports.
PROTOCOL: Mapping[conventions.Transports, Literal['tcp', 'udp', 'tcp_udp']] = {
    conventions.Transports.TCP: 'tcp',
    conventions.Transports.UDP: 'udp',
    conventions.Transports.TCP_AND_UDP: 'tcp_udp',
}


#: The site networks a row can name, by the id of the controller's network
#: object for each (`conventions.gateway`), which the component looks up by that
#: id, so a site that holds no such network fails the preview by name. A row
#: naming another network is refused until its network's id is recorded.
CONTROLLER_NETWORKS: Mapping[conventions.SiteNetwork, str] = {
    conventions.SERVER_LAN: conventions.gateway.UNIFI_NETWORK_SERVER_LAN_ID,
    conventions.IOT_VLAN: conventions.gateway.UNIFI_NETWORK_IOT_ID,
}


@dataclass(frozen=True)
class Policy:
    """One zone policy, on the pair whose row holds it.

    An allow also admits its return leg, on the reverse zone pair
    (`return_flag`).

    `key` is the resource's name after the component's, and so part of its
    URN: changing it replaces the policy on the controller.
    """

    key: str
    #: What the console shows after the cluster's name. Its audience is a
    #: person looking at the console rather than anything in this program.
    title: str
    #: The console's one-line reason, which is the row's.
    description: str
    action: Action
    ip_version: Literal['IPV4', 'IPV6', 'BOTH']
    protocol: Literal['all', 'tcp', 'udp', 'tcp_udp']
    #: Narrows the pair's source zone: one of its networks, matched by the
    #: addresses the controller holds for it; a group, for what the controller
    #: holds of no network; one literal address; or the interfaces of one
    #: device, matched by their MACs and so whatever address it sends from, in
    #: either family. `None` is the whole zone. A network's own subnets are no
    #: group: it has addresses they do not say (physical/gateway.md §4.2).
    source: (
        conventions.SiteNetwork | AddressGroup | IPv4Address | IPv6Address | tuple[conventions.SiteDevice, ...] | None
    ) = None
    #: Narrows the pair's destination zone: one of its networks, whichever
    #: prefix it holds now; a group; or one literal address. `None` is the whole
    #: zone.
    destination: conventions.SiteNetwork | AddressGroup | IPv4Address | IPv6Address | None = None
    port: int | None = None
    #: Which packets of a connection the policy matches, by the controller's
    #: connection tracking: `ALL` is every packet, whatever its state, and
    #: `RESPOND_ONLY` the related and established ones.
    connection_state: Literal['ALL', 'RESPOND_ONLY'] = 'ALL'

    def __post_init__(self) -> None:
        # A network holds both families, and a policy of both that names one is
        # rendered by the controller with the network's IPv6 set in the IPv4
        # table too (physical/gateway.md §4.2).
        for side in (self.source, self.destination):
            if not isinstance(side, conventions.SiteNetwork):
                continue
            if side not in CONTROLLER_NETWORKS:
                raise ValueError(
                    f'the policy {self.key!r} names the {side.name} network, '
                    "whose controller object's id this program does not record"
                )
            if self.ip_version == 'BOTH':
                raise ValueError(f'the policy {self.key!r} names a network, and is of both families')
        # A group or a literal holds one family, so a policy naming one is of
        # that family alone: of another, it would match nothing on that side
        # while reading as if it narrowed it.
        for side in (self.source, self.destination):
            if isinstance(side, AddressGroup | IPv4Address | IPv6Address) and self.ip_version != f'IPV{side.version}':
                raise ValueError(f'the policy {self.key!r} is {self.ip_version} and names an IPv{side.version} side')


@dataclass(frozen=True)
class Pair:
    """A zone pair's policies, in the order the pair evaluates them, all ahead of its predefined ones.

    The pair's `ZonePolicyOrder` is this tuple, so a policy cannot be declared
    without a place, and the pair holds no other custom policy
    (physical/gateway.md §4.2). `order` is that resource's name after the
    component's, part of its URN as a policy's key is.

    **A pair whose `order` is `None` is shared with the console**: policies
    made by hand stand on it, which the census neither owns nor sees, and the
    row's one policy stands behind them. It holds one, since nothing would
    rank a second against the first.
    """

    order: str | None
    source: Zone
    destination: Zone
    policies: tuple[Policy, ...]
    #: Whether the row is declared only once the bulk-transfer application
    #: runs on the worker (physical/gateway.md §4.2 rule 6).
    needs_peer_on_worker: bool = False

    def __post_init__(self) -> None:
        if self.order is None and len(self.policies) != 1:
            raise ValueError(
                f'the pair {self.source.name} -> {self.destination.name} is shared with the console, '
                f'where nothing ranks the {len(self.policies)} policies the row holds'
            )


@dataclass(frozen=True)
class Forward:
    """A WAN port forward. `key` is the resource's name after the component's, part of its URN."""

    key: str
    #: What the console shows after the cluster's name.
    title: str
    protocol: Literal['tcp', 'udp', 'tcp_udp']
    port: int
    to: IPv4Address
    #: As a `Pair`'s.
    needs_peer_on_worker: bool = False


#: The site networks whose UPnP opt-in is held in the console rather than
#: declared, since the pinned provider's update of a network writes the fields
#: it does not model at zero; `gateway-health` reads their opt-in instead. Part
#: of the layer physical/gateway.md §4.2 rule 8 lists, and replaced by the
#: networks the census adopts once the pinned provider's network update keeps
#: the fields it does not model.
CONSOLE_HELD: frozenset[conventions.SiteNetwork] = frozenset({conventions.SERVER_LAN})


@dataclass(frozen=True)
class RequestedMapping:
    """A port a host of this repository asks the gateway to map for itself, the same number outside as on the host."""

    key: str
    protocol: Literal['tcp', 'udp', 'tcp_udp']
    port: int
    host: conventions.SiteHost


@dataclass(frozen=True)
class PortMapping:
    """The gateway's UPnP and NAT-PMP service, for the devices of `networks` alone.

    It renders the site's gateway settings, adopted, of which it owns the UPnP
    block: on, in secure mode, NAT-PMP beside UPnP, toward `UPNP_WAN`, while
    `networks` names any network, and declared absent, which turns the
    service off, while it names none. The settings have no delete, so a
    dropped row writes nothing; the row emptied, and applied, is what turns
    the service off (physical/gateway.md §4.2 rule 8). The same settings carry
    `UDP_FLOW_SECONDS`, which no row varies.

    `networks` names only networks whose opt-in something holds: the cluster
    VLAN, whose opt-in the census declares, and the networks of
    `CONSOLE_HELD`. A row naming any other network is refused.

    `requested` is the mappings this repository's own hosts ask for, which
    are run-time state of the device's port-mapping daemon rather than
    controller objects; a mapping on a network the row does not opt in is
    refused. `key` is the settings resource's name after the component's,
    part of its URN.
    """

    key: str
    networks: tuple[conventions.SiteNetwork, ...]
    requested: tuple[RequestedMapping, ...] = ()

    def __post_init__(self) -> None:
        held = {conventions.CLUSTER_VLAN, *CONSOLE_HELD}
        for network in self.networks:
            if network not in held:
                raise ValueError(
                    f'the port mapping {self.key!r} opts in the {network.name} network, '
                    'whose opt-in the census neither declares nor holds in the console'
                )
        for mapping in self.requested:
            if mapping.host.network not in self.networks:
                raise ValueError(
                    f'the mapping {mapping.key!r} is asked for on the {mapping.host.network.name} network, '
                    f'which {self.key!r} does not opt in'
                )


@dataclass(frozen=True)
class Reservation:
    """A fixed-IP reservation: the DHCP server of the device's network hands the device its address and no other.

    Keyed on the device's MAC, on the controller's network object for the
    device's network (`CONTROLLER_NETWORKS`); a reservation on a network whose
    object's id is not recorded is refused here. It takes over the client the
    controller knows by the MAC, or makes one, and a destroy calls nothing on
    the controller, so removing the row leaves the reservation in force until
    it is cleared in the console (physical/gateway.md §4.2 rule 8). `key` is the
    resource's name after the component's, part of its URN.
    """

    key: str
    #: What the console shows the client as.
    name: str
    #: The console's note on the client, which is the row's reason.
    note: str
    host: conventions.SiteDevice

    def __post_init__(self) -> None:
        if self.host.network not in CONTROLLER_NETWORKS:
            raise ValueError(
                f'the reservation {self.key!r} is on the {self.host.network.name} network, '
                "whose controller object's id this program does not record"
            )


#: The rows of the controller firewall census that do not derive from
#: `conventions.hosts`, each citing the rule of physical/gateway.md §4.2 that
#: holds its reason. Within a pair, the order is the rule.
_BASE_CENSUS: tuple[Pair | Forward | PortMapping | Reservation, ...] = (
    # The uplink pair, where traffic to an address in no zone is classified:
    # the pool's (rule 1), the overlay's (rule 11) and the internet's (rule 12).
    #
    # Rule 1: IoT → the `lan` pool. The IoT VLAN may reach the media VIP on HTTPS,
    # Home Assistant the whole pool, and the rest of the VLAN nothing, what is
    # routed onto it included; every allow ahead of every drop.
    Pair(
        order='iot-pool-order',
        source=Zone.INTERNAL,
        destination=Zone.EXTERNAL,
        policies=(
            Policy(
                key='iot-media-v4',
                title='IoT to media VIP (v4)',
                description='IoT VLAN may reach the media gateway VIP on HTTPS.',
                action='ALLOW',
                ip_version='IPV4',
                protocol='tcp',
                source=conventions.IOT_VLAN,
                destination=conventions.LAN_POOL.media_vip.v4,
                port=MEDIA_PORT,
            ),
            Policy(
                key='iot-media-v6',
                title='IoT to media VIP (v6)',
                description='IoT VLAN may reach the media gateway VIP on HTTPS.',
                action='ALLOW',
                ip_version='IPV6',
                protocol='tcp',
                source=conventions.IOT_VLAN,
                destination=conventions.LAN_POOL.media_vip.v6,
                port=MEDIA_PORT,
            ),
            Policy(
                key='home-assistant-pool-v4',
                title='Home Assistant to lan pool (v4)',
                description='Home Assistant may reach every VIP of the cluster pool; its integrations need them.',
                action='ALLOW',
                ip_version='IPV4',
                protocol='all',
                source=conventions.HOME_ASSISTANT.v4,
                destination=POOL_V4,
            ),
            Policy(
                key='home-assistant-pool-v6',
                title='Home Assistant to lan pool (v6)',
                description='Home Assistant may reach every VIP of the cluster pool; its integrations need them.',
                action='ALLOW',
                ip_version='IPV6',
                protocol='all',
                source=conventions.HOME_ASSISTANT.v6,
                destination=POOL_V6,
            ),
            Policy(
                key='iot-pool-v4',
                title='IoT to lan pool (v4)',
                description='IoT VLAN may not reach the rest of the cluster pool.',
                action='BLOCK',
                ip_version='IPV4',
                protocol='all',
                source=conventions.IOT_VLAN,
                destination=POOL_V4,
            ),
            Policy(
                key='iot-pool-v6',
                title='IoT to lan pool (v6)',
                description='IoT VLAN may not reach the rest of the cluster pool.',
                action='BLOCK',
                ip_version='IPV6',
                protocol='all',
                source=conventions.IOT_VLAN,
                destination=POOL_V6,
            ),
            Policy(
                key='iot-routed-pool-v6',
                title='IoT routed prefixes to lan pool (v6)',
                description='Devices behind a router on the IoT VLAN may not reach the cluster pool.',
                action='BLOCK',
                ip_version='IPV6',
                protocol='all',
                source=IOT_ROUTED_V6,
                destination=POOL_V6,
            ),
            # Rule 11: home → an overlay address. What a member opened into the
            # home is answered, and a new connection is refused at once. The
            # refusal matches every state, so the replies rank ahead of it.
            Policy(
                key='overlay-replies-v4',
                title='replies to overlay members (v4)',
                description='Replies to connections overlay members opened, ahead of the refusal.',
                action='ALLOW',
                ip_version='IPV4',
                protocol='all',
                destination=OVERLAY_V4,
                connection_state='RESPOND_ONLY',
            ),
            Policy(
                key='overlay-refused-v4',
                title='home to overlay addresses (v4)',
                description='A home device off the overlay opens nothing to an overlay address, and is told so at once.',
                action='REJECT',
                ip_version='IPV4',
                protocol='all',
                destination=OVERLAY_V4,
            ),
            # Rule 12: the PS4 → a resolver outside.
            Policy(
                key='ps4-dns-external',
                title='PS4 DNS to the internet',
                description="The PS4 asks no resolver but the home's: they block Sony's names for it.",
                action='REJECT',
                ip_version='BOTH',
                protocol='tcp_udp',
                source=conventions.PS4,
                port=DNS_PORT,
            ),
        ),
    ),
    # Rule 12: the PS4 → the home's resolvers over IPv6, where they do not know
    # it. IPv4 to them is the one way that stays open, so this names IPv6 alone.
    # The pair is shared with the operator's own policies for Matter.
    Pair(
        order=None,
        source=Zone.INTERNAL,
        destination=Zone.INTERNAL,
        policies=(
            Policy(
                key='ps4-dns-internal-v6',
                title='PS4 DNS to home addresses (v6)',
                description="The PS4 asks the home's resolvers over IPv4: they know it by its IPv4 addresses alone.",
                action='REJECT',
                ip_version='IPV6',
                protocol='tcp_udp',
                source=conventions.PS4,
                port=DNS_PORT,
            ),
        ),
    ),
    # Rule 12: the PS4 → the gateway's own resolver, which blocks nothing.
    Pair(
        order='internal-gateway-order',
        source=Zone.INTERNAL,
        destination=Zone.GATEWAY,
        policies=(
            Policy(
                key='ps4-dns-gateway',
                title='PS4 DNS to the gateway',
                description="The PS4 asks no resolver but the home's: the gateway's own blocks nothing for it.",
                action='REJECT',
                ip_version='BOTH',
                protocol='tcp_udp',
                source=conventions.PS4,
                port=DNS_PORT,
            ),
        ),
    ),
    # Rule 2: the cluster zone's way out, declared rather than left to the
    # default it matches.
    Pair(
        order='cluster-egress-order',
        source=Zone.CLUSTER,
        destination=Zone.EXTERNAL,
        policies=(
            Policy(
                key='cluster-egress',
                title='cluster nodes outbound',
                description='Cluster nodes may reach the internet; their control plane is off-site.',
                action='ALLOW',
                ip_version='BOTH',
                protocol='all',
            ),
        ),
    ),
    # Rule 3: the cluster zone into the home's, every protocol and both
    # families: what a workload may call is decided where it is declared.
    Pair(
        order='cluster-internal-order',
        source=Zone.CLUSTER,
        destination=Zone.INTERNAL,
        policies=(
            Policy(
                key='cluster-internal',
                title='cluster nodes to internal',
                description='Cluster workloads may reach home services; the recorded dependencies run this way.',
                action='ALLOW',
                ip_version='BOTH',
                protocol='all',
            ),
        ),
    ),
    # Rule 4: the way back in, the IoT VLAN carved out. The return-only allow
    # ranks first, so the stateless drops do not take the replies to what a
    # node opens; the drops rank ahead of the broad allow, or they would
    # match nothing.
    Pair(
        order='internal-cluster-order',
        source=Zone.INTERNAL,
        destination=Zone.CLUSTER,
        policies=(
            Policy(
                key='cluster-replies',
                title='replies to cluster nodes',
                description='Replies to connections cluster nodes opened, ahead of the IoT drops.',
                action='ALLOW',
                ip_version='BOTH',
                protocol='all',
                connection_state='RESPOND_ONLY',
            ),
            Policy(
                key='iot-cluster-v4',
                title='IoT to cluster nodes (v4)',
                description='IoT VLAN may not reach the cluster node subnet.',
                action='BLOCK',
                ip_version='IPV4',
                protocol='all',
                source=conventions.IOT_VLAN,
            ),
            Policy(
                key='iot-cluster-v6',
                title='IoT to cluster nodes (v6)',
                description='IoT VLAN may not reach the cluster node subnet.',
                action='BLOCK',
                ip_version='IPV6',
                protocol='all',
                source=conventions.IOT_VLAN,
            ),
            Policy(
                key='iot-routed-cluster-v6',
                title='IoT routed prefixes to cluster nodes (v6)',
                description='Devices behind a router on the IoT VLAN may not reach the cluster node subnet.',
                action='BLOCK',
                ip_version='IPV6',
                protocol='all',
                source=IOT_ROUTED_V6,
            ),
            Policy(
                key='internal-cluster',
                title='internal to cluster nodes',
                description='Trusted home VLANs may reach the cluster nodes directly.',
                action='ALLOW',
                ip_version='BOTH',
                protocol='all',
            ),
        ),
    ),
    # Rule 5: the inbound IPv6 allow for the bulk-transfer application's peer
    # port, and beside it the IPv6 half of rule 9, HTTPS to the home site's
    # front. Both target the whole `cluster` zone (`UBIOS_ALL_NETv6_br7`), so
    # they follow delegated-prefix rotations without an apply, matching rule 10
    # on `SERVER_LAN`.
    Pair(
        order='peer-order',
        source=Zone.EXTERNAL,
        destination=Zone.CLUSTER,
        policies=(
            Policy(
                key='peer-v6',
                title='inbound peer port (v6)',
                description='Inbound peer traffic to the cluster zone on the bulk-transfer port.',
                action='ALLOW',
                ip_version='IPV6',
                protocol=PROTOCOL[PEER.transports],
                port=PEER.port,
            ),
            Policy(
                key='front-v6',
                title='inbound HTTPS (v6)',
                description="The home site's public front: HTTPS from the internet to the cluster zone.",
                action='ALLOW',
                ip_version='IPV6',
                protocol='tcp',
                port=conventions.GATEWAY_PORTS.https,
            ),
        ),
    ),
    # Rule 7: ZeroTier's UDP to the gateway's overlay member, on the one port
    # its daemon binds. UDP alone: TCP on that number is the daemon's control
    # API.
    Pair(
        order='overlay-member-order',
        source=Zone.EXTERNAL,
        destination=Zone.GATEWAY,
        policies=(
            Policy(
                key='overlay-member',
                title='inbound overlay member',
                description="ZeroTier's UDP to the gateway's overlay member, on the one port its daemon binds.",
                action='ALLOW',
                ip_version='BOTH',
                protocol='udp',
                port=conventions.overlay.UDM_PORT,
            ),
        ),
    ),
    # Rule 6: the IPv4 half of the bulk-transfer flow, to the worker's node
    # address, declared once the application runs on the worker. Both halves
    # take the port and its transports from the census row they open (`PEER`).
    Forward(
        key='peer-v4',
        title='inbound peer port (v4)',
        protocol=PROTOCOL[PEER.transports],
        port=PEER.port,
        to=conventions.HOMELAB_NODE_IPV4,
        needs_peer_on_worker=True,
    ),
    # Rule 9: the IPv4 half of the home site's front, to the same address.
    Forward(
        key='front-v4',
        title='inbound HTTPS (v4)',
        protocol='tcp',
        port=conventions.GATEWAY_PORTS.https,
        to=conventions.HOMELAB_NODE_IPV4,
    ),
    # Rule 8: UPnP and NAT-PMP for the server LAN alone, where the homelab
    # host's overlay member asks for its mapping.
    PortMapping(
        key='port-mapping',
        networks=(conventions.SERVER_LAN,),
        requested=(
            RequestedMapping(
                key='homelab-overlay-member',
                protocol='udp',
                port=conventions.overlay.HOMELAB_PORT,
                host=conventions.HOMELAB_HOST,
            ),
        ),
    ),
    # Rule 8: the homelab member's mapping's address, held, under the name the
    # device plane answers for the host.
    Reservation(
        key='homelab-host',
        name=conventions.HOMELAB_HOST_NAME.partition('.')[0],
        note="kluster: the homelab overlay member's port mapping lands on this address.",
        host=conventions.HOMELAB_HOST,
    ),
    # Rule 8: the UPS card's address, held, since the relay of its row in
    # `conventions.routes.EXPOSURES` dials that address.
    Reservation(
        key='ups-card',
        name='ups',
        note="kluster: the relay of the UPS card's route dials this address.",
        host=conventions.UPS_CARD,
    ),
    # Rule 8: the XPS workstation's wired dock and Wi-Fi addresses, held, so
    # `xps.h.ucw.phd` answers LAN clients with stable addresses on either NIC.
    Reservation(
        key='xps-wired',
        name='xps-wired',
        note="kluster: the XPS workstation's wired dock address, answered by xps.h.ucw.phd on the LAN.",
        host=conventions.XPS_WIRED,
    ),
    Reservation(
        key='xps-wifi',
        name='xps-wifi',
        note="kluster: the XPS workstation's Wi-Fi address, answered by xps.h.ucw.phd on the LAN.",
        host=conventions.XPS_WIFI,
    ),
    # Rule 8: the PS4's addresses, held, since a resolver knows it by these
    # alone. A key's number is the interface's place in `conventions.PS4`.
    *(
        Reservation(
            key=f'ps4-{place}',
            name=f'ps4-{place}',
            note="kluster: the list of Sony's names blocked for the PS4 names this address.",
            host=interface,
        )
        for place, interface in enumerate(conventions.PS4, start=1)
    ),
)


def census() -> tuple[Pair | Forward | PortMapping | Reservation, ...]:
    """Everything this program declares on the controller's firewall, row by row.

    Adds rule 10 -- ssh from the internet to each host in
    `conventions.hosts.HOSTS` whose row sets `internet_ssh` -- to
    `_BASE_CENSUS`. The IPv6 half names the host's network, whose prefix the
    controller follows by itself.
    """
    entries = conventions.hosts.ssh_entries()
    if not entries:
        return _BASE_CENSUS
    forwards = tuple(
        Forward(
            key=f'ssh-{host.label}-v4',
            title=f'inbound ssh to {host.label} (v4)',
            protocol='tcp',
            port=port,
            to=host.at.v4,
        )
        for host, port in entries
    )
    allows = Pair(
        order='host-ssh-order',
        source=Zone.EXTERNAL,
        destination=Zone.INTERNAL,
        policies=tuple(
            Policy(
                key=f'ssh-{host.label}-v6',
                title=f'inbound ssh to {host.label} (v6)',
                description=f'ssh from the internet to {host.name}, on a port of its own.',
                action='ALLOW',
                ip_version='IPV6',
                protocol='tcp',
                destination=host.at.network,
                port=port,
            )
            for host, port in entries
        ),
    )
    return (*_BASE_CENSUS, *forwards, allows)


class SiteFirewall(Component, pulumi_type='kluster:gateway:SiteFirewall'):
    """The cluster's network and zone, and the rows of `census()` that apply.

    A row with `needs_peer_on_worker` is declared only on `peer_on_worker`,
    and every other row unconditionally. A row's address groups are declared
    because a policy present names them, once each, and the policies of each
    pair that is not shared are followed by the one `ZonePolicyOrder` that
    ranks them.

    `policies`, `orders`, `groups`, `forwards` and `reservations` hold what
    was declared, by the key the row gives it, and `settings` the site's
    gateway settings.

    `static_hosts` is the roll of names the device's own resolver answers for
    literally, a fact about the site the caller holds.
    """

    def __init__(
        self,
        name: str,
        *,
        api_url: str,
        site: str,
        peer_on_worker: bool = False,
        static_hosts: Mapping[str, IPv4Address | IPv6Address],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # A provider of its own, whose key reaches exactly the resources below,
        # built before the component registers, since a provider reaches a
        # subtree through the options the component is registered with.
        provider = controller_provider(f'{name}-unifi', api_url=api_url, site=site, opts=own_provider_opts(opts))
        super().__init__(name, opts=with_provider(opts, provider))
        self.provider = provider
        self.site = site

        child = self.child_opts()
        # An invoke inherits a provider only through a parent: given one it
        # takes that parent's, and given neither it takes the default.
        invoke = pulumi.InvokeOptions(parent=self)

        # The cluster's zone, which this program creates. Its membership is
        # stated from the network's end alone, and the zone ignores changes to
        # its `networks` (physical/gateway.md §4.2, "The zone's membership").
        self.zone = unifi.FirewallZone(
            f'{name}-zone',
            name=conventions.gateway.UNIFI_ZONE_CLUSTER,
            site=site,
            opts=self.child_opts(ignore_changes=['networks']),
        )
        zones: dict[Zone, pulumi.Input[str]] = {
            Zone.INTERNAL: unifi.get_firewall_zone_output(name=ZONE_INTERNAL, site=site, opts=invoke).id,
            Zone.EXTERNAL: unifi.get_firewall_zone_output(name=ZONE_EXTERNAL, site=site, opts=invoke).id,
            Zone.GATEWAY: unifi.get_firewall_zone_output(name=ZONE_GATEWAY, site=site, opts=invoke).id,
            Zone.CLUSTER: self.zone.id,
        }

        # The cluster VLAN itself: no DHCP server, the delegated prefix with
        # router advertisements on, the multicast DNS field at the site's
        # value, and no prefix id (physical/gateway.md §4.2, "The cluster
        # network object").
        # The site has one gateway settings object, so one row renders it.
        mapping = port_mapping()
        self.network = unifi.Network(
            f'{name}-network',
            name=conventions.gateway.UNIFI_NETWORK_CLUSTER,
            purpose=NETWORK_PURPOSE,
            subnet=CLUSTER_SUBNET,
            vlan_id=conventions.CLUSTER_VLAN.vlan_id,
            dhcp_enabled=False,
            dhcp_v6_enabled=False,
            ipv6_interface_type='pd',
            ipv6_pd_interface='wan',
            ipv6_pd_start=DELEGATED_RANGE[0],
            ipv6_pd_stop=DELEGATED_RANGE[1],
            ipv6_ra_enable=True,
            multicast_dns=True,
            upnp_lan_enabled=conventions.CLUSTER_VLAN in mapping.networks,
            firewall_zone_id=self.zone.id,
            site=site,
            opts=child,
        )

        # The site's gateway settings, adopted, owning the UPnP block and the
        # UDP timeouts. The settings resource takes an import id with the site
        # in front of it.
        self.settings = adopt(
            unifi.SettingUsg,
            unifi.SettingUsgArgs,
            f'{name}-{mapping.key}',
            import_id=f'{site}:{conventions.gateway.UNIFI_SETTING_USG_ID}',
            owned={
                'upnp': unifi.SettingUsgUpnpArgs(nat_pmp_enabled=True, secure_mode=True, wan_interface=UPNP_WAN)
                if mapping.networks
                else None,
                # `manual` is what makes the controller take the numbers below
                # rather than its own. The timeouts not named here stay the
                # console's, at the values it holds.
                'timeout_setting_preference': 'manual',
                'udp_other_timeout': UDP_FLOW_SECONDS,
                'udp_stream_timeout': UDP_FLOW_SECONDS,
                'site': site,
            },
            refused={
                'multicast_dns_enabled': (
                    'the provider refuses it on a controller above 7.0, which is what the site runs'
                ),
            },
            opts=child,
        )

        rows = [
            row
            for row in census()
            if not isinstance(row, Pair | Forward) or not row.needs_peer_on_worker or peer_on_worker
        ]
        pairs = [row for row in rows if isinstance(row, Pair)]

        self.groups: dict[str, unifi.FirewallGroup] = {}
        for policy in (policy for pair in pairs for policy in pair.policies):
            for group in (policy.source, policy.destination):
                if isinstance(group, AddressGroup) and group.key not in self.groups:
                    self.groups[group.key] = unifi.FirewallGroup(
                        f'{name}-{group.key}',
                        name=group.name,
                        type=group.kind,
                        members=[str(subnet) for subnet in group.subnets],
                        site=site,
                        # The name is stated, and the controller refuses a
                        # second firewall group under it, so a replacement
                        # created before the delete would fail.
                        opts=self.child_opts(delete_before_replace=True),
                    )

        # Each site network a row can name, looked up once by the id of its
        # controller object.
        networks = {
            network: unifi.get_network_output(id=recorded, site=site, opts=invoke).id
            for network, recorded in CONTROLLER_NETWORKS.items()
        }

        def source(policy: Policy, zone: pulumi.Input[str]) -> unifi.FirewallZonePolicySourceArgs:
            match policy.source:
                case conventions.SiteNetwork() as network:
                    return unifi.FirewallZonePolicySourceArgs(zone_id=zone, network_ids=[networks[network]])
                case AddressGroup() as group:
                    return unifi.FirewallZonePolicySourceArgs(zone_id=zone, ip_group_id=self.groups[group.key].id)
                case IPv4Address() | IPv6Address() as address:
                    return unifi.FirewallZonePolicySourceArgs(zone_id=zone, ips=[str(address)])
                case tuple() as interfaces:
                    return unifi.FirewallZonePolicySourceArgs(
                        zone_id=zone, client_macs=[interface.mac for interface in interfaces]
                    )
                case None:
                    return unifi.FirewallZonePolicySourceArgs(zone_id=zone)

        def destination(policy: Policy, zone: pulumi.Input[str]) -> unifi.FirewallZonePolicyDestinationArgs:
            match policy.destination:
                case conventions.SiteNetwork() as network:
                    return unifi.FirewallZonePolicyDestinationArgs(
                        zone_id=zone, network_ids=[networks[network]], port=policy.port
                    )
                case AddressGroup() as group:
                    return unifi.FirewallZonePolicyDestinationArgs(
                        zone_id=zone, ip_group_id=self.groups[group.key].id, port=policy.port
                    )
                case IPv4Address() | IPv6Address() as address:
                    return unifi.FirewallZonePolicyDestinationArgs(zone_id=zone, ips=[str(address)], port=policy.port)
                case None:
                    return unifi.FirewallZonePolicyDestinationArgs(zone_id=zone, port=policy.port)

        self.policies: dict[str, unifi.FirewallZonePolicy] = {}
        self.orders: dict[str, ZonePolicyOrder] = {}
        for pair in pairs:
            declared: list[unifi.FirewallZonePolicy] = []
            for policy in pair.policies:
                resource = unifi.FirewallZonePolicy(
                    f'{name}-{policy.key}',
                    name=f'{conventions.CLUSTER_NAME} {policy.title}',
                    description=policy.description,
                    action=policy.action,
                    ip_version=policy.ip_version,
                    protocol=policy.protocol,
                    source=source(policy, zones[pair.source]),
                    destination=destination(policy, zones[pair.destination]),
                    connection_state_type=policy.connection_state,
                    auto_allow_return_traffic=return_flag(policy.action, pair.destination, policy.connection_state),
                    enabled=True,
                    # Each waits for the one ranked ahead of it, so a drop or a
                    # refusal is never in force without the allow it relies on
                    # (physical/gateway.md §4.2).
                    opts=self.child_opts(depends_on=declared[-1:]),
                )
                declared.append(resource)
                self.policies[policy.key] = resource
            if pair.order is not None:
                self.orders[pair.order] = policy_order(
                    f'{name}-{pair.order}',
                    api_url=api_url,
                    site=site,
                    source_zone_id=zones[pair.source],
                    destination_zone_id=zones[pair.destination],
                    policies=declared,
                    opts=child,
                )

        self.forwards: dict[str, unifi.PortForward] = {
            row.key: unifi.PortForward(
                f'{name}-{row.key}',
                name=f'{conventions.CLUSTER_NAME} {row.title}',
                port_forward_interface='wan',
                protocol=row.protocol,
                src_ip='any',
                dst_port=str(row.port),
                fwd_ip=str(row.to),
                fwd_port=str(row.port),
                site=site,
                opts=child,
            )
            for row in rows
            if isinstance(row, Forward)
        }

        # `allow_existing` takes over the client the controller knows by the MAC,
        # where it knows one; `skip_forget_on_destroy` makes a destroy call nothing, rather
        # than have the controller forget the client and its history
        # (physical/gateway.md §4.2 rule 8).
        self.reservations: dict[str, unifi.User] = {
            row.key: unifi.User(
                f'{name}-{row.key}',
                mac=row.host.mac,
                name=row.name,
                note=row.note,
                fixed_ip=str(row.host.v4),
                network_id=networks[row.host.network],
                allow_existing=True,
                skip_forget_on_destroy=True,
                site=site,
                opts=child,
            )
            for row in rows
            if isinstance(row, Reservation)
        }

        self.static_hosts = {
            host: unifi.DnsRecord(
                f'{name}-host-{host}',
                name=host,
                type='AAAA' if isinstance(address, IPv6Address) else 'A',
                record=str(address),
                enabled=True,
                site=site,
                opts=child,
            )
            for host, address in static_hosts.items()
        }

        self.register_outputs({})


def port_mapping() -> PortMapping:
    """The census's one `PortMapping` row: the site has one gateway settings object, which one row renders."""
    rows = [row for row in _BASE_CENSUS if isinstance(row, PortMapping)]
    if len(rows) != 1:
        raise ValueError(f'the site has one gateway settings object, and the census has {len(rows)} rows for it')
    return rows[0]
