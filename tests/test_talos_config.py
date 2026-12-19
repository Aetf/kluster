"""What the machine configuration must say.

These assertions are the design's load-bearing claims (declarative/physical.md
§2) in executable form: get any of them wrong and the cluster either does not
come up or comes up quietly insecure.
"""

import fnmatch
import json
import re
import string
import tomllib
from collections.abc import Sequence
from ipaddress import IPv4Address, IPv4Interface, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import Any, cast
from urllib.parse import urlsplit

import pytest
import yaml
from k8s_quantity import quantity

from kluster import conventions
from kluster.components import cilium, talos
from kluster.lib.monitoring import readings

SANS = ['203.0.113.10', 'api.example.test']
SECRETBOX = 'c2VjcmV0Ym94LWtleS1tYXRlcmlhbC0zMi1ieXRlcw=='
#: The gateway's LAN address, as the only party allowed to speak BGP.
PEER = '192.0.2.1/32'
#: A node volume's name. Not a census row: what is held here is how any name
#: renders, and which rows exist is `conventions`' to say.
VOLUME = 'example-data'
#: A node whose thin pool fills a disk of its own: the component's table,
#: `talos.THIN_POOLS`, says which nodes have one and where, and a node takes it
#: by its name.
THIN_POOL_NODE = conventions.HOMELAB_NODE
#: Talos' own partitions on a system disk at the pinned release, v1.13.9: EFI
#: (2,101 MiB), META (1 MiB) and STATE (100 MiB), in either boot layout
#: (`PartitionSizes` in `pkg/machinery/imager/quirks/partitions.go` and
#: `quirks.go`).
TALOS_SYSTEM_PARTITIONS_MIB = 2202
#: What Talos' own disk-size check allows for the partition table and the
#: partitions' alignment (`AllNodesDiskSizes`, `pkg/cluster/check/nodes.go`).
GPT_OVERHEAD_MIB = 10
#: A node's own installer, as an artifact names it. Invented: what is held
#: here is where any installer lands in the configuration.
INSTALLER = 'factory.talos.dev/example-installer/0123abcd:v1.13.9'


def documents(**kwargs: Any) -> list[dict[str, Any]]:
    kwargs.setdefault('installer', INSTALLER)
    kwargs.setdefault('site', conventions.Site.CLOUD)
    kwargs.setdefault('cert_sans', SANS)
    kwargs.setdefault('secretbox_secret', SECRETBOX)
    return [json.loads(patch) for patch in talos.patches(**kwargs)]


def deep_merge(into: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Talos' strategic merge, as far as these patches use it: maps merge, a list is appended to, other leaves win."""
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            deep_merge(cast('dict[str, Any]', into[key]), cast('dict[str, Any]', value))
        elif isinstance(value, list) and isinstance(into.get(key), list):
            into[key] = [*cast('list[Any]', into[key]), *cast('list[Any]', value)]
        else:
            into[key] = value
    return into


def merged(section: str, **kwargs: Any) -> dict[str, Any]:
    """The v1alpha1 documents' `machine` or `cluster` section, as Talos merges them."""
    result: dict[str, Any] = {}
    for document in documents(**kwargs):
        if 'kind' not in document:
            deep_merge(result, document.get(section, {}))
    return result


def firewall(**kwargs: Any) -> list[dict[str, Any]]:
    return [document for document in documents(**kwargs) if str(document.get('kind', '')).startswith('Network')]


def of_kind(kind: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Every document of one kind a node's patches carry."""
    return [document for document in documents(**kwargs) if document.get('kind') == kind]


def node_volumes(**kwargs: Any) -> list[dict[str, Any]]:
    """The node volumes a node's patches mount: its `partition` user volumes."""
    return [volume for volume in of_kind('UserVolumeConfig', **kwargs) if volume['volumeType'] == 'partition']


def uplink(**kwargs: Any) -> dict[str, Any]:
    """The one `LinkConfig` a node's patches carry, and the alias it names."""
    (link,) = of_kind('LinkConfig', **kwargs)
    (alias,) = of_kind('LinkAliasConfig', **kwargs)
    assert link['name'] == alias['name']
    return link


#: The node shapes the component renders: a plain control plane, a control
#: plane carrying a node volume, and the homelab worker with its own address,
#: its BGP peer and its thin pool.
SHAPES: dict[str, dict[str, Any]] = {
    'control-plane': {},
    'node-volume': {'volume': VOLUME},
    'homelab-worker': {
        'role': 'worker',
        'site': conventions.Site.HOME,
        'static_address': talos.STATIC_ADDRESSES[conventions.HOMELAB_NODE],
        'bgp_peer': PEER,
        'hostname': conventions.HOMELAB_NODE,
    },
}

#: What the pinned Talos release (`versions:talos` in Pulumi.yaml, v1.13)
#: deprecates among the fields this component has used, by path into the
#: `v1alpha1` document. Every field of `machine.network` is deprecated there
#: for the multi-document network configuration, so the section itself is
#: refused as well as the two fields named. A pin that moves to a later
#: minor adds what that release deprecates here. v1.14 deprecates much of
#: `machine` and `cluster`, `machine.kubelet` as a whole among it and
#: `machine.nodeLabels` for a `KubeNodeConfig` document v1.13 does not have;
#: that move waits on a provider built on v1.14's machinery
#: (Aetf/kluster-ops#475).
DEPRECATED = [
    ('machine', 'network'),
    ('machine', 'network', 'kubespan'),
    ('machine', 'network', 'interfaces'),
]

#: Where a kubelet mount would sit in `v1alpha1`.
KUBELET_MOUNTS = ('machine', 'kubelet', 'extraMounts')


def holds(document: dict[str, Any], path: tuple[str, ...]) -> bool:
    node: Any = document
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return False
        node = cast('dict[str, Any]', node)[key]
    return True


@pytest.mark.parametrize('path', DEPRECATED, ids=['.'.join(path) for path in DEPRECATED])
@pytest.mark.parametrize('shape', list(SHAPES))
def test_no_patch_carries_a_field_the_pinned_release_deprecates(shape: str, path: tuple[str, ...]) -> None:
    assert [document for document in documents(**SHAPES[shape]) if holds(document, path)] == []


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_node_names_the_installer_it_is_handed_as_its_own(shape: str) -> None:
    """The installer lands where Talos looks for a node's installer, on every shape.

    The provider writes the stock installer there when nothing else does, so
    a shape that dropped the patch would still validate, and would name an
    installer carrying none of the node's extensions.
    """
    assert merged('machine', **SHAPES[shape])['install'] == {'image': INSTALLER}


def test_kubespan_and_kubeprism_are_on() -> None:
    # KubeSpan in its own document, with nothing but `enabled` and the MTU
    # stated: every other setting is Talos' default, and the document's
    # defaults are the ones `machine.network.kubespan` has.
    assert of_kind('KubeSpanConfig') == [
        {'apiVersion': 'v1alpha1', 'kind': 'KubeSpanConfig', 'enabled': True, 'mtu': cilium.chart_values()['MTU']}
    ]
    machine = merged('machine')
    # No kube-proxy exists to fall back on.
    assert machine['features']['kubePrism']['enabled'] is True
    # Which is where the agent, with no kube-proxy, reaches the API server.
    assert machine['features']['kubePrism']['port'] == cilium.chart_values()['k8sServicePort']


# The shape with no arguments is the default, whose MTU the case above holds.
@pytest.mark.parametrize('shape', [shape for shape in SHAPES if SHAPES[shape]])
def test_kubespans_mtu_is_the_one_cilium_is_given(shape: str) -> None:
    """The link Cilium's tunnel crosses has the MTU Cilium is told it has (rfc-007 §4.1).

    rfc-007 §4.1 has Cilium read the same convention rather than detect the
    node's interface, so a document that left the MTU to Talos' default would
    leave the two agreeing only for as long as that default does not move.
    """
    (kubespan,) = of_kind('KubeSpanConfig', **SHAPES[shape])
    assert kubespan['mtu'] == cilium.chart_values()['MTU']


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if arguments.get('role') != 'worker'])
def test_a_control_plane_runs_no_kube_proxy(shape: str) -> None:
    """Cilium replaces kube-proxy, so the control planes install none (rfc-007 §4.2).

    Talos installs kube-proxy unless told not to, and turning it off after
    the first boot is a procedure rather than a configuration change: a
    bootstrap manifest is applied only while its object is missing and never
    deleted, so the DaemonSet stays until a `talosctl upgrade-k8s` prunes it.
    """
    assert merged('cluster', **SHAPES[shape])['proxy'] == {'disabled': True}


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_node_forwards_the_cluster_dns_to_its_own_resolver(shape: str) -> None:
    """Host DNS and its forwarding are stated rather than inherited (rfc-007 §4.2).

    The baseline network policy is shaped around the address the cluster DNS
    forwards to (rfc-007 §4.5), and forwarding is refused without the
    resolver it forwards to, so both are on in every node's configuration.
    """
    assert merged('machine', **SHAPES[shape])['features']['hostDNS'] == {
        'enabled': True,
        'forwardKubeDNSToHost': True,
    }


