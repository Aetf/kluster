"""Everything an application's `Exposure` derives: what `expose` emits, and each piece it emits.

An application has one `Exposure` (`conventions.routes`), the row of the census
that says how it is reached, and its component makes one call for it,
`expose(exposure)`, which emits the coherent set the rows derive
(declarative/dns.md §5, rfc-008 §4.1):

-   for each `Route`, its `HTTPRoute`s (`route`): one per Gateway the row
    is on, each behind the row's gate but a home side that is `Ungated`, with
    a rule for the row's own server and one for the server of each of its
    parts, and the redirect of a bare name;
-   for each `PortRedirect`, one `HTTPRoute` per Gateway the row is on, which
    answers every request on its name with a redirect to its raw port and
    forwards to nothing (`redirect_routes`);
-   for each `Apex`, one `HTTPRoute` at `internet-gw`'s apex listeners, and
    one `Apex` row to an exposure;
-   for each `Port`, one LoadBalancer Service per Gateway it is on, at that
    front's addresses (`port`), and one allow admitting the world on the
    port and its transports alone; the names a client dials it at are
    `dialed_names`, which a component that names the port to a client, or
    certifies it, reads;
-   for each name the exposure publishes (`conventions.routes.public_names`),
    one CNAME in its zone to the front its row is at, proxied exactly where
    its row is (`public_records`).

Each of a row's three fields, `internet`, `lan` and `media`, is an audience,
and the row is on one Gateway of each it sets (`row_gateways`). A route
attaches to its Gateway by hostname, on the zone's wildcard listener, or by
name to a listener a row asks for; the listeners and their names are the
Gateways' (`kluster.components.cilium.gateways`).

A `Passthrough` row is refused, naming its host: Cilium drops a TLS
passthrough listener together with the zone's wildcard listener on the same
port, so a pod that terminates its own TLS is reached at a raw port instead,
and a client that names it with no port at a `PortRedirect` to that port, as
the discovery server is (Aetf/kluster-ops#723,
`kluster.components.cilium.gateways.refuse_passthrough`). A gated row's
routes ask the portal first (`gate_filter`, `PORTAL`, `_gate_at`) and then take
off what the client signed in there with (`_filters`), and every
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
is that one function, which `expose` calls. Every component that declares an
exposure, in whichever stack, does so through `expose`, and its program builds
a Cloudflare provider and reads the `dns` stack's zone identifiers wherever
the exposure publishes a name (rfc-008 §5.5).

The namespace the component installs into is `kluster.lib.k8s.application_namespace`,
whose default-deny admits the Gateways' identity and the namespace's own
pods. That is right for what a Gateway's Envoy forwards and drops every
client of a raw port, which is why a `Port` brings its own allow for the world,
and why a pod of the cluster that dials one is admitted by an allow its serving
component declares (`port`). It also
drops the gate's check from every node but the portal's, which Envoy asks as
its node rather than under the Gateways' identity, which is why the portal's
pods carry an allow of their own (`check_allow`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import pulumi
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
from kluster.components.dns.zone import dns_record
from kluster.conventions.routes import (
    Apex,
    Balancer,
    Bare,
    Dedicated,
    Direct,
    Exposure,
    Gate,
    Held,
    Passthrough,
    Port,
    PortRedirect,
    Proxied,
    Route,
    SiteForward,
    Ungated,
    Vip,
    public_names,
    unwrapped,
)
from kluster.lib.k8s import REMOTE_NODE_ENTITY, lb_pool_labels
from putils import async_output

__all__ = (
    'LB_IPAM_IPS',
    'PORTAL',
    'WORLD_ENTITY',
    'Backend',
    'Fronts',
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

    The authentication filter on a gated row's routes (`route`) sends each
    request it holds to `paths[gate]` on this Service first, and passes the
    request on only on a `200` (cluster-infra.md §2). Each form asks at its
    own endpoint, because each form is the portal's answer to a different
    client: the session form redirects a browser to the portal to sign in, and
    the Basic form answers `401` with a challenge, for a client that cannot
    follow a redirect. `Gate.EITHER` answers a request that carries Basic as
    the Basic form does, and any other as the session form does. So a client
    of such a name sends its credential with every request, since one that
    waits for the challenge is never sent it.

    Authelia's component serves what this names (rfc-008 slice 7 and its
    Wave A1): its Service under this namespace, name and port, an `ExtAuthz`
    endpoint at each path -- the session form on the `CookieSession`
    strategy, the Basic form on `HeaderAuthorization` with the Basic scheme
    alone, `Gate.EITHER` on that one and then on `CookieSession` -- the
    `ReferenceGrant` that lets a route in an application's namespace name the
    Service across namespaces, and the allow that admits the checks to the
    Service's pods (`check_allow`).

    **Below Cilium 1.20.2 a target that is not declared drops the gate
    rather than closing it.** There a filter whose Service is missing, or
    whose reference no grant allows, is left out of the route, and the route
    is programmed with its backend and no authentication; 1.20.2 marks such a
    route invalid instead (cilium/cilium#47929). The floor is held at the
    pin: the Cilium chart's pin carries a floor of 1.20.2, below which
    `update_crds` refuses it (Aetf/kluster#682). Authelia's Service and grant
    stand before any gated row does all the same, since a route marked
    invalid serves nothing.

    What the filter does not guard by itself, the first two of which
    Authelia's component holds to:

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
    -   **The client's credential stays on the request** that the filter
        passes: the `Authorization` header, with the password of a client
        that signed in by Basic, and the cookie of a browser's session at the
        portal. Whoever holds either opens whatever else that account opens,
        so `route` takes them off after the gate (`_filters`): the header
        from every request, and the cookies unless the row says that its
        application keeps one of its own (`Route.cookies`).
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
    paths={
        Gate.SESSION: '/api/authz/ext-authz/',
        Gate.BASIC: '/api/authz/ext-authz-basic/',
        Gate.EITHER: '/api/authz/ext-authz-either/',
    },
    identity_headers=('remote-user', 'remote-groups', 'remote-email', 'remote-name'),
)

#: The request headers each form of the gate hands the portal beside the ones
#: the filter always sends (`Host`, the method, the path and `Authorization`).
#: Every form sends the scheme, which the portal builds the address it sends a
#: client back to from, and `X-Forwarded-For`, whose first element the client
#: wrote (`Portal`). A form that reads the session adds the cookie that
#: carries it, and the session form the proxy's own credential header.
_GATE_REQUEST_HEADERS: Mapping[Gate, tuple[str, ...]] = {
    Gate.SESSION: ('cookie', 'proxy-authorization', 'accept', 'x-forwarded-proto', 'x-forwarded-for'),
    Gate.BASIC: ('accept', 'x-forwarded-proto', 'x-forwarded-for'),
    Gate.EITHER: ('cookie', 'accept', 'x-forwarded-proto', 'x-forwarded-for'),
}


def row_gateways(row: Route | Passthrough | PortRedirect | Port) -> tuple[str, ...]:
    """The Gateways a row is on: one for each audience it sets, `internet`'s first.

    `internet` has two, and the field's value names one of them, so no row is
    on both.
    """
    gateways: list[str] = []
    match row.internet:
        case Proxied() | Direct() | Balancer() | Dedicated():
            gateways.append(conventions.GATEWAY_INTERNET)
        case SiteForward():
            gateways.append(conventions.GATEWAY_WAN)
        case None:
            pass
    if row.lan is not None:
        gateways.append(conventions.GATEWAY_LAN)
    if row.media is not None:
        gateways.append(conventions.GATEWAY_MEDIA)
    return tuple(gateways)


def _gate_at(row: Route, gateway: str) -> Gate | None:
    """The form of the gate `row` stands behind at `gateway`, one of the Gateways it is on: the row's own, or none on a side that is `Ungated`."""
    sides = {'internet': row.internet, 'lan': row.lan, 'media': row.media}
    return None if isinstance(sides[conventions.GATEWAYS[gateway].audience], Ungated) else row.gate


