"""The stacks of one project (docs/declarative/README.md §1).

`physical` exists before the Kubernetes API does; `dns` owns zones, the base
records that belong to no app, and the split-horizon rewrites; `k8s-base` owns
everything cluster-scoped; `apps` owns the applications and their namespaces.
`github` owns the forge the others are deployed by; `state-backend` declares
the appliance whose Postgres keeps their state (rfc-006 §4). Each of those two
is an operator stack, which CI does not apply (framework/pulumi.md §3.3).
Which one a program run declares is decided by the selected stack, not by
configuration — a run of `pulumi up -s apps` cannot touch a node.

Conventions travel as code (`kluster.conventions`); a StackReference carries
only machine facts.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import pulumi

from kluster import conventions

__all__ = ('program', 'run_selected')


def program(stack: conventions.STACK_NAMES) -> Callable[[], Awaitable[None]]:
    """The program that declares `stack`, the only one this imports.

    Each case imports its own program (framework/pulumi.md §3), as a statement
    rather than by a name put together at run time, because the layering
    contract (`pyproject.toml`) is checked on the import statements. The match
    has a case for every member of the census: the type check refuses it
    otherwise.
    """
    match stack:
        case conventions.STACK_NAMES.physical:
            from . import physical

            return physical.main
        case conventions.STACK_NAMES.dns:
            from . import dns

            return dns.main
        case conventions.STACK_NAMES.k8s_base:
            from . import k8s_base

            return k8s_base.main
        case conventions.STACK_NAMES.apps:
            from . import apps

            return apps.main
        case conventions.STACK_NAMES.github:
            from . import github

            return github.main
        case conventions.STACK_NAMES.state_backend:
            from . import state_backend

            return state_backend.main


async def run_selected() -> None:
    """Declare the selected stack, or fail loudly on an unknown one."""
    name = pulumi.get_stack()
    if name not in conventions.STACK_NAMES:
        raise ValueError(f'no program for stack {name!r}; expected one of {", ".join(sorted(conventions.STACK_NAMES))}')
    await program(conventions.STACK_NAMES(name))()
