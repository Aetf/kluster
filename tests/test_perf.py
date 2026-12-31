"""`perf record`, `perf import` and `perf gate`, against the pinned VictoriaMetrics and the readings it is read by.

**The recorder is driven by stand-ins for Talos and the API server**, which
answer with a control plane's `/proc` files and etcd's exposition as each
would read at the moment asked, from counters that grow at known rates. Its
clock is the stand-ins' clock, so a recording of most of an hour takes as
long as its rounds do to run.

**The import goes to a real store, through the real `kubectl`.** The store
is the history store's own binary, read out of the image its declaration
names (`image_busybox.copied`) and run on the host on a port it picks itself,
so no port is published. `kubectl` reaches it through a stand-in for the API
server that serves the history store's service-proxy path, forwarding it to
the store as the API server does, and vmagent's Service and metrics.

What the import wrote is judged by the readings (`kluster.lib.monitoring.readings`),
each evaluated by the store from its own expression. The readings a
recording must feed are named by the files the design records
(Aetf/kluster-ops#790 §4.5) and the etcd families, never by what a run
happened to write. **Where a recording meets the cluster's own scrape**, the
cluster's series of cp1 are written as its scrape writes them: a stretch
with two scrapes missed inside it, ending before the recording does, and a
leader change just before the stretch starts. **A reading no recording feeds**,
of pods left unscheduled, is judged the same way, over kube-state-metrics'
series written as the cluster's scrape writes them.

**The recent store's bound on a query** is read on the same harness, since
the two metrics stores run one release: the binary is started with the
arguments the program gives the recent store. The count the bound is held
against, which `tests/test_monitoring.py` holds every declared rule by, is
read off a store that refuses every query and says what it counted.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import datetime as dt
import http.client
import http.server
import json
import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import image_busybox
import process_sessions
import psutil
import pytest
import pytest_asyncio
import query_points
import waiting
from k8s_base_installation import VERSIONS_CONFIG, Run, applied

from kluster import conventions
from kluster.components.monitoring import memory, stack_values, stores
from kluster.conventions.alert import Citation
from kluster.lib import Refused, pulumi_cli, stack_addresses, stack_environment
from kluster.lib.monitoring.jobs import (
    APISERVER_JOB,
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    NODE_EXPORTER_JOB,
    SCRAPE_INTERVAL,
)
from kluster.lib.monitoring.readings import (
    OCI_WINDOW,
    READINGS,
    Bound,
    Budget,
    Glitch,
    Over,
    Reading,
    Resource,
    series,
)
from kluster.lib.monitoring.selectors import selectors
from kluster.lib.monitoring.vmsingle import STACK_CHART, STACK_RELEASE
from kluster.lib.versions import Versions, read_versions
from kluster.scripts import manual_run
from kluster.scripts.perf import cli, cluster, exposition, gate, history, procfs, record

pytestmark = pytest.mark.images(image_busybox.pinned('metrics-history'))

#: How long the store may take to listen and answer `/health`: a stop-loss.
STORE_TIMEOUT = 30.0
#: The bound of each `kubectl` call the import makes: a stop-loss.
KUBECTL_TIMEOUT = 60.0

#: The store's own binary in its image.
BINARY = '/victoria-metrics-prod'
#: The store's count of the index entries it holds in memory, not yet searchable.
PENDING_INDEX = 'vm_pending_rows{type="indexdb"}'

NODES = (cluster.Node('cp1', '10.0.0.11'), cluster.Node('cp2', '10.0.0.12'), cluster.Node('cp3', '10.0.0.13'))

#: Where the recording starts: two hours back, on a minute, inside the store's retention.
T0 = (int(time.time()) // 60) * 60 - 2 * 3600  # noqa: TID251 -- the date: the store's retention reads the real one
#: How long a recording runs.
SPAN = dt.timedelta(minutes=40)
#: When the readings of a recorded period are read: inside the recording, before any scrape.
READ_AT = T0 + 18 * 60

#: The cluster's own scrape of cp1, in seconds from `T0`: a stretch from
#: `SCRAPED` to `SCRAPED_UNTIL`, with the two scrapes of `MISSED` missed, a
#: gap of three scrape intervals inside it.
SCRAPED = 20 * 60
SCRAPED_UNTIL = 30 * 60
MISSED = (24 * 60 + 30, 25 * 60)
#: When every member's leader changes: a quarter-minute before the stretch.
LEADER_CHANGED = SCRAPED - 15

#: The rates the stand-ins' counters grow at, per second, and the slow WAL
#: fsyncs, one a minute, each half a minute past it.
CPU_WAITING = 0.25
IO_WAITING = 0.05
WRITES = 100.0
SECTORS_PER_WRITE = 16
FSYNCS = 10.0

#: etcd's histogram buckets: doubling from a millisecond, as its WAL's are.
BUCKETS = tuple(0.001 * 2**power for power in range(11))

#: etcd's apply buckets: twenty, doubling from a tenth of a millisecond
#: (`ExponentialBuckets(0.0001, 2, 20)`, `server/etcdserver/txn/metrics.go` at
#: etcd v3.6.12), which hold the edge `readings.APPLY_SECOND` names.
APPLY_BUCKETS = tuple(0.0001 * 2**power for power in range(20))

#: The node exporter's families of the files the design records (§4.5), each
#: by the prefix its collector names them with: pressure, disk statistics,
#: memory and load.
RECORDED_FILES_FAMILIES = re.compile(r'node_(pressure|disk|memory|load)_?.*')


# -- The stand-ins ------------------------------------------------------------------


def _slow(seconds: float) -> int:
    """The slow fsyncs by `seconds`: one at every minute and a half-minute."""
    return int((seconds + 30) // 60)


def _histogram(
    name: str, labels: str, count: float, duration: float, slow: int = 0, buckets: tuple[float, ...] = BUCKETS
) -> list[str]:
    """`count` observations of `duration` each and `slow` of two seconds, as etcd writes a histogram over `buckets`."""
    prefix = f'{labels},' if labels else ''
    lines = [f'{name}_bucket{{{prefix}le="{bound:g}"}} {count if duration <= bound else 0:g}' for bound in buckets]
    return [
        f'# TYPE {name} histogram',
        *lines,
        f'{name}_bucket{{{prefix}le="+Inf"}} {count + slow:g}',
        f'{name}_sum{{{labels}}} {count * duration + 2 * slow:g}',
        f'{name}_count{{{labels}}} {count + slow:g}',
    ]


def _member_id(node: cluster.Node) -> str:
    return f'{NODES.index(node) + 1:x}' * 16


def etcd_exposition(node: cluster.Node, seconds: float) -> str:
    """What `node`'s etcd serves `seconds` into the recording: the families the readings read, and some they do not."""
    fsyncs = FSYNCS * seconds
    others = [peer for peer in NODES if peer != node]
    lines = [
        '# HELP etcd_disk_wal_fsync_duration_seconds The latency distributions of fsync called by WAL.',
        *_histogram('etcd_disk_wal_fsync_duration_seconds', '', fsyncs, 0.003, _slow(seconds)),
        *_histogram('etcd_disk_backend_commit_duration_seconds', '', fsyncs / 10, 0.006),
        *_histogram(
            'etcd_server_apply_duration_seconds',
            'op="Range",success="true",version="v3"',
            fsyncs,
            0.002,
            buckets=APPLY_BUCKETS,
        ),
        *(
            line
            for peer in others
            for line in _histogram(
                'etcd_network_peer_round_trip_time_seconds', f'To="{_member_id(peer)}"', seconds / 5, 0.001
            )
        ),
        f'etcd_disk_wal_write_bytes_total {1000 * seconds:g}',
        f'etcd_server_leader_changes_seen_total {int(seconds >= LEADER_CHANGED)}',
        'etcd_server_heartbeat_send_failures_total 0',
        'etcd_server_proposals_failed_total 0',
        'etcd_server_slow_apply_total 0',
        'etcd_server_has_leader 1',
        'etcd_mvcc_db_total_size_in_bytes 3e+07',
        'etcd_mvcc_db_total_size_in_use_in_bytes 1e+07',
        f'etcd_server_is_leader {int(node == NODES[0])}',
        f'etcd_server_id{{server_id="{_member_id(node)}"}} 1',
        *(f'etcd_network_active_peers{{Local="{_member_id(node)}",Remote="{_member_id(peer)}"}} 1' for peer in others),
        f'process_cpu_seconds_total {0.1 * seconds:g}',
        'process_resident_memory_bytes 1.5e+08',
        # Families no reading reads: left out of the recording.
        'etcd_server_version{server_version="3.6.12"} 1',
        'etcd_debugging_mvcc_keys_total 300',
        'grpc_server_handled_total{grpc_code="OK",grpc_method="Range"} 5',
        'go_goroutines 42',
    ]
    return '\n'.join(lines) + '\n'


def proc_file(path: str, seconds: float) -> str:
    """What a control plane's `path` reads `seconds` into the recording."""
    match path:
        case '/proc/pressure/cpu':
            return f'some avg10=25.00 avg60=25.00 avg300=25.00 total={int(CPU_WAITING * 1e6 * seconds)}\n'
        case '/proc/pressure/io':
            waiting, stalled = int(IO_WAITING * 1e6 * seconds), int(IO_WAITING * 2e5 * seconds)
            return (
                f'some avg10=5.00 avg60=5.00 avg300=5.00 total={waiting}\n'
                f'full avg10=1.00 avg60=1.00 avg300=1.00 total={stalled}\n'
            )
        case '/proc/pressure/memory':
            return 'some avg10=0.00 avg60=0.00 avg300=0.00 total=0\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n'
        case '/proc/diskstats':
            writes = int(WRITES * seconds)
            stats = f'500 0 4000 900 {writes} 7 {writes * SECTORS_PER_WRITE} {writes * 2} 1 {writes} {writes * 3}'
            return (
                f'   8       0 sda {stats} 0 0 0 0 0 0\n'
                f'   8       4 sda4 {stats} 0 0 0 0 0 0\n'
                '   7       0 loop0 1 0 2 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n'
            )
        case '/proc/loadavg':
            return '0.50 0.40 0.30 2/310 4711\n'
        case '/proc/meminfo':
            return (
                'MemTotal:        8000000 kB\nMemAvailable:    4000000 kB\nBuffers:           10000 kB\n'
                'Dirty:               120 kB\nWriteback:             0 kB\n'
            )
        case _:
            raise AssertionError(f'a path the recorder reads nothing of: {path}')


@dataclass
class Clock:
    """The recording's clock, which the recorder's waits move."""

    now: float = float(T0)

    def __call__(self) -> float:
        return self.now


@dataclass
class StandIns:
    """Talos and the API server as the recorder reaches them, at `clock`, each refusing where told to."""

    clock: Clock
    #: Whether a node's source refuses at a moment: (node, source, seconds into the recording).
    refuses: Callable[[str, str, float], bool] = lambda _node, _source, _seconds: False
    #: The node an address answers as at a moment, where it is not the node the address was read for.
    answers_as: Callable[[str, float], str | None] = lambda _node, _seconds: None
    #: Every Talos read, as (node, path).
    reads: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def _seconds(self) -> float:
        return self.clock.now - T0

    def read(self, address: str, path: str) -> str:
        (node,) = [node for node in NODES if node.address == address]
        self.reads.append((node.name, path))
        if self.refuses(node.name, path, self._seconds()):
            raise Refused(f'{node.name} does not answer')
        if path == record.HOSTNAME:
            return f'{self.answers_as(node.name, self._seconds()) or node.name}\n'
        return proc_file(path, self._seconds())

    def get(self, path: str) -> bytes:
        (node,) = [node for node in NODES if cluster.etcd_metrics(node.name) == path]
        if self.refuses(node.name, record.ETCD, self._seconds()):
            raise Refused('the API server does not answer')
        return etcd_exposition(node, self._seconds()).encode()

    def post(self, path: str, body: bytes) -> None:
        raise AssertionError(f'the recorder posts nothing, and posted to {path}')


