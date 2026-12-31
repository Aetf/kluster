"""The pieces of `kluster.components.apps.exposure` that no application's suite reaches on its own.

What `expose` emits for an application is held by `tests/test_apps.py`, and
what the portal's component declares by `tests/test_apps_authelia.py`. Here is
what those leave: a refusal that no correct declaration reaches, the sides a
row's gate stands on and what each side takes off a request, and a row that
names its paths.
"""

from __future__ import annotations

from typing import Any

import pytest
from mock_monitor import Recorder, declaring, run_with

from kluster import conventions
from kluster.components.apps.exposure import PORTAL, Backend, check_allow, route
from kluster.conventions.routes import BARE, PROXIED, REWRITE, Direct, Gate, Rewrite, Route, SiteForward, Ungated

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


def _removed(rule: dict[str, Any]) -> set[str]:
    """Every request header the rule's filters remove, which are one filter: the Gateway API refuses a rule with two of its type."""
    removing = [it for it in rule['filters'] if it['type'] == 'RequestHeaderModifier']
    assert len(removing) <= 1
    return {name.lower() for it in removing for name in it['requestHeaderModifier']['remove']}


#: A row, the Gateways its gate stands at, and the ones it is served at with none.
_SIDES: dict[str, tuple[Route, set[str], set[str]]] = {
    'home': (
        Route('it', internet=PROXIED, lan=REWRITE, gate=Gate.SESSION),
        {conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN},
        set(),
    ),
    'bare-home': (
        Route('it', internet=Direct('the case'), lan=BARE, gate=Gate.SESSION),
        {conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN},
        set(),
    ),
    'media': (
        Route('it', internet=SiteForward(), media=REWRITE, gate=Gate.BASIC),
        {conventions.GATEWAY_WAN, conventions.GATEWAY_MEDIA},
        set(),
    ),
    'ungated-media': (
        Route('it', internet=PROXIED, media=Ungated('a printer'), gate=Gate.SESSION),
        {conventions.GATEWAY_INTERNET},
        {conventions.GATEWAY_MEDIA},
    ),
    'ungated-lan': (
        Route('it', internet=PROXIED, lan=Ungated('a printer'), gate=Gate.SESSION),
        {conventions.GATEWAY_INTERNET},
        {conventions.GATEWAY_LAN},
    ),
    'home-alone': (Route('it', lan=REWRITE, gate=Gate.SESSION), {conventions.GATEWAY_LAN}, set()),
}


@pytest.mark.parametrize(('row', 'gated', 'open_'), _SIDES.values(), ids=_SIDES)
@pytest.mark.asyncio
async def test_a_rows_gate_stands_on_each_of_its_sides_but_one_that_says_it_is_ungated(
    row: Route, gated: set[str], open_: set[str]
) -> None:
    """A side that forwards with no gate has the portal's identity headers taken off, since a client could write them there."""
    rules = {name: rule for name, rule in (await _rules(row)).items() if 'backendRefs' in rule}
    asking = {name for name, rule in rules.items() if any(it['type'] == 'ExternalAuth' for it in rule['filters'])}

    assert asking == gated
    assert set(rules) == gated | open_
    for name, rule in rules.items():
        taken = _removed(rule) & set(PORTAL.identity_headers)
        assert taken == (set(PORTAL.identity_headers) if name in open_ else set()), name


@pytest.mark.parametrize(('row', 'gated', 'open_'), _SIDES.values(), ids=_SIDES)
@pytest.mark.asyncio
async def test_what_a_client_signs_in_at_the_portal_with_stops_at_a_gated_rows_routes(
    row: Route, gated: set[str], open_: set[str]
) -> None:
    """Behind the gate the application gets neither the password of a client that signed in by Basic nor a browser's session.

    On a side that is open the `Authorization` header is the application's
    own to read. The cookie goes there too: the portal's session is the whole
    zone's, so a browser signed in there sends it to every name.
    """
    rules = await _rules(row)

    for name in gated:
        assert {'authorization', 'cookie'} <= _removed(rules[name]), name
    for name in open_:
        assert _removed(rules[name]) & {'authorization', 'cookie'} == {'cookie'}, name


@pytest.mark.parametrize('home', [REWRITE, Ungated('an application')], ids=['gated-home', 'ungated-home'])
@pytest.mark.asyncio
async def test_a_row_whose_application_keeps_a_cookie_of_its_own_leaves_the_cookies_on_every_side(
    home: Rewrite | Ungated,
) -> None:
    """One header holds them all, so taking it off would take the application's own."""
    rules = await _rules(Route('it', internet=PROXIED, lan=home, gate=Gate.SESSION, cookies='its own session'))

    assert len(rules) == 2
    assert all('cookie' not in _removed(rule) for rule in rules.values())
    assert 'authorization' in _removed(rules[conventions.GATEWAY_INTERNET])


@pytest.mark.asyncio
async def test_a_row_with_no_gate_leaves_what_its_application_signs_in_with() -> None:
    """A session of the application's own, a token or a password: nothing in front of it reads them."""
    rules = await _rules(Route('it', internet=PROXIED, media=REWRITE))

    assert len(rules) == 2
    assert all(_removed(rule).isdisjoint({'authorization', 'cookie'}) for rule in rules.values())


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
