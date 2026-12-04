"""What `test_apps_authelia.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

import sso_portal
from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps.authelia import (
    CONFIG_SECRETS,
    NAMESPACE,
    SECRETS,
    Authelia,
)
from kluster.components.apps.storage import SpotRestoreImages
from kluster.conventions.routes import PROXIED, REWRITE, Exposure, Route
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The route row the portal is declared with.
EXPOSURE = Exposure(routes=(Route('auth', internet=PROXIED, lan=REWRITE),))

#: The pins it is declared with here: references that are no published
#: image, so a container carrying one carries that pin.
IMAGE = ImagePin('registry.example.invalid/authelia', 'v9.9.9', f'sha256:{"a" * 64}')
REDIS_IMAGE = ImagePin('registry.example.invalid/redis', 'v9.9.9', f'sha256:{"b" * 64}')
CANARY_IMAGE = ImagePin('registry.example.invalid/curl', 'v9.9.9', f'sha256:{"c" * 64}')
TARGET_IMAGE = ImagePin('registry.example.invalid/nginx', 'v9.9.9', f'sha256:{"d" * 64}')

#: The ciphertexts it is handed, each naming what it stands for.
#: Each beside the plain mapping it holds, which a SealedSecret's data is
#: compared with.
SECRETS_DATA = {key: f'sealed-{key}' for key in SECRETS.keys}
SECRETS_CIPHERTEXT = Ciphertext(SECRETS, SECRETS_DATA)
CONFIG_DATA = {key: f'sealed-{key}' for key in CONFIG_SECRETS.keys}
CONFIG_CIPHERTEXT = Ciphertext(CONFIG_SECRETS, CONFIG_DATA)
STORAGE_KEY_DATA = {key: f'sealed-{key}' for key in conventions.sealed.AUTHELIA_STORAGE_KEY.keys}
STORAGE_KEY = Ciphertext(conventions.sealed.AUTHELIA_STORAGE_KEY, STORAGE_KEY_DATA)
WRITER_KEY_DATA = {'AWS_ACCESS_KEY_ID': 'sealed-key-id', 'AWS_SECRET_ACCESS_KEY': 'sealed-key-secret'}
WRITER_KEY = Ciphertext(conventions.sealed.writer_key(NAMESPACE, conventions.BackupFamily.VOLSYNC), WRITER_KEY_DATA)

#: A namespace whose routes the gate guards.
GATED = 'some-application'


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declare(*, exposure: Exposure = EXPOSURE) -> Authelia:
    return Authelia(
        'authelia',
        exposure=exposure,
        image=IMAGE,
        redis_image=REDIS_IMAGE,
        canary_image=CANARY_IMAGE,
        target_image=TARGET_IMAGE,
        secrets=SECRETS_CIPHERTEXT,
        config_secrets=CONFIG_CIPHERTEXT,
        storage_key=STORAGE_KEY,
        writer_key=WRITER_KEY,
        spot_restore=SPOT_RESTORE,
        gated=(GATED,),
        fronts=FRONTS,
    )


def declared() -> Sequence[Component]:
    """The portal at the row its clients' issuer derives from, for the run that declares every application component (`test_apps_placement.py`)."""
    return (declare(exposure=sso_portal.PORTAL),)
