"""The memory service, declared against mocks, and its pod's own command run over the program the pod carries.

The row is the test's own (`apps_memhub.NOTES`), so what is held is how the
row a component is handed decides what it declares; what the census says of the
service's is held where the component meets it.

Literals written here are contracts of others: Kubernetes', the Gateway API's
and Cilium's spellings, and the names of RFC 9728's challenge.
"""

from __future__ import annotations

import http.client
import os
import re
import socket
import sys
from collections.abc import Generator
from contextlib import suppress
from dataclasses import dataclass
from subprocess import TimeoutExpired
from typing import Any
from urllib.parse import urlsplit

import pulumi
import pytest
import pytest_asyncio
from apps_memhub import IMAGE, NOTES, PORTAL, memhub
from held_ports import held
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from process_sessions import started
from sso_portal import ISSUER

from kluster import conventions
from kluster.components.apps.exposure import PORTAL as PORTAL_SERVICE
from kluster.components.apps.memhub import DIRECTORY, NAME, PATHS
from kluster.components.apps.memhub import NOTES as NOTES_PATH
from kluster.conventions.routes import PROXIED, REWRITE, Exposure, Gate, Held, Route
from kluster.conventions.sso import Issuer
from kluster.lib.k8s import POD_SECURITY_ENFORCE_LABEL, PodSecurity

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
SERVICE = 'kubernetes:core/v1:Service'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'


async def _declared(exposure: Exposure = NOTES, issuer: Issuer = ISSUER) -> Recorder:
    monitor = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = memhub(exposure, issuer)
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The memory service on its test row."""
    return await _declared()


def the(monitor: Recorder, typ: str) -> dict[str, Any]:
    """The one resource of a type the run declares."""
    (found,) = [it.inputs for it in monitor.of_type(typ)]
    return found


def pod_of(monitor: Recorder) -> dict[str, Any]:
    return the(monitor, DEPLOYMENT)['spec']['template']['spec']


def serving(monitor: Recorder) -> dict[str, Any]:
    (found,) = pod_of(monitor)['containers']
    return found


# -- the pod -------------------------------------------------------------------


def test_the_pod_is_given_the_notes_and_its_program_and_nothing_else(declared: Recorder) -> None:
    """One directory of the NAS and one ConfigMap: no other path of the export, no Secret, no service account's token."""
    pod = pod_of(declared)
    volume, claim = the(declared, VOLUME), the(declared, CLAIM)
    volumes = {it['name']: it for it in pod['volumes']}

    assert volume['spec']['nfs']['path'] == f'{conventions.NAS_EXPORT}/{NOTES_PATH}'
    assert NOTES_PATH.strip('/')
    assert claim['spec']['volumeName'] == volume['metadata']['name']
    assert sorted(kind for it in volumes.values() for kind in it if kind != 'name') == [
        'configMap',
        'persistentVolumeClaim',
    ]
    assert pod['automountServiceAccountToken'] is False
    assert 'envFrom' not in serving(declared)
    assert 'env' not in serving(declared)
    # The notes are written, so nothing on the way to them is read-only.
    assert volume['spec']['nfs'].get('readOnly') is not True
    assert claim['spec']['accessModes'] == ['ReadWriteMany']
    (mount,) = [it for it in serving(declared)['volumeMounts'] if 'persistentVolumeClaim' in volumes[it['name']]]
    assert volumes[mount['name']]['persistentVolumeClaim'].get('readOnly') is not True
    assert mount.get('readOnly') is not True


def test_the_pod_is_one_restricted_takes_and_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    pod, container = pod_of(declared), serving(declared)

    assert the(declared, NAMESPACE)['metadata']['labels'][POD_SECURITY_ENFORCE_LABEL] == PodSecurity.RESTRICTED
    assert pod['securityContext']['runAsNonRoot'] is True
    assert pod['securityContext']['runAsUser'] == int(pod['securityContext']['runAsUser']) > 0
    assert pod['securityContext']['seccompProfile'] == {'type': 'RuntimeDefault'}
    # An `fsGroup` has the kubelet walk the volume and change its owners, which
    # the export refuses.
    assert 'fsGroup' not in pod['securityContext']
    assert container['securityContext']['readOnlyRootFilesystem'] is True
    assert container['securityContext']['allowPrivilegeEscalation'] is False
    assert container['securityContext']['capabilities'] == {'drop': ['ALL']}
    assert container['image'] == str(IMAGE)


