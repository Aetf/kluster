"""The stores a rebuild carries across the loss: each copied once nothing writes it, and read against that copy once it is back.

A store is a backed claim, a database of `apps`, or a metrics store. Its
**copy** is what the rebuilt cluster starts it from: a snapshot of the claim
by its VolSync source, a base backup of the database, a run of the metrics
store's backup job. What each copy was is kept, so that the close can say of
each store whether it came back from that one (docs/operations.md §3.5).

**A round takes its copies at once** (`copy_all`). One loop reads the cluster
whole, gives every copy its turn over that reading, and pauses, so no store
waits for another, and each wait is for a condition the cluster reports.

A copy that fails ends as such by name, and the round goes on until the rest
have ended, so that nothing is left under way and every failure is said.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, override

from kluster import conventions
from kluster.conventions.schedule import METRICS_BACKUPS
from kluster.lib import Refused
from kluster.lib.monitoring.vmsingle import vmsingle_workload
from kluster.scripts.backup_bucket import hide, rclone
from kluster.scripts.drill.record import Verdict
from kluster.scripts.drill.tools import Completed
from kluster.scripts.make_again import live
from kluster.scripts.make_again.live import Live, mounts
from kluster.scripts.make_again.objects import (
    BACKUP,
    CLAIM,
    DATABASE,
    DEPLOYMENT,
    DESTINATION,
    JOB,
    KINDS,
    SOURCE,
    Ref,
    at,
    items,
)
from kluster.scripts.make_again.plan import NO_COPY, RESTORING
from kluster.scripts.make_again.run import COMPLETED, FAILED, FIRST_TIMELINE
from kluster.scripts.make_again.verdict import Position, forks, lsn

#: The pause between two readings of the cluster, in seconds, while the
#: applications may be stopped behind what is waited for.
PAUSE = 2.0

#: How many claims are copied at once. A mover is limited to 1 GiB and half a
#: CPU (`components.apps.storage`), so this many take at most 8 GiB and 4 CPUs
#: of the worker's 32 GiB and 16, where every one of them runs whose claim is
#: on it.
MOVERS = 8

#: The line VolSync keeps of a mover's log for the snapshot it took, and the
#: one for a claim that holds no file, of which it takes none.
SAVED = re.compile(r'^snapshot (?P<id>[0-9a-f]+) saved', re.MULTILINE)
HELD_NOTHING = 'Directory is empty skipping backup'

#: What `vmbackup` and `vmrestore` each say at their end: the size of the
#: whole backup, whatever of it had to be sent (`lib/backup/actions`).
BACKED_UP = re.compile(r'backed up (?P<bytes>\d+) bytes in ')
RESTORED = re.compile(r'restored (?P<bytes>\d+) bytes from backup in ')

#: The init container of a metrics store that runs `vmrestore`.
RESTORE_CONTAINER = 'restore'

#: How many clients a database has, the operator's own, which are `postgres`, left out.
CLIENTS = "select count(*) from pg_stat_activity where backend_type = 'client backend' and usename <> 'postgres'"


type Pause = Callable[[float], None]


class Runner(Protocol):
    """Starts one command and hands back what it printed."""

    def __call__(self, argv: Sequence[str], *, stdin: str | None) -> Completed: ...


@dataclass(frozen=True)
class Kubectl(live.Kubectl):
    """The cluster as `make_again` reads and changes it, with what a copy needs beside; each command is started by `start`."""

    start: Runner

    @override
    def _run(self, *arguments: str, what: str, stdin: str | None = None) -> str:
        done = self.start(['kubectl', '--kubeconfig', str(self.kubeconfig), *arguments], stdin=stdin)
        if not done.ok:
            raise Refused(f'{what}: {done.said}')
        return done.out

    def trigger(self, source: Ref, tag: str) -> None:
        """Have `source` copy its claim once, under `tag`; it keeps to no schedule until the tag is taken off."""
        _ = self._run(*patch(source, trigger(tag)), what=f'triggering {source}')

    def run_backup(self, store: str, name: str) -> None:
        """Make the Job `name` of the metrics store `store`'s backup CronJob."""
        backup = METRICS_BACKUPS[store]
        _ = self._run(
            'create', 'job', '-n', backup.namespace, name, f'--from=cronjob/{backup.cronjob}',
            what=f'the backup of the {store} store',
        )  # fmt: skip

    def said(self, ref: Ref, *container: str) -> str:
        """The whole log of `ref`, of `container` where one is named and otherwise of every one."""
        named = [f'--container={it}' for it in container] or ['--all-containers']
        return self._run(
            'logs', '-n', ref.namespace, f'{KINDS[ref.kind]}/{ref.name}', *named, '--tail=-1', what=f'the log of {ref}'
        )

    def query(self, database: Ref, primary: str, statement: str) -> str:
        """What `statement` answers in `database`."""
        return self._in_pod(
            database, primary, 'psql', '-d', 'postgres', '-AtXqc', statement, what=f'a query of {database}'
        ).strip()


