"""The alert rules the monitoring component declares, and what every one of them carries (rfc-007 §7.2).

**Every rule carries a tier, a summary and a playbook**: a `tier` label from
`conventions.alert.Tier`, and `summary` and `playbook` annotations, the fields
the dispatch intake's payload carries too, so a push reads the same whichever
producer raised it (cluster/architecture.md §4.3). Home Assistant's intake for
alertmanager reads them off each alert (operations.md §4). The types below are
what makes a rule without one impossible to write: `AlertRule` has no default
for any of the three, the tier is the census's enumeration, and a playbook is
a document and a section, which `tests/test_monitoring.py` resolves against
the documentation for every rule the program declares, finding in it an entry
named for each `actionable` one (operations.md §5). That test is the gate on
the playbook rule -- an alert whose response procedure is not written down is
not shipped (architecture.md §4.3).

The expressions are MetricsQL, which vmalert evaluates: a duration such as
`36h` stands for its number of seconds wherever a number does, which is how
the freshness family compares an age with a retention class's threshold in the
duration syntax `conventions.backup` writes it in. Each is written in the
PromQL that `promql_parser` reads, too, since the scrape-target family reads
every expression through it, and it refuses MetricsQL's own syntax (`WITH`,
`default`, `if`, `limit`, `keep_metric_names`): a rule using that is refused
rather than declared.

**Each reading is recorded, and the SLO alerts read the records**
(`READING_GROUPS`): a group per `readings.Resource`, holding a
`RecordingRule` for every reading of it and the alerts over them. An alert
over a reading compares its recorded series with the reading's budget
(`readings.Budget.breach`), so its threshold is the budget the canon states,
and the alert's tier and playbook are its own (operations.md §8).

**Every CronJob a stack program declares is watched by the scheduled-job
family**: its `ScheduledJob` gives a *stale* alert (`stale`) and a *failed*
one (`failed`), together `scheduled_job_rules`, read off kube-state-metrics'
series for that CronJob, both `actionable` and both naming the job's playbook
(operations.md §4). The job's facts are spelled once, where the CronJob and
its rules are both read: a row of `conventions.schedule.SCHEDULED_JOBS`, whose
rules this component declares, for a CronJob another component declares; the
component's own `ScheduledJob`, for a component that declares the CronJob and
its rules beside it, rendered by `rule_group_spec` as this component renders
its own. A CronJob a chart renders is not a stack program's and has no job:
whether one a chart bump brings in needs watching is the bump's review to say
(operations.md §1).

**Every container and every Deployment and StatefulSet is watched by the
workload family**, whatever program or chart declares it, off
kube-state-metrics' series: `ContainerRestarting` for a container that
restarted `RESTARTS` times within `RESTART_WINDOW`, naming its pod's owner
and the reason its last run ended, and `WorkloadUnavailable` for a workload
with fewer available replicas than it asks for, held longer than one step of
a rollout that is making progress leaves one short (`PROGRESS_DEADLINE`). Both are `actionable` and name
operations.md §13.

**Every scrape job some alerting rule reads is watched by the scrape-target
family** (`rule_groups`): a rule that reads no series evaluates over none and
is silent, so a job that stops reporting raises `ScrapeTargetDown` for that
job instead. The set is read off the alerts: the metric names each
expression selects (`kluster.lib.monitoring.selectors`), mapped
to the jobs that export them
(`inputs`). A recorded series is read through the recording rule that writes
it (`recorded`), so an alert over a reading watches the jobs the reading
reads. A selector that names its `job` reads that job; one that does not
reads every `ScrapeJob` whose `exports` matches the name, and a name no job
exports is refused, so an alert cannot read a series whose job goes
unwatched -- apart from OCI's series, which the pull writes rather than
vmagent scrapes, and which the pull's own rows of the scheduled-job family
watch instead (`IMPORTED`). A recording rule no alert reads adds no job.
`ScraperDown` is the one alert for every job at once, when no target reports
at all, and while it holds the per-job alerts hold back
(operations.md §6.4).

**The kubeconfig copy's expiry is the one rule built from a value the
program reads** (`kubeconfig_copy`): `KubeconfigCopyExpiring` fires from
`conventions.cluster.KUBECONFIG_ALERT_MARGIN` before the client certificate
in `k8s-base`'s copy of the cluster-admin kubeconfig expires, the date the
program reads off that copy. It compares the evaluation's time with that
date and reads no series, so it has no scrape job to be watched by, and it
sits outside `ALERT_GROUPS`, whose rules are constants: the component
declares it in a rule object of its own. A cluster that stops evaluating it
is what the check-in reports (operations.md §4).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from kluster import conventions
from kluster.conventions import schedule
from kluster.conventions.alert import Playbook, Tier
from kluster.conventions.schedule import ScheduledJob
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import ETCD_JOB, SCRAPE_INTERVAL
from kluster.lib.monitoring.readings import Reading, Resource
from kluster.lib.monitoring.selectors import JOB_LABEL, selectors

__all__ = (
    'ALERT_GROUPS',
    'BACKUP_SOURCE_CREATED',
    'BACKUP_SYNC_TIME',
    'BASE_BACKUP_STORE_CREATED',
    'BASE_BACKUP_TIME',
    'CLASS_LABEL',
    'CONTAINER_RESTARTING',
    'HEARTBEAT',
    'HEARTBEAT_REPEAT',
    'HEARTBEAT_TIMER',
    'IMPORTED',
    'KIND_LABEL',
    'KUBECONFIG_COPY',
    'PROGRESS_DEADLINE',
    'READING_GROUPS',
    'RESTARTS',
    'RESTART_WINDOW',
    'SCRAPER_DOWN',
    'SERVER_LABEL',
    'SLO_ALERTS',
    'TARGET_DOWN_PENDING',
    'TIER_LABEL',
    'WORKLOAD_UNAVAILABLE',
    'AlertRule',
    'RecordingRule',
    'RuleGroup',
    'ScrapeJob',
    'failed',
    'inputs',
    'kubeconfig_copy',
    'recorded',
    'rule_group_spec',
    'rule_groups',
    'scheduled_job_rules',
    'scrape_targets',
    'slo',
    'stale',
    'target_down',
)

#: The label an alert's tier travels under, and the receiver's routing key.
TIER_LABEL = 'tier'

#: How often alertmanager repeats the cluster's check-in to Home Assistant,
#: whose timer it restarts.
HEARTBEAT_REPEAT = dt.timedelta(minutes=10)

#: The duration of Home Assistant's timer for the cluster's check-in, whose
#: expiry pushes "no check-in from the cluster": the one rule for stale that
#: every check-in and every backup is held to (`conventions.backup.max_age`),
#: over the check-in's repeat. Home Assistant's side is configured by hand to
#: it (operations.md §4).
HEARTBEAT_TIMER = conventions.max_age(HEARTBEAT_REPEAT)

#: The series a volume's backup freshness is read from: the time of each
#: VolSync source's last sync, `.status.lastSyncTime`, one series per source.
#: Each carries the source's `namespace` and `name`, which the rule keeps
#: apart, and its retention class in `CLASS_LABEL`; a series without the first
#: two folds every source of a class into one, stale only when the class's
#: newest backup is. kube-state-metrics publishes it off the source object
#: (`custom_resources`), since VolSync's own metrics carry neither the time
#: nor the class (rfc-008 §4.2).
BACKUP_SYNC_TIME = 'kube_customresource_volsync_last_sync_time_seconds'

#: When a VolSync source was created, under the same labels as
#: `BACKUP_SYNC_TIME`: what the rule reads where the source has never synced,
#: so a source whose syncs never succeed is reported as one whose syncs
#: stopped.
BACKUP_SOURCE_CREATED = 'kube_customresource_volsync_replication_source_created'

#: The series a database's backup freshness is read from: the time of the last
#: successful base backup of each server name in a database's `ObjectStore`,
#: `.status.serverRecoveryWindow.<server>.lastSuccessfulBackupTime`, which the
#: Barman Cloud plugin writes from the archive's catalog after each base backup
#: and each pass of its retention (`internal/cnpgi/instance/recovery_window.go`
#: at plugin-barman-cloud v0.14.0). One series per server name, under
#: `SERVER_LABEL`: a store keeps the entry of a generation it no longer
#: archives, and the rule reads the newest of a store's entries. Each carries
#: the store's `namespace` and `name`, and its retention class in
#: `CLASS_LABEL`, which the database shape labels the store with.
#: kube-state-metrics publishes it (`custom_resources`), since the plugin's own
#: metrics are served by each instance and carry no class.
BASE_BACKUP_TIME = 'kube_customresource_barman_last_successful_backup_time_seconds'

#: When a database's `ObjectStore` was created, under the same labels as
#: `BASE_BACKUP_TIME` but the server name: what the rule reads where the store
#: holds no successful base backup, so a database whose base backups never
#: succeed is reported as one whose base backups stopped.
BASE_BACKUP_STORE_CREATED = 'kube_customresource_barman_object_store_created'

#: The label carrying a backup's retention class on every series the
#: backup-freshness family reads.
CLASS_LABEL = 'class'

#: The label carrying the server name on `BASE_BACKUP_TIME`.
SERVER_LABEL = 'server'

#: The label kube-state-metrics gives every series it publishes off a custom
#: resource, the resource's kind ("`customresource_kind` common labels are
#: reserved", `docs/metrics/extend/customresourcestate-metrics.md` at
#: kube-state-metrics v2.19.1): what keeps a volume's source and a database's
#: store of one namespace and name apart.
KIND_LABEL = 'customresource_kind'


@dataclass(frozen=True, kw_only=True)
class AlertRule:
    """One alerting rule, with the three fields every rule here carries and no default for any of them."""

    alert: str
    expr: str
    tier: Tier
    summary: str
    """One line, static: what Home Assistant puts after the tier and the alert's name."""
    playbook: Playbook
    pending: dt.timedelta | None = None
    """How long the expression holds before the alert fires; `None` fires on the first evaluation."""
    labels: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    """Labels beside the tier, which tell two alerts of one name apart."""