def test_the_cluster_is_dual_stack_ipv4_first() -> None:
    network = merged('cluster')['network']
    assert ip_network(network['podSubnets'][0]).version == 4
    assert ip_network(network['serviceSubnets'][0]).version == 4
    assert ':' in network['podSubnets'][1]
    assert ':' in network['serviceSubnets'][1]


def test_cilium_installs_itself() -> None:
    # Talos must ship no CNI: nodes stay NotReady until k8s-base lands Cilium.
    assert talos.control_plane_patch(cert_sans=SANS)['cluster']['network']['cni'] == {'name': 'none'}


def test_control_planes_also_carry_workloads() -> None:
    assert talos.control_plane_patch(cert_sans=SANS)['cluster']['allowSchedulingOnControlPlanes'] is True


def test_the_public_apiserver_is_hardened() -> None:
    api_server = talos.control_plane_patch(cert_sans=SANS)['cluster']['apiServer']
    assert api_server['certSANs'] == SANS
    assert api_server['extraArgs']['anonymous-auth'] == 'false'
    assert 'audit-log-path' in api_server['extraArgs']


@pytest.mark.parametrize(
    'shape', [name for name, shape in SHAPES.items() if shape.get('role', 'controlplane') == 'controlplane']
)
def test_a_control_plane_puts_its_sans_into_apids_certificate_as_into_the_apiservers(shape: str) -> None:
    # The two certificates read two fields; a call that verifies apid's
    # against the address it dialed finds only what `machine.certSANs` lists.
    assert merged('machine', **SHAPES[shape])['certSANs'] == SANS
    assert merged('cluster', **SHAPES[shape])['apiServer']['certSANs'] == SANS


def test_a_worker_puts_no_sans_into_either_certificate() -> None:
    # Nothing dials a worker's apid directly: a call reaches it through a
    # control plane, which verifies it by the address the worker holds.
    assert 'certSANs' not in merged('machine', **SHAPES['homelab-worker'])
    assert 'apiServer' not in merged('cluster', **SHAPES['homelab-worker'])


def test_the_kubelet_reserves_room_for_the_node() -> None:
    assert merged('machine')['kubelet']['extraConfig']['systemReserved']


@pytest.mark.parametrize('site', list(conventions.Site))
@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_node_carries_the_site_it_is_declared_at(shape: str, site: conventions.Site) -> None:
    """The label says the site the node is handed, whatever else the node is.

    The label is what a pod that has to be at one site, and a spread over
    sites, are stated against (architecture.md §1.1); a node without it is
    at neither, so a pod held to either one never lands there.
    """
    labels = merged('machine', **{**SHAPES[shape], 'site': site})['nodeLabels']
    assert labels[conventions.SITE_LABEL] == site


def test_a_control_plane_reserves_more_cpu_than_a_worker_and_leaves_its_api_server_room() -> None:
    """etcd's CPU is reserved on the node that runs it, outside the pods' group (nodes.md §1.1).

    The kubelet weighs the pods' control group by the CPU the node leaves
    them, so what a control plane reserves beyond a worker is what keeps
    `/podruntime`, where etcd runs, the larger share against pods that
    saturate the node. The API server is a pod inside the pods' group, so
    what is left still holds its request.
    """
    control_plane = merged('machine')['kubelet']['extraConfig']['systemReserved']
    worker = merged('machine', role='worker')['kubelet']['extraConfig']['systemReserved']
    assert quantity(control_plane['cpu']) > quantity(worker['cpu'])
    requested = merged('cluster')['apiServer']['resources']['requests']
    assert quantity(requested['cpu']) < conventions.NODE_OCPUS - quantity(control_plane['cpu'])


def test_a_control_plane_requests_cpu_and_memory_for_its_api_server_and_no_limit() -> None:
    """The API server's requests are stated, and it carries no limit (nodes.md §1.1).

    Inside the pods' group a pod's CPU weight follows its request, so the
    request is the API server's share against the pods beside it; a limit
    would cap the control plane's own server under load, and a static pod is
    never evicted, so none is needed to keep it off the node's floor.
    """
    resources = merged('cluster')['apiServer']['resources']
    assert set(resources) == {'requests'}
    assert quantity(resources['requests']['cpu']) > 0
    assert quantity(resources['requests']['memory']) > 0


def test_a_control_planes_memory_floor_reservation_and_api_server_fit_the_node() -> None:
    """What a control plane keeps off the pods in memory, its API server's request among it, fits the node (nodes.md §1.1).

    The eviction floor and the kubelet's reservation both count against the
    node's allocatable, and the API server's request is scheduled into what
    they leave, so the three together are under the node's memory.
    """
    kubelet = merged('machine')['kubelet']['extraConfig']
    floor = quantity(kubelet['evictionHard']['memory.available'])
    reserved = quantity(kubelet['systemReserved']['memory'])
    api_server = quantity(merged('cluster')['apiServer']['resources']['requests']['memory'])
    assert floor > 0
    assert floor + reserved + api_server < conventions.NODE_MEMORY_GB * 10**9