def gate_filter(gate: Gate) -> crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs:
    """The authentication filter of one form of the gate: ask `PORTAL` at the form's path, and pass on its identity headers.

    `route` puts it on a gated row's routes; a component whose route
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
    return _removing(PORTAL.identity_headers)


def _removing(names: Iterable[str]) -> crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs:
    """The filter that removes each request header named, every occurrence of it, once a gate on the route has answered.

    A rule holds one filter of this type at most, so a route states all that
    it removes in one.
    """
    return crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs(
        type='RequestHeaderModifier',
        request_header_modifier=crds.gateway.v1.HTTPRouteSpecRulesFiltersRequestHeaderModifierArgs(remove=list(names)),
    )


def _filters(row: Route, gateway: str) -> list[crds.gateway.v1.HTTPRouteSpecRulesFiltersArgs]:
    """What a request for `row` passes at `gateway` before the application: the gate where one stands, and the removal of what the application is not to read.

    Behind the gate that is the `Authorization` header, which the gate has
    read by then: Envoy's router, which removes it, is the last filter of the
    chain that the gate's is in. On a side with no gate the header is the
    application's own to read, and what is removed is the portal's identity
    headers. The cookies go on every side of a gated row alike, but of one
    that says what its application keeps there (`Route.cookies`): the
    portal's session is the whole zone's, so a browser signed in there sends
    it to a side that is `Ungated` as well.
    """
    gate = _gate_at(row, gateway)
    cookies = () if row.gate is None or row.cookies else ('cookie',)
    if gate is None:
        return [_removing((*PORTAL.identity_headers, *cookies))]
    return [gate_filter(gate), _removing(('authorization', *cookies))]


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
) -> None:
    """The `HTTPRoute`s of one `PortRedirect` row: one per Gateway it is on, each a `308` to the row's port.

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
    for gateway in row_gateways(row):
        _redirect_route(resource_name, row, gateway, namespace=namespace, opts=opts)


