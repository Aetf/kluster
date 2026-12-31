"""The application base's database: one CNPG instance, its archive in the databases' bucket, and its restore drill.

One call, `database` (declarative/workloads.md §4, rfc-008 §4.3), which returns
a `Database`, how the application reaches it, and emits:

-   **The `Cluster`**, `instances: 1` and no standby: a second instance would
    cost the database's whole memory request again and add a writer to the
    boot volume's cap wherever it lands, and the restore drill covers the loss
    of the node (rfc-008 §4.3). Its data is a claim the operator makes of
    `local`, which holds its WAL too, and its instance states the constraints
    it is handed, which is how a database follows its application's
    (`kluster.lib.k8s.Constraints`), with two composed in: **the
    architecture its data directory is written on** (`architecture`), since
    PostgreSQL reads a data directory or an archive on no other
    (declarative/workloads.md §4) and a claim of `local` binds on any node;
    and its claim's hold, which keeps the instance to its node once bound. The
    instance writes in the blockio class `conventions.ETCD_DISK_WRITER`,
    through the `Cluster`'s `inheritedMetadata`, which caps what it writes to
    the disk etcd shares where its node is a control plane (cluster/nodes.md
    §1.2). Optional OCI extension images (`extensions`, `ExtensionImage`) are
    mounted via CloudNativePG's `ImageVolume` support
    (`spec.postgresql.extensions`) on both the instance and the drill's
    recovered instance. It is protected, as every data-bearing resource is
    (storage.md §3.3), and it has no disruption budget: over one instance,
    CNPG's budget would refuse every eviction of it and hang each drain of
    its node, and it protects nothing the archive does not.
-   **Its declarative `Database` resource** (optional): emitted only when
    `managed_extensions` (`ManagedExtension`) is non-empty, declaring a
    protected `postgresql.cnpg.io/v1` `Database` (`<name>-<dbname>`) ordered
    behind the `Cluster`, with `ensure: present` and
    `databaseReclaimPolicy: retain` so deleting the custom resource never
    drops the PostgreSQL database.
-   **Its archive**: the Barman Cloud plugin as its WAL archiver, to the
    databases' bucket (`conventions.BackupFamily.bucket`) at
    `conventions.repo_path` of its namespace and its server name,
    through an `ObjectStore` whose credential is the namespace's sealed writer
    key of the barman family (`conventions.sealed.writer_key`), and a
    `ScheduledBackup` on its retention class's schedule. **The
    backup-freshness family watches it**: the store carries its retention
    class as `conventions.RETENTION_LABEL`, and kube-state-metrics publishes
    the last successful base backup the plugin records on it under that
    class (`components.monitoring.custom_resources`), so a base backup older
    than the class allows raises `BackupStale`. The plugin's
    sidecar in each instance and each recovery is held to
    `SIDECAR_RESOURCES`, and tries a request the bucket does not answer again
    (`_STORE_RETRIES`), a download the bucket refuses with a `5xx` among them
    (`_STORE_CHECKSUMS`). **The server name defaults to the database's name**,
    and `server_name` overrides it when an archive moves to a new server name
    on a PostgreSQL major upgrade (declarative/workloads.md §4).
-   **Its bootstrap, by its origin** (`Origin`): what the database starts
    from each time its `Cluster` is made. `Empty` is a land, which starts
    from nothing; `OwnArchive` a recovery from the archive above, the form a
    database stands in from its first completed base backup on. CloudNativePG
    reads the bootstrap only as it makes the database, so a changed origin
    leaves a running one as it is. barman archives a new cluster only into a
    server's path that lists no archive: a land keeps that check, so one
    retried after a revert archives there once its rollback has hidden the
    first land's (rfc-008 §3.6, cluster/storage.md §5), and `OwnArchive`
    skips it.
-   **Its restore drill**: a CronJob that recovers a throwaway cluster from
    the newest backup in the bucket, checks that it has left recovery and
    that its rows and extensions are there, and deletes it, monthly
    (operations.md §4). The drill is `restore_drill.py` beside this module,
    which the drill image's `python3` runs. **It is watched by the
    scheduled-job family**, and its facts are spelled once, here: `drill_job`
    is its `ScheduledJob`, which names the CronJob, sets its deadlines and
    gives the family's two rules (`components.monitoring.rules
    .scheduled_job_rules`), which the shape declares beside the CronJob as a
    `VMRule` in the database's namespace. vmalert selects rules in every
    namespace, which the monitoring component declares.
-   **The drill's admission parameters**: the drill's role creates
    `Cluster`s under any name, and a `Cluster`'s labels, annotations and
    `inheritedMetadata` reach the pods the operator starts for it, so the
    role alone would let a poisoned drill image start a pod carrying any
    label a grant is keyed on (threat-model.md §2.5). One policy for every
    database, `drill_admission`, holds the name, the labels, the
    annotations and the `inheritedMetadata` of each `Cluster` a drill's
    account creates or changes to the ones the drill's manifest gives, and
    not the rest of its `spec` (Aetf/kluster-ops#889). The shape declares
    what the policy reads, a `ConfigMap` derived from the manifest
    (`_drill_parameters`) and labelled `DRILL_ADMISSION_LABEL`. The policy
    and its one binding are cluster-scoped, and an application declares no
    cluster-scoped object (declarative/workloads.md §1), so `k8s-base`
    declares them, with the database operator
    (`kluster.components.postgres.PostgresOperator`).
-   **The operator's reach to its instances**: the namespace's default-deny
    admits no other namespace, and the operator reads each instance's status
    on the instance manager's port (`STATUS_PORT`).

**The instances, the drill's own recovered instance and the drill's pod call
the API**, so each carries `conventions.API_CLIENT_LABEL`: the instances
through the `Cluster`'s `inheritedMetadata`, which the operator copies onto
every pod it creates, the drill's pod through its template. The label opens
the API only in a namespace that declares its clients, which
`API_CLIENTS` is the declaration of (`kluster.lib.k8s.application_namespace`).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Citation
from kluster.conventions.schedule import ScheduledJob
from kluster.conventions.sealed import SealingScope
from kluster.lib import templates
from kluster.lib.k8s import (
    ApiClients,
    Architecture,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Keeper,
    Measured,
    Memory,
    NodeClass,
    Resources,
    SecretTemplate,
    Start,
    immutable_config_map,
    kept,
    on_architecture,
    restricted_container,
    restricted_pod,
    sealed_secret,
)
from kluster.lib.versions import ImagePin

__all__ = (
    'API_CLIENTS',
    'BARMAN_PLUGIN_READ',
    'CNPG_READ',
    'DATABASE_LABEL',
    'DRILL_ADMISSION_LABEL',
    'DRILL_PLAYBOOK',
    'DRILL_POLICY',
    'DRILL_USER',
    'PLUGIN',
    'SIDECAR_RESOURCES',
    'STATUS_PORT',
    'Database',
    'Drill',
    'Empty',
    'ExtensionImage',
    'ManagedExtension',
    'Origin',
    'OwnArchive',
    'barman_schedule',
    'database',
    'drill_admission',
    'drill_job',
    'recovery_window',
)

#: The Barman Cloud plugin, by the name a `Cluster` and a `ScheduledBackup`
#: name it under.
PLUGIN = 'barman-cloud.cloudnative-pg.io'

#: The label every pod of a database carries, with the database's name: its
#: instances and the drill's recovered instance, through `inheritedMetadata`.
#: What the operator's reach selects.
DATABASE_LABEL = f'{conventions.LABEL_DOMAIN}/database'

#: The admission policy that holds the name, labels, annotations and
#: `inheritedMetadata` of every database drill's cluster to the drill's
#: manifest, and its one binding, which shares its name (`drill_admission`).
DRILL_POLICY = 'database-restore-drill'

#: The label a database's drill admission parameters carry, with the
#: database's name: what the binding of `DRILL_POLICY` selects them by, in
#: the namespace of the request it judges.
DRILL_ADMISSION_LABEL = f'{conventions.LABEL_DOMAIN}/restore-drill'

#: The instance manager's port, where the operator reads each instance's
#: status: "The operator needs to communicate to each instance on TCP port
#: 8000" (CloudNativePG's `docs/src/security.md`, "Network Policies", at
#: v1.31.0).
STATUS_PORT = 8000

#: The port the operator's Services of a database serve it on.
_PORT = 5432

#: The namespace's declaration of its API clients: the instance manager in
#: each instance keeps its `Cluster`'s status, and the drill drives a cluster
#: of its own (CloudNativePG's `docs/src/security.md`, "Calls to the API
#: server made by the instance manager").
API_CLIENTS = ApiClients(
    reason="a database's instances keep their cluster's status, and its restore drill recovers a cluster of its own"
)

#: The user and group the drill's pod runs as: `nobody`. The image names no
#: user, and the pod writes nothing but its own scratch directory.
DRILL_USER = 65534

#: A drill monthly, on the first of the month, at operations.md §4's cadence.
#: Its period is the longest month, so a drill that succeeds on the first of
#: every month is never reported stale.
_DRILL_SCHEDULE = '0 4 1 * *'
_DRILL_PERIOD = dt.timedelta(days=31)
#: A run recovers a throwaway cluster from the newest base backup and the WAL
#: after it, so it is cut off at an hour; a run the controller could not start
#: within the hour is left to the next month's.
_DRILL_DEADLINE = dt.timedelta(hours=1)
_DRILL_STARTING_DEADLINE = dt.timedelta(hours=1)
#: Where the response to a drill's alerts is written.
DRILL_PLAYBOOK = Citation('docs/operations.md', '9.1')
#: What the drill keeps of its deadline for its checks and its teardown, past
#: the wait for the recovered cluster.
_DRILL_CHECKS = dt.timedelta(minutes=10)

#: Where and over what the readings the bases below state, and quote, were
#: taken.
_READ_IN = "this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`"
_READ_OVER = '2026-12-06 08:17Z to 2026-12-09 08:17Z'

#: What the drill's pod asks for and is held to: one `kubectl` at a time,
#: under the interpreter that runs the drill.
_DRILL_RESOURCES = Resources(
    Memory(request=64, limit=256),
    Cpu(request=50, limit=500),
    Estimate(
        f'no drill has run on either cluster: it runs on the first of a month, which {_READ_OVER} does not hold. '
        "The figures bound one `kubectl` and the interpreter, and the first drill's run is their reading"
    ),
)

#: Where the drill's ConfigMap is mounted, and its scratch directory, which
#: is also its `HOME`, where `kubectl` keeps its cache.
_DRILL_DIR = '/drill'
_SCRATCH_DIR = '/scratch'
_DRILL_SCRIPT = 'drill.py'
#: The interpreter the drill runs under, the drill image's own.
_PYTHON = '/usr/bin/python3'
_DRILL_MANIFEST = 'cluster.json'

#: What a database's name takes to name its drill's CronJob, and the
#: service account the drill runs as, which `DRILL_POLICY` matches by it.
_DRILL_SUFFIX = '-restore-drill'
#: The user name of a service account, ahead of `<namespace>:<name>`: "the
#: service account username, system:serviceaccount:(NAMESPACE):(SERVICEACCOUNT)"
#: (Kubernetes' `docs/reference/access-authn-authz/authentication.md`).
_SERVICE_ACCOUNT_USER = 'system:serviceaccount:'
#: What a drill's cluster carries that reaches the pods the operator starts
#: for it, each held exactly to the drill's manifest by `DRILL_POLICY`: the
#: parameter's key, and its path in the `Cluster`. The operator copies
#: `inheritedMetadata` onto every pod, and the `Cluster`'s own labels and
#: annotations onto them by the patterns its `INHERITED_LABELS` and
#: `INHERITED_ANNOTATIONS` name (CloudNativePG's `docs/src/operator_conf.md`);
#: and it applies the `Cluster`'s `cnpg.io/podPatch` annotation to each
#: instance pod as a JSON patch, which writes the pod's labels as freely as
#: `inheritedMetadata` does (`buildInstance` in CloudNativePG's
#: `pkg/specs/pods.go`, at v1.31.0).
_HELD: Mapping[str, tuple[str, ...]] = {
    'labels': ('metadata', 'labels'),
    'annotations': ('metadata', 'annotations'),
    'inheritedLabels': ('spec', 'inheritedMetadata', 'labels'),
    'inheritedAnnotations': ('spec', 'inheritedMetadata', 'annotations'),
}
#: The annotation client-side `kubectl apply` writes the configuration it
#: applied under, which the drill's apply of its manifest therefore carries.
_LAST_APPLIED = 'kubectl.kubernetes.io/last-applied-configuration'
#: What a held map may carry beside the manifest's own entries, by its key in
#: `_HELD`: the annotation the drill's own `kubectl apply` writes, with any
#: value. CloudNativePG's defaulting webhook, which runs before the policy,
#: writes no annotation and no label (`api/v1/cluster_defaults.go`, at
#: v1.31.0).
_TOLERATED: Mapping[str, tuple[str, ...]] = {'annotations': (_LAST_APPLIED,)}

#: The name a cluster that recovers from the database's own archive gives it.
_ARCHIVE_SOURCE = 'backup'

#: The key the bucket's Secret carries beside the writer key's halves: the
#: account's region, which the archiver signs its requests for.
_REGION_KEY = 'AWS_REGION'

#: A name the drill's checks may hold in SQL: a plain identifier.
_IDENTIFIER = re.compile(r'[a-z_][a-z0-9_]*', re.IGNORECASE)

#: A Barman archive server name when set explicitly: a lowercase RFC 1123 label,
#: matching CloudNativePG's `serverName` conventions and safe as a single S3
#: path segment.
_SERVER_NAME = re.compile(r'[a-z0-9](?:[-a-z0-9]*[a-z0-9])?')
_SERVER_NAME_MAX = 63

#: An `ImageVolume` extension name as CloudNativePG's `ExtensionConfiguration`
#: validates it (at v1.31.0): lowercase alphanumeric, `-` or `_`, starting and
#: ending with alphanumeric, at most 59 characters so the operator's prefix
#: stays within Kubernetes' 63-character Volume name cap.
_EXTENSION_IMAGE_NAME = re.compile(r'[a-z0-9](?:[-a-z0-9_]*[a-z0-9])?')
_EXTENSION_IMAGE_NAME_MAX = 59

#: A PostgreSQL extension name for a declarative CNPG `Database` resource:
#: lowercase ASCII starting with a letter, carrying digits, `_` or `-` (such as
#: `uuid-ossp`), with no whitespace or quotes.
_MANAGED_EXTENSION_NAME = re.compile(r'[a-z][a-z0-9_-]*')
#: A non-empty extension version string containing no whitespace.
_EXTENSION_VERSION = re.compile(r'\S+')

#: The drill's script, run by the drill image's `python3` (`restore_drill`).
_DRILL_PY = templates.load('kluster.components.apps', 'restore_drill.py')

#: What the Barman Cloud plugin's sidecar asks for and is held to, in every
#: instance and every recovery. It runs at about 12 MiB, and a base backup
#: raises its resident memory to about 155 MiB, under the limit. The request
#: is its working set's p99 over the soak, 15.7 MiB rounded up, what it runs
#: at; the limit covers a base backup's burst, whose working set peaked at
#: 163.0 MiB. Its CPU is light between uploads; the limit bounds an upload.
SIDECAR_RESOURCES = Resources(
    Memory(request=16, limit=256),
    Cpu(
        request=10,
        limit=250,
        reason=(
            "its throttled periods are its uploads' bursts, of WAL and of base backups. Its busiest five minutes "
            'averaged 0.0098 cores, under 3 CPU-seconds, which at the 250m limit take at most 12 of those 300 '
            'seconds, so an upload is stretched by seconds, and the throttling is no reason for a higher limit'
        ),
    ),
    Measured(
        working_set=163.0,
        memory_limit=256,
        cpu=0.0098,
        cpu_limit=250,
        throttled=38.4,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window=_READ_OVER,
        source=_READ_IN,
        start=Start.bounded(
            binary=76.4,
            heap=10.5,
            cpu_limit=250,
            seconds=2,
            nodes=(NodeClass.WORKER,),
            window=29,
            source=(
                "the start of the sidecar of splitpro's instance on the worker at 2026-12-10 13:36Z, timed to the "
                "start of the database's container, which waits on the sidecar's startup probe"
            ),
        ),
        note=(
            'the reading is the sidecar of the instance in the `splitpro` namespace, whose architecture keeps it to '
            "the worker. No reading covers a control plane, where an `arm64` database's instance would run, and "
            'where the 250m limit is an eighth of the two cores; nor a recovery, which fetches the WAL it replays '
            'through the sidecar'
        ),
    ),
)

#: What the S3 client in the plugin's sidecar is told of a request the store
#: does not answer: a layer for what CloudNativePG lacks.
#:
#: CloudNativePG gives PostgreSQL one answer for a WAL file that could not be
#: fetched and for one that does not exist
#: (cloudnative-pg/cloudnative-pg#12106), and PostgreSQL takes it for the
#: archive's end. So one failed fetch ends a recovery early, as a healthy
#: database that holds less than its archive (cluster/storage.md §5). Barman
#: sets no retries of its own, so its client reads these two, and asks a store
#: that does not answer again.
#:
#: -   **How long**: thirty tries, each wait random up to a bound that
#:     doubles from a second to 20, so about four minutes, and over three in
#:     ninety-nine fetches of a hundred. Told nothing, the client gives up
#:     within 15 seconds. Either is longer by a minute for each try the store
#:     takes and never answers. A file that does not exist is an answer, so
#:     the archive's end costs nothing more.
#: -   **What it does not reach**: a file cut off while it comes down. Barman
#:     reads the body itself, outside the client's tries, and asks for it
#:     once, so that ends a recovery early at any number of tries. Reading how
#:     far each recovery came stands for it (operations.md §3.8).
#: -   **What it does not reach alone**: a download the store answers with a
#:     `5xx`, which is tried again only beside `_STORE_CHECKSUMS`.
#: -   **What else it reaches**: barman's every call to the store, the
#:     uploads of WAL and of base backups among them. While the store is
#:     away, a failed upload is reported that much later, and a stop of the
#:     instance ends by `_STOP_SECONDS`, also where the store refuses the
#:     connection and the archiver's tries would else end within a minute.
#:
#: The layer is this constant, the `env` of `_sidecar` with the clause in its
#: docstring, the two constants below, the clause on the sidecar in this
#: module's docstring, the two cases of `tests/test_cnpg_layers.py` on the
#: releases read, the two sentences on the asking again and the one on this
#: layer in cluster/storage.md §5, and the time of a store that does not answer
#: in operations.md §3.8 ("A recovery that keeps failing"). Removed once
#: CloudNativePG stops a recovery on a fetch that failed, or tries it again
#: itself.
_STORE_RETRIES: Mapping[str, str] = {'AWS_RETRY_MODE': 'standard', 'AWS_MAX_ATTEMPTS': '30'}

#: What the S3 client in the plugin's sidecar is told of checksums: to ask the
#: store for none with a download. A layer for a defect of `botocore`.
#:
#: Left to itself, the client asks for the checksum of each file it downloads.
#: A store that puts one on a `5xx` as well has the client fail where it should
#: try again, whatever `_STORE_RETRIES` says: `'StreamingChecksumBody' object
#: has no attribute 'strip'` (boto/boto3#4754, closed as not planned). In
#: barman, one such answer
#:
#: -   ends a recovery early at a WAL file, as a file that does not exist does;
#: -   leaves a base backup out of the list of the archive, whose `backup.info`
#:     it was, and the command still succeeds. The plugin then deletes that
#:     base backup's `Backup` object and sets the archive's last success back,
#:     and a recovery starts from an older base backup, or fails where there is
#:     no other;
#: -   fails a restore of a base backup.
#:
#: **The defect deletes no file of the archive.** barman removes nothing by
#: retention unless it has read every base backup's `backup.info`, in the same
#: command.
#:
#: **What is given up** is the check of `backup.info`, a few hundred bytes of
#: text: a value damaged in the store itself is read as it stands. The
#: retention reads it too: a damaged `end_time` can have it delete every older
#: base backup and its WAL, which the bucket keeps as hidden versions for
#: `conventions.BACKUP_VERSION_RETENTION_DAYS`. Nothing else loses a check. A
#: WAL file is stored with a checksum in each block, which its decompression
#: verifies, and barman reads a base backup without reaching the point where
#: the client compares. A file cut short is still an error, TLS covers the way
#: here, and the checksum an upload carries is another setting
#: (`AWS_REQUEST_CHECKSUM_CALCULATION`), which the defect does not touch.
#:
#: The layer is this constant, its part in the `env` of `_sidecar` with the
#: clause in its docstring, the clause on it in this module's docstring, the
#: item on it beside `_STORE_RETRIES`, the sentence on it in cluster/storage.md
#: §5, the cases of `tests/test_apps_database.py` on a store's `5xx`, and the
#: image they run, `BARMAN_CLOUD_SIDECAR`, with the case on it and the first
#: sentence of `PLUGIN_TO_READ` in `tests/test_cnpg_layers.py`. Removed once
#: `test_the_sidecars_client_still_fails_at_a_5xx_that_carries_a_checksum`
#: is red.
_STORE_CHECKSUMS: Mapping[str, str] = {'AWS_RESPONSE_CHECKSUM_VALIDATION': 'when_required'}

#: How long a stop of the instance is given, in seconds, before it is killed.
#: Its last step waits until the archiver has handed over the segments that are
#: left: seconds while the store answers, and for as long as the operator
#: allows where the store swallows what it is sent, with the database closed to
#: every connection. The operator allows half an hour, so that the archive or a
#: standby holds the end before the instance is gone
#: (cloudnative-pg/cloudnative-pg#11263). Here that wait buys nothing:
#:
#: -   the database is one instance, so no standby takes the end over, and
#:     nobody serves meanwhile;
#: -   its next start is on the same claim, and archives what was left;
#: -   a claim that is given up on purpose has its archive read first, up to
#:     the last segment (operations.md §3.8). A move to a new PostgreSQL major
#:     takes the same reading, since its next start is on a new data directory.
#:
#: The data directory is shut down ahead of that step, so a kill there loses no
#: row and leaves no crash recovery. On PostgreSQL 19 it loses the cumulative
#: statistics (`pg_stat_user_tables`, `pg_stat_archiver`), which begin anew.
#: Of the two minutes, one is for the checkpoint and one for the archiver.
_STOP_SECONDS = 120

#: The releases `_STORE_RETRIES` was read at, each by the version of the chart
#: that installs it, which `tests/test_cnpg_layers.py` holds the charts' pins
#: to: CloudNativePG's, whose defect it answers, and the plugin's, whose
#: sidecar carries the client and so decides how long the tries last.
CNPG_READ: Mapping[str, str] = {'0.30.0': 'CloudNativePG v1.31.0'}
BARMAN_PLUGIN_READ: Mapping[str, str] = {'0.9.0': 'plugin-barman-cloud v0.16.0'}


def drill_job(namespace: str, name: str) -> ScheduledJob:
    """A database's drill as the scheduled-job family reads it: its CronJob, its cadence, its deadlines and its playbook."""
    return ScheduledJob(
        alert='DatabaseRestoreDrill',
        does='数据库恢复演练',
        means='无法确认这个数据库的备份真能恢复。',
        namespace=namespace,
        cronjob=f'{name}{_DRILL_SUFFIX}',
        period=_DRILL_PERIOD,
        deadline=_DRILL_DEADLINE,
        starting_deadline=_DRILL_STARTING_DEADLINE,
        playbook=DRILL_PLAYBOOK,
    )


