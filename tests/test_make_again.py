"""`make-again`: how far a recovery is read to have come, and what a run leaves behind wherever one before it was stopped.

The readings are made up, except for the history files and the listings under
`RECOVERIES`. Those are what PostgreSQL 15.13 and 17.10 left, alike, after
recoveries made to come out so, by an archive that did not answer for a file.

The runs go over `_World`, a cluster of two applications that moves on by
itself each time a run waits, as the controllers of the real one do. No case
says what a run asks of it, only what has come of it.

The type of everything it declares is the one the program of `apps` declares
that kind by, read off a run of the program against the mocks (`types`).
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import cast

import apps_program
import pinned_tools
import pytest
import pytest_asyncio
import s3_server
from mock_monitor import Declaration, Recorder
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.s3.models import s3_backends

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts.backup_bucket import hide, rclone, repository
from kluster.scripts.backup_bucket.archive import Archive, BaseBackup, WalName, wal_name
from kluster.scripts.backup_bucket.repository import Snapshot
from kluster.scripts.credentials import b2
from kluster.scripts.make_again import cli, declared, live, verdict
from kluster.scripts.make_again.objects import (
    BACKUP,
    CLAIM,
    DATABASE,
    DEPLOYMENT,
    DESTINATION,
    JOB,
    POD,
    SOURCE,
    Ref,
    at,
    items,
    owners,
)
from kluster.scripts.make_again.run import RUN, Run
from kluster.scripts.make_again.verdict import Ahead, Position, Short, Whole, judge

STORED = datetime(2026, 12, 1, 3, tzinfo=UTC)


def _wal(*names: str) -> tuple[WalName, ...]:
    return tuple(wal_name(name, STORED) for name in names)


def _segments(timeline: str, first: int, last: int) -> list[str]:
    return [f'{timeline}{it // 256:08X}{it % 256:08X}' for it in range(first, last + 1)]


def _base(timeline: str, *, completed: bool = True) -> BaseBackup:
    return BaseBackup('20261201T030000', timeline, completed)


ONE, TWO, THREE = '00000001', '00000002', '00000003'
LABEL = '000000010000000000000002.00000028.backup'
#: Timeline 1 as each recovery under `RECOVERIES` found it.
FIRST = [*_segments(ONE, 1, 6), LABEL]
REASON = 'no recovery target specified'


# Each: what the archive lists, the history file, the position, and what it comes to.
RECOVERIES = [
    pytest.param(
        [*FIRST, '00000002.history'],
        f'1\t0/7000000\t{REASON}\n',
        (TWO, '0/70000A0'),
        Whole,
        id='whole, at the end of a segment',
    ),
    pytest.param(
        [*_segments(ONE, 1, 9), LABEL, '00000002.history'],
        f'1\t0/9FFFC30\t{REASON}\n',
        (TWO, '0/9FFFCA8'),
        Whole,
        id='whole, inside the last segment',
    ),
    pytest.param(
        [*FIRST, '00000002.history'],
        f'1\t0/3000000\t{REASON}\n',
        (TWO, '0/30000A0'),
        (TWO,),
        id='short by many segments',
    ),
    pytest.param(
        [*FIRST, '00000002.history', *_segments(TWO, 3, 3), '00000003.history'],
        f'1\t0/3000000\t{REASON}\n\n2\t0/4000000\t{REASON}\n',
        (THREE, '0/40000A0'),
        (TWO,),
        id='short one recovery earlier, made again before the repair',
    ),
    pytest.param(
        [*FIRST, '00000002.history', '00000003.history'],
        f'1\t0/3000000\t{REASON}\n\n2\t0/7000000\t{REASON}\n',
        (THREE, '0/70000A0'),
        Whole,
        id='whole, past a short timeline that holds nothing',
    ),
    pytest.param(
        [*FIRST, '00000002.history', *_segments(TWO, 7, 7), '00000003.history'],
        f'1\t0/7000000\t{REASON}\n',
        (THREE, '0/70000A0'),
        (THREE,),
        id='short of a whole timeline, whose history file was not answered for',
    ),
    pytest.param(
        [*FIRST, '00000002.history', *_segments(TWO, 7, 7)],
        f'1\t0/7000000\t{REASON}\n',
        (TWO, '0/70000A0'),
        Ahead,
        id='the same number taken again',
    ),
]


@pytest.mark.parametrize(('names', 'history', 'position', 'expected'), RECOVERIES)
def test_a_recovery_is_read_as_what_postgresql_recovered(
    names: list[str], history: str, position: tuple[str, str], expected: type | tuple[str, ...]
) -> None:
    """Each recovery came back with every row the archive held, or short of some, and is read so."""
    _judged(names, history, position, expected)


def _judged(
    names: Sequence[str],
    history: str | None,
    position: tuple[str, str],
    expected: type | tuple[str, ...],
    *,
    backups: Sequence[BaseBackup] = (),
    at_making: Sequence[str] = (),
) -> None:
    timeline, at = position
    found = judge(
        Archive(_wal(*names), tuple(backups)),
        at_making=_wal(*at_making),
        history=history,
        position=Position(timeline, verdict.lsn(at)),
    )
    if isinstance(expected, tuple):
        assert isinstance(found, Short)
        assert found.began == expected
    else:
        assert isinstance(found, expected)


@pytest.mark.parametrize(
    ('names', 'history', 'position', 'expected'),
    [
        pytest.param(
            [*_segments(ONE, 1, 6), *_segments(TWO, 3, 5)],
            '1\t0/3000000\tx\n2\t0/4000000\tx\n',
            (THREE, '0/4000100'),
            (TWO, THREE),
            id='short twice, one recovery after the other',
        ),
        pytest.param(
            [*_segments(ONE, 1, 6), *_segments(TWO, 3, 5)],
            '1\t0/3000000\tx\n2\t0/8000000\tx\n',
            (THREE, '0/8000100'),
            (TWO, THREE),
            id='a timeline left past its end, along the one before it',
        ),
        pytest.param(
            [*_segments(ONE, 1, 8), *_segments(TWO, 8, 8)],
            '1\t0/8FFFE28\tx\n2\t0/8FFFE28\tx\n',
            (THREE, '0/8FFFEA0'),
            (THREE,),
            id='a timeline left where it began, which holds a segment',
        ),
        pytest.param(_segments(ONE, 1, 6), '1\t0/6000000\tx\n', (TWO, '0/6000100'), (TWO,), id='short by one segment'),
        pytest.param(
            [*_segments(ONE, 1, 5), f'{_segments(ONE, 6, 6)[0]}.partial'],
            '1\t0/5000100\tx\n',
            (TWO, '0/5000200'),
            Whole,
            id='a partial last segment is no end',
        ),
        pytest.param(
            [*_segments(ONE, 1, 5), f'{_segments(ONE, 5, 5)[0]}.00000028.backup'],
            '1\t0/5000100\tx\n',
            (TWO, '0/5000200'),
            Whole,
            id="a backup's label stored last",
        ),
        pytest.param(
            [*_segments('00000009', 1, 3), *_segments('0000000A', 3, 6)],
            '9\t0/3000100\tx\n10\t0/6000100\tx\n',
            ('0000000B', '0/6000200'),
            Whole,
            id='timelines past nine, which a history file counts in decimal',
        ),
        pytest.param(
            _segments(ONE, 250, 260), '1\t1/5000000\tx\n', (TWO, '1/5000100'), Whole, id='across the end of a log'
        ),
        pytest.param(['00000002.history'], '1\t0/7000000\tx\n', (TWO, '0/70000A0'), Whole, id='nothing to compare'),
        pytest.param(_segments(ONE, 1, 3), None, (ONE, '0/4000100'), Whole, id='a database that never recovered'),
        pytest.param(
            _segments(ONE, 1, 5), None, (ONE, '0/4000100'), Ahead, id='a segment the database has not written'
        ),
        pytest.param(
            [*FIRST, '00000003.history'], '1\t0/7000000\tx\n', (TWO, '0/70000A0'), Ahead, id='a timeline after it'
        ),
    ],
)
def test_what_the_archive_lists_decides_how_a_recovery_is_read(
    names: list[str], history: str | None, position: tuple[str, str], expected: type | tuple[str, ...]
) -> None:
    _judged(names, history, position, expected)


def test_a_name_of_the_timeline_from_before_the_database_is_another_s() -> None:
    """Only the listing at the making shows it, once the database has written past the name."""
    names = [*FIRST, '00000002.history', *_segments(TWO, 7, 7)]
    history, position = '1\t0/7000000\tx\n', (TWO, '0/90000A0')
    _judged(names, history, position, Whole)
    _judged(names, history, position, Ahead, at_making=['00000002.history'])


@pytest.mark.parametrize(
    ('names', 'history', 'backups'),
    [
        pytest.param([], '1\t0/7000000\tx\n', [], id='the archive lists nothing'),
        pytest.param(FIRST, '', [], id='a history file that is empty'),
        pytest.param(FIRST, 'cat: no such file\n', [], id='a history file that is none'),
        pytest.param(
            ['00000002.history'], '1\t0/7000000\tx\n', [_base(ONE)], id='a base backup with no WAL of its timeline'
        ),
    ],
)
def test_what_cannot_be_compared_is_never_read_as_whole(
    names: list[str], history: str, backups: list[BaseBackup]
) -> None:
    with pytest.raises(Refused):
        _judged(names, history, (TWO, '0/70000A0'), Whole, backups=backups)


# What a run leaves behind.

LEDGER, NOTES = 'ledger', 'notes'
APP, WEB = Ref(LEDGER, DEPLOYMENT, 'app'), Ref(NOTES, DEPLOYMENT, 'web')
DB = Ref(LEDGER, DATABASE, 'db')
DATA, FILES = Ref(LEDGER, CLAIM, 'data-g1'), Ref(NOTES, CLAIM, 'files-g1')
RESTORE, RELEASE = DATA._replace(kind=DESTINATION), Ref(LEDGER, JOB, 'data-g1-release')
SOURCED = DATA._replace(kind=SOURCE)
CACHE = Ref(LEDGER, CLAIM, 'volsync-src-data-g1-cache')
#: The claim the database's one instance runs from.
INSTANCE = Ref(LEDGER, CLAIM, 'db-1')
COUNTS = {APP: 2, WEB: 1}
MOUNTS = {APP: DATA, WEB: FILES}
#: What an apply of the program makes, in the order it makes it.
MADE = (DATA, FILES, RESTORE, RELEASE, DB)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def program() -> Recorder:
    """The program of `apps`, as its stack file holds it."""
    return await apps_program.declared()


@pytest.fixture(scope='module')
def types(program: Recorder) -> Mapping[str, str]:
    """The type the program declares each kind by."""
    return {it.inputs['kind']: it.typ for it in program.declared if 'kind' in it.inputs}


def _metadata(ref: Ref, **more: object) -> dict[str, object]:
    return {'namespace': ref.namespace, 'name': ref.name, **more}


def _owned_by(uid: object) -> dict[str, object]:
    return {'ownerReferences': [{'kind': CLAIM, 'name': DATA.name, 'uid': uid}]}


def _program(reads: str, *, writes: str | None = 'db') -> dict[Ref, dict[str, object]]:
    """What the program that declares `_World` hands each object: its database writes under `writes` (or omits `serverName` when None) and recovers from the archive of `reads`."""
    written: dict[str, str] = {'barmanObjectName': 'db-backup'}
    if writes is not None:
        written['serverName'] = writes
    return {
        **{ref: {'spec': {'storageClassName': conventions.SC_LOCAL}} for ref in (DATA, FILES)},
        # What a claim that is still to be made is named by has no uid.
        RESTORE: {'spec': {'restic': {'repository': 'data'}}, 'metadata': _owned_by(None)},
        RELEASE: {'metadata': _owned_by(None)},
        **{ref: {'spec': {'replicas': count}} for ref, count in COUNTS.items()},
        DB: {
            'spec': {
                'bootstrap': {'recovery': {'source': 'backup'}},
                'plugins': [{'isWALArchiver': True, 'parameters': written}],
                'externalClusters': [
                    {
                        'name': 'backup',
                        'plugin': {'parameters': {'barmanObjectName': 'db-backup', 'serverName': reads}},
                    }
                ],
            }
        },
    }


def _urn(ref: Ref) -> str:
    return f'urn:{ref.namespace}:{ref.kind}:{ref.name}'


class _Stopped(Exception):
    """The run was stopped, as a person or a lost connection stops it."""


@dataclass
class _World:
    """The cluster, the archive and the apply of one installation, which a run acts on and which moves on as it waits.

    `acts` counts what a run does and how often it waits, and the run is
    stopped once `stop_at` of them are done.
    """

    types: Mapping[str, str]
    """The type of each kind it declares."""
    server_name: str = 'db'
    """The Barman server name the archive is held under."""
    objects: dict[Ref, dict[str, object]] = field(default_factory=dict)
    wal: list[str] = field(default_factory=lambda: [*FIRST])
    backups: list[BaseBackup] = field(default_factory=lambda: [_base(ONE)])
    history_file: str = '1\t0/7000000\tx\n'
    """What the timeline of the next recovery begins with."""
    at_making: tuple[str, ...] = ()
    """What the archive listed of that timeline when the database was made."""
    failures: int = 0
    """How many waits the next recovery fails for, before a try succeeds."""
    keeps_logs: bool = True
    """Whether the log of a pod is still to be had."""
    copied: str = 'restoring snapshot 5f1e of [/data] at 2026-12-01 03:00 by root@volsync to .'
    """What a restore's log says of the copy."""
    snapshots: list[Snapshot] = field(default_factory=list)
    """What `volsync/ledger/data/snapshots/` lists under `--s3-versions`."""
    snapshots_error: str | None = None
    """Refusal raised by `read_snapshots`, when set."""
    recorded: set[Ref] = field(default_factory=lambda: {*MADE, *COUNTS})
    """What the state of the program holds."""
    stop_at: int | None = None
    stopped: bool = False
    ends: str = 'killed'
    """How an apply ends that is stopped: `killed`, by one `^C` (`cancelled`), or by a `refused` create."""
    acts: int = 0
    said: list[str] = field(default_factory=list)
    clock: int = 0

    # What a run asks of it.

    def read(self) -> live.Live:
        return live.Live({ref: json.loads(json.dumps(it)) for ref, it in self.objects.items()})

    def scale(self, workload: Ref, count: int) -> None:
        if count and workload.namespace == LEDGER:
            assert live.Live(self.objects).ready(DB), 'the application was let back ahead of its database'
        self._spec(workload)['replicas'] = count
        self._act()

    def delete(self, ref: Ref) -> None:
        self.metadata(ref)['deletionTimestamp'] = 'now'
        self._act()

    def back_up(self, database: Ref, name: str) -> None:
        self.put(Ref(database.namespace, BACKUP, name), {'spec': {'cluster': {'name': database.name}}})
        self._act()

    def position(self, database: Ref, pod: str) -> Position:
        timeline = str(at(self.objects[database], 'status', 'timeline'))
        return Position(timeline, verdict.lsn('0/70000A0') if timeline != ONE else verdict.lsn('0/7000100'))

    def history(self, database: Ref, pod: str, timeline: str) -> str:
        return self.history_file

    def log(self, pod: Ref, of: Sequence[live.ContainerLog]) -> str:
        if not self.keeps_logs:
            raise Refused('the pod is not there')
        return 'the store refused the key'

    def archive(self, database: declared.Database) -> Archive:
        if database.server_name != self.server_name:
            raise Refused(f'no archive under {database.server_name}')
        return Archive(_wal(*self.wal), tuple(self.backups))

    def names_at(self, database: declared.Database, timeline: str, moment: datetime) -> tuple[WalName, ...]:
        if database.server_name != self.server_name:
            raise Refused(f'no archive under {database.server_name}')
        return _wal(*self.at_making)

    def read_snapshots(self, claim: declared.Claim) -> tuple[Snapshot, ...]:
        if self.snapshots_error is not None:
            raise Refused(self.snapshots_error)
        if claim.repository != 'data':
            raise Refused(f'no repository under {claim.repository}')
        return tuple(self.snapshots)

    def state(self, ref: Ref, inputs: Mapping[str, object]) -> dict[str, object]:
        """The state of `ref`, declared with `inputs`."""
        more = inputs.get('metadata', {})
        assert isinstance(more, dict)
        return {'type': self.types[ref.kind], 'inputs': {**inputs, 'metadata': {**_metadata(ref), **more}}}

    def preview(self, reads: str = 'db', *, writes: str | None = 'db') -> dict[str, object]:
        """The document of a refreshed preview: a create for what the cluster lost and for what the state never held."""
        steps: list[dict[str, object]] = []
        for ref, inputs in _program(reads, writes=writes).items():
            step, state = {'urn': _urn(ref)}, self.state(ref, inputs)
            there = {'newState': state} if ref in self.objects else {}
            if ref in self.recorded:
                steps.append({**step, 'op': 'refresh', 'oldState': state, **there})
            if ref in self.recorded and there:
                steps.append({**step, 'op': 'same', 'oldState': state, 'newState': state})
            else:
                steps.append({**step, 'op': 'create', 'newState': state})
        return {'steps': steps}

    def apply(self, urns: Sequence[str], *, take_over: bool) -> int:
        """Each target is refreshed as its turn comes, then made or taken over, then written down."""
        standing = [ref for ref in MADE if _urn(ref) in urns and ref in self.objects and ref not in self.recorded]
        assert standing or not take_over, 'objects nobody has made yet were written as by one who takes them over'
        for ref in MADE:
            if _urn(ref) not in urns:
                continue
            if ref not in self.objects:
                self.recorded.discard(ref)
            self.acts += 1
            last = self.stopped = self.acts == self.stop_at
            if last and self.ends == 'refused':
                return 1
            if ref in standing and not take_over:
                return 1
            if ref not in self.objects or ref in self.recorded:
                self.make(ref)
            if last and self.ends == 'killed':
                raise _Stopped
            self.recorded.add(ref)
            if last:
                return 1
        return 0

    def pause(self) -> None:
        self.settle()
        self._act()

    # What becomes of it.

    def make(self, ref: Ref) -> None:
        """`ref` made as the program declares it."""
        assert ref not in self.objects, f'{ref} was made over what was left of it'
        if ref == DB:
            assert INSTANCE not in self.objects, 'the database was made over the claim of the one before'
            assert APP._replace(kind=POD) not in self.objects, 'the database was made beside its running application'
        owned = _owned_by(at(self.objects.get(DATA), 'metadata', 'uid'))
        self.put(ref, {'metadata': owned if ref in (RESTORE, RELEASE) else {}, 'spec': {}})

    def settle(self) -> None:
        """What becomes of it in one wait: what takes its time goes one step on, and then the controllers do all they can."""
        for ref, it in list(self.objects.items()):
            if 'ending' in it:
                del self.objects[ref]
            elif at(it, 'status', 'phase') == live.UNRECOVERABLE and self.failures:
                self.failures -= 1
                if not self.failures:
                    del it['status']
            elif ref.kind == BACKUP:
                before = at(it, 'status', 'phase')
                it['status'] = {'phase': 'running' if before is None else 'completed'}
                if before == 'running':
                    timeline = str(at(self.objects[DB], 'status', 'timeline'))
                    self.backups.append(BaseBackup('20261219T030000', timeline, completed=True))
        while any(step() for step in (self._collect, self._run_pods, self._recover, self._fill)):
            pass

    def _collect(self) -> bool:
        """Delete what is being deleted and not held, and what an owner that is gone has left."""
        uids = {at(it, 'metadata', 'uid') for it in self.objects.values()}
        for ref, it in list(self.objects.items()):
            held = ref.kind == CLAIM and any(
                live.mounts(pod, ref) and at(pod, 'spec', 'nodeName')
                for other, pod in self.objects.items()
                if other.kind == POD
            )
            orphan = any(uid not in uids for uid in owners(it))
            if not held and (orphan or at(it, 'metadata', 'deletionTimestamp')) and 'ending' not in it:
                if ref == INSTANCE:
                    it['ending'] = True
                else:
                    del self.objects[ref]
                return True
        return False

    def _run_pods(self) -> bool:
        """A pod for a workload held above zero, on a node once its claim is no longer being deleted."""
        for workload, claim in MOUNTS.items():
            pod = workload._replace(kind=POD)
            wanted = live.Live(self.objects).count(workload) > 0
            if wanted and pod not in self.objects:
                volumes = [{'persistentVolumeClaim': {'claimName': claim.name}}]
                self.put(pod, {'metadata': {'labels': {'app': workload.name}}, 'spec': {'volumes': volumes}})
                return True
            if not wanted and pod in self.objects and 'ending' not in self.objects[pod]:
                self.objects[pod]['ending'] = True
                return True
            if wanted and live.Live(self.objects).stands(claim) and 'nodeName' not in self._spec(pod):
                self._spec(pod)['nodeName'] = 'n1'
                return True
        return False

    def _recover(self) -> bool:
        if DB not in self.objects or 'status' in self.objects[DB]:
            return False
        if self.failures:
            owner = {'ownerReferences': [{'kind': DATABASE, 'uid': at(self.objects[DB], 'metadata', 'uid')}]}
            self.put(INSTANCE, {'metadata': {'labels': {live.DATABASE_LABEL: 'db'}, **owner}})
            self.put(INSTANCE._replace(kind=POD), {'metadata': owner})
            self.objects[DB]['status'] = {'phase': live.UNRECOVERABLE, 'phaseReason': 'bootstrap-instance failed.'}
            return True
        # As PostgreSQL numbers it (`findNewestTimeLine`, src/backend/access/transam/timeline.c).
        timeline = f'{int(max(it[:8] for it in self.wal), 16) + 1:08X}'
        self.wal.append(f'{timeline}.history')
        self.answers(timeline)
        return True

    def answers(self, timeline: str) -> None:
        """The database on `timeline`, with its claim, `Ready`."""
        conditions = [{'type': 'Ready', 'status': 'True'}]
        self.objects[DB]['status'] = {'conditions': conditions, 'currentPrimary': 'db-1', 'timeline': timeline}
        owner = {'ownerReferences': [{'kind': DATABASE, 'uid': at(self.objects[DB], 'metadata', 'uid')}]}
        self.put(INSTANCE, {'metadata': {'labels': {live.DATABASE_LABEL: 'db'}, **owner}})

    def _fill(self) -> bool:
        for workload, claim in MOUNTS.items():
            placed = 'nodeName' in self.objects.get(workload._replace(kind=POD), {}).get('spec', ())  # pyright: ignore[reportOperatorIssue]
            if claim in self.objects and 'status' not in self.objects[claim] and placed:
                if claim == DATA:
                    if RESTORE not in self.objects:
                        continue
                    self.objects[RESTORE]['status'] = {'latestMoverStatus': {'logs': self.copied}}
                self.objects[claim]['status'] = {'phase': 'Bound'}
                return True
        return False

    def put(self, ref: Ref, it: dict[str, object]) -> None:
        self.clock += 1
        made = f'2026-12-19T00:00:00.{self.clock:06d}+00:00'
        more = it.get('metadata', {})
        assert isinstance(more, dict)
        own: dict[str, object] = _metadata(
            ref, uid=f'00000000-0000-0000-0000-{self.clock:012x}', creationTimestamp=made
        )
        self.objects[ref] = it | {'metadata': {**own, **more}}

    def _spec(self, ref: Ref) -> dict[str, object]:
        return cast('dict[str, object]', self.objects[ref]['spec'])

    def metadata(self, ref: Ref) -> dict[str, object]:
        return cast('dict[str, object]', self.objects[ref]['metadata'])

    def _act(self) -> None:
        self.acts += 1
        if self.acts == self.stop_at:
            self.stopped = True
            raise _Stopped


