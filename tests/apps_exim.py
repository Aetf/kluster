"""What `test_apps_exim.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from kluster import conventions
from kluster.components.apps.exim import SMTP, Exim
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin
from putils import Component

#: The pins the relay and its exporter are declared with here: references that
#: are no published image, so a container carrying one carries the pin.
IMAGE = ImagePin('registry.example.invalid/exim-relay', 'v9.9.9', f'sha256:{"e" * 64}')
EXPORTER = ImagePin('registry.example.invalid/exim_exporter', 'v9.9.8', f'sha256:{"d" * 64}')

#: The ciphertexts it is handed, each naming what it stands for.
SMTP_DATA = {'smtp_user': 'sealed-account', 'smtp_pass': 'sealed-app-password'}
SMTP_CIPHERTEXT = Ciphertext(SMTP, SMTP_DATA)
DKIM_DATA = {'tls.key': 'sealed-dkim-key'}
DKIM = Ciphertext(conventions.sealed.DKIM_EXIM, DKIM_DATA)


def declared() -> Sequence[Component]:
    """The relay, for the run that declares every application component (`test_apps_placement.py`)."""
    return (Exim('exim', image=IMAGE, exporter=EXPORTER, smtp=SMTP_CIPHERTEXT, dkim=DKIM),)
