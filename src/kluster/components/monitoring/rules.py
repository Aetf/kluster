"""The alert rules the monitoring component declares, and what every one of them carries (rfc-007 §7.2).

**Every rule carries a tier, a summary and a playbook**: a `tier` label from
`conventions.alert.Tier`, and `summary` and `playbook` annotations, the fields
a workflow's alert carries too, so an alert reads the same whichever producer
raised it (cluster/architecture.md §4.3). Home Assistant's intake for
alertmanager and the issue receiver read them off each alert (operations.md
§4). Beside them every rule renders `playbook_url`, the address of the
playbook's document on the forge (`playbook_url`), which the issue receiver
links the playbook to: its templates can render a field but not split one
into a path and a section. The types below are
what makes a rule without one impossible to write: `AlertRule` has no default
for any of the three, the tier is the census's enumeration, and a playbook is
a document and a section, which `tests/test_monitoring.py` resolves against
the documentation for every rule the program declares, finding in it an entry
named for each one of a delivered tier, every tier but `heartbeat`
(operations.md §5). That test is the gate on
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

**Each reading is recorded, and the alerts over the readings read the
records** (`READING_GROUPS`): a group per `readings.Resource`, holding a
`RecordingRule` for every reading of it and the alerts over them. An SLO
alert compares a reading's recorded series with the reading's budget
(`readings.Budget.breach`), so its threshold is the budget the canon states,
and the alert's tier and playbook are its own (operations.md §8 and §13). A
diagnostic, a reading with no budget, opens no issue and pushes nothing, but
for `EtcdDiskStall`, a WAL fsync over a second, the disk path's marker: it is
read on the dashboard when an objective's alert sends someone there
(cluster/nodes.md §1). Beside it, `EtcdNoLeader` reads etcd's own series of
whether each member has a leader, urgent where too few have one to make a
quorum.

**Every CronJob a stack program declares is watched by the scheduled-job
family**: its `ScheduledJob` gives a *stale* alert (`stale`) and a *failed*
one (`failed`), together `scheduled_job_rules`, read off kube-state-metrics'
series for that CronJob, both `routine` and both naming the job's playbook
(operations.md §4). The job's facts are spelled once, where the CronJob and
its rules are both read: a row of `conventions.schedule.SCHEDULED_JOBS`, whose
rules this component declares, for a CronJob another component declares; the
component's own `ScheduledJob`, for a component that declares the CronJob and
its rules beside it, rendered by `rule_group_spec` as this component renders
its own. A CronJob a chart renders is not a stack program's and has no job:
whether one a chart bump brings in needs watching is the bump's review to say
(operations.md §1).

**Every application's container, every Deployment, StatefulSet and
DaemonSet, every application's route at the front door and the gate's
ExternalAuth check are watched by the workload family**, whatever program or
chart declares them: the SLO alerts over the readings of
`readings.Resource.WORKLOADS`, each at the budget rule 6 holds a wave to, so
what stops a wave alerts between waves at the same bound. Each names
operations.md §13. The portal's readings (`readings.Resource.PORTAL`) are
recorded and drawn, and carry no alert.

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

**Every certificate cert-manager issues is watched by
`CertificateRenewalOverdue`** (`CERTIFICATE_RENEWAL_OVERDUE`), whatever
program or chart declares it: kube-state-metrics publishes each
`Certificate`'s renewal time and its `Ready` condition (`custom_resources`),
and the rule fires on one whose renewal time has passed by more than
`CERTIFICATE_RENEWAL_GRACE`, or whose `Ready` condition has stood at anything
but `True` for longer than `CERTIFICATE_NOT_READY_BOUND`. It watches the
renewal for its failure rather than the leaf for its date: a renewal that
fails leaves the renewal time where it was, and so does a controller that
stopped, so either is reported a grace after the renewal fell due, inside
what is left of the leaf's life at that time. It is `routine`, and its
playbook is operations.md §14.1.

**A line lost on its way into the log store raises `LogsDropped`**
(`LOGS_DROPPED`): an agent that dropped lines from its buffer at its bound,
dropped a block the store refused, or skipped a line it could not read, and
the store that did not keep a row it was sent (`components.monitoring.logs`).
It is `routine`, the counterpart of `MetricsDropped`, and its playbook is
operations.md §15.1. Its series reading zero over a span is one of the
conditions under which the store holds the span whole.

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
from kluster.components.monitoring import issues, logs
from kluster.conventions import schedule
from kluster.conventions.alert import Playbook, Tier
from kluster.conventions.schedule import ScheduledJob
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import ETCD_JOB, LOG_AGENT_JOB, LOG_STORE_JOB, SCRAPE_INTERVAL
from kluster.lib.monitoring.readings import Reading, Resource
from kluster.lib.monitoring.selectors import JOB_LABEL, selectors

__all__ = (
    'ALERT_GROUPS',
    'BACKUP_SOURCE_CREATED',
    'BACKUP_SYNC_TIME',
    'BASE_BACKUP_STORE_CREATED',
    'BASE_BACKUP_TIME',
    'CERTIFICATE_NOT_READY_BOUND',
    'CERTIFICATE_READY',
    'CERTIFICATE_READY_TRANSITION_TIME',
    'CERTIFICATE_RENEWAL_GRACE',
    'CERTIFICATE_RENEWAL_OVERDUE',
    'CERTIFICATE_RENEWAL_TIME',
    'CLASS_LABEL',
    'HEARTBEAT',
    'HEARTBEAT_REPEAT',
    'HEARTBEAT_TIMER',
    'IMPORTED',
    'ISSUE_LEG_CHECK_IN',
    'ISSUE_LEG_WINDOW',
    'KIND_LABEL',
    'KUBECONFIG_COPY',
    'LOGS_DROPPED',
    'PLAYBOOK_URL_ANNOTATION',
    'READING_GROUPS',
    'SCRAPER_DOWN',
    'SERVER_LABEL',
    'SLO_ALERTS',
    'TARGET_DOWN_PENDING',
    'TIER_LABEL',
    'AlertRule',
    'RecordingRule',
    'RuleGroup',
    'ScrapeJob',
    'failed',
    'inputs',
    'kubeconfig_copy',
    'playbook_url',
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

#: How often alertmanager repeats each check-in: the cluster's to Home
#: Assistant, whose timer it restarts, and the issue leg's to the issue
#: receiver, which rewrites its standing issue.
HEARTBEAT_REPEAT = dt.timedelta(minutes=10)

#: How long the issue receiver may complete no write before the issue leg
#: reads as stopped, and the cluster's check-in stops with it: three of the
#: issue leg's check-ins, each of which is a write. A longer window rides out
#: more of GitHub's own incidents without a push, and reports a dead leg later
#: (operations.md §4).
ISSUE_LEG_WINDOW = 3 * HEARTBEAT_REPEAT

#: The receiver's count of its writes at GitHub, one series per API and status,
#: whose `api="issues"` series rises once for each issue it wrote and on no
#: failure (`issues`).
_ISSUE_WRITES = 'github_api_requests_total'

#: The annotation the playbook's address on the forge travels under (`playbook_url`).
PLAYBOOK_URL_ANNOTATION = 'playbook_url'

#: The branch of the deployment repository a playbook's address reads: the
#: one every merge lands on, so a link follows the playbook as it changes.
_PLAYBOOK_BRANCH = 'main'


def playbook_url(playbook: Playbook) -> str:
    """The address of the playbook's document on the forge, where a reader of an alert opens it.

    The document alone, since an anchor GitHub gives a section is derived from
    the heading's words, which a section number does not carry; the section
    travels beside it in the `playbook` annotation.
    """
    return f'https://github.com/{conventions.forge.DEPLOYMENT.full_name}/blob/{_PLAYBOOK_BRANCH}/{playbook.document}'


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
#: at plugin-barman-cloud v0.14.0). One series per server name the plugin
#: records on the store, under `SERVER_LABEL`, and the rule reads the newest
#: of a store's entries. Each carries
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

#: The series a certificate's renewal is watched by: the time cert-manager
#: renews each `Certificate` at, `.status.renewalTime`, two thirds of the way
#: through its leaf's life where the certificate sets neither `renewBefore`
#: nor `renewBeforePercentage` (`pkg/util/pki/renewaltime.go` at cert-manager
#: v1.21.1). A renewal that succeeds moves it forward; one that fails leaves
#: it where it was. One series per certificate, under its `namespace` and `name`; a certificate never
#: issued has none. kube-state-metrics publishes it off the certificate
#: (`custom_resources`).
CERTIFICATE_RENEWAL_TIME = 'kube_customresource_certmanager_certificate_renewal_time_seconds'

#: Each certificate's `Ready` condition, under the same labels: 1 where its
#: status is `True`, and 0 where it is `False` or `Unknown`. cert-manager holds
#: it `True` while the Secret holds a certificate that matches the spec and has
#: not expired, a renewal under way included, so a certificate that is not
#: ready is one whose clients are served a missing, mismatched or expired
#: certificate (`NewReadinessPolicyChain` in
#: `internal/controller/certificates/policies/policies.go` at v1.21.1).
CERTIFICATE_READY = 'kube_customresource_certmanager_certificate_ready'

#: When each certificate's `Ready` condition last changed its status, under the
#: same labels: with `CERTIFICATE_READY`, how long a certificate has stood not
#: ready, read off the condition rather than off how long a rule has held.
CERTIFICATE_READY_TRANSITION_TIME = 'kube_customresource_certmanager_certificate_ready_transition_time_seconds'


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


#: The cluster's check-in: a rule that fires while the issue leg writes, which
#: alertmanager repeats to Home Assistant every `HEARTBEAT_REPEAT`. It holds
#: only while the issue receiver has completed a write within
#: `ISSUE_LEG_WINDOW`, read off its count under its own job, so a receiver
#: whose series does not exist reads as stopped too, and the scrape-target
#: family watches that job as it watches every job an alert reads. A cluster
#: that stops evaluating rules, or stops delivering them on either leg, stops
#: restarting the timer, and its expiry is the alert (rfc-007 §7.3,
#: operations.md §4).
HEARTBEAT = AlertRule(
    alert='ClusterCheckIn',
    expr=(
        f'sum(increase({_ISSUE_WRITES}{{{JOB_LABEL}="{issues.JOB}", api="issues"}}'
        f'[{conventions.duration(ISSUE_LEG_WINDOW)}])) > 0'
    ),
    tier=Tier.HEARTBEAT,
    summary="The cluster's alerting is evaluating rules and delivering them",
    playbook=Playbook('docs/operations.md', '4'),
)

#: The issue leg's check-in: a rule that always fires, which alertmanager
#: repeats to the issue receiver alone every `HEARTBEAT_REPEAT`. Each repeat is
#: a search and a rewrite of one standing issue in the ops repository, made
#: with the alerts App's token on the path every alert issue takes, so the
#: receiver's count of the writes it completed rises with each one while the
#: key, the installation, its permission, the egress and GitHub all hold
#: (operations.md §4).
ISSUE_LEG_CHECK_IN = AlertRule(
    alert='IssueLegCheckIn',
    expr='vector(1)',
    tier=Tier.HEARTBEAT,
    summary="The cluster's issue leg is writing the ops repository's alert issues",
    playbook=Playbook('docs/operations.md', '4'),
)


# -- The readings and their SLO alerts ----------------------------------------------

#: Where the SLO alerts' playbooks are: operations.md §8 for the control planes'
#: readings and §13 for the workloads', a subsection per kind.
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

#: Whether each member has a leader, 1 or 0, as its own listener reports it.
_HAS_LEADER = readings.series('etcd_server_has_leader', job=ETCD_JOB)

#: Fewer members have a leader than make a quorum, so every write the cluster
#: makes has stopped: the quorum the gate reads (`readings.QUORUM_HELD`) at an
#: instant, so the alert's hold, and not a reading's window, decides when it
#: fires. A member whose series is absent, down or unscraped, counts as one
#: without a leader, so two members down read as quorum lost whatever the
#: third reports; a job no member of which reports is the scrape-target
#: family's.
_QUORUM_LOST = f'({readings.QUORUM_HELD}) == 0'

#: The alerts over the readings, by the resource whose readings they read
#: (Aetf/kluster-ops#790 §5). `urgent` for the alerts the operator ruled must
#: be acted on within minutes (cluster/architecture.md §4.3), and
#: `routine` for every other. An alert whose budget passes a glitch, the gate's
#: check's errors and latency and each route's, is held for the glitch, so a
#: spell that stays inside it does not fire.
SLO_ALERTS: Mapping[Resource, Sequence[AlertRule]] = MappingProxyType(
    {
        Resource.ETCD: (
            # A diagnostic's marker rather than an SLO alert: the reading has
            # no budget, and a stall over a second is what traces a breach of
            # the control plane's objective to the boot volume (nodes.md §1.2).
            AlertRule(
                alert='EtcdDiskStall',
                expr=f'{_reading("etcd_wal_fsyncs_over_1s", _FIVE).record}{{{readings.CONTROL_PLANE}}} > 0',
                tier=Tier.ROUTINE,
                summary='An etcd member waited over a second for a WAL fsync',
                playbook=Playbook(_SLO_PLAYBOOKS, '8.1'),
            ),
            # Quorum lost is the control plane's objective breached (nodes.md
            # §1); one member without a leader fails the requests its own API
            # server takes while its peers keep the cluster writing.
            AlertRule(
                alert='EtcdNoLeader',
                expr=_QUORUM_LOST,
                tier=Tier.URGENT,
                summary="Too few of etcd's members have a leader to make a quorum",
                playbook=Playbook(_SLO_PLAYBOOKS, '8.2'),
                pending=dt.timedelta(minutes=1),
            ),
            AlertRule(
                alert='EtcdNoLeader',
                expr=f'{_HAS_LEADER} == 0 unless on() ({_QUORUM_LOST})',
                tier=Tier.ROUTINE,
                summary='An etcd member has no leader',
                playbook=Playbook(_SLO_PLAYBOOKS, '8.2'),
                pending=dt.timedelta(minutes=1),
            ),
        ),
        Resource.WORKLOADS: (
            slo(
                _reading('container_restarts', dt.timedelta(hours=2)),
                alert='ContainerRestartLoop',
                tier=Tier.ROUTINE,
                summary="An application's container restarted twice within 2 hours",
                section='13.1',
            ),
            slo(
                _reading('containers_oom_killed', _FIVE),
                alert='ContainerOomKilled',
                tier=Tier.ROUTINE,
                summary='A container was killed for its memory',
                section='13.2',
            ),
            slo(
                _reading('workloads_short', _TEN),
                alert='WorkloadShort',
                tier=Tier.URGENT,
                summary='A workload has been short of its ready replicas for 10 minutes',
                section='13.3',
            ),
            slo(
                _reading('gate_check_errors', _FIVE),
                alert='GateCheckErrors',
                tier=Tier.URGENT,
                summary="The gate's ExternalAuth check is failing to reach the portal",
                section='13.4',
                pending=_TEN,
            ),
            slo(
                _reading('gate_check_seconds', _FIVE),
                alert='GateCheckSlow',
                tier=Tier.ROUTINE,
                summary="The gate's ExternalAuth check is answered slower than 1 s at the 99th percentile",
                section='13.5',
                pending=_TEN,
            ),
            slo(
                _reading('route_errors', _FIVE),
                alert='RouteErrors',
                tier=Tier.URGENT,
                summary='A route at the front door is answering server errors',
                section='13.6',
                pending=_TEN,
            ),
            slo(
                _reading('route_seconds', _FIVE),
                alert='RouteSlow',
                tier=Tier.ROUTINE,
                summary='A route at the front door is answered slower than 1 s at the 99th percentile',
                section='13.7',
                pending=_TEN,
            ),
        ),
    }
)

#: A group per resource: each reading's recording rule, then the alerts that
#: read them, which vmalert evaluates after the records in each round.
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
        tier=Tier.ROUTINE,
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

#: How far back a rule reads each of kube-state-metrics' series, so that a
#: gap in them leaves its verdict standing:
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
        tier=Tier.ROUTINE,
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
        tier=Tier.ROUTINE,
        summary=f"{job.cronjob}'s last run failed",
        playbook=job.playbook,
        pending=job.deadline,
    )


def scheduled_job_rules(job: ScheduledJob) -> tuple[AlertRule, AlertRule]:
    """The scheduled-job family's two rules over one job: `stale`, then `failed`."""
    return stale(job), failed(job)