def trigger(tag: str | None) -> Mapping[str, object]:
    """The change of a source's spec that has it copy once under `tag`, or with None the one that gives it back to its schedule."""
    return {'spec': {'trigger': {'manual': tag}}}


def patch(ref: Ref, change: Mapping[str, object]) -> tuple[str, ...]:
    """The words of `kubectl` that merge `change` into `ref`."""
    return ('patch', '-n', ref.namespace, KINDS[ref.kind], ref.name, '--type=merge', '-p', json.dumps(change))


def key(ref: Ref) -> str:
    """`ref` as the record names a store of its kind."""
    return f'{ref.namespace}/{ref.name}'


def named(kind: str, name: str) -> Ref:
    """The object of `kind` that `key` gave `name`."""
    namespace, _, name = name.partition('/')
    return Ref(namespace, kind, name)


def sources(held: Live) -> tuple[Ref, ...]:
    """The source of every backed claim: what carries its retention class."""
    return tuple(
        sorted(
            ref
            for ref, it in held.objects.items()
            if ref.kind == SOURCE and at(it, 'metadata', 'labels', conventions.RETENTION_LABEL) is not None
        )
    )


def carried(held: Live, *, claims: Sequence[str], databases: Sequence[str]) -> tuple[tuple[Ref, ...], tuple[Ref, ...]]:
    """The source of each of `claims`, and each of `databases`; refused where the cluster backs up any other, or lacks one.

    `claims` and `databases` are what the program declares. A store that
    either reading passed over would be ended with no last copy of it.
    """
    found = sources(held)
    # A restore drill's throwaway cluster archives nothing, and is no store.
    archiving = tuple(
        sorted(
            ref
            for ref, it in held.objects.items()
            if ref.kind == DATABASE and any(at(each, 'isWALArchiver') for each in items(it, 'spec', 'plugins'))
        )
    )
    for what, declared, read in (('backed claim', claims, found), ('database', databases, archiving)):
        here = {key(it) for it in read}
        if not declared or here != set(declared):
            raise Refused(
                f'the stores are not read whole. A {what} that is declared and not backed up by the cluster: '
                f'{", ".join(sorted(set(declared) - here)) or "none"}; one the cluster backs up and is not declared: '
                f'{", ".join(sorted(here - set(declared))) or "none"}; declared in all: {len(declared)}'
            )
    return found, archiving


def repository(held: Live, source: Ref) -> hide.Prefix:
    """Where the copies of the claim of `source` are in the bucket: the repository's Secret has the claim's base name."""
    (prefix,) = hide.prefixes(
        source.namespace, claims=(str(held.get(source, 'spec', 'restic', 'repository')),), databases=()
    )
    return prefix


def snapshots(prefix: hide.Prefix, outputs: Mapping[str, object], *, stack: str) -> tuple[str, ...]:
    """Every snapshot the repository `prefix` lists, each of which holds files: VolSync takes none of an empty claim.

    `outputs` are those of `stack`, which holds the writer keys.
    """
    printed = rclone.run(
        ['lsf', '--files-only', f'{prefix.source}snapshots/'],
        rclone.environment(rclone.scope_key(outputs, prefix.scope, stack=stack)),
        scope=prefix.scope,
        what=f'the snapshots of {prefix.address}',
    )
    return tuple(line for line in printed.splitlines() if line)


