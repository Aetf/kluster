# RFC 011: The Legacy Estate's Retirement

*   **Status:** Accepted, 2026-12-26. The operator ruled that day on the
    choices this design put: the neighboring project's CI is an ordinary
    application of the new cluster (§4.5); the worker runs at 64 GiB,
    and its system disk moves in the same window (§4.9); and the
    Minecraft application's data is archived and read first, and then
    deleted by the operator or on the operator's word (§4.4).
*   **Created:** 2026-12-25
*   **Authority:** AGENTS.md,
    [framework/dispatch.md](../framework/dispatch.md),
    [framework/rfc.md](../framework/rfc.md) and the style rules
    (`docs/style/`) are what this document obeys. A rule proposed here
    that they do not state is marked **new rule** where it is stated.
*   **Companion:** [rfc-008](rfc-008-workload-migration.md), for the
    unit of migration, each wave's retirement and what the decommission
    inherits (rfc-008 §3.5, §5.8); [rfc-007](rfc-007-k8s-base-and-apps.md),
    for sealed values and the legacy sealing key's carry (rfc-007 §6.2,
    §6.3); [rfc-003](rfc-003-dns-and-github-stacks.md), for the record
    blocks and what a parked zone holds (rfc-003 §5.3, §5.4);
    [rfc-005](rfc-005-threat-model.md), for the test a security finding
    passes. Their precedents are cited at each use rather than
    re-argued.
*   **In scope:**
    1.  what the legacy estate is once the waves' own retirements are
        in, piece by piece, with what depends on each and the source it
        is read from again;
    2.  the order of the retirement, by what each step takes away for
        good and what it frees, and which steps need not wait for the
        last wave's soak;
    3.  the steps that cannot be undone, and the point after which
        nothing of the legacy cluster exists;
    4.  which data is kept, where and until when, before the last copy
        of anything goes;
    5.  where the CI runners of the neighboring project run;
    6.  the sealing key: how the ciphertexts ported from the legacy
        cluster come under the cluster's own key, and how the legacy
        keys leave;
    7.  kluster-code's end: its CI, its state backend, its tokens, its
        members on the overlay, and the repository;
    8.  the VPS's end: its records, its member, its cancellation;
    9.  what the homelab host gives the worker, and what stays the
        host's;
    10. what the operator does and what a session does;
    11. how each piece is read as gone, with the control of each reading
        that passes on silence;
    12. where the documents of the transition end;
    13. the slices.
