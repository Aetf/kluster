"""`stack-plan --stack <name> --save-plan <file>`: a stack's plan, and whether an `up` held to it could change a resource.

It prints the native preview, the diff a reviewer reads, and saves the update
plan `pulumi up --plan` takes. It exits by one question (`cli`): 0 when an
`up` held to that plan can change no resource, 7, the preview's own refusal,
when it could, and anything else when there is no answer.

**It says nothing of whether an `up` has anything to write.** An `up` that
creates, updates, replaces and deletes nothing still writes the state the
program registers, and only `pulumi` knows what of it differs: so whoever
acts on a 0 runs the `up`, held to the plan, or needs none (framework/ci.md
§3).

**One run of the pinned CLI (`preview`) gives the answer and the diff.** Its
exit counts every step but one, the delete of a replaced resource's left-over
old copy, and that one is read from the saved plan (`guard`).

**On GitHub Actions a plan that could change a resource also writes its
digest** (`digest`), one annotation of the job, for the push that asks the
reviewer (operations.md §4).

**`local-stack-plan <stack>` gives the same answer on a workstation**
(`local`): the preview is of this checkout's program, under the slots of the
primary checkout, so it runs from any workspace.
"""
