"""What `test_apps_library.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster.components.apps.library import Library
from kluster.conventions.routes import Exposure, Gate, Route, SiteForward
from kluster.lib.versions import ImagePin
from putils import Component

#: A gated route at the home site's front, as the library is reached.
SHARED = Route('lb-shared', internet=SiteForward(), gate=Gate.BASIC)

IMAGE = ImagePin('registry.example.invalid/dufs', 'v9.9.9', f'sha256:{"4" * 64}')


def declared() -> Sequence[Component]:
    """The library on a gated route at the home site's front, for the run that declares every application component (`test_apps_placement.py`)."""
    return (Library('library', exposure=Exposure(routes=(SHARED,)), image=IMAGE, fronts=FRONTS),)
