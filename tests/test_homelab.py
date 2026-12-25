"""The worker VM under libvirt, and the session that declares it.

The worker is ordinary infrastructure — it can be rebuilt — but the disk
under it is not. What keeps the program from resizing or rewriting that disk
out from under a running node is resource options, and each carries its reason
at its declaration (`components/homelab`) rather than a case here restating it.
The cases hold what the declarations produce: the disk and the seed the
worker boots, the pool disk it keeps its claims on, the session the provider
dials, what the stylesheets make of the definitions the provider generates,
and the warning a disk that reads back another capacity than the declared one
raises.

The home-automation domain on the same host is declared nowhere, so nothing
here asserts about it (rfc-002 §13).
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import io
import json
import re
import time
from collections.abc import Iterable, Iterator
from importlib import metadata
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pinned_tools
import process_sessions
import pulumi
import pycdlib
import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_with
from pycdlib.dr import DirectoryRecord
from talos_secrets import generated_secrets

from kluster import conventions
from kluster.components import homelab

CLUSTER = 'kluster'
WORKER = 'worker'
DOMAIN = f'{CLUSTER}-{WORKER}'
MACHINE_CONFIG = 'machine: {}\n'
STORAGE_DIR = '/var/lib/libvirt/kluster'
POOL_DISK_DIR = '/var/lib/libvirt/kluster-fast/volumes'
BRIDGE = 'kvmbr1'
#: A MAC in QEMU's locally administered range, and not the convention's: what
#: is asserted is that the interface carries the one it is handed.
MAC = '52:54:00:12:34:56'
VCPUS = 12
MEMORY_GIB = 10
#: Not the convention's: what is asserted is that the disk is created at the
#: capacity the component is handed.
DISK_GIB = 7
#: Not the convention's either, and not the system disk's: each disk is
#: created at the capacity handed to it.
POOL_DISK_GIB = 11

#: Where the Talos `nocloud` image has been decompressed for the provider to
#: upload. What matters below is that the volume is created *from* it.
IMAGE_PATH = '/var/tmp/kluster-talos-images/talos-v1.11.0-nocloud-amd64-abc123.raw'

#: The domain the pinned provider generates for this declaration, before its
#: stylesheet, as its debug output records it. The stylesheet cases run over it,
#: so what is asserted is the XML libvirt would receive.
TRANSCRIPT = Path(__file__).parent / 'data' / 'homelab-domain.xml'

#: A volume as the pinned provider generates one before its stylesheet, as its
#: debug output records it (`Generated XML for libvirt volume`): the disk's,
#: and every volume's has this shape, with the provider's own `644`. Part of
#: the stylesheet layer with the domain's transcript, and recorded again with
#: it when the pinned provider moves.
PROVIDER_VOLUME_XML = """<volume>
    <name>kluster-worker.raw</name>
    <capacity unit="B">4194304</capacity>
    <target>
        <format type="raw"></format>
        <permissions>
            <mode>644</mode>
        </permissions>
    </target>
