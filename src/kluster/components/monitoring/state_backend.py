"""The state backend's two checks from the cluster: the ConfigMap carrying what each runs, and a CronJob for each.

**What each checks** is physical/state-backend.md §6's: `state-backend-dumps`
lists the dump prefix with the freshness key and holds the newest dump's age
to `settings.DUMP_MAX_AGE`, and `state-backend-certificate` reads the server
certificate off one handshake with the box and holds it to the alert margin
(`settings.EXPIRY_ALERT_MARGIN`) and the address. Each is a row of the
scheduled-job family (`conventions.schedule.STATE_BACKEND_DUMPS`,
`STATE_BACKEND_CERTIFICATE`), which gives the CronJob its name, its period and
the deadline a run is cut off at, and whose rules report a failed run and a
stale one, both into §6, which routes the finding the run's log names.

**The ConfigMap (`CHECKS_CONFIGMAP`) carries both checks' code**, so the
images carry no code of this repository, and the code and its settings reach
the cluster in the `up` of `k8s-base` that carries a change to them:

-   The dumps check is a script, `state-backend-dumps.sh` (`DUMPS_SCRIPT`),
    run by the busybox of rclone's image, which is the client it lists the
    bucket with (`kluster.lib.bucket`). Its settings are its environment.
-   The certificate check is the program `state_backend_check`, run by the
    `oci-sdk` image: the interpreter, and the Debian base's `openssl`, which
    the check runs. The program imports the standard library alone
    (framework/ci.md §4), and reads its settings from `SETTINGS_FILE`
    (`settings`).

**Only the dumps container holds a credential.** The freshness key
(`conventions.sealed.B2_FRESHNESS_DUMPS`) opens into a Secret, whose two
halves reach that container's environment by `secretKeyRef`
(`components.backup.bucket_environment`), so no rendered object and no
process argument carries it. The certificate pod's spec is built by a
function that takes no key: the handshake needs none, since the box sends its
certificate before anything authenticates.

**Both retry a run twice.** Each crosses the internet, from its node to the
appliance or to B2, and one dropped connection is no finding; a finding
repeats on the retry, and the Job fails after its third pod, inside the row's
deadline. Neither speaks to the Kubernetes API, so neither pod mounts a token.
"""

from __future__ import annotations

import json

import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.backup import bucket_environment
from kluster.components.monitoring import memory
from kluster.conventions.schedule import STATE_BACKEND_CERTIFICATE, STATE_BACKEND_DUMPS, ScheduledJob
from kluster.lib import bucket, templates
from kluster.lib.k8s import Constraints, restricted_container, restricted_pod
from kluster.lib.state_backend import settings as backend
from kluster.lib.versions import ImagePin

__all__ = (
    'BACKOFF_LIMIT',
    'CHECKS_CONFIGMAP',
    'CHECK_USER',
    'DUMPS_SCRIPT',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'SETTINGS_FILE',
    'WORK_DIR',
    'certificate_cronjob_spec',
    'checks_files',
    'dumps_cronjob_spec',
    'settings',
)

#: The minute of each hour each check runs at: apart from each other, and
#: from the stores' backups and the pull of OCI's series.
_DUMPS_MINUTE = 20
_CERTIFICATE_MINUTE = 50

#: The ConfigMap carrying both checks' code and the certificate check's
#: settings, where each pod mounts it, and the files in it.
CHECKS_CONFIGMAP = 'state-backend-checks'
PROGRAM_DIR = '/opt/kluster/state-backend-checks'
PROGRAM_FILE = 'state_backend_check.py'
SETTINGS_FILE = 'settings.json'
DUMPS_SCRIPT = 'state-backend-dumps.sh'

#: Where the dumps container writes the listing and rclone's errors: a
#: directory in memory, bounded far above the few dozen names a listing holds.
WORK_DIR = '/work'
_WORK_SIZE = '1Mi'

#: The user and group each check runs as: `nobody`, which owns nothing in
#: either image.
CHECK_USER = 65534
_PROGRAM_MODE = 0o444

#: How many times a Job runs its pod again after one fails: a dropped
#: connection is retried, and a finding fails every pod.
BACKOFF_LIMIT = 2


def checks_files() -> dict[str, str]:
    """The ConfigMap's files: the certificate check's program and settings, and the dumps check's script."""
    return {
        PROGRAM_FILE: templates.load('kluster.components.monitoring', PROGRAM_FILE),
        SETTINGS_FILE: settings(),
        DUMPS_SCRIPT: templates.load('kluster.components.monitoring', DUMPS_SCRIPT),
    }


def settings() -> str:
    """The certificate check's settings, as `state_backend_check.Settings.read` reads them."""
    return json.dumps(
        {
            'address': backend.ADDRESS,
            'port': backend.PORT,
            'alert_margin_seconds': int(backend.EXPIRY_ALERT_MARGIN.total_seconds()),
        },
        indent=2,
        sort_keys=True,
    )


