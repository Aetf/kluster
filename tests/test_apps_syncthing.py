"""syncthing on the NAS and the WebDAV server beside it, declared against mocks, and the two scripts the instance's pod runs.

Every row here is the test's own: an interface route, a peer port dialed at one
name at the balancer and another at the LAN VIP, a discovery port, and the
WebDAV server's route, each under a name no census row carries. So what is held
is how the rows a component is handed decide what it declares, never what the
census happens to say. The pins of syncthing and the WebDAV server are the
test's own too; the merge's is the one `versions/apps.yaml` pins, because the merge
script runs here under that image's busybox and its `yq`, the bytes the init
container runs (`image_busybox`). The script the instance starts by runs in
the syncthing image `versions/apps.yaml` pins, as the declared pod runs it, over a
home with an index of its own. That home's configuration is one the
merge wrote and the image then saved, from which the last section reads what
syncthing keeps of it.

Literals written here are the upstream projects' contracts: syncthing's
listener schemes, the elements of its configuration, the tables of its index
and what it answers while it opens that index, and the Gateway API's
spellings.
"""

from __future__ import annotations

import io
import sqlite3
import stat
import subprocess
import tarfile
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import image_busybox
import process_sessions
import pytest
import pytest_asyncio
import waiting
from apps_syncthing import (
    DAV,
    DISCOVERY,
    MERGE_IMAGE,
    PEER,
    RETIRED,
    RETIRED_TOO,
    SYNC,
    SYNCTHING_IMAGE,
    WEBDAV_IMAGE,
    writer_key,
)
from exposure_fronts import FRONTS
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import create, joining, podman
from rendered_pods import (
    CONFIG_MAP,
    DEPLOYMENT,
    config_files,
    container_of,
    environment,
    flags,
    in_namespace,
    mounts,
    pod_of,
    the_one,
)

from kluster import conventions
from kluster.components.apps import stdiscosrv as stdiscosrv_app
from kluster.components.apps import syncthing as syncthing_app
from kluster.components.apps.exposure import PORTAL
from kluster.components.apps.stdiscosrv import Stdiscosrv
from kluster.components.apps.syncthing import Syncthing
from kluster.components.apps.syncthing import webdav as webdav_app
from kluster.components.apps.syncthing.webdav import WebDav
from kluster.conventions.routes import Balancer, Exposure, Gate, Host, Port, Route
from kluster.lib.versions import ImagePin, set_pins

pytestmark = pytest.mark.images(pinned('syncthing'), MERGE_IMAGE)

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
SERVICE = 'kubernetes:core/v1:Service'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
CERTIFICATE = 'crds:cert-manager.io/v1:Certificate'


#: The same instance with a peer port on TCP alone, and no device retired.
TCP_PEER = Port('st-peer', 22001, conventions.Transports.TCP, internet=Balancer((Host('st-dial'),)))

#: Device IDs that syncthing 2.1.2 generated (`syncthing generate`), check
#: characters and all: the instance's own, one it keeps, and the two it
#: retires.
SELF = '3BQUJA2-F4Y56AW-RABFL5R-GZUGGJE-YC3ESPT-VP7WVUQ-7BML2LO-D74F5AB'
KEPT = 'TQV3FPD-DQLPTUE-OIPSLXM-GKTBLNH-J23UKBL-GQMONSZ-QMIS5IJ-HRUYPQH'
#: `RETIRED` with one letter changed, which syncthing refuses by its check
#: character.
MISTYPED = '3RC4PLI-37YMKAT-PKEXMJM-QKPPZ4Z-T7IG4QT-OM7E3O2-JZ6GWX5-RSKBJQN'


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The instance, retiring two devices, and the WebDAV server, as the `apps` program declares them."""
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = Syncthing(
            'syncthing',
            exposure=SYNC,
            discovery=DISCOVERY,
            retired_devices=(RETIRED, RETIRED_TOO),
            image=SYNCTHING_IMAGE,
            config_image=MERGE_IMAGE,
            writer_key=writer_key(syncthing_app.NAME),
            fronts=FRONTS,
        )
        _ = WebDav(
            'webdav',
            exposure=DAV,
            image=WEBDAV_IMAGE,
            writer_key=writer_key(webdav_app.NAME),
            fronts=FRONTS,
        )
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def tcp_only() -> Recorder:
    """The instance on a peer port on TCP alone, retiring no device."""
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = Syncthing(
            'syncthing',
            exposure=Exposure(ports=(TCP_PEER,)),
            discovery=DISCOVERY,
            retired_devices=(),
            image=SYNCTHING_IMAGE,
            config_image=MERGE_IMAGE,
            writer_key=writer_key(syncthing_app.NAME),
            fronts=FRONTS,
        )
    return monitor


def merging(pod: Mapping[str, Any]) -> dict[str, Any]:
    """The instance's one init container, which merges the configuration."""
    (init,) = pod['spec']['initContainers']
    return init


def mounted_claims(pod: Mapping[str, Any], container: Mapping[str, Any]) -> dict[str, str]:
    """Each claim a container mounts, by the path it is mounted at."""
    return {
        path: mount.volume['persistentVolumeClaim']['claimName']
        for path, mount in mounts(pod, container).items()
        if 'persistentVolumeClaim' in mount.volume
    }


def nfs_path(monitor: Recorder, namespace: str, claim_name: str) -> str:
    (volume,) = [
        it.inputs
        for it in monitor.of_type(VOLUME)
        if it.inputs['spec']['claimRef'] == {'namespace': namespace, 'name': claim_name}
    ]
    return volume['spec']['nfs']['path']


