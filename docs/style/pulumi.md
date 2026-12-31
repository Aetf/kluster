# Pulumi Architecture & Style

How the Pulumi programs are organized: layering, components,
providers, and where data lives. The mechanics of the framework itself
(async inputs, `Component`, testing tiers) are `docs/framework/`'s
topic; this page is about using them well.

## Layering

**The source tree is layered, and the layering is a checked contract.**
The layers, from the top, and what each is for:

-   `kluster.stacks` holds the stack programs, which are wiring and
    declare no resource of their own (below).
-   `kluster.components` holds every reusable unit of resources, one
    package per area. The areas are one layer, so they may import each
    other.
-   `kluster.providers` holds the code that talks to a system Pulumi has
    no provider for, one package per system — its resources, their
    provider, and the transport that reaches it — beside the modules
    those packages share ([framework/pulumi.md](../framework/pulumi.md)
    §5).
-   `kluster.lib` holds code a script and a program both run, and
    helpers no single area owns. Today's instances include typed
    configuration reading, the rendered-configuration mechanism, the
    workstation slot mechanics, the Kubernetes helpers, the version pins
    and the `pulumi` CLI runner; and, in `kluster.lib.<area>`, the code
    that an area's component and a script both run, with the files that
    code reads beside it (below). `kluster.lib.state_backend` is that code for
    the state-backend appliance — its machine and the files committed
    beside it, its dump and restore — which the `state-backend` script
    and the appliance's component run.
-   `kluster.conventions` holds the decisions and identities that no
    layer owns, one module per domain (the next section); every layer
    above it may read them except `kluster.providers` (below).
-   `putils` is the Pulumi framework
    ([framework/pulumi.md](../framework/pulumi.md) §1 and §2), which
    knows nothing about this installation.

