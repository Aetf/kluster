"""What still points at the legacy VPS in the primary zone: its own anchor, and no application's name.

The VPS serves no application. What it still answers are the parked zones'
apex and `www`, whose records are the web origin's in `base.py`. That module
reads the machine's address and its anchor name from here, so both retire with
this module rather than outliving it. The VPS is cancelled only once no zone
holds a record of its address (migration.md §4), so this module is empty by
then.

**A route row on `internet` is held (`conventions.routes.Held`) exactly while
a record here, or that web origin, points its name at the VPS**, which the
census tests hold.
"""

from __future__ import annotations

from kluster import conventions
from kluster.components.dns.record import Block, a

__all__ = ('ANCHOR_ARCHVPS', 'IP_ARCHVPS', 'LEGACY')

#: The legacy VPS's address, and the name of the one record that holds it for
#: every CNAME that points at the machine.
IP_ARCHVPS = '45.77.144.92'
ANCHOR_ARCHVPS = f'archvps.{conventions.ANCHOR_LABEL}.{conventions.ZONE_PRIMARY}'

#: The blocks that still point at the VPS.
LEGACY: tuple[Block, ...] = (
    # The VPS itself -- Wave F. Every CNAME that names the machine targets this
    # one record, in the primary zone alone, so the machine is addressed in one
    # place and retires from one place.
    Block(
        conventions.PRIMARY_ONLY,
        (
            a(
                f'archvps.{conventions.ANCHOR_LABEL}',
                IP_ARCHVPS,
                ttl=conventions.ANCHOR_TTL,
                comment='legacy VPS anchor; retires with the VPS',
                unproxied="it hands out the machine's address, which SSH dials, and the proxy does not carry SSH",
            ),
        ),
    ),
)
