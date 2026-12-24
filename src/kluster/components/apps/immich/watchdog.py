"""The job-slot watchdog: the layer that works around porsager/postgres#1195, which leaks immich's job slots.

`kysely-postgres-js` reserves a pool connection for every query. When a
connection closes while a reservation is queued behind it, postgres.js 3.x
drops that reservation and its promise never settles: the job awaiting it
holds its queue slot forever, and BullMQ keeps renewing the job's lock, so its
stalled check never reclaims it either. Slots leak one at a time until a queue
stops, while the web interface and the API stay healthy, and only a restart
releases them. immich-app/immich#32502 was closed as this upstream bug.

The layer has two parts:

-   `SERVER_ENV`, which the server's container takes, removes the client-side
    trigger: postgres.js reads `PG<OPTION>` from the environment for every
    option immich does not set itself, and a `max_lifetime` of 0 turns off
    recycling connections (immich already leaves `idle_timeout` off). A
    close from the database's side, a restart of its instance, still
    triggers it.
-   `job_slot_watchdog`, a CronJob that restarts the server when an active job
    has held its lock for longer than any legitimate job runs, logging the
    jobs it released. A run that restarts the server fails, so the leak is
    reported. It runs a script of its own, `templates/watchdog.mjs`,
    in the server's image, which carries the Redis client it reads the queues
    with and the dependency versions it reads its own obsolescence from.
    Deleting the server's pods is a call to the API, so its pod carries
    `conventions.API_CLIENT_LABEL`, under a role that lists and deletes pods
    in the namespace and does nothing else. Each run starts after the queues'
    Redis (`kluster.components.apps.startup`), and one still held at its
    deadline fails.

**Its runs are watched by the scheduled-job family.** `watchdog_job` is its
`ScheduledJob`, which names the CronJob, sets its deadlines and gives the
family's rules, which the layer declares beside the CronJob as a `VMRule`
in the namespace (operations.md §10.1). The failed alert is how a leak, a
watchdog that cannot read the queues or delete a pod, and an obsolete
watchdog are reported; it resolves at the next run that succeeds.

**Its tripwire is a test of ours.** `tests/test_apps_immich.py` reads
postgres.js's version from the pinned server image, at `POSTGRES_PACKAGE`,
and goes red on the bump that ships the fix, or that moves the file. A
watchdog that runs on such an image restarts nothing and every run fails,
naming what to delete, which is the in-cluster report of the same fact.

**The layer is everything in this package and in `tests/test_apps_immich.py`
that names the watchdog, and operations.md §10 with its row of §5's index.**
Today that is this module and `templates/watchdog.mjs`; in `__init__.py`,
the module docstring's paragraph on the queue watchdog, the import of
`watchdog`, the watchdog's mention in the class's docstring, the server's
`SERVER_ENV` entries, the `job_slot_watchdog` call, the watchdog's clause of the namespace's API
clients, and the comments on `USER` and `REDIS` that name it; and in the
tests, the imports of `watchdog_layer` and `AUTONAME_SUFFIX`, the `Autonaming`
monitor, `SCRIPT`, `KUBELET_SET`, `CONFIG_MAP`, `ROLE`, `ROLE_BINDING` and
`VMRULE`, `watchdog_pod` and `every_pod`'s use of it, `selected`, the
watchdog's line and the drill's filter in
`test_each_workload_runs_the_pin_it_is_handed`, and `called_verbs` and the
cases under "the watchdog".
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps.startup import Store, starts_after
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Citation
from kluster.conventions.schedule import ScheduledJob
from kluster.lib import templates
from kluster.lib.k8s import (
    Constraints,
    Cpu,
    Estimate,
    Memory,
    Resources,
    immutable_config_map,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin

__all__ = (
    'FIXED_POSTGRES_MAJOR',
    'MAX_JOB_AGE',
    'NAME',
    'PLAYBOOK',
    'POSTGRES_PACKAGE',
    'QUEUE_PREFIX',
    'SCHEDULE',
    'SCRIPT',
    'SERVER_ENV',
    'job_slot_watchdog',
    'watchdog_job',
)

#: The CronJob's name, and its role's and service account's.
NAME = 'immich-job-slot-watchdog'

#: What the server's container takes in its environment: no connection is
#: ever recycled.
SERVER_ENV: Mapping[str, str] = {'PGMAX_LIFETIME': '0'}

#: Every ten minutes, so a leaked slot is released within ten minutes of
#: crossing `MAX_JOB_AGE`. A run is one Redis scan and a few calls to the API,
#: seconds long once Redis is ready, which its pod waits for. It is cut off at
#: three minutes, the wait included, and a run the controller could not start
#: within a minute is left to the next one: together inside the slack the
#: period leaves (`ScheduledJob.slack`).
SCHEDULE = '*/10 * * * *'
_PERIOD = dt.timedelta(minutes=10)
_DEADLINE = dt.timedelta(minutes=3)
_STARTING_DEADLINE = dt.timedelta(minutes=1)

#: Where the response to the watchdog's alerts is written.
PLAYBOOK = Citation('docs/operations.md', '10.1')

#: How long an active job may hold its lock before its slot counts as leaked:
#: twelve hours, against the 4.2 hours the longest-busy queue stayed busy over
#: the 90 days to 2026-11-01, leaks aside. A leaked slot otherwise lasts days,
#: so the margin costs nothing.
MAX_JOB_AGE = dt.timedelta(hours=12)

#: The prefix BullMQ keeps immich's queues under in Redis.
QUEUE_PREFIX = 'immich_bull'

#: The first major release of postgres.js with the fix.
FIXED_POSTGRES_MAJOR = 4

#: Where the server's image keeps postgres.js's own `package.json`, which the
#: script reads the version from: under the server's `node_modules`, since the
#: package's `exports` map hides it from `require`.
POSTGRES_PACKAGE = '/usr/src/app/server/node_modules/postgres/package.json'

#: Where the script is mounted, and its name there.
_DIRECTORY = '/watchdog'
SCRIPT = 'watchdog.mjs'

#: What the watchdog's pod asks for and is held to, on whichever node the
#: scheduler places it: one Redis scan and a few calls to the API, under Node.
#: The memory limit stops a scan whose queues outgrow what one run should hold,
#: and the CPU limit a run that spins, until its deadline ends it, at a quarter
#: of a control plane's two cores.
_RESOURCES = Resources(
    Memory(request=128, limit=256),
    Cpu(request=50, limit=500),
    Estimate(
        'no reading covers a run on either cluster: it lasts seconds, shorter than the two 30-second scrapes a rate '
        'needs (cluster/nodes.md §4.4). The figures bound one Node process and the jobs it reads'
    ),
)


def watchdog_job(namespace: str) -> ScheduledJob:
    """The watchdog as the scheduled-job family reads it: its CronJob, its cadence, its deadlines and its playbook."""
    return ScheduledJob(
        alert='ImmichJobSlotWatchdog',
        does='immich任务看门狗',
        means='immich 有后台任务卡住（看门狗清理时会重启 immich 并报失败），或看门狗自己没在跑。',
        namespace=namespace,
        cronjob=NAME,
        period=_PERIOD,
        deadline=_DEADLINE,
        starting_deadline=_STARTING_DEADLINE,
        playbook=PLAYBOOK,
    )


def job_slot_watchdog(
    resource_name: str,
    *,
    namespace: str,
    image: ImagePin,
    server_labels: Mapping[str, str],
    redis: Store,
    redis_password: k8s.core.v1.SecretKeySelectorArgs,
    user: int,
    constraints: Constraints,
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """The CronJob that restarts the server whose worker holds a slot it will never release, its role, and the rules over it.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param namespace: The application's namespace; the caller's `opts`
        carries the dependency on the Namespace resource, since this is a
        plain name.
    :param image: The server's pin, which the watchdog runs in.
    :param server_labels: The labels of the server's pods, which it deletes.
    :param redis: The queues' Redis, which a run reads and starts after.
    :param redis_password: The Secret's key the Redis password is in.
    :param user: The user the pod runs as, the server's.
    :param constraints: What the pod states: its component's constraints,
        since it reaches the server and its Redis through their Services
        wherever they run.
    """
    script = immutable_config_map(
        f'{resource_name}-script',
        namespace=namespace,
        data={SCRIPT: templates.load(__name__.rpartition('.')[0], f'templates/{SCRIPT}')},
        opts=opts,
    )
    account = k8s.core.v1.ServiceAccount(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
        # The token is mounted into the watchdog's pod alone, which names it.
        automount_service_account_token=False,
        opts=opts,
    )
    role = k8s.rbac.v1.Role(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
        rules=[k8s.rbac.v1.PolicyRuleArgs(api_groups=[''], resources=['pods'], verbs=['list', 'delete'])],
        opts=opts,
    )
    binding = k8s.rbac.v1.RoleBinding(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
        role_ref=k8s.rbac.v1.RoleRefArgs(api_group='rbac.authorization.k8s.io', kind='Role', name=NAME),
        subjects=[k8s.rbac.v1.SubjectArgs(kind='ServiceAccount', name=NAME, namespace=namespace)],
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[role, account])),
    )
    selector = ','.join(f'{key}={value}' for key, value in server_labels.items())
    container = k8s.core.v1.ContainerArgs(
        name='watchdog',
        image=str(image),
        command=['node', f'{_DIRECTORY}/{SCRIPT}'],
        env=[
            k8s.core.v1.EnvVarArgs(
                name='NAMESPACE',
                value_from=k8s.core.v1.EnvVarSourceArgs(
                    field_ref=k8s.core.v1.ObjectFieldSelectorArgs(field_path='metadata.namespace')
                ),
            ),
            k8s.core.v1.EnvVarArgs(name='SERVER_SELECTOR', value=selector),
            k8s.core.v1.EnvVarArgs(name='REDIS_HOSTNAME', value=redis.host),
            k8s.core.v1.EnvVarArgs(name='REDIS_PORT', value=redis.port),
            k8s.core.v1.EnvVarArgs(
                name='REDIS_PASSWORD', value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=redis_password)
            ),
            k8s.core.v1.EnvVarArgs(name='QUEUE_PREFIX', value=QUEUE_PREFIX),
            k8s.core.v1.EnvVarArgs(name='MAX_JOB_AGE_SECONDS', value=str(int(MAX_JOB_AGE.total_seconds()))),
            k8s.core.v1.EnvVarArgs(name='FIXED_POSTGRES_MAJOR', value=str(FIXED_POSTGRES_MAJOR)),
            k8s.core.v1.EnvVarArgs(name='POSTGRES_PACKAGE', value=POSTGRES_PACKAGE),
        ],
        resources=_RESOURCES.requirements(),
        security_context=restricted_container(),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='script', mount_path=_DIRECTORY, read_only=True)],
    )
    pod = k8s.core.v1.PodSpecArgs(
        service_account_name=NAME,
        automount_service_account_token=True,
        enable_service_links=False,
        restart_policy='Never',
        **constraints.pod_fields(),
        security_context=restricted_pod(user),
        init_containers=starts_after(redis),
        containers=[container],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='script', config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=script.metadata.name)
            ),
        ],
    )
    job = watchdog_job(namespace)
    starting = job.starting_deadline
    _ = k8s.batch.v1.CronJob(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace),
        spec=k8s.batch.v1.CronJobSpecArgs(
            schedule=SCHEDULE,
            concurrency_policy='Forbid',
            starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
            failed_jobs_history_limit=1,
            successful_jobs_history_limit=1,
            job_template=k8s.batch.v1.JobTemplateSpecArgs(
                spec=k8s.batch.v1.JobSpecArgs(
                    # A failed run is not retried: the failure is the report.
                    backoff_limit=0,
                    active_deadline_seconds=int(job.deadline.total_seconds()),
                    template=k8s.core.v1.PodTemplateSpecArgs(
                        metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(conventions.API_CLIENT_LABEL)),
                        spec=pod,
                    ),
                ),
            ),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[script, binding])),
    )
    _ = operator_object(
        f'{resource_name}-rules',
        kind='VMRule',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace),
        spec={'groups': [rule_group_spec(RuleGroup(job.cronjob, scheduled_job_rules(job)))]},
        opts=opts,
    )
