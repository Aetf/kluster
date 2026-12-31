"""The control plane's API server, in containers, for the suites that have it judge or mutate a write: `running`.

An admission policy is evaluated by the API server the cluster runs: the
`kube-apiserver` of the Kubernetes release `versions:kubernetes` pins, over
the `etcd` the pinned Talos release names by default (`talosctl images
default`). Each image of the control plane run here, those two and the
`kube-controller-manager` below, is pinned by its tag and that tag's digest
(`CONTROL_PLANE_PINS`), and pulled by the digest (`tests/pinned_image.py`).
The tag of each Kubernetes image is the pin itself, and its digest is held by
the release it belongs to, so a moved Kubernetes pin is refused by name until
the digests of its release are here. `tests/test_apps_database.py`
holds `etcd`'s tag to the Talos release's.

The server and `etcd` share one network namespace of their own, and the
server's port alone is published from it, on a loopback port of the host's.
The client is the `kubectl` `mise.toml` pins, run on the host. Any other client
on the host reaches the server on that port as well
(`ApiServer.host_kubeconfig`).
The server admits every request its authorizer is asked about, so what a case
reads is admission alone; a request is sent as an account by impersonating it,
and a write is sent with `--dry-run=server`, which admission judges and mutates
as it does the write itself.

**The client reads and writes nothing of whoever runs the suite.** A
workstation's default context is a live cluster, so `kubectl` is handed an
environment of one variable, a `HOME` under the caller's `files`, rather than
the process's own with names taken out of it. `KUBECONFIG`, `KUBERC` and a
proxy are absent from it, every path `kubectl` finds by itself lies under that
`HOME`, the discovery it caches included, and the server is the one the
kubeconfig there names (`ApiServer.kubectl`).

**Any process of the machine can connect to the port, and only the holder of
the token is answered.** The port is bound on loopback alone, as the suite's
other published ports are. The server takes no anonymous request, and its one
token is drawn for it, reaches the client in a file under pytest's temporary
directory, which its user alone can enter, rather than on a command line, and
is known to no other server. What it opens is the state in this `etcd`, which
goes with the containers.

**The containers can dial out.** pasta, which publishes the port, also carries
the namespace's own connections through the host, so the server, `etcd` and
every container a suite starts beside them, the operator's image included,
reach what the suite's user reaches on the network. No suite needs that, and
it is accepted: it comes with the publisher, as it does for the state
backend's boxes (`tests/test_state_roles.py`).

**A suite that has a controller act on what it stores** runs the
controller beside the server, in that network namespace, as the server's
`ADMIN` through a kubeconfig (`ApiServer.alongside`): the suite's own image
and arguments, for an operator a suite pins itself. The workload
controllers are the Kubernetes release's `kube-controller-manager`, pulled and run
only for a suite that names the controllers it runs (`running`'s
`controllers`), today the tripwire of `tests/test_operator_updates.py`. No
node registers and no scheduler runs, so a workload of zero replicas is the
one a controller reports ready.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import held_ports
import pinned_image
import pinned_tools
import process_sessions
import waiting
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from pod_containers import joining

from kluster.lib.versions import ImagePin, Versions, read_versions

#: The Kubernetes components whose images run here, each published as
#: `registry.k8s.io/<name>` under the release's tag.
_KUBERNETES_IMAGES = ('kube-apiserver', 'kube-controller-manager')
#: The digest the registry serves for each component's image, by release.
_KUBERNETES_DIGESTS = {
    'v1.36.8': {
        'kube-apiserver': 'sha256:53c232344d9313d867f6d85dbc3d777e81afe16d03143e6e300a394b545ef0cf',
        'kube-controller-manager': 'sha256:8f920f0c0da7bc5b31e0135a4894aa9e3c57b77a68838499ec2035c11ef8c1f6',
    },
}


def _kubernetes_pins() -> dict[str, ImagePin]:
    """Each Kubernetes component's image, at the release `versions:kubernetes` pins.

    An image is pulled by its digest, so a digest of another release would
    run that release under the pin's name. A pin whose release lacks a digest
    in `_KUBERNETES_DIGESTS` is refused, naming every image it lacks one for.
    """
    release = Versions(read_versions(pinned_image.ROOT / 'versions')).kubernetes
    digests = _KUBERNETES_DIGESTS.get(release, {})
    lacking = [f'registry.k8s.io/{name}:{release}' for name in _KUBERNETES_IMAGES if name not in digests]
    if lacking:
        raise LookupError(
            f'versions:kubernetes is {release}: put under that release in _KUBERNETES_DIGESTS, in '
            f'tests/control_plane.py, the digest the registry serves for each of {", ".join(lacking)}. A pin moved onto '
            'another minor also moves kubectl and its bound (docs/operations.md §1, the Kubernetes version row)'
        )
    return {name: ImagePin(f'registry.k8s.io/{name}', release, digests[name]) for name in _KUBERNETES_IMAGES}


#: The control plane's images, by component.
CONTROL_PLANE_PINS = {
    **_kubernetes_pins(),
    'etcd': ImagePin(
        'registry.k8s.io/etcd', 'v3.7.5', 'sha256:330f243d2836a7d6af3d0468c64d308b7db17cc932e0836fabb0f2e28518c58b'
    ),
}
#: The images every server runs; the controller manager runs only where a
#: suite names controllers.
_SERVER_IMAGES = ('kube-apiserver', 'etcd')
#: The pins of those images, which a module that runs the server names (`pytest.mark.images`).
SERVER_PINS = tuple(CONTROL_PLANE_PINS[name] for name in _SERVER_IMAGES)
#: The server's port, inside the network namespace the containers share.
SERVER_PORT = 6443
#: The host's address the server's port is published on.
ADDRESS = '127.0.0.1'
#: The user the server's one token authenticates, who sets the server up.
ADMIN = 'admin'
#: The bound on one command a case sends the server or podman.
COMMAND_TIMEOUT = 30
#: A stop-loss, which nothing asserts on: the waits for the server to answer,
#: for its definitions to be established and for a policy to take effect.
READY_TIMEOUT = 60
#: The bound on a case that reads the server, past the suite's own: the first
#: case a worker runs starts the server, behind the pulls of its two images.
CASE_TIMEOUT = 2 * pinned_image.PULL_TIMEOUT + 3 * READY_TIMEOUT

#: Where a container beside the server reads its kubeconfig from, named by
#: `KUBECONFIG` in its environment and by the controller manager's flag.
_KUBECONFIG = '/kubeconfig'
#: What the client's kubeconfig is called, in its `HOME`.
_CLIENT_KUBECONFIG = 'kubeconfig'


def podman(*args: str) -> str:
    return process_sessions.run(['podman', *args], text=True, timeout=COMMAND_TIMEOUT, check=True).stdout


def typed(api_version: str, kind: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    """A declaration's inputs as the object the server takes: with its `apiVersion` and `kind`."""
    return {'apiVersion': api_version, 'kind': kind, **inputs}


