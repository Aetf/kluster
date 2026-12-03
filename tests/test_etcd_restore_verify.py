"""The daily etcd restore-verify `k8s-base` declares, and its two scripts run on real snapshots under their images' own bytes.

The declaration is read off the whole `k8s-base` program, with what the stack
file holds, every sealed value the stack declares sealed in. The scripts run
as the declared CronJob's two containers say, the fetch and then the run:
each one's command, environment and mounts, each path mapped to a directory
of the case's. Each script's `/bin/sh` and every applet it calls are the
busybox of the image its container's pin names (`image_busybox`); `rclone`
is the fetch's image's own binary, and `etcd`, `etcdctl`, `etcdutl` and `age`
the run's, read out of them. The bucket is a local S3 server
(`s3_server`), which the fetch reaches with the declared remote, the
account's endpoint and the reader key's two halves replaced by the server's
own. The ports are the other thing remapped beyond the paths: a pod has a
loopback of its own, and the cases share the host's, so each run takes ports
no other holds.

Each snapshot is real: the image's `etcd`, started on the host's loopback,
written `KEY` (or, for the keyless one, a key of its own), and saved with
`etcdctl snapshot save`, as a member's snapshot is streamed with etcd's hash
at its end. It is encrypted by the image's `age`, and named in the bucket as
the snapshot job names it, from the prefix and cluster the declared
`etcd-snapshot` CronJob hands `talos-backup`.
"""

from __future__ import annotations

import datetime as dt
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import image_busybox
import process_sessions
import pytest
import pytest_asyncio
import s3_server
from k8s_base_installation import Run, applied
from k8s_quantity import MIB, quantity

from kluster import conventions
from kluster.components.backup.etcd import (
    FETCH_CONTAINER,
    FETCH_PROCESS_MEMORY_MIB,
    VERIFY_IDENTITY_DIR,
    VERIFY_KEY,
    VERIFY_PROCESS_MEMORY_MIB,
    VERIFY_SHELL,
    VERIFY_SHELL_CONFIGMAP,
    VERIFY_SHELL_DIR,
    VERIFY_WORK_DIR,
)
from kluster.conventions.schedule import ETCD_RESTORE_VERIFY, ETCD_SNAPSHOT
from kluster.lib import bucket
from kluster.scripts.credentials import age

CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
COMPONENT = 'kluster:backup:EtcdRestoreVerify'

READER = conventions.sealed.ETCD_READER_KEY
IDENTITY = conventions.sealed.ETCD_DRILL_IDENTITY

#: The pins the CronJob's two images are configured from: the run's, the
#: `etcd-age` image, and the fetch's, rclone's.
PIN = 'etcd-verify'
BUCKET_PIN = 'etcd-verify-bucket'
#: Where each image keeps the binaries the scripts run beside its busybox:
#: those `etcd-age` adds to curl's (`docker/etcd-age.Containerfile`), and
#: rclone's own.
BINARY_DIR = '/usr/local/bin'
BINARIES = ('etcd', 'etcdctl', 'etcdutl', 'age')
BUCKET_BINARIES = ('rclone',)
#: The shell the container's command names, the image's busybox.
SHELL = '/bin/sh'

#: The bound on one run of each script: the fetch, which downloads a small
#: snapshot or retries a server that does not answer, and the run, which
#: restores it and starts one etcd. A stop-loss under the case bound, which
#: nothing asserts on.
RUN_TIMEOUT = 45
#: The bound on each other command a case runs, every one local.
COMMAND_TIMEOUT = 15
#: How long the fixtures' etcd may take to answer healthy: a stop-loss.
START_TIMEOUT = 20.0

