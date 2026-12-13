"""syncthing's discovery server, stdiscosrv (rfc-008 §5.3).

A device announces its addresses to the server and looks up the addresses of
the devices it shares folders with, over HTTPS. The server reads each device's
ID from the TLS client certificate the device presents, so it terminates TLS
itself: no proxy may stand between it and the device.

**It is reached at a raw port** ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)):
its exposure is one `Port` on TCP, which `expose` serves at the fronts the row
sets with the allow that admits the world to it. The server listens on the
row's port, which its Services forward to unchanged, so a device dials the
name and the port the row states, `https://<name>:<port>/`, which is what
syncthing's component configures its instance to announce to.

**A device that names it with no port is redirected to that port**: a
`PortRedirect` row answers 443 at the name with a `308` to the port, which the
device follows, method and body kept, and presents its certificate on the
second leg, where the server asks for it. That leg on 443 carries no ID, so
it is the one row by name the server takes. Any other is refused here, since a
Gateway would end the TLS that carries a device's ID, and a `Passthrough` is
no row the cluster can carry (`kluster.components.cilium.gateways.refuse_passthrough`).

**Its certificate is the cluster issuer's, for each name the row is dialed at**
(`kluster.components.apps.exposure.dialed_names`, whose first is the name syncthing's
component announces to): the names its balancer front publishes, held or not,
and the name its home side is rewritten for, each under the primary zone. A
balancer front that publishes none is dialed at its home side's name, which
another row publishes: the discovery server's front is reached at `syncapi`,
which its own redirect publishes and the peer port shares. A device has no ID
of the server's to pin, so it checks the certificate against the public roots,
as it would any HTTPS server's. The server reads the certificate at its start
alone, so Reloader rolls the pod when a renewal rewrites the Secret.

**It admits the world on its port, and the pods that announce to it from
inside the cluster** (`announcers`). A pod that dials the port at an address
one of its Services holds is answered on its own node and reaches the server
as itself rather than as the world; so the world's allow `expose` declares
does not admit it, and the server declares an allow of its own that admits
those pods to its port on TCP alone. Without it, the namespace's default-deny
drops every announcement a pod of the cluster makes.

**The scheduler places it** (`kluster.lib.k8s.UNCONSTRAINED`): it declares
nothing that holds it to a site. Behind a raw port's `Cluster` policy it sees
a device's address only when the balancer hands the connection to the node it
runs on, the forwarding node's address otherwise, and at the LAN VIP the
worker's; a pod of the cluster it sees at the pod's own address. So no address
it saw can be relied on, and a device announces names of its own instead,
which is syncthing's side. The server records the address it saw for each
announced address with no host, so an announcing pod's lookup carries the
pod's address beside its names.

**It keeps nothing worth keeping**: its database is an `emptyDir`, which the
devices' announcements rebuild within minutes (rfc-008 §4.2).

The image is `syncthing/discosrv`, pinned as `versions:image-stdiscosrv`. Its
image config names no user, and its entrypoint drops to `PUID` only when it
starts as root, so the pod states that user's number, as the namespace's
`restricted` level requires, and the entrypoint then runs the server as it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Fronts, declared_constraints, expose
from kluster.components.apps.exposure import dialed_names
from kluster.components.certificates import ISSUER
from kluster.conventions.routes import Exposure, Port, PortRedirect, unwrapped
from kluster.lib.k8s import (
    ApplicationNamespace,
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

__all__ = ('DATABASE', 'LABELS', 'NAME', 'TLS_MOUNT', 'TLS_SECRET', 'USER', 'Announcers', 'Stdiscosrv')

#: The application's name: its namespace, its Deployment and its certificate.
NAME = 'stdiscosrv'

#: The labels its pods carry, which its raw port's Services and allow select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The user and group the server runs as: the image's `PUID` and `PGID`.
USER = 1000

#: The Secret the certificate is issued into, and where the pod mounts it.
TLS_SECRET = f'{NAME}-tls'
TLS_MOUNT = '/tls'

#: The server's database directory, the image's working directory, where an
#: `emptyDir` is mounted: the root filesystem is read-only.
DATABASE = '/var/stdiscosrv'


class Announcers(NamedTuple):
    """The pods of the cluster that announce to the server, as a policy names a peer: their namespace and labels."""

    namespace: str
    labels: Mapping[str, str]


def _discovery(exposure: Exposure) -> Port:
    """The exposure's one raw port, refused unless the server can serve it."""
    if not all(isinstance(unwrapped(row), PortRedirect) for row in exposure.routes):
        raise ValueError(
            "the discovery server reads each device's ID from the device's TLS client certificate, so it is reached "
            'at a raw port, and by name only through a redirect to it: a Gateway would end that TLS on any other '
            'route (Aetf/kluster-ops#723)'
        )
    if len(exposure.ports) != 1:
        raise ValueError(f'the discovery server listens on one port, and its exposure holds {len(exposure.ports)}')
    (row,) = exposure.ports
    if row.transports is not conventions.Transports.TCP:
        raise ValueError(
            f'the discovery server speaks HTTPS over TCP alone, and its port {row.name!r} is on {row.transports.value}'
        )
    if not dialed_names(row):
        raise ValueError(
            f'the discovery port {row.name!r} names no host a device dials it at, and its certificate is for those names'
        )
    return row


