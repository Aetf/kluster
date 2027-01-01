# Pulumi Python Framework Design

Objective: Design and document the Python framework for Pulumi that reduces
boilerplate, handles async operations gracefully, and avoids "callback hell"
when dealing with Outputs.

## 1. Core Concepts

### 1.1 Native Async Inputs (RFC-001)

The framework provides an ergonomic, type-safe, and 100% native `async/await`
solution that allows synchronous sub-resource construction alongside
asynchronous parameter preparation, while strictly preserving Pulumi's core
safety guarantees (the DAG and dry-run preview capabilities).

Sub-resources are constructed synchronously in the component's `__init__`,
exactly like plain Pulumi code. Any input that needs async preparation is
wrapped with `async_output`; inside the coroutine, other outputs are awaited
natively via `resolve()`, which also captures the resources behind them as
dependencies (both internal children and external constructor-passed ones)
and propagates their secretness to the resulting input.

#### Pattern for Component:

```python
import pulumi
from putils import Component, async_output, resolve


class MyComponent(Component):
    def __init__(self, name: str, opts: pulumi.ResourceOptions | None = None):
        super().__init__(name, opts=opts)

        # Sub-resources are created synchronously, in plain Python order.
        self.vpc = gcp.compute.Network(
            f'{name}-vpc',
            auto_create_subnetworks=False,
            opts=self.child_opts(),
        )
        self.subnet = gcp.compute.Subnetwork(
            f'{name}-subnet',
            cidr='10.0.1.0/24',  # known: passed plainly
            network_id=async_output(self._network_id),  # async: wrapped
            opts=self.child_opts(protect=True),
        )
        self.register_outputs({})

    async def _network_id(self) -> str:
        # Natively await outputs, then apply standard Python transformations.
        vpc_id = await resolve(self.vpc.id)
        return f'subnet-for-{vpc_id.upper()}'
```

`resolve(x)` returns the plain value; `resolve(x, y)` returns a tuple and
gathers dependencies from all arguments at once.

### 1.2 Fine-Grained Diffs on an Unknown Value

Known values are passed as plain arguments, so they always show up concretely
in a diff. If an `async_output` coroutine awaits a value that is unknown,
`resolve` raises `UnknownValueException` to abort that coroutine early, and
only that one input becomes `UNKNOWN` — sibling inputs of the same resource are
unaffected. No special protocol is needed.

The abort does not ask which kind of run it is in: an unknown is a property
of the value, not of the run. How an update comes to hold one, and what the
engine then does with it, is under "When an awaited value is unknown" below.

### 1.3 Parent Propagation via `child_opts`

Instead of writing `opts=pulumi.ResourceOptions(parent=self)` for every child,
use `self.child_opts()`. Extra options pass through
(`self.child_opts(protect=True, depends_on=[other])`), and an explicit
`ResourceOptions` can be merged in via `self.child_opts(opts=...)`.

#### The parent backstop

Forgetting it is not an error to Pulumi. The resource lands on the stack
rather than on the component, inherits the stack's providers rather than the
component's, and whatever goes wrong afterward complains about a provider
rather than about a parent. So the framework refuses it, in the one way a
framework can: `install_parent_backstop()` registers a stack transformation
that fails any resource registered while a component is under construction
whose options name no parent, naming both the resource and the component.

It refuses rather than repairs, and rfc-002 §8.2 is where that reads as a
conclusion rather than an assertion.

Consequences worth knowing:

-   **The scope is `super().__init__()` … `register_outputs()`**, which is why
    every component ends its constructor with the latter. A component is
    pushed onto the scope after its own registration, so a top-level component
    needs no parent of its own while a nested one does; a component that never
    calls `register_outputs` stays on the scope and the next unparented
    resource is refused in its name instead of its own.
-   **No declaration is exempt**, providers included, and neither is a read by
    id, a `.get`, which the engine records under the parent its options name.
    Resources declared outside any component, which is what a stack program
    does, pass untouched.
-   **A reference is not a declaration.** A resource object built from a URN,
    with `ResourceOptions(urn=...)`, registers nothing and passes. That is the
    object the SDK makes of each resource reference in a registration's
    outputs, the `resources` of a chart or a config group among them, while
    that registration is still inside the scope of the component that
    declared it. Why the URN is the signal, line by line in the pinned SDK, is
    the comment on `_refuse_unparented`.
-   **A provider a component builds for itself is its sibling, not its
    child.** It is built before the component's own `super().__init__()`,
    because a provider reaches a subtree through the component's options and
    those are fixed at registration. `own_provider_opts(opts)` gives it the
    parent the component was given — which is also what keeps it from being
    refused inside an enclosing component — and `with_provider(opts, provider)`
    is the component's own options with the provider added, so every resource
    under the component inherits it without naming it.

`kluster.main` installs the backstop once, before any stack program runs; a resource
carries only the transformations that existed when its parent was built, so
the call has to come first.

### 1.4 Cookbook

Small self-contained recipes for common situations. All of them assume the
imports from §1.1.

#### Awaiting several outputs at once

`resolve` takes multiple outputs and returns a tuple. Prefer this over
sequential awaits when the values are independent — it registers all
dependencies in one step and wakes up once:

```python
async def _connection_string(self) -> str:
    host, port = await resolve(self.db.host, self.db.port)
    return f'postgres://{host}:{port}/mydb'
```

#### Using a resource passed in from outside

Nothing special is needed. Whatever the coroutine can reach — constructor
parameters, module globals — is tracked when awaited:

```python
class AppService(Component):
    def __init__(self, name: str, cluster: Cluster, opts=None):
        super().__init__(name, opts=opts)
        self.cluster = cluster
        self.deployment = Deployment(
            f'{name}-deploy',
            kubeconfig=async_output(self._kubeconfig),
            opts=self.child_opts(),
        )
        self.register_outputs({})

    async def _kubeconfig(self) -> str:
        endpoint = await resolve(self.cluster.endpoint)
        return render_kubeconfig(endpoint)
```

#### Conditional sub-resources

Sub-resources are created with plain Python, so a plain `if` works:

```python
def __init__(self, name: str, *, with_backup: bool = False, opts=None):
    super().__init__(name, opts=opts)
    self.volume = Volume(f'{name}-vol', opts=self.child_opts())
    if with_backup:
        self.backup = BackupPolicy(f'{name}-backup', opts=self.child_opts())
    self.register_outputs({})
```

#### Mixing real async work with outputs

The coroutine is ordinary asyncio code — call APIs, read files, sleep:

```python
async def _certificate(self) -> str:
    domain = await resolve(self.dns_record.fqdn)
    # any real async library works here
    async with httpx.AsyncClient() as client:
        resp = await client.get(f'https://ca.example.com/issue?domain={domain}')
    return resp.text
```

For blocking (synchronous) work, run it in a thread with `asyncio.to_thread`
instead of stalling the event loop:

```python
import asyncio


async def _machine_config(self) -> str:
    ip = await resolve(self.vm.ip)
    return await asyncio.to_thread(render_heavy_template, ip)
```

#### A physical dependency without consuming an output

If a child must wait for another resource but doesn't use any of its values,
declare it in the options — same as plain Pulumi:

```python
self.app = Deployment(
    f'{name}-app',
    opts=self.child_opts(depends_on=[self.namespace]),
)
```

#### Program-level async work (`pulumi.run`)

The program entrypoint itself is async (`__main__.py` registers
`kluster.main.main` via `pulumi.run`, Pulumi >= 3.254). Async work that does
*not* consume resource outputs — external APIs, files, stack references —
belongs there, and stack outputs are published with `pulumi.export`:

```python
async def main() -> None:
    ami = await fetch_talos_ami()  # plain asyncio, no outputs involved
    cluster = Cluster('kluster', ami=ami)
    pulumi.export('endpoint', cluster.endpoint)
```

`resolve` deliberately refuses to run there (`RuntimeError`): feeding resource
outputs through async code is the job of `async_output` inside components,
which tracks dependencies and keeps an unknown from reaching Python.

#### When an awaited value is unknown

You don't need to do anything. If an awaited value is unknown (e.g. the VPC
does not exist yet), the coroutine is aborted and just that one input shows as
unknown in the diff; inputs passed plainly keep their concrete values.

A whole-stack `pulumi up` is the case where every value is known and every
coroutine does run to completion, but it is not the only case. **An update
restricted by `--target` skips the resources outside the target set**, and one
whose *create* is skipped has no outputs to give: they reach a program that is
otherwise applying for real as unknown. A skipped resource that already exists
is stepped over with the outputs already in state, which stay known, so this
is a condition of a stack part of which has never been applied rather than of
every targeted run. The engine accepts unknown inputs on the resources it
skips creating, which is why degrading the input is the right answer rather
than failing the run.

Where the resource consuming the unknown is itself targeted, the engine
refuses the update by name — `Resource 'A' depends on 'B' which was was not
specified in --target list`, doubled word and all — naming the URN to add.
The refusal is graph-based rather than value-based: it fires on the
dependency edge, whatever the input holds. What the abort restores is that
the registration reaches the engine at all, carrying the edge `resolve`
records before it aborts.

A third case is neither skipped nor refused. The stack's own resource is
never outside a target set, so an unknown that reaches a `pulumi.export` is
accepted and written to state as Pulumi's unknown sentinel — the literal
string `04da6b54-80e4-46f7-96ec-b56ff0331ba9`, in plain text even where the
export is a secret. `pulumi stack output` returns that string. A
`StackReference` reader never receives it as one:

-   **Previewing**, the reader gets an unknown, and not only for that
    output: one sentinel anywhere in the stack's outputs makes every
    output of the reference unknown, its well-formed ones included.
-   **Updating**, the reader gets an absence — `get_output` answers
    `None` and `require_output` raises `KeyError` — and a secret whose
    plaintext is the sentinel reads back as `None` from either.

So a targeted apply leaves every export that depends on a resource the
run skips creating poisoned until the rest of the stack is applied, and
nothing between the two runs may read one (§3.1).

A fourth case is a resource the run imports. A resource that declares
`import_` and that the stack does not yet record is imported, targeted
or not: the engine decides on the import before it reads `--target`,
or `--exclude`, for that resource, and the import's `Read` runs in a
preview as in an `up`. Only once the import has resolved is the
resource planned, as an unchanged step where the targets leave it out,
and that step is held to the rule of the refusal above. Every resource
it depends on — its parent, its dependencies and property dependencies,
and a `deleted_with` or `replace_with` target — must be targeted,
targeted implicitly as the stack and the providers are, or already in
state. So **a targeted run over a stack that does not yet record such a
resource selects every resource it depends on.** A preview that leaves
one out reports the refusal once for each one it misses. An `up` that
leaves one out fails differently, and worse: the import has already run
and been saved, recording the resource beside a parent or a dependency
the run never created, and a `file://` or `postgres://` backend writes
that checkpoint before it verifies it. The `up` fails on `snapshot
integrity failure; it was already written, but is invalid`, naming the
missing parent or dependency, and every later command that loads the
stack refuses it, `preview`, `up` and `state delete` alike, until
`pulumi state repair` removes the resource's references to what is
missing. The site's gateway settings are such a resource, declared under
the `Gateway` component
([physical/gateway.md](../physical/gateway.md) §4.2 rule 8), and the
gateway cutover's targets are that component's whole subtree, none of
which depends on a resource outside it
([physical/gateway-cutover.md](../physical/gateway-cutover.md) §4 step 3),
as `tests/test_physical_stack.py` holds.

## 2. Integration with `putils`

The framework is implemented in the library `src/putils` (stable; the async
half is verified by `tests/test_async_properties.py` and the parent backstop
by `tests/test_parenting.py`):

