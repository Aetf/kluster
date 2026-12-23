"""hath, declared against mocks, and its client, its liveness probe and its exporter run from the pinned images as the pods run them.

Every row here is the test's own: a raw port on TCP at the `Dedicated` front,
under a name and port no census row carries. So what is held is how the row a
component is handed decides what it declares, never what the census happens to
say. The pin in the declared cases and the ciphertexts are the test's own too.

The cases that read the image, or run the client or its liveness probe, use
the image `Pulumi.yaml` pins, with podman, as the pod runs it: the declared
user, group, environment and command, with every capability dropped, a
read-only root filesystem and no network, and each directory the pod mounts a
scratch filesystem. The exporter's cases run its pinned image the same way,
with its declared configuration and a log directory of the case's own at the
path the pod mounts the claim's, read-only. A case whose file appears after
the exporter's start has it look for the file more often than declared
(`REFRESH`); the one whose file is there from the start runs the
configuration as declared, every byte. One container of the client's image,
which shares the exporter's network namespace, reads what it serves for as
long as the case asks, and a case waits on what it reports, never on time.
They run as `pinned_image` has it: skipped where podman is not on `PATH`,
failed on CI's runner, which has podman, the image pulled by its digest, and
every container carrying `--rm`, a `--timeout` and the module's label
(framework/testing.md §1).

Literals written here are the upstream projects' contracts: the lines the
client logs as it reads its login, as its start is refused and as it counts
its contacts with the network and the requests it answers, the files it logs
to and the form of each line there, the `<id>-<key>` form of that login,
Kubernetes' Pod Security label and its field names, LB IPAM's annotation, and
the Prometheus exposition format the exporter serves.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import process_sessions
import pytest
import pytest_asyncio
from apps_hath import CIPHERTEXT, CIPHERTEXT_DATA, CLIENT, EXPORTER, IMAGE, SERVE
from exposure_fronts import DEDICATED_NODE_ADDRESS, FRONTS
from mock_monitor import Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster import conventions
from kluster.components.apps import hath as hath_app
from kluster.components.apps.exposure import LB_IPAM_IPS, WORLD_ENTITY
from kluster.components.apps.hath import Hath
from kluster.components.monitoring.operator_objects import type_token
from kluster.conventions.routes import REWRITE, Balancer, Exposure, Host, Port, Route, SiteForward, Vip
from kluster.lib.k8s import POD_SECURITY_ENFORCE_LABEL, PodSecurity

SERVICE = 'kubernetes:core/v1:Service'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
SEALED = 'crds:bitnami.com/v1alpha1:SealedSecret'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
POD_SCRAPE = type_token('VMPodScrape')


def declare(**changed: Any) -> None:
    arguments: dict[str, Any] = {
        'exposure': CLIENT,
        'image': IMAGE,
        'exporter': EXPORTER,
        'login': CIPHERTEXT,
        'fronts': FRONTS,
    } | changed
    _ = Hath('hath', **arguments)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The client as the `apps` program declares it."""
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        declare()
    return monitor


def in_namespace(monitor: Recorder, typ: str) -> list[dict[str, Any]]:
    return [it.inputs for it in monitor.of_type(typ) if it.inputs['metadata'].get('namespace') == hath_app.NAMESPACE]


def deployment_of(monitor: Recorder, name: str = hath_app.NAME) -> dict[str, Any]:
    (deployment,) = [it for it in in_namespace(monitor, DEPLOYMENT) if it['metadata']['name'] == name]
    return deployment


def pod_of(monitor: Recorder, name: str = hath_app.NAME) -> dict[str, Any]:
    return deployment_of(monitor, name)['spec']['template']


def client(monitor: Recorder) -> dict[str, Any]:
    (found,) = pod_of(monitor)['spec']['containers']
    return found


def exporter(monitor: Recorder) -> dict[str, Any]:
    (found,) = pod_of(monitor, hath_app.EXPORTER)['spec']['containers']
    return found


#: Both pods: the client's and the exporter's.
PODS = (hath_app.NAME, hath_app.EXPORTER)


def environment(monitor: Recorder) -> dict[str, str]:
    return {it['name']: it['value'] for it in client(monitor).get('env', [])}


def mounts(monitor: Recorder) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """Each mount of the client, by the path it is mounted at, with its volume."""
    volumes = {it['name']: it for it in pod_of(monitor)['spec']['volumes']}
    return {it['mountPath']: (it, volumes[it['name']]) for it in client(monitor)['volumeMounts']}


def cache_claim(monitor: Recorder) -> dict[str, Any]:
    (found,) = in_namespace(monitor, CLAIM)
    return found


# -- the pod -------------------------------------------------------------------


