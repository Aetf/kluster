# The Model Gates

A model gate is a prompt that asks a model which lines of a change, or
of a brief, break one rule of this repository's documents. It adds
findings ahead of the review and replaces none of it. A gate is
`blocking` while its measurement meets the bar, and `shadow` otherwise,
its findings then advisory (§3).

What the model gates ask of a change and of a brief, what a run of them
leaves, how a gate is measured, and what a finding owes whom. They run
inside the protocol of [dispatch.md](dispatch.md), which says when a
dispatcher runs them and what is owed before a review and a merge (its
§3).

## 1. What a gate is asked

### 1.1 One question, over the change

**Each gate answers one narrow question.** A gate is a directory of
`src/kluster/scripts/dispatch/gates/` holding a prompt (that package
says what else). Its trigger is a set of path patterns. It runs where
the change touches a path the trigger matches, and on a brief when the
trigger names one and the brief is claimed (§2.2).

**It is shown the change as a reviewer reads it**: each file the change
writes that its trigger matches, whole, as the head holds it, every line
under its number with the change's diff inline, the lines the change
writes marked and the lines it removes standing where they were; and the
message of each of the change's commits whose place its trigger matches,
`:commit/<sha>`, the subject being line 1. A file the change deletes,
one that is not text, and text this repository holds but did not write,
generated or recorded, are not shown. No code of the gate's own narrows
what the question is about.

What a gate is shown goes into one call up to a fixed bound, and past
the bound into more, cut by file, and a file too long alone into runs of
its lines, each with the hunks it holds. Each call is asked three times,
and each answer is a sample.

The model is asked which of the lines the change writes break the gate's
rule, reading the rest of what it is shown as their context, and answers
with a list of places, each a path and the lines it is about at the
head, a reason, and after the reason a verdict on whether the place
breaks the rule, so the model gives its reason before it judges. **Only
a place whose verdict says it breaks the rule is a finding**: a place
judged clean is set aside before anything else is made of the reply, by
`dispatch gates`, a claim and `calibrate`, which measures a gate (§3),
alike, so a sample that lists a place only to say it is clean adds
nothing to it, and the run logs how many places each call's samples set
aside. The call's fixed text says the list holds only places that break
the rule, and what the verdict means. The reply is held to a schema by
the API's structured outputs. The schema of each call names the paths it
showed, and a reply that names another is a sample that answered
nothing; a finding at a line the call did not show is dropped.

### 1.2 What it reads beside the change

**Beside what it is shown, a gate reads the whole repository** through
read-only tools the model calls before it answers: a file whole or a run
of its lines, a search of the tree for a regular expression, optionally
under a path, and a directory's listing (`gates.tree`). Each answers
from the local store at a commit, the change's head unless the call
names its base, so no checkout is made or written, a historical head
under `calibrate` reads as a live one does, and nothing outside the
repository is reachable; a claim's gates read at the commit the
dispatcher's checkout is at. A path outside the tree, or one that names
nothing at the commit, is an error the model reads, and the call goes
on. The loop is the SDK's own tool runner, bounded in tool rounds per
call and in the bytes one answer holds (`gates.model`, `gates.tree`); a
call still reading at the bound is a sample that answered nothing, and
the run logs each call's rounds and tokens and their total. What the
tools return is context: the places a finding may name are still the
parts the call showed.

### 1.3 Where a finding stands

**A finding stands only on the lines the change writes at the head**,
within a margin set beside the bar (`gates.calibration`): the lines it
adds or rewrites, every line of a file it adds and of a commit's message
among them, and, where a hunk only removes lines, the line either side
of where they stood. The gate's question is which of the change's lines
break its rule, and a line the change leaves as it was is the
reviewer's. Each sample's findings anywhere else are dropped before the
samples are matched, by `dispatch gates` and `calibrate` alike, and the
run logs how many it dropped at each path. Each call's fixed text tells
the model the same, and the run reads those lines off the rows the call
shows.

