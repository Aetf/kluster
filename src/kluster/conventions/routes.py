"""How each application is reached: its `Exposure`, and what the census of them derives.

An application's exposure answers the two questions cluster/architecture.md
§3.6 asks of every deployment: *which audience* and *how*. Which audience is
three peers, `internet`, `lan` and `media`, the same fields on every row where
they mean something. How is the row's type: a `Route`, a `Passthrough` or a
`PortRedirect` goes through a Gateway's proxy, by name, and a `Port` is raw, at
a Gateway's address. A field that is set puts the row on one Gateway of that
audience. `internet` has two, the cluster's and the home site's, and the
field's value says which: `SiteForward` is the home site's, and every other
value the cluster's. The field's type carries what only that audience and that
way of reaching it mean, so a combination that means nothing cannot be written
(declarative/dns.md §5). What a type cannot say is refused where the row is
constructed, so a census that holds one does not load.

`EXPOSURES` maps each application to its exposure, and it is the census: the
rows `dns`, `physical` and `k8s-base` read derive from it, and an application's
component receives its own (declarative/README.md §2). Three programs read it,
which is what places it here rather than in any one stack's area.

Derived from the census here rather than in a reader, because more than one
program reads each:

-   **The served zones** (`served_zones`), the zones the cluster issues a
    certificate for: `k8s-base` declares one certificate per zone, and the
    `credentials` command scopes the DNS-01 token to the same set (rfc-007
    §5.2).
-   **The served apexes** (`apex_zones`), the zones whose apex the cluster
    answers: `dns` addresses each at the balancer, where `k8s-base` gives each
    a listener.
-   **The public names** (`public_names`), each name the census publishes a
    record for, the front that record leads to and whether it is proxied,
    which the stack that declares each application publishes and the `dns`
    stack's records are held against.
-   **The raw ports** (`ports`), which `physical` reads for the balancer's
    listeners and the site's forward and pinhole, and `apps` for the
    Services.

The **route label** (`ROUTE_LABEL`) is what a namespace carries for a route
declared in it to attach to a Gateway: the Gateways' `allowedRoutes` select on
it, and the component declaring a route sets it on its namespace.

Read qualified -- `conventions.routes.EXPOSURES` -- because the names a row is
built from are common nouns that mean one particular thing only while the
census stands beside them: `Route`, `Port`, `Host`, `Direct`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from ipaddress import IPv4Address
from types import MappingProxyType

from kluster.conventions.cluster import MONITORING_NAMESPACE, Transports
from kluster.conventions.dns import FRONT_CLUSTER, FRONT_HOME, PRIMARY_ONLY, WEB_ZONES, ZONE_PRIMARY, FrontName
from kluster.conventions.homelab import HOMELAB_HOST_LEG_IPV4
from kluster.conventions.identity import LABEL_DOMAIN
from kluster.conventions.site import HOME_ASSISTANT, HOME_ASSISTANT_PORT, UPS_CARD

__all__ = (
    'BARE',
    'EXPOSURES',
    'PROXIED',
    'RAW_PORT',
    'REWRITE',
    'ROUTE_LABEL',
    'SITE_FORWARD',
    'Answers',
    'Apex',
    'Balancer',
    'Bare',
    'Dedicated',
    'Device',
    'Direct',
    'Exposure',
    'Gate',
    'Heard',
    'Held',
    'Host',
    'Passthrough',
    'Port',
    'PortRedirect',
    'Proxied',
    'PublicName',
    'Rewrite',
    'Route',
    'RouteRow',
    'SiteForward',
    'Ungated',
    'Vip',
    'apex_zones',
    'ports',
    'public_names',
    'served_zones',
    'unwrapped',
)


def _refuse_name(host: str, *, what: str) -> None:
    """Refuse a name a row publishes that is no name at all.

    A row's name is a label under each zone it is published in, so an empty
    one publishes the zone's apex under a row that does not say so, and `@` is
    the apex spelled out: a website's apex is an `Apex`, whose record the
    `dns` stack holds.
    """
    if not host:
        raise ValueError(f'{what} names no host')
    if host == '@':
        raise ValueError(f"{what} names the apex as its host; a website's apex is an `Apex`")


#: The ports a socket can be bound to: 0 asks the kernel for any, and the
#: field is sixteen bits.
_PORTS = range(1, 65536)


def _refuse_port(port: int, *, what: str) -> None:
    if port not in _PORTS:
        raise ValueError(f'{what} is on port {port}, which no socket listens on')


class Gate(Enum):
    """What the authentication filter asks the portal for, on a name it gates."""

    SESSION = 'session'
    """The portal's session, which a browser follows a redirect to get."""
    BASIC = 'basic'
    """HTTP Basic, for a client that cannot follow a redirect."""
    EITHER = 'either'
    """HTTP Basic of a request that carries it, and the session of any other,
    for a name that browsers share with clients that cannot follow a
    redirect."""