def test_a_rollout_stops_the_old_pod_before_it_starts_the_new(declared: Recorder) -> None:
    """A replacement compares and then replaces, which is exact within one process alone."""
    spec = the(declared, DEPLOYMENT)['spec']

    assert spec['replicas'] == 1
    assert spec['strategy']['type'] == 'Recreate'


# -- what it reaches, and what reaches it --------------------------------------


def test_its_one_egress_rule_is_the_portals_pods_at_their_port(declared: Recorder) -> None:
    """Envoy holds the pod's policy against the backend it picked, so the rule names the portal's pods and no address, and no DNS."""
    egress = [
        (policy['spec']['endpointSelector'], rule)
        for policy in (it.inputs for it in declared.of_type(POLICY))
        for rule in policy.get('spec', {}).get('egress', ())
    ]

    assert egress == [
        (
            {'matchLabels': the(declared, SERVICE)['spec']['selector']},
            {
                'toEndpoints': [{'matchLabels': PORTAL.selector}],
                'toPorts': [{'ports': [{'port': str(PORTAL_SERVICE.port), 'protocol': 'TCP'}]}],
            },
        )
    ]


def test_the_pod_finds_the_issuer_at_its_addresses_with_no_name_resolved(declared: Recorder) -> None:
    """The egress rule leaves it no DNS, so a pod without the aliases reads no key and answers every token `401`."""
    aliases = [(it['ip'], it['hostnames']) for it in pod_of(declared)['hostAliases']]

    assert ISSUER.addresses
    assert aliases == [(str(address), [ISSUER.host]) for address in ISSUER.addresses]


def test_its_route_admits_its_paths_alone_and_forwards_to_its_service(declared: Recorder) -> None:
    route, service = the(declared, HTTP_ROUTE)['spec'], the(declared, SERVICE)
    (rule,) = route['rules']
    (port,) = service['spec']['ports']

    assert route['hostnames'] == [f'mh-notes.{conventions.ZONE_PRIMARY}']
    assert [it['path'] for it in rule['matches']] == [{'type': 'Exact', 'value': path} for path in PATHS]
    assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]


def test_the_census_row_is_one_the_component_takes() -> None:
    """The row and the component name the paths each for itself, since the census reads nothing of the component's."""
    exposure = conventions.routes.EXPOSURES[NAME]

    assert conventions.sso.audience(exposure) == f'https://memory.{conventions.ZONE_PRIMARY}/mcp'
    assert set(conventions.sso.resource_row(exposure).paths) == set(PATHS)


REFUSED: dict[str, tuple[Exposure, str]] = {
    'gated': (
        Exposure(routes=(Route('mh-notes', internet=PROXIED, gate=Gate.SESSION, paths=PATHS),)),
        'gated',
    ),
    'in a second zone': (
        Exposure(
            routes=(Route('mh-notes', internet=PROXIED, zones=(conventions.ZONE_PRIMARY, 'a.example'), paths=PATHS),)
        ),
        'primary zone alone',
    ),
    'at every path': (Exposure(routes=(Route('mh-notes', internet=PROXIED),)), 'health answer'),
    'at its health answer': (
        Exposure(routes=(Route('mh-notes', internet=PROXIED, paths=(*PATHS, '/healthz')),)),
        '/healthz',
    ),
}


@pytest.mark.parametrize('case', list(REFUSED))
@pytest.mark.asyncio
async def test_a_row_it_cannot_be_called_at_or_should_not_be_is_refused(case: str) -> None:
    exposure, naming = REFUSED[case]

    with pytest.raises(ValueError, match=naming):
        _ = await _declared(exposure)


#: The issuer of a portal whose name the legacy VPS holds.
HELD_ISSUER = conventions.sso.issuer(Exposure(routes=(Held(Route('auth', internet=PROXIED, lan=REWRITE)),)))


@pytest.mark.asyncio
async def test_an_issuer_with_no_address_in_the_cluster_is_refused() -> None:
    """The pod resolves no name, so it would read the keys of such an issuer nowhere."""
    with pytest.raises(ValueError, match='no address'):
        _ = await _declared(issuer=HELD_ISSUER)