def rendered(monitor: Recorder) -> Mapping[str, str]:
    return the_one(monitor, CONFIG_MAP, namespace=syncthing_app.NAME)['data']


def options(monitor: Recorder) -> ET.Element:
    found = ET.fromstring(rendered(monitor)['config.xml']).find('options')
    assert found is not None
    return found


# -- the pods ------------------------------------------------------------------


def test_each_container_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    syncthing = pod_of(declared, namespace=syncthing_app.NAME)
    webdav = pod_of(declared, namespace=webdav_app.NAME)

    assert container_of(syncthing)['image'] == str(SYNCTHING_IMAGE)
    assert merging(syncthing)['image'] == str(MERGE_IMAGE)
    assert container_of(webdav)['image'] == str(WEBDAV_IMAGE)


@pytest.mark.parametrize('namespace', [syncthing_app.NAME, webdav_app.NAME])
def test_each_probe_asks_a_port_the_container_listens_on(declared: Recorder, namespace: str) -> None:
    serving = container_of(pod_of(declared, namespace=namespace))
    named = {it['name'] for it in serving['ports']}

    for probe in ('readinessProbe', 'livenessProbe'):
        assert serving[probe]['httpGet']['port'] in named, probe


# -- the exposure --------------------------------------------------------------


@pytest.mark.parametrize(
    ('namespace', 'row', 'gate'),
    [(syncthing_app.NAME, SYNC.routes[0], Gate.SESSION), (webdav_app.NAME, DAV.routes[0], Gate.BASIC)],
)
def test_each_route_reaches_its_pods_behind_its_rows_gate(
    declared: Recorder, namespace: str, row: Route, gate: Gate
) -> None:
    """The route attaches where the row says, asks the portal for the row's form, and forwards to a port the pods listen on."""
    route = the_one(declared, HTTP_ROUTE, namespace=namespace)
    (service,) = [it for it in in_namespace(declared, SERVICE, namespace) if it['spec'].get('type') != 'LoadBalancer']
    pod = pod_of(declared, namespace=namespace)
    serving = container_of(pod)
    (port,) = service['spec']['ports']
    named = {it['name']: it['containerPort'] for it in serving['ports']}
    (rule,) = route['spec']['rules']
    (gate_filter,) = [it for it in rule['filters'] if it['type'] == 'ExternalAuth']

    assert [ref['name'] for ref in route['spec']['parentRefs']] == [conventions.GATEWAY_INTERNET]
    assert route['spec']['hostnames'] == [f'{row.host}.{conventions.ZONE_PRIMARY}']
    assert gate_filter['externalAuth']['http']['path'] == PORTAL.paths[gate]
    assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert named[port['targetPort']] == port['port']


def test_the_peer_ports_services_and_allow_reach_the_instance_on_each_transport(declared: Recorder) -> None:
    """Each Gateway's Service and the world's allow select the instance's pods, which listen on the row's port and transports."""
    pod = pod_of(declared, namespace=syncthing_app.NAME)
    labels = pod['metadata']['labels']
    listening = {(it['containerPort'], it['protocol']) for it in container_of(pod)['ports']}
    services = [
        it for it in in_namespace(declared, SERVICE, syncthing_app.NAME) if it['spec'].get('type') == 'LoadBalancer'
    ]
    allow = the_one(declared, POLICY, f'{PEER.name}-world', namespace=syncthing_app.NAME)

    assert len(services) == 2
    for service in services:
        assert service['spec']['selector'].items() <= labels.items()
        assert {(it['targetPort'], it['protocol']) for it in service['spec']['ports']} == {
            (PEER.port, protocol.upper()) for protocol in PEER.transports.protocols
        }
        assert {(it['targetPort'], it['protocol']) for it in service['spec']['ports']} <= listening
    assert allow['spec']['endpointSelector']['matchLabels'].items() <= labels.items()


# -- the rendered configuration --------------------------------------------------


def test_the_instance_listens_on_the_peer_port_and_announces_each_name_it_is_dialed_at(declared: Recorder) -> None:
    """TCP and QUIC at the row's port, the relays, and the same at each name the row is dialed at, held or not.

    A device with `dynamic` learns the instance's address from what it
    announces, and the one address of the instance the discovery server sees
    is its pod's, which no device reaches.
    """
    primary = conventions.ZONE_PRIMARY
    addresses = [it.text or '' for it in options(declared).findall('listenAddress')]
    # Which relay pool is the program's choice; that there is one is the relation.
    relays = [it for it in addresses if it.startswith('dynamic+')]

    assert len(relays) == 1
    assert sorted(set(addresses) - set(relays)) == sorted(
        [
            'tcp://:22001',
            'quic://:22001',
            f'tcp://st-dial.{primary}:22001',
            f'quic://st-dial.{primary}:22001',
            f'tcp://st-home.{primary}:22001',
            f'quic://st-home.{primary}:22001',
        ]
    )


def test_a_peer_port_on_tcp_alone_is_listened_for_on_tcp_alone(tcp_only: Recorder) -> None:
    """QUIC is syncthing's transport over UDP, so a row that carries no UDP gets no QUIC address, which would never connect."""
    addresses = [it.text or '' for it in options(tcp_only).findall('listenAddress')]

    assert [it for it in addresses if it.startswith('quic://')] == []
    assert f'tcp://st-dial.{conventions.ZONE_PRIMARY}:22001' in addresses


