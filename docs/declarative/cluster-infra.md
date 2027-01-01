# Declarative Design: the `k8s-base` Stack

How the in-cluster foundations are declared — the component set, its
install/dependency order, and the configuration points already decided
elsewhere (architecture.md for the network design, storage.md for
storage, nodes.md §4.4 for why this list is as small as it is). This is
the middle stack of [README.md](README.md) §1: everything cluster-scoped
that speaks the k8s API, consumed by `apps`.

> **Status**: designed 2026-08-22. What the stack declares is its
> program, `kluster.stacks.k8s_base`: its wiring is the census of what
> it installs, and its docstring the summary; §1 describes each part in
> its install order.

## 0. Scope and rules

-   Inputs: the kubeconfig, a config secret of the stack's own that
    `credentials derived sync --only kubeconfig` copies out of
    `physical`'s state, since a StackReference elides a secret across
    `physical`'s passphrase ([credentials.md](../credentials.md) §3); and,
    by StackReference, the outputs of the stacks below it that its
    components consume. Today every one is `physical`'s, asked for by its
    name in `conventions.PHYSICAL_OUTPUTS`, and they are of two kinds.
    The addresses the `internet` pool is made of: each
    cloud node's primary private IPv4 (`node_private_ips`), each node's
    GUA (`node_guas`) and the balancer's public IPv4 and IPv6
    (`cluster_endpoint`, `cluster_endpoint_v6`), each read so that
    anything but an address of its family stops the run naming the
    output (`kluster.lib.stack_addresses`). `delegated_prefix` is not read
    from `physical`; `worker-gua-sync` reads the worker's live global
    address and delegated prefix off the worker's host interface over
    `AF_NETLINK` (§2). And the OCID of each cloud
    node's volume (`volume_ids`) and of its primary VNIC (`vnic_ids`),
    which the pull of OCI's volume and VNIC series names its series by
    (§1 item 6), read so that anything but a map from each node's
    volumes to an OCID each, or from each node to an OCID, stops the run
    (`kluster.lib.stack_volumes`, `kluster.lib.stack_vnics`).
    A stack holding no
    copy of the kubeconfig, or a blank one, stops at the read and names
    that command (`kluster.lib.k8s.kubeconfig_from`). The program builds
    one Kubernetes provider from it and disables the package's default
    provider in its stack file (rfc-007 §3.1).
-   **Names: explicit for shared singletons, outputs for the dynamic.**
    Cross-stack-referenced singletons (StorageClasses, Gateways, pools,
    shared Secret names) get explicit `metadata.name`s with autonaming
    disabled — they are well-known singletons where autonaming only
    hurts (the legacy autonamed-PVC lesson) — and those fixed names live
    in `conventions`. Where autonaming is deliberately kept, the
    generated name is a machine fact and flows as a stack output. The
    point of minimizing outputs is CI: every cross-stack output widens
    the "stale downstream preview" window (ci.md §3).
-   **The component list is closed.** Every entry below pays standing
    rent (nodes.md §4.4); additions require the same justification in
    writing. Notably absent, on purpose: Longhorn (storage.md §3.2),
    JuiceFS CSI (storage.md §6), external-dns (architecture.md §6.4),
    prometheus-operator (replaced by VictoriaMetrics).
-   Namespaces belong to app components (`apps` stack); this stack
    creates only the namespaces of its own components.
-   **Every namespace this stack creates states its Pod Security
    level** in its `enforce` label. Talos enforces `baseline`
    cluster-wide and exempts `kube-system` alone, and `baseline` refuses
    the host network, the host PID namespace and host paths. So a
    namespace is `restricted`, the level workloads.md §1 gives an
    application, unless its component's pods need the host, and then
    `privileged`, with the reason in the component: the monitoring
    namespace (the node exporter's host network, PID namespace and
    paths, and the log agents' read-only mounts of the host's
    `/var/log` and `/var/lib`, as root, accepted under
    [threat-model.md](../threat-model.md) §4 on its second clause, since
    the operator from the same publisher already holds every Secret),
    `TopoLVM`'s (its pod on each node runs the node's LVM and mounts
    the host's devices and the kubelet's directories),
    `worker-gua-sync`'s (its pod runs with `hostNetwork: true` so
    read-only `AF_NETLINK` observes the worker's host interface IPv6
    addresses, including deprecated and tentative addresses),
    and NFD's and the GPU plugin's (device and host mounts). What installs into `kube-system` — Cilium and the sealing
    controller — stays under Talos' exemption. A chart whose pods need
    no host and still miss `restricted` has its security-context values
    set to meet it where the chart exposes them (reloader's container
    context, and the runner controller's pod and container contexts,
    each empty at its pin and set by the component, are today's
    instances), and takes `baseline`, with the reason, only where the
    chart does not (rfc-007 §8). Every such namespace is created through
    `kluster.lib.k8s.namespace`, which gives it `restricted` unless the
    declaration names a looser level with its reason (`LooserLevel`).
-   **A pod that sees the host's processes and does not hold its node
    runs as a user and group that no other pod and no process of the
    host runs as, and can become no other.** `/proc` opens a process's
    environment and its pod's files to a process of the same user and
    group, whichever Kubernetes namespace each pod is in. So its
    containers allow no privilege escalation and hold no capability, and
    its user stays the one it starts as. Today that pod is the node
    exporter, whose user, group and `fsGroup` are one number, stated
    once (`NODE_EXPORTER_USER`, `components/monitoring`), in place of
    its chart's default, `nobody`, which any pod is free to run as.
-   **A container that does not hold its node adds no `SYS_ADMIN` and
    keeps the runtime's seccomp profile**, unless its pod runs in a user
    namespace of its own (`hostUsers: false`). The `privileged` level
    refuses neither. The worker admits user namespaces, and what may make
    one there is what a container's profile allows (physical.md §2). A
    process that drops its capabilities still runs under that profile, so
    it could make one and hold every capability inside. Envoy's container
    is today's instance (§2).

## 1. Install order

The order is a real dependency chain, so a single `up` converges from
an empty cluster: every item after Cilium is behind it, and behind
whatever else its entry names, which is above it; monitoring (item 6) is
behind item 11 too, the class its held pods name.
Between components, it is encoded by Pulumi
`depends_on` and parent relationships; inside every chart, by the
classes its objects fall into (§1.2):

1.  **Gateway API CRDs — the experimental channel** (2026-08-24: the
    ExternalAuth HTTPRoute filter, GEP-1494, ships in experimental,
    not standard — §2) — must exist before Cilium starts its gateway
    controller.
2.  **Cilium** (§2) — the cluster has no CNI until this lands (Talos is
    configured `cni: none`; nodes sit NotReady between physical
    bootstrap and this step, which is fine — CI runs the stacks
    back-to-back, and nothing else can schedule anyway).
3.  **sealed-secrets controller** — fully self-contained (it draws a
    key pair at its start when it holds none), so it comes right after
    the CNI and every later component's credentials can be SealedSecrets
    (§1.1). Installed as
    `sealed-secrets-controller` in `kube-system`, the name and namespace
    `kubeseal` looks for unless told otherwise (rfc-007 §6.1). Nothing is
    sealed through it: a value is sealed to the committed certificate,
    and `kubeseal` run by hand takes it as
    `--cert src/kluster/conventions/sealing-certificate.pem`
    (credentials.md §4). Its key renewal is off
    (`keyrenewperiod: '0'`): the sealing key changes only when the
    installation changes it, never on the controller's schedule.
    Migration note: the legacy sealing key is restored
    into the new cluster *before* any legacy SealedSecret manifests are
    ported, or everything gets re-sealed (migration.md).
4.  **cert-manager** — ACME with Cloudflare DNS-01; the solver
    credential is a SealedSecret per §1.1 (a *separate*,
    minimally-scoped token from the one the pulumi-cloudflare provider
    uses); every later component may reference issuers. It is behind
    the sealing controller, whose chart defines the SealedSecret.
5.  **CNPG operator** (≥1.26 — the floor for declarative offline
    in-place major upgrades, workloads.md §4), **VolSync** —
    independent of each other; both before any app declares a
    database or a backup schedule. Beside the operator, the component
    declares the restore drills' admission policy,
    `database-restore-drill`, and its binding, cluster-scoped and
    running nothing, which hold the name, labels, annotations and
    `inheritedMetadata` of every database drill's cluster to the drill's
    manifest (workloads.md §4). They are behind the operator, whose chart
    serves the `Cluster` definition they judge. The operator and VolSync
    are both behind cert-manager, the operator because its Barman Cloud
    plugin declares cert-manager's objects. **The plugin** installs into
    the operator's own namespace, where the operator finds it, and behind
    the operator's chart. It reads the image of the sidecar it puts into
    each database instance's pod from an environment variable, once, at
    its container's start. Its chart fills that variable from a
    `ConfigMap` and puts nothing of the `ConfigMap` on the pod template,
    so a change to it alone would leave the running plugin building
    instance pods with the old image; the component puts a checksum of it
    there (`components.postgres.barman_cloud_values`;
    [style/pulumi.md](../style/pulumi.md), "Resources and their
    contents"). VolSync is behind the **volume snapshot definitions**
    (`snapshot.storage.k8s.io`, from `external-snapshotter`), which its
    controller watches whatever a mover's copy method (storage.md
    §3.1). `external-snapshotter` publishes them only in its source
    tree, so this repository keeps them as a file,
    `packages/crds/snapshot-definitions.yaml`, which `update_crds` writes
    (framework/pulumi.md §3.2), and they are a component of their own,
    `components/backup/snapshots.py`. Behind them, in the same module,
    is the **snapshot controller**, which exits at its start when the
    kinds are not served: the cluster-wide half of a CSI snapshot,
    which binds a `VolumeSnapshot` to the content a driver cuts and
    marks it ready. Its image is the `versions:image-snapshot-controller`
    pin, at whose tag the definitions are read, so the two are one
    release. It is declared as resources after the release's
    own files rather than applied from them, which install into
    `kube-system` and run an image by tag: one replica under leader
    election, placed by the scheduler, in a namespace of its own at
    `restricted`, its account granted the release's rules on the
    volume snapshot kinds and on the claims and volumes they are cut
    from. The volume group snapshot is off, by its feature gate,
    since the file serves none of its kinds, and the account holds no
    permission on them. Its requests are an estimate beside the
    declaration until a reading on the cluster replaces it. The
    snapshots it acts on are those of `TopoLVM`'s volumes (item 13).
    VolSync's component also declares the policy that sets the **held
    class on every mover** (item 11): `volsync-mover-priority`, a
    `MutatingAdmissionPolicy` with its binding
    (`components.backup.volsync`), on the Job VolSync makes for each. A
    mover is owed the class (storage.md §3.1), and VolSync has no field
    for it. The policy stops no mover. It fails open, so a Job it cannot
    evaluate is admitted as VolSync wrote it, and its mover runs at 0.
    The one refusal that does not cover is a 503 while an API server
    that has just started has not read its own schemas, and VolSync
    makes the Job again. It matches a Job's creation alone, since the
    template of a Job that stands cannot change. And it is behind the
    class, as all of VolSync's component is, since the API server
    refuses the pods of a Job that names a class it does not hold. It is
    a removable layer, removed once VolSync takes a mover's class, which
    a test reading the bundled definitions reports. What the removal
    deletes is listed where the layer is written.
