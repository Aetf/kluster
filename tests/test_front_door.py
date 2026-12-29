"""The front door in the `k8s-base` program, declared against mocks: the issuer, the certificates and the Gateways.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), with what the stack file holds -- every sealed
value the stack declares sealed in, the DNS-01 token among them -- twice
(rfc-007 §5.1, §5.2):

-   **as the installation stands**;
-   **with a census whose Gateway rows sit on other ports, a route in a
    second zone, a route in a third zone that no apex names, a row of each
    shape that asks a Gateway for a listener of its own** -- an apex and a
    bare name -- **and a redirect, which asks for none**, so that a listener built from a fixed port, a certificate built
    from a fixed zone list, two zones' certificates crossed, or a listener
    derived from anything but the rows that ask for it, reads differently
    from what the census asks.

Literals written here are the upstream projects' contracts: the Gateway API's
address type, listener protocols, redirect filter and path match type,
cert-manager's issuer kind.
"""

from __future__ import annotations

import ipaddress
import itertools
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, cast

import pytest
import pytest_asyncio
from k8s_base_installation import (
    CHART,
    OUTPUTS,
    PUBLISHED,
    SEALED,
    Run,
    applied,
)

from kluster import conventions

GATEWAY = 'crds:gateway.networking.k8s.io/v1:Gateway'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
CONFIG_GROUP = 'kubernetes:yaml/v2:ConfigGroup'
CLUSTER_ISSUER = 'crds:cert-manager.io/v1:ClusterIssuer'
CERTIFICATE = 'crds:cert-manager.io/v1:Certificate'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POOL = 'crds:cilium.io/v2:CiliumLoadBalancerIPPool'

TOKEN = conventions.sealed.DNS01_TOKEN

#: The ciphertext the stack file holds for the DNS-01 token, under its row's
#: name and its one data key, as `credentials` writes it.
(SEALED_TOKEN,) = cast('dict[str, str]', SEALED[TOKEN.name]).values()

#: The second zone the moved run's census routes a name in.
SECOND_ZONE = 'second.example'

#: The third zone the moved run's census routes a name in, which no `Apex`
#: names: a served zone with no apex listener.
THIRD_ZONE = 'third.example'

#: The zones the installation's census serves, the zones an `Apex` of it
#: names, and the labels its `Bare` rows answer, read before any run replaces
#: the census.
INSTALLED_ZONES = conventions.routes.served_zones()
INSTALLED_APEXES = tuple(
    zone
    for exposure in conventions.routes.EXPOSURES.values()
    for row in exposure.routes
    if isinstance(row, conventions.routes.Apex)
    for zone in row.zones
)
INSTALLED_BARE = tuple(
    row.host
    for exposure in conventions.routes.EXPOSURES.values()
    for row in map(conventions.routes.unwrapped, exposure.routes)
    if isinstance(row, conventions.routes.Route) and isinstance(row.lan, conventions.routes.Bare)
)

#: The ports the moved run moves the Gateways' two ports to.
MOVED_PORTS = conventions.GatewayPorts(http=10080, https=10443)

#: The label of the moved run's bare name.
BARE_LABEL = 'short'

#: The label of the moved run's redirect, and the raw port it sends a client to.
REDIRECT_LABEL = 'hop'
REDIRECT_PORT = 9443

#: The redirect off plain HTTP, as the Gateway API spells the filter.
REDIRECT = {'type': 'RequestRedirect', 'requestRedirect': {'scheme': 'https', 'statusCode': 301}}

#: The moved run's census: the installation's, one route in a second zone,
#: on `internet` and rewritten on `lan`, with an apex there, one route in a
#: third zone with none, and a bare name.
PROBE = {
    **conventions.routes.EXPOSURES,
    'probe': conventions.routes.Exposure(
        routes=(
            conventions.routes.Apex((SECOND_ZONE,)),
            conventions.routes.Route(
                'probe', internet=conventions.routes.PROXIED, lan=conventions.routes.REWRITE, zones=(SECOND_ZONE,)
            ),
        )
    ),
    'probe-plain': conventions.routes.Exposure(
        routes=(conventions.routes.Route('plain', internet=conventions.routes.PROXIED, zones=(THIRD_ZONE,)),)
    ),
    'probe-bare': conventions.routes.Exposure(
        routes=(conventions.routes.Route(BARE_LABEL, lan=conventions.routes.BARE),)
    ),
    'probe-redirect': conventions.routes.Exposure(
        routes=(
            conventions.routes.PortRedirect(
                REDIRECT_LABEL,
                REDIRECT_PORT,
                internet=conventions.routes.Direct('a raw port'),
                lan=conventions.routes.REWRITE,
            ),
        ),
        ports=(
            conventions.routes.Port(
                REDIRECT_LABEL,
                REDIRECT_PORT,
                conventions.Transports.TCP,
                internet=conventions.routes.Balancer(),
                lan=conventions.routes.Vip(REDIRECT_LABEL),
            ),
        ),
    ),
}