</volume>
"""


class Providers(Recorder):
    """Enough of the Talos and libvirt providers to declare the host.

    The Talos half answers with a secrets bundle and a rendered machine
    configuration, because the seed's whole job is to carry that
    configuration; the libvirt half echoes its inputs, which is what a
    definition-only provider does.
    """

    def __init__(self, machine_config: str = MACHINE_CONFIG) -> None:
        super().__init__()
        self.machine_config = machine_config
        #: The patches each machine type's configuration was asked for with.
        self.patches: dict[str, list[str]] = {}

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ != 'talos:machine/secrets:Secrets':
            return {}
        return generated_secrets()

    def answer(self, args: pulumi.runtime.MockCallArgs) -> dict[str, Any]:
        if args.token == 'talos:machine/getConfiguration:getConfiguration':
            arguments = cast('dict[str, Any]', args.args)
            self.patches[str(arguments['machineType'])] = list(arguments.get('configPatches') or [])
            return {'machineConfiguration': self.machine_config}
        return {}


@pytest_asyncio.fixture(autouse=True)
async def monitor(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Providers:
    from kluster.components.homelab import PRIVATE_KEY
    from kluster.lib import workstation

    # The component materializes the session's credential into the checkout's
    # `.credentials/` and names both files relative to the checkout in the
    # connection URI, so every case here runs in a checkout of its own rather
    # than in a layer alone: the running checkout's layer is closed, and a
    # write into it is refused (framework/testing.md §1.1).
    monkeypatch.setattr(workstation, 'repo_root', lambda: tmp_path)
    pulumi.runtime.set_all_config({f'kluster:{PRIVATE_KEY}': IDENTITY})
    return await run_with(Providers(), stack='physical')


def build_cluster(worker_nodes: tuple[str, ...] = (WORKER,)) -> Any:
    from kluster.components.talos import Role, TalosCluster, TalosNode

    def node(role: Role, site: conventions.Site, name: str) -> TalosNode:
        # Any image reference serves: no case here reads the installer, and
        # every node has to name one.
        return TalosNode(role=role, site=site, installer=f'factory.talos.dev/installer/{name}:v1.11.0', bgp_peer=None)

    return TalosCluster(
        CLUSTER,
        cluster_name=CLUSTER,
        endpoint='https://203.0.113.10:6443',
        management_address='203.0.113.10',
        nodes={
            'cp1': node('controlplane', conventions.Site.CLOUD, 'cp1'),
            **{worker: node('worker', conventions.Site.HOME, worker) for worker in worker_nodes},
        },
        volumes={},
        talos_version='v1.11.0',
        kubernetes_version='v1.34.0',
    )


def build(**kwargs: Any) -> Any:
    from kluster.components.homelab import HomelabHost

    # Only when none is handed in: a second cluster beside the caller's would
    # be one more under the same logical name.
    if 'cluster' not in kwargs:
        kwargs['cluster'] = build_cluster()
    kwargs.setdefault('host', str(conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address))
    kwargs.setdefault('storage_dir', STORAGE_DIR)
    kwargs.setdefault('pool_disk_dir', POOL_DISK_DIR)
    kwargs.setdefault('bridge', BRIDGE)
    kwargs.setdefault('mac', MAC)
    kwargs.setdefault('vcpus', VCPUS)
    kwargs.setdefault('memory_gib', MEMORY_GIB)
    kwargs.setdefault('disk_gib', DISK_GIB)
    kwargs.setdefault('pool_disk_gib', POOL_DISK_GIB)
    kwargs.setdefault('image_path', IMAGE_PATH)
    return HomelabHost(CLUSTER, **kwargs)


# -- the worker VM ----------------------------------------------------------


@pytest.mark.asyncio
async def test_the_worker_disk_is_a_raw_image_in_its_own_pool() -> None:
    host = build()

    assert await host.volume.format.future() == homelab.DISK_FORMAT
    # Not the host's existing image pool: this one points at the nodatacow
    # subvolume, which is what makes a VM image on btrfs behave.
    assert await host.volume.pool.future() == await host.pool.name.future()
    target = await host.pool.target.future()
    assert target is not None
    assert target.path == STORAGE_DIR


@pytest.mark.asyncio
async def test_the_worker_boots_because_the_volume_is_created_from_the_talos_image() -> None:
    host = build()

    # The difference between a declared VM and a bootable one. The provider
    # reads this path where the program runs and uploads the bytes into the
    # pool; without it the domain comes up on an empty disk.
    assert await host.volume.source.future() == IMAGE_PATH


@pytest.mark.asyncio
async def test_the_disks_capacity_is_stated_in_its_stylesheet_and_not_beside_its_source(monitor: Providers) -> None:
    host = build()
    request = await registration(monitor, host.volume)

    # The provider refuses `size` beside `source` outright, so stating the
    # worker's disk size as `size` would fail the apply. The stylesheet is
    # where it is stated (`test_the_disk_stylesheet_states_the_capacity_and_the_mode_and_nothing_else`).
    assert 'size' not in dict(request.object)


@pytest.mark.asyncio
async def test_the_pool_disk_is_an_empty_raw_file_in_a_pool_of_its_own(monitor: Providers) -> None:
    """The worker's claims are on `fast`, apart from the system disk, on a disk nothing is uploaded into."""
    host = build()

    assert await host.pool_disk.format.future() == homelab.DISK_FORMAT
    assert await host.pool_disk.pool.future() == await host.fast_pool.name.future()
    assert await host.fast_pool.name.future() != await host.pool.name.future()
    target = await host.fast_pool.target.future()
    assert target is not None
    assert target.path == POOL_DISK_DIR
    # Empty: the thin pool is built on it in the cluster. The capacity is the
    # stylesheet's to state, as the system disk's is.
    request = dict((await registration(monitor, host.pool_disk)).object)
    assert 'source' not in request
    assert 'size' not in request


@pytest.mark.asyncio
async def test_the_domain_boots_the_seed_as_its_second_disk_and_carries_no_cloud_init_cd() -> None:
    """The q35 machine has no IDE bus, and the provider's `cloudinit` attaches the seed on one.

    The pool disk comes third, so the system disk and the seed keep the places
    they boot from.
    """
    host = build()

    assert await host.domain.cloudinit.future() is None
    disks = await host.domain.disks.future()
    assert disks is not None
    assert [disk.volume_id for disk in disks] == [
        await host.volume.id.future(),
        await host.seed.id.future(),
        await host.pool_disk.id.future(),
    ]


