"""The three Gateways: their namespace, their addresses, their listeners and the redirect off plain HTTP.

Every Gateway answers the same base listeners (rfc-007 §5.2): one HTTPS listener per
served zone, on that zone's wildcard with that zone's certificate, and one HTTP
listener, whose routes are the Gateways' own: the redirect to HTTPS, which
matches every path, and on `internet-gw` the node check's, which matches
`conventions.NODE_CHECK_PATH` exactly and so outranks the redirect there, and
which a responder at the home site answers (`node_check`). The ports are
`conventions.GATEWAY_PORTS`, the same structure the node firewall opens for
them (physical.md §2) and the balancer forwards, so a port moved there moves
all three.

Two more kinds of listener are derived from the exposure census
(`conventions.routes`), each only where a row asks for it (rfc-008 §4.1):

-   **An apex listener** on `internet-gw` for each zone an `Apex` names: HTTPS
    on the zone's own name, with the zone's certificate, which covers the
    apex beside the wildcard.
-   **A bare listener** on `lan-gw` for each bare name of a `Bare` row
    (`conventions.routes.bare_names`): plain HTTP on the row's label, and
    on the label under the device plane's zone, where the route the row
    emits redirects either name to the full one
    (`kluster.components.apps.exposure.route`). The HTTP listener above
    admits only the Gateways' own namespace, so a route an application
    declares attaches here instead.

Cilium refuses two listeners of one protocol on one port only where their
hostnames are identical, which neither kind ever is. **A `Passthrough` row is
refused by name** (`refuse_passthrough`): Cilium holds a TLS
passthrough listener and an HTTPS listener on one port to conflict whenever
their hostnames can match one name, and drops both, so a passthrough for a
name under a served zone would take the zone's wildcard listener, and every
name of the zone, off the Gateway (`listenerPairConflict` in
`operator/pkg/gateway-api/status_listener.go`, v1.20.4). A pod that
terminates its own TLS is reached at a raw port instead, as the discovery
server is (Aetf/kluster-ops#723). **A `PortRedirect` row asks for no listener**:
its route attaches to the primary zone's wildcard listener as a `Route` in
the primary does, and redirects to its raw port.

Where a Gateway answers is decided by where its address is routed, since
Cilium hands its traffic to the Envoy on the node it arrives at (rfc-007
§5.1). So each Gateway asks for its addresses in its own spec, which Cilium's
operator turns into the address annotation of the Service it generates, and
its infrastructure labels and annotations are copied onto that Service, which
is how the pool label and the sharing annotations reach it:

-   `internet-gw`, the `internet` pool's node members and the balancer's two
    addresses, the latter answering on the caller's own node a connection
    that starts in the cluster (architecture.md §3.2).
-   `lan-gw`, the `lan` pool's default VIP; `media-gw`, its media VIP. The
    worker alone announces either.

Each Gateway shares its addresses with the raw Services of the census's
ports on its front (`conventions.routes.Port`): `internet-gw` with the
`Balancer` ports', `lan-gw` and `media-gw` with the home ports' at their VIP
(rfc-008 §4.1). Those Services live in their applications' namespaces, and
more than one application may share a front, so every side of a share --
each Gateway and each raw Service -- carries its front's sharing key
(`sharing_key`) and admits every namespace.

The certificates are cert-manager's to issue (`components.certificates`), into
the Secrets this module names, in the Gateways' own namespace, so no listener
refers across a namespace.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import NoReturn

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.conventions.routes import (
    Apex,
    Bare,
    Exposure,
    Passthrough,
    PortRedirect,
    Route,
    bare_names,
    served_zones,
    unwrapped,
)
from kluster.lib.k8s import lb_pool_labels, namespace
from putils import Component, resolve

__all__ = (
    'SHARING_CROSS_NAMESPACE',
    'SHARING_KEY',
    'Gateways',
    'InternetPoolMembers',
    'PassthroughRefused',
    'apex_listener',
    'apex_zones',
    'bare_labels',
    'bare_listener',
    'certificate_secret',
    'gateway_addresses',
    'https_listener',
    'passthroughs',
    'refuse_passthrough',
    'sharing_annotations',
    'sharing_key',
)

#: The annotations LB IPAM reads a shared address off (`lb-ipam.rst` at Cilium
#: v1.20.1, "Sharing Keys"). Services share an address only where both carry
#: one key, and across namespaces only where each admits the other's: every
#: side admits every namespace, since the raw Services that share a front are
#: in their applications' namespaces, which no side can list ahead of time.
SHARING_KEY = 'lbipam.cilium.io/sharing-key'
SHARING_CROSS_NAMESPACE = 'lbipam.cilium.io/sharing-cross-namespace'


def sharing_key(gateway: str) -> str:
    """The key the Services at a Gateway's addresses share them under.

    `internet-gw`'s is its pool's name, since every Service on the pool's node
    addresses shares them. `lan-gw` and `media-gw` hold one VIP each out of one
    pool, so each shares under its own name, and a raw port at one VIP is
    never handed the other.
    """
    if gateway == conventions.GATEWAY_INTERNET:
        return conventions.POOL_INTERNET
    if gateway in (conventions.GATEWAY_LAN, conventions.GATEWAY_MEDIA):
        return gateway
    raise ValueError(f'no such Gateway: {gateway}')


def sharing_annotations(gateway: str) -> dict[str, str]:
    """What a Service at a Gateway's addresses carries to share them: the Gateway's key, and every namespace admitted."""
    return {SHARING_KEY: sharing_key(gateway), SHARING_CROSS_NAMESPACE: '*'}


def _rows(exposures: Iterable[Exposure]) -> Iterator[Route | Passthrough | PortRedirect | Apex]:
    """Every route row of the census, held or not: a held row's route attaches all the same."""
    for exposure in exposures:
        yield from map(unwrapped, exposure.routes)


