"""Inside the cluster: its address ranges, its ports, its mesh's MTU, its routing session, its pools, its nodes' sites, its namespaces, its Gateways, its metrics history, its storage classes, its blockio class, the renewal of its admin credential."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, StrEnum
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from types import MappingProxyType
from typing import Literal, NamedTuple

from kluster.conventions.cloud import NODE_VOLUMES, USER_VOLUME_ROOT
from kluster.conventions.identity import LABEL_DOMAIN
from kluster.conventions.site import LAN_POOL, Vip

#: Talos/Cilium pod and service ranges, IPv4 first (architecture.md §1.3).
#: Deliberately not 10.42/10.43: those are the legacy k3s cluster's, and the
#: two clusters are routed to each other for the length of the migration.
#: Each is private space, which the application base's egress block denies
#: an application pod but for these ranges and the `lan` pool's.
POD_CIDR_V4 = IPv4Network('10.244.0.0/16')
POD_CIDR_V6 = IPv6Network('fd00:10:244::/56')
SERVICE_CIDR_V4 = IPv4Network('10.96.0.0/12')
SERVICE_CIDR_V6 = IPv6Network('fd00:10:96::/112')


class ManagementPorts(NamedTuple):
    """The two APIs the cluster is managed through, which three declarations agree on.

    Both terminate on the nodes themselves and belong to the cluster rather
    than to any workload. The balancer forwards each to every control plane,
    the node firewall opens each to the internet, and the cluster endpoint the
    machine configuration names is the balancer's address on the Kubernetes
    one -- so the endpoint, the backend set and the opening are one structure,
    and none of them can name a port the others do not. Iterating it yields
    the set the balancer and the firewall enumerate.
    """

    kubernetes: int
    """kube-apiserver, a hostNetwork static pod: the cluster endpoint's port.

    Talos's default `localAPIServerPort`, which this installation leaves
    unset -- the number is upstream's, and editing it here moves the
    listener, the opening and the endpoint but not the server.
    """
    talos: int
    """apid, the machine API, on the port Talos fixes it at and exposes no knob for.

    Day 1 and every configuration change go over it.
    """


MANAGEMENT_PORTS = ManagementPorts(kubernetes=6443, talos=50000)

#: KubePrism — the node-local kube-apiserver front the Cilium datapath uses
#: (there is no kube-proxy to fall back on). Node-local, so it is neither a
#: management port above nor a Gateway port below.
KUBEPRISM_PORT = 7445

#: etcd's metrics listener on a control plane: plain HTTP serving `/metrics`
#: and etcd's health endpoints (`/health`, `/livez`, `/readyz`), never a key
#: or a value. Talos starts etcd with none, so
#: `components.talos.control_plane_patch` declares one. 2381 is none of
#: Talos' fixed ports and none in Cilium's port table (rfc-007 §4.3). No node
#: opens it: a reader arrives over KubeSpan, or on `lo` as the API server's
#: node proxy does at its own node (declarative/physical.md §2).
ETCD_METRICS_PORT = 2381

#: BGP (cluster-infra.md §2). The UDM's FRR is AS 65000; the cluster peers
#: from a distinct private ASN so the session is eBGP.
UDM_ASN = 65000
CLUSTER_ASN = 65001

#: The `internet` pool holds on-the-wire node addresses — private IPv4s (OCI
#: 1:1-NATs the public v4, so a node's public literal never matches) and v6
#: GUAs — and the balancer's two public addresses, which no arriving traffic
#: carries and which answer connections that start in the cluster (rfc-007
#: §4.4). Its membership is a physical-stack output, not a constant; the `lan`
#: pool's range is `site.LAN_POOL`, which is a decision of this program.
POOL_INTERNET = 'internet'

#: The worker's static IPv4 pool: its IPv4 (`HOMELAB_NODE_IPV4`) alone, paired
#: with the dynamic `POOL_WORKER_V6` pool maintained by `worker-gua-sync` from
#: the worker's live kernel GUA (`components.cilium.worker_gua_sync`). A
#: `SiteForward` port's Service and `wan-gw` select into this label and receive
#: their runtime IPv4+IPv6 bindings from `worker-gua-sync` via Server-Side Apply
#: (cluster-infra.md §2, rfc-008 §4.1). Nothing announces either pool: the
#: addresses are the worker's own, routed to it as the node it is.
POOL_WORKER = 'worker'

#: The worker's dynamic IPv6 pool, owned solely by `worker-gua-sync` via
#: Server-Side Apply (`components.cilium.worker_gua_sync`) and never declared
#: in Pulumi. Matches the same `LB_POOL_LABEL: POOL_WORKER` selector as
#: `POOL_WORKER`, supplying the worker's live preferred EUI-64 GUA (`/128`).
POOL_WORKER_V6 = 'worker-v6'

#: The `CiliumCIDRGroup` maintained dynamically by `worker-gua-sync` via
#: Server-Side Apply (`components.cilium.worker_gua_sync`) and referenced by
#: the static `CiliumClusterwideNetworkPolicy/deny-home-delegated-prefix`: holds
#: the `/DELEGATED_PREFIX_LEN` supernet of every non-ULA global IPv6 address on
#: the worker's host interface (cluster-infra.md §2).
HOME_DELEGATED_PREFIX_GROUP = 'home-delegated-prefix'

#: The `worker-gua-sync` reconciler's own namespace, ServiceAccount name, and
#: host-network Prometheus metrics port (`components.cilium.worker_gua_sync`).
#: `WORKER_GUA_SYNC_METRICS_PORT` is opened on the worker's Talos ingress
#: firewall to `CLUSTER_RANGES` alone so `vmagent` can scrape it (physical.md §2).
WORKER_GUA_SYNC_NAMESPACE = 'worker-gua-sync'
WORKER_GUA_SYNC_SERVICE_ACCOUNT = 'worker-gua-sync'
WORKER_GUA_SYNC_METRICS_PORT = 9966

#: The label Talos puts on every control plane node, with an empty value,
#: and on no other node
#: ([`node_label_spec.go` L83–85](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/controllers/k8s/node_label_spec.go#L83-L85)).
#: It says which nodes run the control plane, which the etcd scrape selects
#: by (`components.monitoring`). It says nothing about where a pod may run: a
#: pod that must be at one site states it against `SITE_LABEL`
#: (`kluster.lib.k8s.Constraints`).
CONTROL_PLANE_LABEL = 'node-role.kubernetes.io/control-plane'


class Site(StrEnum):
    """Which site a node is at, as the value of `SITE_LABEL` on it.

    The cluster spans two sites (architecture.md §1.1): the cloud, which holds
    the control planes, and home, where the worker runs beside the gateway and
    the NAS. Whether a node can be reached from home while the home uplink is
    down, and what its traffic costs on the way out, follow from its site,
    and the scheduler sees neither; a pod that must be at one site states it
    against this label rather than against a node or a role.
    """

    HOME = 'home'
    CLOUD = 'cloud'


#: The label every node carries its `Site` under, which `components.talos` sets
#: in the machine configuration from the site the `physical` stack declares for
#: each node. It is the key Kubernetes gives a node's failure domain, because
#: what reads a site reads that key: a topology spread over sites, and the zone
#: hints the EndpointSlice controller writes for a Service's
#: `trafficDistribution`. Talos sets no topology label of its own, and the
#: kubelet's node restriction admits this one.
SITE_LABEL = 'topology.kubernetes.io/zone'

#: The `PriorityClass` a held pod runs at, which `k8s-base` declares
#: (`components.scheduling`) and the pod's constraints name
#: (`kluster.lib.k8s.Constraints`): a pod a site or an architecture leaves
#: only some nodes to run on, or a volume bound on a node or a device one
#: node offers keeps to one (declarative/workloads.md §1). Its value is
#: above the default, 0, at which a pod that names no class runs, so the
#: scheduler preempts a free pod to place a held one that fits nowhere else.
HELD_PRIORITY_CLASS = 'held'

#: The `PriorityClass` a per-node agent runs at: a pod its DaemonSet keeps on
#: the node it serves, the node exporter, NFD's worker and the GPU plugin
#: among them. A free pod runs at 0 and a held one at `HELD_PRIORITY_CLASS`,
#: which is below every class the system reserves, so neither can take a
#: node's room from an agent, nor leave one pending it cannot preempt for.
#: The class is the system's own, the one Cilium's agent runs at.
NODE_AGENT_PRIORITY_CLASS = 'system-node-critical'

#: A Service opts into a pool by carrying this label; the pools'
#: `serviceSelector` matches on it.
LB_POOL_LABEL = f'{LABEL_DOMAIN}/lb-pool'

#: The name of a node's thin pool, the same on every node that has one: the
#: Talos raw volume the thin pool is built on, whose partition Talos labels
#: `r-<name>`, and the value `THIN_POOL_LABEL` carries. One name for every
#: node, so a claim's class reaches whichever node's thin pool the scheduler
#: picks without naming a disk (cluster/storage.md §3.4).
THIN_POOL_VOLUME = 'local'

#: A node carries this label, with `THIN_POOL_VOLUME` as its value, exactly
#: when its machine configuration declares the raw volume `THIN_POOL_VOLUME`
#: and loads the kernel module a thin pool needs. It states the declaration
#: and not the partition. Whatever runs on every node with a thin pool is
#: placed by it and waits where the partition is not made, and a node without
#: it is never offered a thin pool's work.
THIN_POOL_LABEL = f'{LABEL_DOMAIN}/thin-pool'

#: A control plane's thin pool, in GiB: a partition of its boot volume
#: (`cloud.NODE_BOOT_VOLUME_GB`) beside EPHEMERAL, each of a stated size, so
#: that their sum, and not the order Talos makes them in, decides that both
#: fit. What the boot volume leaves beside Talos' own partitions and
#: EPHEMERAL's cap, about 31.8 GiB, holds it (cluster/storage.md §3.4). A pool
#: holds each claim at its declared size, so this bounds the claims of
#: `THIN_POOL_VOLUME` a control plane takes.
CONTROL_PLANE_THIN_POOL_GIB = 30

#: A control plane's EPHEMERAL, in GiB, made at this size where it would
#: otherwise fill the boot volume, so that the thin pool has room beside it
#: (`CONTROL_PLANE_THIN_POOL_GIB`). It holds etcd, the node's images and logs,
#: its `emptyDir`s and the `local-path` volume (`LOCAL_PATH_VOLUME`), 4.8 to
#: 5.6 GiB on each control plane (the kubelet, 2026-12-13), and the cap is
#: three times that, room for them to grow (cluster/nodes.md §1.2).
CONTROL_PLANE_EPHEMERAL_GIB = 16

#: The label a pod carries to call the kube-apiserver from an application's
#: namespace, as the one-entry mapping a pod's template carries. The
#: application base denies the API's port on a node to every pod there that
#: does not carry it, and to every pod of a namespace that declares no API
#: clients (`kluster.lib.k8s.ApiClients`), so on its own it opens nothing.
API_CLIENT_LABEL: Mapping[str, str] = MappingProxyType({f'{LABEL_DOMAIN}/api-client': 'true'})

#: The label a pod carries to send mail through the cluster's relay
#: (`kluster.components.apps.exim`), as the one-entry mapping a pod's template
#: carries. The relay admits a pod carrying it, from any namespace, to its
#: SMTP port, and refuses a pod of another namespace without it.
#:
#: A pod's labels are set by whatever creates or patches it: a role that
#: writes pods, or one that writes an object a controller starts pods from
#: with labels the object carries, such as a workload's template or a CNPG
#: `Cluster`'s `inheritedMetadata`. So a compromised application pod
#: (threat-model.md §2.5, §2.8) sends as the relay's account only where its
#: own declaration labels its pods, as long as no application pod holds such
#: a role. A restore drill's role creates `Cluster`s under any name, which
#: is such a role, and the guarantee holds for it at admission: the drill's
#: admission policy, `database-restore-drill` (`drill_admission` in
#: `kluster.components.apps.database`), holds the name, labels, annotations
#: and `inheritedMetadata` of a cluster from a drill's account to the
#: drill's manifest, which carries no such label. The rest of its `spec` is
#: not held
#: ([Aetf/kluster-ops#889](https://github.com/Aetf/kluster-ops/issues/889)).
MAIL_SENDER_LABEL: Mapping[str, str] = MappingProxyType({f'{LABEL_DOMAIN}/mail-sender': 'true'})

#: The label carrying a retention class's name, on every object a backup is
#: taken or kept by under that class: a series of the backup's that needs its
#: class takes it from here, since neither VolSync's own metrics nor the
#: Barman Cloud plugin's carry one (declarative/workloads.md §3).
RETENTION_LABEL = f'{LABEL_DOMAIN}/retention'

#: The annotation of a claim's backup source whose claim may be empty, with the
#: reason as its value. An empty copy of such a claim is no finding
#: (declarative/workloads.md §3).
MAY_BE_EMPTY = f'{LABEL_DOMAIN}/may-be-empty'

#: The fields of a namespace's sealed writer key: restic's own names for an S3
#: key's two halves, read off the mover's environment. A repository Secret
#: carries them as they are, and a key under any other field is refused.
WRITER_KEY_FIELDS = frozenset({'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY'})

GATEWAY_NAMESPACE = 'gateways'
GATEWAY_INTERNET = 'internet-gw'
GATEWAY_WAN = 'wan-gw'
GATEWAY_LAN = 'lan-gw'
GATEWAY_MEDIA = 'media-gw'

#: A set of clients a row of the exposure census can name, each one a field of
#: the row (`conventions.routes`; architecture.md §3.3).
type Audience = Literal['internet', 'lan', 'media']


@dataclass(frozen=True, kw_only=True)
class GatewayEntry:
    """One Gateway: what it does not have in common with the others.

    A Gateway is a front: addresses with an admission of their own, serving
    one audience (architecture.md §3.3). Every Gateway has the class, the
    wildcard listener and certificate of each served zone, the redirect off
    plain HTTP, and the label a namespace needs to attach a route to it.
    """

    audience: Audience
    pool: str
    """The address pool its addresses are out of."""
    vip: Vip | None = None
    """The one VIP it holds out of the pool; `None` for a Gateway at every
    address of its pool."""
    apexes: bool = False
    """Whether it has a listener on each apex a `conventions.routes.Apex`
    names. An apex's record is the balancer's own addresses
    (declarative/dns.md §2), so a client asks for it there alone."""
    bare_names: bool = False
    """Whether it has a listener on each bare name of a
    `conventions.routes.Bare` row. A bare name is rewritten to the LAN VIP,
    so a client asks for it there alone."""


#: The Gateways, by name.
GATEWAYS: Mapping[str, GatewayEntry] = MappingProxyType(
    {
        # The cluster's front on the internet: the cloud nodes and the balancer.
        GATEWAY_INTERNET: GatewayEntry(audience='internet', pool=POOL_INTERNET, apexes=True),
        # The home site's front on the internet: the worker's own addresses.
        GATEWAY_WAN: GatewayEntry(audience='internet', pool=POOL_WORKER),
        GATEWAY_LAN: GatewayEntry(audience='lan', pool=LAN_POOL.name, vip=LAN_POOL.default_vip, bare_names=True),
        # The one front the IoT VLAN reaches: attaching a route here is the
        # decision "reachable from the IoT VLAN" (cluster-infra.md §2).
        GATEWAY_MEDIA: GatewayEntry(audience='media', pool=LAN_POOL.name, vip=LAN_POOL.media_vip),
    }
)

#: How long the Gateways' Envoy keeps a connection to a backend that carries
#: no request before it closes it, timed from the connect and from the end of
#: each request (cluster-infra.md §2): the Cilium chart's
#: `envoy.idleTimeoutDurationSeconds`, its default (`values.yaml` L2810-2812 at
#: v1.20.4), which the operator puts on every cluster of every Gateway as one
#: number (`operator/pkg/model/translation/envoy_cluster_mutator.go` L59-75).
#: Envoy's pool can open a connection that no request then takes, held until
#: this closes it, since a request that waited goes to whichever connection is
#: ready first (Envoy v1.39.5, `source/common/conn_pool/conn_pool_base.cc`
#: L402-420 and `source/common/http/codec_client.cc` L105-110). So a backend
#: whose server waits longer than this for a request, the first on a
#: connection and each later one, times out no connection Envoy still holds.
GATEWAY_UPSTREAM_IDLE_TIMEOUT = dt.timedelta(seconds=60)

#: The namespaces a sealed value is bound to (`conventions.sealed`): `kubeseal`
#: seals a value strict unless its row says namespace-wide, as a writer key's
#: does, and either scope binds its namespace into the ciphertext, so the
#: command that seals it and the stack that installs what reads it have to
#: agree on the name.
#:
#: The sealed-secrets controller's name and namespace are the two `kubeseal`
#: looks for unless told otherwise, so the chart is installed under them
#: (rfc-007 §6.1), and a restore of the sealing key reads there the
#: certificate the controller serves.
SEALING_CONTROLLER = 'sealed-secrets-controller'
SEALING_NAMESPACE = 'kube-system'
#: The certificate every value `credentials` seals is sealed to: the public
#: half of the escrow's newest generation of `sealing/key` (credentials.md §3),
#: committed beside the generation it certifies. A restore of the key holds the
#: controller to serving it. A file of this package, beside the controller's name
#: and namespace, so it is found with no checkout around it.
SEALING_CERTIFICATE = Path(__file__).with_name('sealing-certificate.pem')
#: cert-manager's own: a cluster issuer's credentials are read from the
#: controller's namespace under the chart's defaults (rfc-007 §5.2).
CERT_MANAGER_NAMESPACE = 'cert-manager'
#: Cilium's secrets namespace for BGP, the release's default (rfc-007 §4.6).
BGP_SECRETS_NAMESPACE = 'kube-system'
#: The monitoring stack's, alertmanager's among it (rfc-007 §7).
MONITORING_NAMESPACE = 'monitoring'
#: The etcd backup's (storage.md §5): the snapshot and the restore-verify
#: (operations.md §4), and the one namespace Talos issues a certificate for its
#: API to (`ETCD_SNAPSHOT_GRANT`). Talos grants by namespace, so the namespace
#: holds the etcd backup's own workloads and nothing else, and the grant
#: reaches no other workload (credentials.md §1, rule 3).
ETCD_BACKUP_NAMESPACE = 'etcd-backup'
#: The state table's daily upkeep (physical/state-backend.md §2): the job
#: that reads and prunes the state backend's table as the role `upkeep`,
#: with the client bundle it reaches the box with. The namespace holds that
#: job and what it mounts and nothing else, so no other workload can mount
#: the bundle (credentials.md §1, rule 4).
STATE_UPKEEP_NAMESPACE = 'state-upkeep'

#: The namespaces the platform's other components run in: each component
#: installs into its own, and the readings tell the platform's pods from a
#: workload's by these (`kluster.lib.monitoring.readings.PLATFORM_NAMESPACES`).
#:
#: Where Cilium's chart installs, which is where both guides install it: under
#: Talos' Pod Security exemption, which the agent's host access needs
#: (cluster-infra.md §0).
CILIUM_NAMESPACE = 'kube-system'
#: The namespace NFD runs in, its upstream's default.
NFD_NAMESPACE = 'node-feature-discovery'
#: The namespace the Intel device-plugin operator runs in, and so the one the
#: GPU plugin's DaemonSet runs in: the operator's upstream default.
INTEL_DEVICE_PLUGINS_NAMESPACE = 'inteldeviceplugins-system'
#: The namespace the local-path provisioner and its helper pods run in.
LOCAL_PATH_NAMESPACE = 'local-path-storage'
#: The namespace the CloudNativePG operator and its backup plugin run in: the
#: operator's upstream default, which the plugin's documentation installs into
#: too.
CNPG_NAMESPACE = 'cnpg-system'
#: The namespace Reloader's controller runs in. It watches every namespace, so
#: no other object names this one.
RELOADER_NAMESPACE = 'reloader'
#: The namespace the VolSync operator runs in, its upstream's default. It
#: watches every namespace, so no other object names this one.
VOLSYNC_NAMESPACE = 'volsync-system'
#: The namespace the volume snapshot controller runs in. It watches every
#: namespace, so no other object names this one.
SNAPSHOT_CONTROLLER_NAMESPACE = 'snapshot-controller'
#: The namespace TopoLVM's driver runs in, its controller and its pod on every
#: node with a thin pool: its upstream's default.
TOPOLVM_NAMESPACE = 'topolvm-system'

#: The metrics recent store, by its name in the bucket and in its backup's
#: row. Its vmsingle object is the stack chart's own, which the chart names
#: after its release and itself (`kluster.lib.monitoring.vmsingle.METRICS_STORES`).
RECENT_STORE = 'recent'

#: The metrics history store, by its name in the bucket and in its backup's
#: row. Its vmsingle object is one the monitoring component declares
#: (`kluster.lib.monitoring.vmsingle.METRICS_STORES`).
HISTORY_STORE = 'history'

#: How long the history store keeps a sample, every one of them whole: two
#: years, so that every period of them compares with every other. A year is
#: 365 days here, as VictoriaMetrics reads its `y` (`PositiveDurationValue`
#: in its `metricsql` module); a bare number it would read as months of 31.
#:
#: What is older is deleted, and nothing brings it back once the bucket has
#: purged what the backup hid (`BACKUP_VERSION_RETENTION_DAYS`). A store
#: opened under a shorter retention deletes what it holds past it within
#: minutes. At VictoriaMetrics v1.150.0 (`lib/storage/`): a query reads
#: nothing older than this (`table_search.go`, `Init`); a month's data goes
#: once the month's last moment is older (`table.go`, `retentionWatcher`,
#: each minute), and until then each of its parts goes once the part's newest
#: sample is (`partition.go`, `removeStaleParts`, each seven minutes), as do
#: the older samples of parts that are merged (`merge.go`). A sample written
#: when it is older already is dropped and counted in
#: `vm_rows_ignored_total{reason="small_timestamp"}`, and the write succeeds
#: all the same (`storage.go`, `add`).
#:
#: **The first deletion is no earlier than 2028-09-17.** The cluster's own
#: samples begin on 2026-11-17, and are deleted from 2028-11-16. The legacy
#: Prometheus's, which cluster/migration.md §2.1 imports, reach back 97 days
#: from the import at most, its retention of 90 and the week a block lingers,
#: so nothing imported from 2026-12-24 on begins before 2026-09-18.
HISTORY_RETENTION = dt.timedelta(days=2 * 365)


class PolicyPeer(NamedTuple):
    """A set of pods as a network policy names a peer: the namespace they run in, and the labels each carries."""

    namespace: str
    labels: Mapping[str, str]

    @property
    def selector(self) -> dict[str, str]:
        """The labels a Cilium policy matches the policy peer by: the pods' own, and the one Cilium gives every endpoint for its namespace."""
        return {**self.labels, 'k8s:io.kubernetes.pod.namespace': self.namespace}


