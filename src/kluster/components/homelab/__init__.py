"""The Talos worker VM under libvirt, the storage pools, the disks and the seed it boots from (declarative/physical.md §3).

Nothing else on the host is declared here. The home-automation domain beside
the worker belongs to the host's own configuration management
(declarative/physical.md §3), and the host preparation this declaration
assumes is physical/homelab-host.md §4.

**The disk is a fact of its creation.** It is created from the Talos
`nocloud` image at the declared capacity, and no later run changes it: its
size, its source and its stylesheet are ignored, and it is protected, so it is
replaced only by the deliberate rebuild of declarative/physical.md §3,
"Rebuilding the worker". A running disk grows on the host
(physical/homelab-host.md §1). The seed carries the machine configuration a
new disk first boots with, and is replaced with the disk
(declarative/physical.md §3, "Seed").

**The pool disk is the worker's claims**, a disk of its own in a pool of its
own on `fast`. It is created empty, ignores every later change as the system
disk does, and is protected; nothing else replaces it, so a rebuild of the
worker attaches the disk it had (declarative/physical.md §3, "Pool disk").

**The libvirt session's URI is derived on every run**, and the files it names
are written into the checkout before the provider dials (`connection_uri`;
physical/homelab-host.md §6).

**What the provider cannot declare is one stylesheet layer**
(declarative/physical.md §3): the templates under `templates/`, the `xsltproc`
pin in `mise.toml`, the provider's recorded definitions — the domain's
transcript `tests/data/homelab-domain.xml` and the volume's
`PROVIDER_VOLUME_XML` in `tests/test_homelab.py` — and the cases over them. It
goes when the pinned provider's schema declares each change the stylesheets
make and its SSH transport offers only the configured identity, and the
declarations then take the provider's own attributes. A case fails when the
installed provider is not the release the transcript was recorded from.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

import pulumi
import pulumi_libvirt as libvirt

from kluster import conventions
from kluster.components.talos import TalosCluster
from kluster.lib import templates, workstation
from putils import Component, async_output, own_provider_opts, resolve, with_provider

from . import seed
from .rebuild import SourceGuard

__all__ = ('LIBVIRT_USER', 'PRIVATE_KEY', 'HomelabHost', 'connection_uri', 'consumer_directory', 'working_directory')

#: The package this module's `templates/` directory is resolved in
#: (framework/pulumi.md §6).
_TEMPLATE_PACKAGE = 'kluster.components.homelab'

#: Sizes are declared in GiB (cluster/nodes.md §4.2); libvirt sizes a domain's
#: memory in MiB, and the disk's stylesheet states its capacity in bytes.
MIB_PER_GIB = 1024
BYTES_PER_GIB = 1 << 30

#: The disks' format: raw, not qcow2 (physical/homelab-host.md §1).
DISK_FORMAT = 'raw'

#: The sector size the pool disk presents, logical and physical: the
#: alignment QEMU takes for the disk's file on a dataset with
#: `direct=disabled`, so it pads no request of the guest
#: (physical/homelab-host.md §1).
SECTOR_BYTES = 4096

#: The seed's format as libvirt reads an uploaded ISO image back: declared
#: otherwise, the seed would differ from its own read on every refresh, and
#: every field of a libvirt volume replaces the volume (declarative/physical.md
#: §3, "Seed"). The disk that attaches it is driven `raw`, the provider's driver
#: for every format but qcow2.
SEED_FORMAT = 'iso'

#: Q35, for the PCIe hostdev the domain carries (declarative/physical.md §3,
#: "Domain").
MACHINE_TYPE = 'q35'

#: The host's CPU as it is (declarative/physical.md §3, "Domain").
CPU_MODE = 'host-passthrough'

#: The host's service user the session authenticates as, in the `libvirt`
#: group and no other (physical/homelab-host.md §4).
LIBVIRT_USER = 'virt'

#: What the run's working files, the session's identity and `known_hosts` and
#: the worker's seed, are written for. It names the directory of
#: `.credentials/` they go in, which holds a directory for each stack
#: (credentials.md §4.4; `working_directory`).
CONSUMER = 'libvirt'
KEYFILE = 'identity'
KNOWN_HOSTS = 'known_hosts'

#: The libvirt driver and the object the URI names on the far side: `/system`
#: is the privileged daemon, which owns the storage pool and the domains, not a
#: per-user session instance.
LIBVIRT_ENDPOINT = 'qemu+ssh'
LIBVIRT_OBJECT = '/system'

#: The stack configuration key holding the session's client key, the one part
#: of the session configuration carries. It is read where the provider is built
#: and nowhere else (declarative/physical.md §3, "The session"); where it lands
#: on the machine running the program, and the URI that names it there, are
#: derived.
PRIVATE_KEY = 'libvirtPrivateKey'


def consumer_directory(root: Path | None = None) -> Path:
    """`.credentials/libvirt/` in this checkout, which holds a directory for each stack (`working_directory`).

    Every file under it is a working file this module writes on every run,
    not a slot a `credentials` command writes (physical/homelab-host.md §6).
    """
    return (workstation.directory() if root is None else workstation.slots(root)) / CONSUMER


def working_directory(root: Path | None = None) -> Path:
    """The stack's own directory in `consumer_directory`: `.credentials/libvirt/<project>/<stack>/`.

    Every working file is written here (credentials.md §4.4;
    physical/homelab-host.md §6, "The directory is the stack's own"). The
    names are the stack's own rather than the run's, so each path, a provider
    input in state, keeps one value wherever the stack runs. One `HomelabHost`
    per stack is assumed and not enforced: a second in the same stack would
    write over the first's `known_hosts` and delete its seed.
    """
    return consumer_directory(root) / pulumi.get_project() / pulumi.get_stack()


def connection_uri(*, host: str, private_key: str, root: Path | None = None) -> str:
    """Write the SSH transport's files into `working_directory`, and return the URI that names them.

    The files are the client identity, `0600`, and a `known_hosts` holding one
    line: `host` with `conventions.HOMELAB_HOST_KEY`, the pin written against
    the address the URI dials. The URI dials `host` as `LIBVIRT_USER`, names
    both files in the provider's spellings, `keyfile` and `knownhosts`, offers
    only that identity (`sshauth=privkey`), and never carries `no_verify`,
    which the provider honors by its mere presence (physical/homelab-host.md
    §6).

    Both paths are relative to the checkout root, since the URI is a provider
    input in state. The provider resolves them against the plugin's working
    directory, which is the checkout root while `Pulumi.yaml` declares no
    `main`: **declaring a `main` would move that anchor silently**.

    Refuses an empty `private_key`, and a path holding a `$`, which the
    provider expands before opening the file. `root` stands in for the
    checkout root.
    """
    if not private_key.strip():
        raise ValueError('the libvirt SSH identity is empty, and an unauthenticated session reaches nothing')
    checkout = workstation.repo_root() if root is None else root
    target = working_directory(root)
    if '$' in str(target):
        raise ValueError(f'{target} contains a "$", which the libvirt provider expands before opening the file')

    keyfile = workstation.write(target / KEYFILE, private_key)
    known_hosts = workstation.write(target / KNOWN_HOSTS, f'{host} {conventions.HOMELAB_HOST_KEY}')
    query = urlencode(
        {
            'keyfile': str(keyfile.relative_to(checkout)),
            'knownhosts': str(known_hosts.relative_to(checkout)),
            'sshauth': 'privkey',
        }
    )
    return f'{LIBVIRT_ENDPOINT}://{LIBVIRT_USER}@{host}{LIBVIRT_OBJECT}?{query}'


def domain_xslt(*, disk_volume: str, seed_volume: str, pool_disk_volume: str, pool_serial: str) -> str:
    """The stylesheet that turns the provider's domain into the one the worker runs.

    Each change is matched by what it changes and nothing wider.
    The system disk, matched by its volume's name, gets a driver element
    written whole rather than patched, so the result does not depend on the
    attributes the provider emits: `cache=none`, `discard=unmap`, and the
    format the volume is created in. The pool disk, matched by its volume's
    name, gets the same driver, the serial `pool_serial`, and 4096-byte
    logical and physical sectors. The seed, matched by its volume's name, is
    read-only. The display is removed. The devices gain one PCI hostdev, the
    card `conventions.HOMELAB_GPU` names, unmanaged, so libvirt takes it only
    from `vfio-pci` and refuses to start the domain otherwise. The reasons are
    declarative/physical.md §3, "What the provider cannot declare is one
    stylesheet layer", "Seed", "Pool disk" and "GPU hostdev", and
    physical/homelab-host.md §1 and §3.

    The template carries none of them, because its rendering is the domain's
    `xml.xslt` input: an edit to it, a comment included, is a change to the
    domain.
    """
    return templates.render(
        _TEMPLATE_PACKAGE,
        'templates/domain.xslt.j2',
        disk_volume=disk_volume,
        disk_format=DISK_FORMAT,
        seed_volume=seed_volume,
        pool_disk_volume=pool_disk_volume,
        pool_serial=pool_serial,
        sector_bytes=SECTOR_BYTES,
        gpu=conventions.HOMELAB_GPU.address,
    )


def disk_xslt(*, capacity: int) -> str:
    """The stylesheet that turns the provider's volume into one of the worker's disks, the system disk or the pool disk.

    It makes `volume_xslt`'s change, the mode `0600`, and states the capacity:
    `<capacity>` becomes `capacity` bytes, and an allocation of zero is added,
    so libvirt makes a sparse file of that length rather than allocating it in
    full (declarative/physical.md §3, "Volume" and "What the provider cannot
    declare is one stylesheet layer").

    It is a stylesheet of its own so that the seed's does not move: the seed's
    `xml` is not ignored, so a seed whose stylesheet moved would be replaced,
    and the domain with it. Each disk ignores its `xml`, so an edit of this
    stylesheet or of `capacity` plans nothing on a running disk.
    """
    return templates.render(_TEMPLATE_PACKAGE, 'templates/disk.xslt.j2', capacity=capacity)


def volume_xslt() -> str:
    """The stylesheet that gives a volume's file mode `0600`.

    The disk and the seed carry the worker's machine secrets, the provider
    creates every volume `0644`, and the pool's directory keeps the search bit
    QEMU needs, so the file's mode is what keeps them to root and QEMU's
    account (declarative/physical.md §3, "What the provider cannot declare is
    one stylesheet layer").

    Read verbatim: its text is the seed's `xml.xslt` input, and an edit to it,
    a comment included, replaces the seed. The disk makes the same change
    through `disk_xslt`.
    """
    return templates.load(_TEMPLATE_PACKAGE, 'templates/volume.xslt')


def seed_metadata(hostname: str) -> str:
    """The `meta-data` half of the nocloud seed: static, and derived from the node alone.

    Talos reads it at every boot (declarative/physical.md §3, "Seed"). It is
    JSON, which is YAML, so stating two facts needs no serializer.
    """
    return json.dumps({'instance-id': hostname, 'local-hostname': hostname})


def seed_source(*, user_data: pulumi.Input[str], meta_data: str, root: Path | None = None) -> pulumi.Output[str]:
    """Write the seed for `user_data` into the stack's working directory, and return its path relative to the checkout.

    The path is relative for the reason the session's are (`connection_uri`):
    the volume's `source` is a provider input in state.
    """
    checkout = workstation.repo_root() if root is None else root
    directory = working_directory(root)

    async def written() -> str:
        rendered = await resolve(user_data)
        path = seed.write(directory, user_data=rendered, meta_data=meta_data)
        return str(path.relative_to(checkout))

    return async_output(written)


class HomelabHost(Component, pulumi_type='kluster:homelab:HomelabHost'):
    """The worker VM on the homelab host, the storage pools, its system disk and pool disk, and the seed it boots from.

    The component builds its own libvirt provider and reads that provider's
    credential, `libvirtPrivateKey`, at the line that builds it and nowhere
    else (declarative/physical.md §3, "The session").

    :param host: the address the session dials, the one the overlay roster
        assigns the host.
    :param cluster: the day-0 chain, which names exactly one worker
        (`_sole_worker`); the worker's machine configuration, which the seed
        carries, comes out of it.
    :param storage_dir: the nodatacow subvolume holding the disk and the seed,
        beside Home Assistant's image.
        The pool that points at it is declared here; the subvolume is host
        preparation (physical/homelab-host.md §4).
    :param pool_disk_dir: the directory in the dataset on `fast` holding the
        pool disk alone. The pool that points at it is declared here; the
        dataset and the directory are host preparation
        (physical/homelab-host.md §4).
    :param image_path: the decompressed Talos `nocloud` image on the machine
        running the program, which the provider uploads into the pool.
    :param mac: the MAC of the worker's one interface, stated because the
        worker's addresses are derived from it (physical/homelab-host.md §2).
    :param disk_gib: the capacity the disk is created at, in GiB. The running
        disk keeps the capacity it has, and the next replacement creates it at
        this one (physical/homelab-host.md §1).
    :param pool_disk_gib: the capacity the pool disk is created at, in GiB, on
        the same terms as `disk_gib`.
    """

    def __init__(
        self,
        name: str,
        *,
        cluster: TalosCluster,
        host: str,
        storage_dir: pulumi.Input[str],
        pool_disk_dir: pulumi.Input[str],
        bridge: pulumi.Input[str],
        mac: pulumi.Input[str],
        vcpus: int,
        memory_gib: int,
        disk_gib: int,
        pool_disk_gib: int,
        image_path: pulumi.Input[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # The session this component's resources are declared through, built
        # before the component registers: a provider reaches a subtree through
        # the options the component is registered with.
        #
        # The identity is read in the clear rather than as a secret Output: it
        # is written to a file before any resource exists, so it reaches no
        # resource input and therefore no state.
        provider = libvirt.Provider(
            f'{name}-libvirt',
            uri=connection_uri(
                host=host,
                private_key=pulumi.Config().require(PRIVATE_KEY),
            ),
            opts=own_provider_opts(opts),
        )
        super().__init__(name, opts=with_provider(opts, provider))
        self.provider = provider
        node = _sole_worker(cluster)
        domain_name = f'{name}-{node}'

        # Every libvirt object here has a stated name (declarative/physical.md
        # §3, "Volume").
        self.pool = libvirt.Pool(
            f'{name}-pool',
            name=name,
            type='dir',
            target=libvirt.PoolTargetArgs(path=storage_dir),
            # The provider's delete of a `dir` pool stops it, and then fails
            # while a file is in its directory. Home Assistant's image is in
            # this one, beside the worker's disk, so a delete would leave the
            # pool stopped under both. So whatever takes the pool out of the
            # stack leaves it on the host as it is.
            opts=self.child_opts(retain_on_delete=True),
        )

        disk_volume = f'{domain_name}.{DISK_FORMAT}'
        capacity = disk_gib * BYTES_PER_GIB
        # Keeps a replacement from deleting the disk while no file is at its
        # `source` (`rebuild`).
        guard = SourceGuard()
        self.volume = libvirt.Volume(
            f'{domain_name}-disk',
            name=disk_volume,
            pool=self.pool.name,
            format=DISK_FORMAT,
            # The bytes the worker boots. No `size` beside it: the provider
            # refuses the pair, and the capacity is the stylesheet's to state.
            source=guard.source(image_path),
            xml=libvirt.VolumeXmlArgs(xslt=disk_xslt(capacity=capacity)),
            opts=self.child_opts(
                # The disk is everything the node holds: it is deleted or
                # replaced only by the deliberate rebuild of
                # declarative/physical.md §3, "Rebuilding the worker".
                protect=True,
                # Each is a fact of the volume's creation, and every field of
                # a libvirt volume replaces it: `size` is the host's once the
                # disk grows, `source` stops describing the disk once Talos
                # upgrades itself, and `xml` holds the capacity and the mode it
                # was created with. A replacement is still created from this
                # run's values of all three (declarative/physical.md §3,
                # "Volume").
                ignore_changes=['size', 'source', 'xml'],
                # The name is stated, and the provider adopts an existing
                # volume of the same name, so a create before the delete would
                # leave the pool with no disk (declarative/physical.md §3,
                # "Volume").
                delete_before_replace=True,
                # The disk is not deleted while no file is at its `source`
                # (`rebuild`); the hook's name is recorded in state.
                hooks=guard.hooks(f'{domain_name}-disk-source'),
            ),
        )

        # The machine configuration the worker first boots with
        # (declarative/physical.md §3, "Seed").
        seed_volume = f'{domain_name}-seed.{SEED_FORMAT}'
        self.seed = libvirt.Volume(
            f'{domain_name}-seed',
            name=seed_volume,
            pool=self.pool.name,
            format=SEED_FORMAT,
            source=seed_source(user_data=cluster.machine_configs[node], meta_data=seed_metadata(domain_name)),
            xml=libvirt.VolumeXmlArgs(xslt=volume_xslt()),
            opts=self.child_opts(
                # First-boot input: `ConfigurationApply` keeps the running
                # worker current, so a new rendering plans nothing here.
                ignore_changes=['source'],
                # Replaced with the disk it boots, so a new disk boots the
                # rendering current at its run.
                replace_with=[self.volume],
                # Its name is stated, for the reason the disk's is.
                delete_before_replace=True,
            ),
        )

        # The pool disk's own pool, over the directory in the dataset on
        # `fast`. Protected, since the provider's delete stops the pool under
        # the worker's claims.
        self.fast_pool = libvirt.Pool(
            f'{name}-fast-pool',
            name=f'{name}-fast',
            type='dir',
            target=libvirt.PoolTargetArgs(path=pool_disk_dir),
            opts=self.child_opts(protect=True),
        )

        # The worker's claims: created empty, a sparse file of its capacity
        # (declarative/physical.md §3, "Pool disk").
        pool_disk_volume = f'{domain_name}-pool.{DISK_FORMAT}'
        pool_capacity = pool_disk_gib * BYTES_PER_GIB
        self.pool_disk = libvirt.Volume(
            f'{domain_name}-pool-disk',
            name=pool_disk_volume,
            pool=self.fast_pool.name,
            format=DISK_FORMAT,
            # No `source` and no `size`: the stylesheet states the capacity,
            # as it does the system disk's.
            xml=libvirt.VolumeXmlArgs(xslt=disk_xslt(capacity=pool_capacity)),
            opts=self.child_opts(
                # Every claim of `local` on the worker is on it: it is
                # deleted or replaced only on purpose, which a rebuild of
                # the whole cluster needs and a rebuild of the worker does
                # not (cluster/storage.md §3.4).
                protect=True,
                # Facts of its creation, for the reasons the system disk's
                # are: `size` is the host's once the disk grows, and `xml`
                # holds the capacity and the mode it was created with.
                ignore_changes=['size', 'xml'],
                # Its name is stated, for the reason the system disk's is.
                delete_before_replace=True,
            ),
        )

        # The reason for each argument but `xml` is declarative/physical.md §3,
        # "Domain"; `xml`'s is `domain_xslt`'s.
        self.domain = libvirt.Domain(
            domain_name,
            name=domain_name,
            vcpu=vcpus,
            memory=memory_gib * MIB_PER_GIB,
            machine=MACHINE_TYPE,
            cpu=libvirt.DomainCpuArgs(mode=CPU_MODE),
            autostart=True,
            running=True,
            # The system disk first, so it is `vda`, and the seed `vdb`; the
            # pool disk third, found by its serial rather than its place.
            disks=[
                libvirt.DomainDiskArgs(volume_id=self.volume.id),
                libvirt.DomainDiskArgs(volume_id=self.seed.id),
                libvirt.DomainDiskArgs(volume_id=self.pool_disk.id),
            ],
            network_interfaces=[libvirt.DomainNetworkInterfaceArgs(bridge=bridge, mac=mac)],
            consoles=[libvirt.DomainConsoleArgs(type='pty', target_type='serial', target_port='0')],
            xml=libvirt.DomainXmlArgs(
                xslt=domain_xslt(
                    disk_volume=disk_volume,
                    seed_volume=seed_volume,
                    pool_disk_volume=pool_disk_volume,
                    pool_serial=conventions.HOMELAB_POOL_DISK_SERIAL,
                )
            ),
            opts=self.child_opts(
                # Fixed when the domain is defined, at the version `q35`
                # stands for then. A refresh reads that version by its own
                # name once a newer QEMU has moved the alias on, and no
                # update converges it (declarative/physical.md §3, "Domain").
                ignore_changes=['machine'],
                # Its name is stated, and fixed when the domain is defined.
                delete_before_replace=True,
            ),
        )

        # A warning rather than an error: a disk is grown on the host before
        # its constant is raised (physical/homelab-host.md §1), and an error
        # would stop every run in between.
        _ = async_output(_warn_when_the_disk_differs('system disk', self.volume, capacity=capacity))
        _ = async_output(_warn_when_the_disk_differs('pool disk', self.pool_disk, capacity=pool_capacity))

        self.register_outputs({})


async def _warn_when_the_disk_differs(disk: str, volume: libvirt.Volume, *, capacity: int) -> None:
    """Warn when the capacity `volume` reads back is not the one declared, naming the disk and both sizes.

    Silent while the size is unknown, which is a disk not yet created, and
    while it is absent.
    """
    # Typed as an int by the SDK, and None where nothing was read back.
    read = cast('int | None', await resolve(volume.size))
    if read is None:
        return
    # A number crosses the engine as a float, whatever the schema says.
    size = int(read)
    if size == capacity:
        return
    pulumi.log.warn(
        f'the {disk} reads back {_gib(size)} and is declared at {_gib(capacity)}: a replacement creates it '
        f'at {_gib(capacity)}, and the running disk keeps {_gib(size)} (physical/homelab-host.md §1)'
    )


def _gib(size: int) -> str:
    """A size in bytes as GiB, with the bytes beside it when they are not whole GiB."""
    whole, rest = divmod(size, BYTES_PER_GIB)
    return f'{whole} GiB' if rest == 0 else f'{size / BYTES_PER_GIB:.2f} GiB ({size} B)'


def _sole_worker(cluster: TalosCluster) -> str:
    """The one worker the cluster names, which this host runs.

    A cluster naming any other count is refused: a second worker on this host
    is a design change (cluster/nodes.md §4.3).
    """
    match cluster.worker_nodes:
        case (node,):
            return node
        case workers:
            raise ValueError(f'the homelab host runs exactly one worker VM, and the cluster names {list(workers)}')
