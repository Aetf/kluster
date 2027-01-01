"""qBittorrent, with its page and seedwatch beside it, at the home site (rfc-008 §5.7).

One server, in a namespace of its own, reached two ways: its API by name
through the Gateways, on `internet` and on `lan`, and its peer port raw,
through the site's forward and pinhole to the worker's own address. Both are
rows of the exposure the component receives, and `expose` declares them. The
name opens the torrents' page, which another server serves (`qui`), and the
paths under `API` are the torrent server's. seedwatch, which reaps what is done
seeding through the server's API, runs in the same namespace too
(`seedwatch`), from its own exposure.

**It runs at the home site**, held there by what it declares: its bulk egress,
since every path out of a cloud node is metered, and its peer port, which the
site's forward and pinhole land on the worker's own address
(`kluster.components.apps.declared_constraints`); and the payloads on the NAS,
which the home site alone reaches (`storage.NasClaim.constraints`). Its rollout is
`Recreate`: the profile is one process's, which locks it.

**What reaches the API, and what it reaches.** The server's "run external
program" setting, which hardlinks a finished download into the library, turns
its API into a shell, as the server's user, for whoever is admitted to it. Two
things admit a request: the API key, `conventions.sealed.QBITTORRENT_API_KEY`,
sent as `Authorization: Bearer`, which is how every caller comes; and a
sign-in, with the password the profile holds, at the login or as HTTP Basic at
any path. The password is for the server's own page, which a `kubectl
port-forward` opens and no route does (operations.md §10.7). Nothing else
admits one: no subnet is exempt from the sign-in, no reverse proxy is trusted,
so `X-Forwarded-For` is never read, and a request from loopback signs in too.

**The API is open to the internet, by its own sign-in alone.** No gate stands
before it, since a gated route takes the key's header off
(`kluster.components.apps.exposure`) and a program that calls the API signs in
at no portal. It is reached from the internet, the home and every pod of the
cluster, through the Gateways; from the other pods of its namespace, which the
namespace's default-deny admits; and from the node the pod runs on. So the
password is a long random one: whoever reaches the API can try it. A failed
sign-in counts against the peer's address, and through a Gateway the peer is
Envoy: whoever fails `_BAN_AFTER` times there bars every client of that Gateway
from the password, for `_BAN_SECONDS`. A request with the key is never barred.

The shell reaches the whole export read-write, every other application's data
on it with the payloads, since the export squashes every client to one user;
the layout cannot narrow it, because the hard link into `Media` takes one mount
of the nearest parent of `Downloads` and `Media`, which is the export's root
(below).

**What it keeps, and where** (rfc-008 §4.2):

-   its profile, the settings and the resume data of every torrent, under
    `PROFILE`, a claim backed up under `STANDARD`, which the land fills
    with the host's profile, whole (cluster/migration.md §2, Wave D);
-   the payloads, on the whole export, mounted at `conventions.NAS_EXPORT`:
    the profile names every path absolutely, as the host saw the export, and
    a finished download is hardlinked into `Media`, which takes one mount of
    the export rather than a `Downloads` mount and a `Media` mount, across
    whose boundary a hard link fails.

**Its log goes to the container's output**, and so to the log store, as every
container's does (declarative/cluster-infra.md §1 item 6). The server appends
its log to one file, `qbittorrent.log` in the directory its settings name. The
init container leaves a link of that name to `/dev/stdout` in an empty
directory, which the server's container mounts read-only, so the server's own
rotation can put no file in the link's place. The link outlives a restart of
the container, and then leads to the new one's output. The server opens a line
with its level, `(N)`, `(I)`, `(W)` or `(C)`.

**Whoever reads the log store reads what the lines hold**: the names of the
torrents, the user names tried at the sign-in, and each address given to the
server to fetch a torrent or a feed from, or as a tracker's, which can have a
tracker's passkey in it. A user name tried at the sign-in, from a barred
address too, and the name in a magnet link are written as they came, line
breaks and all. So whoever reaches the sign-in opens as many lines of their own
as they like, each like one of the server's, and a line alone does not show
that what it says was done.

The container runs the server's binary under the image's `tini`, which reaps
the programs the server runs on completion, with the profile, the interface's
port and the peer port on its command line, which outrank the profile's.

**The component owns the settings the pod's wiring decides, and the profile
keeps every other.** Before the server starts, an init container merges the
owned settings into the profile's configuration (`settings`): each is set where
the pinned server reads it, and each key an older release kept it under, which
the server's migration would move over it, is removed. A configuration the
merge cannot read in the shape the server writes is refused, as is an API key
absent from its environment or not in the form the server takes, which the
server would drop without a word, and the pod does not start. What it owns,
and why:

-   the interface bound on every address of the pod, plain HTTP, since the
    Gateway terminates TLS and the probes speak HTTP;
-   the names the interface answers at: each of the route's names, and the
    server's Service by name, which its page and seedwatch dial. The server
    refuses a request whose `Host` names neither nor the address it came in
    at, and one whose port is not its own, so the Service forwards on the
    server's port unchanged, and a `port-forward` is of that port to itself;
-   **the API key, and a sign-in asked of every other request**: the key
    from the Secret, which the init container reads from its environment, and
    the subnet exemption, the reverse-proxy support and the loopback
    exemption each off, with no proxy trusted, whatever a profile or a call
    to the interface's preferences left them at;
-   how many failed sign-ins bar an address, and for how long (`_BAN_AFTER`,
    `_BAN_SECONDS`);
-   the log written, and to the directory that holds the link;
-   port forwarding off, for the peer port and for the interface: the site's
    forward and pinhole are `physical`'s, and nothing in a pod reaches the
    gateway's UPnP.

The image is `qbittorrentofficial/qbittorrent-nox`, pinned as
`versions:image-qbittorrent`, and the init container runs the same image,
whose interpreter the server carries for its search plugins. Its image config
names no user, so the pod states one, as the namespace's `restricted` level
requires: `USER`, the host service's, which owns every file of the profile.

Its dashboard in Grafana shows what the server's container writes to its output
(`board`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, BulkEgress, declared_constraints, expose, storage
from kluster.components.apps.pod import pod
from kluster.components.apps.qbittorrent import board
from kluster.components.apps.qbittorrent import qui as qui_app
from kluster.components.apps.qbittorrent import seedwatch as seedwatch_app
from kluster.components.apps.qbittorrent.qui import Qui
from kluster.components.apps.qbittorrent.seedwatch import Policy, Seedwatch
from kluster.components.apps.qbittorrent.settings import FromEnvironment, OwnedSetting
from kluster.components.apps.startup import Store
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import Exposure, Held, Port, Route, SiteForward
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Estimate,
    Memory,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
    sealed_value,
)
from kluster.lib.monitoring.grafana import SIDECAR_LABEL
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'API',
    'BULK_EGRESS',
    'CONFIGURATION',
    'EXPORT',
    'HTTP_PORT',
    'LABELS',
    'NAME',
    'PROFILE',
    'USER',
    'Qbittorrent',
    'owned_settings',
)

#: The application's name: its namespace, its Deployment and its interface's
#: Service, which seedwatch calls the API at. The namespace is a backed one of
#: `conventions.backup`, whose writer key is sealed under this name, and the
#: one the API key is sealed to.
NAME = conventions.sealed.QBITTORRENT_API_KEY.namespace

#: The labels its pods carry, which its interface's Service and its peer port's
#: Service select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The user and group the server and its init container run as: the host
#: service's, which owns every file of the profile the land copies, and which
#: the profile claim's movers run as.
USER = 1000

#: The port the interface serves HTTP on, the server's default, which the
#: command line states and the Service forwards on unchanged.
HTTP_PORT = 8080

#: The path every call of the server's API is under, the part of the name the
#: server answers itself.
API = '/api/v2'

#: The server's profile directory, where its claim is mounted: the path the
#: host service ran with, which the resume data's relative paths start from.
PROFILE = '/var/lib/qBittorrent'

#: The server's configuration, which the init container merges the owned
#: settings into.
CONFIGURATION = f'{PROFILE}/qBittorrent/config/qBittorrent.conf'

#: How long the server is given to stop, in seconds. It saves the resume data
#: at once, and then tells each torrent's tracker that it stops, 50 requests at
#: a time, which takes as long as the trackers do to answer. That last announce
#: carries what was uploaded since the one before it, and takes the client off
#: the tracker's list, where the next start would otherwise stand beside it.
#: The homelab host's client, with about 490 torrents and more addresses to
#: announce from than a pod has, took up to 206 seconds.
_GRACE_SECONDS = 300

#: Where the export is mounted, whole: the path the host saw it at, which every
#: path in the profile names.
EXPORT = conventions.NAS_EXPORT

#: What the server sends out, which holds it at home.
BULK_EGRESS = BulkEgress('seeding, the upload of every torrent it holds to the swarm')

#: Where the server writes its log, and the link there that hands it to the
#: container's output, under the one name the server gives its log
#: (`LOG_FILENAME`, `src/app/filelogger.cpp`).
_LOG = '/log'
_LOG_LINK = f'{_LOG}/qbittorrent.log'

#: How many sign-ins may fail from one address before it is barred from
#: signing in, and for how long, in seconds: the server's own defaults. They are
#: set here because the bar is what slows whoever guesses at the password, and a
#: call to the interface's preferences can lift it, which then lasts no longer
#: than to the next start.
_BAN_AFTER = 5
_BAN_SECONDS = 3600

#: Where the merge and the owned settings are mounted, read by the init
#: container alone.
_RENDERED = '/rendered'
_MERGE = 'settings.py'
_OWNED = 'owned.json'

#: The claim of the profile, in GiB: about 175 MB, the resume data growing with
#: each torrent added.
_PROFILE_SIZE = 2

#: What the server asks for and is held to on the worker, where its peer port
#: and the NAS hold it. The memory request is what the host's server held
#: resident at the reading, 499 MiB, rounded up to 8 MiB. That is above the 451
#: MiB of anonymous memory cluster/nodes.md §4.4 sizes a request by, since that
#: memory grew over the window. The CPU request is about twice the mean of the
#: window, 0.052 cores, since the unit's counter gives a total and no 99th
#: percentile of a rate, which that section takes.
#:
#: Its anonymous memory grew by 122 MiB over the window's last eighteen hours
#: and was flat over the forty minutes after it. No reading says what grew, or
#: that it has levelled off, so the memory limit is a judgment: four times what
#: the server held, and three times the peak of its cgroup.
#:
#: What traffic fills is bounded, and no bound is read off the machine's
#: memory. Among the bounds, at the defaults of release 5.3.2 under libtorrent
#: 2.1.3, are the blocks waiting for the disk, 100 MiB
#: (`Session\DiskQueueSize`); the peers a torrent remembers, 3000 (libtorrent's
#: `max_peerlist_size`), under 100 MiB over 500 torrents; a copy of the torrent
#: list for each of 15 sessions of the interface
#: (`WebUI\SessionsCountLimit`); and, for each of 500 connections
#: (`Session\MaxConnections`), 500 KiB waiting to be sent
#: (`Session\SendBufferWatermark`) and 2 MiB received (libtorrent's
#: `max_peer_recv_buffer_size`). The host's profile sets none of those keys. It
#: does lift the session's limit on upload slots, 20 by default
#: (`Session\MaxUploads=-1`), so what bounds how many send buffers fill is the
#: 500 connections.
#:
#: All of them full would pass the limit. They do not fill together: a send
#: buffer is filled to half of what its peer took in the last second, and a
#: receive buffer grows only while what a peer sends fills it. The limit stops a
#: leak, or a heap that fragments without end, which nothing in the server does:
#: its own memory limit, `MemoryWorkingSetLimit`, is not compiled in on Linux.
#: The payloads it reads from the NAS fill the page cache under the limit too,
#: and the kernel reclaims that first.
#:
#: The CPU limit is an eighth of the worker's cores, above the one core a
#: recheck hashes on (`Session\HashingThreadsCount`), and stops the server's
#: other threads from spinning over the rest.
_RESOURCES = Resources(
    Memory(request=504, limit=2048),
    Cpu(request=100, limit=2000),
    Estimate(
        "no reading on this cluster covers it. The homelab host's own unit, `qbittorrent-nox@aetf.service`, at "
        'release 5.3.1 under the same libtorrent, read over the 24 hours to 2026-12-23 21:01Z: 499 MiB resident, '
        '513 MiB at its highest, 451 MiB of it anonymous and up from 329 MiB eighteen hours before; 661 MiB at the '
        "peak of its cgroup; and 4,509 CPU-seconds, of the host's i9. Those are another kernel's and another C "
        "library's, and the host reads the payloads from ZFS, whose cache no cgroup is charged for"
    ),
)

#: What the init container asks for and is held to. It ends before the server
#: starts and asks for less than it, so it adds nothing to what the pod
#: reserves. The limits stop a merge that loops over a file it cannot read from
#: growing, or spinning, on the worker.
_INIT_RESOURCES = Resources(
    Memory(request=16, limit=64),
    Cpu(request=10, limit=200),
    Estimate(
        'no reading covers it, on this cluster or on the host, which runs no merge: it is one interpreter reading a '
        'file of a few dozen lines, and ends sooner than the two 30-second scrapes a rate needs (cluster/nodes.md '
        "§4.4). In the pinned image, on a workstation, the merge's interpreter held 11 MiB at its highest"
    ),
)

#: The prefix an older release kept the interface's settings under, which the
#: pinned server's migration moves to `WebUI/` (`upgrade.cpp`,
#: `migrateWebUISettings`). Read again on each release the pin moves to, with
#: the keys `owned_settings` sets: the note on qBittorrent's rule in
#: `renovate.json5` says what to read.
_LEGACY_WEBUI = 'Preferences/'


#: The API key's Secret, which the sealed value becomes, and its one data key:
#: what both pods read it from.
_API_KEY = k8s.core.v1.SecretKeySelectorArgs(
    name=conventions.sealed.QBITTORRENT_API_KEY.name, key=conventions.sealed.QBITTORRENT_API_KEY.keys[0]
)


def _interface(key: str, value: str | FromEnvironment) -> OwnedSetting:
    """An owned setting of the interface's, which an older release kept under `Preferences/`."""
    return OwnedSetting(key=key, value=value, replaces=(f'{_LEGACY_WEBUI}{key}',))