@pytest.mark.parametrize('shape', list(SHAPES))
def test_a_node_that_names_an_eviction_threshold_keeps_the_kubelets_others(shape: str) -> None:
    """A node whose kubelet names an `evictionHard` signal merges the kubelet's defaults back in.

    `evictionHard` naming one signal sets every other to zero unless the
    kubelet merges its defaults back in (`mergeDefaultEvictionSettings`,
    `KubeletConfiguration` in Kubernetes v1.36), and one of those is the
    space on the node's disk, etcd's on a control plane.
    """
    kubelet = merged('machine', **SHAPES[shape])['kubelet']['extraConfig']
    if kubelet.get('evictionHard'):
        assert kubelet.get('mergeDefaultEvictionSettings') is True


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if arguments.get('role') != 'worker'])
def test_a_control_plane_pulls_as_many_images_at_once_as_its_boot_volume_takes(shape: str) -> None:
    """The kubelet's pull bound is the one the boot volume's two rates give, beside its reservation.

    Unset, the kubelet pulls every image a burst of scheduling asks for at
    once, and their unpacks stretch etcd's syncs on the same disk into
    seconds (nodes.md §1.2).
    """
    kubelet = merged('machine', **SHAPES[shape])['kubelet']['extraConfig']
    assert kubelet['maxParallelImagePulls'] == talos.image_pull_bound(
        talos.BOOT_VOLUME_SAFE_WRITE_MBPS, talos.BOOT_VOLUME_ONE_WRITER_MBPS
    )
    assert kubelet['systemReserved']


@pytest.mark.parametrize(
    ('safe_mbps', 'writer_mbps'),
    [(12.0, 51.7), (12.0, 12.0), (12.0, 5.0), (12.0, 3.0), (48.0, 12.0), (1.0, 0.3)],
)
def test_the_pulls_at_once_write_within_the_safe_rate_or_are_the_kubelets_fewest(
    safe_mbps: float, writer_mbps: float
) -> None:
    """As many pulls at once as fit within the safe rate, each at one writer's rate, and never fewer than one.

    The rates are invented apart from the first pair: what is held is how
    any two rates size the bound, and which rates the boot volume has is
    the component's to say.
    """
    bound = talos.image_pull_bound(safe_mbps, writer_mbps)
    # The kubelet refuses a bound under one (its `maxParallelImagePulls`).
    assert bound >= 1
    if writer_mbps <= safe_mbps:
        assert bound * writer_mbps <= safe_mbps
        assert (bound + 1) * writer_mbps > safe_mbps
    else:
        assert bound == 1


def test_kubernetes_secrets_are_encrypted_at_rest() -> None:
    # etcd sits in a $0-trust tenancy and its snapshots are designed to leave
    # the site every hour (storage.md §5, nodes.md §5 Tier 0): unencrypted
    # secrets there are the whole cluster's credentials in someone else's
    # storage.
    assert (
        talos.control_plane_patch(cert_sans=SANS, secretbox_secret=SECRETBOX)['cluster']['secretboxEncryptionSecret']
        == SECRETBOX
    )


def test_a_control_plane_without_a_key_says_nothing_about_encryption() -> None:
    # Naming an empty key would disable encryption where the generated
    # configuration would have enabled it; omitting the field leaves Talos'
    # own generated secret in place.
    assert 'secretboxEncryptionSecret' not in talos.control_plane_patch(cert_sans=SANS)['cluster']


@pytest.mark.parametrize('shape', list(SHAPES))
def test_local_path_hands_out_a_user_volume_and_no_kubelet_mount(shape: str) -> None:
    # The StorageClass is k8s-base's; the directory underneath it is machine
    # configuration (storage.md §2). The kubelet sees `/var/mnt` read-only, so
    # the directory has to be a mount of its own there: a `directory` user
    # volume, which Talos mounts at its root under the volume's name. Exactly
    # one, on every node, and nothing but its type stated, since Talos refuses
    # a disk, a filesystem, encryption or mount options for that type.
    directories = [
        volume for volume in of_kind('UserVolumeConfig', **SHAPES[shape]) if volume['volumeType'] == 'directory'
    ]
    assert [f'{conventions.USER_VOLUME_ROOT}/{volume["name"]}' for volume in directories] == [
        conventions.LOCAL_PATH_ROOT
    ]
    assert set(directories[0]) == {'apiVersion', 'kind', 'name', 'volumeType'}
    # A host path a pod reaches is a user volume, and never a kubelet mount
    # (physical.md §2): a base generated for Talos v1.14 carries a
    # `KubeletConfig`, beside which any `machine.kubelet` is refused.
    assert [document for document in documents(**SHAPES[shape]) if holds(document, KUBELET_MOUNTS)] == []


def filter_ips(addresses: Sequence[str], subnets: Sequence[str]) -> list[str]:
    """The addresses a Talos subnet list keeps, folded in order as `net.FilterIPs` folds it (siderolabs/net).

    A subnet adds the addresses it holds that are not kept yet; a negation
    (`!<subnet>`) drops, from what is kept so far, the addresses it holds. A
    negation listed before the subnets it carves from therefore drops
    nothing. Talos filters the kubelet's node IP and etcd's advertised
    addresses with it.
    """
    kept: list[str] = []
    for subnet in subnets:
        network = ip_network(subnet.removeprefix('!'))
        if subnet.startswith('!'):
            kept = [address for address in kept if ip_address(address) not in network]
        else:
            kept += [address for address in addresses if ip_address(address) in network and address not in kept]
    return kept


#: The control-plane shapes, which run an etcd member.
CONTROL_PLANE_SHAPES = [name for name, shape in SHAPES.items() if shape.get('role', 'controlplane') == 'controlplane']


@pytest.mark.parametrize('shape', CONTROL_PLANE_SHAPES)
def test_an_etcd_member_advertises_its_lease_wherever_the_node_network_puts_it(shape: str) -> None:
    """The health gate requires every peer-URL host to be a control-plane address it was given, which is the lease's.

    The advertised list is the rendering's, merged as Talos merges the
    patches and folded in order as Talos folds it, and read against a lease
    at each end of the node network, since where the cloud leases is the
    cloud's choice.
    """
    subnets = cast('list[str]', merged('cluster', **SHAPES[shape])['etcd']['advertisedSubnets'])
    for lease in (str(conventions.VCN_CIDR[1]), str(conventions.VCN_CIDR[-2])):
        assert filter_ips([lease], subnets) == [lease], subnets


def test_a_node_nothing_addresses_is_left_to_its_lease() -> None:
    # Every cloud node: the platform gives it an address, and the machine
    # configuration says nothing about links at all.
    for kind in ('LinkAliasConfig', 'LinkConfig', 'DHCPv4Config', 'DHCPv6Config'):
        assert not of_kind(kind)