#: vmagent's pods: the monitoring stack's namespace, and the label the operator
#: puts on every pod of a `VMAgent`, over any its `podMetadata` names
#: (`SelectorLabels` and `PodLabels`, `api/operator/v1beta1/vmagent_types.go`
#: L531-547 at operator v0.74.0). A policy that admits the scraper matches
#: both, so a pod of another namespace carrying the label gains nothing by it.
SCRAPER = PolicyPeer(namespace=MONITORING_NAMESPACE, labels=MappingProxyType({'app.kubernetes.io/name': 'vmagent'}))


class TalosGrant(NamedTuple):
    """A Talos role a pod may ask a certificate for, and the namespace it may ask from.

    The two are one grant: the control planes' machine configuration allows
    the pair (`machine.features.kubernetesTalosAPIAccess`, in
    `components.talos.control_plane_patch`), and a `talos.dev/v1alpha1`
    `ServiceAccount` in that namespace asks for that role. Talos refuses
    either half the configuration does not list, so the two sides have to
    name the same pair.
    """

    role: str
    """A Talos API role, by Talos' own name for it (`pkg/machinery/role`)."""
    namespace: str
    """The Kubernetes namespace a `ServiceAccount` asking for `role` is in."""


#: The etcd snapshot's grant: `os:etcd:backup`, Talos' role for taking an etcd
#: snapshot (`role.EtcdBackup`) and the narrowest the snapshot reads with, in
#: the etcd backup's namespace. `physical` states it; it is for the
#: `ServiceAccount` the snapshot's pod asks with.
ETCD_SNAPSHOT_GRANT = TalosGrant(role='os:etcd:backup', namespace=ETCD_BACKUP_NAMESPACE)