def _every_read(reads: Collection[Future[Any]], _timeout: float) -> None:
    """A round's wait that ends once every read has answered, under a stop-loss bound, not at the round's real seconds."""
    _, pending = concurrent.futures.wait(reads, timeout=STORE_TIMEOUT)
    assert not pending, f'{len(pending)} reads did not answer within {STORE_TIMEOUT:g}s'


def recorder(stand_ins: StandIns, *, every_read: bool = True) -> record.Recorder:
    """A recorder of `NODES` through `stand_ins`, whose rounds wait for every read where `every_read`, at the stand-ins' clock."""
    recording = record.Recorder(
        nodes=NODES, talos=stand_ins, api=stand_ins, keep=exposition.etcd_families(READINGS), clock=stand_ins.clock
    )
    if every_read:
        recording.settle = _every_read
    return recording


def recording(path: Path, span: dt.timedelta, stand_ins: StandIns) -> int:
    """`span` of rounds from `T0` appended to `path`; the number of rounds."""
    clock = stand_ins.clock
    clock.now = float(T0)
    end = T0 + span.total_seconds()

    def wait(seconds: float) -> bool:
        clock.now += seconds
        return clock.now > end

    with record.appending(path) as out:
        return record.record(recorder(stand_ins), out, wait=wait).rounds


def recorded_lines(path: Path) -> list[tuple[str, exposition.Recorded]]:
    with path.open() as text:
        return list(exposition.parse(text))


# -- The store and the API server ------------------------------------------------------


@dataclass(frozen=True)
class Store:
    """The running store, on the host port it listens at."""

    port: int

    def answer(self, method: str, path: str, body: bytes | None = None) -> tuple[int, bytes, str | None]:
        """The store's status, body and its type in answer to a request, whatever the status."""
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=STORE_TIMEOUT)
        try:
            connection.request(method, path, body=body)
            response = connection.getresponse()
            return response.status, response.read(), response.getheader('Content-Type')
        finally:
            connection.close()

    def request(self, method: str, path: str, body: bytes | None = None) -> bytes:
        status, answer, _ = self.answer(method, path, body)
        assert status < 300, f'{method} {path}: {status} {answer[:300]!r}'
        return answer

    def flushed(self) -> None:
        """What the store was written made searchable.

        A selector the store answered before the write can still be answered
        from its cache afterwards, until the store's own periodic reset, once
        the store had flushed the new series by itself before this call.
        `perf import` never asks a selector twice for that reason.
        """
        _ = self.request('POST', '/internal/force_flush')

    def indexed(self) -> None:
        """Every series the store was written made searchable by the store's own flusher, within `STORE_TIMEOUT`."""

        def unflushed() -> float:
            metrics = self.request('GET', '/metrics').decode().splitlines()
            (pending,) = [float(line.rsplit(' ', 1)[1]) for line in metrics if line.startswith(f'{PENDING_INDEX} ')]
            return pending

        _ = waiting.until(
            unflushed,
            'the store holds no index entry unflushed',
            within=STORE_TIMEOUT,
            holds=lambda pending: pending == 0,
        )

    def query(self, expr: str, at: float) -> list[dict[str, Any]]:
        answer = json.loads(self.request('GET', '/api/v1/query?' + urllib.parse.urlencode({'query': expr, 'time': at})))
        assert answer['status'] == 'success', answer
        return answer['data']['result']

    def value(self, expr: str, node: str, at: float) -> float:
        """The value of `expr` on `node` at `at`, out of a range query over the whole recording, as a dashboard asks."""
        query = {'query': expr, 'start': T0, 'end': T0 + SPAN.total_seconds(), 'step': 60}
        answer = json.loads(self.request('GET', '/api/v1/query_range?' + urllib.parse.urlencode(query)))
        assert answer['status'] == 'success', answer
        (row,) = [row for row in answer['data']['result'] if row['metric'].get('node') == node]
        (found,) = [float(value) for stamp, value in row['values'] if float(stamp) == at]
        return found

    def times(self, selector: str) -> list[int]:
        """The time of every sample of `selector`, in milliseconds, repeats kept."""
        query = urllib.parse.urlencode({'match[]': selector, 'start': T0 - 3600, 'end': T0 + 3 * 3600})
        rows = self.request('GET', f'/api/v1/export?{query}').decode().splitlines()
        return sorted(at for row in rows if row.strip() for at in json.loads(row)['timestamps'])


def _listening(pid: int) -> int:
    """The port the process `pid` listens at once it does, within `STORE_TIMEOUT`."""
    process = psutil.Process(pid)

    def ports() -> list[int]:
        return [held.laddr.port for held in process.net_connections(kind='tcp') if held.status == psutil.CONN_LISTEN]

    return waiting.until(ports, 'the store listens', within=STORE_TIMEOUT)[0]


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole `k8s-base` program against a `physical` that has published every output."""
    return await applied()


@pytest.fixture(scope='module')
def binary(applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The store's binary, read out of the image the declared history store names."""
    pin = image_busybox.history_store_pin(applied.monitor, VERSIONS_CONFIG)
    return image_busybox.copied(pin, BINARY, image_busybox.cache_directory(request.config, tmp_path_factory))


@contextlib.contextmanager
def history_store(binary: Path, data: Path, flags: Sequence[str] = ()) -> Generator[Store]:
    """A history store, empty, keeping its data under `data`, on a port it picked, run with `flags` besides its own; stopped when the block ends."""
    argv = [
        str(binary),
        '-httpListenAddr=127.0.0.1:0',
        f'-storageDataPath={data}',
        f'-retentionPeriod={conventions.duration(conventions.HISTORY_RETENTION)}',
        '-search.disableCache',
        '-loggerLevel=ERROR',
        *flags,
    ]
    with process_sessions.started(argv, stdout=process_sessions.DEVNULL, stderr=process_sessions.DEVNULL) as running:
        served = Store(_listening(running.pid))

        def health() -> tuple[int, bytes] | OSError:
            try:
                status, answer, _ = served.answer('GET', '/health')
            except OSError as error:
                return error
            return status, answer

        _ = waiting.until(
            health,
            'the store answers /health with OK',
            within=STORE_TIMEOUT,
            holds=lambda answer: answer == (http.HTTPStatus.OK, b'OK'),
        )
        yield served


@pytest.fixture(scope='module')
def one_store(binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    """The history store the cases use in turn, through `store`."""
    with history_store(binary, tmp_path_factory.mktemp('store') / 'data') as served:
        yield served


@pytest.fixture
def store(one_store: Store) -> Store:
    """A history store that holds nothing: the module's, with every series an earlier case wrote deleted.

    A series written again after its deletion is a new one to the store, which
    shares no sample with the deleted one.
    """
    every = urllib.parse.urlencode({'match[]': '{__name__!=""}'})
    _ = one_store.request('POST', f'/api/v1/admin/tsdb/delete_series?{every}')
    held = one_store.request('GET', f'/api/v1/export?{every}&start=0')
    assert held == b'', f'the emptied store holds {held[:300]!r}'
    return one_store


#: vmagent as the API server finds it: its Service, by the operator's labels.
VMAGENT_SERVICE = 'vmagent-monitoring-victoria-metrics-k8s-stack'


@dataclass
class ApiServer:
    """A stand-in for the API server: the history store's service-proxy path, forwarded to `store` and answered as it answers, and vmagent."""

    store: Store
    #: What vmagent reports it holds queued, for each of its remote writes.
    pending: tuple[float, ...] = (0.0, 0.0)
    #: Whether the store's `n`th write, from 1, is refused.
    refuses_post: Callable[[int], bool] = lambda _n: False
    posts: int = 0
    refused: list[tuple[int, bytes]] = field(default_factory=list[tuple[int, bytes]])
    """Each answer of the store's it passed on with a status of 300 or more: the status, and the body."""
    server: http.server.ThreadingHTTPServer = field(init=False)

    def _vmagent(self, path: str) -> bytes | None:
        namespace = conventions.MONITORING_NAMESPACE
        if path == f'/api/v1/namespaces/{namespace}/services?labelSelector=app.kubernetes.io%2Fname%3Dvmagent':
            service = {'metadata': {'name': VMAGENT_SERVICE}, 'spec': {'ports': [{'name': 'http', 'port': 8429}]}}
            return json.dumps({'kind': 'ServiceList', 'items': [service]}).encode()
        if path == f'/api/v1/namespaces/{namespace}/services/{VMAGENT_SERVICE}:8429/proxy/metrics':
            return ''.join(
                f'vmagent_remotewrite_pending_data_bytes{{path="/q/{index}",url="{index + 1}:secret-url"}} {value:g}\n'
                for index, value in enumerate(self.pending)
            ).encode()
        return None

    def __post_init__(self) -> None:
        stand_in, prefix = self, cluster.history('')

        class Proxy(http.server.BaseHTTPRequestHandler):
            def _body(self) -> bytes | None:
                # `kubectl create --raw -f -` streams its file, chunked.
                if self.headers.get('Transfer-Encoding', '').lower() != 'chunked':
                    length = int(self.headers.get('Content-Length') or 0)
                    return self.rfile.read(length) if length else None
                chunks: list[bytes] = []
                while size := int(self.rfile.readline().split(b';')[0], 16):
                    chunks.append(self.rfile.read(size))
                    _ = self.rfile.readline()
                _ = self.rfile.readline()
                return b''.join(chunks)

            def _answer(self, status: int, answer: bytes, kind: str | None = None) -> None:
                self.send_response(status)
                if kind is not None:
                    self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                _ = self.wfile.write(answer)

            def _forward(self) -> None:
                body = self._body()
                vmagent = stand_in._vmagent(self.path)
                if vmagent is not None:
                    self._answer(200, vmagent)
                    return
                if not self.path.startswith(f'{prefix}/'):
                    self._answer(404, f'no route to {self.path}'.encode())
                    return
                if self.command == 'POST':
                    stand_in.posts += 1
                    if stand_in.refuses_post(stand_in.posts):
                        self._answer(503, b'the service is unavailable')
                        return
                status, answer, kind = stand_in.store.answer(self.command, self.path.removeprefix(prefix), body)
                if status >= 300:
                    stand_in.refused.append((status, answer))
                self._answer(status, answer, kind)

            do_GET = _forward
            do_POST = _forward

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's own name
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Proxy)

    def kubeconfig(self, into: Path) -> Path:
        server = f'http://127.0.0.1:{self.server.server_address[1]}'
        config: dict[str, Any] = {
            'apiVersion': 'v1',
            'kind': 'Config',
            'clusters': [{'name': 'stand-in', 'cluster': {'server': server}}],
            'users': [{'name': 'stand-in', 'user': {}}],
            'contexts': [{'name': 'stand-in', 'context': {'cluster': 'stand-in', 'user': 'stand-in'}}],
            'current-context': 'stand-in',
        }
        _ = into.write_text(json.dumps(config))
        return into


