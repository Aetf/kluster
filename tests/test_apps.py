"""An application's exposure (`kluster.components.apps.exposure`), declared against mocks: `expose`, `port`, the `route` it calls and its records.

Every row here is the test's own, one of each shape the census can hold, so
what is held is how a row's fields decide what is emitted rather than what the
census happens to say. The addresses the program would read from `physical`
are documentation and private ranges, each class distinct from the others, so
a Service at the wrong front reads differently. The Gateways are declared in
the same run, so a raw home port is held to the sharing key its Gateway
actually carries rather than to a copy of it.

Literals written here are the upstream projects' contracts: the Gateway API's
filter and listener spellings, the annotation and the families LB IPAM and
Kubernetes read, the entity Cilium names a client outside the cluster, the
fields of a Cloudflare record.
"""

from __future__ import annotations

import pkgutil
from dataclasses import replace
from ipaddress import IPv4Address, IPv6Address
from typing import Any

import grimp
import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_with
from rendered_pods import in_namespace, the_one

from kluster import conventions
from kluster.components.apps import (
    Backend,
    BulkEgress,
    Fronts,
    declared_constraints,
    expose,
)
from kluster.components.apps.exposure import PORTAL, dialed_names, published_once
from kluster.components.cilium import InternetPoolMembers
from kluster.components.cilium.gateways import (
    SHARING_KEY,
    Gateways,
    apex_listener,
    bare_listener,
    gateway_addresses,
)
from kluster.components.dns import base as dns_base
from kluster.conventions.routes import (
    BARE,
    PROXIED,
    REWRITE,
    Apex,
    Balancer,
    Dedicated,
    Device,
    Direct,
    Exposure,
    Gate,
    Heard,
    Held,
    Host,
    Passthrough,
    Port,
    PortRedirect,
    Route,
    SiteForward,
    Vip,
)
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Constraints,
    Reach,
    application_namespace,
)
from putils import async_output

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
GATEWAY = 'crds:gateway.networking.k8s.io/v1:Gateway'
SERVICE = 'kubernetes:core/v1:Service'
ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:Role'
ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:RoleBinding'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
IPS = 'lbipam.cilium.io/ips'
RECORD = 'cloudflare:index/dnsRecord:DnsRecord'

#: The dedicated VIP's node is first, so a front that took every node's
#: address, or another node's, shows.
NODE_PRIVATE_IPS = {conventions.DEDICATED_VIP_NODE: '10.0.1.11', 'cp-2': '10.0.1.12'}
NODE_GUAS = {conventions.DEDICATED_VIP_NODE: '2001:db8:1::11', 'cp-2': '2001:db8:1::12'}
BALANCER_V4 = '203.0.113.10'
BALANCER_V6 = '2001:db8::10'


#: Each zone's identifier, as the program reads them from the `dns` stack:
#: the primary, and the zone the website's `www` is published in.
ZONE_IDS = {conventions.ZONE_PRIMARY: 'the-primary-zones-id', 'a.example': 'a-examples-zone-id'}

FRONTS = Fronts(
    internet=InternetPoolMembers(
        node_private_ips=NODE_PRIVATE_IPS,
        node_guas=NODE_GUAS,
        balancer_v4=BALANCER_V4,
        balancer_v6=BALANCER_V6,
    ),
    zone_ids=ZONE_IDS,
)

#: The applications this suite exposes, one per shape, by the namespace each
#: is declared in.
EXPOSURES: dict[str, Exposure] = {
    'shop': Exposure(routes=(Route('shop', internet=PROXIED, lan=REWRITE, gate=Gate.SESSION),)),
    'dav': Exposure(routes=(Route('dav', internet=PROXIED, gate=Gate.BASIC),)),
    'feed': Exposure(routes=(Route('feed', internet=PROXIED, gate=Gate.EITHER),)),
    'tv': Exposure(
        routes=(Route('tv', internet=PROXIED, media=REWRITE),),
        ports=(Port('tv-discovery', 7359, conventions.Transports.UDP, media=Heard()),),
    ),
    'links': Exposure(routes=(Route('links', lan=BARE),)),
    'peer': Exposure(
        ports=(
            Port(
                'peer', 22000, conventions.Transports.TCP_AND_UDP, internet=Balancer((Host('peer'),)), lan=Vip('peer')
            ),
        ),
    ),
    'cache': Exposure(ports=(Port('cache', 60011, conventions.Transports.TCP, internet=Dedicated()),)),
    'torrent': Exposure(ports=(Port('torrent', 53363, conventions.Transports.TCP_AND_UDP, internet=SiteForward()),)),
    'files': Exposure(routes=(Route('files', internet=SiteForward(), lan=REWRITE, gate=Gate.BASIC),)),
    'site': Exposure(routes=(Apex(('a.example', 'b.example')), Route('www', internet=PROXIED, zones=('a.example',)))),
    'held': Exposure(routes=(Held(Route('held', internet=PROXIED)),)),
    'upload': Exposure(routes=(Route('upload', internet=Direct('bodies larger than the proxy accepts')),)),
    'find': Exposure(
        routes=(PortRedirect('find', 8443, internet=Direct('a raw port'), lan=REWRITE),),
        ports=(Port('find', 8443, conventions.Transports.TCP, internet=Balancer(), lan=Vip('find')),),
    ),
}