def apex_zones(exposures: Iterable[Exposure]) -> tuple[str, ...]:
    """Each zone an `Apex` names, once, in census order."""
    zones: list[str] = []
    for row in _rows(exposures):
        if isinstance(row, Apex):
            zones.extend(zone for zone in row.zones if zone not in zones)
    return tuple(zones)


def passthroughs(exposures: Iterable[Exposure]) -> tuple[Passthrough, ...]:
    """Every `Passthrough` row, in census order, which the Gateways refuse."""
    return tuple(row for row in _rows(exposures) if isinstance(row, Passthrough))


class PassthroughRefused(ValueError):
    """A `Passthrough` row, which no Gateway can carry at the pinned Cilium."""


def refuse_passthrough(host: str) -> NoReturn:
    """Refuse a `Passthrough` row by its host, naming why and what reaches such a pod instead.

    Cilium treats a TLS passthrough listener and an HTTPS listener on one
    port as conflicting whenever their hostnames can match one name, and
    drops both: a passthrough for a name under a served zone would take
    that zone's wildcard listener, and every name in the zone, off the
    Gateway with it (`listenerPairConflict`, v1.20.1 to `main`).
    """
    raise PassthroughRefused(
        f'the passthrough {host!r} cannot be served: Cilium drops a TLS passthrough listener together with the '
        "zone's wildcard HTTPS listener on the same port, and every name of the zone with it. A pod that "
        'terminates its own TLS is reached at a raw port instead, and a client that names it with no port at a '
        '`PortRedirect` to that port, as the discovery server is (Aetf/kluster-ops#723)'
    )


def bare_labels(exposures: Iterable[Exposure]) -> tuple[str, ...]:
    """The label of every `Route` whose `lan` side is `Bare`, in census order."""
    return tuple(row.host for row in _rows(exposures) if isinstance(row, Route) and isinstance(row.lan, Bare))


def apex_listener(zone: str) -> str:
    """The name of `internet-gw`'s HTTPS listener on a zone's apex."""
    return f'apex-{zone}'


def bare_listener(name: str) -> str:
    """The name of `lan-gw`'s plain HTTP listener on one of a `Bare` row's names (`conventions.routes.bare_names`).

    Each bare name has one, where the row's route redirects it to the full
    name: a name with none falls to the redirect off plain HTTP, which sends
    it over HTTPS to a name no certificate covers.
    """
    return f'http-{name}'


#: The plain HTTP listener, which the redirect off plain HTTP attaches to, and
#: on `internet-gw` the node check's route (`node_check`).
HTTP_LISTENER = 'http'


def certificate_secret(zone: str) -> str:
    """The Secret the zone's certificate is issued into, which every Gateway's listener for the zone reads."""
    return f'{zone}-tls'


def https_listener(zone: str) -> str:
    """The name of a Gateway's HTTPS listener for a zone."""
    return f'https-{zone}'


