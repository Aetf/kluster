"""The census as data: what it carries, what it dropped, what stays unique.

These assertions are about the declaration, not about Pulumi, so they need no
runtime — which is the point of keeping records as plain data. The exception
is the case that holds a field the declaration alone carries to what the zone
component declares, which only a run can show. The unit under test is the
block: records that appear together, in every zone of one set, and the
per-zone view derived from them.
"""

import ipaddress
import re
import sys
from collections import Counter
from collections.abc import Iterable
from typing import Any

import invented_hosts
import process_sessions
import pytest
from mock_monitor import Recorder, declaring, run_under_backstop

from kluster import conventions
from kluster.components.dns import base
from kluster.components.dns.base import (
    CLOUDFLARE_ISSUERS,
    CLUSTER_ISSUERS,
    MAIL_ZONES,
    WORKSPACE_MAIL,
    ZONE_ISSUERS,
    overlay_label,
    overlay_records,
)
from kluster.components.dns.legacy import ANCHOR_ARCHVPS, LEGACY
from kluster.components.dns.record import Block, Record, a, aaaa, caa, cname, mx, txt, zone_records
from kluster.components.dns.zone import ManagedZone
from kluster.conventions import routes

RECORD = 'cloudflare:index/dnsRecord:DnsRecord'

#: Addresses that stand in for the `physical` stack's, so the cluster front's
#: and served apexes' blocks are part of what the census assertions see.
ANCHORS = base.AnchorAddresses(
    cluster_v4='203.0.113.10',
    cluster_v6='2001:db8::10',
)

#: The machine-plane names `ZONE_SHORT` holds beside its web origin: declared hosts and the overlay host block.
SHORT_ZONE_NAMES = {
    *(host.public_name for host in invented_hosts.HOSTS),
    *(record.fqdn(conventions.ZONE_SHORT) for record in overlay_records()),
}


def _blocks() -> tuple[Block, ...]:
    """Everything the program declares from, in the order it composes it."""
    return (*base.blocks(anchors=ANCHORS, hosts=invented_hosts.HOSTS), *LEGACY)


def _records(zone: str) -> tuple[Record, ...]:
    return zone_records(zone, _blocks())


def _keys(zone: str) -> set[str]:
    return {record.resource_key for record in _records(zone)}


def _labels(zone: str) -> set[str]:
    return {record.label for record in _records(zone)}


def _vps_aliases(blocks: Iterable[Block]) -> list[Record]:
    """Every CNAME to the legacy VPS's anchor.

    Among this stack's records that is an application's name, and a parked
    zone's `www` too.
    """
    return [
        record
        for block in blocks
        for record in block.records
        if record.type == 'CNAME' and record.content == ANCHOR_ARCHVPS
    ]


def _parked_origin() -> Block:
    """The one block the parked zones share: their web origin.

    Selected rather than named, and selected strictly: a second block over
    that same set would be a second answer to "what does a parked zone
    carry", and picking the first would hide it.
    """
    matched = [block for block in _blocks() if set(block.zones) == set(conventions.PARKED_ZONES)]

    assert len(matched) == 1, [block.zones for block in matched]
    return matched[0]


def test_every_zone_a_block_names_is_a_zone_the_program_declares() -> None:
    """A block header is the only place a zone name is written, so it is checked.

    The program loops over `ALL_ZONES` and derives each zone's records from the
    blocks: a zone named in a header and nowhere else is a block that declares
    nothing, silently, and a zone in `ALL_ZONES` that no block names is an
    empty zone. Both are invisible without this.
    """
    named = {zone for block in _blocks() for zone in block.zones}

    assert named == set(conventions.ALL_ZONES)


def test_a_zones_records_are_the_blocks_that_name_it_and_nothing_else() -> None:
    """`zone_records` is the whole of the per-zone view Cloudflare's API takes.

    A zone is not written down anywhere but in the headers of the blocks it
    appears in, so a zone no block names carries nothing rather than falling
    back to something.
    """
    apex = a('@', '203.0.113.1')
    shared = cname('www', 'example.test')
    only = txt('_x', 'one', key='x')
    blocks = (Block(('one.test', 'two.test'), (apex, shared)), Block(('two.test',), (only,)))

    assert zone_records('one.test', blocks) == (apex, shared)
    assert zone_records('two.test', blocks) == (apex, shared, only)
    assert zone_records('three.test', blocks) == ()


