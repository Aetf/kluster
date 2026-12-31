"""The monitoring stack's two VictoriaMetrics stores, what each keeps, and how each is backed up and restored.

**Two stores** (declarative/cluster-infra.md §1 item 6). The chart's vmsingle
is the *recent* store: every series vmagent scrapes, kept `RECENT_RETENTION`.
The *history* store is a second vmsingle the component declares, kept
`conventions.HISTORY_RETENTION`, which vmagent writes only the series of
`HISTORY_CLASS` to, through a remote write of its own (`history_remote_write`).
VictoriaMetrics' open-source release keeps one retention per instance, so a
subset kept longer needs an instance of its own.

**Each store writes one index, the one by day, and that choice is final.** From
1.158 on a vmsingle keeps an index by day or, under `-disablePerDayIndex`, one
over all days, and a change of the flag leaves some or all of what it holds
unfound (its release notes). The one by day is upstream's for series that come
and go, as a Kubernetes cluster's do, and the one over all days is for series
that stay. Both stores hold series named by their pods, the history too
(`HISTORY_CLASS`), so neither sets the flag. A query over months asks the index
of each day and takes longer for it, which nothing here is short of time for.
Changing it takes a new store and an import.

**What a store's pod carries is written in one place** (`store_pod`), for the
log store too (`logs`): each store's claim is of `local`, and what such a
claim asks of its store's pod does not depend on what the store keeps.

**Each store is copied hourly to the backup bucket by `vmbackup`**, from an
instant snapshot of hard links to the store's immutable parts, to where the
namespace's writer key writes (`WRITER_KEY`): one CronJob per store, the two
at different minutes, mounting the store's claim, so the job's pod lands on the
store's node with it and, since it can run nowhere else, runs at the held
priority as the store does (`_CONSTRAINTS`). Each of its containers that reads
the claim mounts it read-only, and the pod states the store's pod's `fsGroup`, `STORE_GROUP`:
the kubelet gives a claim's root to the group of whichever pod mounts it
first, read-write, while no other pod has it mounted, so the claim's source
is read-write and every pod of the claim states one group
(cluster/storage.md §2). A copy taken file by file while the store
merges and deletes its parts is not consistent, which is why it is not
VolSync's. The snapshot is taken and deleted around `vmbackup` by steps of
the job's own (`_snapshotted`), because `vmbackup` logs the address it takes
one at, the key in it. Each job is a row of the scheduled-job family
(`conventions.schedule.METRICS_BACKUPS`, `Store.backup`), which gives its name,
its period and the deadline a run is cut off at. The history store's job also refuses a store holding fewer
rows than its last backup recorded beside the backup (`Store.record`), but
for the rows its retention has deleted:
`shell/backup-check.sh` ahead of `vmbackup`, and `shell/backup-record.sh`
after it.

**The backup's pod meets `restricted`, so it reads the claim as the claim's
group alone**: its containers run as `BACKUP_USER`, with no capability, and
read what a file's mode gives that group. The store runs as root and writes
the parts a snapshot holds open to every user, `0644` in directories of `0755`
(`lib/fs/fs.go` at v1.150.0), but `vmrestore` writes `0600` in `0700`
(`lib/backup/fslocal/fslocal.go`), and the store's snapshots link to those
files for as long as it keeps them. So the restore ends by giving the claim's
group read on what the claim holds (`shell/restore.sh`). A `vmbackup` that
cannot read the store fails only after it has deleted the marker that the
last backup is complete, and `vmrestore` refuses a backup without it
(`lib/backup/actions/backup.go`).

**Each store restores itself before it starts**: two init containers on its
vmsingle, `shell/restore-check.sh` and then `shell/restore.sh` around
`vmrestore`, restore the backup into an empty data directory, start an empty
store only where the bucket holds no backup, and fail where the backup cannot
be read, so a store never starts empty over a history that exists. vmagent's
persistent queue holds what is scraped meanwhile.

**The bucket is reached through rclone** (`kluster.lib.bucket`) for the two
things `vmbackup` and `vmrestore` do not do: whether a prefix holds a backup
at all, and the history's row counts kept beside its backup. Those calls run
in rclone's image, as a user of no privilege (`BUCKET_USER` ahead of a store,
`BACKUP_USER` in its backup), each step taking the remote and the writer key's
two halves in its environment (`components.backup.KEY_VARIABLES`). No
credential is ever a process's argument, which every process on the node that
sees the PID can read:
rclone, `vmbackup` and `vmrestore` read the writer key from their
environment, and the snapshot steps, in curl's image, read the store's
snapshot key from its Secret, mounted as a file. The scripts are shell
because the images carry no other interpreter: busybox, and the one binary
each. They are the files of `shell/`. A backup's are one ConfigMap (`SHELL`),
which its pod mounts by the name the provider generates. A restore's two are
the commands of its init containers (`_inlined`), since a store's spec is
digested in the program (`operator_updates`) and so can name no object whose
name is known only at the apply (style/pulumi.md, "Resources and their
contents"), so a change to either restarts both stores, which start on the
data they hold.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.backup import KEY_VARIABLES
from kluster.components.monitoring import memory
from kluster.conventions.schedule import METRICS_BACKUPS, ScheduledJob
from kluster.lib import bucket, templates
from kluster.lib.k8s import Keeper, Resources, kept, restricted_container, restricted_pod
from kluster.lib.monitoring.jobs import APISERVER_JOB, AUTHELIA_JOB, CILIUM_ENVOY_JOB, ETCD_JOB, HATH_JOB
from kluster.lib.monitoring.vmsingle import METRICS_STORES, VMSINGLE_PORT, stack_fullname, vmsingle_workload

__all__ = (
    'BACKUP_USER',
    'BUCKET_USER',
    'DATA_DIR',
    'DATA_VOLUME',
    'HISTORY_CLASS',
    'RECENT_RETENTION',
    'SHELL',
    'SHELL_DIR',
    'SHELL_MODE',
    'SHELL_VOLUME',
    'SNAPSHOT_KEY_DIR',
    'SNAPSHOT_KEY_VOLUME',
    'STORE_GROUP',
    'VMAGENT_PORT',
    'WORK_DIR',
    'WORK_VOLUME',
    'WRITER_KEY',
    'Images',
    'Kept',
    'Store',
    'backup_pod',
    'history_relabeling',
    'history_remote_write',
    'restore_containers',
    'restore_volumes',
    'store_pod',
    'stores',
    'vmagent_service',
    'vmagent_url',
    'work_volume',
)

#: The constraints of every pod that mounts a store's claim, the store's own
#: and a backup job's: no site, and the claim's hold, since a claim of
#: `local` keeps each of them to the node it is bound on, so each runs at the
#: held priority.
_CONSTRAINTS = kept(Keeper.VOLUME, "the store's claim is bound on the node the first pod that mounts it is placed on")

#: How long the recent store keeps a sample: a month of full detail, for
#: investigating what a reading of the history flagged (Aetf/kluster-ops#790,
#: the operator's ruling of 2026-11-17).
RECENT_RETENTION = dt.timedelta(days=31)

#: Where the operator mounts a vmsingle's data volume, and that volume's name
#: in its pod (`internal/controller/operator/factory/vmsingle/vmsingle.go` L37-38
#: and `factory/build/container.go` L21 at operator v0.74.0), which the init
#: container mounts too and each backup job mounts its claim at.
DATA_DIR = '/victoria-metrics-data'
DATA_VOLUME = 'data'

#: The volume a backup's pod mounts its scripts' ConfigMap as, and where.
SHELL_VOLUME = 'backup-shell'
SHELL_DIR = '/opt/kluster/metrics-backup'
#: The mode the scripts are mounted with: readable and executable.
SHELL_MODE = 0o555

#: The volume one container of a pod leaves what it read to the next in, and
#: where it is mounted.
WORK_VOLUME = 'work'
WORK_DIR = '/work'

#: The volume a backup pod mounts the store's snapshot key from, the one key
#: of its Secret, and where. A Secret's volume is held in memory.
SNAPSHOT_KEY_VOLUME = 'snapshot-key'
SNAPSHOT_KEY_DIR = '/opt/kluster/snapshot-key'

#: The two scripts of a store's restore, by file name, each the command of an
#: init container.
_RESTORE_SHELL: Mapping[str, str] = {
    name: templates.load('kluster.components.monitoring', f'shell/{name}')
    for name in ('restore-check.sh', 'restore.sh')
}

#: The scripts of a store's backup, by file name, as their ConfigMap carries
#: them: every other script of `shell/`.
SHELL: Mapping[str, str] = {
    name: text
    for name, text in templates.render_tree('kluster.components.monitoring', 'shell').items()
    if name not in _RESTORE_SHELL
}

#: The user and group the restore's check, in rclone's image, runs as, rather
#: than the image's own, root: `nobody`, whose home the image's `/etc/passwd`
#: gives as `/`, which rclone reads no file under, its configuration being its
#: environment alone. The check writes to the work volume, which every user
#: may, and reads the store's data directory as its group, `STORE_GROUP`.
BUCKET_USER = 65534

#: The group a store's claim is read by: the restore's check's own. Every pod
#: of the claim states it as its `fsGroup`, which the claim's root opens to
#: (cluster/storage.md §2), and a backup's containers run in it.
STORE_GROUP = BUCKET_USER

#: The user every container of a backup's pod runs as, in the group
#: `STORE_GROUP`: one user, since a step reads files the step before it left
#: closed to others (`umask 077`). It is a number of its own rather than
#: `nobody`, which any pod may run as. The node exporter, which sees these
#: processes without being root, runs as neither (`NODE_EXPORTER_USER`,
#: declarative/cluster-infra.md §0), so `/proc` opens to it neither their
#: environment nor their files, where they hold the writer key and the
#: store's snapshot key.
BACKUP_USER = 65531

#: The writer key the stores are backed up and restored with. The Secret its
#: two halves are read from, the bucket and each store's path in it are all
#: asked of this row, which is the component's one statement of the key's
#: family and namespace, so no store's copy goes where the key cannot write.
WRITER_KEY = conventions.sealed.writer_key(conventions.MONITORING_NAMESPACE, conventions.BackupFamily.VM)

#: The bucket the stores are backed up to, as rclone addresses it under the
#: remote the steps' environment configures (`_bucket_env`).
_BUCKET = f'{bucket.REMOTE}:{WRITER_KEY.bucket}'

#: Where each image keeps its one binary.
_VMBACKUP = '/vmbackup-prod'
_VMRESTORE = '/vmrestore-prod'

#: What every run of `vmbackup` and `vmrestore` is given so that it starts no
#: HTTP server, the one it would serve its own metrics on, which nothing reads.
#:
#: A workaround for an upstream defect, a layer of its own
#: (docs/style/README.md, "A workaround for an upstream defect is a layer of
#: its own"). Both binaries start their HTTP server in a goroutine and stop
#: it once the copy is made, and stopping a server that has not registered yet
#: is a panic (`main` in `app/vmbackup/main.go` and `app/vmrestore/main.go`,
#: `stop` in `lib/httpserver/httpserver.go`, at v1.150.0). So a run whose copy
#: ends before its server has started fails after a whole copy. An empty
#: address is one that `Serve` and `Stop` both pass over.
#:
#: The layer is this argument, in the command of `restore_containers` and in
#: that of `backup_pod`, and its tripwire,
#: `test_the_pinned_tools_still_panic_on_an_http_server_that_never_started`
#: in `tests/test_metrics_store_backup.py`. It goes once both binaries end a
#: finished copy whether or not their server had started, which turns the
#: tripwire red.
_NO_HTTP_SERVER = '-httpListenAddr='

#: The port vmagent serves its HTTP API at, the operator's default for a
#: VMAgent that sets none (`AsURL`, `api/operator/v1beta1/vmagent_types.go`
#: L615-619 at operator v0.74.0).
VMAGENT_PORT = 8429


def vmagent_service(release: str, chart: str) -> str:
    """The name of the stack's vmagent Service.

    The stack names its VMAgent object `vm.cr.fullname`, as it names the recent
    store's vmsingle (`stack_fullname`; `templates/victoria-metrics-operator/vmagent/vmagent.yaml`
    at stack chart 0.91.2), and the operator names its Service `vmagent-<object>`
    (`PrefixedName`, `vmagent_types.go` L567-572 at operator v0.74.0).
    """
    return f'vmagent-{stack_fullname(release, chart)}'


def vmagent_url(release: str, chart: str) -> str:
    """The stack's vmagent in the cluster, which a series written to it reaches both stores through."""
    return f'http://{vmagent_service(release, chart)}.{conventions.MONITORING_NAMESPACE}.svc:{VMAGENT_PORT}'


