"""The memory service: a remote MCP server over the operator's notes for agents on the NAS, which every agent surface reads and writes.

One pod runs this package's two other modules, which are a program of their
own: `store` keeps the directory, which says which paths are notes, how one is
changed, what its front matter must hold, what the index leads to, and the
search; `server` is the MCP
server over it, the tools, the token check and the health answer. Neither
imports anything of `kluster`: the component renders both files into one
ConfigMap (`PROGRAM`), and the image is the runtime alone, the interpreter with
FastMCP and PyYAML (framework/ci.md §4), pinned as `versions:image-memhub`.

**It is a resource server** (declarative/workloads.md §4). A caller presents a
token the portal issued, and the server's own check of it is what admits a
call. Its route carries no gate, and what a token must be for, its address, is
`conventions.sso.audience` of its row, which refuses a gated row and one in a
second zone. The route admits the MCP endpoint and the metadata document the
`401` challenge names (`PATHS`) and no other path, so what the health answer
says, whether the NAS answers, is the kubelet's to read and nobody's outside.

**It reaches one directory of the NAS** (`NOTES`), mounted alone, so the rest
of the vault and of the export is outside the mount. The directory holds the
rules every surface loads first (`RULES`), the memories, and the notes other
agents keep there. Whoever the service admits reads and writes them all, the
rules among them, and deletes any but the index and the rules' own file. The
service runs at the home site, as every pod that mounts the export does. The
export squashes every client, so what the pod writes is the anonymous user's
whatever it runs as; it runs as the owner's number (`USER`), so that the
worker's own checks of who owns a file agree with the server's.

**One server at a time, but for a moment.** A change of a note is a
compare-and-swap that is exact within one process, so a rollout stops the old
pod before it starts the new one, and waits for the calls the old one has in
hand (`GRACE_PERIOD`). A pod deleted or evicted is replaced at once, while it
ends the calls it has in hand, so for at most `store.DEADLINE` a change in each
may compare without the other, as a change here and one syncthing brings may at
any time.

**While the NAS is away** a call answers that the directory did not, the
health answer fails, and the pod turns unready, so the route answers `503`. No
probe restarts the pod: a new one could not mount the directory either.

**It dials the portal and nothing else.** It reads the portal's published keys
at the issuer's name, which its pod carries at the issuer's addresses, the
`lan` Gateway's (`kluster.components.apps.issuer_aliases`). Its egress rule
names the portal's pods and their port, not those addresses: Cilium hands what
a pod sends to a Gateway's address to Envoy before it reads the pod's policy
([`bpf_lxc.c` L1482-1488](https://github.com/cilium/cilium/blob/v1.20.4/bpf/bpf_lxc.c#L1482-L1488)),
and Envoy, for a pod of its own node, holds the pod's policy
([`bpf_metadata.cc` L482-505](https://github.com/cilium/proxy/blob/8c73b2816bc8239e27f1fd53b271884688137459/cilium/bpf_metadata.cc#L482-L505))
against the backend it picked, by that backend's identity and port
([`network_filter.cc` L205-243](https://github.com/cilium/proxy/blob/8c73b2816bc8239e27f1fd53b271884688137459/cilium/network_filter.cc#L205-L243)).
A rule for the addresses would cut the service off, and this one leaves every
other name of that Gateway closed to it. It resolves no name, so the rule
carries no allow to the cluster's DNS. It dials the portal at its first token
and not at its start, so its start waits for nothing.

It holds no credential: the keys it verifies with are public, the pod carries
no service account token, and no Secret is mounted.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, Fronts, declared_constraints, expose, issuer_aliases
from kluster.components.apps.exposure import PORTAL
from kluster.components.apps.memhub.store import DEADLINE
from kluster.components.apps.storage import NasClaim, nas_claim
from kluster.conventions.routes import Exposure
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'DIRECTORY',
    'GRACE_PERIOD',
    'HEALTH_PATH',
    'LABELS',
    'NAME',
    'NOTES',
    'PATHS',
    'PORT',
    'PROGRAM',
    'RULES',
    'USER',
    'Memhub',
)

#: The application's name: its namespace, its Deployment and its Service, and
#: the key of its exposure, which the connectors' census names it by.
NAME = conventions.sso.MEMORY_APPLICATION

#: The labels its pod carries, which its Service and its policy select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the server listens on, which its Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 8080

#: The user and group the server runs as: the notes' owner, the anonymous user
#: the export writes as (`conventions.NAS_EXPORT`). The image names none.
USER = 1000

#: The path under the export of the directory of notes, the one path of the NAS
#: the pod is given; and the path under it of the operator's rules, which
#: `bootstrap` hands every surface first.
NOTES = 'Sync/Notes/Claude'
RULES = 'global/GLOBAL.md'

#: Where the directory is mounted.
DIRECTORY = '/memory'

#: What the route admits: the MCP endpoint, and the document that says who
#: issues its tokens, whose address the `401` challenge gives and which is made
#: of the endpoint's (RFC 9728 §3.1). The row of
#: `conventions.routes.EXPOSURES` names both.
PATHS = (conventions.sso.MCP_PATH, f'/.well-known/oauth-protected-resource{conventions.sso.MCP_PATH}')

#: Where the kubelet asks whether the directory answers (`server.HEALTH_PATH`,
#: which this module cannot import: the server needs FastMCP).
HEALTH_PATH = '/healthz'

#: The program: this package's two modules that make it, as the ConfigMap holds
#: them.
PROGRAM: Mapping[str, str] = {file: templates.load(__name__, file) for file in ('server.py', 'store.py')}

#: The package the program runs as, `server.py` importing `store.py` from
#: beside it, and the directory the package is in. The interpreter finds it
#: from there, the container's working directory, which holds nothing else.
_PACKAGE = 'memhub'
_ROOT = '/opt/kluster'

#: How long the server keeps a connection that carries no request before it
#: closes it: longer than the Gateways' Envoy does
#: (`conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT`), so Envoy closes first, and
#: sends no call down a connection the server is closing. The margin is the
#: portal's, for the reason the portal's gives
#: (`kluster.components.apps.authelia`).
_KEEP_ALIVE = conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT + dt.timedelta(seconds=15)

#: How long a health answer may take, in seconds, before the kubelet counts it
#: as a failure: past the deadline the server gives the directory, so the
#: server's own answer arrives.
_HEALTH_TIMEOUT = DEADLINE + 5

#: How long a stop may take, in seconds, before the pod is killed: the 25 the
#: server waits for the calls in hand (`server.GRACE`), and room for its exit.
GRACE_PERIOD = 2 * DEADLINE + 15

#: The service's resources, an estimate until it has run here.
_RESOURCES = Resources(
    Memory(request=96, limit=384),
    Cpu(request=10, limit=1000),
    Estimate(
        'the service has run on neither cluster. The program, run beside the cluster on the pinned release of FastMCP '
        'over 200 notes of 5 KiB each, held 87 MiB once it answered, 66 of it anonymous, and peaked at 100 MiB under '
        'sixteen calls at once; its start took 2 s of CPU, the import of FastMCP all but the whole of it, and a call '
        '20 ms. The CPU limit is a start in a few seconds'
    ),
)


def _audience(exposure: Exposure) -> str:
    """What a token for the service is for, refused where the row is no resource server's or admits another path than `PATHS`."""
    paths = conventions.sso.resource_row(exposure).paths
    if set(paths) != set(PATHS):
        raise ValueError(
            f'the memory service is reached at {", ".join(PATHS)} alone, and its route admits '
            f'{", ".join(paths) or "every path, its health answer among them"}'
        )
    return conventions.sso.audience(exposure)


