"""VolSync: the operator that backs up a claim with restic into the backup bucket, and restores it from there.

The component holds no secret: a `claim` under a retention class declares
its own `ReplicationSource` and `ReplicationDestination`, and the restic
repository's password and the namespace's writer key arrive with them
(`kluster.components.apps.storage`, rfc-007 §8).
Installed after cert-manager, with the database operator, and behind the
volume snapshot definitions its controller watches
(`kluster.components.backup.snapshots`; declarative/cluster-infra.md §1,
item 5).

Its namespace is `restricted`: the chart's security contexts meet it, and the
movers that touch a volume run in the namespace of the PVC they back up or
restore, not here (cluster-infra.md §0).

**Its restic movers run the mover pin**, `versions:image-volsync-mover`,
rather than the chart's default of its own release by tag. So a mover is an
image by digest, as every other image here is, and the backup-sizes reader's
tripwire (`tests/test_backup_sizes.py`) runs the script the movers run. A
test holds the pin's tag to the chart's version, the release the controller
expects its movers at.

**Every mover runs at the held priority**, a backup's and a restore's alike,
because what it mounts, or the pod it restores beside, keeps it to one node
(`kluster.lib.k8s.Constraints`). VolSync has no field for a mover's class, so
an admission policy sets it on the Job VolSync makes for each
(`_mover_priority`).
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib.k8s import Cpu, Measured, Memory, NodeClass, Resources, Start, helm_chart, namespace
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

__all__ = ('VolSync',)

#: The controller's resources. A mover's are its claim's to state
#: (`kluster.components.apps.storage`).
_RESOURCES = Resources(
    Memory(request=32, limit=1024),
    Cpu(request=10, limit=1000),
    Measured(
        working_set=97.3,
        memory_limit=1024,
        cpu=0.0050,
        cpu_limit=1000,
        throttled=0,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window='2026-12-24 14:10Z to 2026-12-25 14:10Z',
        source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
        start=Start.bounded(
            binary=80.3,
            heap=19.4,
            cpu_limit=1000,
            seconds=11,
            nodes=(NodeClass.WORKER,),
            window=55,
            source='the start on the worker at 2026-12-25 09:17Z',
        ),
        note=(
            'its own memory had a median of 24.9 MiB and a peak of 32.2 MiB, and its CPU rate a 99th percentile of '
            '0.0046 cores, each the highest of its pods, which the requests are, rounded up. Its pod is held to no '
            'node class, and the reading covers the worker alone. On a control plane its CPU is unread, and its limit '
            "stands at two hundred times the worker's peak"
        ),
    ),
)


# -- A mover's class: a layer over an upstream gap -----------------------------
#
# The layer `_mover_priority` describes. Removing it deletes:
#
# -   this section, from here to `VolSync`;
# -   the imports only it uses: `json`, `pulumi_kubernetes`;
# -   in `VolSync`, the call to `_mover_priority`, and the docstring's clause on
#     the class of its movers and its sentence on the policy;
# -   in `kluster.stacks.k8s_base`, `held` in the `after` of `VolSync`, with
#     the comment's sentence on it;
# -   the module docstring's sentence on the policy;
# -   in the `Constraints` docstring of `kluster.lib.k8s`, the clause that
#     names the policy, which then names the field;
# -   the sentences on the policy in declarative/cluster-infra.md §1, items 5
#     and 11;
# -   in cluster/storage.md §3.1, the layer's entry, the count "Four layers"
#     with the two sentences that number them ("the first three", "the first
#     two and the last"), and what the section leaves unproven of the class;
# -   the last sentence of operations.md §12.2, reading 3, on a mover that met
#     a policy that did not apply;
# -   the section on a mover's class in `tests/test_operators.py`, its tripwire
#     included, and the module docstring's sentence on it;
# -   in `tests/test_volsync_layers.py`, the layer's entry and the module
#     docstring's clause "all of them but one";
# -   the layer's entry in the comment on `VOLSYNC_READ` in
#     `kluster.components.apps.storage`.

#: The mutating admission policy that sets a mover's class, and its binding.
_MOVER_PRIORITY_POLICY = 'volsync-mover-priority'

#: The label VolSync puts on everything it makes
#: (`internal/controller/utils/labels.go`). The one kind of Job it makes is a
#: mover's.
_MADE_BY_VOLSYNC = {'app.kubernetes.io/created-by': 'volsync'}


def _mover_priority(resource_name: str, *, opts: pulumi.ResourceOptions) -> None:
    """The policy that puts every mover at the held priority, and its binding.

    **A layer over an upstream gap, removed whole.** Neither
    `ReplicationSource` nor `ReplicationDestination` has a field for a mover's
    priority class, and VolSync writes none (`MoverConfig` in its
    `api/v1alpha1/common_types.go`, v0.16.0 and v0.17.0). The layer is removed
    once `MoverConfig` gains one, which `_restic` and `_restore` of
    `kluster.components.apps.storage` then set from
    `conventions.HELD_PRIORITY_CLASS`; the list above the layer is what the
    removal deletes. The definitions are bundled with the program, and a test
    reads them and goes red once either takes such a field. What the layer
    leans on in VolSync's source, the label and what VolSync writes of a Job,
    `tests/test_volsync_layers.py` names under the chart's pin.

    The policy matches the creation of a Job that carries VolSync's label, in
    every namespace, since a mover runs in its claim's, and applies the class
    onto its pod template. It is on the Job and not on the pod, whose number
    the API server has already resolved from its class when a policy runs.

    **A failure of the policy never stops a mover**, a backup's or a
    restore's:

    -   **It fails open** (`failurePolicy: Ignore`). A Job the policy cannot
        evaluate is admitted as VolSync wrote it, and so is one made before
        the API server has taken the policy in; the mover runs at 0, as it
        would without the layer. The one refusal `Ignore` does not cover is a
        503 while an API server that has just started has not read its own
        schemas (`dispatchInvocations` in the API server's
        `admission/plugin/policy/mutating/dispatcher.go`, v1.36.3), and
        VolSync makes the Job again.
    -   **It matches `CREATE` alone.** A Job's template cannot change, so an
        update the policy mutated would be refused as immutable, and VolSync
        deletes a Job whose update is refused so
        (`internal/controller/utils/reconcile.go`), which would end a mover
        that runs. VolSync's own updates carry the class back, since it sets
        the fields of the pod it knows one by one and this is none of them.
    -   **It is behind the `PriorityClass`**, which `opts` holds, and so is
        deleted ahead of it. A Job that names a class the API server does not
        hold is admitted, and its pods are refused.
    """
    a = k8s.admissionregistration.v1
    held = json.dumps(conventions.HELD_PRIORITY_CLASS)
    policy = a.MutatingAdmissionPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=_MOVER_PRIORITY_POLICY),
        spec=a.MutatingAdmissionPolicySpecArgs(
            failure_policy='Ignore',
            match_constraints=a.MatchResourcesArgs(
                object_selector=k8s.meta.v1.LabelSelectorArgs(match_labels=_MADE_BY_VOLSYNC),
                resource_rules=[
                    a.NamedRuleWithOperationsArgs(
                        api_groups=['batch'], api_versions=['v1'], operations=['CREATE'], resources=['jobs']
                    )
                ],
            ),
            mutations=[
                a.MutationArgs(
                    patch_type='ApplyConfiguration',
                    apply_configuration=a.ApplyConfigurationArgs(
                        expression='Object{spec: Object.spec{template: Object.spec.template{'
                        f'spec: Object.spec.template.spec{{priorityClassName: {held}}}}}}}}}'
                    ),
                )
            ],
            reinvocation_policy='Never',
        ),
        opts=opts,
    )
    _ = a.MutatingAdmissionPolicyBinding(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=_MOVER_PRIORITY_POLICY),
        spec=a.MutatingAdmissionPolicyBindingSpecArgs(policy_name=_MOVER_PRIORITY_POLICY),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[policy])),
    )


class VolSync(Component, pulumi_type='kluster:backup:VolSync'):
    """The VolSync operator and its definitions, from the chart's pin, in a namespace of their own, and the class of its movers.

    `mover` is the image every restic mover runs in. `after` is what the
    operator is installed behind, the held `PriorityClass` among it, which the
    policy names (`_mover_priority`). It is stated on the children rather than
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
            values={'restic': {'image': str(mover)}, 'resources': _RESOURCES.rendered()},
            opts=behind,
        )
        _mover_priority(f'{name}-mover-priority', opts=behind)

        self.register_outputs({})
