"""Talos: the cluster PKI, each node's machine configuration, and the day-1 chain over apid.

The provider chain of declarative/physical.md §2, one resource each: the
cluster PKI, a machine configuration per node, the configuration apply, the
one-time bootstrap of the first control plane, the kubeconfig and client
configuration, and the health check that gates everything downstream.
`TalosCluster` is day 0, what a machine boots with and so knowable before the
machine exists; `TalosDay1` is what needs a running machine's apid, and it
applies each node the configuration that node boots with
(declarative/physical.md §2, "One rendering, booted and applied"). Day 2 is
`talosctl`, outside this program (declarative/physical.md §2).

A node's configuration is a list of patches rendered from Python dicts as
JSON, which is YAML, so no serializer is needed. A patch is a strategic merge
into `v1alpha1`, or a document of its own kind for whatever the release the
configuration is written for (`CONFIGURATION_CONTRACT`) has moved out of
`v1alpha1` (declarative/physical.md §2, "Document kinds").
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from ipaddress import IPv4Address, IPv4Interface, IPv4Network, IPv6Network
from typing import Any, Literal, Protocol, cast

import pulumi
from pulumiverse_talos import client, machine
from pulumiverse_talos.cluster import (
    GetHealthClientConfigurationArgs,
    Kubeconfig,
    KubeconfigClientConfigurationArgs,
    get_health_output,
)
from pulumiverse_talos.machine.outputs import CertificateResult, ClientConfiguration, MachineSecretsResult

from kluster import conventions
from putils import Component, async_output, resolve

#: What a node is to Kubernetes. The cloud fleet is control planes that also
#: carry workloads (architecture.md §1.1); the homelab machine is a worker.
Role = Literal['controlplane', 'worker']

#: The Talos minor every node's configuration is written for: the version
#: contract the provider generates the base under, and so the form the patches
#: here have to be in. It is not the release the nodes run, which reaches a
#: configuration as its installer alone (`TalosNode.installer`): Talos reads a
#: configuration written for an earlier minor. It moves only in a change that
#: writes the patches in a later form, and the pinned provider generates none
#: later (declarative/physical.md §2, "The contract stands apart from the
#: release").
CONFIGURATION_CONTRACT = 'v1.13'

#: The modes in which no release of Talos reboots a node, whatever the change
#: is. Of the provider's other modes, `reboot` is refused from Talos v1.14 on,
#: and a node on v1.13 reboots under it, under `auto` where the change needs
#: it, and under `staged_if_needing_reboot` where the dry run that decides it
#: fails.
ApplyMode = Literal['no_reboot', 'staged']

#: How every node's configuration is applied. Under `no_reboot`, where it
#: stands, a node takes the whole document at once, and one that changes what
#: Talos reads only at boot is accepted in silence, `cluster.etcd` and the
#: blockio class file among it: it is live once it has been read on the node.
#: `staged` holds a document back until the node's next boot, and is set back
#: once the nodes have rebooted (declarative/physical.md §2, "No apply reboots
#: a node"; operations.md §2.7).
APPLY_MODE: ApplyMode = 'no_reboot'


@dataclass(frozen=True, kw_only=True)
class TalosNode:
    """One node of the cluster: what its configuration is rendered from, beside its name in `TalosCluster`'s `nodes`.

    The name the node is keyed by is also its hostname (`hostname_document`).
    """

    #: What the node is to Kubernetes, which picks the configuration it is
    #: rendered as.
    role: Role
    #: The site the node is at, which it carries as `conventions.SITE_LABEL`
    #: (`node_patch`).
    site: conventions.Site
    #: The installer image of the artifact the node boots
    #: (`TalosArtifact.installer`), which its configuration names as its own
    #: (`installer_patch`).
    installer: pulumi.Input[str]
    #: The subnet allowed to open a BGP session with the node, or `None` for a
    #: node that takes none. It has no default: a row that lost it would boot a
    #: node that refuses its peer's session, and nothing else would object.
    bgp_peer: pulumi.Input[str] | None


#: What the kubelet keeps outside the pods' control group on every node
#: (`systemReserved`), apart from CPU, which is each role's
#: (`WORKER_RESERVED_CPU`, `ControlPlaneReservation.cpu`). Each role's patch
#: writes the whole map from this and its CPU (declarative/physical.md §2;
#: cluster/nodes.md §1.1).
SYSTEM_RESERVED: Mapping[str, str] = {'memory': '512Mi', 'ephemeral-storage': '1Gi'}

#: The CPU a worker's kubelet keeps outside the pods' control group: room for
#: Talos, the kubelet and containerd, since a worker runs no etcd.
WORKER_RESERVED_CPU = '200m'

#: How many user namespaces the worker's kernel lets exist at once
#: (`user.max_user_namespaces`), which Talos holds at none on every node. A
#: pod with `hostUsers: false` takes one, and starts nowhere the limit is 0.
#: All of them count against one user, the node's root, since containerd makes
#: each pod's and one made inside a pod counts against its maker's too. The
#: number is the one Talos documents. It keeps a pod from filling the kernel's
#: memory with them and closes nothing, since any number above 0 opens what
#: the default closes: who can make one is declarative/physical.md §2, "The
#: worker admits a pod in a user namespace of its own".
WORKER_USER_NAMESPACES = 11255

#: The seccomp profile of the CI runners (`conventions.RUNNER_SECCOMP_PROFILE`),
#: in the runtime specification's form, which containerd reads it in: every call
#: is admitted but the ones named, which answer `EPERM` as they do under the
#: runtime's default.
#:
#: **What is on it is each call that the default closes to a runner, that no job
#: makes, and that could lead out of the pod**: by a part of the kernel whose
#: faults have given the node away, or by what the call reaches. The default was
#: read at containerd v2.3.8 (`contrib/seccomp/seccomp_default.go`). What it
#: closes beside these acts on the job's own mounts, keys and processes, or asks
#: a capability on the node, which the kernel refuses a job (threat-model.md
#: §2.11).
#:
#: A call is added when upstream's list closes one for such a reason, which a
#: Talos release that moves containerd is read for, since a list of refusals
#: learns of nothing by itself. One comes off when a job needs it: the job fails
#: at the call with `Operation not permitted`, and the reason beside the call
#: here is weighed against what the job does with it.
RUNNER_SECCOMP: Mapping[str, Any] = {
    'defaultAction': 'SCMP_ACT_ALLOW',
    # The worker's own, and the two older forms of a call it also takes.
    'architectures': ['SCMP_ARCH_X86_64', 'SCMP_ARCH_X86', 'SCMP_ARCH_X32'],
    'syscalls': [
        {
            'names': [
                # Upstream closed it for the faults containers were broken out
                # of through.
                'io_uring_setup',
                'io_uring_enter',
                'io_uring_register',
                # It holds the kernel still in the middle of a fault, which is
                # how a race in it is won.
                'userfaultfd',
                # It opens a file by its number, past the mounts that hide it.
                'open_by_handle_at',
            ],
            'action': 'SCMP_ACT_ERRNO',
        },
        *(
            {
                'names': ['socket'],
                'action': 'SCMP_ACT_ERRNO',
                'args': [{'index': 0, 'value': family, 'op': 'SCMP_CMP_EQ'}],
            }
            for family in (
                # `AF_ALG`, the kernel's cryptography by socket: closed upstream
                # for the same reason as `io_uring`.
                38,
                # `AF_VSOCK`, a virtual machine's line to its host. The worker's
                # domain has no such device.
                40,
            )
        ),
    ],
}


@dataclass(frozen=True, kw_only=True)
class ControlPlaneReservation:
    """What a control plane reserves for its own control plane, which the scheduler fits every pod around.

    The parts are right only together: the API server's request has to fit
    what the reserved CPU leaves of the node. cluster/nodes.md §1.1 sizes
    each part and holds the readings behind it.
    """

    cpu: str
    """The CPU the kubelet keeps outside `/kubepods`, beside `SYSTEM_RESERVED`.

    It sets the weight of `/kubepods` against `/podruntime`, where etcd runs.
    Talos fixes its own groups' weights, which an upgrade can move, so they are
    read again after each one (operations.md §2.1).
    """
    api_server_requests: Mapping[str, str]
    """What the API server, a static pod, requests, where Talos would give it 200m and 512 MiB; no limit is set.

    Its CPU request is its weight against the pods inside `/kubepods`.
    """
    eviction_hard: Mapping[str, str]
    """The memory the kubelet keeps available by evicting pods (`evictionHard`): cluster/nodes.md §1.1's floor.

    The threshold counts against the node's allocatable beside
    `SYSTEM_RESERVED`.
    """


#: The control planes' reservation.
CONTROL_PLANE_RESERVATION = ControlPlaneReservation(
    cpu='1000m',
    api_server_requests={'cpu': '500m', 'memory': '1280Mi'},
    eviction_hard={'memory.available': '1Gi'},
)

#: How many terminated pods the cluster holds before the controller manager
#: deletes the surplus (`--terminated-pod-gc-threshold`), evicted pods first
#: and then the oldest. It is held at no less than twice job history, the
#: terminated pods the CronJobs' history keeps, so that a failed Job's pods
#: are not the first collected (declarative/physical.md §2, "The
#: controller manager keeps terminated pods past job history").
TERMINATED_POD_GC_THRESHOLD = 200

#: How often, in milliseconds, etcd's leader tells each member it still leads
#: (`--heartbeat-interval`): etcd's default, stated because the election
#: timeout below is read against it, and because etcd counts a heartbeat as
#: failed when it leaves more than two intervals after the last, which the
#: perf gate reads (cluster/migration.md §0).
ETCD_HEARTBEAT_INTERVAL_MS = 100

#: How long, in milliseconds, an etcd member goes without the leader's word
#: before it stands for election, and a leader without word from a quorum
#: before it steps down (`--election-timeout`). Under etcd's default, 1,000,
#: a stall of 2 s on the leader's path to a member cost that member its
#: leader; 5 s absorbs stalls up to about that length. etcd's tuning guide
#: asks for ten round trips between members or more, which both this and
#: the default exceed many times over. What the longer timeout costs and how
#: a change reaches the members are declarative/physical.md §2, "etcd's
#: heartbeat and election timeout".
ETCD_ELECTION_TIMEOUT_MS = 5000

#: How much of its history etcd keeps before its leader compacts it by itself
#: (`--auto-compaction-retention`), twice the interval of the API server's
#: own compaction, which has done the work before it. It is the one compaction
#: that runs under etcd's `NOSPACE` alarm, and without it a full store cannot
#: be emptied (cluster/nodes.md §1.2, operations.md §8.8).
ETCD_COMPACTION_RETENTION = dt.timedelta(minutes=10)

#: The write rate, in MB/s, a control plane's boot volume takes beside etcd
#: with etcd's syncs intact (cluster/nodes.md §1.2).
BOOT_VOLUME_SAFE_WRITE_MBPS = 12.0

#: The rate, in MB/s, one writer alone drives a control plane's boot volume
#: to (cluster/nodes.md §1.2).
BOOT_VOLUME_ONE_WRITER_MBPS = 51.7


def image_pull_bound(safe_mbps: float, writer_mbps: float) -> int:
    """How many images the kubelet may pull at once for the pulls to write within `safe_mbps` together.

    Each pull counts at `writer_mbps`, and the bound is never under one,
    which the kubelet refuses (cluster/nodes.md §1.2).
    """
    return max(1, math.floor(safe_mbps / writer_mbps))


#: Every whole disk of a control plane, as goresctrl's pattern of the device
#: paths the kernel gives them, which the blockio class caps: the boot volume
#: etcd shares is among them whichever order the kernel finds a node's disks
#: in (cluster/nodes.md §1.2). It matches the first 26 SCSI disks, more than a
#: node's boot volume and its one node volume need, and never a partition,
#: which `io.max` refuses with `ENODEV` (`blkg_conf_open_bdev`).
CONTROL_PLANE_DISKS = '/dev/sd[a-z]'

#: Where every node keeps its blockio class file, which containerd loads.
#: `machine.files` creates a file under `/var` alone.
BLOCKIO_CLASS_FILE = '/var/lib/blockio/classes.yaml'

#: The one path in `machine.files` Talos reads as a part of containerd's
#: configuration, which it merges through its own `/etc` file resource
#: (`WriteUserFiles`, `injectCRIConfigPatch` at v1.13.9), so every setting the
#: cluster gives containerd goes into this part (declarative/physical.md §2).
CRI_CUSTOMIZATION_PART = '/etc/cri/conf.d/20-customization.part'


#: KubeSpan's WireGuard listen port. Talos fixes it (`KubeSpanDefaultPort`)
#: and `KubeSpanConfig` has no field to move it; WireGuard runs over UDP.
KUBESPAN_PORT = 51820

#: The kubelet's API.
KUBELET_PORT = 10250

#: The DHCPv6 client's port (RFC 8415 §7.2), which a cloud node's lease needs
#: opened (declarative/physical.md §2).
DHCPV6_CLIENT_PORT = 546

#: IPv6 link-local addresses, the sources a DHCPv6 server answers a client's
#: link-local address from (RFC 6724 §5, rule 2).
LINK_LOCAL = 'fe80::/10'

#: BGP, opened only to a node's `bgp_peer` and never among the host openings
#: (declarative/cluster-infra.md §2).
BGP_PORT = 179

#: The whole internet, both families — what a management port on a public
#: node is exposed to whether or not it is written down.
ANYWHERE: tuple[str, ...] = ('0.0.0.0/0', '::/0')

#: The cluster's own ranges: the cloud nodes' network, the homelab worker's
#: VLAN, and both pod ranges, the sources a call to a node's host network
#: carries from inside the cluster when it does not ride KubeSpan
#: (declarative/physical.md §2).
CLUSTER_RANGES: tuple[str, ...] = tuple(
    str(network)
    for network in (
        conventions.VCN_CIDR,
        conventions.CLUSTER_VLAN.v4,
        conventions.POD_CIDR_V4,
        conventions.POD_CIDR_V6,
    )
)

#: The cluster's service subnets, IPv4 first (architecture.md §1.3).
SERVICE_SUBNETS: tuple[IPv4Network | IPv6Network, ...] = (conventions.SERVICE_CIDR_V4, conventions.SERVICE_CIDR_V6)

#: The name this program gives a node's one physical link, which every
#: network document that configures the link names: the name the kernel gives
#: the link is the platform's and the kernel's, not this program's
#: (`uplink_alias_document`).
UPLINK = 'uplink'


@dataclass(frozen=True)
class Opening:
    """One hole in the node-local firewall: a port, its protocol, and who may come through.

    Neither the protocol nor the sources has a default: on a public node a
    default would be the whole of what stands between the port and the
    internet (declarative/physical.md §2).
    """

    port: int
    protocol: Literal['tcp', 'udp']
    subnets: tuple[str, ...]

    def document(self) -> dict[str, Any]:
        return {
            'apiVersion': 'v1alpha1',
            'kind': 'NetworkRuleConfig',
            # One port can be opened on both protocols, and Talos requires
            # each rule's name to be unique.
            'name': f'port-{self.port}-{self.protocol}',
            'portSelector': {'ports': [self.port], 'protocol': self.protocol},
            'ingress': [{'subnet': subnet} for subnet in self.subnets],
        }


#: The host ports a pod calls on its own node besides the kubelet's: the
#: metrics endpoints of processes on the host network, Cilium's agent (9962),
#: operator (9963) and Envoy (9964), Hubble's metrics server (9965), and the
#: node exporter (9100).
#: Each is the default of a pinned release (Cilium's `values.yaml` and the
#: port table of its `system_requirements.rst`; `prometheus-node-exporter`
#: 4.55.1 `values.yaml` L131, L382), not this program's decision
#: (declarative/physical.md §2).
POD_REACHED_PORTS: tuple[int, ...] = (9962, 9963, 9964, 9965, 9100)

#: What terminates in the host network namespace on every node, and who may
#: reach it; the firewall is the only filter on ports in front of a public
#: node. What needs no opening is absent: traffic over KubeSpan, etcd's and
#: trustd's among it, and a raw port's LoadBalancer Service
#: (`conventions.routes.Port`), which Cilium's datapath answers ahead of the
#: firewall. declarative/physical.md §2 says why each opening admits whom.
HOST_OPENINGS: tuple[Opening, ...] = (
    *(Opening(port, 'tcp', ANYWHERE) for port in conventions.MANAGEMENT_PORTS),
    Opening(KUBESPAN_PORT, 'udp', ANYWHERE),
    *(Opening(port, 'tcp', ANYWHERE) for port in conventions.GATEWAY_PORTS),
    Opening(KUBELET_PORT, 'tcp', CLUSTER_RANGES),
    *(Opening(port, 'tcp', CLUSTER_RANGES) for port in POD_REACHED_PORTS),
    Opening(DHCPV6_CLIENT_PORT, 'udp', (LINK_LOCAL,)),
)

#: The ports `HOST_OPENINGS` opens, whatever the protocol or the sources.
HOST_PORTS: tuple[int, ...] = tuple(opening.port for opening in HOST_OPENINGS)


def etcd_metrics_url() -> str:
    """Where a control plane's etcd serves its metrics: every address of the node, both families.

    On `tcp` an unspecified host is one dual-stack socket, so `0.0.0.0`
    answers on every IPv4 and IPv6 address alike. The listener binds every
    address because it is dialed at the node's internal address and the patch
    is every control plane's; no opening names the port, so the firewall's
    default action keeps it inside the cluster (declarative/physical.md §2).
    """
    return f'http://{IPv4Address(0)}:{conventions.ETCD_METRICS_PORT}'


def node_patch(site: conventions.Site) -> dict[str, Any]:
    """What every machine in the cluster carries; the site label takes the node's `site`."""
    return {
        'machine': {
            'nodeLabels': {conventions.SITE_LABEL: site.value},
            'features': {
                # There is no kube-proxy to fall back on, so the node-local
                # apiserver front is mandatory rather than an optimization.
                'kubePrism': {'enabled': True, 'port': conventions.KUBEPRISM_PORT},
                # Stated though the generated configuration turns both on,
                # since the design depends on them (declarative/physical.md
                # §2); forwarding is refused without the resolver it forwards
                # to.
                'hostDNS': {'enabled': True, 'forwardKubeDNSToHost': True},
            },
        },
        'cluster': {
            # KubeSpan peers find each other through discovery; without it the
            # mesh `kubespan_document` turns on has no membership.
            'discovery': {'enabled': True},
            'network': {
                # IPv4 first: the cluster is dual-stack with v4 primary
                # (architecture.md §1.3).
                'podSubnets': [str(conventions.POD_CIDR_V4), str(conventions.POD_CIDR_V6)],
                'serviceSubnets': [str(subnet) for subnet in SERVICE_SUBNETS],
            },
        },
    }


