# CI & State Backend

Objective: how the four deployed stacks
([declarative/README.md](../declarative/README.md) §1) are
driven — the forge they run on is itself declared, but applied by hand
([github.md](github.md)) —
where state lives, how CI reaches everything, and the pipeline shape.
Decided 2026-08-22 (interactive review); ports the proven kluster-code CI
mechanics (rebase-merge, zero-diff noop-automerge, HA failure push) onto
the layered layout.

## 1. State backend: Postgres on an OCI E2.1.Micro

The native `postgres://` DIY backend is kept — it was chosen over
object-storage backends for performance and that reasoning stands — but
the instance moves from the homelab host to an **OCI VM.Standard.E2.1.Micro**
(Always Free, x86, 1 GB; otherwise unused):

-   **Why it moves**: with the control plane cloud-side, cluster
    management must survive a home outage — a home-hosted state backend
    would re-couple every `pulumi up` (and all of CI) to the home uplink
    and to a per-run ZeroTier join. On the micro, the hot path needs no
    home connectivity at all.
-   **A bootstrap dependency, declared by a stack whose state is
    elsewhere**: the backend must exist before any stack whose state it
    holds can act, so none of those stacks declares it. The
    `state-backend` stack does, because its state is not in the backend
    it creates: its checkpoint is a file of this repository
    (framework/pulumi.md §3.3), and the stack is an operator stack, run
    from a workstation through `operator-stack` and by no CI job
    (rfc-006). Through the OCI and B2 providers it declares the micro
    instance and the network, reserved address and boot image it needs,
    the bucket that image is imported through, and the dump bucket and
    the key the box uploads with. What the box runs is the machine
    definition in `src/kluster/lib/state_backend/machine/`, rendered by
    the code beside it; the design is physical/state-backend.md.
-   **The box itself is a designed appliance, not a pet** — Fedora
    CoreOS configured entirely at create time from
    `src/kluster/lib/state_backend/`, replaced rather than changed in
    place, an auto-updating OS and a Postgres pinned by digest, externally
    monitored, every
    alert backed by a playbook. The full design — OS & config management,
    Postgres lifecycle, PKI, network exposure, backup, monitoring,
    playbooks — is
    **[physical/state-backend.md](../physical/state-backend.md)**;
    the rest of this section keeps only what CI itself needs to know.
-   **OCI Container Instances rejected** as the runtime (checked
    2026-08-23): persistent storage is not supported (15 GB ephemeral
    only — disqualifying for Postgres), and A1-shaped container
    instances bill from the same tenancy A1 pool the three cluster
    nodes already budget to its conservative limit (nodes.md §3.2),
    while the E2.1.Micro is separately Always Free.
-   **Exposure, as CI sees it**: public 5432, TLS with **mandatory
    client certificates** as the only authentication — no password
    method is offered — and the server verified `verify-full` by
    literal IP (no DNS in the hot path). CI holds the `ci` client cert as an
    Environment secret; local runs hold `operator` in the mise env.
    The NSG permits 5432 from anywhere — the client cert is
    deliberately the only wall (state-backend.md §4; the
    GitHub-ranges allowlist died on NSG rule-quota arithmetic).
    State secrets remain passphrase-encrypted regardless
    (`PULUMI_CONFIG_PASSPHRASE` in CI secrets / local mise env).
-   **Connect timeout**: a CI run waits `table.CONNECT_TIMEOUT` seconds for
    a connection to open, as a local one does
    ([physical/state-backend.md](../physical/state-backend.md) §7.5).
-   **Tenancy co-fate, mitigated**: the backend now shares fate with the
    OCI tenancy (a named risk). Mitigation is the same posture as etcd:
    a **scheduled `pg_dump` to B2** (a timer on the micro),
    **age-encrypted before upload** — the dump holds every stack's
    ciphertext and salt, and B2 is where credentials concentrate.
    The drill of that restore, a part of nodes.md §5 Tier 0, is the
    state-backend rebuild playbook (physical/state-backend.md §7.3).
    Whether it runs is read as operations.md §4 says, and the restore
    taken by hand, with the record of each run, is
    physical/state-backend.md §7.3.1. What the box uploads opens with
    the kit's escrowed age identity. RPO ≤ 24 h on state is fine —
    state is re-derivable from reality (`pulumi refresh`/import) at
    worst.
-   The legacy homelab Postgres backend keeps serving kluster-code
    untouched until that cluster retires.

## 2. Connectivity per job

| Target | Needed by | Path |
| --- | --- | --- |
| OCI / Cloudflare / B2 APIs | all layers (Cloudflare: `dns`, `apps`) | public |
| kube API, cloud Talos apid | `physical`, `k8s-base`, `apps` | public (NLB 6443/50000, mTLS) |
| homelab worker's Talos apid | `physical` | public — the cluster endpoint (NLB 50000), naming `--nodes <homelab>`; the control plane that answers proxies over KubeSpan (**bootstrap verification item**) |
| libvirt + UDM SSH (the device files), UniFi Network API (firewall rules — `physical` only, API-key auth), AdGuard APIs | `physical`, `dns` (AdGuard rewrites) | **per-run ZeroTier join** (pre-authorized CI member identities, gateway.md §2.1/§2.6) — no standing runner; the one inbound port the join uses is the overlay's own UDP to the gateway (gateway.md §4.2 rule 7) |
| State backend | all layers | public TLS (§1) |

Only the `physical` and `dns` jobs touch ZeroTier; `apps` — the stack
that changes daily — reaches the cluster and Cloudflare and nothing on
the LAN, because the split-horizon rewrites its routes imply are applied by `dns` from the
same plain-data declaration (dns.md §3). A typical app image bump
stays entirely public-endpoint, and ZeroTier's availability is not a
dependency of it. An unreachable resolver does not fail the whole up:
the zones converge wherever their steps had already started either way.
The resolvers are configured one after the other, so an unreachable
second resolver fails only its own configuration, while an unreachable
first one holds back the second's too, until it answers again or
`ci-stack dns up --target` updates the second alone
(physical/gateway.md §3). Each CI overlay identity is **confined by Central flow rules**
(managed with the rest of the Central config, architecture.md §5.3)
to the targets its own stack calls — today `ci-physical` to UDM SSH,
the UDM UniFi API and homelab libvirt SSH, and `ci-dns` to the AdGuard
APIs — so a leaked join credential buys neither general LAN access nor
the other identity's reach. The rules name each identity by its node
address rather than its role tag, because a tag is a credential the
member itself presents and a holder of a leaked identity could
withhold it (gateway.md §2.3).

**A route only one run needs is that run's own, installed by the step
that joins it, for the addresses the run dials.** The overlay carries
no route to the home (gateway.md §2.2), and the one run that dials a
home address no member holds is `dns`: the two resolver APIs, on the
container VLAN behind the gateway. So the join action takes a
`routes` input, one `<target> via <next hop>` per line, and installs
each route once its next hop is on a link of the runner, which it is
once the member holds its overlay address. Every `dns` join passes a
host route to each resolver via the gateway's overlay address, and
waits for the resolvers' APIs: the first to answer ends the wait,
which proves the route, the flow rules' leg and the gateway's
forwarding before the stack runs. One resolver down fails only its own
rewrites; both down, or no path to them, fails the job at the wait for
its join, whose error names the targets. The package install, the route
wait and the target wait all run under the join's one deadline, as does
the join's own wait for its service to answer before it joins. The deadline only bounds a
step: what ends a wait early is the answer it waits for, and what the
deadline ends it in is an error naming what never finished and how long
it was waited for. Each of those steps is a subcommand of
`kluster.scripts.zt_reading`, which the action runs by path from the
checkout under the runner's own `python3` and its standard library,
since the runner has no environment of this project's at those steps.
The route grants nothing the flow rules do not: they
admit `ci-dns` to exactly those two addresses on the API port, and
whatever else the runner dials through the route is dropped at the
first hop. `test_workflow_shape` holds every `dns` join's routes and
targets against the resolver census, and every `physical` join, with no
route, to both shells it dials: the gateway's and the homelab host's,
each of which has to answer before the join returns.

**Every join ends in a reading, whether it passed or not**, so that a
run that reached the home and one that did not can be compared on the
same terms. The action's last step runs the same script's `reading`
the same way, which prints one `zt-reading:` line, shown wrapped
here for a `physical` run:

    zt-reading: member=ci-physical
      roots=DIRECT/26ms/ipv4,DIRECT/103ms/ipv4 mtu=1280 netconf=1280
      udm=RELAY/?ms Aetf-Arch-Homelab=DIRECT/16ms/ipv4

**A join runs beside the job's installs.** Most of it is the wait for its
paths to come up, and it needs nothing that the installs make, so every
job that joins starts it right after the checkout, as a background step,
installs the stack tools and the backend's bundle meanwhile, and waits for
it with a `wait: join` step ahead of the first step that runs anything
else. The join's deadline and the bound of its step count from its own
start, and its reading ends it there too. A step in the background that
fails, or exceeds its `timeout-minutes`, fails the job at the `wait` and
not before, so no step may run a command of the job's until then. What
the step exports, `ZT_READING_KEPT` among it, reaches the steps after the
`wait`, and GitHub runs a `wait` whatever has failed before it: a job whose
install fails still waits for its join, and still takes the reading again
at its end (below). A `wait` for a step whose `if:` skipped it, as in the
entries of the drift matrix that do not join, passes at once. The join and
the installs share nothing on the runner: the join runs `python3 -I -S`,
which reads neither the project's environment nor the variables the
installs export, and unpacks its package with no package manager's lock.
`test_every_step_of_a_job_an_alert_reads_is_bounded_inside_its_job` holds
each background step to a `wait` that names it, ahead of any command.

