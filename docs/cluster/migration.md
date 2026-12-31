# Migration Plan: Legacy (kluster-code) → Next Gen

How the workloads and data move from the k3s legacy cluster to the new
one, in dependency-ordered waves, ending with the legacy deployment
decommissioned. Target shapes per app are
[declarative/workloads.md](../declarative/workloads.md); this document
owns sequencing, data movement, and teardown.

> **Status**: the plan [rfc-008](../rfc/rfc-008-workload-migration.md)
> designs. Its §5 carries each application's component, data move,
> verification, cut and rollback, and its §5.9 the soaks and the
> calendar; this document stays at the plan level.

## 0. Standing rules (apply to every step)

1.  **Build, land, verify, cut, per application.**
    -   **A component merges unwired before its application moves.** Its
        module, parameters and tests land in a pull request of their
        own, and no program calls it, so the merge declares nothing and
        changes nothing live. Its census rows arrive with the wiring.
    -   **The legacy application is stopped by a kluster-code change**,
        not by `kubectl scale`: kluster-code's deploy applies on every
        merge to its `main`, and would undo a scale made by hand. The
        stop is for an application with state to move: it sets that
        application's workloads to no replicas, keeps every claim,
        Service, front and Secret it holds, and merges at the head of
        the window, before the data move (§3). hath's stop is its
        client's Deployment alone (§2). An application with no state to
        move is not stopped, and its legacy side answers until its cut
        moves the name: Wave B's `haos`, the doors and Grafana.
    -   **Land.** A pull request wires the component into the `apps`
        program and adds its route rows, a row on `internet` held by the
        legacy estate (rfc-008 §3.3), save one whose legacy record is
        already gone, which lands published (rfc-008 §3.2). The
        application runs on the new cluster and its route attaches to the
        Gateways, while no public record and no rewrite names a held row,
        so its name still resolves where the legacy estate publishes it.
    -   **Verify.** The name is requested at the cluster's front door,
        `curl --noproxy '*' --resolve <name>:443:<address>`, at the balancer's address
        for a row on `internet` and at the VIP of each home Gateway the
        row sets, which reaches the new application exactly as a
        client's request will after the cut.
    -   **Cut.** A second pull request deletes every legacy declaration
        of the name — its block in `legacy.py`, the web origin's address
        for an apex, a rewrite rule on the resolvers' declared list —
        and takes the row out of the held state, so `apps` publishes the
        record and `dns` the rewrite. A row of `LEGACY_VHOSTS` goes in a
        change of its own, behind `physical`'s gate
        (physical/gateway.md §1.5). Verification needs something
        deployed, and a merge is what deploys, so the land and the cut
        are separate merges; hath, authelia, matrix and seedwatch take a
        third (§2).
    -   **A window's applications land together and cut together.** One
        that does not verify is left out of the cut, and its land is
        reverted on its own. A home-only application publishes no record
        to collide with, so it lands with its row published, and its cut
        deletes the legacy name's vhost row or block.
    -   **Legacy stays intact and re-startable until verification
        passes.** The rollback follows how far the move got: before the
        land, revert the stop; after the land, release in state each
        resource the land declared protected — a protected claim, a
        backed claim's restic password, a database's `Cluster` — then
        revert the land, which deletes the workload and those resources
        and withdraws the record or rewrite of a row that landed
        published, then the stop, then hide what the land wrote to the
        backup buckets, so that a land retried after it backs
        up to the same paths (storage.md §3.3 for the release, storage.md
        §5 for the hide); after the cut, revert the cut in one merge,
        re-run the chain if its first run fails on the Cloudflare record
        collision (rule 2), and then go back as after the land: the release, the
        land's revert, the stop's, and the hide. The cut of a
        `LEGACY_VHOSTS` row is reverted before the public names', behind
        `physical`'s gate. **The stop is reverted only once the land's
        revert has applied**, since two servers of one application would
        otherwise run at once: immich's would hold one library
        under two databases, and either can delete a file that the other
        lists. Where one pull request moved several
        applications and only some go back, each revert is cut down to
        those, and the stop's also starts the legacy services they
        depend on. An application that was not stopped has no
        stop to revert, and after its cut the cut's revert is its way
        back: its legacy side served beside the new one from the land
        on, so the land may stay. hath's way back is its own, since its
        new client is stopped by hand first, and Wave D's keeps this
        order and adds a hold at no replicas (§2; rfc-008 §3.6).
        The portal has no way back: the step after a wave's soak spends
        it (§2), and Wave A1's retirement, which followed its soak,
        removed the legacy portal a revert would land on (rule 3). Data written to
        the new application after its cut is not carried back.
    -   **A legacy service that other legacy applications depend on
        stops when its last legacy consumer has moved**, not with its
        successor's land. The mail relay keeps relaying for legacy
        immich and the legacy monitoring until Wave C's head. The
        authentication service serves beside its successor until Wave
        A1's cut, when its legacy consumers change over: the OpenID
        Connect clients by the portal's name, and the legacy
        forward-auth checks by a kluster-code change merged once the
        cut's run has succeeded, which points them at the new service's
        public authorization endpoints, so the gated legacy fronts ask
        the one service whose sessions the portal issues until each is
        cut. A check cannot ask by the name ahead of the cut, since the
        legacy front deletes the forwarded headers it carries
        (rfc-008 §3.5). That target, and the portal's endpoints for it,
        go with Wave B's retirement at the end of its soak (rule 3),
        since the way back of `spool`, the last of the gated fronts, is
        the legacy front behind those checks.
    -   **The legacy application is removed by a second kluster-code
        change at the end of its cut's soak**, one piece of the wave's
        retirement, which is recorded before the next head starts
        (rule 3): the component goes, and its claims' directories are
        mapped or deleted in the retained-volume census (§3).
2.  **The DNS cut is per application, with no big-bang DNS day.**
    `dns` deletes the legacy record and `apps` creates the application's
    — or `k8s-base`, for the name the monitoring component serves — at
    the same name. Neither stack can adopt the other's record, and
    Cloudflare refuses a CNAME beside another record of the same name.
    `deploy.yml` runs `up-dns` in parallel with `up-cluster`, which applies
    `k8s-base` and then `apps`, behind the physical gate ([framework/ci.md](../framework/ci.md) §3),
    since `src/kluster/components/dns/legacy.py` holds only the legacy
    VPS anchor (`archvps.hosts`, Wave F) and no application names. Where
    a cut or reverted cut swaps a name between `dns` and `k8s-base` or
    `apps`, whichever side reaches Cloudflare while the other record
    still stands fails on Cloudflare's refusal, while the deleting side
    removes its record; a re-run of the chain then creates the
    replacement record and converges, so a window re-runs the chain
    until it succeeds before it verifies the cut.
3.  **The old architecture retires with each move: stopped at the cut,
    removed after the soak.** The old architecture of a moved
    application or domain is everything that served, wrote, deployed,
    checked, built or described it before its new owner did and that
    its new owner does not use. Today it is found in kluster-code, on
    the homelab host (units, timers, containers, scripts and their
    state), in yadm and the aconfmgr configuration yadm holds, in
    homelab-ops and homelab-containers, on the gateway, and in this
    repository's prose and word lists.
    -   **At the cut, or the flip, nothing but the new owner acts on
        what moved.** A path that writes, deploys or checks it outside
        the new owner is stopped, its unit disabled rather than
        removed, and the cut's pull request carries the sweep
        AGENTS.md's gate asks for, with the old paths' names among its
        patterns. What the way back uses stays until the soak ends
        (rule 1).
    -   **At the end of the soak, the rest is removed**, before the
        next wave's head, or on its own for a move no wave follows: a
        removal commit in each place that holds a piece of it, the
        legacy application's kluster-code removal among them (rule 1).
        A sweep finds the pieces, with patterns for the moved thing's
        names and the old paths' verbs run in every place, each with a
        positive control ([sources-of-truth.md](../sources-of-truth.md)
        §4, group S). The retirement is recorded on the wave's issue,
        place by place, with the commit or the sweep that found
        nothing, and in column 4 of the domain's row; the next head
        starts once it is recorded.

    Which tracker holds each domain until then, what a change there
    takes, the step that flips it, and the interim rule for a change
    made before the flip: [sources-of-truth.md](../sources-of-truth.md).
    What the gateway's retirement covered, piece by piece:
    physical/gateway-cutover.md §7.
4.  **The worker's size covers every wave, and no wave changes it**
    (nodes.md §4.2). It runs at 16 vCPU and 64 GiB of memory,
    `HOMELAB_VCPUS` and `HOMELAB_MEMORY_GIB` in
    `kluster.conventions.homelab`, beside the legacy cluster's share of
    the host's memory, so no wave's head waits on memory the legacy
    cluster frees, and a rollback restarts a legacy application without
    touching the worker. Its two disks are sized the same way, for no less
    than each holds at the end of the waves: the system disk for the
    images, the logs, the agents' buffers and the `emptyDir`s
    (`HOMELAB_DISK_GIB` in the same module, nodes.md §4.2), and the pool
    disk for the claims (`HOMELAB_POOL_DISK_GIB`,
    physical/homelab-host.md §1). No window of a wave grows either. Where
    a reading asks for more, the growth is that section's, at any time.