@pytest.mark.parametrize('pod', PODS)
def test_the_pod_runs_as_a_numeric_user_that_is_not_root_and_escalates_nothing(declared: Recorder, pod: str) -> None:
    """Neither image names a user that is not root, and `restricted`, which the namespace is held to, refuses a pod that does not."""
    (namespace,) = [it.inputs for it in declared.of_type(NAMESPACE)]
    spec = pod_of(declared, pod)['spec']
    context = spec['securityContext']

    assert namespace['metadata']['name'] == hath_app.NAMESPACE
    assert namespace['metadata']['labels'][POD_SECURITY_ENFORCE_LABEL] == PodSecurity.RESTRICTED
    assert context['runAsNonRoot'] is True
    # The mock hands numbers back as floats, so the user is held to a whole one.
    assert context['runAsUser'] == int(context['runAsUser']) > 0
    assert context['seccompProfile'] == {'type': 'RuntimeDefault'}
    for each in spec['containers']:
        assert each['securityContext']['allowPrivilegeEscalation'] is False
        assert each['securityContext']['capabilities'] == {'drop': ['ALL']}
        assert each['securityContext']['readOnlyRootFilesystem'] is True


def test_each_container_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    assert client(declared)['image'] == str(IMAGE)
    assert exporter(declared)['image'] == str(EXPORTER)


@pytest.mark.parametrize('pod', PODS)
def test_every_container_is_held_to_a_cpu_and_a_memory_limit(declared: Recorder, pod: str) -> None:
    """Both run beside etcd, where a closed binary serving the public, or a reader of what it writes, takes no more than its limit."""
    for each in pod_of(declared, pod)['spec']['containers']:
        assert {'cpu', 'memory'} <= each['resources']['limits'].keys()


def test_there_is_never_a_second_client_under_the_login(declared: Recorder) -> None:
    """The network refuses two clients online under one login, so a rollout stops the old pod before the new one starts."""
    deployment = deployment_of(declared)

    assert deployment['spec']['replicas'] == 1
    assert deployment['spec']['strategy']['type'] == 'Recreate'


# -- the cache -------------------------------------------------------------------


def test_the_cache_is_claimed_under_its_node_volumes_class_protected(declared: Recorder) -> None:
    """The class's allowed topology is the node carrying the volume, and the class retains a claim's data; the claim is protected too."""
    found = cache_claim(declared)
    (logical,) = [
        it.name for it in declared.of_type(CLAIM) if it.inputs['metadata']['name'] == found['metadata']['name']
    ]

    assert found['spec']['storageClassName'] == conventions.node_volume_class(hath_app.CACHE_VOLUME)
    assert declared.options_of(logical, CLAIM).protect is True


def test_nothing_backs_the_cache_up_and_the_namespace_is_no_backed_one(declared: Recorder) -> None:
    """The cache's redundancy is the network's, so the claim takes `off`: no restic source, no repository, and no writer key to mint."""
    assert [it for it in in_namespace(declared, SOURCE) if 'restic' in it['spec']] == []
    assert [it['metadata']['name'] for it in in_namespace(declared, SEALED)] == [hath_app.PORTED.name]
    assert hath_app.NAMESPACE not in conventions.BACKED_NAMESPACES


def test_the_pod_selects_no_node_and_runs_at_the_held_priority(declared: Recorder) -> None:
    """Its claim's class places it on the volume's node, which is all that holds it there."""
    spec = pod_of(declared)['spec']

    assert 'nodeSelector' not in spec
    assert 'affinity' not in spec
    assert spec['priorityClassName'] == conventions.HELD_PRIORITY_CLASS


def test_every_directory_the_client_is_handed_is_a_directory_of_the_cache_claim(declared: Recorder) -> None:
    """The client's state sits beside its cache, so the claim holds all of what a move carries."""
    found = mounts(declared)

    for directory in hath_app.DIRECTORIES:
        mount, volume = found[f'{hath_app.ROOT}/{directory}']
        assert mount['subPath'] == directory
        assert volume['persistentVolumeClaim']['claimName'] == cache_claim(declared)['metadata']['name']


def test_a_cache_volume_off_the_dedicated_node_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client is reached at the dedicated node's address, and would run where its volume is."""
    monkeypatch.setattr(
        conventions, 'NODE_VOLUMES', {hath_app.CACHE_VOLUME: conventions.NodeVolumeEntry(node='cp2', size_gb=55)}
    )

    with pytest.raises(ValueError, match=r'must follow the dedicated VIP \(`FOLLOWS_DEDICATED_VIP`\)'):
        declare()


# -- the login -------------------------------------------------------------------

#: The read bits of a file's mode: its group's, everyone's.
GROUP_READ, OTHER_READ = 0o040, 0o004