-   `component.py`: Provides the base `Component` class (the type token
    each subclass states, `child_opts()`), the parent backstop
    (`install_parent_backstop`, §1.3),
    and the two helpers for a provider a component builds for itself
    (`own_provider_opts` and `with_provider`, §1.3).
-   `paio.py`: Handles bridging `asyncio` with Pulumi, including `async_output`
    and `resolve`.

## 3. Stack Programs

A Pulumi *project* holds several *stacks*, and here they all share one
Python program. `__main__.py` hands `pulumi.run` an async entrypoint,
which has `kluster.stacks` import the program of the stack that
`pulumi.get_stack()` names, and awaits exactly that program; an unknown
name fails by name rather than quietly declaring nothing. Stack
selection is the whole dispatch mechanism, so a run can only declare
what the selected program declares, and no configuration flag widens it.
Because the entrypoint dispatches rather than declares, a program
publishes its stack outputs with `pulumi.export` instead of returning a
mapping.

**A run imports the selected program and no other.** A program's import
can cost seconds, since it brings the SDK of every provider the program
declares with. So a run pays for its own alone, and a module that
does not import cannot stop the run of a stack that does not use it. What
`kluster.main` or `kluster.stacks` itself imports, every stack pays for,
so neither imports what one stack alone needs.

Which stacks exist, what each one owns, and where the boundaries
between them fall are design decisions rather than mechanism:
[declarative/README.md](../declarative/README.md) §1.

**Every stack CI deploys keeps its state compressed in the appliance's
backend.** `mise.toml`'s `[env]` sets `PULUMI_DIY_BACKEND_ZSTD` and
`PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS` for every `pulumi` run
started through `mise x`, which is how every CI job and every workstation
runs one (`tests/test_mise_env.py`): the checkpoint is
`<stack>.json.zst`, and a writing operation leaves no copy under
`backups/`. Reading needs neither variable. The backend moves each value
whole, so the value's size is what every statement against the state
costs the appliance; why, and the census and prune of the rows a change
of suffix leaves behind, are
[physical/state-backend.md](../physical/state-backend.md) §2. An
operator stack kept in that backend is stored the same way: its run
starts with none of its caller's `PULUMI_` variables, and is given the
switches `mise.toml` sets, read from that file. The stack whose
state is committed is the one stored plain, as `<stack>.json` with no
`backups/` copy, because git reads that checkpoint: it is tracked, the
checks before a push read it, and a reviewer reads its diff (§3.3).

### 3.1 Cross-stack data

A value reaches another stack by one of three routes, and they carry
different things:

-   **A stack output, read through a `StackReference`:**

    ```python
    import pulumi

    physical = pulumi.StackReference('organization/kluster-py/physical')
    endpoint = physical.get_output('cluster_endpoint')
    ```

    This is the route for a value no program can know before an apply —
    an identifier the cloud generates, an address it assigns — and it
    carries plain outputs only: a reader whose stack is encrypted apart
    from the producer's gets every secret output elided. The cost is that
    a reader sees whatever the producer published last, so a preview
    taken before the
    producer applies previews stale values. Staleness is the milder
    hazard. An output that holds nothing usable reaches a reader with
    no error and nothing to mark it: `get_output` answers an absent
    output with `None`, an update reads one a targeted apply of the
    producer wrote as Pulumi's unknown sentinel the same way, and a
    preview reads every output of such a producer as unknown. Carried
    on unchecked, an absence becomes text — `str(None)` is `"None"` —
    so a reader that hands an output to a resource checks it at the read
    and refuses anything but a usable value by name, unknowns included
    (`kluster.lib.stack_addresses`, for an address). What a reference
    hands back in place of a value, how each is told apart, and the read
    that runs a reader's check on an unknown as well: all three live
    once, in `kluster.lib.stack_outputs`, which every such reader is
    built on. The
    mechanism, and the rule that nothing may read such an output until
    the rest of the producer is applied, are §1.4's "When an awaited
    value is unknown".
    Whether a reader uses `require_output` or `get_output`, as above,
    is [style/pulumi.md](../style/pulumi.md)'s rule under "Layering".

-   **A workstation copy into the reader's own configuration.** A
    credential a resource mints crosses a passphrase split only this
    way: `credentials derived sync` reads it out of the producer's state
    under the producer's passphrase and writes it as a config secret of
    the reader under the reader's, today the kubeconfig out of
    `physical`'s state into `k8s-base`'s and `apps`'s
    ([credentials.md](../credentials.md) §3). The reader sees the copy
    last made, so the copy is re-run whenever the producer changes the
    value ([operations.md](../operations.md) §2.5).

-   **A Python module both programs import.** The value is a literal,
    so it is concrete during preview and imposes no apply order. It
    only works for names the program itself chooses: a resource left to
    Pulumi's autonaming has no literal to share, so either autonaming
    is disabled and the name becomes shared code, or the generated name
    travels as a stack output.

Neither route is a dependency Pulumi can schedule. A resource in one
stack cannot depend on a resource in another, so any ordering the
resources really need — CRDs before the custom resources that are
instances of them, an API server before anything that speaks to it —
belongs to the deployment pipeline ([ci.md](ci.md)).

Which values take which route here is a design decision:
[declarative/README.md](../declarative/README.md) §2.

### 3.2 Version pins, and where a value shared by every stack lives

Every version pin a stack program reads lives under `versions/`, split by
stack into `versions/physical.yaml`, `versions/k8s-base.yaml`,
`versions/apps.yaml`, and `versions/shared.yaml` for a pin read by more
than one stack (`versions:image-claim-release`). Each file is a flat YAML
mapping of keys in one `versions:` namespace with **the kind in the key** —
`versions:talos`, `versions:kubernetes`, `versions:image-<name>`,
`versions:chart-<name>` and `versions:manifest-<name>`, a container root
filesystem being an image like any other. One namespace because they are
one kind of fact, a build somebody else produced and this repository selects by version;
the prefix because it is what lets renovate's managers for a kind match
its own entries and nothing else; and one file per stack so a pin edit
names the stack it touches by path alone, allowing `deploy.yml` to run
`apps` alone on `versions/apps.yaml` edits while falling back to every
deployed stack on non-`apps` pin files ([ci.md](ci.md) §3).

The Talos and Kubernetes releases and an image are plain values. A chart
and a manifest are YAML mappings written directly under their key, with
no Pulumi `value:` wrapper (which the parser refuses if present). A chart
pin holds where the chart is served, its version and, for a chart from
an OCI registry, the digest of its manifest, which Helm pulls the chart
by; beside those, what `update_crds` needs to render it (§4) — whether
it renders definitions, the values that make it render them, and the
floor its operator version has to clear with the section that states
it. A manifest pin, a YAML bundle published as a release asset, holds
the GitHub repository, the release, the asset and the asset's sha256.
`lib/versions.py` exposes one accessor per kind, each checking the
pin's shape and returning it parsed — a chart as `ChartPin`, a manifest
as `ManifestPin`, an image as its repository, tag and digest, the Talos
and Kubernetes releases each as a tag checked to be one — and each
refusing a missing or malformed pin by naming the key, so a pin nobody
set fails where it is read instead of somewhere downstream.

**Which kind pins a release depends on what its publisher ships.** A chart where
the upstream serves one, since a chart is what installs its software. A
manifest where what is installed is a file the upstream attaches to its
release, as the Gateway API definitions are. The pin holds the asset to
the bytes that were proposed: `fetch_manifest` in
`lib/release_assets.py` refuses one whose sha256 is not the pin's.
Renovate tracks every kind; of the Kubernetes release it offers the
patches of the pin's minor alone, also while the next minor is deferred,
and another minor is moved by hand in a pull request of its own
(operations.md §1).

**An image tag with a suffix declares its versioning, in a package rule in
`renovate.json5` that names its dependency or — for an image pin in
`docker/*.conf` — in its renovate hint.** Renovate's `docker`
versioning, which an image is read by where nothing says otherwise, takes
what follows the first hyphen for a flavor and offers only a tag that
repeats it. So a suffix that moves between releases, such as a packaging
revision or a commit's hash, holds its pin on one release for good, and
renovate reports nothing: the pin looks like one on the newest release.
Which of the two a suffix is, only its publisher's tags say, so whoever pins
the image reads them and writes the answer in the rule or hint: a `regex:`
versioning that reads past the part that moves, or `docker`
for a flavor to hold. A test refuses a pin under `versions/` or
`docker/*.conf` with a suffix and no such declaration,
and any pin whose tag is no release under its versioning. It reads no
registry, so a declaration that says the wrong one of the two passes it.

**Resource definitions a program installs, and their project publishes
only in its source tree, are kept in this repository and have no pin of
their own.** `update_crds` writes them into `packages/crds/` as that
project wrote them, at the release of a pin `versions/` already holds, and
the program reads them from there, so a run of the program does not
fetch them, and what a new release changed in them is a diff in its pull
request. `external-snapshotter`'s volume snapshot definitions
(storage.md §3.1), which it ships with no chart and no release asset,
are the case: `packages/crds/snapshot-definitions.yaml` is read at the
tag of `versions:image-snapshot-controller`, the controller that acts on
them (`lib/snapshot_definitions.py`). The script names each file it
reads (`update_crds/pins.py`), so one that a release moved or dropped
fails the run by its URL, where a copy written without it would have the
next `up` delete the kind, and every object of it, from the cluster. A
kind that a release adds is not installed until its file is named there.
A person's run of the script and a review of the diff stand where a
pinned file waits out the release age: the files are read at whatever
release the pin names, as soon as it names it.

**A manifest pin's asset and what `update_crds` reads of a source tree
are fetched through one function**, `fetch` in `lib/release_assets.py`.
It sends a request again after a transport error — a connection refused,
reset or timed out before the response's headers, a 429 or a 5xx — a
bounded number of times, so a connection dropped once before the
response begins fails no run. The bound and its reason stand at
`RETRIES` in the same module. A body cut short fails the fetch, and an
asset whose sha256 does not match is refused on the first answer.

A pin no stack program reads lives with the tool that reads it: Python
dependencies in `pyproject.toml` and `uv.lock`, the command-line tools
in `mise.toml`, the generated SDKs' recipes in `Pulumi.yaml`'s own
`packages:` block, the container builds' pins beside their build files
under `docker/`, and the actions and mise's own release in the workflows
that call them (`.github/workflows/`).

**A program a provider runs on the machine running the stack is pinned
in `mise.toml` like every command-line tool**, and the stack runs under
`mise x`, so the provider inherits it from `PATH`. A provider that
shells out to a program the machine happens to have makes a run on a
workstation and a run on a runner differ by whatever each installed,
and fails where neither did. Today that is `xsltproc`, which the libvirt
provider runs for every `xml.xslt` a declaration hands it.

**A stack program and a script both read `versions/` directly through
`lib/versions.py`.** `read_versions(stack=...)` loads `versions/shared.yaml`
and `versions/<stack>.yaml` when a stack name is given, or every file
under `versions/` when `stack` is omitted (which scripts use, refusing
duplicate keys across files). A running stack program loads only its own
stack file and `versions/shared.yaml`, so a non-`apps` stack cannot read
a pin from `versions/apps.yaml`; no `Pulumi.<stack>.yaml` file carries a
`versions:*` key, which a test enforces. One YAML parser (`VersionFiles`)
serves both programs and scripts, so the two cannot disagree on a pin's
shape, and scripts read pins without reaching the state backend or
holding a stack passphrase. Tests override active pins through
`versions.set_pins` or `versions.override`, backed by a `ContextVar`
cleared before every test case. Today `update_crds` reads the chart and
manifest pins the `k8s-base` program installs from, the snapshot
controller's image pin, and the Kubernetes release the `physical`
program hands every node (§4), `kubernetes-upgrade` that release and the
Talos release, and `drill` the Talos release. The state-backend
appliance's pins are read the other way, from
`kluster.lib.state_backend.settings`, the module the appliance's render
shares with the `state-backend` script
([style/pulumi.md](../style/pulumi.md), "Layering"); moving them into
`versions/` is that appliance's own change.