@contextlib.contextmanager
def serving(store: Store) -> Generator[ApiServer]:
    """A stand-in API server in front of `store`, serving until the block ends."""
    stand_in = ApiServer(store)
    # `shutdown` waits for the loop's next poll, which is half a second apart by default.
    thread = threading.Thread(target=stand_in.server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield stand_in
    finally:
        stand_in.server.shutdown()
        stand_in.server.server_close()


@pytest.fixture
def server(store: Store) -> Iterator[ApiServer]:
    with serving(store) as stand_in:
        yield stand_in


def kubectl(server: ApiServer, directory: Path) -> cluster.Kubectl:
    """The real `kubectl`, reaching the store and vmagent through `server`, its kubeconfig written in `directory`."""
    return cluster.Kubectl(server.kubeconfig(directory / 'kubeconfig'), run=_sessioned, timeout=KUBECTL_TIMEOUT)


@pytest.fixture
def api(server: ApiServer, tmp_path: Path) -> cluster.Kubectl:
    return kubectl(server, tmp_path)


def _sessioned(argv: Sequence[str], *, stdin: bytes | None, timeout: float) -> bytes:
    """`cluster.run_command`'s contract, its command leading a session of its own (framework/testing.md §1.2)."""
    done = process_sessions.run(argv, input=stdin, timeout=timeout)
    if done.returncode != 0:
        raise Refused(f'`{argv[0]}` exited {done.returncode}: {done.stderr.decode().strip()}')
    return done.stdout


def _scraped(store: Store, node: cluster.Node) -> None:
    """The cluster's own scrape of `node`'s etcd and node exporter over its stretch, as vmagent writes it."""
    step = int(SCRAPE_INTERVAL.total_seconds())
    keep = exposition.etcd_families(READINGS)
    source = f'{exposition.SOURCE_LABEL}="{exposition.SOURCE}"'
    lines: list[str] = []
    for seconds in range(SCRAPED, SCRAPED_UNTIL + 1, step):
        if seconds in MISSED:
            continue
        at_ms = (T0 + seconds) * 1000
        etcd = exposition.etcd_lines(etcd_exposition(node, seconds), keep=keep, node=node.name, at_ms=at_ms)
        lines.extend(text.replace(source, f'instance="{node.address}:2381"') for text in etcd)
        lines.append(f'node_load1{{job="{NODE_EXPORTER_JOB}",node="{node.name}",pod="node-exporter-x"}} 0.5 {at_ms}')
    _ = store.request('POST', '/api/v1/import/prometheus', '\n'.join(lines).encode())
    store.flushed()


def _reading(name: str, window: dt.timedelta | None = None) -> Reading:
    (found,) = [r for r in READINGS if r.name == name and (window is None or r.window == window)]
    return found


def _budgeted(name: str, budget: Budget) -> Reading:
    """The reading named `name`, bounded by `budget`: how the gate judges a budget of that shape over its series."""
    return dataclasses.replace(_reading(name), budget=budget)


# -- What the recorder reads -----------------------------------------------------------


@pytest.mark.parametrize(
    ('path', 'expected'),
    [
        (
            '/proc/pressure/io',
            {
                ('node_pressure_io_waiting_seconds_total', ()): IO_WAITING * 100,
                ('node_pressure_io_stalled_seconds_total', ()): IO_WAITING * 20,
            },
        ),
        ('/proc/pressure/cpu', {('node_pressure_cpu_waiting_seconds_total', ()): CPU_WAITING * 100}),
        (
            '/proc/meminfo',
            {
                ('node_memory_MemTotal_bytes', ()): 8000000 * 1024,
                ('node_memory_MemAvailable_bytes', ()): 4000000 * 1024,
                ('node_memory_Dirty_bytes', ()): 120 * 1024,
                ('node_memory_Writeback_bytes', ()): 0,
            },
        ),
    ],
    ids=['psi-some-and-full', 'psi-some-only', 'meminfo'],
)
def test_a_proc_file_reads_as_the_node_exporter_names_it_in_its_units(
    path: str, expected: dict[tuple[str, tuple[tuple[str, str], ...]], float]
) -> None:
    """A pressure total is microseconds and a memory figure kibibytes; a CPU with no `full` line has no stalled series."""
    samples = procfs.FILES[path](proc_file(path, 100))
    assert {(sample.name, sample.labels): sample.value for sample in samples} == pytest.approx(expected)


def test_a_disk_is_read_whole_and_its_partitions_and_loop_devices_are_not() -> None:
    """Sectors are 512 bytes and times milliseconds; `sda4` and `loop0` are left out as the node exporter leaves them."""
    samples = procfs.diskstats(proc_file('/proc/diskstats', 10))
    assert {value for sample in samples for _, value in sample.labels} == {'sda'}
    read = {sample.name: sample.value for sample in samples}
    writes = WRITES * 10
    assert read['node_disk_writes_completed_total'] == writes
    assert read['node_disk_written_bytes_total'] == writes * SECTORS_PER_WRITE * 512
    assert read['node_disk_write_time_seconds_total'] == pytest.approx(writes * 2 / 1000)
    assert read['node_disk_io_time_weighted_seconds_total'] == pytest.approx(writes * 3 / 1000)


def test_every_series_the_recorder_writes_is_one_the_history_keeps(tmp_path: Path) -> None:
    """The import writes past vmagent's relabeling, so the recorder keeps to the class the relabeling keeps."""
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(seconds=10), StandIns(Clock()))
    keep, drop = stores.history_relabeling()
    written = {(recorded.job, text.split('{', 1)[0]) for text, recorded in recorded_lines(path)}
    assert written
    outside = sorted(
        (job, name)
        for job, name in written
        if not re.fullmatch(keep['regex'], f'{job};{name}') or re.fullmatch(drop['regex'], name)
    )
    assert not outside, f'the history store does not keep {outside}'


# -- Recording -------------------------------------------------------------------------


def _since_t0(read: Sequence[exposition.Recorded], node: str, job: str) -> set[float]:
    return {(r.at_ms - T0 * 1000) / 1000 for r in read if r.node == node and r.job == job}


def test_a_source_that_does_not_answer_costs_its_rounds_and_is_logged_once_each_way(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """etcd before the API answers, and a node's files while it is away, are missing from those rounds alone."""
    api_up, away = 12.0, (20.0, 32.0)

    def refuses(node: str, source: str, seconds: float) -> bool:
        if source == record.ETCD:
            return seconds < api_up
        return node == 'cp3' and away[0] <= seconds < away[1]

    path = tmp_path / 'recording'
    with caplog.at_level(logging.INFO, logger=record.__name__):
        rounds = recording(path, dt.timedelta(seconds=45), StandIns(Clock(), refuses))
    assert rounds == 10
    read = [recorded for _, recorded in recorded_lines(path)]
    rounds_at = {5.0 * index for index in range(rounds)}
    for node in NODES:
        assert _since_t0(read, node.name, ETCD_JOB) == {at for at in rounds_at if at >= api_up}
        missing: set[float] = {at for at in rounds_at if away[0] <= at < away[1]} if node.name == 'cp3' else set()
        assert _since_t0(read, node.name, NODE_EXPORTER_JOB) == rounds_at - missing
    logged = [entry.getMessage() for entry in caplog.records]
    assert sum(line.startswith('files on cp3 is not recorded') for line in logged) == 1
    assert sum(line.startswith('files on cp3 is recorded again') for line in logged) == 1
    assert sum(line.startswith('etcd on cp1 is not recorded') for line in logged) == 1


def test_an_address_that_answers_as_another_node_has_its_files_left_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """cp3's address answering as cp1 records none of its files under cp3; its etcd, read by name, is recorded."""
    reused = (10.0, 25.0)

    def answers_as(node: str, seconds: float) -> str | None:
        return 'cp1' if node == 'cp3' and reused[0] <= seconds < reused[1] else None

    path = tmp_path / 'recording'
    with caplog.at_level(logging.INFO, logger=record.__name__):
        rounds = recording(path, dt.timedelta(seconds=35), StandIns(Clock(), answers_as=answers_as))
    read = [recorded for _, recorded in recorded_lines(path)]
    rounds_at = {5.0 * index for index in range(rounds)}
    assert _since_t0(read, 'cp3', NODE_EXPORTER_JOB) == {at for at in rounds_at if not reused[0] <= at < reused[1]}
    assert _since_t0(read, 'cp3', ETCD_JOB) == rounds_at
    assert _since_t0(read, 'cp1', NODE_EXPORTER_JOB) == rounds_at
    logged = [entry.getMessage() for entry in caplog.records]
    assert (
        sum(
            line.startswith("hostname on cp3 is not recorded until this ends: 10.0.0.13 answers as 'cp1'")
            for line in logged
        )
        == 1
    )


def test_a_read_that_hangs_costs_its_own_rounds_and_every_other_keeps_its_cadence(tmp_path: Path) -> None:
    """cp3's files hang across three rounds: they are read once, every other read every round, and theirs land late."""
    released = threading.Event()
    stand_ins = StandIns(Clock())
    hung = threading.Event()

    class Hanging(StandIns):
        def read(self, address: str, path: str) -> str:
            if address == NODES[2].address and path == record.HOSTNAME and not released.is_set():
                hung.set()
                assert released.wait(timeout=STORE_TIMEOUT), 'never released'
            return super().read(address, path)

    hanging = Hanging(stand_ins.clock)
    reading = recorder(hanging, every_read=False)
    path = tmp_path / 'recording'
    recorded = record.Recorded()
    with path.open('a') as out, ThreadPoolExecutor(max_workers=8) as pool:
        for _ in range(3):
            reading.start(pool)
            assert hung.wait(timeout=STORE_TIMEOUT)
            for (node, _source), future in list(reading.under_way.items()):
                if node != 'cp3' or _source != record.FILES:
                    _ = future.result(timeout=STORE_TIMEOUT)
            reading.collect(out, recorded, timeout=0)
            hanging.clock.now += 5
        released.set()
        _ = reading.under_way[('cp3', record.FILES)].result(timeout=STORE_TIMEOUT)
        reading.collect(out, recorded, timeout=0)
    read = [recorded for _, recorded in recorded_lines(path)]
    assert _since_t0(read, 'cp1', ETCD_JOB) == {0.0, 5.0, 10.0}
    assert _since_t0(read, 'cp1', NODE_EXPORTER_JOB) == {0.0, 5.0, 10.0}
    assert sum(1 for node, path_read in hanging.reads if node == 'cp3' and path_read == record.HOSTNAME) == 1
    assert _since_t0(read, 'cp3', NODE_EXPORTER_JOB) == {15.0}


def test_a_round_ends_by_the_wait_it_is_given_and_by_no_real_second(tmp_path: Path) -> None:
    """A source that answers only once the round waits by the `settle` it was given: every round is whole.

    The rounds are no real time apart, so one that waited by the real clock
    would end before that source answered, and lose its samples.
    """
    clock, waited_for = Clock(), threading.Event()
    end = T0 + 30

    class Late(StandIns):
        def get(self, path: str) -> bytes:
            assert waited_for.wait(timeout=STORE_TIMEOUT), 'the round never waited by the `settle` it was given'
            return super().get(path)

    def settle(reads: Collection[Future[Any]], timeout: float) -> None:
        waited_for.set()
        _every_read(reads, timeout)
        waited_for.clear()

    def wait(_seconds: float) -> bool:
        clock.now += record.INTERVAL.total_seconds()
        return clock.now > end

    late = recorder(Late(clock))
    late.settle = settle
    path = tmp_path / 'recording'
    with record.appending(path) as out:
        rounds = record.record(late, out, wait=wait, interval=dt.timedelta(0)).rounds
    read = [recorded for _, recorded in recorded_lines(path)]
    rounds_at = {record.INTERVAL.total_seconds() * index for index in range(rounds)}
    for node in NODES:
        assert _since_t0(read, node.name, ETCD_JOB) == rounds_at


def test_a_line_cut_off_by_a_killed_recorder_is_skipped_and_dropped_before_the_next_round(
    tmp_path: Path,
) -> None:
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(seconds=5), StandIns(Clock()))
    whole = len(recorded_lines(path))
    with path.open('a') as out:
        _ = out.write('node_load1{job="node-exporter",node="cp1",sou')
    assert len(recorded_lines(path)) == whole
    _ = recording(path, dt.timedelta(seconds=5), StandIns(Clock()))
    assert len(recorded_lines(path)) == 2 * whole


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The checkout `physical` is read from: the case's own, which the manual-run preflight passes wherever the case runs."""
    monkeypatch.setattr(pulumi_cli, 'project_dir', lambda: tmp_path)
    return tmp_path