def test_the_login_is_the_ported_ciphertext_opened_in_the_namespace_it_was_sealed_to(declared: Recorder) -> None:
    (sealed,) = in_namespace(declared, SEALED)

    assert sealed['metadata']['name'] == hath_app.PORTED.name
    assert sealed['spec']['encryptedData'] == CIPHERTEXT_DATA
    assert sealed['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}


def test_the_login_is_the_one_file_the_client_reads_and_the_pod_can_read_it(declared: Recorder) -> None:
    """The kubelet writes a Secret's file as root, so the pod's user reads it by its group, with `fsGroup`, or as anyone."""
    mount, volume = mounts(declared)[hath_app.LOGIN]
    (sealed,) = in_namespace(declared, SEALED)
    context = pod_of(declared)['spec']['securityContext']
    mode = int(volume['secret'].get('defaultMode', 0o644))

    assert volume['secret']['secretName'] == sealed['metadata']['name']
    assert mount['subPath'] in sealed['spec']['encryptedData']
    assert mount['readOnly'] is True
    assert mode & OTHER_READ or (mode & GROUP_READ and context.get('fsGroup') is not None), oct(mode)


# -- the raw port --------------------------------------------------------------


def test_the_client_listens_on_the_port_its_service_at_the_dedicated_address_forwards_to(declared: Recorder) -> None:
    """The port is the client's argument, and the one Service, at the dedicated address, and the world's allow select the pod."""
    labels = pod_of(declared)['metadata']['labels']
    (service,) = in_namespace(declared, SERVICE)
    (allow,) = [
        it
        for it in in_namespace(declared, POLICY)
        if any(WORLD_ENTITY in rule.get('fromEntities', []) for rule in it.get('spec', {}).get('ingress', []))
    ]

    assert environment(declared)['EXTRA_ARGS'].split() == [f'--port={SERVE.port}']
    assert {(it['containerPort'], it['protocol']) for it in client(declared)['ports']} == {(SERVE.port, 'TCP')}
    assert service['metadata']['annotations'][LB_IPAM_IPS] == DEDICATED_NODE_ADDRESS
    assert service['spec']['selector'].items() <= labels.items()
    assert {(it['targetPort'], it['protocol']) for it in service['spec']['ports']} == {(SERVE.port, 'TCP')}
    assert allow['spec']['endpointSelector']['matchLabels'].items() <= labels.items()


@pytest.mark.parametrize(
    'exposure',
    [
        pytest.param(Exposure(routes=(Route('hh-web', lan=REWRITE),), ports=(SERVE,)), id='a-route'),
        pytest.param(
            Exposure(ports=(SERVE, Port('hh-other', 60124, conventions.Transports.TCP, lan=Vip('hh-other')))),
            id='two-ports',
        ),
    ],
)
def test_an_exposure_other_than_one_raw_port_is_refused(exposure: Exposure) -> None:
    with pytest.raises(ValueError, match='one raw port alone'):
        declare(exposure=exposure)


@pytest.mark.parametrize(
    'internet',
    [
        pytest.param(Balancer((Host('hh-serve'),)), id='the-balancer'),
        pytest.param(SiteForward(), id='the-site-forward'),
    ],
)
def test_a_port_at_any_front_but_the_dedicated_one_is_refused(internet: Balancer | SiteForward) -> None:
    """The network tests the port at the address the client's calls leave from, which only the dedicated front is."""
    with pytest.raises(ValueError, match="the dedicated node's own"):
        declare(exposure=Exposure(ports=(Port('hh-serve', 60123, conventions.Transports.TCP, internet=internet),)))


@pytest.mark.parametrize('transports', [conventions.Transports.UDP, conventions.Transports.TCP_AND_UDP])
def test_a_port_on_another_transport_is_refused(transports: conventions.Transports) -> None:
    with pytest.raises(ValueError, match='over TCP alone'):
        declare(exposure=Exposure(ports=(Port('hh-serve', 60123, transports, internet=SERVE.internet),)))


# -- the exporter --------------------------------------------------------------


def exporter_mounts(monitor: Recorder) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """Each mount of the exporter, by the path it is mounted at, with its volume."""
    volumes = {it['name']: it for it in pod_of(monitor, hath_app.EXPORTER)['spec']['volumes']}
    return {it['mountPath']: (it, volumes[it['name']]) for it in exporter(monitor)['volumeMounts']}


def test_the_exporter_reaches_the_claim_through_the_clients_log_directory_alone_read_only(declared: Recorder) -> None:
    """It reads the file the client writes there, and writes nothing of the client's: its cache, its state, its login."""
    claim_name = cache_claim(declared)['metadata']['name']
    of_claim = [
        (path, mount, volume)
        for path, (mount, volume) in exporter_mounts(declared).items()
        if volume.get('persistentVolumeClaim', {}).get('claimName') == claim_name
    ]

    ((path, mount, volume),) = of_claim
    assert hath_app.LOG_OUT.startswith(f'{path}/')
    assert mounts(declared)[path][0]['subPath'] == mount['subPath']
    assert mount['readOnly'] is True
    assert volume['persistentVolumeClaim']['readOnly'] is True


def test_the_raw_port_selects_the_client_alone_and_the_scrape_the_exporter_alone(declared: Recorder) -> None:
    """An exporter behind the raw port would answer the network's test of it, and a client under the scrape would be read for counters it does not serve."""
    client_labels = pod_of(declared)['metadata']['labels']
    exporter_labels = pod_of(declared, hath_app.EXPORTER)['metadata']['labels']
    (service,) = in_namespace(declared, SERVICE)
    (allow,) = [
        it
        for it in in_namespace(declared, POLICY)
        if any(WORLD_ENTITY in rule.get('fromEntities', []) for rule in it.get('spec', {}).get('ingress', []))
    ]
    (scrape,) = in_namespace(declared, POD_SCRAPE)

    def selected(selector: Mapping[str, str]) -> set[str]:
        return {
            name
            for name, labels in (('client', client_labels), ('exporter', exporter_labels))
            if selector.items() <= labels.items()
        }

    assert selected(service['spec']['selector']) == {'client'}
    assert selected(allow['spec']['endpointSelector']['matchLabels']) == {'client'}
    assert selected(scrape['spec']['selector']['matchLabels']) == {'exporter'}


# -- the client, as the pod runs it ----------------------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_hath`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why the cases that read or run the pinned image need podman.
WHY = 'the pinned image is read and its client run with it'

#: The bound on a case that runs the client: the pull, the check before it, the
#: inspection, and the client's start, which with no network gives up within
#: seconds. A stop-loss, which nothing asserts on.
CLIENT_CASE_TIMEOUT = PULL_TIMEOUT + 4 * COMMAND_TIMEOUT

#: A stand-in login, in the `<id>-<key>` form the client reads.
STAND_IN_ID = '424242'
STAND_IN_LOGIN = f'{STAND_IN_ID}-abcdefghijklmnopqrst'


def image_config(reference: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        process_sessions.run(
            ['podman', 'image', 'inspect', '--format', '{{json .Config}}', reference],
            timeout=COMMAND_TIMEOUT,
            check=True,
        ).stdout
    )
    return found


@pytest.mark.timeout(PULL_TIMEOUT + 2 * COMMAND_TIMEOUT)
def test_each_volume_of_the_image_is_a_directory_the_pod_mounts_from_the_claim(declared: Recorder) -> None:
    """A volume of the image that no mount covers would hide what the claim holds at that path."""
    require_podman(WHY)
    volumes = image_config(pulled(pinned('hath')))['Volumes']
    found = mounts(declared)
    claim_name = cache_claim(declared)['metadata']['name']

    assert volumes
    for path in volumes:
        assert path in found, path
        assert found[path][1]['persistentVolumeClaim']['claimName'] == claim_name


def run_as_the_pod(
    declared: Recorder, reference: str, script: str, *args: str, **env: str
) -> subprocess.CompletedProcess[str]:
    """`script` run by `/bin/sh` in the pinned image as the pod runs the client, with `args` as its positional parameters.

    The pod's user and group, its environment beside `env`, its read-only root
    with no writable tmpfs beside it, every capability dropped, no network,
    and a scratch filesystem at each directory the pod mounts. The login's
    directory is a mount of its own, so the scratch filesystem at it holds
    whatever the script writes at `LOGIN` the way the Secret's file sits in
    the claim's directory.
    """
    context = pod_of(declared)['spec']['securityContext']
    scratch = [path for path in mounts(declared) if path != hath_app.LOGIN]
    name = f'kluster-test-hath-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        return process_sessions.run(
            [
                'podman',
                'run',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={name}',
                '--network=none',
                '--read-only',
                '--read-only-tmpfs=false',
                '--cap-drop=all',
                '--security-opt=no-new-privileges',
                f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}',
                *(f'--mount=type=tmpfs,destination={path},tmpfs-mode=1777' for path in scratch),
                *(f'--env={key}={value}' for key, value in (environment(declared) | env).items()),
                '--entrypoint=/bin/sh',
                reference,
                '-c',
                script,
                'sh',
                *args,
            ],
            timeout=COMMAND_TIMEOUT,
            text=True,
        )


