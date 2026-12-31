"""A metrics store's backup pod against what it runs under and what it reads: the `restricted` level, and a restored store.

The program runs whole against mocks (`k8s_base_installation`), and what it
declares is then run for real. The API server the cluster runs
(`tests/control_plane.py`) judges each backup against the `restricted` level.
The pinned store, `vmbackup` and `vmrestore`, each out of the image its
declaration names, hold a restored store to be one its backup reads: each step
runs in one container as the user its pod declares, over a claim's root as the
kubelet gives it to the store's group.

What the pods' scripts do is held in `tests/test_monitoring.py`.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import image_busybox
import pinned_image
import process_sessions
import pytest
import pytest_asyncio
from control_plane import CASE_TIMEOUT, SERVER_PINS, ApiServer, running, typed
from k8s_base_installation import VERSIONS_CONFIG, Run, applied

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.monitoring import stores
from kluster.lib.versions import ImagePin

pytestmark = pytest.mark.images(
    pinned_image.pinned('metrics-history'),
    pinned_image.pinned('metrics-backup'),
    pinned_image.pinned('metrics-restore'),
    *SERVER_PINS,
)

CRONJOB = 'kubernetes:batch/v1:CronJob'
VM_SINGLE = 'kubernetes:operator.victoriametrics.com/v1beta1:VMSingle'
#: The logical name of the monitoring stack's chart, which declares the recent store.
STACK = 'monitoring'

#: The label a container started here carries, the census of what a run left.
LABEL = f'kluster-test={Path(__file__).stem}'

STORES = [pytest.param(name, id=name) for name in schedule.METRICS_BACKUPS]


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole `k8s-base` program against a `physical` that has published every output."""
    return await applied()


def backup_job(run: Run, store: str) -> dict[str, Any]:
    """The backup CronJob of `store`, as the program declares it."""
    (job,) = [
        it.inputs
        for it in run.monitor.of_type(CRONJOB)
        if it.inputs['metadata']['name'] == schedule.METRICS_BACKUPS[store].cronjob
    ]
    return job


def backup_pod(run: Run, store: str) -> dict[str, Any]:
    """The spec of the pod `store`'s backup runs in."""
    return backup_job(run, store)['spec']['jobTemplate']['spec']['template']['spec']


# -- The level ------------------------------------------------------------------

#: A namespace whose pods are warned about against `restricted`, as the
#: cluster warns of every namespace's.
WARNED = 'warned'


def warnings(apiserver: ApiServer, job: Mapping[str, Any]) -> str:
    """What the API server warns the client that creates `job` of, which `kubectl` writes to its standard error."""
    placed = {**job, 'metadata': {'name': job['metadata']['name'], 'namespace': WARNED}}
    done = apiserver.written('create', typed('batch/v1', 'CronJob', placed))
    assert done.returncode == 0, done.stderr
    return done.stderr


@pytest.fixture(scope='module', name='apiserver')
def apiserver_fixture(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ApiServer]:
    """The control plane's API server, holding the one namespace `WARNED`."""
    pinned_image.require_podman("a backup's pod is judged by the API server image the cluster runs")
    with running(LABEL, tmp_path_factory.mktemp('apiserver')) as apiserver:
        namespace = {'metadata': {'name': WARNED, 'labels': {'pod-security.kubernetes.io/warn': 'restricted'}}}
        _ = apiserver.must('create', '-f', '-', document=typed('v1', 'Namespace', namespace))
        yield apiserver


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('store', STORES)
def test_a_backups_pod_meets_the_restricted_level(applied: Run, apiserver: ApiServer, store: str) -> None:
    """The API server warns of nothing, where it warns of the same job with one container's settings left out."""
    job = backup_job(applied, store)
    stripped = json.loads(json.dumps(job))
    stripped['spec']['jobTemplate']['spec']['template']['spec']['containers'][0].pop('securityContext', None)

    assert 'would violate PodSecurity' in warnings(apiserver, stripped)
    assert warnings(apiserver, job) == ''


# -- A restored store -----------------------------------------------------------

#: The bound on one command in the container: a stop-loss.
COMMAND_TIMEOUT = 30
STORE_BINARY = '/victoria-metrics-prod'
VMBACKUP = '/vmbackup-prod'
VMRESTORE = '/vmrestore-prod'

