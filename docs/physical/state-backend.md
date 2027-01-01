# Physical Design: the State-Backend Appliance

The OCI **VM.Standard.E2.1.Micro** (Always Free, x86, 1 GB) running the
Pulumi `postgres://` state backend for every stack. It sits
**beneath** every stack that keeps its state there — a bootstrap
dependency that must exist before any of them can act — so it is
declared by a stack of its own, `state-backend`, whose state is
committed to this repository rather than kept in the backend it creates
([framework/pulumi.md](../framework/pulumi.md) §3.3), and whose
machine is `src/kluster/lib/state_backend/`. Design goal: a
**zero-maintenance appliance** — the box carries no state that
`pg_dump` and a replacement can't rebuild, and every operational path
is either automated or a written playbook (§7).

The availability domain is **chosen by asking which one offers the
shape**, not taken as the first one listed: this shape is offered in
exactly one of Phoenix's three ADs. Launching into either of the other
two returns `404 NotAuthorizedOrNotFound`, an error naming neither the
shape nor the domain, which reads like a permissions problem.

> **Status**: designed 2026-08-24, extracting and completing the
> appliance design begun in [framework/ci.md](../framework/ci.md) §1
> (which keeps the *decision* — what the backend is and why it lives
> here — and points at this document for everything about the box).
> Why-it-moved-off-the-homelab and the OCI-Container-Instances
> rejection live there. **The `state-backend` stack declares the
> appliance that serves state**, whole (rfc-006 §4): the checkpoint on
> `main` records its box, and the check of §6 that reads the reserved
> address alerts where the address serves another. The box serves the
> stack's stable server certificate and SSH host key (§1), the ones
> `state-backend ssh` pins. Every resource it declares is its own: none
> carries an import.
> `src/kluster/lib/state_backend/machine/`
> holds the Butane file, the operator keys, the dump script and the
> files the `credentials derived` rows commit beside them; the
> `operator-stack state-backend` driver plans and applies the stack;
> and the `state-backend` console script renders a scratch box, checks
> the pins, writes the client bundle into its workstation slot (§3),
> logs in for diagnosis, and takes and restores dumps (§7). The
> **drill key** of §5 has its generator
> (`credentials derived drill-age-identity generate`), and its
> committed public half is among the recipients the box encrypts to
> (`committed.age_recipients`). The scheduled checks of §6 — the server certificate's
> expiry, the age of the newest dump, and the box the address serves
> against the one the checkpoint on `main` records — run hourly in the
> cluster, each a CronJob of its own (§6). Every key
> rotation this document describes is carried out with commands that exist and, for the age
> identity, a pin edit (§7.4): a reissue into the stack's configuration
> and the replacement that carries it for the server and host keys, a
> generation bump in configuration for the dump key (§1), and the
> commands the §7.1 and §7.4 playbooks name for the CA and the age
> identity; the one step no command takes is deleting a compromised
> generation's objects from the bucket early. The stack launches the
> box with the Postgres image `POSTGRES_IMAGE` pins by digest (§2). The
> restore path is designed to be proven on a clock by the drill of §7.3,
> which says how to read whether it runs and what stands unproven
> without a green run of it, and it is proven by hand by the rehearsal
> of §7.3.1, which holds the record of its runs.

## 1. OS & configuration management

**Fedora CoreOS, stable stream.** Verified facts (2026-08-24, official
FCOS docs): OCI is a supported platform (`coreos-installer download -p
oraclecloud`, x86_64), the qcow2 imports as a custom image
(PARAVIRTUALIZED launch mode), and Ignition is delivered as instance
`user_data` — FCOS reads it in place of cloud-init.

-   **Single source of truth: the `state-backend` stack.** Its
    component, `kluster.components.state_backend`, declares every entity
    the appliance is (rfc-006 §4.1): the network, the custom image,
    the instance with the Ignition its Butane file renders to, the
    reserved address, the readiness of the box on that address, the
    dump bucket and its retention, and the dump key. The Butane file is
    reviewed like any code, and so are the pins it is rendered with:
    renovate opens pin-bump PRs against
    `src/kluster/lib/state_backend/settings.py` (§2) — the Fedora CoreOS
    release and its digest among them — and humans merge them.
-   **A run of the stack is the apply path.** No configuration agent,
    no SSH mutation: any change = PR → `operator-stack state-backend
    plan`, a refreshed preview, which names every difference between
    the commit and what OCI and B2 hold → `operator-stack state-backend
    up --issue N`. A difference that does not touch the box — a security rule
    added by hand, a retention changed — is repaired in place by the
    next `up`, and the box keeps serving. A difference that replaces
    the box — a changed Ignition, any input the provider replaces the
    instance on — waits for `--force` (below). SSH exists (operator key
    in Ignition) for **diagnosis only** — `state-backend ssh` dials the
    recorded address and logs in. Note the key set is
    `src/kluster/lib/state_backend/machine/operator-keys.txt`: a
    workstation whose key is not in it cannot reach the box at all,
    which is a replacement to fix, not an `ssh-copy-id`. The no-drift
    rule is what makes "the repo describes the box" true, and the
    refreshed `plan` is what reads it: a hand edit is in the refreshed
    state, and a difference on the next run.
-   **The keys the box carries are stable.** The server key and
    certificate, the SSH host key, the dump key and the age recipients
    are each minted once and held where the stack reads them (rfc-006
    §5): the first three in the stack's configuration and state, under
    the operator passphrase, the recipients committed beside the Butane
    template. So two renders from the same commit are equal byte for
    byte, and the diff Pulumi computes on the instance's `metadata` is
    the box's bill of materials. The instance also carries a digest per
    component of what it was built from in `extendedMetadata`, in the
    clear, because `metadata` is secret, and a diff can show it only as
    changed: a planned replacement names there which component moved —
    the Butane file, the operator keys, a pin, a key, the dump key's id.
    The Butane digest is over the template's text as committed,
    comments included, so a comment-only edit moves that digest in
    place and replaces nothing.
-   **The Ignition travels compressed.** What `user_data` holds is a
    small Ignition document whose `ignition.config.replace` names the
    machine, compressed with `gzip` in a `data:` URL that the Butane
    pinned in `mise.toml` writes (`render.user_data`). Another build of
    Butane can compress to other bytes, which replaces the box, and a
    plain `up`, which says what moved, then names the `metadata` input
    with no digest beside it.
    Ignition fetches `user_data` on this platform, `oraclecloud`, takes
    it out of its base64, and then runs what `replace` names,
    decompressed, in the document's place. So OCI is handed a form it
    need not know, and nothing in the template unpacks it.
    `state-backend render` prints the same form, so a scratch box boots
    what the appliance does.
-   **The box's instance metadata is held to OCI's bound at plan.** OCI
    bounds `metadata` and `extendedMetadata` together, and refuses the
    launch of an instance over it. The old box is deleted before the new
    one is launched, so that refusal would come with no box left. The
    component therefore measures both maps and refuses before it declares
    anything, naming the size and the bound
    (`kluster.components.state_backend.launch_metadata`).
-   **First contact with the box is not trust-on-first-use.** The
    address is reserved, and the box is cattle, so every replacement
    hands the same address a machine — and the one machine whose
    compromise reaches every stack's state is the last place to answer
    that with "type yes". So the SSH identity is minted rather than
    discovered: `credentials derived state-backend-host-key generate`
    draws an ed25519 key into the stack's configuration and writes its
    public half to `src/kluster/lib/state_backend/machine/host-key.txt`,
    a file to commit; the Ignition delivers the private half as
    `/etc/ssh/ssh_host_ed25519_key`, and the stack refuses to plan while
    the configured key's public half is not the committed one. Fedora
    CoreOS uses a delivered key as it stands — `sshd-keygen@.service`
    runs only for a key type whose file is missing or empty — so nothing
    on the box overwrites it. Rotating it is generating again and the
    replacement that carries it.
-   **`state-backend ssh` holds the box to the committed pin.** The
    public half goes into a `known_hosts` file of the tool's own beside
    the client bundle, keyed by `settings.ADDRESS`, which the client is
    pointed at exclusively and under strict checking. A wrong or unknown
    key is refused rather than written down. **No client configuration
    participates in that connection** — the exec passes `-F /dev/null`,
    so neither the operator's `ssh_config` nor the machine's is read.
    That is a cut rather than a list of directives to distrust, and it
    has to be: a `ControlMaster` block, which is ordinary on a
    workstation, would otherwise let one bare login outside the tool
    leave a multiplexing socket that a later pinned exec attaches to
    with no host-key check performed at all, and a `KnownHostsCommand`
    would supply trusted keys beside the pinned file. It needs no OCI
    credential and makes no OCI call: the pin is a committed file, and
    whoever can change it is whoever can merge into `main`. Before it
    connects the run says both readings of a refusal: a box the stack
    has not replaced since the key was generated, or something
    interposed on the path. The operator's own `~/.ssh/known_hosts` is
    neither read nor written, so a bare `ssh core@<address>` outside the
    tool is unpinned by definition and the answer to it is
    `state-backend ssh`.
-   **What the box stands on is declared beside it, and repaired in
    place.** The appliance's own VCN, internet gateway, route table and
    subnet; one security list the program owns, which the subnet carries
    alone, holding exactly TCP 22 and 5432 from anywhere, the ICMP rules
    a VCN's default list carries — "fragmentation needed" from anywhere,
    which path MTU discovery needs, and every "destination unreachable"
    from inside the VCN — and all egress, every rule stateful; the box's
    one interface, in the subnet, with no public address and no network
    security group; the reserved address pointed at that interface's
    primary private address; and the dump bucket with the retention of
    §5. The security list's rules are one input of one resource, so a
    rule added by hand is part of that resource's refreshed state and a
    difference on the next run; `up` puts the list back without touching
    the box. The VCN, the subnet, the reserved address and both buckets
    are protected: a run that would replace any of them is an error, in
    a preview too.
-   **Two route-table attachments are deliberately not declared, and
    so not compared.** Besides a subnet, OCI attaches a route table to
    a private address, the interface's included, for source-based
    routing, and to an internet gateway, for ingress routing. The stack
    sets neither: it declares no private address of its own, and it
    leaves the gateway's `route_table_id` unset, which the provider
    treats as optional and computed, so whatever is there is read back
    and never differs. The subnet's table is the only one the program
    owns, and the box's one path is that table's default route out
    through the gateway; nothing here routes by source address or
    inspects ingress. So a table put on the interface or on the gateway
    by hand is drift no plan shows. A test in
    `tests/test_state_backend_stack.py` holds the subnet as the only
    resource the stack hands a route table, so declaring either later is
    a visible change.
-   **A replacement of the box waits for `--force`, and is dumped
    before it happens.** A plain `up` whose preview plans a create, a
    replacement or a delete of the instance writes nothing, names the
    digests that moved and `--force`, and exits 1; `--force` runs it,
    and `--replace` replaces the box when nothing moved. **The engine
    enforces that gate, not the driver alone**: a `before_create` and a
    `before_delete` hook on the instance refuse unless the run carries
    the replacement permission, which the driver sets on the one process
    `up --force` starts and removes from every other's environment, so a
    bare `pulumi up` passed through, or a caller's shell that exported
    the variable, fails at that step with the box untouched. The delete
    hook then dumps the box about to go, through the reserved address,
    which still points at it — the instance is replaced old box first —
    and keeps the plaintext for the restore: a dump that fails fails the
    delete, and the old box keeps serving. The new box answers on the
    reserved address once the readiness resource is created, and its
    `after_create` hook restores that plaintext and verifies it with
    `pulumi stack ls`. **The dump connects with the `operator` client
    bundle in the slot, as the restore does, unless the run names
    another** with `--dump-bundle <directory>`, which goes with `--force`
    or `--replace` and is refused where the directory holds no bundle, or
    one for another backend: the driver refuses it before the run, and the
    delete hook again before it dumps.
    The slot holds the bundle for the box the configuration describes,
    and the flag names the bundle for the box that is going: across a CA
    regeneration the old box admits only the old CA's leaves (§3), so
    its dump runs over a copy of the slot taken before the regeneration,
    and the restore, and the driver's read of the backend after the run,
    over the slot's new bundle. The driver hands the directory to the run
    as it hands the permission, on that one process alone. **Neither
    `--force` nor `--replace` stands in front of a prompt** for the
    replacement — `--yes` skips the confirmation `up` asks before it
    applies anything — so the flags mean the same thing in a playbook
    as by hand.
-   **A run that leaves the backend empty does not report success.** A
    box whose run took no dump of its own — a first launch, a launch
    after a lost box, the cutover, a run after one that died between its
    terminate and its restore — finds a backend that holds no stack and
    nothing to restore: the restore hook names `state-backend restore
    <file>`, or the first `pulumi stack init` of a site with no state
    yet, and fails, and the driver exits 3. **The record of a restore
    owed is the backend itself**, not a workstation file: after every
    `plan` and every `up` the driver asks the estate's backend which
    stacks it serves, over the `operator` client bundle, and answers 3
    while it answers and lacks a stack that it keeps, naming each, and 4
    while it does not answer — naming the address it dialed — so a
    second workstation reads what the first left behind.
-   **The stacks it keeps are the census of stacks**
    (`conventions.STACK_NAMES`), less the ones whose state is committed
    (`conventions.OPERATOR_STACKS`). A stack that was never made is
    therefore missing too: from a site's first launch until the last of
    them has had its `pulumi stack init`, and again from the merge that
    adds a stack until its own, every `plan` exits 3, and so does an `up`
    that did not itself fail, and each names what is still to be made.
    That holds nothing up: the backend is read after the run has applied
    what it was to apply, and where a step asks for a `0` or a `1`, a `3`
    that names no stack but those never made serves as well. Which of the
    two it stands for is in the run's output, as what is planned. An `up`
    that failed keeps its own status as soon as the backend serves one
    stack. A stack that is in the backend and not in the census is named
    too, and changes no status.
-   **A create beside a held address is refused, `--force` or not.**
    A run whose refreshed state holds no instance, while the reserved
    address is assigned to something, would launch a second box beside
    one another workstation launched and has not landed the checkpoint
    of, or one the stack never declared, and take the address from it.
    The driver refuses that run, naming what the address points at. What
    it reads is the address's `state`, OCI's `lifecycleState`, off the
    refresh or the import that adopts the address, and **only
    `AVAILABLE`, an address assigned to nothing, lets the launch go
    ahead**. That is the reading after the box is lost, since an
    instance's termination deletes the private address the reservation
    pointed at; a first launch, whose state holds no address, has none
    to read. `ASSIGNED` and `ASSIGNING` are the held address. A state in
    passing (`PROVISIONING`, `UNASSIGNING`, `TERMINATING`) or none at
    all says nothing of whether a box holds the address, and refuses
    too. The ids beside the state, `assignedEntityId` and `privateIpId`,
    do not say it: the provider writes each only where OCI answers one,
    so a refresh leaves them naming the lost box (`SetData` in
    `core_public_ip_resource.go` of `terraform-provider-oci` v9.12.0,
    which `pulumi-oci` 5.6.0 bridges). An address the refresh does not
    find is refused too, since OCI answers one that is gone and one the
    key may not read alike. Once the OCI console shows it gone,
    `operator-stack state-backend pulumi --issue N refresh` takes it out
    of the stack's state, and once that run's checkpoint has landed and
    merged, `up --force` reserves another as a first launch does (§4).
-   **The server certificate's expiry is a stack output.** The program
    exports when the certificate in its configuration expires, and the
    driver holds it against the **renewal margin**
    (`settings.RENEWAL_MARGIN`) on every preview: inside it, the run
    names the reissue, `credentials derived state-backend-server issue`,
    and the `up --force` that carries it, and changes nothing. The
    margin is small against the certificate's validity
    (`pki.LEAF_VALIDITY`), and wider than the certificate check's alert
    margin (`settings.EXPIRY_ALERT_MARGIN`, §6), which makes that alert
    the backstop for an appliance whose stack nobody has run rather than
    the trigger for the rotation; a test holds the two margins in that
    order.
-   **The image matters only at the next launch.** The custom image is
    imported from the pinned Fedora CoreOS release's `oraclecloud`
    artifact, checked against its digest and uploaded to the image
    bucket on the way. Both carry the release in their names, so a bump
    declares a new pair and drops the old one. A release bump alone has
    a plain `up` import the new image and leave the box, because the
    instance ignores a change of its source image — an in-place one
    would replace the running box's boot volume without deleting the
    instance, so without the dump hook — and Zincati keeps the running
    OS current. That run also deletes the image the box was launched
    from, which §7.5 avoids where a replacement follows. Beside a change
    that replaces the box, the plain `up` is held and imports nothing,
    so the import is a step of its own ahead of the replacement (§7.5).
-   **OS updates: Zincati `periodic` strategy** — reboots confined to
    a weekly maintenance window (exact window chosen at
    implementation), not finalized the moment a rollout arrives:
    the blip is the same either way, but a *scheduled* blip is never
    mistaken for an incident and never coincides with someone
    mid-operation. A reboot is a brief 5432 outage, accepted:
    Postgres shutdown is systemd-ordered, nothing corrupts, and the
    clients retry.
-   **Everything the template executes names a binary the box has.**
    Fedora CoreOS is immutable and packageless: the image is the whole
    of what is installed, and the template's own header says the rest —
    anything missing from the file does not exist on the machine. So
    each `Exec*=` head in `butane.yaml.j2`, and the shebang of every
    file the template writes executable, names either a binary the
    stable stream's image ships — its composed package set is
    `manifest-lock.x86_64.json` on the `stable` branch of
    `coreos/fedora-coreos-config`, and no Python of any kind is in it —
    or a path another unit in the same template installs, which today
    is `/opt/bin/age` from `age-install.service`. The dump script is
    shell for that reason (§5), written against `bash`, `coreutils`,
    `gawk` and `podman`, all of which the lock carries, and it runs
    `rclone` in the image `rclone-pull.service` pulls. A test in
    `tests/test_state_dump.py` reads the template as text, extracts those targets and holds them to a
    committed allowlist that cites the lock. It exists because the rest
    of the suite cannot see this failure: a script runs on a
    workstation under whatever interpreter its shebang names, and on
    the box the same shebang fails at exec — `203/EXEC`, "No such file
    or directory" against a file that is there — on every timer run.
-   **Every hand operation is a command.** The box is declared by the
    stack, and what the stack does not declare is a command of the
    `state-backend` console script: render a scratch box, ssh, pins,
    bundle, dump, restore and census. Key
    rotation rides the `credentials derived` rows that fill the stack's
    configuration and the replacement that carries what they wrote; the
    CA and age identity rotations of §7.1 and §7.4 add the generator for
    the new generation, after the pin edit §7.4 starts with for the age
    identity. The playbooks (§7) *invoke* those commands; a procedure
    that exists only as prose in a playbook is a bug.
-   **Secrets ride Ignition, accepted**: the server TLS key (§3), the
    SSH host key and the B2 upload credential (§5) are in `user_data`.
    On this box that's fine where it wasn't for cluster nodes (audit
    H1): no untrusted workload runs here, so instance metadata is
    readable only by the instance itself and OCI principals with
    compartment read — who are root-equivalent for this box anyway.
    The stack holds the same values as ciphertext under the operator
    passphrase, in its committed configuration and checkpoint (rfc-006
    §3.3). Rotating any of them is a replacement.

## 2. Postgres

-   Two plain systemd units, each `ExecStart` a `podman run --replace …`
    — not quadlets, so the box holds no `.container` file — and each
    image pinned by digest: `pgstate.service` runs Postgres at the major
    line's tag and the digest it named when the pin last moved
    (`postgres:NN@sha256:…` — `POSTGRES_IMAGE` in
    `kluster.lib.state_backend.settings`, rendered into the Butane file),
    and `pgbouncer.service` runs the pooler, `PgBouncer`, in front of it
    at a release's tag and digest (`PGBOUNCER_IMAGE`, built by the project
    behind the cluster's Postgres operator). The box runs those images and
    nothing on it moves to another:
    the containers carry no auto-update label, and no auto-update timer
    runs. A new digest — a tag rebuilt for a new base, or Postgres's for a
    minor release — reaches the box as a renovate pull request that opens
    on the first of the month, the box's images' in one, and the replacement
    that carries it (§7.2); a new pooler release, as the appliance's
    release pull request, on any day.
-   **Major upgrades take the rebuild path** (§7.2): pin bump → a
    replacement, which dumps the old box, initdb's a fresh data
    directory under the new major and restores into it. At tens of MB of state, owning `pg_upgrade` machinery
    buys nothing. (The *in-cluster* CNPG databases are the opposite
    case — their major-upgrade policy is workloads.md §4.)