@dataclass(frozen=True)
class _Buckets:
    """The archive and restic repository of `world`."""

    world: _World

    def read(self, database: declared.Database) -> Archive:
        return self.world.archive(database)

    def names_at(self, database: declared.Database, timeline: str, moment: datetime) -> tuple[WalName, ...]:
        return self.world.names_at(database, timeline, moment)

    def snapshots(self, claim: declared.Claim) -> tuple[Snapshot, ...]:
        return self.world.read_snapshots(claim)


def _world(types: Mapping[str, str]) -> _World:
    """Both applications at their counts, every claim filled, and the database on its first timeline."""
    world = _World(types)
    for workload, count in COUNTS.items():
        selector = {'matchLabels': {'app': workload.name}}
        volumes = [{'persistentVolumeClaim': {'claimName': MOUNTS[workload].name}}]
        spec = {'replicas': count, 'selector': selector, 'template': {'spec': {'volumes': volumes}}}
        world.put(workload, {'spec': spec})
    for ref in MADE:
        world.make(ref)
    world.put(SOURCED, {'status': {'lastSyncTime': '2026-12-01T03:00:00Z'}})
    world.put(CACHE, {})
    world.answers(ONE)
    world.settle()
    return world


@pytest.fixture
def world(types: Mapping[str, str]) -> _World:
    return _world(types)