@dataclass(frozen=True)
class Proxied:
    """On `internet`: at the cluster's front, published behind the proxy."""


@dataclass(frozen=True)
class Direct:
    """On `internet`: at the cluster's front, published past the proxy, and why (declarative/dns.md §2)."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason:
            raise ValueError('a name published direct says why')


@dataclass(frozen=True)
class Rewrite:
    """On `lan` or `media`: the name is rewritten to that Gateway's VIP for a home client."""


@dataclass(frozen=True)
class Bare:
    """On `lan`: rewritten as `Rewrite` is, with the bare label and `<label>.h.ucw.phd` rewritten to the LAN VIP and the bare label redirected to the full name on `lan-gw`."""


@dataclass(frozen=True)
class Ungated:
    """On `lan` or `media`: rewritten as `Rewrite` is, with the row's gate left off this side, and why."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason:
            raise ValueError("a home side the row's gate is left off says why")


#: The plain values: published behind the proxy, and the two home sides.
PROXIED = Proxied()
REWRITE = Rewrite()
BARE = Bare()


def _refuse_sides(lan: object, media: object, *, what: str) -> None:
    """Refuse a row on both home Gateways.

    A host has one rewrite, and the media VIP already answers every home
    network the LAN VIP does, so a row on `media` serves the whole home.
    """
    if lan is not None and media is not None:
        raise ValueError(
            f'{what} sets both `lan` and `media`; a name has one rewrite, and `media` answers the whole home'
        )


class Answers(Enum):
    """How an application answers the requests of a route, which decides what its objective holds it to at the front door (declarative/workloads.md §1)."""

    SINGLE = 'single'
    """Single requests and answers: the route is held to its errors and to a
    latency, read at Envoy."""
    HELD_OPEN = 'held-open'
    """It holds a request open until there is news, or for as long as a
    transfer lasts, which a latency read at Envoy counts as the request's
    whole wait: the route is held to its errors alone."""


#: What the Gateway API takes as the path of a match, exact or by prefix
#: (v1.6.1, `gateway.networking.k8s.io_httproutes.yaml` L3549-3602 of its
#: experimental definitions): one that starts with a slash, is written in the
#: characters a path has, each other one percent-encoded, is no longer than
#: this, and holds nothing that a server or a proxy on the way may normalize
#: away, which are an empty segment, `.`, `..` and an encoded slash.
_PATH = re.compile(r"/(?:[-A-Za-z0-9/._~!$&'()*+,;=:@]|%[0-9a-fA-F]{2})*")
_NORMALIZED = re.compile(r'//|/\.{1,2}(?:/|\Z)|%2[fF]')
_LONGEST_PATH = 1024


@dataclass(frozen=True)
class Route:
    """An application reached over HTTPS by name, by the audiences it sets."""

    host: str
    """The label, relative to each zone it is published in."""
    internet: Proxied | Direct | SiteForward | None = None
    lan: Rewrite | Bare | Ungated | None = None
    media: Rewrite | Ungated | None = None
    gate: Gate | None = None
    """What the gate asks the portal for; `None` for no gate. It stands on
    every side the row sets, whichever way a request came, but a home side
    that is `Ungated` (declarative/dns.md §5)."""
    cookies: str = ''
    """What the application behind the gate keeps in a cookie of its own, for
    one that reads it; empty, as for an application that reads none, takes
    every cookie off the row's requests, on each of its sides. The portal's
    session is a cookie of the same header, and a route takes the header off
    whole or not at all, so a row that says this hands its application the
    session of whoever is signed in at the portal, which opens all that their
    account opens (threat-model.md §4)."""
    zones: tuple[str, ...] = PRIMARY_ONLY
    """Which zones serve the application. The default is the primary alone: a
    name costs a certificate in every zone it is published in, so a row names
    another zone by saying so in the open."""
    answers: Answers = Answers.SINGLE
    """How the application answers the route's requests: a route that holds
    one open says so here, on the row. The front door's readings find such a
    route by its application's key in `EXPOSURES`, read as the namespace of
    the Services its routes forward to, so the latency leaves out every route
    of that application, and that key is the namespace
    (`kluster.lib.monitoring.readings.HELD_OPEN`)."""
    paths: tuple[str, ...] = ()
    """The paths the name is answered at, each matched whole, on every Gateway
    the row is on, gated or not; any other path is answered `404` there, but for
    what a part takes. Empty, as for most applications, admits every path. An
    application whose server answers something the row is not to publish, a
    health answer among it, names what it does publish."""
    parts: tuple[str, ...] = ()
    """The paths that a server other than the row's own answers, each with
    every path under it, by whole segments: `/api` takes `/api`, `/api/` and
    `/api/v1`, and leaves `/apis` to the row's own server. All else that the
    row says holds of a part as of the rest of the name: its Gateways, its
    gate or that it has none, its cookies and how it answers. No part is
    under another, and none of `paths` is under a part, so each request is
    one server's (declarative/dns.md §5)."""

    def __post_init__(self) -> None:
        what = f'the route {self.host!r}'
        _refuse_name(self.host, what='a route')
        if self.internet is None and self.lan is None and self.media is None:
            raise ValueError(f'{what} sets none of `internet`, `lan` and `media`, so nobody reaches it')
        _refuse_sides(self.lan, self.media, what=what)
        if isinstance(self.lan or self.media, Ungated) and (self.gate is None or self.internet is None):
            raise ValueError(f'{what} says why its home side is open and has no gate on another side')
        if self.cookies and self.gate is None:
            raise ValueError(
                f'{what} says what its application keeps in a cookie, which nothing takes off without a gate'
            )
        if not self.zones:
            raise ValueError(f'{what} is published in no zone')
        named = (*self.paths, *self.parts)
        for path in named:
            if _PATH.fullmatch(path) is None or _NORMALIZED.search(path) or len(path) > _LONGEST_PATH:
                raise ValueError(f'{what} names the path {path!r}, which no route of the Gateway API matches')
        if len(set(self.paths)) != len(self.paths):
            raise ValueError(f'{what} admits a path twice')
        for part in self.parts:
            if part.endswith('/'):
                raise ValueError(
                    f'{what} has a part at {part!r}, and a part is whole segments: with no slash at its end it takes '
                    'the same paths, and the whole of a name is no part of it'
                )
            # The part itself is one of them.
            taken = [path for path in named if path == part or path.startswith(f'{part}/')]
            if len(taken) > 1:
                raise ValueError(f'{what} names {taken}, each of which its part {part!r} takes')

    @property
    def ungated_on_internet(self) -> bool:
        """Whether the application is reached from the internet with no gate in front of it, however its name is published."""
        return self.internet is not None and self.gate is None