*   **Out of scope:**
    *   **Each wave's own retirement**: the legacy applications'
        removal from kluster-code, the host units of the last wave, the
        retiring LAN zone's machinery. rfc-008 §10.3 lists them as its
        slices 45, 45h, 45k and 45m, and they are the migration's. This
        document starts from the estate they leave.
    *   **The overlay's move to a new network.** It is a design of its
        own, built already for the gateway, the two legacy nodes and
        CI. §3.3 reads what it left.
    *   **The upgrade of immich's `vchord` extension**, made once on the
        new cluster after every workload has moved (rfc-008's scope has
        it out as well). It waits for the migration, not for this
        retirement, and is its own issue.
    *   **physical/gateway-cutover.md's end.** That document states its
        own retirement, and the procedures that outlive it already have
        homes ([style/README.md](../style/README.md), "A document that
        retires holds only what retires with it").
    *   **What stays on the host for good**: Home Assistant's machine,
        the NAS role, dmarc-check, thread-dashboard and the relays
        ([cluster/nodes.md](../cluster/nodes.md) §4.1). §4.9 names them
        as the host's and changes none.
    *   **A second homelab worker.** nodes.md §4.3 defers it with its
        criteria, and nothing here meets one.
    *   **A rotation of the values the ported ciphertexts carry.** §4.6
        seals each again as it is. Rotating one is that value's own
        change, by the command its row names
        ([credentials.md](../credentials.md) §4).

--------------------------------------------------------------------------------

## 1. Context and problem statement

Every application the installation serves runs on the new cluster once
the last wave's cut has soaked. What is left of the legacy estate then
serves nobody, and it is not small: a k3s cluster of two nodes, one of
them a rented machine; a repository in which every merge still deploys
to that cluster, with a state backend, a pipeline that joins the overlay
with a token of the whole ZeroTier account, and its secrets; object
stores in two clouds, with the keys that write them; retained volumes on
two hosts; and, in this repository, the declarations and the prose that
exist only because that estate does.

It costs three things for as long as it stands.

*   **A second place for everything.** A reader of this repository
    holds two clusters in mind: two kubeconfig files, two sealing keys, a
    wrapper for route rows the other side holds, a column of
    [sources-of-truth.md](../sources-of-truth.md) for the tracker that
    takes a change first. Each is a thing to know that describes
    nothing that serves.
*   **Reach that nothing uses.** kluster-code's pipeline is trusted
    outright ([threat-model.md](../threat-model.md) §2.9), and its token
    rewrites the overlay's rules. The legacy sealing keys open every
    ciphertext ported from the legacy cluster, and exist wherever a copy
    of that cluster's state does
    ([cluster/security-audit.md](../cluster/security-audit.md), M5).
    The VPS's address is named by records in its zones.
*   **Money and the host.** The VPS is the estate's one monthly bill.
    The legacy cluster holds memory on the homelab host that the worker
    is to have, and two datasets on the disk the worker's claims live
    on.

[cluster/migration.md](../cluster/migration.md) §4 lists what the waves
leave and says that the decommission opens with a design of its own.
This is that design. Three things make it more than the list.

*   **The list has no order, and two of its steps cannot be undone.**
    Cancelling the VPS gives its address to whoever the provider hands
    it to next, and takes its disks: the one metadata store through
    which a legacy bucket's contents read back as files, and files that
    nobody had listed. Destroying the legacy
    cluster's state takes the last copy of its keys and volumes. The
    design is what has to be true before each.
*   **One tenant has no home.** The CI runners of a neighboring
    project run on the legacy cluster and are declared by no program:
    a Helm release installed by hand from a values file in kluster-code.
    The legacy cluster cannot leave the homelab host before they do.
*   **Parts of the canon are overtaken.** nodes.md §4.2 leaves the
    worker at its size and gives what the legacy cluster releases to the
    host, and the operator has since directed the opposite. migration.md
    §4 re-seals every sealed value against a fresh key, where the
    cluster has had a key of its own, escrowed, since the bring-up, and
    only the ported ciphertexts open under a legacy one.

**Most of it need not wait for the last wave.** Wave D moves two units
of the homelab host, which the legacy cluster never ran, so what gates
each step is a fact about the legacy cluster, the VPS or Wave C's soak.
Of Wave D, the worker's window stays out of its soak and the last step
waits for its retirement (§4.2).

--------------------------------------------------------------------------------

## 2. What is inherited, and what is decided here

| Precedent | Applied here |
| --- | --- |
| The old architecture retires with each move: stopped at the cut, removed after the soak, with a sweep in every place that held a piece, each pattern with a positive control (migration.md §0 rule 3; sources-of-truth.md §4, group S) | The same discipline for what no wave owned: the cluster itself, kluster-code, the VPS, the stores and the keys (§4.2, §4.10) |
| The VPS is cancelled once the last legacy application is removed and no zone holds a record of its address, and the cancellation's first step reads the zones (item 1 of migration.md §4) | Kept whole, with what it leaves out: the provider's other billed items, the metadata store on the VPS's disk, and the node's leave of the legacy cluster (§4.8) |
| The CI runners a neighboring project runs on the legacy cluster need a home before the uninstall (item 2 of migration.md §4; rfc-008 §5.8) | The home is the new cluster, where the runners are an ordinary application (§4.5) |
| The worker keeps its size, and what the legacy cluster releases stays with the host (nodes.md §4.2; item 2 of migration.md §4) | Reversed, by the operator's direction that the worker takes what the legacy cluster held: §4.9 sizes it |
| The legacy state backend's Postgres stops last, once kluster-code needs no further `pulumi` operation (item 3 of migration.md §4) | It stops when kluster-code's pipeline is cut, which is the last `pulumi` operation; nothing destroys the stack (§4.1, §4.7) |
| With every application migrated, all SealedSecrets are re-sealed against a freshly generated key and the carried legacy key is deleted (migration.md §0 rule 5; item 4 of migration.md §4; security-audit.md, M5) | The key they are sealed to is the cluster's own, which the escrow holds; only a ported ciphertext is sealed again (§4.6) |
| A ported ciphertext is copied as it is and keeps its namespace; a value sealed afresh is a row of `conventions.sealed` naming the `credentials` command that seals it ([declarative/workloads.md](../declarative/workloads.md) §5; rfc-007 §6.2) | Every ported ciphertext becomes such a row, and the ported kind is deleted (§4.6) |
| A value carried from the legacy cluster is taken from that cluster's Secret by a pipe the `record` command prints (credentials.md §4) | The same pipe, from the new cluster's own Secret, which holds every such value once its application has moved (§4.6) |
| kluster-code's CI is trusted until kluster-code retires; what retires it is its workflows disabled or the repository archived, and its token deleted at Central, with every token on the account that nothing is meant to hold (threat-model.md §2.9) | The first step of kluster-code's end, ahead of everything that dismantles the cluster its deploy writes (§4.7) |
| A parked zone's apex and `www` retire with the VPS rather than being repointed, and its apex then carries the CAA set alone ([declarative/dns.md](../declarative/dns.md) §2, §6) | Taken as it stands (§4.8) |
| The legacy monitoring's claim is kept cold until its retention would have aged out (migration.md §3) | Kept, on the NAS rather than on the dataset that is destroyed, until that date (§4.4) |
| sources-of-truth.md lives exactly as long as the transition does, and the pull request of the last flip deletes it | The file ends, and migration.md with it, once what each holds that outlives the transition has a home (§4.11) |
| A document that retires holds only what retires with it (style/README.md) | Which readings and rules of the two documents move, and where (§4.11, §7) |
| A runbook reading whose passing value is empty or zero reads only what its source returned, and shows its baseline when it is taken (style/README.md) | Every reading of "gone" in §4.10 has a control |

--------------------------------------------------------------------------------

## 3. The estate, as it is read

What follows was read on 2026-12-25, each piece from the source named
beside it, and the slice that removes a piece reads it again first: a
reading is a point in time ([framework/rfc.md](../framework/rfc.md) §2.2),
and kluster-code's `main` moves until its pipeline is cut. kluster-code
was read at `7672278`, the head at which Wave C's legacy applications
are stopped and not yet removed.

### 3.1 The legacy cluster

One k3s cluster on two nodes: the homelab host, which is its server and
holds its embedded etcd, and the VPS, which is an agent
(`/etc/rancher/k3s/config.yaml`, which aconfmgr writes on the host). The
nodes reach each other over the overlay, by an interface name the host
pins for it.

**What its program still declares** once rfc-008's slices 45 and 45k are
in, read from kluster-code's `src/index.ts` less what the two slices remove:

*   the base: the sealed-secrets controller, which holds the legacy
    sealing keys; cert-manager, with a Cloudflare token for DNS-01; the
    `local-path` provisioner and its classes; and the other charts
    `Pulumi.dev.yaml` pins beside them;
*   the ingress, on the VPS's address, with a certificate for each zone it serves;
*   one scheduled job, a daily check-in for a game, which the plan
    retires outright and which stops with the cluster (migration.md §2);
*   two applications behind flags that are off, and their declarations.

**What runs there that no program declares:** the runner scale set of
§3.2, and its controller.

**What depends on it:** the runners; the legacy sealing keys' second
copy, until §4.6 is done; and nothing else. No name of any zone resolves
to it for an application, and no route of the new cluster reaches it.

### 3.2 The CI runners of the neighboring project

A GitHub Actions runner scale set, `kluster-runner-set`, in the
namespace `arc-runners`, registered to the neighboring project's
repository, which is private.

*   **Its declaration** is `docker/gha-runner-values.yaml` in
    kluster-code, installed with `helm upgrade --install` by hand. Its
    image is built by kluster-code's `images.yml` from
    `docker/gha-runner.Containerfile`.
*   **Its shape**: at most four runners, each a pod held to the homelab
    node, with a CPU limit of 4 and a memory limit of 6 GiB. Each pod
    runs in a user namespace of its own (`hostUsers: false`), as its
    root, with `SYS_ADMIN` and the network capabilities and an unmasked
    `/proc`, because the jobs run `podman` inside it. Each takes an
    ephemeral volume of 20 GiB from the class `local-path-scratch`, a
    dataset on the HDD pool (`nas/scratch`, 50 GiB), so that no job
    writes in bulk to the disk the legacy etcd is on.
*   **What depends on it:** every job of that project's workflows,
    each of which names the scale set in `runs-on`, and its documents,
    which name kluster-code's values file as the canon of the runners.
*   **What it ran**, read from the forge: about 3,200 minutes, some 53
    hours, of that project's jobs over the thirty days to 2026-12-25.
*   **What it depends on:** the legacy cluster's API server, the
    `local-path` provisioner, a registration credential held as a Secret
    in its namespace, and kluster-code's `images.yml` for each new
    release of the runner, which GitHub obliges a self-hosted runner to
    follow.

### 3.3 kluster-code

A public repository. Read from the forge (`gh api
repos/Aetf/kluster-code/actions/secrets`, and the files at its head):

*   **Its pipeline**: `pulumi-preview.yml` on every pull request of the
    repository, `pulumi-deploy.yml` on every push to `main`, and
    `noop-automerge.yml`, which merges a dependency update whose preview
    changes nothing. A merge is an apply. Renovate opens the pull
    requests that keep it moving with nobody at it.
*   **Its secrets**, by name: `KUBECONFIG`, the legacy cluster's admin
    credential; `PULUMI_BACKEND_URL` and `PULUMI_CONFIG_PASSPHRASE`;
    `ZEROTIER_CENTRAL_TOKEN` and `ZEROTIER_NETWORK_ID`; and
    `HAOS_DEPLOY_WEBHOOK_URL`, a webhook of Home Assistant that the
    deploy reports to.
*   **Its joins to the overlay**: each preview and deploy job authorizes
    a member of its own at Central with the token and deletes it when
    the job ends (sources-of-truth.md, row R7). The token is the
    pipeline's own since the account's tokens were replaced on
    2026-12-25: `physical` holds another, so deleting this one cuts
    nothing of this repository's. The network id is the new network's.
*   **Its state backend**: a Postgres in a `podman compose` project on
    the homelab host, `deploy/state-backend/compose.yaml`, started by the
    user unit `kluster-state-backend.service`, which yadm holds. It
    listens on the host's LAN address and its overlay address, and its
    data is the named volume `pulumi_state_data`. The unit waits for the
    overlay's interface by the pinned name.
*   **Its stack** declares resources of one provider, Kubernetes, so
    everything in its state is an object of the legacy cluster.
*   **Its images**: `images.yml` builds the runner's image and a
    database operand that 45k leaves without a consumer.

**What depends on it:** the legacy cluster's declared state, and the
runner's image. Nothing of this repository reads it.

### 3.4 The VPS

A rented machine at Vultr, the estate's one bill: 30 USD a month, all
in (the objective nodes.md opens with).

*   **Records.** `kluster.components.dns.legacy` declares its anchor,
    `archvps.hosts` in the primary zone, served direct, and
    `kluster.components.dns.base` addresses the apex of each parked zone
    at it and aliases each `www` to the anchor. No application's name
    points at it. A zone of the same Cloudflare account that this
    repository does not declare is out of the `dns` token's reach and is
    read in the console (item 1 of migration.md §4).
*   **The overlay.** `conventions.overlay.ROSTER` holds its member,
    `Aetf-Arch-VPS`, and `dns` publishes the member's `*.zt` name.
*   **What it is billed for** is the provider's to show: the instance,
    and whatever stands beside it on the account. The host's change-set
    records that the legacy volumes' directory on the VPS is a disk
    separate from its root, and nodes.md §2 records that the provider
    bills a reserved address attached or detached. Neither leaves with
    the instance.
*   **What is on its disks** is not yet listed. Of the legacy cluster's:
    the ingress; the two instances of immich's legacy database, until
    45k removes them; and the metadata store of the legacy JuiceFS
    filesystem, which is the only thing through which the chunks in that
    filesystem's bucket read back as files (§3.5). Beside those, read
    without root on 2026-12-26: the root disk has 49 GB in use, with
    personal files of the operator on it, some with no copy found on the
    NAS, and the data directories of services that ran there before
    k3s, several of which only root can list.
*   **Who dials it**: an SSH alias in yadm, by the anchor's name.

### 3.5 The data

**Retained volumes on the homelab host**, the directories under
`/mnt/storage/k8s-storage`, on the dataset `fast/storage` (57 GiB used),
listed on 2026-12-25:

*   of Wave C's applications, which that wave's retirement maps or
    deletes ([cluster/storage.md](../cluster/storage.md) §3.3):
    jellyfin's configuration and cache, shoko's configuration, immich's
    model cache and its Redis;
*   the legacy alertmanager's;
*   **the legacy Prometheus's**, the claim migration.md §3 keeps cold
    until its retention of 90 days would have aged out;
*   the volume of the retired Minecraft application, whose directory was
    last changed on 2025-09-01. The world's archive on the NAS is dated
    2025-08-10.

Beside them, `fast/etcd` holds the cluster's state, the legacy sealing
keys and every legacy Secret in it.

**On the VPS**: what §3.4 says, which the inventory of §4.4 lists in
full.

**On the NAS**, two directories no program reads: the legacy
Hentai@Home volume, 52 GB, left when the client moved, with files in
its download directory that are the operator's, and Wave A1's copy of
the legacy portal's database.

**Object stores**, each read at its public endpoint, which answers `403`
for a bucket that exists and `404` for a name nobody holds; a control
name answered `404` in the same run:

| What it held | Where | Read |
| --- | --- | --- |
| immich's legacy database, its base backups and WAL | Google Cloud Storage; the bucket kluster-code's `src/immich/index.ts` names | exists |
| the expense splitter's legacy database, the same | Google Cloud Storage; named in kluster-code's history, in the change that removed Wave A2 | exists |
| the Minecraft application's backups | Google Cloud Storage, cold line; the bucket kluster-code's `src/mc/index.ts` names | exists |
| the legacy JuiceFS filesystem's chunks: every volume it ever provisioned, the Minecraft application's backup volume among them | S3; named in kluster-code's history, in the change that removed Wave B | exists |

Both databases have an archive of their own in the databases' bucket of
the new cluster since their lands, and each successor's recovery from
the legacy store is deleted (rfc-008 §10.3, slices 32 and 41c). So no
program of either cluster reads or writes any of them.

### 3.6 The keys and the accounts

What the estate holds outside itself, each of which serves nothing once
the estate is gone. The left column is where the operator revokes it.

| Where | What |
| --- | --- |
| ZeroTier Central | kluster-code's token, and any token on the account that nothing is meant to hold; the VPS's member |
| Cloudflare | the legacy cert-manager's DNS-01 token (kluster-code's `src/base-cluster/base.ts`) |
| Google Cloud | the service-account keys the two legacy databases archive with, the access key the Minecraft backups use, and the buckets themselves. A project there also holds the mail proxy's client, which the new cluster uses, so no project goes unread |
| AWS | the access key the legacy JuiceFS filesystem wrote its bucket with, and its user |
| GitHub | kluster-code's secrets; the runners' registration credential, once the row of `conventions.sealed` holds its successor |
| Home Assistant | the automations behind the webhook kluster-code's deploy reports to and the one the legacy alertmanager posted to, and a dashboard card for kluster-code. The new cluster posts to an automation of its own |
| Vultr | the instance, and every billed item beside it |
| The workstations | the legacy kubeconfig, which yadm holds encrypted and the host's environment names as `KUBECONFIG`; the kluster-code checkout and its passphrase |