def snapshot_taken(held: Live, source: Ref) -> str | None:
    """The snapshot the last copy of `source` took, or None where its log names none."""
    line = SAVED.search(str(held.get(source, 'status', 'latestMoverStatus', 'logs') or ''))
    return line['id'] if line else None


# --------------------------------------------------------------------------
# The copies.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Taken:
    """The copy is whole."""

    kept: object
    """What the store is held to once it is back, as the record keeps it."""


@dataclass(frozen=True)
class Broken:
    """The copy failed, or is none."""

    why: str


@dataclass(frozen=True)
class Awaited:
    """The copy is not whole yet."""

    what: str


type Turn = Taken | Broken | Awaited


class Copy(Protocol):
    """One store's copy: each turn does what one reading of the cluster calls for, and says where the copy stands."""

    @property
    def store(self) -> tuple[str, str]:
        """The store, by what the record files it under and its name there."""
        ...

    def turn(self, held: Live, *, movers: int) -> Turn:
        """`movers` is how many claims are being copied."""
        ...


CLAIMS, DATABASES, METRICS = 'claims', 'databases', 'metrics'


@dataclass
class ClaimCopy:
    """A snapshot of a backed claim, which its source takes under `tag`."""

    source: Ref
    cluster: Kubectl
    tag: str
    listed: Callable[[hide.Prefix], Sequence[str]]
    """The snapshots a repository holds, read where the claim holds no file."""
    asked: bool = False
    _before: object = None

    @property
    def store(self) -> tuple[str, str]:
        return CLAIMS, key(self.source)

    def turn(self, held: Live, *, movers: int) -> Turn:
        if self.source not in held.objects:
            return Broken('it has no source')
        status, mover = held.get(self.source, 'status'), held.get(self.source, 'status', 'latestMoverStatus')
        log = str(at(mover, 'logs') or '')
        if not self.asked:
            # A tag given while a copy is under way is taken for that one's, which began before it.
            if at(status, 'lastSyncStartTime') is not None:
                # VolSync runs a mover that failed again, within the same copy.
                failed = f', whose mover failed and is tried again:\n{log}' if at(mover, 'result') == 'Failed' else ''
                return Awaited(f'the copy under way before it{failed}')
            if movers >= MOVERS:
                return Awaited(f'one of {MOVERS} turns')
            self._before, self.asked = mover, True
            self.cluster.trigger(self.source, self.tag)
            return Awaited('its snapshot')
        if at(status, 'lastManualSync') != self.tag:
            if at(mover, 'result') == 'Failed' and mover != self._before:
                return Broken(f'its mover failed:\n{log}')
            return Awaited('its snapshot')
        if at(mover, 'result') != 'Successful':
            return Broken(f'its mover reads {at(mover, "result")!r}:\n{log}')
        if snapshot := snapshot_taken(held, self.source):
            return Taken(snapshot)
        if HELD_NOTHING not in log:
            return Broken(f'its log names no snapshot:\n{log}')
        prefix = repository(held, self.source)
        if earlier := self.listed(prefix):
            return Broken(
                f'it holds no file, and its repository holds {len(earlier)} snapshot(s) that do, the newest of which a '
                f'rebuild would bring back. Where the files went on purpose, `backup-bucket hide` takes the '
                f'repository {prefix.address} out, and `drill rebuild` goes on from here'
            )
        return Taken(None)


@dataclass
class DatabaseCopy:
    """A base backup of a database under the name `backup`, and where the database had written to once no client was connected to it."""

    database: Ref
    cluster: Kubectl
    backup: str
    _written: Position | None = None

    @property
    def store(self) -> tuple[str, str]:
        return DATABASES, key(self.database)

    def turn(self, held: Live, *, movers: int) -> Turn:
        del movers
        if self._written is None:
            primary = held.get(self.database, 'status', 'currentPrimary')
            if not isinstance(primary, str):
                return Broken('the cluster names no primary of it')
            if clients := int(self.cluster.query(self.database, primary, CLIENTS)):
                return Awaited(f'{clients} client(s) to go')
            written = self.cluster.position(self.database, primary)
            # The base backup starts at a checkpoint, and waits for one otherwise.
            _ = self.cluster.query(self.database, primary, 'checkpoint')
            self.cluster.back_up(self.database, self.backup)
            self._written = written
            return Awaited('its base backup')
        phase = held.get(Ref(self.database.namespace, BACKUP, self.backup), 'status', 'phase')
        if phase == FAILED:
            return Broken(f'its base backup {self.backup} failed')
        if phase != COMPLETED:
            return Awaited('its base backup')
        return Taken(
            {'backup': self.backup, 'timeline': self._written.timeline, 'written': _printed(self._written.lsn)}
        )


