"""The date `sealing` reads, in every suite: one inside the committed sealing certificate's validity.

A sealing command refuses a certificate that has expired
(`kluster.scripts.credentials.sealing`), and the one it reads unless told
otherwise is the committed one, whose end is a date like any other. A case
about what a command seals, asks or refuses takes a certificate in force as
given, so it is given a date at which that one is (testing.md §7 item 5).
`tests/conftest.py` installs it for the session.

What it replaces is the name `sealing` reads the date by, and the date is read
off the certificate, so a new one committed brings its own. `kubeseal` reads
the real date whatever stands here, so a certificate that the tool itself
seals to is stamped from the real one.
"""

from __future__ import annotations

import datetime as dt

import pytest
from cryptography import x509

from kluster import conventions
from kluster.scripts.credentials import sealing


def install(patch: pytest.MonkeyPatch) -> None:
    """Have `sealing` read a date an hour into the committed certificate's validity, for the length of `patch`."""
    committed = x509.load_pem_x509_certificate(conventions.SEALING_CERTIFICATE.read_bytes())
    at = committed.not_valid_before_utc + dt.timedelta(hours=1)
    patch.setattr(sealing, '_now', lambda: at)
