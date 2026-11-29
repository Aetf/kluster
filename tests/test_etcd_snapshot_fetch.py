"""`etcd-snapshot fetch` against a stand-in for the backup bucket on the loopback, on real snapshots.

The bucket is a stand-in for B2's native API on the host's loopback, answering
the calls the snapshots' read-only key makes as B2 documents them: the
authorization at its fixed host, in the v4 form B2's own example answer has
(`fake_b2_shell.AUTHORIZATION_V4`); the listing of the current files, which
leaves out a name whose newest version is a `hide` marker; the listing of
every version, by name and newest first within one; and a download by a
version's id. It pages both listings two files at a time, so a caller that
reads one page reads part of the prefix.

Each snapshot is real: the pinned `etcd`, started on the loopback, written a
few keys and saved with `etcdctl snapshot save`, which ends the file in
etcd's sha256 trailer as a member's snapshot stream does. Its revision is
read off the member before the save, apart from anything the command reads.
It is encrypted by the pinned `age` to an identity the case draws, and named
as `talos-backup` names its objects. `fetch` checks and reads it with the
pinned `etcdutl`.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, override

import pinned_tools
import process_sessions
import pytest
from fake_b2_shell import BUCKET, FAKE_KEY, authorization
from talos_images import default_images

from kluster.scripts.credentials import age, b2
from kluster.scripts.etcd_snapshot import cli, fetch

ROOT = Path(__file__).parent.parent

#: The bound on each command a fixture runs, every one local: a stop-loss.
COMMAND_TIMEOUT = 15
#: How long the fixture's etcd may take to answer healthy: a stop-loss.
START_TIMEOUT = 20.0

#: How many files the stand-in answers a listing page with.
PAGE = 2

#: The token the stand-in hands out, which every call after the authorization carries.
TOKEN = 'stand-in-token'

#: Three names of `talos-backup`'s form, in order: an hour apart, then half an
#: hour.
OLDER = 'etcd/kluster-2026-11-17T05:00:00Z.snap.age'
MIDDLE = 'etcd/kluster-2026-11-17T05:30:00Z.snap.age'
NEWER = 'etcd/kluster-2026-11-17T06:00:00Z.snap.age'
#: When the stand-in took each upload, five seconds after its stamp, and in
#: milliseconds, as B2's `uploadTimestamp` is.
OLDER_UPLOADED = dt.datetime(2026, 11, 17, 5, 0, 5, tzinfo=dt.UTC)
NEWER_UPLOADED = dt.datetime(2026, 11, 17, 6, 0, 5, tzinfo=dt.UTC)
OLDER_MS = int(OLDER_UPLOADED.timestamp() * 1000)
NEWER_MS = int(NEWER_UPLOADED.timestamp() * 1000)
#: How long after its upload the bucket hides a snapshot, in milliseconds.
HIDDEN_AFTER_MS = 14 * 86_400_000


@dataclass
class Version:
    """One version of one file in the stand-in: an upload with its bytes, or a hide marker."""

    file_id: str
    name: str
    action: str
    uploaded_ms: int
    body: bytes = b''

    def listed(self) -> dict[str, Any]:
        return {
            'fileId': self.file_id,
            'fileName': self.name,
            'action': self.action,
            'uploadTimestamp': self.uploaded_ms,
            'contentLength': len(self.body),
        }


@dataclass
class Bucket:
    """The stand-in's one bucket: every version of every file, and the calls it took by path."""

    versions: list[Version] = field(default_factory=list)
    seen: Counter[str] = field(default_factory=Counter)
    address: str = ''

    def upload(self, name: str, body: bytes, uploaded_ms: int) -> None:
        self.versions.append(Version(f'id-{len(self.versions)}', name, 'upload', uploaded_ms, body))

    def hide(self, name: str, uploaded_ms: int) -> None:
        self.versions.append(Version(f'id-{len(self.versions)}', name, 'hide', uploaded_ms))

    def ordered(self) -> list[Version]:
        """Every version, by name and newest first within a name, as `b2_list_file_versions` lists them."""
        return sorted(self.versions, key=lambda it: (it.name, -it.uploaded_ms))

    def current(self) -> list[Version]:
        """Each name's newest version where it is an upload, by name, as `b2_list_file_names` lists them."""
        newest: dict[str, Version] = {}
        for version in self.ordered():
            _ = newest.setdefault(version.name, version)
        return [it for it in newest.values() if it.action == 'upload']


