# Python Readability

General Python style for everything in this repository — stack
programs, scripts, tests alike.

## Baseline: the Google Python Style Guide

The [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html)
applies where it applies; where it conflicts with this repository's
rules, **this repository wins**. The known deltas:

-   Formatting and import order are `ruff`'s, not `pyink`/`isort`'s;
    line length and quote style come from `pyproject.toml`. The length
    binds what `ruff format` wraps, and neither a docstring nor a comment.
-   Type annotations are not "encouraged", they are required:
    `basedpyright` strict passes clean on `src/` and `tests/` (AGENTS.md
    has the enforced relaxations).
-   Docstrings follow the Google shape but the comment discipline of
    [README.md](README.md): contract only, no narration.

## Repository rules

**One idiom per job inside a unit.** A function that assembles a list
picks one way to do it (comprehension, `append`, `extend`, unpacking)
and uses it throughout; mixing forms makes the reader hunt for a
difference that is not there.

**Data shapes are honest.** A parameter that must contain specific
keys is not a `Mapping` — it is a `dataclass`, a `TypedDict`, or
separate parameters, so the requirement is in the signature instead of
in the body's lookups. A function that ignores part of what it accepts
takes less. Such a type is a layer that earns its place
([README.md](README.md), "A layer earns its place by what it spares the
reader"): a call that leaves out a required key fails to type-check.

**Validation happens at the boundary, loudly and by name.** Input
crosses from untyped to typed in one place, and a shape mistake is
reported as "what is wrong with which entry", never as a downstream
traceback.

**A design document naming `pkg.module.NAME` names the home, not the
call site.** A table in an RFC or a design document says where a value
lives, in the same voice as the row beside it naming a configuration
key; it is not telling a caller how to spell the import. How a package
is imported from is the package's own statement, made in its
`__init__.py` — which of its surface is re-exported flat, and which
modules are read qualified — and nothing outside the package overrides
it. `conventions.providers.CLOUDFLARE_ACCOUNT` in a design table
therefore says the constant lives in the `providers` module of
`conventions`; whether a caller writes it qualified or flat is answered
by `conventions/__init__.py` and by nothing else.

**A lint rule that is wrong at a line is silenced at that line.** Where
`ruff`'s rewrite reads as well as the line it flags, the line takes the
rewrite. Where it does not, the line carries
`# noqa: <code> -- <reason>`, and the reason is true of that line: what
about this line the rule misreads, not what the rule gets wrong in
general. RUF100 fails a `noqa` that suppresses nothing, and the type
check fails a `# pyright: ignore[<rule>]` whose rule hits nothing on its
line, so neither exception can outlive the hit it excuses. A rule's
selection is never narrowed for a path, or for the project, on account
of a few lines: an ignore by path turns the rule off for every line that
will ever be written there, and the next real hit passes unseen. A
project-wide or per-file ignore is reserved for a rule that is
systematically wrong for a class of files, and the reason written beside
it says why the class, not a few lines, is the unit.
`allowed-confusables` is none of these: it tells the confusable-character
rules which character this tree uses on purpose, and every one of those
rules still runs everywhere.

**A long step says what it is doing before it starts.** A script logs
what it is about to do before any step that can take more than a second
or two: a network call, a poll, a batch. A wait also says what
condition it waits on and how long that usually takes. The result line
after the step stays; the line before says what is happening, the line
after says what came of it, and neither replaces the other. Where a
script waits on a process whose own output may not say what that
process is doing, the script narrates the wait itself. The reason is the
operator watching the run: with only after-the-fact lines, a silence
reads the same whether the step is working, waiting on something the
operator could fix, or hung, and a silence that was announced is one
they can read. This is runtime output, not documentation, so the
as-built rule of [README.md](README.md) does not reach it: it describes
the process as it happens, where docs and comments describe what is.

**A refusal reaches the operator as one line.** A refusal a script's
`main` can receive derives from `kluster.lib.Refused`, and its message is
a sentence for the operator that says what is wrong and, where there is
one, the repair. A `main` that some call can reach a refusal through
catches `Refused` by that one name, and names beside it only what code
that cannot import `kluster.lib` raises: the standard library, a third
party, `kluster.conventions` (below `lib` in the layering), and a
program that runs with no code of this repository beside it
(`lib.state_backend.table`), each for a call that raises it. It turns
what it catches into one line and its own refusal exit status, never a
traceback. A refusal type keeps a built-in base beside `Refused` only
where an `except` of that built-in must receive it.

**The receiver of a refusal decides its type.** A refusal a script's
`main` can receive takes the type the rule above gives it: a `Refused`
wherever the code that raises it can import `kluster.lib`. A refusal a
Pulumi program makes while it declares its resources, in a constructor,
in an `async_output` coroutine that prepares a resource's input, or in an
`Output.apply` callback, is a built-in `ValueError`: a component's, a
stack program's, or that of code in `kluster.lib` or
`kluster.conventions` which only a declaration calls. It ends the run in
the engine, where no `main` of this repository catches it, so `Refused`
there would promise its reader a catch that does not exist; and it is
`ValueError` among the built-ins because what a declaration refuses is a
value it was given or has read. A refusal raised by code a script calls
too keeps its type when it passes through a function only a declaration
calls. The operator is shown the same for either type: `pulumi preview`
reports `Program failed with an unhandled exception` and a traceback,
whose last line is the type's name and the sentence. The sentence is
therefore written as a script's is, with the repair where there is one.
When a refusal takes a type of its own instead is
[testing.md](testing.md)'s rule ("Refusals are told apart by type, and a
type has a reader beyond its tests").

**A custom provider's refusal is a built-in `RuntimeError`, unless the
provider itself catches it by name.** What a provider raises in an
operation the engine calls, or in the `configure` that runs ahead of the
first, is received by the provider host, in a process of its own. The host
catches every `Exception` alike and hands the engine the formatted
traceback as text ([framework/pulumi.md](../framework/pulumi.md) §5.2). So
nothing outside the provider can catch the refusal by name, and the engine
does the same whatever its class. The class changes only the name that
leads the traceback's last line, ahead of the sentence, so the sentence is
written to stand without it, as a script's is. It is `RuntimeError` among
the built-ins because what an operation refuses is most often the target
as it found it, and not a value it was given. A type of its own stands
where code of the provider catches it by name before it leaves
([testing.md](testing.md), "Refusals are told apart by type, and a type has
a reader beyond its tests"), and there the type can decide what the state
keeps: a `delete` that catches it and returns takes its resource out of the
state, and one that raises keeps it there. Today's instances are
`RewrittenAtPath` of `kluster.providers.device_files.ssh`, which a file's
delete turns into a warning and a return; `NotAnswering` of
`kluster.providers.postgres_tls`, which the wait tries again; and
`BatchRefused` of `kluster.providers.unifi_zone_policy_order`, after which
the rank reads the pair and sends once more. Which refusals `check` returns
instead of raising is [pulumi.md](pulumi.md)'s rule ("A refusal `check`
makes of a declared input is a `CheckFailure`").

**Whatever a custom provider raises is printed, with everything chained
under it.** The traceback holds the sentence of the exception and of each
one it was raised from, or raised while handling, and the engine prints
it, in a public log wherever CI makes the run
([framework/ci.md](../framework/ci.md) §2). A provider holds its secret
inputs and its credential in the clear, and the engine hides only a value
the stack's configuration holds as a secret at that run, and only where it
stands whole ([framework/pulumi.md](../framework/pulumi.md) §5.2). So a
sentence names a secret input or a credential and never carries its value,
and does not count on the engine to hide it. An answer from the target is
relayed whole only where it cannot hold a secret the provider sent. Where
the command that answers is the caller's, as a device file's hook is, the
caller holds it to that. And a refusal raised from another exception is
raised `from None` unless that exception's sentence holds only what the
provider's own may.

**A refusal by a program that runs in a pod is a built-in `ValueError`,
unless the program itself catches it by name.** The rule is for the programs
under `src/kluster/components/`, each of which runs under a `main` of its own
in an image that holds no `kluster.lib` to import `Refused` from. A refusal
such a program does not catch ends the run with a traceback in the pod's log,
and a handler that names a base class, as the commenter's names `Exception`,
treats alike every class it takes. So the class changes only the name that
leads the traceback's last line, and the sentence is written to stand without
it, as a script's is. It is `ValueError` among the built-ins because what such
a program refuses is most often a value it was given or has read: its
settings, or a document it fetched. A type of its own stands where the program
catches it by name ([testing.md](testing.md), "Refusals are told apart by
type, and a type has a reader beyond its tests"), and there the type decides
what the program does: `Refused` of
`kluster.components.apps.qbittorrent.settings` ends the run on one line, where
a `ValueError` of that program ends it on a traceback. A refusal raised for a
library that takes it by name has the library's type:
`kluster.components.apps.memhub.server` sets `mask_error_details` on its
`fastmcp` server, and under that setting the sentence of a `ToolError` reaches
the caller and that of a `ValueError` does not.

The rules above reach a script's refusal, a declaration's, a custom
provider's and that of a program that runs in a pod, and stop there. They
give no type to a refusal a resource hook raises.

**Long literals are not code.** Another program's configuration
language (a config file, a rules program) lives in a file beside the
module, loaded by the shared mechanism — string literals in Python are
for names and one-liners the code owns.

**A module the tests replace an attribute of is imported as a module,
never by member.** A replacement is one assignment to the module's
attribute, which reaches only callers that look the name up there at call
time, while `from module import name` binds a copy that the replacement
never reaches. `kluster.lib.workstation` is such a module: the harness
replaces its `slots` (framework/testing.md §1.1), and a reader that held
`slots` by member would go on reading the operator's own files. The
modules that `ruff` refuses a member import of are the list `banned-from`
in `pyproject.toml`, and a change whose test replaces an attribute of a
module that is not on it adds the module. Two forms need care:

-   `ruff` reads the absolute import alone. `from .module import name` is
    under the rule as well, and review holds it.
-   Where a package is on the list, `ruff` takes `from package import module`
    for a member import. So its module is imported by path,
    `import package.module as module`, or read through the package where
    that binds it, as `conventions.routes`.

## Tests

A test case reads top to bottom as: irrelevant setup out of sight
(shared fixtures and builders), the setup that *is* the case, the act,
the assert. Rules that keep it that way:

-   **Shared machinery is shared.** Mocks, fakes and builders used by
    more than one module live in one place (`tests/` helpers,
    `conftest.py`), not re-grown per file; a fixture used by one module
    stays private to it.
-   **A case states only what it tests.** Setup that any case needs,
    but no case is *about*, belongs in a fixture; if a reader cannot tell
    which line the test is about, the case is doing too much.
-   **The name is the sentence.** `test_<the claim being proven>`, and
    the body proves exactly that claim — one behavior per case.
-   **Not too DRY.** Tests have no tests, so their correctness must be
    self-evident: no fixture where none is needed, literal values over
    helper functions where a literal is readable. A fixture or a helper
    is a layer, and earns its place in a test as anywhere else
    ([README.md](README.md), "A layer earns its place by what it spares
    the reader"). This complements
    "irrelevant setup out of sight" rather than competing with it —
    abstract the setup that is *not* the point into clean modules with
    clean interfaces, and keep the values that *are* the point literal
    and in view. Readability licenses no assertion: which values a
    case may hold still as literals is [testing.md](testing.md)'s rule.

**In a test module, a claim belongs at import time when the collection
itself depends on it** — a value that sizes a parametrization, or a
property the collection itself relies on, without which the set of cases
collected is wrong. Those have no case to live in: the collection they protect
happens first, and a parametrization that collects short still reports
green, so nothing that runs later catches it.

**Everything else belongs in a case, and the cost that decides it is
blast radius.** An assertion that fails during collection names a
*module* rather than a claim, and takes down every unrelated case in the
run — sibling modules importing the same table included — so whoever
added one entry to a table gets no results at all instead of one run
showing everything left to fix. A case failing beside its passing
neighbors costs one line of output; a collection error costs the run.

**An import-time assertion's message is all its author sees.** No case
name frames it and no fixture output accompanies it, so the message
carries the set difference — which entries are missing, which are
unexpected — rather than a bare truth value.