# -- The certificates --------------------------------------------------------------

#: How far past its renewal time a certificate may stand before
#: `CertificateRenewalOverdue` fires. Let's Encrypt's shortest leaf lives 160
#: hours (the `shortlived` profile, <https://letsencrypt.org/docs/profiles/>),
#: and a renewal falls due with a third of a leaf's life left where the
#: certificate sets neither `renewBefore` nor `renewBeforePercentage`, so a
#: day's grace leaves more than a day to act on that leaf, and more on any
#: longer one: a constant set from the shortest lifetime holds as Let's
#: Encrypt shortens its lifetimes towards it. A certificate that renews closer
#: to its expiry than the grace and the time to act is reported by the
#: not-ready form alone, once it has expired. It is past cert-manager's first four retries of a
#: failed issuance, an hour after the failure and then at doubling intervals
#: (`shouldBackoffReissuingOnFailure` in
#: `pkg/controller/certificates/trigger/trigger_controller.go` and its
#: defaults in `internal/apis/config/controller/v1alpha1/defaults.go` at
#: v1.21.1), so a failure one of them repairs does not fire.
CERTIFICATE_RENEWAL_GRACE = dt.timedelta(days=1)

#: How long a certificate may stand not ready before `CertificateRenewalOverdue`
#: fires: past cert-manager's first retry of a failed issuance, an hour after
#: the failure, with the minutes an issuance over DNS-01 takes beside it. An
#: issuance that the first retry completes does not fire, and a certificate
#: never issued, or whose Secret is gone or no longer matches its spec, is
#: reported within hours rather than at its renewal time.
CERTIFICATE_NOT_READY_BOUND = dt.timedelta(hours=2)


