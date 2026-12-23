"""CloudNativePG: the operator every database runs under, its backup plugin, and the restore drills' admission policy.

What each is, and the order they install in, is declarative/cluster-infra.md
§1, item 5. The operator's pin carries the floor declarative major upgrades
need (workloads.md §4), which `update_crds` checks against the chart's own
`appVersion`.

The policy is `drill_admission`, defined beside the database shape it serves.
It is declared here because it is cluster-scoped, and an application declares
no cluster-scoped object (workloads.md §1); the parameters it reads are the
shape's to declare, in each database's namespace (workloads.md §4).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.components.apps.database import drill_admission
from kluster.lib.k8s import helm_chart, namespace
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = ('PostgresOperator', 'barman_cloud_values')


def barman_cloud_values() -> dict[str, object]:
    """The Barman Cloud plugin's chart values: a checksum of the chart's `ConfigMap` in the pod template.

    The checksum rolls the plugin when that `ConfigMap` changes, which the
    chart does not do itself (declarative/cluster-infra.md §1, item 5). The
    chart renders `additionalEnv` as a template, so the variable holds the
    SHA-256 of the `ConfigMap` as rendered; the plugin binds no variable of
    that name. The certificates its pod mounts need no checksum: the plugin
    reads them from their files at every handshake, so a renewal rolls
    nothing (credentials.md §5.5).

    The entry goes when the chart rolls its pods on that `ConfigMap` itself,
    or stops passing the sidecar's image through one. A release that renames
    or drops `templates/configmap.yaml` fails the render at `include`, and one
    that stops rendering `additionalEnv` as a template leaves the variable
    holding the template's own text: either shows in the preview of the bump.
    """
    return {
        'additionalEnv': [
            {
                'name': 'CONFIG_CHECKSUM',
                'value': '{{ include (print $.Template.BasePath "/configmap.yaml") . | sha256sum }}',
            },
        ],
    }


class PostgresOperator(Component, pulumi_type='kluster:postgres:PostgresOperator'):
    """The CloudNativePG operator and its Barman Cloud plugin, from their pins, and the restore drills' admission policy.

    The operator and the plugin share one namespace. `after` is what every
    child is installed behind. It is stated on the children rather than left
    to the component's own `depends_on`, which Pulumi does not push down to a
    component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        operator_chart: ChartPin,
        barman_cloud_chart: ChartPin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(f'{name}-namespace', name=conventions.CNPG_NAMESPACE, opts=behind)
        self.operator = helm_chart(name, pin=operator_chart, namespace=self.namespace.metadata.name, opts=behind)
        self.barman_cloud = helm_chart(
            f'{name}-barman-cloud',
            pin=barman_cloud_chart,
            namespace=self.namespace.metadata.name,
            values=barman_cloud_values(),
            opts=self.child_opts(depends_on=[*after, self.operator]),
        )
        drill_admission(f'{name}-restore-drill', opts=self.child_opts(depends_on=[*after, self.operator]))

        self.register_outputs({})
