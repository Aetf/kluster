"""One run: from a reading of what is gone to everything standing and every database read.

**A run is one loop over the cluster's reading.** Each turn reads the cluster
whole, does what that reading calls for, and waits where the cluster still has
to. Nothing is remembered outside the process, so a run that was stopped is
started again, and what is declared beside its first reading says what is left
(`plan`).

**An application returns only behind its databases.** Where one was made
again, every workload of its namespace is held at zero until each database
there is read as whole (`verdict`), or is kept although it stopped short. The
count a workload gets back is the one `apps` declares. One that already runs
is never stopped for what the reading says: what it writes is its owner's to
judge.

**A base backup follows on the timeline the recovery opened**, so that the
next recovery starts on it and reads nothing older.

**An emptied backed claim is judged against the backup bucket**, its source's
last run, and its `may_be_empty` declaration (`plan.claim_stage`). A bucket
listing that fails leaves the claim unfinished. A running workload is never
scaled down for it.

**A person's word is for one making and one reading**: `--keep` for a database
whose recovery stopped short, `--accept-empty` for a claim that came back empty,
`--accept-unread` for one whose restore's log names neither a copy nor that
there was none, each for the uid it names. None passes the reading of another.
A timeline would not tell one recovery from the next: PostgreSQL takes the
number after the newest one the archive lists, so a recovery made again once
its timeline is hidden takes the same number.

**What a line tells a person to run loses nothing that is left.** The delete of
an emptied claim is printed only where the next making restores the copy from
before, and with the moment that names that copy. Every `make-again` that is
printed is the run's own command, with the one flag added that the line is
about, so a run that follows it sees no less.

There is no deadline. A restore takes as long as its copy is large, and a run
that is stopped loses nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts.backup_bucket.archive import Archive, WalName
from kluster.scripts.backup_bucket.repository import Snapshot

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


class Buckets(Protocol):
    """The backup buckets: each database's archive and each backed claim's restic repository."""

    def read(self, database: Database) -> Archive: ...

    def names_at(self, database: Database, timeline: str, moment: datetime) -> tuple[WalName, ...]: ...

    def snapshots(self, claim: Claim) -> tuple[Snapshot, ...]: ...


def _check_accepted(declared: Declared, flag: str, accepted: Mapping[Ref, str]) -> None:
    """Refuse entries of `flag` that do not name a backed claim `apps` declares."""
    backed = {it.ref for it in declared.claims if it.restore is not None}
    if unknown := accepted.keys() - backed:
        raise Refused(
            f'{flag} names {", ".join(map(str, sorted(unknown)))}, '
            f'which is no backed claim `{conventions.STACK_NAMES.apps}` declares'
        )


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
    """One run, over the cluster, the backup buckets and the apply it is handed."""

    declared: Declared
    cluster: Cluster
    buckets: Buckets
    apply: Apply
    keep: Mapping[Ref, str]
    """The databases kept although their recovery stopped short, each mapped to the uid of the `Cluster` it made."""
    say: Callable[[str], None]
    pause: Callable[[], None]
    """What a turn that waits does before the next."""
    now: Callable[[], datetime]
    rebuilt: bool
    """Whether the cluster was rebuilt, so that no claim is a first land that stands."""
    accept_empty: Mapping[Ref, str]
    """The backed claims accepted as starting empty for one making, each mapped to that making's PVC uid."""
    accept_unread: Mapping[Ref, str]
    """The backed claims accepted although their restore's log says nothing of a copy, each mapped as those are."""

    unfinished: list[str] = field(default_factory=list)
    _refused: dict[Ref, str] = field(default_factory=dict)
    """The databases not to make again."""
    _started: set[Ref] = field(default_factory=set)
    """What has been said to be gone, and where it starts from."""
    _made: set[Ref] = field(default_factory=set)
    """The claims that were gone themselves, and not only something made with them."""
    _applied: bool = False
    _read: set[str] = field(default_factory=set)
    """The namespaces whose databases have been read."""
    _failing: set[Ref] = field(default_factory=set)
    """The databases that have been said not to come up."""
    _due: dict[Ref, _Due] = field(default_factory=dict)
    """The databases with no base backup on their timeline."""
    _filled: set[Ref] = field(default_factory=set)
    """The claims that have been spoken for."""

    def go(self) -> int:
        """Turn after turn until nothing is left to wait for: 0, or 1 with what is unfinished said."""
        _check_accepted(self.declared, '--accept-empty', self.accept_empty)
        _check_accepted(self.declared, '--accept-unread', self.accept_unread)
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
                archive = self.buckets.read(database)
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
            if not live.stands(claim.ref):
                self._made.add(claim.ref)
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
            databases = [it for it in self.declared.databases if it.ref.namespace == namespace]
            lost = {it.ref for it in databases if it.ref in work.refused}
            coming = [it.ref for it in databases if it.ref not in lost and not live.ready(it.ref)]
            if coming:
                for ref in coming:
                    self._say_failing(ref, live)
                waiting += [
                    f'{it} to recover and answer (it reads {live.get(it, "status", "phase") or "no phase"!r})'
                    for it in coming
                ]
                continue
            self._read.add(namespace)
            # Each is read, whatever the one before it came to.
            read = [self._judged(it, live) for it in databases if it.ref not in lost]
            back = to_give_back(self.declared, live, namespace)
            if lost or not all(read):
                if back:
                    self._leave(f'{", ".join(map(str, back))} stays at zero, for what is left of its database')
                continue
            for workload, count in back.items():
                self.say(f'giving {workload} its count of {count} back')
                self.cluster.scale(workload, count)
                gave = True
        return None if gave else waiting

    def _say_failing(self, database: Ref, live: Live) -> None:
        """Say once of a database that does not come up what the operator says of it, and why: it is tried again by itself, so it is waited for."""
        if database in self._failing or (pod := live.failing(database)) is None:
            return
        self._failing.add(database)
        self.say(
            f'{database} does not come up, and is tried again by itself. The operator says: '
            f'{live.get(database, "status", "phaseReason")} The last of its log:'
        )
        try:
            self.say(self.cluster.log(pod, live.why(pod)))
        except Refused as exc:
            self.say(f'(not read: {exc})')
        self.say(
            f'Once what it names is put right, `{KUB} -n {pod.namespace} delete pod {pod.name}` has it tried at once '
            f'({RUNBOOK}, "A recovery that keeps failing")'
        )

    def _judged(self, database: Database, live: Live) -> bool:
        """Read how far `database` came, and say so; whether its application may have it."""
        ref = database.ref
        self.say(f'reading how far the recovery of {ref} came')
        try:
            pod = live.get(ref, 'status', 'currentPrimary')
            if not isinstance(pod, str):
                raise Refused('the cluster names no primary of it')
            # Before the position, so that what the database archives in between is not taken for another's.
            archive = self.buckets.read(database)
            position = self.cluster.position(ref, pod)
            verdict = judge(
                archive,
                at_making=self.buckets.names_at(database, position.timeline, live.made(ref)),
                history=None
                if position.timeline == FIRST_TIMELINE
                else self.cluster.history(ref, pod, position.timeline),
                position=position,
            )
        except Refused as exc:
            self._leave(f'no reading of {ref}: {exc}')
            return False
        match verdict:
            case Whole(said):
                self.say(f'{ref} is whole: {said}')
            case Short(said):
                line = f'{ref} stopped SHORT of its archive: {said}'
                if not self._is_accepted(ref, live, line, '--keep', self.keep):
                    for way in self._ways_on(database, live.uid(ref), verdict.newest, archive):
                        self.say(way)
                    return False
            case Ahead(said):
                self._leave(f'{ref} is BEHIND its archive: {said}; {RUNBOOK}, "An archive ahead of its database"')
                return False
        if not any(it.completed and it.timeline == position.timeline for it in archive.backups):
            self._due[ref] = _Due(frozenset(it for it, phase in _backups(live, ref).items() if phase == COMPLETED))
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

            def _snapshots(target: Claim = claim) -> tuple[Snapshot, ...]:
                self.say(f'reading the snapshots of {target.ref}')
                return self.buckets.snapshots(target)

            newly_made = self.rebuilt or claim.ref in self._made
            try:
                stage = claim_stage(claim, live, _snapshots, newly_made=newly_made)
            except Refused as exc:
                self._filled.add(claim.ref)
                self._leave(f'no reading of {claim.ref}: {exc}')
                continue

            match stage:
                case Restoring():
                    yield f'{claim.ref} to be filled'
                case Filled(said):
                    self._filled.add(claim.ref)
                    if claim.restore is not None or claim.ref in self._started:
                        self.say(f'{_dated(claim.ref, live)}: {said}')
                case Emptied(said, left):
                    self._filled.add(claim.ref)
                    line = f'{_dated(claim.ref, live)}: {said}'
                    if not self._is_accepted(claim.ref, live, line, '--accept-empty', self.accept_empty):
                        for way in self._empty_ways_on(claim, live.uid(claim.ref), left):
                            self.say(way)
                case Unread(said):
                    self._filled.add(claim.ref)
                    line = f'{_dated(claim.ref, live)}: {said}'
                    if not newly_made:
                        self.say(line)
                    elif not self._is_accepted(claim.ref, live, line, '--accept-unread', self.accept_unread):
                        for way in self._unread_ways_on(claim.ref, live.uid(claim.ref)):
                            self.say(way)
                case Unclaimed():
                    self._filled.add(claim.ref)
                    self._leave(f'{claim.ref} is not filled: no pod that mounts it is asked for')

    def _is_accepted(self, ref: Ref, live: Live, line: str, flag: str, accepted: Mapping[Ref, str]) -> bool:
        """Say `line`, the reading of `ref`; whether `accepted`, which `flag` was given, has the uid it stands with. Where it has not, `ref` is left."""
        uid, named = live.uid(ref), accepted.get(ref)
        if named == uid:
            self.say(f'{line}; accepted by {flag}, for uid {uid}')
            return True
        self._leave(
            line if named is None else f'{line} ({flag} names uid {named}, and the standing {ref.kind} has uid {uid})'
        )
        return False

    # What a person is told to run.

    def _again(
        self,
        *,
        keep: Mapping[Ref, str] | None = None,
        accept_empty: Mapping[Ref, str] | None = None,
        accept_unread: Mapping[Ref, str] | None = None,
    ) -> str:
        """This run's own command, with what is given here added to the flags it was given."""
        words = [RUN, 'make-again', *(['--rebuilt'] if self.rebuilt else [])]
        for flag, named in (
            ('--keep', {**self.keep, **(keep or {})}),
            ('--accept-empty', {**self.accept_empty, **(accept_empty or {})}),
            ('--accept-unread', {**self.accept_unread, **(accept_unread or {})}),
        ):
            words += [f'{flag} {ref.namespace}/{ref.name}@{which}' for ref, which in named.items()]
        return ' '.join(words)

    def _ways_on(self, database: Database, uid: str, timeline: str, archive: Archive) -> Iterator[str]:
        """What a person is asked of a recovery that stopped short and began `timeline`, and the commands of either answer.

        With no completed base backup from before `timeline` there is nothing to
        recover again from, so the delete that begins the second answer is not
        printed.
        """
        namespace, _, name = database.ref
        yield (
            f'Timeline {timeline} may be one kept before, unless it was hidden since: a kept database reads as short '
            'until its archive no longer holds the end that was left behind, and so does one recovered from it since.'
        )
        yield (
            f'Is anything written to {database.ref} since timeline {timeline} began worth keeping ({RUNBOOK})? '
            'Where it is, or where that timeline was kept before and not hidden since, keep the database, for this '
            f'recovery alone (uid {uid}):'
        )
        yield f'    {self._again(keep={database.ref: uid})}'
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
        yield f'    {RUN} backup-bucket hide {namespace} --database {database.server_name} --timeline {timeline}'
        yield f'    {self._again()}'

    def _empty_ways_on(self, claim: Claim, uid: str, left: Snapshot | None) -> Iterator[str]:
        """What a person can do with a claim that came back empty, `left` being its newest copy from before.

        The delete is printed for a current `left` alone, behind the moment that
        names it. The next making restores the newest current copy otherwise:
        one taken since, or none, and then what the claim holds is lost for
        nothing.
        """
        namespace, _, name = claim.ref
        hold = _hold(claim.ref)
        match left:
            case None:
                yield (
                    'The bucket lists no copy from before it was made, so there is nothing to restore, and the claim '
                    'may hold the only copy there is. Ahead of an acceptance, read what it holds, and what its '
                    'source says of its last run:'
                )
                yield (
                    f'    {KUB} -n {namespace} get replicationsource {name} '
                    "-o jsonpath='{.status.latestMoverStatus.logs}'"
                )
            case Snapshot(hidden=True):
                days = conventions.BACKUP_VERSION_RETENTION_DAYS
                purged = max(left.stored + timedelta(days=days), self.now())
                yield (
                    'Every copy from before it was made is hidden, and no procedure that brings one back is '
                    'established: the claim made again would not restore it. Hold its source:'
                )
                yield hold
                yield (
                    f'Then put {claim.ref} on the issue, with the day the newest is purged. That is {days} days after '
                    f'it was hidden, and {purged:%Y-%m-%d} at the earliest.'
                )
            case _:
                moment = (left.stored.astimezone(UTC) + timedelta(seconds=1)).replace(microsecond=0)
                if claim.point is None:
                    yield (
                        'Its restore passed over the copies from before unasked, so they may not open, and the '
                        'claim made again can be empty too. Copy out what it holds ahead of the delete.'
                    )
                yield 'To have its newest copy from before back, hold its source:'
                yield hold
                yield (
                    f'Then merge a `restore_as_of` of {moment:%Y-%m-%d %H:%M:%SZ} into its `backed`, which passes over '
                    'every copy taken since. Once the chain of that merge has ended, and from a checkout at it, '
                    'delete the claim, with what was written to it since it was made, and make it again:'
                )
                yield f'    {KUB} -n {namespace} delete pvc {name} --wait=false'
                yield f'    {self._again()}'
                yield f'Once it holds its data, resume its source ({RUNBOOK}, "A source is held").'
        yield f'To accept that {claim.ref} starts empty, for this making alone (uid {uid}):'
        yield f'    {self._again(accept_empty={claim.ref: uid})}'
        if left is not None:
            yield f'Its source, where it was held, is then resumed ({RUNBOOK}, "A source is held").'

    def _unread_ways_on(self, claim: Ref, uid: str) -> Iterator[str]:
        """What a person can do with a claim whose restore's log says nothing, which no later run reads more of."""
        yield (
            f'No run reads more of it, so its application says what {claim} holds. Where it shows what the claim '
            f'should hold, which may be nothing, accept it, for this making alone (uid {uid}):'
        )
        yield f'    {self._again(accept_unread={claim: uid})}'
        yield f'Where something is missing, hold its source, and go on by {RUNBOOK}, the row of this line:'
        yield _hold(claim)


#: The timeline of a database that recovered from nothing, which no history file opens.
FIRST_TIMELINE = '00000001'


def _hold(claim: Ref) -> str:
    """The command that has the source of `claim` take no copy."""
    patch = '{"spec":{"paused":true}}'
    return f"    {KUB} -n {claim.namespace} patch replicationsource {claim.name} --type merge -p '{patch}'"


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