@pytest.mark.usefixtures('checkout')
def test_the_control_planes_are_physicals_addresses_read_under_its_own_passphrase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`node_private_ips`, read in the environment `ci-stack physical` is given, never the stack passphrase."""
    monkeypatch.setenv('PULUMI_CONFIG_PASSPHRASE', 'the stack passphrase')
    monkeypatch.setenv('PULUMI_CONFIG_PASSPHRASE_FILE', '/elsewhere/passphrase')
    monkeypatch.setenv('PULUMI_BACKEND_URL', 'postgres://operator@192.0.2.10:5432/pulumi_state')
    monkeypatch.setenv('HELM_REPOSITORY_CONFIG', '/caller/repositories.yaml')
    seen: list[tuple[list[str], Mapping[str, str]]] = []

    def pulumi(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        del cwd, stdin
        seen.append((list(args), env))
        return json.dumps({'cp2': '10.0.0.12', 'cp1': '10.0.0.11'})

    assert cluster.control_planes(pulumi, physical=lambda: 'physicals-own-passphrase', require_main=lambda _: None) == [
        cluster.Node('cp1', '10.0.0.11'),
        cluster.Node('cp2', '10.0.0.12'),
    ]
    ((args, env),) = seen
    assert args[:3] == ['stack', 'output', conventions.PHYSICAL_OUTPUTS.node_private_ips]
    assert args[args.index('--stack') + 1] == stack_environment.PHYSICAL_STACK
    assert env['PULUMI_CONFIG_PASSPHRASE'] == 'physicals-own-passphrase'
    assert 'PULUMI_CONFIG_PASSPHRASE_FILE' not in env
    assert env['PULUMI_BACKEND_URL'] == 'postgres://operator@192.0.2.10:5432/pulumi_state'
    assert {name for name in env if name.startswith(manual_run.HELM_STEERING)} == set(manual_run.HELM_HOMES)


def test_the_control_planes_are_read_only_from_a_working_copy_that_holds_the_forges_main(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('PULUMI_BACKEND_URL', 'postgres://operator@192.0.2.10:5432/pulumi_state')
    read: list[Sequence[str]] = []
    checked: list[Path] = []

    def pulumi(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        del cwd, env, stdin
        read.append(args)
        return json.dumps({'cp1': '10.0.0.11'})

    def behind(checkout: Path) -> None:
        checked.append(checkout)
        raise manual_run.CheckRefused("the forge's main moved")

    with pytest.raises(manual_run.CheckRefused):
        _ = cluster.control_planes(pulumi, physical=lambda: 'physicals-own-passphrase', require_main=behind)

    assert checked == [checkout]
    assert read == []


def test_the_control_planes_are_read_only_from_a_checkout_the_manual_run_preflight_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / 'kluster' / '.claude' / 'workspaces' / 'w'
    monkeypatch.setattr(pulumi_cli, 'project_dir', lambda: workspace)
    monkeypatch.setenv('PULUMI_BACKEND_URL', 'postgres://operator@192.0.2.10:5432/pulumi_state')
    read: list[Sequence[str]] = []

    def pulumi(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        del cwd, env, stdin
        read.append(args)
        return json.dumps({'cp1': '10.0.0.11'})

    with pytest.raises(manual_run.CheckRefused, match=r'under a \.claude/ directory'):
        _ = cluster.control_planes(pulumi, physical=lambda: 'physicals-own-passphrase', require_main=lambda _: None)

    assert read == []


@pytest.mark.parametrize(
    ('output', 'refused'),
    [({'cp1': 'not an address'}, stack_addresses.UnusableAddressOutput), ({}, stack_addresses.UnusableAddressOutput)],
    ids=['not-an-address', 'empty'],
)
@pytest.mark.usefixtures('checkout')
def test_an_output_that_holds_no_control_plane_to_record_is_refused(
    output: dict[str, str], refused: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('PULUMI_BACKEND_URL', 'postgres://operator@192.0.2.10:5432/pulumi_state')

    def pulumi(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        del args, cwd, env, stdin
        return json.dumps(output)

    with pytest.raises(refused):
        _ = cluster.control_planes(pulumi, physical=lambda: 'physicals-own-passphrase', require_main=lambda _: None)


# -- Importing -------------------------------------------------------------------------


def _fed(reading: Reading) -> bool:
    """Whether every series `reading` reads is one the design records: an etcd family it keeps, or a recorded file's."""
    etcd = exposition.etcd_families(READINGS)
    return all(
        # `up` is what vmagent writes of a scrape, which no exporter serves.
        selector.metric != 'up'
        and selector.jobs is not None
        and (
            (ETCD_JOB in selector.jobs and selector.metric in etcd)
            or (NODE_EXPORTER_JOB in selector.jobs and RECORDED_FILES_FAMILIES.fullmatch(selector.metric) is not None)
        )
        for selector in selectors(reading.expr)
    )


def test_a_recorded_period_is_read_by_every_reading_of_what_the_design_records(
    store: Store, api: cluster.Kubectl, tmp_path: Path
) -> None:
    """Each reading of the recorded files and of etcd, from its own expression, has a series on every control plane, and a rate reads as the rate its counter grew at.

    A reading of the cluster as a whole, with no node, has its one series.
    """
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(minutes=20), StandIns(Clock()))
    _ = history.import_file(path, api)
    store.flushed()
    fed = [reading for reading in READINGS if _fed(reading)]
    found = {
        reading.name: sorted({str(row['metric'].get('node', '-')) for row in store.query(reading.expr, READ_AT)})
        for reading in fed
    }
    nodes = sorted(node.name for node in NODES)
    expected = {reading.name: nodes if 'node' in reading.per else ['-'] for reading in fed}
    assert {name: on for name, on in found.items() if on != expected[name]} == {}

    pressure = _reading('node_cpu_pressure_some', dt.timedelta(minutes=10))
    values = {str(row['metric']['node']): float(row['value'][1]) for row in store.query(pressure.expr, READ_AT)}
    assert values == pytest.approx(dict.fromkeys(nodes, CPU_WAITING))


@dataclass(frozen=True)
class Seamed:
    """A recording of `SPAN` imported over the cluster's own scrape of cp1, into `store`, then imported again."""

    store: Store
    imported: history.Imported
    again: history.Imported


@pytest.fixture(scope='module')
def seamed(binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Seamed]:
    """One store for every case that reads it, each of which only reads.

    Both imports run here, before any case reads, so no case writes to what
    the others read, whichever worker and order the cases run in.
    """
    directory = tmp_path_factory.mktemp('seamed')
    with history_store(binary, directory / 'store') as store, serving(store) as server:
        api = kubectl(server, directory)
        _scraped(store, NODES[0])
        path = directory / 'recording'
        _ = recording(path, SPAN, StandIns(Clock()))
        imported = history.import_file(path, api)
        store.flushed()
        again = history.import_file(path, api)
        yield Seamed(store, imported, again)


@pytest.mark.parametrize('minutes', [21, 26, 27, 31, 33])
def test_a_count_by_increase_reads_true_across_the_seams_and_a_missed_scrape(seamed: Seamed, minutes: int) -> None:
    """Five slow fsyncs in every five minutes: where the stretch starts, across its missed scrapes, where it ends."""
    over = _reading('etcd_wal_fsyncs_over_1s')
    assert seamed.store.value(over.expr, 'cp1', T0 + minutes * 60) == pytest.approx(5)


@pytest.mark.parametrize('minutes', [22, 28, 34])
def test_a_count_by_changes_reads_the_leader_change_just_before_the_stretch(seamed: Seamed, minutes: int) -> None:
    changes = _reading('etcd_leader_changes')
    assert seamed.store.value(changes.expr, 'cp1', T0 + minutes * 60) == pytest.approx(1)


def test_the_import_leaves_out_the_stretch_and_writes_each_region_as_a_series_of_its_own(seamed: Seamed) -> None:
    """cp1's recording stops within a round of the stretch and resumes after it under a new label; a second import writes nothing."""
    store, imported = seamed.store, seamed.imported
    labels = exposition.SOURCE_LABEL, exposition.SOURCE
    regions = {
        json.loads(row)['metric'][exposition.REGION_LABEL]
        for row in store.request(
            'GET',
            '/api/v1/export?'
            + urllib.parse.urlencode(
                {'match[]': f'node_load1{{node="cp1",{labels[0]}="{labels[1]}"}}', 'start': T0 - 60}
            ),
        )
        .decode()
        .splitlines()
        if row.strip()
    }
    assert len(regions) == 2
    round_ms = int(record.INTERVAL.total_seconds() * 1000)
    for job, probe in history.PROBES.items():
        written = store.times(f'{probe}{{job="{job}",node="cp1",{labels[0]}="{labels[1]}"}}')
        before = [at for at in written if at < (T0 + SCRAPED) * 1000]
        after = [at for at in written if at > (T0 + SCRAPED_UNTIL) * 1000]
        assert (T0 + SCRAPED) * 1000 - max(before) <= round_ms
        assert min(after) - (T0 + SCRAPED_UNTIL) * 1000 <= round_ms
        assert len(written) == len(before) + len(after)
    assert imported.scraped.get(('cp1', ETCD_JOB))
    assert not imported.scraped.get(('cp2', ETCD_JOB))
    assert seamed.again.written == {}


def test_an_import_cut_off_partway_writes_the_rest_when_run_again_but_for_at_most_a_round(
    store: Store, server: ApiServer, api: cluster.Kubectl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(minutes=2), StandIns(Clock()))
    monkeypatch.setattr(history, 'CHUNK', 500)
    server.refuses_post = lambda n: n == 3
    with pytest.raises(Refused):
        _ = history.import_file(path, api)
    store.flushed()
    _ = history.import_file(path, api)
    store.flushed()
    by_series: dict[str, set[int]] = {}
    for text, recorded in recorded_lines(path):
        by_series.setdefault(text.rsplit(' ', 2)[0], set()).add(recorded.at_ms)
    holes: list[int] = []
    for selector, recorded_at in by_series.items():
        stored = store.times(selector)
        assert len(stored) == len(set(stored)), f'{selector} written twice'
        missing = recorded_at - set(stored)
        if missing:
            holes.append(max(missing) - min(missing))
    assert holes, 'the cut-off import left no hole, so the case judges nothing'
    assert max(holes) <= history.ROUND.total_seconds() * 1000


def test_a_second_import_reads_what_the_first_wrote_where_the_store_flushed_it_by_itself(
    store: Store, api: cluster.Kubectl, tmp_path: Path
) -> None:
    """The first import asked the store for its samples before it wrote them; the second import is not answered from that."""
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(minutes=1), StandIns(Clock()))
    first = history.import_file(path, api)
    store.indexed()
    store.flushed()
    again = history.import_file(path, api)
    assert first.written
    assert again.written == {}


def test_an_import_refuses_while_vmagent_holds_data_queued_for_the_stores(
    store: Store, server: ApiServer, api: cluster.Kubectl, tmp_path: Path
) -> None:
    path = tmp_path / 'recording'
    _ = recording(path, dt.timedelta(seconds=30), StandIns(Clock()))
    server.pending = (0.0, float(64 * history.QUEUE_SLACK))
    with pytest.raises(Refused):
        _ = history.import_file(path, api)
    assert server.posts == 0


# -- Pods left unscheduled ---------------------------------------------------------------

#: Each pod kube-state-metrics reports, by name: the second from `T0` its
#: `PodScheduled` condition is first read, and the second it turns true.
#: `waiting` is unscheduled from the start for twenty minutes; `placed` is
#: scheduled seven minutes in; `late` is created eight minutes in, so the
#: reading's window at ten minutes starts before it, and it is scheduled
#: sixteen minutes in.
PODS: Mapping[str, tuple[int, int]] = {
    'waiting': (0, 20 * 60),
    'placed': (0, 7 * 60),
    'late': (8 * 60, 16 * 60),
}
#: How long kube-state-metrics is scraped for.
UNSCHEDULED_UNTIL = 35 * 60
#: The namespace the pods are in.
POD_NAMESPACE = 'apps'