-   **The data is where the image puts it.** `/var/lib/pgstate` on the box
    is mounted as the image's one volume, `/var/lib/postgresql`. From 18
    on the image keeps the data below it, in a directory it names for its
    major, and refuses to start where anything is mounted at
    `/var/lib/postgresql/data`, the volume of the majors before it
    ([docker-library/postgres#1259](https://github.com/docker-library/postgres/pull/1259)).
    It is laid out so that two majors can share a volume and `pg_upgrade`
    can link the files of one into the other. The box has no use for that,
    since it has one major in its life, but the image's own place is the one
    that no path of the unit has to name a major for.
-   Config: the pooler holds the box's one listener and the certificate
    check (§3), and Postgres has no network; data directory on the boot
    volume, of which the state is a small fraction (`state-backend
    census`, below, reports what it holds).
-   **Roles.** The image's bootstrap superuser, `postgres`, is
    reachable only on the server's Unix sockets, where `pg_hba` trusts
    it and asks for no certificate: nothing outside the two containers
    reaches them, getting there is `podman exec` as root on the box, and
    its users are the image's own initialization and the dump timer
    (§5). The superuser's `trust` line, like every `local` line,
    matches each socket the server listens on, so `podman exec` and the
    pooler's container both reach it. That container
    already holds the server key and acts as both client roles, so the
    superuser adds nothing to the state it can reach (threat-model.md
    §4, clause 2, accepted). From the network the pooler's `hba.conf`
    admits the two client roles, `ci` and `operator`, and the upkeep
    role, `upkeep` (below), by the certificate whose CN names the role,
    into `pulumi_state` and nothing else, so a certificate the CA signs
    for any other name — the superuser's included — is refused.
    Postgres's `pg_hba` admits the same roles, into `pulumi_state`
    alone, on the socket the pooler reaches it through, which nothing
    but the two containers enters (below). Both client roles are `NOSUPERUSER`
    members of `state_owner`, a role that cannot log in, and every
    session either opens acts as it (a per-role `role` setting in
    `pulumi_state`). What that role holds is exactly what Pulumi's
    Postgres backend needs: `CONNECT` on `pulumi_state` and `USAGE`
    and `CREATE` on its `public` schema, which the box's own
    initialization grants, with every grant `PUBLIC` holds on the
    database revoked; and ownership of the `pulumi_state` table the
    backend keeps its objects in, which is the role's because a
    session acting as it created the table. Ownership, and not rows
    alone, because the backend
    (`pkg/backend/diy/postgres` at the pinned CLI) runs `CREATE TABLE
    IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` every time it
    opens, and Postgres checks `CREATE` on the schema and ownership of
    the table before it looks for either object: a role that can only
    read and write rows is refused on its first command. Acting as the
    owner is what makes the table the backend creates at first use,
    and whatever a restore loads (§7), belong to the owner, whichever
    client got there first. What neither client role holds is a
    superuser's reach: no `COPY … TO PROGRAM`, no server files, no
    other database. What each can do is what the backend does — read, write
    and drop any stack's state, `github`'s included; credentials.md §3
    records that as the excess the certificates carry. The roles are
    created by `/docker-entrypoint-initdb.d`, the image's own
    initialization, from a script the Butane file delivers, so they
    exist from a fresh data directory's first start and change only
    by a replacement.
-   **`upkeep` reads and deletes rows of the state table.** It is the role the cluster's daily upkeep of the
    table connects as — the census, the prune of expired rows and the
    ceiling (below) — with a bundle sealed to the cluster
    (credentials.md §3). It is `LOGIN NOSUPERUSER NOCREATEDB
    NOCREATEROLE`, no member of `state_owner`, and acts as itself. The
    box's initialization grants it `CONNECT` on `pulumi_state` and
    `USAGE` on `public` without `CREATE`, and a default privilege of
    `state_owner`'s in `public` gives it `SELECT` and `DELETE` on every
    table that role creates. So it inserts, updates, truncates, drops
    and creates nothing, large objects included: the box revokes the
    functions that create one from every role, since no client uses
    one. The pooler admits it into the transaction entry alone, never
    the session entry. Its statements are pooled
    like every query, inside the cap, which gains no term.
    -   **A default privilege, not a grant on the table.** The table
        does not exist when the box initializes, and it comes to exist
        in two ways, each a session acting as `state_owner`: the
        backend's first open, and every restore, whose `--clean` drops
        the table and creates it again (§7). A restore takes no
        privileges from the archive, as it takes no owner from it (§7),
        so the restoring box's own default privilege is what grants
        `upkeep` the table, and an archive restores into a box
        regardless of whether either box has the role.
    -   **What it can do is the excess.** It can delete any row, a
        checkpoint included, and read every value. And since `DELETE`
        carries the right to lock the table, it can hold `ACCESS
        EXCLUSIVE` on it for as long as it keeps a transaction open
        through the transaction entry, and every stack's run waits until
        that transaction ends. Credentials.md §3 records all of it as its
        certificate's excess. The delete is not
        bounded by row: that would take a row-level policy on a table
        that both the backend's first open and every restore create, so
        the box would declare the backend's own schema, or apply the
        policy again after every restore.
-   **What one statement costs is a multiple of the value it touches.**
    Pulumi's Postgres backend (`pkg/backend/diy/postgres` at the pinned
    CLI) keeps every object in one table, `pulumi_state (key, data json,
    updated_at)`, as `{"data":"<base64 of the bytes>"}`, and moves it
    whole: a read is one `SELECT` of the value, a write one
    `INSERT … ON CONFLICT` of it, and the backend's size check, which it
    runs for every `Exists` and for every key a listing returns, is
    `octet_length((data->>'data')::text)`, which parses the whole value.
    The server process serving such a statement holds several copies of
    the value until it ends, so the box's memory under load is the
    number of such statements running at once times the size of the
    largest value they touch. The pooler bounds the first factor (below);
    `state-backend census --ceiling` reports the second, and fails on a
    value larger than the one the cap is derived for, and the cluster's
    daily upkeep runs it every day (below).
-   **A save moves the checkpoint three times, over a link of 50 megabits a second.**
    `saveCheckpoint` (`pkg/backend/diy/state.go` at the pinned CLI) reads
    the old checkpoint, writes it back as its `.bak` and writes the new
    one, each a value that crosses between the client and the box whole,
    since the backend copies a row by way of the client (`Copy` in
    `pkg/backend/diy/postgres/bucket.go`). A resource that is created or
    updated pays two saves, and the end of an `up` one more, with the
    copy under `history/` beside it. Oracle gives the box's shape up to 50
    megabits a second to the internet, and a burst above that lasts for some
    2.5 MB, while the server's own share of a save is a twentieth of a
    second. **So what a stack keeps in its state is what its saves cost**:
    a megabyte of checkpoint is half a second of each save once the burst
    is spent. The one large part of a checkpoint that is no resource of the
    stack is the API document of the custom resources' SDK, which is
    therefore generated from the definitions that programs declare objects
    of, and from no others ([pulumi.md](../framework/pulumi.md) §4). The
    largest resources are the definitions that `k8s-base` installs, which
    lose the prose of their fields on the way to the cluster
    ([cluster-infra.md](../declarative/cluster-infra.md) §1.2).
-   **The pooler is the box's one listener, and it caps what runs in
    Postgres.** It is published on 5432 and presents the server
    certificate. It asks each client for a certificate in the handshake
    and verifies one a client presents against the CA there, ending the
    handshake of a certificate another authority signed; its `hba.conf`
    then admits a connection only by such a certificate, as the role the
    CN names (above). It does not demand a certificate in the handshake
    itself (`client_tls_sslmode = require`, not `verify-full`): a
    handshake with no credential is how the certificate check (§6) reads
    the server certificate, and `verify-full` answers it with alert 116
    after the client's side of it completes, so whether the check's
    `openssl s_client` exits 0 is a race and the check would fail some
    runs. `require` admits the same connections, since `hba.conf`
    refuses one that presented none, and keeps the check deterministic.
    Postgres runs with no network at all
    and serves the pooler on a Unix socket in a directory the two
    containers share, owned by Postgres's user, with the pooler's group
    and no access for anyone else. Its one TCP address is the
    container's own `127.0.0.1`, which nothing outside the container
    reaches and `pg_hba` admits no one on; it is how the pooler's unit
    tells the serving Postgres from the image's initialization, whose
    temporary server listens on its sockets alone. `pgbouncer.service`
    starts once Postgres answers there, so the first handshake a new
    box completes is one whose state already answers, which is what the
    replacement's restore hook takes the readiness wait to mean.
    -   **Two entries for the one database.** `pulumi_state`, the
        database's own name, is pooled per transaction and carries every
        `pulumi` session and every query, every role's alike:
        a client holds a server process for one transaction, so a
        connection a `pulumi` process keeps idle holds none.
        `pulumi_state_session` (`settings.SESSION_DATABASE`) maps to the
        same database, is pooled per session with one server process,
        and admits `operator` alone; `pg_dump` and `pg_restore` connect
        through it — `state-backend dump` and `restore`, and the
        replacement's hooks. They set session state — among it an empty
        `search_path`, which a restore sets for its whole session — that
        the transaction entry would hand the next client it lends the
        same server process, whose `pulumi` then cannot create its
        table.
    -   **Why neither deadlocks.** A `pulumi` statement runs on its
        own, outside any transaction, in one round trip, so it holds a
        server process for that alone; the one place `pulumi` holds a result while it uses a
        second connection is a listing, and the pooler frees that server
        process once the result has drained into the client's socket,
        which the few keys a stack's listing returns do at once. A listing
        of thousands of keys — `stack history` over a long history — can
        hold its server process while it waits for another, and if every
        one is held that way its clients fail at `query_wait_timeout`;
        no CI path makes one. The session entry's clients each use one
        connection, so a second dump waits for the first.
    -   **One round trip per statement.** The transaction entry can lend
        a server process to another client between two round trips of
        one statement, and the second then executes whatever that
        client parsed. `pulumi` is therefore given its URL with
        `binary_parameters=yes`, which makes its driver send each
        statement in one round trip (§7.5, "Connecting").
    -   **The cap.** The transaction entry's pools, every role's, hold
        at most `POOL_CAP` server processes between them
        (`max_db_connections`), idle ones included, and an idle one of
        one role's pool is closed for a client of another's that is
        waiting. A client beyond the cap waits in the pooler rather than
        being refused, for up to the longest a dump or restore holds the
        session entry (`state.TRANSFER_TIMEOUT`). The session entry adds
        its one server process beside the cap. The pooler holds at most
        `MAX_CLIENTS` client connections at once, Postgres's default
        `max_connections`, and refuses the next.
    -   **A session's settings reach the server process.** The pooler
        tracks `default_transaction_read_only` from a client's startup to
        every server process that serves the client, which is what keeps
        a census session read-only through it, and refuses at the
        startup a setting it does not track; the census case of
        `tests/test_state_roles.py` fails on a release that stops
        tracking it.
    -   **The pooler streams.** `max_prepared_statements = 0`, since the
        clients use unnamed statements, so the pooler holds no whole
        message: its resident set is the same with a checkpoint write
        streaming through it as idle.
-   **The cap is derived, not chosen.** Every input is a measurement or
    a setting of the box, in `settings.py` beside the derivation, and a
    change to any of them moves the cap:

        POOL_CAP = floor((A − S − B − D·R − (E·R + b) − (P + N·c)) / (W·R + b))

    A is the box's available memory at idle, the lower of two readings
    (kluster-ops#784), and S the swing between the two, which is the
    margin. B is `shared_buffers`, counted whole. R is the largest row
    the state table is held to: every row is one a statement through the
    pooler can touch, since a listing sizes each key it finds, and one
    each dump
    reads. The nightly dump reaches Postgres around the pooler, so its
    reader is outside the cap: D·R is the Postgres container's peak while
    `pg_dump -Fc` reads a row, per byte of the row, times R. E·R + b is
    the session entry's one server process reading a row, for a dump or
    a restore through the pooler. P is the pooler's resident set and c
    what each of its N client connections adds. W·R + b is one write:
    the server process's peak per byte of the value, times R, plus every
    server process's baseline b. With the inputs as the settings hold
    them:

    | Term | `MiB`, R = 3.0 MB |
    | --- | --- |
    | Available at idle, the lower reading (A) | 367 |
    | Less the swing between readings (S) | 52 |
    | Less `shared_buffers` (B) | 128 |
    | Less the dump's reader: 3.4 × R (D·R) | 9.7 |
    | Less the session entry: 2.1 × R + 3 (E·R + b) | 9.0 |
    | Less the pooler: 17 + 100 clients × 0.044 (P + N·c) | 21.4 |
    | Left for statements | 146.9 |
    | One write: 6.1 × R + 3 (W·R + b) | 20.5 |
    | Statements at once, rounded down | 7 |

    Seven is the most statements CI was measured to run at once: eight
    `k8s-base` previews beside a deploy's `up` held at most seven server
    processes at once (`sv_active`), and no client waited for one
    (`cl_waiting` stayed at 0; kluster-ops#784).

    **R is a bound, not a reading** (`LARGEST_ROW_BYTES`). It is set as
    high as it goes while the cap it derives still covers the most
    statements CI was measured to run at once, and rounded clear of the
    value where the cap would fall. Its room over the largest value
    `state-backend census --ceiling` prints outlasts the month between
    two digest refreshes, so a new bound rides a replacement the box
    takes anyway. R is a value's own size, which is what every multiple
    above is per byte of: the ceiling reads it as `octet_length` of the
    value, one row at a time, in a session that cannot write, and never
    through `->>`, so nothing parses the JSON and its server process
    peaks at a few copies of the largest value, as a read of it does. It
    is not the stored size the census prints (`pg_column_size`), which
    TOAST's compression can bring to half of a plain checkpoint's value.
    The ceiling prints the largest value's size whether it passes or
    fails, and fails, naming each row and its size, when a value exceeds
    R: a row the cap was not derived for, so R is set again by the same
    rule and the cap derived from it. It reads the table after the prune
    a run asks for, since a row the prune takes is no row a statement
    can touch, and it runs whatever the prune answered. The settings
    refuse a cap below one, which the pooler would read as no cap at
    all.
-   **Every stack kept here stores its checkpoint compressed, and no
    `backups/` copy.** `mise.toml` sets `PULUMI_DIY_BACKEND_ZSTD` and
    `PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS` for every `pulumi`
    run it starts, and every CI job runs `pulumi` through it, as a
    workstation does. An operator stack kept here, `github` today, is
    given the same switches, read from the same `mise.toml` rather than
    from its caller: the `operator-stack` driver and a `credentials`
    command's run against an operator stack both start `pulumi` without
    their caller's `PULUMI_` variables, and add these back
    (`stack_environment.backend_variables`). So a stack's checkpoint is
    the key `<stack>.json.zst`, written by every save with the `.bak`
    beside it, and a writing operation adds one copy of it under
    `history/`, which no switch turns off, and none under `backups/`. A
    reader needs neither variable: the backend finds a stack's
    checkpoint under whichever suffix it has and reads the compression
    off its first bytes. A writer without `PULUMI_DIY_BACKEND_ZSTD`
    writes the checkpoint back as `<stack>.json`, which every reader
    reads as well. The stack whose state is committed is the one stored
    plain, as `<stack>.json` under `checkpoints/`, because git reads it
    (framework/pulumi.md §3.3).
-   **A change of format leaves copies nothing replaces.** A save that
    writes the checkpoint under a new suffix copies the old checkpoint to
    its own `.bak` and deletes it, and every later save backs up the new
    key instead (`saveCheckpoint` in `pkg/backend/diy/state.go`). The
    other copies the backend keeps carry a suffix as well: a writing
    operation's `history/` copy is `<stack>-<nanoseconds>.checkpoint.json`
    with the suffix its writer writes (`addToHistory`), and its `backups/`
    copy is `<stack>.<nanoseconds>.json` with the checkpoint's
    (`backupStack`). So a stack that has turned compression on keeps the
    old `.bak` and every `history/` and `backups/` copy written before,
    all full-size uncompressed values, and nothing the backend does
    replaces or removes them. Nothing reads them back either: `pulumi
    stack history` lists the stack's `history/` directory and reads only
    the update records among it, the keys ending in `.history.json` and a
    suffix (`getHistory`), so a deleted copy changes nothing it prints;
    and no command reads `backups/`. `state-backend census` counts the
    table by kind of key, with each value's stored size read through
    `pg_column_size`, which never reads an out-of-line value. With
    `--prune-superseded` it lists each copy, a `.bak` or one under
    `history/` or `backups/`, whose stack has a checkpoint and none under
    the suffix that copy carries, and with `--yes` beside it deletes them.
    The delete applies the same definition again, in the statement and to
    the table as of its snapshot, so it deletes no checkpoint, no update
    record, and no copy in a format its stack's checkpoint is stored in.
    This prune leaves a stack with no checkpoint its copies, which are
    all that is left of a removed stack; the retention rule below expires
    them two dump periods after each was written, and the dumps keep them
    for the 30 days of §5 beyond that. A row the prune deletes stays in
    every nightly dump taken while it existed, for as long as the
    retention of §5 keeps that dump, and `state-backend dump` just before
    the prune puts the rows in one taken then.
-   **The table keeps an update's record by count and a checkpoint copy
    by age.** A writing operation — `update`, `refresh`, `destroy`,
    `resource-import` — leaves two rows in its stack's `history/`
    directory: the update's record, `<stack>-<nanoseconds>.history.json`
    and a suffix, and the checkpoint copy beside it (above); a run
    without `PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS` leaves a third
    under `backups/`. A preview and a `pulumi stack import` leave none.
    The records are read: by `pulumi stack history`, by the reading of
    every stack's history that sources-of-truth.md §4 takes a page of
    1000 records at a time, and, the newest alone, by every command that
    recovers a stack's configuration from it (`GetLatestConfiguration`).
    No command reads a copy back — `pulumi stack export --version` is
    refused on this backend — so a copy's one use is by hand, fetched and
    given to `pulumi stack import`. Yet every listing of a history
    directory sizes each copy in it (above), so the copies cost every
    read of the records.
    -   **The rule.** A row is *expired* when it was written more than
        `settings.EXPIRY_AGE` ago, and it is a checkpoint copy under
        `history/` or `backups/`, in any format, its stack still existing
        or not; an update record that is not among the newest
        `settings.HISTORY_RECORDS` records of its directory; or a `.bak`
        whose stack has no checkpoint under any suffix, which is what
        `pulumi stack rm` without `--remove-backups` and `pulumi stack
        rename` leave behind. Nothing else expires: no checkpoint, no
        `.bak` beside one, no lock, no `meta.yaml`, and no row younger
        than `EXPIRY_AGE`. A copy is large and unread, so it is bounded
        by age, at the point where deleting it loses nothing; a record is
        small and read, so it is bounded by count, which is what a
        listing's cost follows.
    -   **The lengths.** `EXPIRY_AGE` is two dump periods, derived from
        `DUMP_PERIOD`: a row that old has stood through two scheduled
        dumps, so one missed run does not leave it outside every dump, and
        it is half a period past `DUMP_MAX_AGE`, so while the dump-age
        check passes, the newest dump holds every row a prune takes.
        `HISTORY_RECORDS` is the page the reading of sources-of-truth.md
        §4 asks for, so the rule deletes no record a reader asks for, and
        the newest record is always kept.
    -   **Age and order.** Age is the row's `updated_at`, which the
        backend sets on every write, against the server's `now()`: one
        clock, and the instant the row came to exist in the table, which
        is what a dump holding it depends on. A restore carries
        `updated_at` over; a `pulumi stack rename` rewrites its stack's
        history rows, which then age from the rename. Newest is by key
        within the directory, the order `getHistory` returns, the stamp
        in the name being fixed-width, so both the project layout and the
        project-less one are covered.
    -   **Enforcement.** `state-backend census --prune-expired` lists the
        expired rows, each with its stored size and the clause that
        expires it, and with `--yes` deletes them. The rule is written
        once, in SQL (`table.EXPIRED`): the listing selects from it in
        the census's read-only session, and the delete takes the listed
        keys and applies the rule again as of its own snapshot, so a row
        written again, or a record back among the newest, since the
        listing is kept, named, and makes the exit status 1. Neither
        statement reads a value. An empty listing is the reading that the
        rule holds.
    -   **Who runs it.** The cluster, once a day: the CronJob
        `state-upkeep`, which `k8s-base` declares in a namespace of its
        own (`components.state_upkeep`), runs `table`'s program as the
        role `upkeep`, which does what `state-backend census
        --prune-expired --yes --ceiling` does on a workstation through the
        same function — the census, the delete, and the ceiling over the
        table as the delete left it (below). The program and the values
        it reads, the database, the lengths above and the ceiling, reach
        the cluster in the apply of `k8s-base` that carries a change to them,
        so the job runs the commit a workstation runs. It is a row of the
        scheduled-job family (operations.md §4), whose rules report a run
        that failed or a job gone stale, into §7.6. A workstation runs the
        same command by hand.
    -   **What it leaves alone.** The prune takes no `pulumi` lock, and
        a lock would not cover the case, since the readers of a history
        directory take none: a `pulumi stack history` listing a directory
        while the prune deletes from it fails once and is run again, and
        a `pulumi stack rename` that meets a prune fails with its history
        in two directories, so no stack is renamed while one runs. The
        daily run starts at a fixed time, declared in
        `components.state_upkeep`, and is cut off at its row's deadline
        (`conventions.schedule.STATE_UPKEEP`), which is the window a
        rename keeps clear of.
        `pulumi up`, `preview` and `refresh` list no directory the prune
        deletes from. The prune does not shrink the data directory on the
        box, where Postgres reuses the space; the dumps and every listing
        shrink at once.

## 3. PKI: a tiny offline CA

(Decisions from ci.md §1, 2026-08-24; this is the owning section now.)

**This CA is an anchor the installation holds for clients of its own,
and the constraints below are what admit it**
([credentials.md](../credentials.md) §5). A client dials the box at an
IP literal with no DNS dependency, a client certificate's CN is a
Postgres role, which no public CA issues, and the box's configuration
changes only by a replacement, which gives an ACME renewal no path onto
it. Nor can one of the cluster's anchors stand in for it: the backend
holds `physical`'s state, which holds the cluster's roots, so the
backend's recovery comes first.

-   **One single-purpose private CA** (~10-year validity), generated
    on the workstation; the CA key never reaches the micro, CI, or
    Pulumi state — the only processes that hold it are the commands
    that issue a certificate. It is **random at creation and escrowed**
    as `state-backend/ca` (credentials.md §2.2): a ciphertext in the
    repository that only the offline recovery key opens, which is the
    copy a rebuild reads. `credentials derived state-backend-ca
    generate` draws it once, at a site's bring-up (credentials.md
    §4.1), and every issuance after that recovers it and mints nothing
    over it, because generating over a live CA would invalidate every
    certificate under it. **Every certificate under it is a leaf issued
    on demand**: `credentials derived state-backend-server issue` and
    every `render` issue a server leaf, and every `bundle` and every
    `credentials derived sync` that reaches the `ci` bundle issues a
    client leaf. None of them is recorded anywhere, and each is valid until it
    expires, so the set of valid leaves grows with use and is not
    something anyone can list. What a leaf is good for is bounded by
    the box instead: a client leaf authenticates as the one role its
    CN names, and the box admits only the two client roles and
    `upkeep` (§2). `credentials derived state-backend-upkeep seal`
    issues an `upkeep` leaf too. Two kinds of leaf:
-   **Server cert, 2–3 years, SAN = the micro's reserved public IP.**
    Issued into the `state-backend` stack's configuration, the key
    as a secret and the certificate and the CA's certificate in the
    clear, so the same key survives every replacement until it is
    reissued (rfc-006 §5). Clients connect by literal IP with `sslmode=verify-full` (libpq
    matches IP SANs), keeping the state-backend hot path free of any
    DNS dependency — the backend stays reachable when Cloudflare or
    the `dns` stack is itself the thing being repaired.
-   **Client certs, for the client roles `ci` and `operator` and for
    `upkeep`**. The `upkeep` key is sealed to the cluster, into
    `k8s-base`'s configuration, by `credentials derived
    state-backend-upkeep seal`, which issues a fresh leaf each run, for
    the cluster's daily upkeep of the state table; no workstation or CI
    slot holds it. The `ci`
    key is a CI Environment secret; the `operator` key is a
    **workstation slot** (credentials.md §1 rule 6) —
    `.credentials/state-backend/` in the
    checkout, written by `state-backend bundle operator`, alongside the
    connection string for the backend it authenticates against. The
    `state-backend` stack's hooks connect with it, and the driver reads
    the backend through it after every run (§1). libpq refuses a client key anything but its
    owner can read, so the key is `0600` and the directory `0700`.
-   **The connection string names no file; the environment does.**
    `postgres://<role>@<ip>:5432/pulumi_state?sslmode=verify-full` is
    true on every machine, and the three files travel beside it as the
    standard libpq variables `PGSSLROOTCERT`, `PGSSLCERT` and
    `PGSSLKEY` — the one channel both libpq and the driver behind
    Pulumi's Postgres backend read, and the reason no placeholder is
    ever expanded inside the string itself. Paths in the string would
    make the recorded copy true of one directory on one machine, so
    moving a checkout would invalidate it silently. `mise.toml` sets
    all four variables from the same slot, the URL with one parameter of
    `pulumi`'s driver added (§7.5), and a CI job materializes
    the `ci` bundle into `.credentials/state-backend/` of its checkout
    so that it resolves them the same way rather than through a
    workflow environment of its own. A slot written before the split
    still works as it is: a parameter inside a connection string
    overrides the variable of the same meaning, so such a URL names the
    bundle it was written beside, and `state-backend bundle operator`
    rewrites it into the portable form.
-   **Leaf keys are random at issuance and escrowed nowhere.** They
    are re-issuable from the CA at any time, so a stored copy would be an exposure that buys nothing back. The server key is the one
    leaf key held anywhere, in the stack's configuration, so the box's
    replacements keep it (§1). Writing a
    client bundle mints a certificate rather than reproducing one, and
    the box authenticates the CA rather than a particular leaf, so a
    workstation re-running `state-backend bundle operator` needs no
    notice given to anything. Issuing twice yields two different keys,
    which is why a caller that needs a certificate and its key takes
    both halves from one issuance.
-   **Every certificate is valid from `pki.NOT_BEFORE_MARGIN` before
    its issuance.** The box and a CI runner verify what a workstation
    issued, against clocks that may trail the workstation's. Even on the
    workstation, the TLS library reads a coarser clock than the issuance
    does. The expiry, and the renewal and alert margins measured against
    it, still count from the issuance, and no leaf is revoked (below), so
    the earlier start costs nothing.
-   **No CRL/OCSP.** The box's configuration changes only by a
    replacement (§1), so a revocation list could reach it only the way
    a new CA does — and a new CA revokes every leaf under the old one
    at once, with no list of leaves to keep. The compromise response is
    therefore a new CA, and one replacement of the box under it, on the
    old client bundle and the new one, after which every other client's
    bundle is issued again: §7.5, "Under a new CA". Until then a leaked client
    leaf is its role (§2): the state, not the box.
-   **An approaching expiry is named by every run of the stack;
    rotating is still an operator's decision.** Once the configured
    certificate's expiry is inside the renewal margin, every
    `operator-stack state-backend plan` and `up` names it with the
    reissue (§1) — so nobody has to be watching a date. What no run
    does is act: the reissue is a command, and carrying it to the box
    is the replacement `--force` asks for, so the certificate changes
    when an operator says so and not before. The backstop is the certificate check of §6:
    the cluster's hourly `state-backend-certificate` CronJob reads the
    server certificate off an `openssl s_client` handshake (no
    credentials needed) and fails once less than
    `settings.EXPIRY_ALERT_MARGIN` remains, into the unified alert
    channel (architecture.md §4.3). The renewal margin opens earlier than the alert margin, so the check
    fires only for an appliance whose stack nobody has run — or whose
    reports nobody acted on — in the interval between the two.
    Response: playbook §7.1.

## 4. Network exposure

**The appliance owns its own network.** A VCN, public subnet, route
table, internet gateway, security list and reserved public IP, all
declared by the `state-backend` stack and repaired in place by its runs
(§1), and none of them the cluster's: the cluster VCN is a
`physical`-stack resource, whose state is in the backend this box
serves, so putting the box inside it would invert the dependency this
whole design exists to avoid. The isolation is a bonus, not the point. The **reserved**
public IP is load-bearing rather than tidy — the server certificate's SAN
is that literal address, so an ephemeral IP would invalidate the
certificate on every replacement. The address is recorded as
`settings.ADDRESS`, beside the other pins: a site fact that follows
from the first reservation, the way the compartment is recorded in
`conventions`, and the one home a reader that holds no bundle — the
certificate check of §6, and `state-backend ssh` — takes it from. It is public
already, on 5432 and 22 and in the certificate. The stack holds the
reservation to it: the component refuses a reservation that carries any
other address, naming both, before anything depends on it
(`StateBackend._held_address`), so a moved box is a decision the
repository records rather than drift a run follows. On a site whose
address is reserved for the first time the run ends at that refusal
naming the address OCI chose; recording it and running again is the
second half of the first launch.

Public 5432 with TLS + **mandatory client certificates** — the
client cert is the wall, and **the only wall** (decided 2026-08-24):
the subnet's one security list permits 5432 (and SSH, key-auth only)
from anywhere, beside ICMP "destination unreachable" messages:
"fragmentation needed" from anywhere, which path MTU discovery needs,
and every code from inside the VCN. The box's one interface is in no
network security group, so that list is all that admits anything to
the box (§1 says how a run holds it). The
earlier GitHub-Actions-ranges allowlist died on arithmetic —
`api.github.com/meta` lists thousands of CIDRs against an NSG rule
quota in the hundreds, so the "coarse pre-filter" cannot be
expressed, aggregating it until it fits is theater, and a
home-/32-only rule would simply break CI. What an arbitrary IP
reaches is the pooler's TLS handshake and its startup, refusing every
connection without a certificate the CA signed for a client role;
Postgres has no network at all (§2). Brute force buys nothing against
cert auth, a certificate gets no further than the role it names (§2),
and the pre-authentication surface is the pooler's, bounded by its
pinned image, which moves to the tag's newest build by a pull request
opened on the first of the month and to a new release by one on any day
(§2), plus the replace-not-mutate posture — the same appliance logic as
everything
else on this box. What a client role reaches past it is Postgres, with
that role's grants. (A scheduled workflow auto-editing
security rules was already rejected on standing-rent grounds; now
there is nothing for it to edit.)

**The security group is retired.** The appliance's script admitted
traffic through a network security group and the VCN's default list;
the stack declares a list of its own instead, because a rule added to a
group by hand is a resource of its own that no state holds, while one
added to a list is part of the list's refreshed state (rfc-006 §4.1).

## 5. Backup

-   A plain systemd timer, `state-dump.timer` driving
    `state-dump.service`, runs `pg_dump -Fc`, **reads the archive and
    fails the run when it holds no stack checkpoint**, **age-encrypts**
    the dump — it holds every stack's ciphertext *and* salt — and
    uploads to B2 under the state-backend prefix with a
    **prefix-scoped key holding `writeFiles` alone** — the system's
    one genuinely write-only key: unlike restic, the uploader keeps
    no index to read (storage.md §4). The key is a resource of the
    `state-backend` stack, minted with the stack's own B2 management
    key, its secret kept in the stack's state and in the box's Ignition
    alone, B2 returning it once; its name carries a generation from the
    stack's configuration, so a bump of that generation rotates it,
    which replaces the box that must carry the successor, and the old
    key is deleted at the end of that run. Pruning is not the box's job:
    RPO ≤ 24 h is fine — state is re-derivable from reality
    (`pulumi refresh`/import) at worst.
-   **The upload is `rclone`'s, over B2's S3-compatible API**, run by
    `podman` in the image `settings.RCLONE_IMAGE` pins.
    `rclone-pull.service` pulls it at boot and the dump's unit
    requires it, so the nightly reads nothing from a registry; a pull
    that failed is tried again by the next dump, which fails if the
    pull fails again. The copy sends no HEAD of the object before it or
    after it, whatever the dump's size (`--no-check-dest`,
    `--s3-no-head`, `--multi-thread-streams 1`), because B2 refuses a
    HEAD to a key that cannot read. The last of the three is for a dump
    of `256 MiB` or more, which `rclone` would otherwise send in several
    streams and then look for with a HEAD that `--s3-no-head` does not
    hold back: the object is in the bucket by then, and the run fails.
    A dump below `200 MiB` goes up as one `PutObject`, and a larger one
    as a multipart upload in parts of `5 MiB`, at most four of them in
    memory at a time. The unit's environment file holds the remote's
    variables (`kluster.lib.bucket`) beside the key's two halves, and
    `podman` hands that file to the container, so the key is no
    argument of either. `rclone` tries a request that fails on the
    network or on a 429, 500 or 503 again itself, under the bound the
    remote carries, and a refused key is final at once: the run fails
    with `rclone`'s own line, which names the code B2 answered.
