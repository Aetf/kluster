"""Another stack of this project, as a stack program reaches into it.

A program names the stack by the census (`conventions.STACK_NAMES`) and gets
the `StackReference` to it in the organization and project the run itself is
in, so a stack of one installation never reads another installation's state.
What it reads out of the reference goes through `kluster.lib.stack_addresses`,
`kluster.lib.stack_volumes` or `kluster.lib.stack_vnics` where the output is an
address, a volume map or a VNIC map.
"""

from __future__ import annotations

import pulumi

__all__ = ('reference',)


def reference(stack: str) -> pulumi.StackReference:
    """The `StackReference` to the stack named `stack`, in this run's organization and project."""
    return pulumi.StackReference(f'{pulumi.get_organization()}/{pulumi.get_project()}/{stack}')
