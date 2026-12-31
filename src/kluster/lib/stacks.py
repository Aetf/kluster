"""Another stack of this project, as a stack program reaches into it.

A program names the stack by the census (`conventions.STACK_NAMES`) and gets
the `StackReference` to it in the organization and project the run itself is
in, so a stack of one installation never reads another installation's state.
What it reads out of the reference goes through `kluster.lib.stack_addresses`,
`kluster.lib.stack_volumes` or `kluster.lib.stack_vnics` where the output is an
address, a volume map or a VNIC map.

**A program reads only the stacks its row of `conventions.STACK_READS` names**:
what stands behind another stack's apply is decided from that census, and a
read it does not hold would be of outputs that an apply beside the reader's
still moves (framework/pulumi.md §3.1).
"""

from __future__ import annotations

import pulumi

from kluster import conventions

__all__ = ('reference',)


def reference(stack: str) -> pulumi.StackReference:
    """The `StackReference` to the stack named `stack`, in this run's organization and project.

    Refuses a stack that the census of reads does not name for the stack this run is of.
    """
    reader = pulumi.get_stack()
    if stack not in conventions.STACK_READS.get(reader, frozenset()):
        raise ValueError(
            f'{reader} reads the outputs of {stack}, which its row of conventions.STACK_READS does not name'
        )
    return pulumi.StackReference(f'{pulumi.get_organization()}/{pulumi.get_project()}/{stack}')
