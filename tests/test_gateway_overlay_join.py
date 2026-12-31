"""The gateway's overlay daemon joins the network `conventions` names, at its first start.

The gateway delivers the daemon that has to ask to join the overlay, and names
the network to it by a file. The case runs the program whole and reads, out of
the files it registered, which networks a daemon started over them joins.

What "joins" means is the daemon's own rule, stated here from its source rather
than from this program's: at start, ZeroTierOne joins one network for every
file directly in `networks.d/` of its state directory whose name is the
network's sixteen hex digits followed by `.conf` (`service/OneService.cpp`,
1.16.2), and nothing in the image joins one any other way.
"""

from __future__ import annotations

import re

import pytest
import pytest_asyncio
from device_places import DEVICE_FILE
from mock_monitor import declaring
from physical_installation import Installation, install

import kluster.components.gateway.nspawn as nspawn
from kluster import conventions
from kluster.stacks import physical

#: The daemon's join rule, as a path relative to its state directory.
JOINED_AT_START = re.compile(r'networks\.d/([0-9a-f]{16})\.conf')


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def recorded(tmp_path_factory: pytest.TempPathFactory) -> Installation:
    """The whole program, run once under the configuration as committed."""
    with pytest.MonkeyPatch.context() as patch:
        installation = await install(patch, tmp_path_factory.mktemp('checkout'))
        async with declaring():
            await physical.main()
    return installation


def joined_at_first_start(recorded: Installation) -> set[str]:
    """The networks the overlay daemon joins the first time it starts.

    A first start is a state directory that has never held anything, so what
    the daemon finds in it is its initial state, delivered under the machine's
    initial-state directory in the layout it is copied into (`nspawn`).
    """
    initial = nspawn.initial_state_path(conventions.gateway.OVERLAY.name, '')
    placed = [
        str(declaration.inputs['path']).removeprefix(initial)
        for declaration in recorded.of_type(DEVICE_FILE)
        if str(declaration.inputs.get('path', '')).startswith(initial)
    ]
    return {joined[1] for path in placed if (joined := JOINED_AT_START.fullmatch(path))}


def test_the_overlay_daemon_joins_the_network_conventions_names_at_its_first_start(recorded: Installation) -> None:
    """A daemon that joined nothing would mint a node id and never ask to be a member.

    The ceremony reads that node id and authorizes it at Central
    (physical/gateway.md §2.5), and authorization admits a member only once
    the member has asked. A file the daemon's rule does not match -- another
    directory, another suffix, an id that is not sixteen hex digits -- names
    no network to it, and the device stays outside the overlay with every
    dial over it failing.
    """
    assert joined_at_first_start(recorded) == {conventions.overlay.NETWORK_ID}
