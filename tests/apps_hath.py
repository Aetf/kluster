"""What `test_apps_hath.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps import hath as hath_app
from kluster.components.apps.hath import Hath
from kluster.conventions.routes import Dedicated, Exposure, Port
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The raw port, at the dedicated node's own address.
SERVE = Port('hh-serve', 60123, conventions.Transports.TCP, internet=Dedicated())
CLIENT = Exposure(ports=(SERVE,))

IMAGE = ImagePin('registry.example.invalid/hath', 'v9.9.9', f'sha256:{"5" * 64}')
EXPORTER = ImagePin('registry.example.invalid/fluent-bit', 'v9.9.8', f'sha256:{"6" * 64}')
#: Ciphertext of each key of the ported Secret, which names the key.
CIPHERTEXT_DATA = {key: f'sealed-{key}' for key in hath_app.PORTED.keys}
CIPHERTEXT = Ciphertext(hath_app.PORTED, CIPHERTEXT_DATA)


def declared() -> Sequence[Component]:
    """The client, for the run that declares every application component (`test_apps_placement.py`)."""
    return (Hath('hath', exposure=CLIENT, image=IMAGE, exporter=EXPORTER, login=CIPHERTEXT, fronts=FRONTS),)
