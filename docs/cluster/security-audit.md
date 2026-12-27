# Security Audit — Next-Generation Cluster Design

An independent security review of the design set (architecture, nodes,
storage, migration, the four declarative-layer docs, framework/CI),
from an attacker's perspective: what a compromised pod, a compromised
worker VM, a leaked credential, or a malicious pull request can reach,
and where the design's own stated guarantees (chiefly Tier-0 "backups
are the HA mechanism") depend on a control that was not yet written
down.

> **Status**: audited 2026-08-23 against the design set as of that
> date. Every accepted finding below is *designed into* the document
> that owns the mechanism (linked per finding); this file is the
> register and rationale, not a second source of truth. Findings are
> the review's own — the underlying architecture decisions
> (cloud-side CP, two-pool LB, backups-as-HA, standing-rent
> discipline) were reviewed and left intact.

## How to read this

Each finding: the attack, why it matters *here* (not in the abstract),
the fix, and where the fix now lives. A finding's grade is read against
the installation's threat model, [threat-model.md](../threat-model.md):
the actor that reaches it, and whether its fix passes the model's test
(threat-model.md §4). The cluster's controls and residuals under that
model are architecture.md §4.1. The audit's premises were a single
$0-trust cloud tenancy holding etcd, a home network the cluster is wired
into at L3, and a design that treats off-site backups as the last line.
The model does not carry the first as a scope line, since it accepts a
platform's compromise (threat-model.md §2.6); the controls built on it,
etcd encrypted at rest among them, stay.

---

## High severity

### H1 — Pod → OCI metadata → full machine config

**Attack.** Machine config is delivered as `user_data` via the OCI
instance metadata service (physical.md §1); it contains the cluster
PKI and the etcd secretbox key. `169.254.169.254` is reachable from
every pod by default, and OCI's IMDSv2 protection is a *static*
`Authorization` header (no AWS-style hop-limit / session token), so a
pod adding the header reads `user_data` anyway. Any compromised
public-facing pod (hath, qbittorrent Web UI) escalates to cluster
admin with one request.

**Fix.** The k8s-base cluster-wide baseline network policy denies pod
egress to `169.254.0.0/16` — this, not IMDSv2, is the real control;
legacy IMDS (v1) is disabled on the instances as defense in depth.
Verified at bootstrap (pod curl to the endpoint must be denied).
*Amended 2026-10-02* (rfc-007 §4.5): the deny excepts
`169.254.116.108/32`, the address in the same range where Talos' host
DNS answers pods and the cluster DNS forwards to, so pods resolve names
with the baseline on; the metadata service's `169.254.169.254` stays
denied. A deny rule alone would switch every pod to default-deny
egress, so the policy turns default-deny off in both directions. The
bootstrap check covers both halves: the cluster DNS resolves with the
baseline on, and the metadata request is refused (physical.md §6).

**Residual.** The baseline selects Cilium's pod endpoints, and a pod on
the host network is the host's endpoint rather than one of them. So
host-network pods — Cilium's own, and the monitoring stack's node
exporter — are outside it and still reach `169.254.169.254`. They live
only in namespaces that are exempt or `privileged`, while H1's attack
is an application pod, which the baseline covers; the bootstrap check
exercises a pod off the host network.

**Lives in.** cluster-infra.md §2 (policy), physical.md §1 (IMDS
disable) + §6 (verification), architecture.md §4.1.

### H2 — Unauthenticated BGP: worker VM can hijack LAN routing

**Attack.** The UDM↔worker BGP session (architecture.md §3.4,
cluster-infra.md §2) had no session authentication and no import
filter. The worker VM runs the entire homelab workload set and is the
design's most exposed node; if compromised — or if anything else on
the cluster VLAN claims its static IP while it is down — it can
advertise arbitrary prefixes to the UDM (the AdGuard DNS IPs as /32s,
a more-specific of the main LAN) and MITM the whole home network.

