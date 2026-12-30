"""The base records: what every zone carries before an application publishes.

A census by any reading — one row per record, read top to bottom, asserted on
by tests — and one only the `dns` program decides and declares from, so it is
data in this area rather than a convention (style/pulumi.md, dns.md §1). What is here is what has nothing to co-locate with: mail, site verifications,
certificate authority authorization, the family zones, the fronts, the declared
hosts under `HOSTS_ZONE` and `WAN_ZONE`, and the web origin: the apex of each zone an
`Apex` row of the exposure census names, for which `apps` publishes nothing,
and the parked zones' apex and `www`, which the legacy VPS answers.

**The unit is the block: records that appear together, in every zone of one
set.** The zone set belongs to the block rather than to the record, which is
the illegal-states rule applied to data — a mail exchanger that had wandered
into a different zone set is a state a per-record field would make writable,
and a block header does not. Cloudflare's API is per zone, so the per-zone
view a zone component receives is derived in front of it by
`record.zone_records`, never by filtering inside it.

Application records are not here: each is beside its application in the
`apps` stack (dns.md §1). `legacy.py` holds the retiring VPS's own anchor. This
module reads `legacy.py` for the retiring VPS's address and anchor name, so
that both retire with the module that empties at Wave F.

These blocks carry addresses another stack decides: the cluster's front and the
served apexes, which carry that front's addresses rather than alias it
(dns.md §2). The served apexes' zones are the exposure census's
(`conventions.routes.apex_zones`). The blocks' labels, families, TTLs and
comments are here with the rest of the records, and the addresses behind them
come across the `dns` stack's one StackReference. The home site's front is a
direct `CNAME` to `conventions.hosts.WORKER.public_name`, and no DDNS-backed host
carries an address record here — `kluster-ddns` on the site gateway maintains
both `A` and `AAAA` for them while this stack declares `CAA` `0 issue ";"` at
each (dns.md §1.1, §2). The overlay block
reaches no other stack — it is derived from the roster in `conventions`, the
same table `physical` admits members by, and a roster entry carries the
member's address itself.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import pulumi

from kluster import conventions
from kluster.components.dns import legacy
from kluster.components.dns.record import TTL_HOUR, Block, Record, a, aaaa, caa, cname, mx, txt

__all__ = (
    'BASE_RECORDS',
    'CLOUDFLARE_ISSUERS',
    'CLUSTER_ISSUERS',
    'MAIL_ZONES',
    'WORKSPACE_MAIL',
    'ZONE_ISSUERS',
    'AnchorAddresses',
    'blocks',
    'caa_blocks',
    'overlay_label',
    'overlay_records',
)

#: The two Google Workspace domains, which carry one identical mail block. It
#: is named here rather than in `conventions` because exactly one block names
#: it: the zone sets a second program has to agree on are conventions, and this
#: one is read by the row below it and by nothing else.
MAIL_ZONES: tuple[str, ...] = (conventions.ZONE_PRIMARY, 'unlimitedcodeworks.xyz')


def overlay_label(member: str) -> str:
    """A member name as a DNS label: lowercase, spaces become hyphens.

    Central's names are display names and several contain spaces. They are
    normalized here rather than renamed there, so the roster keeps reading
    the way the ZeroTier UI shows it.
    """
    return '-'.join(member.lower().split())


def overlay_records() -> tuple[Record, ...]:
    """The overlay host block (dns.md §2): one A record per rostered member.

    The census is `conventions.overlay.ROSTER`, the same table the `physical`
    stack declares the membership from, and the address is the roster entry's
    own — so this block reaches no other stack. Publishing is therefore not a
    second list that can fall behind the first: a device joins the overlay and
    gets its name under `*.zt` by the same declaration, and a device that
    leaves loses both.
    """
    return tuple(
        a(
            f'{overlay_label(entry.name)}.{conventions.OVERLAY_LABEL}',
            str(entry.address),
            ttl=conventions.ANCHOR_TTL,
            comment='ZeroTier member',
            unproxied='a private overlay address, which the edge cannot reach',
        )
        for entry in conventions.overlay.ROSTER
    )


DKIM_GOOGLE_UCW = (
    'v=DKIM1; k=rsa; p='
    'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCB9A/w8c0RjwW3q75z2gKp36XdkSJw/76R'
    'EGqcowEvFZMysz3JTsjCnErawdQytLTzs9a6Tz3i0Lgx1z9uCOD+xHIiE2zbTyY3Wyb8YZiX'
    '4K6nAbgjUoxtTS4BwiMrRpHjvtWJ3Kq4hAZyr9wyWaJ5Coglk4SQAhFW8DFz550HyQIDAQAB'
)

DKIM_GOOGLE_XYZ = (
    'v=DKIM1; k=rsa; p='
    'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCOPxdlkUm47Ee6y/Y4Icg5OtwU0MzQhe/K'
    'g0eI8crEXiOwFw1pMmBBXwhaEdHGwj3dQJhsdvZzUGLgaSu6bK0zCZOGEISF8zUDrJD7SL9c'
    '+1hspRFvzzdrOnRnVsqz3ijxeg4Z6iIjLbdTvApAVZCWo05eZIDm4CZ8syLpnjYi5QIDAQAB'
)

#: Google Workspace inbound routing, identical in both mail zones. The
#: Workspace DKIM key is not here: one is issued per domain, so it is the one
#: mail record that is per-zone by nature.
WORKSPACE_MAIL: tuple[Record, ...] = (
    mx('@', 'aspmx.l.google.com', 1, ttl=TTL_HOUR),
    mx('@', 'alt1.aspmx.l.google.com', 5, ttl=TTL_HOUR),
    mx('@', 'alt2.aspmx.l.google.com', 5, ttl=TTL_HOUR),
    mx('@', 'alt3.aspmx.l.google.com', 10, ttl=TTL_HOUR),
    mx('@', 'alt4.aspmx.l.google.com', 10, ttl=TTL_HOUR),
    # One include and no flattening, which is why this is a literal rather
    # than an SPF builder: there is nothing to flatten.
    txt('@', 'v=spf1 include:_spf.google.com ~all', ttl=TTL_HOUR, key='spf'),
    txt('k8s._domainkey', conventions.DKIM_K8S, key='dkim-k8s', comment='DKIM key held by the mail sender in-cluster'),
    txt(
        '_dmarc',
        'v=DMARC1; p=quarantine; adkim=s; aspf=s; rua=mailto:dmarc-reports@unlimited-code.works',
        key='dmarc',
    ),
)


def _workspace_dkim(key: str) -> Record:
    """The zone's own Workspace DKIM key: one is issued per domain."""
    return txt('google._domainkey', key, key='dkim-google', comment='Workspace DKIM, unique per domain')