5.  **Sealing key first, then rotated last**: the legacy sealed-secrets
    key is carried into the new cluster before any legacy ciphertext
    is ported (§1 item 5); it is regenerated, and the legacy key
    deleted at decommission (§4, Wave F) — carry-for-continuity,
    rotate-for-hygiene.
6.  **Rule: every wave passes a gate on the workloads' objectives
    before the next one starts**: the objectives
    [declarative/workloads.md](../declarative/workloads.md) §1 gives the
    workloads and [nodes.md](nodes.md) §1 the control plane, the bounds
    below, and the moved applications' logs. The platform's own
    readings, etcd's but its quorum, the boot volume's, CPU and I/O
    pressure and the network's, are diagnostics (nodes.md §1): each is
    recorded beside the previous soak's value, and none stops a wave.
    -   **The window** runs from the wave's cut to the end of its soak
        (rfc-008 §5.9), less the peak windows the wave's issue records:
        another land's image pulls, a claim streamed through the API
        server, hath's warm copy. Each reading over it is recorded beside the
        previous soak's value. hath's soak, and its window, run from its
        land's `Startup completed successfully`, the line its client logs
        once the network has tested its port: the client's start is where
        the network meets the new address, and the cut restarts nothing.
        hath's cut merges at the next sitting, a day or more later, on
        the soak's first day of readings. Wave A1's baseline is 24 hours
        of the empty cluster after the verification gate (§1 item 4). An
        objective is judged over the time the home uplink is up, and a
        stretch the operator rules out counts for neither side.
    -   **A planned stop of a moved application is left out as a peak
        is**: a stop made on purpose, such as a move of its data, and
        recorded on its issue with its start and its end, joins the
        window's exclusions.
    -   **A wave moves on only when, over its window:**
        1.  **Routes**: every interactive route holds its objective at
            the front door (declarative/workloads.md §1): no error of a
            route, a `5xx` other than `501`; and each route of single
            requests and answers responding within 1 s at the 99th
            percentile over every 5 minutes; each of the two but for a
            spell outside it for at most 10 minutes at a stretch and at
            most once in any 2 hours. A spell of errors that short is a
            rollout that replaces a backend's one pod, as item 2's spell
            of check errors is the portal's, and a spell of slow answers
            that short is a window whose few requests held one slow one.
        2.  **Workloads**, across the cluster: no container of an
            application restarted twice within 2 hours, and no
            container killed for exceeding its memory limit; no Deployment, StatefulSet
            or DaemonSet short of its ready replicas for 10 minutes; and
            no error of the gate's ExternalAuth check, and each check
            answered within 1 s at the 99th percentile in every 5
            minutes, each of the two but for a spell outside it for at
            most 10 minutes at a stretch and at most once in any 2
            hours. The 2 hours are this rule's repeat. A
            platform container's restarts are a diagnostic: one that
            reaches an objective, as Envoy's does, is read where that
            objective is read, at the front door, in the backups'
            freshness, at the check-in, and a controller that holds a
            lease reaches none. The 10 minutes on the replicas are a
            Deployment's default progress deadline, the controller's own
            bound on a rollout that has stopped progressing, and a spell
            of check errors or of slow checks that short is the portal's
            own rollout, which replaces its one server and waits at most
            a minute for the next to start. An OOM kill is a container at
            its memory limit: a limit under what it needed, which rule 7
            does not allow, or a file written faster than its disk took it
            (operations.md §13.2). The readings
            are kube-state-metrics' restart, termination and replica
            series, and the ExternalAuth check's errors Envoy counts and
            the time it waits for the portal's answer, and the
            `k8s-base` alerts read the same readings at the same bounds,
            so what stops a wave also alerts between waves.
        3.  **Backups**: every backup is fresh: no alert of the
            backup-freshness or scheduled-job families held over the
            window, and each database's WAL archive current.
        4.  **The control plane** holds its objective (nodes.md §1):
            quorum and an API server answering through the balancer at
            every moment, read over the whole window, its excluded
            peaks and planned stops included, since the objective holds
            through them: no moment without a quorum of etcd's members
            that have a leader, and no moment without an API server
            answering its scrape, which reads the servers rather than
            the balancer, since no store holds the balancer's view; and
            no deploy run of the wave failed on a fault of the control
            plane, which the wave's issue records with each failed run's
            cause.
        5.  **Memory**, on every control plane: available memory at
            least 1 GiB at its lowest; the API server's memory pressure
            (full) at most 0.1 % in every 5 minutes. The first is the
            node's, and the second is read from the container of
            `kube-apiserver`. The node's own pressure bounds nothing: it
            counts the wait of any container the kubelet slows before
            that container's limit (declarative/physical.md §2), on a
            node short of nothing. The API server has no memory limit,
            and its own threshold lies near the node's whole allocatable
            memory, so it waits where the node is short. etcd's own wait
            is in neither figure: it runs in a control group of Talos'
            that no store reads (nodes.md §1.1), so a shortage of etcd's
            alone shows in its latencies, which are diagnostics, and in
            item 4 once it costs the objective.
        6.  **Scheduling**, across the cluster: no pod left unscheduled
            for 5 minutes over the window, for any cause. A pod short of
            CPU or memory is one such pod, and so is one held by an
            affinity or by a claim on a node that is down. The reading
            is `kube_pod_status_scheduled` from kube-state-metrics, which
            says that a pod is unscheduled and not why, so the cause is
            read off the pod it names.
    -   **A glitch passes, and a sustained or repeated one does
        not.** A bound that passes a spell of errors or of slow answers
        is judged by its spells: each run of its 5-minute windows outside
        it, from the first to the last. A window holds an event for as
        long as the event lies in it, so an event reads as a spell of its
        own length plus 5 minutes, and 10 minutes is a burst of errors or
        of slow answers up to 5 minutes long. A spell longer than its bound
        allows stops the wave, and so do a second spell within 2 hours
        of the first, as a contention riding an hourly job would make,
        and a spell still open where the window ends.
    -   **A breach stops the next wave** and goes to the operator with
        the reading. A reading that moved but stays inside the budget,
        and every diagnostic, is reported beside its baseline and
        decides nothing.
    -   **The bounds' reading is `perf gate`** (`kluster.scripts.perf.gate`),
        run once the soak has ended. It reads every reading over the
        window from the history store, judges items 1, 2, 5 and 6 and
        item 4's quorum and API server answering, each memory bound on every
        control plane and the route, workload, control-plane and
        scheduling bounds across the cluster, and prints each, and each
        diagnostic, beside the previous soak's value. A bound with no
        value on a control plane over part of the window, or a bound
        across the cluster with none at all, fails as a breach does, but
        for a gap of at most 2 minutes between two values inside the
        bound, which the gate reads across: the window of the value
        after it holds what the scrape took inside the gap. The
        readings come from the series the monitoring component keeps
        (Aetf/kluster-ops#790), from the series kube-state-metrics
        publishes for scheduling and for item 2's restarts, kills for
        memory and replicas, and from Envoy's: each route's responses
        by code and the time of its answers for item 1, and the
        ExternalAuth check's errors and the time of its answers for
        item 2. Item 4's quorum is read from each member's
        `etcd_server_has_leader`, and its API server from the `up` of
        the API servers' scrape. Every bound it judges is one of
        `kluster.lib.monitoring.readings`. Item 3 and item 4's
        deploy runs are read beside it: the backups from their alerts
        and their databases, and the deploy runs from the record the
        wave's issue holds, since a run's cause is the operator's
        judgment and no store holds it.
        How each
        is read, and what the wave's issue records for it — the first
        land, the window, each excluded peak and planned stop, each
        spell of the home uplink down, each failed deploy run and the
        run's output — is
        [operations.md](../operations.md) §8.6.
    -   **The moved applications' logs read clean before the next
        head.** An application can answer every reading of its
        verification and every bound above and still fail in its log,
        so the logs are read at the cut's verification and at the end
        of the soak, each time from the wave's first land, since a pod
        starts at its land and what it logged then is the application's
        own. What is read is every container of each pod the wave
        moved, its `initContainers` and a container's previous runs
        included, from the log store, which keeps each line for 31 days
        whatever became of its pod or its run, with the kubelet read
        beside it for what the store does not hold and as a check of
        the store's counts where it still holds a container; and, where
        a moved application is a peer of devices the operator runs, as
        syncthing is, the log each device keeps of it. A container read
        from the kubelet, or a device's log, that reaches back less
        than the span is read again at intervals no longer than its
        reach, so that the whole span is read. Every
        line at warning level or above, and every line that reports a
        failure at any level, is explained on the wave's issue, with the
        reason it needs no fix, or fixed: its fix merged and live, and a
        read after it showing the line gone. A line whose fix is filed
        and not yet live is neither. A line left neither stops the next
        wave as a breach does, and a stretch of the span that no read
        reached, a failed read's included, stops it as a bound with no
        value does. The next head waits until no such line is left and
        every stretch a read can still reach is read, as it waits for
        `perf gate`. A stretch no read can reach any longer, one the
        store does not hold whose pod is deleted or replaced or whose
        lines the kubelet rotated out, or a peer's log emptied, goes to
        the operator with what the wave's issue records of it, as a
        breach does. A moved pod read from the kubelet is read before
        anything planned deletes or replaces it, a deploy, a restart by
        hand or a drain of its node, since the kubelet's files of it go
        with it. How the logs are
        read, and what the wave's issue records of them, is
        [operations.md](../operations.md) §8.7.
7.  **Every workload is sized from evidence**, stated at its
    declaration ([declarative/workloads.md](../declarative/workloads.md)
    §1). Only a reading on this cluster holds a limit: once a container
    has run here, its declaration states its measured peaks, the limits
    they were read under and the node classes they were read on
    ([nodes.md](nodes.md) §4.4); a reading holds a limit it was read
    under and did not run into, and every other limit carries the
    declaration's reason it stands. Until
    then, it states an estimate, said to be one. A container the legacy
    cluster also runs, platform or application, cites the legacy
    declaration's requests and limits and its peaks over 30 days in the
    legacy cluster's Prometheus as a reference, each CPU peak naming its
    node, homelab or VPS: they show the shape of the need, such as CPU
    in bursts or memory spiking per request, and their numbers are not
    carried over, since the two clusters differ in node CPU architecture
    and in the workloads themselves. At the end of each wave's soak,
    each estimate and each legacy reference among the wave's workloads
    is replaced by what the soak measured, and each limit no reading was
    taken under, the platform's among them, is read under the soak and
    its reason dropped where that reading holds it, in a pull request of
    the wave's own, before the next wave's head.

## 1. Phase 0 — foundations (before any app moves)

These run once, from the gateway window to a verified, empty cluster.
What of them a rebuild of the cluster runs again is
[operations.md](../operations.md) §3.5, and the sittings that seal the
platform's values are [credentials.md](../credentials.md) §4.1, stages
11 and 12.

1.  Manual preconditions: OCI tenancy on PAYG (home region choice is
    permanent), the homelab host-prep aconfmgr change-set (bridge,
    subvolume (the pool on it is `physical`'s), libvirt SSH identity,
    NFS exports — physical/homelab-host.md §4). The state backend is a
    precondition and not a manual one: the `state-backend` stack applied
    (physical/state-backend.md), and then each stack the backend holds
    made in it by the operator, before any credential is minted into one
    (credentials.md §4.1 stage 6). The Talos image is not among them:
    the stack builds it through the Image Factory and imports it itself
    (declarative/physical.md §1). ZeroTier Central config is
    Pulumi-managed (architecture.md §5.3).
    **The overlay's home-LAN routes were net-new at the ceremony**: the
    UDM container deploys via an operator-local run over the LAN, routes
    are added, and only after the flow-rules verification does CI's
    per-run overlay join become load-bearing (physical/gateway.md §2.5).
2.  `physical` up: 3× A1 (A1 capacity confirmed at creation), worker VM
    (its system disk created at the size `HOMELAB_DISK_GIB` declares,
    physical/homelab-host.md §1), NLB, the UDM's BGP configuration and container services, B2. The gateway's share of this is
    **three applies, not one, and operator-local by construction** — CI
    reaches the site over ZeroTier and the gateway is not on ZeroTier
    yet. Set `gatewayBootstrapHost` to a LAN address for the UDM and
    apply, which lands the container services and with them the ZeroTier container; commit
    the gateway's roster entry, carrying the node id that container
    mints, and apply again, which authorizes the member at the address
    the routes already name as their next hop — they ride the overlay
    network resource, which a run of its own makes ahead of those
    applies; unset the knob and apply once more, which dials over the
    overlay and is thereby the verification. Step by step, and why each
    step is one: physical/gateway.md §2.5. The device ran the layout
    gw-config built until the first of those applies, which opened
    with a cutover window that moved the live container state under the
    declared paths — procedure, verification and rollback:
    physical/gateway-cutover.md. **The controller-side verifications
    come before that window, not after `k8s-base`**: the zone-policy
    round trip (declarative/physical.md §6) is first exercised by the
    window's own apply, so it runs as a probe on scratch objects on some
    day before it, beside the probe of the device's image pull
    (physical/gateway-cutover.md §3). The same probe writes a scratch
    port forward, whose real counterparts are written after the
    window rather than in it (physical/gateway.md §4.2). `dns` up:
    zones + base records imported wholesale (records still pointing at
    `archvps.hosts`; the import census also drops dead weight —
    `abacus.hosts`, its overlay entry, jupyter/mc records).
3.  `k8s-base` up; backup-freshness alerts live. (Talos-level checks
    that need no CNI — etcd fsync, A1 capacity, talosctl→homelab via
    the NLB's management address — may run before this step; everything
    Cilium-shaped cannot.)
4.  **Verification gate** — the consolidated checklist
    (physical.md §6) less the controller-side items item 2 ran before
    the window, run **after `k8s-base`** because most items
    exercise Cilium: LB-IPAM pool with the on-the-wire node IPs; NLB
    dual-stack + source preservation; reserved-IP NAT; MTU over
    KubeSpan; the security
    verifications (pod→IMDS denied, bogus-BGP rejected) — alongside
    the Talos-level checks item 3 names. etcd's fsync figures are read
    among them as a diagnostic, and the gate waits on their being read,
    not on what they say (declarative/physical.md §6). **No app
    migrates until this gate passes** — every other item is cheaper to
    fix on an empty cluster. ExternalAuth
    failing closed and the auth canary need what the first wave
    brings, and move to it (declarative/physical.md §6).
5.  **Handing over to the first wave** (credentials.md §4.1 stage
    12), after `physical` has applied `conventions.backup.BACKED_NAMESPACES`, which
    lists every namespace the waves back up, so every writer key
    exists:
    -   **The legacy sealing keys are carried by hand**, from the
        legacy cluster's controller to the new one's, by a pipe between
        the two clusters' API servers that writes them to no file, and
        the controller is restarted to read them.

        **Rule: a legacy key is carried where its certificate starts
        before generation 1 of `sealing/key` does, and no other is.** A
        controller seals to, and serves, the certificate that starts
        latest among its active keys, and the legacy controller draws a
        key every 30 days, so its newest can start after the cluster's
        own. Carried, that key would become the one the cluster serves.
        The carry reads generation 1's start off the cluster and holds
        each legacy key to it, so no date and no count is kept here:

            kub() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" "$@"; }
            legacy() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" --context <legacy> "$@"; }
            label=sealedsecrets.bitnami.com/sealed-secrets-key
            starts() { base64 -d | openssl x509 -noout -startdate -dateopt iso_8601 | sed -n 's/^notBefore=//p'; }
            first=$(kub -n kube-system get secret sealing-key-generation-1 -o jsonpath='{.data.tls\.crt}' | starts); echo "generation 1 starts $first"
            legacy -n kube-system get secret -l "$label=active" -o json \
              | mise x -- jq -c '.items[] | {apiVersion: "v1", kind: "Secret", type, metadata: {name: .metadata.name, namespace: .metadata.namespace, labels: .metadata.labels}, data}' \
              | while IFS= read -r key; do
                    start=$(printf '%s' "$key" | mise x -- jq -r '.data["tls.crt"]' | starts)
                    if [ -n "$start" ] && [[ "$start" < "$first" ]]; then printf '%s\n' "$key"; did=carried; else did=left; fi
                    printf '%s %s %s\n' "$did" "$start" "$(printf '%s' "$key" | mise x -- jq -r .metadata.name)" >&2
                done \
              | kub apply --server-side -f -
            if [ -n "$(kub -n kube-system get deploy sealed-secrets-controller --ignore-not-found -o name)" ]; then
                kub -n kube-system rollout restart deploy/sealed-secrets-controller
                kub -n kube-system rollout status deploy/sealed-secrets-controller --timeout=15m
            fi

        Each legacy key has its line, `carried` or `left`, with its
        start and its name, and nothing else of it is printed. Where
        generation 1 cannot be read, every key is left. Carrying a key
        the cluster already holds changes nothing. A cluster whose
        controller is not installed yet has none to restart: it reads
        the keys as it starts.

        **The certificate the controller serves is then confirmed to be
        the committed one**, which every value `credentials` seals is
        sealed to. The two fingerprints are one:

            mise x -- kubeseal --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" --controller-namespace kube-system --controller-name sealed-secrets-controller --fetch-cert | openssl x509 -noout -fingerprint -sha256
            openssl x509 -noout -fingerprint -sha256 -in src/kluster/conventions/sealing-certificate.pem

        Where they differ, `credentials derived sealing-key restore`
        ([credentials.md](../credentials.md) §4) retires whichever
        carried key starts later than the newest generation, restarts
        the controller and confirms the certificate itself, with nothing
        already opened lost.

        **A value sealed on the legacy cluster under a key that is left
        is not ported as it stands.** Its ciphertext is made afresh to
        the committed certificate, from the Secret the legacy controller
        opened, by a pipe that writes the value to no file, and takes
        the legacy one's place in the stack file
        ([declarative/workloads.md](../declarative/workloads.md) §5):

            legacy -n <namespace> get secret <name> -o json \
              | mise x -- jq '{apiVersion, kind, type, metadata: (.metadata | {name, namespace}), data}' \
              | mise x -- kubeseal --cert src/kluster/conventions/sealing-certificate.pem --scope namespace-wide \
              | mise x -- jq .spec.encryptedData

        A rebuild of the cluster before the decommission takes the
        carried keys with etcd. The rebuild drill carries them again, by
        the rule above, before the controller is installed, where its
        `--legacy-context` names the legacy cluster. Without it the
        drill reads no legacy cluster and carries none, and every ported
        ciphertext stays closed on the rebuilt cluster
        ([operations.md](../operations.md) §3.5, step 8). The legacy
        keys have no channel of their own: their last use is the
        decommission's re-sealing, which deletes them (§4).
        confirmed: `credentials` reads each namespace's key from
        `physical`'s state under that stack's passphrase and seals it
        namespace-wide into the `sealedSecrets` of the stack that
        declares what reads it, one ciphertext serving every consumer in
        its namespace: `apps` for an application's namespace, and
        `k8s-base` for the monitoring stack's, whose stores' backups and
        restores read it (`conventions.sealed.WRITER_KEY_STACKS`). It is
        one operator step for every namespace at once.

## 2. Waves

Ordered by dependency and risk; cloud first (no NVMe contention, and
the VPS empties progressively). Each wave soaks before the next step
spends its way back (rfc-008 §5.9).

-   **Wave A1 — exim and authelia.** **exim moves at the head of Wave
    A**: authelia sends its notifications through it, as immich and
    Grafana do later. It is held to amd64 nodes, the architecture its
    legacy image is built for (workloads.md §1); its DKIM key is in the `apps`
    stack's config before the wave, by
    `credentials derived dkim-exim record`, and once `apps` is up,
    sources-of-truth.md §X, run against the new cluster's `dkim-exim`
    Secret, gives the digest the legacy relay's key did. The legacy
    relay keeps relaying for its legacy senders until Wave C's head
    (§0 rule 1). **authelia** (SSO gates everything else) moves with it,
    its users and second factors on a backed claim, and the legacy
    authentication service serves beside it until the cut, so no
    sign-in waits on the move (§0 rule 1). It moves in three merges: a
    land that wires it with a receiver in the server's place, which the
    legacy claim is streamed into while the legacy server is stopped for
    the copy alone; a second merge that starts the server on what was
    streamed, verified while the legacy service serves; and the cut,
    which deletes the receiver and at which every session signs in once
    (rfc-008 §5.2). The operator freezes users, passwords and second
    factors from the copy until the wave's soak ends, since neither
    service carries a change made at the other. From the wave's head the
    legacy cluster's DNS forwards to public resolvers rather than the
    home's, so the legacy front on the VPS reaches the new portal
    through Cloudflare once the cut rewrites the name at home (rfc-008
    §3.5). The authentication canary ships with it, in a namespace of
    its own.
-   **Wave A2 — blog, splitpro, matrix, syncthing, stdiscosrv.** This
    wave reaches the home site as well as the cloud nodes. **blog/static
    sites** (the blog repository's workflow publishes the built branch,
    which the static server pulls with git-sync, workloads.md §4; the
    blog landed and was cut after the rest of the wave's cut, and the
    legacy server served its site and matrix's delegation until then;
    its `rsync` deploy and the deploy key it signed in to the VPS with
    retired with the wave) → splitpro
    (small CNPG, its database by recovery from the legacy store, §3 —
    **prerequisite: the multi-arch pgcron image from the ported
    images.yml**, ci.md §4) → matrix (continuwuity, its claim streamed,
    §3, in three merges: a land that wires it with a receiver in the
    server's place, which the legacy claim is streamed into, a second
    merge that starts the server on what was streamed, and the cut,
    which deletes the receiver, rfc-008 §5.3; its `.well-known`
    delegation rides the blog instance, workloads.md §4) →
    **syncthing, with the WebDAV server beside it, at the home site**,
    which alone reaches the NAS: no
    cloud replica moves, since its one role was an always-reachable
    port for roaming devices, and the balancer's peer port now reaches
    the NAS instance, which keeps its own device identity; so the NAS
    instance and the WebDAV server move here rather than in Wave C →
    **stdiscosrv** on `syncapi`, at a raw port on
    8443, which a redirect on 443 sends each device to, so no device's
    discovery address changes
    ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
-   **hath, after Wave A2 has soaked** (operator ruling, rfc-008 §11.1),
    ahead of Wave B: it is cloud-side and depends on nothing Waves B to
    D move, and the address it needs is exercised by nothing but hath,
    so no wave before it would prove it. hath is the highest-stakes
    workload: global-archive data, an address the network knows the
    client by, and its objective, time online with no outage longer than
    about an hour (declarative/workloads.md §1). It leaves by the
    reserved address on its node's primary private address
    (architecture.md §3.2, rfc-008 §5.4), which a `physical` change of
    its own moves there at hath's head, in place of the secondary
    private address. It moves in three merges: a stage that wires the
    client not started and copies the 50 GiB cache warm while the legacy
    client still serves; a land that stops the legacy client, copies the
    final delta and the client state, and starts the new client, whose
    start is where the network meets the new address, read from the
    client's own calls; and a cut that deletes the migration's layer of
    the component and does nothing at the network. The stop is the
    client's Deployment alone: the egress gateway on the VPS carries the
    client's shutdown notification, and stays, with the Services and the
    claim, until legacy hath is removed after the soak. At any step, the
    way back restarts the legacy client once the new client, if it came
    online, has its shutdown notification acknowledged, since a client
    not shut down properly holds its ID at its address for up to 24
    hours. After the land, the new client is stopped by hand first, and
    nothing merges here before the land's revert; after the cut, whose
    revert would copy the stale NAS cache over the live one, the way
    back also takes hath out of `apps` (rfc-008 §5.4). The VPS holds no
    ingress after Wave C's cut, and is cancelled once that wave's
    retirement has removed its legacy applications and no zone holds a
    record of its address (§4).
-   **Wave B — homelab VM, light**, and no window. A failed
    deploy's alert does not ride `haos`: `deploy.yml` ends in the
    `alert` job, which writes an issue. The applications: golinks, emailproxy and spoolman, the three
    with a store, which kluster-code stops and whose stores are filled
    once each has landed, spoolman's database and its backups off the
    shared JuiceFS volume (§3); **`haos` on a
    device relay in the cluster**, a pod on the worker that backs the
    row on both Gateways, with its home side on `media`, the side that
    serves every home VLAN, the IoT one included, from the worker; the
    **UPS card's and thread-dashboard's names**, device rows at
    `lan-gw` on relays of the same kind, whose rows leave
    `LEGACY_VHOSTS` at this wave's cut, so the gateway's proxy answers
    the gateway's own names alone once that census is empty; the doors
    static sites (NAS-sourced, workloads.md §4 — their content moves
    from the VPS hostPath onto a NAS share once); and **monitoring's
    name** (the monitoring component already runs, installed by
    `k8s-base` from M2 with stores of its own, and the legacy series of
    what moves to the control planes reach its history store at Wave
    C's head, §2.1;
    what the wave moves is the dashboard's `mon` name from the legacy
    block to that component, published by `k8s-base` — rfc-007 §7.4).
    The land and the cut are two merges each (rfc-008 §5.5): what no
    stop holds back, the relays, the doors and `mon`, lands ahead of the
    stop, and the three stopped applications behind it; the public names
    move first, and the rows of `LEGACY_VHOSTS` after them, behind
    `physical`'s gate. **The legacy monitoring keeps running until Wave
    C's head**: it alerts on
    the legacy applications that have not moved, immich and jellyfin,
    and on the legacy node they run on. So Wave B's retirement removes
    `haos`'s legacy front and keeps its Service and Endpoints, through
    which the legacy monitoring's alertmanager posts to Home Assistant;
    and with it go the legacy forward-auth checks' target and the
    portal's endpoints for it (§0 rule 1).
-   **Wave C — homelab heavy, around the GPU window**: Wave B's
    legacy applications and the legacy JuiceFS stack, whose last
    consumer was spoolman, are removed with their claims at the end of
    Wave B's soak, pieces of that wave's retirement (§0 rule 3). The
    wave runs in this order:
    1.  **The legacy GPU consumers leave the A380.** A kluster-code
        change moves the legacy device plugin from the A380, the one card
        it serves, to the UHD 770 iGPU (`8086:4680`), which stays with
        the host, and legacy immich and jellyfin are restarted onto
        it. They serve there, at a lower rate, until the stop, and a
        rollback of §0 rule 1 starts them there at any point of the
        wave, without touching the worker.
    2.  **The GPU window**, one drained apply, takes the A380 to the worker
        (operations.md §3.2 has the window, physical/homelab-host.md §3
        the card). It replaces the worker's domain and none of its disks,
        and the legacy applications serve through it.

        Once the window's own readings pass, a merge declares the GPU
        canary in `apps`, whose run is the first work the card does in
        the worker (operations.md §11). Before the worker offers the
        card, each run would wait until its deadline, and its alerts
        would fire. The canary's two images, which `versions/apps.yaml` pins as
        `versions:image-immich-server` and
        `versions:image-immich-machine-learning`, are pulled to the
        worker ahead of that merge, each with
        `mise x -- talosctl --talosconfig ~/.talos/kluster -n <worker> image pull <image>`,
        so the first run reads the card alone: one that pulled them
        itself could be cut off at its deadline with nothing wrong with
        the card.
    3.  **The import** copies the legacy series of what moves to the
        control planes into the history store (§2.1).
    4.  **The stop** waits for a run of the GPU canary that passed on the
        worker's card, so a card that cannot do the work there is found
        while legacy immich and jellyfin still serve.
        `mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n gpu-canary get cronjob gpu-canary -o jsonpath='{.status.lastSuccessfulTime}'`
        prints when the last run that passed ended, which on a card that
        works is within the last quarter of an hour, and nothing where
        none has passed. A run that fails is answered by operations.md
        §11.1, and the legacy applications serve on meanwhile.

        The stop takes legacy immich, jellyfin, shoko, the legacy
        monitoring and the legacy mail relay, whose last senders those
        are. The legacy monitoring is also what alerts on the homelab
        host, so this cluster's own alerts on that host come first.
        immich's legacy database keeps running, for a last base backup
        once its server has stopped and as what a rollback starts the
        server on.
    5.  **The land** is two merges: immich, by recovery from the legacy
        store (§3), with its NAS volumes re-pointed in place and its
        model cache re-derived; then jellyfin and shoko, on the same NAS
        data, their configuration streamed into the new claims (§3).
        immich and jellyfin take the A380 from their first start.
        **Verify the TVs' path — IoT → media-VIP allow — before `tube`
        re-points**, physical/gateway.md §4.2. Jellyfin's discovery
        stays, through the heard relay on the host (nodes.md §4.1).
    6.  **The cut** is two merges: the public names `photos` and `tube`,
        the VPS's last legacy ingress names, and then the `tube` row of
        `LEGACY_VHOSTS`, behind `physical`'s gate.

    The soak holds a restart of the host, on a day the operator picks
    and recorded as a planned stop (§0 rule 6): the GPU window binds the
    card on a running host, and only a boot shows that the host binds it
    ahead of its own driver.

    **The soak reads that the GPU does the work** (operations.md §11.2),
    because immich serves on without it and fails nothing. It is read at
    the cut's verification and at the soak's end, each time from the
    wave's first land: videos immich transcoded and none it made again
    in software, every model's graph prepared for the GPU, and a
    transcode of jellyfin's that encoded on the GPU and ended cleanly. A
    transcode made in software, or a graph prepared for the CPU, is
    explained or fixed as a line of §0 rule 6's logs is.
-   **Wave D — host-native onboarding**: qbittorrent-nox and seedwatch,
    units of the homelab host, move together, once Wave C has passed its
    gate and is retired (§0 rules 3, 6 and 7). rfc-008 §5.7 has the
    design and its reasons, and rfc-008 §10.3 the pull requests. From
    the head's readings to the cut the wave is one sitting, with the
    operator present throughout. The dispatcher
    ([framework/dispatch.md](../framework/dispatch.md) §1.3) takes each
    step, save what the step gives the operator, and records each reading
    on the wave's issue, with the times operations.md §8.6 asks for. The
    steps, in order:
    1.  **Ahead of the sitting**, three pull requests are reviewed and
        wait unmerged: the land, and two that are each built on it, the
        merge that sets seedwatch live and the cut. Nothing in the queue
        holds the order of those two, so each is queued only at its own
        step, and the cut only once step 8 has held. The API key both
        pods read is sealed (credentials.md §4), and the change that
        holds the host's units stopped is written and not committed.
    2.  **The head's readings**, while the legacy client runs:
        -   the server's release on the host, against its pin in
            `versions/apps.yaml`. A later release on the host moves the pin
            first, after the readings its rule in `renovate.json5` asks
            for;
        -   the entity IDs of Home Assistant's `qBittorrent` entry;
        -   what holds the peer port at the gateway, which a device on
            the server LAN can map by asking (physical/gateway.md §4.2
            rule 8): the console's port-forward list, and the UPnP lease
            table, `/run/upnp.leases` on the device. The table is printed
            whole, here and in step 4: one that does not show the
            homelab member's own mapping (the same rule 8) is no reading;
        -   last, with the stop directly after, the torrent set, each
            torrent's hash, category, tags, save path, download path,
            content path, state, progress, ratio, seeding time and upload,
            with the state and the message of each of its trackers, and
            the path, the size and the progress of each of its files; and
            seedwatch's report, whole. The legacy seedwatch reaps on its
            passes until it is stopped. The server's API gives the whole
            set in one request,
            `torrents/info?includeTrackers=true&includeFiles=true`. Its
            answer holds passkeys, in the trackers' addresses and beside
            them, so it is reduced to these fields, and each address to its
            host, before anything is saved. From the root of the checkout,
            with `W` the wave's directory outside it:

                curl --noproxy '*' -fsS 'http://127.0.0.1:9876/api/v2/torrents/info?includeTrackers=true&includeFiles=true' | mise x -- jq '[.[]
                  | {hash, category, tags, save_path, download_path, content_path, state, progress, ratio, seeding_time, uploaded,
                     trackers: [.trackers[] | {host: (.url | sub("^[^:]+://"; "") | sub("[/:].*"; "")), status, msg}],
                     files: [.files[]? | {name, size, progress}]}]' > "$W/head.json"
                mise x -- jq -r '"\(length) torrents", (group_by(.state)[] | "  \(length) \(.[0].state)"),
                  "finished, with no finished file: \(map(select(.progress == 1 and all(.files[]; .progress < 1)) | .hash))"' "$W/head.json"

            It is whole where the count is the one that the interface
            shows, no state begins with `checking` or is `moving`, and the
            last line ends in `[]`. A torrent that is being checked has
            files that are there and does not give them as finished, so
            none of those would be looked for.
    3.  **The stop** is the operator's, on the homelab host, since it
        takes `sudo`:

            systemctl --user stop seedwatch.service
            sudo systemctl disable --now qbittorrent-nox@aetf.service

        seedwatch goes first, so that nothing asks the server for
        anything while it writes its resume data. The server's unit
        allows the stop 30 minutes, and it is waited out. It has held
        once:

        -   both units are inactive, and the server's `Result` is
            `success`;
        -   nothing listens on 9876, the server's interface, 8490,
            seedwatch's, or 53363, the peer port. The host's whole list
            of listeners is printed, and one that shows no other listener
            is no reading;
        -   the profile's configuration directory,
            `/var/lib/qBittorrent/qBittorrent/config`, holds neither
            `lockfile` nor `ipc-socket`, which a clean exit removes. A
            listing that does not show `qBittorrent.conf` is no reading.

        Where any of these is not so, nothing is copied and nothing is
        committed: the server's log is read, the operator enables and
        starts the server and then starts seedwatch, and the stop is made
        again from its first line, after the head's last reading is taken
        again. Once it has held, the change that holds the units stopped
        is committed to aconfmgr and yadm. The units and the profile stay
        until the soak ends, as the way back.

        **The seeded files are then read where they lie**, on the host, by
        the user its unit runs as. `present.py` opens each file that the
        head has as finished, and prints how large it is and when it was
        last written, or the error where it does not open:

            mise x -- jq -a '[.[] | . as $torrent
              | ([.save_path, .download_path] | map(select(. != "" and (. as $dir | $torrent.content_path + "/" | startswith($dir + "/")))) | max_by(length)) as $dir
              | .files[] | select(.progress == 1) | "\($dir)/\(.name)"] | unique' "$W/head.json" > "$W/seeded.json"
            cat > "$W/present.py" <<'EOF'
            import json, os, sys
            for path in json.load(sys.stdin):
                try:
                    with open(path, 'rb') as file:
                        stat = os.fstat(file.fileno())
                    found = [stat.st_size, int(stat.st_mtime)]
                except OSError as error:
                    found = [type(error).__name__]
                print(json.dumps([*found, path]))
            EOF
            python3 "$W/present.py" < "$W/seeded.json" > "$W/present-host.txt"
            mise x -- jq length "$W/seeded.json"; wc -l < "$W/present-host.txt"
            grep -v '^\[[0-9]' "$W/present-host.txt"

        It is whole where the two counts agree and are not 0. The last
        command prints each file that was not there, or not readable,
        before anything moved, and each is accounted for before the fills:
        by a torrent that was reaped or that finished between the head and
        the stop, or by one that the head has in error. Step 6 compares
        with this reading, and not with the sizes the torrents give, since
        a file can be of another size than its torrent says and be seeded.

        The interface, seeding and seedwatch are down from here until the
        fills are done, and Home Assistant's integration until its entry
        is added again (step 7). The names of the retiring zone answer
        with an error from here until the cut deletes them.
    4.  **The peer port is freed.** The operator deletes a hand-kept
        forward in the console, if the head found one, and the lease
        table is read again. A lease left on the port is deleted from the
        host it maps to, with `upnpc -d 53363 TCP` and
        `upnpc -d 53363 UDP`, and the table is read once more. It would
        otherwise last up to seven days, beside the forward the land
        declares (physical/gateway.md §4.2 rules 6 and 8).
    5.  **The land** is one merge, which wires both applications, with
        `bt` published, and sets `kluster-py:qbittorrentOnWorker` in
        `Pulumi.physical.yaml`. The operator approves `physical`'s gate,
        and `physical` creates the forward of 53363 to the worker ahead of
        `apps`. Both claims start empty.

        The same run replaces the portal's pod, since its access rules
        gain `bt`. Until the new one is ready, every gated name answers
        `403` to everyone, the signed-in included, and nobody signs in
        through the portal (operations.md §13.4). It lasts seconds, and
        is over once the portal's new pod is ready and a gated name,
        asked from outside with no session, answers a `302` to the portal
        or a `401`, and no longer `403`.

        The land has held once the deploy run succeeded, the gateway's
        NAT rules list the forward of 53363 to the worker, for TCP and for
        UDP, both pods run on the worker, and seedwatch's report,
        `/api/report` at its name, shows `dry_run` true, no error, and a
        report with no torrents, which it reads from the server. An answer
        whose report is still empty (`null`) is no reading. An error means
        that the pass could not read the server. seedwatch's log says why,
        a refused request or a server it did not reach, and once that is
        mended a rescan, the button on its page, reads again. The peer
        port's Service, `qbittorrent-peer-internet`, holds both of the
        worker's addresses in its status, and its annotation
        `lbipam.cilium.io/ips` names the same two, which `worker-gua-sync`
        writes.
    6.  **The fills.** With the deploy workflow idle, and nothing merging
        here until both are back at one, both Deployments go to no
        replicas, seedwatch first. Once their pods are gone, each claim
        is emptied and then filled by §3's stream, through a one-off pod,
        the server's claim through the one below, from its directory on
        the homelab host: the server's whole profile, in which nothing is
        edited by hand (rfc-008 §5.7), from `/var/lib/qBittorrent`; and
        seedwatch's records, from
        `~/.local/share/containers/storage/volumes/seedwatch-data/_data`
        of the user its unit runs as. A fill that fails its reading is
        made again from its start, since the legacy profile is untouched.
        No fill runs across 03:00 UTC, when the nightly copies of both
        claims start.

        **The pod on the server's claim is made from the server's own
        Deployment**, so it mounts the profile and the export at the
        server's paths, by the server's user, on the worker. The claim is
        emptied through it, so it can write the claim alone: every other
        mount is read-only. It has none of the server's labels, so no
        Service sends it anything. With `kub` as in operations.md §3.1:

            kub -n qbittorrent get deployment qbittorrent -o json | mise x -- jq '{
              apiVersion: "v1", kind: "Pod",
              metadata: {name: "profile-fill", namespace: "qbittorrent"},
              spec: (.spec.template.spec | del(.initContainers) | .containers[0] |= (
                .command = ["/sbin/tini", "--", "sleep", "infinity"]
                | (.volumeMounts[] | select(.name != "profile")).readOnly = true
                | del(.ports, .startupProbe, .readinessProbe, .livenessProbe)))}' | kub create -f -
            kub -n qbittorrent wait --for=condition=Ready pod/profile-fill --timeout=5m
            kub -n qbittorrent exec profile-fill -- find /var/lib/qBittorrent -mindepth 1 -delete
            tar -c -C /var/lib/qBittorrent . | kub -n qbittorrent exec -i profile-fill -- tar -x -C /var/lib/qBittorrent

        **Nothing starts before every seeded file is found from it**, at
        the path, of the size and of the time step 3 read:

            kub -n qbittorrent exec -i profile-fill -- python3 -c "$(cat "$W/present.py")" < "$W/seeded.json" > "$W/present-pod.txt"
            diff "$W/present-host.txt" "$W/present-pod.txt" && echo "all $(wc -l < "$W/present-pod.txt") as they were"

        A line that differs holds both Deployments at zero, and
        `present.py` run on the host again tells which it is. A file that
        changed there since the stop is put back, and one that the pod may
        not read is given the right it lacks. The reading is then taken
        again, whole. Files that the pod alone does not find are the
        mount's fault. A fault that takes a merge sends the wave back
        (below): a merge that changes the server's Deployment starts it at
        its count (operations.md §3.8), ahead of this reading. One that is
        mended on the host does not, and the reading is taken again. Once
        the reading holds, the pod is deleted:

            kub -n qbittorrent delete pod profile-fill

        The server is then brought back first, and its log is read for a
        torrent it failed to load and for a recheck.
    7.  **Verified before the cut**:
        -   the new server's torrent set against the head's, read once
            the server has settled, since a torrent reads as checking
            while the server starts: the same hashes, categories, tags
            and save paths; no seeding time or upload below the head's,
            nor any ratio of a torrent that was complete at the head; no
            torrent still checking; and none in error or missing its
            files that was not so at the head. A difference that neither
            the legacy server's log nor seedwatch's audit log accounts
            for stops the wave here;
        -   the trackers of each torrent, by the head's request, reduced
            the same way before anything is saved: none in error that
            worked at the head. One in error is read again after its next
            announce, and stops the wave here if it still is. A start
            leaves trackers not contacted for hours. One that was so at
            the head has nothing to be compared with, and is judged by
            its message; one that is so now is read in the soak;
        -   the interface at `bt`, by the operator's sign-in: from home,
            and from outside through the portal;
        -   peers over v4 through the forward, and over v6 through the
            allow toward the cluster zone, which stands ahead of the land
            (physical/gateway.md §4.2 rule 5), at the worker's live
            address, which `worker-gua-sync` gives the peer port's
            Service (declarative/cluster-infra.md §2). Peers that take
            hours to arrive are read in the soak;
        -   Home Assistant's entry, which the operator deletes and adds
            again at `bt`, since the integration has no step that changes
            an entry's address. Its entities are read back under the IDs
            the head read, and one that came back under another ID is
            renamed. A failed sign-in there counts against every client
            of the Gateway (`kluster.components.apps.qbittorrent`), so
            the password is not guessed at;
        -   the logs of both pods (operations.md §8.7).
    8.  **seedwatch is set live** once the operator has compared its first
        report on the filled server with the head's and recorded that
        they agree: the same managed torrents and link counts, and the
        same torrents it would tag and would reap, save those whose grace
        or ratio was reached in between. The merge that turns `dry_run`
        off follows, and it has held once the pod's `/config/config.toml`
        reads `dry_run = false` and seedwatch's next pass has run on it.
        Where the reports differ, the merge does not follow: the wave
        stops here, with seedwatch still on `dry_run`.

        From that merge's deploy on, seedwatch deletes: a torrent it reaps
        loses its files, wherever the server keeps them, unless another
        torrent holds them. A restore of the server's claim takes the
        torrents' tags back to its copy, and operations.md §3.8 says what
        is done before seedwatch acts on them.
    9.  **The cut** is one merge: the `bt` and `seedwatch` rows, the last
        of `LEGACY_VHOSTS`, behind `physical`'s gate, which the operator
        approves. No name those rows answered then resolves at home, and
        `gateway-health --certificates`, run on the device, names the
        primary zone alone. The operator re-enters each bookmark and
        client that held one of those names.

        The gateway's proxy restarts in that run. It also serves the
        controller's console and both resolvers' interfaces at their
        names, and none of these answers until its machine is back. The
        resolvers do not restart with it. A run of `check-gateway` that
        meets the restart, between 08:23 and 08:33 on the homelab host's
        clock, mails a finding on a certificate.
    10. **The soak** (rfc-008 §5.9) also reads a torrent the new server
        completed, with its hard link in the library, the trackers that
        step 7 found not contacted, and the first nightly copy of each
        claim. Its end is §0's: the gate, the logs and the measured sizes
        (rules 6 and 7), and the retirement (rule 3). The retirement
        removes the host's units and the legacy profile, where the
        operator runs what takes `sudo`. It also removes what renders the
        retiring LAN zone, and the gateway's ACME token is then minted
        again (physical/gateway.md §1.5).

    **The way back** is §0 rule 1's. From the land on, both Deployments
    are first taken to no replicas and held there as rfc-008 §5.7 says,
    which also gives what the way back costs. The land's revert takes
    with it, in one pull request, the merge that set seedwatch live,
    since that merge edits a line the land wrote. The operator approves
    `physical`'s gate for each revert that reaches it. The revert of the
    stop is the revert of the change that holds the units stopped, after
    which the operator, on the homelab host, runs these in this order:

        sudo systemctl enable --now qbittorrent-nox@aetf.service
        systemctl --user start seedwatch.service

    The stop disabled the server's unit, so one that is only started is
    gone at the host's next boot. Home Assistant's entry, once it has
    moved, is added again by the operator at the address it had,
    `http://homelab.h.ucw.phd:9876`. A fault of seedwatch's alone takes
    the revert of the merge that set it live, which holds it on `dry_run`
    again.
