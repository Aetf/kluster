"""shoko: the anime library's metadata server, over the NAS's `Media` (rfc-008 §5.6).

Shoko Server reads the files under `Media`, identifies them against the anime
database, AniDB, and serves what it learns through its web interface and its
API. It is reached by its route row alone, which the Gateway terminates TLS for,
speaking plain HTTP to the pod. **Its own sign-in is all that guards its
interface**, so a row whose `internet` side asks the portal for no gate is
refused: from outside, only a signed-in user reaches it.

**The library is read-only.** `Media` is mounted through `nas_claim`, read-only,
at the path the legacy pod mounted it at, `/media`, because the import folders
in the server's database name their files by that path. The pod runs at the
home site, which alone reaches the export (`NasClaim.constraints`). The
configuration's claim is handed the same, and binds where the pod is placed.

**The configuration is a claim, backed up under `STANDARD`**: the server's
settings, its SQLite database and its logs, which the land copies from the
legacy claim through the NAS. Under its home, the server keeps them in
`.shoko/Shoko.CLI`, and the claim is mounted at `.shoko`, as the legacy claim
was, so the copy is the legacy claim's contents whole. One process holds the
database, so a rollout stops the old pod before it starts the new one.

**It ports no Secret.** The pinned server reads its settings from
`settings-server.json` alone (`Shoko.Server/Settings/SettingsProvider.cs`), its
AniDB AVDump key among them, so everything it keeps is in the copied
configuration, and its namespace is named after it (declarative/workloads.md
§5).

The image is `shokoanime/server`, pinned as `versions:image-shoko`. Its
entrypoint creates the image's user and switches to it, and both need root, so
the container runs the server's binary itself, as `USER` and `GROUP`: the
image's `PUID` and `PGID`, which own every file the legacy server wrote in its
claim. The claim's movers run as `USER` too, so they read what the server
writes. A user the image's password file does not name has no home of its own,
so the container states `HOME`, which is where the server finds its
configuration.
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, Fronts, declared_constraints, expose
from kluster.components.apps.storage import (
    Claim,
    NasClaim,
    backed,
    claim,
    nas_claim,
)
from kluster.conventions.routes import Exposure, Proxied, Route
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Legacy,
    LegacyNode,
    Memory,
    Resources,
    application_namespace,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CONFIGURATION',
    'GROUP',
    'HOME',
    'LABELS',
    'LIBRARY',
    'LIBRARY_MOUNT',
    'NAME',
    'PORT',
    'USER',
    'Shoko',
)

#: The application's name: its namespace, its Deployment and its Service. The
#: namespace is a backed one of `conventions.backup`, whose writer key is
#: sealed under this name.
NAME = 'shoko'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the server listens on: it binds its settings' `Web.Port`, whose
#: default this is and which the legacy Service forwarded to, and the Service
#: forwards on it unchanged. Above 1024, so a user that is not root binds it
#: with no capability.
PORT = 8111

#: The user and group the server runs as: the image's `PUID` and `PGID`.
USER = 1000
GROUP = 100

#: The server's home, which it reads from the environment; its configuration
#: is `.shoko` under it.
HOME = '/home/shoko'

#: Where the configuration's claim is mounted.
CONFIGURATION = f'{HOME}/.shoko'

#: The path under the export that holds the library, and where it is mounted.
LIBRARY = 'Media'
LIBRARY_MOUNT = '/media'

#: The server's own binary, which the image's entrypoint runs once it has
#: switched to the image's user.
_SERVER = '/usr/src/app/build/Shoko.CLI'

#: The time zone the server writes its logs and schedules in.
_TIME_ZONE = 'America/Los_Angeles'

#: The claim of the configuration, in GiB: it holds about 3.3 GiB.
_CONFIGURATION_SIZE = 8

#: What the server asks for and is held to on the worker: an estimate until its
#: wave's soak reads it there (cluster/migration.md §0 rule 7), which cites the
#: legacy server for the shape of its need. The requests are what that server
#: ran at: its mean working set of 628 MiB, rounded up to 8 MiB, which stands
#: in for the anonymous memory cluster/nodes.md §4.4 sizes a request by, the
#: readings holding no mean of it, and errs high; and the 99th percentile of
#: its five-minute CPU rate, 0.0152 cores, rounded up to 5m. It holds steady
#: memory, with a peak a third above the mean, and almost no CPU. The memory
#: limit is nearly twice the peak, and stops a leak; the CPU limit is an eighth
#: of the worker's cores, and stops an import that hashes a whole library's
#: files from taking more.
_RESOURCES = Resources(
    Memory(request=632, limit=1536),
    Cpu(request=20, limit=2000),
    Legacy(
        declared='`media/shoko-5cc27f6f`, `shoko`: requests cpu 200m, memory 512Mi; limits cpu 2, memory 1536Mi',
        working_set=819.0,
        cpu=0.073,
        throttled=0.0,
        kills=0,
        node=LegacyNode.HOMELAB,
        window='the 57 days to 2026-12-19, the retention of its store; the throttled share over the last 30 of them',
        source="the legacy cluster's Prometheus, `mon/prometheus-prometheus`",
    ),
)

#: The runtime's temporary directory, on a read-only root. ASP.NET Core's JSON
#: input formatter, which the server's API reads its requests with, buffers a
#: request body past 30 KiB to a file there (`FileBufferingReadStream`), and the
#: runtime writes its diagnostic pipes there.
_TMP = '/tmp'

#: What answers once the web host listens, without a key: the server's state.
_STATUS = '/api/v3/Init/Status'


def _route(exposure: Exposure) -> Route:
    """The exposure's one row, a route, refused where its `internet` side would publish the interface ungated.

    A held row is refused with any other kind: the name is new, so no legacy
    record holds it (rfc-008 §5.6).
    """
    if exposure.ports or len(exposure.routes) != 1:
        raise ValueError(
            f'shoko is reached by one route row alone, and its exposure holds {len(exposure.routes)} route rows '
            f'and {len(exposure.ports)} raw ports'
        )
    (row,) = exposure.routes
    if not isinstance(row, Route):
        raise ValueError(f'shoko is reached by a route row, and its exposure holds a {type(row).__name__}')
    if row.internet is not None and not (isinstance(row.internet, Proxied) and row.internet.gate is not None):
        raise ValueError(
            f'the route {row.host!r} reaches shoko from outside with no gate, and its own sign-in is all that guards '
            'its interface'
        )
    return row


class Shoko(Component, pulumi_type='kluster:apps:Shoko'):
    """shoko's namespace, its claims, its Deployment and Service, and what its exposure derives.

    `exposure` is its row of the census, one route; `image` is the pin it runs;
    `writer_key` the namespace's sealed writer key as the program read it; and
    `fronts` what the program read for `expose`. The providers arrive in
    `opts`: the Kubernetes provider for the cluster's objects and the
    Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    configuration: Claim
    library: NasClaim
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        writer_key: Ciphertext,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        _ = _route(exposure)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the claims
        # name it plainly, and wait for it through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.library = nas_claim(
            f'{name}-library', 'library', LIBRARY, namespace=NAME, read_only=True, opts=in_namespace
        )
        self.configuration = claim(
            f'{name}-configuration',
            'configuration',
            _CONFIGURATION_SIZE,
            backed(conventions.STANDARD, writer_key),
            namespace=NAME,
            uid=USER,
            constraints=self.constraints & self.library.constraints,
            opts=in_namespace,
        )

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # The SQLite database is one process's.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=PORT),
            selector=None,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(self, image: ImagePin) -> k8s.core.v1.PodTemplateSpecArgs:
        status = k8s.core.v1.HTTPGetActionArgs(path=_STATUS, port='http')
        return self.configuration.pod(
            volume='configuration',
            labels=LABELS,
            # It speaks HTTP to its clients and to AniDB alone, and never to
            # Kubernetes.
            automount_service_account_token=False,
            # The pod runs in its own group, and in the user's number beside
            # it, which the claim's root opens to and its movers run in.
            group=GROUP,
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    command=[_SERVER],
                    env=[
                        k8s.core.v1.EnvVarArgs(name='HOME', value=HOME),
                        k8s.core.v1.EnvVarArgs(name='TZ', value=_TIME_ZONE),
                    ],
                    ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                    readiness_probe=k8s.core.v1.ProbeArgs(http_get=status, period_seconds=10),
                    liveness_probe=k8s.core.v1.ProbeArgs(http_get=status, period_seconds=60, timeout_seconds=10),
                    resources=_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        k8s.core.v1.VolumeMountArgs(name='configuration', mount_path=CONFIGURATION),
                        k8s.core.v1.VolumeMountArgs(name='library', mount_path=LIBRARY_MOUNT, read_only=True),
                        k8s.core.v1.VolumeMountArgs(name='tmp', mount_path=_TMP),
                    ],
                )
            ],
            volumes=[
                self.configuration,
                k8s.core.v1.VolumeArgs(
                    name='library',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.library.claim.metadata.name, read_only=True
                    ),
                ),
                k8s.core.v1.VolumeArgs(name='tmp', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi')),
            ],
        )
