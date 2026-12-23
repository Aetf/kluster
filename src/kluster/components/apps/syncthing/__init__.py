"""syncthing on the NAS, and the WebDAV server beside it (rfc-008 §5.3).

One syncthing instance, the NAS's, with its folders on the host's export and
its device identity in its configuration. It runs at the home site, which
alone reaches the export (`nas_claim`): its pod states the NAS claim's
constraints, and its claim's movers run beside the claim (`claim`). It is
reached two ways: its interface by name, through the Gateways, and its peer
port raw, at the balancer for a roaming device and at the LAN VIP for one at
home. Both are rows of the exposure the component receives, and `expose`
declares them.

**The configuration is the instance's, and the component owns the parts it
renders.** The instance's `config.xml` lives in its home beside its key, its
certificate and its index, which is where its device identity is, and the home
is a directory of its claim, so the identity moves when the claim's contents
do. Before the instance starts, an init container merges the configuration the
component renders (`templates/config.xml.j2`) into it
(`shell/config-merge.sh`): each top-level part the rendered file holds
replaces the instance's whole, and the devices and folders, which it does not
hold, stay as the instance keeps them, which is where the interface edits
them. A folder's attribute filter there holds the
rendered defaults' entries or none: the pinned syncthing saves a folder whose
entries differ with another folder's, and the defaults with them (the comment
on the filter in `templates/config.xml.j2`, operations.md §2.6). A device on
`retired_devices` leaves the device list and every folder's list on each start.
A device the instance marks as an introducer adds a retired device back on its
next connection if it still lists it, and the entry then stays until the pod
next starts. An instance with no configuration yet takes the rendered one as
its initial state, and the merge creates its home, closed to group and other,
where the claim holds none yet. The merge records the file it installs beside
the configuration, and a configuration file identical, byte for byte, to that
record or to the rendered file is still the initial state, which syncthing has
not rewritten: a pod that starts again on it takes the rendered one again,
whatever was rendered when it was installed. Any
other configuration file that holds no device is refused, and the pod does not
start: every configuration syncthing writes holds the instance's own, and yq
reads a file cut short or emptied as nothing, which a merge would replace with
no device and no folder.

**The interface's API key goes with the replaced part.** The instance's
`<gui>` is the rendered one, which names no key. syncthing makes one up for a
configuration it loads without one, and writes it into the file when it next
saves the configuration; the merge drops it there at the next pod's start, so
a key lasts no longer than the pod. Nothing in the installation calls the REST
API with one, and it opens no more than a session of the interface does, which
a browser behind the gate holds. Beside those two callers the REST API answers
the unauthenticated health check, and refuses every other.

**What the rendered options say, and from where.** syncthing listens for peers
on the peer row's port, on TCP where the row carries TCP and on QUIC where it
carries UDP, and adds an address of the same transports at each name the row is
dialed at, in the primary zone. Such an address never binds, which syncthing
logs each minute, and it is announced all the same: the one address of the
instance the discovery server sees is its pod's, which no device reaches, so this
is how a device with `dynamic` learns the name (rfc-008 §4.1). That leans on syncthing
announcing a listener it never bound, which its source does, its documentation
does not state, and upstream calls inadvertent
([syncthing#8445](https://github.com/syncthing/syncthing/issues/8445)): the
named addresses, the last part of `_listen_addresses`, are a workaround for
syncthing having no option that states an address to announce, and they go
once the pinned syncthing takes one, which the component then renders. A bump
of either pin reads the announcement, since no test reads what syncthing
announces (operations.md §2.6). The instance announces to the discovery
server at its raw port, by the name it is dialed at
([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
Its node answers that name, at the balancer's address or the LAN VIP alike, and
hands the connection to the server's pod, so the instance arrives there as
itself, which the server admits by an allow of its own, and the server
records that pod's address beside the names.
Local discovery is off, since a pod's broadcast reaches no device's segment.
The default folder path is the export's mount, so a folder accepted in the
interface lands on the NAS.

**The instance drops its index IDs at every start**
(`--debug-reset-delta-idxs`), so each device exchanges whole indexes with it,
folder by folder, as the device next connects. A device remembers how far it
has read this instance's index of a folder, by the index's ID and a sequence
number, and is sent only what comes after. An index older than that record, as
a claim restored from its night's copy holds, still has its ID, and once its
sequence has passed the record the device is never sent the entries in between.
With the ID dropped, no device's record continues, whatever index the start
found. It is at every start because nothing the instance reads tells such an
index from any other: the record is the device's. The exchange reads and hashes
no file on the NAS and writes none. A start logs `Reinitializing delta index
IDs` once, and then, for each folder, `Peer has mismatching index ID for us`, a
warning, and `Peer has a new index ID` as a device connects. So these lines
follow every start, and say nothing of the claim. A start ends, logging
`Failed to drop index IDs`, where the main database lists a folder that has no
database of its own; a start without the flag passes over that folder, then
makes its database, or removes it where the configuration no longer holds it,
so one such start clears it. The flag is one of syncthing's debug options,
which it may rename or drop at any release: a bump of syncthing's pin reads
`DebugResetDeltaIdxs` in `cmd/syncthing/main.go`, and what uses it in
`lib/syncthing/syncthing.go`, at the new tag.

**The interface is served plain to the Gateway**, which terminates TLS for the
name and holds the gate. The container's `--gui-address` states the bind and
its scheme; it outranks both the image's environment, which sets an address of
its own, and the configuration's `<gui>`, which the rendered file states for an
instance started without the flag. Nothing else reaches the pod's interface port, since
the namespace's default-deny admits what the Gateways forward and the
namespace's own pods. A peer is admitted on the peer port alone, by the allow
`expose` declares for the raw row. The application base denies the pod private
space outside the cluster, so a device at home reaches the instance and the
instance does not reach the device's home address, and one connection either
way is all a pair of devices needs.

**A pod writes to the NAS as the export's anonymous user** (`nas_claim`), so a
path the instance syncs is that user's. The instance and its init container run
as `USER` below, which owns what they write in the claim and which the claim's
movers run as. The pod states it as its `fsGroup` too, the group the claim's
root opens to.

**The home is a directory inside the claim, never the claim's root**
(declarative/workloads.md §2). syncthing holds its home at `0700`, and sets
that mode again at each start where it finds another. A claim's root is root's,
open to the pod's group (cluster/storage.md §2), so at the root that correction
is refused, and logged, at every start. Inside the claim, the home is a
directory `USER` owns at `0700`, and syncthing finds nothing to correct. The
claim is mounted where the image declares its volume, and the home is the
directory under it that the image's environment names.

The images are syncthing as this repository builds it from the upstream
release (`docker/syncthing.Containerfile`), pinned as
`versions:image-syncthing`, and `mikefarah/yq`, pinned as
`versions:image-syncthing-config`, which runs the merge. Neither image config
names a numeric user, so the pod states one, as the namespace's `restricted`
level requires. syncthing's entrypoint, upstream's, drops to its own user only
when it starts as root, and run as any other user it runs the binary as that
user.

The WebDAV server is `kluster.components.apps.syncthing.webdav`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, Fronts, declared_constraints, expose
from kluster.components.apps.exposure import dialed_names
from kluster.components.apps.storage import (
    Claim,
    NasClaim,
    backed,
    claim,
    nas_claim,
)
from kluster.conventions.routes import Exposure, Port
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Estimate,
    Measured,
    Memory,
    NodeClass,
    Resources,
    Start,
    application_namespace,
    immutable_config_map,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CONFIG_FILE',
    'FOLDER_ROOT',
    'GUI_PORT',
    'HOME',
    'LABELS',
    'NAME',
    'RENDERED_MOUNT',
    'STATE_MOUNT',
    'SYNC',
    'USER',
    'Syncthing',
)

#: The application's name: its namespace, its Deployment and its interface's
#: Service. The namespace is a backed one of `conventions.backup`, whose writer
#: key is sealed under this name.
NAME = 'syncthing'

#: The labels its pods carry, which its interface's Service and its peer port's
#: Services select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the interface listens on, which the container's `--gui-address`
#: binds.
GUI_PORT = 8384

#: The user and group the instance and its merge run as: the image's `PUID`
#: and `PGID`, which own every file the instance wrote in its home, and the
#: user the yq image creates.
USER = 1000

#: Where the instance's claim is mounted: the image's `VOLUME`.
STATE_MOUNT = '/var/syncthing'

#: The instance's home, the directory the image's `STHOMEDIR` names under its
#: volume: its configuration, key, certificate and index.
HOME = f'{STATE_MOUNT}/config'

#: The path under the export that holds every folder the instance syncs, the
#: WebDAV server's among them.
SYNC = 'Sync'

#: Where the export's `SYNC` is mounted, which is the root every folder's path is
#: under. A folder's path is held in the instance's configuration, so this is
#: where the instance's folders already are, and moving it moves none of them.
FOLDER_ROOT = '/hostsync'

#: Where the rendered configuration and the merge script are mounted, read by
#: the merge alone.
RENDERED_MOUNT = '/rendered'

#: The instance's configuration file, which the merge writes and syncthing reads.
CONFIG_FILE = f'{HOME}/config.xml'

#: The claim of the home, in GiB, which its node's pool reserves whole. It
#: holds under 250 MiB, nearly all of it the index: a SQLite database for the
#: instance and one for each folder, each with its write-ahead log beside it.
#: The rest is the configuration, with the copies syncthing keeps of it for a
#: month when a release changes its form, the certificates and keys of the
#: device and of the interface, and what a crash or a support bundle leaves
#: there, which it deletes by age. The index grows with the number of files in
#: the folders and with their size, those deleted in the last fifteen months
#: among them. A release that changes a database's form copies a table beside
#: the old one and then runs `VACUUM`, which together take about two and a half
#: more copies of that database while they run, one database at a time. So the
#: claim holds the index and that much of its largest database, with room for
#: both to grow. On a claim without that room, such a release does not start.
_STATE_SIZE = 1

#: The relays syncthing's own pool serves, which a device that reaches the
#: instance no other way connects through.
_RELAYS = 'dynamic+https://relays.syncthing.net/endpoint'

#: A device ID as syncthing writes it in its configuration: fifty-six base32
#: characters, the hash's fifty-two with a check character after each
#: thirteen, in eight dash-separated groups of seven.
_DEVICE_ID = re.compile(r'[A-Z2-7]{7}(?:-[A-Z2-7]{7}){7}')

#: The alphabet of a device ID, in the order its check character counts by.
_BASE32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'

#: How many of the hash's characters each check character follows.
_CHECKED = 13

#: The files the merge reads, beside this module.
_TEMPLATE = 'templates/config.xml.j2'
_MERGE = 'config-merge.sh'
_MERGE_SOURCE = f'shell/{_MERGE}'


def _schemes(transports: conventions.Transports) -> tuple[str, ...]:
    """syncthing's listener schemes for a row's transports: TCP's own, and QUIC over UDP."""
    return tuple(scheme for scheme, protocol in (('tcp', 'tcp'), ('quic', 'udp')) if protocol in transports.protocols)


