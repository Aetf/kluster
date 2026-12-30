"""The dns program as a whole, declared against mocks.

What it catches is wiring rather than data: that every zone is declared with
its records, that the cluster's front carries the physical stack's addresses
rather than literals, and that each resolver is handed the one configuration the
censuses imply, through one resource per instance.

Every run here is under the parent backstop `kluster.main` installs before a
real run declares anything, so a resource the program leaves unparented fails
the run here rather than in `pulumi preview`. The exposure census is set by
each run rather than inherited: one run holds it empty and one holds a route and
an apex, because the rule list and the served apexes are functions of that state.
"""

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

import invented_hosts
import pulumi
import pytest
import pytest_asyncio
from committed_stack_files import StackFiles
from mock_monitor import Recorder, declaring, run_under_backstop

from kluster import conventions
from kluster.components.dns.base import overlay_label
from kluster.components.dns.resolver import ResolverConfiguration
from kluster.components.dns.rewrites import overlay_rewrites, user_rules
from kluster.providers import adguard
from kluster.providers.adguard import configuration

LB_ADDRESS = '203.0.113.10'
LB_ADDRESS_V6 = '2001:db8::10'
#: The machine-plane names `ZONE_SHORT` holds beside its web origin: declared hosts and the overlay host block.
SHORT_ZONE_NAMES = {
    *(host.public_name for host in invented_hosts.HOSTS),
    *(f'{overlay_label(entry.name)}.{conventions.OVERLAY_ZONE}' for entry in conventions.overlay.ROSTER),
}
API_TOKEN = 'a-zones-token'

ZONE = 'cloudflare:index/zone:Zone'
DNSSEC = 'cloudflare:index/zoneDnssec:ZoneDnssec'
RECORD = 'cloudflare:index/dnsRecord:DnsRecord'
CLOUDFLARE_PROVIDER = 'pulumi:providers:cloudflare'
RESOLVER_CONFIGURATION = ResolverConfiguration.__pulumi_type__

#: The provider every zone is declared through, by its logical name.
ZONES_PROVIDER = f'{conventions.CLUSTER_NAME}-cloudflare'


def _dynamic_type(cls: type[Any]) -> str:
    """The type a dynamic resource is declared under; the SDK keeps the stated half on this attribute and nowhere public."""
    return f'pulumi-python:{cls._resource_type_name}'


#: The resource one instance is configured through.
CONFIGURATION = _dynamic_type(adguard.AdGuardConfiguration)

#: A rewrite as the rule list renders one: its name, record type, answer, and optional client scope.
REWRITE_RULE = re.compile(
    r'\|(?P<name>[^|^]+)\^\$dnsrewrite=NOERROR;(?P<type>[A-Z]+);(?P<answer>[^,\s]+)(?:,client=(?P<client>~?\S+))?'
)
#: An NXDOMAIN rule as the rule list renders one.
NXDOMAIN_RULE = re.compile(r'\|(?P<name>[^|^]+)\^\$dnsrewrite=NXDOMAIN')
#: A blocking rule, and the client it names.
CLIENT_RULE = re.compile(r'\|\|[^^]+\^\$client=(?P<client>\S+)')
#: A per-domain upstream line: the zone, and where its queries go.
FORWARDED = re.compile(r'\[/(?P<zone>[^/]+)/\](?P<upstream>\S+)')

#: The routed run's route: a name answered on both sides, published in the
#: primary zone alone.
ROUTE = conventions.routes.Route(host='photos', internet=conventions.routes.PROXIED, lan=conventions.routes.REWRITE)
#: The routed run's apex, in one zone that is neither a website's nor parked.
APEX = conventions.routes.Apex(('jiahui.love',))
EXPOSURES = {
    'photos': conventions.routes.Exposure(routes=(ROUTE,)),
    'site': conventions.routes.Exposure(routes=(APEX,)),
}


class AppliedPhysical(Recorder):
    """A `physical` that has run: its stack reference hands out the cluster front's addresses."""

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'pulumi:pulumi:StackReference':
            outputs = conventions.PHYSICAL_OUTPUTS
            return {
                'outputs': {
                    outputs.cluster_endpoint: LB_ADDRESS,
                    outputs.cluster_endpoint_v6: LB_ADDRESS_V6,
                }
            }
        return {}