def selector(application: str) -> dict[str, str]:
    return {'app': application}


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def exposed() -> Recorder:
    """Every exposure above, each in its own namespace, beside the Gateways."""
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        _ = Gateways(
            'gateways',
            gateway_class='cilium',
            exposures=(),
            pools={
                conventions.POOL_INTERNET: async_output(lambda: gateway_addresses(FRONTS.internet)),
            },
            after=(),
        )
        for application, exposure in EXPOSURES.items():
            expose(
                application,
                exposure,
                namespace=application,
                backend=Backend(service=application, port=8080),
                selector=selector(application),
                fronts=FRONTS,
            )
    return monitor


def parents(route: dict[str, Any]) -> list[str]:
    return [ref['name'] for ref in route['spec']['parentRefs']]


def filters(route: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for rule in route['spec']['rules'] for item in rule.get('filters', [])]


def gates(route: dict[str, Any]) -> list[dict[str, Any]]:
    return [item['externalAuth'] for item in filters(route) if item['type'] == 'ExternalAuth']


def service(monitor: Recorder, namespace: str, side: str) -> dict[str, Any]:
    (found,) = [it for it in in_namespace(monitor, SERVICE, namespace) if it['metadata']['name'].endswith(f'-{side}')]
    return found


# -- route ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ('application', 'front'),
    [('shop', conventions.GATEWAY_INTERNET), ('files', conventions.GATEWAY_WAN)],
    ids=['the-clusters-front', 'the-homes-front'],
)
def test_route_attaches_each_gateway_the_row_is_on_and_the_gate_to_each(
    exposed: Recorder, application: str, front: str
) -> None:
    """One route per Gateway, every zone's name on each, and the filter on each.

    The internet's route is at the one Gateway the row's `internet` value
    names, the cluster's front or the home site's, and is gated at either, as
    the home's is.
    """
    routes = {parents(it)[0]: it for it in in_namespace(exposed, HTTP_ROUTE, application)}

    assert sorted(routes) == sorted([front, conventions.GATEWAY_LAN])
    for route in routes.values():
        assert route['spec']['hostnames'] == [f'{application}.{conventions.ZONE_PRIMARY}']
        assert [ref['namespace'] for ref in route['spec']['parentRefs']] == [conventions.GATEWAY_NAMESPACE]
        (rule,) = route['spec']['rules']
        assert rule['backendRefs'] == [{'name': application, 'port': 8080}]
        assert len(gates(route)) == 1


def removed_headers(route: dict[str, Any]) -> set[str]:
    """Every request header a route's filters remove."""
    return {
        name.lower()
        for item in filters(route)
        if item['type'] == 'RequestHeaderModifier'
        for name in item['requestHeaderModifier'].get('remove', [])
    }


@pytest.mark.parametrize('application', ['shop', 'tv', 'site', 'held'])
def test_every_route_without_a_gate_removes_the_portals_identity_headers(exposed: Recorder, application: str) -> None:
    """Nothing but the client writes them on a route the portal does not answer for, so they are removed.

    An application that trusts `Remote-User` would otherwise take a home
    client's, or an ungated internet client's, word for who it is. A gated
    route does not remove them: there the removal would run after the gate
    and take the portal's own answer away.
    """
    for route in in_namespace(exposed, HTTP_ROUTE, application):
        if gates(route):
            assert removed_headers(route).isdisjoint(PORTAL.identity_headers), route['metadata']['name']
        else:
            assert removed_headers(route) >= set(PORTAL.identity_headers), route['metadata']['name']


@pytest.mark.parametrize(('application', 'gate'), [('shop', Gate.SESSION), ('dav', Gate.BASIC), ('feed', Gate.EITHER)])
def test_each_form_of_the_gate_asks_the_portal_for_its_own_authorization(
    exposed: Recorder, application: str, gate: Gate
) -> None:
    """The filter asks the portal's Service, at the endpoint of the row's own form, and each form's endpoint is its own.

    A Basic client cannot follow the redirect the session form answers with,
    so a Basic row sent to the session endpoint is a row no client of it can
    pass.
    """
    (route,) = [
        it for it in in_namespace(exposed, HTTP_ROUTE, application) if parents(it) == [conventions.GATEWAY_INTERNET]
    ]
    (auth,) = gates(route)

    assert auth['protocol'] == 'HTTP'
    assert auth['backendRef'] == {'name': PORTAL.service, 'namespace': PORTAL.namespace, 'port': PORTAL.port}
    assert auth['http']['path'] == PORTAL.paths[gate]
    assert len(set(PORTAL.paths.values())) == len(Gate)