def _verifications(*tokens: str) -> tuple[Record, ...]:
    # The state keys are positional, so a zone's tokens keep their order: a
    # token inserted ahead of another renames both.
    return tuple(
        txt('@', f'google-site-verification={token}', ttl=TTL_HOUR, key=f'google-site-verification-{index}')
        for index, token in enumerate(tokens)
    )


#: The CA set Cloudflare issues its edge certificates from, as CAA values
#: (developers.cloudflare.com/ssl/reference/certificate-authorities/). A zone
#: with even one proxied name is served at the edge by a certificate from one
#: of these, so its CAA must name them all or Universal SSL stops renewing.
#: Let's Encrypt is a member, which is why a proxied zone needs no separate
#: entry for the certificates the cluster obtains itself.
CLOUDFLARE_ISSUERS: tuple[str, ...] = (
    'letsencrypt.org',
    'pki.goog; cansignhttpexchanges=yes',
    'sectigo.com',
    'ssl.com',
)

#: The only CA that issues for a name nothing but the cluster serves: every
#: certificate for a name in a zone, the cluster issuer's and the gateway's,
#: comes over DNS-01 from a Let's Encrypt account (cluster-infra.md §1.1).
CLUSTER_ISSUERS: tuple[str, ...] = ('letsencrypt.org',)

