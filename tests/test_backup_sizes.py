"""The backup-sizes reader: what it reads off VolSync's sources, what it serves, and the tripwire on the lines it reads.

The reader is read over a list of sources in the API's shape: a source whose
last sync succeeded with restic's summary in its status, one whose mover found
its claim empty, one whose last sync failed after restic printed its summary,
one whose log holds neither line, a move's source, which carries no retention
label and no restic repository, and one that lacks each of the two alone. A
successful sync's log is VolSync's filter of a mover's log as the status holds
it (`internal/controller/mover/restic/logfilter.go`, VolSync 0.16.0), and a
failed one's is the log unfiltered, cut to the same tail.

**The tripwire** runs the pinned mover image's own script,
`/mover-restic/entry.sh backup`, as a restic source's mover runs it, into a
local repository, over an empty directory and over a directory of known
files, and holds the reader's reading of its output to the directory. It runs
as `pinned_image` has a case run an image: skipped where podman is not on
`PATH`, failed on CI's runner, every container carrying `--rm`, a `--timeout`
and the module's label (framework/testing.md §1). The pin it runs is held
to the release of the chart that runs the movers.

Literals written here are the upstream projects' contracts: the API's fields
of a `ReplicationSource`, the environment a restic source's mover is given
(`internal/controller/mover/restic/mover.go`, VolSync 0.16.0), and
Prometheus' text format.
"""

from __future__ import annotations

import ast
import http.client
import os
import re
import signal
import sys
import threading
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

import process_sessions
import pytest
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster import conventions
from kluster.components.monitoring import backup_size_reader
from kluster.components.monitoring.backup_size_reader import Cluster, Size
from kluster.lib.versions import Versions, read_project

ROOT = Path(__file__).resolve().parents[1]

#: The label every container a case starts carries, which the census of what a
#: run left reads: `podman ps --all --filter label=kluster-test=test_backup_sizes`.
LABEL = f'kluster-test={Path(__file__).stem}'

MOVER = 'volsync-mover'

#: What a mover of a `ReplicationSource` reads the claim at, keeps its cache at,
#: and its temporary files (`mountPath`, `resticCacheMountPath`, the `tempdir`
#: volume), and where the local repository stands in for the bucket.
SOURCE_DATA = '/data'
SOURCE_CACHE = '/cache'
SOURCE_TMP = '/tmp'
REPOSITORY = '/repository'

#: The bound on one copy, of a few megabytes into a local repository: a
#: stop-loss under the case bound, which nothing asserts on.
RUN_TIMEOUT = 120
CASE_TIMEOUT = PULL_TIMEOUT + RUN_TIMEOUT + 60

RETENTION = conventions.RETENTION_LABEL


def _source(
    namespace: str,
    name: str,
    *,
    retention: str | None,
    repository: str | None,
    result: str | None = None,
    logs: str = '',
    synced: str | None = '2026-12-14T03:00:41Z',
) -> dict[str, object]:
    """A `ReplicationSource` as the API lists it, with the fields the reader reads."""
    spec: dict[str, object] = (
        {'restic': {'repository': repository}} if repository is not None else {'rsyncTLS': {'address': 'mover'}}
    )
    status: dict[str, object] = {}
    if synced is not None:
        status['lastSyncTime'] = synced
    if result is not None:
        status['latestMoverStatus'] = {'result': result, 'logs': logs}
    return {
        'apiVersion': 'volsync.backube/v1alpha1',
        'kind': 'ReplicationSource',
        'metadata': {
            'namespace': namespace,
            'name': name,
            'labels': {} if retention is None else {RETENTION: retention},
        },
        'spec': spec,
        'status': status,
    }


#: A source whose last sync succeeded, its status holding restic's summary.
SUMMARY = _source(
    'golinks',
    'data-g0',
    retention='standard',
    repository='data',
    result='Successful',
    logs=(
        'no parent snapshot found, will read all files\n'
        'Added to the repository: 14.391 KiB (5.230 KiB stored)\n'
        'processed 9 files, 13.745 KiB in 0:02\n'
        'snapshot 4d2c7a1e saved\n'
        'Restic completed in 4s'
    ),
)
#: A source whose mover found its claim empty, and took no copy.
EMPTIED = _source(
    'splitpro',
    'uploads-g0',
    retention='precious',
    repository='uploads',
    result='Successful',
    logs='== Directory is empty skipping backup ===',
)
#: A source whose last sync failed after restic's summary: the copy could not
#: read some of the claim, and restic exits 3. VolSync keeps a failed run's
#: log unfiltered, cut to the same tail (`mover.go`, VolSync 0.16.0).
FAILED = _source(
    'webdav',
    'files-g0',
    retention='bulky',
    repository='files',
    result='Failed',
    logs=(
        '=== Starting backup ===\n'
        'error: open /data/locked: permission denied\n'
        'processed 3946 files, 1.022 GiB in 0:03\n'
        'snapshot 7a3c9e10 saved\n'
        'Warning: at least one source file could not be read'
    ),
)
#: A source whose last sync succeeded and whose log holds neither line.
UNSTATED = _source(
    'matrix',
    'data-g0',
    retention='precious',
    repository='data',
    result='Successful',
    logs='snapshot 9b1f0c2d saved\nRestic completed in 6s',
)
#: A move's source: an rsync source with no retention label.
MOVE = _source('golinks', 'data-g0-to-g1', retention=None, repository=None, result='Successful', logs='')
#: A source carrying a retention class and no restic repository.
UNREPOSITORIED = _source('spoolman', 'data-g0', retention='standard', repository=None, result='Successful', logs='')
#: A restic source carrying no retention label, whose sync succeeded.
UNCLASSED = _source(
    'emailproxy',
    'cache-g0',
    retention=None,
    repository='cache',
    result='Successful',
    logs='processed 2 files, 512 B in 0:00',
)

