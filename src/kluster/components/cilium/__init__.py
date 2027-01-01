"""Cilium: the datapath, the Gateway API's definitions, class and Gateways, the address pools and the baseline policy.

The installation is the one Cilium's and Talos' guides both document for Talos,
with the Gateway API switches Talos' guide alone sets, and every value beyond
theirs is one the design needs (rfc-007 §4.1, cluster-infra.md §2). What the
machine configuration carries of the same installation -- no CNI of Talos' own,
no kube-proxy, host DNS forwarding and KubeSpan's MTU -- is the `physical`
stack's Talos component.

Declared in the order the cluster needs them in, which the dependencies carry:
the Gateway API definitions, a release asset rather than a chart, then the
chart, which installs the agent and the operator; then the objects whose
definitions the operator registers once elected -- the class configuration,
the three address pools and the baseline policy. The `GatewayClass`'s own
definition is the asset's, so it waits for that and for its configuration,
and the Gateways (`gateways`), which are the asset's kind too, wait for the
class. Their certificates are cert-manager's to issue
(`components.certificates`), into the Secrets the Gateways name. The BGP
session to the gateway (`bgp`) is a component of its own beside this one,
because its password is a sealed value, which waits for the sealing
controller, and that controller is installed behind this component. So is
the node check `internet-gw` answers (`node_check`),
because its responder is a held pod, which waits for the held class, and that
class is installed behind this component too.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
from collections.abc import Mapping, Sequence
from typing import Any, cast

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.cilium.bgp import BgpSession
from kluster.components.cilium.gateways import Gateways, InternetPoolMembers, gateway_addresses
from kluster.components.cilium.node_check import NodeCheck
from kluster.components.cilium.worker_gua_sync import WorkerGuaSync
from kluster.conventions.routes import Exposure
from kluster.lib import stack_addresses
from kluster.lib.k8s import applied_definitions, helm_chart, lb_pool_labels
from kluster.lib.versions import ChartPin
from putils import Component, async_output

__all__ = (
    'AGENT_ADDED_CAPABILITIES',
    'AGENT_CAPABILITIES',
    'CLEAN_STATE_CAPABILITIES',
    'GATEWAY_CLASS',
    'HOST_DNS_ADDRESS',
    'METADATA_RANGE',
    'BgpSession',
    'Cilium',
    'Gateways',
    'InternetPoolMembers',
    'NodeCheck',
    'WorkerGuaSync',
    'chart_values',
    'internet_pool_members',
    'replace_hubble_peer',
)

#: The one `GatewayClass` every Gateway names (rfc-007 §5.1), declared here
#: rather than by the chart so that it can carry its configuration: the chart's
#: own class has no `parametersRef`, so it is switched off below.
GATEWAY_CLASS = 'cilium'

#: The controller the class hands its Gateways to, which Cilium's operator
#: answers to.
GATEWAY_CONTROLLER = 'io.cilium/gateway-controller'

#: The agent's capabilities as both guides list them: the chart's default list
#: without `SYS_MODULE`, since Talos lets no workload load a kernel module, and
#: with what the agent needs in its place.
AGENT_CAPABILITIES = (
    'CHOWN',
    'KILL',
    'NET_ADMIN',
    'NET_RAW',
    'IPC_LOCK',
    'SYS_ADMIN',
    'SYS_RESOURCE',
    'DAC_OVERRIDE',
    'FOWNER',
    'SETGID',
    'SETUID',
)

#: What the design adds to the agent's capabilities: binding a port below 1024,
#: which the BGP session's instance listens on (`bgp`). Cilium's manual states
#: the requirement and where to grant it, "Listening on the default BGP port
#: (179) requires `CAP_NET_BIND_SERVICE`", through this list
#: (`bgp-control-plane-configuration.rst` at v1.20.1, L47–52); Talos lowers no
#: unprivileged port floor, so without it the instance's listener fails and the
#: instance is never started.
AGENT_ADDED_CAPABILITIES = ('NET_BIND_SERVICE',)

#: The state-cleaning init container's capabilities, as both guides list them.
CLEAN_STATE_CAPABILITIES = ('NET_ADMIN', 'SYS_ADMIN', 'SYS_RESOURCE')

#: What Envoy's container adds, in place of the chart's `NET_ADMIN` and
#: `SYS_ADMIN`: the fewest the image's starter runs with, which holds them
#: itself and hands the process that serves none. `NET_ADMIN` sets the mark and
#: the transparency of the proxy's sockets, and `BPF` passes the starter's check
#: and admits the `bpf` call that reads Cilium's maps. cluster-infra.md §2 says
#: what `SYS_ADMIN` would open to the process that serves.
ENVOY_CAPABILITIES = ('NET_ADMIN', 'BPF')

#: How the agent's and Envoy's DaemonSets each roll: the pod of one node at a
#: time, where the chart's own strategy takes two, so that neither roll pulls
#: its image on two control planes at once (cluster/nodes.md §1.2).
ONE_NODE_AT_A_TIME = {'rollingUpdate': {'maxUnavailable': 1}}

#: What each node's Envoy requests of memory. The chart gives it no resources,
#: and a pod with neither a request nor a limit is in the class Talos' OOM
#: handler takes its victim from first (`DefaultOOMStrictCgroupClassOrdering`,
#: `pkg/machinery/constants/constants.go` at v1.13.9). An estimate: the 0.1 GiB
#: Envoy read on the empty cluster (cluster/nodes.md §1.1), rounded up, until a
#: reading of it under traffic replaces it. cluster-infra.md §2 says what the
#: handler takes in Envoy's place, and why the pod has no limit.
ENVOY_MEMORY_REQUEST = '128Mi'

#: What each node's Envoy requests of CPU: its share of a node whose pods want
#: more than there is, since the kernel divides a full node by their requests
#: and gives a pod with none the least weight there is. It is no limit, so
#: Envoy still takes what the others leave idle. It fits every control plane,
#: whose room bounds it, and on the worker it is enough because the CI runners
#: request little (`components.apps.runners`). cluster-infra.md §2 has the
#: shares and the readings.
ENVOY_CPU_REQUEST = '60m'

#: Where Talos mounts the control-group hierarchy, which the agent reuses
#: rather than mounting its own.
CGROUP_ROOT = '/sys/fs/cgroup'

#: The Hubble metrics this installation exports: the flow-level ones, which
#: need no L7 visibility a policy would have to switch on.
HUBBLE_METRICS = ('drop', 'tcp', 'flow', 'icmp')

#: The Service the chart renders for Hubble's peers, whose one client is Relay.
HUBBLE_PEER_SERVICE = 'hubble-peer'

#: The link-local range the cloud's metadata service answers in, which serves
#: every cloud node its machine configuration (security-audit.md H1).
METADATA_RANGE = ipaddress.IPv4Network('169.254.0.0/16')

#: The address Talos' host DNS answers pods on, which the cluster DNS forwards
#: to and which sits inside `METADATA_RANGE` (rfc-007 §4.5). Talos fixes it.
HOST_DNS_ADDRESS = ipaddress.IPv4Network('169.254.116.108/32')


def chart_values() -> dict[str, Any]:
    """The chart's values: both guides' installation for Talos, Talos' Gateway API switches, and the design's.

    What is left unset is as deliberate as what is set. BPF masquerading, the
    legacy host-routing switch and the Egress Gateway stay at their defaults,
    off: BPF masquerading would bring BPF host routing, which bypasses the
    host's `netfilter` that the node firewall and KubeSpan's steering both
    live in, and both upstreams answer that with the legacy switch; the Egress
    Gateway refuses to start without BPF masquerading (rfc-007 §4.1).
    """
    return {
        # Both guides' values, as they write them.
        'ipam': {'mode': 'kubernetes'},
        'kubeProxyReplacement': True,
        'k8sServiceHost': 'localhost',
        'k8sServicePort': conventions.KUBEPRISM_PORT,
        'securityContext': {
            'capabilities': {
                # The guides' list, and after it what the design adds.
                'ciliumAgent': [*AGENT_CAPABILITIES, *AGENT_ADDED_CAPABILITIES],
                'cleanCiliumState': list(CLEAN_STATE_CAPABILITIES),
            },
        },
        'cgroup': {'autoMount': {'enabled': False}, 'hostRoot': CGROUP_ROOT},
        # Tunnel routing over KubeSpan, sized for KubeSpan's link: the agent
        # subtracts the tunnel's overhead from the MTU it is given, and the
        # link the tunnel crosses is selected by a firewall mark, which
        # detection would miss.
        'routingMode': 'tunnel',
        'tunnelProtocol': 'vxlan',
        'MTU': conventions.KUBESPAN_MTU,
        # The baseline policy leaves default-deny off, which only this lets a
        # policy do; without it the baseline would deny every pod all egress.
        'enableNonDefaultDenyPolicies': True,
        'ipv4': {'enabled': True},
        'ipv6': {'enabled': True},
        'gatewayAPI': {
            'enabled': True,
            # Talos' guide's, beside `enabled`; Cilium's guide for Talos names
            # neither. A TLS listener offers HTTP/2 ahead of HTTP/1.1 by ALPN,
            # and Envoy speaks HTTP/2 to a backend only where the backend's
            # Service port names it in `appProtocol` (cluster-infra.md §2).
            'enableAlpn': True,
            'enableAppProtocol': True,
            'gatewayClass': {'create': 'false'},
            'secretsNamespace': {'sync': True},
        },
        # The namespace the agent reads the BGP session's password from,
        # stated rather than inherited, so that a moved default cannot leave
        # it apart from where the password is sealed to.
        'bgpControlPlane': {'enabled': True, 'secretsNamespace': {'name': conventions.BGP_SECRETS_NAMESPACE}},
        # Off, so a `Local` Service's health check port gets no frontend on
        # its load-balancer address, which on the `internet` pool is a node's
        # own address, ahead of the node firewall (cluster-infra.md §2).
        'nodePort': {'enableHealthCheckLoadBalancerIP': False},
        # The zone hints the EndpointSlice controller writes for a Service's
        # `trafficDistribution`, honored by the proxy replacement: a client
        # reaches an endpoint in its own zone, which is its site
        # (`kubeproxy-free.rst` at v1.20.4, "Traffic Distribution and
        # Topology Aware Hints"). Off by default. `kube-dns` prefers its
        # client's zone, so a pod at home resolves at the home replica
        # (`components.coredns`).
        'loadBalancer': {'serviceTopology': True},
        # Linux's own detection of a path that drops what is too big, in every
        # pod: after about three seconds of silence a connection's segment size
        # falls to 1024 bytes and is probed upward again. A balancer front
        # relays no ICMP error to a backend, so a pod sending to a client
        # behind a smaller link has nothing else to learn it from (rfc-008
        # §4.1). The chart's default, stated so that a moved default cannot
        # take it away.
        'pmtuDiscovery': {'packetizationLayerPMTUDMode': 'blackhole'},
        # A values change reaches the agent and the operator as a rewritten
        # `cilium-config`, and Envoy as a rewritten bootstrap in
        # `cilium-envoy-config`, each read when the pod starts and not after:
        # the chart's own note on its drift checker says an agent whose
        # settings differ from the ConfigMap "needs to be restarted", and an
        # Envoy bootstrap is static. `rollOutCiliumPods` and the `rollOutPods`
        # of `operator` and `envoy` put the checksum of the ConfigMap each one
        # reads on its pod template (`cilium.io/cilium-configmap-checksum` in
        # `cilium-agent/daemonset.yaml` and `cilium-operator/deployment.yaml`,
        # `cilium.io/cilium-envoy-configmap-checksum` in
        # `cilium-envoy/daemonset.yaml`, at 1.20.4), so a change that rewrites
        # a ConfigMap rolls what reads it, and an `up` that rewrites none rolls
        # nothing.
        'rollOutCiliumPods': True,
        # The agent's DaemonSet; Envoy's is under `envoy`.
        'updateStrategy': ONE_NODE_AT_A_TIME,
        'prometheus': {'enabled': True},
        'operator': {'rollOutPods': True, 'prometheus': {'enabled': True}},
        'envoy': {
            'rollOutPods': True,
            'updateStrategy': ONE_NODE_AT_A_TIME,
            'prometheus': {'enabled': True},
            'resources': {'requests': {'cpu': ENVOY_CPU_REQUEST, 'memory': ENVOY_MEMORY_REQUEST}},
            'securityContext': {'capabilities': {'envoy': list(ENVOY_CAPABILITIES)}},
            # The chart's default, stated so that a moved default cannot pass
            # a backend's timeouts held above it (cluster-infra.md §2).
            'idleTimeoutDurationSeconds': conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT // dt.timedelta(seconds=1),
        },
        'hubble': {
            'metrics': {'enabled': list(HUBBLE_METRICS)},
            'relay': {'enabled': False},
            'ui': {'enabled': False},
            # No TCP server for Hubble: its one client is Relay, which is off
            # (rfc-007 §4.3). An empty address opens no listener
            # (`pkg/hubble/cell/hubbleintegration.go` L323–324 at v1.20.4), so
            # TLS off leaves no plaintext port behind it, and with TLS off the
            # chart renders neither its CA (`cilium-ca`) nor the server's
            # certificate (`hubble-server-certs`), a certificate nothing renews
            # (`cilium-ca-secret.yaml` L1–5, `hubble/tls-helm/server-secret.yaml`
            # L1, at 1.20.4). The agent's local socket stays, which `hubble
            # observe` inside the agent's pod reads (`hubbleintegration.go`
            # L286–291; `HUBBLE_SERVER` in `images/cilium/Dockerfile` L105), and
            # so does the metrics server, whose address and TLS are settings of
            # their own.
            'listenAddress': '',
            'tls': {'enabled': False},
        },
    }


def replace_hubble_peer(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The transform the chart is installed with: `hubble-peer` is replaced, deleted first, when its ports change.

    A detour around `pulumi-kubernetes`. The whole of it is this function,
    `HUBBLE_PEER_SERVICE`, the one `transforms` entry that installs it on the
    chart, the sentence on it in cluster-infra.md §2's Hubble entry, its
    tripwire, `tests/test_hubble_peer_layer.py`, and the layer's entries in
    docs/style/README.md and docs/framework/testing.md.

    The provider creates an object with a plain create, so the fields it sets
    belong to its manager under the `Update` operation, and an update first
    hands them to the manager it applies with -- but a preview skips that step
    (`fixCSAFieldManagers` in `provider/pkg/await/await.go` L874 at v4.35.2),
    so the preview's dry-run apply owns none of them. A list the API server
    merges by key then keeps the entry the new render drops. The chart serves
    the peer port on 443 with Hubble's TLS on and on 80 with it off, under one
    port name, so a preview of that change keeps 443 beside 80, and the API
    server refuses the pair for the duplicate name, which stops the update
    before anything applies. A replacement previews as a create instead, which
    the provider lets pass where the object exists (`Create` in
    `provider/pkg/provider/provider.go` L1813). Relay is off, so the Service
    has no client, and deleting it first costs nothing.

    It goes once a preview of an update to an object the provider created
    applies under the ownership the update itself applies under, so that a
    port the chart drops is dropped in the preview as well: the day the case of
    the defect in `tests/test_hubble_peer_layer.py` turns red. Every other
    object the chart renders passes through unchanged.
    """
    metadata = args.props.get('metadata')
    if args.type_ != 'kubernetes:core/v1:Service' or not isinstance(metadata, Mapping):
        return None
    if cast('Mapping[str, Any]', metadata).get('name') != HUBBLE_PEER_SERVICE:
        return None
    replaced = pulumi.ResourceOptions(replace_on_changes=['spec.ports'], delete_before_replace=True)
    return pulumi.ResourceTransformResult(props=args.props, opts=pulumi.ResourceOptions.merge(args.opts, replaced))


