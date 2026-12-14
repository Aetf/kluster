"""The volume snapshot controller `k8s-base` installs beside the definitions, declared against mocks.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), and the cases read what it handed the provider:
the order the controller is installed in (declarative/cluster-infra.md §1).
Its image's pin is read from `Pulumi.yaml` itself, where it is held to the
definitions' release.
"""

from __future__ import annotations

from pathlib import Path

import pytest_asyncio
from k8s_base_installation import Run, applied

from kluster.lib.versions import Versions, read_project

ROOT = Path(__file__).resolve().parents[1]

CONFIG_GROUP = 'kubernetes:yaml/v2:ConfigGroup'
CONTROLLER = 'kluster:backup:SnapshotController'

#: The logical name the program gives the definitions' component, whose one
#: child is their `ConfigGroup` under the same name.
DEFINITIONS_NAME = 'snapshot-definitions'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole program against a `physical` that has published every output."""
    return await applied()


def test_the_controller_is_installed_behind_the_definitions(applied: Run) -> None:
    """It lists the snapshot kinds at its start and exits when they are not served.

    Held on every resource the component registers, since a component's own
    `depends_on` reaches none of its children.
    """
    children = applied.children(CONTROLLER)
    behind = applied.urn(CONFIG_GROUP, DEFINITIONS_NAME)

    assert children
    assert [(typ, name) for typ, name, dependencies in children if behind not in dependencies] == []


def test_the_controller_pin_is_the_release_of_the_definitions_pin() -> None:
    """The controller and the definitions it acts on are one release, and renovate moves the two in separate managers."""
    pins = Versions(read_project(ROOT / 'Pulumi.yaml'))

    assert pins.image['snapshot-controller'].tag == pins.source['external-snapshotter'].tag
