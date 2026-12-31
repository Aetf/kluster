# RFC 008: The Workload Migration

*   **Status:** Accepted, 2026-11-11. The operator ruled on an outline of
    this design on 2026-11-05: hath moves directly after Wave A2 has
    soaked (§11.1), and the unit of migration, the mechanisms ahead of
    the shapes and the shapes ahead of the builds, the wave order and
    every decision the outline listed as settled stand. The operator
    accepted the design after review rounds whose answers are written
    into the text, as the rulings of §11.4.
*   **Created:** 2026-11-05
*   **Updated:** 2026-11-11. §10.1 gains slice 48, which pins the images
    built in `docker/` that a legacy component runs. Slice 2's sentence
    about them, §5's pointer and the After lines of slices 13, 18, 21
    and 23 follow it, and slice 23 merges seedwatch's image ahead of its
    pin. §10.2 also says which containers take a numeric `runAsUser`,
    and §3.1 and §10's opening agree with its table.
*   **Updated:** 2026-11-12. Slice 3 built Home Assistant's allow
    differently in three places, and physical/gateway.md §4.2 states
    what was built. §4.1's source "is a group pair of one address each,
    since `Policy.source` names groups": the controller refuses a
    one-address group member, so the source is a literal address in each
    family, and `Policy.source` takes one. §4.1's "a stable ULA": the
    address is a stable-privacy one, which a reinstall of Home Assistant
    moves under the same prefix; whether to pin it is
    Aetf/kluster-ops#722. §9's row for gateway.md, "a single host as a
    literal" narrowed to destinations: a single host is a literal on
    either side.