def gate_of(monitor: Recorder, application: str) -> dict[str, Any]:
    (route,) = [
        it for it in in_namespace(monitor, HTTP_ROUTE, application) if parents(it) == [conventions.GATEWAY_INTERNET]
    ]
    (auth,) = gates(route)
    return auth['http']


def test_a_form_that_reads_the_session_hands_it_to_the_portal_and_the_basic_form_does_not(exposed: Recorder) -> None:
    """The session lives in a cookie, and the portal builds the address it sends a browser back to from the scheme.

    Without the cookie every signed-in request is redirected to sign in
    again, and without the scheme the redirect is to the wrong address. The
    Basic form authenticates by the `Authorization` header alone, which the
    filter always sends, and has no session to forward.
    """
    session, basic, either = (
        {name.lower() for name in gate_of(exposed, application)['allowedHeaders']}
        for application in ('shop', 'dav', 'feed')
    )

    assert {'cookie', 'x-forwarded-proto'} <= session
    assert {'cookie', 'x-forwarded-proto'} <= either
    assert 'x-forwarded-proto' in basic
    assert 'cookie' not in basic


@pytest.mark.parametrize('application', ['shop', 'dav'])
def test_the_gate_copies_the_portals_identity_headers_and_nothing_else(exposed: Recorder, application: str) -> None:
    """The portal's answer reaches the application only under the names it states who signed in by.

    An empty list would copy every header of the answer onto the request.
    """
    copied = gate_of(exposed, application)['allowedResponseHeaders']

    assert copied
    assert all(name.lower().startswith('remote-') for name in copied)


def test_each_bare_name_redirects_at_lan_gws_listener_for_it_to_the_full_name(exposed: Recorder) -> None:
    """The bare label alone is answered on plain HTTP, where it arrives, with a redirect to the full name over HTTPS."""
    routes = {it['metadata']['name']: it for it in in_namespace(exposed, HTTP_ROUTE, 'links')}
    (bare,) = [it for it in routes.values() if it['spec']['hostnames'] == ['links']]

    assert bare['spec']['parentRefs'] == [
        {
            'name': conventions.GATEWAY_LAN,
            'namespace': conventions.GATEWAY_NAMESPACE,
            'sectionName': bare_listener('links'),
        }
    ]
    (rule,) = bare['spec']['rules']
    assert 'backendRefs' not in rule
    (redirect,) = [it for it in rule['filters'] if it['type'] == 'RequestRedirect']
    assert redirect == {
        'type': 'RequestRedirect',
        'requestRedirect': {
            'hostname': f'links.{conventions.ZONE_PRIMARY}',
            'scheme': 'https',
            'statusCode': 301,
        },
    }
    assert len(routes) == 2


def test_a_held_row_attaches_all_the_same(exposed: Recorder) -> None:
    """The legacy VPS holds the name, and the route is how the new application is verified before the cut."""
    assert [parents(it) for it in in_namespace(exposed, HTTP_ROUTE, 'held')] == [[conventions.GATEWAY_INTERNET]]


# -- the redirect --------------------------------------------------------------


def test_a_redirect_answers_its_name_on_each_gateway_with_a_308_to_its_port_and_forwards_nothing(
    exposed: Recorder,
) -> None:
    """The client asked for the name with no port, and is sent to the same name at the raw port, with its path.

    The redirect names no hostname, no path and no scheme, which keeps each
    as the request had them; a scheme named on it would never fire on an
    HTTPS listener at the pinned Cilium (cilium/cilium#48373). A `308`
    keeps the method and the body. With no backend nothing reaches a pod on
    this leg, so there is nothing to gate.
    """
    routes = {parents(it)[0]: it for it in in_namespace(exposed, HTTP_ROUTE, 'find')}

    assert sorted(routes) == sorted([conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN])
    for route in routes.values():
        assert route['spec']['hostnames'] == [f'find.{conventions.ZONE_PRIMARY}']
        (rule,) = route['spec']['rules']
        assert 'backendRefs' not in rule
        assert rule['filters'] == [{'type': 'RequestRedirect', 'requestRedirect': {'port': 8443, 'statusCode': 308}}]


@pytest.mark.asyncio
async def test_an_exposure_whose_only_route_rows_are_redirects_needs_no_backend() -> None:
    """A redirect forwards to nothing, so an application reached otherwise at a raw port alone names no Service."""
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        expose(
            'find',
            EXPOSURES['find'],
            namespace='find',
            backend=None,
            selector=selector('find'),
            fronts=FRONTS,
        )

    assert len(in_namespace(monitor, HTTP_ROUTE, 'find')) == 2