def test_a_block_is_carried_by_every_zone_of_its_set_and_no_other() -> None:
    """The derivation is the whole of what makes a block a block.

    Records that appear together do so in every zone of one set. A zone
    outside the set carrying one of its records, or a zone inside it missing
    one, is a per-zone table wearing a block's clothes. Identity is what is
    compared, because two zones legitimately hold different records under the
    same state key -- the family zone's apex and the web origin's, say.
    """
    blocks = _blocks()
    for block in blocks:
        for zone in conventions.ALL_ZONES:
            carried = {id(record) for record in block.records} <= {id(record) for record in zone_records(zone, blocks)}

            assert carried is (zone in block.zones), f'{zone}: {[record.resource_key for record in block.records]}'


def test_state_keys_are_unique_within_a_zone() -> None:
    """Two records sharing a key would be one resource, silently.

    The apex holds several TXT records and five MX; label and type alone do
    not identify them, so the model carries an explicit key and this is the
    check that it was set. Since the unit is the block, this also covers two
    blocks whose zone sets overlap colliding on a key — which a per-zone
    mapping could not do.
    """
    for zone in conventions.ALL_ZONES:
        keys = Counter(record.resource_key for record in _records(zone))
        assert [key for key, count in keys.items() if count > 1] == [], zone


def test_every_member_of_the_overlay_roster_is_published() -> None:
    """The roster is the census, so a member without a record cannot exist.

    The block used to be a hand-maintained table beside the roster, and it had
    drifted from it in both directions — members with no record, and a record
    whose address the overlay had reassigned. Deriving is what makes that a
    state the program cannot be in rather than one somebody has to notice.
    """
    published = {record.label for record in overlay_records()}

    assert published == {
        f'{overlay_label(entry.name)}.{conventions.OVERLAY_LABEL}' for entry in conventions.overlay.ROSTER
    }
    assert len(overlay_records()) == len(conventions.overlay.ROSTER)


def test_a_members_record_carries_the_address_its_roster_entry_holds() -> None:
    # The roster is the only source: an entry has a concrete address whichever
    # of the two shapes it is, so nothing about this block waits on a run.
    member = conventions.overlay.MEMBER_HOMELAB
    label = f'{overlay_label(member)}.{conventions.OVERLAY_LABEL}'

    record = next(record for record in overlay_records() if record.label == label)

    assert record.content == str(conventions.overlay.member(member).address)


#: What comes with the module that declares the ZeroTier resources: the two
#: bridged provider SDKs the gateway is built from, and the SSH client it is
#: configured over. Named here so the cost of reading the roster from that
#: module instead of from `conventions` is stated rather than implied.
GATEWAY_IMPORTS = ('asyncssh', 'pulumi_unifi', 'pulumi_zerotier')


def test_the_records_import_without_the_gateway_behind_them() -> None:
    """The overlay roster is a convention, so declaring records loads no provider.

    `dns.base` reads the roster out of `conventions`, which is plain data.
    Reading it out of the module that admits members by it would put every
    package above into the import graph of a program that only declares DNS
    records — a package dependency on the gateway, bought for a table of names
    and roles.

    A subprocess is the only honest place to ask: by the time this runs, the
    rest of the suite has imported all three anyway.
    """
    probe = (
        'import sys, kluster.components.dns.base; '
        f'print(" ".join(sorted(name for name in {GATEWAY_IMPORTS!r} if name in sys.modules)))'
    )

    loaded = process_sessions.run([sys.executable, '-c', probe], check=True, text=True, timeout=20)

    assert loaded.stdout.split() == []


