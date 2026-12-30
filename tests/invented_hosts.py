"""A table of the home's hosts that stands in for the declared one.

A case about declared hosts holds no real host's name, address or port: it
stands this table in with `standing_in` and reads what it expects off `HOSTS`,
`DDNS_HOSTS`, `SSH_HOSTS` and `OVERLAY_ONLY_HOSTS`. `alpha` and `beta` are
`Host` entries open to the internet so a case holding for a single host and not
for each is caught, and `gamma` is a `Host` without `internet_ssh`, all on the
server LAN (the network whose controller object's id the gateway records);
beside them sit `delta`, a `FixedHost` with documentation addresses, `epsilon`,
a `RoamingHost` with multiple `SiteDevice` interfaces, and `zeta`, an
`UplinkHost` on the cluster VLAN, and `eta`, a `Host` that is no overlay member,
exercising every host shape and each public-record rule.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from ipaddress import IPv4Address

import pytest

from kluster import conventions

HOSTS: tuple[conventions.hosts.HostEntry, ...] = (
    conventions.hosts.Host(
        'alpha',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[201], mac='02:00:5e:00:00:a1'
        ),
        overlay=conventions.overlay.EnrolledMember(
            name='Alpha',
            node_id='0000000001',
            address=IPv4Address('10.144.201.1'),
            role=conventions.overlay.Role.INFRA,
        ),
        internet_ssh=40022,
    ),
    conventions.hosts.Host(
        'beta',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[202], mac='02:00:5e:00:00:b2'
        ),
        overlay=conventions.overlay.EnrolledMember(
            name='Beta',
            node_id='0000000002',
            address=IPv4Address('10.144.202.2'),
            role=conventions.overlay.Role.INFRA,
        ),
        internet_ssh=40023,
    ),
    conventions.hosts.Host(
        'gamma',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[203], mac='02:00:5e:00:00:c3'
        ),
        overlay=conventions.overlay.EnrolledMember(
            name='Gamma',
            node_id='0000000003',
            address=IPv4Address('10.144.203.3'),
            role=conventions.overlay.Role.INFRA,
        ),
    ),
    conventions.hosts.FixedHost(
        'delta',
        addresses=(IPv4Address('192.0.2.180'), IPv4Address('192.0.2.1')),
        overlay=conventions.overlay.EnrolledMember(
            name='Delta',
            node_id='0000000004',
            address=IPv4Address('10.144.204.4'),
            role=conventions.overlay.Role.INFRA,
        ),
    ),
    conventions.hosts.RoamingHost(
        'epsilon',
        home=(
            conventions.SiteDevice(
                network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[205], mac='02:00:5e:00:00:e5'
            ),
            conventions.SiteDevice(
                network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[206], mac='02:00:5e:00:00:e6'
            ),
        ),
        overlay=conventions.overlay.EnrolledMember(
            name='Epsilon',
            node_id='0000000005',
            address=IPv4Address('10.144.205.5'),
            role=conventions.overlay.Role.PERSONAL,
        ),
    ),
    conventions.hosts.UplinkHost(
        'zeta',
        at=conventions.SiteDevice(
            network=conventions.CLUSTER_VLAN, v4=conventions.CLUSTER_VLAN.v4[207], mac='02:00:5e:00:00:f7'
        ),
    ),
    conventions.hosts.Host(
        'eta',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[208], mac='02:00:5e:00:00:08'
        ),
    ),
)

#: The subset of `HOSTS` whose public `A` and `AAAA` records `kluster-ddns` maintains.
DDNS_HOSTS: tuple[conventions.hosts.Host | conventions.hosts.UplinkHost, ...] = tuple(
    host
    for host in HOSTS
    if isinstance(host, conventions.hosts.UplinkHost)
    or (isinstance(host, conventions.hosts.Host) and host.internet_ssh is not None)
)

#: The subset of `HOSTS` the internet reaches by ssh.
SSH_HOSTS: tuple[conventions.hosts.Host, ...] = tuple(
    host for host in HOSTS if isinstance(host, conventions.hosts.Host) and host.internet_ssh is not None
)

#: The subset of `HOSTS` published publicly at their overlay address alone, each with that address.
OVERLAY_ONLY_HOSTS: tuple[tuple[conventions.hosts.HostEntry, str], ...] = tuple(
    (host, str(host.overlay.address)) for host in HOSTS if host.overlay is not None and host.internet_ssh is None
)


@contextmanager
def standing_in() -> Generator[None]:
    """The table above in place of the declared one, for as long as the block runs."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.hosts, 'HOSTS', HOSTS)
        yield
