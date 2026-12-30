"""The rule list: which rows a census implies, and how rows render.

Plain data, and no runtime: what a census implies is a function of its rows,
and what a row renders as is a function of the row. Each derivation is held
against literals for hand-built rows, since a derivation can move with no new
value typed anywhere (style/pulumi.md). How the program hands the result to
each instance is `test_dns_stack.py`; how the provider writes it is
`test_dns_adguard.py`.
"""

import importlib
import re
from collections.abc import Iterable
from ipaddress import IPv4Address, IPv4Network, IPv6Address

import invented_hosts
import pytest

from kluster import conventions
from kluster.components.dns import base
from kluster.components.dns.aliases import (
    HOST_ALIASES,
    RESERVED_LABELS,
    TRANSITIONAL_DEVICE_CNAMES,
    host_alias_rewrites,
    transitional_rewrites,
)
from kluster.components.dns.base import overlay_records
from kluster.components.dns.legacy import LEGACY
from kluster.components.dns.record import Block, cname, zone_records
from kluster.components.dns.resolver_settings import UPSTREAMS, upstream_dns
from kluster.components.dns.rewrites import (
    HEADER,
    Blocklist,
    ClientScope,
    Nxdomain,
    Rewrite,
    RuleBlock,
    blocklist_clients,
    gateway_rewrites,
    host_rewrites,
    legacy_vhost_rewrites,
    overlay_rewrites,
    reserved_nxdomain,
    rewrites,
    user_rules,
)
from kluster.conventions.routes import (
    BARE,
    PROXIED,
    REWRITE,
    Apex,
    Balancer,
    Direct,
    Exposure,
    Heard,
    Held,
    Host,
    Passthrough,
    Port,
    PortRedirect,
    Route,
    Vip,
)
from kluster.providers.adguard import Client

#: The two VIPs, written out: what a home client is answered with is the
#: thing under test, so it is stated rather than read back from the pool.
LAN_VIP = ('192.168.71.1', 'fd1a:665f:8bcb:71::1')
MEDIA_VIP = ('192.168.71.2', 'fd1a:665f:8bcb:71::2')

#: A reason for the rows published direct, whose wording nothing here reads.
REASON = Direct('a reason')


PROXY = conventions.gateway.BridgedService(name='proxy', address=IPv4Address('192.0.2.80'), artifact='caddy')

#: A client as the AdGuard provider's `clients` section takes one, every field but its name beside the point here.
CONSOLE: Client = {
    'name': 'Console',
    'ids': ['02:00:00:00:00:01'],
    'tags': [],
    'upstreams': [],
    'use_global_settings': True,
    'filtering_enabled': False,
    'parental_enabled': False,
    'safebrowsing_enabled': False,
    'safe_search': {
        'enabled': False,
        'bing': True,
        'duckduckgo': True,
        'ecosia': True,
        'google': True,
        'pixabay': True,
        'yandex': True,
        'youtube': True,
    },
    'use_global_blocked_services': True,
    'blocked_services': [],
    'blocked_services_schedule': {'time_zone': 'Local'},
    'ignore_querylog': False,
    'ignore_statistics': False,
    'upstreams_cache_enabled': False,
    'upstreams_cache_size': 0,
}


# --------------------------------------------------------------------------
# Rendering.


def test_every_rewrite_renders_with_the_exact_anchor() -> None:
    """`|name^` matches the name and nothing under it.

    The subtree form, `||name^`, would answer every name under a bare label's
    spelling too -- `||tube^` answers the whole `.tube` top-level domain with
    the proxy's address.
    """
    rendered = user_rules([RuleBlock('one', (Rewrite(domain='tube', answer=IPv4Address('192.0.2.80')),))])

    assert rendered == (HEADER, '! one', '|tube^$dnsrewrite=NOERROR;A;192.0.2.80')


def test_the_record_type_is_the_answers_and_no_rule_narrows_the_query_type() -> None:
    """A for an IPv4 address, AAAA for an IPv6 one, CNAME for a name, and no `$dnstype`.

    Without a type restriction a rewrite answers every query type for its
    name, the other types with an empty `NOERROR`, so no query for the name
    reaches an upstream.
    """
    rendered = user_rules(
        [
            RuleBlock(
                'answers',
                (
                    Rewrite(domain='photos.example.test', answer=IPv4Address('192.0.2.1')),
                    Rewrite(domain='photos.example.test', answer=IPv6Address('2001:db8::1')),
                    Rewrite(domain='printer.home.arpa', answer='printer.h.ucw.phd'),
                ),
            )
        ]
    )

    assert rendered[2:] == (
        '|photos.example.test^$dnsrewrite=NOERROR;A;192.0.2.1',
        '|photos.example.test^$dnsrewrite=NOERROR;AAAA;2001:db8::1',
        '|printer.home.arpa^$dnsrewrite=NOERROR;CNAME;printer.h.ucw.phd',
    )
    assert not any('dnstype' in rule for rule in rendered)