# -- the passthrough and the apex ----------------------------------------------


def test_a_passthrough_is_refused_naming_its_host_and_where_its_reach_is_decided() -> None:
    """No Gateway can carry it: Cilium drops a passthrough listener with the zone's wildcard on the same port."""
    exposure = Exposure(routes=(Passthrough('peer', internet=Direct('clients present a certificate'), lan=REWRITE),))

    with pytest.raises(ValueError, match=r"'peer'.*kluster-ops#723"):
        expose(
            'peer',
            exposure,
            namespace='peer',
            backend=Backend(service='peer', port=8080),
            selector=None,
            fronts=FRONTS,
        )


def test_an_apex_attaches_at_internet_gws_apex_listener_of_each_of_its_zones(exposed: Recorder) -> None:
    apex = the_one(exposed, HTTP_ROUTE, 'apex', namespace='site')

    assert apex['spec']['hostnames'] == ['a.example', 'b.example']
    assert [(ref['name'], ref['sectionName']) for ref in apex['spec']['parentRefs']] == [
        (conventions.GATEWAY_INTERNET, apex_listener('a.example')),
        (conventions.GATEWAY_INTERNET, apex_listener('b.example')),
    ]


def test_two_apex_rows_in_one_exposure_are_refused() -> None:
    """One apex route per namespace: a second would take the first one's name."""
    exposure = Exposure(routes=(Apex(('a.example',)), Apex(('b.example',))))

    with pytest.raises(ValueError, match='one apex row'):
        expose(
            'site',
            exposure,
            namespace='site',
            backend=Backend(service='site', port=8080),
            selector=None,
            fronts=FRONTS,
        )


def test_an_exposure_with_route_rows_and_no_backend_is_refused() -> None:
    with pytest.raises(ValueError, match='needs the Service'):
        expose('dav', EXPOSURES['dav'], namespace='dav', backend=None, selector=None, fronts=FRONTS)


@pytest.mark.parametrize('named', [set[str](), {'/api', '/page'}, {'/page'}], ids=['missing', 'beside', 'another'])
def test_services_that_are_not_those_of_the_rows_parts_are_refused(named: set[str]) -> None:
    """A part with no Service has nothing to answer it, and a Service at a path no row gives away would be passed over in silence."""
    exposure = Exposure(routes=(Route('shop', internet=PROXIED, parts=('/api',)),))

    with pytest.raises(ValueError, match='have parts at'):
        expose(
            'shop',
            exposure,
            namespace='shop',
            backend=Backend(service='shop', port=8080),
            parts={path: Backend(service='shop-api', port=9090) for path in named},
            selector=None,
            fronts=FRONTS,
        )


@pytest.mark.asyncio
async def test_a_part_is_answered_by_the_service_given_for_it_and_the_rows_own_paths_by_the_rows() -> None:
    """The Gateway API matches a prefix by whole segments, which is a part, and a path the row names is matched whole."""
    exposure = Exposure(routes=(Route('shop', internet=PROXIED, paths=('/page',), parts=('/api', '/feed')),))
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        expose(
            'shop',
            exposure,
            namespace='shop',
            backend=Backend(service='shop', port=8080),
            parts={'/feed': Backend(service='feed', port=7070), '/api': Backend(service='api', port=9090)},
            selector=None,
            fronts=FRONTS,
        )

    (declared,) = in_namespace(monitor, HTTP_ROUTE, 'shop')
    answered = {
        (match['path']['type'], match['path']['value']): [ref['name'] for ref in rule['backendRefs']]
        for rule in declared['spec']['rules']
        for match in rule['matches']
    }
    assert answered == {
        ('Exact', '/page'): ['shop'],
        ('PathPrefix', '/api'): ['api'],
        ('PathPrefix', '/feed'): ['feed'],
    }


@pytest.mark.parametrize('pods', [None, {}], ids=['none', 'empty'])
def test_an_exposure_with_ports_and_no_pods_named_is_refused(pods: dict[str, str] | None) -> None:
    """An empty selector picks every pod in the namespace, and the port's allow would open them all to the world."""
    with pytest.raises(ValueError, match='needs the pods'):
        expose(
            'cache',
            EXPOSURES['cache'],
            namespace='cache',
            backend=None,
            selector=pods,
            fronts=FRONTS,
        )