@pytest.mark.asyncio
async def test_the_seed_is_a_cidata_image_carrying_the_rendering_and_the_derived_metadata(tmp_path: Path) -> None:
    """What Talos' `nocloud` platform finds: the label, the two files under their names, and nothing else.

    Read back through both name extensions, since a reader may take either.
    The metadata is derived from the node and static, because Talos reads it
    at every boot. There is no `network-config`: an empty one fails to decode,
    and the node's addressing is in its machine configuration.
    """
    host = build()

    iso = _opened_seed(tmp_path / str(await host.seed.source.future()))
    try:
        assert iso.pvd.volume_identifier.decode().rstrip() == 'cidata'
        assert _names(iso, rr_path='/') == ['meta-data', 'user-data']
        assert _names(iso, joliet_path='/') == ['meta-data', 'user-data']
        assert _read(iso, '/user-data') == MACHINE_CONFIG
        assert json.loads(_read(iso, '/meta-data')) == {'instance-id': DOMAIN, 'local-hostname': DOMAIN}
    finally:
        iso.close()


@pytest.mark.asyncio
async def test_the_seed_is_written_into_the_working_directory_where_only_this_machine_can_read_it(
    monitor: Providers, tmp_path: Path
) -> None:
    """It carries the cluster's secrets, as the session's identity does, and sits beside it.

    The volume names it relative to the checkout, because the name is a
    provider input in state and an absolute path differs on every machine.
    """
    async with declaring():
        host = build()

    source = str(await host.seed.source.future())
    seed = _opened(tmp_path, source)
    assert seed.parent == _session_files(monitor, tmp_path)['keyfile'].parent
    assert seed.parent.is_relative_to(homelab.consumer_directory(tmp_path))
    assert seed.stat().st_mode & 0o777 == 0o600
    assert seed.parent.stat().st_mode & 0o777 == 0o700