@contextmanager
def moved_census() -> Generator[None]:
    """The Gateways' ports moved, and one route in a second zone, for the length of a run."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions, 'GATEWAY_PORTS', MOVED_PORTS)
        patch.setattr(conventions.routes, 'EXPOSURES', PROBE)
        yield


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The program as the installation stands."""
    return await applied()


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def moved() -> Run:
    """The Gateways' rows moved and a second zone served."""
    with moved_census():
        return await applied()


def _gateways(run: Run) -> dict[str, dict[str, Any]]:
    return {it.inputs['metadata']['name']: it.inputs for it in run.monitor.of_type(GATEWAY)}


def _certificates(run: Run) -> list[dict[str, Any]]:
    return [it.inputs for it in run.monitor.of_type(CERTIFICATE)]


def _https(gateway: dict[str, Any]) -> list[dict[str, Any]]:
    """The zones' wildcard listeners."""
    return [
        listener
        for listener in gateway['spec']['listeners']
        if listener['protocol'] == 'HTTPS' and listener['hostname'].startswith('*.')
    ]


def _apexes(gateway: dict[str, Any]) -> list[dict[str, Any]]:
    """The HTTPS listeners on a zone's own name."""
    return [
        listener
        for listener in gateway['spec']['listeners']
        if listener['protocol'] == 'HTTPS' and not listener['hostname'].startswith('*.')
    ]


def _protocol(gateway: dict[str, Any], protocol: str) -> list[dict[str, Any]]:
    return [listener for listener in gateway['spec']['listeners'] if listener['protocol'] == protocol]


def _http(gateway: dict[str, Any]) -> dict[str, Any]:
    """The HTTP listener every Gateway has, which names no host."""
    (listener,) = [it for it in _protocol(gateway, 'HTTP') if 'hostname' not in it]
    return listener


def _bare(gateway: dict[str, Any]) -> list[dict[str, Any]]:
    """The plain HTTP listeners on a bare label (`Bare`)."""
    return [it for it in _protocol(gateway, 'HTTP') if 'hostname' in it]


def _filters(route: dict[str, Any]) -> list[dict[str, Any]]:
    """Every filter of every rule of a route."""
    return [it for rule in route['spec']['rules'] for it in rule.get('filters', [])]


# -- The certificates ------------------------------------------------------------


def test_a_certificate_per_served_zone_for_the_apex_and_the_wildcard(moved: Run) -> None:
    """Each zone the installation serves, and the zones the probe's routes name; each certificate covers both names of its zone."""
    names = sorted(sorted(certificate['spec']['dnsNames']) for certificate in _certificates(moved))

    assert names == sorted([sorted([zone, f'*.{zone}']) for zone in (*INSTALLED_ZONES, SECOND_ZONE, THIRD_ZONE)])


def test_every_certificate_is_issued_by_the_one_issuer(moved: Run) -> None:
    (issuer,) = [it.inputs for it in moved.monitor.of_type(CLUSTER_ISSUER)]

    for certificate in _certificates(moved):
        assert certificate['spec']['issuerRef'] == {
            'name': issuer['metadata']['name'],
            'kind': 'ClusterIssuer',
            'group': 'cert-manager.io',
        }


def test_the_issuer_answers_dns01_with_the_sealed_token(moved: Run) -> None:
    """The issuer's Cloudflare token is the Secret the SealedSecret yields, which holds the stack's ciphertext.

    The ciphertext is the stack's configuration's, under the row's name and
    data key, and the SealedSecret is named and placed as the row says, which
    is what the ciphertext is sealed to; the issuer reads the same name and key
    from the namespace cert-manager's chart is installed in.
    """
    (issuer,) = [it.inputs for it in moved.monitor.of_type(CLUSTER_ISSUER)]
    (secret,) = [
        it.inputs for it in moved.monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == TOKEN.name
    ]
    (solver,) = issuer['spec']['acme']['solvers']
    reference = solver['dns01']['cloudflare']['apiTokenSecretRef']

    assert secret['spec']['encryptedData'] == {reference['key']: SEALED_TOKEN}
    assert secret['spec']['template']['metadata']['name'] == reference['name']
    assert secret['metadata']['namespace'] == moved.inputs(CHART, 'cert-manager')['namespace']
    assert secret['metadata']['annotations'] == {f'sealedsecrets.bitnami.com/{TOKEN.scope.value}': 'true'}