# -- port ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ('application', 'pool', 'addresses', 'families'),
    [
        (
            'peer',
            conventions.POOL_INTERNET,
            [*NODE_PRIVATE_IPS.values(), *NODE_GUAS.values(), BALANCER_V4, BALANCER_V6],
            ['IPv4', 'IPv6'],
        ),
        ('cache', conventions.POOL_INTERNET, [NODE_PRIVATE_IPS[conventions.DEDICATED_VIP_NODE]], ['IPv4']),
        ('torrent', conventions.POOL_WORKER, None, ['IPv4', 'IPv6']),
    ],
    ids=['balancer', 'dedicated', 'site-forward'],
)
def test_an_internet_front_is_a_cluster_service_at_its_fronts_addresses_with_no_node_ports(
    exposed: Recorder, application: str, pool: str, addresses: list[str] | None, families: list[str]
) -> None:
    """Each front's Service asks for its own addresses out of its own pool, under `Cluster`, with no node port.

    A `Balancer` front's addresses are the node members and the balancer's
    two, a `Dedicated` front's the dedicated VIP's node's alone, and a `SiteForward`
    front omits `lbipam.cilium.io/ips` in Pulumi so `worker-gua-sync` owns both
    its IPv4 and live IPv6 addresses via Server-Side Apply. LB IPAM shares
    an address only between Services of one policy, and a node port is
    answered at a cloud node's public address ahead of its firewall.
    """
    spec_of = service(exposed, application, 'internet')
    spec = spec_of['spec']

    assert spec_of['metadata']['labels'] == {conventions.LB_POOL_LABEL: pool}
    annotations = spec_of['metadata']['annotations']
    if addresses is None:
        assert IPS not in annotations
    else:
        assert sorted(annotations[IPS].split(',')) == sorted(addresses)
    assert spec['type'] == 'LoadBalancer'
    assert spec['externalTrafficPolicy'] == 'Cluster'
    assert spec['allocateLoadBalancerNodePorts'] is False
    assert all('nodePort' not in it for it in spec['ports'])
    assert spec['ipFamilies'] == families
    assert spec['ipFamilyPolicy'] == ('RequireDualStack' if len(families) == 2 else 'SingleStack')
    assert spec['selector'] == selector(application)


def test_a_port_serves_each_of_its_transports_on_its_port(exposed: Recorder) -> None:
    ports = service(exposed, 'peer', 'internet')['spec']['ports']

    assert sorted((it['protocol'], it['port'], it['targetPort']) for it in ports) == [
        ('TCP', 22000, 22000),
        ('UDP', 22000, 22000),
    ]


@pytest.mark.parametrize(
    ('application', 'side', 'gateway', 'vip'),
    [
        ('peer', 'lan', conventions.GATEWAY_LAN, conventions.LAN_POOL.default_vip),
        ('tv', 'media', conventions.GATEWAY_MEDIA, conventions.LAN_POOL.media_vip),
    ],
    ids=['vip', 'heard'],
)
def test_a_raw_home_port_shares_its_vip_with_its_gateway_under_one_sharing_key(
    exposed: Recorder, application: str, side: str, gateway: str, vip: conventions.Vip
) -> None:
    """The Service asks for the VIP its Gateway holds, under the key the Gateway's own Service carries.

    A heard side is served as a `Vip` is, at its Gateway's VIP: the relay on
    the host sends what it hears there. Ports tell the Services apart, so no
    address is added.
    """
    declared = the_one(exposed, GATEWAY, gateway)
    held = declared['spec']['infrastructure']['annotations']
    found = service(exposed, application, side)
    annotations = found['metadata']['annotations']

    assert annotations[SHARING_KEY] == held[SHARING_KEY]
    assert annotations['lbipam.cilium.io/sharing-cross-namespace'] == '*'
    assert held['lbipam.cilium.io/sharing-cross-namespace'] == '*'
    assert sorted(annotations[IPS].split(',')) == sorted(it['value'] for it in declared['spec']['addresses'])
    assert sorted(annotations[IPS].split(',')) == sorted([str(vip.v4), str(vip.v6)])
    assert found['metadata']['labels'] == {conventions.LB_POOL_LABEL: conventions.LAN_POOL.name}
    assert found['spec']['externalTrafficPolicy'] == 'Cluster'
    assert found['spec']['allocateLoadBalancerNodePorts'] is False


@pytest.mark.parametrize(
    ('application', 'gateway'),
    [
        ('peer', conventions.GATEWAY_INTERNET),
        ('cache', conventions.GATEWAY_INTERNET),
        ('torrent', conventions.GATEWAY_WAN),
    ],
    ids=['balancer', 'dedicated', 'site-forward'],
)
def test_an_internet_front_shares_the_address_of_the_gateway_there_under_its_sharing_key(
    exposed: Recorder, application: str, gateway: str
) -> None:
    """A Gateway already sits at the front's addresses, and LB IPAM gives one address to a second Service only under one key.

    Without the Gateway's key the Service's address is refused as taken, and
    the port at that front answers nothing.
    """
    declared = the_one(exposed, GATEWAY, gateway)
    held = declared['spec']['infrastructure']['annotations']
    annotations = service(exposed, application, 'internet')['metadata']['annotations']

    if gateway == conventions.GATEWAY_WAN:
        assert IPS not in annotations
        assert 'addresses' not in declared['spec']
    else:
        assert set(annotations[IPS].split(',')) <= {it['value'] for it in declared['spec']['addresses']}
    assert annotations[SHARING_KEY] == held[SHARING_KEY]
    assert annotations['lbipam.cilium.io/sharing-cross-namespace'] == '*'


