# Agent notes

What an agent needs before touching anything here. The protocol around
the work — how it is dispatched, reviewed, and reported — is
[docs/framework/dispatch.md](docs/framework/dispatch.md).

**A session begins with `mise x uv -- uv run dispatch status`**, which says
what it holds, the next command of each, and what waits for anybody. Claude
Code prints it at the start. **An agent that was given a brief does not run
it, and reads [docs/framework/roles.md](docs/framework/roles.md)**: its §1,
and then the section of the role that the brief names. **With one issue to
do and no brief, read the first page of dispatch.md and nothing after it**:
each step from filing to landed with its command, and what to do when one
refuses.

Claude Code reaches this file through the root `CLAUDE.md`, which
imports it, so every session reads it. The rest of what a session needs
is in the repository's `.claude/`: the definitions of its agents in
`agents/`, which name roles.md, and `settings.json`, which holds what every
session here runs under. Today that is the hooks and the deny rules that
refuse sooner what the dispatch protocol refuses
([dispatch.md](docs/framework/dispatch.md) §2.2), and
the exclusion that keeps a workspace's own copy of these instructions
from loading as a second set. Those are the
only tracked paths under `.claude/`, each named in `.gitignore`;
everything else there is ignored, and a setting or permission rule of
one's own goes in the ignored `.claude/settings.local.json` — saved to
`settings.json`, it is an edit to a tracked file, which `jj` snapshots
into the working copy.

## Environment

* ALWAYS use `mise x uv -- uv` to manage python environment of the project
* ALWAYS run tests under a timer — the `timeout … pytest` form under "The
  gate" — so a hang ends the case, or the run, instead of waiting forever

## The gate

A change is done when every one of these passes. CI runs the same set,
except where a bullet says otherwise:

* `mise x uv -- uv run ruff check` and `ruff format --check`
* `mise x uv -- uv run typecheck` — `basedpyright` strict and clean,
  under a heap a full run of the tree does not exhaust, judged by exit
  status 0 and not by the `0 errors` line, which also prints beside a
  failing status: 3, when `basedpyright` logs an error of its own, and
  5, when the run emptied its type cache anyway, which drops the report
  of a `# pyright: ignore` that suppresses nothing
  (`kluster.scripts.typecheck`). The environment may be kept outside the
  workspace ([dispatch.md](docs/framework/dispatch.md) §1.2).
* `mise x uv -- uv run lint-imports` — the layering contract below
* `timeout 3600 mise x uv -- uv run pytest` — a per-case bound inside
  the run (`pytest-timeout`, configured in `pyproject.toml`) fails a hung
  case by name and lets the run go on to its summary; the outer `timeout`
  is a hang guard for what that bound cannot reach, about three times the
  run's duration on the slower class of CI's hosted runners, read off the
  record of CI's runs and read again when the suite outgrows it. Which
  form and why:
  [docs/framework/testing.md](docs/framework/testing.md) §1.
* `ltex-cli-plus` on every markdown file touched outside the generated
  `sdks/` — how it reaches the repository's word lists is under "Writing
  the prose". CI runs it the same way, over the markdown the pull request
  changed, or over every markdown file in the cases that section names.
* a claim the change made false is swept for — not the identifier that
  moved. How to shape the patterns, and what a sweep that found nothing
  owes the pull request, are in
  [docs/style/README.md](docs/style/README.md) under "A sweep looks for
  the claim, not the identifier". This one runs on a workstation only;
  CI does not run it.
* provider-facing code has one more requirement —
  [dispatch.md](docs/framework/dispatch.md) §1.1

Outside CI, `mise x uv -- uv run gate-run` goes in front of the type check
and of every `pytest` command, its `timeout` included. It keeps the agents
of one machine from running more of them at once than it has room for, and a
run of `pytest` that names fewer workers, down to `-n 0` for a module or a
case, waits less ([testing.md](docs/framework/testing.md) §1).