-   **Wave F — decommission** (§4).

Explicitly **not** migrating: AdGuard alice/bob (stay on the UDM, now
Pulumi-managed), HAOS (a host-level libvirt domain, and one this program
does not declare — declarative/physical.md §3), the NAS role, the legacy
state backend (serves kluster-code until F), **dmarc-check** (stays
a host timer using the host's claude credentials, nodes.md §4.1 —
in-cluster adoption deferred until the cluster is stable, and a
different approach may supersede it), and **thread-dashboard** (stays a
service of the host, operator ruling: its HomeKit names need multicast
on the IoT bridge, which no pod has, and moving it would save 35 MB;
its name is served through a device relay from Wave B, nodes.md §4.1).

**Retired outright, never lands in the new cluster** (decided
2026-08-23): the dormant legacy apps — **mc** (Minecraft; its world/map
PVC holds real data: tidy it and archive to the NAS as fixed assets
*before* the PV is deleted in the census below), **ukulele**, the old
**bt** stack (superseded by the host qbittorrent, which *does*
migrate — Wave D), and the **genshin** daily cronjob. Their config
flags, dead DNS records (the jupyter/mc leftovers, dns.md §2 — the
`game`/`games` names stay, they are doors), and images drop during the
import census; resurrection, if ever wanted, is
git history.

