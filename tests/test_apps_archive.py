"""The archive bucket and the backup of a claim on the NAS in it: declared against mocks, and run by the pinned `restic`.

The claim, its directory, its class and its password are the test's own; the
bucket, its region and the writer key's row are the installation's, since a
claim on the NAS is backed up to the one archive bucket there is.

`restic` runs in the environment the declared Secret gives a mover, with the
server's key where the controller opens the sealed one, and with the
repository at `s3_server`'s address in place of AWS's. That server refuses a
read of an archived object, as S3 does, and applies no lifecycle by itself:
`midnight` plays the rules the bucket is declared with.
"""

from __future__ import annotations

import datetime as dt
import os
import socket
import string
import subprocess
from collections.abc import Iterator, Mapping
from pathlib import Path
from subprocess import DEVNULL
from typing import Any, cast
from urllib.parse import urlsplit

import pinned_tools
import process_sessions
import pytest
import pytest_asyncio
import s3_server
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.s3.models import FakeKey, s3_backends
from pulumi import runtime
from rendered_pods import in_namespace, the_one

from kluster import conventions
from kluster.components.apps import storage
from kluster.components.backup.archive import ArchiveBucket
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import set_pins

CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
PASSWORD = 'random:index/randomPassword:RandomPassword'
LIFECYCLE = 'aws:s3/bucketLifecycleConfiguration:BucketLifecycleConfiguration'
CRONJOB = 'kubernetes:batch/v1:CronJob'

NAMESPACE = conventions.sealed.ARCHIVE_WRITER_KEY.namespace
WRITER_KEY = Ciphertext(
    conventions.sealed.ARCHIVE_WRITER_KEY, {field: f'sealed-{field}' for field in conventions.WRITER_KEY_FIELDS}
)
REPOSITORY = conventions.repo_path(conventions.BackupFamily.VOLSYNC, NAMESPACE, 'masters')

MIB = 2**20

#: How long one run of `restic` against this machine may take: a stop-loss. One
#: that asks for an archived pack tries again for many minutes.
RUN_TIMEOUT = 30

#: The files of one batch, in number, of 5 MiB each. restic fills two packs of
#: files at a time and puts each piece of one in either, so a batch is over
#: what the two hold together: it fills at least one, and each that it fills
#: holds pieces of many files.
BATCH = 40


class Drawing(Recorder):
    """A monitor that draws a password of the length the program asks for."""

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ != PASSWORD:
            return {}
        return {'result': (string.ascii_letters * 2)[: int(cast('dict[str, Any]', args.inputs)['length'])]}


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The bucket, a claim on the NAS, and one of its directories backed up."""
    monitor = await run_with(Drawing(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = ArchiveBucket('kept', bucket_name='kept', retention_days=5, repositories=[REPOSITORY])
        _ = storage.nas_claim('photos', 'photos', 'Photos', namespace=NAMESPACE, read_only=False)
        _ = storage.nas_claim(
            'masters',
            'masters',
            'Photos/masters',
            namespace=NAMESPACE,
            read_only=True,
            retention=storage.backed(conventions.PRECIOUS, WRITER_KEY),
        )
    return monitor


# -- what is backed up ------------------------------------------------------------


def test_the_mover_reads_the_directory_itself_through_a_read_only_claim(declared: Recorder) -> None:
    """Where the directory is missing, its volume is not mounted and the mover's pod waits, with no empty tree to copy."""
    source = the_one(declared, SOURCE)
    claim = the_one(declared, CLAIM, source['spec']['sourcePVC'], namespace=NAMESPACE)
    volume = the_one(declared, VOLUME, claim['spec']['volumeName'])

    assert volume['spec']['nfs']['path'] == f'{conventions.NAS_EXPORT}/Photos/masters'
    assert volume['spec']['nfs']['readOnly'] is True
    # VolSync mounts a claim read-only where this is the one access it has, and
    # gives the cache the same access unless the source says another.
    assert claim['spec']['accessModes'] == ['ReadOnlyMany']
    assert source['spec']['restic']['cacheAccessModes'] == ['ReadWriteOnce']


def test_a_nas_claim_is_backed_up_only_where_it_says_so(declared: Recorder) -> None:
    assert len(in_namespace(declared, CLAIM, NAMESPACE)) == 2
    assert len(in_namespace(declared, SOURCE, NAMESPACE)) == 1