@dataclass(frozen=True)
class RecordingRule:
    """One recording rule: the series it writes, and the expression it writes there at each evaluation."""

    record: str
    expr: str


@dataclass(frozen=True)
class RuleGroup:
    """Rules vmalert evaluates together, in order: a recording rule ahead of the alerts that read it."""

    name: str
    rules: Sequence[AlertRule | RecordingRule]


#: The cluster's check-in: a rule that always fires, which alertmanager repeats
#: to Home Assistant every `HEARTBEAT_REPEAT`. A cluster that stops evaluating
#: rules, or stops delivering them, stops restarting the timer, and its expiry
#: is the alert (rfc-007 §7.3).
HEARTBEAT = AlertRule(
    alert='ClusterCheckIn',
    expr='vector(1)',
    tier=Tier.HEARTBEAT,
    summary="The cluster's alerting is evaluating rules and delivering them",
    playbook=Playbook('docs/operations.md', '4'),
)


# -- The readings and their SLO alerts ----------------------------------------------

#: Where the SLO alerts' playbooks are: operations.md §8, a subsection per kind.
_SLO_PLAYBOOKS = 'docs/operations.md'


def _reading(name: str, window: dt.timedelta) -> Reading:
    (found,) = (reading for reading in readings.READINGS if reading.name == name and reading.window == window)
    return found