6.  **Monitoring**: VictoriaMetrics (vmsingle + vmagent + vmalert) +
    grafana, PromQL-compatible replacement for the legacy
    prometheus-operator stack, from the VictoriaMetrics stack chart,
    with metrics-server beside it, both in the one monitoring component
    (`components/monitoring`). **The scheduler places it** within one
    stated constraint, the home site for a fact about nodes
    (declarative/workloads.md §1), which four pods state: alertmanager
    posts to Home Assistant at Home Assistant's own address, and vmagent
    scrapes the homelab host at its leg on the cluster VLAN (below),
    neither of which a cloud node reaches
    ([rfc-008](../rfc/rfc-008-workload-migration.md) §4.1). vmagent
    states it for its scrape of etcd too (below). vmalert states it by
    alertmanager, which it posts to: on a cloud node, a cut between the
    home and the cloud nodes would leave it nobody to tell, and the alert
    for that cut, `CloudNodesUnreachable` (operations.md §3), could not
    reach the phone. The issue receiver states it by alertmanager too,
    whose posts it takes, and because its writes to GitHub, over the
    home's uplink, are that alert's reading that the home has the internet.
    Each store,
    the two of metrics and the one of logs, is kept
    by its claim to the node the claim binds on, and runs at the held
    priority (item 11), and a metrics store's backup job, which mounts
    that claim, runs there at the same priority. The node exporter and
    the log agents run on every node, at `system-node-critical`, so no
    free pod placed first leaves them pending. Every other pod is free.
    Held at home, vmagent reads no cloud node while the home site is
    down or cut off, so their series for that time are lost rather than
    queued. **The stack's memory is planned at 1.2 GiB** (nodes.md
    §4.4), at the home site, as the sum of its requests.
    Every container the component runs, its jobs' and the ones that
    restore each metrics store before it starts among them, takes a
    request and a limit of CPU and of memory from
    `components/monitoring/memory.py`, a standing container's from the
    table there and a job's or a restore's beside it, since the scheduler
    may place every pod but those four on a cloud node;
    how the figures are sized is nodes.md §4.4. Grafana stays within the plan by
    reading its data sources, the three stores, from its own chart's
    configuration when it starts, which rolls it when they change,
    rather than through a second sidecar, and by downloading no plugin
    at start: the one it takes is a volume of its pod (below). **Two
    stores keep what is scraped**, so that every period of the last two
    years compares with every other
    ([Aetf/kluster-ops#790](https://github.com/Aetf/kluster-ops/issues/790)).
    The chart's vmsingle is the *recent* store: every series, kept 31
    days. The *history* store is a second vmsingle the component
    declares, kept two years, and written one class of series alone,
    which `HISTORY_CLASS` (`components/monitoring/stores.py`) declares
    and which holds series no reading defined today (below) selects.
    Among its series are what a node, etcd or a container consumes; how
    long an operation of etcd takes; the API server's requests, by count
    and in flight, and not how long they take; a pod's node, its
    requests and limits and its phase, which a reading attributes that
    consumption by; the workloads' state the per-wave gate reads; what
    hath's exporter counts of its client's log, and whether it answered
    its scrape; OCI's volume and VNIC series; and the recording rules
    under `kluster:`, from which a reading whose inputs the class leaves out is read, the
    API server's latency among them. vmagent writes that class to it
    through a second remote write, and vmalert writes its recording
    rules through vmagent, so they reach both stores the same way. The
    history keeps inputs rather than results wherever it can: a reading
    defined later is computed over every period on record.
    VictoriaMetrics' open-source release has one retention per instance,
    so a subset kept longer needs an instance of its own. **Every sample
    of the two years is kept whole**, and an older one is deleted: that
    release thins by no sample's age, and its dedup interval and its
    stream aggregation would thin the newest samples too. What the store
    takes stops growing at its two years. Whether every sample of them
    is kept, and of which series, is asked again where the size the
    store needs (`HISTORY_SIZE`) does not fit its node's pool without a
    larger disk ([operations.md](../operations.md) §12.4), or where a
    query of the history is refused for its memory. Grafana reads the
    history as a datasource of its own. The history store runs at the
    release the chart runs the recent store at, pinned beside its backup
    and restore images (`versions:image-metrics-*`). Its memory, a 150 Mi
    request, is a line of its own in the same table, beside the monitoring
    line (nodes.md
    §4.4), and a test holds it to that line's 150 Mi. **The recent store
    refuses a query that would take too much of its memory**, since every
    alert is evaluated from it, and a few wide queries asked by hand can
    fill it to where the kubelet slows it ([physical.md](physical.md) §2).
    A selector whose series and points pass the bound is answered with a
    message that says so ([operations.md](../operations.md) §6.5), and a
    stated number of requests run at once, which bounds what wide queries
    take beside its caches; the figures, and what they do not cover, are
    in `components/monitoring/memory.py`. A rule it refused would be an alert
    gone silent, so a test holds the query of every rule both stacks
    declare under the bound, and one whose evaluation keeps failing,
    whatever fails it, raises `RuleEvaluationFailing`, or
    `ManyRulesFailing` for all of them where ten or more do
    ([operations.md](../operations.md) §6.6). The history store is given no such bound:
    the ceiling a vmsingle derives from its own memory limit for the
    queries under way already fits there, and no alert is evaluated from
    it. Each store's
    volume is of `local`, named rather than left to the default class, and
    each store's pod writes in the `blockio` class `etcd-disk-writer`,
    which caps its writes where its claim binds on a control plane
    (cluster/nodes.md §1.2). **Each metrics store is backed up hourly to
    the backup bucket** by `vmbackup`, under `vm/monitoring/<store>/` and the monitoring
    namespace's writer key, which `k8s-base` holds sealed (§1.1): one
    CronJob per store, the two half an hour apart, mounting the store's
    claim read-only. `vmbackup` copies an instant snapshot of hard links
    to the store's immutable parts, where a file-by-file copy such as
    VolSync's would catch a store merging and deleting its parts
    mid-copy. **The history's backup refuses to shrink**: it reads the
    rows the store holds and the counts its last successful backup
    recorded beside the backup, and backs up nothing where the store
    holds fewer, since it then started without all of its history and
    would overwrite it. The rows of the months its retention has begun
    to delete are taken off both counts, so what leaves by its age
    refuses no backup. Of the later months, a loss refuses it where it is
    larger than what the store took in since that last backup, which a
    store that started without its history always is.
    **Each metrics store restores itself before it starts**: a container
    its pod runs first restores the backup into an empty data directory,
    starts an empty store only where the bucket holds no backup, which is
    the first install, and fails where the backup cannot be read, so a
    metrics
    store never starts empty over a history that exists. What `vmbackup`
    and `vmrestore` do not do themselves, whether a prefix holds a backup at all and the
    history's row counts beside its backup, is `rclone`'s
    (`kluster.lib.bucket`), called from containers of their own in
    `rclone`'s image: shell, since the images carry no other interpreter.
    **The snapshot a backup copies is taken and deleted by containers of
    the job's own**, in curl's image, around a `vmbackup` that copies it
    by name: `vmbackup` can
    send the store's snapshot key only in the address it takes a
    snapshot at, and it logs that address, so these containers send the
    key in a request's body instead, and no log carries it. That detour
    is a workaround layer, whose boundary and removal condition
    `components/monitoring/stores.py` states. **No credential is a
    process's argument**: `rclone`, `vmbackup` and `vmrestore` read the
    writer key from their environment, and `curl` reads the store's
    snapshot key from a file of its Secret. A process's arguments are
    readable by every process that sees its PID, the node exporter
    among them, which runs in the host's PID namespace
    ([threat-model.md](../threat-model.md) §2.5). A process's
    environment and its pod's files are open through `/proc` to a
    process of its own user and group, and to one that holds
    `CAP_SYS_PTRACE`. The node exporter is neither: it runs as a user
    and group of its own (§0), holds no capability and can gain none.
    What the node exporter still sees of these pods is their commands:
    the paths of the backup's scripts, the whole text of the restore's,
    the store's address and the bucket's, and the name of the snapshot,
    none of them secret.
    Each backup job is a row of the scheduled-job family below: a failed run
    raises `MetricsBackupFailed`, and a backup older than an hour and a
    half `MetricsBackupStale` ([operations.md](../operations.md) §6.2),
    and the whole-cluster rebuild is the history's restore drill
    (operations.md §3.5).
    **A line a container writes to its output is readable for 31 days
    after it is written, whatever became of its pod or its run, from
    one place and by time span.** It is a diagnostic's keep and stops
    nothing: a line the store lost is a gap in the evidence and no
    breach, and the kubelet's own files stay where they are, so a read
    on the node ([operations.md](../operations.md) §8.7) is the
    fallback for whatever the store does not hold. The rent it pays
    (§0) is the readers who read a log after the fact, which the kubelet
    keeps only as long as its pod and one run back: a wave's log
    readings ([migration.md](../cluster/migration.md) §0 rule 6), a
    `routine` alert whose answer is a log line, and the investigation a
    breach or a failed deploy run opens.
    **A log store keeps the lines it is sent for 31 days**, the recent
    store's retention, so a line is readable for as long as the
    full-resolution series beside it are. It is the single-node store of
    `VictoriaLogs`, a `VLSingle` the component declares
    (`components/monitoring/logs.py`), pinned at a release of its own
    (`versions:image-logs-store`), since `VictoriaLogs` releases apart
    from VictoriaMetrics. Its volume is a 2 GiB claim of `local`, room
    for about ten times the lines it takes in 31 days, and its pod writes
    in `etcd-disk-writer`, as each metrics store's does.
    **Its retention is two bounds**: the period, and the disk the store
    may take, four fifths of its claim, derived from the claim's size.
    The claim is a volume of its own size (storage.md §3.4), which the
    store cannot leave, and the bound decides what it does as that volume
    fills: it drops its oldest day and goes on taking lines, where a full
    volume would have it refuse new ones. The fifth left free is what
    `VictoriaLogs` asks to find. The two newest days are
    kept whatever they take, so the bound holds while two days' lines
    fit in it. **A policy of its own admits to its port** the scraper,
    the monitoring namespace's log agents and every other node, admits its
    readers, Grafana and the check of the nodes' disks below, to the
    paths that read alone, and refuses every other pod, the
    namespace's others among them. Another node is how an API server there
    arrives with the request of a reader at the workstation, through its
    service proxy: under the cluster's tunnel routing that request leaves
    its control plane from the node's address in the pod range, which
    Cilium identifies as the node rather than as the `kube-apiserver`
    identity. So every process in another node's host network namespace
    reaches the port, which is accepted under
    [threat-model.md](../threat-model.md) §4 on its second clause, since
    such a process already holds its node. Nothing
    narrower exists without a change to Cilium's configuration, which
    selects a node by its labels or its address only under settings the
    cilium component leaves off (`components/monitoring/logs.py`). That
    policy is what guards the store's management endpoints, which detach
    a day's partition among other things and which this store sets no
    key on, and the one that takes lines, under any pod's name. It holds
    Grafana off both, whatever Grafana passes on for the people who use
    it: a reader's request goes through the Envoy of the store's node,
    which answers `403` outside the reading paths. While that Envoy is
    away the readers get no answer, and the scraper, the agents and the
    other nodes, whose requests do not cross it, notice nothing. No query
    deletes, and the endpoint that does is off.
    **Grafana reads the store**, as its data source `VictoriaLogs`, and
    is how a person reads it without a workstation. The data source is a
    plugin of the store's publisher. It is an image of this repository's
    that holds nothing else ([ci.md](../framework/ci.md) §4), mounted into
    Grafana's pod as a volume, so a start downloads nothing.
    **Whoever has a role in Grafana reads every line the store holds**, of
    every container and every node's kernel, since Grafana's open-source
    release gives a data source to all its members alike. Those are the
    members of `admins`, `dev` and `grafana-users` whom the portal lets
    in, with a second factor. Its policy for Grafana names `admins`,
    `users` and `grafana-users`. **A line is what a program printed, so
    it can hold a secret**: a program that prints an address it was given
    prints the key inside it, as a torrent server does with the passkey in
    a tracker's address. So those groups are given to nobody who may not
    see that ([operations.md](../operations.md) §10.3), and a program's
    log goes to its output with that in mind.
    The kernel logs name the nodes' devices and addresses of the home
    network, and are otherwise read through Talos' API or from the node
    itself.
    **A heavy query is bounded at the store.** It runs two queries at
    once, each for 30 seconds at the most, with a bound on what their
    state takes of its memory and within its half a core, so the node it
    stands on gives a query no more than that. Envoy asks a reader's
    query that failed at the store up to three times more, so one that is
    too slow takes that time over again. The agents buffer what the store
    is slower to take meanwhile. A page of Grafana's asks for 1,000 lines
    unless its options say otherwise, and for 10,000 at the most. Only a
    request written by hand asks for more, and an answer of several
    hundred thousand lines ends Grafana's container, which starts again
    with nothing lost but the open pages
    (`components/monitoring/memory.py`).
    The store's memory, a 64 Mi request, is a line of its own in the
    same table, beside the history store's (nodes.md §4.4), read once the
    agents' first backlog was in. Its caches are bounded by a figure of
    their own rather than by a share of its limit, so the limit's room
    above them is what a burst of lines has. **It is backed up
    nowhere**: what it holds is a diagnostic's keep. A lost node's claim
    is deleted with its `Node` (storage.md §3.4), the operator makes it
    again, and the store starts empty where it is next placed, with
    nothing done by hand ([operations.md](../operations.md) §15.2). The
    operator makes the claim with the `VLSingle` as its owner and
    releases it when the object is deleted, so a delete or a replacement
    of the object keeps every line the store holds.
    **An agent on every node sends the store each line**: `vlagent`, of
    a `VLAgent` the component declares with its Kubernetes collector,
    which the operator runs as a DaemonSet. It is pinned beside the
    store (`versions:image-logs-agent`), and Renovate moves the two
    together. It reads the kubelet's file of each run of each container
    on its node, the `initContainers` among them, and sends every line that
    holds text at the time the runtime stamped on it, or at a JSON line's
    own time field where one parses. **It sends the node's kernel log
    too**, from the file Talos keeps of it, `/var/log/kernel.log`, under the
    same mount and with no privilege more. Each line carries the file and
    the node, no pod's fields, and the time the agent read it, since the
    kernel's own is in the text alone. Its ingestion handlers are off
    (`-insert.disable`), so its port takes no line any pod pushes. Its
    position and its buffer of what the store has not taken are in a
    directory on the node's disk, so both outlive its pod, and the buffer
    holds at most 1 GiB, past which the agent drops its oldest lines. It
    writes to the node's system disk, so it runs in
    `etcd-disk-writer` (nodes.md §1.2 rule 5), at `system-node-critical`.
    It reaches the store as its own pod, which the store's policy
    admits. While the store is away, through an uplink loss or a
    restart, the agents on the far side keep what they read and deliver
    it when the store answers, so a loss shorter than the buffer leaves
    no gap in what the agents read. **`LogsDropped`, `routine`, counts
    the lines an agent or the store held and then dropped under a rule
    that counts them** (operations.md §15.1 names each), and the store's
    scrape and the agents' keep the series it reads alone. **No counter
    moves for a line no agent read, for one lost with the memory of an
    agent or a store that was killed, or for one ignored with a warning
    alone**, so `LogsDropped` at zero does not show a span whole:
    operations.md §8.7 holds the cases, and how each is found and read
    from the kubelet. **A file an agent skipped raises no alert.** It
    takes a stop in which a container fills a whole file, and what there
    is to repair is the stop, which `ScrapeTargetDown` or
    `WorkloadShort` reports once it has lasted minutes. A container that
    fills a file faster than that can be skipped in a shorter stop with
    nothing raised. What is left either way is a span to trust less,
    whose reader asks the store for the agents' own warnings
    (operations.md §8.7). An agent's memory, a 48 Mi request on each
    node, is a row of the same table, an estimate until a soak reads it.
    **OCI's volume and VNIC series are pulled in every hour**, since
    only OCI says when a volume refused I/O to hold its performance
    level, and only OCI counts what its network carried to and from a
    node and what it dropped on the way: a CronJob runs a program of
    this repository, which the component renders into a `ConfigMap`, in
    the `oci-sdk` image, the interpreter and the `oci` SDK this
    repository builds (`versions:image-oci-sdk`). It signs with the
    metrics reader's key, sealed in the monitoring namespace (§1.1),
    whose one statement reads the metric namespaces `oci_blockstore`
    and `oci_vcn` of `physical`'s compartment, and every request names
    the namespace of its metric, which the statement is conditioned on.
    OCI names a volume and a VNIC by its OCID alone, so the pull's
    targets are the resources the census declares: every cloud node's
    boot volume and every node volume on its node, each looked up in
    `physical`'s `volume_ids` output, and every cloud node's primary
    VNIC, looked up in its `vnic_ids` output; a declared resource an
    output lacks stops the run by name. A series is written to vmagent
    as `<namespace>_<metric>`, labeled with the node, and a volume's
    with the volume's name too, so both stores receive it and the
    history keeps it. Each run reads from the newest sample the history
    holds of each target, seven days back at most, a day at a time,
    writing each day before it asks for the next, so the first run
    after a gap fills it. A metric that meets an error stops alone,
    where it stopped, and the run goes on to the next. A run fails,
    after writing the rest, where a metric of either namespace stopped,
    where OCI answered with a series that names no resource, or where a
    declared target got no sample. The pull is a row of the family too:
    a failed run raises `OciMetricsPullFailed`, and a pull older than
    an hour and a half `OciMetricsPullStale` (operations.md §6.3).
    **The state backend is checked every hour**, each of its checks
    a CronJob of its own, a free pod, each running code of this
    repository rendered into one `ConfigMap` (physical/state-backend.md
    §6). `state-backend-certificate` runs a program, beside the settings
    it reads, in the same `oci-sdk` image, whose Debian base carries the
    `openssl` it runs: it reads the server certificate off a Postgres
    STARTTLS handshake with the appliance and holds the leaf to the
    alert margin and the address; it needs no credential and reads no
    CA. `state-backend-dumps` runs a script in `rclone`'s image
    (`versions:image-state-backend-dumps`): it lists the appliance's
    dump prefix in B2 with the freshness key, sealed in the monitoring
    namespace (§1.1), which reaches its container alone, and holds the
    newest dump's age to the dumps' greatest age.
    `state-backend-checkpoint` runs a program in the `oci-sdk` image
    too: it fetches the checkpoint on the forge's `main` each run and
    holds the box OCI has the appliance's address assigned to against
    the box that checkpoint records, a box launched within the grace
    passing, under the address reader's key, sealed in the monitoring
    namespace (§1.1), which reaches its container alone. Each prints
    every finding with its playbook and fails the run on any, and each
    is a row of the family: a failed run raises
    `StateBackendCertificateFailed`, `StateBackendDumpsFailed` or
    `StateBackendCheckpointFailed`, and a check that has not passed in
    an hour and a half the matching `…Stale`, all into
    physical/state-backend.md §6, which routes the finding the run's
    log names. A run is retried twice before it fails, since every
    check crosses the internet.
    **The nodes' disks are checked every hour**, by a CronJob of the same
    kind: `node-disk-check` runs a program of this repository, beside its
    settings in a `ConfigMap`, in the `oci-sdk` image, as a free pod
    (`components/monitoring/node_disks.py`). It asks the log store whether
    any node's kernel reported a failed read or write of a disk. No series
    shows one: the kernel's disk statistics count no error, and an
    application that went on before its write failed is not told. The store
    is asked twice, for such lines of the last three hours, and for the
    times of each node's first and last line. So **a node with no line in
    seven days fails the run too**, once the store reaches back that far.
    A line that reached the store more than about two hours after its agent
    read it can be behind every run, and is asked for by hand
    (operations.md §12.5).
    The check holds no credential. It prints each finding with the kernel's
    own line and the playbook, and it cannot find its own log, which the
    store holds as a container's and not as a node's kernel log. It is a row
    of the family: a failed run raises `NodeDiskCheckFailed`, and a check
    that has not passed in an hour and a half `NodeDiskCheckStale`
    (operations.md §12.5).
    **The control planes and the workloads are read by readings defined
    once**
    (`lib/monitoring/readings.py`): each a name, a window, a
    PromQL expression over the history's series as a function of the
    window it computes over, a unit, and the budget migration.md §0 rule
    6 gives it, where it has one, with the canon's phrase and the section
    it stands in, which a test reads there. A budget holds at every
    point, so a single window can breach it, and it says how it holds
    over a wave's window: in every window of the reading, or over the
    whole window for an absence of what the reading counts; and whether
    it holds throughout, through the window's peaks and planned stops,
    as the control plane's quorum and its API server answering do. A
    reading with no budget is a diagnostic (cluster/nodes.md §1),
    recorded, drawn and printed beside its baseline, and stopping
    nothing: etcd's readings but its quorum, the boot volume's and OCI's,
    CPU and I/O pressure, the network's, the portal's, and hath's.
    hath's are its session at the H@H network, counted off its client's
    log: the contacts the network answers, the calls to it that failed,
    and the requests the client answers. A line the client has not
    written has no series, so a 0 stands beside each reading. Each
    stands only where the exporter that counts the lines answered its
    scrape at both ends of the reading's window, so a panel with no
    value at all is an exporter that was not read, and says nothing of
    the client. **The front
    door is read per route at Envoy**, by the cluster each route
    forwards to: its errors, a `5xx` other than `501`, and the 99th
    percentile of its time to the
    backend's answer, each budgeted by rule 6's routes item; beside them,
    the same percentile of the gate's check is budgeted by its workload
    item. The latency binds a route of single requests and answers, and
    leaves out one whose row in `conventions.routes.EXPOSURES` says it
    holds a request open. A cluster is selected by the name Cilium gives
    a route's backend and an ExternalAuth backend. The one selection by
    an application is a held-open route's: by the namespace of its
    Service, which is its application's key in `EXPOSURES`. Every
    selector names its scrape job and `cluster=""`: the history holds
    the legacy cluster's series too, under `cluster="legacy"`, which
    a sum by node, pod or namespace would otherwise add to this
    cluster's. From that one table come a
    recording rule per reading, `kluster:<name>:<window>`, which the
    history keeps by its prefix; the SLO alerts, each comparing a
    reading's record with its budget, so its threshold is the budget,
    in a rule group per resource beside the records it reads, each with
    a tier and a playbook ([operations.md](../operations.md) §8 and
    §13); and
    the `Control planes` dashboard, a `ConfigMap` the chart's dashboard
    sidecar hands to Grafana, as it does each that a component declares in
    its own namespace ([workloads.md](workloads.md) §1), with a row per resource and a panel per
    reading. A panel computes its reading's expression over the history
    store, so it draws every period the history holds, series imported
    after their minute included, under one definition; beside it, the
    same query as of an earlier time the dashboard's variable sets,
    which draws nothing of a time older than the history keeps. A
    budget is drawn as a line at its limit, and a diagnostic with none.
    A diagnostic opens no issue and pushes nothing, but for two:
    `EtcdDiskStall`, `routine`, for a WAL fsync over a second, the
    marker of the disk path; and `EtcdStoreFilling`, for the largest
    member's database file, `routine` past half of what the hourly
    snapshot has room for and `urgent` past half of etcd's quota
    (cluster/nodes.md §1.2). Beside them, `EtcdNoLeader` reads etcd's own
    series of whether each member has a leader: `urgent` where a member
    that is read has none and those that have one are no majority of
    etcd's members, which is quorum lost, by the quorum reading's own
    expression at an instant, and so the control plane's objective
    breached, and `routine` for a member without one while the quorum
    holds. `EtcdNoWrites`, `urgent`, reads the count of the puts each
    member applied: five minutes in which none of them applied one, which
    is every write stopped, whatever the cause
    ([operations.md](../operations.md) §8.1, §8.2, §8.8, §8.9). A
    reading whose inputs the history does not keep is drawn from its
    record: the API server's request latency, whose histogram is the
    largest family the store holds; each node's paths to every other,
    which read the Cilium agent's health probes of every node's host and
    the agent's `up`; and the routes' and the gate's check's latency,
    which read Envoy's histogram of every cluster. The load classes are nodes.md
    §1.1's, read where its table reads them, and carry no budget: the
    control-plane slice is etcd's own series and the API server's, the
    controller manager's and the scheduler's pods; the pods class is
    Envoy's pods and every pod outside the namespaces `k8s-base` places
    objects in, which a test holds to the program; and the platform is
    the node less the two. A pod is read by its own control group, apart from
    its sandbox's, and a pod's limits count while it is pending or
    running. etcd's I/O is its WAL's bytes alone, since nothing counts
    its backend's, so the slice's I/O is a lower bound; the same
    sources bound the boot volume's writes other than etcd's from above,
    the side nodes.md §1.2 rule 2's figures are read on. KubeSpan exports no peer's
    state, so its paths are read through what crosses them: each etcd
    member's connected peers between control planes, and from each node
    to every other, its Cilium agent's health probes of every node's
    host, which name no peer, so a cut reads on both of its sides. The
    node exporter's series carry `node` from this change's apply on, so
    the per-node readings start there.
    **The stack relies on VictoriaMetrics' open-source release
    alone**: the single-node store, vmagent, vmalert, `vmbackup`,
    `vmrestore` and `vmctl`, the single-node store of `VictoriaLogs` and
    its agent, `vlagent`, and the operator and its chart. A need
    the enterprise release meets with a feature is met here by design:
    a history kept longer than the rest is a store of its own rather than
    a retention filter, and is kept whole rather than downsampled by age,
    and the backups are `vmbackup` run by a CronJob rather than
    `vmbackupmanager`. **The way out** keeps every series: `vmctl`, which
    `mise.toml` pins, exports them; the operator's scrape objects are
    rewritten as the Prometheus operator's `ServiceMonitor`s, which they
    mirror; the rules are
    PromQL already; and vmagent's remote writes point at the new
    store.
    Grafana answers at its row's name, `mon`, and signs in through the
    portal alone (§3). A browser reaches it by that name: through the
    proxy from outside, whose record `k8s-base` declares, and at the
    `lan` VIP from home, where `dns` rewrites the name. The namespace is
    `privileged`, for the node exporter and the log agents (§0). **What
    the chart would add is off**: the sync job,
    which fetches rules and dashboards off upstream default branches at
    install time and is a hook; the default rules and dashboards it
    would fetch; the operator's pre-delete cleanup, a second hook
    (§1.2); and the scrape jobs for the controller manager and the
    scheduler, which Talos binds to `127.0.0.1`, and for etcd, which the
    chart finds as a pod behind a Service while Talos runs it as a
    service of the host (rfc-007 §7.1). vmagent keeps the chart's
    `selectAllByDefault` and reads every VictoriaMetrics scrape object
    in the cluster. vmalert reads every `VMRule` in the cluster, its
    `selectAllByDefault` declared by the component rather than left to
    the chart, since a component that declares a CronJob and its rules
    together declares them in its own namespace. The component declares the
    scrape objects for etcd, for Cilium's metrics endpoints, for the
    node pods of `TopoLVM` and for the homelab host. They are instances
    of this chart's definitions,
    so they are declared beside the chart rather than with what each one
    reads. **An application's scrape is the application's**: its component
    declares it through `scraped`
    ([workloads.md](workloads.md) §1), in its own namespace, with the
    alerts that read it. A scrape is declared with what reads it, alerts
    or the readings of `kluster.lib.monitoring.readings`: it keeps only
    the metrics they read under its job, and one that nothing reads is
    refused. The job they read is watched beside the alerts, so no
    alert here reads an application's job; a reading may, as the
    portal's read Authelia's and hath's its exporter's, and adds no job
    to watch, which only an alert does. **What vmagent scrapes is
    held to what the store keeps.** Every job is scraped every 30 s.
    The chart's kubelet scrapes, the per-container metrics among them,
    label a series with its node's name and none of the node's labels:
    a node carries tens of labels, node-feature-discovery's most of
    them, and vmsingle ignores the whole row of a series past 40
    labels, so a series carrying them all is never stored. The node
    exporter's scrape, the Cilium agent's and Envoy's label each series
    with its node's name too, which the operator gives a pod's target no
    other way, since a reading or an alert of a node groups by it. The
    API server's scrape drops the buckets of its largest histogram
    families, which no reading uses, and keeps their `_count` and
    `_sum`. **etcd is scraped** on its metrics listener
    (`ETCD_METRICS_PORT`) on every control plane, by a node scrape the
    component declares, which drops etcd's gRPC-server and debugging
    families. vmagent's request, from the home site it is held at,
    reaches each listener over KubeSpan, which the node firewall accepts
    ahead of every rule. No node opens the port, so a scraper on a
    control plane would not reach the listener of its own node
    ([physical.md](physical.md) §2). **The homelab
    host is scraped** by a static scrape of the node exporter it runs at
    its leg on the cluster VLAN, which keeps the series the host's rules
    read and no other
    ([homelab-host.md](../physical/homelab-host.md) §7). **A row the
    store ignores raises an alert**, `MetricsDropped`
    ([operations.md](../operations.md) §6.1). **Each metrics store's
    mutating endpoints take keys**: deleting series, taking snapshots and
    forcing a merge each take a key generated into `k8s-base`'s state,
    which each vmsingle reads from a Secret it mounts, so no rendered
    object carries one; the backup jobs mount the snapshot key from it
    as a file. Without them, code in any pod that reaches the store's
    Service, which includes code the installation runs and did not
    write ([threat-model.md](../threat-model.md) §2.5), can delete the
    cluster's metrics. metrics-server reads each
    kubelet without verifying its certificate, which Talos' kubelet
    signs itself, as the chart's own kubelet scrapes do. **That is
    accepted** under threat-model.md §4, on its first clause: answering
    for a kubelet takes a node address on the kubelet's port, which
    none of the actors of threat-model.md §2.5, §2.8 and §2.9 holds (a
    workload, anyone on the internet, a device on the home network): a
    call to another node's kubelet rides KubeSpan between keyed peers,
    and a call to the worker's own never leaves the host. Signed serving certificates would take a rotation
    flag in every node's machine configuration, which is `physical`'s,
    and a certificate approver on the closed list. **Alert
    delivery**: vmalert needs an Alertmanager-compatible sink — one
    small alertmanager instance stays in the stack (a 36 Mi request with
    its config reloader, earns its rent as the alerting spine). This is
    the **in-cluster half of the unified alert channel** (architecture.md §4.3): the tiers and the
    playbook convention of the CI-origin alerts, every rule carrying a
    `tier` label from `conventions.alert.Tier` and `summary` and
    `playbook` annotations, which a test resolves for every rule the
    program declares (operations.md §5). **Every CronJob a stack program
    declares is watched by the scheduled-job rule family** (operations.md
    §4). Each is a `ScheduledJob` (`conventions.schedule`), which gives
    its namespace, its name, its period, the deadline a run is cut off at
    and its playbook, spelled once where both its CronJob and its rules
    read it: a row of `conventions.schedule.SCHEDULED_JOBS` where another
    component declares the CronJob, whose rules this component declares,
    and the declaring component's own where it declares the CronJob and
    the rules beside it (`components.monitoring.rules.scheduled_job_rules`).
    From each job come two
    `routine` alerts over kube-state-metrics' series of that CronJob,
    named after the job, as `MetricsBackupStale` and
    `MetricsBackupFailed` are: the stale one once its last success is
    older than one and a half periods, and the failed one once a run
    scheduled after that success has not succeeded within the deadline.
    A job refuses a deadline longer than half its period, less the
    minute a CronJob's status takes to reach the rules
    (`conventions.schedule.REPORT_LAG`, which a test holds the scrape and
    the evaluation interval below), so a run that succeeds is never
    reported stale. A test holds every CronJob `k8s-base` and `apps`
    declare to the family's two rules declared for it, and every such
    rule to a CronJob one of them declares.
    A CronJob a chart renders is not a stack program's and has no job:
    whether one a chart bump brings in needs watching is the bump's
    review to say (operations.md §1).
    **Every application's container, every Deployment, StatefulSet and
    DaemonSet, every application's route and the gate's ExternalAuth
    check, are watched by the workload family** (operations.md §13), whatever program or chart
    declares them: an SLO alert over each of the workloads' readings,
    whose budgets are cluster/migration.md §0 rule 6's route and workload bounds,
    so what stops a wave alerts between waves at the same bound.
    `ContainerRestartLoop` fires for a container of an application, in a
    namespace outside the platform's, that restarted twice within 2
    hours; a platform container's restarts are a diagnostic, recorded
    and drawn. `ContainerOomKilled` fires for a container killed for its
    memory. Both are read off kube-state-metrics' series across a
    restart of it and a move to a new pod. `WorkloadShort` fires for a workload
    short of its ready replicas at every sample of a Deployment's
    default progress deadline, so a step of a rollout that is making
    progress does not raise it. `GateCheckErrors` fires for errors of
    the gate's check that every Envoy counts, and `RouteErrors` for a
    route's; `GateCheckSlow` and `RouteSlow` fire for the gate's check,
    and for a route of single requests and answers, answered slower
    than 1 s at the 99th percentile. Each is held for the glitch its
    bound passes, so a rollout of the portal or of a route's backend,
    or a lone slow window, does not raise it. The history store keeps every series these
    read, or a latency's record, so `perf gate` reads each over a soak.
    `FrontErrors` stands beside them with no reading and no budget: it
    fires for a node whose Envoy answers requests at its Gateways with a
    `5xx` and forwards none to a backend, in every 5 minutes for ten
    minutes. That error is the front's own, which no count of a backend's
    answers holds (operations.md §13.9).
    **Every scrape job an alert reads is watched by the scrape-target
    family** (operations.md §6.4): a job that reports nothing leaves
    each alert that reads it evaluating over no series, silent rather
    than firing. `ScrapeTargetDown` fires for the job when a target of
    it fails its scrape or no target of it is listed, but holds back while
    no target on any cloud node answers, from the moment that begins. One
    alert stands for all the jobs then: `ScraperDown`, when no target of
    any job reports, or `CloudNodesUnreachable`, `urgent`, when the home
    has the internet. An outage of the whole home, which is neither, raises
    nothing (cluster/architecture.md §4.3). The set of jobs is derived from the alerts: the metric names
    each expression selects, a recorded series read through the
    recording rule that writes it, each read from the job its selector
    names or from every scrape job that exports it, and a name no
    scrape job exports is refused, apart from OCI's imported names,
    which the pull's own rows watch. A test holds every job an alert
    reads to one alert, and every alert to a job some alert reads. **The
    kubeconfig's copies are watched by their expiry** (operations.md
    §2.5): `k8s-base` reads when the client certificate in its own copy
    of the cluster-admin kubeconfig expires, and
    `KubeconfigCopyExpiring`, in a rule object of its own, fires from
    `conventions.cluster.KUBECONFIG_ALERT_MARGIN` before that date,
    inside the renewal window in which a `physical` apply issues a new
    certificate. It compares the evaluation's time with the date and
    reads no series, so no scrape job stands behind it.
    Alertmanager has two receivers, routed by tier (architecture.md
    §4.3). One is a Home Assistant webhook of its own, an automation
    apart from the one the operations repository posts to
    (operations.md §4 says why). It reads the tier, the summary and the
    playbook off each alert and delivers each by its tier (operations.md
    §4). Only the webhook's id is a sealed value (`conventions.sealed`'s
    alert-webhook row, §1.1); the SealedSecret renders the URL in the
    cluster from `conventions.HOME_ASSISTANT`'s address and the id, and
    the receiver reads it through the operator's `url_secret`, so the
    whole URL appears in no rendered configuration (rfc-007 §7.3). The
    other is **the issue receiver**, `alertmanager-to-github`, a
    Deployment and a Service of the component's own, held at the home site
    and run at `restricted`, which opens or rewrites each alert's one issue in the
    ops repository as the alerts App's installation. The App's key is a
    sealed value too (`conventions.sealed`'s `github-alerts-key` row), the
    one GitHub credential the cluster holds, which the receiver reads
    from its Secret, so no rendered object carries it; its two
    templates are a `ConfigMap`, and vmagent scrapes its count of the
    writes it completed (`components.monitoring.issues`). Every rule
    carries a `playbook_url` annotation beside its playbook, the
    document's address on the forge, which the issue links to.
    **The cluster checks in** twice, each a rule in the `heartbeat`
    tier: `IssueLegCheckIn`, which always fires and which alertmanager
    repeats to the issue receiver alone, which rewrites one standing
    issue each time; and `ClusterCheckIn`, which alertmanager repeats to
    Home Assistant, whose timer for it pushes when it expires
    (operations.md §4), and which holds only while the receiver has written an issue
    within the last 30 minutes. A receiver's failure to deliver surfaces as
    a meta-alert on the notification-failure metric, which is an issue,
    so each leg's failure is carried by the other: a failing Home
    Assistant webhook is that issue, and a failing issue leg is the
    cluster's check-in going missing, a push.
    Monitoring is behind the sealing controller, whose chart defines the
    SealedSecrets its sealed values arrive in.
7.  **NFD + Intel GPU device plugin** — present from day 0, so
    passing the A380 to the worker (physical/homelab-host.md §3) needs
    no k8s-base change, and inert while the worker's domain does not
    carry the card. The GPU plugin is
    behind NFD, whose objects it declares, and behind cert-manager,
    whose objects its operator declares. **Both per-node agents run at
    `system-node-critical`**, the node exporter's class
    (`conventions.NODE_AGENT_PRIORITY_CLASS`), so a held pod cannot
    preempt them off the node they serve. NFD's worker takes it from its
    chart. The plugin's DaemonSet is the operator's, built from a
    manifest it embeds that names no class, and `GpuDevicePlugin` has no
    field for one, so a `MutatingAdmissionPolicy` and its binding
    (`components.gpu.plugin_priority`) set it on that one DaemonSet on
    each write the API server admits once it has taken the policy in. The
    plugin's chart is installed behind them, which orders the writes to
    the API; the API server takes the policy in through its informers,
    after its write. The operator writes the DaemonSet only when it
    creates it and when the image, the volumes, the initialization
    container, the node selector, the arguments, the tolerations or the
    service account it sets change, so a
    DaemonSet written before the policy took effect keeps no class until
    its next write. That write is
    `kubectl -n inteldeviceplugins-system rollout restart daemonset/intel-gpu-plugin-gpu`,
    a patch the policy matches as an update, and it is a step of the
    first `up` that installs the policy. The policy and its binding are
    a removable layer over that upstream gap, removed once
    `GpuDevicePlugin` gains a priority class field, which a test reading
    the bundled definition reports. What the removal deletes is listed
    where the layer is written, in `components.gpu`.
    **A new image brings a new DaemonSet**: the `GpuDevicePlugin` is
    replaced when its image changes (`components.gpu.made_anew`), and the
    DaemonSet goes with it, since the operator writes the memory limit and
    the mount of an API token only into one that it makes. The node
    offers no GPU for the moment between. That too is a removable layer,
    removed once the operator writes them into a DaemonSet that stands.
    **The plugin shares the GPU**: its `sharedDevNum` caps how many
    containers it hands one GPU to at once, where the chart's default
    of one leaves every container after the first Pending while the
    first holds the GPU. It is a cap and not a budget, since the plugin
    divides nothing of the card among them, and it is set above the
    most containers that request the GPU at once, with its value and
    its reason in `components.gpu`. The cap is a removable layer too:
    it goes with the plugin, once a release of Intel's GPU resource
    driver allocates one GPU to more than one claim and that driver
    allocates the A380 instead. A pod requests the GPU through
    `components.gpu`'s request alone (workloads.md §1), so that change
    touches no application.
8.  **The small standing set the legacy cluster already proved**
    (nodes.md §4.4 counted them as "kept as-is" but this list never
    named them — explicit now so the closed list is honest):
    **metrics-server**, **reloader**. What reloader is relied on for is a
    Secret a controller writes: one the sealing controller unseals, one
    cert-manager renews, one a database operator writes. Each is updated
    in place, so acting on an update alone, never on a create, is enough
    for them. Monitoring internals
    (kube-state-metrics, the node-exporter DaemonSet) count as part of
    the VictoriaMetrics entry. None has an ordering constraint beyond
    Cilium.
9.  **The hourly etcd snapshot** — Sidero's `talos-backup` as the
    CronJob `etcd-snapshot` in a namespace of its own, `etcd-backup`, at
    `restricted`, a free pod (`components.backup.etcd`,
    cluster/storage.md §5). It reaches the Talos API with a certificate
    Talos issues to its `talos.dev/v1alpha1` `ServiceAccount` for
    `os:etcd:backup` alone, the grant `physical` states
    (credentials.md §1, rule 3), and uploads with the `etcd` scope's
    writer key, sealed strict as `writer-etcd` (§1.1). It is behind
    Cilium and the sealing controller, whose chart defines the
    SealedSecret. Each snapshot is
    encrypted to the escrowed backup generations and to the
    restore-verify's recipient. Beside it, the **daily restore-verify**
    is the CronJob `etcd-restore-verify` in the same namespace, a free
    pod too, which lists and downloads the newest snapshot in `rclone`'s
    image and runs it in the `etcd-age` image this repository builds: it
    restores the newest snapshot into a scratch etcd that has to serve
    it (cluster/storage.md §5). It lists and downloads with the
    snapshots' read-only key, sealed strict as `reader-etcd`, and
    decrypts with an age identity of its own, sealed strict as
    `etcd-drill` (§1.1), and holds no Kubernetes or Talos grant.
10. **The state table's daily upkeep** — the CronJob `state-upkeep` in a
    namespace of its own, `state-upkeep`, at `restricted`, a free pod
    (`components.state_upkeep`, physical/state-backend.md §2). It
    runs `kluster.lib.state_backend.table`, rendered into a `ConfigMap`
    with a settings file rendered from the state backend's settings, in
    the `postgres-client` image, which carries the interpreter and the
    Postgres client and no code of this repository: the census, the
    prune of the rows the retention rule expires and the ceiling. It
    reaches the state backend as the role `upkeep`, with that role's
    client bundle sealed strict as `state-backend-upkeep` (§1.1), and
    holds no Kubernetes grant. The namespace holds the job and what it
    mounts and nothing else, so no other workload can mount the bundle.
    Nothing in the cluster stands between a node and the state backend:
    the egress block is an application namespace's (§2), and the box
    admits its port from anywhere (physical/state-backend.md §4). The job
    goes on through an outage of the home site without a constraint, since
    the scheduler places no new pod on a node that is not ready. It is
    behind Cilium and the sealing controller, which defines the
    SealedSecret.
11. **The held `PriorityClass`** — `held`
    (`conventions.HELD_PRIORITY_CLASS`, `components.scheduling`), the
    class a pod held by its constraints runs at, by a site or an
    architecture, or kept to one node by a volume or a device
    (declarative/workloads.md §1), and every VolSync mover (item 5).
    Its value is above 0, the priority of every pod that names no class,
    since no class is the global default, and below the classes the
    system reserves, which some charts' pods name (metrics-server's), so
    the scheduler preempts a free pod that names no class to place a held
    one that fits nowhere else, and never one of the system's. Without a
    priority, a free pod that reached the node first would leave the held
    one pending, since the scheduler fills a node by requests; a
    preempted free pod starts again on a node it fits. It is behind
    Cilium, as every component is, and the API server refuses a pod
    naming a class it does not hold, so monitoring, which renders pods
    that name it, is installed behind it, and so is VolSync, whose
    policy sets it on the movers.