def test_the_instance_announces_to_the_discovery_server_at_its_name_and_raw_port(declared: Recorder) -> None:
    assert [it.text for it in options(declared).findall('globalAnnounceServer')] == [
        f'https://st-find.{conventions.ZONE_PRIMARY}:8444'
    ]


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def with_the_discovery_server() -> Recorder:
    """The instance and the discovery server, each from its row of the census, the server admitting the instance."""
    discovery = conventions.routes.EXPOSURES['stdiscosrv']
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = Syncthing(
            'syncthing',
            exposure=conventions.routes.EXPOSURES['syncthing'],
            discovery=discovery.ports[0],
            retired_devices=(),
            image=SYNCTHING_IMAGE,
            config_image=MERGE_IMAGE,
            writer_key=writer_key(syncthing_app.NAME),
            fronts=FRONTS,
        )
        _ = Stdiscosrv(
            'stdiscosrv',
            exposure=discovery,
            announcers=conventions.PolicyPeer(namespace=syncthing_app.NAME, labels=syncthing_app.LABELS),
            image=ImagePin('registry.example.invalid/discosrv', 'v9.9.9', f'sha256:{"3" * 64}'),
            fronts=FRONTS,
        )
    return monitor


def test_the_instance_announces_to_a_name_the_discovery_servers_certificate_carries_on_the_port_it_listens_on(
    with_the_discovery_server: Recorder,
) -> None:
    """The instance checks the server's certificate against the name it dials, so that name is one the certificate is for."""
    (announced,) = [it.text or '' for it in options(with_the_discovery_server).findall('globalAnnounceServer')]
    certificate = the_one(with_the_discovery_server, CERTIFICATE, namespace=stdiscosrv_app.NAME)
    server = container_of(pod_of(with_the_discovery_server, namespace=stdiscosrv_app.NAME))
    address = urlsplit(announced)

    assert address.scheme == 'https'
    assert address.hostname in certificate['spec']['dnsNames']
    assert f':{address.port}' == flags(server)['listen']


def test_the_interface_binds_plain_http_on_the_port_its_service_forwards_to(declared: Recorder) -> None:
    """The Gateway terminates TLS for the name and speaks HTTP to the backend, so the interface serves plain HTTP there.

    The flag decides the bind: syncthing reads it ahead of the image's
    environment, which sets an address of its own, and ahead of the
    configuration's `<gui>`.
    """
    serving = container_of(pod_of(declared, namespace=syncthing_app.NAME))
    named = {it['name']: it['containerPort'] for it in serving['ports']}
    (service,) = [
        it for it in in_namespace(declared, SERVICE, syncthing_app.NAME) if it['spec'].get('type') != 'LoadBalancer'
    ]
    (port,) = service['spec']['ports']
    bind = urlsplit(flags(serving)['gui-address'])

    assert bind.scheme == 'http'
    assert bind.hostname is None
    assert bind.port == named[port['targetPort']]


def test_the_instance_reads_its_configuration_where_the_merge_writes_it(declared: Recorder) -> None:
    """syncthing's home is the directory of the file the merge writes, and both containers mount the state claim above it.

    A home the merge does not write into is one syncthing starts on without
    its devices and folders, and a home outside the claim is lost with the pod.
    """
    pod = pod_of(declared, namespace=syncthing_app.NAME)
    serving, init = container_of(pod), merging(pod)
    _, _, target, _ = init['command']
    (state,) = [
        it['metadata']['name']
        for it in in_namespace(declared, CLAIM, syncthing_app.NAME)
        if it['spec']['storageClassName'] != conventions.SC_NAS
    ]
    home = PurePosixPath(flags(serving)['home'])

    assert PurePosixPath(target).parent == home
    for each in (serving, init):
        (claim,) = [it for path, it in mounted_claims(pod, each).items() if home.is_relative_to(path)]
        assert claim == state, each['name']


def test_the_instance_never_runs_beside_itself(declared: Recorder) -> None:
    """Its index is one process's, so a rollout stops the old pod before it starts the new one."""
    strategy = the_one(declared, DEPLOYMENT, namespace=syncthing_app.NAME)['spec']['strategy']

    assert strategy['type'] == 'Recreate' or strategy.get('rollingUpdate', {}).get('maxSurge') in (0, '0', '0%')


def test_a_new_folder_lands_on_the_nas(declared: Recorder) -> None:
    """The default folder path is where the instance mounts its NAS claim."""
    defaults = ET.fromstring(rendered(declared)['config.xml']).find('defaults/folder')
    assert defaults is not None
    pod = pod_of(declared, namespace=syncthing_app.NAME)
    mounted = mounted_claims(pod, container_of(pod))
    nas_claims = {
        it.inputs['spec']['claimRef']['name']
        for it in declared.of_type(VOLUME)
        if it.inputs['spec']['claimRef']['namespace'] == syncthing_app.NAME
    }

    assert mounted[defaults.get('path', '')] in nas_claims


# -- the claims ------------------------------------------------------------------


@pytest.mark.parametrize('namespace', [syncthing_app.NAME, webdav_app.NAME])
def test_each_namespace_is_one_whose_writer_key_is_sealed(namespace: str) -> None:
    """Each declares a claim backed up by VolSync, whose repository Secret carries the namespace's sealed writer key."""
    assert conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES[namespace]