-   **Every object under the dump prefix holds at least one stack
    checkpoint, and the uploader refuses anything else.** A stack
    checkpoint is a key in the state table under
    `<database>/.pulumi/stacks/` that ends in `.json`, or in `.json.gz`
    or `.json.zst` when the backend compresses.
    That is the reading `pulumi stack ls` makes, and `stack ls` is what
    a restore ends on (§7), so the box uploads only an archive whose
    restore would pass the restore's own verification. Every archive
    with no checkpoint is refused; today's instances are a box nothing
    has opened, which has no state table; a box something has opened —
    `pulumi stack ls` is enough — which has the table and the backend's
    meta row; a site before its first `pulumi stack init`; and a
    backend whose stacks were all removed, which keeps only `.bak`
    rows. A refused run fails and uploads nothing, so the newest object
    stays the last dump that held state, and the failure leaves the
    login notice below. The first bring-up is no special case: until
    the first `pulumi stack init` the nightly refuses, and the dump-age
    check (§6) reports an empty prefix, which is true — no state exists to
    back up. The script counts the checkpoints in the archive's state
    rows, read back with `pg_restore --data-only`, after listing the
    archive with `pg_restore --list`, which is the check that
    `pg_restore` can read it at all; it holds a copy of the operator's
    grammar (`state.checkpoints`), and the suite holds the two to one
    table of inputs and to what the pinned `pulumi` writes. Reading the
    archive rather than the database, because the object is what this
    rule is about, is why the dump reaches a file before it reaches
    `age` rather than being piped into it: a stream cannot be read
    twice. The listing is **not** a truncation check: a custom-format
    archive carries its table of contents at the head, so a file cut
    down to a few kilobytes still lists what the whole one would have.
    The rows read is one, for this database: its one data block is the
    state table's, so a cut anywhere past the table of contents fails
    `pg_restore --data-only`, and the run with it.
    The plaintext lives in `/var/tmp`
    beside its own ciphertext for the two steps that read it — not in
    `/tmp`, which on this box is backed by memory rather than by the
    50 GB disk — and is unlinked as soon as the ciphertext exists. The
    script is `src/kluster/lib/state_backend/machine/state-dump.sh`: shell,
    because the box has no interpreter to run anything else (§1).
-   **The same dump on demand: `state-backend dump`.** It differs from
    the timer's in its channel, its destination and its spool — the
    operator's client certificate rather than the box's local socket, a
    named local file rather than a B2 object, a temporary directory on
    the workstation rather than `/var/tmp` on the appliance — and it
    refuses to overwrite a file already there, which the box has no
    equivalent of. What it does not
    differ in is the archive: the same `pg_dump -Fc`, the same age
    recipients, and the same check — an archive holding no stack
    checkpoint is refused, and no file is written. That is what makes a hand-taken
    dump interchangeable with a nightly one: as recoverable, and a
    restore cannot tell which produced its input. A replacement takes a
    dump of the same form through the stack's delete hook (§1).
-   **Retention, explicit: STANDARD class — daily, kept 30 days —
    enforced by a B2 lifecycle rule on the prefix** (storage.md §4),
    not by the uploader. The same rule cancels an upload in parts that is
    still unfinished a day after it started: its parts are in no listing
    of objects, and are stored and paid for until something cancels it.
    The `state-backend` stack declares the bucket with the rule,
    protected, and the rule converges in place in both directions: a rule
    changed by hand is a difference the next `plan` names and the next
    `up` puts back, with the box left serving. That keeps the box's key
    free of delete/prune capability (the H4 discipline), and it is what
    gives retired encryption keys a definite end of life (below). The
    state table's own retention rule (§2) expires a row only once two dump
    periods have passed since it was written, so a row a prune takes is in
    the dumps for those 30 days.
-   **Stale means one and a half periods.** The rule is
    `conventions.backup.max_age`, one function for every scheduled
    backup: a run that is merely late is inside the age, a run that was
    missed is half a period overdue by the time it runs out. The
    timer's period is `settings.DUMP_PERIOD` beside its calendar
    expression, and `settings.DUMP_MAX_AGE` is the rule's answer for
    it, which is the threshold the dump-age check of §6 reads. The
    daily retention classes carry the same answer in the alert rules'
    syntax: `RetentionClass.max_age` is computed from the rule and is no
    field a class could set, and the alert evaluation holds the rendered
    alert to it.
-   The box reports one thing about itself, and to one audience: a
    run of `state-dump.service` that fails leaves a notice under
    `/etc/motd.d/`, which Fedora CoreOS prints at an interactive ssh
    login — a plain `state-backend ssh`; one given a command prints
    none — so it reaches whoever next opens a shell there for any
    reason, and it pages nobody. The next run that succeeds removes
    it. What nothing on the box observes is the bucket: its key writes
    and cannot list (above), so whether a recent object is *there* is
    a question only the outside can ask, and a run that never began —
    a timer that stopped firing, a box that is down — has no failure
    to report.
    Freshness is therefore asserted **from outside**, by the dump-age
    check of §6 (object-age on the prefix, which the cluster reads every
    hour), and the box's design is what makes that
    check load-bearing: a nightly that stopped in August looks exactly
    like one that ran, until a restore reaches for it. Reading the
    newest object's stamp is the assertion, and the check is what
    performs it; §7.3.1 has an operator perform it by hand.