def test_the_list_is_the_header_then_each_block_under_its_source_in_order() -> None:
    """The list renders the same on every run, so any line in it that the program did not render was typed by hand."""
    rendered = user_rules(
        [
            RuleBlock('first', (Rewrite(domain='a.test', answer=IPv4Address('192.0.2.1')),)),
            RuleBlock('second', ()),
            RuleBlock('third', (Rewrite(domain='b.test', answer=IPv4Address('192.0.2.2')),)),
        ]
    )

    assert rendered == (
        HEADER,
        '! first',
        '|a.test^$dnsrewrite=NOERROR;A;192.0.2.1',
        '! second',
        '! third',
        '|b.test^$dnsrewrite=NOERROR;A;192.0.2.2',
    )
    assert HEADER.startswith('! ')


def test_a_blocklist_renders_one_subtree_rule_per_host_naming_its_own_client() -> None:
    """The subtree form, since a blocked host's names under it are blocked too, and `$client=` its own row's client."""
    other: Client = {**CONSOLE, 'name': 'Tablet'}
    rendered = user_rules(
        [
            RuleBlock(
                'blocked',
                (
                    Blocklist(client=CONSOLE, hosts=('update.example.test', 'cdn.example.test')),
                    Blocklist(client=other, hosts=('games.example.test',)),
                ),
            )
        ]
    )

    assert rendered[2:] == (
        '||update.example.test^$client=Console',
        '||cdn.example.test^$client=Console',
        '||games.example.test^$client=Tablet',
    )


def test_the_clients_are_the_ones_the_blocklist_rows_hold_each_once() -> None:
    blocks = [
        RuleBlock('one', (Blocklist(client=CONSOLE, hosts=('a.test',)),)),
        RuleBlock('two', (Rewrite(domain='b.test', answer=IPv4Address('192.0.2.1')), Blocklist(CONSOLE, ('c.test',)))),
    ]

    assert blocklist_clients(blocks) == (CONSOLE,)


@pytest.mark.parametrize(
    'answer',
    [
        'host.example.test',
        'h.ucw.phd',
        'host.home.arpa',
        'host.h.ucw.phd.example.test',
        'Host.h.ucw.phd',
        'host h.ucw.phd',
    ],
)
def test_a_cname_target_outside_the_hosts_zone_is_refused_at_construction(answer: str) -> None:
    """An instance resolves a CNAME's target upstream, and only the gateway's resolver answers `h.ucw.phd`."""
    with pytest.raises(ValueError, match=rf'\bprinter\.home\.arpa\b.*{re.escape(repr(answer))}'):
        _ = Rewrite(domain='printer.home.arpa', answer=answer)


def test_a_cname_target_under_the_hosts_zone_is_built() -> None:
    assert Rewrite(domain='printer.home.arpa', answer='printer.h.ucw.phd').record_type == 'CNAME'


@pytest.mark.parametrize('domain', ['tube^', 'two words', '', 'a..b', '-lead.test', 'tube$client=x'])
def test_a_name_that_would_end_the_rules_pattern_is_refused(domain: str) -> None:
    with pytest.raises(ValueError, match=re.escape(repr(domain))):
        _ = Rewrite(domain=domain, answer=IPv4Address('192.0.2.1'))


def test_a_client_name_that_would_need_quoting_is_refused() -> None:
    with pytest.raises(ValueError, match='Living room'):
        _ = Blocklist(client={**CONSOLE, 'name': 'Living room'}, hosts=('a.test',))


#: `go` given its bare name twice: by its route, and by a legacy row the cut did not delete.
BARE_GO = RuleBlock('exposures', rewrites([Exposure(routes=(Route(host='go', lan=BARE),))]))
LEGACY_GO = RuleBlock(
    'legacy',
    legacy_vhost_rewrites(
        (
            conventions.gateway.LegacyVhost(
                label='go',
                upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8080),
                bare_name=True,
            ),
        ),
        PROXY,
    ),
)


@pytest.mark.parametrize(
    'second',
    [LEGACY_GO, RuleBlock('alias', (Rewrite(domain='go', answer=IPv4Address(LAN_VIP[0])),))],
    ids=['another-answer', 'the-same-answer'],
)
def test_a_name_two_blocks_answer_is_refused(second: RuleBlock) -> None:
    with pytest.raises(ValueError, match=rf'\bgo\b.*{BARE_GO.source}.*{second.source}'):
        _ = user_rules([BARE_GO, second])


# --------------------------------------------------------------------------
# The derivations.


def test_a_legacy_row_renders_its_name_at_the_proxy_and_a_bare_row_two_more() -> None:
    """The bare label for a client that asks for it, and the label under `h.ucw.phd` for one that appends the search domain first."""
    legacy = (
        conventions.gateway.LegacyVhost(
            label='tube',
            upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8096),
            bare_name=True,
        ),
        conventions.gateway.LegacyVhost(
            label='seedwatch',
            upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8490),
        ),
    )

    assert user_rules([RuleBlock('legacy', legacy_vhost_rewrites(legacy, PROXY))])[2:] == (
        '|tube.lan.ucw.phd^$dnsrewrite=NOERROR;A;192.0.2.80',
        '|tube^$dnsrewrite=NOERROR;A;192.0.2.80',
        '|tube.h.ucw.phd^$dnsrewrite=NOERROR;A;192.0.2.80',
        '|seedwatch.lan.ucw.phd^$dnsrewrite=NOERROR;A;192.0.2.80',
    )