@pytest.mark.timeout(CLIENT_CASE_TIMEOUT)
def test_the_client_run_as_the_pod_runs_it_reads_the_login_where_the_pod_mounts_it(declared: Recorder) -> None:
    """Run as the pod's user, with its environment, its read-only root and its mounts, the client signs in with the login at `LOGIN`.

    The case has no network, so the client stops when it cannot reach the
    network's server; by then it has read the login and named its ID.
    """
    require_podman(WHY)
    reference = pulled(pinned('hath'))
    config = image_config(reference)
    entrypoint: list[str] = config.get('Entrypoint') or []
    cmd: list[str] = config['Cmd']
    login = shlex.quote(hath_app.LOGIN)

    ran = run_as_the_pod(
        declared,
        reference,
        f'printf %s "$LOGIN" >{login} && exec "$@"',
        *entrypoint,
        *cmd,
        LOGIN=STAND_IN_LOGIN,
    )

    output = ran.stdout + ran.stderr
    assert 'Loaded login settings from client_login' in output, output
    assert f'client with ID {STAND_IN_ID}' in output, output


#: The file the client writes its warnings and errors of the current run to,
#: in the log directory its start script hands it, and lines in the form it
#: writes every line in: its timestamp and its level ahead of the statement,
#: after a first line that is empty and one naming the log's start.
LOG_ERR = f'{hath_app.ROOT}/log/log_err'
OPENED = '\n2026-12-12T03:01:05Z Logging started\n'
WARNED = '2026-12-12T03:01:10Z [WARN] '

