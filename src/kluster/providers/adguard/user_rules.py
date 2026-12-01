"""The `rules` section, the custom filtering rules, and the rewrite list it guards.

**The list is written whole and compared whole.** `POST
/control/filtering/set_rules` replaces it in one request, with no
compare-and-set, so the declaration owns every line: compared element by
element and in order, comment lines included, so a line edited, reordered or
added in the UI is drift. An empty list reads back as `null`. The body is JSON:
the instance answers a `text/plain` one with 415.

**The rewrite list is guarded, not written.** Once the list is switched on
(`rewrites_enabled`), a row there outranks every user rule and decides its
name's answer whatever the rules say; while it is off, a row waits for the
switch. Either way nothing declares a row. Its rows are the `rewrites` section,
which `AdGuardConfiguration` declares empty, so a refresh shows a hand-added
row as drift; and the rule list's write refuses, naming the rows, before it
sends anything.

**The switch is declared off**, as `rewrites_enabled`, by `AdGuardConfiguration`
rather than by its caller: an instance's first-run setup leaves it on, and the
guard above is what the declaration means. It is read from `GET
/control/rewrite/settings` and written by `PUT /control/rewrite/settings/update`
with an explicit body, so a switch turned on by hand is drift and the next
converge turns it off.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

import pulumi.dynamic as dynamic

from kluster.providers.adguard.api import Api, Get

__all__ = (
    'REWRITES',
    'REWRITES_ENABLED',
    'RULES',
    'AdGuardUserRulesProvider',
    'RewriteListNotEmpty',
    'read',
    'rows',
    'rules',
    'switch',
    'write_rules',
    'write_switch',
)

#: The declared list.
RULES = 'rules'

#: The rewrite list's rows. The declaration is that there are none.
REWRITES = 'rewrites'

#: The rewrite list's switch, which the declaration holds off.
REWRITES_ENABLED = 'rewrites_enabled'


class RewriteListNotEmpty(RuntimeError):
    """The instance's rewrite list holds a row, which outranks the rules once the list is switched on."""


def read(get: Get) -> dict[str, Any]:
    return {
        RULES: cast('Mapping[str, Any]', get('filtering/status')).get('user_rules'),
        REWRITES: get('rewrite/list'),
        REWRITES_ENABLED: cast('Mapping[str, Any]', get('rewrite/settings')).get('enabled'),
    }


def rules(value: Any) -> list[str]:
    return list(cast('Sequence[str]', value or []))


def rows(value: Any) -> list[dict[str, Any]]:
    return [dict(cast('Mapping[str, Any]', row)) for row in cast('Sequence[Any]', value or [])]


def switch(value: Any) -> bool:
    return bool(value)


def write_switch(api: Api, declared: Mapping[str, Any], _held: Mapping[str, Any]) -> None:
    api.put('rewrite/settings/update', {'enabled': declared[REWRITES_ENABLED]})


def write_rules(api: Api, declared: Mapping[str, Any], held: Mapping[str, Any]) -> None:
    """The rule list, refused while the rewrite list holds a row."""
    if held_rows := cast('list[dict[str, Any]]', held[REWRITES]):
        listed = ', '.join(f'{row.get("domain")} -> {row.get("answer")}' for row in held_rows)
        raise RewriteListNotEmpty(
            f'the rewrite list holds {listed}. It outranks every user rule once the rewrite list is switched on, '
            'and nothing declares it: remove the rows in the instance\'s "DNS rewrites" page, then run again.'
        )
    if declared[RULES] != held[RULES]:
        api.post('filtering/set_rules', {'rules': declared[RULES]})


class AdGuardUserRulesProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes once no stack's state names it.
    """
