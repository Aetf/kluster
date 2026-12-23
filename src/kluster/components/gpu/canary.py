"""The GPU canary: a CronJob whose pod encodes video and multiplies matrices on the GPU, as the workloads that use the GPU do.

**What it stands watch over is whether a pod that starts could do its work on
the GPU.** Two breaks show nowhere else. A running pod keeps the device it was
handed, so a node that stops offering the GPU, the plugin's pod running all
the while, harms nothing until a pod that requests it starts: that pod stays
Pending. And a workload that falls back to its CPU where the GPU does not work
goes on serving, and says little or nothing of it. So the check is a pod that
starts and works. Its run requests the GPU through the namespace's request
(`kluster.components.gpu.gpu_request`) and is held as a pod that requests it
is (`kluster.components.apps.GPU_HOLD`), so it takes the path a workload's pod
takes, from the offer to the device in the container, through the mechanism
itself, and names neither the resource nor the node.

**A run is two containers, each its own request of the GPU, and passes when
both exit 0**:

-   `video` opens a render node, `/dev/dri/renderD*`, for reading as its
    non-root user, and has ffmpeg encode a second of video on it
    (`templates/video.sh`);
-   `compute` has ONNX Runtime multiply two matrices on OpenVINO's `GPU`
    (`templates/compute.py`).

Each fails where the GPU does not do the work, and never does the work on the
CPU instead. **Each runs in the image of a workload it stands for**, since
each image carries a GPU driver of its own, which can break as the GPU can.
`GpuCanary` says what an image must carry.

Each way the path breaks reaches the scheduled-job family's rules over
`GPU_CANARY`, declared beside the CronJob, both `routine`: a GPU nobody
offers leaves the run Pending until its deadline cuts it off, a device that
is not handed to a container leaves it waiting to start, a GPU that hangs
holds the run until the deadline too, and one that is missing from the
container, or that its driver cannot work, makes it exit non-zero. Each of
these fails the run, and a canary that stops running goes stale.

**The `apps` program declares it whether or not a component it wires uses the
GPU**, so a GPU that cannot do its consumers' work is found ahead of them. It
does need a node that offers the GPU: where none does, each run stays Pending
until its deadline, and its alerts stand.

Its namespace is `restricted`, and its pod runs as `CANARY_USER`, a number,
under read-only root filesystems with nothing to write to. Nothing here calls
the Kubernetes API.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps import GPU_HOLD
from kluster.components.gpu import GpuRequest, gpu_request
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Citation
from kluster.conventions.schedule import ScheduledJob
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('CANARY_NAMESPACE', 'CANARY_USER', 'GPU_CANARY', 'GpuCanary')

#: The canary's namespace, which holds its CronJob, its run's ConfigMap and
#: its rules.
CANARY_NAMESPACE = 'gpu-canary'

#: The canary's run.
#:
#: **The period is how long a pod restart may wait for the GPU unannounced.**
#: A pod that requests the GPU and starts while no node offers it waits
#: Pending, and the failed alert fires at most a period and a deadline after
#: the GPU was lost, and the report lag after that. Ten minutes has someone
#: asked to look within a quarter of an hour of a GPU consumer's restart, a
#: rollout or a node's own restart, starting to wait, and costs a pod every
#: ten minutes that holds a share of the GPU for the seconds it runs.
#:
#: **The deadline is how long a run may wait for the GPU with nothing
#: wrong**: a restart of the plugin's pod, after which the GPU is offered
#: again, and the pull of its images on a node that holds neither, the
#: canary's first or a new one. The pull of a new release is no part of it
#: where a workload runs in the image (`GpuCanary`'s `after`). A run the
#: controller cannot start within a minute of its time is skipped rather than
#: run late, so the next run is its retry; both fit the period's slack.
GPU_CANARY = ScheduledJob(
    alert='GpuCanary',
    does='显卡巡检',
    means='无法确认应用还能用显卡，视频转码和照片识别可能会失败。',
    namespace=CANARY_NAMESPACE,
    cronjob='gpu-canary',
    period=dt.timedelta(minutes=10),
    deadline=dt.timedelta(minutes=3),
    starting_deadline=dt.timedelta(minutes=1),
    playbook=Citation('docs/operations.md', '11.1'),
)

#: The cron line, written from the period, so the two cannot disagree.
_SCHEDULE = f'*/{int(GPU_CANARY.period.total_seconds() // 60)} * * * *'

#: The canary's labels, and where its containers find their programs, which
#: its ConfigMap holds.
_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': GPU_CANARY.cronjob}
_VIDEO = 'video.sh'
_COMPUTE = 'compute.py'
_DIRECTORY = '/canary'

#: Who the canary runs as, user and group, by number: `nobody` in a Debian
#: image, which owns no render node, so the node's mode for other users decides
#: whether the run opens it.
CANARY_USER = 65534

#: What each container asks for beside the GPU, and is held to: the limits stop
#: one that runs away until the deadline ends its run.
_RESOURCES = Resources(
    Memory(request=256, limit=1024),
    Cpu(request=100, limit=2000),
    Estimate(
        'no reading covers a run on the GPU, and one is shorter than the two 30-second scrapes a rate needs '
        '(cluster/nodes.md §4.4): the same work on a CPU, a stand-in, took 2.6 seconds of one core and 0.72 GiB '
        'at the most, encoding video. Most of that memory is the software encoder, whose work the card does in a '
        'run: the same video with no encoder took 0.1 GiB, which the request is set over, until the first run on the '
        'card is read'
    ),
)


def _container(
    name: str, image: ImagePin, gpu: GpuRequest, command: Sequence[str], env: Mapping[str, str] | None = None
) -> k8s.core.v1.ContainerArgs:
    return k8s.core.v1.ContainerArgs(
        name=name,
        image=str(image),
        command=command,
        env=[k8s.core.v1.EnvVarArgs(name=variable, value=value) for variable, value in (env or {}).items()],
        resources=gpu.resources(_RESOURCES),
        security_context=restricted_container(),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='run', mount_path=_DIRECTORY, read_only=True)],
    )


def _job(
    video_image: ImagePin, compute_image: ImagePin, gpu: GpuRequest, *, run: pulumi.Input[str]
) -> k8s.batch.v1.JobTemplateSpecArgs:
    """The canary's run: each container works on the GPU `gpu` requests, by its program in the ConfigMap `run`."""
    containers = [
        _container('video', video_image, gpu, ['sh', f'{_DIRECTORY}/{_VIDEO}']),
        _container(
            'compute',
            compute_image,
            gpu,
            ['python', f'{_DIRECTORY}/{_COMPUTE}'],
            # ONNX Runtime reports its use to Microsoft unless this is set
            # before it loads (its `docs/Privacy.md`).
            env={'ORT_DISABLE_TELEMETRY': '1'},
        ),
    ]
    return k8s.batch.v1.JobTemplateSpecArgs(
        spec=k8s.batch.v1.JobSpecArgs(
            active_deadline_seconds=int(GPU_CANARY.deadline.total_seconds()),
            # A run is a few seconds of work: a retry is the next run.
            backoff_limit=0,
            template=k8s.core.v1.PodTemplateSpecArgs(
                metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_LABELS)),
                spec=k8s.core.v1.PodSpecArgs(
                    restart_policy='Never',
                    automount_service_account_token=False,
                    enable_service_links=False,
                    **GPU_HOLD.pod_fields(),
                    **gpu.pod_fields(),
                    security_context=restricted_pod(CANARY_USER),
                    containers=containers,
                    volumes=[
                        k8s.core.v1.VolumeArgs(
                            name='run',
                            config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=run),
                        )
                    ],
                ),
            ),
        )
    )


