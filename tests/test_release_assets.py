"""What a fetch from GitHub does with a failure: asked again, for a bounded while, and then raised.

Read against a server on the loopback, since the retries are below the seam a
fake response would replace, with the waits between them recorded rather than
slept. That a manifest is refused unless its bytes are the pin's is
`test_k8s`'.
"""

from __future__ import annotations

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

from kluster.lib import release_assets
from kluster.lib.release_assets import fetch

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


@pytest.mark.parametrize('failure', [Reset(), Answer(500), Answer(429)], ids=['reset', '500', '429'])
def test_a_transport_error_is_fetched_again(server: Server, failure: Answer | Reset) -> None:
    server.answers = [failure, Answer()]

    assert fetch(server.url).content == FILE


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
        _ = fetch(server.url)
    assert server.requests == 1 + release_assets.RETRIES
    assert slept
    assert slept == sorted(set(slept))


def test_a_retry_after_is_waited_out_no_longer_than_the_bound(server: Server, slept: list[float]) -> None:
    """A server that asks for an hour does not hold the run for one."""
    server.answers = [Answer(429, {'Retry-After': '7'}), Answer(429, {'Retry-After': '3600'}), Answer()]

    assert fetch(server.url).content == FILE
    assert slept == [7, release_assets.RETRY_AFTER_MAX]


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

    assert fetch(server.url).content == FILE
