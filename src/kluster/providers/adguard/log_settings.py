"""The `querylog` and `stats` sections: the query log's and the statistics' settings, not their data.

Each is its endpoint's object, read from `GET /control/querylog/config` and
`GET /control/stats/config`, compared whole and written whole by `PUT
/control/querylog/config/update` and `PUT /control/stats/config/update`. The
intervals are in milliseconds. The data each one keeps is what the instance
measured, and running the instance regenerates it, so nothing here clears or
reads it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import Api, Get

__all__ = (
    'QUERYLOG',
    'STATS',
    'AdGuardLogSettingsProvider',
    'QueryLogConfig',
    'StatsConfig',
    'querylog',
    'read',
    'stats',
    'write_querylog',
    'write_stats',
)

QUERYLOG = 'querylog'
STATS = 'stats'


class QueryLogConfig(TypedDict):
    enabled: bool
    #: How long an entry is kept, in milliseconds.
    interval: int
    anonymize_client_ip: bool
    ignored: list[str]
    ignored_enabled: bool


class StatsConfig(TypedDict):
    enabled: bool
    #: How long a measurement is kept, in milliseconds.
    interval: int
    ignored: list[str]
    ignored_enabled: bool


def _keys(keys: frozenset[str], value: Any) -> dict[str, Any]:
    held = cast('Mapping[str, Any]', value or {})
    normal = {key: held.get(key) for key in sorted(keys)}
    normal['ignored'] = list(normal['ignored'] or [])
    return normal


def read(get: Get) -> dict[str, Any]:
    return {QUERYLOG: get('querylog/config'), STATS: get('stats/config')}


def querylog(value: Any) -> dict[str, Any]:
    return _keys(QueryLogConfig.__required_keys__, value)


def stats(value: Any) -> dict[str, Any]:
    return _keys(StatsConfig.__required_keys__, value)


def write_querylog(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.put('querylog/config/update', declared[QUERYLOG])


def write_stats(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.put('stats/config/update', declared[STATS])


class AdGuardLogSettingsProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
