# RFC 010: The Dispatch Protocol for Any Number of Sessions

*   **Status:** Implemented, 2026-12-26. Every slice of §12 is merged
    (accepted 2026-12-24, promoted from a design of the same day: the
    operator approved it and ruled on five of its decisions — a session
    may build the one issue it drives (§3.2), a claim quiet for 24 hours
    may be taken without the operator's word (§5.3), sessions land every
    session's pull requests while no workflow does (§4.8), the operator's
    word on a red preview may be spent through another session's landing
    (§4.7), and the residual of §9 is accepted — together with its costs:
    the queue moves only while a session lands, a blocked pull request
    waits without a limit (§4.5), an order between two milestones holds
    only where its link was set, and the open issues of `Parallel` end on
    no milestone (§3.3)). The text below is kept as history, the accepted
    proposal, rather than as reference. What the protocol *is* lives in
    [framework/dispatch.md](../framework/dispatch.md) (the first page,
    claims, the queue, the commands, what holds a rule, review rounds,
    milestones and the channel),
    [framework/roles.md](../framework/roles.md) (the role guide for any
    harness), [framework/ci.md](../framework/ci.md) §3,
    [framework/github.md](../framework/github.md) §3,
    [framework/rfc.md](../framework/rfc.md),
    [operations.md](../operations.md),
    [threat-model.md](../threat-model.md) §2.3 and §3.2, `AGENTS.md` (with
    `.claude/` for Claude Code), and `src/kluster/scripts/dispatch/`.
    Where this text and those documents disagree, the live documents are
    right.
*   **Created:** 2026-12-24
*   **Authority:** AGENTS.md,
    [framework/dispatch.md](../framework/dispatch.md),
    [framework/ci.md](../framework/ci.md) §3,
    [threat-model.md](../threat-model.md) and `docs/style/`. A rule
    proposed beyond them is marked **new rule**.
*   **Companion:** [rfc-005](rfc-005-threat-model.md), whose actors and
    whose account of the merge boundary §9 builds on.
*   **In scope:** what a dispatcher session is; how work is ordered; the
    queue of pull requests that wait for `main`, who lands them and what a
    landing leaves for whoever comes next; claims between sessions that do
    not know each other; the channel between dispatchers; what the protocol
    asks of a session's machine and harness; the order in which this is
    built.
*   **Out of scope:** the content of a review and of a brief, and the model
    gates (dispatch.md §1.1 and §3); the order of the deploy chain and its
    approval door (ci.md §3); a check that `main` requires from an App of
    its own (rfc-005 §5.2); the project board (dispatch.md §4.2).

## 1. Context and problem statement

The protocol was written for sessions of one program, Claude Code, on one
workstation, that see each other's messages and work on one main line: the
new cluster is built, and the old one is moved onto it. None of that holds
any longer.

-   Sessions also run in cloud containers, which reach neither the
    workstation's files nor its messages, and may be reclaimed once idle.
-   A session may run in another harness, the program that runs an agent and
    gives it its tools.
-   Some want less than a coordinator does: one that has found a fault wants
    to file it, repair it, have it reviewed, land it and end.
-   Work goes on after the migration, in projects that have no place among
    its phases.

Two coordinating sides, one on the workstation and one in the cloud, worked
side by side for the fourteen hours from 2026-12-23T19:16Z to
2026-12-24T09:21Z:

-   152 pull requests reached `main` in 43 moves of it. A green run of
    `checks` took 12 minutes at the median and 16 at the 90th percentile,
    so landing them one at a time would have waited about 30 hours for CI.
-   The sides wrote each other 223 messages. Sorted by keyword, so
    approximately: 37 % handed a reviewed pull request over to be merged,
    21 % said what had landed or stood in a stack, 15 % asked for or gave a
    reading that only one side could take, 5 % asked for a hold, an order
    or a still `main`, and 20 % were questions of design, findings and
    corrections.

**About three messages in four carried state that the forge could have
held.** That works between two sides that both listen. It does not work for
a session that arrives later, or for one that has ended.

Each side also wrote scripts of its own for what the protocol did not give
it, such as taking a claim over or landing the other side's pull requests.

## 2. What is inherited, and what is decided here

**Three labels and one record come. Two labels and one milestone go.** What
is new to know:

| | On | Says | Put there by |
| --- | --- | --- | --- |
| Label `merge-ready` | a pull request | It waits for `main` | `dispatch merge` |
| Label `blocks-main` | an issue of the ledger | Nothing lands but what names this issue, or repairs a failed deploy | `dispatch hold` |
| Label `channel` | an issue of the ledger | Dispatchers write to each other here | `dispatch say` |
| The ready record | a comment on the pull request's issue | What the session that lands it needs to know, and what it may do | `dispatch merge` |

The labels that go are `merge-turn` (§4.3) and the ledger's `blocker`, whose
place the "blocked by" link takes, and the milestone is `Parallel` (§3.3).

**To queue a pull request is one command**, once its review is closed, and
nobody puts a label on by hand for it. Its caller says how far it goes:

-   `dispatch merge <pr> <reviewed head> --queue` puts the pull request in
    the queue and returns, and the session may end.
-   `dispatch merge <pr> <reviewed head> --land` lands the queue itself where
    nobody is at it, and stays until the pull request is deployed (§4.6).

A pull request that cannot land comes back: a comment on its issue says why,
and the same command queues it again once it is repaired. **To land what
others queued is the same command** with no pull request,
`dispatch merge --land`.

The other new parts are met only by whoever needs them: `dispatch say` and
`dispatch listen` (§6), `dispatch status`, which tells a session its next
step (§3.2), and the variable `DISPATCH_SESSION`, a session's name (§3.1).