def test_overlay_labels_are_dns_labels() -> None:
    # Central's names are display names: they carry case and spaces, and the
    # roster holds names that carry both. What the block publishes is a DNS
    # label, so the normalization is the whole of what stands between them.
    assert overlay_label('S26 Ultra') == 's26-ultra'
    for entry in conventions.overlay.ROSTER:
        label = overlay_label(entry.name)
        assert label == label.lower()
        assert ' ' not in label


def test_the_spf_record_is_quoted() -> None:
    """An unquoted SPF string is split on its spaces by the API.

    It then comes back as several character-strings and stops matching.
    """
    spf = next(record for record in _records(conventions.ZONE_PRIMARY) if record.resource_key == 'spf')

    content = spf.content
    assert isinstance(content, str)
    assert content.startswith('"')
    assert content.endswith('"')
    assert ' ' in content.strip('"'), 'what the quoting protects is the spaces'


def _character_strings(content: str) -> list[str]:
    """A TXT content string read the way Cloudflare's read-back writes it.

    Each character-string is quoted, and consecutive ones are joined by one
    space (developers.cloudflare.com/dns/faq/, "Why does my TXT record show a
    double quote in the middle of the value?"); anything else is not that form.
    """
    assert re.fullmatch(r'"[^"]*"( "[^"]*")*', content), content
    return re.findall(r'"([^"]*)"', content)


#: A DKIM-shaped value of the length `dkim-k8s` has: 402 characters, so one
#: full string of 255 and a remainder.
LONG_VALUE = 'v=DKIM1; k=rsa; p=' + ''.join(chr(ord('A') + i % 26) for i in range(402 - 18))


def test_a_txt_value_over_255_characters_is_the_strings_cloudflare_reads_back() -> None:
    """Declared as one string, the value differs from Cloudflare's read-back on every refresh.

    The refresh of the live zone read the 402-character DKIM value back as
    its first 255 characters and the rest, each quoted, one space between.
    """
    record = txt('k8s._domainkey', LONG_VALUE)

    assert record.content == f'"{LONG_VALUE[:255]}" "{LONG_VALUE[255:]}"'


@pytest.mark.parametrize('length', [256, 510, 511, 1000])
def test_every_string_of_a_long_txt_value_is_full_but_the_last_and_they_join_to_the_value(length: int) -> None:
    value = ''.join(chr(ord('a') + i % 26) for i in range(length))

    content = txt('@', value).content
    assert isinstance(content, str)
    strings = _character_strings(content)

    assert ''.join(strings) == value
    assert all(len(string) == 255 for string in strings[:-1]), [len(string) for string in strings]
    assert 0 < len(strings[-1]) <= 255


@pytest.mark.parametrize('length', [1, 254, 255])
def test_a_txt_value_of_255_characters_or_fewer_stays_one_quoted_string(length: int) -> None:
    value = 'x' * length

    assert txt('@', value).content == f'"{value}"'


def test_the_published_dkim_key_reads_back_as_the_value_the_census_holds() -> None:
    """What DKIM reads from the zone is the strings concatenated, which is `DKIM_K8S` whole."""
    for zone in MAIL_ZONES:
        (dkim,) = (record for record in _records(zone) if record.label == 'k8s._domainkey')
        assert isinstance(dkim.content, str)

        strings = _character_strings(dkim.content)

        assert ''.join(strings) == conventions.DKIM_K8S, zone
        assert all(len(string) <= 255 for string in strings), zone


def test_the_mail_zones_carry_one_identical_block() -> None:
    """Both Workspace domains take the same exchangers, SPF, DKIM and DMARC.

    The zones are named once, on the block, rather than the block being
    rebuilt per zone with a parameter — which is what blurred that they are
    identical. The one mail record that is genuinely per-zone is the Workspace
    DKIM key, because one is issued per domain.
    """
    shared = {record.resource_key for record in WORKSPACE_MAIL}

    assert shared
    per_zone: dict[str, object] = {}
    for zone in MAIL_ZONES:
        assert shared <= _keys(zone), zone
        (per_zone[zone],) = (
            record.content
            for record in _records(zone)
            if record.resource_key not in shared and record.label.endswith('._domainkey')
        )
    assert len(set(per_zone.values())) == len(MAIL_ZONES)


