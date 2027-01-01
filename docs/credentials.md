# Credential Register

The single place that describes every credential the system runs on:
where it is born, what it may touch, where it is stored, who consumes
it, and when it rotates. It sits at the docs root because credentials
cross every layer boundary (cluster / physical / declarative /
framework); the owning design doc holds each credential's *why*, this
register holds the *inventory*. Values never appear here — only the
facts about them.

## 1. Rules

1.  **Two tiers, and only two.** A credential is either **kit-held**
    (§2) — offline, opened by an operator's command and never by
    anything that runs unattended (§2.1), either a seed capable of
    minting others or the recovery
    key that opens what §2.2 escrows — or **derived** (§3): minted
    from a seed, or generated at random and escrowed, and either way
    delivered straight into its consumer's slot by a script. There is
    no third category and no middle ground: a credential that is
    neither is a bug. A credential the platform issues and renews
    itself is not a third tier, because it is not a row at all
    (rule 3).
2.  **The offline store is not a staging area.** Derived credentials
    never land in it, not even temporarily during bring-up. A minted
    value goes from the API response into its slot inside one script
    run; if a stage fails, the fix is to re-run the stage, not to park
    a secret somewhere. The one exception is the holder of a `drill
    rebuild` (rule 6), which has a recovered value until the stage that
    delivers it has passed. Escrow (§2.2) is not a staging area either:
    a generated secret reaches its slot in the same run that commits its
    ciphertext, and that ciphertext is a recovery copy nothing reads at
    runtime.
3.  **One credential, one row — same change.** Introducing a
    credential and adding its register row is a single change (the
    alert/playbook rule's sibling).

    **A credential the platform issues and renews itself gets no
    register row; the register records its grant.** Such a credential
    is one that no script mints, escrows or delivers: the platform
    writes it where its consumer reads it and replaces it before it
    expires, so there is no value for a tier to hold, no channel for
    rule 6 to name, and no rotation to script. A Talos-issued
    certificate and a Kubernetes `ServiceAccount` token are the kind.
    What remains to be decided is what the platform may issue. The
    register records that grant when it reaches across systems, that
    is, when a platform issues a credential for its own API to a
    workload of another system, as Talos does to a Kubernetes
    namespace. It records the role, where the credential may be asked
    for, and where the configuration states it. A `ServiceAccount`'s
    role bindings within the cluster that issues its token are declared
    beside its workload by the program, and, like the per-app secrets the
    program enumerates (rule 8), they are out of the register's scope.
    Rule 4 holds of the grant: the narrowest role its reader uses,
    issued to the narrowest place the platform grants to. For Talos,
    that is a namespace which no workload outside its reader's purpose
    shares.

    Today's instance is the **`os:etcd:backup` grant**. Talos issues a
    client certificate for its API with that role, and no other, to a
    pod in `etcd-backup` and nowhere else, and renews it itself
    (`conventions.ETCD_SNAPSHOT_GRANT`). The namespace holds the etcd
    backup's own workloads and nothing else. The control planes'
    machine configuration states it, as
    `machine.features.kubernetesTalosAPIAccess`
    ([declarative/physical.md](declarative/physical.md) §2). The
    reader it is for is the etcd snapshot, which
    [cluster/storage.md](cluster/storage.md) §5 describes: its
    `ServiceAccount` in that namespace asks for the role
    (`components.backup.etcd`).
4.  **Fine-grained scope, stated per row.** Every credential is
    scoped to the minimum its consumer needs; when the platform
    cannot scope that far, the row records the excess it carries.
    The kit rows are the deliberate exception — a seed's scope is
    *large by construction* (it must be able to mint its successors)
    and the recovery key's is larger still (it opens every escrowed
    label at once), which is exactly why nothing consumes either at
    runtime.
5.  **Every seed mints its own successor where the platform allows**
    (the table in §2). Rotation is then a script, not a checklist, and the
    platforms that cannot do it are named rather than forgotten.
6.  **Storage channels are a closed set.** Offline store (the kit's
    own rows, §2) · **escrow** (§2.2 — a committed ciphertext of a
    generated secret, opened only from the kit) · Pulumi config
    secret (an input a program needs before it runs, defined below;
    cluster-infra.md §1.1) · **Pulumi state** · SealedSecret
    (in-cluster consumption, defined below) · CI Environment secret (the per-stack
    GitHub Environments and the `drill` Environment, ci.md §3) ·
    ops-repo secret · `kluster` repository secret (the one slot that
    belongs to no stack, and is therefore readable by every workflow in
    the repository — ci.md §3) · **desktop secret store** (a value the
    operator hands a run by hand, found through §2's chain) ·
    **workstation slot** · on-box
    (delivered onto a box, e.g. Butane-embedded) · device secret
    (pushed to the gateway as a file beside its nspawn units,
    physical/gateway.md §1) · controller key Secret (a Secret
    `credentials derived sealing-key restore` writes into the
    sealed-secrets controller's namespace, one per escrowed generation,
    which the controller reads at its start; a key the controller draws
    for itself, or one carried by hand, is not one, §3). A row names its
    channel(s); a credential living anywhere else is misplaced, except
    in the holder of a `drill rebuild`, defined next. A credential the
    platform issues and renews itself has no row, and lives where the
    platform writes it (rule 3).

    **The one place outside a slot where a recovered value may wait is
    the holder of a `drill rebuild`**: the memory of a process the drill
    leaves behind, since more than one process goes on with its run. It
    has the sealing key's generations and nothing the kit itself holds:
    no seed, and not the recovery key. It writes them to no file, and
    gives them to the operator's user and root alone. It ends with the
    run, and a day after the kit was opened at the latest. The drill
    opens the generations before the loss of the cluster and writes them
    into the rebuilt cluster hours later ([operations.md](operations.md)
    §3.5, "A run asks for the kit's password once"). A holder of another
    value, or another command's, is a change to this rule.

    **What that holder exposes is accepted.** The operator's user and
    root can read the generations from it. Its memory can reach the
    host's swap, as that of the process that opened the kit can, where
    root reads it, and whoever holds the disk. While a cluster runs, the
    operator's user and root read the same key out of it with the
    kubeconfig (§4.4). Between the loss and step 8 no cluster holds the
    key, and the holder is then the one place on that host where it is
    read without the kit, for a day at most. The actor is a session on the host, or code one runs
    ([threat-model.md](threat-model.md) §2.3, §3.3), and the finding
    fails the second clause of threat-model.md §4: that actor is
    cluster-admin on the cluster the same run restores the same key
    into.

    A **workstation slot** is the local half of a credential: a file a
    workstation keeps, under the checkout's git-ignored `.credentials/`
    (§4.4) for all but the two client files below, written by
    a `credentials` or `state-backend` command and read
    non-interactively afterward — by `mise.toml` building a `pulumi`
    run's environment, by the `operator-stack` driver building an
    operator stack's (framework/pulumi.md §3.3), or by a script that must
    not stop to ask. It holds what a workstation reads that way: the
    stack passphrase, `physical`'s passphrase, the state backend's
    `operator` bundle (§4.4), the
    operator passphrase on a machine whose desktop secret store does not
    hold it, and a root's token file on one that has no store. **Two
    slots are the workstation's rather than a checkout's: the
    kubeconfig**, at `$XDG_CONFIG_HOME/kube/kluster`, where `perf`,
    `drill` and a `kubectl` run through `mise x` in any checkout read it,
    beside the legacy cluster's `kube/config`, **and the talosconfig**, at
    `~/.talos/kluster`, where `perf` and `drill` read it (§4.4). The stack passphrase and the bundle are deliberately not in
    the store: a `mise.toml` template reads them on *every* `pulumi` run,
    and a template can neither prompt nor unlock a keyring. **A provider
    credential is a slot here only
    where a command rather than a stack consumes it** — a root's token
    file, today.
    A stack may keep a working copy of its own config secret under
    `.credentials/` for the `0700` boundary — the libvirt identity
    `physical` writes to `libvirt/` on every run (§4.4) — which is not a
    slot. Every credential a stack authenticates with is a config secret in
    that stack, which is the channel below and the reason a `pulumi`
    run needs no prepared shell beyond the passphrase. **The `operator`
    bundle is the one exception, because it authenticates a program to
    the estate's own backend rather than a stack to a provider**: the
    `state-backend` stack's hooks dump and restore through it (rfc-006
    §4.3), so that stack's program reads the bundle's slot and hands its
    directory down to the component that registers them. It is never
    copied into configuration, which would put the `operator` key into a
    committed file for every workstation to carry; the slot is its one
    copy per workstation, reissued by `state-backend bundle`. A slot holds
    only what a command can write again — the passphrase is recovered
    from escrow, the bundle re-issued, the OCI key minted again — so
    losing one costs a command and never a credential.

    The **desktop secret store** holds a value the operator hands a run
    by hand, reached through §2's chain: the store, then the value's
    slot, then its environment variable, then a prompt. Today those
    values are the operator passphrase and the model gates' API key
    (below). The account roots are found
    through the same chain, but they are §2's precondition and no row of
    this register. The store suits a value whose reader can prompt and
    open a keyring itself — the `operator-stack` driver, where the
    operator passphrase is concerned — and a store that asks a session
    to unlock is no burden on a value handed over by hand. The operator
    passphrase is the exception to the paragraph above. Its reason, that
    a template reads the value on every run and can neither prompt nor
    unlock a keyring, does not hold here: the driver reads this one and
    no template does. The stack passphrase keeps that reason and its
    channel, since `mise.toml` still templates it.
    `credentials derived operator-passphrase generate` and `recover`
    write the store, and the slot only on a machine that has none.

    The two Pulumi channels are separate rows because their exposure
    is opposite. **Config secret** lives in `Pulumi.<stack>.yaml` and
    is committed: its ciphertext is public the moment the repo is, so
    it carries only what a program needs *before* it can run, never
    what that stack's own program generates. A value another stack
    generates, and this one needs before it can run, is held here as a
    copy, kept current by `credentials derived sync` (§3, the
    kubeconfig). A value is a config secret when it is
    that kind of input and must not be read by whoever reads the
    repository. Today's include the credentials a stack's providers
    authenticate with; the secrets a stack writes onto a device it
    manages, such as the gateway's ACME token and BGP session
    password, the second through the device's controller; and private values that open nothing, such as the
    mailboxes the budget alerts go to.
    **State** lives in the state backend's
    Postgres and never enters git, which makes it the stronger of the
    two and the right home for what a program *generates* (Talos
    machine secrets, ZeroTier identities, restic repository
    passwords). The exception is an operator stack whose state is
    committed, `state-backend` today: its checkpoint is a tracked file
    under `checkpoints/` (framework/pulumi.md §3.3), so its state has
    the configuration's exposure — ciphertext public from the push,
    under the operator passphrase — while it carries what its program
    generates. Both channels of a stack are protected by its
    passphrase — the Pulumi *stack* passphrase, or for `physical` and
    the operator stacks one of their own (below) — each escrowed to the
    kit's recovery key (§2.2), so either channel opens from the kit and
    from nothing else.

    A **SealedSecret** is a value the cluster itself consumes, sealed
    to the cluster with `kubeseal` and held as ciphertext that opens with
    the cluster's sealing key alone. **A sealed value is a plain value in
    the configuration of the stack that declares it**, under the one
    structured key `sealedSecrets`, keyed by the value's name and then by
    its data key: it needs no stack encryption, so it is committed in the
    clear beside that stack's config secrets, and the program reads it
    there and declares the SealedSecret from it (rfc-007 §6.2). The
    name a sealed value sits under is the name of its row when
    `credentials` seals it, and the name of its legacy Secret when it is
    a ciphertext ported from the legacy cluster as it is. A row is one of the census
    `conventions.sealed`, which names the Secret the value becomes, its
    namespace, the keys of its data, the scope it is sealed at and the
    stack that declares it, and the path follows from the row, so the
    command that writes it and the program that reads it name one
    place. A ported ciphertext has no row: the component that declares
    it is its one reader, and names it and the namespace it was sealed
    to ([declarative/workloads.md](declarative/workloads.md) §5). A value `credentials` seals is sealed
    strict — name and namespace bound into the ciphertext — by the
    command that obtains it, in the same run, or by its row's `seal`
    from where the value is already held: the configuration it was
    recorded into, or the escrow, for an escrowed row the cluster
    consumes (rule 8). Neither parks a value (rule 2). A backed namespace's writer keys are sealed
    namespace-wide instead, by their own `seal` out of `physical`'s state,
    so that one ciphertext opens under every name in its namespace (§3);
    the same `seal` seals the etcd snapshots' writer key strict, since one
    Secret reads it. The archive bucket's writer key is sealed
    namespace-wide too, by its `mint`, since the Secret that carries it is
    named by its claim.

    **A sealed value is on `main` before what reads it.** A value a
    program cannot run without stops the run where it is read
    (style/pulumi.md, "Layering"), and a merge applies the stack, so a
    reader merged ahead of its ciphertext would hold the deploy chain red
    until a sitting. A ported ciphertext exists before its reader is
    written, and lands in its reader's pull request. A value
    `credentials` seals exists only once its command has run, and the
    command runs from `main`: the row is settled there, with the name and
    the namespace a strict seal binds into the ciphertext, and a key
    `physical` mints is minted there and on no branch. So such a value
    lands in order:

    -   its **declaration**: the census row, the register row (rule 3),
        the command that seals it and whatever that command reads, which
        is everything that names the value and nothing that reads it;
    -   its **ciphertext**: the operator runs the command from `main` and
        commits what it wrote, and no code changes with it;
    -   its **reader**: the program's read and what consumes the Secret,
        whose preview plans the SealedSecret once its base holds the
        ciphertext, and which merges after that.

    Between the last two the value sits in its own slot, sealed at the
    scope it is opened at, and waits only for its reader's merge, which
    is not the parking rule 2 forbids. Its census row says meanwhile
    what the reader waits on (`unread`), and its stack's program goes on
    without it; the reader's pull request takes the marker off. One
    sitting seals every declared value the stack files do not hold yet.
    Taking a value away runs the order backwards: the reader goes before
    the ciphertext and the row, or with them. A reader merged ahead of
    its ciphertext stops at its read, in its own preview, naming the
    value, its namespace and the command that seals it
    (`kluster.lib.k8s.sealed_ciphertext`).

    **A value whose scope the census sets is minted where the census
    widens it.** The DNS-01 token is scoped to the zones
    `conventions.routes.served_zones()` names in the checkout its mint
    runs in, so a token for a zone a route newly serves cannot be minted
    from `main` ahead of the rows that serve it. Its reader, the cluster
    issuer, is on `main` already, so the order above has nothing to
    wait on: the mint runs on the tree of the pull request that adds
    those rows, as its last commit before the merge, and its ciphertext
    merges with them. The mint retires the token the issuer holds, which
    then holds a retired one until that merge's `k8s-base` apply, so it
    runs while every certificate's renewal is days away. That commit is
    not reverted, alone or with its pull request: a revert restores the
    ciphertext of the token the mint retired. A land that is reverted
    keeps it, the land's revert taking every change of the pull request
    but that commit's, and a pull request that carries it and does not
    merge is followed by a mint from `main`.

    **A connector added to the census is sealed on the branch that adds
    its row.** `credentials derived connector-secrets` knows the
    connectors of the checkout it runs in, and the portal, once it
    registers the connectors, reads a digest for every row, so neither
    the row nor the digest can go ahead of the other. The operator runs
    `generate --only <connector>` on that branch and, for a row whose
    redirect address is sealed, `record-redirect`, and the row and what
    they wrote merge together.

    **The operator stacks are encrypted apart, under the operator
    passphrase.** An operator stack is one no CI job runs
    (framework/pulumi.md §3.3); `github` is one, and its config secret
    is the admin token that can switch off the protections guarding
    `main`. The stack passphrase is in every CI Environment but
    `physical`'s, because every job runs a `pulumi` command — so a
    config secret under *that*
    passphrase is readable by anything CI can start, which for the
    ungated pull-request Environments means anybody who can push a
    branch here. Every operator stack is therefore encrypted under the
    **operator passphrase** (§3), escrowed like the stack passphrase and
    delivered to no Environment at all; it is named for who holds it,
    the operator and never CI, rather than for a stack. The CI
    Environments of this page are those that hold credentials: `deployed`
    holds none, is given none, and is not meant where the page says every
    one (framework/ci.md §3). It covers the
    configuration of every operator stack, and the state of every
    operator stack whose state is committed. The channel is unchanged
    and so is its exposure: `Pulumi.github.yaml` is committed, and its
    ciphertext is public. What differs is that the key opening it is
    held by the operator's workstation and the kit alone.

    **`physical` is encrypted apart as well, under a passphrase of its
    own.** Its config secrets are the credentials that can root the
    gateway — the UniFi key, the ZeroTier Central token, the OCI and B2
    keys among them — and under the stack passphrase they would reach
    every run of a pull request, a preview or any workflow a branch adds.
    CI runs `physical`, so its passphrase does reach Environments, but
    only `physical-plan` and `physical`, the two that take protected
    branches alone, and no job of a pull request or of a branch push can
    enter those (rfc-005 §5.1). `dns`, `k8s-base` and `apps` keep
    sharing the stack passphrase: their Environments all take any
    branch, so a passphrase apiece would hold nothing out of anything.
    **A pull request's runs therefore hold the configuration secrets of
    the stacks it previews and never `physical`'s**, nor the operator
    stacks'. The passphrase is escrowed like the stack passphrase and
    kept in a workstation slot (§4.4), and a run is handed it by the
    stack it names: the `credentials` commands choose it by name, and so
    does `ci-stack` for a run by hand (§4.4). Re-encrypting a stack
    moves what its configuration holds now, not what git history keeps,
    so a `physical` whose configuration was ever committed under the
    stack passphrase is out of a pull request's reach once the stack
    passphrase it was under has been rotated out of every Environment
    (§4.2), the earlier generation being assumed not leaked; one that has
    leaked is §4.2's leaked passphrase, and every config secret it held
    is issued again. It moves the state's current checkpoint and not
    the earlier ones: the backend keeps every checkpoint it wrote before
    the move, in rows the `ci` bundle reads, so the move is made before
    `physical`'s first `up`. A move after one leaves those rows under the
    stack passphrase too, out of reach on the same rotation, and deletes
    them.
7.  **Provisioning is scripted.** Minting and distributing a
    credential is an executable procedure — a `credentials`
    subcommand (§4), never a documented sequence of console clicks.
8.  **Boundary**: per-app secrets (OIDC clients, app API keys) follow
    the two-channel rule (cluster-infra.md §1.1) and are enumerated by
    the program itself — out of register scope. The register tracks
    infra and cross-system credentials, and every per-app secret
    `credentials` seals as a Secret of its own, which is a register row
    and a row of the census `conventions.sealed` naming that row's
    command:

    -   **One that passes §2.2's durable-root test** is escrowed, and
        sealed from the escrow. Today's instance is Authelia's storage
        encryption key.
    -   **Any other is sealed afresh**: its command draws the value
        here, or takes it as the legacy cluster holds it where no
        ported ciphertext serves, such as a value whose namespace
        changes ([declarative/workloads.md](declarative/workloads.md)
        §5), and seals it in the same run, **with no escrow**. Losing
        it costs its replacement: a redraw for a value drawn here, and
        for one carried, what §2.2 says a carried value's replacement
        is. Today's instances are qbittorrent's API key, drawn by its
        `generate`, whose loss costs a redraw; the mail relay's DKIM
        key, carried by its `record`, whose loss costs a new key under
        a new selector; and Grafana's OIDC client, carried by its
        `record`, whose loss costs a new secret in the portal's
        registration of the client. So is the token the CI runners are
        registered with, made on the account's page and sealed by its
        `record`, whose loss costs another one made there. The
        connector client secrets below are drawn here too; what is
        sealed of each is its digest.

    Every other per-app secret stays out of the register, and what its
    loss costs is a redraw or a visit to the account that issued it; one
    ported from the legacy cluster has the sealing key as its only root
    (§2.2).

    **A secret whose consumer is held by a third party — a settings page
    at a vendor, or a file of the vendor's program on the operator's
    machines — is shown once, by the command that draws it, to a terminal
    alone.** No channel of rule 6 reaches that consumer, so a person
    pastes the secret into each place it goes in the sitting that draws
    it, and it is parked nowhere in between (rule 2); the command refuses
    any other output before it draws. What the installation keeps of it
    is sealed in the same run, a digest where its verifier takes one, and
    the secret is then on no other path. It is not escrowed: losing it,
    or a consumer added later, costs a redraw, which replaces it in every
    place it is pasted, and it is never copied from one place to another.
    It is drawn when it can be pasted, not in the sitting that seals
    every other declared value (rule 6). Today's instances are the client
    secrets of the agent surfaces' connectors (§3).

## 2. Seeds

Automation never consumes these; it only *unseals* them, for the
length of one bring-up, one rotation or one recovery. The set is
deliberately tiny — everything in §3 grows out of it or is opened by
it, and that is also the membership rule: a credential that mints
nothing narrower than itself and opens nothing is a §3 row however it
is made, delivered into its consumer's slot even where a console is the
only thing that can create one. Keeping such a row here would give one
credential two homes and hand the kit a rotation it cannot perform. The
ZeroTier Central token is such a row, although Central's API lets it
make tokens: each is as broad as the one the `physical` stack holds,
which can make them too, so a Central token in the kit would keep
nothing off the runtime path (§1 rule 4).

**Account roots are not in this set.** Console logins and their MFA
recovery codes for the provider accounts (OCI tenancy, GitHub,
Cloudflare, Backblaze, AWS, ZeroTier Central) are a *precondition* of the
system rather than a credential it manages: nothing scripted reads
them, and every seed below is minted through a console exactly once
and self-reproduces from then on. They live in the operator's personal
estate — its own database, its own succession — and the seed kit
borrows them at two moments only: first bring-up, and re-seeding after
a total seed loss.

**A root is the account itself, never a credential made inside it.**
Where an account's console can create a credential the system is able to
hold — a token, an API key, an admin login — that credential is a §3 row
delivered into the slot its consumer reads, and only the login that made
it stays here. The GitHub admin token the `github` stack declares the
forge with is that case, and is a §3 row delivered by `credentials
derived github-admin record`; so is the ZeroTier Central API token. What
is a root is the GitHub account itself, which no §3 row can replace and
which nothing in this repository opens.