#: Zone → the CA set its CAA names, keyed by who actually issues for names in
#: it (dns.md §1.1). A zone absent from this table carries no CAA at all, which
#: is the only safe answer for a zone whose names something outside this
#: installation serves: which authority that service uses is decided there,
#: and a pin that does not name it fails that service's certificate.
#:
#: This is the one table where "which zones" is the answer rather than the
#: premise, so it stays zone-first and `caa_blocks` groups it into the block
#: grammar the rest of the census is written in.
ZONE_ISSUERS: Mapping[str, tuple[str, ...]] = {
    conventions.ZONE_PRIMARY: CLOUDFLARE_ISSUERS,
    'unlimitedcodeworks.xyz': CLOUDFLARE_ISSUERS,
    'peifeng.phd': CLOUDFLARE_ISSUERS,
    'ucw.phd': CLOUDFLARE_ISSUERS,
    'jiahui.love': CLOUDFLARE_ISSUERS,
    # `conventions.ZONE_EXTERNALLY_ISSUED` is deliberately absent, for the
    # reason its declaration gives.
}


def _caa_records(issuers: Sequence[str]) -> tuple[Record, ...]:
    """Both tags for each authorized CA; no CA means no record.

    `issuewild` is spelled out rather than left to inherit from `issue`
    because the LAN-only names are covered by per-zone wildcards (dns.md §4),
    and a zone that authorizes `issue` alone forbids exactly those.
    """
    return tuple(caa('@', tag=tag, value=value) for tag in ('issue', 'issuewild') for value in issuers)


def caa_blocks(zone_issuers: Mapping[str, tuple[str, ...]]) -> tuple[Block, ...]:
    """The zone-first CAA table, as one block per issuer set."""
    by_issuers: dict[tuple[str, ...], list[str]] = {}
    for zone, issuers in zone_issuers.items():
        by_issuers.setdefault(issuers, []).append(zone)
    return tuple(Block(tuple(zones), _caa_records(issuers)) for issuers, zones in by_issuers.items())


@dataclass(frozen=True)
class AnchorAddresses:
    """The addresses the cluster's front and served apexes carry: one of each family.

    The home site's front is a direct `CNAME` to `conventions.hosts.WORKER.public_name`,
    and every DDNS-backed host's `A` and `AAAA` records are maintained by
    `kluster-ddns` on the site gateway (dns.md §2).

    They are the `physical` stack's, so they arrive as outputs the `dns`
    program has already checked: each resolves to an address of its record's
    family, or the run stops at the read naming the output it came from. An
    address `physical` has not published is therefore never a record's
    content, as `None`, as the string `"None"`, or as anything else.
    """

    cluster_v4: pulumi.Input[str]
    cluster_v6: pulumi.Input[str]


#: Both families of the cluster's front say the same thing to a reader of
#: the Cloudflare dashboard, so they say it in the same words.
FRONT_CLUSTER_COMMENT = "the cluster's front: the addresses of its load balancer"
FRONT_HOME_COMMENT = "the home site's front: aliases the worker's DDNS-maintained host name"

#: Why a front is direct: an anchor hands out an
#: origin's address, which the names aliased to it resolve through. Proxied,
#: it would hand out the edge's instead and take every such name along, since
#: Cloudflare proxies a name when any record on its CNAME chain is proxied.
ANCHOR_UNPROXIED = (
    "an anchor hands out an origin's address, which the names aliased to it resolve through; proxied, it hands "
    "out the edge's, and a name is proxied when any record on its CNAME chain is"
)


def _cluster_front(anchors: AnchorAddresses) -> tuple[Record, ...]:
    """The cluster's front, `kluster.front`, over the addresses the program supplies.

    The balancer is dual-stack (architecture.md §3.2), so its name carries
    both an A and an AAAA, and a CNAME to it inherits both families. The state
    backend deliberately has no anchor: its clients pin its IP, and its hot
    path must not depend on this stack.
    """
    label = conventions.FRONT_CLUSTER.label
    ttl = conventions.ANCHOR_TTL
    return (
        a(label, anchors.cluster_v4, ttl=ttl, comment=FRONT_CLUSTER_COMMENT, unproxied=ANCHOR_UNPROXIED),
        aaaa(label, anchors.cluster_v6, ttl=ttl, comment=FRONT_CLUSTER_COMMENT, unproxied=ANCHOR_UNPROXIED),
    )