# -- the repository's life in the bucket ----------------------------------------------


@pytest.fixture(name='server')
def server_fixture() -> Iterator[s3_server.S3Server]:
    with s3_server.serving() as server:
        server.bucket(conventions.BUCKET_ARCHIVE)
        yield server


def secret_of(declared: Recorder) -> dict[str, str]:
    """What the Secret of the backup holds beside the sealed key."""
    source = the_one(declared, SOURCE)
    return the_one(declared, SEALED_SECRET, source['spec']['restic']['repository'])['spec']['template']['data']


class Restic:
    """The pinned `restic` in a mover's environment, over the files under `data`."""

    def __init__(self, secret: Mapping[str, str], server: s3_server.S3Server, root: Path) -> None:
        pinned_tools.require('restic')
        self.data, self._root, self._caches = root / 'data', root, 0
        self.data.mkdir()
        inherited = {it: value for it, value in os.environ.items() if not it.startswith(('RESTIC_', 'AWS_'))}
        self._environment = {
            **inherited,
            **secret,
            'RESTIC_REPOSITORY': f's3:{server.endpoint}{urlsplit(secret["RESTIC_REPOSITORY"].removeprefix("s3:")).path}',
            'AWS_ACCESS_KEY_ID': server.key.id,
            'AWS_SECRET_ACCESS_KEY': server.key.secret,
            'NO_PROXY': s3_server.HOST,
            'no_proxy': s3_server.HOST,
        }
        self.lose_cache()

    def lose_cache(self) -> None:
        self._caches += 1
        self._environment['RESTIC_CACHE_DIR'] = str(self._root / f'cache-{self._caches}')

    def __call__(self, *arguments: str) -> None:
        done: subprocess.CompletedProcess[str] = process_sessions.run(
            ['restic', *arguments], env=self._environment, cwd=self.data, text=True, timeout=RUN_TIMEOUT
        )
        assert done.returncode == 0, done.stdout + done.stderr

    def write(self, directory: str) -> list[Path]:
        """A batch of files that no compression makes smaller."""
        (self.data / directory).mkdir()
        written = [self.data / directory / f'{number}.jpg' for number in range(BATCH)]
        for path in written:
            _ = path.write_bytes(os.urandom(5 * MIB))
        return written


def objects() -> dict[str, FakeKey]:
    """The current objects of the repository, by their path in it; a deleted one is none."""
    held = cast('dict[str, object]', s3_backends[DEFAULT_ACCOUNT_ID]['aws'].buckets[conventions.BUCKET_ARCHIVE].keys)
    return {
        name.removeprefix(f'{REPOSITORY}/'): it
        for name, it in held.items()
        if name.startswith(f'{REPOSITORY}/') and isinstance(it, FakeKey)
    }


def midnight(declared: Recorder) -> None:
    """The moves between classes that the bucket is declared with, made: a filter's bounds leave their own value out."""
    (lifecycle,) = declared.of_type(LIFECYCLE)
    for rule in lifecycle.inputs['rules']:
        for move in rule.get('transitions', []):
            bounds = rule['filter']['and']
            for name, it in objects().items():
                if (
                    it.storage_class == 'STANDARD'
                    and f'{REPOSITORY}/{name}'.startswith(bounds['prefix'])
                    and bounds['objectSizeGreaterThan'] < it.size < bounds.get('objectSizeLessThan', float('inf'))
                ):
                    it.set_storage_class(move['storageClass'])


def archived() -> set[str]:
    return {name for name, it in objects().items() if it.storage_class == 'DEEP_ARCHIVE'}


@pytest.fixture(name='restic')
def restic_fixture(declared: Recorder, server: s3_server.S3Server, tmp_path: Path) -> Restic:
    restic = Restic(secret_of(declared), server, tmp_path)
    restic('init')
    return restic


def test_a_backup_reads_nothing_that_the_bucket_archived(declared: Recorder, restic: Restic) -> None:
    """The full packs are archived and everything a later backup reads is not, whatever was renamed and with no cache."""
    _ = restic.write('2026')
    restic('backup', '.')
    midnight(declared)

    packs = {name for name in objects() if name.startswith('data/')}
    assert archived()
    assert archived() < packs
    assert {it.storage_class for name, it in objects().items() if name not in packs} == {'STANDARD'}

    before = archived()
    _ = (restic.data / '2026').rename(restic.data / '2025')
    restic.lose_cache()
    restic('backup', '.')
    restic('forget', '--keep-last', '1')
    midnight(declared)
    assert archived() == before


