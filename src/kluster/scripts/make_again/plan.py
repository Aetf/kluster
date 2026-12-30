"""What is left to make again: a function of what `apps` declares and of one reading of the cluster.

No record is kept of a run, so the same two readings say where a run that was
stopped goes on. What they call for falls in two halves: `plan`, up to the
apply, and `claim_stage` and `to_give_back`, after it.

**An apply takes over an object that has the name of one it makes.** So what
a stopped apply had made and not written to the state is handed to the next
as it stands. What must not be taken over is cleared first: a claim being
deleted, what it owned, the `Cluster` of a database whose claims are gone,
and the cache volume of a claim's copies, which is on the node the claim was
on and would hold the next copy there.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, timedelta

from kluster.scripts.backup_bucket.repository import Snapshot

from .declared import Claim, Database, Declared, Resource
from .live import Live, mounts
from .objects import Ref

#: The line restic prints of the copy it restores, in what VolSync keeps of a
#: mover's log, and the one it prints where the repository holds none.
RESTORING = re.compile(r'^restoring snapshot .*$', re.MULTILINE)
NO_COPY = 'No eligible snapshots found'

#: The line a source's mover prints over a claim that holds no file, of which
#: it takes no copy.
HELD_NOTHING = 'Directory is empty skipping backup'


@dataclass(frozen=True)
class Work:
    """What stands between one reading of the cluster and everything declared standing again."""

    claims: tuple[Claim, ...]
    """The claims of which something is gone."""
    databases: tuple[Database, ...]
    """The databases to make again."""
    refused: Mapping[Ref, str]
    """The databases that are gone and are not made again, each with the reason."""
    stop: tuple[Ref, ...]
    """The workloads still held at a count above zero beside a database that is gone."""
    delete: tuple[Ref, ...]
    """What is in the way of the apply and is not being deleted yet."""
    awaited: tuple[Ref, ...]
    """What has to be gone before the apply."""
    make: tuple[Resource, ...]
    """What the apply makes."""
    record: tuple[Resource, ...]
    """What stands and the state does not hold, which the same apply writes there."""


def cache_of(claim: Ref) -> Ref:
    """The claim of the cache the copies of `claim` keep, as VolSync names it (`getCacheName`, controllers/mover/restic)."""
    return claim._replace(name=f'volsync-src-{claim.name}-cache')


def plan(declared: Declared, live: Live, without: Mapping[Ref, str], *, applied: bool) -> Work:
    """What is left to do up to the apply.

    `without` is the databases not to make again, with the reason for each.
    `applied` is whether the apply has ended since `declared` was read, and so
    has written down all it was handed.
    """
    gone = tuple(it for it in declared.databases if live.gone(it.ref))
    refused = {it.ref: without[it.ref] for it in gone if it.ref in without}
    refused |= {
        it.ref: f'{stray} runs beside it, and `apps` declares no count to give back'
        for it in gone
        if it.ref not in refused
        for stray in live.workloads(it.ref.namespace)
        if stray not in declared.counts and live.count(stray)
    }
    databases = tuple(it for it in gone if it.ref not in refused)
    claims = tuple(it for it in declared.claims if not all(live.stands(held.ref) for held in it.resources))

    beside = {it.ref.namespace for it in databases}
    stop = tuple(it for it in declared.counts if it.namespace in beside and live.count(it))
    stopping = [pod for it in declared.counts if it.namespace in beside for pod in live.pods_of(it)]

    lost = [it.ref for it in claims if not live.stands(it.ref)]
    caches = [cache_of(it) for it in lost]
    holding = [
        pod for claim in lost if claim in live.objects for pod, it in live.pods(claim.namespace) if mounts(it, claim)
    ]
    instances = [held for it in databases for held in live.claims_of(it.ref)]
    make = (
        *(held for it in claims for held in it.resources if not live.stands(held.ref)),
        *(it.resource for it in databases),
    )
    standing = (*(held for it in declared.claims for held in it.resources), *(it.resource for it in declared.databases))
    record = tuple(it for it in standing if not applied and not it.recorded and live.stands(it.ref) and it not in make)
    in_the_way = [it for it in (*caches, *(database.ref for database in databases), *holding) if it in live.objects]
    return Work(
        claims,
        databases,
        refused,
        stop,
        tuple(it for it in in_the_way if live.get(it, 'metadata', 'deletionTimestamp') is None),
        tuple(
            dict.fromkeys(
                it
                for it in (*in_the_way, *stopping, *instances, *(resource.ref for resource in make))
                if it in live.objects
            )
        ),
        make,
        record,
    )


@dataclass(frozen=True)
class Restoring:
    """The claim is not filled yet, and a pod of its application waits for it."""


@dataclass(frozen=True)
class Unclaimed:
    """The claim is not filled, and no pod that mounts it is asked for, so nothing fills it."""


@dataclass(frozen=True)
class Filled:
    """The claim is bound."""

    said: str
    """What it was filled from."""


@dataclass(frozen=True)
class Emptied:
    """The claim came back empty, and neither its repository nor a `may_be_empty` declaration accounts for it."""

    said: str
    left: Snapshot | None
    """The newest copy from before it was made: a current one where one is left, else a hidden one, or None where the bucket lists neither."""


@dataclass(frozen=True)
class Unread:
    """The claim is bound, and its restore's log names neither a copy nor that there was none."""

    said: str