### 2.1 Wave C's head: the legacy series imported

The control planes' readings compare every period with every other
(§0 rule 6), and for what moves onto them the period before the move
is on the legacy Prometheus alone. That store stops at Wave C's head
with the rest of the legacy monitoring, so a step of the head, run
once after the GPU window and before the kluster-code change that stops
it merges, copies those series into the history store
([declarative/cluster-infra.md](../declarative/cluster-infra.md) §1
item 6) with `vmctl`, which `mise.toml` pins.

-   **Which series.** The history store's class, `HISTORY_CLASS` in
    `kluster.components.monitoring.stores`, less its entry for the
    `etcd` job, which describes the new control planes alone. It is
    taken in three selections, each the class's names and every label
    match listed:
    -   the workloads Aetf/kluster-ops#785's design places on the
        control planes, by their legacy namespace: `serving-system`,
        the namespace of traefik and of authelia with its Redis, and
        `hath`, `splitpro`, `matrix` and `nginx`, the blog's legacy
        server;
    -   stdiscosrv: the pods of `syncthing` whose names start with
        `stdiscosrv-`, since the namespace's other pods are the cloud
        syncthing replica, which does not move;
    -   the VPS node, as the legacy node exporter reports it: the
        `node-exporter` job, `node="aetf-arch-vps"`.

    A workload that left the legacy cluster in an earlier wave is
    selected all the same, its series ending where it stopped. Every
    series is written with `cluster="legacy"` beside its own labels and
    the two the legacy Prometheus adds to what it serves over remote
    read, its external labels `prometheus` and `prometheus_replica`;
    `cluster="legacy"` is how a reading over the history selects it.