def _lose_everything(world: _World) -> None:
    """The node is gone with every claim, its pods, and what the claims owned; the database's `Cluster` stands with no claim."""
    for ref in (DATA, FILES, CACHE, INSTANCE, *(it._replace(kind=POD) for it in MOUNTS)):
        del world.objects[ref]
    world.objects[DB]['status'] = {'phase': live.UNRECOVERABLE}


def _give_up_by_hand(world: _World) -> None:
    """A person deletes the claims of running applications, which stay while a pod holds them, and the database."""
    for ref in (DATA, FILES, DB):
        world.metadata(ref)['deletionTimestamp'] = 'now'


def _give_up_the_database(world: _World) -> None:
    """A person deletes the database alone, beside its running application."""
    world.metadata(DB)['deletionTimestamp'] = 'now'


def _run(
    world: _World,
    *,
    keep: Mapping[Ref, str] | None = None,
    preview: Mapping[str, object] | None = None,
    rebuilt: bool = False,
    accept_empty: Mapping[Ref, str] | None = None,
    accept_unread: Mapping[Ref, str] | None = None,
) -> int:
    """One run, whose screen is all that is left in what `world` said."""
    world.said.clear()
    return Run(
        declared=declared.parse(json.dumps(preview or world.preview())),
        cluster=world,
        buckets=_Buckets(world),
        apply=world.apply,
        keep=keep or {},
        say=world.said.append,
        pause=world.pause,
        now=lambda: datetime(2026, 12, 19, 3, tzinfo=UTC) + timedelta(seconds=world.clock),
        rebuilt=rebuilt,
        accept_empty=accept_empty or {},
        accept_unread=accept_unread or {},
    ).go()