def slo(
    reading: Reading,
    *,
    alert: str,
    tier: Tier,
    summary: str,
    section: str,
    pending: dt.timedelta | None = None,
) -> AlertRule:
    """An SLO alert over a reading: its recorded series outside the budget the canon gives it."""
    if reading.budget is None:
        raise ValueError(f'{reading.record} has no budget to alert on')
    return AlertRule(
        alert=alert,
        expr=reading.budget.breach(reading.record),
        tier=tier,
        summary=summary,
        playbook=Playbook(_SLO_PLAYBOOKS, section),
        pending=pending,
    )


_FIVE = dt.timedelta(minutes=5)
_TEN = dt.timedelta(minutes=10)

#: The SLO alerts, by the resource whose readings they read (Aetf/kluster-ops#790
#: §5). `notify` where the event resolves itself and a planned peak produces
#: it -- a Talos upgrade moves the leader -- and `actionable` where a
#: sustained state needs a person. A latency's p99 is held over two of its
#: windows before it fires, so a single slow window is a reading and not an
#: alert; the pressures' ten-minute window is the gate's own.
SLO_ALERTS: Mapping[Resource, Sequence[AlertRule]] = MappingProxyType(
    {
        Resource.ETCD: (
            slo(
                _reading('etcd_wal_fsync_p99', _FIVE),
                alert='EtcdWalFsyncSlow',
                tier=Tier.ACTIONABLE,
                summary="An etcd member's WAL fsync p99 is over its budget",
                section='8.1',
                pending=_TEN,
            ),
            slo(
                _reading('etcd_backend_commit_p99', _FIVE),
                alert='EtcdBackendCommitSlow',
                tier=Tier.ACTIONABLE,
                summary="An etcd member's backend commit p99 is over its budget",
                section='8.1',
                pending=_TEN,
            ),
            slo(
                _reading('etcd_apply_mean', _FIVE),
                alert='EtcdApplySlow',
                tier=Tier.ACTIONABLE,
                summary="An etcd member's mean apply is over its budget",
                section='8.1',
            ),
            slo(
                _reading('etcd_wal_fsyncs_over_1s', _FIVE),
                alert='EtcdDiskStall',
                tier=Tier.NOTIFY,
                summary='An etcd member waited over a second for a WAL fsync',
                section='8.1',
            ),
            slo(
                _reading('etcd_leader_changes', dt.timedelta(minutes=15)),
                alert='EtcdLeaderChanged',
                tier=Tier.NOTIFY,
                summary="etcd's leader changed",
                section='8.2',
            ),
            AlertRule(
                alert='EtcdNoLeader',
                expr=f'{readings.series("etcd_server_has_leader", job=ETCD_JOB)} == 0',
                tier=Tier.ACTIONABLE,
                summary='An etcd member has no leader',
                playbook=Playbook(_SLO_PLAYBOOKS, '8.2'),
                pending=dt.timedelta(minutes=1),
            ),
        ),
        Resource.CPU: (
            slo(
                _reading('node_cpu_pressure_some', _TEN),
                alert='ControlPlaneCpuPressure',
                tier=Tier.ACTIONABLE,
                summary="A control plane's CPU pressure is over its budget",
                section='8.3',
            ),
        ),
        Resource.DISK: (
            slo(
                _reading('node_io_pressure_some', _TEN),
                alert='ControlPlaneIoPressure',
                tier=Tier.ACTIONABLE,
                summary="A control plane's I/O pressure is over its budget",
                section='8.3',
            ),
            slo(
                _reading('volume_throttled_ios', readings.OCI_WINDOW),
                alert='BootVolumeThrottled',
                tier=Tier.NOTIFY,
                summary='OCI throttled I/O on a boot volume',
                section='8.4',
            ),
        ),
    }
)