@dataclass(frozen=True)
class Store:
    """One VictoriaMetrics store: its object, its place in the bucket, and its backup's minute."""

    name: str
    """Its name in the bucket, and its backup's in `conventions.schedule.METRICS_BACKUPS`."""
    vmsingle: str
    """The name of its vmsingle object."""
    minute: int
    """The minute of each hour its backup runs at."""
    retention: dt.timedelta
    """How long it keeps a sample."""
    refuses_to_shrink: bool
    """Whether its backup refuses a store that holds fewer rows than its last
    backup recorded, but for those its retention has deleted."""

    @property
    def workload(self) -> str:
        """The name of the store's Deployment, Service and claim: the operator's `PrefixedName`."""
        return vmsingle_workload(self.vmsingle)

    @property
    def url(self) -> str:
        """The store's address in the cluster, on the port the operator serves it at."""
        return f'http://{self.workload}.{conventions.MONITORING_NAMESPACE}.svc:{VMSINGLE_PORT}'

    @property
    def repository(self) -> str:
        """Where its backup is in the bucket."""
        return WRITER_KEY.repo_path(self.name)

    @property
    def record(self) -> str | None:
        """Beside the backup, outside the directory `vmbackup` keeps, the rows its last backup recorded.

        `None` for a store whose backup is taken whatever the store holds.
        """
        return f'{self.repository}.rows' if self.refuses_to_shrink else None

    @property
    def backup(self) -> ScheduledJob:
        """Its backup's row of the scheduled-job family."""
        return METRICS_BACKUPS[self.name]

    @property
    def schedule(self) -> str:
        """The backup's cron line: every hour, its row's period, at `minute`."""
        return f'{self.minute} * * * *'


