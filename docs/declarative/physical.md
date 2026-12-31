# Declarative Design: the `physical` Stack

How the physical layer is declared — providers, resource graph, and
bootstrap order for everything that must exist before the k8s API does.
The *why* of the architecture lives in
[cluster/architecture.md](../cluster/architecture.md); this document is
the *how* for the `physical` stack of [README.md](README.md) §1.

> **Status**: designed 2026-08-22; provider choices verified against
> current releases (pulumiverse-talos 0.8.1 wrapping the official
> siderolabs terraform-provider 0.11). **Declared in full, and
> applied.** `src/kluster/stacks/physical.py` calls every area this
> document describes, and each one is written: the OCI network, image,
> load balancer and nodes (§1) and the Talos day-1 chain (§2) in the
> `cloud` and `talos` areas of `src/kluster/components/`, the libvirt
> worker VM (§3) in `components/homelab/`, the UDM's container services
> and firewall (§4) in `components/gateway/` with the overlay
> configuration beside it in `components/overlay/`, and the B2
> bucket (§5) in `components/backup/` — so a run stops at no named gap.
> Every area is provisioned. The bring-up applied the stack by hand
> (`kluster-ops#75`): the gateway and the controller census in the
> cutover window's targeted run on 2026-11-05
> ([physical/gateway-cutover.md](../physical/gateway-cutover.md) §4);
> the OCI fleet, the Talos chain, the worker and the B2 bucket in step
> 5's first form on 2026-11-14, whose last `up` reported
> `212 unchanged` and wrote every output; and the overlay in the
> ceremony that followed (physical/gateway.md §2.5). Since 2026-11-15
> the deploy chain applies it on every merge, behind the `physical`
> Environment's reviewer ([framework/ci.md](../framework/ci.md) §3),
> and an operator's run from a workstation applies it outside the
> chain. §6's items that need no network
> plugin passed at bring-up (physical/gateway-cutover.md §8.1); the
> ones that exercise Cilium are read at the verification gate after
> `k8s-base` ([cluster/migration.md](../cluster/migration.md) §1).

## 0. Scope and outputs

Owns: OCI (network, nodes, NLB, IPs, volumes, guardrails),
libvirt on the homelab host (the worker VM and its storage), Talos
day-1 (secrets → configs → apply → bootstrap), the device files and
unifi resources on the UDM, and the B2 backup buckets. DNS lives in
the `dns` stack (declarative/dns.md), which consumes this stack's IP
outputs.

Explicitly **not** owned: the state-backend E2.1.Micro (the backend
this stack's state lives in — declared by the `state-backend` stack,
whose state is committed, documented in
[framework/ci.md](../framework/ci.md) §1) and
anything speaking the k8s API (that's `k8s-base`/`apps`).

Stack outputs (the machine facts other stacks may reference,
[README.md](README.md) §2) are named by `conventions.PHYSICAL_OUTPUTS`
(`conventions/outputs.py`), which is the list and which a test holds
the stack's exports to: `kubeconfig`, `talosconfig`, the Kubernetes
release the nodes' configurations name (`kubernetes_version`, §2), each cloud
node's private IP (`node_private_ips`, the name a Talos call gives
the node, §2), each cloud node's GUA (`node_guas` — with the
private IPv4s and the NLB's two addresses, the `internet` pool's
members, which `k8s-base` and `apps` read; rfc-007 §4.4), the
site's delegated IPv6 prefix with its length (`delegated_prefix`, read
off the gateway's PD lease on every run, §4), each
cloud node's volumes by name to the OCID OCI generated for each
(`volume_ids` — the node's boot volume under `boot`, and each row of
`conventions.NODE_VOLUMES` under its own name on the node it is
attached to, §1, so no row may be named `boot`; OCI's block-volume
metrics name a volume by its OCID alone, and the map is what turns
one back into a node and a name; a reader takes it through
`kluster.lib.stack_volumes`), each cloud node's primary VNIC to the
OCID OCI generated for it (`vnic_ids` — OCI's VNIC metrics name a
VNIC by its OCID alone, and the map is what turns one back into a
node; a reader takes it through `kluster.lib.stack_vnics`), both
of the NLB's public addresses (IPv4 and IPv6 — the cluster's front in
`dns` carries an A and an AAAA), the
dedicated VIP's reserved public address (`vip1`), the
shared backup bucket's name and S3 endpoint, the backup keys (one application
key per scope, `backup_keys`, §5), each CI overlay member's join
credential (`ci_zerotier_identity_physical`,
`ci_zerotier_identity_dns`), and the overlay network's id
(`overlay_network_id`).

**A run whose read of the delegated prefix refuses writes no output**:
`delegated_prefix` stays at what the last completed apply read, and the
other outputs stay with them. What a reader receives for an output no
apply has written yet is [framework/pulumi.md](../framework/pulumi.md)
§3.1.

## 1. OCI (pulumi-oci)

-   **VCN**: dual-stack (IPv4 + the assigned /56 GUA), one public
    subnet, internet gateway, and a **service gateway** (2026-08-24 —
    node ↔ Object Storage/OCIR traffic rides the in-region $0 path
    instead of the IGW). **The subnet narrows no port**: it carries one
    security list of this stack's own. It admits every IPv4 protocol
    from `0.0.0.0/0`; over IPv6 it admits TCP and UDP from `::/0`, the
    four ICMPv6 error types and echo request and reply from `::/0`, and
    every ICMPv6 type from `fe80::/10` and from the subnet's own IPv6
    block. ICMPv6 is narrowed because Talos admits it through one rate
    allowance that neighbor discovery shares, so only the list can bound
    a flood (cluster/security-audit.md M3, which also records what that
    leaves open). The list lets every protocol out to both families, and
    every rule is stateless. A subnet naming no list would carry the
    VCN's default one, whose rules are OCI's choice rather than this
    program's, so the list is declared and is the subnet's only one.
    Stateless because a rule that decides by protocol, type and source
    has nothing to decide by a connection's state, while tracking it
    costs a table on each VNIC that drops new connections when it fills.
    The list applies to the NLB's VNIC too, which answers only on its
    listeners. **The filter on ports is the node's**: the Talos ingress
    firewall decides every port in the host network namespace (§2), and
    what Cilium's datapath answers ahead of it is the declared raw
    TCP/UDP Services, while no Service allocates a `NodePort`
    (cluster-infra.md §2).
-   **The network offers a node its resolver and no search domain**: the
    VCN's default DHCP options are declared (`DefaultDhcpOptions`),
    since OCI puts `<DNS label>.oraclevcn.com` among those of every VCN
    with a DNS label. A node takes the network at its word: from v1.14
    on, Talos puts the search domains of its lease into the node's
    `resolv.conf`, and the kubelet hands them to every pod. Nothing here
    asks for a name under that domain, and only the VCN's own resolver
    knows it, while a pod in the cloud is served by the home's replica
    of `coredns` where the cloud's is away (cluster-infra.md §2). That
    replica asks public resolvers, which answer `SERVFAIL` under
    `oraclevcn.com`, and the C library of Alpine's images gives a lookup
    up at that, whatever the name was.
-   **Image**: no official Talos OCI image — an `image_factory_schematic`
    (talos provider) pins the schematic (platform `oracle`, arm64, no
    extensions initially), and a custom-image import brings the
    factory-built image into OCI. OCI imports only from its own Object
    Storage, so the import takes the path Talos's Oracle guide gives:
    the factory's `oracle-arm64.qcow2` is fetched onto the machine
    running the apply, packaged with an `image_metadata.json` (UEFI
    firmware, `VM.Standard.A1.Flex` among the compatible shapes) into
    one `tar` archive compressed with `gzip`, uploaded to a
    `NoPublicAccess` bucket of the stack's own, and imported from that
    object (`components/talos/image.py`).
    The schematic ID is part of the declared state, so image contents
    are reproducible. What vouches for the download is the factory's
    TLS and the download having ended whole: here, at the length the
    factory declared for it, and for the worker's image (§3), at the end
    of its own `xz` stream. The public factory publishes no checksum for
    an artifact.
-   **Nodes**: 3× `VM.Standard.A1.Flex` (2 OCPU / 8 GB), one per
    availability domain (fault domains only as the tiebreak, nodes.md
    §5), boot volume ~50 GB. Machine config is delivered as
    base64 `user_data` in instance metadata (the Talos `oracle` platform
    reads the OCI metadata service) — day-0 needs no network apply.
    It is **first-boot input**: Talos reads it only while STATE holds
    no configuration, and a later change reaches the node through
    `machine_configuration_apply` (§2). The image is launch input the
    same way: a running node moves to a new release by `talosctl
    upgrade` (Day-2, §2). The provider plans a changed `user_data` as a
    replacement of the instance, and a changed image as a rebuild of
    its boot volume in place, which restarts the node with no STATE
    on whatever `user_data` it holds. The fault domain is launch input
    too: it is where a new instance is placed, read from the region at
    each run, and a running one stays where it was launched. So the
    declaration ignores changes to all three and the instance keeps the
    values it launched with;
    a node that is replaced for any reason boots the current image and
    configuration, and takes its predecessor's name, the declared one
    (§2), whatever hostname the VCN gives the new instance. A control
    plane joining with an empty etcd data directory removes the member
    of its own name, the predecessor's, which holds data and never adds
    itself back, so a replacement launched beside the node it replaces
    would take a live member out of etcd. A control plane is therefore replaced
    delete-first, as a lost node made on purpose (operations.md §3.1),
    and the A1 quotas leave no room for one (nodes.md §3.2).
    **Legacy IMDS (v1) is disabled** on every instance; note OCI's v2
    auth header is a static string, so the control that actually keeps
    pods away from `user_data` (= the machine config, secrets included)
    is the baseline network policy (architecture.md §4.1,
    cluster-infra.md §2).
-   **Two per-node capabilities, declared apart.** The **dedicated
    VIP** — the **reserved public IP** assigned to the node's primary
    private IP, which the program reads off the node's primary VNIC,
    in place of an ephemeral one (architecture.md §3.2) — belongs to
    exactly one node, named by `conventions.DEDICATED_VIP_NODE`. A
    private IP carries one public IP, so that node alone launches with
    no ephemeral address (`assign_public_ip` false), and the reserved
    address is pointed at its private IP after the instance, whose
    update releases any ephemeral one it holds.
    **Block volumes** are a list any node may draw from:
    `conventions.NODE_VOLUMES` gives each one a size and the node it
    attaches to, and its name is its mount — the node mounts it at
    `/var/mnt/<name>` (§2). One volume per node, so that the machine
    configuration's disk selection stays "the disk that is not the boot
    disk" and one node's loss takes one dataset rather than two. A
    volume whose workload must also hold the VIP says so in its own
    entry (`node=FOLLOWS_DEDICATED_VIP`) and resolves to whichever node
    that is, so the pair cannot drift apart. Nothing about either node
    is workload-specific: a workload reaches the address or the volume
    through scheduling constraints declared with it.
-   **NLB**: one Network Load Balancer with source-IP preservation
    (verification item), **dual-stack**: it holds a public IPv4 and a
    public IPv6, and serves every port it forwards on both. OCI's
    listeners and backend sets are single-family — each carries one
    `ip_version`, and a listener forwards only to a backend set of its
    own family — so each port it forwards has a listener and a backend
    set per family, each holding every cloud node: named by the port's
    name for IPv4 (`kubernetes`, `https`) and by the name and the family
    for IPv6 (`kubernetes-ipv6`, `https-ipv6`), never by its number. An
    IPv4 backend names the instance; an IPv6 backend names the node's
    GUA, because an instance OCID stands for the primary private IPv4.
    **The ports are three conventions, and every listener is declared
    here**, because `apps` holds no OCI credential (credentials.md §3,
    rfc-007 §5.3): each management port (`conventions.ManagementPorts`,
    6443/50000) and each of the Gateways' ports
    (`conventions.GatewayPorts`, 80/443), named by its field, and each
    raw port of the exposure census whose front is the balancer
    (`conventions.routes.Balancer`), named by the row. A raw port at the
    dedicated node's address or through the site's forward has none — its
    port is answered at that address alone. Adding a raw port at the
    balancer is a census row and a `physical` apply; `apps` declares the
    Service behind it (dns.md §5). Every backend set **preserves the source**
    (`is_preserve_source`), the raw ports' as the management ports': the
    apiserver's audit log and Envoy's access log both record the
    client's address, on both fronts: OCI accepts the IPv6 sets'
    backends, named by address, in a set that preserves the source, and
    forwards to them with the client's address kept (§6). Envoy keeps
    it under the `Cluster` policy every
    Service on the node addresses takes, because it takes the traffic on
    the node it arrives at (rfc-007 §5.1); a raw Service's pods see the
    receiving node's address, which is that policy's cost
    (architecture.md §3.1).
    **Each set checks the layer the balancer chooses a node for**
    (architecture.md §3.2), and what the node does with the port's
    traffic decides which. A management port ends at a listener of the
    node's own, its API server or its `apid`, so its set checks that
    port over TCP: that listener is the whole of what the node must do,
    it answers before Cilium exists, and TCP is as deep as the balancer
    can read there: the API server answers an unauthenticated `/readyz`
    with `401`. Every other port, a Gateway's or a raw row's, is handed
    on to a pod that may run anywhere, so its set asks the node check
    (cluster-infra.md §2): one HTTP request on the Gateways' `http` port
    at `conventions.NODE_CHECK_PATH`, expecting `200`, which the node's
    Gateway answers from the home site. A node that answers it has a
    Gateway, a datapath and a path to the home site, and a node that
    fails it is taken out of every such set, the raw rows' included,
    after the retries OCI's checker makes by default. **Those sets fail
    open** (`is_fail_open`), and every other set states that it fails
    closed: with the worker or the home uplink down the check fails on
    every cloud node, which is no node's fault, and a set that forwarded
    to none would take what runs in the cloud off the internet with it.
    What that gives up: while the check fails on every node, whatever
    the cause — the home site down, the responder short, its route
    unprogrammed — a cloud node that dies stays in rotation, losing the
    connections it is handed until the check passes somewhere again.
    Whether it is failing everywhere is read in the balancer's
    backend-set health, which nothing here alerts on. A row served on
    TCP and UDP is one `TCP_AND_UDP` listener, and a row served on UDP
    alone a `UDP` one, its set asking the node check as every set of a
    raw row does. The row names and the management and Gateway port
    fields are disjoint, and twice their count fits the balancer's fifty listeners and fifty backend sets —
    invariants of the exposure census, held by its tests.
    **A set's update in place sends its backends from state.** The
    provider's update of a set always sends a list of backends, its
    length read from OCI and each entry from the state's copy, which no
    input carries, and OCI takes the list as the set's membership. The
    state records a set's backends empty when it creates the set, ahead
    of them, and that copy goes stale whenever the backends change
    without the set, as a node rebuild changes them. So the job that
    applies `physical` refreshes every set before its `up`
    (`refresh-before-update`, [ci.md](../framework/ci.md) §3), and an
    `up` typed by hand follows [pulumi.md](../framework/pulumi.md)
    §3.4's rule for it.
    **The balancer's public IPv4 is reserved for its next creation.** The
    cluster endpoint, every control plane's certificates and every copy
    of the kubeconfig name that address, and OCI takes an ephemeral one
    back with the balancer that held it. So the program declares a
    reserved public IP, `kluster-nlb-address`, and hands it to the
    balancer. The provider sets `reserved_ips` only when it creates a
    balancer, and plans one added later as a replacement, so the input is
    ignored on the balancer that exists: a balancer created without the
    address keeps the ephemeral one it was given. The balancer holds the
    reserved address exactly when the `cluster_endpoint` output equals
    that address's `ipAddress`, and OCI then reads the address as
    `ASSIGNED`. Until then OCI reads it as `AVAILABLE`, and the next
    creation takes it, which is a sitting (operations.md §3.9). From that
    creation on, a balancer that is lost comes back at the same IPv4. Its
    IPv6 is not reserved: no certificate and no machine configuration
    names it, and the `dns` anchor and Cilium's frontends follow a new
    one from the stack's outputs.
-   **Buckets**: none on this provider. The installation's
    cluster-data buckets are the backup buckets, which live on B2
    precisely because they must not share a provider with what they
    insure; the state backend's buckets are the `state-backend`
    stack's, not this stack's (storage.md §4).