def _listen_addresses(peer: Port) -> tuple[str, ...]:
    """Every address the instance listens at and announces: the peer port's own, the relays, and each name it is dialed at."""
    schemes = _schemes(peer.transports)
    names = dialed_names(peer)
    return (
        *(f'{scheme}://:{peer.port}' for scheme in schemes),
        _RELAYS,
        *(f'{scheme}://{name}:{peer.port}' for name in names for scheme in schemes),
    )


def _announce_server(discovery: Port) -> str:
    """The discovery server's address: HTTPS at the first name its raw port is dialed at, on that port.

    The server's certificate is for every name `dialed_names` gives, so the one
    announced to is among them.
    """
    names = dialed_names(discovery)
    if not names:
        raise ValueError(
            f'the discovery port {discovery.name!r} names no host a device dials it at, and an instance announces to one'
        )
    return f'https://{names[0]}:{discovery.port}'


def _peer(exposure: Exposure) -> Port:
    if len(exposure.ports) != 1:
        raise ValueError(
            f'syncthing listens for peers on one port, and its exposure holds {len(exposure.ports)} raw ports'
        )
    return exposure.ports[0]


def _check_character(chunk: str) -> str:
    """The check character syncthing appends to `chunk`: Luhn's mod 32 over the base32 alphabet (`lib/protocol/luhn.go`)."""
    total = 0
    for position, character in enumerate(chunk):
        # The factor alternates 1, 2, 1, … from the chunk's first character.
        addend = (1 + position % 2) * _BASE32.index(character)
        total += addend // len(_BASE32) + addend % len(_BASE32)
    return _BASE32[-total % len(_BASE32)]