def barman_schedule(retention: conventions.RetentionClass) -> str:
    """A retention class's schedule as a `ScheduledBackup` reads it, with a seconds field ahead of the cron line's.

    Its schedule "does not follow the same format used in Kubernetes
    CronJobs as it includes an additional seconds specifier" (the definition
    of `ScheduledBackup.spec.schedule`).
    """
    return f'0 {retention.schedule}'


def recovery_window(retention: conventions.RetentionClass) -> str:
    """A retention class as barman keeps backups: a recovery window as deep as the class's deepest tier.

    barman keeps every backup inside its window and thins nothing, so the
    window is how far back the class reaches, in the unit of its deepest
    tier: `12m` for a year of monthlies, `4w` for four weeklies, `30d` for
    thirty dailies. A class reaching back only hours keeps a day.
    """
    if retention.monthly:
        return f'{retention.monthly}m'
    if retention.weekly:
        return f'{retention.weekly}w'
    if retention.daily:
        return f'{retention.daily}d'
    if retention.hourly:
        return '1d'
    raise ValueError(f'the retention class {retention.name!r} keeps nothing')


@dataclass(frozen=True, kw_only=True)
class Empty:
    """A database that starts from nothing: `initdb`, with the application's database and its owner."""

    application_sql: Sequence[str] = ()
    """What `initdb` runs in the application's database, as the superuser."""


