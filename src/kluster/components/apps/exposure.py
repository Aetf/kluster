"""Everything an application's `Exposure` derives: what `expose` emits, and each piece it emits.

An application has one `Exposure` (`conventions.routes`), the row of the census
that says how it is reached, and its component makes one call for it,
`expose(exposure)`, which emits the coherent set the rows derive
(declarative/dns.md §5, rfc-008 §4.1):

-   for each `Route`, its `HTTPRoute`s (`route`): one per Gateway the row
    sets, the gate on `internet`'s alone, and the redirect of a bare name;
-   for each `PortRedirect`, one `HTTPRoute` per Gateway the row sets, which
    answers every request on its name with a redirect to its raw port and
    forwards to nothing (`redirect_routes`);
-   for each `Apex`, one `HTTPRoute` at `internet-gw`'s apex listeners, and
    one `Apex` row to an exposure;
-   for each `Port`, one LoadBalancer Service per Gateway it sets, at that
    front's addresses (`port`), and one allow admitting the world on the
    port and its transports alone; the names a client dials it at are
    `dialed_names`, which a component that names the port to a client, or
    certifies it, reads;
-   for each name the exposure publishes (`conventions.routes.public_names`),
    one CNAME to the cluster anchor in its zone, proxied exactly where its
    row is (`public_records`).

Each of a row's three fields, `internet`, `lan` and `media`, is one Gateway
(`row_gateways`). A route attaches to its Gateway by hostname, on the
zone's wildcard listener, or by name to a listener a row asks for; the
listeners and their names are the Gateways'
(`kluster.components.cilium.gateways`).

A `Passthrough` row is refused, naming its host: Cilium drops a TLS
passthrough listener together with the zone's wildcard listener on the same
port, so a pod that terminates its own TLS is reached at a raw port instead,
and a client that names it with no port at a `PortRedirect` to that port, as
the discovery server is (Aetf/kluster-ops#723,
`kluster.components.cilium.gateways.refuse_passthrough`). A gated row's
`internet` route asks the portal first (`gate_filter`, `PORTAL`), and every
route that forwards a request without a gate removes the portal's identity
headers from it, since nothing but the client writes them there
(`identity_stripped`, `Portal`).

It writes no rewrite, which is the `dns` stack's from the same rows. A row
the legacy VPS holds (`Held`) attaches all the same, which is how an
application is verified at the front door before its cut, and publishes no
record, since the legacy record holds its name until the cut.

The records are not `route`'s: what a row publishes turns on its `Held`
wrapper, which `route` never sees, and a raw port's `Host` publishes one with
no route at all, so they are `public_names` over the exposure, which is the
derivation the `dns` stack's records are held against too. `public_records`
is that one function, and a component of another stack that publishes a row
calls it beside `route`, with a Cloudflare provider and the `dns` stack's
zone identifiers of its own (rfc-008 §5.5).

The namespace the component installs into is `kluster.lib.k8s.application_namespace`,
whose default-deny admits the Gateways' identity and the namespace's own
pods. That is right for what a Gateway's Envoy forwards and drops every
client of a raw port, which is why a `Port` brings its own allow. It also
drops the gate's check from every node but the portal's, which Envoy asks as
its node rather than under the Gateways' identity, which is why the portal's
pods carry an allow of their own (`check_allow`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import pulumi
import pulumi_cloudflare as cloudflare
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.cilium import InternetPoolMembers
from kluster.components.cilium.gateways import (
    apex_listener,
    bare_listener,
    gateway_addresses,
    refuse_passthrough,
    sharing_annotations,
)
from kluster.components.dns.record import cname
from kluster.conventions.routes import (
    Apex,
    Balancer,
    Bare,
    Dedicated,
    Exposure,
    Gate,
    Held,
    Passthrough,
    Port,
    PortRedirect,
    Proxied,
    PublicName,
    Route,
    SiteForward,
    Vip,
    public_names,
    unwrapped,
)
from kluster.lib.k8s import REMOTE_NODE_ENTITY, lb_pool_labels
from putils import async_output

__all__ = (
    'CLUSTER_ANCHOR',
    'LB_IPAM_IPS',
    'PORTAL',
    'WORLD_ENTITY',
    'Backend',
    'Exposed',
    'Fronts',
    'PortResources',
    'Portal',
    'check_allow',
    'dialed_names',
    'expose',
    'gate_filter',
    'identity_stripped',
    'port',
    'public_records',
    'published_once',
    'redirect_routes',
    'route',
    'row_gateways',
)

#: The annotation a Service asks LB IPAM for its addresses by, a
#: comma-separated list (`lb-ipam.rst` at Cilium v1.20.1, "Requesting IPs").
LB_IPAM_IPS = 'lbipam.cilium.io/ips'

#: The identity Cilium gives a client outside the cluster, which a raw port's
#: allow admits: on the balancer's front the tunnel carries it to the pod's
#: node (rfc-008 §4.1), and a home client at a VIP is one.
WORLD_ENTITY = 'world'


@dataclass(frozen=True, kw_only=True)
class Backend:
    """What a route forwards to: a Service in the route's own namespace, on one of its ports."""

    service: pulumi.Input[str]
    port: int


