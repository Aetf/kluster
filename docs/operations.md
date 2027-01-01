# Day-2 Operations

Who and what keeps the system current and its recovery paths proven:
the update-ownership matrix (§1); the runbooks for an upgrade, a node's
replacement or resize, a rebuild and a restore (§2 and §3); the drill
program with its trigger machinery, and the alert contract (§4); the
index of every alert's playbook (§5); and the cluster's own playbooks,
by area (from §6 on). Sits at the docs root like
[credentials.md](credentials.md) — day-2 crosses every layer boundary.
A runbook gives its title, its trigger and its gist, and then its steps
where it has them; one that another document owns is a pointer to it.
The repository's own commands in them are the console scripts of
`src/kluster/scripts/`, and `drill rebuild` runs the steps of §3.5.

## 1. Update ownership matrix

**Rule: a pin without a PR-opener is drift.** Every pinned artifact
maps to a renovate (or equivalent) opener and a named apply path;
this matrix is the census. "Reviewed" means a human merges after
reading the preview; nothing on this table automerges unless the row
says so.

**Which rows can be applied today.** The `physical` stack carries the
Talos and Kubernetes pins, the Image Factory schematic and the nspawn rootfs
references, so those rows apply through a deploy of that stack. The
node-by-node Talos upgrade that follows the apply is run by hand, and no
task wraps it. `upgrade-k8s`, which comes before the apply of a moved
Kubernetes pin, runs in the deploy chain on `up-physical`'s approval
(the Kubernetes version row, §2.9). The state-backend pins apply through
a run of the `state-backend` stack, `operator-stack state-backend up --issue N`.
The rows whose apply path is the CI chain apply through a merge, as far
as a stack's program reads their pin: the Cilium and k8s-base charts,
the definitions `k8s-base` applies from files and the images of the
platform through the apply of `k8s-base`. **A pin no wired component reads waits
for its application to land in `apps`** — an application's image, until
the land that wires the component reading it (cluster/migration.md §2). The UDM
firmware row waits on nothing, a person at the console being its apply
path, the row of
renovate's `toolchain` and `mise release` groups on nothing either, its
merge being its apply path, the row of the suite's emulator on nothing
for the same reason, and the gateway's dash row on nothing: its
pin is an edit to `mise.toml`, and the declared base that moves with it
reaches the device through a deploy of the `physical` stack.

The deploy-failure alert is built: the `alert` job `deploy.yml` ends in
writes an issue on the merge whose chain fails (ci.md §3). The
noop-automerge workflow is built, and it merges a bump only when every
path the bump changes is on its allow-list — `uv.lock`, and renovate's bump of `Pulumi.yaml`'s
`packages:` block with the `sdks/` it regenerates (ci.md §3) — and its
preview of `dns`, `k8s-base` and `apps` is proven empty. A bump that
also edits `pyproject.toml`, a workflow file, `mise.toml` or an image's
`.conf` waits for a human outright, and one whose preview finds a diff
is reviewed like any other pull request.

**A release CI executes waits out a week; one the cluster only pulls
does not.** Renovate proposes a release on a route whose release CI
executes with credentials in reach only once it is seven days old,
unless it is a security fix of a Python package (below), and proposes
one on a route whose artifact the cluster only pulls as soon as it is
published. Today the first class is the GitHub Actions and
their runner images, the Python dependencies, the tools `mise.toml`
and `mise.ci.toml` pin, other than the gateway's dash, which no route
moves, the ZeroTier release the CI member installs, the Pulumi providers and the bridged
providers with their bridge, and the releases a self-built image's
`.conf` pins for its recipe to fetch, other than a release read off the
upstream image it is built over, as `topolvm`'s is in the cluster-images
row below. The Talos row
and the state-backend age move with a tool CI runs, so they wait as
well. The second class is the container images and the Helm charts. The
Gateway API definitions, a `versions:manifest-` pin, reach the cluster
the way a chart does, and wait all the same: the exemption is one rule
keyed by data source alone, a test holds it to that shape, and it does
not name that pin's source.
uv resolves under the same age whatever it picks itself: renovate's
lock file maintenance, and the libraries a bump pulls in. mise does the
same for what it solves itself, a `conda` pin's entry in `mise.lock`: the
build of the pinned version and the builds of the packages it unpacks,
each a file the `conda-forge` channel serves under a name of its own,
which renovate never sees. The criterion and its reason are
`renovate.json5`'s top-level `minimumReleaseAge`. `pyproject.toml`'s
`exclude-newer` repeats the age for uv and `mise.toml`'s
`minimum_release_age` for mise, and a test holds all three. mise reads a
build's age from the time the build wrote into its record in the
channel's index, and counts a record that carries no time as old enough.
The mise the workflows pin holds its solve to the setting. An older one
can solve under no age, as 2026.10.5 does, so `mise.toml` sets a floor,
`min_version`, below which mise refuses to run (the tools row). A data
source that reports no publication time cannot be aged, so renovate
holds its releases on the dependency dashboard until a person ticks them
there. Two such sources feed waiting rows: the ZeroTier `deb` index and
the runner labels.

**A major release waits on the dependency dashboard until a person ticks
it there, other than a security fix and a release of the state backend's
Fedora CoreOS.** A Fedora CoreOS major opens its pull request when it is
a week old, as a minor does: Zincati takes the running box onto the new
major by itself, so an approval would hold back only what the next launch
boots (the state-backend row below).

**A major is taken by default.** That nothing here needs what it brings is
no reason to leave it, and neither is a pinned line that has fixes for years
yet. One that waits for something else is left until that is there. One that
cannot be taken is kept off the page by a bound in `renovate.json5`, an
`allowedVersions` or a rule that turns the update off, which says what is in
the way. The other bounds there hold a pin to what it follows, as `kubectl`
follows the cluster's minor.

**The patches of what answers the internet are offered, whatever newer minor
is out.** The global block of `renovate.json5` drops a patch release, and
there a security fix is mostly one; and of the updates that are no major,
renovate otherwise proposes the newest alone. What answers is the image of
each container behind a route or a raw port on its internet side, gated or
not; Cilium's chart, whose Envoy answers every route; the stack chart, which
installs Grafana, whose image counts by itself while it has a pin of its own;
Talos and Kubernetes, whose APIs answer at the balancer; and the state
backend's pooler. Package rules name them, and
`tests/test_renovate_config.py` reads the images off what the programs
declare, and is red while the patches of one are not offered so. Such a
patch opens on a branch of its own group's patches,
`renovate/patch-<group>`, and waits for none of the group's minors. Renovate
does not say which patch is a security fix; its release notes do. So the open
pull requests on `renovate/patch-` branches are read at the monthly reading
too, and one that holds a fix is landed ahead of the rest.

**A security fix of a Python package opens a pull request of its own at
once, whatever the size of its release, as far as uv locks it.** It is
the release GitHub's alert names as fixed. GitHub raises none on an
action referenced by its commit, as every action here is, and renovate
reads none for an image, a chart or a tool. The fix joins no group and
waits for no window and no release age. One that moves `uv.lock` alone
merges by itself once noop-automerge has proven its previews empty. Any
other waits for a person, who also moves by hand whatever else a test
holds to the package's release.

uv refuses a release younger than the week above, and one that another
locked package's requirement excludes. A fix it refuses opens no pull
request where it moves `uv.lock` alone; the dependency dashboard lists it
under "Other Branches". Where it moves another file too, the requirement
or an image's `.conf`, its pull request opens without the lock, with
`renovate/artifacts` red, and is not merged so. The operator can admit a
young release by name: a pull request adds
`<package> = "<a time just after its upload>"` to `[tool.uv]`'s
`exclude-newer-package` in `pyproject.toml`, and runs
`uv lock --upgrade-package <package>==<release>`. The entry goes once the
release is a week old, since it keeps every later one out.

**The dependency dashboard is read once a month, by whoever reviews the
pull request of the self-built images' bases**, whose review says what the
reading found. [The page](https://github.com/Aetf/kluster/issues/300) is
the one place that lists every failed lookup and every update that waits
in this repository. Everything above its list of detected dependencies is
read, other than the pull requests it lists as "Open" that are on no
`renovate/patch-` branch, and after it the bounds of `renovate.json5` and the page of `homelab-containers`:

-   **A lookup that failed**, which a warning below the lists of updates
    names, and "Repository Problems" at the top repeats. Tick the box at
    the foot of the page that runs renovate again, and read the page after
    that run. Most failures are a registry that did not answer, and are
    gone by then. A pin whose lookup still fails is offered nothing, and is
    an issue in `kluster-ops`. `Could not determine new digest for update`
    about `fedora-coreos` is no fault (`renovate.json5`, the data source
    `fedora-coreos-stable`).
-   **An update that waits for a tick**, under "Pending Approval", or
    under "Pending Status Checks" where its source reports no publication
    time. Tick it, unless it waits for another change. One that cannot be
    taken is bounded, as above.
-   **A security fix that uv refuses**, under "Other Branches". One refused
    for its age opens by itself once it is a week old, and the paragraph
    above says how it is admitted sooner. One that another package's
    requirement excludes stays there, and is an issue in `kluster-ops`.
-   **A blocked branch.** One under "PR Edited (Blocked)" is left alone: it
    holds a commit that is not renovate's, which a tick drops. One under
    "PR Closed (Blocked)" had its pull request closed unmerged. Tick it if
    the reason for that is gone.
-   **A bound whose reason has ended.** The page shows nothing of a release
    that a bound holds back, so nothing on it says that the release can be
    taken by now. `grep -n -A3 'Ends when:' renovate.json5` lists what ends
    such a bound. Read each, and where it has come about, a pull request
    moves the bound or takes it out, as the line says. A bound with no such
    line holds a pin to what it follows, and moves when that does.
-   **The page of `homelab-containers`**, [the repository that builds the
    gateway's images](https://github.com/Aetf/homelab-containers/issues/4),
    read by the items above, and with it the pull requests that it lists as
    "Open". What those images hold, the resolver and the proxy among it, is
    offered there and nowhere here, where a pin moves only once an image is
    published. A pull request that stands there is landed there, or is an
    issue in `kluster-ops`.

What stands under "Awaiting Schedule" opens in its own window, and any
other release under "Pending Status Checks" waits out its week, so neither
needs a tick. Anything else that still stands on the page after that run is
an issue in `kluster-ops`.

**A pin that records its bytes holds them; one that names a version
does not.** A release asset uploaded again under its version moves
under a pin written as a version alone, so wherever the tool can record
a hash and check a download against it, the pin carries one. **A pin
records its bytes when a hash of what it fetches is fixed with it and
holds the fetch to it.** A sha256 or a manifest's digest does where the
fetch checks the download against it and refuses a mismatch. A git commit
does, written whole, where the forge serves the fetch by it: a publisher
can move a tag and cannot move a commit, and a branch or a tag can be
named like an abbreviated one. The hash
stands in the pin, in the lock beside it, or in a tool whose own pin
records its bytes. A pin with no such hash names a version alone. Today's
instances on each side, and the reason for each that names a version
alone, are in [threat-model.md](threat-model.md) §2.5.

**A bump of a pin that records its bytes is finished when each hash is
the new version's.** Where renovate cannot compute the hash, the bump
arrives with the old one, and is red wherever the bytes changed until a
person records the new one on the branch: the policy column says so of
each such pin. A tool
`mise.toml` or `mise.ci.toml` pins has its hash in `mise.lock` or
`mise.ci.lock`. `mise.toml` declares its tools locked, which binds
`mise.ci.toml`'s too, so an install refuses a pin the lock has no entry
for, and a bump of any such pin, the Talos and age rows' included, is
finished when `mise lock` has moved its entry, under `MISE_ENV=ci` for
`mise.ci.toml`'s: renovate runs it on the branch, with the mise CI checks
the branch with, and a person runs it there when renovate's run fails or
is skipped. `mise lock` leaves an entry the lock holds whole as it is,
its sum included, so a release uploaded again under its name is refused
at the install, by the sum the lock holds, and no refresh takes it into
the lock. A `conda` entry is the one kind whose builds can move under an
unchanged version: it names a build of that version and a build of every
package the pin unpacks, each a new file under a new name, and mise
solves it again when the pin moves, and, with the version unchanged, when
a person takes the entry out of the lock and runs `mise lock <tool>`, and
when the mise running writes another form than the one the lock holds it
in, which a `mise release` bump can bring for every `conda` entry at
once. Each such solve takes builds a week old or older (the paragraph on
the week above), unless no build of the pinned version for the lock's
platform is that old. mise then takes one of those builds all the same,
with the newer builds of the packages it cannot be solved without.
renovate dates a version by the first of its files the channel lists, on
any platform, so a renovate bump can bring that case about as well as a
person's can. A lock diff that moves a sum under an unchanged URL is a release
uploaded again under its name, and is read as one.

**A chart bump's review reads the chart's changelog for every key the
program sets on it, unless the chart's schema refuses a key it does not
declare.** The values a component hands its chart, the `values` of its
`helm_chart` call, are held to the chart a bump brings in one respect:
`tests/test_chart_values.py` holds every path they set to the paths the
chart has at its pinned version (`packages/crds/chart-values.json`,
[framework/pulumi.md](framework/pulumi.md) §4), so a bump that renames
or removes a key the program sets is red until the component follows
it. A key the new version keeps and reads differently, or keeps and no
longer reads, passes that test. Cilium's `rollOutCiliumPods` is one
such key: it is what makes a change to the values replace the agent's
pods (declarative/cluster-infra.md §2), and a release that kept it in
`values.yaml` and dropped its templating would pass. A chart whose
`values.schema.json` sets `additionalProperties: false` at every map the
program sets keys in declares its interface in that schema, and refuses
a key it does not declare; today that is the cert-manager chart alone.
For every other chart, one that ships no schema or whose schema is open
at those maps, the bump's review reads the chart's changelog between the
two versions for each key the program sets, and says on the pull
request what it found for each.

**Beside the keys, the same review reads the changelog for every CronJob
and Job the new version renders or stops rendering.** The scheduled-job
rule family watches a CronJob through its `ScheduledJob` (§4), and
`tests/test_monitoring.py` holds every CronJob the `k8s-base` and `apps`
programs declare to the family's rules declared for it, and every such
rule to one of them. A CronJob a chart renders is none of those: it has
no job, a run of it
that fails or stops raises nothing, and no check turns red when a bump
brings one in. For each one the new version renders, the pull request
names it, says what it runs, and says whether a run of it failing or
stopping would go unnoticed in a way that matters. One that needs
watching is filed as an issue of its own in `kluster-ops` and linked
from the pull request; the bump adds no row. A Job is outside the
family, which reads a CronJob's series alone, so for each Job the pull
request says what it runs. One the new version stops rendering is named
as well. The pull request says what the review found, including that the
chart renders none.

**A `pulumi` bump's review reads the changelog for every resource option
and hook a declaration under `src/` sets**, beyond `parent`, `provider`
and `providers`, a regression in which every preview shows: a URN that
moves, or a resource sent to a disabled default provider. What the
engine does with such an option is held by no test of its own: each
option carries its reason at its declaration, and the release that
changes what the engine does with it passes every check. Today those are
`protect`, `ignore_changes` (a nested path included),
`replace_on_changes`, `replace_with`, `delete_before_replace`,
`depends_on` (one naming a component, a chart included, orders after
that component's children: `after_the_chart` in
`components/certificates`, `components/cilium` and
`components/monitoring`; on an invoke, the engine makes no call in a
preview while a resource it names is still to be created or replaced,
which is what lets a recovery's preview past the health gate in
`components/talos`), `additional_secret_outputs`, `aliases`,
`import_`, `transforms` and the resource hooks (`before_create`, `after_create`, `before_delete`), a
delete running the binding the state recorded, by name. For each, the
review reads what the engine does under a targeted run (`--replace`,
`--target-replace`), a refresh (`pulumi refresh`, `--refresh`) and a
`destroy`. It reads the changelog for `--target` and its patterns as
well, which the step that writes a rotated credential rests on
(physical/state-backend.md §7.5, "Rotating a provider's credential").
The review of the CLI's pin, which travels in the `toolchain` group and
waits for a person, reads the changelog between the two versions for
each of them and says on the pull request what it found for each; so
does the review of an SDK bump that waits for a person. An SDK relock
inside its bounds merges through noop-automerge, read by no one. The SDK
carries the options to the engine, which decides what to do
with them. A hook is the one the SDK runs itself: it calls the function
with the arguments it builds from the engine's request. On a relock,
`tests/test_homelab_engine.py`'s rebuild cases run a `before_delete`
hook through the locked SDK in `checks`. No check runs a `before_create`
or an `after_create` hook, so a relock that breaks one surfaces at the
next replacement of the `state-backend` box, whose `permit` and
`restore` they are. Which provider the SDK sends a `crds:` resource to
is the SDK's own, and the zero-diff rule's preview of `k8s-base` is what
answers for it on that route: the stack turns the default `kubernetes`
provider off, so a resource sent to the default provider fails that
preview with `denydefaultprovider not registered`.

**Renovate keeps a pull request up to date with `main` only where
noop-automerge can take it**, because every rebase runs the pull
request's whole CI again (`rebaseWhen` in `renovate.json5`). It rebases
any other one on a conflict, or when what the pull request proposes
changes, a newer release among the reasons, as long as nobody has
committed to its branch. Otherwise, that branch falls behind `main`,
which takes no branch behind it, and the landing brings it up to date:
`dispatch merge` rebases each pull request as it lands it
(framework/dispatch.md §2.1). One that holds renovate's commits and a
workflow's alone lands once a session's review of it names its head. One
that a person finished by hand, with `mise lock` or `update_crds`, lands
under a dispatch whose brief names its branch. Renovate leaves such a
branch alone until the rebase box in its description is ticked: neither a
conflict nor a newer release moves it. Once it is, renovate recreates the
branch on `main`, which drops every commit renovate did not write.
`sdk-regenerate.yml` redoes its own, and what a person added is lost.

| Surface | PR opened by | Applied by | Policy |
| --- | --- | --- | --- |
| Talos version (machine-config pin + Image Factory schematic + `mise.toml`'s `talosctl`) | renovate (GitHub-releases datasource) | `physical` stack for the pin and the schematic; `talosctl upgrade` by hand, one node at a time in §2.1's order (declarative/physical.md §2) | Reviewed; a release on another minor waits on dashboard approval, and a patch does not; one pull request moves `versions:talos` and the `talosctl` pin together, because `tests/test_talos_validate.py` holds the two equal; §2.1 runbook. A release that moves the nodes' kernel is followed, once a node runs it, by the reading declarative/physical.md §2 gives for the kubelet's throttle on a container's memory, which says whether that workaround goes; until it does, its `OOM_TRIGGER` is held against the first case of the new release's `DefaultOOMTriggerExpression` |
| Kubernetes version (`versions:kubernetes`, the release every node's machine configuration names) | renovate for a patch of the pin's minor, once Sidero has published the kubelet's image of it, off which a custom manager reads the releases; a person for the next minor | the deploy chain: `plan-physical` reads every component against the pin and routes a cluster behind it to `up-physical`'s reviewer, with the `kubernetes` issue; once approved, `up-physical` runs `talosctl upgrade-k8s --to <pin>` and then the apply of the `physical` stack, which writes no image (§2.9, declarative/physical.md §2) | Reviewed. A move within a minor is renovate's pull request, in a group of its own, `kubernetes`, or rides the Talos pull request that moves the release's default past it; a move onto the next minor, which renovate does not offer, is a pull request of its own, once every node runs the Talos release that defaults to it (§2.1). A minor that waits for another component is deferred by name (§2.9), and until it is taken no Talos release brings the pin a patch, so renovate's pull request is what does. `tests/test_kubernetes_pin.py` holds the pin to the release `talosctl images default` names for `kube-apiserver`, a later one on its minor, or one on an earlier minor the Talos release supports, with every minor between the two deferred; and it holds the pin short of every deferred minor. A Talos pin that goes back leaves this one where it is (§2.1). Whichever pull request moves the pin moves with it, by hand, the digests of `kube-apiserver` and `kube-controller-manager` in `tests/control_plane.py`, to the ones the registry serves for the release, without which the suites that run them refuse the pin by name. Onto another minor, it also moves the `kubectl` pin in `mise.toml` with the `allowedVersions` bound on it in `renovate.json5`, because `tests/test_cluster_clients.py` holds that pin's minor equal to this one's, and the bound on `docker.io/alpine/k8s`, the image whose `kubectl` the restore drills run, which the same file holds to the minors within one of this one, and it is finished by a run of `update_crds` on its branch, because `packages/crds` records the minor the CRD bundle was rendered for (framework/pulumi.md §4); and the passages of the scheduler's source that `tests/test_volsync_layers.py` names are read at it, after which the minor joins `KUBERNETES_READ`, in `components.apps.storage`, or the layer goes (cluster/storage.md §3.1). Onto 1.37, it also drops the `MemoryQoS` gate from `memory_throttle_documents`, in `components.talos`, and keeps the factor beside it (declarative/physical.md §2, "The kubelet slows a container before its memory limit"). The `etcd` entry of `CONTROL_PLANE_PINS`, in the same file, follows the Talos release instead: a Talos pull request whose release defaults to another `etcd` tag moves it, by hand, to the tag `talosctl images default` names and its digest, which `test_the_etcd_pin_is_the_image_the_pinned_talos_release_runs` holds red until then |
| Cilium chart | renovate — the custom manager for an OCI chart's `versions:chart-` pin in `versions/k8s-base.yaml`, moving its version and digest together; alone in a `cilium` group, out of the `in-cluster` one, the way Talos travels alone | CI chain (merge = deploy) | Reviewed, **never automerged** — §2.2 runbook; ≥1.20.2 floor (ExternalAuth, which from that release fails closed on a backend it cannot use, [cilium/cilium#47929](https://github.com/cilium/cilium/pull/47929)), checked by `update_crds`, which the bump is finished by running on its branch: the chart's version is the ref Cilium's definitions are rendered from. A chart of another line is read against `DEFERRED` in `kluster.scripts.kubernetes_upgrade`: a Kubernetes minor that the line is tested on no longer waits for it, and its entry goes with the move (§2.9) |
| k8s-base charts (cert-manager, CNPG, VolSync, sealed-secrets, VictoriaMetrics, …) and the definitions `k8s-base` applies from files rather than from a chart: a release's asset (`versions:manifest-`, the Gateway API's) or a file kept here at the release of an image `versions/k8s-base.yaml` pins (the volume snapshots', at the snapshot controller's) | renovate — custom managers on the `versions:chart-` pins (the Helm data source for an HTTP repository, the docker one for an OCI registry, which moves the digest with the version) and on the `versions:manifest-` pins (the release and the asset's sha256 together), the Gateway API's offered on the line that the pinned Cilium is built on alone, by an `allowedVersions` bound; one `in-cluster` group with the cluster images `versions/` pins, except the pins a later rule gives a group of their own: Cilium's chart (the row above), the VictoriaMetrics stack chart with the pins at its release (`victoriametrics`), the log store's image with its agents' (`victorialogs`), immich's server with its machine-learning service (`immich`), the `topolvm` chart with the image it runs (`topolvm`), the runner controller's chart with the one of the scale set it runs, which is `apps`' (`runner-scale-set`), and every other self-built image's rebuild under one version (`self-built image rebuilds`) | CI chain | Reviewed — chart bumps always produce a real diff; major behind dashboard approval. A bump of a chart or manifest pin `update_crds` reads is red until `update_crds` runs on its branch, because `packages/crds` records the pins it was generated from (framework/pulumi.md §4). So is a new release of the snapshot controller's image, at whose tag the script reads the volume snapshot definitions into `packages/crds` (framework/pulumi.md §3.2). The two charts of GitHub's runner scale sets move in one pull request, `runner scale set`, because the controller deletes a set of another minor, and `tests/test_versions.py` holds the two to one. A minor takes every runner of the neighboring project away until its running jobs have ended, so it is merged while few run (cluster-infra.md §1, item 15). `mise.toml`'s `kubeseal` moves in this group's pull request with the sealed-secrets chart: renovate's mise manager reads that pin too, and a rule takes it out of the `toolchain` group into this one, because a test holds it equal to the chart's `appVersion` (framework/pulumi.md §4). The tool's half waits out the release age, which the chart's does not, and is finished by `mise lock`, as a bump in the `toolchain` group is. A release of the VictoriaMetrics stack chart may move the operator its `victoria-metrics-operator` dependency installs, which no manager of renovate's follows into the tests: the `victoriametrics` pull request then also moves, by hand, `VICTORIA_METRICS_OPERATOR` in `tests/pinned_image.py`, to the tag `packages/crds/app-versions.json` holds under `subcharts` once `update_crds` has run on the branch and the digest the registry serves for it, which `test_the_operators_pin_names_the_release_the_stack_chart_installs` holds red until the tag has moved and `test_the_operator_image_the_tripwire_runs_is_the_release_the_stack_chart_installs` until the digest has |
| **Cluster images, infra and app alike** (CNPG operands, self-built, third-party app images) | renovate | CI chain (merge = deploy) | Reviewed: a merge restarts what people use, and only the preview shows which. immich's server and its machine-learning service are one release, and the pull request of their `immich` group is red while it leaves the two at different releases. The patch stream is folded into minor (the legacy `patch: enabled: false` precedent), except for what answers the internet (the paragraph on it above), and except where a pin's release line moves by patches alone, as the issue receiver's mostly does: a package rule in `renovate.json5` names each such dependency and re-enables its patches. The patches of a GitHub Action are offered as well (the row of the Pulumi SDK and providers). A major waits behind dashboard approval; a CNPG operand major is additionally gated on extension availability for the new major (workloads.md §4), and `versions:image-immich-database` and `versions:image-immich-vchord` move together onto a new PostgreSQL major, which `tests/test_versions.py` holds to one major. A self-built image (ci.md §4) is pinned by its version's tag and digest, and `images.yml` points that tag at the build of the recipe `main` holds, so a rebuild under an unchanged version moves the digest alone. The rebuilds arrive in a group of their own, `self-built image rebuilds`; the rebuild of `topolvm` arrives in the `topolvm` group. A release of `versions:image-actions-runner` arrives in a group of its own, `actions-runner`, since GitHub sets a day by which it has to reach the runners (ci.md §4). Of what a self-built image is built from, the commit each of golinks and seedwatch is built from moves by hand, because neither upstream publishes releases; seedwatch's `python` base stays on the line its pinned lock carries wheels for, so another minor or major waits on dashboard approval, given with the `SEEDWATCH_COMMIT` bump whose lock carries that line; the `uv` its build stage installs that lock with arrives once a month, in the window of the digest refreshes, since uv releases about weekly and is no part of the image; `oci-sdk`'s `oci` release, and the `fastmcp-slim` and `PyYAML` releases of `mcp-sdk`, arrive once a month, in the window of the digest refreshes, since the OCI SDK releases about weekly and `fastmcp-slim` every few days; the `python` base of each image that runs this repository's Python, today `oci-sdk`, `github-sdk`, `mcp-sdk` and `postgres-client`, is held to its line by an `allowedVersions` bound in `renovate.json5`, because such an image carries the line `.python-version` names (ci.md §4), so a person moves the bases and the bound in the pull request that moves `.python-version`, which `tests/test_images.py` holds red until all of them have moved; `postgres-client`'s Postgres major moves by hand in the pull request that moves the state backend's, which the same test holds red until it has; `etcd-age`'s etcd follows the minor the cluster's etcd runs, so its minors and majors wait on dashboard approval, given ahead of the Talos release that moves that minor, whose pull request says so and pins the image, and its patches are not offered; `syncthing`'s release is read off upstream's releases, since its build fetches a release's signed source tarball, and the pull request that moves it names what else to re-read at the new release: the Go line upstream builds it with (an `allowedVersions` bound in `renovate.json5` holds the image's `golang` base to it, and another line moves the base and the bound by hand in that pull request), upstream's build tags, upstream's runtime `Dockerfile`, which the image's runtime stage copies, and whether upstream's build now carries an allocator that returns memory, which retires the image; `topolvm`'s release is read off upstream's image, the image this one is built over, so it waits out no release age, as a base does; it moves in a pull request of its own, which builds an image and deploys nothing, and which names what else to re-read at the new release: the patches its build applies, which fail the build where the release changed a line they read and apply at an offset where it only shifted them, and whether each still reaches every place that sets a volume root's mode or refuses a volume with a source for room, which a green build does not show; whether anything else in the driver now sends a `PATCH` on a clock, which would leave the alert `PoolMissing` blind (`_POOL_READ` in `src/kluster/components/monitoring/rules.py`); whether `waitForVolumeProvisioning` still deletes a volume the node refused before it returns the refusal, without which a claim deleted meanwhile leaves its volume in the pool; the version of the external provisioner the release pins, which the build holds and which decides what the code the patch of `CreateVolume` answers does, so a release that moves it fails the build until the provisioner at the new version is read again for whether that code is still a final answer, on which the provisioner keeps the claim's selected node, asks again, and drops a claim that was deleted, and whether it still drops the selected node on `ResourceExhausted` for a volume with a source, which the removal condition turns on; whether the release carries [`topolvm/topolvm#1074`](https://github.com/topolvm/topolvm/issues/1074) and answers a volume with a source refused for room with a code the provisioner retries in place and drops once its claim is deleted (`Unavailable` and `Aborted` are not), which together retire the image; whether the `lvmd` embedded in the driver's pod still starts on a node with no volume group (cluster/storage.md §3.4), without which a node that has no pool pages; and the Go line upstream builds it with (an `allowedVersions` bound in `renovate.json5` holds the image's `golang` base to it, and another line moves the base and the bound by hand in that pull request); the chart that image runs under, `versions:chart-topolvm`, travels with `versions:image-topolvm` in a `topolvm` group, and since renovate offers the chart before the image of its release is built, `tests/test_update_crds.py` holds the two to one release, so the group's pull request is red until both have moved; every other version and base digest arrives as an ordinary renovate pull request, the digest refreshes grouped once a month. What a bump of `versions:image-syncthing` or `versions:image-stdiscosrv` leans on, the test that holds it and what is read by hand are in §2.6 |
| blog built branch | blog repo CI | git-sync | Automatic — content, not code |
| nspawn rootfs (caddy, AdGuard, ZeroTier) | renovate here — docker datasource, reading whole references off the `versions:image-gateway-…` pins | `physical` stack: the device pulls the pinned manifest itself and unpacks it beside the tree it is running, then the boot chain's machine script restarts what changed | Reviewed; the run-number tag reads as a major bump, so every one waits on dashboard approval. Where the image brings another AdGuard Home, each resolver's configuration file is copied before its pin moves ("A resolver's release taken back" in physical/gateway.md §3), and one resolver's pin moves a day ahead of the other's. What the images hold is offered in the repository that builds them, `homelab-containers`, whose page the monthly reading above includes |
| State-backend pins: the Fedora CoreOS release the image is imported from, with its artifact's digest (`settings.FCOS_RELEASE`, `settings.FCOS_ARTIFACT_SHA256`); the Postgres image, its major line's tag with the digest the box runs (`settings.POSTGRES_IMAGE`, rendered into the Butane file); the pooler's image, a release's tag with the digest the box runs (`settings.PGBOUNCER_IMAGE`); the image the box uploads its dumps with, a release tag of `rclone` with the digest the box pulls (`settings.RCLONE_IMAGE`); the age release (`settings.AGE_VERSION`) | Zincati (periodic window) for the running OS; renovate for the five settings, one custom manager each on `state_backend/settings.py` — the release and its digest captured together, read off the stream's own metadata through a custom data source; each image's tag and digest captured together | Zincati: auto. Nothing on the box moves any of the images. A Fedora CoreOS release bump: `operator-stack state-backend up --issue N`, which imports a new image, deletes the old one and leaves the box. Where a move below waits too, that run is held and imports nothing, and the import is the targeted run ahead of the replacement (state-backend.md §7.5). A move of an image's digest or tag, or an age bump: `operator-stack state-backend up --force --issue N`, which dumps the box, replaces it and restores into the new one (state-backend.md §7.2) | Reviewed. The releases are grouped apart from everything else, in the `state-backend appliance` group, because each changes the box, and all but the Fedora CoreOS release replace it; no window holds them. A patch of the pooler opens apart from the rest, on `renovate/patch-state-backend`, since the pooler answers the internet (the paragraph on that above). The images' digest moves under an unchanged tag — the tag rebuilt for a new base, or Postgres's for a minor release — are a group of their own, `state-backend image refreshes`, whose pull request opens on the first of the month only: renovate opens a grouped branch on the schedule of the update it sorts first, so a window holds only for a group in which every update carries it. A month that brings a release of an image or of age and a rebuild opens two pull requests, each of them a replacement of the box. An age bump is one pull request moving `settings.AGE_VERSION` and the `age` pin in `mise.toml` together: renovate's mise manager reads that pin too, and a rule takes it out of the `toolchain` group into the `state-backend appliance` one, because `tests/test_age.py` holds the two pins equal. The pull request is finished by hand: `AGE_SHA256` beside `settings.AGE_VERSION` is a digest renovate cannot recompute, and the `checks` workflow's `state-backend pins` refuses it stale. state-backend.md §1–2, and §7 for the age pin |
| Pulumi SDK + providers, Python deps, Actions versions, `jdx/mise-action` excepted (the row of the `toolchain` and `mise release` groups) | renovate | **noop-automerge workflow** — merges a bump that changes nothing but paths on its allow-list (`uv.lock`, the `packages:` block with the `sdks/` it regenerates) once the preview is proven empty (the zero-diff rule, ci.md) | Automerged when on the list and diff-free; a bump that edits any other path — `pyproject.toml`, an action pin in a workflow — or that produces a real diff is human review; major behind dashboard approval. An action's patch release is offered as its minors are, that of `jdx/mise-action` included, in the group those travel in and after the same release age, because its fixes land in patches and no alert names one (the paragraph on security fixes above). The actions that the workflows of `kluster-ops` pin are read by no renovate: a person moves each there by hand, to the commit this repository pins. A `pulumi-kubernetes` release that embeds another Helm SDK than the last moves `mise.toml`'s `helm` and its `mise.lock` entry, by hand, in its own pull request: `update_crds` renders the chart set with that Helm, `tests/test_update_crds.py` holds the pin equal to the release the provider's plugin embeds, and renovate offers the pin nothing (the tools row). physical/gateway.md §4.2 rule 8 holds the server LAN's UPnP opt-in in the console until the bridged `filipowm/unifi` provider's network update keeps the fields it does not model; a bump to a release that does is the trigger to declare it and remove that layer |
| Every tool `mise.toml` pins under `[tools]`, and every tool `mise.ci.toml` pins for the test jobs of `checks.yml` (the podman their cases run containers on), with uv's second pin (`renovate.json5`'s `constraints.uv`) and mise itself (the `jdx/mise-action` pins, with the `version:` input passed to it, in `checks.yml`, `sdk-regenerate.yml` and the `stack-tools` action, `renovate.json5`'s `constraints.mise`, and the release `bin/prepare-container` installs in a container, with the sha256 of its archive), but a pin a rule after the `toolchain` rule takes into another group, today `talosctl` (the Talos row), `age` (the state-backend row), `kubeseal` (the k8s-base charts row) and the `vmutils` archive, `github:VictoriaMetrics/VictoriaMetrics` (below); `helm`, which renovate offers nothing because the Kubernetes provider's pull request moves it (the Pulumi SDK and providers row); and `http:dash`, which renovate does not read (the gateway's dash row) | renovate — its `toolchain` group: the mise manager's dependencies and the `renovate-config` manager's `uv`, read from the releases the `mise.toml` pin is read from. mise under its three names, `jdx/mise-action`, `jdx/mise` and the `renovate-config` manager's `mise`, is a group of its own, `mise release`, whose pull request opens on the first of the month, or on renovate's next run once a person ticks the group on the dependency dashboard, a security fix of the action's being one reason to. A custom manager reads the pin of `bin/prepare-container`, and moves the release and its sha256 together. Rules after the `toolchain` rule take pins out of the group, today `talosctl`, `age`, `kubeseal` and the `vmutils` archive, and with them a major release of the local `postgres` client, which goes into the state-backend appliance group because a test holds its major equal to the appliance image's. `kubeseal` goes into the `in-cluster` group, the k8s-base charts row's, because a test holds it equal to the sealed-secrets chart's `appVersion`. The `vmutils` archive, which puts `vmctl` and `vmalert-tool` on the path, goes into the `victoriametrics` group with the VictoriaMetrics stack chart and the images the monitoring component runs at its release, because a test holds it equal to that chart's `appVersion`. A rule after the `toolchain` rule also takes `helm` out, offering it nothing: the pin is the Helm SDK the Kubernetes provider's plugin embeds, and moves by hand in that provider's pull request (the Pulumi SDK and providers row) | the merge: every CI job that runs a `mise` command installs mise at the workflows' pin and the tools from `mise.toml` and `mise.lock`, and the test jobs of `checks.yml` those from `mise.ci.toml` and `mise.ci.lock` beside them; a workstation takes the tools at its next `mise install`, which leaves a tool it already has at the pinned version as it is installed, so `conda` builds that moved under an unchanged version reach it by `mise install --force <tool>` | Reviewed — every file either group edits, `mise.toml` and the workflows among them, is off noop-automerge's allow-list, so a person merges it; each group travels alone because a pulumi, uv or mise bump changes how every other check runs; major behind dashboard approval. A bump of a `mise.toml` pin is finished by the `mise lock` that moves its entry in `mise.lock`, and of a `mise.ci.toml` pin by the one under `MISE_ENV=ci` that moves its entry in `mise.ci.lock` (the paragraph on recorded bytes above): renovate runs it on the branch with the mise `constraints.mise` names, which a test holds equal to the workflows' pin, as another holds the release of `bin/prepare-container`. Renovate reads that constraint from `main`, so it is the mise a branch's install runs on every branch but the one moving mise, and that is why `mise release` travels apart from the `toolchain` group: it moves no `mise.toml` pin, so it writes no lock, and its pins of mise need none, since they have no entry there: the one in `bin/prepare-container` records its sha256 beside it, and the others name a version alone (threat-model.md §2.5). Every `mise.lock` change renovate writes is therefore written by the mise that installs it. Lock file maintenance runs over `mise.lock` as `mise lock --bump`, in a pull request of its own: it writes nothing while the lock holds every entry whole, and what it writes otherwise is the `conda` entries mise solves again, under the release age (the paragraph on recorded bytes above). No pin installs a workstation's own mise, and what holds it is `mise.toml`'s `min_version`: a mise older than that floor refuses every command that loads the file, `mise x`, `mise install` and `mise lock` among them, with an error that names the floor. A machine so refused updates mise by the way it was installed: with the package manager that installed it, or, where none did, with `mise self-update <floor>`, which still runs there and takes a named release whatever its age. The floor is there because two releases can write the lock two ways. mise 2026.10.5 writes a `conda` package's key as its file name and solves a `conda` entry under no age; the pinned release writes the key with a tag of the channel directory after an `@`, holds the solve to `mise.toml`'s `minimum_release_age`, and solves again every `conda` entry it finds in the earlier form. So a `mise lock` under the earlier release would take `conda` builds of any age and put every `conda` key back in the form the next refresh under the pin rewrites. When a person raises the floor, and why it never passes the workflows' pin, is in its comment in `mise.toml`. The `mise release` pull request is where a new mise first reads entries earlier ones wrote, `main`'s lock under its `checks`, and a refusal there is answered by `mise lock` with the new mise onto that branch. A run that fails marks `renovate/artifacts` red and leaves the entry unmoved. Without the host's allow-list, a run whose `mise version` probe fails is skipped: the pull request arrives without the entry and without that mark, and `checks` refuses it at the install. Either way a person runs `mise lock <tool>` onto the branch. The `gawk` pin stays on the appliance's line, within which renovate offers nothing: the appliance's Fedora CoreOS major moves it, by the re-check its comment in `mise.toml` describes, which renovate's pull request for that major asks for in its body. The `conda:zstd` pin stays on the gateway's line the same way: another Debian release on the gateway moves it, which `gateway-health` reports, by the playbook "The device's base moved" in physical/gateway.md §3. The `kubectl` and `cmctl` pins stay on lines the same way, each under an `allowedVersions` bound in `renovate.json5`: `kubectl` on the cluster's Kubernetes minor, which the pull request that moves `versions:kubernetes` onto another minor moves (the Kubernetes version row), and `cmctl` on the line built against the cert-manager chart's minor, which a person moves beside a chart bump onto another minor |
| The gateway's dash (`mise.toml`'s `http:dash`, the shell the suite runs the device's `#!/bin/sh` templates under) | `gateway-health`'s reading of the device's base, in place of a pull request: no dash release makes the pin stale; a UniFi firmware that changes the gateway's base, its `dash` package or its `/bin/sh` does, and a person installs one by hand (the UDM firmware row). The reading compares the device's Debian release, the version of its `dash` package, Debian revision included, and what its `/bin/sh` resolves to with the base `Gateway` declares, and the daily run of `check-gateway` mails a mismatch (physical/gateway.md §1.6), naming the playbook "The device's base moved" in physical/gateway.md §3, which is the trigger to move the pin. The pin's version is the package's version, which `tests/test_dash_pin.py` holds equal to the declared base's | a person, from that playbook: for another `dash` package, a revision within the release or another release's, the pin moved to that package, its version, snapshot URL and sha256 with it, then `mise lock`; for a `/bin/sh` other than dash, the suite's shell for the device's `#!/bin/sh` templates replaced (`tests/device_shell.py`), with the pin that installs it; then `Gateway`'s declared base moved to what the device reads, which a `physical` push delivers and which clears the finding | Reviewed, with no preview to read: no stack reads the pin, so what the reviewer reads is the suite's run of the device templates' cases under the new pin. The pin follows the device's `dash` package rather than dash's newest release (`mise.toml` says why beside it) |
| The suite's emulator for the gateway's images (`EMULATOR` in `tests/pinned_image.py`: the gateway's images are arm64, and the machines that run the suite are not) | the suite, in place of a pull request: no release of the emulator makes the pin stale, and an image of the gateway's that no longer runs under it does. Renovate's pull request for that image is then red in `tests/test_sony_list.py` | a person, in that pull request: the pin moved to a newer `qemu-` tag of the same repository and that tag's digest, one at least seven days old | Reviewed, with no preview to read: no stack reads the pin, and nothing deploys the image. What the reviewer reads is the suite's run under it |
| UDM firmware | `gateway-health`'s reading of the release of UniFi OS the console is offered, in place of a pull request: the daily run of `check-gateway` mails an offer that `DEFERRED` does not hold (physical/gateway.md §1.6), naming the playbook "A release offered to the gateway" in physical/gateway.md §3. For the Network application nobody: the console offers its release on its Updates page, and nothing here reports that offer | a person, from the console, by §2.10's runbook; the console's auto-update of UniFi OS is kept off, which `gateway-health` holds with the channel it is offered releases from | Not ours to pin, and never unattended: an update takes the home network down while the device boots, so a person picks the window. The device's services self-heal via on_boot.d, overlay recovery runbook gateway.md §3. A release of the Network application goes by the same runbook. A firmware that changes the device's base or its `/bin/sh` is the gateway's dash row's trigger. A Network application release that gives the controller's objects new ids is §2.8's trigger |

## 2. Upgrade runbooks (census)

-   **§2.1 Talos node upgrade.** Trigger: version-pin PR merged.
    Gist: one cloud node first as canary (health + workload
    settle), then the remaining nodes serially — never two quorum
    members at once, which nothing but this order holds, since
    `talosctl upgrade` reboots the node it names and no apply reboots
    any (declarative/physical.md §2, "No apply reboots a node");
    homelab worker last. Kubernetes does not move in this rollout; it
    moves in the deploy chain, before the apply of a moved pin (§2.9).
    A Talos pull request within a minor moves `versions:kubernetes` to
    the new release's default with `versions:talos` where the pin is
    behind it, so its chain runs
    `upgrade-k8s` first, on the release the nodes still run, which
    accepts every patch of its own minor; the nodes take the Talos
    release after it. A Talos pull request onto the next minor leaves
    the pin where it is, because the release the nodes still run refuses
    that minor. Once every node runs the new release, the weekly drift
    check reads the pin trailing the fleet, unless the minor is deferred
    by name (§2.9), and a pull request of its own moves the pin to the
    release's default: its chain runs `upgrade-k8s` by one minor,
    afterward. A control plane that leads etcd is upgraded after the other two, once
    `mise x -- talosctl -n <node> etcd forfeit-leadership` has moved the
    leadership off it and §2.7 step 1's `etcd status` names another
    leader (§2.7 step 3 says why).

    **Each node is upgraded to the installer its own configuration
    names, never with a bare `talosctl upgrade`.** A bare one installs
    the Image Factory's stock installer, from a schematic with no
    extension in it, so the worker comes back without `siderolabs/i915`
    and `siderolabs/mei`. Talos never consults the configuration's
    installer for an upgrade: `talosctl` sends whatever its `--image`
    flag holds, whose default is the stock image
    (`cmd/talosctl/cmd/talos/upgrade.go` in Talos v1.14.9), and the
    node reads `machine.install.image` only in its install task, which
    runs on a disk with no META partition — never on a node booted from
    a factory disk image (`v1alpha1_sequencer_tasks.go`, `Install`).
    The configuration names the factory installer built from the
    schematic the node boots (declarative/physical.md §2), and the pin
    PR's `physical` apply has moved its tag to the new release.

    Each node, in the order above, takes two commands, run from the
    checkout, with `<node>` the address `talosctl` names that node by.
    The first reads the installer the node holds and prints it:

        installer="$( { mise x -- talosctl -n <node> get machineconfig persistent -o jsonpath='{.spec}' 2>/dev/null || mise x -- talosctl -n <node> get machineconfig v1alpha1 -o jsonpath='{.spec}'; } | mise x uv -- uv run python -c 'import sys, yaml; print(next(d for d in yaml.safe_load_all(sys.stdin) if d and "machine" in d)["machine"]["install"]["image"])')" && echo "$installer"

    It prints `factory.talos.dev/<platform>-installer/<schematic
    id>:<release>`. The tag is the release the upgrade installs, so the
    second command runs only once the tag is the new pin and, on a
    control plane, once §2.7 step 1 passes, since the reboot takes its
    member out of the quorum:

        mise x -- talosctl -n <node> upgrade --image "$installer"

    **It is asked once, and the readings below come next, whatever it
    printed.** It installs the release before it drains the node, so an
    `upgrade` that ended in an error can have installed it already, and
    a second one then can remove the release the node still runs, the
    only one it can go back to.

    The first command reads the `persistent` configuration where the
    node has one, and the active `v1alpha1` otherwise. A pin bump
    applied while the mode is `staged` (§2.7) waits for the reboot with
    the rest of the document. A staged
    apply writes only `persistent` (`v1alpha1_server.go`,
    the `STAGED` case), so `v1alpha1` then still names the old tag; the
    reboot that ends the upgrade applies the staged document with it. A
    node that has rebooted since its last apply has no `persistent`:
    Talos does not write it again for a configuration loaded from STATE
    (`internal/app/machined/pkg/controllers/config/acquire.go`), and
    `v1alpha1` is then the whole answer. A failed read prints nothing
    and stops at the `&&`, so no upgrade starts with an empty image. The
    configuration stores itself as one YAML string, so no `jsonpath`
    reaches the field, and the YAML is parsed.

    After the worker's upgrade, `mise x -- talosctl -n <node> get extensions`
    still lists both extensions. On v1.14 each node's host DNS is read as
    well, by the last reading of `NodeBooted`'s step 2 (§3).

    **A release that brings another minor of etcd is prepared for it, and
    its last control plane raises etcd's store.** `mise x -- talosctl images
    default` names the etcd that the pinned release brings. Ahead of the
    first node:

    -   every row of §2.7 step 1's `etcd status` reads, under `PROTOCOL`, a
        release that etcd's upgrade guide takes the move from: 3.6.11 or
        later for 3.7;
    -   the restore check's image is on the new minor, and is deployed
        (`versions:image-etcd-verify`). An older etcd ends at once on a
        snapshot of the newer one, so with the old image the check fails
        from the last control plane on;
    -   a snapshot is taken by hand and passes that check, by the commands
        of §7.2 steps 8 and 13.

    The members run mixed until then, and any of them goes back and forth.
    Once every member runs the new minor, etcd raises its store by itself,
    within seconds, and `STORAGE` reads the new minor on every row. From
    then on the old release's etcd ends as it starts, with `version "3.7.0"
    is not supported` at the end of `mise x -- talosctl -n <node> logs etcd`.

    **Past that point a control plane goes back by etcd's own downgrade, on
    the operator's word.** It lowers the store only while all three members
    run: asked while one is down, it is accepted and lowers nothing.

    1.  *A control plane that is back on the old release goes forward
        first.* Talos can have taken it back by itself, from a boot that
        raised the store and never ended. **It is not reset, and nothing of
        §3 is done to it**: its data is whole, and a member that is wiped on
        the old release cannot join the others again. One `rollback` boots
        the new release, whose etcd takes the store. No install came before
        that boot, so Talos does not take the node back from it. Where a
        service still stays down, the node reboots onto the same release
        after 70 minutes, and the next steps are done by then.
    2.  *A snapshot is taken by hand*, by the command of §7.2 step 8. Then
        `mise x -- talosctl -n <node> etcd downgrade validate 3.6`, and
        `enable 3.6` in place of `validate 3.6` once that succeeds, each
        asked of one control plane. Within seconds every row of `etcd
        status` reads `3.6.0` under `STORAGE`.
    3.  *The control planes go back one at a time*, by item 2 below. etcd
        ends the downgrade by itself once all three run the old release.
        **Where one stays on the new release or comes back to it, `etcd
        downgrade cancel` gives the downgrade up**, and the store rises
        once all three run the new release. Left on, it holds the store
        down for good.

    This was tried with three members of 3.6.14 and 3.7.5 on one machine,
    with the flags Talos gives each but its certificates, and writes in
    between: one member and then a second one forward, back and forward
    again; the third on the old release after the store was raised, which
    ended with the line above; the downgrade asked while it was down, and
    the third forward again; each member back; and the downgrade given up.
    The members' hashes agreed after every step.

    Each node's reboot raises `NodeBooted` (§3): an issue per node, closed
    once it reads `已恢复`.

    **Each node is read before the next is upgraded, and a reading that
    fails stops the rollout**, the nodes not yet upgraded staying on the
    old release. An `upgrade` that has not printed `upgrade completed` in
    30 minutes is stopped with Ctrl-C, since its pull and its install
    have no bound. From that line it ends by itself within 65 minutes,
    and it checks no release: it can exit zero on a node that is back on
    the old one. The node is read once `upgrade` has returned, or 30
    minutes after it was cut off, with `<name>` the node's name in
    Kubernetes:

        mise x -- talosctl -n <node> version --short
        mise x -- talosctl -n <node> read /proc/uptime
        mise x -- talosctl -n <node> get machinestatus -o yaml
        mise x -- kubectl get node <name>

    They pass where the server's `Tag` is the new pin, `stage` is
    `running` with `ready: true`, and the `Node` is `Ready`; the second
    opens with the seconds since the node booted. After a control plane,
    §2.7 step 1 passes again, with a member list from every control
    plane; after the worker, it still has both extensions, as above.
    **The node's front is read last**, since the reboot started its Envoy
    again, by the commands §2.2 gives under "A ready Envoy may still
    refuse every request", whose `<node>` is `<name>` here and not the
    address:

    -   *On a cloud node*, `200` passes and `500` fails.
    -   *On the worker*, `500` at both names fails, and a status from
        `200` to `499` at either name passes.
    -   *At `000`, nothing answered.* That fails, once the same machine has
        had a status from another cloud node, or, for the worker, is at
        home.
    -   *At anything else*, the count of the log decides, and passes at
        `0`.

    A command that prints no status or no count is no reading, and the
    node has not passed. A reading that fails is taken again for five
    minutes before it counts. **Where the front is the only reading that
    fails, §13.9 step 3 comes before the items below.** It makes the node's
    Envoy again, which costs its front some seconds. A `rollback` costs a
    reboot, and starts Envoy again as well, so the front it cures says
    nothing of the release. A node whose front alone still fails goes to
    the operator wherever an item below sends it to §3.

    Where all pass and the `Node` still reads `SchedulingDisabled`,
    `mise x -- kubectl uncordon <name>` lifts the cordon. Where one fails,
    the first says which of three the node is. A boot of the new release
    that does not bring every service up goes back to the old one by
    itself after 70 minutes (`BootTimeout`).

    1.  **It answers on the old release.**

        -   *It has rebooted since `upgrade` was asked.* Talos went back
            by itself, from a boot of the new release that failed or, where
            the old one is v1.13, a shutdown of it that did, or was picked
            at its boot menu, whose step 4 comes first. The node stays
            there, its cordon lifted once the other readings pass, and the
            pin is settled (below). Where they do not pass, §3 reads it,
            **but for a control plane whose etcd ends with `is not
            supported`**: etcd's store was raised before the node went back,
            and it goes forward first, by the passage above.
        -   *It has not, and `upgrade` printed `upgrade completed`.* The
            release is installed, and the node boots it at its next
            reboot, whatever causes that. Once what stopped `upgrade` is
            cured, such as a pod that held up the drain, the node takes
            step 2 below, then
            `mise x -- talosctl -n <node> reboot --drain`, and is read
            again. A node that is to stay on the old release takes steps
            2 and 3 instead, which undo the install.
        -   *It has not, and that line is missing.* The installer runs to
            its end without the command, and the node's log says whether
            it did:

                log=$(mise x -- talosctl -n <node> logs machined) && { grep -E 'starting upgrade|upgrade (completed|failed)|upgrade via' <<<"$log"; grep -cE 'starting upgrade|upgrade via .* started' <<<"$log"; }

            The last line is a count, and an output without it is no
            reading. At `0` no install started, and `upgrade` is asked
            again once the cause is cured. Where the last install
            ends in `upgrade completed successfully`, or from Talos v1.14
            in `succeeded`, this is the case above. Any other stopped
            partway, with either release the one the node boots next:
            nothing more is asked of the node, no `rollback` either, and
            the log goes to the operator.
    2.  **It answers on the new release and a reading fails.** The node
        goes back by one `rollback`, unless a row of `etcd status` reads
        another etcd minor under `STORAGE` than the old release's,
        `3.6.0` for Talos v1.13 and `3.7.0` for v1.14, or
        `versions:kubernetes` is on a minor the old release does not accept
        (declarative/physical.md §2).
        A node that may not go back is §3's, on the new release. Where
        only etcd's store is in the way, it goes back once that has been
        lowered (above).

        1.  What it shows goes on an issue, since the reboot discards
            it: the readings, `mise x -- talosctl -n <node> dmesg`,
            `mise x -- talosctl -n <node> services`, and
            `mise x -- talosctl -n <node> logs <service>` for each that
            is not healthy. Where the front failed, so does the log of its
            Envoy, by the command of §13.9 step 3.
        2.  For a control plane, §2.7 step 1 is read. It goes on where
            the others pass it, each with its member list, and their
            rows of `etcd status` name one leader, `false` under
            `LEARNER` and no `ERRORS`, or none but the alarm that names
            the node's own member (§3.1, reading 1 of "A fault in what
            EPHEMERAL holds"), once a node that leads has handed the
            lead over (§2.7 step 3), which a silent one (§2.7 step 1)
            cannot do, and goes on without. It goes on too where the
            node's own member holds up no quorum: its `service etcd` does
            not read `Running`, or it is stuck (§2.7 step 1), or another
            control plane prints its member list while the node's own row
            names no leader, all zeros under `LEADER`, on two reads a
            minute apart. Its reboot costs no quorum then, and can bring
            its member back. Anywhere else its member may be one that
            holds quorum, and the node stays as it is until §3 has cured
            what the others show.
        3.  The node is drained. A drain that fails or runs out does not
            hold up what follows.

                mise x -- kubectl drain <name> --ignore-daemonsets --delete-emptydir-data --timeout=5m
                mise x -- talosctl -n <node> version --short
                mise x -- talosctl -n <node> rollback

            The third is asked at once, and only where the second still
            names the release the node answered on. Where the `Tag` has
            moved, the node went back by itself meanwhile, a `rollback`
            would boot the release that failed, and the node is read
            again.

        `rollback` returns before the node reboots. For 30 minutes at
        most, the readings are taken until they pass with the old release
        as the `Tag` and an uptime that began again, and the cordon is
        lifted. `rollback` is asked once more, from step 2 on, where it
        erred and the uptime runs on, or where the node rebooted onto the
        new release. Any other node that does not pass in that time is
        §3's, and is not asked again: from the old release, `rollback`
        boots the one that failed, and so can Talos by itself, 70 minutes
        into a boot that does not end.
    3.  **It does not answer.** It is read again until 80 minutes after
        `upgrade` rebooted it, by when it may have gone back by itself,
        and a reset starts those 70 again. Then §3's steps 2 to 5 read
        it, and step 5's reset boots the new release once more, or on a
        control plane the old one, picked at its boot menu (below). A
        node that answers is read again from the first reading. One that
        does not within 90 minutes of its last reset is given up.

    **A control plane that does not answer can go back at its boot
    menu**, where item 2 lets it go back. **That the menu shows at OCI's
    console is not established**: where two resets show none, item 3 goes
    on with its wait.

    1.  *The connection is opened* in OCI's Console, on the page of the
        instance `kluster-<node>`: *Console connection*, on its *OS
        Management* tab or under *Resources*, then *Launch Cloud Shell
        connection*.
    2.  *The instance is reset*, behind the reading of §3's step 5:
        *Reboot* in its *Actions* menu in the list of instances, with
        *Force reboot* selected.
    3.  *The old release is picked.* **It is picked by its whole name. An
        entry that says `Reset to maintenance mode` is never picked: it
        wipes STATE and EPHEMERAL.** Each release has two entries:
        `Talos (v1.13.9)` boots that release, and
        `Talos (v1.13.9) (Reset to maintenance mode)` wipes the node. The
        menu opens on the release that boots by default, beside an arrow
        that stays there, and boots it after five seconds. That is the
        new one, listed first: its wiping entry is the next one down, and
        the old release's two are below that. **Where the menu opens on
        the old release, Talos has gone back by itself**: Enter boots it,
        and step 4 is left out. `j` stops the count and moves down one
        entry, and `k` moves up; no other key is pressed, since some
        change what boots by default. Enter is pressed once the
        highlighted name has been read to its end: the old release, and
        nothing after its version. Where no entry reads so, `k` goes back
        to the first, and Enter boots the new release. A menu missed is
        asked for once more, by another reset.
    4.  *`rollback` makes it stay*, since the pick holds for that boot
        alone: the node takes steps 2 and 3 of item 2 as soon as it
        answers, and is read as after any `rollback`. One that came back
        with nothing picked went back by itself, and takes none.
    5.  *The connection is deleted*, from its own *Actions* menu.

    **A wiping entry started by mistake** is answered by another reset at
    once: the wipe comes after the kernel and the first services, and a
    reset ahead of it loses nothing. The menu is taken again from step 3,
    and before the node answers, `etcd members` on the other two gives
    the ID they list for it. A node whose own row of `etcd status` then
    carries that ID under `MEMBER` was not wiped, and step 4 is next. With
    no row yet, step 4 waits: a wiped node can take half an hour to join.
    One under another ID, or with no row 90 minutes after its last reset,
    is given up whatever it answers: a wiped node runs the configuration
    it was launched with, under a new identity (§3.1).

    **A node given up**, here or because §3 did not cure it: a control
    plane is replaced by §3.1, as a node that is up but given up, once
    the pin is settled. The worker comes last, so a rebuild (§3.2) would
    boot the release that failed on it, and it goes to the operator
    instead, with what §3 read.

    **The pin, once a node has gone back or been given up. Rule: where
    no other node runs the new release, the pull request that moved the
    pin is reverted before any node is replaced or rebuilt; where
    another runs it, the pin stays.** The pin names the image a replaced
    control plane or a rebuilt worker boots (declarative/physical.md §1,
    §3). The revert upgrades nothing. It leaves out `versions:kubernetes`
    and its digests (`_KUBERNETES_DIGESTS` in `tests/control_plane.py`),
    since the chain does not take Kubernetes back (§2.9). Where the pin
    went in under `staged`, it is given up as §2.7 says, with the mode
    left there. With a node down the revert's chain fails at `physical`'s health gate, and
    §3.1's `up`, from a checkout that holds the revert, applies both. The
    revert's plan leaves the cluster's roots as they are, since the
    program ignores a change of the machine secrets' `talos_version`
    (declarative/physical.md §2). A plan that would replace the secrets
    fails, since they are protected. It means that option is gone from
    `TalosCluster`, and the cure is to put it back. Pulumi's advice to
    take the protection off is not followed: that draws every root of
    the cluster anew. Where the pin stays, a node that went back is
    recorded on an issue of its own, and upgraded once its cause is cured
    or at the next release.

    What Talos does here is read at v1.13.9 and v1.14.9 (`talos/upgrade.go`,
    `lifecycle/container.go`, `machined/main.go` and `revert.go`), its
    boot menu in `sdboot/sdboot.go`, `imager.go` and the `boot.c` of
    `systemd-boot` v259.5 and v261.2, and what etcd does at v3.6.12
    (`schema.Validate`, `MustDetectDowngrade`). **Not established, and
    read by the first run that meets it:** Talos going back by itself;
    `rollback`, through `systemd-boot` on a cloud node and through GRUB
    on the worker; etcd's downgrade under Talos; the boot menu at a
    control plane's console, its keys, and the names and order of its
    entries; and a revert of the pin, with its chain and its plan of
    `physical`, which is to hold the images, each node's configuration
    apply, and nothing else but a client certificate's renewal that fell
    due (declarative/physical.md §2).

    **After the Talos upgrade, and again after `upgrade-k8s`, each
    control plane's CPU weights are read** (cluster/nodes.md §1.1): by
    hand after the Talos upgrade, and by the chain's report after
    `upgrade-k8s` (§2.9). The
    control plane's reservation keeps `/podruntime`, the group etcd runs
    in, ahead of the pods through two upstream formulas, the weights
    Talos gives its own groups and the one the kubelet gives
    `/kubepods`, and either release can move them. On each control
    plane:

        for g in init system podruntime podruntime/etcd podruntime/kubelet podruntime/runtime podruntime/shim kubepods; do printf '%s ' "$g"; mise x -- talosctl -n <node> read "/sys/fs/cgroup/$g/cpu.weight"; done

    With 1000m reserved on a two-core node the formulas give `init` 79,
    `system` 59, `podruntime` 79, `podruntime/etcd` 79,
    `podruntime/kubelet` 39, `podruntime/runtime` 39, `podruntime/shim` 20
    and `kubepods` 39. `podruntime/shim` is there from Talos v1.14 on. A
    reading that differs means a formula moved: the share
    `/podruntime` keeps against saturating pods is derived again from
    what was read, and a share under nodes.md §1.1's 1.34 cores goes to
    the operator with the reading.
-   **§2.2 Cilium upgrade.** Trigger: chart PR. Gist: the riskiest
    bump in the system — before merge, re-run the affected subset of
    the bootstrap verifications on the preview environment of one
    node (LB-IPAM node-IP pools, reserved-IP NAT, MTU over KubeSpan,
    ExternalAuth fail-closed); merge deploys; watch the
    Envoy/agent rollout complete before calling it done. The preview
    run also reads whether the new version serves a TLS passthrough
    listener on an exact hostname beside an HTTPS listener on a wildcard
    that matches it, on one port: where it does, the `PortRedirect`
    layer is removable and the discovery server's row becomes the
    `Passthrough` it stands in for (the comment on the pin in
    `versions/k8s-base.yaml`,
    [Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).

    **Before the merge, every node is `Ready` and none is cordoned.**
    `mise x -- kubectl get nodes` prints `Ready` for each, the worker
    among them, and `Ready,SchedulingDisabled` for none. With a node down
    or cordoned, the chain fails in `plan-physical`, at `physical`'s
    health gate (declarative/physical.md §2), and the roll never starts.
    Until the roll is done, no Talos upgrade (§2.1) or reboot of a node
    starts, since each takes a control plane down beside the one the roll
    is on.

    **Then the new images are pulled to every node, one node at a time.**
    A DaemonSet stops the old pod before the new one's image is pulled, so
    a pull during the roll lengthens what closes below, and the agent's and
    Envoy's can fall on two control planes at once. This prints the three
    images, the agent's, Envoy's and the operator's, with `<version>` the
    chart's:

        mise x -- helm template cilium oci://quay.io/cilium/charts/cilium --version <version> | grep -oE 'quay\.io/cilium/[^"]+@sha256:[0-9a-f]{64}' | sort -u

    Each goes to each node by the next command, with `<node>` the address
    `talosctl` names the node by, and the kubelet then finds it there:

        mise x -- talosctl -n <node> image pull <image>

    A pull writes to the disk etcd syncs to. So before the next control
    plane has its turn, the one just pulled prints etcd's member list
    (§2.7 step 1), by `timeout 20 mise x -- talosctl -n <node> etcd members`.
    The leader comes last, once `mise x -- talosctl -n <node> etcd
    forfeit-leadership` has moved the lead off it and that step's
    `etcd status` names another.

    **The roll.** `Up k8s-base` updates the agent's DaemonSet, Envoy's
    and the operator's Deployment beside each other. Each DaemonSet
    replaces the pod of one node at a time and goes on once the new pod
    is ready (cluster/nodes.md §1.2), in an order that is the
    controller's. The two rolls do not wait for each other, so they can
    be on two nodes at once. Each of the three is done when its command
    returns:

        mise x -- kubectl -n kube-system rollout status daemonset/cilium
        mise x -- kubectl -n kube-system rollout status daemonset/cilium-envoy
        mise x -- kubectl -n kube-system rollout status deployment/cilium-operator

    **A node's front closes while its Envoy is replaced.** The old pod is
    killed after 1 s with the connections it carries, and new ones to that
    node fail until the new pod has its listeners from the agent. With the
    image on the node, each pod was ready again within 7 to 11 s on
    2026-12-30. Where the agent of the same node is away as well, Envoy
    waits for its listeners until that is back. The balancer checks a node
    every 10 s and takes it out after three failures, OCI's defaults, so on
    a cloud node visitors meet the gap, and on the worker the home does.

    **It closes to new connections once more as the node's agent is
    replaced.** A starting agent drops the rules that hand a connection to
    Envoy, and puts them back once Envoy has confirmed its listeners. Until
    then a new connection to a Gateway at that node, `wan-gw` on the worker
    among them, gets no answer, and an open one goes on. In a trial of one
    node that was about 1 s with one route, and up to 3.6 s with 40 routes
    and 70 pods. Upstream has seen 32 s on a busy node, and past 30 s the
    balancer takes a cloud node out. Cilium v1.20.6 lacks the change that
    ends this, cilium/cilium#50320. A raw port is served on throughout.

    **While the worker's agent is replaced, the home network has no route to
    any `lan` address** either: `lan-gw`, `media-gw` and the raw ports beside
    them. The agent holds the BGP session that announces them and withdraws
    them as it stops. With the image on the node they are back about 10 s
    later, by a trial of one node against a routing daemon of the gateway's
    kind.

    **A mover of VolSync on a node whose agent is away does not find the
    bucket**, since the policy it runs under sends its DNS through the
    agent. It can fail then, and VolSync runs it again. A roll away from the
    schedules of `conventions.backup`, 03:00 UTC daily and 04:00 UTC on
    Sundays, meets none.

    **Each control plane's disk takes the images beside etcd, the
    leader's among them.** `EtcdDiskStall` (§8.1) can fire for each, and
    a stall of the leader's disk pauses the API's writes for the stall, or
    until another member is elected (cluster/nodes.md §1.2, rule 1).
    Either is expected while the images are pulled, before the roll or in
    it.

    **It takes under six minutes over the four nodes, by estimate.** The
    figure it rests on is read: on the rebuild of 2026-12-20 both pods
    were available on every node within 81 s of the first DaemonSet's
    creation, their pulls and a stall of etcd included. Four nodes in
    turn, with a few seconds each for the old pod to stop, are the
    estimate. Of the 81 s, 43 came after the last agent's image was on
    its disk, so a roll that pulls nothing, its images on the nodes
    already, is estimated at about three minutes.

    **The `up` waits ten minutes for each DaemonSet's whole roll**, the
    provider's default (`provider/pkg/await/daemonset.go` in
    `pulumi-kubernetes` v4.35.2), well inside the `Up` step's own bound
    of two hours. A roll that takes longer, at more than 150 s a node,
    fails `Up k8s-base`, and `Up apps` is skipped, while the roll itself
    goes on in the cluster. `WorkloadShort` (§13.3) can fire past ten
    minutes too. Once the commands above return, the chain is dispatched
    from `main`, and the failed run is not run again (framework/ci.md
    §3.4):

        mise x -- gh workflow run deploy.yml --repo Aetf/kluster

    **Where `rollout status` stays at one count**, two readings say why:

        mise x -- kubectl get nodes
        mise x -- kubectl -n kube-system get pods -l 'k8s-app in (cilium, cilium-envoy)' -o wide -L controller-revision-hash

    -   **Every node is `Ready`, and a new pod is not.** The new version
        does not start on that node, and the nodes after it keep the old
        one. §13.3 step 2 reads the pod. A pull request that moves the pin
        back replaces only the pods that took the new version.

        **An agent that has not become ready within two minutes goes back
        by hand first.** On the worker the home has no `lan` address until
        an agent runs there, and the pull request alone takes 20 minutes or
        more. Its log is saved, and then the old version is put back. Where
        the pod hangs in a container that runs before the agent's, the log is
        empty, and `describe pod` says what it waits for:

            mise x -- kubectl -n kube-system logs <pod> -c cilium-agent > <file>
            mise x -- kubectl -n kube-system rollout undo daemonset/cilium

        It is asked once: a second `undo` goes forward to the new version. In
        a trial the front answered again 21 s later, the old agent beside an
        Envoy and an operator of the new version. The undo puts back the
        pod's template alone, and `cilium-config` stays the new chart's. The
        trial's two charts had the same one, so an old agent on changed
        settings is untried. An `up` that still waits for the roll then ends
        green, though the pin names the new version.

        **Until the pin is back, no other run of the chain may reach
        `k8s-base`.** Its `up` makes no preview, takes the fields over from
        `kubectl` and rolls the new version out again. So `main` is held at
        once, on the bump's issue, opened again if the merge closed it:

            mise x uv -- uv run dispatch hold <issue> 'Cilium went back by hand, and its pin goes back next'

        The hold stops no run that is made already. This lists the runs that
        are not over, and each is cancelled except the one with the roll:

            mise x -- gh run list --workflow deploy.yml --repo Aetf/kluster --json databaseId,status,displayTitle --jq '.[] | select(.status != "completed")'
            mise x -- gh run cancel <id> --repo Aetf/kluster

        The pull request that moves the pin back names that issue and lands
        under the hold. Until then the preview of any other pull request is
        red, by a conflict with `kubectl`. A later bump goes as any other.

        None of this passes through a `lan` address: `kubectl` reaches the
        API at the balancer, the gateway answers the home's DNS, and the
        chain runs at GitHub.
    -   **A node is down.** Its pod is the one that may be unavailable, so
        the roll replaces no other, and it goes on by itself once the node
        is back. Until then every run of the chain fails in
        `plan-physical`, so nothing else deploys. §3's `NodeNotReady`
        brings the node back, and §3.2 rebuilds a worker.
    -   **A control plane is lost** (§3.1). Its `kub delete node` takes
        the node out of the count, and about a minute later the roll goes
        on, onto the two control planes left. etcd then has no member to
        spare, so each pull that stalls a disk stops the API's writes
        until it ends. The recovery's `physical up` waits for the commands
        above to return.

    Where the new version cannot wait for the node, the other nodes take
    it by hand, one at a time, each with both its new pods ready before
    the next. With a control plane down, each pull on another one is on a
    disk the quorum needs, as above:

        mise x -- kubectl -n kube-system delete pod -l 'k8s-app in (cilium, cilium-envoy)' --field-selector spec.nodeName=<node>
        mise x -- kubectl -n kube-system get pods -l 'k8s-app in (cilium, cilium-envoy)' --field-selector spec.nodeName=<node>

    The DaemonSet makes each deleted pod again at the new version. The
    chain is dispatched once every node is `Ready` again.

    **A ready Envoy may still refuse every request.** Its probes read none of
    Cilium's maps, and without the map of identities it answers each
    request at a Gateway with a `500` of its own. The roll goes on past
    such a pod. `FrontErrors` (§13.9) names the node, about 15 minutes
    after the fault began, by when the roll can be over. `RouteErrors` stays
    silent, since it counts what backends answer, and none was asked, and
    the authentication canary passes, since the gate's filter stands ahead
    of the one that refuses. So the front is read at each node, once its new
    pod is ready, with `<node>` the node's name in Kubernetes. A command that
    prints neither a status nor a count is no reading, and a node that shows
    the fault goes to §13.9 step 3:

    -   **A cloud node**, by the node check at the node's own address, from
        a machine with IPv6. It prints `200` where the node serves, and
        `500` is this fault. Any other status is not: the check also fails
        where the node's path to the home site does, and `000` is no answer
        at all, from a front that does not listen or to a machine with no
        IPv6. The balancer asks the same and takes a node that fails out of
        rotation, unless every node fails (declarative/physical.md §1):

            G=$(mise x uv -- uv run ci-stack physical stack output node_guas --json | mise x -- jq -er --arg n <node> '.[$n] // error("no node is named \($n)")') &&
            curl --noproxy '*' -sS -o /dev/null -w '%{http_code}\n' "http://[$G]/kluster-node-check"

    -   **The worker**, by a name of `lan-gw` and one of `media-gw`, asked
        at home. No other node answers for these. Each prints the address
        of its front and a status, and a `500` at both is this fault:

            for n in ups tube; do curl --noproxy '*' -sS -m 20 -o /dev/null -w "$n %{remote_ip} %{http_code}\n" "https://$n.unlimited-code.works/"; done

    -   **Either**, by the pod's log, with this count of the two lines the
        fault writes there. It passes at `0`, and a read that prints no
        count is no reading:

            log=$(mise x -- kubectl -n kube-system logs "$(mise x -- kubectl -n kube-system get pod -l k8s-app=cilium-envoy --field-selector spec.nodeName=<node> -o name)") && grep -cE 'Cannot open ipcache|Unknown local Ingress IP' <<<"$log"
-   **§2.3 State-backend lifecycle** — owned by
    physical/state-backend.md §7 (pointer, not a copy).
-   **§2.4 CNPG major upgrade** — owned by workloads.md §4
    (pointer).
-   **§2.5 The cluster credential's copies, `KubeconfigCopyExpiring`.**
    Trigger: `KubeconfigCopyExpiring`, a `routine` alert that fires
    `conventions.cluster.KUBECONFIG_ALERT_MARGIN`, fourteen days, before
    the client certificate in `k8s-base`'s copy of the cluster-admin
    kubeconfig expires (`components.monitoring.rules.kubeconfig_copy`).
    The certificate lives a year. The Talos provider's `Kubeconfig`
    resource issues it again by itself in whichever `physical` apply
    runs within its renewal window of that expiry,
    `conventions.cluster.KUBECONFIG_RENEWAL`, 720 hours, which `physical`
    sets on the resource; a refresh never does. So the copies in
    `k8s-base`'s and `apps`'s configuration go stale about once a year,
    and the alert fires inside the window, where the apply below issues
    a new certificate.

    Earlier signs: from the moment the window opens, every
    `plan-physical` plans an update of `<cluster>-kubeconfig`, so a chain
    run waits on it at `up-physical`'s reviewer gate, and the weekly
    drift run's `drift-physical` job fails on it. Both are the renewal
    window, not drift.

    Act, on a workstation that opens the kit (credentials.md §2.1):
    `credentials derived sync --only kubeconfig`. If it writes `Pulumi.k8s-base.yaml` and
    `Pulumi.apps.yaml`, merge a pull request that commits both. The merge
    is the `up` of both stacks, whose Environments take no reviewer, and
    that of `k8s-base` moves the rule's threshold a year on, which resolves
    the alert. If it writes neither, `physical` has not issued a new
    certificate: approve the `up-physical` a chain run is waiting on, or
    start one with `mise x -- gh workflow run deploy.yml --repo
    Aetf/kluster` and
    approve it, then run the sync. The sync may follow any approval of
    that step at once; the alert is for the time it did not.

    The same run renews the workstation's copy, the kubeconfig at
    `$XDG_CONFIG_HOME/kube/kluster` that `kubectl`, `perf` and `drill`
    read, which it writes `0600` and leaves alone where it already holds
    the value (credentials.md §4.4). A stack already holding the current
    value as a secret is left alone, so a run writes only what changed.
    A stale copy keeps opening the cluster only while the certificate it
    carries is valid, its authority still trusted, and the server it
    names still the cluster endpoint. Past that, both
    stacks fail to reach the API server, or to authenticate to it, until
    the copy is made. That is a provider error, not the programs' own refusal of the
    copy (`kluster.lib.k8s.kubeconfig_from`,
    `client_certificate_expiry`), which refuses it by its form and never
    by its certificate's date: one
    that is absent, blank or the unknown sentinel, and, in `k8s-base`,
    one that is no YAML or carries no embedded client certificate.
    The copy in `apps`'s configuration is not watched apart from
    `k8s-base`'s: the same run writes both, into files one pull request
    commits, and a file left out of it shows at `apps`'s first apply
    after the old expiry, as a failed chain run. Two events break both
    copies at once, and no expiry rule sees either: replacing the
    cluster's PKI, and moving the cluster endpoint, whose old address
    every copy names as its server. Each runs the sync as a step of its
    own. For a moved endpoint that step follows the apply that moves it,
    which replaces the `Kubeconfig` (declarative/physical.md §2). The
    runbook of such a move is §3.9. The whole-cluster rebuild (§3.5)
    keeps the PKI and the endpoint, so both copies open the rebuilt
    cluster as they stand. In a bring-up the first copy
    waits for the readings that need no network plugin
    (physical/gateway-cutover.md §8.1) rather than following
    `physical`'s first `up`: the commit of both stack files is an `up`
    of `k8s-base` and `apps` (credentials.md §4.1, stage 10), and those
    readings run before Cilium exists.
-   **§2.6 syncthing and its discovery server.** Trigger: a pin PR of
    `versions:image-syncthing` or `versions:image-stdiscosrv`. Gist:
    the NAS's instance announces the names it is dialed at through
    listen addresses it never binds, which syncthing's source announces
    all the same, its documentation does not state, and upstream calls
    inadvertent
    ([syncthing#8445](https://github.com/syncthing/syncthing/issues/8445)).
    `tests/test_syncthing_announcement.py` holds it in the pin PR's
    checks: it runs the two pinned images together, the instance on the
    configuration the component renders, and reads the names back from
    the server. The lean has ended where the names are missing from the
    server's record, and where there is no record and the failure gives
    the instance's `discoveryStatus` as `400 Bad Request`, which is the
    server refusing every address. The bump then waits until the
    component states the names another way, or the devices name the
    instance's addresses themselves, rfc-008 §4.1's fallback. Any other
    failure is the case's own arrangement, to be repaired there.

    What the case does not read is the deployed pair. That reading is a
    lookup of the instance at the discovery server after the bump's
    `apps` apply, since both sides log an announcement at `DEBUG` alone.
    When it is taken depends on the pin:

    -   **syncthing's bump** replaces the instance's pod, which
        announces within seconds of its start. The server adds what a
        device announces to what it holds, and keeps an address for two
        hours after the last announcement that named it
        (`addressExpiryTime`, `cmd/stdiscosrv/main.go`), so until then the
        names in the answer can be the replaced pod's, and the reading is
        taken two hours after the bump.
    -   **The discovery server's bump** replaces the server's pod, whose
        database is an `emptyDir` and starts empty, as it does whenever
        that pod is replaced, a renewal of its certificate included.
        Each device whose last announcement succeeded, the instance
        among them, announces again when the `Reannounce-After` it was
        answered with runs out, 40 to 70 minutes after that announcement
        at v2.2.0 (`cmd/stdiscosrv/main.go`), so the database fills over
        that time. A device announces sooner when it starts, when the
        addresses it announces change, or five minutes after an
        announcement that reached no server (`lib/discover/global.go`).
        One the server refused is made again after 30 to 45 minutes, as
        its `Retry-After` says, which the pinned syncthing waits out even
        where its addresses change. Nothing at the server brings an
        announcement forward. The reading is taken once the instance has
        announced.

        Until a device has announced, a lookup of it answers `404`, which
        is no reading. A client that looks it up in that time keeps the
        `404` for as long as its `Retry-After` says, around half an hour
        from a server just started, so it can go on not finding the
        device for that long after the device has announced. A connection
        that stands is not affected, and neither is a device whose
        address the client holds as a static one; any other shows as
        disconnected until one side finds the other. To have the instance
        announce at once, restart it:

            mise x -- kubectl -n syncthing rollout restart deploy/syncthing

    The lookup names the instance by its device ID, which its interface
    shows under Actions, Show ID. It is taken at each front, the
    balancer's address and the LAN VIP, so that a workstation at home,
    where the name resolves to the LAN VIP, still reads both:

        curl --noproxy '*' -sS -w '\n%{http_code}\n' --resolve 'syncapi.<primary zone>:8443:<balancer address>' 'https://syncapi.<primary zone>:8443/v2/?device=<device ID>'
        curl --noproxy '*' -sS -w '\n%{http_code}\n' --resolve 'syncapi.<primary zone>:8443:<LAN VIP>' 'https://syncapi.<primary zone>:8443/v2/?device=<device ID>'

    Each answers `200`, with `tcp://syncapi.<primary zone>:22000` and
    `quic://syncapi.<primary zone>:22000` among `addresses`; the
    instance's pod address, its STUN address and a `relay://` beside
    them are expected. A lookup that answers `200` without the names is
    the lean broken.

    No test sees syncthing gain an option that states an address to
    announce, so syncthing's bump reads its release notes for one. Where
    the new syncthing takes it, the named listen addresses are removable
    with their case, and the component renders that option instead
    (`kluster.components.apps.syncthing`, the comment on the pins in
    `versions/apps.yaml`).

    syncthing's bump also reads `FolderConfiguration.Copy` in upstream's
    `lib/config/folderconfiguration.go` at the new tag. While it copies a
    folder's `Devices` and `Versioning` and leaves `XattrFilter.Entries`
    sharing the defaults' array, a folder of the instance holds the
    defaults' attribute filter entries or none, since its interface saves
    a folder whose entries differ with another folder's (the comment on
    the filter in the component's `templates/config.xml.j2`). Once `Copy`
    copies the entries, that constraint is removed with its statements:
    this paragraph, that comment's paragraph on it, and the sentence on
    the filter in the component's docstring.

    It reads as well that `startup`, in upstream's
    `lib/syncthing/syncthing.go`, still drops the index IDs ahead of setting
    its API up. The instance's start script takes an answer of the API as
    the sign that the drop is done, and no test holds that order (the
    component's docstring).
-   **§2.7 A change a node takes only when it boots.** Trigger: a change
    to `cluster.etcd` in the control planes' patch
    (`components.talos.control_plane_patch`) that `physical` has
    applied; a change to the `blockio` class file, which a rate or the name
    of `conventions.ETCD_DISK_WRITER` makes (cluster/nodes.md §1.2); or an
    `up` of `physical` that a node refused (below). Gist: no apply reboots a
    node or restarts an etcd member (declarative/physical.md §2, "No
    apply reboots a node" and "etcd's heartbeat and election timeout"),
    so the control planes are rebooted one at a time, the leader last,
    and only once it has handed its role to a member already on the new
    configuration. While the reboots of a change to `cluster.etcd` run,
    the members carry different values, which etcd's tuning guide warns
    against, so they run back to back. Each command
    runs from the root of the checkout and names a control plane by the
    address `talosctl` names it by.

    **The `up` that carries such a change succeeds, and no node runs it.**
    The node answers that it applied the configuration, its configuration
    is the new one, and the next plan is empty. So step 4 is read first,
    right after that `up`: what it prints is what the node runs, and it
    prints the old value. The change is recorded as live once step 4 prints
    the new value on every node that it concerns, and not before.

    1.  **Read the members**, in two readings.
        `timeout 20 mise x -- talosctl -n <cp1>,<cp2>,<cp3> etcd status`
        lists three rows, each naming the same `LEADER`, `false` under
        `LEARNER` and no `ERRORS`, and the leader is the row whose
        `MEMBER` and `LEADER` match. It prints no row at all where one of
        the three does not answer, which the second reading names.

        **The status does not say that a member can hold the quorum.**
        etcd answers it from memory, and the loop that would drop the
        leader is the one that waits on the disk, so a member whose disk
        hangs goes on naming its last leader, with no error. So **no
        control plane is taken down until each one that stays up has
        printed etcd's member list**:

            for n in <cp1> <cp2> <cp3>; do echo "$n"; timeout 20 mise x -- talosctl -n "$n" etcd members || echo "$n: no list"; done

        It passes where the list follows each address, a row per control
        plane and `false` under `LEARNER` on every row. Anything but a
        pass of both readings stops the run.

        A member prints its list only once a majority has confirmed the
        leader and the member itself has applied every write committed by
        then (`linearizableReadLoop` in `v3_server.go`, etcd v3.6.14). One
        list says that there is a quorum. It takes one from each member that
        stays, with the leader among them, to say that they still make one
        without the node that goes: read through a leader that goes, the
        lists say that each member reaches that leader, and not that they
        reach each other. So a node that leads hands over first (step 3).
        A section that takes a node down which is itself at fault asks the
        others alone, in both readings, and one with the setup of §3.1 has
        `ask -n <address> etcd members` for the same call under the same
        bound.

        Each address is asked by itself, because a call that names
        several prints nothing until all have answered, and exits zero
        where one of them refused. What stands in the place of a list
        says what the member is:

        -   *`etcdserver: no leader`*: it is cut off from its peers, or
            the quorum is lost, which is §8.2's step 3.
        -   *`etcdserver: rpc not supported for learner`*: it is still
            joining, and is asked again until it is promoted.
        -   *`code = Unavailable`*: the node's machine API does not
            answer, which is §3's step 2.
        -   *`context canceled`*, under `Signal received, aborting`:
            `timeout` ended the call. etcd fails such a read after 15 s
            (declarative/physical.md §2), after which Talos's client only
            asks again, and never fails it where the member's database
            hangs, so without the bound the command stays. Both readings
            are taken again a minute later, of that address alone and
            `etcd status` under the same `timeout`. A member that again
            prints no list is one of these:

            -   **Not running**, where `service etcd` does not read
                `Running`. It holds up no quorum, and step 3 of §3 reads
                why.
            -   **Stuck**, where its row names a leader and no error but
                an alarm, with the same `RAFT INDEX` on two reads of its
                own row, a minute apart. It takes no write, so it holds up
                no quorum, and step 3 of §3 reboots it. An index that
                moves is a member behind in applying, and it is asked
                until its list comes.
            -   **Silent**, where it prints no row either. A member whose
                database alone hangs reads so and still takes writes into
                its log, so it may be one that holds the quorum, and it
                may lead. Step 3 of §3 says when it is rebooted. A leader
                that is silent cannot hand over, and before it goes
                `get kubespanpeerstatuses` on each member that stays shows
                its link to the others that stay up (§3, step 4). Where the
                machine does not answer either, step 2 there comes first.
    2.  **Reboot each control plane that does not lead, in turn**:
        `mise x -- talosctl -n <cp> reboot --drain`, which cordons the
        node, evicts its pods, reboots it and lifts the cordon. It returns
        once the node is up and ready, which Talos reads with etcd
        running but not necessarily past its first quorum check, so
        `mise x -- talosctl -n <cp> service etcd` then reads
        `HEALTH OK`, and step 1 passes again, both of its readings, and
        names the leader, before the next reboot. `HEALTH OK` can take a
        check or two, 20 s apart: `?` is a check not yet finished and is
        read again, and a `Fail` that persists stops the run. A control
        plane that has taken the lead meanwhile is the one step 3 moves
        and reboots last. A reboot that does not come back ready stops the
        run, with the other two members holding quorum. A drain that fails
        exits before the reboot and leaves the node cordoned: the run
        stops there, and `mise x -- kubectl uncordon <node>` lifts the
        cordon, with `<node>` the node's Kubernetes name.
    3.  **Move the leader off, then reboot it**:
        `mise x -- talosctl -n <leader> etcd forfeit-leadership`, which
        prints nothing. Step 1 then passes again, with another member
        named as the leader on every row; a row still naming `<leader>`
        means the move did not take, and the command is run again. Then
        `mise x -- talosctl -n <leader> reboot --drain`, and
        the checks of step 2 after it. etcd hands over by itself as it
        stops, but only after closing its client listeners, which can
        outlast the 10 s Talos gives it before killing it, and a leader
        killed that way leaves the cluster with none for an election
        timeout or more.
    4.  **Read what each node runs**, ahead of step 1 and again after the
        reboots. For each control plane,
        `mise x -- talosctl -n <cp> processes | grep -- '/usr/local/bin/etcd'`
        prints etcd's command line, which carries every flag of
        `cluster.etcd.extraArgs` as `--<flag>=<value>`. The
        `blockio` class is read off the file, on each control plane, and on the
        worker as well where the class's name changed:
        `mise x -- talosctl -n <node> read /var/lib/blockio/classes.yaml`.

        **The file does not say what containerd loaded**, since nothing
        makes containerd wait for it (declarative/physical.md §2). So the
        caps are read in a running container too: in a pod of the class on
        that node, `cat /sys/fs/cgroup/io.max` prints them after `wbps=` and
        `wiops=`. This lists the pods, each after its node:

            mise x -- kubectl get pods -A -o json | mise x -- jq -r '.items[] | select(.metadata.annotations["blockio.resources.beta.kubernetes.io/pod"]) | "\(.spec.nodeName) \(.metadata.namespace)/\(.metadata.name)"'

        A node that holds the new file and runs the old caps, or refuses its
        pods of the class, is rebooted once more, by step 2.

        The worker is rebooted by step 2's `reboot --drain`, once the
        control planes are done.

    **A change can be held back until each node's reboot**, by `staged`,
    where landing on every node within seconds would do harm, as one that
    restarts the API servers or containerd does. It takes two pull requests:

    -   *The first* makes the change and sets `APPLY_MODE`
        (`components.talos`) to `staged`. Its plan reads `applyMode:
        "no_reboot" => "staged"` on every node, and its `up` stores the
        document on each and reboots none. Every run of `physical` warns
        that changes wait, until the mode is set back.
    -   *The control planes are rebooted* by the steps above. The worker
        follows, by step 2's `reboot --drain`, where its own document
        changed. Each node is read for the change before the next goes.
    -   *The second* sets the mode back to `no_reboot`, once every node has
        been read. Its `up` is no proof: a node that has not booted with the
        change takes it at once. Any other change to a node's configuration
        that merged meanwhile is stored too, and lands with this `up`.
    -   *To give the change up* once a node has rebooted into it, a pull
        request takes the change back and leaves the mode at `staged`.
        Each node that has not rebooted then holds its old document again.
        Each that has is rebooted once more by the steps above, and the
        second pull request follows. A revert that sets the mode back as
        well lands on every node at once.

    **A node that refuses an apply** stops `up-physical` within seconds. On
    Talos v1.14 it does so for a document that does not validate, whose
    field the error names, and the pull request is mended. On v1.13, which
    a node runs until its upgrade and again after a `rollback` (§2.1), it
    also refuses a change that it takes only at boot, and the rest of this
    section is for that. The provider does not ask again, and the run
    prints the error without the lines that differ, which can carry the
    node's secrets (declarative/physical.md §2):

        error: [ERROR] rpc error: code = InvalidArgument desc = this config change can't be applied in immediate mode
        withheld: the rest of an answer that can quote a configuration and the secrets in it; docs/operations.md §2.7 says how to find the lines
        error: Error applying configuration: rpc error: code = InvalidArgument desc = this config change can't be applied in immediate mode
        withheld: the rest of an answer that can quote a configuration and the secrets in it; docs/operations.md §2.7 says how to find the lines

    The error names no node. The timing at the end of the step's log does:
    the last `ConfigurationApply` it lists is the refused one,
    `<cluster>-<node>-config`.

    Nothing was written on that node, and no node after it was asked.
    The nodes before it, the control planes in order and the worker last,
    have taken the new document. No node was rebooted, and no stack after
    `physical` was applied. A step of the plan that does not wait on the
    applies may have been made, and a Kubernetes upgrade that ran ahead
    of the `up` stands (§2.9). The lines that differ are of a change the
    node holds for its next boot, or of the change that merged, and this
    says which of the two it is:

        mise x -- talosctl -n <node> get machineconfig persistent -o jsonpath='{.spec}' | mise x -- talosctl -n <node> apply-config --mode no-reboot --dry-run -f /dev/stdin

    It asks the node, writing nothing, whether it would take live what it
    has stored for its next boot. Its answer can carry the node's
    secrets, so it stays on the terminal.

    -   **It prints the same refusal**: the node holds a staged change,
        whose reboot is outstanding, and the lines are in this answer.
        Every node is asked, and each that refuses is rebooted by the
        steps above. Then the chain runs again from `main`, `mise x --
        gh workflow run deploy.yml --repo Aetf/kluster`, and its
        `up-physical` is approved. The node takes the document it
        refused, unless the merge changes such a field itself, which the
        command then says, and the nodes after it are asked.
    -   **It prints `Applied configuration without a reboot (skipped in
        dry-run)`**, or `no configuration data read` under a
        `persistent` that is not found: the node holds nothing staged,
        and the change that merged is itself one Talos takes only at
        boot, so the lines are those it changed. Where the pull request
        does not show them, as for a pin that moved the base the provider
        generates, this marks each field that moved, with its old value
        and its new one:

            mise x uv -- uv run ci-stack physical preview --diff --show-secrets

        It prints every secret of the plan as well, so it runs on the
        operator's own terminal alone, and never in CI. Then a pull
        request sets the mode to `staged`, as above, or takes the change
        back.
    -   **Anything else**, such as `Unavailable` ahead of `no
        configuration data read`, is a node that has not answered, and it
        is asked again.

    Asked of every node on v1.13 before an `up-physical` is approved, the
    same command says whether one would refuse for a change it already
    holds. A node on v1.14 always prints `Applied configuration without a
    reboot`, which says nothing of what it holds.
-   **§2.9 Kubernetes behind its pin, the `kubernetes` issue.**
    Trigger: the `kubernetes` issue in the ops repository, which the
    deploy chain writes when `plan-physical` reads the cluster behind
    `versions:kubernetes`, or reads no answer from the API server while
    the pin differs from the release `physical` last applied; or the
    weekly drift check's `drift-physical` job failing at its step *Read
    Kubernetes against its pin*. Gist: Kubernetes moves to its pin in
    the chain, on `up-physical`'s approval, never by hand.

    **The reading.** `kubernetes-upgrade`
    (`kluster.scripts.kubernetes_upgrade`) reads the image tag of
    `kube-apiserver`, `kube-controller-manager` and `kube-scheduler` on
    each control plane, off their static pods, which is how `upgrade-k8s`
    detects the cluster's version, and each node's kubelet version, which
    is what it waits on for each node. It reads them against the pin, the `kubernetes_version` output
    of `physical`, the Talos release each node runs and the Kubernetes
    release the pinned Talos release defaults to (`talosctl images
    default`). It runs after the preview in `plan-physical`, as the
    first step of `up-physical`, and in `drift-physical`, and finds one
    row:

    | Finding | When | `plan-physical` | `up-physical`'s step | The drift check |
    | --- | --- | --- | --- | --- |
    | At the pin | Every component runs the pin | The preview's verdict | Nothing | Passes |
    | Behind | Every component runs the pin or an earlier release, and one runs an earlier one | `step` whatever the preview found, and the `kubernetes` issue | The upgrade, after its checks | Fails |
    | Ahead | A component runs a release after the pin | Fails, with no plan to approve: the apply would write older images with none of the upgrade's checks, and `upgrade-k8s` takes no path onto an earlier minor | Refuses before the apply | Fails |
    | Unread | The API server does not answer | With the pin moved, `step` and the issue, since the apply would move Kubernetes; otherwise the preview's verdict | With the pin moved, refuses before the apply; otherwise nothing, so `physical`, the layer a down cluster may need, still applies | Fails |
    | The pin trails the fleet | Every node runs `versions:talos`, every component the pin, and a minor after the pin's, up to that release's default, is not deferred | The preview's verdict | Nothing | Fails |

    **A minor that waits for another component is deferred by name**, in
    `DEFERRED` of the same module, with what it waits for. The pin may
    then trail the fleet by it, and by several, as far back as the Talos
    release supports. The drift check passes, and prints each deferred
    minor with its reason. It fails for a minor that nobody deferred. An
    entry goes in the pull request that moves the pin onto its minor.

    **What the issue says.** Each component's move and the nodes it runs
    on, then what approving does: `upgrade-k8s --to <pin>` restarts the
    API server, the controller manager and the scheduler on each control
    plane in turn, then the kubelet on each node, and applies Talos's
    bootstrap manifests again, the cluster DNS among them; etcd is not
    touched. Last is what applying those manifests again changes, each
    object by kind and name with its diff, read by `kubectl diff
    --server-side` as Talos's field manager, which writes nothing.
    Secrets are left out of that diff, and so are the objects the
    re-apply prunes. `plan-physical` runs no `upgrade-k8s`: at Talos
    v1.13.9 its `--dry-run` applies each control plane's configuration
    again, since the patch it makes for kube-proxy reports no skip in a
    dry run and the apply follows it (`patchKubeProxy` and `patchNodeConfig` in
    `pkg/cluster/kubernetes`). That apply would discard a configuration
    staged for a node's next reboot, and a plan writes nothing
    (framework/ci.md §3). The check for API resources the target
    release removes runs where `upgrade-k8s` runs, in `up-physical`,
    before it changes anything. One approval covers the upgrade and
    every other step of `plan-physical`'s diff, so the preview is read
    with it.

    **Act.**

    1.  **Read the issue and the run it names**: the moves, the
        bootstrap objects' diff, and `plan-physical`'s preview. An
        object the diff changes that this repository also declares,
        the `coredns` Deployment for one, is read against
        declarative/cluster-infra.md §2.
    2.  **Approve `up-physical`** in that run, or reject it. Rejected,
        nothing moves, and the next run of the chain asks again.
    3.  **The step's checks.** It refuses, changing nothing, while a
        node is not `Ready`, since `upgrade-k8s` waits on the rollout of
        the `coredns` Deployment; while a node holds a configuration
        staged for its next reboot, which the `NO_REBOOT` apply each
        patch makes would discard: its `persistent` machine configuration
        differs from its active one; and while a node's configuration
        cannot be read or does not parse, since it may hold a staged one.
        The report on the issue names the node. A node not `Ready` is
        §3's `NodeNotReady`. A staged configuration is taken by that
        node's reboot, one node at a time in the form §2.7 step 2 gives.
        A configuration that cannot be read is the node's Talos API not
        answering the runner through `physical`'s talosconfig: §8 reads
        the control planes, and `mise x -- talosctl -n <node> version`
        from the checkout tells a node that does not answer from a
        runner that cannot reach it. Then start
        the chain, `mise x -- gh workflow run deploy.yml --repo
        Aetf/kluster`, and approve its `up-physical`.
    4.  **The upgrade.** `upgrade-k8s` runs through one control plane,
        without Talos's documentation and examples in the documents it
        writes, so each stays as `physical` renders it. Before it
        changes anything, it refuses a target the Talos release on any
        node does not support, a path longer than one minor, and API
        resources still in use that the target removes. Its lines are
        in the step's log with every address replaced by the node's
        name. The command stops it inside the step's bound of an hour.
    5.  **The report**, a comment on the issue: every component's release
        after the run, and each control plane's CPU weights against the
        values §2.1 gives, a difference called out. A difference goes by
        §2.1's rule.
    6.  **A run that failed or stopped partway** leaves some components
        at the pin and the rest where they were, and the report carries
        the last lines. The configurations still name the pin, so the
        next run of the chain reads `behind` again, and its approval
        resumes: `upgrade-k8s` skips each component already at its
        target. Re-running the failed job does the same.
    7.  **Close the issue** once the report shows every component at the
        pin and the weights as derived.

    **A drift check that fails at the step** names its finding. Behind:
    start the chain with the command in step 3, whose plan writes the
    issue. The pin trails the fleet: open the pull request that moves
    `versions:kubernetes` by one minor, to the newest release of it that
    what runs in the cluster supports, or that defers the minor by name
    where something does not. The Kubernetes version row of §1 says what
    moves with the pin. Unread: the API server did not answer, and §8
    reads the control planes. Ahead: a pin moved back, or a component
    moved outside the chain, and the answer is a later pin.

    **A release that misbehaves after a run that succeeded** is answered
    by a later one, or on the operator's word by the one before. Onto an
    earlier minor the only path is Talos's manual procedure. Within the
    minor `upgrade-k8s` takes Kubernetes back as it brought it, by hand
    and ahead of the pin. This is what Talos's source says, and no run of
    it is recorded here.

    1.  With every node `Ready` and none holding a staged configuration
        (step 3 above),

            mise x -- talosctl -n <a control plane> upgrade-k8s --to=<earlier release> --with-docs=false --with-examples=false

        A run of the chain meanwhile reads `behind`, and its
        `up-physical` is rejected, since it would go forward again.
    2.  Then the pull request that moves the pin back, whose chain reads
        `at the pin`. Merged first, it reads `ahead` and stops in
        `plan-physical`.

    A kubelet that does not start on the new release is put back by itself
    first, since `upgrade-k8s` stops at one that is not healthy:

        mise x -- talosctl -n <node> patch mc --mode=no-reboot -p '{"machine":{"kubelet":{"image":"ghcr.io/siderolabs/kubelet:<earlier release>"}}}'

-   **§2.8 The controller's objects took new ids.** Trigger: a release
    of the Network application, the controller the UniFi resources of
    `physical` are declared against, that gives the controller's
    objects new ids and keeps the map from each old id to its new one,
    `config.id_mapping` in the controller's `unifi-network` database
    (PostgreSQL, on the device's port 5434). Its signal is
    `plan-physical` failing at the lookup of a recorded id, `get_network`
    answering `network not found` for
    `conventions.gateway.UNIFI_NETWORK_SERVER_LAN_ID` or
    `UNIFI_NETWORK_IOT_ID` (one of the two alone is a network deleted in
    the console and made again, whose new id is recorded in a pull
    request and nothing here runs; the policies sourced from it are off
    until that pull request's run, physical/gateway.md §4.2), or a
    refreshed
    preview of `physical`, the drift run's, planning the create of a
    UniFi resource the state already holds, which the refresh read as
    gone by its old id. The renumbering this runbook is written for is
    the move of the controller's store from MongoDB to PostgreSQL, whose
    old ids are MongoDB object ids, 24 lowercase hex digits: every
    pattern below matches that shape.

    Gist: nothing on the controller moves. `physical`'s state is
    rewritten once, offline, through the controller's own map, and the
    recorded ids in `conventions.gateway` move to their new values in a
    pull request of their own, from whose head the run goes. The
    URNs stand and only the ids move, so `aliases` do nothing; an import
    through the program would put every new id into the program, values
    that exist only for this move; and a refresh is what must not run
    (below). The export is taken without `--show-secrets`, so every
    secret stays the ciphertext it was, and `physical`'s state is in the
    state backend rather than committed, so the refusal of a `stack
    import` for a stack whose state is committed
    ([framework/pulumi.md](framework/pulumi.md) §3.3) does not reach it.
    The rewrite is a run with its record here, not code that stays.

    **Until the rewrite lands, no written refresh of `physical` that
    reaches its UniFi resources runs.** A refresh reads each resource by
    the id in state; an old id reads as absent, the refresh drops the
    resource from state, and the next `up` creates a second copy on the
    controller. The `pulumi up --refresh` of
    [framework/ci.md](framework/ci.md) §3.2 is such a refresh.
    `refresh-before-update` reaches only the network load balancer's
    backend sets, and the drift run's refresh is a preview's and writes
    nothing, so neither is one.

    Every command runs from the root of the checkout that holds
    `.credentials/`, with its working copy on the head of the pull
    request that moves the recorded ids. `ci-stack` refuses a working
    copy that does not hold the forge's `main`
    ([framework/pulumi.md](framework/pulumi.md) §3.4), and a workspace
    under `.claude/` as well, so the branch is first rebased onto the
    forge's `main` and pushed, and the checkout's working copy, whatever
    it holds, is then carried onto it rather than replaced, with
    `<branch>` the pull request's:

        jj rebase -b @ -d <branch>

    After the merge and the fetch that follows it, `jj rebase -b @ -d
    main` carries it back. The run's files go under `.claude/renumber`,
    and the device's database is read as its `postgres` user, with the
    query on standard input, in a session that cannot write and that
    exits other than 0 on a query the server refuses, so an empty answer
    is never a failed one. `before.json` is the whole state and the
    rollback until the merge; once the merge's apply has run it is
    neither, and the directory goes.

        R=.claude/renumber && mkdir -p "$R"
        gwsql() { ssh gw 'runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qXAt "port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on"'; }

    The census read under "The proof" below is taken here, ahead of step
    2.

    1.  **Prove the API's ids are the map's targets**, writing nothing:
        `mise x uv -- uv run ci-stack physical preview --diff`. It gets
        past `get_network`, and the zone ids it plans for the pair
        orders are the `id` of each zone's row, not its `external_id`:

            echo "select name, id, external_id from config.firewall_zone order by name;" | gwsql

        While the state still holds the old ids, this preview plans
        updates and replacements across the UniFi resources, each
        between an old id in state and its new one in the program or on
        the controller. That is the state step 4 rewrites, and no
        finding. A failure at `get_network` stops the run.
    2.  **Export**, with the deploy chain idle, as
        [framework/ci.md](framework/ci.md) §3.3 step 1 reads it:
        `mise x uv -- uv run ci-stack physical stack export --file
        "$R/before.json"`. A pending operation stops the run; the export
        of a state with none carries no `pending_operations`, and this
        prints `0`:

            mise x -- jq '.deployment.pending_operations // [] | length' "$R/before.json"
    3.  **Read the map**, one JSON object from each old id to its new
        one:

            echo "select json_object_agg(source, target) from config.id_mapping;" | gwsql > "$R/id-map.json"

    4.  **Rewrite**, with the pinned `jq`. Every string of a resource of
        a `unifi:` type or a `pulumi-python:dynamic/unifi_` type that is
        an old id, or holds one as a whole token, takes the map's target
        for it: the resource's id, the import id of an adopted object
        (`default:<id>`), the id of a zone pair's order (`default|<source
        zone>|<destination zone>`), and every input and output that
        carries another object's id. A resource of any other type is
        left as it is.

            mise x -- jq --slurpfile map "$R/id-map.json" '
              def mapped: gsub("(?<![0-9A-Za-z])(?<o>[0-9a-f]{24})(?![0-9A-Za-z])"; $map[0][.o] // error("unmapped id \(.o)"));
              .deployment.resources |= map(
                if (.type | test("^unifi:|^pulumi-python:dynamic/unifi_"))
                then walk(if type == "string" then mapped else . end) else . end)' "$R/before.json" > "$R/after.json"

        An old id the map lacks makes `jq` exit non-zero naming it, and
        the run stops there. Then two reads. The first lists every
        substitution, one line each, with its URN, its field, the old
        string and the new one, and is the run's record of what moved:
        today the cluster's zone and network, its address groups, the
        census's zone policies and pair orders, the gateway settings, and
        the reservations of the homelab host, the UPS card, the XPS
        workstation's wired and Wi-Fi interfaces, and the PS4's two.

            mise x -- jq -r --slurpfile after "$R/after.json" '
              .deployment.resources as $b | range($b | length) as $i | $b[$i] as $r | $after[0].deployment.resources[$i] as $a
              | $r | paths(strings) as $p | select(($r | getpath($p)) != ($a | getpath($p)))
              | [$r.urn, ($p | map(tostring) | join(".")), ($r | getpath($p)), ($a | getpath($p))] | @tsv' "$R/before.json" | tee "$R/substitutions.tsv"

        The second finds no string anywhere in `after.json` that still
        holds an old id of the map, and prints `[]`:

            mise x -- jq --slurpfile map "$R/id-map.json" '[.. | strings | scan("(?<![0-9A-Za-z])[0-9a-f]{24}(?![0-9A-Za-z])") | select($map[0][.])] | unique' "$R/after.json"

    5.  **Import**:
        `mise x uv -- uv run ci-stack physical stack import --file
        "$R/after.json"`. Importing `before.json` the same way puts the
        state back exactly, and is the rollback at any point before the
        merge.
    6.  **A plain preview**,
        `mise x uv -- uv run ci-stack physical preview --diff`, plans no
        step on any UniFi resource.
    7.  **A refreshed preview**, writing nothing. The access log's
        length is read first, so that the lines the preview adds can be
        read apart from the ones before it:

            n=$(ssh gw 'wc -l < /data/unifi/logs/access.log')
            mise x uv -- uv run ci-stack physical preview --refresh --run-program --diff

        It plans no create, delete or replace of a UniFi resource, and
        its only updates of one are of each reservation's `network_id`
        and of the source `network_ids` of each policy sourced from the
        IoT VLAN, from the old id the controller still holds there to
        `UNIFI_NETWORK_SERVER_LAN_ID` and to `UNIFI_NETWORK_IOT_ID`, or
        none where the controller answers the new id. A zone policy it
        reads back with `match_ip_sec_type` set is planned as an update
        with no changed property, and needs no stop: the census states
        no such type, and an update that states none writes the match
        off.
        A step on a resource of any other type does not stop this run:
        it is a merge the chain has not applied, or drift, read as
        [framework/ci.md](framework/ci.md) §3.2 reads a drift.

        The provider reads by its id each object of a `unifi:` type but
        the gateway settings, which it reads by key from the settings'
        listing; a pair's order is read through the zone policies'
        listing. So the Network application's access log, from the line
        after `n`, holds a `GET` answered `200` at a path ending in the
        new id of each of those objects, the zone, the network, the
        address groups, the zone policies and the reservations, and no
        `POST`, `PUT` or `DELETE` on any of their paths or on the
        settings'. Both reads below print nothing:

            ssh gw "tail -n +$((n + 1)) /data/unifi/logs/access.log" > "$R/access.log"
            mise x -- jq -r '.deployment.resources[] | select(.type | test("^unifi:") and (test("^unifi:index/setting") | not)) | .id' "$R/after.json" > "$R/read-by-id"
            while read -r id; do grep -F -- "$id" "$R/access.log" | grep -w GET | grep -qw 200 || echo "no read of $id"; done < "$R/read-by-id"
            grep -wE 'POST|PUT|DELETE' "$R/access.log" | grep -F -e set/setting/ -f "$R/read-by-id"

    8.  **Where step 7 planned an update, record what the controller
        holds**:
        `mise x uv -- uv run ci-stack physical refresh --run-program
        --yes --target '<urn>'`, once for each resource it planned one
        of. The chain's preview does not refresh, so without it the
        value the controller holds would show only in the weekly drift
        run.

    A result of steps 6 to 8 other than the one each step names stops
    the run, with step 5's rollback, and the preview's lines go on the
    run's issue.

    Then the pull request merges. **The proof**:

    -   The merge's `plan-physical` plans no create, delete or replace
        on any resource of a `unifi:` or `pulumi-python:dynamic/unifi_`
        type. Its one expected step there is the update of `network_id`
        on each declared reservation (`kluster-firewall-homelab-host`,
        `kluster-firewall-ups-card`, `kluster-firewall-xps-wired`,
        `kluster-firewall-xps-wifi`, `kluster-firewall-ps4-1`,
        `kluster-firewall-ps4-2`), to `UNIFI_NETWORK_SERVER_LAN_ID`, and
        of `source` on each policy sourced from the IoT VLAN, to
        `UNIFI_NETWORK_IOT_ID`, or nothing, where step 7 found the
        controller answering the new id.
        `up-physical` applies the updates at the operator's approval,
        and they are the first writes the provider makes on the release,
        `PUT rest/user/<id>` for a reservation.
    -   Nothing was duplicated: the census read on the controller,
        before step 2 and again after the apply, gives the same answer
        both times. The reservations are named by the MAC addresses of
        the hosts of the `Reservation` rows of `census()` in
        `components/gateway/unifi.py`, today `conventions.HOMELAB_HOST`,
        `conventions.UPS_CARD`, `conventions.XPS_WIRED`,
        `conventions.XPS_WIFI`, and the two of `conventions.PS4`.

            gwsql <<'EOF'
            select 'network', count(*) from config.network_conf where name = 'kluster'
            union all select 'zone', count(*) from config.firewall_zone where name = 'kluster'
            union all select 'groups', count(*) from config.firewall_group where name like 'kluster-%'
            union all select 'policies', count(*) from config.firewall_policy where name like 'kluster %'
            union all select 'reservations', count(*) from config.user_client where mac in ('50:eb:f6:b5:79:fd', '00:c0:b7:dc:4a:a0', '70:b5:e8:bf:d1:99', '3c:58:c2:6c:87:8e', 'f8:46:1c:59:a0:8f', 'f8:da:0c:97:94:ad');
            EOF

        After the apply, `network_id` of every reservation reads
        `UNIFI_NETWORK_SERVER_LAN_ID`:

            echo "select mac, dynamic_part->>'network_id' from config.user_client where mac in ('50:eb:f6:b5:79:fd', '00:c0:b7:dc:4a:a0', '70:b5:e8:bf:d1:99', '3c:58:c2:6c:87:8e', 'f8:46:1c:59:a0:8f', 'f8:da:0c:97:94:ad');" | gwsql
    -   The next drift run on `physical` plans nothing on the UniFi
        resources.

    The release change is also the trigger of the order's tripwire
    ([declarative/physical.md](declarative/physical.md) §6), which runs
    apart from this one.

    **Done on 2026-12-18** (`kluster-ops#1280`): 187 substitutions over
    29 resources; the refreshed preview planned the two reservations'
    `networkId` and nothing else.

-   **§2.10 The gateway's firmware or its Network application, by
    hand.** Trigger: the console offers the gateway a release of UniFi
    OS or of the Network application, on Settings → Control Plane →
    Updates, and the operator takes it. An offer of UniFi OS is mailed
    by the gateway's daily check, as "A release offered to the gateway"
    (gateway.md §3). An offer of the Network application is reported by
    nothing here, and opening that page is how it is seen. UniFi OS
    installs no release on its own (§1), so an offer of one waits until
    this runbook runs.

    **An offer of UniFi OS the operator passes over is deferred**, by a
    pull request that adds the release to `DEFERRED` in
    `kluster.components.gateway` with the reason beside it (gateway.md
    §3, the same entry). Until its deploy, the offer is in every daily
    mail. A release that is offered later is mailed whatever is deferred.

    Gist: one product a run, in a window with a person at the device.
    The device is read before, one product moves through the console,
    and the device is read again. Both readings are files, and a
    command compares them. A firmware update reboots the gateway: the
    home network is down for the boot, and the LAN's two resolvers,
    which are machines on the device, come back only after the
    firmware's package restore, up to 40 minutes into that boot
    ([physical/gateway.md](physical/gateway.md) §1.2). A Network
    application update restarts the controller, whose first start
    applies its configuration to the gateway. An apply is the event
    that costs the firmware its policy rules where `systemd-networkd`
    manages a machine's port (gateway.md §1.2), so every run ends with
    an apply made on purpose, under a monitor. The window raises alerts
    of its own, since the home node is cut off from the control planes
    for the boot; each resolves once the uplink is back, and one still
    firing when the run closes is read by its own playbook. **A release
    that moves the first number of UniFi OS's version is read as able to
    change anything this program places on the device**: step 12's
    readings of the base are taken whatever `gateway-health` prints.
    Step 12 also takes one reading that writes to the controller, and
    says what it costs while it runs.

    **Not tried on this device**: a downgrade of either product; the
    restore of a backup; the vendor's Recovery Mode; an update by
    `ubnt-systool fwupdate` over SSH, which the vendor does not support
    ("may prevent your UniFi Console from functioning",
    [its page on advanced updating](https://help.ui.com/hc/en-us/articles/204910064))
    and this runbook does not use; the hold below, on any boot; and a
    restart of `unifi.service` as step 9's apply. Any other form not yet
    tried says so in its step.

    **The ways back.** None takes a release back, since no downgrade has
    been tried: each leaves the gateway on the release just installed.
    Their commands run in the shell the setup block below prepares,
    before step 1.

    -   **The gateway answers at no address on any network.** Its
        policy rules are gone (gateway.md §3, "The firmware's policy
        rules exposed to removal"), and no session reaches it. Its
        power is the way back: the firmware builds its rules at boot
        and keeps them until the Network application's first apply. This,
        started as the device is powered on, holds the application
        before that apply, from the first session the device admits:

            until gw 'systemctl mask --runtime unifi.service && systemctl stop unifi.service'; do sleep 2; done; gw 'systemctl is-active unifi.service'

        It prints `inactive`, or `failed` where the application ended on
        an error as it was stopped; `active` is an application not held.
        Held, the gateway forwards on the configuration it booted with,
        and the controller answers nothing. The playbook's readings come
        next. The hold ends at the next boot, or with this once they are
        clean:

            gw 'systemctl unmask --runtime unifi.service && systemctl start unifi.service'

        Where they find the cause in a file the firmware ships, which is
        not this program's to remove, the gateway stays held, and what
        follows is the operator's to decide.
    -   **The boot chain did not run, or a machine is down**: the
        entries of gateway.md §3, "Firmware update wiped the services",
        "The boot chain's last run failed" and "A declared machine not
        running".
    -   **The controller's objects took new ids**: §2.8, and until it
        has run, no refresh of `physical` that writes.
    -   **The device comes back with no configuration**: gateway.md §3,
        "UDM replaced", from the backup step 5 downloads, in place of
        the autobackup copies that entry names, which are older. Not
        tried on this device.
    -   **The device does not come back**: the vendor's
        [Recovery Mode](https://help.ui.com/hc/en-us/articles/360043360253),
        which installs a firmware file from the device's own page and
        may take its configuration with it, and then the entry above.
        Where that fails too, the device is replaced, by the same entry.
        Not tried on this device.

    Every command runs from the root of the checkout that holds
    `.credentials/`, on the forge's `main`
    ([framework/pulumi.md](framework/pulumi.md) §3.4), on a host of the
    server LAN. `<address>` is the gateway's address there. The session
    dials it, and neither a name nor the overlay's address: the LAN's
    resolvers and the overlay's member are machines, which the boot
    chain starts last. The ways back also need names while both
    resolvers are down, so no link of the host names either one, as
    [physical/gateway-cutover.md](physical/gateway-cutover.md) §3 reads
    it with `resolvectl dns`. The session takes the host key the program
    pins, whatever the operator's own `known_hosts` holds. The run's
    files go under `.claude/gateway-upgrade`, which goes when the run
    closes. The controller's database is read as in §2.8, in a session
    that cannot write. `capture` takes the name of the reading it makes,
    `before`, `boot` or `after`:

        setopt interactivecomments 2>/dev/null
        U=.claude/gateway-upgrade && mkdir -p "$U"
        ADDR=<address>
        HOST_KEY=$(mise x uv -- uv run python -c 'from kluster.conventions import gateway; print(gateway.HOST_KEY)') && echo "$ADDR $HOST_KEY" | tee "$U/known_hosts"
        LAN_ID=$(mise x uv -- uv run python -c 'from kluster.conventions import gateway; print(gateway.UNIFI_NETWORK_SERVER_LAN_ID)') && echo "$LAN_ID"
        pin=(-o UserKnownHostsFile="$U/known_hosts" -o StrictHostKeyChecking=yes)
        gw() { ssh "${pin[@]}" -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 "root@$ADDR" "$@"; }
        gwsql() { gw 'runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qXAt "port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on"'; }
        unifi() { mise x uv -- uv run ci-stack physical config get unifiApiKey | sed 's/^/X-API-KEY: /' | curl --noproxy '*' -fsSk -H @- "$@"; }
        capture() {
            mkdir "$U/$1" || return
            while read -r name command; do
                gw "$command" < /dev/null > "$U/$1/$name" || echo "$1/$name: exit $?"
            done <<'EOF'
        os cat /usr/lib/version
        network cat /usr/lib/unifi/webapps/ROOT/app-unifi/.version
        base cat /etc/debian_version; systemctl --version | head -n 1; dpkg-query -W dash; readlink -f /bin/sh
        rules4 ip -4 rule show
        rules6 ip -6 rule show
        routes4 ip -4 route show table all
        routes6 ip -6 route show table all | sed -E 's/ expires -?[0-9]+sec//'
        links networkctl list --no-legend | awk '{print $2, $5}' | sort
        networkd systemd-analyze cat-config systemd/networkd.conf
        machines machinectl list --no-legend | awk '{print $1, $2, $3}' | sort
        failed systemctl list-units --plain --no-legend --state=failed
        health /data/custom/bin/gateway-health --state
        dhcp ss -Hlun 'sport = :67' | awk '{print $4}' | sort
        filter4 iptables -S
        nat4 iptables -t nat -S
        filter6 ip6tables -S
        udp sysctl -n net.netfilter.nf_conntrack_udp_timeout net.netfilter.nf_conntrack_udp_timeout_stream
        EOF
            gwsql > "$U/$1/census" <<EOF || echo "$1/census: exit $?"
        select 'network', count(*) from config.network_conf where name = 'kluster'
        union all select 'zone', count(*) from config.firewall_zone where name = 'kluster'
        union all select 'groups', count(*) from config.firewall_group where name like 'kluster-%'
        union all select 'policies', count(*) from config.firewall_policy where name like 'kluster %'
        union all select 'server lan', count(*) from config.network_conf where id = '$LAN_ID'
        union all select 'id map', count(*) from config.id_mapping;
        EOF
            tail -n +1 "$U/$1"/*
        }

    `capture` prints every reading whole as it takes it, each under its
    file's name, and one `exit` line for each reading whose command
    exited other than 0. Two readings pass empty, `failed` on a device
    with no failed unit and `health` on one with no finding, and
    `health` exits other than 0 with its findings. Any other reading
    that is empty, and any other `exit` line, is a read that failed,
    and is taken again, after `rm -r` of its directory, before anything
    is compared with it. `census` is a count each of the cluster's
    network, zone, address groups and policies by name, of the server
    LAN by the id `conventions.gateway` records for it, and of the rows
    of the controller's map of old ids. The readings `links`, `dhcp`,
    `failed` and `udp` are not yet read on this device in these forms.

    1.  **The ways in and the hold's unit**, each read before the window
        opens:

            gw true; echo "exit $?"
            ssh "${pin[@]}" -o PubkeyAuthentication=no -o PreferredAuthentications=keyboard-interactive,password "root@$ADDR" true; echo "exit $?"
            gw 'systemctl status --no-pager --full --lines=0 unifi.service'

        The first two print `exit 0`. The first is the operator's own
        key, which the boot chain puts back only where it is the one
        this program declares (gateway.md §1.4). The second asks for
        `root`'s password, which the console sets, and it is the only
        shell on a boot that carried neither `/etc` nor `/root` across;
        whether this device admits a password, and whether the console
        sets it again on such a boot, are not yet read. The third reads
        `Loaded: loaded`, from a unit file, and `Active: active`, and
        lists the Network application's process, one of
        `/usr/lib/unifi`: the hold names this unit, and against a name
        the device does not know it prints `inactive` and holds nothing.
        Any other reading stops the run, and so does a window with no
        one at the device's power.
    2.  **Nothing else moves `physical`, and `main` stands still.** The
        window keeps clear of the weekly drift check, Mondays from 06:17
        UTC, which dials the gateway. Then two workflows are held: the
        one that merges with no person, and the deploy chain, whose
        `up-dns` writes the resolvers on the gateway with no approval:

            for w in noop-automerge deploy; do
                mise x -- gh workflow disable "$w.yml" --repo Aetf/kluster
                mise x -- gh api "repos/Aetf/kluster/actions/workflows/$w.yml" --jq .state
                mise x -- gh run list --all --workflow "$w.yml" --repo Aetf/kluster --limit 100 --json status --jq 'map(select(.status != "completed")) | length'
            done
            git ls-remote origin refs/heads/main | tee "$U/main"

        Each workflow prints `disabled_manually` and then `0`. A count
        above 0 is a run older than the hold, which finishes before the
        block is run again. The last line is `main`'s commit. Nothing
        merges either until the run closes, a dispatcher's own
        `dispatch merge` included, which nothing enforces: `ci-stack`
        refuses this checkout once `main` has moved. **Whatever ends the
        run, giving it up part way included, step 13's commands release
        the hold**, from any host that reaches the forge, since a chain
        left disabled applies no merge and nothing reports it. Last, the
        state holds no pending operation:

            state=$(mise x uv -- uv run ci-stack physical stack export) && mise x -- jq '.deployment.pending_operations // [] | length' <<<"$state"

        It prints `0`, and a read that prints no count is no reading.
        Any other count stops the run (ci.md §3.3).
    3.  **The device before**: `capture before`. `os` and `network` are
        the releases the console's Updates page names as installed. A
        finding in `health`, or a unit in `failed`, is cleared by its
        own playbook before the window, or is named on the run's issue
        as part of the baseline, so that step 10 does not count it
        against the release. `rules4` and `rules6` each hold a rule
        that looks up `main`; a set that holds none stops the run at
        its playbook.
    4.  **The program before**: a plain preview and a refreshed one,
        kept. Neither writes; the refresh is a preview's, as in §2.8.

            mise x uv -- uv run ci-stack physical preview --diff > "$U/preview.before" 2>&1; echo "exit $?"
            mise x uv -- uv run ci-stack physical preview --refresh --run-program --diff > "$U/refreshed.before" 2>&1; echo "exit $?"
            tail -n 15 "$U/preview.before" "$U/refreshed.before"

        Each prints `exit 0`. What they plan is the baseline: nothing,
        or the steps of a merge the chain has not applied. A planned
        create, delete or replace of a UniFi resource stops the run. It
        is §2.8's signal or drift (ci.md §3.2), and it is answered
        before a release is laid over it.
    5.  **A backup, off the device.** In the console, Settings →
        Control Plane → Backups downloads a system backup, which is
        kept outside every checkout, since it holds the site's secrets.
        Then, on the homelab host:

            systemctl --user start gateway-backup.service; echo "exit $?"
            ssh gw 'ls -t /data/unifi/data/backup/autobackup/' | head -n 3; ls -t ~/.config/gw-backups/unifi/ | head -n 3

        It prints `exit 0`, and the two listings name the same newest
        backup (gateway.md §1.6). A download or a copy that is missing
        stops the run: "UDM replaced" starts from the download, and has
        only the copy where that is lost.
    6.  **The monitor**, a transient unit on the device that writes
        every change of a policy rule to its journal until it is
        stopped or the device boots. A Network application run arms it
        here, and a firmware run in step 8, after its boot.

            armed=$(gw 'date "+%F %T"') && echo "$armed"
            gw 'systemd-run --quiet --unit=kluster-upgrade-rules ip monitor rule && systemctl is-active kluster-upgrade-rules.service'

        It prints the device's time and `active`. Anything else stops
        the run, and in this step nothing has changed yet.
    7.  **The update.** The way back from a gateway that answers at no
        address is its power, and then the hold, both above; that is
        the failure this step can end in, for either product. The
        console's Settings → Control Plane → Updates installs the
        offered release of the one product. The version it names is
        the one this run was opened for; another one stops the run
        here, with nothing changed, until that release's notes are
        read.

        -   **UniFi OS.** The running boot's id is read before the
            console is told to install:

                boot=$(gw 'cat /proc/sys/kernel/random/boot_id') && echo "$boot"

            The device installs and reboots, and this prints nothing
            until its shell answers on another boot, and then the
            release:

                until now=$(gw 'cat /proc/sys/kernel/random/boot_id' 2> /dev/null) && [ "$now" != "$boot" ]; do sleep 10; done; gw 'cat /usr/lib/version'

            The release is the offered one. The old release on a new
            boot is an update that did not take: the Updates page
            says why, and the run stops with the device as it was. The
            same page is read where the device has not gone down after
            30 minutes. Where the wait goes on after the device answers
            a ping again, its shell refuses the session, and `gw true`
            says why:

            -   `Permission denied`: the boot did not carry `/root`, and
                step 1's password login, without its `true`, is the way
                in, at whose prompt the readings below run until the
                chain puts the key back.
            -   `REMOTE HOST IDENTIFICATION HAS CHANGED`: the boot did
                not carry `/etc`; it is expected of no other. The new
                key takes the pin's place for this run:

                    ssh-keyscan -t ed25519 "$ADDR" | tee "$U/known_hosts"

                It prints one `ssh-ed25519` line. Nothing but the server
                LAN vouches for that key, so it is read on a host of
                that LAN and nowhere else. The program and the state
                still hold the old pin, so no `physical` run reaches the
                device before step 12, which says how the new one gets
                there.

            Then, at once, the readings that the first apply of the
            controller has to find clean:

                gw 'systemctl is-active unifi.service udm-boot.service; ls /etc/systemd/system/udm-boot.service; ip -4 rule show; ip -6 rule show; networkctl list --no-legend; cfg=$(systemd-analyze cat-config systemd/networkd.conf) && printf "%s\n" "$cfg" | grep -i "^ManageForeign"'

            Each family holds a rule that looks up `main`, every link
            reads `unmanaged`, and the three options
            `ManageForeignRoutingPolicyRules`, `ManageForeignRoutes`
            and `ManageForeignNextHops` read `no`. A boot that did
            not carry `/etc` prints none of the three and lists no
            machine's port, a `vb-` link, and that is safe as it
            stands: `05-networkd.sh` puts both files back before the
            first port exists (gateway.md §1.2). A link that reads
            anything but `unmanaged`, or a machine's port listed
            while an option does not read `no`, with `unifi.service`
            not yet `active`, is held as above, and the playbook "The
            firmware's policy rules exposed to removal" is run under
            the hold. The firmware's package restore runs ahead of the
            applications on this boot and may configure the
            application's package under the mask;
            `journalctl -b -u ubnt-dpkg-restore.service` after the
            release of the hold says what it made of that.
            `udm-boot.service` with no file in `/etc/systemd/system`
            is a boot that did not carry `/etc`, and the chain is put
            back by hand on the device, in whichever of step 1's
            sessions opens it. This is not tried on this device either:

                cp /data/custom/units/udm-boot.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable udm-boot.service && systemctl start --no-block udm-boot.service

        -   **The Network application.** The console installs the
            release and restarts the controller. This prints nothing
            until the controller runs on another release than step
            3's, and then that release:

                until now=$(gw 'cat /usr/lib/unifi/webapps/ROOT/app-unifi/.version && systemctl is-active --quiet unifi.service' 2> /dev/null) && [ "$now" != "$(cat "$U/before/network")" ]; do sleep 10; done; echo "$now"

            The release is the offered one. After 30 minutes the Updates
            page is read: the old release, with `unifi.service` active,
            is an update that did not take, and the run stops with the
            device as it was; one still installing is waited for. The
            gateway forwards throughout, so a LAN that stops answering
            while this waits is the failure above, and the wait is
            abandoned for the device's power.
    8.  **The chain is back**, on a firmware run.
        `gw 'systemctl is-active udm-boot.service'` prints
        `activating` for as long as the chain waits on the firmware's
        package restore, up to 40 minutes, and then `active`. `failed`
        is "The boot chain's last run failed". The chain's own lines
        say what it did with the package set:

            log=$(gw 'journalctl -b -u udm-boot.service --no-pager -o cat') && grep 'packages:' <<<"$log"

        On a boot that wiped the set they read `packages: none of … is
        installed on a firmware release the saved base is not from …
        recording it as the base` and then `packages: downloading what
        the firmware base … lacks`
        ([physical/gateway-cutover.md](physical/gateway-cutover.md)
        §5). No `packages:` line at all is a chain that did not reach
        `10-packages.sh`, read in the unit's whole journal. Then
        `capture boot`, and step 6's commands arm the monitor.
    9.  **An apply, on purpose, under the monitor.** The way back is
        step 7's. The controller first has to answer on this release,
        with the stack's own key, and this waits for it:

            until mac=$(unifi "https://$ADDR/proxy/network/api/s/default/stat/device" | mise x -- jq -er '.data[] | select(.type == "udm") | .mac'); do echo 'not yet'; sleep 30; done; echo "$mac"

        It prints the gateway's MAC address. Each try that failed prints
        `not yet`, under an error where the controller did not answer. A
        `not yet` with no error above it is an answer with no gateway in
        it, and stops the run, as does
        `gw 'systemctl is-active unifi.service'` reading `failed`. A
        release that migrates the controller's store takes longer, by no
        bound recorded here, and nothing restarts `unifi.service` while
        this waits, since that would stop the migration. Then the
        gateway is asked to provision, as itself:

            gw 'systemctl is-active kluster-upgrade-rules.service'
            t=$(gw 'date -u "+%F %T UTC"') && echo "$t"
            unifi -H 'Content-Type: application/json' -d "{\"cmd\": \"force-provision\", \"mac\": \"$mac\"}" "https://$ADDR/proxy/network/api/s/default/cmd/devmgr" | mise x -- jq -c .meta

        The unit reads `active`, and the answer is `{"rc":"ok"}`. Two
        minutes later, the witness that the apply ran, and then what the
        monitor wrote, counted and whole, with the monitor's own state:

            log=$(gw "journalctl -u nspawn-bridge-watchdog.service --since '$t' --no-pager -o cat") && grep -c 'FIX: Re-attaching' <<<"$log"
            moved=$(gw "journalctl _SYSTEMD_UNIT=kluster-upgrade-rules.service --since '$armed' --no-pager -o cat") && grep -c . <<<"$moved"; echo "$moved"
            gw 'systemctl is-active kluster-upgrade-rules.service'

        The first count is 1 or more: an apply takes the machines' ports
        off their bridge and the watchdog puts them back (gateway.md §3,
        "A machine's port off its bridge"). The second is `0`, and the
        monitor still reads `active`, since one that died writes nothing
        either. A read that prints no count is no reading. Each line is
        a policy rule that changed: a `Deleted` one stops the run at the
        playbook "The firmware's policy rules exposed to removal", and
        any other is read against `rules4` and `rules6` in step 10. The
        provisioning command is not tried on this device with the
        stack's key. Where its answer is any other, or the first count
        stays 0, the apply is the controller's restart instead: `t` is
        read again, then `gw 'systemctl restart unifi.service'`, and the
        same readings are taken two minutes after the wait above has
        ended a second time. On a Network application run the monitor's
        journal covers the update's own restart too.
    10. **The device after.** The monitor is stopped, the device is
        read again, and the two readings are compared:

            gw 'systemctl stop kluster-upgrade-rules.service'
            capture after
            diff -r "$U/before" "$U/after"; echo "exit $?"

        `exit 2` is a comparison that did not run. Each file that
        differs is read as follows, and a difference no line here
        allows stops the run at the playbook it names.

        -   `os`, `network`: the product that moved reads the offered
            release, and the other reads as before. A firmware that
            carried a Network release with it moved both, and the run
            is then both products'.
        -   `rules4`, `rules6`: no difference on a Network application
            run. A firmware may build another set than the one before
            it, so a firmware run compares the set of its own boot:

                diff "$U/boot/rules4" "$U/after/rules4"; echo "exit $?"
                diff "$U/boot/rules6" "$U/after/rules6"; echo "exit $?"

            Each prints `exit 0` alone, and each set holds a rule that
            looks up `main`.
        -   `links`, `networkd`: every link reads `unmanaged`, and the
            three `ManageForeign` options read `no`. Anything else is
            "The firmware's policy rules exposed to removal", and
            `networkd` is not restarted to repair it while a link is
            managed. A link that came or went with the release, or
            another line of the configuration, is named on the run's
            issue.
        -   `machines`, `failed`, `health`: nothing beyond step 3's
            baseline. Each finding of `health` names its playbook; on
            a firmware that moved the device's base it is "The
            device's base moved", which is step 12's. After a firmware
            run, a loss of the WAN port's carrier at the boot and a
            kernel's log that starts there are the update's own, and
            leave the reading by themselves ("The WAN port lost
            carrier").
        -   `base`: a difference is the same playbook.
        -   `routes4`, `routes6`: the routes of the cluster's prefixes
            are there as before; one missing is "The routing daemon
            not holding the declared peer". Any other line is read
            against the release's notes and named on the run's issue.
        -   `dhcp`: no difference. A listener that is gone is a network
            with no DHCP server.
        -   `filter4`, `nat4`, `filter6`: a rule in a `MINIUPNPD` chain
            comes and goes with the lease of the device that asked for
            it (gateway.md §4.1). Beside those, a release may reorder or
            rename its chains. A chain gateway.md §4 names that is gone
            stops the run, and §4's readings are taken again by step
            12's rule.
        -   `udp`: 300 twice, before and after. Any other number is a
            release that no longer puts the controller's setting into
            the kernel (gateway.md §4.2 rule 13).
        -   `census`: no difference. A grown `id map`, a `server lan`
            of 0, or a query the server refused is §2.8.
    11. **What the home network gets.** Both resolvers answer, the
        routing session holds its peer, and the proxy serves each
        certificate it holds, read from the LAN at the address and
        under the name `gateway-health --certificates` prints:

            gw 'dig @10.0.5.3 cloudflare.com +short; dig @10.0.5.4 cloudflare.com +short'
            gw "vtysh -c 'show bgp neighbors 192.168.70.10 json'" | mise x -- jq -r '.[].bgpState'
            names=$(gw '/data/custom/bin/gateway-health --certificates') && while read -r address name; do
                curl --noproxy '*' -sS --resolve "$name:443:$address" "https://$name/" -o /dev/null -w "$name %{http_code}\n"
            done <<<"$names"
            gw "journalctl --since '$t' --no-pager -g DHCPACK | tail -n 3"

        Each `dig` prints an address, the peer reads `Established`, and
        each name prints a status from 200 to 499. After a boot, that
        peer is held by the suite the controller started at that boot.
        The last command prints a lease handed out since step 9's apply.
        Whether the firmware's DHCP server writes to the journal is not
        yet read on this device, and where the command prints no lease,
        a client of the server LAN is made to renew, and its lease is
        read on that client. A reading that fails is its playbook in
        gateway.md §3.
    12. **What the program gets.** `main` is where step 2 read it, and
        the two previews of step 4, again:

            git ls-remote origin refs/heads/main | diff "$U/main" -; echo "exit $?"
            mise x uv -- uv run ci-stack physical preview --diff > "$U/preview.after" 2>&1; echo "exit $?"
            mise x uv -- uv run ci-stack physical preview --refresh --run-program --diff > "$U/refreshed.after" 2>&1; echo "exit $?"
            tail -n 15 "$U/preview.before" "$U/preview.after" "$U/refreshed.before" "$U/refreshed.after"

        Each prints `exit 0`, the first alone, and each preview plans
        what its baseline planned. A `main` that moved is another
        program than the baseline's, which stops the comparison: each
        step the previews plan is then read by itself, as
        [framework/ci.md](framework/ci.md) §3.2 reads a drift. A failure
        at `get_network`, or a create of a UniFi resource the state
        already holds, is §2.8. A device file planned for a create or an
        update is a file that the update took, and that the boot chain
        does not put back: it is named on the run's issue as a gap of
        gateway.md §1.2, and the next `up-physical` writes it.

        After a changed host key, a pull request first moves
        `conventions.gateway.HOST_KEY` to the new one, and this step
        waits for its merge and for the deploy that writes it, with the
        hold released as in step 13: every device resource in the state
        carries the pin its refresh dials with. The homelab host's own
        entry for the gateway fails after a changed key too, and with it
        `check-gateway` and `gateway-backup.service` (gateway.md §1.6),
        until it holds the new key; no document here says where it is
        kept.

        After a run that moved the Network application, the uplink's
        record still answers (gateway.md §3, "The uplink's own record of
        a window"):

            echo "set timezone = 'UTC'; select count(*) from stats.stat_buckets_of_5_minutes where schema_name = 'wanBySite' and timestamp >= '$t';" | gwsql

        It is run 15 minutes after step 9's apply, which `t` stamps, so
        that a bucket the new release wrote has closed, and prints a
        count above 0. A query the server refuses is a store whose shape
        moved, and that entry's queries follow it.

        **The readings a release makes owed again.** They are gateway.md
        §1.3's and §4's, of how the firmware and the controller behave.
        *Firmware* is a run that moved the first number of UniFi OS's
        release, or whose `base` differs, and *Network* one that moved
        the first number of the Network application's.

        **One that only reads is taken. One that writes, to the
        controller or to the device, is taken where something this
        repository declares rests on its answer and nothing else would
        show that the answer moved.** The pass of a command stands above
        it, and one that prints nothing has failed. A failed pass on
        what comes in from the internet stops the run until the console
        has closed it; any other goes on the run's issue. What was read
        is restated in gateway.md, with its day and its release.

        **Firmware or Network: these only read, and nothing stops while
        they run.**

            # zebra, mgmtd and bgpd, each under ubios-udapi-ser and in a control group of its own, and no watchfrr
            procs=$(gw 'ps -eo pid=,ppid=,comm=,cgroup=') && awk '{name[$1] = $3; parent[$1] = $2; group[$1] = $4} END {for (p in name) if (name[p] ~ /^(zebra|mgmtd|bgpd|watchfrr)$/) print name[p], name[parent[p]], group[p]}' <<<"$procs"
            # 0 units of a few hundred
            units=$(gw 'systemctl list-unit-files --no-legend') && awk '/frr|zebra|bgpd/ {n++} END {print n + 0, "units of", NR}' <<<"$units"
            # the files gateway.md 1.3 names, and no line that says differ or Only in
            gw 'diff -rq /mnt/.rofs/etc/frr /etc/frr && ls /etc/frr'
            # 2 for the caps and for the prefix-lists, 1 for every other
            conf=$(gw "vtysh -c 'show running-config'") && for line in 'frr defaults traditional' ' no bgp ebgp-requires-policy' ' address-family ipv4 unicast' ' address-family ipv6 unicast' ' +neighbor .* maximum-prefix [0-9]+' ' +neighbor .* prefix-list .* in' ' +neighbor .* route-map .* in' ' set ipv6 next-hop local .*'; do echo "$(grep -cxE "$line" <<<"$conf")  $line"; done
            # the release gateway.md 1.3 names, or its paragraph on the startup sweep is read again in the new source
            gw 'dpkg-query -W frr'
            # 186, the pool, and no other id of that sweep
            routes=$(gw 'ip -N -d -4 route show table all && ip -N -d -6 route show table all') && grep -oE 'proto [0-9]+' <<<"$routes" | sort | uniq -c
            # the start of bgpd, and then a later time, that of the apply of step 9
            gw 'TZ=UTC ps -o lstart= -p "$(pgrep -x bgpd)"' && echo "$t"
            # twice, for IPv4 and IPv6, the chains as gateway.md 4.1 has them:
            # INPUT and FORWARD have the policy ACCEPT, so a packet that no jump hands to the zones is let through
            # INPUT jumps to INPUT_JUMP and that to INPUT_USER_HOOK, each with no match
            # FORWARD jumps to FORWARD_JUMP, that to FORWARD_USER_HOOK and that to FORWARD_IN, each with no match
            # up to INPUT_USER_HOOK and FORWARD_IN every other line is a jump as well, none an ACCEPT or a DROP
            # INPUT_USER_HOOK sends eth8 and eth9 to WAN_LOCAL, and br7 to CUSTOM1_LOCAL
            # FORWARD_IN sends eth8 and eth9 to WAN_IN, br0, br2 and br5 to LAN_IN, br7 to CUSTOM1_IN, and names no zt
            # LAN_WAN, LOCAL_WAN and CUSTOM1_LOCAL end on an ACCEPT with no match
            # WAN_IN sends LAN_subnets, and in IPv6 the sets of br0, br2 and br5 too, to WAN_LAN, which accepts RELATED,ESTABLISHED and ends on a DROP with no match; ahead of them stands one ACCEPT for each allow and each forward of rule 10 of 4.2 in that family, and no other
            # WAN_IN sends CUSTOM1_subnets, and in IPv6 the set of br7 too, to WAN_CUSTOM1, which is the same but for rules 5, 6 and 9 of 4.2 in the place of rule 10
            # WAN_WAN and WAN_LOCAL end on a DROP of what is new, and accept ahead of it only what 4.1 lists
            for f in filter4 filter6; do for chain in INPUT UBIOS_{INPUT_JUMP,INPUT_USER_HOOK} FORWARD UBIOS_{FORWARD_JUMP,FORWARD_USER_HOOK,FORWARD_IN_USER,WAN_IN_USER,WAN_LAN_USER,WAN_CUSTOM1_USER,LAN_WAN_USER,LOCAL_WAN_USER,CUSTOM1_LOCAL_USER,WAN_WAN_USER,WAN_LOCAL_USER}; do grep -E "^-[AP] $chain " "$U/after/$f" || echo "$f HAS NO $chain"; done; done | grep -v NFLOG | sed -E 's/ -m comment --comment [^ ]+//'
            # a REJECT in LAN_WAN and in LAN_LOCAL of filter4, and in these two and LAN_LAN of filter6, each for UDP and for TCP, in one line or two, and each from a set of clients to a set of ports; then both MACs of the PS4 in each set of clients and 53 in each set of ports (rule 12 of 4.2)
            rows=$(grep -E '^-A UBIOS_LAN_(LAN|WAN|LOCAL)_USER .*policy_src_clients_' "$U/after/filter4" "$U/after/filter6"); echo "$rows"; grep -oE '[A-Za-z0-9_]*policy_[a-z_]+_[0-9]+' <<<"$rows" | sort -u | while read -r name; do gw "ipset save $name" < /dev/null; done
            # one for eth8 and one for eth9, each matching no more than 4.1 has
            grep -E '^-A UBIOS_POSTROUTING_USER_HOOK .*MASQUERADE' "$U/after/nat4"
            # the subnets of br0, br2, br5 and br7, in IPv4 and in IPv6, and none that holds an address of the overlay, 10.144.0.0/16, or of the lan pool, 192.168.71.0/24 and fd1a:665f:8bcb:71::/64
            sets=$(gw 'ipset list -name | grep -E "(_subnets|_NETv[46]_br[0-9]+)$" | while read -r s; do ipset save "$s"; done') && awk '$1 == "add" && $3 ~ /[.:]/ {print $2, $3}' <<<"$sets"
            # upnp, natpmp and secure_mode on, br0 the one listening_ip, a deny of port 0 outside and one inside, and no allow
            conf=$(gw 'cat /run/miniupnpd.conf') && grep -E '^(enable_|secure_mode|listening_ip|allow|deny)' <<<"$conf"

        **Network: these only read as well.** A *whole* policy is one
        whose row reads `predefined`, `enabled` and `BOTH`, and is
        narrowed by `-`, nothing. The connections column prints a type
        with its states behind it: `RESPOND_ONLY+RELATED+ESTABLISHED` is
        RESPOND_ONLY, and `CUSTOM+INVALID` is INVALID.

            # External to Internal holds a whole ALLOW of RESPOND_ONLY, no other ALLOW but the rows of the census and the controller's own for each forward, and ends on a whole BLOCK of ALL
            # External to kluster is the same
            # kluster to External, kluster to Gateway, Gateway to External and Internal to Internal end on a whole ALLOW of ALL, with no BLOCK ahead of it but of INVALID, and with one REJECT, on Internal to Internal, which is rule 12 of 4.2 and narrowed by protocol, source and destination port; ahead of that REJECT stand the operator's two custom ALLOW that the rule names, one narrowed by protocol alone and one by protocol, source and source port, and no other; that neither match is inverted is read by the second command of that rule
            # Internal to kluster and kluster to Internal each hold a predefined Return of RESPOND_ONLY, behind every custom row, and end on a whole BLOCK of ALL
            zones=$(unifi "https://$ADDR/proxy/network/v2/api/site/default/firewall/zone") && policies=$(unifi "https://$ADDR/proxy/network/v2/api/site/default/firewall-policies") && mise x -- jq -r --argjson zones "$zones" '
              ["pair", "rank", "origin", "state", "action", "family", "connections", "narrowed by", "name"],
              (($zones | map({(._id): .name}) | add) as $zone
              | map(. + {pair: "\($zone[.source.zone_id]) to \($zone[.destination.zone_id])"})
              | sort_by(.pair, .index)[]
              | select(.pair | IN("External to Internal", "External to kluster", "kluster to External", "kluster to Gateway", "Gateway to External", "Internal to Internal", "Internal to kluster", "kluster to Internal"))
              | ([.protocol != "all", .schedule.mode != "ALWAYS", (.match_ip_sec // false), (.source, .destination | .matching_target != "ANY", .port_matching_type != "ANY")]
                 | to_entries | map(select(.value) | ["protocol", "schedule", "ipsec", "source", "source port", "destination", "destination port"][.key])) as $narrowed
              | [.pair, .index, (if .predefined then "predefined" else "custom" end), (if .enabled then "enabled" else "disabled" end),
                 .action, .ip_version, ([.connection_state_type] + (.connection_states // []) | join("+")), ($narrowed | join(",") | if . == "" then "-" else . end), .name]) | @tsv' <<<"$policies"
            # the same one id twice, the network the zone holds and the network by its name
            mise x -- jq -r '.[] | select(.name == "kluster") | .network_ids[]' <<<"$zones"; echo "select id from config.network_conf where name = 'kluster';" | gwsql
            # one path or more, each with /64: any other would be the field the workaround of the lease waits for
            record=$(unifi "https://$ADDR/proxy/network/api/s/default/stat/device") && lease=$(gw 'cat /data/udapi-config/pd.leases') && mise x -- jq -r --arg held "$(awk '{print $3; exit}' <<<"$lease")" '
              (($held / ":")[0:3] | join(":") + ":") as $site
              | .data[] | select(.type == "udm")
              | [paths(strings) as $at | getpath($at) | select(startswith($site))
                 | "\($at | map(if type == "number" then "*" else . end) | join("."))  \(if test("/") then "/" + (split("/") | last) else "no length" end)"]
              | unique[]' <<<"$record"
            # ips_suppression is among them
            echo "select key from config.setting s where to_jsonb(s)::text like '%192.168.70.10%' order by key;" | gwsql
            # one line for each direction, by_dst with every row of the table of gateway.md 4.4 and by_src with its rows for both, a network by the address of the gateway in it
            rules=$(gw 'cat /run/ips/config/threshold.config') && grep -E '^ *suppress' <<<"$rules"

        What the controller keeps of the declared objects, the BGP text
        among them, and the format of the prefix lease are read by the
        previews above, which fail or plan a step where one moved.

        **Firmware**: the playbook "The device's base moved" (gateway.md
        §3), whole.

        **After any run of the Network application, one reading that
        writes: the order's tripwire**, with the operator present and
        the console open. It is the block of
        [declarative/physical.md](declarative/physical.md) §6, run in
        this session, whose `ADDR` it takes, and nothing else says
        whether `ZonePolicyOrder` is still needed. It makes a scratch
        zone, two policies and an order, and deletes them. No traffic
        matches them, but each write may start an apply, which takes the
        LAN's resolvers and the proxy off the network for some seconds.
        It passes where the order alone is refused, with `Should include
        firewall policy in batch update`, and everything else applied.
        Any other answer is an issue of its own and does not hold this
        run, which goes on once the console holds nothing named
        `kluster-tripwire`.

        **Not taken, since they write and a change in them shows
        elsewhere**: on *Firmware* or *Network*, what a delete and an
        upload of the BGP configuration do (gateway.md §1.3); on
        *Network*, which pairs refuse the return flag, that External to
        Gateway takes an allow without it, that a delegated network
        without a range is refused, that a zone takes its membership
        from its own end, that multicast DNS declared off is ignored,
        and that a write of one key is merged (gateway.md §4.2). The
        run's record names each as not read on the new release.
    13. **Close.** The settings the console updates by are read once
        more, since a release may move them. `gw
        '/data/custom/bin/gateway-health --state'` prints no
        `console-updates` line, and no `unifi-os` line, which would say
        that it could not read them. So UniFi OS updates by hand alone,
        from the declared channel, as §1 has it. The Network
        application's switch is read on the console's Updates page, and
        goes into the run's record as it reads. Then the hold of step 2 is
        released:

            for w in noop-automerge deploy; do
                mise x -- gh workflow enable "$w.yml" --repo Aetf/kluster
                mise x -- gh api "repos/Aetf/kluster/actions/workflows/$w.yml" --jq .state
            done
            rm -rf "$U"

        Each workflow prints `active`. Where a merge landed meanwhile,
        `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`
        applies it. The run's record goes under this entry. After a
        firmware run, the pull request that records it also takes out
        of `DEFERRED` the release it installed, and any other the
        console no longer offers. The next daily mail of
        `check-gateway` and the next drift run on `physical` are the
        run's last two readings. Each is clean but for what step 10
        names as a firmware update's own and, after a Network
        application run, an offer of UniFi OS that still waits.

    **Done on 2026-12-15** (`kluster-ops#745`), once for each product, by
    a person from the console and not by the steps above, so no reading
    of `capture` compares the device before with the device after. The
    console's log has both, in the device's own time:

    -   **UniFi OS to 6.0.19**, asked for at 17:12:56 PST; 6.0.17 is the
        release read before it. The console's next start logged that no
        automatic update was scheduled, and that it skipped updating the
        applications after the firmware.
    -   **The Network application to 11.1.61**, asked for at 17:43:42
        PST; 10.6.109 is the release read before it. It gave the
        controller's objects new ids, which §2.8's run of 2026-12-18
        carried into the state of `physical`. Its own switch for
        automatic updates was not read. No run of the order's tripwire
        ([declarative/physical.md](declarative/physical.md) §6) on this
        release is on record, and the readings of the controller that
        gateway.md §4.2 dates before that day are of an earlier one.

## 3. Node replacement and resize runbooks (census)

**`NodeNotReady`**, `urgent`: the node the alert's `node` label
names has not had its `Ready` condition true for ten minutes, one alert
per node. It reads the condition as kube-state-metrics publishes it,
through its last value, so a restart of kube-state-metrics neither
starts the hold over nor resolves the alert (§6.4). Most nodes that stop being ready come back without a
replacement: a reboot, a kubelet that restarts, the node's network or
its KubeSpan link coming back. The runbooks below are for a machine that is
gone, so the readings come first, from the root of the checkout that
holds `.credentials/`, with `tal`, `ip_of`, `CPS` and `WORKER` the setup
of physical/gateway-cutover.md §8.1, `kub`, `physical`, `ocid` and `ask`
as §3.1 defines them, and `<address>` the node's, `ip_of <node>` for a
control plane and `$WORKER` for the worker. **A node whose fault began
with its Talos upgrade is §2.1's first**: the release may be the fault,
and `rollback` wipes nothing. One that §2.1 sends here goes on below.

1.  **What the API server last heard.** `kub describe node <node>`:
    the `Ready` condition's reason and message. `NodeStatusUnknown`,
    `Kubelet stopped posting node status`, is a node the API server no
    longer hears from, step 2. `KubeletNotReady` is a kubelet that
    posts and says why: a network plugin that is not ready is Cilium's
    agent on the node, read with `kub -n kube-system get pods -l
    k8s-app=cilium -o wide` and that pod's log, and the node is ready
    once the agent is.
2.  **The machine API.** `tal -n <address> version --short`. An
    answer is a machine that is up, step 3. A control plane that does
    not answer while the others do is down or cut off, step 5. The
    worker's answer travels over KubeSpan through a control plane, so a
    worker that does not answer is step 4 first.
3.  **The node's own state.** `tal -n <address> get machinestatus`
    names its stage: `booting` or `rebooting` is a reboot under way,
    and the alert resolves once the kubelet posts again. A control plane
    that is back, rebooted below or come back by itself, has the
    configuration it booted on read, by the line at the end of step 2 of
    `NodeBooted`, which can miss the boot that needs it.
    `tal -n <address> services` lists each service and its health, and
    a `kubelet` that is not running is read in
    `tal -n <address> logs kubelet`. A node that runs every service and
    stays not ready is a node the API server cannot reach, step 4.

    After a Talos upgrade, §2.1 comes first, unless it sent the node
    here. A control plane whose etcd ends with `version "…" is not
    supported` is always §2.1's: it runs a release older than etcd's store,
    and a reset would lose a member that is whole. **A reboot is the first
    cure of a control plane** whose `etcd`, `cri` or `kubelet` does not
    stay `Running` and `OK`, for a cause its log puts in what EPHEMERAL
    holds, whose EPHEMERAL does not mount (reading 2 of §3.1's "A fault
    in what EPHEMERAL holds"), or whose member hangs (§2.7 step 1).
    Where its own `etcd` reads `Running` and `OK`,
    `ask -n <address> etcd forfeit-leadership` goes first. The other
    control planes are then read by §2.7 step 1, with their addresses in
    `O`, joined by a comma: `ask -n "$O" etcd status`, and
    `ask -n <one of them> etcd members` for each by itself.

    **Where they pass, the node is rebooted**, by
    `tal -n <address> reboot`. They pass with one leader, the same on
    every row, `false` under `LEARNER`, no error, or none but the alarm
    that reading 1 there passes, and a member list from each.

    -   A shutdown can wait on a disk that hangs. One that has not ended
        after 10 minutes is step 5's, a reset.
    -   The stage then stays `booting` until every service is up, `etcd`
        among them. A node that stays there was not cured, and Talos
        reboots it by itself after 70 minutes (`BootTimeout`, Talos
        v1.13.9).
    -   A node that the reboot does not cure has its EPHEMERAL made again
        in place, by §3.1. A disk that hangs again is one that fails, and
        its node is given up there.
    -   A silent member can lead, and `forfeit-leadership` does not reach
        it. Its reboot then leaves the cluster with no leader for an
        election timeout or more.

    **Where they do not pass, one node goes at a time**, by the same
    reboot, or by step 5's reset where its machine does not answer, and
    every member is read again before the next. The member lists say
    which one, whichever node the alert names:

    -   **One control plane prints its list.** It and one more are the
        quorum, so a node that is no part of it goes, the first of these
        that there is:

        1.  one whose `etcd` does not run, or whose machine does not
            answer and whose link reads down in
            `get kubespanpeerstatuses` of the one that prints (step 4);
        2.  a stuck one;
        3.  of two silent ones, the one that `etcd status` of the one
            that prints does not name as the leader. A machine that does
            not answer while its link is up counts as silent, since its
            `etcd` can run on.

        A member whose row names no leader is cut off, and is cured by
        §8.2's step 3 before a silent one goes.

    -   **None prints it, on two reads a minute apart.** No write goes
        through then, so a reboot stops none. The order is the same, a
        silent one last, and each node goes once: the first to come back
        can still have no quorum behind it, and then it serves no client
        (§3.6) and reads silent, its stage `booting`, until a second is
        back. A member whose row names no leader is not rebooted, since it
        is whole and §3.6 may need its data. Where each of the rest has
        gone once and none prints its list, §3.6 follows.

    **Two silent ones beside one that names itself as the leader** are
    told apart by `ask -n <its address> etcd forfeit-leadership`. It
    offers the lead to one of them, which the last line of
    `ask -n <its address> logs machined | grep 'moving leadership'`
    names, and only one that still takes writes can take it. Where
    `etcd status` then names that one, the other goes; where it still
    names itself, the one that was offered the lead goes. A call that
    adds no such line has offered nothing, and is asked again: Talos asks
    any control plane for the member list first, a silent one among them.

    **A silent one that is the other half of the quorum, with the third
    node gone or not cured by its reboot,** is rebooted next, after a
    snapshot of the one that prints, taken as in §3.1's deliberate
    replacement. Writes stop until it is back, and none is lost. The third
    is neither wiped nor replaced ahead of that, because the join after it
    changes etcd's members: a silent follower stops taking writes there
    (`confChanged` in `raft.go`, etcd v3.6.14), which loses the quorum,
    and under a silent leader no new member is promoted. Where the silent
    one hangs again too, two disks have failed. Both nodes are stopped in
    OCI's console, which ends the quorum, and §3.6 runs with the one that
    prints as its survivor.
4.  **KubeSpan.** `tal -n <a control plane> get kubespanpeerstatuses`
    lists each peer and whether its link is up, and the `Control
    planes` dashboard's Network row (§8) shows each node's connected
    peers over time. Two peers labeled `worker` are a rebuilt worker's
    (§3.2, "A worker on a new disk"). Any other peer down on every
    control plane is that node's network: for the worker, the home
    site's uplink or the gateway (physical/gateway.md §3). From the home
    LAN,
    `tal -e "$WORKER" -n "$WORKER" version --short` dials the worker
    directly rather than through the balancer, so an answer there is a
    worker that is up behind a link that is down. A control plane's
    peer down from its two neighbors while OCI reports it running is
    step 5's silent machine.
5.  **The machine itself.** A control plane: its instance's state,
    `credentials derived oci-physical read "$(ocid
    oci:Core/instance:Instance kluster-<node>)"`. `RUNNING` with no
    answer is a machine that is hung or cut off, which its console in
    OCI shows, and a reset there is its reboot. A reset can take the
    quorum as a reboot can, whatever the node's silence says of its
    member, so step 3 decides it as it does a reboot: it is asked where
    the others pass, or where the order there names this node. Anywhere
    else the others are cured first. The worker: its domain on the
    homelab host,
    `virsh -c qemu:///system domstate kluster-worker`, run there with
    `sudo` or as a member of the `libvirt` group; `running` with no
    answer is a hung machine, and
    `virsh -c qemu:///system reset kluster-worker` is its reboot. Either
    comes back through step 3. Any other state has its cause on the host,
    read there, and the worker comes back once it is dealt with, by the
    playbook named:

    -   **`paused`**, and `domstate --reason` says `I/O error`: `fast`
        refused a write for want of space, which the reservation of the
        worker's dataset is there to rule out. `zfs get
        refreservation,available fast/kluster` is held against
        physical/homelab-host.md §1, and `virsh -c qemu:///system resume
        kluster-worker` retries the write once there is room.
    -   **`shut off`**, with an `Out of memory: Killed process` line
        naming QEMU in `journalctl -k -b`: the host ran out of memory
        (physical/homelab-host.md §7.4).
    -   **`shut off` since the host booted**, with `fast` missing from
        `zpool list`: the pool that holds the worker's disks was not
        imported (physical/homelab-host.md §7.3).
    -   **`shut off` since the host booted**, with no `Kernel driver in
        use: vfio-pci` in `lspci -nnk -s 03:00.0`: the domain starts only
        with the A380 on that driver, and nothing on the host tries it
        again (physical/homelab-host.md §3).

**Where §3.1 takes over**: a control plane whose instance reads
`TERMINATED` is §3.1's lost node. One that answers the machine API with
a fault in what EPHEMERAL holds, which a reboot did not cure, has its
EPHEMERAL made again in place there, and keeps its instance. One that
is up and comes back from neither a reset at its console nor that
sitting is given up there, by its deliberate replacement.
The worker's domain or disk gone, or a worker given up, is §3.2, but
for one given up in a Talos rollout: a rebuild would boot the release
that failed on it, so it goes to the operator (§2.1). Two control planes
not ready at once is quorum to read before any replacement: §3.6, and
§3.7 where no member is left.

**`CloudNodesUnreachable`**, `urgent`: for ten minutes the home has had
the internet, and no target on any cloud node has answered vmagent, which
scrapes from the home site. It reads `up` of the jobs `etcd`, `kubelet`
and `node-exporter`, each of which has a target on every one of them, so a
fault of one exporter does not raise it. Every cloud node is cut off from
the home, or down, or vmagent fails to scrape or to list them all (step
3). In the first two, every route served from the home fails for a visitor
from outside, and a gated one refuses everyone out there. A route served
in the cloud alone goes on while its node runs, and so does the home
site's own front. In the last, nothing is out for visitors.

It stands in for alerts that cannot speak then, `GateCheckErrors`,
`RouteErrors`, `EtcdNoLeader` and `NodeNotReady` among them: each reads a
cloud node, or what kube-state-metrics learns from the API server, across
the same path. While no cloud node answers, no `ScrapeTargetDown` fires,
for the cloud's jobs or another (§6.4), and `AlertNotificationsFailing`
holds back (§4).

**An outage of the whole home raises nothing**, on purpose
(architecture.md §4.3). That the home has the internet is read off the
issue receiver, which is held at the home site and writes to GitHub every
five minutes or so (`IssueLegCheckIn`, §4): GitHub has answered a write
within the last eight minutes (`rules.HOME_ONLINE_WINDOW`). It needs no
cloud node. The receiver resolves at the home site's replica of the
cluster's DNS ([declarative/cluster-infra.md](declarative/cluster-infra.md)
§2), which asks the worker's own resolvers, public ones
([declarative/dns.md](declarative/dns.md) §3), and it leaves by the home's
uplink. Both conditions hold through the ten minutes,
so the minutes after an outage in which KubeSpan comes back raise nothing
either, and cloud nodes that stay away are reported ten minutes after the
internet is back.

**What it misses.** It needs an answer from GitHub. An incident of
GitHub's holds it back, or ends it eight minutes after the last write
where it fires, which an incident of three minutes can do, and it fires
again ten minutes after the writes go through. A restart inside the cut of
what the reading passes through ends it until the path is back: vmagent
then finds no target but the homelab host, since it asks the API server
for the others, and the home site's replica of the cluster's DNS knows no
name of the cluster. **So a push that goes away does not say that the path
is back**: step 6 does.

While the alert is silent in a cut that lasts, the push is the cluster's
check-in's (§4), as it is where the recent
store is on a cloud node, since vmalert and alertmanager are held at the
home site (declarative/cluster-infra.md §1 item 6) and the store is kept by
its claim alone. A cut shorter than ten minutes raises nothing, and
neither does one that a scrape gets through every ten minutes;
`kluster:kubespan_paths_reachable:5m` keeps both.

With the setup above:

1.  **The worker's own links**, from the home LAN, dialing the worker
    rather than the balancer:
    `tal -e "$WORKER" -n "$WORKER" get kubespanpeerstatuses` lists each
    cloud node and whether its link is up. Away from home, that takes a
    device that holds the overlay's tunnel (physical/gateway.md §2.2), or
    a shell on the homelab host. With neither, step 2's first question is
    next, and a phone answers it. A worker that does not answer there is
    step 5 of `NodeNotReady`, above. A home with no internet after all lost
    it after the alert's last reading: nothing in the cluster is to be
    repaired, and the uplink is the gateway's (physical/gateway.md §3).
2.  **Whether the control planes run, asked from outside the home.** A
    phone on mobile data, with the overlay's tunnel off, opens
    `https://unlimited-code.works/.well-known/matrix/server`. The blog
    answers it from two nodes, at least one of them in the cloud, so an
    answer on any of a few tries says that the balancer and a cloud node
    run. Cloudflare's own error page on every try says that none was
    reached. Then, at a workstation, `tal -n <address> version --short`
    for each of them. From home that call leaves by the uplink, beside
    KubeSpan and not over it.
    -   **Some answer the workstation**: those are up and cut off, step
        3, and each silent one is step 5 of `NodeNotReady` as well.
    -   **None answers the workstation, and the phone had its answer**:
        the nodes run, and the home reaches nothing at OCI. It is step 4,
        and no node is reset for it.
    -   **Neither had one**: the nodes are down, or the balancer is
        (§3.9). Step 5 of `NodeNotReady` reads each instance, and two or
        more lost is §3.6, or §3.7 where no member is left.
3.  **They run, so the path is cut.**
    `tal -n <a control plane> get kubespanpeerstatuses` is the other end
    of step 1's reading.
    -   **The worker down there, and the control planes up to one
        another**: the way between the home and the cloud is cut, step 4.
    -   **Every link up at both ends**: the nodes reach one another, so
        nothing is out for visitors, and what fails is the scrape. A
        target that is listed and fails is §6.4 step 2, whose targets
        page names the error of each, and one that is not listed is §6.4
        step 3.
4.  **Revert what last changed on that path**, where something did. The
    link is `51820/udp`, from the home to each cloud node:
    -   in the cloud, each node's own firewall and OCI's security rules,
        both `physical`'s ([declarative/physical.md](declarative/physical.md)
        §2);
    -   at home, the gateway's firewall, `physical`'s too
        (physical/gateway.md §4.2); its intrusion prevention, set in the
        console (physical/gateway.md §4.4); and a release of its firmware
        or its Network application (§2.10).

    `physical` reaches the worker's machine API over this same path, so a
    run that changes the worker's configuration fails there, on
    `dial tcp 192.168.70.10:50000: i/o timeout`, until the path is back.
5.  **Last, reboot the worker**, from the home LAN:
    `tal -e "$WORKER" -n "$WORKER" reboot`, which makes its links again.
    It is taken only where step 2's calls answered at home: the kubelet
    is given its pods by the API server, which it reaches through the
    balancer in this cut (architecture.md §3.2), and with that way cut
    too nothing at home starts again. It is last because it costs what
    the home still has. The applications there run on through the cut.
    After the reboot, a pod that needs the API server through the
    `kubernetes` Service does not start until the path is back, and no
    volume of `local` mounts, since the node driver of `topolvm` reads each
    from the API server first (`internal/driver/node.go` L165 at v0.43.0). So
    the databases and the monitoring at home stay down until then.

    **Where nothing changed, or the links stay down after it**, the fault
    is the provider's, OCI's, or the discovery service's by which the
    nodes find one another (architecture.md §2.1). What is left is to
    wait, and step 6 says when it is over.
6.  **Confirm**: in Grafana's Explore,
    `max(up{job=~"etcd|kubelet|node-exporter", node=~"cp1|cp2|cp3"})`
    reads 1, and the alert resolves at the next evaluation. The
    authentication canary's next run passes (§10.2 step 8), which says
    that a visitor's request reaches the home again. A job that still
    reports nothing raises its own `ScrapeTargetDown` five minutes later,
    and a node still away its own `NodeNotReady`.

**`NodeBooted`**, `routine`: the node the alert's `node` label names
booted, at the time its reading gives. Every boot raises it, whatever
came before: a reset, a panic, a reboot or an upgrade somebody ran, or a
machine that joins for the first time. It fires from the boot's first
scrape until 15 minutes after the boot, and reads the boot time that the
node exporter publishes over those 15 minutes, so a gap in the scrape,
such as a restart of the exporter or of vmagent, neither raises it nor
ends it.

There is one alert per node, so one issue holds all of a node's boots
(§4). A boot that follows the one before by more than about 20 minutes is
a new firing: it is commented there, and reopens the issue where it was
closed. A comment that gives the same time as the one before it is the
same boot, reported again by a vmalert that was away for more than four
of its evaluations, 80 seconds, within the 15 minutes.

**A loop faster than that is one firing, which posts once.** A boot
within the 15 minutes keeps the alert firing, and alertmanager posts a
firing alert again only at its repeat interval, four hours. It posts an
alert's end up to five minutes late, and a boot before that post counts
as the same firing too. So the issue stays open, not `已恢复`, with the
reading of its first boot, and nothing on it says that the node booted
again. An issue that still does not read `已恢复` 25 minutes after the
time its reading gives is such a loop, and step 4 shows every boot.

**What it does not see**: a boot that is first scraped more than 15
minutes later. What kept the scrape away that long is `NodeNotReady`'s,
or one of §6.4's alerts. vmagent and vmalert run on the worker, so where
its own boot keeps them away that long, the boot is not reported.

**What it can take for a boot**: a pause of the worker's domain stops the
worker's clock, and once the clock is set forward again, the boot time has
moved by as much. A worker that had run for less than 15 minutes by its
own clock can then be reported a second time.

With the setup above:

1.  **Whether somebody asked for it.** The reading's time falls in a
    sitting that boots nodes: §2.1's upgrade, §2.7's reboots, a
    replacement or a resize of this section, or a restore. The rebuild
    of the whole cluster (§3.5) raises one for each node that booted less
    than 15 minutes before the rules run again. Where
    `kub get node <node>` reads `Ready`, nothing below is read but the
    configuration it booted on, at the end of step 2, and step 5.
2.  **Whether Talos took the node down.** It unmounts the node's
    filesystems before a reboot it runs, so the next mount is a clean
    one. The kernel log says which it was, and is read soon, since its
    buffer turns over. The first command names the partitions of `STATE`
    and `EPHEMERAL`, and the second gives their mounts:

        tal -n <address> get volumestatus
        log=$(tal -n <address> dmesg) && grep -E 'XFS \([^)]+\): (Starting recovery|Ending)' <<<"$log"

    Each partition's first mount since the boot decides, and a log that
    no longer holds it is no reading:

    -   **`Ending clean mount`** on both is a reboot Talos ran: one
        asked of its machine API, a shutdown or a restart the host or OCI
        asked the machine for, or Talos's own after 70 minutes of a boot
        that did not finish (declarative/physical.md §6).
    -   **`Starting recovery`** on either is an end Talos did not run: a
        reset, a panic or a loss of power, step 3. A
        `talosctl reboot --mode force` unmounts nothing and reads the
        same.

    **At every boot, the same log says which configuration the node
    booted on**, and a log without the line is no reading:

        tal -n <address> dmesg | grep 'machine config loaded successfully'

    A line whose `sources` reads `["state"]` is the node's own
    configuration.
    `["oracle"]` on a control plane and `["nocloud"]` on the worker is the
    one it was launched with
    ([`acquire.go` L260–291](https://github.com/siderolabs/talos/blob/v1.13.14/internal/app/machined/pkg/controllers/config/acquire.go#L260-L291)),
    which is right at the first boot of a new instance or a new system
    disk. At any other boot, STATE has lost its filesystem, and the node
    runs an old configuration under a new identity. It is then given up:
    a control plane by §3.1's deliberate replacement, the worker by
    §3.2's rebuild.

    This boot alone shows it. Talos stores that configuration in STATE, so
    the next boot reads `["state"]`, and a preview plans nothing, because
    the provider reads no node's configuration back. A node comes to its
    launch configuration only by a boot, so no scheduled run compares the
    two.

    `NodeBooted` can miss this boot: under its new identity a control
    plane can be out of the reach of vmagent for up to half an hour (§3.2,
    "A worker on a new disk"), past the 15 minutes the alert reads. So the line is also read
    once a `NodeNotReady` or an `EtcdNoLeader` of a control plane is over
    with no `NodeBooted` beside it.

    **At every boot on Talos v1.14, the host's DNS is read as well.** It
    serves pods on two addresses, and `coredns` forwards to both. The IPv6
    one can be missing after a boot: its listener is started once, and where
    the address is not on the node yet, it is not tried again
    ([siderolabs/talos#15246](https://github.com/siderolabs/talos/issues/15246),
    fixed in v1.15.0). A replica of `coredns` on that node then answers about
    half of the lookups with an error, and no alert says why:

        tal -n <address> netstat --listening --udp --tcp | grep -F 'fd54:616c:6f73:0:204f:5320:444e:531:53'

    It passes with a line for UDP and one for TCP. With one missing, the
    configuration of the host's DNS is changed and changed back, since every
    change of it tries again each address that has no listener:

        for v in true false; do tal -n <address> patch machineconfig --mode no-reboot -p "{\"machine\":{\"features\":{\"hostDNS\":{\"resolveMemberNames\":$v}}}}"; done

    It ends as it began and interrupts nothing, and the reading is taken
    again. Only where the listener is still missing is the node rebooted, a
    control plane by §2.7 steps 1 to 3 and the worker by step 2's command,
    since a boot can meet the same fault again.
3.  **A reset or a panic.** A panic reboots the machine by itself, 10
    seconds after the kernel prints it on the console.

    -   **A control plane**: its console history, captured on the
        instance's page in OCI, holds the last lines its serial console
        printed. `Kernel panic` ahead of the boot is a panic. Lines that
        break off without one are a reset, and OCI's Audit page lists it
        where somebody asked OCI for it.
    -   **The worker**: nothing records its console. On the homelab host,
        `ps -o lstart= -p "$(pgrep -of 'guest=kluster-worker,')"` prints
        when its QEMU started. A start just ahead of the boot is a domain
        that was off, and what ended it is the host's to say (step 5 of
        `NodeNotReady`, above). A QEMU older than the boot is a machine
        that was reset in place: by `virsh reset`, where somebody ran it,
        and otherwise by a panic.
4.  **Whether it is a loop.** In Grafana's Explore,
    `node_boot_time_seconds{job="node-exporter", node="<node>"}` over the
    last day takes a new value at each boot. More than one that nobody
    asked for is a loop, and what last changed on the node, an upgrade or
    an applied configuration, is read first. On a control plane each turn
    takes a member of etcd away and brings it back, so §2.7 step 1 is read
    for the others. A control plane that goes on looping is given up by
    §3.1, and the worker by §3.2. A loop that never gets as far as the
    node exporter is `NodeNotReady`'s.
5.  **Close once the title reads `已恢复`**, within about 20 minutes
    of the node's last boot, and not before. A boot that follows while the
    alert still fires posts nothing, so an issue closed too early stays
    closed through it. A node that is `Ready` again after one boot has
    nothing to repair. The issue is closed with how the node went down,
    and with the console's lines where it was a panic.

    **The finished pods of Deployments are deleted first**, whichever node
    booted. A node shut down without a drain leaves each Deployment's pod
    there, `Completed` or `Error`, beside the one that replaced it, and a
    finished pod still counts as a user of its claims. A deploy that
    replaces one of those claims then waits ten minutes for the old one to
    go, and fails on `kubernetes.io/pvc-protection`. This deletes the
    finished pods of Deployments, on every node, and leaves those of a
    Job, which are its history:

        kub get pods -A -o json | mise x -- jq '.items |= map(select((.status.phase | IN("Succeeded", "Failed")) and any(.metadata.ownerReferences[]?; .kind == "ReplicaSet")))' | kub delete -f -

    `No resources found` is a boot that left none. A deploy that failed so
    passes when it is run again after that.

-   **§3.1 Cloud CP node.** Trigger: hardware loss, A1 reclamation,
    or deliberate rebuild; or, on a node that keeps its instance, a
    fault in what EPHEMERAL holds, or a volume configuration that Talos
    reads only when it makes EPHEMERAL. Either of these two has
    EPHEMERAL made again in place (below).
    **Rule: no instance is destroyed through the
    program.** Each node's instance is protected, so the engine refuses
    to delete it and refuses its replacement, planned or targeted,
    before it creates anything, while a refresh still drops an instance
    that reads back gone (declarative/physical.md §1). A lost node is
    recovered by a targeted `refresh --run-program` and an `up`. A
    deliberate replacement makes the node a lost one on purpose, one
    node per sitting, and takes the same recovery.

    **The peak recorder runs around either path** (§8.5), in a terminal
    of its own at the root of the checkout, from before the refresh, or
    before the termination of a deliberate replacement:

        mise x uv -- uv run perf record .claude/peaks

    Once the `up` has written the new node's address, it is stopped with
    Ctrl-C and started again with the same command, which appends to the
    file and reads that address. After the closing readings it is
    stopped, `mise x uv -- uv run perf import .claude/peaks` writes the
    file into the history store, and the file is deleted.

    The program has no delete-first path for the node holding the
    **dedicated VIP**. A targeted destroy of that instance reaches its
    dependent, the reserved public IP, whose `private_ip_id` is the
    instance's primary private IP. That address is protected because it
    is identity-bearing, and lifting that protection to let the destroy
    through deletes it. OCI keeps a reserved IP whose private IP is
    deleted, unassigned, and the primary private IP goes with the
    instance, so both paths below keep the address and re-point it with
    one update of its `private_ip_id` (`components/cloud/nodes.py`).

    Facts that shape both paths:

    -   **No control plane is created while the home site is away.** An
        `up` of `physical` with no target, and the preview ahead of it,
        opens a session to the homelab host's libvirt and fails where it
        gets none
        ([`provider.go` L60–78](https://github.com/dmacvicar/terraform-provider-libvirt/blob/v0.8.1/libvirt/provider.go#L60-L78),
        at v0.8.1, which the pinned `pulumi-libvirt` bridges), and its
        health gate reads the worker. So a lost node stays lost until the
        site answers, and no deliberate replacement is begun before. What
        that costs: etcd takes writes on the two members left and
        tolerates no further loss, the next one being §3.6; the front door
        is on two nodes; and what only the lost node held is gone until it
        is made again: its claims of `local`, which `make-again` (§3.8)
        can make on the nodes left once the `Node` is deleted and ahead of
        the refresh below, and, with the dedicated VIP's node, hath, which
        waits for the node.
    -   **The re-created node joins by itself** from its `user_data`,
        the cluster being live, and one whose etcd service is `Failed`
        on the join timeout joins after its next boot
        (declarative/physical.md §6). A control plane joining etcd with
        an empty data directory first removes any member that carries
        its own hostname (physical/gateway-cutover.md §5), and every
        node's hostname is its declared name (declarative/physical.md
        §2), so the member a lost node leaves behind goes with that
        join. `tal -n "$CPS" etcd members` after the `up`, with the
        setup taken again from the new outputs, lists one member per
        control plane, and a member still listed for the
        lost node is removed, by the ID that list gives it, with
        `tal -n "$(ip_of <another node>)" etcd remove-member <ID>`.
    -   **A1 capacity at the create is the known risk.** The standing
        quorum holds the capacity of the other two while one create
        hunts, so a lost node is re-created promptly; a create that is
        refused fails that instance alone, and the same `up` again
        retries it. The quotas hold the fleet and no node more
        (cluster/nodes.md §3.2), and OCI stops counting a terminated
        instance against them within ten minutes of its reading
        `TERMINATED`. A create refused on the quota rather than on
        capacity is retried the same way.
    -   **What follows the node is the program's.** The balancer's
        backends name the instance or its GUA. A node carrying a
        **block volume** has it attached again by the program
        (declarative/physical.md §6). On the dedicated VIP's node the
        reserved IP's `private_ip_id` names the instance's primary
        private IP, read off its primary VNIC. The day-1 chain names
        each node by its private address. A changed `node` updates the
        `Bootstrap` in state and bootstraps nothing: the pinned
        provider's update writes the plan into state and calls no node
        (`talos_machine_bootstrap_resource.go` in
        `terraform-provider-talos` v0.11.0, which `pulumiverse-talos`
        0.8.1 bridges).

    **A lost node.** OCI terminated it: the instance reads
    `TERMINATED`. The other control planes pass §2.7 step 1, each with its
    member list, before anything here runs, and a member of theirs that
    hangs is cured first, by §3's step 3. A node that is up but given up
    is terminated then, by the deliberate replacement's termination step
    below, with the etcd steps it can no longer take left out. From the
    root of the checkout that holds `.credentials/`,
    with `tal` and `CPS` the setup of physical/gateway-cutover.md §8.1, `kub`
    the cluster's `kubectl` under the workstation's kubeconfig, which
    `credentials derived sync --only kubeconfig` writes, and `<node>` the
    lost node's name (`cp2`):

        kub() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" "$@"; }
        ocid() { mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --arg t "$1" --arg n "$2" '.deployment.resources[] | select(.type == $t and .outputs.displayName == $n) | .id'; }
        ask() { timeout 20 mise x -- talosctl --talosconfig "$TC" "$@"; }
        credentials derived oci-physical read "$(ocid oci:Core/instance:Instance kluster-<node>)"
        kub delete node <node>
        urns() { mise x uv -- uv run ci-stack physical stack --show-urns | sed -n 's|.*URN: \(urn:.*\)$|\1|p' | grep -E "$1"; }
        S=$(urns '\$oci:NetworkLoadBalancer/backendSet:BackendSet::' | wc -l); echo "$S"
        T=($(urns '::kluster:cloud:CloudNodes\$oci:(Core/instance:Instance::kluster-<node>|NetworkLoadBalancer/backend:Backend::kluster-nlb-.*-<node>)$'))
        printf '%s\n' "${T[@]}"                  # the instance, and its backend in each backend set
        [ "$S" -gt 0 ] && [ ${#T[@]} -eq $((1 + S)) ] && mise x uv -- uv run ci-stack physical refresh --run-program "${T[@]/#/--target=}"
        mise x uv -- uv run ci-stack physical preview --diff
        mise x uv -- uv run ci-stack physical up

    `ocid` prints the identifier that `physical`'s state records for
    the resource of that type and display name. `ask` is `tal` with a
    bound on each call, for the member lists of §2.7 step 1 and the waits
    on a node that is going down. `read` prints the
    instance's state, `TERMINATED` for a node OCI terminated, as OCI
    reports it under `physical`'s own OCI credential, read out of the
    stack's configuration with the passphrase in its workstation slot
    (credentials.md §4.4). `kub delete node` removes the Node object
    the lost machine registered, so that the new machine registers one
    of its own rather than inheriting the old one's cordon and status.
    It also gives up every claim of `local` that was on the node, which the
    driver then deletes (cluster/storage.md §3.4), so it is run only once
    the `read` ahead of it printed `TERMINATED`.
    A URN carries `$`, which the array keeps as
    it is, since the output of a command substitution is not expanded
    again. A component of
    `physical` hangs off the stack itself, so its type opens the URN's
    type chain, after the project's `::`, and a resource it holds
    follows it after a `$`:
    `urn:pulumi:physical::kluster-py::kluster:cloud:CloudNodes$oci:Core/instance:Instance::kluster-cp1`.
    A pattern anchors on the component as `::kluster:cloud:CloudNodes`,
    never as `$kluster:cloud:CloudNodes`, which no URN of the stack
    contains.

    **A list goes to a command only at the count the step knows.** `S`
    counts the balancer's backend sets, one per forwarded port and
    family, and every node has one backend in each. The `[ … ] &&` runs
    the refresh only when the list holds that count, because a list
    that matched nothing leaves the refresh with no `--target`, and a
    `refresh`, `destroy` or `preview` with no target acts on the whole
    stack.

    On the dedicated VIP's node the targets add the
    `oci:Core/publicIp:PublicIp` under `kluster:cloud:CloudNodes`, and
    the `oci:Core/volumeAttachment:VolumeAttachment` under
    `kluster:cloud:NodeVolume`: the pattern gains
    `|::kluster:cloud:CloudNodes\$oci:Core/publicIp:PublicIp::|::kluster:cloud:NodeVolume\$oci:Core/volumeAttachment:VolumeAttachment::`
    and the count is `$((3 + S))`. The refresh drops what reads back
    without an ID: the instance and, on that node, the attachment,
    whatever its `protect` (declarative/physical.md §6, whose fallback
    applies if it stays). The reserved IP stays, and its state keeps
    the old `private_ip_id`, because the provider leaves the field as it
    was where OCI answers none: whether the address is unassigned is
    read off OCI. The backends stay as well, because OCI keeps the
    backends of a terminated instance. The preview plans the creates of what the refresh dropped, the replacement of each of the
    node's backends, on that node the reserved IP's one update naming
    the new instance's primary private IP, and changes to the day-1
    resources that name the node's address. Any other plan, the volume
    itself above all, is a diff nobody expected, and nothing is applied
    until it has been read.

    **The gate is read once, at the end of the `up`.** The refresh reads
    the instance as gone, which leaves its address unknown to the
    program, and the gate's check is not made while an input of it is
    unknown (declarative/physical.md §2). The preview, and the one that
    opens the `up`, pass the same way, on the address of an instance
    still to be created. The `up` makes the check once the instance is
    created and every node applied, every node named, and waits the
    provider's ten minutes there for the new node. An `up` that fails
    there has made every step and written none of the stack's outputs,
    which hold Pulumi's unknown sentinel for the node's address and for
    the kubeconfig from the refresh on (framework/pulumi.md §1.4). The
    same `up`, once the node reads `Ready`, reads the gate in its
    preview and writes them.

    **The deploy chain follows the `up`, dispatched as at the end of
    §3.4**: `plan-physical` finds no diff, `up-physical` is skipped, and
    `up-cluster` runs. OCI picks a re-created instance's
    addresses again, so the node's entries in the
    `node_private_ips` and `node_guas` outputs move (§3.5).
    `k8s-base` reads them for the `internet` pool's blocks and the
    Gateways' addresses (`components/cilium`), and `apps` for the
    addresses of the Services the balancer fronts (`components/apps`),
    so until both have run the new node takes no traffic the balancer
    hands it.

    **What the lost node held is made again by `make-again`, §3.8**, once
    the node is `Ready` and that chain has ended: each backed claim of
    `local` from its newest copy, one under `off` empty, and each database
    from its own archive. A metrics store's claim waits for no command: the
    VictoriaMetrics operator makes it again, and the store restores itself
    from its last hourly backup (cluster/storage.md §5). The log store's
    is made again by the same operator, and the store starts empty
    (§15.2). The node's volumes went with its system disk, and its claims
    with the `Node`, which is read first:

        claims=$(kub get pvc -A -o json) && mise x -- jq -r --arg n <node> '[.items[] | select(.spec.storageClassName == "local" and .metadata.annotations["volume.kubernetes.io/selected-node"] == $n)] | (.[] | "\(.metadata.namespace)/\(.metadata.name) made \(.metadata.creationTimestamp), \(.metadata.deletionTimestamp // "stands")"), "\(length) claims"' <<<"$claims"
        mise x uv -- uv run make-again

    It passes on `0 claims`, and a claim listed with a second time is being
    deleted, which `make-again` waits for. One that `stands` and was made
    earlier than the loss is given up by hand, `kub -n <namespace> delete
    pvc <claim> --wait=false`, and recorded on the issue: the driver did
    not delete it, and `make-again` would take it for a claim that is
    whole. One made later is on the new node, and is left.

    **A deliberate replacement.** The node is up and is to be replaced
    by a new instance. The order is delete-first: the old instance is
    terminated, and the recovery is the lost node's. The A1 quotas hold
    the fleet and no node more (cluster/nodes.md §3.2), so the cloud
    refuses a replacement launched beside the node it replaces. From the
    termination until the new member is promoted, etcd runs on two
    members and tolerates no failure. If the AD refuses the create, that
    lasts as long as the hunt, which may be days (cluster/nodes.md
    §3.1), and a second loss inside it is the rung of cluster/nodes.md
    §5 that loses two nodes, which is §3.6. One node per sitting, and no
    second node until the closing readings pass. The first deliberate
    replacement runs on a node that holds neither the dedicated VIP nor
    a claim reading 3 lists, and the dedicated VIP's node is replaced
    this way only once one has passed.

    The setup is the lost node's above, the `kub`, `ocid` and `ask` lines
    of its block included, with `ip_of` from the same setup of
    physical/gateway-cutover.md §8.1 and `<node>` the node to be
    replaced.

    **Readings, all of which pass before anything is written.**

    1.  *Quorum is whole.* §2.7 step 1 passes: one leader, the same on
        every row, no error, and from each control plane a member list
        with a row per control plane, none a learner.
        `tal -n "$CPS" etcd alarm list` then prints no alarm, and
        `kub get nodes` shows every node `Ready`.
    2.  *The AD has capacity.* §3.4's capacity reading, at the declared
        size, passes for the AD the node's instance names, its
        `availabilityDomain` in `ci-stack physical stack export`, taken in the
        hour before the termination. It is a reading and no reservation:
        the node's place in the AD is given up at the termination.
    3.  *What the node holds is given up knowingly.* This lists the
        class and the claim of every volume whose node affinity names
        `<node>`:

            pv=$(kub get pv -o json) && mise x -- jq -r --arg n <node> '[.items[] | select(any(.spec.nodeAffinity.required.nodeSelectorTerms[]?.matchExpressions[]? | select(.key == "kubernetes.io/hostname" or .key == "topology.topolvm.io/node") | .values[]; . == $n))] | (.[] | "\(.spec.storageClassName) \(.spec.claimRef.namespace)/\(.spec.claimRef.name)"), "\(length) volumes"' <<<"$pv"

        Its last line counts the volumes listed, `0 volumes` on a node
        that holds none. A read that does not end on that line is no
        reading, and the sitting does not go on: `jq` reads only what
        `kub` returned, so a failed read prints `kub`'s error and no
        count, rather than the empty list of a node that holds nothing.

        A volume of `local` dies with the instance's system disk, which
        the thin pool is on (cluster/storage.md §2). The delete of the
        `Node` object then deletes its claim as well, and `make-again`
        makes it again: a backed one from its newest copy, and one under
        `off` empty. A metrics
        store's is made again by the VictoriaMetrics operator, and the
        store restores itself from its last hourly backup. The log store's
        is made again by the same operator, and the store starts empty.

        So each such claim is replicated or backed up before the sitting goes
        on, or given up by its owner, as the log store's is (§15.2). A backed
        claim's copies are its backup, and it comes back after the recovery by
        §3.8; what it took since its last copy, up to its class's period
        (cluster/storage.md §5), is given up. A claim under `off` is given up,
        and starts empty. A node volume loses nothing, since the block volume
        outlives the instance. It is not listed, since the static volume
        over it names the node by the row's label.

        A database's instance claim, `<name>-1`, goes with the node, and
        the database is made again ahead of the drain, below. It starts
        from its archive alone, so the node is not replaced unless this
        prints `True`:

            kub -n <namespace> get cluster <name> -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].status}{"\n"}'
    4.  *On the dedicated VIP's node*, the outage is accepted for the
        sitting: the reserved address answers nothing and hath is
        offline until the chain's `Up apps`, where hath's Service asks
        for the address.

    **A database on the node moves off it first.** Each claim
    `<name>-1` that reading 3 lists is a database's. With the node
    cordoned, `kub cordon <node>`, its `Cluster` is made again on another
    node of the database's architecture, by §3.8's path for a database
    that still answers, whole, so that the application is back before the
    drain. Reading 3, taken again, then no longer lists the claim. Where no
    other node of the architecture is there, the same path runs up to its
    delete, and the application stays at zero until the recovery below,
    whose `make-again` makes the database with the node's claims. The
    chain is held from that zero until the `terminate` below has ended
    (§3.8): a merge could otherwise start the application again on a
    database about to be lost. A database whose last segment the
    archive does not take stops the sitting, and `kub uncordon <node>`
    undoes the cordon.

    **The node is emptied and stepped down.**

        kub drain <node> --ignore-daemonsets --delete-emptydir-data
        tal -n "$(ip_of <node>)" etcd forfeit-leadership
        (umask 077; tal -n "$(ip_of <another node>)" etcd snapshot ~/.talos/kluster-etcd-before-<node>.snapshot)

    §2.7 step 1 then passes again, with a leader that is not `<node>`: the
    drain can take long, and this is the last reading of the members that
    stay ahead of the termination. The drain is undone by
    `kub uncordon <node>`, and a forfeited leadership needs no undoing.
    The snapshot holds all of etcd's data, the cluster's Secrets among it,
    so it is written beside the talosconfig and readable by the operator
    alone. It holds etcd as it stood when the window opened: should a
    second node be lost inside the window, §3.6 takes the survivor's own
    data, which is newer. The node does not
    leave etcd: its member is removed by the new instance's join, as a
    lost node's is, so the one step that cannot be taken back is the
    next.

    **The instance is terminated**, at a count of one:

        I=($(ocid oci:Core/instance:Instance kluster-<node>)); printf '%s\n' "${I[@]}"
        [ ${#I[@]} -eq 1 ] && credentials derived oci-physical terminate "${I[@]}"

    `terminate` deletes the instance with its boot volume and prints
    both once they read `TERMINATED`, as in §3.5's step 3. On the
    dedicated VIP's node,
    `credentials derived oci-physical read "$(ocid oci:Core/publicIp:PublicIp kluster-vip1)" "$(ocid oci:Core/volume:Volume kluster-hath-cache)"`
    then prints `lifetime=RESERVED assigned=-` and
    `AVAILABLE attached-to=-`, and anything else stops the sitting
    before the refresh. `tal -n "$CPS" etcd status` answers from the
    other two nodes with one leader, and errs on the terminated one.

    **The recovery is the lost node's block, from its `read` line on**:
    the `read` printing `TERMINATED`, the delete of the Node object, the
    count-gated targeted refresh, the preview, and the `up`. A create
    the AD refuses fails that instance alone and leaves the cluster on two
    members; the same `up` again retries it, and nothing else is tried
    in between.

    **Closing readings**, with the setup taken again from the new
    outputs: reading 1 passes again, three members and no learner, and
    `<node>` is `Ready` and not cordoned. The etcd fsync item of
    declarative/physical.md §6 reads the new boot volume's figures, which
    are recorded on the issue beside their baseline as a diagnostic and
    hold nothing up. The deploy chain of the lost node's path has run to
    the end of `Up apps`, and the `internet` pool holds the new node's two
    addresses, which this prints, one line each:

        G=$(mise x uv -- uv run ci-stack physical stack output node_guas --json | mise x -- jq -r --arg n <node> '.[$n]')
        kub get ciliumloadbalancerippool internet -o json | mise x -- jq -r '.spec.blocks[].cidr' | grep -xF -e "$(ip_of <node>)/32" -e "$G/128"

    On the dedicated VIP's node, two more: the `read` above shows an
    assigned reserved address and an attached volume, and the items of
    declarative/physical.md §6 for the node volume that need no pod
    pass.

    **Not established, and read by the first run that meets it:**

    -   whether a re-created control plane passes the gate inside the
        provider's ten minutes, counted from its last apply;
    -   a re-created control plane joining a live cluster under its old
        name: the join removing the old member, the new one listed as a
        learner and then promoted, with two members live throughout;
    -   what the new kubelet, Cilium and Talos discovery keep of the old
        machine once its Node object is deleted;
    -   whether an `up` with the lost node's resources as its only targets
        opens the session to the homelab host;
    -   `make-again` for a lost node's claims while the node is still lost,
        ahead of the refresh above, which leaves `physical`'s outputs
        unknown to `apps`.

    **EPHEMERAL made again in place.** **Rule: a control plane whose
    EPHEMERAL must be made again, to take a volume configuration or to
    be rid of a fault in what it holds, is reset in place with
    `--system-labels-to-wipe EPHEMERAL` and `--reboot`, one node per
    sitting; a replacement is for a node that does not come back.** A
    control plane takes its thin pool this way: its configuration caps
    EPHEMERAL and declares the raw volume `local` beside it, which finds
    no room while EPHEMERAL fills the boot volume, and Talos reads the
    cap only when it makes EPHEMERAL (declarative/physical.md §2,
    "Document kinds"). The reset wipes EPHEMERAL and drops its partition
    and keeps STATE, so the node boots its own configuration under its
    own identity; the instance, its boot volume and its addresses are
    untouched, and the next boot makes EPHEMERAL at its cap and the raw
    volume in the room it leaves. A raw volume already made is left as it
    is, so a reset of EPHEMERAL keeps the node's claims of `local`, where
    a replacement loses them with the boot volume. A deliberate
    replacement reaches the same state, at the price of the node's place
    in the AD, which the cloud may refuse to give back for days. The
    first sittings run `cp2`, then `cp3`, then `cp1`: the first two hold
    neither the dedicated VIP nor a claim, and `cp1`'s stops hath for
    its length, which is a drain, a reboot and the node's images pulled
    again one at a time, inside the 25 minutes after which `HathOffline`
    fires (§10.4).

    **No reset of a control plane names STATE, and none is asked without
    a label or without `--reboot`.** Each names the one partition its
    sitting makes again, EPHEMERAL here and in §3.6, and `r-local` in
    §12.3. With STATE among its labels, a node boots by itself on the
    configuration its instance launched with: Talos reads `user_data`
    wherever STATE holds no configuration, the program does not keep
    `user_data` current, and it plans an apply only for a node whose
    rendering changed (declarative/physical.md §1, §2). That node also
    draws a new identity at its old addresses, which the other nodes can
    leave out of KubeSpan for up to half an hour (§3.2, "A worker on a
    new disk"), and etcd's members reach one another over KubeSpan. With
    no label the reset wipes the whole boot volume, its boot partitions
    and the raw volume among it, and an instance has nothing else to
    boot from. Without `--reboot` the node powers off when the wipe
    ends. Neither wider wipe cures what EPHEMERAL alone does not: a node
    that takes a reset serves the machine API under a configuration it
    has read, and one that is wrong is an apply's to cure.

    **No `physical` run happens inside a sitting**, the deploy chain's
    included. `physical`'s health gate, `TalosDay1.health`, fails while
    any node is cordoned or down, and the node is one or the other from
    the reset until its closing readings, so any run in between fails
    the gate. It fails ahead of its first step, unless its plan creates
    or replaces a resource the check waits on, such as the worker's
    domain: that preview does not make the check (declarative/physical.md
    §2), and an `up` from the checkout fails only at its end.
    `deploy.yml` runs on every push to `main`, so any merge, a
    dispatcher's or an automerge, starts the chain, and whatever else
    runs the program meets the same gate. Before the reset,

        mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status --jq 'length, (.[] | select(.status != "completed"))'

    prints how many runs it read, with nothing after that count, and a
    count of 0 is no reading. A run it lists is not over, whatever its
    status says. It is let end, and one that waits at `up-physical`'s
    approval, whose status is `waiting`, is cancelled by the command
    framework/ci.md §3.3 gives for a run that applies nothing. No merge
    lands until the closing readings pass. A run of the chain that
    starts anyway applies nothing: it fails at the gate
    in `plan-physical`, leaving no lock, or, where its plan creates or
    replaces such a resource, waits at `up-physical`'s approval, which is
    not given inside a sitting.
    Approved with the node still down, a plan that creates goes on to
    its `up`, and one that replaces fails at the gate in the refresh
    ahead of it, which writes what it read (framework/ci.md §3). The
    chain is dispatched again once the closing readings pass, with
    `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`.

    The setup is the deliberate replacement's, with `<node>` the node
    whose EPHEMERAL is made again, and one function more, which prints
    each of the node's two volumes with its phase and its size:

        vols() { tal -n "$(ip_of <node>)" get volumestatus -o json | mise x -- jq -r 'select(.metadata.id == "EPHEMERAL" or .metadata.id == "r-local") | "\(.metadata.id) \(.spec.phase) \(((.spec.size // 0) / 1073741824 * 10 | round) / 10) GiB"'; }

    **Readings, all of which pass before anything is written.**

    1.  *Quorum is whole*: the deliberate replacement's reading 1.
    2.  *The configuration waits for room.* `vols` prints `EPHEMERAL
        ready` at the disk's size, about 47.8 GiB, and `r-local failed`
        at 0 GiB: the raw volume is declared and finds no room.
        `tal -n "$(ip_of <node>)" read /proc/modules | grep -c '^dm_thin_pool '`
        prints `1`, and `kub get node <node> -L kluster.ucw.phd/thin-pool`
        shows `local` in the label's column: the module and the label
        need no room, and arrived with the configuration.
    3.  *No claim is on EPHEMERAL*: every volume the deliberate
        replacement's reading 3 lists is of the class `local`, in the raw
        volume, which the reset leaves, as it leaves a node volume, on a
        disk of its own. What it wipes is etcd's data, whose member the
        reset removes first, the node's images and logs, and its pods'
        `emptyDir`s. A volume of another class is read, and given up or
        moved, before the reset.

    **The node is stepped down and reset.**

        tal -n "$(ip_of <node>)" etcd forfeit-leadership

    §2.7 step 1 then passes again, with a leader that is not `<node>`, and
    the reset follows:

        (umask 077; tal -n "$(ip_of <another node>)" etcd snapshot ~/.talos/kluster-etcd-before-<node>.snapshot)
        N=$(ip_of <node>); B=$(tal -n "$N" read /proc/sys/kernel/random/boot_id); echo "$B"
        [ -n "$B" ] && tal -n "$N" reset --graceful --reboot --system-labels-to-wipe EPHEMERAL --wait=false

    The snapshot is the deliberate replacement's, kept the same way. The
    reset starts only where `$B` holds the id of the boot it ends.
    `--graceful` has Talos cordon the node, drain it, and remove its etcd
    member before the wipe, so the other two members form the cluster,
    two of two its quorum: etcd tolerates no failure from here until
    the new member is promoted, and a second node lost in that window
    is §3.6. With `--wait=false`, `talosctl` returns once the node has
    taken the request, and the wait is on the node:

        SECONDS=0
        until
            b=$(ask -n "$N" read /proc/sys/kernel/random/boot_id); v=$(ask -n "$N" etcd members | grep -c 'false$')
            s=$(kub --request-timeout=20s get node <node> --no-headers | awk '{print $2}')
            echo "${SECONDS}s: boot ${b:-unread}, not ${B:?was not read before the reset}; $v voters of 3; node ${s:-unread}, for Ready"
            [ -n "$b" ] && [ "$b" != "$B" ] && [ "$v" = 3 ] && [ "$s" = Ready ]
        do [ "$SECONDS" -lt 1800 ] || { echo 'not back within 30 minutes'; break; }; sleep 10; done

    Each pass prints three readings beside what each waits for: a boot id
    other than `$B`, three etcd members that are no learners, and the
    node `Ready`, which reads `Ready,SchedulingDisabled` while it is
    cordoned. The last two count only beside a changed boot id, which is
    read ahead of them, since the old boot passes both until it is
    cordoned. A read that fails counts as not met, as the reads of the
    node do while it is down; it prints its error, or nothing where `ask`
    cuts it at its bound. The wait refuses to run where `$B` is empty,
    since the old boot would pass it, and it ends at the first pass that
    meets all three, or after 30 minutes; a node that meets the first two
    and stays cordoned is closing reading 3's, and need not be waited
    out. A node that rebooted without the wipe meets all three too, so
    the closing readings decide, and their first tells the two apart.

    On the way up, Talos makes EPHEMERAL first, at its cap, and then the
    raw volume; etcd's data went with EPHEMERAL, so the member joins
    again as a learner and is promoted; and the kubelet registers into
    the `Node` it had, which Talos cordoned at the reset. Talos lifts
    its own cordon once the node is running again, and only its own,
    which it marks with the annotation `talos.dev/cordoned`; the closing
    readings read the cordon rather than assume it gone.

    **A node that does not come back.** One the wait ran out on is read by
    §3's steps 2 to 5. One that still answers with `$B` never rebooted,
    and `tal -n "$N" dmesg` says where its reset stopped. A graceful
    reset that fails where it takes the member out of etcd wipes nothing,
    and Talos reboots the node by itself on the failure (`runEntrypoint`
    in `machined/main.go`, Talos v1.13.9): the node comes back under a
    new boot id on the EPHEMERAL it had, and which reset it takes next is
    read as in "A fault in what EPHEMERAL holds" (below). One that stays
    down is given up by the deliberate replacement above, from its
    termination step on, its etcd steps left out: its member has already
    left, so there is no leadership to forfeit and no member for the new
    instance's join to remove. The cluster stays on two members until the
    new member is promoted, and a second loss inside that is §3.6. A node
    that comes back with `r-local` not `ready` runs as it did before the
    sitting, on an EPHEMERAL at its cap, and the next sitting waits until
    `tal -n "$(ip_of <node>)" get volumestatus r-local -o yaml` has been
    read and recorded on the issue.

    **Closing readings**, which the next sitting waits for:

    1.  `vols` prints `EPHEMERAL ready 16 GiB` and `r-local ready 30
        GiB`: EPHEMERAL at its cap, and the raw volume made.
    2.  The deliberate replacement's reading 1 again: three members,
        none a learner, one leader, and no alarm.
    3.  The node is `Ready` and not cordoned:

            kub get node <node> -o json | mise x -- jq -r '"\(.status.conditions[] | select(.type == "Ready") | .status) unschedulable=\(.spec.unschedulable // false)"'

        prints `True unschedulable=false`. A node that reads `Ready`
        and still `unschedulable=true` is a cordon Talos did not undo,
        which `kub uncordon <node>` does, and the run's record says so.
    4.  The node's thin pool is built, and its room is offered:

            kub -n topolvm-system logs "$(kub -n topolvm-system get pods -l app.kubernetes.io/component=node --field-selector spec.nodeName=<node> -o name)" -c thin-pool --tail=1
            kub get csistoragecapacities -A -o json | mise x -- jq -r --arg n <node> '.items[] | select(.storageClassName == "local" and .nodeTopology.matchLabels["topology.topolvm.io/node"] == $n) | .capacity'

        print a line that reads `built`, and the pool's free room. The
        driver reads its volume groups every ten minutes, so a pool
        built after the driver started is offered within that. A line
        that reads `refused` names the volume group the partition
        carries, or the end of it that is not zeros, and the node takes
        no claim of `local` until a person has read the partition
        (cluster/storage.md §3.4).
    5.  The etcd fsync item of declarative/physical.md §6, for the
        node's member, recorded on the issue beside its baseline as a
        diagnostic that holds nothing up.

    **A fault in what EPHEMERAL holds** takes the same sitting, one node
    per sitting, after a reboot and ahead of a replacement. Such a fault
    is an etcd member that does not start, on data it cannot read or as
    a member the cluster has removed, or whose data etcd's `CORRUPT`
    alarm names; the state of the kubelet or of
    `cri`, the containerd that runs the pods; or an EPHEMERAL that is
    full or does not mount. The reboot comes first because it gives
    nothing up, and a member that still has its data joins again with
    it. The sitting keeps what a replacement gives up, the node's place
    in the AD, its addresses and its claims of `local`, and etcd stands
    on two voters for the minutes of a reboot and a join, where a
    replacement's window lasts as long as its hunt. It does not cure a
    release that misbehaves, which no label removes; a boot volume that
    fails under its filesystems; or a node that does not answer the
    machine API. The first is §2.1's, whose `rollback` comes ahead of
    this sitting. The last two are given up, by the deliberate
    replacement above.

    The sitting is the one above, with these differences.

    1.  *Reading 1 is of the other two control planes.* With their two
        addresses in `O`,

            O="$(ip_of <one>),$(ip_of <the other>)"
            a=$(ask -n "$O" etcd alarm list) && echo "read: ${a:-no alarm}"

        both pass §2.7 step 1: each prints a member list that holds both
        as voters, and `ask -n "$O" etcd status` shows one leader, the
        same on both rows and one of the two, and no error.
        `kub get nodes` shows both `Ready`, and the alarms print
        `read: no alarm`. One alarm passes beside them: a `CORRUPT` one
        whose `MEMBER` is the ID that the lists hold for `<node>`, which
        `etcd status` repeats under `ERRORS` on both rows, in decimal.
        A `NOSPACE` alarm is the store's size and no member's fault, and
        this sitting does not cure it, since the new member takes the
        store over whole. By itself it stops the sitting, and §8.8 is its
        cure. Beside a `CORRUPT` alarm that passes, the sitting goes on,
        because under `CORRUPT` etcd refuses the deletes and the
        compaction that §8.8 waits for. Item 5's disarm then lifts both,
        §8.8 follows from its step 1, and the closing readings are taken
        after it.

        Beside a `CORRUPT` alarm that names `<node>`, one of the two, or
        both, can be down with `found data inconsistency with peers` at the
        end of the log: the member compared its data with its peers' as it
        started, and exited. The lines ahead of that one,
        `found different hash values from remote peer`, name each peer it
        differs from, by the address under `remote-peer-endpoints`.

        -   *They name `<node>` alone*: the member is healthy, and is not
            reset. `<node>` is rebooted, by
            `tal -n "$(ip_of <node>)" reboot`, which wipes nothing. The
            member starts by itself while the etcd of `<node>` is down, and
            that etcd then exits in its turn, beside the two. This reading
            is taken again, and nothing is reset before both pass it.
        -   *They name the third as well*: its data is at fault too, so the
            third alone is whole. Nothing is rebooted or reset, and which
            of the two is made again first is decided on the issue.

        While a member is down, the leader raises a second `CORRUPT` alarm,
        whose `MEMBER` is all zeros, and that one passes too.

        Anything else is a second member at fault: one that
        hangs is cured first, by §3's step 3, and for any other, quorum is
        read before any reset (§3.6). Where `<node>` itself leads, its
        leadership is forfeited first and the reading taken again. The ID
        listed for `<node>`, or that none is, is kept for the closing
        readings.
    2.  *Reading 2 is of the fault.*
        `tal -n "$(ip_of <node>)" version --short` answers.
        `tal -n "$(ip_of <node>)" get volumestatus EPHEMERAL` names a
        location, without which Talos refuses the reset.
        `tal -n "$(ip_of <node>)" services` names the service that does
        not stay `Running` and `OK`, and its log,
        `tal -n "$(ip_of <node>)" logs etcd` for a member, puts the
        cause in what EPHEMERAL holds. A member that runs and has no
        leader is cut off and not at fault, which is §8.2's step 3. Where
        a `CORRUPT` alarm names `<node>`, the alarm is this reading, since
        the member can go on reading `Running` and `OK`.

        A log that ends in `found data inconsistency with peers` says that
        the data differs, and not whose is at fault. The lines ahead of it,
        `found different hash values from remote peer`, name each peer it
        differs from by its `remote-peer-endpoints`. Where no alarm names
        `<node>`, it is at fault only if they name both of the others.
        Where they name one, nothing is reset: the member starts by itself
        after the API server's next compaction, which comes every 5 minutes
        (cluster/nodes.md §1.2), and the alarm that the leader then raises
        names the member at fault.

        An EPHEMERAL that does not mount stops the boot ahead of these
        services: the stage stays `booting`, `services` lists neither
        `etcd` nor `cri`, and
        `tal -n "$(ip_of <node>)" logs controller-runtime` names the
        mount that fails.

        An EPHEMERAL that is full has a writer, which fills the new one
        too, so it is named and stopped before the reset.
        `tal -n "$(ip_of <node>)" usage -H -d 2 /var` prints the size of
        each directory: `/var/lib/kubelet` holds the pods' `emptyDir`s,
        which grow unbounded where the pod states no limit. A directory's
        size counts what is mounted under it from another disk or
        partition, which is not EPHEMERAL's.

        Reading 3 stands as it is.
    3.  *Which reset the node takes is read, before either is asked.*

            tal -n "$(ip_of <node>)" get etcdmembers

        is run twice, a minute apart, and an error is no reading.
        **Where both list `local`**, the node's own member is healthy,
        and the step-down and the graceful reset are the ones above.
        **Where either lists nothing**, it is not, and these take their
        place: the node is emptied by hand, and the reset is not
        graceful. An alarm that passed reading 1 has etcd refuse the
        cluster's writes, whichever member it names, so under one the
        `cordon` and the `drain` are refused and are left out.

            kub cordon <node>
            kub drain <node> --ignore-daemonsets --delete-emptydir-data --timeout=5m
            (umask 077; tal -n "$(ip_of <another node>)" etcd snapshot ~/.talos/kluster-etcd-before-<node>.snapshot)
            N=$(ip_of <node>); B=$(tal -n "$N" read /proc/sys/kernel/random/boot_id); echo "$B"
            [ -n "$B" ] && tal -n "$N" reset --graceful=false --reboot --system-labels-to-wipe EPHEMERAL --wait=false

        Talos lists `local` only while the node's etcd runs and answers
        a read that needs the quorum, and a graceful reset takes the
        member out of etcd by the ID held there. Where there is none, it
        waits three minutes for it, fails, and reboots the node with
        nothing wiped, or, where it finds etcd between two starts, goes
        on to the wipe with the member still listed (`MemberController`
        in `controllers/etcd/member.go`, `LeaveEtcd` in
        `v1alpha1_sequencer_tasks.go`, `GetLocalMemberID` in
        `internal/pkg/etcd/local.go`, Talos v1.13.9).

        A drain that runs out its five minutes is left as it is: what it
        did not move stops with the node. The reset that is not graceful
        takes no member out of etcd. The node's member stays listed and
        down, as a lost node's does, and the node's own join removes it
        ("Facts that shape both paths" above). So `etcd members` on the
        other two lists three members with two of them live until that
        join, or those two alone where the cluster had removed the third
        already, and two voters and a learner from the join until the
        promotion. Quorum is two throughout, as it has been since the
        member failed, and no second node is touched until closing
        reading 2 passes.
    4.  *The wait* is the one above. It asks the node's own etcd, which
        lists no members until its new one is promoted, so the member
        left behind is never counted. Talos lifts only a cordon of its
        own, and makes none on a node already cordoned. So after a
        cordon by hand the third reading stays at
        `Ready,SchedulingDisabled`: the wait is ended with Ctrl-C at the
        first pass that prints it beside a changed boot id and 3 voters,
        and `kub uncordon <node>` undoes the cordon. Left running, it
        ends on `not back within 30 minutes`, which is then no finding.
        A node that stays down is given up as above, and a member it
        left listed is removed by the new instance's join.
    5.  *An alarm that passed reading 1* outlives the member it names:
        `tal -n "$(ip_of <another node>)" etcd alarm disarm` lifts it
        once the wait prints a changed boot id and 3 voters, and not
        before.
    6.  *The closing readings* are the same, and two more. On a node
        whose EPHEMERAL was at its cap already, the first of them passes
        with nothing wiped, so the wipe is read off the member:
        `tal -n "$O" etcd members` lists `<node>` under an ID other than
        reading 1's. The same ID is a reset that wiped nothing, and says
        nothing of the fault. `tal -n "$N" services` shows the service
        that was at fault `Running` and `OK`. An EPHEMERAL that fills
        again has a writer, and no replacement cures that. Any other
        fault that is back after the sitting was not in EPHEMERAL, and
        the node is given up, by the deliberate replacement above.

    **Not established, and read by the first run that meets it:**

    -   a reset that is not graceful, on a control plane: the member it
        leaves listed removed by the node's own join, and the new one a
        learner and then promoted, with two members live throughout,
        which is the etcd half of the lost node's second item, read
        without a termination;
    -   `get etcdmembers` listing nothing for a member that is not
        healthy;
    -   a control plane whose EPHEMERAL does not mount reading as
        reading 2 says, answering the machine API and taking the reset;
    -   a graceful reset that fails where the node's member is not
        healthy, and the reboot Talos ends it with;
    -   an alarm that names the failed member disarmed after the join;
    -   the reboot of `<node>` beside a member that exited on its data,
        and Talos starting that one again while the etcd of `<node>` is
        down;
    -   the sitting with a `NOSPACE` alarm beside that one, which is back
        soon after the disarm and refuses the writes of the node's new
        kubelet, its certificate request among them, until §8.8 has run.

    Each sitting is recorded on its issue as a run, with the readings
    before and after.
-   **§3.2 Homelab worker VM.** Trigger: VM/disk loss or rebuild, or
    any other change that replaces the domain, such as a resize, which
    is made in the window below.
    Gist, for a loss or a rebuild: from the root of the checkout that
    holds `.credentials/`,
    `mise x uv -- uv run ci-stack physical state unprotect '<disk URN>'`,
    then `mise x uv -- uv run ci-stack physical up --replace '<image
    URN>' --replace '<disk URN>'`, the image being
    the worker's `FactoryImage`. `ci-stack physical stack --show-urns` lists
    the disk as `…:Volume::kluster-worker-disk` and the image as
    `…:FactoryImage::kluster-worker-nocloud`. The new disk is created
    from the Talos image cached on the machine running the apply
    (`components/talos/image.py`, `IMAGE_CACHE`), at the capacity
    `HOMELAB_DISK_GIB` declares rather than the size the old disk had,
    and boots with EPHEMERAL across it, no reboot needed; a disk grown
    on the host ahead of the constant comes back at the constant's size,
    which the run's warning names (physical/homelab-host.md §1). The libvirt
    provider first opens that file at the disk's create, after the
    delete-first replacement has removed the old disk. So a run that
    names the disk alone where the cache has lost the file, or never
    held it, is refused at that delete: the disk's `before_delete`
    hook (`components/homelab/rebuild.py`) finds no file at the path
    the run declares, and the run fails with `before hook
    "kluster-worker-disk-source" failed: no file is at <path>, …`,
    naming the two-flag command. The seed and the domain go ahead of
    the disk, so the worker is down by then and the disk is kept. An
    `up` with no `--replace` from there creates the two again on the
    kept disk and protects it again: its preview passes the health gate,
    the domain being still to be created (declarative/physical.md §2).
    The two-flag command rebuilds it: straight after the refusal the
    disk is still unprotected, and after an `up` with no `--replace` the
    unprotect comes first again. The hook guards a disk once an
    `up` has run with it, since a delete runs the hooks state
    recorded, and it covers a missing file only: a create that fails
    for another reason fails after the delete, the disk pending
    replacement. Named too, the
    image is replaced before the disk is
    touched: its create fetches the artifact where the file is missing
    and reuses the file where it is present, and a fetch that fails
    fails the run with the old disk in place. Its original, deleted
    last, leaves the file and warns that it is not the file it
    recorded. The run then
    replaces the disk, the domain and the seed, the seed from the
    current machine config, and keeps the pool disk, which the new
    domain attaches (declarative/physical.md §3) — the way to a
    fresh worker, where a STATE wipe on the kept disk boots the seed as
    it stood at the last rebuild; NAS claims re-point untouched; BGP
    session re-establishes from the static IP in the config.

    **A rebuild of the worker keeps its pool disk and its `Node`.** The
    pool disk is protected, and neither the disk's replacement nor the
    seed's replaces it. Talos finds the raw volume `local` on it by the
    partition label it wrote, and the node joins as `worker`, onto the
    `Node` it had, so every claim of `local` on the worker mounts where
    it was. Nothing here deletes that `Node`: the driver of `local`
    deletes the claims of a deleted node (cluster/storage.md §3.4). A
    deliberate rebuild runs in the window below, so every claim of
    `local` on the worker is unmounted when the domain goes. The worker's
    claims of `local` are lost only with the pool disk, and a rebuild of
    the system disk alone loses none of them, a database's instance claim
    among them.

    **Where the pool disk is lost, the `Node` goes too**, ahead of the
    rebuild's first `up`. Its claims are lost with the disk, and while the
    `Node` stands their objects do as well, each naming a volume that no
    longer exists. So the disk is read as gone first, on the host, with
    the worker down:

        virsh -r -c qemu:///system domstate kluster-worker
        virsh -r -c qemu:///system vol-info --pool kluster-fast kluster-worker-pool.raw

    The first does not answer `running`. The second finds no volume, or
    the pool `fast` it was on is itself lost (physical/homelab-host.md §1).
    Any other answer is a disk that may still be there, and the `Node`
    stays. Then:

        kub delete node worker

    The driver deletes the claims of `local` with it, which §3.1's reading
    of a lost node's claims shows for `worker`. Once the closing readings
    below have passed and the chain they let run has ended, `make-again`
    (§3.8) makes each that `apps` declares again, a backed claim from its
    newest copy and a database from its own archive. A metrics store's and
    the log store's come back without it, as after a lost node (§3.1).

    **A lost worker takes no window**, having nothing to hold, and its
    rebuild is run from the checkout, since the deploy chain names no
    `--replace`. Each run of the chain fails at `physical`'s health gate
    with nothing applied (§3.1), until the refresh below has dropped the
    domain or a rebuild has deleted it. From then until an `up` has made
    the domain again, a run plans its create or its replacement and
    waits at `up-physical`'s approval, which is not given while the
    rebuild is run from the checkout. The chain is dispatched once the
    closing readings below pass.

    **Ahead of a rebuild's first run, `virsh -r -c qemu:///system domstate
    kluster-worker`, on the host (§3's step 5), says which rebuild it
    is.** Where the host defines the domain, running or not, the rebuild
    is:

        mise x uv -- uv run ci-stack physical state unprotect '<disk URN>'
        mise x uv -- uv run ci-stack physical up --replace '<image URN>' --replace '<disk URN>'

    Where it answers that it has no such domain, the domain leaves the
    state first, its URN listed as `…:Domain::kluster-worker`:

        mise x uv -- uv run ci-stack physical refresh --run-program --target '<domain URN>'

    To delete a domain, the provider first looks it up, and errors where
    there is none, while its read drops one libvirt does not know
    (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_domain.go`). The rebuild's commands follow,
    and create the domain where they would have replaced it. Where only
    the domain is gone, a plain `ci-stack physical up` after that refresh defines
    it again on the kept disk. From the refresh until an `up` succeeds,
    the stack's `kubeconfig` output holds Pulumi's unknown sentinel
    (§3.1). A disk the pool has lost needs no step: the provider deletes
    a volume already gone without an error.

    **A rebuild that deleted the domain and stopped does not come back
    to that reading.** Its own `up` continues from there, a plain one
    once the new disk exists. The refresh would not drop the domain,
    which the state keeps as pending replacement, and would fail after
    the gate's ten minutes.

    **The new domain starts only with the A380 on `vfio-pci`**, and no
    run here reads that: it is read by hand, on the host, ahead of any run
    that makes the domain or replaces it (physical/homelab-host.md §3). A
    run that failed at the domain's start is the one whose own `up` does
    not continue: the definition it left on the host is removed first ("A
    run that deleted the old domain and left no worker", below).

    **These runs pass the gate before the worker exists.** The gate
    waits on the worker's domain, and its check is not made in a preview
    while the domain is still to be created or replaced, nor in a
    refresh that reads it as gone (declarative/physical.md §2). So the
    preview that opens the `up` plans the image, the disk, the seed and
    the domain, and beside them whatever merged while the chain was
    refused, and nothing is applied until that plan has been read. The
    `up` makes the check once the new domain is created, and waits the
    provider's ten minutes from there for the worker. One that fails
    there has made every step but one: the image's replacement creates
    the new image first, and deletes the old one only at the end of a
    run that succeeds. The closing readings below say whether the worker
    is back, and a plain `ci-stack physical up` after them reads the gate again
    and deletes the old image.

    Where the plan also updates the worker's `ConfigurationApply`, that
    apply does not wait for the domain. It retries for ten minutes of its
    own, and an `up` that fails there may have stopped before the seed
    and the domain were made. Where the run's output shows the new disk
    created, a plain `ci-stack physical up` makes them.

    **A worker on a new disk can be out of reach for up to half an
    hour**, unless the old one was reset first ("A window whose run
    replaces the system disk", below). It draws a new KubeSpan identity,
    and the discovery service keeps the old one until 30 minutes after the
    old worker last renewed it
    ([`discovery_service.go` L40](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/controllers/cluster/discovery_service.go#L40)).
    Until then, a control plane holds two peers with the worker's
    address, and sends what is addressed there to one of them alone
    ([`peer_spec.go` L139–165](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/controllers/kubespan/peer_spec.go#L139-L165)).
    Where that is the old one, the new worker's `apid` answers no call
    made through the balancer, since a control plane forwards each, and
    the `up` fails, its output showing the new domain created: at the
    worker's `ConfigurationApply` where the plan holds it, on
    `dial tcp 192.168.70.10:50000: i/o timeout`, and at the gate
    otherwise. `tal -n "$(ip_of cp1)" get kubespanpeerstatuses` then
    lists two peers labeled `worker`; where the failed `up` made the
    control planes too, `ip_of` is the one §3.7's setup reads off the
    state. Nothing is reset or rebuilt for it: another new disk would
    draw another identity, and the wait would start again. Once
    `tal -n "${WORKER:?}" version --short` answers, a plain `ci-stack
    physical up` goes on. One peer labeled `worker` and still no answer is another
    failure, which §3's steps 4 and 5 read.

    **Not established, and read by the first run that meets it:**

    -   whether a worker on a rebuilt disk, where its old peer does not
        hold its address, is `Ready` inside the gate's ten minutes,
        counted from its domain's start;
    -   whether the reset of the old worker takes its entry out of the
        discovery service before the new one boots;
    -   how long the home is without the worker where every image is
        pulled again;
    -   what the provider and the disk's hook do in an `up` that
        continues a rebuild stopped at the worker's `ConfigurationApply`
        before the new disk was created;
    -   the refresh of a domain the host no longer defines, which is
        read from the provider's source;
    -   a lost pool disk: its readings, how it leaves `physical`'s state to
        be made again, and the `Node` deleted for it.

    **The window that replaces the worker's domain.** **Rule: a run that
    replaces the domain on purpose is made with the worker held empty by
    a taint, running and not cordoned.** Today that is a deliberate
    rebuild, a resize (cluster/nodes.md §4.2), a move of the system disk
    to another storage pool, and a disk or a host device added to the
    domain or taken from it (declarative/physical.md §3). The window is the
    same whether the deploy chain makes the run or the checkout does: the
    run reads `physical`'s health gate once the
    new domain is created, and in the chain at the refresh ahead of the
    `up` as well, and the gate fails while any node is cordoned or down
    (§3.1).

    **The rebuild of the whole cluster takes no window** (§3.5): it
    destroys the etcd that would carry the taint, and has to replace the
    pool disk as well (cluster/storage.md §3.4).

    **What the home is without, from the taint until its pods are back**:
    every name that `lan-gw`, `media-gw` and `wan-gw` answer, the portal
    with every sign-in that goes through it, and each application whose
    claim is on the worker, from outside as well. Home Assistant's name,
    `haos`, is one of them, its relay being a pod on the worker. No alert
    is delivered either, since alertmanager is on the worker, and once its
    fifteen minutes are out Home Assistant pushes `no check-in from the
    cluster` (§4). What goes on is all that is not on the worker: Home
    Assistant itself, its automations and its own address at home, the
    home's DNS, which is the gateway's, the NAS's shares, and what serves
    from the cloud nodes. A window that replaced the domain alone took
    twelve minutes on 2026-12-25, from the taint to the last pod ready. One
    that replaces the system disk adds the image's upload, a first boot,
    and every image pulled again, one at a time.

    **The setup**, from the root of the checkout that holds
    `.credentials/`, is `kub` §3.1's, `tal`, `ip_of` and `WORKER` of
    physical/gateway-cutover.md §8.1, and one function more, which lists
    each pod that is not ready, finished ones aside, after its owner:

        unready() { pods=$(kub get pods -A -o json) && mise x -- jq -r '[.items[] | select(.status.phase != "Succeeded" and .status.phase != "Failed") | select(any(.status.conditions[]?; .type == "Ready" and .status == "True") | not)] | (.[] | "\(.metadata.namespace) \(.metadata.ownerReferences[0].kind)/\(.metadata.ownerReferences[0].name) \(.metadata.name)"), "\(length) pods not ready"' <<<"$pods"; }

    **The window starts** with `deploy.yml` idle, read by §3.1's `gh run
    list`, and every node `Ready` and none `SchedulingDisabled` in
    `kub get nodes`. No other change merges until it closes. The gate
    passes on a worker held this way, so a chain that another merge
    started would run, and its `Up apps` would wait on pods the taint
    keeps pending. Where the chain makes the window's own run, its
    `Up apps` meets the same pods, so the closing readings are taken as
    soon as `up-physical` ends.

    **Where the chain makes the run, the worker is emptied once
    `plan-physical`'s plan is read, and `up-physical` is approved once
    the worker is held.** The merge comes first, since its checks and its
    plan need no empty worker, and nothing of a plan that replaces the
    domain is applied before that approval (framework/ci.md §3). A plan
    that shows more than the window's own change is not approved: the run
    is cancelled by the command framework/ci.md §3.3 gives for a run that
    applies nothing, and the change is reverted before anything else
    merges, since every later run of the chain would plan it again.

    **The worker is emptied**, after two readings:

        unready
        kub get nodes

    `unready` is kept, as the baseline the window closes against. It
    passes as a reading only where its last line is the count. The nodes
    read as they did at the start. Where one does not, no taint goes on,
    and the way back below is taken: no preview refuses the run for such
    a node (declarative/physical.md §2).

        kub taint node worker kluster.ucw.phd/window:NoSchedule
        kub drain worker --ignore-daemonsets --delete-emptydir-data
        kub uncordon worker

    The taint goes on first, so lifting the cordon lets no claim's pod
    back: every toleration the program writes names a
    `node.kubernetes.io/` taint. The cordon is lifted for the gate, which
    reads a node's cordon and never its taints. The drain returns once
    every evicted pod is gone, and the kubelet deletes a pod only after
    its volumes are unmounted, so by then the claims of `local` those
    pods mounted have clean logs, and the thin pool's metadata is
    committed.

    **The drain cancels each CI job that runs on the worker**, a job of the
    neighboring project (declarative/workloads.md §4), and waits for none.
    What runs is read ahead of it, and a person runs it again after the
    window:

        kub -n runners get ephemeralrunners

    It lists each runner with its job and the run that is of, or prints `No
    resources found`. A job that waits keeps its place in GitHub's queue, for
    a day at the most, and most likely gets a runner once the taint is off.
    GitHub does not promise it where the runners' listener was drained too:
    only GitHub can hand the new listener a job that was queued before it
    ran, and no alert says that it did not. So a job that has no runner some
    minutes after the listener runs again is cancelled and run again, with
    `--force`, since a plain cancel can hang on a job that no runner had:

        mise x -- gh run cancel <run> --force --repo <the project's repository>

    A drain that goes on printing `Cannot evict pod as it would violate
    the pod's disruption budget` is held by that budget. It is
    interrupted, and the way back below is taken.

    A DaemonSet's pod, or a chart's that tolerates every taint, can still
    be on the worker, so what it holds is read. This lists each pod on it
    that mounts a claim:

        pods=$(kub get pods -A --field-selector spec.nodeName=worker -o json) && mise x -- jq -r '[.items[] | select(any(.spec.volumes[]?; .persistentVolumeClaim or .ephemeral))] | (.[] | "\(.metadata.namespace)/\(.metadata.name)"), "\(length) pods mount a claim"' <<<"$pods"

    It passes on `0 pods mount a claim` with nothing above it, and a read
    that ends on no count is no reading. A pod it lists is a DaemonSet's,
    which the drain leaves, or one that tolerates the taint, and waiting
    removes neither. The run does not start: the way back is taken, and
    the window is made again once that pod's workload is stopped for it.

    **Until the `up` starts, the way back** is, in this order:

    1.  Where the chain makes the run, that run is cancelled by the
        command framework/ci.md §3.3 gives for a run that applies
        nothing. It goes first, since its approval would still
        power the worker off once the pods are back.
    2.  The taint comes off, where it is on:
        `kub taint node worker kluster.ucw.phd/window:NoSchedule-`.
    3.  `kub uncordon worker`, where the drain stopped half-way.
    4.  Where the chain made the run, the change is reverted before
        anything else merges, as for a plan that is not approved.

    **The run starts once no pod on the worker mounts a claim**, with the
    host's card on `vfio-pci` (physical/homelab-host.md §3) and with the
    peak recorder going (below): `up-physical` is approved, or the
    checkout's command is run. It replaces the domain under the running
    worker, which the provider powers off, and a drained pool loses
    nothing to that (declarative/physical.md §3). The taint is on the
    `Node`, which the run keeps, so the new domain's worker joins held.

    **A window whose run replaces the system disk**, a deliberate rebuild
    or a change of what replaces the disk, such as its storage pool, is
    the window above with these steps in it. Such a run is the checkout's:
    the disk is protected, so `plan-physical` refuses the change with
    `unable to replace resource …`, nothing applied, from its merge until
    the checkout's run has ended. **From the `unprotect` below until then,
    no run of the chain is approved.** Its runner may hold no file of the
    Talos image, and the disk's hook would then stop it with the domain
    deleted.

    It is typed on the homelab host: the image is uploaded from the machine
    that runs the `up`, whole, and the reset needs a route to the cluster
    VLAN. The setup has one function more, which takes a URN from the state
    by the resource's whole name, and is entered for the two that the run
    replaces:

        urn() { mise x uv -- uv run ci-stack physical stack export | mise x -- jq -er --arg n "$1" '[.deployment.resources[].urn | select(endswith("::" + $n))] | unique | if length == 1 then .[0] else error("\(length) resources of that name") end'; }
        IMAGE=$(urn kluster-worker-nocloud); DISK=$(urn kluster-worker-disk); echo "$IMAGE"; echo "$DISK"

    The two lines printed end in those names. The claims' disk is
    `kluster-worker-pool-disk`, and no command here names it.

    **Every line of the window that acts on what a variable names is
    written `${…:?}`**, which the shell refuses while the variable is unset
    or empty, naming it. `talosctl` takes an empty node as none given, and
    refuses the command where its configuration lists no node, as the one
    that `physical` exports lists none (declarative/physical.md §2). A copy
    written from an earlier state can still carry a list, and the command
    then goes to every node on it, the control planes among them.

    1.  **The control planes run the release the new disk boots**, or the
        window does not start. That release is the pin, `versions:talos`
        in `versions/physical.yaml`, and the worker is the last node to
        take one (§2.1). Each of the three prints the pin as its `Tag`
        under `Server`:

            for n in cp1 cp2 cp3; do ip=$(ip_of $n); echo "$n"; tal -n "${ip:?}" version --short; done
    2.  **The copies are fresh**, ahead of the taint: the last run of each
        claim's backup, and the last base backup of each database:

            kub get replicationsource -A -o custom-columns='NS:.metadata.namespace,CLAIM:.metadata.name,LAST:.status.lastSyncTime,RESULT:.status.latestMoverStatus.result'
            kub get objectstore -A -o json | mise x -- jq -r '.items[] | "\(.metadata.namespace)/\(.metadata.name)" as $o | (.status.serverRecoveryWindow // {"no archive": {}}) | to_entries[] | "\($o) \(.key) \(.value.lastSuccessfulBackupTime // "never")"'

        A copy older than its class's period (cluster/storage.md §5), a
        result other than `Successful`, or a database at `never` is put
        right before the window starts. Of a store with several names, the
        newest time counts. On the host, `zpool status fast`
        reads `ONLINE` with no error, since the run puts the system disk
        beside everything else on that one device.
    3.  **The image is on this machine**, ahead of the taint. This run
        replaces the image, which is all that its plan holds, and says
        whether it fetched the file or found it there:

            mise x uv -- uv run ci-stack physical up --target-replace "${IMAGE:?}"
    4.  **The plan, ahead of the taint**, read without writing the state:

            mise x uv -- uv run ci-stack physical preview --ignore-protect --replace "${IMAGE:?}" --replace "${DISK:?}"

        It replaces the image, the disk, the seed and the domain, updates
        the worker's `ConfigurationApply` where its rendering has moved,
        and holds nothing beyond that but the window's own change. **A
        plan with a step for the pool disk,
        `…:Volume::kluster-worker-pool-disk`, is not run**: every field of
        a libvirt volume replaces it, and a replacement is an empty disk.
        Where the window grows that disk, each plan and `up` of it warns
        that the pool disk reads back its old length. That is expected
        until the next refresh, after the file has grown too, and is no
        step. `--ignore-protect` is the preview's alone. An `up` takes the
        protection off the one disk instead (step 6).
    5.  **The host's part**, once no pod on the worker mounts a claim, so
        that a snapshot holds the claims at rest. The snapshot is the
        window's copy of the pool disk, and where the window grows that
        disk the reservation and the file go with it
        (physical/homelab-host.md §1); without a growth, the third line is
        left out. The block can be entered again as a whole:

            F=/var/lib/libvirt/kluster-fast/volumes/kluster-worker-pool.raw
            zfs list -H -t snapshot -o name fast/kluster@window 2>/dev/null || sudo zfs snapshot fast/kluster@window
            sudo zfs set refreservation=<both>G fast/kluster && sudo truncate -c -s '><length>G' "${F:?}"
            zfs list -H -t snapshot -o name,creation fast/kluster@window; zfs get -H -o property,value refreservation fast/kluster; stat -c %s "${F:?}"

        The last line prints the snapshot with the time it was made, which
        is this window's, the reservation, and the file's length in bytes.
        **Where one of the three is missing or another, the window stops
        there**: a snapshot that ZFS refused does not keep the third line
        from running.
        One made by an earlier window is destroyed first, as in step 9, and
        the block entered again. The pool disk as it stood is then
        `/var/lib/libvirt/kluster-fast/.zfs/snapshot/window/volumes/kluster-worker-pool.raw`.
        It is put back only for a disk that was lost, with the domain down,
        by `sudo cp --preserve=mode,ownership` onto `"${F:?}"`, and the third line
        is then entered again.
    6.  **The run, up to its prompt**, in one terminal. Its preview is read
        once more, by step 4's rule, and the prompt is left open:

            mise x uv -- uv run ci-stack physical state unprotect "${DISK:?}"
            mise x uv -- uv run ci-stack physical up --replace "${IMAGE:?}" --replace "${DISK:?}"

        **Until here the window can be called off**: the prompt is
        answered `no`, and the disk is protected again,

            mise x uv -- uv run ci-stack physical state protect "${DISK:?}"

        so that a run of the chain is refused as before. Then the way back
        above is taken, and the change is reverted, since every run fails
        until it is. The reservation and the file's length may stay, and
        the snapshot is destroyed as in step 9.
    7.  **The old worker is reset**, in a second terminal, with the setup
        of `tal` and `WORKER` entered in it before step 6, the `TC` that
        `tal` reads among it. The first line has to print one `NODE`, the
        worker's address, or the second is not entered:

            tal -e "${WORKER:?}" -n "${WORKER:?}" version --short
            tal -e "${WORKER:?}" -n "${WORKER:?}" reset --graceful=false --wipe-mode system-disk --timeout 10m

        It asks the node to delete its entry in the discovery service,
        which would otherwise hold the worker's address against the new one
        ("A worker on a new disk", above), wipes the disk that the run
        replaces, and shuts the machine down. That mode takes the disk that
        carries STATE and EPHEMERAL alone
        ([`GetSystemDiskPaths`, v1.13.14](https://github.com/siderolabs/talos/blob/v1.13.14/pkg/machinery/resources/block/block.go#L93)),
        so the pool disk keeps its volumes. **From here the worker comes
        back by the run alone.** The command ends within a minute with
        `events check condition met`. Where it goes on printing
        `unavailable, retrying...`, or fails, the host decides:

            virsh -r -c qemu:///system domstate kluster-worker

        `shut off` is a reset that ended. `running` after ten minutes is
        one that did not, and it is not asked again: the run powers the
        machine off, and what is lost is the wait that the reset spares.
    8.  **The prompt is answered `yes`**, once `grep MemAvailable
        /proc/meminfo` on the host shows the new domain's memory with 8 GiB
        over it: 72 GiB for a worker of 64, which it prints as
        `75497472 kB`. The domain locks all of it as it starts, and one that
        finds less leaves the home with no worker. A build that holds it is
        stopped first. Where the reset left the old worker running, its
        memory is added to the reading.
    9.  **After the taint is off**, where the pool disk has grown, the pool
        on it grows: §12.3, "The pool on a grown disk", once §3.1's closing
        reading 4 reads `built` for the worker. **Once the window has
        closed**, the snapshot goes, which can be entered again too, and
        prints nothing where none is left:

            zfs list -H -t snapshot -o name fast/kluster@window 2>/dev/null && sudo zfs destroy fast/kluster@window; zfs list -H -t snapshot -o name -r fast/kluster

        The `up` has also written the talosconfig that the program exports
        into the state, so the workstation's copy is written from it again.
        The second line prints `Nodes: not defined`. Anything else there is
        a copy that still lists nodes:

            mise x uv -- uv run credentials derived sync --only talos
            tal config info

    What EPHEMERAL held is gone with the old disk: the images, which are
    pulled again, what the agents held in their buffers and had not sent,
    the containers' logs, every `emptyDir`, and the identities the node
    draws for itself, KubeSpan's and its certificates'. The `Node`, the
    taint on it, the claims and their volumes stay.

    **Where such a run stops**, its output names the step, and the state
    holds what it had deleted as pending replacement, so the way on is a
    run again. The pool disk and the `Node` are as they were in each case:

    | It stopped | What is there | The way on |
    | --- | --- | --- |
    | at the image's fetch | everything; the old disk is wiped and the worker down where it was reset | the fetch mended, the two-flag `up` again |
    | at the disk's delete, `before hook … failed: no file is at …` | the old disk, wiped where the worker was reset; no seed and no domain | the two-flag `up` again |
    | at the new disk or the seed | neither the old disk nor a domain | the cause mended, a plain `ci-stack physical up` |
    | nowhere: it stays at `kluster-worker-disk creating replacement` for longer than the upload can take, minutes on the homelab host, since the session with libvirt was lost | a system disk written in part, and no domain | `^C` twice, then a plain `ci-stack physical up`, which writes the disk again. It warns of one pending operation, and the `refresh` that it offers is not run |
    | at a `ConfigurationApply`, with no new domain in the output | the new disk, and perhaps the seed | a plain `ci-stack physical up` |
    | at the domain's start, `error creating libvirt domain: …` | both disks and the seed, and a domain that is defined on the host and in no state | "A run that deleted the old domain and left no worker", below |
    | at a `ConfigurationApply` after the domain, or at the gate | the new worker, not yet reached | the closing readings, then a plain `ci-stack physical up` |

    **Until the run ends well, the program before the change is a way back
    too**, from a checkout that holds the revert, on an empty system disk.
    Once the run's output shows the new disk created, that disk is
    protected, and a domain whose start failed is still defined on the
    host. So that definition is removed, as below, and the disk is
    unprotected, ahead of the `up`:

        mise x uv -- uv run ci-stack physical state unprotect "${DISK:?}"
        mise x uv -- uv run ci-stack physical up

    **Closing readings**, which the taint's removal waits for, taken in
    this order once the run has ended:

    1.  `tal -n "${WORKER:?}" get volumestatus r-local` reads `ready`: the
        new machine answers, and has found its pool.
    2.  §3.1's closing reading 3, with `<node>` `worker`, passes. It
        comes second because the `Node` can still read `Ready` from the
        old domain for a short while after the delete.

    A worker that does not answer after a rebuild may be waiting on its
    old peer ("A worker on a new disk", above), which is read first. Any
    other is read by §3's steps 2 to 5, and an `r-local` that is not
    `ready` with `-o yaml`, recorded on the issue before anything else.
    The taint stays on meanwhile.

    The run's exit is not one of them: the `up` reads the gate once the
    new domain is created, and where the worker is not `Ready` inside
    its ten minutes the `up` fails with every step made, a rebuild's
    deletion of the old image aside. Once the worker is back, a plain
    `ci-stack physical up`, or the chain dispatched again (§3.1), reads the gate
    again, and after a rebuild deletes the old image. A rebuild's
    two-flag command is not run again for it: the new disk is protected
    already, and nothing is left to rebuild.

    **A run that deleted the old domain and left no worker is continued
    from the checkout**, once what stopped it is put right. Where it
    failed at the new domain's start, `error creating libvirt domain: …`,
    it has left that domain defined on the host and out of `physical`'s
    state, since the provider records a domain only once it has started
    (`terraform-provider-libvirt` v0.8.1,
    `libvirt/resource_libvirt_domain.go`). Every later `up`, a revert's
    among them, then fails with `error defining libvirt domain: …`, the
    name being taken. So the definition is removed first, which takes
    none of the volumes, on the host, with `sudo` or as a member of the
    `libvirt` group:

        virsh -c qemu:///system undefine kluster-worker

    Where a restart of the host has started that domain since, `virsh -c
    qemu:///system destroy kluster-worker` goes ahead of it. Without
    either error nothing is undefined: a new domain that started is in
    the state, whether its worker came up or not.

    Then a plain `ci-stack physical up` makes the domain, and the closing
    readings are taken. A revert of the change is applied the same way,
    from a checkout that holds it, the system disk unprotected first where
    the change had replaced it, and replaces a new domain that is in the
    state. The deploy chain applies neither: the refresh ahead of its
    `up` reads the gate while the worker is down, and fails
    (declarative/physical.md §2). A run of it that waits at
    `up-physical`'s approval is cancelled by the command framework/ci.md
    §3.3 gives for a run that applies nothing.

    **The taint comes off**, and the pods that waited on it return, each
    claim of `local` mounted where it was:

        kub taint node worker kluster.ucw.phd/window:NoSchedule-
        unready

    Where the chain's run failed and the checkout's `up` finished it, the
    chain is dispatched now (§3.1), for the stacks after `physical`.

    The window closes when `unready`, taken again until it does, names no
    owner the baseline did not. The comparison is by owner, since a pod
    the drain evicted comes back under another name. A pod of `runners` is
    left out of it: each job has an owner of its own, and its pod starts
    whenever the job does. After a rebuild that lost the pool disk, it
    closes with the pods of the worker's claims of `local`, its databases
    and their applications still listed: those wait on `make-again` and not
    on the taint.

    **The peak recorder runs around the `up`** (§8.5): `mise x uv -- uv
    run perf record .claude/peaks`, from the root of the checkout in a
    terminal of its own, from before the `up` until both metrics
    stores have restored themselves and run.
    The control planes keep their addresses, so it runs once. It is then
    stopped, `mise x uv -- uv run perf import .claude/peaks` writes the
    file into the history store once vmagent's queue has drained, and
    the file is deleted. The cluster's own scrape of the control planes
    resumes under the labels it had, which is the case of §8.5 where a
    count read across the gap reads its events twice.
-   **§3.3 Total-cloud-loss / total-home-loss** — owned by nodes.md
    §5 (cold-standby drill, both directions). The loss of every cloud
    node with the account intact is §3.5.
-   **§3.4 Cloud CP node resize.** Trigger: a merged change to
    `conventions.NODE_OCPUS` or `NODE_MEMORY_GB`. Gist: the merge's own
    `up-physical` is rejected at its approval; then the guardrails, then
    one control plane at a time, each resized in the console and taken
    into the state by a targeted refresh, with etcd healthy again before
    the next; then a deploy that finds nothing to do. Facts that shape
    it:

    -   **A resize reboots the node, and is made outside the program.** A
        running instance "is rebooted as part of the change shape
        operation"
        ([Changing the Shape of an Instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/resizinginstances.htm)).
        The pinned OCI provider plans a new `shapeConfig` as an update in
        place, and the program declares every instance at
        `AVOID_DOWNTIME`, under which OCI answers that update with an
        error and changes nothing (declarative/physical.md §1).
        The instance keeps its addresses, its network interfaces and its
        volume attachment. Talos boots again from STATE, and the machine
        configuration selects its link by `physical: true` rather than
        by name, so an interface the new shape renames changes nothing.
    -   **Every control plane is an etcd member**, so one apply that
        resized all three would reboot them together and lose quorum.
        The merge's `up-physical` plans exactly that, and OCI would
        refuse each of the three and fail the run, so it is rejected
        rather than approved (framework/ci.md §3). The rejection stops that run's chain and sends its failure notice,
        and it frees the `deploy` concurrency group, which holds a later
        run queued behind a pending one.
    -   **The quotas go first.** A resize grows the counts the
        compartment quotas bound, and a bound written for the old size
        can admit the first node at its new size and refuse the next.
        Oracle documents that a shape change needs service limits for
        the new shape and that the instance otherwise keeps its original
        one; the tenancy's A1 core and memory limits, per AD and
        regional, on the console's *Limits, Quotas and Usage* page, are
        read against the new quotas before anything is applied. The
        quota and the budget update in place.
    -   **A1 capacity is what a reboot risks.** A running instance holds
        its capacity; the resize asks its availability domain for the
        larger shape and reboots, and Oracle documents no outcome for a
        shape change that meets an AD with no A1 capacity. Its documented
        check beforehand is a compute capacity report
        (`CreateComputeCapacityReport`) for the shape in the node's AD, a
        reading at one moment rather than a reservation, taken by the
        capacity reading below. The standing quorum is the hold: one
        member down leaves two, and no second node is touched until the
        first is back.
    -   **hath goes down with its node.** It has one instance, on the
        node holding the dedicated VIP, and that node's reboot takes it
        offline until the node is back.

    **The capacity reading** comes first, and §3.5 takes it too. `mise x
    -- uv run credentials derived oci-physical capacity`, from the root
    of the checkout that holds `.credentials/`, makes a compute capacity
    report for every availability domain of the region, at the shape and
    the size `conventions` declares (`NODE_OCPUS`, `NODE_MEMORY_GB`), so
    a resize runs it on the checkout that declares the new size. It
    signs with the key of `physical`, which holds the report in the
    tenancy, since a report's compartment is always the tenancy's root.

    OCI refuses the report, with a 404, until the live policy of that
    key holds the statement. `mise x -- uv run credentials derived
    oci-physical policy` sets the live policy to the checkout's
    statements, with the kit, and leaves the key as it is
    (credentials.md §3).

    **Where the report is refused, the operator takes the reading** in
    the OCI console's Cloud Shell, with the console set to the cluster's
    region: Cloud Shell runs Oracle's `oci` CLI under the operator's own
    identity. The form is the CLI's documented one, [`oci compute
    compute-capacity-report
    create`](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/compute/compute-capacity-report/create.html),
    with `--shape-availabilities` given inline as JSON, whose keys are
    those of the API's `CreateCapacityReportShapeAvailabilityDetails`.
    With `<tenancy OCID>` from the console's *Tenancy details* page, and
    `<ocpus>` and `<GB>` the size the instances are to have, the reading
    of every availability domain of the region is one loop:

        T='<tenancy OCID>'
        for AD in $(oci iam availability-domain list --compartment-id "$T" --query "join(' ', data[].name)" --raw-output); do
          echo "$AD $(oci compute compute-capacity-report create --compartment-id "$T" --availability-domain "$AD" \
            --shape-availabilities '[{"instanceShape":"VM.Standard.A1.Flex","instanceShapeConfig":{"ocpus":<ocpus>,"memoryInGBs":<GB>}}]' \
            --query 'data."shape-availabilities"[0].join(`" "`, ["availability-status", to_string("available-count")])' --raw-output)"
        done

    Either prints a line per AD: its name, the `availability-status` of
    the report's one entry under `shape-availabilities`, which is
    `AVAILABLE`, `OUT_OF_HOST_CAPACITY` or `HARDWARE_NOT_SUPPORTED`, and
    its `available-count`, the number of instances of that configuration
    the AD can create
    ([`CapacityReportShapeAvailability`](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/core/models/oci.core.models.CapacityReportShapeAvailability.html)).
    For `VM.Standard.A1.Flex` the count comes back `null` beside
    `AVAILABLE`. **An AD passes at `AVAILABLE`, with a count of at least
    1 where a count is given.** A resize reads each node's AD before
    that node is resized, and a node whose AD does not pass waits.

    From the root of the checkout that holds `.credentials/`, with
    `urns` and `ask` the helpers of §3.1, and `tal` and `CPS` the setup
    of physical/gateway-cutover.md §8.1 (`tal -n "$CPS"` asks every
    control plane):

        Q=($(urns '\$oci:(Limits/quota:Quota::kluster-quota|Budget/budget:Budget::kluster-budget)$')); printf '%s\n' "${Q[@]}"
        [ ${#Q[@]} -eq 2 ] && mise x uv -- uv run ci-stack physical preview --diff "${Q[@]/#/--target=}"    # two updates: the quota's statements, the budget's amount
        mise x uv -- uv run ci-stack physical up "${Q[@]/#/--target=}"

    Then, for each node in turn, with `<node>` its name (`cp1`), never
    two at once. The control plane that leads etcd, the row of
    `tal -n "$CPS" etcd status` whose `MEMBER` and `LEADER` match, goes
    last, once `tal -n "$(ip_of <node>)" etcd forfeit-leadership` has
    moved the leadership off it and `etcd status` names another leader
    on every row (§2.7 step 3 says why); the status read before each
    node is what names the leader at that moment. **§2.7 step 1 passes
    before each node is resized, the first one included**, with a member
    list from every control plane. Then *Edit shape* on `kluster-<node>`
    in the console sets the size that `conventions` declares, which OCI
    reboots the instance for once it is confirmed. Once the instance
    reads `RUNNING` at it:

        U=($(urns '\$oci:Core/instance:Instance::kluster-<node>$')); printf '%s\n' "${U[@]}"
        [ ${#U[@]} -eq 1 ] && mise x uv -- uv run ci-stack physical refresh --run-program "${U[@]/#/--target=}"    # one update: shapeConfig
        mise x uv -- uv run ci-stack physical preview --diff "${U[@]/#/--target=}"    # no change: the node has the declared size
        ask -n "$CPS" etcd status                # every member listed, none a learner, none reporting an error

    Each list is printed, and its first command runs only at the count
    the step knows, as in §3.1. Any plan
    other than the one in the comment is a diff nobody expected, and
    nothing is applied until it has been read. The next node waits
    until §2.7 step 1 passes again: `etcd status` lists every member with
    `false` under `LEARNER` and reports no error, and every control plane
    prints its member list. Until then a member still joining shows as
    `true` there, as an error or as no row from any of them, and both are
    read again.

    **A node that does not come back** — the edit fails, the instance
    is not `RUNNING`, or §2.7 step 1 keeps failing for its member — stops
    the rollout where it is, with no other node touched, since quorum
    holds at two. The instance's state and shape, which
    `credentials derived oci-physical read "$(ocid oci:Core/instance:Instance kluster-<node>)"`
    prints, with `ocid` the helper of §3.1, say which case it is.
    `RUNNING` at its old shape is a failed edit: nothing changed, in the
    state either, and the node is retried later.
    Stopped, it is started from the console. One that does not boot at
    its new shape goes back to its original one, Oracle's instruction
    for that case, through the console's *Edit shape*, followed by the
    refresh above, and the resize waits for capacity. One that cannot be
    started at all is replaced by §3.1, which creates the replacement
    at the declared size.

    Once all three are done, the deploy chain is dispatched
    (`deploy.yml` takes `workflow_dispatch`): `plan-physical` finds no
    diff, `up-physical` is skipped, and the chain runs on to the
    layers the rejected run never reached.

-   **§3.5 The whole cluster, the account intact.** Trigger: the loss of
    every cloud control plane while the tenancy, the region and the
    balancer survive; and a deliberate run, which `drill rebuild` takes.
    Gist: the three instances are gone, by the loss or by a termination
    outside the program; a targeted refresh records that in `physical`'s
    state; one `ci-stack physical up` creates the fleet, the worker and the day-1
    chain again; then the cluster is given its escrowed sealing key, the
    states of `k8s-base` and `apps` are refreshed, and the deploy chain
    applies both stacks from empty. The steps below are written for the
    deliberate run. After an actual loss the run is `drill rebuild
    --loss`, which takes the same steps and reads the loss in place of
    making it ("After an actual loss", below). §3.7 comes first there,
    wherever a snapshot in the backup bucket restores, since it keeps
    the objects this procedure loses; this procedure is the recovery
    where none does.

    **What is kept.** The balancer with its listeners and backend sets;
    the network, from the VCN to the subnet; the reserved public IPs,
    the dedicated VIP's and the balancer's; the Talos secrets; the node volume; the cloud
    image with its archive and bucket; the guardrails; and the libvirt
    pool. Outside the cluster, the gateway, the overlay, the `dns`
    zones, the backup buckets and the state backend take no write.

    So every identity that a consumer outside the cluster holds
    survives:

    -   the reserved VIP, which
        the H@H network holds for hath's client while it is online, read
        from the client's own calls;
    -   the balancer's two addresses, which the records of
        `kluster.front` name, and the IPv4 among them the cluster
        endpoint: the certificate SANs of every control plane and every
        machine configuration, and the server of the kubeconfig;
    -   the worker's IPv4, a convention, which the gateway's BGP
        neighbor names; its MAC and the link-local derived from it, the
        gateway's IPv6 next hop; and its GUA, which the gateway's
        pinhole names, read off the delegated /64 and the MAC;
    -   the Talos PKI, so the operator's talosconfig and the kubeconfig
        copies in `Pulumi.k8s-base.yaml` and `Pulumi.apps.yaml` keep
        opening the cluster.

    **Under new roots this procedure cannot be carried out today**, for
    the reasons in credentials.md §5.5, and every step here is written
    for the kept ones.

    **What is lost, and created again.** The three instances with their
    boot volumes and their primary private IPs, whose addresses OCI
    picks again, so the `node_private_ips` output moves and `k8s-base`
    reads the new one at its first `up`; the balancer's backends; the
    volume's attachment; the worker's image, system disk, seed and
    domain, by §3.2's form, and its pool disk, whose volumes no object
    of the new cluster names (cluster/storage.md §3.4); and the day-1
    chain, one `ConfigurationApply` per node,
    the `Bootstrap` and the `Kubeconfig`, so that a fresh etcd is
    bootstrapped under the kept PKI. With etcd go every object of
    `k8s-base` and `apps`, the KubeSpan keys and node identities, which
    nothing outside the cluster names but the discovery service, for as
    long as an entry lives (step 5), and the sealing keys in the cluster,
    which step 8 writes again from the escrow.

    **Nothing is sealed again.** Every ciphertext in the stack files that
    `credentials` sealed is sealed to a generation of the escrowed
    sealing key (credentials.md §2.2). Step 8 writes those generations
    into the rebuilt cluster before the chain installs the controller,
    and a controller reads its keys at its start, so the first one opens
    every such value. Both metrics stores then restore themselves from
    the backup bucket before they start (storage.md §5), under the
    monitoring namespace's writer key, and the readings below hold the
    history to its baseline and both stores to their last backups. A
    ciphertext ported from the legacy cluster is the exception until the
    decommission seals it again: it opens under a legacy key alone,
    which step 8 carries only where the run names that cluster.

    **A rebuild assumes no other cluster.** Steps 0 to 3 read the
    running cluster, because the drill makes the loss itself. Steps 4 to
    9, and what a run gone on from later does ahead of its first part,
    read nothing the loss took, and nor do the pass readings: the
    stacks' states, `main`, the escrow and the kit, the cloud, the
    forge, the hosts and this workstation's own files outlive it, and
    the cluster they read is the rebuilt one. What steps 0 to 3 read of
    the old cluster they take from the record. After an actual loss,
    steps 0 to 3 read nothing of the cluster either. The legacy cluster
    is read only where `--legacy-context` names it.

    **Every backed claim and every database starts from its own copy.**
    Step 8's chain makes each of them again. A backed claim of `local`
    restores itself from its repository as it is made
    (cluster/storage.md §3.1), and a database whose declared origin is
    its own archive recovers from it as its `Cluster` is made
    (cluster/storage.md §5), up to the last segment that reached the
    archive before the loss.

    **A deliberate run takes that copy itself**, in step 3, right ahead
    of the termination, with every application that writes a claim or a
    database stopped. So it loses nothing they wrote, and step 9 holds
    each store to the copy the record names. Of the metrics it loses
    what was collected between the last backup and the loss. After an
    actual loss there is no such copy: each store starts from the newest
    one its schedule took. `make-again` reads how far each database came,
    and holds each claim that came back empty to the bucket.

    **A bootstrap has every certificate issued anew**, since etcd takes
    the Secrets that hold them: one order in production for each
    `Certificate` of the `letsencrypt` issuer, the pair of each served
    zone and one for each raw port that serves its own TLS
    (declarative/dns.md §4). Let's Encrypt issues at most five for the
    same exact set of names, whoever asks, and one more every 34 hours
    ([New Certificates per Exact Set of Identifiers](https://letsencrypt.org/docs/rate-limits/)),
    and the edge asks for the same pairs (declarative/dns.md §1.1). What
    a run costs each set:

    -   **One for each bootstrap.** A run that goes through costs one,
        and one more where the rebuilt cluster loses its etcd again and
        is bootstrapped anew.
    -   **None for a step run again, or a chain dispatched again.** The
        `Certificate` and its Secret stand in the cluster, and an apply
        over them orders nothing.

    None of them is exempt. The exemption from every limit is for an
    order that names the certificate it replaces (ARI, on the same
    page). cert-manager names none, since its support for that is a
    feature gate, `ACMEUseARI`, that is
    [off by default](https://github.com/cert-manager/cert-manager/blob/v1.21.1/internal/controller/feature/features.go);
    with it on, it would read the certificate out of the Secret the loss
    took. An order for a set that was issued before counts as a renewal
    without it, which spares it the limit of 50 certificates a week for
    each registered domain and not this one. So this is the one limit a
    rebuild meets, and a drill of the rebuild is not to be run often.

    **A deliberate run goes only where each set has room for two**, its
    own and that of one more bootstrap. Step 0 reads it, below. The
    reading is not taken again: an edge renewal between it and step 8
    leaves the run its own.

    **After an actual loss no such reading is taken, and the limit
    itself can still hold up the rebuild**, as it can a third bootstrap
    of a deliberate run within the week. A set with nothing left has no
    certificate until Let's Encrypt issues the next one. Where that is
    the primary zone's pair or a raw port's, `Up apps` does not converge
    before then: Matrix waits for the portal's discovery document over
    TLS, and a raw port's pod mounts the Secret its certificate goes
    into. Step 9 then stops at the chain and asks for `again`, which
    fails the same way until the certificate is issued. The `Order` says
    when Let's Encrypt admits it, and §14.1 item 4 is the playbook.
    Where it is another zone's pair, that zone's listeners have none,
    and the pass readings stop at it.

    **No deliberate rebuild starts while a store is declared to begin
    elsewhere.** A database whose declared origin is a land's bootstrap
    would come back as it landed, without what was written since, and a
    claim that declares an older restore point would pass its last copy
    over. Step 0 reads both off the program of `apps`, as `make-again`
    does (§3.8), names each one, and stops while the applications still
    run. The database's origin moves to its own archive at the land's
    cut (cluster/storage.md §5); the claim's restore point is taken out
    of its declaration, merged and deployed.

    **Nor while a store is passed over.** A claim or a database the
    drill did not know of would be ended without a last copy. So it
    holds the two readings to each other, in step 0 and at each later
    step that copies, stops or judges: the claims and databases the
    program declares are the claims the cluster backs up and the
    databases it archives, each by name. One missing on either side
    stops the step, which names it, and so does a reading with no claim
    or no database in it. After an actual loss neither is held, since
    both are read through the cluster.

    **How far each database's recovery came is read by `make-again`
    (§3.8)**, since a recovery that stopped short reports itself nowhere
    else. The drill runs it at step 9, once the chain has converged, and
    the step passes once it ends with nothing left to do.

    What differs at a rebuild is that nothing waits for the reading. The
    application writes as soon as its database answers, and the new
    `ScheduledBackup` takes a base backup at once, so both can have
    written before the reading is made.

    **The chain is enabled from step 8 on**, since its runs make the
    databases. `make-again` waits for the run step 9 watches to end,
    since both write the state of `apps`. Where an answer outlasts the
    sitting, the chain is held as §3.8 says, and the hold is released,
    and the run that follows has converged, before the pass readings,
    which hold both workflows to be enabled.

    **A1 capacity is the risk it takes.** It gives up, by construction,
    the hold of cluster/nodes.md §3.2, never needing more than one
    create at once: three creates follow three terminations, each in the
    AD its node's position fixes, and a full AD refuses its create for
    as long as the hunt takes, which may be days (cluster/nodes.md
    §3.1). The quotas admit the whole fleet at once, since they hold
    exactly the fleet (cluster/nodes.md §3.2), once OCI has released the
    terminated instances, within ten minutes of the last (§3.1). A hunt
    costs calendar time and no money, the half-built fleet billing what
    the fleet bills. So a deliberate run goes only on a day when §3.4's
    capacity reading, for every AD of the region at the declared size,
    passes in each (step 3); and the termination and the rebuild run
    back to back. A create that is refused fails that instance alone.
    The launched nodes wait out the windows of declarative/physical.md
    §6, and the same `up` again creates the refused one.

    **The drill runs it**, from the root of the checkout that holds
    `.credentials/`, as `mise x -- uv run drill rebuild`, in a terminal
    that outlives the operator's session, `tmux` on a host that stays up
    or the like: it asks for what it needs at the opening of step 0, and
    then runs on alone. The commands are the drill's own
    (`src/kluster/scripts/drill/`), and each step here says what it
    changes, why, what it reads, how a reading is judged and what a
    failure leaves.

    With no step named, the drill resumes at the first step its record
    does not hold as a pass, inside that step at the first part that did
    not pass, and runs on until a step does not pass; `drill rebuild
    <n>` runs step `n` again from its start, step 0 excepted once a
    later step has started, since that step stood on step 0's freeze and
    baselines, and steps 1 to 4 once the step itself is a pass, since
    its work is done, or step 3 is, since the instances have ended and
    the way is forward only. A step runs by name only once every step
    before it is recorded as a pass, since it stands on what they did:
    step 5, named ahead of step 3, would replace disks whose claims have
    no last copy. Every command runs under CI's Helm environment, and
    every `pulumi` run under its own stack's passphrase, `physical`'s
    for `physical`.

    **Nothing moves `main` while it runs.** Step 0 disables
    `deploy.yml`, whose next run would apply the stacks to a half-built
    cluster, and `noop-automerge.yml`, which merges a Renovate pull
    request with nobody reading it. A disabled workflow undoes no write
    already made, which makes this a freeze. Before any command of a
    step, and again as the termination starts, the working copy is
    checked against the forge's `main` (framework/pulumi.md §3.3), and
    one behind it stops the drill wherever it stands, so a merge by hand
    waits for the run. `drill rebuild` goes on once the checkout is at
    `main` again. Where such a merge landed behind step 6, step 8 reads
    `physical` again ahead of the chain that would deploy it.

    **Its record is `.claude/drill/`** in that checkout: `run.json`,
    which holds which kind of run it is of, each step's verdict and
    times, the baselines and what a later step reads back, and
    `step-<n>.log`, the transcript of each step, every line stamped in
    UTC and every command with its exit and what it printed. Nothing a
    command prints under `--show-secrets` reaches either, and nothing
    printed by a command that is handed a sealing key on its input,
    which is recorded with its exit alone. Beside them, from step 1
    until a stand-down has imported it, is `physical-before.json`,
    `physical`'s state as step 1 found it, at mode `0600`: its secrets
    are the ciphertexts the state itself holds, and nothing of it is
    printed. The drill ends with a summary and the command that deletes
    the record, to be run once the summary and the transcripts are on
    the issue that records the run.

    **After an actual loss, the run is `drill rebuild --loss`.** §3.7
    comes first: it keeps every object, and what the worker holds, and
    this run gives up both. The flag starts the run, and the record
    keeps which kind it is of, so `drill rebuild` and `drill rebuild
    <n>` go on with it as they go on with any. A record of one kind is
    never gone on with as the other. Over the record of a deliberate run
    the flag goes on with nothing. It names what that run still holds,
    such as the backup schedules it suspended, which its record alone
    says, and offers `stand down`, as a stop of that run does: where the
    last copies are taken, only while every instance runs. The record is
    deleted after that, and only once every instance has ended. One that
    names last copies, or holds the only copy of a state that is not
    back, is kept. **A plain `drill rebuild` over such a record goes on
    to the termination, and ends every instance that runs with no
    further question**, so it is the way on only where the cluster is
    lost or that run had begun to end it.

    **The flag declares the loss, and OCI has to answer for it.** Ahead
    of anything it would freeze, step 0 reads every instance that
    `physical`'s state records, with `credentials derived oci-physical
    read`, and goes on only where each reads `TERMINATED` or `absent`.
    The opening reads them again, and so does step 3. Any other answer
    stops the run, which names the instances and the runbook:

    -   **Every instance runs**: there is no loss, and a cluster that
        does not answer may only be out of reach. One whose etcd data is
        gone is recovered by §3.6, or by §3.7. Where neither can, the
        operator ends the instances with `credentials derived
        oci-physical terminate`, and this run starts then.
    -   **Some do not**: §3.1 where those that run hold a quorum of the
        three, and §3.6 where one is left. An instance that the state
        does not record counts as not running here, and the run says
        that it was not read.
    -   **One is `STOPPED`**: it keeps its data, and is started from the
        console (§3.4).
    -   **One is still `TERMINATING`, or is not read**: that is no
        reading, never a loss, and the run is started again. OCI answers
        `absent` for what it no longer holds, and also to a key that may
        not read it. So the node volume, which the loss leaves, is read
        beside the instances, and where OCI holds neither, nothing was
        read.
    -   **The reserved IP is assigned, or the node volume is attached**,
        which is read behind the instances: an instance that the state
        does not name holds them, as under a state older than its last
        rebuild. That cluster is not lost, and the state is what is put
        right, by what the OCI console shows. A node volume that has
        ended as well is not the loss this section rebuilds.
    -   **Every instance the state records has ended, and it records
        fewer than three**, since a refresh has read the others gone and
        dropped them. Nothing says then that those have ended, however
        often the run is started. Where step 4 of a run dropped them,
        `physical-before.json` of that run is imported, as long as no
        `up` has run since. In any other case, §3.7 is taken from its
        start: its step 1 reads each control plane, its step 0 holds the
        chain, and its step 2 fetches the snapshot that its step 5
        restores from.

    **What is read through the cluster is not taken, and what would be
    held to it is not judged.** The baselines `protected`, `outside`,
    `outputs` and `anchors` outlive the cluster. They are taken as in
    any run, have to be whole, and are compared as below. `ids` and
    `metrics` are recorded as not taken. That is another record than the
    one of a read that failed, which refuses the word here too. A step
    judges its own reading all the same, and passes on it. The drill
    names what it did not judge in the step's transcript, under the
    table of the summary, and once more at the close:

    -   `ids` against its baseline, at step 7;
    -   `metrics` against its baseline, at step 9;
    -   each store against its last copy, at step 9. There is none, and
        each store comes back from the newest copy its schedule left: a
        claim from the last run of its class (cluster/storage.md §5), a
        database up to the last segment in its archive, and a metrics
        store from its last backup. What was written since is lost, the
        torrents' tags among it. seedwatch starts with the rest, and had
        already reaped what that copy's tags let it reap, so the operator
        puts the tags right at `bt` once the run is over (§3.8);
    -   what `apps` declares each store to start from, at step 0. A
        database whose declared origin is a land's bootstrap comes back
        as it landed, and a claim that names a restore point starts from
        that one.

    Two more readings of step 0 are not made. The old controller's
    certificate has nothing left to say, since step 9 reads the rebuilt
    one's. And what Let's Encrypt still issues refuses no such run, and
    can hold step 9 up, as above.

    **What such a run asks for.** The workstation holds `.credentials/`
    and `gh`, as for any run. Away from the homelab host it also needs,
    as in any run, an `ssh` to that host that asks for nothing, since the
    reading of the worker's card has no other way there (steps 0 and 5).
    The opening asks for `clean`, the kit's password and `go`, as below,
    and for no capacity reading, which licenses a termination alone. The
    word stands for the whole run. Later steps ask what they ask in any
    run, but for `accept`. Without the kit the run waits: `etcd-snapshot
    fetch` takes the kit as well, so nobody can tell yet whether §3.7's
    snapshot restores.

    **The point of no return is step 5's `up`**, and not the word. A
    stop of step 0 offers `stand down`, which enables the two workflows,
    the only thing the run has changed by then. A later stop offers
    nothing, since nothing the run holds would bring the instances back.
    Until that `up` has started, it says how the run is ended by hand:
    where step 1 has changed the state, `physical-before.json` is held
    to a fresh export of `physical` and imported, and only then is the
    record deleted, which holds the file. The export lacks what steps 1
    and 2 took out. Once step 4 has started, it can also lack the
    instances and the volume's attachment, and differ in what the
    refresh read into the reserved IP and the balancer's backends, which
    stay, and in the stack's outputs. A difference in anything else but
    the times and `metadata` is somebody else's change, and is read
    before the import. `metadata` differs by the drill's own edits:
    `pulumi` from 3.280.0 on names there the command that last edited
    the state by hand.
    A record deleted without the import leaves a state that no run after
    a loss gets through: after step 4 it names no instance, so no loss
    is read, and after an earlier step it lacks what steps 1 and 2 took
    out, so the next run stops at step 1. §3.7 is the way from either.
    Once the `up` has started, the file is no longer true of the cloud
    and is never imported, and the way is forward only. After an end by
    hand, §3.7 can follow, or the run from its start. The workflows stay
    disabled until each is enabled, `noop-automerge.yml` as well as the
    `deploy.yml` that §3.7 enables.

    **A change of `physical` that merged and was not applied** is found
    at step 5, whose check of the plan refuses what steps outside the
    scope, and not at step 0, which previews no `physical` here. It is
    applied by hand, with `ci-stack physical up --target`, or taken back
    on `main`, and `drill rebuild` goes on.

    **A drill of such a run takes one round of copies first**, since a
    real loss of the instances loses what no copy holds. `drill rebuild
    0` runs as a deliberate run, and its last part copies every claim
    and both metrics stores; a database comes back from its archive. Its
    transcripts are kept, which hold the `ids` and `metrics` that the
    run after the loss does not take. On the operator's word the
    instances are then ended with `credentials derived oci-physical
    terminate`, the record is deleted, and `drill rebuild --loss`
    starts. A drill called off before that goes on as a deliberate run.

    **The opening**, the last of step 0 ahead of its copies, asks only
    for what the drill cannot have by itself:

    -   **`gateway-health`**, where it does not run from this host in
        the form of physical/gateway.md §1.6: `clean`, for a run the
        operator made. After the opening, one that does not run is named
        and owed at the end, and holds nothing up.
    -   **A count of the certificates issued**, where the drill could
        not read it (step 0).
    -   **The kit's password**, for step 8's sealing key, unless
        `credentials kit password remember` keeps it. Opening the kit
        proves it, and the recovery key it gives opens the generations
        of the sealing key at once. The drill then keeps those
        generations, and neither the password nor the recovery key,
        which nothing after it needs.
    -   **The capacity reading**, pasted from Cloud Shell, where OCI
        refuses the drill its own report (§3.4).
    -   **The word, `go`**, which licenses the rest: the applications
        stop, the three instances are terminated, the state is
        rewritten, and the cluster is rebuilt from its last copies. It
        is recorded with its time. Step 0 asks for it each time it runs,
        so a stand-down voids it.

    **The opening also says what the rebuild leaves closed.** Where no
    legacy cluster is named, it lists every value on `main` that was
    ported from one, whose applications will not start (step 8). The
    list is read off the stack files, so it asks no cluster, and it
    stops nothing: where a file does not read, the drill says so in the
    list's place and goes on. A run gone on from later prints it again.
    Where one is named and step 8 is ahead of the run, its keys are read
    here, and a legacy cluster that does not answer stops the run while
    every application still runs. A run gone on from later reads them
    again until step 8 has carried them, and goes on without the option
    where that cluster answers no more.

    **After the opening, only what failed asks:** `stand down`, until an
    instance has ended; `again`, or the `--keep`, the `--accept-empty` or
    the `--accept-unread` that `make-again` printed, at step 9; `accept`
    and a store's name, for one that came back short of its last copy; and
    the bytes a metrics store restored, where its first pod is gone.
    `pulumi` writes with `--yes`, behind a preview the drill has read
    wherever the write reaches past state. A run gone on from later asks,
    ahead of its first command, for what of the opening it lacks: until
    the applications have stopped, a word or a reading that would no
    longer license the stop (step 3); and, until step 8 has the key in
    the cluster, the kit's password, only where the holder below does not
    give the sealing key.

    **A run asks for the kit's password once.** The process that opened
    the kit leaves the generations of the sealing key with a process of
    the drill's own, the **holder**, which has them in its memory and in
    no argument, environment, file or transcript. A stop, a ^C, a
    terminal that closes and the end of the drill's process leave it
    running. A run gone on from later, from another login session as
    well, asks it over `.claude/drill/holder.sock`, which the operator's
    user and root alone can open. `run.json` names the holder by its
    process id and its start time, so one that another run left is not
    taken. The holder ends when step 8 has passed, when the run stands
    down, a day after the kit was opened, and within seconds of its
    socket's deletion, which deleting the record is; so a run that is
    abandoned leaves it for a day at most. A reboot ends it as well, and
    so does a logout on a host whose `logind` kills a user's processes
    then, which ends a `tmux` too. Where it is gone, or holds other
    generations than the escrow does now, the drill says so and asks for
    the password.

    **The scope** is every resource the run changes, and nothing else:
    the cloud nodes with what hangs off them, the attachment, the day-1
    chain, the worker's domain and image, its system disk, pool disk and
    seed, each by its name, and the stack's outputs. It holds the
    components `CloudNodes`, `NodeVolume`, `TalosDay1` and `HomelabHost`
    themselves as well, because a component's registered outputs change
    with what it holds. Each component sits at the top of the stack, so
    the scope anchors on `::` before its type (§3.1). The resources a
    step targets are selected from the same types, and the step acts
    only where its list holds the count it states.

    **The baselines** are taken at step 0, and every comparison after it
    is with them:

    **A reading that is not whole is no reading**, and no comparison
    takes one as a pass, on either side: a read that failed; an empty
    `protected` or `outside`, neither of which is empty for the stack as
    it stands; an anchor query that got no answer; an `ids` that counted
    nothing; and a `metrics` with no rows, which a failed read gives
    rather than a count of zero. Every baseline is
    shown where it is taken, and the word is not asked for until each is
    whole, since a later comparison against one that is not reads as a
    pass where the reading it is compared with failed the same way:
    each of the `anchors` names an address; `ids` finds one partition with its
    partition UUID, whose filesystem `uuid` may read `null` on the boot
    that provisioned the volume (physical/gateway-cutover.md §8.1);
    `metrics` holds a count of rows and the time of its earliest sample;
    and each output has a value. Step 0 run again takes them again.

    **Step 0: the baseline, and the go.** `drill rebuild 0` freezes the
    two workflows; previews `physical` refreshed with its program run
    and `dns`, `k8s-base` and `apps` refreshed, each expecting no
    change, so that every later diff is the run's own; writes the
    workstation's kubeconfig, `$XDG_CONFIG_HOME/kube/kluster`, and the
    talosconfig at `~/.talos/kluster` from the outputs of `physical`,
    over whatever those files held, so that the run opens the cluster and
    each node with files that are current; takes the baselines; holds
    the sealing controller to the committed certificate, and every
    backed claim to `local`; reads what the stores are declared to start
    from; reads `gateway-health --state`, which is clean where the
    device holds what is declared, whatever it recorded of its past,
    since nothing the drill changes reaches it; reads that the homelab
    host has the A380 where the new worker takes it; reads what Let's
    Encrypt has issued of late; holds the opening; and copies the claims
    and the metrics stores a first time. No application stops in it, nor
    in steps 1 and 2.

    **An output that holds Pulumi's unknown marker is no client file.** A
    run of `physical` with targets leaves the marker in the outputs it
    did not compute (framework/pulumi.md §1.4). Step 0 then writes
    neither file and stops, and `mise x uv -- uv run ci-stack physical
    up`, with no targets, writes the outputs, after which `drill
    rebuild` goes on. After an actual loss nothing ahead of the `up` of
    step 5 can write them, so a file whose output is unknown is left as
    it is, the drill says so, and the run goes on: step 5 writes both
    files behind that `up`.

    **A run that Let's Encrypt's limit does not carry stops here.** For
    the exact set of names of each certificate that a bootstrap orders,
    read off the cluster, the drill counts what Let's Encrypt has issued
    in the last 171 hours. That is the time in which an empty budget
    fills, five times 34 hours, and the hour by which a certificate's
    not-before precedes its issuance. So with three or fewer in it, at
    least two are left, whatever was issued before. With more, the drill
    names the set and when the count is back at three, and gives back
    what the run froze. No application has stopped by then.

    The count is of Cert Spotter's rows, by the read of
    declarative/dns.md §1.2 and its rule for how far Cert Spotter has
    read the logs, and of the certificate the cluster holds, which a log
    may not show yet. Cert Spotter answers with every certificate that
    is still valid, so where its answer lacks the one the cluster holds,
    and that one is more than a day old, the set is not read. An edge
    renewal that Let's Encrypt exempted counts as well, since a log does
    not say which were.

    **A count that was not had is no reading, and is asked for.** Where
    Cert Spotter does not answer, or stands behind in a log, the drill
    names the sets it could not count, each with the certificate the
    cluster holds, and asks for the largest of their counts, made by
    hand by the crt.sh read of the same section and with the cluster's
    own counted where that read does not show it. A number is held to
    the same rule. Anything else stops the step, which reads again when
    it is run again: a drill can wait until one of the two sources
    answers.

    **After an actual loss, step 0 reads the loss first**, and that
    nothing holds the reserved IP or the node volume. Then it freezes
    the workflows, previews `dns` alone, writes the kubeconfig and the
    talosconfig, with the second of which step 5 resets the old worker
    and waits for the new one, takes the baselines that outlive the
    cluster, reads `gateway-health --state` and the A380 as in any run,
    and holds the opening. It copies nothing. The programs of `k8s-base`
    and `apps` read the cluster, and a preview of `physical` would plan
    the loss itself, which step 5 holds to the scope.

    **The claims and the metrics stores are copied here a first time**,
    while the applications run, so that the last copies of step 3, which
    are paid for in an outage, send only what changed since. Each backed
    claim has its source take a snapshot, and each metrics store a run of
    its backup job. A database's base backup is whole every time, so a
    first one would spare the last nothing.

    **A round takes its copies at once.** At most `stores.MOVERS` claims
    are copied together, so that their movers leave the worker room for
    what else runs on it, and the round ends when its last copy does.
    Every wait is for a condition the cluster reports, and the drill
    prints what it waits for. A mover that failed is run again by
    VolSync within the same copy, so a wait on one prints the mover's
    log.

    **A copy that fails stops the step, which names the store.** A copy
    that ended in failure and a log that names no copy are each one. So
    is a claim that holds no file while its repository holds a snapshot,
    since a mover takes none of an empty claim: that snapshot holds
    files, and the rebuild would bring them back. Where the files went on
    purpose, `backup-bucket hide` takes the repository out (§3.8), and
    `drill rebuild` goes on. A claim with no file and no snapshot passes
    with no copy recorded, and step 3 names it.

    Both backup schedules of the metrics stores are suspended ahead of
    the first round, and a store's job is created only once no other job
    of its schedule is running: a job created from a CronJob runs beside
    the CronJob's own, which `Forbid` does not stop, and two runs copying
    one store from two snapshots each delete what the other uploads, so
    the last to finish marks complete a set neither snapshot held. A
    claim's source keeps to no schedule while it carries the drill's
    tag, so none of them copies a claim after its last copy. Every
    schedule goes with etcd at step 3, and the rebuilt cluster declares
    it anew, running.

    The history's last backup is taken after its baseline is read, so
    the backup a rebuild restores holds at least the baseline's rows.

    **A run that stops while every instance runs can give everything
    back**: each application its count, each claim's source its
    schedule, the metrics stores' schedules, `physical`'s state and the
    two workflows. It gives back what its record says it took: the
    metrics stores' schedules are resumed only where the run suspended
    them, and the state is imported only where the run changed it. Where
    the capacity reading of step 0 does not pass, the certificates'
    budget does not carry the run, or the word is not given, the drill
    does so at once. Wherever else one of steps 0 to 3 stops, at any
    part, the drill says what is still frozen, the stopped
    applications among it, and asks: `stand down` gives it back, and
    anything else leaves it for the step to go on from. A step refused
    because the working copy is behind `main` asks as well, since a
    stand-down writes nothing from the working copy. The drill names
    each command that did not take, to be run by hand.

    **What was given back is taken again from step 0.** The last copies
    are void once an application runs, and so is the word; the holder
    has ended, so step 0 asks for the kit's password too. Step 0 run
    again from its start gives the applications back first, since its
    previews expect no change.

    **The state is put back by an import, and never by an `up`.** Steps
    1 and 2 change `physical`'s state alone, so the state as step 1
    found it is still true of the cluster. An `up` would create the
    `Bootstrap` again, which Talos refuses on a control plane whose etcd
    holds data (§3.6), and it would fail at every later run as well. So
    the drill imports `physical-before.json`, reads that the state is
    the one step 1 found, and shows a refreshed preview of `physical`:
    what that plans is said, and left.

    **The import takes back nobody else's change.** Ahead of each
    command that changes the state, the drill records a digest of the
    state as the command meets it and as the command leaves it, so that a
    drill killed at the command still knows both sides of it. The digest
    covers the export's `deployment` but for `manifest`, which says when
    the last write was made, and `metadata`, which names the last edit by
    hand. The import runs only where the state, read right ahead of it,
    is one of the two. Over any other state it is refused, however the
    run was killed, resumed or stood down. The applications and the
    backups are given back all the same, and `deploy.yml` stays disabled,
    since the chain's next run would apply `physical` as it stands. The
    drill names the file, to compare with the state, and the command
    that imports it by hand.

    **A write that lands inside one of the drill's own is lost, and
    nothing shows it.** `pulumi` locks the stack for its write alone, so
    three short moments stay open to somebody else's change: between the
    reading and the import, and inside `state delete` and `state
    unprotect`, between the command's own read and its write.
    `deploy.yml`, disabled from step 0 on, keeps the chain out of them.
    Only a person is left to run a command that writes `physical`'s
    state, and nobody does while step 1, step 2 or a stand-down runs.

    **A controller that serves another certificate than the committed
    one stops step 0** before anything is lost: step 8 gives the rebuilt
    cluster the escrowed key, to whose certificate every value
    `credentials` seals is sealed. `credentials derived sealing-key
    restore` puts it right (credentials.md §4), and the step goes on
    from the reading.

    **A card the new worker would not start with stops step 0.** Step 5
    deletes the old worker's domain before it starts the new one, which
    starts only while the device at the address `conventions.HOMELAB_GPU`
    names is on `vfio-pci` (physical/homelab-host.md §3). After an actual
    loss it is the same `up`, and a worker that was lost as well does not
    start either while the card is on another driver. So the drill
    lists the host's PCI devices, over `ssh` where it runs elsewhere, and
    stops where the card is on another driver or on none, where the
    address has another device or none, and where the list is not read. It
    says which it found, and that section has the way on where the card
    is not as it should be. `drill rebuild` then goes on from the reading.

    **The peak recorder runs beside the steps** (§8.5), from step 1
    until step 9 imports what it recorded: a `perf record` into
    `.claude/drill/peaks`, a child of the drill whose own output goes to
    `peaks.log` beside it. It ends with the drill. One left running by a
    drill killed outright is found by the process id and start time
    `run.json` keeps, and the next run stops it before it starts its
    own. One that ended by itself is named and started again, and stops
    no step. It reads the control planes' addresses as it starts, so
    step 6 starts it again. After an actual loss the one step 6 starts
    is the first, since until step 5 there is no control plane to read.

    **Step 1: the day-1 chain leaves state.** `drill rebuild 1` keeps
    `physical`'s state beside the record, which a second run of the step
    does not write over once the chain has left, lists the resources of
    the day-1 chain, and takes them out of state with one `pulumi state
    delete` once the list holds six: one `ConfigurationApply` per node,
    the `Bootstrap` and the `Kubeconfig`. The command runs no program
    and calls no provider, so no node is asked anything and every node
    still answers `talosctl version`.

    **The six leave together or not at all.** The command is one edit of
    the state, and `pulumi` refuses the whole of it where one of the six
    is protected or not in the state, or where a resource outside them
    depends on one. A step that stops at it, at any point, therefore
    leaves the state as it was or without the chain, and `drill rebuild`
    reads which and goes on. A `pulumi` interrupted or killed at its
    write can leave the stack's lock behind, on which the drill's next
    change of the state stops with `the stack is currently locked`.
    Steps 1 and 2 of framework/ci.md §3.3 remove it, on `physical`, and
    no more of that section is run: its last step lets the deploy chain
    go, and `deploy.yml` stays disabled while the drill is under way.

    **The state is held to what the run knows of it, on both sides of
    the command.** Ahead of it, the step refuses a state whose
    `protected` or `outside` is not its baseline, since step 6 holds it
    to both and nothing takes them again past the loss; a list that does
    not hold six, where something else took a resource of the chain out
    of state or the program declares one more than the drill knows; and
    a state changed since the step kept it. `stand down` leaves each of
    those as it is and leads back to step 0, whose preview of `physical`
    says what moved. After an actual loss the record is deleted in its
    place, since the run has changed nothing in the state yet, and
    `drill rebuild --loss` starts over. Behind the command, a state that
    is not the one it leaves holds somebody else's change, and the step
    stops there too.

    **A state that holds an operation pending is refused as well**, as a
    killed deploy leaves one. Step 0's preview passes over it, and the
    import of a stand-down would drop its record, which tells what the
    deploy may have made. The run is stood down, or after an actual loss
    its record deleted, framework/ci.md §3.3 settles the operation, and
    step 0 starts again.

    **Step 2: the worker's disks lose their protection.** `drill rebuild
    2` takes the protection off the system disk of §3.2 and off the pool
    disk in `physical`'s state, once its list holds those two, since
    step 5 replaces both. It is refused over a state that is not the one
    step 1 left, and a step stopped at its command goes on as step 1
    does.

    **Step 3: the last copies, and the loss.** `drill rebuild 3` stops
    the applications, copies every store, and terminates the instances.
    The outage starts at the stop, and ends for each application when
    step 9's chain has brought it back.

    **The applications stop first, under a word and a capacity reading
    that license the termination.** The word is younger than 24 hours.
    In the reading every AD passes and the AD of each instance in state
    has its line; it is the drill's own report, made here, or where OCI
    refuses one, the paste, taken within the last two hours. A refusal
    here costs no outage, and the drill asks whether to stand down. What
    licensed the stop licenses the termination after it, however long
    the copies take.

    **The state they are terminated over is the one step 2 left.** The
    drill holds `physical`'s state to it ahead of the stop, and again
    ahead of the termination for as long as every instance runs. A state
    that somebody has changed since stops the step, with nothing stopped
    at the first reading and nothing terminated at the second: steps 4
    and 5 would rebuild from it, and past the loss nothing takes the
    baselines again. The way on is the stand-down that the stop offers:
    the applications have their counts again, the change stays in the
    state, and the drill names the file that holds the state as step 1
    found it, `deploy.yml` staying disabled until the two are settled by
    hand. Once an instance has ended, step 3 reads the state no more, and
    step 6 holds it to the baselines.

    The drill holds at zero every Deployment and StatefulSet of each
    namespace with a backed claim or a database, keeps the count each
    one had, and waits until none of their pods is left and none mounts
    a backed claim. The other namespaces, the monitoring among them, run
    on until the loss.

    **The login portal stops with them, and the alerts that follow are
    the stop's.** The gate fails closed, so every gated route answers
    `403` to everyone, the signed-in included, also where its own
    application runs. A route with no gate whose application is stopped
    answers `503`. An alert about a stopped application, about the gate
    or about a backup the drill suspended is the stop's, and any other
    is a fault, read before the termination. From the stop until the
    loss takes the monitoring as well, those are:

    -   `AuthCanaryFailed` (§10.2), at the canary's next run, which
        reads that `403`, and `AuthCanaryStale` once it has not succeeded
        for seven and a half minutes;
    -   `ScrapeTargetDown` (§6.4) for the job `authelia`, after five
        minutes;
    -   `GateCheckErrors` (§13.4) and `RouteErrors` (§13.6), both
        `urgent`, once the stop has lasted their hold of 10 minutes, the
        second for a route somebody goes on calling;
    -   `MetricsBackupStale` (§6.2), from step 0's freeze on, where the
        schedules have been suspended for an hour and a half.

    `WorkloadShort` does not name a stopped workload, which asks for no
    replica. No step up to the loss boots a node, so a `NodeBooted` (§3)
    whose reading is a time before the stop is no fault of the run's, and
    one that reads a later time is a fault as any other is. A rebuilt
    node raises one where the rules run again within 15 minutes of its
    boot, read and closed with the run by §3's `NodeBooted`, step 1.

    **The last copies are the round of step 0 again, and a base backup
    of every database beside it.** A database's waits until no client is
    connected to it, reads the place in the WAL it has written to, and
    asks for the backup, whose end archives everything up to that place.
    PostgreSQL's own background workers are no clients: a job scheduled
    in `pg_cron`, which only the database of `splitpro` has, still
    writes where it comes due after the copy, and the rebuild may lose
    that write. The drill prints what each copy left, and names each
    claim that has none because it holds no file.

    **The copies are read to be the last, right ahead of the
    termination, and the cloud says what is left to lose.** The drill
    reads the state of each instance off OCI, with `credentials derived
    oci-physical read`, and goes by that: a termination that was asked
    for may have ended nothing, and a cluster that does not answer may
    only be out of reach.

    -   **Every instance runs**: nothing is terminated unless every
        workload the drill stopped is at zero with no pod left, and
        every claim's source still carries the tag of the last round,
        has taken its copy under it, and takes no other. Otherwise, the
        drill names what runs, voids the copies, and stops, and `drill
        rebuild` takes them again. A cluster that does not answer stops
        the step.
    -   **One instance has ended**, or is ending: the way is forward
        only, and the recorded copies stand, since a claim of `local` on
        that node has no volume left to copy. The other two still hold a
        quorum, so the drill reads that nothing runs that could write a
        store. It names what does and stops, keeping the copies, and
        goes on once that is held at zero. Where the cluster does not
        answer, start each of the other two that is stopped; or, where
        nothing was started since the copies, end both by hand with
        `credentials derived oci-physical terminate`, after which step 3
        passes.
    -   **Two or more have ended**: with no quorum nothing can have been
        started since, and the recorded copies stand without a reading
        of the cluster.
    -   **The state of one is not read**: the step stops, and nothing is
        given back either.

    An instance that ended ahead of the last copies was not ended by the
    drill. The step stops with nothing terminated, the run is stood
    down, and §3.1 replaces the node. Where every one has, the record is
    deleted once the run is stood down, and `drill rebuild --loss`
    starts.

    **The loss itself.** The drill terminates `kluster-cp1`,
    `kluster-cp2` and `kluster-cp3`, each with its boot volume deleted,
    with `credentials derived oci-physical terminate`. Where OCI makes
    the drill its own report, it makes one more as the termination
    starts, and an AD that no longer passes terminates nothing.
    `terminate` ends the instances at once, since no termination waits
    on another's. It reads every instance first, and finds its boot
    volume while it is still attached; an instance it cannot read ends
    nothing. It asks for every termination, and then waits on each by
    name, for the work request OCI answers with, and prints the instance
    and its boot volume once both read `TERMINATED`, or `absent` where
    OCI no longer holds one. So the three take the few minutes of the
    slowest. A termination that is refused, whose work request ends
    anywhere but `SUCCEEDED`, or that is not read as gone in time leaves
    the others waited on and printed, and `terminate` then fails, naming
    each instance that failed, its errors, and what is left of it. Run
    again, it waits on an instance already `TERMINATING` without asking
    again, and leaves one already `TERMINATED` as it is. The loss is
    taken outside the program rather than by a `destroy`, because a
    destroy of `cp1` reaches the reserved IP (§3.1). Readings: the three
    instances and their boot volumes print `TERMINATED`;
    `credentials derived oci-physical read` reads `kluster-vip1` as
    `lifetime=RESERVED assigned=-` and `kluster-hath-cache` as
    `AVAILABLE attached-to=-`; `gateway-health --state` is still clean,
    where it runs from this host. From the first instance that ends, the
    way is forward only.

    **After an actual loss, step 3 reads the loss and makes none.** It
    stops no application, takes no copy and terminates nothing. It reads
    every instance once more, and then the reserved IP, the node volume
    and `gateway-health --state` as above. A loss need not take the boot
    volumes along, so it also reads the one that the state records for
    each instance. One that is left takes room of the storage quota. The
    drill names it, holds nothing up for it, and lists it at the close
    as owed: the operator removes it in the console. Boot volumes that
    were not read are owed as well.

    **Step 4: the state records the loss.** `drill rebuild 4` refreshes,
    running the program, the three instances, the reserved IP, the
    attachment, and each node's backend in each of the backend sets
    (§3.1), once its list holds that count. Readings: the instances and
    the attachment leave state; the reserved IP stays, and
    `credentials derived oci-physical read` still reads it as
    `lifetime=RESERVED assigned=-`, an address on a private IP being a
    loss that is not complete; the backends stay, because OCI keeps the
    backends of a terminated instance, and step 5 replaces them; an
    attachment that stays takes the fallback of declarative/physical.md
    §6. State's own `private_ip_id` judges nothing: the provider leaves
    it as it was where OCI answers none (§3.1). The refresh runs the
    program to its end with no control plane in existence.

    **Step 5: the rebuild.** `drill rebuild 5` previews `physical` with
    the worker's `FactoryImage` and both its disks replaced, each that
    was made before step 3 ended, and the image wherever the system disk
    is, checks the plan against the scope, and applies it with the same
    replacements once the check finds no planned step outside the scope.
    The check reads only what a preview that succeeded returned, so a
    failed preview is no reading. The plan holds ten creates: the three
    instances, the attachment and the six resources of the day-1 chain;
    one update, the reserved IP's `private_ip_id`, naming the new
    `cp1`'s primary private IP; replacements of every backend and of the
    worker's image, system disk, pool disk, seed and domain; and the
    stack's outputs. The pool disk is made empty: what its volumes held
    comes back from the last copies. Anything else, the node volume
    above all, is a diff nobody expected, and nothing is applied until
    it has been read: a plan with a step outside the scope is applied by
    nothing. Refused, it changed nothing, and the run passes on a later
    plan inside the scope. The `up` ends on the Talos health gate, every
    node named.

    **The card is read again ahead of all of it**, as step 0 read it,
    since a restart of the host in between can have given it to another
    driver, and this `up` deletes the old worker's domain before it
    starts the new one. A card the new worker would not start with stops
    the step with the old worker neither reset nor deleted.

    **The old worker leaves the cluster's discovery ahead of that
    `up`.** The discovery service is outside the cluster and knows it by
    its identity, which the rebuild keeps, so the new control planes
    read there what the old worker last wrote. Left in place, that entry
    can hold the worker's address against the new worker until it
    expires (§3.2). So once the plan has passed, and only while the old
    system disk is still to be replaced, the drill dials the old worker
    directly and resets it: `talosctl reset --graceful=false --wipe-mode
    system-disk`, which asks the node to delete its own entry
    ([`discovery_service.go` L272–277](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/controllers/cluster/discovery_service.go#L272-L277)),
    wipes the disk the `up` replaces, and shuts the machine down. The
    dial reaches the worker only from a host with a route to the cluster
    VLAN, as the homelab host and the home LAN have and the overlay does
    not (physical/gateway.md §2.2). From anywhere else, and where the
    worker is dead, it is not reset, which is named and holds nothing
    up, and the wait below is all there is. A reset that succeeded says
    that the node was asked, not that the entry is gone, since nothing
    in it waits for the delete.

    **An `up` that did not reach the new worker is waited for**, where
    it failed on `dial tcp 192.168.70.10:50000`. The drill asks the
    worker for its version until it answers, and then goes on with a
    second `up`, which replaces only what the first did not. The wait
    ends 30 minutes from the failure at the latest: an entry lives that
    long after its last renewal (§3.2), and the old machine is gone by
    then. While the worker is silent, the drill counts the KubeSpan
    peers labeled `worker` that a control plane holds:

    -   **Two** are a worker that may be late, and the wait goes on.
    -   **No second one for five minutes** is a worker that is broken,
        and the step stops: §3's steps 4 and 5 read why. Five minutes
        hold two tries of the worker's `apid` at the certificate it
        starts on, which it asks a control plane for, a minute at a time
        ([`remote.go`](https://github.com/siderolabs/talos/blob/v1.13.9/pkg/grpc/gen/remote.go)),
        with a minute and a half between them at most.
    -   **Not read** is neither, and the wait goes on. Where no read
        gave a count by its end, the step says that whether the old
        entry held the worker is not known.

    Any other failure of the `up` stops the step at once.

    **Without a talosconfig, the drill neither resets the old worker nor
    hears the new one**, and after an actual loss step 0 can have left
    none. The step goes on without the reset. An `up` that did not reach
    the new worker is then waited for to the end of the 30 minutes, where
    the step stops, and `drill rebuild` runs the `up` again, over an
    entry that has expired by then.

    **An `up` that failed at the new domain's start leaves that domain
    defined on the host**, and `physical`'s state without it, so every
    later `up` fails at defining another. After an `up` that failed, the
    drill reads both, the host's domains over a read-only connection to
    its libvirt. Where it finds the domain left so, it says what has the
    card and gives the way on: the card bound where it is not, and the
    definition removed, which keeps the volumes, a domain that runs by
    then being destroyed first (§3.2, "A run that deleted the old domain
    and left no worker"). Where the card is bound already, the `up`'s own
    error says why the domain did not start. `drill rebuild` then runs the
    step again, in place of the plain `up` there, and makes the domain on
    the disks the failed run made.

    **A domain in the state that the host does not define fails the `up`
    at its delete**, as it does every later one (§3.2). Step 0 previews no
    `physical` after an actual loss, so a worker whose domain is gone from
    its host is met here. The same two readings find it, by the UUID the
    state records, which is what the provider looks the domain up by. The
    drill names the refresh of §3.2 that takes that domain out of the
    state. Nothing on the host is removed then, and `drill rebuild` runs
    the step again. Where the host defines another domain of that name, as
    a definition restored or made by hand is, that run fails at defining
    the new one, and the drill then gives the removal above. The run makes
    the domain only on a host that kept its storage pools, as this
    procedure does. On one that has lost them too, the next `up` fails at
    the volumes' create, `can't find storage pool …`, and the drill has no
    way on.

    **Behind the `up`, the drill writes the workstation's kubeconfig and
    talosconfig again**, as step 0 wrote them, since the `up` issues the
    kubeconfig anew, and after an actual loss there may have been no
    file until here. Every reading behind that `up` is made with these
    files, that of the worker's disk first.

    The new disk is created at the capacity `HOMELAB_DISK_GIB` declares
    (physical/homelab-host.md §1), so the worker needs no reboot to grow
    into it, and the drill holds its `EPHEMERAL` to 4 GiB less, within a
    quarter of one: the 4 GiB are the image's boot partitions, for UEFI
    and for BIOS alike, whose room `EPHEMERAL` gets none of, and the
    rest is what aligning a partition takes. How long the worker has
    been up is printed beside it and judges nothing.

    **Step 6: `physical` converges.** `drill rebuild 6` starts the peak
    recorder again, which appends to `.claude/drill/peaks` and reads the
    new nodes' addresses: until then it read their etcd, through the API
    server, and none of their files. A refreshed preview of `physical`
    with its program run plans no change over the whole stack, the
    gateway and the overlay included, and the record keeps the commit of
    `main` it was read at. `protected` reads what its baseline holds, and
    `outside` what its baseline holds.

    **A plan at step 6 stops it**, since step 5's `up` should have left
    nothing to do. Its diff is in `step-6.log`. Where it is the stack
    converging and stays inside the scope, `mise x uv -- uv run ci-stack
    physical up` applies it. Where a merge brought it, that is taken back
    on `main` until the run is over. `drill rebuild` then reads it again.
    Anything else is a diff nobody expected.

    **Step 7: the readings that need no network plugin,**
    physical/gateway-cutover.md §8.1 on the rebuilt cluster. `drill
    rebuild 7` reads: `version` answers from every node at the pin; the
    worker's link-local is the convention's, and the worker holds a
    preferred modified EUI-64 global address inside `delegated_prefix`;
    the etcd fsync item reads every control plane, every
    boot volume being new, and prints each one's figures, a diagnostic
    recorded on the rebuild's issue beside its baseline: no figure fails
    the item, and a control plane it did not read is no reading
    (declarative/physical.md §6); the fronts item of the same section
    passes, an anonymous `GET /version` on 6443 reading `401` at each of
    the balancer's addresses, from a host that is no cluster member and
    reaches the internet in each family, taken directly and never
    through an HTTP proxy, the IPv4 address under the cluster's CA and
    the IPv6 address with verification off, so the drill runs from such
    a host; the node volume's first item passes, its `ids` compared with
    the baseline by the rule below; and the node label sits on `cp1`.
    The volume's other items ran at
    bring-up and are not repeated.

    The comparison passes where both readings find one partition with
    the same partition UUID, and the rebuilt node holds a filesystem
    UUID, the same one as the baseline wherever the baseline holds one;
    anything else fails. The partition UUID is the partition's GPT GUID,
    which a partition provisioned anew would draw afresh, so with the
    count it tells the volume's own partition from another. A baseline
    with no filesystem UUID was read on the boot that provisioned the
    volume, before discovery probed the partition again, while the
    rebuilt node finds a partition it did not provision and reads one. A
    rebuilt node that reads none has a partition its discovery found
    empty, and Talos formats a partition it finds empty in place,
    keeping the partition and its GUID; the count and the partition
    alone would pass a volume formatted afresh. Where the baseline holds
    no filesystem UUID, the comparison holds the rebuilt node to the
    partition, the count and a filesystem UUID of its own; a format that
    discovery has since probed again reads as a UUID like any other, and
    such a baseline cannot tell it from the original.
    physical/gateway-cutover.md §8.1 meets the same empty reading by
    taking item 4's reading as item 5's baseline; the rebuild has no
    later reading of the old node to take. A read that failed counts
    nothing, and compares as a failure.

    After an actual loss the rebuilt node is judged alone: one
    partition, with its partition UUID and a filesystem UUID. A volume
    that was formatted afresh reads the same, so whether it holds what
    it held is read on the volume, by whoever owns the data.

    **A run under new roots owes step 8 one thing.** Both copies on
    `main` name the old roots, so the sync of §2.5 and its merge come
    first. The copy of the old roots in the state of each stack is
    replaced by step 8's refresh of it.

    **Step 8: the sealing keys, then `k8s-base` and `apps` from empty,
    by a dispatched chain.** `drill rebuild 8` does what `credentials
    derived sealing-key restore` does, over the generations the opening
    took from the kit, carries the keys of a legacy cluster the run
    names, refreshes the states of `k8s-base` and `apps`, then enables
    the workflows step 0 disabled and dispatches `deploy.yml` on `main`.
    It lists the dispatched runs of `deploy.yml` before a dispatch, so
    that the run the dispatch created is the one listed after it and not
    before, comparing no clock.

    The sealing key comes first because a controller reads its keys at
    its start: one that starts beside the generations opens every value
    `credentials` sealed, and one that starts without them draws a key
    of its own, which opens none. A `restore` that fails dispatches
    nothing. Run again over a controller that has started, it changes
    nothing where the controller serves the committed certificate, and
    otherwise writes what is missing, retires a key that starts later
    than the newest generation, and restarts the controller
    (credentials.md §4). So the step started over is right however far
    the last one got.

    **Where the run names the legacy cluster, the carry of its sealing
    keys comes next**, beside `restore`, for the same reason: the first
    controller then opens every ported ciphertext as well, and no
    workload that reads one is waited for in vain. Each opens only under
    a legacy key (the legacy sealing key's row in credentials.md §3, and
    declarative/workloads.md §5), and the rebuild took the carried
    copies with etcd. `--legacy-context <context>` names the cluster, by
    its context in the workstation's `$XDG_CONFIG_HOME/kube/config`. The
    record does not keep it, so every run is given it until the carry
    has passed. The drill makes the carry by the rule of
    cluster/migration.md §1 item 5: it reads the legacy cluster's active
    keys, writes each that starts before generation 1 of the escrowed
    key, and leaves the rest. The key material passes through its memory
    and a pipe, and the transcript holds the names and the start dates.
    Where no key is to be carried, it dispatches nothing. A key the
    cluster holds already is not written again, so the step started over
    is right here too.

    **A run that names no legacy cluster carries nothing, and goes on.**
    Until the decommission has sealed the ported ciphertexts again
    (cluster/migration.md §4), the rebuilt cluster opens none of them,
    the applications that read one do not start, and `Up apps` fails on
    them at step 9. The step prints the opening's list of them once
    more. Where the legacy cluster still answers, `drill rebuild 8
    --legacy-context <context>` puts it right for as long as the run's
    record stands: it carries the keys, restarts the controller, which
    reads them as it starts, and dispatches the chain again. Where it is
    gone, each value is had again as credentials.md §2.2 says of its
    class.

    The carry, with its option and that list, is a layer that goes with
    the legacy cluster: the decommission removes it once no value on
    `main` opens under a legacy key alone.

    Each refresh runs the stack's program (`refresh --run-program
    --skip-preview`), which hands the provider the kubeconfig copy on
    `main`. So the refresh opens the cluster with that copy, whatever
    the stack's last `up` recorded in its state, records it there, and
    drops every object the rebuilt cluster does not hold, a custom
    resource whose definition went with etcd among them. Before the
    first chain that is every one except those Talos makes, and **that
    is right in this step alone**, whose chain makes them again.
    **Without those two refreshes a plain `up` of either stack creates
    nothing**: a plain `up` diffs the program against the state, which
    still holds every object the old cluster held, and the chain's `up`
    takes no `--refresh` (framework/ci.md §3.2).

    The program needs what it needs in an `up`: the environment, which
    the drill sets, the outputs of the stacks it reads, and what it
    fetches, its charts and the definitions `k8s-base` takes from their
    releases among them. Where it fails, the drill refreshes that stack
    once more without it, which opens the cluster with the copy the state
    records: the one on `main` where the program came as far as its
    provider, and the last `up`'s otherwise. The drill says so, since the
    chain runs the same program next. A refresh stopped by a ^C is
    followed by no other, and stops the step; `drill rebuild` refreshes
    both stacks again.

    **Where neither copy opens the cluster**, the refresh fails at every
    object of the cluster with `failed to read resource state due to
    unreachable cluster`, beside a warning that names the reason,
    `configured Kubernetes cluster is unreachable`. The step stops there,
    with nothing dispatched and that stack's state holding every object
    it held. The copies on `main` are synced (§2.5, whose merge starts no
    run here, `deploy.yml` being disabled), the checkout is brought to
    `main`, and `drill rebuild` refreshes again. **The variable that error
    offers, `PULUMI_K8S_DELETE_UNREACHABLE`, is not set**: under it a
    refresh drops every object without reading the cluster, so where the
    cluster holds them the next `up` fails at objects that already
    exist.

    The chain starts by a dispatch, since `deploy.yml` takes
    `workflow_dispatch`, and no pull request precedes it. A dispatched
    run checks out `main`, so `Up k8s-base` and `Up apps` read the
    kubeconfig copies `main` holds, and those open the rebuilt cluster
    as well: step 5 issued the `Kubeconfig` again under the kept PKI and
    for the kept endpoint, and §2.5 names what ends a stale copy, its
    certificate's expiry, its authority's distrust and the endpoint's
    move, none of which a rebuild under the kept roots and endpoint
    brings. So this step syncs no copy and needs no pull request. The
    chain runs: `plan-physical` finds no diff, and `Up k8s-base` and
    `Up apps` are both stacks' first `up` on an empty cluster.

    **The chain deploys the commit `physical` was read at.** The
    dispatched run takes `main` as it stands then, so the drill reads
    which commit that is right ahead of the dispatch. Where `main` has
    moved since `physical` was last read, it reads `physical` again
    there, as step 6 does: one that plans no change goes on by itself,
    and one that plans any stops the step ahead of the enabling, and is
    settled as at step 6. The commit is read once more when the workflows
    are enabled, since a merge ahead of that starts no run of its own and
    would go out with the dispatched one, unread. Where `main` has moved
    by then, or cannot be read, the drill disables the workflows again
    and dispatches nothing. A merge that landed once they were enabled
    has a run of its own all the same, which the disabling does not end:
    `mise x -- gh run list --repo Aetf/kluster --workflow deploy.yml
    --event push` shows it. Once there is none, or it has ended, and the
    checkout is at `main`, `drill rebuild` goes on. A merge by hand that
    lands after the dispatch has its own run of the chain, as any has.
    One by `noop-automerge.yml` starts none, and goes out with the next.

    **Step 9: the controller serves the escrowed key, and the chain
    converges.** `drill rebuild 9` waits for the controller, holds the
    certificate it serves to the committed one, watches the dispatched
    chain to its end, runs `make-again`, and holds every store to its
    last copy.

    The wait is read by two conditions in order, each a condition and
    neither a time: the dispatched run exists, the one listed after step
    8's dispatch and not before; and the controller's Deployment is
    created and then `Available`. The run is read off the forge's list,
    for two minutes at most, before the controller is waited for, which
    would otherwise wait on a chain that is not running. The Deployment
    is the one `components/sealing` installs under
    `conventions.SEALING_CONTROLLER` in `conventions.SEALING_NAMESPACE`,
    where the certificate is fetched from, and both waits are watches
    with a bound, an hour for the creation and fifteen minutes for
    `Available`. A bound that elapses is read on the dispatched run,
    which the drill names, for where the chain stands.

    **The confirmation is that the controller serves the committed
    certificate.** It is read as soon as the controller is `Available`,
    so a cluster that lacks the key is found ahead of the workloads that
    wait on it. A fetch that fails is reported with its error, and the
    step runs again; nothing retries it on a timer. Another certificate
    stops the step, which names `credentials derived sealing-key
    restore`: that command puts the cluster right whatever it lacks, and
    `drill rebuild` then goes on from the reading it stopped at.

    **The dispatched chain is read to its end.** It has converged where
    the steps `Up k8s-base` and `Up apps` of its job `up-cluster` each did,
    in one attempt. `Up apps`
    waits for a workload for ten minutes and ends non-zero where the
    restore of its claim takes longer, with nothing to undo
    (cluster/storage.md §3.1), or where the recovery of its database
    does, since the application is made beside its database and is ready
    only once that answers. That end is the restore's or the recovery's,
    so the drill answers it by itself: it waits until each claim that run
    waited for is `Bound` and each database `Ready`, dispatches the chain
    again, and judges that run as it judged the one before. Only what
    that run waited for is waited for, since a claim whose workload it
    never came to has no pod to be bound by: the apply makes a few
    resources at a time (cluster/nodes.md §1.2) and starts none after a
    failure, which is also why more than one further run can be needed.

    **The wait is an hour at most, and a restore that failed ends it.**
    The drill reads the destination of each claim every two minutes, and
    stops where its last mover failed, with the mover's log. A mover
    that has not ended has no result, so one that still waits for room
    on its node is no failure (§12.2). An hour that runs out says
    nothing of the restore, which §12.2 reads as long or stuck, under
    "A claim that restores itself": the step run again reads the same
    run and waits again. After a failed mover, the step is run again
    once the claim is `Bound`, since the destination reads `Failed`
    until the next mover ends, and the step stops at that reading.

    The databases are waited for after the claims, for an hour of their
    own, and are read every two minutes. A recovery that gave up ends
    the wait, with the end of its log and the command that has it tried
    again: once that has run, the step run again waits for the recovery
    that follows. An hour that runs out says nothing of the recovery,
    which §3.8 reads as long or stuck, and the step run again waits for
    another.

    **An `Up apps` that failed on anything else is not passed over.**
    The drill reads what it failed on: each object `apps`'s state holds
    as made and not come up, with the provider's reasons. Each must have
    waited for a claim or for a database, and they must be as many as
    the failed resources the step's log counts, since an object the API
    refused leaves nothing in the state.

    -   One that waited for a claim is a workload the provider names an
        unbound claim for. The claim restores itself, and its
        `volume.kubernetes.io/selected-node` names a node, since a claim
        whose pod is refused or not placed names none and restores
        nothing.
    -   One that waited for a database is a workload whose pods read a
        Secret that the database's `Cluster` owns, or the Service in
        front of it, which the provider waits for as long as a pod
        behind it is not ready. The database does not answer yet, or came
        to answer only after the ten minutes had begun. And every
        container of the pods has run, but for those Kubernetes starts
        only once one that runs has ended: a pod that is not placed, or
        whose image is not pulled, waits for something else.

    A database whose recovery gave up is waited for by neither rule, and
    **a database accounts for one run**. The drill records each one it
    dispatches the chain for, and an object that waited for none but
    those is another failure, also where the step was stopped and run
    again in between. So an application that has a fault of its own
    beside its database's recovery, or that takes its database down, is
    found by the further run. The word `again` empties that record.

    **After any other failure, the drill says what it was and asks for
    `again`**, as it does for a failed `Up k8s-base`. A database whose
    recovery gave up is named with the end of its log and the command
    that has it tried again, which nothing else does: a recovery that
    started before its writer key was there to read ends so. The word is
    given once the cause is gone, and the drill then dispatches the chain
    and judges that run. No key, carry or refresh comes before it: the
    cluster holds the keys, and the states are what the last `up` left.
    Where a fix merged, its own run of the chain may still be under way,
    and the dispatched one queues behind it. Without the word the step
    stops, and run again it asks again.

    **`make-again --rebuilt` then runs, and the step goes on once it ends
    with nothing left** (§3.8). Every claim was made with the cluster, so
    one that came back empty is left also where a copy was taken of it
    since. Where something is left, the screen names each thing, §3.8's
    tables say what it means and what to do, and the drill asks. Each of
    these answers has `make-again` run again:

    -   **`again`**, once what it named is done. Where it has something to
        apply, it asks for a terminal, so that run is made in one of its
        own, by the command the question gives, and `again` reads the
        result.
    -   **`--keep <namespace>/<name>@<uid>`**, which keeps a database
        that stopped short of its archive as it is.
    -   **`--accept-empty <namespace>/<claim>@<uid>`**, which accepts that a
        claim starts empty, once §3.8 has no way left to bring its data
        back.
    -   **`--accept-unread <namespace>/<claim>@<uid>`**, for a claim whose
        restore `says nothing of the copy it restored`, once its
        application shows what the claim should hold, which may be
        nothing. No later run reads more of it.

    What is typed is copied from the screen, the argument or the whole
    `make-again` command, and several arguments go in one line. An answer
    that is not taken is named with what to type, and the question comes
    again at once. An empty line stops the step.

    The record holds what was accepted, so the step run again does not ask
    again. **An acceptance of a claim is for the making that its `uid`
    names, and so is a database's `--keep`**: one made again is asked about
    anew. The drill's summary names each accepted claim that still stands.

    Step 9's gate is then read on the rebuilt cluster: every node
    `Ready` and none reporting `DiskPressure`, no `kube-proxy`
    DaemonSet, and the homelab host's available memory, read from its
    `/proc/meminfo`, over `ssh` where the drill runs elsewhere, since
    the worker can hold all of its 64 GiB there: as its pods come to use
    it, and from its start once its domain carries the A380. That figure
    is for the record: one that is not read is named, and stops nothing.
    Both stores leave `Init`, and `metrics` reads the baseline's
    earliest sample and at least the baseline's rows. Once the history
    holds its two years, the store deletes its oldest samples as it
    runs, so a history that begins within a week of where its retention
    ends passes in place of both, and the bytes the store restored,
    below, are what holds it whole. After an actual loss `metrics`
    passes where its earliest sample is older than the start of step 0:
    the store then came back from a backup made before the run, where
    one that started without a restore holds the rebuilt cluster's own
    samples alone. Its rows are not judged.

    **A metrics store is waited for as long as its restore moves**,
    however long that is, and stops the step once nothing more of it has
    come in for half an hour. Each minute the drill reads how far the
    restore is, off the log of the store's `restore` container, and each
    quarter of an hour it prints that, with the time `vmrestore` takes
    the rest to be. A restore that starts again keeps every file it had
    finished, and is held to what it still lacked then. One that stands
    still is §6.2's step 7, and `drill rebuild` then waits again. A
    cluster that does not answer for that long is no reading, and the
    step is run again.

    **How long a restore takes is a size over a rate.** The size is what
    the store's last backup holds, which step 3 prints. After an actual
    loss it is read off the drill's lines on the restore, which name it.
    The rate is that of the node the store is placed on
    (cluster/storage.md §5). A control plane holds it to 0.8 MB a
    second, about 20 minutes for each GB. On the worker nothing caps it,
    and it was 12.6 MB a second on 2026-12-20, less than a minute and a
    half for each GB. The two stores restore side by side, so the longer
    of the two is the wait. The history's grows with every day it has
    kept, until it holds its two years.

    **Then the drill stops the peak recorder**, and imports what it
    recorded into the history store, which prints the lines written for
    each control plane (§8.5). The import refuses while vmagent still
    holds what it queued for the stores while they waited in `Init`, up
    to 1 GiB for each, so the drill first waits until that is sent, as
    long as the queue falls. Each quarter of an hour it prints what is
    left. A queue that falls no further for half an hour stops the step,
    which names what is left in it: vmagent's log says why (§6.4, step
    4), and `drill rebuild` then waits again. As with a restore, a
    vmagent that is not read for that long is no reading. The import is
    then made once, and one that fails stops the step.

    **Last, every store is held to its last copy**, which after an
    actual loss none has, so none is judged. It is read once the
    readings ahead of it are taken, and each store is named with what
    was read:

    -   a claim's restore names the snapshot it restored, and it is the
        last copy's. `No eligible snapshots found` fails for a claim
        that had a copy, and passes for one whose last copy found no
        file;
    -   a database's recovery followed the timeline its last copy was
        taken on, at least to the place in the WAL that was read once its
        last client had gone. The history of its new timeline names
        where it left the old one, so what the application has written
        since changes nothing in the reading;
    -   a metrics store's restore names as many bytes as its last backup
        did, both of them the size of the whole backup. Where the pod
        that restored is gone, its log is too, and the drill asks for the
        figure from the log store.

    **A store that came back short stops the step, unless the operator
    accepts it.** It is short where it lacks something of its last copy:
    a claim restored from another snapshot, or empty; a database whose
    recovery ended ahead of that place in the WAL, or left the timeline
    out; the recent metrics store, where it restored fewer bytes. The
    drill says what the store lacks and asks for `accept` and the
    store's name, as in `accept database ledger/db`. It asks only where
    no other reading stops the step, and otherwise names the short store
    with what it lacks, to be asked about at a later run. Any other
    answer stops the step, which asks again at the next run. A restore
    can be looked into between the two, since the reading is the same
    until the store is restored again.

    **An acceptance is of one store, for what it lacked then.** It
    covers a later reading of a store that came back from the same
    snapshot, the same backup or along the same timeline, a database no
    less far; one restored from anything else, or a database that came
    less far, is asked about anew. `run.json` holds what each accepted
    store lacks, and the drill's summary lists it. A database kept by
    `--keep` is asked about here too where its recovery ended ahead of
    what its last client wrote, since only this reading says by how
    much, and so is a claim accepted as empty whose last copy held files.

    **A claim taken by `--accept-unread` passes here too**, for as long as
    the making stands that it was given for, since nothing says which copy
    it came from. The summary names the last copy it was not compared with.
    One that nobody accepted, as one made again since, stops the step, and
    `drill rebuild 9` has `make-again` ask about it. Nothing else is
    accepted: a reading that is no reading is no shortfall, and a store
    that came back with what its last copy did not hold was not restored
    from it.

    **A short history is never accepted**, whether `metrics` does not
    pass or its store restored fewer bytes than the last backup.
    What is done depends on whether the store restored, which the logs of
    its first pod say: `restore-check` what it decided, and
    `restore` the bytes (§6.2 item 7 has the commands).

    -   **It started without restoring.** Its backup refuses it for as
        long as it holds fewer rows than the last run recorded, those past
        its retention aside, so the bucket's copy is as the last run left
        it. §6.2 item 6 restores the store from that copy, and `drill
        rebuild` reads it again. Where `restore-check` found no backup
        under the store's prefix, there is no copy to restore, and step 9 does not pass.
    -   **It restored, and is short.** It holds all that the bucket's
        copy did, another restore reads the same copy, and step 9 does
        not pass. What a later backup hid in the bucket stays stored for
        `BACKUP_VERSION_RETENTION_DAYS`, out of a restore's reach (§6.2
        item 7, "The clock").

    **A run left at a short store has not passed, and leaves nothing
    frozen.** The applications are back: the chain has converged,
    `make-again` has ended with nothing left, and step 9's gate has held.
    Whether the cluster serves them is among the pass readings.
    `deploy.yml` and `noop-automerge.yml` are enabled since step
    8, and the rebuilt cluster's backups run on the schedules the
    program declares, the history's refusing for as long as the store
    holds fewer rows than were recorded, those past its retention aside.
    The drill takes none of the pass readings below and prints no summary, so
    both are the operator's to make. Where `metrics` is what stopped it,
    the recording is not imported either, which `mise x uv -- uv run perf
    import .claude/drill/peaks` does.

    **While its record stands, no later rebuild starts from that
    checkout**: `drill rebuild` goes back to the reading that stopped
    it, and step 0 is refused. The drill has no command that ends such a
    run. Its record is deleted by hand, with `rm -r .claude/drill`, once
    the transcripts are on the issue that records the run and, where
    `metrics` stopped it, the recording is imported: `peaks` in that
    directory is its only copy.

    Then come the pass readings, which the drill takes once step 9 has
    passed, each store whole or accepted. Every application is back by
    then, so none of these readings holds one up.

    **Those of a cluster that serves come ahead of the previews.** They
    are the gate of credentials.md §4.1 stage 11, with every certificate
    read where that gate reads the primary zone's, and until they hold
    the applications that came back are not all reached:

    -   **The certificates**: every one from the `letsencrypt` issuer is
        `Ready`, one for each served zone among them, in whatever
        namespace it is. The drill waits a quarter of an hour at most,
        for all of them together. One that is not issued by then stops
        the run. Its `Order` says whether Let's Encrypt refused it for
        the limit (§14.1 item 4), and the DNS-01 token's reading below
        says where else to look.
    -   **The addresses**: the Service of each Gateway holds the
        addresses the Gateway asks for in its own spec, and no other.
    -   **The routes**: the gateway's kernel table routes the default and
        the media VIP of the `lan` pool to the worker, in each family,
        the IPv6 ones through its link-local, which the gateway's
        neighbor table resolves to the worker's MAC
        (physical/gateway-cutover.md §5). The drill reads them over
        `ssh`, as it reads `gateway-health`. Where that does not run
        from this host, the reading is owed at the end and stops
        nothing.

    That both metrics stores run is read already, at step 9.

    **The first run of each scheduled job is read last of what takes
    long**, for each job of `conventions.schedule.SCHEDULED_JOBS`. A run
    that is `Complete` is one of the rebuilt cluster's own, since no run
    of the old one is left:

    -   **A job that fires hourly is waited for**, all of them at once,
        for as long as a run may take to come and end: its period, the
        lateness its schedule allows and its deadline. The drill starts
        none of these, since the metrics stores' backups and the etcd
        snapshot write to the backup bucket. The log of the etcd
        snapshot's run names the object it uploaded under `etcd/`.
    -   **The etcd restore-verify, which is daily, is started by the
        drill** once the snapshot is there, for it to restore, unless
        its schedule has run it already. It reads the bucket and writes
        nothing outside the cluster.
    -   **Any other job is owed.** Today that is the state table's daily
        upkeep, whose run deletes rows of the state backend, so its own
        schedule starts it.

    A run that failed is named with its job's playbook and does not end
    the wait, since the next one may complete. A job with no complete
    run when the time is over stops the drill there, and `drill rebuild`
    waits again.

    **It passes when each of these holds:**

    1.  Step 5's `up` exits 0 behind the health gate, the worker's
        EPHEMERAL reads as step 5 says, and step 6's readings hold.
    2.  Step 7's readings hold, its comparison of the volume's `ids`
        with the baseline passing. After an actual loss the rebuilt
        node's `ids` hold alone.
    3.  Step 9's gate holds on the rebuilt cluster, whose controller
        serves the committed certificate; in the chain dispatched last,
        `Up k8s-base` and `Up apps` converged in one run; and no node
        reports `DiskPressure` through it.
    4.  **Nothing outside changed:**
        -   `gateway-health --state` is clean at step 0, after step 3
            and after step 9;
        -   `physical`'s refreshed preview is clean, the gateway, the
            overlay's members, routes, rules and DNS, and the backup
            buckets included, and `outside` equals the baseline;
        -   `dns`'s refreshed preview plans no change, the four outputs
            equal their baseline, and `anchors` reads what its baseline
            holds;
        -   the drill applied no plan with a step outside the scope,
            which step 5 holds: it passes only behind a plan inside the
            scope. The close names what each refused plan would have
            changed, for the operator to know that nobody applied one by
            hand. `outside` shows a change of a resource's inputs,
            outputs or protection. It does not show a replacement that
            left all three as they were, nor an update of the provider
            the dynamic resources are registered against, which it
            leaves out.
    5.  **The metrics history came back**: `metrics` reads the earliest
        sample its baseline holds, and no fewer rows, or a history that
        begins as far back as step 9 asks, and the history's
        backup job completes a run (§6.2), which the drill reads among
        the first runs above. `metrics` counts the rows only over a read
        that succeeded, so a failed read gives no reading at all rather
        than a count of zero, at step 0 as here. After an actual loss
        the earliest sample is older than the run, and the rows are not
        judged.
    6.  `deploy.yml` and `noop-automerge.yml` are enabled again.
    7.  **Every store came back from its last copy**, as step 9 reads
        it, or was accepted there by name; and `make-again` ended with
        nothing left to do. After an actual loss `make-again` alone is
        held, and the close names the rest as not judged. The peers of
        syncthing and matrix are then ahead of the copies, which §3.8
        answers.
    8.  **The cluster serves**: the certificates, the addresses, the
        routes and the first runs hold as above, and an `urgent` alert
        reaches the phone.

    The drill reads `DiskPressure` at step 9's gate and once more after
    the first runs, the history's backup among them. It closes with the
    summary, what was not judged after an actual loss, each claim
    accepted at step 9, what each accepted store lacks and what each
    refused plan would have changed among it, and then names what is
    still owed, which is the operator's to read: the alert on the phone,
    which nothing it reads can see; the first run of each job it left to
    its schedule; and `gateway-health` and the gateway's routes, where it
    could not read them.

    **What a failure leaves running.** Through step 2, the old cluster,
    whole, with its applications: steps 1 and 2 changed state alone. In
    step 3, until an instance has ended, the same cluster with its
    applications stopped. Through both, the answer `stand down` gives
    everything back, and the drill asks for it again at each stop. After
    an actual loss there is no control plane from the start, the worker
    keeps what it holds until step 5 resets it, and a stop offers to
    enable the workflows, in step 0 alone. A termination that stopped
    half way leaves the instances it did not reach, and step 3 again
    ends them. After step 3 and until step 5 passes, no control plane
    exists, the old worker idles until step 5 resets it, and the
    balancer answers nothing; the reserved IP is unassigned and the
    volume detached; the gateway, the overlay and the zones run as
    before, since nothing in them reads the cluster. Recovery is
    forward, with `drill rebuild`, which goes on inside the step that
    stopped.

    A create refused at step 5 leaves that instance missing, and its
    dependents, the day-1 chain among them, are not created, so nothing
    is bootstrapped; the launched nodes reboot on Talos's 70-minute
    timer. `drill rebuild` is run again, at intervals, until the
    instance launches, and the same way after a health gate that timed
    out. Where step 5 stopped on a worker that did not answer, it is run
    again once the worker does. Step 5 then replaces only what the
    failed run did not: a disk made since step 3 is protected again, as
    the program declares it, and stays. The image goes with the system
    disk, whose new one is made from the file the image fetches (§3.2).
    With nothing left to replace, the step is a plain preview, the scope
    check and a plain `up`. §3.2 covers a worker left half-built.

    From step 8 on, `deploy.yml` is enabled. A dispatched chain that
    fails leaves what its jobs applied, which the stacks' states record.
    It is fixed forward in a pull request, or the cause is outside the
    repository, and step 9 dispatches the chain again on the word. A
    chain that fails before `Up k8s-base` has installed the controller
    leaves step 9's wait to run to its bound, and the step runs again
    behind the next chain's run: the merge's own, or that of `drill
    rebuild 8` where nothing is merged. The DNS-01 token's certificate
    is read, not minted again: a token that does not work fails at the
    challenge, before anything reaches the certificate authority, and
    cert-manager goes on retrying by itself; `mise x -- kubectl describe
    challenge -A`, from the root of the checkout, says why. Any other
    failure is fixed forward in a pull request. A cluster that lost its
    etcd again needs step 8 from its start.

    **Not established, and read by the first run that meets it:**

    -   whether a targeted `destroy` of an instance refuses while a
        protected dependent stays outside the targets, or drops it; the
        termination of step 3 stands either way;
    -   whether step 5's reset of the old worker exits 0 inside its four
        minutes with no control plane up, and whether a control plane
        then lists one peer labeled `worker`;
    -   whether the programs of `k8s-base` and `apps` run to their end
        in step 8's refreshes, over an empty cluster. One that fails
        there after its provider is updated leaves the rest to the
        refresh without it;
    -   whether `dns`'s refreshed preview plans nothing while the cluster
        is lost, as step 0 expects after an actual loss.

-   **§3.6 Quorum lost, one member left.** Trigger: two of the three
    control planes are lost, so etcd has no quorum and the API server
    answers nothing, while the third still runs etcd on its own data:
    the rung of cluster/nodes.md §5 that loses two nodes. Gist: the
    survivor's data is taken off it, its etcd directory is wiped, and
    Talos bootstraps a one-member etcd from that file, which brings the
    API back on the survivor alone; the worker is restarted, and the lost
    nodes then return by §3.1 and join as members. The procedure is
    Talos's
    ([disaster recovery](https://docs.siderolabs.com/talos/v1.13/build-and-extend-talos/cluster-operations-and-maintenance/disaster-recovery)).
    What Talos does in it is read in its source at v1.13.9, which the
    links below name. A snapshot taken off the survivor holds
    everything the survivor had applied: at most the writes
    acknowledged in the last moment before the loss are missing, those
    the two lost members, a majority, had committed before the survivor
    applied them. Step 9 reads whether any is.

    **No step destroys etcd data newer than what the recovery keeps.**
    Steps 3 and 4 destroy etcd data: step 3 only on nodes whose status
    ranks below the survivor's at step 1, or that answer none, and step
    4 only once step 2's file is off the node, with what it holds
    recorded.

    Facts that shape it:

    -   **A member with no leader answers its status and not its member
        list.** Talos asks for the member list under etcd's
        require-leader option
        ([`v1alpha1_server.go` L1817–1842](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/internal/server/v1alpha1/v1alpha1_server.go#L1817-L1842)),
        which etcd refuses with `etcdserver: no leader` on a member that
        has none
        ([`interceptor.go` L67–71](https://github.com/etcd-io/etcd/blob/v3.6.12/server/etcdserver/api/v3rpc/interceptor.go#L67-L71),
        at v3.6.12, the etcd Talos v1.13.9 runs). Talos asks for the
        status and the snapshot without it
        ([`v1alpha1_server.go` L1956–1975](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/internal/server/v1alpha1/v1alpha1_server.go#L1956-L1975)),
        etcd counts a missing leader among the status's errors
        ([`maintenance.go` L286–288](https://github.com/etcd-io/etcd/blob/v3.6.12/server/etcdserver/api/v3rpc/maintenance.go#L286-L288)),
        and it streams a snapshot from its backend, which needs no
        leader
        ([`maintenance.go` L132–138](https://github.com/etcd-io/etcd/blob/v3.6.12/server/etcdserver/api/v3rpc/maintenance.go#L132-L138)).
        So `etcd status` is step 1's reading of a lost quorum, wherever
        it names no leader: a stuck member goes on naming its last
        (§2.7 step 1).
        `etcd snapshot` answers wherever `etcd status` does, and
        `etcd members` answers again only once step 6 has made a leader.
    -   **A member that started without a quorum serves no client.**
        etcd serves its clients only once it has published itself
        through raft, which takes a quorum
        ([`serve.go` L131–135](https://github.com/etcd-io/etcd/blob/v3.6.12/server/embed/serve.go#L131-L135),
        [`server.go` L1804–1833](https://github.com/etcd-io/etcd/blob/v3.6.12/server/etcdserver/server.go#L1804-L1833)).
        So where the survivor's etcd restarted after the loss, or the
        survivor rebooted with it, `service etcd` reads `Running` while
        no call to it is answered, the status and the snapshot among
        them: Talos's client waits for the connection to be served for as
        long as its own caller waits, and its five-second dial timeout
        ([`etcd.go` L55–62](https://github.com/siderolabs/talos/blob/v1.13.9/internal/pkg/etcd/etcd.go#L55-L62))
        ends no call. So the status is asked for by `ask`.
        Its data is still on disk, and step 2's copy of the database
        file is the way off the node.
    -   **The recovery is a restore into a one-member cluster.** Talos
        restores the snapshot with the node it runs on as the only
        member, and checks its hash unless told to skip it
        ([`etcd.go` L571–601](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/system/services/etcd.go#L571-L601)).
    -   **A wiped control plane that is up joins the survivor by itself.**
        Its etcd waits in its pre-start, adds itself as a learner through
        the control planes it finds, and is promoted once it runs
        ([`etcd.go` L205–211, L286–397](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/system/services/etcd.go#L205-L397)),
        so it is a voting member within seconds of step 6. A node to be
        given up, other than a survivor, is therefore terminated at step
        3, before anything is wiped: terminating a voter of a two-member
        etcd loses quorum again. The re-created nodes of step 8 join the
        same way, as §3.1 describes.
    -   **The bootstrap refuses a node whose etcd directory holds data**
        ([`v1alpha1_server.go` L439–472](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/internal/server/v1alpha1/v1alpha1_server.go#L439-L472)),
        which is why step 4 exists and why it comes after step 2. It
        waits on nothing else of etcd's: it takes a running `cri`
        service, a control plane, a clock in sync and that empty
        directory, then stops the etcd service whatever its state and
        starts it again in bootstrap mode
        ([`etcd.go` L682–717](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/system/services/etcd.go#L682-L717)).
    -   **The wipe takes more than etcd.** etcd's directory is on the
        `EPHEMERAL` partition, so step 4 costs each wiped node its images
        and its kubelet state, its pods' `emptyDir`s among it. What it
        leaves is every claim of `local`, whose
        pool is a partition of its own beside `EPHEMERAL`
        (cluster/storage.md §3.4); `STATE`, so the node boots configured;
        and a node volume (`conventions.NODE_VOLUMES`), which is a disk
        of its own. A lost node's claims of `local` are gone with its
        boot volume, and come back once step 8 has deleted its `Node`, as
        §3.1 says. The log store's is one of those that come back empty,
        since nothing copies it (§15.2).
    -   **`physical`'s state is not touched until step 8.** Its
        `Bootstrap` resource stays in state and is never run again,
        since a changed `node` only rewrites state (§3.1), so the hand
        bootstrap may run on any control plane, the one that resource
        names or another.
    -   **The worker can be ahead of the recovered etcd**, by the writes
        the survivor had not applied, or, where step 2 took the bucket's
        file, by up to an hour. No reading before step 9 tells whether it
        is, and step 9's shows only what a stack records. A client that is
        ahead shows no error (§3.7, "What stayed up restarts"). The
        control planes start anew with step 4's wipe or §3.1's create. The
        worker stayed up, so it is always restarted, which costs its
        applications some minutes: at step 6, or before step 8 where
        nobody can reach it at step 6.
    -   **The API is back at step 6.** The capacity hunt for the lost
        instances is step 8's, off the outage path, and a create the AD
        refuses is retried by the same `up`.

    **The setup** is the lost node's of §3.1, from the root of the
    checkout that holds `.credentials/`, its `kub`, `ocid` and `ask`
    lines included, with `ip_of` and `WORKER` from the same setup of
    physical/gateway-cutover.md §8.1. `<survivor>` is the name of the
    control plane chosen at step 1, `SV=$(ip_of <survivor>)` its
    address, and `F=~/.talos/kluster-etcd-recover.snapshot` the file
    the recovery starts from, kept beside the talosconfig.

    0.  **The deploy chain is held.**
        `mise x -- gh workflow disable deploy.yml --repo Aetf/kluster`,
        so that no merge runs the chain against a cluster that is being
        recovered. Step 9 enables it again. The hold stops no run already
        made, so those are read:

            mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status --jq 'length, (.[] | select(.status != "completed"))'

        It prints how many runs it read, then each one that is not over,
        and passes when nothing follows the count; a count of 0 is no
        reading. Each of them is over before step 3 begins: from there the
        machines an `up-physical` applies to are ended and wiped, §3.7
        runs `physical`, whose lock an `up` holds, and from step 6 on a
        run could wait on what it held of the lost state, or write into
        the recovered etcd. What each run is doing is read by the
        command of framework/ci.md §3.3, "What a run of the chain is
        doing", which prints `read` ahead of the jobs the run has going,
        and without `read` nothing was read. A run with neither
        `plan-physical` nor an `up-…` job among them applies nothing at
        that moment, and is cancelled by the command given there, with
        `--force`. That includes a run that waits at `up-physical`'s
        approval, which is not given. A run with `plan-physical` or an
        `up-…` job is let end while steps 1 and 2 are taken: each `Up`
        or `Apply state-only` step is bounded at two hours, and
        `up-cluster` runs `Up k8s-base` and then `Up apps`; the upgrade
        and the refresh ahead of the `Up` in `up-physical` are bounded at
        an hour and a quarter together. The next `up-…` job may begin
        behind it. Where the recovery cannot wait that long, it is
        cancelled:

        -   Inside `plan-physical` or `up-physical`, without `--force`:
            `mise x -- gh run cancel <databaseId> --repo Aetf/kluster`.
            No `up-…` job starts behind either, and the runner reports the
            job over only once it has ended the apply (`JobRunner.cs`
            L251–260 at runner v2.338.2).
        -   Inside a later `up-…` job, with `--force`, by framework/ci.md
            §3.3's command. Such a run may read as over while its runner
            still ends the apply, so its lock is cleared only after
            step 6.

        An `up` cancelled part way leaves its stack locked, with
        operations pending, and steps 0 to 3 of framework/ci.md §3.3 clear
        both, once the run is over and before a step here runs that stack;
        for a cluster stack, that is once step 6 has brought the API back.
        Its step 4 is not taken, since the chain stays held until step 9
        here. The first command is entered again until nothing follows the
        count.

        No `up`, `refresh`, `import` or `state` command runs from a
        workstation either, other than those of the steps here.

        A terminal UI or a `kubectl` watch (`-w`) left open on a
        workstation is closed, and opened again only after step 6: no
        step here restarts it, and one that stays open goes on showing
        the lost state with no error.
    1.  **This is the runbook.** Each reading passes before step 2.
        Each control plane is one of three, for `<node>` its name: lost,
        where
        `credentials derived oci-physical read "$(ocid oci:Core/instance:Instance kluster-<node>)"`
        reads `TERMINATED`, or where no instance of it exists because a
        §3.1 recovery is still hunting for its create; up and to be given
        up; or up and kept, a node that stays in the fleet but cannot
        bring quorum back, such as a re-created instance still joining.
        **A lost member that can come back with its data is brought back
        instead**: quorum returns by itself, nothing is wiped, and this
        runbook does not run. A member that hangs (§2.7 step 1) can,
        where a second control plane is up beside it, and §3's step 3
        reboots it first, each node once. So can two whose logs both end in
        `found data inconsistency with peers` and name the third, under
        `found different hash values from remote peer`. The third is then
        the one at fault, though it alone answers, and its reboot brings
        the two back, by reading 1 of §3.1's "A fault in what EPHEMERAL
        holds".

        **A member whose data is at fault is no survivor, whatever its
        index.** An `alarm:CORRUPT` under `ERRORS`, in any row, carries its
        ID, in decimal. Where one lost member is gone and the log of the
        other ends as above, that alarm alone tells the two that are left
        apart, since a member at fault names a healthy peer the same way:

        -   *It names the one that exited*: the one that runs is the
            survivor, and is not taken down.
        -   *It names the one that runs*: the one that exited is the
            survivor. The one that runs is rebooted, by
            `tal -n <its address> reboot`, the other's etcd starts while it
            is down, and step 2 takes the data by its copy of the database
            file.
        -   *No alarm carries the ID of either*: nothing is taken down or
            wiped, and whose data is kept is decided on the issue.

        Every other control plane whose etcd
        answers `ask -n "$(ip_of <node>)" etcd status`, given up or kept, is
        ranked by its row's `RAFT APPLIED INDEX`, the index of what a
        snapshot of it holds
        ([`maintenance.go` L265–266](https://github.com/etcd-io/etcd/blob/v3.6.12/server/etcdserver/api/v3rpc/maintenance.go#L265-L266)),
        and the survivor is the highest. A node to be given up that ranks
        highest is the survivor all the same: it is kept through this
        runbook and given up afterward by §3.1's deliberate
        replacement, once the cluster has three members. One whose status
        is ended by the bound of `ask` has no index to compare, and is the
        survivor only where no other answers. On the survivor,
        `tal -n "$SV" get machinetype` reads `controlplane`, and
        `tal -n "$SV" service etcd` reads `Running`. Then one of two
        readings: `ask -n "$SV" etcd status` answers with the survivor's
        row, its errors naming `etcdserver: no leader`, and
        `tal -n "$SV" etcd members` fails on the same error, since a
        member that lists the members has a leader and quorum is there; or
        `ask -n "$SV" etcd status` is ended by its bound, which is an etcd
        that started without a quorum and serves no client.
    2.  **The data comes off the survivor.**
        `(umask 077; tal -n "$SV" etcd snapshot "$F")` prints
        `snapshot info: hash …, revision …, total keys …, total size …`,
        and that line is recorded. `talosctl` writes the file at mode
        `0600` under a temporary name, checks that it ends in etcd's
        integrity trailer, and only then renames it to `$F`
        ([`etcd.go` L334–401](https://github.com/siderolabs/talos/blob/v1.13.9/cmd/talosctl/cmd/talos/etcd.go#L334-L401)),
        so a file at that path is whole. It holds all of etcd's data, the
        cluster's Secrets among it, and is readable by the operator
        alone. Where the bound ended step 1's status, the snapshot is not
        asked for, since it would not return, and Talos's copy of the
        database file is the path, which "might not be fully consistent":
        `(umask 077; cd ~/.talos && tal -n "$SV" cp /var/lib/etcd/member/snap/db .)`
        writes `~/.talos/db`, and `mv ~/.talos/db "$F"` puts it in the
        file's place, with `sha256sum "$F"` recorded in place of the
        line; step 6 then adds `--recover-skip-hash-check`. The newest
        snapshot in the backup bucket is the source left beside these
        two, and the only one that loses data, up to the hour since it
        was taken (cluster/storage.md §5). Step 2 of §3.7 writes it to
        `$F` with `etcd-snapshot fetch`, whose `snapshot info` line is
        the one recorded, and the steps here go on from that file.
    3.  **Each node to be given up, the survivor aside, is terminated**,
        by §3.1's termination step at a count of one, its `TERMINATED`
        readings included, its `etcd status` reading left out, and on the
        dedicated VIP's node its reading of the reserved address and the
        volume. Its etcd data
        goes with its boot volume, which step 1's ranking allows, and it
        is a lost node from here on.
    4.  **The etcd data of the survivor and of each kept node is
        wiped**, once step 2's file has a second copy, as private as the
        first, on another disk: from here that file is the cluster.
        Immediately before the reset, `ask -n <address> etcd status` is
        taken again of the survivor and of each kept node, and none
        answers with a leader: each reads `etcdserver: no leader` or is
        ended by its bound, and on the survivor `service etcd` still reads
        `Running`. A lost member that came back since makes a serving etcd
        answer with a leader, and so does a recovery that has already
        passed step 6. Either way nothing is wiped: the first is the case
        step 1 sends out of this runbook, and the second goes on from the
        step after the last one that passed. The bound cannot tell an etcd
        that is still publishing itself after a quorum returned from one
        that has none, and the stop on `Running` below is what catches
        that case. Then the survivor and each kept node are reset, one at
        a time:

            for n in <survivor> <each kept node>; do
                N=$(ip_of "$n"); B=$(ask -n "$N" read /proc/sys/kernel/random/boot_id); echo "$n ${B:-unread}"
                [ -n "$B" ] && tal -n "$N" reset --graceful=false --reboot --system-labels-to-wipe=EPHEMERAL --wait=false || { echo "$n: not reset"; break; }
                SECONDS=0
                until
                    b=$(ask -n "$N" read /proc/sys/kernel/random/boot_id); e=$(ask -n "$N" service etcd | awk '$1 == "STATE" {print $2}')
                    [ "$(ask -n "$N" dmesg | grep -c 'etcd is waiting to join the cluster')" -ge 2 ] || e=${e/Preparing/Preparing but not waiting yet}
                    echo "$n ${SECONDS}s: boot ${b:-unread}, not $B; etcd ${e:-unread}, for Preparing or Failed"
                    [ -n "$b" ] && [ "$b" != "$B" ] && grep -qxE 'Preparing|Failed|Running' <<<"$e"
                do [ "$SECONDS" -lt 1800 ] || { echo "$n: not back within 30 minutes"; break 2; }; sleep 10; done
                [ "$e" != Running ] || { echo "$n: etcd runs on the new boot, so the recovery stops"; break; }
            done

        A graceful reset leaves etcd first, which needs the quorum that
        is gone, and the wipe names `EPHEMERAL` alone, so `STATE` and the
        machine configuration stay. Each node is seen back before the
        next is reset, because what keeps one from coming back can keep
        them all. The nodes not reset yet are then the machines the
        recovery goes on with, where one to be re-created waits on A1
        capacity (§3.1). To look at the first before the rest go, the
        `for` is entered with its name alone, and then with the others.

        A node is back on a new boot whose `service etcd` reads
        `Preparing`, etcd waiting in its pre-start to join a member or
        be bootstrapped, or `Failed`, where the 30-minute join window of
        its boot has run out (declarative/physical.md §6). The state
        counts only on the new boot, since an etcd that was still
        joining reads the same before its reset. The `Node` objects are
        not read here, since the API server comes back at step 6. A read
        that fails shows as `unread` and counts as not back.

        `Preparing` counts once the node has logged twice that
        `etcd is waiting to join the cluster`, and until then the pass
        prints `Preparing but not waiting yet`. Every boot's etcd is
        `Preparing` while its image is pulled, before Talos looks at the
        data directory, so the state alone also fits a node that was not
        wiped. Talos logs the line only where the directory is empty, at
        the first attempt to join and again at the first attempt more
        than 30 seconds later
        ([`etcd.go` L328–356](https://github.com/siderolabs/talos/blob/v1.13.9/internal/app/machined/pkg/system/services/etcd.go#L328-L356)).
        One line is also what a node logs that then joins a live member;
        two are half a minute of attempts that joined none.

        The `for` ends by itself at the first node that goes wrong,
        whose name and reason are its last line, and resets none after
        it:

        -   `not reset`: its boot id was not read, or `talosctl` printed
            why the reset was refused. With that settled, the `for` is
            entered again for this node and those after it.
        -   `not back within 30 minutes`, counted for each node: the
            cause is found before another node is reset. One that still
            answers with its old boot never rebooted, and
            `tal -n "$N" dmesg` says where its reset stopped.
        -   `etcd runs on the new boot`: its etcd was not wiped, or has
            joined a live member. Nothing more is reset, and nothing is
            bootstrapped.
    5.  **Every control plane that is up waits**, read once more just
        before the bootstrap, when step 4 has gone through all of them:

            for n in <survivor> <each kept node>; do
                e=$(ask -n "$(ip_of "$n")" service etcd | awk '$1 == "STATE" {print $2}'); echo "$n etcd ${e:-unread}"
            done

        Each reads `Preparing` or `Failed`, and the bootstrap takes
        either. **None reads `Running`**: a bootstrap beside a live
        member makes a second cluster, so that answer stops the
        recovery. Any other, `unread` among them, is read again until it
        is one of these.
    6.  **etcd is bootstrapped from the file.**
        `tal -n "$SV" bootstrap --recover-from="$F"` prints
        `recovering from snapshot "<file>": hash …, revision …, total keys …, total size …`,
        and `tal -n "$SV" dmesg | grep 'recovering etcd from snapshot'`
        prints the same four values from the node. Those values are step
        2's line; on the database copy, `sha256sum "$F"` is still the
        one recorded. Then `tal -n "$SV" service etcd` reads `Running`,
        `tal -n "$SV" etcd members` lists the survivor and, once each has
        joined, each kept node, `kub get nodes` answers, and
        `kub get secrets -A` reads, which says the API server's
        encryption key opens the Secrets the snapshot holds. A kept node
        whose etcd service reads `Failed` joins after
        `tal -n "$(ip_of <node>)" reboot`.

        Then the worker is restarted, once `kub get secrets -A` has read
        and without waiting for a kept node to join:

            B=$(ask -n "$WORKER" read /proc/sys/kernel/random/boot_id); echo "${B:-unread}"
            [ -n "$B" ] && tal -n "$WORKER" reboot --wait=false || { echo 'worker: not restarted'; B=; }

        The first line prints the id of the boot the restart ends, and the
        second nothing once the node has taken the request. The wait is on
        the node:

            SECONDS=0
            until
                b=$(ask -n "$WORKER" read /proc/sys/kernel/random/boot_id)
                n=$(kub --request-timeout=20s get node worker -o jsonpath='{.status.nodeInfo.bootID}')
                r=$(kub --request-timeout=20s get node worker -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')
                echo "${SECONDS}s: machine ${b:-unread}, not ${B:?the worker was not restarted}; node ${n:-unread}, for the machine's; Ready ${r:-unread}, for True"
                [ -n "$b" ] && [ "$b" != "$B" ] && [ "$n" = "$b" ] && [ "$r" = True ]
            do [ "$SECONDS" -lt 1800 ] || { echo 'not back within 30 minutes'; break; }; sleep 10; done

        It ends by itself at the first pass whose machine reads an id
        other than `$B`, whose node reads that same id, and whose `Ready`
        reads `True`. The first says that every process of the old boot is
        gone. The second says that the kubelet of the new boot has
        written to the recovered etcd. Each counts only beside the other:
        until that write the `Node` is the snapshot's word, which can name
        the boot the worker was still on, or one before it, and read
        `Ready` with either. A read that fails shows as `unread` and
        counts as not met.

        -   `worker: not restarted`: the first line read `unread`, or
            `talosctl` printed why the reboot was refused. The wait then
            refuses to run. With a refusal settled, the lines are entered
            again. A worker that does not answer is read by steps 4 and 5
            of `NodeNotReady` (§3), and one that is up but out of reach is
            restarted by the `virsh … reset` there. A worker that answers
            again without a reset, its link back or its domain no longer
            `paused`, is still on its old boot, and the two lines are
            entered again. `B=host` stands for an id nobody read, and is
            set only once the host has printed
            `Domain 'kluster-worker' was reset`, or has started a domain
            that was `shut off`. The wait then shows that the worker is
            back, and the host's line that it restarted.
        -   `not back within 30 minutes`: the last pass says where it
            stopped. Where the machine still reads `$B`, it did not
            reboot: `tal -n "$WORKER" dmesg` says why, the reset at the
            host is what is left, and nothing goes on before it has
            rebooted. Where the machine reads `unread`, it is read by
            steps 4 and 5 of `NodeNotReady` (§3), and until a new id has
            been read, or the host has reset or started it, it counts as
            the old boot, and the wait is entered again, on the same `$B`,
            unless the next case holds. On a new id the old boot's clients
            are gone, and the recovery goes on while the worker is read by
            `NodeNotReady` (§3); step 8's health gate waits for it.
        -   **Nobody can reach the worker**: in either case above, it does
            not answer and neither does the homelab host, such as with the
            home site's uplink or its power gone. Five minutes or more
            after `kub get secrets -A` first read,

                kub --request-timeout=20s get node worker -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}{"\n"}'

            says whether the worker reaches the API server. Before that it
            can still print the snapshot's word: the controller manager
            writes `Unknown` once it has heard nothing from a node for
            50 seconds
            ([`node_lifecycle_controller.go` L921–955](https://github.com/kubernetes/kubernetes/blob/v1.36.3/pkg/controller/nodelifecycle/node_lifecycle_controller.go#L921-L955)).
            On `Unknown` it does not, and step 7 is taken without it. Its
            restart and the wait are then owed. This is left running from
            here on, in a second shell that holds the setup, and ends once
            the worker answers:

                until [ -n "$(ask -n "$WORKER" read /proc/sys/kernel/random/boot_id)" ]; do sleep 10; done

            Both blocks are entered as soon as it ends, or the host
            answers, whatever brought the worker back, and judged as above
            before step 8. That step waits for the host in any case (§3.1,
            "No control plane is created while the home site is away"). On
            `True` or `False` the worker reaches the API server and can be
            at work on the lost state, so nothing goes on before it has
            restarted. A line with no status is no reading, and is taken
            again.
    7.  **The bucket takes the recovered state**, while the cluster runs
        on fewer than three members. With
        `J=etcd-snapshot-manual-$(date -u +%Y%m%d%H%M)`,
        `kub -n etcd-backup create job --from=cronjob/etcd-snapshot "$J"`
        runs the snapshot job once;
        `kub -n etcd-backup wait --for=condition=complete "job/$J" --timeout=15m`
        reads `condition met`, and `kub -n etcd-backup logs "job/$J"`
        holds the line
        `Uploading <file> to bucket aetf-kluster-backup with key etcd/<file>`
        that §7.1 confirms a run by.
    8.  **The lost nodes come back** by §3.1's lost-node recovery, from
        its `read` line on and with the peak recorder around it, for the
        nodes whose instances read `TERMINATED` at step 1 or step 3, in
        one refresh: the `read` and the `kub delete node` once for each.
        For one node the block is §3.1's as it stands. For two, `<node>`
        in the pattern of `T` is written as a group of the two names,
        `(cp2|cp3)`, in both of its places, and the refresh's count is
        `$((2 * (1 + S)))`, or `$((4 + 2 * S))` where one of them is the
        dedicated VIP's node, whose pattern gains what §3.1 adds there. A
        node whose instance a §3.1 recovery already dropped from state
        takes no refresh, and the same `up` creates it. The chain that
        §3.1 dispatches after the `up` waits for step 9. The `up` ends on
        the health gate, and with the setup taken again from the new
        outputs, `tal -n "$CPS" etcd members` lists one member per
        control plane, none a learner.

        While the home site is away this step waits for it (§3.1), with
        the survivor, and any node that was kept, as the only control
        planes. Where the survivor is alone, its loss is §3.7, back to the
        newest snapshot in the bucket.
    9.  **The stacks agree with the cluster.**
        `mise x uv -- uv run ci-stack physical preview --expect-no-changes`
        passes. `mise x uv -- uv run ci-stack k8s-base preview --refresh --run-program --diff`,
        and the same for `apps`, plan the addresses §3.1 names for a
        re-created node, the `internet` pool's blocks and the Gateways'
        addresses in `k8s-base` and the addresses of the Services the
        balancer fronts in `apps`, and anything else they plan is read
        before the chain is enabled. An object a stack records and the
        cluster lacks is one of the writes the survivor had not applied;
        the chain's `up` writes it again. Then
        `mise x -- gh workflow enable deploy.yml --repo Aetf/kluster`,
        and `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`
        dispatches the chain, which applies those addresses as §3.1's
        does, and §3.1's closing readings pass for each re-created node.

-   **§3.7 No member left, restored from the bucket.** Trigger: every
    control plane's etcd is lost while the account survives, so §3.6
    has no survivor to start from: the instances are gone, or they are
    up and none of them holds etcd data that §3.6's step 2 takes off
    it. Gist: the newest snapshot comes out of the backup bucket by
    `etcd-snapshot fetch`, which checks it and prints its revision;
    every control plane comes up with an empty etcd directory, by a
    wipe where its instance is up and by `ci-stack physical up` where it is gone;
    and Talos bootstraps a one-member etcd from that file on one of
    them; the worker is restarted, and the others join. The procedure is
    §3.6's, Talos's
    `bootstrap --recover-from` at v1.13.9, with the file taken out of
    the bucket rather than off a survivor, so the writes since the
    snapshot are lost, up to the hour the snapshot job's period allows
    (cluster/storage.md §5). Where no snapshot restores, §3.5 is the
    recovery, as `drill rebuild --loss`, and this runbook has destroyed
    nothing §3.5 keeps. That run reads the loss off the instances the
    state records. So once step 1 has read every control plane as lost,
    one that is up is terminated first, and one that a refresh has
    dropped from the state is made again by step 3's `up` and then
    terminated as well.

    **How it relates to §3.5.** §3.5 is the recovery that starts from an
    empty etcd; this one is §3.5's case with a snapshot put in its place.

    | | This runbook | §3.5 |
    | --- | --- | --- |
    | The day-1 chain | stays in state, so the `Bootstrap` is not run again | taken out of state and created again, which bootstraps an empty etcd |
    | The worker | kept, with its system disk, and rebooted | replaced |
    | The sealing key, and every object | kept, as of the snapshot | lost, and declared again by both stacks |
    | Applies | wherever a snapshot in the bucket restores | where none does |

    **No step destroys etcd data before the file is whole and kept
    twice.** Step 3 wipes and re-creates the control planes only once
    step 2's file has passed `fetch`'s checks and has a second copy.

    Facts that shape it:

    -   **The revision is read out of the file.** A `talos-backup`
        object carries the snapshot and nothing beside it, so the bucket
        records no revision (cluster/storage.md §5). `etcd-snapshot
        fetch` reads it off the decrypted file with `etcdutl snapshot
        status`, from the `etcd` pin of `mise.toml`, whose minor is the
        cluster's or a later one, and prints the values that
        `talosctl bootstrap --recover-from` prints for the file it is
        handed, in that command's form, so step 5 compares two lines.
    -   **`fetch` checks what Talos checks.** Before it writes the file it
        restores it into a scratch directory with `etcdutl`, which
        refuses a snapshot whose sha256 trailer does not match the bytes
        before it, and Talos's restore checks the same trailer (§3.6,
        "The recovery is a restore into a one-member cluster"). So the
        bootstrap accepts any file `fetch` wrote, and step 5 never takes
        `--recover-skip-hash-check`. A run that refuses writes no
        file.
    -   **A snapshot the bucket hides is still fetched.** The bucket hides
        a snapshot 14 days after its upload and keeps it 30 days more
        (cluster/storage.md §4). Where no current file is a snapshot
        of the name asked for, `fetch` lists every version under the
        prefix and downloads the newest snapshot by its version's id,
        and its line says `a version the bucket hides`.
    -   **The bootstrap needs every control plane's etcd directory empty,
        and none of them running.** The bootstrap refuses a node whose
        etcd directory holds data, and a bootstrap beside a live member
        makes a second cluster (§3.6). Once the bootstrapped node serves,
        the others join as §3.6's kept nodes do, each "once control plane
        endpoint is up"
        ([disaster recovery](https://docs.siderolabs.com/talos/v1.13/build-and-extend-talos/cluster-operations-and-maintenance/disaster-recovery)).
    -   **`physical`'s day-1 chain stays in state.** Its `Bootstrap`
        resource is never run again, since a changed `node` only
        rewrites state (§3.1), so the hand bootstrap may run on any
        control plane, and §3.5's steps 1 and 2 are not run: step 1
        takes the chain out of state, and an `up` after it bootstraps an
        empty etcd. Where a run of §3.5 has taken it out, the state that
        run kept is imported before step 3 (§3.5, "The point of no
        return"). Where a control plane is re-created, step 3's `up`
        ends failing at its health gate, because no etcd exists yet.
        That failure is expected there, and step 8's `up` is the same
        run repeated. Step 3's has made every step by the time it fails
        and has written none of the stack's outputs, so
        `node_private_ips` holds Pulumi's unknown sentinel for each
        re-created node until step 8.
    -   **The cluster comes back behind both cluster stacks.** Every
        object written after the snapshot is in the state of `k8s-base`
        or `apps` and not in the cluster, so both states are refreshed
        before the chain runs again (step 10): the chain's `up` takes no
        `--refresh` (framework/ci.md §3.2). The sealing keys come back
        with the snapshot, so every ciphertext in the stack files sealed
        under a key the snapshot holds opens again, and no sealing
        sitting runs. The snapshot job's Secrets
        come back too, the writer key's and the talosconfig Talos wrote
        for its `ServiceAccount`, whose certificate Talos renews by itself
        (`components.backup.etcd`).
    -   **An object deleted after the snapshot comes back as an orphan.**
        Where an apply between the snapshot's stamp and the loss deleted
        an object, or replaced one under a new name, the restore brings
        the old object back, and no stack's state records it any longer.
        A refresh reads only what a state holds, and a preview plans only
        that, so neither shows it, and it runs on. The runs of
        `deploy.yml` since the stamp are what name such objects (step
        10).
    -   **What stayed up restarts.** The restored etcd counts on from the
        snapshot's revision, so a client that stayed up holds a revision
        the store has not reached, and nothing tells it so. The API server
        accepts its watch and drops every event up to that revision
        ([`cache_watcher.go` L535–540](https://github.com/kubernetes/kubernetes/blob/v1.36.8/staging/src/k8s.io/apiserver/pkg/storage/cacher/cache_watcher.go#L535-L540),
        at v1.36.8). Once the store has
        passed it the watch delivers what comes after, with no word of
        what it left out, so an object stays as the client held it until
        it next changes. A client whose connection was refused takes its
        watch up again and does not list
        ([`reflector.go` L1193–1204](https://github.com/kubernetes/kubernetes/blob/v1.36.8/staging/src/k8s.io/client-go/tools/cache/reflector.go#L1193-L1204)),
        so only a new process is sure to repair it. An update it makes
        from its old copy is refused with a conflict, unless the object's
        revision has come round to the same number, and then the old copy
        overwrites the restored one. Kubernetes "recommends restarting
        Kubernetes components (`kube-scheduler`,
        `kube-controller-manager`, `kubelet`) to ensure that they don't
        rely on some stale data"
        ([operating etcd](https://kubernetes.io/docs/tasks/administer-cluster/configure-upgrade-etcd/#restoring-an-etcd-cluster)).
        A client keeps its revision in memory, so what ends the process
        ends the stale view:
        -   *On the control planes*, the API server, the controller
            manager, the scheduler, the kubelet, Talos's controllers,
            Cilium's agent and every other pod start anew with step 3's
            wipe or create, so no process that held the lost state is
            left when the restored etcd first serves.
        -   *On the worker*, which stayed up, the kubelet, Talos's
            controllers, Cilium's agent and every other pod, operators and
            metrics agents among them, start anew with step 6's reboot.
            One that holds a leader lease exits by itself when it cannot
            renew it; the others go on with the lost state until then.
        -   *Outside the nodes*, a client needs the kubeconfig, whose
            copies credentials.md §3 names. A run of the deploy chain, or
            an `up` from a workstation, holds a revision for as long as it
            runs, and a terminal UI or a `kubectl` watch on a workstation
            for as long as it is open. No step restarts any of them, so
            step 0 sees that all are over.
            `perf`, `drill` and a preview hold none past one `kubectl`
            command or one read.
        -   *Pulumi's state* records the revision of each object it
            holds, and nothing compares it: the provider removes it before
            its diff
            ([`provider.go` L1525–1530](https://github.com/pulumi/pulumi-kubernetes/blob/v4.35.2/provider/pkg/provider/provider.go#L1525-L1530)).
            What is stale there is the list of objects, which step 10
            refreshes.

    **The setup** is §3.6's: the lost node's of §3.1, from the root of
    the checkout that holds `.credentials/`, its `kub`, `ocid` and `ask`
    lines included, with `ip_of`, `CPS` and `WORKER` from the same setup of
    physical/gateway-cutover.md §8.1, and
    `F=~/.talos/kluster-etcd-recover.snapshot`. `<boot>` is the control
    plane chosen at step 5, and `BT=$(ip_of <boot>)` its address. A
    control plane re-created at step 3 has a new address, which the
    stack's outputs do not hold until step 8. These two lines, run where
    step 3 says, read each address off the instance in the state:

        ip_of() { mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --arg n "kluster-$1" '.deployment.resources[] | select(.type == "oci:Core/instance:Instance" and .outputs.displayName == $n) | .outputs.privateIp'; }
        CPS=$(for n in cp1 cp2 cp3; do ip_of "$n"; done | paste -sd,)

    0.  **The deploy chain is held.**
        `mise x -- gh workflow disable deploy.yml --repo Aetf/kluster`,
        so that no merge runs the chain against a cluster that is being
        recovered. Step 10 enables it again. The runs already
        made are read by the commands of §3.6's step 0 and judged as
        there: nothing follows the count when step 3 begins, and no `up`,
        `refresh`, `import` or `state` command runs from a workstation,
        other than those of the steps here. A terminal UI or a `kubectl`
        watch left open on a workstation is closed as there, until step 6
        has passed.
    1.  **This is the runbook.** Each control plane is lost, where
        `credentials derived oci-physical read "$(ocid oci:Core/instance:Instance kluster-<node>)"`
        reads `TERMINATED` or no instance of it exists, or up with its
        etcd data gone, where neither
        `ask -n "$(ip_of <node>)" etcd status` answers nor §3.6's step 2
        copy of its database file is to be had, such as a node whose
        `EPHEMERAL` was wiped. **A control plane that answers either is
        §3.6's survivor, and §3.6 runs instead**: it loses at most the
        last moment before the loss, where this runbook loses up to an
        hour.
    2.  **The snapshot comes out of the bucket.**
        `(umask 077; mise x uv -- uv run etcd-snapshot fetch --output "$F")`
        reads the snapshots' read-only key, `etcd-reader`, out of
        `physical`'s state, under `physical`'s passphrase from its
        workstation slot, and opens the snapshot with the escrowed backup
        generations, asking for the kit's master password;
        `--identity-file` names a file of identities in their place. It
        prints
        `fetched etcd/kluster-<stamp>.snap.age, uploaded <time>, to <file>`
        and `snapshot info: hash …, revision …, total keys …, total size …`,
        and both lines are recorded. `--output` is required, and a file
        in a directory inside a `jj` or git working copy is refused, since
        the decrypted snapshot holds every Secret and a working copy is
        where version control would record it. The stamp says how much is lost: where
        even the newest snapshot is older than an hour and a half, the
        snapshot job's `max_age`, the schedule had stopped (§7.1), and
        the loss runs back to that stamp. A fetch refused for the hash, or
        refused at `age --decrypt` where earlier snapshots open, is a
        damaged object, and the snapshot before it is fetched by the start
        of its name, which takes the newest of that hour:
        `(umask 077; mise x uv -- uv run etcd-snapshot fetch etcd/kluster-<YYYY-MM-DDTHH> --output "$F")`.
    3.  **Every control plane gets an empty etcd directory**, once step
        2's file has a second copy, as private as the first, on another
        disk: from here that file is the cluster.
        -   The control planes that are up are reset by the lines of
            §3.6's step 4, with their names in the `for`: one at a time,
            for its reasons, and under its stops.
        -   The control planes that are lost come back by §3.1's
            lost-node recovery, its `read` line, its refresh and its
            `up`, with the peak recorder around them, in one refresh,
            its pattern and count written for them as §3.6's step 8
            writes them for two nodes: `$((n * (1 + S)))` for `n` nodes,
            two more where one of them is the dedicated VIP's node. Its
            `kub delete node` cannot run, with no API to answer it, so
            the Node object of each such node comes back with the
            snapshot, under the name the new machine registers with. The
            `up` creates them and ends failing at the Talos health gate,
            which is this step's expected end, and the chain §3.1
            dispatches after it waits for step 10. Where OCI refuses a
            create for capacity, the same `up` is run again until each
            node is there (§3.1): the refresh has dropped them from the
            state, and §3.5's run after a loss cannot start before that.
            `ip_of` and `CPS` are then set again by the setup's two
            lines.

            While the home site is away none of them comes back (§3.1).
            Where no control plane is up, the recovery stays here until
            the site is back. Until then the front door from the internet
            is down, and the cluster has no API, so nothing is scheduled,
            changed or backed up. At home, what already runs on the worker
            goes on while it has power.
    4.  **Every control plane waits**, read by the lines of §3.6's step
        5 with `cp1 cp2 cp3` in the `for`, the re-created ones included,
        when step 3 has gone through all of them. Each reads `Preparing`
        or `Failed`, and none `Running`, as there.
    5.  **etcd is bootstrapped from the file**, on one control plane,
        `<boot>`. `tal -n "$BT" bootstrap --recover-from="$F"` prints
        `recovering from snapshot "<file>": hash …, revision …, total keys …, total size …`,
        and `tal -n "$BT" dmesg | grep 'recovering etcd from snapshot'`
        prints the same four values from the node. Those values are step
        2's `snapshot info` line, the revision first among them: the
        cluster starts from the snapshot `fetch` read. Then
        `tal -n "$BT" service etcd` reads `Running`, `kub get nodes`
        answers, `kub get secrets -A` reads, which says the API server's
        encryption key opens the Secrets the snapshot holds, and
        `kub get --raw '/api/v1/namespaces?limit=1' | mise x -- jq -r .metadata.resourceVersion`
        reads a revision no lower than step 2's, since the restored etcd
        counts on from the snapshot's.
    6.  **The worker restarts**, by the two blocks that end §3.6's step
        6, its restart and its wait, as soon as step 5's readings pass. It
        does not wait for the others to join: a one-member etcd has its
        quorum, and until the reboot the worker's clients act on the lost
        state against the restored one. Nor does it come before the
        bootstrap: the worker's applications go on while the API is away,
        and would be down for nothing where the file does not restore. The
        wait passes, and is judged where it does not, as there: a machine
        on a new boot lets step 7 begin, and so does a worker that nobody
        can reach and whose `Ready` reads `Unknown`, its restart and its
        wait owed as there, before step 8; any other reading does not.
    7.  **The others join.** `tal -n "$CPS" etcd members` lists every
        control plane, none a learner, once each has joined; one whose
        etcd service reads `Failed` joins after
        `tal -n "$(ip_of <node>)" reboot`. Then every node reads `Ready`
        in `kub get nodes`, the worker among them unless its restart is
        still owed.
    8.  **`physical` converges.** Where step 3 re-created a control plane,
        `mise x uv -- uv run ci-stack physical up` again, which passes the
        health gate and writes the outputs, and the setup is taken again from them. Then
        `mise x uv -- uv run ci-stack physical preview --expect-no-changes`
        passes. Where the worker's restart is still owed, step 9 is taken
        first, and this step once step 6 has passed: its runs open a
        session to the homelab host's libvirt, and their health gate reads
        the worker.
    9.  **The bucket takes the restored state.** §3.6's step 7: the
        snapshot job run once, read to `Complete`, and its log holding
        the upload line §7.1 confirms a run by.
    10. **The stacks agree with the cluster.**
        `mise x uv -- uv run ci-stack k8s-base refresh` and the same for
        `apps`, each confirmed at `pulumi`'s prompt, drop what the
        cluster lacks, which is what was written after the snapshot and
        no more. One that fails as unreachable is run again with
        `--run-program`, which opens the cluster with the kubeconfig copy
        on `main`, and the variable its error offers is not set (§3.5,
        step 8). Then
        `mise x uv -- uv run ci-stack k8s-base preview --diff`, and the
        same for `apps`, plan the objects written after the snapshot,
        and, where step 3 re-created a control plane, the addresses §3.1
        names for a re-created node; anything else they plan is read
        before the chain is enabled. Then
        `mise x -- gh workflow enable deploy.yml --repo Aetf/kluster`,
        and `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`
        dispatches the chain, whose `Up k8s-base` and `Up apps` write
        those objects again. Then the orphans:
        `mise x -- gh run list --workflow deploy.yml --repo Aetf/kluster`
        lists the runs that finished after step 2's stamp, the one just
        dispatched aside. Where there are none, nothing is orphaned. Where
        there are some, each delete and each replacement in their `up`
        logs names an object the restore brought back, which is removed by
        hand with `kub delete`. Last, §3.1's closing readings pass for each
        node step 3 re-created.

    **Not established, and read by the first run that meets it:**

    -   the runbook whole, by the entry that keeps the instances: the
        etcd drill's part B wipes every control plane's `EPHEMERAL` in
        one command and runs it from there, with a marker written before
        the snapshot and one after it (`kluster-ops#792`);
    -   the worker's restart against a one-member etcd, here and in
        §3.6: that it comes back `Ready` while the other control planes
        are still away, and that the boot id in the `Node` is then the
        machine's;
    -   step 3's re-creation of every control plane at once: whether its
        `up`, which keeps the day-1 chain in state, fails only at the
        health gate; and whether a re-created node's kubelet takes over
        the Node object the snapshot restored under its name, cordon and
        status included, which §3.1 deletes before its create. The
        closing reading of step 10, that the node is `Ready` and not
        cordoned, settles it.
        A node that reads cordoned has the cordon lifted with
        `kub uncordon <node>`; one that is not `Ready` loses the restored
        object to `kub delete node <node>` and is rebooted with
        `tal -n "$(ip_of <node>)" reboot`, so that its kubelet registers
        it anew;
    -   `etcd-snapshot fetch` against the bucket itself: the reader key
        read out of `physical`'s state, and a hidden snapshot listed with
        `--s3-versions` and downloaded by its version, which B2 offers
        once a snapshot is past its retention (cluster/storage.md §4).

-   **§3.8 A lost claim or database, restored.** Trigger: something `apps`
    declares is gone, or is given up: a node with its claims (§3.1), the
    worker's pool disk (§3.2), one claim, one database; or a claim or a
    database is to go back to an older copy. Gist: **a person gives up
    what is lost, by deleting it, and `make-again` makes it again from its
    copies** (cluster/storage.md §3.3). A backed claim restores itself
    from its restic repository, and a database recovers from its own
    archive. `make-again` reads how far each recovery came before it lets
    the application back. The commands run from the root of the checkout,
    at the forge's `main`, with `kub` §3.1's, and `<namespace>`, `<claim>`
    and `<name>` the census's.

    **The census is the retention label**, which every claim's restic
    source and every database's `ScheduledBackup` carries under a
    retention class (`conventions.RETENTION_LABEL`):

        kub get replicationsource,scheduledbackup -A -l kluster.ucw.phd/retention -L kluster.ucw.phd/retention

    A source is named after its claim, and a schedule after its database.
    At §3.5 the listing is read once step 8's chain has applied `apps`. A
    database's instance runs from the claim `<name>-1`, which the database
    operator makes and no row lists.

    **After a loss**, the section of what was lost has deleted the
    objects, its replacement is `Ready`, and the chain it dispatched has
    ended, since both write the state of `apps`. Where the torrent
    server's claim is gone, seedwatch is stopped first (below). Then one
    command is left, which the drill runs at the end of a rebuild (§3.5) as
    well:

        mise x uv -- uv run make-again

    **After a rebuild of the cluster (§3.5), each run by hand adds
    `--rebuilt`, as the drill's does, until one has ended 0.** It says that
    no claim stands empty since its first land. So a claim with no copy from
    before is a finding, even where one was taken since. Where every claim
    is reported so, the bucket or its path is the first suspect. After the
    loss of a node, a claim or a database no run has it, since it would
    report each claim that landed empty and has been backed up since. A run
    that goes on from a stopped one no longer knows which claims that one
    made. **Each command the screen prints keeps the flags of its run**, so
    what is run next is copied from there.

    It previews `apps` with a refresh first, which says what is declared
    and reads every resource of the stack. It names everything that is gone
    with the copy it will start from, and for a claim when its source last
    ran, so what is lost since is on the screen. Then it stops the
    application of each database that is gone, clears what is left of what
    is gone, and makes everything in one apply of `apps`. That apply shows
    its plan and asks.
    The plan creates what the screen named and changes nothing else, and
    one that does more is not confirmed. Then it prints the reading of each
    database, and for each claim when it was made and what it was filled
    from. The tables below say what each line asks for.

    It deletes nothing that holds data, waits with no deadline, and prints
    what it waits for. **It is stopped and run again at any time**, in the
    middle of its apply as well. An apply that ends part way, by a create
    the cluster refuses, a `^C` or a kill, can leave the state without what
    it had not made, or without the last thing it made. The run again reads
    what is declared from the program, so it names both and goes on: it
    makes the first, and has the apply take the second over as it stands. A
    `pulumi` that was killed leaves the lock on the state as well, which the
    next apply refuses by name and `mise x uv -- uv run ci-stack apps
    cancel` clears. That apply then warns of a pending operation, which is
    the create that was cut off.

    It refuses before it changes anything where the state holds a claim, a
    restore or a database under another resource name than `apps` declares
    it by, and prints both. That is a rename that is merged and not
    deployed, and has no alias: the next deploy would delete the object by
    its old name after the command had made it or taken it over. A merge
    gives the resource an alias to the name the state holds
    (`pulumi.Alias`), and the command is run again.

    It refuses as well where the preview is `read short`: `apps` declares
    copies of a claim or of a database that the command does not read, or of
    a claim of `local` whose restore it does not read, or whose source and
    restore lack or disagree on their restic repository, or something made
    with a claim is of a kind it does not read. What it misses it would
    count as standing. That is a defect of the command, and goes on the
    issue, which is then marked as blocking the acceptance (§4).

    It ends 0 when every claim of `local` and every database `apps`
    declares stands, no claim is left as unfinished, and each database is
    read as whole or kept. It ends 1 where anything is left, with a line
    `UNFINISHED` for each. The last
    line of a run that ends 0 counts both. It does not look at a claim of
    another class, such as one of the NAS or of a node volume. **A claim
    that stands is not checked for its volume**: one whose disk is lost
    reads `Bound` as before, so a lost disk is §3.2's, and what it held is
    given up there first.

    **Where the claim of syncthing or of matrix was made again**, here or by
    a rebuild (§3.5), its passage below is read next: its peers are ahead of
    the copy, and neither application reports that as a failure. After a
    deliberate rebuild none is ahead, since its last copies are of stopped
    applications, and matrix's users have nothing to do.

    **Done on 2026-12-20** (`kluster-ops#1203`) for golinks's claim and
    splitpro's database, lost together and made again, by the command with
    its filter of resource types corrected by hand in the checkout. The
    applications were stopped from 08:08:09Z. The apply ran from 08:11:56Z
    to 08:12:17Z, golinks's claim was filled within the next 15 s, and the
    database was read as whole and its application given back by 08:13:26Z.
    Every link and every row was as before.

    **What it says of a claim, and what to do.** No application is stopped
    for it, and the commands named here are on the screen, filled in:

    | What it says | What that means | What to do |
    | --- | --- | --- |
    | it is filled, by `restoring snapshot <id> … at <time>` | It holds that copy | Nothing, but for syncthing's and matrix's, below |
    | `came back empty: no copy is kept of it`, or `came back EMPTY, … as it may be: <reason>` | It is declared without a backup, or with `may_be_empty` (declarative/workloads.md §3), and nothing says that it ever held a file | Nothing |
    | `came back EMPTY when made`, with snapshots taken since | A first land that stands, or a claim whose older copies are all purged | Nothing after a first land. For any other claim, the row of no copy from before |
    | `came back EMPTY`, and `current` snapshots from before it was made | Its copies are there, and it was not made from them: its `restore_as_of` is older than each, or it has none, and they may not open | Where they were tried and refused ("A claim whose application refuses its copy", below), none is left to try, and it goes on the issue. Else the source is held, and what the claim holds is copied out where it has no `restore_as_of`. A merge gives it the `restore_as_of` on the screen, in place of any it has, since without it a copy taken since is restored. Once the chain has ended, the claim is deleted and made again, which loses what was written to it since, and the source is resumed. Where the line comes back, it goes on the issue, and the new moment is not followed |
    | `came back EMPTY`, and only `hidden` snapshots from before | Its copies were taken out of the repository, and the bucket still stores them | The source is held, and the claim goes on the issue with the day the newest is purged. No way to bring one back is established, and making the claim again does not. **Nothing is deleted** |
    | `came back EMPTY`, and its source had run before it was made, or there is no snapshot at all, or only ones taken since | The bucket has nothing from before: the copies are purged, or none was ever taken, and then the claim is the only copy. Where every claim says so, the bucket or its path is the first suspect | **Nothing is deleted, and nothing accepted before it is read**: what the claim holds, and its source's log, say which it is. Then it goes on the issue, or is accepted |
    | `accepted by --accept-…`, or `--accept-… names uid …` | The acceptance is of this making, or of an earlier one | Nothing, or the question anew, with the command on the screen |
    | `no reading of <claim>` | The bucket or the cluster did not answer, and the line says why | The command again, once it answers |
    | `says nothing of the copy it restored` | VolSync could not read the restore's log, and calls it successful all the same. It is unfinished under `--rebuilt` and where this run made the claim, and is passed elsewhere | The application says what the claim holds. Where that is what it should hold, which is nothing for a claim nobody has written to, the claim is accepted with `--accept-unread`. Where something is missing, the claim was emptied, and §12.1's step 3 has the steps: its source is held first, and it is made again under a `restore_as_of`, since its newest copy can be of the empty claim |
    | `is not filled: no pod that mounts it is asked for` | Its workload is at zero, for a database beside it or another reason | The database first. Else the workload gets its count, and the command is run again |
    | it waits for it to be filled, and goes on waiting | The restore is long, or stuck | §12.2 |

    **An empty claim is accepted** with `--accept-empty
    <namespace>/<claim>@<uid>`, and one whose restore says nothing with
    `--accept-unread <namespace>/<claim>@<uid>`, each for the making that
    has this `metadata.uid` and no later one, and neither for what the
    other is for. A source that was held is then resumed. No run by hand
    keeps an acceptance, and the drill keeps it for its own runs alone
    (§3.5). So while the bucket lists a copy from before an empty claim, or
    a run has `--rebuilt`, each later run ends 1 without it.

    **What it says of a database, and what to do:**

    | What it says | What that means | What to do |
    | --- | --- | --- |
    | it is whole | The recovery reached the end of the archive, or the archive holds nothing from before it to compare | Nothing: the application has its count, and a base backup is taken |
    | it stopped `SHORT` | The recovery, or one before it, left a timeline ahead of its end, or did not follow it | The question below. The application stays at zero. Nothing where the line ends in `accepted by --keep` |
    | it is `BEHIND` its archive | The archive holds WAL the database never wrote, and what it archives collides with that | "An archive ahead of its database", at once |
    | no reading | A query or a listing failed, and the line says which | The command again, once what failed answers |
    | its recovery gave up | The recovery's Job has spent its tries | "A recovery that gave up" |
    | it waits for it to recover and answer, and the phase it reads does not move | Its pod does not start, or its recovery is long | The events of its pod, `kub -n <namespace> describe pod -l cnpg.io/cluster=<name>`. `failed to find LV` is a lost volume: §3.2 where the node's disk is lost, else the database is given up by its delete, `kub -n <namespace> delete cluster <name> --cascade=foreground`, and the command run again |
    | it is not made again | It starts from another origin, it has no completed base backup, its archive is not read, or a workload that `apps` does not declare runs beside it | For the first two, "A database of another origin". For an archive that is not read, the command again. For the workload, `kub -n <namespace> scale` to zero and the command again |
    | nothing, and a later deploy of `apps` fails with `conflict with "pulumi-kubernetes-…"` | Two runs in a row were killed in their apply, and each wrote the object under a field manager of its own. A claim can have this as well. Until that is put right, a field that `apps` drops stays on the object, and nothing says so | The command below, and then the deploy again |

    It takes the other manager's entry out of the object and changes
    nothing else of it. `<manager>` is the one the error names after
    `conflict with`, and where it names several, each is taken out:

        kub -n <namespace> get <kind> <name> -o json --show-managed-fields | mise x -- jq '.metadata.managedFields |= map(select(.manager != "<manager>"))' | kub -n <namespace> replace -f -

    What was written after the last archived segment is lost in every
    case: the operator has PostgreSQL close a segment within five minutes
    of a write (`archive_timeout`). An application that already runs is
    never stopped for what the reading says. After a rebuild every
    application runs already, and what it has written since is its owner's
    to judge.

    **Where an answer outlasts the sitting, the chain is held.** A merge
    that changes a stopped workload starts it at its count:

        mise x -- gh workflow disable deploy.yml --repo Aetf/kluster

    `gh workflow enable` with the same arguments ends the hold as soon as
    the answer is carried out, whatever it is, and `mise x -- gh workflow
    run deploy.yml --repo Aetf/kluster` then applies what merged
    meanwhile. A chain left disabled applies no merge, and nothing reports
    it.

    **seedwatch is stopped before the torrent server's claim is made
    again**, after a loss as for an older copy:

        kub -n qbittorrent scale deployment/seedwatch --replicas=0

    The torrents' tags go back to the copy with the claim: a `ToDelete`
    taken off since is there again, and a `Keep` set since is gone.
    seedwatch makes a pass as it starts, and a torrent it reaps loses its
    files, wherever the server keeps them. So it gets its count back, by
    the same command with `--replicas=1`, only once the operator has put
    right at `bt` the tags changed after the time on the claim's line.
    Where its own claim was lost as well, `make-again` names that one as
    unfinished until then, and is run once more.

    **A claim whose application refuses its copy.** The judgment of a
    restored claim is the application's: it starts by itself once the
    claim is bound, and its log says whether its engine opened the store.
    A refusal is answered by a merge that gives the claim's `backed` a
    `restore_as_of=AsOf(<time>, previous=1)` (declarative/workloads.md
    §2), with `<time>` the one on the refused copy's line. Once its chain
    has ended, the claim is made again, which deletes everything written
    to it since:

        kub -n <namespace> delete pvc <claim> --wait=false
        mise x uv -- uv run make-again

    Each further refusal raises `previous` by one and leaves the time as
    it is. Between the two the claim is bound, and its source copies it on
    its class's schedule, so the deadline below runs. A making that came
    back empty has passed the oldest copy. The merge after the judgment
    drops `restore_as_of`, which changes nothing on the bound claim. The
    same two commands take a claim back to an older copy, behind the merge
    that names it, and make a claim again on another node, from its newest
    copy. §12.2 reads where a claim that stays `Pending` stands.

    **syncthing is read once its claim is made again.** Its devices
    remember how far they have read its index, and the restored one is
    behind that. So the first start drops the index IDs, and says so:

        kub -n syncthing logs deploy/syncthing -c syncthing | grep 'index I'

    -   **`… this start drops the index IDs`**, and last `the index IDs are
        dropped, and … the next start keeps them`: each device exchanges its
        whole index with the instance when it next connects. What is left is
        to add again, in the interface, a device or a folder added since the
        copy. A container that ends at each start is §13.1's.
    -   **`… this start keeps the index IDs`** is right at every later start.
        At the first one on an older index it is not: that home came back
        another way than by its claim made again, such as a snapshot of the
        volume put back. Devices then miss files, and show themselves in
        sync. This has the next start drop the IDs:

            kub -n syncthing exec deploy/syncthing -c syncthing -- rm /var/syncthing/config/index-ids.dropped
            kub -n syncthing rollout restart deploy/syncthing

    **matrix's users are told what to do once its claim is made again.**
    The server does nothing about their clients, and logs nothing of it
    (`kluster.components.apps.matrix`). In this order, by the names of
    Element Web 1.12.38:

    1.  **A device used since the copy is signed out**, with `Device
        removed`. Its user signs in again and chooses `Use recovery key`.
        The old device is removed where Settings, Devices still lists it,
        by `Manage this device` and then `Remove this device`. Encrypted
        messages from between the copy and the loss stay unreadable, unless
        another device holds their keys.
    2.  **A device still signed in** takes Settings, Help & About, `Clear
        cache and reload`, which brings the messages and invitations it
        missed, and not the keys the server deleted. Element X does so by
        itself.
    3.  **Where somebody on another server, or on a device of step 2, cannot
        read what a user of ours sends**, that user sends `/discardsession`
        in the room and writes again, as often as it takes. For people on a
        Synapse server it passes by itself within a week.
    4.  **Where somebody who signed in again cannot read what a user who
        stayed signed in sends**, and that user has done step 2, the reader
        signs out and in once more, and the sender writes again.

    Step 1 has a recovery key to use only where the user turned on `Allow
    key storage` under Settings, Encryption, and kept what `Get recovery
    key` gave. Whoever starts using Matrix does that first.

    **Has anything written to the database since the short recovery began
    its timeline that is worth keeping?** After a loss nothing has, the
    application being at zero since before. After a rebuild it has, and
    its owner judges. The screen names the newest timeline that began
    short. A database kept before reads `SHORT` again on each run, until
    its archive's retention has removed the end that was left behind, and
    the answer is yes for the timeline it was kept on, unless that was
    hidden since: the next recovery then takes the number again, for a
    timeline nobody has judged. Of any later timeline the question is asked
    anew: that recovery stopped short as well, of the history that was kept.

    -   **No**: the recovery is taken back. Everything the archive held is
        still in it, on the timeline that was left, but every later
        recovery follows the short one for as long as the archive lists
        it. `<timeline>` is the one the screen prints, and `<server_name>`
        the cluster's archiver `serverName` (`<name>` by default), with
        these lines filled in:

            kub -n <namespace> delete cluster <name> --cascade=foreground
            mise x uv -- uv run backup-bucket hide <namespace> --database <server_name> --timeline <timeline>
            mise x uv -- uv run make-again

        The screen leaves them out where the archive holds no completed
        base backup from before the timeline. What the recovery lacks is
        then lost, and the database is kept as it is.

        `backup-bucket hide --timeline` shows that timeline and every later
        one, each with its base backups, its names and its segments, and
        asks once. Below them stand the base backup the next recovery
        starts from and the newest timeline left. **A short timeline
        begins before the last segment of the newest timeline left. Where
        it does not, the answer is `no`**, but for two cases: the screen
        said that a timeline `was not followed`, or a run cut off has
        hidden some of its first segments already. Cut off part way, it is
        run again with the same arguments; where it then says that the
        archive lists nothing of the timeline, the hide is complete. What
        it takes stays stored for `BACKUP_VERSION_RETENTION_DAYS`. Where it
        refuses, the `Cluster` stays deleted, and what it printed goes on
        the issue, which is then marked as blocking the acceptance (§4). A
        `make-again` run ahead of the hide costs one recovery, which follows
        the short timeline and is read as short.

        The store can fail a second recovery as it did the first, so the
        last line can read `SHORT` again.
    -   **Yes**: the database is kept as it is, for the recovery that made
        the `Cluster` with this `metadata.uid`. A later one that is short
        holds the application again, whatever number its timeline has. The
        screen prints the command with the `uid` that stands:

            mise x uv -- uv run make-again --keep <namespace>/<name>@<uid>

        What it lacks is read beside it, under "An older point of a
        database", from the base backup and to the timeline the screen
        names, and is brought over by hand or given up, as the
        application's owner judges. That can be done until the archive's
        retention removes the base backups from before the fork, so the
        issue is marked as blocking the acceptance (§4).

    **A recovery that gave up** is not lost: the Job
    `<name>-1-full-recovery` has spent its tries, over about ten minutes
    where the cause fails at once, and about forty where the store does
    not answer, and nothing starts another. `make-again` prints the end of
    its log, which says why. A key the store refuses, or a Secret that is
    not there, is §9.1 step 5's. For any other, the cause is put right,
    and the failed Job deleted, which has the operator make it again:

        kub -n <namespace> delete job <name>-1-full-recovery
        mise x uv -- uv run make-again

    **A database of another origin** is left alone by the command, since
    making it again would not bring its own data back. Where its archive
    holds a completed base backup, a merge first gives the database that
    archive as its origin (declarative/workloads.md §4), and `make-again`
    runs from a checkout at that merge, once its chain has ended. Where it
    holds none, there is nothing of its own to recover, and the database
    lands again from nothing, with `Empty` as its origin
    (declarative/workloads.md §4), once what its path still lists is hidden
    (cluster/storage.md §5).

    **A database that still answers** is made again to take it off a node
    that is to go. Deleting the `Cluster`
    deletes everything the archive has not taken, so each of these passes
    first:

        db() { kub -n <namespace> exec <name>-1 -c postgres -- psql -U postgres -d postgres -AtXc "$1"; }
        kub -n <namespace> get cluster <name> -o jsonpath='{.spec.bootstrap.recovery.source} {.spec.externalClusters[*].plugin.parameters.serverName}{"\n"}'
        kub -n <namespace> get objectstore <name>-backup -o jsonpath='{.status.serverRecoveryWindow}{"\n"}'
        kub -n <namespace> get deployment,statefulset
        kub -n <namespace> scale <kind>/<workload> --replicas=0
        db "select count(*) from pg_stat_activity where usename = '<database>' and backend_type = 'client backend'"
        db "select pg_create_restore_point('made-again')"; W=$(db 'select pg_walfile_name(pg_switch_wal())'); echo "$W"
        [ ${#W} -eq 24 ] && db "select last_archived_wal collate \"C\" >= '$W', last_archived_wal from pg_stat_archiver"

    -   The first read prints `backup <server_name>` — its own archive,
        where `<server_name>` matches the cluster's archiver
        `serverName` (`<name>` by default) — and the second holds a
        `lastSuccessfulBackupTime` under `<server_name>`. Any other
        line is "A database of another origin", and nothing is deleted.
    -   Each workload listed is scaled to zero, the instance being a bare
        pod; `make-again` gives the counts back. `<database>` is the
        application's role in PostgreSQL, the database's own name. Its
        count of connections prints `0`, and a read that prints no count is
        no reading.
    -   The last prints `t`, taken again until it does: the archive holds
        the segment the switch closed, and so everything written before
        it. The restore point gives the switch something to close. An idle
        database switches nothing, and the name it prints can be that of a
        segment that is never archived.

    Where the last cannot be had, "The volume kept" comes before the
    delete. A volume on a node that is to go is none to keep, so there the
    archiving is repaired first. Then:

        kub -n <namespace> delete cluster <name> --cascade=foreground
        mise x uv -- uv run make-again

    **Done on 2026-12-19** (`kluster-ops#1203`) for splitpro's database, to
    cross to `local`: the base backup, the closed segment, the delete, the
    apply of the one resource and the reading of the fork, by a script of
    its own and not by the commands above. The application was away for
    296 s, 132 s of them the recovery's Job.

    **An older point of a database is read beside it**, by the restore
    drill's own recovery: the manifest its CronJob applies each month
    (§9.1), with a target. It makes a `Cluster` `<name>-drill`, which reads
    the database's archive and archives nowhere. The drill is suspended
    meanwhile, and no manual run of it is made, since a run removes the
    `<name>-drill` it finds. The first line prints `<database>`, the
    database's name in PostgreSQL, and `<table>`, the drill's table:

        kub -n <namespace> get cronjob <name>-restore-drill -o jsonpath='{range .spec.jobTemplate.spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' | grep -E '^(DATABASE|TABLE)='
        kub -n <namespace> patch cronjob <name>-restore-drill -p '{"spec":{"suspend":true}}'
        kub -n <namespace> get configmap "$(kub -n <namespace> get cronjob <name>-restore-drill -o jsonpath='{.spec.jobTemplate.spec.template.spec.volumes[?(@.name=="drill")].configMap.name}')" -o jsonpath='{.data.cluster\.json}' | mise x -- jq --argjson target '<target>' '.spec.bootstrap.recovery.recoveryTarget = $target' | kub create -f -
        kub -n <namespace> wait --for=condition=Ready cluster/<name>-drill --timeout=1h
        kub -n <namespace> exec <name>-drill-1 -c postgres -- psql -U postgres -d <database> -tAc 'select count(*) from "<table>"'

    The `create` refuses where a stopped run left a `<name>-drill`, which
    holds another point: it is deleted as below, and the `create` run
    again. `<target>` is one of:

    -   `{"backupID": "<backup ID>", "targetTLI": "<timeline>"}`, the end of
        a timeline the database is no longer on, such as the one a short
        recovery left. `make-again` prints both beside `SHORT`: the newest
        base backup from before the fork, and the timeline as PostgreSQL
        counts it, in decimal. Without `targetTLI`, a recovery follows the
        newest timeline, whichever base backup it starts from;
    -   `{"targetTime": "<time>"}`, the database at that time, in RFC 3339.
        The archive has to hold WAL from after it: where a target is
        configured and "the archive recovery ends before the target is
        reached, the server will shut down with a fatal error"
        ([PostgreSQL 17, Recovery Target](https://www.postgresql.org/docs/17/runtime-config-wal.html#RUNTIME-CONFIG-WAL-RECOVERY-TARGET)).

    What is wanted is read out of `<name>-drill-1`. Where it is the whole
    database, the application is at zero first, and this copies it over
    the database:

        kub -n <namespace> exec <name>-drill-1 -c postgres -- pg_dump -U postgres -Fc -d <database> | kub -n <namespace> exec -i <name>-1 -c postgres -- pg_restore -U postgres --clean --if-exists -d <database>
        kub -n <namespace> exec <name>-1 -c postgres -- psql -U postgres -d <database> -tAc 'select count(*) from "<table>"'

    Its output is read, and the two counts are equal and not zero. Then the
    recovered cluster goes, its claim with it, and the drill is resumed:

        kub -n <namespace> delete cluster <name>-drill --cascade=foreground
        kub -n <namespace> patch cronjob <name>-restore-drill -p '{"spec":{"suspend":false}}'

    **splitpro's database takes one grant by hand.** `pg_cron` lets no role
    change a job's schedule until a superuser has let it, and no field of
    the operator says so. A recovery to a point from before the grant, or a
    copy of one, comes without it: the recurring expenses go on, and the app
    answers a change of one with an error. So after either it is read, and
    made where the first line prints `f`:

        kub -n splitpro exec splitpro-db-1 -c postgres -- psql -U postgres -d app -tAc "select has_function_privilege('app', 'cron.alter_job(bigint, text, text, text, text, boolean)', 'EXECUTE')"
        kub -n splitpro exec splitpro-db-1 -c postgres -- psql -U postgres -d app -c 'grant execute on function cron.alter_job to app'

    A land from nothing gives it in the SQL of its `Empty`, with what else
    the server needs a superuser for ahead of its first start:
    `application_sql` in `tests/test_apps_splitpro.py` has the statements.

    **An archive ahead of its database** is a recovery that did not see the
    archive's newest timeline, took its number again, and archives its own
    segments over that timeline's. The database cannot stay, and every
    minute it stands it writes over more. The line `BEHIND` and when the
    `Cluster` was made, `kub -n <namespace> get cluster <name> -o
    jsonpath='{.metadata.creationTimestamp}'`, go on the issue, which
    is then marked as blocking the acceptance (§4). Where the application
    has written something worth keeping, `pg_dump`, as above and into the
    ignored `.claude/`, takes it out. Then the `Cluster` is deleted at once, with `--cascade=foreground`.
    What was written over is still stored as older versions, for
    `BACKUP_VERSION_RETENTION_DAYS`. So `backup-bucket hide --timeline`
    hides the timeline, with the base backups taken on the false one, and
    the names the archive held under that number and any later one when the
    `Cluster` was made are put back with `rclone copy --s3-version-at`
    under the namespace's writer key, the base backups of that moment among
    them. `make-again` then recovers along them. No command does the
    middle of this. Reading older versions has been seen to work on the
    bucket, and writing one back has not.

    **The volume kept.** Ahead of the delete of a `Cluster`, with the
    claim's manifest written to the ignored `.claude/`:

        V=$(kub -n <namespace> get pvc <name>-1 -o jsonpath='{.spec.volumeName}'); echo "$V"
        kub -n <namespace> get pvc <name>-1 -o json | mise x -- jq '{apiVersion, kind, metadata: {name: .metadata.name, namespace: .metadata.namespace, labels: .metadata.labels, annotations: (.metadata.annotations | with_entries(select(.key | startswith("cnpg.io/"))))}, spec: .spec}' > .claude/<name>-1.json
        kub patch pv "$V" -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'
        kub get pv "$V" -o jsonpath='{.spec.persistentVolumeReclaimPolicy} {.spec.claimRef.namespace}/{.spec.claimRef.name}{"\n"}'

    The last prints `Retain <namespace>/<name>-1`, and the volume then
    outlives the delete as `Released`. **To go back to it**, with the
    application at zero, the `Cluster` is deleted and gone, and the archive
    is hidden, since it can hold a second history by now, which the next
    recovery would follow (cluster/storage.md §5). The claim is made again
    over the volume, then the `Cluster`, which takes the claim over with no
    recovery. `U` lists its one URN, and nothing runs where it does not;
    `<server_name>` is the cluster's archiver `serverName` (`<name>` by
    default):

        U=($(mise x uv -- uv run ci-stack apps stack export | mise x -- jq -r --arg n <namespace> --arg c <name> '.deployment.resources[] | select((.type | split(":") | last) == "Cluster" and .outputs.metadata.namespace == $n and .outputs.metadata.name == $c) | .urn'))
        [ ${#U[@]} -eq 1 ] && kub -n <namespace> delete cluster <name> --cascade=foreground
        kub -n <namespace> wait --for=delete pvc/<name>-1 pod/<name>-1 --timeout=5m
        mise x uv -- uv run backup-bucket hide <namespace> --database <server_name> --live
        kub patch pv "$V" --type json -p '[{"op":"remove","path":"/spec/claimRef"}]'
        kub apply -f .claude/<name>-1.json
        [ ${#U[@]} -eq 1 ] && mise x uv -- uv run ci-stack apps up --refresh --run-program "${U[@]/#/--target=}"

    Once the `Cluster` reads `Ready`, a base backup is the first thing in
    its archive, and `make-again` gives the application back behind it:

        kub -n <namespace> get scheduledbackup <name> -o json | mise x -- jq '{apiVersion, kind: "Backup", metadata: {name: "<name>-kept", namespace: .metadata.namespace}, spec: (.spec | {cluster, method, pluginConfiguration})}' | kub create -f -
        kub -n <namespace> wait --for=jsonpath='{.status.phase}'=completed backup/<name>-kept --timeout=9m
        mise x uv -- uv run make-again

    Last, the volume's policy is put back:
    `kub patch pv "$V" -p '{"spec":{"persistentVolumeReclaimPolicy":"Delete"}}'`.
    Where the database made again has been read whole and runs on a volume
    of its own, that deletes the kept one, which no claim holds. Where the
    database went back to it, that deletes nothing, and without it the
    volume would outlive the next making.

    **What the source of an emptied claim does.** It copies the claim on
    its class's schedule into the same repository. The mover skips a claim
    that holds nothing, and copies one the workload has written to. After
    each copy it runs restic's `forget` with the counts the source's
    `.spec.restic.retain` holds, which are its class's
    (`conventions.backup.RETENTION_CLASSES`): restic keeps the newest copy
    of each of the last `daily` days, `weekly` weeks or `monthly` months
    that hold a copy, so each copy of the emptied claim pushes a real one
    out.

    **The deadline is the class's retention.** The newest real copy
    leaves the repository once the emptied claim has been copied on as
    many days as the class keeps under `daily`, or in as many weeks as
    it keeps under `weekly`; `PRECIOUS` keeps its `monthly` copies of
    earlier months beyond that. A copy of the emptied claim on the same
    calendar day as the newest real copy, in UTC, the zone the class's
    schedule is written in, or in the same week under a weekly class,
    takes that copy's place at its own `forget`, and the restore point
    is then the real copy before it.
    `kub -n <namespace> get replicationsource <claim> -o jsonpath='{.spec.restic.retain}'`
    reads the counts the source runs with. The source's
    `.status.lastSyncTime` is the end of its last run, which copied the
    claim only where `.status.latestMoverStatus.logs` holds
    `snapshot <id> saved`: a run over a claim that holds nothing logs
    `Directory is empty skipping backup` and moves `lastSyncTime` all
    the same.

    **A second clock runs past the deadline.** The writer key deletes
    nothing, so what `forget` removes, and what a barman archive's
    retention removes, is hidden in the bucket rather than deleted, and
    the bucket's lifecycle rule purges a hidden version
    `conventions.backup.BACKUP_VERSION_RETENTION_DAYS` after it was
    hidden (cluster/storage.md §4). §6.2 brings a metrics store's backup
    back from its hidden versions inside that clock; bringing a forgotten
    copy back that way is not established for a restic repository or a
    barman archive.

    **A source is held** while its claim holds what is not to be copied, and
    resumed once the claim holds its data again (§12.1). The patch that holds
    it, and the read that ends in `true` for a source that is held:

        kub -n <namespace> patch replicationsource <claim> --type merge -p '{"spec":{"paused":true}}'
        kub -n <namespace> get replicationsource <claim> -o jsonpath='{.spec.paused}'

    **It is resumed by two commands, in this order**, and by both each time:

        kub -n <namespace> delete pvc volsync-<claim>-src --ignore-not-found
        kub -n <namespace> patch replicationsource <claim> --type merge -p '{"spec":{"paused":false}}'

    The first deletes the clone the mover reads. A hold keeps the mover from
    running and stops nothing ahead of it: a sync under way when the source
    was held keeps its clone, and a schedule that comes due meanwhile still
    has VolSync clone the claim as it then stands. A clone that exists is
    used and not made again (VolSync 0.17.0, `ensureClone`). Resumed over that clone,
    the source would copy the claim as it was before the repair. The delete
    prints that the clone is `deleted`, or nothing where there is none. It
    takes no data: the clone is VolSync's own, and VolSync makes another at
    once, of the claim as it stands by then. So the delete is run only once
    the claim holds its data again.

    **A delete that does not return** waits for a mover's pod. Where the read
    above ends in `true`, that pod is ending, and the delete returns with it.
    Where it does not, the source is not held and is copying the old clone:
    the source is held, the delete returns once its pod is gone, and both
    commands are run again.

    The program does not declare the field. A source whose schedule came due
    while it was held runs at once when it is resumed. A held source's last
    sync ages past its class's threshold, and `BackupStale` fires for it
    (cluster/storage.md §5): the alert is then answered by the resume, and
    not before the claim is right.

    **Not established, and read by the first run that meets it:**

    -   `make-again`'s preview of `apps` with a node gone;
    -   syncthing's first start on a home VolSync restored, and what Element
        shows after a restore, which was read in its source;
    -   whether an apply of `apps` leaves a held source held, which the read
        above settles;
    -   the clone of a held source deleted, and the first copy after the
        resume;
    -   a claim's snapshots listed in the bucket with their hidden versions,
        under the namespace's writer key;
    -   a copy brought back from the bucket's hidden versions, past the
        deadline;
    -   `backup-bucket hide --timeline` against the bucket, with the
        recovery after it;
    -   a node's claims of `local` deleted with its `Node`, and what each
        database and claim then shows;
    -   a node replaced on purpose while it holds a database (§3.1);
    -   the drill's manifest under a `targetTLI`;
    -   an archive ahead of its database: older versions written back under
        the writer key;
    -   a database made again straight after the merge that gives it its own
        archive as its origin;
    -   an older point read under a `targetTime`, and the copy of a whole
        database out of `<name>-drill-1`, with its extensions;
    -   the way back to a kept volume: one of `local` taken over by a
        `Cluster` made again, which has been read for a volume that was a
        directory and not for a thin one,
        and a base backup into the archive hidden ahead of it.

-   **§3.9 The balancer, created again.** Trigger: the balancer reads
    gone, deleted by the platform or by hand; a change that needs a new
    one, such as its subnet, which the engine refuses on the protected
    resource; a third party that starts to hold the balancer's IPv4,
    such as an allowlist, before which the move is taken at a chosen
    hour; or a drill. Gist: OCI's loss of the balancer is recorded by a
    targeted refresh, and one `up` creates it on the reserved address
    (declarative/physical.md §1). Every control plane's certificates
    already name that address, so the same `up` hands each node the new
    cluster endpoint and reads a new kubeconfig. The API servers then
    refuse every service account's token signed before it, and Cilium is
    restarted for new ones. The copies of the kubeconfig and the public
    names follow in one run of the deploy chain.

    **There is no way back after step 1**: an ephemeral address cannot be
    asked for again. A deliberate run waits for the operator's word
    before step 1 and before step 4. An `up` that fails in step 4 is run
    again.

    The commands run from the root of the checkout that holds
    `.credentials/`, at `main`, with `ocid`, `urns` and `kub` as §3.1
    defines them, and `tal`, `CPS` and `WORKER` the setup of
    physical/gateway-cutover.md §8.1:

        NEW=$(mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r '.deployment.resources[] | select(.type == "oci:Core/publicIp:PublicIp" and .outputs.displayName == "kluster-nlb-address") | .outputs.ipAddress'); echo "$NEW"
        OLD=$(mise x uv -- uv run ci-stack physical stack output cluster_endpoint); echo "$OLD"

    `OLD` equal to `NEW` is a balancer that held the reserved address
    already. The endpoint does not move then: step 3's plan reads the
    same, since it cannot know the address yet, step 4 makes the creates
    and none of the plan's updates or its replacement, step 5 restarts
    nothing and its sync writes nothing, and only the IPv6 is new.

    **Step 0: the readings, and the chain is held** as §3.8 holds it.

        credentials derived oci-physical read "$(ocid oci:Core/publicIp:PublicIp kluster-nlb-address)"
        tal -n "$CPS" get certsans -o json | mise x -- jq -r --arg a "$NEW" 'select(.metadata.id == "api" or .metadata.id == "k8s") | "\(.node) \(.metadata.id) \((.spec.ips // []) | index($a) != null)"'

    The address reads `AVAILABLE` and `lifetime=RESERVED assigned=-`;
    one that a standing balancer holds reads `ASSIGNED`. The second
    command prints two lines for each control plane, `api` for apid's
    certificate and `k8s` for the API server's, and each ends in
    `true`. Where the balancer is gone it is read through a node's own
    IPv6, from a host with an IPv6 route: `tal -e <gua> -n "$CPS"`,
    with `<gua>` an address that `ci-stack physical stack output
    node_guas` prints. **Stop** at a line that ends in `false`, or at
    one that is missing: that control plane has not taken the
    configuration that names the address. A deliberate run does not
    start until an `up` has applied it. After a loss the run goes on
    where at least one line `api` ends in `true`, since that node is
    reached at `NEW` and forwards to the others
    (declarative/physical.md §2, "What fails closed").

    Every run reads as well that no node holds a configuration staged for
    its next reboot:

        for n in ${CPS//,/ } "$WORKER"; do
            echo "$n $(tal -n "$n" get machineconfig -o json | mise x uv -- uv run python -c 'import sys; from kluster.scripts.kubernetes_upgrade import staged; print({True: "staged", False: "nothing staged"}.get(staged(sys.stdin.read()), "not read"))')"
        done

    Each node prints `nothing staged`, and nothing of its configuration,
    which holds its secrets. After a loss the nodes are read through a
    node's own IPv6, as the certificates are. **Stop** at any other line,
    an address alone among them. A node that holds one does not take step
    4's configuration live, since Talos judges the whole document against
    the active one: it keeps the old endpoint until it boots
    (declarative/physical.md §2). It is rebooted first, one node at a
    time by the steps of §2.7, and all of them are read again.
    After a loss that reboot goes without `--drain`, which calls the API
    at the endpoint that is gone.

    **Step 1: the balancer is deleted**, in a deliberate run alone. The
    OCI console deletes `kluster-nlb` with its listeners, backend sets
    and backends. From here its IPv4 and IPv6 answer nothing. Step 0's
    first command, run again, reads the reserved address `AVAILABLE`,
    also where the balancer held it.

    **Step 2: the state records the loss.**

        S=$(urns '\$oci:NetworkLoadBalancer/backendSet:BackendSet::' | wc -l); echo "$S"
        T=($(urns '\$oci:NetworkLoadBalancer/')); echo "${#T[@]}"
        [ "$S" -gt 0 ] && [ ${#T[@]} -eq $((1 + 5 * S)) ] && mise x uv -- uv run ci-stack physical refresh --run-program "${T[@]/#/--target=}"
        urns '\$oci:NetworkLoadBalancer/' | wc -l

    The targets are the balancer and, for each backend set, the set, its
    listener and its three backends, and the refresh runs only at that
    count (§3.1). The reserved address is not among them. The refresh
    shows each of them deleted from the state and asks; the last line
    prints `0`. A set or a listener left in the state would be planned as
    a replacement, whose delete has nothing left to act on.

    **Step 3: the plan is read**:

        mise x uv -- uv run ci-stack physical preview --diff

    | Step | Resource |
    | --- | --- |
    | create | The balancer, `reservedIps` naming the address, with every backend set, listener and backend |
    | update | Each node's `ConfigurationApply`: the new cluster endpoint, and on a control plane the two SAN lists, which shrink to the one address |
    | update | The `Bootstrap`: the endpoint, in the state alone (§3.1) |
    | replace | The `Kubeconfig` |
    | same | Every instance, both reserved addresses, the volumes and the secrets |

    The endpoint is unknown until the balancer exists, so the plan shows
    these inputs as unknown, and the health gate is not made
    (declarative/physical.md §2). **Stop** at any step on the balancer's
    reserved address, since an update there takes the address off the
    balancer; at a replacement or a delete of an instance, of the VIP's
    address, of a volume or of the secrets; and at a `Kubeconfig` that is
    updated rather than replaced.

    **Step 4: `mise x uv -- uv run ci-stack physical up`.** It creates
    the balancer and its children, which OCI takes one at a time,
    applies each node's configuration through the new forward, replaces
    the `Kubeconfig`, and makes the health gate's check. `ci-stack
    physical stack output cluster_endpoint` then prints `NEW`. **Stop**
    at any other address: the balancer was created without the reserved
    one, each apply fails verification for its ten minutes, and the run
    is reported rather than retried. No node reboots: Talos takes every
    change of this `up` live on a node with nothing staged, which step 0
    read. **Stop** as well at a node that reboots, or that refuses its
    configuration.

    **Step 5: the tokens, the copies, and the chain.** `credentials derived
    sync --only kubeconfig` writes the workstation's kubeconfig and both stack
    files (§2.5), and `credentials derived sync --only talos` the talosconfig
    that `tal` names (credentials.md §4.4). Then the issuer of each API server is read:

        kub -n kube-system get pods -l k8s-app=kube-apiserver -o json | mise x -- jq -r '.items[] | "\(.spec.nodeName) \(.status.containerStatuses[0].ready) \(.spec.containers[0].command[] | select(startswith("--service-account-issuer=")))"'

    Once it prints `true` and `NEW`'s endpoint for each of the three
    control planes, Cilium's pods are made again, whose old tokens are
    refused and which the move of its frontends in `Up k8s-base` needs:

        kub -n kube-system rollout restart daemonset/cilium deployment/cilium-operator
        kub -n kube-system rollout status daemonset/cilium
        kub -n kube-system rollout status deployment/cilium-operator

    The pull request that commits both files is opened, and two of its
    previews are read before it is merged, since neither `up` has a
    reviewer: the logs of its checks `preview (k8s-base)` and `preview
    (apps)`. **The provider's own step decides.** In both it reads
    `~ pulumi:providers:kubernetes: (update)`. **Stop**, with nothing
    merged, where it reads `+-pulumi:providers:kubernetes: (replace)`:
    every object of that stack is replaced with it, the volumes' claims
    among them. A replaced provider says that the stack's state holds no
    `clusterIdentifier`, which keeps a moved server the same cluster only
    where an `up` applied it before the move (`kluster.stacks.k8s_base`).

    The other steps come from two places. The move's own are updates, and
    each names one of the balancer's addresses or the expiry of the copy.
    The rest are what `main` took and no `up` has applied, which the
    preview plans beside the move. A `ConfigMap` among those reads `+-`,
    since new content makes it again under a new name, and the summary
    counts it `to replace`. A step that neither the move nor a merge
    accounts for is a stop as well. A preview that failed is no reading,
    and is run again.

    The pull request is then merged, the hold is released, and
    `deploy.yml` is dispatched, as §3.8 writes both. The run finds
    `physical` without a diff; `up-dns` moves the records of `kluster.front`
    and the apexes of the web origins; `Up k8s-base` moves Cilium's
    frontends for the balancer's two addresses; and `Up apps` follows. A
    job that fails on a controller whose token is still refused is run
    again once that controller has a new one ("What stops answering",
    below).

    **Step 6: the closing readings.**

        kub get --raw /version
        tal -n "$CPS" version --short
        credentials derived oci-physical read "$(ocid oci:Core/publicIp:PublicIp kluster-nlb-address)"
        curl --noproxy '*' --resolve <name>:443:"$NEW" -sS -o /dev/null -w '%{http_code}\n' https://<name>/
        mise x uv -- uv run ci-stack physical preview --refresh --run-program --diff

    The API and every control plane answer at the new address; the
    address reads `ASSIGNED`; a public name on `internet-gw` answers at
    it, and at the new IPv6 by the same command; and the preview plans
    nothing. An update of the reserved address planned there is not
    applied, since it takes the address off the balancer.

    **What stops answering, and for how long:**

    -   from the end of the old balancer until step 4 has created the
        listeners and backends: every public route and raw port behind
        the balancer, `kubectl` and `talosctl` from outside the cluster,
        and any run of `k8s-base` and `apps`;
    -   from then until `up-dns` has run and `conventions.ANCHOR_TTL`,
        300 seconds, has passed: every public name, which still resolves
        to the old addresses. The old IPv4 may be another tenant's by
        then, which holds none of the certificates our clients verify;
    -   in step 4, as each control plane takes the new endpoint: the API,
        for as long as one restart of its servers takes, inside the
        cluster as well (declarative/physical.md §2);
    -   from that restart: every pod's calls to the API, each refused until
        its kubelet has renewed the pod's token, within about 48 minutes
        (declarative/physical.md §2). A pod made again, `kub -n <namespace>
        rollout restart <workload>`, has a new token at once: step 5 does
        so for Cilium, and any other that cannot wait is given the same;
    -   in step 5, while the worker's Cilium agent restarts: every
        address of the `lan` pool, from the whole home network. The agent
        holds the BGP session that announces them, and the session
        declares no graceful restart (`kluster.components.cilium.bgp`), so
        the gateway has no route to them until the new agent has formed
        the session again
        ([Restarting an Agent, Cilium v1.20.4](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/network/bgp-control-plane/bgp-control-plane-operation.rst#restarting-an-agent)).

    What keeps answering: the pods themselves, Cilium's datapath as it
    was programmed, KubeSpan between the nodes, the `lan` side at the
    home site but for that restart in step 5, and hath at the dedicated
    VIP.

    **A node's `user_data` keeps the endpoint it was launched with**, the
    instance ignoring a change to it (declarative/physical.md §1). A node
    created again by §3.1 is given the new one. A node whose STATE is
    wiped in place boots on the old endpoint, and takes the new one from
    the apply that follows.

    **After it** the balancer holds the reserved address, and a later loss
    is this runbook with nothing to move: the endpoint, the certificates,
    the kubeconfig and the front's A record stay, no API server restarts,
    and the front's AAAA follows the new IPv6 in the chain's run.

    **Not established, and read by the first run that meets it:**

    -   a dual-stack balancer created with `reserved_ips` comes up at the
        address, under `physical`'s OCI user;
    -   a deleted balancer that held the address leaves it `AVAILABLE`;
    -   the refresh of step 2 reads each child of a deleted balancer as
        gone;
    -   the length of step 4;
    -   the preview of step 6 plans nothing on the address once OCI has
        assigned it.

-   **§3.10 A date for a cloud node's maintenance.** Trigger: OCI's
    notice that an instance is scheduled for maintenance. Gist: the node
    is moved off its host by a reboot from the console, ahead of the date
    and at a time of the operator's choosing, one control plane at a
    time.

    OCI moves a virtual machine off a host that needs work by live
    migration where it can, which restarts nothing. Where it cannot, it
    sends the notice and sets a date, 14 to 16 days ahead, and within 24
    hours after that date it stops the instance, moves it and starts it
    again
    ([Instance Maintenance](https://docs.oracle.com/en-us/iaas/Content/Compute/References/infrastructure-maintenance.htm)).
    Nothing this program declares holds that back: the constraint on the
    instances binds the program's own updates
    (declarative/physical.md §1). The date stands on the instance's
    *Maintenance* tab in the console, where it can be put off, within a
    limit OCI sets.

    With `kub` as §3.1 defines it:

    1.  §2.7 step 1 passes, with another control plane as the leader. A
        node that leads hands over first (§2.7 step 3).
    2.  `kub drain <node> --ignore-daemonsets --delete-emptydir-data`,
        and then *Reboot* on the instance in the console. A reboot from
        inside the machine, `talosctl reboot` among them, does not move
        it to another host
        ([Moving a Compute Instance to a New Host](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/movinganinstance.htm)).
    3.  Once the node answers, `kub uncordon <node>`. §2.7 step 1 passes
        again before any other control plane is touched, and the
        *Maintenance* tab shows the event as *Succeeded*, or no event.

    An event that reads *Failed*, or a notice that asks for the instance
    to be terminated, is a deliberate replacement (§3.1), made ahead of
    the date.

    A host that fails gives no date: OCI starts the instance again, on
    another host where it has to, and the node is one that went down
    (§3).

## 4. Drill program

Principle (standing): **an undrilled recovery path is assumed
broken.** Corollary for a one-operator system: **a drill that needs
the operator is a drill that will eventually be skipped** — so the
default form is a scheduled automation that alerts only on failure,
and the human appears exactly where an offline secret or physical
action is irreducible.

**The enabler for the biggest drill**: pg_dumps gain a third age
recipient — an **ops-repo-held drill key** (credentials.md §3), living
in that repository's `drill` Environment. The key is drawn by
`credentials derived drill-age-identity generate`, which pushes the
private half into that Environment and writes the public half to
`src/kluster/lib/state_backend/machine/drill-recipient.txt`; the
appliance encrypts to it from the replacement that carries the committed
file (state-backend.md §5), and a dump the box wrote before that
replacement opens with the escrowed generations alone. The key's reader is the
state-backend rebuild drill's workflow (the census below), since an
Environment's secret reaches only a job whose workflow names that
Environment; which workflows the ops repository holds is read as the
census says. A rebuild by hand is an operator opening the object with
the kit. The rest of this paragraph is the argument for holding the key
in the ops repository. It adds no new
*class* of exposure. The kluster CI already reads the live database
through its client cert, so a dump-decrypting key in a second GitHub
repository widens the reach of a forge compromise by one repository
rather than by a kind of access. Privacy is all the repository
setting can give — GitHub Free grants a private repository neither
branch protection nor rulesets (framework/github.md §2) — so the
containment is two facts: an Environment secret is delivered only to a
job whose workflow names that Environment, and nothing this repository's
runs hold can write a workflow file there. The alerts App's key writes
that repository's issues alone, and the dispatch App holds no
`workflows` permission (architecture.md §4.3). The key's own
scope is the remainder of the argument, and it has two halves that are
not the same sentence. Its *contract* is the newest dump alone — that
is what the drill relies on, and why it has no generational pair —
while the escrowed offline generations keep the retention role and
survive the loss of GitHub itself. Its *exposure* is every dump
written since it became a recipient and still in retention, at most
the retention window and none before; the payload underneath is Pulumi
state whose secrets sit under the Pulumi stack passphrase, which lives in the
*kluster* Environments and never in the ops repository, so what an
exposed key reads in the clear is the resource graph and the
non-secret configuration. With the key held there, the state-backend
rebuild drill runs unattended end to end, in its workflow.

**Whether a drill runs is read where it runs, not recorded here.** A
drill on a clock is a job of the census below, which says how each is
read, and what reports one that stops or fails is its liveness there.
An in-cluster drill's CronJob is watched by the scheduled-job rule
family (the rule below), so a drill that stops raises its stale alert
and a run that fails raises its failed one, as `EtcdRestoreVerifyStale`
and `EtcdRestoreVerifyFailed` do for the restore-verify (§7.2). The
ops-repository drill's alert job reports a run that failed, and
nothing reports one that stops (the alert contract below). A whole-cluster
rebuild's readings are the drill's own record (§3.5). What this
repository declares of the table: `k8s-base` declares the etcd
restore-verify beside the hourly snapshot it reads, both in
`etcd-backup` (storage.md §5), and the database shape declares a CNPG
restore beside every database it declares
(`kluster.components.apps.database`, §9.1). The orphan-volume audit has
no declaration of its own, nor has its recipe (storage.md §3.3);
`k8s-base` declares what the restores stand on, the operators they
drive, and the alerting every in-cluster row reports into. The credential expiry tripwires are placed
in the census like any scheduled job. The last column is the designed
form, and where each scheduled job runs is the census below. A drill
run by hand follows its procedure: the state-backend restore's is
state-backend.md §7.3.1, and the whole-cluster rebuild's is §3.5.

| Drill | Cadence | Form (designed) |
| --- | --- | --- |
| CNPG restore (immich pattern, ported from legacy) | Monthly | In-cluster CronJob, alert on failure |
| State-backend rebuild — scratch micro from Butane → restore latest dump (drill key) → verify → destroy (state-backend.md §7.3) | Quarterly | Ops-repo workflow, alert on failure |
| etcd snapshot restore-verify — newest B2 snapshot, decrypted with an identity of its own, restored into a scratch etcd, health + key sanity (§7.2) | Daily | In-cluster CronJob in `etcd-backup`, alert on failure |
| Metrics-history restore — both metrics stores restore themselves on the rebuilt cluster, each from its last backup, and the history's earliest sample and rows match the baseline, or reach as far back as its retention keeps, or, after an actual loss, its earliest sample is older than the run (§3.5, pass conditions 5 and 7) | Each whole-cluster rebuild (§3.5) | The rebuild drill's readings |
| Orphan-volume audit, target zero (storage.md §3.3) | Quarterly | In-cluster CronJob, alert only on findings |
| Credential expiry tripwires (credentials.md §4; each trust anchor's watch, credentials.md §5.4) | Continuous (scheduled checks) | Each placed by the rule below like any scheduled job (the census), and read by the tripwire rule below; a `routine` alert when an expiry approaches, or when a renewal nobody makes has not happened |
| **Offline day**: age key rotation (proves offline custody, state-backend.md §7.4) + full cold-standby reverse bootstrap on homelab libvirt (nodes.md §5) + offline-kit verification against the register (credentials.md §2.1) + the date each Talos root expires, read (credentials.md §5.5) + anything the probes can't reach | Yearly | One issue, human-run |

**The peak recorder runs around every run that creates nodes or
applies `k8s-base` from empty, from the moment `physical` holds the
control planes' addresses** (§8.5): a control plane's replacement and
the worker's (§3.1, §3.2), the whole-cluster rebuild above, whose
steps name it, and a bring-up. Such a run installs
the monitoring partway through or replaces a node a store's claim is
bound on, so the cluster records none of its first minutes, which carry its
peak, and the recording is what the per-wave gate and the dashboard
read of them. What it cannot record is what comes before those
addresses: a node's files until `physical`'s `up` has written its
address, though its etcd is read by name as soon as the API server
answers.

**Rule: a backed claim's backup is judged by its freshness and by not being
empty, and nothing reads its copies on a clock.** Its freshness is
`BackupStale`'s ([cluster/storage.md](cluster/storage.md) §5), and an empty
copy is `BackupEmpty`'s (§12.1). Its restore is proven by the
change that alters the restore's path, in that change's live proof, and
by the whole-cluster rebuild drill, which holds each claim to the
snapshot it took last, except where it drills the run after an actual
loss (§3.5). This narrows the principle above for the
volumes alone: where an engine's own restore is drilled on a clock, the drill stands, as the table's rows for
etcd, CNPG and the state backend do.

**Destroy dates are not on that clock, and only one of them is a date.**
A retired **kit** owes nothing forward: `credentials kit rotate` re-wraps
every generation to the successor recovery key inside its own run, so
once `credentials derived check` passes and each generation is confirmed
to open under that key, the retired database is destroyable on a
property rather than after a wait (credentials.md §4.2). A retired **backup generation** keeps a real
clock — its escrow ciphertext is the only copy of the identity that
opens the dumps and the etcd snapshots written under it, so it stays
until the last of those objects falls out of its prefix's retention.
The two prefixes keep an object for different lengths: a dump is gone
30 days after the rotation that stops encrypting to the generation
(state-backend.md §5), and an etcd snapshot is current for 14 days and
hidden for 30 more, 44 in all (storage.md §5, `conventions.backup`),
counted from the `k8s-base` apply that carries the rotation's
recipients. The generation is destroyable once both have passed
(state-backend.md §7.4).
Nothing records that date: `credentials kit rotate` leaves the retired kit
byte-for-byte as it was and a generation's ciphertext carries no expiry,
so a probe has no field to read. Honoring it is part of the yearly
offline day until the register carries it.

**Where a scheduled job runs is ci.md §3's rule.** A job runs in the
cluster unless its credential would give an unmerged ref's runs
something they do not already hold. Work that keeps the state of one
device outside the cluster, a dump of its database or a copy of its
backups, runs with that device instead: on the device, or, for a
device that runs no timer of its own, on the homelab host that reads
it. A check that watches a device never runs on it: the cluster test
places it, and where that test keeps it out of the cluster and the
homelab host already reads the device, it runs there. The ops
repository is the last resort, with the reason beside each job there.
Of the drills above, the state-backend rebuild alone runs in the ops
repository, because its OCI user administers the `drill` compartment.
The CNPG restore recovers a throwaway cluster in its database's
namespace, a kube-native operation, the restore-verify starts a scratch
etcd inside its own pod, and the orphan-volume audit compares the
volumes in each node's pool against the live volumes, which needs
what only a node can read; each is the cluster's. Each automated job in
the cluster, and the gateway's daily check on the
homelab host, is covered against stopping silently, because a job that
silently stops running is indistinguishable from a failing one: an
in-cluster CronJob by
the scheduled-job rule family (the rule below) and, behind the family,
the cluster's check-in, and the daily check by the homelab host's
check-in (both in the alert contract). A timer of the host that writes a
file of readings for the cluster's rules is covered by a rule of its own over
the age of what it wrote, `HostTextfileStale`, and the host's snapshots by one
over the age of the newest, `HostSnapshotStale`. The family is
declared with the CronJob's facts: with the rest of the cluster's rules
in `k8s-base` for the rows of `conventions.schedule`, and beside the
CronJob by a component that declares both. A rule reads a CronJob only
once the CronJob is declared. A job that reads a sealed
value, as the metrics stores' backups, the pull of OCI's volume and VNIC
series, the etcd snapshot and the state table's upkeep do, is declared
with it: a value lands ahead of its reader (credentials.md §1 rule 6),
and a stack file that does not hold one stops the run at its read,
naming the value and the command that seals it, so no such job is
left undeclared and unwatched. An ops-repository workflow's run that
fails is reported by its alert job, and nothing reports a workflow
there that stops (the alert contract below). A device's own jobs are
watched as the census below says: the gateway's by its daily check,
and the daily check by its check-in. One calendar act is left to the
operator, the yearly offline day, because its steps need the offline
kit and physical custody, which no job holds (the table above). Its
reading of the Talos roots' expiry needs neither, and is made there because
no renewal moves that date, which is years away. The
copy of the kubeconfig into `k8s-base`'s and `apps`'s configuration is
an operator act too, since it reads `physical`'s state under
`physical`'s passphrase, which no job but `physical`'s own holds, but it
is no calendar act: `KubeconfigCopyExpiring` asks for it, ahead of the expiry of the
client certificate the copy carries (§2.5, credentials.md §3).

**What runs on a clock, and where.** Every job the installation
schedules, in the cluster, on a device or on GitHub, with the reason
for its place. Whether a job runs is read where it runs, and its
liveness column names what reports one that stops. In the cluster,
from the root of the checkout,

    mise x -- kubectl get cronjobs -A -o custom-columns=NAMESPACE:.metadata.namespace,NAME:.metadata.name,SUSPEND:.spec.suspend,LAST-SUCCESS:.status.lastSuccessfulTime

lists every CronJob with its last success, and a row that is a CronJob
the list leaves out is one no applied stack declares. A workflow of the
ops repository is read with
`mise x -- gh workflow list --repo Aetf/kluster-ops --all`, which lists
each workflow the repository holds and whether it is enabled, and its
runs with `mise x -- gh run list --repo Aetf/kluster-ops --workflow <file>`;
this repository's the same way under `--repo Aetf/kluster`. A device's
job is read on the device, and the check its liveness column names
reads it from outside.

| Job | Runs in, and why | Credentials there | Liveness |
| --- | --- | --- | --- |
| etcd snapshot, hourly | The cluster: `siderolabs/talos-backup` as a CronJob in `etcd-backup`, a free pod (storage.md §5) | A certificate Talos issues for `os:etcd:backup` and renews itself; the `etcd` writer key, sealed | The family's rules (§7.1), then the cluster's check-in |
| Age of the newest object under `etcd/` | No job of its own: the snapshot job's stale rule stands in for it, since a run that succeeded is an object uploaded, and the daily restore-verify reads the newest object's age off the bucket as a second, independent reading | None | The snapshot job's rules, and the restore-verify's (§7.2) |
| VolSync backups, one `ReplicationSource` per backed claim | The cluster: VolSync's own schedule, the claim's retention class (`conventions.backup.RETENTION_CLASSES`, storage.md §5) | The namespace's writer key and each repository's password, sealed | The backup-freshness family, and the backup-size family over the files each source's mover read at its last sync (§12.1, declarative/workloads.md §3), then the cluster's check-in |
| CNPG barman backups, per database cluster | The cluster: the operator's own schedule, its retention class's, beside continuous WAL archiving (storage.md §5) | The namespace's writer key, sealed | The backup-freshness family, which reads each database's last successful base backup, as kube-state-metrics publishes it off the database's `ObjectStore` under its retention class (`components.monitoring.custom_resources`), and the store's creation where it holds none; then the cluster's check-in |
| cert-manager's renewal of each certificate it issues, at its renewal time: two thirds of the way through the leaf's life, or `renewBefore` ahead of its expiry where the certificate sets one | The cluster: cert-manager's own controller, which renews every `Certificate` whatever declares it (declarative/cluster-infra.md §1, item 4) | For the `letsencrypt` issuer, the DNS-01 token, sealed, and the ACME account key, which cert-manager generates into a Secret of its own; none for an issuer of a chart's own | `CertificateRenewalOverdue` (§14.1), which reads each certificate's renewal time and `Ready` condition as kube-state-metrics publishes them off the `Certificate` (`components.monitoring.custom_resources`); then the cluster's check-in |
| The metrics stores' backups, hourly | The cluster: a CronJob per store, in `monitoring` (storage.md §5) | The `vm` writer key, sealed | The family's rules (§6.2), then the cluster's check-in |
| The volume and VNIC metrics, pulled hourly into the history store | The cluster: a CronJob in `monitoring` | The OCI metrics reader's key, sealed (credentials.md §3) | The family's rules (§6.3), then the cluster's check-in |
| The authentication canary, every five minutes | The cluster: the CronJob `auth-canary`, which Authelia's component declares, in a namespace of its own, `auth-canary`; it requests the canary's protected path with no credential and fails on anything but a refusal (declarative/cluster-infra.md §2) | None: it presents none | The family's rules (§10.2), whose failed alert is any answer but a refusal; then the cluster's check-in |
| The state table's upkeep, daily: the census, the prune of the rows the retention rule expires, and the ceiling | The cluster: the CronJob `state-upkeep` in a namespace of its own, a free pod, as the role `upkeep` (state-backend.md §2). It is no device's job: it deletes rows of the live table and checks the box, and a check never runs on what it watches. What it holds reads and deletes rows that an unmerged ref's runs already read and write (threat-model.md §3.1) | The `upkeep` client bundle, sealed (credentials.md §3) | The family's rules (state-backend.md §7.6), then the cluster's check-in |
| State-backend dump age, hourly | The cluster: the CronJob `state-backend-dumps` in `monitoring`, listing `pulumi-state/` (state-backend.md §6) | The list-only `B2 freshness key (state dumps)`, sealed | The family's rules (state-backend.md §6), then the cluster's check-in |
| State-backend server certificate's expiry, hourly | The cluster: the CronJob `state-backend-certificate` in `monitoring`, reading the leaf off a Postgres STARTTLS handshake with the appliance (state-backend.md §6) | None: the box sends its certificate before anything authenticates | The family's rules (state-backend.md §6), then the cluster's check-in |
| State-backend box against the checkpoint on `main`, hourly | The cluster: the CronJob `state-backend-checkpoint` in `monitoring`, reading which box OCI has the appliance's address assigned to against the box the checkpoint on the forge's `main` records, which it fetches as a public file (state-backend.md §6). It acts on nothing on GitHub, and its key reads identifiers the committed checkpoint already publishes | The `OCI API key (address reader)`, sealed (credentials.md §3) | The family's rules (state-backend.md §6), then the cluster's check-in |
| Each node's kernel log for a disk's failed read or write, hourly | The cluster: the CronJob `node-disk-check` in `monitoring`, asking the log store, which holds every node's kernel log (declarative/cluster-infra.md §1, item 6). One job asks for every node, so none runs on the node it watches alone | None: the store asks for none, and its policy admits the check's pod | The family's rules (§12.5), then the cluster's check-in |
| The kubeconfig copies' expiry, `KubeconfigCopyExpiring` | The cluster: a rule vmalert evaluates against the expiry `k8s-base` reads off its own copy, `conventions.cluster.KUBECONFIG_ALERT_MARGIN` ahead of it. It holds no credential, and it watches a date in `k8s-base`'s configuration rather than the cluster it runs on (§2.5) | None: the date is the certificate's public half | The cluster's check-in |
| The other credential expiry tripwires | Each placed by the same rule. In the cluster, the state backend's server certificate is checked by the CronJob above, the kubeconfig copies' client certificate by the rule above, and every certificate cert-manager issues by the cert-manager row above. The `ci` and `operator` client bundles report their expiry at their first `pulumi` command, and the `upkeep` bundle at the state table's upkeep's first run after it (state-backend.md §6); the destroy dates, and the reading of the Talos roots' expiry, stay with the offline day | — | — |
| etcd restore-verify, daily | The cluster: the CronJob `etcd-restore-verify` in `etcd-backup`, a free pod (storage.md §5) | The snapshots' read-only key, `reader-etcd`, which lists and downloads and writes nothing, and an age identity of its own, `etcd-drill`, both sealed | The family's rules (§7.2), then the cluster's check-in |
| CNPG restore, monthly, one per database | The cluster: the CronJob `<database>-restore-drill`, which each database's component declares with the family's rules over it, in the database's namespace; it recovers a throwaway cluster from the database's archive, checks it and removes it (§9.1) | The namespace's writer key, which reads the archive it was written with, sealed; a role in the namespace that drives the throwaway cluster | The family's rules (§9.1), then the cluster's check-in |
| Orphan-volume audit | The cluster (the drills above) | None | The family's rules, then the cluster's check-in |
| The state-backend appliance's dump, nightly (`state-dump.timer`) | The appliance itself: the job dumps the box's own database (state-backend.md §5) | The dump key, `writeFiles` alone, in the box's Ignition | The dump-age check above; the box's own failed-run notice reaches only a shell on it (state-backend.md §6) |
| The state-backend appliance's OS updates, a weekly window (Zincati) | The appliance itself: they update the box's own OS (state-backend.md §1) | None beyond the box's own | None, deliberately (state-backend.md §6) |
| The gateway controller's autobackup, monthly | The gateway itself: the controller's own schedule, a console setting | None | The gateway's daily check, which holds the newest autobackup to 32 days (physical/gateway.md §1.6) |
| The gateway's weekly backup pull (`gateway-backup.timer`) | The homelab host: it keeps copies of the gateway's backups, and the gateway runs no timer of its own (physical/gateway.md §1.6) | The host's SSH access to the gateway | The daily check, which reads how fresh the copies are: a run that failed is reported at the next daily check, and a pull that stopped is reported within one of the controller's autobackup periods, plus eight days, of the stop. Both hold while the daily check runs, which its check-in watches |
| The gateway's daily check (`check-gateway.timer`) | The homelab host: the check reads the gateway as `root` over SSH, which the cluster may not hold, and the host already reads the gateway (physical/gateway.md §1.6) | The host's SSH access to the gateway; the check-in's webhook id, in a file yadm encrypts on the host | Its findings, mailed with their playbooks, and its check-in to `timer.homelab_ops_check_gateway` after every run that delivered its findings or had none (the alert contract) |
| The homelab host's kernel-log counter, every minute (`kernel-log-counter.timer`) | The homelab host: it counts lines of the host's own kernel log, which the host's node exporter serves; what judges the counts is the cluster's rules (physical/homelab-host.md §4, §7) | None | `HostTextfileStale`, once what it wrote is older than one and a half of its periods (physical/homelab-host.md §7.6), and `ScrapeTargetDown` where the host does not answer; then the cluster's check-in |
| The snapshots of immich's library, daily and monthly (`sanoid.timer`, every 15 minutes) | The homelab host: `sanoid` takes and prunes them on the pool that holds the library (physical/homelab-host.md §4) | None | `HostSnapshotStale`, over the age of the newest, which `zfs-snapshot-age.timer` writes every 15 minutes (physical/homelab-host.md §7.7); behind it `HostTextfileStale`, where that file is no longer written, and `ScrapeTargetDown`; then the cluster's check-in |
| Weekly drift trigger, `drift-trigger.yml` | The ops repository: the trigger App starts runs on this repository's `main`, which acts on GitHub (framework/ci.md §3) | The trigger App's key and client id | Its alert job, for a run that failed; nothing reports one that stops (the alert contract) |
| The drift check, `drift.yml` | This repository's CI, dispatched by the trigger: it needs `physical`'s passphrase, which threat-model.md §3.1 keeps from every unmerged ref | The CI Environments | Its own alert job |
| State-backend rebuild drill, quarterly | The ops repository, in the `drill` Environment: its OCI user administers the `drill` compartment, and nothing an unmerged ref holds can create an instance (state-backend.md §7.3) | The `drill` Environment | Its alert job, for a run that failed; nothing reports one that stops (the alert contract) |

Outside the rule is the job that does not run on a clock: the ops
repository's `lint.yml`, which runs on push and pull request and gates
that repository's own workflow files.

**Rule: every CronJob that does the installation's own scheduled
work — a backup, a check or a drill — is watched by the scheduled-job
rule family**: *stale* at `conventions.backup.max_age` of its period,
and *last run failed* within its run deadline. Both rules are
`routine`, and each names the job's playbook. The facts the
declaring component and the rules share — namespace, CronJob name,
period and run deadline — are spelled once, as one `ScheduledJob`
(`conventions.schedule`), from which `components.monitoring.rules`
derives both rules (`scheduled_job_rules`). Where the CronJob and its
rules are declared by two components, the job is a row of
`conventions.schedule.SCHEDULED_JOBS`, which both read and whose rules
the monitoring component declares; where one component declares both,
the job is that component's, and it declares the rules beside the
CronJob. A test holds every CronJob the `k8s-base` and `apps` programs
declare to the family's two rules declared for it, and every such rule
to a CronJob one of them declares. Both read the
CronJob series of kube-state-metrics, each through its last value over
`ScrapeTargetDown`'s five minutes and a scrape interval, so a gap in
them shorter than that, such as a restart of kube-state-metrics,
neither starts the failed rule's hold over nor resolves the stale
alert, and a longer one is the scrape-target family's (§6.4). A success
clears the failed alert at the scrape that publishes it all the same,
since the value read is the newest. Stale is the time since the last
success, or since the CronJob's creation where there is none, past the
job's `max_age`, which also catches a job suspended or no longer
scheduled at all. Last-run-failed is a last schedule later than that
same mark, held for the run deadline: a failed run is reported within
its deadline rather than after one and a half periods, which matters
once a job is monthly, and it resolves when a later run succeeds. A job
is watched by the family rather than by a timer of its own, because a
timer per job would need every job to post to Home Assistant itself,
which duplicates alertmanager. What notices a cluster that can no
longer report a stopped job is the cluster's check-in, a timer outside
it (the alert contract below).

**A `ConfigMap` that a run mounts under a generated name is the one
written with its CronJob's template.** An apply that changes its content
creates it anew under another name, updates the template to that name,
and deletes the old object at its end. A run of the old template whose
pod had not mounted the old object by then waits on it with a
`FailedMount` event and fails at its deadline. The next run is the new
template's, and nothing is to be repaired. A run started by hand clears
the alert where the next one is far off, as the monthly restore drill's
is.

**Rule: a renewal made with nobody acting is watched for its failure,
not for its date, and a certificate's date is read where the certificate
lives.** A certificate that a platform renews by itself raises its
tripwire once the renewal time has passed with no renewal, which says
that the renewal failed while the old leaf still serves; a countdown to
its expiry would be moved by every renewal and say nothing until the
last one had failed. A renewal an operator makes is asked for by its
date instead, far enough ahead for the act. Where the certificate lives
decides how its date is read, in one of three shapes:

-   **A certificate a stack holds is read at apply and set as a rule's
    threshold.** `KubeconfigCopyExpiring` reads the expiry off
    `k8s-base`'s kubeconfig copy (§2.5). Another certificate a stack
    holds is another row of that family, never a rule with plumbing of
    its own. The Talos roots' is the exception, read by a person on the
    yearly offline day (credentials.md §5.5).
-   **A certificate a platform reports is read from its status.**
    `CertificateRenewalOverdue` reads each cert-manager `Certificate`'s
    renewal time and `Ready` condition (§14.1).
-   **A certificate something outside the stacks serves is read off a
    handshake**: the state backend's server certificate, by the hourly
    CronJob of the census above, and the gateway's, by the homelab
    host's daily check (physical/gateway.md §1.6). The state backend's
    is watched twice on purpose, since every run of its stack names it
    inside the renewal margin and the handshake is the backstop for
    when nobody runs (state-backend.md §3).

Which anchor each certificate chains to, and each anchor's watch, is
credentials.md §5.

**Rule: a finding the operator decides to leave standing is excluded
where the check's expectation is declared, by the thing the decision is
about, and by a pull request.** The exclusion names one thing, with the
reason beside it, so the next thing of the same kind is still reported.
It is never a silence, a list kept outside this repository, or a finding
left to repeat, which teaches its reader to skip the mail that carries
it. A silence in alertmanager mutes an alert while it is being answered,
and records no decision. `DEFERRED` in `kluster.components.gateway` is
the instance: the releases of UniFi OS offered to the gateway and passed
over (§2.10).

**Marking an issue as blocking the acceptance** is a step a runbook or a
playbook asks for: no milestone of the cluster is accepted while the
issue is open ([framework/dispatch.md](framework/dispatch.md) §3.1). Open
[the cluster's open review checkpoints](https://github.com/Aetf/kluster-ops/issues?q=is%3Aissue+is%3Aopen+label%3Acheckpoint+label%3Aarea%2Fcluster),
and on the issue's own page choose *Relationships* in the sidebar, then
*Mark as blocking*, and pick each of them. Where the list is empty,
nothing waits for the issue, and it is open work like any other.

**The alert contract.** Every workflow here that fails on `main`
(framework/ci.md §3), and every ops-repo drill and probe above, writes
its own alert's issue in the ops repo (architecture.md §4.3); what the
cluster raises, the in-cluster drills included, reports through
alertmanager. What every side agrees on is fixed here, and it is the
contract the issues and the Home Assistant side are built against:

-   **A workflow's alert.** Its tier, key, summary, playbook and the
    rest of its fields are the census `kluster.conventions.alert`,
    which says what each holds. A source is `<repo>/<workflow>`, the
    workflow named by its file name without the suffix. CI writes the
    issue through its producer, `alert.yml` (ci.md §3), as the alerts
    App; the ops repo's own workflows write theirs with that
    repository's own token, `issues: write`, in their inline scripts.
-   **A workflow alert is an issue.** Every alert a workflow raises
    is `routine` (architecture.md §4.3): one open issue in the ops repo
    per `key`, labeled `alert`, and no push. The issue is titled
    `<key>: <summary>`, and its body holds the summary, the playbook,
    the run that raised it, the details, and the key's marker line,
    `<!-- alert-key: <key> -->`, which no rendered page shows. The
    writer lists the open issues labeled `alert`, takes the newest
    whose body holds that line as the key's issue, and comments on it
    with the run and the details; where none is open, it opens one, so
    the first alert of a key after its issue was closed opens a fresh
    issue. A `heartbeat` opens nothing.
-   **Home Assistant's side.** One intake automation, which alertmanager
    posts to, and one automation for the homelab host's check-in, both
    below. Each is a webhook trigger that accepts `POST` from the home
    site alone, and its id is the whole of its sender's credential. The
    legacy deploy-failure automation beside them is kluster-code's and
    keeps its own id until that repository's cutover.
-   **alertmanager's post to Home Assistant.** alertmanager posts the
    body its webhook documents. Since v0.32.0 its `payload` option
    templates the body instead, but the receivers are a
    `VMAlertmanagerConfig`, whose webhook the VictoriaMetrics operator
    renders with no `payload`, and alertmanager's documentation marks
    the option unsupported, to be used at one's own risk. So the
    cluster posts alertmanager's own body to an intake automation, a
    webhook trigger that accepts `POST` from the home site alone, where
    the post comes from. Only its id is sealed, the value
    `conventions.sealed.ALERT_WEBHOOK`; the URL is assembled around it
    from `conventions.HOME_ASSISTANT`'s address and Home Assistant's
    port and webhook path, which the SealedSecret renders into the
    Secret alertmanager reads, so the address is held once and a moved
    one needs no new seal. The post stays direct, at Home
    Assistant's own address, which no cloud node reaches, so
    Alertmanager is held at the home site
    ([rfc-008](rfc/rfc-008-workload-migration.md) §4.1); it never
    addresses Home Assistant by its name, and never rides the cluster's
    relay or the overlay. Every alert in the body
    carries a `tier` label from the census and `summary` and
    `playbook` annotations (`kluster.components.monitoring.rules`):
    the summary is `<subject> <title>`, who the alert is about and what
    is wrong, or the title alone for a rule that raises one alert.
    Each part a push is written from is an annotation of its own:
    `subject`, where the rule has one, `title`, `meaning`, `first_step`,
    and `reading`, how much, where the alert counts something
    (architecture.md §4.3). Beside its labels and annotations each alert
    carries its chart, as its `generatorURL`: Grafana's Explore page of
    the rule's expression, from when the alert became active, at the name
    Grafana's route gives it. It opens through the front door, behind the
    portal's sign-in, so it does not open while either is the fault.
    alertmanager sends an alert's resolution as well as its firing.
    alertmanager posts this automation the cluster's check-in
    and `urgent` alerts alone: every other alert is an issue in the ops
    repo and never arrives here. Per alert, the automation reads the
    tier. A `heartbeat` restarts the cluster's timer when it is firing,
    and its resolution does nothing, since the timer reads the
    check-in's absence. An `urgent` alert pushes, when firing, a
    notification titled `[urgent] cluster/<alertname>: <summary>`
    whose message is the playbook and whose tag is
    `kluster-<fingerprint>`, from the fingerprint alertmanager gives
    the alert, at high priority and with no time to live, which asks a
    phone in doze to deliver it at once; alertmanager repeats a firing
    alert on its own interval, so it pushes again until it resolves.
    Its resolution withdraws the notification under that tag, so a
    resolved alert leaves nothing standing. The automation selects by
    the `tier` label, so the census of `urgent` alerts is the
    cluster's alone (architecture.md §4.3).
-   **The push's form.** A push to the operator's phone about the
    cluster or a deployment has one form, in Chinese. The intake
    automation above does not write it yet: what it lacks is in Home
    Assistant's package, since every alert carries the annotations the
    form reads.
    -   **Title**: what is wrong, short, the alert's `title`. A group of
        several alerts of one name adds their number, `<title> × <n>`.
    -   **Message**, one fact per line. First who: each subject with its
        reading, five at most, and then a line that counts the rest; a
        rule with no subject has no such line. Then what it means, the
        `meaning`. Then the `first_step`, after `先做：`. Last, when it
        started and the alert's name, `<HH:MM> 开始 · <name>`, in the
        phone's time zone, with the date when it is not today; a rule
        with no subject puts its reading at the head of this line.
    -   **Tap**: the page the response is on, which for an alert is its
        playbook. **Buttons**: at most three, that page first; an
        alert's second opens its chart, the alert's `generatorURL`.
    -   **Tag**: one per thing the push is about, an alert's name or a
        run, so that a repeat replaces it and the end of that thing
        withdraws it.
    -   **Channel**: `kluster` for the cluster's alerts and check-ins,
        `kluster-deploy` for a deployment, so the phone can treat each
        its own way.
    -   **Fallbacks**: every field has a default, down to the alert's
        name as the title, so an alert that carries nothing but its
        `alertname` and its `tier` still pushes.

    An alert of a rule with subjects, two of them firing, and one of a
    rule with none:

    ```text
    应用实例不足 × 2
    app/web：就绪 0/1
    app/db：就绪 1/2
    能用的实例 10 分钟都少于应有的数，这个服务可能已经停了。
    先做：看它的状态和事件，找出实例起不来的原因；同时来很多条，多半是一台节点挂了。
    14:05 开始 · WorkloadShort

    登录检查连不上登录服务
    所有要登录的应用现在都打不开，已经登录的人也进不去。
    先做：看登录服务是否在运行、日志里报什么错。
    5 分钟内 12 次错误 · 14:05 开始 · GateCheckErrors
    ```
-   **What a deploy that waits for its reviewer changes.** Where the
    preview of `physical` plans a resource step, whose apply waits for
    the reviewer (ci.md §3), `stack-plan` writes the digest of the plan as
    one annotation of the job `plan-physical`, titled `the physical plan`.
    A public repository's annotations are read with no permission beyond
    it, at `repos/Aetf/kluster/check-runs/<job>/annotations`. The digest
    stands in a push of the form above where an alert has its subjects and
    its meaning. The push adds the lines after them. It says in this order:

    -   how many resources the plan changes by each operation, with
        `被删除或替换的资源，里面的数据可能会丢` on the next line where
        it deletes or replaces one;
    -   each of those resources, by its type and name, a line for each
        operation on each type: deletes, then replacements, then the
        rest;
    -   after `这次推送：`, what the push that started the run carries,
        each pull request by its number and the title of its last
        commit; past the fifth, by the number alone. The plan is against the state, so what it
        changes can be an earlier push's: one whose run a newer push
        replaced, or whose approval was refused.

    It holds no value of a property and no address, since the annotation
    is as public as the run. It is plain text, and each title in it is its
    author's. A phone reads a push's message as HTML, so what pushes the
    digest escapes it first. It is at most 1000 characters
    (`kluster.scripts.stack_plan.digest`): a longer one leaves resources
    out from the end of the list, so updates go first and deletes last,
    and one line counts them. So it never reaches the 4096 characters at
    which the runner cuts an annotation, and it fits a push, which is at
    most 4096 bytes whole. The run's log has the whole plan.

    **The digest is of the stack, and not of all that an approval does.**
    Where Kubernetes is behind its pin (§2.9), the same approval first
    upgrades it, and the digest does not say so: a bump of
    `versions:kubernetes` reads as updates of `ConfigurationApply`. A push
    that carries the digest names the upgrade beside it, from the run's job
    `kubernetes-issue`, which is skipped where none is due.

    A digest that could not be written fails nothing, and the run waits as
    it would have; a push that finds none says to read the run. A run that
    waits for Kubernetes alone has none, since its plan changes no resource.

    ```text
    节点和网关要改：替换 1 个、更新 2 个
    被删除或替换的资源，里面的数据可能会丢
    替换 Instance：kluster-cp2
    更新 ConfigurationApply：kluster-cp1-config、kluster-cp2-config
    这次推送：
    #1612 physical: kluster-cp2 boots from a larger volume
    ```
-   **alertmanager's post to the issue receiver.** The issue receiver,
    `alertmanager-to-github` (`kluster.components.monitoring.issues`),
    runs in `monitoring` and writes the ops repo's issues as the alerts
    App's installation, with the App's key from its sealed Secret.
    alertmanager posts it every alert neither `urgent` nor
    `ClusterCheckIn`, one alert per post, its group's labels the
    alert's whole label set, firing and resolved. The receiver hashes
    that label set, searches the ops repo for the issue holding the
    hash, and takes the newest as the alert's issue: it opens one where
    none holds it, rewrites the title and body of the one that does, and
    reopens it when the alert fires while it is closed. Each issue is
    labeled `alert`, and is in Chinese, both the alert's own texts and
    what the templates write beside them. Its title is `<summary>（<alertname>）`, and
    `<summary>（<alertname>，已恢复）` once the alert resolves: it opens
    with who is in trouble and what is wrong, so the subject line of
    GitHub's mail of it names them right after the repository's name;
    it names the alert after them, and stays the same at every repeat
    (architecture.md §4.3 says why the summary comes first). Its
    body opens on the summary; then the alert's `meaning`; then its
    `first_step`, after `先做：`; then, on one line, its `reading`, where
    it has one, when it started, in UTC, after `开始于`, and its playbook,
    a link to the alert's `playbook_url` that names the section,
    `处理步骤 §13.1`, and the document before it where that is not this
    one; then the firing's
    marker, `<!-- firing <start> -->`, the start in UTC to the second,
    which no rendered page shows; then every label, under `标签：`. It
    holds no time of writing, so a repeat rewrites it to the text it
    holds unless the reading has moved, and the issue shows the reading
    of the latest post. GitHub's mail of a new issue is that title and
    body, so the mail carries the reading of the alert's first post. The
    hash is of the label set alone, so a moved reading or a rewritten
    title is still the one alert's issue. The receiver never
    comments and never closes an issue: the human closes it as the
    playbook completes, and an alert that still fires reopens it at its
    next repeat, so a silence in alertmanager is how one is muted.
    **A recurrence is commented**, by the commenter, a container of the
    receiver's pod (`kluster.components.monitoring.commenter`) that
    alertmanager's posts reach first, through the receiver's Service. It
    relays each post to the receiver unchanged and answers with the
    receiver's answer, or with a 502 where the receiver is out of its
    reach, or with a 500 where the comment fails; once the receiver has
    written the issue, it comments on it where the post is a firing, other than a check-in,
    that started after the issue was opened, and no comment yet holds
    that firing's marker. The comment is the body up to and including
    that marker: the summary, the meaning, the first step, the reading,
    the start and the playbook, and none of the labels or the hash below
    them. GitHub mails it under the title the
    receiver has just written, so a firing of an alert whose issue was
    left open under `已恢复` is mailed with the alert's present
    reading, and one whose issue was closed is mailed twice, as the
    reopening and as the comment. A repeat of one firing, the first
    firing, whose new issue is the mail, and a resolve comment nothing.
    The commenter writes under its own installation token of the alerts
    App, minted from the receiver's key. The
    receiver writes the hash under the body inside an HTML comment, the
    hash line, which no rendered page shows, and the search reads
    every issue and comment of the ops repo for it. **Text that quotes
    an alert issue leaves its hash line out**: a quote that keeps it
    is taken as that alert's issue, and its title and body are rewritten.
    An issue rewritten so is restored from its edit history. A
    recurrence's comment quotes the body down to the firing's marker,
    which it keeps, and leaves the hash line below it out.
-   **`IssueLegCheckIn`**, `heartbeat`: a rule that always fires,
    which alertmanager posts to the issue receiver alone, once per
    repeat interval, five minutes (`rules.ISSUE_LEG_REPEAT`), and at most
    one group interval, a minute, after it.
    Each post searches for and rewrites one standing issue in the ops
    repo, the check-in's, on the path every alert issue takes, so the
    receiver's count of the writes it completed,
    `github_api_requests_total{api="issues"}`, which vmagent scrapes
    under the job `issue-receiver`, rises with each one while the key,
    the installation and its permission, the cluster's egress and
    GitHub all hold. The receiver is held at the home site, so each write
    also says that the home has the internet, which
    `CloudNodesUnreachable` reads (§3). That issue stays open and is never
    closed.
-   **`AlertNotificationsFailing`**, `routine`: alertmanager
    failed to deliver a notification in the last 15 minutes, one alert
    per integration that failed and reason it failed for
    (`alertmanager_notifications_failed_total`), which its summary
    names. The integration is a webhook, Home Assistant's or the issue
    receiver's, and the series names neither; the reason is what the
    steps below branch on. The alert is `routine`,
    so it is an issue: a failing Home Assistant webhook is reported
    there, and a failing issue leg stops the cluster's check-in, whose
    expiry is the push (below). While the issue leg fails, this alert
    stands on alertmanager's own list (step 5).

    **An outage of the whole home does not raise it**, during it or
    after it. The posts to the issue receiver fail then, and nothing is
    to be repaired for them: alertmanager makes them again once the home
    is back, but for an alert that fired and resolved meanwhile, which
    opens no issue (below). The alert holds back while no cloud node
    answers vmagent, and for 20 minutes from the first answer on
    (`rules.NOTIFICATIONS_SETTLE`): its own 15, and five for the posts
    that alertmanager is still retrying as the home comes back. So a leg
    that is really broken after an outage, whenever it broke, raises it
    20 minutes after the cloud nodes answer again. An alert that fired
    before the outage is marked resolved, and fires again then if the
    leg still fails.

    **What else holds it back.** The cloud nodes also stop answering where
    the home has the internet and only its link to them is down. That is
    `CloudNodesUnreachable` (§3), and a leg that fails by itself meanwhile
    is told by the cluster's check-in (below), which either leg ends when it
    stops: its expiry is pushed by Home Assistant itself. What that does
    not say, a leg that fails for some alerts alone, or a Home Assistant
    that is down, waits for the link and the 20 minutes. A line that is
    lost more often than every 20 minutes holds the alert back for as long
    as it goes on, with the same check-in behind it. A restart of the
    worker, or of vmagent where it leaves a gap of a minute in the scrapes,
    reads the same, so the alert holds back for 20 minutes after that too.

    **What of an outage still raises it** is a loss of under a minute or
    so, in which a post can fail while a cloud node still answers every
    scrape. Nothing is to be repaired for that either: the commenter's log
    (step 4) shows the posts after it go through.

    From the root of the checkout:
    1.  **Read alertmanager's log**,
        `mise x -- kubectl -n monitoring logs -l app.kubernetes.io/name=vmalertmanager`,
        for the integration that fails, the URL it posted to and the
        answer it got.
    2.  **Refused or not found from Home Assistant** is a webhook id that
        no longer matches Home Assistant's automation: make the
        automation's webhook again, run `credentials derived
        alert-webhook record`, and merge the stack file it writes, whose
        `up` of `k8s-base` hands the receiver the new id.
    3.  **Home Assistant unreachable** is Home Assistant down, its
        address moved, or the gateway's intrusion prevention blocking the
        worker from it, which ends by itself within 300 s and is §13.8.
        The address is the one `conventions.HOME_ASSISTANT` holds, and a
        moved one is a change to it.
    4.  **A 500 or a 502 from the issue receiver.** A 502 is the receiver
        out of the reach of the commenter in front of it: its container
        not running, which `get pods` below shows as the pod's restarts,
        or not answering within the relay's bound
        (`commenter.RELAY_TIMEOUT`). A 500 is GitHub refusing the
        receiver or the commenter, or out of their reach. Read the
        commenter's log first,
        `mise x -- kubectl -n monitoring logs deploy/issue-receiver -c commenter`,
        which says for each post whether the receiver was out of reach,
        or failed, with the receiver's answer, or the comment did, with
        GitHub's; then the log of the one that failed, the receiver's being
        `mise x -- kubectl -n monitoring logs deploy/issue-receiver -c issue-receiver`.
        Authentication refused, or no installation token minted, is
        the App's key revoked, or the App uninstalled from the ops repo
        or stripped of its Issues permission: reinstall it as
        architecture.md §4.3 gives it, or make a new key on the App's
        page, run `credentials derived github-alerts-key record` with
        the downloaded key, and merge the stack file it writes. A search
        refused for GitHub's search rate limit, 30 a minute, which the
        receiver's and the commenter's searches share, passes at
        alertmanager's next attempt, which comments where the failed one
        did not. The issue receiver unreachable, with no answer at all, is
        its pod not running or not ready
        (`mise x -- kubectl -n monitoring get pods -l app.kubernetes.io/name=issue-receiver`).
    5.  **Meanwhile**, the firing alerts are on alertmanager's own list:
        `mise x -- kubectl -n monitoring port-forward
        svc/vmalertmanager-monitoring-victoria-metrics-k8s-stack 9093`,
        then `http://localhost:9093`.
    6.  **Confirm**: the alert resolves 15 minutes after the last failed
        delivery, and the next firing alert reaches the receiver that
        failed. A resolve sooner than that confirms nothing: the cloud
        nodes stopped answering, and the alert holds back.
-   **A scheduled job that stops.** Nothing reports a scheduled ops-repo
    workflow whose runs stop: its alert job reports a run that failed,
    and is itself part of a run. Whether one runs is read as the census
    says. One that stopped is either disabled, which `gh workflow
    enable` undoes, or was never started, which a run by hand answers.
    An in-cluster job is watched by the scheduled-job rule family (the
    rule above), and the cluster's check-in below is the timer behind
    the family.
-   **The homelab host's check-in.** The gateway's daily check
    (physical/gateway.md §1.6) is watched by a Home Assistant timer of
    its own, `timer.homelab_ops_check_gateway`, named from the source
    its findings mail carries, `homelab-ops/check-gateway`. Its
    duration is 36 hours, `conventions.backup.max_age` of the daily
    cadence, and it survives a restart. The unit's `ExecStartPost=`
    runs `check-in check-gateway` after every run that exits 0, which
    is a healthy run or one whose mail was sent, so a check-in means
    the findings reached the operator or there were none. It POSTs
    once, with an empty body, to a webhook of its own, whose automation
    accepts `POST` from the home site alone and whose one action
    restarts the timer. There is one webhook per job, because the id
    is the whole credential: its holder can restart that job's timer
    and nothing else. The id is the host's, in a file yadm encrypts,
    with no register row, like the job's SSH access to the gateway (the
    census). There is no retry: one lost check-in is absorbed by the
    next run, and two in a row expire the timer. A check-in is not an
    alert: it carries no tier, pushes nothing and does not reach
    alertmanager's intake. The timer's expiry pushes "no check-in from
    homelab-ops/check-gateway", whose message is the playbook,
    physical/gateway.md §3, "The check stopped checking in". It
    reports a timer, a unit, the user manager or a tool shim that
    stops. A homelab host that stops takes Home Assistant with it,
    since Home Assistant is a domain on that host, and nothing pushes:
    the residual every Home Assistant timer here carries,
    `timer.kluster_cluster` among them.
-   **The cluster's check-in.** A rule in the `heartbeat` tier that
    fires while the issue leg writes. It holds only while

        sum(increase(github_api_requests_total{job="issue-receiver", api="issues"}[30m])) > 0

    so **the issue leg has stopped when the receiver has completed no
    write for 30 minutes**, several of its check-ins
    (`rules.ISSUE_LEG_WINDOW` in `kluster.components.monitoring`), and
    a series that does not exist reads as stopped. The scrape-target
    family watches the receiver's job (§6.4). While it holds, it
    reaches alertmanager's intake once per repeat interval, ten
    minutes, and at most one group interval, a minute, after it
    (`rules.HEARTBEAT_REPEAT` and `HEARTBEAT_GROUP_INTERVAL`). Each
    one restarts `timer.kluster_cluster`, whose duration is
    `rules.HEARTBEAT_TIMER`, `conventions.backup.max_age` of the
    repeat, fifteen minutes, and which survives a restart. Its expiry
    pushes "no check-in from the cluster": the cluster stopped
    evaluating rules, or stopped delivering them on either leg, which
    no in-cluster alert can say. From the issue leg's last write, the
    push arrives 35 to 45 minutes later: the window, then what is left
    of the timer. The issue leg reads as stopped when the receiver is
    not running, which `WorkloadShort` pushes as well; when its key is
    revoked, or the App is uninstalled or loses its permission; when
    the cluster cannot reach GitHub, or GitHub's issue API or search is
    down for the window; when alertmanager cannot reach the receiver,
    which `AlertNotificationsFailing` reports on this same leg; and
    when vmagent has not scraped the receiver for the window, which
    `ScrapeTargetDown` reports, likewise. A `routine` alert that fires
    and resolves entirely inside such an outage opens no issue, since
    alertmanager sends a resolution only after a firing it delivered:
    the metrics store's `ALERTS` series keep it, and the missed
    check-in says when to look. **It is what covers a loss of the worker**:
    vmagent, vmalert and alertmanager are held there and stop with it, so
    the timer's expiry is the push, for as long as the homelab host runs
    Home Assistant. Its playbook, from the root of the checkout: whether
    `CloudNodesUnreachable` was pushed ahead of it, or the home does not
    reach the cloud nodes, by step 1 of that entry, which is then the one
    to follow (§3); whether the worker is up and `Ready` (§3); whether
    vmalert, alertmanager and the issue receiver run in the
    `monitoring` namespace (`mise x -- kubectl -n monitoring get
    pods`); whether the receiver's configuration is in use (`mise x --
    kubectl -n monitoring get vmalertmanagerconfig`, whose `Sync Error`
    names a missing Secret, where its `Status` says only that the operator
    could read the object); whether the issue receiver's log (`mise x --
    kubectl -n monitoring logs deploy/issue-receiver -c issue-receiver`)
    shows GitHub refusing it, which step 4 of alertmanager's playbook for failing
    notifications answers; and, with all of that in order, that
    playbook (above).

Of the contract, this repository declares the census
(`kluster.conventions.alert`), CI's producer (`alert.yml`) and the
cluster's side, which `k8s-base` declares with the webhook's id and the
alerts App's key sealed: alertmanager's receivers and routes, the issue
receiver, the rules, the scheduled-job rule family among them, and the
two check-ins. The alert job every ops-repository workflow on a clock
ends in is that repository's, read as the census says. Home Assistant's
side, its automations, its timers and their expiry pushes, is
Home Assistant's own configuration, read in its list of automations
and entities, and the homelab host's check-in is a script and a unit
line on the host.

## 5. Playbook index

The unified alert channel requires every alert to name its playbook
(architecture.md §4.3); this index is where the names resolve. It
names every playbook, the ones this document holds and the ones the
document of a machine or a service outside the cluster holds;
architecture.md §4.3 says which is which.

**An alert of either delivered tier, `urgent` or `routine`, has an
entry named for it**, whether the cluster raises it or a workflow
does: every alert but a `heartbeat`. The name of a workflow's alert is
its `key`, which its issue's title opens with (§4).
An alert's `playbook` names a document and a section, and that section
holds the entry: a heading, or a bold label opening a paragraph or a
list item, that holds the alert's name in a code span, and under it
what the alert means, its first readings and where to go next. One entry
may name several alerts where one response answers them. A family of
alerts raised per row is named by each of its alert names, and each
alert's summary opens with its row, its subject, from the labels that
tell it from another alert of its name (architecture.md §4.3): the
scheduled-job family's two alerts on each CronJob, `<Job>Stale` and
`<Job>Failed`, name its namespace and its CronJob (§4). `EtcdNoLeader`
is raised at two tiers, told apart by its `tier`, and its `routine` one
names the member's `node`. `EtcdStoreFilling` is raised at two tiers as
well, and names no member at either. A `heartbeat` names a section that
says what it means.

**Where a new playbook goes.** The alert's subject decides the document
(architecture.md §4.3). For an alert about the cluster, where a runbook
of §2 or §3 or the alert contract of §4 is the response, the entry
stands there, as `KubeconfigCopyExpiring`'s does at §2.5. Otherwise, it
goes in its area's section, from §6 on: in the entry there that already
answers it; as an entry of its own in the subsection that holds its
kind, as each of the portal's alerts has in §10.3; or in a new numbered
subsection after that section's last, so that no section is numbered
again. An area none of them covers is a new section at the end of this
document. For an alert about a machine or a service that is outside the
cluster and has a document of its own, the entry goes in that document,
in the section that holds its playbooks; the first such alert opens that
section. In every case the alert's row in the table of entries below
lands in the same change, and so does a row in the table of families
where none there covers it. A finding that a check reports on a line of
its own, as the gateway's daily check and the cluster's checks of the
state backend do, has no row among the entries: its family's row names
the section that leads to its playbook. One playbook of the cluster's
stands outside this document, `BackupStale`'s, in cluster/storage.md §5.

| Entry | The alerts it answers |
| --- | --- |
| §2.5 here | `KubeconfigCopyExpiring` |
| §2.9 here | `kubernetes` |
| §3 here, ahead of §3.1 | `NodeNotReady` |
| §3 here, after `NodeNotReady` | `CloudNodesUnreachable` |
| §3 here, after `CloudNodesUnreachable` | `NodeBooted` |
| §4 here, in the alert contract | `AlertNotificationsFailing` |
| §6.1 here | `MetricsDropped` |
| §6.2 here | `MetricsBackupStale`, `MetricsBackupFailed` |
| §6.3 here | `OciMetricsPullStale`, `OciMetricsPullFailed` |
| §6.4 here, an entry each | `ScrapeTargetDown`; `ScraperDown` |
| §6.6 here, an entry each | `RuleEvaluationFailing`; `ManyRulesFailing` |
| §7.1 here | `EtcdSnapshotStale`, `EtcdSnapshotFailed` |
| §7.2 here | `EtcdRestoreVerifyStale`, `EtcdRestoreVerifyFailed` |
| §8.1 here | `EtcdDiskStall` |
| §8.2 here | `EtcdNoLeader` |
| §8.8 here | `EtcdStoreFilling` |
| §8.9 here | `EtcdNoWrites` |
| §9.1 here | `DatabaseRestoreDrillStale`, `DatabaseRestoreDrillFailed` |
| §10.2 here | `GateOpen`, `GateOpenAtHome`, `AuthCanaryStale`, `AuthCanaryFailed` |
| §10.3 here, an entry each | `PortalServerErrors`; `PortalSignInFailures`; `PortalSecondFactorFailed` |
| §10.4 here, an entry each | `HathOffline`; `HathStartFailed`; `HathServerUnreachable`; `HathNoTraffic` |
| §10.5 here | `MailQueueStuck` |
| §11.1 here | `NodeGpuUnavailable` |
| §12.1 here, an entry each | `BackupEmpty`; `BackupFilesUnread` |
| §12.2 here | `ClaimPending` |
| §12.3 here, an entry each | `PoolMissing`; `PoolFilling` |
| §12.4 here | `ClaimFilling` |
| §12.5 here | `NodeDiskCheckStale`, `NodeDiskCheckFailed` |
| §13.1 here | `ContainerRestartLoop` |
| §13.2 here | `ContainerOomKilled` |
| §13.3 here | `WorkloadShort` |
| §13.4 here | `GateCheckErrors` |
| §13.5 here | `GateCheckSlow` |
| §13.6 here | `RouteErrors` |
| §13.7 here | `RouteSlow` |
| §13.9 here | `FrontErrors` |
| §13.10 here, an entry each | `RunnersListenerAway`; `RunnersNotStarting` |
| §14.1 here | `CertificateRenewalOverdue` |
| §15.1 here | `LogsDropped` |
| §16.1 here | `WorkerGuaSyncLbNotReady` |
| §16.2 here | `WorkerHomePrefixDenyDegraded` |
| §16.3 here | `WorkerGuaSyncReconcileFailing` |
| cluster/storage.md §5 | `BackupStale` |
| physical/homelab-host.md §7.1, an entry each | `HostRootDiskFilling`; `HostRootDiskRunningOut` |
| physical/homelab-host.md §7.2 | `HostDiskStalled` |
| physical/homelab-host.md §7.3, an entry each | `HostPoolDegraded`; `HostPoolUnavailable` |
| physical/homelab-host.md §7.4, an entry each | `HostMemoryPressure`; `HostOutOfMemory` |
| physical/homelab-host.md §7.5 | `HostUnitFailed` |
| physical/homelab-host.md §7.6 | `HostTextfileStale` |
| physical/homelab-host.md §7.7 | `HostSnapshotStale` |
| physical/state-backend.md §6, an entry each | `StateBackendCertificateStale`, `StateBackendCertificateFailed`; `StateBackendDumpsStale`, `StateBackendDumpsFailed`; `StateBackendCheckpointStale`, `StateBackendCheckpointFailed` |
| physical/state-backend.md §7.6 | `StateUpkeepStale`, `StateUpkeepFailed` |
| framework/ci.md §3.1 | `kluster/checks`, `kluster/images` |
| framework/ci.md §3.2, an entry each | `kluster/drift`; `kluster-ops/drift-trigger` |
| framework/ci.md §3.4 | `kluster/deploy` |

The playbooks by family, the cluster's alerts and the rest:

| Playbook family | Lives in |
| --- | --- |
| State backend (cert/CA, PG major, rebuild, age rotation; the state table's daily upkeep, a run that failed or the job gone stale; the cluster's dump, certificate and checkpoint checks, a run that failed or a check gone stale, which §6 there routes to its playbook; a box the checkpoint on `main` does not record) | physical/state-backend.md §6 and §7 |
| Gateway (ZeroTier container down, firmware-wiped device, UDM replacement, the uplink's own record of a window; and every finding of the daily gateway check: a machine, the boot chain, a delivered unit, the routing daemon or the offline package cache, a release offered to the gateway, an offer that could not be read, the console's update settings, a check that did not run, a check that stopped checking in, a certificate not renewing, an autobackup not copied off) | physical/gateway.md §3 |
| The homelab host (its root filesystem running out of space, a disk that stalls, a ZFS pool degraded or missing, memory running out, a failed unit, a dataset with no new snapshot; and a file of its readings no longer written) | physical/homelab-host.md §7 |
| A device that holds a key the homelab host's ssh from the internet admits is lost, or the phone cannot log in from away | physical/homelab-host.md §8 |
| Node replacement (CP node, worker VM, block volume and VIP extras; the whole cluster with the account intact) | §3 here |
| A node that is not ready, or that booted; every cloud node out of the home's reach | §3 here, ahead of §3.1 |
| etcd quorum lost (two control planes of three down, one member left) | §3.6 here |
| etcd restored from the backup bucket (no member left, the account intact) | §3.7 here |
| Upgrades (Talos serial, Cilium canary); the cluster credential's copies near their expiry (`KubeconfigCopyExpiring`); Kubernetes behind its pin (the deploy chain's `kubernetes` issue, and the drift check's reading of Kubernetes against its pin) | §2 here |
| Backup restores (CNPG, VolSync, etcd) | storage.md §5; the drills are §4 here |
| The databases (a restore drill that failed or went stale) | §9 here |
| The sign-in gate and its canary (a request the gate let through, a run it did not refuse, or a canary gone stale) | §10.2 here |
| The portal's own alerts (a server error, sign-ins failing past what regulation allows, a failed second factor; and a password changed because it leaked) | §10.3 here |
| hath's own alerts (a client offline at the H@H network, a start the network refused, the network answering none of the client's calls, a client online that serves nothing) | §10.4 here |
| The mail relay's own alert (a queue that holds a message through two retry intervals) | §10.5 here |
| The GPU plugin (a node that stops offering Intel GPU allocatable capacity), and whether an application's work ran on the GPU | §11 here |
| The volumes (an empty copy, or one whose files went unread; a claim that gets no volume, or that is filling up; a node's thin pool missing, or filling up; a disk's read or write that failed, by a node's kernel) | §12 here |
| The workloads (a container that keeps restarting, or one killed for its memory; a Deployment, StatefulSet or DaemonSet short of its ready replicas; the gate's check failing to reach the portal, or answering slowly; a route at the front door answering errors, or slowly; a node whose front answers every request with an error; a device's name timing out while the device answers at home; the neighboring project's CI runners taking no job) | §13 here |
| The certificates (a certificate cert-manager issues that is overdue for renewal, or that has stayed not ready) | §14 here |
| The log store (lines lost on their way into it; its claim at a node's replacement) | §15 here |
| Worker IPv6 sync (the worker's IPv6 load-balancer entry not ready, home delegated-prefix egress deny degraded, or reconciliation failing) | §16 here |
| Alert-channel failure (HA push down → meta-alert; GitHub leg down) | §4 here, with the alert contract; the channel's design is architecture.md §4.3 |
| CI alerts (a red `checks` or `images` run; a drift run that failed, or its trigger; a failed deploy chain) | framework/ci.md §3.1, §3.2 and §3.4 |
| The metrics stores (rows a store ignores; a backup run that failed, a backup gone stale or refused, or a store that does not restore; a pull of OCI's volume and VNIC series that failed or went stale; a scrape job that reports nothing, or no scrape job at all; a query the recent store refuses; a rule whose evaluation keeps failing, or many of them) | §6 here |
| The etcd snapshots (a snapshot run that failed, or snapshots gone stale; a restore-verify that failed or went stale) | §7 here |
| The control planes (etcd slow or stalled, its leader changed or gone, its store filling or full, no write landing, a control plane under CPU or I/O pressure, a boot volume throttled) | §8 here |

An alert of either delivered tier that cannot point at a row of the
table of entries, whichever document holds its playbook, does not
ship — the same-change rule. For the rules the cluster declares it is
a test rather than a review question: `tests/test_monitoring.py` holds
every rule the `k8s-base` program declares, and every rule the `apps`
program declares with a database wired beside it, whose component
declares its drill's rules, to a `playbook` that names a
document and a section that document has, beside a tier from the
census and a summary (architecture.md §4.3); every one but a
`heartbeat` to an entry named for it in that section; and the table of entries above
to a row that names the alert beside its section. The gate is written
once, in `tests/apps_program.py`.
`tests/test_conventions.py` holds to it every alert a workflow of this
repository raises, read as the producer builds it from what each caller
passes (framework/ci.md §3); an alert of the ops repository's workflows
is held to the rule in review.

## 6. Metrics store playbooks

What to do when the monitoring stack reports on itself. The stack and
its scrapes are declared in `components.monitoring`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
item 6). The commands below run from the root of the checkout.

### 6.1 A row the metrics store ignores

**Trigger: `MetricsDropped`**, `routine`. `vm_rows_ignored_total`
grew in the last 30 minutes, under the `reason` and the `job` the alert
carries: a store's count of rows it received and kept none of, or
vmagent's of rows past its own limits, which it sent to neither store.
vmagent counts a row a store ignores as delivered, so nothing else
shows the loss: a series that loses a row in each scrape is missing whole rather
than sparse, and every reading over it reads nothing.

**Gist**:

1. **Read the reason.** `too_many_labels` is a series past the 40
   labels vmsingle accepts (`-maxLabelsPerTimeseries`, unset here, so
   its default). `too_long_label_name` and `too_long_label_value` are a
   label past 256 characters or a value past 4 KiB. `big_timestamp` and
   `small_timestamp` are samples stamped far from the store's clock,
   which is a source's clock and not its labels.
2. **Find the series.** The store or the vmagent the alert's `job`
   names logs at most one ignored series every 5 seconds, whole:
   `mise x -- kubectl -n monitoring logs -l app.kubernetes.io/name=vmsingle | grep 'ignoring series'`,
   with `vmagent` in place of `vmsingle` for vmagent's.
   The series' `job` and its name say which scrape produced it.
3. **Repair the scrape that adds the labels**, in the component that
   declares it: the chart's scrapes and etcd's in
   `components.monitoring`, Cilium's there too. The usual cause is a
   `labelmap` that copies a whole class of the source's metadata, a
   node's or a pod's labels, onto every series; the repair keeps the
   one label a reading groups by and drops the rest. A previewed apply
   of `k8s-base` lands it.
4. **Confirm**: `increase(vm_rows_ignored_total[30m])` reads 0 for
   every reason, the series the log named is present, and the alert
   resolves 30 minutes after the last ignored row.

### 6.2 A metrics store's backup failed or is stale

**Trigger: `MetricsBackupStale` and `MetricsBackupFailed`**, the
scheduled-job family's two alerts on the backup CronJob the alert's
`cronjob` label names, `vmbackup-recent` or `vmbackup-history`, both
`routine` (`conventions.schedule.METRICS_BACKUPS`, the rule in §4).
`MetricsBackupFailed`: the job's last run, scheduled after its last
success, has not succeeded within the 25 minutes a run is cut off at.
`MetricsBackupStale`: the job has not succeeded for an hour and a half,
the one rule for stale over its hourly period
(`conventions.backup.max_age`), or has never succeeded since it was
created that long ago. The bucket's copy of that store is falling
behind, and a rebuild would restore it only as far as its last success
(storage.md §5).

**Gist**:

1. **Which alert.** `MetricsBackupFailed` is a run that failed, and the
   steps from step 2 on find why. `MetricsBackupStale` firing without
   it is a job no run of which was scheduled after its last success,
   since a run that was is the failed alert's. The CronJob is suspended,
   the controller that schedules it is not running, or the creation of
   its Job was refused: the controller records a schedule only once it
   has created the Job.
   `mise x -- kubectl -n monitoring get cronjob <job>` reads its
   `SUSPEND` and its `LAST SCHEDULE`. The program suspends no job, so a
   suspension is a hand's, and
   `mise x -- kubectl -n monitoring patch cronjob <job> -p '{"spec":{"suspend":false}}'`
   lifts it. A refused creation is a `FailedCreate` event, which
   `mise x -- kubectl -n monitoring describe cronjob <job>` lists with
   what refused it: an admission webhook, a quota, or a namespace being
   deleted. An unsuspended job with no such event whose last schedule
   stopped moving is the controller manager's, which runs on each
   control plane as `kube-controller-manager-<node>` in `kube-system`.
2. **Read the last run.**
   `mise x -- kubectl -n monitoring get jobs --sort-by=.metadata.creationTimestamp`
   lists the namespace's runs from the oldest, each named `<job>-<n>`; the
   newest of the alert's job is the last of its name, and
   `mise x -- kubectl -n monitoring logs job/<run> --all-containers` says
   where it stopped. Each line before the failure names the step it
   starts. The history store's run reads and writes its row counts
   through `rclone`, in its first step, `backup-check`, and its last,
   `backup-record`. A call to the bucket that failed writes `rclone`'s
   `ERROR` and `NOTICE` lines, naming S3's error code, such as
   `AccessDenied`, `InvalidAccessKeyId` or `SignatureDoesNotMatch`, or
   the network error. `rclone` tries a call that failed on the network
   or on B2's side again by itself, within the bound
   `kluster.lib.bucket` states, before its step fails, so a run that
   failed on the network met an outage of minutes. `InvalidAccessKeyId`
   or `SignatureDoesNotMatch` is B2 refusing the writer key the cluster
   holds, `writer-vm-monitoring`, which differs from what `physical`
   holds after a `physical` apply that replaced it: seal it again with
   `credentials derived b2-writer seal --only writer-vm-monitoring`,
   commit `Pulumi.k8s-base.yaml`, and apply `k8s-base` through the merge
   chain. `AccessDenied` on a key B2 accepts is a key restricted
   otherwise than `physical` declares it. The store itself is called
   once for its row count and once each to take and to delete its
   snapshot, and no call to it is tried again: one it does not answer
   fails the run, step 5.
3. **A run cut off at its deadline.**
   `mise x -- kubectl -n monitoring describe job <run>` reads
   `DeadlineExceeded`, and the run's log ends partway through the
   upload: it took longer than the 25 minutes a run is allowed, which a
   store's first backup, a full upload, can. `vmbackup`
   resumes from the parts a cut-off run already uploaded, so the runs
   after it converge on a complete backup with nothing done here. Until
   one of them completes, the store's copy in the bucket is a backup the
   restore refuses (step 7), and a store whose node is lost meanwhile
   does not start. Runs that are cut off hour after hour without
   converging are a deadline too short for the store, which is its row's
   in `conventions.schedule`. An hourly period leaves a deadline of 29
   minutes at most, the row's slack, so a store that needs longer needs
   a longer period.
4. **A pod that never started.** It waits on what it mounts or reads:
   the writer key's Secret, `writer-vm-monitoring`, which a SealedSecret
   the controller cannot open never creates, which `credentials derived
   sealing-key restore` answers where the cluster lacks the escrowed key
   (credentials.md §4); the stores' keys, `vmsingle-auth-keys`, which
   the program declares beside the stores; or the scripts' `ConfigMap`,
   whose name is generated (§4). `mise x -- kubectl -n monitoring
   describe pod` names which.
5. **The store did not answer.** The snapshot is taken through the
   store's Service, by the run's `snapshot-create` container, and the
   history store's rows are read there first, by its `backup-check`, so
   a store that is down fails every backup. A store whose pod sits in
   `Init` is its restore, step 7. The same `backup-check` reads the rows
   of each month from the store's claim: `the parts of <month> in
   /victoria-metrics-data could not be read` in one run is a month whose
   parts were being merged or deleted for the seconds it tried, and the
   next run reads it, while in every run, or as `the store's data in
   /victoria-metrics-data could not be read`, it is a claim the job does
   not mount or a file its group may not read, which the line above it
   names. The run's `snapshot-delete`
   container deletes the snapshot after `vmbackup`, whether it
   succeeded or failed, and is the container that fails where
   `vmbackup` failed, its log reading `vmbackup did not back up
   snapshot <name>`; the reason is in the `vmbackup` container's log.
   A run that never
   reaches it, such as one cut off at its deadline, leaves the snapshot
   to the store's `-snapshotsMaxAge`, a day.
6. **The history store's backup refused.** The log reads `holds <n>
   rows of the months after <month>, fewer than the <m> the last backup
   recorded at vm/monitoring/history.rows`. The store deletes a sample
   for its age alone, two years, and `<month>` is the last month it has
   begun to delete, whose rows and those of any before it count on
   neither side. **Wait for the next hourly run before anything is given
   up**: a single refusal that it clears is a part, or a month, the store
   deleted between the check's two reads, and nothing is to be done. A
   store the next run refuses too started without all of its history, and
   its backup would overwrite the history in the bucket. Restore it by
   giving up its claim. The claim goes only once no pod that
   names it is left, and a finished backup run's pod names it as the
   store's own does (storage.md §5), so the claim is marked for deletion
   first, which keeps a new pod off it, and then each pod that names it is
   deleted:

       mise x -- kubectl -n monitoring delete pvc <claim> --wait=false
       pods=$(mise x -- kubectl -n monitoring get pods -o json) && mise x -- jq -r --arg c <claim> '[.items[] | select(.spec.nodeName and any(.spec.volumes[]?; .persistentVolumeClaim.claimName == $c)) | .metadata.name] | (.[]), "\(length) pods"' <<<"$pods"
       mise x -- kubectl -n monitoring delete pod <each pod it names>

   `<claim>` is `vmsingle-history`. The read is taken again until it ends
   in `0 pods`. The operator makes the claim again, empty, when it next
   reconciles the store, and the restore brings the store back from its
   last backup, losing only what it took in since it started empty. Where
   fewer rows are deliberate, series deleted through the store's keyed
   delete endpoint, the record is hidden instead, in the B2 console, and
   the next run records afresh.

   **After a store went back to a release before 1.158, the claim is
   kept.** From 1.158 on a store writes one index, by day, and an older
   release cannot resolve a series that such a store was the first to
   write in a month. It marks the series deleted once queries have met
   it, and drops its rows as that month's parts merge
   (`wasMetricIDMissingBefore`, `lib/storage/index_db.go` and
   `storage.go`, and `lib/storage/merge.go`, at v1.150.0). So the backup
   can refuse at any run until that month is over, and a store restored
   from the bucket loses the same rows again. Each time, the record
   `vm/monitoring/history.rows` is hidden in the B2 console, and the next
   run records afresh.
7. **A store that does not restore** sits in `Init`, one of its two
   restore containers failing: `mise x -- kubectl -n monitoring logs <pod> -c
   restore-check`, then `-c restore`. The first fails where the bucket
   does not answer within `rclone`'s tries or refuses the key, its
   `rclone` line naming the network error or S3's error code, as in step
   2; the second where `vmrestore` refuses the
   backup, which it does for one whose last run was cut off part way.
   The store does not start meanwhile, by design: an empty store would
   start over the history the bucket holds. vmagent queues what it
   scrapes for that store, up to 1 GiB, until it starts. Where the
   bucket or the key was what failed, nothing more is needed: the pod
   runs its restore containers again, and the next attempt that reads
   the bucket restores.

   **A backup cut off part way**, by the loss of the store's node during a run or
   by the run's deadline, is one `vmrestore` refuses. Where the store
   still runs, its next successful run completes the backup again and
   nothing more is needed. Where the store is to be restored from it,
   the backup is repaired first, in the B2 console, as the account's
   owner, since no key in automation deletes. `vmbackup` hides the
   completion marker, `backup_complete.ignore`, before it changes
   anything, then hides the parts the new snapshot lacks and uploads
   the new ones. A partition's `parts.json` and `appliedRetention.txt`
   are among both where what they hold has changed: `vmbackup` compares
   them with the destination's copy by their MD5, and hides one that
   differs and uploads the file again under the same name
   (`lib/backup/common/part.go`, `key`, at v1.159.0). So under the
   store's prefix, `vm/monitoring/history/` or `vm/monitoring/recent/`,
   with file versions shown, the cut-off run is every hide marker and
   every upload from the moment the marker was hidden, and for a name
   the run both hid and uploaded, its three newest versions are the
   earlier upload, the run's hide marker, and the run's upload. To bring the last
   completed backup back:

   1. delete the hide marker of every file the run hid, the completion
      marker among them;
   2. delete every file version the run uploaded, rather than hiding
      it: a name the run both hid and uploaded, such as a partition's
      `parts.json`, then shows its earlier version again,
      where a hide would take that version back out of the backup;
   3. delete the store's pod; the restore runs again on the lock file
      `vmrestore` left in the data directory, and the store starts on the
      backup as it stood before the cut-off run.

   **The clock**: a hidden version is purged by the bucket's lifecycle
   rule `BACKUP_VERSION_RETENTION_DAYS`, 30 days, after it was hidden
   (storage.md §4). The repair has to come inside those 30 days of the
   cut-off run, or the history it hid is gone. For the recent store,
   whose loss costs a month of detail, the store may start empty
   instead: hide everything under its prefix, then give up its claim,
   `vmsingle-monitoring-victoria-metrics-k8s-stack`, as step 6 does,
   since the claim holds the lock file, and the restore refuses a lock
   with no backup behind it.
8. **Confirm**: the next run's log ends with the backup, and for the
   history with `recorded <n> rows`; both alerts resolve at the next
   evaluation after it.

### 6.3 The pull of OCI's volume and VNIC series failed or is stale

**Trigger: `OciMetricsPullStale` and `OciMetricsPullFailed`**, the
scheduled-job family's two alerts on the CronJob `oci-metrics-pull`,
both `routine` (`conventions.schedule.OCI_METRICS_PULL`,
the rule in §4). `OciMetricsPullFailed`: its last run, scheduled after
its last success, has not succeeded within the 25 minutes a run is cut
off at. `OciMetricsPullStale`: it has not succeeded for an hour and a
half, the one rule for stale over its hourly period
(`conventions.backup.max_age`), or has never succeeded since it was
created that long ago. Either reads the run as a whole, whichever
namespace, `oci_blockstore` or `oci_vcn`, it failed in. The stores may
hold none of OCI's volume and VNIC series since the last success, the
throttled I/O and each VNIC's drops among them. A run reads up to seven
days back from the newest sample the history store holds of each
volume and VNIC, so a gap shorter than that is filled by the first run
that succeeds after it; a longer one is lost, since OCI keeps
one-minute data for seven days.

**Gist**:

1. **Which alert.** `OciMetricsPullFailed` is a run that failed, and
   the steps from step 2 on find why. `OciMetricsPullStale` firing
   without it is a pull no run of which was scheduled after its last
   success, since a run that was is the failed alert's: read the
   CronJob as §6.2's first step does, with `oci-metrics-pull` for the
   job.
2. **Read the last run.**
   `mise x -- kubectl -n monitoring get jobs --sort-by=.metadata.creationTimestamp`
   lists the namespace's runs from the oldest, each named `<job>-<n>`; the
   newest `oci-metrics-pull-<n>` is the last of its name, and
   `mise x -- kubectl -n monitoring logs job/<run>` says which step it
   was in when it failed, each step announced before it starts. A
   metric that meets an error stops alone, logged as `<series> stopped
   <step>`, the series named `<namespace>_<metric>`, and the run goes
   on to the next metric and exits 1 at the end; the steps below say
   what each error is.
3. **A run cut off at its deadline.**
   `mise x -- kubectl -n monitoring describe job <run>` reads
   `DeadlineExceeded`, and the log ends in the step that was running
   when the 25 minutes a run is allowed ran out. What the run wrote
   stays: it writes each day of a metric as it reads it, and the next
   run reads on from the newest sample the history store holds, so the
   first run that completes fills the rest, up to seven days back. A
   run cut off hour after hour is a step that hangs, and the step the
   log ends in names which.
4. **A pod that never started.** It waits on what it mounts: the key's
   Secret, `oci-metrics`, which a SealedSecret the controller cannot
   open never creates, as step 4 of §6.2 says; or the `ConfigMap` that
   carries the program and its settings, whose name is generated (§4).
   `mise x -- kubectl -n monitoring describe pod` names which.
5. **A store did not answer.** The log reads `<series> stopped reading
   the newest <series> the history store holds` or `<series> stopped
   writing the samples of <window>`, and the error it ends in is one of
   reaching the store, such as `URLError(ConnectionRefusedError(111,
   'Connection refused'))`, a `TimeoutError`, or an `HTTPError` naming
   the status. The first is the history store, whose pod is
   `vmsingle-history-<id>`: it is read before anything of a metric is
   asked of OCI, so a run that stopped there on every metric asked OCI
   for nothing. The second is vmagent's import endpoint.
   `mise x -- kubectl -n monitoring get pods` says which is down. A
   store whose pod sits in `Init` is its restore, step 7 of §6.2;
   vmagent is step 4 of §6.4. The pull needs no repair: every run fails
   until both answer, and the first run after that fills the gap, up to
   seven days back.
6. **OCI refused the key** (`NotAuthenticated`, a 401). The key the
   cluster holds is not one the reader's user carries. A mint leaves
   that behind until its ciphertext is applied:
   `credentials derived oci-metrics mint` retires the old key once the
   new ciphertext is written into `Pulumi.k8s-base.yaml`, at
   `sealedSecrets.oci-metrics`, and the commit, the merge and the apply
   are the operator's steps after it. So find what holds the last
   mint's ciphertext before minting again. An uncommitted change to
   that file, in the checkout the mint ran in, is committed. A commit
   that `k8s-base` has not been applied with since, on a branch, in an
   open pull request or on `main`, needs no mint either. Only where
   neither holds it, re-run the mint and commit the file it writes.
   In every case, apply `k8s-base` through the merge chain: every run
   fails until that apply, and the next run after it fills the gap.
7. **OCI refused the request** (`NotAuthorizedOrNotFound`). The
   reader's policy reads the metric namespaces `oci_blockstore` and
   `oci_vcn` of `physical`'s compartment and nothing else
   (credentials.md §3). A request that names neither is refused by the
   policy's condition, as is one for another compartment: compare the
   namespaces and the compartment in the run's settings with
   `conventions`. The settings are the `settings.json` of the
   `ConfigMap` that
   `mise x -- kubectl -n monitoring get cronjob oci-metrics-pull -o jsonpath='{.spec.jobTemplate.spec.template.spec.volumes[?(@.name=="program")].configMap.name}'`
   names. Every request of one namespace refused while the other's pass
   is a policy minted before that namespace was in it. The mint renders
   the policy from the checkout it runs in, so re-running
   `credentials derived oci-metrics mint` from one whose `conventions`
   name the namespace corrects the statement, and rotates the key with
   it: the key the cluster holds is retired once the new ciphertext is
   written into the stack file. So go on as step 6 does: commit the
   stack file and apply `k8s-base` through the merge chain. Until then
   every run fails, in both namespaces.
8. **A target with no sample.** The log ends with a line for each
   target the run wrote no sample of, after every other target was
   written: `no sample of <target> in the window: <why>; <stored>`. The
   target is written as a selector of its series, such as
   `oci_blockstore{node="cp1",volume="boot"}` or `oci_vcn{node="cp1"}`.
   `<why>` is one of:

   -   `OCI returned no series of its OCID`: OCI answered every metric of
       that namespace, and returned no series of that volume or that
       VNIC in any;
   -   `the run read nothing newer than the history store holds`: no
       metric failed, and OCI either returned a series of the target
       that ends at or before the newest sample stored, or was not
       asked, the store holding samples up to the run;
   -   `<n> of the <m> metrics of <namespace> stopped or named no
       resource, each logged above`: those errors come first, and the
       other steps answer them. The line goes on `and OCI answered <k>
       with no series of its OCID` where the rest lack the target.

   `<stored>` is `its newest stored sample is of <time>`, or `the run
   read no stored sample of it` where the history store holds none of
   the last seven days or did not answer, step 5.

   **Either of the first two, with a sample stored less than an hour
   before the line's own time**, is a run that came too soon after
   another, such as one made by hand minutes after a good one: OCI has
   not posted the minutes since. It needs nothing: the next hourly run
   has newer samples to read, or names the target again.

   **Either of them with an older sample, or none**, is a series that
   ended under that OCID, or never began. One that ended is still
   returned while another target's older window reaches it. The third
   reads the same where it says that OCI answered some metrics without
   the target and the log leaves another target of that namespace
   unnamed, since the metrics that ran wrote that one. Where every
   target of the namespace is named, the failed metrics are why.

   The OCID is the one `physical` published for it when `k8s-base` was
   last applied, so a volume replaced since, from the workstation, or a
   node rebuilt since, whose VNIC is new, is one: apply `k8s-base`
   again, which reads the new OCID. A series the log reports `skipping`
   is the replaced resource's old one, which needs nothing. Where the
   OCID is current, OCI has no series for it, and the console's metrics
   page of the volume or of the VNIC says whether it has any.
9. **A series that names no resource.** The log reads `a series of
   <series> carries no resourceId, only the dimensions <names>`: OCI
   answered with series of another shape than the query asks for,
   which groups each metric's series by the volume's or the VNIC's
   OCID. No apply repairs that; the fix is the query in
   `kluster.components.monitoring.oci_pull`, by a pull request, and the
   dimensions the log names are what the new query reads. The runs
   between keep failing for that metric, and the first one after the
   fix merges fills the gap, up to seven days of it.
10. **A plan of `k8s-base` refuses a map**: `physical`'s `volume_ids`
   or `vnic_ids` output holds no OCID for a volume or a node the census
   declares, the state a targeted `physical` apply leaves a resource it
   did not create in. Apply `physical`, then `k8s-base`.
11. **Confirm**: the next run logs every target written and exits 0,
   and both alerts resolve at the next evaluation after it. The history
   store answers `oci_blockstore_VolumeReadOps` for each volume, and
   `oci_vcn_VnicFromNetworkBytes` for each cloud node, up to the run.

### 6.4 A scrape job reports nothing

**Trigger**: `ScrapeTargetDown` or `ScraperDown`, of the scrape-target
family, both held for five minutes
(`kluster.components.monitoring.rules`). The family's third,
`CloudNodesUnreachable`, is §3's. A rule reads only what a scrape
job reports, so a job that reports nothing leaves every rule that reads
it evaluating over no series: silent, whatever it watches. An alert
reads a series of kube-state-metrics over a range: its last value until
this family's alert fires, a scrape interval and its hold after the
last sample, or a reading's window. So a gap in it shorter than that,
as each restart of kube-state-metrics leaves, changes no alert's
verdict (`kluster.lib.monitoring.jobs`), and a longer one is this
family's. While no cloud node answers, the family's alert is
`CloudNodesUnreachable`, ten minutes in, or none where the home has no
internet. Until then, an alert over
these series resolves with nothing said, and one that still holds
afterward fires again once its own hold has passed. The family
watches every job some other alert reads, directly or through the
recording rules it reads, which the program derives from the rules'
expressions. An application's job is watched by the alert its component
declares beside the alerts that read it, through `scraped`
(`kluster.components.apps.metrics`).

-   **`ScrapeTargetDown`**, `routine`, one alert per job, told apart by its `job`
    label: a target of that job whose scrape fails, or no target of it
    listed at all. Step 1 below tells the two apart.
-   **`ScraperDown`**, `urgent`: no target of any job reporting, which is vmagent
    stopped, or none of what it scrapes reaching the recent store.
    While it holds, no `ScrapeTargetDown` fires, since every job is down
    for the one reason. Its readings are step 4.

While every cloud node is out of vmagent's reach, no `ScrapeTargetDown`
fires either: `CloudNodesUnreachable` (§3) is the one alert for all of
their jobs, and pushes after ten minutes in which the home had the
internet. So an outage of the whole home raises neither, however long, and
a job that fails for a reason of its own meanwhile is reported once the
cloud nodes answer again. One that already fires resolves as they stop
answering, for however short a time, and fires again five minutes after
they are back: its issue can read `已恢复` meanwhile, and the new firing
is a comment on it.

A recent store that is itself down stops vmalert from evaluating
anything, which is the cluster's check-in going quiet instead (§4).

How soon an alert fires depends on how the series ended. A failing scrape
writes `up` as 0, and a target that leaves discovery is marked stale,
so either alert fires five minutes after it. A series that ends with
no stale marker is still read for one of vmalert's query steps, five
minutes, after its last sample, so its alert fires about ten minutes
after it. vmagent writes no marker when it stops, which is why
`ScraperDown` fires about ten minutes after vmagent stops.

**Gist**:

1. **Which alert.** `ScraperDown` is step 4. For `ScrapeTargetDown`,
   read `up{job="<job>"}` against the recent store, in Grafana's
   Explore: a target at 0 is listed and failing, step 2; no series at
   all is no target listed, step 3.
2. **A target listed and failing.** The targets of `kubelet` and of `etcd`
   are no pods but the service of that name on each node that runs it,
   which the target's `node` label names. A node that is down is §3's
   `NodeNotReady`. On one that is not,
   `mise x -- talosctl --talosconfig ~/.talos/kluster -n <node address> service <job>`
   gives the service's state and its last events, and `logs <job>` in place
   of `service <job>` its log. The target of `homelab-host` is the node
   exporter of the homelab host, read there (physical/homelab-host.md §7).
   Every other target is a pod, which runs, or ran, and whose metrics
   endpoint does not answer vmagent. The pod is in the job's namespace: `monitoring` for the platform's jobs, but `kube-system`
   for Cilium's and `topolvm-system` for `topolvm-node`, and the
   application's own for a job an application declares.
   `mise x -- kubectl -n <namespace> get pods` shows a pod restarting or
   killed for memory, and `mise x -- kubectl -n <namespace> describe pod
   <pod>` and its log say why. An application's target that reads 0
   from its first scrape while its pod runs is also the scraper refused
   at the port: the policy `scraped` declares beside the scrape,
   `<job>-scraper` in the application's namespace, admits vmagent to the
   metrics port. vmagent's own reading of the scrape is
   its targets page: `mise x -- kubectl -n monitoring port-forward
   svc/vmagent-monitoring-victoria-metrics-k8s-stack 8429`, then
   `http://localhost:8429/targets`, which names the error each target's
   last scrape met.
3. **No target listed.** Service discovery finds nothing for the job. For
   `kubelet` and `etcd`, whose targets are nodes, its `vmnodescrape` is
   gone, and for `homelab-host`, whose targets its scrape object states,
   its `vmstaticscrape`. For any other, its workload is gone or scaled to
   nothing, its pod
   has no address (`Pending`, waiting for a node, §3), or its Service or its
   scrape object is gone. `mise x -- kubectl -n <namespace> get pods,svc` in the
   job's namespace, and the scrape objects in every namespace,
   `mise x -- kubectl get vmservicescrape,vmpodscrape,vmnodescrape,vmstaticscrape -A`,
   name which: an application's scrape is a `vmpodscrape` named after its
   job, in the application's namespace, declared by its component.
   vmagent's `/service-discovery` page, beside the targets page of
   step 2, lists the targets discovery found and dropped. A job whose name changed — a scrape's relabeling, or the
   release the stack is installed as — is watched under the old name
   until the program derives the new one: the names come from
   `scrape_jobs` in `kluster.components.monitoring`, which a change to
   a scrape updates in the same pull request, and an application's from
   the job its `Metrics` states, which names its scrape and its alerts
   together.
4. **No target of any job.** vmagent:
   `mise x -- kubectl -n monitoring get pods -l app.kubernetes.io/name=vmagent`
   and its log, which says whether it scrapes and whether the recent
   store accepts what it writes. What it scraped and could not write is
   buffered on its disk and sent once the store accepts it again.
5. **Repair** in the component that declares the scrape or the
   workload: the chart's scrapes, etcd's, Cilium's, `topolvm-node` and
   `homelab-host`, in `components.monitoring`, which a previewed apply of
   `k8s-base` lands;
   an application's in its own component, which declares its scrape
   through `scraped`, and which a previewed apply of `apps` lands.
6. **Confirm**: `up{job="<job>"}` reads 1 for every target, and the
   alert resolves at the next evaluation. The rules that read the job
   read it again from then on. Those reading a state, such as a node's
   readiness or a CronJob's last success, report what happened
   meanwhile at once. `MetricsDropped` counts the rows a store ignored
   meanwhile. After a gap longer than its 30 minutes its reading holds
   the rows from before the gap too, and a store whose count stands at 10
   or more raises it only at the next row it ignores; the log in §6.1
   step 2 says which rows are new.

**The jobs the family names are checked against the recent store**
whenever an exporter changes: a release of kube-state-metrics,
alertmanager or VictoriaMetrics, or a change to a scrape. `scrape_jobs`
claims which job exports each metric a rule reads by name alone, and
nothing the program declares holds those claims. In Grafana's Explore,
`min by (job) (up)` reads 1 for every job whose targets are all up,
each one `scrape_jobs` names among them; and each of
`count by (job) ({__name__=~"kube_.+", __name__!~"kube_apiserver_.+"})`,
`count by (job) ({__name__=~"alertmanager_.+"})`,
`count by (job) ({__name__=~"vmagent_.+"})`,
`count by (job) ({__name__=~"vmalert_.+"})`,
`count by (job) (vm_rows_ignored_total)` and
`count by (job) ({__name__=~"backup_claim_.+"})` lists the jobs
`scrape_jobs` claims for it and no other. A job that answers and is not claimed is
one whose stopping would silence a rule: its claim goes into
`scrape_jobs` in the pull request that brings the change.

### 6.5 A query the recent store refuses

**No alert leads here**: the refusal is the answer to whoever asked, in
Grafana's Explore, in the store's own `vmui` or as the 422 `curl` reads.
A rule the store refuses is §6.6's.
Every alert is evaluated from this store, so it lends each selector of a
query a bounded part of its memory (`RECENT_QUERY_BOUND` in
`kluster.components.monitoring.memory`), and says what the selector asked
for:

    not enough memory for processing <selector>, which returns <n> data points across <n> time series with <n> points in each time series according to -search.maxMemoryPerQuery=33554432; requested memory: <n> bytes; …

It counts each selector of a query alone, by the series the selector
keeps and the points it is read at, the range over the step.

Either store also refuses what would take the selectors under way at once
past a ceiling of its own, `total available memory for concurrent
requests`: the query then asks for less, for fewer selectors at a time,
or waits for the others to end. The history store has this ceiling alone.

**Gist**:

1. **Ask for less.** The message says which of the two is large. Fewer
   series: name the job, the namespace or the pod in the selector. Fewer
   points: a shorter range or a longer step, which Explore takes as the
   query's `Min step`. Or an aggregate in place of the series:
   `sum(rate(<selector>[5m]))` is counted as one series. One that groups,
   `sum by (namespace) (…)`, is counted as a thousand where it reads that
   many or more, however few groups it returns, so past about 2,000
   points it is refused as well: give it a longer `Min step`, or end it in
   a limit no smaller than the groups it has,
   `sum by (namespace) (…) limit 50`, which is then what the store counts.
2. **`couldn't start executing the request in 10.000 seconds`**, a 429, is
   the other refusal: as many requests as the store runs at once
   (`RECENT_QUERIES_AT_ONCE`) were under way for the ten seconds this one
   waited. Ask again once they end. The rules wait in the same line. A
   query runs until it is answered or for the 30 seconds the store gives
   one, and canceling it in Explore does not end it. So one that runs long
   is left to end, and is narrowed before it is asked again.
3. **What comes near the bound.** `vm_memory_intensive_queries_total` on
   the recent store counts each selector past a quarter of the bound, the
   refused ones among them, and the store's log names the query and its
   bytes:

        log=$(mise x -- kubectl -n monitoring logs deployment/vmsingle-monitoring-victoria-metrics-k8s-stack --since=24h) && grep -c . <<<"$log" && grep 'bytes of memory for processing' <<<"$log"

    The count of the lines read comes first; a read that prints no count,
    or 0, is no reading. No line after it is no such query in the day, or
    since the store last started where that is later: the lines from
    before that are in the log store (§8.7).

**The bound is raised only with the fit it rests on**, which the reason of
the recent store's memory limit states in
`kluster.components.monitoring.memory`: as many queries of one selector as
it runs at once, at the bound, beside its caches and under the threshold
the kubelet slows it from.

### 6.6 A rule whose evaluation keeps failing

**Trigger**: one of two alerts, both `routine`. While a rule's evaluation
fails, an alert it was firing resolves within 80 seconds and one that should
fire does not, and a recording rule writes nothing, which leaves the alerts
over its record silent. A rule counts as failing at a minute where at least
half of its evaluations in the ten minutes up to it failed.

-   **`RuleEvaluationFailing`**, one alert per rule, told apart by the
    `rule` and the `group` it names: the rule was failing at 15 of the last
    30 minutes. One that fails every time raises it about 20 minutes after
    its first failure. It starts at step 1.
-   **`ManyRulesFailing`**: ten rules or more were each failing at 12 of the
    last 60 minutes, which points at the store, or at one change that broke
    them, rather than at so many rules. It starts at step 1 too, and goes on
    to the step the message names that most of the rules share.

**While `ManyRulesFailing` holds, no `RuleEvaluationFailing` fires.** One
that was firing resolves, though its rule may fail still, and one for a rule
that breaks meanwhile waits. Each fires once `ManyRulesFailing` has resolved,
if its rule still fails. So an issue that resolved while `ManyRulesFailing`
stood is closed only once step 1 no longer finds its rule.

One failed evaluation, a restart of vmalert and one of the recent store raise
neither. An outage of the store of twelve minutes or more raises
`ManyRulesFailing` once the store is back, and so do two of eight minutes
within an hour: no rule was evaluated in them.

**These alerts are rules too**, evaluated by the same vmalert against the
same store. A store that refuses some evaluations delays them. One that
refuses or answers none stops them with every other rule, as a stopped vmalert
does, and what reports that is the cluster's check-in, whose rule stops as
well: its timer at Home Assistant expires (§4). A refusal of the queries of
these two alone is reported by nothing. The test that holds the query of every
declared rule under the store's bound is what holds that off.

**Gist**:

1. **Read the error.** vmalert holds the message of each rule whose last
   evaluation failed:

        rules=$(mise x -- kubectl get --raw "/api/v1/namespaces/monitoring/services/vmalert-monitoring-victoria-metrics-k8s-stack:http/proxy/api/v1/rules") && mise x -- jq -r '[.data.groups[].rules[]] | "\(length) rules", (.[] | select(.health != "ok") | "\(.name): \(.lastError)")' <<<"$rules"

    It prints how many rules it read, and then the failing ones alone; a
    read that prints no count is no reading. A rule that fails at some
    evaluations only may be missing from it, and once a store that was away
    is back, every rule is: `ManyRulesFailing` mostly fires then. vmalert's
    log holds the error of each evaluation that failed. For the rule that
    `RuleEvaluationFailing` names:

        log=$(mise x -- kubectl -n monitoring logs deployment/vmalert-monitoring-victoria-metrics-k8s-stack -c vmalert --since=1h) && grep -c . <<<"$log" && grep -E 'rule "<rule>": failed to execute|templating error in rule <rule>:' <<<"$log"

    And for `ManyRulesFailing`, which names none, the last three of any rule:

        log=$(mise x -- kubectl -n monitoring logs deployment/vmalert-monitoring-victoria-metrics-k8s-stack -c vmalert --since=1h) && grep -c . <<<"$log" && grep -E 'rule "[^"]+": failed to execute|templating error in rule' <<<"$log" | tail -n 3

    The count of the lines read comes first; a read that prints no count,
    or 0, is no reading. No line after it is no failed evaluation in the
    hour, or since vmalert last started where that is later: the lines from
    before that are in the log store (§8.7).
2. **`not enough memory`, a 422 naming `-search.maxMemoryPerQuery`**: the
   rule's query is past the store's bound (§6.5). The repair is the query,
   most often one that reads a long range at a short step,
   `[<range>:<step>]`.
3. **The store is busy with other queries**, and the rules that fail are
   whichever asked then, and many at once. It says so in one of two ways.
   `couldn't start executing the request in 10.000 seconds`, a 429: its
   request places were taken for the ten seconds the evaluation waited
   (§6.5, step 2). `not enough memory` with `total available memory for
   concurrent requests`, a 422: the queries under way held the memory. The
   store lists the queries under way, with the text, the address and the
   seconds of each, and it answers this while every place is taken:

        active=$(mise x -- kubectl get --raw "/api/v1/namespaces/monitoring/services/vmsingle-monitoring-victoria-metrics-k8s-stack:8428/proxy/api/v1/status/active_queries") && mise x -- jq -r '"\(.data | length) queries", (.data[] | "\(.duration) \(.remote_addr) \(.query)")' <<<"$active"

    It prints how many it read, and then each; a read that prints no count
    is no reading. An export under way holds a place and is not in the list.
    The repair is what asks them, a dashboard or a script that asks without a
    pause.
4. **A connection refused or timed out** is the store itself, which was
   away: `mise x -- kubectl -n monitoring get pods` shows its pod down, or
   restarting.
5. **Any other message** is the rule's own. Any other 422 is a query the
   store cannot evaluate. `metrics with the same labelset` is an expression
   that yields two results under one label set, which aggregates by too
   little. `failed to expand annotation templates` is an alert whose text
   could not be rendered, for a query in its reading that the store refused,
   say; that alert is still sent.
6. **Repair** a rule in the component that declares it, which the group
   leads to: `kluster.components.monitoring.rules` for the platform's, which
   a previewed apply of `k8s-base` lands, and an application's component for
   its own, which one of `apps` lands.
7. **Confirm**: the first command of step 1 lists the rule no more.
   `RuleEvaluationFailing` resolves about 20 minutes after the last failure
   of a rule that failed every time, and `ManyRulesFailing` within the hour.

## 7. The etcd snapshots' playbooks

What to do when the hourly etcd snapshot or its daily restore-verify
reports on itself. Both are declared in `components.backup.etcd`, in the
`etcd-backup` namespace ([cluster/storage.md](cluster/storage.md) §5):
the snapshot is `siderolabs/talos-backup` as the CronJob
`etcd-snapshot`, and the restore-verify the CronJob
`etcd-restore-verify`, each a free pod the scheduler places on any node.
The commands below run from the
root of the checkout.

### 7.1 The etcd snapshot failed or is stale

**Trigger: `EtcdSnapshotStale` and `EtcdSnapshotFailed`**, the
scheduled-job family's two alerts on the CronJob `etcd-snapshot`, both
`routine` (`conventions.schedule.ETCD_SNAPSHOT`,
the rule in §4). `EtcdSnapshotFailed`: its last run, scheduled after
its last success, has not succeeded within the 15 minutes a run is cut
off at. `EtcdSnapshotStale`: it has not succeeded for an hour and a
half, the one rule for stale over its hourly period
(`conventions.backup.max_age`), or has never succeeded since it was
created that long ago. A run that succeeded is a snapshot uploaded, so
the newest snapshot under `etcd/` is as old as the last success, and a
restore from the bucket loses everything since (storage.md §5). Each
snapshot is whole on its own, so a run that succeeds again needs
nothing from the ones that failed.

**Gist**:

1. **Which alert.** `EtcdSnapshotFailed` is a run that failed, and the
   steps from step 2 on find why. `EtcdSnapshotStale` firing without it
   is a job no run of which was scheduled after its last success: read
   the CronJob as §6.2's first step does, in `etcd-backup` and with
   `etcd-snapshot` for the job. A run the controller could not start
   within ten minutes of its minute is skipped rather than run late,
   and leaves no Job.
2. **Read the last run.**
   `mise x -- kubectl -n etcd-backup get jobs --sort-by=.metadata.creationTimestamp`
   lists the runs from the oldest, each named `etcd-snapshot-<n>`, and
   `mise x -- kubectl -n etcd-backup logs job/<run>` ends in the one
   line a failed run writes, which names the step that failed. The steps
   below go by that line's opening words. A run the kernel stopped writes
   no such line, and
   `mise x -- kubectl -n etcd-backup get pods -l job-name=<run> -o jsonpath='{.items[*].status.containerStatuses[*].state.terminated.reason}'`
   reads `OOMKilled`: the processes outgrew their term above the working
   directory (`components.backup.etcd.PROCESS_MEMORY_MIB`), which `MEMORY`
   adds to the directory's bound. Raise the term, and the limit follows
   it. A directory that filled reads `no space left on device` instead
   (step 9).
3. **A pod that never started.** It waits on what it mounts or reads:
   the Secret `etcd-snapshot`, which Talos writes for the
   `ServiceAccount` of that name; or the writer key's Secret,
   `writer-etcd`, which a SealedSecret the controller cannot open never
   creates: one a cluster without the escrowed key cannot open is
   answered by `credentials derived sealing-key restore` (credentials.md
   §4), and any other by a fresh seal, `credentials derived b2-writer
   seal --only writer-etcd`. `mise x -- kubectl -n etcd-backup describe
   pod` names which. The snapshots' read-only key, `reader-etcd`, is
   never what holds the pod back, since the snapshot does not read it.
   Talos writes the Secret `etcd-snapshot` only for the role and the
   namespace the control planes' machine configuration grants
   (`conventions.ETCD_SNAPSHOT_GRANT`,
   [declarative/physical.md](declarative/physical.md) §2), so a
   `ServiceAccount` that stands with no Secret beside it is outside the
   grant: a `physical` apply puts the grant back.
4. **`failed to get talosconfig` or `failed to create talos client`.**
   The talosconfig in the Secret `etcd-snapshot` did not open. Talos
   writes it again when it renews the certificate, within the last hour
   of its six; a run that fails this way hour after hour is the
   previous step's missing grant.
5. **`failed to take etcd snapshot`.** apid refused or could not be
   reached. `PermissionDenied` is a certificate without the
   `os:etcd:backup` role, the grant of step 3. A connection error is the
   `talos` Service in `default`, through which the client reaches apid
   on a control plane:
   `mise x -- kubectl -n default get endpointslices -l kubernetes.io/service-name=talos`
   lists the control planes Talos keeps behind it on port 50000, and an
   empty list is a Talos with the grant off. An error from etcd itself
   is the member the run reached, and the control planes' etcd is what
   to look at (§3). A line that ends in `no space left on device` is
   none of these, and is step 9's.
6. **`failed to encrypt etcd snapshot`.** One that ends in `no space
   left on device` is step 9's. Otherwise, a recipient did not parse.
   The recipients are the committed escrowed backup generations
   (`src/kluster/lib/state_backend/machine/backup-recipients.txt`),
   which `k8s-base`'s plan refuses with a line that is no recipient,
   with a generation outside the backup window or without the current
   one, so a run that fails this way runs a configuration no plan made.
   Apply `k8s-base` through the merge chain.
7. **`failed to push encrypted snapshot`.** B2 refused the upload. An
   `InvalidAccessKeyId` or `SignatureDoesNotMatch` is a key the cluster
   holds that is not the one `physical` holds, which a `physical` apply
   that replaced the key leaves behind: seal it again with
   `credentials derived b2-writer seal --only writer-etcd`, commit
   `Pulumi.k8s-base.yaml`, and apply `k8s-base` through the merge
   chain. An `AccessDenied` is an object name outside `etcd/`, the one
   prefix the key writes, which is the run's `S3_PREFIX` against
   `conventions.ETCD_SNAPSHOT_PREFIX`. A connection error, a lookup that
   failed, a throttle or a 5xx is B2 out of reach for the two minutes
   the client tries each call (`components.backup.etcd.UPLOAD_ATTEMPTS`),
   and the next hour's run takes the next snapshot. An unfinished upload
   a failed run leaves is cancelled by the bucket (storage.md §4).
8. **A run cut off at its deadline.**
   `mise x -- kubectl -n etcd-backup describe job <run>` reads
   `DeadlineExceeded`. A run streams one snapshot of the database and
   uploads it, which takes seconds at the database's size, so a run cut
   off at 15 minutes is a step that hung, and the log's last line names
   the step it was in.
9. **A working directory that filled.** The log's last line is
   `failed to take etcd snapshot: error reading: … no space left on
   device`, or `failed to encrypt etcd snapshot: … no space left on
   device`: the snapshot and its ciphertext outgrew the in-memory
   directory, whose size is `components.backup.etcd.WORK_SIZE`, half
   the memory nodes.md §1.1 keeps available on a node. The database's
   size is what grew, and every run fails the same way until it shrinks:
   §8.8 finds what fills it and makes its file smaller. Only where the
   part of it in use has outgrown the directory does the bound change,
   which is a change to that budget, or the directory move onto a disk
   other than etcd's.
10. **Confirm**: the next scheduled run logs
   `Uploading <file> to bucket aetf-kluster-backup with key etcd/<file>`,
   its Job reads `Complete`, and both alerts resolve at the next
   evaluation after it.

### 7.2 The etcd restore-verify failed or is stale

**Trigger: `EtcdRestoreVerifyStale` and `EtcdRestoreVerifyFailed`**,
the scheduled-job family's two alerts on the CronJob
`etcd-restore-verify`, both `routine`
(`conventions.schedule.ETCD_RESTORE_VERIFY`, the rule in §4).
`EtcdRestoreVerifyFailed`: its last run, scheduled after its last
success, has not succeeded within the 20 minutes a run is cut off at.
`EtcdRestoreVerifyStale`: it has not succeeded for a day and a half,
the one rule for stale over its daily period
(`conventions.backup.max_age`), or has never succeeded since it was
created that long ago. A run reads the newest snapshot under `etcd/`
back the way a recovery would: its first container, `fetch`, lists the
prefix with the read-only key `reader-etcd` and downloads the newest
snapshot, and the second decrypts it with its own age identity
`etcd-drill`, restores it with `etcdutl` and starts a scratch etcd on
it, which has to answer healthy and hold
`/registry/namespaces/kube-system` (storage.md §5). What it finds wrong
is almost always wrong for every snapshot after it, so the failed alert
is the time from which the snapshots in the bucket are not known to
restore.

**Gist**:

1. **Which alert.** `EtcdRestoreVerifyFailed` is a run that failed, and
   the steps from step 2 on find why. `EtcdRestoreVerifyStale` firing
   without it is a job no run of which was scheduled after its last
   success: read the CronJob as §6.2's first step does, in
   `etcd-backup` and with `etcd-restore-verify` for the job. A run the
   controller could not start within the hour after 04:40 is skipped
   rather than run late, and leaves no Job. A run is a free pod, which
   any ready node can take, and the cluster's check-in reports an
   outage of the nodes on its own.
2. **Read the last run.**
   `mise x -- kubectl -n etcd-backup get jobs --sort-by=.metadata.creationTimestamp`
   lists the runs from the oldest, the verify's named
   `etcd-restore-verify-<n>`, and
   `mise x -- kubectl -n etcd-backup logs job/<run> --all-containers`
   prints the fetch's log and then the run's, and ends in the one line a
   failed run writes, `FAILED <step>: …`, which names the object. The
   steps `list`, `stale`, `name` and `download` are the fetch's, the rest
   the run's, and the steps below go by that step. A run that passed ends
   in `ok: <object>, taken <n> minutes ago, at revision <r> with <k> keys, …`.
   A call to the bucket that failed writes `rclone`'s `ERROR` and `NOTICE`
   lines above the `FAILED` line, naming S3's error code, such as
   `AccessDenied`, `InvalidAccessKeyId` or `SignatureDoesNotMatch`, or the
   network error. `rclone` tries a call that failed on the network or on
   B2's side again by itself, within the bound `kluster.lib.bucket`
   states, before its step fails.
   A container the kernel stopped writes no `FAILED` line, and
   `mise x -- kubectl -n etcd-backup get pods -l job-name=<run> -o jsonpath='{.items[*].status.initContainerStatuses[*].state.terminated.reason} {.items[*].status.containerStatuses[*].state.terminated.reason}'`
   reads `OOMKilled` for the fetch, then for the run: its processes
   outgrew their term above the working directory, `rclone`'s for the
   fetch (`components.backup.etcd.FETCH_PROCESS_MEMORY_MIB`) and the
   scratch etcd's above all for the run (`VERIFY_PROCESS_MEMORY_MIB`),
   which `FETCH_MEMORY` and `VERIFY_MEMORY` add to the directory's
   bound. Raise the term, and the limit follows it. A directory that
   filled reads `no space left on device` instead (step 12).
3. **A pod that never started.** It waits on what it mounts or reads:
   the reader key's Secret, `reader-etcd`, or the identity's,
   `etcd-drill`, each of which a SealedSecret the controller cannot open
   never creates, or the scripts' `ConfigMap`, whose name is generated
   (§4); or an image that does not pull.
   `mise x -- kubectl -n etcd-backup describe pod` names which. Where
   the cluster lacks the escrowed key, `credentials derived sealing-key
   restore` opens both (credentials.md §4). A ciphertext that does not
   open under that key is sealed again: the reader key with `credentials
   derived b2-reader seal`, the identity with `credentials derived
   etcd-drill-age-identity generate`, which draws a new identity and
   writes its recipient, the two committed together.
4. **A refused key.** `FAILED list` above an `rclone` line naming
   `InvalidAccessKeyId` or `SignatureDoesNotMatch` is B2 refusing the
   reader key: a key the cluster holds that differs from what `physical`
   holds, `backup_keys['etcd-reader']`, which a `physical` apply that
   replaced the key leaves behind. Seal it again with
   `credentials derived b2-reader seal`, commit `Pulumi.k8s-base.yaml`,
   and apply `k8s-base` through the merge chain. `AccessDenied` on a key
   B2 accepts is a key restricted otherwise than `physical` declares it.
5. **`FAILED list`** above an `rclone` line naming a lookup, connection or
   timeout error, or a 5xx, is B2 out of reach after `rclone`'s tries; a
   run the next day reads it again. **`FAILED stale`**: no snapshot under `etcd/` is
   named for a time inside the snapshot job's own `max_age`, an hour and
   a half. That is §7.1's finding read off the bucket, and its alerts
   fire too; go there. A listing that is empty altogether reads the
   same way, and §7.1 tells the two apart.
6. **`FAILED name`.** The newest object under `etcd/` is not named
   `etcd/kluster-<RFC 3339 UTC>.snap.age`. `talos-backup` changed how it
   names its objects in a release, or something else wrote into the
   prefix, which the snapshot job's key is the only one able to do. The
   name is what storage.md §5 states and what a recovery takes the newest
   snapshot by, so the release is held back until both read the new
   form.
7. **`FAILED download`.** The listed object did not download. A refused
   download is the reader key's (step 4); a missing one is an object
   hidden between the listing and the download, which the next run
   passes.
8. **`FAILED decrypt`.** The newest snapshot does not open with the
   identity the cluster holds: it is not encrypted to `etcd-drill`'s
   recipient. Either the snapshot job's `AGE_X25519_PUBLIC_KEY` lacks
   the committed recipient, `src/kluster/conventions/etcd-drill-recipient.txt`,
   which `k8s-base`'s plan reads, so the CronJob runs a configuration no
   plan made and an apply of `k8s-base` through the merge chain puts it
   back; or the sealed identity and the committed recipient are two
   different draws. For the second, run
   `credentials derived etcd-drill-age-identity generate`, commit both
   files it writes, let the chain apply `k8s-base`, take a manual
   snapshot,
   `mise x -- kubectl -n etcd-backup create job --from=cronjob/etcd-snapshot etcd-snapshot-manual-<stamp>`,
   and run the verify by hand (step 13). The snapshots taken before it
   stay closed to the new identity, and every one of them still opens
   with the escrowed backup generations.
9. **`FAILED restore`.** `etcdutl` refused the decrypted snapshot,
   usually its hash: the object is corrupt, after `talos-backup`'s own
   check of the stream, in the upload, the bucket or the download. Take
   a manual snapshot and verify again (step 13). A second failure means
   the newest snapshots do not restore, and a recovery takes the newest,
   so the issue is marked as blocking the acceptance (§4).
10. **`FAILED start`.** The scratch etcd exited or did not answer
   healthy within its bound; the lines above the failure are the end of
   its log. Most likely the verify's etcd is a minor behind the
   cluster's after a Talos release: the `ETCD` of
   `docker/etcd-age.conf` moves to the cluster's minor, which renovate
   offers behind the dependency dashboard (renovate.json5), and the
   consumer pin `versions:image-etcd-verify` follows its build.
11. **`FAILED key`.** The restored etcd holds no
   `/registry/namespaces/kube-system`: the snapshot came from a member
   that holds no Kubernetes state, a member reset or rejoined empty,
   since the snapshot is taken from whichever control plane apid
   answers on. Read §8.2 and the members' revisions, which say whether
   a member of the cluster itself is the empty one.
12. **A working directory that filled.** A line ending in `no space
   left on device`, above any of these: the snapshot outgrew the
   in-memory directory, `components.backup.etcd.VERIFY_WORK_SIZE`, which
   holds the decrypted snapshot and the restored member at once. The
   database's size is what grew, and §8.8 finds what fills it and makes
   its file smaller. Only where the part of it in use has outgrown the
   directory does the bound change, and each container's memory,
   `FETCH_MEMORY` and `VERIFY_MEMORY`, moves with it. A run cut
   off at its deadline, `DeadlineExceeded` in
   `mise x -- kubectl -n etcd-backup describe job <run>`, is a step
   that hung, and the log's last line names the step it was in.
13. **Confirm**: a manual run,
   `mise x -- kubectl -n etcd-backup create job --from=cronjob/etcd-restore-verify etcd-restore-verify-manual-<stamp>`,
   reads `Complete` and its log ends in the `ok:` line, and both alerts
   resolve at the next evaluation after the scheduled run that follows.

## 8. The control planes' playbooks

What to do when the control plane's objective is breached, or an
objective's breach sends someone to the control planes' readings for its
cause ([cluster/nodes.md](cluster/nodes.md) §1). The objective's own
readings, quorum and an API server answering, are held to a budget at a
wave's gate (§8.6). Every other reading of the control planes is a
diagnostic: each explains a breach and none is held to a budget, so a
reading that moved is read beside its baseline rather than repaired on
its own. The alerts over them are `EtcdDiskStall` (§8.1),
`EtcdNoLeader` (§8.2), `EtcdStoreFilling` (§8.8) and `EtcdNoWrites`
(§8.9). The readings, the rules that record them and the alerts are
`kluster.lib.monitoring.readings` and `kluster.components.monitoring.rules`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
item 6). The `Control planes` dashboard in Grafana draws every reading
from the history store, each beside the same reading an earlier period
back, the dashboard's variable setting how far. Grafana answers at `mon`
in the primary zone and signs in through the portal alone, which sends
the browser back to that name. The name is reached through the proxy
from outside, and at the `lan` VIP from home, where the resolvers
rewrite it ([declarative/dns.md](declarative/dns.md) §5). The commands below run from the root of
the checkout, and `<node>` is the node the alert carries.

A planned peak moves most of these readings: a bring-up or a rebuild
(§3), a Talos upgrade (§2.1), a Cilium upgrade (§2.2), a wave's land
([cluster/migration.md](cluster/migration.md) §0 rule 6), hath's warm
copy, VolSync's movers at 03:00. A stall that comes during such a peak
is recorded on the work's issue with the reading beside it; one that
comes outside any is what the steps below are for. §8.5 is how the peak
of a bring-up or a rebuild, which no store in the cluster sees, reaches
the history all the same.

### 8.1 etcd is slow

**Trigger: `EtcdDiskStall`**, `routine`, naming the member by its
`node`: a WAL fsync took over a second in the last 5 minutes, which is
what etcd's own `slow fdatasync` warning reports
([declarative/physical.md](declarative/physical.md) §6). Step 2 names
each stall with its time, then steps 1 and 3 find the writer. **Also
when** an objective's breach points at etcd's latency: the member's WAL
fsync and backend commit p99 and its mean apply, on the dashboard's etcd
row, are read beside their baselines.

The fsync and commit p99s are diagnostics against the targets of
etcd's FAQ (nodes.md §1.2 rule 1). A fsync and a commit wait on the boot
volume, which etcd shares with the images, the logs and the claims of
the pods the scheduler places on the node; an apply waits on the
member's CPU as well, so where the disk is quiet it is §8.3's CPU
reading.

**Gist**:

1.  **Read the disk beside etcd.** On the dashboard, the member's node
    on the Disk row: the boot volume's writes, bytes written, mean
    write latency and I/O in flight, its I/O pressure, and OCI's
    throttled I/O. Write latency in tens of milliseconds with tens of
    requests in flight is the volume saturated, the shape of a
    bring-up (nodes.md §1.2); throttled I/O above 0 is the volume held
    to its performance level, which is §8.4.
2.  **Read etcd's own view.**
    `mise x -- talosctl -n <node> logs etcd | grep -E 'slow fdatasync|took too long'`
    names each slow write and each request that waited on one, with
    its time.
3.  **Find the writer.** The volume's writes come from what ran on the
    node at that time: image pulls
    (`mise x -- kubectl get events -A --field-selector reason=Pulling`),
    a pod starting or a claim filling, VolSync's movers. The Load
    classes row's bytes written by class say which class grew; etcd's
    share there is its WAL alone, so its backend's writes show as the
    platform's. An apply that is slow while the disk is quiet is CPU
    instead, which is §8.3.
4.  **Repair**: a peak that was not planned is shaped as nodes.md §1.2
    shapes a planned one, by the pulls the kubelet runs at once, the
    resource operations an apply runs at once and, as for a Cilium
    upgrade (§2.2), the nodes a roll takes at once. A steady writer past the
    figures nodes.md §1.2 rule 2 gives writers other than etcd, which the
    Disk row reads as an upper bound over the hour, goes to the operator
    with the reading, which is how the canon handles a reading that
    contradicts the budget (nodes.md §1.1). A stall that lost quorum or
    failed a deploy run is the control plane's objective breached and
    traced to the boot volume, which goes to the operator as the
    decision to buy disk performance (nodes.md §1.2).
5.  **Confirm**: no fsync over a second on the dashboard's etcd row, and
    the alert resolves at the next evaluation after.

### 8.2 etcd's leader changed or is gone

**Trigger: `EtcdNoLeader`**, at one of two tiers.

-   **`urgent`**: for a minute a member that is read has had no leader,
    and those that have one are no majority of etcd's members: every
    write the cluster makes has stopped, which is the control plane's
    objective breached (nodes.md §1). Step 3 reads why, and two members
    down is §3.6's. A member that is not read, down or out of vmagent's
    sight, says nothing of the quorum: where every member that is read
    has a leader, nothing is raised. The reading says how many members
    were read, and how many of them have a leader.

    **It can fire with the quorum held**, where a member cut off from
    its peers is read and a peer of it is not. The member lists tell the
    two apart, by the loop of §2.7 step 1. Nothing is taken down here, so
    a single list is enough: the quorum is held, and the cut is then step
    3's. The balancer places each call on one control plane, and one
    placed on the member that is cut off reaches none of its peers, so a
    node that prints no list is asked again before the quorum is read as
    lost.

    **It can stay silent on a quorum lost**, since a member's gauge can
    stay at 1 with no leader behind it. A disk that hangs stops etcd
    ahead of the line that sets the gauge, for as long as the write
    hangs, and `EtcdDiskStall` counts a write once it returns; and a
    learner, as a member is from its join to its promotion (§3.1), never
    gives up its leader. Where no member that is read is at 0, this
    alert is silent at both tiers: `ScrapeTargetDown` on `etcd` (§6.4),
    which is `routine`, says where members are not read, or
    `CloudNodesUnreachable` where none on any cloud node is, while the home
    has the internet (§3), and
    `up{job="etcd"}` names them. Where every disk hangs, every member is
    read, so that alert is silent too. A quorum lost behind gauges that
    stay at 1 raises `EtcdNoWrites` instead (§8.9), five minutes after the
    last write. Where a majority of the gauges is
    at 1 beside a member at 0, the `routine` tier alone fires, on that
    member, and the member lists say whether the quorum holds.
-   **`routine`**, naming the member by its `node`: the member has had
    no leader for a minute, while its peers keep the cluster writing.
    The requests its own API server takes fail meanwhile. Step 2 reads
    what each member sees, and step 3 why one is cut off.

A leader change is a diagnostic: the dashboard's etcd row counts each
member's, and steps 1 and 2 read them.

**Gist**:

1.  **A planned move.** A Talos upgrade (§2.1), a change to etcd's
    configuration (§2.7) or a node replacement (§3) moves the leader
    as it restarts each member, and the leader changes it counts are
    expected. A Cilium upgrade (§2.2) restarts no member, and can move
    the leader all the same, by a stall of the leader's disk as the node
    pulls an image. A change while it rolls is expected too.
2.  **Read the members.** `mise x -- talosctl -n <node> etcd status`,
    run against each control plane, reports the leader that member
    sees and its raft term, and
    `mise x -- talosctl -n <node> logs etcd` names each election and
    why. On the dashboard, the etcd row: heartbeat send failures and
    the peer round trip say whether the members reached one another
    in time, and the WAL fsync whether the leader's disk held it back;
    etcd's FAQ names a slow disk as the usual cause of a leader that
    misses its heartbeats, which is §8.1.
3.  **No leader.** A member with no leader is cut off from the others
    or has lost quorum. The members reach one another over KubeSpan:
    the dashboard's Network row shows each member's connected peers and
    whether each node reaches every node's host, and
    `mise x -- talosctl -n <node> get kubespanpeerstatuses` lists each
    peer and whether it is up. Two members down is quorum lost, which
    is §3.6's. A member that does not stay up is neither:
    `mise x -- talosctl -n <node> services` shows `etcd` not `Running`
    and `OK`, and its log says why. Where that is in the member's data,
    §3's step 3 reboots the node, behind its reading of the other two,
    and sends one the reboot does not cure to §3.1.
4.  **Confirm**: §2.7 step 1 passes, with one leader named on every
    control plane and a member list from each, and the alert resolves.
    One leader on every row is not enough: a stuck member goes on naming
    its last with the quorum lost, and §3's step 3 reboots it.

### 8.3 A control plane under pressure

**When**: an objective's breach, or §8.1, points at a control plane's
CPU or its I/O. The node's CPU pressure (some) and I/O pressure (some),
each averaged over 10 minutes on the dashboard's CPU and Disk rows, are
diagnostics (nodes.md §1), read beside their baselines. CPU pressure of
20 % or more is the state in which etcd missed its deadlines (nodes.md
§1). Step 1 finds the class, step 2 what to correct in its CPU, and step
3 the writer.

**Gist**:

1.  **Which class.** On the dashboard's Load classes row, CPU and memory
    used by class on the node, and the CPU and memory limits of the
    pods there. A control plane is budgeted by its allocatable
    (nodes.md §1.1), so the classes are read here, not held to a
    budget.
2.  **CPU.** A pod that uses more than it requests is a workload's
    request to correct, in the `apps` declaration of its own, since the
    scheduler fits requests alone into what the control plane's
    reservation leaves. The control-plane slice grows with what the API
    server is asked: an apply's burst of creates, which the deploy
    chain's parallelism bounds (nodes.md §1.2). The platform is the node less the two, Cilium's agent and the
    controllers among it.
3.  **I/O.** As §8.1 steps 1 and 3: the boot volume's readings say how
    hard it was written, and the node's events what wrote it.
4.  **Confirm**: the reading is back near its baseline.

### 8.4 A boot volume throttled

**When**: OCI's `VolumeThrottledIOs` for a node's boot volume is above
0 on the dashboard's Disk row, read for the cause of a breach (§8.1):
OCI refused I/O to hold the volume to its performance level. The
throttle is a diagnostic (nodes.md §1.2 rule 3). OCI's series reach the
stores through the hourly pull, up to an hour after the minute they
describe (§6.3), so the reading follows the throttling by up to that.

**Gist**:

1.  **When and how hard.** On the dashboard's Disk row, throttled I/O
    per volume beside the node's boot volume writes, and OCI's
    guaranteed IOPS and throughput, which are the volume's live
    performance level: 3,000 IOPS and 24 MB/s for a 50 GB Balanced
    volume (nodes.md §1.2).
2.  **A level below that** is a volume no longer at Balanced, the
    level `components.cloud.nodes` leaves a boot volume at by declaring
    none (nodes.md §1.2).
3.  **Throttling at the level** is a peak past the rate nodes.md §1.2
    rule 3 shapes peaks to: its shaping bounds the pulls the kubelet
    runs at once and the resource operations an apply runs at once,
    and a peak that exceeds the throttle with that shaping in place
    goes to the operator with the reading, as every reading that
    contradicts the budget does (nodes.md §1.1).
4.  **Confirm**: throttled I/O is 0 for an hour and a half.

### 8.5 The peaks the cluster cannot see

**When**: around every run that creates nodes or applies `k8s-base`
from empty, from the moment `physical` holds the control planes'
addresses until the history store runs again: a bring-up, a control plane's
replacement and the worker's (§3.1, §3.2), and the whole-cluster
rebuild (§3.5), whose steps name it. Such a run installs
the monitoring partway through, or replaces a node a store's claim is
bound on, so its first minutes, which carry its peak, reach no store in the
cluster. `perf` (`kluster.scripts.perf`) records them from the
workstation and writes them into the history store afterward
(the design of Aetf/kluster-ops#790).

**Record**, from the root of the checkout that holds `.credentials/`,
in a terminal that outlives the sitting:

    mise x uv -- uv run perf record <file>

-   Every 5 seconds it reads, on each control plane, its hostname and
    then `/proc/pressure/{cpu,io,memory}`, `/proc/diskstats`,
    `/proc/loadavg` and `/proc/meminfo` through Talos, under
    `~/.talos/kluster`, and etcd's metrics through the API server's node
    proxy, under the workstation's kubeconfig,
    `$XDG_CONFIG_HOME/kube/kluster`, once the API answers. It appends
    them to `<file>` and flushes the file after every round.
-   Of etcd's metrics it keeps every family some reading takes as an
    input, found in the readings' own expressions, and whether a member
    leads and was slow to apply.
-   It reads the control planes' addresses from `physical`'s
    `node_private_ips` once, when it starts, under `physical`'s own
    passphrase. A run that replaces the control planes stops it once
    `physical`'s `up` has written their new addresses, and starts it
    again on the same file. Until then an old address can answer as
    another rebuilt node: a node whose hostname is not the name it was
    read for has its files left out, and that is logged.
-   A read that does not answer costs its own rounds alone. One that
    outlasts its round starts again only once it has answered, within
    its bound of 10 seconds, and every other read keeps the 5-second
    cadence. Before the API server answers, each node's
    files are recorded without its etcd. A source's failure is logged
    when it starts and when it ends.
-   Ctrl-C stops it once the reads under way have answered. A recorder
    killed mid-write leaves a line cut off at the end of the file, which
    the next `perf record` on the file drops before it appends, and
    which the import skips.

**Import**, once the history store is running:

    mise x uv -- uv run perf import <file>

-   **It refuses while vmagent holds data queued for the stores.** A
    store that waited in `Init` has its scrapes queued by vmagent until
    it starts, and the import judges where the cluster scraped by what
    the history holds; it reads vmagent's pending data through the API
    server first, and is run again once that has drained.
-   **It leaves out what the cluster scraped.** Two of the cluster's own
    samples of a node's job no more than four scrape intervals apart,
    two minutes, bracket a stretch of its scrape, missed scrapes inside
    it included, and a recorded line inside such a stretch is left out.
    Every other line is written, up to a stretch's first sample and from
    its last.
-   **Each region of the recording is a series of its own.** The lines
    written between two of the cluster's stretches carry
    `recorded_from`, the time the region starts, so a region after a
    stretch never resumes the series of the region before it.
-   **It leaves out what an earlier import wrote**: a line within a
    round, 15 seconds, of an earlier import's sample of the same node
    and job. So a second import of the file writes nothing, and one cut
    off partway, such as by the API server not answering, ends non-zero
    with what it wrote kept; a second run writes the rest, short of at
    most a round where the first stopped.

For each node and job it prints how many lines it wrote and how many it
left out, as scraped and as imported already.

**What the readings show of a recorded period.** Each recorded series
carries the `job` and the `node` the cluster's scrape gives the same
series, and `source="peak-recorder"`, so a reading that takes every
input from the recording, the files above or etcd's metrics, reads a
recorded period as it reads a scraped one, on the `Control planes`
dashboard and in the per-wave gate. A reading that takes an input from
any other source, such as the kubelet's series of a container, lacks
that input over a recorded period and is not read there: a bound on it
has no value, which the gate reads as unread (§8.6). **At a seam, where
the recording meets a new series of the cluster's own scrape** or a new
series of the recording meets the end of the cluster's, neither holds the time from
the last recorded round to the first scrape, or from the last scrape to
the next recorded round, so a count, such as the WAL's syncs over a
second or the leader changes, loses at most what one round of 5
seconds held there. A window of a rate reading, such as a pressure or
the boot volume's writes, that holds the tail of one series and the
head of the other reads both, each at its own rate over its own part
of the window: up to twice the rate, for that one window at each seam.
A node exporter pod the cluster replaces leaves the same seam in the
readings.

**Where the cluster's own series resumes under the labels it had**,
after a gap the recording filled — a gap in its scrape longer than two
minutes with the control planes unchanged, such as the worker's
replacement (§3.2) — a count read by a range query that reaches across
the gap reads the gap's events twice in the first window after the
resume: once from the recording, and once from the cluster's series,
which VictoriaMetrics reads across the gap from its sample before it.
An instant query reads it true outside the window that holds the
resume.

**Confirm**: on the dashboard, the run's window holds every control
plane's CPU and I/O pressure, disk and etcd readings.

### 8.6 A wave's gate

**When**: at the end of each wave's soak (rfc-008 §5.9), before the
next wave's head, and once before Wave A1 over 24 hours of the empty
cluster after the verification gate, which is Wave A1's baseline
([cluster/migration.md](cluster/migration.md) §0 rule 6). `perf gate`
(`kluster.scripts.perf.gate`) is the reading of that rule's route,
workload, memory and scheduling bounds, items 1, 2, 5 and 6, and of item
4's quorum and API server answering; the backups, item 3, and item 4's
failed deploy runs are read beside it (below); and §8.7 is the reading
of the logs it names.

**What the wave's issue records as the wave runs**, each time in RFC
3339 with its zone, such as `2026-12-01T09:30:00Z`:

-   the first land: when the deploy run of its merge begins to apply,
    which is where §8.7 reads the logs from;
-   the cut: when the deploy of the cut's merge ended, which starts the
    window, and the end of the soak, which ends it; for hath, the land's
    `Startup completed successfully` in its client's log starts the
    window instead ([cluster/migration.md](cluster/migration.md) §0
    rule 6);
-   each planned peak inside the window that the gate leaves out, from
    its start to its end: another land's image pulls, a claim streamed
    through the API server, hath's warm copy;
-   each planned stop of a moved application, such as a move of its
    data, from its start to its end, which the gate leaves out as it
    does a peak;
-   each spell the home uplink was down inside the window, as the
    uplink's own record of the window gives them
    ([physical/gateway.md](physical/gateway.md) §3, "The uplink's own
    record of a window"): that record is rows of five minutes, each
    with its seconds of downtime, so a spell runs from the start of the
    first row with downtime to the end of the last. The gate leaves it
    out of every line. Every objective but the control plane's is
    judged while the uplink is up. The control plane's holds through
    such a spell too, but the gate reads nothing of the control plane
    while its scraper cannot reach it, which is every spell of the
    uplink down: vmagent is held at the home site
    (declarative/cluster-infra.md §1 item 6). Over such a spell
    every API server's `up` is 0 and every etcd member's series stale,
    whatever the control plane did, so the gate leaves the spell out of
    the control plane's lines as well, and nothing judges the control
    plane there;
-   each deploy run of the wave that failed, with its cause: a fault of
    the control plane, which stops the next wave (rule 6 item 4), or
    another.

**Run**, from the root of the checkout, once an hour and a half has
passed since the soak ended, which is as late as OCI's throttle series
lands in the history (`readings.OCI_WINDOW`):

    mise x uv -- uv run perf gate \
        --window <window start>/<soak end> [--exclude <start>/<end>]... \
        [--uplink-down <start>/<end>]... \
        --baseline <start>/<end> [--baseline-exclude <start>/<end>]... \
        [--baseline-uplink-down <start>/<end>]...

An interval is two times joined by `/`. The window starts where the
wave's issue records it does: at the cut, or, for hath, at its land's
`Startup completed successfully` (above). `--baseline`,
`--baseline-exclude` and `--baseline-uplink-down` are the previous
wave's `--window`, `--exclude` and `--uplink-down`, which the first line
of its run printed. An `--exclude` is a planned peak or a planned stop,
and an `--uplink-down` a spell of the uplink down, that the wave's issue
records. The empty
cluster's reading has no soak before it, so it names its own window as
`--baseline`.

-   **It refuses**, exiting 1 with nothing judged, an `--exclude` or an
    `--uplink-down` that does not overlap its window, a window
    or baseline that ended less than an hour and a half before, and an
    API server or a store that does not answer.
-   **It reads the history store** through the API server's service
    proxy, under the workstation's kubeconfig, and logs each query
    before it runs it: one or more for each reading and each stretch of
    either window, where a stretch is a part of the window between its
    exclusions and its spells of the uplink down.
-   **Each bound holds as `kluster.lib.monitoring.readings` says it
    holds over a window**: in every window of the reading inside a
    stretch, the worst one judged, a window that reaches into an
    exclusion or a spell of the uplink down counting for neither side. A count holds as an absence
    over the whole of each stretch. A bound that passes a glitch is
    judged by its spells, each run of its windows outside the limit, and
    breaches on a spell longer than the glitch allows, on a second spell
    starting within the glitch's time of the one before it on the same
    member, or on a spell still open where the window ends
    ([cluster/migration.md](cluster/migration.md) §0 rule 6).
    Item 4's quorum and API server answering hold **throughout**: each
    is read through the excluded peaks and planned stops of the window
    and of the baseline beside it, since the control plane's objective
    holds at every moment, and is read over neither's spells of the
    uplink down, which no line reads.
-   **A bound with no value on a control plane**, over any part of a
    stretch, is unread there, and an unread bound fails as a breach
    does: a member down, an exporter unscraped or a longer gap in the
    history reads the same way. A gap short enough for rule 6 to read
    across, between two values inside the limit, is not unread; a gap
    beside a value outside the limit, or at a stretch's start or end,
    is. Rule 6's bounds across the cluster are read there rather than
    per control plane: the pods left unscheduled; item 1's route
    readings, which are each route's errors and the 99th percentile of
    each route's time; item 2's workload readings, which are each
    application's container's restarts within 2 hours, each container's
    kills for memory, each Deployment, StatefulSet and DaemonSet short
    of its ready replicas, and the errors of the gate's ExternalAuth
    check and the 99th percentile of its time; and item 4's quorum and
    API server answering. Each series is judged by its own values,
    a reading is unread only where none of its series has a value, and
    a series that only the baseline holds decides nothing.

**What it prints**: the run's command line first, then a line per bound
per member, with the reading's record, the member, how it is taken, the
value and when, the baseline's value, the limit with the canon's phrase,
and `held`, `BREACHED` or `UNREAD` with the times it has no value. A
bound that passes a glitch prints each spell, the window's and the
baseline's, and a breach names the spell it is at. A line per series of
each diagnostic follows, its mean and its maximum beside the baseline's,
which decides nothing, and so does a line per series a budget does not
bind, such as a platform container's restarts. It exits 0 where every
bound held, and 3 where any was breached or unread.

The control plane's two lines are taken `worst throughout`. Inside a
peak or a planned stop each prints what the control plane did there:
quorum lost, or no API server answering, is `BREACHED` at its time.
Over a spell of the uplink down neither prints a value, as no other line
does: the spell is cut out of the window, and an `UNREAD` the line
prints names a gap outside it. A `BREACHED` on the API server's line
within a scrape round of a spell's end is the spell named short: the
uplink came back late in its last row, and the scraper's next round
still failed. The run is made again with the spell's end past the
scraper's first good round. Recorded as an `--exclude` instead, such a
spell reads as every API server unanswered, `BREACHED`, though the
control plane may have held throughout; on the quorum's line it reads
`held` up to about seven minutes, the reading's window and the gap the
gate reads across, and `UNREAD` past that.

**Read beside it**, over the same window: the backups less the same
exclusions, and the deploy runs over the whole window, its excluded
peaks, planned stops and spells of the uplink down included, since the
control plane's objective holds at every moment:

-   **The backups, item 3**: the alert issues of the backup-freshness
    and scheduled-job families in the ops repository, which hold where
    none was opened over the window; and each database's `Cluster` at
    the soak's end, whose `ContinuousArchiving` condition reads `True`
    where its WAL archive is current.
-   **The deploy runs, item 4**: the failed runs the wave's issue
    records, which hold where none failed on a fault of the control
    plane. A run's cause is the operator's judgment on the run's log,
    which no store holds, so the gate leaves it to this record.

**Record** the output whole on the wave's issue, and what was read
beside it. A breach or an unread bound stops the next wave and goes to
the operator with its line; the baseline's lines and the diagnostics'
decide nothing.

### 8.7 A wave's logs

**When**: twice for each wave ([cluster/migration.md](cluster/migration.md)
§0 rule 6), each time from the wave's first land. At the cut's
verification, the logs are read from the first land to the moment of
reading. At the end of the soak, before the next wave's head, they are
read from the first land to the soak's end, which is the wave of rule
6: its excluded peaks, and the stretch between the land and the cut,
included. A pod starts at its land, so what its `initContainers` and
its first start logged falls before the cut, and a failure logged
during a planned peak is a failure all the same. The first land is the
time the wave's issue records for §8.6.

**The log store is where the cluster's side is read.** It keeps every
line a container writes for 31 days, whatever became of its pod or its
run ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1
item 6), so a reading takes each moved pod's containers from it over
the whole span at once, a pod replaced or evicted since the first land
and each run before a container's current one included. The kubelet is
read beside it for two things: a check of the store's counts against
its own, on each container it still holds, and what the store does not
hold, below, for which the kubelet stays the source.

A container read from the kubelet, or a peer device, whose reach, below,
is shorter than the span is read again in between, at intervals no
longer than its reach, each read from where the one before it ended, so
that every stretch of the span is read; or the line that fills its log
is fixed first, which lengthens its reach for every later read. Such a
pod is read before anything planned deletes or replaces it, since the
kubelet's files of it go with it: a deploy that changes its pod
template, a restart or a delete by hand, a drain of its node, and
whichever of them makes a line's fix live. A pod lost with no plan
leaves the stretch that goes to the operator, below.

**What is read**: every container of each pod the wave moved, in each
namespace its applications run in, its `initContainers` and each
container's previous runs included; and, where a moved application is a
peer of devices the operator runs, what each such device logs of it.

**The cluster's side**, from the root of the checkout that holds
`.credentials/`, with `kub` and `physical` as §3.1 defines them, `tal`,
`ip_of` and `WORKER` the setup of physical/gateway-cutover.md §8.1,
`<first land>` in RFC 3339, in UTC and ending `Z`, and `<end>` the same
form of the reading's end: the moment of reading at the cut's
verification, and the soak's end at the end of the soak. A reader
reaches the store through the API server's service proxy, at the
store's Service, `vlsingle-logs`, on the port it serves its queries at,
9428 (`kluster.components.monitoring.logs`). `vl` sends it one query,
in the query language of `VictoriaLogs`, at its endpoint for queries,
`/select/logsql/query`, and prints its answer, a JSON object per line.
The endpoint, the query language and the fields the agent records on
each line are those of the pinned release, `VictoriaLogs` v1.55.0:
`docs/victorialogs/querying/README.md` and `docs/victorialogs/logsql.md`
there, the agent's collector,
`app/vlagent/kubernetescollector/collector.go` and `processor.go`, and
its reader of the kubelet's files, `app/vlagent/tail/`.

    vl() { kub get --raw "/api/v1/namespaces/monitoring/services/vlsingle-logs:9428/proxy/select/logsql/query?query=$(mise x -- jq -rn --arg q "$1" '$q | @uri')"; }
    vl '* | first 5 by (_time) | fields _time, kubernetes.pod_name, kubernetes.container_name'
    vl '_time:[<first land>, <end>) kubernetes.pod_namespace:="<namespace>" | stats by (kubernetes.pod_name, kubernetes.container_name, kubernetes.container_id) count() lines, min(_time) first, max(_time) last'
    vl '_time:[<first land>, <end>) kubernetes.pod_namespace:="<namespace>" | delete kubernetes.pod_labels.*'

Grafana reads the same store, away from the workstation: in Explore, the
data source `VictoriaLogs`, with a query as `vl` takes it. It asks for the
span the page is set to, which a `_time` in the query only narrows, and
shows the newest 1,000 lines, or up to 10,000 where its options say so. So
it serves a look at a line, and a wave's reading and its counts are taken
with `vl`, whose answer holds every line.

-   **The store's reach** is its oldest line, which the first query
    prints with the four after it. It reaches back 31 days, less where
    its bound on disk dropped its oldest day sooner, and a store that
    started empty at a node's replacement (§15.2) holds nothing from
    before it started. A line's `_time` can be a JSON line's own time
    field (below), so where the oldest line stands apart from the
    rest, from a container that stamps its lines itself, it is that
    container's stamp rather than the store's reach, which is then the
    oldest of the rest. A line printed with its `_time` alone is of a
    node's kernel log, below. Where the reach is later than the span's start, the
    stretch between the two is not in the store.
-   **Each run of a container is a `kubernetes.container_id`**, the
    runtime's ID of that run, which the agent records on each line
    beside the pod's namespace and name and the container's name. The
    second query lists every run of every container of the namespace's
    pods that logged inside the span, however many runs there were,
    with its count of lines and the times of its first and last.
-   The third prints the lines, each with its `_time`, its `_msg`, its
    `output_stream`, `stdout` or `stderr`, and the pod, its node and
    address, the container and the run it came from, in no particular
    order. It leaves out the pod's labels, which the agent records on
    every line too. A line that is a JSON object is kept as its
    members: its message as `_msg`, and the rest, a level among them,
    as fields of their own beside it. A line in the format of `klog`,
    the logging library of Kubernetes' own components and of many Go
    programs, is kept the same way: its `level`, `INFO`, `WARNING`, `ERROR` or `FATAL`, its
    `thread_id` and its `source_line` as fields, and the text after
    them as `_msg`. So the level of a line the agent split is in its
    `level` field, or the field its JSON names, and its `_msg` holds no
    header; every other line, plain text or `logfmt`, is `_msg` whole,
    and its level is read there. A filter for the levels at warning or
    above reads both, a `level` where there is one and `_msg` where
    there is none, beside the namespace's filter of the third query:

        (level:i(warn*) OR level:i(err*) OR level:i(crit*) OR level:i(fatal*) OR level:i(panic*) OR (level:"" (i(warn*) OR i(err*) OR i(crit*) OR i(fatal*) OR i(panic*))))

    It takes `WARNING` and `error` as levels, and `WARN …` and
    `level=error …` from `_msg`, and leaves a split line at `INFO` or
    `debug` out whatever its `_msg` says. A line that reports a failure
    at a lower level, under a word or number of its own, or in a field
    of another name, such as a JSON `severity`, which neither half of
    the filter reads, is read beside it. A line's `_time` is the time the runtime stamped on it,
    or a JSON line's own time field where one parses.
-   `_time:[<a>, <b>)` takes the lines from `<a>` up to `<b>` and not
    including it, and `[<a>, <b>]` includes `<b>`. Adding
    `kubernetes.pod_name:="<pod>"` to a query reads one pod.

**A node's kernel log is in the store too**, beside the containers': what
the kernel of each node reports, a disk's failed write or a process it
killed for memory, and what Talos writes there of itself. It is no part of
a wave's reading, and is asked for by node:

    vl '_time:1d {file="/var/log/kernel.log",node="<node>"} | sort by (_time) | fields _time, _msg'

-   A line carries `file`, always `/var/log/kernel.log`, `node`, the
    node's name, and `_msg`, the line as Talos wrote it:
    `kern:     err: [<time>]: <message>`. The first word is who wrote it,
    `kern` for the kernel and another, `user` most often, for a program.
    The second is the level, which is in no field of its own. A message of
    several lines is as many lines in the store, the later ones without
    the opening. It has none of the `kubernetes.` fields, so no query
    above that names a namespace returns it.
-   **`_time` is when the agent read the line, and `[<time>]`, in the
    text, is when the kernel said it.** An agent reads a line within
    seconds of Talos writing it, which is within 15 s of the kernel's. But
    a node's first agent reads the whole file at once, up to 5 mebibytes
    that can reach back days, and one that was away reads what it missed,
    all at the moment of reading. An agent that was killed sends the last
    minute's lines again, and one that starts while its node cannot reach
    the API server sends all since its last save again at each try. So
    lines with the same text, `[<time>]` included, are copies of one line,
    whatever their `_time`, and a moment is asked for by its text, in UTC
    as Talos writes it, with no bound on `_time`:

        vl '{file="/var/log/kernel.log",node="<node>"} "<YYYY-MM-DDTHH:MM>" | sort by (_time) | fields _time, _msg'

-   Talos starts a new file at 5 mebibytes and keeps the one before it,
    which a node's first agent does not read. What the store lacks is read
    on the node while either file holds it, with `<address>` as below:

        tal -n <address> read /var/log/kernel.log
        tal -n <address> read /var/log/kernel.log.1

**What the store does not hold** is every line no agent read, that an
agent or the store dropped or lost, or that the store's retention let
go, and it is read from the kubelet, while the kubelet still holds it.
Its instances:

-   **The lines `LogsDropped` counts lost** (§15.1). Each firing is in
    the metrics store's `ALERTS` series, which vmalert writes at every
    evaluation, delivered by the issue leg or not (§4), and
    which the store keeps 31 days. It is read through the API server's
    service proxy, as `perf gate` reads the history store
    (`kluster.scripts.perf.gate`), from the first land to `<alerts end>`,
    36 minutes past `<end>` or the moment of reading, whichever is
    earlier, since a loss in the span's last minutes fires after it:

        kub get --raw "/api/v1/namespaces/monitoring/services/vmsingle-monitoring-victoria-metrics-k8s-stack:8428/proxy/api/v1/query_range?start=<first land>&end=<alerts end>&step=5m&query=$(mise x -- jq -rn --arg q 'max_over_time(ALERTS{alertname=~"LogsDropped|IssueLegCheckIn",alertstate="firing"}[5m])' '$q | @uri')"

    The answer holds a series for each job, node and reason of
    `LogsDropped` that fired, with a point for each five minutes it was
    firing in, and the series of `IssueLegCheckIn`, a rule that always
    fires (§4), which has a point in every five minutes the series were
    written in. A point of `IssueLegCheckIn` stands for the five
    minutes before it, and the first evaluation after a stretch with
    none reads the alert's 30 minutes back over it, so up to four
    missing points in a row are covered. Of a longer run, the part from
    its start to 30 minutes before its next point is one this reading
    does not cover, and goes as a stretch no read reached. The minutes
    after the last point, less than a step, are no such stretch. A firing of `LogsDropped` lost lines inside the stretch
    from 36 minutes before its first point, the alert's window of 30
    minutes, a scrape and the step, to its last point. Under
    `log-agent`, they are lines of the containers on the series' node,
    or of its kernel log, above; under `log-store`, the store's log names
    them (§15.1). Those containers are read from the kubelet over that
    stretch. Where the answer holds no series of `LogsDropped` and leaves
    no such stretch uncovered, the store and its agents lost no line they
    count.
    The firing's alert issue in the ops repository is where it is
    answered (§15.1).
-   **A run no agent read**, whole or its last lines. An agent learns of
    a run from the API server, which names the latest run of each
    container of a pod that exists. So a run is not in the store where it
    started, and another followed it or its pod went, all while its node
    was cut off from the API servers or its agent was not running. A run
    the agent was reading when it stopped lacks what it wrote from then
    on, where another followed it or its pod went before the agent was
    back. A container of a pod that started inside the span has had one
    run more than its `Restart Count`, which `describe pod` gives, so a
    count of runs the second query lists that is smaller names a run to
    read from the kubelet. A run that logged nothing is listed by no
    query either, which the kubelet's read of it tells apart.
-   **An ephemeral container**, which the agents do not read.
-   **A file an agent skipped.** An agent goes from the file it was
    reading to the run's live file, and passes over any file rotated
    between the two. After a stop it finds the file it was reading
    under the name the first rotation gave it. The second rotation
    compresses that file, and the agent then leaves the rest of it
    unread, with a warning that opens `skipping log file`. A run the
    agent holds no position in, such as one that started while the agent
    was not running, is read from its live file on, and its rotated files
    are passed over with no warning.
-   **What was only in memory when an agent or the store was killed**,
    at its memory limit or with its node. An agent saves its position in
    a file while the lines before it can still be in its memory, on
    their way to the store or to its buffer on disk. While the store is
    away, each of its senders holds one block until the store answers,
    so what a kill loses then is the first lines the agent read after
    the store went, however long ago that was. The store writes what it
    has taken to disk every 5 seconds. A graceful stop loses neither.
-   **A line ignored for its fields**: the agent ignores one that passes
    2 mebibytes once its pod's fields are added to it, and the store the
    lines of a container that bring more than 2,000 field names into one
    block. Each logs a warning that opens `ignoring`.
-   **The stretch before the store's reach**, where its oldest line is
    later than the span's start.

`LogsDropped` reports the first of these alone: no counter moves for any
other. The agents and the store log what they skip and ignore, and each
of their starts, and the store holds those lines as it holds any
container's. The query has no upper end, since an agent that stopped
inside the span can start, and log what it skipped, after `<end>`:

    vl '_time:>=<first land> kubernetes.pod_namespace:="monitoring" kubernetes.container_name:in("vlagent", "vlsingle") ("starting vlagent" OR "starting VictoriaLogs" OR "skipping log file" OR "before being fully read" OR "ignoring") | sort by (_time) | fields _time, kubernetes.pod_node_name, _msg'

-   A `skipping log file` names the container's file, and the lines it
    lost are read from the rotated files on the node, below, while the
    kubelet keeps them. One that names `/var/log/kernel.log` is of the
    node's kernel log, above.
-   `before being fully read` counts the files the agent held a position
    in whose run is no longer its container's latest, or whose pod is
    gone, and names one. A run that ended before the stop and was read
    whole counts too, while the kubelet keeps its file, so it says where
    to look and not that a line is missing.
-   A `starting vlagent` is the end of a time its node had no agent, and
    a `starting VictoriaLogs` of one with no store. The runs that wrote
    around it, and those that wrote as the store went where it was away
    at the time (§15.1 dates that), are the ones the counts below are
    taken of first, since a file passed over with no warning, and what
    was in memory, show there alone.

From the kubelet, with the same setup:

    kub -n <namespace> get pods -o wide
    kub -n <namespace> describe pod <pod>
    kub -n <namespace> logs <pod> --all-containers --prefix --timestamps --since-time=<first land>
    kub -n <namespace> logs <pod> -c <container> --previous --timestamps --since-time=<first land>

-   `get pods -o wide` lists the namespace's pods with the node each
    runs on, and `describe pod` gives each container's `Restart Count`,
    those of `initContainers` included.
-   `--all-containers` reads `initContainers`, the containers and any
    ephemeral container, and `--prefix` names the pod and container on
    each line. `--since=<duration>` is the same bound written back from
    now.
-   `--previous` reads the run before the current one, for each
    container whose `Restart Count` is above 0. A container that
    restarted more than once since the first land has lost from the
    kubelet the runs before that.
-   **The kubelet's reach**: the kubelet keeps a container's current
    run and the one before it, on the node the pod runs on, each as a
    live file and the files it has rotated out of it, up to the
    kubelet's bound on their size and number. `kubectl logs` returns
    the live file alone. Where the first line a read returns for a
    container is later than the start of the span, the run's rotated
    files are read on the node:

        tal -n <address> ls -l /var/log/pods/<namespace>_<pod>_<uid>/<container>
        tal -n <address> read /var/log/pods/<namespace>_<pod>_<uid>/<container>/<file>

    `<address>` is the node's, `ip_of <node>` for a control plane and
    `$WORKER` for the worker, and `<uid>` is the pod's,
    `kub -n <namespace> get pod <pod> -o jsonpath='{.metadata.uid}'`.
    `ls` lists the live file and the rotated ones beside it, and `read`
    prints one, through `gunzip` for a name ending `.gz`. Each line of a
    file is the runtime's record: the time it was written, then
    `stdout` or `stderr`, then `F` for a whole line or `P` for a part of
    one that the next line continues, then the text. So the lines
    before the span are left aside by their time, and a filter written
    for `kubectl logs` output is rewritten for this form. A pod deleted
    or replaced since the start of the span took the kubelet's files of
    its runs with it, and a run that wrote more than the kubelet keeps
    has lost its oldest lines there. So the first line of the oldest
    file read marks where the container's reach on the kubelet started,
    at the latest.

**The counts against the kubelet** check the store on each run the
kubelet still holds, a container's current run and the one before it:
the lines the kubelet's read of the run returned, `--previous` for the
one before, against the store's lines of the same run from the first of
those lines to the last, both ends included:

    kub -n <namespace> get pod <pod> -o jsonpath='{range .status.initContainerStatuses[*]}{.name} {.containerID} {.lastState.terminated.containerID}{"\n"}{end}{range .status.containerStatuses[*]}{.name} {.containerID} {.lastState.terminated.containerID}{"\n"}{end}'
    kub -n <namespace> logs <pod> -c <container> --timestamps --since-time=<first land> > <file>
    kub -n <namespace> logs <pod> -c <container> --previous --timestamps --since-time=<first land> > <file>
    grep -c -v -E '^[^ ]+ ?$' <file>
    vl '_time:[<first line>, <last line>] kubernetes.container_id:="<container ID>" | stats count() lines'
    vl '_time:[<first line>, <last line>] kubernetes.container_id:="<container ID>" | pack_json as row | uniq by (row) | stats count() lines'

-   The first command prints, for each container, its name, the ID of
    its current run and the ID of the run before it, which is empty
    where it has none; the agent records the same ID on each line.
-   The two reads are the current run's and the run before it, each to
    a file of its own. The kubelet's count is of the lines that hold
    text after their time, which `grep` counts in the file a read
    wrote, once the read succeeded. `<first line>` and `<last line>` are the times on the
    first and last of those lines.
-   Equal counts show the store holding that run's lines over the
    stretch. These differences are the agent's own and leave the store
    whole. The agent sends no empty line, which is why the kubelet's
    count leaves them out. A JSON line whose own time field stands
    apart from the runtime's time can fall outside the stretch in the
    store and inside it on the kubelet, which comparing the lines at
    the stretch's ends shows. A current run's newest lines reach the
    store when its agent delivers them, at once while the store
    answers and from its buffer after a spell it did not, so a count
    short at that end is taken again. And the store can hold a line
    twice: the agent saves its position in each file once a minute and
    at a graceful stop, so an agent that ended any other way read again
    from the position it last saved, about a minute back; and an agent
    sends a block again whose answer it never received. Where the store
    counts more, the last query counts the run with each line held twice
    taken once: it packs every field of a line, its `_time`
    among them, into one value and counts the distinct values, so a line
    that differs from another in any field stays a line of its own. Two
    JSON lines alike in every member, within one tick of their own
    clock, are the one thing it counts once.
-   Any other shortfall, the store's count, or its count with each
    line taken once, below the kubelet's, means the store does not hold
    that container whole: it is read from the kubelet as the store's
    gaps are, above, and what the kubelet no longer holds of it is a
    stretch no read reached.

**The peers' side** is read on each device, over the same span. For
syncthing, each device that shares a folder with the moved instance
gives two readings: its own log, and the errors it lists for each
folder it shares with the instance. Both are in the device's interface,
under Actions, Logs and each folder's failed items, and in its REST
API, with `<key>` the API key the interface shows under Actions,
Settings, General, and `<GUI URL>` the address it is served at:

    curl --noproxy '*' -sS --fail -H 'X-API-Key: <key>' '<GUI URL>/rest/system/log?since=<first land>'
    curl --noproxy '*' -sS --fail -H 'X-API-Key: <key>' '<GUI URL>/rest/folder/errors?folder=<folder ID>'

-   `/rest/config/folders` lists each folder's ID beside the devices it
    is shared with, which names the folders shared with the instance.
-   Each entry of the log carries its time, its `level` and its
    message.
-   The log the REST API returns is a bounded number of the most recent
    entries, kept in memory since syncthing last started on the device,
    so its first entry marks where its reach started. A device that
    keeps a log file or a journal is read there too, where that reaches
    further back.
-   A folder's errors are what the device failed to scan or pull at the
    moment of reading, so each reading takes them afresh.

Another application with such peers is read the same way: what each
device logs of it over the span, and the errors the device holds
against it.

**A read that failed is no reading.** A command that exits non-zero,
or a REST call that answers anything other than `200`, has read
nothing, and a filter runs only over a read that succeeded: a filter
over a refusal or an empty input finds no line, which is not a clean
log.

**What counts as a line**: every line at warning level or above, and
every line that reports a failure at any level, a log that carries no
level included; on a peer, every folder error too. Lines that differ
only in their time, or in the request, file or identifier they name,
are one line where one fix or one reason covers them all, within one
container or one device, with how many there were and the first and
last time.

**Record**, on the wave's issue, at each reading:

-   the store's reach, and each `LogsDropped` firing inside the span,
    by its job, node and reason and its first and last point, or that
    none fired;
-   each container read, by pod and container, with its runs, each by
    its ID with its count of lines, and each count against the kubelet,
    the two figures and the stretch they cover;
-   each container read from the kubelet and each peer device read, each
    with where its reach started; and, where that is later than the end
    of the read before it, or than the span's start for a first read,
    the stretch between the two, which went unread;
-   each line kept as it was logged, and with it either **explained**,
    with the reason it needs no fix, or **fixed**, with a pointer to
    the merged fix and to the read after it went live that shows the
    line gone. A line whose fix is filed and not yet live is neither.

A reading with no line records that, with the reaches. A line left
neither explained nor fixed stops the next wave as a breach does, and a
stretch no read reached stops it as a bound with no value does
([cluster/migration.md](cluster/migration.md) §0 rule 6). The next head
waits until no such line is left and every stretch a read can still
reach is read. A stretch no read can reach any longer, one the store
does not hold whose pod is deleted or replaced or whose lines the
kubelet rotated out, or a peer's log emptied, goes to the operator with
what the wave's issue records of it, as a breach does.

### 8.8 etcd's store is filling, or full

**Trigger: `EtcdStoreFilling`**, on the largest of the members' database
files. etcd counts that file against its quota whole, the free pages
inside it included, and the file never shrinks by itself (nodes.md §1.2).

-   **`routine`**: a file over `128Mi`, half of the largest one the hourly
    snapshot has room for. Nothing has stopped yet. The restore-verify
    stops first, at about 220 MB (§7.2 step 12), and the snapshots at
    `256Mi` (§7.1 step 9).
-   **`urgent`**: a file over half of the quota. The snapshots have
    stopped, and a writer in a loop can fill the rest in minutes.

**At the quota the first member to reach it raises etcd's `NOSPACE`
alarm**, and every member then refuses each write until the alarm is
disarmed: `kubectl` prints `etcdserver: mvcc: database space exceeded`.
The alert reads the same before the alarm and under it. `EtcdNoWrites`
(§8.9) is what says that the quota was reached, and step 1 shows the
alarm. Under it reads are answered and what runs keeps running,
but the API's objects stay as they were last written. A node that goes
down still reads `Ready`, none of its pods is placed again, and a
controller that holds a lease loses it and restarts until the disarm. The
store grows no further.

**Gist**:

1.  **Read the members.**

        mise x -- talosctl -n <cp1>,<cp2>,<cp3> etcd status

    prints a row for each: `DB SIZE` is the file the quota counts, and
    `IN USE` the part of it that is not free. The sizes are decimal, so
    `128Mi` reads 134 MB and `256Mi` 268 MB. The dashboard's etcd row draws
    both over time. `ERRORS` names each alarm that stands, on every row
    alike: `alarm:NOSPACE` for this one, with the ID, in decimal, of a
    member that reached the quota, which is no fault of that member's.

    An `alarm:CORRUPT` names a member whose data differs from its peers',
    which is §3.1's "A fault in what EPHEMERAL holds". That sitting comes
    first, with `alarm:NOSPACE` beside it or without: under `CORRUPT` etcd
    refuses every delete and compaction as well, so step 2 would wait for
    nothing, and step 5 would lift the alarm with the member still at
    fault. Where both stood, come back to this step after that
    sitting's disarm.

    `IN USE` close to `DB SIZE` says that what fills the store is still
    there, and a defragmentation would return next to nothing: step 2
    first. `IN USE` far under it says that a compaction has freed the room.
    Without the alarm that is a burst that has passed: go to step 3. Under
    the alarm the writer is only held back, and it fills the store again
    after the disarm: name it first, by the query of step 2, and then go to
    step 3.
2.  **Find what fills it, and wait for the compaction.**

        m=$(mise x -- kubectl get --raw /metrics) && grep '^apiserver_resource_size_estimate_bytes' <<<"$m" | sort -g -k 2 | tail -n 5

    prints the kinds whose objects take the most room, by the API server's
    own estimate.

    -   *They come near `IN USE`*: objects pile up.
        `mise x -- kubectl get <kind> -A --sort-by=.metadata.creationTimestamp`
        says which and since when, and the surplus is deleted. The alarm
        refuses a delete that begins with a write: that of any pod, of a
        namespace, of a custom resource definition, and of an object that
        holds a finalizer. Every other delete passes. What it refuses is
        deleted after the disarm, as step 5 says. Where nothing is
        surplus, step 6 follows.
    -   *They come to far less*: the rest is revisions of objects written
        over and over.

    **The writer** is named by a query in Grafana's Explore, which counts
    the bytes sent to be written, those the alarm refuses too:
    `topk(5, sum by (group, resource) (rate(apiserver_request_body_size_bytes_sum{job="apiserver", verb=~"create|update|patch"}[15m])))`
    names the kind. Where no kind stands out, small patches rewrite a large
    object, and `etcd_requests_total{job="apiserver", operation=~"create|update"}`
    in the same query counts the writes instead. `leases` stand high there
    in any cluster, and are not what is looked for. Then
    `mise x -- kubectl get <kind> <name> -n <namespace> -o yaml --show-managed-fields`
    on one of its objects names the writer. It is stopped, a Deployment by
    `mise x -- kubectl -n <namespace> scale deployment/<name> --replicas=0`,
    and corrected in its declaration. The alarm refuses that command as it
    refuses the writer, so under the alarm the command follows step 5.

    **The room comes free at the next compaction**, when `IN USE` falls
    and `DB SIZE` stays. Without the alarm that is the API server's,
    within 10 minutes. The alarm refuses that one, and etcd's own frees
    the room within about 20 minutes of the last write. etcd counts the
    freed pages only at a commit after the compaction, and under the alarm
    commits are few, a delete or an Event that expires, so `IN USE` can go
    on reading the old figure. Once the wait is over,

        mise x -- kubectl delete events -A --all

    drops what the API server drops after an hour in any case, and shows
    the fall. Where it prints `No resources found`, that hour is over, and
    `IN USE` may never move: go on to step 3, and the first member's
    defragmentation shows the fall in its `DB SIZE`. A `DB SIZE` that stays
    means that the objects fill it, where their kinds came near `IN USE`
    above, and step 5 says how they go. Where they did not, no compaction
    has run, and the leader's flag is read again.

    The leader alone runs etcd's own compaction, and only with
    `--auto-compaction-retention` on its command line, which §2.7 step 4
    prints. A leader without the flag hands over to a member that has it:

    -   `mise x -- talosctl -n <leader> etcd forfeit-leadership` gives the
        lead to the first other member that
        `mise x -- talosctl -n <leader> etcd members` lists.
    -   Where that member has no flag either, it is rebooted first, once
        §2.7 step 1 passes with no error but the alarm, by
        `mise x -- talosctl -n <cp> reboot`. The `--drain` of §2.7 is left
        out, since its cordon is a write. The node's pods stay down until
        after the disarm: the Cilium agent writes the node's new boot id
        as it starts, and exits where that write is refused. etcd and the
        API server come back without it. Grafana may be among those pods,
        so the writer is named before the reboot. The lead moves once
        `etcd status` lists the member again and names one leader on
        every row.

    A member that takes the lead compacts within about a minute, once its
    etcd has run for 10 minutes.
3.  **Take a copy.** Past `256Mi` the bucket holds no newer snapshot:

        (umask 077; mise x -- talosctl -n <cp1> etcd snapshot ~/.talos/kluster-etcd-before-defrag.snapshot)

    It holds the cluster's Secrets, so it is deleted once step 7 has
    passed.
4.  **Defragment one member at a time, the leader last**, each once all
    of §2.7 step 1 passes, with no error but the alarm:

        mise x -- talosctl -n <cp> etcd defrag

    It prints nothing, and returns once the member's file is rebuilt. Until
    then the member answers no client, so the requests its own API server
    takes wait. It stays a voter, and the other two go on committing. That
    lasts about a second at 30 MB in use, and 20 to 45 seconds at 1 GiB, at
    the boot volume's rates (nodes.md §1.2), and the copy it writes can
    raise `EtcdDiskStall` for the node. The next member follows once
    `mise x -- talosctl -n <cp> service etcd` reads `HEALTH OK` and
    `etcd status` shows this one's `DB SIZE` close to its `IN USE`. The
    leader hands over before its turn, by the `forfeit-leadership` of
    step 2, until `etcd status` names another on every row.
5.  **Disarm**, only where step 1 read the alarm, and once every member's
    `DB SIZE` is far under the quota, or as far as the objects of step 2
    leave it:

        mise x -- talosctl -n <cp1> etcd alarm disarm

    One command clears it for the cluster. Ahead of the compaction and the
    defragmentation it cures nothing: the alarm is back at the next write
    that does not fit. The writer that step 2 named is stopped now, before
    anything else.

    Where objects fill the store, the disarm opens only the room between
    `DB SIZE` and the quota, and that room goes to the deletes step 2 put
    off. Each of them writes its object once more before it goes, so they
    run in batches whose objects are smaller together than the room, ten
    minutes apart, which lets the API server compact between them. Where
    the alarm comes back all the same, the cure starts at step 1 again,
    with more room than before. Once the last of them is gone, the wait of
    step 2 and then step 4 make the file smaller.
6.  **Where the objects all have to stay**, the backup's directories are
    made larger (§7.1 step 9), and the `routine` threshold follows them.
    A store past half of its quota has the quota raised too, once writes
    pass again, to 4 GiB at most: `quota-backend-bytes` in `cluster.etcd`
    (`components.talos.control_plane_patch`), which each member takes at
    its node's reboot, by §2.7. EPHEMERAL, 16 GiB, then still holds the
    file and the copy a defragmentation writes. Under the alarm the room
    the disarm needs is made first by deleting the Events, by the command
    of step 2, then waiting as step 2 does, and by steps 3 to 5.
7.  **Confirm**: step 1 prints no error, and each member's `DB SIZE` under
    134 MB, or under the threshold step 6 moved; and
    `mise x -- kubectl -n kube-system get lease kube-controller-manager -o jsonpath='{.spec.renewTime}{"\n"}'`,
    run twice some seconds apart, prints two times, so writes pass. After
    an alarm, `DB SIZE` is read again ten minutes later and has not grown:
    a writer missed in step 2 fills the store again. The alert resolves
    about 5 minutes after the last member's defragmentation, alarm or none,
    so it confirms nothing about the alarm. Snapshots that had stopped are
    confirmed by §7.1 step 10 and §7.2 step 13.

### 8.9 No write has landed

**Trigger: `EtcdNoWrites`**, `urgent`: for five minutes no member of etcd
that is read has applied a put. Every node and every controller renews a
lease every few seconds, so this is never a quiet cluster: every write it
makes has stopped, which is the control plane's objective breached
(nodes.md §1). It can fire with the quorum held, as `EtcdNoLeader` can
(§8.2), where the one member that is read is cut off from its peers. Step 1
tells the causes apart, and where each is cured.

What runs keeps running, and `kubectl get` answers with the objects as they
were last written. So a node that goes down still reads `Ready`, none of
its pods is placed again, and every alert read off the API's objects,
`NodeNotReady` and `WorkloadShort` among them, keeps its last verdict until
writes pass. No scheduled job starts either, and the `Stale` alerts that
follow, `AuthCanaryStale` first, are this one's.

**No control plane is rebooted, and no etcd restarted, before step 1 has
named the cause.** etcd compares its data with its peers' as it starts, and
exits where any differs. So a healthy member that restarts beside one whose
data is at fault stays down until that one is down too. Its log then ends
in `found data inconsistency with peers`, which is no fault of its own.

**Gist**:

1.  **Read the members**, each by itself and under a bound:

        for n in <cp1> <cp2> <cp3>; do echo "$n"; timeout 20 mise x -- talosctl -n "$n" etcd status || echo "$n: no row"; done

    A member whose etcd does not run never answers, and holds up a call
    that names the others with it. An alarm on any row decides, even where
    the other two print no row:

    -   *`alarm:CORRUPT` under `ERRORS`, behind a `memberID`*: the data of
        that member, its ID in decimal, differs from its peers'. §3.1's "A
        fault in what EPHEMERAL holds" makes that member again and lifts
        the alarm, and comes first where `alarm:NOSPACE` stands beside it.
        Its reading 1 says what a member that prints no row is.
        An `alarm:CORRUPT` with no `memberID` beside that one adds nothing:
        it is raised while a member is down.
    -   *`alarm:CORRUPT` with no `memberID`, and no other*: no two of the
        members compared agreed, so nothing says whose data is at fault.
        Nothing is reset then. Each member's log names the peers it
        differed from when it last started, by their addresses, under
        `found different hash values from remote peer`, and whose data is
        kept is decided on the issue.
    -   *`alarm:NOSPACE` alone*: the store reached its quota, which is §8.8.
    -   *No alarm, and a row with no leader, or fewer than two rows*: a
        member is cut off, or the quorum is lost, which is §8.2's step 3
        to tell.
    -   *None of these*: the rows are read again a minute later. A
        `RAFT INDEX` that moves says that etcd is asked and refuses:
        `mise x -- talosctl -n <cp1> logs etcd` names the error under
        `failed to apply request`. One that stands on every row says that
        nothing reaches etcd, or that a member is stuck, which is §2.7
        step 1's to tell. Where that passes, no API server reaches etcd:
        `mise x -- talosctl -n <cp1> containers -k` shows what became of
        `kube-apiserver` on that node, and
        `mise x -- talosctl -n <cp1> logs -k <ID>`, with the `ID` it
        lists, says why it ended. That goes on an issue, with what last
        changed the API server: its release (§2.9), or `cluster.apiServer`.
2.  **Confirm**: §8.8's step 7 reads the controller manager's lease twice,
    and two different times say that writes pass. The alert resolves within
    a minute of the first write.

## 9. The databases' playbooks

What to do when a database's restore drill reports on itself. A
database is declared through `database` on the application base
(`kluster.components.apps.database`,
[declarative/workloads.md](declarative/workloads.md) §4), in its
application's namespace: the CNPG `Cluster` named after it, its
archive in the databases' bucket under its server name — its own name
by default, or `server_name` when set —
`cnpg/<namespace>/<server_name>/` ([cluster/storage.md](cluster/storage.md)
§5), and its drill, the CronJob `<name>-restore-drill` in the same
namespace. How a database itself comes back from its archive is §3.8.
The commands below run from the root of the checkout, with `<namespace>`
and `<name>` the database's.

### 9.1 A database's restore drill failed or is stale

**Trigger: `DatabaseRestoreDrillStale` and
`DatabaseRestoreDrillFailed`**, the scheduled-job family's two alerts
on the drill's CronJob, which the alert's `namespace` and `cronjob`
labels name, both `routine`, which the database shape declares beside
it from the drill's `ScheduledJob`,
`kluster.components.apps.database.drill_job` (the rule in §4).
`DatabaseRestoreDrillFailed`: its
last run, scheduled after its last success, has not succeeded within
the hour a run is cut off at. `DatabaseRestoreDrillStale`: it has not
succeeded for one and a half of its periods, a period being the longest
month, or has never succeeded since it was created that long ago. A run
recovers a throwaway cluster, `<name>-drill`, from the newest base
backup in the database's archive and the WAL after it, with the
database's image, extension images, libraries and placement, on a claim of `local` made for
the run; checks that it has left recovery, that a table of the
application's holds rows and that the application's extensions are there;
and removes it, its claim with it, whatever happened, a TERM at the run's
deadline included. The throwaway cluster archives nowhere, so a run
never writes to the database's archive. What a run finds wrong is wrong
for the archive a recovery would read, so the failed alert is the time
from which the database's backups are not known to restore. A run that
passes says that the archive restores, and not that the run's recovery
reached the archive's end: one the store cut short still holds rows
(cluster/storage.md §5). The database itself, made again, is read for that
(§3.8).

**Gist**:

1. **Which alert.** `DatabaseRestoreDrillFailed` is a run that failed,
   and the steps from step 2 on find why.
   `DatabaseRestoreDrillStale` firing without it is a job no run of
   which was scheduled after its last success:
   `mise x -- kubectl -n <namespace> get cronjob <name>-restore-drill`
   shows whether it is suspended, and its last schedule. A run the
   controller could not start within the hour after 04:00 on the first
   of the month is skipped rather than run late, and leaves no Job.
2. **Read the last run.**
   `mise x -- kubectl -n <namespace> get jobs --sort-by=.metadata.creationTimestamp`
   lists the runs from the oldest, and
   `mise x -- kubectl -n <namespace> logs job/<run>` holds a `FAIL:`
   line for each check that failed, each naming what it could not read
   or what it found, or, for a run that passed, ends in
   `passed: <database> recovered, <table> holds <n> rows`. The steps
   below go by those lines.
3. **A pod that never started.** It waits on the drill's `ConfigMap`,
   whose name is generated (§4), or on an image that does not pull;
   `mise x -- kubectl -n <namespace> describe pod` names which.
4. **`FAIL: <name>-drill could not be applied: …`, `FAIL: the pods of
   <name>-drill could not be listed: …`.** The API refused the drill,
   and the rest of the line is `kubectl`'s reason. `Forbidden` is the
   drill's role, `<name>-restore-drill`, which its CronJob runs as: read
   it with `mise x -- kubectl -n <namespace> get role <name>-restore-drill -o yaml`
   against what the component declares. A refusal by the operator's
   admission webhook is the drill's manifest, `cluster.json` in the
   `ConfigMap` the drill's pod mounts, which a CNPG release no longer
   accepts: the line names the field, and the component's manifest
   follows the release. A refusal naming
   `ValidatingAdmissionPolicy 'database-restore-drill'` is the policy
   that holds the name, labels, annotations and `inheritedMetadata` of a
   drill's cluster to the drill's manifest
   ([declarative/workloads.md](declarative/workloads.md) §4): the rest of the line names the name or the map of the cluster
   that differs from the manifest, read against the parameters the policy
   holds the drill to, `mise x -- kubectl -n <namespace> get configmap <name>-restore-drill-admission -o yaml`,
   where every key but `account` and `name` is a map the policy holds,
   one `<key>=<value>` line per entry. Parameters that differ from
   `cluster.json` are an apply that stopped before it updated the
   CronJob, whose runs still mount the earlier manifest (§4), and the
   next apply that completes ends that; or, with no such apply, a
   `ConfigMap` changed outside the program. A manifest that matches them
   and is refused all the same is a cluster changed on its way to the
   policy: the operator's webhook runs before it, so a release that
   adds a label to a `Cluster` there makes the policy refuse every drill,
   and the drill's manifest, which the parameters are derived from,
   follows that release. An expression the server cannot evaluate
   refuses the drill too.
5. **`FAIL: <name>-drill did not become ready`.** The recovery did not
   finish inside the run's wait, and the run printed the throwaway
   cluster's status below the line before removing it. Run a drill by
   hand (step 10) and watch it with
   `mise x -- kubectl -n <namespace> get cluster,pods -l cnpg.io/cluster=<name>-drill -w`;
   the operator's log,
   `mise x -- kubectl -n cnpg-system logs -l app.kubernetes.io/name=cloudnative-pg`,
   and the recovery pod's, `<name>-drill-1-full-recovery-…`, say where
   it stops.
   -   **A recovery pod that cannot read the archive**: the store's
       credential is the Secret `<name>-backup`, the namespace's writer
       key sealed with the account's region beside it, which a
       SealedSecret the controller cannot open never creates.
       `credentials derived b2-writer seal` seals the key
       (credentials.md §4.1 stage 12).
   -   **No base backup to recover**: `mise x -- kubectl -n <namespace> get backups`
       lists those taken in this cluster, and where the archive holds
       none, none of them is `completed`. One that stays neither
       `completed` nor `failed` waits for an archive that takes no WAL:
       Barman ends a base backup with `pg_backup_stop` and leaves its
       `wait_for_archive` at the default, which waits until PostgreSQL
       has archived the WAL the backup needs
       ([barman 3.19.1, `stop_concurrent_backup`](https://github.com/EnterpriseDB/barman/blob/release/3.19.1/barman/postgres.py#L1341-L1346),
       the release the pinned plugin's sidecar carries). What is repaired
       is the archiving, which the database's `ContinuousArchiving`
       condition reports and the log of its `plugin-barman-cloud` container
       explains, and the backup then ends by itself.
       Where none was asked for, the database's own `ScheduledBackup`,
       `<name>`, is what to read.
   -   **A pod pending**: no node of the database's architecture, which
       the database and the throwaway instance are both held to, is there
       with room for a second instance of the database's size: its
       requests, and its claim in the node's thin pool. For an `amd64`
       database that node is the worker. The drill waits for room it does
       not make.
   -   **An instance that does not start**: the throwaway cluster runs
       the image, mounts the extension images and preloads the libraries the database's declaration
       names, so an instance that starts on the database and not here
       is a database changed outside the program.
6. **`FAIL: <name>-drill has no primary`.** The cluster reported ready
   and no pod of it carries `cnpg.io/instanceRole=primary`: a release of
   the operator that labels its pods otherwise, which the drill's
   selector follows.
7. **`FAIL: <database> does not answer in <name>-drill-1: …`.** The run
   stopped before its checks: the recovered instance refused the
   query, and the rest of the line is `psql`'s reason. A database that
   does not exist is a `Drill` or a database name the component no
   longer agrees with, not a recovery that failed. `Forbidden` is the
   drill's role, which lets `psql` run in `<name>-drill-1` alone: a
   primary the operator named otherwise.
8. **`FAIL: <name>-drill is still in recovery`, `FAIL: <table> holds no
   rows`, `FAIL: the extension <extension> is missing`, and the lines of
   a query that failed, `FAIL: whether <name>-drill left recovery could
   not be read: …`, `FAIL: <table> could not be read in <database>: …`
   and `FAIL: the extensions of <database> could not be read: …`, whose
   rest is `psql`'s reason.** The recovered database is
   not the one the application uses. Read the same query on the
   database itself,
   `mise x -- kubectl -n <namespace> exec <name>-1 -c postgres -- psql -U postgres -d <database> -tAc '<query>'`:
   where the database answers as the drill expects, its backups do not
   hold what it holds, and the issue is marked as blocking the
   acceptance (§4), since its archive is what a recovery reads. Where the
   database answers as the recovered one did, the application renamed the
   table or dropped the extension in a release, and the component's
   `Drill` follows it.
9. **A run cut off at its deadline**, `DeadlineExceeded` in
   `mise x -- kubectl -n <namespace> describe job <run>`. A recovery
   slower than the run's wait ends in step 5's line instead, since the
   wait stops ten minutes short of the deadline. The deadline is an
   hour from the pod's start, which counts its time pending and pulling
   its image, so a pod that started late, or checks and a removal that
   outran the ten minutes left them, end here; the line
   `FAIL: the run was stopped by SIGTERM …` says the run had started,
   and the deadline is `drill_job`'s. A run
   that was stopped still removes the throwaway cluster, and a removal
   that failed writes `FAIL: <name>-drill could not be removed`: read
   `mise x -- kubectl -n <namespace> get cluster <name>-drill`, and
   remove one that is left with
   `mise x -- kubectl -n <namespace> delete cluster <name>-drill --cascade=foreground`,
   which removes its claim before it. Until it is gone it holds a
   second copy of the database's requests on its node and of its claim in
   that node's pool.
10. **Confirm**: a manual run,
   `mise x -- kubectl -n <namespace> create job --from=cronjob/<name>-restore-drill <name>-restore-drill-manual-<stamp>`,
   reads `Complete` and its log ends in the `passed:` line, and both
   alerts resolve at the next evaluation after the CronJob records a
   success, which
   `mise x -- kubectl -n <namespace> get cronjob <name>-restore-drill -o jsonpath='{.status.lastSuccessfulTime}'`
   reads.

## 10. The applications' playbooks

What to do when an application's own alerts fire: those on its
scheduled jobs, which report on themselves, and those on its metrics.
§10.6 to §10.8 are what an application asks of the operator with no alert.
Each alert is declared by its application's component, in a namespace the
component declares: a scheduled job's beside the scheduled-job family's
rules over it (§4), and a metric's through `scraped`, beside the
`ScrapeTargetDown` that watches the job it reads (§6.4). The commands
below run from the root of the checkout.

### 10.2 The gate is open, or its canary failed or is stale

**Trigger: `GateOpen`, `GateOpenAtHome`, `AuthCanaryStale` and
`AuthCanaryFailed`**, which Authelia's component
(`kluster.components.apps.authelia`,
[declarative/cluster-infra.md](declarative/cluster-infra.md) §2) declares
beside the CronJob `auth-canary` in the namespace `auth-canary`.

`GateOpen` and `GateOpenAtHome`, both `urgent`: within the last hour, the
gate let a request through to the canary's target. Each is the alert of one
road the canary asks on: `GateOpen` of the road from outside, on
`internet-gw`, and `GateOpenAtHome` of the one at home, on `lan-gw`. Below,
a road's alert is that one. It is read at the gateway, off what each
Envoy's router counts of the target: a request sent to it, one waiting for
a connection to it, or one that found no endpoint of it. The gate stands
ahead of the router and answers for itself a request it refuses and one
whose check failed, so neither is counted. A run that never reached the
gate is not counted either. A request it counts was let through, whatever
came back for it. One such request is right: an administrator's, signed in.
The alert fires within about two minutes of the request, or within about
six where the Envoy was first read, or read again after a gap, in the five
minutes before it. It resolves about an hour after the last one.

**An Envoy vmagent does not read is hidden from it.** vmagent reads the
cloud nodes' Envoys from the home site, over the path their requests to
the portal and the target take. A node whose gate is open and whose path
home is cut lets the canary's request through to a target it cannot
reach: the run is answered `503` or `504`, and `GateOpen` stays silent.
So `GateOpen`'s silence clears the gate only where `up{job="cilium-envoy"}`
was 1 for every cloud node throughout the time in question, and that of
`GateOpenAtHome` where it was 1 for the worker.

A request an Envoy took before vmagent first read it, or while its
scrape had stopped for more than five minutes, is not read. A request
it takes within five minutes of that first reading, or of its scrape
resuming, raises the alert only once those five minutes have passed. The
next one that Envoy lets through after them is read as usual.

`AuthCanaryStale` and `AuthCanaryFailed`, both `routine`, are the
scheduled-job family's two alerts on the CronJob, from its
`ScheduledJob`, `kluster.components.apps.authelia.AUTH_CANARY`.
`AuthCanaryFailed`: its last run, scheduled after its last success, has
not succeeded within the minute a run is cut off at. `AuthCanaryStale`:
it has not succeeded for one and a half of its five-minute periods.

A run requests the canary's path, `/canary`, with no credential, from a pod
at home, twice at once: from outside and at home. The path is a static
responder in the same namespace, behind a route of its own whose filter is
the session form of the gate, asking the portal in `serving-system` across
namespaces through the portal's `ReferenceGrant`, as every gated route
does. Two Envoys answer:

-   **From outside**, at the portal's public name. The request goes
    out over the home uplink to Cloudflare, and through the balancer to the
    Envoy of one cloud node, which asks the portal at home. The visitors of a
    gated route at the cluster's front are answered by those Envoys too.
-   **At home**, under the same name at the LAN VIP. The worker's Envoy
    answers it, as it answers every client at home, and asks the portal on
    its own node. It answers a gated route on `media-gw` or, for the
    internet, at the home site's front on `wan-gw` as well, where no run
    asks: a gate missing on one of those alone raises none of these alerts.

A run passes where both are refused, by a `401` or a `302` to the portal. A
failed run is any other answer on either road, or none, and every gated
route rides the same filter, so the failed alert is the time from which no
gated route is known to refuse a request that carries no session.

**While the worker is down no run is made, and none of these alerts is
evaluated**, since the canary and the monitoring are held there. The
cluster's missed check-in is what tells of it (§4), and until the worker is
back a gated name answers `403` at the cluster's front, and nothing at the
home site's front or at home.

**A fault on one cloud node fails some runs and not others**, since the
balancer picks a node for each connection: `AuthCanaryFailed` comes and
goes, and the runs that pass between were answered by another node.
`GateOpen` stays up between them, since a node that answers one run of
the hour holds it up for the hour.

A request that nothing answers is made again for about half a minute
within the run, and so is one answered `408`, `429`, `500`, `502`,
`503`, `504`, `522` or `524`, so a run that fails on one of those saw it
last. Every other answer is read at once.

**Gist**:

1. **Which alert.** `GateOpen` or `GateOpenAtHome` is step 3, at once,
   whatever else fires. `AuthCanaryFailed` is a run that failed, and the
   steps from step 2 on find why. `AuthCanaryStale` firing without it is a
   job no run of which was scheduled after its last success:
   `mise x -- kubectl -n auth-canary get cronjob auth-canary` shows whether
   it is suspended, and its last schedule. A run the controller could not
   start within half a minute of its time is skipped rather than run late,
   and leaves no Job.
2. **Read the last run.**
   `mise x -- kubectl -n auth-canary get jobs --sort-by=.metadata.creationTimestamp`
   lists the runs from the oldest, and
   `mise x -- kubectl -n auth-canary logs job/<run>` ends each road with a
   line, `auth-canary: outside:` or `auth-canary: home:`, that says `ok`,
   or `FAILED` and what came back. The steps below go by those lines, and
   which road failed says whose Envoy to read: a cloud node's from outside,
   the worker's at home. Both failing the same way is most often the
   portal, or the route they share. A run that
   `mise x -- kubectl -n auth-canary describe job <run>` shows as
   `DeadlineExceeded` was cut off, and its pod deleted with it. The log
   store keeps its lines (§8.7), and the steps below go by them. Where it
   holds none, the pod never started, or no agent read its log, and
   `mise x -- kubectl -n auth-canary get events` tells the two apart for
   the hour the API server keeps an event. A `Started` event of the run's
   pod is a run whose log no agent read, most often because its node's log
   agent was not running (§8.7). Without one, the other events say what
   held the pod back. A run cut off by a loss of the home uplink can leave
   neither a log nor an event, its node being away from the API servers
   too, and is step 7's.
3. **`GateOpen` or `GateOpenAtHome`: the gate is open.** The canary's path
   was served without a sign-in, and every gated route those Envoys answer
   is to be taken as serving unauthenticated too: for `GateOpen`, to the
   internet; for `GateOpenAtHome`, to everybody on the home's network and to
   every pod of the cluster, and to the internet for a route on `wan-gw`.
   - **Whose request.** An administrator who opened the canary's path
     signed in, within the hour, made the one request that is no open
     gate. Anything else, and anything in doubt, is taken for one.
   - **Stop the gated applications first**, from the root of the
     checkout. They are the namespaces that hold a route with the gate's
     filter, the canary's own aside:

         routes=$(mise x -- kubectl get httproute -A -o json) && mise x -- jq -r '[.items[] | select(any(.spec.rules[]?.filters[]?; .type == "ExternalAuth")) | .metadata.namespace] | unique - ["auth-canary"] | .[]' <<<"$routes"

     A read that prints no namespace is no reading. All of them are
     stopped, whichever road the alert names: every Gateway takes the filter
     from the same operator, and the worker's Envoy answers the internet too,
     on `wan-gw`. For each one,
     `mise x -- kubectl -n <namespace> get deployments` prints the count
     each Deployment had, which step 8 gives back, and
     `mise x -- kubectl -n <namespace> scale deployment --all --replicas=0`
     stops them. `mise x -- kubectl -n <namespace> get pods` then lists
     no pod of theirs. They stay stopped until step 8 holds.
     An alert about a stopped application, `RouteErrors` (§13.6) for its
     route among them, is the stop's.
   - **Hold `apps`.** An apply that changes a stopped Deployment starts
     it at its declared count, and every merge starts the deploy chain:
     `mise x -- gh workflow disable deploy.yml --repo Aetf/kluster`. The
     hold stops no run already made.
     `mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status --jq 'length, (.[] | select(.status != "completed"))'`
     prints how many runs it read, then each one that is not over, and a
     count of 0 is no reading. Once each of those has ended, read the
     stopped Deployments again. No apply of `apps` runs from a checkout
     either until step 8 holds.
   - **Which nodes.** The alert's road says whether it is a cloud node or
     the worker. In Grafana's Explore,
     `max by (instance) (increase({__name__=~"envoy_cluster_upstream_(rq_total|rq_pending_total|cx_none_healthy)", job="cilium-envoy", envoy_cluster_name=~".+/auth-canary_auth-canary-target_8080"}[1h]))`
     is above 0 for each Envoy that let a request through. An Envoy at 0
     let none through that vmagent read, which says nothing where
     nobody asked it, or where its `up{job="cilium-envoy"}` was not 1
     throughout the hour.
   - **Why.** `mise x -- kubectl -n auth-canary get httproute auth-canary -o yaml`
     shows whether each of the two Gateways accepted the route with the
     filter on it, and
     Cilium's version is held to the gate's floor
     (declarative/cluster-infra.md §2), below which a filter whose target
     is not declared is dropped from the route rather than closing it.
4. **`FAILED — answered 403`: the gate fails closed, most often because
   the portal did not answer it.** Every gated route the node serves then
   refuses everyone, the signed-in included. At home alone, it is the
   worker's Envoy that cannot reach a portal on its own node; from outside
   alone, it is a cloud node's path home. Read the portal with
   `mise x -- kubectl -n serving-system get pods,endpoints`, then
   `mise x -- kubectl -n serving-system logs deploy/authelia`. A pod that
   does not start waits in `wait-authelia-redis` for its sessions' Redis
   (§13.3 step 2), or names a Secret it waits on, or its configuration's
   refusal in its log, which for a users file that is not there is §10.3's.
   Where another release of Authelia was deployed, `Error occurred running a
   startup check` with `provider=storage` is its database's, and "The way
   back" in §10.3 follows.
   Where the portal is healthy, read the errors by Envoy, over the time of
   the failed runs (§13.4 step 2):
   - **Errors on every cloud node's Envoy** are the nodes' path to the
     portal, whose policy `gate-checks` is read first.
   - **Errors on one cloud node's Envoy** are that node's path, and the
     alert comes and goes.
   - **Errors on the worker's Envoy alone** are between it and the portal on
     its own node, and the alert stays, since every run asks it.
   - **No error counted, and the portal's log says
     `Access to '<url>' is forbidden`** of the canary's address, is the
     portal's own refusal: its access rules no longer match the path.
   - **A cloud node's Envoy that vmagent could not read over that time**,
     its `up{job="cilium-envoy"}` at 0, while the home uplink was up, is
     the path between that node and home. vmagent reads the Envoys from
     the home site, over the path the check takes, so the errors of that
     node's checks go unread, which is not the same as none.
     `ScrapeTargetDown` fires for the job once that has lasted five
     minutes (§6.4), or `CloudNodesUnreachable` after ten where it is
     every cloud node (§3), and the dashboard's `Network` row (§13.4 step 2) says
     which nodes lost a path.
   - **None of these** is Cloudflare's own `403`, which stopped the
     request at its edge.

   One such run at the end of a loss of the home uplink, with the next
   run passing, is that loss: the way out was back before the cloud nodes
   reached home again.
5. **`FAILED — answered` a `5xx`.** With the road's alert firing, the gate
   is open: go to step 3. Its target does not answer. With that alert
   silent six minutes after the run, read whether it could have seen the
   request: `up{job="cilium-envoy"}` in Grafana's Explore, over the time of
   the failed runs, for every cloud node, or for the worker where the run
   failed at home. At home the gateway gave the status, and the items below
   that name Cloudflare do not apply. From outside the status alone does
   not say who gave it: the gateway does, and so does Cloudflare. For a
   `500` or a `503`, the body of the same request made by hand tells them
   apart, asked past the home's resolvers, which answer the portal's name
   with the LAN VIP:
   `curl --noproxy '*' -sS -w '\n%{http_code}\n' --doh-url https://1.1.1.1/dns-query https://auth.<primary zone>/canary`.
   Without `--doh-url`, from a device at home, it is the request at home.
   - **A `502`, a `503` or a `504` with every such node's `up` at 1 over
     that time is not the gate.** It is Cloudflare, or the way to the
     gate. A `503` that reads `no healthy upstream` or `upstream connect
     error` is the gateway's, of a backend other than the target: the
     portal's own, where the canary's route does not take the request
     (step 6).
   - **A `502`, a `503` or a `504` with such a node's `up` at 0, or
     missing, for any of that time is taken for an open gate.** A gate that
     is shut on a node cut off from home answers `403`, since its check
     fails, and the road's alert cannot see one that is open there. Go to
     step 3, and stop the gated applications first. A request by hand that
     is refused settles nothing, since another node may have answered it.
   - **A `500` from the gateway** is a filter whose target it cannot
     resolve, and every gated route refuses everyone with it: the
     `authelia` Service in `serving-system` missing, or the
     `ReferenceGrant` named `gate` beside it not naming the route's
     namespace, which
     `mise x -- kubectl -n serving-system get referencegrant gate -o yaml`
     shows. Or it is the canary's own route with a backend it cannot
     resolve, which
     `mise x -- kubectl -n auth-canary get httproute auth-canary -o yaml`
     shows as `ResolvedRefs` `False`. The gateway answers that run itself,
     so neither alert can see whether the gate let it through: take the
     gate for open (step 3) until the route resolves and a run passes.
   - **Cloudflare's own** `500` or `503` holds `cloudflare` in its body.
     The request did not reach the gate, and every proxied name can fail
     with it.
   - **A `52x`** is Cloudflare's own too: it did not reach the cluster,
     so every proxied name fails with it, and the fault is ahead of the
     gate, at the balancer or the cloud nodes. Of them, a `525` and a
     `526` are the TLS between the two, whose certificate at the Gateway
     is the wildcard of the portal's zone.
6. **`FAILED — answered 200` or `answered 404`, or
   `answered 302 <address>` to anywhere but the portal.** Something other
   than the gate answered.

   A `404` is the target's own, and the gate is open (step 3), where the
   road's alert fires for it, or where the `up{job="cilium-envoy"}` of a
   cloud node, or of the worker for a run that failed at home, was 0 or
   missing for any of the run's time. With that alert silent six minutes
   after the run and every such node's `up` at 1 throughout, it is the
   gateway's, which holds no route for the name at all.

   A `200` is the portal's own page. The canary's route did not take the
   request, the portal's own route on the same name did, and Authelia
   answers a path it has no handler for with its index page. For
   a `200`, as for the gateway's `404`, the canary tests no gate on the
   node that answered:
   `mise x -- kubectl -n auth-canary get httproute auth-canary -o yaml`
   shows whether `internet-gw`, or `lan-gw` for the run at home, accepted
   the route and resolved its references.

   For a `302`, either something other than the portal answered, or the
   portal sends a browser to a name other than the one the canary
   requests: compare `session.cookies[].authelia_url` in the `ConfigMap`
   that the `config` volume of the `authelia` Deployment names, whose name
   `mise x -- kubectl -n serving-system get deploy authelia -o jsonpath='{.spec.template.spec.volumes[?(@.name=="config")].configMap.name}'`
   prints and `mise x -- kubectl -n serving-system get configmap <name> -o yaml`
   shows, with the CronJob's `CANARY_PORTAL`.
7. **`FAILED — no answer from <url>`.** The line ends with curl's error for
   the road's last try. The errors of every try, of both roads together,
   are the lines above it. **At home** the VIP did not answer a pod on the
   worker, so every name on `lan` fails at home; one on `media` that fails
   too says that it is the worker's Envoy and not `lan-gw`:
   `mise x -- kubectl -n gateways get gateway lan-gw` shows whether it
   holds its address and is programmed, and Cilium's agent and Envoy on the
   worker are read next. The rest of this step is the road from outside. A
   connection that timed out or found no route is the home's way out, whose
   record of those minutes is the gateway's
   ([physical/gateway.md](physical/gateway.md) §3, "The uplink's own record
   of a window"). Where that record shows no loss for those minutes, it is
   Cloudflare's edge, and every proxied name fails with it. A name that did
   not resolve is the way out too, or the name's public record, which
   `drill <name> @1.1.1.1` reads: it answers with Cloudflare's addresses,
   the row being proxied.
8. **Done when** the worker's Envoy refuses, which one run that passed says,
   and every cloud node's, which it does not:
   `sum by (instance) (increase(envoy_http_ext_authz_denied{job="cilium-envoy"}[1h]))`
   in Grafana's Explore grows on each of them within an hour's runs; the
   last run's log says `ok` for both roads; and the canary's two alerts
   resolve at the next evaluation after the CronJob records a success,
   which
   `mise x -- kubectl -n auth-canary get cronjob auth-canary -o jsonpath='{.status.lastSuccessfulTime}'`
   reads. An alert of the open gate resolves too, about an hour after the
   last request let through. What step 3 stopped starts again then, each
   Deployment at the count it had:
   `mise x -- kubectl -n <namespace> scale deployment <name> --replicas=<count>`.
   `mise x -- gh workflow enable deploy.yml --repo Aetf/kluster` ends the
   hold, and `mise x -- gh workflow run deploy.yml --repo Aetf/kluster`
   applies what merged meanwhile.

### 10.3 The portal's own alerts

**Trigger**: the alerts Authelia's component declares over the
server's own metrics (`kluster.components.apps.authelia.METRICS`), in
the namespace `serving-system`, beside `ScrapeTargetDown` on the job
`authelia` (§6.4). Each counts what happened within its own window, with
no hold: one event fires it, and it resolves one window after the
last. A portal down for long is the canary's to report (§10.2), and a
server that keeps restarting is the workloads' (§13).

-   **`PortalServerErrors`**, `routine`: the server answered a server
    error within the last 15 minutes. Authelia answers most of its
    internal failures with a `200` or a `401`, so a server error is a
    panic, which its recovery turns into a `500`, or a `server_error` of
    the OpenID Connect provider, which is a native client's sign-in
    failing, or an agent surface's refresh for an account that is
    disabled or gone: those clients do not ride the gate, so neither the
    canary nor the gate sees it.
    1.  Read
        `sum by (code) (increase(authelia_request{job="authelia", code=~"5.."}[1h]))`
        in Grafana's Explore, then the server's log,
        `mise x -- kubectl -n serving-system logs deploy/authelia`.
    2.  A `panic` line is a defect of Authelia: an issue, with the stack
        and the pinned version.
    3.  An OpenID Connect `server_error` names the client and the step,
        most often the storage: a claim that is full or a database that
        cannot be written, which
        `mise x -- kubectl -n serving-system exec deploy/authelia -- df -h /storage`
        reads.
    4.  A line `Access Request encountered an error` with
        `error="user not found"` is an agent surface signed in by an
        account the users file has disabled or lacks. It asks again as
        long as it is connected, and each time is an error, so the alert
        comes back until the surface is cut off (threat-model.md §2.10) or
        the account is there again.
    5.  Confirm: the alert resolves 15 minutes after the last error.
-   **`PortalSignInFailures`**, `routine`: more first factors failed
    within regulation's find window, two minutes, than the three that
    regulation lets one user fail before it bans that user for five; a
    Basic check of the gate is a first factor too, and an attempt made
    while banned counts as a failure. The log's lines
    `Unsuccessful 1FA authentication attempt by user '<user>'` name the
    accounts, whatever name was typed. An attempt under a name that no
    account has, or a disabled one, counts as well, and its line names
    nobody. The name that was sent is in the line beside it, `the user was
    not found` for the gate's Basic checks and `Error occurred getting
    details for user` for the portal's own sign-in. One account failing on
    is a user locked out, or someone guessing that account; several
    accounts at once, or names that no account has, is a spray. The
    client's address is the first element of `X-Forwarded-For`, which is
    the client's own word (the component's docstring), so what to block
    is decided at the edge, not here.
-   **`PortalSecondFactorFailed`**, `routine`: a correct password followed
    by a wrong second factor within the last 15 minutes. The log's line
    `Unsuccessful <type> authentication attempt by user '<user>'` names
    the account. If its owner was not signing in, that password is
    known: reset it, restart the server as the paragraph below says, and
    read the account's sessions.

**A password changed because it leaked stops passing the Basic gate
only after five minutes, or at the server's restart.** The Basic form of
the gate trusts a credential it verified for five minutes
(`BASIC_CACHE`), in the server's memory, so the old password keeps
passing on the Basic endpoint until the entry it last wrote expires; a
request with the new password ends that entry
sooner. A change of the users file and a reset through the portal are
alike in this. The restart empties every entry, and it is the step:
`mise x -- kubectl -n serving-system rollout restart deploy/authelia`.
The server's Deployment is `Recreate`, so the portal answers nothing
until the new pod is ready, and the sessions survive it, since they live
in the Redis beside it. Disabling or deleting the user, a ban, and a
change of groups or rules need no restart at the gate: each takes effect
there on the next request.

**An application's sign-in reads the account anew, as the gate does at
each request, and a refresh reads less of it** (Authelia v4.39.28):

-   A browser signed in at the portal is held to the account as the users
    file has it whenever it signs in to an application. So a group given
    or taken away counts from the next sign-in on, and a user who is
    disabled or deleted is signed out of the portal by it
    (`handleOAuth2AuthorizationConsentSessionUpdates` in
    `internal/handlers/handler_oauth2_authorization_consent_core.go`).
    What an application still holds of an earlier sign-in is its own to
    end. `mise x -- kubectl -n serving-system rollout restart deploy/authelia-redis`
    signs every browser out of the portal.
-   A refresh token goes on working when the account's groups or its
    password change. An agent surface's is refused while the account is
    disabled or gone, by a server error, and works again once the account
    is back (`handleOAuth2TokenHydration` in
    `internal/handlers/handler_oauth2_token.go`); an application's, such
    as Grafana's, goes on working even so. Authelia has no command that
    ends one:
    `authelia storage` manages second factors, bans and identifiers, and
    the revocation endpoint takes the token itself, which only its holder
    has. An agent surface is cut off as threat-model.md §2.10 says. The
    portal's database still holds its grant, which works again if the
    connector gets its client secret or its row back. The grant ends for
    good once it has gone unused for `CONNECTOR_REFRESH_TOKEN`. A row
    back under another name is another client to the portal, which the
    grant does not serve.

**A person whom splitpro's policy no longer admits keeps their session there
and their keys to its API**, which ask the portal nothing (threat-model.md
§4), and a key made with no expiry never ends. That is an account that is
disabled or deleted, or that is left in none of the client's groups, which are
`admins`, `users` and `splitpro-users` today (`conventions.sso.CLIENTS`).
So once the users file is changed, both are deleted in splitpro's database, by
the mail address of the account. From the root of the checkout:

    dbi() { mise x -- kubectl -n splitpro exec -i splitpro-db-1 -c postgres -- psql -U postgres -d app -X -v ON_ERROR_STOP=1 "$@"; }
    dbi <<<'select u.email, k.name, k."createdAt"::date, k."lastUsedAt"::date, k."expiresAt"::date from "ApiKey" k join "User" u on u.id = k."userId" order by 1, 3'
    dbi -v email=<address> <<'SQL'
    with gone as (select id from "User" where lower(email) = lower(:'email')),
      keys as (delete from "ApiKey" where "userId" in (select id from gone) returning 1),
      sessions as (delete from "Session" where "userId" in (select id from gone) returning 1)
    select (select count(*) from gone) as people, (select count(*) from keys) as keys, (select count(*) from sessions) as sessions;
    SQL

The first lists every key, by whose it is, and never the key itself. The
second counts what it deleted: `people` is `1`, and a `0` there is an address
that no one signed in with, so nothing was deleted. Each request asks the
database, so both end at once. The person's expenses and balances stay.

**A group that gives a role in Grafana, `admins`, `dev` or
`grafana-users`, gives the log of every container and every node's kernel to
read** ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1
item 6), and a line can hold a secret that its program printed. So none of
them goes to an account whose owner may not read one.

**An account signs an agent surface in to the memory service from the
group `memory-users`**, which the connectors' policy in
`conventions.sso.CONNECTORS` names and the users file alone gives to an
account. It belongs to the operator's account alone. To give it, add it
to the account's `groups` in the file, then read what the server made of
the file and who has the group:

    mise x -- kubectl -n serving-system exec -it deploy/authelia -- vi /storage/users.yaml
    mise x -- kubectl -n serving-system logs deploy/authelia | grep users.yaml | tail -n 1
    mise x -- kubectl -n serving-system exec deploy/authelia -- grep -oE '^ +[^ :]+:|memory-users' /storage/users.yaml

The second prints `Reloaded successfully`. `Error occurred during reload`
is a file that does not parse: the server goes on with the users it had,
and the file is repaired before the server next starts and reads it
again. The third prints the file's keys with no value but the group,
which stands under the operator's account and no other. It took when the
surface's own sign-in returns
to the surface connected, where an account without the group is sent
back with `access_denied`.

**A server whose log says `open /storage/users.yaml: no such file or
directory` has a claim with no users file**, and it exits so at each
start, serving nobody. The lines after it in the log are what a
configuration that was not read lacks, and go with it. Where the portal
has run before, the file is in the claim's copies, and §3.8 brings it
back. On a new installation it is written once, by hand, in
[Authelia's format](https://www.authelia.com/reference/guides/passwords/#yaml-format),
from a copy of the server's pod that sleeps. The second command prints
the digest the file holds for a password, and the server's next start
reads the file:

    mise x -- kubectl -n serving-system debug <pod> --copy-to=first-users --container=authelia --profile=restricted -- sleep 900
    mise x -- kubectl -n serving-system exec -it first-users -c authelia -- authelia crypto hash generate argon2
    mise x -- kubectl -n serving-system exec -i first-users -c authelia -- sh -c 'umask 077 && cat > /storage/users.yaml' < users.yaml
    mise x -- kubectl -n serving-system delete pod first-users

**A release of Authelia can move the database to a newer schema, which it
does as it first starts, and a release before it then refuses the
database.** So a revert of the pin alone can leave the portal down. The
migration is one transaction: a start that fails in it, or is killed in
the middle of it, leaves the database whole, at the schema before or at
the one after. The pull request of such a pin says from which schema to
which it goes. Where the portal is down after one, "The way back" below
is what to do.

**Before that pull request is merged**, since `apps` deploys at the merge
and asks nobody:

1.  **The database is read by the release that runs.**

        mise x -- kubectl -n serving-system exec deploy/authelia -- authelia storage --config /config/configuration.yml encryption check --verbose

    It prints `Storage Encryption Key Validation: SUCCESS`, and
    `Invalid Rows: 0` for each table. Any other answer is settled before
    the merge. The kubelet ends a start that takes more than a minute, and
    at v4.39.28 the migration to schema 27 takes time by the square of the
    refreshes of one sign-in: 4,000 of them took it seven seconds, and
    8,000 half a minute. So `Total Rows` of
    `oauth2_refresh_token_session` is below 4,000, or the merge waits
    until a migration of a copy has been timed.
2.  **A copy is taken**, which the source `storage-g1` otherwise takes
    once a day. The first line prints the last copy's time and the next
    one's, and a third time only while a copy is under way, which is
    waited for. The third prints the copy's time, `Successful`, and a line
    `snapshot <id> saved`. The last gives the source back to its schedule.
    `<tag>` is one that was not used before, such as the release with the
    hour behind it: for the tag it has done last, VolSync copies nothing,
    and the wait ends at once on the old copy. The server goes on writing
    meanwhile, and the copy is whole all the same: it is the state a power
    cut leaves (cluster/storage.md §3.1), from which SQLite recovers.

        mise x -- kubectl -n serving-system get replicationsource storage-g1 -o jsonpath='{.status.lastSyncTime} {.status.nextSyncTime} {.status.lastSyncStartTime}{"\n"}'
        mise x -- kubectl -n serving-system patch replicationsource storage-g1 --type merge -p '{"spec":{"trigger":{"manual":"<tag>"}}}' && mise x -- kubectl -n serving-system wait replicationsource/storage-g1 --for=jsonpath='{.status.lastManualSync}'='<tag>' --timeout=9m
        mise x -- kubectl -n serving-system get replicationsource storage-g1 -o jsonpath='{.status.lastSyncTime} {.status.latestMoverStatus.result}{"\n"}{.status.latestMoverStatus.logs}{"\n"}'
        mise x -- kubectl -n serving-system patch replicationsource storage-g1 --type merge -p '{"spec":{"trigger":{"manual":null}}}'

    The repository keeps the newest copy of a day in UTC, and one taken
    before the schedule's, at 03:00Z, gives way to it. So the copy is
    taken after that hour. The time the third line prints is noted.

**After the deploy**, the server's log has `Storage schema migration from
<a> to <b> is complete` and then `Startup complete`, without which the
first line is not yet true. A sign-in with a second factor passes.

**The way back to the release before**, for a portal that does not start on
the newer one, or whose newer release is given up. A start that failed ends
its log, `mise x -- kubectl -n serving-system logs deploy/authelia -c
authelia`, in one of these:

-   `Error occurred running a startup check` with `provider=storage` and
    `error during schema migrate`: the migration failed, for a row that
    does not open with `migration rollback complete. rollback caused by:
    …`, which names the row. The database is as it was.
-   `Storage schema migration from <a> to <b> is being attempted` and
    nothing after it: the kubelet ended the start at its minute.
-   `current schema version is greater than the latest known schema
    version`, or `the configured encryption key does not appear to be
    valid for this database`: an older release met a database that the
    newer one has moved, as after a revert of the pin. The storage key is
    right.

The steps are the same for all of them, and whether the pin is reverted
already or not. Step 4 says which of two states the database is in.

1.  **Hold the deploy chain.** A run of it would start the newer release
    again, which moves the database again.

        mise x -- gh workflow disable deploy.yml --repo Aetf/kluster
        mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status --jq 'length, (.[] | select(.status != "completed"))'

    The second prints how many runs it read, then each one that is not
    over, and is run again until it prints the count alone. A count of 0
    is no reading.
2.  **Read the names.** `<pod>` is the server's pod. The other listing has
    a line for each form the Deployment had, the latest at the end:
    `<newer>` and `<older>` are the last two images that differ, each
    written whole, with its digest. The release in the tag says which of
    them is the newer, and not the order.

        mise x -- kubectl -n serving-system get pods -l app.kubernetes.io/name=authelia
        mise x -- kubectl -n serving-system get replicasets -l app.kubernetes.io/name=authelia --sort-by=.metadata.creationTimestamp -o custom-columns='MADE:.metadata.creationTimestamp,IMAGE:.spec.template.spec.containers[0].image'

3.  **Stop the server**, and leave a copy of its pod asleep on the newer
    release.

        mise x -- kubectl -n serving-system debug <pod> --copy-to=schema --set-image=authelia=<newer> --container=authelia --profile=restricted -- sleep 7200
        mise x -- kubectl -n serving-system wait pod/schema --for=condition=Ready --timeout=3m
        mise x -- kubectl -n serving-system scale deploy/authelia --replicas=0
        mise x -- kubectl -n serving-system wait pod/<pod> --for=delete --timeout=2m

4.  **Read the schema.**

        mise x -- kubectl -n serving-system exec schema -c authelia -- authelia storage --config /config/configuration.yml schema-info
        mise x -- kubectl -n serving-system exec schema -c authelia -- authelia storage --config /config/configuration.yml migrate history

    -   **`Schema Upgrade Available: yes`**: the database is at the schema
        the older release takes. Nothing is done to it, and step 5 is
        passed over.
    -   **`Schema Upgrade Available: no`**: the newer release has moved it.
        `<a>`, the schema to go back to, is under `Before` in the first
        line of the history that ends in the newer release's version. Where
        no line ends in it, that release moves no schema, and step 5 is
        passed over.
5.  **Take the schema down.**

        mise x -- kubectl -n serving-system exec schema -c authelia -- authelia storage --config /config/configuration.yml migrate down --target <a> --destroy-data

    It ends in `Storage schema migration from <b> to <a> is complete`, and
    `schema-info` of step 4 then reads `<a>` and `yes`. `--destroy-data` is
    the command's own confirmation, and what goes is what the older schema
    has no column for. Second factors, passwords and accounts stay as they
    are, those changed since the deploy among them. An agent surface that
    has signed in since then signs in once more, since its next tokens
    are for no server. Where the command ends in `Error`, it has changed
    nothing, and "The copy put back" below follows.
6.  **Start the older release.**

        mise x -- kubectl -n serving-system delete pod schema
        mise x -- kubectl -n serving-system set image deploy/authelia authelia=<older>
        mise x -- kubectl -n serving-system scale deploy/authelia --replicas=1
        mise x -- kubectl -n serving-system wait deploy/authelia --for=condition=Available --timeout=5m

    Its log ends in `Startup complete`, and a sign-in with a second factor
    passes. The portal is back, and what is left has no hurry.
7.  **Revert the pin on `main`, and give the chain back.** The revert is of
    `versions:image-authelia` alone, where it is not made already. Once it
    has landed:

        mise x -- gh workflow enable deploy.yml --repo Aetf/kluster
        mise x -- gh workflow run deploy.yml --repo Aetf/kluster

    Until then no merge of anybody's is applied, and nothing reports it.
    So the hold ends with this step whatever became of the others.

**The copy put back** is for a `migrate down` that fails, and for nothing
else: it gives up what was written since the copy, a password changed, a
second factor enrolled and an account edited among it, and each application
and agent surface that has refreshed its token since signs in again. The
portal stays down until the last command. Step 6 is taken without its last
line: the older release exits at each start, on the database as it is.
Step 7 is taken with a merge that also gives the claim's `backed` in
`kluster.components.apps.authelia` a `restore_as_of` of the time noted with
the copy, or of any time between that one and the deploy. The run of the
chain can end red, for the portal that does not start. Once it has ended,
the claim is made again from the copy, as §3.8 has it for an older one:

    mise x -- kubectl -n serving-system delete pvc storage-g1 --wait=false
    mise x uv -- uv run make-again

### 10.4 hath's own alerts

**Trigger**: the alerts hath's component declares over the client's
own account of its session (`kluster.components.apps.hath.METRICS`),
in the namespace `hath`, beside `ScrapeTargetDown` on the job `hath`
(§6.4). The exporter `hath-exporter` counts the lines of the client's
log file: its contacts with the network, the calls the network left
unanswered, the starts it refused, and the requests the client
answered. While the exporter reports nothing, these alerts are silent
and `ScrapeTargetDown` is the one that fires, or `CloudNodesUnreachable`
where no cloud node is read, while the home has the internet (§3). A pod
of the client
missing or a container that keeps restarting is the workloads' (§13).

The client's log, without its request lines, is the first reading of
each:

    log=$(mise x -- kubectl -n hath logs deploy/hath --since=1h) && grep -v ' Code=' <<<"$log"

The container's output holds the client's info, warning and error
lines; the debug line of each contact is in its log file alone. A read
that failed prints its error. A running client writes few lines beside
its requests once it has started, three every six hours and a warning
now and then, so a reading that shows none is a client that wrote
nothing but requests in that hour, and step 4 of `HathOffline` reads
whether it wrote anything.

-   **`HathOffline`**, `urgent`: no contact with the network and no
    call left unanswered within 10 minutes, held 15. The client holds no
    session and is not on its way to one: a failed start the liveness
    probe did not cure, a start that hangs, a client that stopped calling,
    or calls the network refuses.
    1.  `Startup Failure: <code>` is a failed start. For
        `FAIL_CONNECT_TEST` the fault is the inbound path, and the pod's
        events list each restart the probe made:
        `mise x -- kubectl -n hath get events --field-selector involvedObject.kind=Pod`.
        A connection from outside the cluster to the dedicated address's
        port that opens and closes at once is the path working and the
        client in its failed start. One that times out is the path: the
        Service, the node's own address, and the opening `physical`
        declares. Any other code is `HathStartFailed`'s, below.
        `Critical Error: The client has failed too many recent startup attempts`
        is the network blocking the login for 15 minutes, after starts that
        failed one after another. The client ends at it, so the line is
        in the container that ended, which `--previous` reads as in step 2.
        What failed the starts before it is what to repair. Whether a start
        inside the 15 minutes begins them anew is not established: where it
        goes on for half an hour,
        `mise x -- kubectl -n hath scale deploy/hath --replicas=0` for 15
        minutes, and back to 1, is a wait with no start in it.
    2.  `Failed stillAlive test: (<code>) - will retry later` is a call
        the network refused. The client keeps running and calls again on
        its next turn, about every two minutes, so nothing is restarted.
        The code is the network's own word, which its wiki does not list:
        the reading there is the client's page at the network, for its
        status. The next call the network accepts resolves the alert.
        `TERM_BAD_NETWORK` is the one refusal that ends the client, as
        `Critical Error: Client is shutting down since the network is
        misconfigured`, which the client puts at its firewall and
        forwarding: the inbound path of step 1. The kubelet starts the
        client again, so that line is the output of the container that
        ended, which
        `mise x -- kubectl -n hath logs deploy/hath --previous` reads.
    3.  `CacheHandler: Initializing the cache system...` with no line
        after it is the client scanning its whole cache after an unclean
        stop, which takes minutes and is waited for: a restart repeats it.
    4.  A client that hangs writes nothing at all, its request lines
        among it, where a running one writes a line every few seconds and
        went under 7 minutes without one over its first day. The
        reading counts every line of the last 10 minutes:

            log=$(mise x -- kubectl -n hath logs deploy/hath --since=10m) && grep -c . <<<"$log"

        A read that failed prints its error and no count, and is no
        reading. `0` is a client that hangs only where steps 1 and 3 found
        nothing, since a failed start and a cache scan write nothing
        either, and the step is
        `mise x -- kubectl -n hath rollout restart deploy/hath`. A count
        above `0` is a client that writes lines, none of steps 1 to 3
        among them: a client that serves and makes no call, or an exporter
        that counts none of its lines.
        `sum(increase(hath_requests_total{job="hath"}[10m]))` in Grafana's
        Explore tells the two apart. Requests counted there are a client
        that stopped calling, restarted as a hang is. `0` or no data
        beside an output that holds request lines is the exporter, and the
        step is `mise x -- kubectl -n hath rollout restart deploy/hath-exporter`.
    5.  Confirm: `Start notification successful` in the log, and the alert
        resolves.
-   **`HathStartFailed`**, `routine`: the network refused a start of the
    client within the last 15 minutes, or while the exporter was not read,
    as in an outage of the home uplink. A refusal inside such a gap is
    reported as the gap ends, so it may be as old as the gap is long, and
    the reading counts the refusals from before the gap with it. Once the
    exporter has counted 10 refusals since it started, one inside a gap is
    not reported, so silence after an outage does not say that no start was
    refused: the log does. The line in the log opens with its time, so
    after a gap the log is read with a `--since` that reaches past it, and
    `up{job="hath"}` in Grafana's Explore dates the gap. The code is in
    the log, after `Startup Failure:`. `FAIL_CONNECT_TEST` is retried by
    the kubelet: the liveness probe restarts the client within 5 minutes
    of the refusal, and `Start notification successful` confirms it.
    `FAIL_OTHER_CLIENT_CONNECTED`, another client at the address the
    client's calls leave from, and `FAIL_CID_IN_USE`, another client
    under its ID or the session of an unclean stop the network has not
    yet timed out, end the client's process: `The program will now
    terminate.` The kubelet starts it again, each start another refused
    notification, so `ContainerRestartLoop` (§13.1) follows; stop the
    other client, or wait out the old session. Any other code leaves the
    client up with no session and is retried by nothing. The network's
    wiki, its "Technical Issues" page under Startup Errors, answers by
    the client's message rather than by its code, so what is read
    against it is the lines the client writes after `Startup Failure:`.
    A code the client explains with no line has no entry there, and the
    client's page at the network, for its status, is the reading left.
    Repair what they name by hand, and restart the client as
    `HathOffline`'s step 4 does.
-   **`HathServerUnreachable`**, `routine`: no contact with the network
    within 10 minutes and a call left unanswered, held 10. Nothing is
    restarted: the client keeps calling and resumes by itself once the
    network answers, and a start meanwhile would fail at its login. Read
    whether the client's node reaches the network at all,
    `mise x -- kubectl -n hath exec deploy/hath -- wget -T 10 -O /dev/null http://rpc.hentaiathome.net/`,
    which follows the network's redirect to a second host over TLS and
    names each host it connects to, so a failure names the one it could
    not reach; and whether the node's traffic leaves from the reserved address
    (rfc-008 §5.4): the network knows the client by the address its calls
    arrive from.
-   **`HathNoTraffic`**, `routine`: the network holds the client's
    session, and the client answered no request with a `200` within 40
    minutes, which the exporter read but for a restart's 5. The inbound
    path is down, or the network sends the client
    nothing, which its standing there decides (the network's wiki, its
    "Activity" page: the client's trust, quality and tested speed). Read the dedicated address's port
    from outside the cluster, the client's page at the network for its
    status, trust and quality, and when requests stopped:
    `sum by (kind, code) (increase(hath_requests_total{job="hath"}[10m]))`
    in Grafana's Explore.

**The client waits for its volume.** The cache is the dataset of the
node volume `hath-cache`, on the node that carries it, in the directory
its row of `conventions.NODE_VOLUMES` names. Nothing makes that directory
([cluster/storage.md](cluster/storage.md) §6). Where it is not there, the
pods of `hath` and of `hath-exporter` start no container, `WorkloadShort`
names both Deployments (§13.3), and the pods' events end in
`path "/var/mnt/hath-cache/hath/cache-g0" does not exist`:

    mise x -- kubectl -n hath get events --field-selector involvedObject.kind=Pod

1.  **Read the volume before anything is made.** On an unmounted volume,
    `/var/mnt/hath-cache` is a directory of the node's own disk.

        kub() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" "$@"; }
        tal() { mise x -- talosctl --talosconfig ~/.talos/kluster "$@"; }
        ADDR=$(kub get node -l kluster.ucw.phd/node-volume=hath-cache -o json | mise x -- jq -r 'first(.items[].status.addresses[] | select(.type == "InternalIP" and (.address | contains(":") | not)) | .address)')
        tal -n "$ADDR" get volumestatus u-hath-cache
        mounts=$(tal -n "$ADDR" get mountstatus -o json) && mise x -- jq -rs 'map(select(.spec.target == "/var/mnt/hath-cache") | .spec | "\(.source) \(.filesystem)") | "\(length) mounted", .[]' <<<"$mounts"
        tal -n "$ADDR" ls -l /var/mnt/hath-cache

    The phase says that Talos found the partition and not that it is
    mounted, which the count of mounts says. A read that prints no count
    is no reading.

    -   **The phase is not `ready`**: the disk is not attached, or Talos
        refused it, and `-o yaml` gives its error. A disk that is not
        attached is attached again by
        [declarative/physical.md](declarative/physical.md) §6. The pods
        start by themselves once the volume is mounted, and step 2 is not
        run.
    -   **`ready`, and `0 mounted`**: the filesystem did not mount, and
        the listing is the node's own disk. The cache may be whole, so
        nothing is made and nothing is formatted. Talos tries again by
        itself, and says why it fails in
        `tal -n "$ADDR" dmesg | grep -F block.MountController`. What it
        says is what to repair, and the pods start by themselves after it.
    -   **`ready`, `1 mounted`, and the listing holds nothing but `.`**:
        the filesystem is new. The disk was lost, or was formatted, and
        the cache with it, which nothing backs up. Step 2 follows.
    -   **`ready`, `1 mounted`, and the listing holds anything else, or
        fails**: the filesystem is one that held data, or its disk does
        not answer. Nothing is made, and what is there is read first,
        `tal -n "$ADDR" ls -l -d 3 /var/mnt/hath-cache`.
2.  **Make the directory**, once, as the client's group's and closed to
    every other user, in the image of `rclone` the repository pins, which
    carries what the line runs. It runs as root on the node, whose
    filesystem it has under `/host`:

        IMAGE=$(mise x uv -- uv run python -c 'from kluster.lib.state_backend.settings import RCLONE_IMAGE; print(RCLONE_IMAGE)')
        tal -n "$ADDR" debug "$IMAGE" --args sh,-c,'mountpoint -q /host/var/mnt/hath-cache && mkdir -p -m 2770 /host/var/mnt/hath-cache/hath/cache-g0 && chgrp 1000 /host/var/mnt/hath-cache/hath/cache-g0'
        tal -n "$ADDR" ls -l /var/mnt/hath-cache/hath

    Where nothing is mounted there, the line makes nothing and ends in
    `container exited with code 1`: back to step 1. The listing shows
    `cache-g0` with the owner `0`, the group `1000` and the mode
    `dgrwxrwx---`. That is the state the kubelet would give it at the first
    mount, whichever of the two pods comes first, so it finds nothing to
    change. The kubelet tries both pods again by itself, and makes the
    client's directories inside it.
3.  Confirm: both pods are `Running`, and `Start notification successful`
    is in the client's log. The client starts on an empty cache, which the
    network fills again over time.

**Not established, and read by the first run that meets it:**

-   step 2 whole: whether `talosctl debug` pulls the image by its digest,
    whether `mountpoint` sees the node's mount from inside it, and whether
    the kubelet then starts the pods with nothing done to them;
-   what step 1's listing holds on a volume Talos has just formatted, and
    that a filesystem which does not mount reads `ready` with
    `0 mounted`.

### 10.5 The mail relay's queue

**Trigger**: the alert exim's component declares over the length of the
relay's queue (`kluster.components.apps.exim.METRICS`), in the namespace
`mail-system`, beside `ScrapeTargetDown` on the job `exim` (§6.4). The
exporter beside exim counts the messages in the relay's spool at each
scrape. A relay whose pod restarts, or is short of its replica, is the
workloads' (§13).

**A restart of the relay's pod drops its queue**, which is in the pod's own
`emptyDir`, and the senders are not told. So a restart is no repair for a
stuck queue. Whatever makes a new pod, the repair of a Secret
and a move of either image among it, is done with the queue read first:
what it lists is what its senders have to send again. After a repair that
leaves the pod in place, exim delivers what the queue holds.

-   **`MailQueueStuck`**, `routine`: the queue has held a message for half
    an hour on end, which is two of the intervals exim retries at. Mail is
    not leaving the relay, or one message of it is not.
    1.  List the queue, each message with its age, its size, its id and its
        sender, and `*** frozen ***` where exim has stopped trying it:
        `mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -bp`.
    2.  Read why, by id:
        `mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -Mvl <id>`
        prints the message's own log, and
        `mise x -- kubectl -n mail-system logs deploy/exim -c exim --since=1h`
        the relay's.
        -   **An authentication Gmail refused** is the relay's Gmail
            account or its app password, the ported Secret `exim`
            (`kluster.components.apps.exim.SMTP`).
        -   **A signature that could not be made** is the DKIM key, the
            Secret `dkim-exim`: the relay defers what it cannot sign.
        -   **A connection that timed out, or a name that did not resolve**,
            is the way out: the worker's uplink, or the cluster's DNS.
        -   **A frozen message** is most often a bounce to a sender that
            cannot be reached. Once its log is read, it is removed:
            `mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -Mrm <id>`.
    3.  Repair the cause. What becomes of the queue depends on the repair:
        -   **After a repair that makes a new pod**, what step 1 listed is
            gone: its senders send it again. The empty queue step 4 then
            reads is no sign that any of it was delivered. The repair of
            either Secret, `exim` or `dkim-exim`, is one, and so is a landed
            change of the relay's configuration or images.
        -   **After a repair that leaves the pod in place**, exim delivers
            the queue at its next retry, and at once with
            `mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -qff`,
            which tries the frozen messages too.
    4.  Confirm: `max(exim_queue{job="exim"})` reads 0 in Grafana's
        Explore, and the alert resolves.

**Whether the exporter reads the queue is read by hand**, after a change
of either image and at the first apply that carries the exporter: it
counts a directory it cannot read as an empty queue, so its 0 alone is no
reading. The commands put one message to the operator's own address in the
queue, without trying to deliver it, and freeze it, so that the queue runs
leave it there:

    mise x -- kubectl -n mail-system exec -i deploy/exim -c exim -- exim -odq <address> <<<$'Subject: a held message\n\nheld'
    mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -bp
    mise x -- kubectl -n mail-system exec deploy/exim -c exim -- exim -Mf <id>

`max(exim_queue{job="exim"})` reads 1 from the next scrape, and
`MailQueueStuck` fires after half an hour. `exim -Mrm <id>`, as in step 2,
ends it: the reading is 0 again, and the alert resolves.

### 10.6 The library's people, and what it shares

**Trigger**: someone is to be given the library, or to lose it, or
another directory of the NAS is to be shared. No alert leads here: the
library declares none, and one that answers errors is its route's
(`RouteErrors`, §13.6), and one whose pod is not ready its Deployment's
(`WorkloadShort`, §13.3). One that hangs or is slow raises neither: the
pod's health reads no file, and the route is held to its errors alone. A
NAS that stalls is the host's to report (physical/homelab-host.md §7).

The library is `https://library.unlimited-code.works`, everything under
the directories of `kluster.components.apps.library.ROOTS`, read-only,
for the portal's accounts in the group `library-users`. It answers at the
home site's front alone, and what the site gateway admits there from the
internet is in cluster/architecture.md §3.3.

**To add a person**:

1.  Make the digest of a first password, which the command asks for:

        mise x -- kubectl -n serving-system exec -it deploy/authelia -- authelia crypto hash generate argon2

2.  Add the account to the portal's users file, under `users`, with the
    group and no other:

        mise x -- kubectl -n serving-system exec -it deploy/authelia -- vi /storage/users.yaml

    The entry is the following, and its address is where the portal sends
    the mail of a password reset:

        <account>:
          displayname: <name>
          password: '<digest>'
          email: <address>
          groups:
            - library-users

    An account in no other group passes no other gate and signs in to no
    application: every rule and every client's policy names its groups and
    denies everyone else. Someone who has an account already gets the
    group in it.
3.  Read what the server made of the file:

        mise x -- kubectl -n serving-system logs deploy/authelia | grep users.yaml | tail -n 1

    It prints `Reloaded successfully`; `Error occurred during reload` is
    §10.3's file that does not parse.
4.  Confirm from outside the home, which prints `200` for the password
    and `401` for a wrong one:

        curl -s -o /dev/null -w '%{http_code}\n' -u <account> https://library.unlimited-code.works/

5.  Send the person the address, the account and the first password by a
    way that is not public, and the settings below. They change the
    password at the portal, by its reset.

**To remove a person**: delete the account from the file, or only the
group where it is in others, and read the reload as in step 3. The next
request is refused. The gate is asked as a request starts, so a download
already running goes on to its end, and
`mise x -- kubectl -n library rollout restart deploy/library` ends it,
with everyone else's, which they resume.

**What a person sets in a client.** All of them take the account and its
password as HTTP Basic:

| Client | Settings | After a break |
| --- | --- | --- |
| A browser | the address; it asks for the password once | the browser's own resume goes on from where the file stopped |
| The app `Cyberduck` | WebDAV (HTTPS), the server's name, port 443 | its resume goes on from where the file stopped |
| `curl` | `curl -u <account> -C - -O <address of the file>` | the same command again goes on from where the file stopped |
| The command `rclone` | a remote named `library`, of the type `webdav`, with the address as `url` and `other` as `vendor`, made with `rclone config`, which asks for the password | a break within a run is retried from where it was; a new run skips the files that are whole and starts the unfinished one again |

-   **A copy that runs unattended carries `--bwlimit`**:
    `rclone copy --bwlimit 5M library:media/<directory> <destination>`,
    about 5 MB a second. Nothing at home limits a transfer, and the
    uplink, some 14 MB/s in all, also carries every other name served from
    home.
-   **A directory is copied by a file client**: a browser takes one file at
    a time, since the server makes no archive.
-   **A changed password is changed in every client that keeps it**, the
    one that runs unattended above all. Three wrong passwords within two
    minutes ban the account for five, so each run with the old one can lock
    its owner out everywhere, and can raise `PortalSignInFailures` (§10.3).
    One changed because it leaked is §10.3's.

**To share another directory**:

1.  **Look at everything under it first**, names that begin with a dot
    included. A row shares all of it with everyone in the group, and
    whatever is put there later. A name that begins with a dot is left out
    of the listings and still answered to who asks for its path. Where
    part of it is not to be shared, the row names a directory further
    down.
2.  Add its row to `ROOTS`, the name people see and the path under the
    export, and land it. The preview shows one more PersistentVolume and
    its claim, and the Deployment with one more mount, all read-only.
3.  A path that is not on the NAS fails the deploy: the new pod waits at
    its mount, and the one that runs goes on serving the directories it
    has.

### 10.7 immich's library, moved onto its dataset

This is done once, and moves `/mnt/nas/Immich` out of the pool's root dataset
onto `nas/immich`, where it has snapshots (physical/homelab-host.md §4). It
goes from here once step 9 is done, and what §10.8 takes from it, the setup and
steps 4 and 8, then moves there.

The host's part is applied ahead of it, with `sanoid.timer` and
`zfs-snapshot-age.timer` neither enabled nor started. Started early, the first
takes the day's snapshot of a library that is half there, and the second fails
for want of the dataset. The alert on the snapshots' age lands after it.

**The data goes over in two passes, and immich is away for the second alone.**
The first clones the whole library while immich runs. It writes no content,
since the two trees share their blocks, but it reads the metadata of every file
off the disks, which can take hours. The second brings over what changed since,
and is rehearsed first, so that the time immich is away is known.

**What the second pass finds.** It compares the size and the time of every
file, to the nanosecond, and copies whole what differs.

-   **A file that immich wrote while the first pass read it** can be a mixture
    in the clone. The clone has the time that the file had before `cp` read it,
    and the file has the later one of its last write. So the two differ, and the
    file is copied again.
-   **A file rewritten within the same second, at the same size,** differs in
    the fraction of the second. `rsync` compares whole seconds unless it is told
    `--modify-window=-1`, and would leave the old content.
-   **What it cannot see** is a file of the same size whose old time was put
    back. immich does that to no file it has stored.

**What holds the path, and what becomes of it.** An NFS file handle names a
file and not a path, so a mount made before step 6 follows the directory that
is set aside. It gives no error, and a server left running would go on writing
there.

| Pod | Its mount | At the move |
| --- | --- | --- |
| `immich-server` | `Immich`, read and write | stopped in step 4. The pod of step 8 mounts the path anew, and so the dataset |
| the movers of the two copies off site, `volsync-src-library-…` and `volsync-src-upload-…` | `Immich/library` and `Immich/upload`, read-only, while a copy runs | no copy runs: both sources are paused in step 4. Their claims are addresses and stay as they are, and the next copy mounts them anew |
| `qbittorrent` | the whole export | stays, and opens nothing under `Immich`. Looked up again, that name leads to the dataset, by its line in the export |

Every other volume on the NAS names another directory. The setup's `holders`
prints the pods that have one of these now.

**What else can write there**, by the path or into the directory that was set
aside, whose files are `aetf`'s:

| Writer | How it is held, or shown to be still |
| --- | --- |
| `qbittorrent`, whose mount of the export is writable | it saves in `Downloads` and links into `Media`, and has no reason to come here |
| a client of the SMB share, which is the whole of `/mnt/nas`, writable | `writers` lists its open files under `Immich` |
| an NFS client of the home's other networks, by the export's entry on `/mnt/nas` | `writers` prints the address of every client of version 4, and how many calls came by version 3, whose clients the server keeps no list of. The worker's address, `192.168.70.10`, and 0 are what is expected. Whoever has another address is asked, and `sudo cat /var/lib/nfs/rmtab` names who mounted by version 3 |
| a session on the host, a person's or an agent's, a shell that stands in the directory among them | `writers` lists what it has open there, and where it stands. Every dispatcher is told in step 1 |
| the clean-up of what uploads left in `upload/` (`kluster-ops#1755`) | done, or paused until step 8 is done, by the word of whoever makes it |

A reading says that a writer is still now, and nothing stops one that comes
later. So step 5 keeps its listing of the library, and step 9 deletes the
directory that was set aside only while it still is as that listing has it.

**The setup of every sitting below**, in one `bash` on the homelab host, from
the root of the checkout, as `aetf`:

```sh
kub() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" "$@"; }
N=/mnt/nas/Immich; D=/mnt/nas/Immich.new; W=/var/lib/build/kluster/records/library-move; mkdir -p -m 700 "$W"
copied() { kub -n immich get replicationsource library upload -o jsonpath='{range .items[*]}{.metadata.name}: paused: {.spec.paused}, last copy: {.status.latestMoverStatus.result} {.status.lastSyncTime}, under way since: {.status.lastSyncStartTime}{"\n"}{end}' && date -u +'now: %FT%TZ'; }
holders() { objects=$(kub get persistentvolumes,pods -A -o json) && mise x -- jq -r '([.items[] | select(.kind == "PersistentVolume" and .spec.nfs) | {key: "\(.spec.claimRef.namespace)/\(.spec.claimRef.name)", value: .spec.nfs.path}] | from_entries) as $paths | [.items[] | select(.kind == "Pod") | .metadata as $pod | .spec.volumes[]?.persistentVolumeClaim.claimName // empty | $paths["\($pod.namespace)/\(.)"] // empty | "\($pod.namespace)/\($pod.name) \(.)"] | "\(length) mounts of the NAS", (.[] | select(test(" /mnt/nas(/Immich(/.*)?)?$")))' <<<"$objects"; }
listing() (set -o pipefail; (cd "$1" && sudo find . \( -type f -printf '%P|%y|%m|%U:%G|%T@|%s\n' -o -printf '%P|%y|%m|%U:%G|%T@|%l\n' \)) | LC_ALL=C sort > "$2" && wc -l "$2")
writers() { local open; open=$(sudo lsof -w /mnt/nas); echo "$(wc -l <<<"$open") open on the NAS"; grep -F /mnt/nas/Immich <<<"$open"; sudo sh -c 'cat /proc/fs/nfsd/clients/*/info' | grep '^address'; awk '$1 == "proc3" { for (i = 3; i <= NF; i++) n += $i; print n + 0, "calls by version 3" }' /proc/net/rpc/nfsd; }
compared() { while IFS= read -r f; do cmp "$N/$f" "$D/$f" && echo read; done | sort | uniq -c; }
second_pass() { [ "$(findmnt -no SOURCE "$D")" = nas/immich ] && [ -e "$N/library/.immich" ] && sudo rsync -aHX --delete --modify-window=-1 --itemize-changes "$@" "$N/" "$D/" > "$W/changes"; echo "exit $?"; wc -l "$W/changes"; }
```

`second_pass` runs only while the dataset is mounted beside the library and the
library is there, since it deletes from the dataset what the library lacks.
`$W` holds the listings that step 9 needs days later, so it is in no workspace
and in no `/tmp`: either goes with its dispatch, its session or a restart.

1.  **Read that all is ready.**

        copied; holders; writers
        grep -r '^/mnt/nas/Immich ' /etc/exports.d/; systemctl is-enabled sanoid.timer zfs-snapshot-age.timer; systemctl is-active sanoid.timer zfs-snapshot-age.timer
        findmnt -T "$N"; ls -d "$N"*; zfs list nas/immich
        zpool status nas; systemctl list-timers --all 'zfs-scrub-monthly@nas.timer'
        mise x uv -- uv run dispatch say all 'immich moves onto a dataset of its own: write nothing under /mnt/nas/Immich or /mnt/nas/Immich.before until I say that it is over'

    -   `copied` prints `library` and `upload`, and the last copy of each is
        `Successful` and ended within the last day. One under way does not stand
        in the way of steps 2 and 3.
    -   `holders` prints a count, and then `immich-server` and `qbittorrent`,
        and a mover while a copy runs.
    -   `writers` prints how many files are open on the NAS, where a count
        under 2 is no reading, and then what is under `Immich`: nothing. A
        shell that stands there is moved out, and a file that a client has open
        is closed. The worker's is the one address, and 0 the calls by
        version 3.
    -   The export has the line, to `192.168.70.10` alone and with `mp`, and both
        timers are `disabled` and `inactive`.
    -   The pool is `ONLINE`, with every disk of it, and no scrub or resilver is
        in progress. **The window is clear of the monthly scrub**, which starts
        within the first hour of a month and would stretch both passes: the
        last line says when the next one is, and step 6 is done by then.
    -   `$N` is on `nas`, nothing else begins with its name, and `nas/immich`
        does not exist.

2.  **The first pass**, while immich runs. The dataset is mounted beside the
    library for now, where no export admits anybody to it:

        sudo zfs create -o mountpoint="$D" nas/immich; zpool get -H -o value bcloneused nas
        [ "$(findmnt -no SOURCE "$D")" = nas/immich ] && time sudo cp -aT --reflink=auto "$N" "$D"; echo "exit $?"
        zpool get -H -o value bcloneused nas; zfs list -o name,used,refer nas/immich

    -   `bcloneused` has risen by about what the dataset refers to. Where it has
        not, the data was copied, which takes the space twice and is as good.
    -   The `cp` exits 0, or 1 with nothing but `No such file or directory`,
        each for a file that immich deleted or renamed meanwhile. The
        second pass mends those. Any other error is answered first.
        One with no error above it is a dataset that is not mounted there, and
        nothing was cloned.
    -   A `cp` that was cut off is run again, by the same line, and clones
        everything again.

    **The way back from here to the end of step 5** leaves the library as it
    is, since nothing has touched it. The dataset is destroyed, and the line
    runs only while the dataset is beside the library and not in its place:

        [ "$(findmnt -no SOURCE "$D")" = nas/immich ] && [ "$(findmnt -no SOURCE -T "$N")" = nas ] && sudo zfs destroy nas/immich && { [ ! -e "$D" ] || sudo rmdir "$D"; }

    It asks nothing, and refuses a dataset that has a snapshot. From step 4 on,
    step 8's first two blocks follow. Last, here and on every way back below,
    the word of step 1 is taken back:

        mise x uv -- uv run dispatch say all 'the move of immich is off: /mnt/nas/Immich is where it was, and can be written again'

3.  **Rehearse the second pass**, with immich still running. `-n` changes
    nothing:

        time second_pass -n --stats
        tail -n 20 "$W/changes" | grep 'Total transferred'; grep -c '^\*deleting' "$W/changes"
        time { listing "$N" "$W/before"; listing "$D" "$W/after"; }

    **The two times together are what immich will be away for**, beside some
    five minutes for its stop, the probe and its start, and for the bytes that
    `Total transferred file size` names. **Over half an hour, the window is put
    off.** What answers it:

    -   **A long walk** is metadata that the first pass did not leave in memory.
        A second rehearsal right after the first shows what is left of it. One
        that stays long is a busy pool, and is taken again at an hour when no
        build runs.
    -   **Much to copy** is brought over now: `time second_pass`, without the
        `-n`, does it while immich runs, as often as it is wanted, and is
        rehearsed again after.

    The two listings differ by what changed since the pass. Step 4 follows the
    last rehearsal at once, while the metadata is in memory.

4.  **Hold what would start the server again, and then stop it.** `<issue>` is
    the one that the move is made under:

        mise x uv -- uv run dispatch hold <issue> 'immich is stopped while its library moves onto its dataset; lifted when it runs again'
        mise x -- gh run list --all --workflow deploy.yml --repo Aetf/kluster --limit 100 --json databaseId,status,conclusion --jq 'length, .[0].conclusion, (.[] | select(.status != "completed"))'
        copied
        [ -z "$(kub -n immich get replicationsource library upload -o jsonpath='{.items[*].status.lastSyncStartTime}')" ] && kub -n immich patch replicationsource library upload --type merge -p '{"spec":{"paused":true}}'; copied | tee "$W/copied"

    -   **What would start the server is an apply of `apps` that changes its
        Deployment**, which gives it its declared count. One that changes
        neither the Deployment nor a source leaves the count and the pause
        as they are, since the chain refreshes nothing of `apps`. So `main` held
        is enough: nothing lands but a pull request that names `<issue>`, and
        none of those is queued meanwhile.
    -   **What the hold lets by leaves both alone**: a bump that merges by
        itself has an empty preview, and a failed deploy, whose repair may land,
        is none where the last run was a success. No `apps` run is made from a
        checkout meanwhile.
    -   **A run made before the hold goes on**, so the second line is taken
        again until it prints the count and `success` alone. A count of 0 is no
        reading, and a `failure` is mended first, since its repair would come
        under the hold.
    -   **Both sources are paused**, though no copy can delete what an earlier
        one kept. A copy of a library that is half there would be that day's
        snapshot, and the good one of the same day gives way to it. And the
        first copy that finds the dataset reads all of it (step 8), which is
        not to begin before somebody has looked at immich.
    -   **They are paused only where no copy is under way**, and one that is is
        waited for, and the two lines taken again. A pause ends the mover's pod
        by a kill, which leaves its lock in the repository, and no copy
        succeeds after that until the lock is cleared. Where one was cut off
        all the same, that is done by `BackupStale`'s step for a lock that a
        killed copy left (cluster/storage.md §5), ahead of anything below.
    -   `copied` then prints `paused: true` twice, and last copies that are
        `Successful` and from the last day. `$W/copied` keeps their times for
        step 9.
    -   **A copy that comes due while they are paused**, at 11:00 UTC, shows as
        under way since then, though no pod of it runs: VolSync has begun it,
        and it waits for the sources to be resumed. It is left alone, and is
        no reason to resume them.

    Only then, since immich is away from here on:

        kub -n immich scale deployment/immich-server --replicas=0
        kub -n immich wait --for=delete pod -l app.kubernetes.io/name=immich-server --timeout=5m; holders; writers

    `holders` prints `qbittorrent` alone, and `writers` nothing under `Immich`,
    no address but the worker's and no call by version 3. The stop raises `RouteErrors` where
    somebody opens immich meanwhile. `BackupStale` fires 36 hours after the
    last copy, which a sitting that ends the same day does not meet. immich's
    other pods stay: none mounts the NAS.

5.  **The second pass, and the comparison** of every name, its kind, mode,
    owner, group and time, the size of a file and the target of a link:

        time second_pass; grep -c '^\*deleting' "$W/changes"
        listing "$N" "$W/before"; listing "$D" "$W/after"; cmp "$W/before" "$W/after" && cp "$W/before" "$W/moved" && echo same
        grep -c '^>f' "$W/changes"; sed -n 's/^>f[^ ]* //p' "$W/changes" | compared
        grep '^library/.*|f|' "$W/before" | shuf -n 200 | cut -d'|' -f1 | compared
        for d in profile backups; do diff -r "$N/$d" "$D/$d" && echo "same $d"; done

    The pass exits 0, and its count of changes is near the rehearsal's. The
    listings' counts are equal and not zero, and then `same`. What differs,
    `diff "$W/before" "$W/after" | head` says, and it is another `second_pass`
    that mends it, or step 2's way back.

    **The last three lines read content**, which the listings do not show: every
    file that this pass wrote, 200 of the originals, and the two directories
    that are neither copied off site nor made again. A file of the first
    pass shares its blocks with the library's own, so a sample of the originals
    is enough here, and the first copy off site reads all of them (step 9).
    The first prints a count and then as many `read`, the second `200 read`, and
    the third `same` twice.
    A name with a line break or a `|` in it can be reported as missing, and is
    compared by hand. The sample passes over one with a line break.

    `$W/moved` is the library as it was moved, which step 9 needs.

6.  **Swap the two, and reload the export**, so that the server serves the path
    from the dataset:

        sudo mv -T "$N" "$N.before" && sudo zfs set mountpoint="$N" nas/immich && { [ ! -e "$D" ] || sudo rmdir "$D"; }
        findmnt -no SOURCE "$N"; ls "$N"; ls "$N.before"
        grep '^nas/immich' /etc/zfs/zfs-list.cache/nas
        sudo exportfs -ra && sudo exportfs -s | grep '^/mnt/nas'

    They print `nas/immich`, the same directories twice, and the dataset's row,
    with `/mnt/nas/Immich` in it, in the cache that mounts it at a boot. Without
    that row it is not mounted there after a restart: `systemctl status
    zfs-zed`, which writes it. The last prints a line for each entry on
    `/mnt/nas`, and one for `/mnt/nas/Immich`, to `192.168.70.10`, with
    `mountpoint` among its options.

    **Where `zfs set` is refused as `busy`**, something holds `$D`, such as a
    shell that stands in it: `sudo lsof -w "$D"` names it. The library is then
    at `$N.before` and nothing is at `$N`. Nothing is lost, and the line is
    taken up from its `sudo zfs set`, since the `mv` is done, or the way back is
    taken.

    **The way back, from here to the end of step 7**, while nothing has written
    to the dataset, puts it beside the library again:

        [ -e "$N.before/library/.immich" ] && { [ "$(findmnt -no SOURCE "$D")" = nas/immich ] || { sudo exportfs -f && sudo zfs set mountpoint="$D" nas/immich && { [ ! -e "$N" ] || sudo rmdir "$N"; }; }; } && sudo mv -T "$N.before" "$N" && sudo exportfs -ra && findmnt -no SOURCE -T "$N"

    It prints `nas`. It leaves the dataset alone where the swap never moved it.
    A `busy` here is something that holds `$N`: a client's request that came
    between, after which the line is run again, or what `sudo lsof -w "$N"`
    names. Step 8's first two blocks follow and step 2's message, or step 5
    again.

7.  **Read the library from a pod, ahead of the server.** The probe is a pod
    of the server's image with the server's claim, which reads and ends:

        kub -n immich get deployment immich-server -o json | mise x -- jq '{apiVersion: "v1", kind: "Pod", metadata: {name: "library-probe"}, spec: (.spec.template.spec | {affinity, tolerations, securityContext, automountServiceAccountToken: false, restartPolicy: "Never", volumes: [.volumes[] | select(.name == "library")], containers: [.containers[] | select(.name == "server") | {name, image, securityContext, volumeMounts: [.volumeMounts[] | select(.name == "library")], command: ["sh", "-c", "df -h /data && ls -l /data/library/.immich"]}]})}' | kub -n immich create -f -
        kub -n immich wait pod/library-probe --for=jsonpath='{.status.phase}'=Succeeded --timeout=3m
        kub -n immich logs library-probe; kub -n immich delete pod library-probe

    **`Used` is what tells the two trees apart**, since both hold the marker:
    it is step 2's size of the dataset, under 1 TB, and not the 31 TB of the
    pool's root dataset. The worker can remember for a minute what the path
    led to, so a probe that shows the old one is made again after that, and
    step 6 before it. The marker `library/.immich` is listed.

    A probe that stays in `ContainerCreating` says why in `kub -n immich
    describe pod library-probe`. It is deleted whatever came of it.

8.  **Start immich, and look.**

        kub -n immich scale deployment/immich-server --replicas=1
        kub -n immich rollout status deployment/immich-server --timeout=10m

    An old photo opens at its full size, and a new one is uploaded and found
    under `$N` and not under `$N.before`. **Only then what was held is given
    back:**

        kub -n immich patch replicationsource library upload --type merge -p '{"spec":{"paused":false}}'
        mise x uv -- uv run dispatch hold <issue> --lift 'immich runs again'

    **The next copy off site reads the whole library again.** restic reads
    every file whose `inode` or change time is not as its last snapshot has it
    (`fileChanged`, `internal/archiver/archiver.go`, 0.19.1), and the
    clone gave each file new ones. It sends no content, since the repository has
    all of it, and writes the trees anew, some 22 MB. A single reader had
    44 MB/s from the disks, by which 750 GB are about 5 hours. `BackupStale`
    fires 36 hours after the end of the copy before, so one that begins at the
    next 11:00 UTC has until about 23:00. Over that, the alert is this copy's,
    and resolves as it ends. The copies after it are short again.

    Then the snapshots begin:

        sudo systemctl enable --now sanoid.timer && sudo systemctl start sanoid.service
        zfs list -t snapshot -o name,creation nas/immich
        sudo systemctl enable --now zfs-snapshot-age.timer && sudo systemctl start zfs-snapshot-age.service && cat /run/zfs-snapshot-age/snapshots.prom

    The list has a daily and a monthly one from this minute, and the gauge
    reads the time of the newest. Last, the word of step 1 is taken back:

        mise x uv -- uv run dispatch say all 'immich is on its dataset, and /mnt/nas/Immich can be written again; /mnt/nas/Immich.before is still to be left alone'

    **The way back, from here on**: what immich wrote since is on the dataset
    alone, so the tree that goes back is the dataset's and not the one set
    aside. It takes the two passes the other way: `cp -aT --reflink=auto` from
    `$N` to `$N.back` while immich runs, step 4, and then

        sudo systemctl disable --now sanoid.timer zfs-snapshot-age.timer
        [ "$(findmnt -no SOURCE "$N")" = nas/immich ] && sudo rsync -aHX --delete --modify-window=-1 "$N/" "$N.back/" && listing "$N" "$W/dataset" && listing "$N.back" "$W/back" && cmp "$W/dataset" "$W/back" && echo same
        sudo exportfs -f && sudo zfs set mountpoint="$D" nas/immich && { [ ! -e "$N" ] || sudo rmdir "$N"; } && sudo mv -T "$N.back" "$N" && sudo exportfs -ra && findmnt -no SOURCE -T "$N"

    The last line is run only after `same`, and prints `nas`. Step 7, whose
    `Used` is then the 31 TB, and this step without the snapshots follow, and
    then step 2's message. The dataset is destroyed by hand once that has stood,
    with its snapshots.

9.  **Delete the directory that was set aside**, and only after this:

    -   a daily snapshot is there, step 8's or a later one;
    -   the first copy of each source after step 8 is `Successful`, by `copied`,
        and what differs between it and the last one before the move is
        accounted for, by the comparison below;
    -   immich has served for a day with no photo missing.

    **The comparison of every byte.** That copy read each original whole (step
    8), and `restic diff` sets it against the last one before the move. It reads
    trees alone, so it answers at once. How much the copy added says nothing
    of it: a damaged photo adds as little as a new one. It is run for each of
    the two repositories, in a shell of its own with the setup of the archive
    bucket's runbook (§12), for `R=library` and for `R=upload`, and then:

    ```sh
    O=/mnt/nas/Immich.before/$R; cat /var/lib/build/kluster/records/library-move/copied; rs snapshots
    compared_with_before() { local n=0 l k p; while IFS= read -r l; do [[ $l =~ ^([-+MT])\??\ +(/.*[^/])$ ]] || continue; k=${BASH_REMATCH[1]} p=${BASH_REMATCH[2]}; if [[ $k == [MT] && $p != *.xmp ]]; then echo "changed: $p"; elif [ ! -e "$O$p" ]; then n=$((n + 1)); elif [ ! -e "$L$p" ]; then echo "gone: $p"; elif cmp -s "$O$p" "$L$p" || [[ $p == *.xmp && $L$p -nt $O$p ]]; then n=$((n + 1)); else echo "differs: $p"; fi; done <<<"$1"; echo "$n settled"; }
    arrived_since() { rs ls --json --recursive "$1" / > "$D/ls" && mise x -- jq --raw-output0 'select(.type == "file") | .path' "$D/ls" | LC_ALL=C sort -z > "$D/copied" && find "$O" -type f -printf '/%P\0' | LC_ALL=C sort -z > "$D/aside" && echo "$(tr -cd '\0' < "$D/copied" | wc -c) in the copy, $(tr -cd '\0' < "$D/aside" | wc -c) set aside" && LC_ALL=C comm -z -13 "$D/copied" "$D/aside" | while IFS= read -r -d '' p; do if cmp -s "$O$p" "$L$p" || [[ $p == *.xmp && $L$p -nt $O$p ]]; then echo same; else echo "by hand: $p"; fi; done | sort | uniq -c; }
    a=<the last before the move>; b=<the first after step 8>
    grep -vc '|' /var/lib/build/kluster/records/library-move/moved; arrived_since "$a"
    d=$(rs diff "$a" "$b") && tail -n 8 <<<"$d" && compared_with_before "$d"
    ```

    `copied` has the end of the last copy before the move, in UTC, and the list
    of snapshots is in local time. Where the first one after step 8 has given
    way to a later one of its day, that one is taken.

    **`grep` counts the names with a line break**, which the `diff` prints on two
    lines and the function below it does not read. It prints 0, or those files
    are compared by hand, `find "$O" -name $'*\n*'`.

    **`arrived_since` compares what came, or was renamed, after the last copy
    before the move**: each file that was set aside and that the copy does not
    have under its name. No copy off site has such a file as it was, so the
    directory that was set aside is the one place that does, and the `diff`
    cannot judge it. It prints how many files the copy and the directory have,
    neither of them 0, and then how many are the `same`, a sidecar that immich has
    written again since among them. One `by hand` is missing from its place, or
    differs, and is accounted for as `gone` and `differs` below are.

    **The `diff` judges every other file.** The summary of `restic` comes
    first, and without it there is no reading. A line is settled where the file
    was not set aside, since immich had deleted or renamed it ahead of the
    stop, or it came after the move; or where both trees have the same content;
    or where it is a sidecar that immich has written again since. Every other is
    printed, and nothing is deleted before each is accounted for, and each `by
    hand`:

    -   **`gone`** is a file that the dataset no longer has. One that was
        renamed since, or moved out of `upload`, is under its new path after a
        `+` in the `diff` of `library`, and the two paths have no line in
        common that would show a damage, so they are compared by hand, `cmp
        "$O<path>" /mnt/nas/Immich/library/<new path>`. One that was deleted in
        immich is known to whoever did it. Any other is copied back: `cp -a
        "$O<path>" "$L<path>"`.
    -   **`changed` is a photo or a video whose content is not what was copied,
        and `differs` a file that the two trees hold differently. Either is a
        stop.** immich writes to no original once it is stored. Nothing is
        deleted, and `cmp "$O<path>" "$L<path>"` says which it is:
        -   **They differ**: the clone is damaged, and the directory that was set
            aside has the file as it was. That one is looked at, and copied over
            the other: `cp -a "$O<path>" "$L<path>"`. One damaged file puts the whole
            clone in doubt, so both trees are read whole, for hours, which names
            every other one: `sudo rsync -aHXnc --itemize-changes
            /mnt/nas/Immich.before/ /mnt/nas/Immich/ | grep '^>fc'`.
        -   **They are the same**: the file was changed ahead of the stop, and
            not by the move. What it was is in the last copy before, and comes
            back by the bucket's runbook.

        After the next copy the comparison is made again, from the same
        snapshot before the move to the newest, and passes with no such line.

    **It leaves out what is not copied off site**: `thumbs/` and
    `encoded-video/`, which immich makes again, and `profile/` and `backups/`.
    Step 5 is the comparison of those, by the listings of all four and the
    content of the last two.

    **The directory is then held against the listing that step 5 kept.** A
    rename leaves every entry as it was, so what differs was written after it,
    by one of the writers above, and is nowhere else:

        listing "$N.before" "$W/last" && cmp "$W/moved" "$W/last" && echo untouched

    Where it does not print `untouched`, nothing is deleted. `diff "$W/moved"
    "$W/last"` names what came or changed, and each is looked at, and copied
    into its place under `$N` by hand where it is to be kept. That done, `mv
    "$W/last" "$W/moved"` has the directory as it now is, and the line is run
    again.

    After `untouched` comes the deletion, which has no way back. It asks for
    all of it once more: that the dataset is what is mounted at `$N`, and that
    the directory is still as it was moved:

        [ "$(findmnt -no SOURCE "$N")" = nas/immich ] && listing "$N.before" "$W/last" && cmp "$W/moved" "$W/last" && sudo rm -rf --one-file-system "$N.before" && rm -r "$W" && echo deleted

    It gives back little space, since what both trees hold stays. From then on
    a file is deleted for good only when no snapshot holds it either.

**What no run has shown**: the time either pass takes over this many files, the
swap of the dataset's mount point, and a pod's mount of the path after it.

### 10.8 immich's library, from a snapshot

This is how a file, or the whole library, comes back from a ZFS snapshot of
`nas/immich`, as many as the policy keeps (physical/homelab-host.md §4), on
the pool the library itself is on. **What is looked in first is immich's own
trash**, which keeps a photo for 30 days. What no snapshot holds, or what went
with the pool, is in the archive bucket, which has `library` and `upload` for
as far back as the database goes (cluster/storage.md §5, item 5). It is restored
by the bucket's own runbook, in §12.

The setup is that of §10.7, and

```sh
N=/mnt/nas/Immich; Z=$N/.zfs/snapshot; R=$N/.restored; A=$N/.replaced
zfs list -t snapshot -o name,creation,used -s creation nas/immich
```

`$Z/<name>/` is the whole library as it was, read-only, with `<name>` what
follows the `@`. The directory `.zfs` shows in no listing and opens all the
same, on the host alone. The time in a name is in UTC, and `creation` in the
host's own zone.

**Ahead of an upgrade of immich, or of anything that rewrites its files, a
snapshot is taken by hand**, with the server stopped (§10.7, step 4) where it
is to match the database to the second:

    sudo zfs snapshot nas/immich@before-<what>-$(date -u +%F)

It stays until it is removed, `sudo zfs destroy nas/immich@<name>`, and holds
all that is deleted meanwhile.

**One file.**

1.  **Find it**, by its name or a part of it:

        find "$Z"/*/library "$Z"/*/upload -name '<file>*' -printf '%p %s %TF\n'

    `<path>` below is what follows the snapshot's name, as
    `library/<user>/2026/<file>`. The newest snapshot that has it is taken,
    unless the file was spoiled and not deleted: then the newest from before
    that. A sidecar, `<file>.xmp`, goes with it.

2.  **Does immich still have its row?**

        kub -n immich exec immich-db-1 -c postgres -- psql -U postgres -d app -c "select id, status, \"deletedAt\", \"originalPath\" from asset where \"originalPath\" like '%<file>'"

3.  **With a row, the file goes back to its place**, and immich serves it
    at once:

        mkdir -p "$(dirname "$N/<path>")" && cp -a --reflink=auto "$Z/<name>/<path>" "$N/<path>"

    The row names the place, as `/data/<path>`. Where that is another path
    than the snapshot's, the photo was renamed since, and the row's is the
    one it goes to. A row in the trash is restored in immich.

4.  **Without a row, it is uploaded again.** immich never looks for files in
    its own `library/`, so one put there stays unknown to it. The file is
    copied out of the snapshot to where its owner uploads it from, the web page
    or a phone, and immich takes it as a new photo with its own date and
    place. immich's command-line client sends `<file>.xmp` with it, which
    holds the description, the rating, the tags, and a corrected date or place.
    **The albums it was in, its faces, whether it was a favorite, and its
    comments went with the row.** They can be read
    beside the database, at a time before the deletion (§3.8, "An
    older point of a database is read beside it").

**The whole library, as of a snapshot**, in step with the database.

**`zfs rollback` is not the way.** It goes back to the newest snapshot alone,
unless it is told to destroy every one taken since (`zfs-rollback(8)`, `-r`),
and it throws away what the library holds now. The files are cloned out of the
snapshot instead, while immich runs if it can, which takes as long as the first
pass of §10.7 and no space, and leaves every snapshot.

1.  **Choose the snapshot, by the time the database goes back to.** For a
    database at `<time>`, it is the first one taken after `<time>`: every file
    that the database names was on the NAS by then, but for one deleted or
    renamed between the two. That one is in the snapshot before, `<earlier>`,
    if it was there by then. Neither has, where the database looks for it, a
    file that came after `<earlier>` and was deleted, or renamed, ahead of
    `<name>`. A renamed one is in `<name>` under its new path, and so is one
    that was in `upload/` at `<time>` and that immich moved into the library
    since: `find "$Z/<name>/library" -name '<file>'`. One taken by hand with the
    server stopped needs no `<earlier>`, for a database that goes back to that
    stop.

    **Where these snapshots do not reach**, the copies in the archive bucket
    do, since they go back as far as the database. The files are then those of
    the first copy taken after `<time>`, filled up from the one before, of
    `library` and of `upload`. A file that came and went between two snapshots
    can be in a copy too: the snapshots are taken at 00:00 UTC, and the copies
    at 11:00.

2.  **Put it together beside what is there**, inside the dataset, while immich
    runs if it can. **Out of a snapshot**:

        mkdir "$R" "$A"
        cp -aT --reflink=auto "$Z/<name>" "$R"; echo "exit $?"
        for d in library upload; do cp -a --reflink=auto --update=none "$Z/<earlier>/$d/." "$R/$d/"; done
        ls -l "$R"/*/.immich

    The third line adds what `<name>` lacks and writes over nothing. It also
    brings back files that the database does not name, which immich leaves
    alone, and it is left out where the database does not go back. The last
    lists a marker in each directory that step 6 names, without which immich
    does not start.

    **Out of the archive bucket**, `mkdir "$R" "$A"` is all that this shell does.
    The rest is done in two shells of their own, since the setup of the
    bucket's runbook (§12) gives `R` another meaning: one with it for
    `R=library`, and one for `R=upload`. In each, that runbook's steps ask for
    all the packs and wait until they can be read, and then, `<copy>` being the
    first after `<time>` and `<copy before>` the one before it:

        rs restore "<copy>:/" --target "/mnt/nas/Immich/.restored/$R" --verify
        rs restore "<copy before>:/" --target "/mnt/nas/Immich/.restored/$R" --overwrite never
        chgrp -R nas "/mnt/nas/Immich/.restored/$R"; ls -l "/mnt/nas/Immich/.restored/$R/.immich"

    The second adds what the first lacks, and is left out where the database
    does not go back.

3.  **Hold `main`, pause both sources and stop immich**: §10.7, step 4.

4.  **Take a snapshot of what is there now**, which is the way back from all
    of this:

        sudo zfs snapshot nas/immich@before-restore-$(date -u +%F)

5.  **Take the database back** to `<time>`, by §3.8, "An older point of a
    database is read beside it", and its copy of the whole database. Only
    where it goes back too: where the files alone were lost, it stays, and the
    snapshot is the newest that has them.

6.  **Put the clone in place, start immich, and look.**

        put() { local d; for d in "$@"; do mv -T "$N/$d" "$A/$d" && mv -T "$R/$d" "$N/$d" || { echo "stopped at $d"; return 1; }; done; ls -l "$N"/*/.immich; }
        put library upload thumbs encoded-video profile backups

    Out of the archive bucket, the second line is `put library upload`. The other
    directories stay as they are, and the thumbnails and transcodes that are
    then missing are made again from immich's `Job Queues` page, `Missing` of
    each of the two jobs. The list at the end has a marker in each of the
    directories that the line above names.

    §10.7's step 8 follows, but for the snapshots, which went on. Photos from
    around `<time>` open at full size. The next copy off site reads every file
    again, as the one after the move did (§10.7, step 8), and sends only content
    that no copy has held. What was copied before stays in the copies of its
    days.

    **The way back**: step 3 again, the directories of `$A` put back in the
    place of the new ones, and the database taken forward the way it went
    back.

7.  **Once it has stood**, `$A` and what is left of `$R` are deleted, `rm -rf
    /mnt/nas/Immich/.replaced /mnt/nas/Immich/.restored`, and then the
    snapshot of step 4, by its name.

**What no run has shown**: a whole library brought back this way.

## 11. The GPU's playbooks

What to do when a node stops offering its Intel GPU (`NodeGpuUnavailable`),
and how to read whether an application's own work ran on the GPU (§11.2).
The GPU is offered by the Intel device plugin, whose DaemonSet,
`intel-gpu-plugin-gpu`, runs in the namespace `inteldeviceplugins-system`
on a node NFD labels `intel.feature.node.kubernetes.io/gpu=true`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1, item 7).
The commands below run from the root of the checkout.

### 11.1 A node stops offering its Intel GPU

**Trigger: `NodeGpuUnavailable`**, `routine`, one alert per node, by its
`node` label: for five minutes kube-state-metrics has reported the node's
allocatable `gpu.intel.com/i915` capacity (`gpu_intel_com_i915`) as `0`, or
absent while `gpu.intel.com/monitoring` (`gpu_intel_com_monitoring`) stays
positive. Both series are read through their last value across a short
scrape gap, so a restart of kube-state-metrics neither starts the hold over
nor resolves the alert (§6.4).

A pod that already runs on the GPU keeps its device, which the kubelet's
checkpoint holds, so existing consumers keep serving silently while the
node offers no GPU. The first pod that starts, restarts or rolls onto a
replacement stays `Pending` with `Insufficient gpu.intel.com/i915` until
registration is restored.

**Gist**:

1. **Read what the node offers and check the plugin pod.** Read the node's
   allocatable GPU resources,
   `mise x -- kubectl get nodes -o custom-columns='NAME:.metadata.name,GPU:.status.allocatable.gpu\.intel\.com/i915,MON:.status.allocatable.gpu\.intel\.com/monitoring'`,
   and the plugin's pod,
   `mise x -- kubectl -n inteldeviceplugins-system get pods -o wide`:
   - **An offer of `0`, or none, beside a plugin pod `Running` on the node**
     is usually the plugin having lost its registration with the kubelet
     (for example after a kubelet restart). Its log,
     `mise x -- kubectl -n inteldeviceplugins-system logs <pod>`,
     shows the `i915` socket shut down with no registration after it.
     Delete that pod,
     `mise x -- kubectl -n inteldeviceplugins-system delete pod <pod>`:
     the DaemonSet starts another, which registers again, and the pods
     already on the GPU keep their devices through the kubelet's
     checkpoint. If the log shows no registration drop, or the replacement
     pod still offers no `gpu.intel.com/i915`, continue with step 3.
   - **No plugin pod on the node, or a plugin pod that is not `Running`**
     goes to step 2.
2. **Check the NFD label and the plugin pod's own state.** Read the node's
   label,
   `mise x -- kubectl get nodes -L intel.feature.node.kubernetes.io/gpu`.
   NFD sets `intel.feature.node.kubernetes.io/gpu=true` on a node whose
   Intel GPU has `i915` or `xe` loaded:
   - **Label missing:** check whether NFD's worker is running on the node,
     `mise x -- kubectl -n node-feature-discovery get pods -o wide`. If
     NFD's worker is healthy, the worker's A380 is not bound to `i915`
     ([physical/homelab-host.md](physical/homelab-host.md) §3): continue
     with step 3.
   - **Label present, plugin pod failing:** inspect its events and logs,
     `mise x -- kubectl -n inteldeviceplugins-system describe pod <pod>`
     and
     `mise x -- kubectl -n inteldeviceplugins-system logs <pod>`, then
     check the kernel log in step 3 if the plugin cannot find or open
     the GPU device on the node.
3. **Read the worker's kernel log**, the lines of the GPU's driver, `i915`,
   and of `mei`, which its media firmware loads through:

       log=$(mise x -- talosctl -n <worker> dmesg) && head -n 1 <<<"$log" && grep -E 'i915|mei' <<<"$log"

   The first line it prints is the oldest the log holds, with its time. The
   log is a ring that Talos writes its services' lines into as well, so on
   a worker long up the boot's lines are overwritten:

   - the first line holds `Linux version`: the log reaches back to the
     boot, and the driver's start is in it. No line of `i915` or `mei` is
     then a worker without the GPU or its driver
     ([physical/homelab-host.md](physical/homelab-host.md) §3), and not a
     driver without errors;
   - the first line is later than boot: an earlier error can be among the
     lines overwritten, so an empty match is no clean reading. Restart the
     worker, its pods drained as §3.2's window drains them, and read the
     log again once it is back.

   | The lines show | Cause | Answer |
   | --- | --- | --- |
   | a `dg2_*` firmware blob that did not load | the Talos image, or the extensions in it ([physical/homelab-host.md](physical/homelab-host.md) §3) | revert the release that moved them (§2) |
   | a `GPU HANG`, or a reset that failed | a hung GPU | restart the worker, its pods drained as §3.2's window drains them, and where the fault persists, the homelab host |

   **Not established, and read by the first hang**: whether a restart of
   the worker clears a hung GPU, or only one of the host does.
4. **Done when**
   `mise x -- kubectl get nodes -o custom-columns='NAME:.metadata.name,GPU:.status.allocatable.gpu\.intel\.com/i915'`
   shows the plugin's share cap (`_SHARE_CAP` in `components.gpu`) on the
   node again and `NodeGpuUnavailable` resolves at the next evaluation. To
   confirm an application's own work uses the GPU once capacity is back,
   run the readings of §11.2.

### 11.2 Whether an application's work ran on the GPU

**When**: in Wave C's soak ([cluster/migration.md](cluster/migration.md)
§2), and whenever an application's use of the GPU is in question.
immich serves on without the GPU and fails nothing, so its own lines are
what tells; jellyfin fails the playback. `vl` and `kub` are the
functions of §8.7, and `<a>` and `<b>` the span's ends, in the form it
gives them. Each reading prints counts or lines, and one that prints
neither is no reading. The lines quoted are those of the pinned images,
so a release of immich or jellyfin that rewords one is read here first.

**immich's transcodes**:

    vl '_time:[<a>, <b>) kubernetes.pod_namespace:="immich" kubernetes.container_name:="server" | stats count() if (*"with QSV-accelerated encoding"*) started_on_the_gpu, count() if (*"QSV acceleration disabled"*) made_again_in_software, count() if (*"Successfully encoded"*) finished, count() if (*"No /dev/dri devices found"*) no_device'

It passes with `started_on_the_gpu` above 0, `made_again_in_software`
and `no_device` at 0, and `finished` equal to the first, less what is
still running. A `Transcoding video` line, which the first count is of,
proves nothing alone: it is written before the encoder opens, and is the
same for a video whose picture is copied and only its sound transcoded.
So the span holds at least one video that is not H.264, the one codec
immich leaves alone; an HEVC video from a phone is one. The filters
match inside a word on purpose. immich colors its lines, the color code
runs into a message's first word, and a phrase filter that opens with
that word finds nothing.

**immich's machine learning**, from the graphs it keeps in its cache,
one directory for each kind of device, and from its log:

    kub -n immich exec deploy/immich-machine-learning -- find /cache -path '*/openvino/*' -name manifest.json -printf '%TY-%Tm-%TdT%TH:%TM %p\n'
    vl '_time:[<a>, <b>) kubernetes.pod_namespace:="immich" kubernetes.container_name:="machine-learning" | stats count() lines, count() if (*"Falling back to"*) fell_back'

It passes when the first lists at least one graph, every one of them
under a directory named for a GPU, `openvino/<version>-<units>eu/`, and
the second counts `lines` above 0 and `fell_back` at 0. A graph directly
under `openvino/<shape>/` was prepared by a process that saw no GPU, and
the graph's own time says when. The cache starts empty at immich's land,
so the list covers everything since. The log's line `Setting execution
providers to` names `OpenVINOExecutionProvider` whether there is a GPU or
not, and is no evidence of one.

**jellyfin's transcodes**:

    vl '_time:[<a>, <b>) kubernetes.pod_namespace:="jellyfin" (*"-codec:v:0 "* OR *"FFmpeg exited with code"* OR *"Killing FFmpeg process"*) | extract "-codec:v:0 <encoder> " | sort by (_time) | fields _time, encoder, _msg'

It passes when a transcode played on purpose shows an encoder ending
`_qsv` or `_vaapi`, and an exit code of 0 after it. `copy` is no
transcode, and `libx264` is one its settings kept off the GPU. An error
code right after `Killing FFmpeg process` is jellyfin stopping a
transcode nobody watches anymore.

## 12. The volumes' playbooks

What to do when a backed claim's last copy is empty, or when what it read
goes unread (§12.1); when a claim gets no volume (§12.2); when a node's
thin pool is missing or fills (§12.3); when a claim of `local` fills
(§12.4); and when a node's kernel reports a failed read or write (§12.5).
The commands below run from the root of the checkout, with
`<namespace>` the claim's namespace.

A backed claim is declared through `claim` on the application base under a
retention class
(`kluster.components.apps.storage`,
[declarative/workloads.md](declarative/workloads.md) §3), in its
application's namespace: the claim, its restic source, its repository
at `volsync/<namespace>/<name>` in the backup bucket
([cluster/storage.md](cluster/storage.md) §5), and the repository's
Secret `<name>`. Its backup is watched by two families: its freshness,
`BackupStale` ([cluster/storage.md](cluster/storage.md) §5), and the
files its source's mover read at each sync, which the backup-sizes reader
in `monitoring` serves under the claim's namespace and repository, its
base name
(`kluster.components.monitoring.backup_sizes`). In §12.1, `<name>` is the
claim's base name.

The entries from §12.2 on share one setup. `NODE` is a node's name
(`cp2`, `worker`), the one the alert names or the one a step reads. The
lines are entered again, all of them, whenever the node or the driver's pod
on it is another, since a `NODE` entered alone leaves `ADDR` and `POD` those
of the node before:

```sh
NODE=<node>
kub() { mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" "$@"; }
tal() { mise x -- talosctl --talosconfig ~/.talos/kluster "$@"; }
ADDR=$(kub get node "$NODE" -o json | mise x -- jq -r 'first(.status.addresses[] | select(.type == "InternalIP" and (.address | contains(":") | not)) | .address)')
POD=$(kub -n topolvm-system get pods -l app.kubernetes.io/component=node --field-selector spec.nodeName="$NODE" -o jsonpath='{.items[0].metadata.name}')
on_node() { kub -n topolvm-system exec "$POD" -c thin-pool -- "$@"; }
node_lvm() { on_node nsenter -m -u -i -n -p -t 1 /sbin/lvm "$@"; }
volumes() { objects=$(kub get logicalvolumes.topolvm.io,persistentvolumes -o json) && mise x -- jq -r --arg n "$NODE" '([.items[] | select(.kind == "PersistentVolume" and .spec.claimRef) | {key: .metadata.name, value: "\(.spec.claimRef.namespace)/\(.spec.claimRef.name)"}] | from_entries) as $claims | [.items[] | select(.kind == "LogicalVolume" and .spec.nodeName == $n)] | (.[] | "\(.metadata.uid) \(.spec.size) \($claims[.spec.name] // .spec.name)"), "\(length) volumes on \($n)"' <<<"$objects"; }
echo "$NODE $ADDR $POD"
```

The last line prints three words, or the setup has failed. `on_node` runs a
command beside the storage driver on the node, and `node_lvm` the node's own
LVM. `volumes` prints every volume of `local` the cluster has on the node:
its identifier, its declared size, and its claim, or its own name where it
is a snapshot. It ends with their count and the node's name, and a list that
does not end so is no reading.

**What no run has shown**, so that a step that does otherwise is written on
the alert's issue rather than repeated: a partition `r-local` dropped alone
and made again, and the physical volume of no group a cut-off making should
leave; a driver whose readings stopped, and its return with its pod; a
volume no object names read, and removed; a pool's metadata grown, alone
or with its pool on a grown disk; a claim of `local` grown; and a volume
whose filesystem shut down, mounted again.

### 12.1 A volume's empty copy

**Trigger: `BackupEmpty`**, `routine`, one alert per claim, by its
namespace and repository: for a day and an hour, the last copy of a
backed claim has read no file. Under a daily class that is two empty
copies, so a source's first copy, which VolSync takes as soon as the
source is made and mostly ahead of what the application first writes,
raises nothing by itself. Under a weekly class it is one. The claim is
empty, or its source copies another place than the application writes to.
The alert resolves at the next copy that holds a file. A sync that fails
takes it out as well, and starts the day over, and a failure that lasts
raises `BackupStale`.

1.  **Read the sync.** The alert's repository is its source's
    `.spec.restic.repository`, and the claim it copies its
    `.spec.sourcePVC`:
    `mise x -- kubectl -n <namespace> get replicationsource -o custom-columns=NAME:.metadata.name,REPOSITORY:.spec.restic.repository,CLAIM:.spec.sourcePVC`
    names the source and the claim, and
    `mise x -- kubectl -n <namespace> get replicationsource <source> -o jsonpath='{.status.latestMoverStatus.logs}'`
    prints `Directory is empty skipping backup`, where the mover took no
    copy, or `processed 0 files`, where it copied directories that hold
    no file.
2.  **Read where the application writes, and what the claim holds.** This
    prints each container that mounts the claim, and where:

        mise x -- kubectl -n <namespace> get pods -o json | mise x -- jq -r --arg c <claim> '.items[] | .metadata.name as $pod | [.spec.volumes[]? | select(.persistentVolumeClaim.claimName == $c) | .name] as $volumes | .spec.containers[] | .name as $container | .volumeMounts[]? | select(.name | IN($volumes[])) | "\($pod) \($container) \(.mountPath)"'

    The application's data path is in its component, its configuration or
    its log. This lists the claim as it stands now, where the image has
    `ls`:

        mise x -- kubectl -n <namespace> exec <pod> -c <container> -- ls -lA <mountPath>

    The most files a copy of the claim read in the last 31 days is in the
    recent store, and nothing is printed where it holds none:

        mise x -- kubectl get --raw "/api/v1/namespaces/monitoring/services/vmsingle-monitoring-victoria-metrics-k8s-stack:8428/proxy/api/v1/query?query=$(mise x -- jq -rn --arg q 'max by (namespace, repository) (max_over_time(backup_claim_files{namespace="<namespace>", repository="<name>"}[31d]))' '$q | @uri')"

3.  **Which case:**
    -   **The application writes somewhere other than its claim**: its
        data path is under no path step 2 printed, or it runs and step 2
        printed none of its containers. What it wrote is in no backup. On
        its container's own filesystem or an `emptyDir` it goes with the
        pod, so nothing restarts the pod until that data is copied out of
        it. Then its component is repaired, and the data is put on the
        claim.
    -   **The claim was emptied**, or made again and not restored: the
        data path is on the claim, and the recent store reads a count
        above zero, whatever the claim holds by now. Hold the source first
        (§3.8, "A source is held"). **Then ask whether the files went on
        purpose**, of the application's log or its user, since a restore
        brings back what was deleted. Where they did, the source is
        resumed, and the last case below applies. Where they did not, the
        claim is filled again by deleting it and running `make-again`
        (§3.8), and the source is resumed after that.

        The older copies stay for their class's retention, which is §3.8's
        deadline. A run that skipped the empty claim removed none of them.
        Each copy taken does, one of empty directories and one of what the
        application writes afresh alike, and the second also resolves the
        alert, so an alert that resolved by itself does not say the data
        is back.

        Where the source has taken such a copy, its newest copy is not the
        one to restore, and the claim is made again under a
        `restore_as_of`
        ([declarative/workloads.md](declarative/workloads.md) §2) at any
        time after the newest real copy and before the first copy of the
        emptied claim. Neither the alert's start nor a moment ahead of it
        is such a time: the alert starts a day and an hour after the first
        empty sync ended. The making's log line, `restoring snapshot <id>
        … at <time>`, says which copy it took.

        **The source is resumed** only once that line names a real copy and
        the application has passed §3.8's judgment, as §3.8 resumes one. Its
        first command deletes the clone `volsync-<claim>-src`: one made
        ahead of the restore is of the emptied claim, and the resumed source
        would copy it in place of the restored one.
    -   **The application first wrote after the last copy**: the data path
        is on the claim, which holds files now, and the recent store reads
        zero. The alert is left to the next copy.
    -   **The claim is empty, and rightly so**: the data path is on the
        claim, which holds no file, and the application has had nothing to
        write there, or its user removed what there was. Where that is its
        ordinary course, its declaration says so with its reason,
        `backed(…, may_be_empty='<reason>')`
        ([declarative/workloads.md](declarative/workloads.md) §3), and the
        alert resolves within minutes of the apply. Where the first write
        is only still to come, the alert is left to the copy after it.
4.  **Done when** the alert resolves by a copy that read the
    application's files, or by that declaration.

**Trigger: `BackupFilesUnread`**, `routine`, one alert per claim, by its
namespace and repository: the claim's last sync succeeded, and its
source's status holds neither line the reader reads, restic's
`processed` line or the mover's empty-claim line. The copy may be empty,
and `BackupEmpty` cannot say so while this stands. Read the status as
`BackupEmpty`'s step 1 does. What leaves a status so:

-   **A log VolSync could not read.** Where the mover's pod is gone, or
    its log does not read, VolSync records the sync as `Successful`
    with an empty log. The count is lost for that sync alone, and the
    alert resolves at the next sync, which is a week under `BULKY`.
-   **A log cut short.** The status keeps the tail of VolSync's filter of
    the log, the last `MOVER_LOG_MAX_BYTES` of it, 1024 by default, cut
    from the front, which a copy's kept lines do not fill. A status whose
    log starts mid-line and holds no `processed` line is one cut there,
    and the claim's next copies are cut there too. Raise the bound in
    the environment of the controller, which
    `kluster.components.backup.volsync` installs from VolSync's chart;
    the chart has no value for it.
-   **A release that moved a line.** A release of VolSync that moved its
    filter, or of restic that moved its summary: repair the reader
    (`kluster.components.monitoring.backup_size_reader`), whose
    tripwire, `tests/test_backup_sizes.py`, reads the pinned mover's
    script's output.
-   **VolSync publishing the count itself**, which is the reader's
    removal condition (`kluster.components.monitoring.backup_sizes`).

Done when a sync's count is read and the alert resolves.

### 12.2 A claim that gets no volume

**Trigger: `ClaimPending`**, `routine`, one alert per claim, by its
namespace and name: for 30 minutes the claim has been `Pending` while a
pod that mounts it has been `Pending` too. A claim no pod mounts raises
nothing, since `local` makes a volume only once a pod needs it. The claim
may be of any class, and it may be one a backup makes for itself.

1.  **Read the claim and its pod.**

        kub -n <namespace> describe pvc <claim>
        kub -n <namespace> get pods --field-selector status.phase=Pending
        kub -n <namespace> describe pod <pod>

    The first ends in the claim's events, the last in the pod's. The
    events say which case this is. Two warnings on a claim with a data
    source say nothing is wrong. `ClaimMisbound`, `Two claims are bound to
    the same volume`, is left by each making of the claim, as its filled
    volume is handed to it.
    `VolSyncPopulatorReplicationDestinationNoLatestImage`, `Unable to
    populate volume, waiting for replicationdestination to have
    latestImage`, says only that the restore has not finished.
2.  **Which case:**
    -   **The claim's `DataSource` is a `ReplicationDestination`, and
        `volume.kubernetes.io/selected-node` in its annotations names a
        node**: the claim is restoring itself, and its pod waits for it.
        Go to "A claim that restores itself", below. The scheduler waits
        for such a claim ten minutes at a time, so its pod's
        `FailedScheduling` may say `binding volumes: context deadline
        exceeded`, which is that wait. Where the annotation names no node,
        the pod has not been placed, and the next two cases are the
        claim's too. A claim named `volsync-<claim>-dest` or
        `volsync-dst-<claim>-cache` belongs to the restore of `<claim>`, and
        is read there as well, with `<claim>` as the claim.
    -   **The pod's `FailedScheduling` says `node(s) did not have enough
        free storage`**: no pool on a node the pod may run on has room for
        the claim at its declared size, and no node has been chosen. Make
        room, step 3.
    -   **The pod's `FailedScheduling` gives other reasons alone**, such
        as a taint, an affinity or the memory no node has left. The claim
        waits on the pod, and the pod is what to repair: §13.3, step 2.
    -   **The claim's `ProvisioningFailed` says `code =
        FailedPrecondition desc = no enough space left on VG: free=<bytes>,
        desiredSize=<bytes>`**: the claim is a copy of another volume,
        such as the clone a backup reads in `local-clone`, and a copy is
        made on its source's node alone. The copy asks for `desiredSize`,
        and that node's pool has `free` left. The copy is asked for again
        at most every 5 minutes, and binds by itself once there is room: step 3,
        on the node that `volume.kubernetes.io/selected-node` names in the
        claim's annotations, or, where it names none, on the node of the
        claim the copy's `dataSource` names.
    -   **The claim's `ProvisioningFailed` says `code =
        ResourceExhausted desc = no enough space left on VG`**: the node
        was chosen by a figure up to a minute out of date, and another claim
        took the room. The scheduler chooses again by itself, so this one is
        read again after a minute: it binds, or it becomes the first case.
    -   **The claim says it is waiting for a volume to be created by
        `topolvm.io`, and no failure follows.** The driver's controller is
        not answering. `kub -n topolvm-system get pods` shows whether it
        runs, and
        `kub -n topolvm-system logs deploy/topolvm-controller -c csi-provisioner --tail=50`
        what it last did. A controller that does not run is a workload's
        case, §13.3.
    -   **The claim's `FailedBinding` says `volume "<volume>" already bound
        to a different claim.`** The claim is of the class `nas` or
        `node-volume`, which its component declares with its volume
        (cluster/storage.md §3.3). It was deleted by hand and made again,
        and the volume is still kept for the deleted one. The volume object
        holds no data, so it is deleted, and an apply of `apps` that
        refreshes it makes it again. The claim then binds. `U` lists its one
        URN, and nothing runs where it does not:

            U=($(mise x uv -- uv run ci-stack apps stack export | mise x -- jq -r --arg v <volume> '.deployment.resources[] | select(.type == "kubernetes:core/v1:PersistentVolume" and .outputs.metadata.name == $v) | .urn'))
            [ ${#U[@]} -eq 1 ] && kub delete pv <volume>
            [ ${#U[@]} -eq 1 ] && mise x uv -- uv run ci-stack apps up --refresh --run-program "${U[@]/#/--target=}"

        **Not established, and read by the first run that meets it:** that
        the targeted `up` makes the volume and leaves its claim as it is,
        and that the claim then binds by itself, which
        `kub -n <namespace> get pvc <claim>` shows.
    -   **The claim names a class that does not exist.** Its event names the
        class, and the component that declares the claim is repaired.
3.  **Make room on a node.** Read what each pool offers, and then what
    holds the room on the node the pod is to run on, with the setup entered
    for that node:

        capacities=$(kub get csistoragecapacities -A -o json) && mise x -- jq -r '[.items[] | select(.storageClassName == "local")] | (.[] | "\(.nodeTopology.matchLabels["topology.topolvm.io/node"]) \(.capacity)"), "\(length) pools"' <<<"$capacities"
        volumes

    A node that should have a pool and has no line in the first is
    §12.3's. `volumes` prints each volume of the node with its declared
    size and its claim. Then, whichever is true:

    -   A volume in the list is not wanted any more, such as a claim left
        over from a test. Its owner deletes it, and the room is offered
        again within a minute or so. Deleting a claim deletes its data, so
        what it holds is read first, in a pod that mounts it.
    -   A snapshot (`snapshot-…`) is in the list. It is the image of a
        restore, which takes a claim's size until the claim is bound. One
        that stands after that is "A bound claim whose image still
        stands", below.
    -   The claim asks for more than it needs. Its size is lowered in the
        component that declares it. A pending claim's size cannot be
        changed where it stands, so the claim is also made again, by its
        delete and `make-again` (§3.8). A metrics store's is given up as
        step 6 of §6.2 does, and the log store's by the two deletes at the
        end of §15.2, and the operator makes either again. `kub -n
        <namespace> get pvc <claim>`, read just ahead of its delete, shows
        the claim `Pending` with no `VOLUME`: then it holds no data and
        nothing is lost.
    -   The pool holds volumes the cluster has no record of, as it may
        after a restore of etcd or a rebuild of the cluster: §12.3,
        "Volumes no object names".
    -   None of these: the node's pool is planned too small for what is
        declared on it. Write the two readings on the alert's issue. The
        claim waits, and its pod waits with it.
4.  **Done when** `kub -n <namespace> get pvc <claim>` reads `Bound` and
    the alert resolves.

**A claim that restores itself** is `Pending`, and its pod with it, until
its copy is restored ([cluster/storage.md](cluster/storage.md) §3.1). So a
restore that takes long raises this alert as one that is stuck does. The
claim itself never says why: no event on it names the repository, and a
refusal for room is on another claim or on the image. These readings follow
the order the restore runs in, and the first that has not been passed is the
case:

    pods=$(kub -n <namespace> get pods -l kluster.ucw.phd/claim=<claim> -o name) && { printf '%s\n' "$pods"; echo "$(grep -c . <<<"$pods") pods of the workload"; }
    kub -n <namespace> get replicationdestination <claim> -o jsonpath='{range .status.conditions[*]}{.type} {.reason}: {.message}{"\n"}{end}image: {.status.latestImage.name}{"\n"}'
    kub -n <namespace> get pods -l job-name=volsync-dst-<claim> -o wide
    kub -n <namespace> logs <mover pod>
    kub -n <namespace> get volumesnapshot <image> -o jsonpath='ready: {.status.readyToUse}{"\n"}{.status.error.message}{"\n"}'
    kub -n <namespace> describe pvc <claim>
    uid=$(kub -n <namespace> get pvc <claim> -o jsonpath='{.metadata.uid}') && kub -n <namespace> describe pvc "vs-prime-$uid"

1.  **The workload has a pod.** Where the first read ends in `0 pods of the
    workload`, nothing is restored, by design: the restore runs beside the
    workload's pod. The workload gets its replicas back, and the restore
    follows. Such a claim raises no alert. A read that ends in no count is
    no reading.
2.  **The restore has a mover**, the pod of the Job `volsync-dst-<claim>`,
    which the third read lists. Where the second read ends in the name of
    an image, the mover has done its work and is gone: go on to reading 5.
    Where it names none and no mover is listed, it says what VolSync met. A
    reason of `Error` whose message says a Secret is not found is the
    repository's Secret, the claim's base name, which the sealing controller
    makes from the namespace's writer key:
    `kub -n <namespace> describe sealedsecret <name>` says why it did not.
    Once the Secret is there VolSync goes on by itself, within 17 minutes,
    since it asks again at growing intervals.
3.  **The mover is placed.** It is `Pending` until the workload's pod is
    placed, since it requires that pod's node, and it follows within
    seconds of the claim naming that node: a mover refused before then is
    made again by the Job `<claim>-release`. One whose `FailedScheduling`
    still says `node(s) didn't match pod affinity rules` a minute later was
    not made again, and the scheduler places it within five and a half
    minutes all the same. `kub -n <namespace> describe job <claim>-release`
    shows whether the Job has a pod, and "A bound claim whose image still
    stands", below, reads that pod.

    A mover whose `FailedScheduling` says `node(s) did not have enough free
    storage` waits for room on the node the claim's annotation names: the
    copy is first restored into a volume beside the claim's,
    `volsync-<claim>-dest`, of the same size, with a cache of 1 GiB,
    `volsync-dst-<claim>-cache`. Make room there by step 3, for twice the
    claim's size, since the image of reading 5 takes as much again.

    A mover whose `FailedScheduling` says `Insufficient cpu` or
    `Insufficient memory` runs at the held priority. The scheduler has
    free pods on that node deleted to make its room, and places it once
    they have ended. One still refused minutes later shares its node
    with pods it cannot preempt, held ones, the node's agents and the
    system's: `kub describe node <node>` lists what each requests. The
    room is made by lowering one of those requests in the component that
    declares it. A mover whose pod is not at that priority,
    `kub -n <namespace> get pod <mover pod> -o jsonpath='{.spec.priorityClassName}{"\n"}'`
    reading an empty line instead of `held`, met a policy that did not
    apply (declarative/cluster-infra.md §1, item 5), and waits for free
    pods as well.
4.  **The mover restores.** Its log is the one place that names a
    repository that does not open: `Fatal: wrong password or no key found`
    is a password that is not the repository's, and a bucket out of reach
    is named there too. Such a mover fails and is tried again in another
    pod. Each failed one stays listed as `Error`, and any of them has the
    log. Once the retries are spent, after some 20 minutes, VolSync deletes
    the Job with its pods and makes it again, and from then on the
    destination's status holds the log of the last one:
    `kub -n <namespace> get replicationdestination <claim> -o jsonpath='{.status.latestMoverStatus.logs}'`.
    Repair what the log names, and the next mover restores with no other
    act.

    A log that ends in `restoring snapshot <id> of [<path>] at <time>` is a
    restore still at work, which is waited for. **A mover that reads
    `OOMKilled` beside one that runs or has completed is no case of its
    own**: the Job's next pod keeps what the first wrote and goes on. The
    kubelet slows a mover before its limit, to keep it from being killed
    for data not yet on the disk; where one was killed all the same,
    §13.2 reads why.
5.  **The image is cut.** The destination names its image as soon as it has
    asked for it, so a restore whose image is refused reads there as one
    that worked. The claim's events end in `VolSyncPopulatorPVCCreated` and
    name no refusal either. The fifth read, with the image the second read
    named, is the one that says it: `ready: false`, and a message that ends
    `code = ResourceExhausted desc = no enough space left on VG:
    free=<bytes>, desiredSize=<bytes>`. The image takes the claim's size
    beside `volsync-<claim>-dest`, which holds as much and goes once the
    image is cut, so the pool needs twice the claim's size in all. Make room
    on the node by step 3. The restore then goes on by itself. Nothing is
    deleted or made again by hand, `volsync-<claim>-dest` included, which
    reads `Terminating` until the image is cut. `ready: true` is passed. A
    refusal can also be over in seconds, as the mover's cache gives its room
    back, so one is acted on only where a second read still shows it.
6.  **The volume has room.** The claim is filled through a claim of its own,
    `vs-prime-<the claim's uid>`, which the last read shows. While the image
    is not ready its `ProvisioningFailed` says so, which is reading 5's. Once
    it is, a `ProvisioningFailed` with `code = FailedPrecondition desc = no
    enough space left on VG: free=<bytes>, desiredSize=<bytes>` is a refusal
    for room, the same that step 2 reads on a copy: the volume is made on the
    image's node alone, the one the claim's annotation names, whose pool has
    `free` left. Make room there by step 3. The volume is then made within
    5 minutes.
7.  **The claim is filled.** Its events show `VolSyncPopulatorFinished`, and
    it reads `Bound`.

Taken from the sources of VolSync, the driver and the scheduler, and met by
no run:

-   the text of the scheduler's wait for the claim (step 2);
-   a destination whose Secret is missing (reading 2), the two refusals for
    room (readings 3 and 6), a mover that stays pending for CPU or memory
    (reading 3), and a bucket out of reach and the last mover's log in the
    destination's status (reading 4);
-   below, every case of a release Job that leaves its image standing.

**A bound claim whose image still stands.** The Job `<claim>-release` waits
for the claim to bind and deletes the image the claim was filled from
([cluster/storage.md](cluster/storage.md) §3.1). Until it has, the image
takes the claim's size from the node's pool. No alert reads the image, and
the Job never gives up. List every image of the cluster:

    images=$(kub get volumesnapshot -A --no-headers -o custom-columns=NAMESPACE:.metadata.namespace,NAME:.metadata.name,UID:.metadata.uid) && { printf '%s\n' "$images"; echo "$(grep -c . <<<"$images") images"; }

A `snapshot-<uid>` in the list of `volumes` is the image with that `UID`.
An image is named `volsync-<claim>-dest-<time>`, which with its namespace
gives what the next reads ask for:

    kub -n <namespace> get pvc <claim>
    kub -n <namespace> describe pod -l job-name=<claim>-release
    kub -n <namespace> logs job/<claim>-release

**The image of a claim that is still `Pending` is never deleted by hand**:
the claim is filled from it, and the restore does not run again to make
another. It is left to the readings above. For a claim that is `Bound`:

-   **The Job's pod waits for its image**, with `ErrImagePull` or
    `ImagePullBackOff`: its pin, `versions:image-claim-release`, names an
    image the registry does not serve or refused. Repair the pin.
-   **The pod restarts**, which `ContainerRestartLoop` reads (§13.1): its
    log names the call that failed, on the claim, the restore's mover, the
    destination or the image. `--previous` reads the log of the run before where the pod has
    already started again.
-   **The pod has completed**, or there is none: nothing else will ask for
    the image's deletion. `kub -n <namespace> describe volumesnapshot <image>`
    shows a `Deletion Timestamp` where it has been asked for, and its events
    say what it waits for. Where it shows none, delete the image, as the Job
    would have: `kub -n <namespace> delete volumesnapshot <image>`.

Done when the list, taken again, holds only images of claims that are still
`Pending`. A list that ends in no count is no reading.

### 12.3 A node's thin pool

Every node keeps the volumes of `local` in one thin pool, on the partition
`r-local` of its disk. A container named `thin-pool`, beside the storage
driver in the driver's pod, builds the pool, and the driver reports it
([cluster/storage.md](cluster/storage.md) §3.4). A node without its pool
runs everything else: it takes no new claim of `local`, and a claim already
on it does not mount.

**Trigger: `PoolMissing`**, `routine`, one alert per node: for 30 minutes
the node's driver has answered and has reported no thin pool, or the
figures it reports have stood still, which would keep `PoolFilling` silent
too.

1.  **Read the verdict of the container that builds the pool**, and what
    the node still offers:

        log=$(kub -n topolvm-system logs "$POD" -c thin-pool) && { grep -E '^(built|waiting|refused|failed): ' <<<"$log" | tail -n 1; echo ----; tail -n 20 <<<"$log"; }
        kub get node "$NODE" -o jsonpath='{.metadata.annotations.capacity\.topolvm\.io/local}{"\n"}'

    The line ahead of `----` is the verdict. The container logs one only when
    it changes, and looks again every 30 seconds until the pool is built, so
    the lines after `----` are what its last passes printed, and may hold no
    verdict. Where no line stands ahead of `----`, the verdict has left the
    log: delete the pod as the case `built` below does, take the setup again,
    and read the new one.

    The second command prints the room the scheduler believes the node has. A node
    that had a pool keeps its last figure after the pool is gone. Where the
    verdict is not `built` and a figure is printed, take it away, so that
    no new claim is sent there; the driver writes it again once it reads a
    pool:

        kub annotate node "$NODE" capacity.topolvm.io/local-
2.  **Which case**, by how the verdict begins:
    -   **`waiting: … is not made`**: Talos has not made the partition.
        `tal -n "$ADDR" get volumestatus r-local -o yaml` gives its phase
        and its error. On a control plane it is §3.1's, "EPHEMERAL made
        again in place": the partition needs room on the boot volume. On
        the worker it is the pool's own disk, §3.2. Once the partition is
        there, the pool is built within 30 seconds.
    -   **`waiting: another pass on this node holds …`**: the container of
        an earlier pod is still at work on the node.
        `kub -n topolvm-system get pods -o wide` shows that pod, and the
        verdict changes once it is gone.
    -   **`refused: …`**: the partition holds something that is not this
        cluster's pool. Nothing has been written to it. Go to "A partition
        that was refused", below.
    -   **`failed: …`**: a command failed, and the verdict names it. What
        it printed is after `----`, once for each pass. A failure to read or
        to list points at the disk: `tal -n "$ADDR" dmesg | tail -n 50` says
        whether the kernel reports errors on it.
    -   **`built: …`**: the pool is there, and the driver does not report
        it as it now is. After one reading of the pool that fails, the
        driver takes no other until its pod restarts, and its log then
        holds the line this looks for:

            log=$(kub -n topolvm-system logs "$POD" -c topolvm-node) && { grep 'embedded channel watch error' <<<"$log" || echo 'no such line'; }

        Whether or not it is there, the remedy is the same, and no volume
        is lost or unmounted by it. Delete the pod, and its DaemonSet makes
        another, which reads the pool as it starts:

            kub -n topolvm-system delete pod "$POD"

        Take the setup again, since the pod has a new name. If the alert
        comes back, the readings themselves go on failing: `node_lvm lvs -a`
        prints the error they meet. Write it on the alert's issue.
3.  **Done when** the verdict is `built`, step 3 of §12.2 lists
    the node's pool, and the alert resolves.

**A partition that was refused.** The container builds a pool only on a
partition whose first and last `1 MiB` are zeros, and adopts only a pool of
its own. **A refused partition holds something until a person has read
that it does not.** No harm is done by leaving it: the node goes on without
a pool, and the alert is silenced while the question is open.

1.  **Read what it is.** None of these writes to the partition:

        tal -n "$ADDR" get volumestatus r-local
        volumes
        found=$(node_lvm pvs -o pv_name,pv_fmt,vg_name,pv_mda_count,pv_size,pv_used) && printf '%s\nread\n' "$found"
        found=$(node_lvm lvs -a -o vg_name,lv_name,lv_size,data_percent,lv_time) && printf '%s\nread\n' "$found"
        on_node sh -c 'P=/dev/disk/by-partlabel/r-local; H=/tmp/head; dd if=$P of=$H bs=1M count=1 status=none && [ "$(wc -c <$H)" = 1048576 ] && { tr -c "[:print:]" "\n" <$H | grep -c "logical_volumes {"; echo read; }; rm -f $H'
        on_node sh -c 'dd if=/dev/disk/by-partlabel/r-local bs=1M count=1 status=none | od -A d -t x1z | head -n 60'
        on_node sh -c 'P=/dev/disk/by-partlabel/r-local; dd if=$P bs=1M iflag=skip_bytes skip=$(($(blockdev --getsize64 $P) - 1048576)) status=none | od -A d -t x1z | head -n 60'

    The first gives the partition's device, the name `pvs` lists it by. The
    lists of `pvs` and `lvs` close with `read`.

    The fifth is **the count of descriptions**: how many copies of a volume
    group's description on the partition list a volume, and then `read`. LVM
    keeps the descriptions in the partition's first `1 MiB`, one copy for
    each change, and writes over the oldest once that is full. So the whole
    `1 MiB` is counted, and a group's name that does not show at the
    beginning proves nothing. `0` is a partition whose group, if it has one,
    never held a volume. Any other number is a group that has held one, the
    pool itself among them.

    The last two print the beginning and the end of the partition. An end
    of zeros prints three lines: one of zeros, `*`, and `1048576`. Anything
    else printed is what that end holds, with its text at the right of each
    line.

    **A reading that prints an error, or lacks its last line, is no
    reading**, whatever else it prints, and nothing is judged on it: that
    line is the count of `volumes`, `read` for the three that close with it,
    and `1048576` for an end of zeros.
2.  **Judge it.** The partition is empty only where the count of
    descriptions prints `0` and then `read`, `volumes` ends in
    `0 volumes on <node>`, and one of these two holds whole:
    -   The verdict is `refused: a physical volume of no volume group`,
        `pvs` gives the partition `1` under `#PMda`, the beginning shows
        `LABELONE` and `LVM2`, and the end is zeros. This is what is left
        when the making of the volume group is cut off, by a power cut for
        one: the label, and at most one copy of the group's description,
        which names the group `local` and no volume. It never held one. A
        `0` under `#PMda` is a physical volume whose group is described on
        another disk, and it holds something.
    -   The verdict is `refused: not 1 MiB of zeros where …`, `pvs` closes
        with `read` and does not list the partition, and somebody knows what
        the bytes are and that they are given up: the remains of a disk's
        earlier use, or a new partition on a disk that does not hand back
        zeros.

    Everything else holds something, and nothing is dropped:
    -   `volumes` lists volumes on the node. They are claims of this
        cluster, and the partition is where they are.
    -   The count of descriptions is above `0`. A group that held volumes was
        made here, by this cluster or another, and they may be there even
        where its label is damaged, and where `volumes` lists none, as after
        a restore of etcd.
    -   The verdict names another group. `lvs` lists its volumes by that
        name, and they are somebody's.
    -   Nobody knows what the bytes are.

    Write the readings on the alert's issue and stop there. A claim whose
    pool does not come back is restored from its copies by §3.8, and the
    partition is kept until that is done.
3.  **Drop a partition judged empty**, and Talos makes it again, with both
    its ends zeroed, at the next boot. The node restarts, so this is a
    sitting: no merge lands and no `physical` run is made until it is over,
    and on a control plane §3.1's reading 1 passes first, quorum whole, since
    etcd runs on two members meanwhile. On the worker, everything it runs
    stops for the length of the restart.

    Read once more what is about to be dropped, and where:

        echo "$NODE $ADDR"
        kub -n topolvm-system get pod "$POD" -o json | mise x -- jq -r '"\(.spec.nodeName) \(first(.status.hostIPs[].ip | select(contains(":") | not)))"'
        tal -n "$ADDR" get volumestatus r-local
        found=$(node_lvm pvs -o pv_name,pv_fmt,vg_name,pv_mda_count,pv_size,pv_used) && printf '%s\nread\n' "$found"
        on_node sh -c 'P=/dev/disk/by-partlabel/r-local; H=/tmp/head; dd if=$P of=$H bs=1M count=1 status=none && [ "$(wc -c <$H)" = 1048576 ] && { tr -c "[:print:]" "\n" <$H | grep -c "logical_volumes {"; echo read; }; rm -f $H'
        volumes

    The first two print the same line: the node the setup was entered for,
    its address, and the node the readings below are taken on. Where they
    differ, the setup is entered again. The third gives the partition's
    device. `pvs` closes with `read` and gives that device no volume group,
    or does not list it. The count of descriptions prints `0` and then
    `read`. `volumes` ends in `0 volumes on <node>`, with the same node.
    Anything else stops the sitting here.

    Then empty the node:

        kub drain "$NODE" --ignore-daemonsets --delete-emptydir-data

    On a control plane, `tal -n "$ADDR" etcd forfeit-leadership` goes
    next, and §2.7 step 1 then passes again, with a leader that is not
    this node, since the drain can take long. Then drop the partition:

        B=$(kub get node "$NODE" -o jsonpath='{.status.nodeInfo.bootID}'); echo "$B"
        [ -n "$B" ] && tal -n "$ADDR" reset --wait=false --graceful=false --reboot --system-labels-to-wipe r-local

    Two options of the reset are checked before its line is entered.
    `--system-labels-to-wipe r-local` is what holds the reset to this one
    partition: without it the reset wipes the node's whole system disk.
    `--graceful=false` keeps a control plane a member of etcd, whose data
    the reset leaves where it is. The reset starts only where `$B` holds the
    id of the boot it ends, and `talosctl` returns once the node has taken
    the request.
4.  **Let the node back**, once its kubelet reports a new boot and `Ready`:

        SECONDS=0
        until
            b=$(kub --request-timeout=20s get node "$NODE" -o jsonpath='{.status.nodeInfo.bootID}')
            r=$(kub --request-timeout=20s get node "$NODE" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')
            echo "${SECONDS}s: boot ${b:-unread}, not ${B:?was not read before the reset}; Ready ${r:-unread}, for True"
            [ -n "$b" ] && [ "$b" != "$B" ] && [ "$r" = True ]
        do [ "$SECONDS" -lt 1800 ] || { echo 'not back within 30 minutes'; break; }; sleep 10; done

    The old boot's `Ready` stays on the `Node` object until the node
    controller has gone a while without word from the kubelet, so `Ready`
    counts only beside a boot id other than `$B`, which the new kubelet
    writes in one update with its conditions. The wait refuses to run where
    `$B` is empty, since the old boot would pass it. A node the wait ran out
    on stays cordoned and is read by §3's steps 2 to 5. The cordon is the
    drain's, and Talos lifts only its own, so a node that is back has it
    lifted by hand:

        kub uncordon "$NODE"

    Take the setup again. The verdict in step 1 of `PoolMissing` is `built`
    once the partition is made and the pool on it.

**Trigger: `PoolFilling`**, `routine`, one alert per node and space,
which its `space` label names: for 15 minutes more than 90 % of the pool's
data space, or more than 75 % of its metadata space, has been in use. A
pool whose data space is full fails the writes of every volume on the node
at once.

1.  **Read the pool and what is in it**:

        node_lvm lvs -o lv_name,lv_size,data_percent,metadata_percent,origin,lv_time local
        node_lvm vgs --units m -o vg_name,vg_size,vg_free local
        volumes

    The row `pool` is the pool itself, with both shares in use. Each other
    row is a volume, with its declared size and how much of that is
    written.
2.  **The data space.** The pool admits volumes up to its size, each
    counted at its declared size, so it fills only where what is declared
    is written:
    -   The rows of `lvs` hold volumes `volumes` does not list: the next
        entry, "Volumes no object names".
    -   Every row is in `volumes`: the node's claims are planned too tight.
        Room is made by step 3 of §12.2, starting with the volumes that have
        the most written.
    -   The declared sizes add up to more than the pool's. The driver let in
        more than it should have. Write the reading on the alert's issue,
        and make room all the same.
3.  **The metadata space.** It was made twice as large as the volumes the
    pool admits can use, so something is wrong that its size does not
    explain, and the readings go on the alert's issue. It is grown into the
    room the group keeps free for it, `VFree` in the reading of `vgs`, with
    the volumes in use:

        node_lvm lvextend --poolmetadatasize +<VFree>m local/pool
4.  **Done when** the share in use is back under the bound and the alert
    resolves.

**The pool on a grown disk.** Talos grows the partition into a disk that
was made longer (physical/homelab-host.md §1), and what is on it is grown
by hand: the volume group into the partition, then the pool into the group,
in the shape its builder gives it. The volumes stay in use. No alert asks
for it, and until it is done the new room is offered to no claim.

1.  **Read what is offered, and that the partition has grown.** The first
    figure is kept, in bytes, and the second is the disk's new length in
    GiB, to the first decimal. A partition at its old size waits for the
    node's next boot:

        kub get node "$NODE" -o jsonpath='{.metadata.annotations.capacity\.topolvm\.io/local}{"\n"}'
        tal -n "$ADDR" get volumestatus r-local -o json | mise x -- jq '.spec.size / 1073741824 * 10 | round / 10'
2.  **Grow the group, then the pool's metadata, then its data**, each line
    once the one before it has succeeded:

        PV=$(node_lvm pvs --noheadings -o pv_name --select vg_name=local | tr -d ' '); echo "$PV"
        node_lvm pvresize "$PV"
        E=$(node_lvm vgs --noheadings -o vg_extent_count local | tr -d ' '); M=$(( (E + 514) / 515 )); echo "$E extents, $M of metadata"
        node_lvm lvextend --poolmetadatasize $((M * 4))m local/pool
        node_lvm lvextend --extents $((E - 3 * M)) local/pool

    `$PV` is one device, and `$E` a number, or nothing below it is entered.
    The two sizes are the builder's (`make_pool` in
    `components/topolvm/shell/thin-pool.sh`), and LVM grows the metadata's
    spare with the metadata. Entered again, the last line answers
    `matches existing size` and exits 5, and changes nothing.
3.  **Done when** `node_lvm lvs -a --units g -o lv_name,lv_size local`
    lists the pool at its new size, and within ten minutes the first
    reading of step 1 is higher by what the disk gained, less 0.6 % for
    the metadata.

**Volumes no object names.** Each volume in a pool belongs to a
`LogicalVolume` object, which goes by the same identifier. A volume whose
object is gone keeps its room in the pool for good, and nothing deletes it.
Two things leave one behind: etcd restored to a time before the volume was
made (§3.6, §3.7), and a cluster built again beside a pool's disk that was
kept (§3.5). No alert names one. It is looked for after either, or when a
pool has less room than its claims explain.

1.  **List them**, on the node `$NODE`:

        held=$(node_lvm lvs --noheadings -o lv_name --select segtype=thin local) &&
        objects=$(kub get logicalvolumes.topolvm.io -o json) &&
        named=$(mise x -- jq -r '.items[].metadata.uid, "read"' <<<"$objects") &&
        grep -qx read <<<"$named" &&
        { for v in $(tr -d ' ' <<<"$held"); do grep -qx -- "$v" <<<"$named" || echo "$v"; done; echo end; }

    Each line ahead of `end` is a volume no object names. A list that does
    not close with `end` is no reading: something on the way failed, and
    nothing is removed on it.
2.  **Read what each one holds**, `<volume>` being a line of the list. A
    volume made after the restored copy of etcd was taken may hold the only
    copy of what was written since:

        node_lvm lvs -o lv_name,lv_size,data_percent,lv_time,lv_device_open local/<volume>
        on_node sh -c 'mkdir -p /tmp/look && mount -t xfs -o ro,norecovery,nouuid /dev/local/<volume> /tmp/look && { ls -la /tmp/look; du -sh /tmp/look; umount /tmp/look; }'

    The first gives its size, how much is written, when it was made, and
    `open` for a volume something still uses, which is left alone. The
    second lists its files without writing to it. What is to be kept is
    copied out before the next step, with the volume mounted as above.
3.  **Remove it.** This deletes its data for good. The first line shows the
    volume that the second deletes, and the two name the same one:

        node_lvm lvs -o lv_name,lv_size,data_percent,lv_time --select segtype=thin local/<volume>
        node_lvm lvremove --yes --select segtype=thin local/<volume>

    The selection holds the second to a volume. The pool is no such one, so
    `pool` entered for `<volume>` shows nothing and removes nothing; without
    the selection it would remove the pool with every volume in it.

    The driver offers the room within ten minutes.

### 12.4 A claim that is filling up

**Trigger: `ClaimFilling`**, `routine`, one alert per claim, by its
namespace and name: for 15 minutes more than 85 % of the claim's size has
been in use, and its reading is the share. The claim is of the class
`local`, whose volume is exactly as large as the claim declares: at 100 %
the application's writes fail, and those of no other claim. A claim on the
NAS or on a node volume never raises it, since its figures are its pool's or
its disk's.

1.  **Read what fills it.** `<pod>` is a pod that mounts the claim, which
    the first line lists as `Used By`:

        kub -n <namespace> describe pvc <claim>
        kub -n <namespace> exec <pod> -- df -h
        kub -n <namespace> exec <pod> -- du -xh -d 2 <mount path>

    An image without `df` or `du` leaves the alert's own reading, which is
    enough for step 2.
2.  **Which case:**
    -   **Something that should not be there**, such as logs nobody rotates
        or the remains of an upgrade. It is removed by the application's own
        means, and what makes it is repaired in the application's
        component. Nothing is deleted from the volume by hand.
    -   **The application's data has grown.** Raise the claim's declared
        size, step 3.
    -   **The claim is the metrics history's**, `monitoring/vmsingle-history`:
        its growth is its design, until it holds its two years. Raise
        `HISTORY_SIZE`, step 3, whose comment has the rate it was read at and
        the size two years take. The growth is read first: the recent store
        keeps the history's own size for 31 days, and
        `sum(vm_data_size_bytes{job="vmsingle-history"}) by (type)` is it by
        kind, the `indexdb/` ones the index. A rate well past the comment's
        moves the size two years take. Where that size does not fit the
        node's pool without a larger disk, what the history keeps is the
        operator's to choose again
        ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
        item 6): fewer series of `HISTORY_CLASS` where short-lived ones fill
        it, a shorter retention, or thinner samples.
    -   **The claim is the log store's**, `monitoring/vlsingle-logs`: its two
        newest days have outgrown the bound it keeps itself to. Growth alone
        does not raise the alert, since a store at that bound has about 83 %
        of the volume in use and drops its oldest day to stay there. So a
        container, or a node's kernel, is writing far more than it did, and
        the first answer is which. With §8.7's `vl`, the ten that sent most
        in the last two days, by the bytes of their lines unpacked, with
        `<node>` typed as it stands, since the store fills it in:

            vl '_time:2d | format if (kubernetes.container_name:="") "kernel log of <node>" as kubernetes.container_name | stats by (kubernetes.pod_namespace, kubernetes.container_name) count() lines, sum_len(*) bytes | sort by (bytes desc) | limit 10'

        A container's repair is in the application that writes it. A row
        `kernel log of` a node, with no namespace, is what that node's
        kernel reports, and the repair is of what its newest lines name,
        such as a disk that fails. Here `<node>` is the one the row names:

            vl '_time:2d {file="/var/log/kernel.log",node="<node>"} | first 20 by (_time desc) | fields _time, _msg'

        §8.7's query by node sorts a whole day, which the store refuses for
        a log this long. The store drops the days of the burst by itself once
        two newer ones have begun. Its size
        is raised, step 3, where it should keep more days than the bound
        leaves it. No alert says that it drops days short of its 31, and the
        reading that does is its oldest line (§8.7).
    -   **A cache made with its pod**, whose claim is named for the pod, as
        jellyfin's `<pod>-cache` is: transcodes fill it, whose segments
        stay until their playback stops. One full-length title stays under
        the alert's line, so there is a second one, or something left
        behind. A transcode whose volume is full ends: the player stops at
        the last segment that was written, and the server logs `FFmpeg
        exited with code 228`. No other title can be transcoded meanwhile.
        Stop the playback, and the server deletes its segments and the
        alert resolves.

        **Delete the pod where no playback accounts for what is there**, as
        after a player that vanished without a stop, and the next one is
        given an empty volume. The server deletes such a rest by itself only
        a day or more later. Delete it as well where, with every playback
        stopped, its log goes on saying `No space left on device :
        '/cache/transcodes/.jellyfin-transcode'`: every playback fails then,
        also one that needs no transcode, and nothing ends that by itself.
        No probe restarts the server in either case, since it goes on
        answering them. Deleting the pod cuts off whoever is watching.

        A container that starts again deletes the old transcodes ahead of
        the server. Where its log says all the same that the cache's path
        `has insufficient free space`, something else fills the cache:
        images, or transcodes at another path that the server's settings
        name. Delete the pod. Where the settings name another path, set it
        back to `/cache/transcodes`; where images fill it again, raise
        `_CACHE_SIZE`. Step 3 does not apply to such a claim: its size is
        in the workload's pod, and raising it replaces the pod.
3.  **Raise the size** in the component that declares the claim, with the
    reason beside the number ([cluster/storage.md](cluster/storage.md) §2).
    The size is room the node's pool must have: the claim grows by the
    difference, and §12.2's step 3 reads what the pool offers. The preview
    of the stack has to show the claim *updated*. **A preview that would
    replace the claim is not applied**, since it deletes what the claim
    holds: a backed claim of `local` is made again from its newest copy,
    without what was written since, and any other claim is made again empty
    ([cluster/storage.md](cluster/storage.md) §3.1). The volume and its
    filesystem grow with the application running. The claim of a metrics
    store or of the log store is in no stack's state, and the preview shows
    the store's `VMSingle` or `VLSingle` updated instead: the operator grows
    the claim ([cluster/storage.md](cluster/storage.md) §3.4). The log store
    restarts with it, since the bound it keeps itself to is derived from the
    size ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
    item 6).
4.  **Where the pool has no room**, the claim's events repeat a
    `VolumeResizeFailed` that says `not enough space`, and the claim keeps
    its old size and its data. Make room by step 3 of §12.2; the driver
    asks again by itself.
5.  **Done when** `kub -n <namespace> get pvc <claim>` shows the new size
    under `CAPACITY` and the alert resolves.

### 12.5 A node's kernel reported a failed read or write

**Trigger: `NodeDiskCheckStale` and `NodeDiskCheckFailed`**, the
scheduled-job family's two alerts on the CronJob `node-disk-check` in
`monitoring`, both `routine` (`conventions.schedule.NODE_DISK_CHECK`, the
rule in §4). Each hour the check asks the log store whether any node's
kernel said in the last three hours that a disk failed a read or a write
(`kluster.components.monitoring.node_disk_check`). A finding fails the run,
so the alerts name the check, and the run's log names the node. **A write
that failed is data already lost**: the application had been told that the
write was done, unless it had asked for it to be on disk, and it reports
nothing.

1.  **Read the last run.** The first line lists the namespace's runs from the
    oldest, the check's named `node-disk-check-<n>`, and the second prints
    the log of one:

        kub -n monitoring get jobs --sort-by=.metadata.creationTimestamp
        kub -n monitoring logs job/<run>

    `NodeDiskCheckStale` alone, with every listed run complete, is a job that
    does not run: read the CronJob as §6.2's first step does. Each `FAILED`
    line of a run that failed is one of:

    -   **A node, a time and a line of its kernel's.** Go on with step 2.
        The time is the kernel's own, and at most five lines of a node are
        printed, the earliest first. A time well before the run is a line an
        agent read late or sent again (§8.7): where this alert's issue
        already holds the answer to it, there is nothing more to do.
    -   **A node with no line of its kernel's log in 7 days.** Its disks are
        not watched until its lines arrive again. Read whether Talos still
        writes the file, `tal -n "$ADDR" read /var/log/kernel.log`, which a
        release can move. Then read the log of the agent on that node (§15.1,
        steps 1 and 2) and its flags for the file, `fileCollector` in
        `kluster.components.monitoring.logs`.
    -   **The log store, with no answer that can be read.** Nothing is known
        of any node. A store that is down is read by §6.4 for its scrape,
        `log-store`, and by §13.3 for its Deployment. One that runs and
        refuses the query says why in the line. Where the store's scrape
        is up and `vl` (§8.7) gets its answer, what refuses the check, or
        lets it run out of time, is most likely the Envoy of the store's
        node, which the check's requests cross and those do not: §13.9
        step 1 reads it, with `<node>` the node that runs the store's pod.
        A query that is too slow for the store ends in that time-out as
        well, since Envoy asks it again, and the store's log names it.
        **Once it answers again, ask
        it for the time it was away**, with step 3's query and `_time:3h` in
        it made `_time:[<from>, <to>]`, in UTC and ending `Z`: a run finds only
        what the agents read in the last three hours, and the alert resolves
        whatever they read before. `<from>` is an hour before the store went
        away, since a line can have reached it after the last run that read
        it. For a node the query prints, the run's own query over the same
        time prints the lines, and they go to step 2. A node the uplink cut
        off from the store for more than two hours is asked for in the same
        way, since no run may have failed.
2.  **Name what was hit.** The setup above, with `NODE` the node.

    -   `dm-<n>` is a volume. The first line prints each volume's name with
        its number `<n>`, and the second the claim that name is of:

            node_lvm lvs -a --noheadings -o lv_name,lv_kernel_minor
            volumes

        The numbers are given out anew at a boot, so one read before the
        node's last boot can be another volume's. Then every claim of the
        node is what may have been hit.
    -   A disk or a partition, `vdc` or `sda4`, is told by the partition's
        label. This prints each partition of the node with its label, and its
        first sector and the first past its end, counted as the kernel counts
        the `sector` of a line, 512 bytes each. A line that names the whole
        disk is of the partition its sector is in:

            parts=$(tal -n "$ADDR" get discoveredvolumes -o json) && mise x -- jq -rs '.[] | select(.spec.partition_label) | "\(.metadata.id) \(.spec.partition_label)"' <<<"$parts" | while read -r part label; do
              start=$(tal -n "$ADDR" read "/sys/class/block/$part/start" </dev/null) && size=$(tal -n "$ADDR" read "/sys/class/block/$part/size" </dev/null) && echo "$part $label $start $((start + size))"
            done

        The sectors are the kernel's own, since the offset Talos gives of a
        partition that holds LVM is the volume's inside it. A partition whose
        read failed prints an error and no line of its own. Sector 0 is in
        none of them: the line is of a flush the disk failed, and any volume
        written shortly before can have been hit.

        -   **`r-local`** is the pool, on the worker's `vdc` and on a control
            plane's boot volume, `sda`. It holds every volume of the node, and
            the `dm-<n>` lines of the same second name the one. Without such a
            line, any of them may have been hit.
        -   **`EPHEMERAL`** is the node's own `/var`, `sda4` on a control plane
            and `vda5` on the worker: images, logs, `emptyDir`s, and on a
            control plane etcd's data (cluster/nodes.md §1.2). No claim of
            `local` is on it, and step 4 has its repair.
        -   **`u-hath-cache`**, on the one node that carries it, holds the
            cache of hath. It is a block volume of its own, `sdb`, mounted at
            `/var/mnt/hath-cache` and in no pool, so `volumes` does not list
            it.
        -   Any other label is of Talos' own partitions, which go with their
            disk: §3.1 replaces a control plane, and §3.2 the worker's `vda`.
    -   `inode <n>` is a file of that volume. The second step of §12.1 prints
        the pods that mount a claim, their containers and `<mountPath>`, and
        an image that has `find` names the file:

            kub -n <namespace> exec <pod> -c <container> -- find <mountPath> -xdev -inum <n>
3.  **Read whether it goes on**: the first query the run's log prints, sent
    by §8.7's `vl` in single quotes, with its `_time:3h` made `_time:1d`, and
    its end from `| first` on made
    `| stats by (node) count() lines, min(said) first, max(said) last`. It
    prints each node's count of such lines in the day, and the time of the
    first and of the last.

    **On the worker, `vda` and `vdc` are files on the homelab host, so read
    first whether the host refused the write**: physical/homelab-host.md §1,
    "The dataset takes no direct write", names the property and what shows
    such a write. Without it the host refuses further writes until it is set
    again, and no alert of the host's says so.

    -   **A line once**, or a few of one moment, and a node that is healthy
        otherwise: go on with step 4.
    -   **Lines that keep coming** are a disk that fails, and step 4 waits
        for its repair. For the worker's disks that is the host's
        (physical/homelab-host.md §7). A control plane's boot volume is
        replaced with its node (§3.1). hath's volume is replaced alone, and
        its node stays.
    -   **`XFS (dm-<n>): … shut down`**: the volume refuses every read and
        write until it is mounted again. Scale the workload that mounts it to
        zero, wait until its pods are gone, and scale it back, since a pod
        that starts beside the old one mounts the same dead filesystem. The
        pod of a StatefulSet or of a database comes back only once the old
        one is gone, and its delete is enough:

            kub -n <namespace> scale deployment/<name> --replicas=0
            kub -n <namespace> get pods
            kub -n <namespace> scale deployment/<name> --replicas=<count>

        A metrics store and the log store are not scaled, since their operator
        sets the count back: their claims are given up, by step 6 of §6.2 and
        by the end of §15.2.

        **Whether it is alive again, the kernel says**, and not the pod, which
        starts on a dead filesystem too:

            tal -n "$ADDR" read /var/log/kernel.log | grep -F 'XFS (dm-<n>)' | tail -n 8

        After the line of the shutdown it reads `Unmounting Filesystem`, then
        `Mounting V5 Filesystem` with the same identifier, then
        `Ending clean mount` or `Ending recovery`. Without the first of them
        something still holds the dead filesystem: §12.1's second step prints
        the pods that mount the claim, and the steps above are run again once
        it prints none. Where the mount fails, the claim is restored, step 4.
    -   **`XFS (dm-<n>): log record CRC mismatch`**: the volume does not
        mount, so its pod does not start, and the claim is restored, step 4.
4.  **Prove what was hit, or restore it.** Compare the file with its source,
    or with the application's second copy. Without one to compare with, or
    where the line is the filesystem's own rather than a file's, restore the
    claim or the database from a backup **older than the line** (§3.8), since a
    newer one can hold the damage. A read that failed has changed nothing: read
    the file again, and restore it where it cannot be read.

    -   **The node's own `/var`** is made again rather than proved, since
        nothing compares it with what was written. On a control plane that is
        §3.1's "EPHEMERAL made again in place", after which its etcd member
        takes its data from the other two. On the worker it is the rebuild of
        §3.2, which keeps the pool's disk.
    -   **hath's cache** is in no backup, since its redundancy is its
        network (cluster/storage.md §3.3). What the client says of it is in
        its log (§10.4).
5.  **Done when** what was hit is proved whole or restored, and a day has
    passed with no new line: step 3's query prints nothing for the node. The
    alerts are no proof of either: they resolve about three hours after the
    last line, whatever the data holds.

## 13. The workloads' playbooks

What to do when a container or a workload the cluster runs does not
stay up, the gate does not reach the portal or answers slowly, a route
at the front door answers errors or slowly, a device's name times out
(§13.8, which no alert names), a node's front refuses every request, or
the neighboring project's CI runners take no job.
The workload family is the SLO alerts over the workloads' readings of
`kluster.lib.monitoring.readings`, which `components.monitoring.rules`
records and alerts on in its `workloads` group
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
item 6), and `FrontErrors` beside them, over no reading. They read the
series kube-state-metrics publishes for every pod, Deployment,
StatefulSet and DaemonSet in the cluster, whatever program or chart
declared it, and Envoy's own: the errors of the gate's ExternalAuth
check that every Envoy counts, the time the check waits for the portal,
each route's responses and their time, by the cluster Envoy forwards the
route to, and what each node's Envoy answered at its Gateways. The
restarts' alert reads an application's containers alone, those in a
namespace outside the platform's. A platform container's restarts are a
diagnostic, drawn in the same row: one that reaches an objective, as
Envoy's does, is read where that objective is read, at the front door,
in the backups' freshness, at the check-in, and a controller that holds
a lease reaches none, and item 3 of §13.1 reads its restart. The
threshold of each alert but `FrontErrors` is its reading's budget, the
bound [cluster/migration.md](cluster/migration.md) §0 rule 6 holds each
wave to, so such an alert between soaks is what would stop the next
wave, and the soak's end reads the same readings again (§8.6). The
`Control planes` dashboard draws them in its `Workloads` row, and what
the portal spends in its `Portal` row. The commands below run from the
root of the checkout, with `<namespace>`, `<pod>`, `<container>` and
`<name>` the alert's labels.

A route's alert carries the route in its label `envoy_cluster_name`,
the cluster Envoy forwards the route to:
`gateways/cilium-gateway-<gateway>/<namespace>_<service>_<port>`, where
`<gateway>` is the Gateway that answered it, `internet-gw` from outside
and `lan-gw` at home, and the rest is the Service the route forwards to.

### 13.1 A container keeps restarting

**Trigger: `ContainerRestartLoop`**, `routine`. An application's
container restarted twice within 2 hours, its reading
`kluster:container_restarts:2h` over its budget. The alert's
`namespace`, `pod` and `container` name it. It fires at the evaluation
that reads the second restart, and resolves when the first of the two
leaves the 2 hours, the pod gone or not.

**Gist**:

1. **Read the last run.**
   `mise x -- kubectl -n <namespace> describe pod <pod>` gives the
   container's last state, the reason it ended, its exit code and the
   pod's events, and
   `mise x -- kubectl -n <namespace> logs <pod> -c <container> --previous`
   the last run's log. The steps below go by the reason.
2. **`OOMKilled`: the container was killed for its memory.**
   `ContainerOomKilled` fired at the kill, and §13.2 is the response.
3. **`Error`: the process exited with a status other than 0.** The
   previous run's log says why. A liveness probe the container failed
   kills it too, and the pod's events then list `Liveness probe failed`
   ahead of each restart: a probe whose timeout the container outgrew
   under load, or a container that stopped answering.

   **A container held at its memory threshold fails its probes too, and
   no event says memory.** From that threshold up, which lies under its
   limit, the kernel makes the container wait while its memory is
   reclaimed ([declarative/physical.md](declarative/physical.md) §2), so
   it answers late and its probes time out.
   `rate(container_pressure_memory_stalled_seconds_total[5m])` under the
   alert's labels says it: the share of the time in which the whole
   container waited for memory, near 0 for one that only holds the cache
   of files it read. Where it is not, and `container_memory_rss` is what
   stands at the threshold, which §13.2 step 2 works out, §13.2 step 3
   raises the limit, so that its peak lies under the threshold
   ([cluster/nodes.md](cluster/nodes.md) §4.4).

   **A last run that ends `leader election lost`** is a controller that
   could not renew its lease in time, and its exit is the designed
   answer: its next run contends for the lease again. The lines ahead
   of it say why it could not. Where the cause outlasts that exit, the
   runs after it are starts that end on the same requests, with no
   `leader election lost`, and the conditions below read them the same
   way. The home uplink was lost when each of these holds:
   -   those lines are requests to the API server that timed out, at
       `10.96.0.1:443`, the `kubernetes` Service, or at KubePrism,
       port 7445 on the node itself, which a log spells
       `localhost:7445` or `127.0.0.1:7445`;
   -   the pod runs at the home site, on the worker, and other
       containers there restarted within a minute or two of it:
       `mise x -- kubectl get pods -A -o wide` gives each pod's `NODE`
       and, under `RESTARTS`, how long ago its last one was, to the
       minute for eight hours and in whole hours after that, when the
       `Workloads` row gives each container's minute;
   -   no container on a control plane restarted with them. A restart
       there puts the cause in the cloud, at etcd or an API server
       ([declarative/physical.md](declarative/physical.md) §2, "A
       leader lost without a handover can cost the controllers their
       leases"), and this case does not read it.

   Nothing in the cluster is repaired for a lost uplink. The gateway's
   record of those minutes is the reading: "The uplink's own record of
   a window" in [physical/gateway.md](physical/gateway.md) §3 says how
   long the uplink was down around them. Whether the WAN port lost
   carrier is `gateway-health`'s to say, run from the homelab host
   (`ssh gw /data/custom/bin/gateway-health`,
   [physical/gateway.md](physical/gateway.md) §1.6), for the window
   its reading 11 covers, and the first run of `check-gateway` after
   the loss says the same in that host's journal
   (`journalctl --user -u check-gateway.service`). "The WAN port lost
   carrier" in [physical/gateway.md](physical/gateway.md) §3 is that
   finding's entry.

   **syncthing's container** starts by a script, which repairs an index
   that lists a folder with no database by one start without the drop of
   the index IDs (`kluster.components.apps.syncthing`). Where `Failed to
   drop index IDs (error="no such folder" …)` stands both ahead of its
   line `syncthing ended before its API answered: …` and after it, each
   start ends so until a person acts: the folder is paused, or has
   `blockIndexing` off, and is given no database at a start. No line names
   it, so every such folder is turned on, in a copy of the pod that sleeps.
   The third command prints which they are, to be written down:

       mise x -- kubectl -n syncthing debug <pod> --copy-to=home --container=syncthing --profile=restricted -- sleep 900
       mise x -- kubectl -n syncthing wait pod/home --for=condition=Ready --timeout=2m
       mise x -- kubectl -n syncthing exec home -c syncthing -- sed -nE '/<folder id="[^"]/,/<\/folder>/{/<folder id=|<(paused|blockIndexing)>/p}' /var/syncthing/config/config.xml
       mise x -- kubectl -n syncthing exec home -c syncthing -- sed -i '/<folder id="[^"]/,/<\/folder>/{s|<paused>true<|<paused>false<|;s|<blockIndexing>false<|<blockIndexing>true<|}' /var/syncthing/config/config.xml
       mise x -- kubectl -n syncthing delete pod home
       mise x -- kubectl -n syncthing rollout restart deploy/syncthing

   An unpaused folder syncs from that start on. Once the log holds `the
   index IDs are dropped, and … the next start keeps them`, each folder has
   its database, and those written down are set back in the interface.
4. **`Completed`: the process exited with status 0, and its pod
   restarts it.** A process that leaves the foreground, or one that runs
   once, in a pod whose restart policy is `Always`.
5. **`ContainerCannotRun` or `StartError`: the runtime could not start
   it.** The last state's message names what failed: a command or a
   mount the image does not have.
6. **Confirm**: the pod's restart count in
   `mise x -- kubectl -n <namespace> get pod <pod>` stops growing, and
   the alert resolves 2 hours after the first of the two restarts.

### 13.2 A container was killed for its memory

**Trigger: `ContainerOomKilled`**, `routine`. A container's last
termination within the last 5 minutes was an OOM kill, its reading
`kluster:containers_oom_killed:5m` over its budget of none. The alert's
`namespace`, `pod` and `container` name it, and it resolves 5 minutes
after the kill. One kill is enough: a container is sized from evidence,
and none of its limits sits under its need
([cluster/migration.md](cluster/migration.md) §0 rule 7).

**Gist**:

1. **Read its memory against its limit.** Its working set over the
   last day, `container_memory_working_set_bytes` under the alert's
   `namespace`, `pod` and `container`, against the limit
   `mise x -- kubectl -n <namespace> get pod <pod> -o jsonpath='{.spec.containers[?(@.name=="<container>")].resources}'`
   shows. A working set that climbs until the kill is a leak, or a load
   the container was never sized for: step 3.
2. **A working set that never nears the limit** is read in the kernel's
   log of the pod's node, `mise x -- talosctl -n <node> dmesg`:
   -   **`Out of memory`, without `Memory cgroup`**, is a node with none
       left, its kernel choosing the container to kill.
   -   **`Memory cgroup out of memory`, with `file_writeback` at most of
       the limit and `anon` a small part of it** in the block above that
       line, is a container that wrote a file faster than its disk took
       it. It is not short of memory, and a larger limit only takes
       longer to fill. The kubelet slows such a writer from a threshold
       under its limit ([declarative/physical.md](declarative/physical.md)
       §2), so work out the one it had from step 1's two figures:
       request + 0.9 × (limit − request). One close to the limit is too
       little room, and a request that equals the limit gives none: a
       lower request mends either. Where the container runs, and its image
       has `cat`,
       `mise x -- kubectl -n <namespace> exec <pod> -c <container> -- cat /sys/fs/cgroup/memory.high`
       checks it, in bytes, or `max` for none. What an application was
       writing is lost unless it writes it again; a mover's Job runs
       again on the same volume.
   -   **`Memory cgroup out of memory`, with `anon` and `shmem` together
       at most of the limit**, is a container that needs more, in a burst
       the working set's samples missed: step 3. `shmem` is what it wrote
       to a volume held in memory.

   A container created before its node's kubelet had the setting ran with
   no threshold, whatever its figures give. The one that replaces it after
   the kill has one.
3. **Resize it in the component that declares it**, from the evidence
   ([declarative/workloads.md](declarative/workloads.md) §1), and land
   the new limit with a previewed apply of its stack.
4. **Confirm**: the container runs past the peak that killed it, and
   the alert does not fire again.

### 13.3 A workload is short of its ready replicas

**Trigger: `WorkloadShort`**, `urgent`. A Deployment, StatefulSet
or DaemonSet, which the alert's `deployment`, `statefulset` or
`daemonset` label names in its `namespace`, has had fewer ready
replicas than it asks for at every sample of 10 minutes, its reading
`kluster:workloads_short:10m` over its budget of none. A DaemonSet asks
for a pod on every node it is scheduled to. The 10 minutes are a
Deployment's default progress deadline, past which its controller
reports a rollout that has made no progress as failed. The deadline
bounds a step of a rollout, not the whole of it: a step that replaces
one replica and is making progress is back to full inside the window,
while a rollout that replaces several replicas in turn is short through
every step, and raises the alert once those steps together outlast it.
The alert resolves at the first evaluation whose 10 minutes hold a
sample of the workload at full.

**Gist**:

1. **Read the workload.**
   `mise x -- kubectl -n <namespace> describe deployment <name>`, or
   `statefulset <name>` or `daemonset <name>`, gives its conditions, its
   pods' selector and its events. A Deployment's `Progressing` condition
   reads `ProgressDeadlineExceeded` for a rollout that stalled, and a
   `ReplicaFailure` condition, or a `FailedCreate` event on any of the
   kinds, is a pod that was never created: a refusal by admission, whose
   message names the policy.
2. **Read its pods.**
   `mise x -- kubectl -n <namespace> get pods -o wide` with the selector
   lists them, and `describe pod` each one that is not ready.
   -   **`Pending`**: the scheduler's event says why. A claim bound to a
       node that is not ready keeps its pod off every other node, which
       is §3's case, beside `NodeNotReady`, and so is a DaemonSet's pod
       on that node; requests no node has room for are the workload's
       own sizing.
   -   **`ErrImagePull` or `ImagePullBackOff`**: the image or its tag
       does not exist at its registry, or the registry refused the pull.
   -   **`Init:<done>/<all>`, with a container `wait-<need>`
       running**: the pod waits for what its start needs, and the
       workload the container is named for, or for a database its
       Service, is what does not answer
       ([declarative/workloads.md](declarative/workloads.md) §1, Start).
       `mise x -- kubectl -n <namespace> logs <pod> -c wait-<need>` says
       whether its name does not resolve, its port refuses, or nothing
       answers. That workload is the one to repair, and the pod starts by
       itself once it is ready. `wait-authelia` asks for the portal's
       discovery document at the portal's own name, through the Gateway
       `lan-gw`, so its log can also say that the certificate was refused
       or that the answer was an HTTP error. Where the Deployment
       `authelia` in `serving-system` is ready, the fault is on that way:
       the Gateway, its certificate or the portal's route.
   -   **`ContainerCreating` or `Init:0/<all>`, with a `FailedMount`
       event**: a volume of the pod does not mount, so no container of it
       is created. The event names the volume and the reason: a Secret or
       a `ConfigMap` that does not exist, a claim's volume its node cannot
       mount, or a directory that is not there. The kubelet tries again
       by itself, so the pod starts once the reason is gone. For the pods
       of `hath` that is §10.4's "The client waits for its volume".
   -   **Running but not ready**: its readiness probe fails, and the
       events say how. A probe that times out can be a container held at
       its memory threshold (§13.1 step 3). A container that restarts as
       well raises `ContainerRestartLoop` beside this alert, whose reason
       is §13.1's.
3. **Repair it in the component that declares it**, and land the repair
   with a previewed apply of its stack. A chart's workload is repaired
   in the values the component gives it.
4. **Confirm**: `mise x -- kubectl -n <namespace> rollout status deployment/<name>`,
   or `statefulset/<name>` or `daemonset/<name>`, returns, and the alert
   resolves.

### 13.4 The gate's check does not reach the portal

**Trigger: `GateCheckErrors`**, `urgent`. Envoy counted errors of
the gate's ExternalAuth check, checks whose call to the portal failed,
in every 5 minutes for 10 minutes on end: its reading
`kluster:gate_check_errors:5m` over its budget of none, held for 10
minutes. The gate fails closed, so every gated route refuses everyone
while it lasts, the signed-in included. A rollout of the portal, which
replaces its one server, reads as a spell shorter than the hold and
does not fire; a second such spell within 2 hours is the soak end's to
judge (§8.6). The alert resolves 5 minutes after the last error.

An Envoy asks the portal only when somebody asks it for a gated route.
In an hour when nobody does, what reads the gate is the authentication
canary (§10.2), whose two requests a cloud node's Envoy and the worker's
answer every five minutes. `AuthCanaryFailed` fires at its first failed
run, whichever node the fault is on. The errors of its checks count here as
well, so a fault on every cloud node also raises this alert, unless it cuts
the nodes off from vmagent at the home site too: their errors then go
unread, and `CloudNodesUnreachable` reports it (§3).

**Gist**:

1. **Read the portal.**
   `mise x -- kubectl -n serving-system get pods,endpoints`, then
   `mise x -- kubectl -n serving-system logs deploy/authelia`. A pod that
   does not start waits in `wait-authelia-redis` for its sessions' Redis
   (§13.3 step 2), or names a Secret it waits on, or its configuration's
   refusal in its log, which for a users file that is not there is
   §10.3's. `AuthCanaryFailed` reading `answered 403` beside this alert
   is the same fault, §10.2 step 4.
2. **Read the errors by Envoy**:
   `sum by (instance) (increase(envoy_http_ext_authz_error{job="cilium-envoy"}[5m]))`
   in Grafana's Explore. The cloud nodes' Envoys answer the gated routes of
   the cluster's front, and the worker's those at home and at the home
   site's front. The canary asks the worker's every five minutes, and the
   portal is on that node. So the portal is at fault where both that Envoy
   and the cloud nodes' count errors, and where the cloud nodes' all do and
   the worker's does not, it is the nodes' path to it: read first the
   policy that admits their checks,
   `mise x -- kubectl -n serving-system get ciliumnetworkpolicy gate-checks -o yaml`,
   which admits the entity `remote-node` on the portal's port. Errors on
   one cloud node's alone are that node's path to the portal. An Envoy whose
   `up{job="cilium-envoy"}` is 0 is one vmagent does not reach, whose
   errors go unread (§10.2 step 4). For any of these paths, the
   dashboard's `Network` row, whose panel of every node's host reachable
   from each node reads the Cilium agent's probes, says whether a node
   reaches the others.
3. **Confirm**: every node's Envoy refuses again (§10.2 step 8).
   The alert resolving does not say so: while nobody asks for a gated
   route it resolves by itself, 5 minutes after the last failed check.

### 13.5 The gate's check is slow

**Trigger: `GateCheckSlow`**, `routine`. The 99th percentile of the
time every Envoy waited for the portal's answer to the gate's checks
passed 1 s in every 5 minutes for 10 minutes on end: its reading
`kluster:gate_check_seconds:5m` over its budget, held for 10 minutes. A
gated request waits for its check before Envoy forwards it, so the
check's time is added to every gated route's. The first checks after a
rollout of the portal read as a spell shorter than the hold and do not
fire; a second such spell within 2 hours is the soak end's to judge
(§8.6). A window with no check reads 0, and the alert resolves at the
first window back inside the bound.

**Gist**:

1. **Read the portal's row** on the `Control planes` dashboard:
   `portal_verifications` beside `gated_requests`. Each verification is
   one hash of a password, the work a check costs where the Basic cache
   does not hold the client. Verifications that track a Basic route's
   requests are a cache that no longer holds, and verifications under
   `success="false"` are a client failing its password, which
   `PortalSignInFailures` reports past what regulation allows (§10.3).
   The portal holds each refusal of a password back until 2 s have
   passed, and each of an account that is barred, so a refusal is over
   the budget by design. Where few other checks are made, one client that
   goes on sending an old password raises this alert alone, at a pace
   regulation allows.
2. **Tell the two apart.** In Grafana's Explore,
   `sum by (success) (increase(authelia_authn{job="authelia"}[15m]))`
   counts the passwords refused and taken. How long the portal took over
   them itself, with what it holds a refusal back by left out, only the
   server says, since its start:

       mise x -- kubectl -n serving-system exec deploy/authelia -c authelia -- wget -qO- http://127.0.0.1:9959/metrics | grep -E '^authelia_authn_duration_(bucket\{.*le="1"|count)'

   A `count` above the `le="1"` of the same `success` is that many
   verifications that took it more than a second.
   - **Refusals, and none that took a second**: the client is the cause,
     and the server is not resized. The portal's log names the account, as
     §10.3 reads it under `PortalSignInFailures`, and the client is given
     the password of today, or stopped. The alert resolves by itself.
   - **No refusals, or some that took a second**: the gate is slow, and
     the next steps are for that.
3. **Read the server's throttling**, its share of CFS periods
   throttled over the last hour, in Grafana's Explore:
   `sum(increase(container_cpu_cfs_throttled_periods_total{namespace="serving-system", container="authelia"}[1h])) / sum(increase(container_cpu_cfs_periods_total{namespace="serving-system", container="authelia"}[1h]))`.
   A share above 0 is its CPU limit, which a hash runs into.
4. **Resize the server in its component** from that evidence
   ([declarative/workloads.md](declarative/workloads.md) §1), and land
   it with a previewed apply of `apps`.
5. **Confirm**: the reading stays under 1 s, and the alert resolves.

### 13.6 A route answers errors

**Trigger: `RouteErrors`**, `urgent`. A route's backend answered
errors, a `5xx` other than `501`, in every 5 minutes for 10 minutes on
end: its reading `kluster:route_errors:5m` over its budget of none,
held for 10 minutes. A rollout that replaces a backend's one pod reads
as a spell shorter than the hold and does not fire; a second such spell
within 2 hours is the soak end's to judge (§8.6). The alert's
`envoy_cluster_name` names the route, and it resolves 5 minutes after
the last error.

**Gist**:

1. **Read the codes**, by Envoy:
   `sum by (envoy_response_code, pod) (increase(envoy_cluster_upstream_rq{job="cilium-envoy", envoy_cluster_name="<name>"}[5m]))`
   in Grafana's Explore. A `503` is most often Envoy finding no backend
   that answers, a `500` the application's own answer.
2. **Errors on every route at once, from the cloud nodes' Envoys
   alone**, are their path to the home site: the dashboard's `Network`
   row says whether each node reaches the others.
3. **Read the backend**:
   `mise x -- kubectl -n <namespace> get pods,endpoints`, then its
   logs. `WorkloadShort` or `ContainerRestartLoop` beside this alert is
   the same fault, §13.3 or §13.1. A backend that is a device's relay,
   healthy while the device answers at home, is §13.8.
4. **Confirm**: the count stops growing, and the alert resolves.

### 13.7 A route is slow

**Trigger: `RouteSlow`**, `routine`. The 99th percentile of the time a
route's backend took to answer passed 1 s in every 5 minutes for 10
minutes on end: its reading `kluster:route_seconds:5m` over its budget,
held for 10 minutes. A lone slow window, one slow request among a
window's few, reads as a spell shorter than the hold and does not
fire; a second within 2 hours is the soak end's to judge (§8.6). The
budget binds a route of single requests and answers. A route whose row
says it holds a request open (`conventions.routes.Answers`) is drawn in
the same panel and bound by nothing, since its line is the wait for
news. A window with no request reads 0, and over a window of a few
requests the 99th percentile is the slowest of them. The alert's
`envoy_cluster_name` names the route, and it resolves at the first
window back inside the bound.

**Gist**:

1. **Read the route's line** in the `Workloads` row beside its
   requests in the `Portal` row: a line that stays up past the hold is
   the backend's own.
2. **Read the backend's throttling and memory**, as §13.5 step 3 reads
   the portal's, under the namespace the alert's `envoy_cluster_name`
   names and the backend's container.
3. **Repair or resize the backend in its component**, and land it with
   a previewed apply of its stack.
4. **Confirm**: the reading stays under 1 s, and the alert resolves.

### 13.8 A device's name times out while the device answers at home

**Trigger**: a name whose row of `conventions.routes.EXPOSURES` names a
device, such as `haos`, times out at home and from outside, while the
device answers at its own address at home. It may come back by itself
within five minutes, and go again. No alert is named for this entry, but
`AlertNotificationsFailing` fires for a block of Home Assistant that one
of alertmanager's posts meets, and its step 3 leads here (§4).

The gateway's intrusion prevention has blocked the worker from the
device, on the device's port. What it inspects, and what it leaves out,
is [physical/gateway.md](physical/gateway.md) §4.4. The block holds for
every connection of the pair, so while Home Assistant's name is out,
alertmanager's pushes through it fail too.

**Gist**:

1. **Read the relay**: `mise x -- kubectl -n <namespace> get pods`,
   where `<namespace>` is the row's key. A relay that is not ready is
   §13.3's.
2. **Read the blocks in force**: `ssh gw ipset list ips`. An entry that
   holds the worker's address, `192.168.70.10`, and the device's is the
   block, and its `timeout` is the seconds it has left. The command
   prints the set's header even with no entry under it, so one that
   prints nothing is no reading. A list without the pair, read while the
   name is timing out, says that intrusion prevention is not what cuts
   it: look elsewhere on the path from the relay to the device. Where
   the name answers again, the block has ended, and step 3's log is the
   reading, not the list. An entry for another pair cuts that pair
   alone, such as one client at home from one port of a VIP.
3. **Read what matched**: `ssh gw tail -n 100 /var/log/ulog/threat.log`.
   A line opens with its local time and carries the signature's number
   and name, its category, and `src_ip`, `src_port`, `dest_ip` and
   `dest_port`. The line sought is the one for the two addresses at the
   time of the outage. The match is on the device's answer, so the device
   is the source and the worker the destination. Where the outage is
   older than the lines printed, raise the count.
4. **Clear it, or wait.** A block ends by itself 300 s after the match.
   `ssh gw ipset del ips <entry>`, with the entry as the list prints it
   up to `timeout`, ends it at once. Neither is the repair: the next
   match blocks the pair again.
5. **Where the same signature returns, read the exclusions the detector
   holds**: `ssh gw cat /run/ips/config/threshold.config`. The worker's
   address is suppressed there as source and as destination.
   -   **The worker's address is missing**: the console lost its row.
       Enter it again, as physical/gateway.md §4.4 lists it.
   -   **The pair blocked is another one**: physical/gateway.md §4.4
       says when a path needs an exclusion. A needed row is added in
       the console and in that section's table together.
   -   **The match is no ordinary answer of the device's**: it is a
       finding about the device, and is settled before anything is
       excluded.
6. **Confirm**: the request that matched, sent again, leaves no entry in
   the list, and the name answers.

### 13.9 A node's front answers every request with an error

**Trigger: `FrontErrors`**, `routine`. In every 5 minutes for 10 minutes
on end, the Envoy of the node the alert's `node` names answered requests
at its Gateways with a `5xx`, and its router took none for a backend: the
errors are Envoy's own. The alert's value counts them over the last 5
minutes. One fault that does this is an Envoy that is up and ready and
cannot read Cilium's maps, which answers `500` (§2.2). Where Envoy started
with the fault, the alert fires about 15 minutes after that start, 5 of
them for the window to empty of what was forwarded before. It resolves once
a request is forwarded again, or once 5 minutes pass with no `5xx`.

**Cilium v1.20.6 has that fault.** An Envoy that cannot open the map as its
listeners are set up answers `500`, and serves again once the map is there
and its pod is made again (step 3). That the agent of this release keeps
the address of the node's front over a reboot (cilium/cilium#47360) does not
end it.

**On the worker, every name with a home side fails at home, and `library`,
which the worker answers for the internet too, fails for everybody.** On
one cloud node, the balancer's node check fails, and the balancer sends
visitors to the others; with the fault on every cloud node, it sends them
there all the same ([declarative/physical.md](declarative/physical.md) §1),
and every request from outside that the gate lets through fails, as does
one from home for a name with no home side. `RouteErrors` and the
authentication canary say nothing of it (§2.2). A request that a backend
fails, or for which Envoy finds no endpoint, counts as taken by the router,
and raises `RouteErrors` alone.

**What it does not see**: a front that refuses with a `4xx` or does not
listen at all, and a node that nobody asks, since 5 minutes without a
request start the ten again. The balancer asks each cloud node all the
time, so only the worker can go unasked. Nor does it see a fault that
began without a start of Envoy, as at a start of the agent, while a
connection from before it still brings requests: Cilium's filter reads the
maps when a connection is accepted, so that one is served on. The 15
minutes then count from the last request on such a connection.

**Gist**, with `<node>` the alert's `node`:

1. **Read when the node's Envoy started, and its log.**

       mise x -- kubectl -n kube-system get pod -l k8s-app=cilium-envoy --field-selector spec.nodeName=<node> -o jsonpath='{.items[*].status.containerStatuses[*].state.running.startedAt}{"\n"}'

   Then the log's count of the two lines the fault writes, by the command
   §2.2 gives under "Either". What changed on the node around that start is
   most likely the cause: a roll of Cilium, a Talos upgrade, or a boot,
   which `NodeBooted` names (§3).
2. **Confirm it at the node**, by the reading §2.2 gives for a cloud node
   or for the worker. It needs no Grafana, which the worker's front may be
   refusing too. While the alert fires, any `5xx` there confirms it, on the
   worker at both names, since the router took nothing. A `500` with the
   log's two lines is Cilium's maps. Any other goes to step 3 all the same.

   **Where the worker answers with a status from `200` to `499` at
   either name, its front serves**, and all that anybody asked for was a
   route that Envoy answers with an error of its own, as it does where
   Cilium resolves no backend for it. The alert resolves with this
   check, whose requests are forwarded, and returns while only that
   route is asked for, so its end says nothing. This prints how many
   routes have a backend that does not resolve, and then each with its
   reason; without a count it is no reading:

       routes=$(mise x -- kubectl get httproute -A -o json) && mise x -- jq -r '[.items[] | {name: "\(.metadata.namespace)/\(.metadata.name)", why: (first(.status.parents[]?.conditions[]? | select(.type == "ResolvedRefs" and .status == "False")) | .message)}] | length, (.[] | "\(.name): \(.why)")' <<<"$routes"

   The backend is put right where the route's application declares it, and
   the count is `0` once it is. The steps below are not for this case.
3. **Make the node's pods again, and undo what changed only where that does
   not cure it.** The log goes on an issue first, since it goes with the
   pod:

       mise x -- kubectl -n kube-system logs "$(mise x -- kubectl -n kube-system get pod -l k8s-app=cilium-envoy --field-selector spec.nodeName=<node> -o name)"

   Then the Envoy pod is deleted, and the DaemonSet makes a new one, which
   opens the maps again. That closes the node's front for some seconds
   (§2.2). The command prints the pod it deleted, and where it prints none,
   nothing was deleted:

       mise x -- kubectl -n kube-system delete pod -l k8s-app=cilium-envoy --field-selector spec.nodeName=<node>

   Once the new pod is ready, step 2's check is taken again. Where it still
   fails, the agent's pod is deleted by the same command with
   `k8s-app=cilium`. Once its new pod is ready, the Envoy pod is deleted
   once more, since Envoy opens the maps when its listeners are set up and
   does not try again. Once that pod is ready, the check is taken a last
   time. Where it still fails, what changed is undone:

   -   *After a roll of Cilium*, a pull request moves the pin back (§2.2).
   -   *After a Talos upgrade*, the node goes back by item 2 of §2.1's
       readings, or goes to the operator where that item says it may not.
   -   *After neither*, the node goes to the operator, with the log.
4. **Confirm**: step 2's check of the node passes, with a `200` on a cloud
   node, or on the worker with a status from `200` to `499` at either name,
   and the alert resolves.

### 13.10 The CI runners take no job

**Trigger: `RunnersListenerAway`**, `routine`. For 15 minutes no listener
of the neighboring project's runners has run for as much as half of the
time. The listener is the pod that waits at GitHub for jobs, in the
namespace `arc-systems`, one for the scale set `kluster-runner-set`
([declarative/workloads.md](declarative/workloads.md) §4). Without it no
new job is served: each waits in GitHub's queue, where it fails after a
day. A job that has its runner goes on. The alert resolves some minutes
after a listener runs again.

**What it does not see**: a listener that runs while no runner gets to
run a job. `RunnersNotStarting`, below, does where runners are made. Where
a job waits, the listener runs and no runner is made for it, neither alert
is raised, and the controller's log, the first command of step 3, says why.

**Gist**:

1. **Read the set's phase, and whether it is being deleted.**

       mise x -- kubectl -n runners get autoscalingrunnersets kluster-runner-set -o jsonpath='{.status.phase} {.metadata.deletionTimestamp}{"\n"}'

   -   **A time beside the phase** is a set on its way out, whatever its
       phase says: its listener goes first, and it then waits for the jobs
       that run. While `apps` deploys a move of the chart, that is 90
       minutes at the most, and the same deploy makes the new set. A deploy
       that ran out of them is run again once the jobs have ended.
   -   **`Outdated`** is step 2, and any other phase, or none, step 3.
   -   **`NotFound`** is a set that is gone. The controller deletes one
       whose chart is of another minor than its own
       ([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
       item 15). Both pins are brought to one minor, and the deploy of
       `apps` makes the set again where that moved the pin of its chart.
       Where it did not, as after a bump of both that was reverted before
       `apps` had it, the stack takes the set for standing and changes
       nothing. An `up` that reads the cluster first makes it:
       `mise x uv -- uv run ci-stack apps up --refresh`.
2. **`Outdated`: GitHub no longer serves the runner's release.** The
   release moves in `docker/actions-runner.conf` first, whose merge builds
   the image, and then in the pin `versions:image-actions-runner`, with the
   digest the registry serves for it. Renovate has most likely opened both,
   or lists them on the dependency dashboard. The set leaves the phase by
   itself once the new image is deployed. How the day is read ahead of time
   is [framework/ci.md](framework/ci.md) §4.
3. **Read what the controller and the listener say.** The controller logs
   why it cannot register the set or start a listener, and a listener that
   ends says why in its last lines, before the controller makes another:

       mise x -- kubectl -n arc-systems logs deployment/actions-runner-controller --since=20m | grep -i error | tail
       mise x -- kubectl -n arc-systems get pods
       mise x -- kubectl -n arc-systems logs -f -l actions.github.com/scale-set-name=kluster-runner-set

   -   **A `401`, a `403` or a `404` from GitHub** is the token the set is
       registered with: it has ended, was deleted, or lost its scope or its
       permission. The account's page says which, and
       [credentials.md](credentials.md) §3 how it is replaced.
   -   **A `409`, or a session that exists already**, is another listener
       for the same name. After a restart it is the last one's, and GitHub
       lets it go within minutes. One that stays is another cluster's set
       of this name, which has to go first.
   -   **A `FailedCreate`, or a pod refused by `violates PodSecurity`**, is
       a listener whose template no longer meets its namespace's level,
       as after a bump of the chart: it is mended in the component.
   -   **A `5xx`, or a time-out**, is GitHub's or the uplink's, and passes
       with it.
4. **Confirm**: the listener's pod is `Running`, the alert resolves, and a
   job that waited runs.

**Trigger: `RunnersNotStarting`**, `routine`. For 15 minutes at least one
runner has stood and none has had a job running. The controller makes a
runner for a job that waits and takes it away with the job, so jobs wait,
and what keeps each runner from its job is read below. A runner that was
refused is the exception: it stands until it is deleted or the runners'
template changes, whatever became of its job, so for one the alert also
stays up, or comes back between jobs, with no job waiting. The alert
resolves as soon as a runner has its job, and some minutes after the last
runner is gone.

**What it does not see**: a runner that cannot start beside others that
run jobs. The alert comes some 20 minutes after the others have ended. Two
long jobs with another waiting behind them raise nothing.

**Gist**:

1. **Read the runners and their pods**, each under the runner's name:

       mise x -- kubectl -n runners get ephemeralrunners -o custom-columns=NAME:.metadata.name,PHASE:.status.phase,FAILURES:.status.failures
       mise x -- kubectl -n runners get pods

   -   **A runner that is `Failed`, with no pod**, was refused as its pod
       was made, and is not tried again. It is step 2.
   -   **A runner with a time under `FAILURES`** runs a container that ends
       before it has its job, one time for each try. Between two tries it
       is `Pending` with no pod. The controller tries it six times over
       some three minutes, then deletes it and makes another, without end,
       and no phase says so. It is step 3. A runner made a moment ago has
       no time yet, so the reading is taken again after a minute.
   -   **A pod that does not get to `Running`** waits for room on the
       worker, for its volume, for its image or for its seccomp profile.
       The events at the end of
       `mise x -- kubectl -n runners describe pod <pod>` say which. A
       volume is §12.2's, and room and image are step 2 of §13.3, under
       `Pending` and `ImagePullBackOff`. The profile is a file that
       `physical` writes to the worker
       ([declarative/physical.md](declarative/physical.md) §2, which has the
       command that reads it), so where the worker lacks it, the last run of
       `physical` did not write it or took it away. A worker that `get nodes` shows as
       `SchedulingDisabled` with no window of §3.2 open was left cordoned,
       and `mise x -- kubectl uncordon <node>` lifts it.
   -   **A runner with no phase, no time and no pod** is one that GitHub
       gives no registration, or whose controller does not work on it. The
       errors of the controller, the first command of
       `RunnersListenerAway`'s step 3, say which.
   -   **A pod that runs on, its runner `Pending`**, is a runner that has
       no job from GitHub. Its log, read as in step 3 below, says
       whether it reaches GitHub. One that does, and whose job was
       canceled, is taken away within minutes. One that cannot reach it
       waits for GitHub or for the uplink, and takes its job once they are
       back. It is the listener that writes a runner's job down, so where
       `RunnersListenerAway` is raised as well the runner may be at work,
       and that alert comes first.
2. **A runner that was refused**: `describe` gives the reason, and one that
   names the policy `runner-pods` is a pod of another shape than
   `kluster.components.actions_runners.admission` admits. A mend of the
   runners' template brings new ones by itself. A mend of the policy does
   not. Each `Failed` runner is counted as the runner of a waiting job, and
   so keeps one from getting a runner, however many places are free. So
   once the policy is deployed, each of them is deleted:

       mise x -- kubectl -n runners describe ephemeralrunners
       mise x -- kubectl -n runners get ephemeralrunners -o json | mise x -- jq -r '.items[] | select(.status.phase == "Failed") | .metadata.name' | xargs -r mise x -- kubectl -n runners delete ephemeralrunners

3. **A container that ends**: its log says why, and goes with its pod, so
   it is followed while the pod stands. Where none does, the log store
   keeps it, and the third query of §8.7 reads it for the namespace
   `runners`:

       mise x -- kubectl -n runners logs -f <pod>

   After a move of the pin `versions:image-actions-runner` the image is
   the first to doubt, and the pin goes back to the one before. A fault of
   the start command or the mounts is mended in the component. Either
   changes the template, which brings new runners by itself.
4. **Confirm**: `get ephemeralrunners` shows a runner `Running`, and the
   alert resolves.

## 14. The certificates' playbooks

What to do when a certificate cert-manager issues is not renewed, or
does not become ready. Each is a `Certificate`, whatever program or
chart declares it: one the `letsencrypt` issuer signs over DNS-01, or
one an issuer of a chart's own signs
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
item 4). kube-state-metrics publishes each one's renewal time, its
expiry and its `Ready` condition, and `components.monitoring.rules`
alerts on them in its `certificates` group. The commands below run
from the root of the checkout, with `<namespace>` and `<name>` the
alert's labels.

### 14.1 A certificate is overdue for renewal, or not ready

**Trigger: `CertificateRenewalOverdue`**, `routine`. A certificate's
renewal time has passed by more than a day, or its `Ready` condition
has stood at `False` or `Unknown` for more than 2 hours. The alert's
`namespace` and `name` name the `Certificate`. cert-manager renews a
certificate at its renewal time, two thirds of the way through its
leaf's life unless the certificate sets `renewBefore` or
`renewBeforePercentage`, and a renewal that fails, or a controller
that has stopped, leaves the renewal time unmoved. So the first form
fires with what is left of the leaf at its renewal time, less the day:
a third of it by default, more than a day on the shortest leaf Let's
Encrypt issues, 160 hours, and weeks on today's. The second form
is a certificate never issued, or one whose Secret is gone, no longer
matches its spec or holds an expired certificate, so its clients are
served none, the wrong one or an expired one. A certificate in both
forms raises one alert, and it resolves once neither holds: at the
scrape that publishes a renewal time moved ahead, or a `Ready`
condition back at `True`, whichever form it was raised in.

**Gist**:

1. **Read the certificate and the deadline.**
   `mise x -- cmctl status certificate <name> -n <namespace>` gives its
   conditions, its renewal time and expiry, the issuance in flight with
   its `CertificateRequest`, `Order` and `Challenge`, and the last
   failure. In Grafana's Explore,
   `kube_customresource_certmanager_certificate_not_after_seconds{namespace="<namespace>", name="<name>"} - time()`
   is how long the certificate in the Secret has left, in seconds: the
   time the steps below have.
2. **No issuance in flight and no failure recorded: cert-manager is not
   acting.** `mise x -- kubectl -n cert-manager get pods`, then
   `mise x -- kubectl -n cert-manager logs deploy/cert-manager`. A
   controller that is down renews nothing, so every certificate falls
   overdue in turn, the first at its own renewal time.
3. **A challenge that fails.** The `Challenge`'s reason names what the
   DNS provider answered:
   `mise x -- kubectl -n <namespace> describe challenge`. A token
   Cloudflare refuses, revoked or scoped short of a zone the
   certificate names, is minted again with
   `mise x uv -- uv run credentials derived cloudflare-dns01 mint`
   ([credentials.md](credentials.md) §3), whose ciphertext the next
   `k8s-base` apply hands the issuer. cert-manager retries by itself,
   an hour after a failure and then at doubling intervals.
4. **An order Let's Encrypt refuses for a rate limit.** The `Order`'s
   reason names the limit and when it refills. The one a rebuild meets
   is five certificates for the same exact set of names in 7 days, one
   more every 34 hours
   ([Let's Encrypt's rate limits](https://letsencrypt.org/docs/rate-limits/)).
   Every asker draws on it, the edge included, and each bootstrap of
   the cluster takes one of every set (§3.5). Nothing but the wait
   clears it. cert-manager's retries come up to 32 hours apart, so item
   6 issues sooner, once the time that the `Order` names is past.
5. **An issuer of a chart's own.** The certificate's `.spec.issuerRef`
   names an `Issuer` in its namespace, which cert-manager issues
   through as it does through `letsencrypt`:
   `mise x -- kubectl -n <namespace> describe issuer <issuer>` gives
   its conditions, and the `CertificateRequest` that `cmctl status`
   lists in the first step gives the reason its issuance failed. An `issuerRef` whose `group` is not
   `cert-manager.io` names an external issuer, which its own
   controller issues through.
6. **Issue again once the cause is fixed.**
   `mise x -- cmctl renew <name> -n <namespace>` starts an issuance at
   once, rather than at cert-manager's next retry.
7. **Confirm**: `cmctl status` shows `Ready` at `True` and a renewal
   time ahead, and the alert resolves.

## 15. The log store's playbooks

What to do when lines are lost on their way into the log store, and what
a node's replacement costs it. The store and its agents are
declared in `components.monitoring.logs`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §1,
item 6): one `VictoriaLogs`, the `VLSingle` `logs`, whose Deployment and
claim are `vlsingle-logs`, and an agent on every node, the DaemonSet
`vlagent-logs` of the `VLAgent` `logs`. Each agent reads the kubelet's
file of every container on its node, and Talos' file of the node's kernel
log, and sends their lines to the store, keeping its position and a
buffer of at most 1 GiB in `/var/lib/vlagent-data` on the node. The
commands below run from the root of the checkout.

### 15.1 Lines lost on their way into the log store

**Trigger: `LogsDropped`**, `routine`. A count of lost lines grew in
the last 30 minutes, under the `job`, the `node` and the `reason` the
alert carries: an agent's, `log-agent`, with the node it runs on, or the
store's, `log-store`, with none. A lost line is not in the store and
never will be. It can still be read on its node (§8.7): a container's in
the kubelet's file of it, while the pod that wrote it stands, and the
kernel's in the file Talos keeps, `/var/log/kernel.log`, or the one before
it. The count does not say which of the two was lost, and the agent's log
names the file.

**The reasons**:

-   `buffer_full`: an agent's buffer reached its bound while it could not
    reach the store, and the agent dropped its oldest lines to take new
    ones. Either the store was down, which `ScrapeTargetDown` for
    `log-store` or `WorkloadShort` for the store's Deployment dates
    (§6.4, §13.3), or the uplink was, which cuts the agents on the far
    side off from a store that runs and fires neither: the uplink's own
    record dates that (physical/gateway.md §3, "The uplink's own record
    of a window"). Either lasted longer than the buffer holds, which at
    the worker's rate is weeks.
-   `refused`: the store answered a block with 400 or 404, and the agent
    dropped it rather than send it again. Any other answer, a 429 from a
    store out of disk among them, is sent again and buffered. The agent's
    log names the answer.
-   `too_long_line`: a line longer than 2 mebibytes, which the agent skips
    whole; no flag sets it.
-   `invalid_cri_line`: a line of the kubelet's file that the agent could
    not read in the container runtime's format.
-   `incomplete_line`: a last line with no newline, dropped when its file
    was rotated or deleted.
-   `too_many_fields`: a line that is a JSON object of more than 1,000
    members. The agent reads a JSON line as its fields, and the bound is
    fixed in it.
-   `too_small_timestamp` and `too_big_timestamp`, the store's: a line
    stamped before its retention of 31 days, or too far ahead of its
    clock. The agent stamps a JSON line with its own `time`, `timestamp`
    or `ts` field where one parses, and with the runtime's time
    otherwise, so the usual cause is a JSON line's own time field: an
    application's clock, or a field that is not the line's time. A
    buffer delivered after a time longer than the retention is the
    other.

**Gist**:

1. **Find the agent.** For `log-agent`, the pod on the alert's node:
   `mise x -- kubectl -n monitoring get pods -l app.kubernetes.io/name=vlagent -o wide`.
2. **Read its log**, `mise x -- kubectl -n monitoring logs <pod>`, or the
   store's, `mise x -- kubectl -n monitoring logs deploy/vlsingle-logs`.
   Each names the file, the line or the answer behind its count.
3. **Repair what caused it.** A store that was away is its own
   alert's, and the lost lines do not come back: what went is the
   oldest of what the agent held, the start of the span the store was
   away for. A refusal after a release is the agent and the store at
   two releases: their pins move together, in one renovate group
   (`renovate.json5`), and a refusal outside one is read in the store's
   log. A container's line that is too long, unreadable or stamped wrong
   is repaired, if at all, in the application that writes it.
4. **Confirm**: the count reads 0 over 30 minutes, and the alert
   resolves 30 minutes after the last loss.

### 15.2 The store's claim at a node's replacement

The store's claim is of `local`, on the node the store was first placed
on, and it is lost with that node's thin pool (cluster/storage.md §2): a
control plane's goes with its boot volume, and the worker's only with the
pool disk, which a rebuild of the worker keeps, and the store's lines with
it. What it holds is a diagnostic's keep, backed up nowhere, so §3's
replacement gives it up rather than moving it. **The store comes back
empty with nothing done by hand**: the delete of the `Node` deletes the
claim (cluster/storage.md §3.4), the operator, whose claim it is, makes it
again within a few minutes, and the scheduler places the store on a node
whose pool has room.

1. **Read where it is bound**, before anything is drained: the store runs
   on the node its claim is bound on,
   `mise x -- kubectl -n monitoring get pods -l app.kubernetes.io/name=vlsingle,app.kubernetes.io/instance=logs -o wide`,
   and §3.1's listing of what a node holds names
   `local monitoring/vlsingle-logs` when it is on `<node>`. Where it is
   on another node, nothing below applies.
2. **Take out what is still wanted**, while the store runs. After the
   `Node` is deleted its lines are gone, but for what each remaining
   node still holds: its kubelet's files of its own pods, and its kernel
   log. §8.7 reads all of them. The store
   ends a query at 30 seconds, so a wide one is asked a day at a time.
3. **From the drain to the delete of the `Node`** the store is pending,
   since its claim holds it to the drained node, and so is one whose node
   was lost. The agents on the other nodes keep what they read and deliver
   it once the store answers. A drain leaves the node's own agent running
   (`--ignore-daemonsets`), and what it still holds goes with the node.
   The new node's agent starts with nothing and reads its pods' files, and
   its kernel log, from their start.
4. **Confirm**: `mise x -- kubectl -n monitoring get vlsingle logs`
   reads `operational`,
   `mise x -- kubectl -n monitoring get pvc vlsingle-logs` reads `Bound`
   at an age since the delete, and `ScrapeTargetDown` for `log-store` is
   silent. A disk's failed write that a kernel reported while the store was
   away is found by no run of the check of the nodes' disks: ask the store
   for that time as §12.5's first step says.

**To give the claim up while its node stands**, which empties the store:

    mise x -- kubectl -n monitoring delete pvc vlsingle-logs --wait=false
    mise x -- kubectl -n monitoring delete pod -l app.kubernetes.io/name=vlsingle,app.kubernetes.io/instance=logs

The claim goes once no pod holds it, and the operator makes it again, of
the class and the size the `VLSingle` declares. That is also how a changed
class or a smaller size reaches the store, since the operator changes
neither on a claim that stands. The `VLSingle` itself stays: a delete of
it leaves the claim, and so empties nothing.

## 16. Worker IPv6 sync playbooks

What to do when `worker-gua-sync`
([declarative/cluster-infra.md](declarative/cluster-infra.md) §2) cannot
converge the worker's live global IPv6 load-balancer entry, cannot keep
the home delegated-prefix egress deny fresh, or fails reconciliation
against the Kubernetes API. The reconciler runs as a single `Recreate`
Deployment in namespace `worker-gua-sync` on the homelab worker's host
network, reading the worker's `eth0` addresses over read-only
`AF_NETLINK` and serving Prometheus gauges on `192.168.70.10:9966`. The
commands below run from the root of the checkout.

### 16.1 Worker IPv6 load-balancer entry not ready

**Trigger: `WorkerGuaSyncLbNotReady`**, `routine`. The gauge
`worker_gua_sync_lb_ready` stayed at `0` for 10 minutes: either the
homelab worker's interface has no preferred modified EUI-64 global IPv6
address outside ULA, or a rotation has not finished converging across
`CiliumLoadBalancerIPPool/worker-v6`, `Gateway/wan-gw`, and every
`SiteForward` Service. IPv4 load-balancer bindings stay active while
inbound IPv6 on the home front is absent or mid-rotation.

**Gist**:

1. **Read the logs of `worker-gua-sync`**:
   `mise x -- kubectl -n worker-gua-sync logs deploy/worker-gua-sync --tail=100`.
   The log distinguishes between zero preferred EUI-64 GUA on the worker
   interface, an in-progress rotation waiting on a Service status to
   drop the old IPv6 address, and an API error.
2. **Inspect the worker's live IPv6 addresses** via Talos:
   `mise x -- talosctl -n 192.168.70.10 get addresses`. Confirm whether
   `eth0` holds a non-deprecated, non-tentative global IPv6 address with
   the worker's EUI-64 interface identifier. If none is present, check
   the home gateway's prefix delegation and router advertisements on
   `br7` (physical/gateway.md §3).
3. **Inspect the cluster LB IPAM objects** when the worker holds a
   preferred GUA:
   `mise x -- kubectl get ciliumloadbalancerippool worker-v6 -o yaml`,
   `mise x -- kubectl -n gateways get gateway wan-gw -o yaml`, and
   `mise x -- kubectl get svc -A -l kluster.ucw.phd/lb-pool=worker -o wide`.
   If a target Service still holds an old IPv6 address in
   `status.loadBalancer.ingress`, inspect `cilium-operator` logs in
   `kube-system` for LB IPAM allocation errors.
4. **Confirm**: `worker-v6` holds the single preferred `/128`, every
   worker-pool Service lists the preferred IPv6 in
   `status.loadBalancer.ingress`, `worker_gua_sync_lb_ready` returns to
   `1`, and the alert resolves.

### 16.2 Home delegated-prefix egress deny degraded

**Trigger: `WorkerHomePrefixDenyDegraded`**, `routine`. The gauge
`worker_gua_sync_home_deny_ready` stayed at `0` for 10 minutes: the
worker interface reported zero live global IPv6 prefixes, or no initial
reconciliation of `CiliumCIDRGroup/home-delegated-prefix` has succeeded
yet. Post-startup Kubernetes API or prefix-validation errors preserve
the prior readiness value and instead fire
`WorkerGuaSyncReconcileFailing` (§16.3).
Check `worker_gua_sync_home_deny_stale` alongside the alert: `1` means
`worker-gua-sync` retained the last known prefix set fail-closed rather
than clearing the group; `0` means cold boot with no prior group
populated on the cluster yet.

**Gist**:

1. **Read the logs of `worker-gua-sync`**:
   `mise x -- kubectl -n worker-gua-sync logs deploy/worker-gua-sync --tail=100`.
2. **Inspect the CIDR group and policy**:
   `mise x -- kubectl get ciliumcidrgroups home-delegated-prefix -o yaml`
   and
   `mise x -- kubectl get ccnp deny-home-delegated-prefix -o yaml`.
   Confirm whether `spec.externalCIDRs` still holds the previous
   delegated prefix (fail-closed retention) or is absent on cold boot.
3. **Inspect the worker's live IPv6 addresses**:
   `mise x -- talosctl -n 192.168.70.10 get addresses`. Restore router
   advertisements or ISP prefix delegation on the home gateway if the
   worker has lost global IPv6 connectivity (physical/gateway.md §3).
4. **Confirm**: `CiliumCIDRGroup/home-delegated-prefix` lists the
   current delegated prefix (and any overlapping deprecated prefix),
   `worker_gua_sync_home_deny_ready` returns to `1`,
   `worker_gua_sync_home_deny_stale` returns to `0`, and the alert
   resolves.

### 16.3 Worker IPv6 sync reconciliation failing

**Trigger: `WorkerGuaSyncReconcileFailing`**, `routine`. The gauge
`worker_gua_sync_reconcile_success` stayed at `0` for 10 minutes:
`worker-gua-sync` encountered a recurring error while querying
`AF_NETLINK`, validating prefix lengths (refusing anything shorter than
`/48`), or reading and Server-Side Applying objects on the Kubernetes
API.

**Gist**:

1. **Read the logs of `worker-gua-sync`**:
   `mise x -- kubectl -n worker-gua-sync logs deploy/worker-gua-sync --tail=100`.
   Each failure logs the exact API path, HTTP status, or validation
   refusal (with bearer tokens redacted).
2. **Check roles, bindings, and target existence** for `403` or `404`
   responses: verify the cluster-scoped grants on
   `CiliumCIDRGroup/home-delegated-prefix` and
   `CiliumLoadBalancerIPPool/worker-v6`, the `Role` on `Gateway/wan-gw`
   in `gateways`, and the per-namespace `Role`/`RoleBinding` beside each
   `SiteForward` Service (`<row.name>-internet-worker-gua-sync`). Run a
   `k8s-base` or `apps` apply if a declared role or binding drifted.
3. **Check the worker's IPv6 prefix length** if logs report a `/48`
   safety refusal: inspect
   `mise x -- talosctl -n 192.168.70.10 get addresses` and the gateway's
   PD lease to confirm the ISP did not advertise an invalid prefix.
4. **Confirm**: `worker-gua-sync` logs clean reconcile passes with no
   errors, `worker_gua_sync_reconcile_success` returns to `1`, and the
   alert resolves.