**The reading covers every member the join dials**, and the members
come from the join's own inputs and the roster rather than from a list
of their own. A target the roster places a member at is that member,
and a target no member holds is the member that the run's route to it
names as the next hop: a `physical` run reads the gateway and the
homelab host, the two shells it waits for, and a `dns` run reads the
gateway, through which its routes reach the resolvers. Each member's
field, named as the roster names it, says how that member is reached:
`DIRECT` or `RELAY` (through a root or ZeroTier's TCP relay), with the
latency ZeroTier measured and the address family of the physical path.
The member is found by its node id in the roster, and `roots=` reads
the planet roots the same way. `mtu=` is the overlay interface's MTU as
`ip link` reads it, and `netconf=` the MTU the network's configuration
handed the daemon: the two agree once Central's value has reached the
runner.

A field the reading could not read is the failure as one word: its
`errno` name, or the exception's own. The reading is a diagnostic:
nothing it finds fails the job, and it runs under a bound of its own
inside the minute the join's deadline leaves before a caller's cap. A
reading the step's `timeout` ends still prints what it had taken,
marked `cut=timeout`.

**A job that joined reads the paths again when it fails.** A path can
lapse after the join has passed, so a failing job's reading at the join
says how its members were reached minutes before the failure, not at
it. The join's reading keeps what it was taken from in the job's
temporary directory and exports `ZT_READING_KEPT`, naming that file, to
the job's later steps. The last step of every job that joins runs on
`failure()` wherever that variable is set, and takes the same reading
again, printed as a `zt-reading(at-failure):` line under a bound of
its own step's. It never fails the job. `test_zerotier_action` finds every job
that joins in the workflows and runs that step after the action's own
reading.

**The repository is public, and so are its logs.** Nothing the join
prints carries the address or port of a peer's physical path: either
reading prints only the path's kind, its latency and its family, and
every line it prints passes the same filter. The `zerotier-cli peers`
listing the wait prints every ten rounds goes through that filter too,
which `test_zerotier_action` holds against a listing in each form an
address and port are written in.

Residual on
record (audit M6): the AdGuard credential is full-admin (AdGuard has
no scoped API), so LAN-DNS control rides the `dns` tier — the tier
that already holds the Cloudflare token, and therefore the whole of
this installation's naming rather than only its LAN half. `apps`, the
tier that changes daily, holds neither that credential nor a ZeroTier
identity.

**Join mechanics: which jobs join.** **A job joins the overlay exactly
when its run dials an address the overlay carries, and never because
its Environment happens to carry an identity.** The identity a job
joins with is whatever its Environment's `ZEROTIER_IDENTITY` holds, so
the Environment is the identity's carrier, but carrying one is no
reason to join. Whether a run dials is a property of the stack's
providers and of the command. The runs that dial today are an `up` of
`physical` or `dns`; any `physical` preview; a `--refresh` of either
stack; and the join proof below. A `physical` preview dials because the
`physical` program's providers read the devices they manage while the
engine plans, in `configure`, `check` or `diff`, and not only when they
write. Today those reads reach the gateway's shell, over which every
device-files resource's `diff` reads the device and `pd_lease`'s
`check` reads the lease ([physical/gateway.md](../physical/gateway.md)
§3, §4.2); the UniFi controller, which `unifi_bgp`'s `diff` reads; and
the homelab host, whose libvirt session the provider opens as soon as
the engine configures it
([physical/homelab-host.md](../physical/homelab-host.md) §6). A `dns` preview
without `--refresh` calls only `configure`, `check` and `diff` on its
dynamic providers, none of which opens a connection, so it dials
nothing over the overlay, and `k8s-base` and `apps` reach nothing on
the LAN. The jobs that join today are therefore `plan-physical`,
`up-physical` and `up-dns` on the merge chain, `drift-physical`,
the `dns` entry of the drift matrix, and the join proof. The chain's own
`plan-dns` and a pull request's `preview (dns)` and `prove (dns)` do not
join: they hold no identity's lock, wait on no gateway, and do not fail
when the gateway is down. `test_workflow_shape` holds that no job a pull
request runs both runs `pulumi` and joins, and
`test_dns_preview_dials_nothing` holds the premise under it: every
dynamic provider the `dns` program declares answers `configure`,
`check` and `diff` with every connection refused.

**The join proof**, `join (dns)` in `preview.yml`, is the one job a pull
request runs that joins. It proves the join action, under the `dns`
identity's inputs, on a change under `.github/` — to the action, the
release it pins, a runner label, or the inputs a workflow joins with —
or to `kluster.scripts.zt_reading`, the one script the action runs from
the checkout, which is the kind of change a pull request's run can
prove. `physical`'s join, whose wait needs every target to answer, is
first exercised by `plan-physical` on `main`, and a change to the flow
rules or the roster is proved by no pull request at all. It runs the
checkout and the join and nothing else, with `up-dns`'s routes and
wait, in the background and waited for as every join is, in the `dns`
Environment, and only when the change touches `.github/` or that script,
by a path filter of its own, so that the previews' stack matrix never
picks it up. It reports like the previews
and is no required check. Review holds both the workflow's trigger and
the job's filter to match the join action, every file of the checkout
the action names in a step's `env:`, and every workflow that holds a
join.

**Why the `dns` identity stays in the any-branch `dns` Environment.**
Moving it to an Environment that only protected branches can name would
stop no actor, because a pull request's run already reaches what the
identity reaches. It holds the AdGuard login, which is `dns`
configuration under the stack passphrase, and the kubeconfig, which is
`k8s-base` and `apps` configuration. A pod the kubeconfig places on the
worker, outside the application base's egress block
([declarative/workloads.md](../declarative/workloads.md), "Network
policy"), reaches the resolvers' API through the cluster zone's allow
toward Internal
([physical/gateway.md](../physical/gateway.md) §4.2 rule 3; the
container VLAN sits in the LAN zone, gateway.md §4.1). The move becomes a control
the day that path closes or the kubeconfig leaves the reach of pull
requests, and this paragraph is false from that day.

**One identity is live in one job at a time, and the lock queues.** A
join cannot span jobs — each is its own runner VM — and ZeroTier maps a
member to one endpoint at a time, so **one identity must never be live
in two jobs at once**; two that share it flap. No workflow-level setting
arranges that. The deploy chain's `concurrency: deploy` group
serializes deploys against deploys, but a drift run joins with the very
same Environments' identities, and a pull request's join proof joins
with the `dns` one. The lock therefore has to name the identity rather
than the workflow: every joining job takes a **job-level `concurrency`
group named for the stack whose identity it joins with** — `zt-dns` or
`zt-physical` — and because a concurrency group is repository-wide,
that one name serializes the merge chain, drift and the join proof
against each other. The two physical Environments share `zt-physical`:
the plan and the apply are separate credential partitions but are meant
to carry the same member. A job-level group may read the `matrix`
context, which a job-level `if` cannot, so the drift matrix keys each
entry on a lock of its own; its entries that do not join take a key
that only another drift run collides with, because two entries of one
run sharing a key is the case GitHub does not serialize reliably.

**Every job-level concurrency group a joining job enters declares
`queue: max`, so a group delays a joining job and never cancels it.**
Under GitHub's default a group keeps one pending entry, and a newer
entry cancels it; a cancelled job is neither success nor failure, so a
deploy job cancelled that way would silently not apply, and a drift
check silently not run. Under `queue: max` a group keeps up to 100
pending entries and starts them in roughly the order each started
waiting (GitHub does not guarantee the order, and nothing here depends
on it); GitHub refuses it beside `cancel-in-progress: true`.
The entrants of each group are few — `zt-physical`'s are the physical
plan and apply and the drift check, `zt-dns`'s are `up-dns`, the drift
check and the join proof — so the ceiling is out of reach. A merge-chain
job's result is therefore `cancelled` only by a hand, by its own bound
outside every step (§3), or with a pending run that a newer push replaces
(below). One that no runner took is shown as `cancelled` too, but its
result is `abandoned`, which the alert reads (§3).
`test_workflow_shape` holds every joining job to its identity's one
group, no two identities to one group, and every entry of such a group, a
workflow-level one included, to `queue: max`, reading group names without
regard to case, as GitHub does.

What the lock still costs is waiting. Per stack, a deploy job waits
behind a drift check that holds the identity, and an `up-dns` also
behind a join proof, with the applies of the cluster behind it (§3). A
drift identity of its own would let them run side by side, for the price of a roster entry, a flow-rules block, a secret
row and a rotation, to save a few minutes of overlap a week. The
workflow-level `deploy` group stays at its default: a pending deploy
run that a newer push supersedes is replaced by a run that applies a
superset of its changes.

Rejected alternatives and the join-latency expectation:
physical/gateway.md §2.6. The member roster the two identities sit in,
with their addressing and role tag: physical/gateway.md §2.1.

## 3. Pipeline shape

Job names below are the ones the checks tab shows.

```text
PR      checks.yml:         static | prose | tests-0 | tests-1 | tests-2 ─→ checks
push                          (AGENTS.md's gate as CI runs it, without
                               the cloud; its jobs run side by side, and
                               `checks`, green only when every one of
                               them succeeded, is the one required
                               context they report (§5) — the step list
                               is the workflow's own, and a pull request
                               runs every step a push does; `checks`
                               runs only on a pull request, and the
                               `alert` job only on a push)
                            ──any failed or abandoned, on a push──→ alert

PR      preview.yml:        changes ─→ preview (dns | k8s-base | apps)
                              (parallel, report-only; all three or none —
                               the three filters are one pattern list — and
                               none for a change that reaches no stack;
                               physical has no PR preview — its credentials
                               are main-only, see partitioning below)
                            └─→ join (dns)
                              (only on a change under .github/;
                               report-only like the previews, and not a
                               required check)

        noop-automerge.yml: classify ─→ prove (dns | k8s-base | apps) ─→ merge
                              (its own workflow, not a reader of
                               preview's verdict; a pull request off
                               its allow-list stops at classify; each
                               proof is a job of its own, and merge asks
                               for the success of each by name)

        sdk-regenerate.yml: regenerate ─→ static checks ─→ push onto the branch
                              (renovate's branches touching Pulumi.yaml
                               only; the push is the dispatch App's, so
                               the pushed head's runs, the suite's among
                               them, start on their own — see the
                               bridged-SDK bullet)

merge   deploy.yml:         detect ─┬→ plan-physical ─→ up-physical [gate]
                                    ├→ plan-dns
                                    ├→ plan-k8s-base
                                    └→ plan-apps
                              up-dns       behind up-physical and plan-dns
                              up-k8s-base  behind up-dns and plan-k8s-base
                              up-apps      behind up-k8s-base and plan-apps
                            (each stack runs only when detect selects it, and
                             is planned only when physical is selected too;
                             workflow_dispatch and unproven changes select
                             every deployed stack; an `up` whose plan says
                             "nothing to write" is skipped, where nothing
                             ahead of it changed what the plan read; a
                             rewrite of physical's state alone is applied
                             inside plan-physical)
                            Kubernetes behind its pin ──→ kubernetes-issue
                            up-physical's Kubernetes report ──→ kubernetes-report
                              (both write the `kubernetes` issue through
                               alert.yml — see the Kubernetes bullet)
                            any of them failed or abandoned ──→ alert

weekly  drift.yml:          drift-physical (physical, also reads Kubernetes against its pin)
                            drift (dns | k8s-base | apps)
                              (workflow_dispatch only, fired Mondays by
                               the ops repo's drift-trigger.yml as the
                               trigger App — see the drift bullet)
                            any job failed or abandoned ──→ alert

        alert.yml:          write
                              (called, never triggered: it is the `alert`
                               job above, and checks.yml's and images.yml's,
                               and deploy.yml's kubernetes-issue and
                               kubernetes-report
                               — see the alert-producer bullet)
```

-   **The gate runs as jobs side by side, and `checks` answers for them
    all.** `static` is what needs no container, `prose` is the markdown,
    and each `tests-<n>` is one part of the suite, by `pytest`'s
    `--part` ([testing.md](testing.md) §1). `main` requires one context
    of them, `checks`, a last job that `needs:` every one. It is
    conditioned `always()`, because a job is skipped where one it needs
    did not succeed, and a required context whose job is skipped counts
    as passed. **It passes on `success` alone**: a job that no runner
    took ends without a step run, and its result reads `abandoned`, which
    is not among the results GitHub documents, so a list of the bad ones
    would let it by. **A part is a job of its own and not an entry of a
    matrix**, because a matrix has one result for all its jobs, and
    GitHub does not document what it is where they disagree.
    `tests/test_workflow_shape.py` holds the parts to the whole suite,
    and `checks` to the result of every one of these jobs. On a push
    nothing reads the context, and the job stands down: a newer push
    cancels the jobs of the run on `main`, and a red verdict on them would
    be a failure for the alert to read, where a superseded run stays
    silent.
-   **A newer push cancels a run of the gate job by job.** Each job but
    `checks` is in a concurrency group of its own, `checks-<job>` with
    the ref. A cancelled run still owes its `checks`, red and on the old
    head, and that job waits for a runner like any other. In a group of
    the whole workflow, no job of the new run would start until it had
    one.
-   **`checks` is not reported until every job it needs has ended.**
    GitHub creates a job's check only then, so while the parts run, the
    pull request reports no `checks` at all rather than a pending one.
    The unattended merge (below) and `dispatch merge` wait for it to be
    reported first.
-   **The suite is in three parts: a third is what brings the longest
    under ten minutes on the slower class of runner, and a fourth would
    end no sooner.** A part pays for its own runner before its first case,
    about three minutes, nearly all of it the images (below), and takes
    one of the twenty jobs the account runs at once, which every open
    pull request and `main` share. With three, the longest part's cases
    take about two thirds of the time the longest of two takes. With
    four, the modules fall so that the longest part is as long as the
    longest of three. The number is the count of the `tests-<n>` jobs,
    and the cases' durations each part's log prints are what it is read
    again from.
-   **The prose gate checks the markdown that an event changed, and the
    whole tree where the event has no base commit or changes the gate's
    machinery; one run of the checker reads all of it.**
    `ltex-cli-plus` checks the markdown files an event added or
    modified — a pull request's against the `main` it merges onto, a
    push's against the commit `main` moved from. An event checks **every**
    markdown file in the tree instead when it has no base commit to
    diff against, or when it changes the prose gate's machinery: a file,
    other than the prose it judges, that decides which checker runs or
    what it is configured with — today its pin and lock, the word lists,
    the scripts that write its configuration and run it, and the
    workflow that runs them. The prose step runs the `prose` script
    (`kluster.scripts.prose`), whose `MACHINERY` is the census of those
    files, and `tests/test_prose_scope.py` fails when that census stops
    naming the modules that write the checker's configuration and run
    it, wherever they live. The whole-tree pass is there so that
    a bumped checker or a dropped dictionary word is proven against the
    prose it judges rather than landing for the next change to an
    affected file to fail on. Neither way picks
    up the generated SDKs under `sdks/`: their markdown is the
    generator's text, written back as it was on every regeneration, and
    the script leaves the directory out the way `basedpyright` and `ruff` do,
    which `tests/test_prose_scope.py` holds. **All the files go to one
    run**, because what a run costs beyond its text is its start: a Java
    machine, a language server and the loading of the rules, most of the
    time that a file of ordinary length takes when it is checked alone.
    A run for each core, with a share of the files, ends no sooner: every
    process pays for that start and compiles the checker's code again, and
    together they take more than twice the processor time of one.
    **The run ends only because its server is told to log next to
    nothing**: `ltex-cli-plus` never reads what its server logs, and a
    server that has filled that pipe waits for good. The setting is in the
    configuration that `ltex-config` writes, whose module
    (`kluster.scripts.ltex_config`) says how the defect works and when the
    setting goes. The script annotates each finding with its file and line,
    so that it stands on the page of the workflow run, which shows the
    first ten; the log has them all. The checker names each file as it
    comes to it, so where a run hangs for another reason, and the step's
    bound ends it, the last line of the log names the file.
    `tests/test_prose_step.py` holds the annotation, and that a finding
    fails the step, against the pinned checker.

-   **The images the appliance's roles are tested in are on the runner
    before the tests start.** `tests/test_state_roles.py` runs the
    appliance's Postgres and the pooler in front of it in the images
    the box runs, and skips where no copy of either is local rather than
    fetch one in the middle of a run. A runner starts with an empty image
    store, so without a pull every one of its cases skips. The `Podman`
    step of each part pulls the images `settings.POSTGRES_IMAGE` and
    `settings.PGBOUNCER_IMAGE` pin -- each by its tag and the digest the box
    runs, so CI tests the images a box is running -- by those digests, and
    tags each with its pin's repository and tag, which is what lets the
    pinned reference resolve to it locally. Postgres's comes from
    `mirror.gcr.io`, Google's mirror of Docker Hub: Docker Hub limits
    anonymous pulls per address, and a runner's address is shared, so a
    pull from Docker Hub itself fails at random. The pooler's comes from
    its own registry, GitHub's. Pulling by the digest means each registry
    serves the pinned image or nothing. The cost is
    small beside what it buys: the pull takes seconds, and the module
    a small share of the suite's time.
    Those cases are the only ones that hold the box's roles, its client
    authentication and its dump script to a real server. A pull that fails fails the step rather
    than leaving the module to skip, since a green run that skipped it
    would read as one that proved it.
-   **Every other image a case runs is pulled in a step of its own,
    `Images`, before `Tests`.** A runner's image store starts empty, and
    a pull inside the suite competes with the four workers' containers,
    and with the other workers pulling the same image for a module
    fixture of their own: such pulls have run past their 45-second bound
    at an eighth of the rate the same runner pulls at with nothing else
    running, and the cases waiting on them failed. What the step pulls is
    the census in `tests/pinned_image.py`, every image a case pulls, and
    `pulled`, through which every case pulls, refuses an image the
    census does not hold, so an image cannot reach the suite without
    reaching the step. Each part pulls the whole of it, because the census
    does not say which module runs which image. The step runs `pytest --pull-images`, an option
    `tests/conftest.py` registers, which pulls the census and exits
    before collecting anything: the census is part of the suite, which a
    console script under `src/` cannot import. It pulls one image at a
    time, a workaround for a race in podman's storage library that is
    open upstream (`podman-container-tools/podman#29641`): two podman
    processes writing layers into one store at once can have one remove
    the other's staging directory mid-commit, failing that pull with
    `no such file or directory`. With one pull at a time, one podman
    process at most holds the store. `PULLS_AT_ONCE` in
    `tests/pinned_image.py` is the whole workaround, and says when it
    goes back to four.
    A registry's "too many requests" answer is tried again after a wait
    that doubles, a bounded number of times: `mirror.gcr.io` limits
    requests by address as Docker Hub does, the address is shared with
    other tenants, and podman does not retry the answer. Any other
    failure fails the step, naming the image and podman's error. Inside
    the suite, `pulled` then finds each image local, and its bound stays
    the stop-loss for one the step did not fetch. The step's bound, 15
    minutes, is derived from what it does until its green runs say
    otherwise: the census is about 4 GB to download, which the slowest
    idle rate measured on these runners, 161 MB in 12 s, pulls in about
    five minutes one image at a time. Its log names each image, its size
    on disk and the seconds its pull took, which is what the bound is
    read again from, by the rule of the step-bound bullet below.
-   **The podman every case runs containers on is pinned: a podman 6
    release, the line the workstations run, moved by renovate once it
    is a release-age old.** A case that runs a container judges the
    podman it runs on as much as the declaration it reads, so CI runs
    the podman the suite is written against rather than the runner
    image's, whose release follows Ubuntu's and lags a workstation's.
    The podman project publishes no engine for Linux, only its remote
    client, so the pin is `mgoltzsche/podman-static`: upstream's podman
    built statically with `conmon`, `crun`, `runc`, `netavark`,
    `aardvark-dns`, `pasta`, `fuse-overlayfs` and `catatonit`, one
    release per podman release and under its version. It carries no
    systemd support, so it manages its control groups itself and logs
    its events to a file, where a workstation's podman hands both to
    systemd.
-   **The pin is `mise.ci.toml`'s, which only the suite's parts load.** mise
    loads that configuration beside `mise.toml` only where `MISE_ENV`
    is `ci`. `checks.yml` sets that on those jobs, so their install puts the
    pinned podman in and their `mise x` puts it on the path ahead of the
    runner's. Nothing else sets it, so a workstation's `mise x` keeps
    that host's own podman. Its lock is
    `mise.ci.lock`, which `mise.toml`'s `locked` binds as it binds
    `mise.lock`; `tests/test_mise_lock.py` holds every pin to an entry
    carrying a sum, and `MISE_ENV=ci mise lock <tool>` moves an entry.
    Renovate's mise manager reads the file by its name and writes its
    lock under `MISE_ENV=ci`, so a release moves the pin in the
    `toolchain` group's pull request like any other mise pin.
-   **The `Podman` step fits the runner to the pinned build and asserts
    its version.** It takes the archive's binaries and not its
    configuration. Two files in the runner user's configuration fit the
    runner's own to them: a drop-in in `containers.conf.d` names the
    pinned build's `conmon`, OCI runtimes, `catatonit` and helper
    binaries, which would otherwise resolve to the runner image's
    copies, found first on the default search paths, and a
    `storage.conf` keeps the store in the user's home, where without one
    this podman takes the root-owned store the runner's
    `/usr/share/containers/storage.conf` names. The step also turns off
    `kernel.apparmor_restrict_unprivileged_userns`, Ubuntu's restriction
    that admits an unprivileged user namespace only to a program a
    security profile names: the runner's podman profile names
    `/usr/bin/podman` alone, so with the restriction on, the pinned
    podman cannot enter its rootless namespace. It raises
    `fs.inotify.max_user_instances` to 1280 where it is lower, the value
    the runner image means to set but writes into `/etc/sysctl.conf`,
    which this Ubuntu's `systemd-sysctl` does not read, so the kernel's
    default of 128 stands. That limit is the runner user's, and every
    `inotify` instance made in a rootless container counts against it,
    whatever user ID its process holds inside. A live `conmon` holds one
    for its container's OOM watch and a `pasta` one for its namespace,
    so the suite's concurrent containers hold more than 128 at their
    peak. `conmon` and `pasta` carry on without one, and the pinned
    Authelia does not: its users-file watcher is one, and it exits at
    start with `too many open files`. The raise is a workaround for the
    image's defect, `actions/runner-images#15108`, kept to one block of
    the step that comes out whole once the image's own value is live:
    the step reads the value first and, when it is already 1280 or
    above, leaves it and logs a notice that the raise can go. The runner
    is a VM the job alone uses. The step fails unless podman reports the
    pinned version, and its log names the buildah that podman carries
    and every runtime piece by path and version, which is what a case
    that fails in that run ran on.
-   **Each job of `checks.yml` installs only the mise tools it executes,
    with `MISE_EXEC_AUTO_INSTALL=false` at workflow level.** Each
    `jdx/mise-action` step passes `install_args` naming its own subset so
    neither install nor cache carries tools the job never invokes:
    `static` installs `uv` alone, `prose` installs `uv` and
    `github:ltex-plus/ltex-ls-plus`, and each `tests-<n>` part (with
    `MISE_ENV: ci`) installs every tool pinned in `mise.toml` and
    `mise.ci.toml` except the workstation-only tools (`cmctl`, `doggo`,
    `gh`). Setting `MISE_EXEC_AUTO_INSTALL: 'false'` in the workflow's
    `env` keeps later `mise x -- ...` invocations — `prose`'s calls to
    `ltex-cli-plus` and the test suite's tool lookups — from installing
    the omitted tools from `mise.toml`. `tests/test_workflow_shape.py`
    holds every `jdx/mise-action` step of `checks.yml` to a non-empty
    `install_args`, `MISE_EXEC_AUTO_INSTALL=false`, and exact membership
    against `mise.toml` and `mise.ci.toml`.

-   **Every job that runs a stack's program sets up through one action,
    `stack-tools`.** A stack job — every job of `deploy.yml` but those
    that call the alert producer, `preview`, `drift-physical`, `drift`,
    and the proofs of noop-automerge — reads its checkout, the start of
    its join where it joins, the `.github/actions/stack-tools` composite
    action, the state-backend action, the wait for that join (§2), and
    then its own steps: the `pulumi` command it runs (`plan-physical`
    runs its plan and, on state-only, the guarded apply, and
    `up-physical` runs two, the refresh before its update and the
    apply, with `handed-down` ahead of all that writes and behind it); in
    `plan-physical` and `up-physical`, the Kubernetes reading
    (the Kubernetes bullet below); and, in a job that joined, the join's
    reading again on failure. The composite holds what every such job
    needs on the runner before the program runs, in one place: mise at
    its pin (the installer bullet below) installing only the tool subset
    named by its `tools` input (default `pulumi uv`, widened to `pulumi
    uv conda:libxslt kubectl talosctl` for `physical` jobs), `uv sync
    --locked --no-dev` for the runtime Python environment,
    `MISE_EXEC_AUTO_INSTALL=false` exported to `$GITHUB_ENV` so later
    `mise x -- ...` steps do not install the omitted tools from
    `mise.toml`, the byte code of the programs named by its `programs`
    input, and the plugin install (the token bullet below). The jobs of
    `checks.yml` and `sdk-regenerate.yml` run no stack and set up on
    their own. The install runs before the state backend is written into
    the checkout, so the CLI finds no backend then. It needs none: it
    reads the backend only for Pulumi Cloud credentials to hand the
    plugins it installs, and for the registry to resolve a package
    through, and with no backend it finds no credentials and the
    unauthenticated registry, as it does with this repository's Postgres
    one (the CLI's `plugin install` and `PluginCloudCredentialEnv`).
-   **The cache holds the finished install, as one image that is
    mounted.** Outside `physical`, where `stack-tools` has its `cache`
    input at `'true'`, the tools, the interpreter, `.venv`, the plugins
    and the byte code are one entry of the Actions cache, and not the
    package caches they are made from, which every job would install
    from again. The entry is an image of a read-only file system
    (`squashfs`): a job mounts each directory at the path it was made
    at, under an overlay that takes what the job writes, and unpacks
    nothing. The install is tens of thousands of files, and more than a
    gigabyte of plugins of which a stack loads a few, so unpacking it
    takes longer than fetching it. The key is made of everything that
    decides the content: the action's own file, its `tools` and
    `programs`, `.python-version`, `mise.lock`, `uv.lock`,
    `pyproject.toml` and each SDK's, and `Pulumi.yaml`. No entry is
    restored under another key. A job that finds none makes the install,
    packs it before its program runs, and saves it when it has
    succeeded; a run on `main` after a lock moves is what makes the
    entry for every branch. Over a mounted install `mise install
    --locked`, `uv sync --locked` and `pulumi plugin install` still run,
    and settle a difference if they find any. That sync leaves out this
    repository's own packages, whose `pyproject.toml` is in the key.
-   **The byte code is part of the install.** Compiling what a stack's
    program imports takes several times as long as loading it compiled.
    The step imports each program that `programs` names, beside the
    plugin install, which leaves the byte code of every module it loads
    under `PYTHONPYCACHEPREFIX`, one directory outside the checkout.
    Byte code is ordinarily good for a source file of the same size and
    time. A package's files keep their times through the image, and a
    checkout sets its own anew, so in a cached install the byte code of
    `src/` and `sdks/` is compiled to be checked against the hash of its
    source: a module that has not changed since the entry was made is
    not compiled, and one that has is compiled by the run that imports
    it. The hash finds a module that changed, and vouches for nothing:
    no one compares the byte code itself with the source
    ([threat-model.md](../threat-model.md) §2.5). The Kubernetes SDK's
    is made whole beside theirs, because a program loads the modules of
    that SDK as it declares, and not when it is imported. In `physical`
    the import runs beside the plugin install as well, and its byte code
    serves the commands of that one job. A program that does not import
    costs its own byte code and not the install, which serves other
    stacks: the log names it, and the run of its stack is what fails.
-   **What `stack-tools` exports keeps the environment as it made it.**
    Pulumi's language host runs `uv sync --inexact` of its own ahead of
    every program, under uv's defaults, and prints nothing of it: that
    installs the `dev` group into every job, and builds this
    repository's packages again, since uv takes one whose
    `pyproject.toml` is newer than its install for stale. So the action
    exports `UV_NO_DEV`, `UV_LOCKED` and `UV_NO_INSTALL_LOCAL`, under
    which that sync checks the environment against the lock and adds
    nothing. The `uv run` of a later step syncs as well, and does not
    read `UV_NO_INSTALL_LOCAL`, so `UV_NO_SYNC` keeps it from building
    those packages again. They reach the jobs that use this action and
    no other, so none that needs the `dev` group.
    `tests/test_workflow_shape.py` asks uv what that sync would install
    under them.
-   **Every job that runs the program installs its plugins first, with
    the job's token.** The step `Install the plugins and compile the
    programs` of `stack-tools` runs
    `pulumi plugin install` with no arguments ahead of the step that
    previews or applies, which asks the language host for the plugins
    the installed packages name, the set the program's own run resolves.
    Each package says where its plugin is published. The talos
    provider's names a `github://` server, and the CLI fetches a
    plugin from such a server through GitHub's REST API, trying a
    direct release download first only for the `pulumi` organization's
    own. That API limits an unauthenticated address, and a runner's
    address is shared, so an unauthenticated fetch fails at random:
    `rate limit exceeded: 403`, an error the preview reports as a plugin
    it could not install. The CLI authenticates that fetch with
    `GITHUB_TOKEN` when it is set, so the step sets it to the job's own
    token, `github.token`, whose purpose is the job's own calls to
    GitHub. **The token is the plugin install's alone.** The import that
    makes the byte code in the same step runs without it. The github
    provider takes `GITHUB_TOKEN` as its credential when its
    configuration names none, so a step that runs the program with it
    set would hand the job's token to any github provider declared
    without a token of its own. A failed install fails the job's
    `stack-tools` step, ahead of the program. A test in `checks` reads
    each job's steps with a local composite action's steps in the place
    of the step that uses it, and
    holds every job whose steps run the program to an authenticated
    install before the first of them, and the token to no step that
    runs the program.
-   **`detect` skips unaffected stacks at the front of `deploy.yml`.**
    Its single step runs `src/kluster/scripts/deploy_affected.py`
    (also registered as `deploy-affected`) under `python3 -I -S` with no
    project environment, using only the standard library and
    `kluster.conventions`, which with the scripts is all that the job
    checks out. **The paths a push changes decide only where the last
    successful deploy is the commit the push started from**,
    `github.event.before`. **In every other case it selects every
    deployed stack**, since a run between the two, one that failed or
    was cancelled partway, may have applied some of its stacks, and no
    difference between two commits shows that. Where the push reverts
    the commit whose run failed, the difference from the last deploy is
    empty, while a stack still holds what the failed run wrote. With
    nothing between them, the push's own changes are all that an apply
    can find, so a push that changes no file selects no stack. GitHub's
    API answers in two requests: the last successful `deploy.yml` run on
    `main`, for which `detect` holds `actions: read`, and the comparison
    of `github.event.before` with `github.sha`, which lists the changed
    files. **An answer that is not a whole list of paths over an
    ancestor range selects every deployed stack as well.** The list is
    whole only where the comparison's status is `ahead`, which says that
    the push moved `main` forward, and it is shorter than 300 files: the
    API cuts it there and says nothing of the rest. So a range of 300
    files or more runs the whole chain, as does a request that fails or
    a malformed answer. In a list that is whole, it classifies every
    changed path (both names of a renamed file) with a fail-closed leaf-node
    allowlist and no AST or YAML parsing: inert paths (`docs/`, `tests/`,
    `docker/`, `.vscode/`, any `*.md` file, root `LICENSE*` files,
    repo config files, `checkpoints/`, `escrow/`, `bin/`, `.claude/`,
    operator stack files, operator-only stack modules under
    `src/kluster/stacks/`, and inert workstation scripts under
    `src/kluster/scripts/`) affect no deployed stack; the `apps` leaf
    paths (`Pulumi.apps.yaml`, `versions/apps.yaml`,
    `src/kluster/stacks/apps.py`, and application packages under
    `src/kluster/components/apps/<app>/`, leaving shared modules directly
    under `src/kluster/components/apps/` to fall back) affect `apps`
    alone. The boundaries that keep those leaf paths isolated — only the
    `apps` stack imports application packages, and deploy scripts import
    no inert script — are enforced by `import-linter` contracts in
    `pyproject.toml`. Any event or path outside that allowlist —
    `workflow_dispatch`, non-`apps` stack or version files
    (`Pulumi.<stack>.yaml`, `versions/physical.yaml`,
    `versions/k8s-base.yaml`, `versions/shared.yaml`), `Pulumi.yaml`, any
    other file under `src/`, or any shared infrastructure file
    (`.github/`, `mise.toml`, `pyproject.toml`, `uv.lock`, `sdks/`,
    `packages/`) — falls back conservatively to every deployed stack.
    `detect` writes `physical`, `dns`, `k8s-base`, and `apps` as boolean
    outputs, and `alert` includes `detect` in `needs`, so a detector
    failure is never silent.
    `tests/test_deploy_affected.py` holds the classifier, what it makes
    of each answer the API gives, its step run from the job's checkout
    alone, and the contract coverage.
-   **A push plans every selected stack side by side, and applies, in the
    order of who reads whom, those that have something to write or may read
    what the run wrote.** `plan-physical`, `plan-dns`, `plan-k8s-base` and
    `plan-apps` all run behind `detect` alone. The applies wait for each
    other, by the rule of the two bullets after this one. A stack is planned
    only where `physical` is selected too: `detect` selects no stack, `apps`
    alone or all of them, so a push to `apps` alone has nothing ahead of its
    `up` and goes straight to it. A plan takes no lock and writes nothing,
    and the backend moves a checkpoint whole, so a plan beside an apply reads
    the state from before a write or from after it. Every `Up` step runs with
    `--skip-preview`, since nobody would read what it previewed.

    `physical` differs because its resource changes sit
    behind the approval gate: **`plan-physical`** runs `stack-plan --stack
    physical --save-state-only-plan <file>` in the ungated `physical-plan`
    environment first, and its verdict decides which `up` of `physical`
    runs, if any:

    | What an `up` would write | What the chain does |
    |---|---|
    | nothing (the common case: shared-code and lockfile merges) | both `Apply state-only` and `up-physical` are skipped, and the chain proceeds with **zero clicks** |
    | a resource step | `up-physical` runs in the gated `physical` environment, and every apply waits for the approval (correct: downstream layers may depend on the physical change) |
    | state, with no resource step | `Apply state-only` inside `plan-physical` applies it in `physical-plan`, unattended, and the chain proceeds |

    Whatever the preview found, a cluster that runs a Kubernetes release
    behind its pin is routed as a resource step is, to `up-physical`,
    whose approval upgrades it before the apply (the Kubernetes bullet
    below).

    **The approval is asked for on the ledger.** A landing (`dispatch land`
    or `dispatch merge <pr> <head> --land`) that follows a deploy to its
    approval puts `operator/action` on the
    issue of each pull request whose ready record names a resource step,
    with the run, what a preview showed and the operator's word, or files
    an issue that asks ([dispatch.md](dispatch.md) §2.1). It then ends,
    since every deploy waits behind that one.

    **The approval gate guards every resource change of `physical`, not
    every apply of it.** A layer that can root the gateway changes
    nothing a provider holds before a human has read the plan; a
    rewrite of the state alone changes no resource, the change that
    produced it was reviewed in its pull request, and anything it makes
    possible later is a resource step, which waits for the approval
    then: a `protect` it removes, for one, lets a later plan delete the
    resource, and that delete waits. `plan-physical` already runs in
    `physical-plan`, which holds `physical`'s credentials (the
    partitioning bullet below), so applying state-only there moves none.

    **`up-physical` applies without a preview of its own**, by
    `--skip-preview`, because nothing would rely on one. The approver has
    read `plan-physical`'s log, the update follows a preview at once with
    nobody reading it, and the CLI holds an update to its own preview only
    under `--strict` (`PreviewThenPrompt` in `pkg/backend/apply.go` at
    3.281.0). What a preview would refuse has been looked for at the same
    commit. The one in `plan-physical` fails on a program that raises, on
    a resource whose `check` or `diff` fails, and on a replace or a delete
    that `protect` forbids, and the job then ends with no verdict and
    nothing to approve. `refresh-before-update` runs the program once more
    just ahead of the `Up`, wherever the state holds a resource for it to
    refresh, and fails on a program that raises.

    **What that gives up** is a refusal with nothing written for what has
    come to fail since the plan. The update meets such a failure partway,
    with the steps ahead of it applied. `protect` refuses in the update
    too, and keeps the resource that carries it: a replace where the
    resource is planned, and a delete at the resource's own step, after
    every step of the program and the deletes of what depends on it. The
    job then fails, the chain stops, and the next run plans from the state
    as it was left, as after any update that fails. `Apply state-only`
    keeps its preview, which is held to the saved plan and so refuses a
    step with nothing written (below).

    **A job skips an `up` only on a verdict that the `up` would write
    nothing, and that no other apply of the run could have changed since
    (the next bullet). That verdict is `stack-plan`'s, which the Kubernetes
    reading after it only ever turns into `step`; the exit of
    `pulumi preview --expect-no-changes` leaves out a step, and an `up`
    writes more than steps.** The step is the delete of a replaced
    resource's old copy: an apply that created the new one and was cut
    before that delete leaves the old one marked in the state, the next
    preview plans its delete, and the exit, which counts a replacement
    by its `replace` step, does not count it. `stack-plan` answers 7
    there. And an `up` whose preview plans no step still rewrites the
    state the program registers: a resource option on an unchanged
    resource, `protect` among them, and an output of the stack or of a
    component. The engine enforces `protect` from the state, so one that
    never reached it refuses no delete, and a later stack reads the
    outputs; a skipped `up` would leave both unapplied, which is why a
    state-only plan is applied rather than
    skipped. The job reads four outcomes off the command's exit: 0 is
    an `up` that would write nothing; 7 is one that would make a
    resource step, the code the CLI's exit-code table gives
    `--expect-no-changes` refusing a plan
    ([`ExitNoChanges` at 3.281.0](https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/cmd/pulumi/cmd/exit_codes.go),
    a table the CLI calls a stable contract); 12, a code that table
    does not hold, is one that would rewrite state and make no step;
    and any other exit is no answer: a preview that failed, a plugin it
    could not install or a provider it could not reach, or a record of
    the plan the command could not read, which leaves no plan to
    approve. That one fails `plan-physical` by name and sets no verdict,
    so neither apply of `physical` runs on it; the condition of every later
    `up` admits only `success` or `skipped` for `plan-physical`, so
    the chain stops there, and the `alert` job fires.
    **A 0 does not see a secret output, of the stack or of a component,
    whose value alone changed**: the preview shows the same placeholder
    before and after ([pulumi.md](pulumi.md) §3.3). The chain then runs no
    `up` of `physical`, dispatched again or not, and the state keeps the
    old value until the next one, for another change or by hand through
    `ci-stack` ([pulumi.md](pulumi.md) §3.4). Nothing downstream may count
    on the new value before then.
    **`plan-physical`'s `Apply state-only` step can make no resource step,
    and refuses one before it runs.** It holds itself to the verdict with
    a guard of two halves. `Plan` runs `stack-plan --save-state-only-plan
    <file>`, which runs the JSON + event-log preview once with
    `--expect-no-changes --save-plan <file>`: on nothing-to-write it
    removes `<file>` and exits 0; on a resource step (whether refused by
    the exit, an uncounted step, or an operation in `<file>` that changes
    a resource) it removes `<file>`, prints the plan's diff for the
    reviewer, and exits 7; on a state-only rewrite it checks `<file>`
    against the guard and leaves `<file>` on disk in `$RUNNER_TEMP`. A
    state-only plan holds more than `same`: a default provider's
    `create` and `delete`, when its package moves to another version,
    and the operations that only drop an entry from the state, such as
    the `discard` of a resource the program no longer reads
    (`CHANGES_NO_RESOURCE` in `kluster.lib.state_only`). The verdict
    judges a step by the same operations, so what the guard refuses is
    the reviewer's. After `Read Kubernetes against its pin` (so a cluster
    behind its pin still upgrades `verdict` to `step` and skips the
    ungated apply), `Apply state-only` runs `pulumi up --plan <file>`, an
    update plan the CLI checks every step against before it runs it, for a
    resource the program registers and for a delete: a resource the plan
    names may take only the operations the plan planned for it, and a
    resource it does not name only a `same`. A read, a refresh and an
    import are not checked, and ask a provider for a reading and for no
    change (`ConstrainedTo` and its callers in
    `pkg/resource/deploy/step.go` and `step_generator.go` at 3.281.0).
    The `up`'s own preview is checked against the same plan before the
    update starts, and the update against it again, so a step that
    appears after `Plan` is refused before it runs: in the `up`'s
    preview, with nothing written, or in its update, where nothing but
    the state-only rewrites ahead of it has landed. Neither of the CLI's
    other candidates is a guard: `up --expect-no-changes` checks after
    the update is applied, as its help says, and `up --strict` constrains
    an update to its own preview, which may plan a step. The CLI's help
    marks `--plan` as a preview feature, so it may still change. The
    scratch-stack cases below run in `checks` on every bump of the
    pinned CLI, so a release that drops or loosens the flag fails them
    before it merges. A refusal fails `plan-physical`, the chain stops
    there and the `alert` job fires; the next run of the chain reads the
    step in `plan-physical` and routes it to `up-physical`. **What the
    approver reads** is the plan step's log: on a resource step, `Plan`
    prints the diff from the event log of the preview that gave the
    verdict, by the CLI's own `replay-events`. The text is that of a
    native `--diff` preview, with long values whole, and it dials
    nothing. It runs under `--show-replacement-steps`, without which the
    CLI does not print the delete of an old copy; each `Up` of the chain
    runs under it too, and so names what it deletes. **A property missing
    from that text is worse than a slower plan**, so the diff is printed
    only once the log lost no event, names the steps the preview's
    document names, and reads back through the CLI as it was written: the
    CLI drops an event it cannot log and a property it cannot read, both
    without a word. Where one of these fails, or the replay does,
    a second preview prints its `--diff`, and one that fails is no
    answer. Every secret is masked in what is replayed
    (`kluster.scripts.stack_plan.replay`), and
    `tests/test_stack_plan_engine.py` holds the text to the native one
    on the pinned CLI, over a scratch stack. A plan that changes no
    resource prints the command's own section from the same preview, one
    line per field of the state the `up` would rewrite, with the resource
    it belongs to and the field's old and new value, a secret printed as
    the CLI's placeholder, and the run's page carries a notice saying the
    plan changes no resource and rewrites state; with no approval to ask
    for, the log and the notice are that rewrite's record. So **one**
    preview in `plan-physical` gives any of the verdicts and what is
    printed for it, and a state-only change applies in that same job
    without spinning up a second runner or re-joining ZeroTier.
    `tests/test_workflow_shape.py` runs the plan step against a
    stand-in for the command for each outcome, then the Kubernetes
    reading as written against a recorded cluster at its pin and one
    behind it, and reads the jobs and steps each verdict runs through
    their conditions. It runs `plan-physical`'s plan and state-only apply
    steps as written against the pinned CLI over a scratch stack: a
    `protect` set with no other change routes to `Apply state-only`,
    which writes it; a changed input routes to the gated job; and a
    changed input that appears after `Plan` fails `Apply state-only`
    with every file of the backend as it was. Workflow mechanics on
    record: the `up` of each other stack needs a skip-tolerant condition —
    `always()`, `needs.detect.result == 'success'`, its own `detect` output
    set to `'true'`, and the result of `plan-physical`, of `up-physical` and,
    for `up-apps`, of `up-k8s-base` either `success` or `skipped` — because `detect` skips unaffected stacks and a
    verdict skips an `up`, and a skipped job must not cascade-skip the
    chain, while any other result — failed, a timed-out apply or a
    refused state-only `up` included, or cancelled for whatever reason —
    stands for an upstream job that did not finish and stops it.
-   **A stack's `up` stands down only where its plan in this run said that it
    would write nothing, and no apply ahead of it changed what that plan
    read.** An `up` made where the plan was would then have written nothing,
    and moving it to its place in the order changes nothing either, so the
    run is as good as one that made it. A run that succeeds has therefore
    applied every stack that `detect` selected, or found it applied. What
    moves by itself between a plan and its `up`, such as an object somebody
    edits in the cluster, is the drift check's to find.

    What an apply left as it was is said in words, each an output of a job:

    | The word | Who says it | What it says |
    |---|---|---|
    | `verdict=nothing` | a plan job, on the answer of `stack-plan` | an `up` would write nothing |
    | `outputs=kept` | `stack-plan` | an `up` leaves every output of the stack as the state holds it |
    | `reads-cluster=false` | `stack-plan` | the plan asked the cluster nothing that `k8s-base` can move |
    | `handed-down=nothing` | `handed-down`, after an apply of `physical` | no output changed, and nothing the cluster runs on was touched |

    So `up-dns`, `up-k8s-base` and `up-apps` each stand down on the verdict of
    their own plan, and on these:

    -   for `physical`, its own `verdict=nothing`, or `handed-down=nothing`
        where it was applied. A rewrite of its state alone gives neither, so
        everything behind it runs;
    -   for `dns`, which `k8s-base` and `apps` read, a skipped `up-dns`, or
        `outputs=kept`;
    -   for `k8s-base`, a skipped `up-k8s-base`, or `reads-cluster=false` of
        `apps`. `k8s-base` publishes no output, and what it hands `apps` is
        the cluster.

    **For want of a word the `up` runs**: a wrong one is a deploy that did
    not happen in a run that is green, and an `up` too many costs a minute.
    So a plan of these three stacks that has no answer writes no word and
    prints a warning, and its job passes; the `up` then runs, and fails on
    the same thing if it is still there. A plan job that fails elsewhere, at
    its tools or the backend, lets the `up` run too, and turns the run red,
    since no job an alert reads may set `continue-on-error` (below).

    **The words count on a run's first attempt alone** (`github.run_attempt`).
    When failed jobs are run again, GitHub keeps the outputs of those that
    are done, and those plans were made before the first attempt wrote.

    **Whatever is not shown gives no word**: an output that is unknown, one
    of a stack's that is secret, an event log or a record that is cut
    short, a resource of a kind nobody has judged. The log then says why,
    and the command's exit is what it would have been. A chart counts as
    asking the cluster, since the provider renders it against the cluster,
    unless its templates were read at the digest its pin holds; a bump of
    it takes the word away until the new chart is read (`CHARTS` in
    `kluster.scripts.stack_plan.words`). `handed-down` compares the outputs
    with those kept ahead of all that the job writes, since
    `refresh-before-update` (below) writes them too. It reads which steps the `up` made from
    the record `stack-up --record-steps` leaves, which holds the operation
    and the URN of each and no value (`kluster.scripts.handed_down`).

    `tests/test_workflow_shape.py` evaluates the condition of each `up` over
    every value that it or this rule tells apart, through a model of how
    GitHub reads a job's `if:`.
-   **Every `up` waits for the `up` of each stack that it reads.** Which
    stack reads which is the census `conventions.STACK_READS`
    ([pulumi.md](pulumi.md) §3.1), and the test just named takes its rows from
    it, so a read added there is red until the reader's `up` has that stack's
    in its `needs` and asks for its word. All three read `physical`, and
    `k8s-base` and `apps` read the zone identifiers of `dns`. The engine
    writes a stack's outputs at the end of its `up`: an apply beside `up-dns`
    would read the identifiers that it is about to replace, and pass, and no
    later run would look at them again. `up-apps` also waits for `up-k8s-base`, since the
    cluster it applies to is that stack's.

    **A `dns` that fails stops no apply of the cluster, and one that has
    something to write delays them.** Their conditions ask nothing of the
    result of `up-dns`, the stack that reaches the LAN and queues on
    `zt-dns` (§2). Behind one that failed they read the outputs that the
    state still holds, and the run is red, so the next one plans them again.
    Where `up-dns` is skipped, nothing waits. The order also lets a name move
    from `dns` to a stack of the cluster in one run
    ([declarative/dns.md](../declarative/dns.md) §1).
-   **Every `up` of the chain that can make a resource step on
    `physical` is preceded, in its own job, by `refresh-before-update`
    of that stack.** Some providers build an update from a value they
    read from the stack's state and the program does not declare: the
    OCI provider's update of a network load balancer backend set sends
    the set's backends, each entry read from the state's copy, and OCI
    takes the list as the set's membership. That copy goes stale after
    every `up` that changes the set's backends, the one that creates the
    set included, and whenever a node is rebuilt outside the chain, and
    an update sent from it rewrites the membership. So the invariant is:
    **at the start of every `up` that can update such a resource, the
    state holds what the provider holds for it.** Within one `up`
    nothing of the stack's own changes a set's backends ahead of the
    set's update, since a backend takes its set's name as an input and
    the engine plans deletes after the program has registered, so what
    the state holds at the start of the `up` still holds when the set is
    updated. Which
    types carry such a value is the census in
    `kluster.scripts.refresh_before_update`, whose docstring holds the
    rule a type joins it by; only `physical`'s program declares one
    today. The step runs in `up-physical`, between the join and `Up`,
    as `refresh-before-update --stack physical --run-program --yes
    --skip-preview --diff`: a written `pulumi refresh` targeted at every
    resource of the census the state holds, one literal `--target` each,
    with no refresh at all where it holds none. It belongs to the job
    that applies, immediately ahead of the apply: in `plan-physical` the
    approval wait would sit between the refresh and the gated `up`, and
    `plan-physical`'s `Apply state-only` step is held to a plan that
    changes no resource (above), so it updates nothing. `--run-program`
    builds the
    providers from the program at the commit being applied, as the drift run's refresh
    does (below). **What it writes**: each selected resource takes what
    its provider returns, inputs and outputs; a set whose inputs were
    edited outside the program is written as OCI holds it, and the `Up`
    that follows puts the program's values back without that edit having
    been a line of the approved plan, as the device files' `diff` does
    at an apply; a set gone from OCI is dropped from the state, and the
    `Up` creates it; each provider's recorded configuration becomes the
    program's, which the `Up` would write anyway; the stack's exports and
    each component's outputs become what the program at this commit
    registers, a value from a resource the stack does not hold yet as
    Pulumi's unknown sentinel ([pulumi.md](pulumi.md) §1.4); the `Up`
    rewrites them when it finishes, and an `Up` that fails leaves them
    until an apply succeeds, every `StackReference` preview of
    `physical` reading its outputs as unknown meanwhile. No other custom
    resource is read, and none has its inputs or outputs written.
    **A failure** — on OCI, on a credential, on the
    lock — fails the step, so `Up` does not run, every later job stands
    down on `up-physical`'s result, and the `alert` job fires; steps
    the refresh finished before it failed stay written, each a true
    reading. The command releases the lock its `pulumi` left, as
    `stack-up` does. A refresh killed at its step's bound records no
    pending operation and leaves only the stack's lock, so its recovery
    is §3.3 without step 3. The step is a workaround
    layer: it stands in for the engine's own refresh before an update,
    which the Terraform bridge does not request, and its module states
    its boundary, its removal conditions and its tripwire.
    `tests/test_workflow_shape.py` holds every `up` of `physical` held
    to no `--plan` to a written `refresh-before-update` of that stack
    earlier in its job, and `tests/test_refresh_before_update_engine.py`
    holds, against the pinned CLI, that the `up` after the command hands
    the provider's update what the refresh read.
-   **The chain moves Kubernetes to its pin, on `up-physical`'s
    approval.** `physical` renders `versions:kubernetes` into every
    node's configuration, so `up-physical` is where a move of the pin
    reaches the nodes, and `upgrade-k8s` runs there, ahead of the apply
    (declarative/physical.md §2). The `kubernetes-upgrade` console
    script (`kluster.scripts.kubernetes_upgrade`) reads the release each
    control-plane component and each kubelet runs against the pin, and
    each consumer acts on the row of operations.md §2.9's table it finds:
    -   **`plan-physical`** runs it after the preview, as *Read
        Kubernetes against its pin*, handed the preview's verdict. The
        job's `verdict` is that step's: the preview's, except `step` for
        a cluster behind its pin, or for a pin that moved while the API
        server did not answer, whatever the preview found. A cluster
        ahead of its pin fails the step and the job with no verdict.
        The step writes nothing: the issue's account of what the
        bootstrap manifests' re-apply changes is a `kubectl diff
        --server-side`, a dry run on the server, and no `upgrade-k8s`
        runs, because its `--dry-run` at Talos v1.13.9 applies each
        control plane's configuration again (operations.md §2.9 says
        where).
    -   **`kubernetes-issue`** follows `plan-physical` where the reading
        raises the issue, and writes it through the producer, keyed
        `kubernetes`, with the step's summary as its details.
    -   **`up-physical`** runs it first after the join, as *Upgrade
        Kubernetes to its pin*, ahead of `refresh-before-update`. Behind,
        with every node `Ready`, and every node's configuration read and
        holding nothing staged, it runs `upgrade-k8s --to <pin>`, so the apply
        after it writes no image. Ahead, or silent with the pin moved,
        it fails the job before the apply; otherwise it does nothing.
    -   **`kubernetes-report`** follows `up-physical`, whatever its
        result, wherever the step wrote a report, and comments it on
        the same issue through the producer.
    -   **`drift-physical`** runs it after its
        preview, whatever the preview found, and fails at every finding
        but the pin.

    **Credentials.** The step reads the kubeconfig and the talosconfig
    out of `physical`'s state with the passphrase `physical-plan` and
    `physical` already hold, writes each `0600` under the runner's
    temporary directory and removes them when it ends; nothing is added
    to either Environment. From `physical-plan`, which is ungated, the
    talosconfig's `os:admin` role reaches every node's API, a reach that
    Environment's passphrase already gives through `physical`'s state,
    the cluster's roots among it. The logs are public, so every line the
    script prints and every text it writes for the issue has each
    address replaced, a node's by its name and any other by `<address>`.
    **Bounds**, by the step-bound rule below: fifteen minutes for the
    plan's step and `drift-physical`'s, and an hour for `up-physical`'s,
    derived from what `upgrade-k8s` waits on: each control-plane
    component on each control plane, waiting on its pod, then each
    node's kubelet, and a manifest wait of five minutes. The script
    stops `upgrade-k8s` inside the step's bound, so a hung upgrade is
    reported by where it stopped, and `tests/test_workflow_shape.py`
    holds the step's bound above the script's.
    `tests/test_kubernetes_upgrade.py` holds the table, the refusals, the
    summary and the address filter over recorded `kubectl` and
    `talosctl` output, and `tests/test_workflow_shape.py` runs the plan's
    preview and its reading as written.
-   **`up-k8s-base` and `up-apps` apply at a bounded parallelism.**
    Each one's `Up` step passes `--parallel` from
    `CLUSTER_APPLY_PARALLEL`, a variable of the workflow's own `env`,
    which is the one place the bound is held; `up-physical` and `up-dns`
    keep the CLI's default, four times the runner's CPUs. The bound is
    the control planes': the objects of these two stacks start pods
    there, and the number of workloads starting together sets what a
    from-scratch apply writes beside etcd on each boot volume. Why the variable holds the
    value it does, and what the flag bounds in the pinned CLI, are
    [cluster/nodes.md](../cluster/nodes.md) §1.2. A test in `checks`
    runs each `Up` step against stand-ins for `mise` and `uv`, with the
    variable set to a value the workflow does not hold, and holds the
    `pulumi up` each step asks `stack-up` for, for each of the two
    stacks, to that value.
-   **PR previews run in parallel** (previews don't mutate state). When
    an upstream layer has a diff, downstream previews are computed
    against the *current* StackReference outputs and may be off — accepted
    and annotated on the PR; the order of the `up` jobs on `main` (above)
    is what guarantees correctness at apply time. Each prints a left-over
    old copy's delete too, with `--show-replacement-steps`: these stacks
    have no reviewer, and their `up` makes it. `preview` lets every
    entry finish, and so do the proofs, which are jobs of their own (below).
-   **Each stack's proof is a job of its own, and the unattended merge asks
    for the success of each by name.** `prove (<stack>)` in
    `noop-automerge.yml` is one job for each stack `preview` can preview,
    and not an entry of a matrix, whose one result stands for jobs that can
    disagree (the gate's bullet above). Nobody reads this merge, and behind
    such a result a stack that is red could merge once another was run
    again alone. The merge job needs every one of them, and its condition
    compares each one's result with `success`, so a proof that failed, was
    cancelled or skipped, or found no runner stops the merge, and a re-run
    of one leaves the others as they ended. `tests/test_noop_automerge.py`
    holds the proofs, and the stacks `preview.yml` previews, to every stack
    CI runs but `physical`, today `dns`, `k8s-base` and `apps`, and the
    merge to the result of every job of the workflow. So a stack added to
    the census with no preview or no proof, or a proof the merge does not
    ask for, is a red `checks`.
    **A preview is empty where its plan holds no operation that would
    change a resource.** Each proof runs `stack-plan --save-plan <file>`,
    whose judgment is the one `plan-physical`'s `Apply state-only` step
    guards itself with (above): red over a left-over old copy, which the
    exit of
    `pulumi preview --expect-no-changes` passes and the stack's next `up`
    deletes, and green over a plan that only rewrites state. Such a copy
    stands in the state and not in the pull request, so the stack's proof
    stays red, and every candidate waits, until an `up` has deleted it. The
    proof runs the script by path under the runner's own
    `python3 -I -S`, as `classify` runs its own, and not through `uv run`: the
    candidate's `uv.lock` picks the packages of the project's environment,
    and a package can run code in any Python started there, which here
    would be the process that judges the merge. That does not hold a poisoned
    release: its code runs earlier in the same job, from the install of the
    environment on, where it can write the checkout the judgment runs from
    and holds the job's token ([threat-model.md](../threat-model.md) §3.2).
-   **Path-filter skipping is a setup-cost optimization, not a
    correctness mechanism**, and **selection is all-or-nothing**: a
    change that reaches no stack skips the matrix entirely (saving
    checkout and dependencies), and every other change runs all three
    layers and lets the internal previews no-op. There is no
    single-layer case to select — the three filters are one YAML anchor
    and its two aliases, so `changes` answers with all three names or
    with none, never a subset. That is deliberate: shared code
    (`conventions/`, `putils/`, `sdks/crds`) is most of what a
    change touches, and a per-layer list would have to be right about
    which layer reads it.
-   **The list is a deny-list, and only reads as one under
    `predicate-quantifier: every`.** A file is code unless it is under
    `docs/`, is a markdown file, is under `.vscode/`, is `.gitignore`
    or is under `checkpoints/` — so a path nobody thought of defaults to
    running the job rather than to being missed. `checkpoints/` holds the
    committed state of the operator stacks whose state is in this
    repository ([pulumi.md](pulumi.md) §3.3), which no stack CI previews
    reads and no CI job runs. The action's default quantifier
    asks whether *any* pattern matches, and each negation matches every
    file the other negations are there to exclude, so an all-negation
    list under the default selects every file there has ever been.
-   **The unattended merge waits for the required checks rather than
    racing them.** `main` requires `checks` and `changes` on an
    up-to-date branch (§5), and the merge API refuses while either is
    outstanding — and nothing orders the proofs after `checks`, which are
    two workflows started by the same event, so the merge has no reason
    to find them finished. The merge job therefore waits until every
    context the protection names is reported, since `checks` is not
    until its parts end, then blocks on `gh pr checks --required
    --watch` before it merges, and a required check that goes red takes
    that job down with it. A context that is never reported is waited for
    until the job's own bound ends it, `cancelled`, with nothing merged.
    It also stands
    down on a draft, which `pull_request` fires for and `gh pr merge`
    refuses — a red job where the point was a merge. **The merge is of
    the head the run was started for**: `classify` refuses a pull
    request whose head has moved since the event, and the merge passes
    that head as `--match-head-commit`. A re-run of a run's failed jobs
    reuses the finished jobs' verdicts and the original event, so
    without the pin it would merge whatever head the branch carries by
    then, which nothing classified or proved.
-   **The installer that fetches every other tool is pinned too.**
    Every job that runs a `mise` command installs mise through
    `jdx/mise-action`'s `version` input rather than the action's
    floating default. mise is what resolves `mise.toml`'s templates, so
    the state backend's URL and the config passphrase reach `pulumi`
    through it, and a version that moves on its own moves that
    resolution with no pull request to read or to bisect. The pin lives
    where the action is called — in `stack-tools` for every stack job,
    and in `checks.yml` and `sdk-regenerate.yml` for theirs — rather
    than in `mise.toml`, because `[tools]` declares what mise installs,
    not what mise is: the action fetches the binary before any
    configuration is read. Renovate's `github-actions` manager reads
    the steps of a composite action as it reads a workflow's, knows this
    action's `version` input by name and bumps it where it sits, in one
    group with the action itself, `mise release`, whose pull request opens
    on the first of the month ([operations.md](../operations.md) §1). mise
    numbers releases by date, so under this repository's
    `patch: enabled: false` a move from `2026.9.1` to `2026.9.2` reads as a
    patch and is suppressed, a new month reads as a minor, and a new year
    reads as a major and waits on the dependency dashboard.
-   **The action installs no mise that mise's own release workflow did
    not sign.** It checks the download against the statement signed at
    the version's tag, and reads the trust root for that signature from
    `tuf-repo-cdn.sigstore.dev` in every job. While that host does not
    answer, the step fails within half a minute with
    `sigstore refused the bundle`, and with it every job that installs
    mise, a deploy's among them. A deploy that cannot wait goes by a pull
    request that gives each call the `sha256` input, which the action then
    checks in place of the statement: the sum of the `mise` executable, the
    line `mise-v<version>-linux-x64` of the release's `SHASUMS256.txt`. It
    is taken out once the host is back.
-   **Every action from outside this repository is pinned by commit.**
    Every `uses:` that does not name a path in this repository, in a
    workflow or in a composite action under `.github/actions/`, is
    written `<owner>/<repo>[/<path>]@<commit> # v<X.Y.Z>`: the full
    forty-character commit, then the release it resolves to as a
    trailing comment. A tag is a pointer its publisher can move, and a
    step owns the runner for every step after it in its job, so pinning
    only the step that is handed a key is the wrong shape: a job's
    secrets are exactly as safe as its least pinned step. What a
    composite action installs is held the same way. ZeroTier comes from
    ZeroTier's Debian package repository at a release the action names:
    `kluster.scripts.zt_reading`'s `install` subcommand exports only the
    signing key whose primary fingerprint matches the one written beside
    the release, verifies `InRelease` with GPG against that key alone,
    checks `Packages` and the `.deb` by SHA-256, and extracts the
    package with `dpkg-deb -x` before reloading systemd units, so
    neither the release nor the key moves by a change on ZeroTier's host
    alone. Renovate is what moves them: its
    `helpers:pinGitHubActionDigestsToSemver` preset rewrites commit and
    comment together, reading only a full `vX.Y.Z` tag as a release so
    that the comment never names a major tag that moves, and a custom
    manager reads the ZeroTier release off the repository's package
    index. **A new action release waits seven days**
    (`minimumReleaseAge`) before renovate proposes it, because a
    poisoned release, a publisher's account or pipeline taken over, is
    usually found and yanked within days. The age renovate reads is the
    tag's date, which whoever pushes the tag writes, so the wait holds
    back the ordinary case and not a release made to look old. The pull
    request that does open waits for a person, since a workflow file and
    a composite action are both off noop-automerge's allow-list. A test
    in `checks` holds every such `uses:` to that shape and the ZeroTier
    install to a pinned release and a pinned key fingerprint.
-   **The runner image is pinned the same way.** Every job that runs
    steps names its runner by release — `ubuntu-26.04`, and
    `ubuntu-26.04-arm` for the arm leg of the image builds (§4) — and
    never by a `-latest` label. The image is the largest thing CI runs
    on without installing it: every tool a step does not install
    itself, and the preinstalled Java that the prose step in
    `checks.yml` has to step around. GitHub moves a `-latest` label to a
    new release on its own schedule, so a floating label is the breaking
    upgrade `mise.toml` pins every tool against: one that lands without
    a pull request, a preview, or a way to bisect it. Renovate's
    `github-actions` manager reads a label written in a `runs-on:` as a
    dependency of the `github-runners` data source and moves it to the
    next release. It skips a label a matrix feeds to `runs-on:`, as
    `images.yml`'s `runner:` values are, because an expression is not a
    label, so a custom manager in `renovate.json5` reads the `runner:`
    key, and a package rule matching the data source puts both halves in
    one group, so every job and both architectures move in one pull
    request. Docker versioning, which that data source uses, reads
    a move from one Ubuntu release to the next as a major, so the bump waits on the dependency
    dashboard: it replaces the machine every job runs on. A job that
    calls a reusable workflow names no runner; the called workflow's
    jobs do, and are held instead. A test in `checks` holds every job
    that runs steps to a label that names a release, resolving a
    matrix-fed label through the matrix, and holds every matrix-fed
    label to the custom manager's pattern.
-   **Only jobs running in `physical` or `physical-plan` deny the
    Actions cache.** Each physical job (`plan-physical` and
    `up-physical` in `deploy.yml`, and `drift-physical` in `drift.yml`)
    declares `cache-mode: none` on the job and passes `cache: false` to
    `stack-tools`, so its tools, environment and plugins are installed
    from their locks on every run (threat-model.md §2.5). Every other
    workflow and job omits `cache-mode: none` and allows the Actions
    cache: `checks.yml` caches mise's tools through `jdx/mise-action`
    and `~/.cache/uv` for the dev environment, and `stack-tools` caches
    its finished install (the image bullet above). A test in `checks`
    holds every job in `physical` or `physical-plan` (across matrix rows
    too) to `cache-mode: none` and `cache: false`, and every other
    workflow and job to allowing the cache.
-   **Every job that runs steps has a time bound, an order of magnitude
    above its normal duration.** GitHub's default is six hours, and a
    job holds its runner for as long as it runs — and a job that joins
    ZeroTier holds its job-level `zt-<stack>` group (§2) too, so one
    hung `dns` drift check would block every deploy job and join proof
    of that stack behind it. `timeout-minutes` is what bounds
    how long a hung job holds that group. The bound follows the rule
    [testing.md](testing.md) §1 sets for a test case: a hang guard an
    order of magnitude above the job's normal duration, not a budget a
    healthy run approaches. It is read off the job's recent green runs, or, for
    a job that has not run green yet, derived from what it does. A job
    of a few seconds gets a floor of minutes instead, since at that
    scale a runner's own start-up varies by more than the job takes.
    In a job an alert reads, the sum of its steps' bounds (the next
    bullet) is the floor instead, and it sits higher. A test in
    `checks` holds every job that runs steps to a bound, and first
    asserts that it found jobs to hold.
