# Storage Design

Objective: Define the storage classes for the next-gen cluster and the rules
for choosing between them, replacing the legacy cluster's JuiceFS-centric
layout. Requirements: declarative (Pulumi-managed), data must be *movable*
between nodes without archaeology, JuiceFS demoted from default to last
resort, object storage used directly where an app supports it.

> **Status**: Reviewed interactively 2026-08-21; decided: B2 as the backup
> bucket (§4), JuiceFS CSI **not installed** (§6), second homelab VM
> deferred with criteria (nodes.md §4.3), hath cache lives on a block
> volume on its pinned cloud node (nodes.md
> §2.1). 2026-08-22: JuiceFS root causes documented (§1), VPS
> syncthing/dav disposition decided (§6), and — economy pass —
> **Longhorn deferred out of the initial build** in favor of
> volumes on the node + VolSync (§3), with adoption criteria on file.
> Snapshot-capable local volumes are the cluster's default class,
> `local`, served by `TopoLVM` (§3.4). Companion to
> [nodes.md](nodes.md); topology and pools per
> [architecture.md](architecture.md). Declared in code: the backup
> buckets and their keys (`BackupBucket`, §4) and the cloud block volumes
> (`conventions.NODE_VOLUMES`, §6), both by the `physical` stack. The
> storage classes, `local` and `local-clone`, VolSync and CNPG are the
> `k8s-base` stack's, and the claims, their backups and their restores
> are the `apps` stack's
> (`kluster.components.apps.storage`), as are the databases, their
> archives and their drills (`kluster.components.apps.database`).
> Whether each backup and drill runs is read as operations.md §4 says.

## 1. Principles

1.  **Local NVMe is the default.** Databases and latency-sensitive state get
    node-local storage; durability comes from application-level replication
    (CNPG) and backups, not from a distributed filesystem.
2.  **Mobility is a first-class requirement, durability is not** (for the
    block layer). The legacy cluster's pain was *moving* local-path data
    between nodes (claimRef surgery, tar-over-SSH, permission bits). The
    mobility mechanism is **a claim that restores itself from its
    backup** (§3): a change of node is a rare, planned event, so it may
    cost a restore with the workload stopped — what it must not cost is
    archaeology. Longhorn (a standing 2–4 GiB service for the same
    affordance) is deferred until move frequency proves it out (§3.2).
3.  **No storage stretches the WAN synchronously.** The homelab↔cloud RTT
    (~tens of ms) goes into every write of any cross-site replica. Replicas
    stay within a site; cross-site movement is asynchronous (a backup
    and its restore, or an explicit, temporary rebuild during a planned
    migration window).
4.  **JuiceFS earned demotion empirically.** The legacy instability has
    two identified root causes, and both are architectural, not tuning:
    (a) the metadata server is a single Redis on one node — every client
    on the *other* node pays WAN RTT per metadata operation, and any WAN
    latency/jitter directly wedges filesystems; (b) mount pods are
    resource-hungry, and the shared-mount-pod experiment (multiple
    volumes, one mount pod) was still unstable — possibly under-resourced,
    but "give the FUSE daemon more RAM until POSIX-over-S3 stops falling
    over" is not a foundation. Where JuiceFS survives, it is quarantined
    per-app (§6) with same-site metadata.

## 2. Storage classes

| Class | Backing | Access | Use for | Not for |
| --- | --- | --- | --- | --- |
| `local`, the default | a thin volume of the claim's declared size in its node's thin pool, with a filesystem of its own (§3.4) | RWO, node-pinned; placed by capacity | a claim that names no class; every claim that `claim` makes; the caches VolSync makes; stateful apps under a retention class, whose claims restore themselves (§3.1); databases (CNPG), which recover from their own archive (§5); the metrics stores, which restore themselves from their own backups (§5); the log store, which is backed up nowhere and starts empty; a cache too large for an `emptyDir`, made with its pod | anything that may need to change nodes |
| `local-clone` | the same pools, bound at once rather than at the first mount | RWO, on its source's node | a volume made from another one: the clone a backup's mover reads (§3.1) | a claim with no source, which would bind before its pod has a node; a workload |
| ~~`longhorn`~~ (deferred, §3.2) | Longhorn v1 engine | RWO | — not in the initial build — | — |
| NAS (`nas_claim`) | a static NFS PersistentVolume over a path of the host's one export, and its claim | RWX or read-only, the worker only | bulk media, large read-mostly sets | a pod that may not be held at home; databases |
| Node volume (`node_volume_claim`) | a static `local` PersistentVolume over a directory of an OCI block volume on a cloud node, one volume per node (`conventions.NODE_VOLUMES`), mounted at `/var/mnt/<name>` (§6), and its claim | RWO, the volume's node only | the preserved dataset on a cloud node: the hath cache | a pod held at home; anything a node may have to lose |
| Object storage (direct) | S3-compatible bucket (§4) | app-native | apps with first-class S3 support; all backups | POSIX pretenders |
| JuiceFS (quarantined, no CSI — §6) | object storage + per-app metadata, mounted in-pod | RWX | last resort only, one app at a time | everything else; it is not selectable by `storageClassName` |

**A call claims each**: `claim`, `nas_claim` and `node_volume_claim`. A
cache that lives as long as its pod takes a volume of `local` with no
call: a generic ephemeral volume its pod declares, whose claim
Kubernetes makes with the pod and deletes with it.
It is for a cache too large for an `emptyDir`, which is on the disk of the
node's images, and it counts in the node's pool as any claim of its size
does. `claim` is the one call for a claim on a node that outlives its pod,
and the claim is of `local`, whose snapshots the copies and the restore of
a backed one go through. Its retention is required: `backed(<class>,
<key>)`, a retention class with the namespace's writer key (§4), which
the claim's repository Secret carries, or `off('<reason>')`, which emits
the claim alone. A claim under `off` has no writer scope and takes no key.
The class and the
key are one value, so a claim under a class with no key, and one under
`off` with a key, do not type-check. A namespace with no claim under a
class has no `volsync` family in `conventions.backup.BACKED_NAMESPACES`, so
`physical` mints it no such key. `nas_claim` is the one claim on the NAS,
and the source's own regime is its safety net. A read-only one takes a
retention class as well, and is then backed up to the archive bucket (§5
item 5).
`node_volume_claim` is the claim on a directory of a node volume (§6), with
none either: what it holds is preserved and not backed up (§3.3).
declarative/workloads.md §2 says how each is chosen.

A snapshot of a volume of `local` is asked for through the
`VolumeSnapshotClass` `local`, the default one.

**New rule: a claim's declared size on `local` is its reservation in its
node's pool: what it holds, and the room its application is stated to
grow into within the claim's generation, both written beside the
number.** The pool counts every volume at its declared size however
little is written to it, and refuses one that does not fit (§3.4), so a
claim declared large for safety takes the room from the claims beside
it. Its filesystem is that size, and a claim that fills it fails its own
writes and no other claim's. The class lets a claim grow in place,
admitted by the same count; a claim gets smaller only where it is made again.

**What a volume of `local` outlives** is its pool's disk and its `Node`
object, on each kind of node:

-   **On the worker** the pool is on a disk of its own, which a rebuild
    of the worker keeps, with its `Node` (operations.md §3.2). The
    claims outlive the system disk, and are lost with the pool disk.
-   **On a control plane** the pool is a partition of the boot volume
    beside EPHEMERAL. It is kept when EPHEMERAL is made again in place,
    and lost when the node is replaced, which makes a new boot volume
    (operations.md §3.1).
-   **On either**, deleting the `Node` object deletes the node's claims
    of `local` (§3.4).

**New rule: a volume's root is closed when it is mounted and given to
the mounting pod's group; the driver closes it, and the pod's `fsGroup`
opens it to the group.** Under `local` the driver sets the root to
`2770`, owned by root and root's group, each time it mounts the volume
for a pod, and the kubelet then gives it to the pod's group, so it reads
`0:<group> 2770`. Upstream's driver leaves it open to every user, and
the image the cluster runs closes it (`docker/topolvm.Containerfile`).

**No driver mounts a node volume's directory (§6), so a person closes it
when making it**, as the kubelet would leave it, `0:<group> 2770`
(operations.md §10.4), and its first mount finds nothing to change. It
reaches the pod as a volume of the type `local`, since the kubelet does
nothing with a pod's `fsGroup` on a `hostPath` one. The kubelet gives a
`local` volume to the `fsGroup` of the pod that mounts it, at a
read-write mount while no other pod has the volume mounted: the root's
group becomes that group, and its mode gains the group's read, write and
search bits and the set-group-ID bit. It changes no owner and adds no
other bit, so the root is open to that group and to no other user, and a
workload that does not run as root cannot open it further.

**Every pod that mounts a claim states its `fsGroup`**, the one
statement that gives a root to its workload, whoever made the claim.
Every pod of a claim states the same group, so whichever pod mounts it
to write first gives the root to that group, and among those pods the
order they come in does not matter:

-   an application's pod, over a claim `claim` made, the number its
    claim's movers run as (`claim`'s `uid`);
-   each VolSync mover the same number, which also opens the restic
    cache VolSync makes for a source, a claim nothing else of the
    workload's reaches;
-   a CNPG instance its operator's default, `26`;
-   a metrics store's pod and its hourly backup's pod `65534`, the
    user the store's restore check reads the data directory as;
-   the log store's pod the same number, the VictoriaMetrics operator's
    own for a pod it secures, which costs the store nothing, since its
    image runs as root.

**A pod that mounts a volume of the type `local` read-only gives its
root to no group**, and while it has the volume mounted, no pod that
comes after it does either (`pkg/volume/local/local.go`, `SetUpAt`,
Kubernetes v1.36.3). So where a pod mounts such a claim read-only, the
root is in its final state before any pod mounts it.

A pod that does not run as root and states none is refused at its first
write, by the root itself. The pods this repository builds state
`OnRootMismatch`, so the kubelet walks a volume to give it only while
its root is not yet the group's: a root stays as the first mount left
it, and a file made inside it takes the group from its directory, so
nothing needs the walk. A CNPG instance's pod states no policy, so the
kubelet walks its volume at every start, and the instance sets its data
directory's mode again itself before Postgres starts. Two workloads
that run in one group are not separated by their roots; what separates
them is that a pod sees only its own volumes.

