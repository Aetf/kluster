# RFC 012: The Model Gates as Sessions

*   **Status:** Accepted, 2026-12-30, promoted from a design of 2026-12-26.
    The operator approved it and ruled on three of its choices: three
    passes read a change, and not one over every page (§3.3); a pull
    request's description may say how a text changes (§8.3); and the line
    length does not bind a docstring (§8.4).
*   **Created:** 2026-12-30
*   **Authority:** AGENTS.md,
    [framework/dispatch.md](../framework/dispatch.md),
    [framework/roles.md](../framework/roles.md),
    [framework/rfc.md](../framework/rfc.md) and `docs/style/`. A rule
    proposed beyond them is marked **new rule**.
*   **Companion:** [rfc-009](rfc-009-model-gates.md), which this one
    supersedes. Slice 3 of §12 removes what rfc-009 built, and writes the
    word into its header.
    [rfc-010](rfc-010-dispatch-for-many-sessions.md) §7, by which no rule
    of the protocol rests on one harness.
*   **In scope:** what holds a change to the written rules beside its
    review; what a gate reads, writes and is skipped for; what its
    findings owe the reviewer and the builder; what refuses a change that
    no gate read; what the measurement showed of the rules' own pages; and
    the removal of what stands today.
*   **Out of scope:** the correctness half of a review (dispatch.md §3);
    the deterministic checks of `dispatch gates`, but for the one that §8.1
    adds; what the rules of `docs/style/` ask for, but for the one that §8.4
    makes plain.

## 1. Context and problem statement

**A gate is an agent that reads a change against one group of this repository's
written rules, beside the change's reviewer.** Reading one change is a *pass*.

**What changes, and for whom.**

| For | With this |
| --- | --- |
| The builder | One review to answer, as ever. No finding of a model reaches it that the reviewer has not ruled on, and nothing is appealed |
| The reviewer | Up to three passes have each held the change to one group of the rules' pages, whole. The reviewer rules on what they found, and reads for correctness |
| The dispatcher | `dispatch gates <pr>` writes the brief of each pass that the change runs, and the dispatcher starts an agent for each. A change that a gate has not read does not queue |
| The operator | No key, no share of an API credit, no calibration. The passes draw on the subscription |

**What it costs a pull request.** $3.51 at the API's list price, which is a
yardstick alone, for two passes on average, side by side in 2 to 4 minutes. The
reviewer's rulings add some $0.90, so it is $4.40 beside the $7.19 that a review
with all its rounds takes at the median. What the findings then have mended, and
read again, comes on top and was not measured. At 51 pull requests a day, as
from 22 to 29 December, the passes are some $180 a day, their rulings $45, and
the reviews $370.

**What it gives.** Over six pull requests, 61 breaches of a written rule that no
review had found, 27 of them nits by the passes' own word, and 7 findings that
were wrong. Whether mending them pays is not measured either.

**Three passes read a change, and not one.** One agent could read every page in
place of three that read a group each. On the two pull requests that had both:

| | Three passes | One pass |
| --- | --- | --- |
| Breaches found | 33 | 25 |
| Of the nine that the reviews had named | 4 | 4 |
| Wrong findings | 1 | 1 |
| Price a pull request, where all three gates run | $4.95 | $2.58 |

§3.3 says why it is three. **Removing the gates of today and putting nothing in
their place** would cost nothing. It would lose some ten breaches a pull request
that no review names, which is the need that this design is for.

**What goes** is the package `dispatch/gates/` and its tests, some 7,900 lines
together; `anthropic` and `networkx`; the key; the samples and their vote, tags,
appeals, recorded cases and calibration; and the check of a brief at its claim.

**The problem is that one review cannot check every rule.** A change is held
to AGENTS.md and to each page of `docs/style/`, some 1,700 lines that state
over a hundred rules, and its reviewer reads for correctness first. The first
reviews of the six pull requests of §7 name 28 breaches that a page holds. The
passes found 14 of those again, and 61 more.