### 3.3 Operator stacks

**An operator stack is a stack no CI job runs.** Its configuration is
encrypted under the operator passphrase, which no CI Environment holds,
apart from the stack passphrase every other stack is under, and a run of
it starts from the workstation that holds the operator passphrase. The census of them is
`OPERATOR_STACKS` in `conventions.identity`, beside the stack names,
recording for each where its state lives: the appliance's backend, with
every stack CI deploys, or a checkpoint committed to this repository.
Today it holds `github`, whose state is in the backend, and
`state-backend`, whose state is committed. Everything that has to know which stacks are
held away from CI reads that census: the operator passphrase covers
exactly these ([credentials.md](../credentials.md) §3),
the census over the workflows keeps every command naming one out of CI
(`tests/test_conventions.py`), and the driver below runs these and
nothing else.

**An operator stack runs only through the one driver**, the
`operator-stack` console script, which sets the stack's backend and its
passphrase on the process it starts. Neither reaches an operator stack
through `mise.toml`'s `[env]`, and no `mise` task runs one
(`tests/test_mise_env.py`):

    operator-stack github plan
    operator-stack github up
    operator-stack github pulumi config get githubAdminToken

-   **The environment is the driver's.** `kluster.lib.stack_environment`
    maps a stack to it, and the `credentials` commands that write a
    stack's configuration reach every stack through the same mapping: the
    operator passphrase, found through the acquisition chain of
    [credentials.md](../credentials.md) §2 — the desktop secret store,
    its workstation slot, `KLUSTER_OPERATOR_PASSPHRASE`, a prompt at a
    terminal — and the backend the census names. That is the estate's backend, with the
    `operator` client bundle's connection string, given to `pulumi` with
    `binary_parameters=yes` added as every run started from a slot is
    ([physical/state-backend.md](../physical/state-backend.md) §7.5),
    and its three files, plus every switch `mise.toml` sets to a
    literal value for the runs it starts, read from that file
    (`stack_environment.state_switches`), so the stack is stored as the
    stacks CI deploys are (§3); or
    `file://<checkout>/checkpoints?metadata=skip` with
    `PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS` set and no
    compression, since git reads that checkpoint. The process
    starts with none of the caller's variables that can steer `pulumi`
    or its backend: nothing under `PULUMI_`, libpq's `PG`, or the
    cloud-bucket backends' credentials (`AWS_`, `AZURE_STORAGE_`,
    `GOOGLE_APPLICATION_CREDENTIALS`), but `PULUMI_HOME` and
    `PULUMI_SKIP_UPDATE_CHECK`, which hold nothing of the stack's. So
    none of the caller's values for those reaches it: not the stack
    passphrase, not a backend a shell exported, and not a switch that
    would compress the checkpoint or keep copies of it — including one a
    later CLI release adds. How an estate stack is stored is the
    mapping's to give, and a committed checkpoint is given no such
    switch. A `credentials` command's run against an operator stack
    starts from the same environment, which the runner starts as it
    stands (`pulumi_cli.run_pulumi`), and for `github` it carries the
    three files of the bundle its URL was read from.