*   **Updated:** 2026-11-13. §4.1's ULA is pinned by Home Assistant's
    MAC (Aetf/kluster-ops#722): its interface runs `addr-gen-mode
    eui64`, and `conventions.site.HOME_ASSISTANT` derives the address
    from the MAC and the IoT VLAN's /64, so the stable-privacy address
    of the line above is gone. physical/gateway.md §4.2 states the host
    setting and the sitting it is made in.
*   **Updated:** 2026-11-14. The application base denies every
    application pod private space outside the cluster, a node's
    listeners and the kube-apiserver
    ([Aetf/kluster-ops#718](https://github.com/Aetf/kluster-ops/issues/718)),
    so §4.1's device relay and slice 26 declare the device as the relay
    namespace's reach, slice 8 declares the database's API clients and
    labels their pods, and §5.2's verification reads the block on the
    first application namespace.
*   **Updated:** 2026-11-14. §4.6 names the one ported value that is a
    register row instead, Authelia's storage encryption key
    ([Aetf/kluster-ops#727](https://github.com/Aetf/kluster-ops/issues/727)),
    and §10.1 gains slice 49, which makes it one. Slices 7 and 11 come
    after it, the first for workloads.md, and slice 11's server reads
    the key from that row's Secret.
*   **Updated:** 2026-11-15. §4.7's row for a home-only service from
    off-site follows the overlay's role
    ([Aetf/kluster-ops#755](https://github.com/Aetf/kluster-ops/issues/755)):
    the overlay carries no route to the home, and such a name is reached
    at its one name through the tunnel a device opens itself, rather
    than at a VIP's address over the device's own routes.
*   **Updated:** 2026-11-15. `workerGua` is now derived from the read
    prefix ([Aetf/kluster-ops#760](https://github.com/Aetf/kluster-ops/issues/760)):
    §4.1's `physical` output "of the `workerGua` it already reads" is
    the GUA the run derives from the site's delegated prefix, which it
    reads off the gateway, so the output is present from the first
    apply and the pinhole with it
    ([physical/gateway.md](../physical/gateway.md) §4.2).
*   **Updated:** 2026-11-17. §6.1's table gains a row for monitoring's
    history store, 0.15 GiB of requests, a line of its own beside
    monitoring's 0.7 GiB, as the operator ruled on
    [Aetf/kluster-ops#790](https://github.com/Aetf/kluster-ops/issues/790)
    (declarative/cluster-infra.md §1 item 6, nodes.md §4.4); the total
    of requests stays about 6.5 GiB. And the sentences of §4.6 and of
    §10.1 slice 6 that `credentials` seals each writer key into the
    configuration of `apps` hold for an application's namespace: a namespace the platform holds gets its key
    in the configuration of `k8s-base`, which declares what reads it,
    the monitoring stack's backups and restores
    (`conventions.sealed.WRITER_KEY_STACKS`,
    declarative/cluster-infra.md §1.1).
*   **Updated:** 2026-11-17. §4.1's sentence on the fallbacks that turn
    source preservation off follows
    [Aetf/kluster-ops#796](https://github.com/Aetf/kluster-ops/issues/796):
    OCI preserves the source on the IPv6 sets, so the fallback rfc-007
    §5.1 recorded for that front is gone, and the one that remains is
    architecture.md §3.2's reserved address per node, on IPv4.
*   **Updated:** 2026-11-18. §4.6's seal of every namespace's writer
    key at the bring-up's last stage stands, and the monitoring
    namespace's key is sealed before it as well, at the sitting that
    seals the cluster's own values (physical/bring-up.md stage 6):
    `k8s-base` declares what reads it from its first `up`, and the
    deletion of the tolerance at stage 8 stops a run that finds it
    absent
    ([Aetf/kluster-ops#855](https://github.com/Aetf/kluster-ops/issues/855)).
*   **Updated:** 2026-11-18. §5.2's third item, a writer key's prefix
    isolation, is read in the bring-up's gate (physical/bring-up.md
    stage 8) rather than at Wave A1's head. It needs a writer key and a
    file under another key's prefix, and the etcd snapshots upload one
    from stage 6 (declarative/physical.md §6,
    [Aetf/kluster-ops#857](https://github.com/Aetf/kluster-ops/issues/857)).
*   **Updated:** 2026-11-19. §4.2's node-volume class allows only the
    node carrying the volume, by its node label, so the scheduler confines
    every consumer of the class to that node: one that selects no node
    lands there, and one that selects another node is never scheduled.
    hath's client therefore selects no node (storage.md §6,
    [Aetf/kluster-ops#870](https://github.com/Aetf/kluster-ops/issues/870)).
*   **Updated:** 2026-11-19. §10's echo row is `Route('echo',
    internet=Direct(…))`, as rfc-007 §9.2 has it: off the proxy, so the
    request crosses the balancer with the client's address, and the name
    resolves to the balancer for slice 13's in-cluster check
    ([Aetf/kluster-ops#772](https://github.com/Aetf/kluster-ops/issues/772)).
    §10's record and §5.5's are `public_records` on the application base,
    which `expose` calls, rather than `route`'s (rfc-007 §9.1).
*   **Updated:** 2026-11-19. §10's sealed-value paragraph and §9's
    row for physical/bring-up.md: rfc-007 slice 13's pull request has
    deleted the dated exception for an absent sealed value, and an absent
    one stops the run at its read, naming the command that seals it
    ([Aetf/kluster-ops#774](https://github.com/Aetf/kluster-ops/issues/774)).
*   **Updated:** 2026-11-19. §4.4's census carries, beside each client's
    host, paths, policy and authentication method, what both sides of
    the client configure from: the scopes, the proof key for code
    exchange and the ID token's claims, typed, and the redirect addresses
    a native app answers under no host. A legacy LAN name the gateway's
    proxy still serves is registered from that proxy's census rather
    than declared on the client, so the cut that retires the name edits
    no census here. Grafana's identifier and secret are sealed afresh,
    as §4.6 has it for a namespace that changes, and the portal's
    access-control rules stay in its component because they are keyed by
    route ([Aetf/kluster#872](https://github.com/Aetf/kluster/pull/872)).
*   **Updated:** 2026-11-19. The discovery server is a raw port on 8443
    at the balancer and at the LAN VIP, dialed at `syncapi`
    ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)):
    Cilium drops a TLS passthrough listener together with the zone's
    wildcard listener on 443, so no Gateway carries §4.1's passthrough,
    and each device's discovery address is re-entered once at the cut,
    with the port. Its row has a listener `physical` declares, so it
    stands in `EXPOSURES` from slice 16, ahead of the land, as §3.1 now
    says: slice 16's line in §10.2 gains the census's path, and slice 31
    changes no `physical` plan for it. §4.1's paragraph on it, its
    reach, the worked table's row and the sentences that rested on the
    passthrough, §4.7's row, §5.3's stdiscosrv with its verification,
    §10.2's images with no numeric user, and the row of §9 that names
    what architecture.md takes from §4.1 follow it. §8's bullet on the
    raw port goes: workloads.md §1 and §5 no longer state one, and take
    the raw port from §4.1 (§9).
*   **Updated:** 2026-11-19. matrix moves in three merges (§5.3): the
    land wires it with a receiver, a migration layer of its component's
    own that runs in the server's place while the legacy claim is
    streamed in, since the server's image has no `tar` and the server
    started on an empty claim makes a database of its own there; a
    second merge starts the server; then the cut, which deletes the
    receiver. §3.2's two merges name hath and matrix as the exceptions;
    §10.3's opening and slice 31's row say matrix lands in two pull
    requests; slice 32's owned paths gain the component's module and its
    tests, as slice 35's do hath's. §10.2's images with no numeric user
    gain continuwuity's
    ([Aetf/kluster#878](https://github.com/Aetf/kluster/pull/878)).
*   **Updated:** 2026-11-19. §4.3's drill and "a rule that alerts on a
    failed or missing run, with its tier and playbook": the rule is the
    scheduled-job family's pair, derived from the drill's `ScheduledJob`,
    which the shape spells once and declares the CronJob and the rules
    from, beside each other in the database's namespace. A job's facts
    live in `conventions.schedule` only where two components declare its
    CronJob and its rules (operations.md §4, ruled by the operator,
    [Aetf/kluster#877](https://github.com/Aetf/kluster/pull/877)).
*   **Updated:** 2026-11-19. §4.2's `claim` takes the workload's
    `placement`, which its restic mover carries, since a `local-path`
    claim binds where its first consumer is scheduled
    ([Aetf/kluster-ops#874](https://github.com/Aetf/kluster-ops/issues/874)).
*   **Updated:** 2026-11-19. splitpro's uploads are a claim, backed up
    as `precious`, as the legacy deployment kept them, rather than an
    `emptyDir`
    ([Aetf/kluster-ops#883](https://github.com/Aetf/kluster-ops/issues/883)):
    §4.2's row, §4.7's row of claims that hold nothing a restart should
    keep, and §5.3's data for splitpro follow it. splitpro's recovery
    from the legacy store is a migration layer of its component's own, and
    slice 32 deletes it, with the component and its tests among its owned
    paths (§10.3).
*   **Updated:** 2026-11-19. A device that names the discovery server
    with no port is answered on 443, by name, with a redirect to 8443, so
    no device is re-entered at the cut
    ([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723),
    ruled by the operator). §4.1 gains the `PortRedirect` row, its cell,
    its relation to the port it names, and the discovery server's row and
    paragraph. The redirect publishes the record of `syncapi`, and the
    peer port's balancer front names no host, so the census with every
    `Held` taken off publishes each name once; §4.1's worked table and its
    paragraph on the data port's name follow it. §4.7's row goes, and
    §5.3's stdiscosrv is verified on 443 as well and cut with no device
    edited. The row is a removable layer: when the pinned Cilium serves an
    exact passthrough beside a wildcard (cilium/cilium#48092), it becomes
    the `Passthrough` it stands in for and the port goes.
*   **Updated:** 2026-11-19. immich's recovery from the legacy store is
    a migration layer of its component's own, as splitpro's is, and slice
    41 deletes it, with the component and its tests among its owned paths
    (§10.3).
*   **Updated:** 2026-11-20. authelia moves in three merges (§5.2), as
    matrix does: the land wires it with a receiver in the server's place,
    which the legacy claim is streamed into, since the server started on
    an empty claim makes a database of its own there; a second merge
    starts the server, and the canary green is read after it; then the
    cut, which deletes the receiver. §3.2's exceptions name authelia;
    §10.3's opening and slice 28's row say authelia lands in two pull
    requests; slice 29's owned paths gain the component's module and its
    tests. The portal also serves the endpoints the legacy forward-auth
    checks ask from the cut on (§3.5), a layer of its component's own
    that slice 38 deletes with the checks' target. The canary's target
    stands in a namespace of its own rather than authelia's, named in
    the portal's grant as a gated namespace is, so its request takes
    the path across namespaces every gated route takes
    ([Aetf/kluster#885](https://github.com/Aetf/kluster/pull/885)).
*   **Updated:** 2026-11-20. Placement is the scheduler's
    ([Aetf/kluster-ops#78](https://github.com/Aetf/kluster-ops/issues/78),
    the operator's rulings of 2026-11-19 and 2026-11-20). A pod states
    only the constraints a node fact or its component's declaration
    forces (workloads.md §1); splitpro, matrix and stdiscosrv are held to
    no site, the claims of the first two keeping them to their nodes and
    writing in the boot volume's class (nodes.md §1.2), and the portal
    declares that it keeps working while the uplink is down. §6.1's table
    is an estimate by an assumed placement. §4.1, §4.2's `claim`, §4.3,
    §4.5, §5's image rule and data technique, §5.2, §5.3, §5.5 and §6.1
    follow it.
*   **Updated:** 2026-11-21. hath's cache is seeded rather than moved
    ([Aetf/kluster-ops#906](https://github.com/Aetf/kluster-ops/issues/906)):
    `claim` takes `seeded_from`, a second origin of the move's
    `rsync-tls` pair, which raises no generation and leaves the claim's
    hold as it is (§4.2, storage.md §3.1). Its destination selects no
    node, since the claim's class places it, and §4.2's and §5.4's
    sentences that had it select the volume's label follow ops#78. hath
    takes the stage, `Stage(tag, final)`, as its one migration
    parameter (§5.4); slice 34's head reads the legacy client gone and
    the warm pass idle before the land; slice 35 deletes the stage, the
    seed and the NAS claim; and slice 35a deletes the seed's machinery
    once nothing calls it (§10.3).
*   **Updated:** 2026-11-25. The worker is at its end-state size
    before the waves, 16 vCPU and 32 GiB
    ([Aetf/kluster-ops#948](https://github.com/Aetf/kluster-ops/issues/948),
    the operator's ruling of 2026-11-24): the host has 128 GiB of RAM
    (125 GiB usable), and 32 GiB is twice what §6.1's table comes to
    with every peak at once. nodes.md §4.2 and migration.md §0 rule 4 state it. No wave
    changes the worker's size, so the passages that size it by what
    the legacy cluster releases do not hold: §1's growth toward 20
    GiB, §2's row for it and §8's item on it; §3.5's removal releasing
    memory for the next growth, and §3.6's row for a rollback after
    one; §5.3's and §5.5's sentences on growth and the worker as it
    booted; §5.6's growth in Wave C's window, which binds the A380
    and grows the worker's disk; §5.8's and §5.9's items on the
    worker's final size and its one window; §6.1's two ceilings,
    §6.2's growth to fit and its new rule, §6.3's readings before the
    growth and §6.4's reversed window; §9's rows for migration.md §0
    rule 4, nodes.md §4.2 and homelab-host.md §3 as far as they name
    the growth, the ceilings or the decommission's decision on the
    size; slice 39's growth; §11.2 whole, whose question the operator
    has ruled, and §6.1's last sentence on it; and the scope lines on
    the worker's memory across the waves and its final size.
    A rollback restarts a legacy application without touching the
    worker, and what the legacy cluster releases at the decommission
    stays with the host. §6.1's table and its requests stand.
*   **Updated:** 2026-11-30. A move's copy waits for the workload's pods
    to be gone, not for the apply that scales it down
    ([Aetf/kluster-ops#724](https://github.com/Aetf/kluster-ops/issues/724)):
    that apply orders the request to stop, while a pod can still
    write its shutdown inside its grace period. The copy's source
    states a required pod anti-affinity against the pods of the
    workload's selector, on the node's hostname, which the scheduler
    holds against a terminating pod as against a running one; `claim`'s
    `stopped` is that selector's labels, and the source depends on no
    workload. §4.2's step 1, "the source depending on the workload's
    scale-down", is read so; storage.md §3.1 states it.
*   **Updated:** 2026-11-30. The bring-up has run, and its runbook,
    physical/bring-up.md, is gone: the links to it, in the scope
    lines, §5.1, §5.9 and §9, are plain text, and the text that names the runbook and its
    stages is kept as the design was made in. What of it outlives the
    bring-up is in operations.md §3.5, credentials.md §4.1 and
    cluster/migration.md §1.
*   **Updated:** 2026-11-30. threat-model.md is renumbered: the body
    cites threat-model.md §2.10, which named the devices on the home
    network and the overlay at acceptance; that section is now
    threat-model.md §2.9.
*   **Updated:** 2026-12-01. §4's placement sentence: a helper lives in
    the area that owns it, whichever stacks call it, and `kluster.lib`
    holds what no single area owns
    ([style/pulumi.md](../style/pulumi.md), "Layering"); the exposure
    helpers are `kluster.components.apps.exposure` (rfc-007's header,
    2026-12-01).
*   **Updated:** 2026-12-02. The read that stops the run at an absent
    sealed value, which the body names by
    `kluster.lib.k8s.AbsentSealedValue`, is
    `kluster.lib.k8s.sealed_ciphertext`, and its refusal is a
    `ValueError` with no type of its own (rfc-007's header, 2026-12-02).
*   **Updated:** 2026-12-03. authelia starts beside the legacy service,
    and its cut is seamless
    ([Aetf/kluster-ops#78](https://github.com/Aetf/kluster-ops/issues/78),
    the operator's ruling of 2026-12-03, §11.4 item 19). The legacy
    authentication service serves until Wave A1's cut, stopped only for
    its claim's copy, by `kubectl scale` and back, the only stop made by
    hand (§3.5). The copy feeds the receiver, which stays and goes at
    the cut. The operator freezes users, passwords and second factors
    from the copy until A1's soak ends. The new service is verified
    before the cut while the legacy one serves, every session signs in
    once at the cut, and the rollback reverts the checks' change, then
    the cut, onto the running legacy service. The legacy forward-auth
    checks change over by a kluster-code change merged after the cut's
    run, not by the name from the head: the legacy front deletes the
    forwarded headers a check by name would carry, and trusting them
    would let a client choose the host a check judges (§3.5). §3.2's land, §3.5, §3.6, §5.2,
    slices 27 to 29 of §10.3 and §11.4 follow it. Slice 29's owned paths
    gain `tests/apps_authelia.py`, which holds the receiving layer's
    `declare`, and slice 28's name the echo server's paths. The legacy
    cluster's DNS forwards to public resolvers from A1's head, so the
    legacy front on the VPS reaches the portal through Cloudflare after
    the cut (§3.5, §11.4 item 20).
*   **Updated:** 2026-12-04. cluster/migration.md §0 states each
    wave's retirement (rule 3), its gate on the workloads (rule 6, item
    7 of its bounds) and its sizing from evidence (rule 7). §5.9's soaks
    hold the workload bounds beside what its table lists, §10.3's
    done-means gain a soak's end, and a head carries the retirements
    whose soak has ended rather than the removals. §6.1's legacy peaks
    are the reference for each limit rather than the limit (rule 7),
    and authelia's peak there is nodes.md §1.1's re-read, 0.47 GiB,
    which moves the total of every peak at once to about 15.2 GiB. The
    workload bounds are readings that `perf gate` judges and the
    `k8s-base` alerts read at the same bounds, so §5.9's standing
    signals alert between soaks too.
*   **Updated:** 2026-12-05. §3.6's rollback after the land releases
    in state each resource the land declared protected before the
    revert, and hides every prefix the land wrote to the backup bucket
    once the revert's apply has deleted the namespace, so a land
    retried after a revert backs up to the first land's paths: a
    database's server name is its name, and neither it nor a backed
    claim's repository carries a generation (§4.2, §4.3, §9's row for
    storage.md, slice 8; cluster/storage.md §5).
*   **Updated:** 2026-12-05. Wave A1 has retired (migration.md §0 rule
    3), and what served its move alone is gone:
    `credentials derived authelia-storage-key import`, which §4.6 and
    slice 49 name, and §3.5's stop made by hand and §3.6's rollback of
    authelia, which migration.md §0 rule 1 no longer states. The body
    keeps them as the design was made in. The row's verbs are credentials.md §4's, and the
    portal has no way back (migration.md §0 rule 1).
*   **Updated:** 2026-12-06. The NAS's syncthing instance reaches the
    discovery server through an allow of that server's: its node
    answers `syncapi` and hands the connection to the server's pod,
    where the instance arrives as itself rather than as the world, so
    the world's allow of §4.1 does not admit it, and the server records
    the instance's pod address beside the names it announces
    (declarative/workloads.md §1's network-policy row). §4.1's hairpin,
    which no workload dials, is the peer port's. §5.3's "the server
    logs its announcement", the announcement of a device still on
    `https://syncapi…` with no port, is read as a lookup of that device
    at the server, since both sides log an announcement at `DEBUG` alone (the
    lookup's form is operations.md §2.6's).
*   **Updated:** 2026-12-06. §4.1's health check of the peer port is
    not what is built: no check reaches the port or the pod. Every set
    of a raw row asks each cloud node's Gateway the node check, which it
    answers from the home site, and fails open, so with the worker down
    every cloud node fails it on every such set and the balancer keeps
    forwarding to all of them
    ([declarative/physical.md](../declarative/physical.md) §1).
*   **Updated:** 2026-12-07. The alert tiers are `urgent`, `routine`
    and `heartbeat` ([cluster/architecture.md](../cluster/architecture.md)
    §4.3), and an alert a workflow raises is `routine`, an issue with no
    push, so slice 47's "a `notify` dispatch" names a tier that is gone.
*   **Updated:** 2026-12-10. In §5.5, emailproxy's certificate is from
    the cluster's issuer, for `imap.<zone>`, and each client verifies it
    ([Aetf/kluster-ops#1159](https://github.com/Aetf/kluster-ops/issues/1159)).
    "Since its clients do not verify it" was false: the host jobs verify
    the legacy proxy's certificate against a pinned CA. A raw port that
    serves its own TLS is issued per name, which
    [declarative/dns.md](../declarative/dns.md) §4 item 2 states as the
    exception to its wildcard rule.
*   **Updated:** 2026-12-10. §4.6's "The sealing key is not exported"
    no longer holds: a key held only in etcd made every rebuild of the
    cluster a sitting that sealed every value again. The cluster's
    sealing key is escrowed as
    `sealing/key`, the controller's renewal is off, and
    `credentials derived sealing-key restore` gives a cluster the escrowed
    generations ([credentials.md](../credentials.md) §2.2, §3). So a
    ported value re-sealed at the decommission has the escrowed key as
    its root, not a key held only in etcd.
*   **Updated:** 2026-12-10. §10.1's slice 25 states what was built:
    its owned paths include the `Dedicated` front's address in
    `kluster.components.apps.exposure` and the node-loss drill, which
    runs operations.md §3.1's commands as written; it follows slices 4,
    6, 8, 9 and 11, none of 24, 26 and 46 being a dependency of what it
    changes; and the two tests of the pool and of the machine
    configuration are held by the design rather than written.
*   **Updated:** 2026-12-11. A legacy application's kluster-code removal
    is a piece of its wave's retirement, at the end of its cut's soak,
    and the retirement is recorded before the next head starts
    (cluster/migration.md §0 rules 1 and 3). §3.5's "The removal is part
    of the next window's head", §10.3's "a head carries only the
    retirements whose soak has ended", and each passage of §5 and §10.3
    that has a head remove a wave's legacy pieces, today §5.5's rollback
    of `haos`, whose legacy route Wave C's head removes, §5.6's head and
    slice 39's, no longer hold. §10.3's slice 33: its head removed
    nothing, A2's legacy applications having gone with the wave's
    retirement; it started once A2's soak was ruled held, applied slice
    25, read the tree as readable by the export's anonymous user and as
    fitting the cache's volume, and the root of `Hath` as holding
    `DIRECTORIES`; and its owned paths were the stage's,
    `src/kluster/stacks/apps.py`, `docs/sources-of-truth.md`,
    `docs/declarative/dns.md`, `tests/k8s_base_installation.py`,
    `tests/test_stack_programs.py` and `tests/test_monitoring.py`, where
    the row says "as slice 28; kluster-code".
*   **Updated:** 2026-12-11. hath's land and cut, none of it built, in
    §5.4, §5.9 and §10.3's slices 34 and 35: nothing is registered at
    the network, which reads the client's address from the client's own
    calls at its start, so the cut deletes the migration's layer and no
    more; a rollback stops the new client by hand and then reverts the
    land, and restarts the legacy client once the new client's shutdown
    notification is acknowledged, and a **new rule** cancels the deploy
    run first where the land's apply still waits on the final pass, and
    has nothing merge until the land's revert has applied; hath's soak
    runs from the land's `Startup completed successfully`, and its cut
    merges at the next sitting; slice 34's stop is the client's
    Deployment alone, and its idle reading names the stage's tag; and
    slices 34 and 35 own the paths they change. Of the built body,
    §3.5's stop of "the application's workloads" does not hold for hath,
    whose egress gateway carries its client's shutdown notification and
    stays until slice 45; §3.6's rollbacks after the land and after the
    cut are not hath's, whose land's revert deletes nothing and follows
    the legacy client's restart, and whose cut's revert is no way back,
    the way back for hath being §5.4's; and §5.9's list of migration.md
    §0 rule 6's workload bounds no longer holds whole, since rule 6 also
    bounds the time the gate's check takes at the 99th percentile, with
    its glitch, beside its errors.
*   **Updated:** 2026-12-11. The issue leg is pushed from the cluster:
    alertmanager posts each `routine` alert to an issue receiver in the
    cluster, which writes the alert's issue in the operations repository
    (cluster/architecture.md §4.3). Nothing polls alertmanager's alert
    list, and no route on `mon` serves it. So the operations
    repository's alert poller among what this document leaves out of
    scope, §2's answer that the alert read route answers on `mon`, the
    alert read route among §4.1's route details a component keeps, and
    §5.5's "The alert read route rides `mon`, matched on method, path
    and header, and lands with the poller that reads it" no longer hold:
    Wave B moves `mon`'s dashboard, and no read route with it.
*   **Updated:** 2026-12-13. Wave B ran, and §5.5 and §10.3's rows of
    slices 36 to 38 state it as built: 36c
    ([Aetf/kluster#1192](https://github.com/Aetf/kluster/pull/1192)),
    the head's sitting
    ([Aetf/kluster#1197](https://github.com/Aetf/kluster/pull/1197)),
    37a ([Aetf/kluster#1198](https://github.com/Aetf/kluster/pull/1198)),
    kluster-code's stop, 36k
    ([Aetf/kluster-code#281](https://github.com/Aetf/kluster-code/pull/281)),
    37b ([Aetf/kluster#1199](https://github.com/Aetf/kluster/pull/1199)),
    38a ([Aetf/kluster#1200](https://github.com/Aetf/kluster/pull/1200))
    and 38b ([Aetf/kluster#1201](https://github.com/Aetf/kluster/pull/1201)),
    the land and the cut two pull requests each, as the operator ruled on
    the wave's design
    ([Aetf/kluster-ops#1225](https://github.com/Aetf/kluster-ops/issues/1225)).
    The stop set to no replicas the Deployments of the three applications
    with a store, the form
    [Aetf/kluster-code#279](https://github.com/Aetf/kluster-code/pull/279)
    took for hath's client, and stopped nothing else: `haos` has no workload,
    the legacy server served the doors until their cut, and Grafana runs
    with the legacy monitoring. The UPS card's address is a `Reservation`
    row of `physical`'s controller census rather than one the operator
    makes in the console. Grafana's values and the zones token for
    `k8s-base` reached `main` from a sitting there ahead of the land, and
    the DNS-01 token was minted on 37a's tree as its last commit, its
    scope being read from the census that 37a widens (credentials.md §1
    rule 6). Each store was filled by a one-off pod on its new claim,
    with the new Deployment at zero for it, from a one-off reader of the
    legacy claim on that claim's node (migration.md §3). golinks landed
    on `lan=REWRITE` and took its bare name at 38b, which deleted the
    `go` row of `LEGACY_VHOSTS`. The legacy forward-auth checks' target and the
    portal's endpoints for it outlive the cut, since `spool`'s way back
    is the legacy front behind those checks, and go with Wave B's
    retirement (migration.md §0 rules 1 and 3), which removes `haos`'s
    legacy front and keeps its Service and Endpoints, through which the
    legacy monitoring's alertmanager posts until Wave C's head. With it
    the legacy front's overlay entry leaves Home Assistant's trusted
    proxies, so slice 39's row, which has not run, no longer takes
    the legacy proxy's address out of them; and 38c deletes the portal's
    forward-auth layer then.
*   **Updated:** 2026-12-13. What Wave B's build overtook elsewhere in
    the body:
    §3.2's "the land deletes that rule, so the row's own rewrite is the
    only one", where the resolvers derive that rule from the name's
    row of `LEGACY_VHOSTS`, as they derive the bare `go`'s: the cut
    deletes that row, and the application's row takes the name there; §3.2's land and §3.3, for an
    `Apex` row, which lands at its cut: the census refuses one whose
    zone's apex is not on the balancer's addresses (declarative/dns.md
    §5), a relation 38a added after 37a had landed the doors' row; §3.5's "The stop sets the
    application's workloads to no replicas", which holds of an
    application with state to move, and its "it goes with the last
    gated legacy front, `spool`, at Wave B's cut", the target and the
    endpoints going with Wave B's retirement, where slice 38's part is
    38c; §4.1's worked table, where `HOST_LEG` is
    `conventions.HOMELAB_HOST_LEG_IPV4`, a device's address is its site
    host's IPv4 address, and the rows of `haos`, `spool` and `mon` state
    `answers=Answers.HELD_OPEN`, each holding a socket open
    (declarative/workloads.md §1), and its table of devices, where the
    card's address is reserved by a census row, not as Home Assistant's
    is; §4.6's "which the program enumerates and the register does not",
    since Grafana's values are a register row and a row of
    `conventions.sealed`, carried by `credentials derived grafana-client
    record` (credentials.md §1 rule 8); §5's data technique for a legacy
    `local-path` claim, which migration.md §3 states as the waves ran
    it; §5.3's "and the WebDAV server's own files likewise, from the
    legacy pod's mount", since a one-off reader of the legacy claim on
    the VPS copied those files into a one-off writer on the new claim
    (migration.md §3); and slice 24's "arrive together with Wave B's land
    (slice 37)", since Grafana's values and the zones token reached
    `main` ahead of 37a, which handed the component the row and the
    client, and the provider and the reference to `dns` came at 38a,
    the first apply in which `mon` publishes its name.
*   **Updated:** 2026-12-19. §4.2's `claim` is of the class `local`
    unless its call names another, where the body defaults
    `storage_class` to `local-path`, and the body's "a VolSync
    `ReplicationSource` with the restic mover and `copyMethod: Direct`"
    holds for a backed claim of `local-path` alone. One of `local` copies
    from a clone and restores itself from its repository each time it is
    made, so it takes no `moving_to`, and its source's mover binds
    nothing ([cluster/storage.md](../cluster/storage.md) §3.1). A
    `Direct` copy of an embedded database can be one its engine refuses,
    and no claim of `local-path` can restore itself, since that class
    has no snapshots.
*   **Updated:** 2026-12-19. In §4.3 a database is on a claim of `local`,
    states the architecture its data directory is written on, and, from
    its first completed base backup on, starts from its own archive
    whenever its `Cluster` is made again, where the body had one on
    `local-path` that recovered once, at its land; a migrated database
    starts from the legacy store until its cut. §10.3's row of slice 41
    has immich's origin become its own archive in place of the recovery
    it deletes ([declarative/workloads.md](../declarative/workloads.md)
    §4).
*   **Updated:** 2026-12-20. In §4.2, jellyfin's transcodes are in a
    volume of `local` made with its pod, where its row had an
    `emptyDir`, and `claim` is the one call for a claim that outlives
    its pod, where it was the one claim on a node. Wave C's window
    grows no disk: the worker's system disk is made at the size
    [cluster/nodes.md](../cluster/nodes.md) §4.2's rule gives it ahead
    of the waves, so the window binds the A380 alone.
*   **Updated:** 2026-12-22. The served apexes' zones derive from the
    census's `Apex` rows (`conventions.routes.apex_zones`;
    declarative/dns.md §2 and §5): adding the row is what moves the apex
    to the balancer. So the apex's record is no exception to §4.1's
    "derives from the row", §4.1's invariant that holds an `Apex` zone to
    its address record is gone, and with it the census's refusal that the
    line of 2026-12-13 on what Wave B's build overtook names.
*   **Updated:** 2026-12-22. Wave C as the operator ruled on its design.
    The legacy GPU consumers leave the A380 for the iGPU, the window
    binds the card, and the stop follows the window; the land is two
    pull requests and the cut two; and the host's boot-time bind of the
    card is proven inside the soak. §5.6, §5.9's row of Wave C's soak and
    §10.3's rows of slices 39 to 41 state it, and row 45k takes the
    wave's retirement out of slice 45. In §5.6, too, the
    configuration of jellyfin and shoko is streamed into their new
    claims, and no rewrite rule of `photos` is deleted, since the
    resolvers' declared list holds none; in §4.1's table, `photos` and
    `tube` hold their requests open; and §4.3's reading of the legacy
    archive by the plugin is taken. Wave D's head follows Wave C's soak,
    its gate and its retirement (cluster/migration.md §0 rules 3 and 6),
    so of §5.9 these do not hold: the schedule from day 7, the live
    phase to the end of Wave D, "saves nothing on Wave D's end",
    "D beside C's soak" and "D could land before C". And the
    VPS is cancelled once Wave C's retirement has removed its legacy
    applications, since immich's legacy database runs on it. §5.4 and
    §5.8 say so, and of §5.9 these do not hold: day 12, the live phase to
    the VPS's retirement, hath's soak gating the cancellation, and
    "Hath's soak sets the VPS's date".
*   **Updated:** 2026-12-22. §6.1's rows of immich, jellyfin and shoko
    are the requests and limits their components declare, over the
    legacy peaks those cite, and its sums and the paragraph under it
    follow, read against the worker's 32 GiB.
*   **Updated:** 2026-12-22. In §4.2 a backed claim has one form: it is
    of `local`, copied from a clone, and restored from its own
    repository each time it is made. So `claim` takes `storage_class`
    and the arguments of a move or a seed beside `off` alone
    ([cluster/storage.md](../cluster/storage.md) §3.1).
*   **Updated:** 2026-12-23. The devices' announcements rebuild the
    discovery server's empty database within the hour, not within
    minutes, as §4.2 and §5.3 had it: a device whose announcement
    succeeded makes the next one 55 to 60 minutes later
    ([operations.md](../operations.md) §2.6).
*   **Updated:** 2026-12-23. One function gives the path of every backup
    family, `conventions.repo_path`, and one the scope of its key,
    `family_scope`, where each family had one of each. §4.2, §4.3, §4.6
    and §10.1's slices 5 and 8 name them; every path and scope is the
    same.
*   **Updated:** 2026-12-23. A workflow's run that failed writes its own
    alert's issue in the operations repository, and nothing relays it
    ([cluster/architecture.md](../cluster/architecture.md) §4.3), so no
    alert of this repository needs a path to Home Assistant. §4.1, §5.9,
    §9 and §11.4 state it and give Wave B's head no wait on an alert
    path, and §10.1 has no slice 46 and no slice 47; the other slices
    keep their numbers. The lines of 2026-12-07 and 2026-12-10 above
    that name those two read the text of their dates.
*   **Updated:** 2026-12-23. §5.2's canary requests its path at the
    portal's public name rather than at the Gateway's address, which a
    cluster member is answered at on its own node: from home that is the
    worker's Envoy, while a visitor's request is answered at a cloud
    node's. The address served the canary's reading the same before the
    cut as after, which ended with the cut (declarative/cluster-infra.md
    §2).
*   **Updated:** 2026-12-23. Wave D as the operator ruled on its design.
    §5.7 and §10.3's rows of slices 42 to 45 state it. `bt`'s legacy
    record, which nothing answers, goes ahead of the VPS's cancellation,
    so `bt` lands published, and the cut is the `bt` and `seedwatch` rows
    of `LEGACY_VHOSTS` alone; the profile and seedwatch's records are
    streamed into their claims, and the component's owned settings turn
    port mapping off, so the profile is not edited by hand; seedwatch
    reaches qbittorrent's API with the server's API key rather than by an
    address range, and lands deleting nothing until its first report is
    compared with the legacy one; and the pull request of the land sets
    `qbittorrentOnWorker`. §3.2 follows: seedwatch's `dry_run` goes off
    in a merge of its own, between its land and its cut, and a row whose
    legacy record is gone before its land lands published. In §4.2,
    seedwatch's row gives what it keeps on disk.
*   **Updated:** 2026-12-23. §3.6's rollback after the cut reverts the
    land between the cut and the stop, where it went from the cut's
    revert to the stop's and left the new server running beside the
    legacy one. §3.6 gives the reason, the ways back that differ, and
    what the reverts hold where only some of a pull request's
    applications go back; and §5 says that each application's **Rollback** is what it costs or
    adds to that order (cluster/migration.md §0 rule 1).
*   **Updated:** 2026-12-23. A row of `conventions.gateway.LEGACY_VHOSTS`
    no longer gives the wave that deletes it, where §7 has it doing so:
    no program read it. [cluster/migration.md](../cluster/migration.md)
    §2 says which wave moves each application.
*   **Updated:** 2026-12-23. The VPS's cancellation also waits until no
    zone holds a record of its address, since whoever is handed the
    address next answers for every name that still points there. §5.4,
    §5.8 and §10.3's rows 42v and 45k say so, and
    [cluster/migration.md](../cluster/migration.md) §4 gives the reading
    of the zones that the cancellation starts with.
*   **Updated:** 2026-12-23. §6.1's row of syncthing, the WebDAV server,
    qbittorrent and seedwatch is the requests and limits their
    components declare, over the peaks those cite: this cluster's own
    readings for the first two, and for the last two the homelab host's,
    where both are units outside the legacy cluster. Its sums, the
    paragraphs around the table and §6.2's figure for Wave D follow. The
    worker's 32 GiB holds them, and Wave D needs no window.
*   **Updated:** 2026-12-23. A node volume is no `local-path` pool, and
    hath's cache is no claim of the class `cloud-block-<row>`, where
    §4.2's calls, its paragraphs on a node volume and on one that failed
    to mount, and hath's row in its table say so. It is a static volume
    of the type `local` over the directory its data lies in, the form
    §4.2 dropped. The provisioner makes a missing directory by itself, so
    where the disk was lost its client starts on an empty one with nobody
    told, and a pod of the static volume waits instead.
    [cluster/storage.md](../cluster/storage.md) §6 has the design. The
    claim of the class stays declared, mounted by no pod.
*   **Updated:** 2026-12-23. `claim` neither moves a claim nor seeds one:
    §4.2's `moving_to`, `stopped` and `seeded_from`, the `rsync-tls` pair
    each rendered, what `claim` refused for the pair, and the constraints
    and the GPU's hold a move's destination was given are no part of it. A
    backed claim restores itself where its pod is placed, a claim under
    `off` starts empty wherever it is made again, and no claim needs a copy
    from another. `claim` still takes the workload's constraints and
    records them for its pod, and a claim's name still carries its
    generation. Slice 35a deletes both forms.
    [cluster/storage.md](../cluster/storage.md) §3.1 has the design.
*   **Authority:** AGENTS.md,
    [framework/dispatch.md](../framework/dispatch.md),
    [framework/rfc.md](../framework/rfc.md) and the style rules
    (`docs/style/`) are what this document obeys. A rule proposed here
    that they do not state is marked **new rule** where it is stated.
*   **Companion:** [rfc-003](rfc-003-dns-and-github-stacks.md), for the
    route census, the record blocks and the seam between the stack that
    declares a route and the stack that writes its rewrite (rfc-003 §6);
    [rfc-007](rfc-007-k8s-base-and-apps.md), for the application base,
    `route`, the sealed values and where a sealed value lives (rfc-007
    §6.2, §9), and for the decisions it left to the migration's design
    (rfc-007 §15.3). Their precedents are cited at each use rather than
    re-argued.
*   **In scope:**
    1.  the unit of migration: how an application's component is built
        before its wave, deployed beside the legacy name, verified, and
        given the name, and how each step is rolled back;
    2.  the order in which the deploy chain applies `dns`, `k8s-base`
        and `apps`;
    3.  what each application needs, asked from scratch, and the shapes
        that follow: the exposure declaration every consequence derives
        from, the claims, databases, single sign-on, static sites, and
        the secrets the migration carries;
    4.  per wave, each application's component, its data move, its
        cutover with its DNS, its verification and its rollback, and
        what of the legacy estate keeps running for the applications
        that have not moved;
    5.  the homelab worker's memory across the waves: when it grows, by
        how much, what is verified first, and how a rollback after a
        growth is run;
    6.  the decisions rfc-007 §15.3 left to the migration's design;
    7.  what the decommission inherits from the waves;
    8.  how long the live phase takes, and what sets it;
    9.  the slices.
*   **Out of scope:**
    *   **The decommission itself**: the legacy cluster's teardown, the
        VPS's cancellation, the trackers' retirement, the sealing key's
        rotation and the worker's final size. migration.md §4 lists
        them, and the milestone that retires the legacy estate opens with
        a design of its own. §5.8 says what it inherits.
    *   **Whether the state-backend appliance's pins move into the
        `versions:` block**, a decision of rfc-007 §15.3 that is not the
        migration's: it is that appliance's own change.
    *   **The GPU's allocation mechanism in the cluster.** It is
        `k8s-base`'s
        ([declarative/cluster-infra.md](../declarative/cluster-infra.md)
        §1 item 7). An application here requests the A380 through
        whatever that stack offers when Wave C opens (§5.6).
    *   **The A380's passthrough to the worker.** It is the host's
        ([physical/homelab-host.md](../physical/homelab-host.md) §3).
        §5.6 schedules it; this document does not redesign it.
    *   **The operations repository's alert poller.** The read route it
        consumes lands with it (§5.5), and the poller is that
        repository's workflow.
    *   **The bring-up.** physical/bring-up.md
        orders it, and a runbook is where it belongs: it is a sequence
        that runs once, and nobody will need its argument later.
    *   **What stays on the host or the gateway**: AdGuard, HAOS,
        dmarc-check, the NAS role and the legacy state backend
        ([cluster/migration.md](../cluster/migration.md) §2, "not
        migrating"), and thread-dashboard, as ruled (§11.4).
    *   **The applications retired outright** (migration.md §2), which
        never land.
    *   **The upgrade of immich's `vchord` extension.** It is immich's
        own change, made once on the new cluster after every workload
        has moved.
    *   **Edits inside kluster-code**, the legacy repository. Each wave
        that stops legacy applications needs changes there (§3.5); they
        are that repository's pull requests, and the slices here name
        them.

--------------------------------------------------------------------------------

## 1. Context and problem statement

The `apps` stack declares two providers and no application. Every
workload the installation serves runs on the legacy cluster, behind the
legacy VPS's ingress, and the homelab host runs both clusters at once
for as long as the migration lasts. That coexistence is the cost this
milestone exists to end: the homelab host has no spare memory while the
legacy cluster holds its share (§6.1), the VPS is a monthly bill, and
every day both run is a day on which a change has two places to land
([sources-of-truth.md](../sources-of-truth.md), rule 1).

Most of the migration was decided before this document. migration.md
orders the waves and names each storage kind's data move.
[declarative/workloads.md](../declarative/workloads.md) fixes the
application contract: each component owns its namespace, workload,
storage and backups, its exposure and its DNS records. rfc-007 builds
the application base and `route`. What is left is of four kinds:

*   **A step the canon states that no merge can take.** migration.md §0
    rule 1 verifies an application before its DNS is cut, while
    [declarative/dns.md](../declarative/dns.md) §6 makes the deploy and
    the cut one pull request, and a merge to `main` is an apply of
    `apps`. The same merge also hands each name from `dns`, which deletes
    its legacy block, to `apps`, which creates its record, and the deploy
    chain runs those two stacks in parallel while Cloudflare refuses the
    second record as long as the first stands (§3.4).
*   **Shapes the contract names and nothing builds**: `public_port`,
    `backed_pvc`, the database pattern, the static site, the
    authentication gate. The route census's `Exposure` is an enumeration
    over concerns that are independent of each other, and what the estate
    declares, read from scratch, needs a small part of what a port of it
    would carry (§4.1, §4.7).
*   **Facts the legacy estate holds that the canon does not.** Its
    database backups are in Google Cloud Storage, not in the backup
    bucket. Its authentication service's users and second factors are
    backed up nowhere. Two applications' data sits on the shared
    JuiceFS volume, which migration.md §3 treats as the syncthing
    replica's alone. Legacy applications that stay behind for a wave
    depend on the authentication service and the mail relay that move
    first. The selectorless backend workloads.md §4 designs for Home
    Assistant is one a cloud node cannot reach, and it is one of several
    ways the estate hands traffic on to a machine or a client that the
    cluster does not reach, the gateway's proxy and a unit on the host
    among them. The discovery server's clients are on a port the census does
    not hold. Each is settled where its wave is (§4, §5).
*   **The memory interleave, against measured numbers.** migration.md §0
    rule 4 grows the worker as legacy releases memory, towards
    [cluster/nodes.md](../cluster/nodes.md) §4.2's 20 GiB, and a
    rollback after a growth has nowhere to start the legacy application.
    The host's readings of 2026-11-05 put the ceiling below that end
    state, and lower still while the legacy cluster's own control plane
    runs (§6.1).

The milestone is also the long pole: the platform below it is built,
and stands up live directly after the bring-up. So this design is
written to be **built before the cluster is live**. Every component and
shape is constructed and tested under Pulumi's mocks, merged, and
waiting; each wave then costs only the small live steps of §3.

--------------------------------------------------------------------------------

## 2. What is inherited, and what is decided here

| Precedent | Applied here |
| --- | --- |
| Stop-copy-start per application, verify before the DNS cut, rollback by scaling the legacy application back up (migration.md §0 rule 1) | The unit of migration: build, land, verify, cut (§3) |
| One `route(row)` per HTTP exposure, the row's `Exposure` deciding gateways, record and rewrite; the rewrite is `dns`'s, from the same row (dns.md §3, §5; rfc-003 §6) | One row still decides everything, and the row is composed: `Exposure` gives way to a declaration whose parts carry only what applies to them (§4.1), with the legacy-held wrapper (§3.3) |
| The public port census, each row naming its transports, front and what answers it (rfc-007 §5.3) | One `Port` shape for every raw port, its front deciding the rest; the Gateways' own ports leave it (§4.1) |
| Every record of a type the proxy can front is proxied unless it states why not, at its declaration (dns.md §2) | Route rows carry the same reason before the first direct name migrates (§4.1) |
| `legacy.py` is one block per application, deleted whole at its migration (dns.md §6) | The block goes at the cut, not at the deploy (§3.2) |
| The stacks apply as `physical → dns ∥ k8s-base → apps`, with `apps` reading `dns`'s zone identifiers (dns.md §1); the deploy chain runs `up-apps` after `up-k8s-base` alone (framework/ci.md §3) | `up-k8s-base` and `up-apps` each wait for `up-dns`, whatever its result (§3.4) |
| A component receives the census it acts on; a census read by more than one program is a convention, one read by one program is data in that program's area ([style/pulumi.md](../style/pulumi.md), "Data") | Each application's component receives its rows; the ports, the backed namespaces and the single sign-on clients are conventions (§4) |
| A sealed value is a plain value in the declaring stack's configuration; `conventions.sealed` lists what `credentials` seals, strict (rfc-007 §6.2) | The legacy ciphertexts, and the writer keys sealed namespace-wide (§4.6) |
| The writer keys are `physical`'s, one scope per namespace on the backup bucket; a restic password is generated in state by `backed_pvc` ([credentials.md](../credentials.md) §2.2, §3) | Kept, with the sealed delivery the register leaves pending (§4.6) |
| The legacy sealing key is restored at the first ported manifest, its channel left open (rfc-007 §6.3, §15.3) | A one-off carry just ahead of Wave A1, retired by the decommission's rotation (§4.6) |
| How hath leaves on its own address is the migration's choice, the reserved address on its node's primary private address recommended (rfc-007 §15.3) | Taken (§5.4) |
| Which name the alert read route answers on, and whether `k8s-base` publishes a record (rfc-007 §15.3) | `mon`, published by `k8s-base` (§5.5) |
| The Gateways' apex listener arrives with the first application served at an apex (rfc-007 §5.2) | It arrives with the blog (§4.1) |
| The worker grows as legacy releases memory, toward 20 GiB (migration.md §0 rule 4, nodes.md §4.2) | Grown to fit, in drained windows, with a reading before each (§6) |
| A flip keeps the live service's feature parity unless its row records otherwise (sources-of-truth.md rule 4) | §4.7 lists every capability that goes, with its cost; §11.4 holds what the operator ruled |
| CNPG on the node's own disk with barman to the backup bucket, a restore drill inherited from the legacy discipline (workloads.md §4) | One instance per database, recovery from the legacy store, the drill ported (§4.3) |

--------------------------------------------------------------------------------

## 3. The unit of migration: build, land, cut

### 3.1 A component merges before its application moves

**An application's component merges unwired.** Its module, its
parameters and its tests land in a pull request of their own, and the
`apps` program does not call it. A merge to `main` is an apply of `apps`
(framework/ci.md §3), and a component no program calls declares
nothing, so the merge changes nothing live. **New rule**, landing in
migration.md §0 and sources-of-truth.md §3, whose sentence "a component
for an application that has not migrated does not merge" it replaces
with "is not wired".

Two properties follow, and they are what make the milestone buildable
ahead of the cluster:

*   **Every component is built and reviewed under mocks** before its
    wave, many at once, each owning its own package and test module
    and the few shared paths its line adds (§10). Nothing about a build
    depends on the cluster being up.
*   **A component receives its census rows as parameters**, as
    style/pulumi.md asks of every component ("A component receives the
    census it acts on"). Its build slice tests it against rows of the
    test's own, and its rows in the censuses arrive with the wiring, in
    the wave that lands it. The build therefore touches no census, and
    no two builds share a file. The exception is a `Port` row whose
    listener or forward `physical` declares ahead of its application:
    `syncthing` and `qbittorrent-peer` stand in `EXPOSURES` from slice
    3, `syncthing`'s hosts held, with `hath` beside them, and
    `stdiscosrv` from slice 16, dialed at `syncapi` through the peer
    row, since the recorded fallback copies the rows a Service's pods
    answer into machine configuration.

### 3.2 Land, verify, cut

An application then moves in two merges and one verification between
them, save hath (§5.4), authelia (§5.2), matrix (§5.3) and seedwatch
(§5.7), which move in three:

1.  **Land.** The legacy application is stopped (§3.5), save authelia,
    which serves until its cut (§5.2), and its data moved (§5, by
    storage kind). The land pull request wires the
    component into the `apps` program and adds its route rows in the
    legacy-held state (§3.3). The application runs on the new cluster;
    its route attaches to the Gateways; no public record and no rewrite
    names it, so the name still resolves where the legacy estate
    publishes it.
2.  **Verify.** The name is requested at the cluster's front door
    directly — `curl --resolve <name>:443:<address>`, at the balancer's
    address for a row on `internet`, and at the VIP of a home Gateway it
    sets. The Gateway matches the route by hostname, and the zone's
    certificate, which the cluster holds for every zone a row names
    (rfc-007 §5.2), answers the handshake, so the request reaches the
    new application exactly as a client's will after the cut. Each wave
    in §5 says what its applications are verified by.
3.  **Cut.** The cut pull request deletes every legacy declaration of
    the name and takes the row out of the legacy-held state, so `apps`
    publishes the record and `dns` the rewrite. The legacy declarations
    are, by kind: the application's block in `legacy.py`; the web
    origin's address, for an apex (§4.5); a `$dnsrewrite` rule on the
    resolvers' declared list for the same name (sources-of-truth.md, row
    R2); and a row of the gateway proxy's
    `conventions.gateway.LEGACY_VHOSTS`, for a name under the retiring
    LAN zone, which `physical` serves until the cut and whose apply
    waits on that stack's reviewer.

**Why two merges.** Verification has to run against what is deployed,
and nothing is deployed until a merge applies it; the cut has to wait
for the verification. One merge cannot do both. **New rule**, landing
in migration.md §0 rule 1 and dns.md §6, whose "three files in one pull
request" becomes the cut's pull request, with the component's wiring
moved to the land's.

**A window's applications land together and cut together.** Stopping
several applications in one window costs one drained apply instead of
several, and the cut's pull request carries every name that verified. An
application that does not verify is left out of the cut, and its land
is reverted on its own (§3.6).

**A home-only application needs no legacy-held state**, whether its new
name is under a public zone for the first time or keeps a legacy block's
name, because it publishes no record to collide. Its row lands
published, and the cut deletes the legacy name's vhost row or block.
Where the resolvers' rule list already rewrites the name (§11.3), the
land deletes that rule, so the row's own rewrite is the only one.

**Nor does a row on `internet` whose legacy record is deleted before its
land**, which is `bt`'s case (§5.7): no record is left to collide with,
so the row lands published, as §3.3's relation requires.

### 3.3 The legacy-held route

**A row may be held by the legacy estate**: the census wraps it in
`Held`. A held row's route attaches to its Gateways, and the row
publishes no record and no rewrite. `served_zones` counts the zones of
a row that takes a certificate, held or not, because verification needs
the zone's certificate, and a `Host` takes none. **New rule**,
landing in dns.md §5.

**A row on `internet` is held exactly while `dns` points its name at
the VPS.** A record points at the VPS when its content is the VPS's
address or its anchor (`legacy.IP_ARCHVPS`, `legacy.ANCHOR_ARCHVPS`),
wherever the `dns` stack declares it: an application block of
`legacy.py`, or the web origin's pair. A home-only row cannot collide
with such a record, since it publishes none, so it lands published and
its cut deletes the record. An `Apex` publishes no record, and has no
held state. The invariant is a relation between
`conventions.routes.EXPOSURES` and those records — a row on `internet`
is held if and only if such a record holds the row's host in one of the
row's zones — and it is held in `tests/test_conventions.py` with the census
invariants, against a census that breaks it in each direction. A land
that forgets the wrapper, or a cut that deletes the record and keeps it,
is red there.

**Derivation was weighed and loses.** Deriving the state from the
records would make the illegal state unwritable, but `apps` would then
read the `dns` stack's record blocks, which makes them a census of two
readers that belongs in `conventions` (style/pulumi.md, "Data"), and
moves the record types with them — for a fact that exists only until the
migration ends. The wrapper is the cheaper statement, and the relation
test makes its one illegal state red.

**The wrapper leaves with the last such record.** It is a
migration-period statement: when nothing in `dns` points at the VPS, the
wrapper and its relation test are deleted together, and no row changes
shape. Its boundary is the class, the branch in `route`, in `port`'s
record and in the rewrite derivation that reads it, and that test.

### 3.4 The record changes hands in one run

A cut deletes the legacy record in `dns` and creates the application's
record in `apps` — or in `k8s-base`, for the monitoring component's
name (§5.5) — at the same name. Two facts force their order:

*   the pinned Cloudflare provider's `DnsRecord` has no option to adopt
    or overwrite a record that exists (`pulumi-cloudflare` 6.22.1, whose
    record arguments carry no such field), so each stack creates and
    deletes its own;
*   Cloudflare refuses a CNAME beside another record of the same name,
    so a create that runs before the delete fails.

**So `up-k8s-base` and `up-apps` each run after `up-dns`, whatever
`up-dns`'s result.** In `deploy.yml`, both name `up-dns` among their
needs; `up-k8s-base` keeps its condition on the `physical` gate, and
`up-apps` its condition on `up-k8s-base`'s success. That is dns.md §1's
order, `physical → dns ∥ k8s-base → apps`, with `k8s-base` now behind
`dns` too. A cut's run then deletes before it creates, and the name is
absent for the time between them. **New rule**, landing in
framework/ci.md §3.

*   **A failed `up-dns` blocks neither stack.** A run in which it failed
    still applies `k8s-base` and `apps`, so a failing `dns` — the stack
    that reaches the LAN — never stops the daily driver, which keeps the
    separation dns.md §3 put there. A slow or hung `up-dns` does delay
    both, by up to its job's bound, and so does its wait on the
    concurrency group it shares with the previews and drift checks that
    join the overlay: that is the cost of the order.
*   **A cut's run can leave a name unpublished.** Where `up-dns` deleted
    the legacy records and `up-k8s-base` then failed, `up-apps` is
    skipped and the cut's names resolve nowhere until a run succeeds. A
    window therefore re-runs the chain until it succeeds before it
    verifies the cut. Where `up-dns` failed before its deletes, the
    create fails on Cloudflare's refusal and the names stay where they
    were; the next run converges.

**Adoption was weighed and loses.** A record kept by `dns` with
`retain_on_delete` and imported by `apps` would change hands with no
gap, but an import is refused unless the declared inputs match the
record as it stands, so retargeting it takes a second apply of `apps`,
and the import needs a record ID the program would have to look up.
The gap it saves is a minute, inside a window in which the application
is already stopped.

### 3.5 Stopping and removing the legacy side

**A legacy application is stopped by a kluster-code change, not by
`kubectl scale`**, save a stop the same step undoes, below.
kluster-code's deploy applies on every merge to its
`main`, so a scale made by hand is undone by the next merge there,
whatever it is about. The stop sets the application's workloads to no
replicas and keeps every claim it holds. It merges at the head of the
window, before the data move. **New rule**, landing in migration.md §0
rule 1.

**The only stop made by hand is undone by the same step.** authelia's
copy (§5.2) takes its legacy server to no replicas with `kubectl scale`,
and back to one once the copy has run. It starts when
kluster-code's deploy workflow has no run queued or in progress
(`gh run list`), and nothing merges to kluster-code's `main` until the
scale back, since a merge there is what starts a deploy: no deploy can
undo the stop while it lasts, and once it ends the server runs as
kluster-code declares it, so no later deploy has anything to undo.
**New rule**, landing in migration.md §0 rule 1.

**A legacy service that other legacy applications depend on stops when
its last legacy consumer has moved**, not with its own successor's
land. Two such services move first:

*   **The mail relay** keeps relaying for the legacy applications that
    send through it — immich and the legacy monitoring — until Wave C's
    head, when both stop. The new relay signs with the same key under
    the same selector, so two relays signing at once is invisible to a
    receiver.
*   **The authentication service** serves beside its successor until
    Wave A1's cut, so no sign-in waits on the move (§5.2). Its legacy
    consumers change over at the cut: the OpenID Connect clients by the
    portal's name, and the forward-auth checks in front of the gated
    legacy fronts — `sync`, `sync-nas`, `dav`, `spool` — by a
    kluster-code change merged once the cut's run has succeeded, which
    points the session check and the HTTP Basic check alike at the new
    service's public authorization endpoints. Two services side by side
    each hold their own sessions, and a check has to ask the one that
    issued the session its request carries: the legacy service until
    the cut, the portal from it. The checks' target is the legacy
    cluster's transitional state; it goes with the last gated legacy
    front, `spool`, at Wave B's cut.

    **A check cannot ask by the name ahead of the cut.** Pointed at the
    public name ahead of it, a check reaches the legacy server through
    the legacy front, whose entry point deletes the `X-Forwarded-*`
    headers of a request from a peer it does not trust (the legacy
    proxy's `forwardedheaders` middleware). That is every request, since
    each arrives from the address of k3s's service load balancer rather
    than the client's (kluster-code's `src/hath/index.ts` records the
    same of hath), so the check would reach the legacy server without
    the request it asks about. Trusting that peer trusts every client's
    forwarded headers, and the legacy checks hand those headers to the
    legacy server (`trustForwardHeader`, beside the legacy proxy setting
    a forwarded host only where a request carries none), so a client would
    choose the host the server judges: a session that passed the
    one-factor rule of `spool` would pass the two-factor rule of `sync`.
    No narrower trust exists, since the load balancer's address is every
    client's. So the checks change over by the change at the cut. Until
    it applies, a session the portal issued is unknown to
    the legacy checks, and a session-gated legacy front sends its holder
    back to the portal. A legacy session still passes, and the Basic
    check answers the same on both, since both servers read the same
    users file.

    **The legacy cluster resolves every name from public resolvers, from
    A1's head on.** The cluster's one DNS server, k3s's `coredns`,
    forwards to the resolvers of the node it runs on, which on
    `aetf-arch-homelab` are the home's; they answer a cut name with a
    home VIP, and the VPS, where the legacy front runs the checks, has
    no route to one. A kluster-code change at A1's head (slice 27) puts
    `forward` to public resolvers in k3s's `coredns-custom` override,
    which k3s's configuration for the server imports ahead of its own
    `forward . /etc/resolv.conf`, and the server evaluates the `forward`
    plugins of a server block in the order they are listed (the plugin's
    manual), so the first answers every name and the second is never
    reached. Its `reload` plugin follows an imported file, so neither
    the server nor the legacy control plane restarts; k3s's
    `resolv-conf` on the node would do the same at the cost of
    restarting the k3s server there, the legacy control plane with it.
    No legacy workload resolves a name only the home's resolvers answer:
    the names kluster-code's workloads and the legacy cluster's objects
    are configured with resolve the same at a public resolver, save two
    that only a comment and a browser's redirect name, and the legacy
    cluster has no `ExternalName` Service (read 2026-12-03, slice 27).
    So after the cut every legacy pod reaches `auth` through Cloudflare,
    as an internet client does, and every name a later cut moves
    resolves for it as it does on the internet. Its rollback is the
    change's revert, which puts the home's resolvers back and so is not
    made while the checks ask the portal. The override goes with the
    legacy cluster; nothing in this repository changes for it.

**It is removed by a second kluster-code change, after its cut has
soaked**: the component goes, and its claims' directories are mapped
or deleted in the retained-volume census storage.md §3.3 asks for. The
removal is part of the next window's head (§10.3), and it is what
releases the application's memory for the next growth (§6.3).

These are kluster-code pull requests, which the operator merges; the
slices of §10 carry them.

### 3.6 Rollback

| Where it fails | The rollback |
| --- | --- |
| Before the land merges | Revert the stop in kluster-code; nothing here changed |
| After the land, before the cut | Release in state every resource the land declared protected, which a revert's `up-apps` cannot delete: a protected claim, a backed claim's restic password and a database's CNPG `Cluster`, each with `mise x -- pulumi state unprotect --stack apps --yes '<urn>'`, its URN read from `mise x -- pulumi stack --stack apps --show-urns`, as the last step before the revert's apply, since an apply of `apps` in between sets the protection again. Then revert the land: `apps` deletes the workload and those resources, and the record or rewrite of a row that landed published goes with them. Then revert the stop. Then hide what the land wrote to the backup bucket, each backed claim's repository and each database's archive, once the apply of the revert has deleted the namespace (cluster/storage.md §5) |
| After the cut | Revert the cut in one merge, so that the row is held again, and its legacy records are back in the same commit, as §3.3's relation requires. Its first run fails in `up-dns`, on Cloudflare's refusal to recreate a record beside the application's, while `up-k8s-base` and `up-apps`, which run whatever that result, delete the application's record. A re-run of the chain then recreates the legacy record, and the move stands where the row above has it. Then go back by that row, whole: release what the land declared protected, revert the land, then the stop, then hide what the land wrote. The cut of a `LEGACY_VHOSTS` row is a change of its own and is reverted before the public names' cut: its revert waits at `physical`'s gate, and Cloudflare refuses nothing |
| After a growth of the worker | The window reversed (§6.4), before the legacy application can start |

Between `apps` deleting its record and the re-run, the name resolves
nowhere; the window re-runs the chain at once. From the re-run until the
stop's revert has applied, the name of a stopped application is at a
legacy side that runs nothing.

**The stop is reverted only once the land's revert has applied.**
Two servers of one application would run at once otherwise, on whatever
the move left in place or carried over whole. immich's two would hold one
library under two databases, and either can delete a file that the other
lists. The release comes after the cut's revert has applied, since every
apply of `apps` until the land is reverted protects those resources
again.

**Where one pull request moved several applications and only some go
back, each revert is cut down to those.** Whole, the cut's would send the
others' names to a legacy side that is stopped, and the stop's would
start their legacy servers beside the new ones. The stop's also starts
the legacy services they depend on (§3.5): legacy immich sends through
the legacy relay.

**Where a way back differs from the table**:

*   An application that was not stopped has no stop to revert. Its
    legacy side served beside the new one from the land on, so reverting
    the cut is its way back, authelia's after the checks' change
    (below), and its land may stay.
*   hath's is §5.4's. Its new client is stopped by hand first, since the
    legacy one may start only once the network has acknowledged that
    shutdown. Before its cut, the land's revert follows the legacy
    client's start. After it, the cut is not reverted, and a change that
    takes hath out of `apps` follows instead.
*   Wave D's keeps this order, and holds qbittorrent and seedwatch at no
    replicas until the land's revert has applied (§5.7).

**authelia has no stop to revert**: its legacy server is stopped only
for its copy, by the step that starts it again (§3.5). After its cut,
the kluster-code change that pointed the legacy forward-auth checks at
the portal is reverted first, so a legacy session passes the gated
legacy fronts again, and then the cut (§5.2).

**Data written to the new application after its cut is not carried
back.** Rule 1's rollback restarts the legacy application on its own
data, which the stop left intact, and that is the rollback's cost for
each application with state; each wave names its own.

**A land retried after a revert backs up to the first land's paths.**
The first land's repositories and archives hold nothing the rollback
restores, since the rollback restarts the legacy application on its own
data. Neither store starts on a path that holds one: restic opens a
repository only under the password that initialized it, which the revert
deleted, and barman archives a new cluster only where no archive is
listed. So the rollback hides every prefix the land wrote, and the retry
initializes the same paths (§4.2, §4.3). A hide is how the bucket deletes
(storage.md §4), so the first land's backups stay stored until its
lifecycle rule purges them.

--------------------------------------------------------------------------------

## 4. The shared shapes

Each shape is designed once and built in its own slice before any
application uses it. Placement on the application base or in
`kluster.lib.k8s` follows rfc-007 §9.1: what one stack calls lives with
the base, what two call lives in the library.

### 4.1 Exposure

**What each application needs, asked from scratch.** The question put to
each application is how it would be reached if it were added to this
cluster today. The answer is an intention, so it is read from what the
estate declares: kluster-code's hosts, gates, Services and comments, and
the canon. **A reading supplies evidence for an intention and never
decides one**, since it is one point in time and not the design behind
it. Where a reading contradicts a declaration, the declaration stands
and the contradiction is reported (§4.7, §11.3). **New rule**, landing
in rfc.md §2.

| Application | What the code declares | Reach |
| --- | --- | --- |
| authelia | the portal at `auth` | internet and LAN, as ruled (Aetf/kluster-ops#78) |
| splitpro | `split`, signing in through Authelia itself | internet |
| matrix | `matrix`, delegated on 443 by the blog's `.well-known` | internet |
| the WebDAV server | `dav`, with `enableBasicAuth` | internet, Basic gate |
| the discovery server | `syncapi` in `passthroughHosts`, and `https://syncapi…` in syncthing's configuration | raw port, internet and LAN |
| syncthing's peer port | an `internet` Service on one instance, a `homelan` one "reachable on its home-LAN and ZeroTier IPs" on the other, and two names published direct | raw port, internet and LAN |
| syncthing's interface | `sync` and `sync-nas`, one per instance, each with `enableAuth` | internet, session gate, at `sync` alone as ruled |
| Home Assistant | `haos`, with no gate since it has its own authentication; a machine outside the cluster by design (architecture.md §6.8) | internet and media, as ruled (§11.4), through a relay on the worker |
| immich | `photos`, and a `homelan` Service so that a home client never takes the cloud path | internet direct, and LAN |
| jellyfin | `tube`; a `homelan` Service with auto-discovery; `media-gw`, in the canon, for the televisions | internet, media, and discovery heard on the home segments |
| Grafana | `mon`, a public row (rfc-007 §7.4), and among the `lan` Gateway's interfaces (architecture.md §3.4) | internet and LAN |
| qbittorrent | the public entrance behind the gate, and the LAN rewrite (workloads.md §4) | internet gated, and LAN |
| hath | an `internet` Service at its own address | raw port, dedicated |
| golinks | "LAN-only via the UDM caddy", typed as `go/<name>` | LAN, bare name |
| spoolman | `spool` with `enableAuth`, and a LAN Service "without auth and proxy for printers to connect directly" | internet gated, and media |
| seedwatch | its interface, on the host | LAN |
| shoko | a `homelan` Service and no ingress | LAN |
| emailproxy | "LAN-only service; no ingress, no auth -- IMAP straight from HA" | raw port, LAN |
| the UPS card | `ups` in `LEGACY_VHOSTS`, a LAN appliance on a certificate of its own, which physical/gateway.md §1.5 leaves on the gateway's proxy (§8) | LAN, through a relay on the worker |
| thread-dashboard | `thread` in `LEGACY_VHOSTS`; a service of the host, as ruled (§11.4) | LAN, through a relay on the worker |
| the blog and the doors | the static sites' public names | internet |

**Most of what a port of the legacy estate would carry goes**, and §4.7
lists each with what it costs. What is left is small enough to state as
one type.

**An application has one `Exposure`, and it has two dimensions.**
architecture.md §3.6 says that deploying an application answers two
questions, which pool and HTTP or not, and the declaration is those two
questions. *Which Gateway* is three peers, `internet`, `lan` and
`media`, the same fields on every row where they mean something. *How*
is the row's type: `Route`, `Passthrough` and `PortRedirect` go through a
Gateway's proxy, by name, and `Port` is raw, at a Gateway's address. Setting a
field chooses that Gateway, and the field's type carries what only that
Gateway and that way of reaching it mean, so a combination that means
nothing cannot be written. This replaces the enumeration of the same
name, one field over a cross-product of independent concerns. **New
rule**, landing in dns.md §5 and style/pulumi.md ("Data"), replacing
rfc-003 §6's "one field rather than two flags".

```python
class Gate(Enum):  # what the ExternalAuth filter asks Authelia for
    SESSION = ...  # the portal's session
    BASIC = ...  # HTTP Basic, for a client that cannot follow a redirect


@dataclass(frozen=True)
class Proxied:  # on `internet`: behind the proxy
    gate: Gate | None = None


@dataclass(frozen=True)
class Direct:  # on `internet`: published past the proxy, and why
    reason: str


@dataclass(frozen=True)
class Rewrite: ...  # on `lan` or `media`: the rewrite to that Gateway's VIP


@dataclass(frozen=True)
class Bare: ...  # on `lan`: the same, and the bare label redirects


@dataclass(frozen=True)
class Route:  # HTTPS by name, on the Gateways it sets
    host: str
    internet: Proxied | Direct | None = None
    lan: Rewrite | Bare | None = None
    media: Rewrite | None = None
    zones: tuple[str, ...] = PRIMARY_ONLY


@dataclass(frozen=True)
class Passthrough:  # TLS the pod terminates, on 443, by name
    host: str
    internet: Direct | None = None
    lan: Rewrite | None = None
    media: Rewrite | None = None


@dataclass(frozen=True)
class PortRedirect:  # HTTPS by name in the primary, a 308 to a raw port at the name
    host: str
    port: int
    internet: Direct | None = None
    lan: Rewrite | None = None
    media: Rewrite | None = None


@dataclass(frozen=True)
class Apex:  # a website's apex, on `internet`; `dns` holds its address
    zones: tuple[str, ...]


@dataclass(frozen=True)
class Host:  # a name a raw port is dialed at, published direct
    label: str


@dataclass(frozen=True)
class Held[T: (Route, Passthrough, PortRedirect, Host)]:  # the legacy estate holds it
    row: T


@dataclass(frozen=True)
class Balancer:  # `internet` at the balancer
    hosts: tuple[Host | Held[Host], ...] = ()


@dataclass(frozen=True)
class Dedicated: ...  # `internet` at the dedicated node's address


@dataclass(frozen=True)
class SiteForward: ...  # `internet` through the home site's forward


@dataclass(frozen=True)
class Vip:  # `lan` or `media` at that Gateway's VIP
    host: str


@dataclass(frozen=True)
class Heard:  # `lan` or `media`: found by a packet that stays on its segment
    group: IPv4Address | None = None  # a multicast group; none is the broadcast


@dataclass(frozen=True)
class Port:  # a raw port, at the addresses of the Gateways it sets
    name: str
    port: int
    transports: Transports
    internet: Balancer | Dedicated | SiteForward | None = None
    lan: Vip | Heard | None = None
    media: Vip | Heard | None = None


@dataclass(frozen=True)
class Device:  # a machine at home answers, in place of pods
    address: IPv4Address
    port: int
    self_signed: bool = False  # it serves TLS on a certificate of its own


@dataclass(frozen=True)
class Exposure:  # how one application is reached
    routes: tuple[
        Route | Passthrough | PortRedirect | Apex | Held[Route] | Held[Passthrough] | Held[PortRedirect], ...
    ] = ()
    ports: tuple[Port, ...] = ()
    device: Device | None = None
```

> **Updated:** 2026-12-23. `gate` is a field of `Route`, `None` for no
> gate, and `Proxied` has no field: whether a name is gated is independent
> of how it is published ([declarative/dns.md](../declarative/dns.md) §5).

`PROXIED`, `REWRITE` and `BARE` are the plain values. `EXPOSURES` in
`conventions.routes` maps each application to its `Exposure` and is the
census; the rows `dns`, `physical` and `k8s-base` read derive from it. A
component makes one call, `expose(exposure)`. `Held` wraps a `Route`, a
`Passthrough`, a `PortRedirect` or a `Host` while the legacy estate holds the
name (§3.3),
so the migration's state is a wrapper the census sheds rather than a
field every row carries; a VIP's host that a held row shares publishes
no rewrite until the row does. `Device` and `Heard` name the two ends a
path may have that the cluster does not reach by itself, an answerer
that is no pod and a client that never dials, and each is served by a
relay its row derives (below).

**What can no longer be written**, each of which a census test or a
review would have had to catch:

*   a reason for publishing direct on a row that is not on `internet`:
    `Direct` is a value of that field alone;
*   a gate on a home Gateway, on a name the pod terminates, or on a raw
    port: it is a field of `Proxied`, which only `Route.internet` takes.
    No row wants a gate on a direct name, so `Direct` has none;

    > **Updated:** 2026-12-23. `gate` is a field of `Route`, so a name
    > published `Direct` takes one as a `Proxied` name does: the filter asks
    > the portal whichever way a request reached the Gateway. A gate on a
    > `Route` that is not on `internet` is refused where the row is
    > constructed ([declarative/dns.md](../declarative/dns.md) §5).

*   a bare name on a row not on `lan`, or on a passthrough, which holds
    no request to redirect: `Bare` is a value of `Route.lan` alone. The
    IoT VLAN reaches 443 alone, so a redirect on port 80 is no use on
    `media`;
*   a raw port behind the proxy: `Port.internet` takes a front, and a
    front has no edge;
*   a front on the wrong Gateway: each field takes its own types;
*   a device relay with no row, or a row whose relay is declared
    somewhere else: a device is a field of its `Exposure` and a heard
    side a value of its `Port`. A device relay is built from its field
    alone, and the host's unit for a heard side copies its row (§4.1);
*   a heard side on `internet`, where no client is on a segment of the
    cluster's: `Heard` is a value of the home fields alone;
*   one Gateway twice on a row: it is one field;
*   an apex on a home Gateway, with a gate or with a reason: `Apex` has
    none of them;
*   a Gateway answering on the dedicated address, which a census test
    holds today: the Gateways' own ports leave the census for
    `GATEWAY_PORTS`, always on the balancer, and `Answerer` goes.

**What a type cannot say is refused where it is constructed**, so the
module does not load: a row with no Gateway set, and an `Exposure` with
nothing in it; `lan` and `media` on one row, since a host has one
rewrite and the media VIP already answers every home VLAN the LAN VIP
does; two `Route`s in one `Exposure`, one on `internet` alone and one on
a home Gateway alone, held or not, which is one service under two
names; a device beside anything but `Route`s, held or not, since its
relay forwards to one port; a heard side on a row that is not UDP alone, since a
packet is what is heard; a `PortRedirect` whose port is no TCP `Port` of its
`Exposure` that serves every Gateway the redirect sets at the redirect's
host, at the balancer for `internet` and at a `Vip` of that host for a
home side, since the redirect would send its client to an address that
does not serve the port; an empty
reason, an empty zone set, and a host that is empty or `@`.

What is a relation between rows stays a census invariant: known zones; a
port claimed once on a front, `GATEWAY_PORTS` counted on every front
they answer; an `Apex` zone holding its address record; §3.3's relation;
and **one host, one answer**: rows that share a host, as `syncapi` does
across the peer port, the discovery server's port and its redirect, publish one
record and one rewrite, and agree on both: a `Host` shares its record
only with a row whose `internet` is `Direct`, since a proxied record
would hide the raw port; every home side on the name answers at one
VIP; and two rows by name on one host are refused.

**A service reachable from home and from outside has one name.** Outside
it resolves to the public address, at home the rewrite resolves the same
name to a VIP where the row sets a home Gateway, and a client never sees
the difference, which is what a rewrite is for. A row on `internet`
alone takes the public path at home under the same name. A `Route` has
one `host`, and its Gateways are fields of that row, so one name is what
a row says by default; a second takes a second row, and the constructor
refuses the pair in one `Exposure`. **New rule**, landing in dns.md §5,
beside dns.md §4's retirement of the `lan.ucw.phd` zone.

The certificate follows from rfc-007 §5.2: every Gateway has an HTTPS
listener per served zone with that zone's one wildcard certificate, held
in the Gateways' namespace, so `internet-gw`, `lan-gw` and `media-gw`
present the same valid certificate for the name. A client outside a
proxied row sees Cloudflare's certificate for the same name, and a
passthrough's is the pod's own at either Gateway.

`sync` and `dav` stay on `internet` alone though they run at home, because
their gate is all that guards them and the home has none: a device at
home takes the cloud path to each.

> **Updated:** 2026-12-30. A gate stands on a row's home side too, as the
> note on the gate below records. Neither row has a home side, and the
> home having no gate is no longer what keeps one off.

**A name with no public side needs a service that is home-only by
intention.** Each of these is, by what the code declares: `go` and
`imap`, each "LAN-only"; `shoko` and seedwatch, which have a LAN address
and no ingress; and `ups` and `thread`, which the gateway's proxy serves
to the home alone. Each has one name under the primary zone and no
public record. No row keeps a `lan.ucw.phd` name, and §4.7 lists what holds one.

**Home Assistant reaches every VIP, by its own address.** Its integrations
are how the home automates what these applications do, so its reach is
a requirement of the design, not a cost of a row. The census states it
once: on the pair rule 1 sits on, ahead of the drops, `SiteFirewall` gains
an allow to the whole `lan` pool on every protocol, for each family. Its
source is a group pair of one address each, since `Policy.source` names
groups, from `conventions.site.HOME_ASSISTANT`. The operator reads both
addresses ahead of slice 3, and a DHCP reservation and a stable ULA hold
them, or the allow fails silently. It covers `lan`, `media` and any VIP,
raw or proxied. A node's own address stays behind rule 4's drop, since
nothing answers a client there. `Exposure` carries none of it: no row
names a client, so a row on a home Gateway is reachable from Home
Assistant on the day it lands. **New rule**, landing in gateway.md §4.2
and §4.3 and architecture.md §3.4.

**A gate belongs to `internet`, since the home has none.** The legacy
LAN vhosts carry no gate, and spoolman's comment asks for a home path
without one. So `bt` is gated from the internet and not from the home.
That narrows cluster-infra.md §2's list of applications behind the gate
to their `internet` row. `route` emits one `HTTPRoute` per Gateway the
row sets.

> **Updated:** 2026-12-30. A gate stands on every Gateway its row is on, at
> home too, and a home side that stays open says why in the row, by the
> value `Ungated`. With the gate on `internet` alone, a home side nobody
> had to answer for was open to every device at home and to every pod of
> the cluster, and `bt`'s interface can run a program. `spool`'s stays open
> for the printer, which has no account, and `bt`'s until the gate admits
> the applications that dial it. A row at home alone may have a gate
> ([declarative/dns.md](../declarative/dns.md) §5).

**A gate is declared on the row, not at the call**, so the census says
which names are gated. Three route details stay in the component that
owns them, because no second program reads them: the delegation's header
on the blog's apex, the canary's protected path on the portal's name,
and the alert read route on `mon`. Each is a rule of its component's own
beside what `route` emits.

**By proxy and raw stay two types.** A `Route` is host-routed: it shares
the Gateways, takes a wildcard certificate and has no port. A `Port` is
port-addressed: it has a Service of its own for each Gateway it sets, no
hostname on the wire and no certificate. Forcing them into one record
would make each field optional on the other kind, which is the state
this section removes. `public_port` and the LAN port, by contrast, are
one shape: the `port` helper takes the row, and its fields decide the
rest.

**Every consequence but the apex's record derives from the row**, one
cell for each way of being reached on each Gateway:

| How | `internet` | `lan` | `media` |
| --- | --- | --- | --- |
| A `Route` | `internet-gw`, on the zone's wildcard listener; the zone's certificate; a CNAME to the cluster anchor per zone, proxied or direct; its gate | `lan-gw`, on the zone's wildcard listener; the zone's certificate; a rewrite at the LAN VIP per zone, and the bare label if asked | the same on `media-gw`, at the media VIP |
| A `Passthrough` | a TLS passthrough listener on 443 on `internet-gw`, for the host, with a `TLSRoute`; a direct CNAME to the anchor; no certificate | the same on `lan-gw`, with a rewrite at the LAN VIP | the same on `media-gw`, with a rewrite at the media VIP |
| A `PortRedirect` | `internet-gw`, on the primary's wildcard listener, one `HTTPRoute` whose one rule is a `308` to the same name at the row's port, with no backend and no gate; a direct CNAME to the anchor | the same on `lan-gw`, with a rewrite at the LAN VIP | the same on `media-gw`, with a rewrite at the media VIP |
| An `Apex` | an HTTPS listener per zone; its certificate zones; `dns`'s web origin, written in its block and held to the row by an invariant | none | none |
| A `Port` | a LoadBalancer Service: for `Balancer`, on the cloud nodes and the balancer's two addresses, requiring both families, with one listener per family and a direct CNAME per `Host`; for `Dedicated`, on the dedicated node's address; for `SiteForward`, on the worker's, with the forward and the pinhole | a Service at the LAN VIP, under `lan-gw`'s sharing key, and a rewrite for its host; a heard side has the Service, no host and no rewrite, and its heard relay | the same at the media VIP, under `media-gw`'s |

A `Device` changes none of these cells. It changes what answers behind
them: the routes' Service selects the device's relay, where an
application's selects its pods.

**A `Port` also emits its own allow**, a network policy admitting `world`
on its port and transports, on any Gateway. The base's default-deny
admits the `ingress` entity and nothing else from outside the namespace
(rfc-007 §9.1), which is right for a row a Gateway's Envoy forwards and
drops every client of a raw one. That sentence of rfc-007 changes with
it.

**The worked table is the proof that it fits.** The real rows, as ruled
(§11.4):

| Application | By proxy | Raw |
| --- | --- | --- |
| authelia | `Route('auth', internet=PROXIED, lan=REWRITE)` | |
| splitpro | `Route('split', internet=PROXIED)` | |
| matrix | `Route('matrix', internet=PROXIED)` | |
| the WebDAV server | `Route('dav', internet=Proxied(BASIC))` | |
| Grafana | `Route('mon', internet=PROXIED, lan=REWRITE)` | |
| Home Assistant | `Route('haos', internet=PROXIED, media=REWRITE)`, on `Device(HOME_ASSISTANT, 8123)` | |
| the UPS card | `Route('ups', lan=REWRITE)`, on `Device(UPS_CARD, 443, self_signed=True)` | |
| thread-dashboard | `Route('thread', lan=REWRITE)`, on `Device(HOST_LEG, 8480)` | |
| the blog | `Apex(WEB_ZONES)`, `Route('www', internet=PROXIED, zones=WEB_ZONES)` | |
| the doors | `Apex(('jiahui.love',))`, `Route('game', internet=PROXIED, zones=COHOST)`, `Route('games', internet=PROXIED, zones=COHOST)` | |
| immich | `Route('photos', internet=Direct('uploads over the 100 MB proxy limit'), lan=REWRITE, answers=Answers.HELD_OPEN)` | |
| jellyfin | `Route('tube', internet=PROXIED, media=REWRITE, answers=Answers.HELD_OPEN)` | `Port('jellyfin-discovery', 7359, UDP, media=Heard())` |
| qbittorrent | `Route('bt', internet=Proxied(SESSION), lan=REWRITE)` | `Port('qbittorrent-peer', 53363, TCP_AND_UDP, internet=SiteForward())` |
| syncthing | `Route('sync', internet=Proxied(SESSION))` | `Port('syncthing', 22000, TCP_AND_UDP, internet=Balancer(), lan=Vip('syncapi'))` |
| the discovery server | `PortRedirect('syncapi', 8443, internet=Direct('raw ports'), lan=REWRITE)` | `Port('stdiscosrv', 8443, TCP, internet=Balancer(), lan=Vip('syncapi'))` |
| spoolman | `Route('spool', internet=Proxied(SESSION), media=REWRITE)` | |
| seedwatch | `Route('seedwatch', lan=REWRITE)` | |
| golinks | `Route('go', lan=BARE)` | |
| shoko | `Route('shoko', lan=REWRITE)` | |
| hath | | `Port('hath', 60011, TCP, internet=Dedicated())` |
| emailproxy | | `Port('imap', 1993, TCP, lan=Vip('imap'))` |

> **Updated:** 2026-12-23. A row states its gate beside `internet`:
> `Route('dav', internet=PROXIED, gate=BASIC)`, and `gate=SESSION` on
> `bt`, `sync` and `spool`, since `Proxied` has no field
> ([declarative/dns.md](../declarative/dns.md) §5).

Two things the rows need of the platform:

*   **A raw home port shares its Gateway's VIP.** `imap` and `syncthing`
    take the LAN VIP beside `lan-gw`, and `jellyfin-discovery` the media
    VIP beside `media-gw`, under the sharing annotations `internet-gw`
    already carries (rfc-007 §4.4), so no address is added: ports tell
    the Services apart. Both Gateways' Services gain them, and a raw
    Service takes `Cluster`. A raw port on `media` is for the home VLANs
    that reach the pool beyond 443; the IoT VLAN reaches 443 alone (rule
    1). A heard port needs no rule at the gateway: a client on
    the IoT VLAN is answered by the heard relay, from the host's
    address on that segment, and what crosses to the VIP comes from the
    host's address on the Default LAN. rfc-007 §4.4's sentence that each
    `lan` VIP is held by one Service changes with it.
*   **`SiteForward` needs an address to land on.** The gateway's forward
    and pinhole end at the worker's own address, which is the address
    qbittorrent's outbound traffic wears, and no Service may hold a host
    port. So `k8s-base` gains a third pool holding the worker's IPv4 and
    GUA, of the kind the `internet` pool's node addresses already are,
    and the peer Service asks for it: the IPv4 from `conventions`, and
    the GUA from a new `physical` output of the `workerGua` it already
    reads. `QBITTORRENT_PEER_PORT` becomes the row's, and `SiteFirewall`
    reads the port from it.

    > **Updated:** 2026-12-29. The static `worker` pool holds the
    > worker's IPv4 address alone (`192.168.70.10/32`), while
    > `worker-gua-sync` maintains `CiliumLoadBalancerIPPool/worker-v6`
    > and Server-Side Apply address bindings on `Gateway/wan-gw` and
    > `SiteForward` Services live from the worker's host interface over
    > `AF_NETLINK`; `physical` exports `delegated_prefix` alone rather
    > than a worker GUA output
    > ([declarative/cluster-infra.md](../declarative/cluster-infra.md)
    > §2).

**`physical` still declares the firewall; only the source of its ports
moves.** `SiteFirewall` stays that stack's, and its rows stay its rows.
The peer forward and pinhole read the port from the census instead of a
constant. Rule 1 stands as it is, and Home Assistant's allow is a row of
the pair, whose place is its position in `CENSUS`, as for every row.

**The discovery server is a raw port on 8443.** It terminates its own
TLS because it reads each client's certificate, so no proxy may end that
TLS. kluster-code declares a passthrough listener for its one hostname
on the legacy cluster's Gateway, whose implementation carries it. On
Cilium's, beside the zone's HTTPS wildcard listener on 443, Cilium drops
both listeners when their names intersect (architecture.md §6.7), so no
Gateway carries it
([Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
A raw port on 443 is unavailable, since the Gateways hold it. So the
server's row is a `Port` of its own on 8443, at the balancer and at the
LAN VIP. Its balancer front publishes no host: it is dialed at
`syncapi`, which the discovery server's `PortRedirect` (below)
publishes and both its own home side and the peer port share. The NAS
instance names the server as `https://syncapi.<primary>:8443/`, which
its component renders.

**A client that names a raw HTTPS port's server with no port is
answered on 443, by name, with a redirect to that port.** **New rule**,
landing in dns.md §5. syncthing's configuration on every other device
names the discovery server as `https://syncapi.<primary>` with no port,
so the server's exposure carries a `PortRedirect` beside its `Port`, held
while `syncapi` is: on each Gateway it sets, a `308` to the same name at
8443, path and query kept. TLS on 443 ends at the Gateway on the zone's
wildcard certificate, and the device presents its certificate on the
8443 leg alone, where the server asks for it. The discovery client is a
plain Go `http.Client`, which follows a `308` with its method and its
body, so an announcement's `POST` arrives intact; that reading of
syncthing's source is **unproven live**, and §5.3 verifies it. No
device is re-entered at the cut. The Gateway reads, on that leg, the
announcements' addresses and the lookups' device IDs, which is the
Envoy that already terminates every other name.

The row is a removable layer: it stands in for the `Passthrough` that
Cilium cannot serve beside the wildcard. When the pinned Cilium serves
an exact passthrough beside a wildcard on one port (cilium/cilium#48092,
after the Gateway API's
[multiplexing proposal](https://github.com/kubernetes-sigs/gateway-api/issues/4271)),
the row becomes
`Passthrough('syncapi', internet=Direct(…), lan=REWRITE)`, the 8443
port goes with its listener, and no device changes. No test reads what
Cilium accepts, so the condition is a comment on the Cilium pin in
`Pulumi.yaml`, read at each bump of Cilium, which travels alone.

Behind `Cluster`, the discovery server sees the client's address only
when the balancer hands the connection to the node it runs on, the
forwarding node's address otherwise, and at the LAN VIP the worker's.

**The balancer's peer port reaches syncthing on the worker.** There is
no cloud replica: its only role was an always-reachable port for roaming
devices, every device holds its own copy, and the NAS holds the full set.
A roaming device's sync therefore crosses the cloud's metered egress,
which architecture.md §3.5 keeps bulk transfers off: it sits inside the
10 TB allowance, by the operator's ruling. The path needs one thing of
its own, the allow above, and each part of it was read:

*   **The datapath.** Under `Cluster`, a cloud node that takes the
    connection translates it and forwards it through the tunnel to the
    worker's pod, on TCP and UDP alike, which is what any raw `Balancer`
    row already did for a pod on another cloud node. It carries the
    `world` identity through the tunnel so that policy still applies
    (Cilium's `bpf/lib/nodeport.h`, v1.20.1), which is what the allow
    answers.
*   **The source.** The pod sees a cloud node's address, not the
    client's. A device is authenticated by its certificate, so nothing
    depends on it. The address decides only whether a connection counts
    as LAN, and here it never does.
*   **The MTU.** A pod's device MTU is KubeSpan's 1420 and its route MTU
    is 1370, and the path holds on every segment, as the next paragraph
    sets out.
*   **The health check.** The balancer probes the port over TCP on each
    cloud node, each probe reaching the pod. With the worker down, all
    three fail, and only this row's backend set goes unhealthy.
*   **The hairpin.** Every node answers the balancer's address for a
    census port (rfc-007 §4.4), and nothing here needs it: no workload
    dials this port.

**The MTU holds across the path, and ICMP is a fallback in two places
only.** TCP inside the tunnel needs no discovery at all, and the UDP
transport reads no ICMP anywhere.

| Segment | TCP | UDP |
| --- | --- | --- |
| Client to balancer | The client's own discovery, as on any path | 1280 bytes to start, then probes up to 1452, each acknowledged or lost |
| Into the tunnel, on a cloud node | The route MTU sets the segment size the pod advertises, 1330 bytes on IPv4 and 1310 on IPv6, so nothing can exceed 1420 | Above 1370 the `vxlan` packet's outer header has DF clear, and the kernel fragments it |
| KubeSpan's own packets | On IPv4, DF is clear and routers fragment. On IPv6, a link under 1500 needs a packet-too-big, which the subnet's list, Talos's rule for related traffic and the gateway's return policy each admit | The same |
| The pod sending | The route MTU caps it | Its device MTU caps it, and a send over that is a lost probe |
| Balancer to client | A link smaller than either end advertises sends its ICMP to the balancer's address, and no backend receives it | A lost probe |

**The last row is a black hole by design, and it is bounded.** Oracle
documents no relay of an ICMP error to a backend, and says of the
protocol only that a public balancer does not support it; were one
delivered, Cilium would hand it to the host, which holds no socket for
this flow. So the pod's sends stall until Linux's own detection, which
Cilium's `packetizationLayerPMTUDMode: blackhole` turns on in each pod:
after about 3 seconds the segment size falls to 1024 bytes and probes
upward. That mode is a chart default the repository never names, so
`chart_values()` states it, with a test (slice 4). A client whose own
link is the small one is not this case, since the segment size it
advertised already says so. The UDP transport settles near 1420, above
the route MTU, so a full-size packet crosses the tunnel in two pieces,
which costs rate and not delivery; syncthing ranks TCP above it on a WAN
address.

**The second place is the one failure with no bound.** KubeSpan over an
IPv6 path whose underlay is under 1500 needs its packet-too-big, and if
that is lost, full-size packets vanish in that direction while small
ones pass, so the peer still looks up. An IPv4 path has no such
dependency. The home uplink's MTU is in no document, so the bring-up
reads it. Below 1500, `KUBESPAN_MTU` becomes the uplink's less 80, 1412
on PPPoE, one constant with a pod route of 1362; restricting KubeSpan's
endpoints to IPv4 is the alternative. **Unproven live**, as is whether
the balancer relays ICMP errors, which Oracle's pages leave open.

**A clamp cannot fix either, and a lower pod MTU is not worth it.**
Cilium's datapath redirects this flow past `netfilter`, so no host rule
sees its TCP, and a clamp would hold back only the client. A pod MTU
low enough to rule out the last row costs about 6.5% of the payload of
all pod traffic, for a stall that recovers in seconds.

**A device at home stays at home.** The legacy NAS instance's port is
declared "reachable on its home-LAN and ZeroTier IPs", and the row keeps
that home path: with `Vip('syncapi')` on the peer row and on the
discovery server's, `syncapi` resolves at home to the LAN VIP on 8443
and on 22000 alike, so a device at home reaches the instance over the
LAN and not through the balancer. The overlay takes the public path, as
dns.md §4 says of every name.

**The data port's name is `syncapi`, on the raw row.** `Balancer` carries
the hosts a raw port publishes, and neither front on `syncapi` publishes
one: both are dialed at the name their home sides share, whose record
is the discovery server's `PortRedirect`. The name is cut with that server
(§5.3), so the record is the row of the exposure the cut moves, and
once every `Held` is taken off one exposure still publishes it. It is
the name the XPS dials the
VPS's device at, as `tcp://syncapi.unlimited-code.works:22000` and its
`quic://` twin. `btsync.unlimitedcodeworks.xyz`, the older name for the
same ports, goes as ruled (§4.7).

**A device with `dynamic` has to be told that name, and that leans on
upstream's behavior.** Behind its raw port, the discovery server sees
the client's address only on some connections and a node's on the rest
(above), so no address it saw can be relied on, and a wildcard
announcement resolves to nothing useful. So syncthing's `listenAddress`
adds `tcp://syncapi.<primary>:22000` and its `quic://` twin. Such an
address cannot bind, which is logged each minute, and is announced all
the same: at the pinned release a listener stays on the list
`WANAddresses` reads even if it never bound, and the discovery server
keeps a hostname as it is. A device with `dynamic` for this instance
then needs no change. That is read from the source and not documented,
so §5.3 checks it on both sides of the cut, and its fallback is a static
address on each roaming device, not a rollback. **Unproven live**, as is
UDP through the balancer, which the bring-up's gate tries with a scratch
Service on the worker.

**Home Assistant is not a workload, and a cloud node cannot reach it.**
Every other public name is a workload in the cluster. Home Assistant is
deliberately not one: home automation has to keep working when the
cluster is down (architecture.md §6.8), and it holds the home's radios,
so it is a machine on the host, on the IoT VLAN. A request through
`internet-gw` reaches a cloud node's Envoy, which dials its backend
itself, and a cloud node has no route to a home VLAN
(physical/homelab-host.md §5). What can close that gap, from design and
source at the pinned Cilium and Talos:

| Design | Possible | What it adds to a node | What it couples the name to |
| --- | --- | --- | --- |
| Home VLANs advertised to the cloud nodes: UDM peering, KubeSpan's networks, Cilium | No. The UDM announces no VLAN and imports the pool alone, and Cilium's BGP installs no route. KubeSpan's peers carry pod ranges and node addresses, with no field for a CIDR. In tunnel mode nothing puts a CIDR behind a node, and Egress Gateway selects pods and needs BPF masquerading | Nothing | Nothing |
| A second WireGuard link or OCI's VPN to the home | Yes, with a return route on the UDM, since Talos has no NAT | L3 from every cloud pod without an egress policy into the home VLANs | The cluster and the worker |
| Envoy's path pinned to the worker | No. Traffic stays on the receiving node's Envoy, a connect to a Gateway's address is answered locally, and the balancer's backends are cloud instances | Nothing | Nothing |
| A relay pod on the worker | Yes | One pod, with no host, gateway or list change | The balancer, a cloud node, KubeSpan, the worker and the cluster |
| Cloud nodes on the overlay | Yes, by an extension, which is legacy's shape | A daemon and an identity on each public control plane, and routes to every home subnet | The cluster and ZeroTier Central |
| Home Assistant's own Cloudflare Tunnel | Yes, outbound only | Nothing. On Home Assistant, a community add-on with Supervisor access, and a token | Home Assistant, the uplink and Cloudflare, which already fronts the name |

**So `haos` takes the relay, as ruled (§11.4).** Routing is the wrong
tool: where it is possible at all, it gives public-facing nodes reach
into the home to serve one name. The relay itself changes nothing at
the gateway or in the cloud's lists, holds no credential and is declared
in one stack; outside the stack its one change is Home Assistant's list
of trusted proxies (below). Home Assistant's own tunnel is rejected: it
would be a third tunnelling mechanism beside KubeSpan and the overlay,
which the operator declined. The name depends on the cluster, as it
depends on the legacy cluster today, and Home Assistant itself runs on
with the cluster down (architecture.md §6.8), reached then at its own
address from the home and at its overlay address from away.

**`haos` is one case of a wider thing.** In several places the estate
hands traffic on to an end the cluster's data plane does not reach by
itself. By what each does, whatever it is called where it stands:

| What is handed on | The end out of reach | What carries it today |
| --- | --- | --- |
| Requests for `haos` | Home Assistant, on the IoT VLAN | The legacy ingress, whose nodes are overlay members |
| Requests for the UPS card's name | The card's own HTTPS on the Default LAN, on a certificate it signed itself | A vhost of the gateway's proxy, a row of `LEGACY_VHOSTS` |
| Requests for `thread` | thread-dashboard, a process of the host | A vhost of the gateway's proxy, a row of `LEGACY_VHOSTS` |
| workloads.md §4's LAN-device backend | A machine at home, behind a Service with no selector | Nothing: it is a design |
| Jellyfin's discovery, a broadcast on UDP 7359 | A client on a home segment | A unit on the host, running `socat` |
| A later DLNA's search, a multicast on UDP 1900 | A renderer on a home segment | Nothing (§4.7) |

These are two gaps, and every row is one of them.

*   **An answerer that is no pod.** A Gateway's Envoy dials a Service
    from the node the request arrived at. A machine at home is no
    Service's endpoint, and it is on a network a cloud node has no route
    to.
*   **A client that never dials.** It finds its server by a packet to
    its segment's broadcast address or to a multicast group, which no
    router carries off the segment, and no pod is on a home segment.

What crosses neither gap stays as it is declared today:

*   **The gateway's own names**, its console and its resolvers. Their
    upstreams run on the gateway beside its proxy, so nothing is out of
    reach, and the home needs them with the cluster down, which a name
    served by the cluster cannot give. They stay declared vhosts
    (physical/gateway.md §1). This is the one place a second proxy
    answers a name, and that requirement is why.
*   **A sender with a route of its own**: Alertmanager on the worker
    posting to Home Assistant's address, and the worker mounting the
    host's export.
*   **The forwards a row already states**: `SiteForward` and the
    balancer are values of a `Port`.
*   **The controller's reflection of multicast DNS**, which is a setting
    of the site's networks and is declared with them.
*   **The host's `samsung-tv` relay**, between Home Assistant and a
    television on the Default LAN. Neither end is the cluster's, so no
    `Exposure` could state it, and it stays host plumbing (nodes.md
    §4.1).

**One rule declares both gaps: an end the data plane does not reach is a
value on the field that names that end.** An answerer is the `device` of
its `Exposure`, and a client that never dials is `Heard` on a home field
of its `Port`. Nothing else is written, because the rest derives. A
device's relay backs every `Route` of its `Exposure`. A heard side's
relay listens on the row's port on each home segment its Gateway
answers, joined to the row's group where it names one, and sends each
packet as a unicast to the row's Service at that Gateway's VIP. A
record of its own for a relay, with an end to listen at and an end to
forward to, would restate what the row says and leave half its fields
unused by each kind, the reason `Route` and `Port` stay two types
(below). **New rule**, landing in workloads.md §4 in place of its
selectorless backend.

**One implementation serves both: `socat`.** What each candidate can do,
from its manual or its source:

| Candidate | An answerer that is no pod | A client that never dials | Verdict |
| --- | --- | --- | --- |
| `socat`, one binary | Yes. A TCP listener forwards each connection to the device, and its `OPENSSL` address with `verify=0` reaches a device on a certificate it signed itself | Yes. `UDP4-RECVFROM` with `fork` hands each packet to a child, which sends it to the VIP and returns the answers to the sender; `ip-add-membership` joins a group, and a `UDP4-DATAGRAM` target takes an answer from any source | **Taken.** It is in Alpine's and Arch's packages |
| `udp-broadcast-relay-redux` | No: it carries no TCP | In part. It re-sends on every interface it lists but the one the packet came from, so a client on the segment the route to the VIP leaves by is never relayed. It writes the original sender as the source, over a raw socket as root | No. Its repository is archived |
| `multicast-relay` | No: it carries no TCP | No. It repeats a packet between segments, or to another copy of itself, and has no unicast target | No |
| A Service whose endpoint is the device's address | In part. Only the worker's Envoy has the route, so it serves the rows of a home Gateway alone, and `haos` from the internet would be answered a second way | No. A Service hears no packet | No |
| An HTTP proxy in place of a byte relay | In part. No cloud node dials the gateway, and in a pod it is a second chain of forwarded headers for the device to trust, where a byte relay passes Envoy's untouched | No. It carries no UDP | No, but for the gateway's own names (above) |
| A program of this repository's | Yes, as written | Yes, as written | No. The one thing `socat` lacks is rewriting a payload, which nothing here asks of a relay (§4.7) |

A child of a heard relay waits half a second for answers, the default of
`socat`, and ends, so the children alive are the packets of the last
half second. The ceiling on them is the unit's: `TasksMax` refuses a
fork past it, `socat` exits on the refusal, and the unit restarts, so a
flood of packets costs discovery for as long as it lasts and nothing
else on the host. `max-children` is not that ceiling: `socat` reads it
on a listening address alone, and a `UDP4-RECVFROM` child handed it
exits before it relays. Slice 2 pins the `alpine/socat` image at the
release current at its merge, since no legacy component runs it.

**Two placements remain, one for each gap, because no acceptable
placement closes both.**

| Placement | An answerer that is no pod | A client that never dials | What it costs |
| --- | --- | --- | --- |
| A pod pinned to the worker | Yes. Every Gateway's Envoy reaches a pod, and the worker has the route home | No. No pod is on a home segment | One pod for each device, in one stack |
| A unit on the host | No. No cloud node reaches the host | Yes. It has an address on each home VLAN | The host belongs to no stack (sources-of-truth.md), so the unit copies its row's port, group and VIP by hand, and each window's verification is what holds the copy |
| A container on the gateway | No | Yes. It routes every home VLAN | A listener for the home's packets on the device that routes and resolves for the home, one more thing in its boot chain, a gated `physical` apply for each row, and input rules that are unproven on its firmware |
| The worker, with a leg on each home VLAN and a pod on the host network | Yes. It has the route home | Yes. It is on both segments | **Refused.** The threat model trusts the Default LAN at the network layer and does not trust the cluster's node (threat-model.md §2.10); rule 4's drop would no longer stand between the IoT VLAN and the node, and physical/homelab-host.md §2 keeps the node off those VLANs on purpose |

So a device's relay is a pod on the worker, and a heard side's relay is
a unit on the host. The host is taken over the gateway because small
relays are its plumbing (nodes.md §4.1), and because it shares its
target's fate: with the host down, the worker and everything the relay
forwards to are down too. The operator ruled for the host, with the
copy by hand (§11.4).

**The device relay** is one component, instantiated for each `Exposure`
that names a device: a `socat` pod pinned to the worker, in a namespace
of its own, which the routes' Service selects. It forwards at L4, so an
upgrade to a socket passes and the `X-Forwarded-For` Envoy sets arrives
untouched. Its namespace admits the `ingress` entity alone and lets the
pod out to the device's address and port alone. The device's address and
port are also the namespace's declared reach, which carves them out of
the egress block every application namespace carries
(declarative/workloads.md §1): the relay's own policy is what keeps its
pod off the internet and off the rest of the cluster, and the reach is
what lets that policy's one allow through. Both come from the one
`Device`. Its connection leaves
masqueraded to the worker's own address, `conventions.HOMELAB_NODE_IPV4`,
which the allow from the cluster zone toward the home networks already
admits (physical/gateway.md §4.2), so nothing changes at the gateway.
Today's devices:

| Device | Address and port | What its relay does |
| --- | --- | --- |
| Home Assistant | `conventions.site.HOME_ASSISTANT`, 8123 | Forwards TCP |
| The UPS card | `conventions.site.UPS_CARD`, 443 | Opens TLS to the card and accepts its certificate unverified, as the gateway's proxy does today. The card's address is read and reserved as Home Assistant's is |
| thread-dashboard | `conventions.HOST_LEG`, the host's leg on the cluster VLAN, 8480 | Forwards TCP. The worker reaches that leg on its own segment, as it reaches the export, and thread-dashboard listens on every address of the host, so nothing changes there |

Slice 3 lands `HOME_ASSISTANT`, whose IPv4 address the device takes, and
Wave B's land brings the other two with their rows (§10.3).

A row on the gateway's proxy for the UPS card or for thread-dashboard is
a second implementation of this gap. Folding both in takes their rows
out of `LEGACY_VHOSTS` at Wave B's cut, where each name is answered by
`lan-gw`, and leaves the gateway's proxy with no upstream off the
gateway once that census is empty; `SelfSignedUpstream` stays, for the
console. What it costs is in §4.7: either name depends on the cluster,
and with the cluster down the card and the dashboard are reached at
their own addresses. The operator ruled for the fold (§11.4).

**`haos` has a home side, `media=REWRITE`, as ruled (§11.4).** The name
must answer on the IoT VLAN, which reaches the media VIP on 443 and
nothing else in the pool (rule 1), and the media VIP answers every home
VLAN the LAN VIP does, so `media` is the side that serves the whole
home. The one relay backs the row on both Gateways. The worker alone
announces `media-gw`'s address, as it does `lan-gw`'s (rfc-007 §5.1), so
the worker's Envoy answers it and dials the relay's pod on its own node.
A home client resolves the name to the media VIP and is served from the
worker, and its request crosses neither the uplink nor Cloudflare. Home
Assistant reads the client from `X-Forwarded-For` only when its
connected peer is a trusted proxy, answers 400 to any other peer that
sends the header, and walks it from the right to the first address that
is not a trusted proxy (`http/forwarded.py`). Each Gateway's Envoy
appends the peer it saw and trusts nothing to that entry's left, which
is Cilium's default, and no value here changes it. So Home Assistant
trusts as proxies the worker's address and Cloudflare's published
ranges, and the home side adds nothing to that list:

| Path | The connected peer | Where the header ends | The client Home Assistant sees |
| --- | --- | --- | --- |
| The internet, through Cloudflare | The worker | The client as Cloudflare states it, then the Cloudflare edge that Envoy appended | The client, where the balancer preserves the source |
| The balancer's address, past Cloudflare | The worker | The sender, which Envoy appended | The sender, whatever it wrote to the left, where the balancer preserves the source |
| Home, at the media VIP | The worker | The home client's own address, on the Default LAN or the IoT VLAN, which `media-gw` sees unchanged (rfc-007 §5.1) | The home client |
| Home Assistant's own address | The client | No header | The client |

A grant Home Assistant makes on an address therefore sees a home client
as itself under the name, as it does at Home Assistant's own address. A
sender on the worker that posts to that address directly sends no
header, and Home Assistant then processes none, so Alertmanager's posts
are untouched.

The first two rows hold where the balancer preserves the source, which
it does on both fronts as built. Under a recorded fallback that turns
preservation off on a front (architecture.md §3.2, rfc-007 §4.4: today
the reserved address per node, on the IPv4 front and only where OCI's
console guide holds), the entry Envoy appends there is the balancer's
own address, which is no trusted proxy, so Home Assistant takes the
balancer as the client of every request through that front, and a grant
or a ban on an address acts on the balancer.

Two residuals stand, and each matters wherever Home Assistant grants on
address. Every pod on the worker leaves by the worker's address and
could assert a client to Home Assistant. And the walk passes every
trusted entry, so a sender whose own address is inside Cloudflare's
published ranges, a Worker of another zone fetching the name, is passed
over for whatever it wrote to the left, if Cloudflare carries that
header to the origin, which its header reference does not say.

The name answers on every home VLAN. A device on the IoT VLAN resolves
it to the media VIP and reaches it on 443, which rule 1 admits, so the
name answers there after the cut as it does by the public path today.
Rule 1 is unchanged: the firewall names the VIP, and the rows on `media`
decide which names answer there (physical/gateway.md §4.2). Home
Assistant is on that VLAN itself and answers there at its own address,
which is also what works with the cluster down (architecture.md §6.8).

**The heard relay** is a unit on the host for each `Heard` side, whose
command is a function of its row, copied by hand: the port, the group if
any, and the VIP of the Gateway the side is on. `jellyfin-discovery` is
the one such row, and §5.6 states its unit. A later DLNA's search is a
second row of the same kind, with a group (§4.7).

**No alert of this repository rides the name.** CI alerts must not route
through the cluster (architecture.md §4.3), and the relay is the
cluster. The run that failed writes its alert's issue in the operations
repository itself, `deploy.yml`'s in the `alert` job it ends in
(framework/ci.md §3), so `haos` moves with no alert path to move first.

kluster-code's own deploy alert is not moved. It posts to the address in
that repository's secret `HAOS_DEPLOY_WEBHOOK_URL`, and where that is the
public name it rides this cluster's relay from the cut until
kluster-code's last deploy, as it rides the legacy cluster today.

Alertmanager's post stays direct, at Home Assistant's own address, which
only the home site reaches, so Alertmanager is held at home by that reach
(workloads.md §1), and rfc-007's slice 11 gains the reason and a
placement test (§10). **New rule**, landing in operations.md §4.

**`photos` stays direct, because the proxy's limit cannot be raised.**
The proxy is Cloudflare's, the `proxied` flag on a record. Its request
body limit is the plan's: 100 MB on Free and Pro, 200 MB on Business,
and up to 5 GB on Enterprise, and over it the proxy answers 413. The
account is on Free, so the limit is 100 MB. Today `photos` already
bypasses the proxy, a CNAME to the VPS that `legacy.py` publishes direct
for large uploads, which is why uploads meet no limit now. immich sends
a whole asset in one multipart POST, on the phones, the web client, its
CLI and `immich-go` alike, with no chunking through v3.4.0-rc.2, and a
video is routinely larger. The app reports a 413 as a failed asset, and
has no second address to try.

| Fix | Available | What it costs and does |
| --- | --- | --- |
| Business | Yes | $200 to $250 a month, for 200 MB, which a video still passes |
| Enterprise | Yes | A custom contract, for up to 5 GB. The one real fix |
| Chunked or resumable upload | No | Absent at the pin. Upstream's work is open, server-side only and blocked, and it has refused client chunking twice |
| A Cloudflare Tunnel or a Worker | No | Both stay under the plan's limit |
| Spectrum, or R2 | No | Spectrum over HTTP is an Enterprise add-on, and immich has no object-storage path |
| Wi-Fi URL switching in the app | Partly | It picks one URL for everything, by network, which the rewrite already does |
| `Direct`, with `lan` at home | Yes | The limit does not apply, and the name publishes the balancer's address, as every direct name does |

So the limit is a price and not a setting, and below Enterprise the row
stays `Direct`, with the uploads at home on `lan`. Below Enterprise,
Cloudflare's terms also ask for a paid service to serve video and other
large files through the proxy, which a higher limit would not lift; that
reads on `tube` too, which stays proxied as ruled (§11.4). `matrix`
needs none of this: continuwuity's own limit is about 20 MB, which
`continuwuity.toml` leaves at its default, so it goes behind the proxy
at no cost from this limit.

**`apps` reads the `internet` pool's members across a StackReference**,
through `kluster.lib.stack_addresses` as `k8s-base` does, since a
`Balancer` or `Dedicated` port's addresses are `physical`'s outputs. It
is a recorded use beside the others style/pulumi.md names: machine facts,
read so that anything but an address stops the run. **New rule**,
landing in style/pulumi.md ("Layering") and declarative/README.md §2.

The route census states the reason a name is published direct, as
dns.md §2 requires of every record, because `Direct` carries it, and a
`Host` needs none, since a raw port cannot cross the proxy. A direct
row, and every record it aliases, holds the chain relation the blocks
do, and the route-side half of the record blocks' co-host check
(`tests/test_dns_records.py`) holds for rows too. The authentication
canary cluster-infra.md §2 requires lands with Authelia's component
(§5.2).

### 4.2 Storage

**One claim on a node, one on the NAS, and a class for a node volume:**

*   **`claim(name, size, retention, *, uid, constraints, generation=0,
    moving_to=None, seeded_from=None, storage_class=local)`** is
    the one call for a claim on a node that outlives its pod.
    `constraints` are the workload's node constraints
    (workloads.md §1), which the pod states from the claim, and whose
    node affinity a move's destination carries, so that it binds the
    claim on a node the workload may run on (storage.md §3.1).
    `retention` is required, and it is a retention class or
    `off('<reason>')`, so that an unbacked claim is a decision on
    record, as workloads.md §2's `backup=None` has it. A class is a row
    of `conventions.backup`, so a new retention is one row, and a claim
    picks it rather than stating counts. `storage_class` and the
    arguments of a move or a seed are taken beside `off` alone.

    > **Updated:** 2026-12-25. `claim` takes no constraints. The pod takes
    > them where it is written, and the claim records its own hold alone,
    > since constraints handed to the claim only went through it and back to
    > the workload that stated them.
    > [declarative/workloads.md](../declarative/workloads.md) §2 has the
    > calls, `pod` among them.

    > **Updated:** 2026-12-26. `claim` takes no `storage_class`: every claim
    > on a node that it makes is of `local`, since no other class is left
    > for one.

*   **A class** emits, beside the claim, which is of `local`, a VolSync
    `ReplicationSource` with the restic mover and `copyMethod: Clone`,
    scheduled by the class, and what fills the claim each time it is
    made, from the copy of its repository its declaration names, the
    newest by default (storage.md §3.1). The repository is at
    `conventions.repo_path`, which a land retried after a
    revert initializes again once its rollback has hidden the first
    land's repository (§3.6). It generates the repository's
    password into state, as credentials.md §3 says it does, and its
    repository Secret is a SealedSecret under the claim's base name that
    carries the namespace's sealed writer key (§4.6) with the password
    and the repository's path in its template. The password reaches no
    file in the repository: the template's values are in state, which is
    where credentials.md §2.2 keeps the password. They are also in clear
    in the SealedSecret object, which encryption at rest does not cover,
    and so in every etcd snapshot the bucket keeps: a residual, recorded
    in the security audit, whose actor is a reader of the snapshots, who
    holds no key to the VolSync prefix and so opens no repository with
    it.
*   **`off`** emits the claim alone: no source, no repository Secret, no
    password, no writer scope and no freshness rule. A namespace with
    neither a class claim nor a database stays out of `BACKED_NAMESPACES`.
*   **`nas_claim(name, path, read_only)`** is a static
    `PersistentVolume` and its claim, for data the cluster does not own,
    with no backup parameter to set, since the source's own regime is
    its safety net. The path is under the host's one export, on the
    worker alone, since no other node can reach it
    (physical/homelab-host.md §5). The host exports `/mnt/nas` whole to
    the worker, and the path is a single filesystem with no dataset
    boundary, so a component names its path at the call. No census is
    needed, and no export changes with a new path.
*   **`cloud-block-<row>`** is a class `local-path` serves from a node
    volume, below. Data that need not outlive its pod takes an
    `emptyDir` and no claim, or, where it is too large for one, a generic
    ephemeral volume of `local`, whose claim is made with the pod
    ([cluster/storage.md](../cluster/storage.md) §2).

    > **Updated:** 2026-12-26. The class is gone, with the provisioner that
    > served it. A node volume is claimed by `node_volume_claim`, which
    > declares a static volume over the row's directory
    > ([cluster/storage.md](../cluster/storage.md) §6).

**A move is asked for, and it backs nothing up.** VolSync 0.16.0 has no
idle mover to leave standing. Every source syncs on its first reconcile,
whatever its trigger, so a restic source declared on a claim is a backup
at declaration. `trigger.manual` then idles with no pod, and `paused`
still leaves the Job, the cache and the account, and reports the claim
out of sync. Restic has no retention of zero, so a move through the
bucket leaves a snapshot behind it. The `rsync-tls` mover needs no bucket,
repository or credential: a source and a destination copy claim to claim
over a Service on port 8000.

So a claim's name carries a generation, the move generation, and `claim`
takes `moving_to=<node label>`, under `off`. A backed claim is made
again where its pod is placed instead, from its own repository, whose
Secret, path and password are keyed by the base name. A move is three
steps:

1.  **Copy.** A merge raises the generation, stops the workload, and
    adds the target claim and a `rsync-tls` source and destination, with
    `copyMethod: Direct` and `trigger.manual`, the source depending on
    the workload's scale-down, since a copy of a running claim is torn,
    and the destination held to the target by `moverAffinity`. That
    apply waits on `lastManualSync` through `pulumi.com/waitFor`, with a
    timeout sized to the claim, and a red run means no second merge,
    because reclaim `Delete` has no undo on an `off` claim.
2.  **Protection off**, where the old claim is protected (storage.md §3.3).
3.  **Finish.** A merge removes the old claim and the movers and scales
    the workload up on the target.

A mover states `moverSecurityContext`, without which `restricted`
refuses it, as the identity `claim` takes for the pod, so that it can
read the data, and its resources, as workloads.md §1 asks. `claim`
emits, for every claim that renders a mover, the allow for a mover's
traffic inside its namespace and to the cluster's DNS, and for a restic
mover's egress to the bucket. **Unproven live**: `moverAffinity` placing
an unbound claim, the generated key shared by a source and a destination
of one name, and a DNS name in `address`.

**A seed is a second origin of the pair.** `seeded_from` copies data the
cluster does not own, a `nas_claim`, into a node volume's claim under
`off`, over the same `rsync-tls` pair a move renders, one pass per tag,
waited for or not. It raises no generation, names no node labels and
leaves the claim's hold as it is, and storage.md §3.1 has where it is
admitted and the rules on its tags. hath's cache is seeded from its
legacy directory on the NAS (§5.4).

immich's model cache, 11 GiB that re-derives, takes `off`, so immich's
namespace has no restic repository; its barman scope and key stand for
the database. hath's cache takes `off` too: its safety
net is the H@H network (workloads.md §2). Freshness is read from each
source's `.status.lastSyncTime` through kube-state-metrics, with the class
from a label, since VolSync's own metrics carry neither.

**A node volume is a `local-path` pool.** `hath-cache` is the one row
left, and it needs no mechanism of its own. The provisioner's
configuration already keys its pools by class (`storageClassConfigs`),
so `k8s-base` derives one class per row of `NODE_VOLUMES`,
`cloud-block-<row>`, named by `conventions.node_volume_class`, whose
pool at the pinned v0.0.37 is `/var/mnt/<row>` under
`DEFAULT_PATH_FOR_NON_LISTED_NODES`, which spares it a Kubernetes node
name. Each class reclaims `Retain`, carries the parameter `pathPattern:
{{ .PVC.Namespace }}/{{ .PVC.Name }}/`, so that a claim made again finds
its directory, and the annotation `defaultVolumeType: local`. hath
declares an ordinary claim of its class, protected. The class's allowed
topology matches `NODE_VOLUME_LABEL`, the label `physical` already sets
on the volume's node, so its client selects no node: the scheduler
places it on the volume's node. The seed's destination, which fills the
claim, selects no node either. A pod states a node constraint only for a
fact the scheduler cannot read from what it mounts, and the destination
mounts a claim whose class names its node.
storage.md §6's static `PersistentVolume` and seeding step go, and
`k8s-base` gains the class and one key of a configuration it already
renders.

> **Updated:** 2026-12-26. None of this is declared: the static volume
> stands, and `local-path`, its classes and hath's claim of one are gone. A
> provisioner that runs one `mkdir` at a rebuild, and makes an empty
> directory in silence where the disk was lost, was not worth its rent.

**A volume that failed to mount still cannot take the data**, and
neither half needs a step of its own. The class's allowed topology
confines every consumer to the volume's node (storage.md §6), so the
refusal is that node's:

*   **At provisioning.** The helper pod's `hostPath` asks for
    `DirectoryOrCreate`, but the kubelet's view of `/var/mnt` is
    read-only, and it can create nothing inside a plain directory there
    (physical.md §2). With the volume unmounted the helper does not
    start, the claim stays pending, and nothing lands on the node's
    disk.
*   **At every later start.** A `local` volume's path has to exist, and
    with the volume unmounted it does not, so the pod stays pending, as
    physical.md §6 already gates.

**A pod writes to the NAS as the export's anonymous user.** The export
is `all_squash`, so every NFS write arrives as one user, whatever the
pod runs as, and `restricted` needs nothing of it. A path a pod writes
to is therefore owned by that user. Paths the legacy pods wrote as root
are not, so the head of the wave that lands such an application reads
the owner and re-owns the path on the host, which for immich's library
is a long walk and runs ahead of the window. qbittorrent's paths are
already that user's.

**What each application stores, from scratch**, against what it holds
today:

| Application | Today, on disk | From scratch |
| --- | --- | --- |
| authelia | 1.1 MB | `claim`, `PRECIOUS`; its sessions in a Redis with no claim, since losing them costs a sign-in |
| splitpro | an empty uploads directory; a 16 MB database | `claim`, `PRECIOUS`, for the uploads, which are receipts no one takes again; the database (§4.3) |
| matrix | 18 MB, on a 20 GiB claim | `claim`, `PRECIOUS` |
| the WebDAV server | 1.1 GiB of its own files, on JuiceFS | `claim`, `STANDARD`, for them, which are in no syncthing folder, and `nas_claim('Sync/Stuff')` for the folder it serves |
| syncthing | 115 GiB on the NAS; 145 MB index and device key | `nas_claim('Sync')`; `claim`, `STANDARD`, for what holds the device key |
| stdiscosrv | 2 MB | an `emptyDir`: it rebuilds within the hour |
| immich | 1.5 GiB database; library, thumbnails and encoded video together on the NAS; 11 GiB model cache; 27 MB queue | the database (§4.3); `nas_claim('Immich')` whole; `claim`, `off`, for the models; a Redis with no claim, since a lost queue re-runs |
| jellyfin | 21 GiB of configuration: 11 GiB its own backups, 7.9 GiB scrub previews, 2.6 GiB metadata; a 512 GiB claim holding 116 MB | `claim`, `STANDARD`, for the database and settings; `nas_claim` for scrub previews and metadata; its backups not copied; a volume of `local` made with its pod, for transcodes |
| shoko | 3.3 GiB of configuration | `claim`, `STANDARD`; `nas_claim('Media', read_only)` |
| golinks, emailproxy, spoolman | 21 KB, 5 KB, 4.5 MB | `claim`, `STANDARD`, each |
| qbittorrent | a 175 MB profile; payloads on the NAS | `claim`, `STANDARD`; `nas_claim('')`, the whole export, because hard links into `Media` need one mount, and a `Downloads` mount and a `Media` mount would fail them across the mount boundary |
| seedwatch | 1.5 MB of audit and pass history | `claim`, `STANDARD`; `nas_claim('Downloads', read_only)` |
| hath | 49 GiB of cache in 327,604 files, 13 KB of state, on the NAS | one `claim` of its row's class, `off`, the state beside the cache, since nothing in it is worth a restore |
| the doors | static files | `nas_claim`, read-only |

**`hath-cache` is 55 GB, and it is the one node volume left.** The cache
is 49.3 GiB of data, which is about 50.7 GiB on 4 KiB blocks at its file
count, so the volume keeps about 3.5 GiB free after the filesystem's own
share, reading OCI's GB as binary, which the bring-up confirms.

**Thumbnails stay with the library.** workloads.md §2 lists them as
`local-path`, re-derivable, but they sit under immich's one media root
and run to hundreds of gigabytes, which no worker disk holds. Their
latency is NFS's until a measurement says otherwise
(physical/homelab-host.md §5's criterion for revisiting it).

### 4.3 Databases

A database is a CNPG `Cluster` on a claim of `local`, held to the
architecture its data directory is written on, archiving through the
barman plugin to the backup bucket at `conventions.repo_path`,
with its scheduled backup and retention taken from a retention class
(workloads.md §3). Three decisions are taken here.

**One instance, `instances: 1`, with no standby, and the shape takes no
instance count.** A second instance would cost the database's whole
memory request a second time — legacy immich's database runs two
instances on one node, the VPS, each requesting 2 GiB — and add a writer
to the boot volume's cap wherever it lands (nodes.md §1.2); for a
database held at home it would share the primary's node, disk and
failure domain, and for a free one it would guard against the loss of
one node, which the restore drill covers. Durability is barman to the
backup bucket, and the restore drill below is what proves it. **One
cluster shared by both databases** would not fit either: immich's needs
the `vchord` image, splitpro's the `pg_cron` one. **New rule**, landing
in workloads.md §4.

**A migrated database bootstraps by recovery from the legacy object
store.** The legacy databases archive to Google Cloud Storage, one
bucket per database, and the new cluster recovers from it through the
barman plugin, with the legacy credential ported as a namespace-wide
ciphertext (§4.6) — migration.md §3's "barman restore, not dump/restore
reinvention", against the store the legacy cluster actually writes. The
recovery runs at the land; the cluster then archives to the
backup bucket under the new layout, with its own name as its server
name. From its cut on, once that archive holds a base backup, the
database's origin is the archive itself: a `Cluster` made again recovers
from it and goes on writing it. A land retried after a revert archives to
the same path once its rollback has hidden the first land's archive
(§3.6). The legacy store is read by nothing once the origin is the
database's own archive. The plugin recovers what the legacy archiver
wrote: splitpro's database came by it at its land, and immich's, whose
operand and extensions are its own, is rehearsed at Wave C's head
(§5.6).

**The restore drill ports with the shape.** The legacy cluster's drill
recovers a throwaway cluster from the latest backup, checks that it has
left recovery and that its rows and extensions are there, and deletes
it. The shape carries it for every database it declares, at
[operations.md](../operations.md) §4's monthly cadence, as a `CronJob`
with the role it needs in its namespace and a rule that alerts on a
failed or missing run, with its tier and playbook. A drill that stops
running then pages instead of passing silently, which is the freshness
cover operations.md §4 asks of an in-cluster drill.

### 4.4 Single sign-on

**The OpenID Connect clients are a census**, `conventions.sso.CLIENTS`:
for each client, the host its web redirect addresses are under and their
paths, any redirect address its native app answers under a scheme of
its own and under no host, its authorization policy, how it
authenticates at the token endpoint, the scopes it asks for, the proof
key for code exchange it sends where the portal requires one, and the
claims it reads from the ID token, each under a scope it asks for. Where the gateway's
proxy still serves an application under the retiring LAN zone, its
paths are registered under that name too, derived from the proxy's
census and not declared on the client. Two programs read it: `apps`,
which renders Authelia's client list and gives each application its
client, and `k8s-base`, whose monitoring component gives Grafana its
client.

**The census carries every client the legacy authentication service
carries, from Wave A1.** At A1's cut the new service takes the portal's
name, and every legacy application that signs in through it signs in
there from then on. So an application that has not moved has its client
already, under the host it keeps across its move — the legacy name,
which `dns` still points at the VPS until the cut and its route row
publishes after — and no land edits the census. The relation test holds
every client's host to a name that a route row publishes or that `dns`
points at the VPS (§3.3), in a zone the row or the record names.

**A client's identifier and secret are not in the census.** The legacy
service keeps both sealed, and the port keeps them so: each is sealed in
the configuration of the stack that declares its consumer, the ported
ciphertext where the consumer keeps its legacy namespace and sealed
afresh where it does not, as Grafana's are (§4.6), and neither is
written down in the clear.

Authelia's access-control rules for the forward-auth applications are
its own configuration and stay in its component: they are keyed by
route, not by client.

### 4.5 Static sites

The `StaticSite` component of workloads.md §4: a stock static server
with several hostnames, one route per zone, parameterized by its
content source.

*   **A git source** pulls a built branch through a git-sync sidecar
    into an empty directory. The blog instance runs more than one
    replica, spread across the nodes, and carries the matrix
    delegation's static files and the CORS header the route adds to
    them with a `ResponseHeaderModifier`.
*   **A NAS source** mounts its dataset read-only (§4.2), at the home
    site, which alone reaches the export.
    The doors instance serves its hostnames from it.

The apex of each website zone is the `dns` stack's web origin (§4.1),
retargeted to the balancer at the cut. Its `www` becomes the static
site's own row, a CNAME to the cluster anchor, and the web origin block
splits: the served zones' apex moves at the cut, and the parked zones'
pair stays on the VPS until the decommission (dns.md §2).

### 4.6 Secrets

*   **The legacy ciphertexts port as they are.** Every legacy secret an
    application keeps is a SealedSecret sealed namespace-wide against
    the legacy key; its ciphertext is copied into `Pulumi.apps.yaml`'s
    `sealedSecrets` (rfc-007 §6.2), and the component declares it
    through `sealed_secret`, whose default scope is namespace-wide for
    exactly these. A namespace-wide ciphertext opens only in the
    namespace it was sealed to, so **an application keeps its legacy
    namespace's name wherever a ciphertext is ported into it** — the
    rule the mail relay's namespace already follows
    (`conventions.sealed.DKIM_EXIM`). Where the namespace changes, the
    value is sealed afresh against the cluster's own key: Grafana's
    values, whose namespace becomes the monitoring component's. **New
    rule**, landing in workloads.md §5. These are per-application
    secrets, which the program enumerates and the register does not
    (credentials.md §1, rule 8).
*   **A ported value whose loss loses stored data is a register row
    instead.** After the decommission a ported value's plaintext and the
    sealing key that opens its ciphertext sit in the same etcd, so the
    sealing key is its only root. That costs a redraw or a visit to an
    issuing account for every ported value but one: Authelia's storage
    encryption key, without which the backups of authelia's `PRECIOUS`
    claim (§5.2) do not open. It passes credentials.md §2.2's
    durable-root test, so it is escrowed as `authelia/storage-key`,
    imported once from the legacy cluster at the bring-up's last stage,
    and sealed strict from the escrow as the Secret
    `authelia-storage-key`, which is the one the server reads; the ported
    `authelia` ciphertext does not carry it. Wave A1's sign-in with a
    second factor against the migrated database (§5.2) proves the
    escrowed key while the legacy cluster still holds the original. The
    sealing key is not exported. **New rule**, landing in credentials.md
    §1 rule 8 and §2.2, and in workloads.md §5.
*   **The legacy sealing key is carried by hand once**, at the
    bring-up's last stage, from the legacy cluster's controller to the
    new one's, by a pipe between the two clusters' API servers that
    writes it to no file; the controller is restarted to read it. After
    that, the certificate the controller serves is confirmed to be the
    cluster's own, since a restored key can become the one that seals
    (rfc-007 §6.3). It needs no channel of its own: it is a transitional
    credential whose last use is the decommission's re-sealing, which
    deletes it. Its register row says exactly that. **New rule**,
    landing in credentials.md §3.
*   **The backup bucket's writer keys stay `physical`'s**, one scope per
    namespace and family on the bucket (`family_scope`), each minted from
    the B2 management key as credentials.md §3 already has it. Which namespaces back anything up
    becomes a census, `conventions.backup.BACKED_NAMESPACES`, because
    three programs agree on it: `physical` declares each namespace's
    scopes from it, `credentials` seals their keys, and `apps` declares
    the claims and databases that use them. It lists every namespace the
    waves back up from the start, so `physical`'s first apply after it
    mints every key the migration needs.
*   **`credentials` delivers each writer key into `apps`'s
    configuration**, reading it from `physical`'s state under that
    stack's passphrase and sealing it into the `apps` stack's
    `sealedSecrets` — the shape `credentials derived sync` already has
    for the kubeconfig. The keys are sealed and never configuration
    secrets: under the stack passphrase they would reach every pull
    request's preview (credentials.md §1), and a writer key with a
    repository's password reads every backup in its prefix. A key is
    sealed **namespace-wide**, rather than strict as rfc-007 §6.2 has
    every value `credentials` seals, because one ciphertext serves every
    repository Secret in its namespace under that Secret's own name. The
    seal needs the running controller, so it is one operator step at the
    bring-up's last stage, for every namespace at once, after the
    certificate the controller serves has been confirmed. **New rule**,
    landing in credentials.md §3 and §4 and cluster-infra.md §1.1.

### 4.7 What goes, and what it costs

sources-of-truth.md rule 4 keeps a flip's feature parity unless its row
records otherwise, so nothing below is silent: each flip's row in that
document carries what its own wave drops. An item with a cost someone
would notice is ruled (§11.4); the rest are settled here, on what §4.1
reads from the code.

| What goes | Why | What it costs a user |
| --- | --- | --- |
| The cloud syncthing replica, and its volume | The operator's ruling: its role was an always-reachable port, which the balancer gives the NAS instance | A roaming device syncs at the home uplink's speed, and with the homelab down there is no anchor: devices fall back on relays and each other. The replica's 3 GiB of file versions are not carried |
| The separate `sync-nas` name | One instance has one interface, at `sync`, as ruled (§11.4) | A bookmark of the old name stops resolving |
| The name `btsync.unlimitedcodeworks.xyz` | `syncapi` is the newer name for the same ports, as ruled (§11.4) | A device still holding the old name falls back on discovery |
| A home-only service from off-site | `homelan` also answered on the overlay; a home-only name has no public record, and the overlay is a path into the home audience rather than an audience of its own (architecture.md §3.3) | Each home-only name (§4.1) is reached at its one name by a device that has opened the overlay's tunnel, exactly as from home (physical/gateway.md §2.2, §2.7) |
| The `lan.ucw.phd` names | One service has one name (§4.1), and dns.md §4 retires the zone, the `thread`, `ups`, `gw` and resolver names its proxy serves with it | Each is re-entered where a client holds it, at its wave: bookmarks, the printer's `server`, and Home Assistant's configured addresses, which each wave's head reads. There is no redirect: a printer's connection follows none, an integration is re-entered anyway, and a browser's would last days, until the zone goes in Wave D |
| The matrix identity SRV, with `Extra`, `Srv` and `SELF` | The code deploys no identity service, so the record has no target | Nothing. Its one row was why the types existed |
| `matrix` published direct | The delegation kluster-code declares puts federation on 443, which the proxy carries. The reason on the legacy record says otherwise, and the delegation is what servers follow | Nothing from the body limit, §4.1. A request running past the proxy's 125 seconds answers 524, where continuwuity would allow 180 |
| Jellyfin's ports 8096, 8920 and 1900 | A home client uses the one name. kluster-code declares 1900, core binds nothing there, and it serves DLNA's plugin alone, which no code declares: without the plugin losing it costs nothing, and with it a DLNA renderer stops finding the server (below). 7359 stays, heard on the home segments (§5.6) | Each client's saved address, at the host's name and port, is re-entered once |
| spoolman's port 8000 | Its comment's intention, a printer connecting with no gate, is what `media` on the row does, and the printer already dials a name over HTTPS through a proxy | Its `server` is re-entered once, with the name |
| immich's port 2283 | Its comment's intention, a home client off the cloud path with no setup, is what `lan` on the row does | The photo scripts' first choice of address moves to the name |
| The ports of golinks and shoko | golinks's comment names the gateway's proxy as its one client, which `lan-gw` replaces; shoko is a `Route` by dns.md §4 | A saved address at the host's name is re-entered once |
| The claims of authelia's and immich's Redis, stdiscosrv, and jellyfin's 512 GiB cache | Each holds nothing a restart should keep | A Redis restart signs everyone in again, or re-runs immich's queue |
| The second immich database instance | §4.3 | A failover takes a restart rather than a promotion |
| thread-dashboard's move | §11.4 | Nothing: it stays on the host |
| The UPS card's and thread-dashboard's names with the cluster down | Each is a device row that `lan-gw` answers (§4.1), where the gateway's proxy answered whatever the cluster's state | With the cluster down, the card and the dashboard are reached at their own addresses, the card behind the warning its own certificate draws |
| The bare names but `go` | §11.4 | `tube/`, `bt/`, `gw/` and `dns/` stop redirecting at their cuts, and the full names keep working |

**A later DLNA is left open.** It is not built, and nothing here closes
it. It needs three things.

*   **The plugin**, which no code declares.
*   **SSDP on 1900 across the home VLANs.** It is multicast, which
    stays in its segment as a broadcast does, so it is a heard side
    (§4.1): a 1900 row beside `jellyfin-discovery`, on `media` as
    `Heard` with the group. Its relay joins the group on each home
    segment and forwards a renderer's search as a unicast to the row at
    the media VIP. The plugin answers a search sent to it
    directly from its release of 2026-09-08 on. The answer does not
    retrace the search: the plugin sends it from a socket on another
    port (`SsdpCommunicationsServer.cs`), so it reaches the relay from
    the worker's address and a port the relay did not send to. The
    relay of a row with a group therefore sends through the `socat`
    address that takes an answer from any source (§4.1): it is the tool
    and the unit discovery has, with another row.
    The server's own announcements leave the pod as multicast, which no
    Service carries out, so a renderer that waits for them and never
    searches needs the server on a network a relay can hear.
*   **An address in the description that a renderer reaches.** The
    plugin writes the description's location from the server's own
    interface address and Jellyfin's HTTP port, in plain HTTP, and not
    from `JELLYFIN_PublishedServerUrl` (`DlnaHost.cs`,
    `RegisterServerEndpoints`). From a pod that is the pod's address,
    which no renderer reaches. A relay of §4.1 forwards a payload and
    rewrites none, so this is answered at the server: a later DLNA
    gives it an address of its own that a renderer reaches. Rewriting
    the location in a relay, to the media VIP where a `Port.media` row
    would carry the HTTP port, takes the program of this repository's
    that §4.1 does not, and is argued then.

Each of these is an addition to what is here. `Port.media` takes a row
on any port and transport, at the VIP or heard, a port the media VIP
does not yet hold joins it as `jellyfin-discovery` does, and a renderer
on the IoT VLAN needs an allow beside rule 1's for each port but 443
that it dials at the VIP, which the census takes as a row like any
other.

**Both homes of a television are supported.** Televisions are on the IoT
VLAN by default and some are on the Default LAN (§11.4). `tube` is on
`media`, whose VIP answers both, and rule 1 stands, which is how the IoT
VLAN reaches it on 443.

--------------------------------------------------------------------------------

## 5. The waves

Each wave lists its applications in the order they land. For each:
what the component declares beyond its shapes, how its data moves, how
it is verified, what the cut deletes, and what its rollback costs or adds
to §3.6's, whose order it otherwise follows. Each application's row is
§4.1's, and its storage §4.2's.

**A component's image is the legacy one**, pinned in `Pulumi.yaml`'s
`versions:` block (§10, slices 2 and 48) — or, where the legacy image
publishes no arm64, the oldest release after it that does, since the
scheduler may place a pod with no site constraint on a cloud node, which
is arm64. A
component that keeps an amd64-only image holds its pods to amd64
(`on_architecture`), as exim does. **The
components declare their workloads directly rather than through the
legacy charts**: the immich chart and the Bitnami Redis chart carry no
security context that meets `restricted`, and the Bitnami images have
moved to a legacy namespace of their own.

**Data technique for a legacy `local-path` claim**, here and in every
later wave. A legacy claim on the homelab host is copied onto the NAS on
the host and read from there by a pod that mounts both, because the data
is already on the machine that serves the NAS; that pod binds the new
claim at the home site. A legacy claim on the VPS is streamed with `tar`
through the new cluster's API server into a pod that mounts the target
claim (`kubectl exec -i … tar -x`).
migration.md §3's "over SSH" has no second end, since a Talos node runs
no SSH server.

### 5.1 Before Wave A

physical/bring-up.md orders everything from
the gateway window to a verified, empty cluster; it is a runbook, and
this document starts where it ends. Its last step passes on what the
first wave needs: the legacy sealing key carried, and the writer keys
sealed (§4.6). Beyond it:

*   The shapes of §4 and the build slices of the waves' applications
    have merged (§10).
*   `physical` has applied `BACKED_NAMESPACES`, so every writer key
    exists.
*   Row R2 of sources-of-truth.md has flipped before the first row on
    a home Gateway lands, `syncapi` in Wave A2: adguardhome-sync stopped, both
    resolver instances reading their rewrites again, and the resolvers'
    declared list merged. Until then a rewrite applies, reports success
    and answers nothing.

### 5.2 Wave A1: exim and authelia

**exim moves to the head of Wave A.** Authelia sends its notifications
— password resets and second-factor enrollment — through it, as immich
and Grafana do later, so a relay that moves in Wave B leaves the
authentication service without mail for a wave. It is held to amd64
nodes, the architecture its legacy image is built for (workloads.md
§1).

*   **exim** declares its relay as workloads.md §5 does: the `dkim-exim`
    value mounted where exim reads `tls.key`, no `Certificate`, the
    `k8s` selector, its SMTP credential ported (§4.6) in `mail-system`.
    Its relay range is the cluster's pod ranges. No data. **Verified**
    by a message relayed from a pod and its DKIM signature checked at
    the receiver, and by sources-of-truth.md §X's digest against the new
    cluster's Secret. The legacy relay keeps relaying for its legacy
    senders until Wave C's head (§3.5). **Rollback** loses nothing; the
    relay holds no state.
*   **authelia** declares its server with its configuration rendered
    from the component, its access-control rules ported with it, every
    client of the census (§4.4), the `ext_authz` endpoints the gateway
    filter calls, and the endpoints the legacy forward-auth checks ask
    from the cut until Wave B's (§3.5), a layer of the component's own
    that goes with them (slice 38). Its users and second factors are
    backed up nowhere today; the backed claim is what changes that.
    **It starts beside the legacy service, and the cut is seamless**:
    the legacy service serves throughout. **The operator freezes users,
    passwords and second factors from the copy until A1's soak ends**
    (slice 30). Both portals let a user reset a password and enroll a
    second factor, and nothing carries such a change from one service
    to the other: one made at the legacy portal after the copy is
    missing from the new service at the cut, and one made at the portal
    after the cut is missing after a rollback, so a change made in the
    freeze is made again at whichever service serves. Three readings,
    each taken at the copy and again before the cut, read the freeze's
    first half, one for each kind of thing it holds: the users file's
    digest, for users and passwords; the legacy server's list of
    security-key credentials (`authelia storage user webauthn list`);
    and a digest of its TOTP configurations, exported as URIs
    (`… totp export uri`) and digested inside the legacy pod, so that no
    secret leaves it. The second factors live in the database, which
    every sign-in writes, so its own digest reads nothing; the URI
    export, unlike the YAML one, carries no time of last use.
    **Data**: the legacy claim's users file and SQLite database, copied
    whole by stream while the legacy server is stopped. Neither image
    carries an SQLite client and Authelia's own command line has no
    backup, so the consistent copy is the files of a stopped server,
    which `tar` reads at one end and the receiver extracts at the other.
    authelia moves in three merges. The land wires it with `receiving`,
    which runs a receiver in the server's place, while the gate fails
    closed and the canary fails by design. Then the copy: with no
    kluster-code deploy queued or running and none started (§3.5), the
    legacy server is scaled to none, the claim's directory is streamed
    from its node, once the pod is gone, into the receiver's emptied
    `/storage`, and the server is scaled back to one; the files'
    digests at both ends are the copy's reading. Emptying comes first
    because a journal left from an earlier copy beside a newer database
    is replayed by SQLite as a hot journal. The legacy service is down
    for the stop, the copy and the start, which the copy records, and
    its sessions, in a Redis of their own, outlive the stop. A second merge
    wires authelia without `receiving`, which starts the server on what
    was streamed. Then the cut, which deletes the receiver, a migration
    layer of the component's own whose boundary is stated in the
    component (slice 29). The layer stays, fed by the copy, because the
    server started on an empty claim makes a database of its own, and
    the claim binds where its first consumer is scheduled: the copy
    needs a pod placed and run as the server, mounting the claim, before
    the server's first start, which the layer derives from the component
    and a pod made by hand would restate. It goes at the cut, the first
    merge after the server has started on the copy and been verified;
    until then a copy that proves bad is taken again by wiring
    `receiving` once more. **Verified** after the second merge and
    before the cut, while the legacy service serves: at the balancer, a
    login with a second factor, which proves the copy and the escrowed
    storage key; at the balancer and at the `lan` VIP, the two addresses
    the row sets (migration.md §0 rule 1), the OpenID Connect
    discovery document and keys, which name the same issuer and signing
    key as the legacy service's, so an ID token from either service
    validates at a client across the cut, and the forward-auth
    endpoints, which pass a request carrying that login's session and a
    gated legacy front's forwarded headers, refuse one without, and
    pass the Basic check for the WebDAV user; and the canary green.
    **Cut**: `auth`, and then the kluster-code
    change that points the legacy forward-auth checks at the portal's
    public endpoints, merged once the chain has run to success (§3.5).
    The legacy side reaches the portal by name, through Cloudflare,
    since the legacy cluster resolves from public resolvers from the
    head on (§3.5). Before the checks' change merges, a pod on the VPS
    requests the canary's path at `auth` and is sent to sign in, which
    only the portal does there. The rest of its half is
    **verified after the cut**, as the cut's own
    done-means: a sign-in to one legacy application through its client,
    and a request through one session-gated legacy front after a portal
    sign-in, which passes, and without one, which is sent to the portal.
    Every session signs in once at the cut: the legacy sessions, and any
    refresh token the legacy service issued after the copy, do not
    carry. **Rollback** reverts the checks' change, then the cut (§3.6),
    onto the legacy service, still running on its own data. It loses
    the password changes and second-factor enrollments made at the
    portal since the cut, which the freeze makes none, and every session
    signs in once more.

**The canary of cluster-infra.md §2 ships with authelia**, with a target
of its own, because no gated route exists before Wave A2: a protected
path on the portal's name, served by a static responder in a namespace
of its own, which the portal's grant names as it names each gated
namespace, so that the request takes the path across namespaces every
gated route takes. A `CronJob` requests it with no credential every few
minutes, at the Gateway's address with the portal's name as its host,
so that it answers the same before the cut as after, and publishes the
result, and a rule fires on anything but a refusal, with its tier and
playbook. The same request through the receiving window, when the
portal's pod is the receiver and its target is unreachable, is part of
the verification, and closes the two items the bring-up's gate could
not run: the filter failing closed, and the canary alerting.
The third, a writer key's prefix isolation, is read at the head, once
the keys are sealed.

**The application base's egress block is read on the first application
namespace** (declarative/cluster-infra.md §2), from an application pod,
each reading the falsifier of one statement of its design
([Aetf/kluster-ops#718](https://github.com/Aetf/kluster-ops/issues/718)).
A name resolves, an in-cluster Service answers and an internet host
answers, in both families, and a failure there is the baseline's too,
since both turn default-deny off by the same field, so it stops the
wave. The canary's request at the Gateway's address is answered on a
cloud node and on the worker. A home address, the gateway's leg and its
overlay address do not connect. Neither apid nor the kubelet connects
at the pod's own node, at another node's address or at another node's
KubeSpan address. `kubernetes.default` does not connect from a pod
without the client label, and a scheduled backup completes. The API's
opening to a labelled pod is read with the first database, whose first
instance comes up, the job that initializes it included, and whose
drill runs (slice 8); and a reach opening its port alone with the device
relay, in Wave B's verification (slice 26).

### 5.3 Wave A2: blog, splitpro, matrix, syncthing, stdiscosrv

**This wave reaches the home site as well as the cloud nodes.** The
balancer's peer port moves to syncthing the moment the VPS's replica
stops, so the NAS instance and the WebDAV server move here rather than in
Wave C.

**The wave's land brings the website co-host zone into the served
zones**, through the blog's rows, so the cluster's DNS-01 token is
minted afresh at the wave's head, scoped to them, into the land's
branch.

*   **blog**: the `StaticSite` with its git source (§4.5), and the
    Gateways' apex listeners. No data; the built branch is the content.
    **Verified** at the balancer for every hostname, including both
    delegation files with their header. **Cut**: the web origin's served
    apex, and `www` in both website zones.
*   **splitpro**: its server, its database by recovery
    from the legacy store (§4.3), its client from the census. It sends
    no mail. **Data**: the database by recovery, once the legacy server
    is stopped and a final backup has run, and the uploads claim copied
    from the legacy one. **Verified** by a sign-in
    through the single sign-on flow and a recent expense read back.
    **Cut**: `split`. **Rollback** loses the expenses entered since the
    cut.
*   **matrix**: continuwuity, its client from the
    census. **Data**: the claim by stream, after the server is stopped.
    matrix moves in three merges. The land wires it with `receiver`,
    the static site's pin, and the legacy claim is streamed into the
    receiver. A second merge wires it without, which starts the server
    on what was streamed, and the server is verified. Then the cut. The
    receiver is a migration layer of the component's own: its boundary
    is stated in the component, and it goes at the cut (slice 32).
    **Verified** by a client sign-in and by a federation check of the
    server name, which reads the delegation the blog serves, through the
    proxy; where federation does not survive it, the row goes `Direct`
    with that as its reason. **Cut**: `matrix`, and its identity SRV goes
    (§4.7). **Rollback** loses the events since the cut, which federation
    partners retry.
*   **syncthing** at the home site, with the WebDAV server beside it, and
    the `syncthing` row on both transports, where the legacy Service
    exposed TCP alone, at the balancer and at the LAN VIP. It keeps the
    NAS instance's device identity, as ruled (§11.4), which lives in its
    configuration, copied whole, and it drops the VPS's device and adds
    the announced addresses of §4.1.
    **Data**: the NAS's data stays in place. The configuration and index
    go through the NAS into their claim, and the WebDAV server's own
    files likewise, from the legacy pod's mount, off JuiceFS. **The head
    reads `/rest/config/devices` and `/rest/config/folders` on both
    instances** and records each device or folder that lacks the NAS
    instance, then fixes it on the device before the stop, since a folder
    syncs only between devices that each list the other on it. The
    introducer flag the XPS sets on both instances covers devices, not a
    new folder's acceptance. `DolphinSaves`, `PhD.Study` and, on the
    XPS's list, `CitraSaves` have no NAS copy, so each is shared with
    the NAS instance there. **Verified** before the cut: a device given
    the balancer's address as a static address connects on each
    transport; `curl --resolve` with a client certificate shows the
    discovery server taking and returning a hostname; a device at home
    given the LAN VIP connects there; and the interface refuses an
    unauthenticated request at the balancer. After the cut, a device
    with `dynamic` finds the instance, and a miss there takes §4.1's
    static address and not a rollback. **Cut**: `sync` and `dav`, with
    the `sync-nas` and `btsync` records deleted. A device still holding the
    VPS's entry shows it disconnected until it is removed, since the
    address answers with another device's certificate. **Rollback**
    restarts the legacy replica on its JuiceFS volume and the legacy NAS
    instance, which the stop kept.
*   **stdiscosrv**: its raw port on 8443, at the balancer and at the
    LAN VIP, dialed at `syncapi` and terminating its own TLS with a
    certificate the cluster's issuer gives it for the name. It keeps its
    reason with the replica gone: it is how a device learns the
    balancer's address, and how two devices at home on different VLANs
    find each other, and retiring it would be a change on every device. **Data**: none; its
    announcements are rebuilt within the hour, each device's as it next
    announces. **Verified** by a client's
    announcement and lookup on 8443, at the balancer and at the LAN VIP,
    and on 443 through the redirect. After the cut, a device still on
    `https://syncapi…` with no port shows global discovery OK, and the
    server logs its announcement. **Cut**: `syncapi`, with no device
    edited.

Legacy splitpro and matrix run on the homelab host, so Wave A frees
homelab memory and asks for no growth (§6).

### 5.4 hath, after Wave A2 has soaked

hath moves as soon as Wave A2 has soaked, ahead of Wave B, as the
operator ruled (§11.1). It is cloud-side and depends on nothing that
Waves B to D move; the address it needs is exercised by nothing but
hath, so no wave before it proves it; and the VPS, which hath's egress
leaves through today, then holds no ingress after Wave C's cut, and is
cancelled once that wave's retirement has removed its legacy
applications and no zone holds a record of its address (§5.8).

**hath leaves by the reserved address on its node's primary private
address**, rfc-007 §15.3 (a), in place of the secondary private address
`physical` declares today. Every pod on that node then leaves through
the reserved address by ordinary masquerading, and hath's Service claims
the node's own address, already an `internet` pool member; no Cilium
feature is involved. The choice is reversible — the reserved address
moves to another private address at any time — and the alternative, the
Egress Gateway, brings BPF masquerading and the legacy-routing switch to
every node for one workload, which nothing else supports. Its costs are
rfc-007's: hath is held to its volume's node, that node's public address
is the reserved one, and the node's other pods share hath's egress
address.

**The `physical` change comes first**, in a slice of its own applied at
hath's head: the reserved address moves onto the node's primary private
address, and the secondary address goes with everything that names it —
its pool member, the outputs, and the machine configuration's secondary
address. A private address carries one public address, so the node's
ephemeral one is released for it; whether the pinned provider releases
it in place, or only by replacing the instance, is that slice's first
reading. A control-plane node's replacement is a different design, and
the slice stops and reports if that is what it would take.

**hath moves in three merges**, because its cache is copied warm while
the legacy client still serves, and two clients online under one login
are refused by the network:

1.  **Stage.** The component is wired at `Stage('warm', final=False)`:
    its client at zero replicas, and its cache's claim seeded from
    `nas_claim('Hath', read_only)` (§4.2). The seed's `rsync-tls` source
    runs on the worker, which alone mounts the NAS, and its destination
    on the dedicated node, where the claim's class places it, each
    `copyMethod: Direct` with `trigger.manual`. The tag `warm` is the
    warm copy, which the apply does not wait for. It reads a cache the
    legacy client is writing, so it is torn, and its attempts may keep
    failing while the client evicts files, each one bringing the
    destination closer to the source; nothing reads the destination
    until the final pass.
2.  **Land.** The legacy client is stopped and read offline at the
    network, and the warm pass goes idle, each read at the head (§10.3,
    slice 34). Then `Stage('final', final=True)` changes the tag on both
    objects, which copies the final delta and the client state from a
    source nobody writes. The apply waits on `lastManualSync=final`,
    with a timeout that bounds a full copy, and the client, scaled to
    one, depends on the seed's source, so its update is issued only once
    the source's has finished. A land that times out fails the source's
    step, the client's update is skipped, and the client never starts on
    a partial cache. A red land is read, not re-applied:
    `lastManualSync` holding the land's tag means the pass is done;
    otherwise the pass is still running or failing, as the mover's logs
    say. **The client's start is where the network meets the new
    address**: the network reads the address from the client's own calls
    at its start, tests the port there, and holds the address while the
    client is online, so nothing is registered at the network, by the
    land or by any other step. A rollback stops the new client by hand,
    `kubectl -n hath scale deploy/hath --replicas=0`, and then reverts
    the land: the client's declaration goes back to zero and the tag
    back to the stage's tag before the land, and that warm pass may
    start while the client stops, which is harmless, since the next
    land's pass is the one waited for. A land after a rollback in which
    the legacy client served again takes a tag the pair has not recorded
    (storage.md §3.1). **Where the land's apply still waits on the final
    pass, a rollback cancels the deploy run first, and in every rollback
    nothing merges here until the land's revert has applied**: under the
    waiting apply a pass that ends late starts the client, and until the
    revert applies `main` declares the client started, so an apply of
    `apps` starts it where a cancelled land left it at zero, and may
    start it again where it was stopped by hand; either puts a client
    beside the restarted legacy client, two clients under one login. A
    cancelled apply leaves its lock and its pending operation, which
    framework/ci.md §3.3 clears before the revert can apply. **New
    rule**, landing in migration.md §2.
3.  **Cut.** The stage, the seed and the NAS claim are deleted, and
    nothing more: nothing is done at the network, and the client is not
    restarted. They are a migration layer of the component's own, and
    they go here: the client at one replica with no dependency, and the
    claim, which the seed never changed, left as it is. The NAS claim
    reclaims `Retain`, so the legacy data stays on the NAS until slice
    45 removes legacy hath. The cut merges at the sitting after the
    land's, a day or more later, on the readings of the first day of
    hath's soak (§5.9). Its revert is no way back: it declares the
    seed's pair again, as new objects whose first pass copies the NAS's
    stale cache over the live one under the running client. After the
    cut, the way back is the new client stopped by hand and the legacy
    client restarted, then a change that takes hath out of `apps` once
    its protected claim is released in state (§3.6).

*   **hath**: its client on the node the volume follows, its login
    ported, strict CPU limits, and the `hath` row. The legacy egress pods
    and their WireGuard keys do not port. **Data**: 50 GiB over the home
    uplink, a few hours. **Verified** by the client starting with no
    cache rebuild, the network's test of its address passing, and its
    outbound connections arriving from the reserved address.
    **Rollback**, at any step, restarts the legacy client on its NAS
    cache once the new client, if it came online, has its shutdown
    notification acknowledged in its log: a client that is not shut down
    properly holds its ID at its address for up to 24 hours, and the
    network refuses a start from another address until then.

### 5.5 Wave B

Every application of Wave B, assumed at the home site (§6.1), has
requests that fit the worker as it booted, so the wave needs no window.
Its land and its cut are two pull requests each (§10.3). The first land
takes what no stop holds back, the device relays, the doors and `mon`,
ahead of the stop; the second takes the three applications with a store
of their own, golinks, emailproxy and spoolman, behind it. The first cut
moves the public names, and the second deletes the rows of the retiring
LAN zone behind `physical`'s gate. Only those three applications are
stopped (§3.5): `haos` has no workload, the legacy server serves the
doors until their cut, and Grafana runs with the legacy monitoring.

**Each store is filled once its application has landed.** The new
Deployment is scaled to zero; a one-off pod of the application's user
mounts the new claim, and the legacy files are streamed into it with
`tar`, read on the legacy cluster by a one-off pod on the legacy claim's
node that mounts that claim read-only; the digest of the files' digests
is read on both sides; and the Deployment is scaled back to one. The
deploy workflow here is idle and nothing merges to `main` while a
Deployment is at zero, so no apply undoes the scale, the form §3.5
allows a stop made by hand. Each store is held open by one process and
golinks's image holds no `tar`, which is why the fill is a pod of its
own rather than the application's.

*   **golinks**: its row, `Route('go', lan=REWRITE)` at the land. The
    bare `go` is answered until the cut by the rule the `go` row of
    `LEGACY_VHOSTS` derives, so the row takes `lan=BARE`, the bare label
    and its form under `home.arpa`, which is how it is used, at the cut
    that deletes that row. **Data**: its store, filled from the legacy
    claim on the homelab host. **Verified** by a link followed through
    its full name at the LAN VIP; the bare name is read after the cut.
    **Cut**: the `go` vhost row, and `lan=BARE` on golinks's row.
    **Rollback** loses the links made since the land.
*   **emailproxy**: its configuration ported (§4.6), and the `imap` row,
    which Home Assistant's mail integration and the two host jobs are
    pointed at in the same window, on the LAN VIP. It
    serves TLS itself, as it does today, on a certificate from the
    cluster's issuer for the name it is dialed at, `imap.<zone>`, as the
    discovery server's is
    ([declarative/dns.md](../declarative/dns.md) §4 item 2). Each
    client is pointed at it with verification on, against the public
    roots: Home Assistant's integration with `verify_ssl`, and the host
    jobs with the name checked.
    **Data**: the token cache, filled from the legacy claim on the
    homelab host, so the account needs no fresh consent. The legacy
    proxy writes the cache back whole as it exits, so the fill reads it
    once the stop has left no pod terminating. **Verified** by Home
    Assistant reading the mailbox through it. **Cut**: none in DNS — the
    name is new. **Rollback** points the clients back.
*   **spoolman**: its `spool` row, on `media`, which the printer's
    `server` and Home Assistant's integration are pointed at once the
    name is cut. **Data**: the legacy claim is on the shared JuiceFS
    volume, read by a one-off pod held to the VPS, where the volume's
    metadata store is, and the copy is its database and the database's
    backups; its logs, the cache of the external filament database and
    JuiceFS's own files are left. **Verified** by `curl --resolve` at the
    balancer, where a request with no session is sent to the portal, and
    at the media VIP, where the interface answers with no gate and a
    socket upgrade answers; after the cut, by the printer reporting
    connected, its upgrade to a socket through `media-gw` included, and
    Home Assistant's integration loading through the name. **Cut**:
    `spool`'s legacy block, and its vhost row. **Rollback** loses the
    spool changes since the land.
*   **The Home Assistant backend**: the device relay of §4.1 behind
    the `haos` row, with Home Assistant's trusted proxies gaining the
    worker's address and Cloudflare's published ranges before the first
    land merges, held in its stored HTTP configuration, beside the
    overlay entry by which the legacy front reaches it.
    **Verified** by a sign-in at the balancer and one at the media VIP,
    each with `curl --resolve`, and each showing its sender's own
    address in Home Assistant's log. After the cut, a sign-in through
    the name shows the client's own address from outside, from a client
    on the Default LAN and from one on the IoT VLAN, and the worker
    serves both home clients. **Cut**: `haos`. `deploy.yml` has ended
    in the `alert` job since before the head (§10.3, slice 36), so no
    alert of this repository rides the name.
    **Rollback** reverts the cut; the legacy front answers until Wave
    B's retirement removes it, and the overlay entry leaves the trusted
    proxies with it. The retirement keeps the legacy `haos` Service and
    its Endpoints, through which the legacy monitoring's alertmanager
    posts until Wave C's head.
*   **The UPS card and thread-dashboard**: a device relay each (§4.1),
    behind the `ups` and `thread` rows, the card at
    `conventions.site.UPS_CARD` and thread-dashboard at the host's leg,
    `conventions.HOMELAB_HOST_LEG_IPV4`. Both names are new and
    home-only, so neither is held. The card's address is read at the
    head, and a `Reservation` row of `physical`'s controller census holds
    it ([physical/gateway.md](../physical/gateway.md) §4.2 rule 8).
    **Verified** by each page loading at the LAN VIP with
    `curl --resolve`, which is what proves the relay's TLS to the card
    and the host's leg answering the worker on 8480.
    **Cut**: none in DNS; the `ups` and `thread` rows of
    `LEGACY_VHOSTS`.
    **Rollback** restores the two rows.
*   **The doors**: the `StaticSite`'s NAS instance, its content copied
    once from the VPS's directory onto the NAS at the head. Its rows name
    the website co-host zone, served since Wave A2, and `jiahui.love`,
    which is not, so the cluster's DNS-01 token is minted again, scoped
    to `jiahui.love` too, on the tree of the land that adds that row, as
    its last commit before the merge: its scope is read from the census
    of the checkout it runs in ([credentials.md](../credentials.md) §1
    rule 6). The labels that alias `jiahui.love`'s apex — `www`, `gift`,
    `ji`, `peifeng` — reach the Gateway with no route. **Verified** at the balancer for each
    hostname. **Cut**: `games` and `game`, and `jiahui.love`'s apex,
    which takes the balancer's addresses as the website zones' apexes
    do.
*   **thread-dashboard** stays on the host, as ruled (§11.4): it needs
    multicast on the IoT bridge for its HomeKit names, which no pod has,
    and moving it would save 35 MB. Its name is a device row (above).
*   **Monitoring's name.** `mon` becomes a row of the monitoring
    component (rfc-007 §7.4), under the monitoring namespace's key:
    Grafana behind it with its single sign-on client, and `k8s-base`
    publishing its record. A stack that declares a public row's record,
    which the monitoring component does through `expose`, builds a
    Cloudflare provider and reads the `dns` stack's zone identifiers
    (rfc-007 §9.1), so `k8s-base` does both from the cut, the first
    apply in which `mon` publishes its name: the provider with the zones
    token, whose slot names `k8s-base` as a target and which reaches its
    stack file from `main` ahead of the land, and a StackReference to
    `dns` for the identifiers, the recorded use `apps` already makes.
    `dns`, `k8s-base` and `apps` share one passphrase, so no reader gains
    the token that does not hold it already (credentials.md §1).
    Grafana's values are a row of the census `conventions.sealed`,
    carried from the legacy Secret by the row's `record` from `main`
    ahead of the land (§4.6, credentials.md §1 rule 8).
    **Verified** by a sign-in to Grafana through its client at the
    balancer and at the LAN VIP. **Cut**: `mon`.

    > **Updated:** 2026-12-31. `k8s-base` builds the provider and makes no
    > StackReference to `dns`: each zone's identifier is in its row of
    > `conventions.ZONES` ([declarative/dns.md](../declarative/dns.md) §1).

**The legacy monitoring keeps running until Wave C's head**, because it
is what alerts on the legacy applications that have not moved — immich
and jellyfin — and on the legacy node they run on. It
stops with them, and its claim is kept cold until its retention would
have aged out, rather than running read-only for a history no rule
reads. The legacy cluster's own conditions are alerted on by nothing
after that: they end with the legacy applications they watched, and the
arrangement is recorded in row R12 (sources-of-truth.md rule 4).

The same cut takes the gateway's resolver and console names out of
`LEGACY_VHOSTS`, whose rows retire at Wave B: their public names have
had rewrites since `dns`'s first up. The transitional target of the
legacy forward-auth checks, whose last gated front is `spool`, outlives
the cut: `spool`'s way back is the legacy front behind those checks, so
the target, and the portal's endpoints for it, go with Wave B's
retirement at the end of its soak (§3.5, migration.md §0 rule 3).

### 5.6 Wave C

**The head** reads what the moves take from the legacy side, rehearses
immich's recovery, and moves the legacy GPU plugin to the iGPU, its
by-path mounts off (physical/homelab-host.md §3). Legacy immich and
jellyfin are restarted onto the iGPU and serve there. **The window** then
binds the A380 in one drained apply, since it replaces the worker's
domain. The import of the legacy series follows (migration.md §2.1), and
the head ends with **the stop**: legacy immich, jellyfin, shoko, the legacy monitoring
and the legacy mail relay, whose last senders those are (§3.5). With the
window first, the card is read in the guest while every legacy
application still serves, and a bind that fails stops none of them. The
GPU canary is declared in `apps` after the window, and the stop waits for
a run of it that passed (migration.md §2), so a card that is bound and
cannot do the work stops none of them either. The
legacy monitoring is also what alerts on the homelab host itself, so this
cluster's own alerts on that host come ahead of the stop.

**The land and the cut are two pull requests each** (§10.3). immich
lands first: its recovery and the GPU's first consumers are the wave's
risk, and its revert waits on neither jellyfin nor shoko, which land
after it. The public names are cut first, and the `tube` row of
`LEGACY_VHOSTS` after them, behind `physical`'s gate.

**The stores of jellyfin and shoko are filled as §5.5 has it**, each
streamed from its legacy claim's directory on the homelab host.

*   **immich**: its server and its machine-learning service, each
    requesting the A380 through what `k8s-base` offers when the wave
    opens; its queue store a Redis of its own; its database by recovery
    (§4.3) on the `vchord` image, with its extensions created on
    recovery as legacy creates them; its configuration rendered as
    legacy renders it, its client from the census, its mail through
    exim; its queue watchdog ported. **Data**: the library stays in
    place; the database by recovery, after a base backup taken once the
    legacy server has stopped. The legacy database itself keeps running,
    as what a rollback starts the legacy server on. **The recovery is
    rehearsed at the head**, before anything stops (migration.md §3).
    **Verified** by `curl --resolve` at the balancer and at the LAN VIP,
    a search answered by the model, and a video transcoded on the A380;
    after the cut, by an upload from a phone on each side of the split,
    one of them a video past the proxy's limit through the balancer.
    **Cut**: `photos`; the resolvers' declared list holds no rule for
    it, and the row's own `lan=REWRITE` publishes one. **Rollback** loses
    the uploads since the cut, which stay in the library on the NAS but
    outside the restored database.
*   **jellyfin**, in a namespace of its own, with its claim on `Media`
    read-only, `JELLYFIN_PublishedServerUrl` the one name as an `https`
    URL, and any known proxies its configuration states restated for the
    new pod ranges.
    **Discovery stays**, heard on the home segments (§4.1). A client
    broadcasts on 7359, which stays in its own segment, and only the
    host and the gateway sit on both home VLANs. The relay of the
    `jellyfin-discovery` row is a unit on the host, in aconfmgr:
    `socat` receives each broadcast, and a child sends it as a unicast
    to the row's port at the media VIP's address, both of which the
    unit copies from the row. The unit depends on no `k3s` unit, sets
    `TasksMax` and restarts on exit (§4.1). The host reaches the
    pool from its address on the Default LAN, the untagged server LAN of
    gateway.md §1, which rule 1 does not match. Jellyfin listens for
    discovery on every IPv4 address of the pod and answers each request's
    sender, so the reply comes back to the relay, whose child waits half
    a second for it, the default of `socat`, and sends it on to the
    client from the host's address on the client's own segment, the IoT
    VLAN or the Default LAN, so no reply crosses the gateway. What the
    reply hands the client is the one name: Jellyfin returns
    `JELLYFIN_PublishedServerUrl` as the server's address whatever the
    source, and a client then dials it on 443, which both VLANs reach at
    the media VIP. A saved address at the
    host's name and port is re-entered in the window as the row's name.
    **Data**: the database and settings, streamed, with any render
    node path they name checked against the worker's one GPU; the scrub
    previews and metadata are copied on the host, from the legacy claim
    onto the NAS paths the new pod mounts, which are made before the
    land. **Verified** by `curl
    --resolve` at the balancer and at the media VIP, a client on each
    VLAN listing the server by discovery, and a transcode on the A380;
    after the cut, by a television on each VLAN playing a title through
    the name. **Cut**: `tube`, and then its vhost row. **Rollback** points
    the unit back at the legacy LoadBalancer.

    > **Updated:** 2026-12-26. Jellyfin's claim on `Media` is writable, so
    > the server can delete media from its library
    > (`kluster.components.apps.jellyfin`).

*   **shoko**, in a namespace of its own, with its claim on `Media`
    read-only, kept for now as ruled (§11.4). **Data**: its
    configuration, streamed. **Verified** by its interface answering at the
    name. **Cut**: none in DNS, since the name is new.

**The soak proves the host's boot-time bind.** The window binds the card
on the running host, and the change-set that binds it ahead of the host's
`i915` acts only at a boot, so the host is restarted once inside the
soak, on a day the operator picks, recorded as a planned stop
(migration.md §0 rule 6). immich's recovery from the legacy store is
deleted there too, once its database holds a completed base backup of its
own and its restore drill has passed once by hand.

The VPS's last legacy ingress name is cut here. Its cancellation is the
decommission's (§5.8).

### 5.7 Wave D

**The head** starts once Wave C's soak has passed its gate and Wave C is
retired (migration.md §0 rules 3 and 6). While the legacy client runs, it
reads what the move is verified against: the client's torrent set,
seedwatch's report, and the entities of Home Assistant's integration. It
ends with **the stop** of seedwatch and then qbittorrent, both units of
the homelab host, which aconfmgr and yadm then hold stopped, so that
neither a boot nor an `aconfmgr apply` starts a legacy client again.

**Two clients never serve the same torrents.** Torrents reach the new
server only through the fill, and the fill reads a profile whose client
has stopped. Every way back reverts the land before a host unit starts,
after the cut's revert where the wave has been cut. Until that revert has
applied, both Deployments are held at no replicas and nothing merges here
but the reverts, since the program still declares one replica, and an
apply that writes the Deployment starts the new server again.

**The land is one pull request, behind the stop, with the forward in
it.** `Pulumi.physical.yaml` gains `qbittorrentOnWorker` beside the
wiring, so `physical` declares the peer port's forward at its gate, ahead
of `apps` in the deploy chain, and only once the legacy client can no
longer ask the gateway for a mapping of that port.

**`bt` lands published.** No record holds the name. Its legacy record
named the VPS, where nothing answered it, so its deletion takes nothing
from anyone, and it comes ahead of the VPS's cancellation, which would
otherwise leave the name on an address the installation no longer holds
(§5.8). The row is then not held (§3.3), and the wave cuts no public
name.

**The profile and seedwatch's records are filled as §5.5 has it**, each
streamed from its directory on the homelab host.

*   **qbittorrent**, with seedwatch in its namespace (workloads.md §4):
    `bt`, and its peer port, which the site's forward and pinhole land on
    the worker's own address (§4.1). **Data**: the whole profile; the
    payloads stay in place on the NAS. Every path the profile names is
    the same path in the pod, and the component merges the settings it
    owns into the profile at every start, port mapping off among them, so
    nothing in it is edited by hand. **Verified** by the new server's
    torrent set against the one read before the stop, by its interface
    from home and through the portal, and by peers connecting on both
    families. Home Assistant's integration is pointed at `bt` in the
    window. **Cut**: the `bt` vhost row.
*   **seedwatch**, whose image is built in `docker/`. It reaches
    qbittorrent's API with the server's API key, sealed for both pods,
    and the server exempts no address from its sign-in. **It lands
    deleting nothing**: its policy declares `dry_run` until the operator
    has compared its first report here with the one read before the stop,
    and a merge of that one value then sets it live. The comparison is
    what shows that hard links are counted through the NFS export as they
    were on the host: a file wrongly read as having one link is one that
    seedwatch would mark for deletion. **Data**: its audit and pass
    history. **Verified** by that comparison. **Cut**: its vhost row; its
    name is new, and on `lan` alone.

**The cut** is one pull request, once both are verified and seedwatch is
live, so that the soak watches seedwatch's first full cycle. The `bt` and
`seedwatch` rows are the last of `LEGACY_VHOSTS`, so the census empties
with this wave (migration.md §2). What renders the retiring LAN zone goes
at the soak's end, and so does the reach into that zone of the gateway's
ACME token: until then a revert of the cut serves a block whose
certificate the token can still renew.

**Rollback** reverts the land, by §3.6's steps for one, which takes the
forward with it, and then restarts the host units on the profile the stop
kept, which stays until the soak ends, with the units (row R13). It
loses what the new server did since: a torrent added here is unknown to
the legacy client, which counts on from its totals at the stop, and the
files of a torrent seedwatch reaped here stay deleted.

### 5.8 What the decommission inherits

When Wave D's cut has soaked, every application serves from the new
cluster, and what the waves leave is the decommission's:

*   the legacy cluster stopped and uninstalled, its retained-volume
    census finished, and with it **the CI runners a neighboring project
    runs on the legacy cluster**, which no document of this repository
    accounts for and which need a home before the uninstall;
*   the VPS cancelled: no application is served from it after Wave C's
    cut, and hath has left its egress since §5.4, but immich's legacy
    database runs on it, which is that wave's way back until its
    retirement removes it. The cancellation also waits until no zone
    holds a record of its address, and starts by reading the zones for
    one (migration.md §4, item 1); the records that still name it are
    the parked zones' web origin and its anchor;
*   with those records gone, nothing in `dns` points at the VPS, and the
    `Held` wrapper of §3.3 and its relation test are deleted;
*   the VPS's overlay roster entry removed;
*   the legacy Google Cloud Storage buckets and their ported
    credentials, read by nothing since the cuts;
*   the sealing key's rotation, which re-seals every ported ciphertext
    and deletes the legacy key (§4.6);
*   the worker's final size (§6.2), and with it the host memory left for
    what the operator runs beside the cluster.

### 5.9 The calendar

**Three durations, kept apart.** Construction and the bring-up cost
little while they run, because an idle cloud fleet is free and an idle
worker takes about 1.5 GiB of the host's memory. The bring-up needs
rfc-007's slices 9 to 11, and slices 3, 4 and 6 here for its last stages;
the rest of construction runs beside it. The live phase is what
coexistence costs.

| Phase | Elapsed | What sets it |
| --- | --- | --- |
| **Construction**: every pre-live slice of §10 merged | about 2 weeks from acceptance | The shape slices are one line of about a day each; the builds then run three at a time |
| **Bring-up**: physical/bring-up.md, from the window to its gate | about 4 days, of which 3 need the operator | The window's day, one day of `physical` and `dns`, and the readings of the first `up` |
| **Live**: the first land to the end of Wave D | **9 days** | The soaks below, with the operator on 7 of them |
| **Live**: the first land to the VPS's retirement | **12 days** | hath's soak, which starts on day 5 |

**A soak is the time a wave runs on the new cluster before the next
step spends its way back.** Each is the shortest that covers what the
wave cannot show on its first day:

| Wave | Soak | What it watches | What a shorter one would miss |
| --- | --- | --- | --- |
| A1 | 1 day | The first nightly backup of authelia's claim; a DMARC aggregate report showing the relay's mail aligned; the canary through a night | The first backup, and any DKIM failure: receivers report daily |
| A2 | 3 days | The first base backup and WAL archive to the backup bucket; roaming devices reaching syncthing through the balancer as they travel; the cloud pool under real load, as etcd's fsync with the applications' CPU limits; federation's backlog | A slow fault in the cloud pool, which hath would then land on, and a device that only roams days later |
| hath | 7 days, from the land's `Startup completed successfully` | The network's quality score and the client's static ranges, which recover over days; the reserved address staying the egress | A demotion the network applies slowly. This soak gates nothing but the VPS's cancellation, and it runs beside Waves B to D |
| B | 1 day | The first nightly backups; Home Assistant's integrations through a day | The first backups, and an integration that only polls daily |
| C | 3 days | The first base backup of immich's database and a by-hand restore drill; the machine-learning queues; the A380 under real transcodes; the host's bind of the card at a boot, by a restart of the host; the worker's memory at its peaks | The memory peak, which comes with a backlog of jobs and not at the cut; the VPS's way back goes when this ends |
| D | 2 days | Peers on both families; seedwatch's first full cycle, which has a day of grace built in | A reap that goes wrong after its grace period |

**hath's soak runs from its land**, from the line its client logs once
the network's test has passed: the client's start is where the network
meets the new address, and the cut restarts nothing and changes nothing
the soak watches. The cut merges at the next sitting, a day or more
later, on the soak's first day of readings.

**Every soak also holds the standing signals**: migration.md §0 rule
6's workload bounds, which are no restart loop, no kill for memory, no
workload short of its replicas and no run of the gate's ExternalAuth
errors. They are judged with the rest of the gate at the soak's end
and alert between soaks. The table lists what each wave watches beyond
them.

**The schedule these give**, with the operator present on the marked
days:

| Day | Step | Operator |
| --- | --- | --- |
| 0 | A1 land, verify, cut | yes |
| 1 | A2 land, verify, cut | yes |
| 4 | B land, verify, cut; hath's address in `physical`, and its stage; A2's removal | yes |
| 5 | hath land; B's soak ends | yes |
| 6 | C's window, land, verify, cut; hath's cut | yes, the whole day |
| 7 | D land, verify, cut | yes |
| 9 | C's and D's soaks end: Wave D is done | yes, a reading |
| 12 | hath's soak ends: the VPS can be cancelled | a reading |

**What sets the lower bound**, and what compressing each buys:

*   **Soaks are most of it**, and the nightly backup is what sets their
    floor: one night cannot be skipped for any wave that holds data
    without flying blind on its restore. Taking A2 to one night saves 2
    days, and spends the time a slow fault would have surfaced: the next
    wave lands on a cluster with the fault in it. Taking C to one night
    saves nothing on Wave D's end, which D's own soak sets, and gives up
    C's way back through the VPS a day after the cut.
*   **Hath's soak sets the VPS's date.** Taking it to 4 days cancels the
    VPS on day 9, the same day as Wave D. A demotion that shows after
    that has no old address to return to, only a repair on the new one.
    It saves 3 days of a $30 bill, about $3; the choice is the operator's
    and cheap either way.
*   **Data copies are no bound.** Every claim is small, and the one
    large move, hath's warm copy, runs ahead of its window.
*   **Worker growth is one window**, Wave C's (§6.2), so it costs one
    drained apply, and that day is the one that needs the operator
    throughout.
*   **The operator's presence is the real constraint.** The schedule is
    seven days of presence inside ten, and a wave moves only when the
    operator can read its verification. If those are weekends alone, the
    same steps take about four weeks, and the soaks stop mattering.
*   **What runs in parallel already:** B beside hath, and D beside C's
    soak. D could land before C, since nothing joins them. Running A1
    and A2 together saves a day and removes the night between the
    service everything signs in through and everything that signs in.

--------------------------------------------------------------------------------

## 6. Memory

### 6.1 The budget, and the per-app sizing

The host has 31 GiB. Before the worker starts, on the reading of
2026-11-05, 12.3 GiB of it is available, with Home Assistant's machine
at 4.1, legacy k3s's server at 2.6 and its pods at 5.6. The worker boots
at 10 GiB and leaves about 2.3. What it can grow by after that is what
legacy releases, less a margin of 1 GiB.

**Two ceilings matter.**

*   **While the waves run**, the legacy server and what stays on it —
    its system pods and the idle CI runners of §5.8, about 3.6 GiB
    together — stay resident. At Wave C's window, with legacy's
    applications stopped, the worker can reach about 16 GiB, about 14.5
    of it allocatable to workloads. The runners are the assumption: one
    under load has taken up to 6 GiB, so this holds only while the
    neighboring project's dispatching stays paused, as the operator has
    ruled for the waves, or the runners are capped through Wave C's
    window and soak.
*   **After the decommission**, legacy releases the rest, and the worker
    could reach about 19 GiB, short of nodes.md §4.2's 20 GiB, which was
    written against the August measurement.

**The applications fit under the transitional ceiling.** Requests are
sized from what each runs at, as workloads.md §1 asks, and the peaks
below are the reference for each limit (cluster/migration.md §0 rule 7):
the legacy cluster's, save in the row of syncthing, where the peaks of
syncthing and the WebDAV server were read on this cluster, and those of
qbittorrent and seedwatch on the homelab host. The legacy requests,
immich's 4 GiB among them, were not sized so. The database of immich is
on the VPS today, so its move adds to the host, where the rest of the
table replaces what legacy releases.

| At the home site, assumed | Today, peak | Request | Limit |
| --- | --- | --- | --- |
| authelia and its Redis | 0.47 GiB | about 0.14 GiB | |
| Monitoring, from M2 | | 0.7 GiB | |
| Monitoring's history store | | 0.15 GiB | |
| exim, and Wave B's applications | | 0.3 GiB | |
| immich's server | 1.0, 4.1 GiB | 1.0 GiB | 12 GiB |
| immich's machine learning | 0.3, 4.0 GiB | 0.3 GiB | 6 GiB |
| immich's database and Redis | 1.0 GiB | 0.36 GiB | 2.1 GiB |
| jellyfin | 0.7, 3.5 GiB | 0.66 GiB | 6 GiB |
| syncthing, the WebDAV server, qbittorrent, seedwatch | 0.7, 1.2 GiB | 0.68 GiB | 3.4 GiB |
| shoko | 0.8 GiB | 0.62 GiB | 1.5 GiB |
| **Total** | **every peak at once: about 16.2 GiB** | **about 4.9 GiB** | |

> **Updated:** 2026-12-25. Monitoring requests 1.2 GiB, not 0.7, and the
> total is about 5.4 GiB. The request follows what its containers run at,
> and the recent metrics store alone runs at 0.5.
> [cluster/nodes.md](../cluster/nodes.md) §4.4 has the figure.

A row of two figures under "Today, peak" gives what the application runs
at and then its peak, and a row with no peak counts in the total at its
request. The requests take under a sixth of the worker's 32 GiB, and
every peak at once about half of it. Those peaks do not fall together,
and the limits bound each. **Two of the peaks are no ceiling.** The
server of immich was killed at 4 GiB, its legacy limit then, by a
backlog of media jobs at full concurrency, so its limit is 12 GiB, and
such a backlog could take up to 7.9 GiB more than the table's peak. And
no reading shows where the growth of qbittorrent's memory ends: it could
take up to 1.4 GiB more, to its limit of 2 GiB. Every peak at once would
then come to about 25 GiB, which the worker holds. The table is an
estimate by an assumed placement (nodes.md §1.1): a pod a fact or a
declaration holds at home is counted there, and the scheduler may place
a pod with no site constraint elsewhere. VolSync's movers stand outside
the table: about a dozen run at 03:00 for minutes, a few hundred MB each
by estimate, which the first week reads. **So the per-app sizing does
not trigger the conditional ruling of §11.2**, on these numbers; Wave
C's reading decides it (§6.3).

### 6.2 Growing to fit, in windows

**The worker grows to fit, not to absorb.** A window grows the worker by
what the next wave's requests and their headroom need, capped by what
legacy has released; whatever legacy releases beyond that stays with
the host. That keeps the end-state size a decision of the
decommission's rather than a side effect of the waves, and leaves the
host room for what it runs beside the cluster. **New rule**, landing in
migration.md §0 rule 4 and nodes.md §4.2.

A growth is a commit to `HOMELAB_MEMORY_GIB` and an apply of `physical`
that replaces the domain, so it is a drained window and a pull request
of its own. **One window is enough.**

*   **Waves A and B** need none. What A puts on the worker is small, and
    B's requests fit the worker as it booted.
*   **Wave C's window** grows the worker from 10 GiB to about 16, for
    Wave C and Wave D together, and it is also the A380's bind, which
    replaces the domain anyway.
*   **Wave D** needs none: qbittorrent and seedwatch take 0.6 GiB.

### 6.3 What is verified before the window grows the worker

Each item is read and recorded on the wave's issue before the growth
commit merges:

1.  every application of Wave B has been cut and has soaked;
2.  each of their legacy workloads has been removed in kluster-code,
    not merely stopped (§3.5), so nothing can start it again;
3.  the host's available memory, read with the ZFS cache at its floor
    and the CI runners at the load they will carry through the wave,
    covers the growth with a margin;
4.  the worker's requests after Wave C's land, and its peaks, read
    against the allocatable the growth gives, leave the headroom §6.1
    assumes. Where they do not, the wave waits, and §11.2 is asked.

### 6.4 Rollback across a growth

A growth spends memory a legacy application needs to start again. **So a
rollback after the growth is the window reversed**: drain the worker,
shrink the domain by the commit's revert, start the legacy application,
then run §3.6's rollback. It costs a drained window, which restarts
every workload on the worker. Wave C's window stops legacy immich,
jellyfin and shoko and grows by what they free, and a rollback restarts
them on the iGPU, which kluster-code moved them to at the head, once the
worker has given the memory back. **New rule**, landing in migration.md
§0.

--------------------------------------------------------------------------------

## 7. What is already conformant

*   **The rewrite derivation** in `dns`, which already answers a row on
    a home Gateway at that Gateway's VIP; §4.1 changes the type it reads
    and not what it does.
*   **`conventions.backup`** has the retention classes, the bucket and
    the repository layout every backed claim and database uses, and
    `physical`'s `BackupBucket` already declares a writer scope per
    namespace and family.
*   **`conventions.NODE_VOLUMES`** declares `hath-cache`, and `physical`
    attaches it.
*   **`conventions.sealed.DKIM_EXIM`** and the `credentials` command
    that records it carry the mail relay's key across.
*   **`conventions.gateway.LEGACY_VHOSTS`** already gives each LAN-zone
    name the wave that deletes it.
*   **The self-built images** for the database operands, emailproxy and
    golinks are built multi-architecture by `images.yml`.

--------------------------------------------------------------------------------

## 8. What does not propagate

*   **From dns.md §6, a migration as three files in one pull request.**
    Rule 1's verification needs a merge between the deploy and the cut
    (§3.2).
*   **From framework/ci.md §3, `up-apps` after `up-k8s-base` alone, and
    `up-k8s-base` beside `up-dns`.** Both follow `up-dns` (§3.4).
*   **From migration.md §0 rule 1, scaling the legacy application down
    by hand.** kluster-code's deploy would undo it (§3.5).
*   **From migration.md §0 rule 4, growing the worker by everything
    legacy frees, toward 20 GiB.** It grows to fit (§6.2), and nodes.md
    §4.2's 20 GiB is not reachable on the measured host (§6.1).
*   **From migration.md §2, nodes.md §4.1 and row R13 of
    sources-of-truth.md, thread-dashboard into the cluster.** It stays on
    the host (§11.4).
*   **From migration.md §2, exim in Wave B, and the legacy mail relay
    stopping with its successor's land.** The new relay moves in Wave
    A1, and the legacy one stops with its last sender (§3.5, §5.2).
*   **From migration.md §2, hath last of the applications, in a Wave E
    of its own.** It moves after Wave A2 (§5.4).
*   **From migration.md §2, the legacy Prometheus kept running
    read-only.** It runs until Wave C's head for the alerts, and is then
    kept cold (§5.5).
*   **From migration.md §3, rsync over SSH into the target claim.** A
    Talos node has no SSH server; the stream runs through the API server
    (§5.3).
*   **From migration.md §3, no copy for any shared-JuiceFS data.** False
    of the WebDAV server's own files and spoolman's database (§5.3, §5.5).
*   **From migration.md §2 and §3, the cloud syncthing replica.** Its
    role was a reachable port, which the balancer gives the NAS instance,
    so syncthing and the WebDAV server move in Wave A2 (§4.1, §5.3).
*   **From rfc-003 §6, `Exposure` as one field of one enumeration.** Its
    argument against independent flags stands, and two dimensions meet
    it better: a row that reaches nobody is refused where it is
    constructed (§4.1).
*   **From rfc-007 §5.3 and §4.4, the census's `Answerer`, and each
    `lan` VIP held by one Service.** The Gateways' ports leave the census,
    and a raw home port shares its Gateway's VIP (§4.1).
*   **From cluster-infra.md §2, every listed application behind the gate
    on every side.** The gate is `internet`'s (§4.1).
*   **From gateway.md §4.2, one enumerated allow from the IoT VLAN.**
    Rule 1 stands, and Home Assistant's address reaches the whole pool
    ahead of its drops (§4.1).
*   **From rfc-007 §9.1, a namespace admitting the `ingress` entity and
    nothing else from outside it.** A `Port` admits `world` on its own
    port (§4.1).
*   **From architecture.md §3.5 and nodes.md §2.1, large syncs never
    routed through a metered cloud path.** A roaming device's sync
    crosses the cloud's egress, inside the 10 TB allowance, by the
    operator's ruling (§4.1).
*   **From workloads.md §2 and §3, `backed_pvc` and its `STANDARD`
    default, and from storage.md §3.1, moving a volume through the
    bucket.** There is one `claim`, whose retention is required and
    includes `off`, and a move is `rsync-tls` with no backup, so a move is
    no longer a restore drill; operations.md §4's drill stands (§4.2).
*   **From storage.md §6, a static `local` volume over a node volume.**
    A node volume is a `local-path` pool (§4.2).

    > **Updated:** 2026-12-26. storage.md §6 has the static volume, and
    > there is no such pool.
*   **From workloads.md §3, the freshness rule's labels coming from the
    helper.** VolSync's metrics carry no class or sync time (§4.2).
*   **From workloads.md §2, thumbnails on `local-path`, and hath's client
    state under VolSync.** The thumbnails are too large and stay with the
    library; hath's state is 13 KB beside its cache (§4.2).
*   **From rfc-007 §3.2, a consumer of a sealed value merging after its
    value exists, and from style/pulumi.md, absence stopping the run at
    the read, for the length of the bring-up.** It merges ahead of the
    cluster and waits for the value (§10).
*   **From workloads.md §4, the LAN-device backend as a selectorless
    Service.** A cloud node's Envoy cannot reach the endpoint. The
    machine is the `device` of its `Exposure`, and a relay on the worker
    backs its routes (§4.1).
*   **From physical/gateway.md §1.5 and `LEGACY_VHOSTS`, the UPS card as
    the row no wave moves, on the gateway's proxy until Wave D.** Its
    name and thread-dashboard's are device rows at `lan-gw`, cut in Wave
    B, and the gateway's proxy answers the gateway's own names alone
    once `LEGACY_VHOSTS` is empty (§4.1, §5.5).
*   **From nodes.md §4.1 and the host's unit, the discovery relay as
    plumbing declared on the host alone.** Its row states the port and
    the Gateway, as `Heard`, and the unit copies that row (§4.1, §5.6).
*   **From the legacy immich database, two instances.** One (§4.3).
*   **From the legacy charts, the immich and Redis releases.** The
    components declare their workloads (§5).
*   **From the legacy egress pods, hath's WireGuard gateway.** hath
    leaves by its node's address (§5.4).
*   **From the legacy LAN load balancers, most raw ports.** §4.1's table
    keeps the ones with no name to use, and §4.7 lists the rest.
*   **From rfc-007 §6.2, the strict scope of every value `credentials`
    seals.** The writer keys are sealed namespace-wide, one ciphertext
    per namespace for every repository Secret in it (§4.6).
*   **From credentials.md §4, "a new volume will need no `credentials`
    run".** True of a volume in a namespace that already backs up; a
    namespace that starts backing up needs `physical`'s scope and a seal
    (§4.6).
*   **From rfc-007 §6.3, the legacy key's channel left open.** It is a
    one-off carry with a register row, retired at the decommission
    (§4.6).
*   **From architecture.md §3.2, the dedicated VIP on a secondary
    private address.** It is the node's primary private address (§5.4).
*   **From rfc-007 slice 5's test, `apps` reading nothing across a
    StackReference.** It reads the `internet` pool's members (§4.1).

--------------------------------------------------------------------------------

## 9. The documents this content lands in

| Document | What lands there |
| --- | --- |
| [cluster/migration.md](../cluster/migration.md) | migration.md §0 rule 1: build, land, verify, cut, the stop and removal in kluster-code, and the legacy services that outlive their successor's land, from §3. migration.md §0 rule 4: growing to fit, the windows, the reading before each growth and the rollback across one, from §6. migration.md §1: the legacy key's carry and the writer keys' seal, from §4.6. migration.md §2: `haos` on a device relay in the cluster, with its home side on `media`, the UPS card's and thread-dashboard's names cut in Wave B, exim at Wave A1's head, syncthing and the WebDAV server in Wave A2, hath after it, one window at Wave C, the legacy monitoring until Wave C's head, and thread-dashboard staying on the host, from §5 and §11.4. migration.md §3: the stream through the API server, recovery from the legacy store, the JuiceFS row's replica gone and its two copies, from §4.3 and §5. migration.md §4: what the decommission inherits, from §5.8 |
| [cluster/nodes.md](../cluster/nodes.md) | nodes.md §2.1: large syncs, from §4.1. nodes.md §4.1: thread-dashboard stays on the host, with its name served through a device relay, and the discovery relay is the unit of its `Heard` row, at the media VIP, from §4.1, §5.6 and §11.4. nodes.md §4.2: the transitional and end-state ceilings, and the end state as the decommission's decision, grown to fit, from §6 |
| [declarative/workloads.md](../declarative/workloads.md) | workloads.md §1: a component receives its `Exposure` and merges unwired, one `Port` shape, the gate on `internet`, a raw port's allow, the discovery server, from §3.1 and §4.1. workloads.md §2: `claim` with its required retention and `off`, `cloud-block-<row>`, and the thumbnails, from §4.2. workloads.md §3: the namespace's sealed writer key in each repository Secret, and where freshness is read, from §4.2 and §4.6. workloads.md §4: the block-volume application over `local-path`, the dedicated-VIP pattern on the node's primary address, one database instance with recovery and the drill, the static site's apex, the single sign-on census, and an end the data plane does not reach as `device` or `Heard`, with the device relay in place of the selectorless backend, from §4 and §5.4. workloads.md §5: a ported ciphertext keeps its namespace, from §4.6 |
| [declarative/dns.md](../declarative/dns.md) | dns.md §1: the order of the stacks' applies, and the reference `k8s-base` makes, from §3.4 and §5.5. dns.md §2: an apex row's record is the web origin, from §4.1 and §4.5. dns.md §5: the composed declaration, one name per service, `Held`, bare names, ports' rewrites, the redirect to a raw port, and the census with every `Held` taken off, from §3.3 and §4.1. dns.md §6: the cut's pull request and the land's, from §3.2 |
| [declarative/README.md](../declarative/README.md) | §2: the StackReferences `apps` makes for the pool's members and `k8s-base` makes for the zone identifiers, from §4.1 and §5.5 |
| [framework/rfc.md](../framework/rfc.md) | rfc.md §2: an intention is read from what is declared, and a reading is evidence for it, from §4.1 |
| [framework/ci.md](../framework/ci.md) | ci.md §3: `up-k8s-base` and `up-apps` after `up-dns`, from §3.4 |
| [sources-of-truth.md](../sources-of-truth.md) | sources-of-truth.md §3: a component that has not migrated is not wired, from §3.1. Note N4 replaced by its answer, from §3.2 and §3.4. Rows R12 and R13: each flip is a cut, and its pull request edits the row; R12's arrangements, from §5.5 and §5.6; R13 without thread-dashboard, from §11.4 |
| [cluster/architecture.md](../cluster/architecture.md) | architecture.md §3.2 and §3.5: hath's address and egress on its node's primary private address, from §5.4. architecture.md §3.4: Home Assistant's reach, and `haos` among the names `media-gw` answers, from §4.1. architecture.md §5.1: the device relays reaching Home Assistant on the IoT VLAN, the UPS card on the Default LAN and the host's leg on the cluster VLAN, from §4.1. architecture.md §3.5: large syncs, from §4.1. architecture.md §3.6: the two dimensions, and the raw home row on its Gateway's VIP, from §4.1. architecture.md §3.6 and §6.7: a TLS passthrough is dropped beside the zone's wildcard listener, so the discovery server is a raw port on 8443, with a redirect to it on 443, from §4.1 |
| [declarative/physical.md](../declarative/physical.md) | physical.md §1: the reserved address on the node's primary private address, and no secondary address, from §5.4. physical.md §2: the node volume's label, which its class's allowed topology matches, from §4.2. physical.md §6: a claim made with the volume unmounted stays pending, from §4.2 |
| [declarative/cluster-infra.md](../declarative/cluster-infra.md) | cluster-infra.md §1.1: the writer keys' channel, from §4.6. cluster-infra.md §2: the canary as built with authelia, the apex listeners, a pod's device and route MTU and the discovery mode, from §4.1 and §5.2. cluster-infra.md §3: the `mon` route and the Cloudflare provider of `k8s-base`, from §5.5 |
| [credentials.md](../credentials.md) | credentials.md §3: the alert webhook as Home Assistant's own address, the writer keys' sealed delivery, the zones token's `k8s-base` target, the legacy sealing key's row, from §4.6 and §5.5. credentials.md §4: the seal of the writer keys from `physical`'s state, and the sentence on a new volume, from §4.6 |
| [cluster/storage.md](../cluster/storage.md) | storage.md §2: the two kinds of claim and `cloud-block-<row>`, from §4.2. storage.md §3.1: a move by `rsync-tls`, from §4.2. storage.md §3.3: `off` has no undo, from §4.2. storage.md §6: a node volume as a `local-path` pool, from §4.2. storage.md §5: one database instance, its archive under its name, and the restore drill in place, from §4.3 |
| [operations.md](../operations.md) | operations.md §4: alertmanager's post to Home Assistant's own address, from §4.1; the database restore drill and the authentication canary built, from §4.3 and §5.2; its paragraph dated 2026-09-25 corrected by slice 11, which edits that section: the reason it gives for no drill running, that no job in the operations repository starts until the Actions billing of Aetf/kluster-ops#393 is restored, ended when that issue closed on 2026-10-26, and the paragraph says what runs and what is not built as of the slice's merge |
| [physical/gateway.md](../physical/gateway.md) | gateway.md §1 and §1.5: the UPS card's and thread-dashboard's rows leave `LEGACY_VHOSTS` at Wave B's cut for device rows, and the proxy answers the gateway's own names alone once that census is empty, from §4.1 and §5.5. gateway.md §4.2: Home Assistant's allow, "a single host as a literal" narrowed to destinations, the peer rows read the census, and the names the media VIP answers as the rows on `media`, `haos` among them, from §4.1. gateway.md §4.3: the sentences that call a television the sole IoT-originated flow, from §4.1 |
| [physical/homelab-host.md](../physical/homelab-host.md) | homelab-host.md §2: the host's leg on the cluster VLAN answering the worker on thread-dashboard's port, and the heard relay as a unit of the host whose command is its row's port, group and VIP, under a task ceiling and a restart, from §4.1 and §5.6. homelab-host.md §3: the A380's bind in Wave C's window, with the growth, from §5.6 and §6.2 |
| physical/bring-up.md | The runbook is written beside this RFC by a pull request of its own (Aetf/kluster#663), and no slice here creates it. It states: an absent sealed value stops the run at its read, the values sealed at its stage 6, from §10. The sealed values arriving as one commit to the stack file, from §10. The uplink's MTU read, and UDP through the balancer tried at the gate, from §4.1. The volume's size read, from §4.2. The last stage carrying the legacy sealing key and sealing the writer keys, from §4.6 |
| [cluster/security-audit.md](../cluster/security-audit.md) | The worker's address and Cloudflare's ranges in place of the gateway pod range in Home Assistant's trusted proxies, the home side adding none, `haos` answering on the IoT VLAN at the media VIP, the client Home Assistant sees on each path, what it sees where the balancer does not preserve the source, and the residuals that a pod on the worker, or a sender inside Cloudflare's ranges, can assert a client address, from §4.1. The restic password in clear in each repository SealedSecret and in the etcd snapshots, with its actor and why it opens nothing, from §4.2 |
| [style/pulumi.md](../style/pulumi.md) | "Data": the composed declaration in place of `Exposure` as its example, from §4.1. "Layering": the StackReference uses `apps` and `k8s-base` gain, from §4.1 and §5.5 |
| [rfc-003](rfc-003-dns-and-github-stacks.md) | The status header: the enumeration and the route row replaced by the two dimensions, from §4.1 |
| [rfc-007](rfc-007-k8s-base-and-apps.md) | rfc-007 §3.2, §14's slices 9 to 12 and the status header: the order of the sealed values, and the cut of slice 12, from §10. rfc-007 §4.4, §5.3 and §9.1 in the same header: the VIP's sharing on `lan-gw` and `media-gw`, the census's shape and a raw port's allow, from §4.1. Slice 12's `route`, from §10. rfc-007 §7.1 and slice 11: the worker as a requirement of alertmanager's route to Home Assistant, and the placement test, from §4.1 and §10. Those edits ship with their slices, not in this document's pull request |

--------------------------------------------------------------------------------

## 10. How we get there

**Pre-live** means built and tested against Pulumi's mocks and fakes,
with nothing live; such a slice merges as soon as it is ready, and
changes nothing deployed (§3.1). **Live** means the slice needs the
running cluster, a sealed value, a window or an operator, or its merge
changes what is deployed.

Each slice's **After** line names the slices it depends on and every
slice it shares an owned path with, so two slices whose lines do not
reach each other can run at once. The shape slices 3 to 9 form one line,
because each adds a census, its invariants or a section of workloads.md,
and slice 49 sits in it between slices 6 and 7, sharing workloads.md
with them.
The build slices, 10 to 23, own their own package and test module and
nothing shared unless their line says so, and run together once their
shapes have merged. The pin files pass down one line: slice 2, slice 48,
and the pull request of slice 23 that pins seedwatch. A land owns
`Pulumi.yaml` too, and comes after every build (§5.1).
`docs/framework/ci.md` is serialized, so the slices that touch it go one
at a time. A slice of rfc-007 still open counts too: where one
shares an owned path with a slice here, the line names it.

**What of rfc-007 runs ahead of this list.** Slices 9, 10 and 11 merge
pre-live, ahead of the window, with their sealed values arriving later
as one commit to the stack file: physical/bring-up.md says how, and it
is what stops coexistence time being spent waiting on code. Each is
a detail move rfc.md §5.2 provides for, nothing having been built from
them yet: the pull request that builds the first of them edits rfc-007
§3.2 and §14 in place, and the status header gains a dated `Updated:`
line.

**rfc-007 slice 11 gains a placement test.** rfc-007 §7.1 runs
monitoring on the worker, the one node with a route to Home Assistant
(§4.1), which makes the placement a requirement: slice 11 ships a test
that fails when alertmanager can schedule elsewhere, and edits rfc-007
§7.1 in place to add the reason, as rfc.md §5.2 provides.

**An absent sealed value stops the run at its read**, as
style/pulumi.md's rule has it, naming the value, its namespace and the
command that seals it (`kluster.lib.k8s.AbsentSealedValue`). Until
rfc-007 slice 13's gate had passed, a dated exception declared no
SealedSecret for an absent value and warned at the run instead: rfc-007
slice 9 built it, with a test of the absent path, and the last step of
slice 13 deleted it, with a test of the refusal that replaced it.
physical/bring-up.md §1 states where the values are sealed.

**Slice 12 is cut.** Its application base — the namespace at `restricted`,
the route label, the default-deny policy and the admission of the
Gateways — depends on nothing below and can start now. `route` and the
census's rows wait for slices 3 and 4 here, since they are the
declaration of §4.1, and the echo server waits for those. The pull
request that builds the base records the cut the same way, editing
slice 12's entry in rfc-007 §14 in place.

**What changes for slice 12 is what `route` takes.** It takes a `Route`
from an application's `Exposure` in place of a row with an `Exposure`
field, and emits one `HTTPRoute` for each of `internet`, `lan` and `media`
the row sets. Its test stands as written, with "the gateways the
exposure selects" now the fields the row sets, and a record published
only where `internet` is set, which `expose` declares beside the routes
(`public_records`, rfc-007 §9.1). The echo server's row is
`Route('echo', internet=Direct(…))`, in an `Exposure` of its own, off
the proxy as rfc-007 §9.2 puts it, and dns.md §5's one route helper is
`expose(exposure)`. `Route`'s `exposure`,
`proxied`, `extras`, `public` and `lan_side` go, with the enumeration.

### 10.1 Pre-live: the mechanisms and the shapes

**Slice 1: the deploy order, and the migration plan.** Pre-live.
**After** rfc-007 slice 11, which owns `docs/cluster/migration.md` too.

*   **Done means**: `up-k8s-base` and `up-apps` each need `up-dns` and
    run whatever its result, `up-k8s-base` when the `physical` gate
    passed and `up-apps` when `up-k8s-base` succeeded; ci.md §3 says so,
    with the reason (§3.4); dns.md §1 states the order; migration.md and
    nodes.md state this design, as §9 lists for them.
*   **Owned paths**: `.github/workflows/deploy.yml`,
    `docs/framework/ci.md` (serialized), `tests/test_workflow_shape.py`,
    `docs/cluster/migration.md`, `docs/cluster/nodes.md`,
    `docs/declarative/dns.md` (§1).
*   **Tests that fail without it**: both jobs name `up-dns` among their
    needs (drop it from one); each job's condition, evaluated over every
    result its needs can take, runs it exactly when its own gate passed,
    whatever `up-dns`'s result (require `up-dns` to succeed).

**Slice 2: the image pins.** Pre-live. **After** rfc-007 slice 12's echo
server, if it is open, which pins its image in the same file.

*   **Done means**: every image the waves' components run is a
    `versions:image-<name>` pin in `Pulumi.yaml`, at the version §5
    states, or at its current release where no legacy component runs
    it, and Renovate opens a pull request for each one's next
    release under `renovate.json5`'s rules. An image built in
    `docker/` is pinned by slice 48 where a legacy component runs it,
    and otherwise by the slice that adds it to `docker/`.
*   **Owned paths**: `Pulumi.yaml`, `renovate.json5`,
    `tests/test_versions.py`, `tests/test_images.py`.
*   **Tests that fail without it**: each new pin parses (write one that
    does not parse); the existing renovate fixture tests, with a pin of
    each new image's scheme (drop the rule a scheme needs).
*   **Unproven live**: that each cloud-pool image runs on arm64, which
    the slice reads from each pinned manifest's platforms.

**Slice 48: the pins of the images built in `docker/`.** Pre-live.
**After** slice 2, and rfc-007 slice 12's echo server, if it is open:
each pins in the same file.

*   **Done means**: every image built in `docker/` that a legacy
    component runs is a `versions:image-<name>` pin in `Pulumi.yaml`, at
    the version §5 states: the `pgcron-cnpg` and `vchord-cnpg` operands,
    golinks and emailproxy. A pin's tag is the one `images.yml`
    published for that version, which ends in a fingerprint of what the
    image was built from (framework/ci.md §4), with that tag's digest.
    Where the registry serves more than one build of the version, the
    pin takes the latest, which is the build `main`'s files name for as
    long as `main` builds that version. Renovate opens a pull request
    for each one's next version, under a `versioning` in
    `renovate.json5` that matches the fingerprint without capturing it.

    > **Updated:** 2026-12-24. A pin names the version's tag, which ends in
    > no fingerprint, with that tag's digest. A build's own tag does not
    > say that a newer build of the same version exists, so a pin of one
    > stayed on it until somebody looked.
    > [framework/ci.md](../framework/ci.md) §4 has the form, and which
    > images keep a `versioning`.

*   **Owned paths**: `Pulumi.yaml`, `renovate.json5`,
    `tests/test_versions.py`.
*   **Tests that fail without it**: slice 2's, over these pins: each
    parses (write one that does not parse), and the rules offer each
    image's next version (drop the `versioning`).
*   **Unproven live**: that Renovate reads a fingerprinted tag as the
    model in the tests does, which its first run after the merge shows
    on a pin whose next version the registry serves.

    > **Updated:** 2026-12-24. No pin's tag is a fingerprinted one, so
    > nothing depends on how Renovate reads it.

**Slice 3: the exposure declaration.** Pre-live only ahead of the first
full `physical` apply: its row removal changes `physical`'s plan, so
after that apply its merge waits at that stack's gate, and the chain
with it, once. **After** slice 1, the application base of rfc-007 slice
12. The resolvers'
declared list, Aetf/kluster#454, is held for R2's flip and rebases onto
this slice.

*   **Done means**: `conventions.routes` holds §4.1's types, `Held` and
    `EXPOSURES`, with the `Port` rows of §3.1; the enumeration, `Extra`,
    `Srv` and `SELF` are gone; `conventions.cluster` holds
    `GATEWAY_PORTS`, and `PUBLIC_PORT_CENSUS`, `Answerer` and
    `QBITTORRENT_PEER_PORT` are gone; every reader derives what it did
    from the new rows: `dns`'s rewrites, `served_zones`, the balancer's
    listeners, the node firewall's openings, the Gateways' listeners and
    `SiteFirewall`'s peer rows, and Home Assistant's allow ahead of rule
    1's drops, from `conventions.site.HOME_ASSISTANT`; dns.md §2, §5 and
    §6, sources-of-truth.md §3 and note N4, `legacy.py`'s module
    docstring, gateway.md §4.2 and §4.3, architecture.md §3.4,
    style/pulumi.md ("Data"), and rfc-003's status header are true.
*   **Owned paths**: `src/kluster/conventions/routes.py`,
    `src/kluster/conventions/cluster.py`,
    `src/kluster/conventions/site.py`,
    `src/kluster/conventions/__init__.py`,
    `src/kluster/components/dns/rewrites.py`,
    `src/kluster/components/dns/legacy.py` (its docstring),
    `src/kluster/components/cloud/nodes.py`,
    `src/kluster/components/talos/__init__.py`,
    `src/kluster/components/gateway/unifi.py`,
    `src/kluster/components/cilium/`, `tests/test_conventions.py`,
    `tests/test_dns_rewrites.py`, `tests/test_dns_records.py`,
    `tests/test_dns_stack.py`, `tests/test_sealing.py`,
    `tests/test_cloud_nodes.py`, `tests/test_talos_config.py`,
    `tests/test_unifi.py`, `tests/test_front_door.py`,
    `docs/declarative/dns.md`, `docs/declarative/physical.md`,
    `docs/declarative/cluster-infra.md`, `docs/sources-of-truth.md`,
    `docs/physical/gateway.md` (§4.2 and §4.3),
    `docs/cluster/architecture.md`, `docs/cluster/security-audit.md`,
    `docs/style/pulumi.md`, `docs/framework/rfc.md`,
    `docs/rfc/rfc-003-dns-and-github-stacks.md`.
*   **Tests that fail without it**: rows of the test's own, one of each
    shape, derive §4.1's table's consequences, Gateway by Gateway,
    against literals (derive the rewrite from the wrong Gateway; add a
    certificate zone for a `Passthrough`); a row with no Gateway, an
    `Exposure` with nothing in it, `lan` and `media` on one row, an
    empty reason, an empty zone set, an empty host, `@` as a host, two
    `Route`s in one `Exposure` with one on `internet` alone and one on a
    home Gateway alone, held or not, a device beside a row that is
    neither a `Route` nor a held one, a heard side on a port that is not
    UDP alone, and a port
    claimed twice on a front, `GATEWAY_PORTS` counted on every front
    they answer, are refused (accept one); a held `Route` beside a
    device is accepted (refuse it); a heard side publishes no rewrite
    and no host (publish one); rows that share a host publish
    one record and one rewrite, and a `Host` shares only with a direct
    row (a `Port` at
    the LAN VIP for a `media` row's host; a `Host` on a proxied row's
    name); a row is held exactly while a record pointing at the VPS
    holds its name, against a census broken each way, and a home-only
    row is never held (keep the wrapper after deleting the record; hold
    a home-only row); a direct row resolves through no proxied record (a
    direct row aliasing a proxied one); the route-side co-host check;
    Home Assistant's address reaches the pool ahead of the drops, and
    rule 1's row is unchanged (put it after them; name the VLAN).

**Slice 4: exposure.** Pre-live. **After** slice 3, and rfc-007 slices 9,
11 and 12's base, which own its Gateways, its documents and its stack
program before it.

*   **Done means**: `route`, emitting one `HTTPRoute` per Gateway the
    row sets, with `internet`'s gate on that one alone, and its redirect
    for a bare name; the `TLSRoute` for a `Passthrough`; `port`, for
    every front and each Gateway it sets, with its allow, and with
    `apps` reading the `internet` pool's members across a StackReference
    and handing them in; `expose(exposure)` on the application base; the
    Gateways' apex and passthrough listeners; the sharing annotations of
    `lan-gw` and `media-gw`, the worker's address pool, and the chart's
    path MTU discovery mode stated; workloads.md §1, dns.md §5,
    architecture.md §3.6 and §6.7, cluster-infra.md §2, and
    style/pulumi.md and declarative/README.md §2 for the reference
    `apps` makes, are true.
*   **Owned paths**: `src/kluster/components/apps/__init__.py`,
    `src/kluster/lib/k8s.py`, `src/kluster/components/cilium/`,
    `src/kluster/conventions/outputs.py`,
    `src/kluster/stacks/apps.py`, `src/kluster/stacks/k8s_base.py`,
    `src/kluster/stacks/physical.py`, `tests/test_physical_stack.py`,
    `tests/test_apps.py`, `tests/test_k8s.py`,
    `tests/test_front_door.py`, `tests/test_cilium.py`,
    `tests/test_stack_programs.py`, `docs/declarative/workloads.md`,
    `docs/declarative/dns.md`, `docs/cluster/architecture.md`,
    `docs/declarative/cluster-infra.md`, `docs/style/pulumi.md`,
    `docs/declarative/README.md`, `docs/rfc/rfc-007-k8s-base-and-apps.md`.
*   **Tests that fail without it**: `route` attaches each Gateway the
    row sets, and the gate to `internet`'s alone (gate every Gateway
    from one); a `Port` emits, for each Gateway it sets, a Service under
    `Cluster`, with no node ports and its front's addresses from what it
    is handed, and one allow for `world` on its port and transports
    alone (state `Local`; allocate node ports; hand a balancer row the
    dedicated node's address; allow every port; emit none); a `Balancer`
    Service requires both families (drop it from the Service); an output
    the pool reads that is not an address stops the run naming it (read
    a node address as the unknown sentinel); a raw home port shares its
    VIP with its Gateway under one sharing key (drop the key from one);
    a heard side emits the Service a `Vip` does at its Gateway's VIP
    (emit none for it);
    each form of the gate asks Authelia for its own authorization (ask
    for the session on the Basic form); the chart's values state the
    `blackhole` mode (leave it to the default); an apex listener exists
    exactly for each zone an `Apex` names, and a passthrough listener
    for each `Passthrough` (derive from every served zone).
*   **Unproven live**: the passthrough listener beside the wildcard on
    443, on `internet-gw` and `lan-gw`, with the raw port as its fallback
    (§4.1).

**Slice 5: storage.** Pre-live. **After** slice 4.

*   **Done means**: `claim`, with `off`, the generation and `moving_to`,
    and `nas_claim`, and the rule that a pod writes to the NAS as the
    export's anonymous user, on the application base; a
    `cloud-block-<row>` class per row in `k8s-base`, its pool derived
    from `NODE_VOLUMES` in the provisioner's configuration, and
    `conventions.node_volume_class(row)` naming it in place of
    `SC_CLOUD_BLOCK`, with the label's comment saying a consumer of the
    class selects no node of its own;
    workloads.md §2 and §3, storage.md §2, §3.1, §3.3 and §6,
    physical.md §2 and §6 and the security audit's residual are true.
*   **Owned paths**: `src/kluster/components/apps/storage.py` (new),
    `src/kluster/components/local_path/`,
    `src/kluster/conventions/__init__.py`,
    `src/kluster/conventions/cluster.py`,
    `src/kluster/conventions/cloud.py`, `tests/test_apps_storage.py`
    (new), `tests/test_standing_set.py`,
    `docs/declarative/workloads.md`, `docs/cluster/storage.md`,
    `docs/declarative/physical.md`, `docs/cluster/security-audit.md`.
*   **Tests that fail without it**: `off` emits the claim alone and
    refuses an empty reason (emit a source; accept none); `moving_to`
    adds a target claim and a `rsync-tls` source and destination, Direct
    with a manual trigger, and the surviving claim is the target's, its
    source is the next generation's, and the repository path survives
    the move (schedule it; move through the bucket; derive the path from
    the generation; keep the old source); a mover's traffic stays inside
    its namespace and reaches the cluster's DNS, and a restic mover
    reaches the bucket (drop any); every mover states its security
    context and resources, and every source `copyMethod: Direct` (leave
    them out); a backed claim's source schedules by its class and writes
    to `repo_path` of its namespace and name (hard-code a cron
    line; name another path); its repository Secret carries the
    namespace's sealed writer key under the claim's base name, with a
    password generated in state (seal a value per claim; write the
    password into configuration); a `nas_claim` is scheduled only to the
    worker (drop the affinity); each row's class has its row's mount as
    the path for every node, `Retain`, the pattern as a parameter and
    the volume type as an annotation (reclaim `Delete`; put the volume
    type in the parameters).

**Slice 6: the writer keys and the ported ciphertexts.** Live: its merge
leads to the gated `physical` apply that mints the keys, so it merges
when the operator is ready to approve that apply. **After** slice 5.

*   **Done means**: `conventions.backup.BACKED_NAMESPACES` lists every
    namespace with a class claim or a database, and `physical` declares
    its scopes from it; `credentials` seals each namespace's writer keys
    from `physical`'s state, namespace-wide, into `apps`'s
    configuration, at paths its rows in `conventions.sealed` derive;
    every legacy ciphertext the waves' components declare is copied into
    `Pulumi.apps.yaml`; credentials.md §3 and §4, cluster-infra.md §1.1
    and workloads.md §5 are true.
*   **Owned paths**: `src/kluster/conventions/backup.py`,
    `src/kluster/conventions/sealed.py`,
    `src/kluster/stacks/physical.py`,
    `src/kluster/scripts/credentials/`, `Pulumi.apps.yaml`,
    `tests/test_conventions.py`, `tests/test_sealing.py`,
    `tests/test_slots.py`, `tests/test_physical_stack.py`,
    `tests/test_backup_bucket.py`, `docs/credentials.md`,
    `docs/declarative/cluster-infra.md`,
    `docs/declarative/workloads.md`.
*   **Tests that fail without it**: `physical` declares exactly the
    scopes the census names, beside the etcd snapshots' scope (derive
    from a fixed list); a sealed key opens under any name in its
    namespace and in no other namespace (seal strict); the seal reads
    `physical`'s state under that stack's passphrase and writes a plain
    value at its row's path, through the `pulumi` runner the package
    fakes (write it as a configuration secret); every backed namespace
    has a row (drop one).
*   **Unproven live**: the keys' mint, by `physical`'s apply, and their
    seal, at the bring-up's last stage.

**Slice 49: Authelia's storage key as a register row.** Pre-live.
**After** slice 6, which ports the ciphertext it takes the key out of,
and before slice 11.

*   **Done means**: `authelia/storage-key` is an escrow row, drawn by
    `generate` for an Authelia with no database and refused under the
    length Authelia accepts; `conventions.sealed` holds the strict value
    `authelia-storage-key` in `serving-system`, declared by `apps`; the
    slot map's row lands in the escrow and in that value;
    `credentials derived authelia-storage-key import` escrows the key
    piped from the legacy Secret and seals what the registry returns,
    and `credentials derived authelia-storage-key seal` seals the newest
    generation again; `Pulumi.apps.yaml`'s ported `authelia` no longer
    carries `STORAGE_ENCRYPTION_KEY`; credentials.md §1 rule 8, §2.2,
    §3, §4 and §4.1, workloads.md §5, physical/bring-up.md stage 9 and
    `escrow/README.md` are true.
*   **Owned paths**: `src/kluster/conventions/sealed.py`,
    `src/kluster/scripts/credentials/`, `Pulumi.apps.yaml`,
    `tests/test_escrow.py`, `tests/test_sealing.py`,
    `tests/test_slots.py`, `tests/test_cli.py`,
    `tests/credentials_command_tree.py`, `docs/credentials.md`,
    `docs/declarative/workloads.md`, `docs/physical/bring-up.md`,
    `docs/rfc/rfc-008-workload-migration.md`, `escrow/README.md`.
*   **Tests that fail without it**: `seal` hands the sealer the newest
    escrowed generation, bound to the row's name, namespace and scope,
    at the row's path (seal an older generation); `import` seals the
    value the registry returns (seal the piped one); `seal` with nothing
    escrowed refuses, names `import` and writes nothing; `import`
    refuses a key shorter than Authelia accepts and files no generation;
    the register and the command tree agree with credentials.md §3
    through the slot map's own checks.
*   **Unproven live**: the import, which the operator runs at the
    bring-up's last kit sitting, and Wave A1's sign-in with a second
    factor that proves it.

**Slice 7: single sign-on.** Pre-live. **After** slice 6, and slice 49,
which owns workloads.md before it.

*   **Done means**: `conventions.sso.CLIENTS` holds every client the
    legacy authentication service carries, each under the host it keeps
    across its move; workloads.md §4 is true.
*   **Owned paths**: `src/kluster/conventions/sso.py` (new),
    `src/kluster/conventions/__init__.py`, `tests/test_conventions.py`,
    `docs/declarative/workloads.md`.
*   **Tests that fail without it**: every client's host is a name a
    route row publishes or a record points at the VPS, in a zone the row
    or the record names (a client under a name nobody publishes);
    clients are unique by name (a census invariant).

**Slice 8: databases.** Pre-live. **After** slice 7, and rfc-007 slice
11, which owns `docs/operations.md` too.

*   **Done means**: the database shape of §4.3 on the application base:
    a single instance, the barman plugin to the backup bucket under the
    namespace's sealed writer key, scheduled by its class, its name as
    its archive's server name, an optional recovery from a named object store
    with its credential, and the restore drill with its rule; the
    namespace declares its API clients, and the instance pods carry
    `conventions.API_CLIENT_LABEL` through the `Cluster`'s
    `inheritedMetadata`, the drill's pod through its template
    (declarative/workloads.md §1);
    workloads.md §4, storage.md §5 and operations.md §4 are true.
*   **Owned paths**: `src/kluster/components/apps/database.py` (new),
    `tests/test_apps_database.py` (new),
    `docs/declarative/workloads.md`, `docs/cluster/storage.md`,
    `docs/operations.md`.
*   **Tests that fail without it**: the cluster archives to
    `repo_path` of its namespace and its name (archive under
    another server name); a recovering cluster bootstraps
    from the store it is handed and archives to the bucket (archive back
    to the legacy store); the drill's role reaches only its namespace,
    and its rule carries a tier and a playbook that resolves (grant it
    cluster-wide; name a missing section); the instance pods and the
    drill's pod carry the API client label in a namespace that declares
    its clients (drop the label from either).
*   **Unproven live**: that each pod the database operator creates, the
    job that initializes the instance included, inherits the label. If
    it does not, the slice reads which labels that pod does carry, and
    the declaration names the operator's own in place of the
    repository's.

**Slice 9: static sites.** Pre-live. **After** slice 8.

*   **Done means**: `StaticSite` with both sources, the delegation
    files' header on the apex route; workloads.md §4's static site,
    with its apex, is true.
*   **Owned paths**: `src/kluster/components/apps/static_site.py`
    (new), `tests/test_apps_static_site.py` (new),
    `docs/declarative/workloads.md`.
*   **Tests that fail without it**: a git-source site syncs its branch
    into an empty directory and runs more than one replica, spread
    across the cloud nodes (one replica; no spread); a NAS-source site
    mounts read-only and runs on the worker (mount read-write); the
    header is set on the delegation paths alone (set it site-wide).

### 10.2 Pre-live: the applications

Each build slice owns `src/kluster/components/apps/<application>/` and
`tests/test_apps_<application>.py`, both new, and the shared paths its
line adds; **done means** the component declares what §5 says its
application declares, the gate passes, and the component is not wired.
Its tests hold the relations §5 names: the claims backed or exempted
with their reason, the rows it receives attached to what their exposure
and their gate say, its ported values read from the configuration, its
pod security `restricted` unless its line states otherwise. Each pull
request carries an unproven-live note naming its wave's verification.

**A container whose image states no numeric user is given one by its
component.** `restricted` asks every container to run as a user that is
not root, and the kubelet starts none it cannot show to be one: an image
whose `USER` is unset runs as root, and one whose `USER` is a name
cannot be checked. Such a container states a numeric `runAsUser`. As
slice 2 pins them, those are the official `redis` (slices 11 and 21),
the canary's `curl` (slice 11), `qbittorrent-nox` (slice 23),
`discosrv` (slice 16) and continuwuity (slice 14).

| Slice | Application | Wave | Size | Shared paths beyond its own | After |
| --- | --- | --- | --- | --- | --- |
| 10 | exim | A1 | S | none | 2, 4, 6 |
| 11 | authelia, with the canary and its target | A1 | M | `docs/declarative/cluster-infra.md`, `docs/operations.md` | 2, 5, 6, 7, 8, 49; rfc-007 slice 11 |
| 12 | blog | A2 | S | none | 2, 9 |
| 13 | splitpro | A2 | M | none | 2, 7, 8, 48 |
| 14 | matrix | A2 | S | none | 2, 5, 7 |
| 15 | syncthing and the WebDAV server, on the NAS | A2 | M | none | 2, 4, 5, 6 |
| 16 | stdiscosrv | A2 | S | `src/kluster/conventions/routes.py` | 2, 3, 4 |
| 17 | hath, with its stage and copy pair | after A2 | M | none | 2, 4, 5, 6 |
| 18 | golinks, emailproxy and spoolman | B | M | none | 2, 4, 5, 6, 48 |
| 19 | the doors | B | S | none | 2, 5, 9 |
| 20 | shoko | C | S | none | 2, 4, 5, 6, 7 |
| 21 | immich | C | L | none | 2, 4, 5, 7, 8, 48 |
| 22 | jellyfin | C | M | none | 2, 4, 5, 6, 7 |
| 23 | qbittorrent and seedwatch, and seedwatch's image in `docker/` | D | M | `Pulumi.yaml`, `renovate.json5`, `tests/test_versions.py`, `docker/` | 2, 4, 5, 6, 48 |

**Slices 13, 18 and 21 run what slice 48 pins**, and come after it for
that alone: they share no file with it or with each other.

**Slice 11's server reads its storage key from the Secret slice 49
seals**, `authelia-storage-key`, and the rest of its environment from
the ported `authelia` ciphertext, which does not carry it.

**seedwatch's image merges ahead of its pin.** Slice 23 adds the image
to `docker/`, so slice 23 pins it, at its current version, since no
legacy component runs it. Only a run on `main` publishes an image
(framework/ci.md §4), so the slice is two pull requests. The first is
the image's files in `docker/`; it shares no path with another slice and
waits for none. The second is the component, with the pin of what that
merge published: it owns the pin files, comes after slice 48, and its
pin is of slice 48's kind, under slice 48's tests.

**Slice 24: monitoring's route roll.** Pre-live. **After** slices 3, 4
and 7, and rfc-007 slice 11.

*   **Done means**: the monitoring component takes a required roll of
    route rows and an optional single sign-on client; kube-state-metrics
    reads each source's `.status.lastSyncTime` with its class from a
    label, for rfc-007 §7.2's freshness rule; it builds no Cloudflare
    provider while it routes no public row, and configures no sign-on
    while it is handed no client. `k8s-base` hands it an empty roll and
    no client. The `mon` row, Grafana's client and its values, the
    provider, the zones token and the reference to `dns` arrive together
    with Wave B's land (slice 37).
*   **Owned paths**: `src/kluster/components/monitoring/`,
    `src/kluster/stacks/k8s_base.py`, `tests/test_monitoring.py`,
    `tests/test_stack_programs.py`.
*   **Tests that fail without it**: the component's route attaches each
    row it is handed (hard-code a host); handed no public row, it builds
    no Cloudflare provider and reads no zones token (build one
    regardless); handed no client, it configures no sign-on and reads no
    sealed value for one (configure one regardless); each source's sync
    time reaches the rule with its class, and an `off` claim has no
    source to report (leave the class out).

**Slice 25: hath's address in `physical`.** Live: its merge is the gated
`physical` apply that moves the dedicated node's public address, made at
hath's head, before slice 34. **After** slices 4, 6, 8, 9 and 11.

*   **Done means**: the reserved address is assigned to the dedicated
    node's primary private address, which the program reads off that
    node's primary VNIC, after the instance's update; that node launches
    with no ephemeral public address, since a private address carries
    one public address; the secondary address, the `vip1_private`
    output, its `internet` pool member and the machine configuration's
    secondary address with its kubelet and etcd negations are gone; a
    `Dedicated` front sits at the dedicated node's entry of
    `node_private_ips`, under `internet-gw`'s sharing key, since the
    Gateway holds that address; the node-loss drill's targets and
    operations.md §3.1's lost-node recovery name no secondary address;
    dns.md §2's anchor reads the address it now names; architecture.md
    §3.1, §3.2 and §3.6, physical.md §1 and §2, cluster-infra.md §1 and
    §2, workloads.md §4 and operations.md §3.1, §3.5, §3.6 and §3.7 are
    true.
*   **Owned paths**: `src/kluster/components/cloud/nodes.py`,
    `src/kluster/conventions/outputs.py`,
    `src/kluster/conventions/cloud.py`, `src/kluster/stacks/physical.py`,
    `src/kluster/stacks/k8s_base.py`, `src/kluster/stacks/apps.py`,
    `src/kluster/components/cilium/`,
    `src/kluster/components/talos/__init__.py`,
    `src/kluster/components/dns/base.py`,
    `src/kluster/components/apps/exposure.py`,
    `src/kluster/scripts/drill/scope.py`, `tests/test_apps.py`,
    `tests/test_cloud_nodes.py`,
    `tests/test_physical_stack.py`, `tests/test_cilium.py`,
    `tests/test_stack_programs.py`, `tests/k8s_base_installation.py`,
    `tests/test_talos_config.py`, `tests/test_talos_day1.py`,
    `tests/test_talos_validate.py`, `tests/test_dns_stack.py`,
    `tests/exposure_fronts.py`, `tests/test_apps_hath.py`,
    `tests/test_node_loss_engine.py`, `tests/physical_installation.py`,
    `tests/fleet_registrations.py`, `tests/test_front_door.py`,
    `tests/test_talos_installer.py`, `tests/test_physical_links.py`,
    `docs/cluster/architecture.md`, `docs/declarative/physical.md`,
    `docs/declarative/dns.md`, `docs/declarative/cluster-infra.md`,
    `docs/declarative/workloads.md`, `docs/operations.md`, and this
    entry.
*   **Tests that fail without it**: the reserved address names the
    dedicated node's primary private address, and that node alone
    launches with no ephemeral one (name another private address of its
    VNIC); the engine case of the node-loss drill, against a runbook
    whose targets still name the secondary address; a `Dedicated`
    front's Service carries `internet-gw`'s sharing key at the node's
    address (drop the key). That the pool holds no address a node does
    not carry, and that a node's machine configuration states no address
    its interface does not carry, are held by the design once the
    secondary address and its pool member are gone (framework/testing.md,
    "Every test earns its place").
*   **Unproven live**: whether the pinned provider releases the node's
    ephemeral address in place (§5.4); the address the node's pods
    leave from. Talos applies the node's new configuration without a
    reboot: its change in the `v1alpha1` document is to the kubelet's
    and etcd's subnets, which v1.13's `CanApplyImmediate` admits, and
    the link documents it drops are outside that comparison.

**Slice 26: the device relay.** Pre-live. **After** slices 2, 3 and 4,
which pin its image and build its declaration and `expose`, and slices 5
to 9, which own `docs/declarative/workloads.md` before it.

*   **Done means**: one component takes an `Exposure` that names a
    device and declares its namespace, a `socat` pod pinned to the
    worker that forwards to the device's address and port, the Service
    its routes select, and the policy of §4.1, with the device's address
    and port as the namespace's reach; a device with
    `self_signed` is dialed over TLS, its certificate unverified; the
    component is not wired; workloads.md §4 states §4.1's rule for an
    end the data plane does not reach, in place of its selectorless
    backend.
*   **Owned paths**: `src/kluster/components/apps/device/` (new),
    `tests/test_apps_device.py` (new), `docs/declarative/workloads.md`
    (§4).
*   **Tests that fail without it**: the pod schedules to the worker
    alone (drop the selector); it is let out to the device's address
    and port and nowhere else, and admits the `ingress` entity alone
    (allow the device's network; admit `world`); its namespace declares
    the device's address and port as its reach (declare none); every
    `Route` of the
    `Exposure` is backed by the relay's Service (back one of two); a
    `self_signed` device is dialed over TLS and any other in the clear
    (dial every device in the clear); an `Exposure` without a device is
    refused (accept one).
*   **Unproven live**: the relay's TLS to the UPS card, and the host's
    leg answering the worker on thread-dashboard's port, both of which
    Wave B's verification shows (§5.5). The fallback for the second is
    the host's address on the Default LAN, which the allow from the
    cluster zone admits.

### 10.3 Live: the windows

Each window is a sequence of slices, in the order below within it;
Wave B and hath overlap, and §5.9 gives the days. Each pull request is
its own slice, save authelia's two in slice 28 and matrix's two in slice
31, and so is each step with
none. Wave B's head, land and cut are each several slices, 36c and 36k
beside the head's 36, 37a and 37b, and 38a, 38b and 38c, and a
reference to slice 36, 37 or 38 names them together. So are Wave C's,
39g, 39h, 39i and 39k beside the head's 39, 40a and 40b, and 41a, 41b and
41c, and its retirement's kluster-code change is 45k. So are Wave D's,
42h, 42k, 42p and 42v beside the head's 42, 43a and 43c, and 44b, and
its retirement is 45h and 45m. The kluster-code change of
authelia's forward-auth checks is
written at the head, slice 27, and merged at the cut, slice 29, since
it waits for the cut's run. A removal waits for its
wave's soak (§3.5), so a head carries only the retirements whose soak
has ended, and slices 45, 45h, 45k and 45m carry the rest.

| Slice | Window | What | Owned paths |
| --- | --- | --- | --- |
| 27 | A1 | The head: Home Assistant's configured addresses read; the legacy authelia's claim, its node and directory, and its server's Deployment read, for the copy; the kluster-code change that has the legacy cluster's DNS forward to public resolvers merged, and read from a pod on each legacy node (§3.5); the kluster-code change that points the legacy forward-auth checks at the portal's public endpoints opened and held for the cut (§3.5) | kluster-code |
| 28 | A1 | **Land**: exim and authelia wired, `auth` held; the echo component, its row, its pin and its tests deleted; authelia lands in two pull requests, its receiver's and then its server's, with the copy between them (§5.2) | `src/kluster/stacks/apps.py`, `src/kluster/conventions/routes.py`, `docs/sources-of-truth.md`, `tests/test_apps.py`, `Pulumi.yaml`; at A1's land alone, the echo server's `src/kluster/components/apps/echo.py`, `tests/apps_echo.py`, `tests/test_apps_placement.py`, `tests/test_gpu_canary.py`, `tests/test_stack_programs.py`, `tests/k8s_base_installation.py`, `tests/test_versions.py`, `docs/declarative/dns.md`, `docs/declarative/physical.md` and `docs/framework/ci.md` (serialized) |
| 29 | A1 | **Cut**: `auth`; authelia's receiver deleted; then the change slice 27 holds, merged in kluster-code once the chain has run to success (§5.2) | `src/kluster/conventions/routes.py`, `src/kluster/components/dns/legacy.py`, `docs/sources-of-truth.md`, `src/kluster/components/apps/authelia/`, `tests/apps_authelia.py`, `tests/test_apps_authelia.py`; kluster-code |
| 30 | A2 | The head: A1's legacy authelia removed; Home Assistant's configured addresses read; both instances' devices and folders read, and each gap fixed on the device; the DNS-01 token minted for the co-host zone into the land's branch; kluster-code stops A2's applications | kluster-code |
| 31 | A2 | **Land**: blog, splitpro, matrix, syncthing, stdiscosrv; stdiscosrv's row already stands in `EXPOSURES` (§3.1), so the land changes no `physical` plan for it; matrix lands in two pull requests, its receiver's and then its server's (§5.3) | as slice 28, and `Pulumi.k8s-base.yaml` |
| 32 | A2 | **Cut**: `split`, `matrix` with its SRV, `dav`, `sync`, `syncapi`, the web origin's served apex and both `www`; the `sync-nas` and `btsync` records deleted; matrix's receiver deleted; splitpro's recovery from the legacy store deleted, once its database has archived a base backup of its own | as slice 29, and `src/kluster/components/dns/base.py`, `src/kluster/components/apps/matrix/`, `tests/test_apps_matrix.py`, `src/kluster/components/apps/splitpro/`, `tests/test_apps_splitpro.py` |
| 33 | after A2 | The head and the **stage**: A2's legacy applications removed; slice 25 applied; the tree on the NAS read as world-readable, or re-owned, since the source reads it as the export's anonymous user; the root of `Hath` on the NAS read as holding `DIRECTORIES`, as the start script names them; hath wired at `Stage('warm', final=False)`, its cache seeded; the warm copy | as slice 28; kluster-code |
| 34 | after A2 | The head: kluster-code stops legacy hath, its client's Deployment alone, read as no pod of the client left in the legacy cluster, not one merely at zero replicas, and the client offline at the network, read as its shutdown notification acknowledged in its log; its egress gateway, which carries that notification, its Services and its claim stay until slice 45; then the warm pass idle, read as `lastManualSync` holding the stage's tag and no `lastSyncStartTime` on the seed's source and destination. **Land**: `Stage('final', final=True)`, the final delta waited for, the client started behind it, which is where the network meets the new address | `src/kluster/stacks/apps.py`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`; kluster-code |
| 35 | after A2, at the sitting after slice 34's | **Cut**: the stage, the seed and the NAS claim deleted, and nothing done at the network | `src/kluster/components/apps/hath/`, `tests/test_apps_hath.py`, `tests/apps_hath.py` (the stage its `declared()` reads), `src/kluster/stacks/apps.py`, `docs/sources-of-truth.md` |
| 35a | after A2, once slice 35 merges | The seed and the move deleted, which nothing calls after the cut: `Seeding`, `Seed`, `Claim.seed`; `moving_to`, `stopped`, `Move`; the pair they rendered, its timeout and its refusals; the constraints handed to a move's destination, the GPU's label among them; their tests and the documents' paragraphs on them; the NAS-claim census relation back to pods alone | `src/kluster/lib/k8s.py`, `src/kluster/components/apps/storage.py`, `src/kluster/components/apps/__init__.py`, `src/kluster/components/apps/immich/__init__.py`, `src/kluster/components/apps/jellyfin/__init__.py`, `tests/test_k8s.py`, `tests/test_apps_storage.py`, `tests/test_apps_placement.py`, `docs/cluster/storage.md`, `docs/declarative/workloads.md`, `docs/operations.md` |
| 36c | B | Grafana's client a row of `conventions.sealed`, declared by `k8s-base` in the monitoring namespace and sealed strict, with the `record` that carries both of its values from the legacy Secret; the zones token's row naming `k8s-base` beside `dns` and `apps` | `src/kluster/conventions/sealed.py`, `src/kluster/scripts/credentials/`, `tests/test_sealing.py`, `docs/credentials.md`, `docs/declarative/workloads.md` |
| 36 | B | The head: `deploy.yml` read as ending in the `alert` job, which writes its issue and rides no `haos`; Home Assistant's configured addresses read; the UPS card's address and MAC read; the legacy claims, spoolman's store, emailproxy's clients and the printer's `server` read; the doors' content copied once onto the NAS; then a sitting from `main` mints the zones token into `dns`, `k8s-base` and `apps` and records Grafana's values, and its stack files merge as a pull request of their own | `Pulumi.dns.yaml`, `Pulumi.k8s-base.yaml`, `Pulumi.apps.yaml` |
| 37a | B | **Land** with no stop, ahead of the window: the device relays behind `haos`, `ups` and `thread`, the doors, and `mon`, each `Route` on `internet` held; the UPS card a `SiteHost` with its `Reservation` in the controller census; `k8s-base` hands the monitoring component the `mon` row and Grafana's client with its sealed values. Before the merge, Home Assistant's trusted proxies gain the worker's address and Cloudflare's published ranges, and the DNS-01 token is minted on its tree, widened to `jiahui.love`, as its last commit | `src/kluster/stacks/apps.py`, `src/kluster/stacks/k8s_base.py`, `src/kluster/conventions/__init__.py`, `src/kluster/conventions/routes.py`, `src/kluster/conventions/sealed.py`, `src/kluster/conventions/site.py`, `src/kluster/conventions/sso.py`, `src/kluster/components/gateway/unifi.py`, `src/kluster/lib/monitoring/readings.py`, `src/kluster/scripts/update_crds/values.py`, `packages/crds/chart-values.json`, `Pulumi.k8s-base.yaml`, `tests/k8s_base_installation.py`, `tests/test_conventions.py`, `tests/test_front_door.py`, `tests/test_monitoring.py`, `tests/test_route_readings.py`, `tests/test_stack_programs.py`, `docs/sources-of-truth.md`, `docs/credentials.md`, `docs/operations.md`, `docs/cluster/architecture.md`, `docs/declarative/README.md`, `docs/declarative/cluster-infra.md`, `docs/declarative/dns.md`, `docs/declarative/physical.md`, `docs/declarative/workloads.md`, `docs/physical/gateway.md`, `docs/physical/homelab-host.md`, `docs/style/pulumi.md` |
| 36k | B | The stop, in kluster-code: the Deployments of golinks, emailproxy and spoolman at no replicas, every claim, Service, front and Secret kept; read as no pod of the three running or terminating; its revert opened and held | kluster-code |
| 37b | B | **Land** behind the stop: golinks, emailproxy and spoolman, wired with the ported `emailproxy` ciphertext, their writer keys and their pins, golinks on `lan=REWRITE` and spoolman held; then the three fills (§5.5), and emailproxy's clients pointed at `imap` | `src/kluster/stacks/apps.py`, `src/kluster/conventions/routes.py`, `src/kluster/components/apps/golinks/__init__.py`, `tests/apps_golinks.py`, `tests/test_apps_golinks.py`, `tests/k8s_base_installation.py`, `tests/test_stack_programs.py`, `docs/sources-of-truth.md`, `docs/declarative/dns.md` |
| 38a | B | **Cut** of the public names: `haos`, `spool`, `mon`, `games` and `game` no longer held, their legacy blocks deleted, and `jiahui.love`'s apex on the balancer's addresses; `k8s-base` opens its Cloudflare provider and its reference to `dns` for `mon`'s record; the chain run to success; the printer and Home Assistant's integration pointed at `spool` | `src/kluster/conventions/routes.py`, `src/kluster/conventions/dns.py`, `src/kluster/components/dns/legacy.py`, `src/kluster/components/dns/base.py`, `src/kluster/components/apps/exposure.py`, `src/kluster/stacks/dns.py`, `src/kluster/scripts/credentials/slots.py`, `Pulumi.k8s-base.yaml`, `tests/k8s_base_installation.py`, `tests/test_conventions.py`, `tests/test_dns_records.py`, `tests/test_monitoring.py`, `tests/test_stack_programs.py`, `docs/sources-of-truth.md`, `docs/operations.md`, `docs/declarative/dns.md`, `docs/declarative/cluster-infra.md`, `docs/declarative/workloads.md`, `docs/cluster/security-audit.md` |
| 38b | B | **Cut** of the retiring LAN zone's rows, behind `physical`'s gate: `LEGACY_VHOSTS` loses `spool`, `thread`, `go`, `ups`, `dns`, `dns-alice`, `dns-bob` and `gw`, and keeps `tube`, `bt` and `seedwatch`; golinks's row takes `lan=BARE`, which answers the bare `go` and `go.home.arpa`; R13 loses thread-dashboard | `src/kluster/conventions/gateway.py`, `src/kluster/conventions/routes.py`, `src/kluster/components/dns/rewrites.py`, `tests/test_device_services.py`, `tests/test_dns_rewrites.py`, `tests/test_front_door.py`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`, `docs/physical/gateway.md` |
| 38c | B, at the soak's end | The portal's forward-auth layer deleted, once kluster-code's retirement change has dropped the legacy checks and their target | `src/kluster/components/apps/authelia/`, `tests/test_apps_authelia.py`; kluster-code |
| 39 | C | The head, and the wave's steps that no pull request carries: the addresses Home Assistant, the host's scripts and jellyfin's clients hold read; the legacy claims, immich's database and what each application holds read; the library re-owned on the host, and again once the stop is read; immich's recovery rehearsed (§5.6); the legacy series imported once, after the window (migration.md §2.1) | none |
| 39i | C | The legacy GPU plugin onto the iGPU, its by-path mounts off; legacy immich and jellyfin restarted onto it and read there; its revert held | kluster-code |
| 39h | C | The host's half of the bind, in its change-set: `vfio-pci` takes the A380 by its vendor and device, ahead of `i915`, in the early-boot image; applied at the window's start. And the host's unit for the `jellyfin-discovery` row pointed at the media VIP, with no `k3s` dependency, a task ceiling and a restart; applied once jellyfin has landed | aconfmgr; yadm |
| 39g | C | **The window**: the worker drained, the card detached from the host's `i915`, and the A380 a hostdev of the worker's domain, whose apply waits at `physical`'s gate; the card, the plugin's offer and the worker's memory read | `src/kluster/conventions/__init__.py`, `src/kluster/conventions/homelab.py`, `src/kluster/components/homelab/`, `src/kluster/stacks/physical.py`, `tests/test_homelab.py`, `docs/physical/homelab-host.md`, `docs/declarative/physical.md`, `docs/cluster/nodes.md`, `docs/sources-of-truth.md` |
| 39k | C | The stop, in kluster-code, after the window, the import and a run of the GPU canary that passed: legacy immich, jellyfin, shoko, the legacy monitoring and the legacy mail relay at no replicas, every claim, Service, front and Secret kept, and immich's legacy database running; read as no pod of them running or terminating; its revert opened and held; then immich's last base backup in the legacy store | kluster-code |
| 40a | C | **Land**: immich, `photos` held; its database recovered from the legacy store | `src/kluster/stacks/apps.py`, `src/kluster/conventions/routes.py`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`, `docs/declarative/workloads.md`, `tests/test_apps.py`, `tests/apps_program.py`, `tests/test_stack_programs.py`, `tests/k8s_base_installation.py`, `tests/test_conventions.py`, `tests/test_monitoring.py`, `tests/test_route_readings.py` |
| 40b | C | **Land**: jellyfin, `tube` held, and shoko, published; then the two fills and the copy of jellyfin's metadata and scrub previews onto the NAS (§5.6) | as slice 40a, and `src/kluster/components/apps/shoko/__init__.py` |
| 41a | C | **Cut** of the public names: `photos` and `tube` no longer held, their legacy blocks deleted; the chain run to success | `src/kluster/conventions/routes.py`, `src/kluster/components/dns/legacy.py`, `tests/test_dns_records.py`, `tests/test_dns_stack.py`, `tests/test_conventions.py`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`, `docs/declarative/workloads.md` |
| 41b | C | **Cut** of the retiring LAN zone's row, behind `physical`'s gate: `LEGACY_VHOSTS` loses `tube`, and keeps `bt` and `seedwatch`; each client that held a retiring name re-entered at `tube` | `src/kluster/conventions/gateway.py`, `docs/physical/gateway.md`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`, `tests/test_conventions.py`, `tests/test_dns_rewrites.py`, `tests/test_dns_stack.py`, `tests/test_device_services.py`, `tests/gateway_services.py`, `tests/test_gateway.py`, `tests/test_gateway_health.py` |
| 41c | C, inside the soak | immich's recovery from the legacy store deleted and its database's origin made its own archive, once that holds a completed base backup and its restore drill has passed once by hand | `src/kluster/components/apps/immich/`, `tests/test_apps_immich.py`, `tests/apps_immich.py`, `src/kluster/stacks/apps.py` |
| 45k | C, at the soak's end | Wave C's legacy pieces removed: immich with its database, jellyfin and shoko; the legacy monitoring, its Prometheus's claim kept cold (§5.5); the mail relay; the GPU plugin; `haos`'s Service and Endpoints; and the database operator, which has no database left. The VPS is cancelled only after it, and only once no zone holds a record of its address (§5.8) | kluster-code |
| 42p | D, ahead of the head | The server's pin at the release the homelab host runs (§5), read again at the head; and every container of qbittorrent and seedwatch sized on readings of the host's units (migration.md §0 rule 7), taken while they run, since the stop ends them | `Pulumi.yaml`, `src/kluster/components/apps/qbittorrent/`, `tests/test_apps_qbittorrent.py`, `tests/apps_qbittorrent.py`, `docs/rfc/rfc-008-workload-migration.md` |
| 42v | D, ahead of the VPS's cancellation | `bt`'s legacy record deleted (§5.7), and the cancellation made to wait until no zone holds a record of the VPS's address (§5.8) | `src/kluster/components/dns/legacy.py`, `tests/test_dns_records.py`, `tests/test_dns_stack.py`, `docs/cluster/migration.md`, `docs/declarative/dns.md`, `docs/sources-of-truth.md`, `docs/rfc/rfc-008-workload-migration.md` |
| 42k | D, ahead of the land | The server's API key, which both pods read, drawn and sealed by `credentials derived qbittorrent-api-key generate`; its stack file merged as a pull request of its own | `Pulumi.apps.yaml` |
| 42 | D | The head, and the wave's steps that no pull request carries: the host's release, the gateway's port forwards and leases, the legacy torrent set, seedwatch's report and Home Assistant's entities read; the stop, seedwatch and then qbittorrent, read as a clean exit; the leases read again, and one left on the peer port deleted | none |
| 42h | D | The host units held stopped, committed once the stop is read: aconfmgr no longer enables qbittorrent's unit, and nothing starts seedwatch's quadlet at a boot; the package, the units and the profile stay, as the way back | aconfmgr; yadm |
| 43a | D | **Land**: qbittorrent, `bt` published behind the portal's gate and its admission with it, and seedwatch, its policy on `dry_run`; and `qbittorrentOnWorker`, whose apply waits at `physical`'s gate; then the fills, the verification, and Home Assistant's integration pointed at `bt` (§5.7) | `src/kluster/stacks/apps.py`, `src/kluster/conventions/routes.py`, `src/kluster/components/apps/authelia/__init__.py`, `Pulumi.physical.yaml`, `docs/sources-of-truth.md`, `docs/declarative/dns.md`, `docs/declarative/workloads.md`, `tests/test_apps.py`, `tests/test_apps_authelia.py`, `tests/apps_program.py`, `tests/k8s_base_installation.py`, `tests/test_stack_programs.py`, `tests/test_conventions.py`, `tests/test_route_readings.py`, `tests/test_physical_stack.py` |
| 43c | D | seedwatch live: `dry_run` off in its policy, once the operator has recorded that its report here agrees with the legacy one (§5.7) | `src/kluster/stacks/apps.py` |
| 44b | D | **Cut** of the retiring LAN zone's last rows, behind `physical`'s gate: `LEGACY_VHOSTS` loses `bt` and `seedwatch`, and is empty; the gateway's ACME token is declared for the primary zone alone; each client that held a retiring name re-entered at `bt` or `seedwatch` | `src/kluster/conventions/gateway.py`, `src/kluster/scripts/credentials/derived.py`, `docs/physical/gateway.md`, `docs/declarative/dns.md`, `docs/credentials.md`, `docs/sources-of-truth.md`, `tests/test_derived.py`, `tests/test_conventions.py`, `tests/test_dns_rewrites.py`, `tests/test_dns_stack.py`, `tests/test_device_services.py`, `tests/gateway_services.py`, `tests/test_gateway.py`, `tests/test_gateway_health.py` |
| 45h | D, at the soak's end | The host units removed: qbittorrent's package, unit and profile, and seedwatch's quadlet, policy, image, volume and build | aconfmgr; yadm; homelab-ops |
| 45 | after hath's soak | Legacy hath removed | kluster-code |
| 45m | D, at the soak's end | What renders the retiring LAN zone deleted: the census and its types, the proxy's block with its certificate, and the resolvers' rules for its rows; and, once slice 45 has deployed, this document's status flipped to **Implemented**, naming where its content lives. The gateway's ACME token is then minted again, for the primary zone alone, and its stack file merged as a pull request of its own, behind `physical`'s gate | `src/kluster/conventions/gateway.py`, `src/kluster/conventions/homelab.py`, `src/kluster/conventions/dns.py`, `src/kluster/conventions/sso.py`, `src/kluster/components/gateway/`, `src/kluster/components/dns/rewrites.py`, `src/kluster/stacks/dns.py`, `src/kluster/stacks/physical.py`, `tests/gateway_services.py`, `tests/test_conventions.py`, `tests/test_derived.py`, `tests/test_device_services.py`, `tests/test_dns_rewrites.py`, `tests/test_dns_stack.py`, `tests/test_gateway.py`, `tests/test_gateway_health.py`, `docs/physical/gateway.md`, `docs/declarative/dns.md`, `docs/declarative/workloads.md`, `docs/sources-of-truth.md`, `docs/rfc/rfc-008-workload-migration.md`, `docs/rfc/README.md`; `Pulumi.physical.yaml` |

A land's and a cut's owned paths also take the resolvers' declared rule
list, where it names a moved name (sources-of-truth.md, row R2).

**A head's done means** is each of its steps done, with its reading
recorded on the slice's issue; **a land's** is its verification of §5
transcribed there; **a cut's** is its names answering from the cluster,
the chain re-run to success where §3.4 asks for it, and the checks §5
runs after the cut passing. **A soak's end's** is the gate of
migration.md §0 rule 6 recorded, the retirement of rule 3 recorded
place by place, and rule 7's measured sizes merged; the next head
starts after it. Each land and cut
edits the rows of sources-of-truth.md its applications' flips change.

--------------------------------------------------------------------------------

## 11. Open questions

### 11.1 Ruled: hath after Wave A2

The operator ruled on 2026-11-05 that hath moves directly after Wave A2
has soaked (§5.4), rather than last of the applications. The VPS then
holds no ingress after Wave C's cut. What decided it: hath is cloud-side
and depends on nothing Waves B to D move, and the address it needs is one
that only hath exercises, so the waves between them would not have proven
it.

### 11.2 Conditional: the worker's size

The worker's size, against what the host keeps for the operator's own
work, is to be ruled only if the per-app sizing does not fit. On §6.1's
numbers it fits, with the requests under half of the transitional
allocatable and every peak at once about equal to it, so nothing is
asked of the operator now; the end-state size is the decommission's
decision (§5.8). The question is asked if Wave C's reading (§6.3, item
4) departs from §6.1, and the choice then is the RAM upgrade, nodes.md
§4.2's relief valve, or tighter limits for the rest of the transition.

### 11.3 Settled on first contact

*   Each application's memory requests where the legacy component
    states none, and its limits, from the first week's readings.
*   Whether jellyfin's or immich's configuration names a render node
    path, read when its claim is copied (§5.6).
*   The upstream rate of the home line, which sizes hath's warm copy and
    every roaming device's sync from now on.
*   The rewrite rules the resolvers' declared list carries for names
    the waves move, read off the list when its own declaration lands.
*   Every address Home Assistant's integrations hold, read at each
    wave's head.
*   Whether a DLNA client depends on 1900, which no code declares a
    plugin for; taken when jellyfin's configuration is copied.
*   Whether a large upload through the balancer outlasts Envoy's
    timeouts, which legacy's proxy set to none; Wave C's upload reads it.
*   Whether OCI's GB is binary, as `hath-cache`'s margin assumes; the
    bring-up's readings take the volume's size, and at a decimal GB the
    row grows.

### 11.4 Ruled: the operator's answers

The operator ruled items 1 to 9 on the reviews of 2026-11-05, items 10
to 13 on 2026-11-09, items 15 to 18 on 2026-11-11, item 14 on
2026-12-07, and items 19 and 20 on 2026-12-03.

1.  **shoko stays for now.** It moves in Wave C beside jellyfin, on the
    LAN (§5.6).
2.  **thread-dashboard stays on the host.** It adds one host service to
    nodes.md §4.1's list, at 35 MB (§5.5).
3.  **`sync` and `spool` are reachable from public**, behind the session
    gate, as kluster-code declares them.
4.  **Only `sync` is kept, and it is the NAS's identity.** `sync-nas`
    goes, with the VPS's identity.
5.  **Only `go` keeps its bare name.** `tube/`, `bt/`, `gw/` and `dns/`
    each stop redirecting at their cut, and the full name keeps working.
6.  **`btsync` goes:** `syncapi` is the newer name.
7.  **Televisions are on the IoT VLAN by default and some are on the
    Default LAN, and both are supported.** Rule 1 stays.
8.  **Home Assistant reaches every VIP** (§4.1).
9.  **Securing the IoT VLAN is a separate task.** Nothing here narrows,
    shapes or argues on that basis.
10. **`haos` takes the relay.** Home Assistant's own tunnel is declined:
    the operator does not want a third tunnelling mechanism (§4.1).
11. **`photos` stays direct.** The account is on Free, and the limit is
    100 MB (§4.1).
12. **`tube` stays proxied**, for now.
13. **Jellyfin's discovery on 7359 stays**, through a relay on the host
    (§5.6), which item 16 makes its row's. DLNA is not built, and the
    design leaves it open (§4.7).
14. **A workflow's alert is its own run's issue**
    (architecture.md §4.3), so no alert of this repository rides `haos`
    and no wave waits on one (§4.1).
15. **`haos` has a home side, on `media`.** A rewrite exists so that one
    name switches between the internet and home without a change on the
    client, and that holds for every service with one. The name must
    answer on the IoT VLAN, which reaches the media VIP alone, and the
    media VIP answers every home VLAN the LAN VIP does. A home client is
    served from the worker, across neither the uplink nor Cloudflare
    (§4.1).
16. **The relays are one mechanism.** One declaration, in each
    application's `Exposure`, and as few implementations and placements
    as the requirements allow, each split justified by a requirement the
    unified form cannot meet (§4.1).
17. **The heard relay is a unit on the host.** The host belongs to no
    stack, so the unit copies its row's port, group and VIP by hand, and
    each window's verification is what holds the copy. A container on
    the gateway, which `physical` would build from the census with
    nothing copied, is the alternative not taken: it is a listener for
    the home's packets on the device that routes and resolves for the
    home (§4.1).
18. **The UPS card's and thread-dashboard's names are device rows**, cut
    in Wave B, so that the gateway's proxy answers the gateway's own
    names alone once `LEGACY_VHOSTS` is empty. Both names depend on the
    cluster from then, and each stays reachable at its own address
    (§4.1, §4.7).
19. **Wave A1's authelia starts beside the legacy service, and the cut is
    seamless.** Users, passwords and second factors do not change in the
    window, a freeze the operator holds from the copy until A1's soak
    ends. The copy is taken with the legacy server stopped for the copy
    alone; the new service is verified before the cut while the
    legacy one serves; every session signs in once at the cut; and the
    rollback points the name back at the legacy service, still running
    (§5.2). exim runs beside its legacy relay, unchanged. The ruling
    also had the legacy forward-auth checks point at the public
    authorization endpoints ahead of the cut, so that they follow the
    name; a check by the name cannot cross the legacy front ahead of the
    cut, and trusting the front's peer to let it through lets any
    client choose the host a check judges, a bypass of the second
    factor, so they change over by a kluster-code change merged after
    the cut's run instead (§3.5).
20. **The legacy cluster resolves through public resolvers, not the
    home's**, for every name, and only the legacy cluster changes: half
    of it runs on the VPS, which cannot reach the home addresses the
    home's resolvers answer with. Its DNS server forwards to public
    resolvers from A1's head (§3.5).
