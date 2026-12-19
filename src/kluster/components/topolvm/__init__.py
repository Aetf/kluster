"""TopoLVM: claims as logical volumes of their node's thin pool, the cluster's default StorageClass, and the pool each node builds.

A claim of the class `conventions.SC_LOCAL` is a thin logical volume of its
declared size in the thin pool of the node its pod is scheduled to, with an
XFS filesystem of its own, so it can be snapshotted and cloned and cannot
outgrow what it declares. The scheduler places the pod by the room the driver
publishes for each node (storage.md §3.4).

**A node's thin pool is built by the driver's pod on that node** whenever its
partition is blank, adopted where it carries this repository's volume group,
and refused where it carries anything else; a node without its pool keeps its
driver ready and offers no capacity. The partition is the Talos raw volume
`conventions.THIN_POOL_VOLUME`, and the builder a sidecar beside the driver
(`shell/thin-pool.sh`, which states what it writes and when). It starts ahead
of the driver, which waits for its first pass and for nothing it finds, and it
passes again for as long as the pool is not built.

**`lvmd` is embedded in the driver's node pod** (`node.lvmdEmbedded`) rather
than a DaemonSet of its own, since a separate one exits at its start where its
volume group is absent
([`root.go`](https://github.com/topolvm/topolvm/blob/v0.42.1/cmd/lvmd/app/root.go)),
which would hold a node without its pool out of the driver's DaemonSet. The
embedded one makes no such check, and lists no volume group there. A release
that gave it one would make such a node's pod fail, so a bump reads it again.
Both it and the sidecar run the node's own LVM, in the node's namespaces.

**Admission keeps a pool from filling.** The device class provisions no more
than the pool holds (`overprovision-ratio` 1.0): every volume counts at its
declared size, a snapshot and a clone included, and one that does not fit is
refused when it is asked for.

The chart installs no webhook and so needs no certificate, no scheduler
extender, since the driver publishes each node's capacity to the scheduler
itself, and no StorageClass: the classes are this component's resources, and
`conventions` names them. Its namespace is `privileged`, with the reason at
its declaration.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib import templates
from kluster.lib.k8s import Cpu, Estimate, LooserLevel, Memory, PodSecurity, Resources, helm_chart, namespace
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

__all__ = ('DEFAULT_CLASS_ANNOTATION', 'DRIVER', 'TopoLvm', 'chart_values', 'thin_pool_script')

#: The driver's name, which the classes name to be served by it.
DRIVER = 'topolvm.io'

#: The annotation that makes a StorageClass the one a claim naming none gets,
#: and its counterpart for a VolumeSnapshot that names no class.
DEFAULT_CLASS_ANNOTATION = 'storageclass.kubernetes.io/is-default-class'
_DEFAULT_SNAPSHOT_CLASS_ANNOTATION = 'snapshot.storage.kubernetes.io/is-default-class'

_SNAPSHOT_API_VERSION = 'snapshot.storage.k8s.io/v1'
_SNAPSHOT_CLASS = 'VolumeSnapshotClass'

#: The thin pool's volume group, which is what tells a pool of this
#: repository's from any other, and the pool's name in it. Both are on each
#: node's disk: one renamed here refuses every pool that is built, or builds
#: another beside it.
_VOLUME_GROUP = conventions.THIN_POOL_VOLUME
_THIN_POOL = 'pool'

#: The device class of the thin pool in the driver's configuration, which the
#: StorageClasses name it by. The driver writes each node's capacity for it
#: under this name.
_DEVICE_CLASS = conventions.THIN_POOL_VOLUME

#: The partition Talos makes of the raw volume, by the label it gives it.
_PARTITION = f'/dev/disk/by-partlabel/r-{conventions.THIN_POOL_VOLUME}'

#: The directory on the node the driver keeps its socket in, a volume of the
#: pod under the chart's own name for it. The builder's lock is there because
#: every pod of the driver on a node shares it, one being replaced and its
#: successor among them.
_NODE_PLUGIN_DIR = f'/var/lib/kubelet/plugins/{DRIVER}/node'

#: The file the builder leaves in its own container once its first pass ends,
#: which its startup probe looks for.
_FIRST_PASS = '/tmp/first-pass'


def _estimated(memory: Memory, cpu: Cpu) -> Resources:
    """The resources of one of the driver's containers, on the basis they share."""
    return Resources(
        memory,
        cpu,
        Estimate(
            'no reading on this cluster. On a scratch node the pods were read and not their containers: a node '
            "pod's working set was 33.8 MiB with `lvmd` beside it and the controller pod's 55.5 MiB, and each "
            "container's request is its share of its pod's, rounded up. An `lvm` command runs in the memory of the "
            'container that starts it, which is why the driver and the builder are limited well above their '
            'requests. No CPU rate was read: each acts on events and on resyncs minutes apart'
        ),
    )