def _certificate(metric: str) -> str:
    """One series per certificate of `metric`, read across a gap in kube-state-metrics' series (`_SERIES_BRIDGE`).

    Across a move of kube-state-metrics, `max by` reads the two pods' series
    of a certificate as one: the later of two times, and ready where either
    reads it so, which delays the alert by no more than the window.
    """
    return f'max by (namespace, name) (last_over_time({metric}[{conventions.duration(_SERIES_BRIDGE)}]))'


#: A certificate past its renewal time by more than the grace, or not ready
#: for longer than the bound: one alert per certificate, under its `namespace`
#: and `name`, which a certificate both overdue and not ready raises once.
CERTIFICATE_RENEWAL_OVERDUE = AlertRule(
    alert='CertificateRenewalOverdue',
    expr=(
        f'time() - {_certificate(CERTIFICATE_RENEWAL_TIME)} > {conventions.duration(CERTIFICATE_RENEWAL_GRACE)}'
        f' or (time() - {_certificate(CERTIFICATE_READY_TRANSITION_TIME)}'
        f' > {conventions.duration(CERTIFICATE_NOT_READY_BOUND)}'
        f' and on (namespace, name) {_certificate(CERTIFICATE_READY)} == 0)'
    ),
    tier=Tier.ROUTINE,
    summary='A certificate cert-manager renews is overdue for renewal, or has stayed not ready',
    playbook=Playbook('docs/operations.md', '14.1'),
)


