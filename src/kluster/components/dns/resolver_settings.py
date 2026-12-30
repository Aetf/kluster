"""What both resolvers are configured with beyond the rule list, and the one function that assembles the whole.

Data in the `dns` program's own area, since no other program reads it, in the
administration API's own names (`kluster.providers.adguard`), so a value here
reads the way the instance reports it. Each value is the one the instances
answer with, apart from the rule list, which is rendered, and the PS4's
addresses, which are read from `conventions.PS4`. `LISTEN` is not part of the
configuration: only an instance's first run takes it, so the program hands it to
each component beside the configuration.

**One value is the program's to hand in, not this module's to know**: the
address of the gateway's own resolver, which is the container VLAN's gateway, a
fact of the site that `physical` reads as well, for the resolver the proxy asks.
It arrives as `configuration`'s parameter. The zones forwarded to it are this
module's, since nothing but this program reads them.
"""

from __future__ import annotations

from collections.abc import Sequence
from ipaddress import IPv4Address

from kluster import conventions
from kluster.components.dns.rewrites import Blocked, RuleBlock, user_rules
from kluster.providers.adguard import (
    AccessLists,
    BlockedServices,
    Client,
    Configuration,
    DnsSettings,
    FilteringSwitch,
    FilterList,
    Listen,
    QueryLogConfig,
    SafeSearch,
    StatsConfig,
    Switch,
)

__all__ = (
    'ACCESS',
    'BLOCKED_SERVICES',
    'BOOTSTRAP',
    'CLIENTS',
    'DNS_PORT',
    'FILTERING',
    'FILTERS',
    'FILTER_INTERVAL',
    'FORWARDED_ZONES',
    'HOSTS_ZONE_COMMENT',
    'LISTEN',
    'PARENTAL',
    'QUERYLOG',
    'REVERSE_ZONES_COMMENT',
    'SAFEBROWSING',
    'SAFE_SEARCH',
    'SONY_NAMES',
    'STATS',
    'UPSTREAMS',
    'UPSTREAMS_COMMENT',
    'configuration',
    'dns_settings',
    'upstream_dns',
)

#: The port each instance answers DNS on, every address of the machine.
DNS_PORT = 53

#: Where the first-run setup binds an instance: its interface on every address
#: at the port the proxy, the flow rule and the `dns` stack's own endpoint all
#: meet on, and DNS on every address, both families included.
LISTEN: Listen = {
    'web': {'ip': '0.0.0.0', 'port': conventions.gateway.ADGUARD_API_PORT},
    'dns': {'ip': '0.0.0.0', 'port': DNS_PORT},
}

#: The public resolvers for every name outside the forwarded zones, over TLS,
#: each run by a different operator so that no single one's outage is the LAN's.
UPSTREAMS = ('tls://dns.quad9.net', 'tls://dns.google', 'tls://one.one.one.one')

#: The zones every instance forwards to the gateway's own resolver instead: the
#: hosts' zone (`h.ucw.phd`), whose undeclared names that resolver derives from
#: its leases (dns.md §4 item 1), and the reverse zones of the private ranges
#: every network of this site is numbered from. No public resolver answers any
#: of them, so an instance that sent them to `UPSTREAMS` would answer no
#: device's name and no site address's pointer.
FORWARDED_ZONES = (conventions.HOSTS_ZONE, '10.in-addr.arpa', '168.192.in-addr.arpa')

#: The plain resolvers the upstreams' own names are looked up through.
BOOTSTRAP = ('9.9.9.10', '149.112.112.10', '2620:fe::10', '2620:fe::fe:10')

#: Hours between filter-list refreshes.
FILTER_INTERVAL = 24

#: A day, in the milliseconds the log settings are written in.
_DAY = 24 * 60 * 60 * 1000

