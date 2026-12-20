"""The reader of how many files each backed claim's last copy read, which serves them as series to vmagent's scrape.

**A program of its own.** The monitoring component renders this file into a
ConfigMap (`components.monitoring.backup_sizes`), and the `oci-sdk` image runs
it with the interpreter it carries. So it imports nothing of `kluster` and
nothing beside the standard library, and a test holds the imports to that.

**What it reads.** On each scrape it lists the VolSync `ReplicationSource`
objects that carry the label it is given, in every namespace, from the API
server, as the pod's service account, and nothing else. Each one's mover
status holds the tail of VolSync's filter of its mover's log at the last sync,
its last `MOVER_LOG_MAX_BYTES`, 1024 by default, and for a sync that succeeded
that is restic's summary of the copy, `processed <n> files, <size> in <t>`
(`PROCESSED`), or the mover's own line for a claim it found empty, which it
skips (`EMPTY`). Directories are not counted, so a claim that holds
directories alone reads as zero too.

**What it serves**, for each source it read, labelled with the source's
namespace and its repository, the claim's base name, which every generation of
the claim shares:

-   `FILES`: the files the claim's last copy read where the last sync
    succeeded, zero for the empty-claim line, and nothing where the last sync
    failed or never ran, which is the freshness family's.
-   `UNREAD`: 1 where the last sync succeeded and its log holds neither line,
    0 otherwise.

A source that carries the annotation the reader is given, which says its claim
may be empty, is not read. Nor is one with no restic repository, which is
logged. Two sources of one label set, which one repository written by two
generations would be, are read as the one whose last sync is the later.

A scrape whose listing fails is answered with an error, so vmagent records the
target down, and nothing is served from an earlier listing.

**It stops serving and exits 0 on SIGTERM**, without waiting for a scrape
it is answering, whose reading the next scrape takes afresh.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import signal
import socket
import ssl
import sys
import threading
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, cast

__all__ = (
    'EMPTY',
    'FILES',
    'PROCESSED',
    'SUCCESSFUL',
    'UNREAD',
    'Cluster',
    'Reading',
    'exposition',
    'files_read',
    'main',
    'readings',
    'server',
)

log = logging.getLogger('backup-sizes')

#: The series it serves.
FILES = 'backup_claim_files'
UNREAD = 'backup_claim_unread'

#: Restic's summary of a copy, as its backup command prints it: every file the
#: copy read, then their size (restic 0.18.1, `internal/ui/backup/text.go`).
PROCESSED = re.compile(r'^\s*processed (\d+) files, .+ in \S+\s*$', re.MULTILINE)

#: The line VolSync's restic mover prints where it finds the claim empty, and
#: takes no copy (`check_contents` in `mover-restic/entry.sh`, VolSync 0.16.0).
EMPTY = '== Directory is empty skipping backup ==='

#: The result VolSync records for a mover that succeeded.
SUCCESSFUL = 'Successful'

#: The API the sources are listed from, and where the pod's service account is mounted.
_SOURCES = '/apis/volsync.backube/v1alpha1/replicationsources'
_SERVICE_ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')

#: The bound on one listing, inside vmagent's scrape timeout.
_TIMEOUT = 10

#: The errors of reaching the API server or reading its answer, which fail the
#: scrape they happen in and no other: `urllib`'s, which are `OSError`s, and a
#: body that is not JSON or holds no list of items.
_IO_ERRORS: tuple[type[Exception], ...] = (OSError, ValueError, KeyError)


def files_read(logs: str) -> int | None:
    """The files a mover's log says its copy read: restic's summary, zero for the empty-claim line, and `None` for neither."""
    found = PROCESSED.findall(logs)
    if found:
        return int(found[-1])
    if any(line.strip() == EMPTY for line in logs.splitlines()):
        return 0
    return None


@dataclass(frozen=True)
class Reading:
    """What is served of one source: its labels, the files its last copy read where its last sync succeeded, and whether they went unread."""

    namespace: str
    repository: str
    files: int | None
    unread: bool

    def labels(self) -> str:
        """Its labels, as the exposition writes them."""
        pairs = (('namespace', self.namespace), ('repository', self.repository))
        return ','.join(f'{name}="{_escaped(value)}"' for name, value in pairs)


def _escaped(value: str) -> str:
    return value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


def _field(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast('dict[str, object]', value).get(key)
    return value


def _synced(source: Mapping[str, object]) -> dt.datetime:
    """When the source last synced, or the earliest time where it never has."""
    value = _field(source, 'status', 'lastSyncTime')
    return dt.datetime.fromisoformat(value) if isinstance(value, str) else dt.datetime.min.replace(tzinfo=dt.UTC)


def _reading(source: Mapping[str, object], may_be_empty: str) -> Reading | None:
    """The reading of one source, or `None` where it is annotated `may_be_empty` or names no repository."""
    namespace, name = _field(source, 'metadata', 'namespace'), _field(source, 'metadata', 'name')
    if _field(source, 'metadata', 'annotations', may_be_empty) is not None:
        return None
    repository = _field(source, 'spec', 'restic', 'repository')
    if not isinstance(repository, str) or not repository:
        log.warning('%s/%s names no restic repository, so its copies are not read', namespace, name)
        return None
    result, logs = (
        _field(source, 'status', 'latestMoverStatus', 'result'),
        _field(source, 'status', 'latestMoverStatus', 'logs'),
    )
    files = files_read(logs) if result == SUCCESSFUL and isinstance(logs, str) else None
    return Reading(
        namespace=str(namespace),
        repository=repository,
        files=files,
        unread=result == SUCCESSFUL and files is None,
    )


def readings(sources: Iterable[Mapping[str, object]], may_be_empty: str) -> list[Reading]:
    """What is served of `sources`: each that names a repository and is not annotated `may_be_empty`, one per label set, by its later last sync."""
    newest: dict[str, tuple[dt.datetime, Reading]] = {}
    for source in sources:
        reading = _reading(source, may_be_empty)
        if reading is None:
            continue
        synced = _synced(source)
        held = newest.get(reading.labels())
        if held is None or synced > held[0]:
            newest[reading.labels()] = (synced, reading)
    return [reading for _, reading in sorted(newest.values(), key=lambda it: it[1].labels())]


def exposition(read: Sequence[Reading]) -> str:
    """`read` in Prometheus' text format: the files where a reading has them, and whether each is unread."""
    lines = [
        f"# HELP {FILES} Files the claim's last copy read, where its last sync succeeded.",
        f'# TYPE {FILES} gauge',
        *(f'{FILES}{{{it.labels()}}} {it.files}' for it in read if it.files is not None),
        f'# HELP {UNREAD} 1 where the last sync succeeded and its log does not say what it read, 0 otherwise.',
        f'# TYPE {UNREAD} gauge',
        *(f'{UNREAD}{{{it.labels()}}} {int(it.unread)}' for it in read),
    ]
    return '\n'.join(lines) + '\n'


