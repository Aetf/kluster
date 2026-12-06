"""What `test_apps_stdiscosrv.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence
from types import MappingProxyType

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.stdiscosrv import Announcers, Stdiscosrv
from kluster.conventions.routes import (
    REWRITE,
    Balancer,
    Direct,
    Exposure,
    Held,
    Host,
    Port,
    PortRedirect,
    Vip,
)
from kluster.lib.versions import ImagePin
from putils import Component

#: The discovery port: dialed at two names through the balancer, the first
#: held as a row whose name the legacy VPS keeps, and at a third at home.
FIND = Port(
    'st-find',
    8444,
    conventions.Transports.TCP,
    internet=Balancer((Held(Host('st-find')), Host('st-also'))),
    lan=Vip('st-home'),
)
#: The redirect a device that names the server with no port is answered with,
#: held as the name it shares is.
REDIRECT = PortRedirect('st-home', FIND.port, internet=Direct('a raw port'), lan=REWRITE)
EXPOSURE = Exposure(routes=(Held(REDIRECT),), ports=(FIND,))

#: The pods that announce to it from inside the cluster.
ANNOUNCERS = Announcers('st-sync', MappingProxyType({'app.kubernetes.io/name': 'st-sync'}))

IMAGE = ImagePin('registry.example.invalid/discosrv', 'v9.9.9', f'sha256:{"3" * 64}')


def declared() -> Sequence[Component]:
    """The discovery server, for the run that declares every application component (`test_apps_placement.py`)."""
    return (Stdiscosrv('stdiscosrv', exposure=EXPOSURE, announcers=ANNOUNCERS, image=IMAGE, fronts=FRONTS),)