@dataclass(frozen=True, kw_only=True)
class InternetPoolMembers:
    """The addresses the `internet` pool is made of, one class per field (rfc-007 §4.4).

    Each is a machine fact the `physical` stack publishes, so each arrives as
    an output of its own. The node addresses are the on-the-wire forms
    traffic from outside arrives at; the balancer's are answered for
    connections that start inside the cluster (architecture.md §3.2).
    """

    node_private_ips: pulumi.Input[Mapping[str, str]]
    """Cloud node name → its primary private IPv4, which OCI 1:1-NATs its public IPv4 onto."""
    node_guas: pulumi.Input[Mapping[str, str]]
    """Cloud node name → its GUA."""
    balancer_v4: pulumi.Input[str]
    """The balancer's public IPv4."""
    balancer_v6: pulumi.Input[str]
    """The balancer's public IPv6."""


async def gateway_addresses(members: InternetPoolMembers) -> list[str]:
    """The addresses `internet-gw` sits at, which a `Balancer` raw port's Service shares under the same key.

    The node members, in node order, IPv4 then IPv6, then the balancer's IPv4
    and IPv6: every member of the pool (cluster-infra.md §2, rfc-008 §4.1).
    """
    node_private_ips, node_guas, balancer_v4, balancer_v6 = await resolve(
        members.node_private_ips, members.node_guas, members.balancer_v4, members.balancer_v6
    )
    return [
        *(node_private_ips[node] for node in sorted(node_private_ips)),
        *(node_guas[node] for node in sorted(node_guas)),
        balancer_v4,
        balancer_v6,
    ]