#: A group per resource: each reading's recording rule, then the SLO alerts
#: that read them, which vmalert evaluates after the records in each round.
READING_GROUPS: Sequence[RuleGroup] = tuple(
    RuleGroup(
        resource.value,
        (
            *(
                RecordingRule(reading.record, reading.expr)
                for reading in readings.READINGS
                if reading.resource is resource
            ),
            *SLO_ALERTS.get(resource, ()),
        ),
    )
    for resource in Resource
)


def _freshness(retention: conventions.RetentionClass) -> AlertRule:
    """The backup-freshness rule for one retention class: a backup whose last success is older than the class allows.

    A backup is a VolSync source or a database's store, each its own series,
    and the newest of its series is its last success: for a source, its last
    sync, or its creation where it has none; for a store, its newest base
    backup over every server name, or its creation where it has none.
    """
    selector = f'{{{CLASS_LABEL}="{retention.name}"}}'
    last = ' or '.join(
        f'{metric}{selector}'
        for metric in (BACKUP_SYNC_TIME, BACKUP_SOURCE_CREATED, BASE_BACKUP_TIME, BASE_BACKUP_STORE_CREATED)
    )
    return AlertRule(
        alert='BackupStale',
        expr=f'time() - max by (namespace, name, {KIND_LABEL}) ({last}) > {retention.max_age}',
        tier=Tier.ACTIONABLE,
        summary='A backup is older than its retention class allows',
        playbook=Playbook('docs/cluster/storage.md', '5'),
        labels={CLASS_LABEL: retention.name},
    )


#: How long a job reports nothing before the scrape-target family's alert for
#: it fires (`target_down`): past a single failed scrape and a restart, each a
#: scrape interval or two. A target that leaves service discovery is marked
#: stale, so its job is absent at the next evaluation and the alert fires this
#: long after. A series that ends with no
#: stale marker -- every series when vmagent stops, since it writes none on
#: shutdown (`lib/promscrape/scrapework.go` L337-339) -- is read until its last
#: sample is one query step old: vmalert sends each instant query with `step`
#: set to `-datasource.queryStep`, five minutes at vmalert's default, which the
#: stack leaves unset, and an instant query reads a bare selector over that
#: step (`app/vmalert/datasource/init.go` L52, `app/vmselect/promql/rollup.go`
#: L719-755, at VictoriaMetrics v1.150.0). So `ScraperDown` fires about ten
#: minutes after vmagent stops. The jobs' last samples lie within one scrape
#: interval of one another, so its condition holds the per-job alerts back
#: long before any of them has waited this long. A test holds it above two
#: scrape intervals and an evaluation.
TARGET_DOWN_PENDING = dt.timedelta(minutes=5)

#: How far back a rule over kube-state-metrics' state reads each series, the
#: scheduled-job family's and the workload family's alike, so that a gap in
#: kube-state-metrics' series leaves the rule's verdict standing:
#: `TARGET_DOWN_PENDING` and a scrape interval. A scrape of
#: kube-state-metrics that fails, as each scrape does while it restarts,
#: writes a stale marker on every series its last scrape held
#: (`lib/promscrape/scrapework.go` L615-618 at VictoriaMetrics v1.150.0), and a
#: bare selector reads none of them from the marker until the next scrape that
#: succeeds; read so, a rule's hold would start over at every restart, and an
#: alert that holds no `for` would resolve and fire again. `last_over_time`
#: drops the markers and reads the last value before them (`dropStaleNaNs` in
#: `app/vmselect/promql/eval.go` at v1.150.0). A longer gap is the
#: scrape-target family's: one that begins with a failed scrape is
#: `ScrapeTargetDown`'s, which fires as the window closes, since its hold
#: starts at the first failed scrape, a scrape interval after the last sample;
#: one where vmagent stopped, which writes no marker, is `ScraperDown`'s, about
#: ten minutes after it, and the rules' alerts resolve in between. The window
#: delays nothing the series say, since the value read is the newest one, so a
#: success clears a job's failed alert at the scrape that publishes it; an
#: object deleted for good is read for this long after its last sample, and
#: then not at all. A restart that moves kube-state-metrics to a new pod
#: changes the target's `instance`, so for the window the old series is read
#: beside the new; each rule aggregates by the object's own labels, which
#: reads them as one.
_SERIES_BRIDGE = TARGET_DOWN_PENDING + SCRAPE_INTERVAL