SOURCES = [SUMMARY, EMPTIED, FAILED, UNSTATED, MOVE, UNREPOSITORIED, UNCLASSED]

type Sample = tuple[str, frozenset[tuple[str, str]]]

_LINE = re.compile(r'^(?P<name>\w+)\{(?P<labels>[^}]*)\} (?P<value>\S+)$')
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def _parsed(text: str) -> dict[Sample, float]:
    """Each sample of an exposition in Prometheus' text format, by its name and its labels."""
    found: dict[Sample, float] = {}
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        match = _LINE.fullmatch(line)
        assert match, line
        labels = frozenset(_LABEL.findall(match['labels']))
        key = (match['name'], labels)
        assert key not in found, f'{line} is served twice'
        found[key] = float(match['value'])
    return found


def _claim(namespace: str, retention: str, repository: str) -> frozenset[tuple[str, str]]:
    return frozenset({('namespace', namespace), ('class', retention), ('repository', repository)})


def _served(sources: list[dict[str, object]]) -> dict[Sample, float]:
    return _parsed(backup_size_reader.exposition(backup_size_reader.readings(sources, RETENTION)))


def test_each_kind_of_source_is_served_as_its_last_syncs_size_or_as_unread() -> None:
    """A summary is its files and bytes, the empty line zero, a failed sync no size, neither line unread.

    A source with no retention label is not read, nor one with no restic
    repository; a move's source has neither.
    """
    golinks = _claim('golinks', 'standard', 'data')
    splitpro = _claim('splitpro', 'precious', 'uploads')
    webdav = _claim('webdav', 'bulky', 'files')
    matrix = _claim('matrix', 'precious', 'data')
    files, data, unread = backup_size_reader.FILES, backup_size_reader.BYTES, backup_size_reader.UNREAD

    assert _served(SOURCES) == {
        (files, golinks): 9,
        (data, golinks): pytest.approx(13.745 * 1024),
        (unread, golinks): 0,
        (files, splitpro): 0,
        (data, splitpro): 0,
        (unread, splitpro): 0,
        (unread, webdav): 0,
        (unread, matrix): 1,
    }


def test_two_sources_of_one_claim_are_served_as_the_later_ones_sync() -> None:
    """One repository written by two generations reads as one claim, at the newer copy."""
    older = _source(
        'golinks',
        'data-g1',
        retention='standard',
        repository='data',
        result='Successful',
        logs='processed 2 files, 512 B in 0:00',
        synced='2026-12-13T03:00:41Z',
    )
    files = backup_size_reader.FILES

    for sources in ([older, SUMMARY], [SUMMARY, older]):
        assert _served(sources)[(files, _claim('golinks', 'standard', 'data'))] == 9


@pytest.mark.parametrize(
    ('line', 'expected'),
    [
        ('processed 3 files, 512 B in 0:00', Size(3, 512)),
        ('processed 9 files, 13.745 KiB in 0:02', Size(9, 13.745 * 2**10)),
        ('processed 3947 files, 1.023 GiB in 0:03', Size(3947, 1.023 * 2**30)),
        ('processed 120 files, 4.500 MiB in 1:02:03', Size(120, 4.5 * 2**20)),
        ('processed 1 files, 2.000 TiB in 3:04:05', Size(1, 2 * 2**40)),
        ('  processed 0 files, 0 B in 0:00', Size(0, 0)),
    ],
)
def test_restics_summary_is_read_in_every_unit_it_prints(line: str, expected: Size) -> None:
    """`%d B` under a KiB, and otherwise three decimals of the largest binary unit under the size (restic 0.18.1, `internal/ui/format.go`)."""
    found = backup_size_reader.size(f'snapshot 1 saved\n{line}\nRestic completed in 3s')

    assert found is not None
    assert (found.files, found.bytes) == (expected.files, pytest.approx(expected.bytes))


def test_the_program_imports_nothing_the_image_does_not_carry() -> None:
    """The image the reader runs in holds no code of this repository, and the reader reads nothing beside the standard library."""
    tree = ast.parse(Path(backup_size_reader.__file__).read_text())
    imported = {
        name.split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }

    assert imported <= set(sys.stdlib_module_names) | {'__future__'}


# -- The server ------------------------------------------------------------------------