#: How close to its expiry the cluster-admin kubeconfig's client certificate
#: is issued again: a `physical` apply within this of the certificate's
#: `NotAfter` plans a new one, on the Talos provider's `Kubeconfig`
#: (`certificate_renewal_duration`, which `components.talos` sets from it).
#: The provider's own default, stated so that the alert's margin below is
#: held against the window the resource actually takes. The certificate lives
#: a year, so the copies in `k8s-base`'s and `apps`'s configuration go stale
#: once a year (operations.md §2.5).
KUBECONFIG_RENEWAL = dt.timedelta(hours=720)

#: How long before the client certificate in `k8s-base`'s copy of the
#: kubeconfig expires `KubeconfigCopyExpiring` fires
#: (`components.monitoring.rules.kubeconfig_copy`). Inside
#: `KUBECONFIG_RENEWAL`, so the `physical` apply its playbook asks for issues
#: a new certificate, and two weeks for an act of minutes.
KUBECONFIG_ALERT_MARGIN = dt.timedelta(days=14)

#: The MTU of KubeSpan's WireGuard link, which the machine configuration
#: states; rfc-007 §4.1 has `k8s-base` size Cilium from it too. Cilium's own MTU setting
#: is the underlying network's, and the network its tunnel crosses is this
#: link, which Talos selects by a firewall mark rather than by a route, so
#: detection would size it from the node's interface instead. Talos' default
#: (`constants.KubeSpanLinkMTU`), stated rather than inherited so that a moved
#: default cannot leave the two apart.
KUBESPAN_MTU = 1420