-   **The time range.** From midnight UTC 100 days before the run: the
    legacy store's retention is 90 days (`retention` in kluster-code's
    monitoring component), and it drops a block only once the whole
    block is older, so it holds up to a week more; a day it holds
    nothing for costs one empty request. The range ends at `END`, the
    moment the run starts, which fixes the range both readings compare.
    `vmctl`
    reads it a day per request, which bounds what one request costs the
    legacy Prometheus. What the legacy store takes after `END`, until
    the stop merges, is not carried.
-   **The source.** The legacy Prometheus, which the chart
    `kube-prometheus-stack` runs in the legacy cluster's `mon`
    namespace, reached through a
    port-forward of `prometheus-operated`, the Service the Prometheus
    operator gives every Prometheus it runs, from the workstation's
    port 19090 to its 9090. `vmctl` reads it through Prometheus's
    remote-read API, `/api/v1/read`.
-   **The target.** The history store's import endpoint,
    `/api/v1/import` of `vmsingle-history` in `monitoring`, reached
    through a port-forward from port 18428. The import writes to the
    store directly rather than through vmagent, so the relabeling that
    holds vmagent's remote write to the class does not apply to it: the
    selections name the class themselves.
-   **The reading that confirms it**, taken on each side over the same
    range: for each selection, the number of series, equal on the two
    sides; and for one name, the VPS node's `node_load1`, the number
    of samples, equal too.

