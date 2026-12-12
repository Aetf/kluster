"""The log store: one VictoriaLogs, a `VLSingle` of the operator the stack chart installs, keeping each line it is sent for a month.

**The store** is a free pod on a `local-path` claim of `SIZE_GIB`, as the
metrics stores are (`stores`): the claim binds on the node the store is first
placed on and keeps it there, at the held priority, and the pod writes in
the blockio class `conventions.ETCD_DISK_WRITER`, which caps what it writes
to the disk etcd shares where that node is a control plane
(cluster/nodes.md §1.2). It keeps each line for `RETENTION`, the recent
metrics store's retention, so a line is readable for as long as the
full-resolution series beside it are.

**Retention is two bounds**, the period and the disk the store may take,
`max_disk_bytes`, which the store's own retention holds because `local-path`
does not hold a claim to its size (cluster/storage.md §3.1). The bound is
derived from the claim's size, leaving the share of it free that
VictoriaLogs asks for (`FREE_SHARE`), so the two cannot part. VictoriaLogs
drops its oldest per-day partition past either bound, but keeps its two
newest days whatever they take (`docs/victorialogs/README.md` L187-189 at
v1.55.0), so the disk bound holds only while two days' lines fit in it, and
the free share is what takes a burst past it. Its other form of the
bound, a percentage of the filesystem, would read the node's whole partition
that every `local-path` claim shares, not the claim.

**Who reaches its port** is a policy of its own (`policy_spec`): the scraper,
the namespace's log agents, and every other node, which is how an API server
on another node arrives with a reader's request through its service proxy.
Every other pod is refused, the other pods of the monitoring namespace among
them. The store's own node is the one peer no policy decides: Cilium admits
it whatever the policies say (`kluster.lib.k8s.application_namespace`),
which is how the kubelet's probes, and an API server on that node, arrive.

**An API server arrives as its node**, `REMOTE_NODE_ENTITY`, and not as the
`kube-apiserver` identity. Under the cluster's tunnel routing
(`components.cilium`) its request to a pod leaves its control plane from the
node's address in the pod range, which Cilium identifies as its node, while
the `kube-apiserver` identity is given only to the addresses that back the
`default/kubernetes` Service, the control planes' addresses in the cloud
network
([`apiserver_watcher.go` L36-76](https://github.com/cilium/cilium/blob/v1.20.4/pkg/ipcache/cell/apiserver_watcher.go#L36-L76)).
So every process in another node's host network namespace reaches the port,
which is accepted under threat-model.md §4 on its second clause: such a
process already holds its node. Nothing narrower exists without a change to Cilium's configuration: a rule
that selects one node by its labels needs `enable-node-selector-labels`, and
one that selects it by its address needs `policy-cidr-match-mode`, and the
cilium component leaves both at their defaults, off
([`layer3.rst` L354-357 and L466-468](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/security/policy/layer3.rst#L354-L357)).

**Its scrape** is the one the operator declares for a `VLSingle`, at the
store's Service, under a stated job (`LOG_STORE_JOB`).

**It is backed up nowhere.** What it holds is a diagnostic's keep: a store
whose node is lost stays pending until its claim is deleted
(cluster/storage.md §2), and then starts empty where it is next placed, and
each node's kubelet still holds the files it holds of its pods. **The claim
is the `VLSingle`'s**: the operator makes it with the object as its owner
(`factory/vlsingle/vlsingle.go` L49-58 of `internal/controller/operator/` at
operator v0.74.0) and leaves that reference in place when the object is
deleted (`factory/finalize/vlsingle.go` L42-43 there), so Kubernetes deletes
the claim with the object, and `local-path` its directory. A delete or a
replacement of the object takes every line the store holds.
"""

from __future__ import annotations

from fractions import Fraction
from types import MappingProxyType

import pulumi_crds as crds

from kluster import conventions
from kluster.components.monitoring import memory, stores
from kluster.lib.k8s import REMOTE_NODE_ENTITY, Keeper, kept, writer_annotations
from kluster.lib.monitoring.jobs import LOG_STORE_JOB
from kluster.lib.versions import ImagePin

__all__ = (
    'AGENT_LABELS',
    'FREE_SHARE',
    'NAME',
    'PORT',
    'RETENTION',
    'SIZE_GIB',
    'STORE_GROUP',
    'STORE_LABELS',
    'WORKLOAD',
    'max_disk_bytes',
    'policy_spec',
    'store_spec',
)

#: The name of the store's `VLSingle` object.
NAME = 'logs'

#: The name the operator gives the store's Deployment, Service and claim: its
#: `PrefixedName` (`api/operator/v1/vlsingle_types.go` L282-287 at operator
#: v0.74.0).
WORKLOAD = f'vlsingle-{NAME}'

#: The port the store serves its API, its queries, its ingestion and its own
#: metrics at: VictoriaLogs' default, stated so that the policy and the store
#: read one spelling of it.
PORT = 9428

#: How long the store keeps a line: the recent metrics store's retention.
RETENTION = stores.RECENT_RETENTION

#: The store's claim, in GiB: a budget line on its node's disk, which
#: `max_disk_bytes` holds the store to.
SIZE_GIB = 10

#: The share of its disk VictoriaLogs asks to find free, below which ingestion
#: and queries slow down (`docs/victorialogs/README.md` L318-319 at
#: VictoriaLogs v1.55.0, "Capacity planning").
FREE_SHARE = Fraction(1, 5)