def _printed(place: int) -> str:
    """A place in the WAL as PostgreSQL prints one."""
    return f'{place >> 32:X}/{place & 0xFFFFFFFF:X}'


@dataclass
class MetricsCopy:
    """A run of a metrics store's backup job, under the name `job`."""

    metrics: str
    cluster: Kubectl
    job: str
    _asked: bool = False

    @property
    def store(self) -> tuple[str, str]:
        return METRICS, self.metrics

    def turn(self, held: Live, *, movers: int) -> Turn:
        del movers
        backup = METRICS_BACKUPS[self.metrics]
        if not self._asked:
            # Two runs that copy one store from two snapshots each delete what the other uploads.
            running = [
                ref.name
                for ref, it in held.of(JOB, backup.namespace)
                if at(it, 'status', 'active')
                and backup.cronjob in {at(owner, 'name') for owner in items(it, 'metadata', 'ownerReferences')}
            ]
            if running:
                return Awaited(f'{running[0]} to end')
            self.cluster.run_backup(self.metrics, self.job)
            self._asked = True
            return Awaited('its backup')
        job = Ref(backup.namespace, JOB, self.job)
        ended = {at(it, 'type') for it in items(held.get(job, 'status'), 'conditions') if at(it, 'status') == 'True'}
        if 'Failed' in ended:
            return Broken(f'its backup {job} failed')
        if 'Complete' not in ended:
            return Awaited('its backup')
        size = BACKED_UP.search(self.cluster.said(job))
        return Taken(int(size['bytes'])) if size else Broken(f'the log of {job} names no bytes backed up')


def wait(cluster: Kubectl, turn: Callable[[Live], Sequence[str]], *, say: Callable[[str], None], pause: Pause) -> None:
    """Turn after turn over a reading of the cluster, until one leaves nothing to wait for."""
    waited: Sequence[str] = ()
    while waiting := turn(cluster.read()):
        if waiting != waited:
            say('waiting for: ' + '; '.join(waiting))
            waited = waiting
        pause(PAUSE)


def copy_all(
    cluster: Kubectl, copies: Sequence[Copy], *, say: Callable[[str], None], pause: Pause
) -> tuple[dict[str, dict[str, object]], bool]:
    """Every one of `copies` to its end: what each left, by kind of store and name, and whether none is broken."""
    pending, kept, whole = list(copies), dict[str, dict[str, object]](), True

    def turn(held: Live) -> list[str]:
        nonlocal whole
        waiting: list[str] = []
        for each in list(pending):
            kind, name = each.store
            movers = sum(1 for it in pending if isinstance(it, ClaimCopy) and it.asked)
            match each.turn(held, movers=movers):
                case Awaited(what):
                    waiting.append(f'{name}: {what}')
                    continue
                case Taken(left):
                    kept.setdefault(kind, {})[name] = left
                    say(f'copied {name}: {"it holds no file" if left is None else left}')
                case Broken(why):
                    whole = False
                    say(f'NOT COPIED: {name}: {why}')
            pending.remove(each)
        return waiting

    wait(cluster, turn, say=say, pause=pause)
    return kept, whole


# --------------------------------------------------------------------------
# The applications' stop.
# --------------------------------------------------------------------------


def _writers(held: Live, namespaces: frozenset[str]) -> tuple[dict[Ref, int], list[Ref]]:
    """The count of each workload of `namespaces` above zero, and every pod there that could write a store."""
    workloads = [it for namespace in sorted(namespaces) for it in held.workloads(namespace)]
    claims = [ref for ref in (named(CLAIM, key(it)) for it in sources(held)) if ref.namespace in namespaces]
    pods = {pod for it in workloads for pod in held.pods_of(it)} | {
        pod for claim in claims for pod, it in held.pods(claim.namespace) if mounts(it, claim)
    }
    return {it: count for it in workloads if (count := held.count(it))}, sorted(pods)