Three ported values are logins an outside account issued, and the new
cluster uses them: the mail relay's, the mail proxy's client, and the
Hentai@Home client's (credentials.md §2.2). They stay.

### 3.7 The trackers, and the host's own pieces

*   **kluster-code** retires whole (§4.7).
*   **yadm, with the aconfmgr configuration it holds**, read with
    `yadm grep` over its tracked files, for the cluster's names (`k3s`,
    `rancher`, `flannel`, `kluster-code`, `local-path`, the legacy
    datasets and directories): the `k3s`
    role (`roles/k8s.bash`: the package, `kubectl`, the unit); in the
    host's file, `/etc/rancher/k3s/config.yaml`, the unit's drop-in, the
    `tmpfiles` line that pins the overlay interface's name, the script
    and unit that put back the legacy pod routes, and the paragraphs
    that describe `fast/etcd` and `fast/storage`; in the `nas` role, the
    `nas/scratch` dataset; the `kluster-state-backend` unit; the legacy
    kubeconfig and the `KUBECONFIG` that names it; the check of the
    legacy Hentai@Home client, whose timer is disabled; the
    host's unattended intake of downloads, which asks the legacy media
    server's pod; the CA
    certificates of the legacy cluster that the host's jobs pin
    (credentials.md §5.4 records the gap); and mail filters for the legacy
    alerts.
*   **Home Assistant's configuration**, a repository of its own, holds
    the automations and the card of §3.6.
*   **homelab-ops** holds one piece, `bin/check-hath`, which runs
    `kubectl` against the legacy client.
*   **homelab-containers** holds none. The same pattern, with `legacy`
    in its alternation, fired there on lines of a host's stock
    configuration that use that word and on nothing of the cluster, so
    it read the tree; and its device-push recipe is gone since
    2026-12-04.
*   **The DNSControl repository** is archived, with its pointer commit
    (sources-of-truth.md, note N1).
*   **gw-config** is deleted (sources-of-truth.md, note N3).

### 3.8 In this repository

What exists here only because the legacy estate does:

*   `kluster.components.dns.legacy`, the parked zones' web origin in
    `base`, and `conventions.routes.Held` with its relation tests;
*   the VPS's entry in `conventions.overlay.ROSTER`;
*   the ported ciphertexts in `Pulumi.apps.yaml`, those of the Secrets
    (`authelia`, `authelia-config`, `emailproxy`, `exim`, `hath`,
    `immich`, `immich-config`, `matrix`, `splitpro-auth`), and the kind
    that declares them, `kluster.lib.k8s.PortedSecret`, with the
    namespace-wide scope that is the default of `sealed_secret` for them;
*   the carry of the legacy sealing keys: `drill rebuild`'s
    `--legacy-context`, the branch of `credentials derived sealing-key
    restore` that leaves an earlier key alone, and the branch of
    `sealing-key check` that lists a ported ciphertext apart and does
    not open it;
*   the `record` commands' printed pipes from the legacy cluster
    (`kluster.scripts.credentials.devices.LEGACY_KUBECTL`);
*   the sizing basis `kluster.lib.k8s.Legacy` and `LegacyNode`, whose
    last instances each wave's soak replaces with what it measured
    (migration.md §0 rule 7);
*   the worker's declared size, and the prose that gives the host what
    the legacy cluster releases;
*   sources-of-truth.md, migration.md, and every sentence elsewhere that
    says "until Wave F", "the legacy cluster" in the present tense, or
    names kluster-code as a thing that acts.

--------------------------------------------------------------------------------

## 4. The decisions

### 4.1 The legacy cluster is removed as machines, not as a program

**Nothing runs `pulumi destroy` on kluster-code's stack.** Every
resource in its state is an object of the legacy cluster (§3.3), so
stopping the cluster removes every one of them, and destroying its state
removes them for good. A destroy would ask an API server that is about
to be deleted to delete what is going with it, through a pipeline that
has to stay able to write the cluster while it is dismantled. What the
estate holds outside the cluster was never in that state, and §4.4, §4.7
and §4.8 take each by name.

So kluster-code's pipeline is cut **first** (§4.7), since a cluster that
is being taken apart has no writer, and the state backend's content,
which then describes nothing, is deleted with the cluster and not
exported (§4.4).

### 4.2 The order

Each step is placed by what it takes away for good and what it frees,
and waits for what its row says and nothing else. The numbers are the
order in which the steps can begin, not a queue. "Wave C's gate" is the
gate its soak passes before that wave is retired (migration.md §0
rule 6): until then that wave's way back is a revert that needs `Held`, the
legacy module of `dns` and the files of immich's land as they are, so
nothing that rewrites those starts earlier.

| Step | What | By | Takes away for good | Frees | Waits for |
| --- | --- | --- | --- | --- | --- |
| 1 | **The inventory**: both of the VPS's disks, the top directories of the JuiceFS filesystem, the host's legacy directories and the NAS's two (§3.5) are listed, each entry is ruled on, and what is wanted is copied to the NAS and read there (§4.4) | the operator, as root, from commands a session prepares | nothing | every later ruling on that data | nothing |
| 2 | The kept data is copied to the NAS and read there: the Minecraft volume, and the legacy Prometheus's claim (§4.4) | a sitting with the operator | nothing | the stores' deletion; the legacy datasets | nothing for the volume; Wave C's gate for the claim |
| 3 | The worker's window: its memory, its system disk and its pool disk's growth, in one run (§4.9) | a session; the operator approves the plan, and raises the dataset's reservation on the host | nothing | room on the worker for the runners | the reading of §4.5, for the CPU count and what the machine configuration takes; no wave's soak under way |
| 4 | The runners are an application of the new cluster: read, built, moved (§4.5) | sessions; the neighboring project agrees | nothing | the homelab node of its one tenant | for the reading, Wave C's gate or a place among that soak's recorded peaks; step 3 for the move |
| 5 | The ported ciphertexts are sealed again under the cluster's own key, and the legacy keys leave the new cluster (§4.6) | a session, and the dispatcher's sitting | the new cluster's opening of a ciphertext from before the change | the ported kind, the carry at a rebuild | Wave C's gate |
| 6 | The VPS's records are deleted: its anchor, the parked zones' web origin (§4.8) | a session | nothing: a record is declared again while the machine stands | `legacy` and `Held` | Wave C's gate |
| 7 | The stores are deleted, each with its keys (§4.4) | **the operator** | the last copy of what a deleted store held | the accounts' keys | step 2's archive of the Minecraft data, read; step 1's listing, for the JuiceFS store; for a legacy database's archive, its application's retirement |
| 8 | kluster-code's pipeline is cut: its preview, deploy and automerge workflows, its secrets, its token at Central (§4.7) | a session; the operator at the forge and Central | changing the legacy cluster by a merge | the trust threat-model.md §2.9 extends; the legacy state backend, which stops | rfc-008's slices 45 and 45k deployed, its last two merges |
| 9 | **The VPS is cancelled** (§4.8) | **the operator** | **its address, and its disks** | the bill; the VPS's member | steps 1, 6 and 8, and of step 7 the JuiceFS store |
| 10 | The legacy cluster stops on the homelab host, and is held stopped for seven days | a session prepares; the operator applies | nothing: one command starts it again on its state | the host's memory and CPU | step 4 moved; step 5 read; step 8; the sweep for consumers, each hit fixed |
| 11 | **The legacy state is destroyed**: the two datasets, k3s's directories, the state backend's volume (§4.3) | **the operator** | **the legacy cluster: its state, its keys, its volumes** | the PM983 but for the worker's dataset | the hold of step 10; steps 1 and 2 read |
| 12 | The host's removal commits are applied, what still serves nothing is revoked, the NAS's two directories go as the inventory ruled, kluster-code is archived (§4.7) | a session prepares; the operator applies, revokes, deletes and archives | what the inventory ruled as not wanted on the NAS | the host's change-set of the `k3s` role | step 11 |
| 13 | The program and its documents name one cluster, and the transition's documents end (§4.11) | sessions | nothing | two documents | everything above, and the last wave's retirement |