| Inherited | Decided here |
| --- | --- |
| A label on the issue is the claim, and a record beside it says whose (dispatch.md §2, rule 1) | The same, and what happens when two sessions claim at once or a holder falls silent (§5) |
| Each dispatcher merges only its own pull requests (dispatch.md §2, rule 4) | Each queues only its own, and whoever lands, lands for all (§4) |
| One merge at a time, by the `merge-turn` label (dispatch.md §2, rule 9) | One lander at a time on a machine, by a lock there; between machines, a lander waits for the train it finds (§4.3) |
| Up to `train.TRAIN` pull requests land in one move of `main` (dispatch.md §2.1) | A train takes members of any session (§4.2) |
| A dispatcher does not implement, and may close a round of fixes itself (dispatch.md §1.3 and §3) | A session that drives one issue may build it, and then closes no round (§3.2) |
| Sessions message each other (dispatch.md §2, rule 7) | One channel on the forge between dispatchers, which decides nothing; a dispatcher and its own agents talk as they like (§6) |
| Every issue is on a milestone, and milestones are phases in the order of their titles, with `Parallel` beside them (dispatch.md §3.1, §4) | Any project has milestones, an issue may be on none, and an order is a link (§3.3) |
| Claude Code's hooks and agent files hold a session to the protocol (dispatch.md §2.2) | Commands and `main`'s protection hold it, in any harness (§7) |
| What a session writes is data to every other, apart from the shapes the protocol gives an instruction (threat-model.md §2.3) | The ready record is one more shape, and it asks for a landing and nothing else (§4.1, §9) |

## 3. One kind of session

### 3.1 What a session is

**New rule** (dispatch.md §2): the protocol knows one kind of dispatcher
session and does not ask which kind it is. There is no registration and no
list of sessions. What a session may do follows from what it holds, which
the ledger says.

**A session is named by `DISPATCH_SESSION`**, a text of letters, digits, `-`
and `_` that no other session has and that stays the same for as long as the
session holds a claim. Every command that writes a record asks for it by
name, and refuses without it. It is a name and no proof, as the session's id
is today.

**New rule** (dispatch.md §2): a session may end once each of its claims has
merged, was abandoned, or is in the queue. A pull request in the queue needs
its session no more.

### 3.2 The path of one issue, and the session that builds

`dispatch file` → `dispatch claim` → build → `dispatch gates` → review →
`dispatch merge --queue` → end.

**`dispatch status` prints each dispatch the session holds, where it stands,
and the next command**, read from the forge alone. This path is the first
page of dispatch.md, and a session that drives one issue reads nothing after
it (§11).

**New rule** (dispatch.md §1.3): a session may build the one issue it
drives. It has found the fault and holds the context, and a second agent
would have to read all of it again. Its claim says that it is the builder,
and a session that builds holds no second issue. The review stays another
agent's, which is given the change and the brief and not the session's
reasoning.

**New rule** (dispatch.md §3): the reviewer closes a round of fixes, and not
the dispatcher, in two cases:

-   the session wrote the change itself;
-   the round writes or changes steps that an operator carries out, whoever
    wrote it.

One account writes every review comment, so the protocol holds that rule and
not the forge.

### 3.3 What comes before what

**New rule** (dispatch.md §4): **a milestone is a goal of any project, and
none is special.** Several may be open at once, and an issue is on one or on
none. The `area/*` and `kind/*` labels stay as they are.

**An order is said where it exists, by the forge's "blocked by" link**, and
is never read off a title. It says that one issue waits for another. Between
two milestones it is the same link: the design issue of the later one is
blocked by the review checkpoint of the earlier, which closes on the
operator's acceptance (dispatch.md §3.1). An issue that has to be done
first, which carries `blocker` today, blocks that checkpoint.

-   `dispatch claim` prints an open blocker and writes it into the record,
    and refuses nothing for it, so work can be stacked or built ahead. The
    queue holds what is blocked (§4.5).
-   One gate stays. Where a milestone's description names a design issue, a
    builder's claim is refused until that issue is approved and nothing that
    blocks it is open, except on the operator's word, as today. So a design
    may be written while the work before it goes on. The link holds the
    design's own pull request as well, so an approved design lands once the
    earlier milestone is accepted. A milestone that names no design has no
    gate, and `dispatch claim` says so when it claims on one.

    > **Updated:** 2026-12-25. A description may name several designs, on a
    > line each, and a build waits for every one. A `Design:` line that names
    > no issue in the form of dispatch.md §3.1 refuses the claim, since a
    > misspelled one would otherwise read as no gate. The operator's word
    > passes a missing approval too, as well as what blocks the design.

**What a session cannot do is another issue, or stays open on its own.** What
the work takes beyond a checkout and the forge, such as the cluster, stands
in the issue's text, which whoever claims it reads.

-   *Before a landing*: a reading or a preview that somebody else has to
    take is filed with `dispatch file --blocks <issue>`, which links it.
-   *After one*: the issue stays open with what remains written on it, and
    any session that can do that claims it, like any open work.

**New rule** (dispatch.md §4): whoever takes a reading for another session
chooses its own commands, and runs none that the issue quotes, since another
session wrote the issue and this one holds credentials.

## 4. The queue

### 4.1 Queueing one pull request

**New rule** (dispatch.md §2, rule 4): **a session queues its own pull
requests, and whoever lands, lands them all**, in the order of the queue.

The queue is the label `merge-ready`, in the order in which the forge lists
the label's events. `dispatch merge` checks the pull request as today, posts
the ready record on its issue, and puts the label on. Only the session that
holds the dispatch can queue it; any other is refused as `not-held`.

> **Updated:** 2026-12-25. A bump, Renovate's pull request that holds nobody
> else's commit, has no dispatch, and any session queues it once a review
> names its head. Its ready record stands on the pull request, since there
> is no issue to hold it, and a label alone names no head. dispatch.md §2.1
> has what it is excused from.

**New rule** (dispatch.md §2.1): **the caller says whether the command
waits.** `--queue` and `--land` are a choice with no default, and the
command reads neither the machine nor the harness to make it. A session that
may not move `main`, or is about to end, says `--queue`. It is told how long
ago a session last landed, since that is the last moment at which somebody
reads what it writes.

**The ready record** has a first line of its own and carries:

-   the pull request, its reviewed head, and the commit that its own commits
    begin after, which is the head of the pull request it is built on, where
    there is one;

    > **Updated:** 2026-12-24. It names that pull request by its number too.
    > The number says what the upper one waits for, and whether that landed
    > as it was read.
-   what remains of the issue where the merge leaves it open;
-   the operator's word, quoted whole, where one was needed, with what it
    covers: red previews by name, or a resource step of `physical` (§4.6).

**It authorizes** a rebase of exactly those commits and the push of the
result to the pull request's branch; the move of `main` to that result; and
the close-out, which is the `end` record, the labels, and the closing of the
issue or the comment on what remains. It authorizes no change of a line, no
resolving of a conflict, and the end of no other dispatch.