From the root of a checkout, with `<legacy>` the `kubectl` context
that reaches the legacy cluster (sources-of-truth.md, K3), and the
cluster's kubeconfig where `credentials derived sync --only kubeconfig`
writes it on the workstation (credentials.md §4.4):

```sh
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" --context <legacy> -n mon port-forward svc/prometheus-operated 19090:9090 & OLD=$!
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n monitoring port-forward svc/vmsingle-history 18428:http & NEW=$!
curl --noproxy '*' -sS http://127.0.0.1:19090/-/ready; echo; curl --noproxy '*' -sS http://127.0.0.1:18428/health; echo
NAMES=$(mise x uv -- uv run python -c 'from kluster.components.monitoring.stores import HISTORY_CLASS as c; print("|".join(k.names for k in c if k.job == ".*"))')
START=$(date -u -d '100 days ago' +%Y-%m-%dT00:00:00Z); END=$(date -u +%Y-%m-%dT%H:%M:%SZ); FROM=$START
RANGE=$(( $(date -u -d "$END" +%s) - $(date -u -d "$START" +%s) ))s
sel() { s="__name__=~\"$NAMES\""; for p in "$@"; do s="$s,${p%%=*}=~\"${p#*=}\""; done; echo "{$s}"; }
each() { "$@" namespace='serving-system|hath|splitpro|matrix|nginx' && "$@" namespace=syncthing pod='stdiscosrv-.*' && "$@" job=node-exporter node=aetf-arch-vps; }
answer() { mise x -- jq -n -r "(input? // error(\"no answer\")) | if .status == \"success\" then $1 else error(.error // \"no answer\") end"; }
series() { curl --noproxy '*' -sS -G "http://127.0.0.1:$1/api/v1/series" --data-urlencode "match[]=$2" --data-urlencode "start=$START" --data-urlencode "end=$END" | answer '.data | length'; }
src() { n=$(series 19090 "$(sel "$@")") && echo "$n" && [ "$n" -gt 0 ]; }
dst() { series 18428 "$(sel "$@" cluster=legacy)"; }
samples() { curl --noproxy '*' -sS -G "http://127.0.0.1:$1/api/v1/query" --data-urlencode "query=sum(count_over_time(node_load1{job=\"node-exporter\",node=\"aetf-arch-vps\"$2}[$RANGE]))" --data-urlencode "time=$END" | answer '.data.result[0].value[1] // 0'; }
newest() { curl --noproxy '*' -sS -G http://127.0.0.1:18428/api/v1/query --data-urlencode "query=max(tlast_over_time($(sel "$@" cluster=legacy)[$RANGE]))" --data-urlencode "time=$END" | answer '.data.result[0].value[1] // empty'; }
import() {
    f=(--remote-read-filter-label=__name__ "--remote-read-filter-label-value=$NAMES")
    for p in "$@"; do f+=("--remote-read-filter-label=${p%%=*}" "--remote-read-filter-label-value=${p#*=}"); done
    env -u http_proxy -u https_proxy -u all_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
        mise x -- vmctl remote-read -s --disable-progress-bar \
        --remote-read-src-addr=http://127.0.0.1:19090 --remote-read-step-interval=day \
        "--remote-read-filter-time-start=$FROM" "--remote-read-filter-time-end=$END" \
        --vm-addr=http://127.0.0.1:18428 --vm-concurrency=1 --vm-extra-label=cluster=legacy "${f[@]}"
}
each src && samples 19090 '' &&
    each import &&
    curl --noproxy '*' -sS --fail http://127.0.0.1:18428/internal/force_flush &&
    each dst && samples 18428 ',cluster="legacy"'
kill $OLD $NEW
```

