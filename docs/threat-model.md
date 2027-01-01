# Threat Model

Who can act on this installation, which of them it defends against, what
it defends, and the test a security finding must pass to be worth
fixing. It spans the cluster, CI, the forge and the agent sessions, which
is why it sits at the root of `docs/` rather than in any one of their
documents.

Two registers stand beside it. The findings register,
[cluster/security-audit.md](cluster/security-audit.md), lists the
findings, each weighed against this page. The credential register,
[credentials.md](credentials.md), says what each credential reaches; this
page says whose hands it may be in. The cluster's own controls and
residuals under the model are
[cluster/architecture.md](cluster/architecture.md) §4.1. The argument
behind each line here, and the options weighed and rejected, are
[rfc-005](rfc/rfc-005-threat-model.md).

## 1. The stance

**The installation defends its owner's authority where it ends, not
against the owner.** One person owns every account, console and key
here, and whatever holds that authority is trusted with everything. What
is defended is the edge of that authority:

-   code from anyone who cannot write to this repository runs in CI with
    no secret (§3.1);
-   whatever is reachable from outside the operator's own devices
    authenticates before it acts, or is contained.

Inside that edge the defense is against mistakes, and it takes the form
of recovery (§3). A control against the owner cannot stand inside the
installation: whatever the owner can do, the owner can undo, so all such
a control catches is the owner's mistake, and a mistake is answered more
cheaply by being undoable than by being prevented at every step (§2.2).

**It defends against attacks that do not single this installation
out**, the opportunistic ones:

-   scanning, and published vulnerabilities;
-   a poisoned release of a package many projects use;
-   generic instructions injected into text an agent reads;
-   botnet firmware.

An adversary who studies this installation and spends effort on it alone
is accepted. The repository is public and documents every mechanism, so
no control here rests on being unknown, and nothing is built against a
targeted attacker beyond what the controls against opportunistic ones
already provide. The line is drawn by cost: the estate is one person's
and its data is a household's, and every control that has to beat a
patient adversary is paid for in the operator's time for as long as it
stands.

## 2. Who can act

Each class is defined by what it is, and the instances named are the
ones that exist today. A new App, platform or kind of session joins the
class its nature puts it in, without an edit here.

**Whoever can write to this repository is trusted with all that its CI
holds.** That is the operator (§2.1), the sessions that act as the
operator's account (§2.3), Renovate (§2.4) and the dispatch App (§2.7).
What the runs of a branch of this repository read or do is therefore no
finding, whoever pushed the branch and whatever code it brings, and the
model asks for no control against it. An outsider's way into CI is a pull request
from a fork (§2.8), and that is the one kind of run that is defended
(§3.1).

### 2.1 The operator

The owner's GitHub account, the provider consoles, the offline kit, and
the workstation that holds `.credentials/`. So is each device that holds a
key the homelab host's ssh from the internet admits, today the operator's
phone and the XPS: the key opens the workstation's account, and with it
what a session there holds (§2.3). **Trusted, and its compromise
is accepted.** Each of these holds or can mint every credential the
installation has, so no control inside the installation can stand
between one of them and the rest. A compromise is answered outside the
installation: account recovery for the consoles, and the kit's full
rotation for everything minted (credentials.md §2.1).

A security rule that appears without the operator's knowing came from the
operator's hands, from a session's, by mistake or steered, or from a
compromised account. A detector stands against none of them: the first
two are answered by §2.2 and §2.3, and the last is accepted.

### 2.2 Mistakes made with the operator's authority

The operator's own, or a session's: a console edit, a command against the
wrong stack, a deleted bucket, a secret printed where the public can read
it. **In scope, and answered by recovery rather than prevention.** Most
mistakes are undoable or loud on the next routine run. Undoable means
backups that no automation key can delete, versioned buckets, state
dumps, and `protect`.

**A detector of its own is built only where the mistake would be silent
and would lose data or publish a secret.** A setting only the operator
can change, whose worst case is exposing a service that authenticates, is
not watched. A check written by the same hand, in the same change, as
the thing it checks is a second copy of one decision, and it catches
nothing that decision got wrong. What earns a detector is the mistake no
routine run would ever surface: a backup generation that silently stops
being restorable, a key that is already public. A declared resource whose
refresh shows a hand edit is not such a detector; it is what declaring
the resource does.

### 2.3 Agent sessions

**A session on the workstation** holds what the operator's user can read
there:

-   `.credentials/` (credentials.md §4.4): the passphrase slots, the
    state backend's `operator` bundle, the libvirt identity, and the
    account roots' token files on a machine with no desktop secret store;
-   the kit, one file in the operator's synced folder, which
    `$KLUSTER_KDBX` names (credentials.md §2.1);
-   the desktop secret store, which holds the account roots
    (credentials.md §2), the operator passphrase, and, wherever
    `credentials kit password remember` has run, the kit's master
    password;
-   the account's `gh` login and SSH key.

On a workstation whose store holds the kit's password, a session holds
every seed.