async def declare_program(exposures: dict[str, conventions.routes.Exposure]) -> AppliedPhysical:
    """The whole program, declared once against `exposures` and under the backstop."""
    from kluster.stacks import dns

    pulumi.runtime.set_all_config({f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': API_TOKEN})
    monitor = await run_under_backstop(AppliedPhysical(), stack='dns')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.routes, 'EXPOSURES', exposures)
        async with declaring():
            with invented_hosts.standing_in():
                await dns.main()
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def stack() -> AppliedPhysical:
    """The program with a census that implies no rewrite."""
    return await declare_program({})


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def routed() -> AppliedPhysical:
    """The program with a census of two rows, `ROUTE` and `APEX`."""
    return await declare_program(EXPOSURES)


def records_of(stack: AppliedPhysical, zone: str) -> dict[str, dict[str, Any]]:
    """Every record the program declared in one zone, by logical name."""
    return {name: inputs for name, inputs in stack.by_name(RECORD).items() if name.startswith(f'{zone}-')}


def test_every_zone_is_declared_once(stack: AppliedPhysical) -> None:
    """Once each, counted rather than gathered into a set.

    A second declaration of one zone is a real failure mode -- two `ManagedZone`
    components for one name -- and it is invisible to every record keyed by the
    logical name, the second declaration merely overwriting the first. Only the
    declarations themselves carry it.
    """
    assert Counter(declaration.name for declaration in stack.of_type(ZONE)) == dict.fromkeys(conventions.ALL_ZONES, 1)
    account = conventions.CLOUDFLARE_ACCOUNT.account_id
    assert all(inputs['account'] == {'id': account} for inputs in stack.by_name(ZONE).values())


def test_every_zone_is_protected(stack: AppliedPhysical) -> None:
    """The zone is the registrar-facing object, so a destroy must not reach it.

    Deleting a zone takes the delegation with it and every record below; a
    replace is a delete. Read off the registration request, where the option
    is, and under the zone's own type: the component that holds it carries
    the same name and no such option.
    """
    for zone in conventions.ALL_ZONES:
        assert stack.options_of(zone, ZONE).protect is True, zone


def test_every_zone_is_signed(stack: AppliedPhysical) -> None:
    # DNSSEC is per-zone and free; a zone that quietly lacks it is the zone
    # nobody notices.
    signed = stack.by_name(DNSSEC)

    assert set(signed) == {f'{zone}-dnssec' for zone in conventions.ALL_ZONES}
    assert all(inputs['status'] == 'active' for inputs in signed.values())


def test_records_are_declared_by_their_fully_qualified_name(stack: AppliedPhysical) -> None:
    # Cloudflare's API takes the full name; a relative one silently becomes
    # `label.zone.zone`.
    for zone in conventions.ALL_ZONES:
        for inputs in records_of(stack, zone).values():
            assert inputs['name'] == zone or inputs['name'].endswith(f'.{zone}'), zone


def test_the_front_answers_with_both_of_the_balancers_addresses_past_the_proxy(stack: AppliedPhysical) -> None:
    """The name carries the balancer's addresses, machine facts `physical` publishes, in both families.

    An A-only name would publish an IPv4-only front door: an app record is a
    CNAME to it, so the families it carries are the families the
    application is reachable on. Proxied, it would hand out the edge's
    addresses, and take a name published direct through the proxy with it.
    """
    answers = {
        (record['type'], record['content'], record['proxied'], record['ttl'])
        for record in records_of(stack, conventions.ZONE_PRIMARY).values()
        if record['name'] == conventions.FRONT_CLUSTER.name
    }

    assert answers == {
        ('A', LB_ADDRESS, False, conventions.ANCHOR_TTL),
        ('AAAA', LB_ADDRESS_V6, False, conventions.ANCHOR_TTL),
    }


def test_both_fronts_live_only_in_the_primary_zone(stack: AppliedPhysical) -> None:
    # Every application record in every zone is a CNAME to a front in the
    # primary zone, so an address that moves changes none of them. Names are
    # fully qualified, so this asks about the name a copy would have.
    for zone in conventions.ALL_ZONES:
        if zone == conventions.ZONE_PRIMARY:
            continue
        declared_names = {record['name'] for record in records_of(stack, zone).values()}
        for front in (conventions.FRONT_CLUSTER, conventions.FRONT_HOME):
            assert f'{front.label}.{zone}' not in declared_names, (zone, front.label)


def test_the_homes_front_declares_a_direct_cname_to_the_worker_host(
    stack: AppliedPhysical,
) -> None:
    """`home.front` in `ZONE_PRIMARY` declares a direct `CNAME` to `worker.wan.ucw.phd` and no `A`, `AAAA`, or `CAA`."""
    declared = [
        (zone, record)
        for zone in conventions.ALL_ZONES
        for record in records_of(stack, zone).values()
        if record['name'] == conventions.FRONT_HOME.name
    ]

    assert [
        (zone, record['type'], record['content'], record['proxied'], record['ttl']) for zone, record in declared
    ] == [
        (
            conventions.ZONE_PRIMARY,
            'CNAME',
            conventions.hosts.WORKER.public_name,
            False,
            conventions.ANCHOR_TTL,
        ),
    ]


def test_ddns_hosts_declare_only_caa_while_other_declared_hosts_publish_their_overlay_a(
    stack: AppliedPhysical,
) -> None:
    """Each DDNS-backed host publishes only `CAA` `issue ";"` (`kluster-ddns` owns `A`/`AAAA`); every other declared host on the overlay publishes its overlay `A` direct, and one that is no member publishes nothing."""
    assert invented_hosts.DDNS_HOSTS
    assert invented_hosts.OVERLAY_ONLY_HOSTS
    names = {host.public_name for host in invented_hosts.HOSTS}
    all_records = [record for zone in conventions.ALL_ZONES for record in records_of(stack, zone).values()]
    declared = [record for record in all_records if record['name'] in names]

    caa_declared = {
        (record['name'], record['type'], tuple(sorted(record['data'].items())))
        for record in declared
        if record['type'] == 'CAA'
    }
    other_declared = {
        (record['name'], record['type'], record['content'], record['proxied'], record['ttl'])
        for record in declared
        if record['type'] != 'CAA'
    }

    assert caa_declared == {
        (host.public_name, 'CAA', (('flags', 0), ('tag', 'issue'), ('value', ';')))
        for host in invented_hosts.DDNS_HOSTS
    }
    assert other_declared == {
        (host.public_name, 'A', address, False, conventions.ANCHOR_TTL)
        for host, address in invented_hosts.OVERLAY_ONLY_HOSTS
    }
    uplink_home_names = {host.name for host in invented_hosts.HOSTS if isinstance(host, conventions.hosts.UplinkHost)}
    assert uplink_home_names
    assert uplink_home_names.isdisjoint(record['name'] for record in all_records)


def test_an_apex_is_addressed_at_the_balancer_exactly_where_an_apex_row_names_its_zone(routed: AppliedPhysical) -> None:
    """The row is what declares the apex's records: both of the balancer's families in its zones, and no address elsewhere.

    A route attaches at the apex listener of its zone, behind the balancer,
    and a request reaches it only where the apex carries the balancer's
    addresses. A parked zone's apex is the legacy VPS's and is no row's.
    """
    for zone in conventions.ALL_ZONES:
        if zone in conventions.PARKED_ZONES:
            continue
        addresses = {
            (record['type'], record['content'], record['proxied'])
            for record in records_of(routed, zone).values()
            if record['name'] == zone and record['type'] in ('A', 'AAAA')
        }
        balancer = {('A', LB_ADDRESS, True), ('AAAA', LB_ADDRESS_V6, True)}

        assert addresses == (balancer if zone in APEX.zones else set()), zone


def test_the_overlay_block_is_the_roster_and_reaches_across_no_reference(stack: AppliedPhysical) -> None:
    """Names and addresses alike come from the roster, which is code.

    The cluster front's addresses are the only `physical` outputs this stack
    reads. A member is a name and an address in the same entry, so this
    whole block is known while previewing, and a `physical` that has never run
    costs it nothing.
    """
    prefix, suffix = f'{conventions.ZONE_SHORT}-', f'.{conventions.OVERLAY_LABEL}-a'
    published = {
        name.removeprefix(prefix).removesuffix(suffix): record['content']
        for name, record in records_of(stack, conventions.ZONE_SHORT).items()
        if name.endswith(suffix)
    }

    assert published == {overlay_label(entry.name): str(entry.address) for entry in conventions.overlay.ROSTER}


def test_the_overlay_block_is_declared_in_the_short_zone_alone(stack: AppliedPhysical) -> None:
    """Private addresses in public DNS are published once, in `ZONE_SHORT`, not once per zone."""
    for zone in conventions.ALL_ZONES:
        names = {record['name'] for record in records_of(stack, zone).values()}
        expected = {
            f'{overlay_label(entry.name)}.{conventions.OVERLAY_LABEL}.{zone}' for entry in conventions.overlay.ROSTER
        }

        assert (expected <= names) is (zone == conventions.ZONE_SHORT), zone
        assert (expected & names == set()) is (zone != conventions.ZONE_SHORT), zone


def test_a_parked_zone_is_declared_with_its_web_origin_and_its_caa(stack: AppliedPhysical) -> None:
    """The whole of what the program declares in a parked zone, by record type, `ZONE_SHORT`'s machine names apart.

    A parked zone's apex and `www` are addressed at the legacy VPS and
    answered by that machine's catch-all, and its CAA authorizes the
    certificate the edge mints for a zone it hosts. Read as a set of types,
    this is the shape that says no application name is declared there. In
    `ZONE_SHORT`, the declared hosts (`CAA` for DDNS-backed hosts, overlay `A`
    for the rest) and the `*.zt.ucw.phd` overlay host block are excluded.
    """
    for zone in conventions.PARKED_ZONES:
        declared = [inputs for inputs in records_of(stack, zone).values() if inputs['name'] not in SHORT_ZONE_NAMES]
        by_type = {inputs['type'] for inputs in declared}

        assert by_type == {'A', 'CNAME', 'CAA'}, zone
        assert {inputs['name'] for inputs in declared if inputs['type'] != 'CAA'} == {zone, f'www.{zone}'}, zone


def test_structured_records_travel_as_data_not_content(stack: AppliedPhysical) -> None:
    # SRV and CAA are the two types Cloudflare refuses as a content string.
    structured = [inputs for inputs in stack.by_name(RECORD).values() if inputs['type'] in ('SRV', 'CAA')]

    assert structured
    for inputs in structured:
        assert inputs.get('content') is None
        assert inputs['data']


def test_no_record_still_points_at_the_retired_host(stack: AppliedPhysical) -> None:
    """The import census dropped Abacus and everything that named it.

    Its address surviving anywhere would mean a record was ported by hand.
    """
    contents = {str(inputs.get('content')) for inputs in stack.by_name(RECORD).values()}

    assert not any('141.212.111.192' in content for content in contents)


def resource(stack: AppliedPhysical, resolver: conventions.gateway.BridgedService) -> dict[str, Any]:
    """What one instance's resource was declared with."""
    return stack.inputs_of(f'{resolver.name}-configuration', CONFIGURATION)


def answers(rules: Sequence[str]) -> dict[str, set[tuple[str, str]]]:
    """Every name a rule list answers, with its rewrite record types/answers or `NXDOMAIN`."""
    found: dict[str, set[tuple[str, str]]] = {}
    for rule in rules:
        if match := REWRITE_RULE.fullmatch(rule):
            found.setdefault(match['name'], set()).add((match['type'], match['answer']))
        elif match := NXDOMAIN_RULE.fullmatch(rule):
            found.setdefault(match['name'], set()).add(('NXDOMAIN', ''))
    return found


def test_one_resolver_configuration_per_resolver_with_one_resource_under_it(stack: AppliedPhysical) -> None:
    """One component per instance, named after it, and exactly one resource under each, so no endpoint has two writers.

    Counted rather than gathered by name, so a second resource for one
    instance fails here instead of collapsing into the first.
    """
    assert stack.names(RESOLVER_CONFIGURATION) == {resolver.name for resolver in conventions.gateway.RESOLVERS}
    declared = Counter(declaration.inputs['instance'] for declaration in stack.of_type(CONFIGURATION))
    assert declared == {resolver.name: 1 for resolver in conventions.gateway.RESOLVERS}
    for resolver in conventions.gateway.RESOLVERS:
        parent = stack.options_of(f'{resolver.name}-configuration', CONFIGURATION).parent
        assert parent.endswith(f'{RESOLVER_CONFIGURATION}::{resolver.name}'), parent


def test_both_instances_are_handed_one_configuration(stack: AppliedPhysical) -> None:
    """alice and bob differ in no setting, so whatever one instance is declared with, the other is too.

    Compared with only what names the instance taken out, so a rule list, a
    client or a setting handed to one instance alone fails here.
    """
    where = {'instance', 'endpoint', 'setup_endpoint'}
    alice, bob = conventions.gateway.RESOLVERS
    declared = [
        {key: value for key, value in resource(stack, resolver).items() if key not in where}
        for resolver in (alice, bob)
    ]
    assert declared[0] == declared[1]


def test_the_resolvers_are_configured_one_after_another_in_census_order(stack: AppliedPhysical) -> None:
    """No two resolvers restart their DNS listeners at once, on the first create or on any later update.

    Any converge may write the DNS server's settings, which restarts the
    instance's listener, so each instance's resource waits for the resource
    of the instance before it in `RESOLVERS`, and for no other instance's.
    """
    resolvers = conventions.gateway.RESOLVERS
    assert len(resolvers) > 1, 'one resolver orders nothing; the census is what changed'
    names = {f'{resolver.name}-configuration' for resolver in resolvers}

    for index, resolver in enumerate(resolvers):
        depends = stack.depends_on(f'{resolver.name}-configuration', CONFIGURATION)
        foreign = {name for urn in depends if (name := urn.rpartition('::')[2]) in names}
        expected: set[str] = {f'{resolvers[index - 1].name}-configuration'} if index else set()
        assert foreign == expected, (resolver.name, depends)


def test_each_resource_names_its_instance_and_where_this_run_reaches_it(stack: AppliedPhysical) -> None:
    """The census name identifies the resource; the two addresses are the census entry's, derived the one way."""
    for resolver in conventions.gateway.RESOLVERS:
        inputs = resource(stack, resolver)
        assert inputs['instance'] == resolver.name
        assert inputs['endpoint'] == conventions.gateway.resolver_api_url(resolver)
        assert inputs['setup_endpoint'] == conventions.gateway.resolver_setup_url(resolver)


def test_the_setup_listens_where_the_stack_dials(stack: AppliedPhysical) -> None:
    """`listen.web.port` is the API endpoint's port, or the configured instance answers nowhere the stack asks."""
    for resolver in conventions.gateway.RESOLVERS:
        listen = resource(stack, resolver)['listen']
        assert listen['web']['port'] == urlsplit(conventions.gateway.resolver_api_url(resolver)).port
        assert listen['web']['port'] != listen['dns']['port']


def test_a_resource_is_named_after_the_instance_and_never_after_its_address(stack: AppliedPhysical) -> None:
    """A logical name is half of the URN state is keyed by (style/pulumi.md).

    Naming a resource after the address it is written at would make moving an
    instance a delete and a create of everything on it. Neither the address
    nor any label spelled out of it appears -- an address with its dots
    swapped for hyphens is still an address.
    """
    for resolver in conventions.gateway.RESOLVERS:
        address = str(resolver.address)
        for name in stack.names(CONFIGURATION):
            assert address not in name
            assert '-'.join(address.split('.')) not in name


def test_no_resource_declares_a_credential_or_a_stamp(stack: AppliedPhysical) -> None:
    """What the program declares, and no more.

    The login is the provider's, read in `configure`; the two stamps are added
    by `check` in the plugin's process. A resource that carried either would
    put it in state on both instances. So a resource declares where its
    instance is, the sections a converge writes and the provider the SDK
    pickles, and nothing under any other name.
    """
    where = {configuration.INSTANCE, configuration.ENDPOINT, configuration.SETUP_ENDPOINT, configuration.LISTEN}
    for resolver in conventions.gateway.RESOLVERS:
        inputs = resource(stack, resolver)
        assert set(inputs) - where - {'__provider'} == set(configuration.PROPERTIES)


def test_the_rule_list_is_rendered_from_the_censuses(stack: AppliedPhysical) -> None:
    """The overlay members, the gateway's own names and the legacy names answer on both instances.

    Stated from the censuses rather than from the derivations, so a run that
    hands a derivation the wrong census, or drops a block, fails here.
    """
    proxy = str(conventions.gateway.CADDY.address)
    for resolver in conventions.gateway.RESOLVERS:
        answered = answers(resource(stack, resolver)['rules'])
        for entry in conventions.overlay.ROSTER:
            name = f'{overlay_label(entry.name)}.{conventions.OVERLAY_ZONE}'
            assert answered[name] == {('A', str(entry.address))}, name
        for name in (
            conventions.gateway.VHOST_CONTROLLER,
            *(each.vhost for each in conventions.gateway.RESOLVERS if each.vhost),
            *(row.host for row in conventions.gateway.LEGACY_VHOSTS),
        ):
            assert answered[name] == {('A', proxy)}, name


def test_a_route_in_the_census_is_answered_on_every_resolver(routed: AppliedPhysical) -> None:
    """The wiring from the exposure census to the rule list, held on a census of one route.

    What a row implies is `rewrites`' subject (`test_dns_rewrites.py`); what
    is asserted here is that the program hands that derivation the census
    rather than anything else, and hands every instance the result beside the
    rest of the list. The name and the answers are stated independently of the
    derivation, so a run that derives nothing from the census fails here.
    """
    name = f'{ROUTE.host}.{conventions.ZONE_PRIMARY}'
    vip = conventions.LAN_POOL.default_vip
    for resolver in conventions.gateway.RESOLVERS:
        answered = answers(resource(routed, resolver)['rules'])
        assert answered[name] == {('A', str(vip.v4)), ('AAAA', str(vip.v6))}


def test_the_overlay_rows_reach_both_instances_while_no_app_declares_a_route(stack: AppliedPhysical) -> None:
    """The roster's rewrites owe nothing to the exposure census, and reach both instances.

    The census is empty in this run because the run sets it so. Grouped by the
    instance a list is declared for, so an instance handed none of them, or a
    different set, fails here rather than disappearing into a union of both.
    """
    overlay = {(entry.domain, 'A', str(entry.answer)) for entry in overlay_rewrites(conventions.overlay.ROSTER)}
    for resolver in conventions.gateway.RESOLVERS:
        answered = answers(resource(stack, resolver)['rules'])
        declared = {
            (name, typ, answer)
            for name, given in answered.items()
            if name.endswith(f'.{conventions.OVERLAY_ZONE}')
            for typ, answer in given
        }
        assert declared == overlay, resolver.name


def test_no_cname_target_is_a_name_a_rule_answers(stack: AppliedPhysical) -> None:
    """An instance resolves a CNAME's target upstream without applying its own rules to it again.

    A target that some rule answers (whether a rewrite or an `NXDOMAIN`) would
    therefore resolve to the public or the gateway resolver's answer for that
    name, not to the rule's, and the alias would point somewhere other than
    where the list says. Checked against both the mocked stack and the
    real-census rule list from `resolver_configuration()`, so real declared
    hosts, bare routes, and reserved labels are all verified.
    """
    from kluster.stacks import dns

    for rules in (
        resource(stack, conventions.gateway.ADGUARD_ALICE)['rules'],
        dns.resolver_configuration()['rules'],
    ):
        answered = answers(rules)
        targets = {answer for given in answered.values() for typ, answer in given if typ == 'CNAME'}
        assert targets, 'the list declares no alias; the pattern is what broke'
        assert sorted(targets & set(answered)) == []


def test_every_cname_target_is_under_a_zone_forwarded_to_the_gateway(stack: AppliedPhysical) -> None:
    """The target is resolved upstream, and only the gateway's resolver answers the hosts' zone.

    Read from what the DNS server is declared with, so a forwarded zone dropped
    from the settings fails here and not when a client asks for a transitional
    name.
    """
    gateway = str(conventions.CONTAINER_VLAN.require_gateway())
    for resolver in conventions.gateway.RESOLVERS:
        answered = answers(resource(stack, resolver)['rules'])
        upstreams = resource(stack, resolver)['dns']['upstream_dns']
        forwarded = {
            match['zone'] for line in upstreams if (match := FORWARDED.fullmatch(line)) and match['upstream'] == gateway
        }
        targets = {answer for given in answered.values() for typ, answer in given if typ == 'CNAME'}
        assert targets
        for target in targets:
            assert any(target.endswith(f'.{zone}') for zone in forwarded), (target, forwarded)


def test_each_instance_asks_the_gateway_about_every_site_networks_pointers(stack: AppliedPhysical) -> None:
    """No public resolver answers the pointer of a site address; the gateway numbers the networks and answers them.

    So some zone the instance forwards to the gateway holds each network's own
    pointer. A private address's pointer also takes a path of its own inside
    the instance, which asks only the resolvers named for private addresses and
    only while it is allowed to, so the gateway is named there and the
    permission given. Everything else goes to more than one public resolver,
    so the LAN's name service does not stop with any one of them.
    """
    gateway = str(conventions.CONTAINER_VLAN.require_gateway())
    for resolver in conventions.gateway.RESOLVERS:
        dns = resource(stack, resolver)['dns']
        upstreams = dns['upstream_dns']
        forwarded = {match['zone']: match['upstream'] for line in upstreams if (match := FORWARDED.fullmatch(line))}
        for network in conventions.SITE_NETWORKS:
            pointer = network.v4.network_address.reverse_pointer
            zones = [zone for zone in forwarded if pointer.endswith(f'.{zone}')]
            assert zones, (resolver.name, network.name)
            assert all(forwarded[zone] == gateway for zone in zones), (resolver.name, network.name)
        assert dns['local_ptr_upstreams'] == [gateway], resolver.name
        assert dns['use_private_ptr_resolvers'] is True, resolver.name
        public = [line for line in upstreams if not line.startswith(('[', '#'))]
        assert len(public) > 1, resolver.name


def test_the_client_set_holds_every_client_a_blocklist_rule_names(stack: AppliedPhysical) -> None:
    """A `$client=` rule naming a client the instance lacks matches nothing, silently.

    Read off the two declarations rather than off the row they are both drawn
    from, so a client set built from a separate list fails here.
    """
    for resolver in conventions.gateway.RESOLVERS:
        named = {
            match['client'] for rule in resource(stack, resolver)['rules'] if (match := CLIENT_RULE.fullmatch(rule))
        }
        held = {client['name'] for client in resource(stack, resolver)['clients']}
        assert named, 'the list declares no blocking rule; the pattern is what broke'
        assert named <= held, (named, held)


def test_the_rule_list_renders_what_the_derivation_renders(stack: AppliedPhysical) -> None:
    """The list a resource carries is the rendering whole, header first, and no line typed beside it."""
    rules = resource(stack, conventions.gateway.ADGUARD_ALICE)['rules']

    assert rules[0] == user_rules(())[0]
    assert all(
        rule.startswith('! ')
        or REWRITE_RULE.fullmatch(rule)
        or NXDOMAIN_RULE.fullmatch(rule)
        or CLIENT_RULE.fullmatch(rule)
        for rule in rules
    )


def test_the_rule_list_wires_declared_hosts_split_answers_wpad_and_transitional_names(stack: AppliedPhysical) -> None:
    """Declared hosts, `nas`, `wpad` NXDOMAIN, and transitional rows all reach every resolver."""
    subnet = str(conventions.overlay.SUBNET)
    for resolver in conventions.gateway.RESOLVERS:
        rules = resource(stack, resolver)['rules']
        assert '|wpad^$dnsrewrite=NXDOMAIN' in rules, resolver.name
        assert f'|wpad.{conventions.HOSTS_ZONE}^$dnsrewrite=NXDOMAIN' in rules, resolver.name
        for host in invented_hosts.HOSTS:
            for name in (host.label, host.name):
                if isinstance(host, conventions.hosts.Host):
                    matching = [rule for rule in rules if rule.startswith(f'|{name}^$dnsrewrite=')]
                    if host.overlay is None:
                        assert matching == [
                            f'|{name}^$dnsrewrite=NOERROR;A;{host.at.v4}',
                            f'|{name}^$dnsrewrite=NOERROR;AAAA;{host.at.v6}',
                        ]
                    else:
                        assert matching == [
                            f'|{name}^$dnsrewrite=NOERROR;A;{host.at.v4},client=~{subnet}',
                            f'|{name}^$dnsrewrite=NOERROR;AAAA;{host.at.v6},client=~{subnet}',
                            f'|{name}^$dnsrewrite=NOERROR;A;{host.overlay.address},client={subnet}',
                        ]
                elif isinstance(host, conventions.hosts.RoamingHost):
                    matching = [rule for rule in rules if rule.startswith(f'|{name}^$dnsrewrite=')]
                    assert matching == [
                        *(f'|{name}^$dnsrewrite=NOERROR;A;{device.v4},client=~{subnet}' for device in host.home),
                        f'|{name}^$dnsrewrite=NOERROR;A;{host.overlay.address},client=~{subnet}',
                        f'|{name}^$dnsrewrite=NOERROR;A;{host.overlay.address},client={subnet}',
                    ]
                elif isinstance(host, conventions.hosts.UplinkHost):
                    matching = [rule for rule in rules if rule.startswith(f'|{name}^$dnsrewrite=')]
                    assert matching == [f'|{name}^$dnsrewrite=NOERROR;A;{host.at.v4}']
                    assert not any(rule.startswith(f'|{host.public_name}^') for rule in rules)
                else:
                    matching = [rule for rule in rules if rule.startswith(f'|{name}^$dnsrewrite=')]
                    assert matching == [f'|{name}^$dnsrewrite=NOERROR;A;{addr}' for addr in host.addresses]
        # `nas` and transitional declared-host rows answer directly, not as CNAMEs.
        homelab = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB)
        for name in ('nas', f'nas.{conventions.HOSTS_ZONE}', 'aetf-arch-homelab.home.arpa', 'nas.home.arpa'):
            assert f'|{name}^$dnsrewrite=NOERROR;A;{conventions.hosts.HOMELAB.at.v4},client=~{subnet}' in rules
            assert f'|{name}^$dnsrewrite=NOERROR;A;{homelab.address},client={subnet}' in rules
        assert [rule for rule in rules if rule.startswith('|dmse.home.arpa^$dnsrewrite=')] == [
            f'|dmse.home.arpa^$dnsrewrite=NOERROR;A;{addr}' for addr in conventions.hosts.GATEWAY.addresses
        ]
        assert [rule for rule in rules if rule.startswith('|aetf-arch-xps.home.arpa^$dnsrewrite=')] == [
            *(
                f'|aetf-arch-xps.home.arpa^$dnsrewrite=NOERROR;A;{device.v4},client=~{subnet}'
                for device in conventions.hosts.XPS.home
            ),
            f'|aetf-arch-xps.home.arpa^$dnsrewrite=NOERROR;A;{conventions.hosts.XPS.overlay.address},client=~{subnet}',
            f'|aetf-arch-xps.home.arpa^$dnsrewrite=NOERROR;A;{conventions.hosts.XPS.overlay.address},client={subnet}',
        ]