def test_the_gateways_own_names_are_the_controllers_and_each_resolvers_at_the_proxy() -> None:
    resolvers = (
        conventions.gateway.BridgedService(
            name='one', address=IPv4Address('192.0.2.3'), artifact='adguard', vhost='one.example.test'
        ),
        conventions.gateway.BridgedService(name='quiet', address=IPv4Address('192.0.2.4'), artifact='adguard'),
    )

    assert gateway_rewrites('console.example.test', resolvers, PROXY) == (
        Rewrite(domain='console.example.test', answer=IPv4Address('192.0.2.80')),
        Rewrite(domain='one.example.test', answer=IPv4Address('192.0.2.80')),
    )


def _answered(exposures: list[Exposure]) -> dict[str, tuple[str, ...]]:
    """Each rewritten name and the addresses it is answered with, in the order emitted."""
    answered: dict[str, tuple[str, ...]] = {}
    for entry in rewrites(exposures):
        answered[entry.domain] = (*answered.get(entry.domain, ()), str(entry.answer))
    return answered


def test_each_shape_is_rewritten_at_the_vip_of_the_gateway_it_sets() -> None:
    """A row of each shape, and what home clients are answered for it, Gateway by Gateway.

    A row on `lan` is answered with the LAN VIP and one on `media` with the
    media VIP, in each zone the row is published in; a bare name adds the bare
    label and the label under the hosts' zone, which a client that resolves a
    single label only under its search domain asks for; a raw port's VIP host
    is rewritten in the primary. A row on `internet` alone, an apex, a heard
    side and a held row publish none, and neither does a VIP host that a held
    row stands on.

    Each name is answered with both families of its VIP. AdGuard answers the
    other family of a rewritten name with an empty response rather than
    forwarding it, so a v4-only rewrite would leave the name with no IPv6
    address for a home client.
    """
    census = [
        Exposure(routes=(Route('www', internet=PROXIED),)),
        Exposure(routes=(Route('photos', internet=REASON, lan=REWRITE, zones=('ucw.phd', 'peifeng.phd')),)),
        Exposure(routes=(Route('tube', internet=PROXIED, media=REWRITE),)),
        Exposure(routes=(Route('go', lan=BARE),)),
        Exposure(routes=(Passthrough('syncapi', internet=REASON, lan=REWRITE),)),
        Exposure(routes=(Passthrough('relay', media=REWRITE),)),
        Exposure(
            routes=(PortRedirect('find', 8443, media=REWRITE),),
            ports=(Port('find', 8443, conventions.Transports.TCP, media=Vip('find')),),
        ),
        Exposure(routes=(Apex(('unlimited-code.works',)),)),
        Exposure(routes=(Held(Route('mon', internet=PROXIED, lan=REWRITE)),)),
        Exposure(ports=(Port('imap', 1993, conventions.Transports.TCP, lan=Vip('imap')),)),
        Exposure(ports=(Port('cast', 8009, conventions.Transports.TCP, media=Vip('cast')),)),
        Exposure(ports=(Port('discovery', 7359, conventions.Transports.UDP, media=Heard()),)),
        Exposure(
            ports=(
                Port(
                    'peer',
                    22000,
                    conventions.Transports.TCP_AND_UDP,
                    internet=Balancer((Held(Host('peer')),)),
                    lan=Vip('peer'),
                ),
            )
        ),
    ]

    assert _answered(census) == {
        'photos.ucw.phd': LAN_VIP,
        'photos.peifeng.phd': LAN_VIP,
        'tube.unlimited-code.works': MEDIA_VIP,
        'go.unlimited-code.works': LAN_VIP,
        'go': LAN_VIP,
        'go.h.ucw.phd': LAN_VIP,
        'syncapi.unlimited-code.works': LAN_VIP,
        'relay.unlimited-code.works': MEDIA_VIP,
        'find.unlimited-code.works': MEDIA_VIP,
        'imap.unlimited-code.works': LAN_VIP,
        'cast.unlimited-code.works': MEDIA_VIP,
    }


def test_rows_that_share_a_host_publish_one_rewrite() -> None:
    """The discovery server's redirect, its port's VIP and the peer port's VIP are one name with one answer.

    Two rewrites for one name and family would be two rows on the
    resolvers, written under one resource name.
    """
    census = [
        Exposure(
            routes=(PortRedirect('syncapi', 8443, internet=REASON, lan=REWRITE),),
            ports=(Port('stdiscosrv', 8443, conventions.Transports.TCP, internet=Balancer(), lan=Vip('syncapi')),),
        ),
        Exposure(
            ports=(
                Port(
                    'syncthing',
                    22000,
                    conventions.Transports.TCP_AND_UDP,
                    internet=Balancer((Host('syncapi'),)),
                    lan=Vip('syncapi'),
                ),
            )
        ),
    ]

    assert rewrites(census) == (
        Rewrite(domain='syncapi.unlimited-code.works', answer=conventions.LAN_POOL.default_vip.v4),
        Rewrite(domain='syncapi.unlimited-code.works', answer=conventions.LAN_POOL.default_vip.v6),
    )


@pytest.mark.parametrize('held', [False, True], ids=['cut', 'held'])
def test_the_portals_name_is_answered_at_home_where_a_client_pod_dials_the_issuer(held: bool) -> None:
    """A browser at home and a client's pod reach the portal at one address, and both through its cut alike.

    The rewrite answers the portal's name for a browser at home, and the
    issuer's addresses answer it for a client's pod (`conventions.sso.issuer`),
    so the two derivations agree on every row the portal can be declared
    with: while the legacy VPS holds the name, neither answers it.
    """
    row = Route('auth', internet=PROXIED, lan=REWRITE)
    portal = Exposure(routes=(Held(row) if held else row,))
    issuer = conventions.sso.issuer(portal)
    answered = _answered([portal])

    assert answered.get(issuer.host, ()) == tuple(str(address) for address in issuer.addresses)
    assert bool(issuer.addresses) is not held


