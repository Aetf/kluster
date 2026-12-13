"""Each backed claim's weekly spot-restore, as `Claim.pod` renders it, run on real copies under its pinned images.

The declarations are `claim`'s and `Claim.pod`'s, against mocks, under the
images `Pulumi.yaml` pins: one claim declaring two SQLite databases, a file
and a directory, whose workload is a stand-in with a readiness probe, and one
whose drill reads the bytes alone. Each case runs the declared CronJob's pod
as its containers say: the init containers in order, then the check, each
with its command, its arguments, its environment and its mounts, every
volume a directory of the case's, in the image the container names, pulled
by its digest (`pinned_image`). The workload's containers, the sidecars, are
not run: the kubelet holds the check behind their startup probes, and
whether an application becomes ready on a copy is that application's, read
by its first live drill. The one thing added is the repository: a local
restic repository mounted into each container, which the Secret's
`RESTIC_REPOSITORY` names in place of the bucket, with the password the
copies were made with; the writer key's halves are values no bucket reads.

Each copy is VolSync's own: the pinned mover image's `entry.sh backup`, run
as a `ReplicationSource`'s restic mover is, with the claim's data at `/data`.
So these cases are what holds the declaration to VolSync's script and
restic's semantics: the environment's names, the `--include` patterns, the
snapshot `SELECT_PREVIOUS` selects, the paths the judge reads, the mover
image's shell refusing an empty restore, and its restic checking the
repository over the cache the restore filled. VolSync's
script selects a snapshot by its time to the second, so a case's second copy
is made in a later second than its first ended in. Every container runs as
one user, as the pod's do: the root of the rootless user namespace, which
owns the case's directories, holding no capability; the pod's user is the
claim's, which no case reads.

A torn database is a copy of a healthy one with one of its pages overwritten.
The module's fixture holds it to the precondition every case reads it under:
the judge image's SQLite refuses it.

Those cases run as `pinned_image` has them: skipped where podman is not on
`PATH`, failed on CI's runner, and every container carrying `--rm`, a
`--timeout` and the module's label (framework/testing.md §1).

Literals written here are the upstream projects' contracts: VolSync's
script, its action and the environment a restic source's mover is given
(`internal/controller/mover/restic/mover.go`, VolSync 0.16.0), the
Kubernetes fields, and SQLite's file format.
"""

from __future__ import annotations

import sqlite3
import subprocess
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import apps_program
import process_sessions
import pulumi_kubernetes as k8s
import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster import conventions
from kluster.components.apps.storage import Backed, Database, Engine, SpotRestoreImages, backed, claim
from kluster.components.monitoring.operator_objects import type_token
from kluster.lib.k8s import UNCONSTRAINED, Ciphertext
from kluster.lib.versions import Versions, read_project

ROOT = Path(__file__).resolve().parents[1]

CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'
VM_RULE = type_token('VMRule')

#: The label every container a case starts carries, which the census of what a
#: run left reads: `podman ps --all --filter label=kluster-test=test_spot_restore`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: The two pins the declarations run.
MOVER = 'volsync-mover'
JUDGE = 'volume-judge'

#: The claims, each the one claim of a namespace of its own: one declaring
#: databases, and one whose drill reads the bytes alone.
SQLITE_CLAIM = 'sqlite'
PLAIN_CLAIM = 'plain'
#: The SQLite databases the first declares: a file, and a directory of files.
DATABASE = 'app/db.sqlite3'
INDEX = 'index'
INDEX_FILES = ('index/main.db', 'index/folder.db')

#: The stand-in for the first claim's workload: a container with a readiness
#: probe, which runs as a sidecar no case starts.
STAND_IN = k8s.core.v1.ContainerArgs(
    name='app',
    image='registry.example.invalid/app',
    readiness_probe=k8s.core.v1.ProbeArgs(http_get=k8s.core.v1.HTTPGetActionArgs(path='/ready', port=8080)),
)