#: How far inside the window a snapshot the cases call current is stamped,
#: and how far outside it a stale one is: far beyond the case bound, so the
#: seconds between the stamp and the run never cross the window's edge.
MARGIN = dt.timedelta(minutes=10)


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The stack as its file holds it: every sealed value it declares, sealed in."""
    return await applied()


def _named(run: Run, typ: str, name: str) -> list[dict[str, Any]]:
    return [it.inputs for it in run.monitor.of_type(typ) if it.inputs.get('metadata', {}).get('name') == name]


def _pod(run: Run, cronjob: str = ETCD_RESTORE_VERIFY.cronjob) -> dict[str, Any]:
    (declared,) = _named(run, CRONJOB, cronjob)
    return declared['spec']['jobTemplate']['spec']['template']['spec']


def _container(run: Run) -> dict[str, Any]:
    (container,) = _pod(run)['containers']
    return container


def _fetch(run: Run) -> dict[str, Any]:
    (container,) = _pod(run)['initContainers']
    assert container['name'] == FETCH_CONTAINER
    return container


def _environment(container: Mapping[str, Any]) -> dict[str, Any]:
    return {it['name']: it.get('value', it.get('valueFrom')) for it in container['env']}


def _volume(pod: Mapping[str, Any], container: Mapping[str, Any], path: str) -> dict[str, Any]:
    """The volume `container` mounts at `path`."""
    (mount,) = [it for it in container['volumeMounts'] if it['mountPath'] == path]
    (volume,) = [it for it in pod['volumes'] if it['name'] == mount['name']]
    return volume


# -- The declaration -----------------------------------------------------------------------


def test_the_fetch_reads_the_reader_key_from_the_secret_its_sealed_secret_becomes(applied: Run) -> None:
    (key,) = _named(applied, SEALED_SECRET, READER.name)
    secret = key['spec']['template']['metadata']['name']
    references = [
        it['valueFrom']['secretKeyRef'] for it in _fetch(applied)['env'] if 'secretKeyRef' in it.get('valueFrom', {})
    ]

    assert key['metadata']['namespace'] == ETCD_RESTORE_VERIFY.namespace
    assert {it['name'] for it in references} == {secret}
    assert sorted(it['key'] for it in references) == sorted(key['spec']['encryptedData'])


def test_the_identity_the_script_reads_is_the_key_of_the_secret_its_sealed_secret_becomes(applied: Run) -> None:
    (sealed_identity,) = _named(applied, SEALED_SECRET, IDENTITY.name)
    pod = _pod(applied)
    container = _container(applied)
    path = _environment(container)['IDENTITY']
    directory, _, key = path.rpartition('/')
    volume = _volume(pod, container, directory)

    assert sealed_identity['metadata']['namespace'] == ETCD_RESTORE_VERIFY.namespace
    assert volume['secret']['secretName'] == sealed_identity['spec']['template']['metadata']['name']
    assert key in sealed_identity['spec']['encryptedData']


@pytest.mark.parametrize('which', ['fetch', 'run'])
def test_each_script_is_the_config_map_its_command_runs_from(applied: Run, which: str) -> None:
    pod = _pod(applied)
    container = _fetch(applied) if which == 'fetch' else _container(applied)
    (shell,) = _named(applied, CONFIGMAP, VERIFY_SHELL_CONFIGMAP)
    script = container['command'][-1]
    directory, _, name = script.rpartition('/')
    volume = _volume(pod, container, directory)

    assert volume['configMap']['name'] == shell['metadata']['name']
    assert shell['metadata']['namespace'] == ETCD_RESTORE_VERIFY.namespace
    assert name in shell['data']


def test_the_pod_holds_no_kubernetes_or_talos_credential(applied: Run) -> None:
    """It speaks B2 and its own loopback: no service account token, and nothing of Talos' Secret."""
    pod = _pod(applied)
    secrets = {it['secret']['secretName'] for it in pod['volumes'] if 'secret' in it}

    assert pod['automountServiceAccountToken'] is False
    assert secrets == {IDENTITY.name}