#: When Talos' own OOM handler kills a pod: the first of the two cases of its
#: default (`DefaultOOMTriggerExpression`, `pkg/machinery/constants`, Talos
#: v1.13.9), memory pressure in Talos' own groups. The case left out is the
#: whole node's pressure, which a container waiting at its threshold raises.
OOM_TRIGGER = """\
multiply_qos_vectors(d_qos_memory_full_total, {System: 8.0, Podruntime: 4.0}) > 3000.0 &&
multiply_qos_vectors(qos_memory_full_avg10, {System: 1.0, Podruntime: 1.0}) > 5.0 &&
time_since_trigger > duration("5s")
"""


def memory_throttle_documents() -> list[dict[str, Any]]:
    """The threshold under each container's memory limit, and Talos' OOM handler made to disregard it, on every machine.

    At a container's memory limit the kernel does not wait for a page on its
    way to the disk, so it kills a container that writes a file faster than
    the disk takes it. The two kubelet keys have the kernel make the container
    wait from a threshold under its limit instead (`memory.high`). That wait
    counts as memory pressure of the whole node, on which Talos would kill
    another pod, so the `OOMConfig` leaves that figure out (`OOM_TRIGGER`).

    The documents are one workaround and go together, once a kernel no longer
    kills such a writer. declarative/physical.md §2 ("The kubelet slows a
    container before its memory limit") holds that reading, and everything
    that goes with them. Kubernetes 1.37 has the gate on by itself and gives
    the factor no default: the change that moves `versions:kubernetes` onto
    it drops the gate and keeps the factor.
    """
    return [
        {
            'machine': {
                'kubelet': {
                    'extraConfig': {
                        'featureGates': {'MemoryQoS': True},
                        'memoryThrottlingFactor': conventions.MEMORY_THROTTLING_FACTOR,
                    }
                }
            }
        },
        {'apiVersion': 'v1alpha1', 'kind': 'OOMConfig', 'triggerExpression': OOM_TRIGGER},
    ]


