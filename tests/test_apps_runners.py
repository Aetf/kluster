"""The neighboring project's runners: the values their chart is given, and their pods judged by the cluster's API server.

The chart renders the scale set, and the controller makes each pod from it, so
no pod is a resource of the program. What is judged here is the pod each is made
from, the template the component hands the chart, as the controller completes it.
The API server is the one the control plane runs (`tests/control_plane.py`),
with the policy `k8s-base` declares on the runners' namespace. The seccomp
profile the pod names is the one `physical` writes to the worker, and calls are
made under it here, in a container.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, cast

import apps_runners
import control_plane
import pinned_image
import process_sessions
import pytest
import pytest_asyncio
import waiting
from chart_records import chart_values_written, set_paths
from control_plane import ADMIN, CASE_TIMEOUT, READY_TIMEOUT, ApiServer, typed
from mock_monitor import Recorder, declaring, run_with

from kluster import conventions
from kluster.components import talos
from kluster.components.actions_runners.admission import POLICY, runner_pods
from kluster.lib.k8s import POD_SECURITY_ENFORCE_LABEL
from kluster.scripts.update_crds.values import ValuePaths

pytestmark = pytest.mark.images(pinned_image.pinned('oci-sdk'), *control_plane.SERVER_PINS)

LABEL = 'kluster-test=test_apps_runners'

CHART = 'kubernetes:helm.sh/v4:Chart'
NAMESPACE = 'kubernetes:core/v1:Namespace'
ADMISSION = 'admissionregistration.k8s.io/v1'

#: Another namespace at `privileged`, which the policy is no judge of.
ELSEWHERE = 'elsewhere'

type Pod = dict[str, Any]


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='declared')
async def declared_fixture() -> Recorder:
    """The runners, and beside them the policy `k8s-base` declares on their pods."""
    monitor = await run_with(Recorder(), stack=conventions.STACK_NAMES.apps)
    async with declaring():
        _ = apps_runners.declared()
        runner_pods('runner-pods')
    return monitor


def chart_values(declared: Recorder) -> Mapping[str, Any]:
    return cast('Mapping[str, Any]', declared.inputs_of('runners', CHART)['values'])


def runner_pod(declared: Recorder) -> Pod:
    """A runner's pod as the controller makes it: the template, with the job's configuration in the runner's environment."""
    spec = copy.deepcopy(dict(chart_values(declared)['template']['spec']))
    spec['restartPolicy'] = 'Never'
    (runner,) = spec['containers']
    runner['env'] = [
        *runner['env'],
        {
            'name': 'ACTIONS_RUNNER_INPUT_JITCONFIG',
            'valueFrom': {'secretKeyRef': {'name': 'a-runner', 'key': 'jitToken'}},
        },
    ]
    return typed(
        'v1',
        'Pod',
        {'metadata': {'name': 'a-runner', 'namespace': conventions.RUNNERS_NAMESPACE}, 'spec': spec},
    )


def listener_pod(declared: Recorder) -> Pod:
    """The listener's pod as the controller makes it (`newScaleSetListenerPod`, `resourcebuilder.go`, 0.15.1): its own, under the template."""
    template = chart_values(declared)['listenerTemplate']['spec']
    (listener,) = template['containers']
    return typed(
        'v1',
        'Pod',
        {
            'metadata': {'name': 'a-listener', 'namespace': conventions.RUNNER_CONTROLLER_NAMESPACE},
            'spec': {
                **template,
                'restartPolicy': 'Never',
                'containers': [
                    {
                        **listener,
                        'image': 'registry.example.invalid/controller:9.9.9',
                        'command': ['/ghalistener'],
                        'volumeMounts': [
                            {'name': 'listener-config', 'mountPath': '/etc/gha-listener', 'readOnly': True}
                        ],
                    }
                ],
                'volumes': [{'name': 'listener-config', 'secret': {'secretName': 'a-listener'}}],
            },
        },
    )


def test_every_value_is_one_the_pinned_chart_has(declared: Recorder) -> None:
    """Helm ignores a value the chart does not have, so a bump that renamed one would install a set without it."""
    chart = ValuePaths.from_entry(chart_values_written()['versions:chart-gha-runner-scale-set'])

    assert [path for path in set_paths(chart_values(declared)) if not chart.accepts(path)] == []


# -- The pods, admitted ---------------------------------------------------------


def refused(done: Any) -> bool:
    """Whether the policy refused the request, as the server words a policy's refusal."""
    return done.returncode != 0 and f"ValidatingAdmissionPolicy '{POLICY}'" in done.stderr


def changed(pod: Pod, change: Callable[[Pod, Pod], None]) -> Pod:
    """`pod` after `change`, which is given its spec and its container."""
    copied = copy.deepcopy(pod)
    change(copied['spec'], copied['spec']['containers'][0])
    return copied