#: A run's warnings ahead of its start's outcome.
EARLIER = f'{OPENED}{WARNED}Retrying.. (2 tries left)\n'


#: Each `log_err` the liveness probe is run against, by its case, and whether
#: the probe passes on it; `None` is a run with no such file.
LOG_ERRS: dict[str, tuple[str | None, bool]] = {
    'no-file': (None, True),
    'an-empty-file': ('', True),
    'another-code': (f'{EARLIER}{WARNED}Startup Failure: NO_RESPONSE\n', True),
    'the-signature-after-another-prefix': (
        f'{EARLIER}{WARNED}{{203.0.113.7}} GET /x [WARN] Startup Failure: FAIL_CONNECT_TEST\n',
        True,
    ),
    'the-signature': (f'{EARLIER}{WARNED}Startup Failure: FAIL_CONNECT_TEST\n', False),
}


@dataclass(frozen=True)
class Probes:
    """The one run of the liveness probe over `LOG_ERRS`: the status the probe exited with by its case, and what the run printed."""

    statuses: Mapping[str, int]
    output: str


@pytest.fixture(scope='module')
def probes(declared: Recorder) -> Probes:
    """The declared probe's command, run in the pinned image against each of `LOG_ERRS` in turn, by its BusyBox.

    Each file takes the place of the one before it, and the status of the
    probe's run against it is printed as soon as it has exited. A write the
    container refuses ends the run there, so the cases from that one on have no
    status.
    """
    require_podman(WHY)
    command: list[str] = client(declared)['livenessProbe']['exec']['command']
    path = shlex.quote(LOG_ERR)
    steps: list[str] = []
    env: dict[str, str] = {}
    for at, (case, (log_err, _)) in enumerate(LOG_ERRS.items()):
        steps.append(f'rm -f {path} || exit')
        if log_err is not None:
            env[f'LOG_ERR_{at}'] = log_err
            steps.append(f'printf %s "$LOG_ERR_{at}" >{path} || exit')
        # `exec` runs the command as the kubelet does, never as a builtin of
        # this shell. What the probe prints goes beside the statuses, not
        # among them.
        steps.append(f'(exec "$@") >&2; echo {case} $?')

    ran = run_as_the_pod(declared, pulled(pinned('hath')), '\n'.join(steps), *command, **env)

    answered = [line.split() for line in ran.stdout.splitlines()]
    return Probes(statuses={case: int(status) for case, status in answered}, output=ran.stdout + ran.stderr)


@pytest.mark.parametrize('case', LOG_ERRS)
@pytest.mark.timeout(PULL_TIMEOUT + 2 * COMMAND_TIMEOUT)
def test_the_liveness_probe_run_as_the_pod_runs_it_fails_on_a_start_that_failed_the_connect_test_alone(
    probes: Probes, case: str
) -> None:
    """The declared probe's status against the case's `log_err`, read from the one run of all of them.

    A failed probe is a non-zero status; `!` of `grep`'s match exits 1, which
    a shell that cannot run the command (126, 127) does not.
    """
    _, passes = LOG_ERRS[case]

    assert case in probes.statuses, f'the run ended before the probe answered for {case}: {probes.output}'
    assert probes.statuses[case] == (0 if passes else 1), probes.output


# -- the exporter, as the pod runs it --------------------------------------------

#: The bound on a case that runs the exporter: the pulls of its image and the
#: client's, a check before each, the start and the removal of the exporter and
#: of its reader, and the readings between them, for which two commands' bounds
#: are left. A stop-loss, which nothing asserts on.
EXPORTER_CASE_TIMEOUT = 2 * PULL_TIMEOUT + 8 * COMMAND_TIMEOUT

#: How often, in seconds, the exporter looks for the file in a case whose file
#: appears after its start, which would wait out the declared
#: `refresh_interval`. No case holds the interval's length: that the exporter
#: starts on the declared value is held by the counts case, which runs it.
REFRESH = 1

#: The declared interval, by its key in the exporter's configuration.
_REFRESH_INTERVAL = re.compile(r'^(?P<key> *refresh_interval:) .*$', re.MULTILINE)

#: The user the reader of the exporter runs as, which owns nothing.
READER = '65534:65534'

#: The first word of the line that ends a reading, ahead of `wget`'s status.
READ = 'read'

#: The reader: for each line it is handed, the page at its first argument, or
#: what `wget` said where it got none, and then the line that ends the reading.
#: It stops at the end of its input, so it asks nothing once the case is gone.
READ_ON_REQUEST = f'while read -r _; do wget -q -O - "$1" 2>&1; printf "\\n{READ} %s\\n" "$?"; done'

#: A counter's series, by its name and its labels.
type Key = tuple[str, frozenset[tuple[str, str]]]
type Readings = dict[Key, float]