-   **The age identity rotates by generations; no key is assumed
    immortal.** A generation is a label with a **stored ciphertext**:
    the identity for `backup/age/<generation>` is random at creation
    and its age ciphertext is committed under `escrow/`
    (credentials.md §2.2), where the offline recovery key alone opens
    it. `credentials derived backup-age-<N> generate` draws generation N
    once and writes its public half into the committed recipients file,
    `src/kluster/lib/state_backend/machine/backup-recipients.txt`, which
    the stack renders the box's recipients from; `credentials derived
    check` holds that file to the escrow. Rotating means generating the
    next one and the replacement that carries it, and a retired
    generation's ciphertext stays in the repository until the last dump
    under it expires. Rotation is a designed path, not an
    emergency improvisation:
    -   **Every dump is encrypted to the two newest generations, and
        to the ops-repo-held drill key as a third recipient** — age is
        natively multi-recipient, and the public keys sit in the Butane
        file. The recipients the stack renders are the generations the
        committed recipients file names followed by the drill recipient
        in `src/kluster/lib/state_backend/machine/drill-recipient.txt`
        (`committed.age_recipients`). A line of the
        recipients file for a generation outside the pair stops the
        plan, because the box would encrypt no dump to it: the file and
        the generation pin were moved apart, and the refusal says how to
        bring them together. The drill file is written by
        `credentials derived drill-age-identity generate`, which pushes
        the private half into the ops repository's `drill` Environment
        first. Until that generator has run, the file is absent, and the
        stack refuses to plan; a scratch box and an operator's
        `state-backend dump` go on without it, encrypting to the
        escrowed generations alone (`config.age_recipients`). Every
        object still opens with an escrowed identity, and a drill with
        no Environment to read needs the kit (§7.3.1). The
        generational pair makes per-object key attribution
        unnecessary (deploys are intentionally manual, so git dates
        prove nothing about which key an object carries): any object
        in retention decrypts with the current *or* previous key, save
        after a compromise, which moves the pair past both (below),
        and 30 days after a rotation the current key alone covers
        the entire retention window. Before the first rotation there
        is no previous key and the window is generation 1 alone —
        naming a generation 0 would escrow a key for a generation
        that never existed. The **drill key**
        (operations.md §4, credentials.md §3) is what lets the rebuild
        drill run unattended; it adds no new *class* of exposure —
        the kluster CI's client cert already reads the live
        database, and the ops repo hands the key only to a job whose
        workflow names its `drill` Environment, where nothing this
        repository's runs hold can write a workflow (operations.md
        §4) — while the
        offline generations keep the survive-loss-of-GitHub role. It needs **no
        generational pair of its own**: its contract is decrypting
        the *latest* object only (retention coverage is the offline
        keys' job), though what it opens is every object written
        since it became a recipient and still in retention. So its
        rotation is `credentials derived drill-age-identity generate
        --rotate`, which overwrites the one Environment secret — with
        one slot, that *is* deleting the old key — and the recipient
        on file, then commit → `operator-stack state-backend up
        --force --issue N`, which dumps the box, replaces it and restores into the
        new one → a fresh dump the drill opens: no N−1 bookkeeping,
        and between the overwrite and that dump the drill cannot open
        the newest object, a gap bounded by one nightly.
    -   **Rotate at least yearly** (and on custody change; a compromise
        moves the pin further, below): bump the appliance's generation pin, which moves the
        pair the box encrypts to from `[N, N−1]` to `[N+1, N]` and
        brings the row `backup-age-<N+1>` into the register, then
        `credentials derived backup-age-<N+1> generate`, which writes
        that pair into the recipients file and without which the stack
        refuses to plan, then the replacement that carries the pair —
        playbook §7.4. The pin and the escrow's
        expectations come from the same constant, so `credentials
        derived check` fails until the new generation exists, and until
        the recipients file names it. In a rotation left half done, it
        names what finishes it: the pin's bump where a generation newer
        than the pin is on file or escrowed, and otherwise the row of
        each generation of the pair that is missing, with the bump beside
        it for the case that a compromise took that one out. The path stays
        warm because the apply is the same replacement as everything
        else.
    -   **Old keys get a definite end of life**: generation N−1
        becomes destroyable once every object it can uniquely decrypt
        has aged out — everything newer also carries key N. For the
        dumps that is **30 days after the rotation to N+1**. The
        generations also guard the cluster's etcd snapshots, which
        `k8s-base` encrypts to every line of the same recipients file
        ([cluster/storage.md](../cluster/storage.md) §5) and which stay
        recoverable for 44 days, 14 current and 30 hidden; so N−1's
        destroy date is the later one, **44 days after the `k8s-base`
        apply that carries the recipients file of N+1**. Destroying a generation is
        deleting its ciphertext under `escrow/`, which is the only copy,
        and doing so is what actually ends that generation's exposure.
        **No field holds that date**: a ciphertext carries no expiry and
        the register has nowhere to write one, so the yearly offline day
        is what honors it (operations.md §4). At most two *generational*
        private keys are ever live — the ops-repo-held drill key sits
        outside the generations. (The register is the
        [credential register](../credentials.md), which inventories
        every credential in the system; this label is one of its
        escrowed rows.)
    -   **Compromise variant**: move the pin two past the compromised key,
        which drops it from the recipients entirely (don't keep
        dual-encrypting to it, and don't delete its line by hand, since
        the pin still names it), take a fresh dump and a fresh etcd
        snapshot, which are what the kit opens from then on (§7.4), and
        delete the old objects early (their hidden versions persist ≤30 days by the anti-ransomware
        floor — accepted: the dump's payload is still
        passphrase-encrypted underneath, so a leaked age key alone
        reads nothing of a dump; of an etcd snapshot it reads every
        object but the Secrets, which etcd holds as secretbox
        ciphertext).
-   **The age identity is deliberately independent of the CA.**
    Deriving one from the other was considered (age can encrypt to
    ssh-ed25519 recipients, so one shared ed25519 key was possible)
    and rejected: coupling makes either key's compromise or rotation
    drag the other along, and the two rotate on different triggers
    and cadences (CA: expiry/compromise over ~years; age: yearly
    generations). The saving would be one row in the register. Both are
    escrowed labels of their own (credentials.md §2.2), which is what
    lets them rotate on their own clocks.

## 6. Monitoring

Every probe lives **outside** the box — the one signal it raises itself
is §5's failed-run notice, and that reaches nobody who does not open a
shell on it:

-   Every CI job and local `pulumi` operation is an implicit
    5432 + TLS + auth probe — backend-down is discovered by the first
    thing that needs it, which is the only thing that cares.
-   **The cluster checks the box every hour, once per check.** Each
    check is a CronJob of its own in `monitoring`, a free pod the
    scheduler places on any node: `state-backend-certificate`,
    `state-backend-dumps` and `state-backend-checkpoint`. The certificate
    check and the checkpoint reading are programs
    (`components.monitoring.state_backend_check` and
    `state_backend_checkpoint`) in the `oci-sdk` image, and the dumps
    check a script (`components/monitoring/state-backend-dumps.sh`) in
    `rclone`'s image, the client every program here reads a bucket with
    (`kluster.lib.bucket`); one `ConfigMap`, whose name is generated,
    carries each. They are the cluster's under ci.md §3's rule, since
    none gives an unmerged ref's runs anything they do not already hold.
    Each is a row of the scheduled-job family
    (`conventions.schedule.STATE_BACKEND_CERTIFICATE`,
    `STATE_BACKEND_DUMPS` and `STATE_BACKEND_CHECKPOINT`, operations.md
    §4), so its two alerts, both `routine`, are the family's:
    `StateBackendCertificateFailed`, `StateBackendDumpsFailed` and
    `StateBackendCheckpointFailed`, a run scheduled after the last
    success that has not succeeded within the deadline a run is cut off
    at, and `StateBackendCertificateStale`, `StateBackendDumpsStale` and
    `StateBackendCheckpointStale`, no success within the family's age
    over the hourly period. Each names this section, and this section routes
    the finding: the run's log, `mise x -- kubectl -n monitoring logs
    job/<the Job>`, prints every verdict the run reached as a line of
    its own, `<check>: FAILED — <what was measured>; playbook:
    <document> §<section>`, or `<check>: ok — <what was measured>` for
    a pass, and the playbooks are the ones below. A job per check
    rather than one, so that a finding of one check never hides a later
    finding of another behind an alert already firing; within one check
    an open alert does hide a later finding, and the other checks cover
    the case that matters most, a box that stops answering, which stops
    landing dumps. A run retries twice before its Job fails: every
    check crosses the internet, a dropped connection is no finding, and
    a finding repeats on every retry. Every threshold, the address and
    the prefix are rendered from `settings`, into the certificate
    check's settings file, the dumps check's environment and the
    checkpoint reading's settings file, so a change to one reaches the
    cluster with the apply of `k8s-base`.
    -   **Certificate.** `openssl s_client -connect <ADDRESS>:5432
        -starttls postgres -showcerts` — the same handshake the
        stack's readiness wait makes, credential-free because the
        box sends its certificate before anything authenticates — and
        the **server leaf** is read off the transcript, the first
        certificate of the chain, with the image's `openssl x509`. It
        fails when the leaf is not valid now, when less than
        `settings.EXPIRY_ALERT_MARGIN` remains, or when its SAN does
        not carry `settings.ADDRESS`, each a finding of its own, into
        playbook §7.1; a box that does not complete the handshake with
        a certificate — no answer within the handshake's bound, a
        refusal, or no certificate served — is unreachable, into §7.3
        (there is no NSG allowlist to refresh — §4). The leaf and only
        it: the CA is not what a handshake proves, and each client
        certificate is held by its consumer, whose first use after the
        certificate expires is its report — the first `pulumi` command
        for `ci` and `operator`, the next run of the state table's
        daily upkeep for `upkeep` — out of a network probe's reach by
        design. This pod holds no credential.
    -   **Dumps.** List everything under `pulumi-state/` in
        `settings.B2_BUCKET` over B2's S3-compatible API, with
        `rclone lsf --recursive --files-only` as the freshness key
        (credentials.md §3, `B2 freshness key (state dumps)`, the
        Secret `monitoring/b2-freshness-dumps`, whose two halves reach
        this container's environment alone, by `secretKeyRef`), and
        take the newest object's stamp: older than
        `settings.DUMP_MAX_AGE` (§5) is
        stale, into §7.3, whose restore path doubles as the diagnosis
        start. A box replaced and never restored reads as stale once
        that age has passed, because its nightly refuses an archive
        holding no stack (§5); each refused night brings the last
        object holding state a day closer to the 30-day lifecycle
        rule, so the stale verdict is the alarm and the 30 days are
        the deadline. **No dump under the prefix is its own failure**
        — no dump holding state has landed within the retention
        window: the box refuses to upload one holding no stack (§5),
        as for a box replaced and not restored or a site before its
        first `pulumi stack init`, or its timer never fired — and so is
        each object under the prefix that is not named like a dump,
        by its name, since nothing but the appliance's uploader can
        write there; all three go to §7.3. Names and their stamps are
        the whole of what the key can see: never a byte of a dump. A
        key B2 refuses, a listing it answers with 401 or 403, whose
        line names the S3 code (`AccessDenied`, `InvalidAccessKeyId`,
        `SignatureDoesNotMatch` and the like), is a failure of
        its own, into the mint (credentials.md §4), named by its Secret
        and never by its id. So is any other failure of the listing, B2
        not answering, which points back here rather
        than at a playbook: the outage is B2's and not the box's,
        nothing is known about the dumps that run, and the next run is
        the retry.
    -   **Checkpoint.** The box the address serves, read from OCI,
        against the box the checkpoint on the forge's `main` records:
        the question the stack's guard asks before a launch (§1, "A
        create beside a held address"), read from the two places the
        cluster can read without the operator passphrase.
        The checkpoint is fetched each run from
        `raw.githubusercontent.com`, at the path the stack commits it
        under, and never rendered at deploy time: `checkpoints/` is off
        the `changes` filter (ci.md §3), so a landing merges with no
        `k8s-base` deploy behind it. Recorded is the reserved public IP
        that carries `settings.ADDRESS`, its OCID and the private IP it
        records the address assigned to (`privateIpId`), and the
        instance. Live is OCI's answer under the address reader's key
        (credentials.md §3, `OCI API key (address reader)`, the Secret
        `monitoring/oci-address-reader`, mounted in this pod alone):
        `GetPublicIpByIpAddress` names the address's OCID and the
        private IP it is assigned to; where that is not the recorded
        one, `GetPrivateIp` names its VNIC and its creation, the box's
        launch, and `ListVnicAttachments` the instance. The verdicts:

        | Live against recorded | Verdict |
        | --- | --- |
        | The address assigned to the private IP `main` records | ok, naming the instance and the private IP |
        | Assigned to another private IP, launched no more than `settings.CHECKPOINT_GRACE` ago | ok, naming both boxes and when the grace ends, by which the landing of the run that launched it is due |
        | Assigned to another private IP, launched longer ago | FAILED, naming both boxes, into §7.7 |
        | Assigned to nothing | FAILED: the box is lost or being replaced, into §7.3 |
        | The address under another OCID than `main` records, or `main` recording no public IP that carries it | FAILED, into §7.7 |
        | The forge or OCI not answering, or the forge serving no checkpoint | FAILED, pointing back here: nothing is known that run, and the next run is the retry |
        | OCI refusing the key, 401 or 403, or the key's files not loading | FAILED, into the mint, `credentials derived oci-address-reader mint` (credentials.md §4), named by its Secret and never by its user or fingerprint |

        The grace is measured from the launch, so the reading needs no
        look at the forge's open branches: it covers a replacement in
        progress and a landing awaiting review alike, and a landing
        still unmerged a day after the launch is an alert the reading is
        right to raise. OCI answers a key its policy does not let read
        the address with 404 `NotAuthorizedOrNotFound`, as it answers an
        address that is gone, so that answer points back here rather
        than at the mint: the line names the operation and the code.
    -   The renewal margin of §1 narrows the certificate's gap — any
        run of the stack names the coming expiry without being asked,
        though the reissue itself is a command and its delivery waits
        for `--force` — and the certificate check is the backstop
        behind it; for the dumps, their check is the only watcher.
-   **The state table's daily upkeep** (§2) watches the table from the
    cluster: each run reads the largest value against the ceiling after
    its prune, and fails naming a row over it or a row its delete passed
    over. It is the CronJob `state-upkeep` in its namespace of the same
    name, a row of the scheduled-job family
    (`conventions.schedule.STATE_UPKEEP`, operations.md §4), so its two
    alerts, both `routine`, are the family's:
    `StateUpkeepFailed`, a run scheduled after the last success that has
    not succeeded within the deadline a run is cut off at, and
    `StateUpkeepStale`, no success within the family's age over its
    daily period. Each names §7.6. A run that cannot reach the box fails
    too, so the job is also a daily connection, TLS and authentication
    probe from whichever node runs it, and its `upkeep` leaf reports its
    expiry at the first run after it (above).
-   **Deliberately unmonitored, with rationale**: Zincati/update
    failures and disk fill. The DB is ~4 orders of magnitude under
    the disk, and OS staleness is bounded by Zincati. Where the
    quarterly rebuild drill runs (§7.3), it bounds the staleness too,
    since its scratch box boots the pinned image and is updated by
    Zincati like the appliance. If either ever bites first, that is the
    signal to add the probe — not before.

So between scheduled runs of the checks, what observes this box is the
first bullet alone: something needed the backend, and either reached
it or did not. The checks are what report on an appliance nobody is
using.

The checks' alerts each have an entry here, and the readings below run
from the root of the checkout. The runs of every check are listed from
the oldest by `mise x -- kubectl -n monitoring get jobs
--sort-by=.metadata.creationTimestamp`, each Job named after its
CronJob, and `mise x -- kubectl -n monitoring logs job/<run>` prints a
run's verdicts.

**`StateBackendCertificateStale` and `StateBackendCertificateFailed`**:
the CronJob `state-backend-certificate`, the certificate check above.

1.  **Read the last run.** Each `certificate: FAILED` line names what
    it measured and its playbook: §7.1 for a leaf that is not valid
    now, within `settings.EXPIRY_ALERT_MARGIN` of its expiry, or
    without the address in its SAN, and §7.3 for a box that did not
    complete the handshake.
2.  **A run with no verdict line** is a pod that never started: it
    waits on the checks' `ConfigMap`, whose name is generated
    (operations.md §4) and which carries the program and its settings,
    or on its image.
    `mise x -- kubectl -n monitoring describe pod -l job-name=<run>`
    names which, and the `up` of `k8s-base` declares both.
3.  **Stale, with no failed run**: no run was scheduled after the last
    success, a CronJob suspended or no longer scheduled (operations.md
    §4). Read its `suspend` and its last schedule time with
    `mise x -- kubectl -n monitoring get cronjob state-backend-certificate -o yaml`.

**`StateBackendDumpsStale` and `StateBackendDumpsFailed`**: the CronJob
`state-backend-dumps`, the dumps check above.

1.  **Read the last run.** Each `dumps: FAILED` line names what it
    measured and its playbook: the newest dump older than
    `settings.DUMP_MAX_AGE`, no dump under the prefix, or an object
    there not named like a dump, each into §7.3; a freshness key B2
    refuses, a listing it answers with 401 or 403, into the mint, `credentials derived b2-freshness-dumps
    mint` (credentials.md §4). B2 not answering points back here: the
    outage is B2's, and the next run is the retry. The lines `rclone`
    prints above the verdict name the S3 error code or the network
    error.
2.  **A run with no verdict line** is a pod that never started: it
    waits on the checks' `ConfigMap`, as for the certificate, or on the
    Secret `b2-freshness-dumps`, which a SealedSecret the controller cannot
    open never creates and the mint above seals again.
    `mise x -- kubectl -n monitoring describe pod -l job-name=<run>`
    names which.
3.  **Stale, with no failed run**: as for the certificate, with
    `state-backend-dumps` for the CronJob.

**`StateBackendCheckpointStale` and `StateBackendCheckpointFailed`**: the
CronJob `state-backend-checkpoint`, the checkpoint reading above.

1.  **Read the last run.** Its `checkpoint: FAILED` line names what it
    read and its playbook: a box the address has served for longer
    than `settings.CHECKPOINT_GRACE` while `main` records another, or
    an address `main` records under another OCID or not at all, into
    §7.7; an address assigned to nothing into §7.3; a key OCI refuses,
    401 or 403, or whose files the SDK cannot load, into the mint,
    `credentials derived oci-address-reader mint` (credentials.md §4).
    The forge or OCI not answering points back here: the line names the
    URL, or the OCI operation and its status and code, and the next run
    is the retry. A 404
    `NotAuthorizedOrNotFound` on `GetPublicIpByIpAddress` is either an
    address released from the reservation, which `operator-stack
    state-backend plan` names, or a policy that does not reach the
    state backend's compartment, which the mint converges again.
2.  **A run with no verdict line** is a pod that never started: it
    waits on the checks' `ConfigMap`, as for the certificate, or on the
    Secret `oci-address-reader`, which a SealedSecret the controller cannot
    open never creates and the mint above seals again.
    `mise x -- kubectl -n monitoring describe pod -l job-name=<run>`
    names which.
3.  **Stale, with no failed run**: as for the certificate, with
    `state-backend-checkpoint` for the CronJob.

## 7. Playbooks

Per the alert discipline (architecture.md §4.3), each alert above maps
to a playbook. **This section is the design-level census** — title,
trigger, and outline only, enough to show what must exist; the
executable form of each is the `state-backend` commands of §1, and
§7.5 is how those commands are operated.

**Every `operator-stack`, `state-backend` and `credentials` command below
runs from the root of the primary checkout, as `mise x uv -- uv run
<command>`**: none of the three is on the `PATH`. The drill of §7.3 alone
runs them in a checkout of its own.

**The two moves the playbooks below are built from are commands, not
prose.** `state-backend dump` writes a `pg_dump -Fc` of the live state,
age-encrypted to the recipients of §5, into a named local file;
`state-backend restore <file>` feeds one back into a box that serves no stack.
Either form of file is accepted — an encrypted dump or a bare archive
— and the identity that opens an encrypted one comes from the escrow
via the kit, or from `--identity-file` for a workflow that was handed a
key and has no kit at all (§7.3). Each path's `age` binary has a home
of its own, and no pin beyond the pair a test holds equal: the
appliance's timer runs `/opt/bin/age`, which `age-install.service`
fetches once at first boot from `settings.AGE_URL` and verifies against
`settings.AGE_SHA256`; and a workstation's `dump` and `restore` run the
`age` that `mise.toml` pins, which
`tests/test_age.py::test_local_age_matches_the_appliance_pin` holds
equal to `settings.AGE_VERSION`. The drill workflow of §7.3 is designed
to take the workstation's: it installs `age` from the `mise.toml` pin of
the commit of this repository it checks out. Their `pg_dump` and
`pg_restore` are `mise.toml`'s `postgres` pin, whose major
`tests/test_postgres_client.py::test_the_local_client_is_on_the_appliance_major`
holds equal to the one `settings.POSTGRES_IMAGE` names. Both commands connect over the
`operator` client bundle (§3), which is the same connection string
`pulumi` uses, and both hand `PGSSLROOTCERT`/`PGSSLCERT`/`PGSSLKEY` to the tool they
run — so a `pg_dump` that is really a wrapper around a container has to
forward those variables and mount the bundle at the paths they name.
Both also set `PGCONNECT_TIMEOUT` to `table.CONNECT_TIMEOUT` on the
connecting `pg_dump` and `pg_restore` invocations, bounding TCP dial and
initial handshake while `state.TRANSFER_TIMEOUT` bounds the transfer
itself.

A run of the stack that replaces the box takes both moves for itself
(§1): the delete hook on the instance takes the dump, of the box about
to go, into the working directory, and the create hook on the readiness
resource restores it into the new box once that box answers. The same code runs
in both, `kluster.lib.state_backend.state`, so a hook's dump is the
file `state-backend dump` would have written.

**A replacement that ends without its restore is finished by
`state-backend restore`.** Every playbook below that replaces the box
can end with the restore owed: it failed, the run was killed between the
terminate and the restore, or the run took no dump of its own. After each
of those `operator-stack state-backend plan` exits 3 once the new box
answers. Where it says that the backend serves no stack, the
recovery is the same for each. Where the backend lacks some of its stacks
and serves others, "A backend that lacks a stack" of §7.5 comes first. One
that ends with no box answering comes to it by §7.5, "Replacing the box":

-   `state-backend restore <file>` of the dump the replacement took —
    the encrypted file the run named as its dump or, where its output is
    lost, the one that §7.5, "Replacing the box", tells by its time — or,
    where none was taken, or where it is on another workstation, of the
    newest nightly object, which loses what changed since. Then
    `operator-stack state-backend plan` says what is left, if anything
    (§7.5).
-   A run killed in the launch of the new box leaves its lock on the
    stack, and can leave a box running that the stack does not record.
    Once the lock is released the next run launches another beside it, and
    the unrecorded one, which never held a state, is an orphan. It is
    terminated by hand, once its OCID says that it is neither the old box
    nor the one that the checkpoint records (§7.5, "Replacing the box").
    The way out of every case is to finish on the workstation that started
    the run and land its checkpoint.
-   A replacement of the dump key — its generation bumped — deletes the
    old key at the end of the run that launched the box carrying its
    successor; a run that stopped before that end leaves the old key
    live, able to write into the dump prefix and nothing else, until
    the next `up` completes.

Each **verifies rather than reports**, because the moment either is run
is the moment nobody can afford to find out later:

-   A dump is read before it is called one: listed with
    `pg_restore --list`, and refused when its state rows hold no stack
    checkpoint — the rule of §5, which catches the archive a replaced
    box produces until its restore, regardless of whether anything has
    opened it. A restore reads its archive the same way before the archive
    touches the database, so a `--force` restore of such an archive
    cannot empty a backend that serves stacks. The appliance's own
    timer holds its uploads to the same rule (§5). The plaintext
    exists in a temporary directory for the two steps that read it
    and is never written beside the encrypted file.
-   A restore asks `pulumi stack ls` twice. Beforehand, so that a
    backend already serving stacks is refused rather than overwritten
    — `--force` is how a deliberate overwrite says so. A box
    launched minutes ago answers with no stack, since the question
    opens the backend, which creates its table on the way; one that
    does not answer at all is read as serving nothing rather than as a
    reason to stop. Afterward as the verification proper: **a
    restore is finished when Pulumi can log in to what came back and
    list what it holds**, which is a stronger claim than "the rows
    arrived". The load itself runs in a single transaction, so a
    failure leaves a box to re-run against instead of a half-populated
    backend that `pulumi` would read as authoritative.
-   Ownership is the box's, not the archive's: the load runs with
    `--no-owner`, so everything it creates belongs to the role the
    restoring client acts as (§2). An archive names whichever role
    owned each object where it was dumped, and one from a box whose
    client roles were superusers names `ci` or `operator` itself,
    which the restoring role cannot become — replaying that ownership
    would abort the transaction.
-   So are the privileges: the load runs with `--no-privileges`, so
    what it creates holds what the box grants (§2) — the owning role's
    rights from the box's initialization, and `upkeep`'s grant on the
    table from the box's default privilege. An archive names every role
    the box it came from granted anything, and replaying a grant to a
    role the restoring box does not have would abort the transaction.

-   **§7.1 Certificate rotation / CA reissue.** Trigger: an expiry
    inside the renewal margin, which every run of the stack names (§1);
    the expiry alert of §3, which by then means no run of the stack has
    happened since the margin opened; or key compromise. Outline:
    `credentials derived state-backend-server issue`, which reissues the
    server key and certificate under the same CA into the stack's
    configuration → commit → `operator-stack state-backend up --force --issue N`,
    which dumps the running box, replaces it with one carrying the new
    certificate and restores into it. The replacement is not optional:
    the server certificate rides in Ignition, so delivering it replaces
    the instance and its data directory with it — the same shape as
    §7.2, for the same reason. On compromise of the CA itself the
    reissue is made under a new generation of it, and the `up --force`
    above is not enough: the outgoing box and the new one each admit
    another client bundle. The steps are in §7.5, "Replacing the box",
    under "Under a new CA".
-   **§7.2 Postgres major upgrade.** Trigger: renovate major pin PR, which
    moves the image's tag and digest and the workstation's client
    (`mise.toml`, `mise.lock`). The recipe of the cluster's client,
    `docker/postgres-client.conf`, moves in the same pull request by hand,
    since tests hold the three to one major. The pin of the image it
    builds, `versions:image-postgres-client`, moves in the next one, once
    `images.yml` has published it. Until then the daily upkeep (§7.6) reaches
    the new server through the old `psql`, which hands its statements on as
    they are.

    **Before the merge, the restore of the way back is tried** in
    containers of the two images: an archive that the newer `pg_dump` took
    of the newer server, into the older one. Upstream does not promise it:
    "it is not guaranteed that `pg_dump`'s output can be loaded into a
    server of an older major version"
    (<https://www.postgresql.org/docs/current/app-pgdump.html>).

    Outline: the rehearsal of §7.3.1, in a checkout of the pull request's
    head, so that its scratch box is of the new major → merge →
    `operator-stack state-backend up --force --issue N` (the run
    dumps the old box before deleting it, the new major initdb's a fresh
    data directory, and the run restores into it) → `operator-stack
    state-backend plan` answering 0. The dump is the run's own step
    rather than one the operator has to remember, because the
    replacement destroys the box it came from; it is verified as it is
    taken, and a dump that fails leaves the old box serving.

    **Between the merge and the run** the workstation's client is the newer
    one, over a box of the older major: it dumps it, restores into it and
    queries it. The nightly dump is as before, since the box takes it with
    the client in its own Postgres container, and the newer `pg_restore`
    reads what that writes.

    **The way back, once the new box serves**, is the revert of the pull
    request, which leaves this section in place, and then the steps of
    §7.5, "Replacing the box", with **step 4 run with the newer client
    first on its `PATH`**. The revert brings the older client back, whose
    `pg_dump` refuses the box that is to go, so a plain `up --force` ends in
    `server version mismatch` with that box untouched. The newer client is
    the one that a checkout of the major's merge names. From the root of
    the primary checkout, before or after the revert is in it:

    ```sh
    jj workspace add -r <the merge of the major> .claude/workspaces/newer-client
    mise -C .claude/workspaces/newer-client install postgres
    newer="$(dirname "$(mise -C .claude/workspaces/newer-client which pg_dump)")"
    mise x uv -- sh -c 'PATH="$0:$PATH" exec uv run operator-stack state-backend up --force --issue N' "$newer"
    ```

    It dumps the newer box and restores into the older one, and loses
    nothing. The checkout goes with `jj workspace forget newer-client` and
    `rm -rf` of its directory. Before the new box has served its stacks,
    §7.5 has the way back.
-   **§7.3 Rebuild / DR drill (quarterly, automated in the ops repo).** §7.2
    minus the pin bump: launch a scratch micro from a rendered Ignition,
    restore the latest age-encrypted B2 object via the **drill key**
    (`state-backend restore <object> --identity-file <key>`, the form
    that needs no kit), verify, destroy — unattended, alert on failure
    (operations.md §4). One pass exercises B2 download, decryption,
    a launch from the Butane file, restore, and cert delivery. The *offline*
    age identity is proven separately by the yearly rotation (§7.4),
    which inherently decrypts with it. The workflow is designed to read
    the drill key from the ops repository's `drill` Environment (§5),
    and the drill's OCI and B2 keys beside it (credentials.md §3).
    **Whether it runs is read in that repository**, by the commands
    operations.md §4 gives for its workflows and their runs. Without a
    green run of it, the `--identity-file` form is assumed broken, since
    nothing else opens an uploaded dump with it, and the rest of the
    ground is covered by hand: §7.3.1, which opens the object with the
    kit.
-   **§7.4 age identity rotation.** Trigger: yearly cadence, key
    compromise, custody change.

    **Which generation goes decides how far the pin moves**, and it is
    decided before the pin is touched. The recipients are always the pin
    and the generation below it, so with the pin at N they are `[N, N−1]`,
    or the first generation alone where N is 1, and a generation leaves
    them when the pin stands two past it. The yearly step moves the pin by
    one, to N+1, and so does a compromise of N−1 alone. **A compromise of N,
    alone or with N−1, moves it by two, to N+2.** Moved by one it keeps N a
    recipient, and no command says so: `credentials derived check` cannot
    tell that pin from a yearly step's, and reads clean. A custody change
    takes the yearly step where the former custodian kept nothing that opens
    the escrow. Where a copy of the kit may have stayed with them, it is a
    compromise of the whole pair, and of the kit:

    **Where the kit's recovery key is out, a new kit comes first.** The
    private halves are kept nowhere but under `escrow/`, in a public
    repository, so whoever holds that key opens N, N−1 and every generation
    drawn while `escrow/RECIPIENTS` names it. The kit is rotated before the
    steps after a compromise begin, which are then one part of
    [credentials.md](../credentials.md) §4.2, "A compromised recovery key is
    a full production rotation". Rows run ahead of it give the new pair to
    the same reader. An identity file that a recovery of N left behind gives
    away N alone, and the kit stays.

    **The yearly step.** Bump the generation pin
    (`settings.AGE_GENERATION`) to N+1, which moves the pair the box
    encrypts to from `[N, N−1]` to `[N+1, N]` and brings the row
    `backup-age-<N+1>` into the register →
    `credentials derived backup-age-<N+1> generate` → `credentials derived
    check`, which names what is still missing → commit the pin,
    the new generation's ciphertext under `escrow/` and the recipients
    file together → `operator-stack state-backend up --force --issue
    <issue>`, which dumps the box, replaces it and restores into the new
    one, and the `k8s-base` apply the merge carries, from which the etcd
    snapshots are encrypted to the new pair → note the rotation date and
    N−1's earliest-destroy date, whichever comes last of 30 days after
    the rotation for the dumps and 44 days after that `k8s-base` apply
    for the etcd snapshots (§5), where the next offline day will read them (nothing
    stores either — §5) → verify both decrypt paths →
    destroy N−1 on its date by deleting its escrow ciphertext.

    **After a compromise of N**, in this order:

    1.  Set the pin, `AGE_GENERATION` in
        `src/kluster/lib/state_backend/settings.py`, to N+2. The line of N
        is not deleted from the recipients file by hand: the rows of the
        next step drop it.
    2.  `credentials derived backup-age-<N+2> generate`, then
        `credentials derived backup-age-<N+1> generate`, then `credentials
        derived check`, which names what is still missing.
    3.  Commit the pin, both ciphertexts and the recipients file together,
        in one pull request, and merge it. From the `k8s-base` apply the
        merge carries, the etcd snapshots are encrypted to the new pair.
    4.  `operator-stack state-backend up --force --issue <issue>`, by §7.5,
        "Replacing the box". The dump it takes of the old box is encrypted
        to the new pair already.
    5.  Once that and the `k8s-base` apply are done, take a dump and a
        snapshot at once, rather than wait for the nightly and the hourly
        run:

        ```sh
        mise x uv -- uv run state-backend ssh sudo systemctl start state-dump.service
        mise x -- kubectl -n etcd-backup create job --from=cronjob/etcd-snapshot etcd-snapshot-manual-<stamp>
        ```

        The first returns once the dump is in its bucket, and exits
        non-zero where the dump failed. The second's job reads `Complete`
        once the snapshot is.
    6.  Open the snapshot just taken with the kit. `<snapshot>` is a new
        file outside any checkout, deleted once it is written, since it
        holds every Secret:

        ```sh
        mise x uv -- uv run etcd-snapshot fetch --output <snapshot>
        ```

        This is the check of the new pair, for the dumps too, since both
        take their recipients from the one file.
    7.  **Only then** delete, by hand in B2, which no command here does,
        every dump under `pulumi-state/` of the bucket
        `kluster-state-backend` that is older than the one of step 5, and
        every etcd snapshot under `etcd/` of `aetf-kluster-backup` that is
        older than its snapshot. The other prefixes of that bucket are
        encrypted to neither generation, and stay. The names carry the
        times, and nothing on an object says which generation opens it.
    8.  30 days after that, when the last hidden version is gone, delete the
        ciphertexts of N and, where there is one, N−1 under `escrow/`.

    After a compromise of N−1 alone the steps are the same with the pin at
    N+1 and the row of N+1 alone, and step 8 deletes the ciphertext of N−1
    and no other, since N is still in the pair.

    The etcd snapshots are encrypted to one more recipient
    beside the pair, the etcd restore-verify's identity
    ([cluster/storage.md](../cluster/storage.md) §5), which this rotation
    leaves as it is: it stands outside the generations, is escrowed
    nowhere, so it has no destroy date, and turns over when
    `credentials derived etcd-drill-age-identity generate` draws it again
    (credentials.md §3).

    **What the kit opens after the pin has moved.** `state-backend
    restore` and `etcd-snapshot fetch` try the generations of the pair the
    pin names, and no other the escrow holds. After the yearly step that is
    every object still kept: with a year between two rotations, each was
    encrypted to `[N, N−1]`, and N is still in the pair. After a compromise
    of N it is no object written before. A restore from the kit works again
    from the dump of step 4 on, and out of the buckets from the dump and
    the snapshot of step 5.

    **An object from before a compromise opens with generation N**, whose
    ciphertext is under `escrow/` until step 8. It is needed where the
    replacement left no dump and §7.5 falls back to a nightly object, or
    where the state wanted is older than the compromise. The row of N left
    the register with the pin, so N is recovered in a checkout of the
    commit that `main` held before the rotation, where the pin is N. From
    the root of the primary checkout:

    ```sh
    jj workspace add -r <that commit> .claude/workspaces/before-rotation
    (cd .claude/workspaces/before-rotation && umask 077 &&
        mise x uv -- uv run credentials --escrow ../../../escrow derived backup-age-<N> recover > <identity file>)
    ```

    `<identity file>` is an absolute path outside any checkout, since it
    then holds the private half. `--escrow` has the row read the primary's
    registry, which opens with the kit in hand where the kit was rotated
    after that commit. In the primary, and with no kit, the first of these
    then restores a dump written under N, and the second opens the newest
    snapshot of the hour it names:

    ```sh
    mise x uv -- uv run state-backend restore <file> --identity-file <identity file>
    mise x uv -- uv run etcd-snapshot fetch etcd/kluster-<YYYY-MM-DDTHH> --output <snapshot> --identity-file <identity file>
    ```

    The hour is given because the fetch takes the newest snapshot of all
    without it, which N no longer opens once a snapshot is encrypted to the
    new pair. Afterward the identity file is deleted, and the checkout goes with
    `jj workspace forget before-rotation` and `rm -rf` of its directory.

### 7.3.1 Restore rehearsal

**The record of its runs.** The rehearsal of 2026-09-18
(`kluster-ops#281`) ran steps 2 to 9 against a scratch box, on a dump an
operator took with `state-backend dump` from a workstation, because the
bucket held no object to take (`kluster-ops#385`). The dump opened with
the escrowed generation in the kit, the restore landed rows, a client
with the scratch bundle selected a stack, and the times were recorded.
The appliance's first
replace-and-restore, on 2026-09-25 (`kluster-ops#385`), ran
`state-backend restore` against production, on the dump the
appliance's earlier script took of the box it replaced: the dump
opened with the kit, went in as one transaction, and the restored
backend served `dns`, `github` and `physical`. Step 1 ran for the
nightly object, over B2's native API, on 2026-11-21 (`kluster-ops#281`): a key
confined to `pulumi-state/` with `listFiles` and `readFiles`, minted
from the B2 seed and deleted after the download, listed the prefix and
downloaded its newest object, `pulumi-state/20261121T023112Z.dump.age`,
which the box serving the state had uploaded that night. The escrowed
backup identity in the kit opened it whole, and `pg_restore --list` read
its entries. The rehearsal of 2026-12-25 (`kluster-ops#1201`), ahead of
that day's replacement, ran whole on a dump of 385 MB from step 1's
`state-backend dump` and a scratch box of the release 45.20261201.3.2.
First boot took 2 minutes 25 seconds, and `available` read `462 MiB` and
`481 MiB` before the restore. Both of step 5's readings were the refusal it
gives, with the heading alone from the `stack ls` between them. The restore
took under 90 seconds, and `state-backend census` counted the rows. A
script on the workstation launched the box, read its console history and
terminated it, over OCI's API.

