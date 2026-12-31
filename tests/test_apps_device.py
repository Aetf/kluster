"""The device relay, declared against mocks, with `socat` run from its pin.

Every row here is the test's own, under a name no census row carries, and so
is every device, at an address of the test's own on a home network: a plain
one on the IoT VLAN behind two names, and one on the server LAN serving TLS on
its own certificate. So what is held is how the relay reads the row it is
handed, never what the census happens to say. The cases that run the pinned
image dial a device of the case's own on the container's loopback.

Literals written here are the upstream projects' contracts: Cilium's policy
fields, the Gateway API's, and `socat`'s addresses and its log line for a
listener that is up.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from ipaddress import IPv4Address, ip_network
from pathlib import Path
from typing import Any

import process_sessions
import pytest
import pytest_asyncio
from apps_device import IMAGE, PLAIN, TWO_ROUTES
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from exposure_fronts import FRONTS
from mock_monitor import Recorder, declaring, run_with
from node_selection import matches
from pinned_image import COMMAND_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import create
from rendered_pods import DEPLOYMENT, container_of, pod_of

from kluster import conventions
from kluster.components.apps.device import DeviceRelay, dialed
from kluster.conventions.routes import REWRITE, Device, Exposure, Route

pytestmark = pytest.mark.images(pinned('device-relay'))

SERVICE = 'kubernetes:core/v1:Service'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'

#: The identity Cilium gives what a Gateway's Envoy forwards.
INGRESS_ENTITY = 'ingress'

#: A device on the server LAN serving TLS on a certificate of its own, at one
#: home name.
SELF_SIGNED = Device(conventions.SERVER_LAN.v4[77], 443, self_signed=True)
CARD = Exposure(routes=(Route('dv-card', lan=REWRITE),), device=SELF_SIGNED)


@dataclass(frozen=True)
class Declared:
    monitor: Recorder
    relay: DeviceRelay
    namespace: str


async def _declared(name: str, exposure: Exposure) -> Declared:
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        relay = DeviceRelay(name, exposure=exposure, image=IMAGE, fronts=FRONTS)
    return Declared(monitor, relay, name)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def plain() -> Declared:
    """A relay to a device that serves plain HTTP, behind two names."""
    return await _declared('dv-plain', TWO_ROUTES)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def card() -> Declared:
    """A relay to a device that serves TLS on a certificate of its own."""
    return await _declared('dv-card', CARD)


def in_namespace(declared: Declared, typ: str) -> list[dict[str, Any]]:
    return [
        it.inputs
        for it in declared.monitor.of_type(typ)
        if it.inputs['metadata'].get('namespace') == declared.namespace
    ]


def specs_selecting(declared: Declared) -> Iterator[dict[str, Any]]:
    """Every policy spec in the relay's namespace that selects its pod: Cilium admits what any of them allows."""
    labels = pod_of(declared.monitor)['metadata']['labels']
    for policy in in_namespace(declared, POLICY):
        for spec in [policy['spec']] if 'spec' in policy else policy['specs']:
            if matches(spec['endpointSelector'], labels):
                yield spec


# -- the pod -------------------------------------------------------------------


def test_the_relays_pod_states_the_home_site_its_device_derives(plain: Declared) -> None:
    """The device is on a home network, which no cloud node has a route to.

    The pod mounts no claim and has no probe, so one that stated nothing would
    be ready on a cloud node, and reach nothing.
    """
    stated = plain.relay.constraints

    assert stated.site is not None
    assert stated.pod_fields_json().items() <= pod_of(plain.monitor)['spec'].items()


# -- the policy ----------------------------------------------------------------


@pytest.mark.parametrize('fixture', ['plain', 'card'])
def test_the_relay_is_let_out_to_the_device_on_its_port_and_nowhere_else(
    fixture: str, request: pytest.FixtureRequest
) -> None:
    """Its egress is an allow-list of one: the device's address, on the device's port.

    An egress allow switches the pod to default-deny on egress unless the
    policy carrying it turns that off, so what the allows name is all the pod
    reaches.
    """
    declared: Declared = request.getfixturevalue(fixture)
    device = PLAIN if fixture == 'plain' else SELF_SIGNED
    allowed: set[tuple[object, str, int]] = set()
    denies_the_rest = False
    for spec in specs_selecting(declared):
        rules = spec.get('egress', [])
        if rules and spec.get('enableDefaultDeny', {}).get('egress', True):
            denies_the_rest = True
        for rule in rules:
            assert set(rule) == {'toCIDR', 'toPorts'}, f'the relay is let out to a peer by {sorted(rule)}'
            allowed |= {
                (ip_network(cidr), port['protocol'], int(port['port']))
                for cidr in rule['toCIDR']
                for ports in rule['toPorts']
                for port in ports['ports']
            }

    assert denies_the_rest
    assert allowed == {(ip_network(device.address), 'TCP', device.port)}


