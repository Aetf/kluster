"""What `test_apps_emailproxy.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps import emailproxy as emailproxy_app
from kluster.components.apps.emailproxy import EmailProxy
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import Exposure, Port, Vip
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The raw port, dialed at one name at the LAN VIP.
MAIL = Port('ep-mail', 1994, conventions.Transports.TCP, lan=Vip('ep-mail'))
PROXY = Exposure(ports=(MAIL,))

IMAGE = ImagePin('registry.example.invalid/emailproxy', 'v9.9.9', f'sha256:{"4" * 64}')
WRITER_KEY_DATA = {'AWS_ACCESS_KEY_ID': 'emailproxy-id', 'AWS_SECRET_ACCESS_KEY': 'emailproxy-secret'}
WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(emailproxy_app.NAMESPACE, conventions.BackupFamily.VOLSYNC), WRITER_KEY_DATA
)
#: Ciphertext of each key of the ported Secret, which names the key.
CIPHERTEXT_DATA = {key: f'sealed-{key}' for key in emailproxy_app.PORTED.keys}
CIPHERTEXT = Ciphertext(emailproxy_app.PORTED, CIPHERTEXT_DATA)


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declared() -> Sequence[Component]:
    """The proxy, for the run that declares every application component (`test_apps_placement.py`)."""
    return (
        EmailProxy(
            'emailproxy',
            exposure=PROXY,
            image=IMAGE,
            config=CIPHERTEXT,
            writer_key=WRITER_KEY,
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
        ),
    )
