"""What `test_apps_immich.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import sso_portal
from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps import immich as immich_app
from kluster.components.apps.immich import CONFIG, REDIS, Immich
from kluster.conventions.routes import (
    REWRITE,
    Direct,
    Exposure,
    Held,
    Route,
)
from kluster.conventions.sso import Client, Factor, Grant, Issuer, Scope, TokenEndpointAuth
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

ROUTE = Route('im-photos', internet=Direct('uploads larger than the proxy accepts'), lan=REWRITE)
#: The route held, as it is while the legacy VPS keeps the name.
PHOTOS = Exposure(routes=(Held(ROUTE),))
#: The mobile app's own redirect, which immich hands the portal as it is.
MOBILE = 'app.immich:///oauth-callback'
CLIENT = Client(
    'im',
    'im-photos',
    ('/auth/login', '/user-settings'),
    policy=(Grant('im-users', Factor.TWO),),
    token_endpoint_auth=TokenEndpointAuth.BASIC,
    scopes=(Scope.OPENID, Scope.PROFILE),
    native=(MOBILE,),
)
ISSUER = Issuer('https://portal.example.invalid')

SERVER_IMAGE = ImagePin('registry.example.invalid/server', 'v9.9.9', f'sha256:{"1" * 64}')
ML_IMAGE = ImagePin('registry.example.invalid/ml', 'v9.9.9-openvino', f'sha256:{"2" * 64}')
REDIS_IMAGE = ImagePin('registry.example.invalid/redis', '9.9.9', f'sha256:{"3" * 64}')
EXPORTER_IMAGE = ImagePin('registry.example.invalid/exporter', 'v9.9.9', f'sha256:{"6" * 64}')
DATABASE_IMAGE = ImagePin('registry.example.invalid/postgresql', '19.99-standard-bookworm', f'sha256:{"4" * 64}')
VCHORD_IMAGE = ImagePin('registry.example.invalid/vchord', '1.9.9-19', f'sha256:{"7" * 64}')
DRILL_IMAGE = ImagePin('registry.example.invalid/drill', '1.0.0', f'sha256:{"5" * 64}')

REDIS_DATA = {key: f'AgB-ported-{key}' for key in REDIS.keys}
REDIS_CIPHERTEXT = Ciphertext(REDIS, REDIS_DATA)
CONFIG_DATA = {key: f'AgB-ported-{key}' for key in CONFIG.keys}
CONFIG_CIPHERTEXT = Ciphertext(CONFIG, CONFIG_DATA)

#: The archive bucket's sealed writer key.
ARCHIVE_KEY = Ciphertext(
    conventions.sealed.ARCHIVE_WRITER_KEY,
    {'AWS_ACCESS_KEY_ID': 'archive-id', 'AWS_SECRET_ACCESS_KEY': 'archive-secret'},
)


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the barman family, its ciphertext naming the namespace."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.BARMAN),
        {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'},
    )


def arguments(**changed: Any) -> dict[str, Any]:
    return {
        'exposure': PHOTOS,
        'client': CLIENT,
        'issuer': ISSUER,
        'server_image': SERVER_IMAGE,
        'ml_image': ML_IMAGE,
        'redis_image': REDIS_IMAGE,
        'exporter_image': EXPORTER_IMAGE,
        'database_image': DATABASE_IMAGE,
        'vchord_image': VCHORD_IMAGE,
        'drill_image': DRILL_IMAGE,
        'redis': REDIS_CIPHERTEXT,
        'config': CONFIG_CIPHERTEXT,
        'writer_key': writer_key(immich_app.NAMESPACE),
        'archive_key': ARCHIVE_KEY,
        'fronts': FRONTS,
    } | changed


def declared() -> Sequence[Component]:
    """immich, for the run that declares every application component (`test_apps_placement.py`).

    Handed the census's client, at its host and held as `PHOTOS` is, and the
    portal's issuer, so the run reads it as a client of the portal it declares.
    """
    photos = sso_portal.client('immich')
    exposure = Exposure(routes=(Held(replace(ROUTE, host=photos.host)),))
    return (Immich('immich', **arguments(exposure=exposure, client=photos, issuer=sso_portal.ISSUER)),)
