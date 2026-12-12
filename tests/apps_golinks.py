"""What `test_apps_golinks.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.golinks import NAME, Golinks
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import (
    BARE,
    Exposure,
    Route,
)
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: A home route with its bare label, which exercises what golinks does where
#: the row's `lan` side is `Bare`.
LINKS = Exposure(routes=(Route('gl-links', lan=BARE),))

IMAGE = ImagePin('registry.example.invalid/golinks', 'v9.9.9', f'sha256:{"3" * 64}')
WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(NAME, conventions.BackupFamily.VOLSYNC),
    {'AWS_ACCESS_KEY_ID': 'golinks-id', 'AWS_SECRET_ACCESS_KEY': 'golinks-secret'},
)


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declared() -> Sequence[Component]:
    """golinks on a home route with its bare label, for the run that declares every application component (`test_apps_placement.py`)."""
    return (
        Golinks(
            'golinks',
            exposure=LINKS,
            image=IMAGE,
            writer_key=WRITER_KEY,
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
        ),
    )