def _quoted(value: str) -> str:
    """`value` as the server's settings store writes a string holding a `;`, which it would otherwise read as a separator."""
    return f'"{value}"'


def owned_settings(route: Route) -> tuple[OwnedSetting, ...]:
    """The settings the component owns, each as the pinned server writes it, with the keys it replaces."""
    names = (*(f'{route.host}.{zone}' for zone in route.zones), NAME)
    # The variable seedwatch reads the key from, which the init container is
    # handed it in too.
    api_key = FromEnvironment(
        variable=seedwatch_app.API_KEY_VARIABLE, form=conventions.sealed.QBITTORRENT_API_KEY_FORM.pattern
    )
    return (
        _interface('WebUI/Address', '*'),
        _interface('WebUI/HTTPS/Enabled', 'false'),
        _interface('WebUI/ServerDomains', _quoted(';'.join(names))),
        _interface('WebUI/APIKey', api_key),
        _interface('WebUI/AuthSubnetWhitelistEnabled', 'false'),
        # No proxy trusted, so the server reads no `X-Forwarded-For`. With
        # the subnet exemption off and loopback signing in, no address the
        # header could name would skip the sign-in anyway: what the pair
        # decides is whose address a failed sign-in counts against, the
        # peer's.
        _interface('WebUI/ReverseProxySupportEnabled', 'false'),
        _interface('WebUI/TrustedReverseProxiesList', ''),
        _interface('WebUI/LocalHostAuth', 'true'),
        _interface('WebUI/MaxAuthenticationFailCount', str(_BAN_AFTER)),
        _interface('WebUI/BanDuration', str(_BAN_SECONDS)),
        _interface('WebUI/UseUPnP', 'false'),
        OwnedSetting(key='Network/PortForwardingEnabled', value='false'),
        OwnedSetting(key='Application/FileLogger/Enabled', value='true'),
        OwnedSetting(key='Application/FileLogger/Path', value=_LOG),
    )