**Wave D holds back two steps and no more.** That wave moves two units
of the homelab host, which the legacy cluster never ran, and nothing
here touches its way back. Step 3 stays out of its soak, as out of any
wave's, and step 13 waits for its retirement, for the last row of
sources-of-truth.md.

**What "stopped" means at step 10.** `k3s.service` has
`KillMode=process`, so stopping the unit leaves every pod running under
its `containerd-shim`: the unit reads as gone, the memory is not freed,
and whatever dials a pod is still answered. The stop is the unit
disabled and stopped, the package's `k3s-killall`, and no
`containerd-shim` left, on the host and, ahead of step 9, on the VPS.

**The sweep for consumers comes before the stop, and the hold is its
second look.** A job that runs on an event shows nothing by failing: the
host's unattended intake of downloads asked the legacy media server's
pod, and nothing failed, because no download had come. So §4.10's sweep
of the trackers runs first, with Home Assistant's configuration and the
workstation's scripts among its places, and each hit is fixed. A hold
of seven days then covers the timers the trackers hold, which fire daily or
weekly; the two monthly ones scrub the pools and dial nothing.

**Why step 8 comes before steps 9 and 10.** kluster-code deploys on
every merge, and Renovate with the automerge workflow merges with nobody
present (§3.3). A deploy against a cluster that has lost a node, or
whose server is stopped, fails and alerts for as long as the pipeline
exists.

**The protocol holds a builder's claim on this milestone until the
design has passed and the review of the milestone before it has closed**
(dispatch.md §3.1). A slice dispatched ahead of that is dispatched on
the operator's word, which the claim records.

### 4.3 The two steps that cannot be undone

Every step of §4.2 but two is undone by declaring the thing again,
starting it again, or reverting a merge. The two are the operator's own.

**Step 9, the VPS's cancellation.** The provider hands the address to
another customer, and deletes the disks. Before it:

1.  rfc-008's slice 45k has deployed, so immich's legacy database, Wave
    C's way back, is gone from the VPS by a decision already taken;
2.  the inventory of both disks is on its issue, the sizes of its
    entries add up to what `df` reports in use on each disk, and each
    entry is marked as copied and read on the NAS, or as not wanted in
    the operator's own words;
3.  no zone holds a record of the address, read from the zones
    themselves (item 1 of migration.md §4), and the zones this
    repository does not declare are read in the console;
4.  the JuiceFS store is ruled on and, where it goes, deleted: its
    metadata is on the VPS's disk, and after the cancellation the
    bucket's chunks are bytes nobody can read as files;
5.  the pipeline is cut, the node is stopped as §4.2 has it, and, while
    the runners are still on the legacy cluster, a run of each of their
    workflows has passed without it;
6.  the member's entry has left the roster, which is the last of these:
    it takes the name the machine is reached by.

**Step 11, the destruction of the legacy state, is the point after
which there is no way back.** Before it the legacy cluster exists,
stopped: its etcd, its Secrets, its sealing keys, its volumes. After it
nothing of it does. Before it:

1.  the sweep found nothing left to fix, and the hold of step 10 has passed
    with nothing found, or with each thing found fixed;
2.  no ciphertext on `main` opens under a legacy key alone, and the new
    cluster holds none of those keys (§4.6);
3.  the kept data is on the NAS and read there, and the inventory's
    entries for the host are ruled on (§4.4);
4.  nothing is mounted under a directory that goes, as `findmnt` reads
    it on the host: the legacy cluster had volumes over live directories
    of the NAS, the photo library's among them, and a bind mount left
    under the kubelet's directory would delete through it;
5.  the VPS is cancelled, or its node is stopped, so the state that is
    destroyed is the whole cluster's.

**New rule: data that nothing makes again is deleted, where no other
copy of it is left, by the operator's own hand, and so is a key that
alone opens such data.** A session prepares the command, takes the
reading before it and the one after it, and records all three. A
deletion by a merge is one too, and waits for the operator's word. A
cache, a build product, and a value that its console or its command
issues again are none of these. The rule is the protocol's: it lands in
[framework/dispatch.md](../framework/dispatch.md) §1.3, beside
storage.md §3.3's rule that what holds data is given up by a person's
delete, and with the first slice that deletes (§8, slice 3), so that no
deletion here runs ahead of it.

### 4.4 The data: what is kept, where, and until when

**What is on the VPS's disks is ruled on by a list, not by this
document.** A read without root found more than the legacy cluster's
own: personal files of the operator, some with no copy found on the NAS,
and the data directories of services that ran there before k3s. Step 1
lists both disks as root, with the JuiceFS filesystem's top
directories, which only its metadata on the VPS can list, the host's
legacy directories and the NAS's two (§3.5), and the operator says of each entry whether it is
copied out or kept. The operator's photographs on the VPS are copied to
the NAS first, ahead of the rest of the list, for the photo library to
take later.

**A copy is read before its source goes**: a directory by the count and
total size of its files on both sides, an archive by a listing of the
whole of it. Each prints a figure that is compared, so neither passes on
silence.

| Data | Ruling | Where, and until when |
| --- | --- | --- |
| The operator's own files on the VPS, and what predates k3s there | by the inventory, entry by entry | the NAS, for what is wanted; the rest goes with step 9 |
| The legacy Prometheus's claim | kept | copied to the NAS's archive at step 2; deleted by the operator once its newest sample is 97 days old, the retention and the week a block can outlast it (migration.md §2.1), a date read off the newest block at the copy |
| The retired Minecraft application's volume | kept | archived to the NAS at step 2, beside the world's archive of 2025-08-10, and read back: the directory changed after that archive was taken |
| That application's two backup sets, in its bucket and in the JuiceFS store | not kept | archived and read first, then deleted at step 7, by the operator or on the operator's word |
| The legacy databases' archives | not kept | step 7, each once its application's retirement is recorded: the successor archives to the databases' bucket since its land and passes its drill there |
| The rest of the JuiceFS store, with its metadata | by the inventory's listing of its top directories; proposed as not kept | step 7, ahead of step 9. It held every volume the legacy cluster provisioned on that class; the replica was emptied at its wave, and the files that were wanted were copied at theirs (migration.md §3) |
| The legacy Hentai@Home volume, a directory on the NAS | by the inventory, entry by entry; proposed as not wanted | step 12, by the operator. It holds the old cache, which the client keeps on its own volume since its move, and files in its download directory that are the operator's |
| Wave A1's copy of the legacy portal's database, on the NAS | by the inventory; proposed as not wanted | step 12, by the operator. It holds an earlier state of the users and their second factors |
| The legacy alertmanager's volume, and what Wave C's retirement leaves of its applications' | not kept | step 11 (storage.md §3.3) |
| The legacy cluster's etcd, with its Secrets and sealing keys | not kept | step 11: it is what the retirement exists to destroy |
| kluster-code's Pulumi state | not kept | step 11: it describes objects of a cluster that no longer exists. What the cluster was is the repository, which stays, archived |

### 4.5 The runners are an application of the new cluster

**The neighboring project's CI runs on the worker, as an ordinary
application.** Its repository is the operator's own and its CI is
trusted, so its jobs are a workload like any other here and not a tenant
held apart. The runners are built to the contract of workloads.md: a
pin, limits, alerts, and a row wherever a census asks for one.

**What that trust rests on** is stated in threat-model.md §2, with the
runners. A job is started by whoever may write to the repository, and by
nobody else: it is private, and its settings run no workflow of a fork.
Today that is every account with write access to it, and its dependency
bot. A job runs the branch and what the branch names, its dependencies
and its actions. The trust is read again if the repository becomes
public or runs a fork's workflows.

**What the trust accepts**: a job that breaks out of its pod reaches
every claim on the worker, and the NAS export, which the host gives the
worker read-write.

**What the runners need that other applications do not**, each stated
once, at the component's declaration:

1.  **What a job may do to build images.** A job runs `podman` inside
    its pod, so the pod is root in a user namespace of its own, with
    `SYS_ADMIN`, the network capabilities and an unmasked `/proc`
    (§3.2). The runners' namespace is the one whose pod security admits
    that, and the worker's machine configuration admits a pod in a user
    namespace.

    > **Updated:** 2026-12-31. The pod names a seccomp profile of this
    > repository's as well, which the worker holds. The runtime's default
    > closes `pivot_root` to every container as an operation of the node's
    > root, which it is not for a job, whose root is of its own user
    > namespace and moves its own mounts alone, and a sandbox inside a job
    > has no other way to its root.
    > [physical.md](../declarative/physical.md) §2 has the profile.