def _container(image: ImagePin, *, issuer: conventions.sso.Issuer, audience: str) -> k8s.core.v1.ContainerArgs:
    return k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        command=[
            # The interpreter reads no environment variable and no user site,
            # and writes no bytecode to the read-only root. `-I` would leave
            # the working directory off its path too, where the package is.
            'python',
            '-E',
            '-s',
            '-B',
            '-m',
            f'{_PACKAGE}.server',
            f'--directory={DIRECTORY}',
            f'--rules={RULES}',
            f'--issuer={issuer.url}',
            f'--audience={audience}',
            f'--port={PORT}',
            f'--keep-alive={_KEEP_ALIVE // dt.timedelta(seconds=1)}',
        ],
        working_dir=_ROOT,
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
        # Readiness alone: a failure is the NAS's, which a restart does not
        # bring back.
        readiness_probe=k8s.core.v1.ProbeArgs(
            http_get=k8s.core.v1.HTTPGetActionArgs(path=HEALTH_PATH, port='http'),
            period_seconds=10,
            timeout_seconds=_HEALTH_TIMEOUT,
        ),
        resources=_RESOURCES.requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='notes', mount_path=DIRECTORY),
            k8s.core.v1.VolumeMountArgs(name='program', mount_path=f'{_ROOT}/{_PACKAGE}', read_only=True),
        ],
    )


