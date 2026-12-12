"""hath, declared against mocks, and its client and its liveness probe run from the pinned image as the pod runs them.

Every row here is the test's own: a raw port on TCP at the `Dedicated` front,
under a name and port no census row carries. So what is held is how the row a
component is handed decides what it declares, never what the census happens to
say. The pin in the declared cases and the ciphertexts are the test's own too.

The cases that read the image, or run the client or its liveness probe, use
the image `Pulumi.yaml` pins, with podman, as the pod runs it: the declared
user, group, environment and command, with every capability dropped, a
read-only root filesystem and no network, and each directory the pod mounts a
scratch filesystem. They run as `pinned_image` has it: skipped where podman is
not on `PATH`, failed on CI's runner, which has podman, the image pulled by its
digest, and every container carrying `--rm`, a `--timeout` and the module's
label (framework/testing.md §1).

Literals written here are the upstream projects' contracts: the lines the
client logs as it reads its login and as its start is refused, the file it
logs its warnings to and the form of each line there, the `<id>-<key>` form of
that login, Kubernetes' Pod Security label and its field names, and LB IPAM's
annotation.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import uuid
from pathlib import Path
from typing import Any

import process_sessions
import pytest
import pytest_asyncio
from apps_hath import CIPHERTEXT, CIPHERTEXT_DATA, CLIENT, IMAGE, SERVE
from exposure_fronts import DEDICATED_NODE_ADDRESS, FRONTS
from mock_monitor import Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster import conventions
from kluster.components.apps import hath as hath_app
from kluster.components.apps.exposure import LB_IPAM_IPS, WORLD_ENTITY
from kluster.components.apps.hath import Hath
from kluster.conventions.routes import REWRITE, Balancer, Exposure, Host, Port, Route, SiteForward, Vip
from kluster.lib.k8s import POD_SECURITY_ENFORCE_LABEL, PodSecurity

SERVICE = 'kubernetes:core/v1:Service'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
SEALED = 'crds:bitnami.com/v1alpha1:SealedSecret'


def declare(**changed: Any) -> None:
    arguments: dict[str, Any] = {
        'exposure': CLIENT,
        'image': IMAGE,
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


def deployment_of(monitor: Recorder) -> dict[str, Any]:
    (deployment,) = in_namespace(monitor, DEPLOYMENT)
    return deployment


def pod_of(monitor: Recorder) -> dict[str, Any]:
    return deployment_of(monitor)['spec']['template']


def client(monitor: Recorder) -> dict[str, Any]:
    (found,) = pod_of(monitor)['spec']['containers']
    return found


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


def test_the_pod_runs_as_a_numeric_user_that_is_not_root_and_escalates_nothing(declared: Recorder) -> None:
    """The image names no user, and `restricted`, which the namespace is held to, refuses a pod that does not."""
    (namespace,) = [it.inputs for it in declared.of_type(NAMESPACE)]
    spec = pod_of(declared)['spec']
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


def test_the_container_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    assert client(declared)['image'] == str(IMAGE)


def test_every_container_is_held_to_a_cpu_and_a_memory_limit(declared: Recorder) -> None:
    """It runs beside etcd, where a closed binary serving the public takes no more than its limit."""
    for each in pod_of(declared)['spec']['containers']:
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


@pytest.mark.parametrize(
    ('log_err', 'passes'),
    [
        pytest.param(None, True, id='no-file'),
        pytest.param('', True, id='an-empty-file'),
        pytest.param(f'{EARLIER}{WARNED}Startup Failure: FAIL_CID_IN_USE\n', True, id='another-code'),
        pytest.param(
            f'{EARLIER}{WARNED}{{203.0.113.7}} GET /x [WARN] Startup Failure: FAIL_CONNECT_TEST\n',
            True,
            id='the-signature-after-another-prefix',
        ),
        pytest.param(f'{EARLIER}{WARNED}Startup Failure: FAIL_CONNECT_TEST\n', False, id='the-signature'),
    ],
)
@pytest.mark.timeout(PULL_TIMEOUT + 2 * COMMAND_TIMEOUT)
def test_the_liveness_probe_run_as_the_pod_runs_it_fails_on_a_start_that_failed_the_connect_test_alone(
    declared: Recorder, log_err: str | None, passes: bool
) -> None:
    """The declared probe's command, run in the pinned image against a `log_err` of the case's own, by its BusyBox.

    A failed probe is a non-zero status; `!` of `grep`'s match exits 1, which
    no error of podman's own (125 to 127) is.
    """
    require_podman(WHY)
    command: list[str] = client(declared)['livenessProbe']['exec']['command']
    # A write the read-only root refused would exit 1 as the signature does.
    assert f'{hath_app.ROOT}/log' in mounts(declared)
    script = 'exec "$@"' if log_err is None else f'printf %s "$LOG_ERR" >{shlex.quote(LOG_ERR)} && exec "$@"'

    ran = run_as_the_pod(declared, pulled(pinned('hath')), script, *command, LOG_ERR=log_err or '')

    assert ran.returncode == (0 if passes else 1), ran.stdout + ran.stderr