12. **The cluster's DNS on each site** — server-side-apply patches over
    the `coredns` Deployment and the `kube-dns` Service that Talos'
    bootstrap manifest installs (`components.coredns`), described with
    the datapath setting they rely on in §2. They are behind Cilium,
    since the Deployment's patch waits for the rollout it starts, whose
    pods need the CNI.
13. **`TopoLVM`** — the driver of the StorageClass `local`, the cluster's
    default, and of `local-clone`, with the `VolumeSnapshotClass`
    `local` (`components.topolvm`, cluster/storage.md §3.4). **What it
    pays for its place with** is the two things a directory on the
    node's disk has not:
    a claim takes snapshots and clones, so a backup can copy an
    embedded database from one instant, and a claim cannot outgrow its
    declared size onto the disk its node's images and logs share. Its
    standing rent is one controller and one pod on each node, about
    0.3 GiB of requests over the four nodes, an estimate until the
    cluster's reading replaces it. It is the cluster's one provisioner:
    a claim on the NAS or on a node volume is bound to a static volume
    (cluster/storage.md §3.3).

    It is behind Cilium and the volume snapshot definitions, whose kind
    its snapshot class is, and not behind cert-manager, since its chart's
    one webhook is not installed. Inside it, the classes are behind the
    chart. The chart runs the image this repository builds over
    upstream's, `versions:image-topolvm`, in every container
    (`docker/topolvm.Containerfile`). Its pod on a node also builds the
    thin pool there, and a node whose partition is missing or refused
    leaves that pod ready and publishes no capacity, so it holds up no
    `up`. The StorageClasses are resources of this program rather than
    the chart's values, named from `conventions`. Both format a volume as
    XFS and mount it with `discard`, which gives the pool back what a
    file's deletion frees, as it is freed; without it a volume holds the
    most it ever held.