#: The `memoryThrottlingFactor` of every node's kubelet, which the machine
#: configuration states (`components.talos.memory_throttle_documents`): the
#: share of what lies between a container's memory request and its limit that
#: is under its threshold, from which the kernel slows it (declarative/physical.md
#: §2). The programs that declare containers judge their limits by it
#: (`kluster.lib.k8s.Memory.threshold`).
MEMORY_THROTTLING_FACTOR = 0.9


class Transports(Enum):
    """The transport protocols one port is named on, together.

    A raw port is served on them, one listener carrying both where it names
    both (`conventions.routes.Port`), and a pod's reach to an address in
    private space is opened on them (`kluster.lib.k8s.Reach`).
    """

    TCP = 'tcp'
    UDP = 'udp'
    TCP_AND_UDP = 'tcp+udp'

    @property
    def protocols(self) -> tuple[Literal['tcp', 'udp'], ...]:
        """Each protocol on its own, as a firewall rule names one."""
        match self:
            case Transports.TCP:
                return ('tcp',)
            case Transports.UDP:
                return ('udp',)
            case Transports.TCP_AND_UDP:
                return ('tcp', 'udp')


class GatewayPorts(NamedTuple):
    """The ports every Gateway listens on, over TCP, which three declarations agree on.

    The Gateways' own and no application's: each Gateway answers its HTTPS
    listeners on one and redirects plain HTTP off the other (rfc-007 §5.2),
    `internet-gw` answering the node check there too (`NODE_CHECK_PATH`).
    The balancer forwards both to every cloud node, always, since
    `internet-gw` answers there; the node firewall opens both, since a
    Gateway's packets are handed up the host's stack to the node's Envoy
    (rfc-007 §4.3); and every Gateway's listeners take them. An application's
    raw port is a `conventions.routes.Port` instead, and none may claim one of
    these on a front a Gateway answers. Iterating it yields the set the
    balancer and the firewall enumerate, each named after its field.
    """

    http: int
    """Answered with a redirect to HTTPS, but for `NODE_CHECK_PATH` on `internet-gw`."""
    https: int