def test_a_site_forward_port_emits_per_namespace_rbac_for_worker_gua_sync_and_other_fronts_do_not(
    exposed: Recorder,
) -> None:
    """`worker-gua-sync` patches only the named `SiteForward` Service in each namespace that declares one."""
    (role,) = in_namespace(exposed, ROLE, 'torrent')
    (binding,) = in_namespace(exposed, ROLE_BINDING, 'torrent')

    assert role['metadata']['name'] == 'torrent-internet-worker-gua-sync'
    assert role['rules'] == [
        {
            'apiGroups': [''],
            'resources': ['services'],
            'resourceNames': ['torrent-internet'],
            'verbs': ['get', 'patch'],
        }
    ]
    assert binding['metadata']['name'] == 'torrent-internet-worker-gua-sync'
    assert binding['roleRef'] == {
        'apiGroup': 'rbac.authorization.k8s.io',
        'kind': 'Role',
        'name': 'torrent-internet-worker-gua-sync',
    }
    assert binding['subjects'] == [
        {
            'kind': 'ServiceAccount',
            'name': conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
            'namespace': conventions.WORKER_GUA_SYNC_NAMESPACE,
        }
    ]

    for other in ('peer', 'cache', 'tv', 'find'):
        assert in_namespace(exposed, ROLE, other) == [], other
        assert in_namespace(exposed, ROLE_BINDING, other) == [], other


def test_each_port_emits_one_allow_for_the_world_on_its_port_and_transports_alone(exposed: Recorder) -> None:
    """The namespace's default-deny admits only what a Gateway forwards; a raw port's client is the world.

    One allow per port, however many Gateways it is on, to the pods serving
    it and to nothing else in the namespace.
    """
    for application, exposure in EXPOSURES.items():
        allows = [it for it in in_namespace(exposed, POLICY, application) if it['metadata']['name'].endswith('-world')]
        assert len(allows) == len(exposure.ports), application
        for row, allow in zip(exposure.ports, allows, strict=True):
            spec = allow['spec']
            assert spec['endpointSelector'] == {'matchLabels': selector(application)}
            (rule,) = spec['ingress']
            assert rule['fromEntities'] == ['world']
            assert sorted((it['port'], it['protocol']) for to in rule['toPorts'] for it in to['ports']) == sorted(
                (str(row.port), protocol.upper()) for protocol in row.transports.protocols
            )
            assert set(rule) == {'fromEntities', 'toPorts'}


def test_a_port_on_no_gateway_of_a_kind_emits_no_service_for_it(exposed: Recorder) -> None:
    """A Service per Gateway the row is on, and none for the others."""
    assert sorted(it['metadata']['name'] for it in in_namespace(exposed, SERVICE, 'peer')) == [
        'peer-internet',
        'peer-lan',
    ]
    assert [it['metadata']['name'] for it in in_namespace(exposed, SERVICE, 'tv')] == ['tv-discovery-media']


# -- the names a raw port is dialed at --------------------------------------------


def test_a_raw_port_is_dialed_at_its_balancers_hosts_held_or_not_and_then_its_home_sides() -> None:
    """The first name is the one a client is told to dial, so the balancer's come first."""
    row = Port(
        'x',
        8444,
        conventions.Transports.TCP,
        internet=Balancer((Held(Host('x-held')), Host('x-out'))),
        lan=Vip('x-home'),
    )
    primary = conventions.ZONE_PRIMARY

    assert dialed_names(row) == (f'x-held.{primary}', f'x-out.{primary}', f'x-home.{primary}')


def test_a_name_both_sides_dial_is_named_once() -> None:
    """A row dialed at one name at the balancer and at home, as syncthing's peer row is, names it once."""
    row = Port('x', 8444, conventions.Transports.TCP, internet=Balancer((Host('x'),)), lan=Vip('x'))

    assert dialed_names(row) == (f'x.{conventions.ZONE_PRIMARY}',)


def test_a_media_side_is_dialed_at_its_name() -> None:
    row = Port('x', 8444, conventions.Transports.TCP, media=Vip('x-tv'))

    assert dialed_names(row) == (f'x-tv.{conventions.ZONE_PRIMARY}',)


def test_a_balancer_front_with_no_host_is_dialed_at_its_home_sides_name() -> None:
    """It publishes none, so a client reaches it at the name its home side shares with the row that publishes it."""
    row = Port('x', 8444, conventions.Transports.TCP, internet=Balancer(), lan=Vip('x-home'))

    assert dialed_names(row) == (f'x-home.{conventions.ZONE_PRIMARY}',)