The samples' findings left at one path, taken in order of their lines,
each join the earliest place whose own lines they lie within the margin
of, and that holds no finding of their sample; a finding that joins none
opens a place. So a place is linked within itself, each of its findings
within the margin of another of them, it holds at most one finding of
each sample, whatever order the samples came back in, and a finding
stands on a majority of its call's samples. Each call's samples are
matched alone, so where a file too long for one call is cut, a finding
about lines on both sides of the cut can stand twice, or in neither run.

### 1.4 The rule it quotes, and what its word is worth

The rule the prompt quotes, the gate's canonical section, is a section
of a document in this repository, read from the tree at the head under
review, so the gate never restates it. What a gate's model says can only
add a finding. It approves nothing, and every deterministic check runs
whatever it says.

### 1.5 The key, and a call that fails

The gates ask with the Claude Console API key the register files for
them ([credentials.md](../credentials.md) §3), which nothing else reads.
Running them spends the API credit of the organization that key belongs
to, and no CI job runs a gate. On a workstation that does not hold the
key, every gate asks nothing, and the comment says so.

**A call the API refuses for the key's rate limit, a `429`, is waited
out** as the API's `retry-after` says, each wait logged before it starts
with the API's reason and its length, for up to a bound over the call
set beside the client (`gates.model`): the limit clears as the minute it
is metered over passes, so the refusal is no failure of the call. The
calls in flight at once are bounded beside the pool that sends them
(`gates.ask`), a handful, so a run seldom provokes the refusals it then
waits out. Any other failure the SDK retries. A call the API still fails
after that, or still refuses once its waits reach the bound, is a sample
that answered nothing. Where a call's unanswered samples could still
have made a finding stand, every file, or run of a file's lines, it
showed is left undecided, and so is a place a sample found that they
could still have made stand: a shadow gate passes such a place, and a
blocking gate holds it against the change as it holds a finding, until
it is asked again or appealed.

### 1.6 No verdict

**A gate gives no verdict wherever the run cannot put its question to
the model as the gate declares it, or could not record the answer**: a
part the question is made of does not come to hand, the model cannot be
reached, or what it answered would not fit where the run records it. Its
line in the comment, or the claim's log, says which. Today's instances
are a canonical section that does not read and a workstation without the
key, where the gate asks nothing, and a run whose answers would not fit
in one comment, where they are dropped, the last only on a pull request,
since a brief's run is recorded in the claim's log. A shadow gate that
gives no verdict passes, and a blocking one refuses (§2.1).

## 2. A run, on a pull request and on a brief

### 2.1 On a pull request

**`dispatch gates <pr>` asks the gates the pull request's paths
trigger**, after its deterministic checks ([dispatch.md](dispatch.md)
§2.1), and exits non-zero on any finding of a blocking gate, or place it
left undecided, that no appeal answers, on a blocking gate that gave
no verdict, and where none of the gates it triggers could be asked, since
that run judged nothing. Otherwise, a shadow gate decides nothing here.

Three steps of the command keep the gates honest:

-   `dispatch gates calibrate <gate>` measures a gate against its
    history, beside the gate its record holds where the two differ, and
    writes its record where it does no worse (§3);
-   `dispatch gates harvest <pr>...` records in each gate's history the
    places the reviews and rulings on those pull requests tag (§4);
-   `dispatch gates appeal <pr> <report>` writes a builder's appeals
    into the comment of the pull request's head (§4).

**The run leaves one comment, the only thing it writes**, headed
`## Gate findings (head <sha>)`. A run at the same head edits it in
place, keeping the appeals it records: an appeal of a finding goes to
the nearest finding of the new run, of the same gate and path, within
the margin of the one it was written on, and an appeal of an undecided
place to an undecided place of the same gate over the same lines. Each
appeal answers one place at most, so a finding the new run split in two,
or found where a call had failed, is held again. A run at a new head
posts another. Each finding gives its place, its gate, its status, its
reason, its samples and a link to the rule at the head. Below the
findings, a fenced `json` block records the whole run: each gate with
its model and status, whether it asked and whether its answers were
dropped, and every place a sample found or the samples left undecided,
with one letter for each sample's word there: a finding, a pass where
the sample answered and found nothing there, or none where it answered
nothing. A place no sample found holds no entry, and is a pass. The
record keeps each sample's reason too, for every entry whose samples are
not a unanimous pass. The comment fits in the most a GitHub comment
holds: where it would not, the reasons give way first, then the list of
findings above the record, and the verdicts stay. Where the run's
answers would not fit even as verdicts alone, every gate's answers are
dropped, and the comment says why.