#: The window `LogsDropped` reads each count of lost lines over, which is also
#: how long it stays firing after the last line lost.
_LOGS_DROPPED_WINDOW = dt.timedelta(minutes=30)

#: The label `LogsDropped` tells one cause of a loss from another by:
#: `vl_rows_dropped_total`'s own, and given to each counter that carries none.
_CAUSE_LABEL = 'reason'


def _lost(metric: str, jobs: Sequence[str], cause: str | None = None) -> str:
    """The lines a counter of `jobs` says were lost over the window, one series per job, node and cause, where any were.

    A counter with no `cause` carries its own `reason`, of which `debug`
    counts rows a request asked to have parsed and not stored, no loss.
    `cause` is the `reason` given to a counter that carries none. Each
    counter is held to its losses, since an alert fires on every series its
    expression returns.
    """
    jobs_matcher = f'{JOB_LABEL}=~"{"|".join(jobs)}"'
    window = conventions.duration(_LOGS_DROPPED_WINDOW)
    if cause is None:
        selector = f'{metric}{{{jobs_matcher}, {_CAUSE_LABEL}!="debug"}}'
        return f'sum by ({JOB_LABEL}, node, {_CAUSE_LABEL}) (increase({selector}[{window}])) > 0'
    lost = f'sum by ({JOB_LABEL}, node) (increase({metric}{{{jobs_matcher}}}[{window}])) > 0'
    return f'label_replace({lost}, "{_CAUSE_LABEL}", "{cause}", "", "")'


