"""One run of the state backend's certificate check from the cluster: the server certificate the box serves.

**A program of its own.** The monitoring component renders this file into a
ConfigMap beside the run's settings (`components.monitoring.state_backend`),
and the `oci-sdk` image runs it with the interpreter it carries
(framework/ci.md §4). So it imports nothing of `kluster` and nothing beside
the standard library: the image holds the interpreter, the `oci` SDK and the
Debian base's `openssl`, and a test holds the imports to that. The one
external tool is `openssl`. Every number and name the check compares against
is a field of the settings, rendered from `kluster.lib.state_backend.settings`,
so the program carries none of its own.

**One check a run**, `<settings>` its one argument, the command of its own
CronJob, a row of the scheduled-job family. The row names
physical/state-backend.md §6, which routes each finding to its playbook, and
the run's log is where the finding is read: every verdict the check reaches
is printed as a line of its own, `certificate: FAILED — <what was measured>;
playbook: <document> §<section>`, or `certificate: ok — <what was measured>`
for a pass. A run exits 0 when every verdict passed and 1 otherwise, which is
what moves the CronJob's last success, or holds it where it was for the
family's `…Failed` and `…Stale` alerts. Before the handshake a run says what
it is about to check.

**The certificate** is read off one handshake, `openssl s_client -starttls
postgres -showcerts` against the box's address, with no credential: the box
sends its certificate before anything authenticates. The leaf, the first
certificate of the chain, is read with `openssl x509`, and the leaf alone is
checked: its validity window against the alert margin, and its SAN against
the address. The CA is not what a handshake proves, so no CA is read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import logging
import re
import subprocess as sp
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

__all__ = (
    'CERTIFICATE',
    'HANDSHAKE_TIMEOUT',
    'REBUILD_PLAYBOOK',
    'REISSUE_PLAYBOOK',
    'Openssl',
    'Settings',
    'SettingsRefused',
    'Verdict',
    'certificate',
    'main',
    'openssl',
)

log = logging.getLogger('state-backend-check')

#: The check, as each verdict names it.
CERTIFICATE = 'certificate'

#: The playbooks a finding sends the reader to, in the form an alert's
#: `playbook` field takes (`conventions.alert.Playbook`): an expiring or wrong
#: certificate is a re-issue, and a box that does not answer starts from the
#: rebuild path, which doubles as the diagnosis.
REISSUE_PLAYBOOK = 'docs/physical/state-backend.md §7.1'
REBUILD_PLAYBOOK = 'docs/physical/state-backend.md §7.3'

#: How long one `openssl` run may take. Wall-clock, since nothing here yields
#: to count turns; a handshake past it is no answer.
HANDSHAKE_TIMEOUT = 30
#: A certificate as `openssl s_client -showcerts` prints it. The chain is
#: printed leaf first, so the first block is the server's own certificate.
_PEM_CERTIFICATE = re.compile(r'-----BEGIN CERTIFICATE-----\n.*?-----END CERTIFICATE-----', re.S)
#: The validity window and the IP addresses of a SAN as `openssl x509 -noout
#: -startdate -enddate -ext subjectAltName -dateopt iso_8601` prints them.
_NOT_BEFORE = re.compile(r'^notBefore=(.+)$', re.M)
_NOT_AFTER = re.compile(r'^notAfter=(.+)$', re.M)
_IP_ADDRESS = re.compile(r'IP Address:([0-9A-Fa-f:.]+)')
_X509_DATE = '%Y-%m-%d %H:%M:%SZ'


class SettingsRefused(ValueError):
    """The run's settings are not what a run reads; the message names the field and what is wrong with it."""


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a run compares against: where the box is, and the alert margin."""

    address: str
    """The box's address, which the handshake dials and the leaf's SAN must carry."""
    port: int
    alert_margin: dt.timedelta
    """How much life the leaf must have left."""

    @staticmethod
    def read(path: Path) -> Settings:
        """The settings in `path`, refused by name unless each field is what a run reads."""
        try:
            raw: object = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            raise SettingsRefused(f'{path} is not JSON: {exc}') from exc
        if not isinstance(raw, dict):
            raise SettingsRefused('the settings must be a JSON object')
        fields = cast('dict[str, object]', raw)

        def text(name: str) -> str:
            value = fields.get(name)
            if not isinstance(value, str) or not value:
                raise SettingsRefused(f'the settings field {name!r} must be a non-empty string')
            return value

        def positive(name: str) -> int:
            value = fields.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise SettingsRefused(f'the settings field {name!r} must be a positive whole number')
            return value

        return Settings(
            address=str(ipaddress.ip_address(text('address'))),
            port=positive('port'),
            alert_margin=dt.timedelta(seconds=positive('alert_margin_seconds')),
        )


@dataclass(frozen=True)
class Verdict:
    """What one check found, and where a failure sends the reader: a pass names no playbook.

    Both carry what was measured, because a pass whose log says nothing about
    what it measured cannot be told from one that measured nothing.
    """

    check: str
    observed: str
    playbook: str | None = None

    @property
    def passed(self) -> bool:
        return self.playbook is None

    def __str__(self) -> str:
        if self.playbook is None:
            return f'{self.check}: ok — {self.observed}'
        return f'{self.check}: FAILED — {self.observed}; playbook: {self.playbook}'


# -- The certificate ------------------------------------------------------------

#: The seam the certificate check runs `openssl` through: its arguments after
#: `openssl`, and what it reads on its standard input.
Openssl = Callable[[Sequence[str], str], sp.CompletedProcess[str]]


def openssl(argv: Sequence[str], stdin: str) -> sp.CompletedProcess[str]:
    """One `openssl` run, bounded, its standard input `stdin` and then closed.

    Closed, because `s_client` reads its standard input once the handshake is
    done and keeps the connection open while it does: the end of the input is
    what ends a handshake that succeeded.
    """
    return sp.run(['openssl', *argv], input=stdin, capture_output=True, text=True, timeout=HANDSHAKE_TIMEOUT)


@dataclass(frozen=True)
class _Leaf:
    not_before: dt.datetime
    not_after: dt.datetime
    addresses: tuple[str, ...]


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ''


def _x509_date(output: str, pattern: re.Pattern[str]) -> dt.datetime:
    match = pattern.search(output)
    if match is None:
        raise ValueError(f'`openssl x509` printed no {pattern.pattern!r}: {output!r}')
    return dt.datetime.strptime(match.group(1).strip(), _X509_DATE).replace(tzinfo=dt.UTC)


def _leaf(pem: str, run: Openssl) -> _Leaf:
    """The leaf's validity window and the IP addresses its SAN carries, as `openssl x509` reads them."""
    completed = run(['x509', '-noout', '-startdate', '-enddate', '-ext', 'subjectAltName', '-dateopt', 'iso_8601'], pem)
    if completed.returncode != 0:
        raise ValueError(f'`openssl x509` could not read the leaf: {_first_line(completed.stderr)}')
    addresses = tuple(str(ipaddress.ip_address(it)) for it in _IP_ADDRESS.findall(completed.stdout))
    return _Leaf(
        not_before=_x509_date(completed.stdout, _NOT_BEFORE),
        not_after=_x509_date(completed.stdout, _NOT_AFTER),
        addresses=addresses,
    )