def stores(release: str, chart: str) -> tuple[Store, Store]:
    """The recent store, the chart's vmsingle at this release, and the history store, backed up half an hour apart."""
    return (
        Store(
            conventions.RECENT_STORE,
            stack_fullname(release, chart),
            minute=15,
            retention=RECENT_RETENTION,
            refuses_to_shrink=False,
        ),
        Store(
            conventions.HISTORY_STORE,
            METRICS_STORES[conventions.HISTORY_STORE],
            minute=45,
            retention=conventions.HISTORY_RETENTION,
            refuses_to_shrink=True,
        ),
    )


@dataclass(frozen=True)
class Kept:
    """Series the history store keeps: names matching `names`, from the scrape job matching `job`."""

    names: str
    job: str = '.*'


#: The class of series the history store keeps: what a node, etcd or a
#: container consumes (CPU, memory, disk, network, pressure), how long an
#: operation of etcd takes, and the API server's requests, by count and in
#: flight, and not how long they take, beside every series made for
#: comparison: the recording rules under `kluster:`, and OCI's volume and VNIC
#: series -- and what a reading attributes them by: a pod's node, its requests
#: and limits, its phase, and whether it is scheduled; beside the workloads'
#: state the per-wave gate reads, a container's restarts and its last
#: termination, each workload's replicas asked for and ready, the outcomes of
#: the gate's ExternalAuth check, and each cluster's requests at Envoy by
#: their code; the portal's password verifications; the lines hath's exporter
#: counts; and whether each API server, and hath's exporter, answered its
#: scrape, the `up` vmagent writes of it. A reading is a query over these, so a
#: reading defined later is computed over every period on record.
HISTORY_CLASS: tuple[Kept, ...] = (
    Kept(
        'node_cpu_seconds_total|node_pressure_.*|node_memory_(MemAvailable|MemTotal|Dirty|Writeback)_bytes'
        '|node_disk_.*|node_filesystem_(avail|size)_bytes'
        '|node_network_(receive|transmit)_(bytes|packets|drop|errs)_total|node_load.*'
        '|node_vmstat_(pgmajfault|oom_kill)'
    ),
    Kept('etcd_.*|process_cpu_seconds_total|process_resident_memory_bytes', job=ETCD_JOB),
    Kept(
        'container_cpu_usage_seconds_total|container_cpu_cfs_(periods|throttled_periods)_total'
        '|container_memory_working_set_bytes|container_pressure_.*|container_fs_(reads|writes)_bytes_total'
        '|container_blkio_device_usage_total|container_network_(receive|transmit)_bytes_total'
    ),
    Kept(
        'kube_pod_container_resource_(requests|limits)|kube_pod_status_(phase|scheduled)|kube_node_status_allocatable'
        '|kube_pod_info|kube_pod_container_status_(restarts_total|last_terminated_(reason|timestamp))'
        '|kube_(deployment_spec_replicas|deployment_status_replicas_ready|statefulset_replicas'
        '|statefulset_status_replicas_ready|daemonset_status_desired_number_scheduled|daemonset_status_number_ready)'
    ),
    Kept('apiserver_request_total|apiserver_current_inflight_requests'),
    Kept('up', job=APISERVER_JOB),
    Kept(
        'envoy_http_ext_authz_(error|ok|denied)|envoy_cluster_upstream_rq|envoy_cluster_upstream_rq_total',
        job=CILIUM_ENVOY_JOB,
    ),
    Kept('authelia_authn', job=AUTHELIA_JOB),
    Kept('hath_.*|up', job=HATH_JOB),
    Kept('|'.join(['kluster:.*', *(f'{namespace}_.*' for namespace in conventions.OCI_PULLED_METRICS)])),
)