def test_every_zone_and_record_is_signed_by_one_explicit_provider(stack: AppliedPhysical) -> None:
    """The zones token is one credential over a set of zones, so one provider.

    A provider built inside a zone component would be reached into by the
    other zones, which is the test rfc-002 §8.1 gives for what a stack program
    owns. Every record and every DNSSEC state below inherits it through its
    zone, and none of them names it.
    """
    signed = [d for d in stack.declared if d.typ.startswith('cloudflare:index/')]

    assert signed, 'the program declared no Cloudflare resources at all'
    for declaration in signed:
        assert ZONES_PROVIDER in declaration.provider, f'{declaration.name} is not signed by the zones provider'


def test_the_zones_token_is_read_where_that_provider_is_built(stack: AppliedPhysical) -> None:
    """The credential and the provider it opens are one thing, at one line.

    The key is this project's rather than the provider package's. A
    `cloudflare:` entry in a committed stack file is indistinguishable from the
    ambient configuration this repository has removed everywhere else, and an
    unqualified key cannot be mistaken for one.
    """
    built = stack.inputs_of(ZONES_PROVIDER, CLOUDFLARE_PROVIDER)
    assert built['apiToken']['value'] == API_TOKEN
    assert ':' not in conventions.CLOUDFLARE_API_TOKEN


def test_the_account_the_zones_are_declared_against_is_not_configuration(committed_stack_files: StackFiles) -> None:
    """A fact with one home is not copied into a second.

    The account names the account rather than opening it, so it is code beside
    the tenancy OCID and the B2 region, and it is not among the committed
    stack's configuration keys.
    """
    from kluster.scripts.credentials import derived

    committed = committed_stack_files.text(derived.ZONES_STACK)
    assert 'cloudflareAccountId' not in committed


def test_default_providers_stay_disabled_for_the_package_this_key_left(committed_stack_files: StackFiles) -> None:
    """The list names `cloudflare` and never becomes `*`.

    Naming the package is what makes an explicit provider the only Cloudflare
    provider there is, which is half of why the token no longer sits in that
    package's namespace. It cannot widen to everything: the resolvers'
    configuration is declared through the `pulumi-python` default provider
    (rfc-002 §8.1), and disabling that one would leave it undeclarable.
    """
    from kluster.scripts.credentials import derived

    config = committed_stack_files.config(derived.ZONES_STACK)

    assert config['pulumi:disable-default-providers'] == ['cloudflare']