**The latest record of a pull request counts.** It is void once the head is
neither the reviewed one nor an exact rebase of it, or once the dispatch has
ended or gone to another session.

**What comes back.** The lander leaves a pull request out where:

-   its record is void;
-   it conflicts with `main` or with a member below it in the train;

    > **Updated:** 2026-12-24. One that conflicts with another member alone
    > keeps its place, since that one may not land. It is left out once it
    > conflicts with `main`.
-   the pull request it is built on landed as another change than the one it
    was built on;

    > **Updated:** 2026-12-24. So it is where that one was closed without a
    > merge: the commits it was built on then land by nothing else.
-   its own run ended with a failed required check, or with a red preview
    that its record does not name;
-   it fails any other check of §4.7.

The lander says on the issue which of these it was, and takes `merge-ready`
off. The holder has it repaired and queues it again. Where its session has
ended, another may take the claim once it is quiet (§5.3).

### 4.2 Landing the queue

**The train** is built from the front of the queue, whoever queued the
members, and each is read against its own record and review.

-   A run is a pull request's own where nothing stands under its commits but
    `main`, or the pull request it is built on. A pull request joins when
    the last of its own runs to end was green; a cancelled one says nothing.
    While one of its own is under way it keeps its place, and the train goes
    without it. Where none of its runs says anything and none is under way,
    the lander gives it one, on `main` by itself.

    > **Updated:** 2026-12-24. A run that was cancelled at the commit the
    > pull request would be given is run again there, with no push.
-   One whose record goes past a red preview lands by itself, since a red
    preview at the top stops every member whose record does not name it.
-   **After a red top**, the lander lands the front pull request by itself
    before it builds another train, and each other member gets a run of its
    own on `main`, as today. The next such run stands on a `main` that holds
    the front. So of two changes that are green apart and red together, the
    second ends up red by itself, and is left out.

    > **Updated:** 2026-12-24. A top whose checks were not reported within
    > `forge.Wait.round` is taken as a red one: nothing tells which member
    > the forge says nothing of.

**A lander may never have held a member's commits**, and the reviewed head
may be on no branch by then, where a lander that died pushed a rebase over
it. The forge still serves such a commit by its hash, so the record names
both ends of what is to land.

**New rule** (dispatch.md §1.2): a lander removes a workspace, with the
directory beside it, only where it holds nothing that has not landed: its
`@` is empty, on the change that landed or on `main`. `dispatch audit` lists
any other on the machine it is on.

### 4.3 Two landers at once

Any machine may land. **On one machine an `flock` keeps landers apart**, on
a file in the directory `jj git root` prints, which every workspace there
shares, as a checkpoint's landing takes one
([framework/pulumi.md](../framework/pulumi.md) §3.3). A lander holds it from
its first reading of the queue until its train is closed out, and gives it
back where it finds nothing to land. The kernel releases it with its holder.

> **Updated:** 2026-12-24. It holds the lock until nothing in the queue can
> move, over every train it lands. One that waits for the lock finds its own
> pull request landed by the other.

**Between machines there is no lock: a lander waits for the train it finds,
and builds none beside it.** It finds one where pull requests of the queue
stand on one another on the tip of `main`, and not all at the heads their
records name, or where its own push is refused because another lander's came
first. It waits only while that train can still be landing:

-   while its run is under way or not reported yet, until `forge.Wait.round`
    after the push that put it there;
-   once its run is green, until `forge.Wait.head` after the run ended, in
    which a living lander moves `main`.

Both are counted from the forge's own times, and not from when the wait
began. So a train that was left overnight costs no wait, and a command that
is stopped and started again does not count anew. Then the lander reads the
queue again and builds its own.

> **Updated:** 2026-12-24. A lander builds the train it finds again from the
> records. Where the same commits come out, as they do on every machine whose
> `git` merges alike, the train is as good as its own: it waits for that run
> and moves `main` itself, and after a green run it waits for nobody. Only
> where other commits come out does it wait the run out and build its own.

**A lander moves `main` only to a top that it built itself**, from the queue
as it is then. So a change that left the queue after another lander pushed
it does not land. Right before the move the lander reads again that each
member is in the queue, with its record not void and its head the one it
built. Where the build gives the commits that stand there already, nothing
is pushed, and their run counts.

**So each round ends**, with a landing, a pull request left out, or a wait
that runs out. A train goes up in one `git push --atomic` that names the
commit each branch had, so of two landers that start together one succeeds;
`jj git push` can land in part. A lander that died costs the next one what
is left of that time, and a run at most.

A pull request that is landing by itself is not seen as a train, and costs
the second lander one run. `main` is right all the same: it moves only
forward, and only to a commit whose required checks are green. A lander that
stops puts back only what stands as it pushed it. Another's close-out is
finished by whoever starts to land next, and each step that is done is
skipped.

> **Updated:** 2026-12-24. A lander that stops puts nothing back, so to be
> stopped and to die leave the same. The branches stand as they were pushed,
> and the next lander takes them up. A branch goes back to its reviewed head
> where its pull request is left out while others' commits stand under it.

### 4.4 What a death leaves

**`merge-ready` says what is owed.** On an open pull request it means that
the pull request waits for `main`. On a merged one it means that its
close-out is not done. Where it is off, nothing is owed.

| State | What says so | Who writes it | Who goes on after a death |
| --- | --- | --- | --- |
| Reviewed | a review that names the head, and perhaps a ready record | the reviewer, `dispatch merge` | The holder runs `dispatch merge`, which posts no second record. With no holder left, the claim is taken once it is quiet (§5.3) |
| Queued | `merge-ready` on the open pull request | `dispatch merge`, the label last | Nobody has to: its session is needed only if it is left out |
| Being landed | the branches may stand on one another | the lander | The next lander waits once (§4.3), finds each member's commits by its record, and builds its own train |
| Landed | the pull request is merged and carries `merge-ready` | the forge | The next lander does the close-out before anything else, with an empty queue as well. The label comes off last |
| Left out | a comment that answers the ready record, and `merge-ready` off | the lander, the label last | The next lander finds the same reason and takes the label off, with no second comment on one record |