# -- The Gateways ------------------------------------------------------------------


def _asked(gateway: dict[str, Any]) -> set[str]:
    """The addresses a Gateway asks for in Pulumi (empty where `worker-gua-sync` owns `spec.addresses`)."""
    return {address['value'] for address in gateway['spec'].get('addresses', ())}


def test_each_gateway_asks_for_addresses_of_the_pool_its_service_is_labeled_into(applied: Run) -> None:
    """An address the pool does not hold is one LB IPAM never allocates, and the Service then holds none.

    `wan-gw` omits `spec.addresses` in Pulumi so `worker-gua-sync` owns both its
    IPv4 and live IPv6 addresses via Server-Side Apply; every other Gateway asks
    for both families out of its static pool.
    """
    pools = [it.inputs['spec'] for it in applied.monitor.of_type(POOL)]
    for name, gateway in _gateways(applied).items():
        labels = gateway['spec']['infrastructure']['labels']
        (pool,) = [it for it in pools if it['serviceSelector']['matchLabels'].items() <= labels.items()]
        blocks = [ipaddress.ip_network(block['cidr']) for block in pool['blocks']]

        if name == conventions.GATEWAY_WAN:
            assert 'addresses' not in gateway['spec'], name
            assert labels == {conventions.LB_POOL_LABEL: conventions.POOL_WORKER}, name
            continue

        assert {address['type'] for address in gateway['spec']['addresses']} == {'IPAddress'}, name
        assert {ipaddress.ip_address(it).version for it in _asked(gateway)} == {4, 6}, name
        for address in _asked(gateway):
            assert any(ipaddress.ip_address(address) in block for block in blocks), (name, address)


def test_two_gateways_have_one_sharing_key_exactly_where_they_share_addresses(applied: Run) -> None:
    """The census's raw Services hold each Gateway's addresses from their own namespaces (rfc-007 §4.4, rfc-008 §4.1).

    LB IPAM shares an address only between Services carrying one sharing key,
    and across namespaces only where both carry the cross-namespace
    annotation, so every Gateway carries both. Two Gateways at one address
    under two keys leave the second without it, and two at different
    addresses under one key let a raw port at the one be allocated the other's.
    """
    gateways = _gateways(applied)
    keys: dict[str, str] = {}
    for name, gateway in gateways.items():
        annotations = gateway['spec']['infrastructure']['annotations']
        keys[name] = annotations['lbipam.cilium.io/sharing-key']
        assert annotations['lbipam.cilium.io/sharing-cross-namespace'] == '*', name

    assert all(keys.values())
    for one, other in itertools.combinations(gateways, 2):
        share = bool(_asked(gateways[one]) & _asked(gateways[other]))
        assert (keys[one] == keys[other]) == share, (one, other)


def test_the_listeners_ports_are_the_gateway_ports(moved: Run) -> None:
    """Every Gateway listens on `GATEWAY_PORTS`, which are the ports the node firewall opens to Envoy and the balancer forwards.

    The run moves both ports, so a listener that kept a number of its own
    would differ from them.
    """
    for name, gateway in _gateways(moved).items():
        assert {listener['port'] for listener in _protocol(gateway, 'HTTPS')} == {MOVED_PORTS.https}, name
        assert _protocol(gateway, 'TLS') == [], name
        assert {listener['port'] for listener in _protocol(gateway, 'HTTP')} == {MOVED_PORTS.http}, name


def test_each_https_listener_serves_its_own_zones_certificate(moved: Run) -> None:
    """One HTTPS listener per served zone, on the zone's wildcard, terminating with that zone's certificate.

    The certificate is found by the names it covers, and it is in the
    Gateways' own namespace, so the listener refers across none.
    """
    by_wildcard = {
        name: certificate
        for certificate in _certificates(moved)
        for name in certificate['spec']['dnsNames']
        if name.startswith('*.')
    }

    for name, gateway in _gateways(moved).items():
        listeners = _https(gateway)
        assert sorted(listener['hostname'] for listener in listeners) == sorted(by_wildcard), name
        for listener in listeners:
            certificate = by_wildcard[listener['hostname']]
            assert listener['tls']['mode'] == 'Terminate'
            assert listener['tls']['certificateRefs'] == [{'name': certificate['spec']['secretName']}], name
            assert certificate['metadata']['namespace'] == gateway['metadata']['namespace']