def _redirect_route(
    resource_name: str,
    row: PortRedirect,
    gateway: str,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions | None,
) -> None:
    _ = crds.gateway.v1.HTTPRoute(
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


def _path_match(kind: Literal['Exact', 'PathPrefix'], path: str) -> crds.gateway.v1.HTTPRouteSpecRulesMatchesArgs:
    return crds.gateway.v1.HTTPRouteSpecRulesMatchesArgs(
        path=crds.gateway.v1.HTTPRouteSpecRulesMatchesPathArgs(type=kind, value=path)
    )


def route(
    resource_name: str,
    row: Route,
    *,
    namespace: pulumi.Input[str],
    backend: Backend,
    parts: Mapping[str, Backend] | None = None,
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """The `HTTPRoute`s of one route row: one per Gateway the row is on, and the redirect of a bare name.

    Each route names the row's host in each of its zones and attaches to its
    Gateway by hostname, which picks out that zone's wildcard listener
    (rfc-007 §5.2). **The gate is the row's**: a gated row puts the
    authentication filter ahead of the backend on each of these routes, the
    home's as the internet's, but the one of a side that is `Ungated`
    (`_gate_at`, dns.md §5), and each of a gated row's routes takes off the
    credentials that a client signs in at the portal with (`_filters`). Every
    route that forwards a request without a gate removes the portal's
    identity headers from it (`identity_stripped`).
    A `Bare` home side adds one more route on `lan-gw`: the row's bare label
    alone, at that Gateway's plain HTTP listener for it (`bare_listener`),
    answered with a redirect to the name in the row's first zone over HTTPS,
    since a bare name has no certificate.

    **A row that names its paths is answered at those, and at its parts, and
    nowhere else**: each path matched whole, on each of its Gateways alike,
    gated or not, and any other answered `404`. The redirect of a bare name
    answers at every path, since it forwards nothing and the name it leads to
    refuses what the row does.

    **Each part of the row is a rule of its own** in each of these routes,
    with the filters of the rest and a server of its own. A request that two
    rules match is the part's: a longer prefix outranks the one that matches
    every path (`httproute_types.go` L186-191 at Gateway API v1.6.1, and
    `SortableRoute` in `operator/pkg/model/translation/envoy_virtual_host.go`
    at Cilium v1.20.4), and no path the row names is under a part. The path
    is matched as Envoy has normalized it (dns.md §5).

    What the route publishes in DNS is not this helper's: the rewrite is the
    `dns` stack's, from the same row, and this declares no record.

    :param resource_name: The logical name, which carries the declaring
        component's name; each route's is this with its Gateway's name.
    :param row: The row, unwrapped: a row the legacy VPS holds attaches all
        the same, which is how it is verified before its cut.
    :param namespace: The namespace the routes are declared in, which carries
        the route label and holds the backend.
    :param backend: The Service of the row's own server.
    :param parts: The Service of each of the row's parts, by the part's path.
    """
    hostnames = [f'{row.host}.{zone}' for zone in row.zones]
    # The matches are left out where the row names no path, which a Gateway
    # reads as every path.
    servers = [
        (backend, [_path_match('Exact', path) for path in row.paths] or None),
        *(((parts or {})[part], [_path_match('PathPrefix', part)]) for part in row.parts),
    ]
    for gateway in row_gateways(row):
        _ = crds.gateway.v1.HTTPRoute(
            f'{resource_name}-{gateway}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.host}-{gateway}', namespace=namespace),
            spec=crds.gateway.v1.HTTPRouteSpecArgs(
                parent_refs=[
                    crds.gateway.v1.HTTPRouteSpecParentRefsArgs(name=gateway, namespace=conventions.GATEWAY_NAMESPACE)
                ],
                hostnames=hostnames,
                rules=[
                    crds.gateway.v1.HTTPRouteSpecRulesArgs(
                        matches=matches,
                        filters=_filters(row, gateway),
                        backend_refs=[
                            crds.gateway.v1.HTTPRouteSpecRulesBackendRefsArgs(name=server.service, port=server.port)
                        ],
                    )
                    for server, matches in servers
                ],
            ),
            opts=opts,
        )
    if isinstance(row.lan, Bare):
        _ = crds.gateway.v1.HTTPRoute(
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
                            ),
                        ]
                    )
                ],
            ),
            opts=opts,
        )


