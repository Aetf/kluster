"""The rule list both resolvers answer from: its rows, the derivations that produce them, and the one rendering.

Three things, in the order a reader meets them: the rows (`Rewrite`, a name, its
answer and optional `ClientScope`; `Nxdomain`, a name answered `NXDOMAIN`;
`Blocklist`, a client and the hosts it may not resolve), the derivations that
turn a census into rows, and `user_rules`, which renders blocks of rows into
the list each instance's `AdGuardConfiguration` owns whole
(`kluster.providers.adguard`). The list is the instances' only source of rules,
so it is generated and never typed: a line in it that this module did not
render was typed by hand, and a refresh reports it as drift.

The censuses the derivations read are conventions -- the exposures, the
declared hosts, the overlay roster, the gateway's own names, the legacy vhosts
-- because more than one program reads each. The derivations are not: only
`dns` turns a census into rules, so they live beside the component that
declares them, and each takes its census as a parameter rather than reaching
for it.

**The rendering rules are the function's, not a row's** (`user_rules`):

-   **Every rewrite and NXDOMAIN takes the exact anchor, `|name^`.** It matches
    the name and nothing under it, so a bare label answers for itself and not
    for a top-level domain of the same spelling.
-   **The record type is the answer's**: A for an IPv4 address, AAAA for an
    IPv6 one, CNAME for a name, in the long form
    `$dnsrewrite=NOERROR;<type>;<value>`, with `,client=<cidr>` or
    `,client=~<cidr>` when the row carries a `ClientScope`. An `Nxdomain` row
    renders as `$dnsrewrite=NXDOMAIN`.
-   **No rule narrows the query type.** A rewrite then answers every type for
    its name, the declared one with its record and every other with `NOERROR`
    and no record, so no query for a rewritten name leaves the instance: an
    HTTPS query never fetches the public record's address hints, and no
    upstream NXDOMAIN reaches a stub that would cache it for the whole name.
-   **A blocking rule keeps the subtree form, `||host^`**, and names the one
    client it applies to.
-   **A name is answered by one block.** The blocks are derived from different
    censuses, so the rendering is the one place their names meet, and a name
    that rows of a second block answer too is refused there, whether or not the
    answers agree (dns.md §3). An `Nxdomain` row also refuses any sibling rule
    for its name within the same block.

**A rewrite answers with an address, or with a name under `HOSTS_ZONE`.** That
is `Rewrite.answer`'s type and its construction check, not a convention anyone
keeps. An instance resolves a CNAME's target upstream without applying its own
rules to it again, so the target must be a name the gateway's resolver answers
(dns.md §4 item 1), never one a sibling rule answers: a target outside
`HOSTS_ZONE` cannot be built, and `user_rules` refuses any CNAME whose target
another rule in the list answers (whether a `Rewrite` or an `Nxdomain`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address
from typing import Literal

from kluster import conventions
from kluster.components.dns.base import overlay_label
from kluster.providers.adguard import Client

__all__ = (
    'HEADER',
    'Blocklist',
    'ClientScope',
    'Nxdomain',
    'Rewrite',
    'RuleBlock',
    'blocklist_clients',
    'gateway_rewrites',
    'host_answer_rewrites',
    'host_names',
    'host_rewrites',
    'legacy_vhost_rewrites',
    'overlay_rewrites',
    'reserved_nxdomain',
    'rewrites',
    'user_rules',
)

#: The first line of every list, so whoever opens the instance's UI reads why
#: an edit there does not last.
HEADER = "! Declared by the dns stack: an edit made here is drift, and the stack's next write of this list replaces it."

#: A name as a rule can carry it: dot-separated hostname labels, one of them at
#: least, lowercase. Nothing that would end the rule's pattern early -- `^`,
#: `$`, `|`, whitespace -- can appear in one.
_NAME = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*')

#: A client name `$client=` takes unquoted.
_CLIENT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')


def host_names(label: str) -> tuple[str, str]:
    """The two spellings a home or tunnel client asks for a bare label under: the label, and `<label>.h.ucw.phd`."""
    return (label, f'{label}.{conventions.HOSTS_ZONE}')


@dataclass(frozen=True)
class ClientScope:
    """Which clients a rewrite matches: inside `network`, or every client outside it."""

    network: IPv4Network
    negated: bool = False

    def render(self) -> str:
        """The `client=` modifier fragment appended after `$dnsrewrite=`."""
        return f'client={"~" if self.negated else ""}{self.network}'


@dataclass(frozen=True)
class Rewrite:
    """One name, what a client resolving it through an instance is answered with, and an optional client scope."""

    domain: str
    answer: IPv4Address | IPv6Address | str
    """An address, whose family is the record type, or a name under `HOSTS_ZONE`, answered as a CNAME."""
    scope: ClientScope | None = None
    """Optional client network scope; `None` matches every client."""

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.domain):
            raise ValueError(f'{self.domain!r} is not a name a rule can match')
        if isinstance(self.answer, str) and not (
            _NAME.fullmatch(self.answer) and self.answer.endswith(f'.{conventions.HOSTS_ZONE}')
        ):
            raise ValueError(
                f'{self.domain} would answer with {self.answer!r}, which is not a name under '
                f"{conventions.HOSTS_ZONE}: an instance resolves a CNAME's target upstream, and only the "
                "gateway's resolver answers the hosts' zone"
            )

    @property
    def record_type(self) -> Literal['A', 'AAAA', 'CNAME']:
        if isinstance(self.answer, str):
            return 'CNAME'
        return 'A' if self.answer.version == 4 else 'AAAA'


@dataclass(frozen=True)
class Nxdomain:
    """One name answered `NXDOMAIN` for every query type so no device can claim it."""

    domain: str

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.domain):
            raise ValueError(f'{self.domain!r} is not a name a rule can match')


@dataclass(frozen=True)
class Blocklist:
    """Hosts one client may not resolve, and the client itself, which the instance must hold for the rules to match.

    One structure, so a rule can name no client the instance lacks: the client
    set the instances hold is drawn from these rows (`blocklist_clients`).
    """

    client: Client
    hosts: tuple[str, ...]

    def __post_init__(self) -> None:
        if not _CLIENT_NAME.fullmatch(self.client['name']):
            raise ValueError(f'client name {self.client["name"]!r} is not a bare token `$client=` takes unquoted')
        if not self.hosts:
            raise ValueError(f'the blocklist for {self.client["name"]} holds no host')
        for host in self.hosts:
            if not _NAME.fullmatch(host):
                raise ValueError(f'{host!r} is not a name a rule can match')


@dataclass(frozen=True)
class RuleBlock:
    """Rows that come from one source, rendered together under a comment naming it."""

    source: str
    rows: tuple[Rewrite | Nxdomain | Blocklist, ...]

    def __post_init__(self) -> None:
        if '\n' in self.source or '\r' in self.source:
            raise ValueError(f'the source {self.source!r} would render as more than one line')


def user_rules(blocks: Iterable[RuleBlock]) -> tuple[str, ...]:
    """The whole list, in a fixed order: the header, then each block under a `!` comment naming its source.

    Every rendering rule in the module docstring is applied here and only here,
    so the same rows render the same list on every run. A rewrite or NXDOMAIN
    whose name a row of an earlier block answers is refused, naming it and both
    blocks; rows of one block may share a name (as a name's two address
    families or split client scopes do), except an `Nxdomain` row, which stands
    alone for its name. A CNAME rewrite whose target any `Rewrite` or `Nxdomain`
    row in the list answers is also refused.
    """
    rendered = [HEADER]
    answered: dict[str, tuple[int, str, bool]] = {}
    cnames: list[tuple[str, str, str]] = []
    for position, block in enumerate(blocks):
        rendered.append(f'! {block.source}')
        for row in block.rows:
            if isinstance(row, Rewrite | Nxdomain):
                is_nxdomain = isinstance(row, Nxdomain)
                existing = answered.get(row.domain)
                if existing is not None:
                    first, source, was_nxdomain = existing
                    if first != position:
                        raise ValueError(
                            f'{row.domain} is answered by two blocks, {source!r} and {block.source!r}: '
                            'a name has one source'
                        )
                    if is_nxdomain or was_nxdomain:
                        raise ValueError(
                            f'{row.domain} carries an NXDOMAIN rule beside another answer in {block.source!r}'
                        )
                else:
                    answered[row.domain] = (position, block.source, is_nxdomain)
                if isinstance(row, Nxdomain):
                    rendered.append(f'|{row.domain}^$dnsrewrite=NXDOMAIN')
                else:
                    if isinstance(row.answer, str):
                        cnames.append((row.domain, row.answer, block.source))
                    rule = f'|{row.domain}^$dnsrewrite=NOERROR;{row.record_type};{row.answer}'
                    if row.scope is not None:
                        rule = f'{rule},{row.scope.render()}'
                    rendered.append(rule)
            else:
                rendered.extend(f'||{host}^$client={row.client["name"]}' for host in row.hosts)
    for domain, target, source in cnames:
        if target in answered:
            _, target_source, _ = answered[target]
            raise ValueError(
                f'{domain} in {source!r} aliases {target}, which {target_source!r} already answers: '
                "an instance resolves a CNAME's target upstream without applying its own rules again"
            )
    return tuple(rendered)


def blocklist_clients(blocks: Iterable[RuleBlock]) -> tuple[Client, ...]:
    """The clients the blocklist rows name, each once, in the order the rows name them."""
    clients: dict[str, Client] = {}
    for block in blocks:
        for row in block.rows:
            if isinstance(row, Blocklist):
                _ = clients.setdefault(row.client['name'], row.client)
    return tuple(clients.values())


def rewrites(exposures: Iterable[conventions.routes.Exposure]) -> tuple[Rewrite, ...]:
    """The split-horizon rewrites the census implies, one per name per family.

    Each row's home side decides its answer: a row on `lan` is rewritten to
    the LAN VIP and one on `media` to the media VIP, a `Route` in every zone
    it is published in and a `Passthrough` or a `PortRedirect` in the primary;
    `Bare` adds the bare label and `<label>.h.ucw.phd`, which a client using
    the home or tunnel search domain asks for (`host_names`). The client sends
    the bare label as its `Host`, and `lan-gw` redirects that bare label to the
    full name.
    A raw port's `Vip` rewrites its host in the primary to its Gateway's
    VIP, and a heard side has no host to rewrite. A name published nowhere
    else is rewritten all the same, since a home-only name resolves for a
    home client alone.

    **A held row publishes no rewrite** (rfc-008 §3.3), and neither does a
    raw port's VIP host that a held row shares: the name resolves where the
    legacy VPS publishes it until the cut. Rows that share a host publish one
    rewrite, which the census invariants hold to one answer.

    Both address families are emitted. An instance answers the other family
    of a rewritten name with an empty response, not with the public one, so a
    v4-only row would leave the name with no IPv6 address for a home client
    at all; the v6 row gives it the VIP's ULA, which a client may dial first
    (architecture.md §1.3). The only answers this can produce are the two
    VIPs, so the addresses are the site's own and the gateway resolves them
    without help.
    """
    census = tuple(exposures)
    held = {(name, zone) for exposure in census for name, zone in _held_names(exposure)}
    answers: dict[str, conventions.Vip] = {}
    for exposure in census:
        for domain, vip in _answers(exposure):
            if domain not in held:
                _ = answers.setdefault(_fqdn(*domain), vip)
    return tuple(
        Rewrite(domain=domain, answer=answer) for domain, vip in answers.items() for answer in (vip.v4, vip.v6)
    )


def _fqdn(host: str, zone: str | None) -> str:
    """The name a rewrite answers for: the host in its zone, or a bare name as it is."""
    return host if zone is None else f'{host}.{zone}'


def _held_names(exposure: conventions.routes.Exposure) -> Iterable[tuple[str, str]]:
    """Every name a held row of the exposure stands on, in each zone it names."""
    routes = conventions.routes
    for row in exposure.routes:
        if isinstance(row, routes.Held):
            yield from ((row.row.host, zone) for zone in row.row.zones)
    for port in exposure.ports:
        if isinstance(port.internet, routes.Balancer):
            for host in port.internet.hosts:
                if isinstance(host, routes.Held):
                    yield (host.row.label, conventions.ZONE_PRIMARY)


def _answers(exposure: conventions.routes.Exposure) -> Iterable[tuple[tuple[str, str | None], conventions.Vip]]:
    """Each name an exposure's unheld rows rewrite, as host and zone (`None` for a bare name, which is whole), with its VIP."""
    routes = conventions.routes
    pool = conventions.LAN_POOL
    for row in exposure.routes:
        if isinstance(row, routes.Held | routes.Apex):
            continue
        vip = pool.default_vip if row.lan is not None else pool.media_vip if row.media is not None else None
        if vip is None:
            continue
        yield from (((row.host, zone), vip) for zone in row.zones)
        if isinstance(row.lan, routes.Bare):
            yield from (((name, None), vip) for name in host_names(row.host))
    for port in exposure.ports:
        for side, vip in ((port.lan, pool.default_vip), (port.media, pool.media_vip)):
            if isinstance(side, routes.Vip):
                yield ((side.host, conventions.ZONE_PRIMARY), vip)