@dataclass(frozen=True, kw_only=True)
class Portal:
    """Where a gate asks for its authorization: the portal's Service, and the path each form of the gate asks at.

    The authentication filter on a gated row's `internet` route (`route`)
    sends each request it holds to `paths[gate]` on this Service first, and
    passes the request on only on a `200` (cluster-infra.md §2). Each form
    asks at its own endpoint, because each form is the portal's answer to a
    different client: the session form redirects a browser to the portal to
    sign in, and the Basic form answers `401` with a challenge, for a client
    that cannot follow a redirect.

    Authelia's component serves what this names (rfc-008 slice 7 and its
    Wave A1): its Service under this namespace, name and port, an `ExtAuthz`
    endpoint at each path -- the session form on the `CookieSession`
    strategy, the Basic form on `HeaderAuthorization` with the Basic scheme
    alone -- the `ReferenceGrant` that lets a route in an application's
    namespace name the Service across namespaces, and the allow that admits
    the checks to the Service's pods (`check_allow`).

    **Below Cilium 1.20.2 a target that is not declared drops the gate
    rather than closing it.** There a filter whose Service is missing, or
    whose reference no grant allows, is left out of the route, and the route
    is programmed with its backend and no authentication; 1.20.2 marks such a
    route invalid instead (cilium/cilium#47929). The floor is held at the
    pin: the Cilium chart's pin carries a floor of 1.20.2, below which
    `update_crds` refuses it (Aetf/kluster#682). Authelia's Service and grant
    stand before any gated row does all the same, since a route marked
    invalid serves nothing.

    What the gate does not guard, which Authelia's component holds to:

    -   **The identity headers** (`identity_headers`) are copied from the
        portal's answer only where the answer carries them, and Authelia
        sets them only for a signed-in subject: an answer under a `bypass`
        rule carries none, and the client's own pass through. So an
        application that trusts them sits under no `bypass` rule. On every
        route that forwards a request without a gate, `route` removes them
        from it.
    -   **`X-Forwarded-For`'s first element is the client's own word.**
        Envoy appends the peer it saw to what the client sent, and Authelia
        reads the first element, so a client outside names any address it
        likes. The portal's access rules and its regulation key on no
        client network while the header is forwarded this way.
    """

    namespace: str
    service: str
    port: int
    paths: Mapping[Gate, str]
    """Each form's endpoint, as the prefix the filter puts ahead of the request's own path."""
    identity_headers: tuple[str, ...]
    """What the portal's answer names its signed-in subject in, which the filter
    copies onto the request it passes; named, because an empty list copies
    every header of the answer."""


#: The portal the gate asks: every route that reads it is declared by the
#: `apps` stack, where Authelia's component is declared too, so it is no
#: convention two programs share and lives beside the helper that reads it.
PORTAL = Portal(
    # The legacy server's namespace, which the portal keeps: its ported
    # ciphertexts open there alone (rfc-008 §4.6).
    namespace='serving-system',
    service='authelia',
    port=9091,
    paths={Gate.SESSION: '/api/authz/ext-authz/', Gate.BASIC: '/api/authz/ext-authz-basic/'},
    identity_headers=('remote-user', 'remote-groups', 'remote-email', 'remote-name'),
)

#: The request headers each form of the gate hands the portal beside the ones
#: the filter always sends (`Host`, the method, the path and `Authorization`).
#: Both forms send the scheme, which the portal builds the address it sends a
#: client back to from, and `X-Forwarded-For`, whose first element the client
#: wrote (`Portal`). The session form adds the cookie that carries the
#: session and the proxy's own credential header.
_GATE_REQUEST_HEADERS: Mapping[Gate, tuple[str, ...]] = {
    Gate.SESSION: ('cookie', 'proxy-authorization', 'accept', 'x-forwarded-proto', 'x-forwarded-for'),
    Gate.BASIC: ('accept', 'x-forwarded-proto', 'x-forwarded-for'),
}