### 2.2 On a brief

Once every precondition of `dispatch claim` passes
([dispatch.md](dispatch.md) §2.1), the brief goes to the gates whose
trigger names a brief: a pattern rooted at `:brief/` that matches the
path the brief is read at. The brief is read as a change that writes one
file whole, at `:brief/<areas>/<file>`, where the areas are the issue's
`area/*` labels, so a trigger that takes every path of a pull request
takes no brief. Today that gate is `conclusion`, for the brief of an
issue in `area/cluster`, and the brief of any other issue is asked
nothing. The canonical sections of the gates a brief goes to are read
from the dispatcher's checkout, which is the tree the claim runs in, and
each gate is shown the brief whole, with no examples (§3.3). Their
verdicts land in the claim's log. That is where the dispatcher runs the
claim, and the brief can still be rewritten before the agent is spawned.
A pull request is public, and a brief can name what a public page must
not.

**A verdict on a brief refuses nothing**, whatever status the gate's
calibration earns. That status is measured on pull requests, and no
history holds a brief, so it says nothing of how the gate reads one; and
the brief is rewritten before the agent is spawned whichever way a
verdict reads. No appeal is recorded against a brief, which is rewritten
instead.

## 3. How a gate is measured

### 3.1 Shadow, blocking, and the history

**A gate is `shadow` until it is measured, and `blocking` only while its
measurement holds.** A shadow finding is advisory and blocks nothing.

A gate's history is its `cases.jsonl`: each case is a place a review
tagged with the gate (§4), a path and lines at a head the review read or
lines of one of its commits' messages, with the verdict the tag gives
and a link to the comment the tag is in. A case holds no text. Its head
is the forge's, and its change is that head against its merge base with
the base the forge records for the pull request, the change
`dispatch gates` reads. So the place is public. The comments `harvest`
records cases from are reviews and rulings on pull requests of this
repository. A brief is at no head of this repository, and makes no case.
A head the forge no longer serves drops its cases from every
measurement, even where a local store still holds it, so that a record
can be measured again from the forge, and `calibrate` names them; a
history every head of which is dropped measured nothing, and writes no
record.

### 3.2 A place holds one case

Every session writes as the operator's account
([dispatch.md](dispatch.md) §1), so a ruling the operator gave in so
many words is marked in its tag, `[gate:<name> operator]` or
`[gate:<name> clean operator]`, which the dispatcher writes only when it
relays the operator's own word, as an `end` record that quotes the
operator does. At one place, the same pull request, head, path and
lines, the operator's ruling replaces any other and no other replaces
it; otherwise a later ruling replaces an earlier one, later by when its
comment was written, as the forge gives it, the comment's id breaking a
tie. So a place ends with the same case whatever order its rulings are
harvested in, and harvesting rulings the history already reflects writes
nothing. `harvest` reports every replacement, and every ruling written
after an operator's at its place, which the operator's keeps out, naming
both sources. A comment that rules one place two ways rules it neither
way, and harvest reports it.

### 3.3 The examples

**A gate's prompt carries its most relevant cases as examples**, after
its rule, up to a fixed budget, chosen by a rule that turns on the cases
and the paths the run is shown alone: the cases whose path shares the
most leading directories with a file the run is shown, then the most
recent by when their ruling was written, a finding and a pass in turn.
An example shows a finding in the place it occurs, which a definition
alone does not. Each shows its place's lines as the local store holds
them at the case's head, whether the review found the place breaks the
rule or held it to the rule, and the reason its comment gives, read
through the forge, since a case holds no text: the line or list item in
which the gate's tag bound the case, as harvest binds it. A comment that
tags nothing gives a finding the line or item that names the place
closest to it: its own place exactly, then a place that opens on its
first line, then the one fewest lines from it within the margin. Where
two are as close, it gives none, since nothing says which is the case's.
It gives a pass nothing, since a place a review names untagged is named
for a defect. The budget and the rule are set beside each other, in
`gates.examples`. `dispatch gates` draws a pull request's examples from
every case of the gate.