@pytest.mark.parametrize('namespace', [syncthing_app.NAME, webdav_app.NAME])
def test_each_claim_on_a_node_is_backed_up_and_its_mover_runs_as_the_pod(declared: Recorder, namespace: str) -> None:
    """The instance's home and the server's own files are backed up, read by a mover as the user that wrote them."""
    pod = pod_of(declared, namespace=namespace)
    sources = in_namespace(declared, SOURCE, namespace)
    node_claims = {it['metadata']['name'] for it in in_namespace(declared, CLAIM, namespace)} - {
        it.inputs['spec']['claimRef']['name'] for it in declared.of_type(VOLUME)
    }

    assert node_claims
    assert node_claims <= set(mounted_claims(pod, container_of(pod)).values())
    assert {it['spec']['sourcePVC'] for it in sources} == node_claims
    for source in sources:
        assert (
            source['spec']['restic']['moverSecurityContext']['runAsUser'] == pod['spec']['securityContext']['runAsUser']
        )


def test_the_webdav_servers_folder_is_syncthings_stuff_under_its_own_files(declared: Recorder) -> None:
    """The server serves its own files at its root and, under them, the `Stuff` folder the instance syncs on the NAS."""
    syncthing = pod_of(declared, namespace=syncthing_app.NAME)
    webdav = pod_of(declared, namespace=webdav_app.NAME)
    server = container_of(webdav)
    synced = mounted_claims(syncthing, container_of(syncthing))
    served = mounted_claims(webdav, server)
    (root,) = [it for it in server['args'] if not it.startswith('--')]
    (stuff,) = [path for path in served if path != root]

    assert root in served
    assert stuff.startswith(f'{root}/')
    assert nfs_path(declared, webdav_app.NAME, served[stuff]) == (
        f'{nfs_path(declared, syncthing_app.NAME, synced[syncthing_app.FOLDER_ROOT])}/Stuff'
    )


# -- refusals ----------------------------------------------------------------------


def declare_syncthing(**changed: Any) -> None:
    arguments: dict[str, Any] = {
        'exposure': SYNC,
        'discovery': DISCOVERY,
        'retired_devices': (RETIRED,),
        'image': SYNCTHING_IMAGE,
        'config_image': MERGE_IMAGE,
        'writer_key': writer_key(syncthing_app.NAME),
        'fronts': FRONTS,
    } | changed
    _ = Syncthing('syncthing', **arguments)


@pytest.mark.parametrize('device', [RETIRED.lower(), RETIRED.replace('-', ''), f'{RETIRED} ', 'VPS', MISTYPED])
def test_a_retired_device_that_is_no_device_id_is_refused(device: str) -> None:
    """An ID that is not one matches no device, so the instance would keep the one it was meant to drop, with nothing said.

    A letter changed in a real ID keeps its shape and is caught by the check
    characters alone.
    """
    with pytest.raises(ValueError, match='is not a device ID'):
        declare_syncthing(retired_devices=(RETIRED, device))


@pytest.mark.parametrize('ports', [(), (PEER, DISCOVERY)])
def test_an_exposure_without_exactly_one_peer_port_is_refused(ports: tuple[Port, ...]) -> None:
    with pytest.raises(ValueError, match='one port'):
        declare_syncthing(exposure=Exposure(routes=SYNC.routes, ports=ports))


def test_a_discovery_port_dialed_at_no_name_is_refused() -> None:
    with pytest.raises(ValueError, match='names no host'):
        declare_syncthing(discovery=Port('st-find', 8444, conventions.Transports.TCP, internet=Balancer(())))


# -- the merge -----------------------------------------------------------------------

#: The bound on one run of the merge, which takes a fraction of a second.
MERGE_TIMEOUT = 30

#: A configuration the instance keeps: its devices, among them the two it
#: retires, folders shared with them, one with a retired device alone, and
#: parts the rendered file replaces, the interface's key and an option it does
#: not hold.
KEPT_CONFIG = f"""<configuration version="52">
  <folder id="shared" label="Shared" path="/hostsync/Shared" type="sendreceive">
    <device id="{SELF}" introducedBy=""></device>
    <device id="{KEPT}" introducedBy=""></device>
    <device id="{RETIRED}" introducedBy=""></device>
    <device id="{RETIRED_TOO}" introducedBy=""></device>
  </folder>
  <folder id="alone" label="Alone" path="/hostsync/Alone" type="sendreceive">
    <device id="{RETIRED}" introducedBy=""></device>
  </folder>
  <device id="{SELF}" name="nas" compression="metadata" introducer="false">
    <address>dynamic</address>
  </device>
  <device id="{KEPT}" name="laptop" compression="metadata" introducer="true">
    <address>dynamic</address>
  </device>
  <device id="{RETIRED}" name="vps" compression="metadata" introducer="false">
    <address>tcp://old.example:22000</address>
  </device>
  <device id="{RETIRED_TOO}" name="old-phone" compression="metadata" introducer="false">
    <address>dynamic</address>
  </device>
  <gui enabled="true" tls="true">
    <address>:8384</address>
    <apikey>kept-by-the-instance</apikey>
  </gui>
  <options>
    <listenAddress>tcp://:22000</listenAddress>
    <maxSendKbps>100</maxSendKbps>
  </options>
</configuration>
"""


@pytest.fixture(scope='module', name='merge_path')
def merge_path_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> str:
    """The `PATH` the merge's image gives it: its busybox's applets and its `yq`."""
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    shell = image_busybox.applets(image_busybox.extracted(MERGE_IMAGE, cache), tmp_path_factory.mktemp('merge-shell'))
    yq = image_busybox.copied(MERGE_IMAGE, '/usr/bin/yq', cache)
    return f'{shell}:{yq.parent}'