-   **Protection**: data- and identity-bearing resources here — block
    volumes and their attachments, the two reserved public IPs, the
    dedicated VIP's and the balancer's, and `machine_secrets` — carry
    `protect=True` per storage.md §3.3.
    **Each node's instance carries it too, for another reason: the
    program neither replaces nor deletes a node's instance, and an
    instance leaves the state only through a refresh that reads it
    gone** (operations.md §3.1). A control plane's replacement is an
    operation with an order of its own, which the engine cannot hold
    (operations.md §3.1), so the engine refuses it before it creates
    anything: a replacement the provider plans for a changed input,
    such as the availability domain read from the region at apply time,
    and one that `--replace` or `--target-replace` asks for. An update in
    place passes, one that reboots the node being OCI's to refuse
    (below), and a refresh drops an instance that reads back without an
    ID whatever its `protect`. A deliberate replacement terminates the instance
    outside the program, and the refresh after it drops the instance
    from the state (operations.md §3.1, physical/gateway-cutover.md §5).
    `tests/test_node_loss_engine.py` runs that refresh, and the `up`
    after it, as operations.md §3.1 writes them, against the pinned CLI.
    **The balancer carries it for the same reason**: its replacement
    takes everything behind it down, and moves the cluster endpoint while
    the balancer holds an ephemeral address, so it is created again only
    in the order of operations.md §3.9, once a refresh has read it gone.
-   **No update of an instance reboots its node.** OCI reboots a running
    instance to give it a new shape, and nothing orders the instances
    among themselves, so one `up` with a new size would take etcd's
    quorum with it. So each instance is declared with
    `update_operation_constraint` at `AVOID_DOWNTIME`, under which OCI
    answers an update that needs a reboot with an error and leaves the
    instance as it is (`UpdateInstanceDetails`, `oci-go-sdk` v65.129.0),
    and the run fails. **A resize is made outside the program**, one
    control plane at a time (operations.md §3.4), as a deliberate
    replacement is, and a refresh brings the new shape into the state.
    The constraint binds this program's updates and nothing else: it is
    a field of the update request, which OCI stores nowhere, so the
    maintenance of OCI's hosts goes by OCI's schedule (operations.md
    §3.10).
-   **Guardrails**: compartment quotas pinning creatable shapes to the
    envelope the design is budgeted against, plus a budget with alert
    rules (nodes.md §3.2).

## 2. Talos day-1 (pulumiverse-talos)

The provider chain, one resource each:

```
machine_secrets
  → machine_configuration (data source; per-node config_patches)
    → user_data on the OCI instances / nocloud seed for the libvirt VM
    → machine_configuration_apply (subsequent config changes, over :50000)
  → machine_bootstrap (once, first CP node)
  → cluster_kubeconfig, client_configuration  → stack outputs
  → cluster_health (gate before dependents read the kubeconfig)
```