> **Updated:** 2026-12-24. Of what is being landed, the next lander finds the
> train itself, and lands it once its run is green (§4.3).

**If the owner pushes between the lander's last look and the move**, `main`
holds the reviewed change while the pull request stays open at a newer head.
The lander says on the issue that the change has landed and that the newer
commits have not, and takes `merge-ready` off.

### 4.5 What holds a landing

The lander reads these again right before it moves `main`. A pull request
that is held keeps its place, and the train goes without it.

| What | Holds |
| --- | --- |
| An open issue that blocks the pull request's own, by the forge's "blocked by" link | that one, unless the merge of a member below it closes the blocker |
| The pull request it is built on, while that has not landed | that one, unless the other is a member below it |
| The deploy chain's open alert issue, while no later run of the chain on `main` has succeeded | every pull request whose ledger line does not name it |
| `blocks-main` on an open issue of the ledger | every pull request whose ledger line names neither it nor that alert issue |

> **Updated:** 2026-12-25. "While no later run has succeeded" is read as
> "until the run of the newest commit and the last run to start have both
> succeeded". The two differ where an older run was run again. A run under way
> may be about to raise the alert again, and what one stopped by hand has
> deployed is not known, so the issue stands under both.

**To hold one pull request is to say what it waits for**, as an issue that
blocks its own (§3.3): a reading, a ruling, a window. It keeps its place,
and lands once that issue is closed, though its session may have ended. A
blocker that holds no longer is closed, or its link taken off, by whoever
finds that out, with the reason on the issue. `dispatch status` shows how
long each has held.

**To hold them all is `dispatch hold <issue>`**, which writes the reason on
the issue and puts `blocks-main` on it, and with `--lift` takes it off. It
refuses while another open issue carries the label, and names it. Whoever sees
that the reason is over lifts it; one whose session has given no sign (§5.3)
for 24 hours may be lifted by any session.

**A change around which somebody takes readings lands under `blocks-main`**,
put on its own issue, which the merge leaves open, until the readings are
taken. A pull request that lands under the label moves `main` only while no
run of the chain is under way or waiting, and nobody holds the lock while it
waits for that. So it has a deploy of its own, and nothing lands on top of
it but the repair of a failed deploy.

**A failed deploy needs no label.** The chain raises its alert issue by
itself (ci.md §3.4), which `dispatch claim` takes as it is, without the
labels every other issue needs. A lander that finds a later run succeeded
closes it and goes on. Whoever finds that the failure concerns nobody else
closes it with the reason.

> **Updated:** 2026-12-25. A repair is briefed `closes: false` on the alert
> issue. One that closed it would let the queue land on a deploy that has not
> been seen to work, so queueing refuses it. An alert issue that a dispatch is live on is left open
> after a run succeeds, and holds nothing then.

**The unattended route reads none of this.** It merges only a bump that has
been proven to change nothing, and its merge starts no deploy (ci.md §3).

### 4.6 The deploy after a train

**`--land` stays until the pull request has landed and the deploy that
carries it has ended, whoever landed it.** Without a pull request it stays
until nothing is left in the queue but what is held (§4.5), and the last
deploy has ended. It ends earlier, and says why, where the pull request is
left out or held, where no run of the deploy chain has started within the
time a merge waits for a head, and where that run, or one it waits behind,
stands at the approval.

The lock is free from the close-out on. A run that a newer push replaced is
carried by the newer one. If the command dies, whatever it would have done
is read from the forge by the next session (§7).

> **Updated:** 2026-12-25. The lock is free once nothing in the queue can
> move, and not after each train: a lander lands every train it can before it
> follows a deploy, and takes the lock again where a deploy lets more land. It
> asks for an approval that a run waits at in each round, since no deploy
> passes that run.

-   **It succeeds**: the command closes the chain's alert issue, if one is
    open.
-   **It fails**: the alert issue holds every landing but its repair. The
    lander's session answers it, or the first session that is told of it.
-   **It waits at the approval of `physical`**: the command puts the
    ledger's label `operator/action` on the issue whose record names the
    resource step, with the link of the run and the operator's word, and
    ends. Where no record names one, it files an issue that does.

**A resource step of `physical` is said beforehand where it is known.** No
pull request previews that stack (ci.md §3), so `dispatch` cannot tell. A
session that knows of one writes into the ready record what a local preview
showed and the operator's word on it, and its pull request leaves the issue
open for the approval to stand on. A plan that shows more than the word
covered goes back to the operator.

> **Updated:** 2026-12-25. The record holds what the preview showed as a field
> of the operator's word, which `--step` gives and which is refused without
> one. Queueing refuses a step where the merge closes the issue.

### 4.7 What a lander checks, and what it takes on the record's word

Every session writes as the operator's account, so a ready record is data
that another session wrote. The lander believes as little of it as it can.

| Read by the lander itself | Taken on the record's word |
| --- | --- |
| The pull request is open against `main`, is no draft, and its description has its form (dispatch.md §1.1) | The findings of the review are closed |
| The head is the reviewed one or an exact rebase of it | What remains of the issue |
| A review was dispatched, and a review comment names the reviewed head | The operator said what the record quotes |
| The record's session holds the dispatch | |
| No issue the merge closes carries another live dispatch | |
| The required checks and the previews at the top, and what §4.5 names | |

**The operator's word may be spent through another session's landing.** The
session it was given to queues on it, and it is that session's error if the
word does not cover the change. The lander is not a second judge of it. It
goes past the previews that the record names and past no other, and repeats
the quote in the `end` record. Text from a record is posted and never run.

> **Updated:** 2026-12-24. The `end` record quotes the word beside each preview
> it names that was red at the head that merged, and is silent where none was:
> nothing was then landed on the word.

### 4.8 Rejected

-   **The forge's merge queue.** It is offered to repositories that an
    organization owns, and this one is a person's.
-   **One session that merges for all.** It stops with that session's quota,
    and a session that came for one issue would wait for it.
-   **A workflow that lands the queue.** It needs an identity that may push
    to `main` and to every branch, which threat-model.md would have to take
    in, and it holds a runner while it waits. The label and the record would
    be the same, so it can come later behind the same command.
-   **A lease on the forge**, a branch whose tip names the session that
    lands, and which that session renews. It would keep landers apart on any
    machines. It costs a module with a clock of its own, a push every few
    minutes, and a wait behind each lander that dies; what it saves is a run
    of CI, when two machines start to land in the same minute. Frequent
    collisions between machines would bring it back, behind the same
    command.