def test_the_worker_states_its_own_address_instead_of_leasing_one() -> None:
    # The gateway's FRR neighbor statement, the qbittorrent port forward and
    # day 1's apid endpoint all name this address as a constant; a lease would
    # make each of them a guess — and the cluster VLAN runs no DHCP server to
    # offer one in any case (physical/homelab-host.md §2).
    static = talos.STATIC_ADDRESSES[conventions.HOMELAB_NODE]
    link = uplink(role='worker', static_address=static)
    assert link['addresses'] == [{'address': str(static.address)}]
    # No lease on the link, and none anywhere else: the VLAN has no server.
    assert not of_kind('DHCPv4Config', role='worker', static_address=static)
    assert not of_kind('DHCPv6Config', role='worker', static_address=static)


def test_the_static_address_brings_the_routes_the_lease_used_to() -> None:
    static = talos.STATIC_ADDRESSES[conventions.HOMELAB_NODE]
    link = uplink(role='worker', static_address=static)
    # The subnet route comes from the address carrying the VLAN's prefix
    # rather than /32 — with DHCP off there is no leased subnet route to
    # conflict with, and without one the node cannot reach its own subnet.
    assert IPv4Interface(link['addresses'][0]['address']).network == conventions.CLUSTER_VLAN.v4
    # Everything else was the lease's other job, and now has to be said. The
    # next hop is the gateway's own leg on the same VLAN, which is what makes
    # it reachable without a route to reach it by.
    gateway = static.gateway
    # A route with no destination is the default route for its gateway's
    # family.
    assert link['routes'] == [{'gateway': str(gateway)}]
    assert gateway in conventions.CLUSTER_VLAN.v4
    # Nothing else on the link: its MTU is the platform's.
    assert set(link) == {'apiVersion', 'kind', 'name', 'addresses', 'routes'}


def test_the_link_is_selected_rather_than_named() -> None:
    # `eth0`/`ens3`/`enp1s0` is a property of the PCI topology the platform
    # builds and of the kernel's naming policy; neither is this program's to
    # decide. The alias's selector is shown physical links only, so `true`
    # is "the physical link".
    (alias,) = of_kind('LinkAliasConfig', **SHAPES['homelab-worker'])
    assert alias['selector'] == {'match': 'true'}
    _ = uplink(**SHAPES['homelab-worker'])


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if arguments.get('role') != 'worker'])
def test_a_control_plane_serves_etcds_metrics_where_the_node_proxy_reaches_them(shape: str) -> None:
    """Every control plane's etcd answers plain HTTP on every address of the node.

    Its readers are the API server's node proxy (declarative/physical.md
    §6) and vmagent's node scrape (`components.monitoring`). Both speak the
    `http:` scheme and dial the node's internal address, so a loopback
    listener would answer neither. Either
    family's unspecified address does: etcd listens on `tcp`, where an
    unspecified host is one dual-stack socket. A worker runs no etcd and
    carries none of it (the case below).
    """
    cluster = merged('cluster', **SHAPES[shape])
    (url,) = cast('str', cluster['etcd']['extraArgs']['listen-metrics-urls']).split(',')
    listener = urlsplit(url)
    host = ip_address(listener.hostname or '')

    assert listener.scheme == 'http'
    assert listener.port == conventions.ETCD_METRICS_PORT
    assert host.is_unspecified, host


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if arguments.get('role') != 'worker'])
def test_a_control_plane_lets_the_etcd_snapshots_namespace_ask_talos_for_the_backup_role_alone(shape: str) -> None:
    """Talos issues a pod a certificate for one role, in one namespace (credentials.md §1, rule 3).

    The grant is the field the whole node's configuration holds once every
    patch is merged, so a second patch that widened it -- another role, or
    another namespace -- would show here as well as one that dropped it. The
    grant is the pair the snapshot's `ServiceAccount` is to ask with; that
    Talos knows the role is `test_talos_validate.py`'s to hold, since
    `talosctl validate` refuses a role it does not know.
    """
    assert merged('machine', **SHAPES[shape])['features']['kubernetesTalosAPIAccess'] == {
        'enabled': True,
        'allowedRoles': [conventions.ETCD_SNAPSHOT_GRANT.role],
        'allowedKubernetesNamespaces': [conventions.ETCD_SNAPSHOT_GRANT.namespace],
    }


def test_a_worker_grants_no_talos_access_from_kubernetes() -> None:
    """Talos refuses the feature on a worker's configuration, which therefore says nothing of it."""
    assert 'kubernetesTalosAPIAccess' not in merged('machine', **SHAPES['homelab-worker'])['features']


def test_a_worker_carries_no_control_plane_configuration() -> None:
    cluster = merged('cluster', role='worker')
    # A worker has no apiserver to harden and no etcd to encrypt; the CNI is
    # the control plane's business.
    assert 'apiServer' not in cluster
    assert 'etcd' not in cluster
    assert 'secretboxEncryptionSecret' not in cluster
    assert 'allowSchedulingOnControlPlanes' not in cluster
    # What it does share: the mesh and the subnets. Its `systemReserved` is its own.
    assert ip_network(cluster['network']['podSubnets'][0]).version == 4
    assert of_kind('KubeSpanConfig', role='worker')[0]['enabled'] is True
    # Its disk holds no etcd, so nothing bounds the images its kubelet pulls.
    kubelet = merged('machine', role='worker')['kubelet']['extraConfig']
    assert kubelet['systemReserved']
    assert 'maxParallelImagePulls' not in kubelet


def test_ingress_enumerates_host_ports_only() -> None:
    opened = {port for port, _, _ in openings()}
    assert opened == {opening.port for opening in (*talos.HOST_OPENINGS, *talos.CONTROL_PLANE_OPENINGS)}
    # Among them the two the balancer forwards, from the same structure: an
    # opening the firewall lost would leave a listener forwarding to a port
    # the nodes drop.
    assert set(conventions.MANAGEMENT_PORTS) <= opened
    # No raw port is opened: the BPF datapath answers its Service before
    # nftables sees it (physical.md §2).
    assert RAW_PORTS
    assert not opened & RAW_PORTS


#: The whole internet, one source per family.
INTERNET = {'0.0.0.0/0', '::/0'}

#: The raw ports of the exposure census, which the datapath takes to their
#: pods ahead of the node firewall, unlike the Gateways' ports, whose packets
#: cross it to reach Envoy on the host (rfc-007 §4.3).
RAW_PORTS = {row.port for row in conventions.routes.ports()}

#: The host ports a pod calls besides the kubelet's, each a metrics endpoint
#: on the host network: Cilium's agent, operator and Envoy and Hubble's
#: metrics server at the pinned Cilium chart's defaults, and the node exporter
#: in the pinned monitoring chart. Facts about the pinned releases, so the test
#: states them rather than reading them back out of the module under test.
POD_REACHED = (9962, 9963, 9964, 9965, 9100)

#: KubeSpan's WireGuard listen port. Talos fixes it and offers no knob, and
#: WireGuard runs over UDP; both are facts about the software, so the test
#: states them rather than reading them back out of the module under test.
KUBESPAN = (51820, 'udp')

#: The kubelet's API port, Kubernetes' own default.
KUBELET_PORT = 10250