def internet_pool_members(physical: pulumi.StackReference) -> InternetPoolMembers:
    """The `internet` pool's members, out of the physical stack, each refused unless it is an address.

    Two programs read them: `k8s-base`, which builds the pool and
    `internet-gw`'s addresses from them, and `apps`, which hands a raw port's
    Service the addresses of its front (rfc-008 §4.1). The names asked for are
    `conventions.PHYSICAL_OUTPUTS`, the enumeration `physical` exports under, so
    a rename there is a rename here in the same edit. Each read checks what it
    got, unknowns included: a targeted apply of `physical` can leave any of
    these as Pulumi's unknown sentinel, which reads back absent or unknown,
    and a pool or a Service built from that would carry `"None"` as an
    address (framework/pulumi.md §1.4).
    """
    outputs = conventions.PHYSICAL_OUTPUTS
    return InternetPoolMembers(
        node_private_ips=stack_addresses.addresses_by_name(physical, outputs.node_private_ips, 4),
        node_guas=stack_addresses.addresses_by_name(physical, outputs.node_guas, 6),
        balancer_v4=stack_addresses.address(physical, outputs.cluster_endpoint, 4),
        balancer_v6=stack_addresses.address(physical, outputs.cluster_endpoint_v6, 6),
    )


class Cilium(Component, pulumi_type='kluster:cilium:Cilium'):
    """The CNI, the Gateway API's definitions, the Gateways and their class, the address pools and the baseline policy.

    `exposures` is the exposure census, which the Gateways' listeners derive
    from (`Gateways`). The `worker` pool is static IPv4-only
    (`HOMELAB_NODE_IPV4`); `WorkerGuaSync` owns the paired dynamic IPv6 pool
    (`worker-v6`) and `Gateway/wan-gw`'s runtime `spec.addresses`.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        gateway_api_definitions: str,
        internet_pool: InternetPoolMembers,
        exposures: Sequence[Exposure],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.gateway_api = applied_definitions(
            f'{name}-gateway-api', text=gateway_api_definitions, opts=self.child_opts()
        )
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=conventions.CILIUM_NAMESPACE,
            values=chart_values(),
            opts=self.child_opts(depends_on=[self.gateway_api], transforms=[replace_hubble_peer]),
        )
        # Everything below is an instance of a definition the operator
        # registers once elected, rather than one the chart carries. Waiting
        # for the chart is what orders them, and it is not proof the
        # definitions exist: the operator's readiness checks only its kvstore
        # and the API server, and its leader registers the definitions first
        # among its leader cells. The pools' and the baseline's definitions
        # are among those the agent blocks on at start, and the chart's await
        # waits for the agent; the class configuration's is registered right
        # after that set, and a create of a kind the server does not yet know
        # is retried with backoff.
        after_the_chart = self.child_opts(depends_on=[self.chart])

        self.class_config = crds.cilium.v2alpha1.CiliumGatewayClassConfig(
            f'{name}-gateway-class',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GATEWAY_CLASS, namespace=conventions.CILIUM_NAMESPACE),
            spec=crds.cilium.v2alpha1.CiliumGatewayClassConfigSpecArgs(
                service=crds.cilium.v2alpha1.CiliumGatewayClassConfigSpecServiceArgs(
                    # Stated, though the configuration's own default is the
                    # same: a configuration that sets any field overrides the
                    # chart's policy too, so the policy is a decision here
                    # rather than a side effect (rfc-007 §5.1).
                    external_traffic_policy='Cluster',
                    allocate_load_balancer_node_ports=False,
                    ip_family_policy='RequireDualStack',
                    ip_families=['IPv4', 'IPv6'],
                ),
            ),
            opts=after_the_chart,
        )
        self.gateway_class = crds.gateway.v1.GatewayClass(
            f'{name}-gateway-class',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GATEWAY_CLASS),
            spec=crds.gateway.v1.GatewayClassSpecArgs(
                controller_name=GATEWAY_CONTROLLER,
                parameters_ref=crds.gateway.v1.GatewayClassSpecParametersRefArgs(
                    group='cilium.io',
                    kind='CiliumGatewayClassConfig',
                    name=GATEWAY_CLASS,
                    namespace=conventions.CILIUM_NAMESPACE,
                ),
            ),
            opts=self.child_opts(depends_on=[self.gateway_api, self.class_config]),
        )
        # Every address of the `internet` pool, which `internet-gw` sits at
        # whole. `POOL_WORKER` is intentionally omitted here so `Gateway/wan-gw`
        # omits `spec.addresses` and leaves `worker-gua-sync` as sole SSA field
        # manager for its runtime IPv4 + live IPv6 GUA bindings.
        internet_addresses = async_output(lambda: gateway_addresses(internet_pool))
        self.gateways = Gateways(
            f'{name}-gateways',
            gateway_class=GATEWAY_CLASS,
            exposures=exposures,
            pools={conventions.POOL_INTERNET: internet_addresses},
            after=[self.gateway_api, self.gateway_class],
            opts=self.child_opts(),
        )

        self.internet_pool = crds.cilium.v2.CiliumLoadBalancerIPPool(
            f'{name}-{conventions.POOL_INTERNET}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=conventions.POOL_INTERNET),
            spec=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecArgs(
                blocks=internet_addresses.apply(_single_address_blocks),
                service_selector=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecServiceSelectorArgs(
                    match_labels=lb_pool_labels(conventions.POOL_INTERNET)
                ),
            ),
            opts=after_the_chart,
        )
        lan = conventions.LAN_POOL
        self.lan_pool = crds.cilium.v2.CiliumLoadBalancerIPPool(
            f'{name}-{lan.name}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=lan.name),
            spec=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecArgs(
                blocks=[
                    crds.cilium.v2.CiliumLoadBalancerIPPoolSpecBlocksArgs(cidr=str(lan.v4)),
                    crds.cilium.v2.CiliumLoadBalancerIPPoolSpecBlocksArgs(cidr=str(lan.v6)),
                ],
                service_selector=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecServiceSelectorArgs(
                    match_labels=lb_pool_labels(lan.name)
                ),
            ),
            opts=after_the_chart,
        )

        # The worker's static IPv4 pool, paired with the dynamic `worker-v6`
        # pool maintained by `worker-gua-sync` (`components.cilium.worker_gua_sync`).
        # No advertisement selects either pool, since the addresses are already
        # the worker's.
        self.worker_pool = crds.cilium.v2.CiliumLoadBalancerIPPool(
            f'{name}-{conventions.POOL_WORKER}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=conventions.POOL_WORKER),
            spec=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecArgs(
                blocks=_single_address_blocks([str(conventions.HOMELAB_NODE_IPV4)]),
                service_selector=crds.cilium.v2.CiliumLoadBalancerIPPoolSpecServiceSelectorArgs(
                    match_labels=lb_pool_labels(conventions.POOL_WORKER)
                ),
            ),
            opts=after_the_chart,
        )

        self.baseline = crds.cilium.v2.CiliumClusterwideNetworkPolicy(
            f'{name}-baseline',
            metadata=k8s.meta.v1.ObjectMetaArgs(name='baseline'),
            spec=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecArgs(
                description=(
                    "Deny every pod the cloud metadata service's range, which serves each cloud node its machine "
                    'configuration, except the address Talos answers DNS on.'
                ),
                # Every pod; a node's own endpoint is selected by a node
                # selector, which this leaves out.
                endpoint_selector=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEndpointSelectorArgs(),
                egress_deny=[
                    crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEgressDenyArgs(
                        to_cidr_set=[
                            crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEgressDenyToCIDRSetArgs(
                                cidr=str(METADATA_RANGE), except_=[str(HOST_DNS_ADDRESS)]
                            )
                        ]
                    )
                ],
                # A deny rule alone switches its direction to default-deny,
                # which would deny every pod all egress; default-deny is the
                # per-namespace policies' to impose (workloads.md §1).
                enable_default_deny=crds.cilium.v2.CiliumClusterwideNetworkPolicySpecEnableDefaultDenyArgs(
                    egress=False, ingress=False
                ),
            ),
            opts=after_the_chart,
        )

        self.register_outputs({})


def _single_address_blocks(addresses: Sequence[str]) -> list[crds.cilium.v2.CiliumLoadBalancerIPPoolSpecBlocksArgs]:
    """A pool's blocks where its members are addresses and no range: one block per address."""
    return [
        crds.cilium.v2.CiliumLoadBalancerIPPoolSpecBlocksArgs(cidr=str(ipaddress.ip_network(address)))
        for address in addresses
    ]