@dataclass(frozen=True, kw_only=True)
class OwnArchive:
    """A database that recovers from the archive it writes: the standing form, from its first completed base backup on.

    Over an archive that holds no base backup the recovery fails and the
    database never starts, so nothing empty is served in its place. A
    recovery the store fails partway starts with less than the archive
    holds and reports nothing, so how far it came is read
    (cluster/storage.md §5).
    """


#: What a database starts from each time its `Cluster` is made.
type Origin = Empty | OwnArchive


@dataclass(frozen=True, kw_only=True)
class Drill:
    """What the restore drill checks on the recovered database, beside its having left recovery."""

    table: str
    """A table of the application's that holds rows on any database in use."""
    extensions: Sequence[str] = ()
    """The extensions the application needs, each present once recovered."""


@dataclass(frozen=True)
class ExtensionImage:
    """One PostgreSQL extension OCI image mounted into instances as a Kubernetes `ImageVolume`."""

    name: str
    """The extension's name under `spec.postgresql.extensions`."""
    image: ImagePin
    """The pinned OCI image holding the extension's control files and shared libraries."""

    def __post_init__(self) -> None:
        if len(self.name) > _EXTENSION_IMAGE_NAME_MAX or _EXTENSION_IMAGE_NAME.fullmatch(self.name) is None:
            raise ValueError(
                f'extension image name {self.name!r} must be lowercase alphanumeric, `_` or `-`, '
                f'start and end with alphanumeric, and be at most {_EXTENSION_IMAGE_NAME_MAX} characters'
            )