2.  **The class of the controller's definitions.** They are
    cluster-scoped, so the controller and its definitions are
    `k8s-base`'s, and the scale set is a component of `apps`
    (workloads.md §1).
3.  **Its memory and CPU beside the others'.** The runners' limits come
    to 24 GiB, inside the worker's 64 (§4.9), and the worker's CPU count
    is set with them in mind.

    > **Updated:** 2026-12-31. Two runners run at once, whose limits come to
    > 12 GiB, because the pool has no room for the scratch of a third (item
    > 4). Each requests 500m of CPU in place of 2, so that on a full worker
    > the household's pods come first.
    > [cluster/nodes.md](../cluster/nodes.md) §4.2 has the shares.

4.  **Scratch.** A job's bulk writes go to an ephemeral volume of the
    pool disk's class, in place of `local-path-scratch`: 20 GiB a
    runner, 80 GiB with every runner at work. The pool counts such a
    volume at its declared size and admits no more than it holds
    (storage.md §2, §3.4), so the pool disk grows by that much (§4.9).

    > **Updated:** 2026-12-31. A runner has 40 GiB, because the project's
    > integration job filled 20 before its build was done: the legacy
    > class held no job to its size, and stood on a compressed dataset. Two
    > run at once, so it is 80 GiB still, which the pool was grown for.
    > [declarative/workloads.md](../declarative/workloads.md) §4 states it.

5.  **The image and the credential.** The runner's image is built by
    this repository's image workflow, and the registration credential
    is a row of `conventions.sealed`.

**What the neighboring project agrees to**, since its repository is not
this one:

*   the label its workflows and its linter's configuration name, unless
    the new set keeps the name;
*   the runners' shape, since its timeouts are derived from measurements
    on today's;
*   the registration credential on its repository;
*   a quiet moment for the move;
*   its documents naming the new canon of its runners.

**One reading comes before the build** (§8, slice 4). A pod of the
runner's shape is started on the worker and builds the neighboring
project's image there. It says whether the machine configuration admits
the pod as it stands or what it has to gain, what the worker's CPU count
is with the runners at their limits, and what a job's writes do to a
claim's latency on the pool disk, which the databases are on. The first
two ride the window of §4.9. The pod builds on the disk a wave's soak is
read on, so the reading waits for Wave C's gate, or is recorded on that
wave's issue as a peak the gate leaves out (migration.md §0 rule 6), and
the pod and its namespace are deleted once it is taken.

**Considered, and not taken:**

*   **a machine of its own under libvirt**: a second domain, disk and
    node to declare, upgrade and size, for a confinement the trust does
    not ask for;
*   **GitHub's hosted runners**: a bill, some 19 USD for the thirty days
    to 2026-12-25 and some 100 USD for the busiest month on record, for
    work the worker has room for;
*   **units on the host**: without a cluster the scale set has no
    controller, so the registration and the restart would be a loop
    written here;
*   **a k3s kept for the runners alone**: it keeps what the retirement
    removes.

### 4.6 The sealing key

**The cluster's key is its own already.** `credentials` seals every
value it seals to the key the escrow holds as `sealing/key`
(credentials.md §3). Only a ciphertext ported from the legacy cluster
opens under a legacy key, which the cluster holds because it was carried
there (item 5 of migration.md §1). So migration.md's "re-sealed against
a freshly generated key" has no key to generate.

**Each ported Secret becomes a row of `conventions.sealed`**, sealed
strict by a `record` command of its own, as the carried values
already are (workloads.md §5). The pipe that command prints reads the
Secret from the **new** cluster, where the controller opened it from the
ported ciphertext. Its name, its namespace and its data keys do not
change, so no reference moves and no workload restarts.

**The ported kind is then deleted**: `kluster.lib.k8s.PortedSecret`,
the namespace-wide scope that was its default, the listing apart in
`sealing-key check`, and the census's allowance for a ciphertext no row
names. A sealed value is then a census row, or it does not load
(rfc-007 §6.2).

**It is one pull request**, whose last commit is the stack file the
`record` commands wrote. The reading that its deploy changed nothing is
the digest of each Secret's data, before the merge and after the deploy.

**The legacy keys then leave the new cluster**, in the dispatcher's
sitting: each key Secret in the controller's namespace whose certificate
is not an escrowed generation's is deleted, the controller is restarted,
and `sealing-key check` opens every ciphertext on `main` under an
escrowed generation. The carry goes with them: `drill rebuild`'s
`--legacy-context` (operations.md §3.5, step 8), and the branch of
`sealing-key restore` that leaves an earlier key alone.

**This comes before step 11**, so that the legacy cluster is the keys'
second copy until the new ciphertexts are read as opening.

**The keys outlive both by the snapshots.** The new cluster's etcd holds
the carried keys until that sitting, and its hourly snapshots stay in
the backup bucket, encrypted, for 44 days after each is taken
(storage.md §4). Finding M5 of security-audit.md is recorded closed on
the date 44 days after the sitting, when the last snapshot that holds a
legacy key is purged, and not before.

**No value is changed.** The ported ciphertexts stay in the public
history of this repository and of kluster-code, and a holder of a
legacy key reads from them the values the legacy cluster had. After that date the installation
holds no such key, and no actor of threat-model.md §2 is known to. Where
the operator wants a value changed, its row's command changes it
(credentials.md §2.2 says what each class costs to replace).

### 4.7 kluster-code's end

1.  **Its last two merges are the migration's**: rfc-008's slices 45 and
    45k.
2.  **The pipeline is cut by a commit to the repository**, as the
    DNSControl repository's was: the preview, deploy and automerge
    workflows are deleted, with Renovate's configuration. `images.yml`
    and the runner's build files stay until the image has another home,
    and need no secret.
3.  **Its secrets are deleted**, read from the forge's own list.
4.  **Its token is deleted at Central**, and the account's token list is
    read for any other that nothing is meant to hold: a Central token
    can mint more (credentials.md §3).
5.  **The legacy state backend stops**: its unit is disabled by a commit
    to yadm. Its volume goes at step 11.
6.  **The repository is archived** at step 12, once the runner's build
    has left it. It stays public, as the record of what the legacy
    cluster was.

threat-model.md §2.9's entry for kluster-code's CI, and row R7's
arrangement for its self-authorized members, are true until item 4 and
are deleted by the slice that follows it.

### 4.8 The VPS's end

**The records go once Wave C's gate has passed** (step 6). The anchor
serves an SSH alias, which dials the member's overlay name instead. The
parked zones' apex and `www` are answered by the legacy ingress's
catch-all, with nothing behind it, and dns.md §2 already has them
deleted rather than repointed. With the last record gone,
`kluster.components.dns.legacy` is deleted, and `conventions.routes.Held`
and its relation tests with it (rfc-008 §3.3).

**The node stops before the machine goes**, as §4.2 defines stopped, and
the legacy cluster is read as serving the runners without it. Its roster
entry leaves `conventions.overlay.ROSTER` last, since the overlay's name
is how the machine is reached for the inventory and the stop.

**The cancellation is of the account's items, not of the instance.**
What the provider bills is read on its page before and after: the
instance, a block volume, a reserved address, a snapshot or a backup,
each of which outlives an instance destroyed alone. Before the provider
is told, the zones are read once more, with the machine's IPv6 address
added to the pattern.

### 4.9 What the homelab host gives the worker, and what stays the host's

**The worker takes what the legacy cluster held, and nothing the legacy
cluster releases stays with the host.** That reverses nodes.md §4.2, by
the operator's direction of 2026-12-13 that nearly all the host's memory
goes to the worker once the legacy cluster retires.

| Resource | The worker's | The host's |
| --- | --- | --- |
| Memory | its declared size, locked whole while it runs, since its domain holds a PCI device (nodes.md §4.1) | the rest: Home Assistant's machine, the host's services, the operator's builds and test runs, and the ZFS cache, which is what gives way |
| CPU | 16 virtual CPUs, unpinned; the count is read again with the runners (§4.5) | all 24 threads, shared |
| The PM983's pool, `fast` | the dataset `fast/kluster`, reserved at the length of both its disks and 1 % | what that reservation leaves |
| The root disk | nothing | the host's system, and Home Assistant's image |
| The HDD pool, `nas` | what the host exports to it (homelab-host.md §5) | the NAS role, and the build datasets |
| The GPUs | the Arc A380, by VFIO | the A380's audio function, and the UHD 770 once 45k removes the legacy plugin |

**Memory.** The worker's memory is locked, so each GiB it is given
leaves the host for good. Of the host's 125 GiB, Home Assistant's
machine and the host's services take about 10 (nodes.md §4.2), and the
ZFS cache gives way to a floor of 4. A heavy command of the gate is
bounded at 11 GiB (`kluster.scripts.gate_run.HEAVY_GIB`), and two run at
once.

> **Updated:** 2026-12-30. The gate no longer runs two heavy commands at
> once. One starts while the memory left covers what it and those that run
> may take, and 4 GiB beside them
> ([framework/testing.md](../framework/testing.md) §1).