def _issuers(zone: str, tag: str) -> set[str]:
    """Who the CAA at a zone's apex authorizes, which is what holds for every name with no CAA of its own."""
    return {
        str(record.data['value'])
        for record in _records(zone)
        if record.label == '@' and record.type == 'CAA' and record.data is not None and record.data['tag'] == tag
    }


@pytest.mark.parametrize('zone', sorted(ZONE_ISSUERS))
def test_a_cloudflare_served_zone_authorizes_the_edge_ca_set(zone: str) -> None:
    """A proxied name is served by a Cloudflare-issued certificate.

    Authorizing only the CA the cluster itself uses would leave the edge
    unable to renew, so the whole partner set is named -- and Let's Encrypt is
    in it, which covers the cluster's own DNS-01 certificates too.
    """
    assert _issuers(zone, 'issue') == set(CLOUDFLARE_ISSUERS)
    assert _issuers(zone, 'issuewild') == set(CLOUDFLARE_ISSUERS)


def test_the_cluster_ca_is_authorized_everywhere_caa_is_declared() -> None:
    """Whatever else a pinned zone allows, cert-manager must still issue."""
    for zone in ZONE_ISSUERS:
        assert set(CLUSTER_ISSUERS) <= _issuers(zone, 'issue'), zone
        assert set(CLUSTER_ISSUERS) <= _issuers(zone, 'issuewild'), zone


def test_an_externally_issued_zone_carries_no_caa() -> None:
    """Nothing here knows what may issue for it, so nothing here pins it.

    Its declaration says why. What is held here is that the CAA table and the
    zone's records agree with it: no row in the table, and no CAA in the zone
    by any other road.
    """
    zone = conventions.ZONE_EXTERNALLY_ISSUED

    assert zone not in ZONE_ISSUERS
    assert [record for record in _records(zone) if record.type == 'CAA'] == []


def test_every_zone_is_classified_or_deliberately_unpinned() -> None:
    """A new zone must not silently inherit someone else's issuance policy."""
    assert set(ZONE_ISSUERS) <= set(conventions.ALL_ZONES)
    assert set(conventions.ALL_ZONES) - set(ZONE_ISSUERS) == {conventions.ZONE_EXTERNALLY_ISSUED}


def test_caa_keys_survive_a_value_with_parameters() -> None:
    """`pki.goog; cansignhttpexchanges=yes` must not become a state name.

    The key names the authority alone, so adding or dropping a parameter is
    an update rather than a replace.
    """
    record = next(
        record
        for record in _records(conventions.ZONE_PRIMARY)
        if record.type == 'CAA' and record.data is not None and str(record.data['value']).startswith('pki.goog')
    )

    assert record.resource_key == 'caa-issue-pki-goog'


def _through_a_proxied_record(blocks: Iterable[Block], zones: Iterable[str]) -> list[str]:
    """Every direct CNAME, by name, whose CNAME chain reaches any proxied record."""
    blocks = tuple(blocks)
    declared: dict[str, list[Record]] = {}
    for zone in zones:
        for record in zone_records(zone, blocks):
            declared.setdefault(record.fqdn(zone), []).append(record)

    def reaches_proxied(target: str) -> bool:
        seen: set[str] = set()
        frontier = [target]
        while frontier:
            current = frontier.pop()
            if current in seen:
                continue
            seen.add(current)
            for hop in declared.get(current, ()):
                if hop.proxied:
                    return True
                if hop.type == 'CNAME' and isinstance(hop.content, str):
                    frontier.append(hop.content)
        return False

    found: list[str] = []
    for name, records in declared.items():
        for record in records:
            target = record.content
            if record.type == 'CNAME' and not record.proxied and isinstance(target, str) and reaches_proxied(target):
                found.append(name)
    return sorted(found)


