"""The backup bucket's shell client tries a failed call again, under the `curl` and the busybox of the image its scripts run in.

`components/backup/shell/b2.sh` hands every call but the upload to `curl`
with `--retry`, so what a retry does is `curl`'s: which errors it tries again,
whether it throws away what a failed try wrote, whether it says so before it
waits, and when it stops. An upload that fails is tried at a new address
instead, which `b2_put` reads from the status and the exit status `curl`
gives it. The cases therefore run the client's functions under the curl image's
own busybox (`image_busybox`) and its own `curl`, the binary and the libraries
it loads read out of the image by its digest and run through the image's
loader, against `Stand`, a stand-in for B2 on the host's loopback that answers
each path from a script of the case's, one step a request. The fake bucket the
stores' and the restore-verify's suites run against (`fake_b2_shell`) is a
`curl` of its own, which makes no retry, so it cannot hold one.

A retry's delay is the case's (`RETRY_DELAY`), a hundredth of a second rather
than `curl`'s doubling from one, so no case waits on a clock; the bounds on a
run are stop-losses, which nothing asserts on.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import tarfile
import threading
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import override

import image_busybox
import process_sessions
import pytest
from fake_b2_shell import BUCKET, FAKE_KEY, authorization

from kluster.components.backup.etcd import VERIFY_SHELL
from kluster.lib.versions import ImagePin

#: The pin of the image the bucket's scripts run in, curl's: the stores'
#: scripts run in it, and the restore-verify's image is built on it.
PIN = 'metrics-bucket'

#: What is read out of the image beside its busybox: `curl`, the loader it
#: names, and the directory of the libraries it loads.
CURL = '/usr/bin/curl'
LIBRARIES = '/usr/lib'

#: The bound on one run of the client, which makes a handful of calls on the
#: loopback: a stop-loss under the case bound, which nothing asserts on.
RUN_TIMEOUT = 30

#: The delay between tries the cases run under, in seconds.
DELAY = '0.01'

#: The paths the client calls: the authorization, at the address it is handed,
#: and a download by name, at the address the authorization answers.
AUTHORIZE = '/b2api/v4/b2_authorize_account'
UPLOAD_URL = '/b2api/v4/b2_get_upload_url'
RECORD = 'vm/monitoring/history.rows'
DOWNLOAD = f'/file/{BUCKET["name"]}/{RECORD}'
ROWS = b'1234567890'


@dataclass(frozen=True)
class Closed:
    """A request whose connection is closed before any answer: `curl`'s empty reply."""


@dataclass(frozen=True)
class Cut:
    """An answer of `body` cut off part way: its length announced in full, half of it sent, the connection closed."""

    body: bytes


@dataclass(frozen=True)
class Dropped:
    """A request whose connection is closed with its body unread, so that no final answer comes.

    A request that carries `Expect: 100-continue`, as `curl` sends a large
    body, has had the server's `100 Continue` before the step is read.
    """


@dataclass(frozen=True)
class Refused:
    """An answer of `status` with B2's error body, its `code` the error B2 names."""

    status: int
    code: str

    @property
    def body(self) -> bytes:
        return json.dumps({'status': self.status, 'code': self.code, 'message': self.code}).encode()


#: One step of a path's script: an answer of the bytes, or one of the failures.
Step = bytes | Closed | Cut | Dropped | Refused


@dataclass
class Stand:
    """B2's native API on the loopback: each path answered by the next of its steps, its last for every request after.

    `seen` counts the requests each path took, and `taken` holds, by path,
    the `Authorization` header and the body of each request answered with a
    2xx. A path with no steps is answered with a 404.
    """

    steps: dict[str, list[Step]]
    seen: Counter[str] = field(default_factory=Counter)
    taken: dict[str, list[tuple[str, bytes]]] = field(default_factory=dict)
    address: str = ''

    def step(self, path: str) -> Step | None:
        self.seen[path] += 1
        steps = self.steps.get(path)
        if not steps:
            return None
        return steps.pop(0) if len(steps) > 1 else steps[0]


