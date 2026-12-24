"""`etcd-snapshot fetch` against a local S3 server, `s3_server`'s, on real snapshots.

The bucket is a versioned bucket of the server, named as the backup bucket is,
which the pinned `rclone` reaches over S3 with the remote `kluster.lib.bucket`
configures: only the endpoint, the server's, and the key, one it holds,
differ from what a run against B2 hands it. A snapshot the bucket hides is
an upload under a delete marker, as B2's lifecycle rule leaves one over S3.

Each snapshot is real: the pinned `etcd`, started on the loopback by
`fixture_etcd`, written a few keys and saved with `etcdctl snapshot save`,
which ends the file in etcd's sha256 trailer as a member's snapshot stream
does. Its revision is read off the member before the save, apart from
anything the command reads. So it is a snapshot of the release `mise.toml`
pins, which can be a minor ahead of the cluster's: these cases show the
command at work on that release's snapshots, and not on one the cluster's etcd
wrote.
It is encrypted by the pinned `age` to an identity the case draws, and named
as `talos-backup` names its objects. `fetch` checks and reads it with the
pinned `etcdutl`. The cases of `fixture_etcd` itself are here too: one runs
the pinned `etcd`.
"""

from __future__ import annotations

import datetime as dt
import errno
import json
import math
import os
import socket
import struct
import tempfile
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fixture_etcd
import pinned_tools
import process_sessions
import pytest
import s3_server
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.iam.models import iam_backends
from moto.s3.models import s3_backends
from talos_images import default_images

from kluster import conventions
from kluster.lib import Refused, bucket
from kluster.scripts.backup_bucket import rclone
from kluster.scripts.credentials import age, b2
from kluster.scripts.etcd_snapshot import cli, fetch

ROOT = Path(__file__).parent.parent

#: The bound on each command a fixture runs, every one local: a stop-loss.
COMMAND_TIMEOUT = 15

#: The socket option that narrows the ports one socket is handed to a range,
#: its low port in the low half and its high port in the high one
#: (`linux/in.h`), which `socket` has no name for. Linux has it from 6.3, and
#: an older kernel refuses it with `ENOPROTOOPT`.
IP_LOCAL_PORT_RANGE = 51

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
        return rclone.environment(self.key)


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


@dataclass(frozen=True)
class Snapshot:
    """A snapshot file, and the revision its member read when it was saved."""

    path: Path
    revision: int


def _revision(member: fixture_etcd.Member) -> int:
    """The member's current revision, off the header of a read."""
    return int(json.loads(member.ctl('get', 'x', '-w', 'json').stdout)['header']['revision'])


@pytest.fixture(scope='module', name='snapshots')
def snapshots_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Snapshot]:
    """`older` and `newer`, two snapshots of one member, the second after more writes."""
    pinned_tools.require('etcd', 'etcdctl', fetch.ETCDUTL)
    into = tmp_path_factory.mktemp('etcd')
    saved: dict[str, Snapshot] = {}
    with fixture_etcd.serving(into) as member:
        for label, keys in (('older', 2), ('newer', 5)):
            for index in range(keys):
                _ = member.ctl('put', f'/registry/{label}/{index}', 'a value')
            revision = _revision(member)
            path = into / f'{label}.db'
            _ = member.ctl('snapshot', 'save', str(path))
            saved[label] = Snapshot(path, revision)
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
    with pytest.raises(Refused) as refused:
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
    with pytest.raises(Refused) as refused:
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
    with pytest.raises(Refused) as caught:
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
    with pytest.raises(Refused, match='hash'):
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
    with pytest.raises(Refused, match='working copy'):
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
        return {rclone.BACKUP_KEYS: {fetch.READER_SCOPE: {'id': self.key.key_id, 'secret': self.key.key}}}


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


def _handed(port: int) -> socket.socket:
    """A socket the kernel can hand no port but `port`, by a bind of port 0 or a `connect()`.

    Fails the calling case, naming the kernel, where it has no such option.
    """
    narrowed = socket.socket()
    narrowed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        narrowed.setsockopt(socket.IPPROTO_IP, IP_LOCAL_PORT_RANGE, struct.pack('=I', port << 16 | port))
    except OSError as refused:
        narrowed.close()
        if refused.errno != errno.ENOPROTOOPT:
            raise
        pytest.fail(
            f'Linux {os.uname().release} has no IP_LOCAL_PORT_RANGE, which this case needs and which came in 6.3'
        )
    return narrowed


def test_a_held_port_is_handed_to_no_bind_of_port_0_and_to_no_connection() -> None:
    """So no other worker's server or client can take a port between the pick and the bind of the `etcd` it is for."""
    with fixture_etcd.held_ports(1) as (port,), socket.create_server((fixture_etcd.HOST, 0)) as listening:
        with _handed(port) as server, pytest.raises(OSError) as bound:
            server.bind((fixture_etcd.HOST, 0))
        with _handed(port) as client, pytest.raises(OSError) as connected:
            client.connect(listening.getsockname())
    assert (bound.value.errno, connected.value.errno) == (errno.EADDRINUSE, errno.EADDRNOTAVAIL)


def test_a_fixture_etcd_that_ends_before_it_answers_fails_with_what_it_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no bound left to end the wait, only the end of `etcd` can, so a wait that missed it hangs to the case bound."""
    pinned_tools.require('etcd')
    monkeypatch.setattr(fixture_etcd, 'START_TIMEOUT', math.inf)
    # A file where the member's data directory goes, which `etcd` exits on.
    _ = (tmp_path / 'data').write_text('')
    with pytest.raises(AssertionError) as failed, fixture_etcd.serving(tmp_path):
        pytest.fail('a member with no data directory answered healthy')
    assert 'not a directory' in str(failed.value)


def test_etcdutls_minor_is_no_earlier_than_the_etcd_the_pinned_talos_release_runs() -> None:
    def minor(version: str) -> tuple[int, int]:
        major, minor_, *_ = version.removeprefix('v').split('.')
        return int(major), int(minor_)

    pinned = str(tomllib.loads((ROOT / 'mise.toml').read_text())['tools']['etcd'])
    cluster = default_images()['etcd'].tag
    assert minor(pinned) >= minor(cluster), f'the pinned Talos release runs etcd {cluster}, and mise pins {pinned}'