def test_the_cleaning_drops_the_packs_nothing_uses_and_reads_no_archived_one(
    declared: Recorder, restic: Restic
) -> None:
    """A pack that a wanted file shares stays as it is, with more of the repository unused than restic by itself leaves so."""
    halved = restic.write('halved')
    restic('backup', '.')
    midnight(declared)
    shared = archived()
    emptied = restic.write('emptied')
    restic('backup', '.')
    midnight(declared)
    alone = archived() - shared
    assert shared
    assert alone

    for path in (*halved[::2], *emptied):
        path.unlink()
    restic('backup', '.')
    restic('forget', '--keep-last', '1')
    (container,) = the_one(declared, CRONJOB)['spec']['jobTemplate']['spec']['template']['spec']['containers']
    binary, *arguments = container['command']
    assert binary == 'restic'
    restic(*arguments)

    assert archived() == shared


def test_the_cleaning_runs_hours_from_every_copy(declared: Recorder) -> None:
    """It holds the repository alone, and a copy that meets it fails, so a class whose hour moves near it moves it too."""
    job = the_one(declared, CRONJOB)['spec']
    starts = int(job['schedule'].split()[1])
    lasts = job['jobTemplate']['spec']['activeDeadlineSeconds'] / 3600
    for retention in conventions.RETENTION_CLASSES:
        copies = int(retention.schedule.split()[1])
        assert (copies - starts) % 24 >= lasts + 6, retention.name
        assert (starts - copies) % 24 >= 6, retention.name


def test_the_movers_are_let_out_to_the_host_restic_dials_for_the_bucket(declared: Recorder, tmp_path: Path) -> None:
    """The name is restic's to make of the repository's address, so it is asked for it: a proxy is told the host first."""
    pinned_tools.require('restic')
    with socket.create_server((s3_server.HOST, 0)) as proxy:
        proxy.settimeout(RUN_TIMEOUT)
        address = f'http://{s3_server.HOST}:{proxy.getsockname()[1]}'
        environment = {
            **{it: value for it, value in os.environ.items() if not it.startswith(('RESTIC_', 'AWS_'))},
            **secret_of(declared),
            'AWS_ACCESS_KEY_ID': 'AKIAEXAMPLE',
            'AWS_SECRET_ACCESS_KEY': 'a-secret',
            'RESTIC_CACHE_DIR': str(tmp_path),
            **dict.fromkeys(('HTTPS_PROXY', 'https_proxy'), address),
            **dict.fromkeys(('NO_PROXY', 'no_proxy'), ''),
        }
        with process_sessions.started(['restic', 'snapshots'], env=environment, stdout=DEVNULL, stderr=DEVNULL):
            connection, _ = proxy.accept()
            with connection:
                dialed = connection.recv(4096).decode().split()[1]

    *_, bucket_rule = the_one(declared, POLICY, namespace=NAMESPACE)['spec']['egress']
    ((name,), (port,)) = (bucket_rule['toFQDNs'], bucket_rule['toPorts'][0]['ports'])
    assert dialed == f'{name["matchName"]}:{port["port"]}'


# -- refusals ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('namespace', 'read_only', 'restore_as_of', 'refusal'),
    [
        # The controller would open the key nowhere else, and say so only in the cluster.
        ('elsewhere', True, None, 'elsewhere'),
        (NAMESPACE, False, None, 'read-only claim'),
        (NAMESPACE, True, storage.AsOf(dt.datetime(2026, 12, 1, tzinfo=dt.UTC)), 'restores nothing'),
    ],
    ids=['another-namespace', 'writable', 'restored-by-being-made'],
)
async def test_a_backup_that_could_not_be_what_it_says_is_refused(
    namespace: str, read_only: bool, restore_as_of: storage.AsOf | None, refusal: str
) -> None:
    _ = await run_with(Drawing(), stack='apps')
    with pytest.raises(ValueError, match=refusal):
        async with declaring():
            retention = storage.backed(conventions.PRECIOUS, WRITER_KEY, restore_as_of)
            _ = storage.nas_claim('p', 'p', 'P', namespace=namespace, read_only=read_only, retention=retention)