def _page(listed: list[Version], body: dict[str, Any], *, by_version: bool) -> dict[str, Any]:
    """One page of a listing: the entries from the start the body names, at most `PAGE` of them."""
    prefix = str(body.get('prefix', ''))
    entries = [it for it in listed if it.name.startswith(prefix)]
    start_name, start_id = body.get('startFileName'), body.get('startFileId')
    if start_name is not None:
        at = next(
            (
                index
                for index, it in enumerate(entries)
                if it.name > start_name or (it.name == start_name and (start_id is None or it.file_id == start_id))
            ),
            len(entries),
        )
        entries = entries[at:]
    size = min(PAGE, int(body['maxFileCount']))
    shown, rest = entries[:size], entries[size:]
    answer: dict[str, Any] = {'files': [it.listed() for it in shown], 'nextFileName': rest[0].name if rest else None}
    if by_version:
        answer['nextFileId'] = rest[0].file_id if rest else None
    return answer


def _handler(bucket: Bucket) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def _send(self, status: int, body: bytes, content_type: str = 'application/json') -> None:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        def _refuse(self, status: int, code: str) -> None:
            self._send(status, json.dumps({'status': status, 'code': code, 'message': code}).encode())

        def do_GET(self) -> None:
            bucket.seen[self.path] += 1
            expected = 'Basic ' + base64.b64encode(':'.join(FAKE_KEY).encode()).decode()
            if self.path != '/b2api/v4/b2_authorize_account':
                self._refuse(404, 'not_found')
                return
            if self.headers.get('Authorization') != expected:
                self._refuse(401, 'unauthorized')
                return
            answer = authorization([BUCKET])
            answer['authorizationToken'] = TOKEN
            answer['apiInfo']['storageApi'] |= {'apiUrl': bucket.address, 'downloadUrl': bucket.address}
            self._send(200, json.dumps(answer).encode())

        def do_POST(self) -> None:
            bucket.seen[self.path] += 1
            body: dict[str, Any] = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            if self.headers.get('Authorization') != TOKEN:
                self._refuse(401, 'bad_auth_token')
                return
            match self.path:
                case '/b2api/v4/b2_list_file_names' if body.get('bucketId') == BUCKET['id']:
                    self._send(200, json.dumps(_page(bucket.current(), body, by_version=False)).encode())
                case '/b2api/v4/b2_list_file_versions' if body.get('bucketId') == BUCKET['id']:
                    self._send(200, json.dumps(_page(bucket.ordered(), body, by_version=True)).encode())
                case '/b2api/v4/b2_download_file_by_id':
                    found = [it for it in bucket.versions if it.file_id == body.get('fileId') and it.action == 'upload']
                    if found:
                        self._send(200, found[0].body, 'application/octet-stream')
                    else:
                        self._refuse(404, 'not_found')
                case _:
                    self._refuse(400, 'bad_request')

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


@pytest.fixture(name='bucket')
def bucket_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[Bucket]:
    # The loopback is reached directly, whatever proxy the environment names.
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    bucket = Bucket()
    server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(bucket))
    host, port = server.server_address[:2]
    bucket.address = f'http://{host!s}:{port}'
    monkeypatch.setattr(b2, 'AUTHORIZE_HOST', bucket.address)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        yield bucket
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=5)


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
    session = b2.BucketSession.authorize(b2.AppKey(*FAKE_KEY))
    return fetch.fetch(session, start=start, destination=into / 'out.snapshot', identities=[identity.secret])