def dumps_cronjob_spec(*, image: ImagePin, constraints: Constraints) -> k8s.batch.v1.CronJobSpecArgs:
    """The dump-age check every hour, at its minute, in rclone's `image`, under the freshness key, placed under `constraints`."""
    return _cronjob_spec(STATE_BACKEND_DUMPS, minute=_DUMPS_MINUTE, pod=_dumps_pod(image, constraints))


def certificate_cronjob_spec(*, image: ImagePin, constraints: Constraints) -> k8s.batch.v1.CronJobSpecArgs:
    """The certificate check every hour, at its minute, with no credential, placed under `constraints`."""
    return _cronjob_spec(
        STATE_BACKEND_CERTIFICATE, minute=_CERTIFICATE_MINUTE, pod=_certificate_pod(image, constraints)
    )


def _cronjob_spec(row: ScheduledJob, *, minute: int, pod: k8s.core.v1.PodSpecArgs) -> k8s.batch.v1.CronJobSpecArgs:
    """A check hourly, its row's period, one run at a time, retried `BACKOFF_LIMIT` times and cut off at its row's deadline."""
    return k8s.batch.v1.CronJobSpecArgs(
        schedule=f'{minute} * * * *',
        concurrency_policy='Forbid',
        job_template=k8s.batch.v1.JobTemplateSpecArgs(
            spec=k8s.batch.v1.JobSpecArgs(
                backoff_limit=BACKOFF_LIMIT,
                active_deadline_seconds=int(row.deadline.total_seconds()),
                template=k8s.core.v1.PodTemplateSpecArgs(spec=pod),
            ),
        ),
    )


def _dumps_environment() -> list[k8s.core.v1.EnvVarArgs]:
    """What the script reads: the bucket, the prefix and the greatest age, and the remote with the freshness key."""
    key = conventions.sealed.B2_FRESHNESS_DUMPS
    values = {
        # The bucket as rclone addresses it, under the remote below.
        'BUCKET': f'{bucket.REMOTE}:{backend.B2_BUCKET}',
        'PREFIX': f'{conventions.STATE_DUMP_PREFIX}/',
        'MAX_AGE': str(int(backend.DUMP_MAX_AGE.total_seconds())),
        # Named by a refusal, in place of the key.
        'KEY_SECRET': f'{key.namespace}/{key.name}',
        'WORK': WORK_DIR,
    }
    return [
        *(k8s.core.v1.EnvVarArgs(name=name, value=value) for name, value in values.items()),
        *bucket_environment(key.name),
    ]


def _dumps_pod(image: ImagePin, constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    return _pod(
        constraints,
        _container(
            'dumps',
            image,
            command=['/bin/sh', f'{PROGRAM_DIR}/{DUMPS_SCRIPT}'],
            env=_dumps_environment(),
            resources=memory.STATE_BACKEND_DUMPS.rendered(),
            mounts=[k8s.core.v1.VolumeMountArgs(name='work', mount_path=WORK_DIR)],
        ),
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='work', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(medium='Memory', size_limit=_WORK_SIZE)
            )
        ],
    )


def _certificate_pod(image: ImagePin, constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    return _pod(
        constraints,
        _container(
            'certificate',
            image,
            # Isolated: the interpreter reads no environment variable and no
            # user site, and writes no bytecode to the read-only root.
            command=['python', '-I', '-B', f'{PROGRAM_DIR}/{PROGRAM_FILE}', f'{PROGRAM_DIR}/{SETTINGS_FILE}'],
            env=[],
            resources=memory.STATE_BACKEND_CERTIFICATE.rendered(),
            mounts=[],
        ),
        volumes=[],
    )


def _container(
    name: str,
    image: ImagePin,
    *,
    command: list[str],
    env: list[k8s.core.v1.EnvVarArgs],
    resources: dict[str, dict[str, str]],
    mounts: list[k8s.core.v1.VolumeMountArgs],
) -> k8s.core.v1.ContainerArgs:
    """A check's one container, on a read-only root with no capability, the ConfigMap mounted beside `mounts`."""
    return k8s.core.v1.ContainerArgs(
        name=name,
        image=str(image),
        command=command,
        env=env or None,
        resources=k8s.core.v1.ResourceRequirementsArgs(requests=resources['requests'], limits=resources.get('limits')),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True),
            *mounts,
        ],
    )


def _pod(
    constraints: Constraints, container: k8s.core.v1.ContainerArgs, *, volumes: list[k8s.core.v1.VolumeArgs]
) -> k8s.core.v1.PodSpecArgs:
    """A check's pod: `container` as `CHECK_USER`, with no token, the ConfigMap beside `volumes`."""
    return k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        # It speaks to the box and to B2, and never to Kubernetes.
        automount_service_account_token=False,
        **constraints.pod_fields(),
        security_context=restricted_pod(CHECK_USER),
        containers=[container],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=CHECKS_CONFIGMAP, default_mode=_PROGRAM_MODE),
            ),
            *volumes,
        ],
    )
