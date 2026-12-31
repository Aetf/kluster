"""The device relay: the backend of an exposure that names a device, a machine at home that answers in place of pods (rfc-008 §4.1).

A device is outside the cluster, and a Gateway's Envoy forwards to pods
alone, so the routes of its exposure forward to a relay instead: one `socat`
pod, which takes each connection the routes' Service hands it and opens one
to the device's address and port (`conventions.routes.Device`). It forwards
at L4, so an upgrade to a socket passes, and the `X-Forwarded-For` Envoy sets
arrives at the device untouched (declarative/workloads.md §4).

**It is held at the home site.** The device is on a home network, which no cloud
node has a route to, so the application base holds the pod at the home site
from the exposure's device and from the namespace's reach to it
(`kluster.components.apps.declared_constraints`). Its connection leaves
masqueraded to the worker's own address, which the allow from the cluster
zone toward the home networks already admits (physical/gateway.md §4.2).

**Its namespace is named after the exposure's key in
`conventions.routes.EXPOSURES`**, which the component is constructed under:
the front door's readings find a route that holds a request open by the
namespace of the Service it forwards to, read as that key
(`kluster.lib.monitoring.readings.HELD_OPEN`).

**What reaches the pod, and what it reaches, are the device alone.** The
namespace's default-deny admits the `ingress` entity, what a Gateway's Envoy
forwards, and the namespace's own pods, of which the relay is the one
(`kluster.lib.k8s.application_namespace`). The device's address and port are
the namespace's reach, carved out of the egress block every application
namespace carries, and the relay's own policy lets its pod out to that
address on that port and nowhere else: its one egress rule switches the pod
to default-deny on egress, which keeps it off the internet and off the rest
of the cluster. The relay dials an address, never a name, so the policy
carries no allow to the cluster's DNS.

The image is `alpine/socat`, pinned as `versions:image-device-relay`, whose
entrypoint is `socat`, so the container's arguments are its two addresses. Its
image config names no user, so the pod states a numeric one, `USER`.
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, declared_constraints, expose
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions import Transports
from kluster.conventions.routes import Device, Exposure
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Reach,
    Resources,
    application_namespace,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('LABELS', 'PORT', 'SELF_SIGNED_NETWORKS', 'USER', 'DeviceRelay', 'dialed')

#: The name of the relay's Deployment, its Service and its policy, in the
#: namespace of the exposure's key.
_RELAY = 'relay'

#: The labels the relay's pod carries, which its Service and its policy select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': 'device-relay'}

#: The port the relay listens on, which its Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 8080

#: The user and group the relay runs as. The image holds nothing the relay
#: writes, so any user that is not root serves.
USER = 65532

#: The home networks a device the relay dials unverified may sit on: those
#: threat-model.md §2.9 trusts at the network layer, where a host that claims
#: the device's address is no in-scope actor (`dialed`).
SELF_SIGNED_NETWORKS: tuple[conventions.SiteNetwork, ...] = (conventions.SERVER_LAN, conventions.CONTAINER_VLAN)

_RESOURCES = Resources(
    Memory(request=16, limit=64),
    Cpu(request=10, limit=250),
    Estimate(
        'the relay has run on neither cluster: the legacy one reaches each device by another path, so no '
        'reading of a relay exists. The figures bound one `socat` listening and a child for each connection '
        'it forwards, and the soak of the wave that lands the first relay is their reading'
    ),
)


def _device(name: str, exposure: Exposure) -> Device:
    """The device the exposure names, refused where there is none to relay to, or where its unverified dial is no accepted residual.

    A device with `self_signed` is dialed with its certificate unverified,
    and the residual is accepted on the networks of `SELF_SIGNED_NETWORKS`
    alone (`dialed`): elsewhere, a host that claims the device's address is
    handed every session the relay carries.
    """
    device = exposure.device
    if device is None:
        raise ValueError(f'{name}: the exposure names no device, and a relay forwards to one')
    if device.self_signed and not any(device.address in network.v4 for network in SELF_SIGNED_NETWORKS):
        trusted = ', '.join(network.name for network in SELF_SIGNED_NETWORKS)
        raise ValueError(
            f'{name}: the device at {device.address} serves a certificate of its own, which the relay dials '
            f'unverified, and it is on none of the networks the threat model trusts at the network layer '
            f'({trusted}), so whatever claims its address there is handed every session the relay carries'
        )
    return device


def dialed(device: Device) -> str:
    """The `socat` address the relay opens to `device` for each connection it takes: TLS where the device serves its own certificate, plain TCP otherwise.

    **A device with `self_signed` is dialed over TLS with its certificate
    unverified** (`verify=0`), and with no server name, since the dial names
    an address (`no-sni`). That is a residual of credentials.md §5.2 row 8,
    the installation dialing a device's own certificate: the device chooses
    it, and no anchor of the installation's covers it. Whatever answers at the
    device's address on its port is handed the session the relay carries, a
    client's request whose TLS ended at a Gateway. What can answer is what
    stands on the dial's path, and each stretch of it fails a clause of
    threat-model.md §4:

    -   **The worker.** What answers there holds the node's network, and
        with it the hop on which Envoy hands the relay plain HTTP: it holds
        the session already, which fails the second clause.
    -   **The cluster VLAN.** Its members beside the worker are the homelab
        host's leg and the gateway (physical/homelab-host.md §2). The host's
        bridge carries every frame the worker sends, and the host holds the
        worker's disk and memory: the second clause.
    -   **The gateway**, which routes the dial. It runs the home's resolvers
        (declarative/dns.md §4) and holds a leaf for each zone's wildcard
        under the public roots (credentials.md §5.4), so it can serve a
        route's name to a home client itself: the second clause.
    -   **The device's own network**: a host there that claims the device's
        address. On a network threat-model.md §2.9 trusts at the network
        layer, that host is no in-scope actor: the first clause.

    So the residual is accepted for a device on such a network
    (`SELF_SIGNED_NETWORKS`), and the relay refuses a self-signed device
    anywhere else, where that last answerer passes the first two clauses.
    """
    target = f'{device.address}:{device.port}'
    if device.self_signed:
        return f'OPENSSL:{target},verify=0,no-sni'
    return f'TCP4:{target}'


class DeviceRelay(Component, pulumi_type='kluster:apps:DeviceRelay'):
    """The relay of an exposure that names a device: its namespace, the pod and its Service, its policy, and what the exposure derives.

    `name` is the exposure's key in `conventions.routes.EXPOSURES`, which
    names the namespace; `exposure` is that row, route rows and a device,
    and one without a device is refused before anything is registered.
    `image` is the pin it runs, and `fronts` what the program read for
    `expose`. The providers arrive in `opts`: the Kubernetes provider for the
    cluster's objects and the Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    policy: crds.cilium.v2.CiliumNetworkPolicy

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        device = _device(name, exposure)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(
            f'{name}-namespace',
            name=name,
            reaches=[
                Reach(
                    address=device.address,
                    port=device.port,
                    transports=Transports.TCP,
                    reason='the device the relay forwards the routes of its exposure to',
                )
            ],
            opts=self.child_opts(),
        )
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_RELAY, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        # It forwards bytes alone, and never speaks to Kubernetes.
                        automount_service_account_token=False,
                        **self.constraints.pod_fields(),
                        security_context=restricted_pod(USER),
                        containers=[
                            k8s.core.v1.ContainerArgs(
                                name=_RELAY,
                                image=str(image),
                                # A child for each connection, so one held open
                                # does not stop the next. No probe: the
                                # listener is the process, which exits with it,
                                # and a probe's connection would be one more
                                # dial of the device.
                                args=[f'TCP4-LISTEN:{PORT},fork,reuseaddr', dialed(device)],
                                ports=[k8s.core.v1.ContainerPortArgs(name=_RELAY, container_port=PORT, protocol='TCP')],
                                resources=_RESOURCES.requirements(),
                                security_context=restricted_container(),
                            )
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_RELAY, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                # The relay listens on IPv4 alone, so its Service is one.
                ip_family_policy='SingleStack',
                ip_families=['IPv4'],
                ports=[k8s.core.v1.ServicePortArgs(name=_RELAY, port=PORT, target_port=_RELAY, protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        c = crds.cilium.v2
        self.policy = c.CiliumNetworkPolicy(
            f'{name}-relay',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_RELAY, namespace=namespace),
            spec=c.CiliumNetworkPolicySpecArgs(
                description=f'Let the relay out to the device at {device.address} on {device.port}/TCP, and nowhere else.',
                endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(LABELS)),
                egress=[
                    c.CiliumNetworkPolicySpecEgressArgs(
                        to_cidr=[f'{device.address}/32'],
                        to_ports=[
                            c.CiliumNetworkPolicySpecEgressToPortsArgs(
                                ports=[
                                    c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(
                                        port=str(device.port), protocol='TCP'
                                    )
                                ]
                            )
                        ],
                    )
                ],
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