def test_the_server_outlasts_envoy_on_a_silent_connection(declared: Recorder) -> None:
    """A server that closes first closes one Envoy may be sending a call down, and the caller is answered `503`."""
    (seconds,) = [
        int(it.removeprefix('--keep-alive=')) for it in serving(declared)['command'] if it.startswith('--keep-alive=')
    ]

    assert seconds > conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT.total_seconds()


# -- the program, as the pod runs it -------------------------------------------


@dataclass(frozen=True)
class Running:
    """The pod's command, answering on the loopback."""

    port: int

    def ask(self, method: str, path: str) -> http.client.HTTPResponse:
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        connection.request(method, path, body='{}' if method == 'POST' else None)
        return connection.getresponse()

    def answers(self) -> bool:
        with socket.socket() as probe:
            return probe.connect_ex(('127.0.0.1', self.port)) == 0


@pytest.fixture(scope='module')
def port() -> Generator[int]:
    """The host's port the program listens on."""
    with held() as port:
        yield port


@pytest.fixture(scope='module')
def running(declared: Recorder, port: int, tmp_path_factory: pytest.TempPathFactory) -> Generator[Running]:
    """The container's own command in its own working directory, over the ConfigMap's files where the pod mounts them.

    What the container has of the machine is moved under a directory of the
    case's own: its mounts, its working directory and its port.
    """
    base = tmp_path_factory.mktemp('pod')
    container = serving(declared)
    volumes = {it['name']: it for it in pod_of(declared)['volumes']}
    for mount in container['volumeMounts']:
        directory = base / mount['mountPath'].removeprefix('/')
        directory.mkdir(parents=True)
        if 'configMap' in volumes[mount['name']]:
            for name, text in the(declared, CONFIG_MAP)['data'].items():
                (directory / name).write_text(text)
    (named,) = container['ports']
    moved = {
        'python': sys.executable,
        f'--directory={DIRECTORY}': f'--directory={base / DIRECTORY.removeprefix("/")}',
        f'--port={int(named["containerPort"])}': f'--port={port}',
    }
    command: list[str] = container['command']
    assert set(moved) <= set(command)
    running = Running(port)
    with started(
        [moved.get(it, it) for it in command],
        cwd=base / container['workingDir'].removeprefix('/'),
        env={'PATH': os.environ['PATH']},
    ) as program:
        while not running.answers():
            with suppress(TimeoutExpired):
                pytest.fail(f'the program ended with status {program.wait(timeout=0.05)}')
        yield running


def test_the_kubelets_question_is_answered_and_is_outside_the_route(declared: Recorder, running: Running) -> None:
    """A probe at a path the server does not answer keeps the pod unready, and one the route admits tells everyone of the NAS."""
    (route,) = [it.inputs for it in declared.of_type(HTTP_ROUTE)]
    probe = serving(declared)['readinessProbe']['httpGet']

    assert running.ask('GET', probe['path']).status == 200
    assert probe['path'] not in [it['path']['value'] for rule in route['spec']['rules'] for it in rule['matches']]


def test_a_call_with_no_token_is_answered_with_where_to_get_one_and_the_route_admits_both(running: Running) -> None:
    """The endpoint and the document its challenge names are each a path of the row, and the document names the issuer and the audience."""
    endpoint = urlsplit(conventions.sso.audience(NOTES))
    refused = running.ask('POST', endpoint.path)
    challenge = refused.getheader('www-authenticate') or ''
    address: str
    (address,) = re.findall(r'resource_metadata="([^"]+)"', challenge)
    document = urlsplit(address)

    assert refused.status == 401
    assert document.netloc == endpoint.netloc
    assert {endpoint.path, document.path} == set(PATHS)
    answered = running.ask('GET', document.path)
    assert answered.status == 200
    body = answered.read().decode()
    assert f'"resource":"{endpoint.geturl()}"' in body
    assert f'"authorization_servers":["{ISSUER.url}"]' in body


def test_the_kubelet_waits_longer_than_the_server_does(declared: Recorder) -> None:
    """The server answers `503` at its deadline for the directory, and a stop lets the calls in hand end."""
    from kluster.components.apps.memhub import server, store

    assert serving(declared)['readinessProbe']['timeoutSeconds'] > store.DEADLINE
    assert pod_of(declared)['terminationGracePeriodSeconds'] > server.GRACE