def test_a_route_attaches_to_the_https_listeners_only_from_a_namespace_carrying_the_route_label(moved: Run) -> None:
    """Every listener an application's route attaches to: the zones', the apexes' and the bare names'."""
    for name, gateway in _gateways(moved).items():
        for listener in [*_protocol(gateway, 'HTTPS'), *_bare(gateway)]:
            assert listener['allowedRoutes']['namespaces'] == {
                'from': 'Selector',
                'selector': {'matchLabels': dict(conventions.routes.ROUTE_LABEL)},
            }, name


def test_plain_http_is_answered_with_the_redirect_and_on_internet_gw_with_the_node_check(applied: Run) -> None:
    """The HTTP listener admits the Gateways' own namespace alone, where the redirect matches every path.

    The program declares two routes there: the redirect, and the node
    check's, on `internet-gw` alone, which matches its one path exactly and
    forwards it to a Service of that namespace. So every other Gateway
    answers the redirect alone, and neither route attaches anywhere else.
    The namespace carries no route label, so neither attaches to an HTTPS
    listener, and a route the program declares in any other namespace,
    Grafana's among them, names no HTTP listener.
    """
    gateways = _gateways(applied)
    services = {
        (it.inputs['metadata']['namespace'], it.inputs['metadata']['name']): it.inputs
        for it in applied.monitor.of_type('kubernetes:core/v1:Service')
    }
    namespaces = {
        it.inputs['metadata']['name']: it.inputs for it in applied.monitor.of_type('kubernetes:core/v1:Namespace')
    }
    declared = [it.inputs for it in applied.monitor.of_type(HTTP_ROUTE)]
    routes = [it for it in declared if it['metadata']['namespace'] == conventions.GATEWAY_NAMESPACE]
    elsewhere = [it for it in declared if it['metadata']['namespace'] != conventions.GATEWAY_NAMESPACE]
    (redirect,) = [it for it in routes if REDIRECT in _filters(it)]
    (node_check,) = [it for it in routes if it is not redirect]

    assert sorted((ref['name'], ref['sectionName']) for ref in redirect['spec']['parentRefs']) == sorted(
        (name, _http(gateway)['name']) for name, gateway in gateways.items()
    )
    (rule,) = redirect['spec']['rules']
    assert 'matches' not in rule
    assert 'backendRefs' not in rule
    assert rule['filters'] == [REDIRECT]

    assert [(ref['name'], ref['sectionName']) for ref in node_check['spec']['parentRefs']] == [
        (conventions.GATEWAY_INTERNET, _http(gateways[conventions.GATEWAY_INTERNET])['name'])
    ]
    assert 'hostnames' not in node_check['spec']
    (rule,) = node_check['spec']['rules']
    assert rule['matches'] == [{'path': {'type': 'Exact', 'value': conventions.NODE_CHECK_PATH}}]
    assert 'filters' not in rule
    (backend,) = rule['backendRefs']
    assert 'namespace' not in backend
    service = services[(conventions.GATEWAY_NAMESPACE, backend['name'])]
    assert backend['port'] in {port['port'] for port in service['spec']['ports']}

    assert not [
        ref
        for route in elsewhere
        for ref in route['spec']['parentRefs']
        if ref.get('sectionName') == _http(gateways[ref['name']])['name']
    ]
    for name, gateway in gateways.items():
        assert _http(gateway)['allowedRoutes']['namespaces'] == {'from': 'Same'}, name
    labels = namespaces[conventions.GATEWAY_NAMESPACE]['metadata']['labels']
    assert not conventions.routes.ROUTE_LABEL.items() <= labels.items()


# -- The listeners the rows ask for --------------------------------------------


def test_an_apex_listener_exists_exactly_for_each_zone_an_apex_names(moved: Run) -> None:
    """Where the apex's record leads, on the zone's own name, with the zone's certificate, which covers the apex.

    An apex's record is the balancer's own addresses (declarative/dns.md §2),
    so a Gateway has the listeners exactly where it holds them: one anywhere
    else answers for a name that no record brings there. The zones are the
    installation's apexes and the probe's; the third zone is served, and no
    `Apex` names it, so it has none.
    """
    balancer = {cast('str', PUBLISHED[it]) for it in (OUTPUTS.cluster_endpoint, OUTPUTS.cluster_endpoint_v6)}
    secrets = {
        name: certificate['spec']['secretName']
        for certificate in _certificates(moved)
        for name in certificate['spec']['dnsNames']
    }
    gateways = _gateways(moved)

    assert any(balancer <= _asked(gateway) for gateway in gateways.values())
    for name, gateway in gateways.items():
        apexes = _apexes(gateway)
        expected = (*INSTALLED_APEXES, SECOND_ZONE) if balancer <= _asked(gateway) else ()
        assert sorted(listener['hostname'] for listener in apexes) == sorted(expected), name
        for apex in apexes:
            assert apex['tls'] == {'mode': 'Terminate', 'certificateRefs': [{'name': secrets[apex['hostname']]}]}