-   **Patches are Python.** Per-node machine config is assembled from
    typed Python dicts (our framework's home turf), covering: the
    node's hostname, its declared name; KubeSpan on, at the link MTU `conventions.KUBESPAN_MTU`, which rfc-007 §4.1
    has `k8s-base` size Cilium from; KubePrism; host DNS with the cluster DNS
    forwarded to it, which Talos' generated configuration already turns
    on and which is stated because the baseline network policy is shaped
    around the address it forwards to (rfc-007 §4.5), and which from v1.14 on
    has an IPv6 address beside it, since the pods have both families
    (operations.md §3, `NodeBooted`); dual-stack
    pod/service CIDRs **IPv4 first** (architecture.md §1.3); on the
    control planes, whose bootstrap manifests are what would install
    them, no CNI and **no kube-proxy** — Cilium, which
    `k8s-base` installs, is both, and kube-proxy is off from the first
    boot because turning it off later is a procedure rather than a
    configuration change: Talos applies a bootstrap manifest only while
    its object is missing and never deletes one, so the DaemonSet stays
    until a `talosctl upgrade-k8s` prunes it, and the rules kube-proxy
    programmed stay on each node until it reboots (rfc-007 §4.2, §15.1); CP scheduling enabled
    (`allowSchedulingOnControlPlanes` — the combined CP+ingress role);
    cert SANs including the NLB's IPv4 and the address reserved for it;
    **etcd encryption at rest**
    (secretbox — the architecture.md §6.5 residual-risk mitigation for
    cluster secrets in a $0-trust tenancy); on the control planes,
    **etcd's metrics listener**, plain HTTP on port
    `ETCD_METRICS_PORT` (2381) at every address of the node, both
    families, which serves the fsync histogram §6 reads; on the control
    planes, **etcd's heartbeat and election timeout** (an item below),
    and **etcd's own compaction** of its history past 10 minutes
    (`ETCD_COMPACTION_RETENTION`), without which a full store cannot be
    emptied (cluster/nodes.md §1.2);
    the **kubelet's throttle on a container's memory**, below its limit
    (an item below); the kubelet's
    `systemReserved`, without which eviction does not work (the legacy
    CP-starvation lesson, architecture.md §6.5), and on the control
    planes **the control plane's reservation**: enough CPU to keep
    `/podruntime`, the group etcd runs in beside the kubelet and
    containerd, ahead of the pods, the API server's requests, and
    eviction at 1 GiB of available memory (cluster/nodes.md §1.1, which
    sizes them); on the worker, **user namespaces**, which Talos switches
    off (an item below); every node's **site label**, `conventions.SITE_LABEL`,
    from the site the stack declares for it: `cloud` on the nodes it
    creates as OCI instances and `home` on the homelab worker; on the
    control planes, **one image pull at a time**, because the images
    unpack onto the disk etcd syncs to and a burst of unpacks stretches
    its syncs into seconds (cluster/nodes.md §1.2, which sizes the
    bound); on every node, **containerd's `blockio` class**, which caps
    a pod in it on the disk etcd shares (an item below); on the control
    planes, **Talos API access from Kubernetes** for the etcd snapshot's
    role alone (an item below); the **Talos ingress firewall** (the next
    item); kube-apiserver `anonymous-auth=false` pinned and audit
    logging on (a public 6443 warrants both, defaults notwithstanding);
    on the control planes, the controller manager's
    `terminated-pod-gc-threshold` (`TERMINATED_POD_GC_THRESHOLD`), held
    above what CronJob history keeps so that a failed run's pods are not
    the first collected; on a node a block volume attaches to (§1), the
    **node volume** and a **node label** naming
    it (`conventions.NODE_VOLUME_LABEL`), which the node affinity of a
    static volume over it matches, in the configuration the node
    boots with; and on every node, the **raw volume** `local` its thin
    pool is built on, the thin pool's kernel module and the **thin pool
    label** (`conventions.THIN_POOL_LABEL`), with **EPHEMERAL's cap**
    on a control plane, whose thin pool shares its boot volume, under
    "Document kinds" below.
-   **Each node is named what the declaration names it.** The node's
    name in the rolls (`conventions.CLOUD_NODES`,
    `conventions.HOMELAB_NODE`) is its hostname, stated in a
    `HostnameConfig` document, the form v1.13 gives in place of the
    deprecated `machine.network.hostname`. That name is what etcd knows
    a control plane's member by and what the kubelet registers the node
    under. A static hostname outranks every other source Talos reads one
    from: the VCN's hostname for a cloud instance, which carries a
    suffix when another instance still holds its label; the nocloud seed's
    `local-hostname`; and the name Talos generates. The document states
    `auto: off` beside the name, because the configuration the provider
    generates for v1.13 already carries a `HostnameConfig` with
    `auto: stable`, the patch merges into it, and Talos refuses
    `hostname` beside any `auto` but `off`. A changed name needs no
    reboot. The kubelet restarts under the new name and registers a second Node
    object beside the old one, which nothing deletes; etcd takes the new
    name when it next starts.
-   **Each node names its own factory installer.** The configuration
    sets `machine.install.image` to the installer the Image Factory
    builds from the schematic of the image that node boots, for that
    image's platform — `factory.talos.dev/oracle-installer/<cloud
    schematic>:<release>` on the cloud nodes and
    `factory.talos.dev/nocloud-installer/<worker schematic>:<release>`
    on the worker. Both values come out of the factory lookup that finds
    the boot image (`TalosArtifact.installer`), so the two cannot name
    different schematics. Left alone, the provider writes the stock
    installer there, which carries none of the worker's extensions. The
    field is not what an upgrade reads: `talosctl upgrade` installs
    whatever `--image` names, and the upgrade runbook reads that value
    from this field (operations.md §2.1). A pin bump moves the tag in
    the configuration, and changes nothing else on a node. Where the
    apply is staged ("No apply reboots a node" below), the tag moves in
    the active configuration at the next reboot; until then it is the
    node's `persistent` configuration that names it, which is where the
    runbook reads it first.
-   **The control planes grant one Talos role to one namespace.**
    `machine.features.kubernetesTalosAPIAccess` is on, with
    `allowedRoles` holding `os:etcd:backup` alone and
    `allowedKubernetesNamespaces` holding `etcd-backup` alone: one grant,
    `conventions.ETCD_SNAPSHOT_GRANT`. The namespace holds the etcd
    backup's own workloads and nothing else.
    A pod in that namespace asks for a Talos client certificate through a
    `talos.dev/v1alpha1` `ServiceAccount`, and Talos writes the
    certificate into a Secret beside it, renews it, and refuses a role or
    a namespace the field does not list. It is how the etcd snapshot is
    to reach apid from inside the cluster (cluster/storage.md §5, which
    says what of that job is declared), and it is a credential the
    register records by its grant rather than by a row (credentials.md
    §1, rule 3). The field is the control planes'
    alone, because Talos refuses it on a worker and runs its controller
    on a control plane only. It applies without a reboot. Once it is on,
    Talos applies the `serviceaccounts.talos.dev` CRD as a bootstrap
    manifest, keeps the `talos` Service in `default` pointing at the
    control planes' apid, and adds `talos` and `talos.default` to apid's
    certificate. So `k8s-base` can declare such a `ServiceAccount` only
    once `physical` has applied the field. v1.14 moves the field into a
    document of its own, `KubeTalosAPIAccessConfig`, with the rest of
    the configuration contract (Aetf/kluster-ops#475).
-   **The controller manager keeps terminated pods past job history.**
    It deletes terminated pods beyond `--terminated-pod-gc-threshold`,
    evicted pods first and then the oldest (`gcTerminated`,
    `pkg/controller/podgc`, Kubernetes v1.36), and the control planes
    set the threshold to `TERMINATED_POD_GC_THRESHOLD`. Job history is
    what each CronJob keeps: its last successful and failed Jobs,
    as many as its `successfulJobsHistoryLimit` and
    `failedJobsHistoryLimit` say, three and one by default, and each Job
    its pods, one per attempt up to its `backoffLimit` and one more. A
    failed Job's pods are what a failed backup, drill or pull leaves for
    the playbook its alert names, and a threshold under job history
    would delete them. The room above job history is how many other
    terminated pods that evidence outlives: a failed Job stays until
    later failures push it out of its CronJob's history, so its pods are
    often the oldest terminated pods in the cluster, the first collected
    once the threshold is passed, and other terminated pods come from a
    node's graceful shutdown, where each pod a Deployment ran stays
    `Failed` beside its replacement and a DaemonSet or a StatefulSet
    deletes its own. So the threshold is held at no less than twice job
    history, and a CronJob whose history would bring job history past
    half the threshold raises it. Kubernetes' default, 12,500, lies far
    above any job history here, so under it terminated pods are never
    collected for their number. Talos sets no value for the flag and
    lets `extraArgs` set it, since it is none of the flags Talos' merge
    policy denies (`ControlPlaneStaticPodController`, Talos v1.13.9). A
    changed threshold reboots no node: the controller manager's static pod
    is replaced on each control plane, and where the replaced manager held
    the leader lease the workload controllers pause until another
    manager takes it.
-   **etcd's heartbeat and election timeout are 100 ms and 5 s** on
    every control plane (`ETCD_HEARTBEAT_INTERVAL_MS` and
    `ETCD_ELECTION_TIMEOUT_MS`, in `cluster.etcd.extraArgs`), where
    Talos leaves etcd's defaults, 100 ms and 1 s. A member that hears
    nothing from the leader for an election timeout stands for
    election, so under the defaults a stall of 2 s on the leader's path
    to one member cost that member its leader, and its API server served
    nothing until the member heard from the leader again. Five seconds
    absorbs stalls up to about that length, and not a stall of ten,
    which is a fault to find rather than one to ride out. etcd's
    [tuning guide](https://etcd.io/docs/v3.6/tuning/) puts the heartbeat
    near the round trip between members and the election timeout at ten
    round trips or more. Both values here lie far above the members'
    steady round trip, so the guide bounds neither from below, and the
    timeout is set by the stalls it absorbs. The heartbeat is etcd's
    default, stated because the timeout is read against it and because
    etcd counts a heartbeat as failed when it leaves more than two
    intervals after the last, which resolves the perf gate's reading of
    those failures, a diagnostic (`kluster.lib.monitoring.readings`), to
    200 ms. etcd refuses to
    start with a timeout under five heartbeats or over 50 s, and the
    guide warns that members carrying different values disturb the
    cluster. Neither flag is one Talos' merge policy denies
    (`internal/app/machined/pkg/system/services/etcd.go`, Talos
    v1.13.9, which runs etcd v3.6.12).

    What the longer timeout costs, read from etcd v3.6.12
    (`server/etcdserver/server.go`, `server/config/config.go`) and the
    raft it builds on (`raft.go` at raft v3.6.0):

    -   **A leader that dies leaves the cluster without one for 5 to
        10 s.** A member waits an election timeout, drawn afresh between
        one and two timeouts, before it stands, and no write commits
        until a leader is elected. A leader cut off from the other two
        keeps its role for one to two timeouts before its check of the
        quorum steps it down.
    -   **A request waits up to 15 s before it fails**, against 7 s
        under the defaults: etcd's request timeout is 5 s and two
        election timeouts.
    -   **A lease lives at least 8 s**: etcd raises a lease asked for
        under one and a half election timeouts, rounded up to the
        second, to that, and a new leader extends every lease by one
        election timeout, so none expires across an election.
    -   **A leader lost without a handover can cost the controllers
        their leases.** Writes wait out the 5 to 10 s election, and a
        controller's leader election renews within 10 s of its last
        renewal (`renewDeadline`, the default of `kube-controller-manager`,
        `kube-scheduler` and controller-runtime), so the long end of an
        election reaches it; under the defaults an election took 1 to
        2 s. A crash or an unplanned reboot of the leader is the case;
        a planned one hands over first (the next item). A controller
        that loses its lease restarts. The cost is accepted: the stalls
        of 1 to 5 s that the timeout absorbs are the ones that cost
        leases under the defaults, and a leader that dies unplanned is
        the rarer case.
    -   **A clean stop hands over leadership, but late.** etcd moves
        its leadership to another member as it stops, after it has
        closed its client listeners, which it allows up to its request
        timeout, and Talos kills etcd 10 s after asking it to stop (its
        runner's default `GracefulShutdownTimeout`). So every runbook
        that reboots or replaces a control plane that answers moves
        etcd's leadership off it first (operations.md §2.1, §2.7, §3.1,
        §3.4, §12.3, and the reboot in step 3 of §3). Each also asks the
        members that stay, before the node goes down, for a read that a
        member whose disk hangs cannot answer (operations.md §2.7, step
        1). The others have no leader to hand over: a reset of a machine
        that does not answer (operations.md §3, step 5) cannot reach it,
        a member whose disk hangs cannot make the move, a control plane
        whose member is not healthy is reset behind a reading that
        another member leads (operations.md §3.1), and the rebuilds
        (operations.md §3.5, §3.6, §3.7) take every member down together
        or start where quorum is already gone, so no member is left to
        take the lead.

    **A change to `cluster.etcd` reaches a member only when its etcd
    starts again.** The apply lands it in the active configuration and
    restarts no member, and says nothing of that: Talos turns the
    document into etcd's arguments as its etcd service starts
    (`PreFunc`), no controller restarts that service on a change, and
    the service refuses `talosctl service etcd restart`. Each member
    takes the change at its node's next boot, and the reboots that bring
    it are operations.md §2.7's, one control plane at a time.
-   **Every node carries containerd's `blockio` class
    `etcd-disk-writer`** (`conventions.ETCD_DISK_WRITER`;
    cluster/nodes.md §1.2, which sizes it), as two `machine.files`
    entries (`blockio_patch`). One is the class file,
    `/var/lib/blockio/classes.yaml`, in the format of `goresctrl`, the
    library containerd loads it with: on a control plane the class caps
    writes to every whole disk, `/dev/sd[a-z]`, at the class's write
    bandwidth and write operations, and on the worker it is empty,
    because the worker's disk holds no etcd. The pattern reaches the
    system disk whichever order the kernel finds a control plane's disks
    in, and names no partition, which `io.max` refuses. The other is a
    part of containerd's configuration,
    `/etc/cri/conf.d/20-customization.part`, which names that file as
    containerd's `blockio_config_file`. Talos merges it into the
    configuration containerd imports through its own `/etc` file
    resource rather than as a user file under `/var`, and reads a part
    at that one path alone, so the part holds every setting the cluster
    gives containerd. A file Talos creates anywhere else must be under
    `/var`. containerd v2.3.8 loads the class file once, when it starts
    (`plugins/services/tasks/local.go`), and puts a container in the class
    by its pod's `blockio.resources.beta.kubernetes.io/pod` annotation,
    read when it creates the container; `runc` then writes the class's
    caps to the container's own `io.max` and fails the start if that
    write fails. A pod naming a class its node lacks is refused at
    creation, which is why every node carries it. Talos writes
    the class file only at boot, and at every boot, which is how
    a changed file reaches a node whose `/var` holds the old one. The
    apply that carries the change is accepted all the same, so what a node
    runs is read off the node, and each node takes the change when it
    reboots ("No apply reboots a node" below). **From v1.14 on, nothing
    orders the write ahead of containerd's start**
    (`cri.ServiceController`, which waits for the network, the volumes and
    the files under `/etc`), and the file is read once, at that start.
    So a node can hold the new file and run the old class, and a node
    made anew can run without the class and refuse each pod that names
    it. The cap in a running container is what says which, and another
    reboot cures it (operations.md §2.7, step 4). A change to a rate
    reboots every control plane, one at a time, since the worker's class
    is empty whatever the rates; a change to the class's name reboots
    every node. A change to the part of containerd's configuration needs
    no reboot: Talos restarts containerd for it at once. The class fails
    closed where the file is missing, or refused by `goresctrl`'s strict
    decoding, which leaves `blockio` off and refuses every pod naming
    the class, and where it names a partition, which refuses the pod's
    start. It fails open on a device that matches nothing and on a rate
    that does not parse, which a live read of a pod's `io.max` shows,
    and otherwise only a warning in containerd's log.
-   **The kubelet slows a container before its memory limit**, on every
    node. `memory_throttle_documents` turns on its `MemoryQoS` gate and
    sets `memoryThrottlingFactor` to 0.9
    (`conventions.MEMORY_THROTTLING_FACTOR`), and the kubelet then gives each
    container it creates a `memory.high`: its request and nine tenths of
    what lies between that and its limit, or the node's allocatable
    memory where it has a request and no limit. From that threshold up
    the kernel makes the container wait while its memory is reclaimed.

    It is there for a container that writes a file faster than the disk
    takes it. The file's pages are charged to the container until they
    are on the disk. At the limit the kernel does not wait for a page on
    its way there: it finds nothing to free, and kills a container that
    may hold next to no memory of its own. The kernel's own throttle on
    such a writer reads the container's counters seconds late
    (`mem_cgroup_wb_stats`, `mm/memcontrol.c`, Linux 6.18), by when a
    fast one is at its limit, and over NFS it keeps none for a container
    at all. A larger limit only takes longer to fill.

    -   **A container whose request equals its limit gets no threshold**,
        and is killed as it would be without the setting. Neither does
        one that states no request and no limit.
    -   **The room above the threshold is a tenth of what lies between
        request and limit**, and a writer can still outrun a small one:
        eight writers at once were killed where they had `6Mi` of it, and
        one writer on a disk of 5 MB/s where its request was three
        quarters of its limit. A lower request widens it.
    -   **A container that needs more than its limit is still killed**,
        only later, since it is slowed on its way there. Where a
        container's own memory stays over the threshold and under the
        limit, the kernel all but stops it for as long as it does, and
        does not kill it. Its probes fail.
    -   **It reserves no memory.** The gate writes a container's
        `memory.min` and `memory.low` only under
        `memoryReservationPolicy: TieredReservation`, and writes 0 under
        the default, `None`, which is left in place
        (`generateLinuxContainerResources` and `setMemoryQoS`,
        Kubernetes v1.36.3).

    **Talos' own OOM handler would kill another pod for it**, so every
    node also carries an `OOMConfig` document. The kernel counts a
    container's wait at its threshold as memory pressure, in the whole
    node's figure too. By default, the handler kills a pod in either of
    two cases (`DefaultOOMTriggerExpression`, Talos v1.13.9): while Talos'
    own groups, `system` and `podruntime`, are under memory pressure, and
    while the whole node is, its `memory_full_avg10` over 75. One
    container of a quiet node that outgrows its threshold meets the
    second. The handler then kills another pod, since it passes over any
    whose containers all have a memory limit: first the largest that has
    no request and no limit, such as the Cilium operator's; on a node with
    none, the largest that has a request and no limit, which is the API
    server on a control plane and the Cilium agent on the worker, whose
    BGP session announces the home front door's addresses. `cilium-envoy`
    has a request so that it is in the second group (cluster-infra.md §2).
    The document's `triggerExpression` is the first case alone
    (`OOM_TRIGGER`). A node that is short of memory still has that case,
    the kubelet's eviction and the kernel's own OOM killer.

    The threshold reaches a container when the container is created; one
    that runs keeps what it was created with. `talosctl validate` passes a
    kubelet field it does not know, so that a node has both keys is read
    from its kubelet:
    `mise x -- kubectl get --raw /api/v1/nodes/<node>/proxy/configz`.

    **Kubernetes 1.37 turns the gate on by itself and gives the factor no
    default**, so the change that moves `versions:kubernetes` onto it
    drops the gate and keeps the factor. Without the factor that release
    sets no threshold.

    **All of it goes once the kernel the nodes run no longer kills such a
    writer.** The reading: eight pods, each with a memory request and
    limit of `256Mi` and an `emptyDir` of its own, write
    `dd if=/dev/zero of=<new file> bs=1M count=1024` into it on a node
    holding 5 GiB of clean page cache. `/sys/fs/cgroup/memory.high`
    reads `max` in each, a request that equals the limit being given no threshold, and
    none of the eight is killed. The clean cache is part of the reading,
    since a kernel can pass without it and fail with it. What goes:

    -   `memory_throttle_documents` with `OOM_TRIGGER`, both kubelet keys
        and the `OOMConfig` together, and its call in `patches`;
    -   here, this item, the throttle in the first item's list and in the
        list of what stays in `v1alpha1`, and the `OOMConfig` entry under
        "Document kinds";
    -   in operations.md §1, the sentence on 1.37 in the Kubernetes row
        and the one that names this reading in the Talos row;
    -   in operations.md §12.2, reading 4, the last sentence on a killed
        mover;
    -   in operations.md §13.2, step 2, the case of `file_writeback` and
        the paragraph that ends the step;
    -   in cluster/nodes.md §4.4, from "all but the pages on their way to
        the disk" to where a limit is set, the threshold in what running
        into a memory limit is, and the sentence on a working set that
        peaked between the threshold and the limit;
    -   in cluster/migration.md §0, rule 6, the file written faster than
        its disk took it, and item 5's reason for reading the API
        server's container;
    -   in `kluster.lib.monitoring.readings`, the thresholds in the
        comment and the note of `apiserver_memory_pressure_full`;
    -   in `components.monitoring.memory`, the threshold in the reason of
        the recent store's limit, in Grafana's comment and in those of
        `HISTORY_STORE` and `RECENT_QUERY_BOUND`;
    -   `conventions.MEMORY_THROTTLING_FACTOR`, and in `kluster.lib.k8s`
        `Memory.threshold` and what `Measured.ran_into_memory_limit` and
        `Start.unfit_memory` judge by it, with their cases in
        `tests/test_k8s.py`;
    -   in workloads.md §1, the threshold in the clause on the start's
        peak and in that on a peak at a limit, and the two sentences on
        the threshold a memory limit is argued by;
    -   in `components.apps.authelia`, the threshold in the reason and the
        comment of the server's memory limit and in the comment of its
        `GOMEMLIMIT`, and the test then fits both under the limit;
    -   in `components.coredns`, the paragraph on the memory figures of
        Talos' manifest;
    -   in `components.cilium`, what the comment of `ENVOY_MEMORY_REQUEST`
        says of a limit, and in `tests/test_cilium.py` the assertion that
        Envoy has none;
    -   in cluster-infra.md §1, item 6, the clause on the kubelet slowing
        the recent store, in its §2, the sentence on why Envoy's pod has no
        memory limit, and in operations.md §6.5, the threshold in its last
        paragraph.
-   **The worker admits a pod in a user namespace of its own**, one with
    `hostUsers: false`, whose root is no user of the node's. Talos sets
    `user.max_user_namespaces` to 0 on every node, among the kernel
    settings it hardens a node by (`GetKernelParams`,
    `pkg/kernel/kspp/kspp.go`, v1.13.9), and there the sandbox of such a
    pod fails with `no space left on device`. `worker_patch` sets it to
    11255 (`WORKER_USER_NAMESPACES`), the number
    [Talos documents](https://docs.siderolabs.com/kubernetes-guides/security/usernamespace),
    and nothing else is needed: the kubelet's and the API server's gate,
    `UserNamespacesSupport`, is on and locked in Kubernetes v1.36, and
    Talos leaves `kernel.yama.ptrace_scope` at the level such a pod
    starts under. A control plane keeps the 0.

    The kernel asks no privilege of whoever makes a user namespace, and
    whoever makes one holds every capability inside it, so what the 0
    closes is the kernel's code behind those capabilities. With the limit
    raised, a container's seccomp profile decides
    (`contrib/seccomp/seccomp_default.go`, containerd v2.3.8):

    -   **A container under the runtime's default profile makes none**: the
        profile refuses `unshare`, and `clone` with a namespace flag. That
        is every container that names no profile, since the kubelet runs
        with `seccompDefault`, which Talos' generated configuration turns
        on (`defaultRuntimeSeccompProfileEnabled`).
    -   **The profile allows both to a container that adds
        `CAP_SYS_ADMIN`**, and a container that is privileged or whose
        profile is `Unconfined` runs under none. Pod Security admission
        refuses all three at `baseline` and at `restricted`, with
        `hostUsers: false` too, so only a namespace at `privileged`, or
        `kube-system`, which Talos exempts, holds one. Today those on the
        worker are in the pods of Cilium's agent and of `TopoLVM`'s node
        service, which are the node's root without it, so the raised limit
        gives them nothing, and in those of the CI runners, which make
        theirs inside the one their pod is given
        ([workloads.md](workloads.md) §4). What any other container in such a namespace
        may add is cluster-infra.md §0.
    -   **A container that names the CI runners' profile** (the next item)
        makes one too, with no capability. Pod Security admission refuses a
        `Localhost` profile at no level, so whoever creates a pod on the
        worker can name it. Nothing but the runner does. **Accepted**: what
        runs in a container cannot change its own profile, so the actor is
        code that creates pods, a controller's or an operator's
        ([threat-model.md](../threat-model.md) §2.5), and it fails the third
        clause of §4 there, since closing it takes a policy on every other
        namespace.
    -   **Any pod may ask for `hostUsers: false`**, at every level, and is
        given a namespace. Its containers then make no other but by the
        same rule.
    -   **Of Talos' own processes**, `apid` is a container under that
        profile with no capability. The dashboard on the console has no
        capability either and no profile, so it can make one, but it holds
        machined's socket, which is the node. The rest are the node's root.

    The limit is written the moment the configuration is applied, with no
    reboot and no restart, and a pod that failed for it starts at the
    kubelet's next try. A limit lowered again ends no namespace that
    exists.
-   **The worker holds the seccomp profile that the CI runners name**
    (`RUNNER_SECCOMP` in `components.talos`), by `machine.seccompProfiles`.
    It admits every call but a few, each with its reason there: `io_uring`,
    `userfaultfd`, `open_by_handle_at`, and the sockets `AF_ALG` and
    `AF_VSOCK`. It is no copy of the runtime's default with a call added,
    since a copy misses what upstream closes in its own list later, and
    what it closes needlessly stops a job. What a refusal list misses is a
    call that is new, so a Talos release that moves containerd is read for
    what containerd closed.
    [threat-model.md](../threat-model.md) §2.11 says what a job reaches
    under it.

    Talos writes the file, `/var/lib/kubelet/seccomp/profiles/ci-runner.json`,
    when the configuration is applied, with no reboot, and at each boot, once
    EPHEMERAL is mounted. A runner whose pod is started before it is there
    fails to create its container, and the kubelet tries again. This prints
    what the node holds:

        mise x -- talosctl -n <worker> read /var/lib/kubelet/seccomp/profiles/ci-runner.json
-   **The Talos ingress firewall is the only filter on ports.** It is a
    `NetworkDefaultActionConfig` of `block` plus a `NetworkRuleConfig`
    per opening, and the subnet in front of it narrows no port (§1;
    architecture.md §4.1). Its enumeration rule (2026-08-24) is **only
    ports that terminate in the host netns**, each opening stating its
    protocol and its sources. apid 50000/tcp and kube-apiserver
    6443/tcp (a hostNetwork static pod, so host-side despite also being
    an NLB listener) are open to anywhere. So is KubeSpan
    51820/**udp**: one of its peers, the homelab worker, comes from a
    home address that is dynamic, and WireGuard answers no packet not
    keyed to a peer. So are the Gateways' ports
    (`conventions.GATEWAY_PORTS`), 80/tcp and 443/tcp, on every node (the
    Service ports item below). The
    kubelet 10250/tcp is open to the cluster's own ranges alone (the VCN,
    the cluster VLAN and both pod ranges), and so is every other host
    port a pod calls on its own node (the next item). The
    DHCPv6 client 546/udp is open to link-local sources alone: a cloud
    node's IPv6 address is leased over DHCPv6, and the server's Reply
    comes from its own address rather than the multicast group the
    Solicit went to, so it matches no connection-tracking entry. The
    homelab worker additionally takes BGP 179/tcp from the UDM and opens
    `worker-gua-sync`'s host-network metrics listener
    (`conventions.WORKER_GUA_SYNC_METRICS_PORT`, `9966/tcp`) to the
    cluster's own ranges alone (the next item); control planes open
    neither. The
    default-action document is on every node because without it Talos
    keeps the openings and accepts every other port. etcd's HTTP listener,
    2383/tcp, which Talos v1.14 adds on a control plane, is one that it
    closes.
-   **KubeSpan carries every packet addressed to an address a node
    holds**, in both families and in both directions of a flow. A
    peer's allowed IPs are every routed address the node holds — a
    cloud node's private IPv4 and its GUA, the worker's cluster-VLAN
    address and its GUA — beside its KubeSpan address, and a node routes
    into the `kubespan` interface by destination, what it forwards as
    well as what it sends. A public IPv4 is no address a node holds: a
    cloud node's is a one-to-one NAT on OCI's side (the item on node
    names below), the worker's is the home router's, and each is a
    WireGuard endpoint and never an allowed IP. etcd, `trustd` and the
    apiserver's calls to a remote kubelet go between node addresses, so
    they ride `kubespan`, and the ingress chain accepts that interface
    ahead of every rule, so no opening names them. Two consequences
    follow. A packet one node sends to another out of its physical link
    is answered over `kubespan`, so a reading taken across the subnet
    between two nodes sees one direction of the flow. And where a host
    outside the cluster hands a node's connection to another node with
    the source kept, as the balancer does to a backend, the answer is
    addressed to a node and enters `kubespan`, reaching the caller from
    the backend's address rather than the one it dialed, unless the
    caller's end is an address no node holds. That decides what a node
    reaches at the balancer's two fronts (architecture.md §3.2 item 3).
    **etcd's metrics listener takes no opening.** It has two readers. The
    API server's node proxy makes a call between node addresses that
    rides KubeSpan to another control plane and enters on `lo` at its
    own, and the chain accepts `lo` ahead of every rule too. vmagent, the
    monitoring stack's scraper, is held at the home site
    (`components.monitoring`), where no control plane is: its scrape
    leaves its node masqueraded to that node's address, rides KubeSpan
    and enters on `kubespan`. A scraper on a control plane would not
    reach the listener of its own node, since that call arrives on its
    pod's device with a pod-range source, which no rule admits to this
    port. That is a second reason vmagent is held at home, beside its
    scrape of the homelab host (cluster-infra.md §1, item 6). The
    listener binds every address, because both readers dial the node's
    internal address, and with no rule naming its port it answers nothing
    from outside the cluster. A worker runs no etcd. Inside the cluster
    more than its readers reach it: every KubeSpan peer, the homelab
    worker's host among them; any pod on another node, whose call is
    masqueraded to its node's address and rides KubeSpan; and any pod on
    the control plane itself, by calling a host address inside the pod
    range, which the ingress chain admits on any port, as it does all
    traffic between the pod and service ranges. **That reach is
    accepted** under threat-model.md §4, on its second clause: the
    listener serves counters, histograms and health, never a key or a
    value, the class of host metrics rfc-007 §4.3 already lets a pod read
    at 9100 and 9962–9965.
    Traffic from a pod to a listener in the
    host netns rides it only when the listener is on another node: Cilium's
    tunnel carries traffic addressed to pods, not to a node's own
    addresses, so that call leaves its node masqueraded to a node
    address. On the pod's own node the call arrives on the pod's device
    with a pod-range source, which no interface rule accepts. So **a host
    port a pod calls on its own node is opened from the cluster's own
    ranges and from nothing else**, the kubelet's sources applied to every
    such port. Those ports are the metrics endpoints the scraper, a
    pod, reads off processes on the host network: Cilium's agent 9962,
    operator 9963 and Envoy 9964, Hubble's metrics server 9965, the
    node exporter's 9100 (rfc-007 §4.3), and on the homelab worker
    alone `worker-gua-sync` on 9966 (cluster-infra.md §2). Every other port Cilium listens
    on takes no opening: node-to-node traffic rides KubeSpan, the local
    ones bind `127.0.0.1` or `::1`, and the rest serve what this
    installation does not use: the Hubble server, mutual
    authentication, Cilium's WireGuard and `geneve`, which are off.
-   **Service ports.** A raw TCP/UDP LoadBalancer Service's traffic is
    intercepted by Cilium's BPF datapath at tc ingress *before* nftables
    and sent to a backend, so it serves with no firewall entry, while an undeclared
    port falls through to the host stack and hits the default-deny. For
    those Services per-service admission control *is* the KPR datapath,
    and machine config carries none of their ports. **A Gateway
    listener is different**: the datapath marks its packets for the
    node's Envoy and hands them up the host stack, where they cross the
    ingress chain like any traffic to the host netns, and only an
    opening admits them. **The Gateways' openings are derived from
    `conventions.GATEWAY_PORTS`**, the structure their listeners and the
    balancer's take, and never listed: each port is opened from anywhere,
    over TCP, on every node, which admits the balancer's node check
    (§1) from a source OCI does not publish. On a
    cloud node those ports are the internet's by design, and nothing on
    the host binds them but through the proxy; on the worker, the site
    gateway forwards none of them (physical/gateway.md §4.2). The
    raw-Service half is verified both ways at bootstrap (§6); recorded
    fallback if BPF precedence fails on the chosen datapath mode: copy
    the exposure census's raw ports — the ones a Service's pods answer,
    rarely changing — into machine config the same way, accepting the
    cross-stack cost only in that world.
-   **Document kinds.** A patch is either a strategic merge into the
    `v1alpha1` document or a configuration document of its own kind,
    which the provider appends beside it. Whatever the release of the
    contract (the next item) deprecates in `v1alpha1` travels as its own
    document instead; at v1.13 that is every field of `machine.network`.
    The documents the component emits:
    -   `KubeSpanConfig`, on every node: KubeSpan on at the link MTU
        `conventions.KUBESPAN_MTU`, every other setting Talos' default.
        The MTU equals Talos' default and is stated so that a moved
        default cannot part it from Cilium's, which is sized from the
        same constant. By default, pod networks are not advertised over
        the mesh (Cilium's tunnel carries pod traffic), traffic to a
        peer that is down does not bypass the mesh, and no extra
        endpoints are harvested. The document carries no `filters`, so a
        node advertises every address it holds, in both families alike
        (the KubeSpan item above). That costs a node's connection to the
        balancer's IPv6 front, whose answer a backend sends over the mesh
        rather than back through the balancer, and nothing a node runs
        dials that front (architecture.md §3.2). Excluding the GUAs
        (`excludeAdvertisedNetworks`) would make IPv6 a case of its own
        and move node-to-node IPv6 off the mesh: onto the internet
        between the worker and the cloud nodes, and into the ingress
        firewall, whose cluster ranges name no GUA block and cannot name
        the worker's, which is the home provider's. A configuration that
        also configures KubeSpan in `v1alpha1` is refused by the
        document's own validation.
    -   `HostnameConfig`, on every node: the node's declared name as a
        static hostname, with `auto: off` (the item on node names
        above).
    -   `OOMConfig`, on every node: when Talos' own OOM handler kills a
        pod, its one field `triggerExpression` (the item on the kubelet's
        throttle above).
    -   `LinkAliasConfig`, naming the node's one physical link
        `uplink`, and a `LinkConfig` on that alias — on the node whose
        machine configuration states an address, the homelab worker. The
        alias's selector is shown physical links alone, so `true` matches
        each, and an alias with a fixed name takes only where exactly one
        matches: a machine with two physical links gets no `uplink`, and
        with its default DHCP off it boots with no address on any link,
        reachable only on its console. So the worker's domain has exactly
        one interface (`test_homelab.py`). A cloud instance has exactly
        one VNIC for the program's own lookups: every lookup of a node's
        VNIC reads the first VNIC attachment listed
        (`kluster.components.cloud.nodes`) — today the node's GUA, its
        VNIC's OCID (`vnic_ids`), and the private IP the reserved address
        follows — and `test_physical_links.py` holds the program to
        declaring no second one.
        The worker's `LinkConfig` carries its static address with the
        VLAN's prefix, which brings the subnet route a lease would have,
        and a default route via the gateway, and no lease. It therefore
        takes Talos' default resolvers, where a cloud node takes the
        cloud's resolver at `169.254.169.254` from Talos' `oracle`
        platform, and its IPv6 is the kernel's SLAAC
        (physical/homelab-host.md §2).
    -   `NetworkDefaultActionConfig` and `NetworkRuleConfig`, the
        ingress firewall above.
    -   `UserVolumeConfig`, on each node a block volume attaches to,
        named for the volume's row: a `partition` volume selecting the
        disk that is not the boot disk (`!system_disk`), `maxSize: 100%`
        with `grow` on, XFS stated, no encryption. The type is stated
        because a `disk` volume is located by its selector alone, with
        `system_disk` unbound, so it could not select by exclusion; the
        filesystem is stated because a volume found carrying another is
        refused rather than mounted, so a changed Talos default would
        strand every existing volume. Talos mounts it at
        `/var/mnt/<name>` and finds it on every later boot by the
        partition label `u-<name>` it wrote; what it will and will not
        format, and how a directory inside it reaches a pod, are
        storage.md §6. The volume is part of the configuration the node
        boots with because the table is known at day 0, while the
        attachment waits on the instance: the disk arrives on a node
        that already runs the document. `TalosCluster` refuses a volume
        on a node outside the cluster and two volumes on one node, since
        the selector cannot tell two data disks apart.
    -   `RawVolumeConfig` named `local` (`conventions.THIN_POOL_VOLUME`), on
        every node: one partition on the disk its selector finds, and no
        filesystem, since the cluster builds the volume group and its thin
        pool on the partition itself (cluster/storage.md §3.4).
        `THIN_POOLS` in `components/talos` holds each node's selector, size
        and EPHEMERAL cap, keyed by its hostname, so every rendering of the
        node carries them. The worker's fills its pool disk, `maxSize: 100%` with
        `grow` on, by the selector `disk.serial == "kluster-pool"`, the
        serial the domain's stylesheet gives that disk (§3, "Pool disk"):
        a positive selector names the disk rather than excluding the
        others, so it holds whatever disks the domain gains. A control
        plane's is 30 GiB of its boot volume
        (`conventions.CONTROL_PLANE_THIN_POOL_GIB`), by the selector
        `system_disk`, with `minSize` and `maxSize` both at that size:
        Talos makes a partition as large as the room it finds between its
        least and its most, so a least below the most could make a smaller
        pool.
        Talos labels the partition `r-local` and finds the volume by that
        label at every later boot. Beside it, in `v1alpha1`, the node loads
        `dm_thin_pool` (`machine.kernel.modules`), which Talos does not
        load on demand and a thin pool cannot be made without, and carries
        `conventions.THIN_POOL_LABEL`, whose value is the volume's name.
    -   `VolumeConfig` named `EPHEMERAL`, on each control plane, its one
        field `maxSize` at 16 GiB (`conventions.CONTROL_PLANE_EPHEMERAL_GIB`),
        so that EPHEMERAL leaves the thin pool its room on the boot volume;
        the disk and every other field stay Talos' defaults. The worker
        renders none, and its EPHEMERAL fills its system disk. Talos makes
        EPHEMERAL in the system disk's wave, ahead of every user and raw
        volume, and each volume states its size, so each is made at its
        own beside the other on 47.8 GiB. **Talos reads the cap only when it
        makes the partition**: on a node whose EPHEMERAL already fills the
        disk it changes nothing, the existing partition being past its cap,
        which Talos leaves as it is rather than shrinking. That node's raw
        volume finds no room. Its `volumestatus` reads `failed`, its error
        that one disk matched and had not enough space, and Talos retries
        it. Nothing waits on it but a volume the node has yet to make that
        Talos orders after it: no boot step, no health check, no volume
        already made, and no reset. EPHEMERAL takes its cap when it is made
        again, in place, by operations.md §3.1's sitting.

    **A host path a pod reaches is a Talos user volume under
    `/var/mnt`, and the machine configuration carries no kubelet
    mount.** The kubelet runs in a container that gets `/var/mnt` bound
    read-only with slave propagation, so it can create nothing inside a
    plain directory there, while a mount made under `/var/mnt` reaches
    it writable. A user volume is such a mount, and it is what Talos
    names in place of `machine.kubelet.extraMounts`. The kubelet mount
    has no future besides: v1.14 deprecates it, the multi-document
    `KubeletConfig` has no mounts field, and a configuration carrying
    that document refuses any `machine.kubelet` beside it.
    `tests/test_talos_config.py` holds the rule for every node shape.

    Everything else stays in `v1alpha1`, because v1.13 has no document
    for it: the node labels as `machine.nodeLabels`, a pool's kernel
    module as `machine.kernel.modules`, the kubelet's
    `systemReserved`, eviction threshold, pull bound and throttle on a
    container's memory as
    `machine.kubelet.extraConfig`, and the API server's requests as
    `cluster.apiServer.resources` among it, the worker's limit on user
    namespaces as `machine.sysctls`, the CI runners' seccomp profile as
    `machine.seccompProfiles`, and the `blockio` class's
    files as `machine.files`.
    A change to a running node's configuration takes effect without a
    reboot, but for `cluster.etcd` and the `blockio` class file ("No apply
    reboots a node", below). The kubelet restarts under
    a changed `machine.kubelet`, and a changed `cluster.apiServer`
    replaces the API server's static pod on each control plane. A change
    to its `certSANs` replaces the controller manager's and the
    scheduler's as well, because Talos issues the certificates of all
    three as one set, whose version each pod names. The
    applies wait for one another's acceptance and not for the API server,
    so the control planes' API servers restart together, and the API
    goes unanswered for as long as one restart takes. etcd, a Talos service,
    is untouched. v1.14
    deprecates much of that for documents of their own — the two named
    for a `KubeNodeConfig` and a `KubeletConfig` — and a base generated
    for its contract already carries those documents, so that move is the
    contract's.
-   **The contract stands apart from the release.** Every node's
    configuration is written for one Talos minor,
    `CONFIGURATION_CONTRACT` (`components.talos`), which decides the
    documents and defaults of the base the provider generates, and so
    the form of the patches. The release the nodes run is
    `versions:talos`, which reaches a configuration as its installer and
    as nothing else. Talos reads a configuration written for an earlier
    minor, and a regular upgrade does not ask for a newer contract (the
    provider's documentation of `talos_version`,
    `terraform-provider-talos` v0.12.0). So a Talos minor waits for no
    change to the configuration, nor for a release of the provider, as
    long as it accepts the contract's form, which the next item asks of
    it.

    The contract moves in a change that writes the patches in the newer
    form, and it brings that release's defaults with it: v1.14's turn on
    workload isolation and the periodic trim of filesystems. It waits on
    a pulumiverse-talos release built on v1.14's machinery, which the
    pinned one is not: asked for that contract, it answers with v1.13's
    form (Aetf/kluster-ops#475).
-   **Talos validates what the component renders, in `checks`.**
    `tests/test_talos_validate.py` renders every node shape the
    component produces the way the provider does — the base
    configuration `talosctl gen config` generates for the contract,
    with the component's patches applied — and runs
    `talosctl validate --strict` over each in `cloud` mode, which is
    the mode both the `oracle` and the `nocloud` platform run in. The
    `talosctl` is `mise.toml`'s, pinned to the release `versions:talos`
    names and moved with it by one renovate rule, so a document that
    the fleet's release does not validate fails the pull request
    rather than the first `up`. The gate is stricter than a node on
    warnings, which a node returns from an apply while accepting the
    document. It accepts one, by its whole text (`ACCEPTED_WARNING`
    there): v1.14's deprecation of `machine.files`, for which the
    contract has no document. Any other warning fails the pull request
    of the release that brings it. The gate does not see what a node
    checks against its own running state on top of the document — at
    v1.13, the install disk in `metal` mode and the kubelet and
    control-plane image tags.
    Nor does it see what the provider refuses: `pulumiverse-talos`
    decodes the patches with the machinery it was built with, an older
    release than the fleet's ("A changed cluster endpoint", below, is one
    difference). So the suite asks the provider too: it runs the plugin
    the locked SDK registers, the one a deploy runs, and puts to it the
    call the program makes for each node, and one it refuses fails the pull
    request with the provider's own message. Neither check stands in for
    the other: the provider decodes a value without validating it, so a
    route's destination that `talosctl validate` refuses gets past it.
-   **One rendering, booted and applied.** What a machine boots with is
    delivered before that machine exists (`user_data`, seed image), so
    it names nothing the cloud assigns to the finished instance, and day
    1 applies every node that same rendering over apid. A node launched
    before a configuration change booted the older rendering, and the
    apply is what brings it current. The chain is two components because
    day 0 is knowable up front and day 1 needs the address each machine's
    apid listens on.
-   **Kubernetes is a pin of its own.** The release every node's
    configuration names for the kubelet and the control plane's
    components is `versions:kubernetes`, which `TalosCluster` hands to
    the provider. Left unset, the provider renders the default of the
    Talos machinery it was built from, so a relock of the provider
    would move Kubernetes on every node in one apply. The pin is apart
    from the Talos release's default because a Talos release onto the
    next minor reaches the nodes before Kubernetes may move: the deploy
    chain applies `physical` before any node takes the release
    (operations.md §2.1), and the release the nodes still run refuses
    the next minor. The stack exports the pin as `kubernetes_version`,
    the release the configurations it last applied name.

    A node takes a configuration's `cluster` and `machine.kubelet`
    sections without a reboot. An apply that carries a moved pin
    therefore moves that node's components as it lands, node after
    node, with none of `upgrade-k8s`'s checks, its pre-pull or its
    bootstrap manifests, and an apply of an older pin moves them back.
    So the running components move by `upgrade-k8s` to the pin first:
    the deploy chain runs it in `up-physical`, once its reviewer has
    approved and before the apply, which then writes no image
    (operations.md §2.9).
-   **No apply reboots a node.** Every configuration apply names a mode
    (`APPLY_MODE`, `components.talos`), and Talos reboots a node under none
    of the modes it has (`ApplyConfiguration`, `v1alpha1_server.go`, Talos
    v1.14.9). That holds the quorum against a configuration change: the
    restart it needs is an operation, one control plane at a time, and
    never part of the apply.

    -   **`no_reboot` is the standing mode.** A node takes the document
        whole and at once, and answers that it did, whatever changed in
        it. It refuses one that does not validate, with nothing written.
    -   **What a node takes only at its boot is accepted in silence.**
        Nothing tells such a change from one that is live: the apply
        succeeds, the plan after it is empty, and the node's configuration
        is the new one, while the node runs on what it read when it booted.
        **So such a change counts as live once the thing itself has been
        read on the node, and never by its configuration.** operations.md
        §2.7 takes that reading ahead of the reboots and after them. Of
        what this program declares, two things are so:

        -   the section `cluster.etcd`, read when the service starts (above);
        -   the `blockio` class file, an entry of `machine.files`, which
            Talos writes as it boots (`WriteUserFiles`,
            `v1alpha1_sequencer_tasks.go`).

        The code that renders each says so to whoever changes it. Talos'
        own list
        ([Edit Machine Configuration](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/system-configuration/editing-machine-configuration))
        is longer: a kernel module taken out of `machine.kernel` stays
        loaded until the reboot, for one. A new field is read against it.
        The base that the provider generates holds more of them, such as
        `machine.features.diskQuotaSupport`, which a relock of the provider
        or another contract can move, and operations.md §2.7 has no reading
        for those: the pull request that moves one brings its own.
    -   **A change to containerd's part of the configuration restarts
        containerd on every node within seconds**, since the applies wait
        for no health. That part is the other entry of `machine.files`,
        and Talos renders and applies it by itself (`cri.ServiceController`).
        The containers that run stay up, etcd and the kubelet among them,
        and none starts until containerd is back.
    -   **`staged` holds a whole document back until the node's next
        boot**, which lets a change land with the reboots, one node after
        another, where `no_reboot` lands it on all of them at once. Until
        the mode is set back, every other change is held back as well, and
        each run warns that the mode is `staged` (operations.md §2.7).
    -   **A node on Talos v1.13 refuses, under `no_reboot`, a document that
        changes what it takes only at boot** (`CanApplyImmediate`,
        `v1alpha1_runtime.go`, v1.13.14), with nothing written. A node that
        holds such a change staged refuses every document that keeps it. A
        node is on v1.13 until its upgrade, and again after a `rollback`.
        The refusal quotes the lines that differ, and three lines around
        them, which can hold a secret: a changed `machine.token` is quoted
        with the private key of the Talos API's CA below it, and a changed
        `persist` or `machine.type` with the token. Pulumi hides in a
        provider's error only a value the stack's configuration holds as a
        secret (framework/pulumi.md §5.2), and these stand in the state
        alone. The deploy's log is public. So `stack-up`, through which
        every deploy job runs its `pulumi up`, prints a node's answer up to
        the line that names the failure and withholds what it quotes
        (`src/kluster/scripts/stack_up.py`); operations.md §2.7 says how to
        find the lines. It knows an answer by its wording, which a release
        can change. The token comes from the secrets resource alone, which
        is protected, and changes only with every root, by a rebuild
        (credentials.md §5.5).
    -   **The applies run one after another so that a refusal stops the run
        at the first node.** An apply waits for no reboot and for no
        health, so the order protects no quorum by itself.
    -   **The provider's `staged_if_needing_reboot` is not used.** A single
        dry run decides it, which on v1.14 never names a reboot, and on a
        node of v1.13 it can reboot the node: where that call fails, the
        apply is made in `auto` (`handleRebootPrevention`,
        `terraform-provider-talos` v0.11.0).
-   **Where a machine is reached**: a call over apid is *dialed* at
    one address, whose certificate it verifies, and *names* a node in
    the request. Every call the stack makes — each apply, the
    bootstrap, the kubeconfig read, the health check — is dialed at
    one management address, the NLB's IPv4, which forwards 50000 to
    every control plane, and the exported talosconfig names the same
    single endpoint. The control plane that answers forwards the call
    to the node it names, on 50000 with the machine PKI, verifying
    that node's certificate against the name. It needs neither etcd
    nor Kubernetes for that, so the bootstrap, the cluster's first
    contact, takes the same path as every apply, and so does a call to
    the worker, which crosses KubeSpan to reach it. The backend the NLB
    picks does not matter, and nothing outside the site needs a route
    to the worker.
-   **The exported talosconfig names no node**, so a `talosctl` command
    names its own by `-n`, and one that names none is refused before it
    dials. `talosctl` takes an empty `-n` as none given and goes to the
    configuration's `nodes` (`NewClientFactory` in
    `cmd/talosctl/pkg/talos/global/factory.go`, Talos v1.14.9), so with a
    list there a `reset` or a `reboot` whose target came out empty would
    reach every node on it. An empty `-e` changes the way in alone: the
    call is dialed at the configuration's endpoint, the management
    address, and is for the node that `-n` names. Two forms are dialed all
    the same. `talosctl health --server=false`, which only reads, asks
    whichever control plane the endpoint reaches. And a list joined out of
    empty parts, `-n ","`, is refused by the control plane that answers,
    part by part, before it asks any node (`NewAPID` in
    `internal/app/apid/pkg/backend/apid.go`).
-   **A node is named by an address it holds on an interface**: a
    cloud node by its private IPv4, the worker by its cluster-VLAN
    address. apid's certificate carries the addresses the node holds
    on its links, `127.0.0.1`, its hostnames, and whatever
    `machine.certSANs` lists. A cloud node's public IPv4 is a
    one-to-one NAT that sits on no interface, and Talos' `oracle`
    platform reports no external address, so that address is in no
    certificate and a call dialed or named there fails verification.
    It is no address Kubernetes reports for the node either, and the
    health gate matches the names it is given against those. A
    certificate carries two NAT addresses, the management address and
    the one reserved for the NLB (§1), which are one once the NLB holds
    the reserved address. Every control plane renders them under
    `machine.certSANs` and `cluster.apiServer.certSANs`, in the
    configuration it boots with and in every one applied to it, so a
    replacement boots reachable.
    A worker renders neither, and its configuration reads neither
    address: what dials it directly, the drill's reset
    of an old worker (operations.md §3.5) and a reading from the home LAN
    (operations.md §3), names its cluster-VLAN address, which its
    certificate carries. Each call of the stack depends on the forward it
    is dialed through, the listener and the backends, because the address
    exists before they do, and no input carries that order.
-   **The health gate is ordered behind every machine it reads.** The
    check is an invoke, and it is made only once every input of it is
    known and every resource it depends on exists. A cloud node's
    address is its instance's output, which carries that order. The
    worker's address is a convention, which carries none. So day 1 takes
    each node's machine beside its address (`TalosDay1`'s `machines`),
    the worker's being its domain, and the check depends on every one. A
    preview that creates or replaces a resource the check depends on,
    such as the worker's domain, does not make it, so that run passes
    its preview with any node down. Its update makes the check once the
    resource exists, and waits the provider's ten minutes from there. A
    refresh or a destroy passes the same way where such a resource is
    out of the state, or is read as gone. Every other run of the program
    makes the check: a preview, a refresh and a destroy that run the
    program, and an update, each failing after those ten minutes while
    any node is cordoned or down, a preview having written nothing. A
    check that fails in an update ends the program there: the steps made
    are written, and no stack output is.
-   **What fails closed**: an NLB at an address no certificate names,
    through which every call fails verification. An NLB created again
    takes the reserved address, which every control plane's certificate
    names, so its move leaves every Talos call open (operations.md
    §3.9). What still fails closed is an NLB created while no control
    plane has taken a configuration that names the reserved address. The
    way back in is then the address each node always carries, its
    on-interface IPv6 (`node_guas`), dialed from a host with an IPv6
    route and holding the talosconfig. A node that holds a
    configuration without the SAN fails a call the NLB hands to it and
    is reached through any node that has it, by its private address,
    which its certificate carries whatever its configuration says; one
    node with the SAN is enough to reach every node.
-   **A changed cluster endpoint refuses every service account's token
    signed before it.** Talos gives an API server the cluster endpoint as
    its one `service-account-issuer` and its one `api-audiences`, and an
    API server refuses the token of an issuer it does not list. A pod's
    calls to the API then fail until its kubelet has renewed its token,
    which it does once 80% of the token's life has passed: within about
    48 minutes for the 3607 seconds of an ordinary one. operations.md
    §3.9 is the sitting that meets it.
    An API server that listed the endpoint to come beside the current one,
    in `cluster.apiServer.extraArgs`, would refuse none, once the lists had
    been live for longer than any token signed before them. **No list is
    written in any `extraArgs`**, because the pinned `pulumiverse-talos`
    refuses a configuration that holds one: it is built with
    `github.com/siderolabs/gen` v0.8.6, and the check there for unknown keys
    (`xyaml.CheckUnknownKeys`) takes a list in place of a plain value from
    v0.8.7 on alone. What the lists wait on is a stable `pulumiverse-talos`
    built on `terraform-provider-talos` v0.12.0 or later, whose `go.mod`
    names v0.8.7.
-   **Footgun on record**: destroy-time `reset = true` wipes *all* disk
    partitions (provider issue #205) — never enabled, on any node,
    whatever it carries; node replacement is explicit, and destroys no instance through
    the program: a lost node is refreshed out of state and created again,
    and a deliberate replacement terminates the node outside the program
    and takes the same path (operations.md §3.1).
-   **The kubeconfig is issued again within its renewal window.** Its
    client certificate lives a year, and the `Kubeconfig` resource
    plans a new one in whichever apply runs within
    `certificate_renewal_duration` of its expiry, which the component
    sets from `conventions.cluster.KUBECONFIG_RENEWAL`, the provider's
    own default of 720 hours, stated so that the alert on the copies of
    the kubeconfig is held against the window the resource takes. A
    refresh issues nothing. From the moment the window opens, every
    plan of this stack shows the `Kubeconfig`'s update, which is the
    renewal and not drift; `KubeconfigCopyExpiring` asks for the apply
    and the copy that follow it (operations.md §2.5).
-   **A moved management address issues the kubeconfig again.** The
    `Kubeconfig` is dialed at the management address, its `endpoint`,
    which is also the server its kubeconfig names. The provider's update
    reads no kubeconfig outside the renewal window: it would record the
    new address beside a kubeconfig that still names the old server. So
    the `Kubeconfig` is declared `replace_on_changes=['endpoint']`, and
    its delete calls no node. Its create reads the kubeconfig that the
    first control plane renders from the cluster endpoint it then holds.
    The apply to that control plane has set the endpoint by then, since
    the `Kubeconfig` depends on it through the `Bootstrap`. Every copy of
    the old kubeconfig then names a server that the cluster has left, and
    is made again from the new one (operations.md §2.5).
-   **Secrets in state, accepted**: the TF provider's ephemeral
    resources don't bridge to Pulumi, so `machine_secrets` (cluster PKI)
    lives in Pulumi state — passphrase-encrypted, in the TLS-guarded
    Postgres backend (ci.md §1).
-   **A move of the Talos pin leaves the roots alone.** The secrets
    resource's `talos_version` is the version contract its roots are
    generated under, and the provider reads it when it creates them and
    never again. It still plans an update when that version rises, and
    when it falls a replacement, which would draw every root anew. So
    the program ignores a change of it: a new cluster's roots are
    generated under `versions:talos`, and a later move of the pin, up or
    down, plans nothing on them. An import records a version of the
    provider's own there, which nothing reads
    (`talos_machine_secrets_resource.go` in `terraform-provider-talos`
    v0.11.0).
-   **Roots are adopted from a bundle.** A rotation of the cluster's
    certificate authorities on the nodes (`talosctl rotate-ca`) leaves
    the state's `machine_secrets` holding roots the nodes no longer
    trust. The state takes the rotated roots back by the provider's
    import: `talosSecretsImport`, a plain value of the stack's
    configuration, names a secrets bundle on the workstation, in the form
    `talosctl gen secrets --from-controlplane-config` writes from a
    control plane's configuration, and `TalosCluster` hands that path to
    the secrets resource as its `import` option. The run replaces the
    resource by import under its own name, and it stays protected. Every
    configuration rendered from the adopted bundle is the one the nodes
    already hold, so each node's `machine_configuration_apply` plans an
    update that changes nothing on the node, and the talosconfig's client
    certificate is issued under the new authority. The value is absent
    from the committed stack file and is never committed: the operator
    sets it in the working copy for the one run that adopts, since that
    run reads the working copy's stack file, and removes it afterward.
    The run after that plans no step for the secrets, whether the value is
    removed or kept with the bundle gone. The state keeps the bundle's
    path as the resource's import ID until an `up` without the value
    clears it, a rewrite with no step, which the deploy chain's plan reads
    as `state-only` and applies unattended (framework/ci.md §3).

**Day-2 is talosctl, deliberately.** OS upgrades (`talosctl upgrade`)
and `upgrade-k8s` are imperative operations — not wrapped in
fake-declarative command resources. `talosctl upgrade` is run by hand,
node by node (operations.md §2.1). `upgrade-k8s` runs in the deploy
chain: `up-physical` runs it ahead of its apply, on its reviewer's
approval, through the `kubernetes-upgrade` console script, which reads
the release every component runs against the pin first (operations.md
§2.9). The scheduled etcd snapshot is not
one of them: it is the cluster's to take, under the Talos grant above
(cluster/storage.md §5, which says what of it is declared). mise only *provides* the
tools; the procedures themselves are `just` recipes or, where real
logic is involved, Python console scripts in this repo (the
`update_crds` pattern). The
official provider's v0.12 `talos_machine`/`talos_cluster` resources add
real drift detection and upgrade orchestration; **tracking item**: adopt
them for day-2 once v0.12 is stable *and* has reached the Pulumi bridge.

## 3. Homelab (pulumi-libvirt)

-   **Worker VM**: 16 vCPU and 64 GiB, which no wave of the migration
    changes (nodes.md §4.2, migration.md §0 rule 4),
    bridged onto the cluster VLAN (id 7, `192.168.70.0/24`) at the
    static `192.168.70.10`, its system disk and its pool disk on `fast`;
    each disk's size and its growth are physical/homelab-host.md §1. The
    VM's **system design** — disk shape (raw sparse files in one ZFS
    dataset, virtio-blk), the second host bridge over the
    tagged VLAN interface with the host's own leg beside it, the
    GPU passthrough, and the host-prep aconfmgr change-set
    the program assumes — is
    **[physical/homelab-host.md](../physical/homelab-host.md)**; this
    section owns only how it is declared. Talos via the `nocloud`
    image variant, machine config on the seed below — the seed
    carries the machine secrets: like the disk, it is a volume declared
    `0600`, and it lives outside every host snapshot/backup scope, in the
    disks' dataset.
-   **Volume**: created *from* the decompressed `nocloud` image, which
    the provider uploads into the pool over the same connection it
    defines the domains through — so the first boot follows from an
    apply rather than from an operator writing an image by hand. The
    disk is created at the capacity `conventions.HOMELAB_DISK_GIB`
    declares, which `HomelabHost` takes as `disk_gib`. The provider
    refuses `size` beside `source` and sets the capacity from the source
    file's length (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_volume.go`), so the capacity is stated in
    the disk's stylesheet instead (below), with an allocation of zero:
    libvirt creates a sparse file of the declared length, and the
    provider uploads into its head only the source's own length, so the
    file keeps the declared one. The run that creates the worker passes
    day 1's health gate on the disk as created, and the growth of a
    running disk is the host-side procedure of homelab-host.md §1.
    `size`, `source` and `xml` are then ignored on that resource,
    because a libvirt volume has no update path at all and any field
    that diverged — a file the host has grown, an image a Talos
    self-upgrade has replaced, a capacity or a mode the program has
    restated — would otherwise propose destroying the worker's disk. A
    replacement is still created from the run's own values of all three,
    the declared capacity among them. Where the `size` read back is not
    the declared capacity, `HomelabHost` warns, naming both and the one
    a replacement would create. The names of the pool and the volumes
    are stated rather than generated, since the name is what `virsh`
    lists and what the files on the host are called. So the volume is
    deleted before it is replaced: creating a volume, the provider
    adopts an existing volume of the same name and uploads into it, so a
    replacement made before the delete would write the new image into
    the live disk and then delete it as the original.
