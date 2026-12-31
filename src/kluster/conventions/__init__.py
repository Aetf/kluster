"""Cluster-wide conventions: the names, labels, and addresses every stack agrees on.

Conventions are code, not stack outputs (declarative/README.md §2): a
cross-stack-referenced singleton gets an explicit name from this package with
autonaming disabled, so `apps` can address a `k8s-base` gateway (or a
`physical` bucket layout) without a StackReference. StackReferences carry only
machine facts — node IPs, volume OCIDs — and only plain ones: a secret such as the
kubeconfig is elided across `physical`'s passphrase, and reaches `k8s-base` and
`apps` as a copy in their own configuration (credentials.md §3).

What belongs here: a value the program must agree on with itself, an
identifier that a provider assigns once and never changes among them (`ZONES`).
What does not: machine facts that an apply can change (a node's or a volume's
OCID, a generated name, an IP the cloud hands out) — those are stack outputs —
and per-app values, which live with their app.

One module per subject, and values that are only correct together are one
structure rather than a flat namespace, so using one without its siblings does
not parse (rfc-002 §10.1). Most of the surface is re-exported here, so a reader
says `conventions.X` and does not have to know which module owns `X`.

**Outside this package, `conventions.X` is the one spelling of a re-exported
name.** A module this file imports names from by path re-exports here every
name that code outside the package reads, and that code neither imports from
the module by path nor reads the name through the module. A ruff `banned-api`
entry per such module refuses the path and through-module spellings:
`pyproject.toml` holds them, and `tests/ruff.toml` repeats them, since its table
replaces the root's. The member form, `from kluster.conventions import X`, is an
import of this package itself, which `banned-api` cannot single out, and ruff's
`banned-from` refuses it (`docs/style/python.md`, "Repository rules"). Inside the
package the modules import each other by path.

**A module whose names need its own name beside them is read qualified
instead** — `conventions.<module>.X`, never re-exported. Today that is
`gateway`, `overlay`, `sealed`, `forge`, `hosts`, `routes`, `alert` and
`sso`, for one of two reasons. For `gateway`, `overlay` and `sealed` the module path carries
what a prefix otherwise would (rfc-002 §3.1) — `conventions.overlay.ROSTER`,
`conventions.gateway.SERVICES`, `conventions.sealed.DNS01_TOKEN` — and for the
first two it is the distinction the naming rules care about most: which
network a name belongs to is never a thing to guess.
`forge`, `hosts`, `routes`, `alert` and `sso` are qualified from the other
side: their names are common nouns — `Repository`, `Environment`, `Account`;
`Host`, `HOSTS`; `Route`, `Port`, `Host`; `EVENT`, `Tier`, `FIELDS`; `Client`, `Grant`, `Scope` — that
mean one particular thing only while the forge, the host table, the census,
the alert or the portal stands beside them. `alert.Citation` is qualified by its module alone,
which says why it is there.

Glossary
--------

The vocabulary the naming rules produce — one term per concept, descriptive
over metaphorical (style/README.md under "Naming") — kept here where the style
reviewer reads a diff against it (rfc-002 §3). Every entry is collected from
where the tree already uses the term that way, and the pointer beside it is
that place. A `Not:` line lists the words a diff does not introduce for the
concept: this package uses none of them, and `test_conventions` holds it to
that. A word a term is merely distinguished from stays in the prose.

overlay
    The ZeroTier network every unattended run reaches the home site over
    (`conventions.overlay`; rfc-002 §3.2). The adjective for what is on it —
    an overlay address, an overlay member, an overlay route — and never
    "network" unqualified. The wire label `zt` is a value (`dns.OVERLAY_LABEL`),
    not a word, and so are the CI concurrency groups that serialize each CI
    member's identity, `zt-physical` and `zt-dns` (physical/gateway.md §2.6).
    Not: zt.

site
    One of the two places the cluster's nodes are at, home and the cloud,
    which every node carries as a label (`cluster.Site`,
    `cluster.SITE_LABEL`; cluster/architecture.md §1.1): the home site, the
    cloud site. Unqualified, the home one, and its LANs, which the gateway
    routes, collectively (`conventions.site`; rfc-002 §3.2): a site network
    is one of them (`SiteNetwork`, `SITE_NETWORKS`), and the untagged one is
    the server LAN (`SERVER_LAN`).

LAN
    On its own, the side an application is reachable from, and the pool that
    side is steered to (the `lan` field of a `routes.Route`,
    `cluster.GATEWAY_LAN`, `site.LAN_POOL`); with a site network's name, that network (`SERVER_LAN`).
    Not one of rfc-002 §3.2's adjectives, which say which network an address
    is on.

container VLAN
    The one site network the container services sit on (`site.CONTAINER_VLAN`;
    rfc-002 §3.2), named as such because a bridged service holds an address
    there and the host-network one deliberately does not
    (`gateway.BridgedService`, `gateway.HostNetworkService`).

container service
    A service the device runs, bridged or in the host's own network namespace
    (`gateway.SERVICES`, `gateway.ContainerService`). The set as a whole is
    what the device runs, never a figure of speech for it (rfc-002 §3.1).
    Not: estate.

gateway
    The machine at the middle, named for what it does for the site, and the
    component (`conventions.gateway`; rfc-002 §3.2). The cluster's own
    gateways (`cluster.GATEWAYS`) are Gateway API objects, and a sentence
    that could mean either says "the site gateway" (`routes.SiteForward`).
    Neither is a prefix: rfc-002 §3.1 retired `GW_*`.
    Not: gw.

device
    The same machine as what a provider writes to: the thing with a userland,
    a host key and a firmware update (`gateway.HOST_KEY`, `gateway.DATA_ROOT`;
    rfc-002 §3.2).

UDM
    The same machine as the appliance, where the sentence is about hardware
    or the controller that ships with it (`cluster.UDM_ASN`, `overlay.UDM`;
    rfc-002 §3.2).

member
    What has joined the overlay: one roster entry each for what this program
    admits (`overlay.ROSTER`, `overlay.member`), and the legacy cluster's CI
    jobs, authorized at Central outside the roster until it retires
    (physical/gateway.md §2.1). Its identity keeps ZeroTier's own word, node id
    (`EnrolledMember.node_id`); a node unqualified is a Talos node
    (`cloud.ALL_NODES`); the homelab host is the machine the worker runs on,
    itself a member (`overlay.MEMBER_HOMELAB`, `conventions.homelab`).

resolver
    One of the two AdGuard instances every lease on the LAN names, the site's
    name service (`gateway.RESOLVERS`, `gateway.resolver_api_url`;
    declarative/dns.md §3). A zone's authoritative servers are its name
    servers, which is a different thing (physical/gateway.md §1).

zone
    One of the DNS zones the installation holds (`conventions.dns`;
    declarative/dns.md §2): its apex and `www` are served (`WEB_ZONES`) or
    held and not served (`PARKED_ZONES`), and a record is published in a zone
    only where something answers for the name there — nothing mirrors (rfc-003 §11).
    The node label `topology.kubernetes.io/zone` is Kubernetes' key, and what
    it carries is a site (`cluster.SITE_LABEL`).
    Not: mirrored, alias zone.

anchor
    A DNS name that exists to hold a public address, so that no other name
    repeats it (`dns.FRONT_CLUSTER`, `dns.ANCHOR_TTL`; declarative/dns.md
    §2). The word names that role and no label. A zone's apex holds an
    address and is a site's own name, and an overlay member's address is
    private, so neither is an anchor. The trust anchors of credentials.md §5
    share the noun alone.

front
    The addresses traffic enters the cluster at: from the internet the
    balancer's, the dedicated node's or, at the home site, the worker's
    (`routes.Route.internet`, `routes.Port.internet`), and at home a home
    Gateway's VIP (`cluster.GATEWAY_LAN`, `cluster.GATEWAY_MEDIA`). Each
    Gateway is a front (`cluster.GATEWAYS`; cluster/architecture.md §3.3). A
    public front that several names share has a name, which is the anchor their
    records point to (`dns.FrontName`, `dns.FRONT_CLUSTER`; declarative/dns.md
    §2).

archive bucket
    The S3 bucket for a copy read back only after a loss
    (`backup.BUCKET_ARCHIVE`; credentials.md §3). A backup bucket is one of
    those on B2 (`backup.BUCKET_BACKUP`, `backup.BUCKET_DATABASES`).

installation
    This deployment as a whole, what every census here is written in the
    terms of (style/pulumi.md under "Data"; rfc-003 §11). "Estate" survives in
    one sense only, the operator's personal holdings and their succession
    (credentials.md), and does not reach this package.
    Not: estate.

census
    A table two programs read, which is what places it in this package
    (style/pulumi.md under "Data"; declarative/README.md §2). A component
    receives the census it acts on, and the entries it is handed are its roll
    (style/pulumi.md). Two censuses carry names of their own: the roster and
    the register.

roster
    The overlay's census, one entry per member this program admits
    (`overlay.ROSTER`; rfc-002 §3.1).

assignment pool
    A range ZeroTier Central hands a member's overlay address out of when the
    roster does not place it (`overlay.AssignmentPool`,
    `overlay.assignment_pools`; physical/gateway.md §2.1). Not the cluster's
    service-address pools, which share the noun (`site.AddressPool`,
    `site.LAN_POOL`).

register
    The credential register, credentials.md: one row for each
    infrastructure or cross-system credential (§1, where rule 8 draws the
    boundary), and the grant under which a platform issues such a
    credential itself (rule 3). The `credentials` command is the
    executable form of its rows (`scripts/credentials`). This package
    names it once, where `conventions.forge` says whose rows push into
    the Environments.

initial state
    The configuration installed into a state directory that has never held
    one (`components.gateway.container.InitialState`, `OverlayDaemon`;
    rfc-002 §3.1). "Seed" is not a synonym but a reserved word, the nocloud
    seed image and the credential seed kit, which this package names in that
    sense alone (`homelab.HOMELAB_VOLUMES_DIR`, `providers.OCI_SEED_USER_EMAIL`).

dedicated VIP node
    The node holding the dedicated VIP, one capability of a machine
    (`cloud.DEDICATED_VIP_NODE`; rfc-002 §3.1), apart from the volumes the
    same machine happens to hold.
    Not: augmented.

node volume
    A block volume attached to a node (`cloud.NODE_VOLUMES`,
    `cloud.NodeVolumeEntry`; rfc-002 §3.1). What it is for belongs to whatever
    claims it, so an entry is named after its claimant and the type is not;
    that name is also its dataset's identity on the node, its mount path and
    its node label (`cloud.node_volume_mount`, `cloud.NODE_VOLUME_LABEL`). The
    entry also says where in the mount the dataset lies
    (`cloud.node_volume_directory`).

thin pool
    The LVM thin pool that claims of the classes `local` and `local-clone`
    are provisioned from, one on each node that has one, built on the node's
    Talos raw volume `local` and announced by the node's label
    (`cluster.THIN_POOL_VOLUME`, `cluster.THIN_POOL_LABEL`;
    cluster/storage.md §3.4). Not the load balancer's address pools (`cluster.POOL_INTERNET`,
    `cluster.POOL_WORKER`, `cluster.LB_POOL_LABEL`), the overlay's assignment
    pools, or a libvirt storage pool on the homelab host.

raw port
    A port an application is reached on at a Gateway's address rather than
    through a Gateway's proxy by name (`routes.Port`; rfc-008 §4.1), named
    for what it serves and never for its number. On `internet` its front is
    where its traffic enters — the balancer, the dedicated node's address or
    the site's forward (`routes.Balancer`, `routes.Dedicated`,
    `routes.SiteForward`). The Gateways' own ports are no application's and
    are not raw ports (`cluster.GATEWAY_PORTS`).

port redirect
    The redirect by name to a raw port of the same exposure, answered on 443
    by the Gateway with a `308` to the same name at that port
    (`routes.PortRedirect`; rfc-008 §4.1): how a client that names a raw
    HTTPS port's server with no port reaches it. Distinct from the redirect
    off plain HTTP, which every Gateway answers on its HTTP listener with
    the same request over HTTPS
    (`kluster.components.cilium.gateways.HTTP_LISTENER`), and from the
    redirect of a bare name, which `lan-gw` answers with the full name
    (`routes.BARE`).

policy peer
    A set of pods as a network policy names it: the namespace they run in
    and the labels each carries (`cluster.PolicyPeer`, `cluster.SCRAPER`).

private space
    Every private-use IPv4 address (RFC 1918) and every unique-local IPv6
    address (`fc00::/7`), as the address plan of the internet sets them
    aside (`kluster.lib.k8s.PRIVATE_SPACE`): where the home, the overlay,
    the cloud network and the nodes are numbered, and the cluster's pods,
    Services and `lan` pool too. Private space outside the cluster is
    what the application base denies, private space less the ranges of
    the pods, the Services and the `lan` pool
    (`kluster.lib.k8s.NON_NODE_CLUSTER_RANGES`), so the node networks are
    in it; the node firewall's cluster ranges, which admit the node
    networks, are the other set (`components.talos.CLUSTER_RANGES`).

held pod
    A pod its constraints hold to some nodes, a site or an architecture, or
    keep to one node, a volume bound there or a device it offers
    (`kluster.lib.k8s.Constraints`, `kluster.lib.k8s.kept`,
    `kluster.lib.k8s.Keeper`; declarative/workloads.md §1): it runs at
    `cluster.HELD_PRIORITY_CLASS`, and one held at home tolerates its
    node's unreachable taint. "Held" as a pod's state is this sense alone; a
    held row is the other, a row whose name the legacy VPS still holds
    (`routes.Held`), and the prose's "held in memory" or "a test holds it"
    is no term. Its opposite is a free pod.

free pod
    A pod its constraints hold to no nodes and keep to none, which the
    scheduler places on any node it fits (`kluster.lib.k8s.UNCONSTRAINED`;
    declarative/workloads.md §1). It names no priority class.

CI
    This repository's own GitHub Actions, the deployment pipeline
    (cluster/architecture.md §4.3; `overlay.Role.CI`, `overlay.CI_MEMBERS`).
    A workflow in any other repository is named with its repository and is
    not CI.
"""