-   **Helm's environment is a CI runner's.** The Kubernetes provider
    takes its Helm settings from the environment: the Helm SDK's
    `helmcli.New()`, overridden only by
    `kubernetes:config:helmReleaseSettings`, which this repository does
    not set, and by the `PULUMI_K8S_HELM_*` variables
    ([`Configure` at v4.34.2](https://github.com/pulumi/pulumi-kubernetes/blob/v4.34.2/provider/pkg/provider/provider.go#L578-L580),
    [and its overrides](https://github.com/pulumi/pulumi-kubernetes/blob/v4.34.2/provider/pkg/provider/provider.go#L831-L859)).
    Every path that SDK keeps defaults to one under Helm's three homes,
    and a variable naming one of them outright, such as
    `HELM_REPOSITORY_CONFIG`, wins over its home
    ([`New` at Helm v3.20.2](https://github.com/helm/helm/blob/v3.20.2/pkg/cli/environment.go#L106-L109)).
    So the process starts with none of the caller's `HELM_` or
    `PULUMI_K8S_HELM_` variables, and with `HELM_CONFIG_HOME`,
    `HELM_CACHE_HOME` and `HELM_DATA_HOME` under a temporary directory
    of the run's own, empty when the run starts
    (`kluster.scripts.manual_run.ci_helm`): what a CI runner's empty
    home gives a job, and no `repositories.yaml` of the caller's naming a
    repository whose cache it lacks. The directory is removed with the
    run, on every way out the driver lives through; a driver ended by a
    signal it does not handle (SIGKILL, SIGTERM, a hang-up) leaves it in
    the temporary directory, as it leaves its progress log. One that
    resolves inside the checkout refuses the run, since what Helm writes
    there would enter the next `jj` snapshot. No operator stack renders
    a chart today, so this holds the environment for the first one that
    does. `update_crds` runs
    `helm` under the same environment (§4).
-   **Every command starts from the forge's `main`**, whatever stack it
    runs against: a run from an older working copy plans against older
    code. Before `pulumi` starts, the driver reads the forge's `main`
    with `git ls-remote origin refs/heads/main`, which writes no ref, and
    runs `git merge-base --is-ancestor` of it against the working copy:
    `jj`'s `@`, or git's `HEAD` in a plain clone
    (`kluster.scripts.manual_run.require_main`). An answer of 1, the
    forge's `main` fetched but `@` not on it, names the rebase; any
    other, the commit never fetched, names `jj git fetch` first; and a
    forge that cannot be read is a refusal of its own. `jj` is asked
    with the snapshot every `jj` command takes, so a working copy
    another workspace made stale — its `@` rebased from there, while the
    files on disk are still the older ones `pulumi` would read — is
    refused by `jj` itself.
-   **The stack is the driver's first argument, never a flag it passes
    through.** A `--stack`, an `-s`, or a single-dash cluster holding an
    `s` ahead of a `--` is refused rather than overridden, since a caller
    who wrote one meant some other stack. A run refuses inside a `jj`
    workspace under `.claude/`, where the slots do not answer
    ([dispatch.md](dispatch.md) §1.2).
-   **`plan` is a refreshed preview**, exiting 0 when nothing is planned
    and 1 when something is. That is also how drift in an operator stack
    is read, since no scheduled job reads it ([ci.md](ci.md) §3). The
    preview is `pulumi preview --refresh --json` with its engine events
    streamed (`PULUMI_ENABLE_STREAMING_JSON_PREVIEW`, which the flag's
    own help names), and the driver prints the steps and the count it
    read from them. What is planned is counted off that preview the way
    the engine's own `HasChanges` counts it, with one step added that the
    engine's summary leaves out: the delete of a replaced resource's old
    copy. The summary counts a replacement once, by its `replace` step, so
    where a run was cut before that delete and the state still holds the
    old copy, the next preview plans the delete and counts nothing for it.
    `plan` answers 1 there, and `up` asks and finishes the delete. Where
    the preview plans neither a step it counts nor such a delete, a
    second preview, without a refresh, reads what an `up` would write
    with no step — a resource option moved on a `same` step, `dependsOn`
    and the aliases among them, and an output of a resource, a component
    or the stack (`kluster.lib.state_only`), and the driver prints each
    such field under its resource. A field it
    finds is planned, and so is a step it plans that the refreshed
    preview did not, which says the stored state is behind what the
    provider reads, and an `up`'s refresh writes it. The fields are not
    read off the refreshed preview, since its old state is what the
    provider reads now rather than what the backend holds: a provider's
    normalized input would read as a field every `up` writes, and drift
    as a field the program changed.
    **The driver plans an `up` for what the program declares and either
    the world, as the refresh reads it, or the state the backend holds
    does not hold**: a step the refreshed preview plans, and, where it
    plans none, a step or a field the second preview finds. A value that
    differs from the stored state only because the refresh read the
    world — a resource's outputs, or an output registered from them — is
    not planned on its own; the driver's next `up`, whatever it is for,
    writes it. **The one change to what the program declares that is
    neither planned nor applied** is a secret an `up` writes with no
    step — in practice an output the stack or a component registers —
    whose value alone changed, which the second preview prints as the
    same placeholder before and after;
    `operator-stack <stack> pulumi up` applies it, given `--issue N`
    where the stack's state is committed (below). The reading fails
    closed: events that are not events, no summary, a summary that
    counts no step at all, or one that counts no change while a step
    other than an old copy's delete names one are each a refusal rather
    than an empty plan, and so is a second preview that exits with
    anything but 0 or a step's refusal, or records a document or an
    event log that does not say what an `up` would write; its event log
    goes in a temporary directory of its own, and one inside the
    checkout refuses the run. A test over the pinned CLI plans a real
    resource's change and each change no step carries, and plans none
    for an output only the refresh moved, so a release that moves the
    summary or the second preview's record fails there.
-   **`up` refreshes, previews, asks, and applies**, and `--yes` skips
    the question. With nothing planned it runs no `up` at all and exits
    as `plan` does.
-   **The apply writes to the driver's own output.** At a terminal,
    `pulumi`'s live display shows the run as it goes, its elapsed times
    ticking. Under a pipe, a terminal that reports no dimensions, or an
    environment that names a CI system, as `GITHUB_ACTIONS` does,
    `pulumi` falls back to its non-interactive display, which names a
    step when it starts and when it ends and nothing in between
    (pulumi/pulumi#11139). Nothing the driver acts on is read from either
    display: the plan comes from the preview's events, and the checks
    from the state. A test over the pinned CLI runs the driver's `up` both
    ways.
-   **What `pulumi` does not show, the driver says.** The refreshed
    preview shows nothing of its own, since its standard output is the
    events the plan is read from; the apply under the non-interactive
    display falls silent for as long as a step runs. For each, the
    driver hands `pulumi` `--event-log` into a temporary directory of
    its own, outside the checkout, with `PULUMI_DEBUG_COMMANDS=true`,
    the variable the flag is registered under, and at a display rate
    (`progress.INTERVAL`) logs on its standard error what the engine's
    events say is in flight: the custom resources' steps that have run
    longest, at most `progress.NAMED` of them, each with how long it has
    run, and a count of the rest; or that the engine has said nothing.
    The directory goes on every way out the driver lives through; a
    driver ended by a signal it does not handle (SIGKILL, SIGTERM, a
    hang-up) leaves it, and the log in it holds every value the program
    does not mark secret. The apply's narration speaks only when the
    display has printed nothing since the last line, and the display's
    dots are suppressed. At a live display the apply is not narrated,
    since a line written beside it is erased by the redraw. The log
    reaches nothing the driver acts on, a passed-through command gets
    neither the flag nor the variable, and the apply's narration is a
    layer of its own that goes once a pinned release reprints a running
    step's elapsed time (`operator_stack.progress`). The second preview
    is announced before it starts and not narrated: its event log is the
    reading's own, `--event-log` names one file, and a reading that
    fails closed does not share it with a display that fails open.
-   **A ^C is `pulumi`'s to answer.** The terminal sends it to `pulumi` as
    well as to the driver, and `pulumi` answers the first one by
    cancelling gracefully: it finishes the steps in flight and releases
    its lock. So the driver ignores SIGINT while `pulumi` runs and waits
    for it, rather than killing it partway through that cancel.
-   **Anything else is passed to `pulumi`**, as
    `operator-stack <stack> pulumi <arguments>`, with the stack added
    ahead of any `--`. For a stack whose state is committed it is
    `operator-stack <stack> pulumi --issue N <arguments>`: the issue is
    the driver's, given ahead of the words passed to `pulumi`, and an
    `--issue` among those words is refused. An `up` passed through this way skips the
    driver's question, not the engine's own refusals. A `--dest` or `-d`
    in a `config` command is refused like a `--stack`, since
    `config copy` (alias `cp`) names the stack it writes with it, and so
    are `-C`, `--cwd`, `--config-file` and `--client`, which point
    `pulumi` at another program, another configuration file or a
    language host already running (`manual_run.elsewhere_word`). An
    `import` or a `stack import` passed through for a stack whose state is
    committed is refused, for the reason below.
    These refusals read every word ahead of a `--` that is not a flag,
    wherever it stands, since `pulumi` takes a flag between a command's
    words: `stack --color=never import` is a `stack import`. Last, a
    stack its backend does not hold is refused, by §3.4's rule. What
    brings a committed one there is its file, from the forge's `main`, or
    its first `stack init`.
-   Exit 2 is a refusal, a failed preview, or a committed checkpoint that
    failed its checks. A preview that fails because a platform refuses the
    credential the state records is a rotation without its last step
    ([credentials.md](../credentials.md) §4, "An operator stack's state").
    Exit 5 is a committed checkpoint that was written
    and checked and did not land (below). A passed-through `pulumi`
    killed by signal N exits 128+N, as a shell reports it
    (`manual_run.exit_status`).
-   **A stack with a gate of its own has it applied around `plan` and
    `up`.** The `state-backend` stack's is the one today
    ([physical/state-backend.md](../physical/state-backend.md) §1): an
    `up` that would create, replace or delete the box writes nothing and
    names what moved until it is given `--force`, or `--replace`, which
    replaces the box even when nothing moved; a create of the box
    beside a reserved address that already points at something is
    refused either way, and so is a run that would replace a resource
    the program imports by id, which the engine would fail part way; and
    after every `plan` and `up` the driver reads the estate's backend,
    answering 3 while it lacks a stack that it keeps, which the run
    names, in place of any status but 2 and, where it serves others, the
    status of an `up` that failed, and 4 while it does not answer,
    in place of 0 or 1.

**A stack whose state is committed** has its backend in `checkpoints/`
at the checkout's root, which the driver creates when it is missing,
since a `file://` backend refuses a root that does not exist. Of what
Pulumi writes there, the checkpoint,
`checkpoints/.pulumi/stacks/<project>/<stack>.json`, and
`checkpoints/.pulumi/meta.yaml` are what travels: a backend holding only
those two serves every operation and writes the rest back. The
checkpoint's `.bak` and the `history/` and `locks/` directories never
leave the machine; `metadata=skip` keeps the storage library from
writing an `.attrs` file beside every file, and the variable above turns
the `backups/` copies off. Why the appliance's state is kept this way,
and against which alternatives, is
[rfc-006](../rfc/rfc-006-state-backend-stack.md) §3.

**A stack whose state is committed keeps its checkpoint as a tracked
file, and a run that can write lands its own.** The rule:

> *A run that can write starts only from a working copy whose checkpoint
> is byte-identical to the forge's `main`, with no landing standing,
> unless the record of an unchecked write stands, which only a write
> clears. It ends with its checkpoint landing or with a refusal that
> names how to land it.*

So the latest state is `main`'s by construction, and no other copy of it
exists when a run starts. The rule covers every stack whose state is
committed, by that definition rather than by a list
(`stack_environment.home`); a stack whose state is in the estate's
backend has no checkpoint to land. Every command that can write is
given `--issue N`, the ledger issue the run is made under, and is
refused at the start without it: `up`, `up --force` and `--replace`, and
every command passed through to `pulumi`. `plan` writes nothing and is
exempt:

    operator-stack state-backend up --force --issue 1020
    operator-stack state-backend land --issue 1020

**The landing runs once the checks below pass**, before the driver reads
the estate's backend, so it never waits on a backend slow to answer
(`operator_stack.landing`). A run whose checkpoint is byte for byte
`main`'s lands nothing: one that wrote nothing, and one whose rewrite
the driver put back. A failed `pulumi up` whose checks pass lands too,
since the file records every step that finished. From `M`, the forge's
`main` the run started from, the landing is four steps:

1.  **A commit whose parent is `M`**, carrying the checkpoint with the
    working copy's bytes, and `checkpoints/.pulumi/meta.yaml` where `M`
    lacks it or holds other bytes, and nothing else. The pinned `jj`
    makes it in the primary repository beside `@` rather than out of it
    (`jj new M --no-edit`, the files restored into it from `@`), so the
    operator's `@` and its files are untouched. `@` keeps its own diff
    of the checkpoint against `M` until the landing merges, and the
    rebase after the fetch ([dispatch.md](dispatch.md) §2, rule 4)
    empties it, both sides holding the same bytes. The commit is
    parented on `M` rather than split off `@`, because `@-` may hold
    work of the operator's own that is not yet pushed, which a split
    would carry onto a public branch.
2.  **The bookmark `checkpoint-<stack>`** on it, so it is a visible `jj`
    commit that survives every `jj` command.
3.  **The push**, `jj git push --bookmark checkpoint-<stack>`, made only
    where `git ls-remote` finds no such branch on the forge, and the
    forge's head read back with `git ls-remote`, which must equal the
    commit. The branch is named for the stack rather than for the run,
    so the forge holds at most one landing of a stack: one that finds
    the branch there with another commit is refused. The push alone does
    not hold that. `jj git push` compares the forge's branch with the
    repository's record of it, `checkpoint-<stack>@origin`, which its
    last fetch or its own last push set, and not with the commit it
    pushes. So it moves a branch that is where that record says,
    sideways too, and refuses one it has no record of.
4.  **The pull request**, `gh pr create` from that branch into `main`,
    its description held to the form [dispatch.md](dispatch.md) §1.1
    gives one (`prbody.lint`) before it is sent. No auto-merge is set: no
    pull request merges reviewed by nobody but its author
    ([dispatch.md](dispatch.md) §3), and a run queueing its own merge is
    an author's own switch letting its merge through
    ([ci.md](ci.md) §3).

**One landing runs at a time in one repository**, in all its workspaces.
`jj` takes no lock between operations, so two landings started together
could both create the bookmark and leave it conflicted. A landing holds
a lock from before it reads the working copy's checkpoint to its pull
request. The lock is an `flock` on a file in the directory `jj git root`
prints, the git directory every workspace shares. The second landing
waits, and is then refused, naming the first one's commit. Where both
hold the same checkpoint, as two landings from one working copy do,
`land` then names the first one's pull request; where the second holds
another, two runs started from one base, and its refusal, from the run
and from `land` alike, names that reconcile (below). Reading the bookmark
again after `create` would not do in the lock's place: both landings
could find the conflict and both give way, or one could read before the
other's operation is recorded. A run's check before `pulumi` starts reads
the bookmark outside the lock, and only refuses early.

The lock ends with the process that holds it, however that ends. A `jj`
or `git` that process started is not killed with it and does not hold the
lock. A landing stopped part way leaves a commit on the bookmark, or the
checkpoint in `@`, with at most a change no bookmark holds beside it, and
`land` finishes the first two. Two clones share neither the lock nor the
bookmark, and between them the forge decides: the later landing finds the
branch there, or, where both found none, its push is refused, because
that clone has no record of the branch.

The run's last lines name the branch, the commit's full SHA, the pull
request and the ledger issue. Its title, the commit's subject, is
`checkpoints: <stack> records <command> of <UTC date>`, and the rest is
built from `M`'s checkpoint, the new one, the issue and the command
alone, so `land` writes what the run would have: the ledger line
`Refs Aetf/kluster-ops#N`; under `## Live` the command, its exit, each
resource created, deleted or changed by URN with its id where the id
moved, the resource count and the operations the file holds pending;
under `## Sweep` each resource id that left the state, searched for
literally in `M`'s tracked tree outside `checkpoints/`, with the number
of files read and `M`'s checkpoint, which holds the id, as the control
(where no id left, each id the change names instead); and under
`## Fails without` and `## Gate`, that a checkpoint is data the
driver's checks ran over.

**Before `pulumi` starts, a write whose checkpoint could not land is
refused**, so nearly every way a landing can fail refuses before
anything is applied: the issue is open on the ledger, which also proves
`gh` reaches it; the account `gh` runs as may push to the code
repository; `git push --dry-run origin M:refs/heads/checkpoint-<stack>`
passes, which proves the push's credentials on the remote as its URL
names it; and no landing stands.

**A run that wrote and did not land exits 5**, and its refusal names
what exists: the commit, by its change id and its commit id, on the
bookmark, when the push or the pull request failed; the working copy's
`@`, when no commit was made; or the other run's commit and its pull
request, when the bookmark or the forge's branch already held another
checkpoint, two runs having started from one base, whose reconcile is the
one a conflicted checkpoint takes (below). 5 stands in for every status
but 3, the restore owed, which is the outage to answer first, and the
landing's remedy is still the run's last line there; a status of
`pulumi`'s own is among those it stands in for, and a failed check,
which lands nothing, keeps its 2.
`operator-stack <stack> land --issue N` is the landing on its own, and
is idempotent: it pushes the bookmark where the forge lacks it, commits
what the working copy holds where no commit is made, opens the pull
request where none is open, and otherwise names the open one. Before it
publishes anything it runs the checks below again over the file,
against a fresh export and the configuration's secrets, and it refuses
while a failed check is recorded, so the publication is the push for
`land` exactly as for a run. It refuses a commit on the bookmark that
`main`'s checkpoint has moved past, since that commit cannot merge: the
bookmark comes off it, and the side that the reconcile keeps is
committed on `main`. It refuses one that the forge lacks and whose
checkpoint the working copy does not hold, as after a `jj new
main@origin`, since the checks run over the working copy's file, and
names the `jj restore` that brings the checkpoint in.

**A second run while a landing stands is refused** before `pulumi`
starts, after the ancestry and conflict checks, naming:

-   a local bookmark `checkpoint-<stack>` the forge does not hold at the
    same commit — an earlier run's landing not on the forge, which
    `land` finishes;
-   the forge's `checkpoint-<stack>`, read with `git ls-remote`, which
    writes no ref — an earlier run's landing awaiting its merge, from
    this workstation or any other, whose pull request the refusal names;
    once it merges, the fetch and the rebase of `@` let the next run
    start;
-   a working copy whose checkpoint differs from `main`'s with neither —
    a run stopped between its write and its landing, which `land`
    finishes. While the record of an unchecked write stands this one is
    not refused: the record's remedy is the next write, which checks the
    file again and lands what passes.

`plan` names whichever stands and refuses nothing.

**A landing is dispatched as a builder dispatch whose builder is the
run** ([dispatch.md](dispatch.md) §1.3), and goes through review and
`dispatch merge` like any other. **A landing's review reads that:**

-   *the commit changes the checkpoint alone (and `meta.yaml` on a first
    landing);*
-   *its parent's checkpoint is `main`'s;*
-   *the body's resource difference matches the file, and its pending
    operations are named;*
-   *the change is what the issue's run was for.*

The secret checks are the driver's, and are not repeated: a small diff
gets a small review ([dispatch.md](dispatch.md) §3). **A landing is
never closed for a defect.** The checkpoint records what is live, so
`main` holds it whatever the review finds in the change that produced
it: the landing merges, and the fix is a program change and a later run
from the merged `main`.

**The publication is the push.** This repository is public, so a branch
carrying a checkpoint is public from the moment it reaches the forge,
before any review. What stands between a run and the public is what the
driver checks on the workstation, around every command it runs against
such a stack:

1.  **Before the command, a working copy behind the forge's `main` is
    refused**, as for every stack (above). For this one, an older working
    copy is also an older checkpoint, and a run from it plans against a
    state that is not the latest.
2.  **Then a conflicted checkpoint is refused**, naming the reconcile.
    Where neither run created an instance, `main`'s side is kept (`jj
    restore --from main@origin <path>`). Where either did, it is the side
    that records the one serving, and
    [physical/state-backend.md](../physical/state-backend.md) §7.7 finds
    out which that is. What else the run of the side left out created is
    settled after it: a refreshed `plan` shows what the side kept lacks,
    which is brought in through the program's `import_`. Where both runs
    made an object under one name, only the ids that the two sides record
    show the second, which is deleted by hand once the provider shows that
    nothing uses it. Two runs from one base meet as a conflict in the
    file because each rewrites the manifest's timestamp.
    The ancestry comes first because of this remedy: after a checkpoint
    lands, the fetch that abandons the landed change can leave a second,
    unlanded run's checkpoint conflicted until the rebase resolves it,
    and the conflict's remedy would throw that run away.
3.  **A command that changed no part of the deployment leaves the file's
    bytes as they were.** Every write moves the manifest's timestamp and
    encrypts every secret again under a fresh nonce, the engine does not
    keep the order of resources that register concurrently, and it lists
    each resource's dependencies in the iteration order of the map it
    gathers them in, a fresh one on every registration, so a run that
    changed nothing would otherwise still be a change and a pull request.
    So would an edit by hand that changed nothing: `pulumi` from 3.280.0
    on names its command in the deployment's `metadata`.
    The deployment is read from `pulumi stack export --show-secrets`
    before and after, compared without `manifest.time` and `metadata`,
    with the resources in one canonical order and with each resource's
    dependency lists by their members, an input that depends on nothing
    counting the same whether its list is empty or left out
    (`kluster.lib.dependency_sets`),
    and where it is the one the command started from the previous bytes
    are put back.
    That export carries each secret's envelope beside its plaintext, so a
    property that became secret is a change and keeps its new bytes. So
    does any write over a state whose `metadata` records it as broken,
    since `pulumi state repair` can change the order of the resources
    alone, which the comparison does not see.
4.  **After the command, the stack has no file under
    `checkpoints/.pulumi/stacks/` but its checkpoint and that one's
    `.bak`.** Any other file named for it is its state in a form the
    checks do not read — compressed, or a retained copy — and each is
    named.
5.  **Then two checks on the file**, each naming the property it found
    and never the value, one line per place:
    *   **No secret value is in the clear.** The stack's configuration
        secrets and its state's secrets, read in the clear before the
        command and after it, appear nowhere in the file outside a
        ciphertext envelope, whole or line by line for a multi-line value
        such as a key. Before as well as after, because a value whose
        only marking the command removed — a provider release that stops
        marking a field, a `stack import` of an edited export — is plain
        after it. A line of PEM armor, and any string shorter than eight
        characters, is not searched for on its own: neither identifies a
        secret. **The search is literal**: a value encoded before it was
        written — in base64, as OCI's `user_data` is, in hex, or escaped
        inside a string that is itself a JSON document — is not found.
    *   **Every property the engine marks secret is ciphertext**, which
        needs no value to check. The rules are the engine's own at the
        pinned CLI. A key a resource's recorded options name in
        `additionalSecretOutputs` is ciphertext as an output, which the
        engine wraps whole, and as an input too, which the engine leaves
        as the program passed it
        ([`step_executor.go` at 3.281.0](https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step_executor.go#L563-L616)).
        An output whose input of the same name holds ciphertext anywhere
        in it is ciphertext; where both are objects the rule is read
        again one level down
        ([`annotateSecrets` at 3.281.0](https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/plugin/provider_plugin.go#L956-L983)).
        The engine applies that second rule only for a provider that does
        not accept secrets, as the dynamic provider does not, and the file
        does not record which provider did, so every resource is held to
        it. Either input rule is cleared the same way: the program passes
        that input whole as a secret (`pulumi.Output.secret`), which the
        next write records as one envelope, and the engine then wraps the
        output of that name too. The refusal names that input. Ciphertext
        is one envelope, or a null, which holds nothing, since what the
        engine marks it wraps whole. A structure carrying envelopes inside
        it where one belongs is refused whether the engine's marking was
        lost at its top or a provider that accepts secrets marked only
        inside it. An envelope holding its `plaintext` rather than a
        `ciphertext` is refused wherever it is: that is the form
        `pulumi stack export --show-secrets` writes, and the engine loads
        it from a checkpoint as readily as the encrypted one. Every
        resource the file records is read so, and the resource of every
        operation it holds pending, which the engine writes before the
        operation starts and a killed run leaves behind
        ([`snapshot.go` at 3.281.0](https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/snapshot.go#L507-L517)).
        A place both rules find is named once.

**Every command that can write is recorded as unchecked before it
starts**, in `checkpoints/<stack>.failed-check`, and the record comes off
only when the checks pass. A failed check fails the run and replaces the
record with what was found; a run stopped between the write and the
checks — a ^C, a query that fails — leaves it standing, and `plan` names
a record that stands. The file then holds the value in the working copy
and in `jj`'s local snapshots, and nowhere public. The fix is a program
change that marks the property secret, or the stray file removed, and
`operator-stack <stack> up --issue N`: while the record stands, `up` runs even
with nothing planned, since marking an output or an input secret on a
resource already in the state rewrites it as ciphertext at the next
write, and it checks the file again. The fix is squashed into the change that carries
the leak, so no commit that reaches the forge holds it.

**Every import into a stack whose state is committed goes through the
program**, with the `import_` option on the resource it declares, which
carries the program's secret markings into the imported state. A
`pulumi import` runs no program: it records no secret output names and
takes the provider's read as the inputs, so what it imports would carry
its secrets in the clear past both checks. A `pulumi stack import`
writes a whole deployment the same way, with no program at all. The
driver refuses either, passed through, for such a stack.

**A value that belongs to one invocation reaches the program as an
environment variable the driver sets on the process it starts**, and is read
where it is acted on — never stack configuration, which is committed and
would hand the value to every later run. The permission a destructive step
needs is such a value. The `state-backend` stack's is
`KLUSTER_STATE_BACKEND_REPLACE`, which the hooks on its instance read
(`kluster.lib.state_backend.permission`, rfc-006 §4.3): without it, a step
that would create, replace or delete the box fails at its hook with the box
untouched, however the run was started. The driver sets it on the one
`pulumi up` that `up --force` or `up --replace` starts, and takes it out
of every other `pulumi` run of the stack, so a caller's shell that
exported it grants nothing, to a passed-through `up` least of all.

### 3.4 A stack CI deploys, run by hand

**Every `pulumi` command a person types against a stack CI deploys goes
through `ci-stack`**, every command, reads included, and so does every
such command a runbook writes for a person to type.
`tests/test_runbook_runs.py` holds the runbooks to it: a code block, or
an inline command given to run as written, that starts `pulumi` against
such a stack directly fails it, and so does a shell function named for
one. The stacks `ci-stack` runs are the census less the operator stacks
(`ci_stack.stacks()`, from `STACK_NAMES` and `OPERATOR_STACKS`), derived
rather than listed: today `physical`, `dns`, `k8s-base` and
`apps`. An operator stack is refused, naming `operator-stack`, and
`physical` is no operator stack, since CI's jobs run it under its own
passphrase (§3.3's definition).

**A tool that starts `pulumi` itself applies what such a run needs**,
rather than going through `ci-stack`. The drill takes all of
`kluster.scripts.manual_run` around each command of a rebuild
(operations.md §3.5). `perf record` reads `physical`'s
`node_private_ips` under `Environments` and from a working copy that holds
the forge's `main` (`require_main`), since the rule covers reads.
`local-stack-plan` prints a stack's plan from any workspace, under the
environment `ci-stack` gives that stack and from a head that holds the
forge's `main` ([testing.md](testing.md) §5.1). The `credentials` commands
read a stack's outputs and state and read and
write its configuration, running no program. Every run starts from
`pulumi_config.Stack`'s environment, derived from the stack's name
(`BackendEnvironment`), and is refused before it starts where the machine
has no backend for the stack (`require_backend`), and a passphrase
`pulumi` finds wrong is refused naming the slot that holds it
(`MachineRefused`), which `require_passphrase` asks ahead of a mint.

    mise x uv -- uv run ci-stack physical preview --diff
    mise x uv -- uv run ci-stack physical refresh --run-program --target '<urn>'
    mise x uv -- uv run ci-stack k8s-base up --refresh
    mise x uv -- uv run ci-stack physical stack output node_private_ips --json

-   **The environment is a CI job's.** The passphrase is the stack's
    own: for `physical`, the one in its workstation slot
    (`.credentials/physical.passphrase`), and for every other stack, the
    stack passphrase `mise.toml` gives. `stack_environment.variables`
    chooses it, the one place that maps a stack to its passphrase
    (`kluster.scripts.manual_run.Environments`, which the drill and
    `perf record` take too). A caller's `PULUMI_CONFIG_PASSPHRASE_FILE`
    is removed, since `pulumi` refuses it beside the passphrase. The
    backend is the caller's `PULUMI_BACKEND_URL`, which `mise.toml` sets
    from the checkout's slot, and a run whose environment names none, or
    names an empty one, is refused: `pulumi` would otherwise fall back to
    the backend its own login names. Helm's environment is §3.3's "Helm's
    environment is a CI runner's", on every run of every stack. Where
    charts render would be a conclusion about today's programs; the
    environment is the invariant.
-   **Every command starts from the forge's `main`**, by §3.3's bullet of
    that name, reads included. A rule by verb would be a list of
    `pulumi`'s read-only commands that rots with the CLI, and
    `config get` reads the working copy's stack file. The check is the
    ancestry, so a branch rebased onto `main` previews its own change.
-   **The refusals, in order**, each before the command starts: a run that
    names no `pulumi` command; a run under a `.claude/` directory, where
    the slots do not answer; a word that names a stack, by the rule §3.3
    gives the driver (a `--stack`, an `-s`, a single-dash cluster holding
    an `s`, and a `--dest` or `-d` in a `config` command, which
    `config copy`, alias `cp`, writes into, each ahead of a `--` and
    wherever global flags put `config`), read by `manual_run.stack_word`;
    a word that points `pulumi` at another program or configuration,
    `-C` or `--cwd`, `--config-file` and `--client`
    (`manual_run.elsewhere_word`), since the main check speaks for this
    checkout's program and the stack's own file; the environment, which
    refuses a run with no backend, and a `physical` run where the slot
    holds no passphrase; the main check; and then a stack the backend
    does not hold.
-   **A stack the backend does not hold is refused**, naming what brings
    it there: the restore, where a dump holds the stack, and the
    `stack init` that makes it where none does
    (`manual_run.require_held`). On a terminal
    `pulumi` would offer to make it, for a read as for an `up`, and the
    restore refuses a backend that serves any stack, an empty one included
    ([physical/state-backend.md](../physical/state-backend.md) §7). The
    CLI has no switch for that offer alone: it makes it wherever it would
    ask before an `up` and draw its live display, so `--non-interactive`
    takes all three. Two commands are let through unasked: `stack init`,
    which makes the stack, and `stack ls`, which reads what the backend
    serves. The check costs one `stack ls`, and a backend that does not
    answer it is refused as that, not as one that lacks the stack. It
    reads the checkpoint of every stack the backend serves, so one that
    does not parse stops the runs of them all.
-   **Everything after the stack goes to `pulumi` whole**, with
    `--stack <stack>` added ahead of any `--` and nothing else added, so
    `--run-program` stays the runbook's word. `pulumi` runs from the
    checkout's root, attached to the caller's standard input, output and
    error (`manual_run.attached`): a value a `--show-secrets` read prints
    reaches the caller's pipe or file untouched, and nothing is kept.
    `ci-stack`'s own lines, the check and a refusal with its remedy, go
    to standard error alone. A runbook that needs a transcript is a
    drill.
-   **A ^C is `pulumi`'s to answer**, as in §3.3: `ci-stack` ignores
    SIGINT while `pulumi` runs and waits for it, and `pulumi` starts with
    SIGINT at its default, since an ignored disposition is inherited
    across `exec`.
-   **The exit is `pulumi`'s**, and 128+N where `pulumi` was killed by
    signal N, as a shell reports it. A refusal before the command starts exits
    125, the convention of wrappers such as `env` and `timeout`, so a
    caller can tell it from any exit of `pulumi`'s, and a `pulumi` not on
    `PATH` exits 127, as `env` does.

**An `up` of `physical` typed by hand whose preview plans an update of a
census type is preceded by a targeted refresh of the resources of that
type, or carries `--refresh`.** The census is that of
`kluster.scripts.refresh_before_update`: the types whose provider builds
an update from a value it reads from the stack's state and the program
does not declare, today the network load balancer's backend set. The
chain's applying job refreshes them ahead of its `up`
([ci.md](ci.md) §3); `ci-stack`, the drill and every other `up` a person
starts run none, so the person reads the preview first and, where it
plans an update of such a resource, refreshes it first, one `--target`
for each:

    mise x uv -- uv run ci-stack physical refresh --run-program --target '<urn>'

A refresh with no target acts on the whole stack, which this rule does
not ask for. `up --refresh` meets it too, with every drift of the stack
written and put back by the same `up`.

### 3.5 The engine crashes while it writes a snapshot

**Known, rare, and accepted: do not look for its cause again, and do not
report it upstream.** A crash of `pulumi` is this one where all three
hold:

-   **The line.** `pulumi` exits 2 and prints one of these:

        fatal error: concurrent map read and map write
        fatal error: concurrent map iteration and map write

-   **The frames.** The stack trace below the line has
    `SerializeProperties` or `propertyMapNeedsByteString`, called from
    `SerializeResource`, under `(*SnapshotManager).saveSnapshot`.
-   **The run.** On a resource otherwise unchanged, it adds a secret mark
    to an output the state holds in the clear: one that
    `additional_secret_outputs` names, or one whose input of the same name
    the program now passes as a secret.

The trace shows only the side that read, so the same frames on any other
run mean another writer, and another crash.

**What it is.** The step of an unchanged resource gives the new state the
old state's map of outputs, not a copy, and marks secrets in it. The
snapshot manager can be reading that map for a write another step asked
for, and each side holds the lock of its own state only.

**What to do.** The state is the last one written whole, and the
operations in flight are pending in it. In CI, `stack-up` has deleted
the lock, so nothing stops the next `up`, a run the `deploy` group
queued behind this one included, and it only warns of them.
[ci.md](ci.md) §3.3, in its paragraph on an apply whose `pulumi`
crashed, says which of its steps follow, for an `up` of the chain and
for one run through `ci-stack` (§3.4). An operator stack has no
chain to hold or to dispatch, and its driver (§3.3) deletes no lock
`pulumi` left. So once no other run of that stack is live, its recovery
is those steps 2 and 3 through the driver, and then its next `up`.

**Which releases have it.** Only an `up`, since a preview serializes no
snapshot from 3.278.0 on: every release, 3.283.0 among them, in whose
`pkg/resource/deploy` the map is still shared, by `SameStep.Apply` in
`step.go`, and still written in place, by either line of
`continueExecuteStep` in `step_executor.go`:

    s.new.Outputs = s.old.Outputs
    newState.Outputs[k] = resource.MakeSecret(v)
    newState.Outputs[k] = resource.MakeSecret(out)

This section goes once `mise.toml` pins a release where that no longer
holds.

**Nothing works around it**, neither a retry nor a setting:

-   A retry built into a test or a workflow hides the next crash, and one
    of an `up` runs over the pending operations.
-   `--parallel 1` slows every apply and leaves the race: the outputs a
    program registers are written to the snapshot outside the one worker.
-   `PULUMI_SKIP_CHECKPOINTS` writes no state until the run ends, so an
    `up` that dies leaves no record of what it made.

## 4. CRD Types Handling

Custom resources are written against generated Python types, so
declaring one gets the same type checking and completion as declaring a
built-in resource. The types are the Kubernetes provider's **CRD
extension**: an SDK the provider generates from a CRD manifest, declared
as the `crds` entry of `Pulumi.yaml`'s `packages:` block — the provider
release and the manifest's path — and generated into `sdks/crds` by
`pulumi install`, like the bridged SDKs beside it
([ci.md](ci.md) §3). Its classes carry the extension's package in their
type token, `crds:<group>/<version>:<Kind>`, and are served by the
`kubernetes` provider a program hands them, explicit providers included
(pulumi/pulumi#24702, from 3.266.0, below the `pulumi` floor in
`pyproject.toml`). The generated SDK is excluded from the type-annotation standard the
handwritten code holds to — it is not ours to annotate.

**The manifest is authored here; the SDK is generated from it.** The
`update_crds` console script (`src/kluster/scripts/update_crds/`)
renders the pinned chart set to collect the CRD schemas without touching
a cluster, selects the definitions, writes them as one bundle to
`packages/crds/crds.yaml`, writes the SDK's manifest beside it to
`packages/crds/declared.yaml` — the path the entry names — and ends by
running `pulumi install`, which regenerates every `sdks/<name>` from the
block. It is run as `mise x -- uv run update_crds`, which puts the
pinned `pulumi` and `helm` on `PATH`, and running it is the
only supported way to change the bundle, the manifest or the SDK. Around
`pulumi install` it puts back
the `pyproject.toml` the command rewrites and re-locks `uv.lock` with
the pinned `uv`, and it hands the command an empty `file://` backend of
its own, because the CLI with no backend logged in signs up a Pulumi
Cloud account to answer a package lookup when it takes its environment
for a coding agent's.

**A definition is in the SDK where a program declares an object of it.**
The bundle holds every definition the script selects, since the tests
read them there. The SDK's manifest holds those of the bundle that
`SDK_DEFINITIONS` in `update_crds/pins.py` names, without the
`description`s of their schemas, by the rule the cluster's own definitions
go by (`kluster.lib.definitions`;
[cluster-infra.md](../declarative/cluster-infra.md) §1.2). The reason is
the state. The provider
makes one API document of the manifest, the SDK carries it whole in its
`pulumi-plugin.json`, and `pulumi` keeps it in the checkpoint of every
stack that uses the SDK, so that a later run can serve those resources
without the program. Every save moves the whole checkpoint, more than once
([state-backend.md](../physical/state-backend.md) §2), and so each kind
that no program declares, and each sentence about a field, would be paid
for in every save of `k8s-base` and `apps`.

-   **The list is written, and nothing infers it.** The first use of a new
    kind adds its definition there and runs `update_crds --from-bundle
    packages/crds/crds.yaml`, which fetches no chart. Until then the kind
    has no class: naming it fails the type check, and fails where the
    program runs. A name that the bundle does not hold stops the script. A
    name whose last object is gone costs its space and nothing else, and
    goes in the same change as the object: `pulumi` still deletes that
    object, since the state keeps the document it was written with.
-   **The prose is in the bundle.** The classes, their fields, types and
    required arguments are the same without it. What a field means is read
    in `crds.yaml`; the definitions in the cluster have no such text
    either, so `kubectl explain` names the fields and their types alone.

**The charts render as the cluster renders them.** The cluster's charts
are rendered inside the Kubernetes provider, by the Helm SDK its plugin
embeds, against the cluster's own Kubernetes release. The script renders
with the Helm CLI, so it is pinned to that SDK: `mise.toml`'s `helm` is
the release the plugin embeds, at the `pulumi-kubernetes` release
`uv.lock` pins, and a test reads the release out of the plugin's Go
build information and holds the pin equal to it. Renovate offers the pin
nothing; it moves by hand in the provider's pull request (operations.md
§1). Each render is for the Kubernetes release `versions:kubernetes`
pins (§3.2), which `helm template` takes as `--kube-version`. The script
refuses a `helm` that is not the pinned release before it fetches
anything.

Tests hold the bundle, the SDK's manifest and the SDK to each
other. The bundle is a fixed point of the script's own selection, so a
hand edit the script would not have written fails — definitions
reordered, a `status` left in, a dropped group restored, text laid out
other than the dumper lays it out. The manifest is, byte for byte, what
the script takes of the bundle, so a list or a bundle that moved without
it fails. And the resources the SDK's embedded
API document has paths for are exactly the served versions the manifest
defines, so a manifest changed without a regeneration fails by name. A
value edited inside one schema of the bundle and of the manifest alike,
in the dumper's own layout, passes them all:
the document normalizes every schema into shared definitions, so a field
has no offline seam, and what covers it is that the three
have one writer.

**A regeneration is committed from a `jj` working copy with the
snapshot limit raised.** `jj` leaves out of a snapshot any file new to
the working copy that is larger than `snapshot.max-new-file-size`,
`1MiB` by default, and says so only in a warning. The bundle, the
manifest and the SDK's largest files — `pulumi-plugin.json`,
`_utilities.py`, a group's `_inputs.py` and `outputs.py` — run past
that, so a regeneration that adds one, a new group's modules among them, needs
`jj --config snapshot.max-new-file-size=32MiB` on the command that
snapshots it. Without it the change carries the rest of the tree and
not those files, and the tests above go red on the branch rather than
on the workstation.

**The bundle records the pins it was rendered from.** The script
reads the pins of the kinds the bundle is rendered from or checked
against out of `versions/` (§3.2) — the chart and manifest
pins, `update_crds/record.py`'s `READ_KINDS` — and, of the other kinds,
the Kubernetes release, which every render is for, and the snapshot
controller's image, at whose tag it reads the volume snapshot
definitions (§3.2). Those it writes beside the bundle, not into it: they
are the file `k8s-base` installs, kept as upstream wrote it, and lose
their prose where they are applied. It reads the
`appVersion` each chart it reads declares and checks the chart's floor
against it, so no operator version is kept by hand beside a pin, and
renders the definitions. Beside the bundle it writes
`packages/crds/rendered-from.json`: every chart and manifest pin it read,
as the file holds it — a chart that renders definitions, the chart whose
version is the ref of the Cilium source tree the script reads Cilium's
definitions from, a chart carrying a floor, a chart the script records a
dependency's version of, and every manifest. A test
holds that record to `versions/`. Renovate moves those pins and cannot run
the script, so a bump of one is red in `checks` until someone runs
`update_crds` on the branch; a bump of a chart the script reads nothing
else from leaves this record as it is, and only the value record below
goes stale.

The same file holds the minor of the Kubernetes release the script
rendered for, as `kubernetes-minor`. What a chart gates a definition on
is the minor, where Kubernetes adds and removes what a definition can
use. So the same test is red when
`versions:kubernetes` moves onto another minor, until `update_crds` has
run on the branch, and a patch within the minor owes no run. It holds
the tag the volume snapshot definitions were read at too, as
`snapshot-controller-tag`, so a new release of the controller owes a
run, and a digest that moves under its tag owes none. A run with
`--from-bundle` writes neither the record nor the definitions, since the
bundle it selects from was not rendered from the pins.

**Beside it, the operator version each of those charts declares.**
`packages/crds/app-versions.json` holds, for every chart in the record,
the version the script read it at and the `appVersion` its `Chart.yaml`
declares there. That is a fact of the chart rather than of the pin
files, so it is a file of its own: the pin record is rebuilt from
`versions/` alone in its test, which no test can do for this one without
the network. A test holds its chart versions to `versions/k8s-base.yaml`,
so a chart bump leaves it as visibly stale as the pin record. It is what
a pin outside `versions/` that has to agree with a chart's operator is
held to: `mise.toml`'s
`kubeseal`, which `credentials` seals the cluster's values with, equals
the `appVersion` of the sealed-secrets chart, whose controller opens
them. A floor on that pin would not do, since a floor passes a chart
that ships a newer controller. A `kubeseal` bump alone is red at once,
and a chart bump to a new controller once `update_crds` has rewritten
the record on its branch; a renovate rule moves `kubeseal` into the
in-cluster group the chart's bump travels in, so the two arrive in one
pull request.

What comes from a chart the pinned one depends on is of that
dependency's release, not of the pinned chart's. So a chart's entry
holds, under `subcharts`, the `appVersion` of each dependency that
something here is held to, and `RECORDED_SUBCHARTS` in
`update_crds/pins.py` is the census of those. Today that is the
VictoriaMetrics operator and Grafana, in the entry of the stack chart.
Grafana's own pin, `versions:image-grafana`, stands only while it is newer
than the chart's, which a test holds it to.
`tests/test_operator_updates.py` holds the operator image it runs to
that version twice: the tag of its pin in `tests/pinned_image.py`, and
the release the image at the pin's digest names in its own label, so a
tag moved without its digest is red. No Renovate manager reads that pin,
so a chart bump that moves the operator is finished by moving both by
hand, on its branch. The run stops at a name in the census that is no
chart pin's, and at a dependency the chart does not ship or that
declares no `appVersion`.

**And the value paths every pinned chart has.** Helm ignores a value a
chart does not have, so a component handing its chart a key that a bump
renamed or removed installs as before, says nothing, and behaves
differently. `packages/crds/chart-values.json` holds, for every chart
pin, the version the script read it at, every value path the chart has
there, and the free-form maps among them (`update_crds/values.py`). It
covers every chart pin, not only those read for definitions, since a
component can install a chart that has none. A path is the chart's keys
from the root, joined with `.`, and the chart has every path something it
ships declares: every key its `values.yaml` sets, every property its
`values.schema.json` declares, its local `$ref`s followed, and every path
of a chart it depends on, below the key it passes that dependency's
values under. A map the chart renders whole as the `spec` of one of its
own custom resources is declared by that resource's definition, since a
key below it becomes a field of the resource: the paths below it are the
properties of the definition's `spec` schema, read from the definition
the chart ships in a `crds/` directory, beside the keys the chart's
`values.yaml` sets there. Whether a map at or below it is free-form is
the definition's verdict alone, so a `{}` or a null default the chart
leaves there opens nothing. Which maps a chart passes through is a table
in `update_crds/values.py`, keyed on the name of the chart a pin names
and the map's path, and a declared map whose definition the chart does
not ship stops the read. A key the chart's templates render where its
`values.yaml` only comments it, such as metrics-server's
`resources.limits`, is a path too, declared in a second table there
beside the template line that reads it, and an entry whose parent key the
chart no longer has stops the read. A free-form map is one whose
declaration fixes no keys, and any path below one is accepted: an empty
`{}`, a key whose default is null, and a schema object open to further
properties, whether by `additionalProperties`, `patternProperties` or a
definition's `x-kubernetes-preserve-unknown-fields`.
`tests/test_chart_values.py`
runs the `k8s-base` program under mocks and holds every path the values
of each chart it installs set to the record, naming the component, the
chart and the path it lacks. An application that installs a chart holds
its values to the record in its own suite, as the CI runners' does
(`tests/test_apps_runners.py`). A test holds the record's versions to
every chart pin under `versions/`, so any chart bump is red until `update_crds`
has read the chart again on its branch, and stays red if a component sets
a key the new version does not have.

**The Kubernetes provider is pinned exactly, and the `crds` entry names
the same release.** `pyproject.toml` holds `pulumi-kubernetes==<v>`
where every other dependency holds a floor, because the generated SDK is
one provider release's artifact: it registers each resource at the
release it was generated against, so a program installing any other
asks the engine for two `kubernetes` plugins and gets two default
providers. Exact rather than a floor because a floor lets
`lockFileMaintenance` move the resolved version in `uv.lock` alone — a
change no regeneration follows and that a test would then have to read
out of the lock. A test holds the four places that release is written
equal: the pin, the entry's `version`, the SDK's `pulumi-plugin.json`,
and the `pulumi_kubernetes>=` floor the SDK's own `pyproject.toml`
declares. Renovate reads the pin and the entry as one dependency through
one data source, and its `kubernetes provider` group puts both edits on
one branch, apart from the python dependencies group: grouped there, a
bump waiting on a regeneration would hold every other library bump red
with it. Because the branch touches `Pulumi.yaml`, the regeneration
workflow finishes it, and because it also moves `pyproject.toml`, it
then waits for a reader ([ci.md](ci.md) §3).

## 5. Talking to a System With No Provider

Every system here that Pulumi has no provider for is driven by code of
this repository's own, one package per system under
`src/kluster/providers/`: today the desired-state files on the gateway
device, the UniFi controller's rank of a zone pair's policies and its
site BGP configuration, the site's delegated prefix, read off the
gateway's PD lease, the Talos image factory's artifacts, an AdGuard Home
instance's whole configuration, the objects OCI imports a custom image
from, and the appliance's TLS handshake waited for. Every one of them is
a **dynamic provider**, and this section is what that costs and how one
is written. *Which* of them
should be one is a design decision, argued where each is designed
([cluster/architecture.md](../cluster/architecture.md) §5.2,
[rfc-002](../rfc/rfc-002-src-layout-and-the-gateway.md) §7.2–7.3).

### 5.1 The four options, and what separates them

-   **An existing provider**, native or bridged through Terraform.
    Always first, and the answer whenever one exists.
-   **The Command provider** (`local.Command`, `remote.Command`,
    `remote.CopyToRemote`) — for running a command as part of
    provisioning rather than modeling a resource with a lifecycle. It
    does implement `diff` and `read`, but only over its own inputs and
    state: `diff` compares the declared command and its triggers, and
    `read` hands back the state it already holds. **Neither ever looks
    at the target.** So "make the system match this content" is not
    something the resource can mean, and a change made on the target is
    invisible.
-   **A dynamic provider** — the answer when no provider covers the
    resource, the logic is specific to a single program, and nothing
    outside it will ever consume the code. Its limitations are §5.2.
-   **A full provider**, native or bridged. Gains `import`, `read`,
    cross-language use, ordinary provider inheritance and no
    per-resource blob in state, and costs a second language and a
    release pipeline. The trigger to pay that is a second consumer:
    another repository, or a second instance of the system.

Drift detection is usually what decides between the middle two. A
dynamic provider's `diff` may open a session and compare the target's
bytes with the declared ones, so an edit made on the target appears in
`pulumi preview` without a refresh; the Command provider cannot express
that at all.

### 5.2 What a dynamic provider is, mechanically

Pulumi documents dynamic-provider serialization for JavaScript only, so
the Python semantics below were established by experiment against
Pulumi 3.257.0 and `dill` 0.4.1, in a throwaway project on a file
backend. §5.3 is what was measured.

**A native provider has a resource; a dynamic one does not.** A
`kubernetes.Provider` *is* a resource: it appears in state with its
configuration as properties, and repointing it is a diff on a named
object. `pulumi.dynamic.ResourceProvider` is a plain class, so there is
nothing for `opts.provider` to point at — provider options are matched
by the package half of the type token, and no provider resource can be
`pulumi-python`. A dynamic provider therefore does not inherit down a
component tree the way every other one does: it travels to its
resources as an ordinary Python object, pickled into a reserved
property on **each** resource it manages, `__provider`, marked secret;
here every resource's constructor builds a fresh instance of its
class's provider. Three more limits come with the choice:
Python and TypeScript only; `pulumi import` and `get` unavailable; and
the package half of the type token always `pulumi-python`, so a policy
pack cannot tell one dynamic resource kind from another by package (the
`module`/`name` halves are the program's, chosen as
[style/pulumi.md](../style/pulumi.md) says —
`pulumi-python:dynamic/device_files:DeviceFile`).

**So a provider here carries no connection state**, and that is a
design rather than an accident of the mechanism: instance attributes
*are* serialized, in the clear inside the secret property, so a
credential set on the provider in the program would be copied onto
every resource and rotating it would rewrite all of them. Attributes
are left unset and `__getstate__` returns an empty bag instead, so what
lands in state is 55 bytes naming a module and a class: inert,
identical on every resource, and unchanged by a rotation. What does move
it is another pickle protocol, which the interpreter chooses (§5.3 E16).
The values a session needs are read in **`configure`**, which runs inside the
resource-provider process, once per process, before any operation, and
receives the stack's configuration with **secrets already decrypted**.
What follows from that is a rule this repository holds itself to
rather than one the runtime imposes — the resource-provider process
inherits the environment as well, so the mechanism forbids no second
store. The rule: a credential that only opens the provider's own
session lives in stack configuration — the store rule under "Layering"
in [style/pulumi.md](../style/pulumi.md) — and nowhere else: not in the
environment, not on a resource, not in a pickle, not in any component's
signature. The value is read in `configure`, out of the process's own
configuration and by no program, and that is what keeps it out of the
pickle. Rotating it is an edit to configuration.

What `configure` may *not* do is decide anything the caller decides. A
provider is generic code for a class of system and imports no
`conventions` (AGENTS.md's layering contract), so the address it dials
and the host key it pins are **declared resource inputs** like any
other — visible in a preview, which for a pinned public key is where a
reviewer checks it. The credential is the one value that goes the other
way.

**A provider makes its own consequences visible in `check`.** With an
inert pickle, nothing else would be. `check` is the one hook that runs
before every diff: it receives the resource's inputs and returns the
inputs the engine stores and compares, so a provider may **add**
properties there that no caller declared. Two are worth adding:

-   a **session** property — the endpoint plus a short digest of the
    credential — so that a rotation or an address move renders as
    `~ session: "host-1#9d6fb67570c1" => "host-1#bab3d6bf12a7"` rather
    than as nothing at all;
-   a **provider version** — a constant in the provider module, bumped
    by hand when its behavior changes. Not ceremony: a class imported
    from a module is pickled **by reference**, so editing the body of
    `create` changes not one byte of state, produces no diff, and
    leaves every resource's outputs stale.

**A dynamic resource that observes instead of writing makes its
observation in `check`**, and writes nothing in `create`, `update` or
`delete`. What `check` adds is what the engine compares and what a
preview renders (§5.3 E4, E8), so a far side that moved is a planned
update in a plain preview, with no refresh, and a resource built from
the observed value plans its own update in the same preview, handed
the new value as a known one. `read` hands back the state as stored, so
`check` is the one place that observes. The site's delegated prefix is
the instance (`kluster.providers.pd_lease`), and
`tests/test_pd_lease_engine.py` holds the engine to both halves.

Four ways to get this wrong, each measured:

-   **`diff`'s two bags are not symmetrical.** Its `olds` is the stored
    **output** bag and its `news` is the **checked input** bag, so a
    provider that compares them wholesale sees every create-time output
    as a difference and reports a change on every single run. The
    comparison is over an explicit list of keys — the declared inputs
    plus whatever `check` injects — and every provider here names that
    list rather than iterating a bag.
-   **`check` does not run on refresh.** A refresh calls `configure`,
    `read` and `diff` only, so what it compares is what is already in
    state.
-   **An injected property lands in state in the clear.** A property
    the provider synthesizes carries no secret marking however secret
    the configuration behind it. For a truncated digest that is the
    intended outcome — it is not the credential, and a redacted value
    would make the diff illegible — but it is a declassification, and
    it belongs where it is a line of code and a comment rather than an
    `unsecret` call in the program.
-   **The injected properties change without the target changing.** So
    `update` must distinguish them: when every declared input is equal
    and only a stamp moved, the update re-stamps the resource and writes
    to the target only where the target has drifted from the
    declaration. It may read the target — the AdGuard provider's update
    reads the instance with the new login, which is how a login rotated
    without the instance's reset is refused — but it never rewrites the
    far side because a stamp moved. Getting this wrong rewrites every
    file on the far side on every credential rotation, which is the
    opposite of what the mechanism is for.

**What a provider raises reaches the engine as text.** The provider host
wraps `check`, `diff`, `create`, `read`, `update` and `delete` alike in one
`except Exception`, and the load of the provider and its `configure` run
inside the first of them. Whatever it catches, it answers with one gRPC
status and the formatted traceback as the message. So an exception's class
crosses only as the name that leads the traceback's last line, its fields
do not cross, and an exception it was raised from crosses ahead of it,
sentence and all. The engine does the same with every such answer: the
operation fails, the resource's record in the state stays as it was, and
the text is printed (§5.3 E14). The host has no way to say that a resource
was made and then failed, so a `create` that raises after it has written
its target leaves the write there and no resource in the state. What is no
`Exception`, such as a `SystemExit`, the host does not catch: the operation
is never answered, and the run hangs. What `check` returns as a
`CheckFailure` is printed without a traceback, on one line: the property's
name, its value and the reason.

**The engine hides a secret in that text only where the configuration
holds it.** A value the stack's configuration holds as a secret at that run
reads `[secret]` wherever it stands whole, and everything else is printed as
it came. So a secret input the configuration does not hold is printed in
the clear, and so is a part of any secret. After a rotation, so is the
credential recorded in the state, which a refresh is served with (§5.3 E13,
E15). The value a `CheckFailure` prints reads `[secret]` also where the
program marked that input secret.

One thing to keep enabled: `pulumi:disable-default-providers` lists the
packages a program builds providers for rather than saying `*`, because
dynamic resources depend on the `pulumi-python` default provider and
`*` would disable the one default provider such a program still needs.

### 5.3 The measurements

Run against Pulumi 3.257.0 with `dill` 0.4.1, in a throwaway project on
a file backend.

-   **E1 — what lands in `__provider`, and what changes it.** A class
    imported from a module is pickled by reference: 42 bytes naming the
    module and the class. Instance attributes *are* serialized, in the
    clear inside the secret property; class attributes are not. A class
    defined in the entrypoint module is pickled **by value** — 856
    bytes carrying its code objects and source path — so where the
    class lives decides which rule applies. Editing a method body of a
    module-level provider is no change, no diff and no update, and
    stale outputs stay; changing an instance attribute is an update,
    rendered as `~ __provider: [secret] => [secret]`; moving the class
    to another module changes it, the module name being part of the
    pickle.
-   **E2 — `configure` is real.** Called in the provider process, once
    per process, before the first operation. Its `req.config` keys
    carry the project as their namespace, and secrets arrive
    decrypted: the plugin unwraps them and tells the engine it does not
    accept secret values.
-   **E3 — a stateless provider works.** With attributes unset in the
    program and `__getstate__` returning `{}`, every operation ran
    correctly after deserialization, and `__provider` was 47–55 bytes
    and constant across a rotation.
-   **E4 — provider outputs become properties.** Values returned by
    `create` beyond the declared inputs appear as resource properties.
    They cannot by themselves carry a change into a preview, which
    compares against the checked inputs.
-   **E6 — an operation cannot reach another resource's state.** Each
    method receives the property bag of the resource being
    provisioned; there is no engine handle and no lookup call.
-   **E7 — what `check` and `diff` receive.** `check` gets the stored
    *input* bag as `olds` and the program's raw inputs as `news`.
    `diff` gets the stored *output* bag as `olds` and the *checked
    input* bag as `news`. Comparing every key reported a change on
    every run.
-   **E8 — `check` can add properties.** Properties added to the
    returned inputs are stored as inputs, reach `create`, and take part
    in the engine's comparison. `check` runs once per process before
    the first operation, in both preview and update.
-   **E9 — `update` returns properties.** Its outs replace the stored
    output bag, so a record of which session last wrote the resource
    stays current.
-   **E10 — the injected design works end to end.** A rotation with no
    program-side involvement renders
    `~ session: "host-1#9d6fb67570c1" => "host-1#bab3d6bf12a7"`; a
    version bump renders `~ provider_version: "1" => "2"`; an unchanged
    run reports `unchanged`; a refresh calls `configure`, `read` and
    `diff` but not `check`. The injected value is stored in plaintext.

`refresh` and `destroy` need no special flag on this version: both ran
plainly, and both called `configure` before `read` and `delete`.

Three more, measured against Pulumi 3.267.0, which every dynamic
provider here is subject to:

-   **E11 — an output annotated as a `TypedDict` is refused.** The SDK
    holds an output resolved in the program to the annotation on the
    resource class, and refuses a dict where that annotation names a
    `TypedDict`. So an object output is annotated as a plain dict, or a
    list of them, and the `TypedDict` types the input alone.
-   **E12 — a phase runs in a process of its own.** A `pulumi up` runs
    its preview and its update in two plugin processes, and under
    `--refresh` each phase runs its refresh in another, four in all.
    The host deserializes and configures a provider once per process,
    and serves up to four operations of it at once. So a memo a
    provider keeps in its module lives one phase, is shared by every
    resource that phase serves, and needs a lock. A connection is kept the
    same way: the operations of a phase share one SSH session to the
    gateway, on an event loop in a thread that the module keeps
    (`kluster.providers.device_files.sessions`). It never enters the
    pickle, which holds no module's state. The engine asks a provider's
    `diff`s one at a time, and each before it looks at the next resource,
    so those threads stand idle in a preview; `PULUMI_PARALLEL_DIFF`, a
    switch of the CLI that is off by default, has it ask them side by
    side. `stack-plan` sets it for its previews, and no `up` runs with it.
-   **E13 — a refresh is served with the configuration recorded in
    state.** The `pulumi-python` default provider records the stack's
    configuration in state at every update, failed ones included, and a
    refresh reads that copy rather than the current one. A refresh
    after a credential changed in configuration dials with the old one;
    once a failed update has recorded a wrong value, a refreshing
    command keeps sending it after the configuration is right again, and
    only a plain `pulumi up` records the current one. So a credential's
    rotation ends with a plain `up`.

Two more, measured against Pulumi 3.274.1:

-   **E14 — an operation that raises fails, and the resource's record
    stays as it was.** Each operation was made to raise from another
    exception, and each run exited 1 with both tracebacks as the
    resource's diagnostic, and no local variable's value. A `configure`
    that raised failed the resource's `check` the same way. After a
    `create` that had already written its target, the state held neither
    the resource nor a pending operation; after an `update`, a `read` in a
    refresh and a `delete`, it held the resource as before. A `check` that
    raised `SystemExit` left `pulumi preview` without an answer for the
    60 s it was given. The `CheckFailure`s of one `check` were printed in
    one run, each as
    `property <name> value {<value>} has a problem: <reason>`.
-   **E15 — which secrets the engine hides in an error's text.** The
    raised sentence held the login `configure` had read, a secret input
    the program had read from the configuration, and a secret input the
    configuration did not hold. `preview`, `preview --json`, `up` and
    `refresh` printed the first two as `[secret]` and the third in the
    clear, and a part of the login in the clear too. Once the login was
    changed in the configuration, a refresh and a delete were served with
    the one recorded in the state, and printed it in the clear. A
    `CheckFailure` printed `[secret]` for an input the program marked
    secret, and for an unmarked one whose value the configuration held as
    a secret.

One more, measured against Pulumi 3.283.0 under Python 3.12.16 and
3.14.11, on a state that one wrote and the other took over:

-   **E16 — `__provider` moves with the interpreter's pickle protocol.**
    The SDK pickles at Python's default protocol, 4 up to 3.13 and 5 from
    3.14 on. For every provider here one byte differs, and either
    interpreter reads what the other wrote: `preview`, `refresh`, `up`,
    `up --plan`, `destroy` and the delete of a dropped resource ran on it.
    A provider whose `diff` names what it compares answers no change, so
    the preview plans no step and says nothing, and an `up` writes the new
    pickle among the stored inputs. The stored outputs keep the old one,
    which a delete reads, until the resource's next update. A provider
    with no `diff`, here the state backend's readiness, leaves the
    comparison to the engine, which plans an update,
    `~ __provider: [secret] => [secret]`. The first `up` makes it, and the
    next preview is empty.

## 6. Rendered Configuration

Another program's configuration language belongs in a file beside the
module that declares it rather than in a Python string literal
([style/python.md](../style/python.md)), and `lib/templates.py` is the
one mechanism that brings such a file back. It is one mechanism for the
repository, and it works on **directories** as well as single files,
because a directory is the shape the callers after the first ones need:
an application's configuration is a tree that becomes a config map or
the plaintext half of a sealed secret.

```python
def render_tree(package: str, directory: str, /, **params: object) -> Mapping[str, str]: ...
def render(package: str, name: str, /, **params: object) -> str: ...
def load(package: str, name: str) -> str: ...
```

`render_tree` walks one directory inside a package and returns
`{relative path: contents}`; `render` is the single-file case; `load`
is the file that is the artifact, read with nothing done to it.

**The `.j2` suffix decides, and the suffix is stripped from the key.** A
file named `Caddyfile.j2` is rendered with the parameters and lands
under `Caddyfile`; a file named `volume.xslt` is copied through
byte for byte under its own name. So a directory holding both kinds
takes one call and no globs, and a file that must keep literal
`{{ … }}` — a Grafana dashboard, a Go template some controller renders
later — is safe by construction rather than by the caller remembering
not to pass parameters.

**Parameters are keyword arguments**, and the template is the
statement of what it reads: the call site names each value once, beside
the file it fills. A value is handed over as the call site holds it, so
a template may reach through a record's attributes and a `Mapping` is
still a `Mapping`. The package and the file or directory are
positional-only, so that a template may read a name of its own called
`name`. Files are located through `importlib.resources`, so a template
resolves the same way from a checkout and from an installed wheel, and
templates live in a `templates/` directory inside the component's own
package so that a component and its rendered files move together.

Jinja2 rather than `str.format` or `string.Template`, for three
reasons: it is already a dependency here; the files that need this have
loops and conditionals — a unit's argument list, the recovery script's
case arms, the flow rules' repeated destinations — and the alternatives
push those back into Python, which is the thing being avoided; and
`StrictUndefined` makes a parameter the caller forgot an error at
render time rather than a blank line in a configuration file. The
environment is fixed for the repository at `StrictUndefined`,
`keep_trailing_newline=True` and escaping off, since nothing rendered
here is HTML, and it carries none of Jinja's default globals, so every
name a template reads is a name the caller passes: a variable that shares
a global's name, such as `namespace` or `range`, would otherwise
resolve to the global when the call leaves it out, out of
`StrictUndefined`'s sight.
