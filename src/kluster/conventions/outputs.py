"""Stack outputs, by name: what crosses a stack boundary as a machine fact.

A stack output carries a machine fact — an address the cloud handed out, a
credential a program generated — and the fact is not a convention
(declarative/README.md §2).
Its *name* is: the exporting program writes under it, and every reader asks by
it — a StackReference in another stack program, a state read in the
`credentials` command — with nothing but the string between them. A name
spelled in each program separately drifts silently: a rename in the exporter
leaves a StackReference reading an absent output as `None` and a state read
finding nothing, and neither is caught at declaration. So the names are one
enumeration per exporting stack here, the one package a stack program and a
script can both import (style/pulumi.md), and each side reads its half from
the same member.
"""

from __future__ import annotations

from enum import nonmember, unique
from types import MappingProxyType

from kluster.conventions.identity import Name

#: The name a cloud node's boot volume is under in `volume_ids`, beside the rows
#: of `cloud.NODE_VOLUMES`, so no row may take it.
BOOT_VOLUME = 'boot'


@unique
class _PhysicalOutputs(Name):
    """The `physical` stack's exports, under the names every reader asks for them by; bound as `PHYSICAL_OUTPUTS`.

    One member per export, and no two share a name: `unique` refuses that at
    import. A reader that needs a fact the stack does not publish adds a
    member here and an export there, in that order: the enumeration is the
    contract and the export is its implementation, which is held equal to
    `set(PHYSICAL_OUTPUTS)`.
    """

    cluster_endpoint = 'cluster_endpoint'
    """The load balancer's public IPv4: the cluster endpoint."""
    cluster_endpoint_v6 = 'cluster_endpoint_v6'
    """The load balancer's public IPv6."""
    vip1 = 'vip1'
    """The reserved public IPv4 of the dedicated VIP's node.

    OCI 1:1-NATs it onto that node's entry of `node_private_ips`.
    """
    node_private_ips = 'node_private_ips'
    """Cloud node name → its VCN address."""
    node_guas = 'node_guas'
    """Cloud node name → the one GUA its primary VNIC holds.

    The `internet` pool's IPv6 members (rfc-007 §4.4), beside each node's
    private address; the balancer's IPv6 backends name the same addresses.
    """
    worker_gua = 'worker_gua'
    """The homelab worker's GUA, derived from the site's delegated prefix as the run reads it.

    The worker's own pool's IPv6 member, beside its IPv4, which is a
    convention (`HOMELAB_NODE_IPV4`): `k8s-base` declares the pool from it,
    `apps` hands it to a `SiteForward` port's Service, whose address the
    site's forward and pinhole end at (rfc-008 §4.1), and `dns` publishes it
    at the home site's front (`FRONT_HOME`).
    """
    host_guas = 'host_guas'
    """A host's label → its global address, for each host the internet reaches by ssh (`hosts.ssh_entries`).

    Derived as `worker_gua` is, on the /64 of the host's own network.
    """
    delegated_prefix = 'delegated_prefix'
    """The site's delegated prefix with its length, as the run reads it off the gateway (physical/gateway.md §4.2).

    A reader that needs the prefix asks for this and derives none from
    `worker_gua`, which says which /64 the worker is on and nothing of the
    length the ISP delegates.
    """
    volume_ids = 'volume_ids'
    """Cloud node name → volume name → that volume's OCID, for every volume the node holds.

    A node's boot volume is under `BOOT_VOLUME`, and each row of
    `cloud.NODE_VOLUMES` under its own name, on the node it is attached to.
    OCI names a volume in its block-volume metrics by its OCID alone, so this
    is what turns a series back into a node and a volume that `conventions`
    names; a replaced volume gets a new OCID and keeps its names.
    """
    vnic_ids = 'vnic_ids'
    """Cloud node name → its primary VNIC's OCID.

    OCI names a VNIC in its VNIC metrics by its OCID alone, so this is what
    turns a series back into a node; a rebuilt node gets a new VNIC, and a
    new OCID with it.
    """
    kubeconfig = 'kubeconfig'
    """The cluster-admin kubeconfig, secret; `k8s-base` and `apps` are built on it."""
    talosconfig = 'talosconfig'
    """The Talos client configuration, secret."""
    kubernetes_version = 'kubernetes_version'
    """The Kubernetes release tag every node's machine configuration names (`versions:kubernetes`)."""
    backup_bucket = 'backup_bucket'
    """The shared backup bucket's name (storage.md §4), on the account that is not the cloud's."""
    backup_endpoint = 'backup_endpoint'
    """The S3 endpoint of that account, which serves every backup bucket."""
    backup_keys = 'backup_keys'
    """Scope → the application key that scope's consumer authenticates with, over every backup bucket."""
    ci_zerotier_identity_physical = 'ci_zerotier_identity_physical'
    """The join credential of the `ci-physical` overlay member, secret; see `ci_identity`."""
    ci_zerotier_identity_dns = 'ci_zerotier_identity_dns'
    """The join credential of the `ci-dns` overlay member, secret; see `ci_identity`."""
    ci_identity = nonmember(
        MappingProxyType({'ci-physical': ci_zerotier_identity_physical, 'ci-dns': ci_zerotier_identity_dns})
    )
    """Overlay roster member → the export carrying that member's join credential.

    Keyed by the roster name of the continuous-integration member
    (`overlay.CI_MEMBERS`), one per joining stack: the `credentials derived
    sync` command pushes each into the `ZEROTIER_IDENTITY` secret of the
    Environments whose jobs join with it (credentials.md §3, gateway.md §2.6).
    The mapping is written out rather than derived from the member's name so
    that a roster rename this table does not follow fails the run instead of
    quietly renaming the contract.
    """
    overlay_network_id = 'overlay_network_id'
    """The overlay network's id, as ZeroTier Central gave it to the network `physical` declares.

    What a client joins by and what Central's API names the network by. It is
    no secret: joining takes an authorized member, not knowledge of the id.
    """


PHYSICAL_OUTPUTS = _PhysicalOutputs


@unique
class _DnsOutputs(Name):
    """The `dns` stack's exports, under the names every reader asks for them by; bound as `DNS_OUTPUTS`.

    What `PHYSICAL_OUTPUTS` is for `physical`, for `dns`. One member per
    export, and no two share a name: `unique` refuses that at import.
    """

    zone_ids = 'zone_ids'
    """Zone name → the identifier Cloudflare assigned it, which a public record is declared in (dns.md §1)."""


DNS_OUTPUTS = _DnsOutputs