**An example is never scored**: `calibrate` measures each pull request
with examples drawn from every other pull request's cases, so no case is
scored by a prompt that holds it. A brief is asked with none: its
verdict blocks nothing, and no record measures how a gate reads a brief
(§2.2), so nothing would show whether examples help it.

### 3.4 The score

**A gate is measured per pull request, against past reviews.**
`dispatch gates calibrate <gate>` asks the gate about each pull request
of its history as `dispatch gates` asks it, its examples drawn from
every other pull request's cases, with its canonical section read from
the dispatcher's checkout, and scores each pull request alone. A finding
of the gate recovers a review finding, a case tagged `[gate:<name>]`,
where both name one path at that head and their lines lie within the
margin, one to one: a model and a reviewer point at one defect a line or
two apart, and exact lines would score that as a miss and a false
finding. The pairs are as many as there can be, and of the pairings that
many, `calibrate` takes the one whose pairs fit best: a finding at a
case's own place first, then one sharing the most lines with it, then
the nearest. So where cases crowd one passage, each finding is judged
against the case at its own place before any case near it, and a case at
its own place is not spent on a neighbor's finding unless that leaves a
review finding unrecovered. A finding that recovers none is false where
a case tagged `[gate:<name> clean]` names its place. A case at a file
the gate is shown whose place lies outside the margin of every line the
change writes there is a place the gate is never asked about:
`calibrate` leaves it out of the score and names it, as it names a head
the forge no longer serves, and the history keeps it as it was. A review
finding at a file the gate is not shown counts as one it missed.

**The score** is the review findings recovered over the whole history,
and the false findings per pull request the gate ran on. The bar sets a
floor on the share of review findings recovered, a ceiling on the false
findings per pull request, and a floor on each count the history holds,
review findings and pull requests the gate ran on; its numbers are set
beside the record, in `gates.calibration`'s documentation. A false
blocking finding costs an appeal and a ruling, so the bar counts what a
pull request pays.

### 3.5 A finding no review made

**A finding no review made is confirmed once**, with a tag beside its
place that binds to that place and head for every later run. The
reviewer tags those at the head it reads. `calibrate` lists each finding
of its run that no case confirms or refutes, a replay on reviews older
than the gate or a finding fixed at a head no reviewer read among them,
and writes no record while one stands. It names each on a line of its
own as `#<pr> <path>:<lines> at <head>`, with no tag beside it, and the
dispatcher rules on them in the calibration pull request: a comment of
this account whose first line is `## Ruling`, a line for each place in
that form with its tag beside it, which `dispatch gates harvest` of that
pull request records as a case at the pull request and head the place
names. The head must be a commit of that pull request: one the gate's
history already holds a case of it at, which every place a calibration
lists is, or one the forge shows is the pull request's, a commit it
holds now, or the head a comment of this account on it was written
against, the head a review read or a findings comment ran at, and not a
commit a review cites in its prose. Otherwise, harvest reports the place
and records nothing. A review may name a place in the same form, and the
case is then that pull request's too.

A calibration in which any sample answered nothing, an API error left
after the SDK's retries or a rate limit that outlasted the bound among
the causes, measured nothing about what that sample's call showed, so it
too writes no record, leaves the one already there, and says why.

### 3.6 A change to a gate

**A change to a gate is recorded only where it does no worse on the
whole history.** Where the gate's record measured another prompt,
canonical text or model than the checkout holds, `calibrate` asks the
gate as the record holds it beside the gate as the checkout holds it, in
one run over the whole history, each pull request with the same
examples, and writes the record only where the candidate recovers no
fewer review findings and makes no more false findings per pull request.
Otherwise, it writes nothing, leaves the record as it was, and reports
both scores. The two are measured together, on the history as it stands,
rather than the candidate against the score the record holds, which was
measured on the history as it stood then and by samples of their own:
two runs of one prompt part by as much as a change to it moves the
score.