@dataclass(frozen=True)
class Passthrough:
    """TLS the pod terminates, on 443, by name: the Gateways pass it on unread and hold no certificate for it."""

    host: str
    """The label, in the primary zone."""
    internet: Direct | None = None
    lan: Rewrite | None = None
    media: Rewrite | None = None

    def __post_init__(self) -> None:
        what = f'the passthrough {self.host!r}'
        _refuse_name(self.host, what='a passthrough')
        if self.internet is None and self.lan is None and self.media is None:
            raise ValueError(f'{what} sets none of `internet`, `lan` and `media`, so nobody reaches it')
        _refuse_sides(self.lan, self.media, what=what)

    @property
    def zones(self) -> tuple[str, ...]:
        """The primary alone: a passthrough takes no certificate, so no other zone is served for it."""
        return PRIMARY_ONLY


@dataclass(frozen=True)
class PortRedirect:
    """HTTPS by name in the primary, answered by the Gateway with a redirect to the same name at a raw port of its exposure.

    It is for a client that names a raw HTTPS port's server with no port, and
    so dials 443 (Aetf/kluster-ops#723). The Gateway ends that leg's TLS on the
    zone's wildcard certificate and answers every request with a `308` to
    `https://<host>:<port>`, path and query kept, which forwards nothing and
    asks the portal nothing. What the client presents only to the pod, a
    client certificate, it presents on the second leg, where the pod asks for
    it. The port is a `Port` of the same exposure that serves every Gateway
    the redirect is on at the redirect's host, which `Exposure` holds.

    **It is a removable layer.** A pod that terminates its own TLS on 443 is a
    `Passthrough`, which no Gateway carries at the pinned Cilium, since
    Cilium drops a TLS passthrough listener together with the zone's wildcard
    HTTPS listener on the same port
    (`kluster.components.cilium.gateways.refuse_passthrough`).
    When the pin serves an exact passthrough beside a wildcard
    (cilium/cilium#48092, after kubernetes-sigs/gateway-api#4271), the row
    becomes a `Passthrough` of the same host and sides, and the port it names
    goes with its listener, which leaves its clients as they are. The layer
    is, today:

    -   this class, and its member of the type parameters of `Held` and
        `RouteRow`, of `unwrapped`'s return, of `row_gateways`
        (`kluster.components.apps.exposure`) and of the Gateways' row walk
        (`kluster.components.cilium.gateways`);
    -   its relation in `Exposure` (`_lands`);
    -   its cell, `kluster.components.apps.exposure.redirect_routes`, and the
        split in `kluster.components.apps.exposure.expose` that hands it the
        port redirects and needs no backend for them;
    -   the acceptance in `kluster.components.apps.stdiscosrv._discovery`,
        and the arm in `kluster.components.apps.static_site.served_names`;
    -   the discovery server's row in `EXPOSURES`, which becomes the
        `Passthrough`, and its 8443 `Port` with the balancer's listener for
        it, which goes in one `physical` apply;
    -   what reads that `Port`: `kluster.components.apps.stdiscosrv`, whose
        listen port, Services and certificate come from it, and
        `kluster.components.apps.syncthing._announce_server`, which renders
        the NAS instance's discovery address with that port;
    -   the comment on the Cilium pin in `versions/k8s-base.yaml` and the reading of
        operations.md §2.2 that a Cilium bump makes for it;
    -   the cases of the tests that build one, in `test_conventions`,
        `test_apps`, `test_apps_stdiscosrv`, `test_dns_rewrites` and
        `test_front_door`;
    -   the prose that states it: every document and docstring that names
        `PortRedirect`, and migration.md §2's stdiscosrv entry ("a redirect
        on 443").

    The `Passthrough` it becomes is served once the refusals that stand in
    for its listener today
    (`kluster.components.cilium.gateways.refuse_passthrough`) give way to
    that listener.
    """

    host: str
    """The label, in the primary zone."""
    port: int
    """The raw port the client is sent to, at the same name."""
    internet: Direct | None = None
    lan: Rewrite | None = None
    media: Rewrite | None = None

    def __post_init__(self) -> None:
        what = f'the redirect {self.host!r}'
        _refuse_name(self.host, what='a redirect')
        _refuse_port(self.port, what=what)
        if self.internet is None and self.lan is None and self.media is None:
            raise ValueError(f'{what} sets none of `internet`, `lan` and `media`, so nobody reaches it')
        _refuse_sides(self.lan, self.media, what=what)

    @property
    def zones(self) -> tuple[str, ...]:
        """The primary alone: the port it sends a client to is dialed at a name in the primary."""
        return PRIMARY_ONLY


