"""Volume snapshots: the `snapshot.storage.k8s.io` kinds, and the controller that makes a `VolumeSnapshot` ready.

**The definitions** are VolSync's need as much as the controller's:
VolSync's manager watches `VolumeSnapshot` objects whatever a source's
`copyMethod`, and its caches never sync on a cluster that does not serve the
kind, so it cannot start without them (docs/cluster/storage.md §3.1).
They come from external-snapshotter, which publishes them only in its source
tree, so the stack program fetches them through a `versions:source-<name>` pin
(`kluster.lib.source_files`) and hands them here as text. Installed ahead of
VolSync (declarative/cluster-infra.md §1, item 5).

**The controller** is the cluster-wide half of a CSI snapshot. A
`VolumeSnapshot` stays unready until it binds the snapshot to a
`VolumeSnapshotContent` that a driver's own `csi-snapshotter` has cut, and a
claim made from a snapshot waits on it too. It is the same release as the
definitions: its image is a `versions:image-<name>` pin whose tag is the
source pin's. It takes no snapshot on its own; it acts on a `VolumeSnapshot`
that names a class of a driver with snapshots.

It is declared as resources rather than applied from the release's
`deploy/kubernetes/snapshot-controller/` files, after those files at the
pinned tag: they install into `kube-system`, which Talos exempts from Pod
Security, and run an image by tag, so the account, its permissions and the
Deployment are read more clearly here than fetched and rewritten (rfc-007 §8).
Its namespace is its own, at `restricted`: the controller touches no host
(cluster-infra.md §0).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Cpu,
    Estimate,
    Memory,
    Resources,
    namespace,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('SnapshotController', 'SnapshotDefinitions')

#: The name of the controller's Deployment and its account, the release's
#: own, which its permissions take as well.
_NAME = 'snapshot-controller'

#: The user the controller runs as: the image runs as root unless told
#: otherwise, and its one static binary reads nothing and writes nothing.
_USER = 65534

#: The volume group snapshot, which the controller runs by default and turns
#: off for a run where its kinds are not served, after waiting for them. The
#: definitions' pin serves none of them, so the gate is off from the start,
#: and the account holds no permission on them. The controller exits at its
#: start on a gate it does not know and on one set against a default it is
#: locked to, so a release that renames the gate, locks it or removes it
#: stops the controller until this changes with it, which a bump re-reads.
_FEATURE_GATES = 'CSIVolumeGroupSnapshot=false'

#: The controller's resources. A controller of objects that change at a
#: snapshot's pace, which caches every claim and volume of the cluster, and
#: nothing larger.
_RESOURCES = Resources(
    Memory(request=16, limit=128),
    Cpu(request=10, limit=100),
    Estimate(
        'no reading on this cluster. On a scratch node in the shape of the worker, on 2026-12-13, its working '
        'set was 11.1 MiB once two claims had been made and two snapshots made and removed, which the request '
        'covers. The start was not read; its bound, the 100 MiB binary beside a heap no larger than that '
        'working set, is under nine tenths of the limit, which leaves room above it for caches of every claim '
        'and volume the cluster holds, which that node did not. No probe watches the container, so nothing '
        'kills a start its CPU limit slows. No CPU rate was read: it acts on events and on a resync every '
        '15 minutes'
    ),
)

_LABELS = {'app.kubernetes.io/name': _NAME}


class SnapshotDefinitions(Component, pulumi_type='kluster:backup:SnapshotDefinitions'):
    """The definitions, applied as upstream wrote them.

    `definitions` is the text of each file the pin names, one or more YAML
    documents each, applied as one stream. `after` is what they are applied
    behind, stated on the child as VolSync states its own.
    """

    def __init__(
        self,
        name: str,
        *,
        definitions: Sequence[str],
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.definitions = k8s.yaml.v2.ConfigGroup(
            name, yaml='\n---\n'.join(definitions), opts=self.child_opts(depends_on=list(after))
        )

        self.register_outputs({})


class SnapshotController(Component, pulumi_type='kluster:backup:SnapshotController'):
    """The snapshot controller, one replica under leader election, its account and its permissions, in a namespace of its own.

    `image` is the controller's, at the definitions' release. `after` is what
    it is installed behind, the definitions among it: the controller exits at
    its start when the kinds are not served. It is stated on the children
    rather than left to the component's own `depends_on`, which Pulumi does
    not push down to a component's children.

    One replica, placed by the scheduler on either architecture
    (`kluster.lib.k8s.UNCONSTRAINED`): nothing about it ties it to a node. Leader
    election holds it to one active controller all the same, through a
    rollout, when the new pod starts before the old one stops: the new one
    waits for the lease in the controller's namespace.
    """

    def __init__(
        self,
        name: str,
        *,
        image: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(f'{name}-namespace', name=conventions.SNAPSHOT_CONTROLLER_NAMESPACE, opts=behind)
        named = k8s.meta.v1.ObjectMetaArgs(name=_NAME, namespace=self.namespace.metadata.name)

        self.service_account = k8s.core.v1.ServiceAccount(name, metadata=named, opts=behind)
        subject = k8s.rbac.v1.SubjectArgs(
            kind='ServiceAccount', name=self.service_account.metadata.name, namespace=self.namespace.metadata.name
        )
        # The lease leader election holds, in the controller's own namespace,
        # where it takes it when no namespace is named.
        role = k8s.rbac.v1.Role(
            name,
            metadata=named,
            rules=[
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=['coordination.k8s.io'],
                    resources=['leases'],
                    verbs=['get', 'watch', 'list', 'delete', 'update', 'create'],
                )
            ],
            opts=behind,
        )
        role_binding = k8s.rbac.v1.RoleBinding(
            name,
            metadata=named,
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io', kind='Role', name=role.metadata.name
            ),
            subjects=[subject],
            opts=behind,
        )
        # The release's rules for the volume snapshot kinds and the claims and
        # volumes they are cut from, and none for the volume group snapshot
        # kinds, which its gate leaves alone (`_FEATURE_GATES`).
        snapshots = 'snapshot.storage.k8s.io'
        cluster_role = k8s.rbac.v1.ClusterRole(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_NAME),
            rules=[
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''], resources=['persistentvolumes'], verbs=['get', 'list', 'watch']
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''], resources=['persistentvolumeclaims'], verbs=['get', 'list', 'watch', 'update']
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''], resources=['events'], verbs=['list', 'watch', 'create', 'update', 'patch']
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[snapshots], resources=['volumesnapshotclasses'], verbs=['get', 'list', 'watch']
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[snapshots],
                    resources=['volumesnapshotcontents'],
                    verbs=['create', 'get', 'list', 'watch', 'update', 'delete', 'patch'],
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[snapshots], resources=['volumesnapshotcontents/status'], verbs=['patch']
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[snapshots],
                    resources=['volumesnapshots'],
                    verbs=['create', 'get', 'list', 'watch', 'update', 'patch', 'delete'],
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[snapshots], resources=['volumesnapshots/status'], verbs=['update', 'patch']
                ),
            ],
            opts=behind,
        )
        cluster_role_binding = k8s.rbac.v1.ClusterRoleBinding(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_NAME),
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io', kind='ClusterRole', name=cluster_role.metadata.name
            ),
            subjects=[subject],
            opts=behind,
        )

        # Behind both bindings as well as the account it names: the controller
        # lists the snapshot kinds at its start and exits when it cannot.
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=named,
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=_LABELS),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=_LABELS),
                    spec=k8s.core.v1.PodSpecArgs(
                        **UNCONSTRAINED.pod_fields(),
                        service_account_name=self.service_account.metadata.name,
                        security_context=restricted_pod(_USER),
                        containers=[
                            k8s.core.v1.ContainerArgs(
                                name=_NAME,
                                image=str(image),
                                image_pull_policy='IfNotPresent',
                                args=['--leader-election=true', f'--feature-gates={_FEATURE_GATES}'],
                                security_context=restricted_container(),
                                resources=_RESOURCES.requirements(),
                            )
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(depends_on=[*after, role_binding, cluster_role_binding]),
        )

        self.register_outputs({})