The fixed text every call carries, the form of an example's rows among
it, and the example selection are code, which only the code of its time
can ask again, so the gate as the record holds it is asked with them as
they run now. Where the record measured them otherwise, the candidate is
also held against the score the record holds, even where the prompt,
text or model moved too, and the same refusal follows where it does
worse. Where the history is the one the record measured, the same cases
and the same counts of review findings and pull requests, that is by
counts and exact. Where the history has changed since, it is by rates,
the share of review findings recovered and the false findings per pull
request. That check is weaker: the two runs are scored on different
histories, and by samples of their own, so a rate can move with the
cases added rather than with the change. A gate with no record is
measured alone, against the bar, and so is one whose record measured
exactly what the checkout and the code now ask.

### 3.7 The record

The record, `calibration.json`, holds the hashes of the gate's prompt,
the canonical text, its model id and the example selection, which is the
rule that chooses a run's examples and the budget; the gate it measured
in clear, its `prompt.md`, its canonical text and its model id, which
the next calibration asks again beside a candidate; the hash of the
history it measured; and the score. A case added stales nothing: it
moves the next measurement. Why the gate judged each place as it did
stays out of the record: `calibrate` prints every case to standard
output beside its label with what the gate made of it, and every place a
sample found with each sample's verdict and reason. The prompt is the
gate's `prompt.md` together with the fixed text every call carries
beside it and the counts its samples are judged by, so an edit to any of
them is an edit to the prompt.

The status is read off the record's score against the bar as it stands,
so a moved bar applies at once. A gate that blocks stays blocking where
its canonical section does not read at the head, and then refuses, since
it asked nothing. A record that measured some other prompt, text, model
or example selection reads as shadow, and the comment says which part
changed. A test case holds every record against its gate in the tree, so
such an edit fails the gate until `calibrate` runs again. A builder
holds no key and writes no record, so a gate lands without one and runs
in shadow until the dispatcher measures it, in a pull request of its
own.

## 4. What a finding owes whom

**A blocking finding goes back to the builder as a fix cycle before any
reviewer is commissioned.** The builder fixes it, and the gates run
again at the new head, or appeals it in its report, one line each:
`Gate appeal: <gate> <path>:<line>: <reason>`, where a finding in a
commit's message is appealed at `:commit/<sha>:<line>`, the SHA in full
as the findings comment gives it. `dispatch gates appeal` writes each
appeal beside its finding, or beside a place a blocking gate left
undecided, and refuses an appeal that names neither.

**The reviewer rules on each appeal, and on a gate's family of findings,
with a tag beside the place**: `[gate:<name>]` where the place breaks
the rule, a rejected appeal included, and `[gate:<name> clean]` where
the review holds it to the rule in so many words, an accepted appeal
included.

A tag binds to every place its line names, or its list item, the item
and the paragraphs indented under it being one, and an item nested under
it a unit of its own: a `path:line`, or a `:commit/<sha>:<line>` whose
SHA, seven characters of it or more, opens the SHA of one commit of the
change. So the tag goes on the line, or in the item, that names the
place, and the place of a rule the finding cites stays off it; a tag
whose line or item names no place binds to nothing, and harvest reports
it, as it reports a line or item in which one gate's tags disagree, or
one that names several places with the tags of several gates beside
them, which binds none of them, and text that opens `[gate` and then `:`
or a space and does not read as a tag.

`dispatch gates harvest` turns each tag in a review or a ruling this
account wrote, a comment whose first line is a review's heading
([dispatch.md](dispatch.md) §3) or `## Ruling` alone, into a case of
that gate, at a place the gate is shown at the head the place is at: a
tag on a file the change does not write, on a line the file does not
hold there, or on one outside the margin of every line the change writes
there, makes no case, since the gate is never asked about it, and
harvest reports it. Against the run recorded at the same head, where a
place on the lines the change writes that no finding of its run stands
within the margin of is one it passed, it reports each case the gate
judged otherwise, and each finding of the gate the review left untagged,
which a tag then makes a case. Every disagreement between a gate and a
reviewer therefore becomes a case, and moves the gate's measurement at
its next calibration.

An appeal that disputes the rule itself, rather than how the gate
applied it, goes to the operator as a `decision/pending` issue
([dispatch.md](dispatch.md) §4.1). A deterministic check has no appeal.