@dataclass(frozen=True)
class Apex:
    """A website's apex, on `internet`; the `dns` stack holds its address, as the web origin."""

    zones: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.zones:
            raise ValueError('an apex is the apex of no zone')


@dataclass(frozen=True)
class Host:
    """A name a raw port is dialed at, in the primary zone, published direct: a raw port cannot cross the proxy."""

    label: str

    def __post_init__(self) -> None:
        _refuse_name(self.label, what='a raw port')


@dataclass(frozen=True)
class Held[T: (Route, Passthrough, PortRedirect, Host)]:
    """A row whose name the legacy VPS still holds (rfc-008 §3.3).

    A held row's route attaches to its Gateways, and the row publishes no
    record and no rewrite: the name resolves where the legacy side publishes
    it until the cut takes the wrapper off. A row on `internet` is held
    exactly while a record of the `dns` stack points its name at the legacy
    VPS, which the census tests hold as a relation.

    The wrapper is a migration-period statement, and it leaves with the last
    such record: this class, the branch in each derivation that reads it, and
    that relation test go together, and no row changes shape.
    """

    row: T


@dataclass(frozen=True)
class Balancer:
    """`internet` at the balancer, with the names it publishes for the port.

    A front that publishes none is dialed at a name another row publishes:
    the one its home side shares, as the peer port's and the discovery
    server's are at `syncapi`, which the discovery server's redirect
    publishes.
    """

    hosts: tuple[Host | Held[Host], ...] = ()

    def __post_init__(self) -> None:
        labels = [host.row.label if isinstance(host, Held) else host.label for host in self.hosts]
        if len(labels) != len(set(labels)):
            raise ValueError(f'a balancer front names a host twice: {labels}')


@dataclass(frozen=True)
class Dedicated:
    """`internet` at the dedicated node's own address, which no listener of the balancer forwards to."""


@dataclass(frozen=True)
class SiteForward:
    """On `internet`: at the home site's front, the worker's own addresses, past every cloud node and the proxy.

    A `Route` is answered there by `wan-gw`, behind its gate, and its name is
    published at the front's (`conventions.FRONT_HOME`). A `Port` is answered
    there by its Service, beside that Gateway, through the forward and the
    pinhole `physical` declares for it.
    """


@dataclass(frozen=True)
class Vip:
    """`lan` or `media` at that Gateway's VIP, with the name a home client dials it at."""

    host: str

    def __post_init__(self) -> None:
        _refuse_name(self.host, what="a raw port's VIP")