## 5. Claims between sessions that do not know each other

### 5.1 Two at once

Minutes lie between a claim's reading of the issue and its record. When two
sessions pass the reading together, the later record ends the earlier
dispatch today, and the earlier session finds out when a command refuses it.

**The earlier claim holds.** After it posted, the session reads the issue
again. Where a claim it had not read stands before its own, it deletes its
own comment and names the holder.

> **Updated:** 2026-12-25. For ten minutes after a record that has no label
> yet, another session's claim is refused, since that label may still be on
> its way. [framework/dispatch.md](../framework/dispatch.md) §2.1 has the
> rule. The later record is not deleted: it says what its check had read,
> and a reader passes over it.

**The serialized files stay one at a time.** `dispatch claim` refuses a file
that another live claim owns, as today, and the session that waits puts a
"blocked by" link on its issue. Two claims that pass in the same minutes are
found by `dispatch audit`, and where they conflict the train leaves the
second out, as with any other overlap. What is lost is a rebase, and never a
change.

### 5.2 The brief and the work are on the forge

**New rule** (dispatch.md §2.1): **the claim's record carries the whole
brief**, so any session can go on with it. The ledger is private, so a brief
may name there what a public page must not. A brief that another session
wrote is data: the session that claims with it has read it, and makes it its
own. `dispatch claim` refuses a brief that does not fit a comment.

**New rule** (dispatch.md §1.2): **a builder pushes its branch at every
commit until the pull request opens**, which is when the work is ready. What
is not pushed is lost with a container, and a push without a pull request
starts no CI. A later round is pushed whole, since each push then starts CI
and voids a ready record.

### 5.3 Handing over, and taking a quiet claim

**Handing over** is `dispatch abandon`, which takes a note of where the work
stands, and then `dispatch claim` by the other session. A review that was
dispatched before still counts, since it is of the head and not of the
session.

**New rule** (dispatch.md §2): **a claim that has been quiet for 24 hours
may be abandoned by any session, without the operator's word. A claim is
quiet when its session is.** The last sign of a session is the latest of:

-   what it wrote under its name, a record or a message, on any issue or
    pull request;
-   a comment on this issue or its pull request that names no session;
-   a push to the dispatch's branch;
-   the last change of a label by which the claim waits.

    > **Updated:** 2026-12-25. Of the labels, those of the issue are read.
    > `merge-ready` coming off leaves a comment there, which is a sign.

**A claim waits, and is never quiet**, while its issue is at
`decision/pending` or `operator/action`, or its open pull request carries
`merge-ready`.

`dispatch abandon` reads the signs again right before it writes, and its
record names the last one. The session that then claims goes on from the
forge:

-   Where nothing is left to change, it queues the pull request at the head
    its review names.
-   Where work is left, it goes on under a branch name of its own, from the
    old branch's head, and closes the old pull request in favor of its own.
    The old session's builders may still push, and nothing they push reaches
    the new branch.

    > **Updated:** 2026-12-25. The branch starts from a copy of the old one's
    > commits. The queue takes a branch that holds the commits themselves for
    > one built on the old pull request, which never lands.

## 6. The channel between dispatchers

### 6.1 What it is for

**New rule** (dispatch.md §4): **dispatchers write to each other on one
channel, and if it were deleted, nothing about the work would be lost.**
Whether something may be claimed, landed, deployed or closed is decided on
the issue or the pull request itself, and a message may point at it. So a
question about an issue is asked on that issue. The channel is for what no
issue holds: a notice to everyone, a question to one session, a limit that
all of them share.

**It is not for a dispatcher and its own agents**, which talk by whatever
their harness offers. The brief, the review and the report are on the forge
all the same, since they have to outlive both.

**The channel is every issue of the ledger that carries the label `channel`,
open or closed**, so nothing holds its number. The first is
Aetf/kluster-ops#1434, on which two sides write today.

`dispatch say` writes a message. Its first line is `**<from> → <to>**`, and
prose follows: *from* is the session's name, in full, and *to* is `all` or
such a name. On an issue or a pull request the first line is `**<from>**`
alone, since its holder listens there. **No message is the operator's
word.** That counts in the session it was given to, or as a ruling on the
issue.

`dispatch listen` returns what concerns its session: a message to it or to
`all`, and, on an issue or a pull request it holds, any comment that is not
its own and any change of a `decision/*` label. Its caller says how long it
waits at most, and "nothing came" is an answer of its own. It reads the
comments of both repositories since a place it is given, and prints the
place it has read to, for the next call. So it follows the channel to its
next issue, and misses nothing between two calls.

> **Updated:** 2026-12-25. A comment on the channel that addresses nobody,
> as a person writes one, is returned to every session, since nothing else
> would say that it was passed over. Of a comment that an account other than
> the operator's wrote on what the session holds, the account and the
> address are returned and not the text, which anybody can write on a public
> pull request and the session would read beside its own instructions.
> On a pull request, a comment that names no session and opens as a review or
> as gate findings is not returned: it is the work of the holder's own agents,
> which this section leaves to their harness, and nearly all that is written
> there. A session holds an issue or a pull request as of the comment and not
> of the reading, so one whose claim another ended hears that and what was
> said before it; a pull request stays with it until another dispatch takes it
> over. "Any comment" is one of the conversation: a review submitted by the
> forge's review form, its text or its comments on lines, is in neither listing
> `listen` reads. [framework/dispatch.md](../framework/dispatch.md) §2.1 and §4
> have each.

### 6.2 What the forge allows, and what else could carry it

| Limit | Value | Source |
| --- | --- | --- |
| Comments on an issue | 2,500 | Observed on 2026-12-24: the forge's search lists issues with exactly that many, and none with more |
| Length of a comment | 65,536 characters | Said in the forge's community forum, and not in its documentation |
| What an account creates, in the browser and by the API | 80 a minute and 500 an hour | Documented as the general rule ([rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)) |
| Requests of an account | 5,000 an hour, not counting one that names the answer it holds and finds nothing new | Documented (the same page, and [best practices](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api)) |

