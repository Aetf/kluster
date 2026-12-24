"""The state backend's checks from the cluster: the ConfigMap carrying what each runs, and a CronJob for each.

**What each checks** is physical/state-backend.md §6's: `state-backend-dumps`
lists the dump prefix with the freshness key and holds the newest dump's age
to `settings.DUMP_MAX_AGE`; `state-backend-certificate` reads the server
certificate off one handshake with the box and holds it to the alert margin
(`settings.EXPIRY_ALERT_MARGIN`) and the address; and
`state-backend-checkpoint` reads which box OCI has the address assigned to and
holds it to the one the checkpoint on the forge's `main` records, within
`settings.CHECKPOINT_GRACE` of a new box's launch. Each is a row of the
scheduled-job family (`conventions.schedule.STATE_BACKEND_DUMPS`,
`STATE_BACKEND_CERTIFICATE`, `STATE_BACKEND_CHECKPOINT`), which gives the
CronJob its name, its period and the deadline a run is cut off at, and whose
rules report a failed run and a stale one, both into §6, which routes the
finding the run's log names.

**One ConfigMap carries every check's code**, so the images carry no code of
this repository, and the code and its settings reach the cluster in the `up`
of `k8s-base` that carries a change to them:

-   The dumps check is a script, `state-backend-dumps.sh` (`DUMPS_SCRIPT`),
    run by the busybox of rclone's image, which is the client it lists the
    bucket with (`kluster.lib.bucket`). Its settings are its environment.
-   The certificate check is the program `state_backend_check`, run by the
    `oci-sdk` image: the interpreter, and the Debian base's `openssl`, which
    the check runs. The program imports the standard library alone
    (framework/ci.md §4), and reads its settings from `SETTINGS_FILE`
    (`settings`).
-   The checkpoint reading is the program `state_backend_checkpoint`, run by
    the same image, which imports the standard library and `oci` alone, and
    reads its settings from `CHECKPOINT_SETTINGS_FILE`
    (`checkpoint_settings`). The settings name where the forge serves the
    checkpoint (`checkpoint_url`) and never what it holds: the reading fetches
    it each run, since a landing merges with no `up` of `k8s-base` behind it,
    and a copy rendered here would be a conclusion gone stale by then.

**The dumps container and the checkpoint container hold a credential each,
and the certificate container none.** The freshness key
(`conventions.sealed.B2_FRESHNESS_DUMPS`) opens into a Secret, whose two
halves reach the dumps container's environment by `secretKeyRef`
(`components.backup.bucket_environment`). The address reader's key
(`conventions.sealed.OCI_ADDRESS_READER`) opens into a Secret the checkpoint
pod mounts at `CREDENTIALS_DIR`, a file per key, readable by the pod's group
alone. So no rendered object and no process argument carries either. The
certificate pod's spec is built by a function that takes no key: the handshake
needs none, since the box sends its certificate before anything
authenticates.

**Each retries a run twice.** Each crosses the internet, from its node to the
appliance, to B2, or to the forge and OCI, and one dropped connection is no
finding; a finding repeats on the retry, and the Job fails after its third
pod, inside the row's deadline. None speaks to the Kubernetes API, so no pod
mounts a token.
"""

from __future__ import annotations

import json

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.backup import bucket_environment
from kluster.components.monitoring import memory
from kluster.conventions.schedule import (
    STATE_BACKEND_CERTIFICATE,
    STATE_BACKEND_CHECKPOINT,
    STATE_BACKEND_DUMPS,
    ScheduledJob,
)
from kluster.lib import bucket, stack_environment, templates, workstation
from kluster.lib.k8s import Constraints, Resources, restricted_container, restricted_pod
from kluster.lib.state_backend import settings as backend
from kluster.lib.versions import ImagePin

__all__ = (
    'BACKOFF_LIMIT',
    'CHECKPOINT_PROGRAM_FILE',
    'CHECKPOINT_SETTINGS_FILE',
    'CHECK_USER',
    'CREDENTIALS_DIR',
    'DUMPS_SCRIPT',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'SETTINGS_FILE',
    'WORK_DIR',
    'certificate_cronjob_spec',
    'checkpoint_cronjob_spec',
    'checkpoint_settings',
    'checkpoint_url',
    'checks_files',
    'dumps_cronjob_spec',
    'settings',
)

#: The minute of each hour each check runs at: apart from each other, and
#: from the stores' backups and the pull of OCI's series.
_DUMPS_MINUTE = 20
_CHECKPOINT_MINUTE = 40
_CERTIFICATE_MINUTE = 50