_NODE_RESOURCES = _estimated(Memory(request=32, limit=192), Cpu(request=10, limit=500))
_REGISTRAR_RESOURCES = _estimated(Memory(request=8, limit=48), Cpu(request=10, limit=50))
#: The liveness probe's sidecar, in the node pod and in the controller's: the
#: chart has one value for both.
_LIVENESS_RESOURCES = _estimated(Memory(request=8, limit=48), Cpu(request=10, limit=50))
_BUILDER_RESOURCES = _estimated(Memory(request=8, limit=128), Cpu(request=10, limit=200))
_CONTROLLER_RESOURCES = _estimated(Memory(request=24, limit=128), Cpu(request=10, limit=200))
_PROVISIONER_RESOURCES = _estimated(Memory(request=16, limit=96), Cpu(request=10, limit=100))
_RESIZER_RESOURCES = _estimated(Memory(request=12, limit=64), Cpu(request=10, limit=100))
_SNAPSHOTTER_RESOURCES = _estimated(Memory(request=12, limit=64), Cpu(request=10, limit=100))


def thin_pool_script() -> str:
    """The builder's program, as its container's shell is handed it."""
    return templates.load(__name__, 'shell/thin-pool.sh')


def _thin_pool_builder(image: ImagePin) -> dict[str, object]:
    """The container that builds the node's thin pool, started ahead of the driver and kept beside it.

    Its startup probe is what the driver's containers wait for. It passes once
    the first pass has ended, whatever the pass found, so a partition that is
    not made or is refused holds back nothing; only a command that hangs does,
    until the probe gives up and the kubelet starts the container again.

    The kubelet substitutes `$(NAME)` for a name in `env`, and writes `$` for
    `$$`, in a container's command, the program included, which has neither.
    """
    environment = {
        'PARTITION': _PARTITION,
        'VOLUME_GROUP': _VOLUME_GROUP,
        'THIN_POOL': _THIN_POOL,
        'LOCK': f'{_NODE_PLUGIN_DIR}/thin-pool.lock',
        'FIRST_PASS': _FIRST_PASS,
        'RETRY_SECONDS': '30',
    }
    return {
        'name': 'thin-pool',
        'image': str(image),
        'restartPolicy': 'Always',
        'command': ['/bin/sh', '-c', thin_pool_script()],
        'env': [{'name': name, 'value': value} for name, value in environment.items()],
        'securityContext': {'privileged': True},
        'resources': _BUILDER_RESOURCES.rendered(),
        'startupProbe': {'exec': {'command': ['test', '-e', _FIRST_PASS]}, 'periodSeconds': 1, 'failureThreshold': 300},
        'volumeMounts': [
            {'name': 'devices-dir', 'mountPath': '/dev'},
            {'name': 'node-plugin-dir', 'mountPath': _NODE_PLUGIN_DIR},
        ],
    }