Some are nonetheless *used* from the workstation, each by a
script, because the seed it mints cannot be minted by anything
smaller: an OCI API key belonging to a user who may manage users,
groups and policies in the tenancy; the B2 account master key,
which re-seeds B2 after a total loss; and an access key of the AWS
account, its root user's or that of an identity that may create IAM
users and policies. (Cloudflare
has no such root: its only job would have been minting the seed, and
the platform forbids that. A token minted through the API may not carry
token-management permissions, so nothing can mint a credential of the
seed's own class.)

**The AWS root is a sign-in rather than a key somebody keeps.** The
`aws` CLI signs in with the console's own login and hands over a key of
that sign-in, which is an access key id, a secret access key and a
session token, and lapses within minutes. The root's environment
variables are the ones the CLI exports a key under, `AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY` and `AWS_SESSION_TOKEN`, so a subshell around
the one command that needs the root takes it straight from the CLI (§4.1
stage 13), and there is nothing for `remember` to keep. A long-lived key
serves as well, and has no session token, so that field may be absent.

**One acquisition chain serves them all**, consulted per field rather
than per root, first hit wins. The session token alone is not looked for
by itself: it goes with the key it was issued with, from the layer that
holds that key's other fields, or asked for where they are.

1.  the **desktop secret store**, one credential at a time;
2.  the root's **token file**, a workstation slot (§1 rule 6) — the
    layer a machine with no desktop secret store falls back to;
3.  the root's **environment variable**, which is how CI or a one-off
    shell hands a value in without writing it anywhere;
4.  a **console prompt**, which names the credential and prints how it
    is created.

Because the chain runs per field, a root half-held asks for the half
that is missing and nothing else, and the file and variable names are
recorded in the register itself (`masters.py`) rather than being
conventions a reader has to reconstruct.

**The operator passphrase is found through the same chain** (§1 rule
6): the desktop secret store; the slot `.credentials/operator.passphrase`;
the variable `KLUSTER_OPERATOR_PASSPHRASE`; and a prompt where a
terminal is there to answer one, the run refusing by name where none
is. The chain is one mechanism, `kluster.lib.acquisition`, which the
roots, the `operator-stack` driver and the `credentials` commands that
reach an operator stack all read, as every `dispatch` command that
asks a model gate does for the model gates' API key, and the passphrase's
three names are recorded in `kluster.lib.stack_environment`. The escrow
stays its recovery path: `credentials derived operator-passphrase
recover` writes the store, or the slot on a machine with no store.

`credentials root <name> remember` is the only thing that ever writes
a root, and it writes the secret store, so a value that can stay
out of the filesystem does — falling back to the token file on a machine
that has no store at all, which is what makes `remember` meaningful on a
headless box.
`credentials root ls` says which roots this machine holds and which
layer each came from, printing no values, and `credentials root <name>
forget` removes both writable layers. Neither the personal estate
database nor its master password is ever opened by anything in this
repository.

Keeping them out is what makes §2.1's argument true rather than
aspirational: every row below has a designed
rotate-on-compromise path, so a compromised kit is answered by one
full rotation, while an account root has no such path and would leave
that rotation incomplete.

| Kit row | What it mints | Self-reproducing |
| --- | --- | --- |
| OCI seed API key (its own user, group and policy: manage users, groups, policies and compartments in the tenancy) | The per-stack OCI users and their API keys, and the compartment each is confined to; each reader's user and API key (§3) | **Yes** — IAM creates users and keys, its own included |
| Cloudflare seed token (**API Tokens Write**, and **Zone Read** on all zones) | Every zone-scoped Cloudflare token (§3) | No — a minted token may not carry token permissions, so no token can mint this one |
| B2 seed key (`writeKeys`/`deleteKeys` + bucket admin) | The management keys and every prefix-scoped writer key | **Yes** — `b2_create_key`. The account's *master* key is an account root and lives in the personal estate, borrowed only to re-seed |
| AWS seed access key (its own IAM user, `kluster-seed`, under the path `/kluster/`: make, read and delete users under that path, put a policy on one and delete it, and make, list and delete their access keys; a user is made, and a policy put on one, only with the permissions boundary below) | The archive bucket's management key and its writer key (§3), each on an IAM user of its own | **Yes** — its own user lies under the same path, so it makes and deletes its own access keys |
| **Recovery key** (an age X25519 identity; its public recipient is committed here, its private half is kit-only) | Nothing — it *opens* the escrowed copy of every locally-generated secret (§2.2) | Generated, not minted (§2.2) |

The one "No" row is the whole manual surface of a rotation: the
rotation script stops, prints what to create in which console, and
resumes when the new value is handed to it. That pause needs an
account login, which is the one thing the kit deliberately does not
carry — so a rotation run by a successor starts in the personal estate
(§2.1), and the kit's README says so.

The Cloudflare row is console-only for a reason worth stating, because
the API a reader would reach for exists and is refused. A sub-token "is
not allowed to have permissions to manage other tokens"
([Cloudflare's own
documentation](https://developers.cloudflare.com/fundamentals/api/how-to/create-via-api/)),
and *API Tokens Write* is exactly what the seed carries, so any
successor minted from the seed would be a token that cannot mint.
Bring-up and rotation are therefore the same dashboard visit: **User →
API Tokens → Create Token → Create Additional Tokens**, with **Zone →
Zone → Read** on all zones added to the template's own **User → API
Tokens → Edit**, and the superseded token deleted on the same page once
the new kit is written. The added permission is what lets the seed turn
a zone name into the id a minted policy names, so the scripts refuse a
seed whose zone listing is empty at the moment it is pasted in rather
than at the first mint. A token's policies can be edited on that same
page, and the value already in hand gains what the edit grants: a
listing that was empty before the edit is the full one after it, under
the same token value. So a seed refused for the missing permission is
corrected in place — add **Zone → Zone → Read** to the token in the
dashboard and paste the same value again — and a new token carrying
both rows is the other way rather than the only one; an operator who
already holds a token of that template as an "account root" holds the
seed once it carries both permissions. What the seed *does* mint is
§3's tokens, which carry zone permissions and no token permissions —
the class the platform does allow.

**The AWS seed can hand out one bucket and nothing else.** Every user it
makes carries a managed policy, `kluster-archive-boundary`, as its
permissions boundary: S3 on the archive bucket
(`conventions.BUCKET_ARCHIVE`) and its objects. A key of such a user can do
no more than that, whatever policy the seed puts on it. The seed may
make a user, or put a policy on one, only where the user carries that
boundary, by a condition on both calls (`iam:PermissionsBoundary`). It has
no call that changes the boundary, or that gives a user another, and its
own user carries none, so it cannot change its own policy either. So
whoever holds the seed can read, write and delete the archive bucket whole,
and reaches nothing else in the account. A change of the boundary or of the
seed's policy reaches the account by `credentials seed aws create`, which
borrows the account root; a rotation of the seed carries neither.

**Which OCI identity API touches the OCI row.** A tenancy with identity
domains keeps users, groups, group membership and user credentials in
the domain; the legacy endpoints for them are a conversion shim over it,
and the shim refuses — sometimes always, sometimes intermittently, and
sometimes only for a field it cannot represent. So everything the domain
owns goes through the identity-domains client, and the legacy identity
client keeps two jobs and only those: the concepts that are IAM's own
rather than the domain's — policies, compartments, `list_domains` — and
being the whole of the identity API in a tenancy that has no domains,
where every call falls back to it unchanged. The fallback runs **both
ways**: either side has been seen to refuse a call that the other side
then accepted, so a refusal is a reason to try the other client rather
than to stop, and the direction only says which one is tried first.
Within the domains API
a call reaches the caller's own user through the self-service endpoints,
which authorize on authentication alone, and anybody else's through the
administrative ones, which need domain-admin rights — the account root
has those and the seed does not, which is why everything the seed does to
itself is self-service (§4.3).

### 2.1 The offline kit: storage, backup, succession

-   **Form**: one **kit** in a sealed tamper-evident envelope — a USB
    stick carrying a **dedicated KeePassXC database** (the operator's
    existing tool) plus **paper** carrying that KDBX's master
    password, the few bootstrap facts, and the README. The dedicated
    database is not a copy of anything: it is the **canonical form of
    the seed set** — §2's rows live in it and only in it (key files as
    attachments), and nothing else does. The split from the
    daily-driver personal KDBX runs both ways and is the point: the
    kit holds only credentials a single rotation can replace, so an
    envelope compromise is answered by running that rotation, and the
    kit locations' security requirements stay modest enough that an
    off-site copy actually happens. Account roots stay in the personal
    estate for the mirrored reason — they cannot be rotated, and the
    repo's succession design stays scoped to the system. The principle
    stands — a kit only the
    operator can decrypt fails succession by construction — and the
    paper satisfies it: the master password in the envelope opens the
    database for whoever holds the kit. Confidentiality still comes
    from physical custody; the KDBX layer adds one real property on
    top — a USB stick lost or copied *on its own* discloses nothing.
-   **Copies: two.** One at home, one off-site at a friend's (the
    exact locations are a register note, not repo content). Losing the
    home to fire must not lose the recovery root (the same reasoning
    that keeps backups off the OCI tenancy). The master copy of the
    database is **one file in the operator's synced folder**, where the
    `credentials` scripts read and write it. Each workstation's
    environment names the file with `$KLUSTER_KDBX`, set outside this
    repository; `--kdbx` names another for one run, and a command that
    opens the kit with neither is refused rather than guessing a path
    (§4). Re-issuing the kit is a copy onto both sticks.
-   **Row shape**: `seeds/<name>`, one group deep. `UserName` holds the
    credential's public identifier — the half that appears in a console
    and is not a secret — and the secret is the entry's `Password`
    where it is a string. The recovery key (§2.2) needs nothing beyond
    that shape: its public recipient is the identifier, its private
    identity is the secret. Key material that is a *file* is an
    attachment instead, and the row's `Password` is then empty: the
    OCI API key. The OCI row is the one
    that needs more than those two fields, an API key there being five
    things: `UserName` is the user `OCID`, the PEM is the attachment,
    and the **tenancy `OCID` is a custom attribute**, stored protected
    as every custom attribute the scripts write is, although the value
    is no secret — `conventions.OCI_TENANCY` publishes it, and §3 counts
    it among the installation's public facts. The row's copy is what
    the seed's own account check reads before a write (§4). The
    remaining two are recovered rather than stored: the region is a
    constant in the code, and the fingerprint is a function of the
    public key, so a stored copy could only ever disagree with the key
    it describes. One further attribute on that row is not part of the
    key at all: the **identity domain `URL`**, because retiring a
    superseded API key goes through the identity-domains API and that
    API is addressed per tenancy rather than per region (§4.3).
-   **Contents = §2's rows plus a printed README**: the recovery entry
    points (this repo's URL, this document, the reverse-cold-standby
    runbook) written for a **technical reader who has never seen this
    system**. Because the account roots are not in the kit, the README
    carries the one pointer that keeps succession unbroken: which
    provider accounts exist, that their credentials live in the personal
    estate, and that the personal estate's own succession is arranged
    separately. Without it a successor can open every seed and still not
    reach the Cloudflare seed's console-only rotation, replace the
    console-made credentials §3 carries — the ZeroTier Central token,
    the GitHub admin token, the GitHub App keys — or re-seed after a
    total loss.
-   **Opened by an operator's command, never by anything that runs
    unattended.** The envelopes come out at bring-up (§4.1), at
    rotation (§4.2) and on the yearly offline day, which opens one kit
    and verifies it against §2's table. The master copy is opened more
    often: every command that mints from a seed, writes
    to the escrow or recovers an escrowed value unlocks it — every
    `mint`; every command that reads or writes the configuration of a
    stack under the stack passphrase or `physical`'s, for that passphrase,
    on a machine whose workstation slot for it holds none (§4.4);
    `derived <row> generate` and `import`, which
    hold what they write to the recovery key it carries (§2.2); a
    console-made key's `record`, which also compares against what is
    filed;
    `derived <row> recover` — and so do the `state-backend` commands
    that reach the CA or the backup identities: `render`, `bundle`,
    `dump` and `restore`. No runtime credential is in it: no
    workflow, timer or cluster component opens it. A `credentials`
    command runs on a machine holding no kit at all unless it acts on
    the kit itself, reads or writes a seed, opens the escrow with the
    recovery key, or delivers a derived credential into its slot, since
    the delivery may open a stack whose passphrase only the kit
    recovers; `state-backend pins`, `ssh` and a `restore` handed
    `--identity-file` run there too.
-   **Refresh discipline**: rotation writes a **new database file**
    (§4.2) and re-encrypts the escrow registry to the new kit's
    recovery key in the same run, and re-issuing the kit is copying
    that file onto both sticks (paper reprints only when the master
    password changed).
-   **Succession**: the successor (**Miu**) knows the kit locations
    and that this README exists — that is the entire protocol. The
    offline-day check includes re-reading the README with fresh eyes:
    instructions rot faster than keys.

### 2.2 The recovery key: one identity behind every generated secret

Some secrets are not minted by any provider — a passphrase, a CA key,
a backup encryption key. Storing each one would turn the kit back into
a growing token drawer, so instead the kit holds **one recovery key**,
an age identity, and each such secret is **generated at random and
escrowed**: the plaintext goes to the slot §3 names for it, and a copy
encrypted to that identity's public recipient is committed to this
repository.

The escrow registry is a directory of ciphertexts —
`escrow/<label>/<gen>.age`, one file per generation of one label, with
the recipients they are encrypted to in `escrow/RECIPIENTS`. A
*generation* is one rotation of that label's value: the highest is
current, except for Authelia's storage key (below), and the older ones
stay for as long as anything still answers to them — a dump encrypted to
a superseded age identity, a certificate issued under a superseded CA.

| Escrowed secret | Label | Origin |
| --- | --- | --- |
| Pulumi stack passphrase | `pulumi/passphrase` | Generated |
| The operator passphrase, which encrypts the operator stacks (§3) | `operator/passphrase` | Generated |
| `physical`'s passphrase, which encrypts that stack alone (§3) | `physical/passphrase` | Generated |
| Authelia's storage encryption key, which encrypts the second factors and OIDC data in its database (§3) | `authelia/storage-key` | Generated |
| State-backend CA private key | `state-backend/ca` | Generated |
| The sealed-secrets controller's sealing key, with its certificate (§3) | `sealing/key` | Generated |
| age identity for pg_dump encryption | `backup/age/<generation>` | Generated |
| Private key of the dispatch App (§3) | `github/dispatch-key` | Console |
| Private key of the trigger App (§3) | `github/trigger-key` | Console |
| Private key of the alerts App (§3) | `github/alerts-key` | Console |
| Claude Console API key of the model gates (§3) | `anthropic/gates-key` | Console |

Two things are called a generation on that table, and they are not the
same: `backup/age/<generation>` names the *backup* generation
(state-backend.md §5), which is part of the label, and each such label
holds one identity for its lifetime — so its escrow has one generation
of its own, and rotating the backup key means a new label rather than a
new generation under the old one.

**A row whose Origin is Console is not generated here.** Its value is
made in a provider's console, disclosed once, and created by no API of
that platform: a GitHub App's private key on the App's own settings
page, and the model gates' API key in the Claude Console. What this
side does is take it as it stands and escrow it, which is the same
ciphertext, the same generations and the same recovery as everything
above. It is here rather than in the kit because it mints nothing the
credential tree derives from, and a kit row that a consumer reads would
make every kit rotation owe that consumer a redelivery (§2). What the
registry buys such a row is that a lost slot is refilled from a
ciphertext instead of by another visit to that page; what it does not
buy is reproducibility — losing the ciphertext costs a new key there,
not the credential.

That table is the whole of it: **only durable roots are escrowed.** A
generated value earns a row by being one whose loss loses data or
forces a production rotation, and which nothing upstream can re-mint. A
console-made one earns it on that second test alone: no seed can mint
it, so the registry is the only home for a copy that the kit's own
rotation does not have to hand out again. Leaf
certificates under the state-backend CA fail the second test — their
keys are generated at issuance and never escrowed, because the CA
re-issues them (§3) — and so do the secrets a *program* generates,
restic repository passwords among them: Pulumi state already stores
those (rule 6), and escrowing them would buy nothing. The drill age key
fails it too, for the same reason from the other side: every dump it
opens is also encrypted to an escrowed generation, so losing it costs a
new key and a recipient swap rather than a byte of data.

**A per-application secret that passes the test is a row too** (§1
rule 8): it is escrowed, and `credentials` seals it from the escrow as
a Secret of its own, which is the one the application reads. Authelia's
storage encryption key is the instance. A backup of Authelia's database
opens with it and with nothing else, since the second factors and the
OIDC data in that database are encrypted under it, and nothing upstream
mints it again. Its generations are the key's history, so
`recover --generation` opens a backup taken under an earlier one.

**Being the newest does not make a generation of that key the current
one.** The database opens only with the generation it is encrypted
under, and a new one is of use only once the operator has re-keyed the
database to it, which no command here does. What `generate` and `seal`
do about it is in their rows of §4, and the order in which the key is
replaced is in §4.2. `recover` does nothing about it: it hands out the
newest unless `--generation` names another, whichever the database is
under. A generation nothing is under, left by a replacement that went no
further or filed by hand, may stay where it is. Where it is the newest,
its file may be removed by hand.

A per-application secret that fails the test is escrowed nowhere. One
`credentials` seals afresh is a row with a command and no escrow (§1
rule 8); a ported one is no row, and the bullet on ported ciphertexts
below says what each kind of those costs when it is lost.

Consequences, all deliberate:

-   **Generation and escrow are one act.** No command produces a random
    secret without committing its ciphertext in the same run, so a
    secret that reached a slot but not the registry is a state the
    scripts do not create and `credentials derived check` (§4) exists to
    catch. A value born outside that path — one a predecessor hands
    over, or one that predates the model — joins the registry by being
    imported as a generation, not by being replaced (§4.2).
-   **What is escrowed opens with the kit in hand.** Every write to the
    registry — a generation, an import, a recorded console key —
    derives the recovery recipient from the identity the kit holds, and
    refuses before anything is drawn or encrypted unless
    `escrow/RECIPIENTS` names it. The anchor is the kit rather than a
    second committed file because a checkout goes stale all at once: a
    clone that predates a kit rotation holds a recipients file, and any
    record beside it, that agree with each other and name the retired
    key, and only the kit in hand says otherwise. So that clone, and a
    retired kit run against a current registry, are refused rather than
    filing a generation only the retired key opens; a retired kit run
    against a clone as stale as itself agrees with it, and its
    destruction (§4.2) is what ends that case. A recipient beside the
    kit's — a second custodian's — is not refused, and every write
    names it: the rule proves the kit opens what is written, not that
    nobody else can.
-   **Nothing reads escrow at runtime.** Opening a ciphertext needs the
    recovery private key, which is in the kit and nowhere else, and it
    happens only inside an operator's command (§2.1) —
    Authelia's storage key is read by a running server, the key that
    could open its escrow never is. That is what keeps §1's rule 4 true
    of the widest-scoped row in the register: it opens every escrowed
    label at once, and it is consumed by nothing.
-   **Rotating the kit is not rotating production.** The value in the
    slot is random, so re-encrypting its escrow to a new recovery key
    changes nothing any consumer sees. This is the property a derived
    secret cannot have: a value computed from a stored seed *is* a
    function of that seed, so replacing the seed for custody reasons —
    a new kit, a new custodian, a stick out of its envelope — replaces
    the stack passphrase (re-encrypting every stack under it) and the
    state-backend CA (a reissue and a replacement of the box,
    state-backend.md §7.1) along with it. Escrow separates the two
    events: rotating one credential is a new generation of one label
    adopted by one consumer (§4.2), and rotating the kit is
    re-encryption and nothing else.
-   **The ciphertexts are committed to a public repository on
    purpose**, for the same reason `Pulumi.<stack>.yaml` is (rule 6):
    what protects them is the recovery private key, and a registry that
    travels with the repository is one a clone already carries. It
    also fixes the blast radius — a leaked recovery private key is a
    leak of every escrowed label at once, which is why §4.2 treats it
    as a full production rotation.
-   **State is therefore a data-safety dependency, not a
    convenience.** A restic repository's password exists only in state
    and in the SealedSecret rendered from it. Lose both the backend and
    its dumps and the backups survive with nothing to open them —
    which is why the recovery chain (kit → recovery key →
    `escrow/backup/age/<generation>` → the dump in B2 → state) is
    designed to be drilled rather than assumed (operations.md §4,
    which says how to read whether a drill runs). By hand, the
    rehearsal of physical/state-backend.md §7.3.1 takes the chain with
    the kit, and holds the record of its runs.
-   **Escrow constrains no algorithm.** An escrowed key is generated
    the way its consumer wants it and stored as the bytes it is, so the
    state-backend PKI's curve and age's X25519 are each their own
    design's choice (state-backend.md) rather than a consequence of how
    the kit stores them.
-   **The sealed-secrets sealing key is escrowed, and the cluster
    holds what the escrow holds.** It is an RSA key under a
    self-signed certificate, filed with that certificate as one value
    under `sealing/key` (§3), and the controller's own renewal is off
    ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1),
    so the key changes only when a generation is filed here. Every
    SealedSecret `credentials` seals opens with it and with nothing
    else, and every ported one will once the decommission re-seals it
    (the bullet below); nothing upstream makes it again, which is the
    test above. It is also what the rule of
    [cluster/nodes.md](cluster/nodes.md) §5 asks for, that nothing durable
    lives only in etcd. That section lists what etcd holds, and where else
    each of it is held.
    Its certificate is committed beside the generation it certifies, and
    `credentials derived sealing-key check` proves from a checkout and
    the kit, with no cluster, that every ciphertext a census row places
    on `main` opens under an escrowed generation. A cluster is given the
    generations by `credentials derived sealing-key restore`, which also
    holds the certificate its controller serves to the committed one, so
    a rebuilt cluster opens every ciphertext `credentials` sealed without
    anything being sealed again. A value `credentials` seals is held
    where it came from too — escrowed, re-mintable, in the stack
    configuration or state it was recorded or generated into, or in the
    console that made it — so the sealing key is not its only root, but
    for **a value carried from the legacy cluster**: one `credentials`
    seals whose only other copy goes with the legacy cluster, and which
    is held nowhere outside the cluster once that is gone. Such a value is escrowed nowhere on
    purpose: it guards no data, so losing it costs its replacement and
    nothing else. Today's instances are the mail relay's DKIM key,
    whose replacement is a new key minted in the cluster under a new
    selector, published beside `k8s` before any mail is signed with it
    ([declarative/workloads.md](declarative/workloads.md) §5), and
    Grafana's OIDC client, whose replacement is a new secret in the
    portal's registration of the client, recorded again by its
    `record`.
-   **For a ciphertext ported from the legacy cluster, the sealing key
    is the only root once the legacy cluster is gone.** Each opens with
    the legacy sealing key carried into the cluster
    (cluster/migration.md §1 item 5, declarative/workloads.md §5). The
    legacy cluster holds a value's plaintext until the retirement of the
    legacy application that reads it (cluster/migration.md §0 rule 3),
    and the legacy sealing key until the decommission: until then, a
    rebuild of the cluster that is given the legacy cluster's context
    carries the key again, and every ported ciphertext opens as it did.
    One that is not given it opens none of them, and says so at its
    opening (operations.md §3.5 step 8). After the decommission, the
    plaintext is held by nothing but the ciphertext and the escrowed
    sealing key the decommission's rotation re-seals it under (rfc-008
    §5.8; the bullet above). What losing that key's every copy would
    cost is set by the value's class:
    -   **Issued by an account**: a value an account outside this
        system made, and makes again. That account is its second home,
        and a loss costs a visit to it. Today: the mail relay's Gmail
        login (`exim`), the mail proxy's OAuth client (`emailproxy`),
        and the Hentai@Home login (`hath`).
    -   **A random draw whose loss costs a redraw**: a value the legacy
        cluster generated whose loss loses no stored data, so it costs a
        sign-in or a restart. It is escrowed nowhere on purpose, by the
        precedent the DKIM key above sets. Today: the session, Redis,
        password-reset and OIDC signing secrets that make up the rest of
        `authelia`; the issuer key and the client pairs of
        `authelia-config`; the client halves in `matrix`,
        `immich-config` and `splitpro-auth`; splitpro's session secret;
        and immich's Redis password.
    -   **A durable root**: a value whose loss loses stored data and
        that nothing upstream mints again. It passes the test above, so
        it is a register row (§1 rule 8) and not a ported ciphertext at
        all: escrowed, sealed by `credentials` as a Secret of its own,
        and absent from the ported ciphertext that carries the rest of
        its application's secrets. Today: Authelia's storage
        encryption key, `authelia/storage-key`.

    A rebuild of the cluster after the decommission is given the
    escrowed sealing key by `credentials derived sealing-key restore`,
    so every re-sealed ciphertext opens as it did. Without that key, the
    first two classes are obtained again, by a visit or a redraw, and
    the third opens from its own label at any rebuild, with
    `credentials derived authelia-storage-key seal`.
-   **A retired recovery key owes nothing forward.** Rotating the kit
    re-encrypts every generation in the registry to the successor
    identity (§4.2), and no secret is a function of the key that
    wrapped it, so backups keep opening under the same age identities
    and the retired kit is destroyable as soon as that re-encryption is
    verified. There is no waiting period tied to the retention of
    anything.

## 3. Derived credentials

Everything here but a credential whose Slot is `none`, defined below, is
minted from a seed, generated and escrowed (§2.2), or generated by the
program that owns it, and delivered straight to the slot named in its
row, and none of it is copied by hand. None of the register is stored
offline — an escrowed secret's ciphertext is not the offline store.

The **Slot** column is written in a fixed vocabulary, so that it can be
checked rather than merely read: channels are separated by `·`, each
entry begins with its channel's term from `register_column` in the slot
map (`kluster/scripts/credentials/slots.py`), and an entry qualified
`pending` is a channel this register promises that nothing addresses
yet. A test holds the column against the map row by row, so a cell
cannot promise a delivery the code does not make. A `pending` qualifier
is held against the map row's reason **for that same channel**: the row
files each reason under the channel it is about, so a cell that defers
one channel while the row is waiting on a different one is drift rather
than a cell that reads well. Where a credential is several rows, a
channel one of them fills while another defers it is drift too — the
cell would say `pending` to an operator already being served. A
credential no channel holds — one carried by hand into a place that is
no slot, until a step deletes it — has `none` for its cell, with what
holds it in parentheses, and no row in the map; the test that holds the
column to the map lists it as one the map does not carry. A secret
pasted where a third party holds it (§1 rule 8) is of the same kind,
held there until it is drawn again.