def host_answer_rewrites(
    domains: Iterable[str],
    host: conventions.hosts.HostEntry,
    *,
    overlay_subnet: IPv4Network,
) -> tuple[Rewrite, ...]:
    """The rewrite rows that answer `domains` for one declared host.

    A `Host` on the overlay splits by asker network: outside `overlay_subnet`
    it answers with its home IPv4 and ULA, and inside `overlay_subnet` it
    answers with its overlay IPv4 alone (so AAAA returns empty `NOERROR`). A
    `Host` that is no member answers every client with its home IPv4 and ULA
    unscoped. A `RoamingHost` splits as a member does: outside
    `overlay_subnet` it answers with its home IPv4 addresses in declared order
    followed by its overlay IPv4 fallback (and no ULA), and inside
    `overlay_subnet` it answers with its overlay IPv4 alone.
    An `UplinkHost` answers every client with its site IPv4 unscoped (and
    empty `NOERROR` for AAAA). A `FixedHost` answers every client with its
    ordered IPv4 addresses unscoped.
    """
    emitted: list[Rewrite] = []
    outside = ClientScope(overlay_subnet, negated=True)
    inside = ClientScope(overlay_subnet)
    if isinstance(host, conventions.hosts.Host):
        home = None if host.overlay is None else outside
        for domain in domains:
            emitted.append(Rewrite(domain=domain, answer=host.at.v4, scope=home))
            emitted.append(Rewrite(domain=domain, answer=host.at.v6, scope=home))
            if host.overlay is not None:
                emitted.append(Rewrite(domain=domain, answer=host.overlay.address, scope=inside))
    elif isinstance(host, conventions.hosts.RoamingHost):
        for domain in domains:
            emitted.extend(Rewrite(domain=domain, answer=device.v4, scope=outside) for device in host.home)
            emitted.append(Rewrite(domain=domain, answer=host.overlay.address, scope=outside))
            emitted.append(Rewrite(domain=domain, answer=host.overlay.address, scope=inside))
    elif isinstance(host, conventions.hosts.UplinkHost):
        for domain in domains:
            emitted.append(Rewrite(domain=domain, answer=host.at.v4))
    else:
        for domain in domains:
            emitted.extend(Rewrite(domain=domain, answer=address) for address in host.addresses)
    return tuple(emitted)


