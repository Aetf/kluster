"""What Let's Encrypt still issues for each exact set of names, and the rule a rebuild goes by (operations.md §3.5).

`LIMIT` certificates may be issued for one exact set of names, whoever asks,
and one more each `REFILL`: a bucket that is full again after `LIMIT` times
`REFILL` with none taken (https://letsencrypt.org/docs/rate-limits/, "New
Certificates per Exact Set of Identifiers"). So wherever the bucket stood when
a `WINDOW` began, it holds at least `LIMIT` less what was issued in it, and a
run goes where that leaves `NEEDED`.

What was issued is read off Cert Spotter as declarative/dns.md §1.2 reads it,
under that section's rule for how far Cert Spotter has read the logs.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from kluster.scripts.drill import record
from kluster.scripts.drill.readings import NoReading, Reading, failed
from kluster.scripts.drill.tools import Completed

LIMIT = 5
REFILL = dt.timedelta(hours=34)

#: The certificates of one set a run may need: the one it issues, and the one
#: a second bootstrap issues where etcd is lost again.
NEEDED = 2
#: The most that may have been issued for a set in a `WINDOW`.
MOST = LIMIT - NEEDED

#: How far ahead of the issuance Let's Encrypt dates a certificate's
#: not-before, a little under an hour (`GenerateValidity`,
#: https://github.com/letsencrypt/boulder/blob/main/issuance/cert.go).
BACKDATED = dt.timedelta(hours=1)
#: How far back a not-before still counts: the time an empty bucket takes to fill.
WINDOW = LIMIT * REFILL + BACKDATED

#: Let's Encrypt, in the name of an issuer.
ORGANIZATION = "O=Let's Encrypt"

#: How far Cert Spotter has read each log it monitors.
LOGS = 'https://feeds.sslmate.com/ct_logs.csv'
#: How far behind a log Cert Spotter may stand, and so how old a certificate is that every answer shows.
BEHIND = dt.timedelta(days=1)


def query(zone: str, after: str | None) -> str:
    """Cert Spotter's unexpired certificates for `zone` and every name under it, those behind the id `after`."""
    asked = [('domain', zone), ('include_subdomains', 'true'), ('expand', 'dns_names'), ('expand', 'issuer')]
    return 'https://api.certspotter.com/v1/issuances?' + urllib.parse.urlencode(
        [*asked, *([('after', after)] if after is not None else [])]
    )


@dataclass(frozen=True)
class Issued:
    """One certificate of an answer."""

    id: str
    issuer: str
    names: frozenset[str]
    not_before: dt.datetime


def stale(feed: Completed, at: dt.datetime) -> NoReading | None:
    """Why Cert Spotter's answers are no reading at `at`, or None where it has read every log."""
    if not feed.ok:
        return failed(feed, 'the read of how far Cert Spotter has read the logs')
    try:
        logs = [
            (row, dt.datetime.fromtimestamp(int(row['verified_max_timestamp'] or 0) // 1000, dt.UTC))
            for row in csv.DictReader(feed.out.splitlines())
            if row['enabled'] == 'true'
        ]
        behind = [
            f'{row["name"]} (read to {record.stamp(read_to)})'
            for row, read_to in logs
            if row['num_sth_attempts_1'] == row['num_sth_errors_1']
            or (row['verified_position'] != row['max_sth_size'] and read_to < at - BEHIND)
        ]
    except (KeyError, ValueError, TypeError):
        return NoReading('what Cert Spotter printed of the logs it reads is not its list of them')
    if behind:
        return NoReading(f'Cert Spotter is behind in {", ".join(behind)}')
    if not logs or max(read_to for _, read_to in logs).date() < at.date():
        return NoReading('Cert Spotter has read no entry of today')
    return None


def page(answer: Completed) -> Reading[list[Issued]]:
    """The certificates of one answer of Cert Spotter's."""
    if not answer.ok:
        return failed(answer, 'the query of Cert Spotter')
    try:
        return [
            Issued(
                id=str(row['id']),
                issuer=str(row['issuer']['name']),
                names=frozenset(cast('list[str]', row['dns_names'])),
                not_before=dt.datetime.fromisoformat(row['not_before']),
            )
            for row in cast('list[dict[str, Any]]', json.loads(answer.out))
        ]
    except (KeyError, ValueError, TypeError):
        return NoReading('what Cert Spotter answered is not a list of certificates')


def spent(
    issued: Sequence[Issued], names: frozenset[str], held: dt.datetime | None, at: dt.datetime
) -> Reading[list[dt.datetime]]:
    """The not-before of each certificate for exactly `names` that counts at `at`, in order.

    `held` is that of the certificate the cluster holds. `issued` is every
    unexpired one, so it is not whole without `held`, unless `held` is so
    recent that no log shows it yet.
    """
    found = [each.not_before for each in issued if each.names == names and ORGANIZATION in each.issuer]
    if held is not None and held not in found:
        if held < at - BEHIND:
            return NoReading(f'the answer lacks the certificate the cluster holds, from {record.stamp(held)}')
        found.append(held)
    return sorted(each for each in found if each > at - WINDOW)


def admitted_at(counted: Sequence[dt.datetime]) -> dt.datetime | None:
    """When no more than `MOST` of `counted`, in order, are left in the window; None where no more are now."""
    return counted[-MOST - 1] + WINDOW if len(counted) > MOST else None