#: Where each pod mounts the ConfigMap carrying every check's code and the
#: programs' settings, and the files in it.
PROGRAM_DIR = '/opt/kluster/state-backend-checks'
PROGRAM_FILE = 'state_backend_check.py'
SETTINGS_FILE = 'settings.json'
CHECKPOINT_PROGRAM_FILE = 'state_backend_checkpoint.py'
CHECKPOINT_SETTINGS_FILE = 'checkpoint-settings.json'
DUMPS_SCRIPT = 'state-backend-dumps.sh'

#: Where the checkpoint pod mounts the Secret the address reader's key opens
#: into, a file per key.
CREDENTIALS_DIR = '/etc/kluster/oci-address-reader'

#: The branch of the deployment repository whose checkpoint the reading holds
#: the box to: the one every run of a committed stack starts from
#: (framework/pulumi.md §3.3).
_MAIN = 'main'

#: Where the dumps container writes the listing and rclone's errors: a
#: directory in memory, bounded far above the few dozen names a listing holds.
WORK_DIR = '/work'
_WORK_SIZE = '1Mi'

#: The user and group each check runs as: `nobody`, which owns nothing in
#: either image. A key's files are readable by the group alone.
CHECK_USER = 65534
_PROGRAM_MODE = 0o444
_KEY_MODE = 0o440

#: How many times a Job runs its pod again after one fails: a dropped
#: connection is retried, and a finding fails every pod.
BACKOFF_LIMIT = 2