@pytest.mark.parametrize('waits', [0, 3])
@pytest.mark.parametrize('ends', ['killed', 'cancelled', 'refused'])
@pytest.mark.parametrize('lose', [_lose_everything, _give_up_by_hand, _give_up_the_database])
def test_a_run_again_finishes_what_was_lost_wherever_the_one_before_was_stopped(
    types: Mapping[str, str], lose: Callable[[_World], None], ends: str, waits: int
) -> None:
    """Every act and every wait of a run is a place to stop it, and what is left there, or becomes of it, is all a run again has."""
    cut = 0
    while True:
        cut += 1
        world = _world(types)
        lose(world)
        world.stop_at, world.ends = cut, ends
        try:
            ended = _run(world)
            stopped = False
            assert not world.stopped, f'the run went on from an apply that was {ends}, at {cut}'
        except _Stopped, Refused:
            assert world.stopped, f'{cut}: {world.said}'
            stopped = True
            for _ in range(waits):
                world.settle()
            ended = _run(world)
        held = live.Live(world.objects)
        assert ended == 0, f'stopped after {cut}: {world.said}'
        assert all(held.stands(it) for it in MADE), f'stopped after {cut}'
        assert world.recorded == {*MADE, *COUNTS}, f'stopped after {cut}'
        assert all(held.get(it, 'status', 'phase') == 'Bound' for it in (DATA, FILES)), f'stopped after {cut}'
        assert {it: held.count(it) for it in COUNTS} == COUNTS, f'stopped after {cut}'
        assert lose is not _give_up_by_hand or CACHE not in world.objects, (
            f'the copies follow the old node, after {cut}'
        )
        assert [it.timeline for it in world.backups] == [ONE, TWO], f'stopped after {cut}'
        if not stopped:
            return
        done = world.acts
        assert _run(world) == 0
        assert world.acts == done, f'a run with nothing gone acted, after one stopped after {cut}'


def _short(world: _World) -> None:
    world.history_file = '1\t0/3000000\tx\n'


def _behind(world: _World) -> None:
    world.at_making = ('00000002.history',)


def _not_read(world: _World) -> None:
    world.history_file = 'cat: no such file\n'


@pytest.mark.parametrize('comes_back', [_short, _behind, _not_read])
def test_an_application_stays_stopped_behind_a_recovery_that_is_not_read_as_whole(
    world: _World, comes_back: Callable[[_World], None]
) -> None:
    _lose_everything(world)
    comes_back(world)

    assert _run(world) == 1
    held = live.Live(world.objects)
    assert (held.count(APP), held.count(WEB)) == (0, COUNTS[WEB])
    assert len(world.backups) == 1


def _printed(world: _World) -> list[argparse.Namespace]:
    """The arguments of each `make-again` the last run printed, as the command reads them."""
    command = f'{RUN} make-again'
    lines = [it.strip() for it in world.said if it.strip().startswith(command)]
    return [cli.build_parser().parse_args(shlex.split(it.removeprefix(command))) for it in lines]


def _follow(world: _World, printed: argparse.Namespace) -> int:
    """The run a printed `make-again` asks for."""
    return _run(
        world,
        keep=dict(printed.keep),
        rebuilt=printed.rebuilt,
        accept_empty=dict(printed.accept_empty),
        accept_unread=dict(printed.accept_unread),
    )


def _kept(world: _World) -> dict[Ref, str]:
    """The `--keep` the screen of the last run asks for first."""
    return dict(next(it.keep for it in _printed(world) if it.keep))


@pytest.mark.parametrize('hidden', [True, False], ids=['of the same number', 'of the next number'])
def test_a_database_kept_after_one_recovery_is_asked_about_after_the_next(world: _World, *, hidden: bool) -> None:
    """Once its timeline is hidden, the recovery made again takes the same number for its own."""
    _lose_everything(world)
    _short(world)
    assert _run(world) == 1

    first = _kept(world)
    assert _run(world, keep=first) == 0
    assert live.Live(world.objects).count(APP) == COUNTS[APP]
    assert world.backups[-1].timeline == TWO

    _give_up_the_database(world)
    if hidden:
        world.wal = [it for it in world.wal if not it.startswith(TWO)]
        world.backups = [it for it in world.backups if it.timeline != TWO]
    else:
        world.wal += _segments(TWO, 3, 9)
        world.history_file += '2\t0/7000000\tx\n'
    assert _run(world, keep=first) == 1
    assert at(world.objects[DB], 'status', 'timeline') == (TWO if hidden else THREE)
    assert live.Live(world.objects).count(APP) == 0
    assert _run(world, keep=_kept(world)) == 0


def test_an_application_that_runs_is_not_stopped_for_a_recovery_that_came_short(world: _World) -> None:
    """A rebuild's chain has started it by then, and what it has written is its owner's to judge."""
    world.wal.append('00000002.history')
    del world.objects[INSTANCE]
    world.answers(TWO)
    _short(world)

    assert _run(world) == 1
    assert live.Live(world.objects).count(APP) == COUNTS[APP]


@pytest.mark.parametrize('earlier', [ONE, TWO])
def test_the_delete_of_a_short_database_is_offered_only_where_a_base_backup_from_before_it_is_left(
    world: _World, earlier: str
) -> None:
    """With none left, the delete would lose what the database holds and bring back nothing more."""
    _lose_everything(world)
    _short(world)
    assert _run(world) == 1
    world.backups = [_base(earlier)]

    assert _run(world) == 1
    assert any('delete cluster' in it for it in world.said) == (earlier == ONE)