| Credential | From | Scope | Slot | Consumer |
| --- | --- | --- | --- | --- |
| OCI API key (`physical`) | OCI seed key | Its own user, group and policy; administrator of the `physical` compartment, and in the tenancy `manage quota` and `manage usage-budgets` for the quota and the budget its guardrails declare in the root compartment, which reach the cap that limits it, and `manage compute-capacity-reports`, which reads what room OCI has; a stranger to everything else | Pulumi config secret | `physical` |
| OCI API key (state backend) | OCI seed key (`credentials derived oci-state-backend mint`) | The same shape, over the appliance's own compartment | Pulumi config secret (`state-backend`) | the `state-backend` stack, which builds its OCI provider with it (rfc-006 §4) |
| OCI API key (metrics reader) | OCI seed key (`credentials derived oci-metrics mint`) | Its own user, group and policy, whose one statement is `read metrics` in the `physical` compartment where the metric namespace is `oci_blockstore` or `oci_vcn`: the series OCI publishes for the block and boot volumes and for each VNIC, which name each volume and each VNIC by OCID alone. It reads no resource, no volume or VNIC included, holds nothing in the tenancy, and its policy lets it create, change or delete nothing. The excess, which the platform cannot scope away: like every OCI user it manages its own user credentials (§4.3), so a holder can add an API key to the reader's user, which carries the same statement and which the next mint retires | SealedSecret (`k8s-base`, `sealedSecrets.oci-metrics`, in the monitoring namespace) | the hourly pull of the volume and VNIC metrics into the monitoring stack's stores (`components.monitoring.oci_metrics`) |
| OCI API key (address reader) | OCI seed key (`credentials derived oci-address-reader mint`) | Its own user, group and policy, all in the state backend's compartment: `read public-ips`, and `inspect` on private IPs, VNIC attachments and instances — what follows the reserved address to the private IP, the VNIC and the instance it is assigned to. Never `read instances`: Oracle's Core Services policy reference puts `ListInstances` and `GetInstance` under that verb, and both return the instance's metadata, which carries the box's Ignition and the keys in it (`oci_iam.ADDRESS_READER_GRANT` cites the verb each type needs). It holds nothing in the tenancy, and its policy lets it create, change or delete nothing. What a holder learns is the identifiers of the public IPs, private IPs, VNIC attachments and instances in the state backend's compartment (and any compartment under it): today the state backend's own, which the committed checkpoint already publishes. The excess, which the platform cannot scope away: like every OCI user it manages its own user credentials (§4.3), so a holder can add an API key to the reader's user, which carries the same statements and which the next mint retires | SealedSecret (`k8s-base`, `sealedSecrets.oci-address-reader`, in the monitoring namespace) | The cluster's hourly reading of the state backend's reserved address against the instance the checkpoint on `main` records, the CronJob `state-backend-checkpoint`, which mounts the Secret (state-backend.md §6) |
| Cloudflare token (zones) | CF seed token | DNS edit, this installation's zones only | Pulumi config secret | `dns`, `k8s-base`, `apps`, each opening its own Cloudflare provider with it for the records it declares: `dns` for the records that belong to no application, `apps` for the public records declared beside each application, and `k8s-base` for those of the platform's own interfaces, Grafana's |
| Cloudflare token (DNS-01) | CF seed token (`credentials derived cloudflare-dns01 mint`) | DNS edit and zone read on the zones the cluster serves — the primary zone, and every zone a route publishes in (`conventions.routes.served_zones`). The excess, which the platform cannot scope away: cert-manager edits only `_acme-challenge` records, and Cloudflare scopes a token to zones rather than to records within one, so the token can edit every record in those zones | SealedSecret (`k8s-base`, `sealedSecrets.cloudflare-dns01`, in cert-manager's namespace) | cert-manager's cluster issuer |
| Cloudflare token (gateway ACME) | CF seed token | DNS edit on the primary zone, the one the gateway's own vhosts are served under. The excess: the token in the slot carries `ucw.phd` as well until it is minted again, at the end of Wave D's soak ([physical/gateway.md](physical/gateway.md) §1.5) | Pulumi config secret (`physical`) · device secret (caddy's token file) | the gateway's caddy, written onto the device by `physical` |
| Cloudflare token (gateway dynamic DNS) | CF seed token (`credentials derived cloudflare-gateway-dyndns mint`) | DNS edit and zone read on `ucw.phd` alone, the zone of the dynamic-DNS host names it is for (`conventions.hosts.ddns_entries()`, today `homelab.h.ucw.phd` and `worker.wan.ucw.phd`). The excess, which the platform cannot scope away: it is for those hosts' `A` and `AAAA` records, and Cloudflare scopes a token to zones rather than to records within one, so a holder can edit every record in the zone. Because `home.front.unlimited-code.works` aliases `worker.wan.ucw.phd`, a holder can point that host at a machine of their own, and with it every `SiteForward` name aliased to the home site's front, be issued certificates for those names, and read what is sent to them. An SSH-reachable host's name it can only make lead nowhere, since the client holds the host's key. It reaches no record of `unlimited-code.works`, which is why it is a token apart from the ACME one | Pulumi config secret (`physical`, `gatewayDyndnsToken`) · device secret (the dynamic DNS daemon's token file) | `kluster-ddns` on the gateway, which reads the token from a root-`0600` file under `/data/custom/ddns/` delivered by `physical` through `DevicePersistence` — outside the network controller's database and its autobackups (physical/gateway.md §4.2 rule 9) |
| B2 management key | B2 seed key | Bucket/key/lifecycle admin, **no file capabilities** | Pulumi config secret | `physical` |
| B2 management key (state backend) | B2 seed key (`credentials derived b2-state-backend-management mint`) | The same capabilities as the one above, under a key name of its own, so that neither row's mint retires the other's key | Pulumi config secret (`state-backend`) | the `state-backend` stack, which declares the appliance's dump bucket and dump key with it (rfc-006 §4) |
| B2 writer keys | B2 seed key (via `physical`) | Prefix-scoped, **no `deleteFiles`** — deletes degrade to lifecycle-purged hides (audit H4). The keys whose consumer keeps a store, VolSync, CNPG barman and the VictoriaMetrics stores' `vmbackup`, are `list+read+write`; the etcd snapshots' is `writeFiles` alone, all its uploader asks for, so nothing that holds it can list or read a snapshot. The keys whose consumer keeps a store — VolSync, barman and `vmbackup` — also hold `listBuckets`, without which B2's S3 API answers a read of a missing name with 403 rather than 404 and the store's first backup fails (storage.md §4). The excess that grant carries: a read of the bucket's own settings — its type, its bucket info, its CORS and lifecycle rules — and nothing on files, nothing beyond the bucket, and no write. The barman keys are on the databases' bucket, and the others on the shared bucket (storage.md §4). | Pulumi state (`physical`, `backup_keys`, by scope) · SealedSecret (`sealedSecrets.writer-<scope>` in the stack that declares its consumers, by `credentials derived b2-writer seal`: one per family of each namespace `conventions.backup.BACKED_NAMESPACES` names, in `apps`, or `k8s-base` for `monitoring`, sealed namespace-wide; and the etcd snapshots', `writer-etcd` in `k8s-base`, in the etcd backup's namespace, sealed strict) | restic/barman, `vmbackup` and `vmrestore`, and the hourly etcd snapshot (`components.backup.etcd`, storage.md §5); and `backup-bucket hide` on a workstation, which reads a backed namespace's keys out of `physical`'s state to hide a claim's repository or a database's archive (storage.md §5) |
| B2 reader key (etcd snapshots) | B2 seed key (via `physical`) | `listFiles + readFiles` on `etcd/` and nothing else: no write, so whatever runs with it cannot plant the object a recovery takes for the newest snapshot, and no `listBuckets`, since its consumer downloads a file it has just listed | Pulumi state (`physical`, `backup_keys`, under `etcd-reader`) · SealedSecret (`k8s-base`, `sealedSecrets.reader-etcd`, in the etcd backup's namespace, sealed strict, by `credentials derived b2-reader seal`) | the daily etcd restore-verify in the cluster (cluster/storage.md §5), which lists `etcd/` and downloads the newest snapshot with it; and `etcd-snapshot fetch` on a workstation, which reads it out of `physical`'s state and takes a snapshot out of the bucket for a recovery (operations.md §3.7) |
| B2 dump key (micro) | minted through the `state-backend` stack, with its own B2 management key; rotated by a generation bump in its configuration | `writeFiles` alone, dump prefix | Pulumi state (`state-backend`, its committed checkpoint) · on-box (Ignition) | state-backend pg_dump timer |
| B2 freshness key (state dumps) | B2 seed key (`credentials derived b2-freshness-dumps mint`) | `listFiles` alone, confined to the dump prefix of the appliance's bucket: names, never a byte | SealedSecret (`k8s-base`, `sealedSecrets.b2-freshness-dumps`, in the `monitoring` namespace) | The cluster's hourly dump-age check, the CronJob `state-backend-dumps`, which reads the Secret (state-backend.md §6) |
| AWS management key (archive bucket) | AWS seed access key (`credentials derived aws-archive-management mint`) | On the archive bucket alone, by its own IAM user: create it, read each of its settings, and write its versioning, lifecycle, public access block, ownership controls and tags. No object is read, written or deleted with it, and no bucket deleted. The excess, which the platform cannot scope away: `ListBucket`, which the provider's first read of a bucket is authorized by, also lists the objects' names. It can shorten the lifecycle that keeps old versions, and every run of a pull request holds it, since `apps` is previewed there (§1 rule 6); such a run is a trusted writer's (threat-model.md §3.1) | Pulumi config secret (`apps`, `awsAccessKeyId` and `awsSecretAccessKey`) | `apps`, whose program declares the bucket with it |
| AWS writer key (archive bucket) | AWS seed access key (`credentials derived aws-archive-writer mint`) | On the archive bucket alone, by its own IAM user: list it, its versions and its unfinished uploads; put, get and restore objects, and get an old version of one; delete an object. **No `DeleteObjectVersion`**: what it deletes or overwrites stays behind as a version, for as long as the bucket's lifecycle keeps one, and it can change neither the lifecycle nor the versioning | SealedSecret (`apps`, `sealedSecrets.writer-archive`, in the immich namespace, sealed namespace-wide) | VolSync's movers, which back immich's library up into the bucket, the yearly cleaning of its repositories, and a restore by hand (operations.md §12.6) |
| GitHub App key (dispatch) | Made on the App's own page (no key API) | Signs a JWT for that App alone, which mints a per-run installation token carrying contents:write on `kluster`, the one repository the App is installed on. The residual: the key is a repository secret any same-repository job can read, and its token pushes non-workflow files to `kluster`'s unprotected branches and merges any `kluster` pull request whose required checks are green and that changes no workflow file — `main`'s protection requires checks and restricts nobody (threat-model.md §3.2). It writes no workflow file (no `workflows` permission; architecture.md §4.3). What it reaches counts as reachable by whatever can start a run that reads the key (threat-model.md §2.7) | escrow as `github/dispatch-key` · `kluster` repository secret (`DISPATCH_APP_PRIVATE_KEY`) | `sdk-regenerate.yml`, whose push onto a renovate branch is the App's act so that the pushed head's runs start on their own (ci.md §3) |
| GitHub App key (trigger) | Made on the App's own page (no key API), and escrowed and sealed by `credentials derived github-trigger-key record` | The same, for a per-run installation token carrying actions:write on `kluster`. The residual: the sealed copy opens to whatever opens the cluster, an unmerged ref's run among them (threat-model.md §3.1), and the Actions write its token holds (threat-model.md §2.7) is accepted (threat-model.md §4) | escrow as `github/trigger-key` · SealedSecret (`k8s-base`, `sealedSecrets.github-trigger-key`, in the monitoring namespace, sealed from the escrow) · ops-repo secret (`TRIGGER_APP_PRIVATE_KEY`) | Weekly drift trigger, the ops repo's `drift-trigger.yml`, from the repository secret; nothing in the cluster reads the sealed copy yet (`SealedValue.unread`) |
| GitHub App key (alerts) | Made on the App's own page (no key API), and escrowed and sealed by `credentials derived github-alerts-key record` | Signs a JWT for that App alone, which mints a one-hour installation token carrying issues:write on `kluster-ops`, the one repository the App is installed on: that repository's issues, their comments and their labels, and no contents, no Actions, no workflows and no other repository. The residual: whatever the cluster holds, an unmerged ref's run holds too (ci.md §3), and any same-repository job of `kluster` reads the repository secret, so such a run reads and writes the ops repository's issues, accepted (threat-model.md §4) | escrow as `github/alerts-key` · SealedSecret (`k8s-base`, `sealedSecrets.github-alerts-key`, in the monitoring namespace, sealed from the escrow) · `kluster` repository secret (`ALERTS_APP_PRIVATE_KEY`) | the issue receiver in the monitoring namespace, and the commenter in its pod, which mints a token of its own from it to comment on an alert's issue, each of which reads it from the Secret (cluster/architecture.md §4.3), and no rendered configuration carries it; the alert producer (`alert.yml`), to which the `alert` job every workflow on `main` ends in (ci.md §3) hands the key, and which writes the alert's issue in `kluster-ops` |
| GitHub token (runners) | Made on the account's page, by hand (no token API), and taken and sealed by `credentials derived runner-registration record` | A fine-grained personal access token of the operator's account, confined to the neighboring project's repository, by which GitHub registers that project's runners. It has no end (below the table). The excess, which GitHub cannot scope away: within that repository it changes the settings, the rules and who has access, and deletes it. Whatever opens the cluster opens it, an unmerged ref's run among them, accepted (threat-model.md §4) | SealedSecret (`apps`, `sealedSecrets.runner-registration`, in the `runners` namespace) | the controller of the runner scale sets, which registers the set with it, and the set's listener, to which the controller copies it in a Secret of the `arc-systems` namespace. A token that GitHub no longer takes shows as the alert `RunnersListenerAway` (operations.md §13.10) |
| overlay CI member identities (`ci-physical`, `ci-dns`) | generated in-state (`zerotier_identity`) | One per joining stack, `ci`-tagged and flow-rule-confined (gateway.md §2.3) | CI env | CI per-run join |
| Claude Console API key (model gates) | made in the Claude Console (no key API), in the organization the Max plan's monthly API credit is linked to, and escrowed as `anthropic/gates-key` by `credentials derived anthropic-gates-key record` | Calls the Messages API as that organization: it spends the organization's credit, up to the monthly spend limit the Console sets on it, and reads nothing of this system. The excess, which the platform cannot scope away: a holder can call any model the key's workspace allows, and reach whatever else an API key of that workspace reaches, its uploaded files and its batches among them | escrow · desktop secret store · workstation slot (a machine with no store) | every `dispatch` command that asks a model gate, on the dispatcher's workstation, which asks each gate's question with it (framework/model-gates.md §1.5): today `dispatch gates` and `gates calibrate`, and `claim` of a brief. Nothing else reads it: no CI job runs a gate |
| Pulumi stack passphrase | generated, escrowed as `pulumi/passphrase` | Decrypts the config secrets and the state secrets of every stack but `physical` and the operator stacks | escrow · CI env (every Environment but `physical-plan` and `physical`) · workstation slot | every `pulumi` run but those of `physical` and the operator stacks |
| `physical` passphrase | generated, escrowed as `physical/passphrase` | Decrypts the configuration and the state secrets of `physical`, whose provider credentials can root the gateway, and nothing else | escrow · CI env (`physical-plan` and `physical` alone, the Environments that take protected branches only, as their `PULUMI_CONFIG_PASSPHRASE`) · workstation slot | every run of `physical`: its CI jobs, the `credentials` commands that reach its configuration or its state, `perf record`'s read of the control planes' addresses, and a run by hand (§4.4) |
| Operator passphrase | generated, escrowed as `operator/passphrase` | Decrypts the configuration and the state secrets of every operator stack, since a stack's state is encrypted under its configuration's salt — `github`'s configuration and its state in the backend, and `state-backend`'s configuration and committed state, today — and nothing else | escrow · desktop secret store · workstation slot (a machine with no store) | every run of an operator stack, through the `operator-stack` driver, and the `credentials` commands that reach an operator stack's config |
| State-backend CA | generated, escrowed as `state-backend/ca` | Issues every certificate below | escrow (private half) · on-box and every bundle (the certificate) | certificate issuance |
| State-backend certificates (server, `ci`, `operator`, `upkeep`) | issued from the CA, keys generated at issuance and never escrowed; the `upkeep` leaf by `credentials derived state-backend-upkeep seal` | The server's: TLS for the appliance's reserved address. A `ci` or `operator` client's: logs in over TLS as the role its CN names, into `pulumi_state` alone — a `NOSUPERUSER` member of the role that owns the state, holding `CONNECT` on that database and `USAGE` and `CREATE` on its `public` schema, which the box's own initialization grants, and ownership of the table Pulumi's backend keeps its objects in (physical/state-backend.md §2). The excess, which the platform cannot scope away: the backend refuses to open without owning its table, so either of those certificates can drop or rewrite any stack's state, `github`'s included, and `CREATE` lets it add tables beside it. The `upkeep` client's: logs in over TLS as `upkeep`, into the pooler's transaction entry of `pulumi_state` alone — a `NOSUPERUSER` role that is no member of the owning role, holding `CONNECT` on that database, `USAGE` on its `public` schema, and `SELECT` and `DELETE` on the state table by a default privilege of the owning role, so it inserts, updates, truncates, drops and creates nothing, large objects included, whose creation the box revokes from every role (§2 there). Its excess: it can delete any row, a checkpoint included, and read every value, and since `DELETE` carries the right to lock the table, it can hold a lock on the table that stalls every stack's run until its transaction ends. Every secret in a value is ciphertext under a passphrase the cluster does not hold; a deleted checkpoint stops its stack's next run by name, and the nightly dump still holds it. Bounding the delete by row would take a row-level policy on a table the backend creates at its first open and a restore creates again, so the box would declare the backend's schema. Every leaf stays valid until it expires, with nothing short of a new CA to revoke it (§3 there) | on-box (server) · CI env · workstation slot (the `operator` bundle) · SealedSecret (`k8s-base`, `sealedSecrets.state-backend-upkeep`, in the `state-upkeep` namespace: the `upkeep` bundle) | Pulumi state access; for `upkeep`, the state table's daily upkeep in the cluster, which lands after the ciphertext (§1 rule 6) |
| State-backend server key (`state-backend` stack) | issued from the CA by `credentials derived state-backend-server issue`, never escrowed | TLS for the appliance's reserved address, the same key across the box's replacements; the certificate and the CA's certificate sit beside it in the configuration in the clear | Pulumi config secret (`state-backend`) | the `state-backend` stack, which renders it into the box's Ignition (rfc-006 §4) |
| State-backend SSH host key | drawn by `credentials derived state-backend-host-key generate` and escrowed nowhere: a lost one costs a fresh draw and a replacement | The appliance's sshd identity, the same key across the box's replacements; its public half is committed as `src/kluster/lib/state_backend/machine/host-key.txt` | Pulumi config secret (`state-backend`) | the `state-backend` stack, which renders it into the box's Ignition and refuses to plan while its public half is not the committed one (rfc-006 §4); `state-backend ssh` pins the box to that public half |
| age backup identity | generated, escrowed as `backup/age/<generation>` | Decrypts state-backend pg_dumps and the etcd snapshots, each encrypted to the backup window's generations (physical/state-backend.md §5), whose public halves `k8s-base` declares as the snapshot job's recipients | escrow · on-box (public half, a Butane recipient) | micro cron, the hourly etcd snapshot, a restore run from the kit |
| Drill age identity | generated by `credentials derived drill-age-identity generate` and escrowed nowhere: the same generator as the backup identities (`age-keygen`), outside the generations | Its contract is the newest dump alone, with retention coverage left to the escrowed generations; what it *opens* is every dump written since it became a recipient and still in retention, whose payload secrets stay under the stack passphrase | ops-repo Environment (`drill`, the private half, as `DRILL_AGE_IDENTITY`) · on-box (the public half, the Butane recipient after the backup generations, read from `src/kluster/lib/state_backend/machine/drill-recipient.txt`) | Quarterly rebuild drill (state-backend.md §7.3) |
| etcd drill age identity | generated by `credentials derived etcd-drill-age-identity generate` and escrowed nowhere: the same generator as the backup identities (`age-keygen`), outside the generations, and a key of its own rather than the drill age identity, whose contract is the newest dump alone (rule 4) | Decrypts the etcd snapshots written since it became their recipient and still in retention, each of which also opens with an escrowed generation; its contract is the newest snapshot alone. Its public half is committed as `src/kluster/conventions/etcd-drill-recipient.txt` | SealedSecret (`k8s-base`, `sealedSecrets.etcd-drill`, in the etcd backup's namespace) | the daily etcd restore-verify in the cluster (cluster/storage.md §5), which decrypts the newest snapshot with it |
| restic repo passwords | generated in-state (`claim`, and `nas_claim` for a backup in the archive bucket) | Per-claim repos | Pulumi state (`apps`) · SealedSecret (via the same, in each backed claim's namespace) | VolSync; for a repository in the archive bucket its yearly cleaning as well, and a restore by hand (operations.md §12.6) |
| Talos machine secrets + talosconfig | generated by `physical` | Cluster PKI roots | Pulumi state · workstation slot (the talosconfig alone, at `~/.talos/kluster`, written by `credentials derived sync --only talos`) | Talos ops: a workstation's `talosctl`, with `perf` and `drill`; and the jobs that read Kubernetes against its pin — the deploy chain's `plan-physical` and `up-physical`, and `drift-physical` — each of which reads the talosconfig out of `physical`'s state under `physical`'s passphrase into a `0600` file for its run (`kluster.scripts.kubernetes_upgrade`, framework/ci.md §3) |
| kubeconfig | `physical` output | cluster-admin | Pulumi state · Pulumi config secret (`k8s-base`, `apps`, copied in by `credentials derived sync --only kubeconfig`) · workstation slot (`$XDG_CONFIG_HOME/kube/kluster`, written by the same run) | `k8s-base` and `apps`, each opening its Kubernetes provider with the copy in its own configuration; on the workstation, `kubectl`, `perf` and `drill`; and the jobs that read Kubernetes against its pin, from `physical`'s state as they read the talosconfig (the row above) |
| UDM SSH key, libvirt SSH identity | installed by automation on each side: the gateway's `AuthorizedKeys` keeps the UDM key on the device (physical/gateway.md §1.4), aconfmgr provisions the homelab host's dedicated service user together with its key (physical/homelab-host.md §4) | device-file push (host key pinned) / `virsh` as a `libvirt`-group user | Pulumi config secret; the UDM key's public half is a constant | `physical` |
| UniFi API key | Dedicated local admin | Network API | Pulumi config secret | `physical` |
| AdGuard API credentials | Drawn by the operator (no console makes it; `credentials derived adguard record` delivers it), and made each instance's account by the first-run setup the `dns` stack runs on it | The admin account of both instances, and with it their whole configuration: AdGuard Home has no scoped API (audit M6) | Pulumi config secret (`adguardUsername`, `adguardPassword`) | `dns`, which sets each instance up with it and configures both |
| ZeroTier Central API token | Made in the Central console; Central's token API mints none narrower (below the table) | The whole Central account: the installation's network, its members and its flow rules. The excess, which the platform cannot scope away: a holder can add tokens to the account (`POST /user/{userID}/token`), each as broad, and deleting the token it was handed does not retire them | Pulumi config secret (`zerotierApiToken`) | `physical` |
| GitHub admin token | Made in the GitHub UI (no token API) | A fine-grained token on the account, confined to the repositories `conventions.forge` declares and to the repository permissions the calls made as it need (the set is below the table) | Pulumi config secret (`githubAdminToken`) | `github`, and every `credentials` command that pushes a GitHub secret as it: `derived sync`, `derived drill-age-identity generate`, and the mints that push their own carriers |
| BGP session password | Drawn by the operator (no console makes it; `credentials derived bgp record` delivers it) | One BGP session, the gateway↔worker peering (cluster-infra.md §2): an MD5 password both ends are configured with | Pulumi config secret (`gatewayBgpPassword`) · device secret (the site's BGP configuration, held by the gateway's controller and carried in its autobackups) · SealedSecret (`k8s-base`, `sealedSecrets.bgp-password`, Cilium's `authSecretRef`) | `physical`, which writes it into the site's BGP configuration; Cilium BGPv2 on the worker |
| Alertmanager webhook ID | Home Assistant (`credentials derived alert-webhook record`) | One notify endpoint, the automation that reads alertmanager's own body — the tier, the summary and the playbook off each alert — and pushes an `urgent` one (operations.md §4). Only the id is sealed: the SealedSecret renders the URL from `conventions.HOME_ASSISTANT`'s address, Home Assistant's port and webhook path, and the id, a direct post to Home Assistant's own address, never its name or a relay (operations.md §4), so a moved address is a change to the convention and no new seal | SealedSecret (`k8s-base`, `sealedSecrets.alert-webhook`, in the monitoring namespace) | alertmanager, through the VictoriaMetrics operator's `url_secret` |
| Sealing key | The escrow, as `sealing/key`. Generation 1 is the cluster's own key, which its controller drew, taken in by `credentials derived sealing-key import`; a later generation is drawn by `generate --rotate`, of the kind the controller draws for itself | Opens every SealedSecret `credentials` seals, at whatever scope it was sealed, and every ported one once the decommission re-seals it (§2.2). Its certificate, the public half, is committed as `src/kluster/conventions/sealing-certificate.pem`: it expires ten years after its generation was drawn, and nothing is sealed to it after that | escrow as `sealing/key`, the certificate and the key as one value · controller key Secret (one per generation, in the controller's namespace, written by `credentials derived sealing-key restore`); during a `drill rebuild`, that run's holder as well, which is no slot (§1 rule 6) | the sealed-secrets controller, which reads each generation at its start; and `credentials derived sealing-key check`, which opens with it every ciphertext a census row places on `main` |
| Legacy sealing key | The legacy cluster's sealed-secrets controller, which draws one every 30 days and keeps them all. Each whose certificate starts before generation 1 of `sealing/key` is carried by hand, at the hand-over to the first wave ([cluster/migration.md](cluster/migration.md) §1 item 5) and again at a rebuild of the cluster before the decommission, whose loss of etcd takes them, where the run names the legacy cluster ([operations.md](operations.md) §3.5 step 8), each time by a pipe between the two clusters' API servers that writes it to no file | Opens every ciphertext ported from the legacy cluster ([declarative/workloads.md](declarative/workloads.md) §5); a controller holding it can seal to it, so the certificate the controller serves is confirmed as the cluster's own after the carry | none (the controller's own namespace, beside the cluster's own key; deleted by the decommission's re-sealing) | the sealed-secrets controller |
| Authelia storage encryption key | The escrow, as `authelia/storage-key`; drawn by `generate` for an Authelia with no database yet, and by `generate --rotate` as the first step of replacing it (§4.2) | Encrypts the second factors and the OIDC data in Authelia's database, so a backup of that database opens with it and nothing else | escrow as `authelia/storage-key` · SealedSecret (`apps`, `sealedSecrets.authelia-storage-key`, in the serving-system namespace, sealed from the escrow) | the Authelia server |
| DKIM private key (exim) | The legacy cluster's `cert-dkim-exim` Secret, carried rather than minted (`credentials derived dkim-exim record`) | Signs mail as every mail zone's `k8s` selector, whose published public half is `conventions.DKIM_K8S` | SealedSecret (`apps`, `sealedSecrets.dkim-exim`, in the mail-system namespace) | exim |
| Grafana OIDC client | The legacy cluster's `prometheus-grafana-oauth` Secret, carried rather than minted (`credentials derived grafana-client record`) | Proves Grafana to the portal as its client, `grafana` in `conventions.sso.CLIENTS`, whose groups decide who signs in through it; the pair opens nothing else | SealedSecret (`k8s-base`, `sealedSecrets.grafana-client`, in the `monitoring` namespace) | Grafana, which the monitoring component signs in through the portal with it, from the client `k8s-base` hands it |
| qbittorrent API key | drawn by `credentials derived qbittorrent-api-key generate` and escrowed nowhere: `qbt_` and 28 characters of the alphabet the server draws its own keys from, the form the server takes | Admits a request to the whole of the qbittorrent server's API, from anywhere: the API is open to the internet, with no gate in front (declarative/workloads.md §4), and it runs a program as the server's user, over the whole NAS export. There is one key for every caller, so taking it back from one takes it from all | SealedSecret (`apps`, `sealedSecrets.qbittorrent-api-key`, in the qbittorrent namespace) | the qbittorrent server, whose settings merge writes it into the profile before the server starts, so the server holds it in the clear in its profile, and so in the profile's backups; `qui`, the torrents' page, which keeps it encrypted in its pod's own state; seedwatch; and, outside the cluster, the app on the operator's phone and, from Home Assistant's release 2027.1 on, its entry, where the operator enters it ([operations.md](operations.md) §10.7). Each sends it as `Authorization: Bearer` |
| Connector client secret | drawn by `credentials derived connector-secrets generate`, one for each agent surface of `conventions.sso.CONNECTORS`: 64 letters and digits, shown once and escrowed nowhere (§1 rule 8) | Proves the surface to the portal as its client, and with it the surface turns a sign-in, or a refresh token of its own, into access tokens for the one resource server its row names. It starts nothing without a person's sign-in at the portal, under the row's own grant | none (the connector's settings at the surface's vendor, or the surface's own configuration file on the operator's machines, pasted there in the sitting that draws it) | the surface, at the portal's token endpoint |
| Connector client digests | the row above, digested by the run that draws it: PBKDF2 over SHA-512, the form the portal reads a client secret in; and, where the census says a surface's redirect address is sealed, that address, which its vendor makes and `credentials derived connector-secrets record-redirect` takes | A digest lets the portal check a secret and admits nothing itself. A redirect address opens nothing either, and is sealed because it carries an identifier of the operator's connector and this repository is public | SealedSecret (`apps`, `sealedSecrets.connector-secrets`, in the serving-system namespace) | the portal, which reads it at its start to register the connectors (`kluster.components.apps.authelia`) |
| Drill-environment credentials | OCI seed key and B2 seed key, one command (`credentials derived drill-credentials mint`) | The OCI key is its own user, group and policy: administrator of the `drill` compartment, which holds the drill's scratch box and nothing else, and a stranger outside it — no `--compartment` on this row, and no quota or budget guardrail on that compartment until `physical` declares one. The B2 key is `listFiles` and `readFiles` on the dump prefix alone, the writer's own prefix and nothing the writer may do | ops-repo Environment (`drill`: `DRILL_OCI_USER_OCID`, `DRILL_OCI_FINGERPRINT`, `DRILL_OCI_PRIVATE_KEY`, `DRILL_B2_KEY_ID`, `DRILL_B2_KEY`) | Quarterly rebuild drill (state-backend.md §7.3) |

Rows whose "From" is a seed rotate by re-running their subcommand.
Rows whose "From" is an escrow label rotate by generating the next
generation of that label (§4.2), which the row's own consumer then
adopts. Rows generated by a stack (Talos secrets, kubeconfig, overlay
identities) rotate with the resource that owns them, and a copy of one
in another slot follows by `credentials derived sync` for that row —
the kubeconfig's, the workstation's among them, when
`KubeconfigCopyExpiring` asks for it, about once a year: the Talos provider issues its client certificate again by
itself in whichever `physical` apply falls within its renewal window of
the expiry, and the alert fires inside that window, ahead of the expiry
of the certificate the copy in `k8s-base` carries. A copy past that
expiry shows as both stacks failing to authenticate to the API server
rather than as a refusal naming the copy
([operations.md](operations.md) §2.5). The talosconfig's copy, the
workstation's, follows by the same command, `--only talos`, and nothing
asks for it (§5.5). The client bundles
under the state-backend CA rotate by being issued again — `credentials
derived sync --only state-backend-certificates` for the `ci` one,
`state-backend bundle operator` for a workstation's — because their keys
are generated at issuance and kept nowhere. Nothing is retired by that:
the appliance authenticates the CA rather than a particular leaf, this
PKI has no revocation, and the certificate being replaced stays valid
until it expires. The drill age identity is the one row that rotates by
swap rather than by any of those, because its contract covers the newest
object rather than a retention window (state-backend.md §5):
`credentials derived drill-age-identity generate --rotate` overwrites
the Environment secret — with one slot, overwriting the old key *is*
deleting it — and the recipient on file; committing that file moves the
box's bill of materials, so the adoption window is `operator-stack
state-backend up --force --issue N`, which dumps the box, replaces it and restores
into the new one, and the drill opens the first dump written after it. Between the
overwrite and that dump the drill cannot open the newest object, which
is the cost of a one-slot design and is bounded by one nightly.
The DKIM private key rotates by none of these: it is carried from the
legacy cluster once and never rotated in place, and a new key goes under
a new selector (§2.2). Authelia's storage encryption key does not rotate
by a generation alone either: the server opens its database with a new
generation only once the operator has re-keyed that database to it, in
the order §4.2 gives.

**An ops-repo Environment secret's name carries its Environment as a
prefix** (`DRILL_AGE_IDENTITY`, and the five the drill-credentials row
holds). Inside a job an Environment secret shadows a repository
secret of the same name, and the ops repository holds both kinds —
the trigger App's key is a repository secret —
so the prefix is what keeps a workflow naming `drill` from silently
reading the drill's copy where it meant the repository's.

**A provider role is one shape.** The name a credential is minted under
and the whole of what it may do are a single value — `b2.Role`,
`aws.Role`, `cloudflare.Role` and `oci_iam.Identity` are that value in
each platform's own vocabulary: B2 capabilities and the bucket and
prefix they are confined to, S3 actions on a bucket and on its objects,
Cloudflare permission groups, OCI policy statements. A mint takes a role
rather than a name plus whatever permission constant is in scope, so a
name cannot reach a mint without its grant, and the **Scope** column
above is the register's reading of the same value. Which resources a
role is granted over is not part of it: the zones a token covers and the
compartment a key administers are this installation's to name at the
mint, while the role is the same wherever it is minted.

**A stack-generated row leaves Pulumi state only where a reader cannot
open that state.** The kubeconfig has three such readers: `k8s-base` and
`apps`, which are programs rather than workflows, and the workstation's
`kubectl`, which reads a file. The workstation's copy is its slot
outside `.credentials/` (§4.4), which the same sync writes `0600` and
leaves alone where it already holds the value. The talosconfig has one
such reader, the workstation's `talosctl`, and its slot is written the
same way (§4.4). A StackReference is
how a stack reads another's outputs, and it cannot carry the kubeconfig:
`physical` is encrypted apart from the two stacks reading it (§1 rule
6), and a StackReference keeps another stack's plain outputs and elides
the secrets it cannot decrypt, which the kubeconfig is. So it reaches
them through their own configuration, a config secret under the stack
passphrase in each, which `credentials derived sync --only kubeconfig`
copies out of `physical`'s state: reading it under `physical`'s
passphrase, writing it under theirs, and leaving a stack that already
holds the value untouched, so a stack file changes only when the
kubeconfig did. The copy is as reachable from a pull request as the rest
of those two stacks' configuration, which their previews open the cluster
with — the reach rfc-005 §5.1 accepts for them. The jobs that read
Kubernetes against its pin need no copy of either: they run in
`physical-plan` and `physical`, which hold `physical`'s passphrase, and
open its state themselves. No stack and no workflow is given a copy of
the talosconfig: the hourly etcd snapshot
speaks Talos with a certificate Talos issues it inside the cluster
(storage.md §5). The ZeroTier CI identities are the second
shape: a job joins the overlay before it can reach anything the LAN
holds, and that join is a workflow step rather than something a program
does, which is why theirs is a CI Environment secret. The backup
buckets' writer keys are the third: their readers are in the cluster,
VolSync's movers, CNPG's barman, the monitoring stack's `vmbackup`
and `vmrestore`, and the hourly etcd snapshot, so each leaves
`physical`'s state sealed. The one reader outside the cluster,
`backup-bucket hide`, reads a backed namespace's keys out of `physical`'s
state on a workstation, as `credentials derived b2-writer seal` reads all
of them, and holds them in its own process alone.
`credentials derived b2-writer seal` reads every key under
`physical`'s passphrase and seals it into the `sealedSecrets` of the
stack that declares its readers, at the path its row in
`conventions.sealed` derives: `apps` for an application's namespace, and
`k8s-base` for `monitoring`, a namespace the platform holds
(`conventions.sealed.WRITER_KEY_STACKS`), and for the etcd snapshots'
key (`conventions.sealed.ETCD_WRITER_KEY`). A configuration secret of
either stack would reach every pull request's preview (§1), and a store's
writer key reads every backup in its prefix: a `vmbackup` copy as it is, and a
restic repository beside its password. Each key is sealed **namespace-wide** rather than strict,
an exception to rule 6's strict seal, because one ciphertext serves
every repository Secret of its namespace, each under its own name
(declarative/workloads.md §3). The etcd snapshots' writer key is sealed strict,
like every other value: one Secret, in the etcd backup's namespace,
reads it. Which namespaces back up is the census
`conventions.backup.BACKED_NAMESPACES`: `physical` mints one key per
family of each from it, and the seal covers every namespace at once,
and the etcd snapshots' writer key beside them. `--only <value>` seals one key
alone, which is how each key whose readers `k8s-base` declares, the etcd
snapshots' and the one of `monitoring`, is sealed at the sitting that
seals the cluster's own values (§4.1 stage 11). The etcd snapshots'
reader key leaves `physical`'s state the same way, strict into
`k8s-base` (`conventions.sealed.ETCD_READER_KEY`), by a command of its
own, `credentials derived b2-reader seal`: it reads the snapshots back
and writes nothing, so it is no writer key, and a row or a command named
for writers would say it is.

**The archive bucket's writer key is no row of `physical`'s.** The
bucket is declared by the stack it serves, `apps`, and each of its keys
is minted from the AWS seed by a command of its own: no stack mints or
exports one. The writer key is sealed namespace-wide as the backup
buckets' are, since the Secret that carries it is a repository Secret,
under its claim's name.

**The OCI rows are one mint and two stacks.** Both are the same act — the
seed creates a user, the group that holds it and a policy confining that
group to one compartment, then mints the user's API key — and they differ
only in which stack the key is delivered into: `physical` and
`state-backend` are each a program that builds its OCI provider from a
Pulumi config secret before it can run. The `state-backend` stack's
configuration is under the operator passphrase and its state is committed
rather than kept in the backend it declares (framework/pulumi.md §3.3), so
its key needs no backend to exist first.

Scope is a compartment rather than a list of verbs, which is what makes the
two rows independent. Each user administers its own compartment, so what a
consumer may do there widens by declaring a resource in it rather than by
editing a policy, and a compromise of either key is confined to a boundary
the console shows.

**A resource OCI keeps in the root compartment is the exception**, because
no compartment boundary reaches it. The `physical` stack declares two, the
quota and the budget of its spend guardrails
(`components/cloud/guardrails.py`), which OCI keeps in the root compartment
whatever compartment they act on. So the `physical` key also holds, in the
tenancy, the two families Oracle authorizes those under, `manage quota` and
`manage usage-budgets`, and beside them only the capacity report below
(`oci_iam.TENANCY_POLICIES`; no other consumer holds any). Both are at
`manage` because no lower verb covers what a run does: Oracle grants
creating and updating a quota at `manage` alone, and deleting a budget's
alert rule likewise, which a run does when the roll of alert rules loses
one. That reach includes the cap that limits the key, since it can raise or
remove the quota and rewrite the budget and its alerts. The residual is
accepted, and threat-model.md §4 says against whom. A test holds every
resource `physical` declares in the root compartment against the families
this policy grants, so a new one declared without its grant fails there
rather than at the first `up`. `credentials derived oci-physical policy`
brings the live policy up to a change of these statements, with the key
left as it is.

**The third family is the compute capacity report**, `manage
compute-capacity-reports`: whether an availability domain has room for an
instance of a given size, which the rebuild drill reads before it
terminates anything ([operations.md](operations.md) §3.5). OCI takes such a
report in the tenancy's root alone, and `manage` is the only verb that
permits it. It permits nothing else: a report reserves nothing and changes
nothing, and tells the holder of the key what room OCI has.

**The compartment is part of the mint, not a prerequisite of it.**
`conventions.OCI_TENANCY.compartments` names one per consumer, and the mint creates
the one the tenancy does not have yet — which is what the seed's `manage
compartments` statement is for: a boundary the platform's API can make must
not become a console errand (§1 rule 5). The mapping carries the name, which
is a decision, and the `OCID`, which is the site fact that follows from
creating it; a compartment created for the first time is announced as the
line to record there and commit, because the consuming stack reads the `OCID`
from that file and refuses by naming the mint until it is written. The
appliance's compartment predates the model and carries the installation's
own name rather than a per-consumer one, so the mint adopts it exactly as
it adopts a user or a group that is already there. `--compartment`
overrides the mapping for a drill tenancy, where none of those names mean
anything.

**Two rows are here for their delivery rather than their birth.** The
UDM SSH key and the libvirt identity are prerequisites rather than
credentials this side creates: rule 7 is satisfied for them by
automation rather than by a `credentials` subcommand — the gateway's
`AuthorizedKeys` component keeps the public half installed on the
device (physical/gateway.md §1.4), aconfmgr provisions the host's
service user — so the only act on this side is the paste into
`physical`'s config. Rotating either is generating the pair, putting
the public half where that automation reads it, and that paste.

**Some are made in the console that checks them.** The UniFi API
key belongs to the appliance itself: the controller mints a key for a
dedicated local admin and shows it once. The ZeroTier Central token is the
same shape one layer out: an account token made in Central's web console is
what `physical` authenticates with, as broad as the account it belongs to
because Central offers nothing narrower. Central's API mints tokens too, with
`POST /user/{userID}/token` in its [legacy v1
API](https://docs.zerotier.com/api/central/legacy/), which the bridged
provider exposes as `zerotier.Token`; the request carries a token's name and
value and no scope, and is itself authenticated as a token of the account, so
a token it mints carries the whole account just as a console-made one does,
and so can mint more. **The GitHub admin token is another**, and the same
shape again: GitHub publishes no API that creates a personal access token, so
one made on the account's own settings page is what the `github` stack
declares the forge with. It is a **fine-grained** token whose resource
owner is the account (`conventions.forge.ACCOUNT`), with repository
access to exactly the repositories `conventions.forge` declares — today
`Aetf/kluster` and `Aetf/kluster-ops`, one of them private, both owned
by that account, as a fine-grained token requires of every repository it
covers. Its permissions are every repository permission a call made as
it needs — a call by the `github` stack, or by a `credentials` command
that pushes a GitHub secret as it. For a REST call, GitHub's
[table of the permissions each endpoint needs](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens)
says which. The branch-protection rule the stack declares goes through
GraphQL, which that table does not cover, and a repository's merge
settings are returned only to a token that can write its contents,
which no row of the table records. Today the set is, on every
repository the token covers:

-   **Administration**, read and write: the repository's own settings,
    its vulnerability alerts, the branch protection on `main`, and each
    Environment with its reviewer gate.
-   **Contents**, read and write: the merge settings on each repository,
    which GitHub returns only to a token that can write contents;
    without it, they read back as off, and every preview re-applies them.
-   **Issues**, read and write: the labels a workflow branches on
    (GitHub accepts **Pull requests** in its place).
-   **Variables**, read and write: the Actions variables a workflow reads.
-   **Actions**, read: reading an Environment back.
-   **Secrets**, read and write: the repository secrets pushed as it.
-   **Environments**, read and write: the Environment secrets pushed as
    it.

A resource the census gains can add to that set, and a gap shows up as
one of these: a REST call refused with `403 Resource not accessible by
personal access token`, where GitHub names the permission it needed in
an `X-Accepted-GitHub-Permissions` response header that the error
Pulumi prints does not carry; an error in the GraphQL response that
reads or writes the branch-protection rule; a `404` from a private
repository left out of the token's selection; and, for Contents, a diff
on the merge settings that never clears.

The token is fine-grained rather than classic because it reaches only
the repositories it names, where a classic token scoped `repo` reaches
every repository the account can. On those repositories it reaches
everything — settings, protection, contents, and who else may write to
them — and that is the row's residual.

None of these console-made credentials is minted here, so
`credentials derived <row> record` (§4) is the delivery alone: the
console steps, the value, the stack config that reads it. The
consumer decides which stack — `physical` drives the UDM's Network API
and the overlay's Central account, `github` declares the forge — and
nothing is recorded beside the token.
Which network of the Central account is the overlay is not asked for,
because `physical` makes that network and exports its id
(`overlay_network_id`). The controller's own address is not recorded
either, because it is the overlay address the roster assigns, stated once
in `conventions` and derived everywhere it is dialed; and the GitHub
account the admin token administers is an identity rather than a setting,
so it is `conventions.forge`.

**Rotation is a console visit plus a re-run, and the program does no
half of the first.** Each is made again in the same console — a new
UniFi key on the admin's page, a new Central token, a new personal
access token on the tokens page — `credentials derived <row> record`
delivers it, the stack file is committed, and the superseded credential
is deleted last, once nothing dials with it (§4, "A superseded
credential") — at Central, with every other token on the
account that nothing is meant to hold, since any token could have added
one (the row's Scope, above). What the command does is the delivery and
its proof: it encrypts the value into the stack's committed
configuration and decrypts it again to show the slot holds what was
handed over. Of the three steps a minted row's `mint` performs, it does
none — and the reasons differ, which matters because only one of them is
a wall. **Creating and retiring are API absences, except at Central,
where they are a decision**: no endpoint of the other platforms makes a
personal access token or a UniFi key, or deletes one,
so a console visit is the whole of both. Central's API has both,
`POST /user/{userID}/token` and `DELETE /user/{userID}/token/{tokenName}`,
and `GET /user/{userID}` lists the account's tokens by name. The register
has no command that makes or retires a Central token, so the Central
token is made and retired in the console with the others.
**Verifying is a decision.** Any authenticated call verifies that a
credential opens something, and for most of these rows that is the whole
question. For the GitHub row it is not: no endpoint a fine-grained token can
call lists its own permissions, and a read
proves only the read half of one, so no cheap check exists for `record`
to run. What stands in is `operator-stack github plan`, which
reads every declared resource as the token, and then the first `up`
that writes each kind of resource — both steps the operator takes
anyway. That the platforms mint nothing the kit could keep from the
stack is also why none of them is a seed: the others mint nothing, and
Central mints only tokens as broad as the one the stack already holds,
which can mint them too, so there is nothing for the kit to hold or to
reproduce. What guarantees a lost one can be replaced is the account
or appliance behind it — the Central and GitHub accounts are among the
account roots §2 keeps out of the kit, and the controller is the
installation's own.

**The AdGuard login is drawn, and each instance gets it from its
first-run setup.** AdGuard Home has no scoped API, so its admin account
*is* the API credential — the residual the security audit records as
M6 — and no endpoint of it makes, changes or deletes an account. The
operator draws the login, `credentials derived adguard record`
delivers it into the `dns` stack's configuration, and the stack's
`AdGuardConfiguration` makes it the account of an instance started with no
configuration file, through that instance's own first-run setup, which
computes the hash itself (declarative/dns.md §3). Both instances
answer to the same login, because the stack configures each of them
with it. The account then lives in
each instance's own `AdGuardHome.yaml`, state the device keeps, and in
no second store: `physical` gives a resolver machine no configuration
file (physical/gateway.md §1). So a rotation is the command and then a
reset of each instance in turn, in the passes physical/gateway.md §3
gives, with the new stack file kept off `main` until the last of them:
no `up` may record the new login before then. A login recorded without
the reset is refused when `AdGuardConfiguration` classifies each
instance, one refused login per instance, and nothing is written.

**The GitHub admin token is read back as well as read.** It is the one
row of this shape with consumers beyond its stack: every `credentials`
command that pushes a GitHub secret authenticates to the forge as it —
`derived sync` (ci.md §3), `derived drill-age-identity generate`, and
the mints that push their own carriers — and each takes it out of the
`github` stack's configuration rather than from a copy of its own. One
credential, one home — which is also why those commands need the state
backend reachable and the passphrase in hand, as every other command
that reads a config secret does. Only an answer that the token is absent
is refused as one to record: a stack that holds no such key, or a stack
that neither the backend nor the checkout holds. A backend that does not
answer, or one that holds no stack the checkout commits a file for, is
refused in the words of the `pulumi` run that failed: the CLI's own, or,
where the run outlasted its bound, those of the runner that stopped it.
`derived sync` reads the token as one more run of its walk, against the
same backend and under the same environment as the rest, so where an
earlier row's run against that backend was stopped at the bound, the
read is never started: it is refused in the words of the earlier run the
runner stopped, and that refusal ends the walk, as any refusal to open
the forge does.

**Two more are made in a console and read by a workflow.** The
dispatch App and the trigger App each have a private key generated on
the App's own settings page — disclosed once, and creatable by no API
GitHub publishes — so the key is recorded rather than minted, exactly
like the three above.
It is not a seed for the same reason they are not: what a job makes from
it is an **installation token**, good for one hour and used inside the
run that minted it, which is working material of a workflow rather than
anything this register stores. Where these two differ from the three
above is the slot. The consumer is a workflow rather than a stack, and
the key is a repository secret of the repository that workflow runs in,
pushed by `credentials derived sync` from the escrow copy (§2.2), which
stays the permanent store: an App key downloads once, and a lost slot
is a re-push rather than a console visit. `credentials derived sync
--only github-trigger-key` recovers the trigger key and pushes it as
`TRIGGER_APP_PRIVATE_KEY`, the name the ops repository's drift trigger,
`drift-trigger.yml`, reads it under; `--only github-dispatch-key` pushes
the dispatch
key as `DISPATCH_APP_PRIVATE_KEY`, a repository secret of `kluster`, the
name `sdk-regenerate.yml` reads it under. A repository secret rather
than an Environment's because that job belongs to no stack, so any
same-repo branch can read it, previews
included, which buys a token that pushes non-workflow files onto
`kluster`'s unprotected branches and merges a pull request whose
required checks are green and that changes no workflow file
(threat-model.md §3.2). What reaches `kluster`'s `main` from such a
push by the unattended route, with nobody reading it, is a pull request
that changes nothing but paths on noop-automerge's allow-list — `uv.lock`,
and renovate's bump of `Pulumi.yaml`'s `packages:` block with the
`sdks/` it regenerates —
and only behind a zero-diff preview; every other path waits on that
route for a human (cluster/architecture.md §4.3, ci.md §3). Rotating one
is another key on that page, recorded here as the label's next
generation, `sync --only` for that row, and, for the dispatch App's, the
superseded key deleted on the page in the same visit. The trigger App's
is sealed as well, and takes the alerts App's steps (below). The client id the JWT is issued under
is not a row here at all: it identifies the App instead of
authenticating as it, and the App's page shows it for as long as the
App exists, so it is a public fact of the installation recorded in the
clear in `conventions/forge.py` (`DISPATCH_APP`, `TRIGGER_APP`), the way
the tenancy OCID and the Cloudflare account id are. The forge declares
each as a repository variable from that record (framework/github.md
§3), on the repository whose workflow reads it, and lands it with
`operator-stack github up` like every other resource of that stack: the
dispatch App's as the `kluster` variable `DISPATCH_APP_CLIENT_ID`, which
`sdk-regenerate.yml` hands to the minting action beside the key, and
the trigger App's as the `kluster-ops` variable
`TRIGGER_APP_CLIENT_ID`, which `drift-trigger.yml` hands to it.

**A third App key is made in the same console and read by the
cluster and by a workflow.** The alerts App's key is recorded and
escrowed as the other two are, as `github/alerts-key`, and it has a
consumer on each side: the issue receiver in the cluster, and the
alert producer `alert.yml`, a workflow of `kluster`. So it has two
slots. One is a SealedSecret in the monitoring namespace: `credentials
derived github-alerts-key record` takes the key the App's page
downloads, from the file `--from-file` names or on standard input,
escrows it and seals the generation that holds it into `k8s-base`'s
configuration in the same run, and `seal` seals the newest generation
where the stack file holds no ciphertext of it that the cluster can
open. The other is the `kluster` repository secret
`ALERTS_APP_PRIVATE_KEY`, the name the
`alert` job every workflow on `main` ends in (ci.md §3) hands to the
producer, which `credentials derived sync --only github-alerts-key` recovers
from the escrow and pushes. The token minted from it writes the ops
repository's issues and nothing else, because the App holds no other
permission and is installed there alone. Whatever the cluster holds,
an unmerged ref's run holds too (ci.md §3), and any same-repo
branch's run reads the repository secret, so such a run can read and
write those issues; the repository secret gives such a run nothing
the sealed copy does not, and that reach is accepted on the ground
that the ledger's issues and labels are not sensitive data
(threat-model.md §4). The identifiers that go with the
key are public facts recorded in the clear on
`conventions.forge.ALERTS_APP`: its client id, and the App id and the
installation id a token minted in the cluster names the App and its
installation by. The forge declares the client id as the `kluster`
variable `ALERTS_APP_CLIENT_ID`, which `alert.yml` hands to the
minting action beside the key.
Rotating it is another key on the App's page, this `record` again, the
stack file landed and its deploy passed, which hands the cluster the new
key, `sync --only github-alerts-key`, and the superseded key deleted on
the page.

**The runners are registered with a fine-grained personal access token,
confined to the neighboring project's repository.** Its one permission,
beside the reading of metadata, is `Administration`, read and write, which
GitHub's
[page on the controller](https://docs.github.com/en/actions/how-tos/manage-runners/use-actions-runner-controller/authenticate-to-the-api)
asks for a repository's runners. GitHub has no narrower one that registers
them, so within that repository the token also changes the settings, the
rules and who has access, and deletes it.

**No classic token is sealed in its place**, and `record` refuses one,
though the controller would take it. Such a token registers runners by
the scope `repo`, which
[reads and writes](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)
the code, the settings and the deployments of every repository the account
has, this one among them (threat-model.md §3.2). The one in the legacy
cluster's Secret is of this kind, and is kept for the way back to that
cluster's scale set alone. Once that way is given up, it is deleted there
and on the account's page.

**The token has no end**, so no renewal is owed, and one that was disclosed
is good until it is deleted on the account's page. One that GitHub refuses,
because it was deleted or lost its permission, shows as
`RunnersListenerAway` ([operations.md](operations.md) §13.10). Until the next
one is deployed, no new job of that project gets a runner. The token is
escrowed nowhere (§1 rule 8).

**A replacement is made** at GitHub → Settings → Developer settings →
Personal access tokens → Fine-grained tokens, for that repository alone,
with that permission alone and no expiration. `credentials derived
runner-registration record` takes it on a pipe or by `--token-file`. Then
the stack file lands and its deploy passes; the listener's pod is deleted,
since it reads the token at its start alone; and the superseded token is
deleted on that page. An App that is installed on that repository alone
needs the same permission there. It would put credentials of one hour in the
token's place, for a row of three values.

**The trigger App's key is sealed to the cluster too, and nothing there
reads it yet.** Its row has the same `record` and `seal` as the alerts
key's row, which seal it into a SealedSecret of its own in the
monitoring namespace, and rotating it takes the same steps, with
`sync --only github-trigger-key`. The weekly drift check is started
by the ops repository, from the repository secret above; the sealed copy
is ahead of the reader that will start it from the cluster (§1 rule 6),
and its census row is marked `unread` until then. The copy's reach does
not wait for that reader: a run that opens the cluster holds its sealing
key, which opens the ciphertext in the stack file, and mints a token that
holds Actions write on `kluster` (threat-model.md §2.7), which is accepted
(threat-model.md §4).

## 4. The scripts

The register's executable form: `credentials`, a console script in this
repo (`src/kluster/scripts/credentials/`). Every command reads
`credentials <subject> [<row>] <verb>`, and the subjects are the
register's own tiers: **`root`** for the account roots a workstation
borrows (§2), **`seed`** for §2's rows, **`kit`** for the offline store
and what is done to the whole of it (§2.1), and **`derived`** for §3's
rows. A row is named the same way everywhere — words joined by `-`, as
`oci-physical` — in the tree, in the slot map and in the tables here.

What differs between §3's rows is the verb, because what differs between
them is how the value comes into being: `mint` for a row a seed mints,
`generate` / `import` / `recover` for a row generated here and escrowed
(§2.2), `generate` / `recover` / `seal` for the one such row the cluster
consumes sealed, Authelia's storage encryption key, `generate` /
`import` / `recover` / `restore` / `check` for the one it holds as it
is, the sealing key, and `record` for a row a
person makes — in a console, where no
API of that platform makes one, or by drawing it, where no console does
— into the stack that authenticates with it, or into
the escrow where a row whose consumer does not exist yet rests. Two rows
also have verbs beside the one that brings their value into being:
`connector-secrets`, whose `record-redirect` seals a redirect address
its vendor makes, and `oci-physical`, whose `policy` converges what the
key may do, and whose `terminate`, `read`, `detach` and `capacity` make
the OCI calls the recovery runbooks take outside the program, signed as
`physical`'s own user. The escrow
*directory* keeps the `/` paths it files ciphertexts under
(`escrow/pulumi/passphrase/1.age`); only the command surface uses the row
name.

| Command | When |
| --- | --- |
| `credentials root <name> remember` | Once per machine and root, before a bring-up or a re-seed that needs it. Keeps one account root (§2) where its readers reach it. Skipping it costs a prompt, not a failure. |
| `credentials root ls` | Which roots this machine holds, and which layer of the chain each comes from. Prints no values. |
| `credentials root <name> forget` | Removes one root from the secret store and from its token file. |
| `credentials kit bootstrap` | Bring-up, from nothing or from a partial kit. Resumable: re-running skips what is already there. A new kit is made only where there is none and the path can be followed (below the tables). |
| `credentials kit bootstrap --only <member>` | One seed's row is gone from the kit. Creates that row alone; the rest of the kit is untouched. It is the walk above confined to one row, and the walk probes the kit and nothing else: a row the kit still holds is skipped, whatever has become of the credential behind it at the platform. A row that is present in the kit but dead at its platform is the next command's. `--only recovery` is also the repair path for a kit that predates the escrow: creating that row writes the recovery key (§2.2) into the kit and `escrow/RECIPIENTS` into the checkout. |
| `credentials seed <member> create` | The same single-row create, addressed by row rather than through `kit bootstrap`'s walk, and the form that takes `--entry` for a kit whose row sits somewhere else. It probes nothing: the row is written even when the kit already holds one — the entry's identifier and its secret are both replaced, and so is an attachment of the same name — which makes it the repair for a row that is present in the kit but dead at its platform: an OCI, B2 or AWS key deleted at the platform, a Cloudflare token deleted in the dashboard. The recovery keypair is the exception: `seed recovery create` refuses a kit that already holds a recovery key, and a checkout that already holds `escrow/RECIPIENTS`, because every ciphertext opens with that one key and nothing else; replacing it deliberately is `credentials kit rotate` (§4.2), which re-wraps the escrow on its way. Every provider row holds its account against what `conventions` records before its first write: the OCI create, against the tenancy its account root names, ahead of the group, user, membership and policy it would otherwise leave standing there; the Cloudflare adopt, against the accounts the console-made token can see, while the operator is still on the dashboard page that fixes a token made in the wrong one; and the B2 create, against the account its master key authorizes as, before the seed every later B2 credential descends from exists; and the AWS create, against the account its root belongs to, ahead of the policy and the user it would otherwise leave there. The AWS create also gives the permissions boundary and the seed's policy this checkout's text where they stand with another (§2). The recovery keypair is not a provider credential at all. |
| `credentials seed oci rotate` / `credentials seed b2 rotate` / `credentials seed aws rotate` | One self-reproducing seed replaced **inside the kit that is open**: the seed mints its successor, the successor is verified, and the predecessor is retired. Each holds its account against `conventions` before any of it, because a rotation's other act is to delete every key of that name that is in the successor's way — run against an account this installation does not own, that is a sweep through somebody else's keys. `credentials kit rotate` (§4.2) is the whole-kit form, which writes a new database instead. The rows the platform cannot rotate have no such subcommand — they are console visits. |
| `credentials seed oci domain` | Once, on a kit written before the OCI row carried its identity domain (§4.3). Borrows the OCI account root; every rotation after it needs nothing but the kit. |
| `credentials derived pulumi-passphrase generate [--rotate]` | After the state backend exists. The stack passphrase (§2.2) is generated, its ciphertext committed and its workstation slot (§4.4) written in one act, so `mise.toml` puts it into the environment of every later `pulumi` run and the backend URL comes from the bundle beside it — a `pulumi` command needs no prepared shell. Every `credentials` command that reaches a stack under it reads it from that slot too; only on a machine whose slot is absent or empty is it recovered with the kit. Another workstation's slot still holds the earlier generation after a rotation, which `pulumi` answers with `incorrect passphrase` once the stacks have moved; `credentials derived pulumi-passphrase recover` there writes the newest into it. The general form of this verb is below, with what it refuses. |
| `credentials derived operator-passphrase generate [--rotate]` | Before anything reads or writes an operator stack's config, and once per installation. Generates the operator passphrase, commits its ciphertext and keeps it in the desktop secret store — its workstation slot (§4.4) on a machine with no store — in one act: the same shape as the row above, differing in the one thing it exists for: it reaches no CI Environment, so nothing CI can start can read `Pulumi.github.yaml`. A second workstation runs `credentials derived operator-passphrase recover` instead. `--rotate` files a *new* generation and does **not** re-encrypt the stacks; rotating it is §4.2. |
| `credentials derived physical-passphrase generate [--rotate]` | After the state backend exists, and before anything reads or writes `physical`'s config. Generates `physical`'s passphrase (§2.2), commits its ciphertext and writes its workstation slot (§4.4) in one act — the stack passphrase's shape, differing in the Environments it reaches: `derived sync` pushes it into `physical-plan` and `physical` alone, so no run of a pull request can open `physical`'s configuration. Every `credentials` command that reaches `physical` opens it under this one, read from the workstation slot; only on a machine whose slot is absent or empty is it recovered with the kit, and refused by naming this command where nothing is filed. `--rotate` files a new generation, writes it into this workstation's slot and re-encrypts nothing: from then on those commands open `physical` under the new generation, and `re-encrypt` below is what moves the stack onto it (§4.2). Another workstation's slot still holds the earlier generation, which `pulumi` answers with `incorrect passphrase` once the stack has moved; `credentials derived physical-passphrase recover` there writes the newest into it. |
| `credentials derived physical-passphrase re-encrypt [--bundle-dir <path>]` | After `generate` above: once for a `physical` stack made under the stack passphrase, and once per rotation of its own, whose generation `--rotate` files. Re-encrypts `physical`'s configuration and its state in the backend onto the newest generation of its own passphrase, from whichever of the stack passphrase and its own earlier generations opens it, every one recovered with the kit, and proves it took: the configuration and the state both decrypt under the new one. A workstation slot holding a generation other than the newest is refused before anything runs, naming `credentials derived physical-passphrase recover`, which writes the newest into it. A stack already there is left alone; one that a run interrupted between the stack file and the state is refused, naming the recovery: restore the committed `Pulumi.physical.yaml` and run it again. `Pulumi.physical.yaml` is then committed in a pull request. Run `credentials derived sync --only physical-passphrase` immediately before merging the pull request that carries the re-encrypted `Pulumi.physical.yaml`, with nothing else merged and no drift dispatched in between: the merge starts `deploy`, whose `plan-physical` reads the passphrase when it starts. A `physical` job that runs between the two meets `incorrect passphrase` and fails: `plan-physical` fails by name and asks for no approval, and an `up-physical` already waiting for one fails if it is approved, so reject that one. Dispatch `deploy` again once both have landed. The first move off the stack passphrase comes before `physical`'s first `up`. Git history keeps the ciphertexts `physical` held under the stack passphrase (§1 rule 6), so that move is finished once `credentials derived sync --only pulumi-passphrase` has replaced the generation they are under in every Environment, which the row below makes safe: a pull request's runs then hold only a generation that opens none of them, the earlier one being assumed not leaked. |
| `credentials derived pulumi-passphrase re-encrypt [--bundle-dir <path>]` | Each rotation of the stack passphrase, after `derived pulumi-passphrase generate --rotate` has filed its next generation. Re-encrypts every stack under the stack passphrase — each stack a run hands it to, which is every one that is neither an operator stack nor `physical` (`pulumi_config.ON_STACK_PASSPHRASE`): today `dns`, `k8s-base` and `apps` — configuration and state in the backend, onto the newest generation, from whichever earlier generation opens each, every one recovered with the kit, and proves each move took: the configuration and the state both decrypt under the new one. A workstation slot holding a generation other than the newest is refused before anything runs, naming `credentials derived pulumi-passphrase recover`, which writes the newest into it. A stack already there is left alone, so a re-run moves nothing it has moved. A refusal stops the run at that stack: those before it stay moved, those after it are not reached, and a re-run finishes them. A stack the backend does not hold is refused, naming `state-backend restore <file>` for a backend that serves no stack and, for a stack no dump holds, the `ci-stack` command that makes it, empty; where the checkout holds the stack's file, also how to make it when that file is under an earlier generation. One that a run interrupted between its stack file and its state is refused, naming the recovery. The `Pulumi.<stack>.yaml` files and the generation's `escrow/pulumi/passphrase/<n>.age` go into one pull request, `credentials derived sync --only pulumi-passphrase` runs, and the pull request merges. From this run until the merge, nothing else merges into `main`, and neither `deploy` nor `drift` is dispatched. During that time the states have moved, while `main` and the Environments hold the earlier generation, so a run in that window either meets `incorrect passphrase` or, on a stack whose state holds no secret yet, succeeds and writes that state back under the earlier generation. Such a stack is recovered by restoring the `Pulumi.<stack>.yaml` that `main` held before the rotation and running this again, which its refusal names. Re-running the pull request's previews after the sync checks that the Environments hold the generation the files are under: they refuse before it and pass after (§4.2). |
| `credentials derived cloudflare-zones mint` | After the kit exists, and the `dns`, `k8s-base` and `apps` stacks (§4.1 stage 6). Mints the zone-scoped Cloudflare token (§3) from the seed and writes the one token into the config of every stack the slot map names for the row, `dns`, `k8s-base` and `apps`, under the one key each reads; the stack files are then committed. Each of those stacks must already exist, and the mint refuses before it creates anything when one does not. The account the zones live in is not written beside it — that is `conventions.CLOUDFLARE_ACCOUNT`, and the mint holds the account it is about to mint in against it, before it creates anything. Re-running it rotates that token. No row takes a `--stack`: what each row mints is named after the row and its mint retires everything else of that name, so a delivery aimed at one stack would revoke the live credential of every other stack the row fills. That is why this row fills its stacks in one delivery and retires the token it supersedes only once every one of them holds the new one: a write that fails part-way retires nothing. |
| `credentials derived cloudflare-gateway-acme mint` | After the kit and the `physical` stack exist (§4.1 stage 6). Mints the gateway's own ACME token (§3) from the same seed, scoped to the zone its vhosts are served under, and writes it into the `physical` stack's config secret; the stack file is then committed, and the stack writes the token onto the device. Which stack takes it is not a choice — the token is named after the row and minting retires every other token of that name. The account is held against `conventions.CLOUDFLARE_ACCOUNT` before the token is created, as it is for the zones row: the check belongs to the mint, so no row can be the one that forgets it. Re-running it rotates that token. |
| `credentials derived cloudflare-gateway-dyndns mint` | After the kit and the `physical` stack exist (§4.1 stage 6). Mints the gateway's dynamic DNS token (§3) from the same seed, scoped to the zone of the home's public names, and writes it into the `physical` stack's config secret; the stack file is then committed. Which stack takes it is not a choice, and the account is held before the token is created, both as for the ACME token. Re-running it rotates that token. |
| `credentials derived cloudflare-dns01 mint` | At the sitting of §4.1 stage 11. Mints cert-manager's DNS-01 token (§3) from the Cloudflare seed, scoped to the zones the cluster serves, seals it with `kubeseal` strict for the Secret the cluster issuer reads, and writes the ciphertext in the clear at `sealedSecrets.cloudflare-dns01.api-token` in `k8s-base`'s config, reading it back; the stack file is then committed, from `main`, or on the tree of a pull request whose rows widen the zones, as its last commit (§1 rule 6), and the next `k8s-base` apply hands the issuer the token. A `k8s-base` stack that does not exist and a seed in another account each refuse before the token is created; a live token of the same name is retired only once the ciphertext is written. Re-running it rotates the token, and widens it to a zone a new route publishes in. |
| `credentials derived oci-metrics mint` | At the sitting of §4.1 stage 11, once the `OCID` of `physical`'s compartment is recorded in `conventions`. Signs as the OCI seed to converge the metrics reader's user, group and policy (§3) and mint its key, which is used before anything else happens to it; seals the user's `OCID`, the key's fingerprint and the key with `kubeseal` strict for the Secret the pull reads in the monitoring namespace, and writes the ciphertext in the clear at `sealedSecrets.oci-metrics` in `k8s-base`'s config, reading it back; the stack file is then committed. The tenancy, the region and the compartment are not sealed with it: each is a constant `conventions` names. A `k8s-base` stack that does not exist, a `physical` compartment `conventions` records no `OCID` for, or one the tenancy no longer holds under it, and a seed in another account each refuse before anything is created; a live key on the reader's user is retired only once the ciphertext is written. Re-running it rotates the key. |
| `credentials derived oci-address-reader mint` | At the sitting of §4.1 stage 11; the state backend's compartment is recorded in `conventions` by then: `credentials derived oci-state-backend mint` creates it where the tenancy has none and prints the `OCID` to record. Signs as the OCI seed to converge the address reader's user, group and policy (§3) and mint its key, which is used before anything else happens to it; seals the user's `OCID`, the key's fingerprint and the key with `kubeseal` strict for the Secret the reading takes it from in the monitoring namespace, and writes the ciphertext in the clear at `sealedSecrets.oci-address-reader` in `k8s-base`'s config, reading it back; the stack file is then committed. The tenancy, the region and the compartment are not sealed with it: each is a constant `conventions` names. A `k8s-base` stack that does not exist, a state backend's compartment `conventions` records no `OCID` for, or one the tenancy no longer holds under it, and a seed in another account each refuse before anything is created; a live key on the reader's user is retired only once the ciphertext is written. Re-running it rotates the key. |
| `credentials derived oci-physical mint` | After the `physical` stack exists (§4.1 stage 6). The same mint for the `physical` stack, into that stack's config secrets; the stack file is then committed. It also creates that stack's compartment where the tenancy has none, and prints the `OCID` to record in `conventions` and commit. Before it creates anything, it refuses a seed that belongs to an account other than the one `conventions` records. |
| `credentials derived oci-physical policy` | When the statements of the `physical` key's policy change (§3). Signs as the OCI seed, sets the live policy to the checkout's statements and prints them. The user, the group and the key stay as they are, so no stack file changes. It refuses a seed of another account, and a compartment `conventions` records no `OCID` for. |
| `credentials derived oci-physical terminate <instance OCID>…` | At a recovery that takes control planes down outside the program ([operations.md](operations.md) §3.5 step 3). Signs as `physical`'s own OCI user, reading its user and private key out of that stack's configuration with the passphrase in its workstation slot (§4.4), no kit opened; the key goes to the OCI SDK in memory and is never written or printed. Terminates the instances it is given all at once, each with its boot volume deleted. It reads every instance first, and finds its boot volume while it is still attached; an instance that cannot be read ends nothing. It then asks for every termination, and waits on each by name, for the work request OCI answers with to end and for the instance and the boot volume to read `TERMINATED`, and prints a reading of each, `absent` for one OCI no longer holds. A termination that OCI refuses, whose work request ends anywhere but `SUCCEEDED`, or that is not read as gone in time leaves the others waited on and printed; the run then fails, naming each instance that failed, every error OCI recorded, and what is left of it. An instance already `TERMINATING` is waited on and not asked again, and one already `TERMINATED` is read and left. |
| `credentials derived oci-physical read <OCID>…` | Whenever a runbook reads what OCI holds against what state says ([operations.md](operations.md) §3.1, §3.4, §3.5). The same credential, read the same way. Prints one line per OCID, its kind told by the OCID's resource type: an instance with its shape and size, a public IP with its address, lifetime and the entity it is assigned to, a block volume with the instances it is attached to, or a boot volume. A resource OCI answers it does not hold reads `absent`. |
| `credentials derived oci-physical detach <volume OCID>…` | At the node-volume drill ([declarative/physical.md](declarative/physical.md) §6). The same credential, read the same way. Detaches each block volume from the one instance it is attached to, waits for the work request to end and the attachment to read `DETACHED`, and prints the volume's reading. A volume attached to no instance is read and left; one attached to several is refused. |
| `credentials derived oci-physical capacity` | Before a resize, and by the rebuild drill ([operations.md](operations.md) §3.4, §3.5). The same credential, read the same way. Makes a compute capacity report in each availability domain of the region for one instance at the size `conventions` declares for a control plane, and prints a line for each: the domain, its `availability-status` and its `available-count`, `null` where OCI gives none. OCI refuses it until the live policy holds the statement (§3). |
| `credentials derived b2-management mint` | After the `physical` stack exists (§4.1 stage 6). Mints the B2 management key (§3) from the B2 seed into the `physical` stack's config secret. Before it creates anything, it refuses a seed that authorizes as an account other than the one `conventions` records. Re-running it rotates that key and retires the one it replaces. |
| `operator-stack state-backend pulumi --issue N stack init` | Once per installation, after `derived operator-passphrase generate`, and before any row below. Writes the `state-backend` stack's first checkpoint under `checkpoints/`, and `Pulumi.state-backend.yaml` holding the stack's `encryptionsalt`, which every row below encrypts under; the run lands the checkpoint (framework/pulumi.md §3.3), and the operator lands `Pulumi.state-backend.yaml` like any change. Each row below refuses, before it mints anything, while the stack has no checkpoint: none of them creates the stack. |
| `credentials derived oci-state-backend mint` | After the stack's first checkpoint. Mints the appliance's own user, group, policy and API key from the OCI seed into the `state-backend` stack's config secrets, confined to the compartment `conventions` names for it and created where it does not exist yet. Before it creates anything, it refuses a seed that belongs to an account other than the one `conventions` records. Re-running it rotates that key, which the stack's state then takes in a step of its own ("An operator stack's state", below). |
| `credentials derived b2-state-backend-management mint` | After the stack's first checkpoint. Mints the `state-backend` stack's own B2 management key (§3) from the B2 seed into that stack's config secret, held to the account `conventions` records as `b2-management mint` is. Its key name is its own, so neither row's mint retires the other's key. Re-running it rotates that key, with the same step after it. |
| `credentials derived state-backend-server issue` | After the stack's first checkpoint, and again to reissue before the certificate expires. Recovers the CA with the kit, issues a server key and certificate for the appliance's reserved address, and writes the key into the `state-backend` stack's config as a secret and the certificate and the CA's certificate beside it in the clear. Every value goes in on standard input and is read back. The CA's certificate is a rendering of the escrowed CA that carries its Subject Key Identifier, which the server certificate's Authority Key Identifier names, and the state-backend readiness wait verifies the chain against it strictly: a strict verifier refuses a chain whose CA certificate lacks the one or whose leaf lacks the other. Nothing is retired: the box serves the certificate from the replacement that carries it, and the one it serves until then stays valid. |
| `credentials derived state-backend-upkeep seal` | At the sitting of §4.1 stage 11, and again before the leaf expires. Holds `k8s-base` to exist, then recovers the CA with the kit and issues a fresh client certificate and key for the role `upkeep` (§3) at the appliance's reserved address. Seals the bundle's parts — the connection string, the CA's certificate, the certificate and the key, each under the name of its file in a client bundle directory (`kluster.lib.bundle`) — with `kubeseal` strict for the Secret the state table's daily upkeep mounts in the `state-upkeep` namespace, and writes the ciphertext in the clear at `sealedSecrets.state-backend-upkeep` in `k8s-base`'s config, reading it back; the stack file is then committed. A `k8s-base` stack that does not exist refuses before the kit is opened. No other slot holds the leaf, so re-running it is the rotation, and the leaf sealed before stays valid until it expires. |
| `credentials derived state-backend-host-key generate` | After the stack's first checkpoint. Draws an ed25519 SSH host key, writes the private half into the `state-backend` stack's config as a secret and reads it back, and only then writes the public half to `src/kluster/lib/state_backend/machine/host-key.txt`; both files are committed together. Re-running it is the rotation, which the box adopts at its next replacement. |
| `credentials derived backup-age-<N> generate` | Once per backup generation the appliance encrypts to, the one the pin names and the one before it. Draws and escrows the generation where the escrow has none — a backup label holds one identity for its lifetime (§2.2) — and recovers it where it has, and either way writes its public half, computed from the escrowed identity, into `src/kluster/lib/state_backend/machine/backup-recipients.txt`, a file to commit: one line per generation, its escrow label and its recipient. A line that disagrees with the escrow is replaced, and a generation the window has left is dropped. So it is run once for each generation escrowed before the file existed. |
| `operator-stack state-backend up --force --issue N` | Once the rows above are committed and the `operator` bundle is in its slot (`state-backend bundle operator`, below): the Pulumi state backend, which every stack needs before it can act. The first launch is a create, which waits for `--force` like a replacement; on a site with no state yet the run exits 3, naming the first `pulumi stack init` against it. The run lands the checkpoint it writes (physical/state-backend.md §7.5). |
| `credentials derived b2-freshness-dumps mint` | After the state backend exists — its bucket is what confines the key, and the key is proven by listing the dump prefix as itself — at the sitting of §4.1 stage 11. Holds `k8s-base` to exist, then mints the list-only B2 key the dump-age check reads (§3) from the B2 seed in the kit. Seals it with `kubeseal` strict for the Secret the cluster's check reads in the `monitoring` namespace, and writes the ciphertext in the clear at `sealedSecrets.b2-freshness-dumps` in `k8s-base`'s config, reading it back. Only then is the key it supersedes retired, since the check held that one: a run that fails leaves it live. The stack file is then committed. Re-running it rotates the key. |
| `credentials derived aws-archive-management mint` | After the AWS seed is in the kit (§4.1 stage 13). Holds `apps` to exist, then signs as the AWS seed to converge the management user of the archive bucket and its policy (§3) and to make its key, and uses the key until AWS takes it. Writes both halves into `apps`'s config as secrets, and only then retires the key they replace; the stack file is then committed. Before it creates anything, it refuses a seed of an account other than the one `conventions` records. While the bucket does not exist, it warns that the key is shown to authenticate and not to reach the bucket. Re-running it rotates the key. |
| `credentials derived aws-archive-writer mint` | At the same sitting. The same for the writer's user and key, which it seals with `kubeseal` for the immich namespace, under any name there, and writes in the clear at `sealedSecrets.writer-archive` in `apps`'s config, reading it back; the stack file is then committed. The key it replaces is retired once the ciphertext is written. Re-running it rotates the key. |
| `credentials derived etcd-drill-age-identity generate` | At the sitting of §4.1 stage 11. Holds `k8s-base` to exist, then draws a fresh age identity (§3) and seals it with `kubeseal` strict for the Secret the etcd restore-verify reads in the etcd backup's namespace, writing the ciphertext in the clear at `sealedSecrets.etcd-drill` in `k8s-base`'s config and reading it back; only then does it write the public half to `src/kluster/conventions/etcd-drill-recipient.txt`. The stack file and that file are then committed together. The private half exists in the process, on `kubeseal`'s standard input and as ciphertext the cluster alone opens. The stack passphrase comes from its workstation slot, and nothing is read from the kit. Re-running it is the rotation: the private half cannot be read back, so each run draws a fresh identity over both halves. Drawing needs `age-keygen` on `PATH`. |
| `credentials derived drill-age-identity generate [--rotate]` | After `derived github-admin record`, whose token it pushes as, and before the rebuild drill first runs. Draws a fresh age identity and pushes its private half into the ops repository's `drill` Environment as `DRILL_AGE_IDENTITY`; once the listing shows the push landed, it writes the public half to `src/kluster/lib/state_backend/machine/drill-recipient.txt`, a file to commit. The private half never touches a disk. A recipient already on file refuses a second run, the file being the one durable trace of a key in service; `--rotate` draws the successor over both. A run without `--rotate` reads a recipient on file the way `derived check` reads `escrow/RECIPIENTS` — it must be a recipient the pinned `age` parses, and a line holding a private key is refused before `age` sees it, its content never printed — and it must be a native `age1…` one besides; a refusal names `--rotate`. `--rotate` asks only whether the file is there, so it also replaces a file that check refuses, which is the repair for a hand edit or a truncated write. So drawing needs `age-keygen` on `PATH`, and a run without `--rotate` over a recipient on file needs `age` beside it. The appliance encrypts to a new recipient only after `operator-stack state-backend up --force --issue N`, which dumps the box, replaces it and restores into the new one (§3). |
| `credentials derived drill-credentials mint [--only <half>]` | After the state backend exists — its bucket is what confines the B2 key, and the key is proven by listing the dump prefix as itself — and beside the drill age identity, which the same Environment holds. Mints the rebuild drill's two provider keys (§3) and pushes their five carriers into the ops repository's `drill` Environment as the GitHub admin token, each verified through the listing before the key it supersedes is retired. The OCI half creates the `drill` compartment where the tenancy has none and prints the `OCID` to record in `conventions` and commit; it takes no `--compartment`, because the drill compartment is a recorded name in the recorded tenancy and the mint is held to it. Re-running it rotates both keys; `--only oci` or `--only b2` rotates one. |
| `credentials derived unifi record` | After the `physical` stack exists (§4.1 stage 6), and after the controller has minted a key for its dedicated local admin — which the command prints the steps for. Takes the key without echoing it, into the `physical` stack's config; the stack file is then committed. The controller's address is not recorded beside it, being the overlay address `conventions` assigns. Re-running it is how a replaced key is delivered, and the superseded one is deleted last ("A superseded credential", below). |
| `credentials derived adguard record` | The same shape for the admin login both AdGuard instances answer to, into the `dns` stack's config, except that no console makes it: the operator draws it — a username with no colon in it and a password of at least eight characters, the command printing `openssl rand -base64 24` as the step — and hands it in. The stack makes it each instance's account through the instance's first-run setup, and configures both with it. Rotating it is this command, then a reset of each instance in turn in the passes physical/gateway.md §3 gives, with no `up` recording the new login before the last of them. |
| `credentials derived zerotier record` | The same again, for the ZeroTier Central API token, into the `physical` stack's config — which network of that account is this installation's overlay is not recorded beside the token, being the one the stack makes, whose id it exports as `overlay_network_id`. Every Central token, made in its web console or through its token API, carries the whole account (§3). A rotation is a token created in that console and re-recorded here, and the superseded token deleted there last ("A superseded credential", below), with every other token there that nothing is meant to hold. |
| `credentials derived bgp record` | The same shape for the BGP session password, into the `physical` stack's config, except that no console makes it: the operator draws it — the command prints `openssl rand -base64 24` as the step — and hands it in. The stack writes it into the site's BGP configuration on the gateway's controller. The worker's end of the session, Cilium's BGPv2 `authSecretRef`, is the same value sealed into `k8s-base`'s configuration: this command seals it in the same run, before it writes either stack, so a seal that is refused, or a `k8s-base` stack that does not exist, leaves both as they were. Both stack files are then committed. Rotating it is a fresh draw and this command again, then both ends re-applied, the session being down from the first apply to the second. |
| `credentials derived bgp seal` | To seal again the password `physical`'s configuration holds, which `record` would replace with a fresh draw. Reads the password back out of `physical`'s config, seals it with `kubeseal` strict for the Secret Cilium reads, and writes the ciphertext in the clear at `sealedSecrets.bgp-password.password` in `k8s-base`'s config, reading it back; the stack file is then committed. Every run writes fresh ciphertext. |
| `credentials derived alert-webhook record` | After the operator has made alertmanager's intake automation in Home Assistant — which the command prints the steps for. Takes the webhook id without echoing it, and refuses a value not shaped as one, a whole URL among them; seals it with `kubeseal` strict for the Secret alertmanager's receiver reads, to which the SealedSecret adds the URL built from the id, and writes the ciphertext in the clear at `sealedSecrets.alert-webhook.id` in `k8s-base`'s config, reading it back; the stack file is then committed. No stack holds the id as a secret: its one consumer is in the cluster. A new webhook id and this command again is the rotation. |
| `credentials derived dkim-exim record [--key-file <path>]` | Once, before exim moves in Wave A1 ([cluster/migration.md](cluster/migration.md) §2). Takes the mail relay's DKIM private key whole on standard input, piped from the legacy cluster's `cert-dkim-exim` Secret by the command it prints, or from the file `--key-file` names, and echoes it nowhere. Before anything is sealed it refuses a key whose public half's SHA-256 over the DER differs from `conventions.DKIM_K8S`'s, the key every mail zone publishes as `k8s._domainkey`, printing the two digests and nothing of the key. Then it seals the key with `kubeseal` strict for the Secret exim reads, and writes the ciphertext in the clear at `sealedSecrets["dkim-exim"]["tls.key"]` in the `apps` stack's config, reading it back; `Pulumi.apps.yaml` is then committed. The key is never rotated in place (§2.2). |
| `credentials derived grafana-client record [--data-file <path>]` | Once, from `main`, ahead of the merge that configures Grafana's sign-in at Wave B's land ([cluster/migration.md](cluster/migration.md) §2). Takes Grafana's client identifier and secret together on standard input, as the data of the legacy cluster's `prometheus-grafana-oauth` Secret in `mon`, piped by the command it prints (`kubectl … -o jsonpath='{.data}'`), or from the file `--data-file` names, and echoes neither. Before anything is sealed it refuses what is not a Secret's data as `kubectl` prints it, a value that is not base64 of text or that decodes to nothing, and data whose keys are not the row's, `oauth_client_id` and `oauth_client_secret`, the legacy Secret's own; a refusal names a key at most. Then it seals each with `kubeseal` strict for the Secret Grafana reads in the `monitoring` namespace, and writes the ciphertext in the clear at `sealedSecrets["grafana-client"]["oauth_client_id"]` and `["oauth_client_secret"]` in the `k8s-base` stack's config, reading it back; `Pulumi.k8s-base.yaml` is then committed. A new secret in the portal's registration of the client, and this command again with `--data-file` naming a file of the same JSON the pipe carries, each data key to its new value in base64, is the rotation. |
| `credentials derived qbittorrent-api-key generate` | Once, ahead of the merge that wires qbittorrent into `apps` (Wave D, [cluster/migration.md](cluster/migration.md) §2). Holds the `apps` stack to exist, then draws the key (§3) with Python's `secrets` and seals it with `kubeseal` strict for the Secret the qbittorrent server, its page and seedwatch read in the qbittorrent namespace, writing the ciphertext in the clear at `sealedSecrets["qbittorrent-api-key"]["api-key"]` in the `apps` stack's config and reading it back; `Pulumi.apps.yaml` is then committed. The key exists in the process, on `kubeseal`'s standard input and as ciphertext the cluster alone opens. The server holds it in the clear in its profile, and so in the profile's backups. Re-running it is the rotation, and the one way to take the key back: each run draws a fresh one. The next `apps` apply changes the Secret, and `reloader` rolls the server, its page and seedwatch, which read the key at their start alone. The callers outside the cluster are refused from then on, until each is given the new one ([operations.md](operations.md) §10.7). |
| `credentials derived runner-registration record [--token-file <path>]` | Once, from `main`, and again for each new token. Takes the token whole on standard input, or from the file `--token-file` names, and echoes it nowhere. The file, where one was used, is kept out of the checkout, since `jj` takes in every file there, and deleted. Before anything is sealed it refuses what has not the form of a fine-grained personal access token, `github_pat_…`, a classic one, `ghp_…`, among it (§3), without printing it. Then it seals the token with `kubeseal` strict for the Secret the runners' scale set names in the `runners` namespace, and writes the ciphertext in the clear at `sealedSecrets["runner-registration"]["github_token"]` in the `apps` stack's config, reading it back; `Pulumi.apps.yaml` is then committed. What a replacement is, and its steps, are in §3. |
| `credentials derived connector-secrets generate [--only <connector>]` | Once, from `main`, in the sitting that adds the connectors at their vendors, once the resource server they call answers at its name; for a connector `main`'s census does not hold yet, on the branch that adds its row (§1 rule 6). At a terminal alone (§1 rule 8): with standard output anything else it refuses, and draws nothing. For each connector of `conventions.sso.CONNECTORS` whose digest `apps`'s config does not hold, it draws a secret with Python's `secrets`, seals the digest with `kubeseal` strict for the portal's namespace, writes the ciphertext in the clear at the connector's own data key under `sealedSecrets["connector-secrets"]` in `apps`'s config, reading it back, and then shows the server's address, the identifier and the secret, to be pasted into the connector's settings there and then. A connector whose digest is there is left alone, and where every one is, the run is refused, naming `--only`. `--only` draws one connector's secret, and a new one where one is drawn: that is the rotation, the repair of a secret lost before it was pasted, and, for a surface that reads its secret from a file, what a machine added later takes. It warns before it replaces one: the one draw replaces the secret everywhere it is pasted, and the surface is cut off from the apply of the new digest until the new secret is pasted. It ends by naming each redirect address that is still to be recorded. `Pulumi.apps.yaml` is then committed. |
| `credentials derived connector-secrets record-redirect <connector> [--redirect-file <path>]` | In the same sitting, for a connector whose redirect address the census marks as sealed, today Gemini's. Its vendor makes the address when the connector is added, so it is copied from the vendor's own dialog where that shows it, as Gemini's does, and otherwise read off the sign-in the surface starts: the command says where. Takes it without echoing it, as itself or in the whole address of the request that starts the sign-in at the portal, whose `redirect_uri` it decodes. Refuses the address of any other request, such a request with no `redirect_uri` or several, or with another `client_id` than the connector's, a value typed at the prompt that is as long as a line the terminal may have cut, which `--redirect-file` takes, and a redirect address that is not a whole `https` one outside the installation's zones, quoting nothing of what it was given, and seals the address as above, at a data key of its own; `Pulumi.apps.yaml` is then committed. A connector added again at the vendor has another address and has lost its secret, so it takes this command and `generate --only` both. |
| `credentials derived b2-writer seal [--only <value>]` | Once, at the hand-over to the first wave (§4.1 stage 12); and again after a `physical` apply that mints a writer key for a newly backed namespace. `--only writer-etcd` and `--only writer-vm-monitoring` earlier, at the sitting that seals the cluster's own values (§4.1 stage 11). Reads every writer key `physical` exports under `backup_keys` out of that state under `physical`'s passphrase, or the one `--only` names: the etcd snapshots', and one per family of each namespace in `conventions.backup.BACKED_NAMESPACES`. It seals a backed namespace's key with `kubeseal` namespace-wide and the etcd snapshots' strict, and writes the ciphertexts in the clear at their rows' paths in the config of the stack each row names, `apps`'s or, for `monitoring` and the etcd snapshots, `k8s-base`'s, reading each back; `Pulumi.apps.yaml` and `Pulumi.k8s-base.yaml` are then committed. A declaring stack that does not exist, or a key `physical` does not export yet refuses the run before anything is written, and a `--only` that names no writer key refuses it before anything is read. |
| `credentials derived b2-reader seal [--only <value>]` | At the sitting that seals the cluster's own values (§4.1 stage 11); and once, ahead of its reader's merge, on an installation past that stage when the read-only key is first declared (§1 rule 6). Reads every read-only key `physical` exports under `backup_keys` out of that state under `physical`'s passphrase, or the one `--only` names: today the etcd snapshots' reader, `listFiles + readFiles` on `etcd/`. It seals each strict, for the one Secret that reads it, and writes the ciphertext in the clear at its row's path in `k8s-base`'s config, reading it back; `Pulumi.k8s-base.yaml` is then committed. A declaring stack that does not exist, or a key `physical` does not export yet, refuses the run before anything is written, and a `--only` that names no read-only key refuses it before anything is read. |
| `credentials derived authelia-storage-key generate [--rotate]` | Once per installation, ahead of the `seal` below, while Authelia has no database yet (§4.1 stage 12). Draws the key and commits its ciphertext as the row's first generation (§2.2). It answers from the checkout, before the kit is opened: while `apps`'s config holds a ciphertext of the key it refuses, since an Authelia may already have a database under it; while the config holds none and the escrow holds a generation, it draws nothing and names `seal`, so a run after an interrupted install goes on with the key already drawn. `--rotate` is the first step of replacing the key on purpose (§4.2): it files the next generation beside the earlier ones, changes nothing the server reads, and refuses while the escrow holds none. |
| `credentials derived authelia-storage-key seal [--generation <n>]` | At the hand-over to the first wave (§4.1 stage 12), after a `generate` on an installation whose Authelia has no database yet; where `apps`'s config holds no ciphertext of it that the cluster can open; and as the step of replacing the key that stops the server for the re-key (§4.2). Opens the escrowed generation with the kit, seals it with `kubeseal` strict for the Secret the server reads, and writes the ciphertext into `apps`'s config, reading it back; `Pulumi.apps.yaml` is then committed. With more than one generation escrowed, `--generation` names the one the server is to be given, and without it nothing is sealed (§2.2). It refuses, writing nothing and before the kit is opened, a generation the escrow does not hold, and an escrow that holds none, naming `generate`. |
| `credentials derived sealing-key import` | Once per installation that predates the row: generation 1 is the key the cluster's controller already seals with, piped in from the Secret it keeps it in — its `tls.crt` and then its `tls.key` — by a pipe that writes no file, so nothing sealed to it is sealed again. Refuses, before the kit is opened, a value that is not one certificate and the RSA key it certifies; refuses a key whose certificate starts no later than the newest generation's, since the controller seals to the key whose certificate starts latest; and files a key the escrow already holds no second time. Writes the newest generation's certificate into `src/kluster/conventions/sealing-certificate.pem`, which is committed with the ciphertext under `escrow/sealing/key/`. |
| `credentials derived sealing-key generate [--rotate]` | Once on a first install, before the first command that seals, which is stage 8's `bgp record` (§4.1); and with `--rotate` to replace the key: first in the response to a disclosed one (§4.2), and once the committed certificate has expired (§5.5). Draws a key of the kind the controller draws for itself — RSA of 4096 bits under a self-signed certificate valid for ten years — escrows it as the next generation, and writes its certificate as `import` does. No cluster holds it until `restore` runs. Without `--rotate` it refuses where a generation stands, as the general form below does. A run that stopped before the certificate was written is finished by piping what `recover` prints into `import`, and the refusal says so. |
| `credentials derived sealing-key restore [--bundle-dir <path>]` | On a first install once `physical` has brought the cluster up and before `k8s-base`'s first `up`, and on a rebuild of the cluster before its chain, which `drill rebuild` does itself (operations.md §3.5, step 8); a run after the controller has started is right where nothing was sealed to the key that controller drew. Opens every generation with the kit and, with the kubeconfig in `physical`'s state, through the API server, writes each one the controller's namespace lacks as a Secret named for its generation, labelled `active`; labels `retired` every active key whose certificate starts later than the newest generation's, which a controller that started without the escrowed key drew for itself; and leaves a key that starts earlier, the legacy cluster's, as it is. A Secret named for a generation that holds its certificate is left as it is whatever its label, so a generation retired by hand stays retired. A Secret named for a generation the escrow in this checkout lacks refuses the run, since the checkout is behind the escrow the cluster was restored from. A running controller is restarted where the run changed anything or where it does not serve the committed certificate, since it reads its keys at its start, so a run that stopped before its restart is finished by the next; the certificate it serves is then held to the committed one. Refuses, before the kit is opened, while nothing is escrowed, while the checkout holds no committed certificate, and while there is no cluster; and refuses a committed certificate that is not the newest generation's. On a cluster that already holds the generations and serves the newest, it changes nothing. The key reaches the cluster by this command and by no stack, since a stack would hold it in configuration or state that every pull request's preview opens (§1 rule 6). |
| `credentials derived sealing-key check` | Any time with the kit, and with no cluster: the test of what the row is for. Opens every generation and tries every sealed ciphertext the checkout's stack files hold against each, offline, with `kubeseal --recovery-unseal` over the SealedSecret its census row in `conventions.sealed` names, and prints which generations open each; one that opens under none fails the run. A ciphertext no census row names is one ported from the legacy cluster, which opens under a legacy key in a namespace only the component that declares it names, so it is listed apart and not opened. It prints no value. |
| `credentials derived github-admin record` | Once per installation, after the `github` stack exists (§4.1 stage 6), and again on each rotation, for the GitHub admin token — into the `github` stack's config, which is where the stack and every command that pushes a GitHub secret read it. Nothing in this repository can create the value: GitHub publishes no API that makes a personal access token, so a rotation is a token generated on the account's settings page and recorded here, the step that writes it into the stack's state ("An operator stack's state", below), and the superseded one deleted on the same page. It runs before `derived sync`, which authenticates as it. |
| `credentials derived github-dispatch-key record` | After the kit exists, and after the App's page has generated a private key — which the command prints the steps for. Takes the key on standard input, or from the file `--from-file <path>` names, and escrows it as the row's next generation, so a re-run with a key already on file changes nothing and a re-run with a fresh one is the rotation. `--from-kit` reads it out of the entry a kit that still carries the key as a seed row holds, instead. A new generation is held to the recipients file as `generate`'s is (§2.2). |
| `credentials derived github-alerts-key record [--from-file <path>]` | After the alerts App's page has generated a private key — which the command prints the steps for. Takes the key on standard input or from the file `--from-file` names, and holds `k8s-base` to exist; then escrows the key as the App keys' `record` does, and seals the generation that holds it with `kubeseal` strict for the Secret it is read from in the monitoring namespace, writing the ciphertext in the clear at `sealedSecrets["github-alerts-key"]["private-key"]` in `k8s-base`'s config and reading it back. The new ciphertext under `escrow/github/alerts-key/` and `Pulumi.k8s-base.yaml` are then committed together. A value that is not a PEM private key and a `k8s-base` stack that does not exist each refuse before anything is written. A fresh key and this command again is the rotation. |
| `credentials derived github-trigger-key record [--from-file <path>]` | The same for the trigger App's key: it is escrowed under `escrow/github/trigger-key/` and sealed at `sealedSecrets["github-trigger-key"]["private-key"]` in the same run, with the same refusals, and the two files are committed together. `--from-kit` reads it out of the entry a kit that still carries the key as a seed row holds, as the dispatch key's does. |
| `credentials derived github-alerts-key seal` / `credentials derived github-trigger-key seal` | Where `k8s-base`'s config holds no ciphertext of the row's key that the cluster can open. Opens the newest escrowed generation with the kit and seals it as the row's `record` does; `Pulumi.k8s-base.yaml` is then committed. While the escrow holds no generation it refuses, naming `record`, and writes nothing. |
| `credentials derived anthropic-gates-key record` | After the kit exists, and after the Claude Console has made the model gates' API key, which the command prints the steps for. Takes the key on standard input and escrows it as the row's next generation, as the App keys' `record` does, so a re-run with a key already on file changes nothing and a re-run with a fresh one is the rotation; `recover` then puts it where every `dispatch` command that asks a model gate finds it (§4.4). |
| `credentials derived ls` | Any time, with or without a kit. Prints the slot map (below): every §3 credential a channel holds, where its value comes from, and every slot it lands in, the ones still waiting on a consumer included. It reads a checked-in file, so it needs no token, no kit and no network. |
| `credentials derived sync [--only <row>] [--bundle-dir <path>]` | During bring-up, one `--only` row per run (§4.1, stage 10), and again whenever one of those values moves or a slot is lost. Copies into their GitHub secrets the rows whose value lives somewhere else — recovered from the escrow; issued under the escrowed CA, as the `ci` client bundle is, afresh on every run; or read back out of a stack's state, as the overlay network's id is too, which is no credential and which a workflow can only be handed as a secret — resolve, push, verify, per row. A row read out of a stack whose secrets another stack cannot open is copied into that stack's configuration too: the kubeconfig, out of `physical`'s state into the `k8s-base` and `apps` stacks' config, each of which must already exist, and which is left alone where it already holds the value; the stack files it writes are then committed. The same run writes the workstation's kubeconfig, its slot at `$XDG_CONFIG_HOME/kube/kluster` (`~/.config/kube/kluster` where the variable is unset or empty), mode `0600`, once both stacks are written or found holding the value, and leaves a file that already holds it untouched. The talosconfig's row, `talos`, fills one slot, the workstation's at `~/.talos/kluster`, which it writes and leaves alone the same way. A row born into its slot is out of scope and is passed over; naming one is refused, pointing at the `mint` that owns it. A row whose value a person hands over has nothing to copy: the bare form skips it, and naming one is refused, pointing at what takes the value. `--only` addresses one row. The bare form fills every row it can obtain, which once `physical` has run includes the kubeconfig, so the first milestone's bring-up names its rows instead. `--only kubeconfig` reads no GitHub admin token, since that row has no GitHub secret; it is run when `KubeconfigCopyExpiring` asks for it: a `physical` apply within the renewal window of the client certificate's expiry issues a new kubeconfig, and the copies do not follow it by themselves ([operations.md](operations.md) §2.5). |
| `credentials derived <row> recover [--generation <n>] [--stdout]` | Reading an escrowed secret back out. `derived pulumi-passphrase recover` is the common one: it fills the passphrase slot (§4.4) so `mise.toml` finds it and a local preview needs no offline database; `--stdout` prints instead of writing, for a pipe into another machine. `--generation` opens an older one, such as the CA that issued a certificate before it was superseded, where the default is the newest. A backup generation is a row of its own rather than a generation of one (§2.2), and has its row while it is in the pair the backups encrypt to; recovering an earlier one is state-backend.md §7.4. |
| `state-backend bundle operator --address <ip> [--directory <path>]` | Once per workstation, or after a certificate reissue. Writes the client bundle into its slot, which the `state-backend` stack's hooks and the `operator-stack` driver connect with. `--directory` writes it somewhere else instead — a second checkout, or a directory being staged for another machine — and the default is the slot. |
| `credentials derived <row> generate [--rotate]` | Drawing an escrowed credential the first time, and with `--rotate` replacing it on purpose (§4.2), except for the rows whose `generate` has a line of its own above that says otherwise. Generates a new value, commits its ciphertext as the row's first generation, or with `--rotate` as its next, and writes it into a workstation slot where the row has one — the passphrases do, and a row without one reaches its consumer through that consumer's own procedure (§4.2). One act, no other row touched. Without `--rotate` it refuses where the escrow holds a generation of the row, and with it where the escrow holds none, before the kit is opened and with nothing written. A run that stopped after the ciphertext and before the slot is finished by the row's `recover`, which the refusal names; a second run with `--rotate` would file one generation more. Unlocks the kit and refuses, before a value is drawn, an `escrow/RECIPIENTS` that does not name the kit's recovery recipient or holds a line `age` does not parse (§2.2). |
| `credentials derived <row> import [--from-slot]` | Escrows a value that already exists as the row's next generation, changing nothing a consumer holds (§4.2). The value comes from standard input, or from the row's workstation slot with `--from-slot` — which is how a passphrase already sitting in `.credentials/` is escrowed without being copied through a shell. Refuses an empty or wrong-shaped value: a pipe whose producer failed dies here, not at the recovery that trusted the ciphertext. Unlocks the kit and refuses the same recipients file `generate` does (§2.2). |
| `credentials kit rotate --into <new kit>` | Rotation (§4.2). Writes a new database and re-wraps the escrow to the successor recovery key in the same run; the retired one stays. A run that stopped part way is resumed by running it again with the same `--into`: the successor is opened rather than created, and each row it holds is finished rather than rotated twice. |
| `credentials kit rewrap` | The re-wrap on its own, for a recipients file edited by hand: it takes no recipients, re-encrypts every generation to whatever `escrow/RECIPIENTS` already names, names in a warning each recipient beyond the kit's, and refuses a run that no identity in hand could open afterward. It opens with the one key the kit holds, so a rotation interrupted part way is not its case (§4.2: that is `kit rotate --into` the same file, again); an ordinary kit rotation never calls it. |
| `credentials derived check` | Any time, kit or no kit: every escrowed row the register names is present, generations run from 1 with no gap, every ciphertext is an ASCII-armored age file, every line of `escrow/RECIPIENTS` is a recipient the pinned `age` parses — a line it refuses is named by its number and its content is never printed, and a line holding a private key, in any case and whatever quotes surround it, is refused before `age` sees it — nothing is escrowed under a label the register does not name, no stray file sits in the directory, the backup recipients file names each generation of the appliance's window once and nothing else, each escrowed and each a native recipient the pinned `age` parses, a refused line named by its number alone, no backup generation newer than the pin is on file or escrowed, and the host key's public half is one `ssh-ed25519` line. Either file absent is a failure: the `state-backend` stack renders the box from both and refuses to plan without them, so on a checkout before they are committed, `check` names the command that writes each. Where a rotation of the backup generations stands half done, it names what finishes it, the pin's bump or the rows left to run (state-backend.md §7.4). It opens nothing, so a clone and `age` on `PATH` are enough to run it. It is run by hand: no workflow of this repository runs it. Having no kit, it cannot tell whether one of those recipients belongs to the kit in hand, nor whether a backup recipient is the public half of the identity escrowed under its label; each writer checks that (§2.2), and `backup-age-<N> generate` computes the line from that identity. |
| `credentials kit ls [<group>]` / `show <entry>` | Looking without changing. `ls` prints entry paths and reads no field, so it can disclose nothing; a group narrows it to one branch of the kit (`seeds`), where the default is the whole of it. `show` prints one entry's non-secret fields. |
| `credentials kit password remember` | Once per machine, so a run that lasts minutes is not guarded by a password typed into it. The password is proven against the kit before it is stored, keyed by the kit's file name, so the kit opens without the prompt from whichever directory it sits in, after a move as well, and two kits of one name share the entry. |
| `credentials kit password forget` | Drops that remembered password again, for a machine that should stop holding it. |

§4.1 carries the ordering, because a command list
shaped like the register answers neither "where do I start" nor "which
of these destroys something". Every minting subcommand is **open the
slot → account check → mint → push to every slot → verify → retire the
predecessor**, and therefore idempotent: rotation is a re-run, not a
second procedure.

**The slot is opened before the platform is asked for anything**, the
account check included. A slot found shut at the push — a kit whose
password was mistyped, a stack this machine has no passphrase for —
leaves the new credential live at its provider and held by nobody. So
opening it refuses whatever can be known of the slot without writing it:
a kit that does not unlock, or whose directory takes no file; a stack
the backend does not hold, or that opens under no passphrase found here;
an Environment the admin token cannot list. A slot that opens and then
refuses the write is what the last step is for, below.

The account check is a precondition rather than a courtesy: a seed
belonging to an account this installation does not own is knowable
before anything is created — from the seed's own row for OCI, from the
zone listing for Cloudflare, from what `b2_authorize_account` answers
with for B2, from `sts:GetCallerIdentity` for AWS — and a run that
discovered it afterward would refuse while leaving a live credential
behind in that account, recorded in no register and known to nobody who
could revoke it. Every platform this program mints from records its
account in `conventions`, so no minting subcommand is without that
check. An installation that has recorded no account for a platform is
refused rather than waved through, with the identifier to record named
in the refusal: a check skipped where the fact is missing is skipped
exactly where nothing has ever pinned the account down.

**The last step is last for the mirror image of that reason**, and what
it buys is one property: *at no point does the only copy of a working
credential exist solely in this process.* Between the mint and the push
the new credential exists here and nowhere else — Cloudflare, B2 and AWS
disclose a value once, at creation, and an OCI private key is generated
on this machine and never returned by the service. A predecessor retired
there would mean that a push which then failed — an unreachable backend,
an absent passphrase slot, a read-back that does not match — ends with
the slot naming a revoked credential while the one that works is gone
with the process. Retired after the push instead, that failure costs a
re-run and nothing else: the predecessor is still live, and one extra
credential of its name stands at the provider. Nothing has to record
that stray, because every retirement here deletes *everything of that
name except the one in hand* rather than one recorded predecessor — so
the next run of the row that reaches its push clears whatever the failed
ones left, and re-running the row is both the repair and the rotation.
Every platform puts some ceiling on how many credentials of a name an
account may hold, and OCI's and AWS's are low enough to be reached by
failed runs. An AWS user holds two access keys, so one failed run reaches
the ceiling, and the next makes room by a rule (below). An OCI user holds
`oci_iam.KEY_QUOTA` API keys, so the run that would exceed it stops and
lists what the user is holding instead of minting past it. **Which of them
to keep is a question that refusal answers only where it can**, and the two
answers are different messages.

**A run that finds two access keys on an AWS user deletes one of them
before it mints.** It leaves the other until the new key is delivered.
The kit names a seed's live key, so a rotation deletes the other one. A
derived key's slot is not read, so of its two keys the newer is deleted:
a run that stopped at its delivery, the likelier one, left the older in
the slot. Where the run had delivered and stopped at its retirement, the
newer is the one in the slot, and the consumer is without a key until
the run in hand has delivered its own and the stack file is applied, as
after every mint. The log names the key that is deleted and the one that
stays. So a derived key's run whose retirement fails is not run again for
that: its refusal says that the new key is delivered, and names the old
one and the command that deletes it. A seed's is run again, as its refusal
says, and leaves the seed one key.

**For a derived row of OCI's, and for its seed create, it cannot.** A derived
credential is in a slot this program never reads, delivered there as a
secret; a seed create has nothing in hand to compare against, because the
row it is about to write is the first thing that would hold a private
half. Either way nothing here picks the live key out of the strays. That
refusal says so, and names the two moves that are safe without knowing —
delete all but one and re-run, or delete all of them and re-run, since
the re-run mints a fresh key and writes it down either way.

For a **seed rotation** it can, and must. The key at stake is the one
the kit holds the private half of and the one the command is signing
with, so that refusal names it as the key to keep and lists the rest as
the ones to delete. Offering the delete-everything move here would be
inviting the operator to spend the seed's own key, after which the row
comes back only from the account root — through **`credentials seed oci
create`**, not `kit bootstrap --only oci`: the kit still holds the row
and only its key at OCI is gone, and the walk skips what the kit already
has, where the single-row create probes nothing and overwrites both
halves.

That refusal is also the one a sweep that could not make room produces,
which usually means the row predates the identity-domain attribute
retirement goes through — the state §4.3 describes. So it points at
`credentials seed oci domain` unconditionally rather than only where the
console refuses too: an operator whose console deletes the strays by
hand has cleared the symptom and will strand another key on the next
rotation.

**A superseded credential is deleted once nothing dials with it**, which
is later than the `record` that delivers its successor. A stack's state
records the credential of each provider, and a refresh dials with the
recorded one (framework/ci.md §3, framework/pulumi.md §5.3 E13), unless
it runs the program, as the refreshes of `physical` in CI do. Those, and
each run of the deploy chain, dial with the one in the stack file that
`main` holds. So a credential that a person deletes in a console is
rotated in this order:

1.  Make the new one, and `record` it.
2.  Land the stack file, and let the deploy run: the stack's `up` writes
    the new one into its state.
3.  See a refresh pass on it. The drift run refreshes every stack CI
    deploys: `mise x -- gh workflow run drift.yml --repo Aetf/kluster`.
4.  Delete the superseded one.

A `mint` retires the predecessor itself, in the run that writes the new
one, so its stack file is landed right after it. Until that deploy's `up`,
a run from `main` and a refresh are refused at that provider.

**An operator stack's state records the credential too**, in the entry of
the provider that uses it, and every `plan` and `up` of the
`operator-stack` driver first refreshes under the recorded one
(framework/pulumi.md §3.3). Once that one is retired, both fail until the
state holds the new one. No row writes there, so a rotation by
`oci-state-backend mint`, `b2-state-backend-management mint` or
`github-admin record` has a step after it, an `up` without a refresh,
aimed at the stack's providers alone:

    operator-stack state-backend pulumi --issue N up --target '**pulumi:providers:*::*'
    operator-stack github pulumi up --target '**pulumi:providers:*::*'

What it leaves alone, what to read before it and what to do where its
preview fails are physical/state-backend.md §7.5, "Rotating a provider's
credential", and hold for both stacks. A mint retires the predecessor in
the run that pushes the new key, so its step comes right after it. The
superseded GitHub token is deleted by hand, and is deleted after the step.

The slot map (below) does not drive those pushes; it records where they
land, naming each config key by importing it from the code that writes
it, so the two cannot say different things. `generate` keeps that
shape — **generate → escrow → push → verify**. Over an escrowed row that
has a generation it draws nothing; `--rotate` is what drops the
idempotence, deliberately: each run with it files the next generation,
which is exactly what rotating that row means (§4.2).

Two global options sit in front of every subject. `--kdbx` names the
kit, and `$KLUSTER_KDBX` names it where `--kdbx` is not given; a command
that opens the kit with neither is refused, naming both, because the kit
is one file in the operator's synced folder (§2.1), and only those two
say where. `--kdbx` is for a kit other than that one: a stick out
of its envelope, or a successor being checked. `--escrow` names the
registry directory (otherwise this checkout's `escrow/`), for a registry
in a second clone.

A kit's path that cannot be followed to a file, or to a place that is
free for one, is refused by every command that opens a kit or makes one,
with the path and what stops it: a link that leads nowhere, such as one
to a stick that is not mounted, a directory the user may not enter, or
something there that is not a file. Such a path is not one with no kit,
so no new kit is made there.

A third option, `--bundle-dir`, sits on every command that reaches the
state backend rather than in front of the subject: each that writes into
a stack's configuration — every `mint` of a config secret, every device
row's `record` — and each that pushes a GitHub secret, because the admin
token it pushes as is read out of the `github` stack's configuration —
`derived sync`, `derived drill-age-identity generate`, and the mints that
push their own carriers. A config command selects its stack in the state
backend, so reading or writing a stack's configuration means reaching
the backend, which is
the client bundle plus the stack's passphrase — the stack passphrase or
`physical`'s, each read from its workstation slot (§4.4) or, where that
holds none, recovered with the kit, or the operator passphrase §2's
chain finds; the flag says
which bundle, and the default is the workstation slot (§4.4)
`state-backend bundle operator` writes. The `state-backend` stack's rows
need no bundle, its state being committed rather than in the backend,
and the `record` of the dispatch App's key and of the model gates' key
has none either: it files into the escrow and reaches no stack.

§3's minted rows are `credentials derived <row> mint`, and its escrowed
rows are `credentials derived <row> generate`. A row is implemented
when it has a slot to be delivered into: minting a credential that has
no slot to be delivered into would park a secret, which rule 2 forbids.
Delivered today are the zones token, the gateway's ACME token and its
dynamic DNS token, the OCI keys of the `physical` stack and of the
appliance, both B2 management keys, the archive bucket's management key,
the state dumps' freshness key and the drill's OCI and B2 keys — and the drill age identity and the
appliance's SSH host key, which their `generate` draws rather than
mints, and its server key, which its `issue` issues from the escrowed
CA, each delivered the same way. Those of the `state-backend` stack are
delivered into that stack's configuration, which its program reads: the
slot exists, so nothing is parked. The
DNS-01 token is delivered too, sealed to the cluster into `k8s-base`'s
configuration (below), and so are the backup buckets' writer keys,
which `physical` mints and `credentials derived b2-writer seal` seals
into `apps`'s, and `monitoring`'s and the etcd snapshots' into
`k8s-base`'s, beside the etcd snapshots' reader key, which `b2-reader
seal` seals into `k8s-base`'s. The GitHub-secret half of a row is
delivered separately, by `credentials derived sync` rather than by the
row's own command, for the rows whose value can be obtained without
minting one (below).

§3's **device rows** are neither minted nor escrowed, so they are
`credentials derived <row> record`: the command prints the steps that
create the credential — in a console, or by drawing it where no console
does — takes the value without echoing it,
and pushes it into the config of the stack that reads it, proven by
reading it back like every other config secret. A value may be handed in
instead of typed, which is what makes a scripted run possible — a secret
as a *path* and never as an argument, because an argument would put the
credential in the process table of a shared machine, with `-` reading
standard input. The console steps live beside the row (`devices.py`) for
the reason §2's live beside theirs: a runbook would be a second place
for them to be wrong.

**A command line that `credentials` cannot read is refused without being
repeated**, as is one of `state-backend` or `etcd-snapshot`, which take
an age identity by a file (`kluster.lib.command_line`). An option is
taken only as spelled whole, so `--token <value>` is refused rather than
read as `--token-file` with the value for a path. The refusal names the
option, or, where the option's value was read as a row or a verb, says
that an option ahead of it may be misspelled, and it withholds the rest
of the command line. A file that a `-file` option or a prompt names, and
that cannot be read, is refused in one line that says why and leaves its
path out, since what stands there may be the secret itself. So is a dump
that `state-backend restore` cannot read, and a name given to
`etcd-snapshot fetch` that does not begin with `etcd/`. A secret given as
an argument has been in the shell's history and the process list all the
same, so it is replaced.

**A value the cluster consumes is sealed by the command that obtains it,
in the same run, or by its row's `seal` from where the value is already
held, the configuration or the escrow** (`sealing.py`), and is never
copied by `sync`: `kubeseal` draws a session key for every seal, so a
seal is a delivery and not a copy. The command seals to the committed
certificate of the sealing key
(`src/kluster/conventions/sealing-certificate.pem`, §2.2) and asks the
cluster for nothing, so a value is sealed as well before there is a
cluster as after, and opens in one that holds that generation, which
`credentials derived sealing-key restore` gives it. It seals each data
key at its row's scope for the name and namespace its row in
`conventions.sealed` gives it, and writes the ciphertext in the clear at
the row's path in the declaring stack's configuration, reading it back
as written and as plain. A checkout whose certificate is missing or has
expired is refused before anything is minted or asked for, naming the
command that writes one: `credentials derived sealing-key generate`, with
`--rotate` where the one there has expired.
`kubeseal` is pinned in `mise.toml`: the format is the controller's own
hybrid encryption, and the tool built for it is what writes it. The
DNS-01 token is sealed by its `mint`; alertmanager's webhook, the mail
relay's DKIM key and Grafana's client each by its `record`, which writes
nothing else; and the BGP session password by its `record`, or by its
`seal`, which seals again the value it reads back out of `physical`'s
configuration. The writer keys are sealed by `b2-writer seal`, which
reads them out of `physical`'s state, the etcd snapshots' reader key by
`b2-reader seal`, which reads it from there too, Authelia's storage
encryption key by its `seal`, which seals what the escrow holds, and the
keys of the alerts App and the trigger App each by its `record`, which
escrows it first, or by its `seal`, from the escrow. The archive bucket's
writer key is sealed by its `mint`, for `apps`.

The **App-key rows** carry the same verb one slot over (`escrow.py`):
console steps printed, the value taken on standard input, and the escrow
generation written in place of a stack push, because no stack
authenticates with any of them. What the command adds there is a probe —
it opens the registry and compares before it files anything, so a value
already escrowed produces no second generation of itself. That is what
makes moving a key out of a kit re-runnable, and it is the same
discipline as the rest of §4.1: whether the work is done is answered by
looking at the product, never by a note saying a command ran.

The zones token's scope is not a list in the script: it is the
installation's zones as `conventions` names them, resolved to zone ids
through the seed at mint time, so adding a zone there and re-running the
command is the whole procedure for widening it. The push writes one key,
`cloudflareApiToken`, as a config secret. It is unqualified, which
`pulumi config set` and `pulumi.Config()` both resolve against the
project's own name — so the committed file reads
`kluster-py:cloudflareApiToken`, and the project name lives in
`Pulumi.yaml` rather than a second time in the script. The provider
package's own `cloudflare:` namespace holds nothing, for the reason
`oci:` and `b2:` hold nothing: the stack builds its provider from this
value rather than being handed one by ambient configuration, so the key
belongs to the program that reads it.

Which account those zones live in travels with neither the credential
nor the configuration. It names the account rather than opening it, so
it is code (`conventions.CLOUDFLARE_ACCOUNT`) and the stack declares
every zone against it. The mint resolves that same identifier from the
seed while resolving the zone ids, which writes nothing, and holds it
against the recorded one before it creates the token — naming both
accounts, because which of the two is stale is the operator's question.
That is what catches a kit re-seeded from another Cloudflare account,
and catching it there costs nothing: every Cloudflare mint is held to
it, so the gateway's ACME token cannot be the row that forgets.

An OCI key is pushed the same way and fills more keys, because an API key
is several things (§2.1) and a provider recovers none of them: it writes
`ociUserOcid`, `ociFingerprint` and `ociPrivateKey`, bare and therefore in
the project's own namespace like the zones token above. Those three are the
whole of the push, and all three are config secrets — the key, the
fingerprint, and the identifier naming the user the key signs as, which is
the class of fact the kit itself keeps as a protected attribute (§2.1). The
fingerprint is written although §2.1 declines to store one: the provider
takes it as an input rather than deriving it, and the command computes it
from the key it is pushing in the same breath, so the two cannot disagree.

Which account the key acts in, and where inside it, travels with neither
the credential nor the configuration. The tenancy OCID names the account
rather than authenticating to it, the region is permanent per account, and
the compartment is a boundary this program decides, so all three are code
(`conventions.OCI_TENANCY`) and the stack reads them there — at the one
line that builds the cloud provider, beside the three secrets above
([rfc-002](rfc/rfc-002-src-layout-and-the-gateway.md) §8.1, §10.3). A
fact with one home is not copied into a second, so the mint proves it
instead: before it creates anything — the compartment included — it
holds the account the seed belongs to against the recorded one and
refuses on a mismatch, naming both. A run given `--compartment` is
pointed at a drill tenancy and is not held to it, for the reason the
compartment lookup is not. It is the same shape the Cloudflare row has.
The provider's own `oci:` namespace holds nothing: with default providers
disabled there is no ambient configuration left for it to carry, and the
same is true of `b2:`, whose two keys are pushed as
`b2ApplicationKeyId` and `b2ApplicationKey`, and of `aws:`, whose two are
pushed as `awsAccessKeyId` and `awsSecretAccessKey`.

**The slot map is checked in** (`slots.py`). One row per §3 credential,
naming the source its value comes from — recovered from escrow, minted by
the row's own command, read out of a stack, or handed over by a person —
and every slot it lands in, spelled as the closed set of channels §1
rule 6 lists:
GitHub secret (repository, Environment, name), Pulumi config secret (per
stack and key), Pulumi state, escrow ciphertext, SealedSecret (its row
in `conventions.sealed`), on-box,
workstation slot, desktop secret store, device secret, controller key
Secret. The CI Environment secret, the
ops-repo secret and the `kluster` repository secret are one channel there,
differing in which repository they name and whether they name an
Environment. The Pulumi config channel is the **secret** one alone:
rule 6 names no plain committed key, so a value that file may carry in
the clear — an identifier naming an account rather than authenticating
to it — is a constant in `conventions` and no row of this map, which is
where the Cloudflare account identifier and the tenancy OCID both went.

§3 stays the human-readable view and the map is the machine-readable one,
and a test reads this document and holds the two equal — so a credential
in one and not the other fails a check rather than going unnoticed. A slot
the register promises and nothing has given a name yet — an Environment
secret no workflow reads, a sealed value no stack declares — is recorded on
the row as what it is waiting on, rather than as an invented name a future
workflow would have to guess right. Each reason is filed under the channel
it is about, in the same vocabulary the Slot column is written in, so the
qualifier there and the reason here name one slot rather than two.

**The GitHub secrets are filled by `credentials` commands run from the
workstation** — `derived sync`, and the commands that push their own
carriers; which other channels a command writes, and what none
writes, is §4.1's list. Deliberately not the `github` stack: that stack
declares the *structure* — which repositories exist, which Environments,
which of them a reviewer gates — and is applied by hand a few times a
year, while these values rotate on their own cadence and some are
generated in state after it last ran, so a stack cannot push what did not
exist when it was applied. Deliberately not CI either: a workflow holding
the credential that writes its own Environment's secrets can rewrite the
partition confining it, which is the one property that partition exists to
have (ci.md §3). The push shells out to `gh secret set`, because the API
takes a secret as a sealed box and `gh` already implements that exchange —
the alternative being handwritten cryptographic primitives for one call
site.

**Verification stops where the API does.** A pushed secret is never
disclosed again, so what a run checks is that the name is in the listing
and its timestamp moved. That distinguishes a delivered secret from a
refused one, which is the failure worth guarding against; nothing on this
channel can distinguish a correct value from a corrupted one.

**No command here compares the slot map with the live slots.** A live
slot with no map entry, or a map entry with no live slot, is found by
reading both: `credentials derived ls` prints the map, `gh secret list`
names the GitHub secrets of a repository or an Environment, and
`pulumi config` names a stack's keys, through `ci-stack` for a stack CI
deploys (§4.4). **Nothing makes that reading on a clock, and nothing
reports a difference, which is accepted** (threat-model.md §2.2): a slot
left behind stays readable where it was left until somebody reads both,
and one that is missing goes unnoticed until then or until a run needs
it. The expiry tripwires (operations.md §4) stand in for a calendar
review of the register's dates, and not for one of its slots.

### 4.1 Bring-up

Bring-up is a sequence of commands rather than one command: each stage
leaves behind the artifact the next one reads, and each is separately
re-runnable. Run again, an escrowed row's `generate` draws no second
value: it recovers a backup identity, and says of any other row that its
generation stands (§4).

**One database is opened: the kit.** The account roots the minters
borrow are not in a database this repository reads — they come from the
chain in §2: the **desktop secret store**, a token file, an environment
variable, or a prompt where a machine has none of them. The kit's own
master password is asked of the same store first
(`credentials kit password remember` puts it there),
because a run that then goes on for minutes should not be guarded by a
password typed into a process nobody is watching. A command that writes a
row of the kit asks for it first, ahead of an account root's prompt and
of a console's steps. Any other asks when it first reads the kit, and
not before: one whose work reads nothing from it, such as `credentials
derived state-backend-host-key generate`, which writes only a stack
under the operator passphrase, never asks for it. A command asks once,
however often it uses the kit. Nothing is written
to the store as a side effect of a run: each write is a command the
operator ran by name — `credentials kit password remember`,
`credentials root <name> remember`, and the `generate` and `recover` of
an escrowed row whose slot names a store, today the operator
passphrase's two and the model gates' key's `recover`.

0.  `credentials root <name> remember` — once per machine and root,
    for the account roots the mints borrow (§2). Skipping it costs a
    prompt rather than a failure, which is also how a headless run works.
1.  `credentials kit bootstrap` — fills the kit with every §2 row, the
    recovery key included, creating the kit if it is absent, at the
    path `--kdbx` or `$KLUSTER_KDBX` names in the synced folder (§2.1).
    A row whose platform can mint it is minted; the rest stop and print their
    console steps. The AWS row's account root is a sign-in that lapses within
    minutes, so the walk is run as stage 13's step 2 runs `seed aws create`,
    in a subshell that takes the key of one. The kit is all it writes secrets to; the recovery
    row additionally writes `escrow/RECIPIENTS` into the checkout — the
    public half, and a file to commit.
2.  `credentials derived operator-passphrase generate` — the operator
    passphrase, before anything reads or writes an operator stack's
    config. It is stage 5's command on a second row, and it is separate
    from stage 5 for the one reason the row exists: this value goes to no
    Environment, so the stacks it opens — the one whose config carries
    the forge's admin token, and the appliance's — are unreadable by
    anything CI can start (§1 rule 6). A machine that skips it does not
    silently fall back to the stack passphrase: every `credentials`
    command that would touch those stacks refuses by name, and a bare
    `pulumi` run refuses with `incorrect passphrase`, the committed
    `encryptionsalt` verifying this passphrase and no other (§4.2 on why
    that line stays).
3.  `operator-stack state-backend pulumi --issue N stack init`, then
    `credentials derived oci-state-backend mint`,
    `credentials derived b2-state-backend-management mint`,
    `credentials derived state-backend-ca generate`,
    `credentials derived state-backend-server issue`,
    `credentials derived state-backend-host-key generate` and
    `credentials derived backup-age-1 generate` — the `state-backend`
    stack's configuration, which every key the appliance is rendered
    from lives in, and the first thing to escrow (§2.2). The stack's
    state is committed, so its first checkpoint comes from the driver,
    which lands it (framework/pulumi.md §3.3), and every row after it
    refuses until it exists. Then the appliance's own OCI key, confined to the compartment
    `conventions` names for it, adopted where it exists and created where
    it does not; its own B2 management key; the CA, escrowed; the server
    key and certificate issued under it; the SSH host key, whose public
    half is a file to commit; and the first backup generation, escrowed,
    its public half written into the committed recipients file.
4.  `state-backend bundle operator --address <the reserved address>`,
    then `operator-stack state-backend up --force --issue N` — the Pulumi state
    backend, which every stack needs before it can act. The bundle comes
    first because the run's hooks connect with it, and it lands in its
    workstation slot (§4.4). The first launch is a create, which waits
    for `--force` like a replacement, and the run exits 3 over a backend
    that holds no stack yet, naming the first `pulumi stack init`; the
    run lands its checkpoint.
5.  `credentials derived pulumi-passphrase generate`, then
    `credentials derived physical-passphrase generate` — the stack
    passphrase, which belongs to every stack the appliance's backend
    holds but `physical` and to none of them, and `physical`'s own,
    which reaches no Environment a pull request can (§1 rule 6). Every
    `credentials` command that writes `physical`'s configuration, from
    stage 6 on, opens it under the second, so it comes first. The first
    command writes the
    workstation slot (§4.4) as well as the ciphertext, and that slot is
    what a `pulumi` run reads from here on: `mise.toml` puts the
    passphrase and the `PULUMI_BACKEND_URL` it forms from the bundle's
    connection string (physical/state-backend.md §7.5) into the
    environment of every later run, so no stage below prepares a shell.
    A second workstation that holds the kit fills the same slot once with
    `credentials derived pulumi-passphrase recover`, and one that does not
    hold the kit gets the slot in the copied `.credentials/` directory (§4.4).
    A kit that predates the escrow carries a live passphrase already and
    uses `import` here instead (§4.2), which escrows that value rather
    than replacing it.
6.  **On an installation's first backend, each stack it holds, made
    once**: `mise x uv -- uv run ci-stack <stack> stack init --no-select`
    for `dns`, `physical`, `k8s-base` and `apps`, whose passphrases stage
    5 put in their slots, and
    `mise x uv -- uv run operator-stack github pulumi stack init --no-select`.
    Each runs from the checkout, and keeps the salt of a stack file the
    checkout already holds. A backend whose stacks a dump holds is restored
    instead (physical/state-backend.md §7), and before any of these: the
    restore refuses a backend that serves any stack. A backend that serves
    none answers alike whether it is new or owed a restore, so the choice
    is the operator's and no `credentials` command makes a stack: one that
    fills a stack the backend does not hold refuses, naming both ways,
    before it mints anything or prints a console's steps, and so does any
    other `ci-stack` or `operator-stack <stack> pulumi` run, `stack ls`
    apart ([framework/pulumi.md](framework/pulumi.md) §3.4).
    Then `credentials derived cloudflare-zones mint`,
    `credentials derived cloudflare-gateway-acme mint` and
    `credentials derived cloudflare-gateway-dyndns mint` — the Cloudflare
    seed's delivered tokens: the zones token into the `dns`, `k8s-base`
    and `apps` stacks' committed configuration, and the gateway's two
    into the `physical` stack's: its dynamic DNS token and its ACME token,
    both of which the stack writes onto the device as root-`0600` files. The
    stack requires both before it runs. Each file is then committed.
7.  `credentials derived oci-physical mint` and
    `credentials derived b2-management mint` — `physical`'s minted
    provider credentials, its OCI key and its B2 management key, into its
    committed
    configuration, which is then committed like the one above. One row
    per command, and re-running one rotates that row. The OCI row
    creates the `physical` stack's compartment on its first run and
    prints the `OCID`, which is recorded in `conventions` and committed
    with the rest.
8.  On a first install, `credentials derived sealing-key generate`,
    which draws and escrows the key every value for the cluster is
    sealed to from here on and writes its certificate; the generation and
    the certificate are committed together. Then
    `credentials derived unifi record`,
    `credentials derived adguard record`,
    `credentials derived zerotier record`,
    `credentials derived bgp record` and
    `credentials derived github-admin record` — the §3 rows whose
    credential is made in the console that checks it — or, for the
    AdGuard login and the BGP session password, drawn by the operator,
    no console making one — rather than minted here. Each prints the
    steps that create it, takes the value, and writes it into the config
    of the stack that reads it, which is then committed like the rows
    above. The GitHub one is last of these because stage 10
    authenticates as it, and it needs stage 2 to have run. `bgp record`
    also seals the password into `k8s-base`'s configuration, the first
    value sealed, and that stack file is committed with `physical`'s.
9.  `credentials derived github-dispatch-key record` and
    `credentials derived github-trigger-key record`, then
    `credentials derived anthropic-gates-key record` and `recover` —
    the keys made by hand in a console and escrowed here. No stack
    authenticates with any of them, so each ciphertext is a file to
    commit. The trigger App's is also sealed into `k8s-base`'s
    configuration, by its `record`, or by its `seal` where the escrow
    already holds the key, and that stack file is committed with them.
    The two GitHub App private keys are each generated on their
    App's settings page, and stage 10 pushes each into the repository
    secret its workflow reads (§3). The model gates' API key is made in
    the Claude Console, and `recover` puts it where every `dispatch`
    command that asks a model gate finds it: the desktop secret store,
    or its slot (§4.4) on a machine with no store.
10. `credentials derived sync --only <row>`, one row per run — the
    GitHub secrets CI reads, for the §3 rows whose value lives somewhere
    else (§4). Last, because a row read out of a stack needs that stack
    to have run; a row that cannot be filled yet says which slot is
    waiting on what. **Bring-up names its rows rather than running the
    bare form**, which fills every row it can obtain: once `physical` has
    run, that includes the kubeconfig, copied out of `physical`'s state
    into the `k8s-base` and `apps` stacks' configuration, and committing
    those two files starts each stack's first `up` unattended
    (sources-of-truth.md §3). The rows are the ones `credentials derived ls`
    lists, each synced with `--only`, all but the kubeconfig's. The rows
    the first milestone's bring-up fills here are the overlay's,
    `zerotier-network`,
    `zerotier-identity-physical` and `zerotier-identity-dns`, each in a
    run of its own, with the reading and the way back
    physical/gateway-cutover.md §8.3 gives them. The kubeconfig's copy,
    `--only kubeconfig`, is neither made nor committed in the first
    milestone: it is the second milestone's first step
    (`kluster-ops#77`), `k8s-base`'s own bring-up, with both stack files
    committed afterward (operations.md §2.5). That commit starts
    `k8s-base`'s first `up`, so it waits for stage 11's sitting, and for
    `credentials derived sealing-key restore`, which gives the cluster
    `physical` has brought up the key stage 8 escrowed (§4). For every row
    with a GitHub secret it authenticates as the GitHub admin token stage
    8 recorded, read back out of the `github` stack's configuration, so
    such a run before that stage refuses by naming the command that
    fills it — and before stage 2, by naming the passphrase that opens
    it. It pushes the stack passphrase into every Environment but `physical`'s,
    `physical`'s passphrase into `physical-plan` and `physical` alone,
    and the operator passphrase into none, which is the partition ci.md
    §3 rests on.

    **Replacing the overlay CI identities**, for `ci-physical` and
    `ci-dns`, when either is in doubt. Both are generated inside the
    `physical` stack (`zerotier.Identity`, in `components/overlay/`), so
    a new one is that resource replaced, and the two identity rows of
    stage 10 run again. First the members' authorization is taken away at
    Central, in the console, which contains a leaked identity at once
    and lasts only until the next `physical` apply authorizes the roster
    again. Then, from the root of the checkout that holds
    `.credentials/`:

    ```sh
    mise x uv -- uv run ci-stack physical stack --show-urns | sed -n 's/.*URN: \(.*::kluster-identity-ci-\(physical\|dns\)\)$/\1/p'
    mise x uv -- uv run ci-stack physical up --replace '<urn>' --replace '<urn>'     # the URNs that printed
    mise x uv -- uv run credentials derived sync --only zerotier-identity-physical
    mise x uv -- uv run credentials derived sync --only zerotier-identity-dns
    ```

    The `up`'s preview is read before it is confirmed: each identity is
    replaced, and with it the member written on its node id and the flow
    rules that name its address. A CI job that joins between the `up`
    and the syncs holds an identity the roster no longer admits, and
    reaches nothing over the overlay: a `physical` job fails at its first
    dial of the device, and a `dns` job, while the exposure census
    implies no rewrite, does not notice.
11. `credentials derived cloudflare-dns01 mint`,
    `credentials derived oci-metrics mint`,
    `credentials derived oci-address-reader mint`,
    `credentials derived alert-webhook record`,
    `credentials derived github-alerts-key record`, or its `seal` where
    the escrow already holds the key,
    `credentials derived grafana-client record`,
    `credentials derived b2-writer seal --only writer-etcd`,
    `credentials derived b2-writer seal --only writer-vm-monitoring`,
    `credentials derived b2-reader seal`,
    `credentials derived state-backend-upkeep seal`,
    `credentials derived b2-freshness-dumps mint` and
    `credentials derived etcd-drill-age-identity generate` —
    every value the census `conventions.sealed` has `k8s-base` declare
    but the BGP session password, which stage 8 sealed, and the
    trigger App's key, which stage 9 did,
    including any the program does not read yet (§1 rule 6), once
    `physical`'s apply has minted the backup buckets' keys. Each is
    sealed to the cluster and its ciphertext written into `k8s-base`'s
    configuration (§4): cert-manager's DNS-01 token, minted for the
    zones the cluster serves; the metrics reader's OCI key, minted from
    the OCI seed to read the volume and VNIC metrics in the `physical`
    compartment; the address reader's OCI key, minted from the OCI seed
    to read which instance the state backend's reserved address is
    assigned to, in that stack's compartment; alertmanager's own Home
    Assistant webhook, made by the operator in Home Assistant; the
    alerts App's private key, made on that App's page and escrowed in
    the run that seals it, which `credentials derived sync --only
    github-alerts-key` then pushes from the escrow as the `kluster`
    repository secret the alert producer is handed
    (cluster/architecture.md §4.3); Grafana's client identifier and
    secret, piped from the legacy cluster's Secret by the command
    `record` prints, or given in a file of the same data once that
    cluster is gone; the client bundle the state table's daily upkeep
    reaches the state backend with, as the role `upkeep`, issued from
    the CA the kit recovers; the list-only B2 key the dump-age check
    lists the state backend's dump prefix with, minted from the B2 seed
    in the run that seals it; the age identity
    the etcd restore-verify decrypts the newest snapshot with, drawn in
    the run that seals it, whose public half the same run writes to
    `src/kluster/conventions/etcd-drill-recipient.txt`; and the backup
    buckets' keys whose consumers `k8s-base` declares, which
    `physical`'s apply minted, read out of `physical`'s state: the
    `etcd` key, which the hourly etcd snapshot uploads with, the
    `monitoring` namespace's, which both the metrics stores' backups and
    their restores use, and the `etcd-reader` key, which the
    etcd restore-verify lists and downloads the newest snapshot with. The
    stack file is then committed, with the recipient file beside it, and
    the next `k8s-base` apply hands each to what reads it. A value
    `k8s-base` gains after this stage has run is sealed by its own
    command ahead of its reader's merge (§1 rule 6), and its declaration
    adds that command to this stage, where a bring-up from scratch runs
    it. Such a bring-up meets stack files that hold no ciphertext, and
    the program stops at the first sealed value it reads (§1 rule 6),
    so there this sitting is taken, and its stack file committed, before
    the commit that starts `k8s-base`'s first `up` (stage 10): a seal
    needs no cluster. A rebuild of the cluster takes no such sitting: it
    runs over the committed ciphertexts, which open under the escrowed
    sealing key it is given first (operations.md §3.5). The sitting
    has taken effect once the next `k8s-base` apply has run and: a
    certificate is issued for the primary zone; each Gateway's Service
    holds exactly its addresses; the gateway's kernel table holds a
    route for a VIP of each family, the IPv6 one through the worker's
    link-local, which the gateway's neighbor table resolves to the
    worker's MAC (physical/gateway-cutover.md §5); an `urgent` alert
    reaches the phone; both metrics stores are `Running`; and the first
    run of each job `conventions.schedule.SCHEDULED_JOBS` names is
    `Complete` (operations.md §4), the etcd snapshot's log naming the
    object it uploaded under `etcd/` (cluster/storage.md §5). After a
    rebuild, `drill rebuild` takes these readings, and names at its end
    those that are the operator's (operations.md §3.5).
12. `credentials derived b2-writer seal` — the backup buckets' writer
    keys, at the hand-over to the first wave (cluster/migration.md §1
    item 5). `physical`'s apply has minted one key per family of each namespace
    `conventions.backup.BACKED_NAMESPACES` names; each is read out of
    `physical`'s state and sealed namespace-wide into the configuration of
    the stack that declares its readers, `apps`'s, or `k8s-base`'s for
    `monitoring`, every namespace in one run, the key of `monitoring`
    sealed again among them and stage 11's etcd snapshots' writer key beside
    them. `Pulumi.apps.yaml` and
    `Pulumi.k8s-base.yaml` are then committed. At the same sitting,
    `credentials derived authelia-storage-key seal` seals Authelia's
    storage encryption key from the escrow into
    `apps`'s configuration, after
    `credentials derived authelia-storage-key generate` on an
    installation whose Authelia has no database yet, and
    `Pulumi.apps.yaml` is committed again, with the generation
    `generate` filed under `escrow/authelia/storage-key/` where it drew
    one.
13. **The archive bucket's keys**, ahead of the merge that declares the
    bucket: the AWS seed into the kit, and the two keys minted from it into
    `apps`'s configuration. It takes an AWS account whose console the
    operator can sign in to, and the `aws` CLI at 2.32.0 or later. The
    sign-in is the account's root user, or an identity that may create IAM
    users and policies. `aws login` asks a permission of its own of such an
    identity, which AWS's managed policy `SignInLocalDevelopmentAccess`
    gives and `AdministratorAccess` includes.
    Every command runs from the root of the checkout, on `main`. None of them
    prints a secret or takes one as an argument.

    1.  Sign in, in the browser that the command opens. On a machine with no
        browser, `aws login --remote` prints an address to open elsewhere and
        asks for the code that page shows. Where the CLI has no region yet,
        `aws login` asks for one first (`AWS Region [us-east-1]:`), and any
        answer serves: the commands below name theirs.

        ```sh
        aws login
        aws sts get-caller-identity --query Account --output text
        ```

        The second command prints the account's twelve digits, which are no
        secret: they are the ones `conventions.AWS_ACCOUNT` records. A key of
        any other account is refused by every command below before it makes
        anything, and the refusal names both accounts. A sign-in that has
        lapsed is refused by `aws` itself, and `aws login` is run again.

    2.  Make the seed. The subshell takes the key of the sign-in out of the
        CLI, and the key ends with it. Where the CLI has no key to give, the
        line stops at its message, and nothing of this repository has run.

        ```sh
        (key="$(aws configure export-credentials --format env)" && eval "$key" && mise x uv -- uv run credentials seed aws create)
        ```

        It asks for the kit's master password where the desktop secret store
        does not hold it, and for nothing else. It says that the root belongs
        to the recorded account, then what it made — the policy
        `kluster-archive-boundary`, the user `kluster-seed` and an access key
        — and `AWS takes <the access key id>`, and ends by naming the row of
        the kit it wrote, with exit status 0. A refusal that says
        `ExpiredToken` is answered by the same line again, after `aws login`
        where the sign-in has lapsed as well. Any run that stopped is run
        again whole: it takes what stands and leaves one key.

    3.  See that the kit holds the seed, and sign out. The `UserName` that is
        printed is the access key id of step 2.

        ```sh
        mise x uv -- uv run credentials kit show 'seeds/AWS seed access key'
        aws logout
        ```

    4.  Mint both keys. Neither needs the sign-in. Both open `apps`, so the
        machine needs the state backend's `operator` bundle, as for every mint
        into a stack (§4.4).

        ```sh
        mise x uv -- uv run credentials derived aws-archive-management mint
        mise x uv -- uv run credentials derived aws-archive-writer mint
        ```

        Each names the user it made and the key AWS takes, and, while the
        bucket does not exist, warns that the key is shown to authenticate and
        not to reach the bucket. `Pulumi.apps.yaml` then holds
        `awsAccessKeyId` and `awsSecretAccessKey`, each under `secure:`, and
        two ciphertexts under `writer-archive` in `sealedSecrets`. Commit that
        file and land it.

A stage that fails is re-run; nothing is parked. Once the last one is
done, the kit goes back in its envelope.

**What the commands write, and what they leave to a paste.** Each
channel has a writer in this repository. `credentials kit` and
`seed` write the offline store; `credentials` writes the Pulumi config
secrets, the escrow, the GitHub secrets and the sealed values;
`credentials` and `state-backend` both write workstation slots; the
`state-backend` stack writes the on-box files; and each stack program
writes its own Pulumi state and, for `physical`, the device secrets.

-   The **SSH identities** (the UDM key and the libvirt identity) have no
    command on this side. Neither is created in a console, so there are
    no steps to print: the installation's other automation installs them
    (§3), and what is left here is a paste into `physical`'s
    configuration.
-   The **ops-repo channel** is filled by the commands of §4 that push a
    GitHub secret, for every row whose workflow is designed down to the
    secret it reads: the drill age identity's private half, which its
    generator pushes, and the drill's OCI and B2 keys, which their mint
    pushes as five carriers, both in the `drill` Environment; and, as a repository secret, the
    trigger App's key, which stage 10 pushes.
    Which workflows that repository holds is read there, as
    operations.md §4 says, and an Environment's secret reaches only a
    job whose workflow names that Environment.

Restic passwords have no command either: `claim` under a retention
class (declarative/workloads.md §3) generates its repository's password
into state and puts it in the repository's SealedSecret, so a new volume
in a namespace that already backs up needs no `credentials` run (rule
6). A namespace that starts backing up does, in rule 6's order: a row in
`conventions.backup.BACKED_NAMESPACES`, and one in
`conventions.sealed.WRITER_KEY_STACKS` when `k8s-base` rather than `apps`
declares what reads its key; the `physical` apply that mints the key;
`credentials derived b2-writer seal`, and the stack file committed; and
only then the claim that reads the key.

A bring-up delivers the seed kit; the operator passphrase;
the `state-backend` stack's configuration and the state backend it
declares; the stack passphrase and `physical`'s; the zones token, the gateway's ACME
token and its dynamic DNS token, the `physical` OCI key and the B2 management key; the credentials made by
hand that a stack reads — the
UniFi key, the AdGuard login, the ZeroTier Central token, the BGP
session password and the GitHub admin token; the App keys into the
escrow; the GitHub secrets `credentials derived sync` pushes; the
kubeconfig's copy into `k8s-base`'s and `apps`'s configuration, at
`k8s-base`'s bring-up; the values sealed into `k8s-base`'s
configuration — the BGP session password's copy, the trigger App's
key and the alerts App's, the DNS-01 token,
the metrics reader's and the address reader's OCI keys,
alertmanager's webhook, Grafana's client, the state table's upkeep bundle, the dump
freshness key, the etcd restore-verify's
age identity, and the writer keys of the etcd snapshots and of
`monitoring`; and, at the hand-over to the first
wave, every writer key, sealed into `apps`'s and, for `monitoring` and
the etcd snapshots, into `k8s-base`'s; and the archive bucket's keys,
into `apps`'s. The rows of §3 outside
that sequence, the drill's keys among them, are delivered as
`credentials derived ls` names for each, by a command of §4, by the
program that draws it, or by a paste, and it marks `unbuilt` a row whose
producer is not built.

**Resumable by probing, not by bookkeeping.** `kit bootstrap` asks whether
each row is already in the kit and skips it if so, so an interrupted run
is resumed by re-running the same command, and `--only <member>` is that
walk confined to one row — the repair for a row the kit has lost. What
it probes is the kit: a row the kit still holds is skipped whatever has
become of the credential behind it at its platform, and that state — a
provider seed's key deleted in a console, say — is repaired by
`credentials seed <member> create`, which probes nothing and overwrites
a provider row (§4's table; the recovery key has no platform to die at,
and is the one row that command refuses to overwrite). The `state-backend`
stack's refreshed plan compares the running appliance against the
repository the same way. A checkpoint file would record "this ran" instead — which
stops being true the moment a row is deleted out of the kit — and the
run after that would skip the repair.

**The console steps live in the register, not in a runbook.** Each §2
row that no API can create carries the instructions for creating it
(`entries.py`), so `kit bootstrap` prints them at the moment it stops
rather than sending the operator to look for a document.

### 4.2 `credentials kit rotate`

Two rotations live here, and the model's point is that they are
independent: rotating **the kit** (this command) touches no production
value, and rotating **one credential** (`credentials derived <row>
generate --rotate`, below) touches no other credential.

`--only <member>` re-runs one row; the default rotates the whole kit.
It **writes a new database file** (`--into`), and the retired one
is left byte-for-byte as it was: unseal the old, have each seed mint its
successor, generate a fresh recovery key, and write all of it into
the new database. The Cloudflare seed token is an explicit pause — the
script prints the console steps and waits. `--into` is created when it
is absent and opened when it exists, and an interrupted run is resumed
by running the same command again (the resume rule below). A path of
which neither can be said, such as a link to a stick that is not
mounted, is refused before any platform is asked (§4).

**The recovery row's rotation is the re-encryption.** Rotating that row
writes the successor identity into the new database and then, in the
same run, opens every generation in the registry — with either identity,
so an interrupted run resumes — and writes each back encrypted to the
successor's recipient, `escrow/RECIPIENTS` last so that the file names
what the directory actually holds. No plaintext changes, so no consumer
is touched, no stack is re-encrypted and no appliance is replaced
— that commit and the new database are the whole of a kit rotation.
`credentials kit rewrap` is the standalone form of the same
re-encryption and takes no recipients: it re-encrypts to whatever
`escrow/RECIPIENTS` already names, and it refuses outright a run that
would leave the registry with nothing in hand able to open it. Its job
is a recipients file edited by hand — a custodian's recipient added
beside the one in hand — while every ciphertext is still under the key
the kit holds. It opens with that one key, so it does not finish a
rotation that stopped part way through: from the retired kit the
ciphertexts already under the successor do not open, and from the
successor `escrow/RECIPIENTS` still names the retired key, which is
written last. That run is `kit rotate --into` the same file, again.

**What a run proves is that the new kit's seeds work, one row at a
time.** A seed that mints its own successor (OCI, B2, AWS) authenticates *as*
that successor before the predecessor's key is retired, so a run
interrupted anywhere leaves a working seed in one kit or the other; the
console-made Cloudflare token is checked for both permissions the seed
needs (§2), and for seeing the account `conventions` records among the
zones it can list, while the operator is still on the page that fixes
any of it.
No row in the walk is merely pasted in, which is what makes the run's
success mean the successor kit works.

**Every account refusal is raised before the walk starts, and a new
successor file is made after them.** The pre-flight
(`lifecycle.prove_account`) is each self-reproducing seed's account
check — what its own rotation holds against `conventions` before its
first write (the `seed oci rotate` row of the table in §4) — made for
every row before any row rotates, and nothing else.
What a check takes is the platform's business: the OCI tenancy is
stored on the row and read from it, while the B2 and AWS accounts are
knowable only by authenticating as the seed, so those checks also meet a
key that no longer authenticates, and the network. Neither of those is what the
pre-flight is for, and what falls outside its definition lands at its
row as it always did: a dead OCI seed key is met by the OCI row's own
listing, after the recovery row has re-wrapped the escrow; its repair
is `credentials --kdbx <successor> seed oci create`, which mints a
fresh seed into the successor from the account root, and the same
`kit rotate --into` then resumes past the row. A refusal the pre-flight
raises costs nothing: no predecessor is retired, no row is written, no
`--into` file is made, no console visit has been asked for, and no
second run is owed. A refusal landing after an earlier row had retired
its predecessor would cost all of those, and ordering the walk instead
would not do, because each row's check sits directly above its own
retirement, so whichever row went first would still have retired before
the next row's check ran. Each check reads the row's **live**
credential (`lifecycle.live`): the successor's row where the successor
already holds a complete one, the retired kit's otherwise — a resumed
run's B2 or AWS row in the retired kit is a key the account no longer
accepts once the first run retired it, and a check that read it there
would refuse a sound resume.
**A seed family that mints its own successor adds its account
check to the pre-flight** as well as to its own rotation, and until it
does, a kit rotation refuses it by name. A row with no account check
is left where it is: a console-made token does not exist until the
walk reaches its row, so one the dashboard made wrong is refused there,
after the rows before it have rotated — and, because the operator is
on the page that fixes it, asked for again rather than raised — an
empty paste included. Ctrl-C or end of input at that prompt stops the
run, and the refusal that stops it says which rows the successor
holds, that their predecessors in the retired kit no longer work, that
the console row and every row after it are not rotated, and that the
same command with the same `--into` resumes at that row.

**An interrupted rotation is resumed by running the same command
again.** Nothing records which row ran: the successor is probed the way
`bootstrap` probes the kit it fills, and where a row is there — its
own reader would succeed on it (`lifecycle.holds`); a row missing any
part is treated as absent and written over — the arm finishes that
row's retirement rather than minting again. The recovery arm re-wraps
to the key the successor holds, opening every ciphertext with that key
or the retired one, so a registry half under each converges; the OCI, B2
and AWS arms authorize as the successor's key and retire every other key
of the seed's name, the predecessor among them; the Cloudflare arm
verifies the stored token again — the same checks a paste gets — and
writes the same row back without a paste; a manual row is skipped. A
completed rotation run again is therefore a no-op at every platform and
reports every row; the re-wrap re-encrypts every ciphertext on every
pass, so a resume shows a diff on files whose plaintext did not change.
The retired kit is read and never written, and a successor row whose
credential the platform refuses is refused at its row, not healed: the
repair is `credentials --kdbx <successor> seed oci create` or
`credentials --kdbx <successor> seed cloudflare create`, into the
successor, after which the same `kit rotate --into` resumes past it.

**The successor file names its predecessor** — the rule that makes an
existing `--into` safe to open. A successor `rotate` creates records,
in the KDBX file's own `DatabaseDescription`, `kluster: successor of
<uuid>`, where `<uuid>` is the predecessor's root-group UUID
(`KdbxStore.uuid`): a value a copy of a file shares and a file
`KdbxStore.create` made does not, since `create` gives each new
database a UUID of its own. The marker is written once, at creation
and before any row, and an existing `--into` is refused unless its
marker names the kit in hand: that refuses the kit itself and any copy
of it (one database identity), a kit `bootstrap` wrote (no marker), and
a successor of some other kit — an older retired kit of this installation
among them, whose rows name the same principals, whose keys are dead
at every platform, and whose recovery row would otherwise be reused
by the re-wrap as the new recovery key. Escrow content cannot tell
that last case from a successor that died before its first ciphertext
(both open nothing yet), and a path comparison cannot see a copy; the
marker can.
It is lineage and not a checkpoint: it says what the file *is*, which
stays true whatever rows are later deleted from it, and it is checked
against the predecessor rather than believed. A file that exists and
carries no marker is refused by name, and the refusal says how to tell
the two things it can be apart: one that `kit ls` shows empty is a
successor that died before its marker was written and is deleted by
hand; one that shows rows is not this kit's successor.

Nothing beyond the kit is touched. The §3 credentials minted from
the retired seeds keep working, and each is replaced by re-running its
own command against the new kit: rotation neither re-mints them nor
inspects a slot, and the map §4 carries is read by the pushes rather
than by this command. The escrowed credentials keep
working for a stronger reason — their values are unchanged, only their
wrapping is.

**The retired kit is destroyable once nothing is owed to it**: every
generation in the registry opens under the successor's identity,
`credentials derived check` passes, and every seed the retired database
holds has a live successor. That is the whole criterion — a property to
verify, not a date to wait out — and the rotation run is what
establishes the first part of it.

**Rotating one credential is a generation, not a kit.** `credentials
derived <row> generate --rotate` produces a new random value, writes it
to the slot §3 names where the row has one and commits its ciphertext as
the row's next generation; adopting it is that one consumer's business —
a reissue of the server certificate and a replacement of the box for the
state-backend CA. The recovery key is only read, to hold the new
ciphertext to it (§2.2), and no other row moves. A backup identity is
the one escrowed row drawn here that it does not rotate: that is
replaced by a new label, not a generation, with the recipient swap
state-backend.md §5 describes (§2.2). And Authelia's storage key has an
order of its own, below.

**A next generation is filed only where `--rotate` asks for it**,
because filing one is enough to put it in front of every reader. The
newest generation is what `recover`, `derived sync` and every command
that issues from the row take, and what a value is sealed to, while what
is in service stays under the one before it until it is moved. So a
`generate` over a row that has a generation draws nothing. A generation
filed by mistake, which nothing has taken on, is undone by deleting its
file under `escrow/<label>/`. The one before it is then the newest
again, and the row's `recover` puts it back in the slot, where the row
has one. For the sealing key, piping what its `recover` prints into its
`import` then writes that generation's certificate back into the
committed file.

**Authelia's storage encryption key is replaced in one order**, because
its consumer is a database, which the operator re-keys by hand with
Authelia's own command. The server starts only on the generation the
database is under and refuses any other (`StartupCheck` in
`internal/storage/sql_provider.go`, at Authelia v4.39.28), so a wrong one
is an outage and costs no data. `authelia storage encryption check` says
whether a key is the database's.

1.  `credentials derived authelia-storage-key generate --rotate` files
    the next generation. *The server is still given the earlier one*, and
    if the next step is not taken, nothing it reads has changed.
2.  `credentials derived authelia-storage-key seal --generation <n>`,
    with the new number, writes that generation into `apps`'s
    configuration. `Pulumi.apps.yaml` and the new file under
    `escrow/authelia/storage-key/` are merged together, so the database
    is never under a key `main` does not hold. *The server is given the
    new generation from here on, and the portal goes down on purpose*:
    the server restarts on the changed Secret, its `Recreate` Deployment
    leaves no pod holding the earlier key, and no pod starts on the new
    one until the database is under it. So nothing has to be kept stopped
    by hand while the database is re-keyed. The run that applies the
    merge ends green all the same, since it waits for the server only
    where it changes the Deployment, and this merge changes the
    SealedSecret alone. A run that does change the Deployment meanwhile,
    or that of an application whose pod starts after the portal
    ([declarative/workloads.md](declarative/workloads.md) §1), waits its
    ten minutes and fails, with its change applied, and is run again
    after step 3. Such an application, matrix today, is down from that
    run until step 3 brings the portal back: its earlier pod is gone, and
    the new one waits. A run that changes both, or that follows one that
    failed on the portal, stops at the portal, and the application keeps
    running as it was. If the next step is not taken, the portal stays
    down: sealing the earlier generation again by its number, and merging
    that, brings it back.
3.  Once the server's log says `the configured encryption key does not
    appear to be valid for this database`, and not before, the database
    is re-keyed with `authelia storage encryption change-key`, in a copy
    of the server's pod that sleeps (operations.md §10.3 makes one). The
    copy is configured with the new generation already, so the command is
    given the earlier one as `--encryption-key`, and `credentials derived
    authelia-storage-key recover --generation <n>` hands out each. It is
    one transaction (`SchemaEncryptionChangeKey` in
    `internal/storage/sql_provider_encryption.go`, at v4.39.28), so one
    that fails leaves the database under the earlier generation and is
    run again. Once it has succeeded, the server's next restart brings
    the portal back, within minutes, or at once where its pod is deleted.

The earlier generation stays escrowed. A backup of the database taken
before step 3 opens with it alone, and a database restored from one is
under it again: the server then refuses to start until step 3 is taken
again, or until the earlier generation is sealed for it.

**A passphrase is the row whose consumer is a file in this repository**,
and adopting a new generation of one is a re-encryption rather than a
restart. `credentials derived operator-passphrase generate --rotate`
files the next generation and keeps it where `recover` would; what it
does *not* do is rewrite `Pulumi.github.yaml`, which is still encrypted
under the predecessor and whose `encryptionsalt` still verifies that
one. The adoption runs from the root of the checkout, with the successor
typed at its prompt:

    mise x -- env -u PULUMI_CONFIG_PASSPHRASE \
        PULUMI_CONFIG_PASSPHRASE_FILE=<a file holding the predecessor> \
        pulumi stack change-secrets-provider passphrase -s github

It takes the stack passphrase out of the environment `mise.toml` sets,
because `pulumi` reads `PULUMI_CONFIG_PASSPHRASE` ahead of
`PULUMI_CONFIG_PASSPHRASE_FILE`, and keeps the rest, the backend and its
bundle among it. A rotation asks for the successor at the prompt
whatever the environment holds. The command decrypts every secret the stack holds and
writes them back under a fresh salt, in place, and the file is then committed. Until it
runs, the stack file disagrees with the passphrase the chain finds, and
every command against that stack answers `error: incorrect passphrase` — loud, and repaired by
finishing the adoption or by putting the predecessor back.

**The same command re-encrypts the stack's *state*.** After rewriting
the stack file it exports the state, decrypts it under the predecessor
and imports it again under the new salt
([`stack_change_secrets_provider.go` at v3.257.0](https://github.com/pulumi/pulumi/blob/v3.257.0/pkg/cmd/pulumi/stack/stack_change_secrets_provider.go)),
so the state's salt is the stack file's from then on; for a stack whose
state is committed the checkpoint is a second file to commit. The
checkpoints the backend wrote before it stay under the predecessor. A
passphrase whose consumer is `physical` adopts through a command of its
own: `credentials derived physical-passphrase re-encrypt` runs that
change from whichever of the stack passphrase and its own earlier
generations opens the stack, recovered with the kit, and proves the
result — the configuration and the state both decrypt under the new
generation — before `Pulumi.physical.yaml` is committed and `derived
sync --only physical-passphrase` re-pushes the passphrase to
`physical`'s two Environments, immediately before the commit merges
(§4). The stack passphrase adopts through a command of its own too:
`credentials derived pulumi-passphrase generate --rotate` files the next
generation, `credentials derived pulumi-passphrase re-encrypt` moves
every stack under it — each one a run hands it to, never an operator
stack or `physical` — from whichever earlier generation opens it and
proves each move, the `Pulumi.<stack>.yaml` files and the generation's
`escrow/pulumi/passphrase/<n>.age` go into one pull request, and
`credentials derived sync --only pulumi-passphrase` re-pushes the
passphrase to every Environment but `physical`'s immediately before it
merges, since the merge's runs read it as soon as they start. Without
the escrow file, `main`'s registry is a generation behind the
Environments, and a workstation that recovers from it is handed the
earlier one. The window opens at `re-encrypt`, not at the sync. From
that run until the merge, nothing else merges into `main`, and neither
`deploy` nor `drift` is dispatched: the states have moved, while `main`
and the Environments hold the earlier generation. A run in that window
either meets `incorrect passphrase` or, on a stack whose state holds no
secret yet, succeeds and writes that state back under the earlier
generation. To recover such a stack, restore the `Pulumi.<stack>.yaml`
that `main` held before the rotation and run `re-encrypt` again; the
committed file is by then the moved one, so restoring it changes
nothing. Re-running the pull request's previews after the sync is the
end-to-end check that the Environments hold the generation the files are
under. That re-encryption is the whole of a rotation made for
custody. The sync, which takes the earlier generation out of the
Environments, is also what puts `physical`'s earlier ciphertexts in git
history out of a pull request's reach (§1 rule 6); a passphrase that
has leaked asks for more (below).

**Never repair that disagreement by deleting `encryptionsalt`.** With no
salt there is nothing to verify against, and `pulumi` mints one from
whatever passphrase is in the environment and writes it into the file —
not only `config set --secret` but every command that loads the stack's
configuration, `preview` among them, and before it looks at whether the
file holds a secret at all. That is the one operation on this path that
does not announce itself, and the way a stack encrypted apart quietly
rejoins the stack passphrase: under `mise.toml` the ambient
`PULUMI_CONFIG_PASSPHRASE` is always the stack passphrase, so a bare
`pulumi preview -s github` against a salt-less file keys the stack to
it, and the stack's own passphrase then meets `incorrect passphrase`
with nothing wrong but the salt. Done with ciphertext still in the file,
it is worse than silent: the values left behind were encrypted to the
superseded key and the new salt verifies the new one, so they decrypt
under **neither** passphrase and the file looks intact. A salt-less
stack file is therefore a hazard rather than a state — never committed,
never run against. The crossing that introduced this row is the one
time one was, because a file holding no ciphertext has nothing to lose,
and it closed with `credentials derived github-admin record` deriving
the salt from the stack's own passphrase; that is the salt
`Pulumi.github.yaml` carries.

**A value that already exists is imported rather than replaced.**
`credentials derived <row> import` escrows what a slot or a predecessor
already holds as that row's next generation. That is how a kit written
before the escrow joins the model: the live stack passphrase, CA key and
age identities become first generations, nothing production-facing
rotates, and the superseded kit is destroyable as soon as `derived check`
and a recovery of each imported row prove the registry holds them.

**A compromised recovery key is a full production rotation.** The
registry is public, so an attacker who holds that key holds every
escrowed value; re-wrapping is no answer, because it changes none of
them. The order is a new kit first — so that what comes next is wrapped
to a key the attacker does not have — and then a new value for every
row, adopted consumer by consumer: a next generation, two new labels for
the backup identities, since the pair in use is out whole
(physical/state-backend.md §7.4), and for Authelia's storage key the
order above. No
design escapes this: one offline secret able to reproduce every
generated credential is what buys the ability to recover them at all,
and the derivation seed concentrated exposure the same way.

**A leaked passphrase is a rotation of what it encrypted, not a
re-encryption.** Every `Pulumi.<stack>.yaml` is committed to a public
repository, so each ciphertext a stack's configuration has ever held
stays in the history, and whoever holds the passphrase opens all of
them; `change-secrets-provider` protects what is written after it and
nothing written before. The order mirrors the recovery key's: a new
generation of the passphrase first, adopted as above, so that what
comes next is encrypted to a value the holder of the old one lacks; then
every secret a stack under that passphrase holds as a config secret,
the history having disclosed each. A §3 row whose Slot is a Pulumi
config secret there is issued again and delivered by its own command: a
minted row by re-running its `mint`, which retires its predecessor; a
console-made row by a new value, its `record`, and the superseded one
deleted in that console in the order of §4, "A superseded credential"; the BGP password by a fresh draw, its `record`
and both ends re-applied; the SSH identities by a new pair (§3). Where
the leaked one is the operator passphrase, the provider credentials among
them have the step of §4, "An operator stack's state", and GitHub's
superseded token is deleted after it. A `secure:` value that is no §3 row
is its owner's to replace, or, where it is private rather than a
credential, disclosed for good (`budgetAlertRecipients` today).
A credential retired before the leak costs nothing, being dead at its
platform. The same passphrase encrypts the stack's state (rule 6),
which is not in git: a state secret is exposed only to whoever also
reached that state, and anywhere that held the passphrase beside a way
into the backend counts. Today every CI Environment holds the `ci`
bundle and a passphrase — `physical`'s two hold `physical`'s, every other
the stack passphrase — so a passphrase that leaked out of a job
is a state leak as well, and each state secret is then replaced with the
resource that owns it.

**A disclosed sealing key is a rotation of what it sealed, not a
re-seal.** Every sealed value is a ciphertext committed in the clear to
a public repository (§1 rule 6), so whoever holds the cluster's sealing
key opens each ciphertext the history holds under it, and sealing a
value again protects what is committed after it and nothing before. The
order is the leaked passphrase's: a new sealing key first, made as §5.5
says, so that what is sealed next is sealed to a key the holder lacks;
then every value sealed under the disclosed key issued again at its
source and sealed by its own row's command: a minted row by its `mint`,
a console-made row by a new value and its `record`, and Authelia's
storage key by a new generation, its `seal` and the re-key of its
database, in the order above. A ported ciphertext is no row, and its
value is its owner's to replace. Sealing the old values again rescues
none of them. The sealing keys' routine rotation, and what a rebuild
does with them, are §5.5.

A disclosed generation of `sealing/key` stays in the cluster until
`credentials derived sealing-key check` shows that no ciphertext on
`main` opens under it alone, and its Secret is then labelled `retired`.
It stays in the escrow, since a ciphertext in the history still opens
under it.

Rotation cadence lives with the drill program (operations.md §4); the
yearly offline day verifies the current kit against §2.

### 4.3 Retiring an OCI API key

A tenancy with identity domains refuses `DELETE
/users/{id}/apiKeys/{fingerprint}` — `IdcsConversionError: Client is
unauthorized` — to the account root and to the key's own user alike,
so the legacy call cannot retire anything. Retirement goes through the
identity domain's **self-service** endpoints instead
(`list_my_api_keys` / `delete_my_api_key`), which act only on the
caller's own user and require authentication rather than a policy.
That is why the sweep of superseded keys runs as the seed and not as
the root, and why the seed needs no permission beyond the four
statements in its policy.

Those endpoints live on a per-tenancy URL, which is discovered once —
`list_domains` in the tenancy compartment, an administrator's call on
the legacy identity client (§2) — at the moment the account root is
already in hand, and stored on the row. Rotation reads it there. A row written before that
attribute existed tries to discover it as the seed and, where the
tenancy refuses, warns and names `credentials seed oci domain`: the
one-time repair that borrows the root, records the `URL`, and returns
routine rotation to needing nothing but the kit. A rotation whose
retirement is refused is not a failed rotation — the successor is
minted, verified and stored, and the key that could not go is a
console errand.

### 4.4 What a workstation keeps, and where

Everything local a checkout needs lives in one git-ignored directory
beside `mise.toml`, so a second machine is a clone plus a copy. The kit
is one file in the operator's synced folder, which each workstation's
environment names with `$KLUSTER_KDBX` (§2.1). The two slots outside the
directory are the kubeconfig's and the talosconfig's, below the table:

| `.credentials/` | What it is | Written by |
| --- | --- | --- |
| `pulumi.passphrase` | The stack passphrase (§2.2), kept here because `mise.toml` reads it from a file on every `pulumi` run: a template can neither prompt nor open a kit. A `credentials` command that reaches a stack under it reads it here too, so a machine holding it opens those stacks with no kit, and recovers it with the kit only where the slot is absent or empty. `generate` writes it in the same act as the generation it files, and `recover` with no `--generation` writes the newest. A slot written before a rotation filed on another workstation meets `incorrect passphrase` once the stacks have moved; a `credentials` command's refusal then names this slot and `recover`, which replaces it. | `credentials derived pulumi-passphrase generate`, `credentials derived pulumi-passphrase recover` |
| `physical.passphrase` | `physical`'s passphrase (§2.2), which opens that stack and nothing else. No `mise.toml` template reads it, for the operator passphrase's reason: `PULUMI_CONFIG_PASSPHRASE` is process-global and a template never sees the stack a command names. A `credentials` command that reaches `physical` reads it here, so a machine holding it opens that stack with no kit, and recovers it with the kit only where the slot is absent or empty. `ci-stack` reads it here for a run by hand of `physical` (below). `perf record` reads it here and hands its value to the `pulumi` run that reads the control planes' addresses, in the environment every manual run of a stack CI deploys is given (`manual_run.Environments`, framework/pulumi.md §3.4; operations.md §8.5). `generate` writes it in the same act as the generation it files, and `recover` with no `--generation` writes the newest. A slot written before a rotation filed on another workstation meets `incorrect passphrase` once the stack has moved; a `credentials` command's refusal then names this slot and `recover`, which replaces it. | `credentials derived physical-passphrase generate`, `credentials derived physical-passphrase recover` |
| `operator.passphrase` | The operator passphrase (§2.2), which opens the operator stacks (framework/pulumi.md §3.3) and nothing else, on a machine whose desktop secret store does not hold it: the file layer of §2's chain, below the store. Found by the `operator-stack` driver, which hands it to `pulumi` for every run of an operator stack, and read by no `mise.toml` template: `PULUMI_CONFIG_PASSPHRASE` is process-global, so which passphrase is right depends on the stack a command names, which a template never sees. | `credentials derived operator-passphrase generate`, `credentials derived operator-passphrase recover`, where the machine has no store |
| `anthropic-gates.key` | The model gates' Claude Console API key (§3), on a machine whose desktop secret store does not hold it: the file layer of §2's chain, below the store, as the operator passphrase's slot is. Found by every `dispatch` command that asks a model gate, which asks each gate with it, and read by nothing else; the chain's last layer is `KLUSTER_GATES_API_KEY`, a variable of its own rather than `ANTHROPIC_API_KEY`, which a shell may carry for another purpose. | `credentials derived anthropic-gates-key recover`, after `record`, where the machine has no store |
| `roots/<root>.<field>` | An account root's token file — the second layer of §2's chain, written only on a machine with no desktop secret store. No tool reads one on its own; a `credentials` run does, when a mint asks for the root. | `credentials root <name> remember` |
| `state-backend/` | What a workstation knows about the appliance. The `operator` client bundle: CA, certificate, key, and the connection string for the appliance they authenticate against — which names the appliance and none of the files; the key is `0600`, which libpq insists on. `bundle operator` writes it, each time over the last, and the `state-backend` stack's hooks and the `operator-stack` driver connect with it. `known_hosts`, the box's SSH host-key pin (physical/state-backend.md §1): the committed public half, written by every `ssh` before it connects, rewritten whole rather than ever cleared. | `state-backend bundle operator`, `state-backend ssh` |
| `libvirt/` | Working files, not slots (below, and physical/homelab-host.md §6), in one directory per project and stack, `libvirt/<project>/<stack>/`: that stack's libvirt SSH identity, copied `0600` out of its config on every run that opens it, the `known_hosts` pinning the host's key, and the worker's seed image. | the `physical` stack |

**The directory is `0700`, and that is the boundary that matters**: it
is what keeps every entry inside it private, whatever mode the file
itself carries. Each secret a command or a stack puts there is `0600` on
its own account as well (`lib/workstation.write`): the passphrases, a
root's token file, the model gates' key, the OCI key and its configuration, the libvirt
identity, its pinned host key and the worker's seed image, and the
client key, which libpq refuses to use when anyone but its owner can
read it. What takes the
process `umask` under that directory holds no private key in the clear —
the bundle's CA, certificate and connection string, and the appliance's
host-key pin beside them. Every entry is recovered, re-issued or
re-pasted by the command in the right-hand column, so a lost
`.credentials/` costs a few commands and no credential.

**The kubeconfig and the talosconfig are the two slots outside
`.credentials/`**, since each belongs to the workstation rather than to a
checkout. The kubeconfig is at `$XDG_CONFIG_HOME/kube/kluster`, or `~/.config/kube/kluster` where the
variable is unset, empty or not an absolute path
(`kluster.lib.workstation.kubeconfig`). It is the file `perf` and `drill`
read unless told otherwise, and the one a `kubectl` run through `mise x`
in a checkout reads where its command names none, since `mise.toml`'s
`[env]` sets `KUBECONFIG` to it, in a workspace under `.claude/` too. It
sits beside the legacy cluster's `kube/config`, and its name keeps the
two apart. A command for another cluster, the legacy one or a scratch
one, names its file by `--kubeconfig` and never by a `KUBECONFIG=`
prefix, which `[env]` overrides. A `zsh` started under `mise x` may read
the host's own `KUBECONFIG` again from its startup files, and a
`kubectl` it runs then reads that file. `credentials derived sync --only
kubeconfig` writes it out of `physical`'s state, `0600` in a directory
created `0700` where missing, in the run that copies the kubeconfig into
`k8s-base`'s and `apps`'s configuration, and leaves a file that already
holds the value untouched. So a lost one costs that command, and the
run that renews the stacks' copies renews it too (operations.md §2.5).
A bring-up reads the cluster before that copy is made, for the
readings that need no network plugin (physical/gateway-cutover.md §8.1), so
there physical/gateway-cutover.md §8.1's setup writes the file out of
`physical`'s output itself.

**The talosconfig is at `~/.talos/kluster`**
(`kluster.lib.workstation.talosconfig`), beside `talosctl`'s own
`config`. `perf` and `drill` read it unless told otherwise, and a
`talosctl` command names it with `--talosconfig`. It carries the `os:admin`
role on every node, so it has the kubeconfig's modes. It names no node, so
each command names its own by `-n` (declarative/physical.md §2). `credentials
derived sync --only talos` writes it out of `physical`'s state as the
kubeconfig is written, with no stack to copy into and so no file to commit.
The file holds what the last such run read, so a change to the output is in
it from the next. A lost one, or one whose certificate has expired, costs
that command (§5.5). A `drill rebuild` writes both files itself
(operations.md §3.5).

**What `drill rebuild` opens with the kit is in no slot and no file.**
The sealing key's generations wait for step 8 in the memory of the run's
holder: §1 rule 6 says what a holder is and what this one exposes, and
operations.md §3.5 how it starts and ends.

**A working file is placed under its project and stack whenever its
writer overwrites or removes what is already at or beside its path.**
A working file is one a stack program writes on every run with no
resource behind it: no create records it and no delete removes it, and
it is not a slot, which a command writes for the operator to keep. Its
place is `<consumer>/<project>/<stack>/`, `<consumer>` naming what the
file is written for. Every stack run from one checkout shares
`.credentials/`, so such a file is the last writer's, and a writer that
clears its directory clears another stack's files too. The project is
in the place as well as the stack because a stack is named within its
project. An object a resource stands for on the machine running the
program has the sibling rule,
[style/pulumi.md](style/pulumi.md) under "Resources and their
contents": that one places what a create writes and a delete removes,
this one what the program writes on every run. Today: the libvirt
identity, `known_hosts` and seed, `libvirt/<project>/<stack>/`
(`components/homelab`).

`mise.toml` reads this directory — the stack passphrase's slot, the backend
URL and the three `PGSSL*` variables naming the bundle beside it —
falling back to whatever the environment already holds, and a slot that
exists outranks the environment. The slots answer for the checkout that
holds them and not under its `.claude/`, where every `jj` workspace
sits, so a workspace's `mise x` hands on the caller's values and a
`pulumi` run that needs this directory runs from the checkout that holds
it (`kluster-ops#387`), or, for the plan of a stack CI deploys, through
`local-stack-plan`, which reads it by path from any workspace; a scratch
probe runs `pulumi` as
[framework/testing.md](framework/testing.md) §5.1 says. It reads no
provider credential at all, and no passphrase but the stack passphrase.
**A run by hand of `physical` therefore takes its passphrase from
`ci-stack`**, through which every run by hand of a stack CI deploys goes
([framework/pulumi.md](framework/pulumi.md) §3.4): it reads `physical`'s
slot and gives `pulumi` that value in place of the stack passphrase.
From the checkout's root:

    mise x uv -- uv run ci-stack physical preview

The passphrase stays out of every argument, as it does in every other
run. A bare `pulumi … --stack physical` meets the stack passphrase,
and the stack file's `encryptionsalt` is a verifier: the first secret
the run decrypts or encrypts ends it with `error: incorrect passphrase`,
before anything is written. The `operator-stack` driver reads the
bundle from here too, for the stacks `mise.toml` leaves alone, and finds
the operator passphrase through §2's chain, of which this directory's
slot is the file layer; under `.claude/` it refuses to run rather than
fall back to the caller's values (framework/pulumi.md §3.3). Of those
this directory holds, the libvirt identity is `physical`'s working copy of its own config secret; each
credential a stack authenticates with is a config secret in that stack,
which the program opens with the passphrase this directory carries. **CI
walks the same path rather than a parallel one.** The four Environment
secrets that carry the `ci` bundle (`PULUMI_BACKEND_URL`,
`PULUMI_BACKEND_CA`, `PULUMI_BACKEND_CERT`, `PULUMI_BACKEND_KEY`) are
file contents, not variables a job reads: a composite action writes them
into the checkout's `state-backend/` slot before any `pulumi` runs, and
the same template resolves them there exactly as it does here. Only the
passphrase reaches a job as environment. Because each is read by
template rather than by a program, nothing on that path can prompt: that
is the whole reason these are files and not secret-store entries (§1
rule 6).

**Moving to another workstation** is copying the directory (`rsync -a`)
— one copy in place of the mixture of an `rsync` under `~/.config` and a
piped passphrase that it replaces — and the kubeconfig and the
talosconfig are written there by `credentials derived sync --only
kubeconfig` and `--only talos`. A machine meant to open
the kit also sets `$KLUSTER_KDBX` to the kit's path in its synced folder
(§2.1). A second workstation needs nothing more to
apply any stack: every credential a stack authenticates with travels in
the committed stack files, which the passphrases open. The operator
passphrase travels with the copy only where it was kept in its slot; one
kept in the desktop secret store is recovered into the new machine's
store with the kit, or typed at the driver's prompt.
**The client bundle travels as it is, wherever the second checkout
sits**: its connection string names the appliance and no file at all
(`postgres://<role>@<ip>:5432/…?sslmode=verify-full`), and the three
certificates are found through `PGSSLROOTCERT`, `PGSSLCERT` and
`PGSSLKEY`, which `mise.toml` resolves from this directory's own
location on every run. The environment is the channel a path can be
carried on because it is the one libpq and the driver behind Pulumi's
Postgres backend both read; a connection string expands nothing, which
is why the paths are not in it (physical/state-backend.md §3). The one
string is all the bundle stores of the appliance's address: each reader
is given it in the form its purpose needs — `pulumi` with the driver's
`binary_parameters=yes`, `pg_dump` and `pg_restore` naming the pooler's
session entry, a query as stored — formed from it by
`kluster.lib.bundle` (physical/state-backend.md §7.5), so a change to a
form reissues no bundle and no Environment secret.

Every slot is read where it is now and nowhere else. A copy of a slot at an older
location — a client bundle under `~/.config/kluster/`, a
`.pulumi.secret` or `.github.token` at the checkout's root — is inert,
and deleting it is the last step of moving that machine onto
`.credentials/`. Both root-level names stay in `.gitignore` all the same,
so that no `jj` command ever records a copy left there in a change.

## 5. Trust anchors

Which anchor each client verifies its peer against, and how every
anchor the installation holds or chooses is renewed, rotated and
watched. An anchor whose private half is a credential of this register
keeps its custody in its row of §3, and this section names that row
rather than restating its slot.

### 5.1 What an anchor is

**A trust anchor of the installation is a key, or a certificate
carrying a key, that a verifier accepts a peer's identity or a signed
statement against, where the installation holds the anchor's private
half or chooses the public chain its certificates end in.** A verifier
holds the anchor ahead of time, as a bundle, a pin or a trust store, or
fetches it through another anchor it already trusts. A **leaf** is a
certificate an anchor signs.

Three kinds of key are outside the census, each recorded where it
lives:

-   **A key the installation presents to a third party that holds its
    public half**, such as an OCI API key, a GitHub App key or the DKIM
    selector's key. That is a credential, and a row of §3.
-   **A platform's own peer authentication, with no verifier of the
    installation's to configure.** KubeSpan's WireGuard keys are drawn
    by Talos and distributed by its discovery service, and ZeroTier's
    membership certificates are issued by Central.
-   **A device's own self-signed certificate that the installation
    dials.** The device chooses that anchor, and row 8 of §5.2 says how
    such a dial is held.

### 5.2 Which anchor a client trusts

**A client trusts an anchor that already reaches it with nothing
distributed.** Which anchor that is follows from the kind of client:

| # | Client | Its anchor | How the anchor reaches it | Why |
| --- | --- | --- | --- | --- |
| 1 | **Anyone who dials a name the cluster serves**, from outside the cluster or from a workload in it: browsers, phones, Home Assistant, the homelab host's jobs, syncthing devices, a pod that dials a served name | The public roots: through the cluster's one issuer, and through the gateway's own issuance for its vhosts | The client's own trust store | Every client already carries the public roots, and some carry nothing else (row 6). Their renewal needs nobody (§1 rule 3). A served name is dialed through the resolvers already ([declarative/dns.md](declarative/dns.md) §4). |
| 2 | **The operator's tools and CI when they open the platform**: `kubectl`, `talosctl`, a stack's providers, and `kubeseal` where it reads the certificate the controller serves | The platform's own CA: the Talos API CA, or the Kubernetes CA | Inside the credential that authenticates the tool, the talosconfig or the kubeconfig, and copied with it (§3) | The API is dialed at an address, and the balancer's IPv4 address is among the API certificate's names ([declarative/physical.md](declarative/physical.md) §2), so the API answers while DNS is under repair. Trust rotates with the credential, so there is no second thing to distribute. |
| 3 | **A workload when it opens the platform**: a pod calling the API server, the etcd snapshot calling the Talos API, the scrape of the API server | The platform's own CA, which the platform mounts | The service account's `ca.crt`, or the Secret Talos writes for a granted service account (§1 rule 3) | The platform issues and renews it, with nobody acting (§1 rule 3). |
| 4 | **A workload that calls another workload directly**, at its Service | None of the installation's. Whatever TLS a chart or an operator speaks inside itself is that chart's anchor (§5.4), and nothing here asks a workload to verify another. | — | Namespaces are isolated by network policy, and there is no service mTLS ([cluster/architecture.md](cluster/architecture.md) §4.1). |
| 5 | **A client of the state backend**: the operator's tools, CI, the cluster's upkeep of the state table, the stack's own hooks | The state-backend CA | Inside every client bundle, beside the leaf it signs | The client dials an IP literal so that the backend does not depend on DNS, the CA's key is held offline, and the backend comes first in every recovery ([physical/state-backend.md](physical/state-backend.md) §3). |
| 6 | **A device that carries only the public roots**: Home Assistant, a printer, a phone | Row 1's anchor, so a service such a device dials is served under the public roots | — | Home Assistant verifies against the public roots alone, and offers no setting for another anchor. An unverified session from such a device is accepted only as a residual whose finding fails the test of [threat-model.md](threat-model.md) §3. |
| 7 | **A host the installation manages outside every stack**: the homelab host's jobs | Row 1's anchor | The host's own trust store, through its distribution's CA package | An anchor of the installation's on that host would be a hand edit under yadm or aconfmgr at every rotation, in a tracker that belongs to no stack and that no alert reaches ([sources-of-truth.md](sources-of-truth.md)). |
| 8 | **The installation dialing a device's own self-signed certificate**: the UniFi controller, each node's kubelet, the appliances behind the gateway's proxied vhosts (`conventions.gateway.SelfSignedUpstream`) | None. The dial is unverified, or pinned where the client can pin, and it is recorded as a residual with its actor and the clause of the test it fails. | — | The device chooses its certificate ([cluster/architecture.md](cluster/architecture.md) §4.1, "Controller door"; [declarative/cluster-infra.md](declarative/cluster-infra.md) §1, on the kubelet). |

What an actor gains under each row is bounded by the row. A key taken
from a pod that serves a name under row 1 impersonates the names its
leaf covers until the leaf expires, and nothing on any client changes. A
leaked kubeconfig or talosconfig under row 2 is its role until its root
rotates (§5.5). A leaked client leaf under row 5 is its role on the
state backend until it expires. A host under row 7 holds nothing of the
installation's to take.

### 5.3 The rules that go with it

**An anchor the installation holds is admitted only where no client of
it can be served under rows 1 to 3.** The constraint that rules those
rows out, whether of the client or of recovery's order, is written
where the anchor is declared. Today's one instance is the state-backend
CA, under the constraint of row 5. An anchor a chart or an operator
brings for its own internals is admitted with its chart and stays the
chart's (row 4): the census records it, and nobody operates it.

**A leaf never outlives the anchor a client holds for it.** A chain
whose anchor has expired is refused, a pinned anchor included, and
neither Talos ([`ca.go`
L65–73](https://github.com/siderolabs/talos/blob/v1.13.9/pkg/machinery/config/generate/secrets/ca.go#L65-L73)
at v1.13.9) nor cert-manager's CA issuer bounds a leaf's expiry by its
anchor's. So an anchor the installation holds outlives every leaf it
signs while a client relies on it: one that rotates with an overlap
starts its rotation at least one leaf lifetime before it expires, and
one that rotates only by a cut, which issues every leaf again, is cut
before it expires and is watched for its own date, since the dates of
the leaves under it can run past its own. A client of an anchor that a
platform renews under a new key holds the platform's current bundle,
never a pinned copy.

**A renewal made with nobody acting is watched for its failure, not for
its date.** Its tripwire fires once the time to renew has passed and
the leaf was not renewed, while the old leaf still serves. How each
expiry is read, by where its certificate lives, is the tripwire rule of
[operations.md](operations.md) §4.

**An anchor's public half is delivered inside the credential that
verifies against it, by that credential's row, and never as a value of
its own.** The talosconfig and the kubeconfig each carry the CA they
verify against, and a client bundle carries the state-backend CA's
certificate, so delivering trust is the same act as delivering the
credential, and a rotation's redistribution is that row filled again. An
anchor under rows 1, 6 and 7 is delivered by nobody here: the client's
trust store carries it.

### 5.4 Today's anchors

The census, as the installation stands. Each lifetime is the one its
issuer declares, counted from the anchor's generation, so a rebuild that
draws an anchor again moves its dates with no edit here. The dates in
use are read live: a cert-manager `Certificate`'s with
`mise x -- cmctl status certificate <name> -n <namespace>`, any other
`kubernetes.io/tls` Secret's with
`mise x -- cmctl inspect secret <name> -n <namespace>`, which reads the
Secret's `tls.crt` alone, and the Talos roots' off the CA certificate
the workstation's kubeconfig and talosconfig carry. How each anchor
rotates, with what is trusted while old and new both exist, is §5.5.

| Anchor | What it signs | Lifetime | Watched by | Custody |
| --- | --- | --- | --- | --- |
| Public roots, through the cluster's issuer, `letsencrypt` (ACME over DNS-01) | Each served zone's apex and wildcard together, in the Gateways' namespace; each name a raw port that serves its own TLS is dialed at, the discovery server's and emailproxy's today | Leaves of 90 days, renewed at two thirds of their life with a new key | `CertificateRenewalOverdue` ([operations.md](operations.md) §14.1) | Let's Encrypt holds the roots. The ACME account key and every leaf key are Secrets cert-manager generates. The DNS-01 token is the row "Cloudflare token (DNS-01)". |
| Public roots, through the gateway's caddy | `*.<zone>` alone, for the console and resolver vhosts ([declarative/dns.md](declarative/dns.md) §4) | Let's Encrypt's | The homelab host's daily check of the gateway, which requires 21 days left ([physical/gateway.md](physical/gateway.md) §1.6) | caddy's storage on the device. The DNS-01 token is the row "Cloudflare token (gateway ACME)". |
| Public roots, at Cloudflare's edge | The proxied names | Cloudflare's | Cloudflare's | Cloudflare's |
| Talos API CA | The Talos API's serving certificates and the etcd snapshot's `os:etcd:backup` certificate, which Talos renews; the talosconfig's `os:admin` client certificate, of one year | Ten years from the roots' generation (Talos' `CAValidityTime`) | The CA: the yearly offline day, which reads the date (§5.5). The talosconfig's leaf: nothing, which is accepted (§5.5). | The row "Talos machine secrets + talosconfig" |
| Kubernetes CA, with the service-account signing key | The API server's serving certificate and each kubelet's client certificate, which Talos renews; the kubeconfig's cluster-admin client certificate, of one year. Every pod is handed the CA as its service account's `ca.crt`. | Ten years from the roots' generation, as the Talos API CA. The signing key does not expire. | The kubeconfig's leaf: `KubeconfigCopyExpiring` ([operations.md](operations.md) §2.5). The CA: as the Talos API CA. | The rows "Talos machine secrets + talosconfig" and "kubeconfig" |
| The etcd CA and the aggregator CA | etcd's own certificates, of ten years, which nothing renews on a timer; the front proxy's client certificate | Ten years from the roots' generation, as the Talos API CA | As the Talos API CA | The row "Talos machine secrets + talosconfig" |
| State-backend CA | The box's server certificate; the `ci`, `operator` and `upkeep` client certificates | The key does not expire. Its certificate is rendered afresh at each issuance, valid for ten years, so no copy a client holds is older than the leaf beside it. Leaves last three years. | The server leaf: every run of the stack names it inside the renewal margin, and the hourly `state-backend-certificate` check is the backstop. A client leaf reports at its first use after its expiry ([physical/state-backend.md](physical/state-backend.md) §6). | The rows "State-backend CA" and "State-backend certificates (server, `ci`, `operator`, `upkeep`)" |
| cert-manager's webhook CA | The webhook's serving certificate, of seven days, held in memory | One year, renewed with a new key when a third remains | Its component's own failure | The chart's |
| CNPG's operator CA | The operator's webhook | CA and leaf of 90 days, renewed seven days ahead with their keys kept | Its component's own failure | The chart's |
| CNPG's CA for each database, one per database | The database's server certificate, and its `streaming_replica` client certificate | 90 days, renewed seven days ahead with the keys kept | Its component's own failure | The operator's, in the database's namespace. **No client verifies what it signs**: every database is one instance, so the replication identity has no peer, and an application's connection string carries no `sslmode`. The operator has no mode without such a CA, so it stays. |
| The barman-cloud plugin's self-signed pair | Each side's own certificate, which the other side pins | 90 days, renewed 15 days ahead with a new key | `CertificateRenewalOverdue` | The chart's |
| The Intel device-plugin operator's self-signed issuer | Its webhook's serving certificate | 90 days, renewed at two thirds with a new key | `CertificateRenewalOverdue` | The chart's |
| The VictoriaMetrics operator's webhook CA | Its webhook's serving certificate, which lasts as long as the CA | Ten years from the chart's first install, which draws it as the roots are drawn, at a cluster's creation. The chart discards the CA's key at render and keeps the Secret through `lookup`, so **nothing can renew it**. | Recorded and not watched: its webhook fails open, and any rebuild draws it again with the roots | The chart's |
| The sealing keys: the cluster's own, and the legacy keys carried over | Nothing: each is an encryption key, listed for the certificate `kubeseal` encrypts to and for how it comes back at a rebuild | The cluster's own changes only when a generation is filed, the controller's renewal being off, and every earlier generation is kept; each certificate is valid for ten years | — | The controller's own namespace; and from the first `credentials derived sealing-key import`, the escrow as `sealing/key`, with each generation a Secret `restore` writes (§3). The legacy keys are the row "Legacy sealing key". |
| Application identities: syncthing's device certificates, the Matrix server's signing key, the portal's OpenID Connect signing key, the SSH host keys of the state backend and the gateway | Each application's own sessions, events or tokens | As long as the identity | — | Each application or device. The state backend's host key is the row "State-backend SSH host key". |
| The legacy cluster's CA, `kluster-ca` | The legacy cluster's backend certificates, among them its emailproxy's | 90 days, with a new key at each renewal | Nothing here | The legacy cluster's. The homelab host's jobs pin its CA certificates in a file yadm holds, so a leaf can outlive the CA certificate the pin holds, and the pin gains each new CA certificate by hand while those jobs dial the legacy proxy. A gap, which goes with the legacy cluster. |

### 5.5 How each anchor rotates

Each anchor is given at a routine rotation, at a compromise and at a
rebuild, with what a verifier trusts while old and new both exist:
**overlap** where it accepts both, a **cut** where it does not, with
what fails in between.

**The public roots, through the cluster's issuer.** A leaf and its key
are renewed at two thirds of the leaf's life. cert-manager writes the
Secret, the Cilium agent hands Envoy the new pair over SDS while
connections already open keep the old one, and `reloader` restarts the
discovery server, which reads its certificate at start. Every client
verifies both leaves, so the leaves overlap with nothing refused. Let's
Encrypt and the root programs carry the overlap of the chain itself by
cross-signing, and each client follows through its own trust store. A
renewal that fails retries after an hour, and then at doubling intervals
up to 32 hours, while the old leaf serves out its last third and
`CertificateRenewalOverdue` reports it. A leaf's key that is disclosed
is answered by `cmctl renew`, which issues a new key at once; **nothing
here revokes the old leaf**, which stays valid until it expires, 90 days
at most. That is a residual: its actor holds a leaf's key out of a pod,
and the exposure ends at the leaf's expiry. A disclosed ACME account key
is answered by deleting the `letsencrypt-account` Secret, which
registers a new account under a new key, under which the certificates go
on renewing. At a rebuild the account and every leaf go with etcd: the
DNS-01 token opens as it was sealed, and each served zone's pair is
issued again under Let's Encrypt's limit of five a week for one set of
names, with a Gateway serving no certificate for a zone
until its pair is issued.

**The public roots, through the gateway's caddy and at Cloudflare's
edge.** caddy renews and swaps its own leaf on the device, as
cert-manager does in the cluster, and a compromise or a lost device is
answered on the device, on a weekly budget of its own
([declarative/dns.md](declarative/dns.md) §4). The edge is Cloudflare's,
and nothing here acts on it.

**The Talos roots and the service-account key.** Talos accepts several
CA certificates beside the issuing one for two roots alone, the Talos
API CA and the Kubernetes CA, through `.machine.acceptedCAs` and
`.cluster.acceptedCAs` ([`v1alpha1_types.go`
L245–254](https://github.com/siderolabs/talos/blob/v1.13.9/pkg/machinery/config/types/v1alpha1/v1alpha1_types.go#L245-L254)
at v1.13.9). The etcd CA, the aggregator CA and the service-account key
are single values. So the roots rotate by two procedures, chosen by what
was disclosed:

-   **In place, for the Talos API CA and the Kubernetes CA: the answer
    to a disclosed talosconfig or kubeconfig**, whose leaf no rotation
    of the leaf revokes. Upstream's rotation is three patches on every
    node, control planes before workers, with no reboot
    ([CA rotation, Talos v1.13](https://docs.siderolabs.com/talos/v1.13/security/ca-rotation)).
    *Accept*: the new CA joins the accepted list, and old and new client
    leaves are both trusted. *Swap*: the new CA issues and the old one
    stays accepted, so client leaves still overlap, while every server
    presents a new-CA certificate. That is the procedure's one cut: a
    client holding the old CA alone stops verifying the servers, which
    is every kubeconfig and talosconfig copy and a pod that keeps the
    old `ca.crt` in memory until it reads the file again. *Drop*: the
    old CA leaves the list, and every leaf under it is refused from
    then on, which is the revocation. A new kubeconfig and talosconfig,
    their sync and a merge follow.
-   **By a rebuild, for every root: the answer to a disclosed root and
    to expiry.** A disclosure of `physical`'s state hands over every
    root's key, and the roots that cannot overlap are rotated by a cut:
    `physical`'s secrets resource is replaced, which draws every root,
    the service-account key and the secret that encrypts the
    cluster's Secrets at rest anew, and the
    cluster is rebuilt by [operations.md](operations.md) §3.5 from
    there. An etcd snapshot does not carry over a change of roots, since
    the tokens in it were signed by the old key and its Secrets were
    encrypted under the old secret, so both stacks apply from empty, and
    the volumes and databases come back as
    [operations.md](operations.md) §3.5 says. The sealed values turn on
    the cause. At a disclosed root, whoever held it could read every
    Secret, the sealing keys among them, so every sealed value is issued
    again by §4.2's order. At an expiry nothing was disclosed, and they
    open as they were sealed, under the escrowed sealing key. Expiry is
    this procedure before the roots expire, at a date the operator
    chooses: etcd's own leaves expire within days of the roots, and no
    in-place path reaches the etcd CA, so the lead time is one rebuild.

**Gap: neither procedure can be carried out today.** `physical` renders
every node's configuration from the roots in its state, its provider's
secrets resource can only be replaced, which draws every root at once,
and `talosctl rotate-ca` draws a CA of its own, which the next
`physical` apply would render back
([`talos_machine_secrets_resource.go` L117–156](https://github.com/siderolabs/terraform-provider-talos/blob/v0.11.0/pkg/talos/talos_machine_secrets_resource.go#L117-L156)
at v0.11.0). The replacement of that protected resource, the first step
of the rebuild, is unproven as well. Until a procedure exists, a
disclosed kubeconfig or talosconfig stays valid until its leaf expires,
and §4.2's "issued again" does not revoke the copies a leaked
passphrase disclosed.

**The roots' expiry is read on the yearly offline day**
([operations.md](operations.md) §4), which is the watch §5.3 asks for. No
alert reads it, and `KubeconfigCopyExpiring` does not stand in for one: it
reads the leaf, which can outlive its CA. The roots are drawn together, each
for ten years, and those in use expire in November 2036. This prints the date
of the Kubernetes CA and then of the Talos API CA, off the workstation's two
client files, and the etcd CA and the aggregator CA expire with them:

    for f in "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" ~/.talos/kluster; do
        sed -nE 's/^ *(certificate-authority-data|ca): *//p' "$f" | base64 -d | openssl x509 -noout -enddate
    done

From that date on, every client of the two APIs is refused, the nodes and
etcd's members among them, and what runs goes on only until it has to start
again. No last copy can be taken through an API that refuses everybody. So
new roots have to be in place before it, and the gap above has to be closed
before that: the reading says how long is left for both.

**The talosconfig's and the kubeconfig's leaves.** The provider issues
each again from the CA in `physical`'s state: the talosconfig's at any
plan in which it has under a month left, an expired one included, and
the kubeconfig's in any apply inside its renewal window. The kubeconfig's
copies follow by `credentials derived sync`, which
`KubeconfigCopyExpiring` asks for ([operations.md](operations.md) §2.5).
The talosconfig's one copy, the workstation's slot at `~/.talos/kluster`,
follows by `credentials derived sync --only talos` (§4.4).

**Accepted: no tripwire reads the expiry of the talosconfig's leaf.** Under
an expired one every `talosctl` command fails with a certificate error, and
nothing that runs unattended reads the slot. `perf record` does not stop: it
logs that the nodes' files are not recorded and records etcd alone, so its
first lines are read before a run leans on it. The sync mends it. In the
leaf's last month every plan of `physical` issues it again, so the drift run
fails on it until an apply, as it does for the kubeconfig's
([operations.md](operations.md) §2.5). Where no apply ran by then, the state
holds the expired one too, and an apply comes first.

**The state-backend CA.** The CA itself does not rotate on a routine:
its key does not expire, and its certificate is rendered afresh at every
issuance. The server leaf rotates by `credentials derived
state-backend-server issue`, a commit and the stack's replacement of the
box, which dumps, replaces and restores; clients trust the CA and not
the leaf, so every bundle verifies the new box at once, and the backend
is down for the replacement. A client leaf rotates by being issued again
by its slot's command, and the old one overlaps it until it expires. A
compromise of any leaf or of the CA is **a cut, by design**: the box
admits one CA, so a new CA is the revocation, and nothing under the old
CA opens the new box ([physical/state-backend.md](physical/state-backend.md)
§3). At a rebuild the key is read from the escrow, each command issues
again, and nothing else is owed. **The cut runs as one replacement, on two
client bundles**, one of each CA:
[physical/state-backend.md](physical/state-backend.md) §7.5, "Under a new CA".
The order has run, and that passage records the run.

**The charts' anchors.** Each is issued and renewed with nobody acting.
cert-manager's webhook CA overlaps in the webhooks' `caBundle`, to which
cert-manager's CA injector appends a new CA and from which it removes
one only once it has expired. The webhook signs under the new CA on the
event the injector reacts to, so admission of cert-manager's objects can
fail for that reaction time. The Intel operator's webhook overlaps the
same way. CNPG writes its webhook's `caBundle` with the serving leaf
itself, so the API server pins the leaf, and a renewal is a cut until
the kubelet refreshes the mounted files. The two sides of the
barman-cloud plugin's pair pin each other, and neither keeps the pair it
started with. CNPG's operator watches both Secrets, and as either is
written it drops its connections and pins what the Secrets then hold.
The plugin reads its mounted files at every handshake. So a renewal asks
for no restart, and is a cut for the kubelet's delay. In the cut the
operator reconciles no database and starts no base backup, and it tries
both again. WAL archiving goes on, since it does not cross this
connection: an instance hands its WAL to the plugin's sidecar in its own
pod, over a Unix socket. A database's CA signs nothing a client
verifies, so its renewal breaks nothing. The VictoriaMetrics operator's
never rotates, and a rebuild, or deleting its Secret ahead of the next
`k8s-base` apply, draws it again. **A chart's anchor has no compromise
procedure of its own**: its key is a Secret in the cluster, so an actor
who reads it reads that namespace's Secrets or holds a node, and
[cluster/architecture.md](cluster/architecture.md) §4.1 already yields
everything on a node to that actor. Where one anchor alone is drawn
again, deleting its Secret draws it. The `caBundle` of cert-manager's
webhooks and of the Intel operator's is emptied by hand as well, since
the injector keeps a deleted CA until it expires, and a database's CA is
deleted together with both of its leaves' Secrets, since CNPG signs
existing leaves again only when they near their expiry. A rebuild draws
every chart's anchor again.

**The sealing keys.** The controller's renewal is off, so the cluster's
key changes only when a generation of `sealing/key` is filed (§2.2):
`credentials derived sealing-key generate --rotate` draws the next and
`restore` puts it in the cluster, which then seals to it. Every earlier
generation stays, so every committed ciphertext still opens under the
key it was sealed to. A command seals to the certificate `generate` or
`import` writes into the checkout, so that certificate is trusted as
every other file of the checkout is. A disclosed key is §4.2's. At a
rebuild the keys go with etcd, `restore` writes every generation again
from the escrow before the controller first starts, and nothing is
sealed again ([operations.md](operations.md) §3.5, step 8); a restore
from an etcd snapshot keeps them ([operations.md](operations.md) §3.7).

**The application identities.** Each rotates with its application, and
its verifiers follow by a pin or by a fetch under the public roots. A
pinned public half is a committed file written by its row's `generate`,
as the state backend's host key is, so its rotation is a commit and a
replacement. A fetched key, such as the portal's key set or the Matrix
server's, reaches its verifiers with no distribution. **Gap: the portal's
OpenID Connect signing key has no rotation procedure.**