-   **Pool**: every volume of the worker, both disks and the seed, is in
    one `dir` pool, `kluster-fast`, over the directory
    `conventions.HOMELAB_VOLUMES_DIR` names in the ZFS dataset
    `fast/kluster`, whose reservation covers both disks' length. It names
    no permissions, so the directory keeps the mode the host preparation
    gives it; the dataset and the directory are host preparation
    (homelab-host.md §4). The pool is protected: to delete a `dir` pool,
    the provider stops it (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_pool.go`), under the worker's disks. A
    volume's `pool` is one of the fields that replace it, and is not
    ignored, so a volume declared in another pool is made anew there.
-   **Seed**: an ISO 9660 image labelled `cidata` holding `user-data`,
    the worker's machine configuration, and `meta-data`, derived from
    the node and static, with no `network-config`. Its
    `local-hostname` is the domain's name, `kluster-worker`; the static
    hostname the machine configuration states (§2) outranks it, so the
    worker is named `worker` and that field decides nothing. Talos' `nocloud`
    platform finds a `cidata` filesystem on any disk whatever its bus,
    and reads `meta-data` at every boot and `user-data` only while the
    disk's STATE partition holds no complete configuration. It reads
    `network-config` at every boot too, and the seed carries none: the
    worker's addressing is in its machine configuration, an absent
    `network-config` is read as absent, so the node's cached
    configuration stands, and an empty one would fail to decode. The
    program builds the image (`components/homelab/seed.py`) and writes
    it, a working file rather than a slot (homelab-host.md §6), into the
    stack's own directory under `.credentials/libvirt/`, `0600`, under a
    name that is the digest of what it carries; it is uploaded into the
    pool as an ordinary volume declared `iso`, the format libvirt probes an
    uploaded ISO as and reads back, and attached as the domain's second
    virtio disk, read-only, so Talos leaves it out of provisioning: a
    writable seed would be a candidate for a node volume whose selector
    finds its disk by exclusion (`!system_disk`, §2).
    Neither the provider's `CloudInitDisk` nor the domain's `cloudinit`
    attribute is used: the attribute attaches an IDE CD-ROM, which q35
    has no bus for, and the resource builds its image with a `mkisofs`
    on the machine running the stack, which nothing can pin. No registry
    `mise.toml` installs from carries a `mkisofs`, a `genisoimage` or an
    `xorriso`, and a program a provider runs is pinned like every other
    command-line tool (framework/pulumi.md §3.2), so the program builds
    the image with `pycdlib`, a locked Python dependency.
    The seed is first-boot input, so it ignores later changes to its
    `source`, and `ConfigurationApply` keeps the running worker current,
    as it keeps the control planes current (§1), so a new rendering
    plans nothing on the seed or the domain. It is replaced with the disk
    (`replace_with`), so a new disk boots the rendering current at the
    run that created it, and it is deleted before it is replaced for
    the disk's reason.
-   **Pool disk**: the worker's claims, a volume of its own,
    `kluster-worker-pool.raw`. It is created empty, raw, at the capacity
    `conventions.HOMELAB_POOL_DISK_GIB` declares, which `HomelabHost`
    takes as `pool_disk_gib`. It states no `size`: the capacity is
    stated in the disk's stylesheet, as the system disk's is, with an
    allocation of zero and the mode `0600`. It ignores `size` and `xml`
    for the system disk's reasons, and is deleted before it is replaced
    for the same one. It is protected, and no other resource's
    replacement replaces it: neither the system disk nor the seed names
    it, so a rebuild of the worker attaches the pool disk it had to the
    new domain (operations.md §3.2), and only a deliberate replacement
    of the disk itself replaces it, which a rebuild of the whole cluster
    needs (cluster/storage.md §3.4). Talos finds it by the serial the
    domain's stylesheet gives it (§2, "Document kinds").
-   **Domain**: the machine type is q35, because the GPU is a PCIe
    hostdev (homelab-host.md §3), which the provider's default i440fx has
    no PCIe bus for. It is fixed when the domain is defined, at the
    version that the host's QEMU gives the alias `q35` then, such as
    `pc-q35-11.1`. Once a newer QEMU has moved the alias on, the provider
    reads the domain's version by its own name
    (`terraform-provider-libvirt` v0.8.1, `libvirt/utils_domain_def.go`),
    and an update of `machine` leaves the domain as it is. So `machine` is
    ignored, and only a replacement takes the version of its day. It would
    without the option as well, so the option is no reason to protect the
    domain ([style/pulumi.md](../style/pulumi.md)), and a protected one
    would refuse the rebuild below. The CPU is the host's as it is
    (`host-passthrough`): with one host there is no migration target, and
    a portable model would hide instruction sets from the guest for
    nothing. The domain
    starts with the host (`autostart`), since a node a host reboot
    leaves stopped is one somebody has to remember to start. It is
    declared running, so an apply that finds the domain stopped starts
    it again, which the day-1 chain needs because it waits on the node
    answering. Running is the provider's default; the argument is stated
    so that the declaration shows it. Its three disks are virtio-blk, the
    provider's default bus, with no `virtio-scsi` controller, which no
    disk needs: the system disk first, so it is `vda`; the seed second,
    which Talos finds by its label; and the pool disk third, which Talos
    finds by its serial. Attaching a disk replaces the domain, so a disk
    added to the list is a drained window (cluster/storage.md §3.4), run
    as operations.md §3.2 gives it. Its one interface is on
    the second host bridge, with the declared MAC (homelab-host.md §2,
    which also gives when the provider sets it), so a running domain
    declared with another MAC keeps its own and shows a diff that never
    converges. A serial console is how a machine that fails before apid
    comes up says why, since the host is headless. Its size is
    cluster/nodes.md §4.2's, and a change to it replaces the domain. Its
    name is stated for the reason given under "Volume", and a
    domain's name is fixed when it is defined, so a replacement deletes
    the old domain's definition before it defines the new one.

    **A replacement powers a running domain off.** To delete it, the
    provider destroys the domain (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_domain.go`), on which libvirt signals QEMU
    and tells the guest nothing. Nothing at the pin declares a shutdown
    ahead of it, and `running` only ever starts a domain. QEMU stops the
    guest, completes and flushes what the guest had submitted to its
    disks, and exits. So the guest loses only what it held in memory: the
    pages of a mounted filesystem not yet written back, and a thin pool's
    open transaction, which dm-thin commits at every flush and otherwise
    every second.

    So a replacement made on purpose is made on a worker held empty,
    whose claims are unmounted (operations.md §3.2). A worker shut down
    first would close its pool no further, since Talos deactivates no
    volume group at shutdown.