@dataclass(frozen=True)
class ManagedExtension:
    """One PostgreSQL extension declared on a CNPG `Database` resource."""

    name: str
    """The SQL extension name as `CREATE EXTENSION` takes it."""
    version: str | None = None
    """The extension version to hold, or `None` for the control file's default."""

    def __post_init__(self) -> None:
        if _MANAGED_EXTENSION_NAME.fullmatch(self.name) is None:
            raise ValueError(
                f'managed extension name {self.name!r} must start with a lowercase letter and carry only '
                'lowercase letters, digits, `_` or `-`'
            )
        if self.version is not None and _EXTENSION_VERSION.fullmatch(self.version) is None:
            raise ValueError(f'managed extension {self.name!r} has invalid version {self.version!r}')


@dataclass(frozen=True, kw_only=True)
class Database:
    """How an application reaches a database: what CloudNativePG names after its `Cluster`."""

    host: str
    """Its read-write Service, whose endpoint is the ready primary alone."""
    port: int
    owner_secret: str
    """The Secret of the owner's credential, which the operator writes."""


def database(
    resource_name: str,
    name: str,
    size: int,
    retention: conventions.RetentionClass,
    *,
    namespace: str,
    image: ImagePin,
    dbname: str,
    origin: Origin,
    architecture: Architecture,
    resources: Resources,
    constraints: Constraints,
    writer_key: Ciphertext,
    drill: Drill,
    drill_image: ImagePin,
    server_name: str | None = None,
    shared_preload_libraries: Sequence[str] = (),
    parameters: Mapping[str, str] | None = None,
    owner_memberships: Sequence[str] = (),
    extensions: Sequence[ExtensionImage] = (),
    managed_extensions: Sequence[ManagedExtension] = (),
    opts: pulumi.ResourceOptions | None = None,
) -> Database:
    """One database instance, started from its origin, archived to the databases' bucket by its class, and drilled.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The `Cluster`'s name, which its Services, every object beside
        it and the default of its archive's server name are derived from.
    :param size: The instance's claim, in GiB, which holds its data and its
        WAL.
    :param retention: The retention class its base backups are scheduled
        and kept by (`barman_schedule`, `recovery_window`).
    :param namespace: The application's namespace, which the archive's path
        is under and which declares `API_CLIENTS`; the caller's `opts`
        carries the dependency on the Namespace resource, since this is a
        plain name.
    :param image: The operand, the image every instance runs, the drill's
        recovered one included.
    :param dbname: The application's database, and its owner.
    :param origin: What the database starts from when its `Cluster` is made.
    :param architecture: The architecture its data directory is written on,
        for the database's life: the nodes the instance and the drill's
        recovered instance are held to.
    :param resources: The instance's requests and limits, which the drill's
        recovered instance takes too.
    :param constraints: The application's constraints on the nodes the
        instance, the drill's recovered instance and the drill's pod run on;
        both instances compose the architecture into them, and the
        database's its claim's hold.
    :param writer_key: The ciphertext of the namespace's sealed writer key of
        the barman family, as the program read it
        (`kluster.lib.k8s.sealed_ciphertext` over
        `conventions.sealed.writer_key(namespace, BackupFamily.BARMAN)`),
        refused unless it was read for that row.
    :param drill: What the restore drill checks once the database recovered.
    :param drill_image: The image the drill runs in, whose `python3` runs its
        script and whose `kubectl` it calls.
    :param server_name: The Barman archive's server name under the namespace's
        path, defaulting to `name` when `None`. Must be a lowercase RFC 1123
        label of at most 63 characters when given.
    :param shared_preload_libraries: The libraries every instance preloads,
        which its extensions need.
    :param parameters: PostgreSQL's settings beside the operator's own.
    :param owner_memberships: The roles that the database's owner is a member
        of, such as PostgreSQL's own `pg_read_all_settings`, which the
        operator grants on the running database. The owner is otherwise as
        `initdb` makes it, its credential included.
    :param extensions: OCI extension images (`ExtensionImage`) mounted into
        every instance — the drill's recovered instance included — via
        CloudNativePG's `ImageVolume` support (`spec.postgresql.extensions`).
    :param managed_extensions: PostgreSQL extensions (`ManagedExtension`)
        reconciled declaratively through a protected CNPG `Database` resource
        (`ensure: present`, `databaseReclaimPolicy: retain`). When empty, no
        `Database` resource is declared.
    """
    if size < 1:
        raise ValueError(f'{resource_name}: a database is at least 1 GiB, and {name!r} asks for {size}')
    if server_name is not None and (len(server_name) > _SERVER_NAME_MAX or _SERVER_NAME.fullmatch(server_name) is None):
        raise ValueError(
            f'{resource_name}: server_name {server_name!r} must be a lowercase RFC 1123 label '
            f'of at most {_SERVER_NAME_MAX} characters'
        )
    archive_name = name if server_name is None else server_name
    # The drill's query holds the table's name between double quotes, and its
    # list of extensions is split at whitespace.
    for identifier in (drill.table, *drill.extensions):
        if not _IDENTIFIER.fullmatch(identifier):
            raise ValueError(f'{resource_name}: the drill checks {identifier!r}, which is no plain SQL name')
    seen_extensions: dict[str, str] = {}
    for ext in extensions:
        sanitized = ext.name.replace('_', '-')
        if sanitized in seen_extensions:
            raise ValueError(
                f'{resource_name}: extension images {seen_extensions[sanitized]!r} and {ext.name!r} '
                f'collide as {sanitized!r} once `_` is mapped to `-`'
            )
        seen_extensions[sanitized] = ext.name
    seen_managed: set[str] = set()
    for managed in managed_extensions:
        if managed.name in seen_managed:
            raise ValueError(f'{resource_name}: duplicate managed extension {managed.name!r}')
        seen_managed.add(managed.name)

    labels = {**conventions.API_CLIENT_LABEL, DATABASE_LABEL: name}
    instance = _Instance(
        image=str(image),
        size=size,
        resources=resources,
        constraints=constraints
        & on_architecture(
            architecture, f'the data directory of {name!r} is written on {architecture}, which reads it alone'
        ),
        labels=labels,
        shared_preload_libraries=tuple(shared_preload_libraries),
        parameters=dict(parameters or {}),
        extensions=tuple(extensions),
    )
    job = drill_job(namespace, name)
    manifest = _drill_manifest(
        name,
        instance,
        dbname=dbname,
        namespace=namespace,
        priority_class_name=constraints.priority_class_name,
        server_name=archive_name,
    )
    admitted = _drill_parameters(resource_name, manifest, account=f'{_SERVICE_ACCOUNT_USER}{namespace}:{job.cronjob}')

    credential = _credential(resource_name, name, namespace=namespace, writer_key=writer_key, opts=opts)
    store = _store(resource_name, name, retention, namespace=namespace, opts=opts)
    start = _start(name, origin, dbname=dbname, server_name=archive_name)
    # The instance's claim keeps it to the node it is bound on; the drill's
    # recovered instance has a fresh claim each run, which keeps it nowhere.
    held = instance.constraints & kept(
        Keeper.VOLUME, f"the instance's claim of {name!r} is bound on the node it is first placed on"
    )
    rendered = resources.rendered()
    cluster = crds.postgresql.v1.Cluster(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=name, namespace=namespace, annotations=start.annotations),
        spec=crds.postgresql.v1.ClusterSpecArgs(
            instances=1,
            # No disruption budget: over one instance it refuses every
            # eviction, so a drain of the node hangs, and it protects
            # nothing the archive does not.
            enable_pdb=False,
            stop_delay=_STOP_SECONDS,
            image_name=instance.image,
            storage=crds.postgresql.v1.ClusterSpecStorageArgs(storage_class=conventions.SC_LOCAL, size=f'{size}Gi'),
            resources=crds.postgresql.v1.ClusterSpecResourcesArgs(
                requests=rendered['requests'], limits=rendered['limits']
            ),
            affinity=_as_given(_affinity(held)),
            priority_class_name=held.priority_class_name,
            inherited_metadata=crds.postgresql.v1.ClusterSpecInheritedMetadataArgs(
                labels=labels, annotations=dict(conventions.ETCD_DISK_WRITER.pod_annotation)
            ),
            postgresql=_postgresql(instance),
            managed=_owner(dbname, owner_memberships),
            bootstrap=start.bootstrap,
            external_clusters=start.external_clusters,
            plugins=[
                crds.postgresql.v1.ClusterSpecPluginsArgs(
                    name=PLUGIN,
                    is_wal_archiver=True,
                    parameters={'barmanObjectName': _store_name(name), 'serverName': archive_name},
                )
            ],
        ),
        opts=pulumi.ResourceOptions.merge(
            opts,
            # Protected, as every data-bearing resource is (storage.md §3.3):
            # its claim goes with it, under a class that reclaims `Delete`.
            pulumi.ResourceOptions(protect=True, depends_on=[credential, store]),
        ),
    )
    if managed_extensions:
        b = crds.postgresql.v1
        _ = b.Database(
            f'{resource_name}-db',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{name}-{dbname}', namespace=namespace),
            spec=b.DatabaseSpecArgs(
                cluster=b.DatabaseSpecClusterArgs(name=name),
                name=dbname,
                owner=dbname,
                ensure='present',
                database_reclaim_policy='retain',
                extensions=[
                    b.DatabaseSpecExtensionsArgs(name=managed.name, ensure='present', version=managed.version)
                    for managed in managed_extensions
                ],
            ),
            opts=pulumi.ResourceOptions.merge(
                opts,
                # Protected alongside its `Cluster` (`databaseReclaimPolicy:
                # retain` keeps PostgreSQL's database if the CRD object is
                # removed, and `protect=True` guards declarative extension
                # management against accidental deletion).
                pulumi.ResourceOptions(protect=True, depends_on=[cluster]),
            ),
        )
    _ = crds.postgresql.v1.ScheduledBackup(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=name, namespace=namespace, labels={conventions.RETENTION_LABEL: retention.name}
        ),
        spec=crds.postgresql.v1.ScheduledBackupSpecArgs(
            schedule=barman_schedule(retention),
            # A new archive holds WAL and no base backup until the first one,
            # and WAL alone restores nothing.
            immediate=True,
            backup_owner_reference='self',
            method='plugin',
            plugin_configuration=crds.postgresql.v1.ScheduledBackupSpecPluginConfigurationArgs(name=PLUGIN),
            cluster=crds.postgresql.v1.ScheduledBackupSpecClusterArgs(name=name),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[cluster])),
    )
    _ = _operator_reach(resource_name, name, namespace=namespace, opts=opts)
    _drill(
        resource_name,
        name,
        job,
        drill,
        manifest,
        admitted,
        image=drill_image,
        dbname=dbname,
        server_name=archive_name,
        constraints=constraints,
        opts=opts,
    )
    _ = operator_object(
        f'{resource_name}-restore-drill',
        kind='VMRule',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace),
        spec={'groups': [rule_group_spec(RuleGroup(job.cronjob, scheduled_job_rules(job)))]},
        opts=opts,
    )
    return Database(host=f'{name}-rw', port=_PORT, owner_secret=f'{name}-app')