-   **In a job an alert reads, every step has a bound of its own, and
    the job's bound holds them all.** A job that exceeds its own
    `timeout-minutes` ends **`cancelled`, not `failed`** — the state a
    job superseded in its group ends in, which must stay silent (the
    alert-producer bullet below says which are) — while a step that
    exceeds its own ends `failed`, names itself in the annotation (`The
    action '<step>' has timed out after N minutes.`), and fails its job,
    and `failure` is a result the alert conditions read. So every step
    of such a job carries a `timeout-minutes` set by the rule above — an
    order of magnitude above the step's healthy duration, read off green runs, a floor of minutes for a step of
    seconds — and the job's own bound is at least the sum of its steps'
    bounds, a `uses:` step counted twice because an action's `post`
    phase runs under the same bound, plus five minutes for the runner's
    own phases. A hang in any step is then a failed job and an alert.
    Where a step wraps a bound of its own — the `timeout` around
    `pytest` — that sets the step's bound instead of the
    order-of-magnitude rule: it sits above the longest healthy run that
    one allows, so a hang it can catch is reported by it and by name.
    A composite action's inner steps run under the bound of the step that
    uses it, and carry none of their own. One that exceeds it fails that
    step and the job, and its annotation reads
    `The action has timed out.`, naming neither the
    inner step nor the minutes. So the step that uses a composite is
    bounded for the whole action, covering every inner step: the twenty
    minutes of a `stack-tools` step cover the restore of its install, or
    mise, `uv sync`, the byte code and the plugin install. A `wait` step
    takes no `timeout-minutes`, and ends when the background steps it names
    have, each inside its own bound (§2). The jobs an
    alert reads are a definition, not a list: in a workflow that runs
    on `main` (the alert-producer bullet below), every job that runs
    steps other than the one that alerts — the job that `needs` every
    other job, `alert`. A job there that calls a reusable workflow of this
    repository runs no steps of its own; its result is that of the jobs
    it calls, so those are jobs an alert reads, and a call they make is
    read through the same way. A call to another repository's workflow
    cannot be read here, and the test refuses one. The alerting job is
    not followed, nor is any other job that calls the producer: each is
    an alert, not a job one reads, so `alert.yml`'s own job keeps its
    job bound alone, as do the pull-request-only workflows. **Residual, accepted:** a hang outside every step — in
    the runner's own `Set up job` or `Complete job` — is stopped by the
    job's bound, ends `cancelled`, and raises no alert. At those two
    points no step has started, or every step has finished, so no apply is left half done, and the job's bound still
    frees its runner and its `zt-<stack>` group. A test in `checks`
    holds every step of every job an alert reads to a bound, and every
    such job to the sum, and first asserts that it found `deploy.yml`'s
    `up-physical` and its `Up` step.
