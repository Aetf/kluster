"""Jellyfin, the media server, at the home site (rfc-008 §5.6).

One server, in a namespace of its own, reached two ways: its interface by name
through the Gateways, on `internet` behind the proxy and on `media` for a
television on either home VLAN, and its discovery on the raw port a client
broadcasts to, heard on the home segments by a relay on the host that sends
each broadcast to the media VIP. Both are rows of the exposure the component
receives, and `expose` declares them. It signs a browser in through the portal
with the client its census row is (`conventions.sso`), and the address it is
reached at is the client's (`Client.served`), which its route row serves. The
server finishes a sign-in itself, calling the portal's issuer by its public
name from its single sign-on plugin, whose settings are in its data directory,
so its pod carries the issuer's alias
(`kluster.components.apps.issuer_aliases`).

**It runs at the home site**: the library and the server's previews are on the
NAS, which the home site alone reaches (`NasClaim.constraints`). The GPU it
transcodes on keeps it to the node offering it
(`kluster.components.apps.GPU_HOLD`), and its data claim binds there. Its
rollout is `Recreate`: the server's database is SQLite, one process's.

**What it keeps, and where** (rfc-008 §4.2):

-   its database, settings, plugins and logs, in its data directory, a claim
    backed up under `STANDARD`;
-   its metadata and its scrub previews, which run to gigabytes and are
    derived again from the library and the metadata providers, under
    `NAS_DERIVED` on the NAS, each mounted at the path the server keeps it
    at under its data directory: the metadata at the default the server
    takes while its settings name no other, the previews at the one it
    always takes;
-   the library, `LIBRARY` on the export, writable so the server can delete
    media;
-   its cache, transcodes among them, in a volume of `local` made with the
    pod and deleted with it (a generic ephemeral volume), since a new pod
    loses nothing it needs. Its size is its own, so a transcode that
    outgrows it fills that volume and nothing else on the node.

**What a full cache costs is the playbacks that transcode.** A transcode whose
volume is full ends: the player stops at the last segment that was written,
and the server logs `FFmpeg exited with code 228`. No other title can be
transcoded meanwhile. Stopping the playback deletes its segments, and the room
is back. What a player leaves that vanishes without a stop, the server deletes
by a task, at each start and every 24 hours, once it is a day old
(`DeleteTranscodeFileTask`), and the container's next start deletes whatever
its age. A person makes the room sooner, by deleting the pod (operations.md
§12.4): no probe does, since the server goes on answering them.

**A start deletes the transcodes that the last container left, ahead of the
server** (`_START`), which would otherwise not start beside a full cache. The
rest of the cache, the images among it, stays.

The data, cache and configuration directories are stated in the container's
environment, which outranks the image's, so the mounts and the server agree
by construction.

**Init containers prepare the claim before the server starts.** One creates
`DATA_PATH` as the pod's user. A mount inside the claim, the previews', needs
it as its parent, and the runtime creates a missing parent as root, where the
server, which writes its marker there before it opens its database, could not
write.

**The network configuration is the server's, and the component owns the
settings the pod's wiring decides.** The server's `network.xml` is in its
claim beside its database and comes over with it, holding what the
dashboard's networking page set there. Before the server starts, an init
container merges `templates/network.xml.j2`, rendered, into it
(`shell/network-merge.sh`): each element the rendered file holds replaces the
server's of that name, and every other element stays as the file holds it,
one the server no longer reads among them. So a setting the component does
not own lasts, and one it owns returns to the rendered value on the next
start. A server with no network configuration yet takes the rendered one as
its initial state. A file the merge cannot read in the shape the server writes is
refused, and the pod does not start: an emptied file, or one cut short, holds
less than the server kept, and a merge over it would write that back whole.
The merge is shell and awk, the tools the server's image carries, which has
no Python.

The component owns a setting when the pod's own wiring decides its value --
the Service's port, the probes, the Gateways in front of it, the exposure's
rows -- so a value carried over from the host the file came from would break
the pod. Every other setting, which clients the server serves and which
address it publishes, is the dashboard's. What it owns today, and why:

-   no base path, since the route, the probes and the single sign-on client's
    redirect addresses are at the root of the name;
-   plain HTTP on `HTTP_PORT`, which the Service forwards to, and no HTTPS:
    the Gateway terminates TLS for the name. With HTTPS off the server
    serves no certificate and redirects nothing to HTTPS, which it does only
    while it serves HTTPS, so the certificate's path and password, and the
    setting that asks for the redirect, stay as the file holds them;
-   every IPv4 address of the pod bound, with no bind address named and IPv4
    on: the Service and the probes reach the pod on IPv4, and a bind address
    the file names is one of the host the file came from, which the pod does
    not have;
-   the cluster's pod ranges as the known proxies. The Gateways' Envoy
    reaches the pod from an address in them, and the server reads a
    request's client from `X-Forwarded-For` only when the connection comes
    from a known proxy. Without them every client is the Gateway's address,
    which is private, and a private address is on the server's local
    network unless the file's local subnets leave it out, so a client from
    the internet could pass as a home one. The IPv6 range takes effect only
    where the server's IPv6 is turned on;
-   discovery answered and remote access allowed, which the exposure's
    discovery row and its internet side need;
-   no remote address filter, so the server answers every client outside its
    local network, which the internet side needs. Behind the Gateway the
    server judges a request by the address nearest the end of
    `X-Forwarded-For` that is no known proxy: Cloudflare's edge's, for a
    request through the proxied internet route, or a client's. On the path
    the file was written for, every client reached the server behind an
    address of the old cluster's own, which is what the filter it holds
    names, so a filter carried over would refuse every client from the
    internet. Whether the filter is an allowlist or a blocklist stays as the
    file holds it, since the server reads that only beside a filter.

**Discovery replies with the one name.** `JELLYFIN_PublishedServerUrl` is the
client's served address, which the server hands a client in reply to its
broadcast whatever address the broadcast came from, so a client dials the name
on 443 and reaches the server through the Gateway on its segment. The server
prefers it to any address its network configuration publishes by subnet, so
those stay as the file holds them. The server listens for discovery on
`DISCOVERY_PORT` on every IPv4 address of the pod; the port is fixed in the
server's code, so an exposure whose discovery row states another is refused.

**The server transcodes on the A380**, through the namespace's request of
the GPU (`kluster.components.gpu.gpu_request`), which the device plugin
serves from the GPU bound to the worker. The render node reaches the
container with the ownership and mode it has on the node, where udev gives
every render node mode 0666 (systemd's `50-udev-default.rules`), so the
pod's user opens it.

**Its live TV comes from a pod of its own beside it** (`iptv`), in the same
namespace, which the server reads a channel list and a guide from.

The image is `jellyfin/jellyfin`, pinned as `versions:image-jellyfin`, and
the init containers run the same image. Its image config names no user, so
the pod states one, as the namespace's `restricted` level requires.
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, declared_constraints, expose, issuer_aliases
from kluster.components.apps.jellyfin import iptv as iptv_app
from kluster.components.apps.jellyfin.iptv import Iptv
from kluster.components.apps.pod import pod
from kluster.components.apps.storage import (
    Claim,
    NasClaim,
    backed,
    claim,
    nas_claim,
)
from kluster.components.cilium import InternetPoolMembers
from kluster.components.gpu import GpuRequest, gpu_request
from kluster.conventions.routes import Exposure, Port
from kluster.conventions.sso import Client, Issuer
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Estimate,
    Legacy,
    LegacyNode,
    Memory,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CACHE_DIR',
    'CONFIG_DIR',
    'DATA_DIR',
    'DATA_PATH',
    'DISCOVERY_PORT',
    'HTTP_PORT',
    'LABELS',
    'LIBRARY',
    'MEDIA',
    'METADATA',
    'NAME',
    'NAS_DERIVED',
    'NETWORK_CONFIG',
    'RENDERED_MOUNT',
    'TRICKPLAY',
    'USER',
    'Jellyfin',
)

#: The application's name: its namespace, its Deployment and its interface's
#: Service. The namespace is a backed one of `conventions.backup`, whose writer
#: key is sealed under this name.
NAME = 'jellyfin'

#: The labels its pods carry, which its interface's Service and its discovery
#: port's Services select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The user and group the server and its init containers run as, which own
#: everything the server writes in its claim and which the claim's movers run
#: as. The image names none.
USER = 1000

#: The port the server serves HTTP on, which the rendered network
#: configuration states and the Service forwards to. It is the server's
#: default (`NetworkConfiguration.DefaultHttpPort`), which leaving the HTTPS
#: port to the file relies on: where the two collide the server resets both
#: to their defaults (`ApplicationHost.Init`), which lands back on this one.
HTTP_PORT = 8096

#: The port the server listens for discovery on, fixed in its code
#: (`AutoDiscoveryHost.PortNumber`).
DISCOVERY_PORT = 7359

#: The server's data directory, where its claim is mounted: its database,
#: plugins, logs and, under `CONFIG_DIR`, its settings.
DATA_DIR = '/config'

#: The directory the server reads its settings from, `network.xml` among them.
CONFIG_DIR = f'{DATA_DIR}/config'

#: The server's network configuration, which an init container merges the
#: rendered one into.
NETWORK_CONFIG = f'{CONFIG_DIR}/network.xml'

#: The server's cache directory, transcodes among them, a volume that lives as
#: long as its pod.
CACHE_DIR = '/cache'

#: Where the server keeps its transcodes while its encoding settings name no
#: other path: `transcodes` under its cache directory
#: (`EncodingConfigurationExtensions.GetTranscodePath`).
_TRANSCODES = f'{CACHE_DIR}/transcodes'

#: The command of the server's container: it deletes the transcodes that an
#: earlier container of the pod left, and becomes the image's entrypoint.
#:
#: **The deletion is a workaround for a defect of the server's**
#: (style/README.md, "A workaround for an upstream defect is a layer of its
#: own"). The server starts only with 2 GiB free in its cache
#: (`StorageHelper.TestCommonPathsForStorageCapacity`), and makes a marker file
#: among its transcodes, both before it deletes an old one. So beside a full
#: cache it would fail each start for as long as its pod stands.
#:
#: What it reaches is the cache's volume at the most, which the pod gives up
#: with itself: the path is a literal, on no other mount, and has no slash or
#: glob at its end, so a link in its place is removed and not followed. Where
#: the server's encoding settings name another path, nothing is deleted there,
#: and the server does not start beside a cache that is full. A deletion that
#: fails does not keep the server from being started.
#:
#: It is a step of the workload's own start, taken at every one and on no
#: signature, and so no repair of the kind that declarative/workloads.md §1
#: bounds.
#:
#: The layer is this constant, `_TRANSCODES` and the `command` of the server's
#: container. It goes with the release that deletes the old transcodes before
#: it needs room, for the check or for the marker:
#: `test_the_server_alone_does_not_start_beside_a_full_cache` turns red on a
#: release that starts there.
_START = f'rm -rf {_TRANSCODES}; exec /jellyfin/jellyfin'

#: Where the server keeps its metadata while its settings name no other path:
#: `metadata` under its data directory (`ServerApplicationPaths`).
METADATA = f'{DATA_DIR}/metadata'

#: The directory the server keeps its database in, `data` under its data
#: directory (`BaseApplicationPaths.DataPath`), which it writes its marker into
#: before it opens anything.
DATA_PATH = f'{DATA_DIR}/data'

#: Where the server keeps its scrub previews, which it calls trickplay images:
#: `trickplay` under `DATA_PATH` (`BaseApplicationPaths.TrickplayPath`).
TRICKPLAY = f'{DATA_PATH}/trickplay'

#: The path under the export that holds the library, where its files already
#: are: moving it moves the library on the host.
LIBRARY = 'Media'

#: Where the library is mounted: the path the server's database records each
#: item at, so the library is found where it was.
MEDIA = '/media'

#: The path under the export that holds what the server derives from the
#: library and the metadata providers, its metadata and its scrub previews,
#: each in a directory of its own.
NAS_DERIVED = 'Jellyfin'

#: Where the rendered network configuration and the merge are mounted, read
#: by the init container alone.
RENDERED_MOUNT = '/rendered'

#: The claim of the server's data directory, in GiB: its database, settings,
#: plugins and logs, about half a GiB with its metadata and previews on the
#: NAS, and the backups the server writes there itself.
_DATA_SIZE = 4

#: The size of the cache's volume, in GiB, set by one full-length transcode:
#: three hours at 15 Mbit/s, which is 18.9 GiB. A playback holds the segments of
#: its transcode until it stops unless the server's encoding settings delete
#: them as it goes. The title stays under the share of a claim at which
#: `ClaimFilling` fires (`monitoring.rules.CLAIM_FILLING_SHARE`), so that the
#: alert means a second title or something left behind. The volume counts at
#: this size in its node's pool, as a claim does (cluster/storage.md §2).
_CACHE_SIZE = 24

#: What the server asks for and is held to on the worker, beside the GPU: an
#: estimate until its wave's soak reads it there (cluster/migration.md §0 rule
#: 7), which cites the legacy server for the shape of its need. The requests
#: are what that server ran at: its mean working set of 667 MiB, rounded up to
#: 8 MiB, which stands in for the anonymous memory cluster/nodes.md §4.4 sizes
#: a request by, the readings holding no mean of it, and errs high; and the
#: 99th percentile of its five-minute CPU rate, 0.081 cores, rounded up to 5m.
#: Its memory peaks at five times its mean, most of it the server's own rather
#: than page cache, 509 MiB short of the legacy limit of 4 GiB, so the memory
#: limit stands well above that one, where it stops a leak or a library scan
#: that grows without end, and not a day as busy as the legacy server's
#: busiest. The GPU does the transcode, and the CPU rate peaks at 1.34 cores;
#: the CPU limit is three times that, a quarter of the worker's cores, and
#: stops a transcode the GPU does not take from spreading over the whole
#: worker.
_RESOURCES = Resources(
    Memory(request=672, limit=6144),
    Cpu(request=85, limit=4000),
    Legacy(
        declared='`media/jellyfin-04vx5ttt`, `jellyfin`: requests cpu 200m, memory 512Mi; limits cpu 4, memory 4Gi',
        working_set=3587.0,
        cpu=1.34,
        throttled=0.0,
        kills=0,
        node=LegacyNode.HOMELAB,
        window='the 57 days to 2026-12-19, the retention of its store; the throttled share over the last 30 of them',
        source="the legacy cluster's Prometheus, `mon/prometheus-prometheus`",
    ),
)

#: What each init container asks for and is held to. Both end before the server
#: starts, and each asks for less than the server, so they add nothing to what
#: the pod reserves. The limits stop a merge that loops over a file it cannot
#: read from growing, or spinning, on the worker.
_INIT_RESOURCES = Resources(
    Memory(request=16, limit=64),
    Cpu(request=10, limit=100),
    Estimate(
        'no reading covers either: each is one short `install`, or one `awk` over a file of a few dozen lines, and '
        'ends sooner than the two 30-second scrapes a rate needs (cluster/nodes.md §4.4)'
    ),
)

#: Where custom fonts for subtitles are read from, which the image's fontconfig
#: includes, and the directory of the claim they are kept in.
_FONTS = '/usr/local/share/fonts/custom'
_FONTS_DIR = 'fonts'

#: The rendered network configuration's template and the merge, beside this
#: module, and their keys in the ConfigMap.
_TEMPLATE = 'templates/network.xml.j2'
_RENDERED = 'network.xml'
_MERGE = 'network-merge.sh'
_MERGE_SOURCE = f'shell/{_MERGE}'


def _discovery(exposure: Exposure) -> Port:
    """The exposure's one raw port, the discovery the server listens for, refused unless it is on the server's fixed port."""
    if len(exposure.ports) != 1:
        raise ValueError(
            f'jellyfin listens for discovery on one raw port, and its exposure holds {len(exposure.ports)}'
        )
    (row,) = exposure.ports
    if row.port != DISCOVERY_PORT or row.transports is not conventions.Transports.UDP:
        raise ValueError(
            f'the port {row.name!r} is {row.port} on {row.transports.protocols}, and jellyfin listens for discovery '
            f'on {DISCOVERY_PORT} on UDP alone'
        )
    return row


class Jellyfin(Component, pulumi_type='kluster:apps:Jellyfin'):
    """The media server: its namespace, its claims, its network configuration, its Deployment, its exposure, and the source of its live TV.

    `exposure` is its row of the census, its interface's route and its
    discovery port; `client` its row of the single sign-on census, and `issuer`
    the portal's issuer, whose name its pod reaches at the issuer's addresses.
    `image` is the server's pin, `iptv_image` its live TV source's, `writer_key` the namespace's sealed writer key
    as the program read it, and `fronts` what the program read for `expose`.
    The providers arrive in `opts`: the Kubernetes provider for the cluster's
    objects and the Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    data: Claim
    derived: NasClaim
    media: NasClaim
    network: k8s.core.v1.ConfigMap
    gpu: GpuRequest
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    iptv: Iptv

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        client: Client,
        issuer: Issuer,
        image: ImagePin,
        iptv_image: ImagePin,
        writer_key: Ciphertext,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        discovery = _discovery(exposure)
        rendered = templates.render(
            __name__,
            _TEMPLATE,
            http_port=HTTP_PORT,
            known_proxies=(str(conventions.POD_CIDR_V4), str(conventions.POD_CIDR_V6)),
        )
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the
        # claims take the plain name, and wait for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])
        self.gpu = gpu_request(f'{name}-gpu', namespace=namespace, opts=self.child_opts())

        self.derived = nas_claim(
            f'{name}-derived', 'derived', NAS_DERIVED, namespace=NAME, read_only=False, opts=in_namespace
        )
        self.media = nas_claim(f'{name}-media', 'media', LIBRARY, namespace=NAME, read_only=False, opts=in_namespace)
        self.data = claim(
            f'{name}-data',
            'data',
            _DATA_SIZE,
            backed(conventions.STANDARD, writer_key),
            namespace=NAME,
            uid=USER,
            opts=in_namespace,
        )
        # The merge writes it into the server's configuration at the pod's start.
        self.network = immutable_config_map(
            f'{name}-network',
            namespace=namespace,
            data={_RENDERED: rendered, _MERGE: templates.load(__name__, _MERGE_SOURCE)},
            opts=self.child_opts(),
        )

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image=image, published_url=client.served, discovery=discovery, issuer=issuer),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=HTTP_PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=HTTP_PORT),
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )
        self.iptv = Iptv(
            f'{name}-{iptv_app.NAME}',
            namespace=self.namespace,
            namespace_name=NAME,
            image=iptv_image,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(
        self, *, image: ImagePin, published_url: str, discovery: Port, issuer: Issuer
    ) -> k8s.core.v1.PodTemplateSpecArgs:
        data = k8s.core.v1.VolumeMountArgs(name='data', mount_path=DATA_DIR)
        health = k8s.core.v1.HTTPGetActionArgs(path='/health', port='http')
        return pod(
            self.constraints,
            labels=LABELS,
            # The Service of the server's own name would hand the pod
            # `JELLYFIN_*` variables, the prefix the server reads its
            # configuration from.
            enable_service_links=False,
            gpu=self.gpu,
            host_aliases=issuer_aliases(issuer),
            init_containers=[
                # The runtime would create the parent of a mount inside the
                # claim as root, and the server writes its marker there.
                k8s.core.v1.ContainerArgs(
                    name='directories',
                    image=str(image),
                    command=['install', '-d', '-m', '0750', DATA_PATH],
                    resources=_INIT_RESOURCES.requirements(),
                    security_context=restricted_container(read_only=False),
                    volume_mounts=[data],
                ),
                k8s.core.v1.ContainerArgs(
                    name='network',
                    image=str(image),
                    command=['/bin/sh', f'{RENDERED_MOUNT}/{_MERGE}', NETWORK_CONFIG, f'{RENDERED_MOUNT}/{_RENDERED}'],
                    resources=_INIT_RESOURCES.requirements(),
                    security_context=restricted_container(read_only=False),
                    volume_mounts=[
                        data,
                        k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=RENDERED_MOUNT, read_only=True),
                    ],
                ),
            ],
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    command=['/bin/sh', '-c', _START],
                    env=[
                        k8s.core.v1.EnvVarArgs(name='JELLYFIN_DATA_DIR', value=DATA_DIR),
                        k8s.core.v1.EnvVarArgs(name='JELLYFIN_CONFIG_DIR', value=CONFIG_DIR),
                        k8s.core.v1.EnvVarArgs(name='JELLYFIN_CACHE_DIR', value=CACHE_DIR),
                        k8s.core.v1.EnvVarArgs(name='JELLYFIN_PublishedServerUrl', value=published_url),
                    ],
                    ports=[
                        k8s.core.v1.ContainerPortArgs(name='http', container_port=HTTP_PORT, protocol='TCP'),
                        k8s.core.v1.ContainerPortArgs(name='discovery', container_port=discovery.port, protocol='UDP'),
                    ],
                    # A start that migrates the database after an upgrade runs
                    # for minutes before the server answers.
                    startup_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=10, failure_threshold=60),
                    readiness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=10, timeout_seconds=5),
                    liveness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=30, timeout_seconds=10),
                    resources=self.gpu.resources(_RESOURCES),
                    security_context=restricted_container(read_only=False),
                    volume_mounts=[
                        data,
                        k8s.core.v1.VolumeMountArgs(
                            name='data', mount_path=_FONTS, sub_path=_FONTS_DIR, read_only=True
                        ),
                        k8s.core.v1.VolumeMountArgs(name='derived', mount_path=METADATA, sub_path='metadata'),
                        k8s.core.v1.VolumeMountArgs(name='derived', mount_path=TRICKPLAY, sub_path='trickplay'),
                        k8s.core.v1.VolumeMountArgs(name='media', mount_path=MEDIA),
                        k8s.core.v1.VolumeMountArgs(name='cache', mount_path=CACHE_DIR),
                    ],
                )
            ],
            volumes={
                'data': self.data,
                'derived': self.derived,
                'media': self.media,
                'cache': k8s.core.v1.EphemeralVolumeSourceArgs(
                    volume_claim_template=k8s.core.v1.PersistentVolumeClaimTemplateArgs(
                        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
                            access_modes=['ReadWriteOnce'],
                            storage_class_name=conventions.SC_LOCAL,
                            resources=k8s.core.v1.VolumeResourceRequirementsArgs(
                                requests={'storage': f'{_CACHE_SIZE}Gi'}
                            ),
                        )
                    )
                ),
                'rendered': self.network,
            },
        )