#: Families of the class's patterns it keeps none of: etcd's debugging series,
#: which etcd itself names unstable.
_HISTORY_EXCLUDED = 'etcd_debugging_.*'


def history_relabeling() -> list[dict[str, Any]]:
    """The remote write's relabeling to the history store: the class kept, everything else dropped."""
    return [
        {
            'action': 'keep',
            'sourceLabels': ['job', '__name__'],
            'regex': '|'.join(f'({it.job});({it.names})' for it in HISTORY_CLASS),
        },
        {'action': 'drop', 'sourceLabels': ['__name__'], 'regex': _HISTORY_EXCLUDED},
    ]


def history_remote_write(history: Store) -> dict[str, Any]:
    """vmagent's remote write to the history store, which vmalert's recording rules reach through vmagent too."""
    return {'url': f'{history.url}/api/v1/write', 'inlineUrlRelabelConfig': history_relabeling()}


#: The work volume's source: memory, a few files' worth of it. What the steps
#: leave there, a decision, a count of rows, the snapshot's name and the
#: store's exposition, ends with the pod.
_WORK_MEDIUM = 'Memory'
_WORK_SIZE = '1Mi'


def work_volume() -> dict[str, Any]:
    """Where one container of a pod leaves what the next reads: memory."""
    return {'name': WORK_VOLUME, 'emptyDir': {'medium': _WORK_MEDIUM, 'sizeLimit': _WORK_SIZE}}