def test_the_overlay_rewrites_are_the_overlay_records_both_ways() -> None:
    """For an overlay name there is one answer, whichever path a client takes.

    alice and bob answer from the rewrite and every other resolver from the
    public record, and both are derived from the same roster entry. Held
    against the host block as the `dns` stack publishes it rather than against
    a copy of the roster, so a pair that differs in the name, the address, the
    members or the count fails here -- and a pair on one side only is a name
    that resolves differently depending on who is asked.
    """
    rewritten = {(entry.domain, str(entry.answer)) for entry in overlay_rewrites(conventions.overlay.ROSTER)}
    published = {(record.fqdn(conventions.ZONE_SHORT), record.content) for record in overlay_records()}

    assert rewritten == published


def test_every_declared_host_and_bare_route_fqdn_answers_under_the_domain_the_network_pushes() -> None:
    """The tunnel's pushed search domain matches the hosts' zone so bare labels complete the same way at home and on the tunnel.

    Overlay `*.zt.ucw.phd` rewrites stay under `OVERLAY_ZONE` beside their
    public records; the domain the network pushes (`MANAGED_DNS.domain`) is
    the hosts' zone, covering every declared host's FQDN and every `Bare`
    route's search-domain completion.
    """
    pushed = conventions.overlay.MANAGED_DNS.domain
    assert pushed == conventions.HOSTS_ZONE

    declared = host_rewrites(conventions.hosts.validated(), overlay_subnet=conventions.overlay.SUBNET)
    fqdns = {entry.domain for entry in declared if '.' in entry.domain}
    assert fqdns
    for fqdn in fqdns:
        assert fqdn.endswith(f'.{pushed}'), fqdn

    bare_labels = {
        row.host
        for exposure in conventions.routes.EXPOSURES.values()
        for row in exposure.routes
        if isinstance(row, Route) and isinstance(row.lan, conventions.routes.Bare)
    }
    assert bare_labels
    answered = {entry.domain for entry in rewrites(conventions.routes.EXPOSURES.values())}
    for label in bare_labels:
        assert f'{label}.{pushed}' in answered

    for entry in overlay_rewrites(conventions.overlay.ROSTER):
        assert entry.domain.endswith(f'.{conventions.OVERLAY_ZONE}'), entry.domain


def test_an_overlay_rewrite_is_one_family() -> None:
    """The overlay is IPv4-only, so an overlay name has an A answer and no other.

    An A rewrite answers AAAA with an empty `NOERROR`, which is what the
    A-only public record produces too; a second family would be an answer the
    public record does not give.
    """
    entries = overlay_rewrites(conventions.overlay.ROSTER)

    assert entries
    assert {entry.record_type for entry in entries} == {'A'}


def test_the_package_does_not_shadow_this_module_with_the_function_it_holds() -> None:
    """`from kluster.components.dns import rewrites` is the module, not the function.

    The package exports `Rewrite` and `ResolverConfiguration` and deliberately
    not the derivation: a package attribute of that name shadows the module
    that defines it. Nothing raises when it does — the import succeeds and
    binds the function, and the failure surfaces at the first attribute lookup
    on it, arbitrarily far away. It has already happened once, so the reason
    recorded in the package docstring is backed by this case rather than by
    care.

    Asked at runtime because that is where the binding is made: the attribute
    exists as a side effect of the package importing from the submodule, which
    a type checker does not see and this case therefore cannot ask statically.
    """
    package = importlib.import_module('kluster.components.dns')
    module = importlib.import_module('kluster.components.dns.rewrites')

    assert package.rewrites is module
    assert 'rewrites' not in package.__all__


# --------------------------------------------------------------------------
# Declared hosts, reserved names, host aliases, and transitional rows.


