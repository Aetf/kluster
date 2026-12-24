"""The pieces of `kluster.components.apps.exposure` that no application's suite reaches on its own.

What `expose` emits for an application is held by `tests/test_apps.py`, and
what the portal's component declares by `tests/test_apps_authelia.py`. Here is
what those leave: a refusal that no correct declaration reaches, and a row that
names its paths.
"""

from __future__ import annotations

from typing import Any

import pytest
from mock_monitor import Recorder, declaring, run_with

from kluster import conventions
from kluster.components.apps.exposure import PORTAL, Backend, check_allow, route
from kluster.conventions.routes import BARE, PROXIED, Gate, Route

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'


def test_the_checks_allow_for_no_pods_named_is_refused() -> None:
    """An empty selector picks every pod in the portal's namespace, and the allow would open them all to every node."""
    with pytest.raises(ValueError, match='need the pods that serve the portal'):
        _ = check_allow('portal-checks', PORTAL, selector={})


async def _rules(row: Route) -> dict[str, dict[str, Any]]:
    """The one rule of each route `row` declares, by the route's name without the row's host."""
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        route('it', row, namespace='it', backend=Backend(service='it', port=8080))
    rules: dict[str, dict[str, Any]] = {}
    for it in monitor.of_type(HTTP_ROUTE):
        (rule,) = it.inputs['spec']['rules']
        rules[it.inputs['metadata']['name'].removeprefix(f'{row.host}-')] = rule
    return rules


@pytest.mark.asyncio
async def test_a_row_that_names_its_paths_is_answered_at_those_alone_on_every_gateway() -> None:
    """The gated route and the home's alike, each path matched whole: one that matched by prefix would admit what is under it."""
    paths = ('/api', '/.well-known/api')
    rules = await _rules(Route('it', internet=PROXIED, lan=BARE, gate=Gate.SESSION, paths=paths))
    forwarding = {name: rule for name, rule in rules.items() if 'backendRefs' in rule}

    assert set(forwarding) == {conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN}
    for rule in forwarding.values():
        assert rule['matches'] == [{'path': {'type': 'Exact', 'value': path}} for path in paths]


@pytest.mark.asyncio
async def test_a_row_that_names_no_path_is_answered_at_every_one() -> None:
    """A rule with no match at all is what the Gateway API reads as every path."""
    rules = await _rules(Route('it', internet=PROXIED, lan=BARE, gate=Gate.SESSION))

    assert rules
    assert all('matches' not in rule for rule in rules.values())