def test_one_rendering_names_one_seed_and_a_new_one_replaces_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name follows what the seed carries, not the image, whose bytes carry the time it was built.

    A name that moved on every run would be a new `source` on every run; one
    that stayed put across renderings would leave a stale seed under the
    current name. Each build here runs a minute after the one before it.
    """
    from kluster.components.homelab import seed

    clock = iter(range(1_800_000_000, 1_800_100_000, 60))
    monkeypatch.setattr(time, 'time', lambda: float(next(clock)))
    first = seed.write(tmp_path, user_data='one', meta_data='{}')
    again = seed.write(tmp_path, user_data='one', meta_data='{}')
    assert again == first

    second = seed.write(tmp_path, user_data='two', meta_data='{}')

    assert second != first
    assert sorted(tmp_path.iterdir()) == [second]


def _opened_seed(path: Path) -> pycdlib.PyCdlib:
    iso = pycdlib.PyCdlib()
    iso.open_fp(io.BytesIO(path.read_bytes()))
    return iso


def _names(iso: pycdlib.PyCdlib, **path: str) -> list[str]:
    """The names of the files at a directory, in the tree the keyword names: `rr_path` or `joliet_path`."""
    names: list[str] = []
    # pycdlib's own annotation leaves the records' type out of the generator.
    children = cast('Iterator[DirectoryRecord]', iso.list_children(**path))  # pyright: ignore[reportUnknownMemberType]
    for record in children:
        if record.is_dot() or record.is_dotdot():
            continue
        if 'rr_path' in path:
            assert record.rock_ridge is not None
            names.append(record.rock_ridge.name().decode())
        else:
            names.append(record.file_identifier().decode('utf-16-be'))
    return sorted(names)


def _read(iso: pycdlib.PyCdlib, path: str) -> str:
    sink = io.BytesIO()
    iso.get_file_from_iso_fp(sink, rr_path=path)
    return sink.getvalue().decode()


@pytest.mark.asyncio
async def test_the_worker_is_sized_in_the_units_libvirt_uses() -> None:
    host = build()

    assert await host.domain.vcpu.future() == VCPUS
    # MiB, not GiB: the same number in the wrong unit is a 10 MiB node.
    assert await host.domain.memory.future() == MEMORY_GIB * 1024


@pytest.mark.asyncio
async def test_the_worker_joins_the_second_bridge() -> None:
    host = build()
    interfaces = await host.domain.network_interfaces.future()
    assert interfaces is not None
    # One NIC, and only one: the worker's machine configuration names its one
    # physical link by an alias that a second link would leave unassigned,
    # and the node would boot with no address (`talos.uplink_alias_document`).
    assert len(interfaces) == 1

    interface = interfaces[0]
    assert interface.bridge == BRIDGE
    # Stated rather than generated: the worker's link-local is formed from it,
    # and a replacement of the domain has to form the same one.
    assert interface.mac == MAC
    # A real bridge, not macvtap: host-to-guest traffic is load-bearing here
    # (the NAS role serves NFS into the cluster), and macvtap is exactly the
    # path that cannot hairpin back to the host.
    assert interface.macvtap is None
    assert interface.network_name is None


@pytest.mark.asyncio
async def test_the_only_domain_on_this_host_the_program_declares_is_the_worker(monitor: Providers) -> None:
    """The home-automation domain beside it is nobody's declaration here.

    It predates this program and outlives it, its full definition is the
    host's own configuration management's, and every way of declaring it is
    blind or destructive somewhere that matters (rfc-002 §13). A second domain
    appearing under this component is that decision being undone, so the count
    is asserted rather than left to a reader of the constructor.
    """
    async with declaring():
        _ = build()

    assert sorted(monitor.names('libvirt:index/domain:Domain')) == [DOMAIN]


@pytest.mark.asyncio
async def test_a_second_worker_is_a_design_change_not_a_default() -> None:
    with pytest.raises(ValueError, match='exactly one worker VM'):
        build(cluster=build_cluster(worker_nodes=(WORKER, 'worker2')))


# -- the session the provider dials through ---------------------------------
#
# The parameter spellings asserted below are the bridged Terraform provider's
# own (`libvirt/uri/ssh.go`), not libvirt's remote driver's: the provider parses
# the URI itself and opens the connection with Go's SSH client. Getting one of
# them wrong is silent — an unread parameter leaves the run on the machine's
# ambient defaults — so each is pinned by a test rather than by memory.

HOST = '10.144.200.1'
IDENTITY = '-----BEGIN OPENSSH PRIVATE KEY-----\nexample\n-----END OPENSSH PRIVATE KEY-----\n'
#: A second host and identity, for a second stack's session.
OTHER_HOST = '10.144.200.2'
OTHER_IDENTITY = '-----BEGIN OPENSSH PRIVATE KEY-----\nother\n-----END OPENSSH PRIVATE KEY-----\n'


def _dial(tmp_path: Any, host: str = HOST) -> tuple[Any, dict[str, list[str]]]:
    """The parsed URI and its parameters, for a session in a checkout at `tmp_path`."""
    from kluster.components.homelab import connection_uri

    uri = connection_uri(host=host, private_key=IDENTITY, root=tmp_path)
    parts = urlsplit(uri)
    return parts, parse_qs(parts.query)


def _opened(tmp_path: Path, value: str) -> Path:
    """The file a parameter names, as the provider resolves it.

    The values in the URI are relative, and what they are relative to is the
    plugin process's working directory -- the checkout root. Resolving them the
    same way here is what makes the assertions about file contents assertions
    about the file the provider would actually open.
    """
    resolved = tmp_path / value
    assert not Path(value).is_absolute(), f'{value!r} is absolute, and would differ on every machine'
    return resolved


def test_the_endpoint_names_the_service_user_and_the_privileged_daemon(tmp_path: Path) -> None:
    parts, _ = _dial(tmp_path)

    # `/system` is the daemon that owns the storage pool and the domains on
    # this host; a session instance would see neither.
    assert (parts.scheme, parts.netloc, parts.path) == ('qemu+ssh', f'{homelab.LIBVIRT_USER}@{HOST}', '/system')


def test_the_identity_is_materialized_where_only_this_machine_can_read_it(tmp_path: Path) -> None:
    """The credential is configuration; the file it becomes is not.

    A path is a property of the machine running the program, and this program
    runs on a workstation and on a continuous-integration runner alike. So the
    file is written on every run, from the configured key, into the checkout's
    own directory — and the URI is what points the provider at it.
    """
    _, query = _dial(tmp_path)

    keyfile = _opened(tmp_path, query['keyfile'][0])
    assert keyfile.read_text() == IDENTITY
    # The mode matters as much as the content: a private key readable by
    # anything else on the machine is a leaked private key.
    assert keyfile.stat().st_mode & 0o777 == 0o600
    assert keyfile.parent.stat().st_mode & 0o777 == 0o700


def test_the_pin_is_written_against_the_address_the_session_dials(tmp_path: Path) -> None:
    """A `known_hosts` entry is keyed by host, so the key it is keyed by matters.

    A device file stores the pin as a bare `ssh-ed25519 <blob>` with no host name
    in front of it, which is what lets one pinned key match a device at either
    of its addresses. A `known_hosts` file has no such form: the address the
    URI dials is written in front of the blob here, at the moment the endpoint
    that decides it is derived.
    """

    _, query = _dial(tmp_path)

    assert _opened(tmp_path, query['knownhosts'][0]).read_text() == f'{HOST} {conventions.HOMELAB_HOST_KEY}\n'
    assert conventions.HOMELAB_HOST_KEY.startswith('ssh-ed25519 ')


def test_host_key_verification_is_not_switched_off(tmp_path: Path) -> None:
    """Two ways to lose it, and the test exists for the second one.

    `no_verify` disables verification by its mere presence — even
    `no_verify=0` — so it is never emitted. And the parameter that names the
    file is `knownhosts`, one word: spelled `known_hosts` it is simply not
    read, the run falls back on `$HOME/.ssh/known_hosts`, and the session
    trusts whatever that machine happens to have collected.
    """
    parts, query = _dial(tmp_path)

    assert 'no_verify' not in parts.query
    assert 'known_hosts' not in query
    assert query['knownhosts']


def test_the_session_offers_the_identity_it_was_given_and_no_other(tmp_path: Path) -> None:
    """The provider's default is `agent,privkey`, and an agent is ambient.

    A forwarded agent would offer its keys before this one, so what a
    continuous-integration runner does and what a workstation does would differ
    by whatever the operator happened to have loaded.
    """
    _, query = _dial(tmp_path)

    assert query['sshauth'] == ['privkey']


def test_a_session_with_no_identity_is_refused(tmp_path: Path) -> None:
    from kluster.components.homelab import connection_uri

    with pytest.raises(ValueError, match='identity is empty'):
        _ = connection_uri(host=HOST, private_key='   \n', root=tmp_path)


def test_a_checkout_the_provider_would_rewrite_the_path_of_is_refused(tmp_path: Path) -> None:
    """`$` in a path is expanded by the provider before the file is opened.

    The failure that would otherwise follow arrives inside an SSH handshake,
    as an authentication that got no key, which names nothing about why.
    """
    from kluster.components.homelab import connection_uri

    with pytest.raises(ValueError, match=r'expands'):
        _ = connection_uri(host=HOST, private_key=IDENTITY, root=tmp_path / 'build$one')


def _session_files(monitor: Providers, checkout: Path) -> dict[str, Path]:
    """The files the session's URI names, by parameter, as the provider resolves them in `checkout`."""
    uri = str(monitor.inputs_of(f'{CLUSTER}-libvirt', 'pulumi:providers:libvirt')['uri'])
    query = parse_qs(urlsplit(uri).query)
    return {name: _opened(checkout, query[name][0]) for name in ('keyfile', 'knownhosts')}