def installer_patch(installer: str) -> dict[str, Any]:
    """Name the node's own factory installer as the image it installs from.

    `installer` is the installer the Image Factory builds from the schematic
    of the node's boot image (`TalosArtifact.installer`); without this patch
    the provider writes the stock installer, which carries no extension. No
    node reads the field at boot or on an upgrade: it is where the upgrade
    runbook reads the installer it hands `talosctl upgrade` (operations.md
    §2.1; declarative/physical.md §2, "Each node names its own factory
    installer"). It applies without a reboot.
    """
    return {'machine': {'install': {'image': installer}}}


def kubespan_document() -> dict[str, Any]:
    """KubeSpan on, which every machine in the cluster carries, at the MTU the design sizes Cilium from.

    The MTU is `conventions.KUBESPAN_MTU` (rfc-007 §4.1), stated though it
    equals Talos' default. Every other field keeps Talos' default, `filters`
    among them, so a node advertises every address it holds, in both
    families. The document refuses a `v1alpha1` that also configures KubeSpan
    (declarative/physical.md §2, `KubeSpanConfig` under "Document kinds").
    """
    return {'apiVersion': 'v1alpha1', 'kind': 'KubeSpanConfig', 'enabled': True, 'mtu': conventions.KUBESPAN_MTU}


def hostname_document(hostname: str) -> dict[str, Any]:
    """Name the machine `hostname`, whatever its platform or Talos itself would call it.

    A static hostname outranks every other source Talos reads one from, so a
    re-created node takes its predecessor's name. `auto` is stated `off`, the
    one value the document takes beside `hostname`, over the `auto: stable`
    the generated configuration carries. A changed hostname applies without a
    reboot (declarative/physical.md §2, "Each node is named what the
    declaration names it", and §1 for what the name means to a control
    plane's replacement).
    """
    return {'apiVersion': 'v1alpha1', 'kind': 'HostnameConfig', 'auto': 'off', 'hostname': hostname}