def test_a_port_at_no_name_is_dialed_at_none() -> None:
    assert dialed_names(Port('x', 60011, conventions.Transports.TCP, internet=Dedicated())) == ()


# -- what a component declares -------------------------------------------------

#: An address on the IoT VLAN, which the home gateway serves, in each family.
HOME_ADDRESS = next(conventions.IOT_VLAN.v4.hosts())
HOME_ADDRESS_V6 = next(conventions.IOT_VLAN.v6.hosts())

#: An address in private space outside the cluster that no home network holds.
ELSEWHERE = IPv4Address('172.31.200.40')

#: An exposure at home alone: one name on `lan`, one on `media`.
AT_HOME = Exposure(routes=(Route('gl-links', lan=BARE), Route('sp-spools', media=REWRITE)))

#: The same rows, its relay forwarding to a device at home.
RELAYED = Exposure(routes=(Route('ha-home', lan=REWRITE),), device=Device(HOME_ADDRESS, 443))


#: The same, its raw port forwarded by the site to the worker's own address.
FORWARDED = Exposure(ports=(Port('bt-peer', 51413, conventions.Transports.TCP_AND_UDP, internet=SiteForward()),))


def reach(address: IPv4Address | IPv6Address) -> Reach:
    return Reach(address=address, port=443, transports=conventions.Transports.TCP, reason='a service there')


async def declared(
    exposure: Exposure | None,
    *reaches: Reach,
    uplink_down: bool = False,
    bulk_egress: BulkEgress | None = None,
) -> Constraints:
    """What a component exposed by `exposure`, in a namespace declaring `reaches`, derives."""
    _ = await run_with(Recorder(), stack='apps')
    async with declaring():
        namespace = application_namespace('placed-namespace', name='placed', reaches=reaches)
        return declared_constraints(exposure, namespace, uplink_down=uplink_down, bulk_egress=bulk_egress)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('exposure', 'reaches', 'uplink_down', 'bulk_egress'),
    [
        (AT_HOME, (), True, None),
        (RELAYED, (), False, None),
        (AT_HOME, (reach(HOME_ADDRESS),), False, None),
        (AT_HOME, (reach(HOME_ADDRESS_V6),), False, None),
        (FORWARDED, (), False, None),
        (None, (), False, BulkEgress('a torrent client')),
    ],
    ids=['uplink down', 'device', 'reach home v4', 'reach home v6', 'site forward', 'bulk egress'],
)
async def test_each_declaration_that_needs_the_home_site_derives_it(
    exposure: Exposure | None, reaches: tuple[Reach, ...], uplink_down: bool, bulk_egress: BulkEgress | None
) -> None:
    """A requirement, an address only home routes, the worker's own address, or metered egress: each alone derives the home site."""
    constraints = await declared(exposure, *reaches, uplink_down=uplink_down, bulk_egress=bulk_egress)

    assert constraints.site is not None


@pytest.mark.asyncio
async def test_an_exposure_at_home_and_a_reach_off_the_home_networks_derive_nothing() -> None:
    """An audience on `lan` and `media` holds no pod, and a reach elsewhere in private space is no home address."""
    assert await declared(AT_HOME) == UNCONSTRAINED
    assert await declared(AT_HOME, reach(ELSEWHERE)) == UNCONSTRAINED


def test_bulk_egress_says_what_leaves() -> None:
    with pytest.raises(ValueError, match='reason'):
        _ = BulkEgress(' ')


def loaded(graph: grimp.ImportGraph, module: str) -> set[str]:
    """Every module `module`'s imports load: what it imports at any depth, and each package above each of those, whose `__init__` runs first.

    The packages above `module` itself are left out: a stack program's is
    the dispatch table, which loads every program.
    """
    found: set[str] = set()
    pending = list(graph.find_modules_directly_imported_by(module))
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.add(current)
        pending.extend(graph.find_modules_directly_imported_by(current))
        parent = current.rpartition('.')[0]
        if parent:
            pending.append(parent)
    return found


def test_the_k8s_base_program_loads_no_application() -> None:
    """A platform component shares the application base's machinery, and declares no application.

    Each application's area is a package under `kluster.components.apps`;
    the modules beside them are what every application shares, and a
    platform component may use them: the monitoring component declares
    Grafana's routes through `exposure`. The graph is import-linter's own
    (`grimp`), followed as Python loads it, each package's `__init__` with
    the module under it.
    """
    import kluster.components.apps as base

    areas = tuple(f'{base.__name__}.{it.name}' for it in pkgutil.iter_modules(base.__path__) if it.ispkg)
    graph = grimp.build_graph('kluster', 'putils')

    assert areas
    assert sorted(it for it in loaded(graph, 'kluster.stacks.k8s_base') if it.startswith(areas)) == []


# -- the public records ----------------------------------------------------------