def test_a_direct_name_resolves_through_no_proxied_record() -> None:
    """A reason not to proxy holds only while the chain behind the name is direct.

    Cloudflare proxies a name when any record on its CNAME chain is proxied
    (developers.cloudflare.com/dns/proxy-status/), so a direct CNAME whose
    target (directly or through intermediate CNAME hops) is proxied is served
    through the proxy whatever its own reason says. Every hop the census
    declares is checked, in every zone, including multi-hop chains and cycles.
    """
    reason = 'a port the proxy does not forward'
    census = (
        Block(
            ('one.test',),
            (
                a('origin.hosts', '203.0.113.1'),
                cname('direct', 'origin.hosts.one.test', unproxied=reason),
                cname('twohop', 'direct.one.test', unproxied=reason),
                a('held.hosts', '203.0.113.2', unproxied=reason),
                cname('kept', 'held.hosts.one.test', unproxied=reason),
                cname('kept-twohop', 'kept.one.test', unproxied=reason),
                cname('loop-a', 'loop-b.one.test', unproxied=reason),
                cname('loop-b', 'loop-a.one.test', unproxied=reason),
            ),
        ),
    )

    assert _through_a_proxied_record(_blocks(), conventions.ALL_ZONES) == []
    assert _through_a_proxied_record(census, ('one.test',)) == ['direct.one.test', 'twohop.one.test']


def _row_records(exposures: Iterable[routes.Exposure]) -> tuple[Block, ...]:
    """The records the census's rows publish, as blocks: each public name a CNAME to its front, direct where it says why."""
    return tuple(
        Block((name.zone,), (cname(name.host, name.front.name, unproxied=name.unproxied),))
        for name in routes.public_names(exposures)
    )


def test_a_direct_row_resolves_through_no_proxied_record() -> None:
    """A row published direct holds the chain relation the blocks do, through the front it aliases.

    Its name is a CNAME to a front, the cluster's or the home site's (which
    itself aliases the home worker host), so its reason holds only while every
    hop on the chain is direct as well. Checked against the program's own
    records, against fronts declared proxied, and against a proxied worker
    record reached through a 2-hop CNAME chain.
    """
    primary = conventions.ZONE_PRIMARY
    zones = (primary, conventions.ZONE_SHORT)
    census = (
        routes.Exposure(routes=(routes.Route('photos', internet=routes.Direct('uploads'), lan=routes.REWRITE),)),
        routes.Exposure(routes=(routes.Route('files', internet=routes.SiteForward()),)),
        routes.Exposure(routes=(routes.Route('auth', internet=routes.PROXIED),)),
    )
    proxied_fronts = tuple(
        Block((front.zone,), (a(front.label, '203.0.113.10'),))
        for front in (conventions.FRONT_CLUSTER, conventions.FRONT_HOME)
    )
    proxied_worker = (
        Block((conventions.ZONE_SHORT,), (a(conventions.hosts.WORKER.public_zone_label, '203.0.113.10'),)),
    )

    assert _through_a_proxied_record((*_blocks(), *_row_records(routes.EXPOSURES.values())), zones) == []
    assert _through_a_proxied_record((*_blocks(), *_row_records(census)), zones) == []
    assert _through_a_proxied_record((*proxied_fronts, *_row_records(census)), zones) == [
        f'files.{primary}',
        f'photos.{primary}',
    ]
    assert _through_a_proxied_record((*_blocks(), *proxied_worker, *_row_records(census)), zones) == [
        f'files.{primary}',
        conventions.FRONT_HOME.name,
    ]


def _proxied_where_the_edge_cannot_reach(blocks: Iterable[Block]) -> list[str]:
    """Every proxied address record whose address is not globally routable."""
    return [
        record.label
        for block in blocks
        for record in block.records
        if record.type in ('A', 'AAAA')
        and record.proxied
        and isinstance(record.content, str)
        and not ipaddress.ip_address(record.content).is_global
    ]