-   **The `Up` step's bound is the widest, because the costs are not
    symmetric.** Killing `pulumi up` mid-run leaves the operations it
    had started pending in the state, and can leave the stack's lock
    behind; undoing that is a hand procedure (§3.3). A long bound costs
    only the time a genuinely hung apply holds its runner and its group.
    So the `Up` step of every `up` job in `deploy.yml` is bounded far
    above a slow but healthy apply, one that waits on workloads to
    become ready or creates a node, and its job's bound sits above that
    and the rest of its steps. **`up-dns` has a narrower one**, since the
    applies of the cluster wait for it and none of its resources waits for a
    workload or a node. A healthy one takes well under a minute. What can
    hold one up is a filter list that a resolver downloads, for which the
    provider waits up to `DOWNLOAD_TIMEOUT` (`kluster.providers.adguard.api`):
    the bound has room for that at both resolvers, one after the other, and
    for an `up` that writes every record beside it. A plan or a preview
    writes nothing, and cancelling one leaves nothing to repair, so those take
    the ordinary rule; `stack-plan` ends one that hangs by itself, inside its
    step's bound, and the `up` behind it then runs.
-   **A bridged-SDK bump is finished on its branch by a workflow, and
    nobody clicks.** The SDKs under `sdks/` are generated from the
    `packages:` block of `Pulumi.yaml`, and a test in `checks` holds
    each committed SDK to the block, so a renovate bump of a bridge or
    provider version is a red `checks` until `pulumi install` has
    regenerated the tree. `sdk-regenerate.yml` does that on renovate's
    branch: it regenerates `sdks/`, re-locks `uv.lock`, runs the
    gate's static checks (format, lint, types, layering) on the regenerated
    tree, and pushes the result onto the branch — a tree that fails one is
    never pushed, and the run is red on the head renovate pushed. **It does
    not run the suite.** The suite runs container images, several as files
    copied out onto the runner, and an image waits for no release age, while
    this job holds the dispatch App's token (threat-model.md §2.5, §3.2).
    The suite runs in the pushed head's own `checks`, whose parts read no
    secret, and `main` requires that context, so a regeneration that fails
    a test is a commit on renovate's branch that cannot merge. The Kubernetes
    provider's CRD extension, `sdks/crds`, is regenerated the same way
    on renovate's Kubernetes provider bump, which moves the block's
    `crds` entry together with `pyproject.toml`'s exact pin
    ([pulumi.md](pulumi.md) §4); `pyproject.toml` is off
    noop-automerge's allow-list, so that bump, once regenerated, waits
    for a reader, and what follows of the unattended route is the
    bridged SDKs'. **The push is the
    dispatch App's act, not `GITHUB_TOKEN`'s.** A `pull_request` run
    that a `GITHUB_TOKEN` push causes is created in an approval-required
    state and starts only when someone with write access selects
    **Approve workflows to run** in the merge box; a push made with a
    GitHub App's installation token is a different actor, and the runs
    it causes start on their own. So the job mints an installation token
    of the dispatch App per run (`actions/create-github-app-token`, from
    the `DISPATCH_APP_PRIVATE_KEY` repository secret and the App's
    client id in the `DISPATCH_APP_CLIENT_ID` repository variable, which
    the `github` stack declares from `conventions/forge.py`
    (github.md §3), scoped to this repository alone — credentials.md
    §3) and hands it to
    the checkout, so the persisted credential and therefore the push are
    the App's; the workflow's own token keeps `contents: read`, which
    makes a push under it a refusal rather than a head that waits. The
    commit's author stays the Actions identity, because who pushed is
    the credential's business and the author is what `gitIgnoredAuthors`
    reads (below). A `push` made with `GITHUB_TOKEN` still starts
    nothing, which is the property the unattended merge relies on to
    start no deploy. From the push on, nobody is needed: `checks`,
    `changes` and `classify` start on the regenerated head, and
    `classify` admits `Pulumi.yaml` onto its allow-list (below) when the
    author is `renovate[bot]`
    and the document with `packages` removed is equal at base and head —
    compared **parsed**, not by hunk, so a comment and a reordering of
    keys do not count while an edit to any other key does. A person's edit to the recipe is a new provider, a design
    change, and keeps the human route. `classify` reads both revisions
    through the API rather than from its checkout. The admission rests on
    `checks` rather than on a second judgment of its own: `checks`
    already holds each `sdks/<name>` to the block and `uv.lock` to the
    tree, so "regenerated cleanly" is a required check. The bump then
    takes the same route as any other candidate — `checks`, `changes`,
    `classify`, the proofs, `merge` — because what it actually changes is
    on the allow-list: `uv.lock` in its own right, and `sdks/` beside
    the admitted `Pulumi.yaml` and on no other pull request, since the
    regeneration is the one way anything writes there. What
    the proofs can say about such a bump is nothing in any case: the bridged
    SDKs render only in `physical`, which has no pull-request preview,
    so no proof can see a bump's diff, and it surfaces where every
    provider-SDK bump does —
    as a diff in `plan-physical` on `main` (the residual accepted under
    H3 below).
    **A rebase heals itself.** Renovate rebases a bridge or
    bridged-provider bump on every advance of `main`
    (`rebaseWhen: behind-base-branch` in `renovate.json5`), because
    `main`'s protection requires an up-to-date branch and the unattended
    merge brings none up to date. `gitIgnoredAuthors` naming the
    workflow's address keeps the branch renovate's own, so on each
    advance renovate rebases the branch from its own commit and the
    regeneration is dropped; the workflow regenerates on the new head,
    pushes as the App again, and that head's runs start as the first
    one's did. The alternative — a branch renovate would not touch once
    the workflow committed to it — is a bump that goes stale instead,
    and stays stale on a newer release too, which is why the loop is the
    accepted side. The Kubernetes provider's bump waits for a reader, so
    an advance of `main` leaves it as it is: renovate rebases it on a
    conflict, on a newer release or when it is asked to, and the workflow
    regenerates on each of those heads. Once a person has committed to
    the branch, as a bump that moves the `helm` pin by hand needs, only
    asking moves it, and that drops the commit (operations.md §1).
    **What the App's key buys and what it costs.** The regeneration
    takes no App of its own: the
    dispatch App's permission set is `contents: write` and nothing else,
    and it is installed on this repository alone. The trigger App keeps
    `actions: write` alone, so the
    partition stands: one App starts runs and never pushes code, the
    other pushes code and never starts a run by itself. The residual is
    the key's placement: the dispatch App's key is a repository secret
    readable by any same-repository job, and its token pushes to the
    unprotected branches and to no workflow file (no `workflows`
    permission). `main` requires
    `checks` and `changes` on an up-to-date branch and restricts nobody
    (github.md §3), so the token's contents:write also
    merges any pull request whose required checks are green and that
    changes no workflow file (threat-model.md §3.2). A merge route of the
    regeneration workflow's own is not part of it and never was: it
    would be a second copy of the proofs, which it cannot improve on.