type _Families = tuple[Literal['IPv4'], Literal['IPv6']] | tuple[Literal['IPv4']]
_DUAL: _Families = ('IPv4', 'IPv6')
_IPV4: _Families = ('IPv4',)


@dataclass(frozen=True, kw_only=True)
class Fronts:
    """What an exposure needs from other stacks: the addresses of a raw port's cloud `internet` fronts, and each zone's identifier.

    The addresses are machine facts `physical` publishes, and the identifiers
    the `dns` stack's; the home fronts' VIPs are conventions, and a
    `SiteForward` front's runtime addresses are maintained in-cluster by
    `worker-gua-sync`.
    """

    internet: InternetPoolMembers
    """The `internet` pool's members: the node addresses and the balancer's
    two for a `Balancer` front, the dedicated VIP's node's private address for
    a `Dedicated` one."""
    zone_ids: pulumi.Input[Mapping[str, str]]
    """Each zone's Cloudflare identifier, by the zone's name."""


@dataclass(frozen=True, kw_only=True)
class _Front:
    """The addresses a raw port's Service asks for at one Gateway, and their families (`addresses=None` for SSA handoff)."""

    addresses: pulumi.Input[Sequence[str]] | None
    families: _Families


def _front(row: Port, gateway: str, fronts: Fronts) -> _Front:
    """Where a row is served at `gateway`: at its one VIP, or at the addresses the row's `internet` value names."""
    vip = conventions.GATEWAYS[gateway].vip
    if vip is not None:
        # A heard side is served at its Gateway's VIP as a `Vip` is: the relay
        # on the host sends what it hears there.
        return _Front(addresses=[str(vip.v4), str(vip.v6)], families=_DUAL)
    match row.internet:
        case Balancer():
            return _Front(addresses=async_output(lambda: gateway_addresses(fronts.internet)), families=_DUAL)
        case Dedicated():
            return _Front(
                addresses=pulumi.Output.from_input(fronts.internet.node_private_ips).apply(
                    lambda addresses: [addresses[conventions.DEDICATED_VIP_NODE]]
                ),
                families=_IPV4,
            )
        case SiteForward():
            # Omit `lbipam.cilium.io/ips` so Pulumi SSA does not claim that
            # annotation key; `worker-gua-sync` owns it via SSA alongside
            # `Gateway/wan-gw.spec.addresses`.
            return _Front(addresses=None, families=_DUAL)
        case None:
            raise ValueError(f'the port {row.name!r} sets no `internet` side')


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