def test_a_declared_host_splits_answers_by_asker_subnet_and_a_fixed_host_answers_ordered_unscoped() -> None:
    """A `Host` answers home IPv4+ULA outside the overlay subnet and overlay IPv4 inside it; a `FixedHost` answers ordered unscoped."""
    subnet = IPv4Network('10.144.0.0/16')
    split = conventions.hosts.Host(
        'box',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN,
            v4=conventions.SERVER_LAN.v4[201],
            mac='02:00:5e:00:00:a1',
        ),
        overlay=conventions.overlay.EnrolledMember(
            name='Box',
            node_id='0000000001',
            address=IPv4Address('10.144.201.1'),
            role=conventions.overlay.Role.INFRA,
        ),
    )
    fixed = conventions.hosts.FixedHost(
        'edge',
        addresses=(IPv4Address('192.0.2.180'), IPv4Address('192.0.2.1')),
        overlay=conventions.overlay.EnrolledMember(
            name='Edge',
            node_id='0000000002',
            address=IPv4Address('10.144.202.2'),
            role=conventions.overlay.Role.INFRA,
        ),
    )

    rendered = user_rules([RuleBlock('hosts', host_rewrites((split, fixed), overlay_subnet=subnet))])[2:]

    assert rendered == (
        f'|box^$dnsrewrite=NOERROR;A;{split.at.v4},client=~10.144.0.0/16',
        f'|box^$dnsrewrite=NOERROR;AAAA;{split.at.v6},client=~10.144.0.0/16',
        '|box^$dnsrewrite=NOERROR;A;10.144.201.1,client=10.144.0.0/16',
        f'|box.h.ucw.phd^$dnsrewrite=NOERROR;A;{split.at.v4},client=~10.144.0.0/16',
        f'|box.h.ucw.phd^$dnsrewrite=NOERROR;AAAA;{split.at.v6},client=~10.144.0.0/16',
        '|box.h.ucw.phd^$dnsrewrite=NOERROR;A;10.144.201.1,client=10.144.0.0/16',
        '|edge^$dnsrewrite=NOERROR;A;192.0.2.180',
        '|edge^$dnsrewrite=NOERROR;A;192.0.2.1',
        '|edge.h.ucw.phd^$dnsrewrite=NOERROR;A;192.0.2.180',
        '|edge.h.ucw.phd^$dnsrewrite=NOERROR;A;192.0.2.1',
    )


def test_a_host_that_is_no_overlay_member_answers_every_client_with_its_home_addresses() -> None:
    """A tunnelled client is a home client to such a host, so no answer is held back from it."""
    at = conventions.SiteHost(
        network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[201], mac='02:00:5e:00:00:a1'
    )
    rows = host_rewrites((conventions.hosts.Host('box', at=at),), overlay_subnet=IPv4Network('10.144.0.0/16'))

    assert user_rules([RuleBlock('hosts', rows)])[2:] == (
        f'|box^$dnsrewrite=NOERROR;A;{at.v4}',
        f'|box^$dnsrewrite=NOERROR;AAAA;{at.v6}',
        f'|box.h.ucw.phd^$dnsrewrite=NOERROR;A;{at.v4}',
        f'|box.h.ucw.phd^$dnsrewrite=NOERROR;AAAA;{at.v6}',
    )


def test_a_roaming_host_answers_ordered_home_ipv4s_then_overlay_on_lan_and_overlay_alone_on_tunnel() -> None:
    """A `RoamingHost` emits ordered home IPv4s followed by overlay IPv4 outside the overlay subnet (no AAAA), and overlay IPv4 alone inside it."""
    subnet = IPv4Network('10.144.0.0/16')
    wired = conventions.SiteDevice(
        network=conventions.SERVER_LAN,
        v4=conventions.SERVER_LAN.v4[205],
        mac='02:00:5e:00:00:e5',
    )
    wifi = conventions.SiteDevice(
        network=conventions.SERVER_LAN,
        v4=conventions.SERVER_LAN.v4[206],
        mac='02:00:5e:00:00:e6',
    )
    roaming = conventions.hosts.RoamingHost(
        'laptop',
        home=(wired, wifi),
        overlay=conventions.overlay.EnrolledMember(
            name='Laptop',
            node_id='0000000005',
            address=IPv4Address('10.144.205.5'),
            role=conventions.overlay.Role.PERSONAL,
        ),
    )

    rendered = user_rules([RuleBlock('hosts', host_rewrites((roaming,), overlay_subnet=subnet))])[2:]

    assert rendered == (
        f'|laptop^$dnsrewrite=NOERROR;A;{wired.v4},client=~10.144.0.0/16',
        f'|laptop^$dnsrewrite=NOERROR;A;{wifi.v4},client=~10.144.0.0/16',
        '|laptop^$dnsrewrite=NOERROR;A;10.144.205.5,client=~10.144.0.0/16',
        '|laptop^$dnsrewrite=NOERROR;A;10.144.205.5,client=10.144.0.0/16',
        f'|laptop.h.ucw.phd^$dnsrewrite=NOERROR;A;{wired.v4},client=~10.144.0.0/16',
        f'|laptop.h.ucw.phd^$dnsrewrite=NOERROR;A;{wifi.v4},client=~10.144.0.0/16',
        '|laptop.h.ucw.phd^$dnsrewrite=NOERROR;A;10.144.205.5,client=~10.144.0.0/16',
        '|laptop.h.ucw.phd^$dnsrewrite=NOERROR;A;10.144.205.5,client=10.144.0.0/16',
    )


def test_an_uplink_host_answers_its_site_ipv4_unscoped_with_no_aaaa() -> None:
    """An `UplinkHost` emits unscoped IPv4-only rewrites bare and under `h.ucw.phd`, leaving `<label>.wan.ucw.phd` unrewritten."""
    subnet = IPv4Network('10.144.0.0/16')
    device = conventions.SiteDevice(
        network=conventions.CLUSTER_VLAN,
        v4=conventions.CLUSTER_VLAN.v4[207],
        mac='02:00:5e:00:00:f7',
    )
    uplink = conventions.hosts.UplinkHost('node', at=device)

    rendered = user_rules([RuleBlock('hosts', host_rewrites((uplink,), overlay_subnet=subnet))])[2:]

    assert rendered == (
        f'|node^$dnsrewrite=NOERROR;A;{device.v4}',
        f'|node.h.ucw.phd^$dnsrewrite=NOERROR;A;{device.v4}',
    )
    assert uplink.public_name not in _rewritten_domains(rendered)