class GpuCanary(Component, pulumi_type='kluster:gpu:GpuCanary'):
    """The canary's namespace, its request of the GPU, its run, its CronJob and the rules over it.

    `video_image` and `compute_image` are the pins of the images its two
    containers run in, each a workload's that uses the GPU, for the worker's
    architecture. `video_image` carries a POSIX shell, and an `ffmpeg` with the
    encoder `h264_qsv`, the source `testsrc2` and the filter `hwupload`, beside
    the driver they reach the GPU through. `compute_image` carries a `python`
    with `numpy`, `onnx` and ONNX Runtime, whose OpenVINO provider reaches the
    GPU through a driver of the image's own.

    `after` is what the CronJob is written behind: the workloads whose images
    these are, and no other. A release of one moves its workload and the canary
    in one `up`, and the workload's rollout, which the `up` waits for, has
    pulled the image onto the GPU's node by the time a run starts in it. A run
    that pulled it itself could be cut off at its deadline, with nothing wrong
    with the GPU. A rollout that fails holds the canary on the images it had,
    so a workload that runs in neither image, held here, would keep the canary
    off the images in use. While no workload runs in an image, `after` holds
    none for it, and a run pulls each release of it inside its own deadline.

    The Kubernetes provider arrives in `opts`.
    """

    namespace: ApplicationNamespace
    gpu: GpuRequest
    run: k8s.core.v1.ConfigMap
    cronjob: k8s.batch.v1.CronJob
    rules: k8s.apiextensions.CustomResource

    def __init__(
        self,
        name: str,
        *,
        video_image: ImagePin,
        compute_image: ImagePin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=CANARY_NAMESPACE, opts=self.child_opts())
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name

        self.gpu = gpu_request(f'{name}-gpu', namespace=namespace, opts=self.child_opts())
        self.run = immutable_config_map(
            f'{name}-run',
            namespace=namespace,
            data={
                program: templates.load('kluster.components.gpu', f'templates/{program}')
                for program in (_VIDEO, _COMPUTE)
            },
            opts=self.child_opts(),
        )
        starting = GPU_CANARY.starting_deadline
        self.cronjob = k8s.batch.v1.CronJob(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GPU_CANARY.cronjob, namespace=namespace),
            spec=k8s.batch.v1.CronJobSpecArgs(
                schedule=_SCHEDULE,
                concurrency_policy='Forbid',
                starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
                successful_jobs_history_limit=1,
                failed_jobs_history_limit=3,
                job_template=_job(video_image, compute_image, self.gpu, run=self.run.metadata.name),
            ),
            opts=self.child_opts(depends_on=[self.run, *after]),
        )
        self.rules = operator_object(
            f'{name}-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GPU_CANARY.cronjob, namespace=namespace),
            spec={'groups': [rule_group_spec(RuleGroup(GPU_CANARY.cronjob, scheduled_job_rules(GPU_CANARY)))]},
            opts=self.child_opts(),
        )

        self.register_outputs({})