#: The block lists, in the order the instances hold them, each downloaded by the
#: instance itself. All but the last are lists of AdGuard's own registry, which
#: hold for every client. The last is the gateway's proxy's, whose every line
#: names the PS4's addresses (physical/gateway.md §1.7), since an instance has no
#: setting that keeps a downloaded list to one client.
FILTERS: tuple[FilterList, ...] = (
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt',
        'name': 'AdGuard DNS filter',
        'enabled': True,
    },
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_2.txt',
        'name': 'AdAway Default Blocklist',
        'enabled': True,
    },
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_59.txt',
        'name': 'AdGuard DNS Popup Hosts filter',
        'enabled': False,
    },
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_34.txt',
        'name': "HaGeZi's Normal Blocklist",
        'enabled': True,
    },
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_60.txt',
        'name': "HaGeZi's Xiaomi Tracker Blocklist",
        'enabled': True,
    },
    {
        'url': 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_21.txt',
        'name': 'CHN: anti-AD',
        'enabled': False,
    },
    {
        'url': conventions.gateway.SONY_LIST_URL,
        'name': "Sony's names, for the PS4 alone",
        'enabled': True,
    },
)

FILTERING: FilteringSwitch = {'enabled': True, 'interval': FILTER_INTERVAL}

#: Off, and so is parental control: the lists above are the blocking.
SAFEBROWSING: Switch = {'enabled': False}
PARENTAL: Switch = {'enabled': False}

#: Off, with every engine selected for when it is turned on.
SAFE_SEARCH: SafeSearch = {
    'enabled': False,
    'bing': True,
    'duckduckgo': True,
    'ecosia': True,
    'google': True,
    'pixabay': True,
    'yandex': True,
    'youtube': True,
}

#: No service blocked, on a schedule in the machine's own zone.
BLOCKED_SERVICES: BlockedServices = {'ids': [], 'schedule': {'time_zone': 'Local'}}

#: The clients the instances know by name: the PS4, by the addresses held for its
#: interfaces, since an instance sees no MAC address of a client on another
#: network. AdGuard Home's own `playstation` service is blocked for it at every
#: hour, for the names that the proxy's list does not hold, `gaikai.com` among
#: them. That list needs no client declared: its lines name the addresses.
CLIENTS: tuple[Client, ...] = (
    {
        'name': 'PS4',
        'ids': [str(interface.v4) for interface in conventions.PS4],
        'tags': ['device_gameconsole'],
        'upstreams': [],
        'use_global_settings': True,
        'filtering_enabled': False,
        'parental_enabled': False,
        'safebrowsing_enabled': False,
        'safe_search': SAFE_SEARCH,
        'use_global_blocked_services': False,
        'blocked_services': ['playstation'],
        'blocked_services_schedule': {'time_zone': 'Local'},
        'ignore_querylog': False,
        'ignore_statistics': False,
        'upstreams_cache_enabled': False,
        'upstreams_cache_size': 0,
    },
)

#: Names of Sony's known to be missing from the proxy's list and from the
#: `playstation` service, blocked for the PS4 by rules of our own. Some of the
#: console's updates are served from under `playstation.org`; `sonymusic.com` and
#: `sony.jp` are sites of Sony's. A row goes once the list holds its name. This,
#: on the homelab host, prints a line for each that it holds:
#: `curl -sS --noproxy '*' http://10.0.5.180/sony.txt | grep -E '^..(playstation.org|sonymusic.com|sony.jp)\^'`
SONY_NAMES = tuple(
    Blocked(name, clients=tuple(interface.v4 for interface in conventions.PS4))
    for name in ('playstation.org', 'sonymusic.com', 'sony.jp')
)

#: No client allowed or refused by address; the three names that report the
#: server's own version and identity are not answered.
ACCESS: AccessLists = {
    'allowed_clients': [],
    'disallowed_clients': [],
    'blocked_hosts': ['version.bind', 'id.server', 'hostname.bind'],
}

