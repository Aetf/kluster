# Testing

Objective: Verify infrastructure logic without creating real cloud resources
using Pulumi mocks and `pytest`, and rehearse against the real providers
where no mock can answer the question.

The suite has these tiers, and each one is bounded by what it can know:

-   **Pulumi unit tests** (§2, §3) check the shape of what a component
    registers, against `pulumi.runtime` mocks.
-   **Fakes** (§4) stand in for an external service — a tenancy, a store — in
    the tests of the code that drives it. A fake carries the service's
    authorization and failure semantics, not only its happy path, and the set
    of behaviors it carries only grows.
-   **Engine tests** (§8) run the pinned `pulumi` against a program, for
    what the program composes, reads or parses from the engine — a hook
    that decides, a runbook's target set, a provider's logic reading what
    the engine hands it or written against what the engine does with what
    it returns, a secrecy posture the program builds from markings the
    engine does not document as sufficient, the preview a script parses —
    which no mock can show.
-   **Live drills** (§5) run against a real account. They exist for the class
    of defect the other tiers structurally cannot reach: our assumptions
    about the provider being wrong.

**Every test earns its place.** Before a test is written, or kept, the
first question is whether the property it would hold can be held without
a test: by the program's structure, as when an object has one
construction path; by a type or an API, so that an invalid object cannot
be made; or by a mechanism the platform already has, such as the
scheduler placing a pod by its volume's node affinity, or an admission
policy. If it can, the design changes instead, and the test is not
written, or is removed. A test that remains must be worth its cost,
because the suite runs on every gate. A test of another component's
function, such as the scheduler's, is not written: that behavior is the
component's to hold, and what this program answers for is the
declaration it hands the component. What a test that stays may assert is
[style/testing.md](../style/testing.md), "Tests verify behavior", which
rules out the change detector.

## 1. Setup

The project uses `pytest` and `pytest-asyncio` for unit testing.

To run the tests:

```bash
timeout 3600 mise x uv -- uv run pytest
```

The run is spread over four worker processes by `pytest-xdist`, through
`addopts` in `pyproject.toml`, so a workstation's gate and CI's run the
same way. Four because the CI runner has four cores. The count is fixed
rather than `auto` because a workstation here runs several agents' gates
at once, and `auto` would start a worker per core for each of them. So a
case shares the machine with three others of the suite's own, and holds
only state that is its own: its `tmp_path`, its backend and its
`PULUMI_HOME`, a container named for the case. A run aimed at one case
passes `-n 0`, which runs it in the `pytest` process itself.

**A worker takes a module whole, and the longest one left is next**
(`LongestFirst` in `tests/suite_parts.py`). So a module's fixtures are set
up on one worker, and the run ends on short modules rather than with one
worker in a long one and the others idle. A module longer than a worker's
whole share is dealt out in pieces, case by case in turn, and each worker that
takes one sets the module's fixtures up for itself. A module with no entry in
the record (below) comes before all others, since it can be a long one under a
new name. `addopts` also passes `-rfEs`: the summary `pytest` gives by default, failures and errors, with
every skipped case and its reason added.

**Outside CI, the type check and every run of `pytest` go through
`gate-run`**, because whole suites and type checks on top of each other can
exhaust a machine that several agents work on: a suite starts some hundreds
of containers within minutes, and a type check can hold 11 GiB. It goes in
front of the command as it stands, so the outer `timeout` counts the run and
not the wait:

    mise x uv -- uv run gate-run <command>

It starts the command once the machine has room for it, whichever checkouts
the others that run are from. What a command may come to take is read off its
command line: a run of `pytest` by its workers, so one with `-n 0` is a
quarter of a whole suite, and anything else, the type check and a script
among them, as the 11 GiB of a type check. The room is the memory and the cores
that are left once the commands that run have taken all that they may, and
nothing starts while the machine stalls, which is while much of the time some
process waits for a core or for memory. One that waits for a disk holds nobody
up. This is no promise that memory never
runs out: it does not cover many commands at once that each take more than
their need, nor what grows outside the queue after they have started. A command
that there is no room for is passed by smaller ones that came later, until it
has waited ten minutes. So a
small machine runs one after another, and a command alone never waits. While it
waits, `gate-run` says for what, and what runs. The module docstring of
`kluster.scripts.gate_run` has the whole rule. The rest of the gate is light
and is run as it is, and so is all of CI, where each job has a runner to
itself.

CI's gate runs the suite in parts side by side, one job each, and
`--part I/N` is the part a run takes, counted from zero:

```bash
timeout 900 mise x uv -- uv run pytest --part 0/5
```

What each module takes on a hosted runner, its seconds and the images it runs,
is recorded in `tests/module-record.json`, with the seconds each image's pull
takes. The modules are given out by it, the longest first, each to the part
that then has the least (`falls_to` in `tests/suite_parts.py`), an image
counting once in each part that has to pull it. The split is a function of the
checkout alone, so every part of a run makes the same one. **The record
decides how the work is shared out, and never what runs**: the modules are
those the checkout has, one with no entry counts as the short modules do at
the mean, and one that is gone counts for nothing. So a new module is in
exactly one part from the day it is written. A module goes whole, so what its
cases share is set up in one part only, and a part that collects nothing fails,
`pytest`'s own exit 5. How many parts there are, and why, is [ci.md](ci.md) §3.

**The record is written again after a change that adds or takes away minutes
of cases, that renames or splits a long module, or that has a module run an
image it did not**, once the change has
run in `checks.yml`. Each part prints what its modules took on a line of its
log, and this reads every such line of a file. The logs of a few green runs,
one after another in it, even out the two speeds of runner (below):

    gh run view <run> --repo Aetf/kluster --log >> .claude/parts.log
    timeout 60 mise x uv -- uv run pytest --record-modules=.claude/parts.log

Where two branches wrote it and conflict, either side will do.

`tests/test_state_roles.py` skips where the Postgres image it runs is
not local, and runs on CI as it does on a workstation, because
`checks.yml` pulls that image before the tests ([ci.md](ci.md) §3), apart from the
tripwire on each of its workarounds, whose verdict is the runner's:
where the podman or pasta it runs on no longer has the defect a
workaround answers, that tripwire fails on CI and skips anywhere else.
The cases of `tests/test_monitoring.py` that run the backup and restore
scripts skip where podman is not on `PATH`, because the `/bin/busybox`
each script runs under is read out of its pinned image with podman
(`tests/image_busybox.py`); on CI's runner, which has podman, they fail
instead.

Every image a case pulls is in the census of `tests/pinned_image.py`, and
`pulled`, through which every case pulls one, refuses an image the census
does not hold, naming it. On CI the `Images` step of each part pulls the
images its modules run before the run, with `pytest --pull-images --part`,
which pulls and exits without collecting a case, so each case finds its images
local rather than pulling them beside the workers' containers
([ci.md](ci.md) §3). Which those are is in the record as well: a case that
asks for an image has it on its module's entry. An image no module is recorded
with, as a new one is, is pulled in every part. **Where a module runs an image
its entry lacks, the case pulls it in the middle of the run**: one such pull at
a time, beside the workers' containers. That can run past the pull's bound, or
past the case's while it waits for its turn, and the case then fails with a
note that says to write the record again. On a
workstation, a case pulls an image that is not local itself, under
`pulled`'s bound.

`tests/test_operator_updates.py` holds the tripwire of the layer in
`components.monitoring.operator_updates`. It runs the VictoriaMetrics
operator image the cluster runs against the control plane's API server in
containers (`tests/control_plane.py`), with the `kube-controller-manager`
of the same Kubernetes release running the workload controllers beside
it, and skips and fails as the cases above do. It pulls the server's
images, the controller manager's and the operator's, each by its digest
(§7, item 4), the operator's pinned in `tests/pinned_image.py` beside
the census. No case judges by elapsed time: one pass takes every case's
resource through its two generations and waits, each time, until the
operator reports each generation reconciled,
`status.observedGeneration` at the generation with
`status.updateStatus` at `operational`, which the operator writes once
the workload is ready, and the harness's `READY_TIMEOUT` is a
stop-loss on that wait. Its case of the defect is a workaround's tripwire in
the sense of §8, "What one release does and the next stops doing is not
held": it holds the operator leaving a removed field on the workload, and it
turns red on the release that stops doing so, which is when the layer goes.

A coroutine that never resolves its futures hangs forever instead of failing,
and the run is bounded twice against that, at two scales:

-   **Per case**, by `pytest-timeout`, configured in `pyproject.toml`
    (`[tool.pytest.ini_options]`). A case that hangs fails by name, with the
    stack it hung in — a frame waiting on a future is a hang, a frame doing
    work is a stalled machine — and the run goes on to a summary, so one
    hung case costs one red line rather than the whole report. The signal
    method is the configured one because it is what lets the run continue;
    the thread method ends the process after a stack dump, with no summary,
    which is the same blind result as a kill from outside. A worker runs its
    cases on its main thread, so the signal reaches them there as it does in
    a run without workers, and the worker goes on to its next case. The
    bound is a hang guard, an order of magnitude above every case it
    bounds: under the four workers the slowest take about 4 s. On a
    machine loaded four times over -- twelve busy processes beside the
    workers on four cores -- the slowest take 8–12 s, five times under it.
    A case that starts the pinned `pulumi` CLI carries a bound of its own
    instead, set from measurement, because its duration grows with the
    machine's load (§8).
-   **Around the run**, by the outer `timeout` above, for what a per-case
    bound cannot reach: collection, and a process still alive after the
    summary is printed. A kill there ends with status 124 and no summary,
    so the bound is a hang guard the ordinary run never approaches rather
    than a budget: about three times the suite's duration on the slower
    class of GitHub's hosted runners. CI runs the suite in parts alone,
    each on a runner of its own, so that duration is read as the sum, over
    the parts, of each part's `Tests` step on that class, from green runs of
    `checks.yml`, and read again from that record when the suite outgrows
    it. One run's steps are no such sum, since its runners can be of either
    class. Runs of the whole suite on one runner fell into two
    classes, and the `Types` step, one `basedpyright` process, split the
    same way, so the classes are read as two speeds of machine rather than
    as load: as of 2026-12-01 the faster ran the suite in 683–987 s, median
    813 s, and the slower, about a third of the runs, in 1070 s to past
    1200 s, median 1121 s, which puts the bound at 3600 s. A part carries a
    bound of its own, 900 s, by the same rule over the longest part. The
    `Tests` step of `checks.yml` prints the runner's CPU model, which turns
    that reading into an observation, and through `--durations=30`
    the slowest cases and setups.

The outer number is carried wherever the gate's command is written out,
and the per-case number lives in `pyproject.toml`, apart from the
real-CLI cases' own, which live beside them (§8).
`tests/test_gate_command.py` holds every launch of `pytest` it finds to one
form, timed and through `mise`, and every launch of the whole suite to one
number. What CI executes it finds by definition: every launch it knows
the spelling of — `pytest` or `py.test` as a word or at the end of a path,
or `-m pytest` — in any workflow or local action, today the parts' `Tests`
and `Images` steps of `checks.yml`. **No job that reads a secret launches
it**, and none whose token does more than read the repository: the suite
runs images that wait for no release age
([threat-model.md](../threat-model.md) §2.5), several as files copied out of
them, and the same module holds every job that launches `pytest` to that.
So the workflow that regenerates the bridged SDKs, which holds an App's
token, leaves the suite to the `checks` of the head it pushes
([ci.md](ci.md) §3). A workstation has no such line: there the gate runs
the same images and files as the user who started it, beside every
credential that user reads (threat-model.md §3.3). The prose it reads is a
named set of documents, each read whole — AGENTS.md, README.md and this
one, the ones that write the command out. Any other document points at
one of those rather than writing its own. A run aimed at part of the
suite, such as a drill's (§5) or one of CI's parts, is not the gate and carries its own number,
and so do the launches that run no case:
`pytest --pull-images`, whose number is its step's, and
`pytest --record-modules`.

### 1.1 A test process reaches none of the operator's credentials

The Pulumi stack passphrase and the backend URL are materialized by
`mise.toml`, into `PULUMI_CONFIG_PASSPHRASE` and `PULUMI_BACKEND_URL`, out
of files rather than out of the caller — so each wins over anything set on the
command line — and an operator's shell may export an account root besides,
which is the third layer of the chain that finds one (credentials.md §2). A
`pytest` run started the way above therefore carries live credentials whether
the suite wants them or not. That matters because **Pulumi prints a resource's inputs when an
assertion about it fails, and a provider's inputs include its credential**:
the first failing assertion in a suite that declares a provider renders
whatever the environment was holding into the report.

`tests/root_credentials.py` is the whole mechanism, and `tests/conftest.py`
applies it at import. Deliberately not through a fixture, not even one every
suite gets without asking: the earliest a fixture can run is the setup of the
first test, by which point every test module has been imported, so a suite
that read a variable while being collected would still have seen the
operator's value. It is anchored in `tests/conftest.py`, so it covers the
suites under `tests/` — which is all of them, and no `conftest.py` sits
above that one.