GATEWAY_PORTS = GatewayPorts(http=80, https=443)

#: The path of the node check: a health check of a cloud node, asked as an
#: HTTP request at the node's own address on `GATEWAY_PORTS.http`.
#: `internet-gw` answers it there, for any host, by forwarding it to a
#: responder held at the home site, so a `200` says the node's Gateway
#: answers, its datapath forwards, and its path to the home site carries the
#: request and the reply. Every other path on that port, and every path on
#: every other Gateway, is the redirect to HTTPS. It is public, as the
#: redirect beside it is: anyone may ask it, and learn that the cluster is up.
#: It is the question for the balancer to ask of each cloud node; what each of
#: its backend sets checks is physical.md §1.
NODE_CHECK_PATH = '/kluster-node-check'

SC_LOCAL_PATH = 'local-path'
#: The class of a claim on a node's thin pool, and the cluster's default: a
#: logical volume of the claim's declared size, on the node its first pod is
#: scheduled to, with snapshots and clones (cluster/storage.md §3.4).
SC_LOCAL = 'local'
#: The same pools' class for a claim made from a snapshot or from another
#: claim, which binds at once: its node is its source's, so no pod decides it.
SC_LOCAL_CLONE = 'local-clone'
#: The class a NAS claim's static PersistentVolume and its claim name, which no
#: StorageClass object answers to: it is what binds the one to the other, and
#: keeps every provisioner off both (`kluster.components.apps.storage`).
SC_NAS = 'nas'
#: The class the static PersistentVolume over a directory of a node volume and
#: its claim name, which no StorageClass object answers to, as `SC_NAS`.
SC_NODE_VOLUME = 'node-volume'


