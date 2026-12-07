"""The alert payload: what every post to the ops repository's dispatch intake carries.

An alert raised outside the cluster travels as a `repository_dispatch` into the
ops repository (cluster/architecture.md §4.3): the event type below, and a
client payload whose keys are `FIELDS`. Two sides spell it. The posting side
is, in this repository, the one producer `.github/workflows/alert.yml`, which
every workflow raising an alert calls rather than posting for itself, and in
the ops repository, that repository's own workflows. The receiving side is the
ops repository's dispatch handler. Neither ops-repository side is built;
operations.md §4 says what of the contract is.

The ops repository's sides are workflows, which no import reaches, so for
them the module lives here for the reason `conventions.forge`'s logins do:
they spell it as literals, and the handler's spelling is the ops
repository's to hold, since nothing here can read it. What reaches the
producer's post -- the inputs a caller passes, and the variable each arrives
in -- is held in `tests/test_conventions.py`.

**The cluster's alerts read `Tier` and `Playbook` as definitions**, so that an
alert alertmanager posts carries the fields a dispatch does, spelled the same
way (cluster/architecture.md §4.3): `components.monitoring.rules` labels and
annotates every rule it declares with them, and each row of the scheduled-job
family in `conventions.schedule` names its playbook by one.

Read qualified -- `conventions.alert.EVENT`, `conventions.alert.Tier` --
because the names are common nouns that mean this one thing only while the
alert stands beside them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import final

#: The `event_type` of the dispatch, and the one entry of the handler's
#: `types:` filter. A producer that spells it differently posts a dispatch
#: GitHub accepts with a `204` and the handler never sees, so it is spelled
#: here and every other spelling is held to it.
EVENT = 'kluster-alert'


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
    #: nothing else. Until that issue leg is proven, Home Assistant holds the
    #: alert as a persistent notification as well, with no push
    #: (operations.md §4).
    ROUTINE = 'routine'
    #: A check-in with neither push nor issue: it restarts a timer on the Home
    #: Assistant side, whose expiry is the push (operations.md §4).
    HEARTBEAT = 'heartbeat'


@dataclass(frozen=True)
class Playbook:
    """Where an alert's response procedure is written: a document, from the repository's root, and a section.

    For an alert the cluster raises of either delivered tier, `URGENT` or
    `ROUTINE`, the section holds an entry named for the alert, whose name
    `tests/test_monitoring.py` finds there (operations.md §5), so the alert's
    name and its playbook together lead to the response.
    """

    document: str
    section: str

    def __str__(self) -> str:
        """The form the payload's `playbook` field takes (`FIELDS`)."""
        return f'{self.document} §{self.section}'


#: The keys of the client payload, every one of them sent on every alert.
#:
#: - `source`: the workflow that raised it, as `<repository>/<workflow>`, where
#:   `<workflow>` is the workflow's file name without the suffix --
#:   `kluster/drift`, `kluster-ops/probes`.
#: - `tier`: a `Tier`.
#: - `key`: the alert's identity for deduplication, which is the `source`
#:   unless the workflow raises several distinct alerts and names each.
#: - `summary`: one line, static, authored with the alert.
#: - `playbook`: where the response procedure is written, as a document and
#:   a section -- `docs/framework/ci.md §3.1` -- which the handler renders as a
#:   link. An alert without one is not shipped (cluster/architecture.md §4.3).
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