-   **What is masked** is every variable an account root can arrive in, read
    off `masters.ROOTS` rather than listed a second time, together with the
    other variables `mise.toml` lists under `redactions`. A root added to that
    register is masked by that addition alone.
-   **What is not masked** is `PGSSLROOTCERT`, `PGSSLCERT`, `PGSSLKEY`,
    `KUBECONFIG` and `KLUSTER_KDBX`, named in
    `root_credentials.UNMASKED_PATHS`. Each carries a *path* to credential
    material rather than the material, so a failed assertion would render a
    path, which discloses nothing. A path is what a process follows to the
    material, though, so the file layer's closure below removes them from
    the process instead. Every key `mise.toml` sets has to land in one of
    the verdicts of `root_credentials` — masked, a path, or a
    tool's setting — which is what makes a new one a decision somebody takes
    rather than an omission nobody sees.
-   **A suite that needs a value asks for a fake one by name**, with
    `root_credentials.fake_credentials('KLUSTER_B2_KEY')` as a context manager,
    or `root_credentials.fake(name)` for the value on its own. The value is
    derived from the variable, so a value that does reach a diff identifies
    what it stood in for and says that it opens nothing. A name that carries
    no masked credential is refused, because setting one would be relying on
    a protection that is not there. The exception is a case whose subject is
    the literal text of a credential — what a child process was handed, which
    layer answered — where the literal in view is the point and a derived
    value would hide it (`style/python.md`, "Not too DRY").
-   **A suite that needs one and does not ask** meets whatever the code under
    test raises for an unset variable, which names the variable it wanted.
    Nothing this masks reaches a stack program anymore: a provider credential
    is a secret in its own stack's configuration (credentials.md §1 rule 6),
    which a suite supplies with `pulumi.runtime.set_all_config` and which this
    mechanism has no part in.

**The environment is one channel of the chain; the desktop secret store and
the file layer are the others, and each is closed too.** An account root and
the operator passphrase are looked up in the desktop secret store, then in a
file under the checkout's own `.credentials/`, and only then in the variable
(`kluster.lib.acquisition`, credentials.md §2), and a `credentials` command
writes the store as well as reading it: `generate` and `recover` of the
operator passphrase, `root remember`, `kit password remember`.
`KLUSTER_KDBX` names the operator's real kit (credentials.md §2.1) and is
all that leads a case to it, so the closure below removes it.

-   **The store is closed for the whole session.** `tests/conftest.py`
    installs a `keyring` backend that refuses every call — what a machine
    with no store looks like, which every caller already handles — as a
    session-scoped fixture every case gets without asking. It is in place
    before any other fixture is set up and until the last is torn down, so a
    module's fixture that runs between two cases meets it as the cases do. A
    case run on a workstation can therefore neither read the operator's
    store nor replace a value in it with a placeholder. A case that needs a
    store installs the in-memory one from `tests/memory_keyring.py` over it,
    for its own length, and the end of that block puts back the store the
    enclosing block installed. No block asks `keyring` which store to put
    back, since asking resolves the machine's own wherever none has been set:
    `tests/test_harness_isolation.py` holds both, against a stand-in for that
    store which records being resolved.
-   **The file layer is closed for the whole process, from before the first
    test module is collected.** `kluster.lib.workstation.slots` is the one
    place a checkout's `.credentials/` is formed: `workstation.directory()`
    goes through it, and so does every reader handed a checkout.
    `tests/conftest.py`'s `pytest_configure` replaces it through
    `tests/file_layer.py`, and its `pytest_unconfigure` puts it back. Asked
    for the checkout the process runs from, the replacement answers
    `file_layer.CLOSED`, `/dev/null/.credentials`; asked for any other
    checkout, it answers that checkout's own. The same step removes the path
    variables above, so a process a case starts cannot follow them in
    either. Collection is what makes it this early: building the
    `credentials` parser, as a parametrization over its commands does,
    computes the client bundle's directory for an option's default.
-   **The two slots outside the checkout are closed with it**: the
    workstation's kubeconfig and its talosconfig (credentials.md §4.4),
    whose paths `kluster.lib.workstation.kubeconfig` and `talosconfig`
    alone form. The same step replaces both functions, and while the
    environment names the file the process received, each replacement
    answers a path below the device file: `file_layer.KUBECONFIG_CLOSED`,
    `/dev/null/kube/kluster`, and `file_layer.TALOSCONFIG_CLOSED`,
    `/dev/null/.talos/kluster`. A case that points the environment at a
    directory of its own is answered there, because that file is the
    case's: `HOME` for the talosconfig, and for the kubeconfig
    `XDG_CONFIG_HOME`, or `HOME` where that variable is unset. That is how
    a case about the `credentials derived sync` that writes them asks for
    one.
-   **What a case meets is a checkout with no file layer and no way to make
    one.** For reads, that is what every workspace and every CI run already
    is: each slot is absent, and each reader takes the branch it takes on
    such a machine. The chain passes over the file to the variable and the
    prompt, `KdbxStore.from_env` refuses because no variable names the
    kit, and the operator passphrase is refused as
    `EnvironmentRefused`, naming its slot. A write is refused by the
    operating system, which makes nothing below a device file, for root as
    for anyone: it fails as an `OSError` naming a path at or under
    `/dev/null`. Refusing the write rather than taking it somewhere shared
    is what keeps one case's write from becoming the next case's read.
-   **A case that needs the layer asks for `credential_files`**, which makes
    the running checkout's slots the case's own `tmp_path / '.credentials'`
    for its length — for every reader, the ones handed that checkout
    included. A fixture wider than a case opens the same block,
    `file_layer.opened`, on a directory from `tmp_path_factory`. Blocks end
    innermost first, and the end of one puts back what the enclosing block
    had opened, the closed layer outside every block, without resolving the
    checkout.
-   **A case whose subject is a checkout makes one of its own**: it points
    `workstation.repo_root` at a directory under `tmp_path`, or hands a
    reader a checkout it built there, and that checkout's layer is open
    because it is the case's own rather than the running checkout's. That
    is the form for a case about the checkout itself — its root, its
    committed files — and for a component that writes into the checkout's
    layer and names what it wrote relative to the checkout, as the
    `physical` stack's libvirt transport does (`tests/test_homelab.py`,
    `tests/physical_installation.py`).
-   **The live tier is the exception, declared where its opt-in lives.** A
    drill opens and rotates the operator's kit, which is wherever
    `KLUSTER_KDBX` names it, so `tests/live/conftest.py` holds every drill
    inside `file_layer.live()`, which hands that variable back as the
    process received it. The kit is the one credential a drill reads, so
    the running checkout's `.credentials/`, the other path variables and the
    two client files stay closed there. Nothing is
    collected from there without `RUN_LIVE_DRILLS=1` (§5).
-   **What it does not reach** is a resolution outside the test process's
    own code: a process a case starts that imports `kluster` finds its own
    checkout from its own copy of the package, and its own client files from
    the environment it was handed. Today's instances are none:
    the children that import `kluster` are handed a checkout under
    `tmp_path` or a working directory, or run an installed copy with no
    checkout around it (`tests/test_machine.py`).

`tests/test_harness_isolation.py` holds the closed layer in a child run whose
running checkout the case made itself, under its `tmp_path`, with a copy of the
package and a decoy in each slot. The child resolves a slot while it is
collected, reads the layer from a module's fixture and from cases, writes to
it, and starts a process that follows the environment toward it, and no decoy
comes back from any of those or is changed by them. A case in it that asks for
`credential_files` writes and reads a layer of its own, the layer is closed
again after that case, and inside `file_layer.live()` the decoy kit's path
comes back while the layer stays closed.

**Each channel is closed where it is first reached.** A variable can be read
while a module is being *imported*, before any hook or fixture has run, so the
environment is stripped when `tests/conftest.py` is imported. A slot is first
resolved while the test modules are collected, after that import and before
any fixture, so the file layer is closed in `pytest_configure`, between the
two. The store is only ever reached from inside a test, so a fixture is early
enough for it — ordinary work rather than a place where the mechanism has to
be unusual.

The masking and the closed store cover the live tier too (§5): a drill reads
its credentials from the kit, never from the ambient environment, and the
file layer is the one channel opened for it.

### 1.2 Nothing a case starts outlives it

**A process a case starts goes through `tests/process_sessions.py`.** It
starts the command as the leader of a POSIX session of its own, and every
way out of the call -- a clean exit, a `TimeoutExpired`, an assertion, the
case bound, a `KeyboardInterrupt` -- kills every process in that POSIX
session and waits until each is gone. `run` is `subprocess.run` with the
output captured, whose `check=True` failure carries what the command said --
its stderr, or its stdout where stderr is empty -- as a note, since nothing
else would show it; `started` is a block that owns the command between its
start and its end, for a case that reads the command's output as it runs or
signals it. What the helper bounds is its own waits: `run`, and a
`Command`'s `wait` and `communicate`, take a `timeout=` with no default, and
the end waits at most `KILL_TIMEOUT` for each process to go. Setting each
`timeout=` below the case bound is the caller's part (§8). A read of the
command's output inside a `started` block is bounded only by the case bound,
whose failure unwinds through the end, unless the case bounds that read
itself.

The POSIX session is the unit because it is the one grouping every command
here keeps. A process group is not: the `pulumi` CLI starts each plugin in a
group of its own, and only a living `pulumi` closes them, so a `pulumi`
killed at its bound leaves its language host and its dynamic provider
running, the provider for good. Nor can the plugins be found as
descendants: a killed process's children pass at once to a parent the
case does not hold, so the tree the case started falls apart at the very
kill that needed it. Nothing leaves a POSIX session except by calling `setsid()`,
and Linux does not hand a session's id to another process while one member
lives, so the helper selects by membership alone: never by name, command
line, user or group. A process outside the POSIX sessions it started --
another worker's, another agent's gate, the operator's shell -- is never
signalled. `tests/test_process_sessions.py` holds each way out, the helper's
precision, and the premise that the CLI's plugins stay in its session, so a
release that moves them out fails naming the premise.

What it does not reach is, by definition, anything outside the POSIX session
of a command it started, and anything at all once the test process can no
longer run a `finally`. Today's instances:

-   **A descendant that calls `setsid()`.** `ssh`'s `ControlPersist`
    master is one: it backgrounds itself in a session of its own. Its
    connection stays behind in the session, as the `ProxyCommand` that
    carries it, so `tests/test_ssh_pin.py`, which makes one, holds the
    session of the login that made it open until the case ends, and takes
    the master itself down with `ssh -O exit`. The CLI's plugins call no
    `setsid()`.
-   **A process code under test starts through a runner of its own** --
    `pulumi_cli.run_pulumi`, `github_secrets.run_gh`, the client tools
    `state` and `table` run, and the `kubectl proxy` of
    `perf.cluster.proxied`. The runners keep `subprocess.run`'s kill of the
    child alone, and the proxy is stopped by the block that started it, on
    every way out that runs a `finally`. `manual_run.started_leaving_sigint`
    kills nothing: its child is the one to answer a ^C, so the end of its
    block waits for the child, with no bound. A case that enters that block
    in the test process kills the child before an exception leaves the
    block, and gives the child a lifetime of its own, which ends one left by
    a test process killed outright. The container the dispatch script's
    `Products.remove` starts is another: it carries `--rm` and none of the
    name, the label and the `--timeout` a case's own container has (below),
    so the label census does not list it, and it ends with the `find` it
    runs. The process `drill.kept.Holder` leaves behind is another: code
    under test forks it into a session of its own, so that it outlives
    the drill. A case that starts one ends it by its process id and
    start time (`drill.tools.stop_left`) on every way out that runs a
    `finally`, and one left by a test process killed outright ends by
    itself, once the time the case gave it is over or its directory is
    gone.
-   **The test process killed outright.** SIGKILL, or the outer `timeout`'s
    SIGTERM (§1), which Python turns into no exception, runs no clean-up.
    And because each command leads a group of its own, the outer `timeout`'s
    signal to the run's process group no longer reaches it, as it reaches a
    command that shares the run's group: a shell blocked on a FIFO outlives
    such a kill. That is the price of the per-case guarantee, and the outer
    `timeout` stays the hang guard for what the per-case bound cannot reach.

**The case bound is one shot.** `pytest-timeout` arms its alarm once per case,
over set-up, call and teardown, and its handler raises a failure inside
whatever the case was doing. Landing in a block, that failure unwinds through
the end, whose waits are bounded, so the case fails by name and the run goes
on to its summary. The end runs a second time in a `finally` of its own, for
an alarm that lands inside the first. After the alarm, the rest of the case's
teardown runs with no bound at all, so a fixture that keeps a process keeps
it inside `started`, and every other teardown wait carries a `timeout=` of
its own.

**A command a case starts reads only the stdin the case hands it**, and
`/dev/null` otherwise: never the test process's own, which under `-s` is a
terminal. A fake reads its stdin only where the tool it stands in for does.