class Cluster:
    """The API server, as the pod's service account reaches it: its address, its token and its authority."""

    def __init__(self, server: str, credentials: Path = _SERVICE_ACCOUNT) -> None:
        self.server = server
        self.credentials = credentials

    @staticmethod
    def in_cluster() -> Cluster:
        """The API server whose Service address Kubernetes gives every pod in its environment."""
        host, port = os.environ['KUBERNETES_SERVICE_HOST'], os.environ['KUBERNETES_SERVICE_PORT']
        return Cluster(f'https://[{host}]:{port}' if ':' in host else f'https://{host}:{port}')

    def sources(self, label: str) -> list[Mapping[str, object]]:
        """Every `ReplicationSource` carrying `label`, in every namespace.

        The token is read for each listing, since the kubelet rotates the
        projected one it mounts.
        """
        query = urllib.parse.urlencode({'labelSelector': label})
        token = (self.credentials / 'token').read_text().strip()
        request = urllib.request.Request(
            f'{self.server}{_SOURCES}?{query}',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'},
        )
        context = ssl.create_default_context(cafile=str(self.credentials / 'ca.crt'))
        with urllib.request.urlopen(request, timeout=_TIMEOUT, context=context) as response:
            listing: Any = json.load(response)
        return cast('list[Mapping[str, object]]', listing['items'])


class _Server(ThreadingHTTPServer):
    """An HTTP server on every address of the pod, in both families: a dual-stack cluster scrapes a pod at either."""

    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class _Handler(BaseHTTPRequestHandler):
    cluster: ClassVar[Cluster]
    label: ClassVar[str]
    may_be_empty: ClassVar[str]

    def do_GET(self) -> None:
        if self.path != '/metrics':
            self.send_error(404)
            return
        try:
            body = exposition(readings(self.cluster.sources(self.label), self.may_be_empty)).encode()
        except _IO_ERRORS as exc:
            log.error('listing the sources failed, so this scrape is answered with an error: %r', exc)
            self.send_error(503, 'listing the sources failed')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; version=0.0.4; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        _ = self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the parameter's name is the base class's
        log.debug(format, *args)


def server(cluster: Cluster, label: str, may_be_empty: str, port: int) -> ThreadingHTTPServer:
    """A server on `port`, on every address of both families, answering `/metrics` with the readings of what `cluster` lists under `label`."""
    handler = type('Handler', (_Handler,), {'cluster': cluster, 'label': label, 'may_be_empty': may_be_empty})
    return _Server(('::', port), handler)


def main(argv: Sequence[str] | None = None) -> int:
    """Serves the readings on the port named on the command line, of the sources under the label named there, until SIGTERM."""
    parser = argparse.ArgumentParser(description="Serve how many files each backed claim's last copy read.")
    parser.add_argument('--port', type=int, required=True, help='the port the metrics are served on')
    parser.add_argument('--label', required=True, help='the retention label the read sources carry')
    parser.add_argument('--may-be-empty', required=True, help='the annotation of a source that is not read')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)
    label, port = cast('str', args.label), cast('int', args.port)
    serving = server(Cluster.in_cluster(), label, cast('str', args.may_be_empty), port)
    # The kernel drops a signal process 1 has no handler for. `shutdown` waits
    # for `serve_forever` to return, which the handler interrupts, so it is
    # called from a thread.
    _ = signal.signal(signal.SIGTERM, lambda _signum, _frame: threading.Thread(target=serving.shutdown).start())
    log.info('serving the files read of the sources labelled %s on port %d', label, port)
    serving.serve_forever()
    log.info('stopped by SIGTERM')
    return 0


if __name__ == '__main__':
    sys.exit(main())