def _is_device_id(device: str) -> bool:
    """Whether `device` is a device ID as syncthing writes one, its check characters included."""
    if _DEVICE_ID.fullmatch(device) is None:
        return False
    characters = device.replace('-', '')
    step = _CHECKED + 1
    return all(
        _check_character(characters[start : start + _CHECKED]) == characters[start + _CHECKED]
        for start in range(0, len(characters), step)
    )


def _retired(devices: Sequence[str]) -> tuple[str, ...]:
    """The device IDs the instance drops, each refused unless it is one, so a mistyped ID is not a device kept."""
    for device in devices:
        if not _is_device_id(device):
            raise ValueError(
                f'{device!r} is not a device ID as syncthing writes one: eight dash-separated groups, '
                'with its check characters'
            )
    return tuple(devices)


#: The Go runtime's soft memory limit. The heap idles at tens of MiB, and
#: this leaves a full index exchange room before the collector works harder:
#: that exchange, held to too little memory and CPU, starves the health
#: endpoint until the liveness probe kills the pod.
_GOMEMLIMIT = '256MiB'

#: Where and over what the readings the bases below state, and quote, were
#: taken.
_READ_IN = "this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`"
_READ_OVER = '2026-12-06 08:17Z to 2026-12-09 08:17Z'

#: What the instance asks for and is held to. These figures, `_GOMEMLIMIT`
#: with them, hold for an image whose SQLite allocates from an allocator that
#: returns memory: the build `versions:image-syncthing` names, linked with
#: musl's `malloc` (`docker/syncthing.Containerfile`). Upstream's image links
#: SQLite with Zig's libc `malloc`, which never unmaps a small slab
#: (syncthing#10913), so on it the memory outside the Go heap grows with
#: SQLite's work and no limit holds it.
#:
#: On the pinned image, the memory outside the Go heap is SQLite's page caches: a
#: main database and one per folder, each with up to six idle connections at
#: SQLite's default 2000 KiB, about 12 MiB a folder. The limit has room for the Go
#: heap at `_GOMEMLIMIT`, those caches and the runtime, about 400 to 450 MiB
#: at worst, and keeps the rest for the index's own pages, so they are not
#: refaulted from disk. The request is what the instance runs at once its
#: index is settled: the working set's p99 of the pod that ran the soak's last
#: 49.5 hours, 69.0 MiB rounded up, at a 59.9 MiB median. The limit covers the
#: first pod after the cut, which ran at a 187 MiB median over 12.6 hours, and
#: the soak's 313.2 MiB peak. The CPU limit is the burst of each restart's
#: exchange of whole indexes, and the runtime sizes `GOMAXPROCS` from it.
_RESOURCES = Resources(
    Memory(request=72, limit=768),
    Cpu(request=100, limit=1000),
    Measured(
        working_set=313.2,
        memory_limit=768,
        cpu=0.380,
        cpu_limit=1000,
        throttled=0.54,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window=_READ_OVER,
        source=_READ_IN,
        start=Start.bounded(
            binary=28.3,
            heap=52.1,
            cpu_limit=1000,
            seconds=1,
            nodes=(NodeClass.WORKER,),
            window=420,
            source='the start on the worker at 2026-12-13 10:49Z',
        ),
    ),
)


