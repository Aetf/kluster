# Next-Generation Hybrid Kubernetes Cluster Architecture

Objective: Deploy a high-performance hybrid Kubernetes cluster spanning an
OCI cloud site and a Homelab LAN. Ensure low stack complexity, minimal vendor
lock-in, and declarative management using Pulumi.

> **Status**: This is the canonical architecture document, describing
> the design **as decided 2026-08-22** (control plane in the cloud on 3×
> OCI A1 nodes; two-pool LoadBalancer ingress; UDM automated via a
> device-files provider; home automation deliberately left outside it).
> Superseded approaches and their reasoning live in §6; sizing, provider
> pricing, and HA tiers live in [nodes.md](nodes.md); storage in
> [storage.md](storage.md). The code that declares this layer is the
> `cloud`, `talos`, `homelab`, `gateway`, `overlay` and `backup` areas
> of `src/kluster/components/`, wired into a stack by
> `src/kluster/stacks/physical.py`.

## 1. Architecture Overview

### 1.1 High-Level Design

-   **Cloud site (OCI, Phoenix)**: **three A1.Flex nodes (2 OCPU / 8 GB
    each) forming the HA control plane** — etcd quorum stays within one
    region, so Raft never crosses the WAN — and simultaneously the
    ingress for every internet-facing workload, wherever its pods run;
    the scheduler places pods on them as on any node, and hath stays on
    its cache's node. About $44 a month past the OCI free allowance
    (nodes.md §3.2).
-   **Homelab site**: one large Talos **worker** VM on the physical server
    (libvirt) for every pod a fact or a declaration holds at home
    (declarative/workloads.md §1), and the pods the scheduler places there.
    The home site holds the data gravity; the cloud site holds the
    control plane and the public face. **The cluster's management needs no
    port open at the home** (§5.1). What is open there is an
    application's, HTTPS at the home site's front (§3.3) and
    qbittorrent's peer port (§3.5), and, for a person, the ssh of a host
    the internet reaches by it (§5.3).
-   **OS**: Talos Linux (immutable, API-driven) on every node; the entire
    machine config is Pulumi-rendered.
-   **Transport / Underlay**: Talos KubeSpan (WireGuard mesh) for encrypted
    node-to-node communication across the public internet; the homelab
    worker initiates outbound to the cloud nodes' public endpoints.
-   **CNI & Routing**: Cilium (eBPF-based, kube-proxy replacement).
-   **Ingress (both sides, unified)**: every exposed app is a
    `type: LoadBalancer` Service drawing from a Cilium LB IPAM pool —
    `internet` (the cloud nodes' primary addresses as seen on the wire,
    §3.2; publicly reachable via OCI's 1:1 NAT and fronted by the free
    OCI NLB), `lan` (dedicated dual-stack subnet BGP-announced to the
    UDM SE), or `worker` (the worker's own addresses, where the home
    site's front on the internet is, §3.1). HTTP/S goes through Cilium Gateway API (Envoy)
    gateways that are themselves LoadBalancer Services from these pools
    (§3).
-   **Egress**: default per-node local egress; bulk egress stays on the home
    uplink; the one stable-IP workload, hath, leaves on its own address
    by a mechanism its migration wave chooses (§3.5).

**A component may declare that it keeps working while the uplink is
down.** It then answers a client at home at its home Gateway or VIP
without the uplink, while the worker stays up: its pods run at home, the
components it calls declare the same, and the cluster's DNS answers on
each site. An audience on `lan` declares nothing: while the uplink is
up, a `lan` VIP's connection reaches a backend on any node.

### 1.2 Network Topology

```mermaid
graph TD  
 subgraph "Public Internet"  
 User(Public Users)  
 end  
  
 subgraph "Cloud Site (OCI Phoenix, one VCN)"  
 NLB(OCI Network Load Balancer <br> free; stable public v4+v6 <br> the cluster's front; source-IP preserving)  
 CP1[cp1 CP+ingress <br> 2 OCPU / 8 GB <br> hath + its dedicated VIP]  
 CP2[cp2 CP+ingress <br> 2 OCPU / 8 GB]  
 CP3[cp3 CP+ingress <br> 2 OCPU / 8 GB]  
 NLB --> CP1  
 NLB --> CP2  
 NLB --> CP3  
 end  
  
 subgraph "Homelab Site"  
 DMSE[Ubiquiti UDM SE Router <br> BGP AS 65000]  
   
subgraph "Homelab Physical Server"  
 Homelab_VM[Talos Worker VM <br> cluster VLAN 7: 192.168.70.10]  
 end  
   
 LB_Pool(Cilium lan LB pool <br> v4 192.168.71.0/24 <br> v6 ULA /64)  
 ZT_Net(ZeroTier Personal Devices)  
 end  
  
 %% Routing Flow  
 User -- "A/AAAA → NLB IP" --> NLB  
 User -- "hath: dedicated reserved IP" --> CP1  
 DMSE -- "FRR BGP Peering (v4+v6)" --> Homelab_VM  
 DMSE --- ZT_Net  
   
%% KubeSpan  
 CP1 <== "KubeSpan (WireGuard, outbound from home)" ==> Homelab_VM  
  
%% Logical internal links  
 Homelab_VM -. "next hop for" .-> LB_Pool  
```

### 1.3 IP Stack Architecture: Dual-Stack (IPv4 Primary)

The cluster will operate in Dual-Stack mode, prioritizing IPv4.

-   **Why not IPv6-only?** Many legacy apps hardcode 0.0.0.0, and crucial
    container registries like ghcr.io do not support IPv6.
-   **Talos Configuration Rule**: You must define the IPv4 CIDRs first in the
    `cluster.network` arrays (`podSubnets`, `serviceSubnets`) to establish
    IPv4 as the primary family, preventing subtle ecosystem bugs.
-   **LAN IPv6 uses ULA**: the home GUA prefix is not stable, so the `lan`
    LB pool's v6 addresses come from the site's ULA prefix, in a /64
    numbered after the pool's IPv4 subnet (`kluster.conventions.site`;
    avoid the UDM `::` anycast trap — always `::1`-style host addresses).
    **The ULA address has to answer**, because some clients dial it before
    the IPv4 one: which family comes first is the client's resolver
    library's choice, and the GNU C library orders a ULA ahead of an IPv4
    address on a host that holds a ULA source address, as a pod does. A
    client whose first address meets silence stalls before it tries the
    next, or fails if it never does.

## 2. Core Infrastructure Components

### 2.1 Talos Linux Features ([Docs](https://www.talos.dev/))

-   **KubeSpan**: Native WireGuard mesh. Handles NAT traversal automatically
    because the cloud nodes have public IPs, allowing the Homelab worker to
    initiate all connections outbound — no home-side pinholes. Peer
    discovery depends on the public Sidero discovery service
    (affiliate data is end-to-end encrypted; the service sees
    endpoints/metadata only) — an external availability dependency on
    record; self-hosting it fails the standing-rent test.
-   **KubePrism**: A local HAProxy load balancer running on every node
    (localhost:7445) that balances across all three apiservers. Every node
    and in-cluster component points at this instead of any hardcoded API
    IP; external clients use the NLB endpoint instead (§3.2).

### 2.2 Cilium eBPF CNI ([Docs](https://docs.cilium.io/))

-   **The installation both upstreams document for Talos**: Cilium's
    guide for Talos and Talos' guide for Cilium prescribe the same
    values but for two Gateway API switches that Talos' guide alone
    sets, and each value they share answers a property of Talos —
    Kubernetes IPAM, because Talos assigns every node its pod ranges;
    the agent's capabilities without `SYS_MODULE`, because Talos lets no
    workload load a kernel module; Talos' own control-group mount,
    reused rather than mounted again (rfc-007 §4.1). The installation
    takes Talos' two switches as well, `gatewayAPI.enableAlpn` and
    `gatewayAPI.enableAppProtocol`: an HTTPS listener offers HTTP/2, and
    a backend's Service port names in `appProtocol` what Envoy speaks to
    it (cluster-infra.md §2). What the design adds to it is
    cluster-infra.md §2's.
-   **Kube-Proxy Replacement**: kube-proxy is disabled in Talos. Cilium
    handles all L3/L4 service routing directly in the kernel using eBPF.
-   **Bootstrap Requirement**: Because kube-proxy is disabled, the Cilium
    Helm chart must explicitly point to KubePrism (k8sServiceHost: localhost,
    k8sServicePort: 7445) to reach the API server on startup.
-   **Host routing and masquerading take the host's stack.** BPF
    masquerading would bring BPF host routing, which bypasses
    `netfilter` in the host's namespace — and this design depends on it
    twice: the node firewall is an nftables chain (§4.1), and KubeSpan
    steers traffic into its link by an nftables mark. Both upstreams
    answer BPF masquerading on Talos with the legacy host-routing switch,
    so it stays unset, masquerading is the iptables implementation, and
    host routing goes through the stack. Pod-to-pod traffic is Cilium's
    `vxlan` tunnel, addressed node to node, which KubeSpan carries.

## 3. Ingress, Egress & Load Balancing

### 3.1 One model for both sides: LB IPAM pools

Every externally reachable app — cloud-facing or LAN-facing, HTTP or raw
TCP/UDP — is a `type: LoadBalancer` Service drawing its VIP from a
`CiliumLoadBalancerIPPool`. The sides are symmetric; only how packets
reach the VIP differs:

| Pool | Addresses | How traffic reaches the VIP |
| --- | --- | --- |
| `internet` | The three cloud nodes' primary addresses **as seen on the wire** (§3.2): v4 = the primary **private** IPs (OCI 1:1-NATs each public IPv4 to its VNIC private IP — the interface never carries the public address), v6 = the GUAs (no NAT, on-interface); and the NLB's two public addresses, answered for connections that start in the cluster (§3.2) | OCI routes each public IP to its node; the free NLB fans the stable public front IP out across healthy nodes; no announcement needed |
| `lan` | Dedicated dual-stack subnet, `192.168.71.0/24` + a ULA `/64` — deliberately *not* inside any home network, the nodes' own VLAN 7 (`192.168.70.0/24`) included | BGP-announced to the UDM SE (§3.4) |
| `worker` | The homelab worker's static IPv4 (`192.168.70.10/32`), paired with `worker-v6`, a dynamic `CiliumLoadBalancerIPPool` selecting the same `worker` pool label whose `/128` block `worker-gua-sync` keeps aligned with the worker's preferred EUI-64 GUA over `AF_NETLINK` (cluster-infra.md §2) | Routed to the worker as the node it is: `wan-gw` answers there (§3.3), and the site's forward and pinhole end there, for a port whose inbound traffic must arrive where its outbound leaves (§3.5) |