14. **Worker IPv6 sync** — `WorkerGuaSync`
    (`components.cilium.worker_gua_sync`, §2), behind Cilium and the
    `held` `PriorityClass` (item 11). Runs one `Recreate` Deployment,
    `worker-gua-sync`, in its own `privileged` namespace
    (`conventions.WORKER_GUA_SYNC_NAMESPACE`), held at the home site on
    the worker's host network, executing the standard-library
    `AF_NETLINK` reconciler (`worker_gua_sync_program.py`, mounted from
    an immutable `ConfigMap`) under `versions:image-worker-gua-sync`
    (the pinned `oci-sdk` image). It maintains
    `CiliumCIDRGroup/home-delegated-prefix`,
    `CiliumLoadBalancerIPPool/worker-v6`, and Server-Side Apply address
    bindings on `Gateway/wan-gw` and `SiteForward` Services, and serves
    Prometheus gauges on `192.168.70.10:9966` scraped by `vmagent`
    (item 6) with `routine` alerts (`WorkerGuaSyncLbNotReady`,
    `WorkerHomePrefixDenyDegraded`, and
    `WorkerGuaSyncReconcileFailing`, operations.md §16).
15. **The controller of GitHub's runner scale sets**
    (`components.actions_runners`), with the definitions of its four
    kinds. **What it pays for its place with** is the CI of the
    neighboring project, which runs on the worker as an application
    (rfc-011 §4.5): nothing else starts a runner for a job that waits and
    takes it away after. A scale set is a component of `apps`. The
    controller and the definitions are cluster-scoped, so they are here.
    It is behind Cilium, a free pod of one replica in a namespace of its
    own, `arc-systems`, at `restricted`. The controller starts each scale
    set's listener in that namespace too and gives it no security context,
    so a scale set states one that meets the level
    (`listenerTemplate`), or its listener is refused.

    **It declares what a pod of the runners' namespace may be**
    (`components.actions_runners.admission`), by a
    `ValidatingAdmissionPolicy` and its binding. That namespace,
    `runners`, is `privileged` for the capabilities a job's `podman` needs
    ([workloads.md](workloads.md) §4), a level that refuses nothing. The
    policy admits there a pod in a user namespace of its own, with those
    capabilities and no other, under the runtime's default seccomp
    profile or the runners' own (physical.md §2), and with no volume but
    ephemeral ones of the class `local`.
    It refuses the rest of what `baseline` refuses: a privileged container,
    the host's namespaces, paths and ports, a probe or a hook that names a
    host, `sysctls`, `seLinuxOptions` and an `appArmorProfile`. It judges a pod's creation, its update and an ephemeral
    container added to it, whoever asks. An expression that cannot be
    evaluated refuses the pod, and the policy matches no other namespace,
    so what a fault in it stops is the runners.

    **What it may do**, by the roles its chart renders. In every
    namespace it writes objects of its own four kinds, lists pods,
    accounts, roles and role bindings, and patches roles. The API server
    lets it write into a role only rules it holds itself, so it can empty
    any Role or put rules of its own in place of the others, and it
    reaches no `ClusterRole`. By these roles it reads Secrets in no
    namespace but its own. The Secrets, pods, accounts and roles of a
    scale set's namespace are opened to it there, by the scale set's own
    chart. Its chart can hold it to one namespace
    (`flags.watchSingleNamespace`), which would take from it the listing
    of the others and the patch of their roles. That is not set, because
    this chart would then render roles into the runners' namespace, and
    an application's namespace is not this stack's to create (§0).

    **A restart of it stops no job.** Runners and listeners are pods of
    their own, and a job talks to GitHub from its runner's. While the
    controller is down no new runner starts and none that has ended is
    cleaned up, so jobs wait, and it takes up where the objects stand
    once it is back. So one replica is enough. `WorkloadShort` reports it
    down (operations.md §13.3), from the readiness probe the component
    turns on. Both probes ask whether its process answers. They ask
    nothing of the API server or of GitHub, so an outage of either
    restarts no running controller, and a ready one says nothing of
    whether a scale set has a listener.

    **It deletes a scale set whose chart is of another minor than its
    own** (`IsVersionAllowed` in its
    `apis/actions.github.com/v1alpha1/version.go`, 0.15.1), once the jobs
    that run on it have ended. So the two charts' pins move together.
    `apps` replaces the set on such a bump rather than update it
    (`components.apps.runners.replace_with_the_chart`): an update of an
    object that is gone fails, and one of an object being deleted is lost
    with it.

    **A scale set leaves by an `up` of `apps` before the controller or
    its definitions leave this stack.** A scale set carries a finalizer
    that only the controller removes, and the chart's Deployment is
    deleted ahead of its definitions. So with a set still standing the
    deletion of its definition never ends, and the `up` fails on it.

