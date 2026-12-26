"""How `perf` reaches the cluster: Talos for a node's files, the API server for etcd and the history store, `physical` for the nodes.

Each through the pinned client the operator uses by hand
(physical/gateway-cutover.md §8.1): `talosctl` under the operator's
talosconfig, whose one endpoint is the balancer and which names a control
plane by its VCN address;
`kubectl` under the workstation's cluster-admin kubeconfig
(`kluster.lib.workstation.kubeconfig`), through the API server's node
proxy to etcd's metrics listener and its service proxy to the history store;
and the `pulumi` CLI for `physical`'s `node_private_ips`, under `physical`'s
own passphrase (credentials.md §4.4), in the environment `ci-stack` gives a
run of that stack (`manual_run.Environments`), from a checkout the manual-run
preflight passes (`manual_run.preflight`) and a working copy that holds the
forge's `main` (`manual_run.require_main`). Every call is bounded,
so a node that does not answer costs a round its bound and nothing more.

**A request to an endpoint that answers a failure in JSON, as the history
store's query API does, goes through `kubectl proxy`** (`proxied`), under
the same kubeconfig: `kubectl get --raw` reports a server's answer other
than success in words of its own, and drops the body of one that is neither
a Kubernetes `Status` nor text. The proxy hands the request on as
it came and the answer back whole, so its status and body reach the caller
(`Answered`).
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import selectors
import socket
import subprocess as sp
import tempfile
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from kluster import conventions
from kluster.lib import Refused, pulumi_cli, stack_addresses, stack_environment
from kluster.lib.monitoring.vmsingle import VMSINGLE_PORT, store_workload
from kluster.scripts import manual_run
from kluster.scripts.credentials import oci_recovery

__all__ = (
    'CALL_TIMEOUT',
    'TALOSCONFIG',
    'Answered',
    'Api',
    'Kubectl',
    'Node',
    'Proxy',
    'Reads',
    'Run',
    'Talos',
    'Talosctl',
    'control_planes',
    'etcd_metrics',
    'history',
    'proxied',
    'run_command',
)

#: Where the operator keeps the cluster's talosconfig
#: (physical/gateway-cutover.md §8.1). The kubeconfig is the workstation's
#: (`kluster.lib.workstation.kubeconfig`), which `credentials derived sync`
#: writes.
TALOSCONFIG = Path('~/.talos/kluster')

#: The bound of one call to the cluster, past which the call is stopped and
#: counts as unanswered. A stop-loss: a read through Talos or the API server
#: answers in well under a second.
CALL_TIMEOUT = 10.0


class Run(Protocol):
    """How a client is run: its arguments and standard input, its standard output back. Substituted in tests."""

    def __call__(self, argv: Sequence[str], *, stdin: bytes | None, timeout: float) -> bytes: ...


def run_command(argv: Sequence[str], *, stdin: bytes | None, timeout: float) -> bytes:
    """Run `argv`, returning its standard output; refused with its last line of error where it fails or overruns.

    In a session of its own, so the Ctrl-C that stops a recording reaches the
    recorder alone, and the reads under way answer before it stops.
    """
    try:
        done = sp.run(argv, input=stdin, capture_output=True, timeout=timeout, check=False, start_new_session=True)
    except sp.TimeoutExpired as exc:
        raise Refused(f'`{argv[0]}` did not answer within {timeout:g}s and was stopped') from exc
    if done.returncode != 0:
        said = done.stderr.decode(errors='replace').strip().splitlines()
        raise Refused(f'`{argv[0]}` exited {done.returncode}: {said[-1] if said else "with nothing on stderr"}')
    return done.stdout


class Talos(Protocol):
    """A node's files, read through Talos."""

    def read(self, address: str, path: str) -> str: ...


class Reads(Protocol):
    """The API server, as it is read: by the path of a request."""

    def get(self, path: str) -> bytes: ...


class Api(Reads, Protocol):
    """The API server, by the path of a request."""

    def post(self, path: str, body: bytes) -> None: ...


@dataclass(frozen=True)
class Talosctl:
    """`talosctl read` under a talosconfig."""

    talosconfig: Path
    run: Run = run_command

    def read(self, address: str, path: str) -> str:
        argv = ['talosctl', '--talosconfig', str(self.talosconfig), '-n', address, 'read', path]
        return self.run(argv, stdin=None, timeout=CALL_TIMEOUT).decode()


@dataclass(frozen=True)
class Kubectl:
    """`kubectl`'s raw requests under a kubeconfig: `get --raw`, and `create --raw`, which posts its file."""

    kubeconfig: Path
    run: Run = run_command
    timeout: float = CALL_TIMEOUT

    def get(self, path: str) -> bytes:
        return self.run(
            ['kubectl', '--kubeconfig', str(self.kubeconfig), 'get', '--raw', path], stdin=None, timeout=self.timeout
        )

    def post(self, path: str, body: bytes) -> None:
        argv = ['kubectl', '--kubeconfig', str(self.kubeconfig), 'create', '--raw', path, '-f', '-']
        _ = self.run(argv, stdin=body, timeout=self.timeout)