#: The labels kube-state-metrics publishes a CronJob's series under, which a
#: job's alerts keep: they tell apart two jobs whose alerts share a name.
_JOB_LABELS = 'namespace, cronjob'


def _bridged(metric: str, job: ScheduledJob) -> str:
    """The job's CronJob's series `metric`, read across a gap in kube-state-metrics' series (`_SERIES_BRIDGE`)."""
    selector = f'namespace="{job.namespace}", cronjob="{job.cronjob}"'
    return f'last_over_time({metric}{{{selector}}}[{conventions.duration(_SERIES_BRIDGE)}])'


def _last_success(job: ScheduledJob) -> str:
    """The time of the job's last success, or of its creation where it has none, one series per CronJob.

    kube-state-metrics publishes both times per CronJob under the same labels,
    so the creation stands in only for a job with no success on record, and a
    job that never succeeds is reported as one that stopped succeeding is.
    Across a move of kube-state-metrics, `max by` reads the newer of the
    two series of each, since each of these times only moves forward.
    """
    return (
        f'max by ({_JOB_LABELS}) ('
        f'{_bridged("kube_cronjob_status_last_successful_time", job)} or {_bridged("kube_cronjob_created", job)})'
    )


def stale(job: ScheduledJob) -> AlertRule:
    """The job's last success older than the one rule for stale allows over its period.

    It also reports a job that is no longer scheduled at all, suspended or
    with its controller stopped, since no success follows. A gap in
    kube-state-metrics' series leaves it firing (`_SERIES_BRIDGE`).
    """
    return AlertRule(
        alert=f'{job.alert}Stale',
        expr=f'time() - {_last_success(job)} > {conventions.duration(conventions.max_age(job.period))}',
        tier=Tier.ACTIONABLE,
        summary=f'{job.cronjob} has not succeeded for one and a half of its periods',
        playbook=job.playbook,
    )


def failed(job: ScheduledJob) -> AlertRule:
    """A run scheduled after the job's last success, held for the job's deadline.

    A run that succeeds moves the last success past its schedule inside the
    deadline, and one that does not has been cut off by then, so the alert
    reports a failed run within its deadline rather than after one and a half
    periods. It resolves when a later run succeeds. A gap in
    kube-state-metrics' series leaves the hold running (`_SERIES_BRIDGE`), so
    a restart of it inside the deadline delays the alert by nothing.
    """
    return AlertRule(
        alert=f'{job.alert}Failed',
        expr=(
            f'max by ({_JOB_LABELS}) ({_bridged("kube_cronjob_status_last_schedule_time", job)}) > {_last_success(job)}'
        ),
        tier=Tier.ACTIONABLE,
        summary=f"{job.cronjob}'s last run failed",
        playbook=job.playbook,
        pending=job.deadline,
    )


def scheduled_job_rules(job: ScheduledJob) -> tuple[AlertRule, AlertRule]:
    """The scheduled-job family's two rules over one job: `stale`, then `failed`."""
    return stale(job), failed(job)


# -- The workload family -------------------------------------------------------------

#: How many restarts of one container within `RESTART_WINDOW` raise
#: `ContainerRestarting`. A restart a day is noise -- a probe that timed out
#: once, a node's memory squeezed once -- while three are a container that
#: does not stay up: the portal's server, `OOMKilled` three times within
#: eighty minutes under the legacy cluster's traffic, and kube-state-metrics,
#: `OOMKilled` nine times in three days, each reach three inside a day.
RESTARTS = 3

#: The window `RESTARTS` are counted in: the day that makes one restart in it
#: noise. The alert fires at the evaluation that counts the last of them, and
#: holds until the first leaves the window or the pod is gone.
RESTART_WINDOW = dt.timedelta(days=1)

#: The progress deadline Kubernetes gives a Deployment that states none,
#: `progressDeadlineSeconds` at 600 (the `apps/v1` API reference,
#: `DeploymentSpec`), past which its controller reports a rollout that has
#: made no progress as failed, `ProgressDeadlineExceeded`. A StatefulSet has
#: no deadline of its own, and its rolling update waits on each pod as a
#: Deployment's waits on each new replica.
PROGRESS_DEADLINE = dt.timedelta(minutes=10)

#: The labels kube-state-metrics publishes a pod's container under, which
#: `ContainerRestarting` keeps.
_CONTAINER_LABELS = 'namespace, pod, container'


def _newest(selector: str) -> str:
    """The newest value of each series `selector` reads, across a gap in kube-state-metrics' series (`_SERIES_BRIDGE`)."""
    return f'last_over_time({selector}[{conventions.duration(_SERIES_BRIDGE)}])'


