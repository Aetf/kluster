"""`stack-plan --stack <name>`: what an `up` of the stack would write.

It prints the stack's plan and exits by the answer (`cli`), in the
preview's own table of exits and one exit beside it: 0 when an `up` would
write nothing; 7, the preview's refusal under `--expect-no-changes`, when it
would make a resource step, one that refusal does not count included; `cli.STATE_ONLY`, a code the CLI's table does
not hold, when it would rewrite state with no step; anything else when a
preview failed and there is no answer. The deploy chain acts on each of the
three answers differently (framework/ci.md §3). With `--save-state-only-plan`
it keeps the same three answers and, on a state-only plan, saves and guards
(`guard`) the update plan file `pulumi up --plan` takes; on any other answer
the file is removed. With `--save-plan` it answers instead whether an `up`
could change a resource, whatever it would write to the state: it saves the
plan such an `up` can be held to, and refuses one that could (`guard`). That
is the judgment of a preview that is to hold no change, refreshed or not.

A preview's own exit counts only steps, and an `up` that creates, updates,
replaces and deletes nothing still writes the state the program registers.
So the common path takes **one** run of the pinned CLI (`preview`): the
JSON preview with an event log of `kluster.lib.state_only`, which settles
nothing-to-write and state-only plans (and saves the guarded plan when asked)
in a single pass. Only when that preview plans a resource step -- counted or
uncounted, or a saved plan `guard` refuses -- does a second run print the
native `--diff --show-replacement-steps` for a human reviewer.

**On GitHub Actions a plan with a resource step also writes its digest**
(`digest`), one annotation of the job, for the push that asks the reviewer
(operations.md §4).

**The 0 has one known gap**, the layer's and so the operator driver's too:
the secret whose value alone changed that `kluster.lib.state_only` names.

**`local-stack-plan <stack>` gives the same answer on a workstation**
(`local`): the previews are of this checkout's program, under the slots of the
primary checkout, so it runs from any workspace.

**This package stands in for a flag the CLI does not have.** Its interface
is the one that flag would have: print the plan, exit by what an `up` would
write. But for the guard, the digest and `local`, it is part of the layer
`kluster.lib.state_only` states, whose docstring holds the layer's boundary,
its removal condition and its tripwire, for this command and the operator
driver both.
"""
