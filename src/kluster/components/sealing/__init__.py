"""The sealed-secrets controller, which opens every SealedSecret the cluster is given (declarative/cluster-infra.md §1, item 3).

It installs into `kube-system`, which Talos exempts from Pod Security, so
this component creates no namespace (cluster-infra.md §0).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.lib.k8s import helm_chart
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = ('SealedSecretsController', 'chart_values')


def chart_values() -> dict[str, object]:
    """The chart's values: the name `kubeseal` looks for, and scheduled key renewal off (cluster-infra.md §1, item 3)."""
    return {
        'fullnameOverride': conventions.SEALING_CONTROLLER,
        # `0` turns off scheduled renewal alone: the controller still draws a
        # key at its start when it holds none.
        'keyrenewperiod': '0',
    }


class SealedSecretsController(Component, pulumi_type='kluster:sealing:SealedSecretsController'):
    """The controller and the `SealedSecret` definition, from the chart's pin.

    `after` is what the controller is installed behind. It is stated on the
    chart rather than left to the component's own `depends_on`, which Pulumi
    does not push down to a component's children.

    A Secret it made is put back as its SealedSecret states it, where
    somebody changes its data or deletes it by hand, so a value changes by a
    new ciphertext alone.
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

        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=conventions.SEALING_NAMESPACE,
            values=chart_values(),
            opts=self.child_opts(depends_on=list(after)),
        )

        self.register_outputs({})