class Syncthing(Component, pulumi_type='kluster:apps:Syncthing'):
    """The NAS's syncthing instance: its namespace, its claims, its configuration, its Deployment, and its exposure.

    `exposure` is its row of the census, its interface's route and its one peer
    port; `discovery` is the discovery server's raw port, which the instance
    announces to; `retired_devices` the device IDs the instance drops. `image`
    and `config_image` are the pins of syncthing and of the merge, `writer_key`
    the namespace's sealed writer key as the program read it, and `fronts` what
    the program read for `expose`. The providers arrive in `opts`: the
    Kubernetes provider for the cluster's objects and the Cloudflare one for
    its records.
    """

    namespace: ApplicationNamespace
    state: Claim
    sync: NasClaim
    config: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        discovery: Port,
        retired_devices: Sequence[str],
        image: ImagePin,
        config_image: ImagePin,
        writer_key: Ciphertext,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        peer = _peer(exposure)
        retired = _retired(retired_devices)
        rendered = templates.render(
            __name__,
            _TEMPLATE,
            gui_port=GUI_PORT,
            listen_addresses=_listen_addresses(peer),
            announce_server=_announce_server(discovery),
            folder_root=FOLDER_ROOT,
        )
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the
        # claims take the plain name, and wait for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.sync = nas_claim(f'{name}-sync', 'sync', SYNC, namespace=NAME, read_only=False, opts=in_namespace)
        self.state = claim(
            f'{name}-state',
            'state',
            _STATE_SIZE,
            backed(conventions.STANDARD, writer_key),
            namespace=NAME,
            uid=USER,
            constraints=self.constraints & self.sync.constraints,
            generation=1,
            opts=in_namespace,
        )
        # The merge writes it into the server's configuration at the pod's start.
        self.config = immutable_config_map(
            f'{name}-config',
            namespace=namespace,
            data={'config.xml': rendered, _MERGE: templates.load(__name__, _MERGE_SOURCE)},
            opts=self.child_opts(),
        )

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # The index is one process's: a second pod beside the first
                # would find its database locked.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(peer, retired, image=image, config_image=config_image),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='gui', port=GUI_PORT, target_port='gui', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=GUI_PORT),
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(
        self, peer: Port, retired: tuple[str, ...], *, image: ImagePin, config_image: ImagePin
    ) -> k8s.core.v1.PodTemplateSpecArgs:
        state = k8s.core.v1.VolumeMountArgs(name='state', mount_path=STATE_MOUNT)
        health = k8s.core.v1.HTTPGetActionArgs(path='/rest/noauth/health', port='gui')
        return self.state.pod(
            volume='state',
            labels=LABELS,
            # It speaks to its peers and its interface's clients alone, and
            # never to Kubernetes.
            automount_service_account_token=False,
            init_containers=[
                k8s.core.v1.ContainerArgs(
                    name='config',
                    image=str(config_image),
                    command=['/bin/sh', f'{RENDERED_MOUNT}/{_MERGE}', CONFIG_FILE, f'{RENDERED_MOUNT}/config.xml'],
                    env=[k8s.core.v1.EnvVarArgs(name='RETIRED_DEVICES', value=' '.join(retired))],
                    resources=Resources(
                        Memory(request=16, limit=64),
                        Cpu(request=10, limit=100),
                        Estimate(
                            'yq merging one configuration file. A run is shorter than a scrape, and no scrape over '
                            f'{_READ_OVER} caught one, as none caught the legacy init container. Over that window '
                            'its runs ended `Completed`, and one `Error`, none killed for memory'
                        ),
                    ).requirements(),
                    security_context=restricted_container(read_only=False),
                    volume_mounts=[
                        state,
                        k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=RENDERED_MOUNT, read_only=True),
                    ],
                )
            ],
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    args=[
                        '--no-browser',
                        '--no-restart',
                        '--no-upgrade',
                        '--log-level=INFO',
                        f'--home={HOME}',
                        f'--gui-address=http://:{GUI_PORT}',
                        # A start from a restored index must continue no index
                        # ID a device holds a record under.
                        '--debug-reset-delta-idxs',
                    ],
                    ports=[
                        k8s.core.v1.ContainerPortArgs(name='gui', container_port=GUI_PORT, protocol='TCP'),
                        *(
                            k8s.core.v1.ContainerPortArgs(
                                name=f'peer-{protocol}', container_port=peer.port, protocol=protocol.upper()
                            )
                            for protocol in peer.transports.protocols
                        ),
                    ],
                    readiness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=10),
                    # The interface answers once the index is open, which takes
                    # minutes on a large one.
                    liveness_probe=k8s.core.v1.ProbeArgs(
                        http_get=health, initial_delay_seconds=300, period_seconds=60, timeout_seconds=10
                    ),
                    env=[k8s.core.v1.EnvVarArgs(name='GOMEMLIMIT', value=_GOMEMLIMIT)],
                    resources=_RESOURCES.requirements(),
                    security_context=restricted_container(read_only=False),
                    volume_mounts=[state, k8s.core.v1.VolumeMountArgs(name='sync', mount_path=FOLDER_ROOT)],
                )
            ],
            volumes=[
                self.state,
                k8s.core.v1.VolumeArgs(
                    name='sync',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.sync.claim.metadata.name
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='rendered',
                    config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.config.metadata.name),
                ),
            ],
        )