@dataclass(frozen=True, kw_only=True)
class _Instance:
    """What a database's instance and the drill's recovered instance share, so the recovered one starts as it does."""

    image: str
    size: int
    resources: Resources
    constraints: Constraints
    """The application's constraints and the database's architecture, which both instances state; the database's composes its claim's hold in."""
    labels: Mapping[str, str]
    shared_preload_libraries: tuple[str, ...]
    parameters: Mapping[str, str]
    extensions: tuple[ExtensionImage, ...] = ()


def _as_given(value: Mapping[str, Any] | None) -> Any:
    """Kubernetes' own JSON, which the provider sends as it is, in place of the SDK's type for it."""
    return None if value is None else dict(value)


def _affinity(constraints: Constraints) -> dict[str, Any] | None:
    """A `Cluster`'s `affinity`, as JSON: the node affinity and the tolerations `constraints` render, none where they render neither."""
    fields = constraints.pod_fields_json()
    affinity = {
        **cast('dict[str, Any]', fields.get('affinity', {})),
        **({'tolerations': fields['tolerations']} if 'tolerations' in fields else {}),
    }
    return affinity or None


def _owner(name: str, memberships: Sequence[str]) -> crds.postgresql.v1.ClusterSpecManagedArgs | None:
    """The owner with its memberships, or `None` where it has none.

    The operator sets every attribute it is given and takes PostgreSQL's
    default for the rest, so the one that `initdb` gives an owner beside the
    defaults, the login, is stated. It leaves the password of a role that
    names no Secret for one as it is.
    """
    if not memberships:
        return None
    b = crds.postgresql.v1
    return b.ClusterSpecManagedArgs(
        roles=[b.ClusterSpecManagedRolesArgs(name=name, ensure='present', login=True, in_roles=list(memberships))]
    )