def checks_files() -> dict[str, str]:
    """The ConfigMap's files: each program and its settings, and the dumps check's script."""
    return {
        PROGRAM_FILE: templates.load('kluster.components.monitoring', PROGRAM_FILE),
        SETTINGS_FILE: settings(),
        CHECKPOINT_PROGRAM_FILE: templates.load('kluster.components.monitoring', CHECKPOINT_PROGRAM_FILE),
        CHECKPOINT_SETTINGS_FILE: checkpoint_settings(),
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


def checkpoint_url() -> str:
    """Where the forge serves the `state-backend` stack's checkpoint on `main`, which is public.

    The path is the one the stack's checkpoint is committed at in the checkout
    this package runs from (`kluster.lib.stack_environment.checkpoint`), the
    file a run of the stack writes and its landing pushes. Only its place is
    read here, never what it holds. A checkout holding none is refused: every
    stack but `state-backend` keeps its state in the backend that stack
    declares, so a checkout that can run this program holds its checkpoint.
    """
    stack = conventions.STACK_NAMES.state_backend
    checkout = workstation.repo_root()
    committed = stack_environment.checkpoint(checkout, stack)
    if committed is None:
        raise ValueError(
            f'{checkout} holds no checkpoint of the {stack} stack under {stack_environment.CHECKPOINTS}/, '
            "so there is no path for the reading of the box against main's checkpoint to fetch"
        )
    path = committed.relative_to(checkout).as_posix()
    return f'https://raw.githubusercontent.com/{conventions.forge.DEPLOYMENT.full_name}/{_MAIN}/{path}'


def checkpoint_settings() -> str:
    """The checkpoint reading's settings, as `state_backend_checkpoint.Settings.read` reads them."""
    key = conventions.sealed.OCI_ADDRESS_READER
    return json.dumps(
        {
            'address': backend.ADDRESS,
            'checkpoint_url': checkpoint_url(),
            'compartment': conventions.OCI_TENANCY.compartments[conventions.STATE_BACKEND].require(),
            'tenancy': conventions.OCI_TENANCY.tenancy_ocid,
            'region': conventions.OCI_TENANCY.region,
            'grace_seconds': int(backend.CHECKPOINT_GRACE.total_seconds()),
            # Named by a refusal, in place of the key.
            'key_secret': f'{key.namespace}/{key.name}',
            'mint': str(key.sealed_by),
        },
        indent=2,
        sort_keys=True,
    )


def dumps_cronjob_spec(
    *, image: ImagePin, checks: pulumi.Input[str], constraints: Constraints
) -> k8s.batch.v1.CronJobSpecArgs:
    """The dump-age check every hour, at its minute, its script from the ConfigMap `checks`, in rclone's `image`, under the freshness key, placed under `constraints`."""
    return _cronjob_spec(STATE_BACKEND_DUMPS, minute=_DUMPS_MINUTE, pod=_dumps_pod(image, checks, constraints))


def certificate_cronjob_spec(
    *, image: ImagePin, checks: pulumi.Input[str], constraints: Constraints
) -> k8s.batch.v1.CronJobSpecArgs:
    """The certificate check every hour, at its minute, its program from the ConfigMap `checks`, with no credential, placed under `constraints`."""
    return _cronjob_spec(
        STATE_BACKEND_CERTIFICATE, minute=_CERTIFICATE_MINUTE, pod=_certificate_pod(image, checks, constraints)
    )


def checkpoint_cronjob_spec(
    *, image: ImagePin, checks: pulumi.Input[str], constraints: Constraints
) -> k8s.batch.v1.CronJobSpecArgs:
    """The checkpoint reading every hour, at its minute, its program from the ConfigMap `checks`, under the address reader's key, placed under `constraints`."""
    return _cronjob_spec(
        STATE_BACKEND_CHECKPOINT, minute=_CHECKPOINT_MINUTE, pod=_checkpoint_pod(image, checks, constraints)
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


def _dumps_pod(image: ImagePin, checks: pulumi.Input[str], constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    return _pod(
        checks,
        constraints,
        _container(
            'dumps',
            image,
            command=['/bin/sh', f'{PROGRAM_DIR}/{DUMPS_SCRIPT}'],
            env=_dumps_environment(),
            resources=memory.STATE_BACKEND_DUMPS,
            mounts=[k8s.core.v1.VolumeMountArgs(name='work', mount_path=WORK_DIR)],
        ),
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='work', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(medium='Memory', size_limit=_WORK_SIZE)
            )
        ],
    )


def _certificate_pod(image: ImagePin, checks: pulumi.Input[str], constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    return _pod(
        checks,
        constraints,
        _container(
            'certificate',
            image,
            # Isolated: the interpreter reads no environment variable and no
            # user site, and writes no bytecode to the read-only root.
            command=['python', '-I', '-B', f'{PROGRAM_DIR}/{PROGRAM_FILE}', f'{PROGRAM_DIR}/{SETTINGS_FILE}'],
            env=[],
            resources=memory.STATE_BACKEND_CERTIFICATE,
            mounts=[],
        ),
        volumes=[],
    )


def _checkpoint_pod(image: ImagePin, checks: pulumi.Input[str], constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    return _pod(
        checks,
        constraints,
        _container(
            'checkpoint',
            image,
            # Isolated, as the certificate check is.
            command=[
                'python',
                '-I',
                '-B',
                f'{PROGRAM_DIR}/{CHECKPOINT_PROGRAM_FILE}',
                f'{PROGRAM_DIR}/{CHECKPOINT_SETTINGS_FILE}',
                CREDENTIALS_DIR,
            ],
            env=[],
            resources=memory.STATE_BACKEND_CHECKPOINT,
            mounts=[k8s.core.v1.VolumeMountArgs(name='key', mount_path=CREDENTIALS_DIR, read_only=True)],
        ),
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='key',
                secret=k8s.core.v1.SecretVolumeSourceArgs(
                    secret_name=conventions.sealed.OCI_ADDRESS_READER.name, default_mode=_KEY_MODE
                ),
            )
        ],
        # The key's files are the group's to read.
        fs_group=CHECK_USER,
    )


def _container(
    name: str,
    image: ImagePin,
    *,
    command: list[str],
    env: list[k8s.core.v1.EnvVarArgs],
    resources: Resources,
    mounts: list[k8s.core.v1.VolumeMountArgs],
) -> k8s.core.v1.ContainerArgs:
    """A check's one container, on a read-only root with no capability, the ConfigMap mounted beside `mounts`."""
    return k8s.core.v1.ContainerArgs(
        name=name,
        image=str(image),
        command=command,
        env=env or None,
        resources=resources.requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True),
            *mounts,
        ],
    )


def _pod(
    checks: pulumi.Input[str],
    constraints: Constraints,
    container: k8s.core.v1.ContainerArgs,
    *,
    volumes: list[k8s.core.v1.VolumeArgs],
    fs_group: int | None = None,
) -> k8s.core.v1.PodSpecArgs:
    """A check's pod: `container` as `CHECK_USER`, with no token, the ConfigMap `checks` beside `volumes`, given to `fs_group`."""
    return k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        # It speaks to the box, B2, the forge or OCI, and never to Kubernetes.
        automount_service_account_token=False,
        **constraints.pod_fields(),
        security_context=restricted_pod(CHECK_USER, fs_group=fs_group),
        containers=[container],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=checks, default_mode=_PROGRAM_MODE),
            ),
            *volumes,
        ],
    )
