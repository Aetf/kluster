"""What the `apps` program hands an exposed component, as the application suites declare it: `FRONTS`, or `fronts` of a suite's own zones.

The addresses are documentation and private ranges, which reach nothing. A
zone's identifier is derived from its name (`zone_id`), so a record a case
reads names the zone it was declared in, and a zone the fronts were not
given stops the run naming it, as the program's would.
"""

from __future__ import annotations

from kluster import conventions
from kluster.components.apps import Fronts
from kluster.components.cilium import InternetPoolMembers

#: The dedicated VIP's node's private address: where a `Dedicated` front sits.
DEDICATED_NODE_ADDRESS = '10.0.1.11'


def zone_id(zone: str) -> str:
    """The identifier `fronts` gives `zone`."""
    return f'{zone}-id'


def fronts(*zones: str) -> Fronts:
    """The fronts, with an identifier for the primary zone and for each of `zones`, the zones a suite's own rows publish in."""
    return Fronts(
        internet=InternetPoolMembers(
            node_private_ips={conventions.DEDICATED_VIP_NODE: DEDICATED_NODE_ADDRESS},
            node_guas={conventions.DEDICATED_VIP_NODE: '2001:db8:1::11'},
            balancer_v4='203.0.113.10',
            balancer_v6='2001:db8::10',
        ),
        worker_gua='2001:db8:70::10',
        zone_ids={zone: zone_id(zone) for zone in (conventions.ZONE_PRIMARY, *zones)},
    )


#: The fronts of a suite whose rows publish in the primary zone alone.
FRONTS = fronts()
