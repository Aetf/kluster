"""The home's declared hosts, by the short label a person dials them at (declarative/dns.md §2, §3).

Every device with a hostname has a name under `HOSTS_ZONE` from its lease; a
row here is for what a lease cannot give: a short label, an answer that needs
no lease, an overlay address on the tunnel and away, or a DDNS-maintained
public name. Each row takes one of these shapes so that illegal states cannot
be written:

-   `Host` is a machine on a home `SiteNetwork`. Where it is an overlay member
    its answer splits by where the asker is: its home addresses to LAN
    clients, its overlay address to overlay clients. One that is no member
    answers every client with its home addresses. Public DNS carries its
    global addresses where `internet_ssh` is set (with `CAA 0 issue ";"`), its
    overlay address where it has that alone, and nothing where it has neither.
    Only a `Host` carries `internet_ssh`, so a host open to the internet over
    ssh always carries a `SiteHost`.
-   `FixedHost` is a host whose home and tunnel answers are one ordered list
    of IPv4 addresses with no split by asker, and whose public record carries
    its overlay address. It carries no `internet_ssh`.
-   `RoamingHost` is a roaming machine with reserved IPv4 `SiteDevice` home
    interfaces and no derived ULA: LAN clients receive its home IPv4 addresses
    in declared order followed by its overlay address as fallback when away,
    overlay clients receive its overlay address alone, and public DNS carries
    its overlay address. It carries no `internet_ssh`.
-   `UplinkHost` is a machine on a site network with a fixed IPv4 and MAC, no
    derived ULA, and no overlay membership: home and tunnel clients receive
    its reserved IPv4 unscoped under `HOSTS_ZONE`, while its public name lives
    under `WAN_ZONE` (`<label>.wan.ucw.phd`, never rewritten by AdGuard Home),
    where public DNS carries `CAA 0 issue ";"` and `kluster-ddns` maintains its
    `A` and `AAAA`; it carries no `internet_ssh`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import ClassVar

import kluster.conventions.gateway as gateway
from kluster.conventions.dns import HOST_LABEL, HOSTS_ZONE, WAN_LABEL, WAN_ZONE
from kluster.conventions.homelab import HOMELAB_HOST, HOMELAB_NODE_IPV4, HOMELAB_NODE_MAC
from kluster.conventions.overlay import MEMBER_HOMELAB, MEMBER_UDM, RosterEntry, member
from kluster.conventions.site import (
    CLUSTER_VLAN,
    CONTAINER_VLAN,
    HOME_ASSISTANT,
    XPS_WIFI,
    XPS_WIRED,
    SiteDevice,
    SiteHost,
)

__all__ = (
    'GATEWAY',
    'HAOS',
    'HOMELAB',
    'HOSTS',
    'WORKER',
    'XPS',
    'FixedHost',
    'Host',
    'HostEntry',
    'RoamingHost',
    'UplinkHost',
    'ddns_entries',
    'ssh_entries',
    'validated',
)

#: A single lowercase DNS hostname label.
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
#: Ports a socket can bind to.
_PORTS = range(1, 65536)


def _refuse_label(label: str) -> None:
    if not _LABEL.fullmatch(label):
        raise ValueError(f'{label!r} is not a single lowercase DNS hostname label')


@dataclass(frozen=True)
class Host:
    """A machine at home on a site network, answered by where the asker is if it is an overlay member."""

    label: str
    at: SiteHost
    overlay: RosterEntry | None = None
    """Its entry on the overlay roster, whose address answers overlay clients
    and — where `internet_ssh` is `None` — public DNS; `None` for a machine
    that is no member, whose home addresses answer overlay clients too."""
    internet_ssh: int | None = None
    """The port the internet reaches its ssh at, the same number at the home's
    addresses as on the host, which declares the gateway's openings and the
    name it keeps with it (physical/gateway.md §4.2 rule 10); `None` for a
    host reached from home and over the overlay, or its tunnel, alone. What
    answers the port, and whom it admits, is the host's own configuration
    (physical/homelab-host.md §8)."""

    def __post_init__(self) -> None:
        _refuse_label(self.label)
        if self.internet_ssh is not None and self.internet_ssh not in _PORTS:
            raise ValueError(
                f'host {self.label!r} sets internet_ssh to {self.internet_ssh}, which no socket listens on'
            )

    @property
    def public_zone_label(self) -> str:
        """The public DNS label relative to `ZONE_SHORT`: `<label>.h`."""
        return f'{self.label}.{HOST_LABEL}'

    @property
    def name(self) -> str:
        """The split-horizon home FQDN under `HOSTS_ZONE`: `<label>.h.ucw.phd`."""
        return f'{self.label}.{HOSTS_ZONE}'

    @property
    def public_name(self) -> str:
        """The public FQDN under `ZONE_SHORT`: `<label>.h.ucw.phd`."""
        return self.name


@dataclass(frozen=True)
class FixedHost:
    """A host whose home and tunnel answers are one ordered list of IPv4 addresses, with no split by asker."""

    label: str
    addresses: tuple[IPv4Address, ...]
    """IPv4 addresses returned in this order to home and tunnelled clients alike."""
    overlay: RosterEntry
    """Its entry on the overlay roster, whose address answers public DNS."""
    internet_ssh: ClassVar[None] = None

    def __post_init__(self) -> None:
        _refuse_label(self.label)
        if not self.addresses:
            raise ValueError(f'host {self.label!r} states no home address')
        if len(set(self.addresses)) != len(self.addresses):
            raise ValueError(f'host {self.label!r} repeats an address: {self.addresses}')

    @property
    def public_zone_label(self) -> str:
        """The public DNS label relative to `ZONE_SHORT`: `<label>.h`."""
        return f'{self.label}.{HOST_LABEL}'

    @property
    def name(self) -> str:
        """The split-horizon home FQDN under `HOSTS_ZONE`: `<label>.h.ucw.phd`."""
        return f'{self.label}.{HOSTS_ZONE}'

    @property
    def public_name(self) -> str:
        """The public FQDN under `ZONE_SHORT`: `<label>.h.ucw.phd`."""
        return self.name


@dataclass(frozen=True)
class RoamingHost:
    """A roaming machine with reserved home IPv4 interfaces and no derived ULA.

    LAN clients receive each home interface's IPv4 address in declared order
    followed by the overlay address, at which a client at home that is itself
    on the overlay still reaches the machine while it is away; overlay clients
    receive the overlay address alone. Public DNS carries the overlay address directly,
    and `internet_ssh` is never set.
    """

    label: str
    home: tuple[SiteDevice, ...]
    """Reserved home interfaces in the order LAN clients try them."""
    overlay: RosterEntry
    """Its entry on the overlay roster: the LAN fallback, the overlay answer, and the public record."""
    internet_ssh: ClassVar[None] = None

    def __post_init__(self) -> None:
        _refuse_label(self.label)
        if not self.home:
            raise ValueError(f'host {self.label!r} states no home device')
        addresses = [device.v4 for device in self.home]
        if len(set(addresses)) != len(addresses):
            raise ValueError(f'host {self.label!r} repeats a home address: {tuple(addresses)}')
        macs = [device.mac.lower() for device in self.home]
        if len(set(macs)) != len(macs):
            raise ValueError(f'host {self.label!r} repeats a home MAC: {tuple(device.mac for device in self.home)}')
        if self.overlay.address in addresses:
            raise ValueError(f'host {self.label!r} repeats its overlay address {self.overlay.address} in home')

    @property
    def public_zone_label(self) -> str:
        """The public DNS label relative to `ZONE_SHORT`: `<label>.h`."""
        return f'{self.label}.{HOST_LABEL}'

    @property
    def name(self) -> str:
        """The split-horizon home FQDN under `HOSTS_ZONE`: `<label>.h.ucw.phd`."""
        return f'{self.label}.{HOSTS_ZONE}'

    @property
    def public_name(self) -> str:
        """The public FQDN under `ZONE_SHORT`: `<label>.h.ucw.phd`."""
        return self.name


@dataclass(frozen=True)
class UplinkHost:
    """A machine on a site network whose non-split public addresses `kluster-ddns` maintains under `WAN_ZONE`.

    Home and tunnel clients receive its reserved IPv4 unscoped (and empty
    `NOERROR` for `AAAA`) at `<label>` and `<label>.h.ucw.phd`. Its public name
    lives under `WAN_ZONE` (`<label>.wan.ucw.phd`), never rewritten by AdGuard
    Home, where public DNS carries `CAA 0 issue ";"` while `kluster-ddns`
    maintains both `A` and `AAAA`; `internet_ssh` is never set.
    """

    label: str
    at: SiteDevice
    """Its site network, fixed IPv4, and MAC for modified EUI-64 `AAAA` derivation."""
    internet_ssh: ClassVar[None] = None
    overlay: ClassVar[None] = None

    def __post_init__(self) -> None:
        _refuse_label(self.label)

    @property
    def public_zone_label(self) -> str:
        """The public DNS label relative to `ZONE_SHORT`: `<label>.wan`."""
        return f'{self.label}.{WAN_LABEL}'

    @property
    def name(self) -> str:
        """The split-horizon home FQDN under `HOSTS_ZONE`: `<label>.h.ucw.phd`."""
        return f'{self.label}.{HOSTS_ZONE}'

    @property
    def public_name(self) -> str:
        """The non-split public FQDN under `WAN_ZONE`: `<label>.wan.ucw.phd`."""
        return f'{self.label}.{WAN_ZONE}'


HostEntry = Host | FixedHost | RoamingHost | UplinkHost

#: Each declared host is named individually as well as listed in `HOSTS`, so a
#: declaration that means one machine binds to its entry rather than looking it
#: up by string (rfc-002 §5.3).
# 59901 is the host's main sshd, which the internet does not reach.
HOMELAB = Host('homelab', at=HOMELAB_HOST, overlay=member(MEMBER_HOMELAB), internet_ssh=59902)
HAOS = Host('haos', at=HOME_ASSISTANT)
# The gateway's proxy answers plain HTTP with a redirect to the console; SSH
# falls on to the device's own leg when the proxy refuses port 22
# (declarative/dns.md §3, §4).
GATEWAY = FixedHost(
    'gw',
    addresses=(gateway.CADDY.address, CONTAINER_VLAN.require_gateway()),
    overlay=member(MEMBER_UDM),
)
# The XPS under Arch: docked Ethernet first, built-in Wi-Fi second, overlay
# fallback third on the LAN (no EUI-64 ULA because both interfaces run
# stable-privacy IPv6), and overlay alone on the tunnel (declarative/dns.md §3).
XPS = RoamingHost(
    'xps',
    home=(XPS_WIRED, XPS_WIFI),
    overlay=member('Aetf-Arch-XPS'),
)
# The home cluster worker VM: on the cluster VLAN, which carries no ULA,
# answered IPv4-only on the LAN at `worker`/`worker.h.ucw.phd` and kept in
# public DNS at `worker.wan.ucw.phd` by `kluster-ddns`
# (declarative/dns.md §2, §3).
WORKER = UplinkHost(
    'worker',
    at=SiteDevice(network=CLUSTER_VLAN, v4=HOMELAB_NODE_IPV4, mac=HOMELAB_NODE_MAC),
)

HOSTS: tuple[HostEntry, ...] = (HOMELAB, HAOS, GATEWAY, XPS, WORKER)


def validated(hosts: Iterable[HostEntry] | None = None) -> tuple[HostEntry, ...]:
    """Every entry of `hosts` or else of `HOSTS`, refusing duplicate labels or duplicate `internet_ssh` ports.

    `HOSTS` is read at the call, so whatever table stands there then is the one
    read.
    """
    table = HOSTS if hosts is None else tuple(hosts)
    seen_labels: set[str] = set()
    taken_ports: dict[int, str] = {}
    for entry in table:
        if entry.label in seen_labels:
            raise ValueError(f'host label {entry.label!r} is declared twice')
        seen_labels.add(entry.label)
        if isinstance(entry, Host) and entry.internet_ssh is not None:
            port = entry.internet_ssh
            if port in taken_ports:
                raise ValueError(
                    f"{taken_ports[port]} and {entry.label} both take port {port} of the home's one IPv4 address"
                )
            taken_ports[port] = entry.label
    return table


def ddns_entries(hosts: Iterable[HostEntry] | None = None) -> tuple[Host | UplinkHost, ...]:
    """Each declared host whose public `A` and `AAAA` records `kluster-ddns` maintains.

    Includes every `UplinkHost` and every `Host` with `internet_ssh` set, of
    `hosts` or else of `HOSTS` read at the call.
    """
    return tuple(
        entry
        for entry in validated(hosts)
        if isinstance(entry, UplinkHost) or (isinstance(entry, Host) and entry.internet_ssh is not None)
    )


def ssh_entries(hosts: Iterable[HostEntry] | None = None) -> tuple[tuple[Host, int], ...]:
    """Each host the internet reaches by ssh, of `hosts` or else of `HOSTS`, with the port; two on one port are refused.

    IPv4 gives the whole home one address, so the port is what tells one host
    from another there. `HOSTS` is read at the call, so whatever table stands
    there then is the one read.
    """
    return tuple(
        (entry, entry.internet_ssh)
        for entry in validated(hosts)
        if isinstance(entry, Host) and entry.internet_ssh is not None
    )


_ = validated(HOSTS)