@dataclass(frozen=True)
class Heard:
    """`lan` or `media`: found by a packet that stays on its segment, which a relay on the host carries to the VIP."""

    group: IPv4Address | None = None
    """The multicast group the client sends to; `None` is the broadcast."""

    def __post_init__(self) -> None:
        # The relay joins the group, and an address that is no group carries
        # nothing to join, with no error anywhere.
        if self.group is not None and not self.group.is_multicast:
            raise ValueError(f'a heard side joins {self.group}, which is no multicast group')


@dataclass(frozen=True)
class Port:
    """A raw port, at the addresses of the Gateways it is on."""

    name: str
    """What the port serves, never its number: what is declared for it is
    named after it."""
    port: int
    transports: Transports
    internet: Balancer | Dedicated | SiteForward | None = None
    lan: Vip | Heard | None = None
    media: Vip | Heard | None = None

    def __post_init__(self) -> None:
        what = f'the port {self.name!r}'
        if not self.name:
            raise ValueError('a raw port has no name, and what is declared for it is named after it')
        _refuse_port(self.port, what=what)
        if self.internet is None and self.lan is None and self.media is None:
            raise ValueError(f'{what} sets none of `internet`, `lan` and `media`, so nobody reaches it')
        _refuse_sides(self.lan, self.media, what=what)
        heard = isinstance(self.lan, Heard) or isinstance(self.media, Heard)
        if heard and self.transports is not Transports.UDP:
            raise ValueError(f'{what} is heard, and only a packet is heard: it is served on UDP alone')


@dataclass(frozen=True)
class Device:
    """A machine at home that answers in place of pods, through a relay on the worker."""

    address: IPv4Address
    port: int
    self_signed: bool = False
    """It serves TLS on a certificate of its own."""

    def __post_init__(self) -> None:
        _refuse_port(self.port, what=f'the device at {self.address}')


type RouteRow = Route | Passthrough | PortRedirect | Apex | Held[Route] | Held[Passthrough] | Held[PortRedirect]


@dataclass(frozen=True)
class Exposure:
    """How one application is reached."""

    routes: tuple[RouteRow, ...] = ()
    ports: tuple[Port, ...] = ()
    device: Device | None = None

    def __post_init__(self) -> None:
        if not self.routes and not self.ports:
            raise ValueError('an exposure states no route and no port')
        if self.device is not None and (
            self.ports or not self.routes or not all(isinstance(unwrapped(row), Route) for row in self.routes)
        ):
            raise ValueError("a device's relay forwards to one port, so it backs `Route`s alone")
        named = [row for row in map(unwrapped, self.routes) if isinstance(row, Route)]
        # A route sets some audience, so one with no home side is on `internet` alone.
        internet_alone = [row.host for row in named if row.lan is None and row.media is None]
        home_alone = [row.host for row in named if row.internet is None]
        if internet_alone and home_alone:
            raise ValueError(
                f'the routes {internet_alone[0]!r} and {home_alone[0]!r} are one service under two names: '
                'a service reached from home and from outside has one name, its home side a field of that row'
            )
        for row in map(unwrapped, self.routes):
            if isinstance(row, PortRedirect) and not any(_lands(port, row) for port in self.ports):
                raise ValueError(
                    f'the redirect {row.host!r} sends a client to port {row.port}, which no TCP port of its exposure '
                    f'serves at {row.host!r} on every Gateway the redirect is on'
                )


def _lands(port: Port, row: PortRedirect) -> bool:
    """Whether a client the redirect sends on lands on `port`, whichever Gateway the redirect answered it at.

    The client dials the redirect's own host again, at the redirect's port
    and over TCP. From outside, the host's record leads to the cluster's front,
    which the balancer answers. At home, it is the rewrite of the redirect's
    side, which is that Gateway's VIP; the port answers there only where its
    own side on that Gateway is `Vip(host)`.
    """
    home = Vip(row.host)
    return (
        port.port == row.port
        and 'tcp' in port.transports.protocols
        and (row.internet is None or isinstance(port.internet, Balancer))
        and (row.lan is None or port.lan == home)
        and (row.media is None or port.media == home)
    )


def unwrapped(row: RouteRow) -> Route | Passthrough | PortRedirect | Apex:
    """The row itself, whether the legacy VPS holds it or not."""
    return row.row if isinstance(row, Held) else row


#: The website co-host: the website zone that is not the primary.
(_COHOST,) = (zone for zone in WEB_ZONES if zone != ZONE_PRIMARY)


