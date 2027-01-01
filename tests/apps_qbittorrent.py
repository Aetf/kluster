"""What `test_apps_qbittorrent.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from exposure_fronts import FRONTS

from kluster import conventions
from kluster.components.apps import qbittorrent as qbittorrent_app
from kluster.components.apps.qbittorrent import Qbittorrent
from kluster.components.apps.qbittorrent.seedwatch import Policy, Tracker
from kluster.conventions.routes import PROXIED, REWRITE, Exposure, Gate, Port, Route, SiteForward, Ungated
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The server's interface, gated from outside and ungated at home, and its peer port.
PEER = Port('qb-peer', 41234, conventions.Transports.TCP_AND_UDP, internet=SiteForward())
SERVER = Exposure(
    routes=(Route('qb-ui', internet=PROXIED, lan=Ungated('an application'), gate=Gate.SESSION),), ports=(PEER,)
)
#: seedwatch's interface, gated at home.
WATCH = Exposure(routes=(Route('qb-watch', lan=REWRITE, gate=Gate.SESSION),))

IMAGE = ImagePin('registry.example.invalid/qbittorrent', 'v9.9.9', f'sha256:{"7" * 64}')
WATCH_IMAGE = ImagePin('registry.example.invalid/seedwatch', 'v9.9.9', f'sha256:{"8" * 64}')


#: The API key's ciphertext, as the program reads it for the census row.
API_KEY_CIPHERTEXT = Ciphertext(
    conventions.sealed.QBITTORRENT_API_KEY,
    {key: f'sealed-{key}' for key in conventions.sealed.QBITTORRENT_API_KEY.keys},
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
        fronts=FRONTS,
    )
    return (server, server.seedwatch)