async def _working_files_of(
    project: str, stack: str, *, identity: str, host: str, machine_config: str, checkout: Path
) -> dict[Path, str | None]:
    """Every working file a run of `project`'s `stack` names, with what it holds when the run is declared."""
    from kluster.components.homelab import PRIVATE_KEY

    pulumi.runtime.set_all_config({f'{project}:{PRIVATE_KEY}': identity})
    monitor = await run_with(Providers(machine_config), stack=stack, project=project)
    async with declaring():
        declared = build(host=host)
    seed = _opened(checkout, str(await declared.seed.source.future()))
    return _held([*_session_files(monitor, checkout).values(), seed])


def _held(paths: Iterable[Path]) -> dict[Path, str | None]:
    """What each file holds, by its digest, and `None` for one that is gone."""
    return {path: hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None for path in paths}


@pytest.mark.parametrize(
    ('one', 'other'),
    [(('kluster-py', 'physical'), ('kluster-py', 'physical-next')), (('kluster-py', 'physical'), ('fork', 'physical'))],
    ids=['two-stacks-of-one-project', 'two-projects-with-one-stack-name'],
)
@pytest.mark.asyncio
async def test_two_stacks_that_declare_the_host_from_one_checkout_keep_each_others_working_files(
    tmp_path: Path, one: tuple[str, str], other: tuple[str, str]
) -> None:
    """Every stack run from a checkout reaches its `.credentials/`, and each working file is the last writer's.

    The identity and `known_hosts` are written over whatever is at their
    paths, and the seed removes every seed beside it, so two stacks at one
    path would each dial with the other's identity and pin, and one stack's
    run would delete the seed the other's volume is to be created from. A
    stack is named within its project, so two projects that share a stack
    name are two stacks too. The two runs differ in every input the files
    are written from.
    """
    first = await _working_files_of(
        *one, identity=IDENTITY, host=HOST, machine_config=MACHINE_CONFIG, checkout=tmp_path
    )
    _ = await _working_files_of(
        *other, identity=OTHER_IDENTITY, host=OTHER_HOST, machine_config='machine: {other: true}\n', checkout=tmp_path
    )

    assert _held(first) == first


def test_the_consumer_directory_is_in_the_checkouts_own_local_directory() -> None:
    """Not an absolute path on one machine: a directory inside the checkout's `.credentials/`.

    The working files under it are not slots. They go there because that
    directory is the `0700` boundary, so that "what on this machine is secret"
    has one answer (physical/homelab-host.md §6).
    """
    from kluster.components.homelab import CONSUMER, consumer_directory
    from kluster.lib import workstation

    assert consumer_directory() == workstation.directory() / CONSUMER
    assert consumer_directory().is_relative_to(workstation.repo_root())


