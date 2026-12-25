"""Scheduling: the `PriorityClass` a held pod runs at (declarative/cluster-infra.md §1, item 11).

What holds a pod is declarative/workloads.md §1's Placement, and a held pod's
constraints name the class (`kluster.lib.k8s.Constraints`).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from putils import Component

__all__ = ('HELD_PRIORITY', 'HeldPriority')

#: The held class's value: above 0, a pod's priority when it names no class,
#: and below every class the system reserves, which start at two billion.
HELD_PRIORITY = 1000


class HeldPriority(Component, pulumi_type='kluster:scheduling:HeldPriority'):
    """The held `PriorityClass`: a held pod preempts a free one to take a node it fits.

    `after` is what the class is installed behind. It is stated on the child
    rather than left to the component's own `depends_on`, which Pulumi does
    not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.priority_class = k8s.scheduling.v1.PriorityClass(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=conventions.HELD_PRIORITY_CLASS),
            value=HELD_PRIORITY,
            # True would give this priority to every pod that names no class,
            # and leave a held pod none to preempt.
            global_default=False,
            # The default, stated because preemption is what the class is for.
            preemption_policy='PreemptLowerPriority',
            description=(
                'A pod its constraints hold to some nodes, by a site or an architecture, or keep to one, by '
                'a volume or a device: it preempts a free pod to take a node it fits (declarative/workloads.md §1).'
            ),
            opts=self.child_opts(depends_on=list(after)),
        )

        self.register_outputs({})