def test_a_record_whose_address_the_edge_cannot_reach_is_published_direct() -> None:
    """The edge cannot reach a private address, so proxying one publishes a name that answers nothing.

    The overlay block and the public overlay `A` records of non-DDNS hosts are
    today's instances: their reason rests on their addresses, which the census
    holds, so the relation is checked rather than left to the reason's wording.
    It reads the addresses the census writes down: the ones the program
    supplies are public addresses `physical` publishes, and this module's
    stand-ins for them are documentation addresses.
    """
    census = (Block(('one.test',), (a('member.zt', '10.144.0.9'), a('public', '45.77.144.92'))),)

    host_blocks = tuple(block for block in base.blocks(anchors=ANCHORS) if block.zones == (conventions.ZONE_SHORT,))
    assert _proxied_where_the_edge_cannot_reach((*base.BASE_RECORDS, *host_blocks, *LEGACY)) == []
    assert _proxied_where_the_edge_cannot_reach(census) == ['member.zt']


def test_the_homes_front_publishes_a_direct_cname_to_the_worker_host() -> None:
    """`home.front` in `ZONE_PRIMARY` publishes a direct `CNAME` to `worker.wan.ucw.phd` and no `A`, `AAAA`, or `CAA`."""
    assert conventions.FRONT_HOME.zone == conventions.ZONE_PRIMARY
    declared = [
        (zone, record)
        for zone in conventions.ALL_ZONES
        for record in _records(zone)
        if record.fqdn(zone) == conventions.FRONT_HOME.name
    ]

    assert [(zone, record.type, record.content, record.proxied, record.ttl) for zone, record in declared] == [
        (
            conventions.ZONE_PRIMARY,
            'CNAME',
            conventions.hosts.WORKER.public_name,
            False,
            conventions.ANCHOR_TTL,
        ),
    ]


def test_declared_hosts_publish_caa_when_ddns_backed_and_overlay_a_otherwise() -> None:
    """DDNS-backed hosts publish only `CAA` `issue ";"` in `ZONE_SHORT` (`kluster-ddns` owns `A`/`AAAA`); every other declared host on the overlay publishes its overlay `A` direct, and one that is no member publishes nothing."""
    assert invented_hosts.DDNS_HOSTS
    assert invented_hosts.OVERLAY_ONLY_HOSTS
    host_names = {host.public_name for host in invented_hosts.HOSTS}
    zone_short_records = _records(conventions.ZONE_SHORT)
    published = [record for record in zone_short_records if record.fqdn(conventions.ZONE_SHORT) in host_names]

    ddns_records = {
        (record.fqdn(conventions.ZONE_SHORT), record.type, tuple(sorted((record.data or {}).items())))
        for record in published
        if record.type == 'CAA'
    }
    overlay_a_records = {
        (record.fqdn(conventions.ZONE_SHORT), record.type, record.content, record.proxied, record.ttl)
        for record in published
        if record.type != 'CAA'
    }

    assert ddns_records == {
        (host.public_name, 'CAA', (('flags', 0), ('tag', 'issue'), ('value', ';')))
        for host in invented_hosts.DDNS_HOSTS
    }
    assert overlay_a_records == {
        (host.public_name, 'A', address, False, conventions.ANCHOR_TTL)
        for host, address in invented_hosts.OVERLAY_ONLY_HOSTS
    }
    # No `UplinkHost` publishes any public record under `HOSTS_ZONE`.
    uplink_home_names = {host.name for host in invented_hosts.HOSTS if isinstance(host, conventions.hosts.UplinkHost)}
    assert uplink_home_names
    assert uplink_home_names.isdisjoint(record.fqdn(conventions.ZONE_SHORT) for record in zone_short_records)


def test_a_record_is_proxied_unless_it_says_why_not_and_only_where_the_proxy_can_front_it() -> None:
    # Cloudflare proxies A, AAAA and CNAME records alone; every other type is
    # always DNS-only (developers.cloudflare.com/dns/proxy-status/).
    assert a('@', '203.0.113.1').proxied
    assert aaaa('@', '2001:db8::1').proxied
    assert cname('www', 'example.test').proxied
    assert not cname('www', 'example.test', unproxied='a port the proxy does not forward').proxied
    for record in (
        txt('@', 'v=spf1 -all'),
        mx('@', 'mail.example.test', 10),
        caa('@', tag='issue', value='letsencrypt.org'),
    ):
        assert not record.proxied, record.type