**rfc-009 answered it with a model that sees too little.** A gate of rfc-009
is one question about one rule. It is put to a small model with those changed
files that trigger the gate, and answered as places on the lines the change
writes. Measured on its whole history on 2026-12-26, the `count` gate found 18
of the 32 breaches that reviews had recorded, and `conclusion` 64 of 85, under
the bar of four in five. A larger model in the same form had gained nothing.
What the form does to the model is the cause:

-   **The answer cannot hold what a search finds.** A finding may name only a
    file the call showed and a line the change wrote, so reading further can
    only withdraw one. Of 129 calls, two used the tools they had.
-   **It sees nothing of the work**: no description, issue, brief, design or
    project instructions.
-   **Two samples of three have to agree.** Of the 35 breaches missed, 19 were
    found by one sample and lost to the vote.

**Now is when it is cheap.** Two of rfc-009's five gates are left, both in
shadow, so nothing waits for their verdict, and their next change would owe
another calibration.

## 2. What is inherited, and what is decided here

| Inherited | Decided here |
| --- | --- |
| Every pull request merges after an independent review, which is one comment (dispatch.md §3) | The same. A gate stands beside the review, and the review rules on what it found (§5) |
| A rule is stated once, and a gate reads it from the tree at the head (rfc-009 §4) | A gate reads whole pages there, so a rule added to a page is checked with no change anywhere else (§3.1) |
| One gate asks about one rule, which holds its heading alone (rfc-009 §4) | Goes, with the rule of [style/README.md](../style/README.md) that says so (§10) |
| A finding stands where two samples of three agree (rfc-009 §5) | One reading, and the reviewer decides what stands (§5) |
| A gate is measured against past reviews at each change of its prompt, and blocks once it meets a bar (rfc-009 §6 to §8) | The form is measured once, before it is built (§7). No finding blocks, and a gate that has not run does (§6) |
| The brief is asked about at its claim (rfc-009 §14) | Goes. No record ever measured it |
| What holds a rule works in any harness, and a harness only refuses sooner (rfc-010 §7) | A pass is a brief in a file, which any harness's agent can be given (§4) |
| The model of a role stands in a harness's own files (dispatch.md §1.3) | A gate is no role. The model it was measured on stands with its table (§4.3) |

## 3. What a gate is

### 3.1 One session, one group of pages

**A gate is a session of an agent that holds one change to one group of the
rules' pages, and to nothing else** (**new rule**, for
[framework/model-gates.md](../framework/model-gates.md)). It has what a
session has: the whole repository at the head, the description, the commits,
the brief, the issue, as many rounds of reading as it wants, and an answer in
its own words.

| Gate | Its pages | A change triggers it when it writes |
| --- | --- | --- |
| `prose` | `docs/style/README.md`, and "Writing the prose" of AGENTS.md | any text this repository writes |
| `python` | `docs/style/python.md` and `docs/style/testing.md` | a Python file |
| `pulumi` | `docs/style/pulumi.md` | `src/kluster/` outside `scripts/`, `src/putils/`, `Pulumi*.yaml` or `versions/` |

-   **The table is one constant in `dispatch`.** A page added to `docs/style/`
    that no row names belongs to `prose` until a row takes it.
-   **What no row names stays the reviewer's alone** (roles.md §3): the rest of
    AGENTS.md, [framework/pulumi.md](../framework/pulumi.md), and "Every test
    earns its place" of framework/testing.md. So does the design that the change
    builds.
-   **A sweep for what a change made false is the `prose` gate's**, since the
    rule stands on its page. So a finding may lie anywhere in the tree.
-   **Only text of this repository's own triggers a gate**, which leaves out
    `sdks/`, `checkpoints/`, a lock file and `packages/crds/`. A bump runs none,
    since it has no dispatch.