**A container a case starts carries `--rm`, a `--timeout` at the run's outer
bound, and the test label**, `--label kluster-test=<module>`. A started
container's processes are the container service's rather than the case's:
its `conmon` ends the container at its `--timeout`, and `--rm` removes it
then, so it is the one kind of process that ends by itself however the test
process ends, and the label is the census of what is left,
`podman ps --all --filter label=kluster-test=<module>`. The exception is a
pasta a case has stopped. The tripwire on the pasta workaround in
`tests/test_state_roles.py` stops the pasta of its module's reused box with
SIGSTOP and resumes it on every way out, and a watchdog resumes it once the
test process is gone. A SIGKILL that reaches the watchdog before it can, such as
a SIGKILL of the control group the two share, leaves that pasta stopped, and
pasta, once stopped, does not end with its container: it keeps the box's
port, listening and never serving, until something kills it.

**A container created and never started does not end by itself.** The
`--timeout` counts from the start, and `--rm` acts when the container ends,
so neither reaches a container left in the `Created` state: a
`podman create` whose `podman start` never ran, or a `podman run` killed
between creating the container and starting it, such as at the bound on that
command. What removes one is the teardown of the case that created it, which
removes by the name the case gave it every container it named, whatever
state each is in, with `--force` passing over one already gone. That
teardown is `removing` in `tests/process_sessions.py`, a block entered with
the names before the command that creates them, which on every way out
attempts the removal of each name, whatever the removal of an earlier one
raised. **A container is created only under such a block**: `started`, and
`run` through it, refuse before anything starts a `podman run` or
`podman create` that names no container, or names one no `removing` block is
armed to remove (`_refuse_container`). They also refuse an option between
`podman` and its verb, whatever the verb, since past one the verb's place is
not read: a global option goes after the verb, and `podman version` stands
in for `--version`. A command is read from its first word named `podman`,
behind a wrapper such as `timeout` or `env` as well as bare; a podman inside
a shell's command string, `sh -c '…'`, is not read; and an option is read
wherever it sits in the command, so one written after the image, which
podman hands to the container, passes for one podman obeys. The refusal
sits in the helper rather than in a module's fixture, so it holds every
module that creates a container through the helper, in a fixture of any
scope as in a case, and ruff holds every start outside the helper to a
reason at the call, below. Nothing in the suite removes a `Created`
container once the test process can no longer run a `finally`; the label
census lists each one, in the `Created` state.

**A container a case creates keeps its output in a file of its own**: it
carries `--log-driver=k8s-file`, `LOG_TO_FILE` in
`tests/process_sessions.py`, whatever the host's default driver is.
`podman logs` reads back what the log driver kept, and the `journald`
driver keeps only what the journal did not drop. The journal rate-limits
per unit, and every rootless container's `conmon` sits in the user's
`user@<uid>.service`, so all of a run's containers share one budget, and a
full parallel run spends it: a suppressed line never reaches
`podman logs`, and a wait for it ends only at its bound. The same check
that refuses an unarmed container refuses a `podman run` or
`podman create` that does not carry that driver, or names another beside
it, so a case cannot leave the option out. It refuses any `--log-opt` as
well: a `path=` moves the file out of the container's storage, where the
container's removal does not reach it, and a size cap truncates it. A
case may read an application's own log file inside the container instead
of `podman logs`, as `tests/test_apps_jellyfin.py` reads its server's; the
container carries the driver all the same.

**A container a case starts mounts no named volume.** A named volume outlives every container
that mounts it and holds one of the host's podman locks until something
removes it by name, which a killed run never does. A directory two
containers share is an anonymous volume of one of them, which the other
mounts with `--volumes-from`: podman removes an anonymous volume with the
last container that mounts it, the removal `--rm` makes at the container's
`--timeout` included. `tests/test_state_roles.py` does so for the directory
its box shares with the pooler, and holds that a box whose run was killed
leaves no container and no volume once its containers have ended.