#: Where each container finds the local repository standing in for the
#: bucket, and the password the copies are made with.
REPOSITORY = '/repository'
PASSWORD = 'a-password-of-the-test'

#: What a mover of a `ReplicationSource` reads the claim at, keeps its cache
#: at, and its temporary files (`mountPath`, `resticCacheMountPath`, the
#: `tempdir` volume).
SOURCE_DATA = '/data'
SOURCE_CACHE = '/cache'
SOURCE_TMP = '/tmp'

#: The bound on one container's run, which restores or judges a copy of a few
#: hundred kilobytes: a stop-loss under the case bound, which nothing asserts on.
RUN_TIMEOUT = 60
#: The case bound: both pulls, two copies, and the pod's containers, each run at
#: its stop-loss.
CASE_TIMEOUT = 2 * PULL_TIMEOUT + 7 * RUN_TIMEOUT
#: The name the drill's pod gives the claim's volume, the workload's.
VOLUME = 'data'
#: The container the drill's pod runs the judge in.
JUDGE_CONTAINER = 'sqlite-judge'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='declared')
async def declared_fixture() -> Recorder:
    """The two claims, under `STANDARD`, with the drill's images `Pulumi.yaml` pins, each drilled from its workload's pod."""
    monitor = await run_with(Recorder(), stack='apps')
    images = SpotRestoreImages(mover=pinned(MOVER), judge=pinned(JUDGE))

    def written(name: str) -> Ciphertext:
        return Ciphertext(
            conventions.sealed.writer_key(name, conventions.BackupFamily.VOLSYNC),
            dict.fromkeys(conventions.WRITER_KEY_FIELDS, 'AgB-sealed'),
        )

    declarations: dict[str, Backed] = {
        SQLITE_CLAIM: backed(
            conventions.STANDARD,
            written(SQLITE_CLAIM),
            databases=(Database(Engine.SQLITE, DATABASE), Database(Engine.SQLITE, INDEX)),
            images=images,
        ),
        PLAIN_CLAIM: backed(
            conventions.STANDARD,
            written(PLAIN_CLAIM),
            databases=(),
            images=images,
            bytes_alone='the stand-in starts nowhere alone',
        ),
    }
    async with declaring():
        for name, retention in declarations.items():
            made = claim(name, 'data', 1, retention, namespace=name, uid=1234, constraints=UNCONSTRAINED)
            _ = made.pod(volume=VOLUME, labels={'app': name}, containers=[STAND_IN], volumes=[made])
    return monitor


def _named(monitor: Recorder, typ: str, namespace: str) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(typ) if it.inputs['metadata']['namespace'] == namespace]
    return found


# -- The declaration -----------------------------------------------------------------------


def test_the_mover_pin_is_the_release_of_the_volsync_chart_pin() -> None:
    """The controller expects its own release's mover, and renovate moves the image and the chart in separate managers."""
    versions = Versions(read_project(ROOT / 'Pulumi.yaml'))
    assert pinned(MOVER).tag == versions.chart['volsync'].version


def test_the_drills_rules_resolve_to_their_playbook(declared: Recorder) -> None:
    """Each drill's two alerts name the playbook entry that answers them (operations.md §5)."""
    rules = [
        rule
        for found in declared.of_type(VM_RULE)
        for group in found.inputs['spec']['groups']
        for rule in group['rules']
        if 'alert' in rule
    ]

    assert len(rules) == 2 * len((SQLITE_CLAIM, PLAIN_CLAIM))
    apps_program.assert_playbooks_resolve(rules)


# -- The drill, run ------------------------------------------------------------------------