def host_rewrites(
    hosts: Iterable[conventions.hosts.HostEntry],
    *,
    overlay_subnet: IPv4Network,
) -> tuple[Rewrite, ...]:
    """The rewrites for every declared host, under both its bare label and `<label>.h.ucw.phd`.

    Restricting domains through `host_names(entry.label)` keeps an
    `UplinkHost`'s public name (`<label>.wan.ucw.phd`) unrewritten so public
    CNAME chains targeting it stay consistent across all resolvers.
    """
    emitted: list[Rewrite] = []
    for entry in conventions.hosts.validated(hosts):
        emitted.extend(host_answer_rewrites(host_names(entry.label), entry, overlay_subnet=overlay_subnet))
    return tuple(emitted)


def reserved_nxdomain(labels: Iterable[str]) -> tuple[Nxdomain, ...]:
    """`NXDOMAIN` rules for each reserved label, bare and under `HOSTS_ZONE`."""
    return tuple(Nxdomain(name) for label in labels for name in host_names(label))


def overlay_rewrites(roster: Iterable[conventions.overlay.RosterEntry]) -> tuple[Rewrite, ...]:
    """One rewrite per overlay member: its name in the overlay host block, its overlay address.

    The name and the address are the pair the overlay host block publishes for
    the same entry (`base.overlay_records`), so a client gets one answer for an
    overlay name whichever path it takes: alice and bob answer it from here, and
    every other resolver from the public record. The name is the block's, the
    member's label under `conventions.OVERLAY_ZONE`, the one zone the block is
    published in; a device that holds the overlay's tunnel and applies its
    resolver asks alice and bob for it as a home client does
    (physical/gateway.md §2.7).

    One family, where `rewrites` emits two: the overlay is IPv4-only, a roster
    address is an `IPv4Address` by type, and an A rewrite answers AAAA with an
    empty `NOERROR` -- which is what the A-only public record produces too.
    The answer is the member's own address and never a LAN VIP: these names
    are hosts, not routes.
    """
    return tuple(
        Rewrite(
            domain=f'{overlay_label(entry.name)}.{conventions.OVERLAY_ZONE}',
            answer=entry.address,
        )
        for entry in roster
    )