def _restarts_within(window: dt.timedelta) -> str:
    """How many times each container restarted within `window`: its restart count now, less its least in the window.

    `kube_pod_container_status_restarts_total` counts the restarts of one
    container of one pod (`docs/metrics/workload/pod-metrics.md` at
    kube-state-metrics v2.19.1), under the pod's name and not its `uid`, which
    the scrape drops. So a StatefulSet's pod recreated under its name carries
    on the same series from 0, and the least is that 0, which counts the new
    pod's restarts alone; a difference of the window's greatest and least
    would count the old pod's total too. The count now is read across a gap
    (`_newest`), and a pod that is gone has none, so its alert resolves.
    Across a move of kube-state-metrics the old series and the new are read
    as one container's. A range function on the counter reads neither case:
    `increase` takes the first sample of the new target's series, a container's
    whole count, as restarts within the window (`rollupDelta` in
    `app/vmselect/promql/rollup.go` at VictoriaMetrics v1.150.0).
    """
    metric = 'kube_pod_container_status_restarts_total'
    return (
        f'max by ({_CONTAINER_LABELS}) ({_newest(metric)})'
        f' - min by ({_CONTAINER_LABELS}) (min_over_time({metric}[{conventions.duration(window)}]))'
    )


#: A container that restarted `RESTARTS` times within `RESTART_WINDOW`, named
#: with its pod's owner and the reason its last run ended. `kube_pod_owner`
#: holds a series per owner of the pod, the controller's marked
#: `owner_is_controller="true"`, and one with every owner label empty for a pod
#: that has none, which the matcher keeps too; `kube_pod_container_status_last_terminated_reason`
#: holds one series, valued 1, under the reason the container's last
#: termination carries, `OOMKilled`, `Error` and the rest (`internal/store/pod.go`
#: at kube-state-metrics v2.19.1). Read across a gap, a container whose reason
#: changed holds both for the window, and `topk` keeps one, since a join
#: refuses two series on its side for one container.
CONTAINER_RESTARTING = AlertRule(
    alert='ContainerRestarting',
    expr=(
        f'({_restarts_within(RESTART_WINDOW)} >= {RESTARTS})'
        ' * on (namespace, pod) group_left (owner_kind, owner_name)'
        f' max by (namespace, pod, owner_kind, owner_name) ({_newest('kube_pod_owner{owner_is_controller!="false"}')})'
        f' * on ({_CONTAINER_LABELS}) group_left (reason)'
        f' topk by ({_CONTAINER_LABELS}) (1, {_newest("kube_pod_container_status_last_terminated_reason")})'
    ),
    tier=Tier.ACTIONABLE,
    summary='A container keeps restarting',
    playbook=Playbook('docs/operations.md', '13.1'),
)


def _short(kind: str, spec: str, available: str) -> str:
    """Each workload of `kind` whose newest count of available replicas is under its newest spec, by its namespace and name."""
    by = f'namespace, {kind}'
    return f'max by ({by}) ({_newest(spec)}) > max by ({by}) ({_newest(available)})'


#: A Deployment or a StatefulSet with fewer available replicas than its spec
#: asks for, for one and a half of `PROGRESS_DEADLINE` (`conventions.max_age`,
#: the one rule for late): longer than one step of a rollout that is making
#: progress leaves it short, since a step that makes no progress for the
#: deadline is the Deployment controller's failed rollout. A rolling update at
#: a Deployment's default `maxUnavailable`, a quarter of its replicas rounded
#: down, keeps every replica of a Deployment of fewer than four available
#: until its replacement is; a larger one, a `Recreate` one, and a
#: StatefulSet's rolling update leave a replica short until its replacement is
#: ready, for as long as its image takes to pull and the pod to start. The
#: deadline bounds each step and not the rollout, so one that replaces several
#: replicas in turn is short through every step, and raises the alert where
#: those steps together outlast the hold. The
#: counts are kube-state-metrics' (`docs/metrics/workload/deployment-metrics.md`
#: and `statefulset-metrics.md` at v2.19.1): a Deployment's
#: `kube_deployment_spec_replicas` and `kube_deployment_status_replicas_available`,
#: a StatefulSet's `kube_statefulset_replicas` and
#: `kube_statefulset_status_replicas_available`. A workload scaled to zero
#: asks for none, and is never short.
WORKLOAD_UNAVAILABLE = AlertRule(
    alert='WorkloadUnavailable',
    expr=(
        f'{_short("deployment", "kube_deployment_spec_replicas", "kube_deployment_status_replicas_available")}'
        f' or {_short("statefulset", "kube_statefulset_replicas", "kube_statefulset_status_replicas_available")}'
    ),
    tier=Tier.ACTIONABLE,
    summary='A Deployment or StatefulSet has fewer available replicas than it asks for',
    playbook=Playbook('docs/operations.md', '13.2'),
    pending=conventions.max_age(PROGRESS_DEADLINE),
)


