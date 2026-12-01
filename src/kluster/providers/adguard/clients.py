"""The `clients` section: an instance's persistent clients, as a set keyed by name.

**A client is the API's own client object**, as `GET /control/clients` reports
it under `clients`. What the instance generates or measures is not read: the
runtime clients under `auto_clients`, `supported_tags`, a client's stored UID
and its WHOIS data, and the deprecated `safesearch_enabled`, which repeats
`safe_search.enabled`.

**The normal form is the declared keys, in name order, with each client's
identifiers and tags sorted.** The instance reports a client's identifiers
grouped by kind, each kind sorted, so a declaration's own order is not drift;
it reports an identifier in its own spelling -- a MAC address in lowercase,
colon-separated -- so a declaration spelled otherwise reads as drift on every
refreshing preview, and is declared the instance's way.

**Each endpoint addresses one client, so the write reconciles** against what
was read:

1.  `POST /control/clients/delete` first, for a name nothing declares, since
    an add or an update whose name or identifiers clash with another client's
    is refused.
2.  `POST /control/clients/update` for a changed client. It is whole-object:
    the instance rebuilds the client from the body alone, so a flag left out
    becomes false, and keeps the stored UID. So every field is sent. A client
    that only gives up identifiers is updated before the rest, so an
    identifier moving to another declared client is free by the time that
    client is written; two clients swapping identifiers is still refused.
3.  `POST /control/clients/add` last.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import Api, Get
from kluster.providers.adguard.filtering import SafeSearch, safe_search

__all__ = ('CLIENTS', 'AdGuardClientsProvider', 'Client', 'clients', 'read', 'write')

#: The persistent clients.
CLIENTS = 'clients'


class Client(TypedDict):
    """A persistent client, in `/control/clients`' own names."""

    name: str
    #: Addresses, subnets, MAC addresses and ClientIDs, each spelled as the
    #: instance reports it.
    ids: list[str]
    tags: list[str]
    upstreams: list[str]
    use_global_settings: bool
    filtering_enabled: bool
    parental_enabled: bool
    safebrowsing_enabled: bool
    safe_search: SafeSearch
    use_global_blocked_services: bool
    blocked_services: list[str]
    #: The instance's weekly schedule object, as the `blocked_services` section takes one.
    blocked_services_schedule: dict[str, Any]
    ignore_querylog: bool
    ignore_statistics: bool
    upstreams_cache_enabled: bool
    upstreams_cache_size: int


_KEYS = sorted(Client.__required_keys__)


def read(get: Get) -> dict[str, Any]:
    return {CLIENTS: cast('Mapping[str, Any]', get('clients')).get('clients')}


def _client(value: Any) -> dict[str, Any]:
    held = cast('Mapping[str, Any]', value)
    normal = {key: held.get(key) for key in _KEYS}
    normal['ids'] = sorted(normal['ids'] or [])
    normal['tags'] = sorted(normal['tags'] or [])
    normal['upstreams'] = list(normal['upstreams'] or [])
    normal['blocked_services'] = list(normal['blocked_services'] or [])
    normal['safe_search'] = safe_search(normal['safe_search'])
    return normal


def clients(value: Any) -> list[dict[str, Any]]:
    return sorted((_client(each) for each in cast('Sequence[Any]', value or [])), key=lambda each: str(each['name']))


def write(api: Api, declared: Mapping[str, Any], held: Mapping[str, Any]) -> None:
    live = {str(client['name']): client for client in cast('list[dict[str, Any]]', held[CLIENTS])}
    wanted = {str(client['name']): client for client in cast('list[dict[str, Any]]', declared[CLIENTS])}
    for name in live:
        if name not in wanted:
            api.post('clients/delete', {'name': name})
    changed = [(name, client) for name, client in wanted.items() if name in live and live[name] != client]
    changed.sort(key=lambda pair: not set(pair[1]['ids']) <= set(live[pair[0]]['ids']))
    for name, client in changed:
        api.post('clients/update', {'name': name, 'data': client})
    for name, client in wanted.items():
        if name not in live:
            api.post('clients/add', client)


class AdGuardClientsProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