@dataclass(frozen=True)
class ApiServer:
    """The control plane's API server, reached through `kubectl` on the host."""

    _binary: str
    """The `kubectl` `mise.toml` pins, private as `_home` is, so that no case starts it with another environment."""
    _home: Path
    """The client's `HOME`, which holds `host_kubeconfig`."""
    label: str
    """The label every container beside the server carries."""
    _network: str
    """The container whose network a container beside the server joins, which is the server's."""
    kubeconfig: Path
    """A kubeconfig that reaches the server as `ADMIN` from inside its network namespace."""

    @contextmanager
    def alongside(self, role: str, image: str, *args: str, env: Mapping[str, str] | None = None) -> Generator[str]:
        """A container from `image` running `args`, beside the server as `ADMIN`, for as long as the block lasts.

        Its name, which is what the block yields, carries `role`. The
        kubeconfig is at `_KUBECONFIG`, which `KUBECONFIG` names, in an
        environment that also holds `env`. The container carries the
        server's label and the bound every container here does, and is
        removed after the block.
        """
        name = f'kluster-test-{role}-{uuid.uuid4().hex[:12]}'
        environment = {'KUBECONFIG': _KUBECONFIG, **(env or {})}
        with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
            _ = podman(
                'create', '--name', name, *_common(self.label), *joining(self._network),
                *(f'--env={key}={value}' for key, value in environment.items()),
                image, *args,
            )  # fmt: skip
            _ = podman('cp', str(self.kubeconfig), f'{name}:{_KUBECONFIG}')
            _ = podman('start', name)
            yield name

    @property
    def host_kubeconfig(self) -> Path:
        """A kubeconfig that reaches the server as `ADMIN` from the host, on the published port."""
        return self._home / _CLIENT_KUBECONFIG

    def kubectl(
        self,
        *args: str,
        user: str | None = None,
        document: Mapping[str, Any] | Sequence[Mapping[str, Any]] = (),
        timeout: float = COMMAND_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        """`kubectl` with `args`, as `user` where one is named and as `ADMIN` otherwise, reading `document`.

        Its environment is `HOME` alone (the module's docstring), so nothing
        of the caller's reaches it. Several documents go to it one after
        another rather than as the items of a `List`: it validates a `List`
        whole, and an item it refuses there keeps every other from being sent.
        """
        documents = (document,) if isinstance(document, Mapping) else document
        return process_sessions.run(
            [
                self._binary,
                f'--kubeconfig={self.host_kubeconfig}',
                *([f'--as={user}'] if user is not None else []),
                *args,
            ],
            text=True,
            timeout=timeout,
            env={'HOME': str(self._home)},
            input='\n'.join(map(json.dumps, documents)) if documents else None,
        )

    def must(self, *args: str, document: Mapping[str, Any] | Sequence[Mapping[str, Any]] = ()) -> str:
        """`kubectl` with `args` as `ADMIN`, which must succeed."""
        done = self.kubectl(*args, document=document)
        assert done.returncode == 0, done.stderr
        return done.stdout

    def defined(self, *definitions: Mapping[str, Any]) -> None:
        """Create the custom resource `definitions` and return once the server has established each.

        The server stores a new definition with `status.conditions: null`,
        a field it never omits, and fills it once its own controllers have
        judged the definition's names. So a null here reads as not
        established yet. `kubectl wait --for=condition=` does not read it so:
        it fails at once with `accessor error: <nil> is of the type <nil>`
        (`checkCondition` in `kubectl`'s `pkg/cmd/wait/condition.go`, at
        v0.36.6).
        """
        _ = self.must('create', '-f', '-', document=definitions)
        names = {it['metadata']['name'] for it in definitions}

        def established() -> bool:
            stored = json.loads(self.must('get', 'customresourcedefinitions', '-o', 'json'))['items']
            return names <= {
                it['metadata']['name']
                for it in stored
                for condition in it['status']['conditions'] or ()
                if (condition['type'], condition['status']) == ('Established', 'True')
            }

        _ = waiting.until(established, f'the server establishes {", ".join(sorted(names))}', within=READY_TIMEOUT)

    def written(
        self, verb: str, document: Mapping[str, Any], user: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """`document` sent by `user` through `verb`, a `create` or a `replace`, as admission leaves it, and nothing stored.

        Its output is the object admission let through, as JSON.
        """
        return self.kubectl(verb, '--dry-run=server', '-o', 'json', '-f', '-', user=user, document=document)

    def created(self, document: Mapping[str, Any], user: str) -> subprocess.CompletedProcess[str]:
        """`document` created by `user`, as admission judges it, and nothing stored."""
        return self.written('create', document, user)


def _common(label: str) -> list[str]:
    """What every container here is started with: removed once it stops, labeled `label`, bounded, logging to a file."""
    return ['--rm', '--label', label, '--timeout', str(pinned_image.CONTAINER_TIMEOUT), process_sessions.LOG_TO_FILE]


def _kubeconfig(token: str, port: int) -> dict[str, object]:
    """A kubeconfig that reaches the server at `port` of loopback, as the user `token` authenticates."""
    return {
        'apiVersion': 'v1',
        'kind': 'Config',
        'clusters': [
            {
                'name': 'server',
                'cluster': {'server': f'https://{ADDRESS}:{port}', 'insecure-skip-tls-verify': True},
            }
        ],
        'users': [{'name': ADMIN, 'user': {'token': token}}],
        'contexts': [{'name': ADMIN, 'context': {'cluster': 'server', 'user': ADMIN}}],
        'current-context': ADMIN,
    }


@contextmanager
def running(label: str, files: Path, *, controllers: tuple[str, ...] = ()) -> Generator[ApiServer]:
    """The server, answering, for as long as the block lasts; every container is removed after.

    Each container carries `label`, the census of what a run left, and is
    bounded by `pinned_image.CONTAINER_TIMEOUT`. `files` is a directory of the
    caller's, which takes the server's service-account key, token file and
    kubeconfig, and the client's `HOME`. Where `controllers` names any, the
    controller manager runs those controllers beside the server, as `ADMIN`,
    with no leader election and nothing served.

    The port the server is published on is one `held_ports` holds, never
    one podman picks (framework/testing.md §1.2).
    """
    kubectl = pinned_tools.located('kubectl')
    names = (*_SERVER_IMAGES, *(('kube-controller-manager',) if controllers else ()))
    images = {name: pinned_image.pulled(CONTROL_PLANE_PINS[name]) for name in names}
    key = ec.generate_private_key(ec.SECP256R1())
    delivered = files / 'server'
    delivered.mkdir()
    _ = (delivered / 'sa.key').write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    _ = (delivered / 'sa.pub').write_bytes(
        key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    token = uuid.uuid4().hex
    _ = (delivered / 'tokens.csv').write_text(f'{token},{ADMIN},{ADMIN},"system:masters"\n')
    kubeconfig = files / 'kubeconfig'
    _ = kubeconfig.write_text(json.dumps(_kubeconfig(token, SERVER_PORT)))
    home = files / 'client'
    home.mkdir()
    suffix = uuid.uuid4().hex[:12]
    etcd, server = (f'kluster-test-{role}-{suffix}' for role in ('etcd', 'apiserver'))
    common = _common(label)
    with process_sessions.removing(server, etcd, timeout=COMMAND_TIMEOUT):
        # `etcd`'s container is the one whose network the others join, so it
        # publishes the server's port. pasta is named rather than left to the
        # host's default, and binds the port before `podman run` returns.
        with held_ports.held() as port:
            _ = podman(
                'run', '--detach', '--name', etcd, *common,
                '--network', 'pasta', '--publish', f'{ADDRESS}:{port}:{SERVER_PORT}', '--tmpfs', '/data',
                images['etcd'], 'etcd', '--data-dir=/data',
                '--listen-client-urls=http://127.0.0.1:2379', '--advertise-client-urls=http://127.0.0.1:2379',
                '--listen-peer-urls=http://127.0.0.1:2380',
            )  # fmt: skip
        _ = (home / _CLIENT_KUBECONFIG).write_text(json.dumps(_kubeconfig(token, port)))
        # The server binds every address of the namespace, since which of them
        # pasta delivers the host's connections to is its release's to choose.
        # Nothing reaches the namespace but through the published port. A
        # privileged container is allowed, as Talos has the cluster's server
        # allow one, so that what refuses one here is what would there.
        _ = podman(
            'create', '--name', server, *common, *joining(etcd), '--tmpfs', '/certs',
            images['kube-apiserver'], 'kube-apiserver',
            '--etcd-servers=http://127.0.0.1:2379', f'--secure-port={SERVER_PORT}',
            '--bind-address=0.0.0.0', '--advertise-address=127.0.0.1', '--cert-dir=/certs',
            '--service-cluster-ip-range=10.0.0.0/24', '--service-account-issuer=https://kubernetes.default.svc',
            '--service-account-key-file=/sa.pub', '--service-account-signing-key-file=/sa.key',
            '--token-auth-file=/tokens.csv', '--anonymous-auth=false', '--authorization-mode=AlwaysAllow',
            '--allow-privileged=true',
        )  # fmt: skip
        _ = podman('cp', f'{delivered}/.', f'{server}:/')
        _ = podman('start', server)
        apiserver = ApiServer(kubectl, home, label, etcd, kubeconfig)
        _ = waiting.until(
            lambda: apiserver.kubectl('get', '--raw', '/readyz').returncode == 0,
            'the API server answers',
            within=READY_TIMEOUT,
        )
        if not controllers:
            yield apiserver
            return
        with apiserver.alongside(
            'controller-manager', images['kube-controller-manager'], 'kube-controller-manager',
            f'--kubeconfig={_KUBECONFIG}', f'--controllers={",".join(controllers)}', '--leader-elect=false',
            '--secure-port=0',
        ):  # fmt: skip
            yield apiserver