#: A sample line of the Prometheus exposition format, and a label in it.
_SAMPLE = re.compile(r'^(?P<name>[A-Za-z_:][A-Za-z0-9_:]*)(?:\{(?P<labels>[^}]*)\})? (?P<value>\S+)$')
_LABEL = re.compile(r'(?P<name>[A-Za-z_][A-Za-z0-9_]*)="(?P<value>[^"]*)"')


def key(metric: str, **labels: str) -> Key:
    return metric, frozenset(labels.items())


def parsed(exposition: str) -> Readings:
    """Each sample of an exposition, by its series."""
    found: Readings = {}
    for line in exposition.splitlines():
        if not line or line.startswith('#'):
            continue
        sample = _SAMPLE.match(line)
        assert sample is not None, line
        labels = frozenset((it['name'], it['value']) for it in _LABEL.finditer(sample['labels'] or ''))
        found[sample['name'], labels] = float(sample['value'])
    return found


#: The client's lines, in the form it writes them in `log_out`: its timestamp,
#: its level, the statement, and for a request the requester, the status it
#: wrote, the bytes it sent, where it sent any, and the request line as it was
#: received, its fields padded with runs of spaces.
STAMP = '2026-12-12T01:54:59Z '
STARTED = f'{STAMP}[info] Start notification successful. There may be a short wait before the server registers this client on the network.'
STILL_ALIVE = f'{STAMP}[debug] Successfully performed a stillAlive test for the server.'
UNANSWERED = (
    f'{STAMP}[WARN] Failed to connect to the server for the stillAlive test. '
    'This is probably a temporary connection problem.'
)
REFUSED = f'{STAMP}[WARN] Failed stillAlive test: (FAIL_EXAMPLE) - will retry later'
START_REFUSED = f'{STAMP}[WARN] Startup Failure: FAIL_CONNECT_TEST'
REQUESTER = '{213629/203.0.113.7}  '
FILE = (
    f'{STAMP}[info] {REQUESTER}Code=200 Bytes=155044   GET /h/656a57320b9a-105326-800-1126-wbp/keystamp=1797 HTTP/1.1'
)
FILE_HEAD = f'{STAMP}[info] {REQUESTER}Code=200 HEAD /h/b27f5876015c-77356-1280-1707-wbp/keystamp=1797 HTTP/1.1'
FILE_REFUSED = (
    f'{STAMP}[info] {REQUESTER}Code=403 Bytes=28       GET /h/b27fcc9ab310-132762-1160-1194-wbp/keystamp=1797 HTTP/1.1'
)
PORT_TEST = (
    f'{STAMP}[info] {REQUESTER}Code=200 Bytes=5000000  GET /t/5000000/1797041810/493235b7bf43/713633259 HTTP/1.1'
)
COMMAND = (
    f'{STAMP}[info] {REQUESTER}Code=200 Bytes=36       GET /servercmd/still_alive//1797040378/ceb27616a4e2 HTTP/1.1'
)

#: Lines the client writes beside those, which count as nothing: the log's
#: start, a request's end, a request for a path of none of the three kinds, a
#: debug line on a request, and a warning.
UNCOUNTED = (
    '',
    '2026-12-12T01:52:54Z Logging started',
    f'{STAMP}[info] {REQUESTER}Code=200 Bytes=155044   Finished processing request in 0.01 seconds',
    f'{STAMP}[info] {REQUESTER}Code=301 Bytes=0        GET /favicon.ico HTTP/1.1',
    f'{STAMP}[debug] {REQUESTER}Code=200 Bytes=2016544  The connection was interrupted or closed by the remote host.',
    f'{STAMP}[WARN] Flood control activated for  203.0.113.9 (blocking for 60 seconds)',
)

CONTACTS = 'hath_server_contacts_total'
FAILURES = 'hath_still_alive_failures_total'
STARTS = 'hath_start_failures_total'
REQUESTS = 'hath_requests_total'

#: Each counted line, and the series it counts in.
COUNTED: tuple[tuple[str, Key], ...] = (
    (STARTED, key(CONTACTS)),
    (STILL_ALIVE, key(CONTACTS)),
    (UNANSWERED, key(FAILURES, kind='no_response')),
    (REFUSED, key(FAILURES, kind='refused')),
    (START_REFUSED, key(STARTS)),
    (FILE, key(REQUESTS, kind='file', code='200')),
    (FILE_HEAD, key(REQUESTS, kind='file', code='200')),
    (FILE_REFUSED, key(REQUESTS, kind='file', code='403')),
    (PORT_TEST, key(REQUESTS, kind='test', code='200')),
    (COMMAND, key(REQUESTS, kind='servercmd', code='200')),
)

#: One line of each counter, last in a file a case writes: an exporter that
#: reports each of these has read every line before them.
CLOSING = (STILL_ALIVE, UNANSWERED, START_REFUSED, COMMAND)


def counts(lines: Sequence[str]) -> Readings:
    """What the exporter reports once it has read `lines`, each counted line in its series."""
    of = dict(COUNTED)
    found: Readings = {}
    for line in lines:
        if line in of:
            found[of[line]] = found.get(of[line], 0) + 1
    return found