def _route(exposure: Exposure) -> Route:
    """The exposure's one route row, held or not.

    It may be open to the internet with no gate: each server on it signs its
    callers in itself, `qui` through the portal and the torrent server by its
    key or its password.
    """
    if len(exposure.routes) != 1:
        raise ValueError(f'qbittorrent is served at one name, and its exposure holds {len(exposure.routes)} route rows')
    (held,) = exposure.routes
    row = held.row if isinstance(held, Held) else held
    if not isinstance(row, Route):
        raise ValueError('qbittorrent is served at a route row, which the Gateways terminate TLS for')
    return row


def _peer(exposure: Exposure) -> Port:
    """The exposure's one raw port, the peer port, refused unless it is on both transports through the site's forward."""
    if len(exposure.ports) != 1:
        raise ValueError(f'qbittorrent takes peers on one raw port, and its exposure holds {len(exposure.ports)}')
    (row,) = exposure.ports
    if row.transports is not conventions.Transports.TCP_AND_UDP:
        raise ValueError(
            f'the port {row.name!r} is on {row.transports.protocols}, and a peer connects over TCP and over UDP'
        )
    if not isinstance(row.internet, SiteForward):
        raise ValueError(
            f"the port {row.name!r} is not through the site's forward: inbound peer traffic lands where the "
            "server's outbound traffic leaves, the worker's own address"
        )
    return row


