"""What `test_apps_jellyfin.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import sso_portal
from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps import jellyfin as jellyfin_app
from kluster.components.apps.jellyfin import Jellyfin
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import (
    PROXIED,
    REWRITE,
    Exposure,
    Heard,
    Held,
    Port,
    Route,
)
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

ROUTE = Route('jf-tube', internet=PROXIED, media=REWRITE)
DISCOVERY = Port('jf-find', 7359, conventions.Transports.UDP, media=Heard())

IMAGE = ImagePin('registry.example.invalid/jellyfin', 'v9.9.9', f'sha256:{"1" * 64}')


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the VolSync family, its ciphertext naming the namespace."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.VOLSYNC),
        {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'},
    )


def declared() -> Sequence[Component]:
    """The server, for the run that declares every application component (`test_apps_placement.py`).

    Handed the census's client, at its host and held as `TUBE` is, and the
    portal's issuer, so the run reads it as a client of the portal it declares.
    """
    tube = sso_portal.client('jellyfin')
    return (
        Jellyfin(
            'jellyfin',
            exposure=Exposure(routes=(Held(replace(ROUTE, host=tube.host)),), ports=(DISCOVERY,)),
            client=tube,
            issuer=sso_portal.ISSUER,
            image=IMAGE,
            writer_key=writer_key(jellyfin_app.NAME),
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
        ),
    )