Every chart this list installs is pinned in `versions/k8s-base.yaml`
as `versions:chart-<name>`, the Gateway API definitions as
`versions:manifest-gateway-api`, and the images a component runs beside
a chart, among them `TopoLVM`'s, `worker-gua-sync`'s, the etcd
snapshot's and its
restore-verify's, and the state table's upkeep's, as `versions:image-<name>`
(framework/pulumi.md §3.2). One copy:
the stack program installs from those pins, and `update_crds` reads the
same file through the same parser to render the CRD bundle
`packages/crds/crds.yaml` from exactly this chart set and regenerate the
SDK the custom resources are declared through, `sdks/crds`, from the
definitions of that bundle that a program declares objects of
(framework/pulumi.md §4); the legacy chart list retires with
kluster-code. The bundle
holds one spelling of each property a generated class names in Python:
where a definition carries two spellings of one field, as the
definitions of the VictoriaMetrics operator do, the bundle keeps the one
without an underscore (`update_crds.spellings`). The operator's kinds
are the exception in the components: a type check of a tree that
evaluates their classes has not been shown to fit under the gate's heap,
so the SDK holds none of them, and the monitoring component declares them
untyped, in a layer of its own that goes once such a check fits
(`components.monitoring.operator_objects`).
A chart pin carries where the chart is served and its version — with the
digest of its manifest where the chart comes from an OCI registry, which
Helm pulls it by — and what the regeneration needs: whether the chart's
definitions go into the bundle, the values that make it render them, and
the floor
its operator version has to clear with the section that states it. The
floor is checked by `update_crds` against the `appVersion` the chart
declares. Renovate moves the pins (operations.md §1), and a bump of one
the script reads is finished by running `update_crds` on its branch:
the bundle records the pins it was rendered from, and a test holds that
record to `versions/` (framework/pulumi.md §4).

Rendering is **offline**: a pinned Helm 3 binary renders each chart
and the CRDs are filtered out of the result, so the bundle describes
the pinned chart set rather than whatever some cluster happens to have
installed. Two consequences worth naming. Cilium's chart contains no
CRD at all — the agent registers its own at runtime — so its
definitions are read from the checked-in YAML at the release tag the
Cilium chart's pin names, and a chart bump moves both. The runner
controller's chart does contain definitions, and its pin leaves them out
of the bundle: they embed a pod's whole schema, and no component
declares an object of their kinds. And the
VictoriaMetrics stack installs only `operator.victoriametrics.com`:
this cluster has no `ServiceMonitor` and no `PodMonitor`, so a scrape
target is declared as the VictoriaMetrics object, never as a
prometheus-operator one. Because the render never contacts a cluster,
it cannot prove the set is *complete* — a chart that creates a
definition at runtime the way Cilium does would simply be missing. The
first live `up` is what proves it.

### 1.1 Secrets placement rules

Two channels, chosen by who consumes the secret:

-   **Consumed in-cluster as a k8s Secret → SealedSecret, first
    choice** — the kluster-code model carries over unchanged (including
    the `template.data` pattern: plaintext config stays reviewable in
    git, only the sensitive fields are sealed). Examples: cert-manager's
    DNS-01 token, app credentials, VolSync restic passwords, CNPG user
    secrets.
    -   **A sealed value is a plain value in the configuration of the
        stack that declares it**, under the one structured key
        `sealedSecrets`, keyed by the value's name and then by its data
        key. The ciphertext opens with the cluster's sealing key alone,
        so it is committed in the clear beside the stack's config
        secrets; the stack program reads it and hands each component
        the ciphertext of the values it declares, and the component
        declares the SealedSecret through `kluster.lib.k8s.sealed_secret`.
        A value the stack does not hold stops the run at its read,
        naming the value, its namespace and the command that seals it
        (`kluster.lib.k8s.sealed_ciphertext`).
    -   **The sealed values are a census**, `conventions.sealed`,
        because two programs agree on each one: the `credentials`
        command seals and writes it, and a stack declares it. Each row
        names the Secret the value becomes, its namespace, the keys of
        its data, the scope it is sealed at, the stack that declares it
        and the `credentials` command that seals it, and the
        configuration path follows from the row. A value
        `credentials` seals is sealed strict — name and namespace bound
        into the ciphertext, `kubeseal`'s own default — since nothing
        about it will be renamed ([credentials.md](../credentials.md)
        §1, rule 6, and §3), but for the writer keys below.
    -   **The backup bucket's writer keys reach the cluster sealed.**
        `physical` mints one per family of each namespace
        `conventions.backup.BACKED_NAMESPACES` names and keeps it in its
        state, under its own passphrase, which no other stack holds;
        `credentials derived b2-writer seal` reads each there and seals it
        into the `sealedSecrets` of the stack that declares what reads it:
        `k8s-base` for a namespace the platform holds, the monitoring
        stack's, and `apps` for every application's
        (`conventions.sealed.WRITER_KEY_STACKS`). They are the one value
        `credentials` seals **namespace-wide**: every repository Secret of
        a namespace carries its key under that Secret's own name, beside
        the repository's password, so one ciphertext serves them all
        (workloads.md §3); the monitoring stack's backups and restores read
        theirs under the row's own name. A key never becomes a configuration secret,
        which would put it in every pull request's preview.
    -   **A ported ciphertext is not a row.** A legacy SealedSecret an
        application keeps is copied as it is into `Pulumi.apps.yaml`'s
        `sealedSecrets`, under its legacy name, and the component that
        declares it is its one reader. It is sealed namespace-wide against
        the legacy key, so it opens only in the namespace it was sealed
        to, and the application keeps that namespace (workloads.md §5).