-   **The pages are read at the head**, so a change to a rule is judged by the
    rule it makes. A change to a page is an RFC's (rfc.md §1.1) and has a
    review of its own.

### 3.2 A small change skips a gate

**A gate is skipped where the change adds fewer than 30 lines to the files
that trigger it** (**new rule**, for model-gates.md). The reviewer then holds
those pages alone, as today, over a change small enough for that.

Of the 391 pull requests merged from 22 to 29 December, sized as the forge lists
their files, the line leaves 2.2 passes each in place of 2.6, and none for one
in ten. What is left holds at least 97% of the lines of each gate. The
measurement tried the line from both sides. Under it, on ten lines, `pulumi`
made one finding at the price of any other pass, a fact that the review had,
held to a rule that does not say it. Just above it, on 44 lines of tests, two
passes found again two of the review's four breaches and four that it had not
named, one of which its pass called worth a fix, and made two findings that were
wrong. So the line is not 50.

What this gives up is a change that mostly removes: it adds few lines, and can
make much of what other files say false. That stays with the sweep that its
description owes and its reviewer reads.

### 3.3 Rejected

-   **One pass over every page.** The table of §1 has it at half the price, and
    by the dollar it is the better buy. It left out 11 of the 33, ten of which
    some pass had called worth a fix, and found three that the three had not.
    It loses because what one reader leaves out is the problem being solved, and
    because three small groups of pages stay readable as the pages grow. The
    ground is thin: one sample on two pull requests, where two samples of the
    same three gates left out 8 and 9 of each other's (§7.3). With one pass the
    table of §3.1 would have one row, and the rest of this document would stand.
-   **Removal alone.** The first three slices of §12 are the same with it, so it
    is what the price of the passes is weighed against. It loses because the
    reviews' own record is the evidence that they do not hold the rules alone.
-   **A gate for each rule.** The pages state over a hundred, and each pass pays
    again for reading the change.
-   **A style review of its own on every pull request**, with no gates. It is
    one pass over every page by another name, at the price of a tech lead.
-   **An agent's loop of our own over the API.** It keeps the key, a tool set
    and two dependencies to maintain, and a week like the last of December costs
    more than a month of the credit that paid for the old gates.

## 4. A pass

### 4.1 What it is given

`dispatch gates <pr>` runs the deterministic checks. **Where they find nothing,
it prints which gates the change runs and which its size skips, and writes the
brief of each that has not read the pull request yet** (**new rule**, for
dispatch.md §2.1). Beside the briefs it puts once what all of them read:

-   the repository at the head, as a clone that ends there;
-   the description, the commit messages and the change;
-   the issue with its comments, among which the builder's brief stands, and
    the design where it is one.

It all goes into the directory of the builder's dispatch (dispatch.md §1.2),
which the merge removes. A pass runs no test, type check or linter, and starts
no agent.

**A pass is no dispatch, and is not claimed** (**new rule**, for dispatch.md
§1.3). A claim puts on record an instruction that somebody worded, and the
paths it owns. Nobody words the brief of a pass, which the command writes from
the table and the pull request, and it owns no path. The brief is the whole of
what its agent is told, [roles.md](../framework/roles.md) included.

### 4.2 What it writes

One comment on the pull request, whose first line is
`## Gate findings: <gate> (head <sha>)`, by which `dispatch listen` passes over
it, and whose second names the model it ran on:

-   **Coverage**, folded: a line for each rule of its pages, in their order, as
    not touched by the change, or holding, with what was checked, or the numbers
    of its findings. It asks for a reading of every rule, and no command and no
    ruling uses it.
-   **Findings**, numbered. Each opens with four fields between bars: the place,
    the severity, `sure` or `unsure`, and the rule by its page and words. Under
    it stand what breaks the rule, with what the pass read that shows it, and
    the text it would accept.

