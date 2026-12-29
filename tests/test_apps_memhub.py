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
from dataclasses import dataclass
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
import waiting
from apps_memhub import IMAGE, NOTES, PORTAL, memhub
from held_ports import held
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from process_sessions import started
from rendered_pods import DEPLOYMENT, config_files, container_of, mounts, pod_of, the_one
from sso_portal import ISSUER

from kluster import conventions
from kluster.components.apps.exposure import PORTAL as PORTAL_SERVICE
from kluster.components.apps.memhub import DIRECTORY, NAME, PATHS
from kluster.components.apps.memhub import NOTES as NOTES_PATH
from kluster.conventions.routes import PROXIED, REWRITE, Exposure, Gate, Held, Route
from kluster.conventions.sso import Issuer
from kluster.lib.versions import set_pins

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
SERVICE = 'kubernetes:core/v1:Service'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'

#: How long the pod's own program may take to answer once it is started: a stop-loss.
START_TIMEOUT = 30


async def _declared(exposure: Exposure = NOTES, issuer: Issuer = ISSUER) -> Recorder:
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = memhub(exposure, issuer)
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The memory service on its test row."""
    return await _declared()


# -- the pod -------------------------------------------------------------------


def test_the_pod_is_given_the_notes_and_its_program_and_nothing_else(declared: Recorder) -> None:
    """One directory of the NAS and one ConfigMap: no other path of the export, no Secret, no service account's token."""
    pod = pod_of(declared)
    container = container_of(pod)
    volume, claim = the_one(declared, VOLUME), the_one(declared, CLAIM)
    (notes,) = [it for it in mounts(pod, container).values() if 'persistentVolumeClaim' in it.volume]

    assert volume['spec']['nfs']['path'] == f'{conventions.NAS_EXPORT}/{NOTES_PATH}'
    assert NOTES_PATH.strip('/')
    assert claim['spec']['volumeName'] == volume['metadata']['name']
    assert sorted(kind for it in pod['spec']['volumes'] for kind in it if kind != 'name') == [
        'configMap',
        'persistentVolumeClaim',
    ]
    assert pod['spec']['automountServiceAccountToken'] is False
    assert 'envFrom' not in container
    assert 'env' not in container
    # The notes are written, so nothing on the way to them is read-only.
    assert volume['spec']['nfs'].get('readOnly') is not True
    assert claim['spec']['accessModes'] == ['ReadWriteMany']
    assert notes.volume['persistentVolumeClaim'].get('readOnly') is not True
    assert not notes.read_only


def test_the_container_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    assert container_of(pod_of(declared))['image'] == str(IMAGE)


def test_no_volume_of_the_pod_is_given_to_a_group(declared: Recorder) -> None:
    """An `fsGroup` has the kubelet walk the volume and change its owners, which the export refuses."""
    assert 'fsGroup' not in pod_of(declared)['spec']['securityContext']


def test_a_rollout_stops_the_old_pod_before_it_starts_the_new(declared: Recorder) -> None:
    """A replacement compares and then replaces, which is exact within one process alone."""
    spec = the_one(declared, DEPLOYMENT)['spec']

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
            {'matchLabels': the_one(declared, SERVICE)['spec']['selector']},
            {
                'toEndpoints': [{'matchLabels': PORTAL.selector}],
                'toPorts': [{'ports': [{'port': str(PORTAL_SERVICE.port), 'protocol': 'TCP'}]}],
            },
        )
    ]


def test_the_pod_finds_the_issuer_at_its_addresses_with_no_name_resolved(declared: Recorder) -> None:
    """The egress rule leaves it no DNS, so a pod without the aliases reads no key and answers every token `401`."""
    aliases = [(it['ip'], it['hostnames']) for it in pod_of(declared)['spec']['hostAliases']]

    assert ISSUER.addresses
    assert aliases == [(str(address), [ISSUER.host]) for address in ISSUER.addresses]


def test_its_route_admits_its_paths_alone_and_forwards_to_its_service(declared: Recorder) -> None:
    route, service = the_one(declared, HTTP_ROUTE)['spec'], the_one(declared, SERVICE)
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
        int(it.removeprefix('--keep-alive='))
        for it in container_of(pod_of(declared))['command']
        if it.startswith('--keep-alive=')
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
    pod = pod_of(declared)
    container = container_of(pod)
    for path in mounts(pod, container):
        (base / path.removeprefix('/')).mkdir(parents=True)
    for path, text in config_files(declared, pod, container).items():
        (base / path.removeprefix('/')).write_text(text)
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

        def answers() -> bool:
            status = program.poll()
            assert status is None, f'the program ended with status {status}'
            return running.answers()

        _ = waiting.until(answers, 'the program answers', within=START_TIMEOUT)
        yield running


def test_the_kubelets_question_is_answered_and_is_outside_the_route(declared: Recorder, running: Running) -> None:
    """A probe at a path the server does not answer keeps the pod unready, and one the route admits tells everyone of the NAS."""
    route = the_one(declared, HTTP_ROUTE)
    probe = container_of(pod_of(declared))['readinessProbe']['httpGet']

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

    pod = pod_of(declared)

    assert container_of(pod)['readinessProbe']['timeoutSeconds'] > store.DEADLINE
    assert pod['spec']['terminationGracePeriodSeconds'] > server.GRACE