def test_the_relay_admits_what_a_gateway_forwards_and_no_peer_outside_its_namespace(plain: Declared) -> None:
    """From outside its namespace, only the `ingress` entity reaches the relay; inside it, the relay is the one pod."""
    admitted: set[str] = set()
    for spec in specs_selecting(plain):
        for rule in spec.get('ingress', []):
            for field, value in rule.items():
                if field == 'fromEntities':
                    admitted |= {f'entity {it}' for it in value}
                elif field == 'fromEndpoints':
                    # A selector naming no namespace selects in the policy's own.
                    admitted |= {f'endpoints {it}' for it in value if it != {}}
                elif field != 'toPorts':
                    admitted.add(f'{field} {value}')

    assert admitted == {f'entity {INGRESS_ENTITY}'}
    assert len(in_namespace(plain, DEPLOYMENT)) == 1


@pytest.mark.parametrize('fixture', ['plain', 'card'])
def test_the_namespace_declares_the_device_as_its_reach(fixture: str, request: pytest.FixtureRequest) -> None:
    """The egress block denies a home address to every application pod unless its namespace declares the reach."""
    declared: Declared = request.getfixturevalue(fixture)
    device = PLAIN if fixture == 'plain' else SELF_SIGNED

    assert [(it.address, it.port, it.transports) for it in declared.relay.namespace.reaches] == [
        (device.address, device.port, conventions.Transports.TCP)
    ]


# -- the routes ----------------------------------------------------------------


def test_every_route_of_the_exposure_is_backed_by_the_relay(plain: Declared) -> None:
    """Each name's route forwards to the relay's Service, whose port reaches the one `socat` listens on."""
    (service,) = in_namespace(plain, SERVICE)
    (port,) = service['spec']['ports']
    pod = pod_of(plain.monitor)
    container = container_of(pod)
    named = {it['name']: int(it['containerPort']) for it in container['ports']}
    (listened,) = [int(found) for found in re.findall(r'-LISTEN:(\d+)', ' '.join(container['args']))]
    backed = {
        host
        for route in in_namespace(plain, HTTP_ROUTE)
        for rule in route['spec']['rules']
        if rule.get('backendRefs')
        for host in route['spec']['hostnames']
    }

    for route in in_namespace(plain, HTTP_ROUTE):
        for rule in route['spec']['rules']:
            if rule.get('backendRefs'):
                assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert backed == {f'{row.host}.{conventions.ZONE_PRIMARY}' for row in TWO_ROUTES.routes if isinstance(row, Route)}
    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert named[port['targetPort']] == listened


# -- the dial ------------------------------------------------------------------


@pytest.mark.parametrize('fixture', ['plain', 'card'])
def test_the_relay_dials_the_device_its_exposure_names(fixture: str, request: pytest.FixtureRequest) -> None:
    """The pod's second address is the dial of its own exposure's device, which the cases below run."""
    declared: Declared = request.getfixturevalue(fixture)
    device = PLAIN if fixture == 'plain' else SELF_SIGNED
    _, target = container_of(pod_of(declared.monitor))['args']

    assert target == dialed(device)


#: Why the cases below need podman.
WHY = "the pinned relay is run against a device of the case's own"

#: The label every container of this module carries (framework/testing.md §1.2).
LABEL = f'kluster-test={Path(__file__).stem}'

#: The pin each image the relay is declared with stands for.
PINS = {str(IMAGE): 'device-relay'}

#: The port the case's device listens on, on the container's loopback.
DEVICE_PORT = 9443

#: Where the case's device finds its key and certificate, where it serves TLS.
DEVICE_PEM = '/srv/device.pem'

