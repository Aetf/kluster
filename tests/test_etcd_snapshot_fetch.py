"""`etcd-snapshot fetch` against a local S3 server, `s3_server`'s, on real snapshots.

The bucket is a versioned bucket of the server, named as the backup bucket is,
which the pinned `rclone` reaches over S3 with the remote `kluster.lib.bucket`
configures: only the endpoint, the server's, and the key, one it holds,
differ from what a run against B2 hands it. A snapshot the bucket hides is
an upload under a delete marker, as B2's lifecycle rule leaves one over S3.

Each snapshot is real: the pinned `etcd`, started on the loopback, written a
few keys and saved with `etcdctl snapshot save`, which ends the file in
etcd's sha256 trailer as a member's snapshot stream does. Its revision is
read off the member before the save, apart from anything the command reads.
It is encrypted by the pinned `age` to an identity the case draws, and named
as `talos-backup` names its objects. `fetch` checks and reads it with the
pinned `etcdutl`.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import socket
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pinned_tools
import process_sessions
import pytest
import s3_server
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.iam.models import iam_backends
from moto.s3.models import s3_backends
from talos_images import default_images

from kluster import conventions
from kluster.lib import bucket
from kluster.scripts.credentials import age, b2
from kluster.scripts.etcd_snapshot import cli, fetch

ROOT = Path(__file__).parent.parent

#: The bound on each command a fixture runs, every one local: a stop-loss.
COMMAND_TIMEOUT = 15
#: How long the fixture's etcd may take to answer healthy: a stop-loss.
START_TIMEOUT = 20.0

#: Three names of `talos-backup`'s form, in order: an hour apart, then half an
#: hour.
OLDER = 'etcd/kluster-2026-11-17T05:00:00Z.snap.age'
MIDDLE = 'etcd/kluster-2026-11-17T05:30:00Z.snap.age'
NEWER = 'etcd/kluster-2026-11-17T06:00:00Z.snap.age'


class Bucket:
    """The backup bucket in the local server: what a case puts in it and hides, and the key the server holds."""

    def __init__(self, server: s3_server.S3Server) -> None:
        self.server = server
        self.key = b2.AppKey(key_id=server.key.id, key=server.key.secret)
        server.bucket(conventions.BUCKET_BACKUP)

    def put(self, name: str, body: bytes) -> None:
        self.server.put(conventions.BUCKET_BACKUP, name, body)

    def hide(self, name: str) -> None:
        """A delete marker over `name`, so its upload is a version that is no longer current."""
        _ = s3_backends[DEFAULT_ACCOUNT_ID]['aws'].delete_object(conventions.BUCKET_BACKUP, name)

    def uploaded(self, name: str) -> str:
        """When the server took the current version of `name`, in UTC, to the second."""
        taken = s3_backends[DEFAULT_ACCOUNT_ID]['aws'].get_object(conventions.BUCKET_BACKUP, name)
        assert taken is not None
        return f'{taken.last_modified:%Y-%m-%dT%H:%M:%SZ}'

    def environment(self) -> dict[str, str]:
        """rclone's environment for the fetch, as the command builds it, with the server's key."""
        return fetch.rclone_environment(self.key)


@pytest.fixture(name='bucket')
def bucket_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[Bucket]:
    # The loopback is reached directly, whatever proxy the environment names.
    monkeypatch.setenv('no_proxy', s3_server.HOST)
    monkeypatch.setenv('NO_PROXY', s3_server.HOST)
    with s3_server.serving() as server:
        declared = bucket.remote

        def remote(account: conventions.B2Account) -> dict[str, str]:
            """The remote on `account`, its endpoint the server's."""
            return {
                name: server.endpoint if value == account.s3_endpoint else value
                for name, value in declared(account).items()
            }

        monkeypatch.setattr(bucket, 'remote', remote)
        yield Bucket(server)