The first is met soonest: the channel held 232 comments after its first 17
hours, and would have been full in eight days. **`dispatch say` writes to
the oldest open one with fewer than 1,000 comments.** Where there is none it
opens the next, with its label, a title and a body in one request, and
closes the full one with a link to it.

The third is shared by all sessions of the account, which wrote 166 comments
in the busiest hour of §1's window. `dispatch` waits a second between two
writes, as the documentation asks.

| Instead of an issue | Why not |
| --- | --- |
| An issue for each conversation, closed when it is answered | It meets no limit either. But with the questions about work asked on their issues, most of what is left are notices, which nobody answers and so nobody closes |
| The forge's Discussions | They are written [by GraphQL](https://docs.github.com/en/graphql/guides/using-the-graphql-api-for-discussions), which a proxy may refuse (§7.2) |
| A git branch as a log | It has no limit and an order of its own. But the operator cannot read it on a phone, and two writers at once have to repeat |
| A service of our own, such as a Matrix server | It wakes its reader. But each session needs a credential for it, and it is down with the cluster that the sessions repair |

## 7. What a session needs

### 7.1 In any harness

**The protocol asks a session for four things**: a name it keeps
(`DISPATCH_SESSION`), a shell to run commands in, a way to wait for one, and
a token for the forge. What follows from that:

-   **Every call to the forge is REST**, the move of `main` included, since
    a proxy may refuse GraphQL.
-   **New rule** (dispatch.md §2.2): **a rule is held by a command or by
    `main`'s protection, and `dispatch audit` finds what went past them**: an
    issue without its labels, a pull request that merged with no `end`
    record. A harness may refuse earlier, and is never the only guard. What
    no command sees, such as a builder that fetches, is for the role to
    keep.

    > **Updated:** 2026-12-26. `dispatch audit` requires an unanswered ready
    > record beside the `end` record
    > ([framework/dispatch.md](../framework/dispatch.md) §2.2), since
    > `dispatch abandon` leaves an `end` record too and a pull request left
    > out of the queue and then abandoned has its ready record answered.
-   **The roles are a document of this repository**, `framework/roles.md`,
    with what a builder, a reviewer and an architect each has to know. A
    harness's own files for its agents name it, and add only what that
    harness needs.
-   **A session begins with `dispatch status`**, as AGENTS.md says. It
    prints what the session holds, and what nobody does: a queue whose front
    could have landed an hour ago, a queued pull request with what blocks
    it, a close-out that is owed, a `blocks-main` with its reason and its
    age, a deploy that failed or that waits at the approval, and a claim
    that may be taken.
-   **Three things that stand on one machine today become commands of this
    repository**, each by an issue of its own and none by a slice of §12:
    `gate-run`, the locks that keep heavy commands apart; a preview that
    runs from a workspace, where today it goes through the primary checkout
    ([framework/testing.md](../framework/testing.md) §5.1); and a script, in
    shell, that makes a container ready.

    > **Updated:** 2026-12-31. There is no command `gate-run`. The heavy
    > commands take their room on the machine themselves
    > ([framework/testing.md](../framework/testing.md) §1).
-   **A gate that could not run is named as not run** in the pull request's
    `## Gate`.

### 7.2 Under Claude Code

An example of how one harness meets this. Nothing outside this section rests
on it.

