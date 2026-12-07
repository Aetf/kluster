"""What `test_apps_matrix.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

import sso_portal
from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.matrix import NAMESPACE, OIDC, Matrix
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import PROXIED, Exposure, Held, Route
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The census's client, which the program hands the homeserver.
(CLIENT,) = [client for client in conventions.sso.CLIENTS if client.name == 'matrix']

#: The route row the homeserver is declared with: its client's host, behind
#: the proxy, held, so it publishes no record.
EXPOSURE = Exposure(routes=(Held(Route(CLIENT.host, internet=PROXIED)),))

#: The pin it is declared with here: a reference that is no published image,
#: so a container carrying it carries the pin.
IMAGE = ImagePin('registry.example.invalid/continuwuity', 'v9.9.9', f'sha256:{"e" * 64}')

#: The ciphertexts it is handed, each naming what it stands for.
CIPHERTEXT_DATA = {'oidc_client_id': 'sealed-client-id', 'oidc_client_secret': 'sealed-client-secret'}
CIPHERTEXT = Ciphertext(OIDC, CIPHERTEXT_DATA)
WRITER_KEY_DATA = {'AWS_ACCESS_KEY_ID': 'sealed-key-id', 'AWS_SECRET_ACCESS_KEY': 'sealed-key-secret'}
WRITER_KEY = Ciphertext(conventions.sealed.writer_key(NAMESPACE, conventions.BackupFamily.VOLSYNC), WRITER_KEY_DATA)


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declared() -> Sequence[Component]:
    """The homeserver, for the run that declares every application component (`test_apps_placement.py`).

    Handed the portal's issuer, so the run reads it as a client of the portal it declares.
    """
    return (
        Matrix(
            'matrix',
            exposure=EXPOSURE,
            client=CLIENT,
            issuer=sso_portal.ISSUER,
            image=IMAGE,
            oidc=CIPHERTEXT,
            writer_key=WRITER_KEY,
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
        ),
    )