def _free_ports(count: int) -> list[int]:
    """Ports nothing on the host's loopback holds, each asked of the kernel."""
    held: list[socket.socket] = []
    try:
        for _ in range(count):
            bound = socket.socket()
            bound.bind(('127.0.0.1', 0))
            held.append(bound)
        return [it.getsockname()[1] for it in held]
    finally:
        for it in held:
            it.close()


@dataclass(frozen=True)
class Snapshot:
    """A snapshot file, and the revision its member read when it was saved."""

    path: Path
    revision: int


def _revision(etcdctl: list[str]) -> int:
    """The member's current revision, off the header of a read."""
    read = process_sessions.run([*etcdctl, 'get', 'x', '-w', 'json'], text=True, timeout=COMMAND_TIMEOUT, check=True)
    return int(json.loads(read.stdout)['header']['revision'])


def _wait_healthy(etcdctl: list[str]) -> None:
    """Until the fixture's etcd answers healthy, with a stop-loss bound."""
    bound = time.monotonic() + START_TIMEOUT
    while process_sessions.run([*etcdctl, 'endpoint', 'health'], timeout=COMMAND_TIMEOUT).returncode != 0:
        assert time.monotonic() < bound, 'the fixture etcd did not answer healthy'
        time.sleep(0.1)


@pytest.fixture(scope='module', name='snapshots')
def snapshots_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Snapshot]:
    """`older` and `newer`, two snapshots of one member, the second after more writes."""
    pinned_tools.require('etcd', 'etcdctl', fetch.ETCDUTL)
    into = tmp_path_factory.mktemp('etcd')
    client, peer = (f'http://127.0.0.1:{port}' for port in _free_ports(2))
    etcdctl = ['etcdctl', '--endpoints', client]
    saved: dict[str, Snapshot] = {}
    with process_sessions.started(
        [
            'etcd',
            '--name=fixture',
            f'--data-dir={into / "data"}',
            f'--listen-client-urls={client}',
            f'--advertise-client-urls={client}',
            f'--listen-peer-urls={peer}',
            f'--initial-advertise-peer-urls={peer}',
            f'--initial-cluster=fixture={peer}',
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ):
        _wait_healthy(etcdctl)
        for label, keys in (('older', 2), ('newer', 5)):
            for index in range(keys):
                _ = process_sessions.run(
                    [*etcdctl, 'put', f'/registry/{label}/{index}', 'a value'], timeout=COMMAND_TIMEOUT, check=True
                )
            revision = _revision(etcdctl)
            path = into / f'{label}.db'
            _ = process_sessions.run([*etcdctl, 'snapshot', 'save', str(path)], timeout=COMMAND_TIMEOUT, check=True)
            saved[label] = Snapshot(path, revision)
    shutil.rmtree(into / 'data')
    return saved


@pytest.fixture(scope='module', name='identity')
def identity_fixture() -> age.Identity:
    pinned_tools.require(*pinned_tools.AGE)
    return age.generate()


def _sealed(snapshot: bytes, identity: age.Identity, into: Path) -> bytes:
    """`snapshot` encrypted by the pinned `age` to `identity`, as `talos-backup` encrypts one."""
    work = Path(tempfile.mkdtemp(dir=into))
    plain, sealed = work / 'plain.db', work / 'sealed.age'
    _ = plain.write_bytes(snapshot)
    _ = process_sessions.run(
        [age.BINARY, '--encrypt', '--recipient', identity.public, '--output', str(sealed), str(plain)],
        timeout=COMMAND_TIMEOUT,
        check=True,
    )
    return sealed.read_bytes()


def _fetched(bucket: Bucket, identity: age.Identity, into: Path, start: str = fetch.PREFIX) -> fetch.Fetched:
    return fetch.fetch(
        bucket.environment(), start=start, destination=into / 'out.snapshot', identities=[identity.secret]
    )


def test_it_fetches_the_newest_snapshot_and_reads_its_revision(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    for name, label in ((OLDER, 'older'), (MIDDLE, 'older'), (NEWER, 'newer')):
        bucket.put(name, _sealed(snapshots[label].path.read_bytes(), identity, tmp_path))
    got = _fetched(bucket, identity, tmp_path)
    assert (got.stored.name, got.stored.hidden) == (NEWER, False)
    assert got.status.revision == snapshots['newer'].revision
    assert got.path.read_bytes() == snapshots['newer'].path.read_bytes()
    assert got.path.stat().st_mode & 0o777 == 0o600


def test_the_newest_is_taken_from_names_of_the_snapshot_jobs_form_alone(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    bucket.put(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path))
    bucket.put('etcd/stray.snap.age', _sealed(snapshots['older'].path.read_bytes(), identity, tmp_path))
    assert _fetched(bucket, identity, tmp_path).stored.name == NEWER


def test_a_prefix_holding_no_snapshot_is_refused_naming_what_it_holds(
    bucket: Bucket, identity: age.Identity, tmp_path: Path
) -> None:
    bucket.put('etcd/stray.snap.age', b'not a snapshot')
    with pytest.raises(fetch.SnapshotRefused) as refused:
        _ = _fetched(bucket, identity, tmp_path)
    assert 'etcd/stray.snap.age' in str(refused.value)
    assert sorted(path.name for path in tmp_path.iterdir()) == []


def test_a_hidden_snapshot_is_reached_through_the_listing_of_its_versions(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    for name, label in ((OLDER, 'older'), (NEWER, 'newer')):
        bucket.put(name, _sealed(snapshots[label].path.read_bytes(), identity, tmp_path))
        bucket.hide(name)
    got = _fetched(bucket, identity, tmp_path)
    assert (got.stored.name, got.stored.hidden) == (NEWER, True)
    assert got.status.revision == snapshots['newer'].revision
    assert got.path.read_bytes() == snapshots['newer'].path.read_bytes()


def test_a_snapshot_named_by_its_hour_that_is_hidden_is_reached_through_its_versions(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    bucket.put(OLDER, _sealed(snapshots['older'].path.read_bytes(), identity, tmp_path))
    bucket.hide(OLDER)
    bucket.put(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path))
    got = _fetched(bucket, identity, tmp_path, start=OLDER.removesuffix(':00:00Z.snap.age'))
    assert (got.stored.name, got.stored.hidden) == (OLDER, True)
    assert got.status.revision == snapshots['older'].revision


def test_a_version_the_bucket_no_longer_holds_is_refused_naming_it_and_writes_no_file(
    bucket: Bucket, tmp_path: Path
) -> None:
    # A hidden version the bucket's lifecycle rule removed after the listing
    # named it: rclone takes the name for a directory and reads nothing.
    gone = fetch.Stored(
        name=NEWER,
        listed='kluster-2026-11-17T06:00:00Z.snap-v2026-12-01-060005-000.age',
        hidden=True,
        uploaded=dt.datetime(2026, 12, 1, 6, 0, 5, tzinfo=dt.UTC),
    )
    destination = tmp_path / 'snapshot.age'
    with pytest.raises(fetch.SnapshotRefused) as refused:
        fetch.download(bucket.environment(), gone, destination)
    assert NEWER in str(refused.value)
    assert not destination.exists()


def _listing_refused(server: s3_server.S3Server) -> b2.AppKey:
    """A key the server holds that may read objects and not list them."""
    iam = iam_backends[DEFAULT_ACCOUNT_ID]['global']
    user = 'kluster-test-reader'
    _ = iam.create_user(s3_server.REGION, user)
    policy = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': 's3:GetObject', 'Resource': '*'}]}
    iam.put_user_policy(user, 'read', json.dumps(policy))
    minted = iam.create_access_key(user)
    return b2.AppKey(key_id=minted.access_key_id, key=minted.secret_access_key)


@pytest.mark.parametrize('refused', ['a key the server does not hold', 'a wrong secret', 'a key refused the listing'])
def test_a_key_b2_refuses_is_refused_naming_its_scope_and_neither_half(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path, refused: str
) -> None:
    """S3's own refusals of a key, `InvalidAccessKeyId`, `SignatureDoesNotMatch` and `AccessDenied`, each a 403."""
    bucket.put(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path))
    if refused == 'a key the server does not hold':
        bucket.key = b2.AppKey(key_id='AKIAKLUSTERTESTRETIRED', key=bucket.key.key)
    elif refused == 'a wrong secret':
        bucket.key = b2.AppKey(key_id=bucket.key.key_id, key='a-key-b2-no-longer-holds')
    else:
        bucket.key = _listing_refused(bucket.server)
    with pytest.raises(fetch.SnapshotRefused) as caught:
        _ = _fetched(bucket, identity, tmp_path)
    assert fetch.READER_SCOPE in str(caught.value)
    assert bucket.key.key not in str(caught.value)
    assert bucket.key.key_id not in str(caught.value)
    assert not (tmp_path / 'out.snapshot').exists()


def test_a_snapshot_whose_hash_does_not_match_is_refused_and_leaves_no_file(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    # The flipped byte is in the sha256 trailer, so the database itself is
    # whole and only the hash says the file is not what was saved.
    data = bytearray(snapshots['newer'].path.read_bytes())
    data[-1] ^= 0xFF
    bucket.put(NEWER, _sealed(bytes(data), identity, tmp_path))
    with pytest.raises(fetch.SnapshotRefused, match='hash'):
        _ = _fetched(bucket, identity, tmp_path)
    assert not (tmp_path / 'out.snapshot').exists()


@pytest.mark.parametrize(('marker', 'directory'), [('.jj', True), ('.git', False)])
def test_a_destination_in_a_working_copy_is_refused_before_anything_is_fetched(
    bucket: Bucket, identity: age.Identity, tmp_path: Path, marker: str, directory: bool
) -> None:
    checkout = tmp_path / 'checkout'
    (checkout / 'nested').mkdir(parents=True)
    if directory:
        (checkout / marker).mkdir()
    else:
        _ = (checkout / marker).write_text('gitdir: /elsewhere\n')
    with pytest.raises(fetch.SnapshotRefused, match='working copy'):
        _ = fetch.fetch(
            bucket.environment(), destination=checkout / 'nested' / 'out.snapshot', identities=[identity.secret]
        )
    assert sorted(path.name for path in (checkout / 'nested').iterdir()) == []


class _Physical:
    """`physical` as `fetch` reads it: its name, and outputs holding the reader key under its scope."""

    name = 'physical'

    def __init__(self, key: b2.AppKey) -> None:
        self.key = key

    def outputs(self) -> dict[str, Any]:
        return {fetch.BACKUP_KEYS: {fetch.READER_SCOPE: {'id': self.key.key_id, 'secret': self.key.key}}}


def test_the_command_prints_the_object_when_it_was_uploaded_and_the_snapshots_revision(
    bucket: Bucket,
    snapshots: dict[str, Snapshot],
    identity: age.Identity,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bucket.put(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path))
    identities = tmp_path / 'identity.txt'
    _ = identities.write_text(f'# drawn for this case\n{identity.secret}\n')

    def physical(_bundle: Path) -> _Physical:
        return _Physical(bucket.key)

    monkeypatch.setattr(cli, 'physical', physical)
    output = tmp_path / 'recover.snapshot'
    assert cli.main(['fetch', '--identity-file', str(identities), '--output', str(output)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == f'fetched {NEWER}, uploaded {bucket.uploaded(NEWER)}, to {output}'
    assert f'revision {snapshots["newer"].revision},' in printed[1]
    assert printed[1].startswith('snapshot info: hash ')


def test_etcdutls_minor_is_no_earlier_than_the_etcd_the_pinned_talos_release_runs() -> None:
    def minor(version: str) -> tuple[int, int]:
        major, minor_, *_ = version.removeprefix('v').split('.')
        return int(major), int(minor_)

    pinned = str(tomllib.loads((ROOT / 'mise.toml').read_text())['tools']['etcd'])
    cluster = default_images()['etcd'].tag
    assert minor(pinned) >= minor(cluster), f'the pinned Talos release runs etcd {cluster}, and mise pins {pinned}'