def _postgresql(instance: _Instance) -> crds.postgresql.v1.ClusterSpecPostgresqlArgs | None:
    if not instance.shared_preload_libraries and not instance.parameters and not instance.extensions:
        return None
    b = crds.postgresql.v1
    return b.ClusterSpecPostgresqlArgs(
        shared_preload_libraries=list(instance.shared_preload_libraries) or None,
        parameters=dict(instance.parameters) or None,
        extensions=[
            b.ClusterSpecPostgresqlExtensionsArgs(
                name=ext.name, image=b.ClusterSpecPostgresqlExtensionsImageArgs(reference=str(ext.image))
            )
            for ext in instance.extensions
        ]
        or None,
    )


@dataclass(frozen=True, kw_only=True)
class _Start:
    """What a database's origin gives its `Cluster`."""

    bootstrap: crds.postgresql.v1.ClusterSpecBootstrapArgs
    external_clusters: Sequence[Any] | None = None
    """What the bootstrap recovers from (`_own_archive`)."""
    annotations: Mapping[str, str] | None = None


def _start(name: str, origin: Origin, *, dbname: str, server_name: str) -> _Start:
    b = crds.postgresql.v1
    match origin:
        case Empty():
            return _Start(
                bootstrap=b.ClusterSpecBootstrapArgs(
                    initdb=b.ClusterSpecBootstrapInitdbArgs(
                        database=dbname,
                        owner=dbname,
                        post_init_application_sql=list(origin.application_sql) or None,
                    )
                )
            )
        case OwnArchive():
            return _Start(
                bootstrap=b.ClusterSpecBootstrapArgs(
                    recovery=b.ClusterSpecBootstrapRecoveryArgs(source=_ARCHIVE_SOURCE, database=dbname, owner=dbname)
                ),
                external_clusters=[_as_given(_own_archive(name, server_name=server_name))],
                # "the operator disables the check that ensures that the WAL
                # archive is empty before writing data" (CloudNativePG's
                # `docs/src/labels_annotations.md`, at v1.31.0). The archive
                # it recovers from is the one it goes on writing, which is
                # never empty, so the check would refuse every recovery. A
                # land keeps it: an archive already at its path is another
                # database's history, which its own would mix with.
                annotations={'cnpg.io/skipEmptyWalArchiveCheck': 'enabled'},
            )


def _own_archive(name: str, *, server_name: str) -> dict[str, Any]:
    """The database's own archive, read through the plugin, as a cluster recovers from it: the database made again, and its drill's."""
    return {
        'name': _ARCHIVE_SOURCE,
        'plugin': {'name': PLUGIN, 'parameters': {'barmanObjectName': _store_name(name), 'serverName': server_name}},
    }


def _store_name(name: str) -> str:
    """The `ObjectStore` of a database's archive in the bucket, and the Secret it reads its credential from."""
    return f'{name}-backup'


def _credential(
    resource_name: str,
    name: str,
    *,
    namespace: str,
    writer_key: Ciphertext,
    opts: pulumi.ResourceOptions | None,
) -> crds.bitnami.v1alpha1.SealedSecret:
    """The namespace's writer key, sealed namespace-wide, under the store's name, with the account's region beside it.

    Named for the store rather than for the value's row, so it is declared
    here rather than through `kluster.lib.k8s.sealed_value`; `writer_key` is
    refused unless it was read for the namespace's barman row
    (`Ciphertext.of`).
    """
    return sealed_secret(
        f'{resource_name}-credential',
        name=_store_name(name),
        namespace=namespace,
        encrypted_data=writer_key.of(conventions.sealed.writer_key(namespace, conventions.BackupFamily.BARMAN)),
        template=SecretTemplate(data={_REGION_KEY: conventions.B2_ACCOUNT.region}),
        scope=SealingScope.NAMESPACE_WIDE,
        opts=opts,
    )


def _secret_ref(cls: Any, secret: str, key: str) -> Any:
    return cls(name=secret, key=key)


def _sidecar() -> crds.barmancloud.v1.ObjectStoreSpecInstanceSidecarConfigurationArgs:
    """The plugin's sidecar in every pod that reads or writes a store: held to `SIDECAR_RESOURCES`, and told `_STORE_RETRIES` and `_STORE_CHECKSUMS`."""
    b = crds.barmancloud.v1
    rendered = SIDECAR_RESOURCES.rendered()
    return b.ObjectStoreSpecInstanceSidecarConfigurationArgs(
        env=[
            b.ObjectStoreSpecInstanceSidecarConfigurationEnvArgs(name=name, value=value)
            for name, value in {**_STORE_RETRIES, **_STORE_CHECKSUMS}.items()
        ],
        resources=b.ObjectStoreSpecInstanceSidecarConfigurationResourcesArgs(
            requests=rendered['requests'], limits=rendered['limits']
        ),
    )


def _store(
    resource_name: str,
    name: str,
    retention: conventions.RetentionClass,
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> crds.barmancloud.v1.ObjectStore:
    """The archive in the databases' bucket: the namespace's path of the barman layout, kept by the class's window, labelled with the class.

    The label is what the backup-freshness family reads the class of the
    store's last base backup from (`components.monitoring.custom_resources`).
    The destination is the namespace's directory, and each server name is a
    directory under it, so a server's archive is the `repo_path` of the
    namespace and the server name. The server name is the plugin's parameter
    on the `Cluster`, not the store's: the store's field is kept for its
    API's compatibility and "must always be left empty" (the plugin's
    `web/docs/parameters.md`).
    """
    b = crds.barmancloud.v1
    secret = _store_name(name)
    namespace_path = conventions.repo_path(conventions.BackupFamily.BARMAN, namespace).rstrip('/')
    return b.ObjectStore(
        f'{resource_name}-store',
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=secret, namespace=namespace, labels={conventions.RETENTION_LABEL: retention.name}
        ),
        spec=b.ObjectStoreSpecArgs(
            configuration=b.ObjectStoreSpecConfigurationArgs(
                destination_path=f's3://{conventions.BackupFamily.BARMAN.bucket}/{namespace_path}',
                endpoint_url=conventions.B2_ACCOUNT.s3_endpoint,
                s3_credentials=b.ObjectStoreSpecConfigurationS3CredentialsArgs(
                    access_key_id=_secret_ref(
                        b.ObjectStoreSpecConfigurationS3CredentialsAccessKeyIdArgs, secret, 'AWS_ACCESS_KEY_ID'
                    ),
                    secret_access_key=_secret_ref(
                        b.ObjectStoreSpecConfigurationS3CredentialsSecretAccessKeyArgs, secret, 'AWS_SECRET_ACCESS_KEY'
                    ),
                    region=_secret_ref(b.ObjectStoreSpecConfigurationS3CredentialsRegionArgs, secret, _REGION_KEY),
                ),
                wal=b.ObjectStoreSpecConfigurationWalArgs(compression='snappy'),
            ),
            retention_policy=recovery_window(retention),
            instance_sidecar_configuration=_sidecar(),
        ),
        opts=opts,
    )