def control_plane_patch(*, cert_sans: Sequence[str], secretbox_secret: str | None = None) -> dict[str, Any]:
    """What only a control plane has: the apiserver, the controller manager, etcd and its disk, its reservation, the CNI, the service proxy, apid's SANs, the Talos grant.

    Each item, and why it is the control planes' alone, is
    declarative/physical.md §2: the image pull bound (`image_pull_bound`,
    cluster/nodes.md §1.2), the reservation (`CONTROL_PLANE_RESERVATION`,
    cluster/nodes.md §1.1), the terminated-pod threshold
    (`TERMINATED_POD_GC_THRESHOLD`), no CNI and no kube-proxy from the first
    boot, the Talos grant to `conventions.ETCD_SNAPSHOT_GRANT` alone, and
    etcd's encryption key, its metrics listener, its heartbeat and election
    timeout, and the retention past which it compacts its own history.

    `cert_sans` go into the API server's certificate and apid's: an address
    the cloud maps onto the node from outside, the management address among
    them, is in neither unless it is listed.

    `machine.kubelet`, `machine.certSANs`, the Talos grant and the whole of
    `cluster` but `cluster.etcd` apply to a running node without a reboot;
    a changed `cluster.apiServer` or `cluster.controllerManager` replaces that
    static pod on each control plane. Changed SANs of the API server replace
    the scheduler's pod and the controller manager's as well, because Talos
    writes the certificates of all three as one set and each pod names the
    set's version; changed `machine.certSANs` alone replace nothing, apid
    taking up its new certificate as it runs. A changed `cluster.etcd`
    restarts nothing, and the apply says nothing of that: etcd reads it only
    when it starts, which on a running node is the node's next boot, so a
    change here goes on with operations.md §2.7.
    """
    config: dict[str, Any] = {
        'machine': {
            'certSANs': list(cert_sans),
            'features': {
                'kubernetesTalosAPIAccess': {
                    'enabled': True,
                    'allowedRoles': [conventions.ETCD_SNAPSHOT_GRANT.role],
                    'allowedKubernetesNamespaces': [conventions.ETCD_SNAPSHOT_GRANT.namespace],
                },
            },
            'kubelet': {
                'extraConfig': {
                    'maxParallelImagePulls': image_pull_bound(BOOT_VOLUME_SAFE_WRITE_MBPS, BOOT_VOLUME_ONE_WRITER_MBPS),
                    'systemReserved': {**SYSTEM_RESERVED, 'cpu': CONTROL_PLANE_RESERVATION.cpu},
                    'evictionHard': dict(CONTROL_PLANE_RESERVATION.eviction_hard),
                    # `evictionHard` zeroes every signal it does not name; this
                    # keeps the kubelet's defaults for the others, the system
                    # disk's space among them (`KubeletConfiguration`,
                    # Kubernetes v1.36).
                    'mergeDefaultEvictionSettings': True,
                },
            },
        },
        'cluster': {
            'allowSchedulingOnControlPlanes': True,
            'network': {'cni': {'name': 'none'}},
            'proxy': {'disabled': True},
            'apiServer': {
                'certSANs': list(cert_sans),
                # A public 6443 warrants both, defaults notwithstanding.
                'extraArgs': {'anonymous-auth': 'false', 'audit-log-path': '/var/log/audit/kube/kube-apiserver.log'},
                'resources': {'requests': dict(CONTROL_PLANE_RESERVATION.api_server_requests)},
            },
            'controllerManager': {
                'extraArgs': {'terminated-pod-gc-threshold': str(TERMINATED_POD_GC_THRESHOLD)},
            },
            'etcd': {
                'advertisedSubnets': [str(conventions.VCN_CIDR)],
                # etcd's metrics listener (`etcd_metrics_url`), its heartbeat
                # and election timeout, and its own compaction.
                'extraArgs': {
                    'listen-metrics-urls': etcd_metrics_url(),
                    'heartbeat-interval': str(ETCD_HEARTBEAT_INTERVAL_MS),
                    'election-timeout': str(ETCD_ELECTION_TIMEOUT_MS),
                    'auto-compaction-retention': conventions.duration(ETCD_COMPACTION_RETENTION),
                },
            },
        },
    }
    if secretbox_secret is not None:
        # Encryption at rest for Kubernetes secrets, stated rather than
        # inherited from the generator (declarative/physical.md §2).
        config['cluster']['secretboxEncryptionSecret'] = secretbox_secret
    return config


def worker_patch() -> dict[str, Any]:
    """What only a worker has: the kubelet's `systemReserved` at a worker's CPU, user namespaces (`WORKER_USER_NAMESPACES`), and the CI runners' seccomp profile (`RUNNER_SECCOMP`).

    A control plane writes its own reservation, whole, in
    `control_plane_patch`. Each role writes the map in one piece rather than
    overriding a shared one, so no node's configuration holds a reservation
    it does not apply. Each field applies to a running node without a reboot,
    and a changed sysctl or profile restarts nothing.
    Talos writes a profile into the kubelet's `seccomp/profiles` when the
    configuration that holds it is applied and at each boot, and deletes one
    that the configuration no longer holds
    (`internal/app/machined/pkg/controllers/cri/seccomp_profile_file.go`,
    v1.14.9).
    """
    return {
        'machine': {
            'kubelet': {'extraConfig': {'systemReserved': {**SYSTEM_RESERVED, 'cpu': WORKER_RESERVED_CPU}}},
            'sysctls': {'user.max_user_namespaces': str(WORKER_USER_NAMESPACES)},
            'seccompProfiles': [{'name': conventions.RUNNER_SECCOMP_PROFILE, 'value': RUNNER_SECCOMP}],
        }
    }


def blockio_classes(capped: Sequence[str]) -> dict[str, Any]:
    """The blockio class file, in goresctrl's format: `conventions.ETCD_DISK_WRITER`, capping writes to the disks `capped` names.

    The format is that of goresctrl v0.12.0, the release containerd v2.3.8
    vendors (`Config`, `DevicesParameters`, `pkg/blockio/config.go`): class
    names to lists of device parameters, a device being a path or a pattern
    of paths, and each rate a string read as a Kubernetes quantity. With no
    disk in `capped` the class carries no parameters, and a pod in it starts
    uncapped.
    """
    writer = conventions.ETCD_DISK_WRITER
    caps = (
        [
            {
                'Devices': list(capped),
                'ThrottleWriteBps': str(writer.write_bps),
                'ThrottleWriteIOPS': str(writer.write_iops),
            }
        ]
        if capped
        else []
    )
    return {'Classes': {writer.name: caps}}


def blockio_patch(capped: Sequence[str]) -> dict[str, Any]:
    """Every node's blockio class (cluster/nodes.md §1.2): the class file, and the CRI part that has containerd load it.

    `capped` are the disks the class caps on the node, which may be none.
    **A changed class file reaches a node only at its next boot, and the
    apply says nothing of that**: Talos writes it as it boots. So a change
    here goes on with operations.md §2.7, which reads the file on each node.
    A change to containerd's part is live at once, and restarts containerd on
    every node. How containerd enforces the class, and where
    it fails open or closed, are cluster/nodes.md §1.2 and
    declarative/physical.md §2.
    """
    return {
        'machine': {
            'files': [
                {
                    'path': BLOCKIO_CLASS_FILE,
                    'op': 'create',
                    'permissions': 0o644,
                    'content': json.dumps(blockio_classes(capped)),
                },
                {
                    'path': CRI_CUSTOMIZATION_PART,
                    'op': 'create',
                    'content': f'[plugins."io.containerd.service.v1.tasks-service"]\n'
                    f'blockio_config_file = "{BLOCKIO_CLASS_FILE}"\n',
                },
            ]
        }
    }


#: How a node volume's disk is found the first time, before Talos has written
#: anything to it: by exclusion, as the disk that is not the one Talos booted
#: from. It matches exactly one disk because a node carries at most one volume;
#: on every later boot Talos finds the volume by the partition label it wrote
#: (`u-<name>`) instead.
DATA_DISK_SELECTOR = '!system_disk'


def node_volume_document(name: str) -> dict[str, Any]:
    """Mount the node volume `name` at `conventions.node_volume_mount(name)`.

    One XFS partition filling the disk `DATA_DISK_SELECTOR` finds, with no
    encryption and Talos' default mount options, `nosuid,nodev` among them.
    The type and the filesystem are stated rather than defaulted
    (declarative/physical.md §2, "Document kinds"); what Talos will format,
    and why nothing is encrypted, are cluster/storage.md §6.
    """
    return {
        'apiVersion': 'v1alpha1',
        'kind': 'UserVolumeConfig',
        'name': name,
        'volumeType': 'partition',
        'provisioning': {
            'diskSelector': {'match': DATA_DISK_SELECTOR},
            # A partition volume must be bounded; this bound is the whole
            # disk, and `grow` takes a resized disk at the node's next boot.
            'maxSize': '100%',
            'grow': True,
        },
        'filesystem': {'type': 'xfs'},
    }