def _announcers_allow(
    resource_name: str,
    row: Port,
    announcers: Announcers,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The allow admitting `announcers` to the server's pods on the row's port, on TCP alone."""
    c = crds.cilium.v2
    return c.CiliumNetworkPolicy(
        f'{resource_name}-announcers',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{row.name}-announcers', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=(
                f'Admit the pods that announce from inside the cluster, in {announcers.namespace!r}, '
                f'to the raw port {row.name!r} on TCP alone.'
            ),
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(LABELS)),
            ingress=[
                c.CiliumNetworkPolicySpecIngressArgs(
                    from_endpoints=[
                        c.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                            match_labels={**announcers.labels, 'k8s:io.kubernetes.pod.namespace': announcers.namespace}
                        )
                    ],
                    to_ports=[
                        c.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[c.CiliumNetworkPolicySpecIngressToPortsPortsArgs(port=str(row.port), protocol='TCP')]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )


def _container(image: ImagePin, row: Port) -> k8s.core.v1.ContainerArgs:
    # `/ping` answers 204 once the server serves. The kubelet does not verify
    # the certificate of an HTTPS probe.
    probe = k8s.core.v1.ProbeArgs(
        http_get=k8s.core.v1.HTTPGetActionArgs(path='/ping', port='https', scheme='HTTPS'), period_seconds=30
    )
    return k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        args=[
            f'--listen=:{row.port}',
            f'--cert={TLS_MOUNT}/tls.crt',
            f'--key={TLS_MOUNT}/tls.key',
            f'--db-dir={DATABASE}',
        ],
        ports=[k8s.core.v1.ContainerPortArgs(name='https', container_port=row.port, protocol='TCP')],
        readiness_probe=probe,
        liveness_probe=probe,
        # Its TLS handshakes and its garbage collection come in bursts that a
        # five-minute rate averages away, which the CPU limit lets through: the
        # soak read 1.48 % of its periods throttled at it. Its working set
        # above its resident memory is its database's page cache, under the
        # limit.
        resources=Resources(
            Memory(request=16, limit=64),
            Cpu(request=10, limit=100),
            Measured(
                working_set=17.8,
                memory_limit=64,
                cpu=0.0069,
                cpu_limit=100,
                throttled=1.48,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window='2026-12-06 08:17Z to 2026-12-09 08:17Z',
                source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
                start=Start.bounded(
                    binary=18.8,
                    heap=6.7,
                    cpu_limit=100,
                    seconds=0,
                    nodes=(NodeClass.WORKER,),
                    window=60,
                    source='the start on the worker at 2026-12-06 06:59Z',
                ),
                note=(
                    'its database is an `emptyDir`, so the scheduler places it on any node; no reading covers a '
                    'control plane, where its 100m limit is a twentieth of the two cores'
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='tls', mount_path=TLS_MOUNT, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='database', mount_path=DATABASE),
        ],
    )


class Stdiscosrv(Component, pulumi_type='kluster:apps:Stdiscosrv'):
    """The discovery server's namespace, its certificate, its Deployment, what its exposure derives, and its announcers' allow.

    `exposure` is its row of the census, one raw port on TCP dialed at a name,
    and any redirect to it; `announcers` the pods of the cluster that announce
    to it, which its port admits beside the world; `image` is the pin it runs,
    and `fronts` what the program read for `expose`. The providers arrive in
    `opts`: the Kubernetes provider for the cluster's objects and the
    Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    certificate: crds.cert_manager.v1.Certificate
    deployment: k8s.apps.v1.Deployment

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        announcers: Announcers,
        image: ImagePin,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        row = _discovery(exposure)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name

        self.certificate = crds.cert_manager.v1.Certificate(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=crds.cert_manager.v1.CertificateSpecArgs(
                dns_names=list(dialed_names(row)),
                secret_name=TLS_SECRET,
                issuer_ref=crds.cert_manager.v1.CertificateSpecIssuerRefArgs(
                    name=ISSUER, kind='ClusterIssuer', group='cert-manager.io'
                ),
            ),
            opts=self.child_opts(),
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the certificate's Secret changes:
                # the server reads it at its start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        # It speaks HTTPS to devices alone, and never Kubernetes.
                        automount_service_account_token=False,
                        **self.constraints.pod_fields(),
                        security_context=restricted_pod(USER),
                        containers=[_container(image, row)],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='tls', secret=k8s.core.v1.SecretVolumeSourceArgs(secret_name=TLS_SECRET)
                            ),
                            # The database runs to a few megabytes.
                            k8s.core.v1.VolumeArgs(
                                name='database', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi')
                            ),
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=None,
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )
        _ = _announcers_allow(name, row, announcers, namespace=namespace, opts=self.child_opts())

        self.register_outputs({})