#: The DHCPv6 client's port (RFC 8415 §7.2), and where its server answers
#: from: the link, which no packet from beyond it can claim to come from.
DHCPV6_CLIENT = (546, 'udp')
LINK_LOCAL = ip_network('fe80::/10')

#: The cluster's own ranges, as the design names them (physical.md §2).
CLUSTER: list[IPv4Network | IPv6Network] = [
    conventions.VCN_CIDR,
    conventions.CLUSTER_VLAN.v4,
    conventions.POD_CIDR_V4,
    conventions.POD_CIDR_V6,
]


def inside(network: IPv4Network | IPv6Network, ranges: Sequence[IPv4Network | IPv6Network]) -> bool:
    """Whether `network` falls within one of `ranges` of its own family."""
    if isinstance(network, IPv4Network):
        return any(isinstance(ranged, IPv4Network) and network.subnet_of(ranged) for ranged in ranges)
    return any(isinstance(ranged, IPv6Network) and network.subnet_of(ranged) for ranged in ranges)


def openings(**kwargs: Any) -> list[tuple[int, str, set[str]]]:
    """Each port a node's firewall opens, with its protocol and its sources."""
    return [
        (port, rule['portSelector']['protocol'], {entry['subnet'] for entry in rule['ingress']})
        for rule in firewall(**kwargs)
        if rule['kind'] == 'NetworkRuleConfig'
        for port in rule['portSelector']['ports']
    ]


@pytest.mark.parametrize('shape', list(SHAPES))
def test_the_internet_reaches_the_host_on_the_management_ports_kubespan_and_the_gateways_alone(shape: str) -> None:
    """The node firewall is the only filter on ports in front of a public node (physical.md §2).

    The subnet's list narrows no port, so a port this firewall opens to the
    internet is open to it, and one it leaves closed is closed only here. The
    default-deny document is what makes every other port closed: without it
    Talos builds no chain for the ports no rule names.
    """
    assert of_kind('NetworkDefaultActionConfig', **SHAPES[shape]) == [
        {'apiVersion': 'v1alpha1', 'kind': 'NetworkDefaultActionConfig', 'ingress': 'block'}
    ]
    # Public is anything not confined to the cluster, the link, or the
    # shape's BGP peer: a source outside them reaches the node from the
    # internet however it is spelled.
    confined = [*CLUSTER, LINK_LOCAL, *(ip_network(peer) for peer in [SHAPES[shape].get('bgp_peer')] if peer)]
    public = [
        (port, protocol, sources)
        for port, protocol, sources in openings(**SHAPES[shape])
        if not all(inside(ip_network(source), confined) for source in sources)
    ]

    assert {(port, protocol) for port, protocol, _ in public} == {
        *((port, 'tcp') for port in conventions.MANAGEMENT_PORTS),
        KUBESPAN,
        *((port, 'tcp') for port in conventions.GATEWAY_PORTS),
    }
    # Both families: a node is dual-stack, and a client or a peer may come at
    # it over either.
    assert all(sources >= INTERNET for _, _, sources in public)


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_node_opens_each_gateway_port_to_the_whole_internet(shape: str) -> None:
    """A Gateway's listener is a host socket, so its port crosses the firewall (rfc-007 §4.3).

    The datapath hands a Gateway's packets up the host's stack to the node's
    Envoy, and the ingress chain drops whatever no rule admits, the
    balancer's health check with it. Every node opens every such port, over
    TCP, to both families' whole range: on a cloud node those ports are the
    internet's by design.
    """
    opened = {(port, protocol): sources for port, protocol, sources in openings(**SHAPES[shape])}
    for field, port in zip(conventions.GatewayPorts._fields, conventions.GATEWAY_PORTS, strict=True):
        assert opened.get((port, 'tcp')) == INTERNET, field


@pytest.mark.parametrize('shape', list(SHAPES))
def test_the_kubelet_answers_the_cluster_alone(shape: str) -> None:
    """Its callers are the apiserver and pods; nothing outside the cluster needs it (physical.md §2).

    A caller whose traffic rides KubeSpan arrives on `kubespan`, which the
    ingress chain accepts ahead of every rule. What reaches the rule is a pod's
    call, carrying a pod-range source, and a node's call over a path that is
    not tunnelled, carrying a node-network source.
    """
    (sources,) = [sources for port, _, sources in openings(**SHAPES[shape]) if port == KUBELET_PORT]

    assert not sources & INTERNET
    assert all(inside(ip_network(source), CLUSTER) for source in sources), sources
    assert {str(conventions.POD_CIDR_V4), str(conventions.POD_CIDR_V6)} <= sources


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_port_a_pod_calls_answers_whom_the_kubelet_answers(shape: str) -> None:
    """A host port a pod reaches is opened from the cluster's own ranges and nothing else (rfc-007 §4.3).

    The scraper is a pod. Its call to another node is masqueraded to a node
    address and enters on `kubespan`, ahead of every rule, but its call to
    its own node arrives on the pod's device from the pod's address, which
    is why the kubelet's opening names the pod ranges. Every other port a pod
    calls takes exactly the kubelet's sources, so none of them is wider and
    none leaves a pod out.
    """
    opened = openings(**SHAPES[shape])
    (kubelet,) = [sources for port, _, sources in opened if port == KUBELET_PORT]
    for reached in POD_REACHED:
        assert [(protocol, sources) for port, protocol, sources in opened if port == reached] == [('tcp', kubelet)], (
            reached
        )


def admitted(port: int, protocol: str, address: IPv4Address | IPv6Address, **kwargs: Any) -> bool:
    """Whether a node's rendered firewall admits a connection from `address` to `port`: some opening's source holds it."""
    return any(
        address in ip_network(source)
        for opened, opened_protocol, sources in openings(**kwargs)
        if (opened, opened_protocol) == (port, protocol)
        for source in sources
        if ip_network(source).version == address.version
    )


#: A pod's address in each family, from the pod ranges' own declaration.
POD_ADDRESSES = (conventions.POD_CIDR_V4[10], conventions.POD_CIDR_V6[10])

#: Addresses of the cluster outside both pod ranges: a cloud node's, the
#: homelab worker's, and an internet host's of each family.
NOT_POD_ADDRESSES = (
    conventions.VCN_CIDR[10],
    conventions.CLUSTER_VLAN.v4[10],
    ip_address('203.0.113.7'),
    ip_address('2001:db8::7'),
)


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if arguments.get('role') != 'worker'])
def test_a_pod_on_a_control_plane_reaches_its_nodes_etcd_metrics_and_nothing_else_does_through_the_rules(
    shape: str,
) -> None:
    """A scraper running on a control plane calls its own node's listener from its pod address (physical.md §2).

    That call arrives on the pod's device, not on `kubespan`, so only an
    opening admits it. The opening names the pod ranges and no other source:
    a node's own network reaches the listener over KubeSpan, which the chain
    accepts ahead of every rule, and nothing outside the cluster reaches it.
    """
    port = conventions.ETCD_METRICS_PORT

    for address in POD_ADDRESSES:
        assert admitted(port, 'tcp', address, **SHAPES[shape]), address
    for address in NOT_POD_ADDRESSES:
        assert not admitted(port, 'tcp', address, **SHAPES[shape]), address


