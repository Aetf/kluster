"""The GPU canary: a CronJob whose pod requests the GPU as a workload's does and opens a render node.

**What it stands watch over is the GPU a pod that starts would get.** A
running pod keeps the device it was handed, so a node that stops offering the
GPU, the plugin's pod running all the while, harms nothing until a pod that
requests it starts: that pod stays Pending, and nothing else changes. So the
check is a pod that starts. Its run requests the GPU through the namespace's
request (`kluster.components.gpu.gpu_request`) and is held as a pod that
requests it is (`kluster.components.apps.GPU_HOLD`), so it takes the path a
workload's pod takes, from the offer to the device in the container, through
the mechanism itself, and names neither the resource nor the node. It passes
when some `/dev/dri/renderD*` is a character device that it opens for reading
as its non-root user (`templates/gpu-canary.sh`).

Each way the path breaks reaches the scheduled-job family's rules over
`GPU_CANARY`, declared beside the CronJob, both `actionable`: a GPU nobody
offers leaves the run Pending until its deadline cuts it off, a device that
is not handed to the container leaves it waiting to start, and a render node
missing from the container, or one the user may not open, makes it exit
non-zero. Each of these fails the run, and a canary that stops running goes
stale.

**It is declared by the `apps` program**, once, when a component the program
wires uses the GPU (`kluster.components.gpu.uses_gpu`), and not otherwise:
before a consumer is wired, a GPU nobody can be handed harms nobody, and the
alert would fire for nothing.

Its namespace is `restricted`, and its pod runs as `CANARY_USER`, a number,
in the pinned busybox image, the smallest image here that carries a shell.
Nothing here calls the Kubernetes API.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps import GPU_HOLD
from kluster.components.gpu import GpuRequest, gpu_request
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Playbook
from kluster.conventions.schedule import ScheduledJob
from kluster.lib import templates
from kluster.lib.k8s import ApplicationNamespace, application_namespace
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
#: wrong**: its image's pull on a node that does not hold it yet, and a
#: restart of the plugin's pod, after which the GPU is offered again. A run
#: the controller cannot start within a minute of its time is skipped rather
#: than run late, so the next run is its retry; both fit the period's slack.
GPU_CANARY = ScheduledJob(
    alert='GpuCanary',
    namespace=CANARY_NAMESPACE,
    cronjob='gpu-canary',
    period=dt.timedelta(minutes=10),
    deadline=dt.timedelta(minutes=3),
    starting_deadline=dt.timedelta(minutes=1),
    playbook=Playbook('docs/operations.md', '11.1'),
)

#: The cron line, written from the period, so the two cannot disagree.
_SCHEDULE = f'*/{int(GPU_CANARY.period.total_seconds() // 60)} * * * *'

#: The canary's labels, and its run's file in its ConfigMap.
_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': GPU_CANARY.cronjob}
_SCRIPT = 'gpu-canary.sh'
_DIRECTORY = '/canary'

#: Who the canary runs as, user and group, by number: busybox's `nobody`,
#: which owns no render node, so the node's mode for other users decides
#: whether the run opens it.
CANARY_USER = 65534


def _job(image: ImagePin, gpu: GpuRequest) -> k8s.batch.v1.JobTemplateSpecArgs:
    container = k8s.core.v1.ContainerArgs(
        name='canary',
        image=str(image),
        command=['sh', f'{_DIRECTORY}/{_SCRIPT}'],
        resources=gpu.resources(
            requests={'cpu': '5m', 'memory': '8Mi'},
            limits={'cpu': '50m', 'memory': '16Mi'},
        ),
        security_context=k8s.core.v1.SecurityContextArgs(
            allow_privilege_escalation=False,
            read_only_root_filesystem=True,
            capabilities=k8s.core.v1.CapabilitiesArgs(drop=['ALL']),
        ),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='run', mount_path=_DIRECTORY, read_only=True)],
    )
    return k8s.batch.v1.JobTemplateSpecArgs(
        spec=k8s.batch.v1.JobSpecArgs(
            active_deadline_seconds=int(GPU_CANARY.deadline.total_seconds()),
            # A run is one open: a retry is the next run.
            backoff_limit=0,
            template=k8s.core.v1.PodTemplateSpecArgs(
                metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_LABELS)),
                spec=k8s.core.v1.PodSpecArgs(
                    restart_policy='Never',
                    automount_service_account_token=False,
                    enable_service_links=False,
                    **GPU_HOLD.pod_fields(),
                    **gpu.pod_fields(),
                    security_context=k8s.core.v1.PodSecurityContextArgs(
                        run_as_non_root=True,
                        run_as_user=CANARY_USER,
                        run_as_group=CANARY_USER,
                        seccomp_profile=k8s.core.v1.SeccompProfileArgs(type='RuntimeDefault'),
                    ),
                    containers=[container],
                    volumes=[
                        k8s.core.v1.VolumeArgs(
                            name='run',
                            config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=GPU_CANARY.cronjob),
                        )
                    ],
                ),
            ),
        )
    )


class GpuCanary(Component, pulumi_type='kluster:gpu:GpuCanary'):
    """The canary's namespace, its request of the GPU, its run, its CronJob and the rules over it.

    `image` is the pin of the image its run is a script in. The Kubernetes
    provider arrives in `opts`.
    """

    namespace: ApplicationNamespace
    gpu: GpuRequest
    run: k8s.core.v1.ConfigMap
    cronjob: k8s.batch.v1.CronJob
    rules: k8s.apiextensions.CustomResource

    def __init__(self, name: str, *, image: ImagePin, opts: pulumi.ResourceOptions | None = None) -> None:
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=CANARY_NAMESPACE, opts=self.child_opts())
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name

        self.gpu = gpu_request(f'{name}-gpu', namespace=namespace, opts=self.child_opts())
        self.run = k8s.core.v1.ConfigMap(
            f'{name}-run',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GPU_CANARY.cronjob, namespace=namespace),
            data={_SCRIPT: templates.load('kluster.components.gpu', f'templates/{_SCRIPT}')},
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
                job_template=_job(image, self.gpu),
            ),
            opts=self.child_opts(depends_on=[self.run]),
        )
        self.rules = operator_object(
            f'{name}-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=GPU_CANARY.cronjob, namespace=namespace),
            spec={'groups': [rule_group_spec(RuleGroup(GPU_CANARY.cronjob, scheduled_job_rules(GPU_CANARY)))]},
            opts=self.child_opts(),
        )

        self.register_outputs({})