def run_merge(
    monitor: Recorder, tmp_path: Path, path: str, kept: str | None
) -> tuple[subprocess.CompletedProcess[bytes], Path]:
    """The declared init container run over `kept` in its home, and the home it ran in.

    With no `kept`, it runs over what the claim under `tmp_path` holds: nothing
    on the first run, and what the runs before it left on each run after.
    """
    init = merging(pod_of(monitor, namespace=syncthing_app.NAME))
    state, mounted = tmp_path / 'state', tmp_path / 'rendered'
    home = state / PurePosixPath(syncthing_app.HOME).relative_to(syncthing_app.STATE_MOUNT)
    state.mkdir(exist_ok=True)
    mounted.mkdir(exist_ok=True)
    for name, text in rendered(monitor).items():
        _ = (mounted / name).write_text(text)
    if kept is not None:
        home.mkdir(mode=0o700)
        _ = (home / 'config.xml').write_text(kept)

    def local(argument: str) -> str:
        for prefix, directory in ((syncthing_app.STATE_MOUNT, state), (syncthing_app.RENDERED_MOUNT, mounted)):
            if argument.startswith(f'{prefix}/'):
                return str(directory / argument.removeprefix(f'{prefix}/'))
        return argument

    shell, *arguments = init['command']
    assert shell == '/bin/sh'
    ran = process_sessions.run(
        [str(Path(path.split(':')[0]) / 'sh'), *map(local, arguments)],
        env={**environment(init), 'PATH': path},
        timeout=MERGE_TIMEOUT,
    )
    return ran, home


def merged(monitor: Recorder, tmp_path: Path, path: str, kept: str | None) -> ET.Element:
    """The instance's configuration after the declared init container has run over `kept`, or over none."""
    ran, home = run_merge(monitor, tmp_path, path, kept)
    assert ran.returncode == 0, ran.stderr
    return ET.parse(home / 'config.xml').getroot()


def device_ids(element: ET.Element) -> list[str]:
    return [it.get('id', '') for it in element.findall('device')]