#: An AdGuard `$dnsrewrite=` rule line, capturing the rewritten domain.
_DNSREWRITE_DOMAIN = re.compile(r'^\|(?P<domain>[^|^]+)\^\$dnsrewrite=')
#: A per-domain upstream line: the zone, and where its queries go.
_FORWARDED_UPSTREAM = re.compile(r'\[/(?P<zone>[^/]+)/\](?P<upstream>\S+)')


def _rewritten_domains(rules: Iterable[str]) -> set[str]:
    """Every domain answered locally by a rendered AdGuard `user_rules` list."""
    found: set[str] = set()
    for line in rules:
        matched = _DNSREWRITE_DOMAIN.match(line)
        if matched is not None:
            found.add(matched.group('domain'))
    return found


def _forwarded_local_zones(upstreams: Iterable[str]) -> set[str]:
    """Every zone AdGuard forwards to the site gateway rather than public resolvers."""
    gateway = str(conventions.CONTAINER_VLAN.require_gateway())
    return {
        matched['zone']
        for line in upstreams
        if (matched := _FORWARDED_UPSTREAM.fullmatch(line)) is not None and matched['upstream'] == gateway
    }


def _in_forwarded_zone(name: str, forwarded_zones: Iterable[str]) -> bool:
    return any(name == zone or name.endswith(f'.{zone}') for zone in forwarded_zones)


def _public_cname_collisions(
    public_blocks: Iterable[Block],
    zones: Iterable[str],
    rewritten: set[str],
    forwarded_zones: Iterable[str] = (),
) -> list[tuple[str, str]]:
    """Every `(source, target)` where a non-rewritten public `CNAME` chain visits a local AdGuard domain.

    Walks multi-hop `CNAME` chains with a per-source cycle guard so loops
    terminate. A `source` that AdGuard already rewrites directly is skipped
    because LAN resolvers answer it without following its public `CNAME`.
    Any intermediate or terminal target either listed in `rewritten` or equal
    to or under a zone in `forwarded_zones` is reported as a collision.
    """
    forwarded = tuple(forwarded_zones)
    cnames: dict[str, list[str]] = {}
    for zone in zones:
        for record in zone_records(zone, public_blocks):
            if record.type == 'CNAME' and isinstance(record.content, str):
                cnames.setdefault(record.fqdn(zone), []).append(record.content)

    collisions: list[tuple[str, str]] = []
    for source in sorted(cnames):
        if source in rewritten:
            continue
        seen = {source}
        frontier = list(cnames[source])
        while frontier:
            target = frontier.pop()
            if target in seen:
                continue
            seen.add(target)
            if target in rewritten or _in_forwarded_zone(target, forwarded):
                collisions.append((source, target))
            frontier.extend(cnames.get(target, ()))
    return sorted(collisions)


def _exposure_public_blocks(exposures: Iterable[Exposure]) -> tuple[Block, ...]:
    """The public `CNAME` blocks implied by `exposures`."""
    return tuple(
        Block((name.zone,), (cname(name.host, name.front.name, unproxied=name.unproxied),))
        for name in conventions.routes.public_names(exposures)
    )


