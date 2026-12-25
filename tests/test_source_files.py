"""A pin's files: fetched where the pin names them, and refused unless each is the bytes the pin records.

Two halves (docs/framework/pulumi.md §3.2). Which URL each file of a source
tree is asked for, and what is done with the answer, is read with the network
replaced at the one seam the fetch reaches it through. Which failures are
retried is read against a server on the loopback, since the retries are below
that seam, with the waits between them recorded rather than slept.
"""

from __future__ import annotations

import hashlib
import socket
import struct
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest
import requests
from urllib3.util import retry

from kluster.lib import Refused, source_files
from kluster.lib.source_files import fetch_pinned, fetch_source_files
from kluster.lib.versions import SourcePin

#: Two files, small enough to read; the pin below records their sha256s.
FILES = {
    'client/config/crd/classes.yaml': b'kind: CustomResourceDefinition\nmetadata:\n  name: classes.example.com\n',
    'client/config/crd/snapshots.yaml': b'kind: CustomResourceDefinition\nmetadata:\n  name: snapshots.example.com\n',
}

PIN = SourcePin(
    name='external-snapshotter',
    repository='kubernetes-csi/external-snapshotter',
    tag='v8.7.0',
    commit='0123456789abcdef0123456789abcdef01234567',
    files={path: hashlib.sha256(content).hexdigest() for path, content in FILES.items()},
)


class FakeFile:
    """A downloaded file holding the bytes it was given."""

    def __init__(self, content: bytes) -> None:
        self.content: bytes = content

    def raise_for_status(self) -> None:
        return None


def serve(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]) -> list[str]:
    """Answer each URL with the file whose path it ends in, and hand back the URLs asked for."""
    requested: list[str] = []

    def get(_session: requests.Session, url: str, **_: object) -> FakeFile:
        requested.append(url)
        (content,) = [content for path, content in files.items() if url.endswith(f'/{path}')]
        return FakeFile(content)

    monkeypatch.setattr(source_files.requests.Session, 'get', get)
    return requested


def test_each_file_is_fetched_at_the_pins_commit_and_returned_in_the_pins_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """By the commit, not the tag: a tag can be moved, and the commit is what the digests were taken at."""
    requested = serve(monkeypatch, FILES)

    assert fetch_source_files(PIN) == [content.decode() for content in FILES.values()]
    assert requested == [
        'https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/'
        '0123456789abcdef0123456789abcdef01234567/client/config/crd/classes.yaml',
        'https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/'
        '0123456789abcdef0123456789abcdef01234567/client/config/crd/snapshots.yaml',
    ]


def test_a_file_whose_digest_differs_refuses_the_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    """One byte off in the last file refuses the pin, naming its key, the file's URL and both digests.

    The last, behind a file that matches, so a check of the first file alone
    would pass it. Both digests, since what the caller has to decide is which
    of the two is wrong.
    """
    altered = FILES['client/config/crd/snapshots.yaml'].replace(b'snapshots', b'snapshotz')
    _ = serve(monkeypatch, FILES | {'client/config/crd/snapshots.yaml': altered})

    with pytest.raises(Refused, match='versions:source-external-snapshotter') as refused:
        _ = fetch_source_files(PIN)
    message = str(refused.value)
    assert '/client/config/crd/snapshots.yaml' in message
    assert hashlib.sha256(altered).hexdigest() in message
    assert PIN.files['client/config/crd/snapshots.yaml'] in message


# -- which failures are retried --------------------------------------------------

FILE = b'kind: CustomResourceDefinition\n'


@dataclass(frozen=True)
class Answer:
    """A response: its status, its headers, and `FILE` as its body."""

    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class Reset:
    """A connection reset once the request is read, before any response."""


@dataclass
class Server:
    """What a loopback server answers its requests with, in order, the last answer standing for every later one."""

    answers: list[Answer | Reset] = field(default_factory=lambda: list[Answer | Reset]([Answer()]))
    url: str = ''
    requests: int = 0

    def next(self) -> Answer | Reset:
        answer = self.answers[min(self.requests, len(self.answers) - 1)]
        self.requests += 1
        return answer


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    served = Server()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            answer = served.next()
            if isinstance(answer, Reset):
                # Closed with nothing to linger for, which the kernel sends as a reset.
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                self.connection.close()
                return
            self.send_response(answer.status)
            self.send_header('Content-Length', str(len(FILE)))
            for name, value in answer.headers.items():
                self.send_header(name, value)
            self.end_headers()
            _ = self.wfile.write(FILE)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 -- the signature it overrides
            pass

    # A proxy the test run's environment names would be asked for the loopback.
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    listening = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    served.url = f'http://127.0.0.1:{listening.server_address[1]}/crds.yaml'
    thread = threading.Thread(target=listening.serve_forever, daemon=True)
    thread.start()
    try:
        yield served
    finally:
        listening.shutdown()
        thread.join()
        listening.server_close()


@pytest.fixture(autouse=True)
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits between retries, recorded instead of slept: `urllib3`'s retry module alone loses its clock."""
    waits: list[float] = []
    monkeypatch.setattr(retry, 'time', SimpleNamespace(sleep=waits.append))
    return waits


def fetch(server: Server, sha256: str = hashlib.sha256(FILE).hexdigest()) -> str:
    return fetch_pinned('versions:manifest-example', server.url, sha256)


@pytest.mark.parametrize('failure', [Reset(), Answer(500), Answer(429)], ids=['reset', '500', '429'])
def test_a_transport_error_is_fetched_again(server: Server, failure: Answer | Reset) -> None:
    server.answers = [failure, Answer()]

    assert fetch(server) == FILE.decode()


def test_a_digest_mismatch_is_refused_on_the_first_answer(server: Server) -> None:
    with pytest.raises(Refused):
        _ = fetch(server, sha256='0' * 64)
    assert server.requests == 1


@pytest.mark.parametrize(
    ('failure', 'raised'),
    [(Reset(), requests.ConnectionError), (Answer(503), requests.HTTPError)],
    ids=['reset', '503'],
)
def test_a_failure_that_outlasts_the_retries_fails_the_fetch(
    server: Server, slept: list[float], failure: Answer | Reset, raised: type[Exception]
) -> None:
    """The retries are bounded, and spread out: each wait is longer than the one before it."""
    server.answers = [failure]

    with pytest.raises(raised):
        _ = fetch(server)
    assert server.requests == 1 + source_files.RETRIES
    assert slept
    assert slept == sorted(set(slept))


def test_a_retry_after_is_waited_out_no_longer_than_the_bound(server: Server, slept: list[float]) -> None:
    """A server that asks for an hour does not hold the run for one."""
    server.answers = [Answer(429, {'Retry-After': '7'}), Answer(429, {'Retry-After': '3600'}), Answer()]

    assert fetch(server) == FILE.decode()
    assert slept == [7, source_files.RETRY_AFTER_MAX]


def test_a_server_short_of_connections_for_half_a_minute_fails_no_fetch(
    monkeypatch: pytest.MonkeyPatch, server: Server
) -> None:
    """The server answers once half a minute has been waited, and no sooner; its `Retry-After` of 0 names no wait."""
    server.answers = [Answer(503, {'Retry-After': '0'})]
    waited: list[float] = []

    def sleep(seconds: float) -> None:
        waited.append(seconds)
        if sum(waited) >= 30:
            server.answers = [Answer()]

    monkeypatch.setattr(retry, 'time', SimpleNamespace(sleep=sleep))

    assert fetch(server) == FILE.decode()