def test_an_instance_with_no_home_takes_the_rendered_configuration_in_a_home_closed_to_group_and_other(
    declared: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """syncthing corrects its home to `0700` at each start, which it can do only to a directory it owns."""
    ran, home = run_merge(declared, tmp_path, merge_path, kept=None)

    assert ran.returncode == 0, ran.stderr
    assert ET.tostring(ET.parse(home / 'config.xml').getroot()) == ET.tostring(
        ET.fromstring(rendered(declared)['config.xml'])
    )
    assert stat.S_IMODE(home.stat().st_mode) & 0o077 == 0


def test_an_instance_started_again_after_its_rendering_changed_takes_the_new_rendering(
    declared: Recorder, tcp_only: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """A pod replaced before syncthing rewrites its configuration starts on the file the first start installed.

    That file holds no device, and a change to the declaration renders another
    one, so the merge tells it by the record of what it installed.
    """
    first, home = run_merge(declared, tmp_path, merge_path, kept=None)
    assert first.returncode == 0, first.stderr

    second, _ = run_merge(tcp_only, tmp_path, merge_path, kept=None)

    assert second.returncode == 0, second.stderr
    assert (home / 'config.xml').read_text() == rendered(tcp_only)['config.xml']


def test_an_instance_whose_home_holds_the_rendered_configuration_and_no_record_takes_it_again(
    declared: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """A run cut between writing the configuration and recording it leaves the rendered file with no record."""
    text = rendered(declared)['config.xml']

    ran, home = run_merge(declared, tmp_path, merge_path, kept=text)

    assert ran.returncode == 0, ran.stderr
    assert (home / 'config.xml').read_text() == text


def test_the_merge_refuses_the_configuration_it_installed_cut_short_and_leaves_it_as_it_was(
    declared: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """A file cut short is neither the record nor the rendered file, and yq reads it as holding no device."""
    first, home = run_merge(declared, tmp_path, merge_path, kept=None)
    assert first.returncode == 0, first.stderr
    text = rendered(declared)['config.xml']
    cut = text[: len(text) // 2]
    _ = (home / 'config.xml').write_text(cut)

    second, _ = run_merge(declared, tmp_path, merge_path, kept=None)

    assert second.returncode != 0
    assert (home / 'config.xml').read_text() == cut


def test_the_merge_replaces_the_rendered_parts_and_keeps_the_instances_devices_and_folders(
    tcp_only: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """The options and the interface are the rendered ones whole; every device and folder the instance holds stays.

    With no device retired, the default device the rendered file declares,
    whose ID is empty, stays too.
    """
    result = merged(tcp_only, tmp_path, merge_path, kept=KEPT_CONFIG)
    source = ET.fromstring(rendered(tcp_only)['config.xml'])
    kept = ET.fromstring(KEPT_CONFIG)

    for part in ('gui', 'options', 'defaults'):
        found, expected = result.find(part), source.find(part)
        assert found is not None
        assert expected is not None
        assert ET.tostring(found) == ET.tostring(expected), part
    assert device_ids(result) == device_ids(kept)
    assert {it.get('id'): device_ids(it) for it in result.findall('folder')} == {
        it.get('id'): device_ids(it) for it in kept.findall('folder')
    }


def test_the_merge_drops_a_retired_device_from_the_devices_and_from_every_folder(
    declared: Recorder, tmp_path: Path, merge_path: str
) -> None:
    """Each of them, including from a folder one was the only device on, which the configuration holds as one element.

    Two are retired, so the list the component hands the script is split
    where the component joined it.
    """
    result = merged(declared, tmp_path, merge_path, kept=KEPT_CONFIG)

    assert device_ids(result) == [SELF, KEPT]
    assert {it.get('id'): device_ids(it) for it in result.findall('folder')} == {
        'shared': [SELF, KEPT],
        'alone': [],
    }
    defaults = result.find('defaults')
    assert defaults is not None
    assert device_ids(defaults) == ['']


@pytest.mark.parametrize(
    'kept',
    [
        pytest.param('', id='empty'),
        pytest.param(' \n\n  \n', id='whitespace'),
        pytest.param('<configuration/>\n', id='no-device'),
        pytest.param(KEPT_CONFIG[: KEPT_CONFIG.index('<device id=')], id='truncated'),
    ],
)
def test_the_merge_refuses_a_configuration_that_holds_no_device_and_is_not_what_the_merge_installed_and_leaves_it_as_it_was(
    declared: Recorder, tmp_path: Path, merge_path: str, kept: str
) -> None:
    """yq reads a file cut short or emptied as nothing, and a merge over it would keep no device and no folder.

    The init container fails instead, so the pod does not start on a
    configuration that shares nothing, and the file is left for whoever
    restores it.
    """
    ran, home = run_merge(declared, tmp_path, merge_path, kept)

    assert ran.returncode != 0
    assert (home / 'config.xml').read_text() == kept
    assert sorted(it.name for it in home.iterdir()) == ['config.xml']


# -- the index IDs -------------------------------------------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_syncthing`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: How long a start may take to reach what a case waits for, a second or two on
#: an idle machine: a stop-loss.
READY_TIMEOUT = 60

#: The bound on a case that runs the instance: the pull and the start that make
#: the module's home, which the first case pays for, and the case's own starts.
#: A stop-loss, which nothing asserts on.
INSTANCE_CASE_TIMEOUT = PULL_TIMEOUT + 4 * READY_TIMEOUT

#: The index ID a case puts in the index for every device, as the instance's own
#: and each peer's stand there: a start that drops the IDs leaves none of them.
KNOWN_ID = 'feedfacefeedface'

#: The most files of a folder written at once, in a folder kept in an older form
#: of the configuration: the default of its day, which the migration to form 51
#: replaces wherever a folder holds it (`migrateToConfigV51` in syncthing's
#: `lib/config/migrations.go`).
OLD_CONCURRENT_WRITES = '2'

#: A configuration the instance keeps in form 50, older than the one the template
#: is written in: one folder, and one peer.
OLDER_CONFIG = f"""<configuration version="50">
  <folder id="kept" path="{syncthing_app.FOLDER_ROOT}/Kept">
    <maxConcurrentWrites>{OLD_CONCURRENT_WRITES}</maxConcurrentWrites>
  </folder>
  <device id="{KEPT}"></device>
</configuration>
"""

#: What syncthing answers at every path, with status 200, while it opens its
#: index (`migratingAPI` in its `cmd/syncthing/main.go`), served at `OPENING_PORT`
#: beside the instance by a shell that writes a line to `ASKED` for each request.
OPENING_PORT = 8385
ASKED = '/tmp/asked'
OPENING = f"""
while read -r line && [ "${{#line}}" -gt 1 ]; do :; done
printf 'HTTP/1.0 200 OK\\r\\nContent-Type: text/plain; charset=utf-8\\r\\n\\r\\n*** Database migration in progress ***\\n\\n'
echo >>{ASKED}
"""


class Start:
    """One start of the instance's container, as a case watches it and ends it."""

    def __init__(self, name: str, command: process_sessions.Command, log: Path) -> None:
        self._name = name
        self._command = command
        self._log = log

    def until(self, reached: Callable[[], bool]) -> None:
        """Wait until `reached`, and fail with the container's log where it ends first or takes past `READY_TIMEOUT`."""

        def look() -> bool:
            if reached():
                return True
            status = self._command.poll()
            assert status is None, f'the container ended first, with status {status}:\n{self._log.read_text()}'
            return False

        _ = waiting.until(
            look, 'the start reaches what the case waits for', within=READY_TIMEOUT, explain=self._log.read_text
        )

    def stop(self) -> int:
        """Stop the container as the kubelet does, SIGTERM and SIGKILL once its time is up, and return its status."""
        _ = podman('stop', f'--time={COMMAND_TIMEOUT // 2}', self._name)
        return self._command.wait(timeout=COMMAND_TIMEOUT)


#: The pause of the container's script between two looks at syncthing's API,
#: and the one it has here, which says how soon it goes on and nothing of what
#: it does.
PAUSE, BRISK = 'sleep 1\n', 'sleep 0.1\n'


def brisk(text: str) -> str:
    return text.replace(PAUSE, BRISK)


class Instance:
    """The instance's state volume, held by a container of the pinned image that outlives each start over it."""

    def __init__(self, monitor: Recorder, holder: str, reference: str, scratch: Path) -> None:
        self._pod = pod_of(monitor, namespace=syncthing_app.NAME)
        self._container = container_of(self._pod)
        self._files = {
            path: brisk(text)
            for path, text in config_files(monitor, self._pod, self._container, namespace=syncthing_app.NAME).items()
        }
        self._holder = holder
        self._reference = reference
        self._scratch = scratch

    @property
    def user(self) -> str:
        context = self._pod['spec']['securityContext']
        return f'{int(context["runAsUser"])}:{int(context["runAsGroup"])}'

    def shell(self, script: str, *arguments: str, input: bytes | None = None) -> bytes:  # noqa: A002 -- `subprocess.run`'s own name
        """`script` run beside the instance, in its network and over its volume, as the pod's user."""
        return process_sessions.run(
            ['podman', 'exec', '--interactive', f'--user={self.user}', self._holder, '/bin/sh', '-euc', script, 'sh', *arguments],
            input=input,
            timeout=COMMAND_TIMEOUT,
            check=True,
        ).stdout  # fmt: skip

    def holds(self, script: str, *arguments: str) -> bool:
        """Whether `script` succeeds beside the instance."""
        return self.shell(f'if {script}; then echo yes; fi', *arguments) != b''

    def healthy(self) -> bool:
        path = self._container['readinessProbe']['httpGet']['path']
        return self.holds('curl -sf -o /dev/null "$1"', f'http://127.0.0.1:{syncthing_app.GUI_PORT}{path}')

    def recorded(self) -> bool:
        return self.holds('[ -e "$1/index-ids.dropped" ]', syncthing_app.HOME)

    def asked_twice_while_opening(self) -> bool:
        """Whether the stand-in at `OPENING_PORT` was asked again, by one that did not take its first answer."""
        return self.holds(f'[ "$(cat {ASKED} 2>/dev/null | wc -l)" -ge 2 ]')

    @contextmanager
    def index(self) -> Generator[Path]:
        """The index of an instance that is not running, as a directory of the case's that replaces it at the block's end."""
        at = f'{syncthing_app.HOME}/index-v2'
        directory = self._scratch / f'index-{uuid.uuid4().hex[:12]}'
        with tarfile.open(fileobj=io.BytesIO(self.shell('tar -C "$1" -cf - .', at))) as tar:
            tar.extractall(directory, filter='data')
        yield directory
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode='w') as tar:
            tar.add(directory, arcname='.')
        _ = self.shell('rm -rf "$1"/*; tar -C "$1" -xf -', at, input=packed.getvalue())

    def give_known_ids(self) -> None:
        """Make `KNOWN_ID` the index ID of every device in the folder's database."""
        with self.index() as index, closing(sqlite3.connect(folder_database(index))) as database, database:
            _ = database.execute(
                'INSERT OR REPLACE INTO indexids (device_idx, index_id, sequence) SELECT idx, ?, 0 FROM devices',
                (KNOWN_ID,),
            )

    def keeps_the_known_ids(self) -> bool:
        with self.index() as index, closing(sqlite3.connect(folder_database(index))) as database:
            return (KNOWN_ID,) in database.execute('SELECT index_id FROM indexids').fetchall()

    @contextmanager
    def start(self, *, command: list[str] | None = None) -> Generator[Start]:
        """The container started over the volume as the pod runs it, or with `command` in its command's place."""
        name = f'kluster-test-syncthing-{uuid.uuid4().hex[:12]}'
        log = self._scratch / f'{name}.log'
        with (
            process_sessions.removing(name, timeout=COMMAND_TIMEOUT),
            log.open('wb') as output,
        ):
            create(
                self._reference,
                self._pod,
                self._container,
                name=name,
                label=LABEL,
                network=joining(self._holder),
                files=self._files,
                volumes_from=self._holder,
                command=None if command is None else [*command, *self._container['args']],
            )
            with process_sessions.started(
                ['podman', 'start', '--attach', name], stdout=output, stderr=process_sessions.STDOUT
            ) as running:
                yield Start(name, running, log)

    @property
    def command(self) -> list[str]:
        return self._container['command']

    @property
    def command_while_opening(self) -> list[str]:
        """The container's command with the stand-in at `OPENING_PORT` for the health check it asks."""
        served = f'127.0.0.1:{syncthing_app.GUI_PORT}'
        assert len([it for it in self.command if served in it]) == 1
        return [it.replace(served, f'127.0.0.1:{OPENING_PORT}') for it in self.command]


def folder_database(index: Path) -> Path:
    """The database of the one folder the instance holds."""
    (found,) = index.glob('folder.*.db')
    return found


@contextmanager
def instance_over(monitor: Recorder, scratch: Path, home: bytes) -> Generator[Instance]:
    """An instance whose home holds the files of the archive `home`, none of them running yet."""
    require_podman('the instance is run from the image it is pinned to with it')
    reference = pulled(pinned('syncthing'))
    holder = f'kluster-test-syncthing-home-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(holder, timeout=COMMAND_TIMEOUT):
        # The volume is the one the image declares, anonymous, which goes with
        # the last container that mounts it.
        _ = podman(
            'run', '--detach', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}', process_sessions.LOG_TO_FILE,
            f'--name={holder}', '--network=none', '--user=0:0', '--entrypoint=nc',
            reference, '-lk', '-p', str(OPENING_PORT), '-e', '/bin/sh', '-c', OPENING,
        )  # fmt: skip
        instance = Instance(monitor, holder, reference, scratch)
        _ = podman('exec', '--user=0:0', holder, 'chown', instance.user, syncthing_app.STATE_MOUNT)
        _ = instance.shell('mkdir -m 0700 "$1"; tar -C "$1" -xf -', syncthing_app.HOME, input=home)
        yield instance


@pytest.fixture(scope='module', name='kept_home')
def kept_home_fixture(declared: Recorder, merge_path: str, tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """The home of an instance that has run without the script, as an archive: one folder, and `KNOWN_ID` in its index.

    It ran on `OLDER_CONFIG` with the rendered one merged into it. syncthing
    writes its configuration anew at a start that finds it in an older form,
    so the archive's is the one it saved.
    """
    content = ET.tostring(merged(declared, tmp_path_factory.mktemp('kept-merge'), merge_path, OLDER_CONFIG))
    member = tarfile.TarInfo('config.xml')
    member.size = len(content)
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode='w') as tar:
        tar.addfile(member, io.BytesIO(content))

    with instance_over(declared, tmp_path_factory.mktemp('kept-home'), packed.getvalue()) as instance:
        with instance.start(command=['/bin/entrypoint.sh', '/bin/syncthing']) as start:
            start.until(lambda: instance.healthy() and instance.holds('ls "$1"/index-v2/folder.*', syncthing_app.HOME))
            _ = start.stop()
        instance.give_known_ids()
        return instance.shell('tar -C "$1" -cf - .', syncthing_app.HOME)


@pytest.mark.timeout(INSTANCE_CASE_TIMEOUT)
def test_a_home_drops_its_index_ids_at_the_start_that_records_it_and_at_no_other(
    declared: Recorder, kept_home: bytes, tmp_path: Path
) -> None:
    """One home through its starts, each of which finds `KNOWN_ID` in its index.

    1.  **Its API has not answered.** What syncthing serves while it opens
        its index, ahead of the drop, is no answer of its API, so the start
        leaves no record; and a stop reaches syncthing at such a start too.
    2.  **The home has no record**, and its index lists a folder with no
        database. The IDs are dropped and the home is recorded. syncthing
        ends with an error at a start that drops the IDs of such an index,
        and repairs it at one that does not.
    3.  **The home is as the last start left it**: the IDs are kept.
    4.  **The home was restored over the files that stand**: the IDs are
        dropped again, and the home, whose index is sound, is recorded. It is
        the restore that leaves the witness most like itself, since restic
        sets the times of a file whose content stands, which keeps its inode.
    """
    with instance_over(declared, tmp_path, kept_home) as instance:
        with instance.start(command=instance.command_while_opening) as opening:
            opening.until(lambda: instance.healthy() and instance.asked_twice_while_opening())
            assert not instance.recorded(), 'recorded before its API answered'
            assert opening.stop() == 0, 'a stop did not reach syncthing before its API answered'
        assert not instance.recorded(), 'recorded by a start whose API never answered'

        instance.give_known_ids()
        with instance.index() as index, closing(sqlite3.connect(index / 'main.db')) as database, database:
            _ = database.execute("INSERT INTO folders (folder_id) VALUES ('no-database')")
        with instance.start() as first:
            first.until(instance.recorded)
            assert instance.healthy(), 'recorded, and does not answer'
            assert first.stop() == 0
        assert not instance.keeps_the_known_ids(), 'a home with no record kept its index IDs'

        instance.give_known_ids()
        with instance.start() as second:
            second.until(instance.healthy)
            assert second.stop() == 0
        assert instance.keeps_the_known_ids(), 'a home as the last start left it dropped its index IDs'

        _ = instance.shell(r'find "$1" -type f -exec touch -r {} {} \;', syncthing_app.HOME)
        with instance.start() as restored:
            # The API first: the script removes the old record before it starts syncthing.
            restored.until(lambda: instance.healthy() and instance.recorded())
            assert restored.stop() == 0
        assert not instance.keeps_the_known_ids(), 'a restored home kept its index IDs'


# -- what syncthing keeps of the configuration it is given ---------------------------


def saved_configuration(home: bytes) -> ET.Element:
    """The configuration in the archive of an instance's home."""
    with tarfile.open(fileobj=io.BytesIO(home)) as tar:
        file = tar.extractfile('./config.xml')
        assert file is not None
        return ET.parse(file).getroot()


def stated(element: ET.Element, above: str = '') -> Iterator[tuple[str, str, str]]:
    """Everything a configuration says: each element's text and attributes, by the path of tags to it."""
    path = f'{above}/{element.tag}'
    yield path, '', (element.text or '').strip()
    for name, value in element.items():
        yield path, name, value
    for child in element:
        yield from stated(child, path)


@pytest.mark.timeout(INSTANCE_CASE_TIMEOUT)
def test_what_the_rendered_configuration_states_survives_the_instances_own_save(
    declared: Recorder, kept_home: bytes
) -> None:
    """syncthing drops what it does not read, an unknown element or attribute, with nothing logged, and writes its own default there.

    `version` is left out: it names the form the template is written in, which
    may be older than the one syncthing writes.
    """
    source = ET.fromstring(rendered(declared)['config.xml'])
    del source.attrib['version']
    saved = saved_configuration(kept_home)

    # syncthing wrote it: every configuration it writes holds the instance's own device, and this one was given a peer's alone.
    assert set(device_ids(saved)) > {KEPT}
    assert set(stated(source)) - set(stated(saved)) == set()


@pytest.mark.timeout(INSTANCE_CASE_TIMEOUT)
def test_a_folder_kept_in_an_older_form_than_the_rendered_configurations_is_migrated(kept_home: bytes) -> None:
    """syncthing migrates a file by the form it says it is in, so a merge that raised it would leave the folder as it was, with nothing logged."""
    (folder,) = saved_configuration(kept_home).findall('folder')

    assert folder.findtext('maxConcurrentWrites') not in (None, OLD_CONCURRENT_WRITES)
