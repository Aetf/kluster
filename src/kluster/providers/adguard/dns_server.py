"""The `dns` and `access` sections: an instance's DNS server settings, its protection switch, and its access lists.

**`dns` is every field `GET /control/dns_info` reports** but the two the
instance computes, `default_local_ptr_upstreams` and
`protection_disabled_until`. Its normal form takes the instance's own readings
as equal to the declaration:

-   `upstream_mode` reads back as `""` for load balancing, which is
    `load_balance`;
-   the blocking addresses count only under the `custom_ip` blocking mode, and
    the EDNS custom address only while `edns_cs_use_custom` is on, since the
    instance takes them only then; otherwise each is `""`.

**Every field but protection goes in one `POST /control/dns_config`.** The
endpoint sets only the fields present, validates the request whole before it
applies any of it, and **restarts the instance's DNS server** for most of them,
so one request is one restart and no half-applied set. Protection goes through
`POST /control/protection`, the one endpoint that also ends a pause the UI set:
`dns_config`'s `protection_enabled` leaves a pause standing, and the instance
reports protection off until it expires, which reads here as drift.

**`access` is the three access lists**, which `POST /control/access/set`
replaces together; an empty one reads back as `null`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypedDict, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import Api, Get

__all__ = (
    'ACCESS',
    'DNS',
    'AccessLists',
    'AdGuardDnsServerProvider',
    'DnsSettings',
    'access',
    'dns',
    'read',
    'write_access',
    'write_dns',
)

#: The DNS server's settings, protection among them.
DNS = 'dns'

#: The access lists.
ACCESS = 'access'

#: The modes `dns_config` accepts for `upstream_mode`, as this provider writes
#: them; the instance also accepts `""`, which it reads as `load_balance`.
UpstreamMode = Literal['load_balance', 'parallel', 'fastest_addr']

#: The modes `dns_config` accepts for `blocking_mode`.
BlockingMode = Literal['default', 'refused', 'nxdomain', 'null_ip', 'custom_ip']


class DnsSettings(TypedDict):
    """The fields of `GET /control/dns_info` an instance is configured with, in its own names."""

    upstream_dns: list[str]
    upstream_dns_file: str
    bootstrap_dns: list[str]
    fallback_dns: list[str]
    upstream_mode: UpstreamMode
    #: In whole seconds.
    upstream_timeout: int
    local_ptr_upstreams: list[str]
    use_private_ptr_resolvers: bool
    #: Whether clients' addresses are resolved to names: the `rdns` runtime source.
    resolve_clients: bool
    protection_enabled: bool
    ratelimit: int
    ratelimit_subnet_len_ipv4: int
    ratelimit_subnet_len_ipv6: int
    ratelimit_whitelist: list[str]
    blocking_mode: BlockingMode
    blocking_ipv4: str
    blocking_ipv6: str
    blocked_response_ttl: int
    edns_cs_enabled: bool
    edns_cs_use_custom: bool
    edns_cs_custom_ip: str
    dnssec_enabled: bool
    disable_ipv6: bool
    cache_enabled: bool
    cache_size: int
    cache_ttl_min: int
    cache_ttl_max: int
    cache_optimistic: bool


class AccessLists(TypedDict):
    """`GET /control/access/list`, whole."""

    allowed_clients: list[str]
    disallowed_clients: list[str]
    blocked_hosts: list[str]


_DNS_KEYS = sorted(DnsSettings.__required_keys__)
_ACCESS_KEYS = sorted(AccessLists.__required_keys__)
_LISTS = ('upstream_dns', 'bootstrap_dns', 'fallback_dns', 'local_ptr_upstreams', 'ratelimit_whitelist')

#: The field that goes through `/control/protection` instead of `dns_config`.
_PROTECTION = 'protection_enabled'


def read(get: Get) -> dict[str, Any]:
    return {DNS: get('dns_info'), ACCESS: get('access/list')}


def dns(value: Any) -> dict[str, Any]:
    held = cast('Mapping[str, Any]', value or {})
    normal = {key: held.get(key) for key in _DNS_KEYS}
    for key in _LISTS:
        normal[key] = list(normal[key] or [])
    if normal['upstream_mode'] == '':
        normal['upstream_mode'] = 'load_balance'
    if normal['blocking_mode'] != 'custom_ip':
        normal['blocking_ipv4'] = normal['blocking_ipv6'] = ''
    if not normal['edns_cs_use_custom']:
        normal['edns_cs_custom_ip'] = ''
    return normal


def access(value: Any) -> dict[str, Any]:
    held = cast('Mapping[str, Any]', value or {})
    return {key: list(held.get(key) or []) for key in _ACCESS_KEYS}


def write_dns(api: Api, declared: Mapping[str, Any], held: Mapping[str, Any]) -> None:
    wanted, have = cast('Mapping[str, Any]', declared[DNS]), cast('Mapping[str, Any]', held[DNS])
    settings = {key: value for key, value in wanted.items() if key != _PROTECTION}
    if settings != {key: value for key, value in have.items() if key != _PROTECTION}:
        api.post('dns_config', settings)
    if wanted[_PROTECTION] != have[_PROTECTION]:
        api.post('protection', {'enabled': wanted[_PROTECTION], 'duration': 0})


def write_access(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.post('access/set', declared[ACCESS])


class AdGuardDnsServerProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