#: Each Gateway and the field of a row that is it, `internet` first; a raw
#: port's Service at a Gateway is named after the field.
_SIDE: Mapping[str, Literal['internet', 'lan', 'media']] = {
    conventions.GATEWAY_INTERNET: 'internet',
    conventions.GATEWAY_LAN: 'lan',
    conventions.GATEWAY_MEDIA: 'media',
}


def row_gateways(row: Route | Passthrough | PortRedirect | Port) -> tuple[str, ...]:
    """The Gateways a row sets, `internet` first: each of the three fields is one Gateway (`_SIDE`)."""
    return tuple(gateway for gateway, side in _SIDE.items() if getattr(row, side) is not None)


def gate_filter(gate: Gate) -> crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs:
    """The authentication filter of one form of the gate: ask `PORTAL` at the form's path, and pass on its identity headers.

    `route` puts it on a gated row's `internet` route; a component whose route
    guards one path of its own, the portal's canary, puts it there itself, so
    the canary's route carries the filter every gated row does.
    """
    return crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
        type='ExternalAuth',
        external_auth=crds.gateway.v1.HTTPRouteSpecRulesFiltersExternalAuthArgs(
            protocol='HTTP',
            backend_ref=crds.gateway.v1.HTTPRouteSpecRulesFiltersExternalAuthBackendRefArgs(
                name=PORTAL.service, namespace=PORTAL.namespace, port=PORTAL.port
            ),
            http=crds.gateway.v1.HTTPRouteSpecRulesFiltersExternalAuthHttpArgs(
                path=PORTAL.paths[gate],
                allowed_headers=list(_GATE_REQUEST_HEADERS[gate]),
                allowed_response_headers=list(PORTAL.identity_headers),
            ),
        ),
    )


def identity_stripped() -> crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs:
    """The filter that removes the portal's identity headers from a request no gate answered for.

    On a route with no gate nothing writes them, so whatever arrives under
    those names is the client's own (`Portal`). It does not go on a gated
    route: there it would run after the gate and remove the portal's answer.
    """
    return crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
        type='RequestHeaderModifier',
        request_header_modifier=crds.gateway.v1.HTTPRouteSpecRulesFiltersRequestHeaderModifierArgs(
            remove=list(PORTAL.identity_headers)
        ),
    )