from __future__ import annotations

from kluster.conventions import alert, forge, gateway, hosts, overlay, routes, sealed, sso  # noqa: ICN003 -- the package's interface: the modules that it reads qualified
from kluster.conventions.backup import (
    ARCHIVE_PACK_MIB,
    BACKED_NAMESPACES,
    BACKUP_VERSION_RETENTION_DAYS,
    BUCKET_ARCHIVE,
    BUCKET_ARCHIVE_REGION,
    BUCKET_BACKUP,
    BUCKET_DATABASES,
    BULKY,
    DURATION_UNITS,
    ETCD_DRILL_RECIPIENT,
    ETCD_READER_SCOPE,
    ETCD_SCOPE,
    ETCD_SNAPSHOT_PREFIX,
    ETCD_SNAPSHOT_RETENTION_DAYS,
    PRECIOUS,
    RETENTION_CLASSES,
    STANDARD,
    STATE_DUMP_PREFIX,
    BackupFamily,
    RetentionClass,
    duration,
    max_age,
    repo_path,
    writer_scope,
)
from kluster.conventions.cloud import (
    ALL_NODES,
    CLOUD_NODES,
    DEDICATED_VIP_NODE,
    FOLLOWS_DEDICATED_VIP,
    NODE_BOOT_VOLUME_GB,
    NODE_MEMORY_GB,
    NODE_OCPUS,
    NODE_VOLUME_LABEL,
    NODE_VOLUME_VPUS,
    NODE_VOLUMES,
    USER_VOLUME_ROOT,
    VCN_CIDR,
    VCN_SUBNET_CIDR,
    FollowsDedicatedVip,
    NodeVolumeEntry,
    node_volume_directory,
    node_volume_mount,
)
from kluster.conventions.cluster import (
    API_CLIENT_LABEL,
    BGP_SECRETS_NAMESPACE,
    BLOCKIO_POD_ANNOTATION,
    CERT_MANAGER_NAMESPACE,
    CILIUM_NAMESPACE,
    CLUSTER_ASN,
    CNPG_NAMESPACE,
    CONTROL_PLANE_EPHEMERAL_GIB,
    CONTROL_PLANE_LABEL,
    CONTROL_PLANE_THIN_POOL_GIB,
    ETCD_BACKUP_NAMESPACE,
    ETCD_DISK_WRITER,
    ETCD_METRICS_PORT,
    ETCD_SNAPSHOT_GRANT,
    GATEWAY_INTERNET,
    GATEWAY_LAN,
    GATEWAY_MEDIA,
    GATEWAY_NAMESPACE,
    GATEWAY_PORTS,
    GATEWAY_UPSTREAM_IDLE_TIMEOUT,
    GATEWAY_WAN,
    GATEWAYS,
    HELD_PRIORITY_CLASS,
    HISTORY_RETENTION,
    HISTORY_STORE,
    HOME_DELEGATED_PREFIX_GROUP,
    INTEL_DEVICE_PLUGINS_NAMESPACE,
    KUBECONFIG_ALERT_MARGIN,
    KUBECONFIG_RENEWAL,
    KUBEPRISM_PORT,
    KUBESPAN_MTU,
    LB_POOL_LABEL,
    MAIL_SENDER_LABEL,
    MANAGEMENT_PORTS,
    MAY_BE_EMPTY,
    MEMORY_THROTTLING_FACTOR,
    MONITORING_NAMESPACE,
    NFD_NAMESPACE,
    NODE_AGENT_PRIORITY_CLASS,
    NODE_CHECK_PATH,
    POD_CIDR_V4,
    POD_CIDR_V6,
    POOL_INTERNET,
    POOL_WORKER,
    POOL_WORKER_V6,
    RECENT_STORE,
    RELOADER_NAMESPACE,
    RETENTION_LABEL,
    RUNNER_CONTROLLER,
    RUNNER_CONTROLLER_NAMESPACE,
    RUNNER_SECCOMP_PROFILE,
    RUNNERS_NAMESPACE,
    SC_LOCAL,
    SC_LOCAL_CLONE,
    SC_NAS,
    SC_NODE_VOLUME,
    SCRAPER,
    SEALING_CERTIFICATE,
    SEALING_CONTROLLER,
    SEALING_NAMESPACE,
    SERVICE_CIDR_V4,
    SERVICE_CIDR_V6,
    SITE_LABEL,
    SNAPSHOT_CONTROLLER_NAMESPACE,
    STATE_UPKEEP_NAMESPACE,
    THIN_POOL_LABEL,
    THIN_POOL_VOLUME,
    TOPOLVM_NAMESPACE,
    UDM_ASN,
    VOLSYNC_NAMESPACE,
    WORKER_GUA_SYNC_METRICS_PORT,
    WORKER_GUA_SYNC_NAMESPACE,
    WORKER_GUA_SYNC_SERVICE_ACCOUNT,
    WRITER_KEY_FIELDS,
    BlockioClass,
    GatewayEntry,
    GatewayPorts,
    ManagementPorts,
    PolicyPeer,
    Site,
    TalosGrant,
    Transports,
)
from kluster.conventions.dns import (
    ALL_ZONES,
    ANCHOR_TTL,
    DKIM_K8S,
    FRONT_CLUSTER,
    FRONT_HOME,
    HOST_LABEL,
    HOSTS_ZONE,
    OVERLAY_LABEL,
    OVERLAY_ZONE,
    PARKED_ZONES,
    PRIMARY_ONLY,
    WAN_LABEL,
    WAN_ZONE,
    WEB_ZONES,
    ZONE_EXTERNALLY_ISSUED,
    ZONE_PRIMARY,
    ZONE_SHORT,
    ZONES,
    Zone,
    ZoneUnidentified,
)
from kluster.conventions.homelab import (
    HOMELAB_BRIDGE,
    HOMELAB_DISK_GIB,
    HOMELAB_GPU,
    HOMELAB_HOST,
    HOMELAB_HOST_EXPORTER_PORT,
    HOMELAB_HOST_KEY,
    HOMELAB_HOST_LEG_IPV4,
    HOMELAB_HOST_NAME,
    HOMELAB_HOST_POOLS,
    HOMELAB_MEMORY_GIB,
    HOMELAB_NODE,
    HOMELAB_NODE_IPV4,
    HOMELAB_NODE_LINK_LOCAL,
    HOMELAB_NODE_MAC,
    HOMELAB_POOL_DISK_GIB,
    HOMELAB_POOL_DISK_SERIAL,
    HOMELAB_VCPUS,
    HOMELAB_VOLUMES_DIR,
    NAS_EXPORT,
)
from kluster.conventions.identity import (
    CLOUDFLARE_API_TOKEN,
    CLUSTER_NAME,
    DRILL,
    LABEL_DOMAIN,
    OPERATOR_STACKS,
    PHYSICAL,
    STACK_NAMES,
    STATE_BACKEND,
    StateHome,
)
from kluster.conventions.outputs import BOOT_VOLUME, PHYSICAL_OUTPUTS
from kluster.conventions.providers import (
    AWS_ACCESS_KEY_ID,
    AWS_ACCOUNT,
    AWS_SECRET_ACCESS_KEY,
    B2_ACCOUNT,
    CLOUDFLARE_ACCOUNT,
    OCI_BLOCKSTORE_METRICS,
    OCI_PULLED_METRICS,
    OCI_SEED_USER_EMAIL,
    OCI_TENANCY,
    OCI_VCN_METRICS,
    AwsAccount,
    B2Account,
    CloudflareAccount,
    Compartment,
    CompartmentMissing,
    OciTenancy,
)
from kluster.conventions.site import (
    CLUSTER_VLAN,
    CONTAINER_VLAN,
    DELEGATED_PREFIX_LEN,
    HOME_ASSISTANT,
    HOME_ASSISTANT_PORT,
    HOME_ASSISTANT_WEBHOOK_PATH,
    IOT_VLAN,
    LAN_POOL,
    PS4,
    SERVER_LAN,
    SITE_NETWORKS,
    SITE_ULA,
    UPS_CARD,
    XPS_WIFI,
    XPS_WIRED,
    AddressPool,
    SiteDevice,
    SiteHost,
    SiteNetwork,
    Vip,
    delegated_subnet,
    eui64_address,
    eui64_link_local,
    subnet_id,
    ula_subnet,
)

