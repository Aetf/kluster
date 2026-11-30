"""qBittorrent, with seedwatch beside it, at the home site (rfc-008 §5.7).

One server, in a namespace of its own, reached two ways: its interface by name
through the Gateways, on `internet` behind the portal's gate and on `lan`, and
its peer port raw, through the site's forward and pinhole to the worker's own
address. Both are rows of the exposure the component receives, and `expose`
declares them. seedwatch, which reaps what is done seeding through the server's
API, runs in the same namespace (`seedwatch`), from its own exposure.

**It runs at the home site**, held there by what it declares: its bulk egress,
since every path out of a cloud node is metered, and its peer port, which the
site's forward and pinhole land on the worker's own address
(`kluster.components.apps.declared_constraints`); and the payloads on the NAS,
which the home site alone reaches (`NasClaim.constraints`). Its rollout is
`Recreate`: the profile is one process's, which locks it.

**What reaches the interface, and what it reaches.** The interface's "run
external program" setting, which hardlinks a finished download into the
library, turns it into a shell, as the server's user, for whoever is admitted
to it. Two things admit a request: a sign-in, with the password the profile
holds, and the API key, `conventions.sealed.QBITTORRENT_API_KEY`, sent as
`Authorization: Bearer`, which seedwatch does. Nothing else does: no subnet
is exempt from the sign-in, no reverse proxy is trusted, so `X-Forwarded-For`
is never read, and a request from loopback signs in too. So a request with
the key reaches the API from anywhere the interface is served: the home and
every pod of the cluster, through `lan`'s Gateway, the node the pod runs on,
directly, and the internet, through the portal's gate. A row whose
`internet` side asks the portal for no gate is refused (cluster-infra.md §2).
A failed sign-in counts against the peer's address, and through a Gateway the
peer is Envoy: whoever reaches the interface there and fails often enough
bars every client of that Gateway from signing in, for as long and after as
many failures as the profile's own settings say, which the component leaves
to the profile. A request with the key is never barred. The shell reaches the whole export read-write, every other application's data
on it with the payloads, since the export squashes every client to one user;
the layout cannot narrow it, because the hard link into `Media` takes one
mount of the nearest parent of `Downloads` and `Media`, which is the export's
root (below).

**What it keeps, and where** (rfc-008 §4.2):

-   its profile, the settings, the resume data of every torrent and the logs,
    under `PROFILE`, a claim backed up under `STANDARD`, which the land copies
    from the host's profile through the NAS;
-   the payloads, on the whole export, mounted at `conventions.NAS_EXPORT`:
    the profile names every path absolutely, as the host saw the export, and
    a finished download is hardlinked into `Media`, which takes one mount of
    the export rather than a `Downloads` mount and a `Media` mount, across
    whose boundary a hard link fails.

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
    server's Service by name, which seedwatch dials. The server refuses a
    request whose `Host` names neither, and one whose port is not its own,
    so the Service forwards on the server's port unchanged;
-   **the API key, and a sign-in asked of every other request**: the key
    from the Secret, which the init container reads from its environment, and
    the subnet exemption, the reverse-proxy support and the loopback
    exemption each off, with no proxy trusted, whatever a profile or a call
    to the interface's preferences left them at;
-   port forwarding off, for the peer port and for the interface: the site's
    forward and pinhole are `physical`'s, and nothing in a pod reaches the
    gateway's UPnP.

The image is `qbittorrentofficial/qbittorrent-nox`, pinned as
`versions:image-qbittorrent`, and the init container runs the same image,
whose interpreter the server carries for its search plugins. Its image config
names no user, so the pod states one, as the namespace's `restricted` level
requires: `USER`, the host service's, which owns every file of the profile.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, BulkEgress, Exposed, Fronts, declared_constraints, expose
from kluster.components.apps.qbittorrent import seedwatch as seedwatch_app
from kluster.components.apps.qbittorrent.seedwatch import Policy, Seedwatch
from kluster.components.apps.qbittorrent.settings import FromEnvironment, OwnedSetting
from kluster.components.apps.storage import Claim, NasClaim, SpotRestoreImages, backed, claim, nas_claim
from kluster.conventions.backup import STANDARD
from kluster.conventions.cluster import Transports
from kluster.conventions.routes import Exposure, Held, Port, Proxied, Route, SiteForward
from kluster.lib import templates
from kluster.lib.k8s import ApplicationNamespace, application_namespace, sealed_value
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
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

#: The server's profile directory, where its claim is mounted: the path the
#: host service ran with, which the profile's own logging path names.
PROFILE = '/var/lib/qBittorrent'

#: The server's configuration, which the init container merges the owned
#: settings into.
CONFIGURATION = f'{PROFILE}/qBittorrent/config/qBittorrent.conf'

#: Where the export is mounted, whole: the path the host saw it at, which every
#: path in the profile names.
EXPORT = conventions.NAS_EXPORT

#: What the server sends out, which holds it at home.
BULK_EGRESS = BulkEgress('seeding, the upload of every torrent it holds to the swarm')

#: Where the merge and the owned settings are mounted, read by the init
#: container alone.
_RENDERED = '/rendered'
_MERGE = 'settings.py'
_OWNED = 'owned.json'

#: The claim of the profile, in GiB: about 175 MB, the resume data growing with
#: each torrent added.
_PROFILE_SIZE = 2

#: What the init container asks for and is held to: one interpreter reading a
#: file of a few dozen lines.
_INIT_RESOURCES = k8s.core.v1.ResourceRequirementsArgs(
    requests={'cpu': '10m', 'memory': '32Mi'},
    limits={'cpu': '200m', 'memory': '64Mi'},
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
        _interface('WebUI/UseUPnP', 'false'),
        OwnedSetting(key='Network/PortForwardingEnabled', value='false'),
    )


def _route(exposure: Exposure) -> Route:
    """The exposure's one route row, held or not, refused where its `internet` side would publish the interface ungated."""
    if len(exposure.routes) != 1:
        raise ValueError(f'qbittorrent is served at one name, and its exposure holds {len(exposure.routes)} route rows')
    (held,) = exposure.routes
    row = held.row if isinstance(held, Held) else held
    if not isinstance(row, Route):
        raise ValueError('qbittorrent is served at a route row, which the Gateways terminate TLS for')
    if row.internet is not None and not (isinstance(row.internet, Proxied) and row.internet.gate is not None):
        raise ValueError(
            f'the route {row.host!r} reaches qbittorrent from outside with no gate, and its interface can run a program'
        )
    return row


