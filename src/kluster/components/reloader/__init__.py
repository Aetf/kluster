"""Reloader: rolls an annotated workload when a Secret or ConfigMap it reads is updated in place with other data.

It acts on an update alone, since the chart's `reloadOnCreate` is left off:
an object created, or deleted and created again under its name, rolls
nothing, and an update made while Reloader's pod is not running is never
seen. Why acting on an update is enough for the Secrets it is relied on for
is declarative/cluster-infra.md §1, item 8. Which workloads carry its
annotation, and what reaches a pod by name instead, is style/pulumi.md,
"Resources and their contents".
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.lib.k8s import helm_chart, namespace
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = ('Reloader', 'chart_values')


def chart_values() -> dict[str, object]:
    """The chart's values: a container that meets `restricted` (cluster-infra.md §0), on a read-only root.

    The read-only root is the chart's own switch rather than the container
    context's field, because the switch also mounts a writable `/tmp`.
    """
    return {
        'reloader': {
            'readOnlyRootFileSystem': True,
            'deployment': {
                'containerSecurityContext': {
                    'allowPrivilegeEscalation': False,
                    'capabilities': {'drop': ['ALL']},
                },
            },
        },
    }


class Reloader(Component, pulumi_type='kluster:reloader:Reloader'):
    """The Reloader controller, in a namespace of its own.

    `after` is what the controller is installed behind. It is stated on the
    children rather than left to the component's own `depends_on`, which
    Pulumi does not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(f'{name}-namespace', name=conventions.RELOADER_NAMESPACE, opts=behind)
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.metadata.name,
            values=chart_values(),
            opts=behind,
        )

        self.register_outputs({})