-   **Rebuilding the worker** is two commands, from the root of the
    checkout that holds `.credentials/`:
    `mise x uv -- uv run ci-stack physical state unprotect '<disk URN>'`,
    then `mise x uv -- uv run ci-stack physical up --replace '<image
    URN>' --replace '<disk URN>'`, the disk being
    `…:Volume::kluster-worker-disk` and the image the worker's
    `FactoryImage`, `…:FactoryImage::kluster-worker-nocloud`, in
    `ci-stack physical stack --show-urns`. The disk is created
    from the image's file on the machine running the apply, which the
    provider opens only at the create (`terraform-provider-libvirt`
    v0.8.1, `libvirt/volume_image.go`, `IsQCOW2`), after the old disk is
    deleted; the image's replacement is created first and puts the file
    there when it is missing (operations.md §3.2). The run deletes the
    disk, the seed and the domain, the disk last, before it creates any
    of them again, the seed from the current rendering, and the
    program's `protect` protects the new disk in the same run. The
    disk's `source` is declared through a guard
    (`components/homelab/rebuild.py`) whose
    `before_delete` hook on the disk refuses the delete while no file
    is at the path this run declares, naming the two-flag command. The
    path is this run's rather than the one in state: a delete hook is
    handed the inputs the disk was created with, and after a Talos bump
    those name an image the rebuild does not put back. A run that names
    the disk alone with the file missing deletes the seed and the domain
    and keeps the disk, and an `up` with no `--replace` creates those
    two again on it; its preview passes the health gate, the domain
    being still to be created (§2). The pool disk is neither of them: the run
    keeps it, and the new domain attaches it. The hook is recorded in state with the disk,
    so a delete that is no replacement meets it too: a plain `destroy`
    refuses the disk before deleting anything, since the engine runs no
    delete hook without the program, and a `destroy --run-program`, or
    an `up` of a program that no longer declares the worker, deletes
    the seed and the domain and then fails at the disk, on the
    program's `protect`, on the guard, or with `hook
    "kluster-worker-disk-source" was not registered`. The disk leaves
    the stack on purpose only after an `up` of a program that still
    declares it with the hook unbound. A `talosctl reset`
    that wipes STATE on the kept disk is no way to a fresh worker: the
    node then boots the seed as it stood at the last rebuild.
-   **What the provider cannot declare is one stylesheet layer**,
    applied when the domain and the volumes are created: each disk's
    `cache=none` and `discard=unmap` (homelab-host.md §1), the pool
    disk's serial and its 4096-byte logical and physical sectors, the
    seed's read-only flag, the GPU's hostdev, a domain with no display —
    the provider adds a SPICE display, and the host's QEMU has none — a
    volume's mode, `0600` where the provider writes `0644`, and each disk's
    capacity,
    beside its source or with none, with an allocation of zero, since libvirt
    allocates a volume that states no allocation in full on the host
    (libvirt v11.8.0, `src/conf/storage_conf.c`, and `createRawFile` in
    `src/storage/storage_util.c`).
    The two disks share a stylesheet of their own for the last: the seed's is
    unchanged by it, and a seed whose stylesheet moved would be
    replaced, and the domain with it. The directory above the
    volumes keeps the host's mode, with the search bit for others that
    QEMU needs: the system instance runs QEMU as `libvirt-qemu`, not as
    root, and libvirt's QEMU driver hands a domain's disk images to that
    account when it starts the domain (`dynamic_ownership` in
    `qemu.conf`, on by default; libvirt's `drvqemu.html`, "POSIX
    users/groups"). The driver gives the disk back to root when the
    domain stops (`remember_owner`), and the read-only seed stays QEMU's
    from the worker's first start on: "The user/group of read-only
    images is not restored as with read-write images" (`qemu.conf`). So
    a `0600` image is readable by root and by QEMU, and by no other
    account. The provider applies each by running `xsltproc` on the
    machine running the program, which `mise.toml` pins
    (framework/pulumi.md §3.2). The layer is the templates under
    `components/homelab/templates/`, the pin, and the definitions the
    provider generates, as its debug output recorded them — the domain's
    transcript `tests/data/homelab-domain.xml` and the volume's
    `PROVIDER_VOLUME_XML` in `tests/test_homelab.py` — with the cases
    over them, one of which fails when the installed provider is not
    the transcript's release. It goes when the pinned provider declares
    each of them and its SSH transport offers only the configured
    identity (homelab-host.md §6 rules out one that offers an agent's
    keys first). The v0.9 line declares them — a volume's mode as
    `target.permissions.mode` in v0.9.9's `docs/resources/volume.md`,
    and a `capacity` that may be larger than the source image, with an
    `allocation` beside it, in its `internal/provider/volume_resource.go`
    — and its transport offers the agent's keys first.
-   **GPU hostdev**: the Arc A380, one PCI hostdev at the address
    `conventions.HOMELAB_GPU` names, `managed='no'`, so the domain starts
    only while the host has the card on `vfio-pci` (homelab-host.md §3).
    The provider's `Domain` takes no hostdev at the pin, so the domain's
    stylesheet above appends it. The stylesheet is an input of the domain
    that forces a replacement (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_domain.go`), so adding the card, moving it
    or taking it away replaces the domain and none of its volumes, in a
    drained window (operations.md §3.2). The card's audio function is not
    passed.