def port(
    resource_name: str,
    row: Port,
    *,
    namespace: pulumi.Input[str],
    selector: Mapping[str, str],
    fronts: Fronts,
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """A raw port: one LoadBalancer Service for each Gateway the row is on, and one allow for the world.

    Each Service is named after the Gateway's audience, and asks by name for
    addresses the Gateway holds, in the Gateway's pool and under its sharing
    key, so no address is added: ports tell the Services apart (rfc-008
    §4.1). The addresses are:

    -   for a `Balancer` front the `internet` pool's node addresses and the
        balancer's two, both families required; the balancer's listener for
        it is `physical`'s;
    -   for a `Dedicated` front the dedicated VIP's node's private address
        alone, which is IPv4 and which OCI maps the reserved address onto;
    -   for a `SiteForward` front the Service omits `lbipam.cilium.io/ips`
        (while keeping dual-stack, the `worker` pool label, and `wan-gw`'s
        sharing annotations) and emits a per-namespace `Role` and `RoleBinding`
        scoped to `resourceNames: ["<row.name>-internet"]` so `worker-gua-sync`
        maintains the worker's IPv4 + live GUA binding via Server-Side Apply;
    -   for a home side, `Vip` or `Heard`, its Gateway's VIP.

    Every one takes `Cluster` and allocates no node port: LB IPAM shares an
    address only between Services of one policy, which the Gateways' is, and
    a node port is answered at a cloud node's public address ahead of its
    firewall (cluster-infra.md §2). The pod listens on the row's port, which
    the Service forwards to unchanged.

    The allow admits the world on the row's port and transports alone, to the
    pods `selector` picks. The namespace's default-deny admits only what a
    Gateway forwards, so without it no client of a raw port gets through.

    A pod of the cluster is not the world. A pod that dials a raw port at an
    address one of its Services holds is answered on its own node and arrives
    at the serving pod as itself; the allow here does not admit it, and the
    serving component declares an allow of its own for that pod.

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
    for gateway in row_gateways(row):
        front = _front(row, gateway, fronts)
        entry = conventions.GATEWAYS[gateway]
        side = entry.audience
        service_name = f'{row.name}-{side}'
        annotations: dict[str, pulumi.Input[str]] = dict(sharing_annotations(gateway))
        if front.addresses is not None:
            annotations[LB_IPAM_IPS] = pulumi.Output.from_input(front.addresses).apply(','.join)
        _ = k8s.core.v1.Service(
            f'{resource_name}-{side}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=service_name,
                namespace=namespace,
                labels=lb_pool_labels(entry.pool),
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
        if gateway == conventions.GATEWAY_WAN and isinstance(row.internet, SiteForward):
            # Least-privilege RBAC for `worker-gua-sync`'s isolated Cilium
            # v1.20.4 LBIPAM `sharingIndex` workaround
            # (`components/cilium/worker_gua_sync_program.py`).
            role_name = f'{service_name}-worker-gua-sync'
            sync_role = k8s.rbac.v1.Role(
                f'{resource_name}-{side}-worker-gua-sync-role',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=role_name, namespace=namespace),
                rules=[
                    k8s.rbac.v1.PolicyRuleArgs(
                        api_groups=[''],
                        resources=['services'],
                        resource_names=[service_name],
                        verbs=['get', 'patch'],
                    )
                ],
                opts=opts,
            )
            _ = k8s.rbac.v1.RoleBinding(
                f'{resource_name}-{side}-worker-gua-sync-binding',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=role_name, namespace=namespace),
                role_ref=k8s.rbac.v1.RoleRefArgs(
                    api_group='rbac.authorization.k8s.io',
                    kind='Role',
                    name=sync_role.metadata.name,
                ),
                subjects=[
                    k8s.rbac.v1.SubjectArgs(
                        kind='ServiceAccount',
                        name=conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
                        namespace=conventions.WORKER_GUA_SYNC_NAMESPACE,
                    )
                ],
                opts=opts,
            )
    _ = crds.cilium.v2.CiliumNetworkPolicy(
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


def _apex(
    resource_name: str,
    row: Apex,
    *,
    namespace: pulumi.Input[str],
    backend: Backend,
    opts: pulumi.ResourceOptions | None,
) -> None:
    """The `HTTPRoute` of a website's apex, at `internet-gw`'s apex listener of each of its zones."""
    _ = crds.gateway.v1.HTTPRoute(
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


def _record_comment() -> str:
    """The comment a public record carries on Cloudflare's dashboard, where an operator reading the zone learns which stack holds it: the stack declaring it."""
    return f"an application's name, declared beside the application by the {pulumi.get_stack()} stack"


def public_records(
    resource_name: str,
    exposure: Exposure,
    *,
    zone_ids: pulumi.Input[Mapping[str, str]],
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """One CNAME for each name the exposure publishes, in that name's zone, to the name of the front its row is at.

    A front has one name, in one zone, which is the target whatever zone the
    record is in (`conventions.dns.FrontName`, declarative/dns.md §2).

    The names are `conventions.routes.public_names` over this exposure alone:
    a row by name on `internet` publishes its host in each of its zones, a
    raw port's `Host` its label in the primary, a held row and an
    `Apex` nothing. Each record is proxied exactly where its row is, `Direct`,
    `SiteForward` and a raw port's host going past the proxy
    (declarative/dns.md §2), and its TTL is Cloudflare's automatic one: the
    front's records carry the short TTL an address that moves needs.

    :param resource_name: The logical name, which carries the declaring
        component's name; each record's is this with its name.
    :param zone_ids: Each zone's Cloudflare identifier, as the `dns` stack
        publishes them; a zone the exposure publishes in and the mapping
        lacks stops the run naming it.
    :param opts: Carries the Cloudflare provider the records are written
        through.
    """
    ids = pulumi.Output.from_input(zone_ids)
    for name in public_names((exposure,)):
        record = cname(name.host, name.front.name, unproxied=name.unproxied, comment=_record_comment())
        _ = dns_record(
            f'{resource_name}-record-{record.fqdn(name.zone)}',
            record,
            zone=name.zone,
            zone_id=ids.apply(lambda found, zone=name.zone: _zone_id(found, zone)),
            opts=opts,
        )


def _zone_id(found: Mapping[str, str], zone: str) -> str:
    if zone not in found:
        raise ValueError(f'the zone identifiers the program read hold none for {zone!r}, which a public name is in')
    return found[zone]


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


def expose(
    resource_name: str,
    exposure: Exposure,
    *,
    namespace: pulumi.Input[str],
    backend: Backend | None,
    parts: Mapping[str, Backend] | None = None,
    selector: Mapping[str, str] | None,
    fronts: Fronts,
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """Everything an application's `Exposure` derives, in its namespace and its zones, from the rows and nothing else.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param exposure: The application's row of `conventions.routes.EXPOSURES`.
    :param namespace: The application's namespace, which carries the route
        label (`kluster.lib.k8s.application_namespace`).
    :param backend: The Service every route row but a `PortRedirect`
        forwards to, but for its parts: the application's, or a device's
        relay where the exposure names one. Required where the exposure has
        such a row.
    :param parts: The Service of each part of its rows, by the part's path:
        one for each path a part is at, and none for any other.
    :param selector: The labels of the pods that serve the raw ports, at
        least one where the exposure has a port (`port`).
    :param fronts: The addresses of the `internet` fronts and each zone's
        identifier, as the program read them.
    :param opts: Carries the Kubernetes provider the cluster's objects are
        declared through and the Cloudflare provider the records are.
    """
    rows = [unwrapped(row) for row in exposure.routes]
    servers = parts or {}
    declared = {part for row in rows if isinstance(row, Route) for part in row.parts}
    if servers.keys() != declared:
        raise ValueError(
            f'{resource_name}: its rows have parts at {sorted(declared)}, and it names a Service for {sorted(servers)}'
        )
    # A port redirect forwards to nothing, so it is the one row that needs no
    # backend (the `PortRedirect` layer).
    for row in rows:
        if isinstance(row, PortRedirect):
            redirect_routes(f'{resource_name}-{row.host}', row, namespace=namespace, opts=opts)
    forwarded = [row for row in rows if not isinstance(row, PortRedirect)]
    if forwarded:
        if backend is None:
            raise ValueError(f'{resource_name}: an exposure with route rows needs the Service they forward to')
        if len([row for row in forwarded if isinstance(row, Apex)]) > 1:
            raise ValueError(f'{resource_name}: an exposure has one apex row, which names each of its zones')
        for row in forwarded:
            match row:
                case Route():
                    route(
                        f'{resource_name}-{row.host}',
                        row,
                        namespace=namespace,
                        backend=backend,
                        parts=servers,
                        opts=opts,
                    )
                case Passthrough():
                    refuse_passthrough(row.host)
                case Apex():
                    _apex(resource_name, row, namespace=namespace, backend=backend, opts=opts)
    for row in exposure.ports:
        port(f'{resource_name}-{row.name}', row, namespace=namespace, selector=selector or {}, fronts=fronts, opts=opts)
    public_records(resource_name, exposure, zone_ids=fronts.zone_ids, opts=opts)
