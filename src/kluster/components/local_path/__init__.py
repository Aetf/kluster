"""local-path-provisioner: a StorageClass that is a directory on the node a pod is scheduled to, and a class per node volume.

-   **`local-path` hands out directories of the node's own disk**, under
    `conventions.LOCAL_PATH_ROOT`, a Talos user volume on every node
    (declarative/physical.md §2). A claim of it binds on the node its first
    consumer is scheduled to and reclaims `Delete` (cluster/storage.md §3.3),
    with no backup to undo it, since a backed claim is of `local`
    (storage.md §2).
-   **Each row of `conventions.NODE_VOLUMES` gets a class of its own**,
    `conventions.node_volume_class(row)`, whose pool is the row's mount and
    whose topology admits only the node carrying the volume (storage.md §6).
    It reclaims `Retain` (storage.md §3.3) and names each claim's directory by
    the claim (`NODE_VOLUME_PATH_PATTERN`).
-   **A volume's root is root's, closed when it is made, and given to the
    group of the pod that mounts it** (storage.md §2): the helper's setup
    script makes it `0700`, and every class hands out `local` volumes
    (`VOLUME_TYPE_ANNOTATION`), since the kubelet does nothing with a pod's
    `fsGroup` on a `hostPath` volume.
-   **It is declared as resources, after the release's own manifest at the
    pinned version** (declarative/cluster-infra.md §1, item 8). The
    provisioner's configuration, the helper pod's template and the helper's
    two scripts are files beside this module, rendered into the one ConfigMap
    the provisioner reads.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib import templates
from kluster.lib.k8s import LooserLevel, PodSecurity, immutable_config_map, namespace
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'NODE_VOLUME_PATH_PATTERN',
    'PROVISIONER',
    'PROVISIONER_NAME',
    'VOLUME_TYPE_ANNOTATION',
    'LocalPathProvisioner',
    'pools',
)

#: The name of the provisioner's Deployment, its account and its permissions.
PROVISIONER_NAME = 'local-path-provisioner'

#: The provisioner's name, which a StorageClass names to be served by it: the
#: release's default, since nothing sets another.
PROVISIONER = 'rancher.io/local-path'

#: The annotation a class names the type of volume it hands out by, `local` or
#: `hostPath`; an annotation and not a parameter at the pinned v0.0.37
#: (`README.md`, "Storage classes").
VOLUME_TYPE_ANNOTATION = 'defaultVolumeType'

#: The directory of a node volume's claim inside its pool, a Go template over
#: the claim (`README.md` at v0.0.37, "Storage classes"): its namespace and its
#: name, so that a claim made again under the same name finds its directory
#: (storage.md §6).
NODE_VOLUME_PATH_PATTERN = '{{ .PVC.Namespace }}/{{ .PVC.Name }}/'

#: Where the provisioner's health server listens, which its probes ask.
HEALTH_PORT = 8080

_LABELS = {'app': PROVISIONER_NAME}


def pools() -> dict[str, str]:
    """Each class the provisioner serves, with its pool: `local-path` at the user volume, and a node volume's at its mount.

    The configuration states each pool for every node rather than for the
    volume's, which would name a Kubernetes node (storage.md §6).
    """
    return {
        conventions.SC_LOCAL_PATH: conventions.LOCAL_PATH_ROOT,
        **{
            conventions.node_volume_class(row): conventions.node_volume_mount(row)
            for row in sorted(conventions.NODE_VOLUMES)
        },
    }


def _carrying(row: str) -> k8s.core.v1.TopologySelectorTermArgs:
    """The topology of the node volume `row`'s class: the node its machine configuration labels with the row.

    What it does to a consumer, and why it is the node label
    (`conventions.NODE_VOLUME_LABEL`) and not the hostname, is storage.md §6.
    The scheduler alone honors it, for a claim that waits for its first
    consumer (`checkVolumeProvisions` in kube-scheduler's
    `pkg/scheduler/framework/plugins/volumebinding/binder.go`, through
    `MatchTopologySelectorTerms`). The provisioner reads only the node the
    scheduler selected (`provisioner.go` at v0.0.37, `opts.SelectedNode`),
    whose `kubernetes.io/hostname` it writes into the volume's node affinity.
    """
    return k8s.core.v1.TopologySelectorTermArgs(
        match_label_expressions=[
            k8s.core.v1.TopologySelectorLabelRequirementArgs(key=conventions.NODE_VOLUME_LABEL, values=[row])
        ]
    )


class LocalPathProvisioner(Component, pulumi_type='kluster:local_path:LocalPathProvisioner'):
    """The provisioner, its permissions and configuration, and the StorageClasses it serves.

    `after` is what the provisioner is installed behind. It is stated on the
    children rather than left to the component's own `depends_on`, which
    Pulumi does not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        provisioner_image: ImagePin,
        helper_image: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.LOCAL_PATH_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason='the helper pods mount the host path they provision, which `baseline` refuses',
            ),
            opts=behind,
        )
        named = k8s.meta.v1.ObjectMetaArgs(name=PROVISIONER_NAME, namespace=self.namespace.metadata.name)

        self.service_account = k8s.core.v1.ServiceAccount(name, metadata=named, opts=behind)
        subject = k8s.rbac.v1.SubjectArgs(
            kind='ServiceAccount', name=self.service_account.metadata.name, namespace=self.namespace.metadata.name
        )
        # The helper pods, which the provisioner creates in its own namespace
        # and nowhere else.
        role = k8s.rbac.v1.Role(
            name,
            metadata=named,
            rules=[
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''],
                    resources=['pods'],
                    verbs=['get', 'list', 'watch', 'create', 'patch', 'update', 'delete'],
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
        cluster_role = k8s.rbac.v1.ClusterRole(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=PROVISIONER_NAME),
            rules=[
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''],
                    resources=['nodes', 'persistentvolumeclaims', 'configmaps', 'pods', 'pods/log'],
                    verbs=['get', 'list', 'watch'],
                ),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=[''],
                    resources=['persistentvolumes'],
                    verbs=['get', 'list', 'watch', 'create', 'patch', 'update', 'delete'],
                ),
                k8s.rbac.v1.PolicyRuleArgs(api_groups=[''], resources=['events'], verbs=['create', 'patch']),
                k8s.rbac.v1.PolicyRuleArgs(
                    api_groups=['storage.k8s.io'], resources=['storageclasses'], verbs=['get', 'list', 'watch']
                ),
            ],
            opts=behind,
        )
        cluster_role_binding = k8s.rbac.v1.ClusterRoleBinding(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=PROVISIONER_NAME),
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io', kind='ClusterRole', name=cluster_role.metadata.name
            ),
            subjects=[subject],
            opts=behind,
        )

        self.storage_class = k8s.storage.v1.StorageClass(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=conventions.SC_LOCAL_PATH,
                annotations={VOLUME_TYPE_ANNOTATION: 'local'},
            ),
            provisioner=PROVISIONER,
            reclaim_policy='Delete',
            volume_binding_mode='WaitForFirstConsumer',
            opts=behind,
        )
        self.node_volume_classes = {
            row: k8s.storage.v1.StorageClass(
                f'{name}-{row}',
                metadata=k8s.meta.v1.ObjectMetaArgs(
                    name=conventions.node_volume_class(row), annotations={VOLUME_TYPE_ANNOTATION: 'local'}
                ),
                provisioner=PROVISIONER,
                parameters={'pathPattern': NODE_VOLUME_PATH_PATTERN},
                reclaim_policy='Retain',
                volume_binding_mode='WaitForFirstConsumer',
                allowed_topologies=[_carrying(row)],
                opts=behind,
            )
            for row in sorted(conventions.NODE_VOLUMES)
        }

        # Read by name, through the API, once at start, so it is immutable and
        # the Deployment names it (style/pulumi.md, "Resources and their
        # contents").
        self.config = immutable_config_map(
            name,
            namespace=self.namespace.metadata.name,
            data=dict(
                templates.render_tree(
                    __name__,
                    'templates',
                    pools=pools(),
                    image=str(helper_image),
                )
            ),
            opts=behind,
        )

        # Behind both bindings as well as the account and ConfigMap it names:
        # the provisioner needs its permissions from its first API call, which
        # the API server refuses until the bindings exist.
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=named,
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=_LABELS),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=_LABELS),
                    spec=k8s.core.v1.PodSpecArgs(
                        service_account_name=self.service_account.metadata.name,
                        containers=[self._container(provisioner_image)],
                    ),
                ),
            ),
            opts=self.child_opts(depends_on=[*after, role_binding, cluster_role_binding]),
        )

        self.register_outputs({})

    def _container(self, image: ImagePin) -> k8s.core.v1.ContainerArgs:
        """The provisioner's container, which reads its ConfigMap by name."""
        health = k8s.core.v1.HTTPGetActionArgs(path='/health', port='health')
        return k8s.core.v1.ContainerArgs(
            name=PROVISIONER_NAME,
            image=str(image),
            image_pull_policy='IfNotPresent',
            command=[
                'local-path-provisioner',
                '--debug',
                'start',
                '--configmap-name',
                self.config.metadata.name,
            ],
            ports=[k8s.core.v1.ContainerPortArgs(name='health', container_port=HEALTH_PORT, protocol='TCP')],
            startup_probe=k8s.core.v1.ProbeArgs(
                http_get=health, initial_delay_seconds=5, period_seconds=5, failure_threshold=12
            ),
            liveness_probe=k8s.core.v1.ProbeArgs(http_get=health, initial_delay_seconds=10, period_seconds=10),
            readiness_probe=k8s.core.v1.ProbeArgs(
                http_get=k8s.core.v1.HTTPGetActionArgs(path='/ready', port='health'),
                initial_delay_seconds=5,
                period_seconds=5,
            ),
            env=[
                k8s.core.v1.EnvVarArgs(
                    name='POD_NAMESPACE',
                    value_from=k8s.core.v1.EnvVarSourceArgs(
                        field_ref=k8s.core.v1.ObjectFieldSelectorArgs(field_path='metadata.namespace')
                    ),
                ),
                # The account the helper pods run under: the provisioner's
                # own, read off the pod rather than spelled twice.
                k8s.core.v1.EnvVarArgs(
                    name='SERVICE_ACCOUNT_NAME',
                    value_from=k8s.core.v1.EnvVarSourceArgs(
                        field_ref=k8s.core.v1.ObjectFieldSelectorArgs(field_path='spec.serviceAccountName')
                    ),
                ),
                k8s.core.v1.EnvVarArgs(name='HEALTH_PORT', value=str(HEALTH_PORT)),
            ],
        )