-   **The probes** on the third line are taken once each port-forward
    has printed its `Forwarding from` line, and answer
    `Prometheus Server is Ready.` and `OK`. A probe that fails is
    recorded with the error line `curl` printed
    ([framework/dispatch.md](../framework/dispatch.md) §4), and so is
    the `vmctl` run, which the proxy variables are removed for.
-   **Every reading fails on anything but an answer**: `series`,
    `samples` and `newest` print the store's error text, or
    `no answer` where the port-forward gave `curl` nothing, and return
    non-zero, so an error is never read as a count of zero. Each step
    of the last four lines runs only once the one before it succeeded.
-   **`each src` reads the legacy store first**: one count per
    selection, then the samples of the VPS node's `node_load1`. A
    selection that counts no series stops the step there, since its
    label matches are not the legacy store's labels, and an import
    through it would write nothing and pass its own reading.
-   **`each import` runs one `vmctl` per selection** and stops at the
    first that exits non-zero. Each prints its importer's statistics,
    the samples it wrote and the retries it took among them. Each
    writes through one import worker (`--vm-concurrency=1`): a worker
    sends a batch only once it is full, and a `vmctl` that fails drops
    the batch each worker holds, so with one writer what the store
    holds is a prefix of the day-ordered stream, and the day of its
    newest sample is the only one that can be partial.