def rule_group_spec(group: RuleGroup) -> dict[str, object]:
    """One rule group as a `VMRule` spells it, every alert labeled with its tier and annotated with the rest."""
    return {'name': group.name, 'rules': [_rule_spec(rule) for rule in group.rules]}


def _rule_spec(rule: AlertRule | RecordingRule) -> dict[str, object]:
    if isinstance(rule, RecordingRule):
        return {'record': rule.record, 'expr': rule.expr}
    return {
        'alert': rule.alert,
        'expr': rule.expr,
        **({'for': conventions.duration(rule.pending)} if rule.pending is not None else {}),
        'labels': {**rule.labels, TIER_LABEL: rule.tier.value},
        'annotations': {'summary': rule.summary, 'playbook': str(rule.playbook)},
    }


#: Every rule the component declares but the scrape-target family and the
#: kubeconfig copy's, by group (rfc-007 §7.2): the rules whose inputs that
#: family is derived from, so a new group of rules joins this tuple
#: (`rule_groups`).
ALERT_GROUPS: Sequence[RuleGroup] = (
    RuleGroup(
        'alert-channel',
        (
            # A notification alertmanager failed to deliver, Home Assistant's
            # webhook among them (`notify/notify.go` L315-332 at alertmanager
            # v0.32.1). When it is that webhook which fails, this alert cannot
            # reach the phone either; the operations repository's poller is
            # the leg that carries it (architecture.md §4.3).
            AlertRule(
                alert='AlertNotificationsFailing',
                expr='increase(alertmanager_notifications_failed_total[15m]) > 0',
                tier=Tier.ACTIONABLE,
                summary='Alertmanager is failing to deliver notifications',
                playbook=Playbook('docs/operations.md', '4'),
            ),
            HEARTBEAT,
        ),
    ),
    RuleGroup(
        'nodes',
        (
            AlertRule(
                alert='NodeNotReady',
                expr='kube_node_status_condition{condition="Ready",status="true"} == 0',
                tier=Tier.ACTIONABLE,
                summary='A node is not ready',
                playbook=Playbook('docs/operations.md', '3'),
                pending=dt.timedelta(minutes=10),
            ),
        ),
    ),
    RuleGroup('workloads', (CONTAINER_RESTARTING, WORKLOAD_UNAVAILABLE)),
    RuleGroup('backup-freshness', tuple(_freshness(retention) for retention in conventions.RETENTION_CLASSES)),
    RuleGroup(
        'metrics-store',
        (
            # A row a store accepted over the wire and did not keep, one
            # series per reason (`lib/timeserieslimits/timeseries_limits.go`
            # L52-63 and `app/vmstorage/main.go` L489-497 at VictoriaMetrics
            # v1.150.0). A series is lost whole, and nothing else reports it:
            # vmagent counts the row as delivered.
            AlertRule(
                alert='MetricsDropped',
                expr='increase(vm_rows_ignored_total[30m]) > 0',
                tier=Tier.ACTIONABLE,
                summary='The metrics store is ignoring rows it is sent',
                playbook=Playbook('docs/operations.md', '6.1'),
            ),
        ),
    ),
    *READING_GROUPS,
    RuleGroup('scheduled-jobs', tuple(rule for job in schedule.SCHEDULED_JOBS for rule in scheduled_job_rules(job))),
)


# -- The kubeconfig copy ---------------------------------------------------------

#: The name of the kubeconfig copy's alert.
KUBECONFIG_COPY = 'KubeconfigCopyExpiring'


def kubeconfig_copy(expiry: dt.datetime) -> RuleGroup:
    """`KubeconfigCopyExpiring`, firing from `KUBECONFIG_ALERT_MARGIN` before `expiry` on, until a later one moves it.

    `expiry` is the `NotAfter` of the client certificate in `k8s-base`'s copy
    of the cluster-admin kubeconfig (`kluster.lib.k8s.client_certificate_expiry`).
    The threshold is a number of seconds since the epoch, compared with the
    evaluation's own time: `vector(time())`, since PromQL compares no two bare
    scalars without `bool`, which would yield a series at every evaluation.
    """
    if expiry.tzinfo is None:
        raise ValueError(f'{expiry} names no time zone, so it is no instant')
    threshold = expiry - conventions.KUBECONFIG_ALERT_MARGIN
    return RuleGroup(
        'kubeconfig-copy',
        (
            AlertRule(
                alert=KUBECONFIG_COPY,
                expr=f'vector(time()) > {int(threshold.timestamp())}',
                tier=Tier.ACTIONABLE,
                summary="The cluster-admin kubeconfig's copies are near their client certificate's expiry",
                playbook=Playbook('docs/operations.md', '2.5'),
            ),
        ),
    )


# -- The scrape-target family ------------------------------------------------------