def _handler(stand: Stand) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def _answer(self) -> None:
            # Every step but `Dropped` reads the request whole before it
            # answers, so a closed connection is the one the step closes, not
            # a reset of an unread body.
            step = stand.step(self.path)
            if isinstance(step, Dropped):
                self.close_connection = True
                return
            sent = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            if isinstance(step, Closed):
                self.close_connection = True
                return
            if step is None:
                self.send_error(404)
                return
            if isinstance(step, Refused):
                self.send_response(step.status)
                self.send_header('Content-Length', str(len(step.body)))
                self.end_headers()
                _ = self.wfile.write(step.body)
                return
            stand.taken.setdefault(self.path, []).append((self.headers.get('Authorization') or '', sent))
            body = step.body if isinstance(step, Cut) else step
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if isinstance(step, Cut):
                _ = self.wfile.write(body[: len(body) // 2])
                self.close_connection = True
            else:
                _ = self.wfile.write(body)

        def do_GET(self) -> None:
            self._answer()

        def do_POST(self) -> None:
            self._answer()

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


@pytest.fixture(name='stand')
def stand_fixture() -> Iterator[Stand]:
    stand = Stand(steps={})
    server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(stand))
    host, port = server.server_address[:2]
    stand.address = f'http://{host!s}:{port}'
    answer = authorization([BUCKET])
    answer['apiInfo']['storageApi'] |= {'apiUrl': stand.address, 'downloadUrl': stand.address}
    stand.steps[AUTHORIZE] = [json.dumps(answer).encode()]
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        yield stand
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=5)


def _read_curl(image: ImagePin, into: Path) -> None:
    """`CURL`, its loader and `LIBRARIES`, read out of `image` under `into` at their own paths, every link followed inside the image."""
    loader = image_busybox.interpreter(image_busybox.in_image(image, 'cat', CURL))
    assert loader is not None, f'{CURL} of {image} names no loader'
    archive = image_busybox.in_image(image, 'tar', '-c', '-h', '-f', '-', CURL, loader, LIBRARIES)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(into, filter='data')


def _here(files: Path, path: str) -> Path:
    """The file the image holds at `path`, as `_read_curl` read it out under `files`."""
    return files / PurePosixPath(path).relative_to('/')


@pytest.fixture(scope='module', name='path')
def path_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> str:
    """A `PATH` holding the image's `curl` and then its busybox applets, as the image lays them out under its own."""
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    image = image_busybox.pinned(PIN)
    applets = image_busybox.applets(image_busybox.extracted(image, cache), tmp_path_factory.mktemp(PIN))
    files = image_busybox.cached(
        cache, f'{image.digest.removeprefix("sha256:")}-curl', lambda into: _read_curl(image, into)
    )
    binary = _here(files, CURL)
    loader = image_busybox.interpreter(binary.read_bytes())
    assert loader is not None, f'{CURL} of {image} names no loader'
    wrapper = tmp_path_factory.mktemp('curl') / 'curl'
    _ = wrapper.write_text(
        f'#!{applets / "sh"}\nexec {_here(files, loader)} --library-path {_here(files, LIBRARIES)} {binary} "$@"\n'
    )
    wrapper.chmod(0o755)
    return f'{wrapper.parent}:{applets}'


