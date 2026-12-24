"""An `etcd` a fixture starts on the host's loopback, writes to and takes snapshots of, on ports held for it.

`serving` starts one member, hands it over once it answers healthy, and ends
it with the block. A member that ends before it answers fails the wait at
once, and so does one still silent at `START_TIMEOUT`; either failure carries
the end of what `etcd` printed.

**The member's two ports are held from the moment they are picked**
(`held_ports`). A port read off a bind of port 0 and then released belongs to
nobody until `etcd` binds it, and in between the kernel can hand it to
anything that binds port 0 or connects out, another worker's servers and
clients among them; `etcd` then exits on `address already in use`. So the
socket that picked the port stays bound, with `SO_REUSEADDR` and never
listening, for as long as the block is open. Linux hands a port with a bound
socket on it to no `connect()` and, with `net.ipv4.ip_autobind_reuse` off as
it is by default, to no bind of port 0 on that address or on a wildcard. It
lets a socket that names the port and carries `SO_REUSEADDR` too, as every
listener of Go's `net` does, bind it and listen. What is left able to take
the port is a process that names that very number.

A dial of a held port nothing listens on is refused, as a dial of a free one
is, so a case that needs an address nothing answers at holds a port too.

The ports are held rather than left to `etcd` on port 0 because the
restore-verify's script takes a port number and starts its own `etcd`. The
member here would serve on port 0 too, but it advertises port 0, and the port
it bound is only in its log. `etcd` listens on a Unix socket only at a path
relative to its working directory that is spelled as a host and a port.
"""

from __future__ import annotations

import http.client
import shutil
import socket
import subprocess
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

import process_sessions

#: The address the ports are held on, and the member listens on.
HOST = '127.0.0.1'

#: The bound on each `etcdctl` command, and on each request of the wait, all
#: of them local: a stop-loss.
COMMAND_TIMEOUT = 15
#: How long the member may take to answer healthy: a stop-loss.
START_TIMEOUT = 20.0
#: How long the wait gives the member to end before it asks for its health again.
POLL_INTERVAL = 0.1

#: How many of the last lines `etcd` printed a failed wait carries.
OUTPUT_LINES = 20


@contextmanager
def held_ports(count: int) -> Generator[tuple[int, ...]]:
    """`count` TCP ports of the loopback, held while the context is open.

    The kernel hands a held port to no `connect()`, and to no bind of port 0
    on the loopback's address or a wildcard.
    A server given one of them by number listens on it if it sets
    `SO_REUSEADDR`, and until one does, a dial of it is refused.
    """
    with ExitStack() as holders:
        ports: list[int] = []
        for _ in range(count):
            holder = holders.enter_context(socket.socket())
            holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            holder.bind((HOST, 0))
            ports.append(holder.getsockname()[1])
        yield tuple(ports)


@dataclass(frozen=True)
class Member:
    """A running member that has answered healthy, and the `etcdctl` that reaches it."""

    etcdctl: str
    endpoint: str

    def ctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        """`etcdctl` with `args` against the member, its output as text and a failure of it raised."""
        return process_sessions.run(
            [self.etcdctl, '--endpoints', self.endpoint, *args], text=True, timeout=COMMAND_TIMEOUT, check=True
        )


def _healthy(port: int) -> bool:
    """Whether the member on `port` answers its `/health` with a 200, which it does once it serves reads."""
    connection = http.client.HTTPConnection(HOST, port, timeout=COMMAND_TIMEOUT)
    try:
        connection.request('GET', '/health')
        return connection.getresponse().status == http.client.OK
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _exit_status(etcd: process_sessions.Command) -> int | None:
    """The status `etcd` ended with, waited on for `POLL_INTERVAL`; `None` where it is still running."""
    try:
        return etcd.wait(timeout=POLL_INTERVAL)
    except subprocess.TimeoutExpired:
        return None


def _wait_healthy(etcd: process_sessions.Command, port: int, log: Path) -> None:
    """Until `etcd` answers healthy on `port`; fails with the end of `log` once it has ended, or at `START_TIMEOUT`."""

    def printed() -> str:
        return '\n'.join(log.read_text(errors='replace').splitlines()[-OUTPUT_LINES:])

    bound = time.monotonic() + START_TIMEOUT
    while not _healthy(port):
        status = _exit_status(etcd)
        assert status is None, f'the fixture etcd ended with status {status} before it answered healthy:\n{printed()}'
        assert time.monotonic() < bound, f'the fixture etcd did not answer healthy in {START_TIMEOUT} s:\n{printed()}'


@contextmanager
def serving(into: Path, *, etcd: str = 'etcd', etcdctl: str = 'etcdctl') -> Generator[Member]:
    """A fresh member on the loopback, healthy as the block is entered, and gone with it.

    `etcd` and `etcdctl` are the binaries to run. The member's data is in
    `into/data`, removed once the member has ended, and what it prints is in
    `into/etcd.log`.
    """
    data, log = into / 'data', into / 'etcd.log'
    with held_ports(2) as (client_port, peer_port):
        client, peer = f'http://{HOST}:{client_port}', f'http://{HOST}:{peer_port}'
        with (
            log.open('wb') as output,
            process_sessions.started(
                [
                    etcd,
                    '--name=fixture',
                    f'--data-dir={data}',
                    f'--listen-client-urls={client}',
                    f'--advertise-client-urls={client}',
                    f'--listen-peer-urls={peer}',
                    f'--initial-advertise-peer-urls={peer}',
                    f'--initial-cluster=fixture={peer}',
                ],
                stdout=output,
                stderr=process_sessions.STDOUT,
            ) as running,
        ):
            _wait_healthy(running, client_port, log)
            yield Member(etcdctl, client)
    shutil.rmtree(data)