def node_volume_class(row: str) -> str:
    """The `local-path` class served from the node volume `row` of `cloud.NODE_VOLUMES`.

    One per row, each a pool of its own in the provisioner's configuration at
    the row's mount (`cloud.node_volume_mount`), which `k8s-base` declares
    (storage.md §6). A row the table does not hold has no class, and is
    refused rather than named.
    """
    if row not in NODE_VOLUMES:
        raise ValueError(f'{row!r} is no node volume: the rows are {sorted(NODE_VOLUMES)}')
    return f'cloud-block-{row}'


#: The Talos user volume `local-path` hands directories out of, on every
#: node: a `directory` volume, which has no disk of its own and lives on the
#: system disk's EPHEMERAL partition (physical.md §2; storage.md §2 says what
#: that makes its lifetime). It shares Talos' one namespace of user-volume
#: names with the node volumes (`cloud.NODE_VOLUMES`), so no row may take it.
LOCAL_PATH_VOLUME = 'storage'

#: Where that volume is mounted, and so the directory the provisioner is
#: pointed at: Talos mounts a user volume at its root under the volume's
#: name. The StorageClass above is k8s-base's.
LOCAL_PATH_ROOT = f'{USER_VOLUME_ROOT}/{LOCAL_PATH_VOLUME}'


