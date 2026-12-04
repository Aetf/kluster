"""What `test_apps_spoolman.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.spoolman import NAME, Spoolman
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import REWRITE, Exposure, Gate, Proxied, Route
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: Gated from outside, and ungated at home through `media`, where the printer is.
SPOOLS = Exposure(routes=(Route('sp-spools', internet=Proxied(Gate.SESSION), media=REWRITE),))

IMAGE = ImagePin('registry.example.invalid/spoolman', 'v9.9.9', f'sha256:{"5" * 64}')
WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(NAME, conventions.BackupFamily.VOLSYNC),
    {'AWS_ACCESS_KEY_ID': 'spoolman-id', 'AWS_SECRET_ACCESS_KEY': 'spoolman-secret'},
)


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declared() -> Sequence[Component]:
    """spoolman, for the run that declares every application component (`test_apps_placement.py`)."""
    return (
        Spoolman(
            'spoolman',
            exposure=SPOOLS,
            image=IMAGE,
            writer_key=WRITER_KEY,
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
        ),
    )