-   **An advance of `main` runs CI again only on the renovate pull
    requests that merge with nobody there.** Each rebase is a push, and
    a push starts every workflow the pull request has, on runners the
    next merge's head waits for. So `renovate.json5` sets
    `rebaseWhen: conflicted`, and `behind-base-branch` on the updates
    whose pull request can hold to noop-automerge's allow-list: lock
    file maintenance over `uv.lock`, the bridge and bridged-provider
    groups, and a security fix, which moves `uv.lock` alone where the
    requirement already admits the fixed release. A candidate left
    behind `main` would wait with nobody told, so the setting errs
    toward rebasing: every security fix is kept up to date, one that
    edits another file among them, and so is a candidate whose preview
    is not empty. A test in `checks` holds each update that moves the
    `packages:` block alone to it. Every other renovate pull request is
    brought up to date by what lands it (operations.md §1).
-   **Plan-pinning (`preview --save-plan` / `up --plan`) is deliberately
    not adopted** initially: it would guarantee merge applies exactly the
    reviewed plan, but adds plan-artifact plumbing and hard-fails on any
    benign drift between review and merge. Revisit if
    reviewed-vs-applied divergence ever actually bites. It would not
    close the gap the plan job's verdict closes (above): pinning binds
    what an `up` applies, and that gap is in whether the `up` runs.
-   Ported from kluster-code: rebase-merge (not squash — committer
    identity) and the zero-diff **noop-automerge**. A failed deploy
    alerts as every workflow's failure on `main` does, through the
    `alert` job (the next bullet): each apply of the chain is a job of
    its own, and `alert` needs every one of them, so one job fires when
    any of them failed or found no runner.
-   **Every workflow that runs on `main` ends in the alert job, and
    the job is one reusable workflow, `alert.yml`.** The rule is a
    definition rather than a list: a workflow with any trigger other
    than `pull_request` and `workflow_call` — today `push` and
    `workflow_dispatch`, `schedule` being ruled out below; a called
    workflow runs as a job of its caller, whose `alert` sees its
    failure — ends in a job named `alert` that
    `needs:` every other job of the workflow, is conditioned
    `always() && github.event_name != 'pull_request' &&
    (contains(needs.*.result, 'failure') || contains(needs.*.result,
    'abandoned'))`, and `uses:` the producer.
    The pull-request guard is load-bearing: a fork's run holds no
    secret to mint with, and a pull request's failure is already on the
    pull request. Today that is `checks.yml` on its `push` runs,
    `images.yml` on its `push` and dispatched runs, `drift.yml`, and
    `deploy.yml`; a test in `checks` holds every workflow the
    definition reaches to it, with none excused, so a workflow added
    later that runs on `main` is red until it alerts.
    **A job that no runner took ends with the result `abandoned`.** Such
    a job ran no step, so without an alert a merge whose `plan-physical`
    found no runner stays unapplied, and a stack's weekly drift check
    stays undone, with nobody told. GitHub's documentation does not list
    the result, nor what else it is given to. A job whose runner was
    lost partway may read it too, since the runner's source has the word
    for a job whose runner lost its claim on it (`JobDispatcher.cs` at
    runner v2.338.2), and then the same alert covers it (§3.4). What the
    condition rests on is what public runs print of it: run 37364645157
    of `theforeman/foremanctl` for a lone job, and run 51190111598 of
    `markuplint/markuplint` for an entry of a matrix, whose one result
    where its entries disagree is not documented either (above). What a
    job that calls a workflow reads, `kubernetes-issue` and
    `kubernetes-report` here, is not known: if it is another word, the
    `kubernetes` issue is missing its entry, with no alert, until the
    chain's next run. If GitHub renames `abandoned`, such a job raises
    no alert and nothing here fails. The new word would show in `checks`
    on a pull request, which passes on `success` alone and prints each
    result it read.
    **No alert condition reads `cancelled`.** A job on `main` with that
    result is one of three things, none of which alerts: superseded in
    its group, whether it ran or still waited for a runner — a pending
    `deploy`, `drift` or `images` run, or a `checks` run on `main`, that
    a newer run replaces — cancelled by an actor, who already knows, or
    stopped by its job's own bound outside every step (the residual the
    step-bound bullet above accepts). A hang inside a step is a failure
    instead, and alerts. **Residual: the alert job needs a runner too.**
    When no runner takes it either, no issue is written, and only the
    run's own page shows what happened: that a merge is not applied,
    that `main` is red, that an image is not published, or that the
    week's drift check did not run. The next merge applies `main` whole,
    and the next drift run is a week away.
    **No job an alert reads sets `continue-on-error`.** On a step, the
    runner applies it after a timeout has set the step's result, so it
    would turn a hung step back into a pass. A composite action passes on the same terms when
    an inner step sets it, so the step-bound test refuses one on such a
    job, on any of its steps, and on any step of a local composite
    action one of them uses, nested ones included. **The run that
    failed writes its own alert issue.** The producer mints an
    installation token of the alerts App for the ops repository alone —
    `issues: write`, the whole of what the App carries — from the
    `ALERTS_APP_PRIVATE_KEY` repository secret each caller hands it and
    the client id in the `ALERTS_APP_CLIENT_ID` repository variable,
    and writes the alert's issue there (operations.md §4) through
    `kluster.scripts.alert`, run by path from a sparse checkout of
    `src/kluster` under the runner's own `python3` and `gh`: it opens
    the issue for the alert's `key`, from the fields
    `conventions/alert.py` spells, or comments on the one already open.
    The alert's source is the caller's workflow file, read off
    `GITHUB_WORKFLOW_REF`, which inside a called workflow names the
    caller. A missing key fails the mint by name, and a failed call
    fails the step, so the alert job goes red rather than passing with
    a warning. Every alert these callers raise is `routine`, keyed by
    its workflow, and its playbook is the section that holds the entry
    named for its key (operations.md §5): §3.1 for `checks` and
    `images`, §3.2 for `drift`, §3.4 for `deploy`. `deploy.yml`'s
    `kubernetes-issue` and `kubernetes-report` call the producer too,
    each keyed `kubernetes`: the issue a cluster behind its pin waits on,
    whose playbook is operations.md §2.9.
-   **§3.1 `kluster/checks` and `kluster/images`: a red run is fixed
    forward.** Read the run. A `checks` failure on `main` is a merged
    change the gate now refuses, or a step that failed on something
    outside the repository (a tool download, the registry); re-run it for
    the second, and open a pull request that fixes the tree for the first.
    A job that no runner took, shown as `cancelled` with no step run, says
    nothing of the change, and its run is re-run whole.
    An `images` failure leaves a build's tag missing or half stitched, and
    the version's tag on an earlier build, until the next run on `main`:
    every one asks the registry about every image, publishes whichever
    build is missing and points the version's tag (§4), but a push triggers
    it only when it touches `docker/**` or the machinery. So once the cause
    is gone, re-run the failed jobs of the newest run on `main`, or dispatch
    the workflow from `main`. An older run builds the commit it was started
    for, so where `main` has changed an image's recipe since, a re-run of it
    leaves that image's version tag alone (§4), and the build of `main`'s
    recipe is as missing as it was. It also takes the group's one waiting
    place, and cancels a newer push's run that has not started. That raises
    no alert and leaves the newer recipe with no build, so dispatch the
    workflow from `main` after it.