New behavior ships with a test that fails without it wherever a test
earns its place ([testing.md](docs/framework/testing.md), "Every test
earns its place"): a property the design can hold is held by the design
instead, and is not tested. The documentation the change makes true
ships with it rather than after it.

## Writing the code

* Read `docs/framework/pulumi.md` before writing components; its §1–2
  are the framework itself and how `putils` implements it. Key rules:
  - Sub-resources are created synchronously in `Component.__init__`; async input
    prep goes through `async_output`, and outputs are awaited only via `resolve`
    inside those coroutines (`resolve` hard-errors anywhere else, including the
    `pulumi.run` entrypoint and tests — in tests, await `.future()` instead).
  - `__main__.py` must stay a real file (not a console-script symlink): the
    script's `sys.exit` would kill the `pulumi.run` async entrypoint.
* Python code standard, enforced on everything under `src/` and `tests/`:
  **fully type-annotated, and `basedpyright` strict passes clean**.
  Config lives in `pyproject.toml`; the only project-wide relaxations
  are `reportAny`/`reportExplicitAny`/`reportUnusedCallResult`, which
  fight a provider-SDK codebase more than they help. A module that is
  glue over an untyped or partially typed library turns off, for that
  file alone, the checks the library defeats — a file-level
  `# pyright: report…=false` comment, and the file names the library.
  A Python file under a directory whose name starts with a dot is never
  type-checked: `basedpyright` skips such a directory even where
  `include` or the command line names it, and still reports 0 errors.
  So Python lives outside dot directories.
  The generated SDKs under `sdks/` — the bridged providers and the CRD
  types — are excluded; they are not ours to annotate.
* **The source tree is layered, and the layering is a checked contract.**
  `kluster.stacks` → `kluster.components` → `kluster.providers` →
  `kluster.lib` → `kluster.conventions` → `putils`: a layer imports what is
  below it and nothing above it, and further edges are forbidden
  outright, each named in the contract (a script reaches no
  declaration; nothing a program runs imports a script; a custom
  provider knows no `conventions`; `putils` knows no installation; only
  `kluster.main` imports a stack program, and no stack program imports
  another; only `kluster.stacks.apps` imports application packages;
  deploy scripts import no inert scripts; `kluster.components.dns` loads
  no package of the gateway's).
  `import-linter` enforces it. The contract in `pyproject.toml` is the
  canon for the layers and the forbidden edges; what each layer is for,
  and why each edge is forbidden, is
  [docs/style/pulumi.md](docs/style/pulumi.md) under "Layering".
* **Scripts are Python**, not shell — a shell script needs a reason (a
  handful of lines with no logic, or a context with no interpreter). They
  live under `src/kluster/scripts/`, and every one is exposed as a
  console script in `pyproject.toml`'s `[project.scripts]`, which is the
  census of them; `just` recipes or symlinks are for convenience on top,
  never the home of the logic.
* **What a tool decides is asked of it, not worked out here**, a change
  made for speed mends what costs the time, and a workaround says what it
  answers and when it goes ([docs/style/README.md](docs/style/README.md),
  "A tool's answer is read, not worked out").
* How code and prose are written — naming, comments, component and
  provider architecture — is `docs/style/`, and a reviewer holds every
  change to it.

## Writing the prose

* **Prose is checked like code.** Every markdown file this repository
  writes passes `ltex-cli-plus` against `.vscode/ltex.dictionary.en-US.txt` and
  `.vscode/ltex.disabledRules.en-US.txt`. The checker is pinned like
  every other gate tool — in `mise.toml`, since it is the one `uv.lock`
  cannot carry — so `mise x -- ltex-cli-plus` is the binary, installed
  by `mise install` and reached the same way on a workstation and in
  CI. It reads neither word list on its own, so a
  run is two steps — build a client configuration carrying the contents
  of both lists, which the `ltex-config` script writes, then check the
  files against it. From the workspace root:

      mkdir -p .claude && mise x uv -- uv run ltex-config .claude/ltex.json
      mise x -- ltex-cli-plus --client-configuration=.claude/ltex.json <file.md> …

  The `checks` workflow runs exactly that through the `prose` script
  (`kluster.scripts.prose`), and any finding fails it — the checker
  exits non-zero on `info` findings too.
  Which files is decided in that script. Ordinarily it is the markdown
  the change touched. It is **every** markdown file in the tree when the
  run has no base commit to diff against, and when the change touches
  the prose gate's machinery: a file, other than the prose it judges,
  that decides which checker runs or what it is configured with — today
  its pin and lock, the word lists, the scripts that write its
  configuration and run it, and the workflow that runs them. `MACHINERY`
  in that script is the census of those files
  ([docs/framework/ci.md](docs/framework/ci.md) §3 says why). Outside
  those cases a file the change did not touch is not checked, so a
  finding an untouched file already carries on `main` surfaces on the
  first change that touches it. In every case the generated SDKs under
  `sdks/` are left out: their markdown is their generator's text, which
  a regeneration writes back as it was, so it is not this repository's
  prose to reword, any more than their code is this repository's to
  annotate.

  - Both word-list files are one entry per line with **no comment
    syntax**, and the dictionary is **case-sensitive** — `homelab` and
    `Homelab` are two entries, so do not deduplicate them
    case-insensitively.
  - **The configuration is a path, and the words inside it are literal.**
    `--client-configuration` takes a file path; handed the JSON itself it
    fails with `File name too long`, which reads as a filesystem problem
    rather than a usage error. Handed a path that does not exist it prints
    a `java.nio.file.NoSuchFileException` stack trace and exits 1, which
    reads as a lint failure on the file being checked. And the
    `":<absolute path>"` value the VS Code extension accepts for
    `dictionary` and `disabledRules` — a reference to a word-list file
    rather than its contents — is **silently dropped** here: no error, the
    same exit code, and a run indistinguishable from one configured with
    `{}`. So the words go into the configuration whole, and the
    configuration goes where it will still be there when the checker runs
    and will not be committed: `.claude/ltex.json` inside the workspace,
    which `.gitignore` covers and whose directory the recipe above
    creates.
  - **Confirm the configuration loaded before believing any finding.**
    The control is one file checked under two configurations: the built
    `.claude/ltex.json`, and a second file holding only `{}`. On a file
    that is clean on `main` — `docs/framework/github.md` is one — the
    built configuration reports nothing and the empty one reports dozens
    of findings, the word lists being all that makes them differ there.
    Two runs that agree mean the word lists never reached the checker,
    and every finding on the file actually under review is then
    suspect. Skip this check and a misconfigured run reads
    as a large, plausible prose regression on a file that is clean,
    inviting the mistaken repair: rewriting correct sentences, or growing
    a word list to silence them.
  - **The prose step does not run while `jj st` names a conflicted
    file.** A materialized conflict is prose to this checker: change ids
    come back as misspellings and grammar findings land on lines that
    have no grammar problem, and none of it survives resolving the
    conflict. Rewriting a commit that another commit sits on — a fold,
    or a `jj squash --into @-` — is what can leave one behind:
    [dispatch.md](docs/framework/dispatch.md) §1.2.
  - **A dictionary entry is for a term this repository owns.** Anything
    else gets the prose reworded instead. What keeps the word lists out of
    contention is that a change about something else does not grow them —
    that is scope this repository would rather not take.
  - Disable a rule only when it is systematically wrong for this repo (a
    firewall `ACCEPT`, a `.phd` domain, `key id`, the dot in `A1.Flex`,
    alice/bob as instance names). A one-off gets the prose fixed instead.
  - **Run it under a configuration `ltex-config` wrote**, whatever the
    files. That one also quiets the checker's language server, whose log
    the checker never reads: at the server's default level, one long
    document or many files at once can fill that pipe, and the run then
    hangs rather than finishing.
  - Some findings are **artifacts of the checker** and are answered by
    neither a dictionary entry nor a disabled rule. Each kind below comes
    from the conversion the checker runs before it reads a file: inline
    code spans become dummy tokens, which differ from the source in
    length and in spelling.
    - **The first body row of a table whose first cell is a lone code
      span** is misread: every finding on that row lands at a shifted
      offset and reports a fragment of neighboring words, or the dummy
      token itself, as a misspelling (`Dummy0 Pu`, `gram entrypo`), and
      a word the dictionary holds is flagged there all the same. The row's
      length and any other code spans in it change nothing; a row of the
      same shape below it passes, and reordering the rows moves the
      finding to whichever row is first. The cure is the row's shape: a
      column order that does not lead with the code span, or any text
      beside the span in that cell. The dictionary is never the answer —
      the word it trips on is already there, and a fragment added to the
      list would mask a real misspelling. Nor is muting: the only disable
      the checker honors in a markdown file is the block-level
      `<!-- LTeX: enabled=false -->` … `<!-- LTeX: enabled=true -->` pair,
      each on a line of its own (inline, it is whitespace), and it mutes
      the table's prose cells too. A misspelling that spans a verb and a
      bare tool name (`runs apid`) is not this artifact: LanguageTool is
      offering to merge or split the pair, and the code span the name
      should have had is the reword.
    - A **sentence-segmentation artifact** is a grammar rule firing on a
      sentence the change never touched: enough dummy tokens ahead of a
      line shift where the checker believes a sentence starts. A
      fragment gives itself away on sight; a segmentation artifact does
      not, because the sentence reads fine and the rule name is real. Its
      tells are that the finding does **not** reproduce on `main`'s copy
      of the same file, and that it moves or vanishes when unrelated
      nearby text changes length.
    - **An apostrophe right after a code span**, the possessive in
      `` `apps`' rows ``, is read as a closing quote with no opening one:
      `EN_UNPAIRED_QUOTES`, at the apostrophe's column. The token that
      stands in for the span does not end in an `s`, so the plural
      possessive that passes in plain prose (`apps' rows`) is not
      recognized there; a `'s` after a span (`` `physical`'s ``) passes.
      The checker pairs quotes across paragraphs, so an apostrophe ahead
      of this one — a plural possessive in plain prose, or a quote left
      open — pairs with it in silence. A long file is checked in
      stretches that pairing does not cross, whose ends move with the
      length of the text ahead of them. So a change above a possessive
      can bring its finding out without touching it, and a possessive a
      change writes can pass. Its tell is where the finding sits, on an
      apostrophe after a closing backtick, whatever `main`'s copy
      reports. The cure, and how such a possessive is written to begin
      with, is the reword, "the rows of `apps`", which leaves nothing to
      pair. Resizing the text above only moves the finding, and the rule
      stays on, because a quote left open is a real finding in prose.

### Every artifact is as-built

Docs, comments and commit messages say what is, not what was done: no
"verified on", no narrative of attempts, no history the reader has to
subtract.

A pull request's description says how `main` changes, so it may say what
`main` held before. The story of the work stays out of it too: the
attempts, the rounds, and who asked for what.

Provenance is narration too. Where a thing came from — the review, the
issue, the pull request or the conversation that asked for it or found
it — is the story of how it got there, and the artifact leaves it out.
A reason is cited where this repository's own documents hold it: a
doc, a comment or a commit message names the document that holds a
reason, never a review, an issue comment or a pull request as the
reason a thing is so. A ruling is one such reason: "ruled in
kluster-ops#NNN" is metadata of how a thing was decided, so the
ruling's record stays in the ledger, and the document states the rule.

These references are not provenance, and stay:

* the ledger line that names the issue a change belongs to, in its pull
  request's description ([dispatch.md](docs/framework/dispatch.md) §1.1)
  and in its commit message;
* a commit message's trailers that name who wrote it and the session it
  was written in (`Co-Authored-By`, `Claude-Session`);
* a runbook's record of a run, which keeps the issue the run was made
  under: "**Done on 2026-11-22** (`kluster-ops#935`)";
* an RFC's dated records ([rfc.md](docs/framework/rfc.md) §2.1 and
  §5.3): its status header, whose `Status:` line says where an
  implemented RFC's content now lives, and whose `Updated:` lines
  stand; and the notes under the passages of its body;
* a third party's own record, such as its documentation, its source or
  an issue in its tracker, cited as evidence of how that party behaves.

## Working beside other agents

* **An agent owns only the paths its brief names.** Needing one outside
  that list is a reason to stop and report, never to widen scope. The
  one thing that list already permits is a new file the gate demands and
  no owned path can hold, disclosed in the pull request —
  [dispatch.md](docs/framework/dispatch.md) §1.1.
* **A change to a domain a legacy tracker still owns lands in that
  tracker first**, and here second in the same sitting, never applied
  until the domain's row flips. Which tracker owns each domain, and what
  a change there takes, is
  [docs/sources-of-truth.md](docs/sources-of-truth.md).
* Work happens in a `jj` workspace of its own (`jj workspace add -r main
  .claude/workspaces/<name>`, then `mise trust` inside it, which matters
  only where the workspace is no git worktree — `jj` from 0.46, run from
  the primary, makes it one, and mise shares the primary's trust with a
  worktree), and **a
  workspace dies with the dispatch that created it** — the agent removes
  its own when it finishes with no pull request (one that stops to ask
  keeps it, and its report opens with `Stopped:`), and after a merge
  `dispatch merge` removes it on the machine that has it, unless it holds
  what has not landed, an edit or a commit of its own, which is settled by
  hand first. Each removal is `jj workspace forget <name>` from
  the primary and then `rm -rf` of the directory, which `forget` leaves
  on disk.
  **What a dispatch keeps off its checkout** — uv's environment, the
  `pytest` `--basetemp`, a clone of another repository — **is in one
  directory of its own**, `<workspace>/` under the root that
  `src/kluster/scripts/dispatch/products.py` declares, and it dies with
  the dispatch as well. The agent that finishes with no pull request
  removes it beside its workspace, with `rm -rf`. What a test or a
  container left there can refuse that, and then `podman run --rm
  --network none --volume <dir>:/dispatch:bind --entrypoint find <image>
  /dispatch -mindepth 1 -delete` empties it and `rmdir <dir>` removes it.
  `<image>` is what `mise x uv -- uv run python -c 'from
  kluster.scripts.dispatch.products import IMAGE; print(IMAGE)'` prints.
  `dispatch merge` removes the directory of each dispatch it ends, with
  its workspace, and `dispatch audit` names either where it is left.
  A reviewer's stays until then, for the review's next round to build
  in. A container given a directory there keeps data that nothing reads
  after it on a `--tmpfs`.
  **Scratch goes under the workspace's own `.claude/`**, which
  `.gitignore` covers apart from the tracked `agents/` and
  `settings.json`: a workspace root is a checkout, so a file written
  anywhere else in it is a repository path that the next `jj` command
  snapshots into the change.
* **A branch is pushed with `dispatch push`, from the workspace the work
  is in.** What it pushes is `@-`. So describe the work, run `jj new`
  unless `@` is empty already, and

      mise x uv -- uv run dispatch push <branch>

  pushes a first round, a later one and a fold alike. **Until the pull
  request opens, push every commit as it is made**; after that, a round
  whole. It refuses a push that carries nothing or takes work off the
  forge, and says what to do instead. The last line it prints is the full SHA of the head, which a
  report names. **No bookmark is moved by hand**: a push after that can
  take a branch's work off the forge and exit zero.
* **Inside a workspace, git is the workspace's own git worktree**, so it
  answers about the workspace and acts on its files behind `jj`'s
  back: `git checkout HEAD -- <file>` discards an uncommitted change,
  `git stash` takes it off disk. The rest of that rule, the workspace that
  is no worktree, and the rest of the protocol are
  [dispatch.md](docs/framework/dispatch.md) §1.2.
* **A builder never fetches; the dispatcher fetches and rebases.** A branch that opens behind `main` is the expected case,
  because bringing it up to date is a step of the merge rather than of
  the work. The exceptions are a rebase that conflicts and that of a
  stacked branch whose lower pull request landed another change than the
  head its review read: each comes back to the builder, onto the `main`
  the dispatcher's fetch has already brought in, still without fetching.
* Implementation-period issues live in the `kluster-ops` repo, not in this
  one and not in a checked-in list. What is unimplemented *here* announces
  itself: an unwritten stack raises from its entrypoint; a seed whose mint
  is not written is a `credentials seed` member that refuses by name; and
  a derived row whose producer is not built is marked `unbuilt`, with what
  stands in the way, by `credentials derived ls`, which needs no kit. Such
  a row has no `credentials derived <row>` subcommand, so naming one is an
  argument error (`invalid choice`) rather than a refusal. Build order is
  `docs/cluster/migration.md` §1.