This works because Cilium's kube-proxy replacement installs BPF service
entries for LoadBalancer frontends on the node regardless of whether any
announcement mechanism is active — LB IPAM (allocation) is decoupled from
BGP/L2 (advertisement). Packets arriving at the cloud node for the VIP are
DNAT'd in-kernel; announcement only exists to make the network route the IP
to a node, which the cloud provider (static routing) and the UDM (BGP)
respectively already do.
([LB IPAM docs](https://docs.cilium.io/en/stable/network/lb-ipam/),
[KPR docs](https://docs.cilium.io/en/stable/network/kubernetes/kubeproxy-free/).)

Mechanics every pool shares:

-   **Pool selection** via a Service label matched by the pool's
    `serviceSelector`. A Service that must be on both sides is simply two
    Services (or one per side attached to the same pods).
-   **IP sharing**: `internet` Services all request the same three
    primary IPs, and the NLB's two addresses beside them
    (`lbipam.cilium.io/ips` + a `sharing-key`, ports disambiguate —
    §3.2); a raw `lan` port shares its Gateway's VIP the same way, under
    that Gateway's own key, so each home Gateway holds one VIP
    and no raw port adds an address. Every side of a share admits every
    namespace, since the Services sharing a front are in their
    applications' namespaces.
-   **Backends may live on any node.** With `externalTrafficPolicy: Cluster`
    the receiving node SNATs and forwards over KubeSpan to a remote backend
    — a public port can front a homelab pod. Cost: the backend
    sees the ingress node's IP, not the client's. DSR is not usable
    across the WG/NAT path — stick with SNAT.
-   **Every Service on the `internet` pool's node addresses takes
    `Cluster`.** LB IPAM shares an address only between Services of one
    traffic policy, and between two `Local` Services only when both
    select the same pods; `internet-gw`'s Service is on those addresses
    and selects nothing, so a `Local` Service beside it would never be
    allocated (rfc-007 §4.4). The same holds at a Gateway's VIP, so a raw
    port there takes `Cluster` too, and so does a raw port at the
    dedicated node's own address, which `internet-gw` holds as well
    (§3.2). `externalTrafficPolicy: Local` (client IP preserved, no extra
    hop) is open only to a Service that holds its addresses alone.

### 3.2 The internet side: NLB in front, primary IPs underneath

Internet ingress is two layers, both free:

1.  **The NLB is the stable public front.** All public A/AAAA records
    point at the free OCI Network Load Balancer's IPs — one public IPv4
    and one public IPv6, independent of every instance, so node rebuilds
    never touch DNS. The NLB is L3/4 pass-through with **source-IP
    preservation** and health checks, and it serves both families: OCI
    listeners are single-family, so each public port (80, 443, syncthing
    22000/tcp+udp, …) has one listener per family, each with a backend
    set of its own family holding the three cloud nodes — by instance on
    IPv4, by GUA on IPv6. The public ports beside the management ones
    are two kinds: the Gateways' own (`conventions.GATEWAY_PORTS`) and each raw
    port of the exposure census whose front is the balancer
    (`conventions.routes.Balancer`), and the `physical` stack declares
    each one's listeners, because `apps` holds no OCI credential (§5.1,
    credentials.md §3): named after the port, every backend set
    preserving the source, and a port served on both transports carried
    by one `TCP_AND_UDP` listener. A raw port at the dedicated VIP has
    none.

    **A health check reads the thing its layer chooses among, and
    nothing behind it.** Whatever picks one of several candidates checks
    that the candidate itself is up and can do its own part of the path,
    its reach to where it hands traffic on included. Whether what stands
    behind a candidate is healthy is read by the layer that chooses
    there. Today's instances: the NLB chooses among the cloud nodes. A
    set whose traffic the node answers itself, a management port's,
    checks that port over TCP; a set whose traffic the node hands on, a
    Gateway port's or a raw port's, asks the node's Gateway one question
    that is answered from the home site, the node check, and fails open,
    because a check that fails on all three nodes at once is no node's
    fault (declarative/physical.md §1). Cilium and Envoy choose among a
    Service's pods, by the readiness probes the pods declare.
2.  **Cilium terminates on the node primary addresses — the on-the-wire
    forms.** OCI 1:1-NATs each public IPv4 to the VNIC's primary
    *private* IP (the interface never carries the public address), so
    packets arrive with dst = the private IP; the v6 GUAs are
    on-interface, no NAT. The `internet` pool therefore contains the
    three **primary private IPv4s + the GUAs** — a pool holding a
    node's public v4 literal would never match arriving traffic. Every
    internet Service requests *all three* via the `lbipam.cilium.io/ips`
    annotation (plus a `sharing-key`, ports disambiguate). The NLB DNATs
    the front IP to a healthy backend node's address of the same family
    — the primary private IP for the IPv4 front, the GUA for the IPv6
    one — where the KPR datapath matches the
    frontend and forwards to a pod under `Cluster`, the policy every
    Service on these addresses takes (§3.1): a raw TCP/UDP Service's
    backend sees the receiving node's address, while a Gateway's Envoy,
    which takes the traffic on the node it arrives at, sees the client's
    through the pass-through NLB under either policy (rfc-007 §5.1).
3.  **The NLB's own two addresses are pool members too, for traffic
    that starts inside the cluster.** A connection from a cluster
    member to the NLB's IPv6 front fails, from every node, the worker
    included. KubeSpan carries every packet addressed to an address a
    member holds, in both families (declarative/physical.md §2): the
    connection leaves from the caller's GUA, the NLB forwards it with
    that source kept, and the backend's answer, addressed to a member,
    enters `kubespan` and reaches the caller from the backend's address
    rather than the NLB's, matching no connection. A member's connection
    to the IPv4 front answers, because it reaches the NLB from a NAT
    address no member holds — a cloud node's public IPv4, the worker's
    home address — and the answer returns through the NLB; on IPv4 a
    cloud node is answered even by its own backend, so OCI's limit on a
    backend acting as a client ("The backend server cannot function as
    both a client and a backend simultaneously") does not bind there,
    and on IPv6 the rule above fails the connection first. So a pod
    resolving one of the cluster's public names that bypass Cloudflare's
    proxy would fail on the AAAA, and the `internet` pool holds the
    NLB's public IPv4 and IPv6: **a Service whose port the NLB fronts
    asks for them beside the node addresses**. Cilium then installs
    them as frontends on every node, and such a connection is answered
    on the caller's own node — handed to that node's Envoy, or
    translated to a backend pod — and never reaches the NLB: on IPv6
    the one path there is, on IPv4 the shorter one. They match no
    arriving traffic, since the NLB rewrites the destination to the
    backend's address and its transparent mode stays off; they exist
    for connections that start in the cluster, and only on the
    Gateways' and the raw ports.

    **6443 and 50000 stay on the cloud path**, and nothing a member
    runs dials either at the IPv6 front. The cluster endpoint and the
    talosconfig's endpoint name the IPv4 front alone, and the
    certificates' SANs name that front and the IPv4 reserved for it; the
    front answers from every member; KubePrism's upstreams are
    that front and every control plane's own addresses; and the
    kubelet, Cilium and every pod reach the API through KubePrism or the
    `kubernetes` Service. The one connection the KubeSpan rule fails is
    one that starts on a member, from the host or from a pod, whose
    egress leaves as its node's address, and reaches the NLB's IPv6
    address on a port no Service claims at that address. A member
    reaches the IPv4 front on such a port as an internet client does.
    Design and sources:
    [Aetf/kluster-ops#493](https://github.com/Aetf/kluster-ops/issues/493),
    [Aetf/kluster-ops#796](https://github.com/Aetf/kluster-ops/issues/796).

Datapath-wise the node-side half is identical to `externalIPs` handling
(KPR treats both frontend classes the same, claiming only declared
service ports and leaving host traffic — KubeSpan, Talos apid — alone).
Caveats accepted knowingly, each with a cheap fallback:

-   Cilium doesn't officially bless a pool containing node IPs (LB IPAM
    validates only pool-vs-pool overlap) — **verify at bootstrap**;
    fallback is a reserved additional IP per node ($0 on OCI). It may
    cost the client's address: the NLB's IPv4 backends would then name
    those addresses rather than the instances, and OCI's console guide
    says an address-named backend cannot join a set that preserves the
    source. The IPv6 sets, address-named and preserving, show OCI
    accepting one on IPv6 (declarative/physical.md §6); on IPv4 it is
    unread, and where the guide holds, Envoy and every backend see the
    NLB's address on IPv4 under the fallback (rfc-007 §4.4).
-   NLB dual-stack (v6 listener) and source preservation on a
    dual-stack VCN — both fronts answer, each carrying the client's
    address to the backend, read at bring-up and again at every rebuild
    by declarative/physical.md §6's fronts item; fallback, should a
    front stop answering, is multi-A/AAAA DNS straight at the three node
    primary IPs (loses health-checked failover, keeps everything else).

**Dedicated VIPs for same-IP workloads (hath).** Some protocols require
inbound and *outbound* on one stable IP — no NLB can satisfy that
(nothing can source traffic from the NLB's address). For these the
dedicated node's public address is an OCI **reserved public IP** ($0,
region-scoped, instance-independent), 1:1-NAT'd by OCI to that node's
**primary private IP** in place of an ephemeral one
(`kluster.components.cloud.nodes`). Inbound: the workload's
LoadBalancer Service requests the node's own address, already an
`internet` pool member that `internet-gw` holds, under `internet-gw`'s
sharing key — an ordinary Service, which `expose` declares for a raw
port at the `Dedicated` front. Outbound is ordinary masquerading, with
no Cilium feature involved, so the Egress Gateway stays off (§2.2: it
needs BPF masquerading): every pod on that node leaves through the
reserved address. hath is the only current user, and it is held to the
dedicated node by its cache volume, which follows the dedicated VIP
(`conventions.FOLLOWS_DEDICATED_VIP`). Bootstrap verification: the
reserved-IP↔primary-private-IP NAT semantics.

**The management plane rides the same NLB**: listeners for 6443
(kube-apiserver) and 50000 (Talos apid) across the three CP nodes give
kubectl/talosctl one stable, health-checked, mTLS-authenticated public
endpoint at its IPv4 (cert SANs include the NLB's IPv4 and the address
reserved for it, and no certificate names its IPv6). The NLB takes the
reserved address when it is created, and one created without it keeps the
ephemeral address OCI gave it until it is created again
(declarative/physical.md §1, operations.md §3.9). No home-side path is involved in managing
the cluster.

**Escape hatch — client-IP-sensitive non-HTTP at the home site**: if a
raw TCP/UDP service ever both needs real client IPs *and* must run
homelab-side, the cloud path can't serve it
(`Cluster` SNATs, `Local` needs local backends, DSR can't cross WG/NAT).
Expose it via the **home uplink** instead, as qbittorrent's peer port is
(§3.5): a row whose `internet` value is `SiteForward`, at the worker's own
addresses, which a forward of the gateway ends at in IPv4 and an allow in
IPv6. The forward leaves the source address as it was. Never at a `lan`
VIP: the pool is in no zone of the gateway's firewall (§3.4). Costs: home
upload bandwidth, and in IPv6 an address that follows the internet
provider's prefix (physical/gateway.md §4.2).

### 3.3 HTTP/S: the Gateways, shared routes

**What tells one Gateway from another is its row of one table**,
`conventions.GATEWAYS`: its name, the audience it serves, its addresses
and their pool, and the listeners it has beside the ones every Gateway
has. Everything else is common to them (cluster-infra.md §2).

`internet-gw` is the cluster's front on the internet, and `wan-gw` the
home site's. `lan-gw` is the home's, and `media-gw` the home's on a
second VIP, where attaching a route means "reachable from the IoT VLAN"
(§3.4). Each is a LoadBalancer Service from its pool, and an app
publishes an `HTTPRoute` with the matching `parentRefs`; split-horizon
apps (immich) attach to `internet-gw` + `lan-gw` both.

`wan-gw` answers the names published at the home site's front, each
behind its row's gate where it has one. Today that is the library's alone
(`library`, declarative/workloads.md §4), which is gated. To every other
name under a served zone it answers `404` over HTTPS, and plain HTTP with
the redirect, as every Gateway does. The site gateway opens it to the
internet on 443 alone, in both families, so no client there reaches the
redirect: a forward from the home's leased address in IPv4, and a
zone-scoped allow to the cluster zone in IPv6 (physical/gateway.md §4.2
rule 9). The trusted VLANs reach it at the worker's own address (rule 4
there), and in IPv4 at the home's as well, since the gateway applies the
forward to what a home client sends there too.

**An audience is a set of clients a row can name, with a resolver view
of its own. A Gateway is a front: addresses with an admission of their
own, serving one audience.** An audience has a second front where a
name can be published at other addresses than the first's, since which
names answer there is then the row's to say. A path that brings a client
to addresses a Gateway already holds, as the overlay's tunnel does, gets
neither.

`internet`, `lan` and `media` differ in their clients and in what each
is trusted with, which is what a row chooses between (rfc-008 §4.1,
declarative/dns.md §5). `internet` has two fronts because a name can be
published at the cluster's addresses or at the home's, and a Gateway of
its own at the home's keeps every name published at the cluster's from
answering there.

The overlay's tunnel (§5.3) is a path: a household device that opens it
from away is a `lan` client, with `lan`'s trust, reached at the same
VIPs and answered by the same resolvers, and differs from one at home
only in the path, a network-layer fact. So no row names the overlay, no
Gateway or VIP is announced on it, and service rewrites keep one home
view. The name of a declared host that is itself an overlay member alone
splits by asker subnet, answering a tunnelled client with the host's
overlay address so traffic to it does not cross the gateway
asymmetrically (declarative/dns.md §3, physical/gateway.md §2.2).

Envoy is Cilium's per-node DaemonSet, on every node, and Gateway
traffic goes to the Envoy on the node it arrives at before any backend
is chosen. So **where a Gateway answers is decided by where its address
is routed**, not by where an Envoy runs: `internet-gw`'s addresses are
the cloud nodes' own, so the NLB decides it — every NLB backend has a
local Envoy — while `wan-gw`'s are the worker's own and the home VIPs
are announced by the worker alone (§3.4), so only it receives those.

Client-IP note: every Gateway's Service takes `Cluster` (rfc-007 §5.1;
on the `internet` pool's node addresses §3.1 leaves no other choice),
and the client's address still reaches Envoy, because the handoff to
the local Envoy comes ahead of any backend choice — real client IPs
flow through the pass-through NLB into Envoy's access logs and auth
decisions without X-Forwarded-For games. The Gateways share one
`GatewayClass` whose configuration states `Cluster`, no node ports and
both IP families (cluster-infra.md §2).

### 3.4 LAN specifics: BGP to the UDM, dedicated subnet, split DNS

1.  **Dedicated subnet**: the `lan` pool (`192.168.71.0/24` + ULA `/64`)
    sits outside every VLAN subnet, the nodes' own VLAN 7
    (`192.168.70.0/24`) included, so there is no ARP/ND ambiguity
    and no L2 announcement machinery — it is a purely routed subnet whose
    next hop (the Talos VM) is learned via BGP. It is deliberately **not a
    VLAN/network object on the UDM**: the UDM never hosts this subnet at
    L2 (no interface in it, no DHCP); creating it as a VLAN would make the
    UDM believe the subnet is directly connected and fight the BGP /32s.
    Firewall policy references it via address groups instead. The ULA
    range follows the same `::1`-style host-address discipline as §1.3.
2.  **BGP session**: Cilium BGPv2 (cluster-infra.md §2) peers with the
    UDM SE (FRR, AS 65000, run by the controller from the site's BGP
    configuration) over one IPv4 session, which negotiates and
    advertises both address families, Service VIPs as /32 + /128 (§5.2
    automates the UDM side). The /128s arrive with an IPv4-mapped next
    hop, which the UDM's kernel will not route through, so the UDM's
    inbound route-map on the IPv6 family sets the worker's link-local
    as their next hop instead. That address is derived from the MAC
    the worker's domain is declared with
    (`conventions.HOMELAB_NODE_LINK_LOCAL`), which is what keeps it
    across a rebuild of the domain.
3.  **Firewall semantics of the routed pool** (ground truth read off the
    UDM's iptables, 2026-08-23): UniFi's zone firewall classifies
    forwarded traffic by **destination ipset**, not interface pairs —
    the three pre-existing VLANs (br0/br2/br5) sit in the LAN zone and
    LAN→LAN is an unconditional predefined ACCEPT (no inter-VLAN
    isolation is configured today; the nodes' VLAN 7 is the one network
    created outside that zone, gateway.md §4.2). `192.168.71.0/24` is
    *not* a network object, so it appears in no zone ipset: LAN-sourced
    traffic to the pool falls through to the **LAN→WAN policy chain**
    (currently also ACCEPT).
    Consequences: (a) no allow rules are needed today; (b) the pool
    inherits WAN-zone side effects: content filtering or geoip applied
    to LAN→WAN would silently apply to cluster VIP traffic (**bootstrap
    verification: confirm no NAT interference on the LAN→pool path**),
    and the gateway's intrusion prevention already inspects what a
    client at home sends to a VIP (physical/gateway.md §4.4); (c) any
    future tightening of zone policy must name `192.168.71.0/24` via an
    address group, since no network object will ever exist for it. One tightening ships with the
    cluster rather than waiting (decided 2026-08-23, amended
    2026-08-24): **IoT-VLAN → pool default drop with one enumerated
    allow for the VLAN — the `media-gw` VIP, port 443** (smart TVs/streamers
    legitimately consume jellyfin, an IoT-originated dependency the
    original census missed; the IoT-reachable app set is decided by
    `media-gw` route attachment, not firewall edits). `media-gw`
    answers the names whose rows set `media` (declarative/dns.md §5),
    `haos` among them, so Home Assistant's own name answers on every
    home VLAN, the IoT VLAN included. The `lan` gateway's admin UIs
    (immich, qbittorrent, grafana) stay unreachable from the rest of
    IoT, the LAN's least-trusted population.
    **Home Assistant reaches every VIP, by its own address.** Its
    integrations are how the home automates what the cluster's
    applications do, so its reach is a requirement of the design and
    not a cost of any one row: ahead of the IoT drop, the firewall
    allows Home Assistant's own address, in each family, to the whole
    `lan` pool on every protocol (physical/gateway.md §4.2 rule 1),
    from `conventions.site.HOME_ASSISTANT`. Both addresses follow its MAC:
    a reservation keyed on the MAC holds the IPv4 address, and the ULA is
    the EUI-64 address Home Assistant's interface forms from it, which the
    convention derives rather than states (physical/gateway.md §4.2). It covers `lan`, `media` and any raw VIP, so
    a row on a home Gateway is reachable from Home Assistant on the day
    it lands, and no row names a client. A node's own address stays
    behind the IoT drop of the inbound pair. The one name that sends a
    home client to one is a row at the home site's front with no home
    side, which the trusted VLANs reach there (§3.3) and which is for no
    device of the IoT VLAN.
    Declared via the unifi provider (§5.1). The complete
    firewall target state — full rules census and the deferred
    IoT→LAN tightening — is
    [physical/gateway.md](../physical/gateway.md) §4.
4.  **Split-horizon DNS**: AdGuard (alice/bob) rewrites public hostnames to
    `lan` VIPs, so a client that resolves through them reaches apps
    (immich!) directly, never via the cloud path — preserving the legacy
    cluster's hard-earned rule that LAN access to immich must not
    traverse the VPS. Which clients those are is a question of whose
    resolver alice/bob is for the name asked, not of where the client
    sits. On the LAN that is DHCP's doing: every lease names them, for
    every name. On the overlay it is the tunnel's resolver, the network's
    managed DNS block, which a device applies by its own setting only
    while it holds the tunnel (§5.3): it then asks alice and bob as a
    home client does and reaches the `lan` VIPs through the gateway. The
    pushed search domain is `h.ucw.phd`, matching home DHCP leases; on
    Android the VPN takes every query, on Linux `systemd-resolved`
    routes `h.ucw.phd` and `~<primary>`, on Windows a `.` Name
    Resolution Policy Table rule and suffix list take every query while
    `allowDNS` stays off, and on macOS `allowDNS` scopes a supplemental
    resolver to `h.ucw.phd`. What a tunnelled member gets, and what it
    risks, is [physical/gateway.md](../physical/gateway.md) §2.7.
    Everyone else resolves publicly and reaches the same service at the
    address the public record gives: a device on neither network, and a
    member that has not opened the tunnel. Declared host names under
    `h.ucw.phd` (and bare) are the one exception to one home view:
    stationary hosts on the overlay (`homelab`) answer LAN clients with
    home IPv4 and ULA and overlay clients (`10.144.0.0/16`) with overlay
    IPv4 alone; stationary hosts off it (`haos`) answer both with their
    home IPv4 and ULA; roaming hosts (`xps`) answer LAN clients with ordered
    reserved home IPv4s followed by overlay IPv4 fallback (no ULA) and
    overlay clients with overlay IPv4 alone; uplink hosts (`worker`)
    answer both with their site IPv4 alone (no ULA); and `gw` answers
    both with the proxy's address first and the gateway's container-VLAN
    leg second (declarative/dns.md §3).

### 3.5 Egress Design

-   **Default**: pods egress via their own node (cloud pods → that
    node's primary IP, homelab → home uplink). The three cloud nodes
    thus present three egress identities — irrelevant to every current
    workload; anything ever needing one fixed cloud egress IP takes
    the stable-IP pattern below. The OCI
    10 TB/mo egress allowance is tenancy-wide, shared by all three.
-   **Bulk egress (qbittorrent, seeding)**: held at the home site by
    the egress it declares (declarative/workloads.md §1); leaves via the
    home uplink. Never routed through a metered-egress cloud path: every
    path out of a cloud node, the KubeSpan tunnel to the worker included,
    leaves through that node's metered egress.
-   **A roaming device's sync crosses the cloud's metered egress, by
    the operator's ruling.** No syncthing replica runs in the cloud: the
    balancer's peer port reaches the NAS instance on the worker, so a
    device away from home syncs through the balancer, inside the 10 TB
    allowance (nodes.md §2.1).
-   **qbittorrent's IPv6** (the reason it never joined the legacy cluster):
    outbound v6 works via Cilium's IPv6 masquerade to the homelab VM's GUA
    (SLAAC on the cluster VLAN); inbound v6 peers use a UDM firewall allow
    on `External → cluster` for the peer port targeting the cluster zone
    whole — a zone policy declared in `physical` via the unifi provider
    (§5.1), *not* the device-files provider's territory. Because the
    cluster VLAN is the zone's sole network, the controller compiles the
    allow onto the bridge's live global address set (`UBIOS_ALL_NETv6_br7`),
    so ISP delegated prefix rotations leave inbound IPv6 in force with no
    apply (physical/gateway.md §4.2 rule 5).
    "Outbound-only v6" is the accepted first stage (peers are mostly
    reachable outbound; inbound v4 arrives via the v4 port forward
    that qbittorrent's own migration wave declares — physical/gateway.md
    §4.2). Both families arrive at the peer Service's addresses from the
    `worker` and `worker-v6` pools (§3.1), which `worker-gua-sync` binds
    dynamically, where the forward and the allow end.
-   **Stable-IP workloads (hath)**: served by the dedicated-VIP pattern
    (§3.2) — reserved public IP in, and out on the same address. It
    leaves by ordinary masquerading, through the reserved IP on its
    node's primary private IP (§3.2, rfc-008 §5.4), and the Egress
    Gateway stays off. This replaces the legacy hand-rolled
    WireGuard-gateway-pod hack.

### 3.6 Workload Routing Decision Matrix

Deploying an app answers exactly two questions — *which audience* and
*how*, by name through a Gateway's proxy or raw at a front's address —
and its `Exposure` (`conventions.routes`, declarative/dns.md §5) is those
two questions: *which audience* is three peer fields, `internet`, `lan`
and `media`, on every row, and *how* is the row's type. One component call,
`expose(exposure)`, emits what each cell says:

| How | `internet` | `lan` | `media` |
| --- | --- | --- | --- |
| By name, HTTPS (`Route`: blog, authelia, immich) | HTTPRoute → `internet-gw` (via NLB), or `wan-gw` for a row at the home site's front, with the row's gate | HTTPRoute → `lan-gw`, ungated; a bare label redirects to the name | HTTPRoute → `media-gw`, the IoT-reachable VIP (§3.4) |
| A website's apex (`Apex`: the blog) | HTTPRoute → `internet-gw`'s apex listener | — | — |
| Raw TCP/UDP (`Port`: syncthing 22000, hath, qbittorrent's peer port) | LoadBalancer Service at its front: the NLB (+ its listener, `physical`'s), the dedicated node's own address, shared with `internet-gw` (§3.2), or the worker's own addresses, shared with `wan-gw`, behind the site's forward | LoadBalancer Service at `lan-gw`'s VIP, sharing it | LoadBalancer Service at `media-gw`'s VIP, sharing it |

A `Passthrough` row, TLS the pod terminates on 443 by name, is refused:
Cilium drops a passthrough listener together with the zone's wildcard
listener on the same port (§6.7). Such a pod is a raw `Port` instead,
and a client that names it with no port is answered by a `PortRedirect`
row: at the Gateway of each audience it sets, an HTTPRoute on the zone's
wildcard listener whose one rule is a `308` to the same name at that port, with
no backend and no gate. The discovery server is the case
([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).

A row sets one field per audience it is reached by, so a split-horizon
application (immich) is one row on `internet` and `lan`, under one
name. A raw home row takes its Gateway's VIP rather than an address of
its own, and its ports tell it apart from the Gateway's; a raw row of
any kind brings its own allow, since the namespace's default-deny admits
only what a Gateway forwards (§4.1).

Placement (which node runs the pods) is the scheduler's, within the
constraints a node fact or the component's declaration forces
(declarative/workloads.md §1), and no row forces one.

## 4. Security & Observability

### 4.1 The cluster's controls and residuals

The installation's threat model is [threat-model.md](../threat-model.md):
who can act, which of them are defended against, and the test a finding
must pass. The bullets below are the cluster's controls and residuals
under it. Full findings register: [security-audit.md](security-audit.md)
(audited 2026-08-23; every accepted finding is designed into the doc it
belongs to — this section holds the cluster-level statements).

-   **Transport Security**: KubeSpan encrypts all inter-node traffic
    traversing the public internet via WireGuard.
-   **Node Compromise**: If a Talos node is compromised, the attacker has
    kernel access; mTLS certificates would be compromised anyway. Talos's
    immutable, API-only architecture mitigates this.
-   **Pod Compromise**: mTLS does not prevent a compromised pod from using
    its legitimate access. Therefore, we use Cilium Network Policies (eBPF
    L3/L4/L7 rules) to strictly isolate namespaces and pods, which is
    superior to complex sidecar-based mTLS.
-   **Trust anchors**: which anchor each kind of client verifies its
    peer against, the public roots for a name the cluster serves among
    them, and how each anchor rotates and is watched, is
    [credentials.md](../credentials.md) §5.
-   **Pod → cloud metadata, closed by policy**: the machine config —
    cluster PKI, etcd encryption key — is delivered via OCI instance
    metadata (physical.md §1), and `169.254.169.254` is reachable from
    any pod by default: one curl from a compromised pod to cluster
    admin. OCI's IMDSv2 auth header is a *static string* (no AWS-style
    hop limit), so the load-bearing control is the cluster-wide
    baseline policy denying pod egress to `169.254.0.0/16`
    (cluster-infra.md §2), verified at bootstrap (physical.md §6);
    legacy IMDS is additionally disabled on the instances. The range
    also holds `169.254.116.108`, where Talos' host DNS answers pods and
    the cluster DNS forwards to, so the deny excepts that one address,
    and the baseline leaves default-deny to the per-namespace policies
    rather than switching it on for every pod (rfc-007 §4.5). A pod on
    the host network is outside the baseline and still reaches the
    endpoint, the residual security-audit.md H1 records.
-   **Application pod → the home and the management plane, closed by
    the application base**: an application runs code the installation
    did not write, reached from the internet (threat-model.md §2.5 and
    threat-model.md §2.8). Once such a pod is compromised, two paths
    would otherwise carry it further: the allow from the cluster zone
    toward the home (physical/gateway.md §4.2 rule 3), to the home
    networks on every protocol, and KubeSpan's entry on every node, to
    every node's management ports. So every application namespace
    carries an egress block beside its
    default-deny (cluster-infra.md §2, workloads.md §1): private space
    outside the pod, Service and `lan` pool ranges and a node's
    listeners, the API's port among them, are denied, and what a workload
    calls there is declared on its namespace with the reason and carved
    out of the deny. The block leaves egress elsewhere open. Its
    residuals: a platform namespace and a pod on the host network are
    outside it; the balancer's public 6443 (§3.2) is reachable from a
    pod as from the
    internet, where a pod gains what the roles bound to its account
    grant, and that is accepted (threat-model.md §4); and where Cilium
    does not hold a node's public address as the node's, a pod's call to
    it leaves for the internet and returns as the internet does, to the
    management ports the node firewall opens to anywhere and to their
    own authentication.

    **The home's global IPv6 addresses are denied cluster-wide** to
    every pod by a second static `CiliumClusterwideNetworkPolicy`,
    `deny-home-delegated-prefix`, referencing
    `CiliumCIDRGroup/home-delegated-prefix`, which `worker-gua-sync`
    maintains live from the worker's host interface over `AF_NETLINK`
    (cluster-infra.md §2). Because every home machine holds its global
    IPv6 address in the delegated prefix (including the gateway on each
    bridge and the homelab host's leg on the cluster VLAN), and
    `worker-gua-sync` tracks deprecated, tentative, and overlap prefixes
    automatically with fail-closed retention, ISP delegated prefix
    rotations keep every pod blocked without waiting for a deploy. The
    gateway's own listeners answer a pod on the worker at the gateway's
    WAN address too, which no declaration holds, through the
    controller's predefined allow from the cluster zone to the gateway
    (physical/gateway.md §4.1), and that is accepted (threat-model.md
    §4).
-   **Workload-origin risk, on record**: hath — a closed-source
    third-party binary serving public traffic and taking H@H network
    commands — runs on the combined CP+ingress nodes, one kernel away
    from etcd. Accepted consciously (combined roles are what make the
    three-node pool affordable); contained by the restricted-PSS
    default (workloads.md §1), strict limits, and per-app network
    policy.
-   **Node surface**: the cloud nodes' primary IPs are public VIPs,
    and the subnet's security list narrows no port (physical.md §1) —
    over IPv6 it admits TCP, UDP and only the ICMPv6 that
    security-audit.md M3 names — so **the Talos ingress firewall is the
    only filter on ports** (default-deny in machine config, physical.md
    §2). It polices the host netstack
    alone: the management ports, KubeSpan and the Gateways' listener
    ports are open to the internet, the kubelet and the metrics ports a
    pod scrapes on its own node to the cluster's own ranges, the DHCPv6
    client to the link, and nothing else. A raw TCP/UDP Service's
    traffic is answered by the BPF datapath in front of it, so those
    ports never enter
    machine config, while a Gateway listener's traffic goes up the host
    stack to Envoy and crosses the firewall, so machine config opens
    each of the Gateways' ports, derived from `conventions.GATEWAY_PORTS`
    (physical.md §2). What the datapath answers on a
    node's own address is internet-facing on a cloud node. That set is
    the declared `internet`-pool frontends and nothing else, which is
    why **no Service allocates a `NodePort`**
    (cluster-infra.md §2, workloads.md §1): Kubernetes gives every
    LoadBalancer Service one by default, and on a cloud node's address
    it would put a `lan`-pool raw TCP/UDP Service, whose traffic policy
    is `Cluster` (§3.1, §3.6), on the internet.
-   **Routing plane**: the UDM↔worker BGP session is authenticated and
    prefix-filtered (cluster-infra.md §2) — a compromised worker VM
    (the design's most exposed node) must not be able to hijack LAN
    routing.
-   **Backup plane**: backups are the actual HA mechanism (storage.md
    §5), so backup *deletability* is a first-class threat — scoped
    keys + bucket version retention per storage.md §4.
-   **Controller door, unverified (residual, accepted 2026-09-27)**:
    the `physical` stack sends the UniFi controller's API key — enough
    to rewrite the site's firewall — to whatever completes a TLS
    handshake at the literal address it dials, because the controller's
    certificate cannot be verified there (§5.1). Continuous-integration
    runs are out of reach: wherever a run is at either end, the
    overlay's flow rules pass ARP, and a reply from a member's address,
    only from the member the address is assigned to (ZeroTier's
    `chr ipauth`, `components/overlay/flow_rules.py`), so nothing but
    the gateway answers a run at the gateway's address. The residual is
    every other run: one dialing the bootstrap address, which any host
    on the dialing workstation's segment can answer, and one made from
    a personal overlay member, which any member but the CI identities
    can, since traffic with no run at either end keeps the LAN's
    posture. Both answerers are trusted at the network layer — a host on
    the server LAN, or a personal overlay member (threat-model.md
    §2.9) — so the residual is accepted as it stands for a dial made
    over the server LAN or from a personal overlay member, and nothing
    is owed to retire it. A dial made
    over the cluster VLAN, from a host with a leg on it as the homelab
    host has, would put the cluster's node within answering reach, and
    the acceptance does not cover it. The key's rotation is
    credentials.md §3.

### 4.2 Flow Observability (Hubble)

Hubble, in Cilium's agent on every node, exports flow-level metrics
alone, today dropped packets, TCP flags, flows processed and ICMP
messages. The monitoring stack scrapes them from each agent, and no
application is modified for them. Hubble's Relay and its UI are off, so
the flow records themselves are read one node at a time, with
`hubble observe` inside that node's agent pod (cluster-infra.md §2).

### 4.3 Alert discipline & delivery

Rule (2026-08-24): **an automation alert whose response procedure is
not written down is not shipped.** Alerts exist to be acted on at a
bad moment by whoever is on the other end of the push notification;
"figure it out then" is the failure mode this rule forbids. Adding an
alert and adding its playbook is one change.

**An alert's subject decides where its playbook goes**, and who raises
the alert does not. The playbook of an alert about a machine or a
service that is outside the cluster and has a document of its own goes
in that document, beside the design and the procedures of what the alert
is about, as the state backend's does (physical/state-backend.md §7,
which is the pattern), the gateway's (physical/gateway.md §3) and CI's
(framework/ci.md §3). The playbook of an alert about the cluster goes in
[operations.md](../operations.md), by area. The cluster has no one
document of its own: its design is spread over `cluster/`,
`declarative/` and `physical/`, and a response to one of its alerts
reads across them and often leads into the runbooks of operations.md.
The index of every playbook is operations.md §5, which also says where
in that document a new one goes and names any that stands outside this
rule.

**Terminology, fixed (2026-08-24)**: **"CI" means the kluster repo's
GitHub Actions** — the deployment pipeline. Workflows in any other
repo are always named with their repo ("the ops repo's drift
trigger"), never called CI.

**Every rule the cluster declares carries its tier and its
playbook.** A rule has a `tier` label from `conventions.alert.Tier` and
`summary` and `playbook` annotations, the fields a workflow's alert
carries, so an alert reads the same whichever producer raised it, and
a `playbook_url` annotation, the address of the playbook's document on
the forge, which the alert's issue links to.
`tests/test_monitoring.py` holds every rule the `k8s-base` program
declares to that, with a playbook that names a document and a section
the documentation has, so the rule this section opens with is a gate
rather than a review question.

Rule (2026-12-13): **a notification is short, and carries enough for
its reader to decide whether to go and look.** What it carries is
decided by what its reader does on seeing it: who is in trouble, what
is wrong, what that means, what to do first, how much, and since when,
and then where the response is written. So every rule the cluster
declares states who its alert is about, its `subject`; what is wrong,
its `title`; what the fault means now for the person reading it, its
`meaning`; the first thing to do, its `first_step`; and how much, its
`reading`, or none where the alert counts nothing. None of the five has
a default (`kluster.components.monitoring.rules`), each is an annotation
of the alert, and the summary is assembled from the first two as
`<subject> <title>`, or the title alone where there is no subject. Since
when is the start time every alert carries.

Rule (2026-12-24): **a subject is the values of the labels that tell one
alert of its rule from another, joined by punctuation, and no word of
either language; a rule that raises one alert has none, and its title
names the thing.**

Rule (2026-12-24): **an alert's text is Chinese and plain: a title of at
most 16 characters, a meaning and a first step of at most 60 each, one
line each and no template. The first step is the entry's own first step
and runs no command the entry's first step does not.** So `BackupStale`
reads

```text
subject     app/data（ReplicationSource）
title       卷备份太久没成功
meaning     这个卷的备份停在上次成功时，现在坏盘会丢掉那之后写的数据。
first_step  看这个备份的状态和上次运行的日志。
reading     已 1d 14h 3m 0s 没成功，允许 36 小时
summary     app/data（ReplicationSource） 卷备份太久没成功
```

A title, a meaning or a first step that is blank, runs over one line or
its length, or holds a template is refused when the rule is built, and
so is a subject that reads a value or holds anything but punctuation and
spaces outside its template's actions. No check reads that the words are
Chinese and plain, that a subject's actions write label values alone, or
that the first step is the entry's. The reading is the one text that
moves with the alert's value, so the summary stays the same for the
alert's whole life.

**An alert's labels are its rule's own and the labels its subject
names, and no other.** The expression aggregates to what tells one
alert of the rule from another, so the summary names each of them, and
a restart of an exporter, which changes `instance` and `pod`, never
makes a new alert or a new issue. `tests/test_alert_evaluation.py`
holds every rule to it over the labels each case's alerts keep, with
each summary and reading as the rule engine renders them.

**One channel, two producers (2026-08-24).** Every alert — cluster
or physical layer — is delivered by its tier (below), an `urgent` one
at the **same Home Assistant notify endpoint** (the phone push), with
the **same payload convention**: source system, tier, one-line summary,
playbook reference. Two producer paths exist by necessity, not
preference:

-   **In-cluster**: vmalert → alertmanager → HA push for an `urgent`
    alert, and → the issue receiver for every other one
    (cluster-infra.md §1's alerting spine). Direct by design: an alert
    about the home network must not detour through a third party, and
    must not wait on anything slower than a webhook POST. The post goes
    to Home Assistant's own address, which no cloud node reaches, so
    Alertmanager is held at the home site, and vmalert is held there by
    it, so that a cut between the home and the cloud nodes is told
    (declarative/workloads.md §1;
    [rfc-008](../rfc/rfc-008-workload-migration.md) §4.1).
-   **Out-of-cluster**: CI alerts (deploy failures, the drift check)
    and the ops repo's own workflows must not route through the
    cluster — they report on what deploys the cluster and on the jobs
    ci.md §3's rule keeps out of it, so they may not depend on it.
    Each run that failed writes its own issue in the ops repo (below):
    CI already runs on GitHub, so the issue adds no failure domain.

The shared convention is what makes the paths one channel: an alert
reads alike whichever path raised it, and always names its
playbook. **The alert's fields are a census**,
`kluster.conventions.alert` — the tiers, the playbook and the fields
a workflow's alert carries; operations.md §4 is the contract built on
it. This repo's producer builds its issue from the census, and
`tests/test_conventions.py` holds every workflow that calls it to the
census; the ops repo's workflows spell it in their own inline
scripts, which nothing here can read. The in-cluster path reads the
tiers and the playbook from it and carries them in the body
alertmanager's webhook documents (below).

**The tier is what an alert asks of a human, and it decides
delivery.** The payload convention carries it, as
`conventions.alert.Tier` spells it:

-   **`urgent`**: act within minutes, or an outage or a data loss
    grows. A phone push from Home Assistant, and nothing else.
-   **`routine`**: read it and act in the ordinary course of work;
    nothing grows in the hours it waits. One issue in the private ops
    repo (below), and nothing else.
-   **`heartbeat`**: nothing, since it is a check-in. Neither a push
    nor an issue.

Rule (2026-12-24): **a deploy that waits for its reviewer is no alert.**
Nothing is wrong, so it has no tier, no playbook and no alert's issue. It
is asked for on the ledger (ci.md §3). What the waiting plan changes is
written by the chain, in the words of a push (operations.md §4).

**An alert is `urgent` only by the operator's ruling**, which each
rule records as its tier where it is declared
(`kluster.components.monitoring.rules`, for the cluster's), so that is
where the tier's members are read. Today they are `NodeNotReady`;
`CloudNodesUnreachable`, which speaks where the alerts that read the
cloud nodes cannot, since none of those nodes answers a home that has the
internet;
`EtcdNoLeader` where etcd's members show its quorum lost, which is
`routine` for a member without a leader while the quorum holds;
`EtcdNoWrites`; `EtcdStoreFilling` past half of etcd's quota, which is
`routine` from a smaller size; `WorkloadShort`, `GateOpen`,
`GateCheckErrors`, `RouteErrors`, `ScraperDown` and `HathOffline`; and
`HostRootDiskRunningOut` and `HostPoolUnavailable` for the homelab
host. **Every alert that is neither `urgent` nor `heartbeat` is delivered as an
issue.** That sentence is a definition, not a list: a rule is
`routine` unless the operator has ruled it `urgent`, and nothing
reaches the phone by default.

A `routine` alert's issue is deduplicated by alert identity (one
issue per alert; body = summary, meaning, first step, reading, start,
playbook link, labels) and closed by the
human as the playbook completes. The issue is the durable form of the
alert: it tracks that the response actually happened, and **it is
also the notification, by e-mail, with no SMTP credential anywhere**.
GitHub mails an issue's creation, a comment and a reopening, and no
rewrite of a title or a body, so a firing after the first is commented
on its issue, once, by the issue receiver's commenter (below), with the
head of the body: everything above the labels. Each firing of an alert
is thereby mailed, its first as the
new issue and every later one as a comment; a resolve is mailed by
neither, since the response it asks for outlives it and the title
shows it.
**The issue's title opens with the alert's summary**, so with who is
in trouble and what is wrong, and names the alert after it
(operations.md §4): GitHub's mail of a `routine` issue is read on a
phone as well as at a desk, and a phone's notification of the mail
shows one line of its subject, `[Aetf/kluster-ops] <title> (Issue #N)`,
cut at the screen's width, so the title's opening words are the ones
read.
Every alert's issue is opened by an App and names and assigns nobody,
and GitHub mails such an issue only to a watcher whose watch on the
repository subscribes to issues; the default watch, Participating and
@mentions, mails nothing. **The operator's watch on `kluster-ops`
subscribes to issues**, which mails alerts alone, since every other
issue and comment there is the operator's own.

A **`heartbeat`** is a check-in. The cluster's, `ClusterCheckIn`,
restarts a Home Assistant timer, whose expiry is the push (operations.md
§4). The push that expiry raises, "no check-in from the cluster", sits
in Home Assistant and in no rule, and it is the cluster's one push
beside the `urgent` tier's. The issue leg's, `IssueLegCheckIn`, goes to
the issue receiver alone and rewrites one standing issue in the ops
repo, so the receiver's count of the writes it completed rises while
the leg writes. **The issue leg has stopped when the receiver has
completed no write for 30 minutes**, several of its check-ins, and
`ClusterCheckIn` holds only while the leg has not stopped
(`rules.ISSUE_LEG_WINDOW` in `kluster.components.monitoring`): a
cluster that stops delivering on either leg stops checking in.

**The ops repo is the notification hub (2026-08-24).**
`kluster-ops` holds every alert issue, and it also runs the scheduled
jobs that ci.md §3's rule keeps out of the cluster. Each producer
writes its own alerts' issues there, and nothing relays them: a
workflow's run writes the issue of the alert it raised, and the
cluster's alerts are written by the cluster's own leg, alertmanager's
routes and the issue receiver (below). Two paths, matched to the
producers' shapes:

-   **CI (event-shaped): the run that failed writes the issue.** The
    producer, `alert.yml`, is a reusable workflow that every
    workflow running on `main` ends in (ci.md §3, which states the
    rule): it mints an installation token of the alerts App (below)
    for the run, and opens the issue for the alert's `key` in the ops
    repo, or comments on the one already open (operations.md §4). CI
    holds no Home Assistant credential, and a workflow's alert never
    routes through the cluster. The ops repo's own workflows write
    theirs the same way with their own token.
    (`GITHUB_TOKEN` clarity: every workflow run
    in every repo gets one, scoped to its own repo — CI keeps its
    own for checkout/automerge; the ops repo's workflows use
    *theirs* to write their issues; CI's producer takes the alerts
    App's only because a token cannot cross repos.)
-   **Cluster (state-shaped): both legs are pushed from the
    cluster.** Alertmanager posts to two receivers of its own, routed by
    tier (`kluster.components.monitoring.receiver_spec`):
    -   **Home Assistant stays a native receiver** (instant, no
        third party in the home-alert path — the § above), posting to
        an intake automation's webhook. It is sent `urgent` alerts
        and `ClusterCheckIn` alone, and reads the tier, the summary and
        the playbook off each alert: an `urgent` one pushes, and its
        resolution withdraws the push; a check-in restarts the
        cluster's timer (operations.md §4).
        The webhook's id is the sealed value; the SealedSecret renders
        the URL from `conventions.HOME_ASSISTANT`'s address and the id,
        and the receiver reads that URL from the Secret, so no rendered
        configuration carries the id.
    -   **The issue receiver** is
        [`pfnet-research/alertmanager-to-github`](https://github.com/pfnet-research/alertmanager-to-github),
        adopted as its image is published, a Deployment and a Service
        in `monitoring` (`kluster.components.monitoring.issues`). It
        writes each alert's issue in the ops repo as the alerts App's
        installation (below), whose key is sealed in the monitoring
        namespace: the **one GitHub credential** the cluster reads, the
        trigger App's being sealed beside it and read by nothing there
        yet (below). It finds an alert's issue by a hash of the alert's
        whole label set, which it writes into the issue's body, and
        opens it, rewrites it, or reopens it; it never comments and never closes
        one, so the human closes an issue as its playbook completes and
        a repeat rewrites it to the text it holds unless the reading
        has moved (operations.md §4). **The commenter**
        (`kluster.components.monitoring.commenter`), a program of this
        repository in the receiver's pod, run in the `github-sdk` image,
        takes alertmanager's posts first: it relays each to the receiver
        unchanged and, once the receiver has written the issue, comments
        on it where the post is a firing that started after the issue was
        opened. A firing is keyed by its start, which the body carries in a
        hidden line, so a repeat is not commented twice. It mints its own
        token from the same App key, so the key stays the one
        GitHub credential the cluster reads. Should the receiver ever
        comment on a new firing itself, the commenter goes, and the
        Service's port returns to the receiver.

    The routes, in order: `ClusterCheckIn` and every `urgent` alert go
    to Home Assistant; `IssueLegCheckIn` goes to the issue receiver
    alone; every other alert goes to the issue receiver, grouped by
    every label, so each alert is one issue. The last is the top
    route's own receiver too, so an alert of a tier no route names
    lands as an issue rather than nowhere.
-   **A receiver's failure is a meta-alert**: an alert rule on
    alertmanager's notification-failure metric (`routine`, with its own
    playbook) — the channel breaking is itself an alert. The metric
    names no receiver, and the alert is an issue, so **each leg's
    failure is carried by the other**: a failing Home Assistant
    webhook is this alert, an issue; a failing issue leg is the
    cluster's check-in going missing, a push.
    The cluster's check-in also covers the case no alert can: a
    cluster that stops evaluating, or stops delivering on either leg,
    stops restarting its Home Assistant timer, and the timer's expiry
    is the push (operations.md §4, the cluster's check-in). A
    `routine` alert that fires and resolves entirely inside an outage
    of the issue leg opens no issue, since alertmanager sends a
    resolution only after a firing it delivered: the metrics store's
    `ALERTS` series keep it, and the missed check-in says when to look.
    **When it fires**, the response is its entry in operations.md §4,
    `AlertNotificationsFailing`.
-   **An outage of the whole home raises no alert, and this is wanted.**
    Nothing in the cluster is to be repaired for it, and the push from Home
    Assistant and the issue both leave by the uplink that is gone. An alert about the cloud nodes has a
    meaning only while the home itself has the internet. vmagent, at the
    home site, reads an outage as it reads a cut between the home and the
    cloud, so `CloudNodesUnreachable` holds only while GitHub also answers
    the issue receiver, which reaches it over the home's uplink, and the
    alerts for each scrape job hold back in both. So nothing about the
    cloud nodes waits at alertmanager to be sent once the home is back.
    What can follow an outage is `AlertNotificationsFailing`, one issue,
    for the posts that the issue receiver could not write meanwhile, and
    any alert whose own fault outlasts it. An outage longer than the issue
    leg's window ends the cluster's check-in too, whose push is lost with
    the uplink. The gateway keeps the record of
    the outage (physical/gateway.md §3, "The uplink's own record of a
    window").

Costs and facts on record:

-   **The dispatch App** (this repo's CI → its own renovate
    branches): a single-purpose GitHub App installed on this repo
    alone, carrying contents:write, and pushing is
    the point: `sdk-regenerate.yml`
    pushes a regeneration onto renovate's branch with the App's
    token so that the pushed head's runs start without a click
    (framework/ci.md §3). CI holds no long-lived credential: it
    mints a **one-hour installation token** per run, and the App's
    private key is escrowed rather than held in the seed kit (credentials.md
    §3) — GitHub has no API for creating personal access tokens,
    which is what makes the App the programmatic shape here rather
    than a matter of taste. The App holds **no `workflows`
    permission**, and GitHub refuses every write under
    `.github/workflows/` without it, so contents:write cannot add or
    edit a workflow. `main`'s own protection is no fence against the
    token: it requires `checks` and `changes` on an up-to-date branch
    and restricts nobody (framework/github.md §3), so a token holder
    pushes to every unprotected branch, and its contents:write merges
    any pull request whose required checks are green and that changes
    no workflow file (threat-model.md §3.2). A push starts the pushed
    head's runs, so what reaches `main` from such a branch by the
    unattended route, with nobody reading it, is what noop-automerge
    admits: a pull request
    that changes nothing but paths on its **allow-list** — `uv.lock`,
    and renovate's bump of `Pulumi.yaml`'s `packages:` block with the
    `sdks/` it regenerates — and only behind a zero-diff preview (framework/ci.md
    §3). Every other path waits on that route for a human, the trust
    anchors no stack reads among them: the escrow recipients, the
    appliance's key files, the composite actions, `mise.toml`. That
    allow-list is the route's residual: a pushed `uv.lock` change that
    renders identically merges unread, and so does a change under
    `sdks/` pushed onto renovate's bump of the block — the bridged SDKs render only in `physical`, which
    no pull request previews, and `checks` holds them to the block
    only through each SDK's `pulumi-plugin.json` — which then runs in
    `plan-physical` on the next run of the chain. Permissions are
    per-App, not per-installation, which is why the drift-trigger
    credential is a **second** App (ci.md §3) rather than another
    permission on this one: the trigger App carries actions:write
    and never pushes, the dispatch App carries contents:write and
    never starts a run by itself, and an installation adds
    repositories to an App without adding permissions. The trigger
    App's key is a repository secret of the ops repo and is sealed for
    the cluster as well (credentials.md §3), so an unmerged ref's runs
    can mint its token, which holds Actions write on this repo
    (threat-model.md §2.7): an **accepted residual**
    (threat-model.md §4).
    Register rows in credentials.md.
-   **The alerts App** (the cluster and this repo's CI → the ops
    repo's issues): a third single-purpose GitHub App,
    `kluster-alerts`, carrying Issues read and write and no other
    permission, installed on the ops repo alone. A third App rather
    than a permission on either other, because permissions are
    per-App: the dispatch App's key also merges pull requests on this
    repo, and that key stays out of the cluster. Its private key is
    escrowed, sealed into the monitoring namespace for the issue
    receiver and its commenter, and a repository secret of this repo for the alert
    producer, and what is minted from it is a one-hour installation
    token (credentials.md §3). Whatever the cluster holds, an unmerged
    ref's runs hold too (ci.md §3), and a same-repo branch's runs read
    the repository secret, so such a run reads and writes the ops
    repo's issues, their comments and their labels: the **accepted
    residual**, on the ground that the ledger's issues and labels are
    not sensitive data (threat-model.md §4). The token can edit an issue or a comment
    the operator's account wrote, and GitHub keeps each edit and its
    author in that item's history. Everything the App writes itself
    is authored by `kluster-alerts[bot]`, which the dispatch protocol
    reads as data (framework/dispatch.md §1). It holds no Contents
    permission, so it writes no file there.
    Register row in credentials.md.
-   **The ops repo burns private-repo Actions minutes** (billed
    per-minute, min 1/run): the weekly drift trigger and the quarterly
    rebuild drill (operations.md §4), against the account-wide 2000-min
    free pool. Nothing the cluster runs on a
    clock spends a minute, and neither leg of the cluster's alerts
    does: both are pushed from the cluster. Accepted on the ground
    that, on an account with a payment method on file, minutes past
    the pool are billed rather than blocked.
    The issue leg's receiver holds a GitHub token within reach of
    every unmerged ref's runs, which ci.md §3's rule admits: what it
    reaches is the ops repo's issues, accepted
    (threat-model.md §4), and the alerts App above is its credential.
-   **The ops repo's own pins move by hand**: Renovate is installed on
    this repo alone. The tool versions the two repositories share come
    from the commit of this repo that the ops repo checks out.
-   **The inactivity auto-disable of scheduled workflows reaches
    none of them**: the 60-day rule applies to public repos,
    scheduled work runs in the cluster or, where ci.md §3's rule
    places it, in the private ops repo, and the public kluster repo
    keeps no `schedule:` trigger (ci.md §3).

**Issues live in the dedicated private ops repo (2026-08-24).**
This repo is public (2026-08-25), so alert issues must never live
here — hosting them in-repo would have made a certain migration look
like a conditional. The always-private `kluster-ops`
holds the issues — and **the
scheduled jobs ci.md §3 places there** (operations.md §4 lists each
job and where it runs, and the deployment repo stays event-driven). It also keeps alert
noise out of this repo's
issue tracker, which the public repo needs for real issues. Consequences on record:

-   **Content rule is secret hygiene, not a field whitelist.**
    Because the issue is private (and its e-mail goes only to the
    operator), dynamic label values — node names, instances, firing
    values — *do* go into the issue, keeping it self-contained: the
    3 a.m. reader learns which machine without a round-trip to the
    monitoring stack over the overlay. The hard line is only that credentials,
    tokens, and secret-bearing URLs never enter alert labels or the
    issue built from them. A summary names its alert's subject from
    those labels, and holds no value (above).
-   **Alternatives considered, so they are not re-litigated**: a
    self-hosted tracker lives inside the failure domain the channel
    must survive — disqualified outright; OCI Notifications is push
    without ticket semantics (stays the unwired out-of-band
    candidate); a second forge (GitLab) duplicates GitHub's
    semantics for one more account and credential; alerting SaaS
    (PagerDuty-class free tiers) fits the incident model but buys a
    new trust party, credential, and app for semantics GitHub
    already provides. GitHub stays the host because it is already
    the management anchor — CI, the ledger, and the
    "reaches GitHub" availability assumption itself.
-   **Publication residual, unrelated to issues**: once this repo is
    public, CI logs (pulumi preview output) become a public surface;
    that re-audit belongs to the publication decision, tracked here
    so the issue-leg fix isn't mistaken for the whole story.

This narrows the old single-channel limitation: any producer that
can reach GitHub now delivers even when the home network (and HA
with it) is down — the failure domain of the *interactive* push no
longer silences the *durable* leg. Residual: a producer that can
reach neither GitHub nor HA is silent; the out-of-band candidate
(OCI Notifications' free tier, nodes.md §3.2) stays recorded,
deliberately unwired until that residual actually bites.

## 5. Infrastructure as Code (Pulumi Implementation)

The entire stack is deployed via Pulumi using multiple providers:

### 5.1 Infrastructure Provisioning

1.  **Libvirt (pulumi-libvirt)**: Provisions the Talos VM on the
    Homelab physical server (bridged to the LAN). Its address is a
    constant in `conventions` rather than a lease, so the component
    exports none. The **existing HAOS VM** shares that host and is
    declared nowhere in this program — a host-level libvirt domain,
    deliberately outside both the cluster (§6.8) and this repository
    (declarative/physical.md §3).
2.  **OCI (pulumi-oci)**: Provisions the dual-stack VCN (v4 + /56 GUA
    v6), the three A1 instances (Talos via custom image import), their
    primary IPs, the NLB (listeners + backend sets, §3.2), block
    volumes, and a security list that narrows no port, admitting over
    IPv6 only TCP, UDP and the ICMPv6 security-audit.md M3 names — the
    Talos ingress firewall is the filter (§4.1, declarative/physical.md
    §1).
    -   NLB listeners are derived from declarations, not hand-listed:
        the management ports, the Gateways' own and the exposure
        census's raw ports at the balancer, all conventions, and all
        declared in the physical stack, because `apps` holds no OCI
        credential (credentials.md §3). A service's raw port is a census
        row before it is a Service in `apps` (declarative/physical.md
        §1).
    -   Guardrails (nodes.md §3.2): compartment quotas pinning creatable
        shapes to the envelope the design is budgeted against + budget
        alerts.
3.  **UniFi (filipowm/unifi, bridged; decided 2026-08-23)**: firewall
    rules, the port forwards the census declares and its UPnP service —
    the `lan` pool address-group policy (§3.4), the home site's front in
    both families (§3.3), the ssh of a host the internet reaches (§5.3),
    the qbittorrent v6 zone allow (§3.5), **qbittorrent's v4 peer-port
    forward** (workloads.md §4 — an app-traffic inheritance), the allow
    of ZeroTier's UDP to the gateway's own overlay member, and UPnP and
    NAT-PMP for the server LAN alone, through which the homelab host's
    member maps its port, with the fixed-IP reservations that hold the
    host's address, the UPS card's, the workstation's wired and
    Wi-Fi addresses, and the PS4's two (physical/gateway.md §4.2 rules 7 and 8). The peer-port
    forward is declared only once qbittorrent runs on the worker
    (`qbittorrentOnWorker`, physical/gateway.md §4.2): until its
    migration wave the legacy qbittorrent binds the port on the homelab
    host and nothing holds it at the WAN address, neither a lease nor a
    forward (physical/gateway.md §4.2 rule 6); moving it is a step of
    that wave (migration.md §2, Wave D). Provider selection: the UDM runs the
    **zone-based firewall** (measured, §3.4), whose v2 API the
    pulumiverse/unifi provider cannot drive — it bridges the stalled
    paultyng/ubiquiti-community lineage, whose `firewall_rule` targets
    the retired legacy endpoint (upstream issue #169, still open).
    **filipowm/terraform-provider-unifi** is the maintained fork that
    has shipped `firewall_zone_policy` (+ zone / group / policy-order
    resources, API-key auth) since v1.0.0 (2025-03; v1.1.0 2026-07,
    active), consumed through the same any-Terraform-provider bridge
    as zerotier (§5.3). **The controller's certificate is not
    verified**: the device presents a self-signed certificate naming
    none of the addresses the stack dials, and the provider's one TLS
    input is `allow_insecure` — no CA bundle, fingerprint or server name
    — so the stack sets it explicitly rather than leaving it to
    `UNIFI_INSECURE` in the environment of whoever runs the program, and
    the exposure is a residual in §4.1. The dynamic resources that reach
    the controller with the same key, each pair's order and the site's
    BGP configuration, take the same posture: their transport could pin
    the certificate, and that would change nothing, since the key
    crosses the same connection on every request of the bridged
    provider. The resource is marked experimental and targets UniFi OS
    ≥9 — round-tripped against the UDM's current Network release by a
    probe on scratch objects before the cutover window
    (physical/gateway-cutover.md §3, physical.md §6); fallback if it or
    the bridge misbehaves: a `UnifiFirewallPolicy` resource on the
    device-files dynamic provider (§5.2) driving the v2 API directly
    (the AdGuard-rewrite technique). The rank of a zone pair's policies
    is on that technique already: the bridged order cannot send the
    whole batch the controller requires, so each pair's order is
    `ZonePolicyOrder`, a dynamic resource of this repository's own that
    comes out on the two conditions its docstring states
    (physical/gateway.md §4.2). Younger rewrites (alexklibisz/terrifi,
    BadgerOps/unifi) were passed over as pre-1.0 single-maintainer
    projects for a load-bearing gateway.
    **All UniFi resources live in the `physical` stack** — a
    deliberate exception to app co-location: gateway resources follow
    the gateway's credential tier, so the `apps` CI environment never
    holds a controller credential (security-audit H3); app components
    document their flows and keep a pointer (workloads.md §4).
    Cross-VLAN flows the cluster
    depends on (the haos.ucw backend reaching HAOS on the IoT VLAN,
    alertmanager's Home Assistant push, thread-dashboard reaching the
    OTBRs) need **no rules today** — §3.4's measured fact is that
    LAN→LAN is an unconditional ACCEPT — but they are **dependencies
    on record**: each app component documents its cross-VLAN flow, so
    if inter-VLAN isolation is ever introduced, the allows to declare
    are already enumerated in the code rather than rediscovered by
    outage. **The cluster's management needs no port open at the home**:
    the control plane lives cloud-side, the homelab worker dials out
    (KubeSpan), Talos and Kubernetes are managed at the NLB, and the
    `physical` and `dns` runs reach the home over the overlay. The home
    opens one port for a person, to each host the internet reaches by ssh
    (§5.3). What a
    device on the server LAN maps for itself is its own (threat-model.md
    §2.9). A personal
    device away from home reaches LAN services through the overlay's
    tunnel, as a home client (§5.3).
4.  **Cloudflare (pulumi-cloudflare)**: **all** public DNS records move
    into Pulumi — zones/base records/anchors in the `dns` stack, per-app
    records beside their apps (declarative/dns.md). The standalone
    DNSControl repo ([Aetf/dns](https://github.com/Aetf/dns)) is
    absorbed and retired — one declarative world, previewable diffs.
    (in-cluster external-dns rejected, §6.4.)
5.  **Backblaze B2 (bridged provider)**: the backup buckets + keys +
    lifecycle rules (see [storage.md](storage.md) §4).

### 5.2 UDM Configuration: a device-files dynamic provider

What no API on the UDM reaches is delivered as files under `/data`,
the one root a firmware update keeps; the scripts in `/data/on_boot.d`
put back at boot whatever the device needs outside it
(physical/gateway.md §1.2). Pulumi has a small **dynamic provider that
pushes those files** idempotently over SSH:

-   **Resource model**: a `DeviceFile` (path + content + owner/mode +
    optional post-apply hook such as `vtysh reload` or a container restart).
    `diff` compares desired
    content against the device over SSH; `create/update` writes to `/data`
    (surviving firmware updates) and runs the hook. This is exactly
    aconfmgr-style convergence, previewable in `pulumi preview`.
    Container root filesystems get their own resource, **`DeviceArtifact`**:
    inputs `{repository, tag, digest, root directory, hook}` — state
    carries the reference and the manifest digest, **never bytes**;
    `diff` compares the pin against a device-side marker file
    (`/data/…/<name>.digest`); `create/update` has **the device pull
    the image itself** over the session already open, with
    `skopeo copy docker://<repository>@<digest>` into a staging OCI
    layout beside the tree and `umoci raw unpack` out of it into a
    staging tree, swaps that tree into place with two renames, deletes
    the layout, writes the marker and runs the hook. The runner never
    carries the bytes and never decodes an image: digest verification
    belongs to `skopeo` and the overlay filesystem semantics to
    `umoci`, both of them packages the gateway's persistence layer must
    carry. Rootfs images ride this, keeping preview cheap and state
    small. A directory something on the device fills at runtime gets a
    third resource, **`DeviceDirectory`**: inputs
    `{path, mode, owner, hook}`, whose existence and shape are compared
    against the device the way a file's content is, and which declares
    nothing about the contents — hence a delete that takes the directory
    away only while it is empty. What a declared path may hold — and
    why a symbolic link there is refused rather than followed or
    replaced — is one rule all three resources share, stated in
    physical/gateway.md §1.2. Implementation rule: the one
    secret-bearing input among the three — a `DeviceFile`'s content, on
    request — is declared secret (`additional_secret_outputs`) so it
    never renders in plain preview or state output; an artifact's
    reference and digest, a directory's path, mode and owner, and the
    pinned host key are public by design.
-   **FRR/BGP is the controller's, not a device file.** The FRR
    configuration (neighbor = the libvirt VM's IP, both address
    families, with an inbound prefix-list and a prefix cap, and on the
    IPv6 family an inbound route-map setting the VM's link-local as the
    next hop) is rendered from `conventions.HOMELAB_NODE_IPV4` and
    `conventions.HOMELAB_NODE_LINK_LOCAL` — constants, deliberately not
    outputs of the libvirt resource — and declared as the site's BGP
    configuration on the controller, through a dynamic provider of this
    repository's own, `kluster.providers.unifi_bgp`, because the pinned
    unifi provider has no BGP resource. The firmware ships the routing
    suite with no unit of its own and runs it as the controller's
    children, so the controller is the session's one manager: nothing
    is put under `/etc/frr` and no daemon is started or delivered
    (physical/gateway.md §1.3).
-   **Scope — full absorption of the push direction (2026-08-22)**:
    the provider manages *all* desired-state files on the device —
    the nspawn container services (unit files, and the root
    filesystems of AdGuard alice/bob and caddy, which the device pulls
    by digest from the images the CI of homelab-containers publishes), the
    on_boot.d recovery scripts (pushed files that execute autonomously
    at firmware updates — Pulumi need not be present at boot), caddy
    config, and device-side secrets (from Pulumi config secrets).
    No other tracker writes the device — one source of truth per
    device. What lives outside Pulumi is the host's scheduled jobs
    that *read* the device: the pull of the controller's autobackups,
    and the daily check of the device against the declaration. They
    are scheduled jobs, not desired state, and run from yadm-managed
    timers on the homelab host (physical/gateway.md §1.6).
    Firewall-rule needs (e.g. the qbittorrent v6 pinhole, §3.5) go
    through the bridged unifi provider (§5.1), not this one — unless
    zone-policy support there fails verification, in which case this
    provider grows the `UnifiFirewallPolicy` fallback resource (§5.1).
-   **Images: Pulumi pins and deploys, CI builds.** Image *building* stays
    in the CI of homelab-containers (renovate keeps bases fresh; builds are
    slow, cache-dependent, and don't belong inside `pulumi up` —
    pulumi-docker-build exists and is deliberately not used). Pulumi's
    input is a **digest-pinned registry reference** to a CI-built
    image, whether it is an nspawn rootfs or an in-cluster workload;
    bumping the pin is the previewed, reviewable deploy event. One
    publication format for both is what lets one renovate data source
    maintain tag and digest together. Same discipline as the mise commit-pin pattern already used
    for homelab-ops tooling.

### 5.3 ZeroTier terminates on the UDM (decided 2026-08-23)

**The overlay is the management network, the return path of the CI
runs, and a person's escape hatch.** It is a transport: no service's
declared path crosses it, and the cluster serves nothing at an overlay
address. The escape hatch is the tunnel, a default route through the
gateway that a device installs only by its own setting and that makes
the device a home client (§3.3). No managed route names a home prefix.
The test of the rule: with ZeroTier stopped on every machine, every
service answers as before, from home and from the internet; what stops
is the `physical` and `dns` runs, the escape hatch, and every way from
away to manage the home but a host's ssh from the internet. Its form on
the network, and who installs the tunnel, is
[physical/gateway.md](../physical/gateway.md) §2.2.

**A person's ssh to a home host from the internet does not need the
overlay.** The site gateway lets one port through to each host whose row
sets `internet_ssh` (`conventions.hosts`; physical/gateway.md §4.2 rule
10), in both families. That way in depends on the uplink, the site gateway
and the host, and on nothing else of this installation, so it is there when
the cluster or the overlay is what has to be repaired. What answers is an
sshd of its own, by key alone
([physical/homelab-host.md](../physical/homelab-host.md) §8).

Sustained access to services from outside goes through the exposure model's public side (§3), and
the legacy deployment's use of the overlay as a backbone retires with
it.

**The UDM runs the ZeroTier daemon as a standing member and is the home
side's overlay router.** It is the one member that forwards for the
home, so the escape hatch needs no other machine on its path, and the
management path to the device itself is independent of the homelab
host:

-   **The route table is two routes**: the overlay's own subnet, with
    no next hop, and `0.0.0.0/0` via the UDM's overlay address, the
    tunnel. Every managed route is IPv4: the pool's ULA /64 is
    deliberately not among them, and the overlay assigns no IPv6
    address (physical/gateway.md §2.2). A tunnelled device reaches the
    home subnets and the `lan` pool through the UDM, which reaches the
    pool through its own BGP-learned route (§3.4) — one hop, no host in
    the path. A route only one run needs is that run's own, installed
    by the step that joins it (ci.md §2). The legacy cluster's pod
    subnet takes no managed route: its flannel installs that route on
    the homelab host itself (physical/gateway.md §2.2).
-   **Management-path independence**: CI's per-run overlay join (ci.md §2)
    and personal devices reach the UDM (SSH, the controller) even when
    the homelab host is down, and a tunnelled device everything behind
    it — matching the CP-in-the-cloud principle that no single home
    machine gates the management plane. The host keeps its plain overlay
    membership (direct address, useful as a fallback path) and never
    takes a router role.
-   **Deployment shape**: a fourth of the device's nspawn services
    (alpine rootfs image from homelab-containers CI, pinned and pulled
    like the other three, unit + config via the device-files provider,
    on_boot.d recovery like the others), but with
    **host networking** (`VirtualEthernet=no`) — the `zt*` interface
    must land in the main netns for the UDM to route through it — plus
    `/dev/net/tun` device access (present on the UDM, verified
    2026-08-23) and identity persisted under `/data`. Fallback if
    host-networking nspawn misbehaves: the unifios-utilities pattern
    (apt install re-run from on_boot.d — package reinstall on firmware
    update is already proven working on this device).
-   **Firewall fact on record**: the UBIOS zone firewall classifies
    forwarded traffic by its ingress interface and then by the zone set
    its destination is in, and no zone holds the overlay's interface or
    its addresses. So traffic
    entering from the overlay meets no zone policy and passes on the
    FORWARD chain's ACCEPT, accepted knowingly (overlay membership is
    the auth boundary). Traffic toward an overlay address meets the zone
    policy of the side it enters from: from the WAN, External →
    External, which admits replies and drops what the internet opens.
    Each direction, with the reading behind it, is
    [physical/gateway.md](../physical/gateway.md) §4.1.
-   **ZeroTier Central config joins Pulumi**: network managed routes, the
    managed DNS block (gateway.md §2.7), member authorizations
    (including the CI ephemeral-member pre-auth), and
    **flow rules confining each CI identity** to its own stack's
    targets — `ci-physical` to UDM SSH, the UDM's UniFi Network API on
    443 (the UniFi OS proxy the bridged unifi provider calls,
    declarative/physical.md §4) and the homelab host's libvirt SSH,
    `ci-dns` to the AdGuard APIs — so a leaked CI join credential buys
    neither general LAN access nor the other identity's reach
    (necessary because traffic entering from the overlay meets no zone
    policy, above: Central rules are the only policy on what a member
    sends).
    The rules name each identity by its node address rather than its
    role tag, because a tag is a credential the member itself presents
    and a holder of a leaked identity could withhold it (gateway.md
    §2.3).
    All via the official `zerotier/zerotier` Terraform provider through
    Pulumi's any-Terraform-provider bridge, in the `physical` stack.
    Resource coverage verified (2026-08-24, v1.6.0 docs; repo active
    2026-07): `zerotier_network` carries managed `route` blocks,
    `flow_rules` (the Central rules language as a string) and `dns`;
    `zerotier_member` carries `authorized`, static `ip_assignments`,
    `tags`, and `capabilities`; `zerotier_identity` generates member
    keypairs in-state — so the CI members' identities (two, one per
    joining stack — gateway.md §2.1/§2.6) can themselves be
    declared, their private keys flowing into CI environment secrets.
    Implementation-time verification remains the **bridge quality**
    (provider existence ≠ clean Pulumi bridging); fallback is the two
    hand-kept Central settings documented as manual preconditions
    (physical.md §6). The network-level design — roster, addressing,
    the flow-rules draft, cutover order — is
    [physical/gateway.md](../physical/gateway.md) §2.

Alternative considered — **BGP-advertising the overlay subnet from the
homelab host** (host stays overlay router, FRR/bird on the host peers with
the UDM): solves only the return-route half that a single static route
already covers, keeps the host on the data path for every overlay member,
and adds a second BGP peer for a subnet that never changes. Rejected;
likewise plain status quo (host router + static route) — functionally
adequate, but it couples the remote-management path to one non-gateway
machine, exactly what the rest of the design just removed.

## 6. Alternatives Considered

Superseded designs and rejected ideas, kept with their reasoning so they
are not re-litigated from scratch. §6.5 documents the largest reversal
(control-plane placement, 2026-08-22).

### 6.1 IPv6-Only VPC + NAT64

-   **The Idea**: Use an IPv6-only VPC to avoid the recurring monthly
    *charge* for an in-use public IPv4 address (hyperscalers bill this
    separately since ~2024: ~$3.65/mo on GCP/AWS, ~$0.60 on Hetzner — see
    nodes.md §3; the address itself is static, it does not change),
    relying on public DNS64/NAT64 (e.g., nat64.net) or a
    cloud-managed NAT gateway for IPv4-only destinations.
-   **Why it was rejected**:
    1.  **Cost Trap**: Cloud-managed NAT gateways cost ~$32/mo minimum, far
        exceeding the cost of a single static IPv4 address.
    2.  **CLAT Limitations**: Apps that hardcode IPv4 (0.0.0.0, 1.1.1.1) fail
        entirely in IPv6-only environments without complex CLAT translation on
        the node.
    3.  **Stability**: Relying on free, third-party NAT64 introduces a massive
        single point of failure for pulling containers from legacy registries
        like ghcr.io.

### 6.2 WAN-Stretched HA Control Plane (1 Home, 2 Cloud)

-   **The Idea**: Distribute control plane nodes across the Homelab and the
    cloud for high availability.
-   **Why it was rejected (and stays rejected)**: etcd requires
    low-latency Raft consensus. Stretching it over a WAN adds 15–50 ms+
    to every API write, starving the cluster. The adopted design (§1.1)
    gets CP HA *without* violating this: all three etcd members sit in
    one cloud region; only kubelet↔apiserver traffic from the homelab
    worker crosses the WAN, which is ordinary edge-worker behavior.

### 6.3 Cloud-site provider selection

-   The April 2026 plan said GCP e2-medium; the 2026-08-21 review
    tentatively said Hetzner CPX21 on egress economics (~$14 flat, 1 TB
    included). **2026-08-22: Hetzner's 2026-06-15 US price adjustment
    (CPX21 Ashburn $13.99 → $37.49/mo) voids that decision** — the
    selection is reopened and re-argued in nodes.md §3, including the
    GCP mixed-tier option (IPv4 on Standard tier + IPv6 on Premium, which
    dissolves the old "dual-stack forces Premium egress" objection for the
    v4 share of traffic). The architecture is provider-agnostic by
    construction; only nodes.md carries the pricing argument.

### 6.4 In-cluster external-dns

-   Rejected in favor of all DNS records living in Pulumi: same declarative
    world as every other resource, previewable and reviewable diffs. The
    cost — new public apps require a Pulumi change — is acceptable since app
    deployment is a Pulumi change anyway.

### 6.5 Homelab-Hosted Control Plane (the previous design)

-   **The Idea**: a single powerful CP/worker VM in the Homelab, cloud
    node as worker only — this document's design until 2026-08-22, itself
    motivated by the legacy cluster's history: the k3s server on the 8 GB
    VPS was starved (memory pressure throttled the API and broke timely
    workload eviction), so the CP fled to the homelab's abundant RAM.
-   **Why it was superseded** by the 3× cloud-node quorum (§1.1):
    1.  The legacy failure mode was *resource starvation*, not "CP in the
        cloud" per se — 3× dedicated-core A1 nodes with an honest ~4 GB
        CP budget each and working kubelet eviction don't reproduce it.
    2.  The home uplink is the system's least reliable component (UDM
        auto-firmware outage history); a homelab CP freezes cluster
        management — including the healthy cloud side — on every home
        outage. Cloud CP inverts this: a home outage degrades to "one
        worker NotReady" while the public face and management stay up.
    3.  The objections that killed the cloud-CP idea on 2026-08-21 fell
        one by one: cost (about $44/mo, nodes.md §3.2), third
        provider (OCI is now *the* cloud site), tiny-VM OOM (8 GB
        dedicated-core shapes are not e2-micro), and management path
        (ZeroTier is no longer load-bearing for kubectl).
    4.  What the homelab CP protected — etcd near the data gravity — was
        worth little: when the home site is down, the API has nothing
        homelab-side to manage anyway, and etcd's durability is designed
        to come from hourly snapshots + the cold-standby drill in either
        design.
-   Residual risks carried consciously: etcd (cluster secrets) lives in a
    $0-trust tenancy → etcd encryption at rest + hourly snapshots to B2
    (the snapshot job is declared in `k8s-base`, its writer key sealed
    by credentials.md §4.1 stage 11 — nodes.md §5 Tier 0);
    total-tenancy loss → the cold-standby drill runs in reverse
    (bootstrap a temporary single-node CP on the homelab host from the
    latest snapshot, ~30–60 min, nodes.md §5).

### 6.6 hostNetwork Envoy + `externalIPs`/hostPort as the cloud ingress

-   The earlier iteration of this document ran the cloud gateway as
    hostNetwork Envoy on ports 80/443 and exposed raw TCP/UDP via
    `externalIPs` (or hostPort) on the node's primary IPs.
    **Superseded 2026-08-22** by the two-pool LoadBalancer model (§3.1):
    functionally the datapath is identical (KPR treats `externalIPs` and
    LB VIPs as the same frontend class), but the LB model gives one
    uniform mechanism on both sides, `status.loadBalancer` population
    (which Gateway API and DNS tooling read), pool-based allocation
    instead of hand-maintained IP lists. Neither hostPort, `externalIPs`,
    nor hostNetwork gateways are used.

### 6.7 Gateway API TCPRoute/UDPRoute for raw TCP/UDP

-   Rejected: routing raw TCP/UDP through Envoy adds a proxy hop that buys
    nothing for hath/syncthing-class traffic, and TCPRoute/UDPRoute only
    arrive in Cilium 1.20. Plain LoadBalancer Services behind NLB
    listeners (§3.1–3.2) do the job in-kernel with zero extra
    components.
-   **A TLS passthrough beside the zones' wildcard listeners is not
    available either.** A `Passthrough` row is TLS the pod terminates on
    443, by name, which a client that names its server with no port (the
    syncthing discovery server's devices) needs. Cilium holds a TLS
    passthrough listener and an HTTPS listener on one port to conflict
    whenever their hostnames can match one name, and drops both
    (`listenerPairConflict`, v1.20.1 through `main`), so a passthrough
    for a name under a served zone takes the zone's wildcard listener,
    and every name of the zone, off the Gateway. A `ListenerSet` loses to
    the Gateway's own listener by the same rule, and two Gateways cannot
    both hold 443 on one address. So the Gateways and `expose` refuse
    the row by name, and the discovery server is a raw port on 8443
    with a `PortRedirect` to it on 443, which keeps each device's address
    as it is
    ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
    The redirect is removable: when the pinned Cilium serves an exact
    passthrough beside a wildcard (cilium/cilium#48092, after
    the Gateway API's
    [multiplexing proposal](https://github.com/kubernetes-sigs/gateway-api/issues/4271)),
    the row becomes a `Passthrough` and the raw port goes.

### 6.8 HAOS under KubeVirt

-   **The Idea**: absorb the existing HAOS libvirt VM into the cluster via
    KubeVirt (Talos supports it; CDI can import the qcow2; USB passthrough
    exists since KubeVirt 1.1).
-   **Why it was rejected** (2026-08-22): (a) home automation must keep
    working when the cluster is down or being rebuilt — HAOS on the host's
    libvirt has no cluster dependency; (b) the VM passes through a PCIe
    USB3 controller, the Wi-Fi/BT card, and a USB dongle — KubeVirt USB/PCI
    passthrough has no hot-plug (dongle re-seat ⇒ VM restart) and pins the
    VM anyway, so cluster placement buys nothing; (c) the KubeVirt+CDI+
    Multus (bridge) stack plus Talos-specific friction (SELinux regression
    talos#10083-class issues) is real operational surface for zero gained
    capability. HAOS stays a host-level libvirt domain, like the NAS role —
    and it is not declared by this program either: its definition belongs to
    the host's own configuration management, for the reasons in
    [rfc-002](../rfc/rfc-002-src-layout-and-the-gateway.md)
    §13.
