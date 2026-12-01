"""The filtering switches, safe search and the blocked services.

Each section is its endpoint's object, compared whole and written whole:

-   `filtering`, `{enabled, interval}`, read from `GET /control/filtering/status`
    and written together by `POST /control/filtering/config`, which writes an
    absent interval as 0. The interval is in hours.
-   `safebrowsing` and `parental`, `{enabled}`, through each one's `status`,
    `enable` and `disable`.
-   `safe_search`, through `GET /control/safesearch/status` and `PUT
    /control/safesearch/settings`.
-   `blocked_services`, `{ids, schedule}`, through `GET
    /control/blocked_services/get` and `PUT /control/blocked_services/update`,
    the schedule included.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import Api, Get

__all__ = (
    'BLOCKED_SERVICES',
    'FILTERING',
    'PARENTAL',
    'SAFEBROWSING',
    'SAFE_SEARCH',
    'AdGuardFilteringProvider',
    'BlockedServices',
    'FilteringSwitch',
    'SafeSearch',
    'Switch',
    'blocked_services',
    'read',
    'safe_search',
    'switch',
    'toggle',
    'write_blocked_services',
    'write_safe_search',
    'write_switch',
    'write_toggle',
)

FILTERING = 'filtering'
SAFEBROWSING = 'safebrowsing'
PARENTAL = 'parental'
SAFE_SEARCH = 'safe_search'
BLOCKED_SERVICES = 'blocked_services'


class FilteringSwitch(TypedDict):
    enabled: bool
    #: Hours between filter-list updates; 0 turns updates off.
    interval: int


class Switch(TypedDict):
    enabled: bool


class SafeSearch(TypedDict):
    """The safe-search object, globally and on a persistent client alike."""

    enabled: bool
    bing: bool
    duckduckgo: bool
    ecosia: bool
    google: bool
    pixabay: bool
    yandex: bool
    youtube: bool


class BlockedServices(TypedDict):
    ids: list[str]
    #: The instance's weekly schedule object: `time_zone`, and a `{start, end}`
    #: in milliseconds under each day it blocks on.
    schedule: dict[str, Any]


def _keys(keys: frozenset[str], value: Any) -> dict[str, Any]:
    held = cast('Mapping[str, Any]', value or {})
    return {key: held.get(key) for key in sorted(keys)}


def read(get: Get) -> dict[str, Any]:
    return {
        FILTERING: get('filtering/status'),
        SAFEBROWSING: get('safebrowsing/status'),
        PARENTAL: get('parental/status'),
        SAFE_SEARCH: get('safesearch/status'),
        BLOCKED_SERVICES: get('blocked_services/get'),
    }


def switch(value: Any) -> dict[str, Any]:
    return _keys(FilteringSwitch.__required_keys__, value)


def toggle(value: Any) -> dict[str, Any]:
    return _keys(Switch.__required_keys__, value)


def safe_search(value: Any) -> dict[str, Any]:
    return _keys(SafeSearch.__required_keys__, value)


def blocked_services(value: Any) -> dict[str, Any]:
    normal = _keys(BlockedServices.__required_keys__, value)
    normal['ids'] = list(normal['ids'] or [])
    return normal


def write_switch(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.post('filtering/config', declared[FILTERING])


def write_toggle(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any], *, section: str) -> None:
    enabled = cast('Mapping[str, Any]', declared[section])['enabled']
    api.post(f'{section}/{"enable" if enabled else "disable"}', {})


def write_safe_search(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.put('safesearch/settings', declared[SAFE_SEARCH])


def write_blocked_services(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.put('blocked_services/update', declared[BLOCKED_SERVICES])


class AdGuardFilteringProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
