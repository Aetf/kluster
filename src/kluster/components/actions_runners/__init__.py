"""GitHub's runner scale sets: the controller that runs them, the definitions of their kinds, and what their pods may be.

What the controller may do, what a restart of it leaves running and which
releases of a scale set it keeps are declarative/cluster-infra.md §1, item 15;
how a bump moves the definitions is §1.2 there. The component declares no scale
set and holds no credential. It declares the policy on the pods of the runners'
namespace (`.admission`), which is an application's (`components.apps.runners`).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.components.actions_runners.admission import runner_pods
from kluster.lib.k8s import Cpu, Legacy, LegacyNode, Memory, Resources, helm_chart, namespace
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = ('RunnerController', 'chart_values')

#: The memory request is the legacy container's own memory, 34 MiB at its
#: peak, rounded up. The controller holds in memory every pod, account, role
#: and role binding of the cluster, so what it needs grows with them.
_RESOURCES = Resources(
    Memory(request=40, limit=192),
    Cpu(request=10, limit=200),
    Legacy(
        declared='its container `manager`, of 0.14.2, with one scale set of at most four runners: no requests, no limits',
        working_set=81.0,
        cpu=0.0023,
        throttled=None,
        # It has no memory limit to be killed at.
        kills=0,
        node=LegacyNode.HOMELAB,
        window='the seven days to 2026-12-25 07:55Z, of which 125 hours hold samples',
        source="an archive of the legacy cluster's Prometheus",
    ),
)


def chart_values() -> dict[str, object]:
    """The chart's values: one replica that meets `restricted` (cluster-infra.md §0) and is ready when it answers."""
    return {
        'fullnameOverride': conventions.RUNNER_CONTROLLER,
        'podSecurityContext': {'runAsNonRoot': True, 'seccompProfile': {'type': 'RuntimeDefault'}},
        'securityContext': {
            'allowPrivilegeEscalation': False,
            'capabilities': {'drop': ['ALL']},
            'readOnlyRootFilesystem': True,
        },
        'resources': _RESOURCES.rendered(),
        'flags': {
            # The chart renders both of the container's probes for this value
            # and neither without it. The answer asks nothing of the API
            # server or of GitHub (`healthz.Ping`, `main.go` at 0.15.1), so a
            # slow one restarts no running controller.
            'healthProbeBindAddress': ':8081',
            # The chart's own is `debug`. The controller starts each listener
            # at the same level.
            'logLevel': 'info',
        },
    }


class RunnerController(Component, pulumi_type='kluster:actions_runners:RunnerController'):
    """The controller and its definitions, in a namespace of their own, and the policy on the runners' pods.

    `after` is what every child is installed behind. It is stated on the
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

        self.namespace = namespace(f'{name}-namespace', name=conventions.RUNNER_CONTROLLER_NAMESPACE, opts=behind)
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.metadata.name,
            values=chart_values(),
            opts=behind,
        )
        runner_pods(f'{name}-pods', opts=behind)

        self.register_outputs({})
