"""The state table's daily upkeep: the census, the prune of the expired rows and the ceiling, as a CronJob.

-   **A run is `state-backend census --prune-expired --yes --ceiling`**,
    through the function that command calls
    (`kluster.lib.state_backend.table.run`; physical/state-backend.md §2, "Who
    runs it"). Its status is non-zero when the delete passed over a row it
    listed or a value is over the ceiling, and the log names which
    (state-backend.md §7.6).
-   **The program is `table` as it is on disk**, in a ConfigMap beside a
    settings file rendered from
    `kluster.lib.state_backend.state.table_settings`. It imports the standard
    library alone, so the image supplies the interpreter and the Postgres
    client and nothing of this repository (declarative/cluster-infra.md §1,
    item 10).
-   **It reaches the state backend as the role `upkeep`**
    (state-backend.md §2), with the bundle sealed for it
    (`conventions.sealed.STATE_UPKEEP_BUNDLE`, credentials.md §3). The
    Secret's keys are a bundle directory's file names (`kluster.lib.bundle`),
    so the pod mounts it as one.
-   **It is a free pod in a namespace of its own**, which holds the job and
    what it mounts and nothing else (cluster-infra.md §1, item 10).
-   **Its name, period and deadlines are its row of the scheduled-job family**
    (`conventions.schedule.STATE_UPKEEP`), whose rules report a failed run and
    a stale one.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.conventions.schedule import STATE_UPKEEP
from kluster.lib import templates
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Ciphertext,
    immutable_config_map,
    namespace,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.state_backend import state
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'BUNDLE_DIR',
    'CPU',
    'CPU_REQUEST',
    'MEMORY',
    'MEMORY_REQUEST',
    'PROGRAM',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'SETTINGS',
    'SETTINGS_FILE',
    'UPKEEP_USER',
    'StateUpkeep',
    'cronjob_spec',
)

#: The time of day a run is scheduled at, in UTC, the box's clock: clear of
#: its nightly dump (`settings.DUMP_SCHEDULE` and the timer's randomized
#: delay, physical/state-backend.md §5) and of its weekly reboot window
#: (`settings.REBOOT_DAY`, `REBOOT_TIME` and `REBOOT_WINDOW_MINUTES`, §1).
#: A fixed time is what lets an operator keep a `pulumi stack rename` away
#: from a prune (physical/state-backend.md §2).
_HOUR = 6
_MINUTE = 15
_TIME_ZONE = 'Etc/UTC'

#: Where the pod mounts the ConfigMap carrying the program and its settings,
#: and the two files in it.
PROGRAM_DIR = '/opt/kluster/state-upkeep'
PROGRAM_FILE = 'table.py'
SETTINGS_FILE = 'settings.json'

#: Where the pod mounts the client bundle's Secret, a file per key.
BUNDLE_DIR = '/etc/kluster/state-backend'

#: The program, as the ConfigMap carries it: the module the workstation's
#: command imports, as it is on disk.
PROGRAM = templates.load('kluster.lib.state_backend', PROGRAM_FILE)

#: The settings file, as `table.Settings.load` reads it.
SETTINGS = state.table_settings().dumps()

#: The user and group the job runs as: `nobody`, which owns nothing in the
#: image. Root owns the bundle's files and the group reads them, a mode libpq
#: accepts for a key root owns.
UPKEEP_USER = 65534
_BUNDLE_MODE = 0o440
_PROGRAM_MODE = 0o444

#: The pod's memory. The container's working set peaked at 17.9 MiB over the
#: seven days to 2026-11-19: the interpreter, and one `psql` at a time. What
#: the program reads back is a key and a size per row of the state table, so
#: it grows with the table's rows alone. The request is the peak with room
#: above it, and the limit more than three times the peak.
MEMORY_REQUEST = '32Mi'
MEMORY = '64Mi'

#: The pod's CPU. A run is shorter than the metrics' scrape interval, so no
#: rate of it has been read; the most CPU time a scrape saw a run hold is
#: 0.45 s, a lower bound on a run's. What it does is start the interpreter and
#: run a handful of `psql` statements, each over a TLS connection of its own.
#: At the limit, a quarter of a core, ten times that CPU time takes under 20
#: seconds, far inside the run's deadline (`conventions.schedule.STATE_UPKEEP`).
CPU_REQUEST = '50m'
CPU = '250m'


def cronjob_spec(*, image: ImagePin, program: pulumi.Input[str]) -> k8s.batch.v1.CronJobSpecArgs:
    """The upkeep once a day, its row's period, one run at a time, started and cut off by its row's deadlines.

    A failed run is not retried: the next day's takes what it did not
    (physical/state-backend.md §7.6). The pod runs as `UPKEEP_USER` on a
    read-only root, with no capability, and reads the program and its settings
    from the ConfigMap `program`, and the bundle from its Secret.
    """
    return k8s.batch.v1.CronJobSpecArgs(
        schedule=f'{_MINUTE} {_HOUR} * * *',
        time_zone=_TIME_ZONE,
        concurrency_policy='Forbid',
        starting_deadline_seconds=(
            int(STATE_UPKEEP.starting_deadline.total_seconds()) if STATE_UPKEEP.starting_deadline else None
        ),
        job_template=k8s.batch.v1.JobTemplateSpecArgs(
            spec=k8s.batch.v1.JobSpecArgs(
                backoff_limit=0,
                active_deadline_seconds=int(STATE_UPKEEP.deadline.total_seconds()),
                template=k8s.core.v1.PodTemplateSpecArgs(spec=_pod(image, program)),
            ),
        ),
    )


def _pod(image: ImagePin, program: pulumi.Input[str]) -> k8s.core.v1.PodSpecArgs:
    return k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        # It speaks to Postgres alone, and never to Kubernetes.
        automount_service_account_token=False,
        **UNCONSTRAINED.pod_fields(),
        security_context=restricted_pod(UPKEEP_USER, fs_group=UPKEEP_USER),
        containers=[
            k8s.core.v1.ContainerArgs(
                name='upkeep',
                image=str(image),
                # Isolated: the interpreter reads no environment variable and
                # no user site, and writes no bytecode to the read-only root.
                command=[
                    'python',
                    '-I',
                    '-B',
                    f'{PROGRAM_DIR}/{PROGRAM_FILE}',
                    f'{PROGRAM_DIR}/{SETTINGS_FILE}',
                    BUNDLE_DIR,
                ],
                resources=k8s.core.v1.ResourceRequirementsArgs(
                    requests={'cpu': CPU_REQUEST, 'memory': MEMORY_REQUEST},
                    limits={'cpu': CPU, 'memory': MEMORY},
                ),
                security_context=restricted_container(),
                volume_mounts=[
                    k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True),
                    k8s.core.v1.VolumeMountArgs(name='bundle', mount_path=BUNDLE_DIR, read_only=True),
                ],
            )
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=program, default_mode=_PROGRAM_MODE),
            ),
            k8s.core.v1.VolumeArgs(
                name='bundle',
                secret=k8s.core.v1.SecretVolumeSourceArgs(
                    secret_name=conventions.sealed.STATE_UPKEEP_BUNDLE.name, default_mode=_BUNDLE_MODE
                ),
            ),
        ],
    )


class StateUpkeep(Component, pulumi_type='kluster:state_upkeep:StateUpkeep'):
    """The upkeep's namespace, its program, its client bundle and its CronJob.

    `bundle` is the ciphertext the stack's configuration holds for
    `conventions.sealed.STATE_UPKEEP_BUNDLE`
    (`kluster.lib.k8s.sealed_ciphertext`). `image` is the pin the CronJob
    runs.

    `after` is what it is installed behind, the sealing controller among it,
    whose chart defines the bundle's SealedSecret. It is stated on the
    children rather than left to the component's own `depends_on`, which
    Pulumi does not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        image: ImagePin,
        bundle: Ciphertext,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.namespace = namespace(
            f'{name}-namespace',
            name=STATE_UPKEEP.namespace,
            opts=self.child_opts(depends_on=list(after)),
        )
        self.program = immutable_config_map(
            f'{name}-program',
            namespace=self.namespace.metadata.name,
            data={PROGRAM_FILE: PROGRAM, SETTINGS_FILE: SETTINGS},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the bundle is sealed to.
        self.bundle = sealed_value(
            f'{name}-bundle',
            conventions.sealed.STATE_UPKEEP_BUNDLE,
            ciphertext=bundle,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        # Behind what its pod mounts: the program's ConfigMap and the bundle.
        self.cronjob = k8s.batch.v1.CronJob(
            f'{name}-{STATE_UPKEEP.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=STATE_UPKEEP.cronjob, namespace=self.namespace.metadata.name),
            spec=cronjob_spec(image=image, program=self.program.metadata.name),
            opts=self.child_opts(depends_on=[self.program, self.bundle]),
        )

        self.register_outputs({})