#: A line lost on its way into the log store, wherever it was lost: one alert
#: per job, node and cause, its identity, so an agent's restart, which puts
#: its counts under a new `pod` and `instance`, is the same alert. The store's
#: series carry no `node`, being its Service's. The causes are the rows a
#: counter names by its own `reason`, and beside them `too_long_line`,
#: `buffer_full` and `refused` (`components.monitoring.logs`).
LOGS_DROPPED = AlertRule(
    alert='LogsDropped',
    expr=' or '.join(
        (
            _lost(logs.ROWS_DROPPED, (LOG_AGENT_JOB, LOG_STORE_JOB)),
            _lost(logs.TOO_LONG_LINES, (LOG_AGENT_JOB, LOG_STORE_JOB), 'too_long_line'),
            _lost(logs.BUFFER_DROPPED, (LOG_AGENT_JOB,), 'buffer_full'),
            _lost(logs.REFUSED, (LOG_AGENT_JOB,), 'refused'),
        )
    ),
    tier=Tier.ROUTINE,
    summary='Lines are being lost on their way into the log store',
    playbook=Playbook('docs/operations.md', '15.1'),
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
        'annotations': {
            'summary': rule.summary,
            'playbook': str(rule.playbook),
            PLAYBOOK_URL_ANNOTATION: playbook_url(rule.playbook),
        },
    }


