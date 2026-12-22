"""The alert census: the tiers, the playbook, and the fields every alert a workflow raises carries.

An alert raised outside the cluster is written by the workflow that raised it
(cluster/architecture.md §4.3): one issue in the ops repository per `key`,
which a repeat comments on. In this repository the one writer is the
producer, `.github/workflows/alert.yml`, which every workflow raising an alert
calls rather than writing for itself, and whose step builds the issue from
`FIELDS` (`kluster.scripts.alert`). What reaches that step -- the inputs a
caller passes, and the variable each arrives in -- is held in
`tests/test_conventions.py`.

**The cluster's alerts read `Tier` and `Playbook` as definitions**, so that an
alert alertmanager posts carries the fields a workflow's alert does, spelled
the same way (cluster/architecture.md §4.3): `components.monitoring.rules`
labels and annotates every rule it declares with them, and each row of the
scheduled-job family in `conventions.schedule` names its playbook by one.

Read qualified -- `conventions.alert.Tier`, `conventions.alert.FIELDS` --
because the names are common nouns that mean this one thing only while the
alert stands beside them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import final


@final
class Tier(StrEnum):
    """How an alert is delivered, which is decided by what it asks of a human (cluster/architecture.md §4.3).

    A producer says what kind of alert it is raising and never how to deliver
    it. An alert is `URGENT` only by the operator's ruling, and every alert of
    neither `URGENT` nor `HEARTBEAT` is delivered as `ROUTINE` is.
    """

    #: Act within minutes, or an outage or a data loss grows: a phone push
    #: from Home Assistant, and nothing else.
    URGENT = 'urgent'
    #: Read and acted on in the ordinary course of work, since nothing grows
    #: in the hours it waits: one issue in the ops repository per alert, and
    #: nothing else.
    ROUTINE = 'routine'
    #: A check-in with neither push nor issue: it restarts a timer on the Home
    #: Assistant side, whose expiry is the push (operations.md §4).
    HEARTBEAT = 'heartbeat'


@dataclass(frozen=True)
class Playbook:
    """Where an alert's response procedure is written: a document, from the repository's root, and a section.

    For an alert of either delivered tier, `URGENT` or `ROUTINE`, whether the
    cluster raises it or a workflow does, the section holds an entry named for
    the alert (operations.md §5), so the alert's name and its playbook
    together lead to the response. A workflow's alert is named by its `key`
    (`FIELDS`).
    """

    document: str
    section: str

    def __str__(self) -> str:
        """The form an alert's `playbook` field takes (`FIELDS`)."""
        return f'{self.document} §{self.section}'


#: The fields of an alert a workflow raises, every one of them on every alert.
#:
#: - `source`: the workflow that raised it, as `<repository>/<workflow>`, where
#:   `<workflow>` is the workflow's file name without the suffix --
#:   `kluster/drift`, `kluster-ops/probes`.
#: - `tier`: a `Tier`.
#: - `key`: the alert's identity for deduplication, which is the `source`
#:   unless the workflow raises several distinct alerts and names each.
#: - `summary`: one line, static, authored with the alert.
#: - `playbook`: where the response procedure is written, as a document and
#:   a section -- `docs/framework/ci.md §3.1` -- which holds an entry named
#:   for the `key` (`Playbook`). An alert without one is not shipped
#:   (cluster/architecture.md §4.3).
#: - `run`: the URL of the run that raised it.
#: - `details`: free text, possibly empty -- a commit subject, a probe's
#:   verdicts. Never a credential, a token or a secret-bearing URL: the issue
#:   it lands in is private, and that is the whole of the content rule.
FIELDS = ('source', 'tier', 'key', 'summary', 'playbook', 'run', 'details')

#: The fields a producer fills in from the run itself, so that the workflow
#: raising an alert never passes them: where it came from and which run it
#: was are facts GitHub already knows, and a caller that typed them could
#: only get them wrong.
COMPUTED = ('source', 'run')