def test_it_fetches_the_newest_snapshot_and_reads_its_revision(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    # Three current files, so the newest is on the listing's second page.
    for name, label, uploaded in (
        (OLDER, 'older', OLDER_MS),
        (MIDDLE, 'older', OLDER_MS + 1_800_000),
        (NEWER, 'newer', NEWER_MS),
    ):
        bucket.upload(name, _sealed(snapshots[label].path.read_bytes(), identity, tmp_path), uploaded)
    got = _fetched(bucket, identity, tmp_path)
    assert (got.stored.name, got.hidden) == (NEWER, False)
    assert got.status.revision == snapshots['newer'].revision
    assert got.path.read_bytes() == snapshots['newer'].path.read_bytes()
    assert got.path.stat().st_mode & 0o777 == 0o600


def test_the_newest_is_taken_from_names_of_the_snapshot_jobs_form_alone(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    bucket.upload(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path), NEWER_MS)
    bucket.upload('etcd/stray.snap.age', _sealed(snapshots['older'].path.read_bytes(), identity, tmp_path), NEWER_MS)
    assert _fetched(bucket, identity, tmp_path).stored.name == NEWER


def test_a_hidden_snapshot_is_reached_through_the_listing_of_its_versions(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    for name, label, uploaded in ((OLDER, 'older', OLDER_MS), (NEWER, 'newer', NEWER_MS)):
        bucket.upload(name, _sealed(snapshots[label].path.read_bytes(), identity, tmp_path), uploaded)
        bucket.hide(name, uploaded + HIDDEN_AFTER_MS)
    got = _fetched(bucket, identity, tmp_path)
    assert (got.stored.name, got.hidden) == (NEWER, True)
    assert got.status.revision == snapshots['newer'].revision
    assert bucket.seen['/b2api/v4/b2_list_file_versions'] > 0


def test_a_snapshot_named_by_its_hour_that_is_hidden_is_reached_through_its_versions(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    bucket.upload(OLDER, _sealed(snapshots['older'].path.read_bytes(), identity, tmp_path), OLDER_MS)
    bucket.hide(OLDER, OLDER_MS + HIDDEN_AFTER_MS)
    bucket.upload(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path), NEWER_MS)
    got = _fetched(bucket, identity, tmp_path, start=OLDER.removesuffix(':00:00Z.snap.age'))
    assert (got.stored.name, got.hidden) == (OLDER, True)
    assert got.status.revision == snapshots['older'].revision


def test_a_snapshot_whose_hash_does_not_match_is_refused_and_leaves_no_file(
    bucket: Bucket, snapshots: dict[str, Snapshot], identity: age.Identity, tmp_path: Path
) -> None:
    # The flipped byte is in the sha256 trailer, so the database itself is
    # whole and only the hash says the file is not what was saved.
    data = bytearray(snapshots['newer'].path.read_bytes())
    data[-1] ^= 0xFF
    bucket.upload(NEWER, _sealed(bytes(data), identity, tmp_path), NEWER_MS)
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
            b2.BucketSession.authorize(b2.AppKey(*FAKE_KEY)),
            destination=checkout / 'nested' / 'out.snapshot',
            identities=[identity.secret],
        )
    assert sorted(path.name for path in (checkout / 'nested').iterdir()) == []
    assert not any('list_file' in path for path in bucket.seen)


class _Physical:
    """`physical` as `fetch` reads it: its name, and outputs holding the reader key under its scope."""

    name = 'physical'

    def outputs(self) -> dict[str, Any]:
        return {fetch.BACKUP_KEYS: {fetch.READER_SCOPE: {'id': FAKE_KEY[0], 'secret': FAKE_KEY[1]}}}


def _physical(_bundle: Path) -> _Physical:
    return _Physical()


def test_the_command_prints_the_object_and_the_snapshots_revision(
    bucket: Bucket,
    snapshots: dict[str, Snapshot],
    identity: age.Identity,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bucket.upload(NEWER, _sealed(snapshots['newer'].path.read_bytes(), identity, tmp_path), NEWER_MS)
    identities = tmp_path / 'identity.txt'
    _ = identities.write_text(f'# drawn for this case\n{identity.secret}\n')
    monkeypatch.setattr(cli, 'physical', _physical)
    output = tmp_path / 'recover.snapshot'
    assert cli.main(['fetch', '--identity-file', str(identities), '--output', str(output)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith(f'fetched {NEWER}, uploaded {NEWER_UPLOADED:%Y-%m-%dT%H:%M:%SZ}, to {output}')
    assert f'revision {snapshots["newer"].revision},' in printed[1]
    assert printed[1].startswith('snapshot info: hash ')


def test_etcdutls_minor_is_no_earlier_than_the_etcd_the_pinned_talos_release_runs() -> None:
    def minor(version: str) -> tuple[int, int]:
        major, minor_, *_ = version.removeprefix('v').split('.')
        return int(major), int(minor_)

    pinned = str(tomllib.loads((ROOT / 'mise.toml').read_text())['tools']['etcd'])
    cluster = default_images()['etcd'].tag
    assert minor(pinned) >= minor(cluster), f'the pinned Talos release runs etcd {cluster}, and mise pins {pinned}'
