"""The node check: `internet-gw`'s answer, given from the home site, to a health check of a cloud node.

The node check is one HTTP request at a cloud node's own address, on the
Gateways' `http` port (`conventions.GATEWAY_PORTS`), at
`conventions.NODE_CHECK_PATH`, for the balancer to ask of each cloud node
(physical.md §1 holds what each backend set checks). The request arrives at the node's address on a
Gateway port, so the datapath hands it up the host's stack to that node's
Envoy (physical.md §2, "Service ports"), which matches it by the route here
and forwards it to the responder, held at the home site, through the tunnel
KubeSpan carries, as it forwards every request to a pod there. A `200`
therefore says three things, all of them the node's: its Gateway answers,
its datapath forwards, and its path to the home site carries the request and
the reply. It reads no application and no Service of one.

In the Gateways' namespace:

-   **The responder**, the stock static server, configured to answer every
    request with `200` and to write no line per request. It is held at the
    home site with its reason beside it: it is the far end of what the check
    measures.
-   **Its Service**, which the route forwards to.
-   **Its policy**, which admits `INGRESS_ENTITY`, the identity what a
    Gateway forwards arrives with, on the server's port, and no one else.
    The namespace imposes no default-deny of its own, so the policy does.
-   **The route**, on `internet-gw`'s HTTP listener alone, matching the path
    exactly. The redirect off plain HTTP on the same listener matches every
    path, and the Gateway API ranks an exact path ahead of any prefix, so
    this one path is the node check's and every other is the redirect's.

They are a component beside the Gateways rather than inside them because the
responder is a held pod: it runs at the held class, which the API server
refuses a pod for until the class exists, and `k8s-base` declares the class
behind Cilium, the Gateways included.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.cilium.gateways import HTTP_LISTENER
from kluster.lib.k8s import (
    INGRESS_ENTITY,
    Cpu,
    Measured,
    Memory,
    NodeClass,
    Resources,
    Start,
    at_home,
    immutable_config_map,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('NodeCheck',)

#: The responder's name, which its Deployment, Service, policy and route
#: carry, and its pods' labels.
_NAME = 'node-check'
_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': _NAME}

#: The unprivileged image's port.
_PORT = 8080

#: The server's configuration, under the file the image's `nginx.conf`
#: includes from `conf.d`, where the image's own default server is replaced.
#: The server keeps its pid and temporary files under `/tmp`.
_CONF = 'default.conf'
_CONF_DIR = '/etc/nginx/conf.d'
_TMP = '/tmp'
_CONFIGURATION = f"""\
# The node check's responder: every request answered `200`, and no line
# written per request, since a health check asks several times a second.
server {{
    listen {_PORT};
    access_log off;
    default_type text/plain;

    location / {{
        return 200 "ok";
    }}
}}
"""

#: Where the responder runs: the home site, which the check is the reach to.
_CONSTRAINTS = at_home(
    "the node check's far end: a cloud node's Gateway answers it only across that node's path to the home site"
)

#: What the responder asks for and is held to: one server answering a health
#: check several times a second, each from its configuration alone.
_RESOURCES = Resources(
    Memory(request=16, limit=32),
    Cpu(request=5, limit=50),
    Measured(
        working_set=15.2,
        memory_limit=32,
        cpu=0.0044,
        cpu_limit=50,
        throttled=0.02,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window='2026-12-06 08:17Z to 2026-12-09 08:17Z',
        source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
        start=Start.bounded(
            binary=12.8,
            heap=10.6,
            cpu_limit=50,
            seconds=11,
            nodes=(NodeClass.WORKER,),
            window=600,
            source='the start on the worker at 2026-12-07 01:24Z; its binary nginx and the libraries it links',
        ),
        note='its pods first ran at 2026-12-06 11:27Z, inside the window, so the reading starts there',
    ),
)


class NodeCheck(Component, pulumi_type='kluster:cilium:NodeCheck'):
    """The node check's responder, its Service and policy, and the route on `internet-gw`'s HTTP listener that reaches it.

    `image` is the responder's pin. `after` is what the objects are declared
    behind: Cilium, which installs the Gateways, their namespace and the
    Gateway API's definitions, and the held class the responder runs at,
    stated on the children, since Pulumi does not push a component's own
    `depends_on` down to them.
    """

    def __init__(
        self,
        name: str,
        *,
        image: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))
        metadata = k8s.meta.v1.ObjectMetaArgs(name=_NAME, namespace=conventions.GATEWAY_NAMESPACE)

        # The server reads it at its start.
        self.configuration = immutable_config_map(
            name, namespace=conventions.GATEWAY_NAMESPACE, data={_CONF: _CONFIGURATION}, opts=behind
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=metadata,
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(_LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        automount_service_account_token=False,
                        enable_service_links=False,
                        **_CONSTRAINTS.pod_fields(),
                        security_context=restricted_pod(),
                        containers=[_server(image)],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='config',
                                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.configuration.metadata.name),
                            ),
                            k8s.core.v1.VolumeArgs(name='tmp', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs()),
                        ],
                    ),
                ),
            ),
            opts=behind,
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=metadata,
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(_LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=_PORT, target_port='http', protocol='TCP')],
            ),
            opts=behind,
        )
        self.policy = crds.cilium.v2.CiliumNetworkPolicy(
            name,
            metadata=metadata,
            spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
                description=f"Admit to the node check's responder what a Gateway forwards, on port {_PORT}, alone.",
                endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(
                    match_labels=dict(_LABELS)
                ),
                ingress=[
                    crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                        from_entities=[INGRESS_ENTITY],
                        to_ports=[
                            crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
                                ports=[
                                    crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(
                                        port=str(_PORT), protocol='TCP'
                                    )
                                ]
                            )
                        ],
                    )
                ],
                enable_default_deny=crds.cilium.v2.CiliumNetworkPolicySpecEnableDefaultDenyArgs(
                    ingress=True, egress=False
                ),
            ),
            opts=behind,
        )
        self.route = crds.gateway.v1.HTTPRoute(
            name,
            metadata=metadata,
            spec=crds.gateway.v1.HTTPRouteSpecArgs(
                parent_refs=[
                    crds.gateway.v1.HTTPRouteSpecParentRefsArgs(
                        name=conventions.GATEWAY_INTERNET, section_name=HTTP_LISTENER
                    )
                ],
                rules=[
                    crds.gateway.v1.HTTPRouteSpecRulesArgs(
                        matches=[
                            crds.gateway.v1.HTTPRouteSpecRulesMatchesArgs(
                                path=crds.gateway.v1.HTTPRouteSpecRulesMatchesPathArgs(
                                    type='Exact', value=conventions.NODE_CHECK_PATH
                                )
                            )
                        ],
                        backend_refs=[
                            crds.gateway.v1.HTTPRouteSpecRulesBackendRefsArgs(
                                name=self.service.metadata.name, port=_PORT
                            )
                        ],
                    )
                ],
            ),
            opts=behind,
        )

        self.register_outputs({})


def _server(image: ImagePin) -> k8s.core.v1.ContainerArgs:
    return k8s.core.v1.ContainerArgs(
        name='server',
        image=str(image),
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=_PORT, protocol='TCP')],
        readiness_probe=k8s.core.v1.ProbeArgs(
            http_get=k8s.core.v1.HTTPGetActionArgs(path=conventions.NODE_CHECK_PATH, port='http'), period_seconds=10
        ),
        resources=_RESOURCES.requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='config', mount_path=_CONF_DIR, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='tmp', mount_path=_TMP),
        ],
    )
