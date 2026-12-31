"""What the `apps` program hands an exposed component, as the application suites declare it: `FRONTS`, and `identified`, for a suite's own zones.

The addresses are documentation and private ranges, which reach nothing.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

import pytest

from kluster import conventions
from kluster.components.cilium import InternetPoolMembers

#: The dedicated VIP's node's private address: where a `Dedicated` front sits.
DEDICATED_NODE_ADDRESS = '10.0.1.11'

#: The addresses of the cloud `internet` fronts.
FRONTS = InternetPoolMembers(
    node_private_ips={conventions.DEDICATED_VIP_NODE: DEDICATED_NODE_ADDRESS},
    node_guas={conventions.DEDICATED_VIP_NODE: '2001:db8:1::11'},
    balancer_v4='203.0.113.10',
    balancer_v6='2001:db8::10',
)


def zone_id(zone: str) -> str:
    """The identifier `identified` gives `zone`."""
    return f'{zone}-id'


@contextmanager
def identified(*zones: str) -> Generator[None]:
    """In the block, `conventions.ZONES` has a row for each of `zones`, names of a suite's own that a record is declared in."""
    rows = {zone: conventions.Zone(zone, zone_id(zone)) for zone in zones}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions, 'ZONES', {**conventions.ZONES, **rows})
        yield