def records(monitor: Recorder) -> dict[str, dict[str, Any]]:
    """Every public record declared, by the name it publishes."""
    return {it.inputs['name']: it.inputs for it in monitor.of_type(RECORD)}


def test_a_record_is_declared_for_each_name_on_internet_and_for_no_other(exposed: Recorder) -> None:
    """A row on `internet` publishes its host in each of its zones, and a raw port's host its label in the primary.

    A row on a home Gateway alone publishes nothing, nor does a held row,
    whose name the legacy record holds, nor an apex, whose address is the
    `dns` stack's web origin.
    """
    primary = conventions.ZONE_PRIMARY

    assert sorted(records(exposed)) == sorted(
        [
            f'shop.{primary}',
            f'dav.{primary}',
            f'feed.{primary}',
            f'tv.{primary}',
            f'files.{primary}',
            f'peer.{primary}',
            'www.a.example',
            f'upload.{primary}',
            f'find.{primary}',
        ]
    )


def test_each_record_is_a_cname_to_the_front_its_row_is_at(exposed: Recorder) -> None:
    """Every name, in every zone, aliases a front, so an address that changes moves no application's record.

    A row at the home site's front aliases that front's name, and every other
    the cluster's, which the `dns` stack declares in the primary.
    """
    anchors = dns_base.AnchorAddresses(
        cluster_v4='203.0.113.10',
        cluster_v6='2001:db8::10',
    )
    declared = {
        record.fqdn(zone)
        for block in dns_base.blocks(anchors=anchors)
        for record in block.records
        if record.type == 'A' and record.label == conventions.FRONT_CLUSTER.label
        for zone in block.zones
    }
    home_declared = {
        record.fqdn(zone)
        for block in dns_base.blocks(anchors=anchors)
        for record in block.records
        if record.type == 'CNAME' and record.label == conventions.FRONT_HOME.label
        for zone in block.zones
    }

    assert len(declared) == 1
    assert home_declared == {conventions.FRONT_HOME.name}
    assert conventions.FRONT_HOME.zone == conventions.ZONE_PRIMARY
    for name, record in records(exposed).items():
        front = home_declared if name == f'files.{conventions.ZONE_PRIMARY}' else declared
        assert (record['type'], record['content']) == ('CNAME', *front), name


@pytest.mark.parametrize(
    ('name', 'proxied'),
    [
        ('www.a.example', True),
        (f'upload.{conventions.ZONE_PRIMARY}', False),
        (f'peer.{conventions.ZONE_PRIMARY}', False),
        (f'files.{conventions.ZONE_PRIMARY}', False),
    ],
    ids=['proxied', 'direct', 'raw-port-host', 'the-homes-front'],
)
def test_a_record_is_proxied_exactly_where_its_row_is(exposed: Recorder, name: str, proxied: bool) -> None:
    """`Proxied` behind the proxy; `Direct`, a raw port's host and a name at the home site's front past it."""
    assert records(exposed)[name]['proxied'] is proxied


def test_each_record_is_declared_in_its_zone_by_the_identifier_the_program_read(exposed: Recorder) -> None:
    found = {name: record['zoneId'] for name, record in records(exposed).items()}

    assert found[f'shop.{conventions.ZONE_PRIMARY}'] == ZONE_IDS[conventions.ZONE_PRIMARY]
    assert found['www.a.example'] == ZONE_IDS['a.example']


@pytest.mark.asyncio
async def test_a_zone_the_identifiers_lack_stops_the_run_naming_it() -> None:
    """The mapping is the `dns` stack's, and a zone it lacks would put the record nowhere."""
    _ = await run_with(Recorder(), stack='apps')
    with pytest.raises(ValueError, match=r"none for 'a\.example'"):
        async with declaring():
            expose(
                'site',
                EXPOSURES['site'],
                namespace='site',
                backend=Backend(service='site', port=8080),
                selector=None,
                fronts=replace(FRONTS, zone_ids={conventions.ZONE_PRIMARY: ZONE_IDS[conventions.ZONE_PRIMARY]}),
            )


def test_two_exposures_that_publish_one_name_are_refused_naming_it() -> None:
    """Each exposure declares its own records, and Cloudflare holds one per name.

    The census lets a raw port's host share its name with a row published
    direct in another application's exposure, which a program wiring both
    would declare twice.
    """
    peer = Exposure(ports=(Port('peer', 22000, conventions.Transports.TCP, internet=Balancer((Host('sync'),))),))
    discovery = Exposure(routes=(Route('sync', internet=Direct('clients present a certificate')),))

    held_peer = Exposure(
        ports=(Port('peer', 22000, conventions.Transports.TCP, internet=Balancer((Held(Host('sync')),))),)
    )

    published_once(EXPOSURES.values())
    published_once([held_peer, discovery])
    with pytest.raises(ValueError, match=rf'sync\.{conventions.ZONE_PRIMARY}'):
        published_once([peer, discovery])