def _portal_allow(
    resource_name: str,
    portal: conventions.PolicyPeer,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The service's one egress rule: the portal's pods, on the port they listen on, and nothing else, no DNS among it."""
    c = crds.cilium.v2
    return c.CiliumNetworkPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name='portal', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=(
                f"Let the memory service out to the portal's pods on {PORTAL.port}/TCP, through the Gateway its "
                'issuer is served at, and nowhere else.'
            ),
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(LABELS)),
            egress=[
                c.CiliumNetworkPolicySpecEgressArgs(
                    to_endpoints=[c.CiliumNetworkPolicySpecEgressToEndpointsArgs(match_labels=portal.selector)],
                    to_ports=[
                        c.CiliumNetworkPolicySpecEgressToPortsArgs(
                            ports=[
                                c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port=str(PORTAL.port), protocol='TCP')
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )


class Memhub(Component, pulumi_type='kluster:apps:Memhub'):
    """The memory service's namespace, its directory on the NAS, its program, its Deployment and Service, its egress rule, and what its exposure derives.

    `exposure` is its row of the route census, one ungated route in the
    primary zone alone that admits `PATHS`; `issuer` is the portal's issuer,
    whose tokens it takes and whose name its pod reaches at the issuer's
    addresses, and `portal` the pods that serve it; `image` is the runtime's
    pin, and `fronts` what the program read for `expose`. The providers arrive
    in `opts`: the Kubernetes provider for the cluster's objects and the
    Cloudflare one for its record.
    """

    namespace: ApplicationNamespace
    notes: NasClaim
    program: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    policy: crds.cilium.v2.CiliumNetworkPolicy

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        issuer: conventions.sso.Issuer,
        portal: conventions.PolicyPeer,
        image: ImagePin,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        audience = _audience(exposure)
        if not issuer.addresses:
            raise ValueError(
                f'the issuer {issuer.url!r} has no address in the cluster, and the memory service resolves no name'
            )
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAME, opts=self.child_opts())
        # Read off the namespace, so each object in it waits for it; the claim
        # takes the plain name, and waits for the namespace through opts.
        namespace = self.namespace.namespace.metadata.name

        self.notes = nas_claim(
            f'{name}-notes',
            'notes',
            NOTES,
            namespace=NAME,
            read_only=False,
            opts=self.child_opts(depends_on=[self.namespace.namespace]),
        )
        self.constraints = declared_constraints(exposure, self.namespace) & self.notes.constraints
        self.program = immutable_config_map(
            f'{name}-program', namespace=namespace, data=PROGRAM, opts=self.child_opts()
        )

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # A rollout runs no two servers over the directory, which would
                # each compare and change a note without the other.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        # It speaks HTTP to its callers and the portal, and
                        # never Kubernetes.
                        automount_service_account_token=False,
                        enable_service_links=False,
                        termination_grace_period_seconds=GRACE_PERIOD,
                        host_aliases=issuer_aliases(issuer),
                        **self.constraints.pod_fields(),
                        security_context=restricted_pod(USER),
                        containers=[_container(image, issuer=issuer, audience=audience)],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='notes',
                                persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                                    claim_name=self.notes.claim.metadata.name
                                ),
                            ),
                            k8s.core.v1.VolumeArgs(
                                name='program',
                                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.program.metadata.name),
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
        self.policy = _portal_allow(f'{name}-portal', portal, namespace=namespace, opts=self.child_opts())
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