@dataclass(frozen=True)
class Images:
    """The images a store's backups and restores run: `vmbackup`'s, `vmrestore`'s, the bucket client's and the snapshot's."""

    backup: str
    restore: str
    bucket: str
    """rclone's, whose busybox runs the scripts that read and write the bucket."""
    snapshot: str
    """curl's, which posts the store's snapshot key from its file (the snapshot layer, below)."""


def _settings(values: Mapping[str, str]) -> list[dict[str, Any]]:
    """Each of `values` as a variable."""
    return [{'name': name, 'value': value} for name, value in values.items()]


def _secret_ref(name: str, secret: str, key: str) -> dict[str, Any]:
    """The variable `name`, the value of `key` in the Secret `secret`."""
    return {'name': name, 'valueFrom': {'secretKeyRef': {'name': secret, 'key': key}}}


def _writer_env() -> list[dict[str, Any]]:
    """What `vmbackup` and `vmrestore` reach the bucket with: the account's region, and the writer key's two halves from its Secret."""
    return [
        *_settings({'AWS_REGION': conventions.B2_ACCOUNT.region}),
        *(_secret_ref(field, WRITER_KEY.name, field) for field in sorted(conventions.WRITER_KEY_FIELDS)),
    ]


def _bucket_env() -> list[dict[str, Any]]:
    """rclone's remote on the backup account (`kluster.lib.bucket`), and the writer key's two halves from its Secret.

    Each half is paired with the key of the Secret it is sealed under by
    `components.backup.KEY_VARIABLES`.
    """
    return [
        *_settings(bucket.remote(conventions.B2_ACCOUNT)),
        *(_secret_ref(name, WRITER_KEY.name, field) for name, field in KEY_VARIABLES.items()),
    ]


def _bucket_url(store: Store) -> str:
    return f's3://{WRITER_KEY.bucket}/{store.repository}'


def _mounts(
    *, data: bool, data_read_only: bool = True, shell: bool = True, snapshot_key: bool = False
) -> list[dict[str, Any]]:
    """The work directory, and the backup's scripts, the store's data and its snapshot key where the container reads them."""
    return [
        *([{'name': DATA_VOLUME, 'mountPath': DATA_DIR, 'readOnly': data_read_only}] if data else []),
        *([{'name': SHELL_VOLUME, 'mountPath': SHELL_DIR, 'readOnly': True}] if shell else []),
        {'name': WORK_VOLUME, 'mountPath': WORK_DIR},
        *([{'name': SNAPSHOT_KEY_VOLUME, 'mountPath': SNAPSHOT_KEY_DIR, 'readOnly': True}] if snapshot_key else []),
    ]


def _inlined(script: str, *arguments: str) -> list[str]:
    """The command that runs the text of `script`, one of a restore's, with `arguments`.

    Two programs read a store's command before its shell does, and a script
    that holds `{{` or `$$` is refused here. The stack's chart renders the
    recent store's spec as a template, in which `{{` opens an action
    (`templates/_helpers.tpl` L339 at stack chart 0.91.2). The kubelet makes
    one `$` of two, and leaves a `$(…)` that names no variable of the
    container as it is (`command` of Kubernetes' `Container`).
    """
    text = _RESTORE_SHELL[script]
    if rewritten := [it for it in ('{{', '$$') if it in text]:
        raise ValueError(f"{script} is a store's command, which holds no {' or '.join(rewritten)}")
    return ['/bin/sh', '-c', text, script, *arguments]


def _bucket_step(
    name: str, script: str, settings: Mapping[str, str], *, image: str, data: bool, inlined: bool = False
) -> dict[str, Any]:
    """A container in rclone's image that runs `script` with `settings` beside the bucket's remote.

    It mounts the work volume, the scripts' ConfigMap unless its command holds
    the script (`inlined`), and the store's data, read-only, where `data`
    holds. Its `resources` is a `Resources`, which the container's spelling
    renders where it is given.
    """
    return {
        'name': name,
        'image': image,
        'command': _inlined(script) if inlined else ['/bin/sh', f'{SHELL_DIR}/{script}'],
        'env': [*_settings({'BUCKET': _BUCKET, **settings, 'WORK': WORK_DIR}), *_bucket_env()],
        'volumeMounts': _mounts(data=data, shell=not inlined),
        'resources': memory.BUCKET_STEP,
    }


