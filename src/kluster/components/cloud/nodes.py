"""The cloud nodes and the load balancer in front of them.

A1 instances, one per machine configuration the component is handed, each a
control-plane node *and* an ingress node (architecture.md §1.1): etcd quorum
lives in one region, and the same machines terminate public traffic. They are
spread across availability domains before fault domains, so losing one takes
neither quorum nor ingress with it.

One of them additionally carries the **dedicated VIP**: the reserved public
IP, which OCI 1:1-NATs onto that node's primary private IP in place of an
ephemeral one, so every connection the node starts leaves by it. Nothing about
the node is workload-specific, and a workload that needs the address finds the
node through scheduling constraints declared beside the workload
(architecture.md §3.2). Block volumes are a separate capability, attached per
entry of the fleet's volume table (`storage`).

The balancer forwards three lists of ports, all conventions (`forwarded`). The
management ports belong to the cluster rather than to any service -- they are
`conventions.MANAGEMENT_PORTS`, which the node firewall opens and the cluster
endpoint names from the same structure -- and so do the Gateways' ports,
`conventions.GATEWAY_PORTS`, which the node firewall opens and every Gateway
listens on. The rest are the raw ports of the exposure census whose front is
the balancer (`conventions.routes.Balancer`): `apps` holds no OCI credential
(credentials.md §3), so a service's listener is declared here from its row,
never beside the service (rfc-007 §5.3). Everything declared per port is
named after the port's field in its structure (`kubernetes`, `https`) or the
row's name (`syncthing`), never after its number -- the backend set and the
listener in Pulumi and on the balancer, the backends in Pulumi and, through
the autoname derived from that, on the balancer: a name is an identity that
state and the balancer key on, and the number is a value any of the three
lets anyone edit.

**Each set checks the layer its node is chosen for** (architecture.md
§3.2), and what the node does with the port's traffic decides which
(`Forwarded.handed_on`). A management port ends at a listener of the node's
own, which answers before Cilium exists, so its set checks that port over
TCP. A Gateway's port or a raw port is handed on, through the node's Envoy
or its datapath, to a pod that may run anywhere, so its set asks the node
check (`conventions.NODE_CHECK_PATH`): one HTTP request on the Gateways'
`http` port, which the node's Gateway answers from the home site. Such a
set fails open, because a check that fails on every node at once is the
home site's fault rather than any node's.

The balancer is dual-stack, and OCI's listeners and backend sets are not: each
carries one `ip_version`, a listener forwards only to a backend set of its own
family, and a backend set holds only backends of that family. So every
port it forwards is declared once per family the balancer holds (`FAMILIES`) --
a listener, a backend set and a backend per node for each -- and a port served
on one family alone is a port the other address of the same anchor refuses.
IPv4 is the family the cluster endpoint names, and its children carry the
port's name alone; every other family's carry the family after the name
(`kubernetes-ipv6`, `https-ipv6`).

**The fleet's posture is written closed, each setting beside its reason.**
Legacy IMDS is off on every node, the dedicated VIP's address is reserved, the
balancer is created on a reserved address, and every backend set preserves the
client's address. None of the four is a parameter: each is a literal at its
declaration, so loosening one is an edit to that line, with the reason it
contradicts beside it in the diff.

The load balancer is a component of its own because the dependency runs
through it: a node's machine configuration names the cluster endpoint, which
*is* the load balancer's address, while the backends that point at the nodes
are separate resources created afterwards. Declaring both in one component
would ask Pulumi to resolve a cycle that does not actually exist.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import pulumi
import pulumi_oci as oci

from kluster import conventions
from putils import Component, async_output, resolve

#: How the two families are told apart in the balancer's address list. The
#: separator decides it for every literal OCI hands back — an IPv4 literal
#: carries no colon and an IPv6 literal no dot — and it keeps deciding it if a
#: read leaves the address record's own `ip_version` field unset.
FAMILY_SEPARATOR: Mapping[str, str] = {'IPv4': '.', 'IPv6': ':'}

#: The families the balancer holds a public address of, spelled the way a
#: listener's and a backend set's `ip_version` takes them. The balancer's own
#: `nlb_ip_version` is these joined (`IPV4_AND_IPV6`), so the addresses it is
#: handed and the listeners that answer on them are one list.
FAMILIES: tuple[str, ...] = ('IPV4', 'IPV6')

#: The family the cluster endpoint and the certificate SANs name. Its children
#: carry the field alone; `named` puts every other family's after the field.
ENDPOINT_FAMILY = 'IPV4'


def management_ports() -> list[tuple[str, int]]:
    """Each management port as its field in `conventions.ManagementPorts` and its number.

    The field is what everything declared per port is named after; the number
    is only ever an input.
    """
    ports = conventions.MANAGEMENT_PORTS
    return list(zip(ports._fields, ports, strict=True))


#: The listener protocol that carries each set of transports. A port served
#: on both is one listener of `TCP_AND_UDP`, not a listener per transport
#: (OCI: Managing listeners).
LISTENER_PROTOCOL: Mapping[conventions.Transports, str] = {
    conventions.Transports.TCP: 'TCP',
    conventions.Transports.UDP: 'UDP',
    conventions.Transports.TCP_AND_UDP: 'TCP_AND_UDP',
}


class Forwarded(NamedTuple):
    """One port the balancer forwards to every cloud node, on each family it holds."""

    name: str
    """What everything declared for it is named after: a management port's
    field or a Gateway port's, or a raw port's name."""
    port: int
    transports: conventions.Transports
    handed_on: bool
    """Whether the node hands the port's traffic on to a pod, through its
    Envoy or its datapath, rather than answering it with a listener of its
    own; it decides what the port's backend sets check."""