def node_volume_label_patch(name: str) -> dict[str, Any]:
    """Label the node carrying the node volume `name` with it, under `conventions.NODE_VOLUME_LABEL` (cluster/storage.md §6)."""
    return {'machine': {'nodeLabels': {conventions.NODE_VOLUME_LABEL: name}}}


#: The kernel module a thin pool needs, which Talos does not load on demand:
#: an LVM command that creates a thin pool fails with the module unloaded.
THIN_POOL_MODULE = 'dm_thin_pool'


def thin_pool_patch() -> dict[str, Any]:
    """What a node with a thin pool carries besides its raw volume: the thin pool's module, and `conventions.THIN_POOL_LABEL`.

    The label states that the node's configuration declares the raw volume,
    not that its partition is made (`conventions.THIN_POOL_LABEL`;
    cluster/storage.md §3.4).
    """
    return {
        'machine': {
            'kernel': {'modules': [{'name': THIN_POOL_MODULE}]},
            'nodeLabels': {conventions.THIN_POOL_LABEL: conventions.THIN_POOL_VOLUME},
        }
    }


#: The CEL disk selector that matches the disk Talos booted from, the one
#: EPHEMERAL is made on unless a `VolumeConfig` selects another.
SYSTEM_DISK_SELECTOR = 'system_disk'

#: Talos' name for the volume on the system disk that holds the node's state:
#: etcd, containerd's images and the kubelet's logs.
EPHEMERAL_VOLUME = 'EPHEMERAL'


@dataclass(frozen=True)
class ThinPoolVolume:
    """Where a node's raw volume `conventions.THIN_POOL_VOLUME` is made, and how large.

    `disk` is the CEL selector Talos finds the disk by the first time, before
    the volume carries the partition label it is found by afterwards.
    `size_gib` is the one size the partition is made at, which it never grows
    past; `None` makes it fill the disk and grow into a disk grown since.
    `ephemeral_gib` caps EPHEMERAL on the node (`ephemeral_volume_document`),
    which a volume sharing the system disk with EPHEMERAL needs, so that the
    two sizes fit the disk together; `None` leaves EPHEMERAL to fill its disk.
    """

    disk: str
    size_gib: int | None = None
    ephemeral_gib: int | None = None


def thin_pool_volume_document(pool: ThinPoolVolume) -> dict[str, Any]:
    """The raw volume `conventions.THIN_POOL_VOLUME`: one partition on the disk `pool` selects, of its size, and no filesystem.

    Talos labels the partition `r-<name>` and finds the volume by that label
    at every later boot. One that fills its disk grows into a disk grown
    since; one of a stated size is made at that size or not at all, since its
    least and its most are the same. What is built on it, the volume group
    and its thin pool, is the cluster's, not the node's (cluster/storage.md
    §3.4).
    """
    # A raw volume must be bounded, by the whole disk or by its size.
    bound: dict[str, Any]
    if pool.size_gib is None:
        # `grow` takes a resized disk at the node's next boot.
        bound = {'maxSize': '100%', 'grow': True}
    else:
        # Talos makes a partition as large as the room it finds between its
        # least and its most, so a least below the most could make a smaller
        # pool.
        bound = {'minSize': f'{pool.size_gib}GiB', 'maxSize': f'{pool.size_gib}GiB'}
    return {
        'apiVersion': 'v1alpha1',
        'kind': 'RawVolumeConfig',
        'name': conventions.THIN_POOL_VOLUME,
        'provisioning': {'diskSelector': {'match': pool.disk}, **bound},
    }


def ephemeral_volume_document(gib: int) -> dict[str, Any]:
    """EPHEMERAL capped at `gib` GiB, on the system disk it takes by default.

    Talos reads the cap only when it makes the partition, so a node whose
    EPHEMERAL already fills its disk keeps it until EPHEMERAL is made again
    (operations.md §3.1). The disk and everything else stay Talos' defaults.
    """
    return {
        'apiVersion': 'v1alpha1',
        'kind': 'VolumeConfig',
        'name': EPHEMERAL_VOLUME,
        'provisioning': {'maxSize': f'{gib}GiB'},
    }


def uplink_alias_document() -> dict[str, Any]:
    """Name the node's physical link `UPLINK`, whatever the kernel called it.

    A `LinkAliasConfig` selector is shown physical links alone, so `true`
    matches each of them, and an alias with a fixed name takes only where
    exactly one matches. A machine with two physical links therefore gets no
    `UPLINK` and, its default DHCP switched off by the documents that name
    it, boots with no address (declarative/physical.md §2, "Document kinds").
    """
    return {'apiVersion': 'v1alpha1', 'kind': 'LinkAliasConfig', 'name': UPLINK, 'selector': {'match': 'true'}}


@dataclass(frozen=True)
class StaticAddress:
    """A node's own addressing on a network that will not hand it out.

    `address` carries its prefix rather than being a bare host, because the
    prefix is what makes the subnet a connected route; `gateway` is the next hop
    for everything else.
    """

    address: IPv4Interface
    gateway: IPv4Address


#: Nodes whose machine configuration states their own address, because no
#: platform or DHCP server assigns it and other declarations name it as a
#: constant (physical/homelab-host.md §2). A table rather than a constructor
#: input, so that no caller can boot a machine at an address the rest of the
#: estate was never told.
STATIC_ADDRESSES: Mapping[str, StaticAddress] = {
    conventions.HOMELAB_NODE: StaticAddress(
        address=IPv4Interface(f'{conventions.HOMELAB_NODE_IPV4}/{conventions.CLUSTER_VLAN.v4.prefixlen}'),
        gateway=conventions.CLUSTER_VLAN.require_gateway(),
    ),
}

#: Every node's thin pool: the disk its raw volume is made on, and how much of
#: it. The homelab worker's fills a disk of its own, its pool disk, named by
#: the serial its domain gives it rather than by excluding the others, so the
#: selector holds whatever disks the domain gains (physical/homelab-host.md
#: §1). A control plane's is a partition of its boot volume beside EPHEMERAL,
#: the volume its claims' writes already land on, each of a stated size
#: (`conventions.CONTROL_PLANE_THIN_POOL_GIB`,
#: `conventions.CONTROL_PLANE_EPHEMERAL_GIB`; cluster/storage.md §3.4).
#: A table keyed by hostname rather than an input, so that no caller can give
#: a node a thin pool on a disk its machine was never given, and every
#: rendering of the node carries it.
THIN_POOLS: Mapping[str, ThinPoolVolume] = {
    conventions.HOMELAB_NODE: ThinPoolVolume(f'disk.serial == "{conventions.HOMELAB_POOL_DISK_SERIAL}"'),
    **{
        node: ThinPoolVolume(
            SYSTEM_DISK_SELECTOR,
            size_gib=conventions.CONTROL_PLANE_THIN_POOL_GIB,
            ephemeral_gib=conventions.CONTROL_PLANE_EPHEMERAL_GIB,
        )
        for node in conventions.CLOUD_NODES
    },
}


def static_address_documents(static: StaticAddress) -> list[dict[str, Any]]:
    """Configure the node's link itself, the one physical link: its address with the subnet's prefix, and the default route.

    No DHCP document is rendered, so the address brings the subnet route a
    lease would have and the default route is explicit; resolvers fall to
    Talos' defaults, and IPv6 is left to the kernel, its link-local the
    EUI-64 of the declared MAC (declarative/physical.md §2, "Document
    kinds"; physical/homelab-host.md §2).
    """
    return [
        uplink_alias_document(),
        {
            'apiVersion': 'v1alpha1',
            'kind': 'LinkConfig',
            'name': UPLINK,
            'addresses': [{'address': str(static.address)}],
            # No destination is how a `LinkConfig` route spells the default
            # route: one for the gateway's address family. Spelled out as
            # `0.0.0.0/0`, the document refuses it as an unspecified prefix.
            'routes': [{'gateway': str(static.gateway)}],
        },
    ]