**A session elsewhere**, such as a Claude Code session in a cloud
container, holds none of the installation's credentials, save the key of
the model gates (credentials.md §3) where it is given that one. It acts
on the forge as the operator's account, through the proxy of the platform
it runs on or by a token it is given, and that proxy
["doesn't limit which branches a push can
update"](https://code.claude.com/docs/en/cloud-environments), so at the
merge boundary it is what §3.2 calls a session acting as that account.

Both read the web. **In scope as steerable, and defended at the session
rather than at the installation**, because the installation cannot tell a
session from the operator. What bounds a session's decisions is the
protocol's rule that only the operator and the session's dispatcher give
it instructions
([framework/dispatch.md](framework/dispatch.md) §1), and what bounds a
session steered past that rule is the harness's permission rules.
Neither bounds the code a session runs, which is §3.3's. The rule narrows
the path generic injected instructions take and does not close it: a rule
a session is told to follow is what a successful injection overrides.

What a session writes under the account is data to every other session
outside the shapes the protocol gives an instruction
(framework/dispatch.md §1). A steered session can post something in the
shape of a ruling or a brief, and that is accepted: forging those shapes
takes this protocol's decision labels and hand-offs, which makes it an
attack on this installation in particular (§1).

### 2.4 Third parties that write into the repositories on their own schedule

Today that is Renovate, Mend's hosted App, installed on `kluster` with
write access to code, workflows, pull requests, issues, checks and commit
statuses. **Trusted, as a platform is (§2.6): its compromise is accepted,
and nothing here is built against it.** What it carries is not trusted:

-   the releases it proposes are §2.5's, held by their pins and their age,
    and at the merge boundary by what the unattended route admits (§3.2);
-   the text it writes, the upstream release notes in its pull requests
    and its Dependency Dashboard, is data (framework/dispatch.md §1), since
    in the poisoned-release case of §2.5 the attacker wrote the notes.

It does what the configuration on the default branch of the repository
it updates tells it, so whatever can write that branch directs a trusted
App. On `kluster`, the one repository it is installed on, that is a
merge (§3.2).

### 2.5 Code the installation runs and did not write

Every release the installation runs and did not write:

-   the Python interpreter every job runs, the build uv installs for
    `.python-version`;
-   the Python packages in `uv.lock`;
-   the packages the build environments `uv sync` builds the project and
    the SDKs in install;
-   GitHub Actions;
-   mise, the tools `mise.toml` pins, and those `mise.ci.toml` adds for
    the test jobs of `checks.yml`, the podman their cases run containers
    on among them;
-   the runner images CI's jobs run on;
-   the ZeroTier client the CI member installs;
-   the Pulumi providers and the bridged SDKs;
-   the Helm charts and the manifests the cluster installs;
-   container and OS images, the state backend's among them.

**In scope, and the likeliest outside actor.** A reader cannot see a
poisoned package in a lock diff, so reading is not the control. The
controls are a pin that cannot move under its name and a release old
enough.

**A pin that records its bytes.** [operations.md](operations.md) §1 says
what makes one. A release uploaded again under the version such a pin
holds does not reach it: a checked download is refused, and a commit
still names what it named. Today:

-   the Python interpreter, by the sha256 the pinned uv carries for each
    build it can install, which uv checks the download against; uv is a
    tool `mise.toml` pins, so the table moves only with a uv bump, and a
    build waits out the release age below as the uv that carries it does;
-   the Python packages, by the hashes `uv.lock` records. A file a locked
    release gains later enters the lock with the next relock that resolves
    again, as uv does when anything the lock was solved from has changed or
    an upgrade is asked for, lock file maintenance among them, once the
    file itself has waited out the release age below;
-   the packages a build environment installs (the backends of the
    project and the SDKs, their own dependencies, and what a backend asks
    for to build an editable install), by the same lock's hashes:
    `pyproject.toml`'s `[tool.uv] build-constraint-dependencies` holds
    each to one version, a dependency group that nothing installs repeats
    those pins into the lock, and `uv sync` and `uv run`, which build the
    project and the SDKs everywhere here, check what a build environment
    installs against the lock's hashes for that version. `uv build` and
    `uv pip install` read no hash from the lock, and nothing here runs
    them on this project. A package a backend comes to ask for beyond
    those pins has neither pin nor hash until it is added to them, and
    the release age below holds it;
-   what GitHub serves by a commit written whole: the Actions, and the
    source a self-built image's recipe builds where its publisher cuts no
    release, today golinks's and seedwatch's (`docker/golinks.conf`,
    `docker/seedwatch.conf`), whose commits a person moves. The second is
    this installation's own code, kept in another repository. What golinks
    depends on arrives by the locks its source carries, and so does what
    seedwatch runs on. The backend that builds seedwatch's package does
    not (the `RUN` steps below);
-   the tools `mise.toml` and `mise.ci.toml` pin, by the sha256 their
    locks, `mise.lock` and `mise.ci.lock`, record for each one's artifact
    and for every package a `conda` tool's solve brings with it, which only
    the lock names. `mise.toml`'s `locked` makes both locks binding;
-   the mise a session's container is made ready with, by the sha256 of its
    release's archive, which `bin/prepare-container` records and checks
    the download against before it unpacks it;
-   every container image this repository writes a reference to, by the
    digest in it. Today these are the images the files under `versions/`
    pin, whose parser refuses a reference without a digest:
    the gateway's root filesystems and the images the applications'
    components run, those built in `docker/` among them. They are also
    the images the test suite pulls beside
    those (`tests/pinned_image.py`), and the images a self-built image's
    recipe builds on or copies from ([framework/ci.md](framework/ci.md)
    §4). Those the state backend's box runs are instances as well, and a
    bullet below says what is particular to them;
-   a Helm chart its publisher serves from an OCI registry, by the digest
    of its manifest, which Helm pulls it by: `chart-cilium`,
    `chart-cert-manager`, `chart-cloudnative-pg`,
    `chart-plugin-barman-cloud`, `chart-victoria-metrics-k8s-stack`,
    `chart-node-feature-discovery`, `chart-reloader`,
    `chart-gha-runner-scale-set-controller`,
    `chart-gha-runner-scale-set`, `chart-sealed-secrets`,
    `chart-intel-device-plugins-operator` and
    `chart-intel-device-plugins-gpu`;
-   the definitions `k8s-base` applies from a release's asset rather than
    from a chart, by the sha256 their pin in `versions/k8s-base.yaml`
    records, which the fetch checks before anything reads the asset
    (`kluster.lib.release_assets`): today `manifest-gateway-api`, the
    Gateway API definitions;
-   every image the state backend's box runs, by the digest its row of
    `settings.IMAGES` holds beside its tag, which the box pulls and nothing
    on the box moves;
-   the state backend's Fedora CoreOS artifact and its `age` binary, by
    the sha256 beside each pin in `kluster.lib.state_backend.settings`;
-   a third party's file kept in this repository, which nothing that uses
    it fetches: its bytes are the repository's, and a change to it is a
    diff in a pull request. Today these are the ZeroTier rule compiler the
    suite runs (`tests/vendor/zerotier-rule-compiler/`), the gateway's
    `udm-boot.service` and the volume snapshot definitions `k8s-base`
    installs (`packages/crds/snapshot-definitions.yaml`), which
    `update_crds` writes from the upstream's tree at a tag.

**Every job running in `physical` or `physical-plan` denies the Actions
cache; every other workflow and job may use it.** Each physical job
declares `cache-mode: none` on the job and passes `cache: false` to
`stack-tools`, so its tools, Python environment and Pulumi plugins are
installed from their locks on every run. GitHub documents `cache-mode`
as what the job's cache token grants, so that no step of the job
restores or saves beyond it, whichever action or command asks
([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#cache-mode),
[dependency caching](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#controlling-cache-access-with-cache-mode)).
Workflows and jobs outside `physical` omit `cache-mode: none`. A stack job
caches its finished install (the tools, the interpreter, the Python
environment, the plugins, and the byte code of the programs), and `checks`
its tools and the `uv` package cache, under keys derived from the lock
files. The tools and the Python packages are checked against their locks
where the install is made, and the plugins are fetched by version (below).
An install restored from a cache is checked for the versions its locks name
and not for its bytes. That reaches this repository's own modules: a job
runs the byte code an entry holds for a module whose source has the hash
recorded in it, and nothing compares that code with the source. An entry
is shared across jobs on the same ref. All of this is an accepted
residual outside `physical` under §1's stance because poisoning a cache
across jobs on `main` requires an adversary targeting this installation
rather than an opportunistic compromise, whereas `physical` holds the
credentials that can root the gateway and stays isolated from the cache.
`tests/test_workflow_shape.py` holds every job in `physical` or
`physical-plan` (across matrix entries as well) to `cache-mode: none`
and `cache: false`, and every other workflow and job to allowing the
cache.

**A pin that names a version alone**, and so moves under such an upload.
Each of these carries its reason, and these are accepted residuals:

-   a Helm chart served only from an HTTP repository, which offers
    nothing to check a download against: today `chart-volsync`,
    `chart-metrics-server` and `chart-topolvm` (`versions/k8s-base.yaml`
    says why beside them);
-   the Pulumi provider plugins, the bridge and the providers it fetches
    (`Pulumi.yaml` says why beside its `packages:` block);
-   every Talos image fetched from the Image Factory, by schematic and
    release: the public factory publishes no checksum, so what vouches
    for one is the factory's TLS and the download's completeness, and
    whatever is made from it carries no more than that. Today that is
    the worker's disk, and the cloud nodes' image, which OCI imports from
    an archive of the download in `physical`'s own bucket;
-   an image Talos has the nodes run, by a repository and a tag as Talos
    writes it: the kubelet and the control plane's components at the
    release `versions:kubernetes` pins, and `etcd`, `coredns` and the pause
    image at the Talos release's defaults. A tag can be pushed again by its
    publisher, and a node that holds no copy of the image pulls what the
    tag names that day. Talos writes these references, and moves them with
    its own release or by `talosctl upgrade-k8s`, so a digest written here
    would be a second writer of the same fields;
-   an image a chart deploys, pinned as that chart's own values pin it:
    the chart's digest fixes the reference, and a reference that is a
    version tag can be pushed again by its publisher. Overriding every
    chart image with a digest pin of its own was weighed and rejected, its
    cost growing with every chart and image against a publisher pushing a
    tag again (the operator's ruling, Aetf/kluster-ops#503);
-   Cilium's resource definitions, which its chart does not carry and
    `update_crds` reads from Cilium's source tree at the tag of the release
    `chart-cilium` pins: nothing checks what the tag serves. What was read
    is committed in the CRD bundle, so a moved
    tag arrives as a diff of that file in a pull request. The volume
    snapshot definitions are read the same way, at the tag
    `image-snapshot-controller` pins, and a moved tag is a diff of the
    committed file `k8s-base` installs;
-   syncthing's source, the release's tarball at the version
    `docker/syncthing.conf` pins and renovate moves by pull request, under
    the release age. The recipe checks the tarball's signature against the
    release key, which it fetches by a recorded sha256 and trusts only at
    its fingerprint, so an upload its publisher signs again under the same
    version passes;
-   Grafana's data source for the log store, the release's archive at the
    version `docker/victorialogs-datasource.conf` pins and renovate moves by
    pull request, under the release age. Grafana Labs signs the list of the
    plugin's files and their checksums, for the publisher whose plugin it
    is, with the key Grafana itself is compiled with. So the signature
    proves that the files are the ones Grafana Labs signed as that plugin at
    that version, and nothing of what they do. The recipe checks it with
    that key, fetched by a recorded sha256, and holds every file to the
    list, and the build fails without it, so a release signed again under
    the same version passes;
-   what a `RUN` step of this repository's own images (`docker/`)
    fetches as the image is built, but for what a lock in the image's
    pinned source holds: a Python package, a Go module or a `.deb` at
    the version the image's `.conf` pins, the dependencies `pip` picks
    for such a package at that moment, the backend `uv` resolves to
    build seedwatch's package, which its `uv.lock` does not hold, and a
    distribution's packages by name, from the sources the base
    configures. A hash could be recorded for the `.deb` and for the
    Python packages, and none is, because the digest pinned under
    `versions/` for each image is what the cluster is held to: what a build fetched
    stays in the image it published, so an upload made after the build
    reaches the cluster only by another build and the pull request that
    moves the pin. Go's public checksum database refuses a module
    version served with other bytes than it first recorded. Renovate
    moves each pinned version by pull request, under the release age,
    but for the version of `topolvm`, which is read off its upstream's
    image and waits for nothing. What `pip` picks, that backend and what
    the distribution serves wait for nothing either;
-   mise itself in CI, whose version CI hands `jdx/mise-action` wherever
    it calls it, and renovate moves by pull request, under the release
    age. The action takes no sum renovate could fill. It checks the
    download against the statement mise's release workflow signs at the
    version's tag, so an asset replaced under a version already reviewed
    is refused, and one that workflow signs again under the same version
    passes;
-   the ZeroTier client, installed from ZeroTier's Debian package
    repository at the version the action pins and renovate moves by
    pull request, with `InRelease` verified by GPG against only the
    signing key at the pinned fingerprint and `Packages` and the
    `.deb` checked by SHA-256 before extraction: an upload its
    publisher signs again under the same version passes
    (Aetf/kluster-ops#504).

**A release no pin holds**, which arrives with no age and no merge, on
its publisher's schedule unless its line says otherwise. These are
accepted residuals:

-   the runner image a job runs on, and every tool a job takes from it
    rather than from mise: a `runs-on:` label names a release line, and
    GitHub builds the image again under that label on its own schedule. The
    image is the platform's (§2.6). Renovate moves the label from one line
    to the next, once a person has ticked it on the dependency dashboard;
-   the state backend's Fedora CoreOS updates, which Zincati applies to
    the running box: each is signed by Fedora and applied atomically, with
    a rollback, and a box with Zincati off falls behind until it is
    rebuilt;
-   the UDM's firmware, which a person installs from the console
    ([operations.md](operations.md) §2.10), its auto-update kept off: the
    day is the operator's to choose, and what vouches for the release is
    the vendor alone;
-   the Debian packages the gateway installs on the UDM by name
    (`systemd-container`, `libnss-mymachines`, `skopeo`, `umoci`,
    `rsync`), from the apt sources and keys the firmware configures, on
    the first push and on the first boot after each firmware update: the
    trust is the firmware's own, which the line above accepts, and the
    first two cannot be pinned apart from the firmware's systemd
    (Aetf/kluster-ops#620);
-   what a self-built image's `RUN` step fetches in `homelab-containers`,
    whose checks are that repository's matter.

[operations.md](operations.md) §1 is the census of who moves each pin.

**A release old enough** that a compromise of it, aimed at everyone who
installs it, has usually been caught upstream. Every route CI executes,
but for those this section names as waiting for nothing, waits a week
after a release is published, or, where its source reports no release
time, for a person on the dependency dashboard; uv holds what
it resolves to the same week, and so does the mise the workflows pin for
the `conda` builds it solves, judged by the time in each build's own
record in the channel's index, which whoever built the package wrote and
not the channel. A build whose publisher dated it back, or left it
undated, passes that wait, which is accepted as a compromise planted to
outlast it is. The container images and
the Helm charts, which the cluster only pulls, wait for none, and that is
an accepted residual: the cluster runs what it pulls with whatever the
workload holds, so a poisoned image or chart release reaches it the day
it is published, held by its pin and by whatever reading its bump gets.
The state backend's images are among these, though the box holds every
stack's state. CI runs them in the test suite alone, beside the other
images the suite pulls (`tests/pinned_image.py`), some of them as files
copied out of the image and run on the runner. In CI the suite runs in
`checks` alone, since no job that reads a secret runs it
([framework/testing.md](framework/testing.md) §1). Every move of a digest
of the state backend's is a pull request a person reads and a replacement
of the box the operator runs. A rebuild of a tag is offered by a pull
request that opens on the first of the month, and a release that renovate
offers by one that opens on any day. A new major waits on approval on the
dependency dashboard.
Which routes wait, and why a week, is the comment on `minimumReleaseAge`
in `renovate.json5`.

**What a poisoned release of the runner scale sets' controller would
hold** (declarative/cluster-infra.md §1, item 15): the listing of every
pod, account and role of the cluster; the emptying of any Role, which
breaks what leans on it; and in its own namespace the Secrets, and pods
of its choosing at `restricted`. In the runners' namespace, `runners`,
the scale set's chart opens the Secrets, pods, accounts and roles to it as
well. That namespace is `privileged`, and a policy at admission holds
every pod there to the runner's own shape, whoever creates it
(declarative/cluster-infra.md §1, item 15). So what is left to a holder of
the controller's token there is what a job has, on the worker alone (§2.11): a
pod of any image, root in a user namespace of its own, which reaches the
worker only by breaking out of that namespace. That is accepted by the
second clause of §4: the charts whose pods hold a node already arrive the
same way. The holder also reads the token that registers the runners, a
Secret there, with what it reaches at GitHub (§4).

**CI's image build runs bases that waited for nothing**, and that is an
accepted residual. The `build` job of `images.yml` runs a recipe's steps
in its bases, on the pull request that moves one as well, and holds a
token that writes this repository's packages. A poisoned base is inside
the image that is built on it whatever the token holds. What the token
adds is the other self-built images: their tags, which reach the cluster
only by the digest a pull request pins, and their deletion, which leaves
a node that has to pull one without it until the package is restored, or
the image is built again and its pin moved.

**In CI the model asks for no further control on a release that gets past
its pin and its age.** Before the merge it runs with the credentials that a
branch's runs hold (§3.1), and what bounds a merge is §3.2's. On the
workstation a session that runs a branch's dependencies runs them with the
operator's credentials (§3.3). Both are accepted.

A compromise planted to outlast the waiting period is accepted.

### 2.6 The platforms the installation runs on

GitHub (the repositories, Actions and their secrets), OCI, Cloudflare,
Backblaze B2, AWS, ZeroTier Central, the Sidero discovery service, Anthropic,
whose models the agent sessions run on, each vendor whose surface holds
a row in `conventions.sso.CONNECTORS` (§2.10), and Mend, which runs
Renovate (§2.4). **Their compromise is accepted, and their loss is in scope.** Each
already holds whatever an attacker would want from it. An outage or a
closed account is an availability event, answered by backups kept off the
platform that failed ([cluster/storage.md](cluster/storage.md) §5).

### 2.7 The installation's own GitHub Apps

The dispatch App, the trigger App and the alerts App. **They are not
actors of their own.** What an App's key reaches counts as reachable by
whatever can start a run that reads the key. A key held as a repository
secret, as every one of their keys is (credentials.md §3), is read by
any run in its repository, unmerged ones included; a key sealed into the
cluster, as those of the alerts App and the trigger App are as well, is
read by any run that opens the cluster, which an unmerged ref's previews
do (§3.1). Such a run reads the sealing key too, so it reads a sealed key
from the push of the commit that holds the ciphertext, on any branch,
before anything in the cluster does.

On `kluster` the dispatch App's token carries Contents write. That merges
a pull request whose required checks are green and that changes no
workflow file, which is accepted (§3.2). It also pushes to every
unprotected branch, a Renovate branch among them, and the regeneration
workflow holds that token while it installs the branch it regenerates and
runs the gate's static checks on it, and not its test suite (§3.2).
`kluster` is the one repository that App is installed on
(cluster/architecture.md §4.3).
The alerts App's token reads and writes the operations repository's
issues, their comments and their labels, and nothing
else; what it reaches is accepted (§4).

The trigger App's token carries Actions write on `kluster` alone, with
every write GitHub puts under that permission. It starts runs and re-runs them, each at
the commit it was first made on, for up to 30 days. It cancels and
deletes runs, their logs, their artifacts and the caches. It disables and
enables workflows, approves a fork pull request's runs, and sets the
subject claim of the repository's OIDC tokens, which nothing trusts
today. It approves no deployment and pushes nothing. What it reaches is
accepted too (§4).

### 2.8 Anyone on the internet

They reach every public address: the cloud nodes, the balancer, the state
backend, and the gateway's WAN side. They also reach the public
repository, where any account can comment on an issue or a pull request
and open a pull request from a fork. **In scope for opportunistic
attacks.** The controls:

-   every port this repository exposes either authenticates before it
    acts, or is a public service by design that runs contained
    (cluster/architecture.md §4.1);
-   every exposed port runs a maintained release;
-   at the gateway's WAN side, a connection the internet opens toward the
    gateway itself, a home network or an overlay address is dropped and
    only replies are admitted, by the controller's predefined chains,
    which no declaration of this repository writes
    ([physical/gateway.md](physical/gateway.md) §4.1, which names the
    reading behind each direction and says which drop was tried from
    outside). Census rows admit ZeroTier's UDP to the gateway's overlay
    member and the worker's peer port (physical/gateway.md §4.2 rules 7
    and 5), and at the gateway's own IPv6 addresses the predefined chain
    also admits neighbor discovery and packets to its DHCPv6 client's
    port. Over UDP a reply is what comes from an address and port that a
    device at home has sent to, back to where it sent from, within five
    minutes of the flow's last packet (physical/gateway.md §4.2 rule 13);
-   at the home site TCP 443 is open on two addresses, the home's IPv4
    address and the worker's global IPv6 one (physical/gateway.md §4.2
    rule 9), and both lead to one Gateway, `wan-gw`. It answers the names
    whose row asks for it, each behind its row's gate or its application's
    own sign-in, `404` to any other name of a served zone, and closes a
    handshake that names none (cluster/architecture.md §3.3);
-   at `bt` two servers answer with no gate before either, each by its own
    sign-in ([declarative/workloads.md](declarative/workloads.md) §4), and
    whoever passes either has the torrent server run programs over the
    whole of the NAS's export. `qui`, the page, takes an account of the
    portal's group `bt-users` with two factors. It also takes, at its own
    login, the one local account the program makes, whose password it
    draws and gives to nobody, and a key that somebody signed in has
    made there, which ends with the pod. The server's API, under `/api/v2`,
    takes its key, which the callers of credentials.md §3 hold, and the
    server's password. So that password is a long random one, and anybody
    can try it: five wrong tries bar it for an hour for everybody who
    comes by the same node's Gateway;
-   at the home's IPv4 address, and over IPv6 toward the server LAN, one
    TCP port leads to the homelab host, where an sshd of its own answers it
    (physical/gateway.md §4.2 rule 10). Over IPv6 the port is open toward
    every device of that network, each of which can open a port of its own
    already (the next control). The sshd admits the operator's account
    alone, by a public key that a root-owned list on the host names, and
    takes no password
    ([physical/homelab-host.md](physical/homelab-host.md) §8);
-   a port a device on the server LAN maps for itself, through the
    gateway's UPnP or NAT-PMP ([physical/gateway.md](physical/gateway.md)
    §4.2 rule 8), is that device's to open, and it is held to none of
    the controls above. That is accepted under §2.9's trust of the
    server LAN, on the third clause of §4. The actor is this section's;
-   a fork's run receives no secret (§3.1);
-   text an outsider writes on the forge is data to every session
    (framework/dispatch.md §1).

**Both ZeroTier ports pass these controls**: the gateway's, and the one
the homelab host's member maps. ZeroTier authenticates every packet against its sender's identity before
it acts on it, and a sender reaches a network's traffic only as a member
Central has authorized. Each member runs a maintained release: the
gateway's, the one its digest-pinned image carries; the homelab host's,
its distribution's packaged one. What a sender who knows a port gains
is ZeroTier's own surface at that release, the daemon's handling of packets
from an identity it does not know, and nothing more. Weighed as a
finding, that fails the second clause of §4, because the surface is
reachable without the port:

-   anyone can mint an identity for free and send to a member by its
    node id through the roots' relay, and both members' node ids are in
    the public roster;
-   every direct path a member opens already admits its peer's packets
    as replies;
-   a flood costs the daemon one authentication check per packet, and
    the uplink is floodable either way.

Both ports are open to UDP alone, so neither daemon's control API, TCP
on its primary port, is reached from the internet: the gateway's stays
behind the drop, and nothing maps the host's. The gateway's port is
ZeroTier's default, and deliberately so; the homelab host's is its third
port, the one its daemon asks to be mapped (physical/gateway.md §4.2
rule 8).

A port moved to an unusual number quiets a log. It is not a control.

### 2.9 Devices on the home network and the overlay

Grouped by who controls their software:

-   **The server LAN**, the controller's `Default` network: every device
    on it, whatever its software and whoever controls it. **Trusted at
    the network layer**, and the model takes no further account of what
    is on it. The trust includes the inbound ports a device on it maps
    for itself (§2.8).
-   **The container VLAN and the personal overlay members**: hosts whose
    software the operator chose, which are the gateway's own container
    services, the resolvers among them, and the household's devices on
    the overlay. **Trusted at the network layer**: an address one of
    them spoofs, or a reply one of them forges, is accepted. The gateway
    is an exit for the personal overlay members: a device that opens the
    overlay's tunnel reaches the home and the internet through it as a
    home client does, so its parity with sitting on the LAN is literal. The zone policy sees one direction of
    that traffic and not the other. What a member sends into the gateway
    meets no zone policy, the overlay's flow rules being the only policy
    on it. What the gateway forwards to a member's address meets the zone
    policy of the side it comes from: from the internet, replies are
    admitted and a connection the internet opens is dropped; from the
    home, replies are admitted and a connection a home device opens is
    refused; from the cluster VLAN, the allow toward the internet admits
    it ([physical/gateway.md](physical/gateway.md) §2.2, §4.1, which names
    the reading behind each direction and says which drop was tried
    from outside). Nothing is published on the overlay for them.
-   **IoT devices**, on the IoT VLAN, whose firmware the operator does not
    control. **In scope**, as the likeliest compromised host at home.
    Their VLAN reaches the cluster's pool through an enumerated allow
    (cluster/security-audit.md, M2).
-   **The cluster VLAN.** The node on it is the operator's, but what runs
    on it is §2.5's and reachable from §2.8, so it is not trusted at the
    network layer. The cluster's own controls (cluster/architecture.md
    §4.1) answer for it.
-   **The overlay's CI members**, the two the roster declares. **In
    scope**, because an identity can leak where anyone can take it, a
    public Actions log among them. Each is confined by its node address,
    which its holder cannot withhold
    ([physical/gateway.md](physical/gateway.md) §2.3).
-   **kluster-code's CI**, the legacy cluster's preview and deploy
    pipelines, and the ZeroTier Central token it holds as a repository
    secret. **Trusted outright until kluster-code retires**
    (Aetf/kluster-ops#79), an accepted residual by the operator's ruling
    on Aetf/kluster-ops#609, because the legacy cluster is trusted, not
    because the reach is small. Every job that receives the repository's
    secrets joins the overlay with a fresh identity and authorizes it at
    Central with that token. A same-repository pull request's preview is
    such a job, Renovate's among them, and it installs the versions it
    bumps in the job the token is handed to, where the joining action
    also runs its cleanup step from a moving ref (`util/post@main`). What
    those jobs install and run is inside the trust as well. A fork's pull request receives no
    secret and does not join. No roster entry admits such a member and
    no flow rule names it, so it reaches the rules' final `accept`, a
    personal member's reach, the gateway's forwarding to every home
    subnet included for a route it adds itself (physical/gateway.md
    §2.1, §2.2). The token also rewrites the
    network's flow rules and routes, so whoever holds it is held by
    neither. What retires it is a step of kluster-code's retirement
    (Aetf/kluster-ops#79): its workflows disabled or the repository
    archived, and its token deleted at Central, a token staying valid
    until it is. If that token is also `physical`'s `zerotierApiToken`,
    `physical`'s is rotated first, and any earlier rotation of it cuts
    the legacy CI off.

### 2.10 Agent surfaces that call a service here

Agent sessions that call a resource server here through a connector the
operator adds to them: today the rows of `conventions.sso.CONNECTORS`,
which call the memory service
([declarative/workloads.md](declarative/workloads.md) §4). Most run at
their vendor and hold the connector's client secret and tokens there.
Antigravity's CLI runs on the operator's machines and holds them in its
own configuration file there (credentials.md §3). **In scope as
steerable, as a workstation session is (§2.3), and bounded by what a
token reaches**: they read the web, as sessions do, and write the same
notes. The vendor itself is a platform (§2.6).

-   **What one reaches** is the whole of the notes' directory on the NAS
    (`kluster.components.apps.memhub.NOTES`), to read, to write and to
    delete: the rules every surface loads first, the memories and their
    index, and the notes other agents keep there. The index and the
    rules' own file are the two it cannot delete, and it can empty both
    by a write. It reaches nothing else of the NAS or of the
    installation.
-   **Who may hold a token.** A connector's first tokens take an
    authorization at the portal, in a browser signed in with two factors
    to an account in the group `memory-users`, which the portal's users
    file gives to the operator's account alone
    (the steps are [operations.md](operations.md) §10.3). That is the
    only time the group is read. A refresh reads neither the group nor the
    password, so an account taken out of the group or given a new
    password keeps every grant it made. It does read whether the account
    is there: a grant of one that is disabled or deleted is refused, and
    works again once the account is back (`RefreshTokenGrantHandler` in
    `authelia.com/provider/oauth2` v0.3.2, which Authelia v4.39.28 builds
    against, and `handleOAuth2TokenHydration` in Authelia's
    `internal/handlers/handler_oauth2_token.go`). The client secret starts
    nothing without that authorization (credentials.md §3).
-   **How long one works.** The memory service checks an access token by
    the portal's published keys and does not ask the portal, so nothing
    short of replacing the portal's signing key ends one before it
    expires (`CONNECTOR_ACCESS_TOKEN` in
    `kluster.components.apps.authelia`). A refresh token is replaced at
    each use, and one left unused for `CONNECTOR_REFRESH_TOKEN` expires.
    So a surface in use is never asked to sign in again.
-   **How one is cut off.** Its client secret is drawn again and pasted
    nowhere
    (`credentials derived connector-secrets generate --only <connector>`),
    or its row is deleted, and `apps` is applied. From then on the portal
    refuses its refresh token, and an access token already issued works
    until it expires. The portal keeps the grant until it has gone unused
    for `CONNECTOR_REFRESH_TOKEN`. In that time it works again, with no
    sign-in, once the portal has the old secret's digest back, and a row
    put back under its name brings its digest back with it (operations.md
    §10.3). So a surface cut off because another may hold its secret has
    the secret drawn again before its row is deleted. A secret drawn
    again and pasted into the surface is the rotation, under which its
    refresh token goes on working. Nothing done to the account ends a
    connector's grant. A disabled account holds its connectors off for as
    long as it is disabled.
-   **What is left of a write or a deletion.** A note written through the service names
    in `source` the connector whose token wrote it, whatever the caller
    sent; a file with no front matter, the rules' among them, names none.
    The service logs each write with the connector, the path and the hash
    written, and each deletion with the hash the note had, and the log is
    kept for `kluster.components.monitoring.logs.RETENTION`. Of a deletion
    that line is all that is left. Neither the service nor the NAS keeps
    a note that was replaced or deleted, and syncthing carries the change
    to the operator's devices. A surface that asks before a
    destructive call can ask before each, since the tools say that they
    are (`destructiveHint`). A note is data to whoever reads it.

### 2.11 The neighboring project's CI jobs

The jobs of the operator's neighboring project, which run on the worker,
in the runners of `kluster.components.apps.runners`. **Trusted, as an
application of the operator's own is, and not as a tenant held apart.**

-   **What that rests on is who can start a job**: whoever may write to
    that repository, and nobody else. It is private, and its settings run
    no workflow of a fork. Today that is every account with write access
    to it, and its dependency bot. A job runs the branch and what the
    branch names, its dependencies and its actions among them, which that
    project answers for.
    **The trust is read again where the repository becomes public, or runs
    a fork's workflow.**
-   **What it accepts**: a job that breaks out of its pod reaches every
    claim on the worker, and the NAS export, which the host gives the
    worker read-write. A job is root in a user namespace of its own, with
    the capabilities that `podman` needs there, so what it would break
    through is the kernel's.
-   **What it reaches of the kernel** is what those capabilities open, the
    larger part, with mounts, namespaces and the packet filter in it, and
    then each call that the runtime's default seccomp profile closes and the
    runners' own admits (declarative/physical.md §2). Today those are
    `pivot_root`, the key service, the placement of memory, `personality`,
    calls too new for the default's list, and what asks a capability on the
    node, such as loading a module, which the kernel refuses a job by
    itself. None of the first four leads out of the pod: they act on the
    job's own mounts, on the keys of users that no other pod has, and on the
    memory and the form of its own processes. **What stays closed is what
    could lead out**, `io_uring` and the kernel's cryptography by socket
    first, since containers were broken out of through their faults, and no
    job uses them.
-   **What stands between a job and the rest** is what holds any
    application: its pod is in a user namespace, reaches no private address
    outside the cluster and no node's listeners (declarative/workloads.md
    §1), holds no token of the cluster's API, and mounts nothing but its
    own scratch. It never holds the token that registered it: the controller
    hands its runner a configuration that is good for one job.

## 3. What is defended

-   **The merge boundary**, in two halves:
    -   *a pull request from a fork runs with no secret* (§3.1);
    -   *a ref reaches `main` only at a head that the operator or the
        unattended route has passed*: the forge holds that the required
        checks are green, and the dispatch protocol alone holds the rest
        (§3.2).

    The boundary exists to hold whoever cannot write to this repository.
    It holds none of its writers, who are trusted (§2), and what the
    second half leaves to an actor whose token merges is accepted (§3.2).
-   **The network boundary.** Every service reachable from the internet or
    from the IoT VLAN authenticates before it acts, or is contained, and
    every one runs a release that is kept current.
-   **Recovery.** Mistakes, and the loss of a platform, are answered by
    what can be restored: off-platform backups that no automation key can
    delete, versioned state, and the kit.

**One gap in the network boundary is accepted: a resolver in first
run.** From a resolver machine's first start with no configuration
file to the `dns` run that sets it up
([declarative/dns.md](declarative/dns.md) §3), the instance answers no
DNS and serves an unauthenticated setup wizard on port 3000, and its
port 80 opens once it is set up. IoT devices and the cluster VLAN
(§2.9) reach the container VLAN's ports 3000 and 80 throughout, each
by its own path: IoT devices through the zone matrix's LAN-to-LAN
accept, whose IoT drop is a later phase
([physical/gateway.md](physical/gateway.md) §4.3), and the cluster
VLAN through census rule 3 of physical/gateway.md §4.2, which allows
it every protocol to the internal zone. Whoever calls
the wizard's `configure` first holds that resolver until the instance
is reset, and the stack's run then fails on its login rather than
writing anything, so a claim does not pass unnoticed. It fails the
third clause of §4: the window comes only with a rebuild or a reset, is
attended by the operator and lasts minutes, while closing it takes zone
policies dropping each of the two to the resolvers' setup port, ahead of
the accept and of rule 3 respectively, in two families, guarding this
window alone.

The first half of the merge boundary holds (§3.1). Of the second half the
forge enforces the required checks alone, and that is accepted (§3.2).
The workstation is outside the boundary by construction (§3.3).

### 3.1 The first half: what a pull request's runs hold

**A pull request from a fork runs with no secret.** Every workflow here that
a pull request starts is on `pull_request` and none on
`pull_request_target`, and on that event GitHub gives a fork's run no secret
and a `GITHUB_TOKEN` that only reads. The checks read no secret, so they run
for a fork as well. The previews and the unattended route's proof need the
Environments' secrets, and the route refuses a fork's pull request by name
(framework/ci.md §3).

**A branch of this repository is its writers', who are trusted (§2).** The
rest of this section says what its runs hold, because whoever places a
credential reads it here. None of it is a control that the model asks for:

> A ref that has not merged runs, in a preview or in any workflow it
> adds, with the configuration secrets of `dns`, `k8s-base` and `apps`,
> the `dns` overlay membership, read and write access to every stack's
> state, and through the cluster those secrets open, read and write of
> the operations repository's issues, Actions write on `kluster` and the
> token the neighboring project's runners are registered with (§4);
> `physical`'s credentials, and the operator stacks', never reach it.

That is so for `physical` on the assumption stated below, and while the
cluster holds no token that can administer this repository, as a classic
one of the account can: such a token can lift the rule that keeps
`physical`'s Environments to protected branches (§3.2). `physical`'s
partition is as built, and where a new credential of the cluster may be
placed is framework/ci.md §3's rule.
`physical`'s configuration is under a passphrase of its own, which only
`physical-plan` and `physical` receive. Those Environments take protected
branches only, so a job of a pull request or of a branch push that names
either is refused before any step of it runs: GitHub documents this, and
the move's first contact observed it on 2026-11-21, when run 44945065946, a branch push whose one job names
`physical-plan`, failed with no step run
([Aetf/kluster-ops#487](https://github.com/Aetf/kluster-ops/issues/487#issuecomment-7068601533);
[framework/github.md](framework/github.md) §1, framework/ci.md §3).
`Pulumi.physical.yaml` is under that passphrase (Aetf/kluster-ops#487).
The move comes before `physical`'s first `up`, because the backend keeps
every checkpoint written before it in rows those runs read. Git history
keeps the ciphertexts `physical`'s configuration held under the stack
passphrase (credentials.md §1 rule 6), and the generation of the stack
passphrase they are under is in no Environment: every stack the stack
passphrase encrypts is on a later generation (`credentials derived
pulumi-passphrase re-encrypt`), and that later one is what the
Environments hold (`credentials derived sync --only pulumi-passphrase`,
credentials.md §4.2). A pull request's runs hold only a generation that
opens none of those ciphertexts, so `physical`'s credentials stay out of
them on the assumption that the earlier generation has not leaked. A leak of it
is credentials.md §4.2's leaked passphrase, and every config secret it
held is issued again.

`dns`, `k8s-base` and `apps` share the stack passphrase: their
Environments take any branch for the previews, so whatever reaches one
reaches all three, and a passphrase apiece would hold nobody out of
anything. Their configuration secrets include the cluster's kubeconfig,
once `credentials derived sync --only kubeconfig` has copied it into
`k8s-base` and `apps` (credentials.md §3), and with it whatever the
cluster holds: the alerts App's key among it, whose token reads and
writes the operations repository's issues, the trigger App's, whose
token holds Actions write on `kluster` (§2.7), and the runners'
registration token, each an accepted finding (§4).

Pull requests keep their previews: for `dns`, `k8s-base` and `apps` a
preview is the only rendered diff anyone reads before the change applies,
and the unattended route's zero-diff proof is a preview too
(framework/ci.md §3). The state access cannot be narrowed: the backend
creates its table on every open, so no role it accepts can only read
([physical/state-backend.md](physical/state-backend.md) §2). A rewrite of
`physical`'s state that an `up` would answer with a resource step shows in
`plan-physical` ahead of its reviewer gate; one it would answer with a
state-only write is overwritten inside `plan-physical` with what the
program declares, unreviewed, as a rewrite of another stack's is acted on
by that stack's next `up`. That state-only apply can change no resource
(framework/ci.md §3).

The mark of what is live can be forged from the same place, which the
state access outweighs. The newest deployment of this repository says
which commit every stack holds, and the merge chain skips what has not
changed since (framework/ci.md §3). No pull request's job enters the
Environment `deployed`, but a branch's workflow can grant its own token
`deployments: write` and record a deployment under that name through the
API. A push to `main` would then skip a stack that is behind it, until
the weekly drift check plans the difference.

### 3.2 The second half: who can merge

**The forge does not enforce who merges, and that is accepted.** `main`
requires `checks` and `changes` on an up-to-date branch, for
administrators too, and sets no review, no restriction on who updates it,
and no ruleset (framework/github.md §3). Merging a pull request needs
only Contents write, and a pull request that changes a workflow file
needs the `workflows` permission as well, which Renovate holds and
neither a workflow's token nor the dispatch App does. So any token that
carries Contents write merges a pull request once its required checks are
green, within that limit:

-   **the operator's account, and every session acting as it**: a pull
    request lands through `dispatch merge` by the protocol's rule
    (framework/dispatch.md §2.2), which a steered session does not keep,
    and the permission rule that denies `gh pr merge` holds that one
    command, not a merge made through `gh api` or `dispatch merge`;
-   **the dispatch App**, whose token the regeneration workflow
    (`sdk-regenerate.yml`) persists in the checkout where it then
    regenerates the SDKs of a Renovate branch, resolves and installs the
    branch's dependencies and runs the gate's static checks, so a poisoned
    release among the provider plugins, the packages and the tools those
    steps run holds a token that merges any green pull request that changes
    no workflow file. The job does not run the suite, so no image that the
    suite runs holds it;
-   **a workflow token that carries Contents write while a branch's code
    runs**, as `noop-automerge.yml` grants every job, the zero-diff
    proofs among them, which install the branch's dependencies and preview
    its stacks. A branch that
    adds or edits a workflow can raise its own token the same way, and
    since no token without the `workflows` permission merges a pull
    request that changes a workflow file, such a branch merges other pull
    requests, not itself.

Renovate's App holds the same and is trusted (§2.4); the configuration on
`kluster`'s `main` leaves merging to CI (`renovate.json5`). **Accepted**,
by the operator's ruling on the third clause of §4, worded:

> Any token with Contents write merges a pull request whose required
> checks are green and, unless it also holds the `workflows` permission,
> that changes no workflow file: the account and every session acting as
> it, the dispatch App, whose token a poisoned release holds while the
> regeneration workflow runs it, and a workflow token that carries
> Contents write while a branch's code runs. Beyond the required checks,
> the second half of the merge boundary is held by the dispatch protocol
> alone.

What bounds it, for a token that is not the account's:

-   the required checks, on a branch that holds the tip of `main`. They
    run the head's own code, so they stop a change that is broken and not
    one written to pass them;
-   a token without the `workflows` permission merges no change to a
    workflow file;
-   a resource step of `physical` waits for its approval. What merges runs
    with the credentials of `physical` in the plan all the same, and `dns`,
    `k8s-base` and `apps` apply it with nobody asked;
-   ahead of the merge, a poisoned release is held by its pin and its age
    (§2.5).

**None of these holds a session**, which acts as the account: a workflow
it pushes can post both required checks on any head
([rfc-005](rfc/rfc-005-threat-model.md) §5.2), it changes workflow files,
and the approval is the account's to give. What holds a session is its
instructions and the harness's permission rules (§2.3).

Closing it takes a required check that `main` accepts from one App alone,
whose key no unmerged ref's run reads. That is an App made in the
console, its key in the register and in an Environment of its own, the
unattended route's merge moved into a job of `main`'s, and one step more
in every merge. What it would hold out is little: a poisoned release that
outlasted its age, which §2.5 accepts already, and a session off the
workstation. A session on the workstation would hold that App's key as it
holds the account. The unattended route's own residual, below, would stay
as it is. [rfc-005](rfc/rfc-005-threat-model.md) §5.2 weighs the check
with the other options.

**No classic token of the account is sealed into the cluster, since it
would merge here and do more.** Whatever opens the cluster holds what is
sealed there, an unmerged ref's run among them (§3.1). A classic token of
the scope `repo` writes every repository of the account, this one too, and
nothing above bounds it: by GitHub's documents it
[approves a waiting deployment](https://docs.github.com/en/rest/actions/workflow-runs#review-pending-deployments-for-a-workflow-run),
one of `physical` among them, and
[changes an Environment](https://docs.github.com/en/rest/deployments/environments#create-or-update-an-environment),
the rule that keeps `physical`'s passphrase from an unmerged ref among its
settings (§3.1). A fine-grained token that administers this repository does
the second as well. The one that the neighboring project's runners are
registered with is confined to that project's repository (credentials.md
§3).

**Two routes merge with nobody present, and both stay**: the
dispatcher's `dispatch merge` and `dispatch land`, which wait for the
required checks themselves and move `main` only to a head they built
from the reviewed commits, where a pull request below the top of a train
lands on the top's checks and has none of its own
(framework/dispatch.md §2.1), and the unattended route,
which merges a Renovate bump behind its allow-list and its zero-diff
proof with nobody reading it (framework/ci.md §3).

**A ready record is another session's word.** `dispatch land` lands
what every session queued, and closes it out, by the ready record on the
issue, or on a bump's pull request itself (framework/dispatch.md §2.1). Any
session of the account can write that comment, in another's name too, and
the review it stands on, and it can put the label on. The lander compares
the change with the record and does not judge it. Accepted, by the
operator:

> A session that may not move `main` can have another session move it, by a
> review and a ready record that it writes itself. From `main` the change
> runs with the credentials of `physical` in the plan, and `dns`, `k8s-base`
> and `apps` apply it with nobody asked. What stands between is the required
> checks, a red preview that the record does not name, and, for a resource
> step of `physical`, its approval.

It fails the second clause of §4. The session acts as the account, which
moves `main` by itself once the checks are green, so what the queue changes
is that a session need not break its instructions to have a change land. The
operator's word in a record can be forged as it can be anywhere (§2.3), and
it licenses the previews that the record names and nothing else.

**The unattended route has a residual of its own**, accepted with the
route:

> The unattended route merges, with nobody reading it, every head its
> admission takes, so whatever can push such a head reaches `main` by
> it: the account and every session acting as it, and whatever reads the
> dispatch App's key.

Renovate's own bumps are what the route exists for, and what they carry
is §2.5's. The route's admission is that residual's bound
(framework/ci.md §3). A workflow token is not among its actors: a run
that its push or its pull request causes waits for someone with write
access to approve it, so no proof runs on a head it pushed.

### 3.3 The workstation: code a session runs

**Unmerged code runs on the workstation with every credential it
holds.** Every local session, and every process it starts, runs as the
operator's user, which reads `.credentials/` and the desktop secret store
(§2.3). Ordinary session work runs releases nobody has read, before any
merge:

-   the gate, run on a branch that moves a pin, as when a reviewer holds a
    dependency bump;
-   a builder's own `uv lock --upgrade-package` or `uv add`;
-   `mise install` after an edit to `mise.toml`.

What holds a poisoned release there is its age, and the age holds at
resolution: uv's `exclude-newer` holds every `uv lock`, whoever runs it,
a session, CI or Renovate's lock-file maintenance, so a Python release
younger than the span enters the lock only where the operator admits it
by name. A pin a person or a session moves by hand in `mise.toml`,
`Pulumi.yaml` or `versions/` waits for nothing. An image waits for nothing either,
whoever moved its pin: the gate runs the images the suite pulls
(`tests/pinned_image.py`) wherever podman is on `PATH`, some of them as
files copied out of the image and run as the operator's user. Accepted,
worded:

> A session that runs a branch's dependencies runs them with every
> credential the workstation holds, the seeds among them where the secret
> store keeps the kit's password; a poisoned release is held there by its
> age, where it has one, and a pin a person or a session moves by hand has
> none.

The hole it leaves, a compromise that outlasts the age, is the one §2.5
already accepts.

## 4. The test

A security finding is worth fixing when it passes all three clauses:

1.  **an in-scope actor can reach it**, by a way other than a run of a
    branch of this repository, which is no finding (§2);
2.  **reaching it gives that actor something it does not already hold by
    a path the model accepts;**
3.  **the fix costs less than what it protects**, counting the cost to
    build, the cost to keep, and the operator's time.

A finding that fails the test is recorded as accepted, naming the actor
it answers to and the clause it fails. A finding whose only actor is a
targeted adversary fails the first clause. A disputed third clause is
the operator's ruling, not a thread. Reviewers hold every security
finding to the test ([framework/dispatch.md](framework/dispatch.md) §3).

The second clause is the one most easily skipped: a lock on a door
protects nothing from an actor already in the room. The ZeroTier Central
token is a configuration secret of the `physical` stack (credentials.md
§3), and it writes the overlay's flow rules, so no flow rule constrains
whatever opens that configuration, nor whatever holds the Central token
kluster-code's CI keeps (§2.9). The flow rules are worth what they do
against an actor who holds an overlay identity and nothing else, and
against that actor they are the whole defense.

The spend quota is the same shape. The `physical` key, which writes it,
can raise or remove it (credentials.md §3), so no quota constrains
whatever holds that key: code a run of `physical` executes (§2.5), or a
session that opens its configuration (§2.3). The quota is worth what it
does against a mistake made through the stack (§2.2), a shape outside
the envelope refused at creation, and against that it is the only
control that refuses rather than reports. **That a holder of the key can
spend past the envelope is accepted** by the operator's ruling on the
third clause: closing it moves the guardrails into a stack of their own,
applied as a principal that holds the tenancy, kept for this alone. What
still notices sits outside the key. The budget's alerts go to mailboxes
the key does not hold, so a cap raised by mistake arrives there as
spend; a holder that also rewrites the alert rules, which the same grant
allows, is answered by the account's bill. The key's one other hold on
the tenancy, the compute capacity report, reads what room OCI has and
changes nothing.

**That an unmerged ref's run reads and writes the operations
repository's issues is accepted**, and it fails the first clause, since the
way to it is a run of a branch of this repository (§2). By the operator's
ruling it fails the third clause as well. The
alerts App's key is sealed into the cluster and is a repository secret
of `kluster` (credentials.md §3). Whatever the cluster holds, such a run
holds too (§3.1), and a same-repository run reads the repository
secret, so either way it can mint that App's token: Issues read and
write on that repository alone, which reaches its issues, their comments and their labels, the ledger
(framework/dispatch.md §4), and nothing else. The ledger's issues and
labels are not sensitive data, so keeping the key out of the cluster
would protect nothing worth what it costs: a relay or a poller outside
the cluster for every alert's issue, and the repository secret gives
such a run nothing the sealed copy does not. Two facts are on record
with it. The token can edit an issue or a comment the operator's
account wrote, and GitHub keeps each edit and its author in that
item's history. Everything the App itself writes is
authored by `kluster-alerts[bot]`, so the dispatch protocol reads it as
data (framework/dispatch.md §1).

**That an unmerged ref's run holds the trigger App's token is accepted**,
on the first clause as the one above is, and by the operator's ruling on
the third. The trigger App's key is
sealed for the cluster (credentials.md §3), and a run that opens the
cluster opens its ciphertext (§2.7), so such a run can mint that token,
Actions write on `kluster` (§2.7). A run that adds a workflow holds that
write already, through its own token, so what the key adds reaches code a
preview executes (§2.5) and a push that writes no workflow file. What
keeping the key out would protect is the running and the record of
`kluster`'s CI, not its code or its secrets: the token pushes nothing and
approves no deployment, so a run it starts or re-runs is of a commit the
repository already holds, and it enters an Environment by that
Environment's own rules. The operator puts timed work in the cluster
wherever it can run there, and a clock there that starts the drift check
needs this key. Keeping the key out would cost a relay outside the
cluster to hold it, or the drift check's clock outside the cluster and a
watcher of that clock inside it. No arrangement of the key inside the
cluster narrows the reach.

**That whatever opens the cluster reads the token the neighboring
project's runners are registered with is accepted**, by the operator's
ruling. The token is a sealed value of this repository, as every other
credential of the cluster is, and an unmerged ref's run opens it with the
rest (§3.1). For such a run it fails the first clause (§2), and the ruling
answers to whatever else opens the cluster. It is a fine-grained token, confined to that project's
repository, where its holder changes the settings, the rules and who has
access, and can delete the repository (credentials.md §3). The acceptance is
of that reach and of no other: it covers neither a classic token nor one
that can administer this repository (§3.2).

**That the portal's session is handed to every application of its zone is as
intended, and accepted** by the operator's ruling: one cookie for the whole
zone is what makes one sign-in serve every name. It answers to the code the
installation runs (§2.5), and for a name that a device at home answers to
§2.9, and it fails the third clause. The browser of whoever is signed in
sends the session to each name, gated or not (declarative/dns.md §5), and
until it ends it opens all that the person's account opens at the portal. A
route takes the cookies of a request off all together, an application's own
among them, and taking the session alone out would put a proxy between the
Gateways and the portal, on which every gated name would rest.

The kube-apiserver's public port fails the second clause. Every
application namespace's egress block denies its pods the API's port at a
node's identity, the path a call to `kubernetes.default` takes
(declarative/workloads.md §1). The balancer publishes the same port at
its public IPv4, which the block names no part of, and a pod reaches it
there as anyone on the internet does (§2.8). **That an application pod
reaches the API at the balancer is accepted.** The port authenticates
before it acts, so what a pod gains there is what the roles bound to the
account whose token it carries grant, as they would grant anyone on the
internet holding that token, and a pod whose account holds no role reads none of the
cluster's objects. A deny of that address would be no simple
configuration change: the address is not reserved, so a rule naming it
goes stale when the balancer is replaced.

**That the public deploy log holds the home's delegated IPv6 prefix is
accepted** by the operator's
ruling, and it answers to anyone on the internet (§2.8). The repository
is public, so the logs of its runs are. A run of `physical` prints it as
the `delegated_prefix` stack output, and a run that reads a new prefix
off the gateway prints the old and the new in its diff. Whoever reads
the log learns which prefix the home's networks are numbered from, and
with the declared MAC addresses in the repository can compute the
modified EUI-64 addresses of the home machines on its /64s. That fails
the second clause: the prefix is no credential and opens nothing, and no
control here rests on being unknown (§1). The control is the gateway's
firewall.
A connection the internet opens toward a home network meets a drop
there, in IPv6 as in IPv4: the end of the controller's predefined
policies, which admit replies alone. That is read off the rules the
gateway holds ([physical/gateway.md](physical/gateway.md) §4.1). What
goes round the drop is the worker's peer port, the home site's front and
the ssh of a host the internet reaches, which census rows declare
(physical/gateway.md §4.2 rules 5, 9 and 10, and rule 6 for the peer port
in IPv4 once it is declared), and what a device
on the server LAN opens for itself: the accepts of the gateway's
port-mapping daemon stand ahead of the drop, each for one address and port of the device that asked, as many as it
asks for, its global IPv6 address included (§2.8). What is open at the
gateway's own addresses is in §2.8 as well. Keeping the prefix out of
the log would take more than marking the output secret: the read of the
prefix and its refusals, some of which quote the lease, would have to be
masked as well.

**That a pod on the worker reaches the gateway's own listeners at its WAN
address is accepted** by the operator's ruling on the third clause, and it
answers to code the installation runs and did not write (§2.5), reached
from the internet (§2.8). The application base denies a pod the gateway's
private addresses, and `deny-home-delegated-prefix` denies its addresses
in the live delegated prefix tracked in
`CiliumCIDRGroup/home-delegated-prefix`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §2). The WAN
address is in neither, and the controller's predefined policy admits the
cluster VLAN to every service the gateway answers on
(physical/gateway.md §4.1). Most of them ask for a sign-in before they
act, or end the connection. What the others give a pod, by their sockets
and one small request to each on 2026-12-23, the last item by its sockets
alone:

-   the resolver answers any query, by no policy of the cluster's, the
    site's own names included;
-   the ports a UniFi device announces itself to take the announcement,
    and nothing is adopted without the operator;
-   the speed tests let it load the gateway;
-   the guest portal shows the page a guest has not signed in on;
-   the system log takes lines it forges, and device discovery, multicast
    DNS and DHCP take its packets.

None of them was seen to change the gateway or to hand out a secret. The
port-mapping daemon, which would open a port to the internet, is no part
of this acceptance. The server LAN's bridge is its one listening
interface: it answered the server LAN, and took nothing from the worker at
the WAN address, read over IPv4 on 2026-12-23 and over IPv6 on 2026-12-26.

Closing this would take a rule that names the WAN address, which the ISP
assigns and no run reads, so it would go stale unseen; or a policy of this
repository's own on the pair from the cluster VLAN to the gateway, which
the worker's BGP session rests on.

**That public names state the home's IPv4 address and the global IPv6
addresses of the worker and of each host the internet reaches by ssh is
accepted** by the operator's ruling, and it answers to anyone on the internet (§2.8).
The names are the hosts `kluster-ddns` maintains (`worker.wan.ucw.phd` and
`homelab.h.ucw.phd` today, with `home.front.unlimited-code.works`
aliasing `worker.wan.ucw.phd`; [declarative/dns.md](declarative/dns.md) §2). It fails the second clause
as the log's copy does: neither address is a credential, what they open is
what the gateway's firewall admits, and the uplink can be flooded without
the name. The name gives away roughly where the home is, which every
server the home contacts learns too.

**That the token which keeps the home's public `A` and `AAAA` records can
take over the names on the front is accepted** by the operator's ruling.
Its holder can point them at a machine of their own, be issued certificates
for them, and read the passwords sent there ([credentials.md](credentials.md)
§3). It is in `physical`'s configuration and in a root-`0600` file under
`/data/custom/ddns/` on the gateway, outside the network controller's
database and its autobackups. Whoever opens the configuration, or a root
shell on the gateway, reads the gateway's ACME token there as well, which
edits the primary zone. So it fails the second clause.

**That a key to splitpro's API works from the internet without the portal is
accepted** by the operator's ruling on the third clause. It answers to anyone
on the internet who holds one (§2.8): whoever a member's key leaks to, and a
member whom splitpro's policy no longer admits, with an account that is
disabled or deleted, or left in none of the client's groups (`admins`,
`users` and `splitpro-users` today). The members make the keys themselves,
once signed in, and one made with no expiry works until it is deleted. Its
holder reads the member's expenses, balances and groups, and their friends'
names and mail addresses, adds expenses, and changes any that the member takes
part in. It deletes nothing, does not reach the account and opens nothing
beside splitpro. Closing it is a filter on the application's route that takes
the keys' headers off, and it would cost the members the one way their own
tools have to an expense. What ends a person's keys is operations.md §10.3.

**That a key on the operator's phone opens the workstation's account from
the internet is accepted** by the operator's ruling, and it answers to the
operator's own devices (§2.1). The key reaches what the workstation holds,
sudo's shared authentication and `.credentials/` included. The phone drove
an agent with that authority from home already; what is added is that the
key alone holds the door from anywhere.

**That nothing reports a release of OpenSSH left pending on the homelab host
is accepted**, on the third clause. The host is upgraded by hand every few
weeks. A reminder about an ordinary release protects little, and for a flaw
that is already being used a reminder that comes days later is late.