@pytest.mark.asyncio
async def test_a_census_holding_a_passthrough_is_refused_naming_it() -> None:
    """No listener is declared for it, since Cilium would drop it together with the zone's wildcard on 443.

    The row is held, which changes nothing: its listener would stand while the
    legacy VPS holds the name, and take the zone's names down with it. The
    refusal names the row and the decision on how it is reached instead.
    """
    census = {
        **conventions.routes.EXPOSURES,
        'probe-passthrough': conventions.routes.Exposure(
            routes=(
                conventions.routes.Held(
                    conventions.routes.Passthrough(
                        'tunnel',
                        internet=conventions.routes.Direct('the pod reads the client certificate'),
                        lan=conventions.routes.REWRITE,
                    )
                ),
            )
        ),
    }
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.routes, 'EXPOSURES', census)
        with pytest.raises(ValueError, match=r"'tunnel'.*kluster-ops#723"):
            _ = await applied()


def test_a_bare_listener_exists_exactly_for_each_name_of_each_bare_row(moved: Run) -> None:
    """Plain HTTP on each `Bare` row's bare label alone, on the Gateway at the VIP the name is rewritten to.

    The resolvers answer the bare label and `<label>.h.ucw.phd` at the LAN VIP
    (declarative/dns.md §3), while the browser sends the bare label as `Host`,
    so `lan-gw` listens on that label alone; a `Route` whose `lan` is a plain
    rewrite asks for none either.
    """
    vip = conventions.LAN_POOL.default_vip
    gateways = _gateways(moved)

    assert any(str(vip.v4) in _asked(gateway) for gateway in gateways.values())
    for name, gateway in gateways.items():
        labels = (*INSTALLED_BARE, BARE_LABEL) if str(vip.v4) in _asked(gateway) else ()
        assert [listener['hostname'] for listener in _bare(gateway)] == list(labels), name


def test_a_redirect_asks_no_gateway_for_a_listener(moved: Run) -> None:
    """Its route attaches to the primary zone's wildcard listener, as a route in the primary does.

    A listener for its name -- a TLS passthrough above all, which Cilium
    drops together with the wildcard it intersects -- would take every name
    of the zone off the Gateway with it, so none names it, and it takes no
    certificate of its own.
    """
    name = f'{REDIRECT_LABEL}.{conventions.ZONE_PRIMARY}'

    for gateway, spec in _gateways(moved).items():
        assert [it for it in spec['spec']['listeners'] if it.get('hostname') == name] == [], gateway
        assert _protocol(spec, 'TLS') == [], gateway
    assert [it for it in _certificates(moved) if name in it['spec']['dnsNames']] == []


# -- What waits for what ---------------------------------------------------------


@pytest.mark.parametrize(
    ('kind', 'definitions'),
    [
        (GATEWAY, (CONFIG_GROUP, 'cilium-gateway-api')),
        (HTTP_ROUTE, (CONFIG_GROUP, 'cilium-gateway-api')),
        (CLUSTER_ISSUER, (CHART, 'cert-manager')),
        (CERTIFICATE, (CHART, 'cert-manager')),
        (SEALED_SECRET, (CHART, 'sealed-secrets')),
    ],
    ids=['gateway', 'http-route', 'issuer', 'certificate', 'sealed-secret'],
)
def test_each_object_waits_for_what_installs_its_definition(
    moved: Run, kind: str, definitions: tuple[str, str]
) -> None:
    """The provider waits for workloads, not for a definition to register, so each kind is declared behind its source.

    Held through the chain of declared dependencies, since an object can wait
    for its definition by way of another object that does.
    """
    source = moved.urn(*definitions)
    instances = moved.monitor.of_type(kind)

    assert instances
    for instance in instances:
        assert source in _behind(moved, moved.urn(kind, instance.name)), instance.name


def _behind(run: Run, urn: str) -> set[str]:
    """Every URN `urn` waits for, directly or through what it waits for."""
    registrations = run.monitor.registrations
    seen: set[str] = set()
    pending = list(registrations[urn].dependencies)
    while pending:
        dependency = pending.pop()
        if dependency not in seen:
            seen.add(dependency)
            if dependency in registrations:
                pending.extend(registrations[dependency].dependencies)
    return seen