def _home_front() -> tuple[Record, ...]:
    """The home site's front, `home.front`: a direct `CNAME` to the home worker's non-split public uplink name.

    `conventions.hosts.WORKER.public_name` (`worker.wan.ucw.phd`) carries
    `kluster-ddns`'s `A` and `AAAA` records and this stack's `CAA`
    (`issue ";"`) record in `ZONE_SHORT`, which CAA checks follow through this
    `CNAME` (RFC 8659 §3; dns.md §1.1, §2).
    """
    return (
        cname(
            conventions.FRONT_HOME.label,
            conventions.hosts.WORKER.public_name,
            ttl=conventions.ANCHOR_TTL,
            comment=FRONT_HOME_COMMENT,
            unproxied=ANCHOR_UNPROXIED,
        ),
    )


#: Why a host's overlay record is direct: the edge cannot reach a private
#: overlay address.
OVERLAY_UNPROXIED = 'a private overlay address, which the edge cannot reach'


def _hosts(hosts: Iterable[conventions.hosts.HostEntry] | None = None) -> tuple[Record, ...]:
    """The public records of declared hosts in `ZONE_SHORT` (under `HOSTS_ZONE` and `WAN_ZONE`).

    Each DDNS-backed host (`conventions.hosts.ddns_entries`) carries only
    `CAA` `0 issue ";"` at its `public_zone_label` (`<label>.wan` for an
    `UplinkHost`, `<label>.h` for a `Host` with `internet_ssh`): `kluster-ddns`
    on the site gateway maintains both `A` and `AAAA` there (dns.md §1.1, §2),
    and no public record is declared at `<label>.h.ucw.phd` for an `UplinkHost`.
    The CAA holds for the host's public name and for any name whose `CNAME`
    chain targets it, keyed by label since `caa` keys a zone's authorizations
    by authority and this names none. Every other declared host on the overlay
    publishes a direct `A` record at its `public_zone_label` carrying its
    overlay address from `conventions.overlay.ROSTER`. One that is no member
    has no public record.
    """
    records: list[Record] = []
    for host in conventions.hosts.validated(hosts):
        if isinstance(host, conventions.hosts.UplinkHost) or (
            isinstance(host, conventions.hosts.Host) and host.internet_ssh is not None
        ):
            records.append(
                Record(
                    label=host.public_zone_label,
                    type='CAA',
                    data={'flags': 0, 'tag': 'issue', 'value': ';'},
                    comment='no authority issues for a name at an address that changes hands',
                )
            )
        elif host.overlay is not None:
            records.append(
                a(
                    host.public_zone_label,
                    str(host.overlay.address),
                    ttl=conventions.ANCHOR_TTL,
                    comment=f"{host.label}'s overlay address",
                    unproxied=OVERLAY_UNPROXIED,
                )
            )
    return tuple(records)