def check_allow(
    resource_name: str,
    portal: Portal,
    *,
    selector: Mapping[str, str],
    opts: pulumi.ResourceOptions | None = None,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The allow admitting the gate's checks to the pods that serve `portal`: from another node, on the portal's port alone.

    A Gateway's Envoy asks the portal (`gate_filter`) through its asynchronous
    HTTP client
    ([`ext_authz_http_impl.cc` L386](https://github.com/envoyproxy/envoy/blob/v1.39.5/source/extensions/filters/common/ext_authz/ext_authz_http_impl.cc#L386)),
    and a connection that client opens carries none of the socket options
    Cilium's listener filter puts on what Envoy forwards: the `ingress`
    source address and the mark that carries its identity are options of the
    downstream socket
    ([`bpf_metadata.cc` L606-635](https://github.com/cilium/proxy/blob/8c73b2816bc8239e27f1fd53b271884688137459/cilium/bpf_metadata.cc#L606-L635)),
    which an upstream connection inherits from the request's downstream
    connection
    ([`cluster_manager_impl.cc` L2049-2054](https://github.com/envoyproxy/envoy/blob/v1.39.5/source/common/upstream/cluster_manager_impl.cc#L2049-L2054)),
    and the client's request has neither a downstream connection nor
    upstream socket options of its own
    ([`async_client_impl.h` L182](https://github.com/envoyproxy/envoy/blob/v1.39.5/source/common/http/async_client_impl.h#L182),
    [L270](https://github.com/envoyproxy/envoy/blob/v1.39.5/source/common/http/async_client_impl.h#L270)).
    So the check leaves Envoy, a process in its node's host network
    namespace, as that node. On the node the pods run on that is
    `host`, which the agent admits whatever the policies say
    (`kluster.lib.k8s.application_namespace`); from every other node it is
    `REMOTE_NODE_ENTITY`, which the namespace's default-deny refuses, and
    Envoy then answers the gated request `403`. That is the entity this
    admits, to the portal's port and its one transport.

    The pods listen on `portal.port`, which the portal's Service forwards to
    unchanged. Cilium tells the check by its node alone, so from another node
    every process in that node's host network namespace reaches the port, and
    a portal serves nothing on it that a client outside may not ask.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param selector: The labels of the pods that serve the portal, at least
        one: an empty one selects every pod in the namespace, and is refused.
    """
    if not selector:
        raise ValueError(
            f"{resource_name}: the gate's checks need the pods that serve the portal, named by a label at least: "
            'an empty selector would open every pod in the namespace to every node'
        )
    return crds.cilium.v2.CiliumNetworkPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name='gate-checks', namespace=portal.namespace),
        spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
            description=(
                f"Admit the Gateways' external-auth checks, which Envoy asks as its node, to port {portal.port} alone."
            ),
            endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(selector)),
            ingress=[
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                    from_entities=[REMOTE_NODE_ENTITY],
                    to_ports=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[
                                crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(
                                    port=str(portal.port), protocol='TCP'
                                )
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )


def redirect_routes(
    resource_name: str,
    row: PortRedirect,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions | None = None,
) -> list[crds.gateway.v1.HTTPRoute]:
    """The `HTTPRoute`s of one `PortRedirect` row: one per Gateway it sets, each a `308` to the row's port.

    Each attaches to its Gateway by hostname, on the primary zone's wildcard
    listener, as a `Route` in the primary does, and answers every request on
    the row's name. The redirect names no hostname, no path and no scheme,
    so the client is sent to the name it asked for, at the row's port, with
    its path, its query and its scheme, which on the HTTPS listener is
    `https`; a `308` keeps the method and the body, which a client's `POST`
    needs. The scheme is left unset because Cilium guards a redirect that
    names one with a match on `X-Forwarded-Proto` other than that scheme,
    which a request on an HTTPS listener never satisfies, so the route would
    never fire (cilium/cilium#48373). It forwards to no backend, so nothing
    reaches a pod on this leg and there is no gate to ask.

    It is the cell of the `PortRedirect` layer
    (`kluster.conventions.routes.PortRedirect`), and goes with it.

    :param resource_name: The logical name, which carries the declaring
        component's name; each route's is this with its Gateway's name.
    :param namespace: The namespace the routes are declared in, which
        carries the route label.
    """
    return [
        _redirect_route(resource_name, row, gateway, namespace=namespace, opts=opts) for gateway in row_gateways(row)
    ]


def _redirect_route(
    resource_name: str,
    row: PortRedirect,
    gateway: str,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions | None,
) -> crds.gateway.v1.HTTPRoute:
    return crds.gateway.v1.HTTPRoute(
        f'{resource_name}-{gateway}',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.host}-{gateway}', namespace=namespace),
        spec=crds.gateway.v1.HTTPRouteSpecArgs(
            parent_refs=[
                crds.gateway.v1.HTTPRouteSpecParentRefsArgs(name=gateway, namespace=conventions.GATEWAY_NAMESPACE)
            ],
            hostnames=[f'{row.host}.{zone}' for zone in row.zones],
            rules=[
                crds.gateway.v1.HTTPRouteSpecRulesArgs(
                    filters=[
                        crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
                            type='RequestRedirect',
                            request_redirect=crds.gateway.v1.HTTPRouteSpecRulesFiltersRequestRedirectArgs(
                                port=row.port, status_code=308
                            ),
                        )
                    ]
                )
            ],
        ),
        opts=opts,
    )


def route(
    resource_name: str,
    row: Route,
    *,
    namespace: pulumi.Input[str],
    backend: Backend,
    opts: pulumi.ResourceOptions | None = None,
) -> list[crds.gateway.v1.HTTPRoute]:
    """The `HTTPRoute`s of one route row: one per Gateway the row sets, and the redirect of a bare name.

    Each route names the row's host in each of its zones and attaches to its
    Gateway by hostname, which picks out that zone's wildcard listener
    (rfc-007 §5.2). **The gate is `internet`'s alone**: a `Proxied` side with
    a gate puts the authentication filter ahead of the backend on that route
    and on no other, since the home has no gate (dns.md §5), so a gated
    name's home side is answered ungated. Every route that forwards a
    request without a gate removes the portal's identity headers from it
    (`identity_stripped`). A `Bare` home
    side adds one more
    route on `lan-gw`: the bare label, at that Gateway's plain HTTP listener
    for the label (`bare_listener`), answered with a redirect to the name in
    the row's first zone over HTTPS, since a bare name has no certificate.

    What the route publishes in DNS is not this helper's: the rewrite is the
    `dns` stack's, from the same row, and this declares no record.

    :param resource_name: The logical name, which carries the declaring
        component's name; each route's is this with its Gateway's name.
    :param row: The row, unwrapped: a row the legacy VPS holds attaches all
        the same, which is how it is verified before its cut.
    :param namespace: The namespace the routes are declared in, which carries
        the route label and holds the backend.
    :param backend: The Service the row's requests are forwarded to.
    """
    routes: list[crds.gateway.v1.HTTPRoute] = []
    hostnames = [f'{row.host}.{zone}' for zone in row.zones]
    for gateway in row_gateways(row):
        gate = (
            row.internet.gate if gateway == conventions.GATEWAY_INTERNET and isinstance(row.internet, Proxied) else None
        )
        routes.append(
            crds.gateway.v1.HTTPRoute(
                f'{resource_name}-{gateway}',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.host}-{gateway}', namespace=namespace),
                spec=crds.gateway.v1.HTTPRouteSpecArgs(
                    parent_refs=[
                        crds.gateway.v1.HTTPRouteSpecParentRefsArgs(
                            name=gateway, namespace=conventions.GATEWAY_NAMESPACE
                        )
                    ],
                    hostnames=hostnames,
                    rules=[
                        crds.gateway.v1.HTTPRouteSpecRulesArgs(
                            filters=[identity_stripped() if gate is None else gate_filter(gate)],
                            backend_refs=[
                                crds.gateway.v1.HTTPRouteSpecRulesBackendRefsArgs(
                                    name=backend.service, port=backend.port
                                )
                            ],
                        )
                    ],
                ),
                opts=opts,
            )
        )
    if isinstance(row.lan, Bare):
        routes.append(
            crds.gateway.v1.HTTPRoute(
                f'{resource_name}-bare',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.host}-bare', namespace=namespace),
                spec=crds.gateway.v1.HTTPRouteSpecArgs(
                    parent_refs=[
                        crds.gateway.v1.HTTPRouteSpecParentRefsArgs(
                            name=conventions.GATEWAY_LAN,
                            namespace=conventions.GATEWAY_NAMESPACE,
                            section_name=bare_listener(row.host),
                        )
                    ],
                    hostnames=[row.host],
                    rules=[
                        crds.gateway.v1.HTTPRouteSpecRulesArgs(
                            filters=[
                                crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
                                    type='RequestRedirect',
                                    request_redirect=crds.gateway.v1.HTTPRouteSpecRulesFiltersRequestRedirectArgs(
                                        hostname=hostnames[0], scheme='https', status_code=301
                                    ),
                                )
                            ]
                        )
                    ],
                ),
                opts=opts,
            )
        )
    return routes


type _Families = tuple[Literal['IPv4'], Literal['IPv6']] | tuple[Literal['IPv4']]
_DUAL: _Families = ('IPv4', 'IPv6')
_IPV4: _Families = ('IPv4',)


@dataclass(frozen=True, kw_only=True)
class Fronts:
    """The addresses of a raw port's `internet` fronts, which are machine facts `physical` publishes.

    The `apps` program reads them across a StackReference, each refused unless
    it is an address, and hands them to every component it wires; the home
    fronts' VIPs are conventions and are not among them.
    """

    internet: InternetPoolMembers
    """The `internet` pool's members: the node addresses and the balancer's
    two for a `Balancer` front, the dedicated VIP's for a `Dedicated` one."""
    worker_gua: pulumi.Input[str]
    """The worker's GUA, beside its IPv4, for a `SiteForward` front."""


@dataclass(frozen=True, kw_only=True)
class _Front:
    """Where one Gateway's Service of a raw port sits: its pool, its addresses and families, and what it shares."""

    pool: str
    addresses: pulumi.Input[Sequence[str]]
    families: _Families
    sharing: Mapping[str, str] | None


def _front(row: Port, gateway: str, fronts: Fronts) -> _Front:
    """The front a row sets on `gateway`, from its field's value."""
    lan = conventions.LAN_POOL
    if gateway == conventions.GATEWAY_INTERNET:
        match row.internet:
            case Balancer():
                return _Front(
                    pool=conventions.POOL_INTERNET,
                    addresses=async_output(lambda: gateway_addresses(fronts.internet)),
                    families=_DUAL,
                    sharing=sharing_annotations(gateway),
                )
            case Dedicated():
                return _Front(
                    pool=conventions.POOL_INTERNET,
                    addresses=pulumi.Output.from_input(fronts.internet.dedicated_vip).apply(lambda vip: [vip]),
                    families=_IPV4,
                    sharing=None,
                )
            case SiteForward():
                return _Front(
                    pool=conventions.POOL_WORKER,
                    addresses=pulumi.Output.from_input(fronts.worker_gua).apply(
                        lambda gua: [str(conventions.HOMELAB_NODE_IPV4), gua]
                    ),
                    families=_DUAL,
                    sharing=None,
                )
            case None:
                raise ValueError(f'the port {row.name!r} sets no `internet` side')
    # A heard side is served at its Gateway's VIP as a `Vip` is: the relay on
    # the host sends what it hears there.
    vip = lan.default_vip if gateway == conventions.GATEWAY_LAN else lan.media_vip
    return _Front(
        pool=lan.name,
        addresses=[str(vip.v4), str(vip.v6)],
        families=_DUAL,
        sharing=sharing_annotations(gateway),
    )


def dialed_names(row: Port) -> tuple[str, ...]:
    """Each name a raw port is dialed at, once, under the primary zone: its balancer's hosts, held or not, then its home side's.

    A balancer front that publishes no host is dialed at its home side's name,
    which another row publishes, so that name is the front's too. The first
    name is the one a client is told to dial where it is told one.
    """
    labels: list[str] = []
    if isinstance(row.internet, Balancer):
        labels += [host.row.label if isinstance(host, Held) else host.label for host in row.internet.hosts]
    labels += [side.host for side in (row.lan, row.media) if isinstance(side, Vip)]
    return tuple(f'{label}.{conventions.ZONE_PRIMARY}' for label in dict.fromkeys(labels))


@dataclass(frozen=True)
class PortResources:
    """What one raw port emits: a Service per Gateway it sets, by Gateway, and its allow."""

    services: Mapping[str, k8s.core.v1.Service]
    allow: crds.cilium.v2.CiliumNetworkPolicy


def port(
    resource_name: str,
    row: Port,
    *,
    namespace: pulumi.Input[str],
    selector: Mapping[str, str],
    fronts: Fronts,
    opts: pulumi.ResourceOptions | None = None,
) -> PortResources:
    """A raw port: one LoadBalancer Service for each Gateway the row sets, and one allow for the world.

    Each Service sits at its front's addresses, asked for by name, in its
    front's pool:

    -   a `Balancer` front at the `internet` pool's node addresses and the
        balancer's two, both families required, under `internet-gw`'s
        sharing key; the balancer's listener for it is `physical`'s;
    -   a `Dedicated` front at the dedicated VIP's private address alone,
        which is IPv4;
    -   a `SiteForward` front at the worker's own two addresses, in the
        worker's pool, where the site's forward and pinhole end;
    -   a home side, `Vip` or `Heard`, at its Gateway's VIP, under that
        Gateway's sharing key, so no address is added: ports tell the
        Services apart (rfc-008 §4.1).

    Every one takes `Cluster` and allocates no node port: LB IPAM shares an
    address only between Services of one policy, which the Gateways' is, and
    a node port is answered at a cloud node's public address ahead of its
    firewall (cluster-infra.md §2). The pod listens on the row's port, which
    the Service forwards to unchanged.

    The allow admits the world on the row's port and transports alone, to the
    pods `selector` picks. The namespace's default-deny admits only what a
    Gateway forwards, so without it no client of a raw port gets through.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param selector: The labels of the pods that serve the port, at least
        one: an empty one selects every pod in the namespace, and is refused.
    :param fronts: The addresses of the `internet` fronts, as the program
        read them.
    """
    if not selector:
        raise ValueError(
            f'{resource_name}: the raw port {row.name!r} needs the pods that serve it, named by a label at least: '
            'an empty selector would open every pod in the namespace to the world'
        )
    services: dict[str, k8s.core.v1.Service] = {}
    for gateway in row_gateways(row):
        front = _front(row, gateway, fronts)
        side = _SIDE[gateway]
        annotations: pulumi.Input[Mapping[str, pulumi.Input[str]]] = {
            LB_IPAM_IPS: pulumi.Output.from_input(front.addresses).apply(','.join),
            **(front.sharing or {}),
        }
        services[gateway] = k8s.core.v1.Service(
            f'{resource_name}-{side}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=f'{row.name}-{side}',
                namespace=namespace,
                labels=lb_pool_labels(front.pool),
                annotations=annotations,
            ),
            spec=k8s.core.v1.ServiceSpecArgs(
                type='LoadBalancer',
                external_traffic_policy='Cluster',
                allocate_load_balancer_node_ports=False,
                ip_family_policy='RequireDualStack' if len(front.families) == 2 else 'SingleStack',
                ip_families=list(front.families),
                selector=dict(selector),
                ports=[
                    k8s.core.v1.ServicePortArgs(
                        name=protocol, port=row.port, target_port=row.port, protocol=protocol.upper()
                    )
                    for protocol in row.transports.protocols
                ],
            ),
            opts=opts,
        )
    allow = crds.cilium.v2.CiliumNetworkPolicy(
        f'{resource_name}-world',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.name}-world', namespace=namespace),
        spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
            description=f'Admit any client to the raw port {row.name!r} on its port and transports alone.',
            endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(selector)),
            ingress=[
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                    from_entities=[WORLD_ENTITY],
                    to_ports=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[
                                crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(
                                    port=str(row.port), protocol=protocol.upper()
                                )
                                for protocol in row.transports.protocols
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )
    return PortResources(services=services, allow=allow)


def _apex(
    resource_name: str,
    row: Apex,
    *,
    namespace: pulumi.Input[str],
    backend: Backend,
    opts: pulumi.ResourceOptions | None,
) -> crds.gateway.v1.HTTPRoute:
    """The `HTTPRoute` of a website's apex, at `internet-gw`'s apex listener of each of its zones."""
    return crds.gateway.v1.HTTPRoute(
        f'{resource_name}-apex',
        metadata=k8s.meta.v1.ObjectMetaArgs(name='apex', namespace=namespace),
        spec=crds.gateway.v1.HTTPRouteSpecArgs(
            parent_refs=[
                crds.gateway.v1.HTTPRouteSpecParentRefsArgs(
                    name=conventions.GATEWAY_INTERNET,
                    namespace=conventions.GATEWAY_NAMESPACE,
                    section_name=apex_listener(zone),
                )
                for zone in row.zones
            ],
            hostnames=list(row.zones),
            rules=[
                crds.gateway.v1.HTTPRouteSpecRulesArgs(
                    filters=[identity_stripped()],
                    backend_refs=[
                        crds.gateway.v1.HTTPRouteSpecRulesBackendRefsArgs(name=backend.service, port=backend.port)
                    ],
                )
            ],
        ),
        opts=opts,
    )


#: What every public record is a CNAME to: the cluster anchor, which the
#: `dns` stack declares in the primary zone alone, whatever zone the name is
#: in (declarative/dns.md §2).
CLUSTER_ANCHOR = f'{conventions.ANCHOR_CLUSTER}.{conventions.ZONE_PRIMARY}'

#: The comment each public record carries on Cloudflare's dashboard, which is
#: where an operator reading the zone learns which stack holds it.
_RECORD_COMMENT = "an application's name, declared beside the application by the apps stack"


def public_records(
    resource_name: str,
    exposure: Exposure,
    *,
    zone_ids: pulumi.Input[Mapping[str, str]],
    opts: pulumi.ResourceOptions | None = None,
) -> tuple[cloudflare.DnsRecord, ...]:
    """One CNAME to the cluster anchor for each name the exposure publishes, in that name's zone.

    The names are `conventions.routes.public_names` over this exposure alone:
    a row by name on `internet` publishes its host in each of its zones, a
    raw port's `Host` its label in the primary, a held row and an
    `Apex` nothing. Each record is proxied exactly where its row is, `Direct`
    and a raw port's host going past the proxy (declarative/dns.md §2), and
    its TTL is Cloudflare's automatic one: the anchor carries the short TTL a
    rebuild moves.

    :param resource_name: The logical name, which carries the declaring
        component's name; each record's is this with its name.
    :param zone_ids: Each zone's Cloudflare identifier, as the `dns` stack
        publishes them; a zone the exposure publishes in and the mapping
        lacks stops the run naming it.
    :param opts: Carries the Cloudflare provider the records are written
        through.
    """
    ids = pulumi.Output.from_input(zone_ids)
    return tuple(
        _public_record(
            resource_name, name, zone_id=ids.apply(lambda found, zone=name.zone: _zone_id(found, zone)), opts=opts
        )
        for name in public_names((exposure,))
    )


def _zone_id(found: Mapping[str, str], zone: str) -> str:
    if zone not in found:
        raise ValueError(f'the zone identifiers the program read hold none for {zone!r}, which a public name is in')
    return found[zone]


def _public_record(
    resource_name: str, name: PublicName, *, zone_id: pulumi.Input[str], opts: pulumi.ResourceOptions | None
) -> cloudflare.DnsRecord:
    record = cname(name.host, CLUSTER_ANCHOR, unproxied=name.unproxied, comment=_RECORD_COMMENT)
    fqdn = record.fqdn(name.zone)
    return cloudflare.DnsRecord(
        f'{resource_name}-record-{fqdn}',
        zone_id=zone_id,
        name=fqdn,
        type=record.type,
        content=record.content,
        ttl=record.ttl,
        proxied=record.proxied,
        comment=record.comment,
        # Cloudflare refuses a record identical to one the zone holds, so a
        # replacement created before the delete would fail.
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(delete_before_replace=True)),
    )


def published_once(exposures: Iterable[Exposure]) -> None:
    """Refuse exposures two of which publish one name, which their `expose` calls would each declare a record for.

    The census holds rows that share a host to one answer, and a raw port's
    `Host` may share its name with a row published direct in another
    application's exposure (declarative/dns.md §5). Cloudflare holds one
    record per name, and `public_records` declares an exposure's own, so a
    program wiring both would declare the name twice and fail at the apply.
    Which of the two publishes it is the land that wires the second's to
    decide.
    """
    claimed: dict[tuple[str, str], int] = {}
    for exposure in exposures:
        for name in public_names((exposure,)):
            key = (name.host, name.zone)
            claimed[key] = claimed.get(key, 0) + 1
    shared = sorted(f'{host}.{zone}' for (host, zone), count in claimed.items() if count > 1)
    if shared:
        raise ValueError(
            f'{", ".join(shared)} is published by more than one exposure the program wires; Cloudflare holds one '
            'record per name, so one exposure publishes it'
        )


@dataclass(frozen=True)
class Exposed:
    """What `expose` emitted, by kind."""

    http_routes: tuple[crds.gateway.v1.HTTPRoute, ...]
    ports: tuple[PortResources, ...]
    records: tuple[cloudflare.DnsRecord, ...]


def expose(
    resource_name: str,
    exposure: Exposure,
    *,
    namespace: pulumi.Input[str],
    backend: Backend | None,
    selector: Mapping[str, str] | None,
    fronts: Fronts,
    zone_ids: pulumi.Input[Mapping[str, str]],
    opts: pulumi.ResourceOptions | None = None,
) -> Exposed:
    """Everything an application's `Exposure` derives, in its namespace and its zones, from the rows and nothing else.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param exposure: The application's row of `conventions.routes.EXPOSURES`.
    :param namespace: The application's namespace, which carries the route
        label (`kluster.lib.k8s.application_namespace`).
    :param backend: The Service every route row but a `PortRedirect`
        forwards to: the application's, or a device's relay where the
        exposure names one. Required where the exposure has such a row.
    :param selector: The labels of the pods that serve the raw ports, at
        least one where the exposure has a port (`port`).
    :param fronts: The addresses of the `internet` fronts, as the program
        read them.
    :param zone_ids: Each zone's Cloudflare identifier, as the program read
        them from the `dns` stack (`public_records`).
    :param opts: Carries the Kubernetes provider the cluster's objects are
        declared through and the Cloudflare provider the records are.
    """
    rows = [unwrapped(row) for row in exposure.routes]
    # A port redirect forwards to nothing, so it is the one row that needs no
    # backend (the `PortRedirect` layer).
    http_routes = [
        it
        for row in rows
        if isinstance(row, PortRedirect)
        for it in redirect_routes(f'{resource_name}-{row.host}', row, namespace=namespace, opts=opts)
    ]
    forwarded = [row for row in rows if not isinstance(row, PortRedirect)]
    if forwarded:
        if backend is None:
            raise ValueError(f'{resource_name}: an exposure with route rows needs the Service they forward to')
        if len([row for row in forwarded if isinstance(row, Apex)]) > 1:
            raise ValueError(f'{resource_name}: an exposure has one apex row, which names each of its zones')
        for row in forwarded:
            match row:
                case Route():
                    http_routes += route(
                        f'{resource_name}-{row.host}',
                        row,
                        namespace=namespace,
                        backend=backend,
                        opts=opts,
                    )
                case Passthrough():
                    refuse_passthrough(row.host)
                case Apex():
                    http_routes.append(_apex(resource_name, row, namespace=namespace, backend=backend, opts=opts))
    ports = tuple(
        port(f'{resource_name}-{row.name}', row, namespace=namespace, selector=selector or {}, fronts=fronts, opts=opts)
        for row in exposure.ports
    )
    records = public_records(resource_name, exposure, zone_ids=zone_ids, opts=opts)
    return Exposed(http_routes=tuple(http_routes), ports=ports, records=records)