def ingress_firewall_documents(extra: Sequence[Opening] = ()) -> list[dict[str, Any]]:
    """The node-local firewall: default-deny plus one rule for each of `HOST_OPENINGS` and `extra`."""
    openings = [*HOST_OPENINGS, *extra]
    return [
        {'apiVersion': 'v1alpha1', 'kind': 'NetworkDefaultActionConfig', 'ingress': 'block'},
        *(opening.document() for opening in openings),
    ]


def patches(
    *,
    installer: str,
    site: conventions.Site,
    role: Role = 'controlplane',
    hostname: str | None = None,
    cert_sans: Sequence[str] = (),
    secretbox_secret: str | None = None,
    static_address: StaticAddress | None = None,
    bgp_peer: str | None = None,
    volume: str | None = None,
) -> list[str]:
    """The patch list for one node, as the provider wants it.

    `installer` (`installer_patch`) and `site` (`node_patch`) have no
    default: the provider's default installer is the stock one, and a node
    without the site label is outside every constraint a pod states against
    a site. `hostname` is the name the node takes (`hostname_document`);
    without it the node takes whatever name Talos generates. `cert_sans` are
    a control plane's certificate SANs (`control_plane_patch`), which a
    worker does not render. `volume` is the node volume attached to the node,
    if any. `bgp_peer` is a subnet, who may open a BGP session with the node.
    `static_address` is the node's own address where no platform assigns
    one; a node without it is configured by its lease. A node `hostname`
    names in `THIN_POOLS` has a thin pool where its entry puts it
    (`thin_pool_volume_document`), with EPHEMERAL capped where the entry
    caps it (`ephemeral_volume_document`); any other node carries nothing of
    one, and its EPHEMERAL fills its system disk.
    """
    documents: list[Mapping[str, Any]] = [
        node_patch(site),
        installer_patch(installer),
        kubespan_document(),
        *memory_throttle_documents(),
    ]
    if hostname is not None:
        documents.append(hostname_document(hostname))
    if volume is not None:
        documents.append(node_volume_label_patch(volume))
    if role == 'controlplane':
        documents.append(control_plane_patch(cert_sans=cert_sans, secretbox_secret=secretbox_secret))
        documents.append(blockio_patch([CONTROL_PLANE_DISKS]))
    else:
        documents.append(worker_patch())
        documents.append(blockio_patch([]))
    if static_address is not None:
        documents += static_address_documents(static_address)
    if volume is not None:
        documents.append(node_volume_document(volume))
    pool = None if hostname is None else THIN_POOLS.get(hostname)
    if pool is not None:
        documents.append(thin_pool_patch())
        documents.append(thin_pool_volume_document(pool))
        if pool.ephemeral_gib is not None:
            documents.append(ephemeral_volume_document(pool.ephemeral_gib))
    extra: list[Opening] = []
    if bgp_peer is not None:
        extra.append(Opening(BGP_PORT, 'tcp', (bgp_peer,)))
    if role == 'worker':
        # `worker-gua-sync` runs on `hostNetwork: true` on the worker and binds
        # the worker's IPv4; `vmagent` scrapes it from a pod, crossing Talos's
        # default-deny node ingress firewall (declarative/physical.md §2).
        extra.append(Opening(conventions.WORKER_GUA_SYNC_METRICS_PORT, 'tcp', CLUSTER_RANGES))
    documents += ingress_firewall_documents(extra)
    return [json.dumps(document) for document in documents]


