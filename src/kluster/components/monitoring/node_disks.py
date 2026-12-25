"""The nodes' disk check: what its hourly CronJob runs, and what of the log store it reads.

**What it checks** is the one place a disk's failed read or write shows
whatever caused it, the log of the kernel that asked for it. A write that fails
after the program that made it went on is silent to every other alert: the
kernel's disk statistics count no error, and neither does the filesystem of
the volumes. Each node's kernel log is in the log store (`logs`), so an hourly
question to the store covers every node, with no agent, mount or privilege
beside those that send the lines. What counts as a failure, how far back a run
reads and when a silent node is a finding are the program's
(`node_disk_check`).

**It is a row of the scheduled-job family**
(`conventions.schedule.NODE_DISK_CHECK`), whose rules report a failed run and a
stale one, both into operations.md §12.5. A finding is such a failed run, so
the alert names the check, and the run's log names the node.

**The program is rendered into a ConfigMap** beside its settings, and the
`oci-sdk` image runs it with its interpreter alone (framework/ci.md §4). The
pod carries `READER`'s labels, by which the store's policy admits it
(`logs.policy_spec`), and no key: the store asks for none. It speaks to no
Kubernetes API, so it mounts no token.

**A run is retried twice**, since it can cross the uplink to the store, and
one dropped connection is no finding. A finding repeats on the retry, and the
Job fails after its third pod, inside the row's deadline.
"""

from __future__ import annotations

import json
from types import MappingProxyType

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring import logs, memory
from kluster.conventions.schedule import NODE_DISK_CHECK
from kluster.lib import templates
from kluster.lib.k8s import Constraints, restricted_container, restricted_pod
from kluster.lib.versions import ImagePin

__all__ = (
    'PROGRAM_FILE',
    'READER',
    'SETTINGS_FILE',
    'cronjob_spec',
    'files',
)

#: The check's pods, as the log store's policy admits them.
READER = conventions.PolicyPeer(
    NODE_DISK_CHECK.namespace, MappingProxyType({'app.kubernetes.io/name': NODE_DISK_CHECK.cronjob})
)

#: The minute of each hour it runs at, apart from the other hourly jobs.
_MINUTE = 25

#: Where the pod mounts the ConfigMap, and the two files in it.
_PROGRAM_DIR = '/opt/kluster/node-disk-check'
PROGRAM_FILE = 'node_disk_check.py'
SETTINGS_FILE = 'settings.json'
_PROGRAM_MODE = 0o444

#: The user and group it runs as: `nobody`, which owns nothing in the image.
_USER = 65534

#: How many times a Job runs its pod again after one fails.
_BACKOFF_LIMIT = 2


def files() -> dict[str, str]:
    """The ConfigMap's files: the program, and its settings as `node_disk_check.Settings.read` reads them."""
    return {
        PROGRAM_FILE: templates.load('kluster.components.monitoring', PROGRAM_FILE),
        SETTINGS_FILE: json.dumps(
            {
                'store': logs.URL,
                'file': logs.KERNEL_LOG,
                'nodes': conventions.ALL_NODES,
                'playbook': str(NODE_DISK_CHECK.playbook),
            },
            indent=2,
            sort_keys=True,
        ),
    }


def cronjob_spec(
    *, image: ImagePin, program: pulumi.Input[str], constraints: Constraints
) -> k8s.batch.v1.CronJobSpecArgs:
    """The check every hour, its row's period, at its minute, one run at a time, cut off at its row's deadline.

    The pod is placed under `constraints`, and runs the program and its
    settings from the ConfigMap `program`, on a read-only root with no
    capability.
    """
    pod = k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        automount_service_account_token=False,
        **constraints.pod_fields(),
        security_context=restricted_pod(_USER),
        containers=[
            k8s.core.v1.ContainerArgs(
                name='check',
                image=str(image),
                # Isolated: the interpreter reads no environment variable and
                # no user site, and writes no bytecode to the read-only root.
                command=['python', '-I', '-B', f'{_PROGRAM_DIR}/{PROGRAM_FILE}', f'{_PROGRAM_DIR}/{SETTINGS_FILE}'],
                resources=memory.NODE_DISK_CHECK.requirements(),
                security_context=restricted_container(),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='program', mount_path=_PROGRAM_DIR, read_only=True)],
            )
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=program, default_mode=_PROGRAM_MODE),
            )
        ],
    )
    return k8s.batch.v1.CronJobSpecArgs(
        schedule=f'{_MINUTE} * * * *',
        concurrency_policy='Forbid',
        job_template=k8s.batch.v1.JobTemplateSpecArgs(
            spec=k8s.batch.v1.JobSpecArgs(
                backoff_limit=_BACKOFF_LIMIT,
                active_deadline_seconds=int(NODE_DISK_CHECK.deadline.total_seconds()),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(READER.labels)), spec=pod
                ),
            ),
        ),
    )