@pytest.mark.parametrize(
    ('reads', 'backups'),
    [
        pytest.param('old', [_base(ONE)], id='it is declared to start from another archive'),
        pytest.param('db', [_base(ONE, completed=False)], id='no base backup of it completed'),
    ],
)
def test_a_database_with_nothing_of_its_own_to_start_from_is_left_and_the_rest_is_made(
    world: _World, reads: str, backups: list[BaseBackup]
) -> None:
    _lose_everything(world)
    world.scale(APP, 0)
    world.backups = backups

    assert _run(world, preview=world.preview(reads)) == 1
    held = live.Live(world.objects)
    assert not held.ready(DB)
    assert held.count(APP) == 0
    assert held.stands(DATA)
    assert held.get(FILES, 'status', 'phase') == 'Bound'


@pytest.mark.parametrize('keeps_logs', [True, False])
def test_a_recovery_that_fails_is_said_once_and_waited_for_until_a_try_succeeds(
    world: _World, *, keeps_logs: bool
) -> None:
    """It is tried again with no hand on it, and the application comes back behind it, whether its log is read or not."""
    _lose_everything(world)
    world.failures, world.keeps_logs = 3, keeps_logs

    assert _run(world) == 0
    assert live.Live(world.objects).count(APP) == COUNTS[APP]
    assert len([it for it in world.said if 'delete pod db-1' in it]) == 1
    assert any('bootstrap-instance failed.' in it for it in world.said)
    assert ('the store refused the key' in world.said) == keeps_logs


BEFORE_MAKING = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)
AFTER_MAKING = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)


def _standing_empty(world: _World, *, ran: str | None) -> None:
    """Leave `DATA` standing with `NO_COPY` in its restore's log and `SOURCED` recording `ran` (or none)."""
    world.objects[RESTORE]['status'] = {'latestMoverStatus': {'logs': 'No eligible snapshots found'}}
    world.objects[SOURCED]['status'] = {} if ran is None else {'lastSyncTime': ran}


def _annotated(world: _World, **annotations: str) -> Mapping[str, object]:
    """The preview with the source of `DATA` in it, carrying `annotations`."""
    spec = {'sourcePVC': DATA.name, 'restic': {'repository': 'data'}}
    state = world.state(SOURCED, {'kind': SOURCE, 'spec': spec, 'metadata': {'annotations': annotations}})
    source = {'urn': _urn(SOURCED), 'op': 'same', 'oldState': state, 'newState': state}
    return {'steps': [*items(world.preview(), 'steps'), source]}


MAY_BE = {conventions.MAY_BE_EMPTY: 'nobody has written yet'}
FOUND_EMPTY = '== Directory is empty skipping backup ==='


@pytest.mark.parametrize('ran', [None, '2027-01-01T03:00:00Z'], ids=['empty etcd', 'immediate sync after making'])
@pytest.mark.parametrize('annotations', [{}, MAY_BE], ids=['ordinary', 'may_be_empty'])
@pytest.mark.parametrize('fresh', [False, True], ids=['no post-making snapshot', 'with fresh post-making snapshot'])
def test_an_emptied_claim_with_a_snapshot_before_making_is_unfinished_even_after_cluster_loss_or_sync(
    world: _World, ran: str | None, annotations: dict[str, str], *, fresh: bool
) -> None:
    """A hidden snapshot stored before the claim was made flags it unfinished regardless of etcd, `may_be_empty`, or a newer sync."""
    _standing_empty(world, ran=ran)
    world.snapshots = [Snapshot('snap-old', hidden=True, stored=BEFORE_MAKING)]
    if fresh:
        world.snapshots.append(Snapshot('snap-new', hidden=False, stored=AFTER_MAKING))

    assert _run(world, preview=_annotated(world, **annotations)) == 1
    assert live.Live(world.objects).count(APP) == COUNTS[APP]


@pytest.mark.parametrize(
    ('annotations', 'ends'),
    [
        pytest.param(MAY_BE, 0, id='may_be_empty declared'),
        pytest.param({}, 1, id='not declared may_be_empty'),
    ],
)
def test_an_emptied_claim_with_no_snapshot_after_cluster_loss_passes_only_when_declared_may_be_empty(
    world: _World, annotations: dict[str, str], ends: int
) -> None:
    """With empty etcd and no snapshot in the bucket, only a `may_be_empty` claim passes."""
    _standing_empty(world, ran=None)

    assert _run(world, preview=_annotated(world, **annotations), rebuilt=True) == ends


@pytest.mark.parametrize(
    ('rebuilt', 'made_here', 'ends'),
    [
        pytest.param(True, False, 1, id='standing under --rebuilt'),
        pytest.param(False, True, 1, id='made in this run'),
        pytest.param(False, False, 0, id='standing first land outside --rebuilt'),
    ],
)
def test_a_claim_with_only_post_making_snapshots_is_unfinished_when_rebuilt_or_made_and_passes_when_standing(
    world: _World, *, rebuilt: bool, made_here: bool, ends: int
) -> None:
    """Purged copies plus a fresh post-making snapshot stay unfinished on rebuild or making, while standing day-1 claims still pass."""
    world.snapshots = [Snapshot('snap-new', hidden=False, stored=AFTER_MAKING)]
    if made_here:
        _lose_everything(world)
        world.objects[SOURCED]['status'] = {'lastSyncTime': '2027-01-01T03:00:00Z'}
        world.copied = 'No eligible snapshots found'
    else:
        _standing_empty(world, ran='2027-01-01T03:00:00Z')

    assert _run(world, rebuilt=rebuilt) == ends


FRESH = Snapshot('fresh', hidden=False, stored=AFTER_MAKING)


@pytest.mark.parametrize(
    'before',
    [
        pytest.param([Snapshot('hidden', hidden=True, stored=BEFORE_MAKING)], id='hidden copies alone from before'),
        pytest.param([], id='no copy from before'),
    ],
)
def test_the_delete_of_an_emptied_claim_is_not_offered_where_nothing_would_be_restored(
    world: _World, before: list[Snapshot]
) -> None:
    """The next making restores the fresh copy or none, and what the claim holds would be lost for it."""
    _standing_empty(world, ran=None)
    world.snapshots = [*before, FRESH]

    assert _run(world, rebuilt=True) == 1
    assert not any('delete pvc' in it for it in world.said)


def test_the_delete_of_an_emptied_claim_is_offered_with_the_moment_that_restores_its_newest_copy_from_before(
    world: _World,
) -> None:
    _standing_empty(world, ran=None)
    newest = Snapshot('newest', hidden=False, stored=BEFORE_MAKING + timedelta(milliseconds=250))
    older = Snapshot('older', hidden=False, stored=BEFORE_MAKING - timedelta(days=1))
    world.snapshots = [older, newest, FRESH]

    assert _run(world) == 1
    screen = '\n'.join(world.said)
    named = re.search(r'`restore_as_of` of (\S+ \S+Z)', screen)
    assert named is not None and named.start() < screen.index(f'delete pvc {DATA.name}')
    moment = datetime.fromisoformat(named[1])
    assert max((it for it in world.snapshots if it.stored <= moment), key=lambda it: it.stored) == newest


@pytest.mark.parametrize('apart', [timedelta(0), timedelta(seconds=1)])
def test_a_copy_stored_in_the_second_a_claim_was_made_in_is_from_before_it(world: _World, apart: timedelta) -> None:
    """The cluster cuts the making to its second, and no copy of a claim is done within its first."""
    _standing_empty(world, ran='2027-01-01T03:00:00Z')
    made = live.Live(world.objects).made(DATA).replace(microsecond=0)
    world.metadata(DATA)['creationTimestamp'] = made.isoformat()
    world.snapshots = [Snapshot('beside', hidden=False, stored=made + timedelta(milliseconds=500) + apart)]

    assert _run(world) == (0 if apart else 1)