def test_a_worker_runs_no_etcd_and_opens_nothing_to_its_metrics_port() -> None:
    port = conventions.ETCD_METRICS_PORT

    assert not [opened for opened, _, _ in openings(**SHAPES['homelab-worker']) if opened == port]


@pytest.mark.parametrize('shape', list(SHAPES))
def test_the_dhcpv6_client_hears_its_server_on_the_link(shape: str) -> None:
    """A cloud node's IPv6 address is leased over DHCPv6, renewed and re-leased at every boot.

    The client solicits the multicast group and the server replies from its
    own address, so the Reply matches no connection-tracking entry and arrives
    as new traffic, which default-deny drops without an opening. Every shape
    carries it: the machine configuration does not know which platform leases
    an address, and the opening admits nothing from beyond the link.
    """
    assert [(port, protocol, sources) for port, protocol, sources in openings(**SHAPES[shape]) if port == 546] == [
        (*DHCPV6_CLIENT, {str(LINK_LOCAL)})
    ]


def test_every_rule_names_itself_uniquely_even_on_a_shared_port() -> None:
    """Talos refuses two network rule documents of one name.

    The recorded fallback puts the exposure census's raw ports, which a
    Service's pods answer, into the firewall, and the census serves 22000
    over both protocols.
    """
    extra = [talos.Opening(22000, 'tcp', talos.ANYWHERE), talos.Opening(22000, 'udp', talos.ANYWHERE)]
    names = [rule['name'] for rule in talos.ingress_firewall_documents(extra) if rule['kind'] == 'NetworkRuleConfig']

    assert len(names) == len(set(names)), names


def bgp_rules(**kwargs: Any) -> list[dict[str, Any]]:
    return [
        rule
        for rule in firewall(**kwargs)
        if rule['kind'] == 'NetworkRuleConfig' and talos.BGP_PORT in rule['portSelector']['ports']
    ]


def test_the_homelab_worker_takes_bgp_from_the_gateway_alone() -> None:
    rules = bgp_rules(role='worker', bgp_peer=PEER)
    assert len(rules) == 1
    # An open BGP port would let anything on the LAN inject routes into the
    # cluster's own address pools (cluster-infra.md §2).
    assert rules[0]['ingress'] == [{'subnet': PEER}]


def test_nobody_else_speaks_bgp() -> None:
    assert not bgp_rules()


def test_a_node_volume_is_one_partition_filling_the_disk_that_is_not_the_boot_disk() -> None:
    (volume,) = node_volumes(volume=VOLUME)
    # Named for the volume: Talos mounts it at `/var/mnt/<name>` and finds it
    # again on every boot by the partition label `u-<name>` it wrote.
    assert volume['name'] == VOLUME
    # A partition, stated: a `disk` volume is located by its selector with
    # `system_disk` unbound, so it could never find the disk by exclusion.
    assert volume['volumeType'] == 'partition'
    # The one disk that is not the boot disk, which is one disk because a node
    # carries at most one volume.
    assert volume['provisioning']['diskSelector'] == {'match': '!system_disk'}
    # The whole of it, and the whole of it again after a resize.
    assert volume['provisioning']['maxSize'] == '100%'
    assert volume['provisioning']['grow'] is True
    # Stated, because a volume found carrying another filesystem is refused
    # rather than mounted: a default that moved would strand every volume.
    assert volume['filesystem'] == {'type': 'xfs'}
    # No encryption, and no mount options beyond Talos' own: every key source
    # binds the dataset to a machine a rebuild replaces or to the instance's
    # own metadata (storage.md §6).
    assert set(volume) == {'apiVersion', 'kind', 'name', 'volumeType', 'provisioning', 'filesystem'}


def test_a_node_volume_labels_its_node() -> None:
    # What the pod consuming the volume's class selects, so that no workload
    # names the node itself (rfc-002 §10.5).
    assert merged('machine', volume=VOLUME)['nodeLabels'][conventions.NODE_VOLUME_LABEL] == VOLUME


@pytest.mark.parametrize('shape', [shape for shape, arguments in SHAPES.items() if 'volume' not in arguments])
def test_a_node_without_a_volume_mounts_no_node_volume_and_carries_no_label(shape: str) -> None:
    assert not node_volumes(**SHAPES[shape])
    assert conventions.NODE_VOLUME_LABEL not in merged('machine', **SHAPES[shape])['nodeLabels']


def gib(size: str) -> int:
    """A Talos byte size written in whole GiB, as the component writes a stated one."""
    found = re.fullmatch(r'(\d+)GiB', size)
    assert found is not None, f'{size!r} is not written in whole GiB'
    return int(found[1])


def thin_pool_node(hostname: str) -> dict[str, Any]:
    """How a node of `talos.THIN_POOLS` is rendered: under its name, in its role."""
    return {'hostname': hostname, 'role': 'worker' if hostname == conventions.HOMELAB_NODE else 'controlplane'}


def test_a_thin_pool_on_a_disk_of_its_own_fills_it_and_leaves_ephemeral_alone() -> None:
    (volume,) = of_kind('RawVolumeConfig', role='worker', hostname=THIN_POOL_NODE)
    # One name on every node with a thin pool: Talos labels the partition
    # `r-<name>`, which the thin pool's builder finds on whichever node it runs.
    assert volume['name'] == conventions.THIN_POOL_VOLUME
    assert volume['provisioning']['diskSelector'] == {'match': talos.THIN_POOLS[THIN_POOL_NODE].disk}
    # The whole disk, and the whole of it again after the disk grows.
    assert volume['provisioning']['maxSize'] == '100%'
    assert volume['provisioning']['grow'] is True
    # Raw: no filesystem and no encryption, since the volume group is built
    # on the partition itself.
    assert set(volume) == {'apiVersion', 'kind', 'name', 'provisioning'}
    # The pool leaves the system disk to EPHEMERAL, which fills it.
    assert not of_kind('VolumeConfig', role='worker', hostname=THIN_POOL_NODE)


@pytest.mark.parametrize('node', conventions.CLOUD_NODES)
def test_a_control_planes_thin_pool_is_a_fixed_partition_of_its_boot_volume_beside_a_capped_ephemeral(
    node: str,
) -> None:
    (volume,) = of_kind('RawVolumeConfig', hostname=node)
    assert volume['name'] == conventions.THIN_POOL_VOLUME
    # The disk the node booted from, in Talos' own expression for it.
    assert volume['provisioning']['diskSelector'] == {'match': 'system_disk'}
    # One size, made whole or not at all: Talos makes a partition as large as
    # the room it finds between its least and its most, so a least below the
    # most could make a smaller pool.
    assert volume['provisioning']['minSize'] == volume['provisioning']['maxSize']
    assert gib(volume['provisioning']['maxSize']) == conventions.CONTROL_PLANE_THIN_POOL_GIB
    assert not volume['provisioning'].get('grow', False)
    assert set(volume) == {'apiVersion', 'kind', 'name', 'provisioning'}
    # EPHEMERAL states its size beside it, and nothing else: it stays on the
    # system disk it takes by default, and grows up to its cap.
    (ephemeral,) = of_kind('VolumeConfig', hostname=node)
    assert ephemeral['name'] == 'EPHEMERAL'
    assert ephemeral['provisioning'] == {'maxSize': f'{conventions.CONTROL_PLANE_EPHEMERAL_GIB}GiB'}
    assert set(ephemeral) == {'apiVersion', 'kind', 'name', 'provisioning'}