class _Listed(Cluster):
    """The API server as a list of sources, or as a listing that fails."""

    def __init__(self, sources: list[dict[str, object]] | None) -> None:
        super().__init__('https://api.invalid')
        self.listed = sources

    def sources(self, label: str) -> list[Mapping[str, object]]:
        if self.listed is None:
            raise ConnectionRefusedError('the API server refused the listing')
        return list(self.listed)


@contextmanager
def _scraped(cluster: Cluster) -> Generator[http.client.HTTPResponse]:
    """The answer to one scrape of a reader listing from `cluster`, served on a port of its own."""
    server = backup_size_reader.server(cluster, RETENTION, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=COMMAND_TIMEOUT)
        connection.request('GET', '/metrics')
        yield connection.getresponse()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(COMMAND_TIMEOUT)


def test_a_scrape_is_served_the_listing_it_made() -> None:
    with _scraped(_Listed(SOURCES)) as response:
        assert response.status == 200
        assert _parsed(response.read().decode()) == _served(SOURCES)


def test_a_scrape_whose_listing_fails_is_answered_with_an_error() -> None:
    """Nothing is served from an earlier listing: vmagent records the target down, which `ScrapeTargetDown` reads."""
    with _scraped(_Listed(None)) as response:
        assert response.status == 503


def test_the_program_told_to_stop_exits_0() -> None:
    """SIGTERM ends the program by its own exit, where a program without a handler ends by the signal, and as process 1 not at all."""
    command = [sys.executable, '-I', '-B', backup_size_reader.__file__, '--port=0', f'--label={RETENTION}']
    api_server = {'KUBERNETES_SERVICE_HOST': 'api.invalid', 'KUBERNETES_SERVICE_PORT': '443'}
    with process_sessions.started(command, env=api_server, stderr=process_sessions.PIPE, text=True) as program:
        log = program.stderr
        assert log is not None
        # Its first line says it serves.
        assert log.readline()
        os.kill(program.pid, signal.SIGTERM)
        assert program.wait(timeout=COMMAND_TIMEOUT) == 0, log.read()


# -- The tripwire ----------------------------------------------------------------------


def test_the_mover_pin_is_the_release_of_the_volsync_chart_pin() -> None:
    """The controller expects its own release's mover, and renovate moves the image and the chart in separate managers."""
    versions = Versions(read_project(ROOT / 'Pulumi.yaml'))
    assert pinned(MOVER).tag == versions.chart['volsync'].version


def _copied(data: Path, root: Path) -> str:
    """The output of one copy of `data`, made by the pinned mover's `entry.sh backup` as a restic source's mover makes one."""
    require_podman("the copy is VolSync's own, by the pinned mover image's script")
    cache, scratch, repository = root / 'cache', root / 'tmp', root / 'repository'
    for directory in (cache, scratch, repository):
        directory.mkdir()
    environment = {
        'DATA_DIR': SOURCE_DATA,
        'RESTIC_CACHE_DIR': SOURCE_CACHE,
        'PRIVILEGED_MOVER': '0',
        'RESTIC_REPOSITORY': REPOSITORY,
        'RESTIC_PASSWORD': 'a-password-of-the-test',
    }
    name = f'kluster-test-backup-sizes-{uuid.uuid4().hex[:12]}'
    argv = [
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
        '--user=0:0',
        '--read-only',
        f'--volume={data}:{SOURCE_DATA}:ro',
        f'--volume={cache}:{SOURCE_CACHE}',
        f'--volume={scratch}:{SOURCE_TMP}',
        f'--volume={repository}:{REPOSITORY}',
        *(f'--env={key}={value}' for key, value in environment.items()),
        '--entrypoint=/mover-restic/entry.sh',
        pulled(pinned(MOVER)),
        'backup',
    ]
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(argv, timeout=RUN_TIMEOUT, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_movers_output_over_an_empty_claim_reads_as_zero(tmp_path: Path) -> None:
    data = tmp_path / 'data'
    data.mkdir()

    assert backup_size_reader.size(_copied(data, tmp_path)) == Size(0, 0)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_movers_output_over_known_files_reads_as_their_count_and_bytes(tmp_path: Path) -> None:
    """Every file under the claim's root but `lost+found`, which the mover excludes, at the precision restic prints.

    The files are over a MiB in all, so the summary prints a unit and three
    decimals of it, which bounds the reading to half a thousandth of a MiB.
    """
    data = tmp_path / 'data'
    (data / 'sub').mkdir(parents=True)
    (data / 'lost+found').mkdir()
    sizes = {'a.txt': 5, 'b.bin': 3 << 19, 'sub/c': 1}
    for path, length in sizes.items():
        _ = (data / path).write_bytes(b'k' * length)
    _ = (data / 'lost+found' / 'orphan').write_bytes(b'x' * 4096)

    found = backup_size_reader.size(_copied(data, tmp_path))

    assert found is not None
    assert found.files == len(sizes)
    assert found.bytes == pytest.approx(sum(sizes.values()), abs=2**20 / 2000)
