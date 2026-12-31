# Node & Provider Selection

Objective: Pick the concrete machines for the architecture fixed in
[architecture.md](architecture.md) — which cloud provider and which instances
for the internet-facing pool, how the Homelab VM is sized, and what "high
availability" means for a two-site, budget-capped cluster. Price-driven;
baseline to beat is the legacy Vultr VPS at $30/mo all-in.

> **Status**: as decided 2026-08-22 — **cloud site = OCI, 3× A1.Flex
> (2 OCPU / 8 GB) combined control-plane + ingress nodes** (§3.1–3.2);
> homelab VM is a pure worker (§4). All prices are as-of August 2026,
> USD, verified against official price pages/APIs, and must be
> re-verified in the provider calculators before commit. Both pools are declared in code — the node names and
> OCPU/RAM/boot-volume numbers of §3.1 live in `kluster.conventions` and
> the `physical` stack builds instances from them, and the same stack
> declares the homelab VM of §4 (`HomelabHost`, `components/homelab`).
> The nodes that run are read from the root of the checkout, with
> `mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" get nodes`.
> (Decision history: AWS →
> GCP (2026-04) → tentatively Hetzner (2026-08-21, voided by its
> 2026-06-15 US price hike) → OCI.)

## 1. What the cloud pool actually does

Per architecture.md §1.1 the cloud site is **three combined
CP+ingress+worker nodes**: the etcd/apiserver quorum, the Envoy that
answers `internet-gw` on each of them, the shared-VIP raw TCP/UDP
services behind the NLB,
KubeSpan endpoints, hath, held to one node by its cache's volume, and
the pods the scheduler places there, which fit the allocatable the
control plane leaves (§1.1). This means the cloud pool needs:

-   **Per node**: ~2–2.5 GB for etcd+apiserver+controllers, ~1.5 GB
    platform floor (Talos/kubelet/Cilium), leaving ~4 GB of an 8 GB
    node for Envoy, hath and the pods the scheduler places there, which
    fit the allocatable the control plane leaves (§1.1). **Two dedicated Ampere cores (2 OCPU) per
    node**: the fewest Talos documents for a control plane, two cores
    minimum and four recommended
    ([system requirements](https://docs.siderolabs.com/talos/v1.13/getting-started/system-requirements)),
    and the low end of etcd's guidance that "typical clusters need two
    to four cores to run smoothly"
    ([hardware recommendations](https://etcd.io/docs/v3.6/op-guide/hardware/)).
    The steady state needs a fraction of one core (load 0.1–0.3, CPU
    pressure 5–7%); a burst of creates, such as a first `k8s-base`
    apply, does not fit in one. On one core such a burst held CPU
    pressure at 21–45% (avg60) against 2–4% for IO, and etcd on every
    member logged `slow fdatasync` warnings, requests that took too
    long and leader changes, until requests timed out
    (Aetf/kluster-ops#780). The control plane's reservation keeps bursts
    away from etcd: the pods the scheduler places on the node fit the
    allocatable it leaves, and the kubelet weighs them below
    `/podruntime`, the group etcd runs in (§1.1; architecture.md §6.5
    for why a reservation, honestly kept, avoids the legacy
    CP-starvation failure).
-   **Stable public dual-stack IPs** per node (their on-the-wire forms —
    the v4 *private* primaries behind OCI's 1:1 NAT, plus the v6 GUAs —
    double as the `internet` pool VIPs, architecture.md §3.2) plus the
    NLB as the DNS-stable front.
-   Ability to boot **Talos Linux** — a hard filter: the provider must
    support custom images/ISOs (excludes AWS Lightsail and most managed
    VPS products).
-   **Disk**: ~50 GB boot per node, plus one attached block volume on
    the node holding the dedicated VIP (hath's cache). That overflows
    the 200 GB free block allowance by 55 GB, about $1.40 a month
    (§3.2). etcd lives on the boot volume, beside the images, the logs
    and the claims of the pods the scheduler places on the node, each
    written in `etcd-disk-writer`, so the boot volume carries a budget of
    its own (§1.2), and etcd's fsync latency is read beside its baseline
    on every new boot volume, a rebuild's among them, as a diagnostic
    (declarative/physical.md §6, operations.md §3.5).

**The control plane's objective is that Kubernetes and Talos stay usable
while a person or the construction work uses them.** Its users are a
person with `kubectl` or `talosctl`, through the balancer's API and Talos
ports; the deploy chain's `pulumi up`; and `perf`'s readings. It holds:

1.  **Quorum, and an API server answering through the balancer, at every
    moment**, the peaks of construction included: a wave's gate reads
    it over the whole of its window, the peaks and planned stops it
    excludes from its other readings included. Without quorum every
    write stops, a pod's placement after its node is lost and the
    scheduled jobs among them.
2.  **No deploy run fails on a fault of the control plane.** The wave's
    issue records each failed run with its cause (operations.md §8.6).

**One API server's errors are a diagnostic.** A person who retries
through the balancer opens a new connection, which the balancer places
again, and a run that holds its connection to the failing server is item
2's to catch. The work the control plane does for the workloads, placing
a pod again after its node is lost, starting a scheduled job within its
deadline, renewing a certificate days before it expires, carrying a
land or a rollout within the deploy step's bound, needs the API within
minutes, not within
seconds or at every moment. The workloads' own objectives are met
elsewhere, at the front door and in the backups' freshness
(declarative/workloads.md §1): a running pod, the Cilium datapath and
Envoy keep serving while the API is away, and a single-instance database
keeps running without it (§5, Tier 1).

**A requirement on the control plane, etcd or a disk holds only as far as
an objective needs it.** One that predicts no objective's breach is a
**diagnostic**: it is recorded, drawn and printed beside its baseline
(`kluster.lib.monitoring.readings`), it explains a breach when one comes,
and it stops nothing. etcd's readings (§1.2 rule 1), OCI's throttle
(§1.2 rule 3), the boot volume's writes other than etcd's, CPU and I/O
pressure, and the network's, its rate (§1.1) and KubeSpan's paths, are
diagnostics. A wave's gate judges the objectives (migration.md §0 rule
6).

### 1.1 The control plane's reservation

**A control plane's resources are budgeted by its node allocatable.**
Its machine configuration reserves what the control plane runs on, and
the scheduler fits every pod into the rest; no class of pods carries a
budget of its own. The kubelet reserves 1000m of CPU and 0.5 GiB on a
control plane, the API server requests 500m and 1.25 GiB
(`components.talos`), and a control plane reports 1.0 core and about
6.2 GiB allocatable. The readings below support the reservation or
contradict it, and a reading that contradicts it goes to the operator
rather than moving it.

The classes below are how a control plane's consumption is read.

| Class | Members | Where its consumption is read |
| --- | --- | --- |
| Control-plane slice | etcd (a Talos service, not a pod), `kube-apiserver`, `kube-controller-manager`, `kube-scheduler` | etcd's own `process_*` series on its metrics listener, since `cAdvisor` reports no control group for it on Talos; the three pods by name |
| Platform | Talos (`machined`, `apid`, `trustd`, `udevd`), the kubelet, containerd, the Cilium agent, the node exporter, the node-feature-discovery worker, `coredns`, and any controller scheduled there | the node's totals less the other classes; each DaemonSet by namespace |
| Pods | `cilium-envoy` and every other pod the scheduler places on the node | `cAdvisor`, per pod |

**The peaks a control plane meets**: a bring-up or a rebuild, in which
every image is pulled and every object created at once; a Talos or
Kubernetes upgrade, one node at a time; a Cilium upgrade, whose agent and
Envoy each roll one node at a time (§1.2); a wave's land, with its images
and a claim streamed through the API server (rfc-008 §5); hath's
50 GiB warm copy; and VolSync's movers at 03:00.

**The node** is A1.Flex at 2 OCPU (two Ampere cores), 8 GB and a 50 GB
boot volume.

**CPU.**

-   **Rule: a control plane reserves the CPU that etcd, the kubelet,
    containerd and Talos run on**, outside the pods' control group
    (`systemReserved`), **and the control-plane static pods request
    what they run at.** The kubelet weighs `/kubepods` by the
    allocatable left, 39 against `/podruntime`'s 79, which keeps
    `/podruntime`, the group etcd runs in beside the kubelet and
    containerd, 1.34 cores against pods that saturate the node. Talos fixes
    its own groups' weights, so they are read after every Talos or
    Kubernetes upgrade (operations.md §2.1).
-   How the weights arise: on Talos, etcd runs in `/podruntime/etcd`,
    beside the kubelet and containerd, and the pods run in `/kubepods`,
    a sibling of `/podruntime` at the root, and the kernel divides a
    contended core between siblings by their `cpu.weight`. Talos writes
    its own groups' weights from constants, and the machine
    configuration has no field for them. The kubelet writes
    `/kubepods`' from the node's allocatable CPU, by a linear formula,
    and sets no CPU quota on it, so the reservation is enforced by
    weight alone. Weights give an idle group's share to the busy ones,
    so 1.34 cores is a floor under contention, not a cap on the pods.
-   The processes that hold the containers, one shim a pod, run in a
    group of their own, `/podruntime/shim`, at weight 20 beside
    etcd's 79 and the kubelet's and containerd's 39 each. It divides
    `/podruntime`'s share and not the node's: with all four busy against
    saturating pods, etcd's floor is 0.60 core, some ten times what etcd's
    own CPU peaked at (below).
-   The controller manager and the scheduler keep Talos' requests,
    50m and 10m. The API server's request is its share inside
    `/kubepods`, where a pod's weight follows its CPU request: 500m
    weighs ten times a pod that requests 50m.
-   Evidence: on all three control planes, read on 2026-11-19 and
    2026-11-20 with 200m reserved, every weight was the one the two
    formulas give: `init` 79, `system` 59, `podruntime` 79,
    `podruntime/etcd` 79, `podruntime/kubelet` and `podruntime/runtime`
    39, `kubepods` 71. At 71 the pods' group stood at parity with
    `/podruntime`, which kept 1.05 cores against saturating pods.
-   Evidence: over the seven days to 2026-11-20, the bring-up among
    them, etcd's own CPU peaked at 0.044–0.055 core and the API
    server's container at 0.107, 0.333 and 0.085 core on the three
    nodes. With 200m reserved, a control plane reported 1.8 cores
    allocatable, and the pods' requests summed to 565m, 465m and 365m;
    with the API server's request raised by 300m, each still fits the
    1.0 core left.
-   Evidence: the legacy counterparts (the table below) have 30-day
    peaks of 5-minute rates that sum to 0.49 core across the whole
    legacy pool.

**Memory.** The sizing above gives about 2–2.5 GiB to the
control-plane slice, about 1.5 GiB of platform floor, and the rest of
the 8 GB node to the pods.

-   **Rule: a control plane's kubelet evicts at 1 GiB available**
    (`evictionHard`), so the node's available memory never falls under
    1 GiB for long. It evicts workload pods by their usage over their
    requests, and never a static pod. The kubelet's other hard
    thresholds keep their defaults beside it, the space on the disk
    etcd writes to among them. The kubelet's `memory.max` on `/kubepods`
    keeps the pods as a whole off the 0.5 GiB it reserves.
-   Evidence: on the empty cluster, which does not count toward sizing,
    nodes' working sets read 1.9–2.1 GiB, kube-apiserver 1.05–1.2 GiB,
    etcd's resident set 0.13 GiB, the Cilium agent 0.33–0.6 GiB and
    Envoy 0.1 GiB (2026-11-17). Nothing contradicts the floors.
-   Evidence: the legacy counterparts have 30-day peaks that sum to
    2.1 GiB across the legacy pool, traefik included, and the pods'
    memory requests on a control plane read 0.9–1.06 GiB on
    2026-11-20.

**Disk.** §1.2.

**Network.** A1.Flex has a gigabit a second of network per OCPU, two a node (OCI's
[Block Volume performance](https://docs.oracle.com/en-us/iaas/Content/Block/Concepts/blockvolumeperformance.htm)
page, VM shapes).

-   **Public and KubeSpan traffic together are planned under a quarter
    of that, 62.5 MB/s, at the 99th percentile of 5-minute rates**, and
    the reading of it is a diagnostic (§1). A request to a home backend
    crosses a cloud node twice, in from the internet and out over
    KubeSpan, so it counts twice.
-   Evidence: traefik's busiest 5 minutes in 30 days moved 7.3 MB/s,
    hath's 0.43 MB/s; doubled, that is under a tenth of the line.

**Planning.** A plan estimates by an assumed placement and says that
it assumes it. The pods a site holds (declarative/workloads.md §1) fit
that site's allocatable, and every pod fits the cluster's. The
assumption lives in the plan alone.

**The legacy counterparts of what a plan assumes on the cloud nodes**
(rfc-008 §5's assumed placement; the scheduler may place a free pod
elsewhere), from the legacy cluster's Prometheus over
the 30 days to 2026-11-17, `cAdvisor` rates over 5 minutes: CPU in cores,
memory as working set in GiB, network on the pod's interface.

| Workload (new home) | CPU mean / p99 / max | Memory mean / max | Sent / received in 30 days | Busiest 5 min sent | Disk |
| --- | --- | --- | --- | --- | --- |
| traefik (Envoy) | 0.005 / 0.020 / 0.091 | 0.07 / 0.16 | 91.2 / 94.5 GB | 7.3 MB/s | none |
| hath | 0.032 / 0.065 / 0.200 | 0.31 / 0.50 | 114.7 / 40.8 GB | 0.43 MB/s | its cache, on its own volume |
| splitpro and its database | 0.011 / 0.014 / 0.036 | 0.37 / 0.82 | 11.0 / 12.0 GB | 0.13 MB/s | 0.16 GB of writes |
| matrix | 0.000 / 0.000 / 0.003 | 0.13 / 0.19 | 0.26 / 0.23 GB | 0.01 MB/s | 0.04 GB of writes |
| legacy nginx (the blog; an upper bound, since it also serves other sites) | 0.000 / 0.001 / 0.050 | 0.01 / 0.01 | 3.4 / 0.4 GB | 0.45 MB/s | none |
| stdiscosrv | 0.001 / 0.001 / 0.003 | 0.02 / 0.03 | 1.4 / 1.1 GB | 0.01 MB/s | 0.7 GB of writes |
| authelia and its Redis, on `aetf-arch-homelab`, over the 30 days to 2026-12-03 | 0.030 / 0.051 / 0.572 | 0.08 / 0.47 | 2.1 / 1.6 GB | 0.06 MB/s | none |

-   **The authelia row is read over its own window**, the 30 days to
    Wave A1's cut on 2026-12-03, after which the legacy server served
    nothing, at the table's 5-minute resolution. Two of its peaks ran
    into their limits (declarative/workloads.md §1). One is the
    server's memory: its
    working set peaked at 477 Mi at 5-minute resolution and reached
    509 Mi at full scrape resolution, against its 512 Mi limit (§4.4).
    The other is the CPU of its Redis, which ran at its 36m limit with
    76 % of its CFS periods throttled (§4.4). The row's CPU maximum,
    0.572, is the server's bursts under its 2-core limit, which they
    did not run into.
-   **Every one of them writes a few kilobytes a second in the steady
    state**, so their claims, wherever they bind, are negligible
    beside the boot volume's 24 MB/s (§1.2). What the disk has to
    answer for is the peaks.
-   **hath's 30-day peak is 0.50 GiB**, against a mean of 0.31. It is
    a reference for the shape of hath's need and not its limit, which a
    reading on this cluster sets (migration.md §0 rule 7); a limit of
    that order fits the allocatable a control plane leaves.

### 1.2 The boot volume's disk budget

**What OCI documents for the boot volume**
([Block Volume performance](https://docs.oracle.com/en-us/iaas/Content/Block/Concepts/blockvolumeperformance.htm)):

-   **Balanced, 10 VPU per GB, is a boot volume's default level**, and
    Lower Cost is not offered for one. `components.cloud.nodes`
    declares no level, so every control plane's boot volume is
    Balanced.
-   **Balanced gives 60 IOPS/GB, up to 25,000 a volume, and 480 KB/s
    per GB, up to 480 MB/s**; the formulas are IOPS/GB = 1.5 × VPU/GB +
    45 and KBPS/GB = 12 × VPU/GB + 360. **A 50 GB boot volume gives
    3,000 IOPS and 24 MB/s.**
-   **The volume binds, not the instance**: A1.Flex allows 20,000 IOPS
    and 120 MB/s of block volume throughput per gigabit a second of its
    network bandwidth, 40,000 IOPS and 240 MB/s at 2 OCPU.
-   OCI's IOPS SLA covers a Balanced volume on a `paravirtualized`
    attachment only on VMs of 8 cores or more, so on a 2-OCPU node the
    3,000 IOPS are a guarantee over iSCSI and a figure otherwise. Which
    attachment the boot volumes have is not established.
-   **hath's cache volume is Lower Cost** (`NODE_VOLUME_VPUS = 0`):
    2 IOPS and 240 KB/s per GB, 110 IOPS and 13.2 MB/s at 55 GB. Its I/O
    is outside the boot volume's budget, and the 50 GiB warm copy takes
    over an hour at that rate.

**What shares the boot volume**: two partitions the node writes, beside
Talos' own. EPHEMERAL, one XFS filesystem, `sda4`, holds etcd's
write-ahead log and database, containerd's content and snapshots, the
kubelet's and Talos' logs, the log agent's position and buffer, written
in `etcd-disk-writer` (`/var/lib/vlagent-data`, rule 5), and the pods'
`emptyDir`s. It is capped at 16 GiB, three times the 4.8 to 5.6 GiB it holds (the
kubelet, 2026-12-13), and fills the volume until the node's sitting
makes it again at that size (operations.md §3.1). Beside it, from that
sitting on, the raw volume `local`, 30 GiB, is the partition the
node's thin pool is built on (cluster/storage.md §3.4), on the same
disk. The pool holds the claims of `local` of the pods the scheduler
places on the node, each written in the same class, and beside them the
volumes and caches of VolSync's movers, which carry no class. That class
caps each whole disk, and a cap on a whole disk reaches a container's writes
through a thin volume: at 20 write
operations a second on both disks of a scratch Talos node, a container
took 9 writes a second on a thin volume and 10 in a directory of EPHEMERAL
(Aetf/kluster-ops#1203, 2026-12-13).

**A node collects the images that no container uses from 75% of EPHEMERAL
on**, 12 GiB of a control plane's 16, down to 65%. Talos sets both figures
for the kubelet, whose own, 85%, is where it also starts to evict pods for
the space of images, so that a node was marked short of disk before it had
removed any. Nothing here sets another: an image that is needed again is
pulled again, and one that a runbook pulls ahead of its use
(operations.md §2.2) is safe below that line.

**etcd's store has a quota, 2 GiB, and at the quota every write the
cluster makes stops**, which is the control plane's objective breached
(§1) until a person cures it (operations.md §8.8). The quota is etcd's
default, which neither Talos nor this program changes. etcd counts its
whole database file against it, the free pages inside the file included.

-   **What fills it is objects, and their revisions since the last
    compaction.** The API server compacts every 5 minutes and leaves the
    last 5 to 10 minutes of writes. One write is `1.5Mi` at most, so no
    single object matters. A controller that writes one object over and
    over does: 3.6 MB a second fills the quota inside one such window, and
    the boot volume takes more.
-   **The file is a high-water mark.** A compaction frees pages for the
    writes that follow, and only a defragmentation makes the file smaller.
-   **Rule: etcd compacts its own history past 10 minutes**
    (`auto-compaction-retention`, `components.talos`). At the quota etcd
    refuses the API server's compaction, which opens with a write, and
    `talosctl` has none. Without this rule a full store stays full until
    its quota is raised: a defragmentation returns next to nothing, and the
    refusal is back after each disarm of etcd's alarm. While writes pass,
    the API server has compacted ahead of it.
-   **`EtcdStoreFilling` reads the file** (operations.md §8.8): `routine`
    at half of what the hourly snapshot has room for, which stops long
    before the quota does, and `urgent` at half of the quota.
-   **No defragmentation runs on a schedule, and the quota stays at its
    default.** A store in a steady state uses its freed pages again, so a
    scheduled one gains it nothing, blocks a member each time, and needs a
    pod with Talos' `os:operator` role. A larger quota only gives a writer
    in a loop more room.

**The budget:**

1.  **etcd's latency is a diagnostic.** WAL fsync p99 under 10 ms and
    backend commit p99 under 25 ms over every 5 minutes, the targets of
    etcd's [FAQ](https://etcd.io/docs/v3.6/faq/), and no WAL fsync over
    1 s describe a disk fit for etcd, and they do not measure harm. A
    slow fsync reaches an objective only as a stall longer than etcd's
    election timeout, which pauses the API's writes for the stall and an
    election (§1). Each is read beside its baseline, and a fsync over
    1 s raises `EtcdDiskStall` (operations.md §8.1), the marker of the
    disk path.
2.  **Steady writers other than etcd** — logs, claims, VolSync's
    movers — **are planned under a tenth of the volume**: 300 IOPS and
    2.4 MB/s, averaged over an hour, and the reading of them is a
    diagnostic (§1).
3.  **Peaks are shaped under the volume's throttle, and the throttle is
    a diagnostic.** OCI's `VolumeThrottledIOs`, which OCI emits for every
    boot volume
    ([Block Volume metrics](https://docs.oracle.com/en-us/iaas/Content/Block/References/volumemetrics-reference.htm)),
    is read beside its baseline, and a peak is shaped to the write rate
    the reproduction below finds safe beside etcd, 12 MB/s. Three things
    set a peak's size: how many images the kubelet pulls at once, how
    many objects an apply creates at once, and the writes of the
    containers in the `blockio` class. The shaping below bounds the
    first two, and rule 5 the third. The rule on Cilium's rolls, below,
    bounds how many control planes one roll puts in a peak together.
4.  **hath's cache I/O is on its own volume**, outside this budget.
5.  **Rule: an application's writes to a claim of `local` run in
    containerd's `blockio` class `etcd-disk-writer`**, which caps
    each container's write bandwidth
    and write operations on every whole disk of a control plane, the
    system disk among them (`components.talos`). The class is on every
    node, and a pod runs in it when it writes to such a claim, whose
    volume is on the disk the node's other writers share, in the thin
    pool beside EPHEMERAL: the pod of every such claim
    (`components.apps.storage`), a database's instance and its restore
    drill (`components.apps.database`), and monitoring's two metrics
    stores and its log store (`components.monitoring`). A claim on a
    node volume or on the NAS is
    a disk of its own and takes none. **A per-node agent that writes to
    the node's system disk through a host path runs in the class too**,
    as a pod on such a claim does: monitoring's log agent, whose
    position and buffer are on the disk etcd shares on a control plane
    (`components.monitoring.logs`). The capped containers that could all
    be placed on one control plane, those held at home left out, times
    the class's rates stay within 12 MB/s and 300 write operations a
    second; planning alone holds that sum, which counts one agent on
    each control plane beside the claims' pods. The class fails open on
    a device that matches nothing and on a rate that does not parse,
    which a live read of a pod's `io.max` catches on the class's first
    apply and nothing catches after. VolSync's movers carry no `blockio`
    class and are uncapped, which is why a claim of `local-clone`, a
    mover's alone, takes none. So are a pod's `emptyDir` and writable
    layer, which the class does not reach; containerd's unpack of a
    pod's image, which is containerd's own write; and the thin pool's own
    writes, which are the kernel's: the zeroing of a chunk first
    written, the copy of one a snapshot or a clone shares, and the
    pool's metadata. Each is an uncapped writer whose effect on etcd is
    a diagnostic (rules 1 and 3), and `EtcdDiskStall` is where it would
    show. The 300 sits below what the volume takes: random 4 KiB
    overwrites at 1,200 a second held etcd within rule 1 beside a probe
    shaped like its log, and 2,400 broke it (Aetf/kluster-ops#78,
    2026-11-21). It stays at 300 because a write into space a file has
    allocated but not written costs more than its own operation (the
    `blockio` class, below).

**What the readings show** (2026-11-17, on the cluster a from-scratch
rebuild brought up):

-   **Steady state**: about 29 write IOPS, 33–37 in the busiest minute,
    and 0.13–0.22 MB/s per control plane, every writer included; a
    write completes in 0.84 ms on average.
-   **The bring-up**, from boot to the end of `k8s-base`'s first apply,
    86 minutes: 3.3–3.7 GB written per control plane in about 100,000
    writes, at 39–52 ms a write on average, with 60–72 requests in
    flight whenever the disk was busy. The images each control plane
    holds come to 0.58–0.71 GB.
-   **etcd's own histogram over the same run**: 4–8 WAL syncs over 1 s
    on each member, one of them over 8 s on each, and heartbeat send
    failures on two of the three. etcd's FAQ names a slow disk,
    "contention among etcd and other applications", as the usual cause
    of the latter.
-   **The disk read as busy for only 63–72 s of those 86 minutes**, so
    it moved 47–57 MB per busy second, about twice the 24 MB/s OCI
    documents for the volume. The volume does deliver that: one writer
    held 51.7 MB/s on it for two minutes (below).
-   **The rebuild of 2026-12-20**, with one pull at a time on each node
    and four operations at a time in the apply (below), from the history
    store at a sample every 5 s: the first apply created Cilium's
    workloads, and all three control planes pulled their images in the
    same seconds. In the minute from 23:50Z the boot volumes of `cp1`,
    `cp2` and `cp3` took 1.33, 1.57 and 1.33 GB, at up to 58 MB/s.
    A write took 7.1 s on `cp2` and 6.4 s on `cp3`, each the mean of the
    same 5 s, and 5.8 s on `cp1` in the 5 s that ended eleven seconds
    later; outside the pulls it took 1 ms. Two WAL syncs on `cp1`, two on
    `cp2` and three on `cp3` took over 1 s, the longest between 4 and 8 s
    on `cp1` and over 8 s on the other two. The API went on taking writes
    for 4 s into the stall of `cp2`. Once the disk of `cp3` stalled with
    it, the API took none for about 13 s, by the log of the apply, and
    etcd changed its leader (Aetf/kluster-ops#1384).

**The cause is the disk path**, established by a controlled
reproduction on one control plane that was not the leader
(Aetf/kluster-ops#785, 2026-11-17). Each load ran for 120 s in a
privileged pod on a directory of EPHEMERAL, the filesystem etcd's
write-ahead log lives on, beside a probe shaped like etcd's log:
2,300-byte writes, each followed by `fdatasync`.

| Load beside the probe | Rate | Probe's `fdatasync`, p99 | etcd's WAL syncs on the member, over 1 s |
| --- | --- | --- | --- |
| None | — | 1.7 ms | 0 |
| One sequential writer | 51.7 MB/s | 325 ms | 0, and 114 over 128 ms |
| Random 4 KiB writes | 2,924 IOPS | 34.9 ms | 0 |
| An image unpack's shape: four writers, buffered, each file synced as it closes | 51.7 MB/s | 15.6 s | 8 |
| The sequential writer held to 12 MB/s | 12.6 MB/s | 1.6 ms | 0 |
| Two cores at 70% CPU, the disk idle | — | 2.4 ms | 0 |

-   **Writes at the volume's full rate stretch etcd's syncs into
    seconds, and a loaded CPU does not.** The unpack-shaped load stalled
    the probe for 15.6 s, the size of the syncs over 8 s that etcd took
    on every member during the bring-up, and the CPU load held the
    probe's p99 at 2.4 ms. The other two members, the controls, took no
    WAL sync over 128 ms in any phase, and no member saw a leader
    change.
-   **The volume's caps**: 51.7 MB/s from one writer, which four
    writers together did not exceed, twice the 24 MB/s OCI documents;
    and 2,924 IOPS, the documented 3,000.
-   **12 MB/s is the rate the volume takes beside etcd**: writes held
    there kept the probe's p99 at 1.6 ms, within rule 1's 10 ms.

**What the shaping is for is the control plane's objective** (§1): it
keeps the control plane usable through the peaks of construction, and
keeps a pod placed on a control plane from slowing the disk under the
API. So does each of the reservation (§1.1), the `blockio` class (rule
5) and hath's cache on a volume of its own (rule 4). Each costs little,
and none is sized again: the class's figures, 12 MB/s and 300 write
operations a second, were set against the probe's p99 within 10 ms, and
they stay as read, as a diagnostic's reading does.

**The shaping** keeps a peak's writes to that rate:

-   **Rule: a control plane's kubelet pulls one image at a time**
    (`maxParallelImagePulls`, `components.talos`). A pull unpacks
    onto the boot volume, and no reading bounds one pull's write rate
    below what one writer drives the volume to, 51.7 MB/s. So N pulls
    at once stay within 12 MB/s only where N × 51.7 ≤ 12, which no N of
    one or more meets (12 / 51.7 = 0.23); the kubelet refuses a bound
    under one, so the bound is one. `image_pull_bound` computes it from
    the two rates, `BOOT_VOLUME_SAFE_WRITE_MBPS` and
    `BOOT_VOLUME_ONE_WRITER_MBPS`, so a reading that moves either moves
    the bound. Unbounded, as Talos leaves the kubelet
    (`maxParallelImagePulls` unset), every image a burst of scheduling
    asks for unpacks at once, which is the load that stalled the probe
    for 15.6 s. What it costs is that a pod's first start waits behind
    the pulls queued ahead of it.
-   **Rule: the deploy chain applies `k8s-base` and `apps` four
    resource operations at a time** (`pulumi up --parallel`, from
    `CLUSTER_APPLY_PARALLEL` in the `env` of `deploy.yml`). The flag
    sets how many step workers the engine runs, each carrying out one
    resource operation at a time (`newStepExecutor`,
    `pkg/resource/deploy/step_executor.go` at 3.283.0), and a
    workload's create holds its worker through the Kubernetes provider's
    await, until its pods are ready, their pulls included
    (declarative/cluster-infra.md §1.2). Unset, it is four times the
    CPUs Go sees, or `PULUMI_PARALLEL` where that is set
    (`defaultParallel`, `pkg/cmd/pulumi/operations/up.go`): 16 on the
    four CPUs of the
    [hosted runner](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
    the chain runs on (framework/ci.md §3), which is what the bring-up
    above was applied at.
-   **Four is chosen, not derived from 12 MB/s.** The pull bound's
    arithmetic counts writers, and an object in flight is not one. Of
    the 321 objects the bring-up's first `up` of `k8s-base` created, 21
    are workloads that run pods; the rest, 75 definitions among them,
    write little beyond their own object in etcd. And with the kubelet
    admitting one pull at a time on a control plane, the objects in
    flight no longer set how many images unpack there at once. What
    they still set is how many workloads start together, their pods
    queued behind that pull and their first writes beside it, and the
    reproduction rated neither. So four is chosen against that `up`:
    at 16, its workloads finished in groups of up to eight within half
    a minute of each other, and four lets fewer start together, while
    more than one keeps each workload's wait for readiness from holding
    every other object behind it. What it costs is a longer first `up`,
    that one having taken 12 minutes under the `Up` step's two-hour
    bound. A reading of what one workload's start writes is what would
    size it.
-   **Rule: Cilium's agent and its Envoy each roll one node at a time**
    (`maxUnavailable: 1` on the DaemonSet of each, `components.cilium`),
    where the chart's default is two. The pull bound holds within a node,
    and pulls on two control planes in the same seconds can stall both
    disks, as the rebuild above reads. One follower that stalls leaves
    two members that sync, and etcd goes on writing; two members leave
    one, and no write lands until a second returns. With three control
    planes and one worker, two nodes at a time puts the agent's image,
    241 MB compressed and 714 MB unpacked at v1.20.4, on two control
    planes together in at least half of all upgrades, by estimate, and
    in every one where the worker pulls as fast as they do. What the rule
    costs is a roll that takes twice as long, and that a node which is
    down stops the roll (operations.md §2.2).
-   **What that rule does not reach.** For the first three an upgrade's
    images go to the nodes ahead of its roll, one node at a time, the
    leader's last and once it has handed the lead over (operations.md §2.2),
    so that the roll pulls nothing.
    -   **The leader's own disk**, where a roll pulls on it. Its stall
        alone pauses the API's writes, for the stall or until another
        member is elected (rule 1).
    -   **The two rolls beside each other.** An upgrade moves the agent's
        image, Envoy's, 75 MB compressed and 220 MB unpacked, and the
        operator's, and the three workloads do not wait for each other.
        So where the roll pulls, two control planes pull in the same
        seconds in most upgrades, by estimate for about as long as one pull
        of Envoy's image takes, and for longer with the operator's pulls
        counted.
    -   **The operator's Deployment**, which can replace both its replicas
        together, 66 MB compressed and 174 MB unpacked on each of two
        nodes.
    -   **A pod that is not ready when the roll starts**, which the
        controller replaces at once, whatever the bound.
    -   **A first install.** At a bring-up or a whole-cluster rebuild
        every node pulls at once.
-   **A pull's writes reach the disk while it runs, a layer at a time.**
    containerd syncs the whole of EPHEMERAL after each layer it unpacks
    (`sync_fs`, which Talos turns on), so that a node which loses power
    right after a pull does not keep a layer with empty files and start
    containers from it. That stays on: a control plane here can be reset at
    any time, and such a layer is used until somebody removes the image by
    hand. The cost is the one that the pull bound is there for, a burst at
    the volume's rate beside etcd, and one pull at a time bounds it to one.
-   **One pull's own rate is beyond the pull bound and the apply's**, and
    its effect on etcd is a diagnostic (rule 1). Buying disk performance,
    or a new boot volume, is the operator's decision once an objective
    rests on a boot volume's speed: a breach of an objective whose cause
    the diagnostics trace to a boot volume, such as quorum lost to a
    stall or a deploy run failed on one; or a workload whose objective
    rests on its disk, such as an application whose claim holds an
    embedded database and binds on a control plane, placed where a boot
    volume serves it.
-   **A worker's pulls are not bounded**: its disk holds no etcd.

**The `blockio` class** holds the writes of each container in it to the
rate rule 5 sets. Kubernetes schedules no disk I/O, so the cap is the runtime's:

-   **What enforces it.** `physical` writes the class file
    `/var/lib/blockio/classes.yaml` on every node and a part of
    containerd's configuration that has containerd load it
    (`blockio_patch`, `components.talos`; declarative/physical.md §2).
    containerd puts a container in the class by its pod's
    `blockio.resources.beta.kubernetes.io/pod` annotation, and `runc`
    writes the class's caps to that container's own `io.max`. On a
    control plane the class caps every whole disk, `/dev/sd[a-z]`: the
    system disk is `sda` only while the kernel finds it first, and the
    control plane holding hath's cache volume has a second disk. Capping
    that one too stays within rule 5, since only a container in the
    class is capped and the cache volume's pod is in none. The pattern
    names no partition, such as `sda4`, which `io.max` refuses. On the
    worker it is empty, so a pod in it starts there uncapped: the
    worker's disk holds no etcd. The kernel throttles a buffered write
    when it is written back, so a pod's page cache does not take it past
    the cap.
-   **Rule: the plan bounds how many containers are capped.** Each
    container gets its own `io.max`, and nothing sets one on a pod's
    group or on `/kubepods`, so a node's figure cannot be divided at
    run time among the writers the scheduler happens to place there.
    The figure holds as the rate per container times every capped
    container that could be placed on one control plane: counted across
    the cluster, since the scheduler may stack them on one node; each
    container of a pod counted, since the pod's annotation caps each;
    containers held at home left out, since they never run on a control
    plane. A writer that would carry the product past the figures lowers
    every container's rate or keeps its data elsewhere.
-   **The rates are 0.8 MB/s and 20 write operations a second per
    container** (`conventions.ETCD_DISK_WRITER`), which 15 containers
    fit. Write operations are capped as well as bandwidth because the
    reproduction's random 4 KiB writes, 2,924 a second at only 11.4
    MB/s, under the bandwidth figure, took the probe's p99 to 34.9 ms,
    past rule 1's 10 ms.
-   **The operations cap bounds a container's data writes, not the
    journal work they cause.** A write into an extent the filesystem
    has allocated but not yet written converts the extent with a
    transaction in XFS's log, which the kernel writes outside the
    container's group and which etcd's `fdatasync` waits on. Fifteen
    containers in the class writing random 4 KiB blocks into such space
    took the member's WAL sync p99 to 15.2 ms, past rule 1; the same
    writers overwriting files they had written first left it at its
    baseline of about 4 ms (Aetf/kluster-ops#78, 2026-11-21, read on a
    follower beside the probe).
-   **What it costs.** A capped writer is slow on a control plane: at 20
    write operations a second a database commits on the order of ten
    transactions a second, and 1 GiB written at 0.8 MB/s takes about 22
    minutes. Talos writes the class file at boot alone, so a change to a
    rate reboots every control plane, one at a time, and a change to the
    class's name reboots every node. The apply is accepted before that, and
    says nothing of it (operations.md §2.7). And `io.max` bounds the
    container's own I/O alone: XFS's log, the container logs containerd
    writes, and the `emptyDir` and writable layer of a pod outside the
    class are not capped. A writer among them that stalls etcd's WAL
    fsync past a second fires `EtcdDiskStall`
    (`components.monitoring.rules`).

**Unguarded:**

-   Nothing but the plan holds the capped containers' rates within the
    figures.
-   A class that fails open is caught by a live read of a pod's
    `io.max` on its first apply, and by nothing after.
-   VolSync's movers are uncapped.
-   Writes into allocated, unwritten space, whose journal work the
    operations cap does not see.

## 2. The deciding factor is egress, not compute

Compute prices in this size class differ by ~$10/mo; egress prices differ by
~$100/mo. The legacy Vultr node quietly provided terabytes of included
transfer, and the legacy cluster leaned on that (hath via EgressGateway,
seeding). Hyperscaler pricing breaks that assumption:

| Provider path                  | Included/free egress | Overage        |
| ------------------------------ | -------------------- | -------------- |
| GCP Premium tier               | 1 GiB/mo             | $0.12/GB       |
| GCP Standard tier              | 200 GiB/mo (per billing account, ALL regions combined) | $0.085/GiB |
| AWS EC2                        | 100 GB/mo (all services/regions combined) | $0.09/GB |
| Hetzner Cloud (US)             | 1–3 TB/mo (CPX11/21/31) | $1/TB      |
| Oracle Cloud                   | 10 TB/mo (per tenancy) | $0.0085/GB   |
| Vultr (legacy baseline)        | 2–5 TB/plan, pooled account-wide, +2 TB free/account | $0.01/GB |

Provider-specific facts (verified 2026-08-22 against official price
pages/APIs; the deep-verification pass re-confirmed every number below
from primary sources — Hetzner's price-adjustment doc, Vultr's live
`api.vultr.com/v2/plans`, GCP's served pricing HTML, AWS's awsstatic
pricing feeds, Oracle's cetools price-list API):

1.  **GCP mixed network tiers are real.** Network tier is set **per access
    config**, not per VM: `--network-tier=STANDARD` for the IPv4 access
    config coexists with IPv6, whose tier "must be PREMIUM (currently only
    one value is supported)". So a dual-stack VM can put all its IPv4
    egress on Standard tier (**200 GiB/mo free per billing account across
    all regions — not per region**; $0.085/GiB after) while only the
    traffic that actually leaves over IPv6 bills at Premium ($0.12/GiB,
    ~no free tier). Since hath (~50–110 GB/mo) is v4-only and
    happy-eyeballs pulls an unpredictable share of HTTP onto v6, the GCP
    bill becomes ~$24 fixed + $0.12 × (v6 share of ~100 GB HTTP) ≈
    **$24–36/mo**. Both static v4 (Standard) and static v6 (Premium) are
    reservable; external IPv6 is free, in-use IPv4 is $3.65/mo. (Prices
    are us-central1; us-east4 runs ~10% higher, unverified.)
2.  **AWS Lightsail is disqualified** despite its bundled 1–3 TB transfer:
    it cannot boot custom images, so no Talos.
3.  **Hetzner US ≠ Hetzner EU.** The famous pricing is EU-only. US
    (Ashburn) has only the CPX/CCX lines, traffic was cut to 1–3 TB in
    Dec 2024, and 2026 brought **two** hikes (2026-04-01, then
    2026-06-15: CPX11 $6.99→$20.49, CPX21 $13.99→$37.49, CPX31
    $24.99→$73.49 — confirmed on Hetzner's own price-adjustment doc,
    ~4× vs early 2026 combined). Existing servers keep old pricing but
    **any rescale re-prices to the new list**.
4.  **Vultr's 4 GB tier is three product lines**: Regular `vc2-2c-4gb`
    $20 (80 GB SSD, 3 TB), High Frequency $24 (128 GB NVMe, 3 TB),
    High Performance `vhp` $24 (100 GB NVMe, **5 TB**). Transfer is
    pooled account-wide with an extra 2 TB/mo free per account; overage
    $0.01/GB. Reserved IPs are **$3/mo flat, attached or not** (the old
    "free while attached" rule is gone from current docs). Custom ISO
    upload free (≤10 GB, 2/account); snapshots $0.05/GB-mo. Compute
    pricing unchanged since the Jan 2023 restructure. One real demerit:
    the **Pulumi provider is a community bridge** (ediri/pulumiverse,
    lagging) — only the Terraform provider is Vultr-official.

### 2.1 Measured traffic (legacy cluster Prometheus, 30d to 2026-08-21)

The legacy VPS NIC moved 1276 GB TX/30d, but decomposed:

| Component | GB/30d | Fate in the new cluster |
| --- | --- | --- |
| ZeroTier tunnel encap (to homelab) | ~780 → **~150–250 steady** | becomes KubeSpan; free inside a bundled-TB plan (Vultr/Oracle), billed on GCP/AWS. Re-measured 2026-08-22 at daily granularity: quiet days are TX 2.5–10 GB / RX 5–14 GB; the 780 was migration one-offs (08-19 alone: 592 GB, the dav initial copy; 08-12: 90 GB; 08-21: 50 GB). Steady-state cross-site ≈ 150–250 GB/mo per direction — and the new design removes the shared-JuiceFS churn component (syncthing cross-site deltas remain, but they're document-sized). Re-measure over a quiet month before any hyperscaler commitment. |
| immich copytest + JuiceFS mount pods | ~500+ | one-off August migration traffic + JuiceFS churn; gone by design |
| traefik (real public HTTP serving) | **~96 TX / ~98 RX** | cloud node Envoy |
| hath (recent pod rate ~3.6 GB/day) | **~50–110 TX** | cloud node (stable IP) |

**Steady-state true public egress ≈ 150–220 GB/mo.** Design rules
(reflected in architecture.md §3.4):

-   **Bulk-egress workloads (qbittorrent/seeding) are held at the home
    site by the egress they declare and egress directly via the home
    uplink** (declarative/workloads.md §1), never
    through a metered cloud path. **A roaming device's sync crosses
    one, by the operator's ruling**: no syncthing replica runs in
    the cloud, and the balancer's peer port reaches the NAS instance on
    the worker, so a device away from home syncs across the cloud's
    metered egress, inside the 10 TB allowance (migration.md §2, Wave
    A2).
-   **hath is the only workload requiring a stable public IP** (inbound port
    and outbound on the same IP; the dedicated-VIP pattern,
    architecture.md §3.2). Its ~50–110 GB/mo fits trivially inside the
    10 TB allowance, and its 50 GB cache rides a 55 GB block volume on
    the same node the VIP does (§3.2).

## 3. Provider comparison (cloud worker, dual-stack, Talos)

Monthly cost = instance + boot disk + IPv4 + egress at three traffic points.
Instance prices are 1-year committed/reserved where available (3-year rates
are ~30% lower still; defer committing until the design has run for a few
months).

| | GCP e2-medium (mixed tier) | AWS t4g.medium | Hetzner CPX21 (US) | Vultr 4 GB | Oracle A1.Flex (free) |
| --- | --- | --- | --- | --- | --- |
| Specs | 2 shared vCPU / 4 GB | 2 vCPU ARM / 4 GB | 3 vCPU / 4 GB | 2 vCPU / 4 GB | ARM, 2 OCPU / 12 GB, in every tenancy |
| Instance (1y commit) | $15.41 (3y: $11.01) | $15.40 (1y RI no-upfront) | $37.49 (no commit) | $20 vc2 / $24 vhp-5TB (no commit) | $0 |
| Boot disk 50 GB | $5.00 (pd-balanced $0.10/GiB) | $4.00 (gp3 $0.08/GB) | included (80 GB) | included (80–100 GB) | free (within 200 GB boot+block allowance, home region) |
| Public IPv4 | $3.65 ($0.005/hr) | $3.65 ($0.005/hr, idle same) | $0.60 | included | $0 (reserved & idle also $0; 50/region limit) |
| Fixed subtotal | **$24.06** | **$23.05** | **~$38.09** | **$20–24** | **$0** |
| @ 220 GB egress (steady state, §2.1) | $24.06 + $0.12 × v6-share ≈ **$24–36** | ~$33.85 | $38.09 | $20–24 | $0 (10 TB incl.) |
| KubeSpan inter-node TX (~150–250 GB/mo steady, 600 GB/day spikes) | metered on v4 Standard — competes with public traffic for the 200 GB allowance | metered $0.09/GB ⇒ +$15–25 steady, spikes billed | included | included (2–3 TB pool) | included |
| Talos support | image upload | AMI upload | no ISO — rescue-mode dd / packer snapshot | **native custom ISO** | custom image (.oci qcow2), official guide |
| Dual-stack, stable IPs | static v4 (Standard) + v6 (Premium) reservable | EIP + stable v6 | primary IPs detachable, v6 /64 free | reserved IPs (v4 + v6) | reserved v4; v6 on dual-stack VCN |
| Additional IP (VIP fallback) | static IP + alias/forwarding rules | EIP re-assignable | floating v4 $3.50 / v6 $1.50 | reserved IP | reserved public IP |
| Risk notes | v6-share billing unpredictable; CUD lock-in | KubeSpan metering kills it | 2 hikes in 18 mo; US traffic cut to 1–2 TB | legacy incumbent; pricing stable through 2024–2026 | **platform risk**: capacity hunts, 2026 free-tier halving (to 2 OCPU/12 GB, in every tenancy), reports of account purges; PAYG conversion mitigates |

The KubeSpan row matters more for its *variance* than its magnitude:
steady-state cross-site TX is ~150–250 GB/mo (re-measured 2026-08-22,
§2.1), which on AWS adds ~$15–25/mo and on GCP eats most of the
Standard-tier free allowance — but single migration/repair days have hit
600 GB, and on a metered provider every future data move, restore drill,
or resync becomes a billing decision. A bundled multi-TB pool (Vultr,
Oracle) makes cross-site traffic architecturally free, so the design
never has to think about it.

### 3.1 Decision (2026-08-22): OCI selected

Post-hike landscape at measured traffic (220 GB public + ~150–250 GB
KubeSpan TX steady state, with multi-hundred-GB spike days):

-   **Hetzner CPX21 US $38/mo**: no longer competitive; also no native
    ISO and a worrying pricing trend. Dropped.
-   **AWS**: ~$34 + ~$15–25 KubeSpan metering + billed spikes ≈ $50+.
    Dropped.
-   **GCP mixed-tier**: base $24, but public v4 + KubeSpan together
    overflow the 200 GB Standard allowance and v6 share bills at Premium
    — realistically $35–45 and unpredictable. Dropped as primary.
-   **Vultr 4 GB (~$24/mo)**: bundled 2–3 TB covers public + KubeSpan
    traffic with headroom; native ISO Talos install; mature
    pulumi/terraform provider; and it is the *legacy incumbent* — the
    original "$30 baseline to beat" is beaten by simply right-sizing the
    plan on the same provider, with zero provider-migration risk.
-   **Oracle A1.Flex under PAYG (free, 10 TB egress)**: the risk profile
    changes materially once the tenancy is converted to Pay-As-You-Go
    with a card on file (one-time $100 verification hold, refunded),
    *while still paying $0* for Always-Free-shaped usage:
    -   **The A1 allowance is the same in every tenancy, PAYG
        included.** Oracle's Always Free page reads: "All tenancies get
        the first 1,500 OCPU hours and 9,000 GB hours per month for free
        for VM instances using the VM.Standard.A1.Flex shape"
        ([Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)).
        That is about 2 OCPU / 12 GB always on, and the page draws no
        line between free and paid tenancies for A1. PAYG is billed (not
        killed) beyond it, and the fleet runs beyond it (§3.2, the
        node-shape math).
    -   PAYG tenancies are **exempt from the idle-reclaim policy** (the
        documented 7-day/95th-percentile-CPU rule targets Always Free
        accounts).
    -   The reported no-warning account purges cluster heavily on
        free-only tenancies; a paying account has normal customer
        standing.
    -   The failure mode inverts: on a limits change, a PAYG tenancy gets
        **billed instead of killed** — a survivable surprise, bounded by
        billing alerts, versus a terminated node.
    -   PAYG also opens *paid headroom on the same node*: extra A1 OCPUs/
        RAM and block storage beyond the free 200 GB are metered cheaply
        if ever needed.
    -   Residual risks that don't go away: A1 **capacity hunts apply at
        (re)creation time** (a running instance is safe; replacing it in
        a full region may take days), Oracle's demonstrated appetite for
        unilateral term changes, and ARM-only (fine for Talos and
        everything in the current workload set; hath is Java, syncthing
        Go — both multi-arch).

**Decided: OCI A1.Flex under PAYG, as the 3-node combined pool of §1.**
The deciding observations: (a) the §4.4 analysis shows cloud-node cost
is dictated by the fixed platform floor, which cheap 8 GB A1 shapes simply
delete as a concern; (b) A1 billing's fungibility turns the free/cheap
allowance into *three* nodes — buying CP HA and ingress HA that no paid
single-instance alternative offers at any similar price (§3.2); (c)
this cluster's Tier-0 posture (§5: everything declarative, a rebuild
the drill program covers, backups off-provider) is precisely the design
that makes OCI's platform risk survivable: the loss of the whole
tenancy is answered by Tier 0's cold standby, a single-node control
plane on the homelab host, until the cloud pool is rebuilt (§5).

### 3.2 OCI deep dive: commercial model, service landscape, gotchas

Verified 2026-08-22 against Oracle's price-list API (cetools, the cost
estimator's backend, data stamped 2026-08-14), the billing guide, the
July 2026 Pillar SLA document, and the Always Free docs. Uniform list
pricing across all commercial regions (no US exception found).

**Commercial model — PAYG is the only sensible one at this scale.** The
alternatives are commit models: Annual Universal Credits (12-month
prepaid pool, unused credits forfeited, discount schedule not public)
and Monthly Flex (subject to Oracle approval). The old startup-credit
program no longer exists on the official page. PAYG specifics:

-   Billed monthly in arrears; $100 one-time card authorization at
    upgrade; the $300/30-day trial credit survives conversion.
-   **Support is included** in service fees on PAYG (no 3–10%-of-spend
    surcharge like other clouds); Always-Free-only tenancies get no
    ticket support.
-   **Paid usage carries financially-backed SLAs** (compute single
    instance: 99.9% monthly uptime → 100% credit below it; Object
    Storage 99.9%); Always Free resources explicitly carry **no SLA**.
    One more concrete thing the $0-but-PAYG posture buys.
-   **There is no hard spending cap.** Budgets are alerts only,
    evaluated every ~24 h. The real guardrails are resource-side:
    **compartment quotas + service limits** pinning creatable shapes to
    the envelope the design is budgeted against, plus budget alerts.
    Accept this consciously — "billed, not killed" means the bill is the
    failure mode. The quotas
    bound A1 twice, per availability domain and per region, and both
    hold exactly the fleet: one node's worth per AD, the fleet putting
    one node in each (§5), and the fleet's worth across the region. A
    replacement is launched only once the node it replaces is
    terminated (operations.md §3.1), so the cloud refuses a node beyond
    the fleet, a replacement launched beside the node it replaces among
    them, whoever asks for it. The guardrails
    component (`components/cloud/guardrails.py`) holds the numbers and
    their reasons, and its tests hold them against the fleet's declaration.

**Free-envelope facts that matter to this architecture** (beyond the A1
shape itself):

-   Public IPv4: $0, including reserved *and idle* (50/region limit).
    IPv6: **/56 GUA per VCN**, $0. VCN/IGW/NAT/service gateway/S2S VPN:
    all $0. In-region transfer (node ↔ Object Storage): $0.
-   Block storage: **200 GB total (boot + block, home region)** free +
    5 volume backups. Beyond: $0.0255/GB-mo (+$0.017 at Balanced VPU).
    **The tenancy's footprint exceeds this by design**: OCI's minimum
    boot volume is 50 GB, so three A1 boots + the state-backend micro's
    boot + the one attached volume (55 GB, for hath's 50 GB cache) =
    **255 GB**, i.e. ~$1.40/mo at VPU 0. Accepted rather than designed
    around — folding the cache into a boot volume would cost it the
    independent-volume boundary storage.md §3.3 relies on.
-   **Bastion service: free** — an out-of-band SSH path to the node
    when the cluster/KubeSpan is down. Vault software keys + secrets:
    free. NLB ×1 + 10 Mbps flexible LB ×1: free (unused by the Cilium
    design, but there).
-   **OCIR** (container registry): billed as Object Storage (first
    10 GB free) — a natural same-region home for the images the cloud
    nodes pull.
-   Monitoring/Notifications free tiers are huge (500M datapoints/mo,
    1M HTTPS deliveries) — good for an **out-of-band alert channel**
    (MQL, not PromQL; no substitute for VictoriaMetrics).
-   Email Delivery: 3,000 mails/mo free via port 587 (approved-sender
    setup required); **outbound port 25 is tenancy-blocked by default**.

**Paid rates around the free envelope** (for headroom math): A1
$0.01/OCPU-h + $0.0015/GB-h; preemptible capacity is a flat −50%;
E4 $0.025/OCPU-h. Egress beyond 10 TB: $0.0085/GB (NA). **Compute
capacity reservations exist** (unused capacity bills at 85%) — a priced
hedge against the A1 re-creation capacity hunt at worst-case ~$61/mo
for the fleet's 6 OCPU / 24 GB; not recommended (the capacity hold
below already answers the hunt: a replacement is the only node ever
created, while two serve), but it exists if OCI ever becomes
load-bearing.

**The node-shape math (accepted posture: "we always pay something",
budget $50/mo).** A1 billing is *fungible*: OCPU-hours and GB-hours
accrue per tenancy across all A1 instances, the free 1,500 OCPU-hours
and 9,000 GB-hours subtracted from the totals — shapes are freely
splittable across nodes. At 744 h, the longest month, the marginal
prices are **$7.44 per always-on OCPU** and **$1.116 per always-on
GB**, and the allowance covers about 2 OCPU and 12 GB always on. Each
month below includes the block storage past 200 GB, $1.40:

| Shape | Total | OCPU past the allowance | Memory past the allowance | Month |
| --- | --- | --- | --- | --- |
| **3 × (2 OCPU / 8 GB)** — as designed | 6 OCPU / 24 GB | $29.64 | $13.28 | **≈ $44.3** |
| 3 × (2 OCPU / 6 GB) | 6 OCPU / 18 GB | $29.64 | $6.59 | ≈ $37.6 |
| 3 × (1 OCPU / 8 GB) | 3 OCPU / 24 GB | $7.32 | $13.28 | ≈ $22.0 |

One OCPU a node is below Talos's control-plane minimum and does not
carry a burst of creates (§1). Six GB a node would halve the ~4 GB that
§1 leaves each node for workloads. The budget alert
(`components/cloud/guardrails.py`) is set at $50: the designed month
rounded up, the remainder being room for what a month adds beyond the
fleet as declared, egress and request counts among them.

What the three-way split buys over one big node — each a standing
benefit, so the ~2× platform-floor overhead (3 × ~1.5 GiB instead of 1)
and two more Talos nodes to patch pass the §4.4 standing-rent test:

-   **Control-plane HA** (etcd quorum, architecture.md §1.1) and
    **public-ingress HA** (all nodes behind the free NLB) in one move.
-   **Maintenance without downtime of anything** — drain/upgrade one
    node while two serve; quorum holds at 2/3.
-   **A continuous capacity hold**: the practical mitigation for the A1
    re-creation hunt is never needing to create more than one node at
    once; losing one leaves quorum and ingress up while the replacement
    hunts for capacity.

**Gotchas registry**: new-tenancy service limits are low and free-tier
limit increases are often refused (PAYG requests go through); Always
Free resources are mostly home-region-locked and the home region is
immutable at signup; the A1 free allowance is measured in OCPU-hours
(1,500/mo in every tenancy, §3.1), so a
deleted-and-recreated instance burns the same pool; watch the
31/90-day minimum-retention rules if Object Storage IA/Archive tiers
ever get used.

## 4. Homelab node(s)

The Homelab side runs on the existing physical server under libvirt
(pulumi-libvirt; the VM's concrete disk/network/GPU shape is
physical/homelab-host.md). Sizing is
derived from a host inventory, not guessed.

### 4.1 Host inventory (measured 2026-08-22, Aetf-Arch-Homelab)

**Hardware**: i9-12900KS (16C/24T) with its UHD 770 iGPU, an Arc A380
discrete GPU (added 2026-10-18), **128 GiB RAM** (125 GiB usable;
from 2026-11-24, four DDR5 memory modules, the most the board takes),
and storage on two NVMe disks and the JBOD — this host *is*
the NAS.

**Storage** (read 2026-11-17), with what each is for in the new
cluster:

-   **The root btrfs**, on the main partition of a Samsung 980
    (500 GB, DRAM-less), beside the EFI partition and swap; 216 GiB
    free. It holds the host's own system and Home Assistant's disk image,
    and nothing of the worker's. Every other writer on the host shares the
    disk (builds, image pulls, block-group relocation), and a DRAM-less
    drive's write latency climbs under that load, so the worker's disks and
    the legacy cluster's latency-sensitive state sit on `fast` instead.
-   **`fast`**, a single-disk ZFS pool on an 860 GiB partition of a
    Samsung PM983 (960 GB, with DRAM and power-loss protection). The
    rest of that disk is a cache device (L2ARC) for `nas`. The pool's
    datasets `fast/etcd`, the legacy server's embedded etcd, and
    `fast/storage`, the legacy cluster's `local-path` volumes, serve the
    legacy cluster until Wave F. **The new cluster has both the worker's
    disks on it**: sparse raw files in the dataset `fast/kluster`, which
    reserves their whole length (physical/homelab-host.md §1). The system
    disk holds every system partition Talos makes, EPHEMERAL carrying the
    worker's container images, its logs, its agents' buffers and its pods'
    `emptyDir`s, which §4.2 sizes the file by. The pool disk holds every
    claim of `local` on the worker (storage.md §3.4). Until
    Wave F they share the PM983 with the legacy etcd and the legacy
    claims, and nothing on the host meters one against the other: ZFS
    issues the writes from its own threads, so no I/O weight reaches
    them. A legacy claim bound for the worker is copied from it onto
    `nas` at its move (migration.md §3).
-   **`nas`**, a ZFS pool of eight HDDs in the JBOD, in two raidz2
    groups of four disks, one of 16 TB disks and one of 14 TB. For the
    new cluster it is the bulk tier: media, photo originals and the
    other fixed assets, served to the worker over NFS on the host leg
    (physical/homelab-host.md §5), and never a database
    (declarative/workloads.md §2).

**Stays on the host** (never enters the cluster):

| What | Why it stays | RAM budget |
| --- | --- | --- |
| ZFS + NFS + Samba serving | the NAS role; the cluster consumes it | ZFS ARC (in-RAM read cache) ≥4 GiB and at most 32 GiB (`zfs_arc_max`, aconfmgr's `nas` role; Aetf/kluster-ops#948), the share of the host that gives way first (§4.2) |
| HAOS libvirt VM (2 vCPU / 4 GiB, PCIe USB3 + Wi-Fi/BT passthrough) | home automation must survive cluster outages; architecture.md §6.8 | 4 GiB |
| AdGuard alice/bob run as nspawn containers **on the UDM**, not here; the `dns` stack writes both instances (declarative/dns.md §3) | LAN DNS lives on the gateway and must survive cluster (and this host's) outages | ~0 |
| The *legacy* Pulumi state-backend Postgres (podman) — serves kluster-code until decommission; the new cluster's backend lives on an OCI micro (framework/ci.md §1) | a state backend cannot live inside the cluster it manages | ~0.2 GiB (until Wave F) |
| zerotier, sshd, apcupsd, smartd, syslog-ng, the node exporter and its kernel-log counter, small relays, Claude sessions | host plumbing / management path. The exporter is what the cluster reads the host through, and the counter gives it the kernel's own faults (physical/homelab-host.md §4, §7). The relays: `samsung-tv`, between Home Assistant and a television on the Default LAN, neither end the cluster's; and the **heard relay** of the `jellyfin-discovery` row, a unit whose `socat` hears discovery broadcasts on each home VLAN and sends each as a unicast to the row's port at the media VIP. The row, a `Heard` side of its `Port`, is its declaration, and the host belongs to no stack, so the unit copies the row's port, group and VIP by hand, and each window's verification holds the copy | ~1.5 GiB |
| thread-dashboard | operator ruling: its HomeKit names need multicast on the IoT bridge, which no pod has. Its name is a device row at `lan-gw`, served through a device relay on the worker that reaches the host's leg on the cluster VLAN | 35 MB |
| dmarc-check timer (claude-driven DMARC triage) | uses the host's claude credentials (an in-cluster CronJob would need the API key sealed); revisit after cluster stabilization — a different approach may supersede it | ~0 |

**Moves into the cluster**: everything currently in legacy k3s on this
host (requests 12.5 GiB, actual ~16 GiB including k3s overhead:
immich+CNPG, jellyfin+Shoko, prometheus+grafana, syncthing-nas, hath is
cloud-bound, …) **plus the natives that only stayed out for platform
reasons**: qbittorrent-nox (blocked on IPv6, solved by architecture.md
§3.5) with seedwatch alongside it (it drives the qbittorrent API and
reads NAS hardlink counts — both reachable in-cluster). distccd is
retired or containerized opportunistically.

**GPU**: the worker holds the Arc A380, passed through to its domain by
VFIO (`0000:03:00.0`, alone in its `iommu_group`), and the Intel device
plugin in the guest offers it to pods. The card's HDMI audio function
stays with the host, and so does the UHD 770 iGPU, its BIOS primary
display, which the legacy cluster's own device plugin offers until that
cluster's GPU workloads have moved. Without the A380 the fallback is CPU
transcode at reduced quality-of-life. physical/homelab-host.md §3 has
both devices, the reasons, and what the host owes the passthrough.

**The worker's memory is pinned on the host.** A domain that holds a PCI
hostdev has all its memory locked when it starts, so the worker takes its
whole 64 GiB from the host for as long as it runs, whatever its guest
uses, and no memory the guest frees returns to the host.

### 4.2 VM sizing

-   **Worker VM** (pure worker — the control plane lives cloud-side,
    architecture.md §1.1): **16 vCPU and 64 GiB**, on local NVMe.
    The memory is what the applications and the CI runners of the
    neighboring project come to together, with room for what is not yet
    sized. The applications come to about 16 GiB with every peak at
    once, against requests of about 5.4 GiB (rfc-008 §6.1's 4.9, with
    monitoring at the 1.2 GiB §4.4 plans rather than 0.7): requests are
    sized from what each application runs at, and the peaks are the
    maxima the legacy cluster read, a reference for each limit rather
    than the limit (migration.md §0 rule 7). Two of them understate
    their application: a backlog of immich's media jobs killed its
    legacy server at a limit of 4 GiB, so the server's limit is 12 GiB,
    and no reading shows where the growth of qbittorrent's memory ends.
    With both at their limits, every peak at once comes to about 25 GiB.
    Two runners at their limits come to 12 GiB more, which leaves about
    27 GiB to spare. The 16 vCPU are two thirds of the host's 24
    hardware threads, and unpinned: they are host threads like any
    other, so what the worker leaves idle the host's own work uses. Two
    runners at their limits take half of them.

    **On a full worker the household comes first, and the CI runners take
    what it leaves**, by the weight of each pod's CPU request, which is how
    the kernel divides a node whose pods want more than there is. A runner
    requests 500m, an eighth of the 4 CPUs a job uses, so two weigh 40
    where the other pods of the worker weigh 116 together (their requests on
    2026-12-31; the kubelet's formula, `getCPUWeight` in
    `pkg/kubelet/cm/cgroup_manager_linux.go`, v1.36.3). A weight is a whole
    number and moves in steps: a request up to 28m weighs 1, as none at all
    does, from 29m 2, and from 54m to 79m 3. What each has when every pod
    there takes its whole share:

    | Pod | Request | Weight | Its share of the 16 CPUs |
    | --- | --- | --- | --- |
    | Envoy, the front door | 60m | 3 | 0.31 |
    | Authelia, the portal | 60m | 3 | 0.31 |
    | jellyfin | 85m | 4 | 0.41 |
    | A runner | 500m | 20 | 2.1 |

    -   **Envoy** has used up to 0.22 CPU there, its highest two-minute rate
        over the seven days to that date.
    -   **The portal** needs its share for the password it verifies, about
        0.23 s of a CPU at most where one comes alone, which is then done in
        0.75 s, within the second a sign-in is owed
        (declarative/workloads.md §1). At a request of 10m it would take
        over 2 s.
    -   **A runner** still takes all it can use while CPU is idle, since a
        weight divides only what is short. How many run at once is held by
        the scale set's maximum, and by no request.

    **The host keeps 61 GiB beside it.** Home Assistant's machine and the
    host's services take about 10, and the ZFS cache gives way to a floor
    of 4, since it shrinks under memory pressure, which no other tenant
    can. That leaves the operator's builds and test runs 47 GiB.
    `gate-run` starts commands of the gate in it as long as 4 GiB stay
    free beside what they may take, so three at their bound of 11 GiB
    each (`kluster.scripts.gate_run.HEAVY_GIB`) leave 14 for a build that
    starts after them. With two such commands alone, the cache holds 29
    of its 32 GiB ceiling. What is left of the legacy cluster until the decommission,
    3.8 GiB with no job running on it (read 2026-12-25), comes out of the
    same 47.

    **No wave changes the worker's size**, and none waits on memory
    the legacy cluster frees (migration.md §0 rule 4). The board
    is at its maximum, so where the worker's requests or peaks, as
    monitoring reads them, depart from the sizing above, the answer is
    tighter limits or a larger worker out of the host's share, and the
    choice is the operator's. Beyond 64 GiB each GiB comes out of the
    operator's own work, for memory no workload has asked for.
    Changing the size is an edit to `HOMELAB_MEMORY_GIB` or
    `HOMELAB_VCPUS` in `kluster.conventions.homelab` and an apply of
    `physical`, which replaces the domain: the node restarts, and its
    disks, resources of their own, survive. The pods on the node stop
    with it, so a resize is made in a window drained for it
    (operations.md §3.2).
-   **Addressing**: the worker sits on the **dedicated cluster VLAN**
    (id 7, `192.168.70.0/24`) rather than the host's untagged server
    LAN, at the static address **`192.168.70.10`** — the network shape
    and the reasons for it are physical/homelab-host.md §2.
-   **System disk**: **40 GiB** (`HOMELAB_DISK_GIB`), a sparse file on
    `fast` (concrete shape — raw, in a ZFS dataset, virtio-blk —
    physical/homelab-host.md §1). Its EPHEMERAL carries the
    images, the logs, the agents' buffers and the pods' `emptyDir`s. The
    claims are on the pool disk (§4.1), and a cache that runs to
    gigabytes, such as jellyfin's, is a volume there too. No etcd runs on
    this VM, so what binds its disk is ordinary workload I/O.

    **Rule: EPHEMERAL is sized so that its tenants at their peak stay
    under 85 % of its filesystem**: the images, one rollout's images beside
    the ones they supersede, the logs at the kubelet's rotation bound, the
    agents' buffers at theirs, the `emptyDir`s and the containers' writable
    layers, and what the filesystem holds back for itself. A rollout is
    every image that one release moves. 85 % is where the kubelet collects
    images, and on this node where it starts to evict too, since
    `imagefs.available` is 15 % and the images and the pods' files share
    one filesystem. There the node also reports `DiskPressure`, and takes
    no new pod for five minutes.
    Images superseded by earlier rollouts are no tenant: at that line the
    kubelet deletes every image no container uses before it evicts a pod
    ([`eviction_manager.go`, v1.36](https://github.com/kubernetes/kubernetes/blob/v1.36.0/pkg/kubelet/eviction/eviction_manager.go#L473)).

    | What EPHEMERAL holds at its peak | GiB | Basis |
    | --- | --- | --- |
    | Images | 16.6 | 9.9 on the worker, superseded ones included (the kubelet, 2026-12-20), and 6.7 for the images Waves C and D add to that reading: immich's server, machine learning, database and Redis exporter, jellyfin, shoko, qbittorrent and seedwatch. Those are the pinned layers unpacked, 2.7 times what their registries count, since Talos has containerd keep no layer it has unpacked |
    | One rollout's images | 3.5 | the largest, a release of immich, which moves its server and its machine learning together |
    | A pull under way | 0.6 | the compressed layers of immich's machine learning, which containerd keeps until the pull ends; the kubelet pulls one image at a time |
    | Logs | 3.5 | the kubelet's rotation, which keeps five files of `10Mi` for each container, over about 70 containers; 54 of them held under 0.1 GiB (2026-12-13) |
    | The log agent's buffer | 1.0 | its bound, `BUFFER_GIB` in `kluster.components.monitoring.logs`, reached only while the log store is away |
    | vmagent's queues | 2.0 | 1 GiB for each of its two remote writes, the operator's default, in an `emptyDir` on the node it runs on, reached only while a metrics store is away |
    | The kubelet's own image | 0.2 | Talos pulls it into a containerd namespace of its own, which the kubelet's image figure leaves out |
    | Other `emptyDir`s and writable layers | 0.5 | 0.3 read on 2026-12-20 |
    | The filesystem's own | 0.7 | what XFS holds back for its own trees, about 2 % |
    | **Together** | **28.6** | |

    **EPHEMERAL's filesystem is the disk less 4.1 GiB, at any length**: the
    image's boot partitions, for UEFI and for BIOS alike, META, and the
    filesystem's log. Talos deletes the boot partitions the machine does
    not start from
    ([`CleanupBootloader`, v1.13.9](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/runtime/v1alpha1/bootloader/bootloader.go#L104))
    and puts STATE in their gap, the smallest that holds it
    ([`AllocatePartition`, v2.0.30](https://github.com/siderolabs/go-blockdevice/blob/v2.0.30/partitioning/gpt/gpt.go#L404)),
    so EPHEMERAL gets none of that room. On a disk of 60 GiB that gives the
    55.93 GiB the kubelet read (2026-12-20). On 40 GiB it leaves 35.9 GiB,
    whose 85 % is 30.5, and the peak stands at 80 %.

    The file's length is bounded by what the dataset can reserve of
    `fast` for both disks in full, and physical/homelab-host.md §1 states
    how a growth is made.
-   **Optional second worker VM** (2–4 vCPU / 8 GB): **not in the
    initial build**, deferred with criteria in §4.3. It waits on a use
    case (§4.3). The design must not assume it exists.

### 4.3 One big VM, and the deferred second worker

Decided 2026-08-22 (was an open question): a single large VM. On one
physical host, multiple VMs add no real fault isolation, but each costs a
fixed overhead (kubelet + Cilium + OS ≈ 1 GiB per node). Against the
host's 125 GiB that overhead is small, and the argument does not rest
on its size: it is a cost that buys nothing, since a second VM on the
same machine fails with the first. That argument settles the shape of
the initial build — one big VM, not N small ones — and it also sets the
terms on which a second one could ever join, which is the question a
reader arrives here with.

**The second worker VM is deferred**, at the §4.2 sizing
(2–4 vCPU / 8 GB):

-   **Trigger**: one of the two use cases below is real. Memory does
    not stand in the way: the 8 GB comes out of the share the host
    keeps beside the worker (§4.2), and where it squeezes,
    the ZFS cache is what gives way.
-   **What it buys** — the two use cases that survive the
    no-fault-isolation argument: **same-site storage replicas**, which
    is the standing precondition for Longhorn replica=2
    (storage.md §3.2), and **draining the homelab worker** without
    evicting its workloads out of the site.
-   **What it does not buy**: survival of the physical host. Two VMs
    share one machine, one NVMe, one power feed — replicas across them
    are availability during planned work, not durability. Durability is
    Tier 0 either way: declarative rebuild plus backups (§5).
-   **Consequence for the design**: nothing may assume it exists. A
    feature that only works with two homelab workers is itself a
    deferred item with criteria, not a plan.

### 4.4 Infrastructure tax, measured, and the economy program

The "how much of the machine is control plane / infra?" question,
answered with `kubectl top` on the legacy cluster (2026-08-22), of
~16 GiB in use on the homelab node:

| Infra component | Measured | Fate in the new cluster |
| --- | --- | --- |
| k3s server + containerd (host procs) | ~1.7 GiB | CP moved cloud-side; the homelab VM keeps only kubelet+containerd (~0.5 GiB). The CP cost re-appears as ~2–2.5 GiB × 3 on the cloud nodes — paid out of OCI RAM, not out of the homelab host |
| Monitoring (prometheus 948 Mi, grafana 428 Mi, exporters/operator/alertmanager ~200 Mi) | ~1.6 GiB | **switch to VictoriaMetrics** (vmsingle + vmagent + vmalert): PromQL-compatible; grafana stays. Planned at 1.2 GiB of requests at the home site, the sum of the component's rows (`components/monitoring/memory.py`) but for the lines of their own below, the recent store's 528 Mi the largest of them. metrics-server, which the monitoring component installs beside it, is counted in the kube-system row below |
| Monitoring's history store (none on the legacy cluster) | — | **a line of its own**, the second vmsingle that keeps the comparison's series for two years (declarative/cluster-infra.md §1 item 6): a 150 Mi request beside monitoring's line. Derived from the recent store's 225 Mi at 171,229 series, read 2026-11-17: the history holds 5,000–6,000 of them, so what it takes is the process's floor rather than its series' |
| Monitoring's log store (none on the legacy cluster) | — | **a line of its own**, the `VLSingle` that keeps the lines it is sent for 31 days (declarative/cluster-infra.md §1 item 6): a 64 Mi request beside monitoring's line and the history store's 150 Mi, what it ran at once the agents' backlog was in, read 2026-12-12. Its caches are bounded at 307 Mi by a flag of their own rather than at a share of its limit, so its 1 GiB limit leaves the rest to a burst of lines, such as that backlog, which killed it under a 512 Mi limit |
| Monitoring's log agents (none on the legacy cluster) | — | **a line of its own**, the `vlagent` on every node that sends the log store each line its node's containers and its kernel write: a 48 Mi request on each node, the worker's one of them at the home site. Its own memory had a median of 23.4 Mi over the 24 hours to 2026-12-25 14:10Z, the highest of its pods, and the request is about twice that, since what it holds while it sends a backlog is unread |
| Shared-JuiceFS stack (CSI ×5, redis, 4 mount pods) | ~1.0 GiB | gone by design: no CSI driver, no shared metadata store, and no workload mounts JuiceFS (storage.md §6). A workload admitted later brings its own sidecar mount, **budgeted honestly at 0.5–1 GiB requests** — root cause (b) of the legacy instability was starving exactly this process |
| Everything else in kube-system (coredns, metrics-server, cert-manager, sealed-secrets, nfd, local-path, reloader) | ~0.45 GiB | kept as-is — **sealed-secrets stays** (the secret-management model is unchanged from kluster-code); only the JuiceFS dashboard is dropped, and local-path, whose place `TopoLVM` takes (declarative/cluster-infra.md §1 item 13) |
| CNPG operator + traefik | ~0.3 GiB | CNPG stays; traefik → the two Envoy gateways (similar) |
| **Total** | **~5 GiB (~30%)** | **projected ~4.15 GiB** |

**How a container's figures are sized.** A memory request is what the
container runs at: its anonymous memory as the kubelet reports it,
rounded up (workloads.md §1), and for vmsingle and Grafana, which shape
their own memory, what they run at once shaped. The working set
`kubectl top` reports also counts the page cache a container has read
or written, which the kernel reclaims ahead of anonymous memory, so it
overstates what the container needs. A memory limit is the peak the
container is allowed, which also bounds that cache, since the kernel
reclaims it as a container nears its limit, all but the pages on their
way to the disk. For those it would kill a container that writes faster
than its disk, so the kubelet slows each container from a threshold
under its limit, its request and nine tenths of what lies between the
two (declarative/physical.md §2). Where a container's own memory stays
above its threshold, the kernel all but stops it for as long as it does,
and does not kill it, so a limit is set with that memory's peak under
the threshold. The limits are not planned
against the rows above: a limit bounds a peak, the peaks do not fall
together, and the home site's ceiling is rfc-008 §6.1's. A CPU request
is the container's p99 five-minute rate over 24 hours, the highest of
its pods, rounded up to a multiple of 5m and at no less than 10m; its
limit is above that reading's peak. A CPU limit is read against the
share of the container's CFS periods the kernel throttled
(`container_cpu_cfs_throttled_periods_total` over
`container_cpu_cfs_periods_total`), not against its five-minute rate,
which averages away the bursts a limit cuts: at a 200m limit the
portal's five-minute rate peaked at 0.046 cores while 9 % of its
periods were throttled (2026-12-03). A reading is taken under the
limits in force across its whole window, as
`kube_pod_container_resource_limits` reads them, and states them; a
window across which a limit changed is cut at the change. A reading ran
into its memory limit where its working set peaked within 5 % of it or
reached the kubelet's threshold under it, or the container was killed
for memory, and into its CPU limit where its five-minute rate peaked
within 5 % of it or the kernel throttled 5 % or more of its CFS
periods: such a peak shows where the limit was, not what the container
needed (declarative/workloads.md §1). The threshold can lie further
under a memory limit than those 5 %, and a working set that peaked
between the two was slowed on its way, so a limit that stands over such
a reading says in its reason (`Measured.ran_into_memory_limit`,
`kluster.lib.k8s`) whether it was page cache or the container's own
memory that passed the threshold. A figure no reading covers, such as
the CPU of a job whose run spans fewer than two of the 30-second
scrapes, which a rate needs, or the memory of the stores' restore steps, is an estimate,
and the declaration says so beside it. A job's container — a
store's backup, the pull of OCI's series, the state backend's checks —
runs for minutes of each hour and is in no row; its memory request is
what a run peaks at where it was read in the image, so the scheduler
places it where that fits. A store's backup runs on the node of the
claim it mounts, and a VolSync mover on the node of the claim it copies
or restores (storage.md §3.1), each at the held priority, so where that
node has no room for one the scheduler preempts a free pod there
(declarative/cluster-infra.md §1).

**A CPU figure is the work of one core of the node it was read on**,
and the node classes differ:

| Node class | Cluster | CPU |
| --- | --- | --- |
| The homelab node, `aetf-arch-homelab` | legacy | the i9-12900KS on bare metal (§4.1), whose P-cores and E-cores differ |
| The VPS, `aetf-arch-vps` | legacy | 4 CPUs, two threads per core, the model `Intel Core Processor (Broadwell, no TSX, IBRS)`, under Microsoft's hypervisor (measured 2026-12-04 with `lscpu` on `aetf-arch-vps`) |
| The control planes, `cp1`–`cp3` | new | OCI A1, arm64, one thread per core |
| The worker, `worker` | new | an amd64 VM on the same i9 host |

So a CPU reading names its node class, the throttled share is read per
class, and a CPU limit holds for the classes it was read on: a reading
taken while a pod ran only on the worker says nothing of a core of A1,
and a figure read on the VPS is a core the new cluster has none of.
Memory carries across classes with fewer caveats, not none: each
architecture runs its own build of the image, and a runtime that sizes
itself from the CPUs it sees (Go's `GOMAXPROCS`, thread pools, a JVM's
heap ergonomics) changes its memory with them.

The projection *includes* what the new design adds (Cilium agents are
heavier than flannel+kube-proxy, two gateways, VolSync controller) and
excludes what it refuses: Longhorn's 2–4 GiB was the largest single new
infra item on the table and is deferred with criteria (storage.md §3.2).
Rule going forward: **standing infra must pay standing rent** — a
component that idles waiting for rare events (mobility layers,
dashboards nobody opens) is bought as a procedure (restore, redeploy)
instead of a daemon.

Cloud-node corollary — and the real point of this section: **cloud-node
size is set by the fixed floors, not by workloads**. Platform floor
(Talos + kubelet + Cilium) is ~1.5 GiB; the CP slice
(etcd+apiserver+controllers) another ~2–2.5 GiB — before the first app
pod. This is what made 2–4 GB paid instances structurally cramped and
what the 8 GB A1 nodes absorb, billed at A1's memory rate (§3.2): each still keeps ~4 GiB for
Envoy, hath (a 30-day peak of 0.5 GiB, §1.1, held to its node by its
cache's volume) and the pods the scheduler places there, which fit the
allocatable the control plane leaves (§1.1). Meanwhile, the homelab
side is the flexible one: its workloads can be trimmed, and the worker
can grow into the share the host keeps beside it (§4.2).

## 5. High availability, honestly

What HA means here, in tiers — the 3-node cloud pool delivers Tiers 2–3
by construction; Tier 0 remains the foundation everything else sits on:

-   **Tier 0 — declarative rebuild + backups (the foundation)**: the
    cluster *is* the Pulumi program plus Talos machine configs. Survival
    of permanent loss is designed to come from three legs. Their
    destination — the buckets, with the backups' keys — is declared by
    the `physical` stack (declarative/physical.md §5, storage.md §4).
    The legs: hourly etcd
    snapshots shipped to B2 (off-provider by the storage.md §4
    placement rule) — a CronJob in the cluster, a free pod
    (storage.md §5), which `k8s-base` declares; VolSync volume
    backups to the same bucket and CNPG barman to the databases' own
    (storage.md §4, §5) —
    whose operators the `k8s-base` stack declares, each `claim` under a
    retention class and each database declaring its own backup; and
    periodically *drilled* restores — the drill program of
    operations.md §4, which says how to read whether a job or a drill
    runs, and what, if anything, reports one that stops.
    Target: RPO ≤ 1 h, RTO ~1–2 h hands-on. The **cold-standby drill**
    covers total-cloud-loss (tenancy termination included): bootstrap a
    temporary single-node CP on the homelab host (libvirt) from the
    latest etcd snapshot in ~30–60 min, then rebuild the cloud pool at
    leisure. (The scratch CP VM's ~4 GiB comes out of the share the
    host keeps beside the worker, §4.2, so the worker keeps its size
    through the drill. No command here runs the drill: it is designed
    for a person, by hand, on the yearly offline day of operations.md
    §4.)
-   **Tier 1 — workload HA, by rescheduling rather than replication**:
    every application's workload runs one replica (`components.apps`),
    and every database one instance with no standby
    (`components.apps.database`, storage.md §5): a second instance
    would share the first's site, node and disk, so a database's
    durability is its archive. A pod a node's loss takes down is placed
    again on a node it fits, and one whose claim keeps it to the lost
    node is restored onto another (Tier 0). Even under full CP loss,
    running workloads keep serving — kubelet and the Cilium datapath
    don't need the API to keep forwarding.
-   **Tier 2 — public-ingress HA (delivered by design)**: the NLB
    health-checks the three nodes; Envoy runs on all of them
    (architecture.md §3.2–3.3). hath alone is reached through one node
    rather than all three, by protocol necessity (its dedicated VIP
    survives node loss; only the cache volume ties it to a node at a
    time).
-   **Tier 3 — control-plane HA (delivered by design)**: etcd quorum
    across the three cloud nodes, same region, **one availability
    domain each** (fault domains are the tiebreak where a region offers
    fewer ADs than nodes). The AD spread is not only about independent
    failure domains: A1 capacity is per-AD, so a fleet packed into one
    AD draws its replacements from a single pool — and "replace at
    leisure" below assumes that pool has something in it. Degradation
    ladder: a node that still answers, with a fault in what EPHEMERAL
    holds → quorum holds, and its EPHEMERAL is made again in place, in
    minutes and with no capacity to hunt (operations.md §3.1); lose
    1 node → quorum holds, replace at leisure (the capacity hold, §3.2);
    lose 2 → etcd disaster recovery from the surviving member
    (re-bootstrap single-member, scale back to 3 — minutes-to-an-hour of
    API downtime, and at most the writes of the last moment before the
    loss lost; operations.md §3.6); lose all 3 → Tier 0: with the
    account intact, the newest etcd snapshot restored from the bucket,
    up to an hour of writes lost (operations.md §3.7), or, where no
    snapshot restores, the fleet created again by the program with etcd
    empty and both cluster stacks applied again (operations.md §3.5);
    without it, the cold standby.

**New rule: nothing durable lives only in etcd.** Where no snapshot of it
restores, and at a deliberate rebuild, the cluster is made again with etcd
empty (operations.md §3.5), and whatever etcd alone held is gone by then. A
value is durable where its loss costs data or work by hand. Such a value is
declared by a program, held in a state or a store that the rebuild keeps,
or escrowed. Any other is drawn again with nobody acting, or stands below
with what its loss costs. The data of a volume or a database is not in
etcd, and storage.md §3.1 and §5 say how it comes back from its copy.

What etcd holds, by where else it is held:

| What | Where else it is held | At a rebuild |
| --- | --- | --- |
| Every object the programs declare: workloads, routes, policies, the addresses of the load-balancer Services among them | The programs, and the states of `physical`, `k8s-base` and `apps` | Applied again |
| The passwords the programs draw: Grafana's, the metrics stores' keys, each restic repository's | The state of the stack that draws it | Applied again, the same |
| The cluster's sealing key, every generation | The escrow (credentials.md §2.2) | Restored before the controller starts (operations.md §3.5, step 8) |
| The Secret each SealedSecret opens into | Its committed ciphertext, which the sealing key opens | Opened again |
| The legacy sealing keys, which alone open a ciphertext ported from the legacy cluster | The legacy cluster, until the decommission seals those values again under the cluster's own key | Carried again, in a run that names that cluster (operations.md §3.5, step 8). In any other, each ported value stays closed. |
| The certificates cert-manager issued, their keys, and its ACME account's key | Nowhere | Issued again under a new account. **Its cost**: one order from Let's Encrypt's weekly budget for each set of names, and a wait where that budget is spent (operations.md §3.5). |
| What a chart, an operator or Talos draws for itself: each webhook's certificates and the authority behind them, those of each database with its application password, the etcd snapshot job's Talos certificate | Nowhere | Drawn again |
| Which volume of a node's pool holds a claim's data | Nowhere | Gone with the pool, which the rebuild replaces. The claim starts from its copy, and one under `off` starts empty, which is what `off` declares (storage.md §3.3, §3.4). |
| The records of runs and restores: a CronJob's last success, a database's `Backup` objects | The bucket, which holds the copies themselves | Written again by the next run |
| That a claim ever had a copy: the last run its source records, with its log | The bucket's `snapshots/` versions (for `BACKUP_VERSION_RETENTION_DAYS`), and `may_be_empty` in the program; in addition, the record of a deliberate rebuild (operations.md §3.5, step 3). | Gone from etcd, and read from the bucket instead: `make-again` flags any backed claim that comes back empty unless its repository holds no snapshot from before it was made and either `may_be_empty` accounts for it or, outside `--rebuilt`, it is a standing claim with snapshots taken since (operations.md §3.8). **Its remaining cost** falls on a claim whose copies are all purged, `BACKUP_VERSION_RETENTION_DAYS` after they were hidden: a `may_be_empty` one passes as one that never held a file, and any other, once it has been copied since, passes as a first land in a run without `--rebuilt`. |
| Leases, service-account tokens, events, and the identities of Cilium's endpoints | Nowhere | Drawn again |
| A hold that a runbook sets by hand until its cause is settled: a taint, a cordon, a suspended job, a paused backup, an application at zero | Nowhere | Gone: each object comes back as it is declared, so an application that was stopped on purpose runs again, and is stopped again where its cause stands. |

So the loss of etcd itself costs the legacy keys' carry, until the
decommission, a wait where the certificate budget is spent, and, for a claim
whose copies are all purged, the word that it ever had one: under
`may_be_empty`, or where `make-again` runs without `--rebuilt`. What else a
rebuild costs is
operations.md §3.5's. A new value that is durable and has no home
but etcd is given one before anything relies on it: a declaration, a state
or the escrow.

## 6. Alternatives Considered

-   **AWS Lightsail (dual-stack $5–12/mo, 1–3 TB bundled)**: best sticker
    price of any hyperscaler product, rejected because custom images cannot
    be booted — no Talos. Revisit only if the Talos requirement ever falls.
-   **GCP t2a (ARM Tau)**: no CUD pricing at all ($56/month on-demand for
    2 vCPU/8 GB) and limited regions; strictly dominated by e2 + CUD.
-   **GCP free-tier e2-micro**: free but 1 GB RAM — cannot host Cilium +
    Envoy + workloads. Usable later as a free external probe/uptime checker,
    not as a cluster node.
-   **Spot/preemptible for the ingress node**: e2-medium spot ($14.68) barely
    beats the 1y CUD ($15.41) and brings preemption-induced public downtime.
    Rejected.
-   **IPv6-only cloud node** (drop the $3.65 IPv4): rejected for the same
    reasons as architecture.md §6.1 — public ingress must serve IPv4 users,
    and registries/apps still assume IPv4.
-   **Hetzner EU regions** (Falkenstein/Helsinki, CX32-class ~€7 + 20 TB):
    the pricing that made Hetzner attractive still exists — in Europe.
    Rejected for +90–100 ms RTT to the US home site on every KubeSpan
    packet and for US visitors; the WAN-latency budget is already the
    architecture's scarcest resource.
-   **netcup Manassas (~$6–8, generous traffic)**: attractive sticker,
    rejected on IaC immaturity — no credible terraform/pulumi provider,
    and this cluster's premise is that everything is declared.