-   **Consumed by a Pulumi provider itself → Pulumi config secret**
    (passphrase-encrypted in state) — the only cases where SealedSecret
    is impossible, because the consumer is not the cluster (or the
    cluster doesn't exist yet): OCI credentials, the pulumi-cloudflare
    provider token, B2 management keys, the UDM SSH key, and the
    ZeroTier Central token — which `credentials derived zerotier record`
    delivers here from Central's own web console, as broad as the account
    it belongs to, which every Central token is, the token API's included
    (credentials.md §3). CI's own ZeroTier *member identities* are not in
    this channel: `physical` generates them into
    state, and they reach a job as an Environment secret.
-   Where one external service serves several consumers (Cloudflare),
    issue **separately-scoped tokens per consumer**: one per channel
    above, plus a third, zone-limited token for the UDM caddy's own
    ACME issuance (dns.md §4) delivered as a device secret.

### 1.2 Installing a chart: `helm.v4.Chart`

The API every component installs through, wrapped as
`kluster.lib.k8s.helm_chart`:

-   **What it is.** `helm.v4.Chart` renders the chart in the provider
    and hands each rendered object to Pulumi as its own resource. It
    does not create a Helm release, which is what `helm.sh/v3.Release`
    does instead. The trade is per-object diffs, drift remediation and
    Pulumi transforms and policies, against losing `helm list`
    visibility, release history and `helm rollback`, and the ability to
    adopt an existing release. This cluster is built from empty and
    every object in it is Pulumi's, so the losing side is empty too.
-   **OCI registries.** A chart reference may be a full `oci://` URL in
    `chart` itself, with no repository options beside it; `helm_chart`
    writes a pin's digest into that reference, and Helm refuses the
    pull when the version's tag resolves to another manifest. This is the
    wall the legacy program hit: it used `helm.v3.Chart`, which cannot
    read an OCI URL, so the Bitnami catalog's move to OCI forced
    single charts over to `v3.Release` (kluster-code#100). Private
    registries need provider ≥4.27 for in-process login; nothing pinned
    here is private.
-   **Hooks are dropped.** Any object annotated `helm.sh/hook` is
    omitted from the rendered output, test hooks unconditionally, so a
    hook a pinned chart renders is switched off explicitly rather than
    left to vanish silently. These are the ones the installed set renders
    by default. One is cert-manager's `startupapicheck` post-install
    Job, which polls a dry-run create until the API server's call to the
    webhook succeeds; it is disabled with
    `startupapicheck.enabled: false`, and what it waited for is part of
    the chart's readiness, below. NFD's post-delete cleanup is a Job with
    its own account and permissions that strips NFD's labels from the
    nodes once the chart is uninstalled; it is disabled with
    `postDeleteCleanup: false`. The VictoriaMetrics stack's sync job, a
    post-install and post-upgrade Job that fetches rules and dashboards
    from upstream, is disabled with `syncJob.enabled: false` (item 6 of
    §1). The VictoriaMetrics operator's pre-delete cleanup, a Job with
    its own account and permissions that deletes the operator's objects
    before an uninstall, is turned on by the stack chart over the
    operator chart's default and is disabled with
    `victoria-metrics-operator.crds.cleanup.enabled: false`. The provider's `includeHooks` (≥4.33) is
    not a substitute: it only writes hooks into a rendered directory for
    some other tool to apply.
-   **A chart is ready when its admission path is.** A webhook entry
    that names a Service and is rendered without a CA bundle cannot be
    called until something writes one — cert-manager's CA injector, for
    cert-manager's webhook and the Intel operator's — and until then the
    API server refuses every object the entry gates, a refusal
    `pulumi-kubernetes` does not retry. So `helm_chart` gives
    every chart a transform that sets `pulumi.com/waitFor` on each
    webhook configuration the chart renders, one JSONPath per such
    entry, and the chart resolves once every entry carries a bundle.
    Whatever is declared behind a chart is therefore declared against a
    webhook the API server can verify, and a component adds no wait of
    its own. The wait observes the configuration, not an admission call:
    each API server's own view of it is the cluster's to converge. A
    create refused because one API server has not yet observed the
    bundle fails the run by name, and the next run, its preview
    included, admits it, because everything the webhook needs already
    exists: the chart's objects are created in class order (below), so
    a run that stops anywhere leaves no webhook configuration without
    the permissions of what fills its bundle.
-   **A chart's objects are created in three classes.** Inside a chart
    the provider orders nothing beyond a custom resource after its
    definition and an object after the Namespace it is in; the objects
    of one set are created concurrently, and a workload whose pods
    cannot start holds an engine slot through its ten-minute await,
    while the first failure stops every step not yet started. So
    `helm_chart` gives every chart a Helm post-renderer,
    `kluster.lib.post_renderer`, which writes the
    `config.kubernetes.io/depends-on` annotation the provider turns
    into dependencies between the chart's objects. Each object falls
    into one class, by what it is and what else the render holds:
    -   **runtime**: what runs pods, a Service that selects pods a pod
        template of the same render makes in its namespace, and what
        routes API calls to a Service — a webhook configuration or an
        `APIService`;
    -   **products**: objects of a kind a definition in the same render
        defines, and a Service that selects pods no template of the
        render makes, an operator's or another installation's;
    -   **prerequisites**: everything else — definitions, accounts,
        permissions, configuration, Secrets, and objects of a kind
        another installation defines.

    Every runtime object depends on every prerequisite, and every
    product on every runtime object. A workload therefore starts with
    its accounts, bindings and definitions in place, and an operator and
    the webhook that admits its objects are up before those objects are
    created; deleting runs the other way, products before their
    operator. A webhook configuration sits beside its workload rather
    than after it, because the CNPG operator writes its own bundle at
    start and exits while either configuration is absent, and not before
    it, because the bundle await holds the configuration until its
    injector writes the bundle. The one ordering inside a class left to
    the cluster is that one: the CNPG operator may start before its
    configurations exist, exit, and be restarted by the kubelet within
    its Deployment's await.

    Objects of another installation's kinds are prerequisites because a
    chart's workload can mount what they produce — the Intel operator
    and the Barman Cloud plugin each mount the Secret of a `Certificate`
    in their own chart. A Service goes with the pods it selects, because
    the provider completes the create of such a Service only once its
    endpoints are ready. The edges are per class, so a workload also
    waits for prerequisites it does not read, none of which waits on
    anything the chart runs.

    The rule, `kluster.lib.install_order`, reads the render's text and
    writes the annotation into it, changing nothing else, so a value that
    the provider's YAML reader and another one read differently reaches
    the provider as Helm rendered it. A reference names an object where the provider
    registers it: an object of a built-in kind that lives in a namespace
    and names none is in the chart's. An object of another
    installation's kind that names no namespace and has to be referenced
    fails the render, naming it. The annotation stays on the live
    object, and nothing in this cluster reads it.
-   **CRDs.** Definitions in a chart's `crds/` directory are installed by
    default and become Pulumi's resources; `skip_crds` opts out. `helm
    upgrade` leaves such a definition as it was first installed. Here
    every run renders the directory with the rest of the chart
    (`IncludeCRDs` in the provider's
    `provider/pkg/provider/helm/v4/chart.go`, v4.35.2), so a bump that
    changes a definition shows it in the preview and updates it, ahead of
    the chart's workload (the three classes, above). A definition the new
    release dropped is deleted, and with it every object it defined, once
    each one's finalizers are gone. The
    Gateway API's definitions are an install-order entry of their own
    because no chart here carries them. A chart that ships its
    definitions as ordinary
    templates behind a value instead (cert-manager) is unaffected by
    either switch and needs that value set.
-   **A definition is installed without the prose of its fields**: the
    `description` of each schema in it, and nothing else. A property that
    a kind calls `description` stays, and so do the text of a printer
    column and the message of a validation rule. `k8s-base` keeps each
    definition in its state twice, as declared and as the API server
    answered, and every save moves the state whole
    ([state-backend.md](../physical/state-backend.md) §2), so this text
    would be a quarter of what each save moves. The rule is
    `kluster.lib.definitions`, which cuts the text out where it stands
    and writes nothing anew. It reads what is left again, and a
    definition that is not the published one but for its prose is
    installed whole.
    -   **Every definition goes through it.** A chart's do in the
        post-renderer above, whether they come from the `crds/` directory
        or a template. Those no chart carries, the Gateway API's and the
        volume snapshots', are applied by
        `kluster.lib.k8s.applied_definitions`, which applies the same
        rule. The definitions of Cilium are not here: its operator
        registers them itself, as it has them.
    -   **What reads the text is `kubectl explain`**, which then names a
        field and its type alone. What a field means is read in
        `packages/crds/crds.yaml`, or in upstream's reference. The API
        server validates, prunes and stores an object by the rest of the
        schema.
    -   **No operator puts it back.** Of what this stack installs, only
        cert-manager's CA injector may write to a definition it did not
        register. It writes the CA bundle of a conversion webhook, and
        none of these definitions has one.
-   **`lookup` reads the cluster.** The render is a server-side dry run,
    so a template's `lookup` sees what the cluster holds. A value a
    chart generates at render time, a certificate or a password, is
    stable across runs only where its template reuses what `lookup`
    finds, and every object carrying the value, or a digest of it,
    renders the same text from what it finds as from what it drew; a
    value that is not reused is a diff on every `up`, and one rendered
    differently once found is a diff on the first `up` after the
    install. The VictoriaMetrics operator's webhook certificate reuses
    its Secret while `admissionWebhooks.keepTLSSecret` holds, which the
    monitoring component states, so it is generated once, by the first
    install. Grafana's admin password is reused but not rendered the
    same: the Deployment's checksum of it hashes a second draw on the
    install, and the found password without its quotes afterward. So
    the monitoring component generates that password itself, into its
    state, and hands the chart a Secret of its own
    (`admin.existingSecret`), with which the chart renders neither its
    Secret nor the checksum.
-   **Values may be Outputs.** Because the render happens in the
    provider rather than in the language host, a chart value can be an
    unresolved Output — the limitation that made `v3.Chart` unusable for
    anything wired to another resource. A preview whose values are
    genuinely unknown still cannot enumerate what a template branches
    on.
-   **Transformations** are the generic `transforms` resource option,
    not the chart-specific `transformations` of `v3.Chart`; a transform
    cannot change an object's name or namespace.
-   **Dependency update** exists (`dependency_update`) and is unused:
    every pin here resolves to a packaged archive that already carries
    its dependencies, the VictoriaMetrics stack included — its own
    dependencies are OCI references, and they are inside the archive.
-   **A preview needs a reachable cluster**, because the render is
    server-side dry-run. A preview of this stack cannot succeed before
    `physical` has converged once (`pulumi-kubernetes` issue 3027).
-   **The fallback, recorded.** A chart that genuinely needs its hooks
    to run, or that has to adopt objects it did not create, is installed
    with `helm.sh/v3.Release` instead — one chart at a time, in the
    component that owns it, not by moving the stack.

## 2. Cilium: the load-bearing component

All decided behavior from architecture.md §3, expressed as config:

-   **Datapath**: the installation Cilium's and Talos' guides both
    document for Talos (rfc-007 §4.1) — Kubernetes IPAM, since Talos
    assigns every node its pod ranges; the agent's capabilities without
    `SYS_MODULE`, which Talos lets no workload use; Talos' own
    control-group mount; and kube-proxy replacement on, reaching the API
    server through KubePrism (`k8sServiceHost: localhost`,
    `k8sServicePort: 7445` — mandatory, there is no kube-proxy to fall
    back on). What the design adds: `NET_BIND_SERVICE` after the
    guides' capability list, which the BGP session's instance needs to
    listen on 179 (Cilium's manual, `bgp-control-plane-configuration.rst`
    L47–52 at v1.20.1); dual-stack with IPv4 primary; tunnel
    routing over `vxlan`, whose packets are addressed node to node and so
    ride KubeSpan; the MTU of KubeSpan's link, `conventions.KUBESPAN_MTU`,
    stated rather than detected, because the agent takes the tunnel's
    overhead off the MTU it is given and KubeSpan's link is selected by a
    firewall mark, which detection would miss; and policies that leave
    default-deny off, which the baseline below is. **BPF masquerading
    and the legacy host-routing switch stay unset**: BPF masquerading
    brings BPF host routing, which bypasses `netfilter` in the host's
    namespace, where the node firewall and KubeSpan's steering both
    live, and both upstreams answer that with the legacy switch; unset,
    masquerading is the iptables implementation and host routing takes
    the host's stack. Both families masquerade — pod v6 addresses are
    internal/unroutable, so outbound v6 is SNAT'd to the node's GUA; this
    *is* qbittorrent's outbound-v6 mechanism (architecture.md §3.5).
    Metrics: the agent's, the operator's and Envoy's endpoints, and
    Hubble's flow metrics. **A pod's MTU**: its device's is KubeSpan's
    1420, and its route MTU is that less the tunnel's overhead, 1370,
    which sets the segment size a pod advertises, so TCP inside the tunnel
    needs no discovery. A pod sending to a client behind a smaller link
    gets no packet-too-big through a balancer front, which relays no ICMP
    error to a backend, so the kernel's own detection of such a path is
    on in every pod: `pmtuDiscovery.packetizationLayerPMTUDMode:
    blackhole`, which after about three seconds of silence drops the
    segment size to 1024 bytes and probes upward. It is the chart's
    default, and the values state it (rfc-008 §4.1). **After 60 s Envoy
    closes a connection to a backend that carries no request**, the
    chart's `envoy.idleTimeoutDurationSeconds`, which reaches every
    cluster of every Gateway as one number. Envoy's pool can open a
    connection that no request then takes, so a backend whose server
    times out a silent connection sooner closes one Envoy still holds,
    and Authelia answers such a connection `408` and logs an error. The
    values state the default, as
    `kluster.conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT`, and the portal's
    server waits that long plus a margin for a request, so Envoy's close
    comes first. **A change to the
    values rolls the agent, the operator and Envoy.** The agent and the
    operator read the config map `cilium-config` when they start and not
    after, and Envoy its bootstrap in the config map
    `cilium-envoy-config`, so the values turn on the chart's
    `rollOutCiliumPods`, `operator.rollOutPods` and `envoy.rollOutPods`,
    which put a checksum of the config map each one reads on its pod
    template: a change that rewrites one replaces the pods that read it,
    and an `up` that rewrites neither replaces none. **The agent's
    DaemonSet and Envoy's each roll one node at a time**, by
    `maxUnavailable: 1` in the `updateStrategy` of each where the chart's
    default is two, so that neither pulls its image on two control planes
    at once (cluster/nodes.md §1.2; operations.md §2.2 says how long a
    roll takes and what stops one). **Envoy's pod carries a 128 Mi
    memory request and no limit.** On a node short of memory, Talos' OOM
    handler takes a pod with neither before any other, and Envoy is that
    node's front door. With the request, the handler takes another pod
    that has neither, such as the Cilium operator's, and on a node with
    none, the largest that has a request and no limit. On a control plane
    that is the API server, whose loss the front door outlasts
    (cluster/nodes.md §1), and on the worker the Cilium agent, whose loss
    takes the routes to the `lan` addresses with it, those of `lan-gw`
    and `media-gw` among them, until it is back. That is more than
    Envoy's own loss would take, and the request stands on the worker as
    well: the chart has one value for every node, and the worker is the
    node with the most memory (cluster/nodes.md §4.2). The request is an
    estimate over what Envoy read on the empty cluster (cluster/nodes.md
    §1.1), until a reading under traffic replaces it. A limit would have
    the kernel all but stop the front door at the threshold under it
    (physical.md §2).
-   **Envoy requests 60m of CPU on every node**, and has no CPU limit. A
    request is a share of a node that is full, and what one pod leaves idle
    the others use. A pod that requests none gets the least weight there is,
    and Envoy is what every request to an application goes through.
    -   **On a control plane** the figure is bounded by the room. Of the 1
        CPU allocatable (cluster/nodes.md §1.1) the pods left 110m, 165m and
        155m on 2026-12-31. Envoy's class is the highest there is, so where
        its pod does not fit it preempts another. At 60m it fits on each,
        with 50m, 105m and 95m left, and one of the three still takes the
        cloud's replica of the cluster's DNS, 100m, which has to run at that
        site, when that replica's node is lost. On a full control plane 60m
        is a share of 0.04 CPU even while etcd's group takes the whole of its
        own, against at most 0.036 used. etcd keeps its share whatever Envoy
        requests, since the weight of the pods' group follows the node's
        allocatable and not their requests.
    -   **On the worker** it is enough because the CI runners request
        little: what each pod is left on a full worker is cluster/nodes.md
        §4.2.
    -   **Nothing else a request waits for goes without.** The agent's pod
        weighs 100m, the request of the chart's `install-cni-binaries`, since
        the kubelet weighs a pod by its largest initialization container
        where that is more than its containers request. A request at a
        Gateway does not wait for the agent all the same: the datapath is the
        kernel's, and Envoy holds its routes and policies itself. The
        cluster's DNS requests 100m in Talos' manifest. Cilium's operator
        requests nothing, and no request waits for it.
-   **Envoy's container adds `NET_ADMIN` and `BPF`**, where the chart's
    default is `NET_ADMIN` and `SYS_ADMIN`. The image starts a small
    parent, the starter, which forks the Envoy that serves with no
    capability and `NO_NEW_PRIVS`. What needs a capability the starter
    does for it: it opens Cilium's pinned maps, looks a key up in them, and
    sets the mark and the transparency of a socket
    (`starter/privileged_service_server.cc` in `cilium/proxy` at the commit
    the image's tag names). It refuses to run without `NET_ADMIN` and one of
    `SYS_ADMIN` and `BPF`.
    -   **Why not `SYS_ADMIN`**: the process that serves has no capability,
        and still runs under the container's seccomp profile. The
        runtime's default profile lets a container that adds `SYS_ADMIN`
        call `unshare`, and `clone` with a namespace flag. So on a node that
        admits user namespaces, whoever took over the Envoy that the
        internet reaches could make one and hold every capability inside
        it. For `BPF` the profile adds the `bpf` call and nothing else
        (`contrib/seccomp/seccomp_default.go`, containerd v2.2.10).
    -   **What `BPF` is for**: the starter's own check, and that call in
        the profile. The kernel asks a capability for neither of the
        starter's two uses of it. A map is opened by the permissions of its
        pin, which is root's, as the starter is, and
        `kernel.unprivileged_bpf_disabled`, which Talos sets to 1, closes
        the creation of maps and the loading of programs alone
        (`kernel/bpf/syscall.c`, Linux 6.18.68).
    -   **No `NET_BIND_SERVICE`**: a Gateway's listener binds a port the
        agent picks, from 10000 up, and the datapath hands it what arrives
        on the Gateway's own.

    An Envoy that cannot read the maps still reports itself ready and
    answers `500`; operations.md §2.2 says how that is read.
-   **No `NodePort`** (Aetf/kluster-ops#397): whatever the datapath
    answers on a node's own address is internet-facing on a cloud
    node, because the subnet narrows no TCP or UDP port in either
    family (its list narrows only IPv6's other protocols and ICMPv6,
    security-audit.md M3) and the datapath answers a raw Service's frontend in BPF before the Talos ingress
    firewall sees the packet (physical.md §1–2). That set must be the
    declared `internet`-pool
    frontends and nothing else. hostPort and `externalIPs` are already
    forbidden (workloads.md §1), so the only frontends outside it are
    node ports, and **no Service allocates one**. Kubernetes allocates
    them to every LoadBalancer Service unless the Service sets
    `allocateLoadBalancerNodePorts: false`, and the kube-proxy
    replacement serves them on every node by default; a `lan`-pool raw
    TCP/UDP Service, whose traffic policy is `Cluster` (architecture.md
    §3.1), would then answer at a cloud node's public address. The
    Gateways' Services opt out through their `CiliumGatewayClassConfig`
    (below), a raw port's Service sets the field
    (workloads.md §1), and `type: NodePort` is on workloads.md §1's
    list of what a component may not do. Bootstrap verification: no
    Service carries a `nodePort` (physical.md §6). A `Local` Service
    still carries a `healthCheckNodePort`, which Kubernetes allocates
    whatever `allocateLoadBalancerNodePorts` says. Cilium answers it
    from a listener in the host network namespace, which the Talos
    firewall filters, so **`enable-health-check-loadbalancer-ip` stays
    off**: turned on, it adds a BPF frontend for that port on the
    Service's load-balancer address, which for the `internet` pool is a
    node's own address, ahead of the firewall. The chart's values state
    it.
-   **LB IPAM**: three static `CiliumLoadBalancerIPPool`s declared in
    Pulumi — `internet` (the
    on-the-wire node addresses: the cloud nodes' primary **private** IPv4s +
    the v6 GUAs — OCI 1:1-NATs a node's public v4 to its private one,
    the dedicated VIP's reserved address included, so a node's public v4
    literal would never match (architecture.md §3.2) — and the
    balancer's public IPv4 and IPv6, a class of its own that no arriving
    traffic carries and that answers, on the caller's own node, a
    connection that starts in the cluster; all from physical outputs,
    one single-address block each), `lan` (`192.168.71.0/24` + the
    ULA /64, outside every home network and the nodes' own VLAN 7
    alike), and `worker` (`conventions.cluster.POOL_WORKER`: the
    worker's static IPv4, `192.168.70.10/32`, a convention) — plus one
    dynamic pool, `worker-v6` (`conventions.cluster.POOL_WORKER_V6`),
    selecting the same `worker` pool label whose single `/128` block
    `worker-gua-sync` maintains from the worker's live preferred EUI-64
    GUA over read-only `AF_NETLINK` (never declared in Pulumi to avoid
    Server-Side Apply contention). Together `worker` and `worker-v6`
    serve the Services whose traffic arrives at the worker as the node
    it is: `wan-gw` sits at them, and the site's forward and pinhole end
    there, so a `SiteForward` port's Service asks for them; no
    advertisement selects either pool. Pool
    membership via the `serviceSelector` label from `conventions`. **Every Service on the `internet` pool's node
    addresses takes `Cluster`** (architecture.md §3.1), and **a Service
    whose raw port the balancer fronts asks for the balancer's two
    addresses beside the node addresses**, so a pod reaching one of the
    cluster's public names is answered on its own node and never dials
    the balancer, whose IPv6 front answers no cluster member
    (architecture.md §3.2). Bootstrap verification: pool-contains-node-IP.
-   **BGP**: Cilium **BGPv2** resources — `CiliumBGPClusterConfig`
    (node-selected to the homelab worker only) +
    `CiliumBGPPeerConfig` + `CiliumBGPAdvertisement`; the v1
    `CiliumBGPPeeringPolicy` is deprecated and **not used** (at the
    ≥1.20 floor it may be removed outright) — peering with the UDM
    (AS 65000) over both families, advertising `lan` VIPs as
    /32 + /128. The UDM side is physical's declaration of the site's
    BGP configuration on the controller (physical/gateway.md §1.3); the
    session only establishes once both stacks are up — acceptable,
    nothing LAN-facing exists before apps deploy. As declared
    (`components/cilium/bgp.py`): the cluster configuration selects the
    nodes at the home site, which is the homelab worker alone, since
    every other node is in the cloud, by the site label each node's
    machine configuration sets (`conventions.SITE_LABEL`); its one
    instance is `conventions.CLUSTER_ASN` and listens on the port the
    worker's firewall opens to the gateway, and its one peer is the
    gateway's leg on the cluster VLAN, the worker's default route, at
    `conventions.UDM_ASN` — the two ASNs the gateway's FRR
    configuration names from the same constants. Both families are
    negotiated on the one IPv4 session, as the gateway's configuration
    has it. The `/128`s therefore carry the session's IPv4 address as
    an IPv4-mapped next hop, which the UDM's kernel will not route
    through, and Cilium has no next-hop setting; the UDM's inbound
    route-map on the IPv6 family replaces it with the worker's
    link-local, so the UDM routes the `lan` pool in both families.
    The agent can bind the instance's port, which is below 1024,
    because the design grants it `NET_BIND_SERVICE` (the datapath
    bullet above). The advertisement selects the Services carrying the `lan` pool label,
    so the Services the `lan` pool hands addresses to are the ones
    announced. The session is a component of its own beside the rest
    of Cilium, installed behind the sealing controller, because its
    password is a sealed value.
    **Session hardening (2026-08-23, architecture.md §4.1)**: an MD5
    session password on both ends — BGPv2's `authSecretRef` on the
    Cilium side; **placement fact on top of §1.1**: the referenced
    Secret must live in the namespace named by
    `--bgp-secrets-namespace` (kube-system by default), so its
    SealedSecret is sealed for that namespace, which the chart's values
    state from the same convention rather than inherit — and, on the
    UDM side, a line of the site's BGP configuration, which is a secret
    in `physical`'s state and rests in the controller's site
    configuration. The UDM's
    FRR configuration applies an inbound **prefix-list** (`192.168.71.0/24
    le 32` + the ULA /64 `le 128`, deny the rest) plus a
    `maximum-prefix` cap, and on the IPv6 family the route-map that
    sets the next hop above — without the filter, a compromised worker
    VM (or anything claiming its static IP while it's down) could
    advertise arbitrary /32s — the DNS servers' addresses included —
    and MITM the whole LAN. Verified at bootstrap by advertising a
    bogus prefix (physical.md §6).
-   **Gateway API**: enabled; Envoy is the release's per-node
    DaemonSet, on every node, and Gateway traffic goes to the Envoy on
    the node it arrives at before any backend is chosen, so where a
    Gateway answers is decided by where its address is routed, and the
    client's address reaches Envoy under either traffic policy
    (rfc-007 §5.1). **The `Gateway`s, in `conventions.GATEWAY_NAMESPACE`,
    are the rows of `conventions.GATEWAYS`**, and what one has that
    another has not is a value of its row (architecture.md §3.3). Each
    asks for its addresses in its own `spec.addresses`, which
    Cilium's operator turns into the generated Service's
    `lbipam.cilium.io/ips`, and carries in `spec.infrastructure` the
    labels and annotations it copies onto that Service, the pool label
    among them. A Gateway is at every address of its pool, as
    `internet-gw` is (the node members and the balancer's two addresses)
    and `wan-gw` (the worker's static IPv4 and live GUA), or at one VIP of it:
    `lan-gw` at the `lan` pool's default VIP, which the homelab worker
    announces, and `media-gw` at a **second, dedicated `lan`-pool VIP**,
    a `conventions` literal, because the UDM firewall's IoT→media allow
    names it (physical/gateway.md §4.2). **`wan-gw` omits
    `spec.addresses` in Pulumi**, and each `SiteForward` Service omits
    `lbipam.cilium.io/ips`, so `worker-gua-sync` owns both IPv4 and live
    IPv6 bindings via Server-Side Apply (`PATCH` with
    `fieldManager=worker-gua-sync&force=true`): an isolated
    rotation layer working around Cilium `v1.20.4`'s `ipam.sharingIndex`
    leak (widen `worker-v6` with old and new `/128`, Server-Side Apply
    `wan-gw` and each `SiteForward` Service while skipping the generated
    Gateway Service, wait until every target Service drops the old IPv6
    from `status.loadBalancer.ingress`, then shrink `worker-v6` to the
    new `/128`). **Each carries the key its
    addresses are shared under**, `lbipam.cilium.io/sharing-key`, with
    the census's raw Services on its front: the pool's name where it is
    at the whole pool, and its own name where it is at one VIP, so a raw
    home port adds no address and is never handed the other VIP. The
    raw Services at `internet-gw`'s addresses are those of the
    `Balancer` ports and of the `Dedicated` ports, whose one address is
    the dedicated VIP's node's own, and those at the addresses of
    `wan-gw` are the `SiteForward` ports'. Every side of a share carries
    `lbipam.cilium.io/sharing-cross-namespace` set to `*`,
    since the raw Services live in their applications' namespaces and
    more than one may share a front (rfc-008 §4.1). Attaching a route to `media-gw` *is*
    the decision "reachable from the IoT VLAN", and the row records it
    as its `media` side (`conventions.routes`, dns.md §5), so the
    choice is on the row a reviewer reads rather than an argument at a
    call site. Apps attach `HTTPRoute`s (architecture.md §3.6 matrix).
    The Gateways share one `GatewayClass`, `cilium`, which the stack
    declares in place of the chart's own so that it can carry a
    configuration: its `parametersRef` names a `CiliumGatewayClassConfig`
    (`cilium.io/v2alpha1`, in `kube-system`) setting
    `spec.service.externalTrafficPolicy: Cluster`, which a
    configuration that sets any field imposes anyway and so is stated,
    `allocateLoadBalancerNodePorts: false`, so the Gateways' Services
    allocate no `NodePort`, and both IP families required. The
    Gateways' secret sync, which hands Envoy the certificates, stays on
    and is stated.
-   **Listeners and certificates** (rfc-007 §5.2): every Gateway has an
    HTTPS listener per **served zone** — the primary zone, served by
    definition, and every zone a route or an apex of the exposure census
    names, held or not (`conventions.routes.served_zones`, which the
    DNS-01 token's scope reads too) — on the zone's wildcard, terminating
    with the zone's certificate, and one HTTP listener, whose routes are
    the Gateways' own: the redirect to HTTPS, which matches every path,
    and on `internet-gw` the node check's (below). **An HTTPS listener offers HTTP/2 ahead of
    HTTP/1.1 in the TLS handshake, and Envoy speaks HTTP/2 to a backend
    only where the backend's Service port names it in `appProtocol`**:
    the chart's `gatewayAPI.enableAlpn` and
    `gatewayAPI.enableAppProtocol`, both on as Talos' guide for Cilium
    sets them beside `gatewayAPI.enabled`, since the installation is the
    guides' as written (rfc-007 §4.1); Cilium's guide for Talos names
    neither. So a backend that speaks HTTP/2 declares it on its Service
    port, and a backend whose port declares nothing is spoken to over
    HTTP/1.1. The ports are `conventions.GATEWAY_PORTS`, the same
    structure the node firewall opens for them (physical.md §2) and the
    balancer forwards. A route attaches to the HTTPS listeners from a
    namespace carrying `conventions.routes.ROUTE_LABEL`, which
    `allowedRoutes` selects on, and from no other; the HTTP listener
    admits only its own namespace, which holds those two routes alone.
    Two more kinds of listener are derived from the exposure census,
    each only where a row asks for it (rfc-008 §4.1): an **apex
    listener** on `internet-gw` for each zone an `Apex` names, HTTPS on
    the zone's own name with the zone's certificate, since the apex's
    record is the balancer's own addresses (dns.md §2); and a **bare
    listener** on `lan-gw` for each bare name of a `Bare` row, plain HTTP
    on the bare label alone, where the row's route redirects the bare name
    to the full one over HTTPS. Each admits routes from a namespace carrying the route label,
    and a held row's listener stands while the legacy VPS holds its name,
    since its route attaches all the same. **A handshake that names no
    host is closed, on every Gateway**: every HTTPS listener names one,
    and the operator makes those hosts the server names Envoy matches a
    connection on (`toFilterChainMatch`,
    `operator/pkg/model/translation/envoy_listener.go`). Cilium refuses
    two listeners of one protocol on one port only where their hostnames are
    identical, which neither kind's ever is. **A `Passthrough` row is
    refused by name, by the Gateways and by `expose` alike**: Cilium
    holds a TLS passthrough listener and an HTTPS listener on one port to
    conflict whenever their hostnames can match one name, and drops both
    (`listenerPairConflict`,
    `operator/pkg/gateway-api/status_listener.go`), so a passthrough for a
    name under a served zone would take that zone's wildcard listener, and
    every name of the zone, off the Gateway. The discovery server, the one such row, is a
    raw port instead, with a `PortRedirect` to it on 443
    ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
    **One certificate per served zone, for the apex and the wildcard
    together** (dns.md §4), in the Gateways' namespace so no listener
    refers across one, issued by **one `ClusterIssuer`, Let's Encrypt
    over DNS-01**, whose Cloudflare token is the sealed value
    `conventions.sealed.DNS01_TOKEN` in cert-manager's namespace (§1.1),
    the one a cluster issuer's credentials are read from under the
    chart's defaults.
    A row in a new zone is a new certificate and a new listener in the
    preview that shows the row. A renewal reaches Envoy with nothing
    restarted: the operator copies a referenced TLS Secret into Cilium's
    secrets namespace whenever it changes, and the agent pushes it to
    Envoy over SDS. A raw port that serves its own TLS has a
    certificate of its own from the same issuer, for the names it is
    dialed at, in its application's namespace (dns.md §4 item 2). Which
    anchor a client of a served name verifies against is
    [credentials.md](../credentials.md) §5, and an anchor a chart or an
    operator brings for its own internals, such as a webhook's CA, is
    that chart's, which the installation records and does not operate.
-   **The node check**: a health check of a cloud node, which
    `internet-gw` answers from the home site
    (`components.cilium.node_check`), for the balancer to ask of each
    node; what each backend set checks is physical.md §1. It is one HTTP
    request at the node's own address, on the Gateways' `http` port, at
    one path, `conventions.NODE_CHECK_PATH`, for any host. It arrives at a Gateway
    port, so the datapath hands it to the node's Envoy (physical.md §2),
    which forwards it to a responder held at the home site through the
    tunnel KubeSpan carries, the path every request to a pod at home takes.
    So a `200` says three things of the node: its Gateway answers, its
    datapath forwards, and its path to the home site carries the request
    and the reply. What carries it is a second `HTTPRoute` on
    `internet-gw`'s HTTP listener, matching the path exactly, which the
    Gateway API ranks ahead of the redirect's match of every path; every
    other path there, and every path on every other Gateway, is the
    redirect. The responder is the stock static server under a pin of
    its own, `versions:image-node-check`, answering every request with
    `200` and writing no line per request. A policy selecting it admits
    `ingress`, the identity what a Gateway forwards arrives with, on its
    port, and nothing else. The path is as public as the redirect beside
    it: anyone may ask it and learn that the cluster is up, and nothing
    behind it holds state. The responder is a held pod, at the class of
    §1 item 11, so these objects are a component of their own beside
    Cilium's, installed behind that class, rather than children of the
    Gateways.
-   **Egress Gateway**: not enabled. It refuses to start without BPF
    masquerading, which on this platform brings the legacy host-routing
    switch with it (Datapath, above). Nothing needs it: hath, the one
    workload that leaves by an address of its own, leaves by the
    reserved address on its node's primary private address, through the
    node's masquerading (architecture.md §3.2, rfc-008 §5.4).
-   **Route-level auth (the Authelia gate)**: the Gateway API
    **ExternalAuth HTTPRoute filter** (GEP-1494; **Cilium ≥1.20.2 —
    this sets the Cilium version floor**: the filter arrives in 1.20, and
    only from 1.20.2 does it fail closed on a target that is not
    declared, below)
    pointing at Authelia's Envoy `ext_authz` endpoint. This is how apps
    without native auth (syncthing's interface, the WebDAV server, …)
    get SSO-gated — the legacy traefik forward-auth middleware's
    successor. The gate is declared on the row, as the `gate` of a
    `Route`, whichever way the row's name is published, behind
    Cloudflare's proxy or past it, and it stands on every Gateway the
    row is on, the home's among them, but for a home side whose row
    says why it is open (`Ungated`, dns.md §5). At home the worker's
    Envoy asks the portal, whose pod is on the same node, by the same
    filter and through the same grant. Each form of the gate asks the
    portal at an endpoint of its own
    (`kluster.components.apps.exposure.PORTAL`): the session form,
    which redirects a browser to sign in, and the Basic form, which
    answers a challenge for a client that cannot follow a redirect. Whom
    the portal admits on a gated name is that name's admission
    (`kluster.components.apps.authelia.ADMISSIONS`): a group or a user,
    with one factor or two, and Basic is always one.
    What the filter names — Authelia's namespace, Service, port and
    each form's path — is served by Authelia's component in `apps`,
    with the `ReferenceGrant` that lets a route in an application's
    namespace name that Service, each such namespace named in it. The
    namespace is the legacy server's, `serving-system`, where its
    ported ciphertexts open (workloads.md §5). **Below Cilium 1.20.2 a target that is not declared
    drops the gate rather than closing it**: a filter whose Service is
    missing, or whose reference no grant allows, is left out of the
    route, which is programmed with its backend and serves
    unauthenticated; 1.20.2 marks such a route invalid instead
    (cilium/cilium#47929). So **the gate's floor is 1.20.2, held at the
    pin**: the Cilium chart's pin carries that floor, and `update_crds`
    refuses a pin below it
    ([Aetf/kluster#682](https://github.com/Aetf/kluster/pull/682)).
    Authelia's Service and grant stand before any gated row does all the
    same, since a route marked invalid serves nothing. Two
    things the gate does not guard, which the portal's configuration
    holds to: the identity headers (`Remote-User` and the rest) are
    copied from its answer only where the answer carries them, and
    Authelia sets them only for a signed-in subject, so an application
    that trusts them sits under no `bypass` rule, and every route that
    forwards a request without a gate removes them from it; and the first
    element of the `X-Forwarded-For` the gate hands the portal is the
    client's own word, since Envoy appends the peer it saw to what the
    client sent, so the portal's access rules and its regulation key on
    no client network while the header is forwarded this way. Regulation
    therefore bars a name and never an address, and each application
    that signs in by Basic is given an account of its own, so that a
    wrong password in one bars no other and no person. The Basic form
    counts a wrong password under the account's own name, as the
    portal's sign-in does, whichever name the client sent, the account's
    mail address among them.
    **The password of a client that signs in by Basic stops at the gate**,
    since whoever holds it opens all that the account opens. Each gated
    route takes the `Authorization` header off once the gate has read it,
    so no application behind a gate has a sign-in of its own by that
    header. A browser's session at the portal is one cookie for the whole
    zone, and every application of the zone is sent it, as intended
    ([threat-model.md](../threat-model.md) §4).
    Bootstrap verification: confirm the filter **fails closed** when
    Authelia is unreachable
    (fail-open was reported against early builds, cilium#47178), and
    when its target is not declared — no Service, and no grant — which
    takes a different path through the operator. Because every
    gated app (syncthing's interface included, where fail-open hands
    whoever asks the household's files) rides this one mechanism,
    fail-closed is also **verified continuously, not only at
    bootstrap**: a standing **auth canary**, which Authelia's component
    declares in a namespace of its own, `auth-canary`, which the
    portal's grant names as it names every gated namespace. Its target
    is a static responder behind a route of its own on the portal's
    name, whose path `/canary` the session form of the gate guards with
    the filter every session-gated row carries (`gate_filter`), asking
    the portal across namespaces through the grant as a gated route
    does, and which an access rule admits the administrators alone to.
    That route is on `internet-gw` and on `lan-gw`, as the portal's own
    is, and every five minutes the CronJob `auth-canary` requests the
    path at both with no credential, at once. **From outside**, it asks
    at the portal's public name. The portal is published behind the
    proxy, so the request goes out of the cluster to Cloudflare's edge,
    and back through the balancer to a cloud node's Envoy, where the
    visitor of a gated route at the cluster's front arrives whichever
    way the route's name is published, and whose check crosses to the
    portal at home. At an address the cluster holds, it would be
    answered on the caller's own node (cluster/architecture.md §3.2),
    whose Envoy answers no visitor to that front, so Authelia's
    component refuses a portal published past the proxy. **At home**,
    it asks under the same name at the `lan` VIP, as a browser there
    does, and the worker's Envoy answers it, the one that answers every
    visitor at home. A gated route on `media-gw`, or at the home site's
    front on `wan-gw`, is answered by that Envoy too, and no run asks
    at either: its filter comes from the function the canary's does, so
    a release that stops gating shows at the canary, and a gate missing
    from that route alone does not. The CronJob's pod is held at the
    home site, where a lost uplink is silence on the road from outside;
    from a cloud node it would be the `403` of a gate whose portal does
    not answer. A run asks again for half a minute while nothing
    answers, so a loss of a few seconds fails no run. It passes where
    both requests are refused, by a 401 or a 302 to the portal: the
    target's own answer is the gate failing open, and an error status
    is the gate failing closed without the portal, or a fault on the
    way to the gate. The scheduled-job family's rules over the CronJob
    are its alerts, both `routine`, the failed one firing on any run
    that was not refused on both roads. **An open gate is an alert of
    its own for each road**, `GateOpen` from outside and
    `GateOpenAtHome` at home, both `urgent`, which Authelia's component
    declares beside them, since a gate open to the internet and one
    open at home are not the same loss. A run reads a status, which
    does not say what answered: a `200` is the portal's own page where
    the canary's route does not take the request, and a `502` can be
    Cloudflare's. So each alert reads the gateway instead, where
    Envoy's router takes a request for the target only once the gate
    has let it through: any such request vmagent reads within the last
    hour fires it, whatever came back, and a refusal, a failed check or
    a request that never reached the gate does not. vmagent reads the
    Envoys from the home site, so an open gate on a node whose path
    home is cut goes unseen while the cut lasts (operations.md §10.2).
    So a Cilium upgrade regressing to fail-open pages instead of
    silently exposing every gated app, and Cilium bumps merge only with
    the canary green. **While the worker is down nothing asks the gate
    and nothing reads it**: the canary, the portal and the monitoring
    are all held there. Neither road serves a gated name then, since
    the `lan` pool is announced by the worker alone and a cloud node's
    check finds no portal, and what tells of the loss is the cluster's
    missed check-in (operations.md §4). The gate's check is held to
    rule 6's bounds on it
    ([cluster/migration.md](../cluster/migration.md) §0), its errors
    and its latency, and the workload family alerts on both (§1 item
    6).
    (Per-app fallback auth layers were considered and rejected: N app
    configs guarding against one mechanism's failure is the wrong
    layer — harden and monitor the mechanism.) Apps with
    native OIDC (immich, grafana, matrix, splitpro) are unaffected by
    this mechanism's availability.
-   **The cluster's DNS answers on each site** (cluster/architecture.md
    §1.1): a pod resolves at a replica on its own site, so a pod on the
    worker keeps resolving while the home uplink is down, when it
    reaches no cloud node. The cluster's DNS is Talos' bootstrap
    manifest: two replicas placed, beside the OS label, by a preferred
    anti-affinity over the hostname alone, so both can be on control
    planes. `components.coredns`
    adds two fields to Talos' objects. The `coredns` Deployment gains a
    topology spread over the site label, `topology.kubernetes.io/zone`,
    with `maxSkew: 1` and `DoNotSchedule`, counting the pods of one
    replica set at a time (`matchLabelKeys: [pod-template-hash]`), so
    the two replicas the manifest pins land one at each site, a rollout
    included. Counting the old pods too, a rollout can end with both new
    pods in the cloud: the old cloud pod goes first, its replacement
    lands there, and the next new pod fits there as well, beside the old
    home pod, which goes last. While the worker is down its replica stays `Pending`
    rather than joining the cloud one, because the worker's site still
    counts (`nodeTaintsPolicy: Ignore`); the cloud replica keeps
    running, since a spread decides only where a new pod goes. The
    `kube-dns` Service gains `trafficDistribution: PreferSameZone`: the
    EndpointSlice controller hints each endpoint with its node's zone,
    which is its site, and the chart's `loadBalancer.serviceTopology`
    has the proxy replacement honor the hints, so a client is sent to
    the replica at its own site while that replica serves, and to any
    replica while none at its site does (Cilium's
    `pkg/loadbalancer/writer/writer.go` L582–616 at v1.20.4). **The patches are a layer over Talos'
    objects, not the manifest taken over.** They apply by server-side
    apply under a field manager of their own, `kluster-coredns`, and
    name only fields the manifest does not set. machined applies a
    bootstrap manifest only while its object is missing, and
    `talosctl upgrade-k8s` applies it again by server-side apply as the
    manager `talos`, which removes only fields `talos` owned; so Talos
    keeps every field it writes, the replica count among them, and the
    patched fields stay. A Talos release whose manifest sets one of them
    takes it by forced ownership, and the patch, which does not force,
    then fails on the conflict when next applied rather than taking the
    field back. An object Talos recreates comes back without the patch:
    machined recreates a deleted object, and `upgrade-k8s` with forced
    manifests recreates one whose change touches an immutable field. The
    next `k8s-base` apply, whose refresh finds the fields gone, applies
    the patch again. Removing the component releases both fields and leaves
    Talos' objects as its manifest writes them. The Talos source lines
    each statement rests on are cited in the component.
-   **Hubble**: enabled with relay + UI off (its flow metrics — drops,
    TCP, flows, ICMP — into VictoriaMetrics; no standing dashboard, per
    the standing-rent rule). Relay and the UI are not installed, so
    reaching the UI takes a change to the program that turns both on, with
    what Relay needs beside it (below), and an apply of each stack the
    change touches. **Hubble's TCP server is off**, its listen address
    empty and its TLS off: its one client is Relay, which is off (rfc-007
    §4.3). So the chart renders no CA and no server certificate for it,
    and the agent opens no listener on 4244, in plaintext or otherwise.
    What stays is the agent's local socket, which `hubble observe` reads
    from inside the agent's pod, and the metrics server on 9965, which
    the listen address and its TLS do not reach. Turning Relay on brings
    both settings back, beside the firewall opening rfc-007 §4.3 names.
    The peer Service Relay would call, `hubble-peer`, is replaced,
    deleted first, whenever its ports change: the chart serves it on
    443 with TLS on and on 80 with it off, and `pulumi-kubernetes`
    cannot preview that change in place (`components.cilium`).
-   **Network policy stance** (architecture.md §4.1): default-deny is a
    per-namespace app concern; this stack ships only the cluster-wide
    baseline, a `CiliumClusterwideNetworkPolicy` selecting every pod that
    **denies egress to `169.254.0.0/16` except `169.254.116.108/32`**:
    the OCI metadata service serves the machine config, and OCI's IMDSv2
    header is static, so this policy is the only thing between a
    compromised pod and the cluster PKI (architecture.md §4.1;
    bootstrap verification in physical.md §6); the one address excepted
    is where Talos' host DNS answers pods, which the cluster DNS forwards
    to. A deny rule alone switches every pod it selects to default-deny
    egress, so the baseline sets `enableDefaultDeny` false in both
    directions and leaves default-deny to the per-namespace policies
    (rfc-007 §4.5). The baseline holds the metadata range and nothing
    else.

    A second static `CiliumClusterwideNetworkPolicy`,
    `deny-home-delegated-prefix` (`components.cilium.worker_gua_sync`),
    selects every pod with `enableDefaultDeny` false in both directions
    and denies egress to `cidrGroupRef: home-delegated-prefix`.
    `worker-gua-sync` populates `CiliumCIDRGroup/home-delegated-prefix`
    dynamically from every global IPv6 address outside ULA on the
    worker's host interface over read-only `AF_NETLINK` (including
    deprecated, tentative, and non-EUI-64 addresses, excluding
    `IFA_F_DADFAILED`, masked to `/min(prefixlen, 60)` with a `/48`
    floor). During a prefix
    rotation both old and new delegated prefixes stay denied across
    overlap, and on a transient zero-GUA reading an existing non-empty
    group is retained fail-closed rather than cleared. Every machine of
    the home holds a global IPv6 address in that prefix — the homelab
    host's leg on the cluster VLAN among them, which the worker reaches
    on-link where no gateway policy sees the packet. **A deny that no
    namespace can need an exception to is cluster-wide, and a deny a
    namespace may carve is the application base's**: no reach names an
    address in the prefix, since a reach is private space
    (`kluster.lib.k8s.Reach`), and the platform's pods call the home at
    its private addresses. A workload that dials whatever address a peer
    announces, as syncthing does, does not reach a device at home by its
    global address: the device opens the connection toward the
    workload's own front, and a reply is not new egress. **The worker's
    own address is in the prefix and takes no exception.** A pod still
    reaches what a Service holds there on its own node: that node's
    Envoy takes a connection to `wan-gw` ahead of pod policy and enforces
    policy against the backend it picks (workloads.md §1), and a
    `SiteForward` port is judged by the pod serving it; any other port
    there is a node's listener, which an application pod is denied
    whichever way Cilium classifies the address.

    **Permissions and host-network metrics controls of
    `worker-gua-sync`.** Its `ServiceAccount` holds
    `resourceNames`-scoped Server-Side Apply permissions (`get`,
    `create`, `patch` — zero `delete`, zero write on any
    `CiliumClusterwideNetworkPolicy`) on
    `CiliumCIDRGroup/home-delegated-prefix` and
    `CiliumLoadBalancerIPPool/worker-v6`, read-only `services`
    cluster-wide, `get`/`patch` on `Gateway/wan-gw` in `gateways`, and a
    per-namespace `Role`/`RoleBinding` on `<row.name>-internet` emitted
    by `exposure.port()` for each `SiteForward` port. Because Cilium
    ignores `endpointSelector` `CiliumNetworkPolicy` rules on
    `hostNetwork: true` pods, `worker-gua-sync` emits no
    `CiliumNetworkPolicy`; the metrics listener is controlled by binding
    strictly to `--listen-host=192.168.70.10` (never the worker's public
    GUA) behind Talos's worker-only `NetworkRuleConfig` opening TCP port
    `9966` to `CLUSTER_RANGES` alone (physical.md §2).

    **Blocking an application's pods from the home and the
    management plane is the application base's**: `application_namespace`
    (`kluster.lib.k8s`; workloads.md §1) declares in every application
    namespace a second policy, `egress-block`, of deny rules alone and
    with default-deny off in both directions, so the block leaves a
    pod's egress open except toward three things. **Private space outside
    the cluster** is every RFC 1918 address and every unique-local IPv6
    address
    (`fc00::/7`) outside the pod, Service and `lan` pool ranges: the site
    networks, the cluster VLAN's residents that are not nodes, the
    overlay, the cloud network's residents that are not nodes, and the
    unique-local address KubeSpan gives each node, which no declaration
    holds, wherever Cilium does not hold it as the node's; where it does,
    the rule for a node's listeners below holds it instead. **A node's
    listeners** — Talos' `apid` and `trustd`, the kubelet, etcd, the node
    exporter, Cilium's own ports — are denied by identity, `host` and
    `remote-node`, since a CIDR rule does not match an address Cilium
    holds as a node's, on every port but the API's. **The
    kube-apiserver**, at that port on a node, is denied to every pod its
    namespace does not declare as a client. A namespace's declared
    reaches and API clients are carved out of the deny rather than
    allowed over it, because in Cilium a deny
    outranks every allow, whichever policy states it; and that is why the
    block is the namespace's and not the baseline's. A per-application
    exception needs a per-application rule, and the baseline also selects
    the platform's pods, whose work is the management plane: the scraper
    reads the kubelet and the host's metrics ports, Alertmanager posts to
    Home Assistant, the controllers call the API, the cluster DNS forwards
    to host DNS. **Outside the block** stand a namespace this stack
    declares with `namespace`, and a pod on the host network, which is
    the host's endpoint (security-audit.md H1); a call from either to
    another node's management port leaves its node to a node address,
    rides KubeSpan and enters on `kubespan`, which the ingress chain
    accepts ahead of every rule, so each service's own authentication is
    all that stands in its way. A home machine's global IPv6 address is
    denied cluster-wide by `deny-home-delegated-prefix` (above), not by
    the application block: a pod in a namespace this stack declares is
    held from it as an application pod is, and a pod on the host network
    is held by neither.

## 3. What this stack deliberately does not do

-   No ingress of its own — gateways are wiring; an application's
    routes arrive with `apps`, and the balancer's listeners for public
    ports are `physical`'s (physical.md §1). A component of this stack
    may declare routes of its own, through `expose`, the call every
    application makes: the monitoring component's dashboard name is its
    own, not an application's. The component takes Grafana's roll of
    route rows and declares a route for each, and Grafana answers at the
    row's name; a row that publishes a name has its record declared
    beside its route, through a Cloudflare provider the stack opens with
    the zones token for that alone, and a roll that publishes none, an
    empty one or a held row's, builds no provider and reads no token.
    The roll is the route rows of the census's exposure keyed by the
    monitoring namespace, `mon` among them, which publishes the
    dashboard's name (rfc-007 §7.4, migration.md §2). With it the
    component is handed Grafana's client of the portal and the
    ciphertext of the client's values, which `k8s-base` declares as a
    SealedSecret in that namespace (workloads.md §4).
-   No app namespaces, quotas, or per-app policy.
-   No application's backup schedules — VolSync `ReplicationSource`s
    are declared beside their claims in `apps` by `claim` and the
    retention classes, each with its repository Secret (workloads.md
    §3); this stack installs the controller, the backup-freshness
    vmalert rule family, and the backup-size family with the reader it
    reads, the backup-sizes reader in `monitoring`, which reads off each
    source's status how many files its last copy read
    (`components/monitoring/backup_sizes.py`). The platform's own backups are this stack's:
    the metrics stores' (§1 item 6) and etcd's (§1 item 9).
-   No DNS records (declarative/dns.md) but those of its own route
    rows that publish a name (first bullet), and none while it holds no
    such row.