# -- what the stylesheets make of the provider's definitions ----------------
#
# Each stylesheet is applied by the pinned `xsltproc`, with the flags the
# provider runs it with (`libvirt/utils_xslt.go`), to what the provider
# generates, so the result is what libvirt receives.


def test_the_transcript_is_the_installed_providers() -> None:
    """The transcript stands for the pinned provider, and a new provider generates its own.

    A bump of `pulumi-libvirt` is finished when the transcript is recorded
    again from it (its own header says how) and the cases below pass over the
    new one, and the stylesheet layer is gone when the provider declares what
    it works around (`components.homelab`).
    """
    recorded = re.search(r'pulumi-libvirt (\S+) generates', TRANSCRIPT.read_text())
    assert recorded is not None
    assert metadata.version('pulumi-libvirt') == recorded.group(1), (
        'pulumi-libvirt moved: record tests/data/homelab-domain.xml and PROVIDER_VOLUME_XML again from it, '
        'and check templates/domain.xslt.j2 and templates/volume.xslt against them'
    )


@pytest.mark.asyncio
async def test_the_domain_stylesheet_makes_exactly_its_changes(tmp_path: Path) -> None:
    """The disks get their drivers, the pool disk its serial and sectors, the seed goes read-only, the GPU replaces the display.

    Both disks are driven in the format their volumes are created in, with
    `cache=none` and `discard=unmap` (homelab-host.md §1). The pool disk
    carries the serial Talos finds it by, and presents 4096-byte sectors,
    the alignment QEMU takes for its file, so QEMU pads no request of the
    guest. The seed is read-only, so Talos leaves it out of provisioning.
    The provider's SPICE display is one the host's QEMU cannot offer. The
    GPU is a PCI hostdev at the address the convention names, and an
    unmanaged one, so libvirt takes no device from a driver of the host's
    (homelab-host.md §3). Nothing else moves.
    """
    host = build()
    xml = await host.domain.xml.future()
    assert xml is not None and xml.xslt is not None
    etree = _etree()
    provided = etree.XML(_without_comments(TRANSCRIPT.read_text()).encode())
    # A fourth disk, as the system disk under another name and in another
    # format: each template matches its own volume and nothing wider, so this
    # one comes through as the provider wrote it.
    other = copy.deepcopy(provided.find('devices/disk'))
    other.find('driver').set('type', 'qcow2')
    other.find('source').set('volume', 'another.qcow2')
    other.find('target').set('dev', 'vdd')
    provided.find('devices').insert(3, other)

    transformed = etree.XML(_xsltproc(tmp_path, xml.xslt, etree.tostring(provided)))

    expected = copy.deepcopy(provided)
    system_disk, seed_disk, pool_disk, _ = expected.findall('devices/disk')
    assert system_disk.find('source').get('volume') == await host.volume.name.future()
    assert seed_disk.find('source').get('volume') == await host.seed.name.future()
    assert pool_disk.find('source').get('volume') == await host.pool_disk.name.future()
    for disk, volume in ((system_disk, host.volume), (pool_disk, host.pool_disk)):
        driver = disk.find('driver')
        driver.attrib.clear()
        driver.attrib.update(
            {'name': 'qemu', 'type': str(await volume.format.future()), 'cache': 'none', 'discard': 'unmap'}
        )
    serial = etree.SubElement(pool_disk, 'serial')
    serial.text = conventions.HOMELAB_POOL_DISK_SERIAL
    _ = etree.SubElement(pool_disk, 'blockio', logical_block_size='4096', physical_block_size='4096')
    seed_disk.append(etree.Element('readonly'))
    devices = expected.find('devices')
    devices.remove(devices.find('graphics'))
    hostdev = etree.SubElement(devices, 'hostdev', mode='subsystem', type='pci', managed='no')
    source = etree.SubElement(hostdev, 'source')
    gpu = conventions.HOMELAB_GPU.address
    _ = etree.SubElement(
        source,
        'address',
        domain=f'0x{gpu.domain:04x}',
        bus=f'0x{gpu.bus:02x}',
        slot=f'0x{gpu.slot:02x}',
        function=f'0x{gpu.function:x}',
    )
    assert _canonical(transformed) == _canonical(expected)