**Fix.** MD5 session password on both ends, plus an inbound
prefix-list on the UDM accepting only `192.168.71.0/24 le 32` and the
ULA /64 `le 128`, with a `maximum-prefix` cap. Verified at bootstrap by
advertising a bogus prefix and confirming rejection.

**Lives in.** cluster-infra.md §2 (BGP), physical.md §6 (verification),
architecture.md §4.1.

### H3 — CI credential blast radius + PR-code execution

**Attack.** CI holds the union of all secrets (OCI, Cloudflare, B2
management, UDM root SSH, overlay identities, passphrase, kube/talos
configs), and a PR `preview` job **executes the PR branch's Python with provider
credentials** — a malicious PR or a poisoned dependency in `uv.lock`
exfiltrates everything at preview time. `noop-automerge` amplifies it
by merging "zero-diff" dependency bumps unreviewed, after which the
`up` job runs them with full credentials.

**Fix.** Per-stack GitHub Environments (dns sees only Cloudflare; apps
never holds the UDM key / OCI admin creds; physical credentials are
main-only, split across two environments — ungated `physical-plan` for
the zero-diff plan job, reviewer-gated `physical` for applies (ci.md
§3, amended 2026-08-24) — the one approval door kept, because a layer
that can root the gateway is not the frictionless-apps layer). PRs get
no physical preview at all. Previews run only for same-repo branches
(`pull_request`, never `pull_request_target`; fork PRs get no
secrets). noop-automerge merges unattended only a pull request that
changes nothing but paths on its allow-list: `uv.lock`, and a renovate
bump of `Pulumi.yaml`'s `packages:` block, which is the bridged-SDK
generator's recipe rather than stack configuration and no stack
program's input, with the `sdks/` that bump regenerates. That entry
tests the author as well as the
path — it asks for `renovate[bot]` and for a document that is equal at
base and head once `packages` is removed. Every other path waits for a
human, and the paths no previewed stack reads above all — the escrow
recipients, the appliance's key files, the composite actions,
`mise.toml`, documentation — because such a path previews empty however
it changed, so no preview can hold it. ci.md §3 is where the rule is
stated. A candidate merges only behind a zero-diff preview on every
stack a pull request previews (`dns`, `k8s-base`, `apps`); `physical`
is proven only after the merge, in `plan-physical` (Residual below).
A fork's pull request is refused by name. Secret scanning + push
protection on. **Residual, accepted 2026-08-24**:
merged main code — noop-automerged dependency bumps included —
executes with physical credentials in the ungated plan job; the gate
guards *apply*, not execution. Chosen over a gated weekly drift
preview for zero-click renovate cadence; a bump that actually changes
physical rendering still surfaces as a plan diff and stalls at the
gate.

**Lives in.** ci.md §2 (overlay member confinement), §3 (partitioning + preview
boundary).

### H4 — Backups are deletable (no anti-ransomware / anti-fat-finger)

**Attack.** storage.md §5 makes backups the sole persistence guarantee,
but restic/barman need list+delete on their repos to prune. A single
shared B2 key (or a compromised CI job) can therefore erase every
backup — after which Tier-0 "declarative rebuild + backups" has no
second half.