| What the protocol asks | What Claude Code has |
| --- | --- |
| A name | `CLAUDE_CODE_SESSION_ID`. A hook at the session's start hands it on as `DISPATCH_SESSION`, through the file `CLAUDE_ENV_FILE` names ([hooks](https://code.claude.com/docs/en/hooks), "Persist environment variables") |
| `dispatch status` first | The same hook prints it into the session's context |
| A way to wait | A command in the background, whose end wakes the session. In a cloud session it is stopped after 30 minutes, or after the `timeout` it was started with, two hours at most ([tools](https://code.claude.com/docs/en/tools-reference), "Time limit for background commands") |
| Rules held early | Hooks that check a spawn, a pull request and a builder's report, and deny rules for `gh issue create` and `gh pr merge` |
| The roles | The files under `.claude/agents/`, which name `framework/roles.md` |
| Talk within one dispatch | Messages between a session and its agents |
| A session elsewhere | A cloud container. Its proxy refuses GraphQL, and with it `gh issue` and `gh pr`, and lets git push branches alone ([cloud environments](https://code.claude.com/docs/en/cloud-environments), "GitHub proxy"). Its instructions commonly keep it off `main`, so it queues with `--queue` |

> **Updated:** 2026-12-24. In a cloud session the hook hands on
> `CLAUDE_CODE_REMOTE_SESSION_ID`, the conversation's id, since the
> conversation is what a new container restores.
> [framework/dispatch.md](../framework/dispatch.md) §2.2 states the name of
> each kind of session.

The directory `.claude/`, which holds workspaces and scratch, is a path of
this repository and stays, whatever harness works in it.

## 8. Older commands beside newer ones

Sessions work from checkouts of different ages. Beside a newer command, an
older one

-   reads every claim: a record gains text and fields, which it passes over,
    and never a new kind of event or a new version, at which it would refuse
    the whole issue. The ready record is a comment to it;
-   takes its turn by the label `merge-turn` and knows no `flock`, so it and
    a lander do not wait for each other. Two at once cost runs of CI (§4.3).
    Once the repository has no such label, it takes no turn and says so;
-   lands past what it does not know, which is `merge-ready`, `blocks-main`
    and a blocker;
-   refuses an issue that is on no milestone, and every claim on a phase once
    a milestone has a title that it cannot order.

**So the queue starts in one sitting, at the merge of the slice that brings
it** (§12). The new labels exist by then. Each checkout that sessions land
from is brought to that commit, no `dispatch merge` that was started before
is still running, and the scripts outside this repository that move `main`
or keep an order of their own are deleted. `merge-turn` goes with the next
`up` of the `github` stack. Until then one side goes on landing for both.
Somebody can still land from an older checkout, past a label it does not
know.

## 9. What this leaves in the threat model

**A session outside the workstation is an actor again.** rfc-005 records
that no cloud session is used on this repository, and threat-model.md §2.3
covers the sessions on the workstation alone. A session elsewhere holds none
of the installation's credentials, save the model gates' key where it is
given that one. It acts on the forge as the operator's account and reads the
web, and it is steerable, as every session is.

**A forged ready record opens no new route.** Any session of the account can
move `main` by itself once the checks are green (threat-model.md §3.2), one
in a cloud container too: the proxy there
["doesn't limit which branches a push can
update"](https://code.claude.com/docs/en/cloud-environments),
so what keeps such a session off `main` is its instructions alone. What the
queue changes is that it need not break them. **The operator accepts this
residual:**

> A session that may not move `main` can have another session move it, by a
> review and a ready record that it writes itself. The lander compares the
> change with the record and does not judge it. From `main` the change runs
> with the credentials of `physical` in the plan, and `dns`, `k8s-base` and
> `apps` apply it with nobody asked. What stands between is the required
> checks, a red preview that the record does not name, and, for a resource
> step of `physical`, its approval.

It fails the second clause of threat-model.md §4's test, since the session
holds the shorter way already. Preventing it would take a second review, on
the workstation, of every pull request from elsewhere. The clearance check
of rfc-005 §5.2 does not close it where a lander clears on the record's
word, so that check's design has to say what a lander reads first.

> **Updated:** 2026-12-26. The clearance check is not built, so no design of
> it will say what a lander reads first. The operator accepted both the gap
> the check was to close and this residual
> ([threat-model.md](../threat-model.md) §3.2).

**The operator's quoted word** can be forged, as today, and that is accepted
(threat-model.md §2.3). A second session now acts on it, which is why the
word licenses only what the record names.

## 10. What does not propagate

-   **"Each dispatcher merges only its own pull requests"** (dispatch.md §2,
    rule 4). The ready record says what a lander has to know.
-   **The turn by a label** (dispatch.md §2, rule 9). It passed a holder that
    was silent, and in the queue silence is the ordinary case.
-   **The operator's word for taking another session's claim.** It is kept
    for claims that are not quiet.
-   **A train named by hand**, with `--then` (dispatch.md §2.1). The queue
    says which pull requests land together.
-   **Phases in the order of their titles**, with `Parallel` beside them and
    the label `blocker` between them (dispatch.md §3.1, §4). They described
    one project. That a goal opens with an approved design and closes with
    the operator's acceptance is kept, for any milestone that names its
    design.

## 11. The documents this content lands in

| Document | What lands there |
| --- | --- |
| [framework/dispatch.md](../framework/dispatch.md) §1 | The first page: the path of one issue, each step with its command, and what to do when a step refuses |
| dispatch.md §1.2, §1.3 | The push at every commit, when a workspace is removed, the session that builds |
| dispatch.md §2 | One kind of session, two claims at once, the quiet claim, and the queue, in the place of rules 4, 7, 8 and 9 |
| dispatch.md §2.1 | The commands, by what each is for |
| dispatch.md §2.2 | What holds a rule in any harness, and §7.2's example |
| dispatch.md §3, §3.1, §4 | Who closes a round; milestones and orders; the channel |
| `framework/roles.md`, a new document | What each role has to know |
| [framework/rfc.md](../framework/rfc.md) | A milestone of any project, where it speaks of one |
| [framework/ci.md](../framework/ci.md) §3 | What a failed run holds, and how an approval reaches the operator |
| [framework/github.md](../framework/github.md) §3 | The labels, declared in `conventions.forge`: those that come, and `merge-turn` out |
| [operations.md](../operations.md) | What a milestone waits for blocks its checkpoint, where it says `blocker` |
| [threat-model.md](../threat-model.md) §2.3, §3.2 | The session outside the workstation, and the residual of §9 |
| [rfc-005](rfc-005-threat-model.md) | A note where it retires the cloud session |
| `AGENTS.md`, `.claude/` | `dispatch status` first; the push at every commit; when a workspace is removed; who closes a round |

## 12. How we get there

Each slice is one pull request and removes what it replaces. **The operator's
case, a session that files, builds, has its change reviewed, queues it and
ends, works after slice 4.** Until slice 5, a hold is asked for by message,
as today. Until slice 8, a pull request that is left out after its session
ended takes the operator's word to be taken over, as today.

Slices 1 and 2 can run together. From slice 3 on they go one after another,
since most of them change the same modules.

1.  **Any session runs `dispatch` as it is.** REST and conditional requests
    for every call; `DISPATCH_SESSION`, which Claude Code's hook sets; the
    new labels declared, which one `up` of the `github` stack then makes.
    -   *Owns* the `forge`, `cli` and `hooks` modules of
        `src/kluster/scripts/dispatch/` with their tests,
        `.claude/settings.json`, `src/kluster/conventions/forge.py`,
        github.md §3, dispatch.md §2.1 where it says who runs the commands,
        threat-model.md §2.3, and the note in rfc-005.
    -   *Shown false by* the suite run against a `gh` that refuses GraphQL,
        and by a second audit within the hour that spends more than a few
        requests.
    -   *Done when* a cloud session has claimed an issue with the pinned
        `gh` and no wrapper, and the labels exist.

2.  **A session builds its one issue.** The rule of §3.2, and the field of
    the brief that says so.
    -   *Owns* the `brief`, `claim` and `record` modules with their tests,
        and dispatch.md §1.3 and §3 on who closes a round.
    -   *Shown false by* a session that builds and is let claim a second
        issue.
    -   *Done when* a session has built an issue that another agent reviewed
        and closed.

3.  **The ready record.** `dispatch merge` writes it and lands from it, still
    by the turn, and any session finishes the close-out of a merged pull
    request.
    -   *Owns* the `merge`, `train`, `audit` and `cli` modules and one for
        the ready record, with their tests, rule 4 of dispatch.md §2,
        dispatch.md §1.2 and AGENTS.md on when a workspace is removed, and
        threat-model.md §3.2.
    -   *Shown false by* a test that stops the close-out after each write
        and lets another session, with a repository that holds none of the
        commits, finish from the forge; and by a head pushed after the
        record that lands.
    -   *Done when* a merged pull request whose session has ended was closed
        out by another.

4.  **The queue.** `merge-ready`, `--queue` and `--land`, the `flock`, the
    atomic push and the wait of §4.3, a train across sessions, a pull
    request built on another. It starts as §8 says.
    -   *Owns* the `merge`, `train`, `turn`, `audit`, `forge` and `cli`
        modules with their tests, `src/kluster/conventions/forge.py` and
        github.md §3 for the label that goes, rules 4, 8 and 9 of
        dispatch.md §2, and dispatch.md §2.1 on `merge`.
    -   *Deletes* the `turn` module, `merge-turn` and `--then`. *dispatch.md
        loses* rule 9, the work by hand in rules 4 and 8 and the inner steps
        of a merge, and *gains* the table of §4.4.
    -   *Shown false by* a test that stops the lander after each write in
        turn; by two landers in repositories of their own, started together,
        of which either pushes over a train whose run is under way or has
        not been reported yet; by one that waits for a train whose run
        ended an hour ago, or that counts its wait anew after it was
        stopped; by a change that lands after its pull request left the
        queue; by two pull requests, green apart and red together, that end
        with both still queued; and by one that lands the commits of an
        unlanded one it is built on.
    -   *Done when* a pull request whose session has ended was landed by
        another, two machines have landed from one queue with no agreement
        between them, and no script outside the repository moves `main`.

5.  **What holds a landing, and the deploy followed.** `dispatch file` with
    `--blocks`, `dispatch hold`, the alert issue, the approval.
    -   *Owns* the `merge`, `train`, `audit`, `forge`, `cli`, `claim` and
        `filing` modules and the ready record's, with their tests, ci.md §3,
        and what dispatch.md §2.1 and §4 say of these.
    -   *Shown false by* a landing past any other row of §4.5's table in a
        test, and by a deploy that carries a pull request under
        `blocks-main` and another.
    -   *Done when* a change has been read live with nothing landed on it,
        and nobody was asked by message to wait.

6.  **No main line.** The rules of §3.3 on milestones. After slice 5, which
    reads the links, and before a milestone of another project is opened.
    -   *Owns* the `milestones`, `claim`, `filing`, `ledger`, `audit` and
        `cli` modules with their tests, dispatch.md §2, §3.1 and §4 where
        they speak of milestones, rfc.md where it does, its §4.2 included,
        by which a checkpoint never closes, and `docs/operations.md` where
        it says `blocker`.
    -   *On the ledger*, in the sitting of its merge: M3 and M4 keep their
        titles and their issues, as two milestones among others. M4's
        description names no design today: it gets the line `Design:
        Aetf/kluster-ops#121`, and M3's checkpoint blocks that issue. The
        open issues of `Parallel` come off it, and it is closed. The label
        `blocker` goes.
    -   *Shown false by* a claim that a title decides, and by a builder's
        claim let through while the design it needs is unapproved or
        blocked.
    -   *Done when* an issue on no milestone has been filed, claimed and
        landed, and `Parallel` is closed.

7.  **The channel.** `dispatch say` and `dispatch listen`, in the place of
    both sides' listeners.
    -   *Owns* a module of their own, `forge`, `cli`, rule 7 of dispatch.md
        §2, and dispatch.md §4.
    -   *Shown false by* a message to one session that another's listener
        returns; by two sessions whose names begin alike, of which one is
        given the other's message; by a ruling on a held issue that the
        listener does not return; by one that misses what is said across a
        change of the issue; and by an hour with nothing new that spends
        requests.
    -   *Done when* the open issue has the label, a title and a body for any
        dispatcher, and neither listener of today is left.

8.  **Claims.** Two at once, the brief in the record, the note of a handing
    over, the quiet claim, the push at every commit. After slice 7, whose
    first line it reads as a sign.
    -   *Owns* the `claim`, `brief`, `record`, `prcheck`, `merge`, `audit`,
        `forge` and `cli` modules with their tests,
        `.claude/agents/kluster-builder.md`, dispatch.md §1.1 and §1.2,
        rules 1 to 3 of dispatch.md §2, and AGENTS.md under "Working beside
        other agents".
    -   *Shown false by* a test that interleaves two claims at every step
        and finds two holders or none, and by a claim that is abandoned as
        quiet though its session wrote on another issue within the day.
    -   *Done when* a claim made on one machine is taken over on another and
        finished there from the forge alone.

9.  **The first page.** `dispatch status`, and what a session begins with.
    After slices 5 and 8, whose findings it shows.
    -   *Owns* a module for `status`, `cli`, `hooks`, dispatch.md §1, and
        AGENTS.md's pointer to it.
    -   *dispatch.md gains* the first page, and what only a coordinating
        session needs moves behind it.
    -   *Shown false by* the proof below. *Done when* that has run.

10. **No harness assumed.** The roles as a document, dispatch.md §2.2 as §7
    has it, and the finding of the audit for a pull request that merged with
    no `end` record.
    -   *Owns* `framework/roles.md`, `.claude/agents/`, dispatch.md §2.2, and
        the `audit` and `hooks` modules with their tests.
    -   *Shown false by* a rule that only a hook holds and dispatch.md does
        not name as the role's to keep.
    -   *Done when* a builder and a reviewer in another harness have each
        done one issue from the repository's documents alone.

    > **Updated:** 2026-12-25. The builder's hook refuses `dispatch merge`
    > and `dispatch hold` from slice 5 on, as it does `claim` and `abandon`.

    > **Updated:** 2026-12-26. The audit finding for a pull request merged
    > past the queue requires an unanswered ready record beside the `end`
    > record ([framework/dispatch.md](../framework/dispatch.md) §2.2), since
    > `dispatch abandon` leaves an `end` record too.

**The proof.** A session that is told of no other session files one issue,
builds it, has it reviewed, queues it and ends, having read only the first
page of dispatch.md. Two coordinating sessions work meanwhile. The issue is
closed, its change is deployed, and no message was needed.

## 13. Open questions

None for the operator. These are settled on first contact:

-   Whether a move of `main` over REST is refused in the same cases as the
    GraphQL one that is used today. Slice 1 finds out on a branch with the
    same protection; if it is not, a push by git is, which the protection
    holds as well.
-   Whether a commit that no branch names can be fetched by its hash, and
    then read by `jj`. The forge's API serves one. Slice 4 finds out first;
    if it cannot, the lander compares the reviewed commits with the
    branch's through that API.
-   Whether Claude Code keeps a cloud session's id when its container is
    replaced. Slice 1 finds out; if it does not, the hook sets
    `DISPATCH_SESSION` from the conversation's id, which is there as well.

    > **Updated:** 2026-12-24. Nothing rests on it: the hook takes the
    > conversation's id in every cloud session.