def _scheduling(store: Store, pods: Mapping[str, tuple[int, int]]) -> None:
    """kube-state-metrics' scrapes of each pod's `PodScheduled` condition, as vmagent writes them."""
    step = int(SCRAPE_INTERVAL.total_seconds())
    lines: list[str] = []
    for pod, (created, scheduled) in pods.items():
        for seconds in range(created, UNSCHEDULED_UNTIL + 1, step):
            placed = seconds >= scheduled
            labels = f'job="{KUBE_STATE_METRICS_JOB}",namespace="{POD_NAMESPACE}",pod="{pod}",uid="uid-{pod}"'
            for condition, value in (('true', placed), ('false', not placed), ('unknown', False)):
                lines.append(
                    f'kube_pod_status_scheduled{{{labels},condition="{condition}"}} {int(value)} {(T0 + seconds) * 1000}'
                )
    _ = store.request('POST', '/api/v1/import/prometheus', '\n'.join(lines).encode())
    store.flushed()


def _unscheduled(store: Store, minutes: int) -> dict[str, float]:
    """`pods_unscheduled` at `minutes` from `T0`, by pod, `''` for the series that names none."""
    reading = _reading('pods_unscheduled')
    return {
        str(row['metric'].get('pod', '')): float(row['value'][1])
        for row in store.query(reading.expr, T0 + minutes * 60)
    }


@pytest.fixture
def scheduling(store: Store) -> Store:
    _scheduling(store, PODS)
    return store


def test_a_pod_unscheduled_at_every_sample_of_five_minutes_reads_1_and_one_scheduled_inside_them_is_not_read(
    scheduling: Store,
) -> None:
    """At ten minutes `waiting` has been unscheduled throughout; `placed` was scheduled at seven."""
    assert _unscheduled(scheduling, 10) == {'waiting': 1, '': 0}


def test_a_pod_created_inside_the_five_minutes_is_not_read_until_they_have_passed(scheduling: Store) -> None:
    """`late` is first read at eight minutes: not at ten, and at fourteen, unscheduled throughout, it reads 1."""
    assert 'late' not in _unscheduled(scheduling, 10)
    assert _unscheduled(scheduling, 14) == {'waiting': 1, 'late': 1, '': 0}


def test_with_every_pod_scheduled_the_reading_is_one_series_of_0(scheduling: Store) -> None:
    """At thirty minutes every pod has been scheduled for over five: a value, so a silent exporter reads as none."""
    assert _unscheduled(scheduling, 30) == {'': 0}


# -- The gate --------------------------------------------------------------------------
#
# Each case writes a scene into the store: every control plane's etcd and node
# exporter as the cluster's scrape writes them, every scrape interval, from
# counters that grow at known rates, OCI's throttle counts, and the record of
# each node's paths, a reading whose inputs the history does not keep. A case
# changes what one member reports over part of the scene, and the gate judges
# the scene's window through the stand-in API server. Where a case is about
# how the gate judges a budget of a shape the readings' own budgets do not
# take on a series the scene moves, it judges a reading of the scene under a
# budget of that shape (`_budgeted`).