#: Ninety days of query log, with clients' addresses kept, and as long a window
#: of statistics.
QUERYLOG: QueryLogConfig = {
    'enabled': True,
    'interval': 90 * _DAY,
    'anonymize_client_ip': False,
    'ignored': [],
    'ignored_enabled': False,
}
STATS: StatsConfig = {'enabled': True, 'interval': 90 * _DAY, 'ignored': [], 'ignored_enabled': False}


#: The comment lines of the upstream list, as the instances hold them: one
#: above the hosts' zone line, one above the reverse zones' lines, one above
#: `UPSTREAMS`. The instance keeps a `#` line in the list and reports it back,
#: so they are declared like any other line of it.
HOSTS_ZONE_COMMENT = f'# Forward .{conventions.HOSTS_ZONE} queries to the DMSE'
REVERSE_ZONES_COMMENT = '# Forward Reverse DNS (IP-to-Name) for 10.x.x.x'
UPSTREAMS_COMMENT = '# Global DNS servers on the Internet'


def upstream_dns(*, forwarded_zones: Sequence[str], gateway: IPv4Address) -> list[str]:
    """The forwarded zones to the gateway's resolver, the hosts' zone first, then every other name to `UPSTREAMS`."""
    forwards = {zone: f'[/{zone}/]{gateway}' for zone in forwarded_zones}
    reverse = [line for zone, line in forwards.items() if zone.endswith('.in-addr.arpa')]
    hosts_zone = [line for zone, line in forwards.items() if not zone.endswith('.in-addr.arpa')]
    return [
        *((HOSTS_ZONE_COMMENT, *hosts_zone) if hosts_zone else ()),
        *((REVERSE_ZONES_COMMENT, *reverse) if reverse else ()),
        UPSTREAMS_COMMENT,
        *UPSTREAMS,
    ]


def dns_settings(*, gateway: IPv4Address) -> DnsSettings:
    """The DNS server's settings: `FORWARDED_ZONES` to the gateway's resolver, every other name to `UPSTREAMS`.

    The gateway's resolver also answers the pointer lookups for the site's own
    addresses, so it is the private reverse resolver too.
    """
    return {
        'upstream_dns': upstream_dns(forwarded_zones=FORWARDED_ZONES, gateway=gateway),
        'upstream_dns_file': '',
        'bootstrap_dns': list(BOOTSTRAP),
        'fallback_dns': [],
        'upstream_mode': 'load_balance',
        'upstream_timeout': 10,
        'local_ptr_upstreams': [str(gateway)],
        'use_private_ptr_resolvers': True,
        'resolve_clients': True,
        'protection_enabled': True,
        'ratelimit': 20,
        'ratelimit_subnet_len_ipv4': 24,
        'ratelimit_subnet_len_ipv6': 56,
        'ratelimit_whitelist': [],
        'blocking_mode': 'default',
        'blocking_ipv4': '',
        'blocking_ipv6': '',
        'blocked_response_ttl': 10,
        'edns_cs_enabled': False,
        'edns_cs_use_custom': False,
        'edns_cs_custom_ip': '',
        'dnssec_enabled': True,
        'disable_ipv6': False,
        'cache_enabled': True,
        'cache_size': 4194304,
        'cache_ttl_min': 0,
        'cache_ttl_max': 0,
        'cache_optimistic': False,
    }


def configuration(*, blocks: Sequence[RuleBlock], gateway: IPv4Address) -> Configuration:
    """The one configuration both instances are handed: the rule list from `blocks`, the rest here."""
    return {
        'rules': user_rules(blocks),
        'dns': dns_settings(gateway=gateway),
        'access': ACCESS,
        'filtering': FILTERING,
        'safebrowsing': SAFEBROWSING,
        'parental': PARENTAL,
        'safe_search': SAFE_SEARCH,
        'blocked_services': BLOCKED_SERVICES,
        'filters': FILTERS,
        'whitelist_filters': (),
        'clients': CLIENTS,
        'querylog': QUERYLOG,
        'stats': STATS,
    }