def text(lines: Sequence[str]) -> str:
    return ''.join(f'{line}\n' for line in lines)


class Exporter:
    """The exporter running from its pinned image as the pod runs it, over `log`, a directory of the case's own.

    `reader` is the one container beside it that reads what it serves.
    """

    def __init__(self, name: str, log: Path, reader: process_sessions.Command) -> None:
        self.name = name
        self.log = log
        self.reader = reader
        self.last = ''

    def read(self) -> Readings | None:
        """What it serves at its metrics port, read now; `None` where it does not answer yet.

        A reading that differs from the one before it is printed, so a case
        its bound ends shows what the exporter last served. A reader that has
        ended fails the case.
        """
        assert self.reader.stdin is not None
        assert self.reader.stdout is not None
        # A reader that has ended is named by the end of its output, below.
        with suppress(BrokenPipeError):
            self.reader.stdin.write('\n')
            self.reader.stdin.flush()
        said = ''
        for line in self.reader.stdout:
            said += line
            word, _, status = line.strip().partition(' ')
            if word != READ:
                continue
            if said != self.last:
                print(f'{self.name} serves:\n{said}')
                self.last = said
            return parsed(said.removesuffix(line)) if status == '0' else None
        pytest.fail(f'the reader beside {self.name} ended, its last reading cut off at {said!r}')

    def until(self, reached: Callable[[Readings], bool]) -> Readings:
        """What it serves, read again until `reached` holds of it.

        A reading is asked for once the one before it is read, and nothing here
        waits on time; the case's bound is the hang guard.
        """
        while True:
            found = self.read()
            if found is not None and reached(found):
                return found

    def reports(self, expected: Readings) -> Readings:
        """What it serves once each series of `expected` has reached its count there."""
        return self.until(lambda found: all(found.get(series, 0) >= count for series, count in expected.items()))


def looking_often(configuration: Mapping[str, str]) -> dict[str, str]:
    """The declared configuration's files with `refresh_interval` at `REFRESH`, and every other byte as declared.

    A configuration that does not set the interval exactly once fails the case
    by the key's name: the case would run at an interval it did not choose.
    """
    changed = {name: _REFRESH_INTERVAL.subn(rf'\g<key> {REFRESH}', content) for name, content in configuration.items()}
    found = sum(count for _, count in changed.values())
    assert found == 1, f'the declared configuration sets `refresh_interval` {found} times, where one is replaced'
    return {name: content for name, (content, _) in changed.items()}


@contextmanager
def printed_at_its_end(path: Path) -> Generator[IO[str]]:
    """`path`, opened for a command to write to, and printed once the block has ended, where a case that failed shows it."""
    try:
        with path.open('w') as opened:
            yield opened
    finally:
        print(f'{path.name} holds {path.read_text()!r}')


@contextmanager
def exporting(
    declared: Recorder, scratch: Path, before: Mapping[str, str], *, often: bool = False
) -> Generator[Exporter]:
    """The exporter started as the pod runs it, with `before`'s files in its log directory, once it answers.

    The pod's user and group, its read-only root, every capability dropped
    and no network; the declared configuration at the path the pod mounts it,
    and `scratch`'s log directory at the path the pod mounts the claim's, each
    as read-only as the pod mounts it. With `often` the configuration has the
    exporter look for the file every `REFRESH` seconds. Its reader starts
    beside it, in its network namespace, and ends with it; what podman itself
    says of the reader is kept apart from the readings, and printed at the end.
    """
    require_podman(WHY)
    image = pulled(pinned('hath-exporter'))
    client_image = pulled(pinned('hath'))
    container = exporter(declared)
    spec = pod_of(declared, hath_app.EXPORTER)['spec']
    context = spec['securityContext']
    volumes = {it['name']: it for it in spec['volumes']}
    (config,) = in_namespace(declared, CONFIG_MAP)
    log, configuration = scratch / 'log', scratch / 'config'
    for directory in (log, configuration):
        directory.mkdir()
        # The pod's user is none of the case's, and reads both as anyone.
        directory.chmod(0o755)
    files: Mapping[str, str] = looking_often(config['data']) if often else config['data']
    for name, content in files.items():
        (configuration / name).write_text(content)
    for name, content in before.items():
        (log / name).write_text(content)
    binds = [
        f'--volume={log if "persistentVolumeClaim" in volumes[mount["name"]] else configuration}:'
        f'{mount["mountPath"]}:{"ro" if mount.get("readOnly") else "rw"}'
        for mount in container['volumeMounts']
    ]
    (port,) = [int(it['containerPort']) for it in container['ports']]
    name = f'kluster-test-hath-exporter-{uuid.uuid4().hex[:12]}'
    reader = f'{name}-reader'
    # The reader goes first, since podman removes no container whose network
    # namespace another one shares.
    with (
        printed_at_its_end(scratch / 'reader-stderr') as errors,
        process_sessions.removing(reader, name, timeout=COMMAND_TIMEOUT),
    ):
        _ = process_sessions.run(
            [
                'podman',
                'run',
                '--detach',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={name}',
                '--network=none',
                '--read-only',
                '--cap-drop=all',
                '--security-opt=no-new-privileges',
                f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}',
                *binds,
                image,
                *container['args'],
            ],
            timeout=COMMAND_TIMEOUT,
            check=True,
        )
        with process_sessions.started(
            [
                'podman',
                'run',
                '--interactive',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={reader}',
                f'--network=container:{name}',
                # The address it reads is the namespace's own loopback.
                '--http-proxy=false',
                '--read-only',
                '--cap-drop=all',
                '--security-opt=no-new-privileges',
                f'--user={READER}',
                '--entrypoint=/bin/sh',
                client_image,
                '-c',
                READ_ON_REQUEST,
                'sh',
                f'http://127.0.0.1:{port}/metrics',
            ],
            stdin=process_sessions.PIPE,
            stdout=process_sessions.PIPE,
            stderr=errors,
            text=True,
        ) as reading:
            running = Exporter(name, log, reading)
            # It answers once it has looked for the file, which it does before
            # it serves: a file written from here on is one it meets later.
            _ = running.until(lambda _: True)
            yield running