Per-workload selection is a two-axis decision — (1) does the data need
to persist at all, (2) what performance does it need — then the data's
character (working state vs fixed assets) picks the backing. The full
decision framework with worked examples lives in
[declarative/workloads.md](../declarative/workloads.md) §2; the short
form:

1.  Re-derivable → a **claim with `off('<reason>')`** (the exemption
    declared explicitly), or, where it need not outlive its pod, an
    **`emptyDir`** or a volume of `local` made with the pod.
2.  Working state → **a claim of `local` under a retention class**,
    backed up by VolSync (§3.1); databases → **CNPG**, on `local` too,
    archived by barman (§5).
3.  Fixed assets (large, append-mostly) → **NAS** (POSIX/streaming,
    homelab) or **object storage direct** (S3-speaking or archival).
4.  POSIX RWX over object capacity and NAS can't serve it → justify
    **JuiceFS** per §6, in writing, per app.

## 3. Block-layer mobility: VolSync now, Longhorn later

### 3.1 VolSync: how a claim is backed up and restored

Every working-state volume (rule 2: on a node, no app-level
replication) is a `claim` under a retention class, which gets a VolSync
`ReplicationSource` with the restic mover: scheduled backups to the
backup bucket (§4), retention by class. Mover pods exist only while a
mover runs, and the controller idles at well under 100 Mi. This one
mechanism serves as:

-   **Backup** (§5): the recurring job every stateful app gets by default.
-   **DR**: a restore from the repository, onto a rebuilt node.
-   **Mobility**: a claim made again on another node restores itself
    there from its newest copy, and what was written since is lost,
    unless a copy is taken first with the workload stopped. It works
    identically same-site and cross-site, with no claimRef surgery. A
    claim under `off` made again starts empty.

**New rule: a backed claim is of `local`, and restores itself each time
it is made.**

-   **Its copy** is a `Clone`: the claim as it stood at one instant, read
    from a clone.
-   **It starts from** its repository's newest copy, or the one its
    declaration names.
-   **It binds** where its pod is placed; nothing is restored for a
    workload with no pod.
-   **It changes node** by being made again where its pod is placed,
    without what was written since its newest copy.

**How a claim restores itself.** Its `dataSourceRef` names a
`ReplicationDestination` of the claim's own name, which the same call
declares. The pod is placed first, by its constraints and by capacity
(§3.4). The destination's mover follows it: it requires the node of a
pod that carries the claim's label, which `pod` writes
(declarative/workloads.md §2). It restores the copy into a volume of its
own, and a snapshot of that volume is the restore's image. VolSync then
fills the claim from the image, and the claim binds. Until then the
claim and the pod are `Pending`, so no application starts on a claim
that is not yet filled, and no copy is taken of one, since no clone can
be made of a claim that is not bound. A restore that fails is run again,
with the claim `Pending` for as long as it fails.

**New rule: each making of a claim has one restore and one release of
its image.** Both are keyed by the claim's UID, as the destination's
manual tag and in the release Job's pod template, so an apply over a
bound claim runs neither again. The claim owns the destination and the
Job, and the destination owns its image: deleting the claim takes all of
them with it, and `make-again` makes the claim, the destination and the
Job again (§3.3).

**New rule: a claim is made again only once the destination of its last
making is gone.** VolSync fills a claim from whatever image its
destination names. A destination that outlives its claim still names the
image of the making before, and a claim made again beside it can be
filled from that image: an old copy, or an empty volume where that
making was a first land.