def test_a_claim_that_stands_is_not_made_again_with_the_job_beside_it(world: _World) -> None:
    """One that landed empty and is backed up since stays a first land when only its release Job was gone."""
    _standing_empty(world, ran='2027-01-01T03:00:00Z')
    world.snapshots = [FRESH]
    del world.objects[RELEASE]

    assert _run(world) == 0
    assert live.Live(world.objects).stands(RELEASE)


@pytest.mark.parametrize('rebuilt', [True, False])
def test_a_claim_whose_restore_s_log_is_empty_is_unfinished_after_a_rebuild_and_named_elsewhere(
    world: _World, *, rebuilt: bool
) -> None:
    """VolSync reports a restore as successful with no log where it cannot read the mover's pod."""
    world.objects[RESTORE]['status'] = {'latestMoverStatus': {'logs': ''}}

    assert _run(world, rebuilt=rebuilt) == rebuilt
    assert any(f'{RESTORE} says nothing' in it for it in world.said)
    assert [_follow(world, it) for it in _printed(world)] == [0] * rebuilt


@pytest.mark.parametrize('empty', [True, False])
def test_an_acceptance_of_one_reading_does_not_pass_the_other(world: _World, *, empty: bool) -> None:
    logs = 'No eligible snapshots found' if empty else ''
    world.objects[RESTORE]['status'] = {'latestMoverStatus': {'logs': logs}}
    uid = {DATA: live.Live(world.objects).uid(DATA)}

    assert _run(world, rebuilt=True, accept_empty=None if empty else uid, accept_unread=uid if empty else None) == 1
    assert _run(world, rebuilt=True, accept_empty=uid if empty else None, accept_unread=None if empty else uid) == 0


@pytest.mark.parametrize('first', ['keep', 'accept_empty'])
def test_a_printed_command_keeps_every_flag_of_the_run_that_prints_it(world: _World, first: str) -> None:
    """After a rebuild with a short database and an emptied claim, either answer leaves the other question, and both end it."""
    world.wal.append('00000002.history')
    del world.objects[INSTANCE]
    world.answers(TWO)
    _short(world)
    _standing_empty(world, ran='2027-01-01T03:00:00Z')
    world.snapshots = [FRESH]

    assert _run(world, rebuilt=True) == 1
    assert _follow(world, next(it for it in _printed(world) if getattr(it, first))) == 1
    assert _follow(world, next(it for it in _printed(world) if it.keep and it.accept_empty)) == 0


def test_a_claim_restored_from_a_copy_is_finished_with_the_bucket_out_of_reach(world: _World) -> None:
    _lose_everything(world)
    world.snapshots_error = 'B2 does not answer'

    assert _run(world) == 0


@pytest.mark.parametrize('annotations', [{}, MAY_BE], ids=['ordinary', 'may_be_empty'])
def test_an_unread_claim_repository_fails_closed(world: _World, annotations: dict[str, str]) -> None:
    """A bucket refusal on `snapshots()` leaves the claim unfinished even when `may_be_empty` is declared."""
    _standing_empty(world, ran=None)
    world.snapshots_error = 'B2 refused the key'

    assert _run(world, preview=_annotated(world, **annotations)) == 1
    assert any(line.startswith('UNFINISHED: no reading of ') for line in world.said)


@pytest.mark.parametrize('claim', [Ref(LEDGER, CLAIM, 'missing'), FILES], ids=['not declared', 'not backed'])
@pytest.mark.parametrize('empty', [True, False])
def test_an_acceptance_of_no_backed_claim_is_refused_ahead_of_any_work(
    world: _World, claim: Ref, *, empty: bool
) -> None:
    _lose_everything(world)
    with pytest.raises(Refused, match=str(claim)):
        _ = _run(
            world,
            accept_empty={claim: 'a-uid'} if empty else None,
            accept_unread=None if empty else {claim: 'a-uid'},
        )
    assert world.acts == 0


def test_an_acceptance_holds_for_one_making_of_its_claim(world: _World) -> None:
    _standing_empty(world, ran=None)
    world.snapshots = [Snapshot('snap-old', hidden=True, stored=BEFORE_MAKING)]
    assert _run(world) == 1
    (first,) = _printed(world)
    assert _follow(world, first) == 0

    del world.objects[DATA]
    world.copied = 'No eligible snapshots found'
    assert _follow(world, first) == 1
    (second,) = _printed(world)
    assert _follow(world, second) == 0


@pytest.mark.parametrize(
    ('annotations', 'last_log', 'ends', 'says'),
    [
        pytest.param(MAY_BE, FOUND_EMPTY, 0, 'nobody has written yet', id='declared, and last found empty'),
        pytest.param(
            MAY_BE,
            'processed 41 files, 1.2 MiB in 0:01\nsnapshot 5f1e saved\n',
            1,
            'snapshot 5f1e saved',
            id='declared, and its copies are gone',
        ),
        pytest.param(MAY_BE, '', 1, 'holding: nothing', id='declared, and its last run is not read'),
        pytest.param({}, FOUND_EMPTY, 1, 'came back EMPTY', id='not declared'),
    ],
)
def test_a_claim_that_comes_back_empty_is_finished_by_its_declaration_only_as_its_last_run_left_it(
    world: _World, annotations: dict[str, str], last_log: str, ends: int, says: str
) -> None:
    """The declaration accounts for a claim nobody has written to, and not for a repository that lost what it held."""
    _lose_everything(world)
    cast('dict[str, object]', world.objects[SOURCED]['status'])['latestMoverStatus'] = {'logs': last_log}
    world.copied = 'No eligible snapshots found'

    assert _run(world, preview=_annotated(world, **annotations)) == ends
    assert any(says in line for line in world.said)


def test_a_workload_apps_does_not_declare_keeps_its_database_from_being_made(world: _World) -> None:
    """Nothing would say what count to give it back, and a recovery under a running application hands it whatever came."""
    _lose_everything(world)
    stray = Ref(LEDGER, DEPLOYMENT, 'by-hand')
    world.put(stray, {'spec': {'replicas': 1}})

    assert _run(world) == 1
    held = live.Live(world.objects)
    assert (held.count(stray), held.count(APP), held.ready(DB)) == (1, COUNTS[APP], False)


def test_what_the_program_no_longer_declares_is_not_declared(world: _World) -> None:
    """Its refresh reads it as it stands, and the delete planned for it comes after."""
    state = world.state(Ref(NOTES, CLAIM, 'retired'), _program('db')[FILES])
    step = {'urn': 'retired', 'oldState': state}
    steps = [*items(world.preview(), 'steps'), {**step, 'op': 'refresh', 'newState': state}, {**step, 'op': 'delete'}]

    assert declared.parse(json.dumps({'steps': steps})) == declared.parse(json.dumps(world.preview()))


def _renamed(world: _World) -> Mapping[str, object]:
    """The preview once the resource of `FILES` has another name in the program, with no alias."""
    old, new = world.state(FILES, _program('db')[FILES]), 'urn:renamed'
    steps = [it for it in items(world.preview(), 'steps') if at(it, 'urn') != _urn(FILES)]
    renamed = [{'urn': new, 'op': 'create', 'newState': old}, {'urn': _urn(FILES), 'op': 'delete', 'oldState': old}]
    return {'steps': [*steps, *renamed]}


@pytest.mark.parametrize('gone', [False, True])
def test_a_claim_the_state_holds_under_another_name_is_not_taken_over(world: _World, *, gone: bool) -> None:
    """The next deploy deletes the old name, and the claim made or recorded under the new one with it."""
    if gone:
        _lose_everything(world)

    with pytest.raises(Refused, match=_urn(FILES)):
        _ = _run(world, preview=_renamed(world))
    assert world.acts == 0