@pytest.mark.parametrize('which', ['fetch', 'run'])
def test_the_working_directory_is_in_memory_and_fills_before_the_containers_memory_does(
    applied: Run, which: str
) -> None:
    """The plaintext keyspace never reaches a disk, and a database that outgrows the directory fails naming the directory.

    A memory-backed directory is charged to the container that writes it, so
    a limit under the directories' bounds and the processes' share would end
    an outgrown run as an out-of-memory kill, which names nothing, rather
    than as `no space left on device`.
    """
    pod = _pod(applied)
    container, processes = (
        (_fetch(applied), FETCH_PROCESS_MEMORY_MIB)
        if which == 'fetch'
        else (_container(applied), VERIFY_PROCESS_MEMORY_MIB)
    )
    work = _volume(pod, container, _environment(container)['WORK'])['emptyDir']
    in_memory = sum(
        quantity(it['emptyDir']['sizeLimit'])
        for it in pod['volumes']
        if it.get('emptyDir', {}).get('medium') == 'Memory'
    )

    assert work['medium'] == 'Memory'
    assert quantity(container['resources']['limits']['memory']) >= in_memory + processes * MIB


def test_every_container_requests_and_is_limited_in_cpu_and_memory(applied: Run) -> None:
    """The pod may be scheduled to a cloud node, where etcd shares the cores (workloads.md §1)."""
    pod = _pod(applied)
    containers = [*pod.get('initContainers', []), *pod['containers']]

    assert containers
    for container in containers:
        resources = container['resources']
        for resource in ('cpu', 'memory'):
            request, limit = resources['requests'][resource], resources['limits'][resource]
            assert quantity(request) <= quantity(limit), (container['name'], resource)


# -- The scripts, run ----------------------------------------------------------------------


@dataclass(frozen=True)
class Image:
    """An image's busybox applets, and a directory of the binaries named of it."""

    pin: str
    names: tuple[str, ...]
    applets: Path
    binaries: Path

    def binary(self, name: str) -> str:
        return str(self.binaries / name)

    @property
    def path(self) -> str:
        """The `PATH` a script of the image runs under: its binaries, then its busybox."""
        return f'{self.binaries}:{self.applets}'


def _image(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, pin: str, names: tuple[str, ...]
) -> Image:
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    pinned = image_busybox.pinned(pin)
    applets = image_busybox.applets(image_busybox.extracted(pinned, cache), tmp_path_factory.mktemp('busybox'))
    binaries = tmp_path_factory.mktemp('binaries')
    for name in names:
        (binaries / name).symlink_to(image_busybox.copied(pinned, f'{BINARY_DIR}/{name}', cache))
    return Image(pin, names, applets, binaries)


@pytest.fixture(scope='module', name='image')
def image_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Image:
    """The run's image, `etcd-age`."""
    return _image(request, tmp_path_factory, PIN, BINARIES)


@pytest.fixture(scope='module', name='bucket_image')
def bucket_image_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Image:
    """The fetch's image, rclone's."""
    return _image(request, tmp_path_factory, BUCKET_PIN, BUCKET_BINARIES)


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


def _wait_healthy(image: Image, endpoint: str) -> None:
    """Until the etcd at `endpoint` answers healthy, with a stop-loss bound."""
    bound = time.monotonic() + START_TIMEOUT
    while (
        process_sessions.run(
            [image.binary('etcdctl'), '--endpoints', endpoint, 'endpoint', 'health'], timeout=COMMAND_TIMEOUT
        ).returncode
        != 0
    ):
        assert time.monotonic() < bound, f'the fixture etcd at {endpoint} did not answer healthy'
        time.sleep(0.1)


