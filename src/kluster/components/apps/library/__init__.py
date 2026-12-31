"""The media library, shared read-only over WebDAV with people outside the home (declarative/workloads.md §4).

A WebDAV server over whole directories of the NAS, its roots (`ROOTS`), which
a browser lists as well. It has no state and no claim but theirs, and it runs
at the home site, which alone reaches the export (`nas_claim`).

**It shares everything under a root and nothing beside one.** Each root is a
claim of its own, mounted whole under `SERVED`, and the server serves that
directory. So a directory that appears under a root is shared with no change
here, and the rest of the NAS is not in the container. A link is followed
inside the container alone: one that leads anywhere but into a root leads to
nothing there, and the server answers none that leaves `SERVED`.

**Nothing is written through it, twice over.** The server is given no
`--allow-*` flag, without which it refuses every method that writes, the
download of a directory as an archive and a search; and each root is mounted
read-only, from its volume on.

**A name that begins with a dot is left out of every listing, and answered**
to a client that asks for it by its path: `--hidden` acts where the server
builds a listing alone. It keeps a copy of the library from taking a file that
is still waiting to be named.

**The gate is all that guards it.** The server checks no credential: its route
asks the portal for HTTP Basic, and admits whom the portal's table names for
its host (`kluster.components.apps.authelia.ADMISSIONS`), an entry the portal
refuses to stand beside a row with no gate. Nothing else reaches the pod, since
the namespace's default-deny admits what the Gateways forward and the
namespace's own pods, of which it is the one, and its own node, which the agent
admits whatever a policy says. It serves plain HTTP to the Gateway, which
terminates TLS for the name.

The image is `sigoden/dufs`, by the pin the program hands it. Its image config
names no user, so the pod states a numeric one, `USER`; what it reads on the
NAS it reads as the export's anonymous user (`conventions.NAS_EXPORT`).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps import Backend, declared_constraints, expose
from kluster.components.apps.pod import pod
from kluster.components.apps.storage import NasClaim, nas_claim
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import Exposure
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    application_namespace,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('LABELS', 'NAME', 'PORT', 'ROOTS', 'SERVED', 'USER', 'Library')

#: The application's name: its namespace, its Deployment and its Service. It is
#: the key of its row of `conventions.routes.EXPOSURES` too, by which the front
#: door's readings find a route that holds a request open.
NAME = 'library'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: What is shared: each root's name, the directory a person sees at the top, and
#: the path under the export it is. **A row shares everything under its path**,
#: what is put there later included, with everyone the portal admits, so what is
#: there is looked at before the row is added (operations.md §10.6). A path that
#: is not on the NAS stops the new pod at its mount, with the old one serving.
ROOTS: Mapping[str, str] = MappingProxyType({'media': 'Media'})

#: The directory the server serves, which holds each root under its name.
SERVED = '/shared'

#: The port the server listens on, which its Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 5000

#: The user and group the server runs as. It writes nothing and reads nothing
#: of its image's, so any user that is not root serves.
USER = 1000

_RESOURCES = Resources(
    Memory(request=4, limit=128),
    Cpu(request=10, limit=500),
    Estimate(
        'no reading covers four readers of files of tens of GB. The pinned image, run beside the cluster under these '
        'limits, answered four readers at their full rate, at the 14 MB/s the home uplink carries between them on 0.02 '
        'cores and at four times that on 0.09, with 3 % of its CPU periods throttled or fewer. Its own memory peaked at '
        '3 MiB. A default `rclone copy` opens sixteen connections, four files at a time and four streams to each large '
        'one: at sixteen its working set peaked at 76 MiB, 61 of it socket buffers, and at 32 at 114, with the uplink '
        'still full and no kill. Page cache is reclaimed and mostly outside the working set; a working set near the '
        'threshold is socket buffers, so many connections at once. An NFS mount and a client at a distance were not in that run, and the first long copy is the reading that '
        'replaces this'
    ),
)


class Library(Component, pulumi_type='kluster:apps:Library'):
    """The library's namespace, a read-only claim for each root, its Deployment and Service, and what its exposure derives.

    `exposure` is its row of the census, `image` the pin it runs, and `fronts`
    what the program read for `expose`. The providers arrive in `opts`: the
    Kubernetes provider for the cluster's objects and the Cloudflare one for
    its records. A root with an empty path is refused: that is the export
    itself, everything on the NAS.
    """

    namespace: ApplicationNamespace
    roots: Mapping[str, NasClaim]
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        if whole := [root for root, path in ROOTS.items() if not path]:
            raise ValueError(f'{name}: the roots {whole} name no path, which would share the whole of the NAS')
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the
        # claims take the plain name, and wait for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.roots = MappingProxyType(
            {
                root: nas_claim(f'{name}-{root}', root, path, namespace=NAME, read_only=True, opts=in_namespace)
                for root, path in ROOTS.items()
            }
        )

        # Probed at dufs's own health path, which answers before any file is read.
        health = k8s.core.v1.HTTPGetActionArgs(path='/__dufs__/health', port='http')
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=pod(
                    self.constraints,
                    labels=LABELS,
                    containers=[
                        k8s.core.v1.ContainerArgs(
                            name=NAME,
                            image=str(image),
                            args=[f'--port={PORT}', '--hidden=.*', SERVED],
                            ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                            readiness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=10),
                            liveness_probe=k8s.core.v1.ProbeArgs(http_get=health, period_seconds=60),
                            resources=_RESOURCES.requirements(),
                            security_context=restricted_container(),
                            volume_mounts=[
                                k8s.core.v1.VolumeMountArgs(name=root, mount_path=f'{SERVED}/{root}')
                                for root in self.roots
                            ],
                        )
                    ],
                    volumes=self.roots,
                    user=USER,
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