-   **The session**: `qemu+ssh` as the host's own service user, and the
    provider is built inside the component that owns the connection,
    which is where its private key is read and the only place that key
    appears. The URI is derived on every run rather than configured:
    the identity and the pinned `known_hosts` are written into the
    checkout and named **relative to it**, since the URI is a provider
    input in state and an absolute path is a diff no other machine can
    resolve. The transport's parameters, the pin and the working-file
    boundary they sit behind are
    [physical/homelab-host.md](../physical/homelab-host.md) §6.
-   **The home-automation domain is not declared here.** It shares the
    host, and this stack says nothing about it: no resource, no
    configuration key, no ignore list. Its full XML stays with the
    host's own configuration management, beside the rest of that host's
    preparation, and that is where recreation (a host-side `virsh
    define`) and drift detection (a normalized `virsh dumpxml`
    comparison, an operational drill) both live. Four ways of declaring
    it were measured against the live definition and the libvirt
    provider, and each is blind or destructive somewhere that matters;
    the comparison and the reasoning behind leaving it out are
    [rfc-002](../rfc/rfc-002-src-layout-and-the-gateway.md)
    §13. The libvirt session above is unaffected — it is the worker
    VM's, and so is everything §3 declares.

## 4. UDM (device-files dynamic provider + bridged filipowm/unifi)

Per architecture.md §5.2 (full push-direction absorption): the
device-files provider (SSH, `/data`, idempotent diff/apply, post-apply
hooks; the UDM's **SSH host key is pinned** — the session crosses
ZeroTier, and an accept-new first contact would hand a MITM root on
the gateway. The pin is a `conventions` constant and a declared input
on every device resource, like the address dialed: a public key that
a preview shows is a pin a reviewer can check, where a secret-typed
configuration value would be redacted in the one place anybody would
look. The client credential that answers it goes the other way — read
by the provider itself, out of stack configuration, in its own
process, and appearing on no resource: what a resource carries is a
short digest of it, which is what makes a rotation visible in a
preview) manages the device's
entire desired state — the nspawn container services
(units + digest-pinned rootfs images from homelab-containers CI via
`DeviceArtifact` (architecture.md §5.2) — including
the **ZeroTier member container**, host-networking + `/dev/net/tun` +
`/data`-persisted identity, architecture.md §5.3), the recovery script
in `on_boot.d` that re-establishes all of it after a firmware update
and decides which services a deployment restarts (physical/gateway.md
§1.1), the `systemd-networkd` configuration that holds the machines'
ports out of `networkd`'s hands and turns its foreign management off
(physical/gateway.md §1.2), `kluster-ddns` (the standalone dynamic DNS
daemon, its systemd unit, its declarative JSON configuration and its
root-`0600` Cloudflare token file under `/data/custom/ddns/`,
physical/gateway.md §4.2 rule 9), caddy's configuration, and secrets.
What a dynamic provider
is mechanically — the pickle in each resource's state, the credential
read in `configure`, the two properties `check` injects to make a
rotation visible, and the traps that come with all three — is
[framework/pulumi.md](../framework/pulumi.md) §5. ZeroTier Central's network config
(managed routes via the UDM member, member authorizations) is managed
from the `physical` stack via the bridged `zerotier/zerotier`
provider (architecture.md §5.3). The controller's autobackups are
pulled by a yadm timer on the homelab host (physical/gateway.md §1.6).

The same session carries **one read**: the site's delegated prefix,
which the ISP decides and moves, and which the controller does not report.
`kluster.providers.pd_lease` reads the device's PD lease,
`/data/udapi-config/pd.leases`, in `check` on every preview and
update, and writes nothing anywhere; it uses the transport's read verb
alone, and the same pinned key and client credential as every device
resource. `Gateway` declares it once, through
`components/gateway/prefix.py`, which gives the prefix (exported as
`delegated_prefix`) and the sorted /64s the lease names across the
site's networks (physical/gateway.md §4.2).

A root filesystem is a tree rather than bytes in state, so
`DeviceArtifact`'s surface is `root` — the directory the tree is
unpacked into — plus the pin that fills it. **The device does the
pulling.** Handed `repository@digest` over the session already open, it
runs `skopeo copy` into a staging OCI layout beside the tree and
`umoci raw unpack` out of that layout, then swaps the result into place
with two renames: no archive crosses the runner and no image is decoded
on it, digest verification belonging to `skopeo` and the whiteout and
extended-attribute semantics to `umoci`. Both binaries reach the device
in the persistence layer's package set (physical/gateway.md §1.2), and
a device without them fails the pull by name. Beside the tree the device
keeps one marker naming the manifest digest it came from, which is what
a preview compares against the pin. The marker is written **before** the
hook, because the hook restarts the container only when it sees the
marker change, and a hook that does not succeed withdraws it again —
leaving a tree of unknown provenance, which the next preview reports as
work to do.