async def _rendered(record: Record) -> dict[str, Any]:
    """What the zone component declares for a zone holding `record` alone."""
    monitor = await run_under_backstop(Recorder(), stack='dns')
    async with declaring():
        ManagedZone('one', zone=conventions.Zone('one.test', None), account_id='an-account', records=(record,))
    (inputs,) = monitor.by_name(RECORD).values()
    return inputs


@pytest.mark.asyncio
async def test_a_zone_identified_otherwise_than_its_row_stops_the_run_with_nothing_declared_in_it() -> None:
    """The other stacks declare their records by the row, which would then be in a zone that is not this one."""
    monitor = await run_under_backstop(Recorder(), stack='dns')
    with pytest.raises(ValueError, match=r'one\.test'):
        async with declaring():
            ManagedZone(
                'one',
                zone=conventions.Zone('one.test', 'another'),
                account_id='an-account',
                records=(txt('@', 'text'),),
            )

    assert not monitor.by_name(RECORD)


@pytest.mark.asyncio
@pytest.mark.parametrize('comment', ['', 'immich'])
async def test_a_reasons_wording_changes_nothing_a_zone_carries(comment: str) -> None:
    """The reason is the census's: it reaches no field of the record Cloudflare holds.

    Whether a record has one decides `proxied`; what it says reaches nothing,
    so rewording one is no change to the zone, and the dashboard's
    explanation stays the record's comment -- with a comment or without one,
    which is where a renderer falling back to the reason would show.
    """
    one = cname('photos', 'example.test', comment=comment, unproxied='uploads larger than the proxy accepts')
    other = cname('photos', 'example.test', comment=comment, unproxied='bodies the proxy would cap')

    assert await _rendered(one) == await _rendered(other)


@pytest.mark.asyncio
async def test_the_zone_hands_the_provider_a_long_txt_value_as_its_character_strings() -> None:
    declared = await _rendered(txt('k8s._domainkey', LONG_VALUE))

    assert declared['content'] == f'"{LONG_VALUE[:255]}" "{LONG_VALUE[255:]}"'


def test_a_parked_zone_carries_the_web_origin_and_its_caa_and_nothing_else() -> None:
    """No application is published in a parked zone, so it carries no application's name.

    What resolves in one is the apex and `www`, addressed at the legacy VPS
    and answered by that machine's catch-all; those retire with the machine
    and leave the apex dark but for its CAA. The declared hosts and the overlay
    host block, which `ZONE_SHORT` holds, are no part of this. CAA is the
    exception by construction -- the policy is a property of the zone, not of
    what serves it -- and the edge mints a certificate for a zone it hosts
    whether or not anything of ours answers in it.
    """
    origin = {record.resource_key for record in _parked_origin().records}

    assert origin
    for zone in conventions.PARKED_ZONES:
        carried = {
            record.resource_key
            for record in _records(zone)
            if record.type != 'CAA' and record.fqdn(zone) not in SHORT_ZONE_NAMES
        }
        assert carried == origin, zone


def test_the_website_co_host_carries_no_name_of_the_primarys_applications() -> None:
    """It answers for the website and for names of its own, never for a name of the primary's applications.

    Every application here holds one SSO cookie domain and one registered
    redirect URI, so a second hostname for one is a login that loops. The
    co-host's names of its own are no application's, and neither is anything
    shared with the primary by block. The legacy anchor is held to the primary
    and the overlay block to `ZONE_SHORT` by the case below.
    The website's `www`, which both zones carry, is a row's, and the
    route-side case holds it.
    """
    (cohost,) = (zone for zone in conventions.WEB_ZONES if zone != conventions.ZONE_PRIMARY)
    applications = _primary_application_names(routes.EXPOSURES.values())

    assert applications
    assert _labels(cohost)
    assert _labels(cohost) & applications == set()


def _primary_application_names(exposures: Iterable[routes.Exposure]) -> set[str]:
    """Every application's name in the primary: a CNAME to the legacy VPS's anchor there, or a row's host published there."""
    primary = [block for block in _blocks() if conventions.ZONE_PRIMARY in block.zones]
    return {record.label for record in _vps_aliases(primary)} | {
        row.host
        for exposure in exposures
        for row in map(routes.unwrapped, exposure.routes)
        if not isinstance(row, routes.Apex) and conventions.ZONE_PRIMARY in row.zones
    }