class Answered(Refused):
    """A request answered with a status other than success: the status, and the body that says why."""

    def __init__(self, path: str, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        said = body.decode(errors='replace').strip() or 'nothing'
        super().__init__(f'{path.partition("?")[0]} answered {status}: {said}')


class _UnixConnection(http.client.HTTPConnection):
    """HTTP over the Unix socket at `path`."""

    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__('localhost', timeout=timeout)
        self.path = path

    def connect(self) -> None:
        connected = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connected.settimeout(self.timeout)
        try:
            connected.connect(str(self.path))
        except OSError:
            connected.close()
            raise
        self.sock = connected


@dataclass(frozen=True)
class Proxy:
    """The API server's raw requests through `kubectl proxy`'s socket, each answered whole (`proxied`)."""

    address: Path
    timeout: float = CALL_TIMEOUT

    def _request(self, method: str, path: str, body: bytes | None) -> bytes:
        connection = _UnixConnection(self.address, self.timeout)
        try:
            connection.request(method, path, body=body)
            response = connection.getresponse()
            answer = response.read()
        except TimeoutError as exc:
            raise Refused(f'{path.partition("?")[0]} was not answered within {self.timeout:g}s') from exc
        except (OSError, http.client.HTTPException) as exc:
            raise Refused(f'`kubectl proxy` did not carry {path.partition("?")[0]}: {exc}') from exc
        finally:
            connection.close()
        if not 200 <= response.status < 300:
            raise Answered(path, response.status, answer)
        return answer

    def get(self, path: str) -> bytes:
        return self._request('GET', path, None)

    def post(self, path: str, body: bytes) -> None:
        _ = self._request('POST', path, body)


@contextlib.contextmanager
def proxied(kubeconfig: Path, *, under: str, timeout: float) -> Generator[Proxy]:
    """`kubectl proxy` under `kubeconfig`, serving the paths under `under` alone, on a socket only its user reaches.

    The socket is in a directory of its own that only its owner may enter,
    so it lends the kubeconfig's access to no one the kubeconfig is not
    already open to, and the proxy refuses every path outside `under`. Each
    request through it is bounded by `timeout`. The proxy prints a line once
    it serves, which is awaited for `CALL_TIMEOUT` at most, and it is stopped
    when the block ends.
    """
    with tempfile.TemporaryDirectory(prefix='perf-proxy-') as directory:
        path, said = Path(directory) / 'api', Path(directory) / 'stderr'
        argv = [
            'kubectl',
            '--kubeconfig',
            str(kubeconfig),
            'proxy',
            f'--unix-socket={path}',
            f'--accept-paths=^{re.escape(under)}',
        ]
        with said.open('wb') as stderr, sp.Popen(argv, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=stderr) as proxy:
            try:
                _serving(proxy, said)
                yield Proxy(path, timeout)
            finally:
                proxy.terminate()
                try:
                    _ = proxy.wait(CALL_TIMEOUT)
                except sp.TimeoutExpired:
                    proxy.kill()


def _serving(proxy: sp.Popen[bytes], said: Path) -> None:
    """Return once `proxy` has printed that it serves; refused where it exits first or prints nothing within `CALL_TIMEOUT`."""
    assert proxy.stdout is not None
    with selectors.DefaultSelector() as selector:
        _ = selector.register(proxy.stdout, selectors.EVENT_READ)
        if not selector.select(CALL_TIMEOUT):
            raise Refused(f'`kubectl proxy` did not start serving within {CALL_TIMEOUT:g}s')
    if not proxy.stdout.readline():
        lines = said.read_bytes().decode(errors='replace').strip().splitlines()
        raise Refused(f'`kubectl proxy` exited {proxy.wait()}: {lines[-1] if lines else "with nothing on stderr"}')


def etcd_metrics(node: str) -> str:
    """The path of `node`'s etcd metrics, through the API server's node proxy."""
    return f'/api/v1/nodes/http:{node}:{conventions.ETCD_METRICS_PORT}/proxy/metrics'


def history(path: str) -> str:
    """The path of `path` on the history store, through the API server's service proxy."""
    service = f'{store_workload(conventions.HISTORY_STORE)}:{VMSINGLE_PORT}'
    return f'/api/v1/namespaces/{conventions.MONITORING_NAMESPACE}/services/{service}/proxy{path}'


@dataclass(frozen=True)
class Node:
    """A control plane: its name, the `node` its series carry, and the address Talos reaches it at."""

    name: str
    address: str


def control_planes(
    run: pulumi_cli.Runner = pulumi_cli.run_pulumi,
    *,
    physical: Callable[[], str] = oci_recovery.slot_passphrase,
    require_main: Callable[[Path], None] = manual_run.require_main,
) -> list[Node]:
    """The control planes, from `physical`'s `node_private_ips`, read under `physical`'s passphrase.

    The run's environment is the one every manual run of a stack CI deploys
    is given (`manual_run.Environments`), as `ci-stack physical` gives it:
    `physical`'s passphrase from `physical`, its workstation slot, in place of
    the ambient stack passphrase, the estate's backend, and CI's Helm
    environment. The runner starts the run with it as it stands
    (`pulumi_cli.run_pulumi`), so a passphrase file of the caller's, which it
    leaves out, stays out. It starts from a working copy that
    holds the forge's `main` (`require_main`), refused as
    `manual_run.CheckRefused` otherwise, since the rule for a manual run of a
    stack CI deploys covers reads (framework/pulumi.md §3.4); and before
    anything else, from a checkout the manual-run preflight passes
    (`manual_run.preflight`), refused as the same type.
    """
    output = conventions.PHYSICAL_OUTPUTS.node_private_ips
    checkout = pulumi_cli.project_dir()
    manual_run.preflight(checkout)
    with manual_run.helm_homes(prefix='perf-helm-') as helm:
        environments = manual_run.Environments(base=os.environ, helm=helm, physical=physical)
        env = environments.pulumi(stack_environment.PHYSICAL_STACK)
        require_main(checkout)
        printed = run(
            ['stack', 'output', output, '--json', '--stack', stack_environment.PHYSICAL_STACK],
            cwd=checkout,
            env=env,
            stdin=None,
        )
    addresses = stack_addresses.usable_addresses(output, 4, json.loads(printed or 'null'))
    return [Node(name, address) for name, address in sorted(addresses.items())]