def store_pod() -> dict[str, object]:
    """What a store's custom resource carries for its pod, a metrics store's and the log store's alike: the hold, the blockio class and the group of its claim.

    The claim is of `local`: it binds on the node the first pod that mounts it
    is placed on and keeps the store there. The scheduler reads that from the
    volume, so the pod states no affinity and runs at the held priority
    (`_CONSTRAINTS`). The node may be a control plane, where the class caps
    what the store writes to the disk etcd shares (cluster/nodes.md §1.2).

    The claim's root opens to the pod's `fsGroup` alone (cluster/storage.md
    §2), `STORE_GROUP`, which a metrics store's restore check and backup read
    the claim by. The log store has neither, and its image runs as root,
    which reads and writes the claim whatever its group.

    The operator puts `podMetadata`'s annotations on the store's pod template
    and renders `securityContext` as the pod's. It sets its own container
    settings before it merges the restore's init containers, so the check
    keeps its user (`build/security.go` L198-201 and
    `internal/controller/operator/factory/vmsingle/vmsingle.go` L483-489 at
    operator v0.74.0).
    """
    return {
        **_CONSTRAINTS.pod_fields_json(),
        'podMetadata': {'annotations': dict(conventions.ETCD_DISK_WRITER.pod_annotation)},
        'securityContext': {'fsGroup': STORE_GROUP, 'fsGroupChangePolicy': 'OnRootMismatch'},
    }


def restore_containers(store: Store, *, images: Images) -> list[dict[str, Any]]:
    """The two init containers that decide whether `store` is restored before it starts, and restore it.

    The first, in the bucket client's image, reads the data directory and the
    bucket and leaves its decision in the work directory; the second, in
    `vmrestore`'s, restores where it was decided to. Each reaches the bucket
    with the writer key (`WRITER_KEY`). Until the key's Secret exists, the
    kubelet starts neither, so the store waits for its key rather than
    starting empty. Each is spelled as the store's object takes it, its
    resources the rendered map.

    The first runs as `BUCKET_USER`, and the second as its image's user,
    root, which the store runs as too. The second ends by giving the claim's
    group read on every file the claim holds, which the store's backup reads
    them by. It does so at every start, whatever was decided, so files an
    earlier start restored are given too.
    """
    steps: list[dict[str, Any]] = [
        {
            **_bucket_step(
                'restore-check',
                'restore-check.sh',
                # The prefix ends in its `/`: given none, rclone would send a HEAD
                # for it as an object first (`kluster.lib.bucket`).
                {'DATA': DATA_DIR, 'PREFIX': f'{store.repository}/'},
                image=images.bucket,
                data=True,
                inlined=True,
            ),
            'securityContext': {'runAsUser': BUCKET_USER, 'runAsGroup': BUCKET_USER, 'runAsNonRoot': True},
        },
        {
            'name': 'restore',
            'image': images.restore,
            'command': _inlined(
                'restore.sh',
                _VMRESTORE,
                f'-src={_bucket_url(store)}',
                f'-storageDataPath={DATA_DIR}',
                f'-customS3Endpoint={conventions.B2_ACCOUNT.s3_endpoint}',
                _NO_HTTP_SERVER,
            ),
            'env': [*_settings({'DATA': DATA_DIR, 'WORK': WORK_DIR}), *_writer_env()],
            'volumeMounts': _mounts(data=True, data_read_only=False, shell=False),
            'resources': memory.VMRESTORE,
        },
    ]
    return [{**step, 'resources': step['resources'].rendered()} for step in steps]


def restore_volumes() -> list[dict[str, Any]]:
    """What a store's restore mounts beside the store's own data volume."""
    return [work_volume()]


def _typed_env(env: list[dict[str, Any]]) -> list[k8s.core.v1.EnvVarArgs]:
    return [
        k8s.core.v1.EnvVarArgs(name=it['name'], value=it['value'])
        if 'value' in it
        else k8s.core.v1.EnvVarArgs(
            name=it['name'],
            value_from=k8s.core.v1.EnvVarSourceArgs(
                secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(**it['valueFrom']['secretKeyRef'])
            ),
        )
        for it in env
    ]


def _typed_container(container: Mapping[str, Any]) -> k8s.core.v1.ContainerArgs:
    """A backup's container declared as a pod's object spells it, as the provider's type, at `restricted`."""
    resources: Resources = container['resources']
    return k8s.core.v1.ContainerArgs(
        name=container['name'],
        image=container['image'],
        command=container['command'],
        env=_typed_env(container['env']),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name=it['name'], mount_path=it['mountPath'], read_only=it.get('readOnly'))
            for it in container['volumeMounts']
        ],
        security_context=restricted_container(),
        resources=resources.requirements(),
    )