@pytest.mark.timeout(EXPORTER_CASE_TIMEOUT)
def test_the_exporter_counts_each_line_written_after_its_start_once_in_its_series_by_kind_and_code(
    declared: Recorder, tmp_path: Path
) -> None:
    """Each line counts once, in its series, and every other line the client writes counts in none.

    What the files held at the exporter's start counts in none either: the
    current `log_out`, which a restart of the exporter would otherwise count
    again, and the last run's `log_out.old`, each holding a line of each series.
    The series it serves are the ones the alerts select, which the scrape keeps.
    The configuration is the declared one, every byte: the file is there from
    the exporter's start, so no interval is waited out.
    """
    lines = [*UNCOUNTED, *(line for line, _ in COUNTED), *CLOSING]
    expected = counts(lines)
    held = text([line for line, _ in COUNTED])

    with exporting(declared, tmp_path, {'log_out': held, 'log_out.old': held}) as running:
        with (running.log / 'log_out').open('a') as log_out:
            _ = log_out.write(text(lines))

        served = running.reports(expected)
    assert served == expected
    # The series the alerts select under the job, each of which the scrape keeps.
    assert {name for name, _ in served} == hath_app.METRICS.kept - {'up'}


#: The text a pattern of each series matches, and a request's line of each kind.
CARRIED = (STARTED, STILL_ALIVE, UNANSWERED, REFUSED, START_REFUSED, FILE, PORT_TEST, COMMAND)

#: Request lines that carry, after their method, that text: the requester's
#: words. One asks for a file, and one for a path of none of the three kinds.
INJECTED = tuple(
    f'{STAMP}[info] {REQUESTER}Code={code} Bytes=0        GET {path} {line} HTTP/1.1'
    for line in CARRIED
    for code, path in (('404', '/h/x'), ('301', '/favicon.ico'))
)


@pytest.mark.timeout(EXPORTER_CASE_TIMEOUT)
def test_a_request_that_carries_another_lines_text_counts_as_a_request_and_as_nothing_else(
    declared: Recorder, tmp_path: Path
) -> None:
    """Every pattern starts at the client's timestamp and level, and a request's kind is the first path after them."""
    lines = [*INJECTED, *CLOSING]
    expected = counts(CLOSING) | {key(REQUESTS, kind='file', code='404'): len(CARRIED)}

    with exporting(declared, tmp_path, {}, often=True) as running:
        (running.log / 'log_out').write_text(text(lines))

        assert running.reports(expected) == expected


@pytest.mark.timeout(EXPORTER_CASE_TIMEOUT)
def test_a_log_out_the_client_moves_aside_and_opens_anew_is_read_from_its_first_line_and_the_old_one_not_again(
    declared: Recorder, tmp_path: Path
) -> None:
    """The client's rotation: it deletes `log_out.old`, renames `log_out` to it, and opens `log_out` anew.

    The first `log_out.old` is written after the exporter's start, so it is a
    file the exporter has not met: an exporter whose path matched that name too
    would read it from its first line and count its line beside the first
    file's. That is the consequence of reading the old name that the case sees.
    The other one, the renamed file read a second time, comes only once such an
    exporter has stopped following the file under its new name, some seconds
    after the rename, and the case has ended by then.
    """
    first, second = [STARTED, *CLOSING], [STILL_ALIVE, FILE, *CLOSING]

    with exporting(declared, tmp_path, {}, often=True) as running:
        (running.log / 'log_out.old').write_text(text([STILL_ALIVE]))
        (running.log / 'log_out').write_text(text(first))
        _ = running.reports(counts(first))
        (running.log / 'log_out.old').unlink()
        (running.log / 'log_out').rename(running.log / 'log_out.old')
        (running.log / 'log_out').write_text(text(second))

        expected = counts(first + second)
        assert running.reports(expected) == expected