def test_a_control_planes_ephemeral_and_thin_pool_fit_its_boot_volume_beside_talos_own_partitions() -> None:
    # OCI's GB is 2**30 bytes: the 50 GB boot volume's EPHEMERAL reads
    # 47.8 GiB once Talos' own partitions are taken from it.
    room = conventions.NODE_BOOT_VOLUME_GB * 1024 - TALOS_SYSTEM_PARTITIONS_MIB - GPT_OVERHEAD_MIB
    taken = (conventions.CONTROL_PLANE_EPHEMERAL_GIB + conventions.CONTROL_PLANE_THIN_POOL_GIB) * 1024
    # Each volume finds its own size free beside the other's.
    assert taken <= room


@pytest.mark.parametrize('node', list(talos.THIN_POOLS))
def test_a_node_with_a_thin_pool_loads_its_module_and_carries_the_thin_pool_label(node: str) -> None:
    machine = merged('machine', **thin_pool_node(node))
    # Talos loads no device-mapper target on demand, and a thin pool cannot be
    # created without this one.
    assert {'name': 'dm_thin_pool'} in machine['kernel']['modules']
    assert machine['nodeLabels'][conventions.THIN_POOL_LABEL] == conventions.THIN_POOL_VOLUME


@pytest.mark.parametrize(
    'shape', [shape for shape, arguments in SHAPES.items() if arguments.get('hostname') not in talos.THIN_POOLS]
)
def test_a_node_without_a_thin_pool_carries_nothing_of_one(shape: str) -> None:
    assert not of_kind('RawVolumeConfig', **SHAPES[shape])
    assert not of_kind('VolumeConfig', **SHAPES[shape])
    machine = merged('machine', **SHAPES[shape])
    assert conventions.THIN_POOL_LABEL not in machine['nodeLabels']
    assert 'kernel' not in machine


def test_a_node_volume_is_mounted_where_conventions_says_it_is() -> None:
    # The seam between Talos and the path every consumer is written against.
    # Talos mounts a user volume at `constants.UserVolumeMountPoint` joined
    # with its name, and nothing in the document can move it; the suite cannot
    # import Talos' constant, so this literal is it.
    assert conventions.node_volume_mount(VOLUME) == '/var/mnt/' + VOLUME


#: The one path in `machine.files` Talos reads as a CRI configuration part,
#: merged into the configuration containerd imports through its own `/etc`
#: file resource rather than as a user file under `/var`: `/etc` joined with
#: `constants.CRICustomizationConfigPart`, in
#: `WriteUserFiles` at Talos v1.13.9. The suite cannot import Talos'
#: constant, so this literal is it.
CRI_PART = '/etc/cri/conf.d/20-customization.part'

#: Where `WriteUserFiles` creates a file anywhere but `CRI_PART`: under
#: `/var`, and nowhere else. A `create` outside it fails the boot task that
#: writes the files.
CREATABLE = '/var/'

#: The names the kernel's SCSI disk driver gives the first 26 disks it finds,
#: in the order it finds them (`sd_format_disk_name`); a partition's name is
#: its disk's and its number. A cloud node's boot volume and node volume are
#: SCSI disks, and a node holds at most one node volume.
SCSI_DISKS = [f'sd{letter}' for letter in string.ascii_lowercase]

#: containerd's tasks service, the plugin whose `blockio_config_file` names
#: the class file (`plugins/services/tasks/local.go` at containerd v2.2.7).
TASKS_SERVICE = 'io.containerd.service.v1.tasks-service'

#: goresctrl's blockio configuration at v0.10.0, the release containerd
#: v2.2.7 vendors: the fields of `Config` and of `DevicesParameters`
#: ([`pkg/blockio/config.go`](https://github.com/intel/goresctrl/blob/v0.10.0/pkg/blockio/config.go)).
#: containerd loads its class file with `SetConfigFromFile`, which decodes it
#: with `sigs.k8s.io/yaml`'s `UnmarshalStrict`, so a key neither type declares
#: refuses the whole file and leaves blockio disabled. Every field but
#: `Devices` is a Go string, which the decoder fills from a YAML number too,
#: and which goresctrl parses as a Kubernetes quantity
#: (`parseAndValidateQuantity` in `pkg/blockio/blockio.go`).
GORESCTRL_CONFIG = frozenset({'Classes'})
GORESCTRL_DEVICES_PARAMETERS = frozenset(
    {'Devices', 'ThrottleReadBps', 'ThrottleWriteBps', 'ThrottleReadIOPS', 'ThrottleWriteIOPS', 'Weight'}
)

#: The configuration example in goresctrl's package documentation at the same
#: release (`pkg/blockio/blockio.go`), its comments dropped. The reader below
#: has to accept it, which is what keeps the reader goresctrl's.
GORESCTRL_EXAMPLE = """
Classes:
  LowPrioThrottled:
    - Weight: 80
    - Devices:
        - /dev/sd[a-z]
        - /dev/vd[a-z]
      ThrottleReadBps: 50M
      ThrottleWriteBps: 10M
      ThrottleReadIOPS: 10k
      ThrottleWriteIOPS: 5k
      Weight: 50
    - Devices:
        - /dev/disk/by-id/*SSD*
      ThrottleReadBps: 100M
      ThrottleWriteBps: 40M
      Weight: 50
  HighPrioFullSpeed:
    - Weight: 400
"""

#: A Kubernetes quantity as `resource.ParseQuantity` reads one, unsigned: a
#: decimal number and at most one suffix, binary, decimal or an exponent.
#: goresctrl reads a signed one too and drops a negative rate with a warning,
#: leaving the class registered without that cap, so the reader refuses a
#: sign.
QUANTITY = re.compile(r'(\d+(\.\d*)?|\.\d+)(Ki|Mi|Gi|Ti|Pi|Ei|n|u|m|k|M|G|T|P|E|[eE][+-]?\d+)?')


