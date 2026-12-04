"""What `test_apps_qbittorrent.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from kluster import conventions
from kluster.components.apps import Fronts
from kluster.components.apps import qbittorrent as qbittorrent_app
from kluster.components.apps.qbittorrent import Qbittorrent
from kluster.components.apps.qbittorrent.seedwatch import Policy, Tracker
from kluster.components.apps.storage import SpotRestoreImages
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import REWRITE, Exposure, Gate, Port, Proxied, Route, SiteForward
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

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

#: The server's interface, gated from outside and at home, and its peer port.
PEER = Port('qb-peer', 41234, conventions.Transports.TCP_AND_UDP, internet=SiteForward())
SERVER = Exposure(routes=(Route('qb-ui', internet=Proxied(Gate.SESSION), lan=REWRITE),), ports=(PEER,))
#: seedwatch's interface, at home.
WATCH = Exposure(routes=(Route('qb-watch', lan=REWRITE),))

IMAGE = ImagePin('registry.example.invalid/qbittorrent', 'v9.9.9', f'sha256:{"7" * 64}')
WATCH_IMAGE = ImagePin('registry.example.invalid/seedwatch', 'v9.9.9', f'sha256:{"8" * 64}')


#: The API key's ciphertext, as the program reads it for the census row.
API_KEY_CIPHERTEXT = Ciphertext(
    conventions.sealed.QBITTORRENT_API_KEY,
    {key: f'sealed-{key}' for key in conventions.sealed.QBITTORRENT_API_KEY.keys},
)


#: The images the spot-restore of each backed claim runs, of the test's own.
SPOT_RESTORE = SpotRestoreImages(
    mover=ImagePin('registry.example.invalid/volsync', 'v9.9.9', f'sha256:{"7" * 64}'),
    judge=ImagePin('registry.example.invalid/volume-judge', 'v9.9.9', f'sha256:{"8" * 64}'),
)


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the VolSync family, its ciphertext naming the namespace."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.VOLSYNC),
        {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'},
    )


#: A policy with a string each of TOML's quoting has to carry: a category
#: outside ASCII, and a tracker whose name holds a quote.
POLICY = Policy(
    managed_categories=('动漫', 'films'),
    grace_hours=24,
    interval_minutes=60,
    dry_run=True,
    default_ratio=4,
    trackers={'tracker.example': Tracker(ratio=1.0), 'odd"name.example': Tracker(ratio=2.5, or_seed_days=30)},
)


def declared() -> Sequence[Component]:
    """The server and seedwatch beside it, for the run that declares every application component (`test_apps_placement.py`)."""
    server = Qbittorrent(
        'qbittorrent',
        exposure=SERVER,
        seedwatch_exposure=WATCH,
        policy=POLICY,
        image=IMAGE,
        seedwatch_image=WATCH_IMAGE,
        api_key=API_KEY_CIPHERTEXT,
        writer_key=writer_key(qbittorrent_app.NAME),
        spot_restore=SPOT_RESTORE,
        fronts=FRONTS,
        zone_ids=ZONE_IDS,
    )
    return (server, server.seedwatch)