#: The store run over the directory `$1`, handed one sample and asked for a
#: snapshot, whose name is what this writes, then stopped and waited for. A
#: store that never answers is cut off at `COMMAND_TIMEOUT`.
SNAPSHOT = f"""
set -eu
{STORE_BINARY} -storageDataPath="$1" -retentionPeriod={conventions.duration(conventions.HISTORY_RETENTION)} >/store.log 2>&1 &
until wget -q -O /dev/null http://127.0.0.1:8428/health 2>/dev/null; do sleep 0.1; done
wget -q -O /dev/null --post-data='series 1' http://127.0.0.1:8428/api/v1/import/prometheus
wget -q -O - --post-data= http://127.0.0.1:8428/snapshot/create
kill $!
wait $!
"""

#: The data directory of the store the backup is first taken of, and the
#: directories the backups go to.
FIRST = '/first'
TAKEN = 'fs:///taken'
AGAIN = 'fs:///again'


@dataclass(frozen=True)
class Machine:
    """One container of the history store's image, holding a store's `vmbackup` and `vmrestore` beside it, whose directories are the volumes."""

    name: str

    def exec(self, *argv: str, user: str = '0:0') -> subprocess.CompletedProcess[str]:
        return process_sessions.run(
            ['podman', 'exec', '--user', user, self.name, *argv], text=True, timeout=COMMAND_TIMEOUT
        )

    def must(self, *argv: str) -> str:
        done = self.exec(*argv)
        assert done.returncode == 0, f'{argv}: {done.stdout}{done.stderr}'
        return done.stdout

    def snapshot(self, data: str) -> str:
        """The name of a snapshot the store takes of `data`, holding one sample more; the store has stopped after."""
        taken: dict[str, str] = json.loads(self.must('sh', '-c', SNAPSHOT, 'snapshot', data))
        return taken['snapshot']


def pin_of(image: str) -> ImagePin:
    """The pin the declared reference `image` is configured from."""
    return pinned_image.pinned(image_busybox.pins_of(VERSIONS_CONFIG)[image])


@pytest.fixture(name='machine')
def machine_fixture(
    applied: Run, store: str, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Machine]:
    """The machine for the case's `store`, whose backup and restore name the images of the two tools.

    The store itself is the history's for either: the recent one names no
    image, since its chart does, and the two are one release, which
    `tests/test_monitoring.py` holds.
    """
    pinned_image.require_podman("a restored store's files are read as the backup's user in the pinned images")
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    image = pinned_image.pulled(image_busybox.history_store_pin(applied.monitor, VERSIONS_CONFIG))
    binaries = {
        VMBACKUP: image_busybox.copied(pin_of(vmbackup_container(applied, store)['image']), VMBACKUP, cache),
        VMRESTORE: image_busybox.copied(pin_of(vmrestore_container(applied, store)['image']), VMRESTORE, cache),
    }
    name = f'kluster-test-restored-store-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = process_sessions.run(
            [
                'podman', 'run', '--detach', '--rm', '--name', name, '--label', LABEL,
                '--timeout', str(pinned_image.CONTAINER_TIMEOUT), process_sessions.LOG_TO_FILE,
                '--network', 'none', '--entrypoint', 'sleep', image, str(pinned_image.CONTAINER_TIMEOUT),
            ],
            timeout=COMMAND_TIMEOUT, check=True,
        )  # fmt: skip
        for path, binary in binaries.items():
            _ = process_sessions.run(
                ['podman', 'cp', str(binary), f'{name}:{path}'], timeout=COMMAND_TIMEOUT, check=True
            )
        yield Machine(name)


def store_spec(run: Run, store: str) -> dict[str, Any]:
    """The spec of `store`'s vmsingle, as the program declares it."""
    if store == conventions.RECENT_STORE:
        return run.values(STACK)['vmsingle']['spec']
    (history,) = run.monitor.of_type(VM_SINGLE)
    return history.inputs['spec']


def vmbackup_container(run: Run, store: str) -> dict[str, Any]:
    pod = backup_pod(run, store)
    (container,) = [it for it in [*pod['initContainers'], *pod['containers']] if VMBACKUP in it['command']]
    return container


def vmrestore_container(run: Run, store: str) -> dict[str, Any]:
    (container,) = [it for it in store_spec(run, store)['initContainers'] if VMRESTORE in it['command']]
    return container


