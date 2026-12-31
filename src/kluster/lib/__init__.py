"""Shared code, in the layer between the custom providers and `conventions`.

What the layer is for is under "Layering" in docs/style/pulumi.md. The helpers
no area owns: configuration reading, the rendered-configuration mechanism, the
workstation slot mechanics, the acquisition chain a value the operator hands a
run is found through (`acquisition`), the Kubernetes helpers, the version pins,
the `pulumi` CLI runner and the backend and passphrase a run against each stack
is given (`stack_environment`), what code outside the `credentials` package
needs of the `age` tool and of a state-backend client bundle's layout, and the
marker a field carrying credential material is declared with (`secret`). And, in
`kluster.lib.<area>`, the code an area's component and a script both run, with
the files it reads beside it: today `state_backend`, which the `state-backend`
script and the appliance's component both run, and `monitoring`, the readings
and the scrape jobs, which the monitoring component runs and which are kept out
of it so that a script can read them. `putils` is the other home for shared
code — the Pulumi framework, which knows nothing about this installation.
The layer also holds `Refused`, the base of every refusal a script's `main`
receives, and the parser and the reader of a script that takes a secret by a
file, which refuse without repeating what was typed (`command_line`).

Nothing here is a component, and nothing here imports a component, a provider,
a stack program or a script. A helper here that declares resources is one of
the Kubernetes helpers (`k8s`): it declares them under the options its caller
passes, and returns what it declared.
"""


class Refused(Exception):
    """A refusal a script's `main` turns into one line and its own refusal exit status.

    The message is a sentence for the operator: what is wrong and, where one
    exists, the repair. The operator reads it, so it carries the repair, which
    a traceback would bury under the stack and make read as a crash.

    The type carries no exit status: each program's statuses are its own
    contract, stated in its epilog or its constants, and only its `main` knows
    which one a refusal ends it with. It carries no field either. A field, like
    a subclass, exists only where a program reads it; a script's refusal no
    program catches by name is raised as `Refused` itself.
    """