A finding is a place that the change writes, or one elsewhere that the change
made break a rule. What was wrong before is none, and neither is what the
brief, the issue or the design decided. The comment is public, as the review is,
and the brief and the issue are not, so it quotes neither.

### 4.3 The model, and the harness

**A pass runs on what the gates were measured on, which is Opus 5.6 with no
effort of its own named** (**new rule**, for model-gates.md). The name stands
beside the table, `dispatch gates` prints it with the briefs, and a change of it
is measured again (§7.3). A harness that has no such model gives the pass to the
one its reviews run on, and the second line of the comment says so. The rule
does not name "the model of the reviews", which is two here: Fable 5.2, at about
twice the price, and Opus 5.6. On Sonnet 5.5, at under half the price, the same
three passes found 18 breaches where they had found 33, not one of them new, and
6 wrong ones where there had been one.

**A pass is started as the harness starts any agent**, given the path of its
brief and a shell with `gh`. Nothing of a harness is added for it: the passes of
the measurement ran as agents that no file here defines, with the model named at
the start, and Claude Code's hooks hold only the agents that this repository
defines (dispatch.md §2.2). That it starts no agent of its own then rests on its
brief.

## 5. What a finding owes whom

**The reviewer rules on every finding of a gate, in the review** (**new rule**,
for dispatch.md §3 and roles.md §3). The passes and the review start together,
and a pass is done in a few minutes. Before its verdict the reviewer reads their
comments, and gives each finding one line, by its gate and number:

-   **asked for**, with the severity that the review gives it. It is then a
    finding of the review;
-   **so, and not asked for**: the rule is broken, and mending it is not worth
    the round;
-   **not so**, with the reason: the rule says something else, the design
    decided it, it stood there before.

So the builder reads one comment, fixes what it asks for and disputes it as it
disputes any review. A question of what a rule means goes to the operator
(dispatch.md §4.1), and no gate is taught by a tag.

**The middle answer is the one that keeps the price of this down.** A finding
that is right says that a rule's letter is broken, and not that the change is
worse for it: of the 61 that no review had made, the passes themselves called
27 nits. They made 16 findings a pull request, 6 at the least and 29 at the
most. The tech lead who ruled on all 192 findings of §7 took some five cents
each.

**A gate reads a pull request once, and `dispatch gates` is run again before
each round's review** (**new rule**, for dispatch.md §3). A fix can bring a gate
in, as forty lines of a test that the review asked for bring `python`. The
command then writes the brief of the gate that has not read the change, and its
findings are ruled on in that round, while there is a review to rule in. A gate
that has read it is not asked again, but where the reviewer asks for it.

**Rejected: findings that go to the builder first**, as rfc-009 had it. An
agent acts on whatever it is handed, so a wrong finding would be built rather
than ignored. The reviewer is the filter that a vote of samples was meant to
be, and unlike the vote it can say why.

## 6. What holds it

**`dispatch merge` refuses to queue a pull request on which a gate that its
change runs has left no comment** (**new rule**, for dispatch.md §2.1 and
§2.2). It reads the change at the head it is given, by the table and the line
of size, and the first line of each comment. A comment at an earlier head
counts. Whether the review ruled on each finding it does not read, and that
stays the reviewer's to keep, as the content of a review does today.

No brief is written while a deterministic check finds something (§4.1), so a
first round starts from a change that they pass. A later round, and a change
that skips every gate, are held as today, by whoever runs `dispatch gates`.

**No finding of a gate blocks anything by itself.** A blocking model needs a
measured rate of error, and with it the cases, the bar and the calibration that
this design leaves behind.

## 7. The measurement

### 7.1 How it was made

