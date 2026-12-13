"""The WebDAV server beside syncthing: its own files, and syncthing's `Stuff` folder under them (rfc-008 §5.3).

A WebDAV server over two trees in one: its own files, which are in no
syncthing folder and live in a claim backed up under `STANDARD`, and, at
`STUFF_MOUNT` under them, the `Stuff` folder syncthing keeps on the NAS, which
the server writes to as a peer of the instance would. The folder is the
export's `Sync/Stuff`, so the server runs at the home site, which alone
reaches the export (`nas_claim`): its pod states the NAS claim's constraints,
and its claim's mover follows them (`claim`). What it writes there the
instance finds at its next scan.

**The gate is all that guards it.** The server allows every operation to every
client and checks no credential: its route's `internet` side asks the portal
for HTTP Basic before a request reaches it, and nothing else reaches the pod,
since the namespace's default-deny admits what the Gateways forward and the
namespace's own pods. It serves plain HTTP to the Gateway, which terminates
TLS for the name.

The image is `sigoden/dufs`, pinned as `versions:image-webdav`. Its image
config names no user, so the pod states a numeric one, `USER`, which owns what
the server writes in its claim and which the claim's movers run as; what it
writes on the NAS is the export's anonymous user's (`nas_claim`).
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, Fronts, declared_constraints, expose
from kluster.components.apps.storage import Claim, NasClaim, SpotRestoreImages, backed, claim, nas_claim
from kluster.components.apps.syncthing import SYNC
from kluster.conventions.routes import Exposure
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Measured,
    Memory,
    NodeClass,
    Resources,
    Start,
    application_namespace,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('FILES', 'LABELS', 'NAME', 'PORT', 'STUFF_MOUNT', 'USER', 'WebDav')

#: What the server asks for and is held to. Its resident memory peaked at
#: 0.48 MiB over the soak and its working set at 2.0 MiB, which the request is
#: to the MiB; serving a file from the NAS fills the page cache, which the
#: memory limit counts.
_RESOURCES = Resources(
    Memory(request=2, limit=128),
    Cpu(request=10, limit=500),
    Measured(
        working_set=2.0,
        memory_limit=128,
        cpu=0.0005,
        cpu_limit=500,
        throttled=0,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window='2026-12-06 08:17Z to 2026-12-09 08:17Z',
        source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
        start=Start.bounded(
            binary=4.0,
            heap=2.9,
            cpu_limit=500,
            seconds=0,
            nodes=(NodeClass.WORKER,),
            window=120,
            source='the start on the worker at 2026-12-10 13:33Z',
        ),
    ),
)

#: The application's name: its namespace, its Deployment and its Service. The
#: namespace is a backed one of `conventions.backup`, whose writer key is
#: sealed under this name.
NAME = 'webdav'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the server listens on, which its Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 5000

#: The user and group the server runs as, which owns the server's files in its
#: claim. The server reads and writes nothing of its image's, so any user that
#: is not root serves.
USER = 1000

#: The root the server serves, where its claim is mounted.
FILES = '/files'

#: Where syncthing's `Stuff` folder appears under the root.
STUFF_MOUNT = f'{FILES}/stuff'

#: The claim of the server's own files, in GiB: they run to about 1.1 GiB.
_FILES_SIZE = 5


class WebDav(Component, pulumi_type='kluster:apps:WebDav'):
    """The WebDAV server's namespace, its claims, its Deployment and Service, and what its exposure derives.

    `exposure` is its row of the census, `image` the pin it runs, `writer_key`
    the namespace's sealed writer key as the program read it, `spot_restore`
    the images its claim's weekly drill runs, and `fronts` what the program
    read for `expose`. The providers arrive in `opts`: the Kubernetes provider
    for the cluster's objects and the Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    files: Claim
    stuff: NasClaim
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        writer_key: Ciphertext,
        spot_restore: SpotRestoreImages,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the
        # claims take the plain name, and wait for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.stuff = nas_claim(
            f'{name}-stuff', 'stuff', f'{SYNC}/Stuff', namespace=NAME, read_only=False, opts=in_namespace
        )
        self.files = claim(
            f'{name}-files',
            'files',
            _FILES_SIZE,
            backed(conventions.STANDARD, writer_key, databases=(), images=spot_restore),
            namespace=NAME,
            uid=USER,
            constraints=self.constraints & self.stuff.constraints,
            opts=in_namespace,
        )

        # Probed at dufs's own health path, which answers before any file is read.
        health = k8s.core.v1.HTTPGetActionArgs(path='/__dufs__/health', port='http')
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(
                        labels=dict(LABELS), annotations=dict(self.files.pod_annotations)
                    ),
                    spec=k8s.core.v1.PodSpecArgs(
                        # It speaks HTTP to its clients alone, and never Kubernetes.
                        automount_service_account_token=False,
                        **self.files.constraints.pod_fields(),
                        security_context=restricted_pod(USER, fs_group=USER),
                        containers=[
                            k8s.core.v1.ContainerArgs(
                                name=NAME,
                                image=str(image),
                                args=[f'--port={PORT}', '--allow-all', FILES],
                                ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                                readiness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=10),
                                liveness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=60),
                                resources=_RESOURCES.requirements(),
                                security_context=restricted_container(read_only=False),
                                volume_mounts=[
                                    k8s.core.v1.VolumeMountArgs(name='files', mount_path=FILES),
                                    k8s.core.v1.VolumeMountArgs(name='stuff', mount_path=STUFF_MOUNT),
                                ],
                            )
                        ],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='files',
                                persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                                    claim_name=self.files.claim.metadata.name
                                ),
                            ),
                            k8s.core.v1.VolumeArgs(
                                name='stuff',
                                persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                                    claim_name=self.stuff.claim.metadata.name
                                ),
                            ),
                        ],
                    ),
                ),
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