def goresctrl_classes(text: str) -> dict[str, list[dict[str, object]]]:
    """The classes a class file declares, read as goresctrl reads it; a file goresctrl refuses raises.

    Stricter than goresctrl in one respect: Go's decoder matches a key to a
    field ignoring case, and this reader takes a field's own spelling alone.
    """
    loaded: object = yaml.safe_load(text)
    if not isinstance(loaded, dict):
        raise ValueError(f'the class file is no mapping: {loaded!r}')
    config = cast('dict[str, object]', loaded)
    unknown = set(config) - GORESCTRL_CONFIG
    if unknown:
        raise ValueError(f'goresctrl refuses the unknown keys {sorted(unknown)}')
    classes: object = config.get('Classes') or {}
    if not isinstance(classes, dict):
        raise ValueError(f'`Classes` is no mapping: {classes!r}')
    read: dict[str, list[dict[str, object]]] = {}
    for name, entries in cast('dict[str, object]', classes).items():
        if not isinstance(entries, list | None):
            raise ValueError(f'class {name!r} is no list: {entries!r}')
        read[name] = []
        for entry in cast('list[object]', entries or []):
            if not isinstance(entry, dict):
                raise ValueError(f'an entry of {name!r} is no mapping: {entry!r}')
            parameters = cast('dict[str, object]', entry)
            unknown = set(parameters) - GORESCTRL_DEVICES_PARAMETERS
            if unknown:
                raise ValueError(f'goresctrl refuses the unknown keys {sorted(unknown)} in {name!r}')
            devices = parameters.get('Devices')
            if devices is not None and not (
                isinstance(devices, list) and all(isinstance(device, str) for device in cast('list[object]', devices))
            ):
                raise ValueError(f'`Devices` of {name!r} is no list of paths: {devices!r}')
            for field, value in parameters.items():
                if field != 'Devices' and not (isinstance(value, str | int) and QUANTITY.fullmatch(str(value))):
                    raise ValueError(f'`{field}` of {name!r} is no quantity: {value!r}')
            read[name].append(parameters)
    return read


def written(**kwargs: Any) -> dict[str, dict[str, Any]]:
    """The files a node's configuration has Talos write at boot, by path; two at one path are refused.

    Talos fails the boot task that writes the files on a second CRI part,
    and a second file at a path overwrites the first.
    """
    files = cast('list[dict[str, Any]]', merged('machine', **kwargs).get('files', []))
    paths = [file['path'] for file in files]
    assert len(set(paths)) == len(paths), f'two files at one path: {sorted(paths)}'
    return {file['path']: file for file in files}


def blockio_classes(**kwargs: Any) -> dict[str, list[dict[str, object]]]:
    """The blockio classes a node's containerd loads: the file its CRI part names, read as goresctrl reads it."""
    files = written(**kwargs)
    part = tomllib.loads(files[CRI_PART]['content'])
    return goresctrl_classes(files[part['plugins'][TASKS_SERVICE]['blockio_config_file']]['content'])


def runs_etcd(shape: str) -> bool:
    """Whether a node shape's configuration runs an etcd member."""
    return 'etcd' in merged('cluster', **SHAPES[shape])


def test_the_class_reader_reads_goresctrls_own_example_and_refuses_a_field_goresctrl_lacks() -> None:
    """The control for the reader the class file is held to below."""
    classes = goresctrl_classes(GORESCTRL_EXAMPLE)
    assert set(classes) == {'LowPrioThrottled', 'HighPrioFullSpeed'}
    assert classes['LowPrioThrottled'][1]['ThrottleWriteIOPS'] == '5k'
    with pytest.raises(ValueError, match='ThrottleWriteBandwidth'):
        _ = goresctrl_classes('Classes:\n  c:\n    - Devices: [/dev/sda]\n      ThrottleWriteBandwidth: 1M\n')
    with pytest.raises(ValueError, match='no quantity'):
        _ = goresctrl_classes('Classes:\n  c:\n    - Devices: [/dev/sda]\n      ThrottleWriteBps: fast\n')
    with pytest.raises(ValueError, match='no quantity'):
        _ = goresctrl_classes('Classes:\n  c:\n    - Devices: [/dev/sda]\n      ThrottleWriteBps: "-5"\n')


@pytest.mark.parametrize('rates', [(0, 20), (800_000, 0), (-1, 20), (800_000, -1)])
def test_a_class_refuses_a_rate_that_is_not_positive(rates: tuple[int, int]) -> None:
    """goresctrl drops a negative cap and leaves the class without it, and a cap of zero stops every write."""
    write_bps, write_iops = rates
    with pytest.raises(ValueError, match='positive'):
        _ = conventions.BlockioClass(name='example', write_bps=write_bps, write_iops=write_iops)


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_node_creates_its_files_where_talos_creates_one(shape: str) -> None:
    """Each file is the CRI part or under `/var`: Talos creates none elsewhere, and fails its boot task on one."""
    files = written(**SHAPES[shape])
    assert files
    for path, file in files.items():
        assert path == CRI_PART or path.startswith(CREATABLE), path
        assert file['op'] == 'create'


@pytest.mark.parametrize('shape', list(SHAPES))
def test_every_nodes_containerd_reads_the_class_file_the_node_writes(shape: str) -> None:
    """The CRI part names a file the configuration writes, and that file declares the class a pod names, in goresctrl's format.

    A pod naming a class its node's containerd lacks is refused at creation,
    so every node carries the class, the worker included (nodes.md §1.2).
    """
    assert set(blockio_classes(**SHAPES[shape])) == {conventions.ETCD_DISK_WRITER.name}


@pytest.mark.parametrize('shape', [shape for shape in SHAPES if runs_etcd(shape)])
def test_a_node_that_runs_etcd_caps_writes_to_every_whole_disk_and_no_partition(shape: str) -> None:
    """The class caps every whole disk, the disk etcd shares among them, at the rates `conventions` gives (nodes.md §1.2).

    The kernel names a node's disks in the order it probes them, so the boot
    volume the readings watch is `sda` only while it is found first; every
    whole disk is capped, so it is capped whichever name it takes. No
    partition is named: `io.max` refuses one. Python's `fnmatch` and Go's
    `filepath.Glob`, which goresctrl matches with, agree on literals and on
    a bracketed range.
    """
    (entry,) = blockio_classes(**SHAPES[shape])[conventions.ETCD_DISK_WRITER.name]
    devices = cast('list[str]', entry['Devices'])

    def capped(name: str) -> bool:
        return any(fnmatch.fnmatchcase(f'/dev/{name}', device) for device in devices)

    boot = readings.BOOT_DEVICE.removeprefix('device="').removesuffix('"')
    assert boot in SCSI_DISKS
    for disk in SCSI_DISKS:
        assert capped(disk), disk
        for partition in (1, 4, 15):
            assert not capped(f'{disk}{partition}'), f'{disk}{partition}'
    assert set(entry) == {'Devices', 'ThrottleWriteBps', 'ThrottleWriteIOPS'}
    # Plain numbers, which `int` alone reads: a suffix would fail here.
    assert int(str(entry['ThrottleWriteBps'])) == conventions.ETCD_DISK_WRITER.write_bps
    assert int(str(entry['ThrottleWriteIOPS'])) == conventions.ETCD_DISK_WRITER.write_iops


@pytest.mark.parametrize('shape', [shape for shape in SHAPES if not runs_etcd(shape)])
def test_a_node_that_runs_no_etcd_carries_the_class_empty(shape: str) -> None:
    """A pod in the class starts there and is not capped: the node's disk holds no etcd."""
    assert blockio_classes(**SHAPES[shape]) == {conventions.ETCD_DISK_WRITER.name: []}