def backup_pod(
    store: Store, *, images: Images, shell: pulumi.Input[str], snapshot_key: tuple[str, str]
) -> k8s.core.v1.PodSpecArgs:
    """The pod of `store`'s backup job: `vmbackup` of a snapshot of the claim, mounted read-only, and around it the refusal to shrink.

    Every container that reaches the bucket reads the writer key
    (`WRITER_KEY`) from its Secret. `shell` is the name of the ConfigMap
    holding the scripts (`SHELL`). `snapshot_key` is the Secret and the key
    in it that hold the store's snapshot key, which the pod mounts as a file,
    that key alone. A store whose backup refuses to shrink is
    checked ahead of the backup and its rows recorded after it, by containers
    in the bucket client's image. The containers run one after another, the
    last as the pod's container and the rest as its init containers, so each
    runs only once every one before it has succeeded. The pod meets
    `restricted`, and each container runs as `BACKUP_USER`.
    """
    key_secret, key = snapshot_key
    copy = [
        _VMBACKUP,
        f'-storageDataPath={DATA_DIR}',
        f'-dst={_bucket_url(store)}',
        f'-customS3Endpoint={conventions.B2_ACCOUNT.s3_endpoint}',
        _NO_HTTP_SERVER,
    ]

    check: list[dict[str, Any]] = []
    recorded: list[dict[str, Any]] = []
    if (record := store.record) is not None:
        # The check reads each month's rows from the store's data, and the
        # record reads neither the data nor the store.
        settings = {
            'STORE': store.url,
            'RECORD': record,
            'DATA': DATA_DIR,
            'RETENTION': str(int(store.retention.total_seconds())),
        }
        check = [_bucket_step('backup-check', 'backup-check.sh', settings, image=images.bucket, data=True)]
        settings = {'RECORD': record}
        recorded = [_bucket_step('backup-record', 'backup-record.sh', settings, image=images.bucket, data=False)]
    steps = [
        *check,
        *_snapshotted(store, copy, _writer_env(), images=images, key_file=f'{SNAPSHOT_KEY_DIR}/{key}'),
        *recorded,
    ]
    volumes = {
        DATA_VOLUME: k8s.core.v1.VolumeArgs(
            name=DATA_VOLUME,
            persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(  # noqa: TID251 -- the operator makes the store's claim, so no object here stands for it
                claim_name=store.workload
            ),
        ),
        SHELL_VOLUME: k8s.core.v1.VolumeArgs(
            name=SHELL_VOLUME,
            config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=shell, default_mode=SHELL_MODE),
        ),
        WORK_VOLUME: k8s.core.v1.VolumeArgs(
            name=WORK_VOLUME, empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(medium=_WORK_MEDIUM, size_limit=_WORK_SIZE)
        ),
        SNAPSHOT_KEY_VOLUME: k8s.core.v1.VolumeArgs(
            name=SNAPSHOT_KEY_VOLUME,
            secret=k8s.core.v1.SecretVolumeSourceArgs(
                secret_name=key_secret, items=[k8s.core.v1.KeyToPathArgs(key=key, path=key)]
            ),
        ),
    }
    mounted = {mount['name'] for step in steps for mount in step['volumeMounts']}
    return k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        **_CONSTRAINTS.pod_fields(),
        security_context=restricted_pod(BACKUP_USER, group=STORE_GROUP, fs_group=STORE_GROUP),
        init_containers=[_typed_container(it) for it in steps[:-1]],
        containers=[_typed_container(it) for it in steps[-1:]],
        volumes=[volume for name, volume in volumes.items() if name in mounted],
    )