def _empty_stage(claim: Claim, live: Live, found: Sequence[Snapshot], *, newly_made: bool) -> Filled | Emptied:
    """Classify a bound backed claim whose restore logged `NO_COPY` from its bucket versions, source status, and declaration."""
    # The cluster cuts the moment to the second, and no copy of a claim is stored, nor a run over it ended, within its first.
    made = live.made(claim.ref) + timedelta(seconds=1)
    before = [it for it in found if it.stored < made]
    current = [it for it in found if not it.hidden]

    if before:
        if before_current := [it for it in before if not it.hidden]:
            oldest = min(it.stored for it in before_current).astimezone(UTC)
            newest = max(before_current, key=lambda it: it.stored)
            point = f'; its restore asked for {claim.point}' if claim.point is not None else ''
            return Emptied(
                f'came back EMPTY, and its repository holds {len(before_current)} current snapshot(s) from before it '
                f'was made (oldest at {oldest:%Y-%m-%d %H:%M:%SZ}, newest at {newest.stored.astimezone(UTC):%Y-%m-%d %H:%M:%SZ}){point}',
                newest,
            )
        newest = max(before, key=lambda it: it.stored)
        return Emptied(
            f'came back EMPTY, and its repository holds {len(before)} hidden snapshot(s) from before it was made '
            f'(newest at {newest.stored.astimezone(UTC):%Y-%m-%d %H:%M:%SZ})',
            newest,
        )

    ran = live.last_run(claim.ref)
    if ran is not None and ran < made:
        said = (
            f'came back EMPTY, and its source had run at {ran.astimezone(UTC):%Y-%m-%d %H:%M:%SZ}, before it was made'
        )
        if claim.may_be_empty is None:
            return Emptied(said, None)
        # The declaration accounts for a claim nobody has written to, and not for copies that are gone.
        if HELD_NOTHING in (log := live.last_log(claim.ref)):
            return Filled(f'{said}, and found it empty, as it may be: {claim.may_be_empty}')
        held = '; '.join(log.splitlines()) or 'nothing'
        return Emptied(f'{said}; it may be empty, and that run does not say it was, its log holding: {held}', None)

    if claim.may_be_empty is not None:
        return Filled(f'came back EMPTY, as it may be: {claim.may_be_empty}')

    if not current:
        return Emptied('came back EMPTY: its repository holds no snapshot, and it is not declared `may_be_empty`', None)

    newest = max(it.stored for it in current).astimezone(UTC)
    if newly_made:
        return Emptied(
            f'came back EMPTY: its repository holds no snapshot from before it was made '
            f'(only {len(current)} taken since, newest at {newest:%Y-%m-%d %H:%M:%SZ}), '
            'and it is not declared `may_be_empty`',
            None,
        )

    return Filled(
        f'came back EMPTY when made, and its repository holds {len(current)} snapshot(s) taken since '
        f'(newest at {newest:%Y-%m-%d %H:%M:%SZ}), none from before it was made'
    )


def claim_stage(
    claim: Claim,
    live: Live,
    snapshots: Callable[[], Sequence[Snapshot]],
    *,
    newly_made: bool,
) -> Restoring | Unclaimed | Filled | Emptied | Unread:
    """How far `claim` has come since it was last made.

    `snapshots` is invoked only when `claim` is backed, `Bound`, and its
    restore logged `NO_COPY`. `newly_made` is whether it was made to bring a
    lost one back, and so is no first land that stands.
    """
    if live.get(claim.ref, 'status', 'phase') != 'Bound':
        asked = any(
            live.count(it) and mounts(live.get(it, 'spec', 'template'), claim.ref)
            for it in live.workloads(claim.ref.namespace)
        )
        return Restoring() if asked else Unclaimed()
    if claim.restore is None:
        return Filled('came back empty: no copy is kept of it')
    logs = str(live.get(claim.restore, 'status', 'latestMoverStatus', 'logs') or '')
    if line := RESTORING.search(logs):
        return Filled(line[0])
    if NO_COPY in logs:
        return _empty_stage(claim, live, snapshots(), newly_made=newly_made)
    return Unread(f'{claim.restore} says nothing of the copy it restored')


def to_give_back(declared: Declared, live: Live, namespace: str) -> dict[Ref, int]:
    """The count of each workload of `namespace` that is held at zero and declared above it."""
    return {
        it: count
        for it, count in declared.counts.items()
        if it.namespace == namespace and it in live.objects and count and not live.count(it)
    }