A layer's definition above is the reason a module sits in it, so a
module does not carry a paragraph of its own on why it lives in its
layer. These layers say where a module sits; whether a type, a helper
or a module earns a place at all is decided by what it spares the
reader ([README.md](README.md), "A layer earns its place by what it
spares the reader").

A layer imports what is below it and nothing above it, and further
edges are forbidden outright. A script — `kluster.scripts`, the console entry
points — imports no stack program, component or provider: it is a
program of its own, so a command someone runs by hand never drags a
stack's resource graph in. A provider imports no `conventions`: it is
generic code for a class of system, and which host, which name and which
credential are its callers' decisions. Nothing in `kluster.stacks`,
`kluster.components`, `kluster.providers`, `kluster.lib` or
`kluster.conventions` imports `kluster.scripts`: `kluster.scripts` is
no layer, so the layers alone would let a `lib` module import a
script's module — its kit, its escrow, its command line — and a
component calling that module would carry all of it into the program
with every other check green. `putils` imports nothing from
`kluster`. And nothing outside `kluster.stacks` but the entrypoint,
`kluster.main`, imports a stack program: something another module
imports for its contents is a component, whatever directory it sits in.
No stack program imports another, so a run brings in its own alone
([framework/pulumi.md](../framework/pulumi.md) §3).
Only `kluster.stacks.apps` imports application packages under
`kluster.components.apps`, and scripts run by `deploy.yml` import no
inert workstation scripts, keeping the leaf-node path allowlist of
`deploy-affected` sound.
The contract in `pyproject.toml` is the canon for the layers and the
forbidden edges, and `import-linter` enforces it; where this section and
the contract disagree, the contract is right.

**Code that an area's component and a script both run lives in
`kluster.lib.<area>`, with the files it reads beside it.** A script
imports no component, and a component imports no script, so what both
run can live in neither. The files it reads — a template, a script the
machine installs, a list of keys — are found relative to that package,
through `importlib.resources` (`kluster.lib.templates` for a file read
as text or rendered), so the package works with no checkout around it.
A command that writes such a file writes it in the checkout, and
refuses where the package is not running from one. What the code needs that only a script can do — open the
kit, recover from the escrow, mint a key — stays in the script, and the
shared code takes the result as an argument.

**A filter the provider runs on the program's behalf is the program's
code, not a script.** It lives in the layer whose rule it carries. It
imports no Pulumi SDK, since it runs once per render of every chart,
outside any Pulumi run. It runs as `sys.executable -I -m <module>`, the
interpreter the program runs under, so it reaches the program's code and
environment wherever the program runs, with nothing on `PATH`; `-I`
keeps the provider's working directory and Python's environment
variables out of what it imports. No one runs it by hand, so it is no
console script: the console scripts are the commands an operator runs.
Today's instance is the post-renderer of `helm_chart`,
`kluster.lib.install_order`
([declarative/cluster-infra.md](../declarative/cluster-infra.md) §1.2).

**Every reusable unit of resources is a component, and the tree is the
architecture.** A stack program (`stacks/*.py`) is wiring: it reads
stack configuration, builds the top-level components, exports outputs —
and declares no resource of its own. Components compose child
components down to leaf resources. If a set of resources has a name in
the design (the gateway, a container, an app), it is a component, not a
function that scatters resources into someone else's.

**Configuration is read at the layer that owns the concept.** A stack
program reads the keys that parameterize the stack and pushes values
down as constructor parameters. A component never reads stack
configuration for a concept that belongs to its parent, and a parent
never reaches into a child's implementation detail to configure it. The
test: if two parents could plausibly pass different values, it is a
parameter; if no parent has an opinion, it is the component's own
business and no key should exist.

**Providers follow the same ownership rule.** A provider that is an
implementation detail of one component is constructed inside it and not
visible outside. A provider several components share is constructed by
the stack program and set on each of them: built inside any one of them
it would be reached into by the rest. Child resources inherit a native
provider through component `opts` — never re-plumbed per resource; an
invoke inherits only through a parent, so it names one. A native
provider's connection state (host, credentials) lives on the provider,
not on every resource that uses it. A dynamic provider has no provider
resource to inherit or to hold that state: it is pickled into every
resource it manages, so it carries no state at all. What it connects
to — the address, and the host key where one is pinned — is a declared
input of each of those resources, and any credential it needs is read
from stack configuration inside the provider's own process
([framework/pulumi.md](../framework/pulumi.md) §5.2). Custom providers
are code of their own kind and live in their own subpackage, apart from
the declaration logic that uses them.

**Every provider is explicit, and its credential is read at the line
that builds it** — wherever that line is, and by nothing else. A
provider and the secret that opens it are one thing, and separating them
means a reader has to hold two files in their head to answer "what does
this authenticate as". This is the one category of value a component may
read out of stack configuration for itself: a credential that configures
a provider and is read by nothing else. Everything else still arrives as
a parameter, and no such credential reaches any component's signature.
A program that follows this rule disables default providers for the
packages it builds providers for, which turns a forgotten one into an
error rather than a silent fallback. A provider with no credential is no
exception: the `physical` stack's Talos provider authenticates to no
account and is built from no argument at all, yet it is explicit, with
its package's default disabled, because the fallback is what the rule
removes, and a package with nothing to authenticate still has one. See
[rfc-002](../rfc/rfc-002-src-layout-and-the-gateway.md) §8.

**A credential that authenticates a stack's program to the estate's own
state backend, rather than a provider of that stack, is read by the stack
program from its workstation slot and handed down as a parameter.** The
`operator` client bundle is that credential: the `state-backend` stack's
hooks dump and restore through it, and the stack program passes its slot's
directory to the component that registers them. It is not copied into
configuration, which is committed and would carry the `operator` key into
every workstation's clone; the slot is its one copy per workstation
([credentials.md](../credentials.md) §1, rule 6).

**Stack configuration is where a provider credential lives**, and it is
the store the paragraph above licenses a component to read for itself.
Every one of them is there, however the value was obtained: minted from
a seed, or made by hand in a console, as the `github` stack's admin token
is ([framework/github.md](../framework/github.md) §1), and that token is a
config secret like the rest. How a credential is *obtained*
is the credential's own design and belongs in
[credentials.md](../credentials.md) §3; where it is *read* is the rule
above, and neither moves with the other.

**Cross-component facts flow through parameters; cross-stack decisions
flow through `conventions`.** StackReference is the exception and each
use needs a recorded reason. Today's uses each read a machine fact
that another stack publishes and that a program declares something
from. Two read `dns`, each zone's Cloudflare identifier, `zone_ids`,
which the cloud assigns when the zone is created and a public record
of a route row is declared in: `apps`, for an application's, and
`k8s-base`, for Grafana's where its roll of route rows publishes a
name (`kluster.stacks.k8s_base`). The rest read `physical`:
the `dns` stack reading the addresses of the cluster's front
([dns.md](../declarative/dns.md) §2); `k8s-base` reading the
addresses its `internet` pool is made of
(rfc-007 §4.4), and the OCID of each
cloud node's volume and of its primary VNIC, which the pull of OCI's volume
and VNIC series is configured with, since OCI names a volume or a VNIC in
those series by its OCID alone and the cloud assigns the OCID at the apply,
so no convention can carry it (`kluster.lib.stack_volumes`,
`kluster.lib.stack_vnics`, `kluster.components.monitoring.oci_metrics`);
and `apps` reading the same `internet` pool members, which a
cloud-side raw port's Service is declared at (rfc-008 §4.1). `k8s-base` and `apps` read those members through one
function, `kluster.components.cilium.internet_pool_members`. **A StackReference carries plain outputs only, across a
passphrase split**: it elides every secret output the reading stack
cannot decrypt, and `physical` is encrypted under a passphrase of its
own (rfc-005 §5.1). So a secret that one stack generates, needed by a
stack encrypted apart from it, travels as a config secret of the reader,
copied out of the producer's state by `credentials derived sync` — today
the kubeconfig `k8s-base` and `apps` open their Kubernetes provider
with ([credentials.md](../credentials.md) §3). **A value the program
cannot run without is read so that its absence stops the run at the
read**: an output with `require_output`, which names the output; a
config value with `require_secret`. A config value that is a copy a
command keeps in step with its source — today the kubeconfig — is read
with `get_secret`, and its absence is refused naming that command, since
`require_secret`'s own refusal sends the operator to `pulumi config set`
a value that is not theirs to type. Where a value that is there can still
be unusable — a blank string, or Pulumi's unknown sentinel, which a
targeted apply exports as an ordinary string — the reader checks it at
the read as well (`kluster.lib.k8s.kubeconfig_from`).
`get_output` answers an absent output with `None`. That is a known value,
and the program carries it on as one, so it is for an output whose
absence the reader handles itself. For an address that check is
`kluster.lib.stack_addresses`, which refuses an absent, an unknown or an
elided output by name, in a preview as in an update, and an address one
stack reads out of another is read through it.
Every reader of that kind is built on `kluster.lib.stack_outputs`, the one
home of what a StackReference hands back in place of a value and of the read
that checks it.

## Data: conventions, configuration, censuses

**`conventions` holds decisions and identities; stack configuration
holds operator-supplied values that can change between applies.** A
value this repository chooses (an address plan, a role, a port) is a
convention. A stable identity of something the design names — a
device's node id, a compartment OCID — is also a convention: an entry
that cannot be matched to the one thing it names is not a census entry.
Configuration is for the values an operator supplies or rotates:
credentials, knobs, measurements of the moment.

**A fact about the world that a system the program already reaches can
report is read by the run, not typed into configuration.** A
measurement belongs in configuration only when nothing the program
reaches reports it. The read is a resource that observes
([framework/pulumi.md](../framework/pulumi.md) §5.2), so a moved fact is a
diff of the run that reads it rather than a stale key: the site's
delegated prefix, which the ISP decides, is read off the gateway with
the /64 the firmware gives each network on it, so the exported
`delegated_prefix` and the held /64 subnets of the site networks follow
on every run.

**Related constants are one structure, not a flat namespace** — the
[illegal-states rule](README.md) applied to data: group them so that
using one without its siblings does not type-check or does not parse.

**A census lives with the programs that read it.** Count them — a
stack program or a script alike, and regardless of whether each
declares a resource from the table. One: the table is data in that
program's own area, beside the component that receives it and never
inside it. More than one: it is a convention, because `conventions` is
the only package a stack program and a script can both import. Which
program turns the table into resources does not enter into it. A roll
an operator supplies or rotates is stack configuration, not a census.

**A component receives the census it acts on**; it does not hardcode
the roll inside and accept a mapping it then ignores. If a component
requires specific entries, the requirement is in its parameter types or
validated loudly at its boundary — not implied by which keys it happens
to look up.

**A census parameter has no default.** Making the roll the default value
of the parameter that receives it satisfies the rule above to the letter
and defeats it: the signature reads as though the caller decides, while
a caller that passes nothing gets the table the component chose, and the
review question "is this table beside the component that receives it" is
answered yes by a component that behaves no. So the parameter is
required. A component with nothing to declare is handed an empty roll
explicitly; one whose roll no caller would ever vary keeps neither the
parameter nor the mechanism behind it, because an unused mechanism
driven by a table nobody can change is dead code rather than an
extension point, a layer kept for a case nobody has
([README.md](README.md), "A layer earns its place by what it spares the
reader").

**A census is declared in the terms of this installation, not of the
provider it is pushed to.** Where a table's natural statement is "these
things, in these places", the unit is that statement — the group and the
named set it applies to — and the per-member form the provider takes is
derived by one function in front of the component. Writing the table the
provider's way instead splices shared groups into every member, hides
members inside loops that fill them in, and leaves the decisions about
which member gets what sitting in the wiring. The test: can a reader
name the set a row belongs to by reading the row? The DNS record blocks
are one instance, the overlay roster (one entry per member, not one per
network object) another, and `Exposure` a third — it says what an
application's reachability *is* rather than which resources it
produces.

**A row is composed of its independent concerns, each typed to carry
only what applies to it.** Where a row answers several questions that
vary independently, each is a field of its own, and a field's type
carries what only that answer means, so a combination that means nothing
cannot be written. One enumeration over the cross-product of the answers
is the shape this rule replaces: every combination becomes a value to
name, and a value that means nothing is one more to refuse by hand.
`Exposure` is the instance (declarative/dns.md §5): which audience is
three peer fields, `internet`, `lan` and `media`, and how is the row's
type, so a reason for publishing past the proxy is a value of `internet`
alone, and a route's gate, which does not turn on how its name is
published, is a field of its own. What a type still cannot say is
refused where the row is constructed, so the module holding a census
that breaks it does not load; a relation between rows stays an invariant
of the census.

**A census is the source of truth, and no test restates it.** A check
that holds one reader of a census against another agrees with whatever
the census says; a check that holds the census against a copy typed in a
test can fail only for whoever edits the census, and goes green again as
soon as the copy is moved to match ([testing.md](testing.md)). What a
census's tests hold are its **invariants** — relations between entries
that a row's type cannot carry — and its **derivations**, whose expected
outputs are literals precisely because a derivation can move with no new
value typed anywhere. A row's coupling to the world — the dataset
already at its mount, the leases already pointing at its address, the
port the appliance already binds — is stated on the row itself, and
proven at the tier that can consult that world.

**A seam test names the side it holds still.** The seam is wherever the
census is not the other side's source: a file no import reaches (a
workflow, a rendered configuration, the transcript of what a device
serves), or another program's own spelling of the same decision. Those
can disagree with the census, which is what makes them able to catch it,
and which rows they catch is a property of the rows — the map the
`credentials` command pushes from spells `ZEROTIER_PHYSICAL` and
`ZEROTIER_DNS` out, so renaming the `dns` Environment reddens its check
and renaming `apps` does not. An assertion whose other side turns out to
be the census itself is deleted rather than left reading as a guard.

**A census's invariants and seam tests live in
`tests/test_conventions.py`** — the suite that mirrors the package the
censuses are declared in — whatever program reads the census, and never
in a suite named for one of those programs. A reader looking for what
holds a census still then does not have to know which program reads it,
and the check does not sit behind that program's fixtures: a
module-scoped `autouse` fixture errors every case in its file when the
program fails to run, so a check kept there is out of reach at exactly
the moment it is wanted, which is when that program's own cases are
failing. The invariants sit beside the seam tests because they answer
the same question about the same table: is it still what it says it
is.

## Resources and their contents

**Runtime behavior belongs to the runtime.** Pulumi declares the
desired state; what happens after the apply is the target system's job,
expressed in that system's own mechanism — not reconstructed in Pulumi
declaration order, resource `depends_on`, or glue scripts. Pulumi's
dependency graph orders the steps of one apply, nothing else. The canonical
case: dependencies and start order between systemd units are declared
in the units (`After=`/`Requires=`/`BindsTo=`), never in the order
resources happen to be created or in boot scripts.

**What one apply rolls, the program orders as well.** A wait at a
workload's start asks whether a thing answers now, and one that the same
apply is about to replace still does. So where a workload waits at its
start for another that the same program rolls, it depends on that one in
the program too. The edge is derived from the declaration the wait reads,
never written beside it (`kluster.components.apps.startup`). It is worth
what the provider waits for, since a step begins once the steps it
depends on have ended: a Deployment's ends when its new pods are ready,
and a `Cluster`'s as soon as it is written, so a `Cluster` gives no edge.
Nor does a need that is ready only once its dependent has moved, since
the two would hold each other until the provider gives up.

**A logical name is chosen, never derived from a value that can
move.** A resource's logical name is half of the URN its state is keyed
by, so renaming one is a delete and a create — not a rename. A name
built out of an address, an endpoint, a hostname or any other value the
target can be given a new one of therefore turns relocating that target
into a delete and a create of everything declared against it, all at
once, for a change the target itself never noticed. Name a resource
after the thing it is declared against as the census identifies that
thing, and let the movable value be an ordinary input: the instance,
not the address it currently answers on. The same holds for anything
else a name is spliced from — a value that is configuration is a value
someone may edit.

**A type token is chosen too, and it names a kind of this installation.**
A component's type token is the other half of its URN, and every
resource beneath the component carries it in the type chain of its own
URN, so changing a token is a delete and a create of the whole subtree.
The token therefore names what the component *is* in this installation:
not the module that implements it, which moves whenever the source tree
is reorganized, and not a stack that declares it, which a reusable
component does not belong to. Its form is `kluster:<area>:<Type>`. The
area is the part of the design the kind belongs to, one of the packages
of `kluster.components` (Layering, above), spelled as that package was
named when the token was chosen; the type is the kind's own name, the
class's, in upper camel case; nothing sits between them, neither a
submodule nor a stack. `putils.Component` computes no token. Each class
that is constructed states its own in its class statement —
`class Gateway(Component, pulumi_type='kluster:gateway:Gateway')` — a
subclass included, because one that took its base's would file two
kinds under one type; a class that states none is refused when it is
constructed, and an abstract base, never registered, states none.
`tests/test_component_tokens.py` holds every component class in the
tree to the form. Once a stack holds state under a token, the token
does not follow its package or its class when either is renamed. A
change that has to happen anyway is `aliases=[pulumi.Alias(type_=<old>)]`
on the component, which the engine carries down to every resource
beneath it, and the alias is dropped in a later change once every
stack's state carries the new type.

**A dynamic resource's token is chosen the same way, in the form its
SDK allows.** The token is part of the URN of the resource, so it too
names a kind of this installation and stays put once a stack holds
state under it. The SDK registers every dynamic resource as
`pulumi-python:dynamic/<module>:<name>` — the package half is what
routes the resource to the dynamic provider, so it cannot be `kluster` —
and the class statement gives the rest:
`class DeviceFile(dynamic.Resource, module='device_files', name='DeviceFile')`.
Its form is `pulumi-python:dynamic/<area>:<Type>`. The area is the
package of `kluster.providers` that defines the kind, spelled as that
package was named when the token was chosen, underscores and all; the
type is the class's name. It is the provider's package and not the area
of a component that declares the resource, for three reasons: a provider
is shared by whichever components declare its resources, so naming one
of them would become false when a second one does; a provider sits below
the components in the layering and knows none of them; and the URN
already carries the declaring component, whose type heads the
resource's type chain. A class that gives neither `module` nor `name`
is registered under `pulumi-python:dynamic:Resource`, which every such
class shares. Nothing refuses one at construction, so
`tests/test_component_tokens.py` holds every dynamic resource class in
the tree to the form. A change of token that state already holds is an
alias on the resource itself, `aliases=[pulumi.Alias(type_=<old>)]`,
since a component's alias moves the type chain its children inherit and
not a child's own type.

**A dynamic provider says what it is doing through `pulumi.log`.** Its
operations run in the process the provider host starts, where nothing
configures the standard `logging` module, so a line written through it is
dropped, and the operator sees none of it. `pulumi.log` is the engine's
diagnostics: `pulumi` draws each line on the stack's row while the run goes,
at a terminal and under a pipe alike, and lists them at the run's end. The
row is the stack's, not the resource's, since a provider has no URN to
attach a line to, so a line names what it is about. A long step -- a fetch,
a decompression, an upload, a wait -- follows the rule every script does
([python.md](python.md), "A long step says what it is doing before it
starts") through that channel, and a wait that polls says so at each
attempt.
`src/kluster/providers/ruff.toml` bans `logging` there, so `ruff check`
refuses an import of it anywhere under `src/kluster/providers/`.

**A dynamic provider's `check` refuses what the operation would take and
then leave wrong**, and nothing else: a value the target stores as sent
but acts on as something else, one that leaves the target unreachable to
the provider, or one that the provider's own write or record would not
carry to the target — a field only a reset sets, a repeat its keyed
reconcile drops. `check` is where a refusal reaches a preview, which
dials nothing, so such a value is refused there, and the refusal names
the source that shows it. A value the
target refuses itself, with its own reason, is left to the write that
meets it: refused again offline, it is a second copy of the target's
rules, which goes stale as the target changes, and buys only an earlier
failure. Nor does `check` refuse a shape the input's type already holds:
a `TypedDict` that `basedpyright` strict holds on the caller is that
refusal. The AdGuard provider's refusals are an instance of it
(`kluster.providers.adguard.configuration`).

**A refusal `check` makes of a declared input is a `CheckFailure` naming
the property**, and is not raised. The engine prints each failure on one
line, with no traceback, and every failure of the resource in one run
([framework/pulumi.md](../framework/pulumi.md) §5.2). Beside the reason it
prints the property's value, whole unless the program marked the input
secret or the configuration holds that value as a secret, so a failure
names a property whose value may be printed. A `check` that fails at what
it does itself, such as opening a session or reading the target, raises as
any operation does, a declared input the session cannot be opened with
included ([python.md](python.md), "A custom provider's refusal is a
built-in `RuntimeError`").

**A child's logical name carries its component's `name`.** A URN
qualifies a logical name by the chain of parent *types*, never by a
parent's name, so two components of one type that each declare a child
of one type under one name — two `ManagedRepository`s each holding a
`BranchProtection('main')`, two repositories each with an Environment
of one name — register one URN twice. The engine refuses the second,
and the repair is a rename, which is a delete and a create: for a
`RepositoryEnvironment` one that discards its secrets and forces a
`credentials derived sync`, for a `BranchProtection` an unprotected
window. So a child's logical name carries the `name` of the component
the URN places it under — the nearest component above it on the parent
chain, whatever code declared it: `name` alone for the resource the
component *is*, `f'{name}-…'` for the rest. That value is chosen, so
the rule above is satisfied, and applied at every level it makes every
name unique across instances of the whole type chain. A name is not
what keeps two resources off one place on a target: the URN qualifies a
name by parent types, so two components of different types can each
declare one device path, endpoint or record and register cleanly —
one-place-one-resource is an invariant over the declared inputs,
asserted on the program. It is about *logical* names only: a singleton
whose physical name comes from `conventions` with autonaming disabled
keeps that physical name. Landing the rule on a child that state
already holds under the old name is `aliases=[pulumi.Alias(name=<old>)]`
on that child, dropped in a later change once state carries the new
URN.

**In a stack whose state is committed, an output that identifies a
principal is declared secret** with `additional_secret_outputs` wherever
the provider does not mark it — the OCID of the user that made a bucket —
because the checkpoint is published at the push
([framework/pulumi.md](../framework/pulumi.md) §3.3). **Where that property
is also an input, the program passes the input as a secret**
(`pulumi.Output.secret`): the engine wraps the output it is told to and
leaves the input as the program passed it, and the checkpoint check refuses
a declared-secret property in the clear on either side. The name is the
provider's output name, which a test holds to the output names on the
resource's SDK class, since a misspelled one leaves the real output in the
clear and nothing notices. The checkpoint check is the backstop that
catches the one missed, not the mechanism. An identifier that names a
credential without authorizing anything — a B2 key's id, which the
provider makes the resource's id and the engine cannot mark — is not a
principal: as an output it stays in the clear, and where configuration
holds one as a secret, the program reads it as one.

**An input that the provider updates in place, but that the target reads
only when it is created, is never left to be updated in place** — boot
configuration, a boot image. It is declared `replace_on_changes` where a
change must rebuild the target, or `ignore_changes` where another owner
keeps the running target current, and the option carries its reason
beside it at the declaration. What the engine does with such an option
is read in the changelog at each `pulumi` bump
([operations.md](../operations.md) §1). The `state-backend` instance
carries both: its `metadata`, the Ignition, replaces the box, which the
provider also plans for a changed `user_data` and the option states for
every key; and its image is ignored once launched, since Zincati keeps
the running box current, where an update in place would replace the
running box's boot volume without the dump hook that a replacement runs.

**An input that the provider sets only at creation, declared for a
resource that exists and is not to be replaced for it, is held out of the
diff with `ignore_changes`, and reaches the resource at its next
creation.** The engine puts an ignored input's prior value in place only
for a resource it keeps: one that it creates, or creates again in a
replacement, takes the program's value. The resource is protected, since
a replacement for any other reason would then take the input at a moment
nobody chose. The declaration says beside the option what the existing
resource holds until then, and where that is read. The network load
balancer's `reserved_ips` is one: the balancer that exists keeps the
address OCI gave it, and the balancer created next takes the reserved one
([declarative/physical.md](../declarative/physical.md) §1).

**First-boot input that is a resource of its own is replaced with the
resource whose replacement makes the next boot a first boot**
(`replace_with`): for the homelab worker's seed volume, the disk the
worker boots from, whose STATE partition decides it. An `ignore_changes`
on such a resource keeps a running target's later changes off it, and
alone it would leave a rebuilt target booting the launch value, because
the replacement that carries an ignored input current is the resource's
own. An input of the target itself, as the control planes'
`metadata.user_data` is, needs nothing more. The seed carries both
options, each with its reason beside it.

**A `ConfigMap` or Secret the program writes, for a container that
reads it at its start and keeps running on what it read, is immutable
and carries no stated name, and the pod names it by the resource's
`metadata.name`** — the Kubernetes case of the input read only at
creation. A change to its content is then a new object under a new
name: the pod template that names it changes, and the workload rolls
onto it inside the run. Under a stated name the provider deletes the
object and creates it again, nothing in the template changes, and the
pods keep what they started with. The one construction path of such a
`ConfigMap` is `kluster.lib.k8s.immutable_config_map`, whose docstring
holds the provider's mechanism. `reloader` is for a Secret a controller
in the cluster writes, whose content the program never holds and which
changes outside a run; as installed here it rolls on an update of an
object and never on a create. A workload carries the annotation of
`reloader` only where it reads such a Secret. An entry of
`initContainers` that merges the object into what a container then
reads leaves that container running on what it read. A reader that
follows the object needs no roll: a sidecar loading by label, or a
process that reads a file of the object's mounted directory again as it
runs, since the kubelet keeps that directory current. A file mounted by
`subPath` is never updated, so nothing that reads through one follows
the object. For a `ConfigMap` or Secret a chart renders for such a
container, the roll is the chart's: the pod template carries a checksum
of it, by the chart's own switch where it has one, and otherwise by a
value the chart renders as a template.

**A `ConfigMap` the program writes for a reader that ends is declared
the same way, though no container is left running on it**: a CronJob's
pod, and an entry of `initContainers` that carries nothing of the object
into what a container of the pod then reads. What such an object holds
is written against the template that names it, a script against the
variables, the arguments, the mounts and the image its container is
given. Under a stated name the object is replaced ahead of that
template, and stays ahead of it for as long as an apply that stopped
part way is left: a pod of the old template starts on the new script,
and a script that newly reads a variable runs where none is set. Under
a generated name each template names the object written with it, and
the old object stays until a run completes. Where the program digests
the spec that would name the object, so that the spec holds no value
known only at the apply, the script is the container's command and no
object holds it. A Secret is left out, since a credential means the same
to every template.

**A resource with a stated physical name, on a target that refuses a
second object under one name or adopts the existing one, is replaced
delete-first.** Create-before-delete asks the target to hold two objects
under one name. Refused, the replacement fails. Adopted, as the libvirt
provider adopts a volume, the closing delete removes what the create
just wrote, in a run that reports success. A provider's own diff orders
only the replacements it plans, as the Kubernetes provider's does for a
named object that keeps its name and namespace. A replacement the engine
decides without asking the provider takes its order from the resource's
own `delete_before_replace`, and without one is created first; among
them are a targeted `--replace` or taint, and a replacement that
`replace_with` carries over from another resource, except that a
delete-first replacement of that other resource deletes it first
whatever its own option says. So on a target that refuses, a provider
whose diff orders the replacement is enough, since what that diff does
not plan is either deleted first or refused at its create before
anything is deleted. On a target that adopts it is not, and the resource
declares `delete_before_replace` whatever its provider's diff does; so
does every resource whose provider's diff does not order the
replacement, either way with the reason at the declaration. A provider
this repository writes may answer an adopting target in its delete
instead, by removing only the object that resource's own create wrote,
which makes either order safe. The create records an identity of its own
write that any later write changes, whatever that write contains: the tag
a store answers a write with, or the file number and status-change time
(`stat -c '%i %Z'`) of what a staged write's rename put in place. An
identity derived from the content, such as a digest, is the same for a
replacement that writes the same bytes, so the delete would remove that
replacement all the same. A delete that finds another write there leaves
it and says so rather than failing, since an original whose delete fails
stays in state, and that delete is retried, and fails again, on every
later run. A refresh carries the recorded identity rather than reading it
from the target, since it reads that original as well. A create that
writes nothing new where the object stands, as `mkdir -p` does on a
directory that is already there, has no identity to record, so its
resource declares the option. A target that holds two objects under one
name between the create and the delete, as AdGuard's rewrite list does,
needs neither. For example, a target that refuses: a B2 bucket, whose
name is unique across all of B2. A target that adopts: the
homelab worker's disk, a libvirt volume. A create that writes nothing
new: the site's BGP configuration on the controller, whose create takes
an identical configuration as its own.

**A resource whose replacement is an operation with an order of its own,
which the engine cannot hold, is protected**, so a replacement the
provider plans is refused instead of run. Neither order the engine knows
fits such a replacement: the operation's own steps — a reading, a drain,
a wait on another system — sit between the delete and the create, and
either order run straight through skips them. The engine refuses a
replacement of a resource protected in the program and in the state
whether the provider plans it, `--replace` or `--target-replace` asks
for it, or an earlier run left it pending replacement, and in an
update it stops at that step, before it creates the replacement. An
update in place
passes, and a refresh drops the resource when it reads back without an
ID, whatever its `protect`. So the operation runs outside the program:
the resource leaves the state through that refresh, and the next `up`
creates it again, protected as the program declares it. The refusal
needs the state's protection as well as the program's, and a change to
`protect` alone
plans nothing: a preview reads the resource as unchanged, and the next
`up` that runs writes the flag into the state. The option carries its
reason beside it at the declaration. For example, a cloud node's
instance, whose replacement replaces an etcd member
([declarative/physical.md](../declarative/physical.md) §1).

**An object a resource stands for on the machine running the program is
placed under the project and stack it belongs to.** The identity a
create records tells its delete whether the object is still that
create's write, not who else declares it: an object two live resources
declare belongs to the last to write it, whose delete removes it from
under the other. So the
identity presumes one live resource per object, as a delete by name
does. Within a stack that is one-place-one-resource, the invariant over
the declared inputs above. Across stacks no program sees both
declarations. So an object a resource stands for on the machine running
the program, which the runs of every stack there share, has the
project's and the stack's names in its place. Both are names the stack
has on every machine, so one declaration keeps one place wherever it
runs. An object whose name is made unique where it is made, as a
`tempfile` directory is, is no other resource's to declare, and its
place needs neither name. A file the program writes on every run, with
no resource behind it, is a working file, and the rule for working
files is [credentials.md](../credentials.md) §4.4's. Today: the Talos
image cache,
`IMAGE_CACHE/<project>/<stack>/` (`components/talos/image.py`).

**Adopted resources graduate to declared.** `import` is step one of
adoption; the end state is an explicit declaration whose fields are
owned, with `ignore_changes` shrunk to what genuinely belongs to
another owner. A resource that stays fully ignored has no owner.

**Rendered configuration comes from files** — see
[python.md](python.md)'s long-literals rule; the loading mechanism is
shared, one per repository, not re-invented per component.

### The program declares constraints, not conclusions

Where a runtime mechanism derives an answer — the scheduler placing a
pod, a volume binding on the node its consumer runs on — the program
declares the fact the mechanism derives it from: the device a pod
requests, the volume it mounts, the egress it needs. It never states the
answer. A conclusion written into a declaration is a second statement of
a fact the mechanism already holds. It agrees until the fact moves, and
then the program forces the old answer. A pod that requests a GPU is
scheduled only onto a node that offers one, so nothing restates the
device's node label, and a mover takes its placement from the workload
that uses the volume rather than from a copy of that workload's
requirements. Where a constraint has to be written explicitly, it is
built from the declaration that implies it and says which fact it stands
for. A conclusion about where something runs belongs in planning
documents and nowhere in the program.

## Review questions

The architecture reviewer's standing questions, for the review stage
([framework/dispatch.md](../framework/dispatch.md) §3):

-   Is every new config key read at the right layer, and is every new
    constant a decision in the right home?
-   Is every new table written in this installation's terms, with the
    provider's per-member form derived rather than written out, and does
    every census parameter arrive without a default?
-   Does every case that holds a census against something have a side
    the census is not the source of, and does no test restate a
    census's typed content ([testing.md](testing.md))?
-   Does every new resource hang off the right component, with native
    providers inherited rather than re-plumbed, and a dynamic resource's
    address and pin declared as its own inputs?
-   Would the diff's names survive the "no metaphor, one term per
    concept" test, and is every logical name built only from values
    that cannot move?
-   Does every child's logical name carry the `name` of the component
    the URN places it under?
-   Does every new component state a type token of the form
    `kluster:<area>:<Type>`, every new dynamic resource one of the form
    `pulumi-python:dynamic/<area>:<Type>`, and does every changed token
    carry an alias to the type a stack's state holds?
-   Does every `Resources` basis match its source — the legacy
    declaration as `kubectl get` reads it, each peak as its query reads
    it over the window it names? Is a `Legacy` basis read for the shape
    of the need (CPU in bursts, memory spiking per request, a peak
    that ran into its limit) rather than for its numbers? Does each
    measured basis name the limits in force across its window, one
    value of each, as `kube_pod_container_resource_limits` reads them?
    Does every reason a limit carries say why it stands where its
    reading does not hold it — why a peak above it is not this
    container's need, why what the limit cut is not, or what a limit no
    reading was taken under rests on until one is — and does a reason
    kept across a re-reading argue from that reading's figures? Does
    the reading cover each node class
    the container can be scheduled onto, or does the declaration say
    which it does not cover and why that is acceptable
    ([cluster/nodes.md](../cluster/nodes.md) §4.4)? Does each start's
    `window` match what the rendered pod's probes allow, its memory
    count its binary's pages, read under no memory limit it ran into,
    and its time come from a node class the pod can be scheduled onto?
    Does each `Unprobed` reason hold of the rendered pod, which carries
    no startup, liveness or readiness probe
    ([declarative/workloads.md](../declarative/workloads.md) §1)?
-   Does every `ConfigMap` or Secret the program writes for a container
    that keeps running on what it read at its start carry no stated
    name, and every `ConfigMap` it writes for a reader that ends, does
    the pod template of a chart's workload change with each `ConfigMap`
    or Secret the chart renders for such a container, and does a
    workload carry the annotation of `reloader` only for a Secret a
    controller writes?
-   Do the comments say anything the code already says?
