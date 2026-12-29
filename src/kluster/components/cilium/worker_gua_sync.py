"""Worker IPv6 reconciler and static home delegated-prefix egress deny (`k8s-base`).

Declares the cluster-side objects that keep inbound IPv6 load-balancer
addresses and home delegated-prefix pod egress denial following the worker's
live kernel IPv6 state with zero static prefix pins (cluster-infra.md §2):

-   **Dedicated namespace** (`conventions.WORKER_GUA_SYNC_NAMESPACE`) at
    `PodSecurity.PRIVILEGED`, because the reconciler runs with
    `hostNetwork: true` so read-only `AF_NETLINK` observes the worker's host
    interface IPv6 addresses (including deprecated and tentative addresses).
-   **Static `CiliumClusterwideNetworkPolicy/deny-home-delegated-prefix`**
    selecting all pods (`endpointSelector: {}`), with default-deny off in both
    directions, denying egress to `cidrGroupRef: home-delegated-prefix`.
    `worker-gua-sync` holds zero RBAC permissions on any
    `CiliumClusterwideNetworkPolicy`, so it cannot weaken `baseline`, widen
    selectors, or flip default-deny cluster-wide.
-   **Least-privilege RBAC** scoped by `resourceNames` to Server-Side Apply
    `PATCH` (`verbs: ['get', 'create', 'patch']`, zero `delete`) on
    `CiliumCIDRGroup/home-delegated-prefix` and
    `CiliumLoadBalancerIPPool/worker-v6`, read-only `services` cluster-wide,
    and `get`/`patch` on `Gateway/wan-gw` in `conventions.GATEWAY_NAMESPACE`
    (the isolated Cilium `v1.20.4` LBIPAM `sharingIndex` workaround).
-   **Single-writer ownership**: Pulumi declares neither
    `CiliumCIDRGroup/home-delegated-prefix` nor
    `CiliumLoadBalancerIPPool/worker-v6`, avoiding SSA field contention.
-   **Host-network metrics control**: Cilium ignores `endpointSelector`
    `CiliumNetworkPolicy` rules on `hostNetwork: true` pods, so no
    `CiliumNetworkPolicy` is emitted here; the real controls are binding
    `--listen-host=192.168.70.10` (never the worker's public GUA) and Talos's
    worker-only `NetworkRuleConfig` opening TCP port
    `conventions.WORKER_GUA_SYNC_METRICS_PORT` (`9966`) to `CLUSTER_RANGES`
    alone (declarative/physical.md §2).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.cilium import worker_gua_sync_program
from kluster.lib import templates
from kluster.lib.k8s import (
    Cpu,
    Estimate,
    LooserLevel,
    Memory,
    PodSecurity,
    Resources,
    at_home,
    immutable_config_map,
    namespace,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'EXPORTS',
    'HOME_DENY_POLICY_NAME',
    'HOME_DENY_PREFIX_COUNT',
    'HOME_DENY_READY',
    'HOME_DENY_STALE',
    'JOB',
    'LABELS',
    'LB_READY',
    'NAME',
    'PORT_NAME',
    'PROGRAM',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'RECONCILE_SUCCESS',
    'SCRAPE_ENDPOINT',
    'WorkerGuaSync',
    'args',
    'cluster_role_rules',
    'gateway_role_rules',
)

#: The reconciler's logical/workload name, pod labels, and scrape job name.
NAME = 'worker-gua-sync'
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}
JOB = NAME

#: Name of the static `CiliumClusterwideNetworkPolicy` denying home delegated prefixes.
HOME_DENY_POLICY_NAME = 'deny-home-delegated-prefix'

#: Container port name referenced by the `VMPodScrape` endpoint.
PORT_NAME = 'metrics'

#: Prometheus gauge names exported by `worker_gua_sync_program.py`.
LB_READY = worker_gua_sync_program.METRIC_LB_READY
HOME_DENY_READY = worker_gua_sync_program.METRIC_HOME_DENY_READY
HOME_DENY_STALE = worker_gua_sync_program.METRIC_HOME_DENY_STALE
HOME_DENY_PREFIX_COUNT = worker_gua_sync_program.METRIC_HOME_DENY_PREFIX_COUNT
RECONCILE_SUCCESS = worker_gua_sync_program.METRIC_RECONCILE_SUCCESS

#: Regex matching every metric family exported by `worker-gua-sync`, for `ScrapeJob`.
EXPORTS = '|'.join((LB_READY, HOME_DENY_READY, HOME_DENY_STALE, HOME_DENY_PREFIX_COUNT, RECONCILE_SUCCESS))

#: Where the stdlib-only reconciler program is mounted inside the pod.
PROGRAM_DIR = '/opt/kluster/worker-gua-sync'
PROGRAM_FILE = 'worker_gua_sync_program.py'
PROGRAM = templates.load('kluster.components.cilium', PROGRAM_FILE)

#: Unprivileged UID/GID (`nobody`) and read-only ConfigMap file mode.
_USER = 65534
_PROGRAM_MODE = 0o444

#: `vmagent`'s scrape endpoint for `worker-gua-sync`: rewrites `job` to `JOB`
#: so `ScrapeTargetDown` watches it like every other alert-backed job.
SCRAPE_ENDPOINT: Mapping[str, Any] = {
    'port': PORT_NAME,
    'relabelConfigs': [{'targetLabel': 'job', 'replacement': JOB}],
}

#: Held at the home site because `AF_NETLINK` must observe the homelab worker's
#: host interface addresses directly.
_CONSTRAINTS = at_home(
    "watches the homelab worker's host interface over read-only AF_NETLINK to sync IPv6 LBIPAM and home-prefix deny"
)

#: Same runtime image and footprint class as `monitoring/memory.py`'s `BACKUP_SIZES`:
#: one stdlib-only Python process idling on netlink and serving `/metrics` every 30 s.
_RESOURCES = Resources(
    Memory(request=40, limit=128),
    Cpu(request=10, limit=100),
    Estimate(
        'no reading on this cluster covers it, since the reconciler is new to it. Its memory is the Python '
        'interpreter in the same `oci-sdk` image as `backup-sizes`, about 25 MiB resident, with room for '
        'netlink messages and kube-apiserver JSON replies; its CPU is an idle netlink wait plus a 60-second '
        'reconcile and 30-second `/metrics` scrape, at the 10m request floor'
    ),
)


def cluster_role_rules() -> list[k8s.rbac.v1.PolicyRuleArgs]:
    """Least-privilege cluster-scoped RBAC rules for `worker-gua-sync` (zero CCNP write, zero `delete`)."""
    return [
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=['cilium.io'],
            resources=['ciliumcidrgroups'],
            resource_names=[conventions.HOME_DELEGATED_PREFIX_GROUP],
            verbs=['get', 'create', 'patch'],
        ),
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=['cilium.io'],
            resources=['ciliumloadbalancerippools'],
            resource_names=[conventions.POOL_WORKER_V6],
            verbs=['get', 'create', 'patch'],
        ),
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=[''],
            resources=['services'],
            verbs=['get', 'list', 'watch'],
        ),
    ]


def gateway_role_rules() -> list[k8s.rbac.v1.PolicyRuleArgs]:
    """Least-privilege `Role` rules in `conventions.GATEWAY_NAMESPACE` for `Gateway/wan-gw` SSA bindings."""
    return [
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=['gateway.networking.k8s.io'],
            resources=['gateways'],
            resource_names=[conventions.GATEWAY_WAN],
            verbs=['get', 'patch'],
        ),
    ]


def args() -> list[str]:
    """Command line for `worker_gua_sync_program.py`, driven solely from shared conventions."""
    worker_ipv4 = str(conventions.HOMELAB_NODE_IPV4)
    return [
        'python',
        '-I',
        '-B',
        f'{PROGRAM_DIR}/{PROGRAM_FILE}',
        f'--worker-ipv4={worker_ipv4}',
        f'--worker-mac={conventions.HOMELAB_NODE_MAC}',
        f'--delegated-prefix-len={conventions.DELEGATED_PREFIX_LEN}',
        f'--cidr-group={conventions.HOME_DELEGATED_PREFIX_GROUP}',
        f'--pool-v6={conventions.POOL_WORKER_V6}',
        f'--lb-pool-label={conventions.LB_POOL_LABEL}',
        f'--lb-pool-value={conventions.POOL_WORKER}',
        f'--gateway-namespace={conventions.GATEWAY_NAMESPACE}',
        f'--gateway-name={conventions.GATEWAY_WAN}',
        f'--listen-host={worker_ipv4}',
        f'--port={conventions.WORKER_GUA_SYNC_METRICS_PORT}',
    ]


class WorkerGuaSync(Component, pulumi_type='kluster:cilium:WorkerGuaSync'):
    """The worker IPv6 reconciler, its least-privilege RBAC, and the static `deny-home-delegated-prefix` CCNP.

    `image` is the pinned Python runtime (`versions:image-worker-gua-sync`).
    `after` holds the resources every child waits on: Cilium (which registers
    the CCNP CRD and creates the `gateways` namespace) and the `held`
    `PriorityClass` (`at_home`).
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

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.WORKER_GUA_SYNC_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason=(
                    'runs with hostNetwork: true so read-only AF_NETLINK observes the worker host '
                    'interface IPv6 addresses, including deprecated and tentative addresses'
                ),
            ),
            opts=behind,
        )
        behind_ns = self.child_opts(depends_on=[*after, self.namespace])

        self.service_account = k8s.core.v1.ServiceAccount(
            f'{name}-account',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
                namespace=self.namespace.metadata.name,
            ),
            opts=behind_ns,
        )
        self.cluster_role = k8s.rbac.v1.ClusterRole(
            f'{name}-cluster-role',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME),
            rules=cluster_role_rules(),
            opts=behind,
        )
        self.cluster_role_binding = k8s.rbac.v1.ClusterRoleBinding(
            f'{name}-cluster-role-binding',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME),
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io',
                kind='ClusterRole',
                name=self.cluster_role.metadata.name,
            ),
            subjects=[
                k8s.rbac.v1.SubjectArgs(
                    kind='ServiceAccount',
                    name=conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
                    namespace=self.namespace.metadata.name,
                )
            ],
            opts=self.child_opts(depends_on=[*after, self.service_account, self.cluster_role]),
        )
        self.gateway_role = k8s.rbac.v1.Role(
            f'{name}-gateway-role',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=conventions.GATEWAY_NAMESPACE),
            rules=gateway_role_rules(),
            opts=behind,
        )
        self.gateway_role_binding = k8s.rbac.v1.RoleBinding(
            f'{name}-gateway-role-binding',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=conventions.GATEWAY_NAMESPACE),
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io',
                kind='Role',
                name=self.gateway_role.metadata.name,
            ),
            subjects=[
                k8s.rbac.v1.SubjectArgs(
                    kind='ServiceAccount',
                    name=conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
                    namespace=self.namespace.metadata.name,
                )
            ],
            opts=self.child_opts(depends_on=[*after, self.service_account, self.gateway_role]),
        )

        # Static clusterwide policy referencing the dynamic `CiliumCIDRGroup`.
        # `worker-gua-sync` holds no CCNP RBAC, so policy structure stays immutable in Pulumi.
        self.deny_home_delegated_prefix = crds.cilium.v2.CiliumClusterwideNetworkPolicy(
            f'{name}-{HOME_DENY_POLICY_NAME}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=HOME_DENY_POLICY_NAME),
            spec=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecArgs(
                description=(
                    "Deny every pod egress to the home site's delegated IPv6 prefix(es) tracked in "
                    f'CiliumCIDRGroup/{conventions.HOME_DELEGATED_PREFIX_GROUP}.'
                ),
                endpoint_selector=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEndpointSelectorArgs(),
                egress_deny=[
                    crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEgressDenyArgs(
                        to_cidr_set=[
                            crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEgressDenyToCIDRSetArgs(
                                cidr_group_ref=conventions.HOME_DELEGATED_PREFIX_GROUP
                            )
                        ]
                    )
                ],
                enable_default_deny=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEnableDefaultDenyArgs(
                    egress=False, ingress=False
                ),
            ),
            opts=behind,
        )

        # Immutable ConfigMap with generated name so any program update rolls the Deployment.
        self.program = immutable_config_map(
            f'{name}-program',
            namespace=self.namespace.metadata.name,
            data={PROGRAM_FILE: PROGRAM},
            opts=behind_ns,
        )

        # `Recreate` ensures an old hostNetwork pod releases port 9966 before a replacement binds it.
        self.deployment = k8s.apps.v1.Deployment(
            f'{name}-deployment',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=self.namespace.metadata.name),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        host_network=True,
                        dns_policy='ClusterFirstWithHostNet',
                        enable_service_links=False,
                        service_account_name=conventions.WORKER_GUA_SYNC_SERVICE_ACCOUNT,
                        **_CONSTRAINTS.pod_fields(),
                        security_context=restricted_pod(_USER),
                        containers=[
                            k8s.core.v1.ContainerArgs(
                                name=NAME,
                                image=str(image),
                                command=args(),
                                ports=[
                                    k8s.core.v1.ContainerPortArgs(
                                        name=PORT_NAME,
                                        container_port=conventions.WORKER_GUA_SYNC_METRICS_PORT,
                                        protocol='TCP',
                                    )
                                ],
                                resources=_RESOURCES.requirements(),
                                security_context=restricted_container(),
                                volume_mounts=[
                                    k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True)
                                ],
                            )
                        ],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='program',
                                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(
                                    name=self.program.metadata.name, default_mode=_PROGRAM_MODE
                                ),
                            )
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(
                depends_on=[*after, self.program, self.cluster_role_binding, self.gateway_role_binding]
            ),
        )

        self.register_outputs({})