class Gateways(Component, pulumi_type='kluster:cilium:Gateways'):
    """The Gateways' namespace, `internet-gw`, `lan-gw` and `media-gw`, and the redirect off their HTTP listener.

    `exposures` is the exposure census, which the listeners derive from: one
    HTTPS listener per served zone (`conventions.routes.served_zones`), and
    `certificates` names the Secret each zone's certificate is to be issued
    into; and the apex and bare listeners its rows ask for. A census holding a
    `Passthrough` row is refused, naming it. `internet` is the addresses
    `internet-gw` sits at, `gateway_addresses` of the `internet` pool's members.
    `after` is what the Gateways are declared behind -- the Gateway API's
    definitions and the class they name -- stated on the children, since
    Pulumi does not push a component's own `depends_on` down to them.
    """

    def __init__(
        self,
        name: str,
        *,
        gateway_class: str,
        exposures: Sequence[Exposure],
        internet: pulumi.Input[Sequence[str]],
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        ports = conventions.GATEWAY_PORTS
        #: Each served zone's certificate Secret, by zone.
        self.certificates: Mapping[str, str] = {zone: certificate_secret(zone) for zone in served_zones(exposures)}
        for row in passthroughs(exposures):
            refuse_passthrough(row.host)
        self._apex_zones = apex_zones(exposures)
        self._bare_names = tuple(name for label in bare_labels(exposures) for name in bare_names(label))

        self.namespace = namespace(
            f'{name}-namespace', name=conventions.GATEWAY_NAMESPACE, opts=self.child_opts(depends_on=list(after))
        )
        behind = self.child_opts(depends_on=[*after, self.namespace])

        lan = conventions.LAN_POOL
        self.gateways = {
            conventions.GATEWAY_INTERNET: self._gateway(
                name,
                conventions.GATEWAY_INTERNET,
                gateway_class=gateway_class,
                ports=ports,
                addresses=pulumi.Output.from_input(internet).apply(_ip_addresses),
                pool=conventions.POOL_INTERNET,
                opts=behind,
            ),
            conventions.GATEWAY_LAN: self._gateway(
                name,
                conventions.GATEWAY_LAN,
                gateway_class=gateway_class,
                ports=ports,
                addresses=_ip_addresses([str(lan.default_vip.v4), str(lan.default_vip.v6)]),
                pool=lan.name,
                opts=behind,
            ),
            conventions.GATEWAY_MEDIA: self._gateway(
                name,
                conventions.GATEWAY_MEDIA,
                gateway_class=gateway_class,
                ports=ports,
                addresses=_ip_addresses([str(lan.media_vip.v4), str(lan.media_vip.v6)]),
                pool=lan.name,
                opts=behind,
            ),
        }

        # The redirect off plain HTTP matches every path: the HTTP listener
        # admits routes from the Gateways' own namespace alone, and the one
        # other route there is the node check's on `internet-gw`, whose exact
        # path outranks this match (`node_check`).
        self.redirect = crds.gateway.v1.HTTPRoute(
            f'{name}-https-redirect',
            metadata=k8s.meta.v1.ObjectMetaArgs(name='https-redirect', namespace=conventions.GATEWAY_NAMESPACE),
            spec=crds.gateway.v1.HTTPRouteSpecArgs(
                parent_refs=[
                    crds.gateway.v1.HTTPRouteSpecParentRefsArgs(name=gateway, section_name=HTTP_LISTENER)
                    for gateway in self.gateways
                ],
                rules=[
                    crds.gateway.v1.HTTPRouteSpecRulesArgs(
                        filters=[
                            crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
                                type='RequestRedirect',
                                request_redirect=crds.gateway.v1.HTTPRouteSpecRulesFiltersRequestRedirectArgs(
                                    scheme='https', status_code=301
                                ),
                            )
                        ]
                    )
                ],
            ),
            opts=self.child_opts(depends_on=[*after, self.namespace, *self.gateways.values()]),
        )

        self.register_outputs({})

    def _gateway(
        self,
        name: str,
        gateway: str,
        *,
        gateway_class: str,
        ports: conventions.GatewayPorts,
        addresses: pulumi.Input[Sequence[crds.gateway.v1.GatewaySpecAddressesArgs]],
        pool: str,
        opts: pulumi.ResourceOptions,
    ) -> crds.gateway.v1.Gateway:
        """One Gateway, on its addresses and its pool, answering every served zone and redirecting plain HTTP.

        Beside those, the listeners the census's rows ask of this Gateway:
        an apex listener per `Apex` zone on `internet-gw`, and a bare
        listener per name of each `Bare` row on `lan-gw`.
        """
        # A route attaches to the HTTPS listeners from a namespace that
        # carries the route label, and from no other: one a chart installs
        # attaches to nothing.
        from_labeled = crds.gateway.v1.GatewaySpecListenersAllowedRoutesArgs(
            namespaces=crds.gateway.v1.GatewaySpecListenersAllowedRoutesNamespacesArgs(
                from_='Selector',
                selector=crds.gateway.v1.GatewaySpecListenersAllowedRoutesNamespacesSelectorArgs(
                    match_labels=dict(conventions.routes.ROUTE_LABEL)
                ),
            )
        )
        listeners = [
            crds.gateway.v1.GatewaySpecListenersArgs(
                name=https_listener(zone),
                hostname=f'*.{zone}',
                port=ports.https,
                protocol='HTTPS',
                tls=crds.gateway.v1.GatewaySpecListenersTlsArgs(
                    mode='Terminate',
                    certificate_refs=[crds.gateway.v1.GatewaySpecListenersTlsCertificateRefsArgs(name=secret)],
                ),
                allowed_routes=from_labeled,
            )
            for zone, secret in self.certificates.items()
        ]
        if gateway == conventions.GATEWAY_INTERNET:
            listeners.extend(
                crds.gateway.v1.GatewaySpecListenersArgs(
                    name=apex_listener(zone),
                    hostname=zone,
                    port=ports.https,
                    protocol='HTTPS',
                    tls=crds.gateway.v1.GatewaySpecListenersTlsArgs(
                        mode='Terminate',
                        certificate_refs=[
                            crds.gateway.v1.GatewaySpecListenersTlsCertificateRefsArgs(name=self.certificates[zone])
                        ],
                    ),
                    allowed_routes=from_labeled,
                )
                for zone in self._apex_zones
            )
        if gateway == conventions.GATEWAY_LAN:
            listeners.extend(
                crds.gateway.v1.GatewaySpecListenersArgs(
                    name=bare_listener(name),
                    hostname=name,
                    port=ports.http,
                    protocol='HTTP',
                    allowed_routes=from_labeled,
                )
                for name in self._bare_names
            )
        listeners.append(
            crds.gateway.v1.GatewaySpecListenersArgs(
                name=HTTP_LISTENER,
                port=ports.http,
                protocol='HTTP',
                allowed_routes=crds.gateway.v1.GatewaySpecListenersAllowedRoutesArgs(
                    namespaces=crds.gateway.v1.GatewaySpecListenersAllowedRoutesNamespacesArgs(from_='Same')
                ),
            )
        )
        return crds.gateway.v1.Gateway(
            f'{name}-{gateway}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=gateway, namespace=conventions.GATEWAY_NAMESPACE),
            spec=crds.gateway.v1.GatewaySpecArgs(
                gateway_class_name=gateway_class,
                addresses=addresses,
                infrastructure=crds.gateway.v1.GatewaySpecInfrastructureArgs(
                    labels=lb_pool_labels(pool), annotations=sharing_annotations(gateway)
                ),
                listeners=listeners,
            ),
            opts=opts,
        )


def _ip_addresses(addresses: Sequence[str]) -> list[crds.gateway.v1.GatewaySpecAddressesArgs]:
    return [crds.gateway.v1.GatewaySpecAddressesArgs(type='IPAddress', value=address) for address in addresses]
