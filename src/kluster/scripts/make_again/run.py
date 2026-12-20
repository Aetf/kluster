"""One run: from a reading of what is gone to everything standing and every database read.

**A run is one loop over the cluster's reading.** Each turn reads the cluster
whole, does what that reading calls for, and waits where the cluster still has
to. Nothing is remembered outside the process, so a run that was stopped is
started again, and what is declared beside its first reading says what is left
(`plan`).

**An application returns only behind its databases.** Where one was made
again, every workload of its namespace is held at zero until each database
there is read as whole (`verdict`), or was kept by name on the timeline it
came back on. A later recovery that stops short is asked about again. The
count a workload gets back is the one `apps` declares. One that already runs
is never stopped for what the reading says: what it writes is its owner's to
judge.

**A base backup follows on the timeline the recovery opened**, so that the
next recovery starts on it and reads nothing older.

There is no deadline. A restore takes as long as its copy is large, and a run
that is stopped loses nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from kluster.lib import Refused
from kluster.scripts.backup_bucket.archive import Archive, WalName

from .declared import Claim, Database, Declared
from .live import Cluster, Live
from .objects import BACKUP, Ref, at
from .plan import Emptied, Filled, Restoring, Unclaimed, Unread, Work, claim_stage, plan, to_give_back
from .verdict import Ahead, Short, Whole, judge

#: The phases a `Backup` ends in (`BackupPhase`, api/v1/backup_types.go in
#: CloudNativePG). One with any other, or with none yet, is under way.
COMPLETED = 'completed'
FAILED = 'failed'

#: How a person runs each command a line names.
KUB = 'kub'
RUN = 'mise x uv -- uv run'

#: Where what no command does is written down.
RUNBOOK = 'docs/operations.md §3.8'


class Apply(Protocol):
    """Makes the resources of the URNs it is given, behind its own question; its exit."""

    def __call__(self, urns: Sequence[str], *, take_over: bool) -> int:
        """`take_over` is whether a create over an object that stands takes it as it is, where it otherwise fails."""
        ...


class Archives(Protocol):
    """The archives of the databases."""

    def read(self, database: Ref) -> Archive: ...

    def names_at(self, database: Ref, timeline: str, moment: datetime) -> tuple[WalName, ...]: ...


@dataclass
class _Due:
    """A base backup a database is due."""

    before: frozenset[str]
    """Its backups that had completed when its archive, read after, listed none on its timeline."""
    asked: str | None = None
    """The one this run asked for."""


def _backups(live: Live, database: Ref) -> dict[str, object]:
    """The phase of each base backup asked of `database` since it was made, by its name."""
    made = live.made(database)
    return {
        ref.name: at(it, 'status', 'phase')
        for ref, it in live.of(BACKUP, database.namespace)
        if at(it, 'spec', 'cluster', 'name') == database.name and live.made(ref) >= made
    }


@dataclass
class Run:
    """One run, over the cluster, the archives and the apply it is handed."""

    declared: Declared
    cluster: Cluster
    archives: Archives
    apply: Apply
    keep: Mapping[Ref, str]
    """The databases whose application returns although a recovery stopped short, each with the newest timeline that began so."""
    say: Callable[[str], None]
    pause: Callable[[], None]
    """What a turn that waits does before the next."""
    now: Callable[[], datetime]

    unfinished: list[str] = field(default_factory=list)
    _refused: dict[Ref, str] = field(default_factory=dict)
    """The databases not to make again."""
    _started: set[Ref] = field(default_factory=set)
    """What has been said to be gone, and where it starts from."""
    _applied: bool = False
    _read: set[str] = field(default_factory=set)
    """The namespaces whose databases have been read."""
    _due: dict[Ref, _Due] = field(default_factory=dict)
    """The databases with no base backup on their timeline."""
    _filled: set[Ref] = field(default_factory=set)
    """The claims that have been spoken for."""

    def go(self) -> int:
        """Turn after turn until nothing is left to wait for: 0, or 1 with what is unfinished said."""
        waited: tuple[str, ...] = ()
        while (waiting := self._turn()) != ():
            if waiting is None:
                continue
            if waiting != waited:
                self.say('waiting for: ' + '; '.join(waiting))
                waited = waiting
            self.pause()
        for it in self.unfinished:
            self.say(f'UNFINISHED: {it}')
        if not self.unfinished:
            self.say(
                'every claim of `local` and every database `apps` declares stands, and each database is read as whole '
                f'or kept (claims: {len(self.declared.claims)}, databases: {len(self.declared.databases)})'
            )
        return 1 if self.unfinished else 0

    def _leave(self, what: str) -> None:
        """Say `what` where it is found, and keep it for the end."""
        self.say(what)
        self.unfinished.append(what)

    def _turn(self) -> tuple[str, ...] | None:
        """One reading of the cluster and what it calls for: what is left to wait for, nothing at the end, or None where the turn itself made the reading old."""
        live = self.cluster.read()
        for claim in self.declared.by_hand:
            if claim not in self._started and not live.stands(claim):
                self._started.add(claim)
                self._leave(f'{claim} is gone, and no run makes it again: it comes back by steps 1 to 6 of {RUNBOOK}')
        work = plan(self.declared, live, self._refused, applied=self._applied)
        if any(it.ref not in self._started for it in work.databases):
            self._start_points(work.databases)
            work = plan(self.declared, live, self._refused, applied=self._applied)
        self._announce(work, live)
        if work.make or work.record:
            return self._make(work, live)
        coming = self._read_databases(work, live)
        if coming is None:
            return None
        return (*coming, *self._take_backups(live), *self._fill_claims(live))

    # Up to the apply.

    def _start_points(self, databases: Sequence[Database]) -> None:
        """Say where each database would start from, and leave out those with nothing of their own to start from."""
        for database in databases:
            ref = database.ref
            if ref in self._started:
                continue
            self._started.add(ref)
            if not database.own_archive:
                self._refused[ref] = f'it is declared to start from another origin than its own archive ({RUNBOOK})'
                continue
            self.say(f'reading the archive of {ref}')
            try:
                archive = self.archives.read(ref)
            except Refused as exc:
                self._refused[ref] = f'its archive is not read: {exc}'
                continue
            completed = [it for it in archive.backups if it.completed]
            if not completed:
                self._refused[ref] = 'its archive holds no completed base backup to start from'
                continue
            start = completed[-1]
            newest = max((it.stored for it in archive.wal), default=None)
            reach = f', and WAL stored up to {newest:%Y-%m-%d %H:%M:%SZ}' if newest else ''
            self.say(f'gone: {ref}; starts from the base backup {start.id}, on timeline {start.timeline}{reach}')
            if (last := archive.timelines[-1]) != start.timeline:
                self.say(f'  no completed base backup is on the newest timeline, {last}: the recovery crosses to it')

    def _announce(self, work: Work, live: Live) -> None:
        for claim in work.claims:
            if claim.ref not in self._started:
                self._started.add(claim.ref)
                self.say(f'gone: {claim.ref}; {_origin(claim, live)}')
        for ref, why in work.refused.items():
            line = f'{ref} is gone, and is not made again: {why}'
            if line not in self.unfinished:
                self._leave(line)
        for ref in (it.ref for it in work.record):
            if ref not in self._started:
                self._started.add(ref)
                self.say(
                    f'{ref} stands, and the state does not hold it: an apply was stopped before it was written there'
                )
        for namespace in self._unread:
            for workload, count in to_give_back(self.declared, live, namespace).items():
                if workload not in self._started:
                    self._started.add(workload)
                    self.say(f'{workload} is at zero, and gets its count of {count} once its databases are read')

    def _make(self, work: Work, live: Live) -> tuple[str, ...] | None:
        """Clear the way for the apply, and return what is still in it; or the apply, once nothing is."""
        if self._applied:
            raise Refused(
                f'the apply ended and {", ".join(str(it.ref) for it in work.make)} is still gone: run this again'
            )
        for workload in work.stop:
            self._started.add(workload)
            self.say(f'stopping {workload}, held at {live.count(workload)}')
            self.cluster.scale(workload, 0)
        for ref in work.delete:
            self.say(f'deleting {ref}, which is left of what is gone')
            self.cluster.delete(ref)
        if work.awaited or work.stop:
            return tuple(f'{ref} to be gone' for ref in (work.awaited or work.stop))
        self.say('one apply, of ' + ', '.join(str(it.ref) for it in (*work.make, *work.record)))
        if code := self.apply([it.urn for it in (*work.make, *work.record)], take_over=bool(work.record)):
            raise Refused(f'the apply exited {code}: what it made stands, and a run again makes the rest')
        self._applied = True
        return None

    # After it.

    @property
    def _unread(self) -> list[str]:
        """The namespaces with a database whose databases have not been read."""
        return sorted({it.ref.namespace for it in self.declared.databases} - self._read)

    def _read_databases(self, work: Work, live: Live) -> list[str] | None:
        """Read the databases of each namespace once they all answer, and give its applications back; each that does not answer yet, or None where a count was given back."""
        waiting: list[str] = []
        gave = False
        for namespace in self._unread:
            databases = [it.ref for it in self.declared.databases if it.ref.namespace == namespace]
            lost = {it for it in databases if it in work.refused}
            gave_up = {
                it: job for it in databases if it not in lost and not live.ready(it) and (job := live.gave_up(it))
            }
            coming = [it for it in databases if it not in lost and it not in gave_up and not live.ready(it)]
            if coming:
                waiting += [
                    f'{it} to recover and answer (it reads {live.get(it, "status", "phase") or "no phase"!r})'
                    for it in coming
                ]
                continue
            self._read.add(namespace)
            for ref, job in gave_up.items():
                self._gave_up(ref, job)
            # Each is read, whatever the one before it came to.
            read = [self._judged(it, live) for it in databases if it not in lost and it not in gave_up]
            back = to_give_back(self.declared, live, namespace)
            if lost or gave_up or not all(read):
                if back:
                    self._leave(f'{", ".join(map(str, back))} stays at zero, for what is left of its database')
                continue
            for workload, count in back.items():
                self.say(f'giving {workload} its count of {count} back')
                self.cluster.scale(workload, count)
                gave = True
        return None if gave else waiting

    def _gave_up(self, database: Ref, job: Ref) -> None:
        self.say(f'the recovery of {database} gave up. The last of its log:')
        try:
            self.say(self.cluster.log(job))
        except Refused as exc:
            self.say(f'(not read: {exc})')
        self._leave(
            f'the recovery of {database} gave up: put right what its log names, then '
            f'`{KUB} -n {job.namespace} delete job {job.name}`, and run this again'
        )

    def _judged(self, database: Ref, live: Live) -> bool:
        """Read how far `database` came, and say so; whether its application may have it."""
        self.say(f'reading how far the recovery of {database} came')
        try:
            pod = live.get(database, 'status', 'currentPrimary')
            if not isinstance(pod, str):
                raise Refused('the cluster names no primary of it')
            # Before the position, so that what the database archives in between is not taken for another's.
            archive = self.archives.read(database)
            position = self.cluster.position(database, pod)
            if (kept := self.keep.get(database, position.timeline)) > position.timeline:
                raise Refused(f'--keep names timeline {kept}, and the database is on {position.timeline}')
            verdict = judge(
                archive,
                at_making=self.archives.names_at(database, position.timeline, live.made(database)),
                history=None
                if position.timeline == FIRST_TIMELINE
                else self.cluster.history(database, pod, position.timeline),
                position=position,
            )
        except Refused as exc:
            self._leave(f'no reading of {database}: {exc}')
            return False
        match verdict:
            case Whole(said):
                self.say(f'{database} is whole: {said}')
            case Short(said) if verdict.newest <= self.keep.get(database, ''):
                self.say(f'{database} stopped short and is kept: {said}')
            case Short(said):
                self._leave(f'{database} stopped SHORT of its archive: {said}')
                for line in _ways_on(database, verdict.newest, archive):
                    self.say(line)
                return False
            case Ahead(said):
                self._leave(f'{database} is BEHIND its archive: {said}; {RUNBOOK}, "An archive ahead of its database"')
                return False
        if not any(it.completed and it.timeline == position.timeline for it in archive.backups):
            self._due[database] = _Due(
                frozenset(it for it, phase in _backups(live, database).items() if phase == COMPLETED)
            )
        return True

    def _take_backups(self, live: Live) -> Iterator[str]:
        """Have one base backup completed of each database that is due one; yields each under way."""
        for database, due in list(self._due.items()):
            phases = {it: phase for it, phase in _backups(live, database).items() if it not in due.before}
            under_way = [it for it, phase in phases.items() if phase not in (COMPLETED, FAILED)]
            if COMPLETED in phases.values():
                self.say(f'{database} has a base backup on its timeline')
                del self._due[database]
            elif under_way:
                yield f'the base backup {under_way[0]} of {database}'
            elif due.asked is None:
                due.asked = f'{database.name}-{self.now():%Y%m%d%H%M%S}'
                self.say(f'taking the base backup {due.asked} of {database}')
                self.cluster.back_up(database, due.asked)
                yield f'the base backup {due.asked} of {database}'
            else:
                self._leave(f'the base backup {due.asked} of {database} failed, and none is on its timeline')
                del self._due[database]

    def _fill_claims(self, live: Live) -> Iterator[str]:
        """Say what each claim was filled from; yields each whose restore an application waits for."""
        for claim in self.declared.claims:
            # A claim beside a database that is still being read has its application held at zero.
            if claim.ref in self._filled or claim.ref.namespace in self._unread:
                continue
            match claim_stage(claim, live):
                case Restoring():
                    yield f'{claim.ref} to be filled'
                case Filled(said):
                    self._filled.add(claim.ref)
                    if claim.restore is not None or claim.ref in self._started:
                        self.say(f'{_dated(claim.ref, live)}: {said}')
                case Emptied(said):
                    self._filled.add(claim.ref)
                    self._leave(f'{_dated(claim.ref, live)}: {said}')
                case Unread(said):
                    self._filled.add(claim.ref)
                    if claim.ref in self._started:
                        self._leave(f'{_dated(claim.ref, live)}, and what it was filled from is not read: {said}')
                    else:
                        self.say(f'{_dated(claim.ref, live)}: {said}')
                case Unclaimed():
                    self._filled.add(claim.ref)
                    self._leave(f'{claim.ref} is not filled: no pod that mounts it is asked for')


#: The timeline of a database that recovered from nothing, which no history file opens.
FIRST_TIMELINE = '00000001'


def _dated(claim: Ref, live: Live) -> str:
    return f'{claim}, made at {live.made(claim):%Y-%m-%d %H:%M:%SZ}'


def _origin(claim: Claim, live: Live) -> str:
    """Where the making of `claim` starts from."""
    if live.stands(claim.ref):
        return 'the claim itself stands, and what is made with it is made again'
    if claim.restore is None:
        return 'no copy is kept of it, so it comes back empty'
    if claim.point is not None:
        return f'starts from {claim.point}'
    ran = live.last_run(claim.ref)
    if ran is None:
        return 'its source records no run over it'
    return f'starts from its newest copy; its source last ran at {ran:%Y-%m-%d %H:%M:%SZ}'


def _ways_on(database: Ref, timeline: str, archive: Archive) -> Iterator[str]:
    """What a person is asked of a recovery that stopped short and began `timeline`, and the commands of either answer.

    With no completed base backup from before `timeline` there is nothing to
    recover again from, so the delete that begins the second answer is not
    printed.
    """
    namespace, _, name = database
    yield (
        f'Timeline {timeline} may be one kept before: a kept database reads as short until its archive no longer '
        'holds the end that was left behind, and so does one recovered from it since.'
    )
    yield (
        f'Is anything written to {database} since timeline {timeline} began worth keeping ({RUNBOOK})? '
        'Where it is, or where it was kept before:'
    )
    yield f'    {RUN} make-again --keep {namespace}/{name}@{timeline}'
    starts = [it for it in archive.backups if it.completed and it.timeline is not None and it.timeline < timeline]
    if not starts:
        yield (
            f'There is no other answer: the archive holds no completed base backup from before timeline {timeline}, '
            'so what the recovery lacks is lost.'
        )
        return
    left = max(it for it in archive.timelines if it < timeline)
    yield (
        f'What it lacks is then still read beside it, from the base backup {starts[-1].id} to the end of timeline '
        f'{left}, which is {int(left, 16)} as a recovery target names it.'
    )
    yield (
        'Where it is not, that timeline and every later one are hidden and the recovery made again, '
        'each line once the one before has ended:'
    )
    yield f'    {KUB} -n {namespace} delete cluster {name} --cascade=foreground'
    yield f'    {RUN} backup-bucket hide {namespace} --database {name} --timeline {timeline}'
    yield f'    {RUN} make-again'