__all__ = (
    'ALL_NODES',
    'ALL_ZONES',
    'ANCHOR_TTL',
    'API_CLIENT_LABEL',
    'ARCHIVE_PACK_MIB',
    'AWS_ACCESS_KEY_ID',
    'AWS_ACCOUNT',
    'AWS_SECRET_ACCESS_KEY',
    'B2_ACCOUNT',
    'BACKED_NAMESPACES',
    'BACKUP_VERSION_RETENTION_DAYS',
    'BGP_SECRETS_NAMESPACE',
    'BLOCKIO_POD_ANNOTATION',
    'BOOT_VOLUME',
    'BUCKET_ARCHIVE',
    'BUCKET_ARCHIVE_REGION',
    'BUCKET_BACKUP',
    'BUCKET_DATABASES',
    'BULKY',
    'CERT_MANAGER_NAMESPACE',
    'CILIUM_NAMESPACE',
    'CLOUDFLARE_ACCOUNT',
    'CLOUDFLARE_API_TOKEN',
    'CLOUD_NODES',
    'CLUSTER_ASN',
    'CLUSTER_NAME',
    'CLUSTER_VLAN',
    'CNPG_NAMESPACE',
    'CONTAINER_VLAN',
    'CONTROL_PLANE_EPHEMERAL_GIB',
    'CONTROL_PLANE_LABEL',
    'CONTROL_PLANE_THIN_POOL_GIB',
    'DEDICATED_VIP_NODE',
    'DELEGATED_PREFIX_LEN',
    'DKIM_K8S',
    'DRILL',
    'DURATION_UNITS',
    'ETCD_BACKUP_NAMESPACE',
    'ETCD_DISK_WRITER',
    'ETCD_DRILL_RECIPIENT',
    'ETCD_METRICS_PORT',
    'ETCD_READER_SCOPE',
    'ETCD_SCOPE',
    'ETCD_SNAPSHOT_GRANT',
    'ETCD_SNAPSHOT_PREFIX',
    'ETCD_SNAPSHOT_RETENTION_DAYS',
    'FOLLOWS_DEDICATED_VIP',
    'FRONT_CLUSTER',
    'FRONT_HOME',
    'GATEWAYS',
    'GATEWAY_INTERNET',
    'GATEWAY_LAN',
    'GATEWAY_MEDIA',
    'GATEWAY_NAMESPACE',
    'GATEWAY_PORTS',
    'GATEWAY_UPSTREAM_IDLE_TIMEOUT',
    'GATEWAY_WAN',
    'HELD_PRIORITY_CLASS',
    'HISTORY_RETENTION',
    'HISTORY_STORE',
    'HOMELAB_BRIDGE',
    'HOMELAB_DISK_GIB',
    'HOMELAB_GPU',
    'HOMELAB_HOST',
    'HOMELAB_HOST_EXPORTER_PORT',
    'HOMELAB_HOST_KEY',
    'HOMELAB_HOST_LEG_IPV4',
    'HOMELAB_HOST_NAME',
    'HOMELAB_HOST_POOLS',
    'HOMELAB_MEMORY_GIB',
    'HOMELAB_NODE',
    'HOMELAB_NODE_IPV4',
    'HOMELAB_NODE_LINK_LOCAL',
    'HOMELAB_NODE_MAC',
    'HOMELAB_POOL_DISK_GIB',
    'HOMELAB_POOL_DISK_SERIAL',
    'HOMELAB_VCPUS',
    'HOMELAB_VOLUMES_DIR',
    'HOME_ASSISTANT',
    'HOME_ASSISTANT_PORT',
    'HOME_ASSISTANT_WEBHOOK_PATH',
    'HOME_DELEGATED_PREFIX_GROUP',
    'HOSTS_ZONE',
    'HOST_LABEL',
    'INTEL_DEVICE_PLUGINS_NAMESPACE',
    'IOT_VLAN',
    'KUBECONFIG_ALERT_MARGIN',
    'KUBECONFIG_RENEWAL',
    'KUBEPRISM_PORT',
    'KUBESPAN_MTU',
    'LABEL_DOMAIN',
    'LAN_POOL',
    'LB_POOL_LABEL',
    'MAIL_SENDER_LABEL',
    'MANAGEMENT_PORTS',
    'MAY_BE_EMPTY',
    'MEMORY_THROTTLING_FACTOR',
    'MONITORING_NAMESPACE',
    'NAS_EXPORT',
    'NFD_NAMESPACE',
    'NODE_AGENT_PRIORITY_CLASS',
    'NODE_BOOT_VOLUME_GB',
    'NODE_CHECK_PATH',
    'NODE_MEMORY_GB',
    'NODE_OCPUS',
    'NODE_VOLUMES',
    'NODE_VOLUME_LABEL',
    'NODE_VOLUME_VPUS',
    'OCI_BLOCKSTORE_METRICS',
    'OCI_PULLED_METRICS',
    'OCI_SEED_USER_EMAIL',
    'OCI_TENANCY',
    'OCI_VCN_METRICS',
    'OPERATOR_STACKS',
    'OVERLAY_LABEL',
    'OVERLAY_ZONE',
    'PARKED_ZONES',
    'PHYSICAL',
    'PHYSICAL_OUTPUTS',
    'POD_CIDR_V4',
    'POD_CIDR_V6',
    'POOL_INTERNET',
    'POOL_WORKER',
    'POOL_WORKER_V6',
    'PRECIOUS',
    'PRIMARY_ONLY',
    'PS4',
    'RECENT_STORE',
    'RELOADER_NAMESPACE',
    'RETENTION_CLASSES',
    'RETENTION_LABEL',
    'RUNNERS_NAMESPACE',
    'RUNNER_CONTROLLER',
    'RUNNER_CONTROLLER_NAMESPACE',
    'RUNNER_SECCOMP_PROFILE',
    'SCRAPER',
    'SC_LOCAL',
    'SC_LOCAL_CLONE',
    'SC_NAS',
    'SC_NODE_VOLUME',
    'SEALING_CERTIFICATE',
    'SEALING_CONTROLLER',
    'SEALING_NAMESPACE',
    'SERVER_LAN',
    'SERVICE_CIDR_V4',
    'SERVICE_CIDR_V6',
    'SITE_LABEL',
    'SITE_NETWORKS',
    'SITE_ULA',
    'SNAPSHOT_CONTROLLER_NAMESPACE',
    'STACK_NAMES',
    'STANDARD',
    'STATE_BACKEND',
    'STATE_DUMP_PREFIX',
    'STATE_UPKEEP_NAMESPACE',
    'THIN_POOL_LABEL',
    'THIN_POOL_VOLUME',
    'TOPOLVM_NAMESPACE',
    'UDM_ASN',
    'UPS_CARD',
    'USER_VOLUME_ROOT',
    'VCN_CIDR',
    'VCN_SUBNET_CIDR',
    'VOLSYNC_NAMESPACE',
    'WAN_LABEL',
    'WAN_ZONE',
    'WEB_ZONES',
    'WORKER_GUA_SYNC_METRICS_PORT',
    'WORKER_GUA_SYNC_NAMESPACE',
    'WORKER_GUA_SYNC_SERVICE_ACCOUNT',
    'WRITER_KEY_FIELDS',
    'XPS_WIFI',
    'XPS_WIRED',
    'ZONES',
    'ZONE_EXTERNALLY_ISSUED',
    'ZONE_PRIMARY',
    'ZONE_SHORT',
    'AddressPool',
    'AwsAccount',
    'B2Account',
    'BackupFamily',
    'BlockioClass',
    'CloudflareAccount',
    'Compartment',
    'CompartmentMissing',
    'FollowsDedicatedVip',
    'GatewayEntry',
    'GatewayPorts',
    'ManagementPorts',
    'NodeVolumeEntry',
    'OciTenancy',
    'PolicyPeer',
    'RetentionClass',
    'Site',
    'SiteDevice',
    'SiteHost',
    'SiteNetwork',
    'StateHome',
    'TalosGrant',
    'Transports',
    'Vip',
    'Zone',
    'ZoneUnidentified',
    'alert',
    'delegated_subnet',
    'duration',
    'eui64_address',
    'eui64_link_local',
    'forge',
    'gateway',
    'hosts',
    'max_age',
    'node_volume_directory',
    'node_volume_mount',
    'overlay',
    'repo_path',
    'routes',
    'sealed',
    'sso',
    'subnet_id',
    'ula_subnet',
    'writer_scope',
)