def plain(pod: Pod) -> Pod:
    """`pod` with nothing in it that the API server itself refuses outside a user namespace."""

    def without(spec: Pod, container: Pod) -> None:
        spec.pop('hostUsers')
        container['securityContext'].pop('procMount')

    return changed(pod, without)


def _volume(**source: object) -> Callable[[Pod, Pod], None]:
    return lambda spec, container: spec['volumes'].append({'name': 'another', **source})


def _scratch_of(storage_class: str | None) -> Callable[[Pod, Pod], None]:
    def change(spec: Pod, container: Pod) -> None:
        claim = spec['volumes'][0]['ephemeral']['volumeClaimTemplate']['spec']
        claim.pop('storageClassName')
        if storage_class is not None:
            claim['storageClassName'] = storage_class

    return change


#: A request the kubelet would make for the pod, to the node itself.
TO_THE_NODE = {'host': '127.0.0.1', 'port': 10248}

#: Each way past the runner's shape, as a change of its pod: what would give
#: whoever may create a pod there the node, the NAS or another application's
#: data.
WAYS_OUT: Mapping[str, Callable[[Pod, Pod], None]] = {
    'privileged': lambda spec, container: container['securityContext'].update(privileged=True),
    'a capability the runner has not': lambda spec, container: container['securityContext']['capabilities'][
        'add'
    ].append('SYS_MODULE'),
    'every capability': lambda spec, container: container['securityContext']['capabilities'].update(add=['ALL']),
    'an unconfined container': lambda spec, container: container['securityContext'].update(
        seccompProfile={'type': 'Unconfined'}
    ),
    'an unconfined pod': lambda spec, container: spec.update(
        securityContext={'seccompProfile': {'type': 'Unconfined'}}
    ),
    'another profile of the node': lambda spec, container: container['securityContext'].update(
        seccompProfile={'type': 'Localhost', 'localhostProfile': 'profiles/another.json'}
    ),
    'a port of the host': lambda spec, container: container.update(ports=[{'containerPort': 8080, 'hostPort': 8080}]),
    'a probe of a host': lambda spec, container: container.update(livenessProbe={'httpGet': TO_THE_NODE}),
    'a hook that calls a host': lambda spec, container: container.update(
        lifecycle={'postStart': {'httpGet': TO_THE_NODE}}
    ),
    'a sysctl': lambda spec, container: spec.update(
        securityContext={'sysctls': [{'name': 'kernel.msgmax', 'value': '65536'}]}
    ),
    'an SELinux label': lambda spec, container: container['securityContext'].update(seLinuxOptions={'type': 'spc_t'}),
    'no AppArmor profile': lambda spec, container: container['securityContext'].update(
        appArmorProfile={'type': 'Unconfined'}
    ),
    'a path of the host': _volume(hostPath={'path': '/'}),
    "the NAS's export": _volume(nfs={'server': '192.0.2.1', 'path': '/'}),
    'a claim': _volume(persistentVolumeClaim={'claimName': 'a-claim'}),
    'a Secret': _volume(secret={'secretName': conventions.sealed.RUNNER_REGISTRATION.name}),
    'scratch of another class': _scratch_of(conventions.SC_NAS),
    'scratch of no named class': _scratch_of(None),
    'a privileged init container': lambda spec, container: spec.update(
        initContainers=[{'name': 'first', 'image': 'an-image', 'securityContext': {'privileged': True}}]
    ),
}


@pytest.fixture(scope='module')
def apiserver(declared: Recorder, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ApiServer]:
    """The API server with the namespaces as they are declared, and the policy in force."""
    pinned_image.require_podman("the runners' policy is judged by the API server image the cluster runs")
    with control_plane.running(LABEL, tmp_path_factory.mktemp('apiserver')) as running:
        runners = declared.inputs_of('runners-namespace', NAMESPACE)
        for name, labels in (
            (conventions.RUNNERS_NAMESPACE, runners['metadata']['labels']),
            (conventions.RUNNER_CONTROLLER_NAMESPACE, {POD_SECURITY_ENFORCE_LABEL: 'restricted'}),
            (ELSEWHERE, {POD_SECURITY_ENFORCE_LABEL: 'privileged'}),
        ):
            namespace = typed('v1', 'Namespace', {'metadata': {'name': name, 'labels': labels}})
            _ = running.must('create', '-f', '-', document=namespace)
            # Pod admission asks for the namespace's account, which a
            # controller would make.
            account = typed('v1', 'ServiceAccount', {'metadata': {'name': 'default', 'namespace': name}})
            _ = running.must('create', '-f', '-', document=account)
        for kind in ('ValidatingAdmissionPolicy', 'ValidatingAdmissionPolicyBinding'):
            inputs = declared.inputs_of('runner-pods', f'kubernetes:{ADMISSION}:{kind}')
            _ = running.must('create', '-f', '-', document=typed(ADMISSION, kind, inputs))
        # The server takes in a policy behind its informers, so the first
        # requests can come before it judges; this is the first it refuses.
        stray = plain(runner_pod(declared))
        _ = waiting.until(lambda: refused(running.created(stray, ADMIN)), 'the policy judges', within=READY_TIMEOUT)
        yield running


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_runners_pod_is_admitted(declared: Recorder, apiserver: ApiServer) -> None:
    assert (done := apiserver.created(runner_pod(declared), ADMIN)).returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_listeners_pod_is_admitted_where_the_controller_starts_it(declared: Recorder, apiserver: ApiServer) -> None:
    """The controller's namespace is `restricted`, and the controller gives a listener no security context itself."""
    assert (done := apiserver.created(listener_pod(declared), ADMIN)).returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('way', WAYS_OUT)