class Qbittorrent(Component, pulumi_type='kluster:apps:Qbittorrent'):
    """The torrent server, its page and seedwatch: their namespace, their claims, the server's settings, their Deployments, and their exposures.

    `exposure` is the server's row of the census, the route its page and its
    API are at and its peer port, and `seedwatch_exposure` seedwatch's, one
    route; `policy` is seedwatch's, as the operator sets it, and the page's
    rules are rendered from it, which only say what they would do under
    `rules_dry_run`. `client` is the page's row of `conventions.sso.CLIENTS`,
    `client_secret` what the portal's component drew for it, and `issuer` the
    portal's. `image`, `qui_image` and `seedwatch_image` are the pins they run,
    `api_key` the ciphertext the program read for
    `conventions.sealed.QBITTORRENT_API_KEY`, `writer_key` the namespace's
    sealed writer key as the program read it, which both claims' repositories
    take, and `fronts` what the program read for `expose`. The providers arrive
    in `opts`: the Kubernetes provider for the cluster's objects, the
    Cloudflare one for its records, and the random one.
    """

    namespace: ApplicationNamespace
    api_key: crds.bitnami.v1alpha1.SealedSecret
    profile: storage.Claim
    export: storage.NasClaim
    settings: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    board: k8s.core.v1.ConfigMap
    qui: Qui
    seedwatch: Seedwatch

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        seedwatch_exposure: Exposure,
        policy: Policy,
        rules_dry_run: bool,
        client: conventions.sso.Client,
        client_secret: pulumi.Input[str],
        issuer: conventions.sso.Issuer,
        image: ImagePin,
        qui_image: ImagePin,
        seedwatch_image: ImagePin,
        api_key: Ciphertext,
        writer_key: Ciphertext,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        route = _route(exposure)
        peer = _peer(exposure)
        _ = seedwatch_app.route_of(seedwatch_exposure)
        owned = json.dumps([asdict(it) for it in owned_settings(route)], indent=2) + '\n'
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace, bulk_egress=BULK_EGRESS)
        # Read off the namespace, so each object in it waits for it; the
        # claims take the plain name, and wait for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.api_key = sealed_value(
            f'{name}-api-key', conventions.sealed.QBITTORRENT_API_KEY, ciphertext=api_key, opts=in_namespace
        )
        self.export = storage.nas_claim(
            f'{name}-export', 'export', '', namespace=NAME, read_only=False, opts=in_namespace
        )
        self.profile = storage.claim(
            f'{name}-profile',
            'profile',
            _PROFILE_SIZE,
            storage.backed(conventions.STANDARD, writer_key),
            namespace=NAME,
            uid=USER,
            opts=in_namespace,
        )
        # The merge writes it into the server's profile at the pod's start.
        self.settings = immutable_config_map(
            f'{name}-settings',
            namespace=namespace,
            data={_OWNED: owned, _MERGE: templates.load(__name__, _MERGE)},
            opts=self.child_opts(),
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the API key changes: the merge
                # writes it into the profile at the pod's start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image=image, peer=peer),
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
        server = Store(service=self.service, workload=self.deployment)
        self.qui = Qui(
            f'{name}-{qui_app.NAME}',
            namespace=self.namespace,
            namespace_name=NAME,
            server=server,
            api_key=_API_KEY,
            server_tree=EXPORT,
            client=client,
            client_secret=client_secret,
            issuer=issuer,
            policy=policy,
            dry_run=rules_dry_run,
            image=qui_image,
            python_image=image,
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.qui.service.metadata.name, port=qui_app.PORT),
            # Each part is refused by `expose` where the row has another.
            parts={API: Backend(service=self.service.metadata.name, port=HTTP_PORT)},
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )
        self.board = k8s.core.v1.ConfigMap(
            f'{name}-dashboard',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=board.CONFIGMAP, namespace=namespace, labels=dict([SIDECAR_LABEL])
            ),
            data={board.FILE: json.dumps(board.model(namespace=NAME, container=NAME), indent=1)},
            opts=self.child_opts(),
        )
        self.seedwatch = Seedwatch(
            f'{name}-{seedwatch_app.NAME}',
            namespace=self.namespace,
            namespace_name=NAME,
            server=server,
            api_key=_API_KEY,
            server_tree=EXPORT,
            exposure=seedwatch_exposure,
            policy=policy,
            image=seedwatch_image,
            writer_key=writer_key,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(self, *, image: ImagePin, peer: Port) -> k8s.core.v1.PodTemplateSpecArgs:
        profile = k8s.core.v1.VolumeMountArgs(name='profile', mount_path=PROFILE)
        interface = k8s.core.v1.HTTPGetActionArgs(path='/', port='http')
        return pod(
            self.constraints,
            labels=LABELS,
            # It finds no Service by the variables Kubernetes would hand it.
            enable_service_links=False,
            termination_grace_period_seconds=_GRACE_SECONDS,
            init_containers=[
                k8s.core.v1.ContainerArgs(
                    name='settings',
                    image=str(image),
                    # Forced, since the directory still holds the link where
                    # the pod starts again after its node did.
                    command=[
                        'sh',
                        '-c',
                        f'ln -sf /dev/stdout {_LOG_LINK} && exec python3 "$@"',
                        'sh',
                        f'{_RENDERED}/{_MERGE}',
                        CONFIGURATION,
                        f'{_RENDERED}/{_OWNED}',
                    ],
                    env=[
                        k8s.core.v1.EnvVarArgs(
                            name=seedwatch_app.API_KEY_VARIABLE,
                            value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=_API_KEY),
                        )
                    ],
                    resources=_INIT_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        profile,
                        k8s.core.v1.VolumeMountArgs(name='log', mount_path=_LOG),
                        k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=_RENDERED, read_only=True),
                    ],
                ),
            ],
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    command=[
                        '/sbin/tini',
                        '-g',
                        '--',
                        'qbittorrent-nox',
                        f'--profile={PROFILE}',
                        # The resume data names each torrent's files relative
                        # to the profile, as the host service wrote it.
                        '--relative-fastresume',
                        '--confirm-legal-notice',
                        f'--webui-port={HTTP_PORT}',
                        f'--torrenting-port={peer.port}',
                    ],
                    ports=[
                        k8s.core.v1.ContainerPortArgs(name='http', container_port=HTTP_PORT, protocol='TCP'),
                        *(
                            k8s.core.v1.ContainerPortArgs(
                                name=f'peer-{protocol}', container_port=peer.port, protocol=protocol.upper()
                            )
                            for protocol in peer.transports.protocols
                        ),
                    ],
                    # A start that loads the resume data of every torrent runs
                    # for a while before the interface answers.
                    startup_probe=k8s.core.v1.ProbeArgs(http_get=interface, period_seconds=10, failure_threshold=30),
                    readiness_probe=k8s.core.v1.ProbeArgs(http_get=interface, period_seconds=10, timeout_seconds=5),
                    liveness_probe=k8s.core.v1.ProbeArgs(http_get=interface, period_seconds=30, timeout_seconds=10),
                    resources=_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        profile,
                        k8s.core.v1.VolumeMountArgs(name='log', mount_path=_LOG, read_only=True),
                        k8s.core.v1.VolumeMountArgs(name='export', mount_path=EXPORT),
                    ],
                )
            ],
            volumes={
                'profile': self.profile,
                'log': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='1Mi'),
                'export': self.export,
                'rendered': self.settings,
            },
        )
