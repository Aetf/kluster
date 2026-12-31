"""The routing session the site learns the `lan` pool over, from the homelab worker (physical/gateway.md §1.3).

The session has one manager, the controller. What this program declares is the
site's BGP configuration, one object on the controller (`unifi.site_bgp`)
carrying the text `frr_config` renders, and nothing on the device: no file
under the routing suite's directory, no daemon started, no unit. A
configuration edited on the console's BGP page is drift, which the next
preview reports. The text is a secret, because the session's authentication
password is in it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated, final

import pulumi

import kluster.components.gateway.persistence as persistence
from kluster import conventions
from kluster.components.gateway.unifi import site_bgp
from kluster.lib import templates
from kluster.lib.secret import Secret
from kluster.providers.unifi_bgp import BgpConfiguration
from putils import Component

__all__ = (
    'CONFIG_DESCRIPTION',
    'CONFIG_FILE_NAME',
    'MAX_PREFIXES',
    'RoutingSession',
    'SiteRouting',
    'frr_config',
)

#: What the console shows beside the configuration: who declares it, and that
#: an edit made there is drift.
CONFIG_DESCRIPTION = f'Managed by the {conventions.CLUSTER_NAME} physical stack. Console edits are overwritten.'

#: The name the console shows the configuration as uploaded under.
CONFIG_FILE_NAME = f'{conventions.CLUSTER_NAME}-frr.conf'

#: The routing session's inbound cap: how many routes out of the pool the
#: prefix-list admits may arrive before the peer is dropped
#: (declarative/cluster-infra.md §2).
MAX_PREFIXES = 64


@final
@dataclass(frozen=True)
class RoutingSession:
    """The BGP session the gateway learns the `lan` pool over.

    `neighbor` is the worker VM's address, a constant rather than another
    resource's output, so the session depends on no lease
    (declarative/physical.md §4). `neighbor_link_local` is the same machine's
    link-local address on the same link, the next hop of every IPv6 route the
    session brings in, a constant for the same reason and refused here unless
    it is link-local (physical/gateway.md §1.3). `password` authenticates the
    session. It is a `Secret` and does not print, whatever type it is handed
    over as.
    """

    neighbor: IPv4Address
    neighbor_link_local: IPv6Address
    password: Annotated[pulumi.Input[str], Secret] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.neighbor_link_local.is_link_local:
            raise ValueError(f'{self.neighbor_link_local} is not a link-local address')


def frr_config(
    *,
    neighbor: IPv4Address,
    neighbor_link_local: IPv6Address,
    password: str,
) -> str:
    """The routing daemon's configuration, rendered from the peer's addresses.

    The session is defended by an authentication password, an inbound
    prefix-list admitting the `lan` pool and nothing else, and a prefix cap,
    `MAX_PREFIXES` (declarative/cluster-infra.md §2).
    `no bgp ebgp-requires-policy` lets an external session that only receives
    install what it learns. On the IPv6 family an inbound route-map sets
    `neighbor_link_local` as the routes' next hop, in place of the
    IPv4-mapped one the worker sends and the kernel refuses; the route-map,
    the line that applies it and `neighbor_link_local` go together
    (physical/gateway.md §1.3).
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        'templates/frr.conf.j2',
        cluster=conventions.CLUSTER_NAME,
        peer=str(neighbor),
        peer_description=f'{conventions.CLUSTER_NAME} {conventions.HOMELAB_NODE}',
        password=password,
        local_asn=conventions.UDM_ASN,
        peer_asn=conventions.CLUSTER_ASN,
        # The pools whole rather than as text, so the file states the prefix
        # length each family admits down to instead of being handed it.
        pool_v4=conventions.LAN_POOL.v4,
        pool_v6=conventions.LAN_POOL.v6,
        v4_list=f'{conventions.CLUSTER_NAME}-lan-pool-v4',
        v6_list=f'{conventions.CLUSTER_NAME}-lan-pool-v6',
        v6_next_hop_map=f'{conventions.CLUSTER_NAME}-lan-pool-v6-next-hop',
        v6_next_hop=neighbor_link_local,
        max_prefixes=MAX_PREFIXES,
    )


class SiteRouting(Component, pulumi_type='kluster:gateway:SiteRouting'):
    """The site's routing configuration, declared on the controller."""

    def __init__(
        self,
        name: str,
        *,
        api_url: pulumi.Input[str],
        site: pulumi.Input[str],
        session: RoutingSession,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """Declare the session's configuration as the site's BGP configuration.

        `api_url` is the controller the configuration is written through, and
        `site` the site it belongs to; the key that writes it is the
        controller's API key, read by the configuration's own provider.
        """
        super().__init__(name, opts=opts)

        # The name is held: a change that renames or re-parents it carries a
        # `pulumi.Alias` naming the old URN, since without one the delete of
        # the old removes the configuration the create under the new took as
        # its own (physical/gateway.md §1.3).
        self.config: BgpConfiguration = site_bgp(
            f'{name}-bgp',
            api_url=api_url,
            site=site,
            config=pulumi.Output.from_input(session.password).apply(
                lambda password: frr_config(
                    neighbor=session.neighbor, neighbor_link_local=session.neighbor_link_local, password=password
                )
            ),
            description=CONFIG_DESCRIPTION,
            file_name=CONFIG_FILE_NAME,
            opts=self.child_opts(),
        )

        self.register_outputs({})