@dataclass(frozen=True)
class ScrapeJob:
    """A job vmagent scrapes: the `job` label its series carry, and the metric names a rule reads of it by name alone."""

    job: str
    exports: str
    """A regular expression matching, in full, the metric names this job
    exports that a selector naming no job reads. Every job a name matches is
    one the selector reads, so a name two jobs export is claimed by both."""


#: The scrape-target family's playbook.
_TARGETS_PLAYBOOK = Playbook('docs/operations.md', '6.4')

#: No target reports at all: vmagent is down, or none of what it scrapes
#: reaches the store. vmagent writes `up` for every target it scrapes, so a
#: store holding no `up` series is a scraper that stopped, whichever job is
#: watched.
SCRAPER_DOWN = AlertRule(
    alert='ScraperDown',
    expr='absent(up)',
    tier=Tier.ACTIONABLE,
    summary='No scrape target is reporting, so every alert that reads one is silent',
    playbook=_TARGETS_PLAYBOOK,
    pending=TARGET_DOWN_PENDING,
)


def target_down(job: str) -> AlertRule:
    """The job's targets report nothing: one whose scrape fails, or none listed at all, while some target reports.

    vmagent writes `up` as 0 for a target whose scrape fails, and stops writing
    it for a target that leaves service discovery, marking the series stale
    at once (`lib/promscrape/scrapework.go` L333-356 at VictoriaMetrics
    v1.150.0), so the first is `up == 0` and the second `absent`, and either
    alone misses the other. Neither holds while `ScraperDown` does: every job
    reports nothing then, and that one alert says so.
    """
    selector = f'up{{{JOB_LABEL}="{job}"}}'
    return AlertRule(
        alert='ScrapeTargetDown',
        expr=f'({selector} == 0 or absent({selector})) unless on() ({SCRAPER_DOWN.expr})',
        tier=Tier.ACTIONABLE,
        summary=f'{job} reports nothing, so the alerts that read it are silent',
        playbook=_TARGETS_PLAYBOOK,
        pending=TARGET_DOWN_PENDING,
        labels={JOB_LABEL: job},
    )


#: The names of the series a job writes into the stores rather than vmagent
#: scrapes: OCI's block-volume series, which the pull imports (`oci_metrics`).
#: No target stands for them and no `up` is written for them, so the
#: scrape-target family has nothing to watch; the pull's own rows of the
#: scheduled-job family watch them instead (`conventions.schedule.OCI_METRICS_PULL`).
IMPORTED = f'{conventions.OCI_BLOCKSTORE_METRICS}_.+'


def recorded(groups: Sequence[RuleGroup]) -> dict[str, str]:
    """Each series the groups' recording rules write, and the expression each is written from."""
    return {rule.record: rule.expr for group in groups for rule in group.rules if isinstance(rule, RecordingRule)}


def inputs(expr: str, jobs: Sequence[ScrapeJob], records: Mapping[str, str] = MappingProxyType({})) -> frozenset[str]:
    """The jobs whose series an expression reads, refusing a metric it reads by name alone that no job exports.

    A series one of `records` writes is read through the expression it is
    written from, so an alert over a reading reads the jobs the reading does.
    One of `IMPORTED` is read from no job.
    """
    read: set[str] = set()
    for selector in selectors(expr):
        if selector.metric in records:
            read |= inputs(records[selector.metric], jobs, records)
            continue
        if selector.jobs is not None:
            read |= selector.jobs
            continue
        if re.fullmatch(IMPORTED, selector.metric):
            continue
        exporters = {job.job for job in jobs if re.fullmatch(job.exports, selector.metric)}
        if not exporters:
            raise ValueError(
                f'{expr!r} reads {selector.metric!r}, which it selects by no {JOB_LABEL} and no scrape job exports'
            )
        read |= exporters
    return frozenset(read)


def scrape_targets(groups: Sequence[RuleGroup], jobs: Sequence[ScrapeJob]) -> RuleGroup:
    """The scrape-target family over `groups`: `ScraperDown`, and an alert for each job some alert of them reads."""
    records = recorded(groups)
    alerts = [rule for group in groups for rule in group.rules if isinstance(rule, AlertRule)]
    read = {job for rule in alerts for job in inputs(rule.expr, jobs, records)}
    return RuleGroup('scrape-targets', (SCRAPER_DOWN, *(target_down(job) for job in sorted(read))))


def rule_groups(jobs: Sequence[ScrapeJob]) -> tuple[RuleGroup, ...]:
    """The component's rules but the kubeconfig copy's, by group: `ALERT_GROUPS`, and the scrape-target family over them.

    The family is derived from `ALERT_GROUPS` alone, so a group of rules joins
    `ALERT_GROUPS` rather than this tuple, or the jobs it reads go unwatched.
    The kubeconfig copy's rule reads no series, so it has no job to add.
    """
    return (*ALERT_GROUPS, scrape_targets(ALERT_GROUPS, jobs))