class TalosCluster(Component, pulumi_type='kluster:talos:TalosCluster'):
    """The cluster PKI and the configuration each machine boots with.

    The secrets land in Pulumi state (declarative/physical.md §2, "Secrets in
    state, accepted"). Everything that needs a machine to answer is
    `TalosDay1`.

    :param management_address: the one address the machine API is dialed at
        (`TalosDay1`), which every control plane renders into its API
        server's and apid's certificates (`control_plane_patch`) from the
        configuration it boots with on.
    :param reserved_management_address: the address the management address
        moves to when what holds it is created again. Every control plane
        renders it into the same two certificates beside the management
        address, once where the two are equal, so a call dialed there after
        the move verifies. No call is dialed at it before. `None` renders the
        management address alone.
    :param nodes: node name to the node (`TalosNode`), in the order the
        nodes take the cluster: the first control plane bootstraps etcd, and
        day 1 applies the nodes one after another in this order. At least
        one is a control plane.
    :param volumes: the node volumes, by name (`conventions.NODE_VOLUMES`),
        each mounted, and its node labelled, in the configuration that node
        boots with. A volume on a node outside the cluster, and two volumes
        on one node, are refused, since the disk selector cannot tell two
        data disks apart.
    :param secrets_import: a secrets bundle on the machine running the
        program, in the form `talosctl gen secrets` writes, which the secrets
        resource adopts in place of what its state holds: the provider's
        import, under the resource's own name, onto a resource that stays
        protected (declarative/physical.md §2, "Roots are adopted from a
        bundle"). `None` adopts nothing.
    :param talos_version: the release the cluster's secrets are generated
        under, once, when they are created (declarative/physical.md §2, "A
        move of the Talos pin leaves the roots alone"). No configuration is
        written for it: each is written for `CONFIGURATION_CONTRACT`.
    :param kubernetes_version: the Kubernetes release tag,
        `v<major>.<minor>.<patch>`, that every node's configuration names for
        the kubelet and the control plane's components. It is always handed to
        the provider, whose own default is the release of the Talos machinery
        the provider was built from rather than anything this program pins.

    A node named in `STATIC_ADDRESSES` boots with its own address rather
    than a lease, and one named in `THIN_POOLS` with a thin pool where its
    entry puts it.
    """

    def __init__(
        self,
        name: str,
        *,
        cluster_name: str,
        endpoint: pulumi.Input[str],
        management_address: pulumi.Input[str],
        nodes: Mapping[str, TalosNode],
        talos_version: str,
        kubernetes_version: str,
        volumes: Mapping[str, conventions.NodeVolumeEntry],
        reserved_management_address: pulumi.Input[str] | None = None,
        secrets_import: str | None = None,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        self.nodes: dict[str, TalosNode] = dict(nodes)
        self.control_plane_nodes: tuple[str, ...] = tuple(
            node for node, it in self.nodes.items() if it.role == 'controlplane'
        )
        self.worker_nodes: tuple[str, ...] = tuple(node for node, it in self.nodes.items() if it.role == 'worker')
        if not self.control_plane_nodes:
            raise ValueError('a cluster needs at least one control-plane node')

        self.cluster_name = cluster_name
        self._endpoint = endpoint
        self._kubernetes_version = kubernetes_version
        #: Where every Talos call is dialed, and what every control plane's
        #: certificates carry for it.
        self.management_address: pulumi.Output[str] = pulumi.Output.from_input(management_address)
        self._reserved_management_address = reserved_management_address
        self._volumes = _volumes_by_node(volumes, self.nodes)

        self.secrets = machine.Secrets(
            f'{name}-secrets',
            # The version the roots are generated under. The provider reads it
            # when it creates them and never again, yet it replaces the
            # resource, and with it every root, once the version falls. So a
            # move of the pin, up or down, is ignored.
            talos_version=talos_version,
            # Regenerating cluster PKI is a rebuild, not an update.
            opts=self.child_opts(protect=True, import_=secrets_import, ignore_changes=['talos_version']),
        )
        # Part of the workaround layer at the end of this module.
        self._machine_secrets = self.secrets.machine_secrets.apply(_machine_secrets_input)

        self.configurations = {node: self._render(node) for node in self.nodes}

        self.register_outputs({})

    # -- configuration ------------------------------------------------------

    def _render(self, node: str) -> pulumi.Output[machine.GetConfigurationResult]:
        return machine.get_configuration_output(
            cluster_name=self.cluster_name,
            cluster_endpoint=self._endpoint,
            machine_type=self.nodes[node].role,
            machine_secrets=self._machine_secrets,
            talos_version=CONFIGURATION_CONTRACT,
            # The provider trims a leading `v` itself and writes it into each
            # image tag.
            kubernetes_version=self._kubernetes_version,
            # The patches read outputs, the installer and the management
            # address among them, so they are computed in an `async_output`.
            config_patches=async_output(partial(self._patches, node)),
            opts=pulumi.InvokeOutputOptions(parent=self),
        )

    async def _patches(self, node: str) -> list[str]:
        it = self.nodes[node]
        return patches(
            installer=str(await resolve(it.installer)),
            site=it.site,
            role=it.role,
            # The node's name in the declaration is its hostname.
            hostname=node,
            # A worker renders neither the SANs nor the secret, so neither is
            # read for one: each would leave its configuration unknown in a
            # preview that creates what the value comes from.
            cert_sans=await self._cert_sans() if it.role == 'controlplane' else (),
            secretbox_secret=await self._secretbox_secret() if it.role == 'controlplane' else None,
            static_address=STATIC_ADDRESSES.get(node),
            bgp_peer=await _resolved_one(it.bgp_peer),
            volume=self._volumes.get(node),
        )

    async def _cert_sans(self) -> list[str]:
        """What a control plane's certificates carry: the management address, and the reserved one where it differs."""
        management = str(await resolve(self.management_address))
        reserved = await _resolved_one(self._reserved_management_address)
        return [management] if reserved is None or reserved == management else [management, reserved]

    async def _secretbox_secret(self) -> str | None:
        """The generated key that encrypts Kubernetes secrets in etcd, or `None` once an error is reported.

        A bundle without one fails the deployment rather than bringing up a
        cluster whose secrets are readable in every etcd snapshot.
        """
        # The provider's result types are mappings that also expose their
        # fields as attributes, and only the mapping half survives being
        # resolved here — so the bundle is read by key. The SDK types every
        # field as present; what the provider returned is what decides.
        bundle = cast('Mapping[str, Any]', await resolve(self.secrets.machine_secrets))
        secret = cast('Mapping[str, Any]', bundle.get('secrets') or {}).get('secretbox_encryption_secret')
        if not secret:
            pulumi.error(
                'the machine secrets carry no secretbox key: etcd would hold Kubernetes secrets in clear', self
            )
            return None
        return str(secret)

    # -- outputs ------------------------------------------------------------

    @property
    def machine_configs(self) -> dict[str, pulumi.Output[str]]:
        """Per-node configuration, ready to become `user_data` or a seed ISO."""
        return {node: configuration.machine_configuration for node, configuration in self.configurations.items()}


class TalosDay1(Component, pulumi_type='kluster:talos:TalosDay1'):
    """Apply, bootstrap, health, and the credentials the rest of the world reads.

    Everything here talks over apid to machines that already run, so it is
    declared with the addresses those machines hold. Every call is dialed at
    the cluster's management address (`TalosCluster`) and names its node by
    an address the node holds on an interface, to which a control plane's
    apid forwards it (declarative/physical.md §2, "Where a machine is
    reached" and "A node is named by an address it holds on an interface").

    :param cluster: the PKI and the day-0 configuration, whose management
        address every call is dialed at.
    :param addresses: node name to the address that running node is named
        by in every call, one it holds on an interface, keyed by exactly the
        names of the cluster's `nodes`: every node needs one, since a cluster
        is not healthy because the nodes somebody listed are, and a name the
        cluster does not have is refused.
    :param machines: node name to the resource that is that node's machine,
        one for every one of the cluster's `nodes`. The health check depends
        on each of them, so it is made only once each machine it reads exists,
        and in a preview that creates or replaces one it is not made. An
        address says where a node is named, and not that its machine exists
        (declarative/physical.md §2, "The health gate is ordered behind every
        machine it reads").
    :param forward: what carries a call from the management address to apid:
        the listener on 50000 and the backends behind it. Every call here
        depends on them explicitly: the management address exists before
        they do, so no input carries the order (declarative/physical.md §2,
        "A node is named by an address it holds on an interface").
    """

    def __init__(
        self,
        name: str,
        *,
        cluster: TalosCluster,
        addresses: Mapping[str, pulumi.Input[str]],
        machines: Mapping[str, pulumi.Resource],
        forward: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        self.cluster = cluster
        self._addresses = dict(addresses)
        missing = sorted(set(cluster.nodes) - set(self._addresses))
        unknown = sorted(set(self._addresses) - set(cluster.nodes))
        if missing or unknown:
            raise ValueError(
                f'day 1 takes addresses for exactly the nodes of the cluster: {missing} have none, '
                f'and {unknown} are not in the cluster'
            )
        endpoint = cluster.management_address
        forward = list(forward)

        # The current day-0 rendering, which the apply also brings current on
        # a node that booted an older one.
        self.configurations = dict(cluster.configurations)

        # Every `_client_configuration_input` below is part of the workaround
        # layer at the end of this module.
        generated = cluster.secrets.client_configuration
        client_configuration = _client_configuration_input(generated, machine.ClientConfigurationArgs)

        if APPLY_MODE == 'staged':
            pulumi.warn('a change to any node waits until APPLY_MODE is set back (operations.md §2.7)', self)

        # One node after another, so a configuration a node refuses stops the
        # run before the next node. An apply waits for no reboot and no health,
        # so the order protects no quorum by itself: `APPLY_MODE` does.
        self.applies: dict[str, machine.ConfigurationApply] = {}
        previous: list[pulumi.Resource] = []
        for node in cluster.nodes:
            applied = machine.ConfigurationApply(
                f'{name}-{node}-config',
                node=self._addresses[node],
                endpoint=endpoint,
                client_configuration=client_configuration,
                machine_configuration_input=self.configurations[node].machine_configuration,
                apply_mode=APPLY_MODE,
                # `reset` wipes every partition the node has (provider issue
                # #205), so it stays off on every node: replacing a node is an
                # explicit procedure (declarative/physical.md §2, "Footgun on
                # record"; operations.md §3.1).
                on_destroy=machine.ConfigurationApplyOnDestroyArgs(reset=False, graceful=True, reboot=False),
                opts=self.child_opts(depends_on=[*forward, *previous]),
            )
            self.applies[node] = applied
            previous = [applied]

        first = cluster.control_plane_nodes[0]
        # Bootstrap is a once-per-cluster operation on one node: running it on
        # a second control plane would try to start a second etcd cluster.
        self.bootstrap = machine.Bootstrap(
            f'{name}-bootstrap',
            node=self._addresses[first],
            endpoint=endpoint,
            client_configuration=client_configuration,
            opts=self.child_opts(depends_on=[*forward, self.applies[first]]),
        )

        # The client certificate is issued again by whichever apply runs
        # within the renewal window of its expiry. The window is stated, so
        # the alert on the copies' expiry is held against the one this
        # resource takes (`conventions.cluster.KUBECONFIG_ALERT_MARGIN`).
        #
        # `endpoint` is the management address, where the call is dialed, and
        # the server the kubeconfig names is at that address too, so a moved
        # one replaces the resource. The provider's update writes the plan
        # into state and reads a kubeconfig only inside that window, so an
        # update would record the new address over a kubeconfig that still
        # names the old server. Its create reads the one the node renders from
        # the cluster endpoint it holds, which the node's apply has set ahead
        # of the bootstrap, and its delete calls no node
        # (`talos_cluster_kubeconfig_resource.go` in `terraform-provider-talos`
        # v0.11.0, which `pulumiverse-talos` 0.8.1 bridges).
        self.kubeconfig_source = Kubeconfig(
            f'{name}-kubeconfig',
            node=self._addresses[first],
            endpoint=endpoint,
            client_configuration=_client_configuration_input(generated, KubeconfigClientConfigurationArgs),
            certificate_renewal_duration=_go_duration(conventions.KUBECONFIG_RENEWAL),
            opts=self.child_opts(depends_on=[*forward, self.bootstrap], replace_on_changes=['endpoint']),
        )

        # The file a human then holds dials the one endpoint the applies are
        # dialed at, and names no node: `nodes` is left out on purpose.
        # `talosctl` takes an empty `-n` as none given and goes to the
        # configuration's list, so with one here a command whose target came
        # out empty would reach every node on it. With none it is refused
        # (declarative/physical.md §2).
        self._client_configuration = client.get_configuration_output(
            cluster_name=cluster.cluster_name,
            client_configuration=_client_configuration_input(generated, client.GetConfigurationClientConfigurationArgs),
            endpoints=endpoint.apply(lambda address: [address]),
            opts=pulumi.InvokeOutputOptions(parent=self),
        )

        # The gate. This data source does not return until the cluster reports
        # healthy, so anything that resolves it is ordered behind a working
        # cluster rather than behind a resource that merely finished.
        #
        # It names each node as the applies do, which is the address the
        # node's kubelet reports to Kubernetes, and the check compares the two.
        # An address can be a constant, which orders nothing, so the check
        # waits on every node's machine as well.
        self.health = get_health_output(
            client_configuration=_client_configuration_input(generated, GetHealthClientConfigurationArgs),
            control_plane_nodes=async_output(partial(self._addresses_of, cluster.control_plane_nodes)),
            worker_nodes=async_output(partial(self._addresses_of, cluster.worker_nodes)),
            endpoints=endpoint.apply(lambda address: [address]),
            opts=pulumi.InvokeOutputOptions(
                parent=self,
                depends_on=[
                    *forward,
                    *(machines[node] for node in cluster.nodes),
                    self.bootstrap,
                    *self.applies.values(),
                ],
            ),
        )
        self._kubeconfig = pulumi.Output.secret(async_output(self._healthy_kubeconfig))

        self.register_outputs({})

    # -- inputs prepared asynchronously -------------------------------------

    async def _healthy_kubeconfig(self) -> str:
        """The kubeconfig, resolved behind the health check rather than beside it."""
        _, raw = await resolve(self.health, self.kubeconfig_source.kubeconfig_raw)
        return str(raw)

    async def _addresses_of(self, nodes: Sequence[str]) -> list[str]:
        return await _resolved([self._addresses[node] for node in nodes])

    # -- outputs ------------------------------------------------------------

    @property
    def kubeconfig(self) -> pulumi.Output[str]:
        """Cluster-admin credentials, released only once the cluster is healthy."""
        return self._kubeconfig

    @property
    def talosconfig(self) -> pulumi.Output[str]:
        """The talosctl client configuration: the same PKI, for the machine API, naming no node to act on."""
        return pulumi.Output.secret(self._client_configuration.apply(lambda config: config.talos_config))


def _go_duration(delta: dt.timedelta) -> str:
    """A length of time as Go's `time.ParseDuration` reads it, in whole hours, the unit the provider's default is in."""
    hours, rest = divmod(delta, dt.timedelta(hours=1))
    if rest:
        raise ValueError(f'{delta} is not a whole number of hours')
    return f'{hours}h'


def _volumes_by_node(volumes: Mapping[str, conventions.NodeVolumeEntry], nodes: Collection[str]) -> dict[str, str]:
    """Node name to the name of the one volume attached to it, sentinels resolved."""
    unknown = sorted(name for name, entry in volumes.items() if entry.attached_node not in nodes)
    if unknown:
        strays = {name: volumes[name].attached_node for name in unknown}
        raise ValueError(f'volumes attach to nodes that are not in the cluster: {strays}')
    by_node: dict[str, list[str]] = {}
    for name, entry in sorted(volumes.items()):
        by_node.setdefault(entry.attached_node, []).append(name)
    crowded = {node: names for node, names in by_node.items() if len(names) > 1}
    if crowded:
        raise ValueError(
            f'a node carries at most one volume, because its disk selector cannot tell two data disks apart: {crowded}'
        )
    return {node: names[0] for node, names in by_node.items()}


async def _resolved(inputs: Sequence[pulumi.Input[str]]) -> list[str]:
    if not inputs:
        return []
    values = await resolve(*inputs)
    return [str(value) for value in (values if len(inputs) > 1 else (values,))]


async def _resolved_one(value: pulumi.Input[str] | None) -> str | None:
    return None if value is None else str(await resolve(value))


# -- workaround: the provider's output types, as its input types ------------
#
# A layer of its own, around an upstream defect: an output of one resource
# whose type is a structure cannot be handed on as another's input
# (pulumi/pulumi#15883; for this provider, pulumiverse/pulumi-talos#93 and
# #200). The secrets bundle and the client configuration are read back from
# the `Secrets` resource as the provider's output types, and an output type is
# a mapping keyed by Python names (`k8s_aggregator`). The SDK serializes a
# mapping it has no type for key by key, as it stands, and an invoke gives it
# no type, so the provider would receive the Python spellings in place of its
# own (`k8sAggregator`) and refuse every multi-word field as missing. An input
# type is serialized by its own field metadata, under the provider's names,
# wherever it is handed. The SDK's `…ArgsDict` form is keyed by Python names
# too, so an invoke sends it the way it sends an output type; only an `…Args`
# instance carries the provider's names. So each hand-off builds the `…Args`
# its consumer declares.
#
# The layer is:
#   - `TalosCluster._machine_secrets`, which `_render` hands on;
#   - in `TalosDay1.__init__`, each `_client_configuration_input(generated,
#     …)` that feeds the applies, the bootstrap, the kubeconfig, the client
#     configuration invoke and the health invoke;
#   - this section: `_machine_secrets_input`, `_certificate_input`,
#     `_ClientConfigurationInput` and `_client_configuration_input`.
# Removing it means handing `self.secrets.machine_secrets` and
# `cluster.secrets.client_configuration` on directly, and deleting this
# section.
#
# It goes once an output of `Secrets`, handed unchanged to an invoke, reaches
# the provider under the provider's names and type-checks against the
# consumer's parameter. `test_the_sdk_still_hands_an_output_type_to_an_invoke_under_python_names`
# in `tests/test_talos_day1.py` is the tripwire: it goes red the day the first
# half holds.
#
# Each is an `apply` on the output itself rather than a `resolve`: what a
# resolve returns is the plain mapping, without the attributes read here.


def _machine_secrets_input(bundle: MachineSecretsResult) -> machine.MachineSecretsArgs:
    """The secrets bundle `Secrets` generated, as the input `get_configuration` takes."""
    certs = bundle.certs
    return machine.MachineSecretsArgs(
        certs=machine.CertificatesArgs(
            etcd=_certificate_input(certs.etcd),
            k8s=_certificate_input(certs.k8s),
            k8s_aggregator=_certificate_input(certs.k8s_aggregator),
            k8s_serviceaccount=machine.KeyArgs(key=certs.k8s_serviceaccount.key),
            os=_certificate_input(certs.os),
        ),
        cluster=machine.ClusterArgs(id=bundle.cluster.id, secret=bundle.cluster.secret),
        secrets=machine.KubernetesSecretsArgs(
            bootstrap_token=bundle.secrets.bootstrap_token,
            secretbox_encryption_secret=bundle.secrets.secretbox_encryption_secret,
            aescbc_encryption_secret=bundle.secrets.aescbc_encryption_secret,
        ),
        trustdinfo=machine.TrustdInfoArgs(token=bundle.trustdinfo.token),
    )


def _certificate_input(certificate: CertificateResult) -> machine.CertificateArgs:
    return machine.CertificateArgs(cert=certificate.cert, key=certificate.key)


class _ClientConfigurationInput[T](Protocol):
    """The constructor of one of the provider's client-configuration input types, which share their fields."""

    def __call__(self, *, ca_certificate: str, client_certificate: str, client_key: str) -> T: ...


def _client_configuration_input[T](
    configuration: pulumi.Output[ClientConfiguration], as_input: _ClientConfigurationInput[T]
) -> pulumi.Output[T]:
    """The client configuration `Secrets` generated, as the input type `as_input` builds."""
    return configuration.apply(
        lambda it: as_input(
            ca_certificate=it.ca_certificate, client_certificate=it.client_certificate, client_key=it.client_key
        )
    )