def forwarded() -> list[Forwarded]:
    """Every port the balancer forwards: each management port, each Gateway port, then each raw port it fronts.

    A management port is answered by the node itself; every other port is
    handed on. A raw port at the dedicated node's address or through the
    site's forward has no listener: one would forward to three nodes, none of
    which answers on that port at the address the balancer reaches it on.
    """
    management = [
        Forwarded(field, port, conventions.Transports.TCP, handed_on=False) for field, port in management_ports()
    ]
    gateway_ports = conventions.GATEWAY_PORTS
    gateways = [
        Forwarded(field, port, conventions.Transports.TCP, handed_on=True)
        for field, port in zip(gateway_ports._fields, gateway_ports, strict=True)
    ]
    raw = [
        Forwarded(row.name, row.port, row.transports, handed_on=True)
        for row in conventions.routes.ports()
        if isinstance(row.internet, conventions.routes.Balancer)
    ]
    return [*management, *gateways, *raw]


def user_data(machine_config: str) -> str:
    """`machine_config` as the `user_data` an OCI instance's metadata carries.

    Base64 in the standard alphabet, of the configuration's UTF-8 bytes. OCI
    documents the value as base64-encoded data (the API reference's
    `LaunchInstanceDetails.metadata`), and Talos's `oracle` platform decodes it
    with `base64.StdEncoding`, reading a value that does not decode as no
    configuration at all: the node boots into maintenance mode.
    """
    return base64.b64encode(machine_config.encode()).decode()


def named(field: str, family: str) -> str:
    """What everything declared for one forwarded port on one family is named after.

    `field` is the port's name (`Forwarded.name`): alone for the endpoint's
    family, with the family after it for any other. Both halves are
    identities that state and the balancer key on, so the rule is fixed: a
    family renamed into or out of the bare name is every one of its listeners
    and backend sets replaced.
    """
    return field if family == ENDPOINT_FAMILY else f'{field}-{family.lower()}'