**Fix.** Bucket keeps prior file versions ≥30 days (hide-then-delete
lifecycle) so deletes are recoverable; per-consumer prefix-scoped keys
**without `deleteFiles`** (an app reaches only its own
`volsync/<ns>/…`, and its prune's deletes degrade to lifecycle-purged
hides — retention semantics survive, destruction doesn't); no
delete-capable key in any automation, the master credential offline
only, account 2FA on. That a scoped key cannot list or delete a
foreign prefix is checked at bootstrap (physical.md §6).

**Residual: a repository's password is in clear outside state.** Each
repository Secret is a SealedSecret whose template carries the
repository's password beside the sealed writer key (workloads.md §3),
and a SealedSecret is an object of its own kind, which etcd's encryption
at rest does not cover. So the password is in clear in that object, and
in every etcd snapshot the bucket keeps. The actor is whoever reads the
snapshots: the holder of the `etcd/` scope's key, or the platform
(threat-model.md §2.6). The first holds no key to any `volsync/<ns>/`
prefix, so it reads no repository to open, and gains nothing it can use
(threat-model.md §4, clause 2). The platform already holds the
repositories, and its compromise is accepted. Accepted.

**Lives in.** storage.md §4 (integrity rules), physical.md §6
(verification), architecture.md §4.1, workloads.md §3 (the repository
Secret).

---

## Medium severity

### M1 — Public Postgres state backend: authentication and OS

**Attack.** ci.md §1 exposes 5432 publicly on an unattended 1 GB
micro whose database holds `machine_secrets` behind one passphrase.
Password authentication on the open internet is a standing
brute-force + Postgres-CVE surface, and the OS was left unspecified.

**Fix.** The client certificate is the authentication: the box's one
listener on the network, the pooler (`PgBouncer`) in front of Postgres, admits a
connection only over TLS with a certificate it verifies against the CA,
as the role the certificate names, and offers no password method at all
(the pooler's `hba.conf`, in
`src/kluster/lib/state_backend/machine/butane.yaml.j2`). Postgres itself
has no network: it serves the pooler on a socket only the two containers
share (state-backend.md §2). So the pre-authentication code the internet
reaches is the pooler's TLS and startup handling, at a pinned image that
moves to its tag's newest build on the first of the month, as Postgres's
does, and to a new release when one is offered (state-backend.md §2)
(*amended 2026-11-17*, kluster-ops#820). Through the pooler, Postgres is reached
only as a role the pooler has authenticated by certificate: a client role, or
`upkeep`, which reads and deletes rows of the state table, can lock the table as
`DELETE` allows, creates nothing, and reaches the transaction entry alone
(state-backend.md §2)
(*amended 2026-11-18*, kluster-ops#784); the superuser's `trust`
line on the server's Unix sockets is reachable from the pooler's container
too, which already holds the server key and acts as both client roles, so it
adds no access to the state (threat-model.md §4, clause 2, accepted)
(*amended 2026-11-16*, kluster-ops#784).
That verification is **mandatory** (not "available hardening") —
*amended 2026-08-24*: the NSG-allowlist half
of the fix was dropped as unimplementable (`api.github.com/meta` lists
thousands of CIDRs against an NSG rule quota in the hundreds, and a
home-/32-only rule would break CI), so client-cert mTLS is
deliberately the only wall (state-backend.md §4); the `pg_dump` is
age-encrypted before upload (it
carries every stack's ciphertext + salt). **OS: an immutable,
auto-updating container OS fully provisioned at create time** (Fedora
CoreOS, Ignition-provisioned, Postgres and its pooler plain units running
`podman run` — state-backend.md §§1, 2; the box is a
zero-maintenance appliance, re-provisioned from config, carrying no
state pg_dump+refresh can't rebuild). **OCI Container Instances were
evaluated and rejected**: no persistent storage (15 GB ephemeral only)
and they bill from the same tenancy A1 pool the cluster nodes already
budget, whereas the E2.1.Micro is separately Always Free.

**Lives in.** ci.md §1.

### M2 — `lan` pool wide open to the IoT VLAN

**Attack.** architecture.md §3.4's own measurement: all VLANs share the
LAN zone, LAN→LAN is an unconditional ACCEPT, and pool traffic falls
through the equally-ACCEPT LAN→WAN chain. So every IoT device (cameras,
no-name plugs — the LAN's most-compromised class) can reach the admin
UIs behind `lan-gw` (immich, qbittorrent, grafana).

**Fix.** Ship IoT-VLAN → `192.168.71.0/24` (+ ULA /64) **default drop
with one enumerated allow** (the `media-gw` VIP:443) with the cluster
rather than waiting for a future zone tightening. *Amended
2026-08-24*: the original "recorded cross-VLAN dependencies all
originate cluster→IoT" claim was wrong — smart TVs/streamers →
jellyfin is IoT-originated; the `media-gw` carve-out serves it without
reopening the pool (physical/gateway.md §4.2). *Amended 2026-11-12*
(rfc-008 §4.1): Home Assistant, a resident of the VLAN, reaches the
whole pool ahead of the drop, from its own address alone, a literal in
each family, because its integrations are how the home
automates what the cluster's applications do; every other IoT address
still meets the drop.

**Lives in.** architecture.md §3.4, declared via the unifi provider
(physical.md §4); full firewall target state in
physical/gateway.md §4.

### M3 — No node-local firewall on the public nodes

**Attack.** The cloud nodes' primary IPs are public VIPs; the host
netstack runs kubelet, apid and KubeSpan. OCI security rules are "derived,
not enumerated" (physical.md §1) — a mis-derived service rule silently
widens exposure with no second layer. *Amended 2026-09-28*: by decision
(Aetf/kluster-ops#397) the subnet's security list narrows no port and
the node-local firewall is the only layer on ports (physical.md §1–2), so
there are no derived OCI rules to get wrong. The attack is now a machine
configuration that ships without its default-deny document or with an
opening wider than the design — the kubelet, etcd and `trustd` would face
the internet with nothing beneath — or a frontend Cilium's datapath
answers on a node's own address that nobody meant to publish, which the
firewall never sees. A `NodePort` is that frontend by default: Kubernetes
allocates one to every LoadBalancer Service, and a `lan`-pool raw TCP/UDP
Service, whose traffic policy is `Cluster`, would answer it at a cloud
node's public address. The residual this leaves is an ICMPv6 flood of the
types the list admits from the internet. Talos's default-deny chain
admits ICMPv6 through one allowance of 5 packets a second shared by
every source, which neighbor discovery also needs, so a flood above
5 packets a second at a cloud node's public IPv6 address cuts that
node's IPv6, its route to OCI's virtual router included. IPv4 is
unaffected, since ARP never reaches the firewall. *Amended 2026-10-24*
(Aetf/kluster-ops#485, rfc-005 §9.2): the subnet's list narrows ICMPv6,
the one place where it does what the node cannot. From the internet it
admits IPv6 TCP and UDP, and of ICMPv6 the four error messages (types
1–4: path MTU discovery among them, which a stateless list must admit)
and echo request and reply (128 and 129); every ICMPv6 type, neighbor
discovery's included, it admits only from link-local sources, which no
sender off the node's link has, and from the subnet's own IPv6 block,
which the subnet's instances send from: a node resolving another node's
global address solicits from its own global address, and OCI does not
document whether it carries neighbor discovery between instances through
the list. Nothing OCI documents stops a sender on the internet from
forging a source in that block, since the source/destination check asks
only whether the VNIC is a packet's source or destination, so the rule
admits such a packet as well. Echo stays open to anywhere so that ping
answers, since the operator's home address is dynamic and no narrower
source would hold it. The residual is therefore narrowed rather than
closed: a flood of echo or of the error types from anywhere, or of any
type from a source forged into the subnet's block, still spends the
allowance. It is accepted under threat-model.md §4: the actor is anyone
on the internet (threat-model.md §2.8), and the forged-source path gives
that actor nothing an unforged echo flood does not already give it.
`tests/test_cloud_network.py` holds the list to that shape.

**Fix.** A Talos `NetworkRuleConfig` ingress firewall (default-deny,
platform ports enumerated) in machine config, plus explicit
kube-apiserver `anonymous-auth=false` and audit logging on the public
6443. Zero runtime cost; pure machine config. *Amended 2026-08-24*:
the enumeration covers **host-netns-terminated ports only** — Service
VIP traffic is answered by the BPF datapath ahead of nftables
(verified at bootstrap), so per-service ports never enter machine
config and the co-location principle survives (physical.md §2).
*Amended 2026-09-28*: each opening states its protocol and its sources —
KubeSpan on UDP, the kubelet from the cluster's own ranges alone, the
DHCPv6 client from the link alone, etcd and `trustd` with no opening
because their peers arrive over KubeSpan. The 2026-08-24 amendment holds
for raw TCP/UDP Services only: a Gateway listener's packets go up the
host stack to the node's Envoy and cross the firewall. *Amended
2026-10-01* (rfc-007 §4.3): machine config therefore opens to anywhere
each of the Gateways' ports, derived from `conventions.GATEWAY_PORTS`
rather than listed, and opens the metrics ports
a pod scrapes on its own node's host network to the kubelet's sources and
nothing wider (physical.md §2). `tests/test_talos_config.py`
holds every node shape to the default-deny document, and holds the
openings whose sources reach beyond the cluster's ranges, the link and
the worker's BGP peer to exactly the management ports over TCP, the
Gateways' ports over TCP, and KubeSpan over
UDP, each from both families. What the datapath answers is bounded by a
rule of its own:
**no Service allocates a `NodePort`** (cluster-infra.md §2, workloads.md
§1), checked at bootstrap (physical.md §6).

**Lives in.** physical.md §1, §2, §6 (verification), architecture.md
§4.1, cluster-infra.md §2; the list's ICMPv6 rules in
`src/kluster/components/cloud/__init__.py`.

### M4 — hath (closed-source binary) co-located with etcd

**Attack.** hath moved from a dedicated worker (legacy) onto the
combined CP+ingress nodes — a closed-source Java client serving public
traffic and taking H@H network commands, one kernel away from etcd. The
threat model discussed "node compromised" but not "which workload most
likely causes it".

**Fix.** Not an architecture reversal (combined roles are the cost
basis) but defense in depth: restricted-PSS default for app namespaces,
strict limits, per-app NetworkPolicy, and the co-location stated as an
accepted residual risk.

**Lives in.** workloads.md §1 (PSS), architecture.md §4.1 (residual
risk).

### M5 — Legacy sealing key never rotated

**Attack.** migration.md restores the legacy sealed-secrets key to
reuse old ciphertext — correct for continuity, but that key exists in
years of backups. sealed-secrets' automatic rotation only affects *new*
seals; the old key decrypts future secrets forever, so any old backup
copy becomes a skeleton key.

**Fix.** Wave F re-seals everything against a fresh key and deletes the
legacy key; "legacy sealing key retired" is a decommission success
criterion.

**Lives in.** migration.md §0.5, §4 (Wave F).

### M6 — AdGuard credential in the `dns` CI environment is LAN-wide DNS control

**Attack.** AdGuard Home has no scoped API, so the credential the
resolvers' configuration is written with (dns.md §3; `adguardUsername`
/ `adguardPassword` on the `dns` stack) is the admin account of both
instances. That pair is the home network's resolver, so holding it means
forging any LAN name for every client on it — hosts with no relation to
the cluster — retargeting the upstreams behind them, and reading the
query log. The Environment's other stack credentials are the
zone-scoped Cloudflare token and the `ci-dns` ZeroTier identity, neither
of which writes anything on the home network: the AdGuard login is the
deepest of the three rather than an addition to a stronger one, and it
sits beside the token that edits the installation's public names, so one
Environment holds both halves of the installation's naming. That
Environment is also pull-request-reachable, unlike the main-only physical
pair — `preview (dns)` and `prove (dns)` execute a same-repo branch's
Python with it, and noop-automerge's path classifier routes a dependency
bump into `prove`.

**Fix.** None at the credential: an admin login is the whole of what the
appliance offers, and the rule list it writes is what makes LAN clients
resolve split-horizon apps to their `lan` VIPs at all. The containment
is positional. The API the login opens is reachable from every overlay
member the flow rules admit to it — the `dns` stack's CI identity,
confined to the AdGuard APIs alone (L5), and every `personal` and
`infra` member, whose reach is the LAN's through the rules' final
`accept` (physical/gateway.md §2.3), the legacy cluster's
self-authorized CI members among them until kluster-code retires
(threat-model.md §2.9) — and from inside the home: the LAN reaches its
own resolvers, and a pod the kubeconfig places on the cluster's worker,
outside the application base's egress block (declarative/workloads.md,
"Network policy"), reaches them through the cluster zone's allow toward
Internal (physical/gateway.md §4.2 rule 3). A same-repo branch's run
holds both the identity and the kubeconfig, so the line that keeps the
login from an outsider is that previews run for same-repo branches only,
never a fork's; why the identity stays in this Environment is ci.md §2.
Accepted residual. **What it does is detected where it touches a
declared setting**: the stack declares every key the API sets but
those declarative/dns.md §3 leaves undeclared — the whole rule list,
the upstreams, the lists, the clients and the rest — and a refresh reads
each back whole, so a forged rule, a retargeted upstream or an added
client is drift in the weekly drift run's comparison. What stays outside
it is what the stack does not declare (declarative/dns.md §3) — TLS,
DHCP and the UI's presentation among it — and what leaves no setting
behind: reading the query log, clearing it or the statistics, and the
account itself, which no endpoint lists.

**Lives in.** ci.md §3 (which Environment holds it), §2 (the residual on
record), declarative/dns.md §3 (the writer), credentials.md §3 (the
register row).

### M7 — `TopoLVM`'s privileged pod on every node with a thin pool

**Attack.** `TopoLVM`'s pod on each such node is privileged, shares the
host's PID namespace and mounts the host's `/dev`: it runs the node's
own LVM in the node's namespaces and mounts volumes for the kubelet. So
code that runs in it is root on that node, which on a control plane is
etcd, and no pod-level control binds it, the metadata deny of H1 among
them, since it can enter the node's own network. Its image is one this
repository builds, so a bad build would reach every node through one
merge. And its account may update any `Node` object, where the driver
publishes a node's capacity: from one node it could cordon or relabel
the others. The driver's controller is not privileged, and its account
may delete any claim.

**Fix.** None at the pod: making and mounting logical volumes is the
node's own work, and the accounts' grants are upstream's chart's, which
narrows neither, to the pod's own node or to the driver's own claims.
What keeps an actor out of it is around it. It takes no input from the
network but the health probes and its metrics port, and it reads no
Secret. Its namespace holds nothing else. Its image is upstream's of one
release by digest with one binary rebuilt from that release's source,
and the cluster runs it by digest, so a build reaches a node only
through a merged pull request that moves the pin. Whoever can merge that already holds the cluster
([threat-model.md](../threat-model.md) §3), so the finding is accepted:
it fails the second clause of the test in
[threat-model.md](../threat-model.md) §4.

**Lives in.** `components.topolvm` (the namespace's level, with its
reason), storage.md §3.4.

---

## Low severity / best practice

### L1 — ExternalAuth is a single point for all gated apps

Every gated app (qbittorrent Web UI included — its "run external
program" setting turns a fail-open into public RCE) rides one Cilium
ExternalAuth filter with a known fail-open history (cilium#47178). The
fix is to **harden and monitor the mechanism, not to add per-app
fallback auth** (N app configs defending one mechanism is the wrong
layer): bootstrap fail-closed verification *plus* a standing auth
canary — a synthetic unauthenticated probe with a vmalert rule firing
on anything but 401/302 — so a Cilium upgrade regressing to fail-open
alerts instead of silently exposing every gated app, and Cilium bumps
merge only with the canary green. *Lives in* cluster-infra.md §2.

### L2 — CT logs leak the internal service census

Per-name DNS-01 issuance publishes every rewrite-only LAN service into
Certificate Transparency, undoing the NXDOMAIN hiding. Fix: per-zone
**wildcard** certificates. *Lives in* dns.md §4.
*Amended 2026-12-10* (dns.md §4 item 2): a raw port that serves its own
TLS is issued per name, since no Gateway terminates its TLS and the
zone's wildcard key stays with the Gateways. So its names are in the
logs, a home-only one included. Accepted under threat-model.md §4: the
actor is anyone on the internet (threat-model.md §2.8), and what it
learns is a name with no public record and no address.

### L3 — CAA + DNSSEC

With all DNS in Pulumi and issuance entirely DNS-01, every zone the
`dns` stack holds has DNSSEC enabled and carries the CAA records its
issuer set calls for (`components/dns/zone.py`) — cheap misissuance
defense. The set is per zone, decided by who issues for it
(`ZONE_ISSUERS` in `components/dns/base.py`): a zone the cluster alone
serves pins Let's Encrypt, a zone holding a Cloudflare-proxied name
authorizes the edge's issuer set as well, and a zone something outside
this installation serves gets no pin invented for it. *Lives in*
dns.md §1.1; the Certificate Transparency read that checks the pins
against what was actually issued is dns.md §1.2.

### L4 — device-files SSH host-key pinning

The provider does root-level writes to the UDM over ZeroTier; an
accept-new first contact would let any overlay member MITM into gateway
root. The host key is pinned, as a constant in `conventions` rather
than a configuration secret: a public key is not one, and a pin a
preview shows is a pin a reviewer can check. *Lives in* physical.md §4.

### L4.1 — first contact is never trust-on-first-use

L4 above is one instance of a rule, and the rule is what the next SSH
channel should inherit rather than decide again: **any SSH session this
repository's code opens to a machine this repository provisions
verifies the host key against a value obtained over a channel the
session itself is not, and refuses anything else. No such session
accepts a key it is seeing for the first time, and none of them writes
the operator's `known_hosts`.** What differs between channels is where
that value travels, and that follows from what the machine is. A pet's
key identity is a fact of the repository and rides in `conventions`,
where a preview shows it and a reviewer checks it (L4). Cattle's is a
fact about an instance, so it rides in that instance's launch metadata,
read back over the provider's signed API — which is what the
state-backend appliance does, minting the key in the same render that
writes the Ignition delivering it. *Lives in* physical/state-backend.md
§1.

### L5 — Confine each CI ZeroTier identity by its node address

A leaked CI join credential otherwise joins the home network with
unpoliced forwarding (`zt*` rides the UDM's default ACCEPT). ZeroTier
Central flow rules limit each CI identity to its own stack's targets:
`ci-physical` to UDM SSH, the UDM's UniFi Network API and libvirt SSH,
`ci-dns` to the AdGuard APIs. The rules name each identity by its node
address, not its role tag: a tag is a credential the member itself
presents, so a holder of a leaked identity could withhold it and pass
every tag-keyed drop. *Lives in* architecture.md §5.3, ci.md §2,
physical/gateway.md §2.3.

### L6 — libvirt SSH identity is root-equivalent

physical/homelab-host.md §4's "libvirt group, no root" is effectively root — domain
XML can map any host device/disk. Not a design change; the identity is
guarded at the UDM-key tier, stated so it isn't treated as an
unprivileged account. *Lives in* physical/homelab-host.md §4.

### L7 — Home Assistant's name needs HA's trusted proxies

The X-Forwarded-For source is the worker's own address,
`conventions.HOMELAB_NODE_IPV4`, which the device relay's connection to
Home Assistant is masqueraded to, so HA's trusted proxies hold the
worker's address and Cloudflare's published ranges, beside the overlay,
`10.144.0.0/16`, over which the legacy front reaches HA, an entry that
goes with Wave B's retirement. They are
held in HA's stored HTTP configuration, since HA 2026.8 and later ignore
an `http:` block in its YAML. Without
the worker's address, HA answers 400 to every request through the name,
each carrying the header from a peer it does not trust; without
Cloudflare's ranges, it takes the Cloudflare edge as the client of
every request through the proxy, so its login rate-limiting and ip_ban
act on Cloudflare's addresses — the same failure class as the
historical UniFi login lockout. *Lives in* workloads.md §4.

### L8 — Seed ISO / machine-secret files on the homelab host

The libvirt nocloud seed carries the worker's machine secrets, and so
does the disk, whose STATE holds the machine configuration. Each volume
is declared `0600`, where the provider would create it `0644`, so it is
readable by root and by `libvirt-qemu`, the account every domain's QEMU
runs as, once libvirt has handed the image to it at a domain start (the
disk while the worker runs, the read-only seed from its first start on),
and by no other account. The directory above them keeps the search bit
QEMU needs. On the machine running the program the seed image is a
`0600` working file inside the `0700` `.credentials/`.
Excluded from every host snapshot/backup scope (same subvolume
discipline as the VM image). *Lives in* declarative/physical.md §3.

### L9 — KubeSpan discovery is an external dependency

Peer discovery uses the public Sidero discovery service (affiliate data
end-to-end encrypted; it sees endpoints/metadata only). Recorded as a
known external availability dependency; self-hosting fails the
standing-rent test. *Lives in* architecture.md §2.1.

### L10 — Repo history hygiene before going public

**Closed 2026-08-25**: history scrubbed, repository public.

Free arm64 CI runners and the whole CI security model (framework/
github.md §2) require a public repository, and the history carried
kluster-code-era stack ciphertext — every secret-bearing blob was a
version of `Pulumi.dev.yaml`: three blobs across three commits (the
initial commit, the salt rotation, the AWS setup), carrying the
encryption salt and seven `secure:` ciphertexts. A scan of all
historical blobs for private keys, cloud access keys and provider
tokens found nothing else. The file was a stale kluster-code copy due
to be regenerated from scratch regardless, so the fix was a removal
rather than a rewrite:

```
git filter-repo --invert-paths --path Pulumi.dev.yaml
```

**Amended 2026-08-25**: this must not be read as "an encryption salt
may never be public". `Pulumi.<stack>.yaml` files, salt and `secure:`
ciphertexts included, are committed to this public repository on
purpose — CI reads them, and the passphrase they are derived against is
32 bytes of randomness whose only recoverable copy is an escrow
ciphertext opened by the offline kit (credentials.md §2.2), which no
offline attack on a KDF salt reaches. What made the scrubbed
blobs a finding was whose secrets they were: the legacy cluster's, under
a passphrase this register does not cover — no escrow label names it,
so nothing in the model above protects or rotates it — and live until
Wave F.

Post-conditions, verified on the rewritten history: no blob matches the
ciphertext or salt markers, every other path keeps its exact blob hash,
and the commit count is unchanged. Because the rewrite changed every
commit id, a clone predating it is not fast-forwardable — re-clone
rather than pull. *Lives in* ci.md §4.

---

## Not changed (reviewed, left as designed)

-   **Cloud-side control plane / single $0-trust tenancy** — the
    residual risks (etcd in an untrusted tenancy, tenancy-loss) are
    carried consciously, with the mitigations designed for them (etcd
    encryption at rest, hourly snapshots off-provider, the cold-standby
    drill). Of those, the encryption is in the control plane's machine
    configuration; the snapshots are an in-cluster CronJob
    (storage.md §5), which `k8s-base` declares, its writer key sealed
    by credentials.md §4.1 stage 11; and the drill is
    unwritten (nodes.md §5 Tier 0). H1/H4 harden the *mechanism*, not
    the placement decision.
-   **Combined CP+ingress+worker nodes** — the cost basis of the
    three-node pool; M4 contains the workload risk rather than
    unbundling the roles.
-   **KubeSpan-only: the cluster needs no port open at the home** — the
    reduced attack surface is a security *win*. What the home does open,
    and to whom, is threat-model.md §2.8.
-   **protect=True discipline, derived-not-enumerated rules,
    standing-rent rule** — these are the traits that made the findings
    above cheap to fix (one policy, one filter, one lifecycle setting);
    left intact and leaned on.
-   **A control plane's boot menu at its console connection** — whoever
    holds an instance's console connection can boot either release the
    node holds (operations.md §2.1), with any kernel arguments:
    `systemd-boot`'s editor is on, since Talos's `loader.conf` sets a
    timeout alone, and the cloud image declares Secure Boot off. Opening
    one takes `manage instance-console-connection` and `read instance`.
    The operator's own sign-in has them, and so does the `physical` key,
    whose grant on its compartment already terminates the instance,
    replaces its boot volume and reads its `user_data`, the machine
    configuration whole (H1). Accepted: it answers to the operator and
    to what holds that key (threat-model.md §2.1, §2.3, §2.5), and fails
    clause 2 of threat-model.md §4.