None of these ran the `oci` commands that steps 3 and 10 give, in Cloud
Shell or elsewhere, opened the console page that step 4 reads, made either
download that step 1 gives, or made the drill key's `--identity-file`
restore, which is the form of the §7.3 workflow; together they cover the
rest of the steps by hand.

**The rehearsal comes before a replacement rather than during it**: a
replacement whose own restore fails, or that took no dump of its own, leaves a
backend that holds nothing until `state-backend restore` fills it (§1). It is
the §7.3 drill by hand, with the kit in the place of the drill's own key.

**It runs against a scratch box, never against the appliance.** The
appliance is a singleton — the `state-backend` stack declares it and
owns the reserved address — so nothing here runs the stack, and the
scratch box is launched by hand from a rendered Ignition. What that costs is a second instance of the shape in the same
availability domain, the one that offers it (§1).

**What it establishes**, and the order the steps are in so that each
failure is cheap:

1.  **Take the dump to restore.** Where the rehearsal is for a
    replacement, that is `state-backend dump --output <file>` on the
    workstation, with `<file>` outside the checkout, since it is every
    stack's state. The rest of this step is skipped.

    A rehearsal of a lost box opens the newest nightly object, as does a
    recovery whose own dump is lost or damaged. **The B2 console downloads
    it, and no key is made**: signed in as the account's owner, *Browse
    Files*, the bucket `kluster-state-backend`, `pulumi-state/`, the object,
    *Download*
    (<https://www.backblaze.com/docs/cloud-storage-upload-and-manage-files>).
    The browser saves it on its own machine, and the restore takes it from
    the workstation. An object's name is the time of its dump, in UTC. A
    download that was cut short is refused at `[2/5]` of the restore. This
    way has not been run.

    **Where the console does not deliver it**, make a key there, under
    *Application Keys*, *Add a New Application Key*: that bucket alone, *Read
    Only*, the file name prefix `pulumi-state/`, and a duration of 3600
    seconds. Then list the prefix and download the newest `.dump.age`
    with the pinned `rclone`, over B2's S3-compatible API:
    `mise x -- rclone lsl --use-server-modtime
    bucket:kluster-state-backend/pulumi-state/`, then
    `mise x -- rclone copyto --error-on-no-transfer
    bucket:kluster-state-backend/pulumi-state/<name> <file>`. Both run
    with the remote `kluster.lib.bucket` describes in the environment,
    which this sets from a checkout:

    ```sh
    eval "$(mise x uv -- uv run python -c 'import shlex; from kluster import conventions; from kluster.lib import bucket; print("\n".join(f"export {k}={shlex.quote(v)}" for k, v in bucket.remote(conventions.B2_ACCOUNT).items()))')"
    ```

    and the key's two halves under
    `RCLONE_CONFIG_BUCKET_ACCESS_KEY_ID` and
    `RCLONE_CONFIG_BUCKET_SECRET_ACCESS_KEY`, each read in with `read -rs`
    and `export`ed, so that no key is an argument or in the shell's
    history. The prefix keeps its trailing `/`, since without it `rclone`
    first sends a HEAD that B2 refuses a key without `listBuckets`. With
    `--error-on-no-transfer`, a name the bucket does not hold is refused,
    by B2's 403 to a key without `listBuckets`, or with exit 9 where
    `rclone` would otherwise exit 0 having written nothing.
    `--use-server-modtime` has `lsl` print when the bucket took
    each object, read off the listing, rather than send a HEAD for each.
    Record the object's name, size and timestamp — the same stamp the
    dump-age check of §6 reads, checked here by a person. Keep the file
    outside the checkout: it is every stack's state.
2.  **Render the scratch box.** `state-backend render --address
    127.0.0.1 > <scratch>/scratch.ign` — the command prints the
    Ignition rather than placing it, compressed as the appliance's is
    (§1), so a scratch box that comes up is also the proof of that form.
    The address is the server certificate's SAN, and the drill reaches
    the box through an SSH tunnel so that the connection is `sslmode=verify-full` against a SAN
    that matches — the alternative, an ephemeral public IP no
    certificate names, would prove the restore under a weaker mode than
    the one every real client uses. A rendered Ignition carries
    placeholder B2 credentials, so the scratch box's own dump timer
    fails and uploads nothing: a drill cannot write to the bucket.
3.  **Launch it in Cloud Shell**, in the appliance's compartment, subnet
    and availability domain, with an ephemeral public IP, on the image
    the replacement launches from. The checkpoint on `main` records each
    of those, and the image under the pinned release. On the workstation:

    ```sh
    release="$(mise x uv -- uv run python -c 'from kluster.lib.state_backend import settings; print(settings.FCOS_RELEASE)')"
    mise x -- jq -r --arg release "$release" '
      .checkpoint.latest.resources as $all
      | def one($name): [$all[] | select(.urn | endswith("::" + $name))]
          | if length == 1 then .[0] else error("the checkpoint holds \(length) of \($name), not one") end;
      one("state-backend-vm").inputs as $vm
      | {
          region: one("state-backend-fcos-" + $release).inputs.region,
          compartment: $vm.compartmentId,
          domain: $vm.availabilityDomain,
          subnet: $vm.createVnicDetails.subnetId,
          shape: $vm.shape,
          image: one("state-backend-image-" + $release).id,
          volume: $vm.sourceDetails.bootVolumeSizeInGbs
        }
      | to_entries[]
      | if .value == null then error("the checkpoint holds no \(.key)") else "\(.key)=\(.value | @sh)" end
    ' checkpoints/.pulumi/stacks/kluster-py/state-backend.json
    ```

    It prints one assignment a line, from `region` to `volume`. Where it
    ends in an error, nothing is launched from the lines above it. `the checkpoint holds 0 of
    state-backend-fcos-<release>, not one` says that the image is not
    imported, and the import of §7.5 comes first.

    The launch runs in the OCI console's Cloud Shell, whose `oci` works
    under the operator's own identity. Upload `scratch.ign` there with
    the shell's own menu, which puts it in the home directory, paste the
    assignments, and then:

    ```sh
    cd
    id="$(oci compute instance launch --region "$region" \
        --display-name state-backend-rehearsal \
        --compartment-id "$compartment" --availability-domain "$domain" \
        --subnet-id "$subnet" --assign-public-ip true \
        --shape "$shape" --image-id "$image" \
        --boot-volume-size-in-gbs "$volume" \
        --instance-options '{"areLegacyImdsEndpointsDisabled": true}' \
        --user-data-file scratch.ign \
        --wait-for-state RUNNING --query data.id --raw-output)"
    echo "$id"
    oci compute instance list-vnics --region "$region" --instance-id "$id" \
        --query 'data[0]."public-ip"' --raw-output
    ```

    It prints the box's OCID and then its address, step 4's `<scratch
    address>`. **Keep the OCID outside the shell**, whose variables end
    with its session: step 10 terminates by it. Where the first command
    fails, look in the console for a `state-backend-rehearsal` before
    another try, since a box can stand all the same. **The display
    name is not the appliance's**: the box the stack declares is
    `state-backend-vm`, and a second one under that name is a box an
    operator reading the console cannot tell from the appliance.
4.  **Read the box's host key off its serial console, then open one
    connection with the tunnel on it.** The key is not the pin of §1,
    which is the appliance's: this box carries one its render drew. The
    console history, captured on the instance's page in OCI, holds it
    once the box has booted, in a line `SSH host key: SHA256:… (ED25519)`.
    Where the line is not there yet, capture again. Then, with the
    operator key:

    ```sh
    ssh -M -S <scratch>/ssh.sock -o UserKnownHostsFile=<scratch>/known_hosts \
        -L 5432:127.0.0.1:5432 core@<scratch address>
    ```

    `ssh` prints the fingerprint it was given and asks. **The answer is
    the console's `SHA256:…`, pasted, and never `yes`**: `ssh` goes on
    only where the two are the same. The file of known hosts is the
    rehearsal's own, so no earlier box at that address stands in the way,
    and this key does not stay in the operator's. The workstation's public key has to be in
    `src/kluster/lib/state_backend/machine/operator-keys.txt`, which is
    the file the render put on the box (§1). Where 5432 is taken locally,
    forward another port and rewrite it in the bundle's `backend-url`
    below.

    **Leave that login open until step 10**: the tunnel and every other
    login go over it. Each further login is

    ```sh
    ssh -S <scratch>/ssh.sock -o ProxyCommand=false core@<scratch address>
    ```

    The option holds it to the open connection. Where that one is gone,
    the command fails and opens none of its own.

    The gateway's intrusion prevention takes repeated new connections to
    port 22 for a scan and drops them for five minutes, those of
    `state-backend ssh` to the live box among them. **Where a login
    hangs, wait five minutes before the next one.** The console says
    meanwhile whether the box is up, and
    [operations.md](../operations.md) §13.8 has how a block is read and
    ended.

    **In the first login, read the release and the memory**, once
    `systemctl is-active pgstate.service` answers `active`.
    `rpm-ostree status --booted` prints the release as its `Version`:
    step 3's, on a box that Zincati has not rebooted yet (§1). Any other
    says that the box was launched from another image than the
    replacement will be. The `available` column of `free -m` is what §2
    counts as available at idle (`settings.BOX_IDLE_AVAILABLE_MIB`), and
    is read before step 6, or else after a reboot, since a restore
    leaves `shared_buffers` resident. Record both.
5.  **Write a scratch client bundle**: `state-backend bundle operator
    --address 127.0.0.1 --directory <scratch>/bundle`. **`--directory`
    is not optional here** — omitted, the bundle lands in the
    workstation slot and its `backend-url` becomes the address
    `mise.toml` hands every later `pulumi` run.

    **Then, while the box is empty, take the two refusal readings**: the
    box's own dump refuses to upload an archive that holds no stack
    (§5), before anything has opened the backend and again once
    something has, which leaves a table and still no stack. Step 6 opens
    the backend and fills it, so both come before it. The first, in step
    4's login on the scratch box:

    ```sh
    sudo systemctl start state-dump.service
    sudo journalctl -u state-dump.service --no-pager
    ```

    Then open the backend, from the root of the checkout on the
    workstation, with step 8's form of the command and for its reason:

    ```sh
    PGSSLROOTCERT=<scratch>/bundle/ca.crt \
    PGSSLCERT=<scratch>/bundle/client.crt \
    PGSSLKEY=<scratch>/bundle/client.key \
    PULUMI_BACKEND_URL="$(cat <scratch>/bundle/backend-url)&binary_parameters=yes" \
        "$(mise which pulumi)" stack ls --all
    ```

    It prints its heading, `NAME  LAST UPDATE  RESOURCE COUNT`, and no
    stack. One that prints an error in place of the heading opened
    nothing, and the second reading waits for one that prints it: taken
    after a failed open, it reads the first reading's box again and
    prints the same line. One that lists a stack asked another backend,
    and the bundle's URL is what to read. The second reading is the first
    one's commands again, and its run is the journal's last, each run
    opening on systemd's `Starting` line.

    **Both times the start fails, and the journal's last `state-dump:`
    line is the reading**: `state-dump: the archive holds no stack
    checkpoint (no key under pulumi_state/.pulumi/stacks/ in
    pulumi_state), so nothing was uploaded`, and the rest of that line
    says how a box comes to hold none. The failed start alone is no
    reading, since on this box a dump fails whatever it holds. The other
    answers:

    -   `state-dump: the archive holds <n> stack checkpoint(s)` in the
        run's lines, which then end in `state-dump: rclone failed`: **the
        refusal is broken**, and the appliance runs the same script.
        Stop, and record it. B2 refuses step 2's placeholder key, so no
        object lands and there is none to delete. A run that ends in
        `state-dump: uploaded <name>` was given a live key: that object
        is now the newest, the one a recovery takes, and deleting it is
        the operator's.
    -   Any other failure, such as `pg_dump failed`, or a dependency job
        that failed: the run never reached the question. The journal of
        the unit behind it, `pgstate.service`, `age-install.service` or
        `rclone-pull.service`, says why, and the reading is taken again.

    A failed run leaves the login notice of §5 on the scratch box, and
    the box takes it along when step 10 terminates it. No alert follows:
    the checks of §6 read the appliance's address and the bucket, and
    neither reading changes either. Record both lines, and what the
    `stack ls` between them printed, with the commit the box was rendered
    from, on the rehearsal's issue.

    A replacement of the appliance has no moment for the pair. Its run
    dumps, replaces and restores in its own hooks, and one that exits 3
    on an empty backend has already asked it `pulumi stack ls` (§1), so a
    recovery goes straight to its restore.
6.  **Restore**: `state-backend restore <object> --bundle
    <scratch>/bundle`, with no `--identity-file`, so the escrowed
    generation in the kit is what opens the object — the first thing the
    rehearsal establishes. The command refuses a backend that already
    serves stacks, so a bundle pointed at the appliance by accident
    stops here; that is a guard rather than the check, and reading the
    URL in the bundle first is the check. Its own steps are the next
    assertions: decrypt, list, `pg_restore --single-transaction`, and
    `pulumi stack ls --all` against what came back. Ownership is the
    scratch box's rather than the archive's (§7): everything lands
    owned by the role its client roles act as, whichever role the
    archive names.
7.  **Count the rows.** Point libpq — `psql`, which `mise.toml`'s
    `postgres` pin installs beside `pg_restore` — at the same bundle, with
    `PGSSLROOTCERT`, `PGSSLCERT` and `PGSSLKEY` naming `ca.crt`,
    `client.crt` and `client.key` in that directory (§3). It runs, from
    the root of the checkout, the binary `mise which` names rather than
    going through `mise x`, whose environment would name the workstation
    slot's certificates in place of these. Then ask:

        "$(mise which psql)" "$(cat <scratch>/bundle/backend-url)" -At -c "
          select table_name,
                 (xpath('/row/c/text()', query_to_xml(
                     format('select count(*) as c from public.%I', table_name),
                     false, true, '')))[1]::text::bigint
            from information_schema.tables
           where table_schema = 'public' and table_type = 'BASE TABLE'
           order by table_name"

    **The assertion is the counts, and it has to be, because
    `pg_restore --list` does not detect truncation**: a
    custom-format archive cut to its first 5 000 bytes still lists every
    table and exits 0, since the table of contents sits at the archive's head.
    What the listing does catch is a file that is not an archive, and
    what the stack count beside it catches is an archive whose restore
    brings nothing back (§5).
    A drill that only listed the object would have tested nothing about
    restoration. The counts are also what to write down: the next
    rehearsal reads them to see whether the state has quietly shrunk.
8.  **Select a stack**, from the root of the checkout, with item 7's
    `PGSSL*` still naming the scratch bundle's certificates:

        PULUMI_BACKEND_URL="$(cat <scratch>/bundle/backend-url)&binary_parameters=yes" \
            "$(mise which pulumi)" stack select <one of the names the restore printed>

    It runs the binary `mise which` names for item 7's reason: under
    `mise x`, the environment `mise.toml` sets would name the workstation
    slot's backend URL in place of the scratch one, and the select would
    open a stack in the live backend. The URL carries
    `binary_parameters=yes`, as every `pulumi` run's does (§7.5,
    "Connecting"), since the scratch box's pooler is the appliance's. The restore proved
    the backend answers a listing; this proves an operator's own client
    opens a stack in it.