#: The script a case runs in the pinned image, as the pod's user on its
#: read-only root with no network, its own files in `/dev/shm`, which stays
#: writable beside it. It starts the case's device, an echo server at `$1`,
#: then the relay, which listens on the port `$2`, with the pod's own
#: addresses, the arguments after those, and waits for each listener's log
#: line rather than for any time to pass. What a listener logs is on the
#: container's stderr, and one that ends without that line ends the script.
#: Each logs to a FIFO of its own, so the end of file `up` reads is that
#: listener's and no earlier one's. A first client connects through the relay
#: and is held open, a second connects and is answered while the first is
#: held, and the first is answered again after it. Each client writes its line
#: and reads the answer before its input ends, so no answer races the wait
#: `socat` makes after a side closes.
SCRIPT = r"""
set -u
device=$1 port=$2; shift 2
cd /dev/shm
mkfifo held-in held-out second-in second-out
up() {
    rm -f log; mkfifo log
    "$@" 2>log &
    exec 7<log
    while read -r line <&7; do
        echo "$line" >&2
        case $line in *'listening on'*) cat <&7 >&2 & exec 7<&-; return ;; esac
    done
    exit 1
}
up socat -d -d "$device" EXEC:cat
up socat -d -d "$@"
socat - "TCP4:127.0.0.1:$port" <held-in >held-out &
exec 3>held-in 4<held-out
echo first >&3; read -r held <&4
socat - "TCP4:127.0.0.1:$port" <second-in >second-out &
exec 5>second-in 6<second-out
echo second >&5; read -r second <&6
exec 5>&- 6<&-
echo again >&3; read -r again <&4
exec 3>&-
echo "held=$held second=$second again=$again"
"""

#: What the script prints where the relay held the first connection open
#: across the second and answered both.
BOTH_ANSWERED = 'held=first second=second again=again'


def self_signed_pem() -> str:
    """A key and a certificate it signs itself, as one PEM, valid across every date a run can fall on."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'device')])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime(2000, 1, 1, tzinfo=dt.UTC))
        .not_valid_after(dt.datetime(9999, 12, 31, tzinfo=dt.UTC))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return (key_pem + certificate.public_bytes(serialization.Encoding.PEM)).decode()


@pytest.mark.timeout(PULL_TIMEOUT + 4 * COMMAND_TIMEOUT)
@pytest.mark.parametrize('self_signed', [False, True], ids=['clear', 'tls'])
def test_the_relay_answers_a_second_connection_while_a_first_is_held(plain: Declared, self_signed: bool) -> None:
    """Run as the pod runs it, the relay forwards each connection on its own, in the clear or over TLS to a self-signed device.

    A route holds a connection open as long as its client does, a socket
    upgrade among them, so a relay that served one connection at a time
    would leave every other client of the name unanswered.
    """
    require_podman(WHY)
    pod = pod_of(plain.monitor)
    container = container_of(pod)
    reference = pulled(pinned(PINS[container['image']]))
    listen, _ = container['args']
    (port,) = [int(it['containerPort']) for it in container['ports']]
    device = Device(IPv4Address('127.0.0.1'), DEVICE_PORT, self_signed=self_signed)
    served = (
        f'OPENSSL-LISTEN:{DEVICE_PORT},fork,reuseaddr,cert={DEVICE_PEM},verify=0'
        if self_signed
        else f'TCP4-LISTEN:{DEVICE_PORT},fork,reuseaddr'
    )
    name = f'kluster-test-device-relay-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        create(
            reference,
            pod,
            container,
            name=name,
            label=LABEL,
            files={DEVICE_PEM: self_signed_pem()} if self_signed else {},
            command=['/bin/sh', '-c', SCRIPT, 'sh', served, str(port), listen, dialed(device)],
        )
        ran = process_sessions.run(['podman', 'start', '--attach', name], timeout=COMMAND_TIMEOUT, text=True)

    output = ran.stdout + ran.stderr
    assert BOTH_ANSWERED in ran.stdout, output


# -- refusals ------------------------------------------------------------------


def test_an_exposure_without_a_device_is_refused() -> None:
    """With no device there is nothing to relay to."""
    with pytest.raises(ValueError, match='names no device'):
        _ = DeviceRelay(
            'dv-none', exposure=Exposure(routes=(Route('dv-none', lan=REWRITE),)), image=IMAGE, fronts=FRONTS
        )


def test_a_self_signed_device_off_a_trusted_network_is_refused() -> None:
    """A host on the IoT VLAN is in scope, and one that claims the device's address would be handed every session the relay carries."""
    device = Device(conventions.IOT_VLAN.v4[77], 443, self_signed=True)

    with pytest.raises(ValueError, match='dials unverified'):
        _ = DeviceRelay(
            'dv-iot',
            exposure=Exposure(routes=(Route('dv-iot', lan=REWRITE),), device=device),
            image=IMAGE,
            fronts=FRONTS,
        )