@pytest.mark.asyncio
async def test_the_worker_finds_its_pool_on_the_disk_the_domain_names_for_it(
    monitor: Providers, tmp_path: Path
) -> None:
    """The serial the domain gives the pool disk is the one the worker's raw volume selects.

    The worker's configuration is the one the seed carries, rendered by the
    cluster the host is handed; without its raw volume the pool disk would be
    attached and never used.
    """
    host = build()
    xml = await host.domain.xml.future()
    assert xml is not None and xml.xslt is not None
    etree = _etree()
    provided = _without_comments(TRANSCRIPT.read_text()).encode()
    transformed = etree.XML(_xsltproc(tmp_path, xml.xslt, provided))
    pool_disk_volume = await host.pool_disk.name.future()
    (pool_disk,) = [
        disk for disk in transformed.findall('devices/disk') if disk.find('source').get('volume') == pool_disk_volume
    ]
    serial = pool_disk.find('serial').text

    _ = await host.seed.source.future()
    documents = [json.loads(patch) for patch in monitor.patches['worker']]
    (raw,) = [document for document in documents if document.get('kind') == 'RawVolumeConfig']
    assert raw['provisioning']['diskSelector']['match'] == f'disk.serial == "{serial}"'


@pytest.mark.parametrize(('disk', 'gib'), [('volume', DISK_GIB), ('pool_disk', POOL_DISK_GIB)])
@pytest.mark.asyncio
async def test_the_disk_stylesheet_states_the_capacity_and_the_mode_and_nothing_else(
    tmp_path: Path, disk: str, gib: int
) -> None:
    """Each disk is created at the capacity the component is handed for it, unallocated, and readable by its owner alone.

    The capacity is `disk_gib` or `pool_disk_gib` in bytes, where the provider
    writes the source's length or a default. The allocation is zero, since
    libvirt preallocates a volume that states none in full. The mode is
    `0600`, since the system disk carries the machine secrets, the pool disk
    the claims, and the provider creates every volume `0644`; the directory
    above the files is the host's, and QEMU needs its search bit.
    """
    host = build()
    etree = _etree()
    expected = etree.XML(PROVIDER_VOLUME_XML.encode())
    expected.find('target/permissions/mode').text = '0600'
    capacity = expected.find('capacity')
    capacity.text = str(gib * (1 << 30))
    allocation = etree.Element('allocation', unit='B')
    allocation.text = '0'
    capacity.addnext(allocation)

    xml = await getattr(host, disk).xml.future()
    assert xml is not None and xml.xslt is not None
    transformed = etree.XML(_xsltproc(tmp_path, xml.xslt, PROVIDER_VOLUME_XML.encode()))

    assert _canonical(transformed) == _canonical(expected)


@pytest.mark.asyncio
async def test_the_seed_stylesheet_changes_the_mode_alone(tmp_path: Path) -> None:
    """The seed carries the machine secrets too, and keeps the capacity its source gives it."""
    host = build()
    etree = _etree()
    expected = etree.XML(PROVIDER_VOLUME_XML.encode())
    expected.find('target/permissions/mode').text = '0600'

    xml = await host.seed.xml.future()
    assert xml is not None and xml.xslt is not None
    transformed = etree.XML(_xsltproc(tmp_path, xml.xslt, PROVIDER_VOLUME_XML.encode()))

    assert _canonical(transformed) == _canonical(expected)


#: Talos's minimal disk (siderolabs/talos v1.13.9, `pkg/minimal/limits.go`,
#: `DiskSize`). Day 1's health gate refuses an EPHEMERAL smaller than this
#: less the other partitions and their GPT overhead (`pkg/cluster/check/nodes.go`,
#: `AllNodesDiskSizes`), and EPHEMERAL takes what a disk leaves past those, so a
#: disk at least this large passes the gate of the run that creates it.
TALOS_MINIMAL_DISK_SIZE = 6 * (1 << 30)


def test_the_disk_the_convention_declares_clears_the_health_gates_floor() -> None:
    """The run that creates the worker ends on day 1's health gate, on the disk as created."""
    assert conventions.HOMELAB_DISK_GIB * (1 << 30) >= TALOS_MINIMAL_DISK_SIZE


# -- the disk the host has, against the one declared -------------------------


class ReadBack(Providers):
    """The libvirt half reading one disk's capacity back as `size`, as a refresh records it."""

    def __init__(self, size: int | None, disk: str = f'{DOMAIN}-disk') -> None:
        super().__init__()
        self.size = size
        self.disk = disk

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'libvirt:index/volume:Volume' and args.name == self.disk and self.size is not None:
            return {'size': self.size}
        return super().computed(args)


async def warnings_of(monitor: Providers, monkeypatch: pytest.MonkeyPatch, *, preview: bool = False) -> list[str]:
    """What declaring the host warns, against `monitor`."""
    _ = await run_with(monitor, stack='physical', preview=preview)
    warned: list[str] = []

    def warn(message: str, *_: object, **__: object) -> None:
        warned.append(message)

    monkeypatch.setattr(pulumi.log, 'warn', warn)
    async with declaring():
        _ = build()
    return warned