def stop(
    cluster: Kubectl,
    namespaces: frozenset[str],
    *,
    record: Callable[[Mapping[Ref, int]], None],
    say: Callable[[str], None],
    pause: Pause,
) -> None:
    """Hold every workload of `namespaces` at zero, each count given to `record` first, and wait until no pod that could write a store is left."""

    def turn(held: Live) -> list[str]:
        running, pods = _writers(held, namespaces)
        if running:
            record(running)
        for workload, count in running.items():
            say(f'stopping {workload}, held at {count}')
            cluster.scale(workload, 0)
        return [f'{it} to stop' for it in running] + [f'{it} to end' for it in pods]

    wait(cluster, turn, say=say, pause=pause)


def writing(held: Live, namespaces: frozenset[str]) -> list[str]:
    """What of `namespaces` runs, or is asked to, and could write a store; empty where nothing is."""
    running, pods = _writers(held, namespaces)
    return [*(f'{it} is held at {count}' for it, count in running.items()), *(f'{it} runs' for it in pods)]


def asked_since(held: Live, claims: Sequence[Ref], *, tag: str) -> list[str]:
    """Each of `claims` whose source has been asked for another copy than the one it took under `tag`."""
    return [
        f'{it} has been asked for another copy'
        for it in claims
        if held.get(it, 'spec', 'trigger', 'manual') != tag
        or held.get(it, 'status', 'lastManualSync') != tag
        or held.get(it, 'status', 'lastSyncStartTime') is not None
    ]


# --------------------------------------------------------------------------
# The readings after the loss.
# --------------------------------------------------------------------------


def claim_back(held: Live, claim: str, snapshot: str | None) -> tuple[Verdict, str]:
    """Whether `claim` was restored from `snapshot`, or made empty where its last copy found no file."""
    log = str(held.get(named(DESTINATION, claim), 'status', 'latestMoverStatus', 'logs') or '')
    if line := RESTORING.search(log):
        restored = line[0].split()[2]
        verdict = Verdict.PASS if restored == snapshot else Verdict.FAIL
        return verdict, f'{claim} was restored from {restored}; its last copy is {snapshot or "of no file"}'
    if NO_COPY in log:
        verdict = Verdict.PASS if snapshot is None else Verdict.FAIL
        return verdict, f'{claim} came back empty: {NO_COPY!r}; its last copy is {snapshot or "of no file"}'
    return Verdict.NO_READING, f'{claim}: the log of its restore names neither a snapshot nor that there was none'


def database_back(cluster: Kubectl, held: Live, database: str, last: Mapping[str, object]) -> tuple[Verdict, str]:
    """Whether the recovery of `database` replayed all that was written when its last copy was asked for."""
    ref = named(DATABASE, database)
    primary = held.get(ref, 'status', 'currentPrimary')
    if not isinstance(primary, str):
        return Verdict.NO_READING, f'{database}: the cluster names no primary of it'
    current = cluster.position(ref, primary).timeline
    left = forks(cluster.history(ref, primary, current)) if current != FIRST_TIMELINE else {}
    timeline, written = str(last['timeline']), str(last['written'])
    reached = left.get(timeline)
    if reached is None:
        return Verdict.FAIL, f'{database} is on timeline {current}, which does not come from {timeline}, its last one'
    return (
        Verdict.PASS if reached >= lsn(written) else Verdict.FAIL,
        f'{database} was recovered along timeline {timeline} to {_printed(reached)}; its last client had gone by {written}',
    )


def metrics_restored(cluster: Kubectl, store: str) -> int | None:
    """The bytes the metrics store `store` says it restored before it started, or None where its pod's log names none."""
    workload = Ref(METRICS_BACKUPS[store].namespace, DEPLOYMENT, vmsingle_workload(store))
    size = RESTORED.search(cluster.said(workload, RESTORE_CONTAINER))
    return int(size['bytes']) if size else None