def _sqlite(path: Path, rows: int) -> None:
    """A SQLite database of several pages at `path`: a table of `rows` rows, and an index over it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        _ = connection.execute('CREATE TABLE entries (id INTEGER PRIMARY KEY, name TEXT)')
        _ = connection.execute('CREATE INDEX entries_by_name ON entries (name)')
        _ = connection.executemany(
            'INSERT INTO entries (name) VALUES (?)', [(f'entry-{n:06d}-{"x" * 80}',) for n in range(rows)]
        )
    connection.close()


def _torn(healthy: bytes) -> bytes:
    """`healthy` with its second-to-last page overwritten, as a copy read beside a write can hold it."""
    page = int.from_bytes(healthy[16:18])
    pages = len(healthy) // page
    torn = bytearray(healthy)
    torn[(pages - 2) * page : (pages - 1) * page] = bytes(range(256)) * (page // 256)
    return bytes(torn)


def _run(name: str, argv: list[str]) -> subprocess.CompletedProcess[str]:
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        return process_sessions.run(argv, timeout=RUN_TIMEOUT, text=True)


def _container(image: str, *options: str) -> tuple[str, list[str]]:
    """The name and the head of a `podman run` of `image`, with the module's label and the options a case's container carries."""
    name = f'kluster-test-spot-restore-{uuid.uuid4().hex[:12]}'
    return name, [
        'podman',
        'run',
        '--rm',
        f'--name={name}',
        f'--timeout={CONTAINER_TIMEOUT}',
        f'--label={LABEL}',
        process_sessions.LOG_TO_FILE,
        '--network=none',
        '--cap-drop=all',
        '--security-opt=no-new-privileges',
        # One user for every container, as the pod's security context gives
        # its containers one: the judge image names a user of its own.
        '--user=0:0',
        *options,
        image,
    ]


#: How the judge image's SQLite meets a fixture: what `_checked` prints.
_CHECK = (
    'import sqlite3, sys\n'
    'try:\n'
    "    rows = sqlite3.connect(sys.argv[1]).execute('PRAGMA integrity_check').fetchall()\n"
    'except sqlite3.DatabaseError as error:\n'
    "    print('refused' if error.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) else 'error')\n"
    '    sys.exit()\n'
    "print('ok' if rows == [('ok',)] else 'rows')\n"
)


def _checked(fixture: bytes, directory: Path) -> str:
    """How the judge image's SQLite meets `fixture`: `refused` at the open or the check, `rows` other than `ok`, or `ok`."""
    _ = (directory / 'fixture.db').write_bytes(fixture)
    name, head = _container(pulled(pinned(JUDGE)), f'--volume={directory}:/check', '--entrypoint=python3')
    done = _run(name, [*head, '-c', _CHECK, '/check/fixture.db'])
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture(scope='module', name='torn_page')
def torn_page_fixture(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A torn database's bytes, which the judge image's SQLite refuses as malformed, checked once for every case that reads it."""
    require_podman("the copies are VolSync's own, and the judge is the pinned image's")
    directory = tmp_path_factory.mktemp('torn')
    _sqlite(directory / 'healthy.db', 400)
    torn = _torn((directory / 'healthy.db').read_bytes())
    assert _checked(torn, directory) == 'refused'
    return torn


def _index_key_overwritten(healthy: bytes) -> bytes:
    """`healthy` with five bytes of the first key in an index's leaf page overwritten, its page header intact."""
    page = int.from_bytes(healthy[16:18])
    torn = bytearray(healthy)
    for number in range(len(healthy) // page):
        start = number * page
        header = start + (100 if number == 0 else 0)
        # A leaf page of an index is type 0x0a. Its first cell is where the
        # cell pointer after its 8-byte header says: the page's free space can
        # still hold a key a split moved away, which no check reads.
        if torn[header] == 0x0A:
            cell = start + int.from_bytes(torn[header + 8 : header + 10])
            key = torn.index(b'entry-', cell, start + page)
            torn[key + 6 : key + 11] = b'zzzzz'
            return bytes(torn)
    raise AssertionError('the fixture holds no leaf page of an index')


@pytest.fixture(scope='module', name='index_page')
def index_page_fixture(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A database whose index disagrees with its table: it opens, and the check returns rows other than `ok`."""
    require_podman("the copies are VolSync's own, and the judge is the pinned image's")
    directory = tmp_path_factory.mktemp('index')
    _sqlite(directory / 'healthy.db', 400)
    torn = _index_key_overwritten((directory / 'healthy.db').read_bytes())
    assert _checked(torn, directory) == 'rows'
    return torn


@dataclass(frozen=True)
class Outcome:
    """A run of the drill's pod: the container it ended in, its status and its output, and the judge's last line."""

    container: str
    returncode: int
    stdout: str
    stderr: str

    @property
    def last(self) -> str:
        return self.stdout.strip().splitlines()[-1]


class Drill:
    """One claim's repository, its copies made by VolSync's own backup, and the declared drill's pod run against it."""

    def __init__(self, declared: Recorder, namespace: str, tmp_path: Path) -> None:
        cronjob = _named(declared, CRONJOB, namespace)
        self.pod: dict[str, Any] = cronjob['spec']['jobTemplate']['spec']['template']['spec']
        maps = [it.inputs for it in declared.of_type(CONFIGMAP) if it.inputs['metadata']['namespace'] == namespace]
        self.files: Mapping[str, str] = maps[0]['data'] if maps else {}
        self.ran: dict[str, Outcome] = {}
        self.root = tmp_path
        self.repository = tmp_path / 'repository'
        self.repository.mkdir()
        self.images = {str(pinned(pin)): pulled(pinned(pin)) for pin in (MOVER, JUDGE)}
        self.copies = 0
        self.made: float = 0.0

    def copy(self, data: Path) -> None:
        """A copy of `data`, made by the pinned mover's `entry.sh backup` as a restic source's mover makes one.

        VolSync's script selects a snapshot by its time to the second, so a
        copy after another starts once the clock is past the second the one
        before it ended in.
        """
        while int(time.time()) <= int(self.made):
            time.sleep(0.05)
        self.copies += 1
        cache, scratch = self.root / f'source-cache-{self.copies}', self.root / f'source-tmp-{self.copies}'
        cache.mkdir()
        scratch.mkdir()
        environment = {
            'DATA_DIR': SOURCE_DATA,
            'RESTIC_CACHE_DIR': SOURCE_CACHE,
            'PRIVILEGED_MOVER': '0',
            'RESTIC_REPOSITORY': REPOSITORY,
            'RESTIC_PASSWORD': PASSWORD,
        }
        name, head = _container(
            self.images[str(pinned(MOVER))],
            '--read-only',
            f'--volume={data}:{SOURCE_DATA}',
            f'--volume={cache}:{SOURCE_CACHE}',
            f'--volume={scratch}:{SOURCE_TMP}',
            f'--volume={self.repository}:{REPOSITORY}',
            *(f'--env={key}={value}' for key, value in environment.items()),
            '--entrypoint=/mover-restic/entry.sh',
        )
        made = _run(name, [*head, 'backup'])
        assert made.returncode == 0, made.stdout + made.stderr
        self.made = time.time()

    def volume(self, name: str) -> Path:
        """The case's directory for the pod's volume `name`."""
        return self.root / 'volumes' / name

    def _volume(self, volume: Mapping[str, Any]) -> Path:
        directory = self.root / 'volumes' / volume['name']
        if not directory.exists():
            directory.mkdir(parents=True)
            if 'configMap' in volume:
                for key, text in self.files.items():
                    _ = (directory / key).write_text(text)
        return directory

    def _environment(self, container: Mapping[str, Any]) -> dict[str, str]:
        """The container's environment, a key of the repository's Secret standing for the case's repository."""
        secret = {'RESTIC_REPOSITORY': REPOSITORY, 'RESTIC_PASSWORD': PASSWORD}
        environment: dict[str, str] = {}
        for it in container.get('env', []):
            if 'value' in it:
                environment[it['name']] = it['value']
            else:
                key = it['valueFrom']['secretKeyRef']['key']
                environment[it['name']] = secret.get(key, f'{key}-no-bucket-reads')
        return environment

    def _run_container(self, container: Mapping[str, Any]) -> subprocess.CompletedProcess[str]:
        volumes = {it['name']: it for it in self.pod['volumes']}
        mounts = [
            f'--volume={self._volume(volumes[it["name"]])}:{it["mountPath"]}' + (':ro' if it.get('readOnly') else '')
            for it in container['volumeMounts']
        ]
        command = [*container['command'], *container.get('args', [])]
        name, head = _container(
            self.images[container['image']],
            *(('--read-only',) if container['securityContext']['readOnlyRootFilesystem'] else ()),
            *mounts,
            f'--volume={self.repository}:{REPOSITORY}',
            *(f'--env={key}={value}' for key, value in self._environment(container).items()),
            f'--entrypoint={command[0]}',
        )
        return _run(name, [*head, *command[1:]])

    def run(self) -> Outcome:
        """The pod as it runs: each init container in order but the sidecars, the pod ending in the first that fails, then the check."""
        for container in [*self.pod['initContainers'], *self.pod['containers']]:
            if container.get('restartPolicy') == 'Always':
                continue
            done = self._run_container(container)
            outcome = self.ran[container['name']] = Outcome(
                container['name'], done.returncode, done.stdout, done.stderr
            )
            if done.returncode != 0 or container in self.pod['containers']:
                return outcome
        raise AssertionError('the pod declares no regular container')


@pytest.fixture(name='drill')
def drill_fixture(declared: Recorder, tmp_path: Path) -> Drill:
    require_podman("the copies are VolSync's own, and the drill runs the pinned images")
    return Drill(declared, SQLITE_CLAIM, tmp_path)


def _healthy(data: Path) -> Path:
    """A claim's data holding both declared databases whole, and a file that is no database."""
    _sqlite(data / DATABASE, 400)
    for path in INDEX_FILES:
        _sqlite(data / path, 50)
    (data / 'settings.json').write_text('{}\n')
    return data


def _judged(outcome: Outcome) -> str:
    """The judge's last line, of a pod that ended in the judge."""
    assert outcome.container == JUDGE_CONTAINER, outcome
    return outcome.last


def _repository_checked(outcome: Outcome) -> None:
    """A pod that ran to its check, which found the repository whole."""
    assert (outcome.container, outcome.returncode) == ('check', 0), outcome


@pytest.mark.timeout(CASE_TIMEOUT)
def test_two_copies_whose_databases_open_pass_and_the_repository_checks(drill: Drill, tmp_path: Path) -> None:
    drill.copy(_healthy(tmp_path / 'before'))
    drill.copy(_healthy(tmp_path / 'newest'))

    outcome = drill.run()

    assert drill.ran[JUDGE_CONTAINER].last == 'passed', drill.ran[JUDGE_CONTAINER].stderr
    _repository_checked(outcome)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_refused_newest_copy_whose_copy_before_opens_is_torn(drill: Drill, tmp_path: Path, torn_page: bytes) -> None:
    drill.copy(_healthy(tmp_path / 'before'))
    newest = _healthy(tmp_path / 'newest')
    _ = (newest / DATABASE).write_bytes(torn_page)
    drill.copy(newest)

    outcome = drill.run()

    assert _judged(outcome) == f'torn: {DATABASE} refused in the newest copy; the copy before opens', outcome.stderr
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_refused_newest_copy_with_no_copy_before_is_torn_alone(
    drill: Drill, tmp_path: Path, torn_page: bytes
) -> None:
    newest = _healthy(tmp_path / 'newest')
    _ = (newest / DATABASE).write_bytes(torn_page)
    drill.copy(newest)

    outcome = drill.run()

    assert _judged(outcome) == f'torn: {DATABASE} refused in the newest copy, and there is no copy before it'
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_both_copies_refused_is_torn_twice(drill: Drill, tmp_path: Path, torn_page: bytes) -> None:
    for which in ('before', 'newest'):
        copy = _healthy(tmp_path / which)
        _ = (copy / DATABASE).write_bytes(torn_page)
        drill.copy(copy)

    outcome = drill.run()

    assert _judged(outcome) == f'torn twice: {DATABASE} refused in the newest copy and in the copy before'
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_refused_copy_before_beside_a_newest_copy_that_opens_is_torn(
    drill: Drill, tmp_path: Path, torn_page: bytes
) -> None:
    before = _healthy(tmp_path / 'before')
    _ = (before / INDEX_FILES[0]).write_bytes(torn_page)
    drill.copy(before)
    drill.copy(_healthy(tmp_path / 'newest'))

    outcome = drill.run()

    assert _judged(outcome) == f'torn: {INDEX_FILES[0]} refused in the copy before; the newest copy opens'
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_declared_database_missing_from_the_newest_copy_fails_naming_it(drill: Drill, tmp_path: Path) -> None:
    newest = tmp_path / 'newest'
    _sqlite(newest / DATABASE, 400)
    drill.copy(newest)

    outcome = drill.run()

    assert _judged(outcome) == f'failed: {INDEX} missing'
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_repository_with_no_copy_fails_as_no_copy_before_anything_reads_it(drill: Drill) -> None:
    """VolSync's script restores nothing and exits 0 from a repository with no snapshot, which a recovery would call a success."""
    outcome = drill.run()

    assert (outcome.container, outcome.returncode) == ('refuse-empty', 1), outcome
    assert outcome.last.startswith('failed: no copy')
    assert JUDGE_CONTAINER not in drill.ran


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_claim_whose_drill_reads_the_bytes_alone_passes_on_its_restore_and_the_check(
    declared: Recorder, tmp_path: Path
) -> None:
    require_podman("the copies are VolSync's own, and the drill runs the pinned images")
    drill = Drill(declared, PLAIN_CLAIM, tmp_path)
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'token.json').write_text('{}\n')
    drill.copy(data)

    outcome = drill.run()

    _repository_checked(outcome)
    assert (drill.volume(VOLUME) / 'token.json').read_text() == '{}\n'


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_newest_copy_whose_check_returns_rows_whose_copy_before_opens_is_torn(
    drill: Drill, tmp_path: Path, index_page: bytes
) -> None:
    """The database opens, and `integrity_check` finds its index disagreeing with its table."""
    drill.copy(_healthy(tmp_path / 'before'))
    newest = _healthy(tmp_path / 'newest')
    _ = (newest / DATABASE).write_bytes(index_page)
    drill.copy(newest)

    outcome = drill.run()

    assert _judged(outcome) == f'torn: {DATABASE} refused in the newest copy; the copy before opens', outcome.stderr
    assert outcome.returncode == 1


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_database_the_judge_cannot_open_for_a_reason_of_its_own_fails_as_a_judge_error(
    drill: Drill, tmp_path: Path
) -> None:
    """A copy in WAL mode, its log not yet folded in, in a directory the open cannot write its `-shm` into: no refusal of the copy.

    The directory's mode binds because the judge's container holds no
    capability, as the pod's drops `ALL`; with `CAP_DAC_OVERRIDE` its root
    user would write there anyway.
    """
    newest = _healthy(tmp_path / 'newest')
    staging = tmp_path / 'staging'
    staging.mkdir()
    writer = sqlite3.connect(staging / 'db.sqlite3')
    try:
        _ = writer.execute('PRAGMA journal_mode=WAL')
        _ = writer.execute('CREATE TABLE entries (id INTEGER PRIMARY KEY, name TEXT)')
        _ = writer.execute("INSERT INTO entries (name) VALUES ('an-entry')")
        writer.commit()
        for name in ('db.sqlite3', 'db.sqlite3-wal'):
            _ = (newest / 'app' / name).write_bytes((staging / name).read_bytes())
    finally:
        writer.close()
    (newest / 'app').chmod(0o555)
    drill.copy(newest)

    outcome = drill.run()

    assert _judged(outcome) == f'failed: judge error at {DATABASE}', outcome.stderr
    assert outcome.returncode == 1