#: Where the scene starts: twelve hours back, on an hour, inside the store's retention.
G0 = (int(time.time()) // 3600) * 3600 - 12 * 3600  # noqa: TID251 -- the date: the store's retention reads the real one

#: The scene's times, in minutes from `G0`: the baseline, the wave's window and
#: the peak it excludes, which leave two stretches, of 165 and 125 minutes, each
#: longer than the longest window a budget is read over.
BASELINE = (0, 70)
WINDOW = (100, 420)
EXCLUDED = (265, 295)

#: How long each WAL fsync takes, as the stand-ins' histograms hold it.
FSYNC = 0.003


@dataclass(frozen=True)
class Member:
    """What one control plane's exporters report, each over the scrape interval ending `seconds` into the scene."""

    fsync: Callable[[int], float] = lambda _s: FSYNC
    leader_changes: Callable[[int], int] = lambda _s: 0
    led: Callable[[int], int] = lambda _s: 1
    """Whether the member has a leader."""
    heartbeat_failures: Callable[[int], int] = lambda _s: 0
    connected: Callable[[int, str], int] = lambda _s, _peer: 1
    """Whether etcd holds its peer, by the peer's node, connected."""
    kubespan: Callable[[int], int | None] = lambda _s: 1
    """The record of the node's paths reachable, `None` where the history holds none."""
    cpu_waiting: Callable[[int], float] = lambda _s: 0.05
    io_waiting: Callable[[int], float] = lambda _s: 0.02
    memory_stalled: Callable[[int], float] = lambda _s: 0.0
    """The share of the time its API server waits for memory."""
    available: Callable[[int], float] = lambda _s: 4 * 2**30
    """The node's available memory, in bytes."""
    network: Callable[[int], float] = lambda _s: 1e6
    """Bytes per second each way on the node's bond."""
    etcd: Callable[[int], bool] = lambda _s: True
    """Whether etcd's listener is scraped."""
    answering: Callable[[int], bool] = lambda _s: True
    """Whether the node's API server answers its scrape."""
    exporter: Callable[[int], bool] = lambda _s: True
    """Whether the node exporter is scraped."""


@dataclass
class _Counters:
    """A member's counters, as the scene has grown them so far."""

    totals: dict[str, float] = field(default_factory=dict[str, float])

    def grow(self, name: str, by: float) -> float:
        self.totals[name] = self.totals.get(name, 0.0) + by
        return self.totals[name]


#: A sample of the scene: its name, its own labels, and its value.
type _Sample = tuple[str, str, float]


def _observed(counters: _Counters, name: str, count: float, duration: float, buckets: Sequence[float]) -> list[_Sample]:
    """A histogram's samples after `count` more observations of `duration` each."""
    total = counters.grow(f'{name}_count', count)
    return [
        *(
            (f'{name}_bucket', f'le="{bound:g}"', counters.grow(f'{name}{bound}', count if duration <= bound else 0))
            for bound in buckets
        ),
        (f'{name}_bucket', 'le="+Inf"', total),
        (f'{name}_sum', '', counters.grow(f'{name}_sum', count * duration)),
        (f'{name}_count', '', total),
    ]


def _line_of(sample: _Sample, leading: str, at_ms: int) -> str:
    name, own, value = sample
    return f'{name}{{{leading}{"," if own else ""}{own}}} {value:g} {at_ms}'


#: The cluster of the scene's one route, as Envoy names it.
ROUTE_CLUSTER = f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/app_web_8080'


#: The scene's pods, by name, each with whether it is unscheduled over the
#: scrape interval ending `seconds` into the scene: one scheduled throughout.
STEADY: Mapping[str, Callable[[int], bool]] = {'steady': lambda _s: False}


def scene(
    until: int,
    members: Mapping[str, Member] | None = None,
    pods: Mapping[str, Callable[[int], bool]] = STEADY,
    readings: Sequence[Reading] = READINGS,
) -> list[str]:
    """Every control plane's series and kube-state-metrics' of `pods`, from `G0` for `until` minutes, as vmagent writes them.

    Beside them, the workloads' series as a cluster at rest publishes them:
    one container that never restarts, one Deployment at its replicas, and
    an Envoy that counts no error of the gate's check and no request of one
    route; and the records of the routes' and the gate's check's time, whose
    inputs the history does not keep, at 0, as no request reads.

    Of all these, only the series `readings` read are written, by their
    metrics: most cases judge one reading, and a scene of seven hours holds
    some two hundred thousand samples.
    """
    read = frozenset(selector.metric for reading in readings for selector in selectors(reading.expr)) | {
        reading.record for reading in readings
    }
    members = members or {}
    step = int(SCRAPE_INTERVAL.total_seconds())
    fsyncs = FSYNCS * step
    kubespan = _reading('kubespan_paths_reachable').record
    lines: list[str] = []
    for node in NODES:
        member, counters = members.get(node.name, Member()), _Counters()
        own = f'server_id="{_member_id(node)}"'
        peers = [
            (peer.name, f'Local="{_member_id(node)}",Remote="{_member_id(peer)}"') for peer in NODES if peer != node
        ]
        for seconds in range(0, until * 60 + 1, step):
            etcd: list[_Sample] = [
                *_observed(counters, 'etcd_disk_wal_fsync_duration_seconds', fsyncs, member.fsync(seconds), BUCKETS),
                *_observed(counters, 'etcd_disk_backend_commit_duration_seconds', fsyncs / 10, 0.006, BUCKETS),
                *_observed(counters, 'etcd_server_apply_duration_seconds', fsyncs, 0.002, APPLY_BUCKETS),
                ('etcd_disk_wal_write_bytes_total', '', counters.grow('wal', 1000.0 * step)),
                ('etcd_server_leader_changes_seen_total', '', counters.grow('leader', member.leader_changes(seconds))),
                ('etcd_server_has_leader', '', member.led(seconds)),
                (
                    'etcd_server_heartbeat_send_failures_total',
                    '',
                    counters.grow('heartbeat', member.heartbeat_failures(seconds)),
                ),
                ('etcd_server_id', own, 1),
                *(('etcd_network_active_peers', labels, member.connected(seconds, peer)) for peer, labels in peers),
            ]
            exporter: list[_Sample] = [
                (
                    'node_pressure_cpu_waiting_seconds_total',
                    '',
                    counters.grow('cpu', member.cpu_waiting(seconds) * step),
                ),
                ('node_pressure_io_waiting_seconds_total', '', counters.grow('io', member.io_waiting(seconds) * step)),
                ('node_pressure_io_stalled_seconds_total', '', counters.grow('stalled', 0.001 * step)),
                ('node_memory_MemAvailable_bytes', '', member.available(seconds)),
                ('node_disk_writes_completed_total', 'device="sda"', counters.grow('writes', WRITES * step)),
                ('node_disk_written_bytes_total', 'device="sda"', counters.grow('written', WRITES * 8192 * step)),
                *(
                    (
                        f'node_network_{way}_bytes_total',
                        'device="bond0"',
                        counters.grow(way, member.network(seconds) * step),
                    )
                    for way in ('receive', 'transmit')
                ),
            ]
            stalled = (
                'container_pressure_memory_stalled_seconds_total',
                'namespace="kube-system",container="kube-apiserver"',
                counters.grow('memory', member.memory_stalled(seconds) * step),
            )
            at_ms = (G0 + seconds) * 1000
            at = f'node="{node.name}"'
            samples: list[tuple[str, _Sample]] = [(f'job="{KUBELET_JOB}",{at}', stalled)]
            if member.etcd(seconds):
                samples += ((f'job="{ETCD_JOB}",{at}', sample) for sample in etcd)
            if member.exporter(seconds):
                samples += ((f'job="{NODE_EXPORTER_JOB}",{at}', sample) for sample in exporter)
            server = f'job="{APISERVER_JOB}",instance="{node.name}:6443"'
            samples.append((server, ('up', '', int(member.answering(seconds)))))
            samples.append((at, (f'{conventions.OCI_BLOCKSTORE_METRICS}_VolumeThrottledIOs', 'volume="boot"', 0)))
            if (reachable := member.kubespan(seconds)) is not None:
                samples.append((at, (kubespan, '', reachable)))
            lines.extend(_line_of(sample, leading, at_ms) for leading, sample in samples if sample[0] in read)
    for pod, unscheduled in pods.items() if 'kube_pod_status_scheduled' in read else ():
        labels = f'job="{KUBE_STATE_METRICS_JOB}",namespace="{POD_NAMESPACE}",pod="{pod}",uid="uid-{pod}"'
        for seconds in range(0, until * 60 + 1, step):
            waiting = unscheduled(seconds)
            for condition, value in (('true', not waiting), ('false', waiting), ('unknown', False)):
                lines.append(
                    f'kube_pod_status_scheduled{{{labels},condition="{condition}"}} {int(value)} {(G0 + seconds) * 1000}'
                )
    ksm = f'job="{KUBE_STATE_METRICS_JOB}",namespace="{POD_NAMESPACE}"'
    at_rest = (
        f'kube_pod_container_status_restarts_total{{{ksm},pod="steady",container="app"}} 0',
        f'kube_deployment_spec_replicas{{{ksm},deployment="steady"}} 1',
        f'kube_deployment_status_replicas_ready{{{ksm},deployment="steady"}} 1',
        f'envoy_http_ext_authz_error{{job="{CILIUM_ENVOY_JOB}",envoy_http_conn_manager_prefix="ingress"}} 0',
        f'envoy_cluster_upstream_rq_total{{job="{CILIUM_ENVOY_JOB}",envoy_cluster_name="{ROUTE_CLUSTER}"}} 0',
        f'{_reading("route_seconds").record}{{envoy_cluster_name="{ROUTE_CLUSTER}"}} 0',
        f'{_reading("gate_check_seconds").record} 0',
    )
    kept = [line for line in at_rest if re.split(r'[{ ]', line, maxsplit=1)[0] in read]
    for seconds in range(0, until * 60 + 1, step):
        lines.extend(f'{line} {(G0 + seconds) * 1000}' for line in kept)
    return lines


def _written(store: Store, lines: Sequence[str]) -> None:
    for start in range(0, len(lines), 100_000):
        _ = store.request('POST', '/api/v1/import/prometheus', '\n'.join(lines[start : start + 100_000]).encode())
    store.flushed()


def _when(minutes: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(G0 + minutes * 60, dt.UTC)


def _span(minutes: tuple[int, int]) -> gate.Interval:
    return gate.Interval(_when(minutes[0]), _when(minutes[1]))


def _arguments(
    window: tuple[int, int] = WINDOW,
    exclude: Sequence[tuple[int, int]] = (EXCLUDED,),
    uplink_down: Sequence[tuple[int, int]] = (),
) -> gate.Arguments:
    return gate.Arguments(
        window=_span(window),
        exclude=tuple(_span(excluded) for excluded in exclude),
        baseline=_span(BASELINE),
        baseline_exclude=(),
        uplink_down=tuple(_span(spell) for spell in uplink_down),
    )


def _now(arguments: gate.Arguments) -> dt.datetime:
    """The earliest the gate judges `arguments`' window: once every series of it has landed."""
    return arguments.window.end + OCI_WINDOW


@dataclass(frozen=True)
class Proxied:
    """The API server's raw requests as `kubectl proxy` carries them, over HTTP to the stand-in, no process per call."""

    server: ApiServer

    def get(self, path: str) -> bytes:
        connection = http.client.HTTPConnection(
            '127.0.0.1', self.server.server.server_address[1], timeout=STORE_TIMEOUT
        )
        try:
            connection.request('GET', path)
            response = connection.getresponse()
            answer = response.read()
        finally:
            connection.close()
        if response.status != 200:
            raise cluster.Answered(path, response.status, answer)
        return answer

    def post(self, path: str, body: bytes) -> None:
        raise AssertionError(f'the gate posts nothing, and posted to {path}')


@pytest.fixture
def proxied(server: ApiServer) -> Proxied:
    return Proxied(server)


def _judged(
    store: Store,
    api: cluster.Api,
    members: Mapping[str, Member],
    window: tuple[int, int] = WINDOW,
    exclude: Sequence[tuple[int, int]] = (EXCLUDED,),
    pods: Mapping[str, Callable[[int], bool]] = STEADY,
    readings: Sequence[Reading] = READINGS,
    uplink_down: Sequence[tuple[int, int]] = (),
) -> gate.Judged:
    """The gate's run of `readings` over `window` less `exclude` and `uplink_down`, of a scene that runs past the window's end, `members` changed."""
    arguments = _arguments(window, exclude, uplink_down)
    _written(store, scene(window[1] + 5, members, pods, readings))
    return gate.judge(arguments, api, now=_now(arguments), readings=readings)


def _failed(judged: gate.Judged) -> set[tuple[str, str, gate.Verdict | None]]:
    return {(line.record, line.member, line.verdict) for line in judged.failed}


def _line(judged: gate.Judged, record: str, member: str) -> gate.Line:
    (found,) = [line for line in judged.lines if line.record == record and line.member == member]
    return found


def _between(start: float, end: float) -> Callable[[int], bool]:
    """Whether the scrape interval ending `seconds` into the scene lies in `start` to `end`, in minutes."""
    return lambda seconds: start * 60 < seconds <= end * 60


def test_the_printed_command_line_reads_back_as_the_run_it_records() -> None:
    """A wave's issue records the first line, and the next wave's baseline is read from it."""
    arguments = _arguments(uplink_down=(UPLINK_DOWN,))
    words = str(arguments).split()[2:]
    args = cli.build_parser().parse_args(['gate', *words])
    assert (args.window, tuple(args.exclude), tuple(args.uplink_down), args.baseline) == (
        arguments.window,
        arguments.exclude,
        arguments.uplink_down,
        arguments.baseline,
    )


def test_a_window_inside_every_budget_holds_through_kubectl_proxy_and_exits_0(
    store: Store, server: ApiServer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = _arguments()
    _written(store, scene(WINDOW[1] + 5))
    kubeconfig = server.kubeconfig(tmp_path / 'kubeconfig')
    assert cli.main(['--kubeconfig', str(kubeconfig), 'gate', *str(arguments).split()[2:]]) == cli.DONE
    assert capsys.readouterr().out.splitlines()[0] == str(arguments)


def test_one_control_planes_memory_under_its_budget_in_one_window_is_the_one_breach(
    store: Store, proxied: Proxied
) -> None:
    """The gate exits 3, and the one line it fails on is that reading on that member."""
    short = _between(150, 155)
    judged = _judged(store, proxied, {'cp2': Member(available=lambda s: 2**29 if short(s) else 4 * 2**30)})
    assert _failed(judged) == {(_reading('node_memory_available').record, 'node="cp2"', gate.Verdict.BREACHED)}
    arguments = _arguments()
    assert cli._gate(arguments, proxied, now=_now(arguments)) == cli.BREACHED  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(('start', 'end'), [(270, 290), (285, 295)], ids=['inside', 'at-the-edge'])
def test_a_peak_inside_an_exclusion_breaches_no_budget(store: Store, proxied: Proxied, start: int, end: int) -> None:
    """The API server's memory pressure at 50 % inside the excluded peak, and up to its end, where the windows after it reach back into it."""
    peak = _between(start, end)
    judged = _judged(store, proxied, {'cp1': Member(memory_stalled=lambda s: 0.5 if peak(s) else 0.0)})
    assert _failed(judged) == set()


def _leaderless(gone: Callable[[int], bool]) -> Member:
    return Member(led=lambda s: int(not gone(s)))


@pytest.mark.parametrize(
    ('lost', 'verdict'),
    [(('cp2',), gate.Verdict.HELD), (('cp1', 'cp2', 'cp3'), gate.Verdict.BREACHED)],
    ids=['one-member', 'every-member'],
)
def test_quorum_is_judged_through_an_excluded_peak(
    store: Store,
    proxied: Proxied,
    lost: Sequence[str],
    verdict: gate.Verdict,
) -> None:
    """Members without a leader for two minutes inside the excluded peak: one leaves a quorum, all of them have none, and the peak suspends neither.

    Where no member is read at all, a scrape interval is none of the window,
    so a silence of every member is no value rather than quorum lost (the
    uplink's case below).
    """
    gone = _between(275, 277)
    quorum = _reading('etcd_quorum')
    members = {node: _leaderless(gone) for node in lost}
    judged = _judged(store, proxied, members, readings=[quorum])
    assert _line(judged, quorum.record, '-').verdict is verdict


#: A spell of the home uplink down inside the window, outside its excluded
#: peak: ten minutes in which the scraper reads every API server's `up` as 0
#: and no member of etcd, longer than the quorum's window and a gap read across.
UPLINK_DOWN = (200, 210)


@pytest.mark.parametrize(
    ('recorded_as', 'verdicts'),
    [
        ('uplink-down', {'etcd_quorum': gate.Verdict.HELD, 'apiserver_answering': gate.Verdict.HELD}),
        ('peak', {'etcd_quorum': gate.Verdict.UNREAD, 'apiserver_answering': gate.Verdict.BREACHED}),
    ],
    ids=['uplink-down', 'peak'],
)
def test_the_control_planes_lines_leave_out_a_spell_of_the_uplink_down_and_read_through_a_peak(
    store: Store, proxied: Proxied, recorded_as: str, verdicts: Mapping[str, gate.Verdict]
) -> None:
    """The scraper's blind spell read as a spell of the uplink down decides nothing; read as a peak, it fails both lines."""
    blind = _between(*UPLINK_DOWN)
    members = {node.name: Member(etcd=lambda s: not blind(s), answering=lambda s: not blind(s)) for node in NODES}
    readings = [_reading(name) for name in verdicts]
    if recorded_as == 'uplink-down':
        judged = _judged(store, proxied, members, readings=readings, uplink_down=(UPLINK_DOWN,))
    else:
        judged = _judged(store, proxied, members, readings=readings, exclude=(EXCLUDED, UPLINK_DOWN))
    assert {reading.name: _line(judged, reading.record, '-').verdict for reading in readings} == verdicts


#: When each of three API servers misses its scrapes, in seconds from `T0`:
#: one at a time, and then every one of them at the same scrape.
UNANSWERED: Mapping[str, Callable[[int], bool]] = {
    'a': lambda s: 2 * 60 < s <= 4 * 60 or s == 14 * 60,
    'b': lambda s: 5 * 60 < s <= 7 * 60 or s == 14 * 60,
    'c': lambda s: 8 * 60 < s <= 10 * 60 or s == 14 * 60,
}


@pytest.mark.parametrize(('minutes', 'expected'), [(12, 1.0), (16, 0.0), (20, 1.0)])
def test_an_api_server_answers_while_any_one_of_them_does(store: Store, minutes: int, expected: float) -> None:
    """Each server misses scrapes of its own and the reading holds; the five minutes that hold the one scrape none answered read 0."""
    step = int(SCRAPE_INTERVAL.total_seconds())
    lines = [
        f'up{{job="{APISERVER_JOB}",instance="{server}"}} {int(not down(seconds))} {(T0 + seconds) * 1000}'
        for server, down in UNANSWERED.items()
        for seconds in range(0, 20 * 60 + 1, step)
    ]
    _written(store, lines)
    (row,) = store.query(_reading('apiserver_answering').expr, T0 + minutes * 60)
    assert float(row['value'][1]) == expected


#: A budget of none of what a reading counts over the whole of each stretch.
NONE_OVER_THE_WHOLE = Budget(limit=0, bound=Bound.AT_MOST, stated='none', source=Citation('-', '-'), over=Over.WHOLE)

#: A budget of none of what a reading counts in every one of its windows.
NONE_IN_EVERY = Budget(limit=0, bound=Bound.AT_MOST, stated='none', source=Citation('-', '-'))


def test_a_count_inside_a_scrape_gap_longer_than_its_window_is_counted_over_the_whole(
    store: Store, proxied: Proxied
) -> None:
    """etcd unscraped for twenty minutes, across a leader change: the increase over the stretch spans the gap."""
    gap, changed = _between(120, 140), _between(129.5, 130)
    member = Member(leader_changes=lambda s: int(changed(s)), etcd=lambda s: not gap(s))
    changes = _budgeted('etcd_leader_changes', NONE_OVER_THE_WHOLE)
    fsync = _budgeted('etcd_wal_fsyncs_over_1s', NONE_IN_EVERY)
    judged = _judged(store, proxied, {'cp3': member}, readings=[changes, fsync])
    assert _line(judged, changes.record, 'node="cp3"').verdict is gate.Verdict.BREACHED
    # A reading of every window of its own has no value inside the gap, which a member down reads as.
    every = _line(judged, fsync.record, 'node="cp3"')
    assert every.verdict is gate.Verdict.UNREAD
    assert every.value.unread
    assert all(_when(120) <= gap.start and gap.end <= _when(140 + 5) for gap in every.value.unread)


def test_a_stretch_whose_counter_was_not_read_at_its_start_is_unread_over_that_stretch(
    store: Store, proxied: Proxied
) -> None:
    """etcd unscraped from 90 to 110, across the window's start at 100: its count over the first stretch has no value."""
    gap = _between(90, 110)
    changes = _budgeted('etcd_leader_changes', NONE_OVER_THE_WHOLE)
    judged = _judged(store, proxied, {'cp1': Member(etcd=lambda s: not gap(s))}, readings=[changes])
    line = _line(judged, changes.record, 'node="cp1"')
    assert line.verdict is gate.Verdict.UNREAD
    assert line.value.unread == (_span((WINDOW[0], EXCLUDED[0])),)


#: A glitch of the shape rule 6 gives one: spells of up to ten minutes, two hours apart.
GLITCH = Glitch(lasting=dt.timedelta(minutes=10), apart=dt.timedelta(hours=2), stated='-')

#: A budget that holds a path up or a peer connected, past `GLITCH`.
HELD_UP = Budget(limit=1, bound=Bound.AT_LEAST, stated='-', source=Citation('-', '-'), glitch=GLITCH)


def _glitch(name: str) -> tuple[Reading, Glitch]:
    """The reading named `name`, held to `HELD_UP` where it reads a path or a peer and to none past `GLITCH` otherwise."""
    held = HELD_UP if name in ('kubespan_paths_reachable', 'etcd_active_peers') else None
    budget = held or dataclasses.replace(NONE_IN_EVERY, glitch=GLITCH)
    reading = _budgeted(name, budget)
    assert reading.budget is not None
    assert reading.budget.glitch is not None
    return reading, reading.budget.glitch


def _minutes(span: dt.timedelta) -> float:
    return span.total_seconds() / 60


@pytest.mark.parametrize(
    ('beyond', 'verdict'),
    [(dt.timedelta(0), gate.Verdict.HELD), (SCRAPE_INTERVAL, gate.Verdict.BREACHED)],
    ids=['at-lasting', 'longer'],
)
def test_a_heartbeat_burst_is_a_glitch_up_to_its_length(
    store: Store, proxied: Proxied, beyond: dt.timedelta, verdict: gate.Verdict
) -> None:
    """Failures at every scrape from the first to the last of a burst read as one spell of the burst plus the window.

    A spell is the glitch's `lasting` where the burst is that less the
    reading's window, which passes, and the burst here is that or a scrape
    longer.
    """
    reading, glitch = _glitch('etcd_heartbeat_send_failures')
    burst = glitch.lasting - reading.window + beyond
    first = 150 * 60
    failing = Member(heartbeat_failures=lambda s: int(first <= s <= first + burst.total_seconds()))
    line = _line(_judged(store, proxied, {'cp2': failing}, readings=[reading]), reading.record, 'node="cp2"')
    assert line.verdict is verdict
    (spell,) = line.value.spells
    assert spell == gate.Interval(_when(first / 60), _when(first / 60 + _minutes(burst + reading.window)))
    assert line.value.broken == (spell if verdict is gate.Verdict.BREACHED else None)


#: When the first of two glitches below starts, in minutes, inside the window's first stretch.
FIRST_GLITCH = 110


@pytest.mark.parametrize(
    ('member', 'later', 'verdict'),
    [
        ('kubespan', -5, gate.Verdict.BREACHED),
        ('kubespan', 0, gate.Verdict.HELD),
        ('kubespan', 5, gate.Verdict.HELD),
        ('peers', -5, gate.Verdict.BREACHED),
    ],
    ids=['two-losses-sooner', 'two-losses-at-apart', 'two-losses-later', 'one-peer-then-another-sooner'],
)
def test_a_second_spell_sooner_than_the_glitch_s_apart_is_a_repeat(
    store: Store, proxied: Proxied, member: str, later: int, verdict: gate.Verdict
) -> None:
    """Two losses of a minute on cp1, starting `apart` apart, or five minutes either side of it.

    On etcd's peers, cp1 loses one peer and then the other: each peer's series
    alone holds one spell, and the member, its series together, holds two.
    """
    name = 'kubespan_paths_reachable' if member == 'kubespan' else 'etcd_active_peers'
    reading, glitch = _glitch(name)
    second = FIRST_GLITCH + _minutes(glitch.apart) + later
    lost = (_between(FIRST_GLITCH, FIRST_GLITCH + 1), _between(second, second + 1))
    if member == 'kubespan':
        changed = Member(kubespan=lambda s: 0 if any(loss(s) for loss in lost) else 1)
    else:
        by_peer: dict[str, Callable[[int], bool]] = dict(zip(('cp2', 'cp3'), lost, strict=True))
        changed = Member(connected=lambda s, peer: 0 if by_peer[peer](s) else 1)
    line = _line(_judged(store, proxied, {'cp1': changed}, readings=[reading]), reading.record, 'node="cp1"')
    assert line.verdict is verdict
    assert len(line.value.spells) == 2
    assert line.value.broken == (line.value.spells[1] if verdict is gate.Verdict.BREACHED else None)


@pytest.mark.parametrize(
    ('healed', 'verdict'),
    [(-SCRAPE_INTERVAL, gate.Verdict.HELD), (dt.timedelta(minutes=5), gate.Verdict.BREACHED)],
    ids=['healed-at-the-last-point', 'open-past-the-end'],
)
def test_a_spell_open_at_the_window_s_end_breaches_though_short(
    store: Store, proxied: Proxied, healed: dt.timedelta, verdict: gate.Verdict
) -> None:
    """cp3's paths unreachable from four minutes before the window's end, until `healed` from it.

    Healed at the window's last point, the spell ends where the window does
    and passes; still unreachable there, nothing after the window reads it
    healed.
    """
    reading, glitch = _glitch('kubespan_paths_reachable')
    lost = _between(WINDOW[1] - 4, WINDOW[1] + _minutes(healed))
    member = Member(kubespan=lambda s: 0 if lost(s) else 1)
    line = _line(_judged(store, proxied, {'cp3': member}, readings=[reading]), reading.record, 'node="cp3"')
    assert line.verdict is verdict
    (spell,) = line.value.spells
    assert spell.length < glitch.lasting
    assert line.value.broken == (spell if verdict is gate.Verdict.BREACHED else None)


#: Where the holes below start, in minutes, inside the window's first stretch.
HOLE = 140

#: How much of a hole in a series the store answers from the sample before it,
#: from its lookback: the first missing point, so a gap starts a scrape later.
FILLED = SCRAPE_INTERVAL


@pytest.mark.parametrize(
    ('beyond', 'before', 'after', 'verdict'),
    [
        (dt.timedelta(0), 1, 1, gate.Verdict.HELD),
        (SCRAPE_INTERVAL, 1, 1, gate.Verdict.UNREAD),
        (dt.timedelta(0), 1, 0, gate.Verdict.UNREAD),
        (dt.timedelta(0), 0, 1, gate.Verdict.UNREAD),
    ],
    ids=['short-between-two-inside', 'longer', 'short-before-one-outside', 'short-after-one-outside'],
)
def test_a_short_gap_between_values_inside_the_limit_is_read_across(
    store: Store, proxied: Proxied, beyond: dt.timedelta, before: int, after: int, verdict: gate.Verdict
) -> None:
    """A hole in cp1's record of its paths, which the history holds alone of them, as on a minute the history lost.

    The gate reads it as a gap of `_SHORT_GAP`, or a scrape longer, between
    the store's last point before it, which carries the last sample's value
    `before` onto the point it fills, and the point after it, whose value is
    `after`.
    """
    reading = _budgeted('kubespan_paths_reachable', HELD_UP)
    gap = gate._SHORT_GAP + beyond  # pyright: ignore[reportPrivateUsage]
    last = HOLE * 60 + (FILLED + gap - SCRAPE_INTERVAL).total_seconds()

    def reachable(s: int) -> int | None:
        if HOLE * 60 < s <= last:
            return None
        if s == HOLE * 60:
            return before
        return after if s == last + SCRAPE_INTERVAL.total_seconds() else 1

    member = Member(kubespan=reachable)
    line = _line(_judged(store, proxied, {'cp1': member}, readings=[reading]), reading.record, 'node="cp1"')
    assert line.verdict is verdict
    if verdict is gate.Verdict.UNREAD:
        start = _when(HOLE) + FILLED
        assert gate.Interval(start, start + gap) in line.value.unread


class _Unreachable:
    """An API server no query may reach."""

    def get(self, path: str) -> bytes:
        raise AssertionError(f'a refused run queried {path}')

    def post(self, path: str, body: bytes) -> None:
        raise AssertionError(f'a refused run posted to {path}')


@pytest.mark.parametrize(
    ('arguments', 'now', 'refusal'),
    [
        (_arguments(), _now(_arguments()) - dt.timedelta(seconds=1), 'not every series of it has landed'),
        (_arguments(exclude=((500, 510),)), _now(_arguments()), '--exclude .* does not overlap'),
        (_arguments(uplink_down=((500, 510),)), _now(_arguments()), '--uplink-down .* does not overlap'),
    ],
    ids=['before-oci-lands', 'exclusion-off-the-window', 'uplink-spell-off-the-window'],
)
def test_a_run_the_gate_cannot_judge_is_refused_before_any_query(
    arguments: gate.Arguments, now: dt.datetime, refusal: str
) -> None:
    with pytest.raises(gate.Refused, match=refusal):
        _ = gate.judge(arguments, _Unreachable(), now=now)


def test_a_time_with_no_zone_is_refused_with_the_reason(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        _ = cli.build_parser().parse_args(['gate', '--window', '2026-12-01T09:30:00/2026-12-01T10:30:00'])
    assert 'names no zone' in capsys.readouterr().err


def test_a_control_plane_with_no_node_exporter_series_is_unread_on_every_budget_of_its_node(
    store: Store, proxied: Proxied
) -> None:
    judged = _judged(store, proxied, {'cp3': Member(exporter=lambda _s: False)})
    failed = _failed(judged)
    assert {member for _, member, _ in failed} == {'node="cp3"'}
    assert {verdict for _, _, verdict in failed} == {gate.Verdict.UNREAD}
    assert (_reading('node_memory_available').record, 'node="cp3"', gate.Verdict.UNREAD) in failed


def test_the_baseline_is_read_over_the_baseline_window(store: Store, proxied: Proxied) -> None:
    """CPU pressure, a diagnostic, at 2 % before the window and 6 % in it: the window reads 6 %, its baseline 2 %."""
    member = Member(cpu_waiting=lambda s: 0.02 if s < BASELINE[1] * 60 + 300 else 0.06)
    judged = _judged(store, proxied, {'cp1': member})
    (line,) = [
        line
        for line in judged.lines
        if line.record == _reading('node_cpu_pressure_some', dt.timedelta(minutes=10)).record
        and line.member == 'node="cp1"'
    ]
    assert line.statistic == 'points'
    assert line.verdict is None
    assert line.value.value == pytest.approx(0.06)
    assert line.baseline.value == pytest.approx(0.02)


def test_a_platform_containers_restarts_are_printed_beside_their_baseline_and_decide_nothing(
    store: Store, proxied: Proxied
) -> None:
    """A platform container restarting twice inside the window: a `points` line with no verdict, and no breach.

    The restarts' budget binds an application's containers alone, so the
    platform's are the series it does not bind, printed as a diagnostic is.
    """
    reading = _reading('container_restarts')
    _written(store, scene(WINDOW[1] + 5, readings=[reading]))
    labels = (
        f'job="{KUBE_STATE_METRICS_JOB}",namespace="{conventions.CILIUM_NAMESPACE}",'
        'pod="cilium-operator-6d5f",container="operator"'
    )
    step = int(SCRAPE_INTERVAL.total_seconds())
    restarts = [
        f'kube_pod_container_status_restarts_total{{{labels}}} {(s > 200 * 60) + (s > 230 * 60)} {(G0 + s) * 1000}'
        for s in range(0, (WINDOW[1] + 5) * 60 + 1, step)
    ]
    _written(store, restarts)
    arguments = _arguments()
    judged = gate.judge(arguments, proxied, now=_now(arguments), readings=[reading])
    member = f'container="operator",namespace="{conventions.CILIUM_NAMESPACE}",pod="cilium-operator-6d5f"'
    (line,) = [line for line in judged.lines if line.member == member]
    assert (line.statistic, line.verdict, line.value.value) == ('points', None, 2)
    assert _failed(judged) == set()


@pytest.mark.parametrize(('start', 'end'), [(10, 30), (240, 260)], ids=['in-the-baseline', 'in-the-window'])
def test_a_pod_left_unscheduled_is_judged_by_its_own_series_and_decides_nothing_from_the_baseline(
    store: Store, proxied: Proxied, start: int, end: int
) -> None:
    """A reading with no node has a series per pod beside one of 0: each is judged by its values, none by its gaps."""
    waiting = _between(start, end)
    judged = _judged(store, proxied, {}, pods={**STEADY, 'stuck': waiting})
    pods = _reading('pods_unscheduled')
    stuck = _line(judged, pods.record, f'namespace="{POD_NAMESPACE}",pod="stuck"')
    if start < BASELINE[1]:
        assert _failed(judged) == set()
        assert stuck.verdict is None
        assert stuck.baseline.value == 1
    else:
        assert _failed(judged) == {(pods.record, stuck.member, gate.Verdict.BREACHED)}
        assert _when(start + 5) <= dt.datetime.fromisoformat(stuck.value.when) <= _when(end)


#: A stretch, in minutes, in which both pods of the case below are left unscheduled.
NEITHER = (230, 250)


@pytest.mark.parametrize('hole', [False, True], ids=['together-throughout', 'neither-in-a-hole'])
def test_a_reading_with_no_node_is_read_where_any_of_its_series_is(store: Store, proxied: Proxied, hole: bool) -> None:
    """Two pods' series, each over part of a stretch: the reading is read where either has a point, and unread where neither does.

    Each pod's series is there while it was scheduled at some sample of the
    five minutes: `early` until it is unscheduled at 140 minutes, and `late`
    from when it is scheduled then, so the two overlap. With a hole, `late`
    is unscheduled again over `NEITHER`, where the reading has no series at
    all and none that names no pod.
    """
    gap = _between(*NEITHER) if hole else _between(0, 0)
    pods: dict[str, Callable[[int], bool]] = {
        'early': lambda s: s > 140 * 60,
        'late': lambda s: s <= 140 * 60 or gap(s),
    }
    _written(store, scene(WINDOW[1] + 5, pods=pods))
    scheduled = series('kube_pod_status_scheduled', 'condition="false"', job=KUBE_STATE_METRICS_JOB)
    reading = Reading(
        name='pods_scheduled',
        window=dt.timedelta(minutes=5),
        compute=lambda window: (
            f'max by (namespace, pod) (min_over_time({scheduled}[{conventions.duration(window)}]) == 0)'
        ),
        unit='short',
        title='Pods scheduled',
        resource=Resource.LOAD_CLASSES,
        per=('namespace', 'pod'),
        budget=Budget(limit=0, bound=Bound.AT_MOST, stated='none', source=Citation('-', '-'), scope=''),
    )
    arguments = _arguments()
    judged = gate.judge(arguments, proxied, now=_now(arguments), readings=[reading])
    expected = {
        f'namespace="{POD_NAMESPACE}",pod="early"': gate.Verdict.HELD,
        f'namespace="{POD_NAMESPACE}",pod="late"': gate.Verdict.HELD,
    }
    if hole:
        expected['-'] = gate.Verdict.UNREAD
    assert {line.member: line.verdict for line in judged.lines} == expected
    if hole:
        (whole,) = [line for line in judged.lines if line.member == '-']
        assert whole.value.unread
        assert all(_when(NEITHER[0]) <= gap.start and gap.end <= _when(NEITHER[1] + 5) for gap in whole.value.unread)


# -- A window longer than one query holds ----------------------------------------------

#: The memory the `limited` store lends one query: more than a request of
#: `SPLIT` points of any reading's series costs it, and less than a request
#: over the scene's longest stretch costs of the readings of etcd's histograms.
LIMITED_MEMORY = 200_000

#: The points of a series each of the gate's requests asks the `limited` store for.
SPLIT = 60

#: More points of a series than any span of the scene holds: one request a span.
UNSPLIT = 10**6


@pytest.fixture
def limited(binary: Path, tmp_path: Path) -> Iterator[ApiServer]:
    """A stand-in API server in front of a history store of the case's own that lends a query `LIMITED_MEMORY` bytes."""
    flags = (f'-search.maxMemoryPerQuery={LIMITED_MEMORY}',)
    with (
        history_store(binary, tmp_path / 'limited', flags) as served,
        serving(served) as stand_in,
    ):
        yield stand_in


def test_a_window_one_request_cannot_hold_is_read_whole_as_one_request_reads_it(
    store: Store, proxied: Proxied, limited: ApiServer
) -> None:
    """The same scene in two stores: read whole from the one that lends a query enough, and in requests from the one that does not.

    The scene moves across the requests' edges: a fsync spike, a leader
    change, I/O pressure that steps every ten minutes, a pod left
    unscheduled, and a member's node exporter unscraped three times running
    every seven minutes, a gap of `gate._SHORT_GAP` that empties the windows
    of a reading over a minute.
    """
    spike, changed, stuck = _between(150, 155), _between(181.5, 182), _between(200, 215)
    members = {
        'cp1': Member(
            fsync=lambda s: 0.05 if spike(s) else FSYNC,
            leader_changes=lambda s: int(changed(s)),
            io_waiting=lambda s: 0.02 + 0.01 * (s // 600 % 3),
        ),
        'cp3': Member(exporter=lambda s: s % 420 not in (0, 30, 60)),
    }
    lines = scene(WINDOW[1] + 5, members, {**STEADY, 'stuck': stuck})
    _written(store, lines)
    _written(limited.store, lines)
    arguments = _arguments()
    whole = gate.judge(arguments, proxied, now=_now(arguments), per_request=UNSPLIT)
    with pytest.raises(Refused):
        _ = gate.judge(arguments, Proxied(limited), now=_now(arguments), per_request=UNSPLIT)
    split = gate.judge(arguments, Proxied(limited), now=_now(arguments), per_request=SPLIT)
    assert [status for status, _ in limited.refused] == [422]
    assert {verdict for _, _, verdict in _failed(whole)} == {gate.Verdict.BREACHED}
    assert split.lines == whole.lines


def test_a_query_the_store_refuses_is_refused_in_the_store_s_words(
    limited: ApiServer, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The command line's run, through `kubectl proxy`: the scene's stretches each fit one of its requests, which the `limited` store refuses, saying why."""
    _written(limited.store, scene(WINDOW[1] + 5))
    kubeconfig = limited.kubeconfig(tmp_path / 'kubeconfig')
    with caplog.at_level(logging.ERROR, logger=cli.__name__):
        assert cli.main(['--kubeconfig', str(kubeconfig), 'gate', *str(_arguments()).split()[2:]]) == cli.REFUSED
    (refusal,) = [entry.getMessage() for entry in caplog.records]
    ((status, said),) = limited.refused
    assert status == 422
    assert json.loads(said)['error'] in refusal


# -- What the recent store refuses ------------------------------------------------------


def test_the_recent_store_refuses_a_query_past_its_bound_naming_the_flag(binary: Path, tmp_path: Path) -> None:
    """The release both metrics stores run, started with the arguments the program gives the recent one, as the operator spells them.

    A hundred series, asked for as a panel asks: an hour at the scrape
    interval is answered whole, and ten days of the same are refused. The
    store runs as many requests at once as its fit counts
    (`memory.RECENT_QUERIES_AT_ONCE`), however many CPUs it sees.
    """
    pinned = Versions(read_versions(Path(__file__).resolve().parents[1] / 'versions')).chart[STACK_CHART]
    values = cast('Mapping[str, Any]', stack_values(STACK_RELEASE, pinned, restore=[]))
    flags = [f'-{flag}={value}' for flag, value in values['vmsingle']['spec']['extraArgs'].items()]
    now = int(time.time())  # noqa: TID251 -- the date: the store's retention reads the real one

    def asked(span: dt.timedelta) -> tuple[int, dict[str, Any]]:
        query = {'query': 'wide', 'start': now - span.total_seconds(), 'end': now, 'step': 30}
        status, answer, _ = served.answer('GET', '/api/v1/query_range?' + urllib.parse.urlencode(query))
        return status, json.loads(answer)

    with history_store(binary, tmp_path / 'recent', flags) as served:
        lines = [f'wide{{pod="{number}"}} 1 {(now - 60) * 1000}\n' for number in range(100)]
        _ = served.request('POST', '/api/v1/import/prometheus', ''.join(lines).encode())
        served.flushed()
        answered, hour = asked(dt.timedelta(hours=1))
        refused, said = asked(dt.timedelta(days=10))
        metrics = served.request('GET', '/metrics').decode().splitlines()

    assert (answered, len(hour['data']['result'])) == (200, 100)
    assert refused == 422
    assert '-search.maxMemoryPerQuery' in said['error']
    assert f'vm_concurrent_select_capacity {memory.RECENT_QUERIES_AT_ONCE}' in metrics


#: How the store says what it counted a selector at, in a refusal.
_COUNTED = re.compile(
    r'across (?P<series>\d+) time series with (?P<points>\d+) points in each time series.*requested memory: (?P<bytes>\d+) bytes'
)


@pytest.mark.parametrize(
    'expr',
    ['x', 'max_over_time(x[5m:30s])', 'max_over_time(max_over_time(x[10m:])[1h:30s])'],
    ids=['instant', 'subquery', 'subquery-in-a-subquery'],
)
def test_a_selector_is_counted_at_no_fewer_points_than_the_store_counts(
    binary: Path, tmp_path: Path, expr: str
) -> None:
    """By one point more at most, and at the bytes the store asks for them; a count below the store's would pass a rule it refuses.

    Asked as vmalert asks, at an instant between two steps, where the store
    moves both ends of a subquery out and so counts the most.
    """
    at = int(time.time()) // 30 * 30 - 60 + 7  # noqa: TID251 -- the date: the store's retention reads the real one
    with history_store(binary, tmp_path / 'counting', ['-search.maxMemoryPerQuery=1']) as served:
        lines = [f'x{{n="{number}"}} 1 {(at - 5) * 1000}\n' for number in range(3)]
        _ = served.request('POST', '/api/v1/import/prometheus', ''.join(lines).encode())
        served.flushed()
        query = urllib.parse.urlencode({'query': expr, 'time': at, 'step': '5m'})
        status, answer, _ = served.answer('GET', f'/api/v1/query?{query}')

    assert status == 422, answer
    said = _COUNTED.search(json.loads(answer)['error'])
    assert said is not None, answer
    counted, (most,) = int(said['points']), query_points.points(expr)
    assert counted <= most <= counted + 1
    assert int(said['bytes']) == query_points.requested(counted, series=int(said['series']))