9.  **Record the elapsed time** — the download, the restore, and the
    wall clock across the whole sequence — and the dump's size, which the
    first two grow with. That is what lets the bring-up runbook price the
    recovery path instead of assuming it. The size follows what was
    written to the state in the last two days (`settings.EXPIRY_AGE`), and
    ran from 85 MB to 390 MB within one week, so a time read against one
    dump does not bound the next.
10. **Destroy the scratch box, the key and the copies.** `ssh -S
    <scratch>/ssh.sock -O exit core@<scratch address>` closes the
    connection, and the tunnel with it. In Cloud Shell, with `region` and `id` set again where the
    session is another, `id` to the OCID that step 3 printed:

    ```sh
    oci compute instance terminate --region "$region" --instance-id "$id" \
        --preserve-boot-volume false --force --wait-for-state SUCCEEDED
    rm ~/scratch.ign
    ```

    Then see in the console that `state-backend-rehearsal` reads as
    terminated and that `state-backend-vm` runs. On the workstation,
    delete step 1's file, `scratch.ign` and the scratch bundle, and in the
    B2 console the key, where step 1 made one: it reads every dump the
    bucket holds. `state-backend restore` decrypts into a temporary
    directory of its own, so the plaintext archive is already gone.

**What it does not establish**: the `--identity-file` path with the
drill key itself, which only the workflow that reads the Environment
can hand it; the unattended shape of §7.3, which is a
workflow rather than a sequence; and anything about objects older than
the one it opened — a generation still covers those by design (§5),
which is a claim the yearly rotation exercises (§7.4).

### 7.5 Operating the appliance

How to run the appliance day to day, where the rest of this document is
its design. The machine is the files in
`src/kluster/lib/state_backend/machine/`:

| Path | What |
| --- | --- |
| `butane.yaml.j2` (template) | The machine, whole: the Postgres unit and the pooler's unit in front of it — plain systemd units running `podman run` at images pinned by digest, not quadlets — PKI, the pooler's configuration, both `hba` files and the Postgres roles, the age recipients, the unit that installs the pinned `age`, the dump timer, the reboot window. |
| `state-dump.sh` | What that timer runs — `pg_dump` → `pg_restore`, refusing an archive that holds no stack → age → B2. Shell, because the box has no interpreter: it uses what the Fedora CoreOS image ships plus the `age` the template installs, and a test holds the template to that (§1). |
| `operator-keys.txt` | SSH keys for diagnosis (`state-backend ssh`). The box is never configured by hand, and a key absent here means no access until the next replacement. |
| `host-key.txt` | The box's SSH host key, public half. Written by `credentials derived state-backend-host-key generate` beside the private half it puts in the stack's configuration, and committed; `state-backend ssh` pins the box to it, and the stack refuses to plan while it is absent or names another key. |
| `backup-recipients.txt` | The backup generations' public halves, one line per generation the box encrypts to. Written by `credentials derived backup-age-<N> generate` and committed; `credentials derived check` holds it to the escrow, and the stack refuses to plan without it. |
| `drill-recipient.txt` | The public half of the drill age identity, one recipient. Written by `credentials derived drill-age-identity generate` — which pushes the private half into the ops repository's `drill` Environment first — and committed; absent until that generator has run, and the stack refuses to plan without it. |

The code that renders them, dumps and restores the state, reads and
prunes the state table and reads the committed files is
`kluster.lib.state_backend`, beside them; the state table's grammar and
statements are `table` there, a module that imports nothing but the
standard library, so it also runs as a program of its own. The stack
that declares the appliance is `kluster.components.state_backend`,
built by the `state-backend` stack program; and the code that renders a
scratch box, logs in, writes bundles and runs the census is
`src/kluster/scripts/state_backend/`, exposed as the `state-backend`
console script.

#### Running the stack

Runs on the workstation that holds `.credentials/` — the operator
passphrase, which opens the stack's configuration and state, and the
`operator` client bundle the hooks connect with — from its primary
checkout, whose working copy holds the forge's `main`
([framework/pulumi.md](../framework/pulumi.md) §3.3):

```sh
operator-stack state-backend plan                   # a refreshed preview; writes nothing
operator-stack state-backend up --issue N           # applies what is planned, once asked
operator-stack state-backend up --force --issue N   # and a create, replacement or delete of the box
operator-stack state-backend land --issue N         # finishes a landing a run did not
```

`plan` names every difference between the commit and what OCI and B2
hold, the refresh reading what a hand changed. `up` applies a repair in
place with the box left serving; one that would create, replace or delete
the box writes nothing, names what moved and `--force`, and exits 1.
`up --force` dumps the box before it goes, replaces it and restores
into the new one; `up --replace` does the same when nothing moved.
Every command that can write is given `--issue N`, the ledger issue it
is made under, and lands the checkpoint it wrote: a commit of it on the
forge's `main`, the branch `checkpoint-state-backend` pushed, and its
pull request opened, all before the run reports
([framework/pulumi.md](../framework/pulumi.md) §3.3). The run's last
lines name that pull request, which merges through review like any
other; until it merges, every run that can write refuses and `plan`
names the landing.

The statuses are an interface, so a script can branch on them
(`operator-stack --help` says the same):

| Exit | What happened | What to do |
| --- | --- | --- |
| `0` | Nothing planned, or what was planned applied, and the backend serves every stack that it keeps (§1). | Where the run wrote a checkpoint, review and merge the pull request it names. |
| other | `pulumi up` itself failed: the status is `pulumi`'s own. | Read its output; the checkpoint it wrote, which records every step that finished, is landing: review and merge its pull request. |
| `1` | Something is planned and nothing was applied: a plain `plan`, an `up` not confirmed, or one holding a replacement of the box for `--force`. Or `pulumi up` failed, which its output ends in. | A failed `pulumi up` is read as under `other`. For the rest, read the plan; run `up`, or `up --force` for the box. No `up` is run for a plan that deletes the image the box was launched from ("Replacing the box" below), nor for an `update` of `state-backend-fcos-<release>` alone ("Rotating a provider's credential" below). |
| `2` | A refusal, a failed preview or a failed check: the working copy behind the forge's `main`, a conflicted checkpoint, a landing that stands, no `--issue` or a checkpoint that could not land, under `--force` or `--replace` a `deploy` run that is not over or a forge that does not say ("Replacing the box"), no `operator` bundle in its slot, a create beside a held address (§1), a replacement of a resource its declaration imports (§7.5, "Losing it"), or a checkpoint carrying a secret in the clear. | Read the refusal; it names the repair. Where the preview failed, the cause is in the messages above the refusal: a provider that refuses its credential is "Rotating a provider's credential" below. |
| `3` | The estate's backend answers and serves no stack, whatever the run did, or it serves some and lacks another that it keeps, and the run did not itself fail. The run names what is missing: a restore is owed, or a stack is before its first `pulumi stack init`. | Where it serves no stack, `state-backend restore <file>` of the dump the replacement took or of the newest nightly one, whichever carries the later time in its name. Where it serves others, "A backend that lacks a stack" below. One that was never made needs only its first `stack init`. |
| `4` | The estate's backend does not answer at the address the run names, or its certificate is of another CA than the slot's bundle. | After an `up --force` or an `up --replace` that did not exit `0`, "Replacing the box" below, by its three readings, whatever the message. Otherwise, where the message says `certificate signed by unknown authority`, a box answers, and the slot's bundle is of another CA: write it again, by item 3 of "Under a new CA" below. With any other message, `state-backend ssh` reaches the box for diagnosis (§6), and one that cannot be made to answer is "Losing it". |
| `5` | The run wrote its checkpoint and the checks passed, and the checkpoint did not land: the commit, the push or the pull request failed. | Read the refusal: `operator-stack state-backend land --issue N` where it names it; a branch another run holds takes the reconcile it names. |

`3` reads the backend itself rather than a record on one workstation,
so every workstation reads it the same way, and over a backend that
serves no stack it is the answer whatever else the run did, a failed
`pulumi up` included. Over one that serves some and lacks another, a
failed `pulumi up` keeps its own status, and the next `plan` answers `3`.
`2` keeps its own answer over either, a checkpoint that must not be
pushed. `4` likewise stands in for `0` and `1`, the `1` of a
failed `pulumi up` included, and for no other status of `pulumi`'s. `5` stands in for every status but
`3`, `pulumi`'s own included; a failed check lands nothing, so it keeps
its `2`, and under `3` the landing's remedy is still the run's last
line. The backend is asked over a
connection that must open within a few seconds
(`table.CONNECT_TIMEOUT`), so an address whose traffic is dropped is `4`
in seconds rather than when TCP gives up.

Other commands:

```sh
state-backend render --address <ip>   # a scratch box's Ignition, without touching the cloud
state-backend bundle ci --address <ip>  # the CI client certificate and its URL
state-backend pins                    # verify the pinned digests (CI runs this)
state-backend dump                    # a dump of the live state, encrypted like the nightly one
state-backend restore <dump>          # feed a dump into a box that serves no stack
state-backend census                  # the state table's rows and stored bytes by kind of key, and each checkpoint's size
state-backend census --prune-superseded        # also list the copies stored in a format their stack no longer writes (§2)
state-backend census --prune-superseded --yes  # and delete them
state-backend census --prune-expired           # also list the rows the retention rule expires (§2)
state-backend census --prune-expired --yes     # and delete them
state-backend census --ceiling                 # read every row's value size, print the largest, and fail naming each over LARGEST_ROW_BYTES (§2); after any prune given beside it
state-backend ssh                     # a diagnostic login; the box is never configured by hand
```

#### Connecting

The backend speaks TLS with **mandatory client certificates**, and clients pin
the server by literal IP (`sslmode=verify-full`) so the hot path never depends
on DNS — which is itself something this backend deploys.

Nothing has to be exported by hand. `mise.toml` reads the checkout's
`.credentials/` for the backend URL, the client-bundle paths, and
the stack passphrase, and sets the state switches and `PGCONNECT_TIMEOUT`
alongside them, so a command run through `mise` is already connected:

```sh
mise x -- pulumi stack ls
```

`PULUMI_BACKEND_URL` is the string in the bundle with `binary_parameters=yes`
added to its query, and it names the appliance and none of the files:

```sh
postgres://operator@<ip>:5432/pulumi_state?sslmode=verify-full&binary_parameters=yes
```