What holds the rule is the delete. The destination and the Job carry
`blockOwnerDeletion` in their owner references, and a delete of the claim
in the foreground (`kubectl delete --cascade=foreground`) then keeps the
claim until both are gone, so a claim's name that is free has no
destination behind it. It takes the two together: a delete in the
background frees the name at once. The driver deletes a claim with its
`Node` in the background (§3.4), so `make-again` makes no claim before
its destination and its Job are gone, whoever deleted the claim and
however. The Pulumi provider deletes in the
foreground unless a resource says otherwise
([`overrides.go`, v4.34.2](https://github.com/pulumi/pulumi-kubernetes/blob/v4.34.2/provider/pkg/metadata/overrides.go#L69)),
so a claim the program replaces or drops is held the same way.

**A restored claim binds empty on one condition: its repository holds no
copy that its declaration names.** That is a first land, whose path holds
no repository yet, and a `restore_as_of` (declarative/workloads.md §2)
that no copy answers. The destination's log then reads
`No eligible snapshots found`, and VolSync reports the sync as a success.

**New rule: a mover that was refused before its claim had a node is made
again when the claim has one; a mover that has a node is left alone.** An
apply makes the destination and the workload together, so the mover can be
scheduled first, and it is then refused for want of the workload's pod.
The scheduler does not look at it again when that pod is placed, since it
raises no event for a pod that is placed and not yet bound, and the pod is
bound only after its claim, so after the restore. What is left is the
scheduler's sweep of the pods it has refused, up to five and a half
minutes later. So the release Job waits until the claim names its node,
which the scheduler writes only for a pod it has placed, and deletes the
mover's Job where the mover's volume names none. VolSync makes the Job
again at once, and the new mover is placed at its first try.

The release Job's own pod is a free one, so the mover may preempt it (the
rule below), and the Job's next pod then looks again. Where the mover still
waits for the pods it preempted to end, its volume names no node, so it is
made again a second time. It had restored nothing yet.

The restore does not depend on the release Job: a mover nothing makes
again is placed by that sweep. And the mover keeps its requirement, so
nothing is restored for a workload with no pod, whose claim names no node.

**What an apply waits for is the workload**: its claim bound and its pods
ready, for ten minutes. A restore that takes longer ends the apply
non-zero there, with nothing to undo. The restore goes on, and the next
apply waits at the workload again and changes nothing.

**New rule: every mover runs at the held priority**, a backup's and a
restore's alike. Neither is a free pod (declarative/workloads.md §1): the
clone a backup's reads is bound on the claim's node, and a restore's runs
beside the workload's pod, so each can run on one node. At priority 0, free
pods that fill that node would leave it pending. A pending backup fails
nothing: every later copy of that claim is missed while it waits, and its
clone takes room in the node's pool. A pending restore keeps the workload
down. At the held priority the scheduler preempts free pods on that node
for it, and never a held pod, the workload's own among them. The class
orders the kubelet's evictions too: under memory pressure, a mover over its
request is evicted after the free pods over theirs. A free job's pod that is
preempted counts as a failed one: a Job with retries left makes another, as
the release Job does, and a Job with none loses that run. The daily copies
start together, so on a node with room for some of their movers alone, the
others preempt free pods rather than wait for the first to end.

**Four layers stand for what VolSync and the scheduler lack**, and the
rest of the form is what it would be without them.
`kluster.components.apps.storage` states the extent of the first three
beside what removes each (`VOLSYNC_READ`, `KUBERNETES_READ`), and
`kluster.components.backup.volsync` that of the last.

-   **The clone's class.** VolSync places the mover of a clone nowhere
    in particular
    ([VolSync's issue 1019](https://github.com/backube/volsync/issues/1019)),
    and a clone
    in `local` is made where its mover is placed, which may be a node
    without the claim. So a source names `local-clone` for its clone,
    which binds at once on the claim's node, and names `local` for its
    cache, which would otherwise take the clone's class. Once VolSync
    places the mover beside the claim, the two fields go, and the class
    `local-clone` with them.
-   **The release of the image.** VolSync keeps the image it filled a
    claim from, which counts at the claim's size in the node's pool for as
    long as the claim lives. The release Job waits for the claim to bind
    and deletes the image. It never gives up, since an image left behind
    has nothing to report it. The layer is the Job with its account, role and
    binding, its pin (`versions:image-claim-release`), and what admits
    its pod to the API
    (declarative/workloads.md §1). Once VolSync deletes an image it has
    consumed, or lets a destination keep none, all of it goes but what
    the next layer needs.
-   **The mover made again.** The rule above, for the event the scheduler
    does not raise. The layer is the lines of the release Job's script
    ahead of the release, with the Job's two rights on the mover, each on
    one object by its name. Once the scheduler raises an event for a pod
    it has placed, or VolSync places a destination's mover by the node
    its claim names, they go.
-   **The mover's class.** No field of VolSync's names a mover's priority
    class, so an admission policy that `k8s-base` declares sets the held
    one on the Job VolSync makes for each mover, by the label VolSync
    puts on what it makes (declarative/cluster-infra.md §1, item 5). It
    stops no mover: where the policy cannot be evaluated, the mover runs
    at 0, and where an API server that has just started answers a Job with
    a 503, VolSync makes it again. Once VolSync takes a mover's class, the
    sources and destinations name it, and the policy goes with its binding.

Each answers how a release behaves. `VOLSYNC_READ` names the VolSync
releases whose source the first two and the last were read at, and
`KUBERNETES_READ` the Kubernetes versions whose scheduler the third was.
A pin outside either fails `tests/test_volsync_layers.py`, which says what
to read and what each finding decides.

**A copy is the state a power cut leaves**, which an embedded database, an
engine the application links and that keeps files of its own on the claim,
is built to recover from (§3.4). A copy whose application refuses it all
the same is answered by the one before it (operations.md §3.8).

**The snapshot definitions are VolSync's to start.** Its controller
watches `VolumeSnapshot` objects and does not start on a cluster that does
not serve the kind, so `k8s-base` installs `external-snapshotter`'s
`snapshot.storage.k8s.io` definitions ahead of it
(declarative/cluster-infra.md §1, item 5), with the snapshot controller of
the same release behind them. The one snapshot an application's namespace
ever holds is a restore's image, since a source copies a clone.

**A claim's name carries a generation.** Raising it in the declaration
makes a claim of a new name in place of the one before, for a change a
bound claim does not take, such as a smaller size. A backed claim's source
carries the generation too, while its repository, its password and its
Secret are keyed by its base name, which is the same under every
generation. So a backed claim of a new generation starts from the newest
copy the one before wrote, and one under `off` starts empty. The one
before is deleted with its data.

Every mover states its pod security context, without which `restricted`
refuses it, as the user the workload runs as, so that it can read the
data, and its resources (declarative/workloads.md §1).

**A claim of `local` binds where its workload's pod is placed.** The pod
states the constraints its component declares
(`kluster.lib.k8s.Constraints`, declarative/workloads.md §1), and the hold
of each claim it mounts and of a GPU it requests, which `pod` adds
(declarative/workloads.md §2). `claim` is told nothing of where the pod may
run.

**New rule:** a pod mounts at most one claim that `claim` made. It carries
one claim's label and runs as the user of one claim's movers, so `pod`
refuses a second by name. The same pod may mount a claim on the NAS or a
node volume's as well, since the claim binds where its pod is placed.

Every backed claim carries the allow for its movers' traffic, a source's
and a restore's, which reaches the claim's namespace, the cluster's DNS and
the bucket's endpoint, and nothing else. The allow is a narrowing: its
first egress rule turns default-deny on for the movers' egress, and without
it a mover is held only by its namespace's own policies. **Unproven live**:
a restore from a copy that `restore_as_of` names; a mover's Job that names
the held class from its creation, its pod at that class's priority, with
VolSync logging no `field is immutable` for the Job through the sync; and a
restore's mover that takes the class when the release Job has it made
again.

The cost of a claim's change of node is planned downtime for the time of
its restore, which grows with the volume's size — acceptable because such
changes are rare, deliberate events (the legacy cluster saw about one per
year).

### 3.2 Longhorn: deferred (2026-08-22), with adoption criteria

Longhorn buys live detach/reattach, near-instant rebuild-to-move, and
volume snapshots — for a **standing** cost of 2–4 GiB RAM on the homelab
VM + 0.5–1 GiB on the cloud node, a 12%-of-node instance-manager CPU
request, ~256 MB RAM per TB of replica, and one more operator to run
(nodes.md §4.4 is the measured argument for refusing standing infra
costs that idle).

**Adoption criteria.** It enters the cluster when any one of these is
true. Each is a question with an answer on record, not a matter of
taste; none of them is "Longhorn would be nicer":

-   **Move rate**: volume moves run above **~1 per quarter** on volumes
    whose restore is user-visible downtime. The count is of moves
    actually performed; the legacy baseline is about one per year (§3.1),
    so this is a factor-of-four change in behavior, not a bad quarter.
-   **In-cluster RWX**: an app needs RWX that the NAS cannot serve, by
    the same test the JuiceFS gate applies (§6, clauses 1–2) and
    answered the same way — in writing, per app, before the component
    is added.
-   **Same-site replica=2**: a second homelab worker VM exists
    (nodes.md §4.3). Until it does, replica=2 has nowhere to put the
    second replica, because cross-site replicas are prohibited outright
    (principle 3). Note what it would buy even then: both VMs share one
    physical host, so replica=2 is availability across VM restarts and
    drains, not durability against host loss (nodes.md §4.3) —
    durability stays Tier 0, rebuild plus backups (§5).

**Adoption-day facts**, as of 2026-08: pin **≥1.12** — dual-stack
cluster support starts there and v1.11 shipped an instance-manager
memory leak (#12668); Talos needs the
`siderolabs/iscsi-tools` + `util-linux-tools` extensions, a dedicated
`/var/lib/longhorn` mount, and a privileged-PSS namespace (machine-config
items in Pulumi, not a runbook); default `numberOfReplicas: 1` +
`dataLocality: best-effort`; cross-site replica=2 stays prohibited
(principle 3); v2 engine not adopted (dual-stack lags v1).

### 3.3 Volume lifecycle: reclaim, orphans, protection

Three related lessons, folded into policy:

-   **Reclaim policy: `Delete` by default, with VolSync as the undo.** The
    legacy cluster used `Retain` widely, which left orphaned PV directories of
    uncertain provenance that nobody dares delete — exactly the archaeology
    this design forbids. In the new cluster a deleted working-state claim
    takes its volume, and the data on it, with it; the backup (and its
    retention class) is the safety net. **A
    claim under `off` has no undo**: its deletion takes the data, which is what
    `off` means. A static PersistentVolume reclaims `Retain` instead, since it
    is over data its objects do not own, a path of the NAS's export or a
    directory of a node volume (§6), so deleting either object never touches
    the data. That is what lets a change to the volume's source or node
    affinity, or to its claim's spec, all fixed once they exist, make a new
    pair: both are named with a digest of those fields, so the new volume and
    claim are created, the workload rolls onto the new claim, and the old claim
    and volume are deleted after it. What `Retain` leaves is accounted for by
    hand: a volume whose claim was deleted by hand stays `Released`, and is
    deleted before the claim is made again, since the controller binds it to no
    other claim.
-   **Deliberate preservation happens at the IaC layer, not the reclaim
    layer: `protect=True`.** Data-bearing and identity-bearing
    resources are Pulumi-protected so destroys/replaces fail loudly:
    the hath cache volume (a slice of the globally distributed H@H
    archive — **not** re-derivable scratch, though also not
    VolSync-backed: like NAS volumes it sits outside the cluster backup
    regime, its redundancy being the H@H network itself), all buckets,
    CNPG `Cluster`s (and any declarative CNPG `Database` beside one), precious PVCs, each restic repository's password
    (the repository's only key, escrowed nowhere), `machine_secrets`,
    DNS zones, and the reserved public IP. Deleting a protected resource is a two-step,
    reviewed act: an unprotect diff, then the delete — the IaC
    equivalent of removing a safety catch, visible in preview both
    times. A revert that deletes the declaration itself, such as the
    revert of an application's land, leaves no declaration to
    unprotect, and its apply of `apps` fails at each protected resource it
    would delete. So the rollback releases them in state first, one URN
    at a time, from the checkout root:
    `mise x uv -- uv run ci-stack apps state unprotect --yes '<urn>'`,
    with the URNs from
    `mise x uv -- uv run ci-stack apps stack --show-urns`;
    the apply of the revert then deletes them (rfc-008 §3.6). The
    release is the last thing before that apply: any apply of `apps` in
    between sets again the `protect` the program still declares, and
    the apply of the revert then fails at the same resources.
    Once that apply has deleted the application's namespace, the
    rollback hides what the land wrote to the bucket (§5).
    (Where a real resource must outlive its Pulumi entry,
    `retainOnDelete` is the tool — used case-by-case, never as a
    default, because it manufactures exactly the unaccounted-resource
    problem `Retain` had.)
-   **New rule: what holds data is given up by a person's delete, and
    made again by `make-again`.** A claim, a `Node` with its claims, or a
    database's `Cluster` is deleted on the cluster, by name, by the person
    who judges it lost or refused, and no declaration changes. From then
    on what is declared and absent has one meaning, whatever lost it, and
    one command answers it: `make-again` (`kluster.scripts.make_again`)
    reads what the program of `apps` declares, and makes what the cluster
    does not have of it again from its copies (operations.md §3.8). The
    program is read and not the state, which an apply that was cut off
    leaves short. The command deletes nothing that holds data. `protect`
    does not stand in its way: the refresh of its apply finds the object
    gone and drops it from the state, protected or not, and the apply
    creates it. An apply that runs no refresh plans nothing for it, so the
    deploy chain makes nothing again by itself.

    The `Cluster` takes its claim with it, so one that still answers is
    deleted once the application is at zero and the archive holds the last
    of its WAL. Where that cannot be had, the volume is kept (`Retain`)
    before the `Cluster` is deleted.

    The claim of a metrics store or of the log store, which no stack
    declares, is given up by a delete as well, and its operator makes it
    again (§3.4).
-   **Orphan audit is a standing procedure.** A `just` recipe compares
    the volumes in each node's pool against live PVs and reports
    unaccounted entries; scheduled quarterly as an unattended check
    that alerts only on findings (operations.md §4), target zero. The legacy cluster's accumulated retained-PV folders get a
    one-time census during migration — each mapped to an app or
    deleted (migration.md).

### 3.4 `local`: thin volumes with snapshots

A claim of `local` is a thin LVM volume in the thin pool of the node its
pod is placed on, served by `TopoLVM` (`components.topolvm`). It buys two
things a directory on the node's disk does not have. A volume takes
snapshots and clones, so a copy can be read from the state a power cut
would leave, which an embedded database is built to recover from, rather
than file by file while the application writes (§3.1). And a claim has a
size it cannot exceed, where a directory shares its disk with the node's
images and logs and can grow until the kubelet evicts every pod on the
node.

**New rule: a node's thin pool is built by the driver's pod on that node
whenever its partition is blank, adopted where it carries this
repository's volume group, and refused where it carries anything else; a
node without its pool keeps its driver ready and offers no capacity.**
The partition is the raw volume `local` of the node's machine
configuration (declarative/physical.md §2, "Document kinds"). The
builder is a sidecar of the driver's pod
(`components/topolvm/shell/thin-pool.sh`), which passes once before the
driver starts and, until the pool is built, again every 30 seconds. Each
pass ends in one line of its log, written when it changes:

| What the pass finds | What it writes | The line |
| --- | --- | --- |
| The volume group `local` with its thin pool | Nothing | `built` |
| The volume group without its pool, which a pass cut short leaves | The pool | `built` |
| A blank partition | The volume group, then the pool | `built` |
| Anything else: a physical volume of another group or of none, or a partition that is not blank | Nothing | `refused:`, and the group, or the end that is not zeros |
| No partition yet | Nothing | `waiting:` |
| A read, or a command, that failed | Nothing more | `failed:`, and which |

**A partition is blank where its first and its last `1 MiB` read, and hold
nothing but zeros.** Such a partition is taken as given up, whatever lies
between, since two zeroed ends are what Talos' making of it and a person's
wipe both leave. Talos zeros them when it makes a partition, unless the
disk takes a secure discard, which it tries first and which need not leave
zeros. On such a disk, or under a release that stopped zeroing them, a new
partition is refused, with no data at risk.

Anything else at either end is refused, even where no tool knows what it
is: a filesystem, a partition table, or a pool whose LVM label is damaged,
since LVM's metadata follows the label. A read that fails is no zeros
either, and the pass leaves the partition as it is. A refused partition is
a person's to read and, if it is to be given up, to wipe at both ends.

The command that makes the volume group takes a second look of its own. It
refuses a partition in use, and asks before it writes over a signature it
finds, which the builder neither answers nor gives it a terminal to ask
on. It is no guard for what lies between two zeroed ends, where it finds
few signatures.

**Two passes are kept apart on a node** by a lock on the node itself, for
as long as the shell of the one that holds it lives, which covers a pod
and its successor. An LVM command that outlives its shell, killed and not
yet let go by the kernel, does not hold it. LVM's own locks keep that one
apart: the next pass's listing waits for it, and LVM refuses a second
group or pool of the name.

**A pool cannot be filled by what it admits.** The driver provisions no
more than the pool holds (`overprovision-ratio` 1.0). Every volume counts
at its declared size, snapshots and clones included, though they share
their source's blocks, so the blocks in use never pass the pool's. What
does not fit is refused when it is asked for, and the pool's own failure,
every volume's writes failing at once, is out of reach of any admitted
volume.

**Its metadata is sized for the same bound**: 128 bytes for each 64 KiB
chunk, twice LVM's own estimate, with a spare of the same size for a
repair and as much again left free in the group, for the metadata to grow
into without stopping the volumes. Everything else in the group is the
pool's data. The geometry is stated in the builder and so does not rest
on the defaults of the node's LVM.

**A pool's size covers what a backup and a restore hold beside the
claims**: every claim on the node at its declared size, VolSync's caches
among them; each backed claim's size once more, for its nightly window's
clone or its restore's volumes; and 1 GiB for each backed claim, its
restore's cache. Each step of a window or a restore then finds its room
or waits for one that frees without waiting on it.

**The scheduler places a claim by capacity.** The driver publishes each
node's free room for the class, and a pod whose claim is not yet bound is
placed only on a node whose room covers it. A node whose pool is not
built publishes none. A volume made from a snapshot or from another
volume is made on its source's node, whichever node was asked for, so a
pod that mounts it follows it there.

**Where the pools are.** Every node has one, so that `local` is one class
a pod can carry to any node: its claim states its retention alone, and
the scheduler places the pod where a pool has room. The worker's pool has
the most room.

-   **The worker's pool** is the worker's third virtual disk, after
    the system disk and the seed, declared by `physical`: a sparse raw
    file in the ZFS dataset `fast/kluster` on the host's PM983, which
    reserves the file's whole length, so a full `fast` never meets the
    guest's writes (physical/homelab-host.md §1). It keeps the pool off
    the disk that a rebuild of the worker replaces, and attaching it
    replaces the domain, which is a drained window. Talos makes it the
    raw volume `local`, which it finds by the disk's serial; the device
    class that maps the class to the volume group names no device. **It
    lives as long as the cluster's record of the volumes on it**: a
    rebuild of the worker keeps it, and the claims on it with their
    `Node` (operations.md §3.2), so the worker's claims outlive its
    system disk and are lost only with the pool disk. Where that is
    lost, the `Node` is deleted, so that the record goes with the
    volumes. A rebuild of the whole cluster replaces it, since the new
    cluster knows none of the volumes it holds, which would keep the
    pool's room; the claims come back from the last copies that `drill
    rebuild` takes ahead of it, or, after an actual loss, from the
    newest that their schedules left (operations.md §3.5). A dataset
    that has to outlive the cluster's record of it is therefore no claim
    of `local`. It is a directory of a node volume, which a static
    volume names (§6).
-   **A control plane's pool** is the raw volume `local`, 30 GiB of its
    boot volume, beside an EPHEMERAL capped at 16 GiB, three times what
    each holds; both state their size, so each is made at its own on the
    boot volume (declarative/physical.md §2, "Document kinds"). Talos
    reads the cap only when it makes EPHEMERAL, so each control plane
    takes its pool in a sitting of its own that makes EPHEMERAL again in
    place, one node at a time, keeping the instance, its addresses and
    its place in the AD (operations.md §3.1). Its claims' writes land
    on the volume that holds etcd, inside nodes.md §1.2's rule 2, where
    every cloud claim's writes already land. A block volume of its own
    buys isolation that the cloud's claims do not need, and a second
    data disk on the node that carries `hath-cache` would break the
    node-volume selector, which matches one disk only.

**Why `TopoLVM` on a thin pool.** LVM holds no cache and needs no change
to the node image, on a homelab host where RAM binds (nodes.md §4.1), and
the driver is tested on the cluster's Kubernetes release. The OpenEBS ZFS
driver is the alternative for the day RAM stops binding, and it is out on
the cloud nodes, whose ARC would come out of their memory floor.
`rawfile-localpv` becomes the first choice once OpenEBS marks it stable,
since it needs no disk, no pool and no extension on either node class.
Two choices shape how it is installed:

-   **Its LVM daemon, `lvmd`, runs inside the driver's pod**, rather than
    as a pod of its own. A separate one exits where its volume group is
    absent, so a node without its pool would hold a DaemonSet short of
    its replicas, fail the next `up` and page. Upstream calls the
    embedded form an early one, so a bump of the release reads again
    that it still starts with no volume group (operations.md §1). The
    embedded one reads the node's room again after each volume it makes
    or removes and every ten minutes. One such reading that fails ends
    them, and the capacity the node publishes stays as it last was until
    its pod restarts.
-   **No webhook is installed**, and so no certificate. The chart's one
    webhook serves a scheduler extender, whose place the published
    capacity takes, and installed it would refuse new pods in almost
    every namespace while the driver's controller is down.

**What the driver does with a node that is deleted**: it deletes the
claims of `local` that were on it, and `make-again` makes them again
(§3.3). A backed one restores itself from its newest copy (§3.1), so what
was written since that copy is lost, and one under `off` comes back empty.
The claim of a metrics store or of the log store waits for no command: the
VictoriaMetrics operator makes it again, and then a metrics store restores
itself (§5) and the log store starts empty.

A claim made with its pod (§2) is the exception: `make-again` has nothing
to make, and the claim comes back empty, with the pod that replaces the one
it was made with.

**New rule: a `Node` lives as long as the pool its claims are on.** A
rebuild that keeps the pool keeps the `Node`, and the claims with it. Where
the pool is lost, the `Node` is deleted, the worker's as any other's
(operations.md §3.1, §3.2). So a claim that stands has its volume, and a
lost one is absent.

**New rule: a claim declared from now on is of `local`.** The metrics and
log stores' claims are made by no `claim`, but by the VictoriaMetrics
operator, of `local`. On a claim made again a metrics store restores itself
(§5), and the log store starts empty. A database's instance is of `local`.

What the driver does not change: Barman and `vmbackup` stay, and a lost
node is restored from the bucket, since a snapshot is in its volume's
pool and goes with it. It is not Longhorn by another door either: no
replica, no live detach and no RWX, so §3.2's criteria are untouched, and
Longhorn, adopted by them, brings snapshots of its own, which would
retire this driver.

**Facts of the pinned release**, as of 2026-12: `TopoLVM` v0.43.0
supports Kubernetes 1.34–1.36. Talos does not load `dm_thin_pool` on
demand, so a node with a thin pool names it in `machine.kernel.modules`
(declarative/physical.md §2). What each container of the driver requests
is an estimate from a scratch node, stated beside the declaration, until
the cluster's reading replaces it.

## 4. Object storage provider

Needs: S3-compatible API (restic/VolSync, CNPG barman, and Longhorn if
ever adopted all speak S3),
priced for ~100 GB–1 TB, and cheap *restore* traffic — restore drills are
part of the design, so egress-free matters more than the last cent on
storage.

| Provider | Storage/TB/mo | Egress | API ops | Notes (verified 2026-08-22, official pages) |
| --- | --- | --- | --- | --- |
| Backblaze B2 | $6.95 (was $6; 2026-05-01) | free up to 3× avg stored/mo, then $0.01/GB | **all classes free** (since 2026-05-01) | S3 API; no minimum duration; proven with barman in legacy tooling |
| OCI Object Storage | $25.50 (Standard); PAYG free: 10 GB Std + 10 IA + 10 Archive | counts in the tenancy's 10 TB/mo free pool; **$0 in-region to the OCI node** | $0.0034/10k, first 50k/mo free | only interesting co-located with an OCI cloud node; IA 31-day / Archive 90-day min retention |
| Cloudflare R2 | $15 (Std) / $10 (IA) | $0 always | A $4.50/M, B $0.36/M (1M/10M free) | IA tier is a trap for churny data (min duration + retrieval fee + 2× ops) |
| Wasabi | $7.99+ (1 TB minimum billed) | $0 (fair use: egress ≤ stored) | free (fair use) | 90-day min storage duration — structurally hostile to churny backups at our size |
| AWS S3 | $23 | 100 GB/mo free then $0.09/GB | PUT $5/M, GET $0.4/M | anchor only; a single 300 GB restore ≈ $27 of egress |
| AWS S3 Glacier Deep Archive | $0.99 (us-west-2, 2026-12-31) | as S3, and $0.0025/GB to $0.02/GB to take an object out of the archive | $50/M to move one in; a request to take one out $25/M to $100/M | an object is read 12 to 48 hours after it is asked for; 180-day min storage duration |

**Decision (2026-08-21, re-affirmed with verified numbers 2026-08-22)**:
**Backblaze B2 as the backup bucket**, now with a stronger case than when
chosen: since 2026-05-01 *every* API class is free, which is exactly the
dimension restic-style churn stresses. R2 Standard is the named alternate
if B2's 3×-stored egress allowance ever bites.

**Placement rule (2026-08-22)**: the **backup** bucket must not live
with the provider whose loss it insures — OCI tenancy termination is an
enumerated risk (nodes.md §3.1), so cluster backups stay on B2
regardless of where the cloud pool lands. The bucket, its keys and its
lifecycle rules are Pulumi-managed, declared by the `physical` stack
(`BackupBucket`).

**The archive bucket is on AWS**, `aetf-kluster-archive`
(`conventions.backup.BUCKET_ARCHIVE`), beside B2 and not in its place. It
holds the restic repositories of files that are written once and read back
only after a loss, today those of immich's library (§5 item 5), and keeps
what is heavy in them in S3 Glacier Deep Archive.

-   **Why not B2**: at 0.75 TB it costs about $0.75 a month, and B2
    $5.21. It pays for that at a restore, which such a copy expects never
    to need: about $70 for the whole of it, most of it the transfer out, and
    up to 48 hours before the first byte.
-   **Why nothing else is in it**: a database's recovery and a claim's restore
    read what they stored at once, each of them on a drill's clock, and Deep
    Archive hands out nothing for hours.
-   **The bucket archives by size.** restic's `data/` holds packs of files,
    which only a restore reads, and packs of trees, which every backup does,
    and VolSync has no way to have restic store the two in two classes
    ([upstream's issue](https://github.com/backube/volsync/issues/2247)).
    So the repositories are written in packs of `64 MiB`
    (`conventions.backup.ARCHIVE_PACK_MIB`), and a lifecycle rule moves what
    is over that size under a repository's `data/` to Deep Archive: every
    full pack is, and no pack of trees while one backup writes less than that
    of them. What is smaller, and over 128 KiB, goes to S3 Glacier Instant
    Retrieval, which is read at once. The index, the snapshots, the keys and
    the locks stay in S3 Standard. Both rules are of 0 days, which S3 rounds
    up to the next midnight UTC
    ([lifecycle rules](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intro-lifecycle-rules.html)),
    so the library's packs, about 11,000, cost $0.55 once to move, and up to a
    day in S3 Standard, another $0.60.
-   **The limit is the size of the trees**, which for the whole library is
    22 MB: one backup writes all of them where it is the first, or where the
    device number of the mount has changed (§5 item 5). They grow with the
    files and reach `64 MiB` at some 2.2 TB. Before that the pack size is
    raised, which archives nothing anew and leaves what is archived. The size
    is read in the yearly drill (operations.md §12.6).
-   **VolSync's own prune never comes due.** By its defaults it writes partly
    used packs anew, for which it reads them, and on an archived one it hangs.
    A job prunes once a year in its place, and drops whole packs alone (§5
    item 5).
-   **The bucket is versioned**, and a version goes 30 days after it stopped
    being the current one, as in the buckets on B2. The writer's key deletes
    no version (credentials.md §3), so what it deleted can be taken back for
    as long. How far back the files go is the snapshots' to say.
-   `apps` declares it beside immich (`kluster.components.backup.archive`),
    through a provider that accepts the recorded account alone.

**The databases have a bucket apart**, `aetf-kluster-backup-databases`
(`conventions.backup.BUCKET_DATABASES`), declared beside the shared
bucket, `aetf-kluster-backup`, with the same lifecycle floor and the
writer keys of the barman family. Every database archives to it (§5). The
backup bucket, where another document names it, is the shared one, and
what follows is of the buckets on B2.

These are not the installation's only buckets. Every other bucket is
declared by the stack it serves, beside what it serves, and one on OCI
holds only what is staged there on the way to an image import, which
is nothing the placement rule insures. Today those are the archive bucket
above, and:

-   the state backend's dump bucket on the same B2 account
    (`kluster-state-backend`, physical/state-backend.md §5);
-   the OCI Object Storage bucket the state backend's boot image is
    imported through;
-   the OCI Object Storage bucket in `physical`'s compartment that the
    cloud nodes' Talos image is imported through (declarative/physical.md
    §1).

The state backend's buckets are declared by the `state-backend` stack,
whose state is committed to this repository rather than kept in the
backend it creates (framework/ci.md §1).

**Backup-integrity rules (2026-08-23)** — backups are the actual HA
mechanism (§5), so backup *deletability* is a first-class threat
(architecture.md §4.1): a compromised app namespace or CI job must not
be able to destroy the safety net it lives inside.

-   Each backup bucket keeps **prior file versions ≥30 days** (B2
    lifecycle: hide, then delete) — restic/barman deletions become
    recoverable hides, which is the ransomware/fat-finger floor. Costs
    a modest storage overhead on churn; that is the price of the floor.
-   Keys are **prefix-scoped per consumer**, each with the capabilities
    its consumer needs and **never `deleteFiles`**: an app's restic key
    reaches only `volsync/<its-namespace>/…`; barman's
    (`cnpg/<namespace>/…`), the monitoring stack's `vmbackup` key
    (`vm/<namespace>/…`) and the etcd snapshots' keys (`etcd/`)
    likewise. A store's writer key is `listFiles + readFiles +
    writeFiles`. One key per family of each backed namespace, from the
    census `conventions.backup.BACKED_NAMESPACES`, minted by
    `physical` on the family's bucket (`BackupFamily.bucket`).
    (restic/barman need list+read even to *back up*, and `vmbackup`
    lists the destination to upload only what it lacks — a literally
    write-only key cannot work — and their prunes still run in-cluster
    per the retention classes: without `deleteFiles`, a B2 deletion
    degrades to a **hide**, which the ≥30-day lifecycle rule purges.
    Retention semantics are preserved while nothing in automation can
    destroy a version before it ages out.) A key whose consumer keeps a
    store in the bucket — restic, barman, `vmbackup` — also carries
    `listBuckets`: each of them reads names that may not exist yet and
    takes only a 404 for absence, and B2's S3 API answers a read of a
    missing name with 403 instead unless the key holds `listBuckets`
    ([bisected over single capabilities](https://github.com/kopia/kopia/issues/5329)),
    so without it a store's first backup cannot start. On a key
    restricted to the one bucket, `listBuckets` reads that bucket's own
    settings and grants nothing on files. The etcd snapshots have two
    keys, neither with `listBuckets`. The uploader's is `writeFiles`
    alone, since `talos-backup` puts the object and reads nothing. The
    reader's is `listFiles + readFiles` and writes nothing. It is the
    key the etcd restore-verify lists the prefix and downloads the
    newest snapshot with, a reader that lands after its ciphertext
    (credentials.md §1 rule 6). Both a recovery and the restore-verify
    take the newest name, so whatever runs with the reading key must not
    be able to write one. **No delete-capable key
    exists in any automation**; the B2 account's master key is an account root in
    the operator's personal estate — deliberately not in the seed kit
    (credentials.md §2) — and is borrowed only to re-seed, account 2FA
    on. The micro's pg_dump uploader is write-only too, on the state
    backend's own bucket (`writeFiles` alone — it keeps no index,
    state-backend.md §5).
-   **The etcd snapshots' retention is the bucket's.** A second
    lifecycle rule, on `etcd/`, hides a snapshot 14 days after its
    upload (`conventions.backup.ETCD_SNAPSHOT_RETENTION_DAYS`), and
    nothing prunes the prefix: its writer key deletes nothing, and no
    code hides a snapshot. That rule's prefix overlaps the whole-bucket
    rule's, and B2 evaluates every rule whose prefix a file's name
    starts with and applies, for each property, the smallest value any
    of them sets
    ([lifecycle rules](https://www.backblaze.com/docs/cloud-storage-lifecycle-rules),
    "Overlapping Prefixes"). The `etcd/` rule sets only the hide and
    the whole-bucket rule only the purge and the cancellation of
    unfinished uploads, so a snapshot takes each from the one rule that
    sets it: listed for 14 days, then kept hidden for the 30-day floor
    above. A hide on a timer is safe on this prefix because every
    snapshot is a whole backup on its own. In a restic repository, a
    barman archive or a `vmbackup` copy an old file can be part of the
    newest backup, so their prefixes carry no hiding rule, and a timed
    hide there would delete live backups on a schedule.
-   Verification item (physical.md §6): a scoped key must fail to
    list/delete a foreign prefix.

**New rule: which bucket a family belongs in.** A listing is priced by
what sorts after its prefix. Backblaze does not document this. It is what
its answers' times show: at 1,000 names to a page, the default of S3
clients, a prefix that holds nothing answers in 0.2 s where it sorts
after the hidden versions under `vm/`, and in 10 s where it sorts before
them. So a listing is taken to read on past its prefix, hidden versions
included, until the page it asked for is full or the bucket ends.
`rclone` here asks for shorter pages (`kluster.lib.bucket.LIST_CHUNK`),
which fill sooner; barman, restic and `vmbackup` ask for their own.

A family whose consumer lists once for each object it reads has a bucket
of its own. A family added to the shared bucket states, at its member of
`conventions.backup.BackupFamily`, which prefixes sort before it, since
their listings run on into it.

The databases are the family with a bucket of its own: a recovery lists
once for each WAL file it replays, and `cnpg/` would sort before every
other prefix of the shared bucket, among them `vm/`, where the metrics' copies
leave their hidden versions. Inside their bucket, one database's listing
still passes the versions of the databases named after it. Should a
listing there take over 1 s, the answer is a bucket for that database.

## 5. Backup architecture (the actual HA mechanism)

Per nodes.md §5, durability = declarative rebuild + backups + drills:

1.  **etcd**: hourly snapshots from the Talos control plane, shipped to
    `b2://…/etcd/`, retained ~14 days — taken in the cluster by
    `siderolabs/talos-backup`, the CronJob `etcd-snapshot` in a
    namespace of its own, `etcd-backup`, which `k8s-base` declares
    (`components.backup.etcd`).
    -   **Placement**: a free pod, which the scheduler places on any
        node (declarative/workloads.md §1). The snapshots go on through
        an outage of the home site without a constraint, since the
        scheduler places no new pod on a node that is not ready. The run
        works in a memory-backed directory of its pod, since a control
        plane's disk is etcd's own (nodes.md §1.2).
    -   **Credentials**: it speaks Talos with a certificate Talos issues
        it for the `os:etcd:backup` role alone and renews by itself, and
        writes with the `etcd` scope's writer key, sealed strict into
        `k8s-base` as `writer-etcd`; the key writes under `etcd/` and
        cannot list, read or delete. Reading the snapshots back is the
        `etcd-reader` scope's key, `listFiles + readFiles` on `etcd/`,
        sealed strict into `k8s-base` as `reader-etcd`, and read out of
        `physical`'s state by `etcd-snapshot fetch`.
    -   **A run**: one snapshot, refused without etcd's hash trailer,
        encrypted with age to every escrowed backup generation in
        `src/kluster/lib/state_backend/machine/backup-recipients.txt`,
        the recipients the state backend's dumps are encrypted to, and
        after them to the restore-verify's own recipient,
        `src/kluster/conventions/etcd-drill-recipient.txt`, and
        uploaded. Every step's error ends the run non-zero, so a run that
        succeeded is an object uploaded.
    -   **The object**: `etcd/kluster-<RFC 3339 UTC>.snap.age`, such as
        `etcd/kluster-2026-11-17T06:05:00Z.snap.age`. The stamp is
        fixed-width, so name order is time order. The object carries
        nothing beside the snapshot, no file info, so no revision is
        recorded with it: a recovery reads the revision off the
        decrypted file, with `etcd-snapshot fetch`.
    -   **Liveness**: the scheduled-job rule family watches it
        (operations.md §4), and its playbook is operations.md §7.1.
    -   **The restore-verify**: the CronJob `etcd-restore-verify`, in
        the same namespace, reads the newest snapshot back daily, the way
        a recovery would. Its first container, `fetch`, lists `etcd/`
        with `reader-etcd`, through `rclone` in `rclone`'s own image, and
        takes the newest snapshot named for the snapshot job's `max_age`
        ago or later, an hour and a half, so an empty window is a stale
        bucket read independently of the snapshot job's own status; and
        downloads it. The second, in the `etcd-age` image this
        repository builds (`docker/etcd-age.conf`), holds no key to the
        bucket. It decrypts the snapshot with an age identity of its own,
        `etcd-drill`, which no escrow holds and which opens nothing the
        escrowed generations do not; restores it with `etcdutl`, which
        checks etcd's hash; and starts a scratch etcd on the restored
        member, listening on `127.0.0.1` inside the pod, which has to
        answer healthy and hold `/registry/namespaces/kube-system`. It is
        a free pod, which the scheduler places on any node, with its
        working directory in memory, so the decrypted snapshot never
        reaches a disk. Its playbook is operations.md §7.2.
    -   **Sealed values**: the snapshot job's key and the
        restore-verify's two values are sealed into `k8s-base`, which
        declares each CronJob with them and stops at the read of a value
        it does not hold (credentials.md §1 rule 6). Snapshots taken before the `k8s-base`
        apply that added the restore-verify's recipient carry the
        escrowed generations alone, and leave the listing within 14
        days.
    -   **The restore**: Talos's `bootstrap --recover-from`, from the
        snapshot `etcd-snapshot fetch` takes out of the bucket: the
        newest by name, or the newest of a name's start, a version the
        bucket hides included, decrypted, its hash checked and its
        revision read. The runbook is operations.md §3.7, to be drilled
        both in place and onto substitute nodes (the CP cold-standby
        path, nodes.md §5 Tier 0).
2.  **Volumes**: VolSync restic backups on every working-state PVC
    (§3.1), same bucket, retention by class
    (declarative/workloads.md §3). Installed by the `k8s-base` stack;
    each `claim` under a class declares its `ReplicationSource`
    (`kluster.components.apps.storage`), and its freshness is the
    backup-freshness family's (declarative/workloads.md §3).
    -   **Whether a copy is empty** is the backup-size family's: the files
        each sync's mover read, which the backup-sizes reader in
        `monitoring` reads off the source's status
        (`kluster.components.monitoring.backup_sizes`). A copy that
        succeeded read every file under the claim's root but
        `lost+found`, and the mover skips a claim that holds nothing,
        which VolSync records as a sync that succeeded. Copies that read
        no file for longer than a day raise `BackupEmpty`, which is how a
        backup that copies nothing is told from one that works
        (operations.md §12.1). A claim that may be empty is declared as one
        (declarative/workloads.md §3).
    -   **The repository** is at `conventions.repo_path` of the
        namespace and the claim's base name, `volsync/<namespace>/<name>`.
        A land retried after a revert initializes the path again once its
        rollback has hidden the first land's repository (below).
3.  **CNPG**: one instance per database, its archive in the databases'
    bucket (§4), and a monthly restore drill, all declared by the
    database shape on the application base
    (`kluster.components.apps.database`, declarative/workloads.md §4).
    -   **The archive**: the Barman Cloud plugin archives WAL
        continuously and takes base backups on the database's retention
        class's schedule, kept for the class's reach, to
        `conventions.repo_path` of the namespace and the archive's
        server name, `cnpg/<namespace>/<server_name>/`, under the
        namespace's writer key of the barman family, sealed. The server
        name defaults to the database's name and moves to a new server
        name on a PostgreSQL major upgrade (declarative/workloads.md §4).
        Barman archives a new cluster only into a server's path that
        lists no archive, so a land retried after a revert archives there
        once its rollback has hidden the first land's archive (below).
    -   **The standing form: a database starts from its own archive.**
        From its first completed base backup on, a database declares
        that archive as its origin (`OwnArchive`), and its `Cluster`,
        whenever it is made again, recovers what its archive holds and
        goes on archiving to the same path under the same server name.
        Over an archive with no base backup the recovery fails: the
        database never starts, and no empty one is served in its place.
        The origin is read only as the `Cluster` is made, so a change of
        it leaves a running database as it is.
    -   **A recovery can stop short, and nothing reports it.** Where the
        store does not answer, or answers with a `5xx`, the recovery
        waits: the sidecar asks again for the WAL file it needs, for a few
        minutes, and the recovery goes on once the store answers. A file
        the store still does not answer for, or one cut off while it comes
        down, ends the recovery as the archive's end does, and the
        database then starts with less than the archive holds, on a
        timeline every later recovery
        follows. The defect is CNPG's, and the asking again a layer for
        it: `kluster.components.apps.database` states its extent beside
        what removes it (`_STORE_RETRIES`), and
        `tests/test_cnpg_layers.py` fails at a release of CNPG or of the
        plugin that nobody has read. Asking again after a `5xx` takes a
        second layer, for a defect of the sidecar's S3 client, which
        states its own extent and end (`_STORE_CHECKSUMS`).
    -   **New rule: after a loss, an application returns only once its
        database's recovery is read as whole, or a person has kept it by
        name on the timeline it came back on.** A later recovery that stops
        short holds the application again. `make-again` reads it, with the
        application at zero, and compares where the recovery left each
        earlier timeline with the end of what the archive lists of that
        timeline. A recovery that reached the end left the timeline inside
        its last whole segment or at that segment's end. One that left it
        earlier stopped short, and one that left it later, or where it
        began, went on along the timeline before it and is short as well.
        `kluster.scripts.make_again.verdict` states the comparison, and
        operations.md §3.8 what a person does with each reading. The chain
        of a rebuild starts every application without it, so `make-again`
        is run after it (operations.md §3.5).

        This is a layer for the same defect. It is `verdict`, the `--keep`
        of `make-again` with the reading its `run` makes before it gives an
        application back, `backup-bucket hide --timeline`
        (`kluster.scripts.backup_bucket.timeline`), and the passages of
        operations.md §3.8 on a short recovery. It goes once a recovery
        fails where a fetch failed.
    -   **One database writes under a server name.** Barman's check is
        skipped for `OwnArchive` alone, since the path then holds the
        very history the database continues. That holds while one
        database writes there. A return to a volume from before a
        recovery is a second history, so its archive is hidden first
        (`backup-bucket hide … --live`, below) and a base backup is taken
        at once.
    -   **No standby**: a second instance would share the first's site,
        node and disk, so durability is the archive, and the drill is
        what proves it.
    -   **The drill**: a CronJob beside each database recovers a
        throwaway cluster from the newest base backup in the archive
        and the WAL after it, checks that it left recovery and holds
        the application's rows and extensions, and removes it; its
        playbook is operations.md §9.1.
4.  **Metrics history**: the monitoring stack's VictoriaMetrics stores,
    each copied hourly and incrementally by `vmbackup` to
    `b2://…/vm/monitoring/<store>/` (`conventions.repo_path`)
    under the `vm` family's writer key, which `credentials` seals into
    `k8s-base`, the stack that declares the monitoring stack, with the
    backup jobs and the restore. `vmbackup` copies from an
    instant snapshot of hard links to immutable parts, because a
    file-by-file copy such as VolSync's is not consistent for a store
    that merges and deletes its parts while the copy runs. The restore
    path is `vmrestore` into an empty data directory before the store
    starts, and a backup that cannot be read keeps the store down rather
    than letting it start empty over a history that exists. A restored
    store deletes what its retention no longer keeps, as one that never
    stopped does, and keeps the rest of the copy, however old the copy.
    -   **A store's claim is the operator's to make, and making it again
        is the whole restore.** The operator makes a claim where a
        `VMSingle` has none, of the class and the size its spec names. Of
        one that exists it changes the size alone, upward, where the
        claim's class allows it: another class in the spec is neither
        refused nor reported, and waits until the claim is deleted
        (`factory/vmsingle/vmsingle.go`, `createStorage`, and
        `factory/reconcile/statefulset_pvc_expand.go`, `modifyPVC`, at
        operator v0.74.0). So a lost node's claim of `local`, deleted
        with its `Node` (§3.4), and a claim deleted to change its class
        come back the same way: the operator makes the claim when it next
        reconciles the store, the store's pod is placed, and its restore
        fills it.
    -   **A claim goes only once no pod that names it is left**, a
        finished one included: a backup run's pod mounts the store's
        claim and stands as long as its Job does, so it holds the claim
        as the store's own pod does (`podUsesPVCForDeletion`,
        `pkg/controller/volume/pvcprotection/pvc_protection_controller.go`,
        Kubernetes v1.36.3). A claim deleted by hand therefore stays in
        `Terminating` until those pods are deleted too. A lost node's
        claim needs nothing by hand, since the pod garbage collector
        deletes every pod of a `Node` that is gone.
    -   **A restore's length depends on the node.** The store's
        containers write in the `blockio` class `etcd-disk-writer`, which
        on a control plane holds each to
        `conventions.ETCD_DISK_WRITER`, 0.8 MB a second (nodes.md §1.2):
        about 20 minutes for each GB the backup holds, and so about 8
        hours for the history once it holds its two years, 24 GB at the
        rate read on 2026-12-20. The worker has no such cap. With the
        worker up, the scheduler places a store there, since it scores a
        node by what it has left free. A store placed while the worker is
        away restores on a control plane, and stays there. Once the
        worker is `Ready` and its pool offers room for the claim
        (operations.md §12.2 step 3 reads it), one still restoring is
        made again: its claim is given up as operations.md §6.2 step 6
        does. Still restoring is a pod in `Init` whose `restore-check`
        log ends in `is restored into /victoria-metrics-data`. It has not
        started, so its claim holds nothing the bucket does not. One that
        has started is left where it is, and its log reads `holds data`
        when its pod is made again.
5.  **NAS data**: stays under the NAS's own backup regime — out of
    cluster scope, but media moving onto NAS PVs must not silently drop
    out of that regime. (hath's cache is deliberately outside *every*
    backup regime — §3.3.) A directory whose loss with the NAS is not to
    be borne is backed up to the archive bucket as well (§4), through a
    read-only `nas_claim` over it under a retention class.
    -   **Today those are immich's originals and its uploads**,
        `Immich/library` and `Immich/upload`, each a repository of its own
        under `PRECIOUS`, so the files go back as far as the database does.
        immich makes its thumbnails and transcodes again from the originals,
        and its database has an archive of its own (item 3).
    -   **It is a backed claim's backup** (item 2, §3.1), by the same mover
        and with the same alerts, and differs in four things: its bucket; the
        size of its packs; a prune that never comes due; and `copyMethod:
        Direct`, which reads the files where they are, since a static volume
        has no clone. immich may write beside it, and a file that was half
        written is whole in the next copy.
    -   **Where the directory is missing**, as with its dataset not mounted,
        the mover waits, and `BackupStale` says so. One that is there and
        empty is skipped, and `BackupEmpty` says so. Either leaves the
        snapshots as they were.
    -   **What is sent is what is new.** A file that was renamed or moved, or
        is there twice, is stored once, so a changed storage template sends
        names alone.
    -   **The trees may be written anew on any day**, 22 MB of them for the
        whole library, since restic keeps the device number of the mount
        with every file. The number stays only while a pod on the worker
        holds a read-only mount of the same dataset. Where none does, each
        copy mounts it anew and is given the lowest number that is free.
        Every day's trees are under the limit of §4, and a year's come to
        8 GB, three cents a month. **They also fill the mover's cache**, which
        keeps each until the cleaning drops it from the repository, and a
        copy whose cache is full fails. So the cache of the originals is
        `10 GiB` (`immich.COPIED`), which holds a year of them and the 42
        snapshots kept from before. Nothing tells ahead of a full one:
        `ClaimFilling` needs a quarter of an hour of readings, and a mover
        mounts its cache for about a minute a day. What tells ahead is the
        cleaning's own alert, which fires when the year's run fails.
    -   **The first copy sends 750 GB**, over about 15 hours at the 14 MB/s
        of the uplink, which every name served from home shares. VolSync
        gives restic no rate to hold to, so it is started in the evening,
        by the time of the land that declares it (operations.md §12.6).
    -   **What is no longer used is dropped once a year**, by a CronJob for
        each repository, `<name>-archive-cleaning`, which drops the packs in
        which nothing is used. A pack that one wanted file shares stays
        whole, so what it frees is near nothing for photos deleted here and
        there, and about half for a run of them. What is kept costs a cent a
        month for 10 GB.
    -   **It is restored by a person**, in the steps of operations.md §12.6,
        which also has its drill and the way to erase a file for good.
6.  **A volume's copies are read on no clock.** A backed claim's backup
    is judged by its age and by not being empty (item 2); its restore is
    proven by the change that alters the restore's path, and by the
    whole-cluster rebuild drill, which holds each claim to the snapshot
    it took last, except where it drills the run after an actual loss.
    The rule, and the restores that are drilled on a
    clock, etcd's, the databases' and the state backend's, are
    operations.md §4.

**A land's rollback hides what the land wrote to the backup buckets.** A land
that is reverted (rfc-008 §3.6) leaves its backed claims'
repositories and its databases' archives in their buckets, and nothing is
restored from them: the rollback restarts the legacy application on its
own data. A land retried after it writes the same paths (items 2 and 3),
and neither store starts on a path that holds one: restic opens a
repository only under the password that initialized it, and the retried
land's password is new, while barman archives a new cluster only where no
WAL is listed. So once the apply of the revert has deleted the
application's namespace, the rollback hides each of those prefixes, from
the checkout root:

    mise x uv -- uv run backup-bucket hide <namespace> --claim <base name> … --database <server_name> …

`backup-bucket hide` reads the namespace's writer key of each family
out of `physical`'s state, as `etcd-snapshot fetch` reads the snapshots'
reader key. It hides every name under the `conventions.repo_path` of each
claim and of each database's archive server name (`<server_name>`, the
database's name by default, item 3), each in its family's bucket
(`BackupFamily.bucket`), with `rclone delete`: a deletion by name,
which B2 makes a hide and which the key's `writeFiles` allows (§4). A
hidden name is missing from the listings restic's `init` and barman's
emptiness check read, and a read of its current version answers 404, so
each store takes the prefix as empty. The hidden versions stay stored for
`BACKUP_VERSION_RETENTION_DAYS`. It refuses while the namespace exists,
read with the kubeconfig in `physical`'s state. A repository hidden under a
source that still runs is lost without a sign: its next sync initializes
the path again and succeeds, and the history leaves the bucket with the
lifecycle rule. A prefix that still lists a name after the hide is refused
too. `--live` hides all the same, for a source that cannot open what the
prefix holds and so writes nothing (step 1 of `BackupStale`, below), and
for a database that returns to a volume from before a recovery (item 3).

RPO: ≤1 h for etcd, ~0 for CNPG (WAL), ≤1 h for the metrics history, and
for a volume the period of its retention class's schedule
(`conventions.backup.RETENTION_CLASSES`): ≤24 h under the daily `STANDARD`
and `PRECIOUS`, ≤7 days under the weekly `BULKY`. A copy its application
refuses costs one period more, since the restore then takes the copy
before it (operations.md §3.8). RTO: rebuild either site from Pulumi +
backups in ~1–2 h hands-on. immich's originals, after the loss of the NAS,
take up to 48 h to leave the archive and then their download, about 15 h at
14 MB/s; until then immich does not start, since its library is not there.

**`BackupStale`**, `routine`: a backup whose last success is older
than its retention class allows (`conventions.backup.RETENTION_CLASSES`,
the rule `components.monitoring.rules` declares per class), so a
restore of it now loses more than the RPO above. One rule per class,
told apart by its `class` label, and one alert per backup, told apart
by its `namespace`, its `name` and its `customresource_kind`:
`ReplicationSource` for a volume (item 2), its last sync; `ObjectStore`
for a database (item 3), its newest base backup, or the store's
creation where it holds none. The etcd snapshots and the metrics
stores are not under it: the scheduled-job family watches them
(operations.md §7 and §6.2). From the root of the checkout, with
`<namespace>` and `<name>` the alert's:

1.  **A volume.** `mise x -- kubectl -n <namespace> get
    replicationsource <name> -o yaml`. `.status.lastSyncTime` is the
    last success, `.status.nextSyncTime` the run the schedule asks for
    next, and `.status.latestMoverStatus` the last run's result and the
    tail of its log.
    -   **A last run that failed**: the log names why. The mover's
        Job, `volsync-src-<name>`, is the run under way, and while it
        stands, `mise x -- kubectl -n <namespace> logs
        job/volsync-src-<name>` is its whole log. The bucket refusing the write is the
        namespace's writer key, in the Secret the source's
        `.spec.restic.repository` names, which a SealedSecret the
        controller cannot open never creates; `credentials derived
        b2-writer seal` seals it again (credentials.md §4).
        `failure connecting to repository, incorrect password` is a
        repository that the password in state does not open, whose
        likeliest cause is a land retried after a revert whose rollback
        did not hide the first land's repository. `mise x uv -- uv run
        backup-bucket hide <namespace> --claim <repository> --live`,
        with the repository the source names, hides it, and the source's
        next sync initializes the path. A mover pod
        that stays `Pending`, `mise x -- kubectl -n <namespace> describe
        pod -l job-name=volsync-src-<name>`, waits on its claim's node.
    -   **No run since the last success**: a next sync in the past, or
        none, is a source VolSync is not scheduling. Its conditions say
        why, and VolSync's own log is
        `mise x -- kubectl -n volsync-system logs -l app.kubernetes.io/name=volsync`.
    -   **A lock that a killed copy left.** The log ends in `unable to create
        lock in backend`, and `repository is already locked` by another pod.
        restic removes its lock when it is stopped and not when it is killed,
        by its memory limit or with its node, and no later copy sets an old
        lock aside: its files are saved, its `forget` fails, and so does the
        sync. Once no pod named `volsync-src-<name>-…` runs, and half an hour
        after the time the log names, VolSync is told to unlock ahead of the
        next copy, by a word it has not been given before: `mise x -- kubectl
        -n <namespace> patch replicationsource <name> --type merge -p
        '{"spec":{"restic":{"unlock":"<today>"}}}'`.
    -   **A claim on the NAS** whose mover's pod stays in
        `ContainerCreating` waits for its directory: the dataset is mounted,
        or the export repaired (physical/homelab-host.md §5). AWS refusing
        the key, `AccessDenied` or `InvalidAccessKeyId`, is answered by
        `credentials derived aws-archive-writer mint` and a land of the stack
        file (credentials.md §4).
    -   **`no space left on device`** in the log of a claim on the NAS is its
        cache, full of trees. The cleaning is run by hand (operations.md
        §12.6), and the next copy drops from the cache what it dropped. Where
        that frees too little, the cache is made larger (`nas_claim`'s
        `cache`), within what the pool has left
        (`conventions.HOMELAB_POOL_DISK_GIB`).
    -   **`The operation is not valid for the object's storage class`** in the
        log of a claim on the NAS is a backup that needs an archived pack, as
        none does while the trees are under their limit (§4). The pack size
        is raised (`conventions.backup.ARCHIVE_PACK_MIB`), and the packs of
        trees that were archived are restored as operations.md §12.6 restores
        others, for the copies to read until the next drill.
2.  **A database.** `mise x -- kubectl -n <namespace> get objectstore
    <name> -o yaml`: `.status.serverRecoveryWindow` holds each server
    name's last successful base backup. `mise x -- kubectl -n
    <namespace> get backups` lists the database's base backups with
    their phase and error.
    -   **Backups that fail**: the error names why. A store the
        plugin cannot write is the store's credential, the Secret
        `<name>`, the namespace's writer key sealed; the seal above
        writes it again. The operator's log is
        `mise x -- kubectl -n cnpg-system logs -l app.kubernetes.io/name=cloudnative-pg`.
    -   **A backup with no phase**: the operator cannot reach the
        plugin, so it starts no base backup and reconciles no database,
        while WAL archiving goes on. It makes no further backup while
        this one stands. The `Cluster`'s `.status.phaseReason` and the
        operator's log give the error. Where it is a TLS error, `mise x
        -- cmctl status certificate barman-cloud-server -n cnpg-system`,
        and the same for `barman-cloud-client`, say whether the pair is
        overdue (operations.md §14.1). A pair that is current is one that
        the running plugin did not take at its renewal: `mise x --
        kubectl -n cnpg-system rollout restart deploy -l
        app.kubernetes.io/name=plugin-barman-cloud` has it read the
        files again.
    -   **No `Backup` for a run that the `ScheduledBackup` made**, its
        `.status.lastScheduleTime` past the newest `Backup` listed: barman
        could not read that base backup's record in the bucket, and
        listed the archive without it. The plugin lists the archive
        every half hour, takes the last success from the list, and
        deletes the `Backup` object of a base backup the list lacks.
        The files stay in the bucket, and a recovery reads those and
        no `Backup` object. So the first list that holds the base
        backup again sets the last success right and resolves the
        alert, with nothing done, while the deleted `Backup` is not
        made again and nothing needs it. The sidecar's log, `mise x --
        kubectl -n <namespace> logs -c plugin-barman-cloud -l
        cnpg.io/podRole=instance --tail=-1`, has
        `Deleting backup not in the catalog` for each deletion, and
        `Unable to open backup.info file`, with the reason, for each
        time the retention, which runs ahead of the list and removes
        nothing then, could not read a record. Where the second keeps
        coming, the reason in it is what to repair.
    -   **No backup since**: the database's `ScheduledBackup` is not
        firing, `mise x -- kubectl -n <namespace> get scheduledbackup -o
        yaml`, its schedule and its last schedule time.
3.  **Repair** in the component that declares the claim or the
    database (`kluster.components.apps.storage`,
    `kluster.components.apps.database`), landed by a previewed apply of
    `apps`. Where the cause is outside the cluster — the bucket, the
    account — the backup resumes once it is answered.
4.  **Confirm**: the next run succeeds, the last success it records is
    inside the class's age, and the alert resolves at the next
    evaluation.

## 6. JuiceFS containment policy

JuiceFS is not banned; it is rationed. **The quarantine is the shape of
the deployment, not a warning label**: no cluster-wide CSI driver is
installed, so no `storageClassName` reaches JuiceFS and no app can adopt
it by accident. Each admitted workload gets its own filesystem, its own
metadata store on the same node as its mount, and its own object bucket,
mounted in-pod as a sidecar with requests sized from load rather than
from idle. A failure is therefore one app's failure, and the shared
mega-filesystem of the legacy cluster cannot re-form. Admission is the
gate; the containment is what admission buys you.

A workload may use it only if all of:

1.  It needs POSIX semantics over object-storage capacity (too big for
    local NVMe, not servable from NAS — e.g. a workload on a cloud node
    needing cheap bulk space).
2.  RWX/multi-node access or capacity is the actual requirement, not
    convenience.
3.  It gets its **own** filesystem and its own metadata store (per-app
    blast radius; no shared mega-filesystem like the legacy cluster), with
    automatic metadata backup to the object bucket enabled.

**Decision (2026-08-29): the census is zero.** No workload in the design
uses JuiceFS, so the policy above is a gate with nothing behind it and
the CSI driver stays uninstalled. Everything else: immich media on NAS,
the hath cache on a cloud block volume, qbittorrent on the home side,
backups to object storage directly.

The last candidate was the legacy VPS's syncthing replica (+ its dav
share, ~110 GB of the legacy cluster's 5 Ti PVC). **There is no cloud
replica** (ruled 2026-11-05, `kluster-ops#712`). Its role was an
always-reachable port for roaming clients, and every client already
holds a copy, so nothing needs the data in the cloud. The balancer's
peer port gives that reach to `syncthing`, the one instance, on the
homelab worker, and dav runs beside it.

That leaves the hath cache as the one cloud block volume, and these
are the rules a node volume lives by:

-   **The volume reaches the cluster without a vendor component in it.**
    The `physical` stack attaches it (`conventions.NODE_VOLUMES`), and
    the machine configuration of the node it attaches to mounts it: a
    Talos `UserVolumeConfig` named for the row, one XFS partition
    filling the disk that is not the boot disk, mounted at
    `/var/mnt/<name>` and found again on every boot by the partition
    label `u-<name>` that Talos wrote to it
    ([declarative/physical.md](../declarative/physical.md) §2). The same
    configuration labels the node with the volume's name, and the
    cluster sees a static volume over a directory of the mount (below).
    No OCI CSI driver, no cloud controller.
-   **The row's name is the dataset's identity**, in every place it
    appears: the OCI volume's logical name, the partition label, the
    mount path and the node label. A renamed row is therefore a
    protected volume deleted, which Pulumi refuses; moving a dataset to
    a new name is a migration, never an edit.
-   **Talos formats a volume only where its disk probe finds nothing.**
    Provisioning happens only while no partition labelled `u-<name>` is
    found. It takes the disk the selector matches when Talos' disk probe
    recognizes nothing on it, or free GPT space of 100 mebibytes or
    more. The probe knows GPT and a fixed set of filesystems, and no other
    partition table. So a disk holding one of those filesystems on the
    bare device is refused, while an MBR-partitioned disk, or one
    holding any other filesystem, reads as empty: Talos writes a GPT
    over it and formats it. **New rule:** a dataset is seeded only
    through its volume's mount on the node, never on a disk prepared
    elsewhere, and no disk holding other data is attached to a node
    that a volume row names. Once located, a partition carrying XFS is
    mounted as it is, and one carrying another filesystem is refused
    rather than mounted. A located partition on which the probe finds
    no filesystem at all is formatted. Either formatting loses the
    cache, which is accepted because it is preserved rather than backed
    up (§3.3), and neither passes in silence: the pod waits for a
    directory a formatted volume does not have, until a person makes it
    and the client reseeds (operations.md §10.4). The rule above is what
    keeps any other data off those paths. The dataset's own disk has
    free space only between an OCI resize and the node's next boot, when `grow` extends the partition
    into it. A disk re-attached in that window can gain a second, empty
    `u-<name>` partition, if Talos looks for the volume before the
    existing partition has been discovered, and every boot after that
    mounts whichever of the two it locates first. That sequence is read
    from Talos' source and has not been observed. **New rule:** a
    resized volume's node is rebooted before any detach of the volume
    and before any rebuild of the node. Nothing is encrypted: every key source Talos offers either
    binds the dataset to a machine that a rebuild replaces or puts the
    key in the instance's own metadata.
-   **New rule: a node volume reaches its application as a static volume
    over the directory its data lies in, which the volume's row names.**
    The application names the row, and `node_volume_claim` declares the
    volume and its claim. No provisioner makes the directory or its
    name, so a cluster made from empty has the data back with the two
    objects. The directory (`conventions.node_volume_directory`) is
    inside the mount and never its root, whose owner and mode Talos sets
    again at each mount: the kubelet would then walk every file of the
    volume to give it back to its pod's group (§2). The volume's node
    affinity is the node label with the row's name, so its consumer
    selects no node and lands on the node that carries the volume, and a
    volume that moves changes which node carries the label and nothing
    else.
-   **A volume that failed to mount cannot take the data.** Talos leaves
    the mount point behind on the node's own disk, and the directory
    inside it is not there, so the kubelet refuses the volume and the pod
    waits until the volume is back.

**Lifting the quarantine: the criterion is not on file.** Containment
has two levers and only one of them has a written test. *Admitting
a workload* is governed — the three clauses above, per app, in
writing (declarative/workloads.md §2) — and admitting one does not by
itself change the deployment shape: each is a sidecar with a filesystem
of its own, which is what the per-app blast radius means.
*Installing the CSI driver* is the lever with no test behind it. It is
refused today because the census is zero and there is nothing for a
driver to serve, but nothing here says at what census, or under what
guarantee, a driver would become the cheaper answer — so "should we install the CSI driver?"
currently resolves to "no" by default rather than by argument.

The criterion this needs is the §3.2 shape, and writing it is a decision
someone still has to make: a **count** (at how many simultaneously
qualifying filesystems do N sidecars cost more standing RAM than one CSI
controller plus its per-node agents — the standing-rent test of
nodes.md §4.4), and a **statement of what survives the change** (how
per-app metadata isolation and per-app failure domains hold up once one
driver mediates every mount, since that sharing is precisely what root
cause (b) came from — §1). Until both exist, the census staying at zero
is the whole reason the driver stays out, and growing the census is a
reason to write the criterion, not a license to skip it.

## 7. Alternatives Considered

-   **Longhorn replica=2 across sites** ("free" DR): every write pays WAN
    RTT synchronously; measured legacy homelab↔VPS latency makes fsync-heavy
    workloads unusable. Rejected on principle 3; async backup/restore covers
    the DR case at the RPO §5 states.
-   **Rook/Ceph**: proper distributed storage, but wants ≥3 storage nodes
    per site and an operational budget this cluster doesn't have. Strictly
    overkill for 2–3 nodes.
-   **Longhorn from day one** (the 2026-08-21 plan): rejected 2026-08-22
    in the economy pass — 2–4 GiB standing RAM + CPU reservations to keep
    a mobility affordance idling for events that historically happen
    about once a year. A backed claim that restores itself where its pod
    is placed (§3.1) covers the requirement at ~zero idle cost; Longhorn
    keeps documented adoption criteria (§3.2) instead of a default seat.
-   **OpenEBS Mayastor / local ZFS replication**: less turnkey than Longhorn
    for the one feature we're buying (S3 backup + detach/attach mobility);
    Mayastor's RAM/hugepages appetite is hostile to small nodes.
-   **NFS for everything homelab-side**: simple, but couples every workload
    to NAS uptime and punts on the cloud nodes entirely; kept narrowly for
    bulk media where it already excels.
-   **SeaweedFS / S3QL / s3backer** (from the 2025 vps-upgrade survey):
    unchanged verdicts — SeaweedFS's cloud modes lose either caching or
    encryption; S3QL is single-mounter; s3backer is a block device with the
    same mobility problems as any volume on a node. None beat "object
    storage direct where possible, volumes on the node + VolSync otherwise".