> **Updated:** 2026-12-31. The heavy commands share a quarter of the host's
> memory, 30 GiB, of which a type check takes 10.5 and a whole suite 7
> (`kluster.scripts.room`, [framework/testing.md](../framework/testing.md) §1).

| The worker at | Left for builds | What that is |
| --- | --- | --- |
| **64 GiB** | 47 GiB | two heavy commands whole, and 25 GiB for other builds. With the two alone the cache still holds 29 of its 32 |
| 80 GiB | 31 GiB | a second heavy command starts only while the first holds under 9 GiB and little else builds |
| 96 GiB | 15 GiB | one heavy command at a time, and 4 GiB for every other build |

> **Updated:** 2026-12-30. At their bound, 47 GiB holds three heavy
> commands, 31 two and 15 one, less what other builds hold when one is to
> start. The choice of 64 GiB stands.

> **Updated:** 2026-12-31. Two type checks and a whole suite run at once at
> most, in 28 GiB, and leave 19 of the 47 and 3 of the 31 to other builds. Of
> the 15 they would find room for one type check or two suites. The choice of
> 64 GiB stands.

**The worker runs at 64 GiB.** The applications come to 25 GiB with
every peak at once and two of them at their limits (nodes.md §4.2), and
the runners to 24 GiB at theirs, which leaves 15 GiB to spare. Beyond it
each row takes from the operator's own work on the host and gives the
worker memory that no workload has asked for, and migration.md §0 rule 7
sizes a workload from evidence.

> **Updated:** 2026-12-31. Two runners run at once and come to 12 GiB, which
> leaves 27 to spare (§4.5, [cluster/nodes.md](../cluster/nodes.md) §4.2).

**The system disk moves to `fast`, in the same window.** It becomes a second volume of the
pool disk's libvirt pool, in the same dataset, whose reservation grows
to both disks' length and 1 %, raised before the volume is made
(homelab-host.md §1). It is a file, as the pool disk is and for its
reason. The pool has the room today: 860 GiB, of which 221 are reserved
and 57 used. The worker then writes nothing to the root disk, a
DRAM-less drive every writer on the host shares; the host prepares one
pool for the worker; and `conventions.homelab.HOMELAB_STORAGE_DIR` goes,
with the sentences of homelab-host.md §1 about a virtual disk on btrfs.
It costs a rebuild of the worker in place of a restart (operations.md
§3.2): the images are pulled again and the `emptyDir`s start empty. The
claims are on the pool disk and stay.

**The pool disk grows in the same window, from 210 to 260 GiB.** It
is planned to hold 171 GiB, which the declaration of
`conventions.homelab.HOMELAB_POOL_DISK_GIB` lists, and the runners'
scratch asks 80 more (§4.5). The reservation is raised
first, for both disks at their new lengths and 1 %, then the file, then
the constant (homelab-host.md §1).

**The window is step 3, ahead of the runners' move, and one run.** A
rebuild replaces the domain anyway, so the memory's change is merged
ahead of it and arrives in the same run, and the worker's workloads stop
once. Nothing of the legacy cluster has to go first: with Wave C's
applications stopped and no job running it holds 3.8 GiB on the host
(read 2026-12-25), and at 64 GiB the host keeps 61. The window stays out
of a wave's soak, whose readings a restart of the worker would break.

### 4.10 How each piece is read as gone

A reading of "gone" passes when it prints nothing, which a failed read
prints too. So each one either prints something that has to be there, in
the same command, or is taken once before the step, where it has to show
the thing (style/README.md, "Comments and docs"). The baseline is
recorded on the slice's issue when it is taken.

| Piece | Read as gone by | Its control |
| --- | --- | --- |
| The VPS's records | the command of item 1 of migration.md §4: every zone has its line, and each line counts 0 | taken before the last deletion, it names the records still to go |
| The VPS's member and name | Central's member list against the roster (sources-of-truth.md §4, Z3 against Z4), and a query for the member's `*.zt` name at the zone's own server | the list prints every member that stays; the same query for the homelab host's name answers |
| The VPS | the provider's page for the account lists no billed item | the same page, read before, lists them; the next invoice confirms |
| kluster-code's pipeline | the forge's list of its workflows and of its secrets, and `archived` on the repository | the secrets' list named each secret of §3.3 on 2026-12-25, and a call that fails exits non-zero |
| kluster-code's token | the account's token list at Central names only what is meant to exist | `physical`'s token is on it, and a `physical` preview authenticates after the deletion |
| The ported ciphertexts | `credentials derived sealing-key check` opens every ciphertext under an escrowed generation and lists none apart | run before the change, it lists each ported ciphertext apart |
| The legacy keys in the new cluster | each key Secret in the controller's namespace carries the certificate of an escrowed generation | the listing is never empty: the cluster's own key is in it |
| The legacy cluster, stopped | no `k3s` unit active or enabled, no `containerd-shim` process, no CNI bridge | each list is asked for one thing that stays in the same command: the overlay daemon's unit, the worker's `qemu` process, the overlay's interface |
| The legacy state | the mounts: neither legacy dataset, and nothing under a directory that went | `fast/kluster` prints in the same listing |
| The stores | each bucket's public endpoint answers `404` | it answered `403` on 2026-12-25, and a control name `404` (§3.5). A free name can be taken by a stranger, so the reading is taken at the deletion, beside the console's |
| The trackers, and whatever dials the cluster | group S of sources-of-truth.md §4, over yadm, homelab-ops, Home Assistant's configuration and the workstation's scripts, with the cluster's names for its pattern: `k3s`, `rancher`, `flannel`, `kluster-code`, the pinned interface's name, the legacy kubeconfig's path | each command runs twice, as that group has it: at a revision from before the removal, where it must print, and at the head |
| This repository | a sweep for the claim, by its nouns (style/README.md, "A sweep looks for the claim, not the identifier"): the legacy cluster, kluster-code, the VPS, Wave F | the pattern fires on today's tree. A hit is a finding where it speaks of this installation's former cluster, which three other uses of the word do not: OCI's metadata service, the portal's endpoint of that name, and ZeroTier's API |
| The worker's size and disk | the node's capacity as the API server reports it, and the system disk's file in the pool's directory on `fast` | both are values, compared with the declaration |
| The transition's documents | the gate: `tests/test_docs_sections.py` fails on a citation of a section that no longer exists | a citation left behind is the failing case |

Two readings are the consoles' alone, and the operator's: the zones
this repository does not declare, and each account of §3.6.

### 4.11 The transition's documents end

**sources-of-truth.md and migration.md are deleted by the last slice.**
The first says so of itself. The second is the plan of a move that is
over, in the directory that owns the design of what is built
(style/README.md, "Docs layer like the code"); what the move decided and
why is rfc-008 and this document.

A document that retires holds only what retires with it, so what each
holds that is used again moves first:

| What outlives the transition | From | To |
| --- | --- | --- |
| The readings of the estate against its declaration | sources-of-truth.md §4, groups B, C, G, U, Z, H and O, less the commands that read kluster-code | [operations.md](../operations.md), a section of its own |
| The DKIM key read in each place that holds it | sources-of-truth.md §4, group X, less the legacy Secret | declarative/dns.md, beside the mail records |
| The retirement of a thing that is replaced, and its sweep | migration.md §0 rule 3; sources-of-truth.md §4, group S | operations.md, the same section |
| The gate on the workloads' objectives, and the moved applications' logs | migration.md §0 rule 6 | operations.md §8.6 and §8.7, which then also state what each bounds |
| Every workload sized from evidence | migration.md §0 rule 7 | declarative/workloads.md §1 |
| A component merged unwired, and wired by the merge that deploys it | migration.md §0 rule 1; sources-of-truth.md §3 | declarative/workloads.md §1 |

What dies with them: the interim rule and its table; the waves; the
data movement; the import of the legacy series; land, verify and cut
against a name another estate holds; and the rule of AGENTS.md, under
"Working beside other agents", that sends a change to a legacy tracker
first.

**rfc-008's body is not edited.** Its header names migration.md as where
the plan lives, so the slice that deletes the file writes a dated note
under that passage (rfc.md §5.3), and corrects rfc-008's row of the
index.

--------------------------------------------------------------------------------

## 5. What is already conformant

*   **The overlay.** Both legacy nodes are on the new network, the host
    keeps the interface name the legacy cluster reads by a line its
    change-set already marks as going with k3s, and kluster-code's token
    is its own. No pod route of the legacy cluster stands at Central
    (`conventions.overlay`).
*   **The carried values.** The mail relay's DKIM key and Grafana's
    client are rows of `conventions.sealed`, sealed to the cluster's own
    key, and need nothing at this retirement.

--------------------------------------------------------------------------------

## 6. What does not propagate

*   **From migration.md §0 rule 5 and item 4 of its §4, and from
    security-audit.md M5, a freshly generated key that everything is
    sealed to again.** The cluster's own key is that key (§4.6).
*   **From nodes.md §4.2, item 2 of migration.md §4, and
    homelab-host.md §1, the worker at its size and the freed memory and
    disk with the host.** Reversed by the operator's direction (§4.9).
*   **From item 3 of migration.md §4, the legacy state backend stopping
    last.** It stops when the pipeline is cut (§4.7).