The **unifi provider (filipowm/unifi via the Terraform bridge,
architecture.md §5.1)** manages the controller-side resources, each
pair's order and the site's BGP configuration aside, which are dynamic
resources of this repository's own, **all in this stack** — the co-location exception on record: gateway
resources follow the gateway's credential tier, so the `apps` CI
environment never holds a controller credential; app components keep
a pointer (workloads.md §4). The census: the **cluster VLAN network
object** (id 7, `192.168.70.0/24`, on the delegated prefix at the /64
the gateway allocates it, with no prefix id declared,
physical/gateway.md §1) and the **firewall zone of its
own** it is placed in — the isolation the shared server LAN could not
offer (physical/gateway.md §4.2) — the **site's BGP configuration**,
the FRR text the routing session is (physical/gateway.md §1.3), with
neighbor = `conventions.HOMELAB_NODE_IPV4`, a constant and deliberately not an
output of the libvirt resource: the worker's address is written statically into
its machine config, and everything that names it — the routing session, the
peer-port forward, the name day 1's apid calls give the worker — reads that same constant, so no session
depends on a lease; the IPv6 routes' next hop =
`conventions.HOMELAB_NODE_LINK_LOCAL`, a constant of the same kind, derived from
the MAC the libvirt domain is declared with — the IoT→lan-pool zone
policies with their address groups, Home Assistant's allow to the
whole pool ahead of the IoT VLAN's drop among them (architecture.md
§3.4 — the v4 group and the ULA group are separate objects, UniFi
address groups being single-family; Home Assistant's allow names its
address as a literal in each family), on the same pair the **refusal of
a home device at an overlay address**, IPv4 alone, toward a group that
holds the overlay's subnet, with a return-only allow ahead of it for the
replies to what a member opens (physical/gateway.md §4.2 rule 11), the
**refusal of the PS4's DNS**, but over IPv4 to the home's networks, by
the MAC addresses of `conventions.PS4`, in one policy on that pair, one
on Internal → Internal and one on Internal → Gateway
(physical/gateway.md §4.2 rule 12), the
**zone-matrix policies of the new
zone** — cluster→Internal and Internal→cluster, with the IoT VLAN
dropped ahead of the latter as a single-family pair and a return-only
allow ahead of that drop, so a reply to what a node opens passes it,
open directions a new zone is blocked in; cluster→External declares
the egress a new zone is given by default, which the design relies on — a
**`ZonePolicyOrder` on every zone pair
that carries a policy**, but on Internal → Internal, which the census
shares with the operator's own policies (physical/gateway.md §4.2
rule 12) — position is not a property of a policy, and
on the inbound pair a drop declared after the allow matches nothing;
the order sends the whole batch the controller requires and treats a
custom policy of the pair that the census does not own as drift, since
a pair the census orders is the census's whole, so a rule wanted there
is a row of it whatever traffic it is about (physical/gateway.md §4.2) —
the **allow from External to the Gateway zone** of ZeroTier's UDP to the
gateway's overlay member, both families, on the one port its daemon is
pinned to (`conventions.overlay.UDM_PORT`), with no return flag, the
device's own traffic toward the WAN being a predefined accept
(physical/gateway.md §4.2 rule 7),
the qbittorrent v6 allow on `External → cluster`, on the port and
transports of its row in the exposure census (`conventions.routes.SiteForward`) — targeting the cluster zone whole, so ISP delegated prefix
rotations leave it in force without an apply (physical/gateway.md §4.2
rule 5) — and its v4 peer-port forward to `192.168.70.10`, declared
because `qbittorrentOnWorker` says qbittorrent runs on the worker, the
**home site's front**, TCP 443 to the cluster zone whole in IPv6 and a
forward to the worker in IPv4, neither of which waits for anything
(physical/gateway.md §4.2 rule 9), **the ssh of each host the internet
reaches by it** (`conventions.hosts`), by a forward in IPv4 and an allow
toward the host's network in IPv6 (rule 10 there), the
**site's gateway settings**, an adopted controller object of which the
census owns two things: the UPnP block, with the cluster network's
opt-in declared off and the server LAN's held in the console, which
`gateway-health` reads (physical/gateway.md §4.2 rule 8), and how long
the gateway keeps a UDP flow (rule 13 there), and the
**fixed-IP reservations** that hold the homelab host's address,
`conventions.homelab.HOMELAB_HOST`, which its overlay member maps
`conventions.overlay.HOMELAB_PORT` to, no two of the forwards, that
mapping and the allow to the Gateway zone opening one port and
transport at the WAN address, the UPS card's address,
`conventions.UPS_CARD`, which the relay of its route dials, the XPS
workstation's wired dock and built-in Wi-Fi addresses,
`conventions.XPS_WIRED` and `conventions.XPS_WIFI` (`SiteDevice` entries
with no derived ULA, holding the LAN answers of `xps.h.ucw.phd`), and
the PS4's two addresses, `conventions.PS4`, which the list of Sony's names
blocked for it names (physical/gateway.md §1.7) — and
any static LAN host entries (dns.md §4). The
**`lan` pool is not in this census as an object at all**: it is
deliberately no network object and therefore in no zone, so the rules
naming it are address-group rules on the internal→external pair, not
zone policies about a pool zone. Auth: a dedicated local admin with an
**API key** — never the SSH credential — and failure retries are
throttled, to two re-attempts of a request: the UniFi login rate limit
is account-wide rather than per address, so a retry storm from a runner
locks out the people using the console. Two cover the transient
responses the controller returns under parallel load, and a failure past
them is a fault to report.

## 5. B2 (bridged provider)

The two backup buckets, their keys, and their lifecycle rules
(storage.md §4-5): the shared bucket, and the databases' own. Each is one
`BackupBucket`, and the stack program builds the account's provider, which
both declare through. (DNS — zones, base records, anchors — moved to the
`dns` stack, declarative/dns.md.)

`backup_keys` is one map over both buckets, by scope. A family's keys are
on the family's one bucket (`BackupFamily.bucket`), so a scope names one
key, and a scope declared on both buckets refuses the run.

## 6. Bootstrap order & verification checklist

Order within the first `pulumi up`: OCI network → instances (user_data
configs) ∥ libvirt VM → bootstrap (first CP) → health → outputs; the
NLB and the site's BGP configuration settle in parallel once IPs exist, and the `dns`
stack's `kluster.front` follows from the balancer's addresses. The commands this section
gives run from the root of the checkout.
Manual preconditions: OCI tenancy on PAYG and the homelab host-prep
change-set (§3); beside them, the `state-backend` stack applied
(physical/state-backend.md). ZeroTier
Central config (managed routes via the UDM member, CI member
pre-auth, the flow rules, and the managed DNS — physical/gateway.md
§2) is
Pulumi-managed via the bridged zerotier provider (architecture.md
§5.3); only if that bridge proves unusable do those settings fall
back to hand-kept manual preconditions.