def _operator_reach(
    resource_name: str, name: str, *, namespace: str, opts: pulumi.ResourceOptions | None
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The operator's namespace, admitted to the database's pods on the instance manager's port alone.

    The namespace's default-deny admits no other namespace, and the operator
    reads each instance's status there; its namespace runs the operator and
    its backup plugin, and nothing an application declares.
    """
    c = crds.cilium.v2
    return c.CiliumNetworkPolicy(
        f'{resource_name}-operator',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{name}-operator', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=f"Admit the database operator to the instances of {name!r} on the instance manager's port.",
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels={DATABASE_LABEL: name}),
            ingress=[
                c.CiliumNetworkPolicySpecIngressArgs(
                    from_endpoints=[
                        c.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                            match_labels={'io.kubernetes.pod.namespace': conventions.CNPG_NAMESPACE}
                        )
                    ],
                    to_ports=[
                        c.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[
                                c.CiliumNetworkPolicySpecIngressToPortsPortsArgs(port=str(STATUS_PORT), protocol='TCP')
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )


def _drill_name(name: str) -> str:
    """The throwaway cluster a database's drill recovers."""
    return f'{name}-drill'


def _drill_manifest(
    name: str,
    instance: _Instance,
    *,
    dbname: str,
    namespace: str,
    priority_class_name: str | None,
    server_name: str,
) -> dict[str, Any]:
    """The drill's recovered cluster: the database's instance, recovering from its archive, archiving nowhere.

    It recovers from the store the database archives to, under the
    database's server name, and has no WAL archiver: one would archive into
    an archive of its own, and a recovered cluster archiving under the
    database's server name would write over the database's. So it skips no
    check for an empty archive either. Its claim is of `local`, as the
    database's is: a class that reclaims `Delete`, which a drill's claim
    needs, since it is removed with the recovered cluster each run. It is held
    to the nodes the database's instance is, the architecture's included, and
    its priority is the application's constraints' alone
    (`priority_class_name`): at the held priority for its architecture, a
    drill would preempt a serving pod.
    """
    postgresql = {
        **(
            {'shared_preload_libraries': list(instance.shared_preload_libraries)}
            if instance.shared_preload_libraries
            else {}
        ),
        **({'parameters': dict(instance.parameters)} if instance.parameters else {}),
        **(
            {'extensions': [{'name': ext.name, 'image': {'reference': str(ext.image)}} for ext in instance.extensions]}
            if instance.extensions
            else {}
        ),
    }
    return {
        'apiVersion': 'postgresql.cnpg.io/v1',
        'kind': 'Cluster',
        'metadata': {'name': _drill_name(name), 'namespace': namespace},
        'spec': {
            'instances': 1,
            # No disruption budget, as the database has none: over one
            # instance it would hang a drain of the node for the whole run.
            'enablePDB': False,
            'imageName': instance.image,
            'storage': {'storageClass': conventions.SC_LOCAL, 'size': f'{instance.size}Gi'},
            'resources': instance.resources.rendered(),
            **({'affinity': affinity} if (affinity := _affinity(instance.constraints)) is not None else {}),
            **({'priorityClassName': priority_class_name} if priority_class_name is not None else {}),
            'inheritedMetadata': {
                'labels': dict(instance.labels),
                'annotations': dict(conventions.ETCD_DISK_WRITER.pod_annotation),
            },
            **({'postgresql': postgresql} if postgresql else {}),
            'bootstrap': {'recovery': {'source': _ARCHIVE_SOURCE, 'database': dbname, 'owner': dbname}},
            'externalClusters': [_own_archive(name, server_name=server_name)],
        },
    }


def _drill_rules(drill: str) -> list[k8s.rbac.v1.PolicyRuleArgs]:
    """What the drill's role allows in its namespace: its own cluster applied, waited for and removed, and `psql` in it.

    Every verb that changes or enters an object names the drill's own, the
    cluster and its one instance's pod, `<drill>-1` as the operator names
    it; `create` of a cluster cannot name one, since the object does not
    exist yet, so `DRILL_POLICY` holds the name, labels, annotations and
    `inheritedMetadata` of what it creates to the drill's manifest at
    admission (`drill_admission`). The cluster's claims go with it by the
    foreground cascade, as the operator's dependents, so the role holds no
    verb on claims.
    """

    def rule(
        group: str, kind: str, verbs: Sequence[str], names: Sequence[str] | None = None
    ) -> k8s.rbac.v1.PolicyRuleArgs:
        return k8s.rbac.v1.PolicyRuleArgs(
            api_groups=[group], resources=[kind], verbs=list(verbs), resource_names=list(names) if names else None
        )

    return [
        rule('postgresql.cnpg.io', 'clusters', ('get', 'list', 'watch')),
        rule('postgresql.cnpg.io', 'clusters', ('create',)),
        rule('postgresql.cnpg.io', 'clusters', ('patch', 'delete'), (drill,)),
        rule('', 'pods', ('get', 'list')),
        rule('', 'pods/exec', ('create',), (f'{drill}-1',)),
    ]


def _held(manifest: Mapping[str, Any], path: Sequence[str]) -> Mapping[str, str]:
    """The map at `path` in the drill's manifest, empty where the manifest sets none."""
    found: Any = manifest
    for key in path:
        found = found.get(key, {})
    return found


def _drill_parameters(resource_name: str, manifest: Mapping[str, Any], *, account: str) -> dict[str, str]:
    """What `DRILL_POLICY` holds `account` to, read off the drill's manifest.

    The account; the manifest's name; and each map `_HELD` names, as one
    `<key>=<value>` line per entry, since a `ConfigMap` holds strings and a
    label's key holds a `/`. A key holds no `=` and no newline, so a line's
    first `=` ends its key; an annotation's value may hold a newline, which
    a line cannot carry, so a held entry that does is refused here.
    """
    for key, path in _HELD.items():
        for entry, value in _held(manifest, path).items():
            if '\n' in value:
                raise ValueError(
                    f"{resource_name}: the drill's {'.'.join(path)}, its parameter {key!r}, holds {entry!r} "
                    'with a newline in its value, which a parameter line cannot carry'
                )
    return {
        'account': account,
        'name': manifest['metadata']['name'],
        **{
            key: '\n'.join(sorted(f'{label}={value}' for label, value in _held(manifest, path).items()))
            for key, path in _HELD.items()
        },
    }


def drill_admission(resource_name: str, *, opts: pulumi.ResourceOptions | None = None) -> None:
    """The policy that holds a drill's cluster's name, labels, annotations and `inheritedMetadata` to its manifest, and its binding.

    A drill's account creates `Cluster`s under any name, since `create`
    names no object, and patches its own. The policy judges every create
    and update of a `Cluster` by a service account named as a drill's
    (`_DRILL_SUFFIX`), against each `ConfigMap` labelled
    `DRILL_ADMISSION_LABEL` in the request's namespace: the parameters a
    database's shape derives from its drill's manifest. Under the
    parameters of the requesting account the cluster is admitted only by
    the manifest's name and with exactly its labels, annotations and
    `inheritedMetadata`, the maps `_HELD` names, beside the annotation
    `kubectl apply` writes (`_TOLERATED`); under another database's
    parameters the request is that database's no business. The binding
    ANDs every parameter it selects, so a namespace holding two databases
    holds each drill to its own manifest. The rest of the `Cluster`'s
    `spec` is not held (Aetf/kluster-ops#889).

    **It fails closed, on drills alone.** An expression that cannot be
    evaluated refuses the request (`failurePolicy: Fail`), and the drill
    fails, reported as any failed run is (operations.md §9.1). The match on
    the account's name keeps that to drills: every other writer of a
    `Cluster`, the operator and the program included, passes unjudged.

    **A namespace with no parameters is not judged.** The server looks the
    parameters up before it reads the match on the account, so parameters
    not found, were they refused, would refuse every writer of a `Cluster`
    there, the program's first create of a database among them, which
    nothing orders behind the parameters beside it. A drill runs only
    beside its parameters: the shape declares its CronJob behind them, and
    the drill's role holds no verb on a `ConfigMap`.
    """
    a = k8s.admissionregistration.v1
    requester = 'request.userInfo.username'

    def expected(key: str) -> str:
        return f"params.data.?{key}.orValue('').split('\\n').filter(entry, entry != '')"

    def actual(path: Sequence[str]) -> str:
        return f'object{"".join(f".?{key}" for key in path)}.orValue({{}})'

    def exact(key: str) -> str:
        """The map `key` holds the manifest's entries and no others, beside those `_TOLERATED` lets through."""
        held, wanted = f'variables.{key}', f'variables.{key}Expected'
        entry = f"k + '=' + {held}[k] in {wanted}"
        tolerated = _TOLERATED.get(key, ())
        if not tolerated:
            return f'!variables.drill || (size({held}) == size({wanted}) && {held}.all(k, {entry}))'
        listed = json.dumps(list(tolerated))
        return (
            f'!variables.drill || (size({held}.filter(k, !(k in {listed}))) == size({wanted})'
            f' && {held}.all(k, k in {listed} || {entry}))'
        )

    def held_message(key: str, path: Sequence[str]) -> str:
        beside = ''.join(f', beside {it}' for it in _TOLERATED.get(key, ()))
        return f"the restore drill's cluster carries its manifest's {'.'.join(path)}, exactly{beside}"

    variables = [
        a.VariableArgs(name='drill', expression=f'{requester} == params.data.account'),
        *(a.VariableArgs(name=key, expression=actual(path)) for key, path in _HELD.items()),
        *(a.VariableArgs(name=f'{key}Expected', expression=expected(key)) for key in _HELD),
    ]
    validations = [
        a.ValidationArgs(
            expression='!variables.drill || object.metadata.name == params.data.name',
            message_expression="'the restore drill creates ' + params.data.name + ' alone, not ' + object.metadata.name",
            reason='Forbidden',
        ),
        *(
            a.ValidationArgs(expression=exact(key), message=held_message(key, path), reason='Forbidden')
            for key, path in _HELD.items()
        ),
    ]
    policy = a.ValidatingAdmissionPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=DRILL_POLICY),
        spec=a.ValidatingAdmissionPolicySpecArgs(
            failure_policy='Fail',
            param_kind=a.ParamKindArgs(api_version='v1', kind='ConfigMap'),
            match_constraints=a.MatchResourcesArgs(
                resource_rules=[
                    a.NamedRuleWithOperationsArgs(
                        api_groups=['postgresql.cnpg.io'],
                        api_versions=['*'],
                        operations=['CREATE', 'UPDATE'],
                        resources=['clusters'],
                    )
                ]
            ),
            match_conditions=[
                a.MatchConditionArgs(
                    name='restore-drill-account',
                    expression=(
                        f"{requester}.startsWith('{_SERVICE_ACCOUNT_USER}') && {requester}.endsWith('{_DRILL_SUFFIX}')"
                    ),
                )
            ],
            variables=variables,
            validations=validations,
        ),
        opts=opts,
    )
    _ = a.ValidatingAdmissionPolicyBinding(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=DRILL_POLICY),
        spec=a.ValidatingAdmissionPolicyBindingSpecArgs(
            policy_name=DRILL_POLICY,
            validation_actions=['Deny'],
            # No namespace: the parameters are read in the request's own.
            # Parameters not found are let through, not refused: the API
            # server looks the parameters up before it evaluates the
            # policy's `matchConditions`, so `Deny` here refuses every
            # writer of a `Cluster` in a namespace with no parameters --
            # the program and the operator as well as a drill, and the
            # program's first create of a database, which nothing orders
            # behind its parameters, among them (measured on the
            # `kube-apiserver` the cluster runs, which
            # tests/test_apps_database.py runs). A drill runs only beside
            # its parameters.
            param_ref=a.ParamRefArgs(
                selector=k8s.meta.v1.LabelSelectorArgs(
                    match_expressions=[
                        k8s.meta.v1.LabelSelectorRequirementArgs(key=DRILL_ADMISSION_LABEL, operator='Exists')
                    ]
                ),
                parameter_not_found_action='Allow',
            ),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[policy])),
    )