@pytest.mark.asyncio
async def test_a_disk_that_reads_back_another_capacity_warns_naming_both(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host grown ahead of the constant, or the constant raised ahead of a replacement."""
    warned = await warnings_of(ReadBack(size=(DISK_GIB + 3) * (1 << 30)), monkeypatch)

    (warning,) = warned
    assert 'system disk' in warning
    assert f'{DISK_GIB + 3} GiB' in warning
    assert f'a replacement creates it at {DISK_GIB} GiB' in warning


@pytest.mark.asyncio
async def test_a_pool_disk_that_reads_back_another_capacity_warns_naming_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pool disk grows the way the system disk does, host first, and its constant can lag the same way."""
    warned = await warnings_of(ReadBack(size=(POOL_DISK_GIB + 5) * (1 << 30), disk=f'{DOMAIN}-pool-disk'), monkeypatch)

    (warning,) = warned
    assert 'pool disk' in warning
    assert f'{POOL_DISK_GIB + 5} GiB' in warning
    assert f'a replacement creates it at {POOL_DISK_GIB} GiB' in warning


@pytest.mark.parametrize('size', [DISK_GIB * (1 << 30), None], ids=['equal', 'absent'])
@pytest.mark.asyncio
async def test_a_disk_at_its_declared_capacity_warns_nothing(monkeypatch: pytest.MonkeyPatch, size: int | None) -> None:
    assert await warnings_of(ReadBack(size=size), monkeypatch) == []


@pytest.mark.asyncio
async def test_a_disk_not_yet_created_warns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A preview of the run that creates the disk, where the size it will read back is unknown."""
    assert await warnings_of(ReadBack(size=None), monkeypatch, preview=True) == []


def _xsltproc(tmp_path: Path, stylesheet: str, document: bytes) -> bytes:
    """`document` through `stylesheet`, as the provider runs the pinned `xsltproc` over a definition."""
    style = tmp_path / 'style.xslt'
    _ = style.write_text(stylesheet)
    source = tmp_path / 'definition.xml'
    _ = source.write_bytes(document)
    ran = process_sessions.run(
        [pinned_tools.located('xsltproc'), '--nomkdir', '--nonet', '--nowrite', str(style), str(source)],
        timeout=30,
    )
    assert ran.returncode == 0, ran.stderr
    return ran.stdout


def _without_comments(text: str) -> str:
    return re.sub(r'<!--.*?-->\s*', '', text, flags=re.S)


def _canonical(element: Any) -> tuple[Any, ...]:
    """An element as its tag, attributes, text and children, with the indentation between elements dropped."""
    return (
        element.tag,
        sorted(element.attrib.items()),
        (element.text or '').strip(),
        [_canonical(child) for child in element],
    )


async def registration(monitor: Providers, resource: pulumi.Resource) -> Any:
    """The options a resource was registered with, once it has been.

    Registration is a background task, so a component's constructor returning
    is not the moment its resources reached the monitor; resolving the URN is.
    """
    return monitor.options_of(str(await resource.urn.future()).rsplit('::', 1)[-1])


def _etree() -> Any:
    return pytest.importorskip('lxml.etree', reason='lxml is present as a dependency of pykeepass')


@pytest.mark.asyncio
async def test_the_session_credential_is_read_where_the_provider_is_built(tmp_path: Path) -> None:
    """The key configures this provider and reaches nothing else.

    A credential that exists only to open a connection is read at the line that
    opens it (rfc-002 §8.1), so it is not a parameter of the component. Where
    the connection goes is: `host` is an ordinary input, and the stack program
    reads it off the roster.
    """
    from kluster.components import homelab

    host = build()
    uri = cast('str | None', await host.provider.uri.future())
    assert uri is not None
    address = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address
    assert urlsplit(uri).netloc == f'{homelab.LIBVIRT_USER}@{address}'
    keyfile: str = parse_qs(urlsplit(uri).query)['keyfile'][0]
    assert _opened(tmp_path, keyfile).read_text() == IDENTITY

    parameters = inspect.signature(homelab.HomelabHost.__init__).parameters
    assert 'private_key' not in parameters
    assert 'uri' not in parameters


@pytest.mark.asyncio
async def test_every_domain_and_volume_is_signed_by_the_hosts_own_provider(monitor: Providers) -> None:
    """Inherited from the component, not re-plumbed onto each child.

    The pool, the disk, the seed and the worker domain are all children of the
    component that built the provider, so each takes it from its parent\'s
    provider map.
    """
    async with declaring():
        _ = build()

    (provider,) = [d.name for d in monitor.declared if d.typ == 'pulumi:providers:libvirt']
    libvirt = [d for d in monitor.declared if d.typ.startswith('libvirt:')]
    assert libvirt, 'the build declared no libvirt resources at all'
    for declaration in libvirt:
        assert f'::{provider}::' in declaration.provider, f'{declaration.name} is not signed by the host provider'