def _cohost_names_of_primary_applications(exposures: Iterable[routes.Exposure]) -> set[str]:
    """Every name a row puts in the website co-host that is an application's name in the primary.

    The website's own names, the rows of the exposure that holds the co-host's
    apex, are no application's.
    """
    (cohost,) = (zone for zone in conventions.WEB_ZONES if zone != conventions.ZONE_PRIMARY)
    census = tuple(exposures)
    rows = [
        row.row if isinstance(row, routes.Held) else row
        for exposure in census
        for row in exposure.routes
        if not isinstance(row, routes.Apex)
    ]
    website = {
        row.host
        for exposure in census
        if any(isinstance(row, routes.Apex) and cohost in row.zones for row in exposure.routes)
        for row in map(routes.unwrapped, exposure.routes)
        if not isinstance(row, routes.Apex)
    }
    named = [row for row in rows if isinstance(row, routes.Route)]
    return {row.host for row in named if cohost in row.zones} & (_primary_application_names(census) - website)


def test_a_row_in_the_website_co_host_carries_no_name_of_the_primarys_applications() -> None:
    """The route-side half of the co-host check: a row cannot mirror an application into the co-host either.

    The website's own `www` is served in both, and the co-host's own names
    are its; any other name of the primary's is a login that loops there.
    """
    web = conventions.WEB_ZONES
    cohost = tuple(zone for zone in web if zone != conventions.ZONE_PRIMARY)
    census = (
        routes.Exposure(routes=(routes.Apex(web), routes.Route('www', internet=routes.PROXIED, zones=web))),
        routes.Exposure(routes=(routes.Route('game', internet=routes.PROXIED, zones=cohost),)),
    )

    assert _cohost_names_of_primary_applications(routes.EXPOSURES.values()) == set()
    assert _cohost_names_of_primary_applications(census) == set()
    assert _cohost_names_of_primary_applications(
        (routes.Exposure(routes=(routes.Route('photos', internet=routes.PROXIED, zones=web),)),)
    ) == {'photos'}
    # An apex in another zone does not make its exposure's rows the website's.
    assert _cohost_names_of_primary_applications(
        (
            routes.Exposure(routes=(routes.Route('photos', internet=routes.PROXIED),)),
            routes.Exposure(
                routes=(routes.Apex(('jiahui.love',)), routes.Route('photos', internet=routes.PROXIED, zones=cohost))
            ),
        )
    ) == {'photos'}
    assert _cohost_names_of_primary_applications(
        (
            routes.Exposure(routes=(routes.Route('split', internet=routes.PROXIED),)),
            routes.Exposure(routes=(routes.Held(routes.Route('split', internet=routes.PROXIED, zones=cohost)),)),
        )
    ) == {'split'}


def test_the_legacy_anchor_is_primary_only_and_the_overlay_block_is_short_zone_only() -> None:
    """One record in the primary addresses the VPS, and one block in `ZONE_SHORT` publishes private overlay addresses.

    Every CNAME that names the VPS -- in every zone -- targets the primary's
    copy, so a copy elsewhere is a record nothing reads; and overlay member
    records live once under `OVERLAY_ZONE` in `ZONE_SHORT`. Publishing either
    anywhere else costs the copies and buys nothing.
    """
    anchor = f'{ANCHOR_ARCHVPS.removesuffix(f".{conventions.ZONE_PRIMARY}")}-a'
    overlay_keys = {record.resource_key for record in overlay_records()}

    assert overlay_keys
    for zone in conventions.ALL_ZONES:
        keys = _keys(zone)
        if zone in conventions.PRIMARY_ONLY:
            assert anchor in keys, zone
        else:
            assert anchor not in keys, zone
        if zone == conventions.ZONE_SHORT:
            assert overlay_keys <= keys, zone
        else:
            assert overlay_keys & keys == set(), zone
