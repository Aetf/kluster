"""What `test_apps_splitpro.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

import sso_portal

from kluster import conventions
from kluster.components.apps import Fronts
from kluster.components.apps.splitpro import (
    AUTH,
    NAMESPACE,
    RECOVERY_KEY,
    SplitPro,
)
from kluster.components.apps.storage import SpotRestoreImages
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import PROXIED, Exposure, Held, Route
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The census's client, which the program hands the server.
(CLIENT,) = [client for client in conventions.sso.CLIENTS if client.name == 'splitpro']

#: The route row the server is declared with: its client's host, behind the
#: proxy, held as the land declares it.
EXPOSURE = Exposure(routes=(Held(Route(CLIENT.host, internet=PROXIED)),))

#: The pins it is declared with here: references that are no published image,
#: so a container carrying one carries that pin.
IMAGE = ImagePin('registry.example.invalid/splitpro', 'v9.9.9', f'sha256:{"a" * 64}')
DATABASE_IMAGE = ImagePin('registry.example.invalid/pgcron', '17.9', f'sha256:{"b" * 64}')
DRILL_IMAGE = ImagePin('registry.example.invalid/drill', '1.0', f'sha256:{"c" * 64}')

#: The ciphertexts it is handed, each naming what it stands for.
CIPHERTEXT_DATA = {
    'nextauth_secret': 'sealed-session-secret',
    'oidc_client_id': 'sealed-client-id',
    'oidc_client_secret': 'sealed-client-secret',
}
CIPHERTEXT = Ciphertext(AUTH, CIPHERTEXT_DATA)
RECOVERY_DATA = {'gcs_credentials': 'sealed-service-account-key'}
RECOVERY_CIPHERTEXT = Ciphertext(RECOVERY_KEY, RECOVERY_DATA)
DATABASE_WRITER_KEY_DATA = {'AWS_ACCESS_KEY_ID': 'sealed-barman-id', 'AWS_SECRET_ACCESS_KEY': 'sealed-barman-secret'}
DATABASE_WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(NAMESPACE, conventions.BackupFamily.BARMAN), DATABASE_WRITER_KEY_DATA
)
RECEIPTS_WRITER_KEY_DATA = {'AWS_ACCESS_KEY_ID': 'sealed-volsync-id', 'AWS_SECRET_ACCESS_KEY': 'sealed-volsync-secret'}
RECEIPTS_WRITER_KEY = Ciphertext(
    conventions.sealed.writer_key(NAMESPACE, conventions.BackupFamily.VOLSYNC), RECEIPTS_WRITER_KEY_DATA
)

FRONTS = Fronts(
    internet=InternetPoolMembers(
        node_private_ips={'cp-1': '10.0.1.11'},
        node_guas={'cp-1': '2001:db8:1::11'},
        dedicated_vip='10.0.1.99',
        balancer_v4='203.0.113.10',
        balancer_v6='2001:db8::10',
    ),
    worker_gua='2001:db8:70::10',
)
ZONE_IDS = {conventions.ZONE_PRIMARY: 'the-primary-zones-id'}


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def declared() -> Sequence[Component]:
    """The server, for the run that declares every application component (`test_apps_placement.py`).

    Handed the portal's issuer, so the run reads it as a client of the portal it declares.
    """
    return (
        SplitPro(
            'splitpro',
            exposure=EXPOSURE,
            client=CLIENT,
            issuer=sso_portal.ISSUER,
            image=IMAGE,
            database_image=DATABASE_IMAGE,
            drill_image=DRILL_IMAGE,
            auth=CIPHERTEXT,
            recovery_key=RECOVERY_CIPHERTEXT,
            database_writer_key=DATABASE_WRITER_KEY,
            receipts_writer_key=RECEIPTS_WRITER_KEY,
            spot_restore=SPOT_RESTORE,
            fronts=FRONTS,
            zone_ids=ZONE_IDS,
        ),
    )
