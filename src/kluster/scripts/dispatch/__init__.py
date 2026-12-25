"""`dispatch`: the dispatch protocol of docs/framework/dispatch.md, as refusals.

Each subcommand performs one step of the ledger's life, from filing an issue
to merging its pull request and ending the dispatch, and refuses, naming every
precondition that failed, before it changes anything on the forge; `merge`
checks again once its turn has come, with its turn's label on (`turn`). `cli`
names the steps. The forge's API is reached only through `forge.Gh`, which
holds every call the steps make, while each step names the part it reads in
a `Protocol` of its own; the model gates extend it (`gates.forge.GateGh`).
Its git remote is reached through `jj` and `git`, in `merge` and `push`. The
model gates of `gates/` reach the Messages API, and nothing else here does.
"""
