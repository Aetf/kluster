"""VolSync: the operator that backs up a claim with restic into the backup bucket, and copies one claim into another.

The operator alone, with no secret: a `claim` under a retention class declares
its own `ReplicationSource`, and the restic repository's password and the
namespace's writer key arrive with it, while a move's copy is an `rsync-tls`
pair that needs neither (`kluster.components.apps.storage`, rfc-007 §8).
Installed after cert-manager, with the database operator, and behind the
volume snapshot definitions its controller watches
(`kluster.components.backup.snapshots`; declarative/cluster-infra.md §1,
item 5).

Its namespace is `restricted`: the chart's security contexts meet it, and the
movers that touch a volume run in the namespace of the PVC they back up, not
here (cluster-infra.md §0).

**Its restic movers run the mover pin**, `versions:image-volsync-mover`,
rather than the chart's default of its own release by tag. So a mover is an
image by digest, as every other image here is, and the backup-sizes reader's
tripwire (`tests/test_backup_sizes.py`) runs the script the movers run. A
test holds the pin's tag to the chart's version, the release the controller
expects its movers at.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.lib.k8s import helm_chart, namespace
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

__all__ = ('VolSync',)


class VolSync(Component, pulumi_type='kluster:backup:VolSync'):
    """The VolSync operator and its definitions, from the chart's pin, in a namespace of their own.

    `mover` is the image every restic mover runs in. `after` is what the
    operator is installed behind. It is stated on the children rather than
    left to the component's own `depends_on`, which Pulumi does not push down
    to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        mover: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(f'{name}-namespace', name=conventions.VOLSYNC_NAMESPACE, opts=behind)
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.metadata.name,
            # The chart's value for the whole reference, which it hands the
            # controller as the restic mover's image.
            values={'restic': {'image': str(mover)}},
            opts=behind,
        )

        self.register_outputs({})
