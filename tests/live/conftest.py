"""The live drill tier: rehearsals against real provider accounts.

Everything in this directory talks to a real tenancy with real credentials and
changes real state, so it is not collected at all unless the operator asks for
it by setting `RUN_LIVE_DRILLS=1`. `pytest_collect_file` below is the whole
mechanism, and there is no marker and no `addopts` entry to keep in sync with
it. Without the opt-in, a run that walks into the directory passes over it,
green and silent about a tier it did not run, and a run that names a file of it
is refused, with the variable's name, before the file is imported.

The one thing this directory adds on top is the absence of a per-case bound.
`pyproject.toml` bounds every case with `pytest-timeout`, a hang guard sized
for the unit cases under the suite's four workers: an order of magnitude above
most of them and a few times above the slowest, whose measurements are
`docs/framework/testing.md` §1. A drill's duration is the provider's — a
rotation waits for a tenancy to authenticate a key — and a bound delivered
mid-rotation against a real account is a hazard rather than a failure. So
every item collected from under this directory is marked `timeout(0)` here,
where the opt-in already lives, rather than on a command line the operator has
to remember: the marker outranks the ini value and a `--timeout` flag alike.

The other is the one credential channel opened for the drills. The test
process closes the running checkout's file layer before collection
(`tests/file_layer.py`, framework/testing.md §1.1), and removes the
variables that carry a path into credential material, while a drill opens
and rotates the operator's kit, which is wherever `KLUSTER_KDBX` names it.
So every drill module runs inside `file_layer.live()`, which hands that one
variable back as the process received it and leaves the layer closed.
Module-scoped rather than session-scoped, so that a run collecting unit
cases beside the drills never leaves the variable in place for the cases
after them.

How to run a drill, and when one is required, is `docs/framework/testing.md`
§5.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import file_layer
import pytest

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

#: Set to `1` to collect this directory. Any other value, including unset,
#: leaves the drills uncollected.
OPT_IN = 'RUN_LIVE_DRILLS'

#: The directory whose items run under no per-case bound: this one.
HERE = Path(__file__).parent


@pytest.hookimpl(wrapper=True)
def pytest_collect_file(
    file_path: Path, parent: pytest.Collector
) -> Generator[None, list[pytest.Collector], list[pytest.Collector]]:
    """Collect nothing from this directory without the opt-in, and refuse a file of it the command line names.

    This hook, because it is the first that pytest calls for a path it was
    given as well as for one it found. `collect_ignore`, `collect_ignore_glob`
    and `pytest_ignore_collect` are not asked about a path it was given:
    `Dir.collect` in `_pytest/main.py` calls that hook only where
    `Session.isinitpath` is false. Every collector a plugin makes of the file
    is dropped here, before one of them imports it.

    The refusal is a collection error, so none of the run's cases runs, those
    of the other files it names included: whoever names a drill means to run
    it, and a green rest would read as the whole list having passed.
    """
    if os.environ.get(OPT_IN) == '1':
        return (yield)
    if parent.session.isinitpath(file_path):
        raise pytest.Collector.CollectError(
            f'{OPT_IN}=1 is what collects {file_path}: '
            'the live tier changes real accounts (docs/framework/testing.md §5)'
        )
    yield
    return []


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Lift the per-case bound from every drill.

    The hook runs once over the whole session's items, so it filters by path:
    a unit case collected beside the drills keeps its bound.
    """
    for item in items:
        if HERE in item.path.parents:
            item.add_marker(pytest.mark.timeout(0))


@pytest.fixture(autouse=True, scope='module')
def operator_kit() -> Iterator[None]:
    """`$KLUSTER_KDBX` as the process received it, for every drill in the module."""
    with file_layer.live():
        yield