def _drill(
    resource_name: str,
    name: str,
    job: ScheduledJob,
    drill: Drill,
    manifest: Mapping[str, Any],
    admitted: Mapping[str, str],
    *,
    image: ImagePin,
    dbname: str,
    server_name: str,
    constraints: Constraints,
    opts: pulumi.ResourceOptions | None,
) -> None:
    """The drill's CronJob, the ConfigMap holding its script and its cluster, the role it runs as, and its admission's parameters."""
    namespace = job.namespace
    resource = f'{resource_name}-restore-drill'
    metadata = k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace)
    files = immutable_config_map(
        resource,
        namespace=namespace,
        data={_DRILL_SCRIPT: _DRILL_PY, _DRILL_MANIFEST: json.dumps(manifest, indent=2, sort_keys=True)},
        opts=opts,
    )
    account = k8s.core.v1.ServiceAccount(resource, metadata=metadata, opts=opts)
    role = k8s.rbac.v1.Role(
        resource,
        metadata=metadata,
        rules=_drill_rules(_drill_name(name)),
        opts=opts,
    )
    binding = k8s.rbac.v1.RoleBinding(
        resource,
        metadata=metadata,
        role_ref=k8s.rbac.v1.RoleRefArgs(api_group='rbac.authorization.k8s.io', kind='Role', name=job.cronjob),
        subjects=[k8s.rbac.v1.SubjectArgs(kind='ServiceAccount', name=job.cronjob, namespace=namespace)],
        opts=opts,
    )
    parameters = k8s.core.v1.ConfigMap(
        f'{resource}-admission',
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=f'{job.cronjob}-admission', namespace=namespace, labels={DRILL_ADMISSION_LABEL: name}
        ),
        data=dict(admitted),
        opts=opts,
    )
    environment = {
        'NAMESPACE': namespace,
        'DRILL': _drill_name(name),
        'SERVER': server_name,
        'DATABASE': dbname,
        'TABLE': drill.table,
        'EXTENSIONS': ' '.join(drill.extensions),
        'MANIFEST': f'{_DRILL_DIR}/{_DRILL_MANIFEST}',
        'READY_TIMEOUT': str(int((job.deadline - _DRILL_CHECKS).total_seconds())),
        'HOME': _SCRATCH_DIR,
    }
    pod = k8s.core.v1.PodSpecArgs(
        service_account_name=job.cronjob,
        restart_policy='Never',
        **constraints.pod_fields(),
        security_context=restricted_pod(DRILL_USER),
        containers=[
            k8s.core.v1.ContainerArgs(
                name='drill',
                image=str(image),
                command=[_PYTHON, f'{_DRILL_DIR}/{_DRILL_SCRIPT}'],
                env=[k8s.core.v1.EnvVarArgs(name=key, value=value) for key, value in environment.items()],
                resources=_DRILL_RESOURCES.requirements(),
                security_context=restricted_container(),
                volume_mounts=[
                    k8s.core.v1.VolumeMountArgs(name='drill', mount_path=_DRILL_DIR, read_only=True),
                    k8s.core.v1.VolumeMountArgs(name='scratch', mount_path=_SCRATCH_DIR),
                ],
            )
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='drill',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=files.metadata.name, default_mode=0o444),
            ),
            k8s.core.v1.VolumeArgs(name='scratch', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi')),
        ],
    )
    starting = job.starting_deadline
    _ = k8s.batch.v1.CronJob(
        resource,
        metadata=metadata,
        spec=k8s.batch.v1.CronJobSpecArgs(
            schedule=_DRILL_SCHEDULE,
            concurrency_policy='Forbid',
            starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
            successful_jobs_history_limit=1,
            failed_jobs_history_limit=1,
            job_template=k8s.batch.v1.JobTemplateSpecArgs(
                spec=k8s.batch.v1.JobSpecArgs(
                    # A failed drill is reported, not retried behind the alert.
                    backoff_limit=0,
                    active_deadline_seconds=int(job.deadline.total_seconds()),
                    template=k8s.core.v1.PodTemplateSpecArgs(
                        metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(conventions.API_CLIENT_LABEL)),
                        spec=pod,
                    ),
                )
            ),
        ),
        opts=pulumi.ResourceOptions.merge(
            opts, pulumi.ResourceOptions(depends_on=[files, account, role, binding, parameters])
        ),
    )
