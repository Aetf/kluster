"""Reloader: rolls a workload when a Secret it reads is updated in place.

Reloader watches the ConfigMaps and Secrets that an annotated workload reads,
and rolls the workload when one of them is updated and its data differs from
what it was. As installed here it acts on an update alone: the chart's
`reloadOnCreate` is left off, so an object created, or deleted and created
again under its name, rolls nothing, and an update made while its pod is not
running is never seen.

What the installation relies on it for is a Secret a controller in the
cluster writes, whose content the program never holds and which changes
outside a run: one the sealing controller unseals, one cert-manager renews,
one a database operator writes. Each is updated in place. Configuration the
program writes reaches its pods by name instead
(`kluster.lib.k8s.immutable_config_map`), so a workload carries Reloader's
annotation only where it reads such a Secret (style/pulumi.md, "Resources and
their contents").

One of the small standing set the legacy cluster proved, with no ordering
constraint beyond the CNI (declarative/cluster-infra.md §1, item 8).

Its namespace is `restricted`, the level an application gets, because nothing
it runs needs the host. The chart's pod security context already meets that
level, and its container security context is empty, with what `restricted`
asks of a container written out only as comments in the chart's own values;
so the component sets it (cluster-infra.md §0, rfc-007 §8).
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
    """The chart's values: a container that meets `restricted`, on a read-only root.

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