-   **Version control is `jj`, and nothing here notices**: the forge
    sees git objects, so every workflow, check and merge behaves as it
    would under git. A merge the forge makes, by `noop-automerge` or in its
    UI, rebases the branch and writes its commits anew, without the
    `change-id` header `jj` gave them, and that loss is accepted.
    `dispatch merge` moves `main` onto the commits it pushed, whose headers
    stay ([dispatch.md](dispatch.md) §1.2).
-   **Weekly drift check (2026-08-24)**: a `workflow_dispatch`
    workflow in this repo, `drift.yml`, runs
    `stack-plan --refresh --save-plan <file>`
    on all four stacks — `physical` in its own job, `drift-physical`, in
    the ungated `physical-plan` environment with `cache-mode: none` and
    `stack-tools` `cache: false`, and `dns`, `k8s-base` and `apps` in
    the `drift` matrix with the Actions cache enabled (the accepted
    posture above, zero clicks; `alert` needs both `drift-physical` and
    `drift`). **Its
    schedule is in the ops repo**, because this repo carries no
    `schedule:` trigger: GitHub disables a public repository's
    scheduled workflow after 60 days without activity (the
    scheduled-work bullet below). There `drift-trigger.yml`, Mondays
    at 06:17 UTC and by hand, mints an installation token of the
    **trigger App**, `kluster-trigger` — a second single-purpose GitHub
    App, installed on this repo alone and carrying **Actions: write
    only**, so it can start runs and never push code — and dispatches
    `drift.yml` on `main` with it. The App's client id reaches that workflow as the
    ops repo's `TRIGGER_APP_CLIENT_ID` variable, which the `github`
    stack writes from `conventions.forge.TRIGGER_APP`, and its key as
    the ops repo's `TRIGGER_APP_PRIVATE_KEY` secret, which
    `credentials derived sync --only github-trigger-key` pushes from
    the escrow (credentials.md §3). Two Apps rather than one because
    GitHub scopes permissions per App (register rows in
    credentials.md). The trigger does not wait for the run it starts
    or read its verdict, which is the drift run's own alert job's to
    report: the trigger's alert says only whether a run was
    dispatched, a `heartbeat`, delivered nowhere, when it was and otherwise a
    `routine` alert keyed `kluster-ops/drift-trigger` whose
    playbook is §3.2, posted by its alert job. A run started by hand here, as
    physical/gateway-cutover.md §8.3 starts one, is the same run with
    a person in place of the trigger. A diff fails the run, and a
    failed run ends in the alert job (the alert-producer bullet
    above): a `routine` alert keyed `kluster/drift`, whose
    playbook is §3.2. Keyed by the workflow, a drift that persists is
    one open issue collecting a comment a week rather than an issue a
    week.
    `--refresh` is load-bearing for the second source: a plain
    preview diffs code against *cached* state and never queries
    providers, so a console hand-edit leaves code == state and
    reports zero diff — only the device files would surface without it
    (`DeviceFile`, `DeviceDirectory` and `DeviceArtifact` all read the
    device in `diff`, architecture.md §5.2). A preview's refresh
    writes nothing: the refreshed state is compared and discarded, so
    the same diff fails every weekly run until it is reconciled
    (§3.2). This closes the "hand edits never surface" gap that
    deleting the post-merge preview left open.
    **The comparison is red over any step that would change a resource, and
    passes every other plan**: `stack-plan` previews with `--expect-no-changes` and
    then reads the plan that preview saved, by the operations that guard
    `plan-physical`'s state-only apply (above), so a replaced resource's
    left-over old copy is red as well, which the exit alone passes. What a
    clean stack
    plans under a refresh is green: an output the provider alone moved, a
    default provider's new version, an entry only dropped from the state,
    and a rewrite of state alone, which is what merged code has yet to
    write and no change behind Pulumi's back. On `physical` the
    preview also takes `--run-program`, and on that stack alone: a
    refresh builds each provider from its inputs in state before the
    program runs, and the libvirt provider reads by path two working
    files that only the program writes, which a fresh runner lacks
    (physical/homelab-host.md §6). Every other stack's providers are
    built from values their inputs in state carry whole.
-   **§3.2 `kluster/drift`: the drift run failed.** The job or matrix entry
    that failed names the stack. Its log ends in `--expect-no-changes`
    refusing the changes the refreshed preview found, a diff; in a line for
    each old copy, `delete-replaced <URN> (a left-over old copy)`; or in an
    error before the comparison (the ZeroTier
    join, the state backend, a provider credential; the credential
    partition below says how a blank secret shows), which is re-run once
    its cause is gone and is not drift. An entry that no runner took is
    shown as `cancelled` and has no log: that stack was not checked, and
    `mise x -- gh workflow run drift.yml --repo Aetf/kluster` checks
    every stack again. A left-over old copy is what an apply cut between
    a replacement's create and its delete left at the provider: the diff
    above that line prints it as `(delete-replaced)`, with the id that
    tells it from the live resource of the same URN. The next `up` of the
    stack deletes it, so a run of the chain does, `physical`'s behind its
    reviewer. Where that `up` fails at the delete, its error is what to
    repair first. Such a copy already gone from the provider can stand on
    `physical`, whose refresh runs the program, until that `up` drops
    its entry. A diff means something changed behind Pulumi's
    back, the device files and the OCI console being the realistic
    sources. Review it by hand, then either change the code to what reality should be and merge it,
    which deploys it, or put reality back as the code says with
    `mise x uv -- uv run ci-stack <stack> up --refresh` from the root of
    the checkout that holds `.credentials/`, with `--run-program` as
    well for `physical`, for the reason the drift run takes it. What it
    puts back is the working copy's code: `ci-stack` refuses a copy that
    does not contain the forge's `main`, and applies whatever the copy
    carries above it ([pulumi.md](pulumi.md) §3.4). So the run starts
    from a clean change on `main`, made by `mise x -- jj git fetch` and
    then `mise x -- jj new main@origin`, which leaves the change it
    moves off as it was.
    `deploy.yml`'s plain `up` does not do the second: the drift run's
    refresh is a preview's and writes nothing, so state still holds
    what the last deploy wrote, and only the device resources, whose
    `diff` reads the device (architecture.md §5.2),
    and the resources `refresh-before-update` refreshes ahead of a
    gated apply of `physical` (above), are put back without it. A refreshed `physical` preview whose one
    step is the update of the `Kubeconfig`, `<cluster>-kubeconfig`, is
    no drift: it is the renewal window of the cluster-admin client
    certificate, in which every plan of `physical` plans a new one, and
    the apply and the copy that follow it are operations.md §2.5's. A
    `drift-physical` job that failed at *Read Kubernetes against its pin*
    names its finding, a Kubernetes release the cluster runs that is not
    its pin, and operations.md §2.9 is what follows: the drift run
    previews and never applies, so a gap it finds reaches `up-physical`
    by a run of the chain.

    **`kluster-ops/drift-trigger`: the trigger failed.** No drift run
    started that week, and the step that failed in the ops repo's run
    says why. *The client id and the key are in place*
    names the empty slot: `operator-stack github up` writes the
    variable, and `credentials derived sync --only github-trigger-key`
    refills the secret. A failed mint is a client id or a key that is
    not the trigger App's — a key replaced on the App's page and not yet
    recorded and synced (credentials.md §3) — or an installation that
    is gone from this repo or no longer carries Actions: write, which
    is refused there because the token is asked for with that
    permission. A failed dispatch carries GitHub's refusal: a
    `drift.yml` on `main` that is disabled or has lost its
    `workflow_dispatch` trigger. Once the cause is gone, fire the trigger by hand
    from the checkout,
    `mise x -- gh workflow run drift-trigger.yml --repo Aetf/kluster-ops`, and
    the drift run it dispatches is that week's.
