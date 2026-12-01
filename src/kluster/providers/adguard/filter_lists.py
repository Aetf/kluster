"""The `filters` and `whitelist_filters` sections: the block and allow lists an instance subscribes to.

**The two sections are one set, keyed by URL.** `filters` are block lists and
`whitelist_filters` allow lists, each `{url, name, enabled}` as `GET
/control/filtering/status` reports them; the instance keeps a URL unique across
both. Order is not compared, since matching does not depend on it, so the
normal form of each is its lists in URL order. The instance's own `id`,
`rules_count` and `last_updated` are not read.

**Each endpoint addresses one list, so the write reconciles the two sections
together** against what was read:

1.  `POST /control/filtering/add_url` for a declared URL the instance lacks.
    The instance downloads the list before it stores it and refuses one it
    cannot fetch or that is empty, so the request is given a download's
    timeout. It stores every list enabled, so a list declared disabled is
    added, then disabled.
2.  `POST /control/filtering/set_url` for a present list whose name or switch
    differs: it sets name, URL and switch together, and downloads a list it
    enables, so it too is given a download's timeout.
3.  A list that changes kind is removed from the old one and added to the
    new, the one place a remove comes first, since the URL may be in only one.
4.  `POST /control/filtering/remove_url` for a URL nothing declares, last, so
    replacing one list with another leaves no moment with neither.

An instance's first run leaves two lists of AdGuard's own registry, which a
declaration that names them adopts through step 2.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import DOWNLOAD_TIMEOUT, Api, Get

__all__ = ('ALLOW', 'BLOCK', 'AdGuardFilterListsProvider', 'FilterList', 'lists', 'read', 'write')

#: The block lists.
BLOCK = 'filters'

#: The allow lists.
ALLOW = 'whitelist_filters'


class FilterList(TypedDict):
    url: str
    name: str
    enabled: bool


_KEYS = sorted(FilterList.__required_keys__)


def read(get: Get) -> dict[str, Any]:
    status = cast('Mapping[str, Any]', get('filtering/status'))
    return {BLOCK: status.get(BLOCK), ALLOW: status.get(ALLOW)}


def lists(value: Any) -> list[dict[str, Any]]:
    held = [cast('Mapping[str, Any]', each) for each in cast('Sequence[Any]', value or [])]
    return sorted(({key: each.get(key) for key in _KEYS} for each in held), key=lambda each: str(each['url']))


def write(api: Api, declared: Mapping[str, Any], held: Mapping[str, Any]) -> None:
    def by_url(bag: Mapping[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
        return {
            str(each['url']): (section, each)
            for section in (BLOCK, ALLOW)
            for each in cast('list[dict[str, Any]]', bag[section])
        }

    live, wanted = by_url(held), by_url(declared)
    for url, (section, each) in wanted.items():
        if url not in live:
            _add(api, section, each)
    for url, (section, each) in wanted.items():
        if url in live and live[url][0] == section and live[url][1] != each:
            api.post(
                'filtering/set_url', {'url': url, 'whitelist': section == ALLOW, 'data': each}, timeout=DOWNLOAD_TIMEOUT
            )
    for url, (section, each) in wanted.items():
        if url in live and live[url][0] != section:
            api.post('filtering/remove_url', {'url': url, 'whitelist': live[url][0] == ALLOW})
            _add(api, section, each)
    for url, (section, _each) in live.items():
        if url not in wanted:
            api.post('filtering/remove_url', {'url': url, 'whitelist': section == ALLOW})


def _add(api: Api, section: str, each: Mapping[str, Any]) -> None:
    whitelist = section == ALLOW
    api.post(
        'filtering/add_url',
        {'name': each['name'], 'url': each['url'], 'whitelist': whitelist},
        timeout=DOWNLOAD_TIMEOUT,
    )
    if not each['enabled']:
        api.post('filtering/set_url', {'url': each['url'], 'whitelist': whitelist, 'data': dict(each)})


class AdGuardFilterListsProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
