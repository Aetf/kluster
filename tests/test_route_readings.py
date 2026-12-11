"""The front door's readings held to the routes the `apps` program declares.

A route's readings select Envoy's series by the cluster Cilium names for the
route's backend, `<namespace>:<service>:<port>`, qualified with the Gateway's
CiliumEnvoyConfig, `<gateway namespace>/cilium-gateway-<gateway>/`, and
written by Envoy's Prometheus output with each `:` as `_`
(`kluster.lib.monitoring.readings`). That name is the literal here, Cilium's
and Envoy's contract. So a backend placed where the routes' selection does
not read it, or a route held open whose cluster the latency's budget binds,
fails here rather than at a wave's gate.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, cast

import apps_program
import promql_parser
import pytest_asyncio

from kluster import conventions
from kluster.conventions.routes import EXPOSURES, Answers, Apex, Route, unwrapped
from kluster.lib.monitoring import readings

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'


def _selects(matchers: Sequence[str] | str, cluster: str) -> bool:
    """Whether `matchers`, a selector's label matchers, select a series of `cluster`, as the store matches them: anchored."""
    spelled = matchers if isinstance(matchers, str) else ', '.join(matchers)
    selector = promql_parser.parse(f'x{{{spelled}}}')
    assert isinstance(selector, promql_parser.VectorSelector)
    for matcher in selector.matchers.matchers:
        held = cluster if matcher.name == 'envoy_cluster_name' else ''
        if matcher.op == promql_parser.MatchOp.Equal:
            found = held == matcher.value
        elif matcher.op == promql_parser.MatchOp.NotEqual:
            found = held != matcher.value
        else:
            matched = re.fullmatch(matcher.value, held) is not None
            found = matched if matcher.op == promql_parser.MatchOp.Re else not matched
        if not found:
            return False
    return True


def _answers() -> dict[str, Answers]:
    """How each name a route row serves answers, by the name: a `Route`'s in each of its zones, an `Apex`'s in each of its."""
    found: dict[str, Answers] = {}
    for exposure in EXPOSURES.values():
        for row in map(unwrapped, exposure.routes):
            if isinstance(row, Route):
                found.update({f'{row.host}.{zone}': row.answers for zone in row.zones})
            elif isinstance(row, Apex):
                found.update(dict.fromkeys(row.zones, Answers.SINGLE))
    return found


def _cluster(gateway: Mapping[str, Any], namespace: str, backend: Mapping[str, Any]) -> str:
    """The cluster Envoy names a route's backend by, at one of the route's Gateways."""
    qualifier = f'{gateway.get("namespace", conventions.GATEWAY_NAMESPACE)}/cilium-gateway-{gateway["name"]}'
    return f'{qualifier}/{backend.get("namespace", namespace)}_{backend["name"]}_{backend["port"]}'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='declared')
async def declared_fixture() -> list[Mapping[str, Any]]:
    """Every `HTTPRoute` the `apps` program declares, as its inputs."""
    monitor = await apps_program.declared()
    return [cast('Mapping[str, Any]', it.inputs) for it in monitor.of_type(HTTP_ROUTE)]


def _backends(declared: Sequence[Mapping[str, Any]]) -> Iterator[tuple[str, Answers]]:
    """Each cluster a declared route forwards to, with how the row serving the route's name answers."""
    answers = _answers()
    for route in declared:
        namespace = route['metadata']['namespace']
        backends = [backend for rule in route['spec']['rules'] for backend in rule.get('backendRefs', [])]
        if not backends:
            continue
        (answered,) = {answers[name] for name in route['spec']['hostnames']}
        for gateway in route['spec']['parentRefs']:
            for backend in backends:
                yield _cluster(gateway, namespace, backend), answered


def test_every_route_the_program_declares_is_read_as_a_route_and_bound_by_a_latency_as_its_row_answers(
    declared: list[Mapping[str, Any]],
) -> None:
    """The routes' readings read every backend a route forwards to, and the latency binds it unless its row holds a request open."""
    backends = list(_backends(declared))
    budget = next(reading.budget for reading in readings.READINGS if reading.name == 'route_seconds')

    assert budget is not None
    assert {answered for _, answered in backends} == set(Answers)
    for cluster, answered in backends:
        assert _selects(readings.ROUTES, cluster), cluster
        assert not _selects(readings.EXTERNAL_AUTH, cluster), cluster
        assert _selects(budget.scope, cluster) is (answered is Answers.SINGLE), cluster