def test_what_is_made_with_a_claim_is_its_own_and_no_other_claim_s(world: _World) -> None:
    other = Ref(LEDGER, CLAIM, 'media-g1')
    restore = other._replace(kind=DESTINATION)
    owner = {'ownerReferences': [{'kind': CLAIM, 'name': other.name, 'uid': None}]}
    more = [
        {'urn': _urn(ref), 'op': 'create', 'newState': world.state(ref, inputs)}
        for ref, inputs in {
            other: {'spec': {'storageClassName': conventions.SC_LOCAL}},
            restore: {'spec': {'restic': {'repository': 'media'}}, 'metadata': owner},
        }.items()
    ]

    found = declared.parse(json.dumps({'steps': [*items(world.preview(), 'steps'), *more]}))
    made = {claim.ref: {it.ref for it in claim.resources} for claim in found.claims}
    assert made == {DATA: {DATA, RESTORE, RELEASE}, FILES: {FILES}, other: {other, restore}}


def test_what_is_not_found_is_never_read_as_nothing_gone(types: Mapping[str, str]) -> None:
    """A label or a log's words that a release spells another way ends the run, or leaves it unfinished."""
    world = _world(types)
    world.metadata(INSTANCE)['labels'] = {}
    with pytest.raises(Refused, match=live.DATABASE_LABEL):
        _ = _run(world)

    workloads = [it for it in items(world.preview(), 'steps') if at(it, 'urn') in {_urn(APP), _urn(WEB)}]
    with pytest.raises(Refused, match='declares no claim'):
        _ = declared.parse(json.dumps({'steps': workloads}))

    world = _world(types)
    _lose_everything(world)
    world.copied = 'restored it'
    assert _run(world) == 1


# What is read of the program.


def _handed(program: Recorder, kind: str) -> dict[Ref, object]:
    """What the program hands each object of `kind`, found by the kind it is handed and not by its type."""
    return {
        Ref(it.inputs['metadata']['namespace'], kind, it.inputs['metadata']['name']): it.inputs
        for it in program.declared
        if it.inputs.get('kind') == kind
    }


def _preview(declarations: Iterable[Declaration], *, held: bool, **types: str) -> str:
    """The preview of a program that declares `declarations`, over a state that is `held` as declared or holds nothing, with each kind of `types` by the type given there."""
    steps: list[dict[str, object]] = []
    for it in declarations:
        state = {'type': types.get(it.inputs.get('kind', ''), it.typ), 'inputs': it.inputs}
        before = {'op': 'same', 'oldState': state} if held else {'op': 'create'}
        steps.append({'urn': f'{it.typ}::{it.name}', **before, 'newState': state})
    return json.dumps({'steps': steps})


@pytest.mark.parametrize('held', [False, True])
def test_every_claim_restore_and_database_the_program_declares_is_read(program: Recorder, *, held: bool) -> None:
    local = conventions.SC_LOCAL
    claims = {ref for ref, it in _handed(program, CLAIM).items() if at(it, 'spec', 'storageClassName') == local}
    restores = {ref for ref, it in _handed(program, DESTINATION).items() if at(it, 'spec', 'restic')}
    databases = set(_handed(program, DATABASE))
    assert claims and restores and databases

    found = declared.parse(_preview(program.declared, held=held))
    assert {it.ref for it in found.claims} == claims
    assert {it.restore for it in found.claims} - {None} == restores
    assert {it.ref for it in found.databases} == databases


def test_every_claim_the_program_declares_may_be_empty_is_read_with_its_reason(program: Recorder) -> None:
    reasons = {
        source._replace(kind=CLAIM, name=str(at(it, 'spec', 'sourcePVC'))): reason
        for source, it in _handed(program, SOURCE).items()
        if (reason := at(it, 'metadata', 'annotations', conventions.MAY_BE_EMPTY)) is not None
    }
    assert reasons

    found = declared.parse(_preview(program.declared, held=True))
    assert {it.ref: it.may_be_empty for it in found.claims if it.may_be_empty is not None} == reasons


def test_a_database_carries_its_archivers_server_name_or_defaults_to_its_cluster_name(world: _World) -> None:
    """The WAL archiver's `serverName` names the archive, falling back to the `Cluster` name when omitted."""
    (explicit,) = declared.parse(json.dumps(world.preview('db-pg18', writes='db-pg18'))).databases
    assert (explicit.ref, explicit.server_name, explicit.own_archive) == (DB, 'db-pg18', True)

    (defaulted,) = declared.parse(json.dumps(world.preview('db', writes=None))).databases
    assert (defaulted.ref, defaulted.server_name) == (DB, DB.name)

    omitted = world.preview('db', writes=None)
    db_step = next(it for it in items(omitted, 'steps') if at(it, 'urn') == _urn(DB))
    plugins = cast('list[object]', at(db_step, 'newState', 'inputs', 'spec', 'plugins'))
    plugins.insert(0, {'isWALArchiver': False, 'parameters': {'serverName': 'non-archiver'}})
    (ignored_other,) = declared.parse(json.dumps(omitted)).databases
    assert ignored_other.server_name == DB.name


def test_every_database_the_program_declares_is_read_with_its_archivers_server_name(program: Recorder) -> None:
    expected: dict[Ref, str] = {}
    for ref, it in _handed(program, DATABASE).items():
        archiver = next((plugin for plugin in items(it, 'spec', 'plugins') if at(plugin, 'isWALArchiver')), None)
        named = at(archiver, 'parameters', 'serverName')
        expected[ref] = named if isinstance(named, str) and named else ref.name
    assert any(server_name != ref.name for ref, server_name in expected.items())

    found = declared.parse(_preview(program.declared, held=True))
    assert {it.ref: it.server_name for it in found.databases} == expected


def test_a_short_recovery_with_a_distinct_server_name_splits_cluster_and_archive_names(world: _World) -> None:
    """Cluster operations and `--keep` address the `Cluster` name while archive reads and `backup-bucket hide` address `serverName`."""
    world.server_name = 'db-pg18'
    _lose_everything(world)
    _short(world)

    assert _run(world, preview=world.preview('db-pg18', writes='db-pg18')) == 1
    assert live.Live(world.objects).ready(DB)
    assert live.Live(world.objects).count(APP) == 0
    assert _kept(world).keys() == {DB}
    assert any(f'-n {LEDGER} delete cluster {DB.name} --cascade=foreground' in line for line in world.said)
    assert any(f'backup-bucket hide {LEDGER} --database db-pg18 --timeline {TWO}' in line for line in world.said)

    assert _run(world, keep=_kept(world), preview=world.preview('db-pg18', writes='db-pg18')) == 0
    assert live.Live(world.objects).count(APP) == COUNTS[APP]
    assert world.backups[-1].timeline == TWO