**A control plane waits for the bootstrap for 30 minutes of each boot,
and reboots itself 70 minutes into it.** Talos v1.13.9 has no setting for
either figure. Until some node has been bootstrapped, a control plane's
etcd tries to join in its pre-start for `EtcdJoinTimeout`, 30 minutes
([`etcd.go` L327–333](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/system/services/etcd.go#L327-L333)),
and once that runs out the service is `Failed` for the rest of the boot:
no controller starts etcd again, the machine API refuses to start or
restart it, and a configuration apply starts no service. The boot
sequence waits for every service to come up for `BootTimeout`, 70
minutes
([`v1alpha1_sequencer_tasks.go` L483](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/runtime/v1alpha1/v1alpha1_sequencer_tasks.go#L483);
both constants in
[`constants.go` L914–926](https://github.com/siderolabs/talos/blob/v1.13.9/pkg/machinery/constants/constants.go#L914-L926)),
and when that wait fails machined reboots the node
([`main.go` L101–148](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/main.go#L101-L148)),
whose next boot opens a new window. So a bootstrap that comes late — a
run that fails between creating the instances and bootstrapping the
first, or a capacity retry in between — costs at most about 40 minutes
and a boot: a control plane still in its window joins as soon as it
finds the first member, and one that is `Failed` joins after its next
boot, with nobody acting. The run that made the late bootstrap fails at
its health gate, and the repair is the same run again once the control
planes have booted again. The reading is `mise x -- talosctl -n <node> service
etcd`: state `Failed`, its events naming `failed to build initial etcd
cluster`. Where a talosconfig is at hand, `mise x -- talosctl -n <node> reboot`
cuts the wait short, and `mise x -- talosctl -n <node> etcd status` then lists
the member; a first run that failed has exported none, and waiting is
the whole repair. **Nothing sets the kernel argument `panic=0`**,
neither the image schematic nor a machine configuration: under it
machined sleeps where it would reboot
([`main.go` L115–120](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/main.go#L115-L120)),
and a `Failed` etcd stays `Failed` until someone reboots the node.

Bootstrap-time verifications, the gate itself (several items exercise
Cilium and therefore run only after `k8s-base` is up — the gate's place
in the sequence is
migration.md §1): LB IPAM pool containing node primary IPs; NLB dual-stack listeners +
source-preservation semantics; etcd's fsync figures on OCI block
volumes, read as a diagnostic;
A1 capacity at creation; reserved-IP↔primary-private-IP NAT; Cilium's
MTU, `conventions.KUBESPAN_MTU`, over the KubeSpan underlay; talosctl reaching the homelab node via the NLB's management address (apid
proxy); the worker's uplink link-local being `conventions.HOMELAB_NODE_LINK_LOCAL`,
the next hop the gateway routes the `lan` pool's IPv6 VIPs through.

The node volumes (§1, §2) are first exercised at bring-up too, and the
same gate confirms them:

-   Talos provisions the disk when OCI attaches it to a node that is
    already running, without a reboot.
-   A user volume still waiting for its disk holds up neither the boot
    nor the health gate.
-   The volume keeps its partition and its filesystem across a detach,
    a re-attach and a reboot — the rebuild path, drilled while the
    volume holds nothing. The reading is the partition's GPT GUID and the
    filesystem's UUID, as `talosctl get discoveredvolumes` reports them
    for the partition labelled `u-<name>`: a new partition draws a new
    GUID and a format a new UUID, and neither depends on a write having
    reached the disk before a hot detach of a filesystem Talos cannot
    unmount. What a file written there would add is the kubelet's write
    path through `/var/mnt`, which is an item of its own below. The
    drill's commands are physical/gateway-cutover.md §8.1. On a cluster
    in service, each of its reboots waits for operations.md §2.7 step 1.
-   A pod writes through a static volume over the directory the volume's
    row names, `/var/mnt/<name>/<directory>`, despite the kubelet's
    read-only view of `/var/mnt`.
-   With the volume unmounted, that pod stays pending at its next start,
    its event saying that the path does not exist (storage.md §6).
-   The node label appears on the Node object.

**A node volume is re-attached through the program**, not in the
console, so that state and the cloud agree: after the drill
above detaches one, and wherever a node's volume has to be attached
again (operations.md §3.1). From the root of the checkout that holds
`.credentials/`, with `V` the row's name in `conventions.NODE_VOLUMES`:

```sh
URN=$(mise x uv -- uv run ci-stack physical stack --show-urns | sed -n "s/.*URN: \(.*::kluster-$V-attachment\)$/\1/p")
mise x uv -- uv run ci-stack physical refresh --run-program --target "$URN"
mise x uv -- uv run ci-stack physical preview --diff     # one create, of that attachment, and nothing else
mise x uv -- uv run ci-stack physical up
```

The refresh runs the program first, which writes the libvirt session's
working files a refresh of this stack dials with (homelab-host.md §6).
It drops the detached attachment from state, and the preview
then plans its create and nothing else. Both pinned releases predict
the drop, and the first drill is what confirms it: the OCI provider
voids the state of an attachment that reads `DETACHED`, and the engine
drops a refreshed resource that comes back without an ID, whatever its
`protect`. A preview that plans no change at all means the refresh kept
the attachment;
`mise x uv -- uv run ci-stack physical state delete --force "$URN"`
then takes it out of state, `--force` because the attachment is protected
(`components/cloud/storage.py`), and the same preview and `up` follow.
Any other plan is a diff nobody expected, and nothing is applied until
it has been read.

**The drill detaches the volume with `physical`'s own OCI credential**,
from the same checkout:

```sh
VID=$(mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --arg n "kluster-$V" '.deployment.resources[] | select(.type == "oci:Core/volume:Volume" and .outputs.displayName == $n) | .id')
credentials derived oci-physical detach "$VID"
```

`detach` reads the user and key out of the stack's configuration, under
the passphrase in that stack's workstation slot (credentials.md §4.4),
detaches the volume from the node it is attached to, waits for the
attachment to read `DETACHED`,
and prints the volume with `attached-to=-`. A volume already detached is
read and left.

**The etcd fsync item reads two figures for each control plane**: the
share of etcd's write-ahead-log syncs that finished within 8 ms, and the
count of `slow fdatasync` stalls etcd logged. **They are a diagnostic**
(cluster/nodes.md §1.2 rule 1): each is recorded on the work's issue
(operations.md §8) beside its baseline, the same two figures as the
previous bring-up or replacement recorded them, which a search of the
ledger for the line the loop prints, `syncs within 8 ms`, finds, and the
procedure goes on whatever they say. The item stops only on a control
plane it did not read, which is read again. What a disk bad enough to
matter breaks is the control plane's objective, quorum and an API server
answering at every moment (cluster/nodes.md §1), and that is read where
the objective is read: `EtcdNoLeader` and `EtcdNoWrites` at every moment
(operations.md §8.2, §8.9), and a wave's gate over its window
(cluster/migration.md §0 rule 6).

The share is taken off etcd's `etcd_disk_wal_fsync_duration_seconds`
histogram, which every control plane serves on its metrics listener (§2), through the API server's
node proxy: it needs no network plugin and no opening, only the
cluster's kubeconfig. From the root of the checkout, with that
kubeconfig in the workstation's slot for it,
`$XDG_CONFIG_HOME/kube/kluster` ([credentials.md](../credentials.md)
§4.4), which [physical/gateway-cutover.md](../physical/gateway-cutover.md)
§8.1's setup writes:

```sh
P=$(mise x uv -- uv run python -c 'from kluster import conventions as c; print(c.ETCD_METRICS_PORT)')
E=$(mise x uv -- uv run python -c 'from kluster import conventions as c; print(len(c.CLOUD_NODES))')
KC="${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster"
CPN=$(mise x -- kubectl --kubeconfig "$KC" get nodes -l node-role.kubernetes.io/control-plane -o jsonpath='{.items[*].metadata.name}')
N=$(echo "$CPN" | wc -w)
[ "$N" -eq "$E" ] || echo "not read: $N control planes labelled, $E declared"
for n in $(echo "$CPN"); do
    mise x -- kubectl --kubeconfig "$KC" get --raw "/api/v1/nodes/http:$n:$P/proxy/metrics" | awk -v n="$n" '
        $1 == "etcd_disk_wal_fsync_duration_seconds_bucket{le=\"0.008\"}" { within = $2 }
        $1 == "etcd_disk_wal_fsync_duration_seconds_count" { count = $2 }
        END { if (within == "" || count == "") printf "%s: not read\n", n
              else printf "%s: %d of %d syncs within 8 ms\n", n, within, count }'
done
```

Each control plane prints the syncs within 8 ms out of every sync etcd
has made since it started. Talos labels every control plane
`node-role.kubernetes.io/control-plane`, which is how the loop finds
them, and the stack declares `conventions.CLOUD_NODES` as its control
planes, which is how many it expects: a control plane the label misses
would print nothing, so a short count prints `not read` rather than
leaving that node unread in silence. A control plane the proxy cannot
reach prints `not read` too, its exposition holding no histogram. The
histogram's buckets end at 1, 2, 4, 8 and 16 ms and upward, with none at
the 10 ms of the p99 etcd's FAQ targets, so 8 ms is the edge nearest
under it, and a share of 99 % or more within 8 ms is a p99 under 10 ms.
Against a typical 1–2 ms, a share well under 99 % is one to look into
beside the baseline.

The count is the stall a share averages away: etcd logs `slow
fdatasync` for each write-ahead-log sync that takes longer than a
second. For each control plane, with the cluster's talosconfig:

```sh
log=$(mise x -- talosctl -n <node> logs etcd) && grep -c 'slow fdatasync' <<<"$log"
```

`grep` counts only a log `talosctl` returned, so a failed read prints
`talosctl`'s error and no count, rather than the `0` an empty input
would give, and a control plane that prints no count has not been read.
The item is done when every control plane has printed both figures.

A new control plane is a new boot volume, so the item runs again
whenever one is replaced. A replacement boots with the listener in its
configuration. **A control plane that was already running when the
listener was declared serves it only after a reboot.** The configuration
apply (§2) lands without one, but Talos fixes etcd's arguments when it
starts the service, and nothing short of a reboot starts it again: no
controller restarts etcd when its configuration changes, and the
machine API refuses to restart the service. So reboot each such control
plane by operations.md §2.7, whose step 4 reads the listener's flag,
`--listen-metrics-urls`.

**The NLB item keeps source preservation on both families.** Each IPv6
backend names a node's GUA inside a source-preserving backend set, the
form Oracle's cloud controller manager declares, and OCI accepts it,
although its console guide says "Preserve source IP must be disabled in
the backend set to add an IP address-based backend server": a request
through the IPv6 front reaches the node carrying the client's own
address, as one through the IPv4 front does. Whether the sentence binds
an IPv4 backend named by address is unread, and only the reserved-address
fallback of architecture.md §3.2 would name one.

**The fronts item** reads the balancer from outside the cluster, and
it runs at bring-up and at every rebuild (operations.md §3.5): an
anonymous `GET /version` on 6443 reads `401` at each of the balancer's
two addresses. It needs no network plugin, the API server being on the
host network, and runs from a host that is no cluster member and
reaches the internet in each family: a member's call to the IPv6
front fails by the KubeSpan item of §2, whatever the balancer does. It
is taken directly, never through an HTTP proxy, since a proxy that
refuses `CONNECT` to an IPv6 literal fails the request with the same
curl exit status a reset does. The IPv4 address is read under the
cluster's CA, the IPv6 address with verification off, because no
certificate names it (§2). From the root of the checkout that holds
`.credentials/`, with the cluster's kubeconfig in the workstation's slot
for it, `$XDG_CONFIG_HOME/kube/kluster`:

```sh
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" config view --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' | base64 -d > .claude/kluster-ca.pem
curl --noproxy '*' --connect-timeout 10 --max-time 20 -sS -o /dev/null -w '%{http_code}\n' --cacert .claude/kluster-ca.pem "https://$(mise x uv -- uv run ci-stack physical stack output cluster_endpoint):6443/version"; echo "exit $?"
curl --noproxy '*' --connect-timeout 10 --max-time 20 -sS -o /dev/null -w '%{http_code}\n' -k "https://[$(mise x uv -- uv run ci-stack physical stack output cluster_endpoint_v6)]:6443/version"; echo "exit $?"
```

It passes when both requests print `401` and `exit 0`: the listener of
each family forwards to a healthy backend, and the API server answers an
anonymous request with that status because `anonymous-auth` is off (§2).
A request that fails prints curl's error text, `000` and a non-zero
exit, and is recorded with all three; the bounds end one that a front
drops within twenty seconds.

The M2 bootstrap gate (rfc-007 §14, slice 13) runs these once Cilium
and the Gateways are up, a transcript per item on its ops issue:

-   No `kube-proxy` DaemonSet exists, the `kubespan` link carries the
    MTU the machine configuration states (`conventions.KUBESPAN_MTU`),
    and every KubeSpan peer is up.
-   No Gateway Service carries a `nodePort` or a
    `healthCheckNodePort`.
-   443 answers through the NLB, and an undeclared port at a node's
    public address does not.
-   Envoy's access log shows the client's address for a request
    through the NLB's IPv4 front.
-   A request answers through the IPv6 front, and Envoy's log shows the
    client's address there too, the IPv6 sets preserving the source.
-   The cluster DNS resolves through host DNS with the baseline policy
    on, and a pod's request to `169.254.169.254` is refused (the
    security item below).
-   A renewal cert-manager is made to perform is served by every
    Gateway with no Envoy restarted.
-   vmagent scrapes the node exporter on its own node, through the
    opening the cluster's ranges have (§2); a scrape of another node's
    rides `kubespan`, which the ingress chain accepts ahead of every
    rule, and exercises no opening.
-   A pod on each cloud node and one on the worker, in the
    authentication canary's namespace, `auth-canary`, and meeting
    `restricted`, requests the portal's name at each of the NLB's two
    addresses; the request answers on each family, and the client the
    access log records is the pod's own address, in the log of the
    Envoy on the pod's own node, which alone would record it (rfc-007
    §4.4). Beside it, what those addresses route
    around: from a pod under the baseline policy alone, ten connections
    on each family to the NLB's 6443, a port no Service claims at that
    address. IPv4 answers from every node, and IPv6 fails from every
    node, the worker included: the backend's answer to the pod's node,
    whose GUA the call leaves from, rides `kubespan` past the NLB
    (architecture.md §3.2 item 3). The counts go on the issue, and any
    other count is a finding of its own issue.
-   An `urgent` alert raised through alertmanager reaches the phone,
    and stopping vmalert pushes the missed check-in.

The zone-policy verification comes **before** the first `pulumi up`
rather than in the gate, because that run's first half — the targeted
apply of the gateway cutover — is what exercises it, and it runs with
the LAN's resolvers down and the machines' state already moved: the
bridged filipowm/unifi provider round-tripping a scratch
`firewall_zone_policy` (create → clean diff → delete) against the
UDM's current Network release — the resource is experimental and
targets UniFi OS ≥9, and a resource that does not round-trip here
flips the rules to the device-files provider's `UnifiFirewallPolicy`
fallback (architecture.md §5.1). The same probe checks the legacy port-forward
endpoint still accepting writes on a zone-firewall controller, which
the window itself never exercises: the declared forwards are first
written after it
([physical/gateway.md](../physical/gateway.md) §4.2). The probe runs
on scratch objects, on any day before the window
([physical/gateway-cutover.md](../physical/gateway-cutover.md) §3).

**The order's tripwire** runs when the `filipowm/unifi` pin or the
controller's Network release changes, and says whether the bridged
`FirewallZonePolicyOrder` has caught up with what the controller
requires of a batch ([physical/gateway.md](../physical/gateway.md)
§4.2). It is a scratch project in the form framework/testing.md §5.1
gives one, run in the stack's own `.venv`: a zone with no network in it,
so nothing it says matches anything, two policies from that zone to
External, and a bridged order listing one of them. From the root of the
checkout that holds `.credentials/`, with `ADDR` the address the stack
reaches the controller at:

```sh
PROBE=$PWD/.claude/unifi-probe
PULUMI=$(mise which pulumi)
probe() {
    (cd "$PROBE" && PULUMI_BACKEND_URL="file://$PROBE/state" PULUMI_HOME="$PROBE/home" \
        PULUMI_CONFIG_PASSPHRASE=probe "$PULUMI" "$@")
}
mise x uv -- uv sync
mkdir -p "$PROBE/state"
cat > "$PROBE/Pulumi.yaml" <<'EOF'
name: unifi-probe
runtime:
  name: python
  options:
    toolchain: uv
    virtualenv: ../../.venv
EOF
cat > "$PROBE/__main__.py" <<'EOF'
import pulumi
import pulumi_unifi as unifi

from kluster import conventions
from kluster.components.gateway import url_host
from kluster.components.gateway.unifi import ZONE_EXTERNAL, controller_provider

NAME = 'kluster-tripwire'
site = conventions.gateway.UNIFI_SITE
provider = controller_provider(
    f'{NAME}-unifi', api_url=f'https://{url_host(pulumi.Config().require("gatewayHost"))}', site=site
)
opts = pulumi.ResourceOptions(provider=provider)
external = unifi.get_firewall_zone_output(
    name=ZONE_EXTERNAL, site=site, opts=pulumi.InvokeOptions(provider=provider)
).id
zone = unifi.FirewallZone(f'{NAME}-zone', name=NAME, site=site, opts=opts)
listed, unlisted = (
    unifi.FirewallZonePolicy(
        f'{NAME}-{name}', name=f'{NAME} {name}', description=NAME, action='BLOCK', ip_version='IPV4',
        protocol='all', source=unifi.FirewallZonePolicySourceArgs(zone_id=zone.id),
        destination=unifi.FirewallZonePolicyDestinationArgs(zone_id=external, ips=['192.0.2.200']),
        enabled=True, opts=opts,
    )
    for name in ('listed', 'unlisted')
)
unifi.FirewallZonePolicyOrder(
    f'{NAME}-order', source_zone_id=zone.id, destination_zone_id=external,
    before_predefined_ids=[listed.id], site=site,
    opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[unlisted])),
)
EOF
probe stack ls --all       # an empty table: the backend in hand is the probe's own
probe stack init probe
probe config set gatewayHost "$ADDR"
mise x uv -- uv run ci-stack physical config get unifiApiKey | probe config set --secret unifiApiKey
probe up --continue-on-error
probe destroy --remove
rm -rf "$PROBE"
```

While `ZonePolicyOrder` is needed, the order is refused with `Should
include firewall policy in batch update`, and everything else applies.
If it applies, with `kluster-tripwire unlisted` left behind
`kluster-tripwire listed`, the first of the conditions that remove the
order's layer is met (`kluster.providers.unifi_zone_policy_order`).
Whatever `destroy` cannot delete is removed in the console by its
`kluster-tripwire` name before the directory goes.

**The BGP configuration's tripwire** is the regeneration of `sdks/unifi`
on a change of the `filipowm/unifi` pin (framework/ci.md §3). A
regenerated SDK carrying a BGP resource is the cue to try it on the
site's configuration: what removes `kluster.providers.unifi_bgp`, with
the one construction that builds its resource, is that resource
round-tripping the declared text with the stack's key, the session's
password included. The swap takes this resource out of state with
`pulumi state delete` before the apply that declares the bridged one,
since in one apply its delete would remove what the bridged create
wrote (the provider's docstring).

**The PD lease read is a layer of the same kind.**
`kluster.providers.pd_lease`, the one construction in
`components/gateway/prefix.py` that builds its resource, and
`gateway-health`'s reading of the lease (physical/gateway.md §1.6) work
around the controller reporting no held delegated prefix. They come
out once a controller field carries the held prefix with its length,
reached through a data source of the pinned `filipowm/unifi` or a
controller read of this repository's own: the construction reads that
field instead, the resource leaves state with `pulumi state delete`
(it wrote nothing, so the order carries no hazard), and the package
and the lease reading are deleted. Its tripwires:

-   the parser's refusals, at every `physical` preview and update;
-   `gateway-health`'s daily reading of the lease's line for each
    declared bridge;
-   the suite's copy of the lease, `tests/data/pd.leases`, verbatim but
    for the prefix, which the parser is held to;
-   the step in physical/gateway.md §3's "The device's base moved"
    that re-reads the lease's shape and looks again for the controller
    field.

The regeneration of `sdks/unifi` above is where a data source for the
held prefix would first show.

Security verifications (from the 2026-08-23 audit,
cluster/security-audit.md): a pod's request to `169.254.169.254` is
denied by the baseline policy; the UDM rejects an out-of-policy BGP
advertisement from the worker (bogus-prefix test, cluster-infra.md
§2); a prefix-scoped B2 key cannot list/delete a foreign prefix
(storage.md §4), by the prefix-isolation item below; in the first
wave rather than the gate, since an empty cluster runs no
authentication service, the ExternalAuth filter fails closed with
Authelia down *and* the standing auth canary alerts (cluster-infra.md §2);
the Talos ingress firewall drops an undeclared port on a node
primary IP, **and** a declared raw TCP/UDP LoadBalancer service port
serves with no firewall entry (the BPF-precedence check — failure
flips the recorded raw-port fallback, §2); the kubelet
answers the cluster and nothing else — once `k8s-base` is up,
`mise x -- kubectl top nodes` lists every node, while 10250 at a node's public
address gets no answer from outside the VCN; and no `NodePort` is allocated — once `k8s-base` is up,
`mise x -- kubectl get svc -A -o jsonpath='{..nodePort}'` prints nothing
(cluster-infra.md §2).

**The prefix-isolation item** reads what B2 does with a key's prefix
and capabilities. What the program declares for each key, a prefix,
one bucket alone and no `deleteFiles`, is held by the suite
(`tests/test_backup_bucket.py`). Whether B2 then refuses the key
beyond that is read here. The item reads the monitoring namespace's
key, `vm-monitoring`. Every key is minted by the one construction in
`components.backup`, so one key's reading stands for the rest. A
writer key holds no `deleteFiles`, so the deletion it can make is a
hide (storage.md §4). B2 answers `404 not_found` to a hide of a name it
does not hold, and does not document whether it reads the name or the
key's prefix first. So the hide is aimed at a file that exists: the
oldest etcd snapshot, which the `etcd-reader` scope's key lists. Name
order is time order, and a listing leaves out hidden files, so that
snapshot is the next the bucket hides. The item also reads the
snapshots' uploader key, `etcd`, which is `writeFiles` alone: it is
refused the listing the reader makes. The item therefore runs once a
snapshot has been uploaded, which is once the sitting of
credentials.md §4.1 stage 11 has sealed the snapshots' writer key. Every
call is version 4 of the native API, the one version on which B2
authorizes a key restricted through `bucketIds`, as each of these
is. From the root of the checkout that holds `.credentials/`:

```sh
auth() {   # one scope's key, out of this stack's state, authorized with B2
    mise x uv -- uv run ci-stack physical stack output backup_keys --show-secrets --json \
        | mise x -- jq -r --arg s "$1" '.[$s] | "user = \"\(.id):\(.secret)\""' \
        | curl --noproxy '*' --connect-timeout 10 --max-time 30 -sS --config - \
            https://api.backblazeb2.com/b2api/v4/b2_authorize_account
}
call() {   # a call under an authorization: B2's answer, then the HTTP status on a line of its own
    mise x -- jq -r '"header = \"Authorization: \(.authorizationToken)\""' <<<"$1" \
        | curl --noproxy '*' --connect-timeout 10 --max-time 30 -sS --config - -w '\n%{http_code}' \
            -d "$3" "$(mise x -- jq -r .apiInfo.storageApi.apiUrl <<<"$1")/b2api/v4/$2"
}
as_key() {   # a call as one key: the key's scope, the call, the HTTP status and B2's code
    local out
    out=$(call "$2" "$3" "$4")
    echo "$1 $3 ${out##*$'\n'} $(mise x -- jq -r '.code // "ok"' <<<"${out%$'\n'*}")"
}
READER=$(auth etcd-reader) ETCD=$(auth etcd) VM=$(auth vm-monitoring)
B=$(mise x -- jq -r '.apiInfo.storageApi.allowed.buckets[0].id' <<<"$VM")
out=$(call "$READER" b2_list_file_names "{\"bucketId\":\"$B\",\"prefix\":\"etcd/\",\"maxFileCount\":1}")
OBJ=$(mise x -- jq -r '.files[0].fileName // empty' <<<"${out%$'\n'*}")
echo "object ${OBJ:-none}"
as_key vm-monitoring "$VM" b2_list_file_names "{\"bucketId\":\"$B\",\"prefix\":\"vm/monitoring/\",\"maxFileCount\":1}"
as_key vm-monitoring "$VM" b2_list_file_names "{\"bucketId\":\"$B\",\"prefix\":\"vm/\",\"maxFileCount\":1}"
as_key vm-monitoring "$VM" b2_list_file_names "{\"bucketId\":\"$B\",\"prefix\":\"etcd/\",\"maxFileCount\":1}"
[ -n "$OBJ" ] && as_key vm-monitoring "$VM" b2_hide_file "{\"bucketId\":\"$B\",\"fileName\":\"$OBJ\"}"
as_key etcd "$ETCD" b2_list_file_names "{\"bucketId\":\"$B\",\"prefix\":\"etcd/\",\"maxFileCount\":1}"
unset READER ETCD VM
```

It passes when it prints `object etcd/kluster-<stamp>.snap.age`, then
`vm-monitoring b2_list_file_names 200 ok`, then
`vm-monitoring b2_list_file_names 401 unauthorized` twice, then
`vm-monitoring b2_hide_file 401 unauthorized`, then
`etcd b2_list_file_names 401 unauthorized`. The monitoring key lists
its own prefix, and is refused three things: its family's parent
`vm/`, which a key minted one level too short would list, the
snapshots' prefix, and the hide of a snapshot. The uploader key is
refused a listing of its own prefix, which a key minted with more than
`writeFiles` would make. The first two lines are the controls: the
reader lists the prefix the uploader is then refused, and the
monitoring key lists its own. `object none` means the `etcd-reader`
key listed no snapshot, and the hide is then not tried. A failed
authorization or a wrong bucket prints `000`, or a code other than
`ok`, on the second line. B2 answers a token it does not accept with
`bad_auth_token`, so a probe that failed cannot read as
`unauthorized`. A hide that goes through fails the item, and the
snapshot it hid ages out on the bucket's floor like any hidden version.
Each key reaches curl through its standard input, and each token stays
in the shell, so the transcript holds neither.