*   **From the retirement's checklist, kluster-code's stacks taken
    down, with their state kept.** Nothing is destroyed through the
    program, and no state is kept (§4.1, §4.4).
*   **From migration.md §3, the legacy Prometheus's claim kept where it
    is.** It is copied to the NAS, so that its dataset can go (§4.4).
*   **From rfc-008 §5.9's calendar, the VPS cancelled the day
    Hentai@Home's soak ends.** Its cancellation has the conditions of
    §4.3.
*   **From sources-of-truth.md's opening, its deletion by the pull
    request of the last flip.** The file outlives that flip by the slice
    that gives its readings a home (§4.11).
*   **Weighed and not taken: every ported value drawn again** (§4.6);
    **the legacy databases' archives kept for a retention period**,
    which nothing would restore from (§4.4); and **the gate moved into
    the cluster**, which would put the operator's own work under the
    cluster it builds (§4.9).

--------------------------------------------------------------------------------

## 7. The documents this content lands in

| Document | What lands there |
| --- | --- |
| [framework/dispatch.md](../framework/dispatch.md) | dispatch.md §1.3: the rule on data that nothing makes again, from §4.3 |
| [cluster/nodes.md](../cluster/nodes.md) | nodes.md §4.1: `fast` as the worker's dataset and the host's remainder, the legacy state backend's row gone, the iGPU the host's. nodes.md §4.2: the worker's size, what the host keeps, and the system disk on `fast`, from §4.9 |
| [physical/homelab-host.md](../physical/homelab-host.md) | homelab-host.md §1: both of the worker's disks in one dataset. homelab-host.md §3: the iGPU. homelab-host.md §4: the host's preparation without the legacy datasets, from §4.9 |
| [declarative/physical.md](../declarative/physical.md) | physical.md §3: the system disk as a volume of the pool on `fast`, and the pool disk's length. physical.md §2: what the machine configuration gains for a pod in a user namespace, where the reading asks it, from §4.5 and §4.9 |
| [credentials.md](../credentials.md) | credentials.md §2.2 and §3: a formerly ported value as a census row of its class, and the legacy sealing key's row gone. credentials.md §4: the `record` commands, reading the cluster's own Secret. credentials.md §4.4: one kubeconfig. credentials.md §5.4: the legacy CA's row gone, from §4.6 and §4.7 |
| [declarative/cluster-infra.md](../declarative/cluster-infra.md) | cluster-infra.md §1: the runners' controller among what `k8s-base` installs, from §4.5. cluster-infra.md §1.1: a ported ciphertext is a row, from §4.6 |
| [declarative/workloads.md](../declarative/workloads.md) | workloads.md §5: no ciphertext is ported, from §4.6. workloads.md §1: sizing from evidence, and a component merged unwired, from §4.11. workloads.md §4: the runners, from §4.5 |
| [operations.md](../operations.md) | operations.md §3.5: step 8 without the carry, from §4.6. A section for the readings of the estate and for the retirement of a replaced thing, and operations.md §8.6 and §8.7 with the bounds each reads, from §4.11 |
| [threat-model.md](../threat-model.md) | threat-model.md §2.9 and §4: kluster-code's CI and its token gone, from §4.7. threat-model.md §2: a trusted repository's jobs run on the worker, and what that trust rests on, from §4.5 |
| [cluster/security-audit.md](../cluster/security-audit.md) | M5 as closed, on its date and by what, from §4.6 |
| [declarative/dns.md](../declarative/dns.md) | dns.md §2 and §6: no record of the VPS and no module of legacy records. dns.md §5: a route row without `Held`. The DKIM reading, from §4.8 and §4.11 |
| [physical/gateway.md](../physical/gateway.md) | gateway.md §2: the roster without the VPS, and no member that authorizes itself, from §4.7 and §4.8 |
| [framework/ci.md](../framework/ci.md) | ci.md §1: no legacy backend. ci.md §3: the citations of migration.md. ci.md §4: the runner's image, from §4.5 and §4.11 |
| [cluster/storage.md](../cluster/storage.md), [cluster/architecture.md](../cluster/architecture.md), [physical/state-backend.md](../physical/state-backend.md) | the retained-volume census as finished, and each citation of the two documents that go, from §4.4 and §4.11 |
| AGENTS.md | "Working beside other agents": no legacy tracker takes a change first, and no build order to point at, from §4.11 |
| The index of RFCs, [README.md](README.md) | this document's row, and rfc-008's, from §4.11 |
| [rfc-008](rfc-008-workload-migration.md) | a dated note under the passage of its header that names migration.md, from §4.11 |
| [sources-of-truth.md](../sources-of-truth.md), [cluster/migration.md](../cluster/migration.md) | nothing: each is deleted, once the rows above hold what outlives it |

--------------------------------------------------------------------------------

## 8. How we get there

Each slice is one dispatch, in the order in which it can be dispatched.
A slice is not a step: §4.2's steps are the retirement's, and several
slices make one. **After** names what a slice waits for and every slice
it shares an owned path with. A slice with no pull request is an ops
issue all the same, closed with its readings (rfc.md §3.4). Where a
slice's test modules depend on a sweep of the tree at its `main`, its
brief names them from that sweep.

**Slice 1: the inventory.** No pull request; the operator's, as root,
from commands a session prepares.

*   **Done means**: a list of both of the VPS's disks, of the JuiceFS
    filesystem's top directories, read through its metadata there, of
    the host's legacy directories and of the NAS's two is on the issue;
    for the VPS, the sizes of its entries add up to what `df` reports in use on
    each disk; and each entry is marked as copied and read on the NAS,
    or as not wanted in the operator's own words.
*   **After**: nothing.

**Slice 2: the kept data is on the NAS.** No pull request; a sitting
with the operator.

*   **Done means**: the Minecraft volume's archive and the Prometheus
    claim's copy are each read against their source, and the date the
    second is deleted on is recorded.
*   **After**: nothing for the volume; Wave C's gate for the claim.

**Slice 3: the stores, and the rule they go by.** One pull request, for
the rule; the deletions are the operator's.

*   **Done means**: dispatch.md §1.3 states the rule of §4.3, and each
    store of §3.5 answers `404` at its endpoint, with its bucket
    and its service accounts deleted by name. A cloud project goes only
    once its list of clients and enabled services is read and holds
    nothing in use: the mail proxy's client is such an object.
*   **Owned paths**: `docs/framework/dispatch.md#§1.3`.
*   **Fails without**: no test: a rule of the protocol, in prose.
*   **Live proof**: §4.10's reading for the stores.
*   **After**: slice 2's archive, read; slice 1's listing, for the
    JuiceFS store; for a legacy database's archive, its application's
    retirement.

**Slice 4: the runners' reading.** No pull request; a sitting of the
dispatcher's, and a short design comment on its issue.

*   **Done means**: the reading of §4.5 is recorded: a pod of the
    runner's shape started on the worker and built the neighboring
    project's image, or what the machine configuration has to gain for
    it; the worker's CPU count; a claim's latency on the pool disk under
    a job's writes; and the pull requests of slice 6, with their paths.
    The pod and its namespace are deleted once it is taken.
*   **After**: Wave C's gate, or its record on that wave's issue as a
    peak the gate leaves out.

**Slice 5: the worker's window.**

*   **Done means**: the worker runs at 64 GiB, with the CPU count and
    the machine configuration slice 4 read, on a system disk in the pool
    on `fast` and a pool disk of 260 GiB, from one run, and the gate's
    bounds hold over the day after it.
*   **Owned paths**: `src/kluster/conventions/homelab.py`,
    `src/kluster/components/homelab/`, `src/kluster/stacks/physical.py`,
    `tests/test_homelab.py`, `docs/cluster/nodes.md#§4`,
    `docs/physical/homelab-host.md`, `docs/declarative/physical.md#§3`;
    where slice 4 reads that the machine configuration has to gain
    something, `src/kluster/components/talos/`,
    `tests/test_talos_config.py` and `docs/declarative/physical.md#§2`;
    yadm, for the dataset's reservation.
*   **Fails without**: the case of `tests/test_homelab.py` that both of
    the worker's disks are volumes of one pool.
*   **Live proof**: the window's readings (operations.md §3.2), the
    node's capacity, and `perf gate` over the day.
*   **After**: slice 4; slice 45m of
    rfc-008 where it is open, which shares `conventions/homelab.py` and
    `stacks/physical.py`.

**Slice 6: the runners are an application.** Briefed from slice 4's
comment: the controller and its definitions in `k8s-base`, the scale set
as a component of `apps`, the image's build, the credential's row, and
threat-model.md's sentence on the trust.

*   **Done means**: what §4.5 lists holds, the neighboring project has
    agreed, and every run of its workflows over seven days was served
    from the worker.
*   **Live proof**: one run of each workflow, read from the forge, and
    the legacy cluster's `arc-runners` namespace gone.
*   **After**: slices 4 and 5.

**Slice 7: every ported Secret is a census row.**

*   **Done means**: `PortedSecret` and the namespace-wide default are
    deleted, each ported Secret of §3.8 is a row of `conventions.sealed`
    with its `record` command, and `sealing-key check` on `main` lists
    nothing apart.
