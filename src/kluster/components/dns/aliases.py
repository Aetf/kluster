"""Host aliases, reserved names, and transitional rewrites for retiring `home.arpa` names.

Data in the `dns` program's own area, since nothing else reads it, rendered
into the resolvers' rule list (`rewrites.user_rules`) beside the census-derived
blocks:

-   **Host aliases** (`HOST_ALIASES`, `host_alias_rewrites`): short labels
    (`nas`, `nas.h.ucw.phd`) answered directly as their target declared host.
    Direct answers rather than CNAMEs because AdGuard Home resolves a CNAME
    target upstream without re-applying its own user rules.
-   **Reserved names** (`RESERVED_LABELS`): labels (`wpad`, `wpad.h.ucw.phd`)
    answered `NXDOMAIN` so no LAN or IoT device can claim them under
    `HOSTS_ZONE`.
-   **Transitional rows** (`transitional_rewrites`): retiring `home.arpa` and
    `iot.home.arpa` names kept during the move to `HOSTS_ZONE`, deleted once
    clients move off `home.arpa` (`s95d.iot.home.arpa` staying until the
    television's remote is set up again). Declared-host old names answer
    directly as their declared host; bare-route and legacy-vhost search-domain
    names keep their retiring `.home.arpa` spelling; undeclared devices CNAME
    to `<device>.h.ucw.phd`, which the resolvers forward to the gateway's own
    resolver.
"""

from __future__ import annotations

from collections.abc import Iterable
from ipaddress import IPv4Network

from kluster import conventions
from kluster.components.dns.rewrites import Rewrite, host_answer_rewrites, host_names

__all__ = (
    'HOST_ALIASES',
    'RESERVED_LABELS',
    'TRANSITIONAL_DEVICE_CNAMES',
    'TRANSITIONAL_HOST_NAMES',
    'host_alias_rewrites',
    'transitional_rewrites',
)

#: Permanent host aliases: short labels answered identically to their target
#: declared host, bare and under `HOSTS_ZONE`.
HOST_ALIASES: tuple[tuple[str, conventions.hosts.HostEntry], ...] = (
    # The NAS is the homelab host.
    ('nas', conventions.hosts.HOMELAB),
)

#: Labels reserved under `HOSTS_ZONE` (and bare) with `NXDOMAIN` so no device
#: lease can claim them (declarative/dns.md §3).
RESERVED_LABELS: tuple[str, ...] = ('wpad',)

#: Transitional old names for declared hosts: answered directly as the host so
#: split-by-asker and dual-A answers apply (AdGuard does not re-apply user
#: rules to CNAME targets).
TRANSITIONAL_HOST_NAMES: tuple[tuple[str, conventions.hosts.HostEntry], ...] = (
    ('aetf-arch-homelab.home.arpa', conventions.hosts.HOMELAB),
    ('homeassistant.iot.home.arpa', conventions.hosts.HAOS),
    ('dmse.home.arpa', conventions.hosts.GATEWAY),
    ('nas.home.arpa', conventions.hosts.HOMELAB),
)

#: Transitional old names for undeclared devices: CNAMEs to `<device>.h.ucw.phd`,
#: resolved upstream through the gateway's resolver.
TRANSITIONAL_DEVICE_CNAMES: tuple[Rewrite, ...] = (
    Rewrite(domain='rpi.iot.home.arpa', answer=f'rpi.{conventions.HOSTS_ZONE}'),
    Rewrite(domain='qidi-plus4.iot.home.arpa', answer=f'qidi-plus4.{conventions.HOSTS_ZONE}'),
    # The television, under the name its remote's app was set up with.
    Rewrite(domain='s95d.iot.home.arpa', answer=f'samsung.{conventions.HOSTS_ZONE}'),
    Rewrite(domain='ups.home.arpa', answer=f'ups.{conventions.HOSTS_ZONE}'),
    Rewrite(domain='aetf-arch-xps.home.arpa', answer=f'aetf-arch-xps.{conventions.HOSTS_ZONE}'),
)

_RETIRING_ZONE = 'home.arpa'


def host_alias_rewrites(*, overlay_subnet: IPv4Network) -> tuple[Rewrite, ...]:
    """Direct rewrites for every permanent host alias, bare and under `HOSTS_ZONE`."""
    emitted: list[Rewrite] = []
    for label, target in HOST_ALIASES:
        emitted.extend(host_answer_rewrites(host_names(label), target, overlay_subnet=overlay_subnet))
    return tuple(emitted)


def transitional_rewrites(
    exposures: Iterable[conventions.routes.Exposure],
    legacy: Iterable[conventions.gateway.LegacyVhost],
    proxy: conventions.gateway.BridgedService,
    *,
    overlay_subnet: IPv4Network,
) -> tuple[Rewrite, ...]:
    """Transitional rows keeping retiring `home.arpa` names resolving during the move to `HOSTS_ZONE`."""
    routes = conventions.routes
    vip = conventions.LAN_POOL.default_vip
    emitted: list[Rewrite] = []

    for old_name, target in TRANSITIONAL_HOST_NAMES:
        emitted.extend(host_answer_rewrites((old_name,), target, overlay_subnet=overlay_subnet))

    bare_hosts: dict[str, None] = {}
    for exposure in exposures:
        for row in exposure.routes:
            if isinstance(row, routes.Route) and isinstance(row.lan, routes.Bare):
                _ = bare_hosts.setdefault(row.host, None)
    for host in bare_hosts:
        domain = f'{host}.{_RETIRING_ZONE}'
        emitted.append(Rewrite(domain=domain, answer=vip.v4))
        emitted.append(Rewrite(domain=domain, answer=vip.v6))

    for vhost in legacy:
        if vhost.bare_name:
            emitted.append(Rewrite(domain=f'{vhost.label}.{_RETIRING_ZONE}', answer=proxy.address))

    emitted.extend(TRANSITIONAL_DEVICE_CNAMES)
    return tuple(emitted)