#: Every rule the component declares but the scrape-target family and the
#: kubeconfig copy's, by group (rfc-007 §7.2): the rules whose inputs that
#: family is derived from, so a new group of rules joins this tuple
#: (`rule_groups`).
ALERT_GROUPS: Sequence[RuleGroup] = (
    RuleGroup(
        'alert-channel',
        (
            # A notification alertmanager failed to deliver to either
            # receiver, Home Assistant's webhook or the issue receiver
            # (`notify/notify.go` L315-332 at alertmanager v0.32.1). The
            # series carries `integration="webhook"` for both, so the alert
            # does not say which. It is `routine`, an issue: a failing Home
            # Assistant webhook is reported there, and a failing issue leg
            # by the cluster's check-in, which stops; while the issue leg
            # fails, this alert stands on alertmanager's own list
            # (operations.md §4).
            # One alert per integration, its identity: the series' own
            # `instance`, alertmanager's pod address, and its `reason` would
            # make an alert of each, and a restart of alertmanager a new one.
            AlertRule(
                alert='AlertNotificationsFailing',
                expr='sum by (integration) (increase(alertmanager_notifications_failed_total[15m])) > 0',
                tier=Tier.ROUTINE,
                summary='Alertmanager is failing to deliver notifications',
                playbook=Playbook('docs/operations.md', '4'),
            ),
            HEARTBEAT,
            ISSUE_LEG_CHECK_IN,
        ),
    ),
    RuleGroup(
        'nodes',
        (
            # One alert per node, its identity: kube-state-metrics' own
            # `instance` and `pod` on the series would make a restart of it a
            # new alert for a node that is still down.
            AlertRule(
                alert='NodeNotReady',
                expr='max by (node) (kube_node_status_condition{condition="Ready",status="true"}) == 0',
                tier=Tier.URGENT,
                summary='A node is not ready',
                playbook=Playbook('docs/operations.md', '3'),
                pending=dt.timedelta(minutes=10),
            ),
        ),
    ),
    RuleGroup('backup-freshness', tuple(_freshness(retention) for retention in conventions.RETENTION_CLASSES)),
    RuleGroup('certificates', (CERTIFICATE_RENEWAL_OVERDUE,)),
    RuleGroup(
        'metrics-store',
        (
            # A row a store accepted over the wire and did not keep, one
            # series per reason (`lib/timeserieslimits/timeseries_limits.go`
            # L52-63 and `app/vmstorage/main.go` L489-497 at VictoriaMetrics
            # v1.150.0). A series is lost whole, and nothing else reports it:
            # vmagent counts the row as delivered. One alert per job and
            # reason, its identity: the store's or vmagent's own `instance`
            # and `pod` would make a restart of it a new alert.
            AlertRule(
                alert='MetricsDropped',
                expr='sum by (job, reason) (increase(vm_rows_ignored_total[30m])) > 0',
                tier=Tier.ROUTINE,
                summary='The metrics store is ignoring rows it is sent',
                playbook=Playbook('docs/operations.md', '6.1'),
            ),
        ),
    ),
    RuleGroup('log-store', (LOGS_DROPPED,)),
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
                tier=Tier.ROUTINE,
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
    tier=Tier.URGENT,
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

    It is one alert per job, labeled with the job alone, which is its
    identity (operations.md §6.4): the failing branch takes the lowest `up`
    of the job's targets, and `absent` carries the selector's `job`, so a
    target that fails and one that leaves discovery are the same alert, and
    so is a target replaced under a new `instance` or `pod`.
    """
    selector = f'up{{{JOB_LABEL}="{job}"}}'
    return AlertRule(
        alert='ScrapeTargetDown',
        expr=f'(min by ({JOB_LABEL}) ({selector}) == 0 or absent({selector})) unless on() ({SCRAPER_DOWN.expr})',
        tier=Tier.ROUTINE,
        summary=f'{job} reports nothing, so the alerts that read it are silent',
        playbook=_TARGETS_PLAYBOOK,
        pending=TARGET_DOWN_PENDING,
        labels={JOB_LABEL: job},
    )


#: The names of the series a job writes into the stores rather than vmagent
#: scrapes: OCI's series of each namespace the pull imports (`oci_metrics`).
#: No target stands for them and no `up` is written for them, so the
#: scrape-target family has nothing to watch; the pull's own rows of the
#: scheduled-job family watch them instead (`conventions.schedule.OCI_METRICS_PULL`).
IMPORTED = f'({"|".join(conventions.OCI_PULLED_METRICS)})_.+'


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