#: Every application's exposure, by application. A row whose listener or
#: forward `physical` declares ahead of its application stands here before the
#: application's component is wired, because `physical` reads it (rfc-008
#: §3.1); every other row arrives with its application's land.
EXPOSURES: Mapping[str, Exposure] = MappingProxyType(
    {
        # The interface, through the proxy behind the portal's session, which
        # holds its event request open until there is news. It is sent its
        # cookies: a page of it that is asked for without the cookie of its
        # token is given a new one, and the server keeps the newest few, so
        # one browser's page would end another's. The peer port, at the
        # balancer for a roaming device and at the LAN VIP for one at home,
        # dialed at `syncapi`, its home side's name. The name's record is
        # the discovery server's redirect's, the one row by name on it.
        'syncthing': Exposure(
            routes=(
                Route(
                    'sync',
                    internet=PROXIED,
                    gate=Gate.SESSION,
                    cookies='the token it holds each call of its interface to',
                    answers=Answers.HELD_OPEN,
                ),
            ),
            ports=(Port('syncthing', 22000, Transports.TCP_AND_UDP, internet=Balancer(), lan=Vip('syncapi')),),
        ),
        # The discovery server, on a port of its own at the balancer and at
        # the LAN VIP, dialed at `syncapi`; and on 443 at the same name, by a
        # redirect to that port for a device that names the server with no
        # port (Aetf/kluster-ops#723). The redirect is the one row by name
        # on `syncapi`, so it publishes the name's record, which both raw
        # ports are dialed at.
        'stdiscosrv': Exposure(
            routes=(
                PortRedirect(
                    'syncapi',
                    8443,
                    internet=Direct(
                        "the name's raw ports, the discovery server's and the peer port, which the proxy does not carry"
                    ),
                    lan=REWRITE,
                ),
            ),
            ports=(Port('stdiscosrv', 8443, Transports.TCP, internet=Balancer(), lan=Vip('syncapi')),),
        ),
        # The torrent server's interface (rfc-008 §5.7), through the proxy
        # behind the portal's session and at home on `lan`, open there to the
        # applications that sign in at the server itself; it polls the
        # server with short requests, and holds none open. And its peer port,
        # through the site's forward and pinhole: inbound peer traffic lands
        # where its outbound traffic leaves, the worker's own address.
        'qbittorrent': Exposure(
            routes=(
                Route(
                    'bt',
                    internet=PROXIED,
                    lan=Ungated('until the gate admits the applications that dial it'),
                    gate=Gate.SESSION,
                    cookies='the session of its own sign-in',
                ),
            ),
            ports=(Port('qbittorrent-peer', 53363, Transports.TCP_AND_UDP, internet=SiteForward()),),
        ),
        # seedwatch, the reaper beside that server, at home on `lan` alone,
        # since its interface deletes torrents and asks for no sign-in.
        'seedwatch': Exposure(routes=(Route('seedwatch', lan=REWRITE),)),
        # hath leaves and arrives on one address of its own.
        'hath': Exposure(ports=(Port('hath', 60011, Transports.TCP, internet=Dedicated()),)),
        # The portal, through the proxy and at home on `lan`
        # (`conventions.sso.portal_row`).
        'authelia': Exposure(routes=(Route('auth', internet=PROXIED, lan=REWRITE),)),
        # The blog, one site on the apex and `www` of each website zone
        # (rfc-008 §5.3), through the proxy: an apex publishes no record, its
        # address being the `dns` stack's web origin, and `www` publishes its
        # own.
        'blog': Exposure(routes=(Apex(WEB_ZONES), Route('www', internet=PROXIED, zones=WEB_ZONES))),
        # Wave A2's applications by name, each through the proxy (rfc-008
        # §5.3): the expense splitter and the homeserver, each signing in
        # through the portal with no gate of its own, the homeserver holding
        # its clients' sync request open until there is news; and the WebDAV
        # server, behind the portal's HTTP Basic for clients that cannot
        # follow a redirect.
        'splitpro': Exposure(routes=(Route('split', internet=PROXIED),)),
        'matrix': Exposure(routes=(Route('matrix', internet=PROXIED, answers=Answers.HELD_OPEN),)),
        'webdav': Exposure(routes=(Route('dav', internet=PROXIED, gate=Gate.BASIC),)),
        # Wave B's devices, each answered by a relay to it (rfc-008 §4.1,
        # §5.5): Home Assistant, through the proxy and at home on `media`,
        # which every home network reaches, the IoT VLAN among them, holding
        # its app's socket open until there is news; the UPS
        # card, at home alone, on a certificate it signs itself; and
        # thread-dashboard, at home alone, at the homelab host's leg on the
        # cluster VLAN, on the port the host serves it on
        # (physical/homelab-host.md §2).
        'haos': Exposure(
            routes=(Route('haos', internet=PROXIED, media=REWRITE, answers=Answers.HELD_OPEN),),
            device=Device(HOME_ASSISTANT.v4, HOME_ASSISTANT_PORT),
        ),
        'ups': Exposure(routes=(Route('ups', lan=REWRITE),), device=Device(UPS_CARD.v4, 443, self_signed=True)),
        'thread': Exposure(routes=(Route('thread', lan=REWRITE),), device=Device(HOMELAB_HOST_LEG_IPV4, 8480)),
        # The doors, three static sites through the proxy: the apex of
        # `jiahui.love`, which publishes no record, its address being the
        # `dns` stack's; and `game` and `games` in the website co-host's zone
        # (rfc-008 §5.5).
        'doors': Exposure(
            routes=(
                Apex(('jiahui.love',)),
                Route('game', internet=PROXIED, zones=(_COHOST,)),
                Route('games', internet=PROXIED, zones=(_COHOST,)),
            )
        ),
        # Grafana, which the monitoring component of `k8s-base` declares
        # under its namespace: through the proxy, signing in through the
        # portal with no gate of its own, and at home on `lan`, holding its
        # live dashboards' socket open until there is news.
        MONITORING_NAMESPACE: Exposure(
            routes=(Route('mon', internet=PROXIED, lan=REWRITE, answers=Answers.HELD_OPEN),)
        ),
        # Wave B's applications with a store of their own (rfc-008 §5.5):
        # golinks, at home on `lan` alone, since anyone who reaches it may
        # edit a link, and at its bare label too, the name typed into a
        # browser at home (`go/<link>`); emailproxy, a raw port at the LAN
        # VIP dialed at `imap`, on TLS it serves itself; and spoolman, through
        # the proxy behind the portal's session and at home on `media`,
        # open there to the printer on the IoT VLAN, whose socket it holds
        # open until there is news.
        'golinks': Exposure(routes=(Route('go', lan=BARE),)),
        'emailproxy': Exposure(ports=(Port('imap', 1993, Transports.TCP, lan=Vip('imap')),)),
        'spoolman': Exposure(
            routes=(
                Route(
                    'spool',
                    internet=PROXIED,
                    media=Ungated('the printer, which has no account at the portal'),
                    gate=Gate.SESSION,
                    answers=Answers.HELD_OPEN,
                ),
            )
        ),
        # The memory service, a resource server of the portal
        # (declarative/workloads.md §4): through the proxy with no gate, in
        # the primary zone alone, since its address is what a token for it
        # names; and at the MCP endpoint and the metadata document that says
        # who issues those tokens alone, so its health answer stays inside.
        'memhub': Exposure(
            routes=(
                Route(
                    'memory',
                    internet=PROXIED,
                    paths=('/mcp', '/.well-known/oauth-protected-resource/mcp'),
                ),
            )
        ),
        # The photo library, Wave C's first (rfc-008 §5.6): past the proxy,
        # which refuses a body over its limit where immich sends an asset
        # whole, and at home on `lan`, so an upload from home never crosses
        # the uplink. An upload, a video and the interface's socket each hold
        # their request open for as long as their content lasts.
        'immich': Exposure(
            routes=(
                Route(
                    'photos',
                    internet=Direct('uploads larger than the proxy accepts'),
                    lan=REWRITE,
                    answers=Answers.HELD_OPEN,
                ),
            )
        ),
        # The media server (rfc-008 §5.6): through the proxy with no gate,
        # signing in through the portal, and at home on `media`, which a
        # television on either home VLAN reaches. A video and the interface's
        # socket each hold their request open for as long as they last. Its
        # discovery is a broadcast to a port fixed in the server's code, heard
        # on the home segments.
        'jellyfin': Exposure(
            routes=(Route('tube', internet=PROXIED, media=REWRITE, answers=Answers.HELD_OPEN),),
            ports=(Port('jellyfin-discovery', 7359, Transports.UDP, media=Heard()),),
        ),
        # The anime library's metadata server (rfc-008 §5.6), at home on `lan`
        # alone, since its own sign-in is all that guards it. The web
        # interface in the pinned image (Shoko-WebUI 2.5.1) keeps a SignalR
        # connection to the server's `/signalr/aggregate`, a socket or a long
        # poll, open for as long as a page is.
        'shoko': Exposure(routes=(Route('shoko', lan=REWRITE, answers=Answers.HELD_OPEN),)),
        # The media library shared with people outside the home
        # (declarative/workloads.md §4), behind the portal's HTTP Basic, for
        # clients that cannot follow a redirect: at the home site's front,
        # since a film is tens of GB, past the proxy and past every cloud
        # node. A download holds its request open for as long as it lasts.
        # It has no home side, since the people it is for are outside.
        'library': Exposure(
            routes=(Route('library', internet=SiteForward(), gate=Gate.BASIC, answers=Answers.HELD_OPEN),)
        ),
    }
)