#: The pod annotation containerd reads a blockio class from, for every
#: container of the pod (goresctrl's `pkg/kubernetes/annotations.go`, which
#: containerd's `internal/cri/server/container_create.go` calls at v2.2.7).
BLOCKIO_POD_ANNOTATION = 'blockio.resources.beta.kubernetes.io/pod'


@dataclass(frozen=True, kw_only=True)
class BlockioClass:
    """A containerd blockio class: the name a pod selects it by, and the write caps it puts on each of the pod's containers.

    The machine configuration declares the class on every node
    (`components.talos.blockio_patch`), with its caps on the disks the class
    names there. A pod is in it by its
    `blockio.resources.beta.kubernetes.io/pod` annotation, which containerd
    reads when it creates each container, and each container gets the caps
    in its own control group's `io.max`. Nothing caps a pod's group as a
    whole, or `/kubepods`.
    """

    name: str
    """The class's name, which the class file and a pod's annotation both carry."""
    write_bps: int
    """How many bytes a second each container in the class writes to a capped disk."""
    write_iops: int
    """How many write operations a second each container in the class issues to a capped disk."""

    def __post_init__(self) -> None:
        """Refuse a rate that is not positive.

        goresctrl drops a cap whose rate is negative with a warning, leaving
        the class registered without it, and a cap of zero stops every write.
        """
        for field, rate in (('write_bps', self.write_bps), ('write_iops', self.write_iops)):
            if rate <= 0:
                raise ValueError(f'{self.name}: {field} is {rate}, and a cap is a positive rate')

    @property
    def pod_annotation(self) -> Mapping[str, str]:
        """The annotation that puts every container of a pod in this class, as the one entry a pod's metadata carries."""
        return MappingProxyType({BLOCKIO_POD_ANNOTATION: self.name})


