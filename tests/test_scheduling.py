"""The held `PriorityClass` `k8s-base` declares, against everything the program declares that names it.

The run is the whole `k8s-base` program, with every sealed value the stack
declares sealed in. The API server refuses a pod naming a class it does not
hold, so what names the class is installed behind it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import pytest_asyncio
from k8s_base_installation import Run, applied

from kluster import conventions

PRIORITY_CLASS = 'kubernetes:scheduling.k8s.io/v1:PriorityClass'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The stack as its file holds it: every sealed value it declares, sealed in."""
    return await applied()


def _names_the_class(value: object, name: str) -> bool:
    """Whether a declaration's inputs name the class anywhere, as a pod spec or a chart's values carry it."""
    if isinstance(value, Mapping):
        fields = cast('Mapping[str, object]', value)
        return fields.get('priorityClassName') == name or any(_names_the_class(it, name) for it in fields.values())
    if isinstance(value, list):
        return any(_names_the_class(it, name) for it in cast('list[object]', value))
    return False


def _behind(run: Run, urn: str) -> set[str]:
    """Every registration `urn` waits for, through the dependencies of each it waits for in turn."""
    registrations = run.monitor.registrations
    reached: set[str] = set()
    frontier = list(registrations[urn].dependencies)
    while frontier:
        dependency = frontier.pop()
        if dependency in reached:
            continue
        reached.add(dependency)
        if dependency in registrations:
            frontier.extend(registrations[dependency].dependencies)
    return reached


def test_everything_that_names_the_class_is_installed_behind_it(applied: Run) -> None:
    """Whatever renders a pod at the class waits for it, whichever component declares it."""
    (declared,) = applied.monitor.of_type(PRIORITY_CLASS)
    held = applied.urn(PRIORITY_CLASS, declared.name)
    naming = [
        it
        for it in applied.monitor.declared
        if it is not declared and _names_the_class(it.inputs, conventions.HELD_PRIORITY_CLASS)
    ]

    assert naming
    assert [it.name for it in naming if held not in _behind(applied, applied.urn(it.typ, it.name))] == []