def gateway_rewrites(
    controller: str,
    resolvers: Iterable[conventions.gateway.BridgedService],
    proxy: conventions.gateway.BridgedService,
) -> tuple[Rewrite, ...]:
    """The names the gateway's proxy serves of its own: the controller console's, and each resolver's interface.

    They are names in the primary zone that no public resolver answers (dns.md
    §4 item 4), so this is what makes them resolve on the LAN at all, and the
    answer is the proxy's address, which serves them.
    """
    names = (controller, *(resolver.vhost for resolver in resolvers if resolver.vhost is not None))
    return tuple(Rewrite(domain=name, answer=proxy.address) for name in names)


def legacy_vhost_rewrites(
    legacy: Iterable[conventions.gateway.LegacyVhost], proxy: conventions.gateway.BridgedService
) -> tuple[Rewrite, ...]:
    """The names the proxy still serves under the retiring zone, each answered at the proxy's address.

    One rule per row, for its name under the zone. A row the proxy also
    answers bare gets two more: the label alone, for a client that asks for
    it, and the label under `HOSTS_ZONE`, for one that appends the search
    domain first. Either way the client sends the bare label as its `Host`,
    which the proxy's redirect answers. A rule leaves with its row
    (physical/gateway.md §1.5).
    """
    emitted: list[Rewrite] = []
    for row in legacy:
        names = (row.host, *host_names(row.label)) if row.bare_name else (row.host,)
        emitted.extend(Rewrite(domain=name, answer=proxy.address) for name in names)
    return tuple(emitted)