The parameter is an option of `lib/pq`, the driver behind Pulumi's Postgres
backend, which hands it the URL less only a `table` parameter
([`bucket.go` at 3.281.0](https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/diy/postgres/bucket.go#L77-L86)).
With it, the driver sends each statement that carries parameters as one Parse,
Bind, Describe, Execute and Sync, in a single round trip; without it, it sends
a Parse and Describe, waits for their answer, and only then the Bind and
Execute
([`conn.go` at v1.12.3](https://github.com/lib/pq/blob/v1.12.3/conn.go#L905-L940),
[`sendBinaryModeQuery`](https://github.com/lib/pq/blob/v1.12.3/conn.go#L1527-L1555)).
A statement in one round trip is what a server shared between clients one
transaction at a time requires (kluster-ops#784). Despite the name, no
parameter the backend passes travels in binary: each is a string or an
integer, and the driver sends only a byte slice in binary
([`binaryEncode`](https://github.com/lib/pq/blob/v1.12.3/encode.go#L17-L24)),
so the grouping is the only change on the wire. libpq refuses the parameter
(`invalid URI query parameter`), so the bundle's file holds the string without
it.

The bundle stores that one string, and each reader is given the form its
purpose needs, formed from it rather than stored beside it
(`kluster.lib.bundle.Purpose`, read through `bundle.read`):

| Reader | Form |
| --- | --- |
| A `pulumi` run, `state`'s `pulumi stack ls` included | the string with `binary_parameters=yes` |
| A query through `psql` (the census) or `psycopg` (the release of a deploy's lock in `stack-up`) | the string as stored |
| `pg_dump` and `pg_restore` | the string naming `pulumi_state_session`, the pooler's session entry (§2) |

The forms differ only in what this repository's code decides, the session
entry's name and the driver's parameter, so they follow the code and no
bundle is reissued when either changes. `pulumi`'s form is made in two places:
`mise.toml`, for every run it starts, and `kluster.lib.bundle` for the runs
the `operator-stack` driver, the `credentials` commands and `state` start,
the two held equal by a test. A `PULUMI_BACKEND_URL` a shell exported is
passed on as it is.

The three files travel beside it as `PGSSLROOTCERT`, `PGSSLCERT` and
`PGSSLKEY`, resolved from the same slot the URL came from. That is the one
channel both libpq and the driver behind Pulumi's Postgres backend read, and
it is why no path is expanded inside a connection string: paths in the string
would make the recorded copy true of one directory on one machine. A bundle is
usable wherever its files are, so moving a checkout invalidates nothing;
`state-backend bundle operator --address <ip> --directory <where>` writes one
somewhere else when that is wanted.

`PULUMI_CONFIG_PASSPHRASE` comes from `.credentials/pulumi.passphrase`, which
`credentials derived pulumi-passphrase recover` writes from the escrow using
the kit's recovery key. A checkout that has the bundle but not the passphrase
needs that one command and nothing else.

`PGCONNECT_TIMEOUT` is set as a literal in `mise.toml`'s `[env]` to
`table.CONNECT_TIMEOUT` (held equal by `tests/test_mise_env.py`), overriding
any ambient value in every checkout layout — primary checkouts, CI checkouts,
and workspaces under `.claude/`. Both libpq clients and `lib/pq` (the driver
behind Pulumi's Postgres backend) read it to bound TCP dial and initial
handshake rather than waiting out the kernel's TCP SYN retry limit. Runs that
strip `PG*` from their caller's environment (`stack_environment.process`) or
open Postgres connections directly receive the same `table.CONNECT_TIMEOUT`
bound explicitly: `stack_environment.backend_variables` sets
`PGCONNECT_TIMEOUT` whenever `estate_url` targets `postgres://`, and
`kluster.lib.state_backend.state` (`pg_dump`, `pg_restore`, and `stacks`),
`table.query`, and `locks` pass it on every connection.

The certificate's Common Name *is* the Postgres role: `operator` locally,
`ci` in the pipeline. Neither is a superuser: both act as the role that owns
the state, which holds what Pulumi's Postgres backend needs and nothing more,
and the box admits no other role from the network. The superuser answers only
on the server's Unix sockets, which is how the box's own initialization and its
dump timer reach it, and which the pooler's container reaches too (§2).

#### Changing it

**A run of the stack is the apply path.** Nothing on the box is mutated in
place: a change is a PR against `butane.yaml.j2`, the pins in
`src/kluster/lib/state_backend/settings.py` or the stack's configuration,
then `operator-stack state-backend up --force --issue N` for a change the box is
rendered from — a replacement, with minutes of downtime on 5432, run as
"Replacing the box" below has it — and a plain `up` for anything else, which
for the Fedora CoreOS pin also deletes the image the box was launched from
(§1). SSH exists for diagnosis only.

Rotating the server certificate is `credentials derived
state-backend-server issue` and then that same `up --force`: the reissue
writes the new key and certificate into the stack's configuration, and
the replacement carries them to a new box, dumping the old one and
restoring into the new one on the way.

Because the OS and Postgres both follow their streams automatically, and
because the machine carries nothing that `pg_dump` plus a replacement cannot
rebuild, "the repo describes the box" stays true without a configuration agent
to enforce it.

#### Rotating a provider's credential

The stack's state records each provider with the credential it last ran
under, OCI's API key and B2's management key, and the refresh of every
`plan` and `up` reads under the recorded one. The mint of either retires
the old key in the run that delivers the new one (credentials.md §4). From
then until the state holds the new one, `plan` and `up` fail in the
refresh and write nothing. OCI's errors then read `401-NotAuthenticated`,
and B2's end in `(unauthorized)`. So a rotation has a step of its own:

1.  **Before the mint**, `operator-stack state-backend plan` exits 0 or 1,
    and creates, deletes or replaces no provider. Where it does, that
    change is applied first or reverted on `main`: step 3 cannot run
    beside it, and no `plan` can once the old key is gone. **Nothing else
    that it plans is applied for the rotation's sake**, since step 3
    leaves it as it is. Where the Fedora CoreOS pin has moved, an `up`
    here can delete the old image under its box ("Replacing the box",
    below), so a provider's change is then reverted and not applied. Where
    `plan` names a landing, that one merges first, since step 3 is refused
    while it stands. And no rotation begins while "Replacing the box" holds
    the merges, since the two pull requests of steps 2 and 3 have to merge.
2.  The mint, `credentials derived oci-state-backend mint` or
    `credentials derived b2-state-backend-management mint`, and a commit
    of the stack file it wrote.
3.  **At once, the new credential goes into the state**:

        operator-stack state-backend pulumi --issue N up --target '**pulumi:providers:*::*'

    Its preview lists `state-backend-oci`, `state-backend-b2` or both as
    an `update` and a step of no other resource, and it asks before it
    applies. The checkpoint lands like any other. The pull request of the
    stack file merges no later than the checkpoint's: an `up` from a
    `main` without it writes the retired key back into the state. One run
    serves both mints.
4.  `operator-stack state-backend plan` reads the platforms again, and
    plans no more than at step 1. After the OCI mint there is one more, an
    `update` of `state-backend-fcos-<release>`: the object is marked with
    the credential it was last written under. The next `up --issue N`,
    whatever it is for, moves the mark and uploads nothing. None is made
    for the mark alone, since it can delete the old image, as at step 1.

**Step 3 is an `up` without a refresh, aimed at the providers alone.** It
reads the platforms only for the lookups the program makes, under the new
credential, and creates, replaces and deletes no other resource, the box
included, whatever else the program has changed: that waits in the next
`plan`. The driver holds it as it holds every `pulumi` command it passes
through: the working copy at the forge's `main`, no landing standing, the
stack's lock, and the checks of the checkpoint before it lands. It does
not ask the backend, so it never exits `3` or `4`, and a `0` of it does
not say that the backend serves its stacks. The target is what keeps the
box out of it: the same command without `--target` goes past the gate that
names what moved, and only the hook on the box then stops its delete.

**Where its preview is another**, answer no and read which:

-   **A provider is listed as a create, a delete or a replacement, or the
    error ends in `due to a change of providers mixed with --target`.** That
    is a changed declaration of the provider and no rotation. The step is
    not run, with `--skip-preview` or without: it would leave the state
    with resources under a provider that is on its way out. Revert the
    change on `main`, run the step, and put the change back after it.
-   **The provider is listed as an `update`, and the preview fails**,
    either because a resource `will be destroyed but was not specified in
    --target list`, one that the program no longer declares or the old
    copy of a replaced one, or because the program looks up a box that OCI
    no longer has (`has 0 attached network interfaces`). Nothing is
    written. The same command with `--skip-preview` asks nothing, writes
    the providers, ends on the same error with exit 1 and deletes nothing,
    and `plan` and `up` then run again. **Take neither way out that the
    error itself offers**, to `include resource in --target list or pass
    --target-dependents`. A resource that is named is deleted, and every
    resource of the stack depends on a provider, so `--target-dependents`
    applies the whole program past the gate.

#### Replacing the box

`up --force` is one run: it dumps the old box, deletes it, launches the
new one, points the reserved address at it, waits up to 15 minutes for it
to answer, and restores the dump into it.

**The backend is away from the delete to the end of the restore.** For the
first part of that, 5432 is closed: the new box launches and boots, which
does not depend on the state. The second part is the restore, which grows
with the dump. On 2026-12-25, with a dump of 390 MB, that was about six
minutes: 5432 was closed for four and a half, and the restore took under
two. The run took about twelve in all, two of them the dump, over which the
old box still served. **The run bounds only the last of the first part**:
once the new box is launched, it waits 15 minutes for it to answer, and then
gives up. The delete and the launch before that took about two minutes on
that day. A run that gives up, or
fails otherwise past the delete, leaves the backend away until somebody has
gone through "After step 4" below.

**Nothing else writes the backend while it runs.** The old box serves
until its delete, so what another stack's run writes to its state after
the dump goes with that box, though the resources it made exist.

**The new image is imported and rehearsed first**, where the Fedora CoreOS
pin (`settings.FCOS_RELEASE`) has moved since the image was imported. A
plain `up` is held while the box has moved, so it imports nothing, and the
replacement would be the first launch of the new release, with the old
box already deleted. The artifact and the image carry the release in their
names, so a run targeted at the pinned pair creates it beside the old one.
Ahead of step 1 below, from the primary checkout on `main` and in a
terminal that outlives the session:

```sh
release="$(mise x uv -- uv run python -c 'from kluster.lib.state_backend import settings; print(settings.FCOS_RELEASE)')"
operator-stack state-backend pulumi --issue N up \
    --target "**::state-backend-fcos-$release" --target "**::state-backend-image-$release"
```

The first line reads the release off the checkout. It is not typed, and no
`*` stands in for it: a run targeted at every release also deletes a pair
that was imported and not launched. The box serves throughout, no merge is
held for this, and the checkpoint's pull request is merged before the next
write.

-   **The preview creates `state-backend-fcos-<release>` and
    `state-backend-image-<release>`**, and can update a provider. Answer
    `no` to one that plans anything else. One that plans neither was
    given a release that the checkout does not pin, or the pair is there
    already. It changes nothing on the box or the images.
-   **Where the run fails**, merge the checkpoint's pull request where it
    opened one, and run it again. It creates what is missing, or updates
    an image that OCI went on importing after the run gave up. A run that
    was killed is released first, as "A run of step 4 that was killed"
    below has it. An image that it was importing is in OCI and not in the
    state: delete the one that the checkpoint does not record, by its
    OCID, in the OCI console, and take the unfinished import out of the
    state with the `refresh` command at the end of this section.
-   **Then rehearse** (§7.3.1), on a scratch box launched from the new
    image.
-   **The old pair is kept until its box is gone**, since neither
    Oracle's documentation nor the provider says what deleting an image
    does to a running box launched from it. Every full plan lists its
    `delete`, which step 4 runs last, after the old box's.
-   **Where the pin alone moved, no `up` is held.** At step 1, run
    `operator-stack state-backend plan` instead, since an `up` there would
    delete the old pair under its box. Step 4 is then `up --replace`.
-   **Where the pin moves again before step 4**, the same command imports
    the next release, which is rehearsed in its turn. Step 4 deletes every
    pair but the pinned one.
-   **The way back, while the old box stands**: terminate the scratch box,
    and merge the revert of the pin to the release the box was launched
    from, and of what moved the box only where that is given up too. Where
    that stays, step 4 launches from the old image. Where it goes, a plain
    `up` deletes the new pair, and the answer is `no` to a plan that
    deletes the old one. As long as the checkpoint holds the image as
    `state-backend-image`, with no release in its name, the revert of the
    pin goes with a revert of the commit "state-backend: the image and its
    artifact are named for their release", which changes nothing else.
    Without it, that `up` imports the old release again and deletes the
    image under its box. The names come back in the merge that next moves
    the pin, since the import plans nothing without them. **Never revert
    what moved the box and leave the new pin**: the plain `up` is then no
    longer held, and it deletes the old image under its box.

From the primary checkout on `main`, with the kit at hand, since
`state-backend restore` opens the dump with it:

1.  **Read what moved, and keep what stands.** `operator-stack
    state-backend up --issue N`, without `--force`, applies nothing,
    exits 1 and names each digest and input that moved. One that the
    merged changes do not explain is a reason to stop. Then keep, outside
    the terminal, what these two print: the list of stacks, for the
    resource count of each, and the OCID of the old box, which alone
    tells it from a new one.

        mise x -- pulumi stack ls --all
        mise x -- jq -r '.checkpoint.latest.resources[] | select(.urn | endswith("::state-backend-vm")) | .id' checkpoints/.pulumi/stacks/kluster-py/state-backend.json

2.  **Hold every merge** until the backend serves its stacks again. The
    exceptions are the pull request of a checkpoint this sequence writes,
    the one that a new CA takes, below, and the revert that the way back
    takes. Then hold what no person starts:

        mise x -- gh workflow disable noop-automerge.yml --repo Aetf/kluster
        mise x -- gh workflow disable deploy.yml --repo Aetf/kluster

    The first merges without asking, which leaves the workstation behind
    `main`, where every run that can write refuses. The second is the run
    that each merge starts. **Every way out of this section enables both
    again**, with `enable` in the place of `disable`: a chain left
    disabled applies no merge, and nothing reports it.
3.  **Let the `deploy` runs end**, and make no run of another stack by
    hand. Step 4 looks for the `deploy` runs itself, before it plans
    anything: it exits 2 while one is queued, waiting or in progress,
    with the page of each, and where GitHub does not say. A run that
    starts after it looked is not seen, which is why step 2 disables the
    workflow. One that waits at `up-physical`'s approval does not end by
    itself, and is cancelled as
    [framework/ci.md](../framework/ci.md) §3.3 has it, "What a run of
    the chain is doing". They have ended once this prints a count and
    nothing after it:

        mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status --jq 'length, (.[] | select(.status != "completed"))'

    **Then the box dumps itself once more**, now that nothing writes it:

        mise x uv -- uv run state-backend ssh sudo systemctl start state-dump.service

    It exits 0 once the object is in B2. From the delete to the end of the
    restore, step 4's own dump is one file on one workstation, and this
    object is the second copy of the same state, by the box's own `pg_dump`.
    **Step 4 waits for it.** Where it fails, `journalctl -u
    state-dump.service` on the box says why. A box that is replaced because
    it cannot dump itself has its second copy from `state-backend dump`,
    whose file is copied off the workstation. Where step 4 finds a run all
    the same, the box dumps itself again once that run has ended, since the
    object lacks what the run wrote.
4.  **Replace it.** Print the time, and keep it with the other two:

        date -u +%Y%m%dT%H%M%SZ

    Then, in a terminal that outlives the session, `tmux` or the like:
    `operator-stack state-backend up --force --issue N`, which shows the
    plan and asks before it applies it. Where nothing moved, step 1 exits
    0, and it is `up --replace` here. Under a new CA, the passage of that
    name below comes first and adds to the command. The box is never
    deleted before the run prints **`this run's dump is <file>, read
    whole; the old box is deleted next`**. The file is in the root of
    the checkout.
5.  **On exit 0** the backend serves every stack that it keeps. Compare
    the resource counts that `mise x -- pulumi stack ls --all` prints with
    those of step 1: one that differs is of a stack that a run has written
    since, and that run is found before the merge. Then review and merge
    the checkpoint's pull request, and go on at "Once the backend serves
    its stacks" below.

**The way back** before step 4 is a revert of what moved the box, and of
the Fedora CoreOS pin with it where that moved too, as above. Under a new
CA, "Giving up a new CA" below comes with it. What step 2 disabled is enabled
again after it. **Once the new box serves its stacks**, the way back is a
revert of what moved the box, a new CA excepted, and then this sequence
again, from step 1. Where a Postgres major moved, §7.2, "The way back",
has the form of its step 4.

**Under a new CA**, the box that goes admits only leaves of the outgoing
CA, and the one that comes only leaves of the new one, so no one client
bundle carries the run. The outgoing bundle is named for the dump, and the
slot holds the new one, for the restore and for every reading after it.
**Done on 2026-12-25** (`kluster-ops#1201`), in this order but for two
things. The check of item 1 was not made, and the copy's URL was mended by
hand after item 3. And the upkeep's bundle was sealed before the workflows
were enabled. Step 4 exited `0`, so that run proves none of the passages for another exit.
Between steps 3 and 4 above:

1.  See that the slot's URL names no file:

        grep -oE 'ssl(rootcert|cert|key)=' .credentials/state-backend/backend-url

    Where that prints anything, the URL carries the absolute paths of the
    slot's own files, and a copy of the bundle goes on reading them: once
    item 3 has written the new certificates into the slot, the copy is no
    old bundle. Then write the slot again first, by the two commands of
    item 3, which issue under the CA in use as long as item 2 has not run.

    With nothing printed, copy the slot to a private directory outside the
    checkout, called `<dir>` below:

        install -d -m 700 <dir>
        cp -a .credentials/state-backend <dir>/bundle-old

2.  `credentials derived state-backend-ca generate --rotate`, then
    `credentials derived state-backend-server issue`. One pull request
    carries `escrow/state-backend/ca/<generation>.age` and
    `Pulumi.state-backend.yaml`. Once it has merged, bring the primary
    checkout to the new `main`, which step 4 asks for. With the slot as it
    was, `operator-stack state-backend up --issue N`, without `--force`,
    applies nothing, exits 1 and names `ca_cert`, `server_cert` and
    `server_key` beside what step 1 named.

    **From the first of the two commands until step 4 has run, nothing
    issues a client certificate but the next item**: `credentials derived
    sync`, `credentials derived state-backend-upkeep seal` and
    `state-backend bundle` all read the newest generation of the checkout
    they run in, which the box does not admit yet.
3.  Write the new bundle into the slot:

        address="$(mise x uv -- uv run python -c 'from kluster.lib.state_backend import settings; print(settings.ADDRESS)')"
        state-backend bundle operator --address "$address"

    `plan` exits 4 from here, over a box that serves, since the slot's
    bundle is not that box's.

Step 4 is then `operator-stack state-backend up --force --issue N
--dump-bundle <dir>/bundle-old`. Once the backend serves its stacks, the
clients follow, in this order:

1.  `credentials derived sync --only state-backend-certificates` gives CI
    its bundle. It comes before the workflows of step 2 are enabled, since
    every CI run that opens the backend fails until then.
2.  "Once the backend serves its stacks", below.
3.  `credentials derived state-backend-upkeep seal` seals the daily
    upkeep's bundle into `Pulumi.k8s-base.yaml`, for a pull request of its
    own. Until that has deployed, the daily upkeep fails, and §7.6's
    alerts can fire.
4.  Every other workstation that holds a bundle writes its own, by the two
    commands of item 3 above, from a checkout at the new `main`.
5.  **Read the cut**, by showing the new box the old leaf:

        PGSSLROOTCERT=.credentials/state-backend/ca.crt \
        PGSSLCERT=<dir>/bundle-old/client.crt \
        PGSSLKEY=<dir>/bundle-old/client.key \
            "$(mise which psql)" "$(cat .credentials/state-backend/backend-url)" -At -c 'select 1'

    It has held where the box refuses the leaf, with an error that ends in
    `tlsv1 alert unknown ca` or in `tlsv1 alert decrypt error`. The first
    is for a leaf that names its issuer's key, the second for an older one
    that names only the issuer, since the new CA has the old one's name.
    One that prints `1` reached a box that still admits the old CA. Then
    remove `<dir>`.

**Giving up a new CA** is possible while the old box stands, and undoes
item 2 as well. Before its pull request has merged, close that, and `mise x
-- jj restore --from main escrow/state-backend/ca
Pulumi.state-backend.yaml` puts the two paths back; after it, merge its
revert. Then the old bundle goes back into the slot, as below, and `<dir>` is
removed. All of that comes before anything else issues a client certificate.

**A run of step 4 that was killed**, by a closed terminal or a restart of
the workstation, left its lock on the stack and opened no pull request,
and is ended first. Once no `pulumi up` is left, end each
`pulumi-resource-oci` process it left, which can go on with a launch for
minutes. Then `operator-stack state-backend pulumi --issue N cancel
--yes` releases the lock and lands the checkpoint.

**After step 4, on any exit but `0` and after a killed run**, three
readings come before anything merges and before any instance is
terminated:

1.  **Which box stands.** Look up the OCID of step 1 in the OCI console,
    and write down what it shows: OCI lists a terminated instance for 12
    hours at least
    (<https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/terminatinginstance.htm>).
    Terminated, the old box is gone. Terminating, it is on its way out:
    look again until it is terminated. Not listed, in the region and the
    compartment of the box and more than 12 hours after step 4, it is
    gone. In any other state **the old box still stands**, whatever
    `plan` lists.
2.  **Which file is its dump**, called the file below. It is the one the
    run named. Where the run's output is lost, it is the first
    `state-backend-*.dump.age` in the root of the checkout whose name
    carries a later time than the one step 4 printed. With none that new,
    the run took no dump and did not delete the old box. The file is kept
    until the backend serves its stacks again, and a nightly object has
    been written after that. No later dump takes its place.
3.  **What answers**: `operator-stack state-backend plan`, which writes
    nothing. A `2`, of `up` too, is a refusal, answered by what it names.
    Under a new CA, **where the old box still stands**, the old bundle goes
    back into the slot first, whatever step 4 was given, since `plan` exits
    4 with the new one over a box that serves:

        rm -rf .credentials/state-backend
        cp -a <dir>/bundle-old .credentials/state-backend

**Where the old box still stands**, terminate nothing. What `plan`
answered says how to go on:

-   **It exits 0 or 1**: the old box serves. Merge the checkpoint's pull
    request where the run opened one, and read the run's error. One that
    ends in `server version mismatch` says that the checkout's `pg_dump` is
    of an older major than the box, as after the revert of a major, and
    fails the same way each time: §7.2, "The way back", has the run with the
    newer one. After any other error, begin again at step 1 where the box is
    still to be replaced. Where it is not, the way back above is taken, and "Giving up a new CA" with it.
-   **It exits 3**: the old box serves and lacks a stack: "A backend that
    lacks a stack" below.
-   **It exits 4**: where the message says `certificate signed by unknown
    authority`, the box answers, and the slot holds a bundle that is not
    its own: the old one goes back, as in the third reading, and `plan` is
    run again. With any other message the old box does not answer, and `state-backend ssh`
    reads why. Once it answers, begin again at step 1. No run deletes a
    box that it could not dump, with the change reverted or not. One that
    cannot be made to answer ends this procedure: "Losing it".

**Beginning again under a new CA** goes on with the generation drawn. Of
items 1 to 3 of that passage, only item 3 comes again, before step 4.

**Where the old box is gone**, the file is its dump. This is the way on
until the new box has served its stacks. One that has served them and no
longer answers can hold more than the file, and the way on is "Losing
it", as it is where there is no such file. **Under a new CA, neither the
generation nor the server's certificate is reverted from here on**: the
box launched next, from whichever image, is under the new CA. Where the slot
does not hold the new bundle, item 3 of "Under a new CA" writes it before
`plan` is read.

-   **`plan` exits 0 or 1**: the new box serves. Once the checkpoint's
    pull request has merged, a plain `up --issue N` applies what the run
    did not reach, the delete of the old image or of the old dump key
    among it. Where it exits 1, holding the box for `--force`, `main` has
    moved the box since, and that is a replacement of its own.
-   **It exits 3**: the new box answers, and the restore is owed. Where it
    serves no stack, `state-backend restore <file>` brings them back. Run
    `plan` again, and go on by what it exits with. A restore that fails is
    read below. Where it serves some, "A backend that lacks a stack" below
    comes first.
-   **It exits 4**: no new box answers. Where the message says
    `certificate signed by unknown authority`, one does, and the slot's
    bundle is not of its CA: write it again, by item 3 of "Under a new
    CA", and run `plan` again. With any other message, merge the
    checkpoint's pull request, which needs no backend, and run
    `operator-stack state-backend up --issue N`, without `--force`.
    Neither it nor the `up --force` below takes a dump:
    -   **It exits 1, holding the box for `--force`**: run the `jq`
        command of step 1 again, on the `main` that holds the checkpoint.
        Where it prints an OCID that still stands, looked up as in the
        first reading, that is the new box, which `main` has moved since:
        it is given up, as below. Where it prints none, or one that is
        gone, OCI refused the launch or the run was killed in it. Clear
        the cause OCI named, or revert the change where the box's own
        form is the cause, a new CA excepted. Terminate any
        `state-backend-vm` that the console shows provisioning or running
        **and whose OCID is neither the one it prints nor the one step 1
        kept**: a killed run can leave one, which never held a state.
        Then `up --force --issue N` launches a box and exits 3:
        restore the file.
    -   **It exits 3**: the box was slow, or the address had not been
        pointed at it, which this run has now done. Restore the file.
    -   **It exits 4**, after another 15 minutes or at once: the new box
        does not answer, and `state-backend ssh` reads why. One that
        hangs can be the gateway's block, as step 4 of §7.3.1 has it. A box
        that cannot be made to answer is given up, as below.

**A restore that fails** has printed the step it stopped at last:

-   **`[1/5]`**: nothing was restored. With `already serves N stack(s)`,
    run `plan`. A `0` or a `1` means that an earlier try went in, and the
    restore is done. On a `3`, see "A backend that lacks a stack" below.
    Any other line says what is wrong, most likely the path.
-   **`[2/5]`**: run it again with the same file first. Where it says
    that the kit did not open, or could not be read, the dump is not at
    fault: check the password, and then take another copy of the kit. The
    nightly object needs the same kit. Where `decrypting <file>` is the
    last line before the error each time, the dump does not open, and the
    next entry is the way on.
-   **`[3/5]`**: the dump is damaged. Leave the box standing, keep the
    file all the same, and restore the newest nightly object whose name
    carries an earlier time than the file's, since the new box writes
    them too. Step 1 of §7.3.1 downloads it. Step 3's object, where it was
    taken, holds all that the file held. After an older one, and before
    another run is started,
    read the log of each `deploy` run since that object's time, and adopt
    what it created, by the import that step 3 of framework/ci.md §3.3
    gives.
-   **`[4/5]`**: the box refused the file, for the reason printed below
    the step, and is empty still. One that refuses it each time is given
    up, as below.
-   **`[5/5]`**: the load went in and the reading after it failed. Run
    `plan`, and go on by what it answers.

**Giving up the new box**, one that is dead or that refuses the file each
time, starts by hand:

1.  **See that it holds nothing.** `plan` exits 4, or it exits 3 and says
    that the backend serves no stack. The file is at hand.
2.  **Terminate it.** Merge the checkpoint's pull request, and run the
    `jq` command of step 1 again, on the `main` that holds it. Where it
    prints the OCID that step 1 kept, terminate nothing: that is the old
    box. Where it prints another, terminate that instance in the OCI
    console, its boot volume with it, and wait until it reads as
    terminated.
3.  **Choose what is launched next.** Without a revert it is the same box
    again. To come back to what ran before, merge the revert of what step
    1 named, and of the Fedora CoreOS pin where it moved since the old
    box was launched: step 1 does not name that one, since a moved image
    does not replace a box. Under a new CA the revert leaves out item 2 of
    that passage, which is `ca_cert`, `server_cert` and `server_key` among
    the names. The image names go with the pin where the way back above has
    them go, and step 4 of this list imports the old release again where
    its image is deleted. The revert's previews fail, since there is no
    backend to read. `main` does not require them, and `dispatch merge`
    takes `--operator-word` with `--past` for each. An older Postgres
    major may refuse the file, which the newer `pg_dump` wrote
    (<https://www.postgresql.org/docs/current/app-pgdump.html>). Step 3's
    object, which the old box's own `pg_dump` wrote, then takes its place,
    and holds all that the file does.
4.  **Launch it.** `up --force --issue N` takes no dump, launches the
    box, and exits 3, which is no failure here. Where it refuses because
    the reserved address is still held, plan again once OCI reads the
    address as available.
5.  **Restore the file**, and go on as after a `3` above.

No merge starts a `deploy` run while the workflow is disabled, that of the
checkpoint's pull request included. One that started all the same fails at
the backend and changes nothing: a backend that is empty has `no stack
named` for it. An `up --force` is refused until it is over. **With the
old box gone, each run the refusal lists is cancelled**, with
`plan-physical` or an `up-…` job going or not, by the number its page ends
in. First read whether one is going, by the command of
[framework/ci.md](../framework/ci.md) §3.3, "What a run of the chain is
doing". Then:

    mise x -- gh run cancel <number> --force --repo Aetf/kluster

**A backend that lacks a stack** and serves others makes `plan` exit 3,
and an `up` that did not itself fail, and each names both. They say how it
came to:

-   **It serves one stack alone**: a `deploy` run was applying that one
    when the old box went. The next paragraph has it.
-   **An older dump was restored**, which did not hold the stack yet.
    With no merge gone on since, `state-backend restore <file> --force`
    puts the file in the place of all the backend holds.
-   **What it lacks was never made**: the list of step 1 lacks it too or,
    for a lost box, which has no such list, each apply of it that the chain
    has made, if any, ended in `no stack named`. `github` has no such job, and
    counts as made on a site that has had its bring-up. Where that leaves a
    doubt, as a stack applied by hand does, it was made, and an older dump
    was restored. For one never made no restore is owed, so go on as after
    a `0`. `plan` exits 3 until the stack's first `pulumi stack init`.

**A `plan-physical` or `up-…` job that was going when the old box went**
still holds its stack's state, and its `pulumi` can write that into the new
box, even after the cancel, while the run already reads as over. The new box then
serves that one stack, and `plan` exits 3 and names the others. For such a
run:

1.  After the cancel, wait the hour that framework/ci.md §3.3 has. Then,
    where no new box answers, run the `up --force`.
2.  Once the new box answers, `plan` says what it serves. Where it is
    that stack alone, keep it first, since the restore replaces all the
    box holds: `mise x uv -- uv run ci-stack <stack> stack export --file
    ".claude/<stack>-late.json"`. Then `state-backend restore <file>
    --force`, and put it back: `mise x uv -- uv run ci-stack <stack> stack
    import --file ".claude/<stack>-late.json"`. The import drops the pending
    operations, which the file still lists. Where it refuses because the
    stack is locked, the dump was taken during the apply: step 2 of
    framework/ci.md §3.3 removes that lock.
3.  Before another run is started, and before the workflows are enabled,
    settle what no state records, as step 3 of framework/ci.md §3.3 has
    it, after its step 2 where the stack is locked: that stack's
    `pending_operations`, in the kept file or else in an export, and
    where its write never landed, what the run's log shows the apply
    made since the dump.

**Once the backend serves its stacks**, and the checkpoint's pull request
has merged:

1.  Under a new CA, CI has its bundle first, by that passage. Then
    enable what step 2 disabled, and start a run, which applies what
    merged meanwhile. The merges go on.

        mise x -- gh workflow enable deploy.yml --repo Aetf/kluster
        mise x -- gh workflow enable noop-automerge.yml --repo Aetf/kluster
        mise x -- gh workflow run deploy.yml --repo Aetf/kluster

2.  After a run killed in the launch, `operator-stack state-backend
    pulumi --issue N refresh --yes --clear-pending-creates
    --non-interactive` takes the unfinished launch out of the stack's
    state, and lands that in a pull request of its own. No other run
    does, or says that it is there.
3.  A replacement, a dump or a restore that was killed can leave every
    stack's state in the clear, in a temporary directory. This prints
    each such file and nothing else:

        find "${TMPDIR:-/tmp}" -mindepth 2 -maxdepth 2 -path '*/state-backend-*/state.dump'

    With no `operator-stack` or `state-backend` command running, remove
    the directory of each one it prints, by its full path.

#### Losing it

**A box that stands and does not answer** alone holds what was written
since the last dump of it. A `4` of `plan` whose message names a certificate
is from a box that answers, and is not this case: the slot's bundle is
written again first, by item 3 of "Under a new CA". Reboot a silent box in the
OCI console before anything else, which deletes nothing. Giving it up loses
those writes: terminate the instance
whose OCID the checkpoint on `main` records, by the `jq` command of
"Replacing the box", and keep its boot volume, as the console does unless
told to delete it, until those writes are settled. Then go on as for a lost
box, below.

The daily dump is read on the box before it leaves it — an archive holding no
stack checkpoint is refused and nothing is uploaded, since its restore would
bring nothing back: a box replaced and not yet restored, or a site before its
first `pulumi stack init`, so the newest object is always the last dump that
held state (§5) — and age-encrypted to the
recipients the stack renders into
the Butane file, one kind of recipient per reader. The escrowed
`backup/age/<generation>` identities serve the operator: random at creation,
their only stored copies the ciphertexts under `escrow/`, which the kit's
recovery key opens, so `state-backend restore` on the workstation opens a dump
through the kit. The drill recipient on file beside the template serves the
quarterly rebuild drill: its private half lives in the ops repository's `drill`
Environment and nowhere on disk, and the drill's `state-backend restore
<object> --identity-file <key>` needs no kit. Which generations are recipients,
how each kind rotates and why the drill key needs no generational pair is
§5; the register rows for both keys and the
drill's own OCI and B2 credentials are credentials.md §3. The dump lands in
B2 under a prefix whose lifecycle rule enforces retention. Recovery from a lost
box, one whose instance is terminated, starts with step 2 of "Replacing the
box", which holds the merges, and with cancelling each `deploy` run left, as
that section has it. It ends with "Once the backend serves its stacks" there,
which lets them go. In between, an `up --force` launches a new box and exits 3
on an empty backend. Where the box was lost in a replacement under a new CA
whose pull request has merged, item 3 of "Under a new CA" comes before that
`up`, since the new box is under the new CA. `state-backend restore` follows,
of the newest nightly object or of the file a replacement took, whichever
carries the later time in its name — the path the drill is designed to exercise (§7.3),
and the operator form of it, run by hand against a scratch box with the kit, is
§7.3.1, which holds the record of its runs. After that restore a plain
`up` finishes what `plan` still lists, if anything. What the stacks wrote after
that dump is settled as after a damaged one ("Replacing the box"). How to read
whether the drill runs, and what stands unproven without it, is §7.3's.

**A lost stack state** — only with every clone of the repository, since
every checkpoint that ever landed is in `main`'s history — costs one
replacement (rfc-006 §3.6). Every resource but the instance comes back
through the program: a change of its own sets the `import_` option on each
of the component's native declarations, with the id read from the OCI or B2
console, and is reverted once a run has applied it, since the engine refuses
to replace a resource whose declaration still carries an import id and the
driver refuses such a run before it starts. Through the program rather than
`pulumi import`, which the driver refuses: only the program records each
resource with its secret markings
([framework/pulumi.md](../framework/pulumi.md) §3.3). A declaration left
without an id is a second resource created beside the first, so every one
gets its id but three. The image: OCI returns no image's source, so an
imported image would differ from its declaration and be replaced; the
program builds its own afresh, and the old one is deleted by hand. The dump
key, whose secret B2 returned once: an imported key has none, so the program
mints a new one, and the old one is deleted by hand. And the instance, whose
`metadata` an import would record in the clear. With the merges held and no
`deploy` run left, it is dumped by `state-backend dump`. Once that dump is
written, the instance that the reserved address is assigned to is terminated
by hand, `up --force` launches another and exits 3, and `state-backend
restore` puts the dump into it. The dynamic resources need no id:
each converges on what is already there when it is created
([framework/ci.md](../framework/ci.md) §3). A **stale** checkpoint is
refused by the driver before a run starts (framework/pulumi.md §3.3), and a **corrupt** one is reverted
by a commit, after which a refreshed `plan` shows what the revert does
not know about.

### 7.6 The state table's daily upkeep failed or is stale

**Trigger: `StateUpkeepStale` and `StateUpkeepFailed`**, the
scheduled-job family's two alerts on the CronJob `state-upkeep` in the
`state-upkeep` namespace (`conventions.schedule.STATE_UPKEEP`, §6). `StateUpkeepFailed` is a run
that did not succeed within the deadline it is cut off at;
`StateUpkeepStale` is no success within the family's age over the daily
period. A run that fails leaves the table as its delete left it, so the
next day's run takes what this one did not, and nothing is owed but the
cause.

**Outline**, from the root of the checkout:

1.  **Read the last run.** `mise x -- kubectl -n state-upkeep get jobs
    --sort-by=.metadata.creationTimestamp` lists the runs from the
    oldest, and `mise x -- kubectl -n state-upkeep logs job/<run>` is
    the census, the listing and the delete, the ceiling's reading, and
    an `ERROR:` line for each step that failed. The branches below go
    by that line. A run the kernel stopped writes no `ERROR:` line, and
    `mise x -- kubectl -n state-upkeep get pods -l job-name=<run> -o jsonpath='{.items[*].status.containerStatuses[*].state.terminated.reason}'`
    reads `OOMKilled`: the interpreter and `psql` outgrew the pod's
    memory limit, `MEMORY` in `components.state_upkeep`, which what the
    run reads back approaches as the state table's rows grow. Raise it.
2.  **A row over the ceiling, named** (`exceed the ceiling of`). The
    pooler's cap was not derived for a row that large. Read the census,
    and set R again by §2's rule (`LARGEST_ROW_BYTES`); a cap that moves
    with it replaces the box (§7.5, "Changing it"), and the new R
    reaches the job in that change's apply of `k8s-base`.
3.  **`kept` rows alone** (`were not deleted`). Each is a row written
    again, or a record back among the newest, since the listing, or one
    already gone. The next run settles them, and a run started now
    settles them at once: `mise x -- kubectl -n state-upkeep create job
    --from=cronjob/state-upkeep state-upkeep-manual-<stamp>`.
4.  **No connection, or a TLS or authentication refusal** (`the census
    of pulumi_state failed`, with the client's reason). Either the box
    is down, which §7.3 answers and §6's other probes confirm, or the
    `upkeep` bundle does not open it: its leaf has expired, after
    `pki.LEAF_VALIDITY`, or it was sealed under a CA that is not the
    box's (§7.5, "Under a new CA"). `credentials derived
    state-backend-upkeep seal` seals a fresh one, whose commit the next
    apply of `k8s-base` declares (credentials.md §4).
5.  **A pod that never started.** It waits on what it mounts: the
    program's `ConfigMap`, or the bundle's Secret, `state-backend-upkeep`,
    which a SealedSecret the controller cannot open never creates.
    `mise x -- kubectl -n state-upkeep describe pod` names which; the
    seal above writes the bundle again.
6.  **Stale, with no failed run.** No run was scheduled after the last
    success, which is the family's reading of a CronJob that is no
    longer scheduled (operations.md §4): read the CronJob, its
    `suspend` and its last schedule time, with `mise x -- kubectl -n
    state-upkeep get cronjob state-upkeep -o yaml`. A run the
    controller could not start within an hour of its time is skipped
    rather than run late, and leaves no Job.

### 7.7 The box is not the one `main`'s checkpoint records

**Trigger: `StateBackendCheckpointFailed`**, on a `checkpoint: FAILED`
line naming this section (§6): the address has served a box for longer
than `settings.CHECKPOINT_GRACE` since its launch while the checkpoint
on the forge's `main` records another, or `main` records the address
under another OCID or not at all. Every run of the stack starts from
`main`'s checkpoint ([framework/pulumi.md](../framework/pulumi.md)
§3.3), so until `main` records the box, the next run plans a box beside
the one serving, and the stack's guard refuses it (§1, "A create beside
a held address"). What is owed is the landing of the run that launched
the box, which recorded it.

**The driver sends here as well**, where it refuses to launch a box
beside one that the address is assigned to (§1), and where two runs wrote
the checkpoint from one base. No alert names a run of the reading then,
and step 1 reads one that is started now. It names the box that the
address serves whether it passes or fails, or says that the address is
assigned to nothing:

    mise x -- kubectl -n monitoring create job --from=cronjob/state-backend-checkpoint state-backend-checkpoint-manual-<stamp>

**Outline**, from the root of the checkout:

1.  **Read the run's line.** It names the instance and the private IP
    the address serves, the box's launch, and the instance and the
    private IP `main` records: `mise x -- kubectl -n monitoring logs
    job/<run>` (§6).
2.  **A landing is open.** `git ls-remote origin
    refs/heads/checkpoint-state-backend` names a commit: the run's
    landing is on the forge, and its pull request is the remedy. Review
    and merge it as any other
    ([framework/dispatch.md](../framework/dispatch.md) §3), and the next
    run of the reading passes.
3.  **A workstation holds it.** The bookmark `checkpoint-state-backend`
    stands in its primary repository, or the checkpoint in its primary
    `@` differs from `main`'s: `operator-stack state-backend land --issue
    N` there pushes it and opens its pull request (§7.5, "Running the
    stack"), and step 2 follows. Where that refuses because two runs wrote
    the checkpoint from one base, "Two runs from one base" below has the
    way on.
4.  **Neither holds it.** The run's commit is in `jj op log` on the
    workstation that ran it, addressable by its commit id after its
    bookmark is gone: `jj new <id>` revives it with its files
    ([framework/dispatch.md](../framework/dispatch.md) §2 rule 7). Land
    the checkpoint it holds byte for byte, as step 3 does.
5.  **Nothing holds it.** The stack's state is lost for this box: take
    "A lost stack state" of §7.5, "Losing it". Every resource but the
    instance is imported through the program. With the merges held and no
    `deploy` run left, the live box is dumped with `state-backend dump`,
    and the instance that the reserved address is assigned to is then
    terminated by hand. `operator-stack state-backend up --force --issue
    N` launches its successor and exits 3, since that run took no dump,
    and `state-backend restore <file>` puts the dump into it.

An address `main` records under another OCID, or not at all, is the
same case read from the address's side: the reservation the stack
declares is not the one serving `settings.ADDRESS`. Steps 2 to 4 find
the landing that records it; without one, step 5 imports the
reservation that holds the address.

**Two runs from one base.** The pull request that the forge holds merges
first, by step 2 above, and its checkpoint is `main`'s. The run that did
not land has its checkpoint in the primary `@`, where the fetch and the
rebase that the driver names leave the file conflicted. The commit that
still holds it whole is the one that the driver's refusal says this run is
committed as, or else the newest without a conflict that `jj evolog -r @`
lists. This prints the instance that a commit records:

    jj file show -r <commit> checkpoints/.pulumi/stacks/kluster-py/state-backend.json | mise x -- jq -r '.checkpoint.latest.resources[] | select(.urn | endswith("::state-backend-vm")) | .id'

1.  **Keep the side that records the instance the address serves**, which
    the reading of step 1 above names. Where `main@origin` does, that is
    `jj restore --from main@origin
    checkpoints/.pulumi/stacks/kluster-py/state-backend.json`. Where only
    the commit that did not land does, it is the same command with that
    commit. A plain `up` from a side that records another box can point the
    address at that one, and is not held for `--force`. Where the address
    is assigned to nothing, no box serves: keep the side of `main@origin`,
    and once step 3 is through, "Replacing the box" (§7.5) goes on from
    what `plan` exits with. Where it serves a box that neither side
    records, take step 5 above.
2.  **Take the bookmark off the commit that did not land**, where it stands
    on it: `jj bookmark delete checkpoint-state-backend`. The commit stays
    reachable by its id. With the bookmark left there, `land` refuses.
3.  **Land the side kept**: `operator-stack state-backend land --issue N`
    opens its pull request, which merges by step 2 above, or says that
    there is nothing to land.
4.  **Settle what the side left out alone recorded.** A refreshed `plan`
    lists what the side kept lacks, and each is brought in through the
    program's `import_`, but for what "Losing it" (§7.5) gives no id. A box
    is never brought in. The image is made again, by the targeted `up` of
    "Replacing the box", and the one that the side left out records is a
    leftover, as below. `plan` says nothing where both runs made an object
    under one name, as each did a box. This prints every object that a
    commit records, by name and id. It is run on both sides before step 3,
    since `main@origin` is the side kept once that has merged:

        jj file show -r <commit> checkpoints/.pulumi/stacks/kluster-py/state-backend.json | mise x -- jq -r '.checkpoint.latest.resources[] | select(.id) | "\(.urn | split("::") | last) \(.id)"'

    An id that only the side left out prints is a leftover, once the
    console shows that nothing uses it, and is deleted by hand. **The box
    that only the side left out records is terminated**, its boot volume
    with it, once `plan` exits 0 or 1, which says that the backend serves
    every stack that it keeps, and where its OCID is not the one the
    address serves. Left running with stacks of its own, it goes on
    writing nightly dumps, and the newest nightly object can then be one of
    a state that has stopped.
