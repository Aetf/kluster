"""What `test_apps_device.py` declares the relay with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.device import DeviceRelay
from kluster.conventions.routes import PROXIED, REWRITE, Device, Exposure, Route
from kluster.lib.versions import ImagePin
from putils import Component

#: A device answering plain HTTP on the IoT VLAN, as Home Assistant does,
#: reached at two names: one from outside and on `media`, one from outside
#: alone.
PLAIN = Device(conventions.IOT_VLAN.v4[77], 8123)
TWO_ROUTES = Exposure(
    routes=(Route('dv-both', internet=PROXIED, media=REWRITE), Route('dv-out', internet=PROXIED)),
    device=PLAIN,
)

IMAGE = ImagePin('registry.example.invalid/socat', 'v9.9.9', f'sha256:{"5" * 64}')


def declared() -> Sequence[Component]:
    """A relay to a device behind two names, for the run that declares every application component (`test_apps_placement.py`)."""
    return (DeviceRelay('dv-plain', exposure=TWO_ROUTES, image=IMAGE, fronts=FRONTS),)