def _peer(exposure: Exposure) -> Port:
    """The exposure's one raw port, the peer port, refused unless it is on both transports through the site's forward."""
    if len(exposure.ports) != 1:
        raise ValueError(f'qbittorrent takes peers on one raw port, and its exposure holds {len(exposure.ports)}')
    (row,) = exposure.ports
    if row.transports is not Transports.TCP_AND_UDP:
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
    """The torrent server and seedwatch: their namespace, their claims, the server's settings, their Deployments, and their exposures.

    `exposure` is the server's row of the census, its interface's route and its
    peer port, and `seedwatch_exposure` seedwatch's, one route; `policy` is
    seedwatch's, as the operator sets it. `image` and `seedwatch_image` are the
    pins they run, `api_key` the ciphertext the program read for
    `conventions.sealed.QBITTORRENT_API_KEY`, `writer_key` the namespace's
    sealed writer key as the program read it, which both claims' repositories
    take, `spot_restore` the images both claims' weekly drills run, and `fronts` and
    `zone_ids` what the program read for `expose`. The providers arrive in
    `opts`: the Kubernetes provider for the cluster's objects and the
    Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    api_key: crds.bitnami.v1alpha1.SealedSecret
    profile: Claim
    export: NasClaim
    settings: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    exposed: Exposed
    seedwatch: Seedwatch

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        seedwatch_exposure: Exposure,
        policy: Policy,
        image: ImagePin,
        seedwatch_image: ImagePin,
        api_key: Mapping[str, pulumi.Input[str]],
        writer_key: Mapping[str, pulumi.Input[str]],
        spot_restore: SpotRestoreImages,
        fronts: Fronts,
        zone_ids: pulumi.Input[Mapping[str, str]],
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
        self.export = nas_claim(f'{name}-export', 'export', '', namespace=NAME, read_only=False, opts=in_namespace)
        self.profile = claim(
            f'{name}-profile',
            'profile',
            _PROFILE_SIZE,
            backed(STANDARD, writer_key, databases=(), images=spot_restore),
            namespace=NAME,
            uid=USER,
            constraints=self.constraints & self.export.constraints,
            opts=in_namespace,
        )
        # Autonamed, so a change to either file is a new ConfigMap, and the
        # Deployment that names it rolls.
        self.settings = k8s.core.v1.ConfigMap(
            f'{name}-settings',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=namespace),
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
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(
                        labels=dict(LABELS), annotations=dict(self.profile.pod_annotations)
                    ),
                    spec=self._pod(image=image, peer=peer),
                ),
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
        self.exposed = expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=HTTP_PORT),
            selector=LABELS,
            fronts=fronts,
            zone_ids=zone_ids,
            opts=self.child_opts(),
        )
        self.seedwatch = Seedwatch(
            f'{name}-{seedwatch_app.NAME}',
            namespace=self.namespace,
            namespace_name=NAME,
            server=f'http://{NAME}:{HTTP_PORT}',
            api_key=_API_KEY,
            server_tree=EXPORT,
            exposure=seedwatch_exposure,
            policy=policy,
            image=seedwatch_image,
            writer_key=writer_key,
            spot_restore=spot_restore,
            fronts=fronts,
            zone_ids=zone_ids,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(self, *, image: ImagePin, peer: Port) -> k8s.core.v1.PodSpecArgs:
        profile = k8s.core.v1.VolumeMountArgs(name='profile', mount_path=PROFILE)
        interface = k8s.core.v1.HTTPGetActionArgs(path='/', port='http')
        container_security = k8s.core.v1.SecurityContextArgs(
            allow_privilege_escalation=False,
            read_only_root_filesystem=True,
            capabilities=k8s.core.v1.CapabilitiesArgs(drop=['ALL']),
        )
        return k8s.core.v1.PodSpecArgs(
            # It speaks to its peers, its trackers and its clients, and never
            # to Kubernetes.
            automount_service_account_token=False,
            # It finds no Service by the variables Kubernetes would hand it.
            enable_service_links=False,
            **self.profile.constraints.pod_fields(),
            security_context=k8s.core.v1.PodSecurityContextArgs(
                run_as_non_root=True,
                run_as_user=USER,
                run_as_group=USER,
                seccomp_profile=k8s.core.v1.SeccompProfileArgs(type='RuntimeDefault'),
            ),
            init_containers=[
                k8s.core.v1.ContainerArgs(
                    name='settings',
                    image=str(image),
                    command=['python3', f'{_RENDERED}/{_MERGE}', CONFIGURATION, f'{_RENDERED}/{_OWNED}'],
                    env=[
                        k8s.core.v1.EnvVarArgs(
                            name=seedwatch_app.API_KEY_VARIABLE,
                            value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=_API_KEY),
                        )
                    ],
                    resources=_INIT_RESOURCES,
                    security_context=container_security,
                    volume_mounts=[
                        profile,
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
                    # The memory is the host process's running size, with room
                    # for the disk cache the limit bounds.
                    resources=k8s.core.v1.ResourceRequirementsArgs(
                        requests={'cpu': '100m', 'memory': '192Mi'},
                        limits={'cpu': '2', 'memory': '1Gi'},
                    ),
                    security_context=container_security,
                    volume_mounts=[
                        profile,
                        k8s.core.v1.VolumeMountArgs(name='export', mount_path=EXPORT),
                    ],
                )
            ],
            volumes=[
                k8s.core.v1.VolumeArgs(
                    name='profile',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.profile.claim.metadata.name
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='export',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.export.claim.metadata.name
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='rendered',
                    config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.settings.metadata.name),
                ),
            ],
        )