-   **The forced flush** makes what the store was just written
    searchable: VictoriaMetrics holds new samples in memory for up to a
    few seconds before a query sees them, and `/internal/force_flush` is
    the endpoint its documentation gives for querying them at once.
-   **`each dst` and the second `samples`** are the reading: each line
    equal to the one `each src` and the first `samples` printed.

**A selection is not imported twice over the same days.** The history
store keeps each sample it is written for its two years, a second copy
of one already held included (VictoriaMetrics' documentation, "Data
updates"), and its backup refuses a store that holds fewer rows of
them than the last backup recorded (declarative/cluster-infra.md §1
item 6), so samples written twice are not deleted once the next hourly backup has
counted them. A
selection that stopped partway is run again from the first day of its
newest sample in the history, or from `START` where the history holds
no sample of it, and each selection after it from `START`. The newest
sample is read after a forced flush, like the reading, since what the
stopped run wrote last is otherwise not yet searchable:

```sh
curl --noproxy '*' -sS --fail http://127.0.0.1:18428/internal/force_flush &&
    t=$(newest <the selection's matches>) &&
    FROM=$(if [ -n "$t" ]; then date -u -d "@$t" +%Y-%m-%dT00:00:00Z; else echo "$START"; fi) &&
    import <the selection's matches>
FROM=$START
```

That day's samples written before the stop are then held twice, and
where the selection was the VPS node's, the second `samples` reads
more than the first by those.

The history's earliest sample, which the rebuild's baseline reads
(operations.md §3.5), is the legacy range's first from this step on,
until the store deletes it at two years of age. The range is at most 97
days old at the import, so the store takes all of it.

## 3. Data movement, by storage kind

| Kind | Technique |
| --- | --- |
| CNPG databases | recovery through the barman plugin from the legacy cluster's archive, once, at the land. None is left to move: each database starts from its own archive in the databases' bucket (storage.md §5), which its drill recovers every month (operations.md §4) |
| Legacy local-path PVCs | the files reach a pod that mounts the target claim in one of two ways. They are streamed with `tar` through the new cluster's API server (`kubectl exec -i … tar -x`), since a Talos node runs no SSH server, read in the legacy claim's directory on the homelab host or by a one-off pod of the legacy cluster on the claim's node that mounts the claim read-only. Or they are staged on the NAS export on the host and copied inside the application's own pod, which mounts the export beside the claim (syncthing's index, Wave A2). For a stream, the pod on the target claim is a receiver of the component's own where the server would start a store of its own on an empty claim (matrix, Wave A2), and otherwise a one-off pod of the application's user, with the new Deployment at zero for the fill and nothing merging until it is back at one (Wave B's three stores, rfc-008 §5.5). Each copy is read as equal by the digest of its files' digests on both sides (VolSync takes over *after* landing) |
| NAS-backed data | **no movement** — PVs re-point at the same datasets; the NAS backup regime is untouched |
| Legacy shared-JuiceFS data | **the cloud syncthing replica goes**, uncopied: the NAS instance holds the full set and serves roaming devices through the balancer. **Two copies are made**, the WebDAV server's own files (Wave A2) and spoolman's database with its backups (Wave B), each read by a one-off pod of the legacy cluster held to the VPS, which mounts the claim read-only, and streamed with `tar` into a pod on the target claim. The reader runs on the VPS because the volume's metadata store is there: from the homelab host every metadata call crosses to it, and the copy crawls |
| hath cache | copied warm ahead of its land, then the final delta + client state at the land (preserved, not backed — workloads.md §2) |
| Monitoring TSDB | not migrated whole: the legacy monitoring runs until the stop at Wave C's head, ahead of which the series of what moves to the control planes are imported into the history store with `vmctl` (§2.1), and its claim is then kept cold until its retention would have aged out |

**Retained-PV census** (storage.md §3.3): while touching each legacy
app, its retained-PV directories are identified and either mapped to
the migration or deleted — the one-time cleanup of the `Retain`-era
orphans.

## 4. Wave F — decommission checklist

When Wave D's cut has soaked, every application serves from the new
cluster. The decommission opens with a design of its own; what the
waves leave it:

1.  Legacy VPS: no application is served from it after Wave C's cut,
    and hath has left its egress since its own move. It is cancelled,
    which ends the $30/mo baseline, once each of these conditions holds:

    -   Wave C's retirement has removed the legacy applications (§0
        rule 3), since immich's legacy database, that wave's way back,
        runs on it.
    -   **No zone holds a record of its address.** The provider hands a
        released address to another customer, who then answers for every
        name that still points there, and can have a certificate issued
        for one published direct. The records that name it after Wave
        C's cut are the parked zones' web origin and its anchor,
        `archvps.hosts` (dns.md §6), and the merge that deletes the last
        of them from the `dns` stack is applied first.

    **The cancellation's first step reads the zones themselves**, before
    the provider is told, since the declaration says nothing of a record
    made by hand. From the primary checkout, which holds
    `.credentials/`:

    ```sh
    T="$(mise x uv -- uv run ci-stack dns config get cloudflareApiToken)"
    cf() { printf 'Authorization: Bearer %s\n' "$T" | curl -fsS -H @- "https://api.cloudflare.com/client/v4/$1"; }
    for z in $(mise x uv -- uv run python -c 'from kluster.conventions import ALL_ZONES; print(*ALL_ZONES)'); do
      id="$(cf "zones?name=$z" | mise x -- jq -er '.result[0].id')" &&
        cf "zones/$id/dns_records?per_page=50000" | mise x -- jq -er --arg z "$z" '
          if (.result | length) != .result_info.total_count then error("a partial listing") else .result end
          | length as $all
          | map(select([.content, .data] | tostring | ascii_downcase | test("45[.]77[.]144[.]92|archvps[.]hosts")))
          | (.[] | "\(.name) \(.type) \(.content)"), "\($z): \(length) of \($all) records name the VPS"' ||
        echo "$z: not read"
    done
    ```

    It sends GET requests alone, and the token reaches `curl` on its
    standard input. The VPS is cancelled when every zone of `ALL_ZONES`
    has its line and each line counts 0. A line that counts more follows
    the records it counts, and a zone that is `not read`, or has no
    line, is read again. The address and the anchor are spelled in the
    command because `legacy.py`, which declares them, is empty by then.
    Two things are out of its reach. The machine's IPv6 address is
    written in no file here: where the provider's page for the machine
    lists one, it joins the pattern, as Cloudflare writes it, before the
    reading counts. The token cannot list a zone held outside
    `ALL_ZONES`, so such a zone is read in Cloudflare's console. Taken
    before the last deletion as well, the reading names the records
    still to go, which shows that the pattern finds them.

    With those records gone, nothing in `dns` points at the VPS, and the
    legacy-held wrapper of route rows (rfc-008 §3.3) and its relation
    test are deleted together. The `Aetf-Arch-VPS` entry leaves
    `conventions.overlay.ROSTER` no later than the cancellation, which takes its member off the network at the
    next `physical` apply and its `*.zt` record out of `dns`
    (physical/gateway.md §2.1, dns.md §2). DNSControl is not among the
    trackers retired here: it retired at the zones' cutover, the `dns`
    up of §1 item 2 (sources-of-truth.md, row R1).
2.  Homelab host: the legacy cluster stopped and k3s uninstalled after
    Waves C/D, its retained-volume census finished. The CI runners of
    the neighboring project run on the worker (declarative/workloads.md
    §4), and the uninstall takes away the way back to their legacy scale
    set, so it waits until that way is given up (credentials.md §3). The
    worker keeps its size, and what the legacy
    cluster releases stays with the host (nodes.md §4.2); JuiceFS
    redis/mount residue gone with k3s; `lan.ucw.phd` entries emptied (dns.md §4).
3.  Trackers: what each wave's retirement leaves (rule 3) — the
    legacy state backend's Postgres stops last, once kluster-code needs
    no further `pulumi` operations. The legacy
    Google Cloud Storage buckets and their ported credentials, read by
    nothing since the cuts, go too.
4.  **Sealing-key rotation**: with every app migrated, all
    SealedSecrets are re-sealed against a freshly generated key and
    the carried legacy key (rule 0.5) is deleted from the cluster.
    The legacy key exists in years of backups; leaving it valid would
    let any old backup copy decrypt future secrets
    (cluster/security-audit.md). The rebuild drill's carry of the legacy
    keys, with its `--legacy-context`, is removed with it
    ([operations.md](../operations.md) §3.5, step 8), since every value
    then opens under the escrowed key.
5.  Success criteria: every app serving from the new cluster with green
    backup-freshness alerts; orphan audit reports zero; legacy spend
    $0; the legacy sealing key retired; the only homelab standing
    services are the ones nodes.md §4.1 lists as staying.