Six merged pull requests of this repository, each with a first review on record:
a long runbook with its tests (#584), a large change across a component (#1683),
a middling one (#1679), a script (#1664), a document (#1682), and tests alone
(#1657). Each pass was a fresh agent with one brief. It had what §4.1 lists as
it stood when the head was under review, but for the builder's brief of #584,
which no record holds. Its clone held no later commit, and its transcript was
read afterward for anything else it had opened. Twenty-eight passes ran: the 13
that §3 gives for the six, one under the line of size, one over every page on
two of them, and on the same two a second sample of the three gates and the
three on Sonnet 5.5. All others ran on Opus 5.6.

A tech lead who had written neither the design nor a pass ruled on each
finding, without knowing which pass had made it: 168 right, 20 wrong, and 4 that
turned on what a rule means, which §8.3 and §8.4 say.

### 7.2 What it was to show false

| The design falls where | Read |
| --- | --- |
| the passes find no more of #584's recorded breaches of `count` than the old gate did, 1 of 7 | 5 of 7 |
| more than one in four of the findings that a pass is `sure` of and no review made is wrong | 3 of 49 |
| one pass over every page finds as many right as the three | 25, and the three 33 |
| the gates cost more than the reviews | $21 for the six, and $43 for six reviews at the median, each with its later rounds |

**No reader is complete, and neither are three.** The first sample missed 14 of
the 28 breaches that a review had named and a page holds. A second sample of the
three gates found 34 where the first had found 33, and 25 were the same. A
second sample is still not worth its price: what this buys is a second reader
beside the reviewer.

### 7.3 What it does not show, and what a pass draws

-   **Whether fixing what was found is worth it.** The rulings say that a rule
    is broken. §5 leaves the rest to the reviewer. Each of the six went through
    a round of fixes without the gates, so theirs would have joined a round and
    not made one.
-   **Whether the reviews miss more once they lean on the gates.**
-   **Whether three passes beat one by as much as they did.** One sample on two
    pull requests shows an arm that is much worse, as Sonnet was, and not one
    that is a little better.

A pass reads or writes 219,000 tokens for the first time, and reads 1.3 million
again from the cache, over all its calls. For a pull request that is 475,000
and 2.8 million. The price of §1 is over both.

A change of the table, of the model or of the form of the brief is measured on
the same six again when somebody chooses to. No change of wording owes it.

## 8. What the measurement showed

### 8.1 A test that a description names exists

**`dispatch gates` refuses a description that names, in a code span anywhere in
it, a test that neither a function nor a module of the tree bears, at the head
or at the base** (**new rule**, for dispatch.md §1.1). It reads a whole `test_…`
name, and not a pattern as `tests/test_x*.py`. Two of the six did, one in its
summary and one under `## Fails without`. The reviews had found both, and passes
did, where a search is certain and costs nothing. The base counts because a
change names the tests that it takes away: of the last 70 pull requests to
merge, 6 name a test that is not at the head, and only 2 of these one that never
was.

### 8.2 The paragraphs on import time are about tests

"A claim belongs at import time when the collection itself depends on it", in
[style/python.md](../style/python.md), and the two paragraphs after it stand
under "Tests", and are not of a module of the program that checks its own table
as it loads. Two passes held one to them, and were wrong. The first paragraph
gains the words "In a test module", and no rule changes.

### 8.3 A description may say how a text changes

"Every artifact is as-built", in AGENTS.md, says *every* artifact, and then
names documents, comments and commit messages. Further down it counts the ledger
line "in its pull request's description" among what is no provenance, which
reads as if a description were covered. So nothing says whether a description
may read "until now the section said …".

**It may, and it leaves out the story of the work** (**new rule**, for
AGENTS.md). A description is of the difference between `main` and the head: what
changed and why is what it is asked for (dispatch.md §1), so what `main` said
before is its subject. What the rule keeps out of it is the attempts, the
rounds, and who asked for what. A commit message stays as it is, with what is so
once the commit is in, since `git log` shows the difference beside it.

### 8.4 The line length does not bind a docstring

`pyproject.toml` says 120, and python.md takes the length from it. `ruff format`
leaves a docstring and a comment alone, and the check that would report one,
`E501`, is not selected. A pass held a docstring's line of 150 characters to the
number.

**The number binds what the formatter wraps, and neither a docstring nor a
comment** (**new rule**, for python.md, which says so in one clause). python.md
leaves formatting to `ruff`, and `ruff` is configured to wrap code at that
length and not to judge text.

**Rejected: selecting `E501`**, so that the machine holds the number for text
too. It reports 646 lines in `src/` and 790 in `tests/`, to be wrapped in one
change that every open branch would meet.

## 9. What is already conformant

-   **The deterministic checks** of `dispatch gates`, `ruff`, the type check,
    the layering contract and the prose check. A rule's mechanical part is
    theirs, and no gate is asked about it.
-   **The form of a review**, and the rounds after it.
-   **The roles.** There are three (dispatch.md §1.3), and a gate is none of
    them.

## 10. What does not propagate

From rfc-009:

-   **The vote of three samples.** It cost more findings than it saved from
    error, and the reviewer does its work.
-   **The bar, the record and shadow.** They measure a verdict that blocks.
-   **Recorded cases as examples.** The history held two rules of a hundred.
    It stays in git, and its links lead to the comments it was made from.
-   **"A rule a model gate quotes holds its heading alone".** It served the
    calibration. A page is laid out for whoever reads it.
-   **The smallest model that meets the bar.** A gate stays on what it was
    measured on (§4.3).

From how others check changes with agents: several finders and then one that
verifies is their shape too
([Claude Code's review](https://code.claude.com/docs/en/code-review)). Their
figures are not taken over. They count how often a person acted on a comment,
which says little where an agent acts on every one.

## 11. The documents this content lands in

| Document | What lands there |
| --- | --- |
| [framework/model-gates.md](../framework/model-gates.md) | §3, §4 and §5 here, in about 80 lines. The text of today, 447 lines, goes with what it describes |
| dispatch.md §1 | The steps from the description to the queue |
| dispatch.md §1.1 | The check of a test's name (§8.1 here) |
| dispatch.md §1.3 | That a pass is no dispatch (§4.1 here) |
| dispatch.md §2.1 and §2.2 | What `gates` and `merge` do and refuse (§4.1 and §6 here). `claim` asks about no brief |
| dispatch.md §3 and §4 | The reviewer's ruling, and the second run of `dispatch gates` (§5 here); the heading that `dispatch listen` passes over |
| roles.md §3 | The reviewer's ruling, in place of the tag |
| [style/python.md](../style/python.md) | §8.2 and §8.4 here |
| [style/README.md](../style/README.md) | Loses "A rule a model gate quotes holds its heading alone" |
| AGENTS.md, "Every artifact is as-built" | §8.3 here |
| [credentials.md](../credentials.md) §1 to §4 | Lose the key's rows, its slot and its commands |
| [threat-model.md](../threat-model.md) §2.3 | Loses the one credential a session elsewhere may hold |
| [README.md](../../README.md) | What it says of the gates, in the list of the directories |
| [rfc-009](rfc-009-model-gates.md), its header and its notes, and the [index](README.md) | `Superseded by rfc-012`, with the date. A note that cites a section of model-gates.md cites none once that text is gone |

## 12. How we get there

The removal comes before what takes its place. Both gates left only advise, so
what is lost between the two is their advice for some days, and no slice works
around a package that is half gone. The paths are those that each change took
on a copy of the repository.

1.  **The pages and the check of a test's name.** §8. Owns
    `docs/style/python.md`, AGENTS.md, dispatch.md §1.1 and §2.1,
    `src/kluster/scripts/dispatch/prcheck.py`,
    `tests/test_dispatch_prcheck.py`. Done when the pages say what §8 has them
    say, and `dispatch gates` refuses a description that names a test neither
    the head nor the base has, and passes one that names a test the change takes
    away, or a pattern as `tests/test_x*.py`.
2.  **The key's end.** No pull request: the operator deletes it in the Claude
    Console, and from the desktop store of the workstation. From then on a claim
    goes ahead without the gates of today, `dispatch gates` says that they could
    not be asked, and a session goes on, as dispatch.md §1 has it. Done when the
    Console lists no key of that name.
3.  **The removal.** Done when nothing outside `docs/rfc/` names the key or the
    gates' package, `pyproject.toml` names neither library, and rfc-009 reads as
    superseded. Owns:
    -   `src/kluster/scripts/dispatch/gates/`, and of `dispatch` `__init__.py`,
        `channel.py`, `claim.py`, `cli.py`, `hooks.py`, `merge.py`, `pr.py` and
        `prcheck.py`;
    -   `escrow.py`, `slots.py` and `workstation.py` of
        `src/kluster/scripts/credentials/`; `src/kluster/lib/acquisition.py`;
        and the key's ciphertext, `escrow/anthropic/`;
    -   the gates' tests: `tests/gate_stub.py`, `tests/data/gates/`,
        `tests/test_gate_calibration.py`, `tests/test_gate_conclusion.py`,
        `tests/test_gate_harness.py` and `tests/test_gate_harvest.py`. The two
        other suites named `test_gate_…` hold `gate-run` and the form of every
        `pytest` command, and stay;

        > **Updated:** 2026-12-31. `tests/test_gate_run.py` is gone with
        > `gate-run`, whose place `kluster.scripts.room` has. The one other
        > suite of that name is `tests/test_gate_command.py`.

    -   `tests/test_dispatch_channel.py`, `tests/test_dispatch_claim.py`,
        `tests/test_dispatch_hooks.py`, `tests/test_dispatch_prcheck.py`,
        `tests/test_dispatch_status.py`, `tests/test_escrow.py` and
        `tests/test_secret_reprs.py`;
    -   `pyproject.toml`, for `anthropic`, `networkx` and `types-networkx`, and
        `uv.lock`, where `networkx` stays as what another tool needs;
    -   `docs/framework/model-gates.md`, which goes; dispatch.md §1, §1.3, §2.1,
        §3 and §4; roles.md §3; `docs/style/README.md`; `docs/credentials.md`;
        `docs/threat-model.md` §2.3; `README.md`; and `docs/rfc/`.
4.  **The gates as sessions.** §3 to §5: the table, which gates a change runs,
    what a pass is given and its brief, in one module and one template beside
    it. Owns `src/kluster/scripts/dispatch/passes.py` and `gate-brief.md` there,
    both new, with `cli.py`, `channel.py` and `prcheck.py`;
    `tests/test_dispatch_passes.py`, new, `tests/test_dispatch_channel.py` and
    `tests/test_dispatch_prcheck.py`; `docs/framework/model-gates.md`, new;
    dispatch.md §1, §1.3, §2.1, §3 and §4; roles.md §3; `README.md`. Done when a
    pull request carries the comment of each gate it runs, and its review gives
    each finding its line.
5.  **The refusal.** §6. Owns `merge.py` and `claim.py` of `dispatch`, the
    second for the name of the refusal; `tests/test_dispatch_merge.py`;
    dispatch.md §2.1 and §2.2; `docs/rfc/`, where this document reads as
    implemented. A pull request that is open on that day, its review closed or
    not, has `dispatch gates` run once more, and its passes ruled on in a round.
    Done when a head is refused at the queue by the name of each gate that it
    runs and that has left no comment.

Slice 1 waits for nothing. Slice 3 needs slice 2, since a ciphertext that leaves
the tree stays in its history, and by then it opens nothing. Slice 4 needs 3,
and 5 needs 4.

## 13. Open questions

Nothing is left for the operator: each choice that this design put is ruled, and
stands in the section it settles. What is knowingly undecided is what §7.3 says
the measurement does not show, and no slice waits for it. The reviews show the
first of it as the gates run, since each says of every finding whether it asks
for it (§5).