#: The label a namespace carries for an `HTTPRoute` declared in it to attach
#: to a Gateway, as the one-entry mapping both sides use: the namespace's
#: labels, and the `matchLabels` of each Gateway's `allowedRoutes`. A route in
#: a namespace without it -- one a chart installs, say -- attaches to nothing.
ROUTE_LABEL: Mapping[str, str] = MappingProxyType({f'{LABEL_DOMAIN}/routes': 'attach'})


def _census(exposures: Iterable[Exposure] | None) -> tuple[Exposure, ...]:
    """The exposures given, or the census's, read when called rather than when the module was imported."""
    return tuple(EXPOSURES.values() if exposures is None else exposures)


def served_zones(exposures: Iterable[Exposure] | None = None) -> tuple[str, ...]:
    """The zones the cluster serves, which is where it issues a certificate: the primary, then every zone a row takes one in.

    **The primary is served by definition**, not by a row: the cluster's own
    endpoints are names under it, and so is the first certificate the cluster
    issues, which comes before the first application's row does. Every other
    zone is served because a `Route` or an `Apex` publishes in it, held or
    not, since verifying a held row needs the zone's certificate. A
    `Passthrough` and a raw port's `Host` take none: the pod holds the one,
    and the other is no TLS of the cluster's. A `PortRedirect` is answered on the
    primary's, which is served by definition.

    In that order, each zone once, so a reader that declares one resource per
    zone declares them in the same order on every run. `exposures` is the
    census unless given.
    """
    zones = [ZONE_PRIMARY]
    for exposure in _census(exposures):
        for row in map(unwrapped, exposure.routes):
            if not isinstance(row, Route | Apex):
                continue
            for zone in row.zones:
                if zone not in zones:
                    zones.append(zone)
    return tuple(zones)