#: The class for an application's writes to the disk etcd shares
#: (nodes.md §1.2). A pod is in it when its component declares the class.
#: On a control plane it caps every whole disk, the system disk among them;
#: the worker holds no etcd and carries it empty, so a pod in it starts
#: there uncapped.
#:
#: The rates are the figures nodes.md §1.2 holds a control plane's other
#: writers to, divided among the containers that could all be placed on one
#: control plane. 12 MB/s is the peak rate the volume takes beside etcd
#: (rule 3): a writer held there kept an etcd-shaped `fdatasync` at a p99 of
#: 1.6 ms (Aetf/kluster-ops#785). 300 write operations a second is rule 2's
#: steady figure, kept below the 1,200 overwrites a second the volume took
#: beside etcd within rule 1, because writes into allocated, unwritten space
#: cost journal work the cap does not see (nodes.md §1.2, Aetf/kluster-ops#78).
#: The cap is on operations as well as bandwidth
#: because the same reproduction's random 4 KiB writes, 2,924 a second at
#: only 11.4 MB/s, took the probe's p99 to 34.9 ms, past rule 1's 10 ms. At
#: 800,000 bytes and 20 operations a second, 15 containers fit both
#: figures. Planning alone holds the count (nodes.md §1.2): a writer that
#: would carry it past the figures lowers both rates, which reboots every
#: control plane (`components.talos.blockio_patch`), or keeps its data
#: elsewhere.
ETCD_DISK_WRITER = BlockioClass(name='etcd-disk-writer', write_bps=800_000, write_iops=20)