*   **Owned paths**: `src/kluster/conventions/sealed.py`,
    `src/kluster/lib/k8s.py`, `src/kluster/scripts/credentials/`,
    `src/kluster/components/apps/authelia/`,
    `src/kluster/components/apps/emailproxy/`,
    `src/kluster/components/apps/exim/`,
    `src/kluster/components/apps/hath/`,
    `src/kluster/components/apps/immich/`,
    `src/kluster/components/apps/matrix/`,
    `src/kluster/components/apps/splitpro/`,
    `src/kluster/components/apps/database.py`,
    `src/kluster/components/apps/storage.py`, `tests/fake_kubeseal.py`,
    `tests/k8s_base_installation.py`, `tests/test_k8s.py`,
    `tests/test_sealing.py`, `tests/test_derived.py`,
    `tests/test_stack_programs.py`, `Pulumi.apps.yaml`,
    `docs/credentials.md`, `docs/declarative/workloads.md#§5`,
    `docs/declarative/cluster-infra.md#§1.1`.
*   **Fails without**: the case of `tests/test_sealing.py` that a
    ciphertext no census row names is refused, which fails while the
    allowance for a ported one stands; and each `record` command's
    refusal of data whose keys are not its row's.
*   **Live proof**: the digest of the data of each of those Secrets,
    before the merge and after the deploy, and `sealing-key check`'s
    output on both sides.
*   **After**: Wave C's gate.

**Slice 8: the legacy keys leave the new cluster, and the carry is
deleted.**

*   **Done means**: the controller's namespace holds escrowed
    generations alone, a rebuild's step 8 reads no second cluster, and
    the date M5 closes on is recorded.
*   **Owned paths**: `src/kluster/scripts/drill/`, `tests/test_drill.py`,
    `src/kluster/scripts/credentials/sealing.py`,
    `src/kluster/scripts/credentials/cli.py`, `tests/test_sealing.py`,
    `docs/operations.md#§3.5`, `docs/credentials.md`,
    `docs/cluster/security-audit.md`.
*   **Fails without**: the cases of `tests/test_drill.py` that drive
    step 8, which fail while the step still takes a legacy context.
*   **Live proof**: the key Secrets' certificates against the escrow's,
    and `sealing-key check` after the controller's restart.
*   **After**: slice 7, deployed and read; it shares the `credentials`
    paths and both documents with it.

**Slice 9: no record of the VPS.** It is the open issue of the
migration's milestone for those records.

*   **Done means**: every zone's line counts 0 by the reading of item 1
    of migration.md §4, and `kluster.components.dns.legacy`, the parked
    zones' web origin and `conventions.routes.Held` are deleted.
*   **Owned paths**: `src/kluster/components/dns/legacy.py`,
    `src/kluster/components/dns/base.py`,
    `src/kluster/components/dns/__init__.py`, `src/kluster/stacks/dns.py`,
    `src/kluster/conventions/routes.py`, `src/kluster/conventions/dns.py`,
    `src/kluster/conventions/__init__.py`,
    `src/kluster/components/apps/exposure.py`,
    `tests/test_dns_records.py`, `tests/test_dns_stack.py`,
    `tests/test_conventions.py`, and the test modules that build a held
    row; `docs/declarative/dns.md`, `docs/sources-of-truth.md`,
    `docs/cluster/migration.md#§4`.
*   **Fails without**: the case of `tests/test_dns_records.py` that a
    parked zone's apex carries its CAA set and no address.
*   **Live proof**: that reading, before the merge, where it names the
    records to go, and after the deploy.
*   **After**: Wave C's gate; slice 45m of rfc-008 where it is open,
    which shares `conventions/routes.py`.

**Slice 10: kluster-code's pipeline is cut.** kluster-code; then the
forge and Central, by the operator.

*   **Done means**: kluster-code's head holds neither the preview, the
    deploy nor the automerge workflow, the repository holds no secret,
    and its token is not on the account's list at Central.
*   **Live proof**: §4.10's readings for the pipeline and the token.
*   **After**: rfc-008's slices 45 and 45k, deployed.

**Slice 11: the VPS's member leaves, and nothing here trusts
kluster-code's CI.**

*   **Done means**: the VPS's node is stopped as §4.2 defines it, the
    roster lacks `Aetf-Arch-VPS`, Central's member list agrees with it, the member's `*.zt` name answers no record, and
    threat-model.md and row R7 state no pipeline that joins the overlay
    outside the roster.
*   **Owned paths**: `src/kluster/conventions/overlay.py`,
    `tests/test_overlay.py`, `docs/physical/gateway.md#§2`,
    `docs/threat-model.md`, `docs/sources-of-truth.md`.
*   **Fails without**: no new test: the roster's census cases hold the
    relation between it and what `dns` publishes.
*   **Live proof**: §4.10's reading for the member, taken once the
    VPS's node is stopped, with the runners read as served without it.
*   **After**: slices 1, 9 and 10.

**Slice 12: the VPS is cancelled.** No pull request; the operator's.

*   **Done means**: the conditions of §4.3 are recorded, each with its
    reading, and the provider's page lists no billed item.
*   **After**: slices 1, 9, 10 and 11, and of slice 3 the JuiceFS store.

**Slice 13: the legacy cluster stops, and is held stopped.** yadm, which
the operator applies.

*   **Done means**: the sweep for consumers found nothing left to fix;
    k3s and the legacy state backend are stopped as §4.2 defines it, and
    no boot or `aconfmgr apply` starts either; and seven days have
    passed with each thing that failed for want of them fixed.
*   **Live proof**: §4.10's readings for the cluster, stopped, and for
    whatever dials it, and the host's journal over the hold.
*   **After**: slices 6, 8 and 10.

**Slice 14: the legacy state is destroyed, and the host forgets it.**
yadm and homelab-ops; the operator's.

*   **Done means**: the conditions of §4.3 are recorded;
    `fast/etcd`, `fast/storage` and the state backend's volume do not
    exist, with `nas/scratch` where the runners left the host; and the
    removal commits for every piece of §3.7 are applied.
*   **Live proof**: §4.10's readings for the legacy state and for the
    trackers.
*   **After**: slice 13's hold; slices 1 and 2, read; slice 12, or the
    VPS's node stopped.

**Slice 15: what still serves nothing is revoked, and kluster-code is
archived.** No pull request; the operator's, from a list a session reads
again.

*   **Done means**: what slices 3, 10 and 12 did not already revoke is
    revoked: Cloudflare's legacy token, the forge's leftovers, Home
    Assistant's two automations and its dashboard card, the legacy
    kubeconfig; the NAS's two directories are deleted by the operator,
    as the inventory ruled; and the repository is archived behind a README that says
    where the estate went.
*   **After**: slices 6 and 14.

**Slice 16: the program names one cluster.**

*   **Done means**: `kluster.lib.k8s.Legacy` and `LegacyNode`, the
    printed pipes from the legacy cluster, and every comment under
    `src/` and `tests/` that speaks of the former cluster as present are
    gone, by §4.10's sweep.
*   **Owned paths**: `src/kluster/lib/k8s.py`,
    `src/kluster/scripts/credentials/devices.py`,
    `src/kluster/components/apps/hath/`,
    `src/kluster/components/apps/immich/`,
    `src/kluster/components/apps/jellyfin/`,
    `src/kluster/components/apps/shoko/`, and the modules the sweep at
    its `main` names.
*   **Fails without**: no test: a type with no instance is deleted, and
    the rest is comment.
*   **After**: slices 7, 8, 9 and 11, which share its paths, and the
    last wave's sizes merged, which replace the last `Legacy` basis.

**Slice 17: the documents name one cluster, and the transition's two
end.**

*   **Done means**: sources-of-truth.md and migration.md are deleted,
    every row of §7 holds what it lists, the gate passes with no
    citation of either file, and this document's status is
    **Implemented**, naming where its content lives.
*   **Owned paths**: `docs/sources-of-truth.md`,
    `docs/cluster/migration.md`, `docs/operations.md`,
    `docs/declarative/workloads.md`, `docs/declarative/dns.md`,
    `docs/cluster/storage.md`, `docs/cluster/architecture.md`,
    `docs/cluster/nodes.md`, `docs/physical/state-backend.md`,
    `docs/framework/ci.md` (serialized), `AGENTS.md` (serialized),
    `docs/rfc/README.md`, `docs/rfc/rfc-008-workload-migration.md`,
    `docs/rfc/rfc-011-legacy-retirement.md`, and every document the gate
    names for a citation of a deleted section.
*   **Fails without**: `tests/test_docs_sections.py`, which fails on
    each citation the deletion leaves.
*   **After**: every slice above, and the last wave's retirement
    recorded.

--------------------------------------------------------------------------------

## 9. Open questions

Nothing is left for the operator: each choice this design put is ruled,
and stands in the section it settles. What is knowingly undecided is
settled on first contact:

*   What the provider bills beside the instance, and the VPS's IPv6
    address, read on its page at slice 12.
*   Which tokens the Central account lists, read at slice 10.
*   What kind of credential registers the runners, read at slice 4.
*   Where the scale set's controller runs on the legacy cluster, which
    decides whether the VPS's stop moves it, read at slice 11.
