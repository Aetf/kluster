"""What `test_apps_memhub.py` declares the memory service with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS
from sso_portal import ISSUER

from kluster import conventions
from kluster.components.apps import authelia
from kluster.components.apps.memhub import PATHS, Memhub
from kluster.conventions.routes import PROXIED, Exposure, Route
from kluster.lib.versions import ImagePin
from putils import Component

#: A row a resource server may have, under a name no census row carries.
NOTES = Exposure(routes=(Route('mh-notes', internet=PROXIED, paths=PATHS),))

#: The portal's pods, as the program names them.
PORTAL = conventions.PolicyPeer(namespace=authelia.NAMESPACE, labels=authelia.LABELS)

IMAGE = ImagePin('registry.example.invalid/mcp-sdk', 'v9.9.9', f'sha256:{"8" * 64}')


def memhub(exposure: Exposure = NOTES, issuer: conventions.sso.Issuer = ISSUER) -> Memhub:
    """The memory service on `exposure`, taking the tokens of `issuer`."""
    return Memhub('memhub', exposure=exposure, issuer=issuer, portal=PORTAL, image=IMAGE, fronts=FRONTS)


def declared() -> Sequence[Component]:
    """The memory service on its test row, for the run that declares every application component (`test_apps_placement.py`)."""
    return (memhub(),)