# -- The snapshot layer --------------------------------------------------------------
#
# A workaround for an upstream defect, a layer of its own (docs/style/README.md,
# "A workaround for an upstream defect is a layer of its own").
#
# **The defect.** `vmbackup` takes its snapshot at `-snapshot.createURL`, and
# the store takes its snapshot key only as the form value `authKey`
# (`CheckAuthFlag`, `lib/httpserver/httpserver.go` at v1.150.0), which that
# client can send only in the URL's query. `vmbackup` logs that URL and the
# delete URL made from it (`app/vmbackup/main.go`, "Snapshot create url"),
# through Go's `URL.Redacted`, which hides a password in the URL's user
# information and nothing else; a failed call logs it again, in its error
# (`lib/snapshot/snapshot.go`, and the `url.Error` of Go's client, which
# strips the same password alone). Its client has no flag that carries a key
# by any other way. VictoriaMetrics#5973 asks for one.
#
# **The boundary.** `_snapshotted` below, and the three scripts it runs, each
# naming this layer: `shell/snapshot-create.sh` and `shell/snapshot-delete.sh`,
# in the curl image, which send the key read from its mounted file as the
# url-encoded body of a POST, and `shell/backup.sh`, in `vmbackup`'s, which
# runs `vmbackup` on the snapshot by name (`-snapshotName`). The curl image
# is the layer's alone: `Images.snapshot`, its pin
# `versions:image-metrics-snapshot`, and its steps' resources,
# `memory.SNAPSHOT_STEP`. `backup_pod` hands the layer what it would hand
# `vmbackup` with no defect: the copy's command, its environment, and the
# path of the mounted key. In `tests/test_monitoring.py`, what reads the
# snapshot steps goes with the layer, or moves to the one-container form:
# the curl image among the images whose busybox `Pod` runs a script under
# (`SCRIPT_IMAGES`); the fake store `FAKE_STORE_CURL`, which `Pod` installs
# as `curl`, and the snapshot check of the fake `vmbackup` in `FAKE_BINARY`;
# `_copied_one_snapshot` and its callers,
# `test_the_history_store_is_backed_up_and_its_rows_recorded_where_it_holds_no_fewer`
# and `test_the_recent_store_is_backed_up_whatever_it_holds`, whose assertion
# on the paths `curl` called goes too;
# `test_a_failed_backup_deletes_its_snapshot_fails_and_records_nothing`; the
# `authKey@` assertion of
# `test_no_credential_is_an_argument_or_a_line_of_output_of_any_process_the_pods_start`;
# the comparison of the containers that mount the key with those that call
# the store in
# `test_the_snapshot_key_reaches_only_the_steps_that_call_the_store_and_only_as_a_file`;
# and the section of the layer's tripwire.
#
# **The removal condition.** `vmbackup` takes the snapshot key through a
# password-type flag, one that reads `file://` (`flagutil.NewPassword`), such
# as the `-snapshot.authKey` VictoriaMetrics#6475 proposes, and the store, at
# the release that ships it, takes the key the way that flag sends it. Then
# `_snapshotted` returns one container, `vmbackup` with `-snapshot.createURL`
# at the store and that flag at `key_file`, mounting the key and the data, and
# the three scripts go, with the curl image's pin and what names it.
#
# **The tripwire.** `tests/test_monitoring.py` runs the pinned `vmbackup` and
# the pinned store. Its case of the removal condition,
# `test_the_pinned_vmbackup_has_no_password_flag_for_the_snapshot_key`, turns
# red on the `vmbackup` whose help lists a password-type `-snapshot.*` flag.
# It watches for that remedy rather than for the defect itself: an upstream
# that stops logging the key some other way, by redacting it from what
# `vmbackup` logs, leaves it green, and the layer is then judged by the
# removal condition read again. Its case of the detour,
# `test_the_pinned_store_takes_its_snapshot_key_from_a_posts_body`, on the
# store that stops taking the key that way.


def _snapshotted(
    store: Store,
    copy: list[str],
    copy_env: list[dict[str, Any]],
    *,
    images: Images,
    key_file: str,
) -> list[dict[str, Any]]:
    """`vmbackup` running `copy` with `copy_env`, of a snapshot of `store` taken at the store with the key at `key_file`.

    Three steps: the snapshot taken, `vmbackup` of it, and the snapshot
    deleted, whether or not `vmbackup` succeeded, which also fails the run
    where `vmbackup` failed. A run that never reaches the deletion -- one cut
    off at its deadline, one whose `vmbackup` container never starts, one
    whose store does not answer the deletion -- leaves the snapshot to the
    store's `-snapshotsMaxAge`, at most one a run.
    """

    def snapshot_step(name: str, script: str) -> dict[str, Any]:
        return {
            'name': name,
            'image': images.snapshot,
            'command': ['/bin/sh', f'{SHELL_DIR}/{script}'],
            'env': _settings({'STORE': store.url, 'KEY': key_file, 'WORK': WORK_DIR}),
            # The store's address and its snapshot key are all it reads.
            'volumeMounts': _mounts(data=False, snapshot_key=True),
            'resources': memory.SNAPSHOT_STEP,
        }

    vmbackup = {
        'name': 'vmbackup',
        'image': images.backup,
        'command': ['/bin/sh', f'{SHELL_DIR}/backup.sh', *copy],
        'env': [*_settings({'WORK': WORK_DIR}), *copy_env],
        'volumeMounts': _mounts(data=True),
        'resources': memory.VMBACKUP,
    }
    return [
        snapshot_step('snapshot-create', 'snapshot-create.sh'),
        vmbackup,
        snapshot_step('snapshot-delete', 'snapshot-delete.sh'),
    ]