def chart_values(image: ImagePin) -> Mapping[str, object]:
    """The chart's values, `image` running every container.

    What is off or on here at the chart's own default is stated because the
    component rests on it: no scheduler extender and no webhook, the capacity
    published for the scheduler, the snapshots, and the claims of a deleted
    node cleaned up after it.
    """
    return {
        # Each container's image is this one unless `image.csi` names
        # another. The chart joins the two with a colon.
        'image': {'repository': image.repository, 'reference': f'{image.tag}@{image.digest}'},
        'lvmd': {
            'managed': False,
            'deviceClasses': [
                {
                    'name': _DEVICE_CLASS,
                    'default': True,
                    'type': 'thin',
                    'volume-group': _VOLUME_GROUP,
                    'thin-pool': {'name': _THIN_POOL, 'overprovision-ratio': 1.0},
                    'spare-gb': 0,
                }
            ],
        },
        'node': {
            'lvmdEmbedded': True,
            'nodeSelector': {conventions.THIN_POOL_LABEL: conventions.THIN_POOL_VOLUME},
            'priorityClassName': conventions.NODE_AGENT_PRIORITY_CLASS,
            'initContainers': [_thin_pool_builder(image)],
        },
        # One controller, so its disruption budget would refuse every drain of
        # its node.
        'controller': {
            'replicaCount': 1,
            'podDisruptionBudget': {'enabled': False},
            'storageCapacityTracking': {'enabled': True},
            'nodeFinalize': {'skipped': False},
        },
        'resources': {
            'topolvm_node': _NODE_RESOURCES.rendered(),
            'csi_registrar': _REGISTRAR_RESOURCES.rendered(),
            'liveness_probe': _LIVENESS_RESOURCES.rendered(),
            'topolvm_controller': _CONTROLLER_RESOURCES.rendered(),
            'csi_provisioner': _PROVISIONER_RESOURCES.rendered(),
            'csi_resizer': _RESIZER_RESOURCES.rendered(),
            'csi_snapshotter': _SNAPSHOTTER_RESOURCES.rendered(),
        },
        'snapshot': {'enabled': True},
        'scheduler': {'enabled': False},
        'webhook': {'podMutatingWebhook': {'enabled': False}},
        'priorityClass': {'enabled': False},
        'storageClasses': [],
    }


class TopoLvm(Component, pulumi_type='kluster:topolvm:TopoLvm'):
    """The driver and each node's thin pool, in a namespace of their own, with the classes claims and snapshots name.

    `image` is the one every container of the driver runs. `after` is what
    the driver is installed behind, the snapshot definitions among it, since
    the driver's controller watches those kinds and the snapshot class is one
    of them. It is stated on the children rather than left to the component's
    own `depends_on`, which Pulumi does not push down to a component's
    children.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        image: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.TOPOLVM_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason=(
                    "the node pods are privileged, share the node's process namespace, and mount its `/dev` and the "
                    "kubelet's directories, which `baseline` refuses: they run the node's LVM and mount the volumes"
                ),
            ),
            opts=behind,
        )
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.metadata.name,
            values=chart_values(image),
            opts=behind,
        )

        after_the_chart = self.child_opts(depends_on=[*after, self.chart])
        self.storage_class = self._class(
            name, conventions.SC_LOCAL, binding='WaitForFirstConsumer', default=True, opts=after_the_chart
        )
        # A volume made from another is made on its source's node, so binding
        # it at once needs no pod to choose one.
        self.clone_class = self._class(
            f'{name}-clone', conventions.SC_LOCAL_CLONE, binding='Immediate', default=False, opts=after_the_chart
        )
        # `apiextensions.CustomResource` takes a `spec`, and this kind has its
        # fields beside its metadata, so the object is registered as written.
        self.snapshot_class = pulumi.CustomResource(
            f'kubernetes:{_SNAPSHOT_API_VERSION}:{_SNAPSHOT_CLASS}',
            name,
            {
                'apiVersion': _SNAPSHOT_API_VERSION,
                'kind': _SNAPSHOT_CLASS,
                'metadata': {
                    'name': conventions.SC_LOCAL,
                    'annotations': {_DEFAULT_SNAPSHOT_CLASS_ANNOTATION: 'true'},
                },
                'driver': DRIVER,
                'deletionPolicy': 'Delete',
            },
            opts=after_the_chart,
        )

        self.register_outputs({})

    def _class(
        self, resource_name: str, name: str, *, binding: str, default: bool, opts: pulumi.ResourceOptions
    ) -> k8s.storage.v1.StorageClass:
        """A StorageClass over the thin pools, which differs from the other in when it binds alone.

        `discard` gives the pool back what a file's deletion frees, as it is
        freed; without it a volume holds the most it ever held.
        """
        return k8s.storage.v1.StorageClass(
            resource_name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=name, annotations={DEFAULT_CLASS_ANNOTATION: 'true'} if default else None
            ),
            provisioner=DRIVER,
            parameters={'csi.storage.k8s.io/fstype': 'xfs', f'{DRIVER}/device-class': _DEVICE_CLASS},
            mount_options=['discard'],
            reclaim_policy='Delete',
            volume_binding_mode=binding,
            allow_volume_expansion=True,
            opts=opts,
        )