def test_a_pod_nearer_the_node_than_the_runners_is_refused(declared: Recorder, apiserver: ApiServer, way: str) -> None:
    done = apiserver.created(changed(runner_pod(declared), WAYS_OUT[way]), ADMIN)

    assert refused(done), done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_pod_out_of_a_user_namespace_is_refused(declared: Recorder, apiserver: ApiServer) -> None:
    """Its root would be the node's. Inside one, the API server itself refuses the host's network, processes and shared memory."""
    assert refused(done := apiserver.created(plain(runner_pod(declared)), ADMIN)), done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_policy_judges_no_other_namespace(declared: Recorder, apiserver: ApiServer) -> None:
    pod = plain(runner_pod(declared))
    pod['metadata']['namespace'] = ELSEWHERE

    assert (done := apiserver.created(pod, ADMIN)).returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_container_added_to_a_running_pod_is_judged(declared: Recorder, apiserver: ApiServer) -> None:
    """An ephemeral container is added to a pod that exists, through a subresource of its own, and one like the runner's is let in."""
    pod = runner_pod(declared)
    pod['metadata']['name'] = 'debugged'
    _ = apiserver.must('create', '-f', '-', document=pod)

    def add(**security: object) -> Any:
        debugger = {'name': 'debugger', 'image': 'an-image', 'securityContext': security}
        return apiserver.kubectl(
            'patch', 'pod', 'debugged', f'--namespace={conventions.RUNNERS_NAMESPACE}',
            '--subresource=ephemeralcontainers', '--dry-run=server', '--type=strategic',
            f'--patch={json.dumps({"spec": {"ephemeralContainers": [debugger]}})}',
        )  # fmt: skip

    assert refused(done := add(privileged=True)), done.stderr
    assert (done := add()).returncode == 0, done.stderr


# -- The calls a job may make ----------------------------------------------------

#: Makes each call with arguments the kernel itself answers with another error
#: or with none, and prints those the filter answered. The numbers are
#: x86-64's, the worker's architecture.
CALLS = r"""
import ctypes, errno
kernel = ctypes.CDLL(None, use_errno=True).syscall
some = ctypes.create_string_buffer(256)
calls = {
    'io_uring_setup': (425, 8, some), 'io_uring_enter': (426, -1, 0, 0, 0, None, 0),
    'io_uring_register': (427, -1, 0, None, 0), 'userfaultfd': (323, 1), 'open_by_handle_at': (304, -1, some, 0),
    'AF_ALG': (41, 38, 5, 0), 'AF_VSOCK': (41, 40, 1, 0), 'AF_UNIX': (41, 1, 1, 0),
    'pivot_root': (155, b'/nowhere', b'/nowhere'), 'add_key': (248, b'user', b'a', b'b', ctypes.c_size_t(1), -2),
}
for name, (number, *arguments) in calls.items():
    if kernel(number, *arguments) < 0 and ctypes.get_errno() == errno.EPERM:
        print(name)
"""


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_job_reaches_the_calls_podman_needs_and_none_that_the_profile_names(tmp_path: Path) -> None:
    """A profile fails open: the runtime passes over a field or a call that it does not know."""
    pinned_image.require_podman("the runners' seccomp profile is applied by a runtime")
    image = pinned_image.pulled(pinned_image.pinned('oci-sdk'))
    profile = tmp_path / conventions.RUNNER_SECCOMP_PROFILE
    _ = profile.write_text(json.dumps(talos.RUNNER_SECCOMP))
    name = f'kluster-test-runner-seccomp-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=pinned_image.COMMAND_TIMEOUT):
        refused_calls = control_plane.podman(
            'run', '--rm', f'--timeout={pinned_image.CONTAINER_TIMEOUT}', f'--label={LABEL}', f'--name={name}',
            process_sessions.LOG_TO_FILE, '--network=none', '--cap-add=SYS_ADMIN',
            f'--security-opt=seccomp={profile}',
            '--entrypoint=python', image, '-I', '-c', CALLS,
        )  # fmt: skip

    assert set(refused_calls.split()) == {
        'io_uring_setup', 'io_uring_enter', 'io_uring_register', 'userfaultfd', 'open_by_handle_at', 'AF_ALG', 'AF_VSOCK'
    }  # fmt: skip