def tool(container: dict[str, Any], binary: str) -> list[str]:
    """The `binary` command `container` declares, without the script around it.

    A case runs it with flags of its own after the declared ones. The flags
    it gives again each hold one value, of which the binary takes the last.
    """
    command: list[str] = container['command']
    return command[command.index(binary) :]


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('store', STORES)
def test_a_restored_store_is_one_its_backup_reads(applied: Run, machine: Machine, store: str) -> None:
    """`vmrestore` writes files their owner alone may read, which the store's snapshots link to, and the backup is not their owner.

    A `vmbackup` that cannot read one has already deleted the marker that the
    backup in the bucket is complete, without which `vmrestore` refuses it.
    """
    restore = vmrestore_container(applied, store)
    vmbackup = vmbackup_container(applied, store)
    assert 'securityContext' not in restore, 'the restore runs as its image does'
    assert not {'runAsUser', 'runAsGroup'} & vmbackup.get('securityContext', {}).keys(), (
        "the backup runs as its pod's user"
    )
    user, group = (int(backup_pod(applied, store)['securityContext'][it]) for it in ('runAsUser', 'runAsGroup'))

    copy = tool(vmbackup, VMBACKUP)
    snapshot = machine.snapshot(FIRST)
    _ = machine.must(*copy, f'-storageDataPath={FIRST}', f'-snapshotName={snapshot}', f'-dst={TAKEN}')

    # The claim's root as the kubelet gives it to the store's group, and the work volume as the check leaves it.
    given = int(store_spec(applied, store)['securityContext']['fsGroup'])
    _ = machine.must('install', '-d', '-g', str(given), '-m', '2770', stores.DATA_DIR)
    _ = machine.must('mkdir', '-p', stores.WORK_DIR)
    _ = machine.must('sh', '-c', f'echo restore >{stores.WORK_DIR}/decision')
    settings = [f'{it["name"]}={it["value"]}' for it in restore['env'] if 'value' in it]
    _ = machine.must('env', *settings, *restore['command'], f'-src={TAKEN}')

    snapshot = machine.snapshot(stores.DATA_DIR)
    _ = machine.must('install', '-d', '-o', str(user), AGAIN.removeprefix('fs://'))
    done = machine.exec(*copy, f'-snapshotName={snapshot}', f'-dst={AGAIN}', user=f'{user}:{group}')

    assert done.returncode == 0, done.stdout + done.stderr


# -- The HTTP server's tripwire -------------------------------------------------


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('store', [conventions.HISTORY_STORE])
def test_the_pinned_tools_still_panic_on_an_http_server_that_never_started(
    applied: Run, machine: Machine, store: str
) -> None:
    """Each binary, run as the cluster runs it, ends its copy with status 0, and given an address for its HTTP server it panics.

    The server reads its certificate before it registers, and here the
    certificate is a FIFO nothing writes, so a server that is started never
    registers, and the panic is certain. A release that waits for its server
    waits on that FIFO too, and fails this case as the command's
    `TimeoutExpired`, which also says that the panic is gone.
    """
    snapshot = machine.snapshot(FIRST)
    _ = machine.must('mkfifo', '/certificate')
    unstarted = ('-tls', '-tlsCertFile=/certificate', '-tlsKeyFile=/certificate')
    source = (f'-storageDataPath={FIRST}', f'-snapshotName={snapshot}')
    backup = [*tool(vmbackup_container(applied, store), VMBACKUP), *source, f'-dst={TAKEN}']
    restore = [*tool(vmrestore_container(applied, store), VMRESTORE), f'-src={TAKEN}']

    for command in (backup, restore):
        done = machine.exec(*command, *unstarted)
        assert done.returncode == 0, (
            f'{command[0]} fails as the cluster runs it, where no HTTP server can start\n{done.stderr}'
        )

        done = machine.exec(*command, *unstarted, '-httpListenAddr=:8420')
        assert done.returncode != 0 and 'BUG: there is no server at' in done.stderr, (
            f'{command[0]} no longer panics on a server that never started: once neither binary does, '
            '`_NO_HTTP_SERVER` of `components.monitoring.stores` goes, from both commands that carry it, and '
            f'this case with it\n{done.stderr}'
        )