def certificate(settings: Settings, *, now: dt.datetime, run: Openssl = openssl) -> list[Verdict]:
    """The leaf the box serves: valid now, with more than the alert margin left, and naming the box's address.

    A box that does not complete the handshake is one finding, and nothing
    else is known that run. Otherwise every finding on the leaf is its own
    verdict: its window, which is not yet open, closed, or closing inside the
    margin, and its SAN, which does not carry the address.
    """
    address, port = settings.address, settings.port
    log.info('checking the server certificate %s:%d serves, over one TLS handshake and no credential', address, port)
    argv = ['s_client', '-connect', f'{address}:{port}', '-starttls', 'postgres', '-showcerts']
    try:
        completed = run(argv, '')
    except sp.TimeoutExpired:
        return [
            Verdict(
                CERTIFICATE,
                f'no answer from {address}:{port} within {HANDSHAKE_TIMEOUT}s — the box is down, or the packets are '
                'being dropped on the way',
                REBUILD_PLAYBOOK,
            )
        ]
    if completed.returncode != 0:
        why = _first_line(completed.stderr) or f'openssl exited {completed.returncode}'
        return [Verdict(CERTIFICATE, f'{address}:{port} did not complete a TLS handshake: {why}', REBUILD_PLAYBOOK)]
    pem = _PEM_CERTIFICATE.search(completed.stdout)
    if pem is None:
        return [
            Verdict(CERTIFICATE, f'{address}:{port} completed a handshake and served no certificate', REBUILD_PLAYBOOK)
        ]

    leaf = _leaf(pem.group(0) + '\n', run)
    remaining = leaf.not_after - now
    expires = leaf.not_after.date().isoformat()
    found: list[Verdict] = []
    if now < leaf.not_before:
        found.append(
            Verdict(
                CERTIFICATE,
                f'the server certificate is not valid until {leaf.not_before.isoformat()}',
                REISSUE_PLAYBOOK,
            )
        )
    elif remaining < dt.timedelta(0):
        found.append(Verdict(CERTIFICATE, f'the server certificate expired on {expires}', REISSUE_PLAYBOOK))
    elif remaining < settings.alert_margin:
        found.append(
            Verdict(
                CERTIFICATE,
                f'the server certificate expires on {expires}, {remaining.days} day(s) from now and inside the '
                f'{settings.alert_margin.days}-day alert margin',
                REISSUE_PLAYBOOK,
            )
        )
    if address not in leaf.addresses:
        listed = ', '.join(leaf.addresses) or 'no address'
        found.append(
            Verdict(
                CERTIFICATE,
                f'the server certificate names {listed} and not {address}, so every verify-full client refuses it',
                REISSUE_PLAYBOOK,
            )
        )
    if found:
        return found
    return [
        Verdict(
            CERTIFICATE,
            f'the server certificate names {address} and expires on {expires}, {remaining.days} day(s) from now',
        )
    ]


# -- The run ------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None, *, now: dt.datetime | None = None, run: Openssl = openssl) -> int:
    """The check, each verdict printed: 0 when every verdict passed, 1 otherwise."""
    parser = argparse.ArgumentParser(description="Check the state backend's server certificate from the cluster, once.")
    parser.add_argument('settings', type=Path, help='the run settings, a JSON file')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)

    settings = Settings.read(cast('Path', args.settings))
    verdicts = certificate(settings, now=now or dt.datetime.now(dt.UTC), run=run)
    for verdict in verdicts:
        if verdict.passed:
            log.info('%s', verdict)
        else:
            log.error('%s', verdict)
    return 0 if all(verdict.passed for verdict in verdicts) else 1


if __name__ == '__main__':
    sys.exit(main())
