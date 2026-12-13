"""Reloader: rolls a workload when a Secret it reads changes content.

Reloader watches the Secrets that an annotated workload reads, and records on
the workload's pod template the hash of each Secret's data it last rolled the
workload on. Whenever a Secret holds other content than that hash records, it
rolls the workload: when the Secret is updated, when it is created, and at
Reloader's own start, which compares every Secret it finds with what its
readers last rolled on. A Secret updated while Reloader's pod is not running
is therefore rolled onto when the pod starts, and a start that finds nothing
changed rolls nothing. The chart's `reloadOnCreate` turns on the create, and
its `syncAfterRestart` the comparison at start: with ConfigMaps ignored, the
start is held back without it and acts on no create at all. A workload with
no hash recorded is rolled once, so the first application of this contract
rolls each annotated workload once.

ConfigMaps are not watched (the chart's `ignoreConfigMaps`). Configuration the
program writes reaches its pods by name instead
(`kluster.lib.k8s.immutable_config_map`), and a chart's ConfigMaps roll its
pods by the chart's own checksum. Watching them would roll a workload again,
at Reloader's next start, onto each new ConfigMap its own run already rolled
it onto, since the hash is recorded under the object's name.

What the installation relies on it for is a Secret a controller in the
cluster writes, whose content the program never holds and which changes
outside a run: one the sealing controller unseals, one cert-manager renews,
one a database operator writes. A workload carries Reloader's annotation only
where it reads such a Secret (style/pulumi.md, "Resources and their
contents").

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
    """The chart's values: Secrets alone, compared at every start, in a container that meets `restricted`.

    `reloadOnCreate` and `syncAfterRestart` together make Reloader's start
    compare each Secret with what its readers last rolled on; neither does
    alone. The read-only root is the chart's own switch rather than the
    container context's field, because the switch also mounts a writable
    `/tmp`.
    """
    return {
        'reloader': {
            'ignoreConfigMaps': True,
            'reloadOnCreate': True,
            'syncAfterRestart': True,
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