def test_non_rewritten_public_cname_chains_target_no_adguard_rewritten_domain() -> None:
    """No non-rewritten public `CNAME` chain may target a domain AdGuard Home rewrites or forwards locally.

    Caching stub resolvers share one RRset cache across `CNAME` chains and
    direct lookups, so a non-split public chain reaching either a split-horizon
    AdGuard rewrite or a locally forwarded zone (such as `h.ucw.phd`)
    contaminates answers between the two paths. Every `UplinkHost` therefore
    publishes under `WAN_ZONE` (unrewritten and unforwarded) while retaining
    its LAN rewrite under `<label>` and `<label>.h.ucw.phd`.
    """
    from kluster.stacks import dns

    anchors = base.AnchorAddresses(cluster_v4='203.0.113.10', cluster_v6='2001:db8::10')
    public_blocks = (
        *base.blocks(anchors=anchors),
        *LEGACY,
        *_exposure_public_blocks(conventions.routes.EXPOSURES.values()),
    )
    configuration = dns.resolver_configuration()
    rewritten = _rewritten_domains(configuration['rules'])
    forwarded_zones = _forwarded_local_zones(configuration['dns']['upstream_dns'])

    # Non-vacuity: the production census publishes at least one non-rewritten route through `home.front`,
    # and AdGuard forwards `HOSTS_ZONE` to the site gateway.
    assert conventions.HOSTS_ZONE in forwarded_zones
    assert any(
        name.front == conventions.FRONT_HOME and f'{name.host}.{name.zone}' not in rewritten
        for name in conventions.routes.public_names(conventions.routes.EXPOSURES.values())
    )
    assert conventions.FRONT_HOME.name not in rewritten
    assert conventions.hosts.WORKER.public_name not in rewritten
    assert not _in_forwarded_zone(conventions.hosts.WORKER.public_name, forwarded_zones)
    assert conventions.hosts.WORKER.label in rewritten
    assert conventions.hosts.WORKER.name in rewritten
    assert _public_cname_collisions(public_blocks, conventions.ALL_ZONES, rewritten, forwarded_zones) == []

    # Under invented hosts, every `UplinkHost` stays out of AdGuard under `WAN_ZONE`
    # while keeping its bare and `HOSTS_ZONE` LAN rewrites.
    invented_rewritten = _rewritten_domains(
        user_rules(
            (RuleBlock('hosts', host_rewrites(invented_hosts.HOSTS, overlay_subnet=conventions.overlay.SUBNET)),)
        )
    )
    uplinks = [host for host in invented_hosts.HOSTS if isinstance(host, conventions.hosts.UplinkHost)]
    assert uplinks
    for host in uplinks:
        assert host.public_name not in invented_rewritten
        assert not _in_forwarded_zone(host.public_name, forwarded_zones)
        assert host.label in invented_rewritten
        assert host.name in invented_rewritten

    # Positive control: direct and multi-hop non-rewritten chains into rewritten hosts
    # or unlisted names under locally forwarded zones are caught, rewritten sources are
    # skipped, and cycles terminate cleanly.
    primary = conventions.ZONE_PRIMARY
    unlisted_local = f'unlisted.{conventions.HOSTS_ZONE}'
    assert unlisted_local not in rewritten
    synthetic_blocks = (
        Block(
            (primary,),
            (
                cname('direct-bad', conventions.hosts.HOMELAB.name, unproxied='synthetic test'),
                cname('mid-bad', conventions.hosts.WORKER.name, unproxied='synthetic test'),
                cname('app-bad', f'mid-bad.{primary}', unproxied='synthetic test'),
                cname('unlisted-bad', unlisted_local, unproxied='synthetic test'),
                cname('zone-apex-bad', conventions.HOSTS_ZONE, unproxied='synthetic test'),
                cname('rewritten-ok', conventions.hosts.WORKER.name, unproxied='synthetic test'),
                cname('loop-a', f'loop-b.{primary}', unproxied='synthetic test'),
                cname('loop-b', f'loop-a.{primary}', unproxied='synthetic test'),
            ),
        ),
    )
    control_rewritten = rewritten | {f'rewritten-ok.{primary}'}
    assert _public_cname_collisions(synthetic_blocks, (primary,), control_rewritten, forwarded_zones) == [
        (f'app-bad.{primary}', conventions.hosts.WORKER.name),
        (f'direct-bad.{primary}', conventions.hosts.HOMELAB.name),
        (f'mid-bad.{primary}', conventions.hosts.WORKER.name),
        (f'unlisted-bad.{primary}', unlisted_local),
        (f'zone-apex-bad.{primary}', conventions.HOSTS_ZONE),
    ]


def test_reserved_labels_render_nxdomain_and_refuse_any_other_rule_for_their_name() -> None:
    """Reserved labels render `NXDOMAIN` bare and under `h.ucw.phd`, and refuse a sibling or cross-block rewrite."""
    rendered = user_rules([RuleBlock('reserved', reserved_nxdomain(RESERVED_LABELS))])[2:]

    assert '|wpad^$dnsrewrite=NXDOMAIN' in rendered
    assert '|wpad.h.ucw.phd^$dnsrewrite=NXDOMAIN' in rendered

    with pytest.raises(ValueError, match=r'\bwpad\b'):
        _ = user_rules(
            [
                RuleBlock(
                    'mixed',
                    (
                        Nxdomain('wpad'),
                        Rewrite(
                            domain='wpad',
                            answer=IPv4Address('192.0.2.1'),
                            scope=ClientScope(IPv4Network('10.144.0.0/16')),
                        ),
                    ),
                )
            ]
        )

    with pytest.raises(ValueError, match=r'\bwpad\b.*reserved.*other'):
        _ = user_rules(
            [
                RuleBlock('reserved', (Nxdomain('wpad'),)),
                RuleBlock('other', (Rewrite(domain='wpad', answer=IPv4Address('192.0.2.1')),)),
            ]
        )


@pytest.mark.parametrize(
    'blocks',
    [
        (
            RuleBlock('hosts', (Rewrite(domain='homelab.h.ucw.phd', answer=IPv4Address('192.0.2.10')),)),
            RuleBlock('transitional', (Rewrite(domain='old.home.arpa', answer='homelab.h.ucw.phd'),)),
        ),
        (
            RuleBlock('transitional', (Rewrite(domain='old.home.arpa', answer='homelab.h.ucw.phd'),)),
            RuleBlock('hosts', (Rewrite(domain='homelab.h.ucw.phd', answer=IPv4Address('192.0.2.10')),)),
        ),
        (
            RuleBlock('reserved', (Nxdomain('wpad.h.ucw.phd'),)),
            RuleBlock('transitional', (Rewrite(domain='old.home.arpa', answer='wpad.h.ucw.phd'),)),
        ),
    ],
    ids=['rewrite-before-cname', 'rewrite-after-cname', 'nxdomain-target'],
)
def test_a_cname_targeting_a_name_another_rule_answers_is_refused(blocks: tuple[RuleBlock, ...]) -> None:
    """An instance resolves a CNAME's target upstream without re-applying user rules, so targeting any answered name is refused."""
    with pytest.raises(ValueError, match=r'\bold\.home\.arpa\b.*\b(homelab|wpad)\.h\.ucw\.phd\b'):
        _ = user_rules(blocks)