def apex_zones(exposures: Iterable[Exposure] | None = None) -> tuple[str, ...]:
    """The zones an `Apex` names, once each, in census order: the zones whose apex the cluster answers."""
    zones = (
        zone
        for exposure in _census(exposures)
        for row in exposure.routes
        if isinstance(row, Apex)
        for zone in row.zones
    )
    return tuple(dict.fromkeys(zones))


@dataclass(frozen=True)
class PublicName:
    """One name the census publishes a record for: a CNAME to a front's name, in one zone."""

    host: str
    zone: str
    front: FrontName
    unproxied: str
    """Why the record is published past the proxy; empty where it is proxied."""


#: Why a raw port's name is published direct.
RAW_PORT = 'a raw port, which the proxy does not carry'
#: Why a name at the home site's front is published direct.
SITE_FORWARD = "served at the home site's own address, which a client reaches past the proxy"


def _published(exposure: Exposure) -> Iterator[PublicName]:
    for row in exposure.routes:
        if isinstance(row, Held | Apex):
            continue
        match row.internet:
            case Proxied():
                front, unproxied = FRONT_CLUSTER, ''
            case Direct(reason):
                front, unproxied = FRONT_CLUSTER, reason
            case SiteForward():
                front, unproxied = FRONT_HOME, SITE_FORWARD
            case None:
                continue
        yield from (PublicName(row.host, zone, front, unproxied) for zone in row.zones)
    for port in exposure.ports:
        if isinstance(port.internet, Balancer):
            for host in port.internet.hosts:
                if isinstance(host, Host):
                    yield PublicName(host.label, ZONE_PRIMARY, FRONT_CLUSTER, RAW_PORT)


def public_names(exposures: Iterable[Exposure] | None = None) -> tuple[PublicName, ...]:
    """Every name the census publishes, once each, in census order.

    A row by name on `internet` publishes its host in each of its zones, at
    the front its value names, and a raw port's `Host` in the primary, at the
    cluster's; a held row publishes nothing, and an `Apex` nothing either,
    since its address is the `dns` stack's web origin. Rows that share a host
    publish one record: the first row's, which the census invariants hold to
    be direct and at the cluster's front wherever a `Host` shares it (rfc-008
    §4.1, "one host, one answer").
    """
    names: dict[tuple[str, str], PublicName] = {}
    for exposure in _census(exposures):
        for name in _published(exposure):
            _ = names.setdefault((name.host, name.zone), name)
    return tuple(names.values())


def ports(exposures: Iterable[Exposure] | None = None) -> tuple[Port, ...]:
    """Every raw port the census holds, in census order."""
    return tuple(port for exposure in _census(exposures) for port in exposure.ports)