**A container that another depends on is not removed by its own `--rm`.**
`--network container:<name>` makes the container that joins a dependent of
`<name>`, and podman refuses to remove a container while a dependent of it
exists, the removal `--rm` makes included (`removeContainer` in podman
6.2.0's `libpod/runtime_ctr.go`). So where a run is killed and the
container `<name>` ends first, as it does when the two carry one
`--timeout`, it stays, in the `Exited` state, until something removes it by
name. A network namespace joined by its path, `--network ns:<path>`,
records no dependency. So every case that shares a container's network joins
it with the options `joining` in `tests/pod_containers.py` gives, once that
container runs: each container's `--rm` then removes it whichever ends
first, and a teardown may remove them in any order. The check that refuses
an unarmed container refuses a `podman run` or `podman create` that joins a
network by a container's name, and its message names `joining`. It reads an
option wherever it sits, so a `--network container:<name>` written after the
image is refused too, though it is an argument of the container's own program.
What the two containers still share is the namespace alone, and not the hosts
file and the resolver file, which a join by name takes from `<name>` unless
`<name>` has `--network none`. `--volumes-from` records no dependency either:
podman lists as one each container whose namespace a container joins and each
it `--requires` (`Dependencies` in podman 6.2.0's `libpod/container.go`).

**A stream a case copies into a container, `podman cp -`, is read to its
end from podman 6.0.0 on.** `tarfile` pads an archive with zeros to a whole
record, past the two blocks that mark its end. The copier podman hands the
stream to is buildah's, and before buildah 1.44, which podman 6.0.0 is the
first to carry, it exits at those two blocks. podman then fails the copy
with `broken pipe` if it has not written the padding yet
(containers/buildah#6573). CI's podman is the one `mise.ci.toml` pins, a
later release than that. A workstation runs its own, and on an older one a
case that copies a stream in fails now and then with `broken pipe`, which
says nothing about the change.

**A remote podman reports a failed copy into a container by its status
alone**, as `copying to container: 500 Internal Server Error`: its client
drops the body of the answer, which holds the cause
(`CopyFromArchiveWithOptions` in podman 6.2.0's
`pkg/bindings/containers/archive.go`). A local podman, as CI's is, prints the
cause. The podman service logs the cause at level `info` before it answers.
Where the service is the user's `podman.service`, whose unit sets that level,
this reads it, on the machine the service runs on:

    journalctl --user -u podman.service --since '<when the case began>' --grep 'Request Failed\(Internal Server Error\)'

The words in the parentheses are those of the status that the client printed:
`Not Found` for a 404, `Bad Request` for a 400. Read the line before anything
else, and put it into the report of the failure. The journal keeps it until
newer lines push it out, sooner the more the host logs:
`journalctl --user -u podman.service --lines=+1` prints the oldest line it
still holds. A line that the journal suppressed under load, as the paragraph
on the log driver above has it, is not there at all. A retry of the copy is
no answer to the failure, since it leaves the cause unread.

**A case that gives a process a port of the host takes it from
`tests/held_ports.py`**, whose `held` is a context around the start. The
process may be a server that takes its port by number or a container
published on it, which names the port,
`--publish ADDRESS:<port>:<container port>`, rather than have podman
pick one. A port read off a bind of port 0 and then released belongs to
nobody until the process binds it: in between, the kernel can hand it to
anything that binds port 0 or connects out, `pulumi`'s servers among
them, and podman picks a port that way too (podman#19048). A held port
stays bound by the case until the process listens on it: the context
ends once a server answers, or once the `podman run` has returned. The
process has to set `SO_REUSEADDR` on the socket it listens on, as pasta
does, or its bind is refused beside the hold. A server that takes port 0
itself and says which port it was given needs no held port.

**A call that starts a process any other way says why at the call**, the
way any lint exception does: `# noqa: TID251 -- <reason>` on the line ruff
reports. `tests/ruff.toml` extends the root configuration with ruff's
`banned-api` rule, `TID251`, over the ways to start a process that it
lists, by the name an import resolves each to: `subprocess`'s, the `exec`,
`spawn` and `fork` families of `os` with its `system` and `popen`, `pty`'s,
`asyncio`'s `create_subprocess_*`, the `Process`, `Pool` and `get_context`
of `multiprocessing`, the `ProcessPoolExecutor` of `concurrent.futures`,
and the `Popen` of `psutil`. So `ruff check` refuses each use under
`tests/` of such a name reached through its module -- a call, a value
handed on, a type -- unless its line carries a reason, and RUF100 refuses
a reason that suppresses nothing. A way the list does not name is under
the rule all the same, and the change that first starts a process that
way adds it to the list.

Two shapes escape the list, and review holds them to the rule instead. A
method of an event loop, `subprocess_exec` or `subprocess_shell`, is
reached through a value rather than an import, so no banned name covers
it. And a banned name imported by member is reported at the import and not
at the calls made through it, where one reason would excuse every one of
them: so a banned name is imported by its module, never by member, and
review refuses a `noqa: TID251` on an import line.

The reason names what the helper cannot do there. Today's instances: a
stand-in for the runner code under test calls, which takes that runner's
arguments; a device stand-in answering on an event loop the helper would
block; a case that reads a session after its leader has died; the outer
run of the helper's own test, which must not depend on what it checks; the
process outside every session that the helper's own test holds it leaves
alone; and the helper itself, whose one start is the rule's own and whose
functions name the `Popen` type, which starts nothing.

**A case that takes its owner's read, write or search permission off a
directory gives it back in its own teardown**, on every way out: a
`finally` opened right after the permission is taken, or a fixture's
code after its `yield`. A directory left without its owner's
permission is one `rm -rf` cannot empty, so the run's
`--basetemp` directory would fail a removal by hand. When `pytest`
removes an old one, it gives the permission back first, as the removal
of a dispatch's directory does ([dispatch.md](dispatch.md) §1.2); a
removal by hand does not.

## 2. Writing Tests

A suite that declares resources starts from `tests/mock_monitor.py`, which
carries the three pieces every such suite needs. It is a named module rather
than a `conftest`, because test modules import it and `conftest` is not a name
an import can aim at.

-   `Recorder` is a `pulumi.runtime.Mocks` that invents nothing: it answers
    each registration with the resource's own inputs and an id built from its
    logical name, and remembers every declaration -- its type, its inputs and
    the provider instance it was registered against.
-   `run_with` points the runtime at a monitor and hands it back, through
    `set_mocks`, which builds each run a fresh registration queue.
-   `declaring` is the barrier. Declaring a resource only schedules its
    registration, so without it the monitor has seen nothing and every
    assertion about it passes vacuously.

What a suite writes for itself is only the part that is its subject: an output
the provider computes that the inputs do not carry, and the answer to an
invoke.

**What two test modules share lives in a named module, and no test module
imports another.** A test module is a file `pytest` collects, a `test_*.py` or
a `*_test.py` (its default `python_files`). A helper, a fixture's body, a fake
or a table that two of them share by import goes into a module under `tests/`
named for what it holds, which `pytest` does not collect, and each of them
imports that: `mock_monitor`, `workflow_files` and `memory_forge` are the
form. A fixture `pytest` hands a case without any import may live in a
`conftest.py` instead. The rule is about the import, not what it fetches, so
any module that imports a test module breaks it, a helper module included.
Two things make such an import wrong even where it works:

-   **It reaches the module `pytest` collected by an accident of layout.** A
    test module is `pytest`'s to import, under the name its import mode gives
    it. In the default `prepend` mode, which `pyproject.toml` leaves in place,
    that is the file's bare name: neither `tests/` nor `tests/live/` is a
    package, and `pytest` puts each directory it collects from on
    `sys.path`. So `from test_x import …` binds the module `pytest`
    collected only because the two names coincide. Under
    `--import-mode=importlib` the name is `tests.test_x`, and the same
    statement loads a second copy, its module-level code and state
    included. A helper module is imported by the suites alone, under the one
    name they spell, so there is one copy of it in any mode. Both
    directories put their modules at the top level, which is also why no
    two helper modules across them share a name.
-   **It brings the whole module for one name.** Importing a test module
    runs all of its module-level code, its imports and its tables, for the
    one name the importer wanted, and a `test_` function the import names
    is collected in the importer and runs a second time there.

`tests/test_suite_imports.py` holds the rule, and the unique names, over every
module under `tests/`.

**A case reads a committed `Pulumi.<stack>.yaml` through the
`committed_stack_files` fixture**, asking for it as a parameter, its own
or that of a fixture it uses. What it hands back is the files'
directory, the project's name that prefixes each configuration key of
its own, and each file's text and parsed `config`, so no case parses a
stack file or derives the prefix for itself. The fixture is a plugin
module of its own, `tests/committed_stack_files.py`, which
`tests/conftest.py` loads. The project file `Pulumi.yaml` is not a stack
file, and a case reads it as it reads any other file.

**A test module does no work as it is collected.** Every worker imports every
module of the run to collect it, so what one does at its own level is paid
once for each worker and not once: a package walked for a census, a key drawn,
a large file parsed, for the parameters of a case. Such a census is a
module's fixture, and one case goes over what it holds, naming the member
that fails. A list that costs nothing to read is a parametrization as ever.
What the collection leaves in memory costs too, since the garbage collector
walks it at every full pass, so `tests/conftest.py` raises the collector's
threshold.

**An HTTP server a case runs is served through `tests/local_server.py`.** Its
`serving` is a block that hands back the URL. The standard library's own
`shutdown` waits for the server's next look at whether it is to stop, half a
second apart by default, which would be most of such a case.

**An async fixture scoped wider than a case states its `loop_scope`.** In the
strict mode the suite runs in, an async fixture is one decorated with
`pytest_asyncio.fixture`, and `pyproject.toml` sets
`asyncio_default_fixture_loop_scope` to `function`, so such a fixture runs on
its case's event loop unless it names another. One whose `scope` is wider,
such as a module's `applied` run, outlives that loop, so it names its own,
the same as its scope: `@pytest_asyncio.fixture(scope='module',
loop_scope='module')`. Without it, `pytest-asyncio` refuses the fixture only
when a case first asks for it, with a `ScopeMismatch` on
`_function_scoped_runner` that names neither the fixture's module nor the
missing argument. `tests/test_suite_fixtures.py` holds the rule over every
module under `tests/`, a fixture no case uses included.

**A case that makes a Pulumi output is async, on a run of its own from
`run_with`.** An output is a future on the event loop running where it is
made, and outside every running loop on the thread's current one, which a
plain case would take from the cases before it in its worker. So
`tests/conftest.py` unsets the current loop before each case's set-up, and
puts it back after the set-up of each fixture wider than a case, where a
shared loop is made current. A plain case with no async fixture on a loop of
its own is then refused an output in every order, with `There is no current
event loop`, where a loop handed to it would let it pass with outputs nothing
computes. A plain fixture makes outputs on its case's own loop when it asks
for an async fixture there, as `network` in `tests/test_cloud_network.py`
does. For a case on a shared loop, a fixture that makes outputs is a
`pytest_asyncio.fixture` with that `loop_scope`, sync or async.
`tests/test_current_loop.py` holds this in a child run.

### 2.1 Example Test

Create a file named `test_*.py` (e.g., `test_network.py`) in the `tests`
directory.

```python
from typing import Any

import pulumi
import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_with

from kluster.components.cloud import CloudNetwork


class Cloud(Recorder):
    """What the account decides: the prefix it assigns, and its service catalog."""

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'oci:Core/vcn:Vcn':
            return {'ipv6cidrBlocks': ['2001:db8::/56']}
        return {}

    def answer(self, args: pulumi.runtime.MockCallArgs) -> dict[str, Any]:
        if args.token == 'oci:Core/getServices:getServices':
            return {'services': [{'id': 'ocid1.service.test', 'name': 'OCI Object Storage', 'cidrBlock': 'oci-os'}]}
        return {}


# Must be an async fixture: `set_mocks` needs the test's running event loop.
@pytest_asyncio.fixture(autouse=True)
async def monitor() -> Cloud:
    return await run_with(Cloud(), stack='physical')


@pytest.mark.asyncio
async def test_the_subnet_is_carved_from_the_assigned_prefix(monitor: Cloud) -> None:
    async with declaring():
        network = CloudNetwork('test-vpc', compartment_id='ocid1.compartment.test')

    assert await network.subnet.ipv6cidr_block.future() == '2001:db8::/64'
    assert monitor.names('oci:Core/subnet:Subnet') == {'test-vpc-subnet'}
```

A case that reads the component's own outputs needs no barrier -- awaiting an
output registers what it depends on. `declaring` is for the cases that ask the
monitor what the run registered.

## 3. Testing Next-Gen Components (RFC-001)

When writing unit tests for components using the `putils.Component` base class
with `async_output`/`resolve` inputs:

### 3.1 What the mock monitor drops, and what it lets through

Three ways Pulumi's own mock monitor answers a registration differently from
the engine matter to a case, and `tests/mock_monitor.py` closes all three by
patching `MockMonitor.RegisterResource` once, at import, before any Pulumi
code runs. Two are things the mock drops that a case may want:

-   **`propertyDependencies`.** During registration the engine is told which
    outputs a resource property depends on; the mock monitor's response drops
    them, so a dependency assertion would always come back empty. The patch
    copies them from the request onto the response.
-   **The resource options.** `import`, `ignoreChanges`, `deleteBeforeReplace`
    and `dependsOn` reach no output at all. The patch keeps each registration
    request on the `Recorder` the run was built around, where
    `Recorder.options_of(name)` and `Recorder.depends_on(name)` read them, and
    every request in registration order in `Recorder.requested`.

The third is something the mock lets through that the engine refuses:

-   **A repeated resource identity.** A URN is a resource's identity, and a
    program that registers one twice is a program the engine stops
    (`Duplicate resource URN <urn>; try giving it a unique name`). The mock
    monitor lets the second registration silently replace the first, so a run
    no engine would accept reads back as a run with one resource in it. The
    patch refuses the second registration as the engine would, keyed by the
    URN the mock computes — stack, project, the parent's type, the type,
    the logical name. That key qualifies by the *immediate* parent's type
    where the engine carries the whole chain, so the refusal is at worst
    stricter than the engine's and never laxer; and, like the engine's, it
    does not carry the parent's *name*, which is why a child's logical name
    carries the `name` of the component that holds it — the rule under
    "Resources and their contents" in
    [style/pulumi.md](../style/pulumi.md).

A suite meets the refusal when one run legitimately wants two of something:
a variant of a component built beside its baseline, to compare the two. The
move is to give the variant a distinct logical name — a builder that takes
the name as a parameter, the way `build_cluster` in
`tests/test_talos_day1.py` does — not to loosen the refusal, because the
engine would stop the same run. A builder that supplies a default component
builds it only when none was handed in: `kwargs.setdefault('cluster',
build_cluster())` builds the default whatever the caller passed, which is a
second registration under the same name.

**A failed RPC or output fails the case that started it, unless the case
received the failure.** The patch raises on the SDK's executor thread, inside
the registration's own task, and a failure there reaches the program through
the refused resource's outputs, which most cases never read, and through the
SDK's wait for its outstanding RPCs, which a real program meets on its way out
and which fails the deployment. A case that does neither would pass with the
failure printed beside it. The same wait awaits every output the SDK still
tracks (`wait_for_rpcs(await_all_outstanding_tasks=True)` in
`pulumi/runtime/stack.py`): the future behind each output, which leaves the
SDK's set when it succeeds or when an output derived from it takes it over,
and stays there when it fails. The wait re-raises every such failure. A
resource the engine reports as failed to register adds none to it: the SDK
resolves that resource's outputs as unknown rather than failing them, and the
program goes on. So an output that failed fails the deployment even where no
RPC carries the failure, as one nothing declared reads does. So `tests/conftest.py` does the wait for every case. Its
`pytest_runtest_setup` hook marks where the case begins on every run `run_with`
started, and its `pytest_runtest_call` hook, once the case has returned and
before any fixture is torn down, so that what is still in flight finishes
under the case's arrangements, has `mock_monitor.fail_on_unreceived_failures`
let every RPC begun and every output tracked since that mark finish and fail
the case with `UnreceivedFailure` from the first failure among them the case
did not receive. The runs judged are every run whose loop is still open: the
ones the case's setup and body started, and a wider fixture's, such as a
module's shared run, at each case on it, each case for the RPCs begun and the
outputs tracked during it, so a registration a task left on a shared loop
makes only after its case has returned is judged at the next case on that
loop. A run's loops are the one `run_with` started it on and each one a
declaration on it ran on, so a case on a loop of its own is judged on the
module's run too. An output belongs to a run when its loop is one of the run's
loops.

**Each failure is judged on its own.** The SDK keeps the run's RPCs, each a
future that holds the RPC's own failure, and a slot for the run's first
failure, which a failure that comes while it is full never reaches; the
judgment reads the futures and not the slot. That is any RPC's failure — a
duplicate URN, a component's refusal reaching a resource's inputs, an invoke
the mock refused — because a real run fails on any. The tracked outputs are
one set for the process, which keeps no order, and the judgment reads each
failed future in it that joined since the case's mark on one of the run's
loops. A failure the case received fails nothing, and a receipt is by root,
the program's own exception under the SDK's `While processing resource: …`:
the one refusal that failed several registrations, or several outputs, is
received once, and a failure of another root is not. `declaring` receives the
failures with the root of what leaves it, and leaves the others as notes for
the hook. A case whose subject is a refused registration receives it with
`the_run_failed_with(<type>)`, which hands back the program's own exception
and receives its root; a case whose subject is a program that refuses at
several places on its own receives every one with
`the_run_failed_with_each(<type>)`, and holds the list it hands back to the
refusals it caught, as a set by identity, or, where a refusal reaches only
outputs the case does not read, holds what it caught to be among them and the
rest to carry the sentence of the one it caught: a bare receipt of a wide
type receives every such refusal, related or not. The SDK wraps a component's
`ValueError` refusal in a `ValueError` of its own, so a case holds what comes
back to the refusal it caught, by identity: a bare receipt of a type that wide
receives whichever such refusal's RPC began first, or any such refusal that
only outputs carry. A duplicate URN beside a received refusal fails the case
all the same. An output the case awaited does not count as receiving its
failure, a registration's or its own: a real program's wait awaits the output
again on its way out, and the hook cannot tell what a case read. So a case that
catches an output's refusal with `pytest.raises` also receives it, with
`the_run_failed_with`.
`tests/test_mock_monitor_failures.py` holds the rule in a child run, on a
case's own run and on a module's shared one.

**A failure the judgment read is not logged as never retrieved.** Reading a
tracked output's failure retrieves it. The SDK leaves other futures of a failed
output unretrieved: an output's task awaits its resources, its value, whether
it is known and whether it is secret in turn, and stops at the first that
fails, so where one exception fails several of them — every output of a
refused resource, and every `putils.async_output` whose coroutine failed —
asyncio logs the rest as never retrieved when they are collected, which can be
cases later, in whichever case is running then. `mock_monitor._ReadFailures`,
on each loop a run has work on, drops that report once the judgment has read
the failure's root. A report made before then lands in the case still running,
its own, and a report of a root no judgment read goes through as before. It is
a workaround for the SDK, kept apart to be deleted whole, and its tripwire in
`tests/test_mock_monitor_failures.py` fails once the SDK's output awaits every
future it was given. That file's child run logs nothing as never retrieved.

**A loop the SDK's mocks gave a thread is closed once the thread has
finished.** Each method of the mock monitor that reaches `_sync_await` —
`Invoke`, `ReadResource` and `RegisterResource` in `pulumi/runtime/mocks.py`
today — runs on an executor thread of the run's loop and first calls the
SDK's `_ensure_event_loop` (`pulumi/runtime/sync_await.py`), which gives a
thread with no loop one of its own and never closes it. When the executor
shuts down, its threads exit and their loops are left to the garbage
collector, which finalizes them in whichever case is running then; finalizing
one whose self-pipe socket was finalized first raises `Invalid file
descriptor: -1` from `selectors`, reported as a
`PytestUnraisableExceptionWarning` in that case. `conftest` keeps each loop the
mocks hand a thread, and once a case's teardown is over closes every one whose
thread has finished, so no loop of a finished thread reaches the collector
unclosed. A thread still running at the last teardown keeps its loop until the
interpreter exits. A loop whose thread is still running, an executor thread
of a module's shared loop between its cases, stays open until the first
teardown after its thread has finished. It is a workaround for the SDK, kept
apart to be deleted whole, and its tripwire in `tests/test_sdk_thread_loops.py`
fails once the SDK closes those loops or gives the threads none. That file's
child run, whose cases each collect what the cases before them left, warns of
no unclosed loop.

**A mocked run starts no callback server.** A real program registers a
resource hook, or a transform a resource's options carry, with a gRPC server
of the SDK's own,
which the engine calls back into when a step runs the hook or a registration
meets the transform. The SDK starts that server the first time a
program registers one, and stops it at the end of the program
(`run_pulumi_func` in `pulumi/runtime/stack.py`, which the SDK's own
`pulumi.runtime.test` decorator ends in too). A run here is declared through
`declaring` and never reaches that end, so each server a run started would be
left running, and a worker that exits with servers running prints
`Error in sys.excepthook` as it goes. The mock monitor calls no hook and
applies no transform, so such a server serves no one. `run_with` hands every
run `mock_monitor._Callbacks` instead, which keeps each hook by name on the
run's `Recorder` (`Recorder.hooks`), and each transform under the token the
registration requests bind (`Recorder.transforms`), one token per transform
as the SDK keys its own table, by the transform itself. A case calls a hook
from there as the engine would, by the names the registration request binds,
which `Recorder.options_of` returns, and calls a transform the same way, with
a `ResourceTransformArgs`, from the list `Recorder.transforms_of` reads off
one registration. That is the one mechanism, and a suite installs no stand-in
of its own. What a transform bound on a chart does to the objects the chart
renders is the engine's to apply, so a case shows that only against the
engine (§8). This is the harness's design rather than a workaround: the SDK's
mocks start and stop the server as a real program does, and it is this
harness that never reaches a program's end. It serves resource hooks and the
transforms a resource's options carry; any other registration fails with an
`AttributeError` naming it. `tests/test_mock_monitor_callbacks.py` holds that
a run binding a hook or a transform starts no server and keeps it.

The `RegisterResource` patch belongs in one place because it does not
compose: a second module capturing "the original" at its own import time would
chain onto this one, and which chained onto which would be decided by
collection order.

### 3.2 Asserting Dependencies via URNs

When Pulumi tracks dynamic dependencies inside `async_output` coroutines, it
recreates dependency instances as `DependencyResource` synthetic resources.
**Do not use object identity (`is` or `==`)** to compare resource dependencies
returned by `Output.resources()`. Instead, extract and assert on their `urn`
strings. Note that `resolve` cannot be used in test code — it raises
`RuntimeError` outside an `async_output` coroutine (RFC-001 Rev 3); await
output futures directly:

```python
# Correct assertion pattern:
deps = await my_component.subnet.network_id.resources()
dep_urns = {await d.urn.future() for d in deps}
assert await vpc.urn.future() in dep_urns
```

### 3.3 Unknown values

An unknown awaited by an `async_output` coroutine aborts it and leaves that
one output unknown. **The abort does not ask which kind of run it is in**, so
a mock run built with `preview=False` reaches it exactly as a `preview=True`
one does; how a run comes to hold an unknown and what the engine does with it
is [pulumi.md](pulumi.md) §1.2. A case about this path therefore names the
value that is unknown rather than the flag the run was built with, and the
`unbuilt` fixture in `tests/test_async_properties.py` is parameterized over
both kinds of run for that reason.

Assert on the output, not on the exception, which `async_output` catches by
design:

```python
from pulumi.output import Unknown

network_id = my_component.subnet.network_id
assert isinstance(await network_id.future(with_unknowns=True), Unknown)
assert await network_id.is_known() is False
```

**How a mock run produces an unknown is not how a real one does.** The engine
reports a create it skipped by setting `unknown` on the
`RegisterResourceResponse`, which the SDK turns into
`resolve_missing_as_unknown` for that resource's outputs;
`MockMonitor.RegisterResource` never sets that field, so the real mechanism is
unreachable from a test. A case models it in one of two ways:

-   **A dependency's `id`.** The mock returns `pulumi.UNKNOWN` as the `id` of
    a resource the subject reads, which reaches the same `Output` state and is
    a fair proxy for one output of one resource.
-   **A declined invoke.** The engine gates an invoke on its dependencies
    having been created and, while one is pending, answers with
    `ResourceInvokeResponse.unknown` set rather than calling the provider. The
    mock monitor never sets that field either; `decline_every_invoke` in
    `tests/mock_monitor.py` makes the run's monitor answer every invoke that
    way, which is the proxy for a lookup the subject awaits through `resolve`.

Neither proxy carries:

-   **Transitivity.** The engine leaves everything downstream of a skipped
    create unknown; the double leaves unknown exactly the property the mock
    wrote, so a case that reads the abort as propagating is asserting
    something the double never modeled.
-   **The meaning of a property the mock omits.** Outside a preview such a
    property resolves as a **known `None`** rather than as unknown:
    `pulumi/runtime/rpc.py` computes
    `known = not settings.is_dry_run() and not resolve_missing_as_unknown`
    for every resolver whose key the response is missing, and under the mocks
    the second half is always true. A case that withholds a property
    expecting an unknown therefore passes in a `preview=False` run without
    ever reaching the abort it is named for.

**A nested unknown reads back as the run's own kind, and it is the double
that makes it so.** An unknown nested in a property the program handed over —
`imageSourceDetails.sourceUri`, say — is read back off the recorder rather
than off an `Output`: the mock deserializes the registration's inputs, and
`rpc.deserialize_property` turns an unknown into an `Unknown` under a preview
and drops the key otherwise. It does that on an executor thread, which the
pinned SDK runs under a copy of the registering context
(`pulumi.runtime._context.wrap_with_context`), so `is_dry_run()` there answers
for the run that `run_with` set up: a preview reads back an `Unknown` and an
update a dropped key, whatever ran before in that context. The pin,
`tests/test_mock_monitor_unknowns.py`, holds two runs of different kinds in
one case, in each order, because one context is where an answer left by an
earlier run would show: the test runner hands each case a fresh one. The
assertion that holds under either kind of run says what the case means
rather than which shape the SDK chose:

```python
assert not isinstance(details.get('sourceUri'), str)
```

That is, no value reached the provider under that key.

## 4. Fakes and the Ratchet

Code that drives an external service is tested against a fake of that service
(the tenancy in `tests/oci_tenancy.py` is the worked example). A fake is
not a stub that returns success; it is the smallest model of the service that
can still tell a correct caller from an incorrect one.

**A fake carries authorization semantics.** It records which principal made
each call, so a test can assert *who* did something and not merely that it
happened. Whether a rotation's sweep runs as the successor or as the
predecessor it is retiring is the whole of one defect — a session that
deletes the key it signs with cannot finish the sweep — and it is only
visible because the fake tenancy records every call under the user and the
key that signed it: either principal leaves the same keys behind.

**A fake carries failure semantics.** It refuses what the real service is
known to refuse: the three-key quota, a user created without a primary email,
a key that does not authenticate for the first few seconds of its life, an
identity layer that will not delete a key at all. Each of these is a subclass
of the fake or a guard inside it, and each exists because the real service
did it once.

**Every live failure teaches the fake.** When a run against a real provider
fails in a way the fake would have allowed, the fix has two halves that land
together: the new behavior is added to the fake, and a regression test
asserts what the code now does about it. The fake change comes before or with
the code change, never after — the point is that the test fails without the
fix.

**The ratchet only tightens.** A behavior, once a fake has learned it, is
never removed or weakened to make a test pass. A test that fails against a
stricter fake is reporting either a defect or an assumption that has to move
into the code under test; deleting the behavior deletes the only record we
have of what the provider actually does. Making a fake *more* faithful is
always allowed, and is how this tier improves.

**What this tier cannot do.** A fake encodes our assumptions about a service.
It can prove the code is consistent with those assumptions; it cannot prove
the assumptions are right, and it never fails for a behavior nobody has met
yet. That class of defect belongs to §5, whose purpose is not to prevent it
but to relocate it out of an operator's bring-up and into a rehearsal.

## 5. Live Drills

`tests/live/` holds drills that talk to real accounts with real credentials
and change real state. They are not collected at all unless the opt-in is
present:

```bash
RUN_LIVE_DRILLS=1 timeout 2400 mise x uv -- uv run pytest tests/live -n 0 -s --log-cli-level=INFO
```

A drill runs under no per-case bound: its duration is the provider's — a
rotation waits for the tenancy to authenticate the key — so
`tests/live/conftest.py` marks every item under the directory
`timeout(0)`, which outranks the bound §1 configures, and the outer
`timeout` on the command above is the only guard a drill runs under. So it
sits above the longest the drills' waits can take while each is still
inside its deadline: the OCI seed drill's `WORST_CASE`, derived beside
its constants, with room above it for the password prompt and the calls
between the waits. `tests/test_gate_command.py` holds the
command's bound above that sum, so a deadline that grows fails there
first.

`tests/live/conftest.py` is the entire mechanism, in its
`pytest_collect_file`, which sees each file of the directory before it is
imported, and there is no marker to keep in sync. Without `RUN_LIVE_DRILLS=1`:

-   **A run that walks into the directory passes over it**, so an ordinary
    `pytest` run neither executes a drill nor reports one as skipped. A
    run that names the directory itself is one of these, and collects nothing
    and exits 5 where it names nothing else.
-   **A run that names a drill is refused**, with a collection error that
    names the variable, whether it names the file or a case in it. None of the
    run's cases runs, those of the other files it names included, because
    a list that passed without its drill would read as the whole of it having
    passed. Where the run names a directory above the drill as well, `pytest`
    drops the drill's own name as a duplicate, and the run is one that walks.

The hook holds where `pytest` loads `tests/live/conftest.py`, so a drill is
named by its path in the directory and in no other way. `--noconftest` passes
the hook by, and also leaves open what §1.1 closes. A link to the file from
outside the directory passes it by as well, and so does the drill's bare
module name under `--pyargs`, with `tests/live` on `PYTHONPATH`. Such a run
imports the drill's module and stops at set-up, before the kit is opened,
because the fixture through which a drill opens the kit asks for
`operator_kit`, which `tests/live/conftest.py` alone defines.

The command's `-n 0` overrides the workers `addopts` starts
(§1): a drill runs in the `pytest` process itself, because a worker's
output and its live log reach no terminal.

A drill reads its credentials from the same store the command-line entry point
uses — for the credential drills, `KdbxStore.from_env`, on `$KLUSTER_KDBX`. It
cannot read them from the ambient environment, nor take the kit's master
password from the desktop secret store: §1.1 masks the one and closes the other
for the whole process, the live tier included. `KLUSTER_KDBX` is the one
channel §1.1 opens for the drills, from `tests/live/conftest.py`, because
the kit is found through it. Pass `-s`, so the
password prompt reaches a terminal.
`--log-cli-level=INFO` is what makes the run a transcript worth pasting.

Two properties are required of every drill, because an operator has to be
able to run one on a whim:

-   **Idempotent**: it ends in a state it can start from, so running it twice
    in a row is the same as running it once.
-   **Safe to repeat**: it performs the operation it is drilling, not a
    destructive approximation of it, and it leaves no credential behind that
    it did not clean up (or, where the provider refuses the cleanup, it says
    so).

**When a drill is required.** A change to provider-facing code ships with a
drill transcript in the pull request, or with an explicit "unproven live"
note saying what the first live run must confirm. "Unproven live" is a
legitimate state — an agent without credentials cannot do better — but it is
stated, not assumed, and the claim is settled by the next person who has a
terminal and an account.

**Current drills.** `tests/live/test_oci_seed_drill.py` rotates the OCI seed
key twice against the real tenancy, asserting after each rotation that exactly
one usable key stands: the key the kit holds is the key that authenticates,
and a surviving second key is proved to be a deletion the tenancy refused
rather than an orphan the sweep missed.

### 5.1 A scratch probe names its own backend

A drill is meant to reach the live installation; a **scratch probe** is not — a
throwaway project or `stack init` run to see what the CLI does, against a
`file://` backend of its own. The one way a probe goes wrong is by landing
in the live backend, and the route there is `mise x`: `mise.toml` resolves
`PULUMI_BACKEND_URL` and the passphrase from the checkout's slots **ahead of
the shell** (the slot is the source), so an exported `file://` URL is
overridden wherever a slot answers. The slots are the ones in the checkout
that holds `.credentials/` — on a workstation, the primary checkout — and
they answer anywhere in it except under its `.claude/`. Every `jj`
workspace sits there: mise renders the enclosing checkout's `mise.toml` as
well when it runs in a workspace, and under `.claude/` those templates
yield nothing, so a workspace's `mise x` hands on what the shell exported
(`kluster-ops#387`). A `pulumi` run that needs the slots therefore runs
from the primary checkout, with one exception, a plan.

**`local-stack-plan <stack>` prints the plan of a stack CI deploys from
any workspace**, wherever the workspace stands:

    mise x uv -- uv run local-stack-plan physical

The program and its configuration are the workspace's. The slots are the
primary's: the command asks `jj` where the primary is, reads the slots by
path, and hands what they hold to the preview it starts. The plan and
the exit are those of `stack-plan`, which the deploy chain's gate reads
([ci.md](ci.md) §3). It takes the stack and no word for `pulumi`, so it
cannot apply: an `up` from a workstation goes through `ci-stack`, from the
primary ([pulumi.md](pulumi.md) §3.4). A head that does not hold the
forge's `main` is refused, since its plan would delete or put back what
`main` added.

From a workspace it writes nothing in the primary, and it leaves no
credential behind: what the program writes under its own checkout's
`.credentials/`, the libvirt session files of `physical` among it, is
removed when the run ends, fails or is stopped. A command that is killed
outright leaves the directory, and the next plan in that workspace refuses
it by its path.

**Its program is trusted as the program of an `up` is.** The preview runs
it with every credential of the stack in reach, so the command is the
dispatcher's, over a head they have read. What runs is what is on disk,
uncommitted and ignored files with it, so it runs in a workspace that
holds that head and nothing besides, and in which no agent is writing. A
builder and a reviewer do not run it against a live stack.

A probe still never runs `pulumi` through a checkout's `mise x`, `-C`
included: in the primary checkout the slot wins, and `-C` reaches that
checkout from anywhere. It calls the binary mise resolves, and sets its
backend in that same command, with every scratch path under the
workspace's own `.claude/`:

    PULUMI_BACKEND_URL=file://<scratch>/state PULUMI_HOME=<scratch>/home \
    PULUMI_CONFIG_PASSPHRASE=<anything> "$(mise which pulumi)" stack ls --all

`PULUMI_HOME` is part of the form because `pulumi` otherwise reads and
writes the operator's `~/.pulumi`, which records a logged-in backend of
its own. **Read `pulumi stack ls --all` back before any `stack init`**, in
the same command form: it names what the backend in hand holds, and a list
naming this repository's stacks means the probe is pointed at the live
backend. `--all` is what makes that read mean anything — a bare `stack ls`
lists the current project's stacks only, so a scratch project reads back empty even
against the live backend.

## 6. Proving a Test Fails Without the Change

Where new behavior ships with a test (AGENTS.md; "Every test earns its
place" above), the test must fail without it. That is a claim about the
test, and the only thing that establishes it is breaking the behavior
and watching the test go red. The broken version — the mutation — is
throwaway code, and the whole of the discipline below is about getting
rid of it again without taking the real change with it.

**Keep a pristine copy and mutate in place.** The throwaway artifact is
the copy, not the mutation, and it lives in the workspace's own
`.claude/mutation/`, which `.gitignore` ignores — on the same filesystem
as the file, which the last command needs:

```bash
mkdir -p .claude/mutation
cp <file> .claude/mutation/orig
# every run in the round, the baseline, each mutation, and the run after the restore:
rm -rf "$(dirname <file>)/__pycache__" && PYTHONDONTWRITEBYTECODE=1 \
    timeout 3600 mise x uv -- uv run pytest -p no:cacheprovider <cases>
# mutate <file> in place and run as above; restore, then run as above once more:
cp .claude/mutation/orig .claude/mutation/back
mv .claude/mutation/back <file>      # restore: a rename, not a write through <file>
```

Mutating a copy beside the original and running the suite against *that*
does not work: the suite imports the package from the import path, so
the run is against unmutated code and passes — which in a mutation round
is the alarming answer, and reads as "the new test does not bite".

**Every run in a round compiles the mutated file from its source,
because the interpreter's cache of compiled modules cannot see an edit
made within the second it records.** Python reuses a module's cached
`.pyc` whenever the source's modification time, truncated to whole
seconds, and its size both match the values in the cache's header — the
default timestamp invalidation of
[PEP 552](https://peps.python.org/pep-0552/) and the
[`py_compile` documentation](https://docs.python.org/3/library/py_compile.html#py_compile.PycInvalidationMode),
checked on import by `_validate_timestamp_pyc` in
`importlib._bootstrap_external`. A one-character mutation keeps the
size, so any write that lands in the second the cache was compiled from
is invisible to the next run, and a restore is such a write as much as a
mutation is. The cache `pytest` keeps of rewritten test modules follows
the same rule, so mutating a test is exposed the same way. Both ends of
the round are open:

- **A false green.** A mutation that lands in the second recorded in the
  cached `.pyc` runs the pristine code, and the test that should go red
  passes — the round reports that the test does not bite.
- **A false restore.** A restore written in the same second as the
  mutation it undoes leaves the mutated code cached, and every later
  run, the gate included, executes the mutation while the pristine
  source sits on disk: a red suite over a tree that `jj diff --stat`
  and a read-back both call clean.

Neither is rare in a scripted round. A narrow selection runs in a second
or two, so a driver that mutates, runs and restores back to back puts
consecutive writes into one second routinely.

Each part of the run line closes one path. The purge removes whatever
`.pyc` an earlier run left beside the file, because
`PYTHONDONTWRITEBYTECODE` stops writes and not reads, and a `.pyc` a
plain run wrote is still served. The variable keeps the round's own runs
from writing any, so no compiled mutation outlives the round, and a
plain gate run after it compiles the restored source whatever second it
lands in. `-p no:cacheprovider` keeps out of the round the state
`pytest` itself carries from run to run, the last-failed set that `--lf`
and `--ff` read and the position `--sw` resumes from: on the suite's
default command line it changes nothing, and it is there so that a run
given one of those options does not choose its cases from another run's
result. `mise x` and `uv run` both hand the environment to the
interpreter unchanged, so the variable in front of the command reaches
it. The purge names every directory holding a file the round mutates, a
test file included.

A fresh `PYTHONPYCACHEPREFIX` per run is equally immune — the
interpreter then reads and writes compiled modules only under that
directory — but it moves every module's cache, the standard library's
and every dependency's included, so each run recompiles all of them and
leaves a tree of `.pyc` files behind that is one more thing to clean up.
The purge touches the one directory the round changed and writes
nothing, which is why it is the form.

**A stale answer is keyed to the file's modification time, not to the
clock**, so it does not go away on a re-run: a stale green stays green
and a stale red stays red however often the suite runs. What flips it
leaves the code as it was — the file touched or rewritten a second
later, or the cache purged. A surprise in a round — a mutation that does
not bite, a restored tree that will not go green — is re-run once in the
form above before it is believed, and an answer that changes when only
the cache changed was never about the code.

**A second tree measures only what it imports, so its environment is
built there and never linked in.** The same proof run against the old
code — a scratch checkout of `main` beside the workspace, to show a case
reddened before the change and not after — is a second tree, and a
second tree given a copy or a hardlink of another checkout's `.venv`
runs that checkout's package while collecting this tree's tests. Two
absolute paths do it: the console script's shebang — the first line of
`.venv/bin/pytest` is `#!` and the absolute path of that checkout's
`.venv/bin/python` — and the `.pth` file the editable install of
`kluster` leaves in `site-packages`, naming that checkout's `src`. `uv
run` execs the `pytest` script, which execs the other interpreter,
and the other interpreter imports the other `src`. The obvious spot
check passes on the same tree: `uv run`'s own sync reinstalls the
editable package, so `uv run python -c 'import kluster;
print(kluster.__file__)'` names this tree, while the script it does not
reinstall keeps the shebang. Nothing errors, and the run reports the
answer the round was hoping not to see — green on the old code — which
is the direction that ends an investigation. So the environment is built
in the tree, `mise x uv -- uv sync` from its root, which is not the
expensive step it looks like because `uv` links packages out of its
cache rather than fetching them; and the run asserts what it imported
rather than trusting the recipe. A `pytest` plugin that raises from
`pytest_sessionstart` unless `kluster.__file__` resolves inside the tree
under test is the form that has worked — loaded with `-p <module>`,
which imports by name off `sys.path`, so a plugin kept under the tree's
`.claude/` needs `PYTHONPATH=.claude` on the command, or it fails with
`No module named` before any test runs: the run either measures the tree
it claims to or refuses, and a refusal is the one answer that cannot be
misread.

**The restore above is a rename because a write into a tracked path is
a window.** `>` truncates its target before the writer produces a byte —
`{ stat -c %s f; } > f` reports `0` on a file that was not empty an
instant earlier — and the file stays short until the writer finishes.
`jj` snapshots the working copy on every command, several workspaces
share one store, and a dispatcher's `jj git fetch` while a builder is
live is routine ([dispatch.md](dispatch.md) §1.2), so concurrent
snapshots are the normal case here rather than the exception and one
landing inside the window is a matter of timing alone. It records the
empty file as the working copy's honest content, and
`jj workspace update-stale` then restores exactly that: a 0-byte source
file, which no edit produces and which the gate reports as a cascade of
import errors rather than as corruption. A rename within one filesystem
replaces the name in a single step and has no such window; across
filesystems `mv` is not a rename, which is why the scratch path is
inside the workspace rather than under `/tmp`. Where `sponge` (from
`moreutils`) is installed it buffers the same way in one command.

The rule generalizes past this recipe: **any `>` into a tracked path is
a window a concurrent snapshot can see.** The natural way to revert a
file to `main`'s copy is one of them —

```bash
jj file show -r main <path> > <path>          # not this: truncates <path> first
jj file show -r main <path> > .claude/mutation/back && \
    mv .claude/mutation/back <path>           # this: the same revert, no window
```

**The other correct answer is to commit first.** Describe the change and
`jj new`, so that the work sits at `@-` and the mutation is alone in
`@`. **`jj new` is the stash here**: `jj` has no stash of its own, and
`git stash` is not one. A workspace is a git worktree — every one the
form in [dispatch.md](dispatch.md) §1.2 makes — so `git stash` there
takes the real change off disk along with the mutation, into a stash
`jj` knows nothing about, and exits 0, which is the setup for losing
it. A workspace that is no worktree answers differently (dispatch.md
§1.2).

Only after that `jj new` is `jj restore <file>` a revert of the mutation
alone; run against a `@` that holds the real change as well, it takes
both and exits 0. It is the recoverable failure, though — the working
copy is a commit, so `jj undo` puts back what the restore took.

**What makes that bare form a revert is the source it defaults to** —
the working copy's *parent* — and naming a source can negate it.
`jj restore --from @ <file>`, run inside the workspace whose working
copy *is* `@`, restores the file from itself: it prints
`Nothing changed.`, exits 0, and leaves the mutation exactly where it
was. That output reads as "the file already matched" rather than as
"the revert did nothing", which is the whole difficulty. It is the trap
below with the sign reversed — `git checkout HEAD -- <file>` destroys
an uncommitted round silently wherever git sees the checkout, this
changes nothing silently, and either way the operator
believes a revert happened and reads the next run as evidence about the
real change. So the source has to be a commit other than the one holding
the mutation, and **after any revert, verify the file rather than the
exit status**: the next variant will be spelled differently, and an
exit status is the one thing each of these failures shares with
success. In a mutation round the run itself carries the tell — a failure list that still names
the test which should have gone green is the no-op showing through — and
a round read as pass/fail counts alone has nothing that disagrees.

**`git checkout HEAD -- <file>` is the trap.** In a checkout git can
see — the colocated primary, a plain clone, or a `jj` workspace, which
is a git worktree ([dispatch.md](dispatch.md) §1.2) — it exits 0 and
puts the file back to
`HEAD` with no prompt, and in a `jj` checkout `HEAD` is `@-`: with the
round uncommitted, that discards the real change along with the
mutation. What makes that hard to catch is the state it leaves behind:
the file stops appearing as modified and `git status --porcelain` comes
back empty, which reads as *committed* rather than *gone*. git has no
undo for it; what a `jj` snapshot recorded before it is still readable
from the operation log (below).

**So no revert here goes through git.** With the round committed, the
same `git checkout HEAD -- <file>` reverts the mutation alone, because
`HEAD` is then the round's commit; with the round uncommitted it
destroys the round; and a workspace that is no worktree answers
differently again (dispatch.md §1.2). `git checkout` and `git stash`
act on the workspace's files behind `jj`'s back, and what they do turns
on state the command line does not show. The forms above answer the
same in every case: the rename from the pristine copy,
which reads no revision at all and is right with the round committed or
not, and, with the round committed, `jj restore <file>` —
`jj restore --from @- <file>` is the same source spelled out — which
reads `jj`'s own commit rather than git's view of it.

**The bare `jj restore <path>` has a third failure of its own, and it
belongs to the fix cycle.** The source it defaults to is `@-`, so what
that revert means depends on which round is running. On a first round
`@-` is the branch's last commit and the restore returns the file to
the state the branch already had. On a **fix round with uncommitted
work** `@-` is the *previous* round's commit, so the same command rolls
that file back past the mutation to before this round's edits — exit 0,
and the ordinary `Added 0 files, modified 1 files` for output. **The
gate does not disagree either**, because a round's source edits and its
test edits sit in the same change: a restore that takes both leaves a
consistent tree and a passing suite, and only the files nobody restored
still carry the round.

The rule that makes it safe is the `jj new` above applied to the round
rather than to the mutation. Describe and commit the round's work
first, so `@-` is the base the restore should return to and the
mutation is alone in `@` — or restore from the pristine copy, which
answers about no revision at all.

Those three — `git checkout HEAD -- <file>`, `jj restore --from @
<file>`, and the bare `jj restore <path>` mid-fix-round — share one
shape: a restore that silently does something other than what was
asked, in a tree whose gate can then pass. A green suite is evidence
about whatever the tree now holds, not about the change under test.

**What a bad restore took is still readable**, and the first move on
noticing one is to read it rather than to reconstruct it from memory.
`jj` snapshots the working copy on every command and a working copy is
a commit, so the content is in the operation log:

```bash
jj op log                                   # the snapshot before the loss
jj --at-operation <op> file show <path>     # print that content back
```

The read prints to stdout and changes neither the working copy nor the
repository, so it costs nothing to run before deciding anything;
`jj undo` reverts the restore itself where it is still the last
operation. Which snapshot to name depends on what ran between the
mutation and the restore: the operation immediately before it holds the
mutation along with the round, and an earlier one holds the round's work
clean if any command ran before the mutation was written.

**With the round committed, an empty `@` is what says the mutation is
gone:**

```bash
jj diff --stat
```

`0 files changed` is the whole result, and it is decisive only because
the round's work is at `@-`: `@` holds the mutation and nothing else,
so the question is zero or non-zero rather than a summary to interpret.
**`jj st` is not that check** — piped through `head` it truncates
exactly the list the discipline exists to surface, so a restore that
took several files can read as one.

That check is also what an interrupted round owes. **A mutation left in
the tree is handed back by every recovery**, because a workspace picked
up again carries exactly what was last recorded — an interruption
mid-round, `jj workspace update-stale`, a rewrite from another
workspace, all alike. The deliberate defect comes back indistinguishable
from the author's own code: no warning, no marker, and a failing suite
that reads as the change under test being wrong. So work resumed after
an interruption begins by establishing what is in the tree — `jj log`
and `jj diff` before anything is edited — rather than by continuing from
memory, and a mutation round is over when `jj diff --stat` says zero,
not when the author believes the last restore ran.

**A restore is confirmed, never assumed, and the mechanism that was to
produce it is not what confirms it.** A loop that mutates, runs, and
restores in a `finally` leaves the file mutated when a tool timeout
kills the process mid-case, because nothing lives to run the `finally`;
a driver whose last stanza restores a copy taken before the fix puts the
pre-fix file back over the fix; an edit that never applied leaves the
tree unmutated and the round measuring nothing. Each of them leaves a
tree that looks like one nobody touched, and the code that was supposed
to restore reports nothing either way. What confirms the restore is the
tree: `jj diff --stat` at zero with the round's work committed below it,
or, for a file the round holds uncommitted, the source read back and
compared against the pristine copy. Reading it back is part of the
round, not a recovery step for when something looks wrong.

**After any mutation round, verify the diff against the branch's own
base:**

```bash
jj diff --from main
```

Without `--stat` here: zero against `@` above is a yes-or-no answer,
while this comparison is not. The summary is decisive only for a
whole-change loss (`0 files changed`); after a partial one it reads
`1 file changed, 1 insertion(+)`, which helps only a reader who
remembers it should have been two. The full diff shows both halves of the question — that the
change is intact, and that the mutation is gone. Nothing else does: a
test proved against a fix that is no longer there passes for the wrong
reason, so the suite stays green, the documentation still describes the
fix, and the diff is the only artifact that disagrees.

## 7. Best Practices

1.  **Mock Early**: Always set mocks before importing or executing any Pulumi
    code that creates resources.
2.  **Test Outputs**: Await `.future()` (or use `.apply()` /
    `pulumi.Output.all()`) to check values of outputs, as they resolve
    asynchronously; `resolve` is only usable inside `async_output` coroutines.
3.  **Always Use Timers**: Run the suite under the outer `timeout` — the form
    in §1 — for what the per-case bound cannot reach, and leave that bound in
    place: it is what ends a coroutine that never resolves its futures, by
    name.
4.  **Keep it Fast**: Unit tests make no network calls and create no real
    resources. The exceptions are the fetches §8 names, each with its
    reason there, and the pulls of the pinned images a case runs or reads a
    file out of, by digest, through `tests/pinned_image.py`, each with its
    reason in the module whose cases make it.
5.  **No Wall Clock**: A case's outcome never depends on the wall clock, and
    a case never waits for time to pass. That rules out a budget ("within N
    seconds"), a verdict read from silence ("nothing came for N seconds"), a
    pause that lets the code under test reach a step, and a duration the code
    under test waits out: a grace period, a timeout, the pause between two
    tries. A budget measured against the real clock is also
    a budget on the *process*: a machine stalled past it -- swap, a
    contended runner -- fails the case with a failure that names nothing
    distinguishing the stall from the defect, and a failure that names
    nothing is a flake nobody can aim a fix at (Aetf/kluster-ops#243 is the
    record). What stands in its place:
    -   **A duration the code under test waits out is the case's to drive.**
        The code takes its clock, its sleep or its deadline through a name a
        case can replace in its own process: a parameter whose default is the
        real one, or a name of its own module. Never through a flag or an
        environment variable, which would change what the command does where
        it ships. The case hands it a clock the wait itself moves, or a
        deadline that comes when the case has seen the event it follows
        (`_Deadlines` in `tests/test_stack_plan.py`), or sets the duration to
        zero. Time in such a case jumps from one event to the next.

        A clock the wait moves replaces the module under test's own `time`
        name by one whose `sleep` moves its `monotonic`, so a deadline is
        still reachable without a second of wall time. The name in that
        module rather than the process-wide `time` module, so that everything
        else a case runs — a child process's poll loop, the per-case bound —
        keeps the real clock. `oci_clock`, installed as `unhurried` by every
        suite that reaches `oci_iam`'s waits, is the form.

        A wait that polls reads its fake at every poll, some hundreds of
        times in a simulated hour, so the fake answers such a read without
        starting a process, as `Remote` in `tests/memory_forge.py` does.
    -   **A wait on something real waits for its condition, not for a
        duration**: a process the case started prints a line, writes a file,
        answers on its port, exits. The case blocks on the event where there
        is one, and polls where there is not, through `until` in
        `tests/waiting.py`: it reads until the condition holds, and fails
        naming the condition at its stop-loss. The pause between two polls
        changes how soon the case goes on, never what it finds. Where the
        pause is a third party's, an operator's between two looks at a
        workload or an agent's before it sends what it has read, the case
        sets it as short as that program's own settings allow.
    -   **A timeline a third party's engine steps holds only the instants its
        case is about.** `vmalert-tool` evaluates at one interval from the
        start of its series and cannot jump. So a case about an age of days
        begins just ahead of that age, with the times its series name counted
        from there (`_begun` in `tests/test_alert_evaluation.py`), and a rule
        that carries nothing from one evaluation to the next is evaluated at
        the times the case reads alone (`_step`, there). A case that has to
        wait out hours is stepped at the coarsest step every instant of it
        falls on.
    -   **The date is an input.** Code of this repository that reads the date
        takes it as a parameter, or reads it by a name of its own module, and
        a case hands it one wherever the date decides its outcome: a validity,
        an expiry, an age, a name with the date in it. A case whose outcome
        the date does not decide may leave the parameter out, as one does that
        issues a certificate and reads the names in it. Where the reader is
        not ours to hand a date, a shell script's `date` or a third party's
        check of a certificate, the fixture is stamped from the real date, by
        the case or by the code's own default, once for all that the case
        derives from it, and stands farther from every edge the case reads
        than the case's bound.

        A certificate is read before its end, unless the case is about its
        end. One that only this repository's reader checks is issued at the
        date it is checked at. One that the repository commits brings its date
        with it: `Sealer` holds a certificate to its end alone, and reads the
        committed one, so `tests/sealing_clock.py` has the sealing commands
        read a date inside the committed certificate's validity, for every
        case of the session. One that a third party's tool checks as well is
        stamped from the real date, which is later, so neither reader sees an
        expired certificate.
    -   **The exception is a hang guard**: a bound the passing path never
        reaches, which ends a wait on something real that never came, and
        fails naming what it waited for. The run's bounds (§1), a case's
        own (§8), the `timeout=` of a wait on a process (§1.2) and the
        deadline of a poll are hang guards. Each sits several times above the
        worst measured, and nothing asserts on one. A case whose subject is a
        bound, what the code does when it is reached, sets that bound to zero
        against something that never answers, or fires it as it fires any
        other deadline, and does not wait for it.
    -   **A hang guard on the event loop** is bounded in turns of the loop --
        `turn` in `tests/waiting.py` yields exactly once, whatever the
        machine is doing -- or left to the bounds the gate already runs under
        (item 3). Never `asyncio.wait_for(…, seconds)`: a guard in turns fails as "not
        settled after N idle iterations", which no stall of any length can
        produce, and one in seconds fails as whatever the deadline cut off.
        A turn bound is sound only for a path the loop alone advances. Under
        the mocks a resource registration crosses the SDK's executor thread
        (`tests/mock_monitor.py`, `_capture_request`), so around anything that
        awaits a registered resource's output the turns run out in
        microseconds while the thread is still working, and the guard fails
        by how loaded the machine is -- the flake in a new shape. That path
        is left to the gate's bounds. The per-case bound among them is on the
        real clock, and it is admitted because
        it fails differently: an order of magnitude above every case it
        bounds, and with the stack the case hung in, which is what tells a
        stall from a hang (§1).
        A guard that stays in seconds is on a wait the loop does not run,
        where nothing yields to count -- the `timeout=` handed to
        the helper's `run` and `wait` (§1.2), or to `subprocess.run` or
        `Popen.wait`, a thread's wait on an event, the deadline of a poll --
        and it fails naming what it waited for, which is a failure with a
        name.

    **Ruff refuses a sleep, or a read of the clock or the date, under
    `tests/` that does not say why at the call**: `# noqa: TID251 --
    <reason>`, by the rule and in the form that hold a process started
    outside its helper (§1.2). The reason says which of the above admits the
    use, or that the reading is only printed. A use that nothing admits is
    mended instead. `tests/ruff.toml` lists the names, each of which sleeps
    or reads at every call: those of `time`, the `now`, `utcnow` and `today`
    of `datetime`, and `asyncio.sleep`. A way the list does not name is under
    the rule all the same, and the change that first uses it adds it.

    What ruff does not reach, review holds to the rule:

    -   **A banned name imported by member**, which is reported at the import
        and not at its uses. So it is imported by its module, and review
        refuses a `noqa: TID251` on an import line, as in §1.2.
    -   **A method of a value**, which no import resolves: the `time` of an
        event loop, or the `now` of a class derived from `datetime`.
    -   **A function that reads the clock only where it is given no time**,
        `time.gmtime`, `time.localtime` or `time.strftime`.
    -   **A reader of this repository's own that a case calls**, as a
        function that returns the date or fills it in where it is handed
        none. The case passes a date of its own where its outcome reads one.
    -   **A time the file system stamps**, which a case can wait out by
        writing until it moves. The case moves it instead, through
        `tests/file_system_clock.py`.
    -   **A wait for time under another name**: a bounded wait on an event
        that nothing sets or on a process that is not to end, or a `select`
        over nothing.
    -   **A program written as text**, a shell's or a stand-in's, and the
        code under test, whose own waits and reads a case meets by running
        it.

## 8. Engine Tests

**An engine test holds what the program composes, reads or parses from
the engine, not what the engine does with an option the program sets.**
The mock monitor answers a registration and records its options; it never
plans a step, runs a hook or orders a replacement. So where the program's
own code is written against what the engine does — a hook that decides, a
runbook's target set, a provider's logic reading what the engine hands it
or written against what the engine does with what it returns, a secrecy
posture the program builds from markings the engine does not document
as sufficient, the preview output a script parses — only a run against
the engine shows whether that code is right, and an engine test is the
run. What the engine does with an option the program sets — `protect`,
`ignore_changes`, `replace_on_changes`, `replace_with`,
`delete_before_replace`, a hook's binding — is the engine's: a test
holding it could turn red only at a release that moves it or on the
option's own line in the diff under review. The option carries its
reason at its declaration instead, and a `pulumi` bump's review reads the
changelog for each such option ([operations.md](../operations.md) §1).

What the homelab worker's rebuild rests on is held by
`tests/test_homelab_engine.py`, with the real `FactoryImage` and the
worker's disk's guard, `SourceGuard`, beside stand-ins for the disk, the
seed and the domain: replaced alone with no file at its source, the disk
is kept by the guard's refusal once the seed and the domain are deleted,
and a plain `up` creates those two again on it; replaced with the image
whose `path` it is created from, it is deleted only after the image's
replacement has fetched the file again, and the file outlives the image's
original;
after the image's path has moved, the guard reads the path the run
declares rather than the one the disk's state recorded, so the disk
replaced alone is created from the new file; and the guard refuses the
delete of a disk created before it once a plain `up` has run with it.

It runs in the suite, under the bounds every real-engine case carries
(below):

-   **The CLI is the one `mise.toml` pins**, found on `PATH`, so a pin bump
    reruns the test against the release it moves to. A run with no `pulumi`
    on `PATH` skips it, saying so.
-   **Its backend and its home are its own, named on every process it
    starts** — a `file://` directory and a `PULUMI_HOME` under the case's
    temporary directory, in an environment started from the few variables of
    the test run's own that `scratch_projects.scrubbed` names — as they are
    for a scratch probe (§5.1), and what makes the backend, the case or a
    fixture of its module, reads `pulumi stack ls --all` back as empty before
    its first `stack init`.
-   **What a case costs is the runs it makes of the CLI**, so it makes as few
    as its claim needs. A state that several cases start from is made by one
    `up`, in a fixture of the module, and each case runs over a copy that is
    its own (`scratch_projects.copied`). Changes that one plan can hold are
    one case, whose failure names each. And a program whose provider is not
    the subject registers the engine's own `Stash`, which no plugin serves,
    since a dynamic provider, or a plugin of the case's own, is a process
    that every run starts and stops.
-   **The program runs on the locked SDK and fetches nothing from outside
    the case.** Its virtual environment's `.pth` file reaches the test run's
    own packages. An editable install's own `.pth` is read only in a site
    directory, not through a path, so a program that imports this
    repository's code names `src/` in a second `.pth`, and one that also
    imports a generated SDK the repository installs editable, `pulumi_crds`
    through `kluster.lib`, has that second `.pth` make each of the test
    run's site directories one, with `site.addsitedir`. The rebuild's image
    fetches from a server the case runs itself on `127.0.0.1`. A `uv`
    environment carries no `pip`, which the language host asks for unless it
    runs under `uv` — the project's `toolchain` option set to `uv`, or a
    `uv.lock` in a directory above the project — and under `uv` it asks for
    a lock beside the project, which `uv lock --offline` writes.
-   **Each case is a few commands against a stack of its own**, under the
    real-engine bounds below, and the order the engine ran things in is
    read from a log every stand-in's provider method and hook appends to,
    and the case's own server, rather than from the CLI's output.
-   **What one release does and the next stops doing is not held.** A test
    that pinned it would fail on the bump for a change that removes nothing
    the design relies on. A workaround's tripwire is not such a test: it
    holds the upstream defect a layer answers, and failing on the bump that
    fixes the defect is its purpose ([style/README.md](../style/README.md),
    "A workaround for an upstream defect is a layer of its own").

`tests/test_extension_provider.py` holds how the CRD extension is
generated (kluster-ops#160): `pulumi package gen-sdk` generates it with the
Kubernetes provider plugin at the version the locked `pulumi-kubernetes`
registers, which is the only plugin in the home it fetches into and the one
the generated SDK registers, and what `gen-sdk` leaves behind lands in the
module's own temporary directory. Its CLI, its backend and its home are as
the case above has them; it runs no program, and:

-   **It fetches the Kubernetes provider plugin**, an exception to
    fetching nothing that one case of `tests/test_update_crds.py` and
    the cases of `tests/test_hubble_peer_layer.py` (both below) share. The
    extension is that provider's, so generating it needs the plugin.
-   **The plugin is downloaded once per worker that runs the module's
    cases**, into a `PULUMI_HOME` of the module's own that the module
    removes when it finishes, rather than into one per case.

`tests/test_update_crds.py` holds the Helm `mise.toml` pins, which
`update_crds` renders the chart set with, to the Helm SDK the cluster's
charts are rendered with, and starts no `pulumi` program. **It fetches
the Kubernetes provider plugin**, at the version the locked
`pulumi-kubernetes` registers, into a `PULUMI_HOME` of the case's own
that the case removes when it finishes, and reads the release of the
SDK out of the plugin's Go build information. The release is a fact of
that one binary, and no file of this repository's carries a copy of it.
A run with no `pulumi` on `PATH` skips the case, saying so. The module's
cases that run the pinned Helm fetch nothing: their chart is the case's
own, served from `127.0.0.1`.

One case of `tests/test_talos_validate.py` has the Talos provider itself
accept every node's configuration
([physical.md](../declarative/physical.md) §2, "Talos validates what the
component renders"). No `pulumi` runs the program: it runs against the
mock monitor, and `tests/talos_provider.py` starts the plugin and puts the
calls the program made to it over gRPC, as the engine does. **It fetches
that plugin**, at the version the locked `pulumiverse-talos` registers,
into a `PULUMI_HOME` of the case's own that the case removes when it
finishes. It asks for the release by its download URL, since the
`github://` server the SDK names is read through GitHub's REST API and its
limit for a caller with no token ([ci.md](ci.md) §3). A download that fails
is an error of the case's set-up, which names the plugin and says that it
was asked nothing, with what the CLI printed. One that stalls is stopped at
its bound, and the error names the `pulumi plugin install` command and that
bound. A run with no `pulumi` on `PATH` skips the case, saying so.

`tests/test_targeted_run_engine.py` holds every targeted `up` of the
bring-up that writes to ZeroTier Central, as its runbook writes it
([physical/gateway.md](../physical/gateway.md) §2.5). Each such run is
made with its targets read from the runbook, over the state the runbook
makes it on, and it has to pass, leave a checkpoint the next command
loads, and write to Central — read off the stand-in provider's log —
exactly what the runbook says it writes and nothing more. Its stand-ins
register under the physical stack's own project and stack, so the
runbook's targets are passed as they are written. How a target set that
misses a dependency fails, the refusal's text or the checkpoint written
before it ([pulumi.md](pulumi.md) §1.4), is not held: a release may
change either without changing what a run rests on.

`tests/test_stack_plan_engine.py` holds what `stack-plan` rests on, as the
modules of `src/kluster/scripts/stack_plan/` state it: a plan that could
change a resource, by a step the preview's exit does not count too, is told
from one that could not, and an `up` held to the second lands. Those cases
run the command as the console script the package installs. It holds what
`kluster.lib.state_only` rests on as well: the JSON preview's states
and the event log's outputs, as the pinned CLI writes them, carry each
change an `up` writes on a `same` step -- a resource option, aliases
among them, and an output of the stack or of a component -- so the
reading has each as one an `up` would write, and as nothing once an
`up` has written it. An unchanged program reads as nothing, and the section
that names a rewritten secret prints no secret. The operator driver takes that
reading of its second preview, and a real-engine case of its own in
`tests/test_operator_stack.py` plans, shows and applies one such change from
each surface of that preview: a state field, a stack output and a
component's output.
The module also holds the layer's tripwire, a workaround's in the sense
of the bullet above: the bare
preview under `--expect-no-changes` still exits 0 on those
changes. And it holds what the command's stop rests on, by asking the
pinned CLI itself: a preview that waits on a provider call that never
returns, asked to stop a second time once it has printed that it is
cancelling, exits and leaves no process of the run behind, not its
language host or its provider. When the command asks, and what it does
with a signal it is sent, is held against a stand-in, in
`tests/test_stack_plan.py`.

`tests/test_refresh_before_update_engine.py` holds what
`refresh-before-update` leans on, a workaround layer's detour
([ci.md](ci.md) §3): after the command, an `up` that updates a resource
of a census type hands the provider's `update` the value the command's
refresh read from the provider, while a resource of another type, whose
read would change its state too, is not read and keeps the inputs and
outputs it had under a program that changes its input, and that `up`
updates it; a
state that holds no resource of the census is not refreshed at all; and
a selected resource the program no longer declares stays in the state
through the refresh, which runs the program. Its stand-ins are a
provider plugin of the case's own, named after the census entry's
package and serving the entry's type, so the command selects by its
own census. It runs the command as its module's `main`, with the
release of the lock answered with success, since a case's backend is a
directory, where `pulumi` deletes its own lock.

`tests/test_hubble_peer_layer.py` is the tripwire of the layer that
replaces the `hubble-peer` Service when its ports change
(`replace_hubble_peer` in `src/kluster/components/cilium/__init__.py`).
It runs the Kubernetes provider itself, not a stand-in, against the API
server of `tests/control_plane.py`, so it fetches that provider's plugin.

**A stand-in the engine imports is a provider plugin of the case's
own**, served from the project's `plugins.providers` path, and it
fetches nothing. An import's `Read` carries neither inputs nor state,
and those are where the Python dynamic provider host looks for the
provider it pickled (`pulumi/dynamic/__main__.py`, `Read` calling
`get_provider`), so a dynamic stand-in cannot be imported; it is the
same reason `pulumi import` fails on `'__provider'` ([ci.md](ci.md) §3).
`scratch_projects.scratch_project` takes such a plugin's program by its
package name, writes it into a directory under the case's, runs it on
the project's own environment and names it in the project file.

**A case that starts the pinned `pulumi` CLI carries bounds set from its
measured duration, not the suite's per-case bound.** That is the
definition, so a module that comes to start the CLI is under it without an
edit here. The census is a run with a `pulumi` first on `PATH` that logs
the case it was started from and hands over to the pinned one. Today's
are:

-   the engine modules above, `tests/test_homelab_engine.py`,
    `tests/test_targeted_run_engine.py`,
    `tests/test_stack_plan_engine.py`,
    `tests/test_refresh_before_update_engine.py` and
    `tests/test_hubble_peer_layer.py`;
-   `tests/test_extension_provider.py`, which runs `gen-sdk` and no
    program;
-   the `real` cases of `tests/test_operator_stack.py`, which run the
    operator driver against a scratch stack;
-   the cases of `tests/test_pulumi_config.py` that take a real-CLI
    project, and its failing-invocation case;
-   `tests/test_derived.py`'s `test_the_token_lands_where_the_program_reads_it`;
-   `tests/test_update_crds.py`'s
    `test_the_helm_pin_is_the_release_the_kubernetes_provider_renders_with`,
    whose `pulumi plugin install` runs under the module's
    `PLUGIN_TIMEOUT` and the case under that bound and 30 s more;
-   `tests/test_talos_validate.py`'s
    `test_the_provider_accepts_every_nodes_configuration`, whose set-up runs
    `pulumi plugin install` under `INSTALL_TIMEOUT` of
    `tests/talos_provider.py`, and the case at `PROVIDER_CASE_TIMEOUT`;
-   `tests/test_process_sessions.py`'s
    `test_the_pulumi_clis_plugins_stay_in_its_session_and_go_with_it`, the
    premise `tests/process_sessions.py` rests on (§1.2);
-   `tests/test_stack_up.py`'s
    `test_the_pinned_pulumi_writes_the_events_the_timing_reads`, which
    runs `stack-up` against a scratch stack, at its `COMMAND_TIMEOUT` and
    `CASE_TIMEOUT`;
-   `tests/test_state_roles.py`, whose stacks are made and listed with the
    CLI: each command it starts, and each `pulumi` and client-tool run of
    the code under test, at its `COMMAND_TIMEOUT`, and each case at its
    `CASE_TIMEOUT`, above every command bound, including the one `render`
    gives `butane` in the module's set-up;
-   `tests/test_unifi_probe.py`'s
    `test_the_probes_project_runs_its_program_from_a_checkout`, at its
    `COMMAND_TIMEOUT` and `CASE_TIMEOUT`;
-   `tests/test_workflow_shape.py`'s
    `test_the_plan_of_an_unchanged_program_is_routed_to_the_unattended_apply`,
    `test_a_plan_with_no_resource_step_is_applied_unattended_and_lands_in_the_state`
    and
    `test_a_resource_step_that_appears_after_the_verdict_is_refused_with_every_resource_as_it_was`,
    which run `deploy.yml`'s `plan-physical` plan and state-only apply steps
    against a scratch stack, at its `ENGINE_COMMAND_TIMEOUT` and
    `ENGINE_CASE_TIMEOUT`.

One more starts the CLI and runs under the suite's bound, short of the
rule until the issue named beside it gives it bounds of its own:

-   `tests/test_sealing.py`'s `test_the_write_is_held_to_what_the_real_cli_accepts`
    (Aetf/kluster-ops#535).

Their durations grow with the machine's load far more than a mocked case's
duration does, because each runs the CLI, and most a language host and a
provider, as processes of their own. Measured on four cores under the
suite's own four workers (§1), the slowest real-engine case took 10 s, and
28 s with twelve busy processes beside the workers, four per core; the
slowest real-CLI case took 11 s and 39 s. The suite's 60 s is not an order
of magnitude above that, and a shared CI runner is a loaded machine. A
module that meets the rule states its bounds as named constants, with the
measurement in their comment:

-   **The case bound** covers the case's set-up and every command it
    runs: `pytest.mark.timeout` with the module's constant.
-   **The command bound** is the `timeout=` of each `pulumi` process, and
    of any wait on one, and sits below the case bound, so a stalled
    command fails naming it before the case's bound fires: as a
    `TimeoutExpired` where the case started it, and as the refusal
    `pulumi_cli.run_pulumi` raises at its own bound, naming the command,
    the backend and that bound, where the code under test did. A process
    a case started and stops waiting on is killed with
    its POSIX session (§1.2), never waited on without a bound.
-   **Both are stop-losses.** Each sits several times above the worst
    measured under load, and nothing asserts on elapsed time (§7 item 5).
    A bump that measures a case slower moves the constant and its
    comment together.

**A case that starts another pinned tool for a run the suite's per-case
bound is not an order of magnitude above, under load, is under the same
rule**, and is named here, since the census above sees only `pulumi`.
Today's is `tests/test_alert_evaluation.py`'s
`test_the_groups_alerts_are_what_each_case_says_they_are`, each of whose
cases runs `vmalert-tool unittest` over one rule group the program
declares, with every series synthesized for it, as a process of its own
started through `tests/process_sessions.py`: the run at the module's
`COMMAND_TIMEOUT`, and the case at its `CASE_TIMEOUT`, which also covers
the program's run under mocks that the module's fixture makes, with the
tool's storage in the case's own temporary directory.

The load such a case meets is the machine's and the suite's own: three
other workers (§1), any of which may be running a case of this kind at the
same moment. That is the load the bounds above are measured under, and
what keeps the cases apart is that each one's backend, home and project are
its own.
