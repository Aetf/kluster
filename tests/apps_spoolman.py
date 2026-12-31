"""What `test_apps_spoolman.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.spoolman import NAME, Spoolman
from kluster.conventions.routes import PROXIED, Exposure, Gate, Route, Ungated
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: Gated from outside, and ungated at home through `media`, where the printer is.
SPOOLS = Exposure(routes=(Route('sp-spools', internet=PROXIED, media=Ungated('a printer'), gate=Gate.SESSION),))

IMAGE = ImagePin('registry.example.invalid/spoolman', 'v9.9.9', f'sha256:{"5" * 64}')
WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(NAME, conventions.BackupFamily.VOLSYNC),
    {'AWS_ACCESS_KEY_ID': 'spoolman-id', 'AWS_SECRET_ACCESS_KEY': 'spoolman-secret'},
)


def declared() -> Sequence[Component]:
    """spoolman, for the run that declares every application component (`test_apps_placement.py`)."""
    return (
        Spoolman(
            'spoolman',
            exposure=SPOOLS,
            image=IMAGE,
            writer_key=WRITER_KEY,
            fronts=FRONTS,
        ),
    )