def test_host_aliases_answer_directly_as_their_target_host_not_by_cname() -> None:
    """Host aliases emit direct split answers for bare and `h.ucw.phd` names, never CNAMEs."""
    subnet = IPv4Network('10.144.0.0/16')
    rows = host_alias_rewrites(overlay_subnet=subnet)

    assert rows
    assert all(row.record_type != 'CNAME' for row in rows)
    by_domain: dict[str, list[Rewrite]] = {}
    for row in rows:
        by_domain.setdefault(row.domain, []).append(row)
    for label, target in HOST_ALIASES:
        assert isinstance(target, conventions.hosts.Host)
        assert target.overlay is not None
        for domain in (label, f'{label}.{conventions.HOSTS_ZONE}'):
            assert by_domain[domain] == [
                Rewrite(domain=domain, answer=target.at.v4, scope=ClientScope(subnet, negated=True)),
                Rewrite(domain=domain, answer=target.at.v6, scope=ClientScope(subnet, negated=True)),
                Rewrite(domain=domain, answer=target.overlay.address, scope=ClientScope(subnet)),
            ]


def test_transitional_rewrites_keep_retiring_names_split_for_hosts_vip_for_bare_and_cname_for_devices() -> None:
    """Retiring `home.arpa` names answer directly for declared hosts, at LAN VIP for unheld bare routes, at the proxy for bare legacy vhosts, and by CNAME for undeclared devices."""
    subnet = IPv4Network('10.144.0.0/16')
    exposures = [
        Exposure(routes=(Route('go', lan=BARE),)),
        Exposure(routes=(Held(Route('holdme', lan=BARE)),)),
    ]
    legacy = (
        conventions.gateway.LegacyVhost(
            label='tube',
            upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8096),
            bare_name=True,
        ),
        conventions.gateway.LegacyVhost(
            label='plain',
            upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8097),
        ),
    )

    rows = transitional_rewrites(exposures, legacy, PROXY, overlay_subnet=subnet)
    by_domain: dict[str, list[Rewrite]] = {}
    for row in rows:
        by_domain.setdefault(row.domain, []).append(row)

    # Declared-host old names answer directly (split or dual-A), never CNAME.
    assert by_domain['aetf-arch-homelab.home.arpa'] == [
        Rewrite(
            domain='aetf-arch-homelab.home.arpa',
            answer=conventions.hosts.HOMELAB.at.v4,
            scope=ClientScope(subnet, negated=True),
        ),
        Rewrite(
            domain='aetf-arch-homelab.home.arpa',
            answer=conventions.hosts.HOMELAB.at.v6,
            scope=ClientScope(subnet, negated=True),
        ),
        Rewrite(
            domain='aetf-arch-homelab.home.arpa',
            answer=conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address,
            scope=ClientScope(subnet),
        ),
    ]
    assert [str(row.answer) for row in by_domain['dmse.home.arpa']] == [
        str(address) for address in conventions.hosts.GATEWAY.addresses
    ]
    assert all(row.scope is None for row in by_domain['dmse.home.arpa'])
    assert by_domain['aetf-arch-xps.home.arpa'] == [
        *(
            Rewrite(
                domain='aetf-arch-xps.home.arpa',
                answer=device.v4,
                scope=ClientScope(subnet, negated=True),
            )
            for device in conventions.hosts.XPS.home
        ),
        Rewrite(
            domain='aetf-arch-xps.home.arpa',
            answer=conventions.hosts.XPS.overlay.address,
            scope=ClientScope(subnet, negated=True),
        ),
        Rewrite(
            domain='aetf-arch-xps.home.arpa',
            answer=conventions.hosts.XPS.overlay.address,
            scope=ClientScope(subnet),
        ),
    ]

    # Unheld bare route gets `<label>.home.arpa` at LAN VIP (both families); held does not.
    assert [str(row.answer) for row in by_domain['go.home.arpa']] == list(LAN_VIP)
    assert 'holdme.home.arpa' not in by_domain

    # Bare legacy vhost gets `<label>.home.arpa` at proxy; non-bare does not.
    assert by_domain['tube.home.arpa'] == [Rewrite(domain='tube.home.arpa', answer=PROXY.address)]
    assert 'plain.home.arpa' not in by_domain

    # Undeclared devices CNAME into `h.ucw.phd`.
    for entry in TRANSITIONAL_DEVICE_CNAMES:
        assert by_domain[entry.domain] == [entry]
        assert entry.record_type == 'CNAME'


# --------------------------------------------------------------------------
# The upstream list.


def test_the_upstream_list_carries_a_comment_above_each_group_as_the_instances_hold_it() -> None:
    """The hosts' zone's line, the reverse zones' lines and the public upstreams, each right under one comment.

    The instance keeps `#` lines in the list and reports them back, so a
    declaration without them would rewrite the list on the first apply and
    differ from the live one where the design names no difference. What the
    comments say is the instances' wording, which the drill compares; what is
    held here is where they sit.
    """
    upstreams = upstream_dns(forwarded_zones=('h.ucw.phd', '10.in-addr.arpa'), gateway=IPv4Address('192.0.2.1'))

    groups: list[list[str]] = []
    for line in upstreams:
        if line.startswith('# '):
            groups.append([])
        else:
            assert groups, f'{line!r} comes ahead of every comment'
            groups[-1].append(line)

    assert groups == [['[/h.ucw.phd/]192.0.2.1'], ['[/10.in-addr.arpa/]192.0.2.1'], list(UPSTREAMS)]