def test_buckets_reads_a_databases_archive_under_its_server_name_rather_than_its_cluster_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`Buckets` reaches the archive at `server_name` for both `read` and `names_at`."""
    pinned_tools.require(rclone.RCLONE)
    monkeypatch.setenv('no_proxy', s3_server.HOST)
    monkeypatch.setenv('NO_PROXY', s3_server.HOST)
    barman = conventions.BackupFamily.BARMAN
    original_environment = rclone.environment

    with s3_server.serving() as server:
        server.bucket(barman.bucket)
        backend = s3_backends[DEFAULT_ACCOUNT_ID]['aws']

        def put_dated(path: str, body: bytes) -> None:
            server.put(barman.bucket, path, body)
            backend.get_bucket(barman.bucket).keys.getlist(path)[-1].last_modified = STORED.replace(tzinfo=None)

        moved = conventions.repo_path(barman, LEDGER, 'db-pg18')
        put_dated(f'{moved}/wals/{ONE}00000000/{ONE}0000000000000001', b'wal')
        put_dated(f'{moved}/base/20261201T030000/backup.info', b'status=DONE\ntimeline=1\n')

        cluster_named = conventions.repo_path(barman, LEDGER, DB.name)
        put_dated(f'{cluster_named}/wals/0000000900000000/000000090000000000000001', b'wal')
        put_dated(f'{cluster_named}/base/20261209T030000/backup.info', b'status=DONE\ntimeline=9\n')

        def local_environment(key: b2.AppKey) -> dict[str, str]:
            return {
                name: server.endpoint if value == conventions.B2_ACCOUNT.s3_endpoint else value
                for name, value in original_environment(key).items()
            }

        monkeypatch.setattr(rclone, 'environment', local_environment)
        scope = conventions.writer_scope(LEDGER, barman)
        outputs: Mapping[str, object] = {
            rclone.BACKUP_KEYS: {scope: {'id': server.key.id, 'secret': server.key.secret}}
        }
        buckets = cli.Buckets(outputs, 'physical')
        database = declared.Database(
            declared.Resource(DB, _urn(DB), recorded=True), own_archive=True, server_name='db-pg18'
        )

        read = buckets.read(database)
        listed = buckets.names_at(database, ONE, STORED + timedelta(days=1))

    assert read.timelines == (ONE,)
    assert read.backups == (BaseBackup('20261201T030000', ONE, completed=True),)
    assert [it.segment for it in listed] == ['0000000000000001']


def test_buckets_reads_a_claims_current_and_hidden_snapshots_and_handles_absent_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`Buckets.snapshots` lists current and hidden versions under `snapshots/` with exact timestamps and returns `()` on an absent prefix."""
    pinned_tools.require(rclone.RCLONE)
    monkeypatch.setenv('no_proxy', s3_server.HOST)
    monkeypatch.setenv('NO_PROXY', s3_server.HOST)
    volsync = conventions.BackupFamily.VOLSYNC
    original_environment = rclone.environment
    earlier = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    later = datetime(2026, 12, 10, 4, 30, tzinfo=UTC)

    with s3_server.serving() as server:
        server.bucket(volsync.bucket)
        backend = s3_backends[DEFAULT_ACCOUNT_ID]['aws']

        def put_dated(path: str, body: bytes, at_time: datetime) -> None:
            server.put(volsync.bucket, path, body)
            backend.get_bucket(volsync.bucket).keys.getlist(path)[-1].last_modified = at_time.replace(tzinfo=None)

        def local_environment(key: b2.AppKey) -> dict[str, str]:
            return {
                name: server.endpoint if value == conventions.B2_ACCOUNT.s3_endpoint else value
                for name, value in original_environment(key).items()
            }

        monkeypatch.setattr(rclone, 'environment', local_environment)
        scope = conventions.writer_scope(LEDGER, volsync)
        outputs: Mapping[str, object] = {
            rclone.BACKUP_KEYS: {scope: {'id': server.key.id, 'secret': server.key.secret}}
        }
        buckets = cli.Buckets(outputs, 'physical')

        repo = conventions.repo_path(volsync, LEDGER, 'data')
        put_dated(f'{repo}/config', b'restic-config', earlier)
        put_dated(f'{repo}/data/ab/pack1', b'pack-data', earlier)
        put_dated(f'{repo}/snapshots/snapold01', b'old', earlier)

        # Hide the earlier snapshot via rclone delete, leaving a delete marker and a hidden version.
        (prefix,) = hide.prefixes(LEDGER, claims=('data',), databases=())
        env = local_environment(b2.AppKey(key_id=server.key.id, key=server.key.secret))
        _ = rclone.run(['delete', f'{prefix.source}snapshots/snapold01'], env, scope=prefix.scope, what='hide test')

        put_dated(f'{repo}/snapshots/snapnew02', b'new', later)

        claim = declared.Claim(
            declared.Resource(DATA, _urn(DATA), recorded=True),
            (declared.Resource(RESTORE, _urn(RESTORE), recorded=True),),
            point=None,
            repository='data',
        )
        absent = declared.Claim(
            declared.Resource(Ref(LEDGER, CLAIM, 'missing-g1'), 'urn:missing', recorded=True),
            (declared.Resource(Ref(LEDGER, DESTINATION, 'missing-g1'), 'urn:missing-dst', recorded=True),),
            point=None,
            repository='missing',
        )

        found = buckets.snapshots(claim)
        empty = buckets.snapshots(absent)

    assert set(found) == {
        Snapshot(name='snapold01', hidden=True, stored=earlier),
        Snapshot(name='snapnew02', hidden=False, stored=later),
    }
    assert empty == ()


@pytest.mark.parametrize(
    'printed',
    [
        pytest.param('not json', id='non-json'),
        pytest.param('{}', id='non-list'),
        pytest.param('["bare"]', id='non-object entry'),
        pytest.param('[{"Path": "abc"}]', id='missing ModTime'),
        pytest.param('[{"Path": "abc", "ModTime": "not-a-time"}]', id='bad ModTime'),
        pytest.param('[{"Path": "abc", "ModTime": "2026-12-01T03:00:00"}]', id='naive ModTime'),
    ],
)
def test_repository_snapshots_refuses_malformed_lsjson_output(monkeypatch: pytest.MonkeyPatch, printed: str) -> None:
    """Malformed `rclone lsjson` output fails closed at the boundary with `Refused`."""
    (prefix,) = hide.prefixes(LEDGER, claims=('data',), databases=())

    def fake_run(*args: object, **kwargs: object) -> str:
        del args, kwargs
        return printed

    monkeypatch.setattr(rclone, 'run', fake_run)

    with pytest.raises(Refused):
        _ = repository.snapshots(prefix, {})


def test_every_backed_claim_the_program_declares_is_read_with_its_repository(program: Recorder) -> None:
    """Every backed claim in `apps` carries the repository name its `ReplicationSource` declares, but one on the NAS, which is not made again."""
    claims = _handed(program, CLAIM)
    expected = {
        source._replace(kind=CLAIM, name=str(at(it, 'spec', 'sourcePVC'))): str(at(it, 'spec', 'restic', 'repository'))
        for source, it in _handed(program, SOURCE).items()
        if at(claims[source._replace(kind=CLAIM, name=str(at(it, 'spec', 'sourcePVC')))], 'spec', 'storageClassName')
        == conventions.SC_LOCAL
    }
    assert expected and all(expected.values())

    found = declared.parse(_preview(program.declared, held=True))
    assert {it.ref: it.repository for it in found.claims if it.restore is not None} == expected
    assert {it.ref for it in found.claims if it.restore is None and it.repository is not None} == set()


def test_a_preview_with_missing_or_mismatched_claim_repository_is_refused(world: _World) -> None:
    """A backed claim whose restore or source lacks `spec.restic.repository`, or whose source and restore disagree, is refused."""
    missing_dst = world.preview()
    dst_step = next(it for it in items(missing_dst, 'steps') if at(it, 'urn') == _urn(RESTORE))
    cast('dict[str, object]', at(dst_step, 'newState', 'inputs', 'spec', 'restic')).pop('repository')
    with pytest.raises(Refused, match='repository'):
        _ = declared.parse(json.dumps(missing_dst))

    missing_src = _annotated(world)
    src_step = next(it for it in items(missing_src, 'steps') if at(it, 'urn') == _urn(SOURCED))
    cast('dict[str, object]', at(src_step, 'newState', 'inputs', 'spec', 'restic')).pop('repository')
    with pytest.raises(Refused, match='repository'):
        _ = declared.parse(json.dumps(missing_src))

    mismatched = _annotated(world)
    src_step = next(it for it in items(mismatched, 'steps') if at(it, 'urn') == _urn(SOURCED))
    cast('dict[str, object]', at(src_step, 'newState', 'inputs', 'spec', 'restic'))['repository'] = 'other'
    with pytest.raises(Refused, match='other'):
        _ = declared.parse(json.dumps(mismatched))


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('kind', [CLAIM, DESTINATION, DATABASE])
def test_a_preview_without_what_the_program_declares_copies_of_is_refused(
    program: Recorder, kind: str, *, held: bool
) -> None:
    """Each would be read as nothing lost: a claim, the restore that fills it, and a database."""
    without = [it for it in program.declared if it.inputs.get('kind') != kind]
    with pytest.raises(Refused, match=kind):
        _ = declared.parse(_preview(without, held=held))


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('kind', [CLAIM, DESTINATION, JOB, DATABASE])
def test_a_preview_that_declares_a_kind_by_a_type_of_another_group_is_refused(
    program: Recorder, kind: str, *, held: bool
) -> None:
    """Its objects are none that a run reads, whatever their kind is called."""
    with pytest.raises(Refused, match=kind):
        _ = declared.parse(_preview(program.declared, held=held, **{kind: f'crds:example.com/v1:{kind}'}))