#: The group the claim's root is given to (cluster/storage.md §2): `nobody`'s,
#: the operator's own for a pod it secures (`containerUserGroup`,
#: `internal/controller/operator/factory/build/security.go` L53 at
#: operator v0.74.0). The store's image runs as root, which reads and writes
#: the root whatever its group.
STORE_GROUP = 65534

#: The labels the operator puts on the store's pods (`SelectorLabels`,
#: `api/operator/v1/vlsingle_types.go` L249-256 at operator v0.74.0), by which
#: the policy selects them: the kind's and the object's.
STORE_LABELS = MappingProxyType({'app.kubernetes.io/name': 'vlsingle', 'app.kubernetes.io/instance': NAME})

#: The label the operator puts on the pods of every `VLAgent`
#: (`SelectorLabels`, `api/operator/v1/vlagent_types.go` L404-411 at operator
#: v0.74.0), by which the policy admits the agents of the store's namespace.
AGENT_LABELS = MappingProxyType({'app.kubernetes.io/name': 'vlagent'})

#: The store's constraints: no site, and its claim's hold, since a
#: `local-path` claim keeps its store to the node it is bound on.
_CONSTRAINTS = kept(Keeper.VOLUME, 'its `local-path` claim is bound on the node it is first placed on')

#: The name of the port the operator gives the store's container and Service,
#: which its scrape reads (`vlsingle.go` L227 of
#: `internal/controller/operator/factory/vlsingle/` at operator v0.74.0).
_PORT_NAME = 'http'


def max_disk_bytes() -> int:
    """The disk the store may take, in bytes: its claim, less the share VictoriaLogs asks to find free."""
    return int(SIZE_GIB * 2**30 * (1 - FREE_SHARE))


def store_spec(*, image: ImagePin) -> dict[str, object]:
    """The store's `VLSingle`: its pinned release, its port, its two bounds, its pod, its resources, its claim, its scrape.

    The release is pinned by the component, since the operator otherwise runs
    a `VLSingle` at its own default; a tag carrying the digest is pulled as
    tag and digest, as a `VMSingle`'s is. The operator puts `podMetadata`'s
    annotations on the store's pod template, and renders `securityContext` as
    the pod's.

    The scrape is the operator's, which merges an endpoint stated here into
    the one it generates for the same port (`build/vmscrape.go` L106-121 of
    `internal/controller/operator/factory/` at operator v0.74.0), and runs
    the endpoint's relabeling after the job it takes from the Service's name
    (`vmscrapes/servicescrape.go` L216-244 there), so the stated job stands.
    """
    return {
        'image': {'repository': image.repository, 'tag': f'{image.tag}@{image.digest}'},
        'port': str(PORT),
        'retentionPeriod': conventions.duration(RETENTION),
        'retentionMaxDiskSpaceUsageBytes': str(max_disk_bytes()),
        **_CONSTRAINTS.pod_fields_json(),
        'podMetadata': {'annotations': dict(writer_annotations(conventions.SC_LOCAL_PATH))},
        'securityContext': {'fsGroup': STORE_GROUP, 'fsGroupChangePolicy': 'OnRootMismatch'},
        'resources': memory.LOG_STORE.resources.rendered(),
        # Stated rather than left to the cluster's default class: a claim made
        # before any class is the default would be made with none, and never
        # bind.
        'storage': {
            'storageClassName': conventions.SC_LOCAL_PATH,
            'accessModes': ['ReadWriteOnce'],
            'resources': {'requests': {'storage': f'{SIZE_GIB}Gi'}},
        },
        'serviceScrapeSpec': {
            'endpoints': [
                {'port': _PORT_NAME, 'relabelConfigs': [{'targetLabel': 'job', 'replacement': LOG_STORE_JOB}]},
            ],
        },
    }


def policy_spec() -> crds.cilium.v2.CiliumNetworkPolicySpecArgs:
    """The policy on the store's pods: its port, over TCP, to the scraper, the namespace's log agents and every other node.

    Another node is how an API server there arrives with a reader's request,
    and with it every process in that node's host network namespace (the
    module's docstring says why nothing narrower exists). Each pod peer is matched on its label and on its namespace, the label
    Cilium gives every endpoint for it, so a pod of another namespace
    carrying the same label gains nothing. Default-deny on ingress is stated,
    since imposing it is what the policy is for; on egress it is left off.
    """
    namespace = {'k8s:io.kubernetes.pod.namespace': conventions.MONITORING_NAMESPACE}
    port = [
        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
            ports=[crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(port=str(PORT), protocol='TCP')]
        )
    ]
    scraper = conventions.SCRAPER
    return crds.cilium.v2.CiliumNetworkPolicySpecArgs(
        description='Admit the scraper, the log agents and every other node to the log store, at its port alone.',
        endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(STORE_LABELS)),
        ingress=[
            crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                from_endpoints=[
                    crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                        match_labels={**scraper.labels, 'k8s:io.kubernetes.pod.namespace': scraper.namespace}
                    ),
                    crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                        match_labels={**AGENT_LABELS, **namespace}
                    ),
                ],
                to_ports=port,
            ),
            crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(from_entities=[REMOTE_NODE_ENTITY], to_ports=port),
        ],
        enable_default_deny=crds.cilium.v2.CiliumNetworkPolicySpecEnableDefaultDenyArgs(ingress=True, egress=False),
    )