-   **§3.3 An apply that timed out, was cancelled or crashed.** A
    timed-out apply is its `Up` step exceeding its own bound: the
    annotation, on the run summary above the job's steps, reads `The
    action 'Up' has timed out after N minutes.`, the step and the job are
    failed, and the `alert` job fires (the step-bound bullet above). A
    deploy an actor cancels mid-apply ends `cancelled` and raises no
    alert, and needs the same procedure. GitHub stops a timed-out step the way it
    cancels a job, and what it signals is the step's shell alone: SIGINT,
    then SIGTERM, then a kill, seconds apart (`ProcessInvoker.cs` at
    runner v2.338.2). `pulumi`, which that shell started through
    `stack-up` (below), receives none of them, nor does `stack-up`, and
    it goes on applying until the job ends, when the runner kills every
    process the job left (`Cleaning up orphan processes` in the job's
    log). The apply stops wherever it was at that kill, so the
    resource operations in flight then stay pending in the state, and
    the stack's lock stays behind. First
    find what the apply was waiting on — the last resource its log
    names — because re-running into the same hang repeats it.

    Everything below runs from the root of the checkout that holds
    `.credentials/`, on the stack the job names. **Every `pulumi`
    command goes through `ci-stack`** ([pulumi.md](pulumi.md) §3.4),
    which does not look at the stack's lock, so the cancel and the
    export run while it is held. It refuses every command, those two
    included, from a working copy that does not contain the forge's
    current `main`: it exits 125 before `pulumi` starts and names the
    `jj` commands that clear it, after which the same command is run
    again.

    **While the forge is out of reach, wait.** The steps read it, and
    waiting is safe: until step 2 the lock refuses every `up` of the
    stack, and after it the hold of step 0 starts no run. A bare
    `pulumi cancel` is no way round it, since step 1 cannot say without
    the forge whose lock that would delete.

    **Every way out lets the chain go again**: step 4, and giving up
    partway, which ends with step 4's `gh workflow enable` alone. That
    starts no run, so what merged meanwhile is applied by the next run
    of the chain. A chain left disabled applies no merge, and nothing
    reports it. Until step 2 has run, give up at any point: the lock
    still refuses every `up` of the stack. After it, nothing does, and
    the next `up` makes a second one of each resource that step 3 would
    adopt and has not, so first adopt each of those, or delete it in its
    provider.

    0.  Hold the deploy chain, so that no merge starts a run:
        `mise x -- gh workflow disable deploy.yml --repo Aetf/kluster`.
        Once step 2 has removed the lock, such a run's `up` would go
        ahead over the pending operations with no more than a warning,
        and make a second time what step 3 is settling. Then put the
        working copy on a clean change on `main`: `mise x -- jj git
        fetch`, and `mise x -- jj new main@origin`, which leaves the
        change it moves off as it was. Step 3 runs the working copy's
        program, and step 4 deploys that of `main`.
    1.  Confirm that nothing can still apply that stack. The hold stops
        no run already made: one queued behind the stopped run, or at
        its plan, goes on to its `up`.
        `mise x -- gh run list --all --workflow deploy.yml --repo
        Aetf/kluster --limit 100 --json databaseId,status --jq 'length,
        (.[] | select(.status != "completed"))'` prints how many runs it
        read, then each one that is not over. The step passes when
        nothing follows the count, and a count of 0 is no reading.
        Waiting for a run is safe, since the lock refuses its `up` of
        this stack. One that waits at `up-physical`'s approval is not
        approved but cancelled, as a run that applies nothing is
        (below), and a pending run that does not move is behind such a
        one. No `up`, `refresh`, `import` or `state` command runs from a
        workstation either. On this repository's backend `pulumi cancel`
        deletes every lock the stack holds, a live run's included.
        Previews, proofs and drift checks take no lock, so they neither
        need ruling out nor notice a stale one: the next `up` of the
        stack, in the first deploy that has something for it to write, is
        what refuses on it.
    2.  `mise x uv -- uv run ci-stack <stack> cancel --yes` removes the
        lock the killed run left, without which every later `up`, `refresh`,
        `import` or state edit on the stack refuses with `the stack is
        currently locked`. It removes the lock and nothing else: it
        rolls nothing back, and the pending operations stay where they
        are. It removes a live apply's lock as well, so after a forced
        cancel that may have met `plan-physical` or an `up-…` job it waits
        an hour (below).
    3.  `mise x uv -- uv run ci-stack <stack> stack export --file
        ".claude/<stack>-$(date +%Y%m%dT%H%M%S).json"` writes the state
        to a file, where `pending_operations` lists what is still
        pending. `ci-stack` starts `pulumi` in the checkout's root, so a
        relative path is read from there, and `.claude/` is where
        `.gitignore` keeps the file out of this public repository. It
        goes to a file first because clearing a pending create deletes
        its record from the state, and the adoption below reads that
        record. The name carries the time, so that a second export,
        taken when the steps are started again, does not overwrite the
        first: the first one since the run stopped is the one that holds
        every record. A refresh settles every kind of pending operation
        except a create; for each create, look the resource up in its
        provider.
        -   **The file also holds the create's URN under `resources`**:
            a later `up` made the resource again, which can follow a
            crash (below), or the create was half of a replacement. Clear
            the create as in the next case, and adopt nothing, since an
            import refuses a URN the state holds. Then delete in the
            provider the one whose ID no entry of that URN carries, which
            is the one the stopped apply made. There can be two entries:
            the one with `delete: true` is an old resource, and the next
            `up` deletes it. The cases below are for every other create.
        -   **The create never happened**: `mise x uv -- uv run
            ci-stack <stack> refresh --clear-pending-creates` drops it,
            with `--run-program` as well for `physical`, for the reason
            the drift run takes it. Run from a terminal, the refresh
            first asks about each pending create, and `clear` is the same
            answer; `--clear-pending-creates` clears every one the prompt leaves.
        -   **The create happened, and the resource's type starts with
            `pulumi-python:dynamic`**: clear it the same way, and the
            deploy's create takes it over. A dynamic provider travels
            pickled in its resource's inputs, which an import does not
            have, so `pulumi import` cannot adopt one — it fails on
            `'__provider'`. Nor does one need adopting: every dynamic
            provider in `src/kluster/providers/` creates by converging
            on what is already there, the way its update does, so a
            create run over the resource a killed create left behind
            takes it over rather than making a second one.
        -   **Any other create that happened**: the refresh cannot keep
            it. With the pinned Pulumi, its `import` answer — at the
            prompt, or as `--import-pending-creates <urn>
            --import-pending-creates <id>`, the flag once for the URN
            and again for its ID — turns the pending create into a
            pending import that the refresh then drops without adding
            the resource, which is what `clear` does, and the next `up`
            then tries to create the resource a second time. So clear
            it as above, then adopt the existing resource:
            `mise x uv -- uv run ci-stack <stack> import <type> <name>
            <id> --parent 'parent=<urn>' --provider 'provider=<urn>'
            --protect=false --generate-code=false`, with the type, the
            name (the last segment of the URN) and both URNs read off
            the pending create's record in the first exported file.
            `--parent` takes the record's `parent` as it stands, and is
            left out where that parent is the stack itself. `--provider`
            takes the record's `provider` up to its last `::` — what
            follows is the provider's ID, and a value that keeps it
            names a provider that does not exist, which `pulumi import`
            creates with no configuration and reads the resource
            through — and
            is left out where that provider is a default one, named
            `default` or `default_…`. `mise x uv -- uv run
            ci-stack <stack> preview` proposing neither a create nor a
            replace for it is the check that the adoption took. An
            update is the program writing back an input the import could
            not read; a replace means the deploy would swap the adopted
            resource for a new one.
    4.  Let the chain go:
        `mise x -- gh workflow enable deploy.yml --repo Aetf/kluster`.
        Then `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`
        dispatches it from `main`, which applies what is left and what
        merged meanwhile. Do not re-run the run that was stopped: a
        re-run replays that run's own commit, which is older than `main`
        once another merge has deployed, so it would apply the older
        code over stacks a newer run already brought forward.

    **What a run of the chain is doing, and the cancel of one that
    applies nothing.** A run is read by its id, whatever its status
    says:

        mise x -- gh run view <databaseId> --repo Aetf/kluster --json jobs --jq '"read", (.jobs[] | select(.status == "in_progress") | .name)'

    It prints `read`, then the name of each job the run has going.
    Without `read` nothing was read, and nothing is cancelled on that:
    the command is run again. With `read` and neither `plan-physical` nor
    an `up-…` job among the names, the run applies nothing at that moment,
    whether it plans the other stacks or waits for a runner, for its group or
    for an approval, and this, entered right after the reading, cancels it:

        mise x -- gh run cancel <databaseId> --force --repo Aetf/kluster

    The reading holds for its moment alone. A `plan-physical` or `up-…`
    job that starts behind it checks out, installs its tools and reaches
    the backend before it applies anything, so a cancel entered at once
    stops no apply. Where time has passed, the reading is taken again
    first: `--force` would stop an apply partway, and the run may read as
    over before its runner has ended that apply (operations.md §3.6, step
    0). Where a forced cancel may have met `plan-physical` or an `up-…`
    job all the same, step 2 waits until an hour after it, the time §3.4
    reckons for a runner that goes on after its run reads as over.

    `--force` is for the jobs still to come. At a plain cancel GitHub
    evaluates each job's `if` again and leaves a job whose `if` holds, as
    `always()` does even then. A forced cancel bypasses the `if`
    (docs.github.com: "Workflow cancellation reference"; `always` in
    "Evaluate expressions in workflows and actions"; "Force cancel a
    workflow run" in the REST reference). `up-dns`, `up-k8s-base` and
    `up-apps` name `always()` in theirs, so once `physical` is applied
    or skipped they may still apply their stacks after a plain cancel.
    The REST reference asks for a plain cancel first, which is not done
    here, since it can let an apply start. No `up-…` job runs behind an
    `up-physical` cancelled at its approval, where a plain cancel would
    do; that run takes `--force` as well, so that one command serves
    every run that applies nothing.

    **An apply whose `pulumi` crashed needs steps 0, 1, 3 and 4.**
    [pulumi.md](pulumi.md) §3.5 says how to tell the crash that is
    known, and what it leaves. A crashed `pulumi` exited by itself, so
    `stack-up` has deleted its lock (below), and step 2 has nothing to
    remove. So from the start it is as after step 2 of a killed apply:
    no lock refuses an `up`, step 0's hold is all that stops one, and
    giving up partway means adopting or deleting first, as above. Step 1
    then does not wait for a run already made, whose `up` would go ahead
    over the pending operations, but reads what each is doing, as above.
    A run with `plan-physical` or an `up-…` job among the names is let
    end, since a cancel would stop that `up` partway, and where it applied
    this stack, step 3's case of a create whose URN the file also holds
    under `resources` is what it left. One that applies nothing is
    cancelled.

    Step 2 is run as well where the lock may still be there: the apply
    step's annotation says that it may be left, or the `up` was run at a
    workstation, through `ci-stack`, which deletes no lock. Neither is
    sure to hold one, so a run already made is cancelled there too.

    **A lock left by a `pulumi up` that exited by itself is the deploy's
    to clear, not this procedure's.** `pulumi` deletes its lock on the
    way out, and reports a delete that failed — the backend not
    answering at the end of the run — as the diagnostic `there was a
    problem deleting the lock at <key>`, leaving its exit status as the
    update made it, a success included. A `pulumi` that crashed exits by
    itself too, and may not have tried the delete. So every `Up` or
    `Apply state-only` step in `deploy.yml` is one line, `stack-up` with
    the stack and the arguments its `pulumi up` takes
    (`src/kluster/scripts/stack_up.py`), which runs `pulumi up` and
    deletes the run's lock once `pulumi` has exited by itself, failed or
    not. The proof that a lock is the run's own is what `pulumi` writes
    into it, the PID, the hostname and the time of the process that took
    it (`lockContent` in `pkg/backend/diy/lock.go` at the pinned CLI).
    `stack-up` reads the time before it starts `pulumi` and the PID of
    the process it starts, which is `pulumi`'s own, and a lock naming
    that PID and the runner's hostname, taken no earlier than that time,
    is that process's: a hosted runner runs one job, the commands of a
    deploy job that take a lock run one after another, each started by
    the command that releases its lock — the `up`, and in `up-physical`
    the refresh ahead of it, which `refresh-before-update` releases the
    same way — and a lock an earlier run left on a machine that happened
    to share both names was taken before this run started.
    `stack-up` waits a bounded time for the backend to answer, then
    deletes that one row and no other. It does not run `pulumi
    cancel`, which deletes every lock the stack holds: a process taking
    the lock at that moment could lose its own row to it and go on
    unlocked. Any other lock is named in the step's log and left. When
    the backend did not answer in time, the step fails with an
    annotation naming the stack, and that stack's lock is this
    procedure's from step 0. So is the lock of a killed `pulumi`, which
    `stack-up` leaves alone, and the lock of an `Up` or `Apply state-only`
    step that timed out or was cancelled, whose `pulumi` and `stack-up`
    go on until the job's end kills both. `pulumi` traps SIGINT and
    SIGTERM during an update, cancels and exits by itself, and its lock
    is released like any other; the signal that ends one is a signal it
    does not trap, in practice SIGKILL, which leaves the lock to this
    procedure, and the step then exits as a shell reports such an end,
    128 plus the signal's number. A killed apply never tried its own
    delete, may have stopped where the next one would stop again, and
    finding where is the first thing this procedure does.
-   **§3.4 `kluster/deploy`: the merge chain failed.** A run of the
    chain failed in one of its jobs, so `main` is not what is deployed:
    the stacks the failed job and every job after it would have applied
    still run the code of the last chain that reached them. A repeat is
    a comment on the open issue, so several failed runs are one issue.
    **While it is open, `dispatch land` lands nothing but its
    repair** ([dispatch.md](dispatch.md) §2.1), a pull request whose
    description names it. The landing that follows a deploy, or the next
    one, closes it once the run of the newest commit and the last run to
    start, which is another where an older run was run again, have both
    succeeded. A run stopped by hand has not succeeded: dispatch the
    workflow from `main`, as below.
    So a repair is briefed `closes: false` on it, and `dispatch merge`
    refuses one that would close it: its own deploy is what
    ends the issue, and until then nothing else lands. Where the failure
    concerns nothing else that lands, whoever finds that out closes the
    issue with the reason. `dispatch claim` takes the issue as it is,
    without the labels other issues need. Read the
    run: the failed job names the stack, and its failed step what
    stopped it.
    -   **A step that timed out**, an `Up` or `Apply state-only` among
        them, is §3.3, which also covers an apply whose `pulumi` crashed
        and a lock a step left.
    -   **A job that no runner took** is shown as `cancelled`, with no
        step run. It applied nothing, and the dispatch below is all it
        needs.
    -   **A `plan-physical` or `up-…` job whose apply step started and
        never ended**, its runner lost partway, was cut off in the middle
        of its apply. It
        leaves the stack's lock, and the operations that were in flight
        pending in the state, as a killed apply does. What follows is
        §3.3 whole, from step 0, and not the dispatch below alone. Wait
        until an hour after the job ended before its step 2. A runner
        that only the forge has lost goes on applying after the forge
        shows the run as over: it keeps the job until five minutes after
        its claim on it lapsed (`JobDispatcher.cs` at runner v2.338.2),
        and kills `pulumi` when it ends the job. Those five minutes, the
        bounds of the steps whose `post` phase still runs and the
        runner's own phases come to 45 minutes at most. `pulumi cancel`
        would take the lock from under that apply, which would then write
        its own state over what step 3 wrote. The wait is safe, since the
        lock refuses every `up`.
    -   **`plan-physical` failed, or its `Apply state-only` step refused** a
        resource step: the bullets on the plan job's verdict above say
        what each answer means.
    -   **`plan-physical` failed at *Read Kubernetes against its pin*,
        or `up-physical` at *Upgrade Kubernetes to its pin***: a
        Kubernetes release the cluster runs ahead of its pin, a refusal
        or an upgrade that stopped, which operations.md §2.9 answers;
        a refusal or a stop is also a comment on the `kubernetes`
        issue.
    -   **`up-physical` failed at `Up` with `this config change can't be
        applied in immediate mode`**: a node refused its configuration,
        because it holds a change staged for its next boot or was handed
        one that Talos takes only at boot. operations.md §2.7, "A node
        that refuses an apply", tells the two apart and says what to do.
    -   **`plan-dns`, `plan-k8s-base` or `plan-apps` failed**, at its tools
        or the backend: that stack's `up` ran all the same, so where nothing
        else is red, every stack is applied. The dispatch below clears the
        alert. A plan that only had no answer is a warning in the job's log,
        and fails nothing.
    -   **A failure outside the repository** — a tool download, the
        state backend, a provider's API — is gone once the outside is
        back. **A failure in the change** is a merge the chain refuses,
        and a pull request that fixes the tree is the way forward; its
        merge runs the chain again.

    Once the cause is gone, dispatch `deploy.yml` from `main` rather
    than re-running the failed run, for the reason §3.3's last step
    gives: a re-run replays that run's own commit.
-   **Enforceable because the repo is public** (2026-08-25). Branch
    protection and rulesets return `403` on a private repository
    under this account's plan, and an Environment's reviewer gate is
    a public-repository feature too (framework/github.md §2), so the
    visibility flip was a security milestone rather than a packaging
    one: it is what lets `main` have required checks at all and
    `up-physical`'s approval door exist. The gates below are declared
    by the `github` stack ([github.md](github.md) §3): `main` requires
    `checks` and `changes` and an up-to-date branch, with
    `enforce_admins` on, and `physical` is reviewer-gated. **The
    zero-diff proof is not among them.** It is a condition
    `noop-automerge` enforces on itself before it calls the merge API,
    not a context branch protection knows about (§5) — what the flip
    buys the unattended merge is the two required contexts that merge
    waits on.
-   **Credential partitioning (2026-08-23, from the security audit;
    physical split amended 2026-08-24)**: secrets live in **per-stack
    GitHub Environments** — the `dns` jobs see only the Cloudflare
    token, `apps` never holds the UDM key or OCI admin credentials,
    and the physical credentials (UDM root SSH, OCI, the overlay identity) are
    **main-only, split across two environments**: ungated
    `physical-plan` for `plan-physical` (which also applies a state-only
    plan under `--plan` guard), reviewer-gated `physical` for every apply
    that makes a resource step — the one approval door kept, guarding every
    resource change (the bullet on the plans above).
    kluster-code deleted its gate for the *apps* cadence, and apps
    stay frictionless here too — but a layer that can root the
    gateway is not that layer. **What a pull request's runs hold is
    the credentials of the stacks it previews, and never
    `physical`'s.** The two physical Environments take protected
    branches only, so a job of a pull request or of a branch push that
    names either is refused before any step, while `dns`, `k8s-base`
    and `apps` take any branch for their previews. `physical`'s config
    secrets are therefore encrypted under a passphrase of its own, which
    `physical-plan` and `physical` hold and no other Environment does;
    the three previewed stacks share the stack passphrase, which every
    other Environment holds (rfc-005 §5.1, credentials.md §1 rule 6). A
    pull request's preview, or any workflow a branch adds, thus runs
    with the previewed stacks' configuration secrets, the `dns` overlay
    membership and the `ci` bundle's access to every stack's state, and
    with nothing that opens `physical`'s configuration — whose
    ciphertexts from before the move stay in git history under a
    generation of the stack passphrase that no Environment holds
    (credentials.md §4.2), which is assumed not leaked, and the move is
    made before `physical`'s first `up`, the backend keeping every
    checkpoint written before it (credentials.md §1 rule 6).
    **PRs get no physical preview at
    all**: a physical-path PR is reviewed as code, and its resource
    diff is read in `plan-physical`'s output on main — reading it is
    the approval moment before `up-physical`. Residual, accepted
    2026-08-24 (audit H3): merged main code — noop-automerged
    dependency bumps included — executes with physical credentials
    in the ungated `plan-physical` job, its guarded state-only apply
    included, without per-run human approval; the compensation is that any
    bump which actually changes physical rendering surfaces as a
    resource step and stalls at the gate for human eyes.
    `plan-physical`'s `Apply state-only` step widens this by nothing a
    running program could not already do with the same credentials, and
    its guard refuses a resource step. Previews run only for same-repo branches
    (`pull_request`; fork PRs get no secrets, `pull_request_target` is
    never used): a preview **executes the PR's Python with provider
    credentials**, so who can trigger one is a security boundary, not
    a convenience setting. **noop-automerge's *candidacy* is an
    allow-list of paths, with one entry that asks who as well**: a pull
    request is a candidate only when every path it changes is `uv.lock`,
    or `Pulumi.yaml` on renovate's bump of its `packages:` block, which
    is the generator's recipe rather than stack configuration (the
    bridged-SDK bullet above), together with the `sdks/` that bump
    regenerates. The list is written
    once, in `kluster.scripts.noop_automerge`, which `classify` runs by
    path from a sparse checkout of `src/kluster` under the runner's own
    `python3`, since the job has no environment of this project's. A
    candidate merges only
    behind the zero-diff proof, and an `expect-changes` label opts a
    pull request out of the whole path. **Every other path waits for a
    human, and the list is short because of what a deny-list misses**:
    the proof measures what the previewed stacks' programs render, so a
    path no previewed stack reads previews empty however it changed —
    the operator stacks, `state-backend` among them, are never previewed.
    Those paths include the trust anchors — `escrow/RECIPIENTS`, the appliance's
    key files (`src/kluster/lib/state_backend/machine/*.txt`), the
    composite actions under `.github/actions/` that `plan-physical` runs
    with `physical-plan` secrets, `mise.toml`'s templates that read the
    kit's slots on the workstation — and documentation, which nothing but a reader
    measures: dispatch.md §3 says no pull request merges reviewed by
    nobody but its author, a rule aimed at `AGENTS.md` and `docs/`
    above all. A list of what to refuse admits each of those on an
    empty preview until somebody thinks to add it. So a renovate bump
    that edits any path off the list is reviewed like any other pull
    request — today that is a `pyproject.toml` range, an action pin,
    `mise.toml`, an image `.conf`, beside the stack configuration that
    never took this route. **An operator opt-in
    by label is ruled out rather than pending** (kluster-ops#244,
    #247): a label carries no record of who applied it, and on a later
    `synchronize` the actor is the author regardless, so a label that
    *removes* a gate is one an author can put on their own pull request
    and merge behind — the case dispatch.md §3 forbids by name.
    `expect-changes` is safe against the same hole only because it runs
    the other way: it can stand the merge down and can never let one
    through. The switches a workflow branches on live in the census
    `conventions/forge.py` carries — the labels it reads, and the
    identities it tests a pull request's author against — because one
    the census does not name is silently dead: the comparison is never
    true, and the route it guards is never taken. A fork's pull request
    is refused by name in `classify`, and by name rather than by
    consequence — the proof needs Environment secrets a fork never
    receives — because a refusal that rests on a later job failing is
    one that a change to that job removes without anybody deciding to.
    Repo secret scanning and push protection are on.
    A dedicated **`drill` Environment, in the ops repo, holds the
    credentials of the state-backend rebuild drill**
    (drill-compartment OCI user, dump-read B2 key, drill age key), with
    **no reviewer gate — the scope is the gate** (credentials.md §4).
    The `github` stack declares the Environment, and its credentials are
    filled by `credentials derived drill-age-identity generate` and
    `credentials derived drill-credentials mint` (credentials.md §3).
    The drill's workflow is what reads them, and whether the ops repo
    holds that workflow is read as operations.md §4 says.
-   **What fills these Environments is a workstation, not a stack and
    not a job.** The register's executable form is the `credentials`
    console script (`src/kluster/scripts/credentials/`), whose slot map
    is the machine-readable half of credentials.md §3: one row per
    credential, naming where its value comes from and every slot it
    lands in. A GitHub Actions secret — in an Environment of this
    repository, in the ops repository, or repository-wide — is one of
    that map's channels, pushed through `gh secret set` as the GitHub
    admin token, which the pusher reads out of the `github` stack's
    committed configuration (credentials.md §3). Neither of the other
    two candidates can hold the job:
    the `github` stack declares the *structure* the secrets sit in and
    runs a few times a year, while some of these values are generated
    in Pulumi state after it last ran; and a workflow that could write
    its own Environment's secrets could rewrite the partition
    confining it, which is the one property the partition exists to
    have. That is why the credential which writes them — the GitHub
    admin token — sits in a stack whose configuration is encrypted
    under **neither** passphrase these Environments carry
    (credentials.md §1 rule 6): the stack passphrase is in every
    Environment but `physical`'s, the ungated pull-request Environments
    among them, which make "every Environment" reach as far as "anybody
    who can push a branch" (github.md §1).
    The partition above is therefore also the map's shape —
    a passphrase under `PULUMI_CONFIG_PASSPHRASE` and the state-backend
    bundle in every Environment because every job runs a `pulumi`
    command, the passphrase being `physical`'s own in its two
    Environments and the stack passphrase in every other,
    `ZEROTIER_IDENTITY` only in the Environments of the stack it
    belongs to (physical/gateway.md §2.6).
-   **A blank secret shows in which step fails, and the step headers
    show blanks that are not.** The `state-backend` action checks the
    four `PULUMI_BACKEND_*` secrets before anything else runs: an empty
    one aborts the job in *Write the bundle into the checkout's slot*
    with `the ci client bundle is incomplete`, naming the variables that
    came through blank. The passphrase has no such guard — the `pulumi`
    step reads it directly — so a blank one fails every stack whose file
    carries an `encryptionsalt` before the program runs, with
    `error: getting stack configuration: get stack secrets manager:
    incorrect passphrase`. A job that reached a `pulumi` command
    therefore had a complete bundle. A job that gets no answer from the
    appliance fails after the connect timeout (§1) with `unable to open
    state database "...": failed to ping PostgreSQL: ...`. `no stack
    named '<stack>' found` has two readings. Either the backend it
    reached holds no such stack: it is not the appliance, the stack was
    never created in it, or its state is gone. Or a connection after the
    first did not open while the CLI looked the stack up, an error it
    drops. So on a stack that exists, run the job again before looking
    for lost state; where it is a job of `deploy`, dispatch the workflow
    from `main` instead (§3.4). The runner
    prints each step's inherited environment, and in it `PULUMI_BACKEND_URL`,
    `PULUMI_CONFIG_PASSPHRASE` and the `PGSSL*` variables are
    blank in every job, the ones that reach the backend included. That
    listing is a snapshot `mise-action` took before the bundle was
    materialized, frozen into the job's environment; `mise x`
    re-resolves them from the checkout's `.credentials/state-backend/`
    slot at the moment the command runs (physical/state-backend.md §3),
    and a step that sets one explicitly overrides it, which is why
    `PULUMI_CONFIG_PASSPHRASE` reads `***` in the `pulumi` steps and
    blank in every other. In the ZeroTier step that blank passphrase is
    the line directly above `IDENTITY:`, which the workflow interpolates
    from `${{ secrets.ZEROTIER_IDENTITY }}` at that moment, so it reads
    `***` where the Environment holds the identity and blank there is a
    genuine absence, the state the way back of
    physical/gateway-cutover.md §8.3 leaves.
-   **Two ways a row fills, and which one applies is a property of the
    credential.** *Synced* rows are copies of a value whose truth lives
    elsewhere, and `credentials derived sync` re-reads and re-pushes
    them: the stack passphrase and `physical`'s out of the escrow, and
    `ZEROTIER_IDENTITY` and `ZEROTIER_NETWORK_ID` out of the `physical`
    stack's state. Re-running such a
    push is a refill, never a rotation. The four `PULUMI_BACKEND_*`
    carriers are the exception: the leaf key of a client certificate is
    stored nowhere, so a push *issues* a fresh `ci` bundle under the
    escrowed CA rather than copying the one CI already holds — which
    costs nothing, because the appliance authenticates the CA and this
    PKI revokes nothing, so the predecessor keeps working until it
    expires. A *minted* credential is pushed from nowhere at all: it is
    disclosed once, to the run that creates it, so its own `credentials
    derived <row> mint` fills every slot it has in the same run, and
    naming such a row to `sync` is refused rather than quietly doing
    nothing. No provider credential is a GitHub secret today for that
    reason — each reaches its job through the stack's committed
    configuration, which the program reads for itself.
-   **A push is verified as far as the channel allows.** The API never
    discloses a secret again — not to a later run, not to the token
    that wrote it — so what a push checks is that the name is in the
    Environment's listing and its timestamp moved. That distinguishes a
    delivered secret from a refused one and nothing more: no channel
    here can tell a correct value from a corrupted one. A row whose
    source is not yet reachable, such as a stack that has not run, is
    reported by name and the walk
    continues, so the exit status of a full `sync` is the answer to
    "is the map filled".
-   **Scheduled work runs in the cluster; a job runs in the ops
    repository only where the cluster cannot hold what it needs**
    (kluster-ops#832). Scheduled work that keeps the state of one
    device outside the cluster — a dump of its database, a copy of its
    backups — runs with that device instead: on the device itself, as
    the state-backend appliance's nightly dump does, or, for a device
    that runs no timer of its own, on the homelab host that reads it,
    as the gateway's weekly backup pull does. A check that watches a
    device never runs on it, because a device that has stopped cannot
    report itself (physical/state-backend.md §6): the check is placed by
    the test below like any job, and where that test keeps it out of
    the cluster and the homelab host already reads the device, it runs
    there, as the gateway's daily check does (physical/gateway.md
    §1.6). The ops repository is the last resort, after the cluster and
    the device. Whatever the cluster
    holds, an unmerged ref's runs hold too: the previews of `k8s-base`
    and `apps` open it with its kubeconfig (threat-model.md §3.1). So
    the cluster holds a credential only where the credential gives such
    a run nothing it does not already hold (threat-model.md §4, the
    second clause), or where what it gives is accepted under that
    test's third clause, recorded there: the alerts App's key, whose
    token reads and writes the ops repository's issues and nothing else,
    and the trigger App's, sealed for the cluster where nothing reads
    it yet, whose token holds Actions write on this repository
    (threat-model.md §2.7). One more is held by the operator's ruling: the
    token the neighboring project's runners are registered with, which
    such a run reads, and which is confined to that project's repository
    (threat-model.md §4). A job whose credential is none of these, and that
    has no device to run with, runs in the private **`kluster-ops`**
    repository, the reason stated beside it in that
    repository's README. Today's instances are a GitHub credential the
    cluster does not hold (architecture.md §4.3), which is the
    slot-drift probe's (credentials.md §4), and the state-backend
    rebuild drill's OCI user, administrator of the `drill` compartment, in which
    nothing an unmerged ref holds can create an instance
    (operations.md §4). The weekly drift trigger runs there too until a
    job of the cluster dispatches `drift.yml`; its credential is the
    trigger App's key above. What the cluster runs on a clock is a
    CronJob, a backup operator's own schedule, or a rule vmalert
    evaluates over what it scrapes; operations.md §4 says where each
    scheduled job runs.
    **A cluster that is down is not such a reason**: an in-cluster job
    that stops succeeding raises its own rules through alertmanager,
    and a cluster that stops evaluating or delivering rules stops
    restarting Home Assistant's timer for the cluster, whose expiry is
    the push (operations.md §4).

    **This repository keeps zero `schedule:` triggers, by rule**:
    GitHub disables a public repository's scheduled workflow after 60
    days without activity, and a check here would stop with nothing to
    say so. A workflow here that runs on a clock is dispatched from the ops
    repository, as `drift.yml` is (the drift bullet above).

    Every ops-repository workflow on a clock writes its own alert issue
    when it failed, as the workflows here do, but with that repository's own
    token, `issues: write`, in its inline script. A workflow that stops
    running cannot report its own absence, and nothing else reports it
    (operations.md §4). The ops repository holds real credentials for
    those jobs — each a register row whose slot names it
    (credentials.md §3) — and its Actions-minutes bill is accounted
    there.

## 4. Self-built images (decided 2026-08-22: they live in this repo)

The custom images the cluster consumes — each one
`docker/<image>.Containerfile` with its `.conf` — stay **in the
kluster repo** (`docker/` + an `images.yml` workflow ported from
kluster-code), not in homelab-containers: ownership follows the
consumer (the same co-location principle as DNS records and firewall
rules), and the
proven single-repo loop is kept intact — a `.conf` version file per
image, renovate's comment-driven regex managers bumping it, a person
merging the bump (a `.conf` is not on noop-automerge's allow-list,
§3), the workflow publishing the ghcr tag,
and a consumer's renovate then opening the *deploy* PR against the
image pin for human eyes, as the end of this section describes.
homelab-containers keeps its host/UDM scope (nspawn rootfs).

Upgrades over the legacy workflow, both mandatory now:

-   **Multi-arch is required** — the cloud nodes are arm64 and the
    worker amd64, and the scheduler may place a pod on either, so an
    image built here runs wherever its pod lands. Builds use GitHub's
    free native arm64 runners (public repos) + a manifest-stitch job;
    no qemu, whose emulation multiplies the cost of every `RUN` step.
    Free arm64 runners require a public repository: **this repo is
    public since 2026-08-25**, after the history scrub that removed the
    kluster-code-era `Pulumi.dev.yaml` ciphertext and encryption salt
    (cluster/security-audit.md L10). The same flip is what makes the
    branch protection and reviewer gates in §3 possible at all
    (framework/github.md §2).
-   **The CNPG images join the CI** — the legacy manual `just docker-*`
    flow retires; heavy builds are exactly what should not depend on a
    workstation. kluster-code's `docker/` retires with the migration
    (old-tracker rule).

As built, `images.yml` is three jobs and the `alert` job (§3).
**`select-images`** discovers the image set by globbing
`docker/*.Containerfile`. On a pull request it narrows the set to the
images whose own files moved — safe in a way the preview path-filter is
not, because a build's tag is a function of the image's own `.conf`
and `.Containerfile` (below), so an image the change does not touch
keeps the tag it has; a change to the machinery — the workflow, the
`image-conf` action, or the script the two of them run — selects
everything instead. Every other run — a push to `main`, a dispatch —
asks the registry about every image, side by side, and has a job only for
an image that the registry lacks something of: a `build` job for each
architecture where it does not serve the build's tag, and a `manifest` job
there and where the version's tag does not serve what the build's tag does
(both tags below). A push cannot narrow by its diff: the concurrency group
keeps one run waiting, a newer push cancels it, and an image changed only
by the cancelled run would never be selected. Nor would one whose run
failed after its build was published and before the version's tag moved. A
registry that does not answer for an image, or answers with what is no
manifest, fails the job, because an image left out for want of an answer
would be a green run that published nothing. The job logs in, since without a login the registry refuses to
say whether a package that is private, or not there yet, has a tag. A
`build` and a `manifest` job read the registry again before they push, so
what was selected decides which jobs start, and never what a tag serves.
The selection, the `image-conf` action's whole step, and the comparison
with `main` (below) are `kluster.scripts.images` (`select`, `conf` and
`current`), run by path from the checkout under the runner's own
`python3` and its standard library, since none of these jobs has an
environment of this project's.
Its name is distinct from `preview.yml`'s `changes` on purpose: a job
name is a check-run name, and `changes` is a required context (§5) that
this workflow's filtered trigger would otherwise fill a second time on
the pull requests that touch `docker/**`. **`build`** is a matrix of
image × architecture, each entry on its native runner (`ubuntu-26.04`,
`ubuntu-26.04-arm`), publishing `:<tag>-amd64` / `:<tag>-arm64`.
**`manifest`** stitches those two into the build's tag, and points the
version's tag, the one the cluster pins, at it (below). It runs where
`build` was skipped because every build is published, and not where one
failed. Only a run on `main` publishes: a PR builds both architectures and
publishes nothing, and so does a dispatch from any other branch, which
would otherwise publish an unreviewed image under a well-formed tag, or
race `main`'s own run for the same one.

The per-image `.conf` is the contract: it is *sourced*, and beyond the
build args it declares **`IMAGE`** (the image's name, which the
workflow places under the repository owner's ghcr namespace) and
**`TAG`**. A tag may be written as an expression over the other keys —
`TAG="${ETCD%%@*}"` in `etcd-age.conf` or `TAG="${PG_TAG}"` in
`pgcron-cnpg.conf` — so that derived tags still reduce a bump to the
one line renovate edits, or as a literal where the tag holds what no
key does, as in `golinks.conf` (its commit's date and short hash). The
two names are reserved and are not passed on as build args, and what
buildah is handed is the *resolved* values rather than the file's lines
— the confs carry renovate hints and prose comments that are not build
args at all. `TARGETARCH` is supplied by the workflow, because under
native builds the runner decides the architecture, and a key ending in
an architecture's name (`<KEY>_AMD64`, `<KEY>_ARM64`) also reaches that
architecture's build without the suffix, for an upstream published as
one image per architecture.

**A build's tag is never pushed again, a rebuild pulls what the files
name, and the version's tag is the build of `main`'s recipe.** These
rules hold that, and `tests/test_images.py` holds each:

-   **Every base is pinned by digest, and every `ADD` names the bytes it
    fetches or is a signed fetch.** A base is `FROM <image>:<tag>@<digest>`
    in the `.Containerfile`, or a tag key with a `_DIGEST` key beside it
    (or one `<tag>@<digest>` value) in the conf where the base is
    spelled through a build argument. The digest is the multi-arch index
    where the upstream publishes one, and the per-architecture image
    where it publishes one image per architecture. Renovate moves a
    digest with its tag on a version bump, and refreshes it alone when
    the upstream rebuilds the same tag; those refreshes arrive as one
    grouped pull request on the first of the month. A tag that does not
    match docker versioning directly, or whose repository mixes other
    tag shapes (such as `ETCD` in `etcd-age.conf`), carries a regex
    versioning in its renovate hint, so a release is still read off it.
    Any `docker` pin in a `.conf` whose tag carries a suffix declares
    how that suffix is read — in its hint's `versioning=` or in a
    package rule in `renovate.json5` that names its dependency
    ([pulumi.md](pulumi.md) §3.2) — and `tests/test_versions.py` holds
    every `docker` pin in a `.conf` to that rule and refuses any whose
    tag is no release under its versioning.
    An `ADD` names its bytes by a `--checksum`, or by a commit written
    whole in the URL a forge serves its archive at. A signed fetch names a
    release by its version alone, and the recipe checks a signature that
    covers what it builds with, under a key it holds by checksum or by
    fingerprint: today syncthing's source, signed by its publisher, and
    Grafana's data source for `VictoriaLogs`, below. The test lists them.
    What is not pinned is therefore a signed fetch, which its signer can
    sign again under the same version, and what a `RUN` step fetches — an
    `apt-get install`, a `pip install` of the pinned release's
    dependencies — so a rebuild is not bit-for-bit; the next rule is what
    keeps that from reaching a build's tag.
-   **A build's tag is the conf's `TAG` and a fingerprint** —
    `<TAG>-<12 hex digits>`, of the `.Containerfile` without its
    comments and blank lines and of every resolved build argument. A
    change to what the image is built from moves the tag, a comment edit
    does not, and a push run has no `build` job for an image whose tag the
    registry already serves. The job reads the manifest again, in the
    `image-conf` action, and builds and pushes nothing where the tag is
    there by then. Only the registry's answer that the
    manifest is unknown counts as unpublished; any other failure stops
    the job rather than risk a push over what the tag serves. The
    workflow, the action and the script are not in the fingerprint, so
    an edit to the machinery alone republishes nothing — a machinery change that
    should change the images needs an edit the fingerprint reads — an
    instruction or a build argument (a `LABEL`, a conf key) — in each
    image it should rebuild. The per-architecture
    tags are the exception, because the check reads the manifest: a
    run that failed before stitching leaves them behind, and the next
    run pushes them again from the same inputs. Nothing pins them.
-   **The version's tag, `<TAG>` alone, is the build of the recipe `main`
    holds.** It moves, so only the fingerprinted tag says which build a
    digest is. A run on `main` ends by copying the fingerprinted tag to it,
    for each image where the two do not serve one manifest, with
    `skopeo copy --all --preserve-digests`, which gives both tags one
    digest, the index's, or fails. The copy runs even where the run built
    nothing. So a run that failed after its build was published is repaired
    by the next one, and a recipe that goes back to an earlier state, whose
    build is published already, takes the tag back with it.
    **A run points the tag only where its own recipe is still
    `main`'s.** Runs on `main` go one at a time, in the workflow's
    concurrency group, but not always in the order of the commits: a
    re-run builds the commit it was first started for. Right before the copy,
    the job therefore fetches `main` and compares the image's files and
    the machinery with those of its checkout, and where they differ it
    leaves the tag alone. That difference is a push that started a run of
    its own, and that run points the tag, unless an older run, such as a
    re-run, took its waiting place and cancelled it (§3.1).

**A self-built image is pinned by its version's tag and digest**,
`ghcr.io/aetf/golinks:20260821-df12751@sha256:…`, the form of every
image pin under `versions/`. The digest is what holds the bytes: the tag
moves, and what a pod runs does not until the pin does. So a rebuild
under an unchanged version is a digest that moves under an unchanged
tag, and renovate proposes it as it does any image's. A rule in
`renovate.json5` puts the rebuilds of this repository's pins in one
group, `self-built image rebuilds`, apart from the charts and images
whose pull request would hold them back, since nothing else says that a
pin is behind its recipe. The rebuild of `topolvm` stays in that image's
own group, with its chart. Most rebuilds start from the group that
refreshes the base images each month.

A new version is read off the tag. The `docker` versioning renovate
applies by default reads what follows the first dash as a suffix, and
offers only a tag that repeats it, so it never offers a build's own tag.
An image whose `TAG` has a suffix of its own has a rule in
`renovate.json5` that states its versioning
([pulumi.md](pulumi.md) §3.2). Where the suffix changes from one version
to the next, that is a `regex:` one: today for `golinks` and `seedwatch`,
whose suffix is the hash of the commit. The `standard-trixie` of
`pgcron-cnpg` stays the same, so its rule states `docker`. Two commits of
one day compare equal under that regex versioning, so whoever moves a
conf from one to the other moves the pin as well.

**An image that runs this repository's Python carries the interpreter
line `.python-version` names, and a release of each package it installs
for that code inside the range `pyproject.toml` declares.**
The gate type-checks and tests that code at that line and against those
ranges, and sees no other interpreter or release. `oci-sdk` is such an
image: `python` at the line, slim and pinned by digest, and the `oci`
SDK at the release its conf pins under a `pypi` hint. It carries no code
of this repository, since `tests/test_images.py` refuses any read from
the build context, which the fingerprint does not cover; a consumer
supplies its program at run time. That test holds both relations for
every image whose conf pins a package `pyproject.toml` declares. An
image that runs this repository's code on the standard library alone
installs none of them, so it is outside that census, and review is what
puts it under the bound below: `postgres-client` is such an image, the
same base with the Postgres client of the state backend's major, which
the test holds equal to the server's. A renovate `allowedVersions`
bound keeps each such image's `python` base on its line, and the test
holds the line and the bound to the base's tag for every image in the
census and every image the bound names. The pull request that moves
`.python-version` to another line moves the bases and the bound by
hand, and the test holds it red until all of them have moved.
Renovate offers the conf's packages in the monthly window of the base
refreshes: the `oci` SDK releases about weekly, and each release is a
conf pull request and then a deploy pull request. Equality with
`uv.lock` is deliberately not the rule. Lock maintenance moves a package
inside its range, and each move would turn the test red until an image
was rebuilt, so a job can run a release other than the one the tests
ran, inside the range.

**`actions-runner` is the image of the neighboring project's CI runners,
and has a date to follow each release by.** This repository's own jobs run
on GitHub's hosted runners. The image is GitHub's own of its self-hosted
runner, with `podman` added, and the controller of a runner scale set
registers every runner with the runner's own update turned off, so a
release arrives with the image alone. GitHub's documents hold such a runner
to an update within 63 days of a newer release being available, a patch
included, and at once where that release is a critical security update.

**What a missed release costs is every runner at once.** The service
refuses a runner on a release it no longer serves, and the runner exits
with a code by which the controller marks the whole scale set `Outdated`,
in the `.status.phase` of its `AutoscalingRunnerSet`. It removes the
runners and the listener, and brings none back until the set names a
release that is served. No job fails to say so. Each waits in that
project's queue, where it fails after 24 hours, so what shows it is a job's
age.

The day itself is read and not counted, since a release can become
available later than it is published. With admin access to a repository,

    gh api repos/<owner>/<repo>/actions/runners/deprecations/<version>

answers with it as `runtime_deprecates_at`, or with `null` where none is
set. So renovate offers each release as it appears, in a pull request of
its own that names this, and a major once it is approved on the dependency
dashboard. The day is met when the pods run the new image, which the merge
of the conf's bump builds and does not deploy.

The image is for the worker, which is amd64, and is built for both architectures
all the same, because the workflow builds every image for both.

**`victorialogs-datasource` is a volume, and starts nothing itself**: one
plugin of Grafana's, its data source for the log store, as its publisher
releases it, and nothing beside it. Grafana runs the plugin's binary out of
the volume, in its own container. Mounted where Grafana looks for its
plugins, it spares Grafana a download at each start, so what runs does not
depend on the day it started, and the plugin has a pin of its own beside
the chart's Grafana. Grafana loads a plugin from outside its own image only
where Grafana Labs' signature over the plugin's manifest is good and the
plugin's files are exactly the manifest's, so the image holds the binaries
of every platform the release has. The build checks the same, with the key
Grafana is compiled with, and a release whose signature Grafana would
refuse is never published. That the plugin fits the Grafana and the
`VictoriaLogs` that run is read by the person who merges its bump, whose
pull request says where.

The blog is deliberately **not** an image (workloads.md §4: built
branch + git-sync).

## 5. Red before the installation exists

This section holds the one red that is a property of the bring-up
rather than a fault to report, and how to tell it apart from a real one.
What is applied is read live, from the root of the checkout that holds
`.credentials/`: `mise x uv -- uv run ci-stack <stack> stack --show-urns`
lists every resource the state of a stack holds, and
`mise x -- gh run list --repo Aetf/kluster --workflow deploy.yml` the
runs of the merge chain, each with how it ended. `github` and
`state-backend` are operator stacks, which no job runs
(framework/pulumi.md §3.3).

**`main`'s protection gates a merge on `checks` and `changes`, and on
nothing else**, while `dispatch merge` holds a merge to the stack
previews as well ([dispatch.md](dispatch.md) §2.1). `main` requires
exactly those two contexts on an up-to-date branch, with
`enforce_admins` on and no reviewer requirement (§3); `preview`,
`noop-automerge`'s proofs, `deploy` and `drift` are unrequired, so a
pull request whose `checks` and `changes` are green is mergeable while
the rest of the matrix is red. That much is standing and does not
retire. A red `preview` of any stack on a code change is a review
finding. The finding below names the condition that deletes it, and the
rest of the section goes with it.

`drift` runs every Monday and whenever it is started by hand (§3). Its `dns` entry fails in
its *Refresh and compare* step, with the `status` of a `ZoneDnssec` read
back as `pending` against the declared `active` as its only diff, until
physical/gateway-cutover.md §8.4 has run for every zone, and
physical/gateway-cutover.md §8.3 says how that red is told from one at
the join.
So until then every weekly run is red here, and its alert is a comment
on the drift's one open issue in the ops repo (§3), while the trigger's
own run in the ops repo is green: it reports that the run was
dispatched, not what the run found.