class NodeLoadBalancer(Component, pulumi_type='kluster:cloud:NodeLoadBalancer'):
    """The NLB, the public IPv4 reserved for it, and a backend set per port it forwards on each family it holds.

    The balancer is the cluster's endpoint, at `address`. A balancer is given
    a reserved address only when it is created, so one created without it
    keeps the address OCI gave it, and `address` and `reserved_address`
    differ until the balancer is created again (operations.md §3.9). They are
    equal exactly when the balancer holds the reserved address, which OCI
    then reads as `ASSIGNED` and otherwise as `AVAILABLE`.
    """

    def __init__(
        self,
        name: str,
        *,
        compartment_id: pulumi.Input[str],
        subnet_id: pulumi.Input[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        #: The public IPv4 the balancer takes when it is created. A balancer
        #: created without one is given an ephemeral address, which OCI takes
        #: back with the balancer, and every machine configuration and every
        #: copy of the kubeconfig names the balancer's address.
        self.public_ip = oci.core.PublicIp(
            f'{name}-nlb-address',
            compartment_id=compartment_id,
            lifetime='RESERVED',
            display_name=f'{name}-nlb-address',
            opts=self.child_opts(
                # Identity-bearing, as the dedicated VIP's address is: a
                # deleted address cannot be asked for again.
                protect=True,
                # OCI points the address at the balancer's own private IP,
                # which the provider reads back under this input. Declared
                # absent and not ignored, it would be planned as an update
                # that takes the address off the balancer.
                ignore_changes=['privateIpId'],
            ),
        )

        self.load_balancer = oci.networkloadbalancer.NetworkLoadBalancer(
            f'{name}-nlb',
            compartment_id=compartment_id,
            subnet_id=subnet_id,
            display_name=f'{name}-nlb',
            is_private=False,
            # Client-address preservation is the backend set's
            # `is_preserve_source` below; this flag is the different,
            # transparent-routing mode and stays off.
            is_preserve_source_destination=False,
            nlb_ip_version='_AND_'.join(FAMILIES),
            reserved_ips=[oci.networkloadbalancer.NetworkLoadBalancerReservedIpArgs(id=self.public_ip.id)],
            opts=self.child_opts(
                # Replacing the balancer moves the cluster endpoint while it
                # holds an ephemeral address, and takes everything behind it
                # down for as long as its children take to be created again.
                # That is a sitting of its own (operations.md §3.9), so the
                # engine refuses it, and the balancer leaves the state only
                # through a refresh that reads it gone.
                protect=True,
                # The provider sets the address only at creation and forces a
                # replacement for one added later, so an existing balancer
                # is held to what it has, and a balancer created from here on
                # takes the address. A preview shows that replacement as an
                # update while the address is itself still to be created, so
                # any step a plan holds on the balancer stops the run.
                # `address` and `reserved_address` differ until the balancer
                # is created again (the class docstring).
                ignore_changes=['reservedIps'],
            ),
        )

        #: What the balancer forwards, in the order it is declared; the
        #: backends that fill each set are `CloudNodes`'s, from this same list.
        self.forwarded = forwarded()

        #: Keyed by family and then by the name of what it forwards
        #: (`Forwarded.name`); `named` of the two is each backend set's OCI
        #: name and what its logical name carries.
        #:
        #: A set's update in place sends its backends, each entry read from
        #: the state's copy, which no input here carries and which goes stale
        #: whenever the backends change without the set; OCI takes the list
        #: as the set's membership. So an `up` that updates a set is preceded
        #: by a refresh of every set (`kluster.scripts.refresh_before_update`,
        #: framework/ci.md §3, framework/pulumi.md §3.4).
        self.backend_sets: dict[str, dict[str, oci.networkloadbalancer.BackendSet]] = {
            family: {
                entry.name: oci.networkloadbalancer.BackendSet(
                    f'{name}-nlb-{named(entry.name, family)}',
                    name=named(entry.name, family),
                    network_load_balancer_id=self.load_balancer.id,
                    policy='FIVE_TUPLE',
                    # On for every set and every family: the apiserver's
                    # audit log on the public 6443 (security-audit.md M3) and
                    # Envoy's access log behind 443 (rfc-007 §5.1) record the
                    # client's address, which without preservation is the
                    # balancer's. It is also what makes the subnet's rule for
                    # a backend the same rule as the listener's: a forwarded
                    # packet reaches the node carrying the client's address.
                    # OCI keeps it on the IPv6 sets as well, whose backends
                    # are named by address (declarative/physical.md §6).
                    is_preserve_source=True,
                    # A port the node hands on is checked by the node check,
                    # whatever transports it is served on: a `200` says the
                    # node's Gateway answers, its datapath forwards, and its
                    # path to the home site carries the request and the reply
                    # (declarative/cluster-infra.md §2). A port the node
                    # answers itself is checked as its own port over TCP,
                    # which is as deep as the balancer can read there.
                    health_checker=oci.networkloadbalancer.BackendSetHealthCheckerArgs(
                        protocol='HTTP',
                        port=conventions.GATEWAY_PORTS.http,
                        url_path=conventions.NODE_CHECK_PATH,
                        return_code=200,
                    )
                    if entry.handed_on
                    else oci.networkloadbalancer.BackendSetHealthCheckerArgs(protocol='TCP', port=entry.port),
                    # Open where the node check is asked: it fails on every
                    # node at once when the worker or the home uplink is down,
                    # which is no node's fault, and a set that forwarded to
                    # none would take what runs in the cloud off the internet
                    # with it. The price is that while it fails everywhere, a
                    # cloud node that dies stays in rotation. Closed is
                    # stated for every other set rather than left out: the
                    # provider keeps whatever a set holds for an input left
                    # out, so an unstated value could leave a set open with
                    # no preview showing it.
                    is_fail_open=entry.handed_on,
                    # Stated for every family, IPv4 included: the API
                    # reference gives the field no default, and it is fixed
                    # when the set is created.
                    ip_version=family,
                    opts=self.child_opts(),
                )
                for entry in self.forwarded
            }
            for family in FAMILIES
        }

        self.listeners = [
            oci.networkloadbalancer.Listener(
                f'{name}-nlb-listener-{named(entry.name, family)}',
                name=named(entry.name, family),
                network_load_balancer_id=self.load_balancer.id,
                default_backend_set_name=self.backend_sets[family][entry.name].name,
                port=entry.port,
                protocol=LISTENER_PROTOCOL[entry.transports],
                ip_version=family,
                opts=self.child_opts(),
            )
            for family in FAMILIES
            for entry in self.forwarded
        ]

        self.register_outputs({})

    @property
    def address(self) -> pulumi.Output[str]:
        """The public IPv4 the balancer holds, which the cluster endpoint and the certificate SANs name."""
        return self._public_address('IPv4')

    @property
    def reserved_address(self) -> pulumi.Output[str]:
        """The public IPv4 a balancer created from here on holds, which the certificate SANs name beside `address`."""
        return self.public_ip.ip_address

    @property
    def address_v6(self) -> pulumi.Output[str]:
        """The public IPv6.

        The balancer is dual-stack, so it holds one public address of each
        family and the front's AAAA is as much a machine fact as its A
        (docs/declarative/dns.md §2). The endpoint and the certificate SANs
        stay on the IPv4 alone: they are what a node's machine configuration
        is written with, and a Talos node reaches its own cluster over the
        address family the fleet is uniformly reachable on.
        """
        return self._public_address('IPv6')

    def _public_address(self, family: str) -> pulumi.Output[str]:
        """The balancer's one public address of `family`.

        Public only: the list also carries the private address the balancer
        holds in its own subnet, which no caller of this ever wants.
        """
        separator = FAMILY_SEPARATOR[family]

        def public(addresses: Sequence[Any]) -> str:
            for address in addresses:
                text = str(address.ip_address or '')
                if address.is_public and separator in text:
                    return text
            raise ValueError(f'the load balancer has no public {family} address')

        return self.load_balancer.ip_addresses.apply(public)


class CloudNodes(Component, pulumi_type='kluster:cloud:CloudNodes'):
    """The A1 nodes, the backends that put them behind the balancer, and the dedicated VIP one of them holds."""

    def __init__(
        self,
        name: str,
        *,
        compartment_id: pulumi.Input[str],
        subnet_id: pulumi.Input[str],
        image_id: pulumi.Input[str],
        machine_configs: Mapping[str, pulumi.Input[str]],
        ocpus: float,
        memory_gb: float,
        boot_volume_gb: int,
        placements: pulumi.Input[Sequence[tuple[str, str]]],
        dedicated_vip_node: str,
        load_balancer: NodeLoadBalancer,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        if dedicated_vip_node not in machine_configs:
            raise ValueError(
                f'the dedicated VIP is declared on {dedicated_vip_node!r}, which is not among {sorted(machine_configs)}'
            )

        self._placements = placements
        self.instances: dict[str, oci.core.Instance] = {}
        for index, (node, machine_config) in enumerate(sorted(machine_configs.items())):
            self.instances[node] = oci.core.Instance(
                f'{name}-{node}',
                compartment_id=compartment_id,
                # Spread by construction: one placement per node, wrapping
                # if the region offers fewer placements than there are nodes.
                # The list is a regional fact read at apply time by whoever
                # builds this component, not a constant.
                availability_domain=async_output(lambda position=index: self._placement(position, 0)),
                fault_domain=async_output(lambda position=index: self._placement(position, 1)),
                display_name=f'{name}-{node}',
                shape='VM.Standard.A1.Flex',
                shape_config=oci.core.InstanceShapeConfigArgs(ocpus=ocpus, memory_in_gbs=memory_gb),
                source_details=oci.core.InstanceSourceDetailsArgs(
                    source_type='image',
                    source_id=image_id,
                    boot_volume_size_in_gbs=str(boot_volume_gb),
                ),
                create_vnic_details=oci.core.InstanceCreateVnicDetailsArgs(
                    subnet_id=subnet_id,
                    # A private IP carries one public IP, and the dedicated
                    # VIP's node's is the reserved address below, so that node
                    # takes no ephemeral one; every other node's public
                    # address is ephemeral and changes with the instance.
                    assign_public_ip='false' if node == dedicated_vip_node else 'true',
                    assign_ipv6ip=True,
                    display_name=f'{name}-{node}',
                ),
                # Talos reads its machine config from the metadata service at
                # first boot, base64-encoded by `user_data` once the
                # configuration resolves.
                metadata={'user_data': pulumi.Output.from_input(machine_config).apply(user_data)},
                # Legacy IMDS off on every node: it serves that config without
                # authentication. v2's header is a static string, so this is
                # defense in depth, and the baseline network policy is what
                # actually keeps pods away from it (architecture.md §4.1).
                instance_options=oci.core.InstanceInstanceOptionsArgs(
                    are_legacy_imds_endpoints_disabled=True,
                ),
                # OCI reboots a running instance to give it a new shape, and
                # nothing orders the instances among themselves, so one `up`
                # with a new size would take etcd's quorum. Under
                # `AVOID_DOWNTIME` OCI refuses an update that needs a reboot
                # and leaves the instance as it is, and a resize is made
                # outside the program, one node at a time (operations.md
                # §3.4). The value goes with each update request and OCI
                # stores it nowhere, so OCI's own maintenance is not bound by
                # it (declarative/physical.md §1).
                update_operation_constraint='AVOID_DOWNTIME',
                # These launch inputs are read only when the instance is
                # created, so the instance keeps the values it launched with,
                # and another owner keeps a running node's configuration and
                # release current:
                #
                # -   `user_data` is first-boot input: Talos reads it from the
                #     metadata service only while STATE holds no
                #     configuration, and every later change reaches the node
                #     through `ConfigurationApply` (`components.talos`). The
                #     provider plans a changed `user_data` as a replacement of
                #     the instance -- an etcd member.
                # -   The image is what a fresh boot volume is written from. A
                #     running node moves to a new release by `talosctl
                #     upgrade`, one node at a time (operations.md §2.1). The
                #     provider updates a changed image in place by replacing
                #     the boot volume, which would restart the node with no
                #     STATE on its launch-time `user_data`, and all three at
                #     once.
                # -   The fault domain is where a new instance is placed, read
                #     from the region at each run. A running instance stays
                #     where it was launched.
                #
                # Protected, because a control plane's replacement is an
                # operation with an order of its own -- what etcd tolerates
                # while a member is missing, whether two machines carry one
                # name, whether the node's A1 capacity is held -- which the
                # engine cannot hold. So the engine refuses to replace the
                # instance, whether an input forces it or `--replace` or
                # `--target-replace` asks for it, before it creates anything,
                # and the instance leaves the state only through a refresh
                # that reads it gone (declarative/physical.md §1). An update
                # in place passes, and `update_operation_constraint` refuses
                # the ones that reboot the node.
                opts=self.child_opts(
                    protect=True, ignore_changes=['metadata.user_data', 'sourceDetails.sourceId', 'faultDomain']
                ),
            )

        # The one node the dedicated VIP is mapped onto. That is one
        # capability of that node and not a bundle: which node the block
        # volumes follow is a separate decision that happens to name the same
        # machine today (rfc-002 §10.5).
        self.dedicated_vip = self.instances[dedicated_vip_node]

        # The dedicated VIP: a reserved address on the node's primary private
        # IP, so every pod on the node leaves by it through ordinary
        # masquerading, and a LoadBalancer Service at the node's own address
        # is reached at it. The private IP is read through the instance, so
        # the address is pointed at it only once the instance exists and
        # holds no public IP of its own.
        self.reserved_ip = oci.core.PublicIp(
            f'{name}-vip1',
            compartment_id=compartment_id,
            # Reserved, not ephemeral: OCI deletes an ephemeral public IP with
            # the private IP it is assigned to, and a reserved one lasts until
            # it is deleted itself, so a node rebuild leaves the workload's
            # address where it was.
            lifetime='RESERVED',
            private_ip_id=async_output(self._dedicated_vip_private_ip),
            display_name=f'{name}-vip1',
            # Identity-bearing: a third-party network holds the address for
            # the workload's client while the client is online, read from
            # the client's own calls.
            opts=self.child_opts(protect=True),
        )

        #: Node → its primary VNIC's OCID, the id OCI's VNIC metrics name the
        #: node's series by.
        self.vnic_ids: dict[str, pulumi.Output[str]] = {
            node: async_output(lambda instance=instance: self._primary_vnic_id(instance))
            for node, instance in self.instances.items()
        }
        #: Node → the one GUA its primary VNIC holds: what every IPv6 backend
        #: on it names, and what `physical` exports for the `internet` pool
        #: (rfc-007 §4.4). One lookup per node.
        self.guas: dict[str, pulumi.Output[str]] = {
            node: async_output(lambda node=node: self._ipv6_address(node)) for node in self.instances
        }
        self.backends = [
            oci.networkloadbalancer.Backend(
                f'{name}-nlb-{named(entry.name, family)}-{node}',
                backend_set_name=load_balancer.backend_sets[family][entry.name].name,
                network_load_balancer_id=load_balancer.load_balancer.id,
                # An instance OCID stands for the primary VNIC's primary
                # private IP, which is IPv4, so an IPv6 backend names its
                # address instead -- the node's GUA, read off that VNIC. OCI
                # accepts these in a source-preserving set, as Oracle's cloud
                # controller manager declares its IPv6 backends
                # (`getBackends`), although OCI's console guide says an
                # address-named backend cannot join one
                # (declarative/physical.md §6).
                target_id=instance.id if family == 'IPV4' else None,
                ip_address=None if family == 'IPV4' else self.guas[node],
                # No `name`: pulumi-oci autonames it from the logical name
                # (`<logical>-<7 hex>`), so the name on the balancer carries
                # the field and the family too. A backend's port is not
                # updatable, so a port edit replaces the backend; an autonamed
                # replacement gets a fresh name and is created before the old
                # one is deleted, where a fixed name makes the provider delete
                # first and leaves the node out of the set until its
                # replacement lands.
                port=entry.port,
                opts=self.child_opts(),
            )
            for family in FAMILIES
            for entry in load_balancer.forwarded
            for node, instance in sorted(self.instances.items())
        ]

        self.register_outputs({})

    async def _placement(self, position: int, half: int) -> str:
        placements = await resolve(self._placements)
        return str(placements[position % len(placements)][half])

    async def _dedicated_vip_private_ip(self) -> str:
        """The primary private IP of the dedicated VIP's node, the one its primary VNIC marks primary.

        A VNIC reading back with none marked primary, or with more than one,
        is refused rather than guessed at: the reserved address would follow
        the guess.
        """
        vnic_id = await self._primary_vnic_id(self.dedicated_vip)
        found = await resolve(
            oci.core.get_private_ips_output(
                vnic_id=vnic_id,
                # Parented for the provider, as the attachment lookup is.
                opts=pulumi.InvokeOptions(parent=self),
            )
        )
        primary = [str(address.id) for address in found.private_ips if address.is_primary]
        if len(primary) != 1:
            raise ValueError(f'{vnic_id} marks {len(primary)} private IPs primary, not one')
        return primary[0]

    async def _ipv6_address(self, node: str) -> str:
        """The one IPv6 address `node` holds: the GUA its primary VNIC was created with.

        The instance was created with `assign_ipv6ip`, so a VNIC reading back
        with none, or with more than one to choose between, is refused rather
        than guessed at: either would put a wrong address in a backend set.
        """
        vnic_id = await self._primary_vnic_id(self.instances[node])
        vnic = await resolve(
            oci.core.get_vnic_output(
                vnic_id=vnic_id,
                # Parented for the provider, as the attachment lookup is.
                opts=pulumi.InvokeOptions(parent=self),
            )
        )
        addresses = [str(address) for address in vnic.ipv6addresses or []]
        if len(addresses) != 1:
            raise ValueError(f'{node} holds {len(addresses)} IPv6 addresses on its primary VNIC, not one')
        return addresses[0]

    async def _primary_vnic_id(self, instance: oci.core.Instance) -> str:
        """The primary VNIC of `instance`.

        Instances expose their attachments rather than their VNICs, so the id
        is read back through the attachment list.
        """
        instance_id, compartment_id = await resolve(instance.id, instance.compartment_id)
        attachments = await resolve(
            oci.core.get_vnic_attachments_output(
                compartment_id=compartment_id,
                instance_id=instance_id,
                # Parented, which is how an invoke inherits this component's
                # provider rather than falling to the disabled default one.
                opts=pulumi.InvokeOptions(parent=self),
            )
        )
        return attachments.vnic_attachments[0].vnic_id