#: Every record that belongs to no application, one row per block, with the
#: zone set in the first column. The blocks built by `blocks` — the served
#: apexes, the cluster's front, the home site's front and the declared hosts —
#: are added there.
BASE_RECORDS: tuple[Block, ...] = (
    # The parked zones' web origin: the apex and `www`, addressed at the legacy
    # VPS, whose catch-all answers them. They retire with the machine rather
    # than being repointed, since the cluster serves nothing at either name.
    # Why the apex is an address rather than an alias is dns.md §2.
    Block(
        conventions.PARKED_ZONES,
        (
            a('@', legacy.IP_ARCHVPS, comment='web origin; retires with the legacy VPS'),
            cname('www', legacy.ANCHOR_ARCHVPS),
        ),
    ),
    # The overlay host block, one record per roster member, published once
    # under `OVERLAY_ZONE` in `ZONE_SHORT`. Private addresses in public DNS
    # are an existing deliberate practice.
    Block((conventions.ZONE_SHORT,), overlay_records()),
    # The mail zones: the exchangers, SPF, the in-cluster DKIM key and DMARC,
    # identical in both.
    Block(MAIL_ZONES, WORKSPACE_MAIL),
    # What only the primary carries of its own: its Workspace DKIM key and its
    # site verifications.
    Block(
        conventions.PRIMARY_ONLY,
        (
            _workspace_dkim(DKIM_GOOGLE_UCW),
            *_verifications(
                'u5QSDhgnrgdr-ojW6yDGKD9fM3jJIzFnYxElzH9DNDI',
                'ITwgKBtamT013cCC7wPlM0N2Rloca0feIiYV4Q11dyI',
            ),
        ),
    ),
    # The website co-host's own records, in one block. Beside the website the
    # zone answers for names of its own, which no other zone carries, and for
    # no name of the primary's applications, which it could not carry: every
    # application here holds one SSO cookie domain and registers its redirect
    # URIs against its own host names. Everything else it carries is a shared
    # block, or a name a row publishes from `apps`: the website's `www`, and
    # the co-host's own names.
    Block(
        ('unlimitedcodeworks.xyz',),
        (
            _workspace_dkim(DKIM_GOOGLE_XYZ),
            *_verifications(
                'N74Krrj_GYGUYgHSXUBX735CRdKwNKw736bDUnE-V2U',
                'UtkDDgsgiGtS-w7Fg4DyiaFFVQOgmM5nJvLnRbCFXjc',
            ),
        ),
    ),
    # The externally issued zone: its site verifications and the mail the
    # registrar forwards, and no address. Nothing of ours answers in it.
    Block(
        (conventions.ZONE_EXTERNALLY_ISSUED,),
        (
            *_verifications(
                'PyY9W6ikS_voZGQE3i_JGRNPvMUw5o2QNyGxpnRxSoU',
                'y6Df9QsIorwAdC8bsyCBMtlu3HpzPqppgM7syZsBTyo',
            ),
            mx('@', 'eforward1.registrar-servers.com', 10),
            mx('@', 'eforward2.registrar-servers.com', 10),
            mx('@', 'eforward3.registrar-servers.com', 10),
            mx('@', 'eforward4.registrar-servers.com', 15),
            mx('@', 'eforward5.registrar-servers.com', 20),
            txt('@', 'v=spf1 include:spf.efwd.registrar-servers.com ~all', key='spf'),
        ),
    ),
    # jiahui.love's labels: each aliases the zone's apex rather than an
    # anchor, so the apex's records, a served apex's (`_served_apex`),
    # are the one place that says where the zone answers.
    Block(('jiahui.love',), tuple(cname(label, 'jiahui.love') for label in ('www', 'gift', 'ji', 'peifeng'))),
    # CAA: per zone, by who issues for it. One block per issuer set.
    *caa_blocks(ZONE_ISSUERS),
)


#: Both families of a served apex say the same thing to a reader of the
#: Cloudflare dashboard, so they say it in the same words.
SERVED_APEX_COMMENT = "web origin: the balancer's addresses"


def _served_apex(front_records: Iterable[Record]) -> tuple[Record, ...]:
    """The web origin of a zone the cluster answers at its apex: a copy of the address records of `kluster.front`.

    The apex is the one name of a site that no row publishes. Where every other
    name aliases `kluster.front`, the apex carries the types and contents of
    that name's records (dns.md §2), so
    it carries exactly the families the balancer does. It is proxied, as the
    sites behind it are, and its TTL is the edge's. Every other name a site
    there answers at is a row's (`conventions.routes`), which `apps`
    publishes; a label that aliases the apex reaches the Gateway and no route.
    """
    return tuple(
        Record(label='@', type=record.type, content=record.content, comment=SERVED_APEX_COMMENT)
        for record in front_records
    )


def blocks(
    *, anchors: AnchorAddresses, hosts: Iterable[conventions.hosts.HostEntry] | None = None
) -> tuple[Block, ...]:
    """The base census, with the cluster's front, the home site's front, the served apexes and the declared hosts.

    The served apexes are those the exposure census's `Apex` rows name, so a
    row is what addresses its zones' apexes at the balancer, and no apex is
    addressed there without one. `hosts` defaults to `conventions.hosts.HOSTS`
    read at the call.
    """
    cluster_front = _cluster_front(anchors)
    return (
        *BASE_RECORDS,
        Block(conventions.routes.apex_zones(), _served_apex(cluster_front)),
        Block(conventions.PRIMARY_ONLY, cluster_front),
        Block((conventions.FRONT_HOME.zone,), _home_front()),
        Block((conventions.ZONE_SHORT,), _hosts(hosts)),
    )