def _client(
    path: str, tmp_path: Path, stand: Stand, script: str, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """`script` run under the image's shell with `b2.sh` sourced, the key's two halves and `WORK` set, against `stand`."""
    client = tmp_path / 'b2.sh'
    _ = client.write_text(VERIFY_SHELL['b2.sh'])
    work = tmp_path / 'work'
    work.mkdir()
    shell = path.split(':')[-1] + '/sh'
    return process_sessions.run(
        [shell, '-c', f'. "$1" && {script}', 'sh', str(client)],
        env={
            'PATH': path,
            'WORK': str(work),
            'B2_API': stand.address,
            'AWS_ACCESS_KEY_ID': FAKE_KEY[0],
            'AWS_SECRET_ACCESS_KEY': FAKE_KEY[1],
            'RETRY_DELAY': DELAY,
            **(env or {}),
        },
        text=True,
        timeout=RUN_TIMEOUT,
    )


@dataclass(frozen=True)
class Failing:
    """A call whose first try fails: the path, its two steps, the script that makes the call and what it prints."""

    path: str
    steps: Sequence[Step]
    script: str
    printed: str


FAILING = {
    'the authorization, its connection closed unanswered': Failing(
        AUTHORIZE, (Closed(),), 'b2_authorize && printf "%s\\n" "$B2_BUCKET_ID"', f'{BUCKET["id"]}\n'
    ),
    'a file read by name, its answer cut off part way': Failing(
        DOWNLOAD, (Cut(ROWS), ROWS), f'b2_authorize && b2_cat {RECORD}', ROWS.decode()
    ),
}


@pytest.mark.parametrize('failing', FAILING.values(), ids=FAILING.keys())
def test_a_call_whose_first_try_fails_is_answered_by_its_second_and_says_so_before_it_waits(
    path: str, tmp_path: Path, stand: Stand, failing: Failing
) -> None:
    """The call succeeds with the second try's answer whole, and the line `curl` writes before it waits is in the log.

    A connection closed unanswered is no error `curl` calls transient, so
    only `--retry-all-errors` tries it again. A cut-off answer has already
    written half of itself, which the second try's answer replaces only in a
    file of `curl`'s own; on standard output the two would run together.
    """
    stand.steps[failing.path] = [*failing.steps, *stand.steps.get(failing.path, [])]

    run = _client(path, tmp_path, stand, failing.script)

    assert run.returncode == 0, run.stderr
    assert run.stdout == failing.printed
    assert stand.seen[failing.path] == 2
    assert 'Retrying in' in run.stderr, run.stderr


def test_a_call_that_keeps_failing_fails_once_its_retry_time_is_spent(path: str, tmp_path: Path, stand: Stand) -> None:
    """A key B2 never answers fails the authorization, naming it, once `RETRY_TIME` has passed, after more than one try.

    The count `--retry` is handed is past any the time allows, so a client
    whose tries were bounded by the count alone would still be retrying at
    the run's stop-loss.
    """
    stand.steps[AUTHORIZE] = [Closed()]

    run = _client(path, tmp_path, stand, 'b2_authorize', {'RETRY_TIME': '1', 'RETRY_DELAY': '0.1'})

    assert run.returncode != 0
    assert 'the backup bucket refused the key, or did not answer' in run.stderr, run.stderr
    assert stand.seen[AUTHORIZE] > 1


@dataclass(frozen=True)
class Upload:
    """A file `b2_put` uploads: the command that writes it, and its bytes."""

    write: str
    contents: bytes


#: `ROWS`, the file `backup-record.sh` uploads.
SMALL = Upload(f'printf %s {ROWS.decode()}', ROWS)

#: A body large enough that `curl` asks for `100 Continue` before it sends it.
LARGE = Upload('head -c 4194304 /dev/zero', bytes(4194304))


def _put(upload: Upload) -> str:
    """The script that records `upload` at `RECORD`, as `backup-record.sh` does."""
    return f'b2_authorize && {upload.write} >"$WORK/rows" && b2_put {RECORD} "$WORK/rows"'


PUT = _put(SMALL)


def _upload_addresses(stand: Stand, steps: Sequence[Step]) -> list[str]:
    """Upload addresses on `stand`, one a step of `steps`, handed out in turn by `b2_get_upload_url`, each with a token of its own; their paths.

    Each address is answered by its step and then takes the upload.
    """
    paths = [f'/upload/{n}' for n in range(1, len(steps) + 1)]
    stand.steps[UPLOAD_URL] = [
        json.dumps(
            {'bucketId': BUCKET['id'], 'uploadUrl': stand.address + it, 'authorizationToken': f'token{it}'}
        ).encode()
        for it in paths
    ]
    for it, step in zip(paths, steps, strict=True):
        stand.steps[it] = [step, json.dumps({'fileName': RECORD}).encode()]
    return paths


#: A first upload address that fails as B2's contract says another address
#: mends, and the file uploaded.
MENDED = {
    'its connection closed unanswered': (Closed(), SMALL),
    'its connection closed after 100 Continue, the body unread': (Dropped(), LARGE),
    'a 503': (Refused(503, 'service_unavailable'), SMALL),
    'a 429': (Refused(429, 'too_many_requests'), SMALL),
    'its upload token expired': (Refused(401, 'expired_auth_token'), SMALL),
    'its upload token not valid': (Refused(401, 'bad_auth_token'), SMALL),
}


@pytest.mark.parametrize(('failure', 'upload'), MENDED.values(), ids=MENDED.keys())
def test_an_upload_that_fails_as_b2_names_is_taken_at_a_new_address(
    path: str, tmp_path: Path, stand: Stand, failure: Step, upload: Upload
) -> None:
    """The first address fails once, a second is asked for, and the file is taken there, under the second address's token."""
    first, second = _upload_addresses(stand, [failure, json.dumps({'fileName': RECORD}).encode()])

    run = _client(path, tmp_path, stand, _put(upload))

    assert run.returncode == 0, run.stderr
    assert stand.seen[UPLOAD_URL] == 2
    assert first not in stand.taken
    assert stand.taken[second] == [(f'token{second}', upload.contents)]


#: An upload B2 refuses as a problem with the request, which another address does not mend.
UNMENDED = {
    'a 400': Refused(400, 'bad_request'),
    'a 401 for a valid token not allowed the call': Refused(401, 'unauthorized'),
}


@pytest.mark.parametrize('failure', UNMENDED.values(), ids=UNMENDED.keys())
def test_an_upload_b2_refuses_otherwise_fails_at_its_first_address(
    path: str, tmp_path: Path, stand: Stand, failure: Refused
) -> None:
    """No second address is asked for, and the run fails."""
    first, second = _upload_addresses(stand, [failure, json.dumps({'fileName': RECORD}).encode()])

    run = _client(path, tmp_path, stand, PUT)

    assert run.returncode != 0
    assert stand.seen[UPLOAD_URL] == 1
    assert stand.seen[first] == 1
    assert stand.seen[second] == 0


def test_an_upload_that_fails_at_five_addresses_fails_and_says_why_at_each(
    path: str, tmp_path: Path, stand: Stand
) -> None:
    """Five addresses, B2's count, are tried and a sixth is not, and the log names each failure's status in turn."""
    statuses = (500, 502, 503, 504, 507)
    *failing, spare = _upload_addresses(
        stand, [*(Refused(it, 'service_unavailable') for it in statuses), json.dumps({'fileName': RECORD}).encode()]
    )

    run = _client(path, tmp_path, stand, PUT)

    assert run.returncode != 0
    assert [stand.seen[it] for it in failing] == [1] * len(statuses)
    assert stand.seen[spare] == 0
    named = [match.group() for match in re.finditer(r'\b5\d\d\b', run.stderr)]
    assert named == [str(it) for it in statuses], run.stderr


def test_no_new_address_is_asked_for_once_retry_time_is_spent(path: str, tmp_path: Path, stand: Stand) -> None:
    """With no time to ask in, an upload that fails as B2 names fails at its first address, where a second would take it."""
    first, second = _upload_addresses(
        stand, [Refused(503, 'service_unavailable'), json.dumps({'fileName': RECORD}).encode()]
    )

    run = _client(path, tmp_path, stand, PUT, {'RETRY_TIME': '0'})

    assert run.returncode != 0
    assert stand.seen[UPLOAD_URL] == 1
    assert stand.seen[first] == 1
    assert stand.seen[second] == 0