def _snapshot(image: Image, into: Path, key: str) -> Path:
    """A snapshot of a fresh etcd holding `key`, saved as `etcdctl` streams a member's, its hash at the end."""
    client, peer = (f'http://127.0.0.1:{port}' for port in _free_ports(2))
    data, saved = into / 'data', into / 'snapshot.db'
    etcdctl = [image.binary('etcdctl'), '--endpoints', client]
    with process_sessions.started(
        [
            image.binary('etcd'),
            '--name=fixture',
            f'--data-dir={data}',
            f'--listen-client-urls={client}',
            f'--advertise-client-urls={client}',
            f'--listen-peer-urls={peer}',
            f'--initial-advertise-peer-urls={peer}',
            f'--initial-cluster=fixture={peer}',
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ):
        _wait_healthy(image, client)
        _ = process_sessions.run([*etcdctl, 'put', key, 'a value'], timeout=COMMAND_TIMEOUT, check=True)
        _ = process_sessions.run([*etcdctl, 'snapshot', 'save', str(saved)], timeout=COMMAND_TIMEOUT, check=True)
    shutil.rmtree(data)
    return saved


@pytest.fixture(scope='module', name='snapshots')
def snapshots_fixture(image: Image, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """`whole`, a snapshot holding `VERIFY_KEY`; `keyless`, one holding another key alone; `corrupt`, `whole` with a byte flipped."""
    whole = _snapshot(image, tmp_path_factory.mktemp('whole'), VERIFY_KEY)
    keyless = _snapshot(image, tmp_path_factory.mktemp('keyless'), '/registry/namespaces/default')
    corrupt = tmp_path_factory.mktemp('corrupt') / 'snapshot.db'
    data = bytearray(whole.read_bytes())
    data[len(data) // 2] ^= 0xFF
    _ = corrupt.write_bytes(bytes(data))
    return {'whole': whole, 'keyless': keyless, 'corrupt': corrupt}


@pytest.fixture(scope='module', name='identities')
def identities_fixture() -> tuple[age.Identity, age.Identity]:
    """The verify's identity, and another one a snapshot can be encrypted to instead."""
    return age.generate(), age.generate()


class Verify:
    """The declared pod's two containers, run in turn, mapped onto the case's directories, against the local S3 server."""

    def __init__(
        self,
        run: Run,
        images: tuple[Image, Image],
        tmp_path: Path,
        identity: age.Identity,
        server: s3_server.S3Server,
    ) -> None:
        self.fetch, self.container = _fetch(run), _container(run)
        self.bucket_image, self.image = images
        self.server = server
        self.endpoint = server.endpoint
        shell, identities, self.work = tmp_path / 'shell', tmp_path / 'identity', tmp_path / 'work'
        self.scratch = tmp_path / 'scratch'
        for directory in (shell, identities, self.work, self.scratch):
            directory.mkdir()
        for name, text in VERIFY_SHELL.items():
            _ = (shell / name).write_text(text)
        self.environment = _environment(self.container)
        fetch = _environment(self.fetch)
        self.bucket = fetch['BUCKET'].removeprefix(f'{bucket.REMOTE}:')
        server.bucket(self.bucket)
        _, _, key = self.environment['IDENTITY'].rpartition('/')
        _ = (identities / key).write_text(f'{identity.secret}\n')
        self.local = {
            VERIFY_SHELL_DIR: str(shell),
            VERIFY_IDENTITY_DIR: str(identities),
            VERIFY_WORK_DIR: str(self.work),
        }
        snapshot_job = _environment(_pod(run, ETCD_SNAPSHOT.cronjob)['containers'][0])
        #: How the snapshot job names an object: `<S3_PREFIX>/<CLUSTER_NAME>-<RFC 3339 UTC>.snap.age`
        #: (`pkg/s3/s3.go`, `pkg/talos/talos.go` at talos-backup v0.1.0).
        self.object_stem = f'{snapshot_job["S3_PREFIX"]}/{snapshot_job["CLUSTER_NAME"]}-'
        self.max_age = dt.timedelta(seconds=int(fetch['MAX_AGE']))

    def here(self, value: str) -> str:
        """`value` with each path of the pod written as the case's directory for it."""
        for remote, path in self.local.items():
            value = value.replace(remote, path)
        return value

    def upload(self, snapshot: Path, taken: dt.datetime, recipients: Sequence[str]) -> str:
        """`snapshot`, encrypted by the image's `age` to `recipients`, as the object of a snapshot taken at `taken`."""
        name = f'{self.object_stem}{taken.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}.snap.age'
        return self.put(name, snapshot, recipients)

    def put(self, name: str, snapshot: Path, recipients: Sequence[str]) -> str:
        target = self.scratch / 'ciphertext'
        _ = process_sessions.run(
            [
                self.image.binary('age'),
                *(arg for recipient in recipients for arg in ('-r', recipient)),
                '-o',
                str(target),
                str(snapshot),
            ],
            timeout=COMMAND_TIMEOUT,
            check=True,
        )
        self.server.put(self.bucket, name, target.read_bytes())
        target.unlink()
        return name

    def _environment(self, container: Mapping[str, Any]) -> dict[str, str]:
        """`container`'s environment as the kubelet hands it over, the account's endpoint and the key the server's."""
        halves = {'AWS_ACCESS_KEY_ID': self.server.key.id, 'AWS_SECRET_ACCESS_KEY': self.server.key.secret}
        environment: dict[str, str] = {}
        for it in container['env']:
            if 'value' not in it:
                environment[it['name']] = halves[it['valueFrom']['secretKeyRef']['key']]
            elif it['value'] == conventions.B2_ACCOUNT.s3_endpoint:
                environment[it['name']] = self.endpoint
            else:
                environment[it['name']] = self.here(it['value'])
        return environment

    def _run(self, container: Mapping[str, Any], image: Image, **extra: str) -> subprocess.CompletedProcess[str]:
        environment = {'PATH': image.path, **self._environment(container), **extra}
        argv = [str(image.applets / 'sh') if arg == SHELL else self.here(arg) for arg in container['command']]
        return process_sessions.run(argv, env=environment, text=True, timeout=RUN_TIMEOUT)

    def run(self) -> subprocess.CompletedProcess[str]:
        """The fetch, and the run where the fetch succeeded, their output joined and the exit status the last one's."""
        fetched = self._run(self.fetch, self.bucket_image)
        if fetched.returncode != 0:
            return fetched
        client, peer = _free_ports(2)
        verified = self._run(self.container, self.image, CLIENT_PORT=str(client), PEER_PORT=str(peer))
        return subprocess.CompletedProcess(
            verified.args, verified.returncode, fetched.stdout + verified.stdout, fetched.stderr + verified.stderr
        )


@pytest.fixture(name='server')
def server_fixture() -> Iterator[s3_server.S3Server]:
    with s3_server.serving() as server:
        yield server


@pytest.fixture(name='verify')
def verify_fixture(
    applied: Run,
    image: Image,
    bucket_image: Image,
    tmp_path: Path,
    identities: tuple[age.Identity, age.Identity],
    server: s3_server.S3Server,
) -> Verify:
    return Verify(applied, (bucket_image, image), tmp_path, identities[0], server)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _ok(run: subprocess.CompletedProcess[str], name: str) -> None:
    assert run.returncode == 0, run.stderr
    (last,) = run.stdout.splitlines()[-1:]
    assert last.startswith('ok: ') and name in last, run.stdout


def _failed(run: subprocess.CompletedProcess[str], step: str, *named: str) -> str:
    """The `FAILED <step>` line of a run that failed there, which names each of `named`."""
    assert run.returncode != 0, run.stdout
    lines = [it for it in run.stderr.splitlines() if it.startswith('FAILED ')]
    assert lines, run.stderr
    (line,) = lines
    assert line.startswith(f'FAILED {step}: '), line
    for it in named:
        assert it in line, line
    return line


@pytest.mark.parametrize('which', ['fetch', 'run'])
def test_each_script_runs_under_the_busybox_and_binaries_of_its_containers_own_image(
    image: Image, bucket_image: Image, which: str
) -> None:
    """The files the suite runs are each image's own, byte for byte, by the sums the image computes itself."""
    ran = bucket_image if which == 'fetch' else image
    pin = image_busybox.pinned(ran.pin)
    *loader, binary = image_busybox.launched(ran.applets / 'sh')
    interpreter = image_busybox.interpreter(binary.read_bytes())
    named = {
        image_busybox.BINARY: binary,
        **({interpreter: loader[0]} if interpreter is not None and loader else {}),
        **{f'{BINARY_DIR}/{it}': (ran.binaries / it).resolve() for it in ran.names},
    }

    in_image = image_busybox.sums_in(pin, *named)

    assert {path: image_busybox.sha256(local) for path, local in named.items()} == in_image


def test_the_newest_snapshot_restores_and_the_line_names_it(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    """Listed under the window, downloaded, decrypted, restored and served."""
    name = verify.upload(snapshots['whole'], _now() - dt.timedelta(minutes=35), [identities[0].public])

    _ok(verify.run(), name)


@pytest.mark.parametrize('corrupt', ['newest', 'older'])
def test_the_newest_snapshot_is_the_one_read(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity], corrupt: str
) -> None:
    """A corrupt newest fails at the restore whatever is older, and a corrupt older one is never read.

    The corrupt snapshot has one byte flipped before it was encrypted, so it
    decrypts and only etcd's own hash refuses it: the first case is what
    proves that check bites.
    """
    recipient = [identities[0].public]
    older = verify.upload(
        snapshots['corrupt' if corrupt == 'older' else 'whole'], _now() - dt.timedelta(minutes=65), recipient
    )
    newest = verify.upload(
        snapshots['corrupt' if corrupt == 'newest' else 'whole'], _now() - dt.timedelta(minutes=5), recipient
    )

    run = verify.run()

    if corrupt == 'newest':
        _failed(run, 'restore', newest)
    else:
        _ok(run, newest)
        assert older not in run.stdout


def test_a_snapshot_not_encrypted_to_the_verifys_recipient_fails_naming_the_identity(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    name = verify.upload(snapshots['whole'], _now() - dt.timedelta(minutes=5), [identities[1].public])

    run = verify.run()

    _failed(run, 'decrypt', name, verify.here(verify.environment['IDENTITY']))


@pytest.mark.parametrize('held', ['older than the window', 'nothing'])
def test_no_snapshot_inside_the_window_is_stale(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity], held: str
) -> None:
    """The newest snapshot older than the snapshot job's own `max_age`, or none at all: stale, either way."""
    if held != 'nothing':
        _ = verify.upload(snapshots['whole'], _now() - verify.max_age - MARGIN, [identities[0].public])

    run = verify.run()

    _failed(run, 'stale', f'{verify.object_stem.rpartition("/")[0]}/')


def test_a_snapshot_just_inside_the_window_passes(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    name = verify.upload(snapshots['whole'], _now() - verify.max_age + MARGIN, [identities[0].public])

    _ok(verify.run(), name)


def test_a_snapshot_without_the_key_fails_naming_the_key(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    """A snapshot of a member that holds no Kubernetes state restores and serves, and is still no recovery."""
    name = verify.upload(snapshots['keyless'], _now() - dt.timedelta(minutes=5), [identities[0].public])

    run = verify.run()

    _failed(run, 'key', name, VERIFY_KEY)


def test_a_name_of_another_form_inside_the_window_fails_naming_it(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    """talos-backup naming its objects another way is a change the restore runbook reads the name by too."""
    _ = verify.upload(snapshots['whole'], _now() - dt.timedelta(minutes=30), [identities[0].public])
    stamp = (_now() - dt.timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
    odd = verify.put(f'{verify.object_stem}{stamp}.snap', snapshots['whole'], [identities[0].public])

    run = verify.run()

    _failed(run, 'name', odd)


def test_a_bucket_that_does_not_answer_fails_at_the_listing(
    verify: Verify, snapshots: Mapping[str, Path], identities: tuple[age.Identity, age.Identity]
) -> None:
    _ = verify.upload(snapshots['whole'], _now() - dt.timedelta(minutes=5), [identities[0].public])
    (port,) = _free_ports(1)
    verify.endpoint = f'http://{s3_server.HOST}:{port}'

    run = verify.run()

    _failed(run, 'list', f'{verify.object_stem.rpartition("/")[0]}/')
