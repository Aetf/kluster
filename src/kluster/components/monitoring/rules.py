"""The alert rules the monitoring component declares, and what every one of them carries (rfc-007 §7.2).

**Every rule carries a tier, a summary and a playbook**: a `tier` label from
`conventions.alert.Tier`, and `summary` and `playbook` annotations, the fields
a workflow's alert carries too, so an alert reads the same whichever producer
raised it (cluster/architecture.md §4.3). Home Assistant's intake for
alertmanager and the issue receiver read them off each alert (operations.md
§4). Beside them every rule renders `playbook_url`, the address of the
playbook's document on the forge (`playbook_url`), which the issue receiver
links the playbook to: its templates can take a known document off a
citation, as the link's text does, but not split any citation into a path and
a section. The types below are
what makes a rule without one impossible to write: `AlertRule` has no default
for any of the three, the tier is the census's enumeration, and a playbook is
a document and a section, which `tests/test_monitoring.py` resolves against
the documentation for every rule the program declares, finding in it an entry
named for each one of a delivered tier, every tier but `heartbeat`
(operations.md §5). That test is the gate on
the playbook rule -- an alert whose response procedure is not written down is
not shipped (architecture.md §4.3).

**An alert says who is in trouble, what is wrong, what that means, what to do
first, and how much** (architecture.md §4.3). A rule declares its `subject`,
its `title`, its `meaning`, its `first_step` and its `reading`, none with a
default, and `rule_group_spec` renders each as the annotation of its name,
beside the summary, `<subject> <title>`, or the title alone where the rule
has no subject.

- **A subject is the values of the labels that tell one alert of its rule
  from another, joined by punctuation, and no word of either language.** A
  rule that raises one alert has none, and its title names the thing.
- **An alert's text is Chinese and plain**: a title of at most `TITLE_LENGTH`
  characters, a meaning and a first step of at most `LINE_LENGTH` each, one
  line each and no template. The first step is the playbook entry's own first
  step, and runs no command the entry's first step does not.

The reading is a template over the alert's value, a `query`, and the bounds
and dates the program holds, and the only text that moves: a subject reads no
value, so the summary stays the same for the alert's whole life while the
reading follows it. `AlertRule` refuses what of that form a check can read
(its docstring says what). **An alert's labels are its rule's own
and the labels its subject names, and no other** (`named`): the
expression aggregates to what tells one alert of the rule from another, so
the summary names each of them, and a restart of an exporter, which changes
`instance` and `pod`, is never a new alert. `tests/test_alert_evaluation.py`
holds every rule to it over the labels each case's alerts keep, and an SLO
alert's subject names its reading's `per` (`slo`).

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
diagnostic, a reading with no budget, is read on the dashboard when an
objective's alert sends someone there (cluster/nodes.md §1), and opens no
issue and pushes nothing, but for two. `EtcdDiskStall` is a WAL fsync over a
second, the disk path's marker. `EtcdStoreFilling` is the largest member's
database file, `routine` past half of what the hourly snapshot has room for
and `urgent` past half of its quota, at which every write the cluster makes
stops (nodes.md §1.2). Beside them, `EtcdNoLeader` reads etcd's own
series of whether each member has a leader, urgent where they show its
quorum lost, and `EtcdNoWrites`, urgent, its count of the puts it applied,
which stands still where writes stop for any cause; and `FrontErrors` reads
Envoy's own series of a node whose front refuses every request.

**Every backed claim's last copy is watched for being empty, beside its
freshness** (`BACKUP_SIZE_GROUP`), over the files the backup-sizes reader
serves for each claim (`components.monitoring.backup_sizes`), by the claim's
namespace and repository, which every generation of the claim shares.
`BackupEmpty` fires where the last copy has read no file for longer than a day
(`BACKUP_EMPTY`), and compares it with no copy before it, so a claim that was
empty from its first copy is a finding, and one that holds less than it did is
none. A claim declared as one that may be empty
(`components.apps.storage.backed`) is served by no series and judged by
neither rule. `BackupFilesUnread` fires where a sync succeeded and the reader
could not read what it copied, which may then be nothing. Both are `routine`,
and their playbook is operations.md §12.1.

**A claim that gets no volume, a claim of `local` that fills, and each node's
thin pool are watched by the volume family** (`VOLUME_RULES`), all `routine`.
`ClaimPending` is a claim still pending while a pod waits to mount it,
`ClaimFilling` a claim of the class `local` past `CLAIM_FILLING_SHARE` of its
filesystem, `PoolFilling` a node's pool whose data or metadata space is past
a bound admission does not explain, and `PoolMissing` a node whose driver
reports and serves no thin pool, or whose pool's figures stand still, which
would keep `PoolFilling` silent. Their playbooks are operations.md §12.2 to
§12.4.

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
what stops a wave alerts between waves at the same bound. Beside them,
`FrontErrors` fires for a node whose Envoy answers with an error of its own
and forwards no request (`_front_errors`), which `RouteErrors` cannot see,
since no route counts such a request. Each names operations.md §13. The
portal's readings (`readings.Resource.PORTAL`) are recorded and drawn, and
carry no alert.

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
watch instead (`IMPORTED`). `up`, which vmagent writes for every target, adds
no job where the selector names none, and an expression that reads no job
beside it is refused. A recording rule no alert reads adds no job.
`ScraperDown` is the one alert for every job at once, when no target reports
at all. The per-job alerts hold back then, and whenever no target on any cloud
node answers (`CLOUD_NODES_UNREAD`). That is `CloudNodesUnreachable`, `urgent`,
where the home has the internet, and nothing where it has none, since the
home's uplink is all that is lost then (operations.md §6.4 and §3).
`AlertNotificationsFailing` holds back then too, and for
`NOTIFICATIONS_SETTLE` after, since the posts an outage of the home stopped
stay in the window it counts over (operations.md §4).

**Every alert reads kube-state-metrics' series over a range**, so a restart
of it, which leaves a gap in every one of them, changes no alert's verdict:
an alert that reads a series' value at a moment reads its last value across
the gap (`jobs.bridged`), today `NodeNotReady`, `NodeGpuUnavailable`,
`BackupStale`, the scheduled-job family, `CertificateRenewalOverdue`,
`ClaimPending` and `ClaimFilling`; an alert over a reading
reads what the reading does, over its window and, at the window's start,
through the same bridge. What decides a series is kube-state-metrics' is the
job it is read from, by its `job` or by the job's `exports`, and `inputs`
refuses an alert of `ALERT_GROUPS` that reads one at an instant or over a
range shorter than `TARGET_DOWN_PENDING`, through the recording rules it
reads too, so such an alert written to read one bare is refused where the
program declares it.

**Each boot of a node raises `NodeBooted`**, planned or not: one alert per
node, firing from the boot's first scrape until `NODE_BOOTED_WINDOW` after the
boot, so a boot later than that is a firing of its own, and one sooner keeps
the alert firing. It reads the node's boot time over the whole window, so a gap in the
node exporter's series neither ends the alert nor starts it. It is `routine`,
and its playbook is operations.md §3.

**A node that stops offering its Intel GPU raises `NodeGpuUnavailable`**: one
alert per node, firing after five minutes when `gpu_intel_com_i915` allocatable
capacity reads zero, or disappears while `gpu_intel_com_monitoring` remains
positive. Both series are read through the bridge (`jobs.bridged`), so a
restart of kube-state-metrics neither resets the hold nor resolves the alert.
It is `routine`, and its playbook is operations.md §11.1.

**A rule whose evaluation goes on failing raises `RuleEvaluationFailing`**
(`RULE_EVALUATION_FAILING`), whatever program declares it: vmalert counts the
evaluations of each rule that failed and each group's rounds, and a rule is
failing while at least half of its evaluations do. **Where ten or more rules
go on failing, `ManyRulesFailing` is the one alert for them**
(`MANY_RULES_FAILING`), and while it holds the alerts for each rule hold back,
since what so many share is the store, or one change that broke them. Both
are evaluated by the vmalert they watch, against the same store, so they
report a refusal of some queries, and not one of every query, which ends the
cluster's check-in instead (operations.md §6.6).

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

**A line an agent or the log store counts as dropped raises `LogsDropped`**
(`LOGS_DROPPED`): an agent that dropped lines from its buffer at its bound,
dropped a block the store refused, or skipped a line it could not read, and
the store that did not keep a row it was sent (`components.monitoring.logs`).
It is `routine`, the counterpart of `MetricsDropped`, and its playbook is
operations.md §15.1. Its series reading zero over a span is one of the
conditions under which the store holds the span whole, and the others are
what no counter moves for (`components.monitoring.logs`).

**The homelab host is watched by the host family** (`HOST_RULES`), read off the
node exporter it runs (`components.monitoring.homelab_host`): its root
filesystem, its disks, its ZFS pools, its memory and its units, each before or
as it takes a guest or the volumes on the pools with it, and the age of the
snapshots it takes. `HostTextfileStale` reports a file that others of them read
and that nothing writes any more.
`HostRootDiskRunningOut` and `HostPoolUnavailable` are `urgent`, and every
other rule of it is `routine`. None reads a host that is down: the scraper is
held at the home site, whose node is a guest there, and is down with it.
`ScrapeTargetDown` reports a host that is up and does not answer. Its playbooks
are physical/homelab-host.md §7.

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
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.backup import etcd
from kluster.components.cilium import worker_gua_sync
from kluster.components.monitoring import backup_size_reader, homelab_host, issues, logs, stores
from kluster.conventions.alert import Citation, Tier
from kluster.conventions.schedule import ScheduledJob
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import (
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    LOG_AGENT_JOB,
    LOG_STORE_JOB,
    NODE_EXPORTER_JOB,
    SCRAPE_INTERVAL,
    TARGET_DOWN_PENDING,
    TOPOLVM_NODE_JOB,
    bridged,
)
from kluster.lib.monitoring.readings import Reading, Resource
from kluster.lib.monitoring.selectors import JOB_LABEL, selectors

__all__ = (
    'ALERT_GROUPS',
    'BACKUP_EMPTY',
    'BACKUP_FILES_UNREAD',
    'BACKUP_SIZE_GROUP',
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
    'CLAIM_FILES',
    'CLAIM_FILLING_SHARE',
    'CLAIM_UNREAD',
    'CLASS_LABEL',
    'CLOUD_NODES_UNREACHABLE',
    'CLOUD_NODES_UNREAD',
    'COUNT',
    'DRIVER_REQUESTS',
    'HEARTBEAT',
    'HEARTBEAT_REPEAT',
    'HEARTBEAT_TIMER',
    'HOME_ONLINE_WINDOW',
    'HOST_FAULT_WINDOW',
    'HOST_MEMORY_WINDOW',
    'HOST_RULES',
    'IMPORTED',
    'ISSUE_LEG_CHECK_IN',
    'ISSUE_LEG_REPEAT',
    'ISSUE_LEG_WINDOW',
    'KIND_LABEL',
    'KUBECONFIG_COPY',
    'LINE_LENGTH',
    'LOGS_DROPPED',
    'MANY_RULES',
    'MANY_RULES_FAILING',
    'MANY_RULES_MINUTES',
    'MANY_RULES_SPAN',
    'NODE_BOOTED_WINDOW',
    'NOTIFICATIONS_SETTLE',
    'PLAYBOOK_URL_ANNOTATION',
    'POOL_DATA_PERCENT',
    'POOL_METADATA_PERCENT',
    'POOL_READ_WINDOW',
    'POOL_SIZE',
    'READING_GROUPS',
    'RULE_EVALUATION_FAILING',
    'RULE_FAILING_MINUTES',
    'RULE_FAILING_SPAN',
    'SCRAPER_DOWN',
    'SERVER_LABEL',
    'SLO_ALERTS',
    'TIER_LABEL',
    'TITLE_LENGTH',
    'VOLUME_RULES',
    'WORKER_GUA_SYNC_GROUP',
    'WORKER_GUA_SYNC_LB_NOT_READY',
    'WORKER_GUA_SYNC_RECONCILE_FAILING',
    'WORKER_GUA_SYNC_RULES',
    'WORKER_HOME_PREFIX_DENY_DEGRADED',
    'AlertRule',
    'RecordingRule',
    'RuleGroup',
    'ScrapeJob',
    'chinese',
    'counted',
    'failed',
    'inputs',
    'kubeconfig_copy',
    'named',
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

#: How often alertmanager repeats the cluster's check-in to Home Assistant,
#: whose timer it restarts.
HEARTBEAT_REPEAT = dt.timedelta(minutes=10)

#: How often alertmanager repeats the issue leg's check-in to the issue
#: receiver, which rewrites its standing issue. Shorter than the cluster's,
#: since each write is also the reading that the home has the internet, which
#: `CloudNodesUnreachable` looks for within less than its own wait
#: (`HOME_ONLINE_WINDOW`).
ISSUE_LEG_REPEAT = dt.timedelta(minutes=5)

#: How long the issue receiver may complete no write before the issue leg
#: reads as stopped, and the cluster's check-in stops with it: several of the
#: issue leg's check-ins, each of which is a write. A longer window rides out
#: more of GitHub's own incidents without a push, and reports a dead leg later
#: (operations.md §4).
ISSUE_LEG_WINDOW = dt.timedelta(minutes=30)

#: The receiver's count of its writes at GitHub, one series per API and status,
#: whose `api="issues"` series rises once for each issue it wrote and on no
#: failure (`issues`).
_ISSUE_WRITES = 'github_api_requests_total'

#: The annotation the playbook's address on the forge travels under (`playbook_url`).
PLAYBOOK_URL_ANNOTATION = 'playbook_url'

#: The branch of the deployment repository a playbook's address reads: the
#: one every merge lands on, so a link follows the playbook as it changes.
_PLAYBOOK_BRANCH = 'main'


def playbook_url(playbook: Citation) -> str:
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

#: When each runner of a scale set was made, one series per `EphemeralRunner`,
#: under its `namespace`, its `name` and its phase in `RUNNER_PHASE_LABEL`:
#: which runners stand, and what each has come to. A runner whose controller has
#: given it no phase yet has its series without that label.
#: kube-state-metrics publishes it off the runner (`custom_resources`).
RUNNER_CREATED = 'kube_customresource_actions_ephemeral_runner_created'

#: The label carrying a runner's phase on `RUNNER_CREATED`.
RUNNER_PHASE_LABEL = 'phase'


#: An action of a template that reads a value rather than a label: the
#: alert's own, `$value` or `.Value`, or one a `query` returns. A subject
#: holds none, so the summary stays the same for the alert's whole life.
_VALUE = re.compile(r'\{\{(?:(?!\}\}).)*?(\$value|\.Value\b|\bquery\b)')

#: An action of a template, whole: what is left of a subject without them is
#: its own text.
_ACTION = re.compile(r'\{\{.*?\}\}')

#: The most characters a title holds, and a meaning or a first step.
TITLE_LENGTH = 16
LINE_LENGTH = 60

#: A label a subject names: `$labels.<name>` in its template.
_NAMED = re.compile(r'\$labels\.([A-Za-z_][A-Za-z0-9_]*)')


def named(subject: str | None) -> frozenset[str]:
    """The labels a subject names: each one its template reads off the alert, as `$labels.<name>`; none where there is no subject."""
    return frozenset(_NAMED.findall(subject or ''))


@dataclass(frozen=True, kw_only=True)
class AlertRule:
    """One alerting rule, with the fields every rule here carries and no default for any of them.

    Refused when built: a title, a meaning or a first step that is blank, over
    more than one line, longer than its bound, or a template; and a subject
    that is blank or over more than one line, that reads a value, or that
    holds anything but punctuation and spaces outside its template's actions.
    A text that holds no `{{` renders as it is written, so the three plain
    ones cannot fail in vmalert.
    """

    alert: str
    expr: str
    tier: Tier
    subject: str | None
    """Who the alert is about: the values of the labels that tell it from
    another alert of its rule, joined by punctuation, as a template over
    `$labels`; `None` where the rule raises one alert, whose title names the
    thing. The labels the alert keeps beyond `labels` are the ones it names
    (`named`)."""
    title: str
    """What is wrong, in Chinese, in at most `TITLE_LENGTH` characters."""
    meaning: str
    """What the fault means now for the person reading it, in Chinese, in at
    most `LINE_LENGTH` characters."""
    first_step: str
    """The first step of the playbook's entry in plain Chinese, in at most
    `LINE_LENGTH` characters. It runs no command the entry's first step does
    not."""
    reading: str | None
    """How much: a count against what is wanted, or a value against its
    bound, as a Chinese template over `$value`, a `query` and the program's
    own constants; `None` where the alert counts nothing."""
    playbook: Citation
    """Where the response is written. For an alert of either delivered tier,
    `URGENT` or `ROUTINE`, whether the cluster raises it or a workflow does,
    the section holds an entry named for the alert (operations.md §5), so the
    alert's name and its playbook together lead to the response. A workflow's
    alert is named by its `key` (`conventions.alert.FIELDS`)."""
    pending: dt.timedelta | None = None
    """How long the expression holds before the alert fires; `None` fires on the first evaluation."""
    labels: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    """Labels beside the tier, which tell two alerts of one name apart."""

    def __post_init__(self) -> None:
        plain = (
            ('title', self.title, TITLE_LENGTH),
            ('meaning', self.meaning, LINE_LENGTH),
            ('first step', self.first_step, LINE_LENGTH),
        )
        for name, text, most in plain:
            if not text.strip() or '\n' in text:
                raise ValueError(f'{self.alert}: its {name} is no line of text: {text!r}')
            if '{{' in text:
                raise ValueError(f'{self.alert}: its {name} is a template, which only its subject and reading may be')
            if len(text) > most:
                raise ValueError(f'{self.alert}: its {name} is {len(text)} characters, over the {most} it may hold')
        if self.subject is None:
            return
        if not self.subject.strip() or '\n' in self.subject:
            raise ValueError(f'{self.alert}: its subject is no line of text: {self.subject!r}')
        if _VALUE.search(self.subject):
            raise ValueError(f'{self.alert}: its subject reads a value, which its reading holds')
        beside = _ACTION.sub('', self.subject)
        if any(not (it.isspace() or unicodedata.category(it).startswith('P')) for it in beside):
            raise ValueError(
                f'{self.alert}: its subject holds {beside!r} beside its labels, where only punctuation goes'
            )

    @property
    def summary(self) -> str:
        """The alert's one line, its subject and then its title, or its title alone where it has no subject."""
        return self.title if self.subject is None else f'{self.subject} {self.title}'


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


def counted(counter: str, window: dt.timedelta, *, up: str) -> str:
    """How much each series `counter` selects grew within `window`, growth inside a gap in its scrapes that ends in the window included; no value where it did not grow, or came out of such a gap as it went in.

    `increase` reads a counter's first sample in a window that holds no
    sample before it as growth from 0 where the sample is small, one under 10
    in a counter that stands (`rollupDelta`, `app/vmselect/promql/rollup.go`
    L1859 at VictoriaMetrics v1.150.0), so a count read again after a gap
    would read whole as growth within the window. So where a series' target
    was not read at the window's start, a series whose newest value is its
    last one from before the window, looked for as far back as the recent
    store keeps one, is left out. A target is read where it answered its
    scrape: `up` selects the `up` of the counter's targets, each joined to
    its own series by `job` and `instance`, so a target read throughout says
    nothing of one that was not. The two values alone would not tell a gap:
    a restart of a target's container starts its counters anew under the same
    labels, and the first count after one may bring a counter back to a value
    it had.

    A series with no sample before the window is a target's that is new, and
    counts. One that moved across the gap stays, since nothing else may
    report what moved it, and its growth then holds what it counted before
    the gap too. What this gives up:

    -   growth inside a gap, of a counter that comes out of it at 10 or more,
        which `increase` reads as no growth;
    -   growth that brings a counter back to the value it had, after a restart
        inside the gap: for good where it came inside the gap or with the
        first scrapes after it, and otherwise until the window opens past the
        gap;
    -   growth scraped just before a gap in which the rules were not evaluated
        either, as in an outage of the home site: the counter comes out of the
        gap as it went in, and no evaluation read it before.

    The history is read only where a target was not read at the window's
    start: `unless` returns no series it leaves without a value
    (`addLeftNaNsIfNoRightNaNs`, `app/vmselect/promql/binary_op.go` L730 at
    v1.150.0), and the store evaluates the right of `==` only where the left
    returns one (`execBinaryOpArgs`, `eval.go` L526 in the same directory).
    """
    over = conventions.duration(window)
    newest = f'last_over_time({counter}[{over}])'
    last_read = f'last_over_time({counter}[{conventions.duration(stores.RECENT_RETENTION)}] offset {over})'
    unread = f'({newest} unless on ({JOB_LABEL}, instance) ({up} offset {over} == 1))'
    return f'((increase({counter}[{over}]) > 0) unless ({unread} == {last_read}))'


#: The issue receiver's count of the writes GitHub answered.
_ISSUE_LEG_COUNT = f'{_ISSUE_WRITES}{{{JOB_LABEL}="{issues.JOB}", api="issues"}}'

#: The issue receiver's writes within `ISSUE_LEG_WINDOW`.
_ISSUE_LEG_WRITES = counted(
    _ISSUE_LEG_COUNT,
    ISSUE_LEG_WINDOW,
    up=f'up{{{JOB_LABEL}="{issues.JOB}"}}',
)

#: The cluster's check-in: a rule that fires while the issue leg writes, which
#: alertmanager repeats to Home Assistant every `HEARTBEAT_REPEAT`. It holds
#: only while the issue receiver has completed a write within
#: `ISSUE_LEG_WINDOW`, read off its count under its own job, so a receiver
#: whose series does not exist reads as stopped too, and the scrape-target
#: family watches that job as it watches every job an alert reads. A cluster
#: that stops evaluating rules, or stops delivering them on either leg, stops
#: restarting the timer, and its expiry is the alert (rfc-007 §7.3,
#: operations.md §4). After a gap in the receiver's scrapes in which it wrote
#: nothing, the check-in starts again at its next write (`counted`).
HEARTBEAT = AlertRule(
    alert='ClusterCheckIn',
    expr=f'sum({_ISSUE_LEG_WRITES})',
    tier=Tier.HEARTBEAT,
    subject=None,
    title='集群报到',
    meaning='一直存在的心跳：集群在检查告警，写 issue 的路也通。不用处理。',
    first_step='不用处理。',
    reading=None,
    playbook=Citation('docs/operations.md', '4'),
)

#: The issue leg's check-in: a rule that always fires, which alertmanager
#: repeats to the issue receiver alone every `ISSUE_LEG_REPEAT`. Each repeat is
#: a search and a rewrite of one standing issue in the ops repository, made
#: with the alerts App's token on the path every alert issue takes, so the
#: receiver's count of the writes it completed rises with each one while the
#: key, the installation, its permission, the egress and GitHub all hold
#: (operations.md §4).
ISSUE_LEG_CHECK_IN = AlertRule(
    alert='IssueLegCheckIn',
    expr='vector(1)',
    tier=Tier.HEARTBEAT,
    subject=None,
    title='issue 通道心跳',
    meaning='一直存在的心跳：集群每次改写它，就证明写 issue 的路还通。不用处理。',
    first_step='不用处理。',
    reading=None,
    playbook=Citation('docs/operations.md', '4'),
)


# -- The readings and their SLO alerts ----------------------------------------------

#: Where the SLO alerts' playbooks are: operations.md §8 for the control planes'
#: readings and §13 for the workloads', a subsection per kind.
_SLO_PLAYBOOKS = 'docs/operations.md'


def _reading(name: str, window: dt.timedelta) -> Reading:
    (found,) = (reading for reading in readings.READINGS if reading.name == name and reading.window == window)
    return found


def slo(
    source: Reading,
    *,
    alert: str,
    tier: Tier,
    subject: str | None,
    title: str,
    meaning: str,
    first_step: str,
    reading: str | None,
    section: str,
    pending: dt.timedelta | None = None,
) -> AlertRule:
    """An SLO alert over a reading: its recorded series outside the budget the canon gives it.

    Its subject names the labels that tell the reading's series apart, its
    `per`, and no other, so an alert is one series of the reading and its
    summary names which. Refused otherwise, and for a reading with no budget.
    """
    if source.budget is None:
        raise ValueError(f'{source.record} has no budget to alert on')
    if named(subject) != frozenset(source.per):
        raise ValueError(
            f'{alert}: its subject names {sorted(named(subject))}, where its reading is per {sorted(source.per)}'
        )
    return AlertRule(
        alert=alert,
        expr=source.budget.breach(source.record),
        tier=tier,
        subject=subject,
        title=title,
        meaning=meaning,
        first_step=first_step,
        reading=reading,
        playbook=Citation(_SLO_PLAYBOOKS, section),
        pending=pending,
    )


_FIVE = dt.timedelta(minutes=5)
_TEN = dt.timedelta(minutes=10)

#: Whether each member has a leader, 1 or 0, as its own listener reports it.
_HAS_LEADER = readings.series('etcd_server_has_leader', job=ETCD_JOB)

#: A member that is read has no leader, and those that have one are no majority
#: of etcd's members, so etcd has no quorum and every write the cluster makes
#: has stopped: the quorum the gate reads (`readings.QUORUM_HELD`) at an
#: instant, so the alert's hold, and not a reading's window, decides when it
#: fires. A member whose series is absent, down or unscraped, says nothing, so
#: the members that are read decide. One cut off from its peers raises it as
#: well where one of those is not read, though they hold the quorum, since
#: its reading is that of a survivor. A job no member of which reports is the
#: scrape-target family's.
_QUORUM_LOST = f'({readings.QUORUM_HELD}) == 0'

#: How many of etcd's members are read, of how many there are, and how many of
#: them have a leader: the counts `_QUORUM_LOST`'s value, 0, does not hold, each
#: read by a query of its own, and nothing where no member reports.
_MEMBERS_READING = (
    f'{{{{ with query `{readings.MEMBERS_READ}` }}}}{readings.MEMBERS} 个成员中读到 {{{{ . | first | value }}}} 个{{{{ end }}}}'
    f'{{{{ with query `{readings.LEADERS}` }}}}，{{{{ . | first | value }}}} 个有领导者{{{{ end }}}}'
)

#: Each member's store: its database file, which etcd counts against its
#: quota whole. It shrinks by a defragmentation alone, so an alert over it
#: fires with no hold.
_STORE_FILE = f'{_reading("etcd_store_file", _FIVE).record}{{{readings.CONTROL_PLANE}}}'

#: The size in bytes at which `EtcdStoreFilling` is `routine`: half of the
#: largest database the hourly snapshot takes, so it moves with that job's
#: working directory.
_STORE_OUTGROWING = etcd.LARGEST_DATABASE_MIB * 2**20 // 2

#: How far back `EtcdNoWrites` looks for a put that a member applied, and how
#: long it holds after finding none. The leases of the nodes and the
#: controllers are renewed every few seconds, so a window with no put is a stop
#: and never a quiet cluster. The hold is for a gap in the scrapes longer than
#: the window: the one sample read as they resume shows no increase, and the
#: next one does.
_PUTS_WINDOW = dt.timedelta(minutes=3)
_PUTS_HOLD = dt.timedelta(minutes=2)

#: The share of its quota at which `EtcdStoreFilling` is `urgent`, and the
#: quota it is a share of, as each member reports its own.
_STORE_QUOTA_SHARE = 0.5
_STORE_QUOTA = (
    'max by (node) (max_over_time('
    f'{readings.series("etcd_server_quota_backend_bytes", readings.CONTROL_PLANE, job=ETCD_JOB)}'
    f'[{conventions.duration(_FIVE)}]))'
)

#: A container, by its namespace, pod and name.
_CONTAINER_SUBJECT = '{{ $labels.namespace }}/{{ $labels.pod }}/{{ $labels.container }}'

#: A workload, by its namespace and its name under whichever kind's label it
#: carries: the other two render empty.
_WORKLOAD_SUBJECT = '{{ $labels.namespace }}/' + ''.join(
    f'{{{{ $labels.{kind} }}}}' for kind, _, _ in readings.REPLICAS
)


def _replicas(*, ready: bool) -> str:
    """A query of one workload's replicas, those ready or those it asks for, under whichever kind's label it carries.

    Each kind's series is selected by the alert's namespace and that kind's
    label, which is empty where the alert names another kind and so selects
    nothing.
    """
    kinds = ' or '.join(
        readings.series(held if ready else asked, 'namespace=%q', f'{kind}=%q', job=KUBE_STATE_METRICS_JOB)
        for kind, asked, held in readings.REPLICAS
    )
    values = ' '.join(f'$labels.namespace $labels.{kind}' for kind, _, _ in readings.REPLICAS)
    return f'query (printf `max({kinds})` {values})'


#: How many of a workload's replicas are ready, of how many it asks for: the
#: count the alert's value, 1, does not hold, read by two queries of
#: kube-state-metrics' series, and nothing where either returns none, as
#: across a restart of it.
_REPLICAS_READING = (
    f'{{{{ with {_replicas(ready=True)} }}}}{{{{ $ready := . | first | value }}}}'
    f'{{{{ with {_replicas(ready=False)} }}}}就绪 {{{{ $ready }}}}/{{{{ . | first | value }}}}{{{{ end }}}}{{{{ end }}}}'
)

#: A route at the front door, by the backend Envoy names its cluster for and
#: the Gateway: `gateways/cilium-gateway-internet-gw/app_web_8080` reads as
#: `app/web:8080@internet-gw` (`readings.ROUTES`). A name of another form
#: reads as Envoy writes it.
_ROUTE_SUBJECT = (
    '{{ reReplaceAll "^[^/]+/cilium-gateway-([^/]+)/([^_]+)_(.+)_([0-9]+)$" "$2/$3:$4@$1" $labels.envoy_cluster_name }}'
)

#: A percentile in seconds, as the slow alerts read it.
_P99 = '最慢 1%：{{ $value | humanizeDuration }}'

#: A count the alert's value holds, as a reading writes it.
COUNT = '{{ $value | humanize }}'

#: An age the alert's value holds, in seconds.
_AGE = '{{ $value | humanizeDuration }}'

#: The units a length is written in, largest first.
_UNITS = (
    ('天', dt.timedelta(days=1)),
    ('小时', dt.timedelta(hours=1)),
    ('分钟', dt.timedelta(minutes=1)),
    ('秒', dt.timedelta(seconds=1)),
)


def chinese(length: dt.timedelta) -> str:
    """A length the program holds, a window or a bound, as an alert's text writes it: `36 小时`, `10 天 12 小时`.

    The largest unit it holds at least two of, or exactly one, and then what
    is left of it, so a day and a half reads in hours.
    """
    for unit, one in _UNITS:
        count, rest = divmod(length, one)
        if count > 1 or (count == 1 and not rest):
            return f'{count} {unit}' + (f' {chinese(rest)}' if rest else '')
    raise ValueError(f'{length} is no positive whole number of seconds')


_RESTARTS = _reading('container_restarts', dt.timedelta(hours=2))

#: What Envoy answered at a node's Gateways with a `5xx`, whoever the answer
#: came from: a connection manager counts each response by its class
#: (`ActiveStream::chargeStats` in `source/common/http/conn_manager_impl.cc` at
#: Envoy v1.39.5). Cilium names a Gateway's managers `listener-…`
#: (`operator/pkg/model/translation/envoy_listener.go` L51-55 at v1.20.4), and
#: the others are Envoy's own, for its admin, health and metrics listeners.
_FRONT_5XX = readings.series(
    'envoy_http_downstream_rq_xx',
    'envoy_http_conn_manager_prefix=~"listener-.+"',
    'envoy_response_code_class="5"',
    job=CILIUM_ENVOY_JOB,
)


def _front_errors() -> str:
    """The `5xx` each node's Envoy answered at its Gateways over `_FIVE`, where its router took no request for a backend; no value for any other node.

    A `5xx` that a backend answered, or that Envoy answered for want of one, is
    a request the router took (`readings.ROUTER_TOOK`), so a node where it took
    any says nothing here. The gate's check is left out (`readings.FORWARDED`):
    an Envoy that refuses everything still asks the portal. The balancer's node
    check is a request like any other, and keeps a cloud node read while nobody
    visits.

    For one window after an Envoy is first read, or read again after a gap, a
    count that holds what came before can read as growth and another as none,
    so an alert over this holds for longer than a window.
    """
    over = conventions.duration(_FIVE)
    took = ' or '.join(
        f'sum by (node) (increase({readings.series(metric, *readings.FORWARDED, job=CILIUM_ENVOY_JOB)}[{over}])) > 0'
        for metric in readings.ROUTER_TOOK
    )
    return f'sum by (node) (increase({_FRONT_5XX}[{over}])) > 0 unless on (node) ({took})'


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
                subject='{{ $labels.node }}',
                title='集群数据库写盘慢',
                meaning='这台控制面写盘超过 1 秒；持续下去会频繁换领导者，集群写入变慢或失败。',
                first_step='在仪表盘上把这台的磁盘和集群数据库放在一起看。',
                reading=f'{chinese(_FIVE)}内 {COUNT} 次',
                playbook=Citation(_SLO_PLAYBOOKS, '8.1'),
            ),
            # Quorum lost is the control plane's objective breached (nodes.md
            # §1); one member without a leader fails the requests its own API
            # server takes while its peers keep the cluster writing. The
            # one-member rule is one alert per member, by its node, so a
            # restart of the member's listener, under a new `instance`, is
            # the same alert.
            AlertRule(
                alert='EtcdNoLeader',
                expr=_QUORUM_LOST,
                tier=Tier.URGENT,
                subject=None,
                title='集群停写：数据库失去多数',
                meaning='集群的一切改动都停了，不能部署、调度或重启应用；正在跑的应用暂时不受影响。',
                first_step='看三台控制面还有几台在运行；两台都停了，按「法定人数丢失」那一节处理。',
                reading=_MEMBERS_READING,
                playbook=Citation(_SLO_PLAYBOOKS, '8.2'),
                pending=dt.timedelta(minutes=1),
            ),
            AlertRule(
                alert='EtcdNoLeader',
                expr=f'max by (node) ({_HAS_LEADER}) == 0 unless on() ({_QUORUM_LOST})',
                tier=Tier.ROUTINE,
                subject='{{ $labels.node }}',
                title='集群数据库成员失联',
                meaning='这台控制面的数据库成员 1 分钟没有领导者，它那里的请求在失败；其余成员照常工作。',
                first_step='先确认是不是计划内的升级或重启在挪领导者；不是的话，看各成员眼中的领导者。',
                reading=None,
                playbook=Citation(_SLO_PLAYBOOKS, '8.2'),
                pending=dt.timedelta(minutes=1),
            ),
            # The member that applied the most puts, so one that is stuck or
            # behind raises nothing. A member counts its puts from 0 as it
            # starts, and a refused write is none, so a restart under etcd's
            # alarm still reads as no write. `EtcdNoLeader` does not hold it
            # back, so a quorum lost that long pushes twice: held back, a
            # leader that comes and goes would start the hold again each time,
            # and neither alert would fire.
            AlertRule(
                alert='EtcdNoWrites',
                expr=(
                    f'max(increase({readings.series("etcd_mvcc_put_total", job=ETCD_JOB)}'
                    f'[{conventions.duration(_PUTS_WINDOW)}])) == 0'
                ),
                tier=Tier.URGENT,
                subject=None,
                title=f'集群停写：{chinese(_PUTS_WINDOW + _PUTS_HOLD)}没有一次写入',
                meaning='集群的一切改动都停了，不能部署、调度；正在跑的应用不受影响，但节点或应用掉线也不会有告警。',
                first_step='逐台运行 talosctl -n 控制面地址 etcd status，看 ERRORS 列；看清之前不要重启任何控制面。',
                reading=None,
                playbook=Citation(_SLO_PLAYBOOKS, '8.9'),
                pending=_PUTS_HOLD,
            ),
            # The largest member's file, one alert for the cluster: one member
            # past its quota stops every member's writes (nodes.md §1.2).
            AlertRule(
                alert='EtcdStoreFilling',
                expr=f'max({_STORE_FILE}) > {_STORE_OUTGROWING}',
                tier=Tier.ROUTINE,
                subject=None,
                title='集群数据库文件偏大',
                meaning='数据库文件已超过每小时快照容量的一半；文件涨到那个容量时快照会停，恢复演练停得更早。',
                first_step='运行 talosctl -n 三台控制面的地址 etcd status，看文件里有多少是真正在用的。',
                reading='最大的文件 {{ $value | humanize1024 }}B',
                playbook=Citation(_SLO_PLAYBOOKS, '8.8'),
            ),
            AlertRule(
                alert='EtcdStoreFilling',
                expr=f'max({_STORE_FILE} / on (node) {_STORE_QUOTA}) > {_STORE_QUOTA_SHARE}',
                tier=Tier.URGENT,
                subject=None,
                title='集群数据库已用过半',
                meaning='文件超过上限的一半，每小时的快照已经停了；写满后集群的一切改动都会停，正在跑的应用暂时不受影响。',
                first_step='运行 talosctl -n 三台控制面的地址 etcd status，看是否已报 NOSPACE，再找出什么在占空间。',
                reading='有个成员的文件占上限的 {{ $value | humanizePercentage }}',
                playbook=Citation(_SLO_PLAYBOOKS, '8.8'),
            ),
        ),
        Resource.WORKLOADS: (
            slo(
                _RESTARTS,
                alert='ContainerRestartLoop',
                tier=Tier.ROUTINE,
                subject=_CONTAINER_SUBJECT,
                title='容器反复重启',
                meaning=f'这个容器 {chinese(_RESTARTS.window)}内重启了不止一次，它的服务时有时无。',
                first_step='看 pod 的事件和上一次运行的日志。',
                reading=f'{chinese(_RESTARTS.window)}内重启 {COUNT} 次',
                section='13.1',
            ),
            slo(
                _reading('containers_oom_killed', _FIVE),
                alert='ContainerOomKilled',
                tier=Tier.ROUTINE,
                subject=_CONTAINER_SUBJECT,
                title='容器因内存超限被杀',
                meaning='这个容器用的内存超过了上限，被杀掉后重启。',
                first_step='比较它用的内存和上限：是用量真涨了，还是上限设低了。',
                reading=None,
                section='13.2',
            ),
            slo(
                _reading('workloads_short', _TEN),
                alert='WorkloadShort',
                tier=Tier.URGENT,
                subject=_WORKLOAD_SUBJECT,
                title='应用实例不足',
                meaning=f'能用的实例 {chinese(_TEN)}都少于应有的数，这个服务可能已经停了。',
                first_step='看它的状态和事件，找出实例起不来的原因；同时来很多条，多半是一台节点挂了。',
                reading=_REPLICAS_READING,
                section='13.3',
            ),
            slo(
                _reading('gate_check_errors', _FIVE),
                alert='GateCheckErrors',
                tier=Tier.URGENT,
                subject=None,
                title='登录检查连不上登录服务',
                meaning='所有要登录的应用现在都打不开，已经登录的人也进不去。',
                first_step='看登录服务是否在运行、日志里报什么错。',
                reading=f'{chinese(_FIVE)}内 {COUNT} 次错误',
                section='13.4',
                pending=_TEN,
            ),
            slo(
                _reading('gate_check_seconds', _FIVE),
                alert='GateCheckSlow',
                tier=Tier.ROUTINE,
                subject=None,
                title='登录检查变慢',
                meaning='每个要登录的请求都要等登录检查，现在最慢的 1% 超过 1 秒。',
                first_step='在仪表盘上看登录服务那一行：密码验证是不是太多。',
                reading=_P99,
                section='13.5',
                pending=_TEN,
            ),
            slo(
                _reading('route_errors', _FIVE),
                alert='RouteErrors',
                tier=Tier.URGENT,
                subject=_ROUTE_SUBJECT,
                title='对外服务在报错',
                meaning=f'{chinese(_TEN)}以来，从外面访问这个服务一直收到服务器错误。',
                first_step='先看错误码：503 多半是后端没在运行，500 是应用自己出错。',
                reading=f'{chinese(_FIVE)}内 {COUNT} 次错误',
                section='13.6',
                pending=_TEN,
            ),
            # No SLO alert: the front's own errors have no reading, and so no
            # budget to hold a wave to.
            AlertRule(
                alert='FrontErrors',
                expr=_front_errors(),
                tier=Tier.ROUTINE,
                subject='{{ $labels.node }}',
                title='入口对所有请求报错',
                meaning='这台节点的入口没把任何请求转给应用。worker 坏了，走家里入口的应用都打不开；云节点坏了，外面先由其余云节点顶着。',
                first_step='看这台节点的 Envoy 何时启动、日志里报什么错；启动前后改过什么，多半就是原因。',
                reading=f'{chinese(_FIVE)}内 {COUNT} 次错误',
                playbook=Citation(_SLO_PLAYBOOKS, '13.9'),
                pending=_TEN,
            ),
            slo(
                _reading('route_seconds', _FIVE),
                alert='RouteSlow',
                tier=Tier.ROUTINE,
                subject=_ROUTE_SUBJECT,
                title='对外服务变慢',
                meaning='从外面访问这个服务，最慢的 1% 请求超过 1 秒。',
                first_step='在仪表盘上看它的线：一直高，就是后端自己慢。',
                reading=_P99,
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
    backup over every server name, or its creation where it has none. A gap
    in kube-state-metrics' series leaves it firing (`bridged`), and across a
    move of kube-state-metrics `max by` reads the two pods' series of a backup
    as one, the later of two times.
    """
    selector = f'{{{CLASS_LABEL}="{retention.name}"}}'
    last = ' or '.join(
        bridged(f'{metric}{selector}')
        for metric in (BACKUP_SYNC_TIME, BACKUP_SOURCE_CREATED, BASE_BACKUP_TIME, BASE_BACKUP_STORE_CREATED)
    )
    return AlertRule(
        alert='BackupStale',
        expr=f'time() - max by (namespace, name, {KIND_LABEL}) ({last}) > {retention.max_age}',
        tier=Tier.ROUTINE,
        subject=f'{{{{ $labels.namespace }}}}/{{{{ $labels.name }}}}（{{{{ $labels.{KIND_LABEL} }}}}）',
        title='卷备份太久没成功',
        meaning='这个卷的备份停在上次成功时，现在坏盘会丢掉那之后写的数据。',
        first_step='看这个备份的状态和上次运行的日志。',
        reading=f'已 {_AGE} 没成功，允许 {chinese(conventions.max_age(retention.period))}',
        playbook=Citation('docs/cluster/storage.md', '5'),
        labels={CLASS_LABEL: retention.name},
    )


# -- What each backed claim's last copy read ------------------------------------

#: The files a claim's last copy read, and the marker of a sync whose files
#: the reader could not read.
CLAIM_FILES = backup_size_reader.FILES
CLAIM_UNREAD = backup_size_reader.UNREAD

#: The group the family's rules are declared in.
BACKUP_SIZE_GROUP = 'backup-sizes'

#: The family's playbook.
_COPY_PLAYBOOK = Citation('docs/operations.md', '12.1')

#: A claim, by the labels its alerts keep.
_CLAIM_SUBJECT = '{{ $labels.namespace }}/{{ $labels.repository }}'


def _of_claims(metric: str) -> str:
    """`metric` by claim, through the bridge, so that a restart of the reader or a listing that failed leaves an alert where it was."""
    return f'max by (namespace, repository) ({bridged(metric)})'


#: A claim whose last copy read no file, and has for longer than the period of
#: the daily classes, so the copy after an empty one was empty too. VolSync
#: copies a source as soon as it is made, mostly ahead of what its application
#: first writes, and the hold passes over that copy. It does not cover a claim
#: under a weekly class, whose next copy is a week away. A copy stands in the
#: source's status until the next one ends, so a sync under way starts no hold
#: over. A failed sync serves no files: it takes the alert out, or starts the
#: hold over, and a failure that lasts is the freshness family's.
BACKUP_EMPTY = AlertRule(
    alert='BackupEmpty',
    expr=f'{_of_claims(CLAIM_FILES)} == 0',
    tier=Tier.ROUTINE,
    subject=_CLAIM_SUBJECT,
    title='最新备份是空的',
    meaning='最新一份备份里没有文件，用它恢复只会得到一个空卷。',
    first_step='看这次备份的同步记录，确认它读的是应用真正写数据的地方。',
    reading=None,
    pending=conventions.STANDARD.period + dt.timedelta(hours=1),
    playbook=_COPY_PLAYBOOK,
)

#: A sync that succeeded and whose status holds neither line the reader reads
#: (operations.md §12.1 lists what leaves one so).
BACKUP_FILES_UNREAD = AlertRule(
    alert='BackupFilesUnread',
    expr=f'{_of_claims(CLAIM_UNREAD)} > 0',
    tier=Tier.ROUTINE,
    subject=_CLAIM_SUBJECT,
    title='最新备份读了多少不清楚',
    meaning='备份成功了，但看不出它读到多少文件，可能是空的。',
    first_step='像「最新备份是空的」那样，看这次同步的状态记录。',
    reading=None,
    playbook=_COPY_PLAYBOOK,
)


#: The labels kube-state-metrics publishes a CronJob's series under, which a
#: job's alerts keep: they tell apart two jobs whose alerts share a name.
_JOB_LABELS = 'namespace, cronjob'

#: A job's alerts' subject: its CronJob, by the labels they keep.
_JOB_SUBJECT = '{{ $labels.namespace }}/{{ $labels.cronjob }}'


def _cronjob_series(metric: str, job: ScheduledJob) -> str:
    """The job's CronJob's series `metric`, read across a gap in kube-state-metrics' series (`bridged`)."""
    return bridged(f'{metric}{{namespace="{job.namespace}", cronjob="{job.cronjob}"}}')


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
        f'{_cronjob_series("kube_cronjob_status_last_successful_time", job)} or {_cronjob_series("kube_cronjob_created", job)})'
    )


def stale(job: ScheduledJob) -> AlertRule:
    """The job's last success older than the one rule for stale allows over its period.

    It also reports a job that is no longer scheduled at all, suspended or
    with its controller stopped, since no success follows. A gap in
    kube-state-metrics' series leaves it firing (`bridged`).
    """
    return AlertRule(
        alert=f'{job.alert}Stale',
        expr=f'time() - {_last_success(job)} > {conventions.duration(conventions.max_age(job.period))}',
        tier=Tier.ROUTINE,
        subject=_JOB_SUBJECT,
        title=f'{job.does}太久没成功',
        meaning=job.means,
        first_step='先处理同时来的「失败」告警；没有的话，看这个定时任务是否被暂停、最近有没有排上。',
        reading=f'已 {_AGE} 没成功，允许 {chinese(conventions.max_age(job.period))}',
        playbook=job.playbook,
    )


def failed(job: ScheduledJob) -> AlertRule:
    """A run scheduled after the job's last success, held for the job's deadline.

    A run that succeeds moves the last success past its schedule inside the
    deadline, and one that does not has been cut off by then, so the alert
    reports a failed run within its deadline rather than after one and a half
    periods. It resolves when a later run succeeds. A gap in
    kube-state-metrics' series leaves the hold running (`bridged`), so
    a restart of it inside the deadline delays the alert by nothing.
    """
    return AlertRule(
        alert=f'{job.alert}Failed',
        expr=(
            f'max by ({_JOB_LABELS}) ({_cronjob_series("kube_cronjob_status_last_schedule_time", job)}) > {_last_success(job)}'
        ),
        tier=Tier.ROUTINE,
        subject=_JOB_SUBJECT,
        title=f'{job.does}失败',
        meaning=job.means,
        first_step='看上次运行的日志，找出失败的那一步。',
        reading='{{ ($value | toTime).Format "2006-01-02 15:04 MST" }} 排定的那一次',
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
    """One series per certificate of `metric`, read across a gap in kube-state-metrics' series (`bridged`).

    Across a move of kube-state-metrics, `max by` reads the two pods' series
    of a certificate as one: the later of two times, and ready where either
    reads it so, which delays the alert by no more than the window.
    """
    return f'max by (namespace, name) ({bridged(metric)})'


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
    subject='{{ $labels.namespace }}/{{ $labels.name }}',
    title='证书没按时续期',
    meaning='这张证书过了续期时间一天还没续上，或两小时没就绪；到期后用它的网站会打不开。',
    first_step='运行 cmctl status certificate，看它卡在哪一步。',
    reading=f'已 {_AGE}',
    playbook=Citation('docs/operations.md', '14.1'),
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
    `cause` is the `reason` given to a counter that carries none. A count is
    each target's own (`counted`), so an agent on the far side of the uplink,
    read again after an outage of it, brings back no line it lost before.
    """
    jobs_matcher = f'{JOB_LABEL}=~"{"|".join(jobs)}"'

    def lines(*matchers: str) -> str:
        selector = f'{metric}{{{", ".join((jobs_matcher, *matchers))}}}'
        return counted(selector, _LOGS_DROPPED_WINDOW, up=f'up{{{jobs_matcher}}}')

    if cause is None:
        return f'sum by ({JOB_LABEL}, node, {_CAUSE_LABEL}) ({lines(f'{_CAUSE_LABEL}!="debug"')})'
    return f'label_replace(sum by ({JOB_LABEL}, node) ({lines()}), "{_CAUSE_LABEL}", "{cause}", "", "")'


#: A line an agent or the log store counted as dropped: one alert
#: per job, node and cause, its identity, so an agent's restart, which puts
#: its counts under a new `pod` and `instance`, is the same alert. The store's
#: series carry no `node`, being its Service's. The causes are the rows a
#: counter names by its own `reason`, and beside them `too_long_line`,
#: `buffer_full` and `refused` (`components.monitoring.logs`). The buffer's
#: counter counts bytes, and one line takes it past 10, so of the lines a
#: buffer drops around a gap in its agent's scrapes the alert reports those
#: dropped once the gap has ended (`counted`).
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
    subject=f'{{{{ $labels.{JOB_LABEL} }}}}{{{{ with $labels.node }}}}@{{{{ . }}}}{{{{ end }}}}（{{{{ $labels.{_CAUSE_LABEL} }}}}）',
    title='日志在丢失',
    meaning='有日志没进日志库，事后查问题会缺这一段。',
    first_step='先看原因，处理步骤里每种原因各有一条。',
    reading=f'{chinese(_LOGS_DROPPED_WINDOW)}内丢 {COUNT} 行',
    playbook=Citation('docs/operations.md', '15.1'),
)


# -- The volumes -------------------------------------------------------------------

#: The labels that name a claim on kube-state-metrics' series and on the
#: kubelet's alike, which a claim's alert keeps.
_PVC = 'namespace, persistentvolumeclaim'

#: A claim, by the labels its alerts keep.
_PVC_SUBJECT = '{{ $labels.namespace }}/{{ $labels.persistentvolumeclaim }}'

#: The share of its filesystem past which a claim of `local` is filling.
CLAIM_FILLING_SHARE = 0.85

#: A node's thin pool as TopoLVM's driver on it serves it: its size, and how
#: much of its data space and of its metadata space is in use, in percent
#: (`internal/runners/metrics_exporter.go` at TopoLVM v0.43.0).
POOL_SIZE = 'topolvm_thinpool_size_bytes'
POOL_DATA_PERCENT = 'topolvm_thinpool_data_percent'
POOL_METADATA_PERCENT = 'topolvm_thinpool_metadata_percent'

#: The requests a node's driver made of the API server, by `method`, as its
#: client library counts them, reads and writes alike.
DRIVER_REQUESTS = 'rest_client_requests_total'

#: The window a node's driver has to have read its pool in (`_POOL_READ`):
#: three of its readings, which it takes every ten minutes.
POOL_READ_WINDOW = dt.timedelta(minutes=30)


def _of_driver(metric: str, *matchers: str) -> str:
    """A series of TopoLVM's driver on each node."""
    return f'{metric}{{{", ".join((f'{JOB_LABEL}="{TOPOLVM_NODE_JOB}"', *matchers))}}}'


#: The nodes whose driver has read its pool within `POOL_READ_WINDOW`.
#:
#: **A workaround for a defect of TopoLVM**: at v0.43.0 one listing of the
#: node's LVM that fails ends every later one until the driver's pod restarts
#: (`Watch` in `internal/lvmd/vgservice.go`, whose error
#: `internal/lvmd/embed.go` logs and drops), while the pod stays ready, its
#: target stays up, and the pool's series keep their last values. No series
#: says so. What does is that the driver patches its `Node` after each listing
#: (`updateNode` in `internal/runners/metrics_exporter.go`), changed or not,
#: so its count of `PATCH` requests rises while it lists and stands once it
#: does not.
#:
#: **Its bound**: the driver also patches a `LogicalVolume` for each volume it
#: makes or removes (`internal/controller/logicalvolume_controller.go`), and
#: no label of the count tells the two apart. So after a listing that failed
#: the alert fires the window and its hold, an hour, after the node's last
#: volume work, and never on a node whose volumes are made or removed more
#: often than that. A backup makes and removes a clone, so backups under an
#: hour apart on one node take the alert away there, and leave `PoolFilling`
#: blind with it. After a gap in the driver's scrapes in which it made no such
#: request, the pool reads as not read until its next one (`counted`), which
#: the alert's hold outlasts for a driver that lists.
#:
#: **The image's build holds the source this leans on**, the functions named in
#: the first paragraph (`docker/topolvm.Containerfile`). It does not hold that
#: nothing else patches: a release whose driver sends a `PATCH` on a clock
#: leaves the alert blind under a green build.
#:
#: **It goes when** a TopoLVM release ends its process, or lists again, after a
#: listing that failed. With it go:
#:
#: - in this module, `DRIVER_REQUESTS` and `POOL_READ_WINDOW`; in `PoolMissing`,
#:   the join to this, the half of `meaning` on figures that stand still and the
#:   half of the rule's comment on the window; and the same half of what the
#:   module's docstring says of `PoolMissing`;
#: - in `components.monitoring.TOPOLVM_NODE_ENDPOINT`, the count's name in the
#:   expression the scrape keeps by, and the clause of its comment on it;
#: - in operations.md §12.3, the half of the trigger of `PoolMissing` on figures
#:   that stand still and what the case `built` of its step 2 says of a
#:   reading that fails, and in §12 the driver under what no run has shown;
#: - in `tests/test_alert_evaluation.py`, the node `standing` and the driver's
#:   requests in the case of `PoolMissing`, and the case of a gap in the
#:   driver's scrapes (`_pools_unread`); and in `tests/test_monitoring.py`,
#:   the sentence on the count in the docstring of the scrape's test;
#: - in `docker/topolvm.Containerfile`, the steps that hold the listing's
#:   functions, those whose label names `_POOL_READ`, with their comments and
#:   the paragraph of the header on them; what the note on that release in
#:   `renovate.json5` says of them and of a `PATCH` they do not hold; and in
#:   operations.md §1, the clause on such a `PATCH` in the row of the cluster
#:   images.
_POOL_READ = (
    f'sum by (node) ({counted(_of_driver(DRIVER_REQUESTS, 'method="PATCH"'), POOL_READ_WINDOW, up=_of_driver("up"))})'
)


def _claims(metric: str, *matchers: str) -> str:
    """One series per claim of a series of kube-state-metrics' `metric`, read across a gap in it (`bridged`)."""
    selector = f'{metric}{{{", ".join((f'{JOB_LABEL}="{KUBE_STATE_METRICS_JOB}"', *matchers))}}}'
    return f'max by ({_PVC}) ({bridged(selector)})'


def _claim_pending() -> str:
    """A claim pending while a pod that mounts it is pending too.

    A claim of a class that binds at its first consumer is pending for as long
    as no pod mounts it, which is no fault, so the claim is joined to the pods
    that name it. The phases and the pods' claims are kube-state-metrics',
    whose move to a new pod `max by` reads as one series of each.
    """
    ksm = f'{JOB_LABEL}="{KUBE_STATE_METRICS_JOB}"'
    mounts = bridged(f'kube_pod_spec_volumes_persistentvolumeclaims_info{{{ksm}}}')
    waiting = bridged(f'kube_pod_status_phase{{{ksm}, phase="Pending"}}')
    return (
        f'{_claims("kube_persistentvolumeclaim_status_phase", 'phase="Pending"')} == 1'
        f' and on ({_PVC}) (max by ({_PVC}, pod) ({mounts})'
        f' and on (namespace, pod) max by (namespace, pod) ({waiting}) == 1)'
    )


def _claim_filling() -> str:
    """The share of its filesystem in use, for each claim of `local` past `CLAIM_FILLING_SHARE`.

    The kubelet reads a volume's usage off the filesystem it is mounted from.
    For a claim on the NAS or on a node volume that is the export's pool or
    the dataset's whole disk, whose size the claim does not state, so the rule
    reads `local` alone, whose every claim is a filesystem of its own size.
    """
    used, capacity = (
        f'max by ({_PVC}) (kubelet_volume_stats_{figure}_bytes{{{JOB_LABEL}="{KUBELET_JOB}"}})'
        for figure in ('used', 'capacity')
    )
    local = _claims('kube_persistentvolumeclaim_info', f'storageclass="{conventions.SC_LOCAL}"')
    return f'{used} / {capacity} > {CLAIM_FILLING_SHARE} and on ({_PVC}) {local}'


_POOL_PLAYBOOK = Citation('docs/operations.md', '12.3')


def _pool_filling(space: str, percent: str, bound: int, *, title: str, meaning: str) -> AlertRule:
    """`PoolFilling` for one of a pool's two spaces, past `bound` percent of it."""
    return AlertRule(
        alert='PoolFilling',
        expr=f'max by (node) ({_of_driver(percent)}) > {bound}',
        tier=Tier.ROUTINE,
        subject='{{ $labels.node }}',
        title=title,
        meaning=meaning,
        first_step='列出池里的卷和各自写了多少，找出谁在涨。',
        reading=f'已用 {COUNT}%，上限 {bound}%',
        playbook=_POOL_PLAYBOOK,
        pending=dt.timedelta(minutes=15),
        labels={'space': space},
    )


#: The volume family's rules. A claim is counted in its pool at its declared
#: size, so one that fills fails its own writes while its pool has room, and no
#: alert over the pool says so.
VOLUME_RULES: tuple[AlertRule, ...] = (
    AlertRule(
        alert='ClaimPending',
        expr=_claim_pending(),
        tier=Tier.ROUTINE,
        subject=_PVC_SUBJECT,
        title='卷一直没分到存储',
        meaning='有应用在等这个卷，30 分钟还没分到，那个应用起不来。',
        first_step='看这个卷和等它的 pod 的事件，找出为什么分不到。',
        reading=None,
        playbook=Citation('docs/operations.md', '12.2'),
        pending=dt.timedelta(minutes=30),
    ),
    AlertRule(
        alert='ClaimFilling',
        expr=_claim_filling(),
        tier=Tier.ROUTINE,
        subject=_PVC_SUBJECT,
        title='卷快满了',
        meaning=f'已用超过 {CLAIM_FILLING_SHARE:.0%}，满了以后应用写不进数据。',
        first_step='看是什么在占空间：正常增长就扩容，异常就清理。',
        reading='已用 {{ $value | humanizePercentage }}',
        playbook=Citation('docs/operations.md', '12.4'),
        pending=dt.timedelta(minutes=15),
    ),
    # Admission counts every volume at its declared size and refuses one the
    # pool has no room for, so a pool's data fills only as admitted claims are
    # written: past nine tenths, the pool is planned too tight, or admission
    # failed. Its metadata is sized at twice what the volumes admission lets in
    # can map, so three quarters of it is past anything they explain, with the
    # group's free extents still there to grow it into (cluster/storage.md
    # §3.4).
    _pool_filling(
        'data',
        POOL_DATA_PERCENT,
        90,
        title='本地存储池数据快满',
        meaning='这台节点的本地卷共用这个池，满了以后它们会同时写不进去。',
    ),
    _pool_filling(
        'metadata',
        POOL_METADATA_PERCENT,
        75,
        title='本地存储池元数据快满',
        meaning='元数据满了，这台节点的本地卷也会同时写不进去。',
    ),
    # A node whose driver answers, and which serves no thin pool or has not
    # read its pool within the window (`_POOL_READ`). The hold is past the ten
    # minutes the driver takes to see a pool built after it started. A driver
    # that does not answer is `ScrapeTargetDown`'s. The driver goes on serving
    # a pool it has read until its pod restarts, so a pool taken from under a
    # running driver is reported at its next start.
    AlertRule(
        alert='PoolMissing',
        expr=(
            f'max by (node) ({_of_driver("up")}) == 1'
            f' unless on (node) ({_of_driver(POOL_SIZE)} and on (node) ({_POOL_READ}))'
        ),
        tier=Tier.ROUTINE,
        subject='{{ $labels.node }}',
        title='本地存储池不见了',
        meaning='这台节点没提供本地存储池，或它的数字停住了，「快满」告警因此不会响。',
        first_step='看建池的那个容器给出的结论。',
        reading=None,
        playbook=_POOL_PLAYBOOK,
        pending=dt.timedelta(minutes=30),
    ),
)


# -- The homelab host --------------------------------------------------------------

#: The share of its device the host's root filesystem keeps unallocated.
#: Below it, `HostRootDiskFilling` fires, and `HostRootDiskRunningOut` judges
#: how fast the rest goes. It is unallocated space, not free space, that a
#: btrfs filesystem runs out of: the free space inside chunks already
#: allocated to data serves no other kind.
HOST_ROOT_MARGIN = 0.1

#: The span `HostRootDiskRunningOut` reads the root filesystem's rate over, and
#: how soon that rate has to leave nothing unallocated for it to fire. An hour
#: is short enough that a fill which starts on a filesystem long at rest is not
#: averaged away, and that a burst is out of the rate within the hour after it
#: ends.
HOST_ROOT_RATE_WINDOW = dt.timedelta(hours=1)
HOST_ROOT_AHEAD = dt.timedelta(hours=4)

#: The share of a span every task of the host stood waiting for memory past
#: which `HostMemoryPressure` fires, and the span it is read over.
HOST_MEMORY_STALLED_SHARE = 0.1
HOST_MEMORY_WINDOW = dt.timedelta(minutes=5)

#: The window the kernel-log counter's counts are read over, which is also how
#: long an alert over one stays firing after the last it counted.
HOST_FAULT_WINDOW = dt.timedelta(hours=1)

#: The value of `HostSnapshotStale` past which the dataset has no snapshot at
#: all, in seconds: its time then reads 0, so its age is the time since 1970.
_NO_SNAPSHOT = 1e8

#: What the loss of each of the host's pools means.
_POOL_LOST = MappingProxyType(
    {
        'fast': 'worker 的两块盘都在这个池上：worker 停摆，重启后也起不来。',
        'nas': '挂 NAS 的应用现在都在出错。',
    }
)

#: What it means that a file of the host's textfile collector is not written.
_TEXTFILE_SILENT = MappingProxyType(
    {
        homelab_host.KERNEL_LOG: '「硬盘卡住」和「内存耗尽」两个告警读它的数，现在都不会响。',
        homelab_host.SNAPSHOT_AGE: (
            '「太久没有新快照」告警读它的数：文件没了它不会响，文件停着不更新，'
            f'它过 {chinese(conventions.max_age(homelab_host.SNAPSHOT_PERIOD))}会误响。'
        ),
    }
)


def _host_playbook(section: str) -> Citation:
    return Citation('docs/physical/homelab-host.md', section)


def _of_host(metric: str, *matchers: str) -> str:
    """A series the host's exporter serves."""
    return f'{metric}{{{", ".join((f'{JOB_LABEL}="{homelab_host.JOB}"', *matchers))}}}'


#: The host's exporter answers. No label, so it joins what the other rules
#: aggregate to one series.
_HOST_ANSWERS = f'max({_of_host("up")}) == 1'


def _of_root(devices: str) -> str:
    """The sum of a series of btrfs devices, over the devices of the root filesystem, which its label names."""
    root = _of_host(homelab_host.BTRFS_INFO, 'label="ROOT"')
    return f'sum({devices} and on (uuid) {root})'


def _root_unused_ahead() -> str:
    """What the root filesystem has unallocated `HOST_ROOT_AHEAD` from now, at the rate of the window.

    Only over devices that report now: a reboot can renumber the controllers,
    and the name a device had before it keeps its prediction for the window.
    """
    unused = _of_host(homelab_host.BTRFS_UNUSED)
    window, ahead = conventions.duration(HOST_ROOT_RATE_WINDOW), int(HOST_ROOT_AHEAD.total_seconds())
    return _of_root(f'(predict_linear({unused}[{window}], {ahead}) and {unused})')


#: The share of its device the root filesystem has unallocated.
_ROOT_SHARE = f'{_of_root(_of_host(homelab_host.BTRFS_UNUSED))} / {_of_root(_of_host(homelab_host.BTRFS_SIZE))}'

_ROOT_READING = '未分配 {{ $value | humanizePercentage }}'


def _host_faults(metric: str, by: str) -> str:
    """How much a count of the kernel-log counter rose over the window, by `by`: across a reboot too, where it starts again at 0."""
    return f'sum by ({by}) (increase({_of_host(metric)}[{conventions.duration(HOST_FAULT_WINDOW)}])) > 0'


def _host_pool_unavailable(pool: str) -> AlertRule:
    """`HostPoolUnavailable` for one of the host's pools: neither online nor degraded while the host answers.

    A pool that is not imported serves no state at all, so what is read is the
    absence of a state it works in rather than the presence of one it does
    not. A host that does not answer is `ScrapeTargetDown`'s.
    """
    serving = _of_host(homelab_host.POOL_STATE, f'zpool="{pool}"', 'state=~"online|degraded"')
    return AlertRule(
        alert='HostPoolUnavailable',
        expr=f'{_HOST_ANSWERS} unless on () (max({serving}) == 1)',
        tier=Tier.URGENT,
        subject='{{ $labels.zpool }}',
        title='存储池不可用',
        meaning=_POOL_LOST[pool],
        first_step=f'在家里服务器上运行 zpool status {pool}。',
        reading=None,
        playbook=_host_playbook('7.3'),
        # Past a scrape that the exporter's ZFS collector failed in.
        pending=dt.timedelta(minutes=5),
        labels={'zpool': pool},
    )


def _host_textfile_stale(textfile: homelab_host.Textfile) -> AlertRule:
    """`HostTextfileStale` for one file of the host's textfile collector: not written within one and a half of its periods while the host answers.

    A file that is no longer written leaves its series standing: a count that
    stands is what a host with no fault has, and a time that stands grows old
    whatever happens. One that is fresh is what is read, so that one its writer
    never wrote, one the exporter cannot read and one it stopped writing are
    one condition. The file is matched by its path, since the exporter serves
    the time of every file it reads, each written on a clock of its own. The age
    is the file's at the scrape, by the sample's own time: an evaluation reads
    a sample up to a scrape interval old, which is most of what `max_age`
    leaves over a period of a minute.
    """
    written = _of_host(homelab_host.TEXTFILE_TIME, f'file="{textfile.path}"')
    return AlertRule(
        alert='HostTextfileStale',
        expr=(
            f'{_HOST_ANSWERS} unless on () (max(timestamp({written}) - {written})'
            f' <= {conventions.duration(conventions.max_age(textfile.period))})'
        ),
        tier=Tier.ROUTINE,
        subject='{{ $labels.writer }}',
        title='家里服务器的读数停了',
        meaning=_TEXTFILE_SILENT[textfile],
        first_step='在家里服务器上用 systemctl status 看这个定时器和上次运行。',
        reading=None,
        playbook=_host_playbook('7.6'),
        # Past the first run after a boot, which clears the file and comes up to
        # a period later, and one that a busy host delays.
        pending=textfile.period + dt.timedelta(minutes=10),
        labels={'writer': textfile.writer},
    )


#: The host family's rules.
HOST_RULES: tuple[AlertRule, ...] = (
    AlertRule(
        alert='HostRootDiskFilling',
        expr=f'{_ROOT_SHARE} < {HOST_ROOT_MARGIN}',
        tier=Tier.ROUTINE,
        subject=None,
        title='家里服务器系统盘空间不足',
        meaning=f'系统盘未分配空间不到 {HOST_ROOT_MARGIN:.0%}；用完时 Home Assistant 虚拟机会被暂停。',
        first_step='在家里服务器上看系统盘的未分配空间，找出是什么在占。',
        reading=_ROOT_READING,
        playbook=_host_playbook('7.1'),
        pending=dt.timedelta(minutes=30),
    ),
    # A root filesystem with nothing left pauses Home Assistant's machine, once
    # its image needs a new chunk, so the push goes out on the rate, before
    # that. Above the margin no rate is read: a build that takes tens of
    # gigabytes and stops there is no finding.
    AlertRule(
        alert='HostRootDiskRunningOut',
        expr=f'{_ROOT_SHARE} < {HOST_ROOT_MARGIN} and on () {_root_unused_ahead()} <= 0',
        tier=Tier.URGENT,
        subject=None,
        title='家里服务器系统盘几小时内会满',
        meaning=f'照最近一小时的速度 {chinese(HOST_ROOT_AHEAD)}内用完；用完时 Home Assistant 虚拟机会被暂停。',
        first_step='在家里服务器上看系统盘的未分配空间，几分钟后再看是否还在减少。',
        reading=_ROOT_READING,
        playbook=_host_playbook('7.1'),
        # Past the first minutes of a series, where one chunk taken is a rate
        # that empties the device.
        pending=dt.timedelta(minutes=10),
    ),
    # Named by the drive, and by nothing else, since a controller's number
    # moves with enumeration. The count is joined to the drive that has its
    # number now, so for the window after a reboot that moved the numbers it
    # can name the wrong one, which the playbook's reading settles.
    AlertRule(
        alert='HostDiskStalled',
        expr=(
            f'sum by (model, serial) (({_host_faults(homelab_host.NVME_TIMEOUTS, "device")})'
            f' * on (device) group_left (model, serial) {_of_host(homelab_host.NVME_INFO)})'
        ),
        tier=Tier.ROUTINE,
        subject='{{ $labels.model }} {{ $labels.serial }}',
        title='家里服务器有块硬盘卡住',
        meaning='发往这块盘的命令在超时，盘可能快坏了，上面的数据有风险。',
        first_step='在家里服务器的内核日志里查这块盘的超时记录。',
        reading=f'{chinese(HOST_FAULT_WINDOW)}内超时 {COUNT} 次',
        playbook=_host_playbook('7.2'),
    ),
    AlertRule(
        alert='HostPoolDegraded',
        expr=f'max by (zpool) ({_of_host(homelab_host.POOL_STATE, 'state="degraded"')}) == 1',
        tier=Tier.ROUTINE,
        subject='{{ $labels.zpool }}',
        title='存储池少了冗余',
        meaning='池还在工作，但有盘缺失或坏了；再坏一块就可能丢数据。',
        first_step='在家里服务器上运行 zpool status，看是哪块盘。',
        reading=None,
        playbook=_host_playbook('7.3'),
    ),
    *(_host_pool_unavailable(pool) for pool in conventions.HOMELAB_HOST_POOLS),
    AlertRule(
        alert='HostMemoryPressure',
        expr=(
            f'max(rate({_of_host(homelab_host.MEMORY_STALLED)}[{conventions.duration(HOST_MEMORY_WINDOW)}]))'
            f' > {HOST_MEMORY_STALLED_SHARE}'
        ),
        tier=Tier.ROUTINE,
        subject=None,
        title='家里服务器内存紧张',
        meaning='机器上的任务都在等内存，它和上面的虚拟机会变得很慢。',
        first_step='在家里服务器上看哪些进程和虚拟机占内存最多。',
        reading='{{ $value | humanizePercentage }} 的时间在等内存',
        playbook=_host_playbook('7.4'),
        pending=dt.timedelta(minutes=15),
    ),
    AlertRule(
        alert='HostOutOfMemory',
        expr=_host_faults(homelab_host.OOM_KILLS, ''),
        tier=Tier.ROUTINE,
        subject=None,
        title='家里服务器内存耗尽',
        meaning='系统在杀进程腾内存，被杀的可能是 worker 或 Home Assistant。',
        first_step='在家里服务器的内核日志里查被杀的是什么。',
        reading=f'{chinese(HOST_FAULT_WINDOW)}内杀了 {COUNT} 个进程',
        playbook=_host_playbook('7.4'),
    ),
    AlertRule(
        alert='HostUnitFailed',
        expr=f'max by (name) ({_of_host(homelab_host.UNIT_STATE, 'state="failed"')}) == 1',
        tier=Tier.ROUTINE,
        subject='{{ $labels.name }}',
        title='家里服务器上的服务失败',
        meaning='这个系统服务停在失败状态，它负责的事没有在做。',
        first_step='在家里服务器上用 systemctl status 看这个服务。',
        reading=None,
        playbook=_host_playbook('7.5'),
        pending=dt.timedelta(minutes=10),
    ),
    AlertRule(
        alert='HostSnapshotStale',
        expr=(
            f'time() - max by (dataset) ({_of_host(homelab_host.NEWEST_SNAPSHOT)})'
            f' > {conventions.duration(conventions.max_age(homelab_host.SNAPSHOT_PERIOD))}'
        ),
        tier=Tier.ROUTINE,
        subject='{{ $labels.dataset }}',
        title='太久没有新快照',
        meaning='最近一份快照之后误删或改坏的文件，在家里服务器上找不回来。',
        first_step='在家里服务器上看 sanoid 的定时器和上次运行的日志。',
        reading=(
            f'{{{{ if gt $value {_NO_SNAPSHOT:.0e} }}}}一份快照也没有'
            f'{{{{ else }}}}最近一份是 {_AGE} 前的，允许 {chinese(conventions.max_age(homelab_host.SNAPSHOT_PERIOD))}{{{{ end }}}}'
        ),
        playbook=_host_playbook('7.7'),
    ),
    *(_host_textfile_stale(textfile) for textfile in homelab_host.TEXTFILES),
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
            **({'subject': rule.subject} if rule.subject is not None else {}),
            'summary': rule.summary,
            'title': rule.title,
            'meaning': rule.meaning,
            'first_step': rule.first_step,
            **({'reading': rule.reading} if rule.reading is not None else {}),
            'playbook': str(rule.playbook),
            PLAYBOOK_URL_ANNOTATION: playbook_url(rule.playbook),
        },
    }


#: The targets that say whether vmagent reaches a cloud node: `up` of three
#: jobs, each with a target on every node there, so no fault of one exporter
#: reads as a node out of reach. Each writes the `node` its target runs on.
_CLOUD_TARGETS = (
    f'up{{{JOB_LABEL}=~"{ETCD_JOB}|{KUBELET_JOB}|{NODE_EXPORTER_JOB}", node=~"{"|".join(conventions.CLOUD_NODES)}"}}'
)

#: No target on any cloud node answers vmagent, which scrapes from the home
#: site: every cloud node is cut off from the home, or down, or the home has no
#: internet. `absent` is the same after vmagent restarts meanwhile: service
#: discovery asks the API server, and then lists no cloud target. It holds
#: with no `up` at all too, which is `ScraperDown`.
CLOUD_NODES_UNREAD = f'max({_CLOUD_TARGETS}) == 0 or absent({_CLOUD_TARGETS})'

#: The window `AlertNotificationsFailing` counts failed notifications over.
_NOTIFICATIONS_WINDOW = dt.timedelta(minutes=15)
_NOTIFICATIONS = conventions.duration(_NOTIFICATIONS_WINDOW)

#: How long `AlertNotificationsFailing` holds back once a cloud node answers
#: again: until every failure of an outage of the home has left the window. The
#: five minutes over it are for a post that still fails after the home is back,
#: which it does for about three: an attempt in hand ends within
#: `commenter.RELAY_TIMEOUT`, a minute; alertmanager makes the next at most 90
#: seconds later, the longest wait of its backoff (60 seconds and half of that
#: at random, the defaults of `cenkalti/backoff` v4.3.0, which
#: `notify/notify.go` L909 takes at v0.32.1); and the failure is read at the
#: next scrape.
NOTIFICATIONS_SETTLE = _NOTIFICATIONS_WINDOW + dt.timedelta(minutes=5)

#: No cloud node answered at some scrape of the last `NOTIFICATIONS_SETTLE`.
#: An outage of the home is read off the cloud nodes, which stop answering
#: within a scrape or two of its start. Nor is it asked that GitHub answered no
#: write, as `CloudNodesUnreachable` asks for one (`_HOME_ONLINE`): the last
#: write before an outage counts for `HOME_ONLINE_WINDOW`, so the alert would
#: fire in an outage's first minutes.
_LATELY_UNREAD = (
    f'count_over_time(({CLOUD_NODES_UNREAD})'
    f'[{conventions.duration(NOTIFICATIONS_SETTLE)}:{conventions.duration(SCRAPE_INTERVAL)}])'
)

#: Each node's `Ready` condition as kube-state-metrics publishes it: one series
#: per node of the `true` status, 1 where the condition holds and 0 where it
#: does not.
_NODE_READY = 'kube_node_status_condition{condition="Ready",status="true"}'

#: Each GPU node's allocatable Intel GPU resource (`gpu.intel.com/i915`) and
#: its companion monitoring resource (`gpu.intel.com/monitoring`), as
#: kube-state-metrics publishes them. When the device plugin drops `i915`
#: registration after a kubelet restart, `gpu_intel_com_i915` falls to 0 or
#: disappears while `gpu_intel_com_monitoring` stays positive; a node without
#: an Intel GPU carries neither series.
_NODE_GPU_I915 = 'kube_node_status_allocatable{resource="gpu_intel_com_i915"}'
_NODE_GPU_MONITORING = 'kube_node_status_allocatable{resource="gpu_intel_com_monitoring"}'
_NODE_GPU_I915_ALLOCATABLE = f'max by (node) ({bridged(_NODE_GPU_I915)})'
_NODE_GPU_MONITORING_ALLOCATABLE = f'max by (node) ({bridged(_NODE_GPU_MONITORING)})'

#: How long after a node's boot `NodeBooted` fires, and how far back it reads
#: the boot time. The one length for both is what holds a boot to one firing:
#: a scrape made since the boot is read until the alert's end, whatever gap
#: follows it. A boot first scraped later than this raises nothing, so it is
#: longer than a node takes from its boot to its first scrape: on 2026-12-19
#: the worker, where vmagent runs too, started its applications three minutes
#: after it booted. And it is short, so that the alert resolves between the
#: boots of a slow loop and each is posted. alertmanager posts a resolution at
#: its group's next flush, up to `group_interval` late, five minutes at the
#: default the issue route leaves standing. It posts an alert that goes on
#: firing, or fires again before that flush, only at `repeat_interval`, four
#: hours (`needsUpdate`, `notify/notify.go` at v0.32.1), so of boots within
#: about 20 minutes of one another the first alone is posted.
NODE_BOOTED_WINDOW = dt.timedelta(minutes=15)
_BOOTED = conventions.duration(NODE_BOOTED_WINDOW)

#: Each node's boot time, a Unix time in whole seconds: the kernel's `btime`,
#: its wall clock less the time since boot (`getboottime64`,
#: `kernel/time/timekeeping.c` at Linux v6.18.44), so a step of the clock moves
#: it by the step and a slew does not. Talos steps a clock that is more than
#: 400 ms off (`AdjustTimeLimit`, `internal/pkg/ntp/consts.go` at v1.13.9), and
#: starts the kubelet, and so the node exporter, only once the clock is in
#: sync (`Condition`, `internal/app/machined/pkg/system/services/kubelet.go`),
#: so the correction made at a boot is over before the first scrape.
_BOOT_TIME = readings.series('node_boot_time_seconds', job=NODE_EXPORTER_JOB)

#: The window `MetricsDropped` counts ignored rows over.
_ROWS_WINDOW = dt.timedelta(minutes=30)

# -- The rules' own evaluation -----------------------------------------------------

#: The window a rule's failed evaluations are counted over, and the share of
#: its evaluations in it from which the rule counts as failing at that minute.
_RULE_WINDOW = dt.timedelta(minutes=10)
_RULE_FAILING_SHARE = 0.5

#: How many minutes of the span up to now a rule is failing at before it is
#: reported, and before it counts toward `MANY_RULES_FAILING`. The latter asks
#: for fewer minutes of a longer span. So a rule failing for long enough to be
#: reported counts toward the other alert already, and one of the two fires
#: at every such minute, whichever way the number of rules has just crossed.
#: The longer span holds two of the outages of a store that goes away every
#: half hour, at whatever minute it is read, so the alert for them stays.
RULE_FAILING_SPAN = dt.timedelta(minutes=30)
RULE_FAILING_MINUTES = 15
MANY_RULES_SPAN = dt.timedelta(minutes=60)
MANY_RULES_MINUTES = 12

#: From how many failing rules on one alert stands for all of them, so fewer
#: than this many alerts for single rules stand at one time. It bounds the
#: issues a reader closes by hand (cluster/architecture.md §4.3), so it is a
#: count and no share of the rules: as rules are added it stays what it is,
#: and the same cause, which then fails more of them, reaches it sooner. A
#: store that is busy turns away only the rules that meet no free place: tens
#: of them, which can stay well short of half.
MANY_RULES = 10


def _failed_evaluations(kind: str, label: str) -> str:
    """How many evaluations of each rule of `kind` failed in the window, its name moved from `label` to `rule`.

    A series per `id`, which tells apart two rules of one name in one group,
    and summed over the pods of vmalert, so that a restart of it, whose counts
    start again at 0 under another `instance`, neither hides a failure nor
    starts the count over. The name moves because vmalert gives an alert its
    own name under `alertname`.
    """
    failed = f'increase(vmalert_{kind}_rules_errors_total[{conventions.duration(_RULE_WINDOW)}])'
    return f'label_replace(sum by ({label}, group, file, id) ({failed}), "rule", "$1", "{label}", "(.+)")'


#: Whether each rule is failing, 1 or 0: the share of its group's rounds in the
#: window, each of which evaluates each rule of the group once, that its
#: evaluation failed in.
_RULE_FAILING = (
    f'(({_failed_evaluations("alerting", "alertname")} or {_failed_evaluations("recording", "recording")})'
    f' / on (group, file) group_left ()'
    f' sum by (group, file) (increase(vmalert_iteration_total[{conventions.duration(_RULE_WINDOW)}]))'
    f' >= bool {_RULE_FAILING_SHARE})'
)


def _failing_minutes(span: dt.timedelta) -> str:
    """At how many minutes of the `span` up to now each rule was failing; 0 for one that was at none."""
    return f'sum_over_time({_RULE_FAILING}[{conventions.duration(span)}:1m])'


#: `MANY_RULES` or more failing, which is a cause they share: the store, away
#: or restarting over and over or turning evaluations away, or one change that
#: broke them. One alert, and so one issue, stands for all of them.
#:
#: It holds on for as long as the minutes stay in its span, most of an hour
#: after the rules are evaluated again, so a number that crosses `MANY_RULES`
#: and back within that leaves it firing. An outage of the store of
#: `MANY_RULES_MINUTES` or more raises it once the store is back, since no
#: rule was evaluated for as long; a shorter one alone, and a restart, raise
#: nothing.
MANY_RULES_FAILING = AlertRule(
    alert='ManyRulesFailing',
    expr=f'count({_failing_minutes(MANY_RULES_SPAN)} >= {MANY_RULES_MINUTES}) >= {MANY_RULES}',
    tier=Tier.ROUTINE,
    subject=None,
    title='很多监控规则同时计算失败',
    meaning='最近一段时间，很多告警该响却可能没响；多半是监控存储停过、反复重启，或者忙得拒绝了查询。',
    first_step='看 vmalert 记下的报错；那里没有，就到日志里找。多数规则报的是同一句，照那一句找对应的步骤。',
    # Both in minutes, the unit they are compared in, where `chinese` writes the span as an hour.
    reading=(
        f'最近 {MANY_RULES_SPAN // dt.timedelta(minutes=1)} 分钟里，'
        f'有 {COUNT} 条规则失败过 {MANY_RULES_MINUTES} 分钟以上'
    ),
    playbook=Citation('docs/operations.md', '6.6'),
)

#: A rule at least half of whose evaluations fail, and have at as many minutes
#: of its span that no one failure and no restart reads so. It holds back
#: while `MANY_RULES_FAILING` does.
#:
#: vmalert counts a rule's failed evaluation whatever failed it: the store's
#: refusal, with 422 or with 429, or its silence, two results under one label
#: set, or a template (`exec` in `app/vmalert/rule/alerting.go` L440-604 and
#: `recording.go` L187-249 at VictoriaMetrics v1.150.0). It publishes the
#: count alone and no state of the last evaluation. The count is held against
#: the group's rounds rather than against a number, because a round has no
#: fixed length: the rules of a group are evaluated one after another, and
#: each one the store keeps waiting takes ten seconds of the round.
#:
#: The minutes are read off the counts, which vmagent delivers once the store
#: is back, and not counted by a `for`: vmalert keeps a hold through its own
#: failed evaluations, so a hold would run on through an outage and end in the
#: next one's first return, however little was evaluated in between.
#:
#: After a gap in vmalert's scrapes, as where vmagent was away, `increase`
#: takes what the gap held, or a few failures from before it, as growth at the
#: first sample, which stays in the window for ten minutes: fewer than either
#: alert asks for, so neither count is held to `counted`.
#:
#: One alert per rule rather than per group, so that the issue names what has
#: gone silent, and a second rule of a group that starts failing is an issue
#: of its own, where a change to a standing issue notifies nobody.
#:
#: A rule that is gone, edited or repaired leaves the span with its failures,
#: so no alert outlives its rule by more than the span.
#:
#: What the two cannot see is what ends their own evaluation. A store that
#: refuses or answers nothing, and a vmalert that is down, stop every rule,
#: the cluster's check-in among them, and the check-in's expiry at Home
#: Assistant is the alert (operations.md §4). Where the queries of these two
#: are refused and the others are answered, nothing reports it: the test that
#: holds every declared rule under the store's bound is what holds that off.
RULE_EVALUATION_FAILING = AlertRule(
    alert='RuleEvaluationFailing',
    expr=(
        f'max by (group, rule) ({_failing_minutes(RULE_FAILING_SPAN)} >= {RULE_FAILING_MINUTES})'
        f' unless on () ({MANY_RULES_FAILING.expr})'
    ),
    tier=Tier.ROUTINE,
    subject='{{ $labels.rule }}（{{ $labels.group }}）',
    title='监控规则反复计算失败',
    meaning='这条规则最近多半算不出结果，它盯的事情出了问题，可能不会有告警。',
    first_step='看 vmalert 记下的这条规则的报错；那里没有，就到 vmalert 的日志里找。',
    reading=f'最近 {chinese(RULE_FAILING_SPAN)}里有 {COUNT} 分钟在失败',
    playbook=Citation('docs/operations.md', '6.6'),
)

#: Every rule the component declares but the scrape-target family and the
#: kubeconfig copy's, by group (rfc-007 §7.2): the rules whose inputs that
#: family is derived from, so a new group of rules joins this tuple
#: (`rule_groups`).
#: Rule group name and pending window for `worker-gua-sync` (`components.cilium.worker_gua_sync`).
WORKER_GUA_SYNC_GROUP = 'worker-gua-sync'
_WORKER_GUA_SYNC_PENDING = dt.timedelta(minutes=10)

WORKER_GUA_SYNC_LB_NOT_READY = AlertRule(
    alert='WorkerGuaSyncLbNotReady',
    expr=f'min({worker_gua_sync.LB_READY}) == 0',
    tier=Tier.ROUTINE,
    subject=None,
    title='节点 IPv6 入口未就绪',
    meaning='家侧节点未拿到首选全球 IPv6 或负载均衡同步未收敛，家侧入口 IPv6 不可用。',
    first_step='先看 worker-gua-sync 的日志，再核对节点 eth0 的全球 IPv6 状态。',
    reading=None,
    pending=_WORKER_GUA_SYNC_PENDING,
    playbook=Citation('docs/operations.md', '16.1'),
)

WORKER_HOME_PREFIX_DENY_DEGRADED = AlertRule(
    alert='WorkerHomePrefixDenyDegraded',
    expr=f'min({worker_gua_sync.HOME_DENY_READY}) == 0',
    tier=Tier.ROUTINE,
    subject=None,
    title='家侧前缀拦截降级',
    meaning='集群对家侧全球 IPv6 前缀的出站拦截未就绪，可能保留旧前缀或尚未写入。',
    first_step='查看 worker-gua-sync 日志和 CiliumCIDRGroup 当前前缀。',
    reading=None,
    pending=_WORKER_GUA_SYNC_PENDING,
    playbook=Citation('docs/operations.md', '16.2'),
)

WORKER_GUA_SYNC_RECONCILE_FAILING = AlertRule(
    alert='WorkerGuaSyncReconcileFailing',
    expr=f'min({worker_gua_sync.RECONCILE_SUCCESS}) == 0',
    tier=Tier.ROUTINE,
    subject=None,
    title='节点 IPv6 同步持续报错',
    meaning='worker-gua-sync 调和 Kubernetes 对象持续出错，前缀与入口地址无法自动更新。',
    first_step='查看 worker-gua-sync 日志里的 API 报错、权限或网络异常。',
    reading=None,
    pending=_WORKER_GUA_SYNC_PENDING,
    playbook=Citation('docs/operations.md', '16.3'),
)

WORKER_GUA_SYNC_RULES: tuple[AlertRule, ...] = (
    WORKER_GUA_SYNC_LB_NOT_READY,
    WORKER_HOME_PREFIX_DENY_DEGRADED,
    WORKER_GUA_SYNC_RECONCILE_FAILING,
)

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
            # One alert per integration and reason, its identity: a refusal
            # and a server error are answered at different receivers
            # (operations.md §4). The series' own `instance`, alertmanager's
            # pod address, would make a restart of alertmanager a new alert.
            # It says nothing of an outage of the whole home, during it or
            # after it, which keeps what the issue receiver is posted from
            # leaving (cluster/architecture.md §4.3).
            AlertRule(
                alert='AlertNotificationsFailing',
                expr=(
                    f'sum by (integration, reason) (increase(alertmanager_notifications_failed_total[{_NOTIFICATIONS}])) > 0'
                    f' unless on() {_LATELY_UNREAD}'
                ),
                tier=Tier.ROUTINE,
                subject='{{ $labels.integration }}（{{ $labels.reason }}）',
                title='告警通知发不出去',
                meaning='有推送或 issue 没送到；Home Assistant 那边失败时，紧急告警不会响。',
                first_step='看告警发送程序的日志：被拒多半是 Home Assistant，服务器错误是写 issue 那边。',
                reading=f'{chinese(_NOTIFICATIONS_WINDOW)}内失败 {COUNT} 次',
                playbook=Citation('docs/operations.md', '4'),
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
            # new alert for a node that is still down. A gap in its series
            # leaves the hold running and the alert firing (`bridged`); across
            # a move of it, `max by` reads a node ready where either pod's
            # series last read it so, which delays the alert by no more than
            # the bridge.
            AlertRule(
                alert='NodeNotReady',
                expr=f'max by (node) ({bridged(_NODE_READY)}) == 0',
                tier=Tier.URGENT,
                subject='{{ $labels.node }}',
                title='节点不可用',
                meaning='这台机器 10 分钟没向集群报告正常，上面的应用可能都停了。',
                first_step='先看这台节点自己报的原因；如果刚升级过系统，先按升级那一节处理。',
                reading=None,
                playbook=Citation('docs/operations.md', '3'),
                pending=dt.timedelta(minutes=10),
            ),
            # One alert per node, its identity: with the boot time for a
            # label, each turn of a loop would be an alert of its own. The
            # value is the boot time rather than its age, so two firings that
            # read one time are one boot. The latest of the node's series is
            # read, since a machine made again under its node's name is
            # scraped under a new `instance` beside the old. The evaluation's
            # time less a boot time is how long the node has run by its own
            # clock, where that clock agrees with vmalert's, so a step that
            # brings it there raises the alert only for a node that has run
            # for less than the window by its own clock.
            AlertRule(
                alert='NodeBooted',
                expr=f'max by (node) (last_over_time({_BOOT_TIME}[{_BOOTED}])) > time() - {_BOOTED}',
                tier=Tier.ROUTINE,
                subject='{{ $labels.node }}',
                title='节点重启过',
                meaning='这台机器刚启动过；不是你安排的升级或重启，就是崩溃、断电或复位。',
                first_step='先确认这个时间有没有安排过升级、重启或换机。',
                reading='{{ $value | humanizeTimestamp }} 启动',
                playbook=Citation('docs/operations.md', '3'),
            ),
            # One alert per node, its identity: kube-state-metrics' `instance`
            # and `pod` are dropped by `max by (node)`, and every selector is
            # bridged across a restart of kube-state-metrics. Naming no node
            # keeps this an invariant over every GPU node: `i915` dropping to 0
            # fires directly, and `i915` disappearing while `monitoring` stays
            # positive catches dropped registration where the resource leaves
            # `status.allocatable` altogether.
            AlertRule(
                alert='NodeGpuUnavailable',
                expr=(
                    f'({_NODE_GPU_I915_ALLOCATABLE} == 0)'
                    f' or ({_NODE_GPU_MONITORING_ALLOCATABLE} > 0'
                    f' unless on (node) {_NODE_GPU_I915_ALLOCATABLE} > 0)'
                ),
                tier=Tier.ROUTINE,
                subject='{{ $labels.node }}',
                title='节点 GPU 不可用',
                meaning='这台节点不再提供 Intel GPU；正在跑的 GPU 应用暂时不受影响，但新起或重启的会一直起不来。',
                first_step='先看这台节点当前上报的 GPU 数量，再看 intel-gpu-plugin 是否还在它上面运行。',
                reading=None,
                playbook=Citation('docs/operations.md', '11.1'),
                pending=dt.timedelta(minutes=5),
            ),
        ),
    ),
    RuleGroup('backup-freshness', tuple(_freshness(retention) for retention in conventions.RETENTION_CLASSES)),
    RuleGroup(BACKUP_SIZE_GROUP, (BACKUP_EMPTY, BACKUP_FILES_UNREAD)),
    RuleGroup('volumes', VOLUME_RULES),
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
            # and `pod` would make a restart of it a new alert. A target's
            # rows from before a gap in its scrapes are not counted again
            # (`counted`).
            AlertRule(
                alert='MetricsDropped',
                expr=f'sum by (job, reason) ({counted("vm_rows_ignored_total", _ROWS_WINDOW, up="up")})',
                tier=Tier.ROUTINE,
                subject='{{ $labels.job }}（{{ $labels.reason }}）',
                title='监控数据被丢弃',
                meaning='监控存储在拒收一部分数据，相关的图表和告警会缺这些数据。',
                first_step='先看原因，处理步骤里每种原因各有一条。',
                reading=f'{chinese(_ROWS_WINDOW)}内丢 {COUNT} 行',
                playbook=Citation('docs/operations.md', '6.1'),
            ),
            MANY_RULES_FAILING,
            RULE_EVALUATION_FAILING,
        ),
    ),
    RuleGroup('log-store', (LOGS_DROPPED,)),
    RuleGroup('homelab-host', HOST_RULES),
    RuleGroup(WORKER_GUA_SYNC_GROUP, WORKER_GUA_SYNC_RULES),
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
                subject=None,
                title='集群管理员凭证快过期',
                meaning=(
                    f'部署里存的集群管理员凭证 {chinese(conventions.KUBECONFIG_ALERT_MARGIN)}内过期，'
                    '过期后集群上的两个部署都会连不上集群。'
                ),
                first_step='运行 credentials derived sync --only kubeconfig，再合并它改出的文件。',
                reading=f'{expiry.astimezone(dt.UTC):%Y-%m-%d} 过期',
                playbook=Citation('docs/operations.md', '2.5'),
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
_TARGETS_PLAYBOOK = Citation('docs/operations.md', '6.4')

#: No target reports at all: vmagent is down, or none of what it scrapes
#: reaches the store. vmagent writes `up` for every target it scrapes, so a
#: store holding no `up` series is a scraper that stopped, whichever job is
#: watched.
SCRAPER_DOWN = AlertRule(
    alert='ScraperDown',
    expr='absent(up)',
    tier=Tier.URGENT,
    subject=None,
    title='监控采集停了',
    meaning='没有任何监控目标在上报，所有依赖监控数据的告警都不会响。',
    first_step='看监控采集程序是否在运行，日志里是否写不进存储。',
    reading=None,
    playbook=_TARGETS_PLAYBOOK,
    pending=TARGET_DOWN_PENDING,
)

#: How far back the home's last answer from the internet is looked for. Longer
#: than two writes of the issue leg lie apart, which is `ISSUE_LEG_REPEAT`,
#: alertmanager's group interval, a scrape and a second attempt, so the reading
#: stands without a break while the home has the internet. Shorter than
#: `CloudNodesUnreachable` waits, so the last write before an outage does not
#: carry the alert through its wait.
HOME_ONLINE_WINDOW = dt.timedelta(minutes=8)

#: The home has the internet: GitHub answered a write of the issue receiver,
#: which is held at the home site (`issues.CONSTRAINTS`) and reaches GitHub
#: over the home's uplink, neither through a cloud node nor over KubeSpan. No
#: such write, or no series, reads as no internet, so an incident of GitHub's
#: keeps the alert silent too, and so does a restart of vmagent inside the cut,
#: which then lists no receiver. What pushes then is the cluster's check-in
#: (`HEARTBEAT`).
_HOME_ONLINE = f'sum(increase({_ISSUE_LEG_COUNT}[{conventions.duration(HOME_ONLINE_WINDOW)}])) > 0'

#: For ten minutes the home has had the internet and no target on any cloud
#: node has answered: what is cut is the way between the home and the cloud
#: nodes, or the nodes are down. No other `urgent` alert is sure to report it,
#: since each that reads a cloud node reads it through a scrape that fails with
#: the rest.
#:
#: Both stand through the whole wait. So an outage of the whole home raises
#: nothing, however long it is, and neither do the minutes after it in which
#: KubeSpan comes back.
CLOUD_NODES_UNREACHABLE = AlertRule(
    alert='CloudNodesUnreachable',
    expr=f'({CLOUD_NODES_UNREAD}) and on() ({_HOME_ONLINE})',
    tier=Tier.URGENT,
    subject=None,
    title='家里连不上云端节点',
    meaning='家里能上网，但到所有云端节点的内部连接断了：从外面打不开家里的应用，要登录的应用也拒绝外面的人；看云端节点的告警不会响。',
    first_step='在家里的网络上看工作节点到云端节点的 KubeSpan 连接。',
    reading=None,
    playbook=Citation('docs/operations.md', '3'),
    pending=dt.timedelta(minutes=10),
)


def target_down(job: str) -> AlertRule:
    """The job's targets report nothing: one whose scrape fails, or none listed at all, while some target reports.

    vmagent writes `up` as 0 for a target whose scrape fails, and stops writing
    it for a target that leaves service discovery, marking the series stale
    at once (`lib/promscrape/scrapework.go` L333-356 at VictoriaMetrics
    v1.150.0), so the first is `up == 0` and the second `absent`, and either
    alone misses the other. Neither is raised while no target on any cloud
    node answers (`CLOUD_NODES_UNREAD`), when every job with a target there
    fails, or every job at all: `CloudNodesUnreachable` or `ScraperDown` says
    so for all of them, and an outage of the whole home is raised by nothing.
    A fault of the job's own that begins meanwhile is reported once the condition ends, and an alert that
    already fires resolves with the condition's first evaluation, however short
    it stands, and fires again `TARGET_DOWN_PENDING` after it.

    It is one alert per job, labeled with the job alone, which is its
    identity (operations.md §6.4): the failing branch takes the lowest `up`
    of the job's targets, and `absent` carries the selector's `job`, so a
    target that fails and one that leaves discovery are the same alert, and
    so is a target replaced under a new `instance` or `pod`.
    """
    selector = f'up{{{JOB_LABEL}="{job}"}}'
    return AlertRule(
        alert='ScrapeTargetDown',
        expr=f'(min by ({JOB_LABEL}) ({selector}) == 0 or absent({selector})) unless on() ({CLOUD_NODES_UNREAD})',
        tier=Tier.ROUTINE,
        subject=f'{{{{ $labels.{JOB_LABEL} }}}}',
        title='没有上报监控数据',
        meaning='读它数据的告警现在都不会响。',
        first_step='先看它是在列但抓取失败，还是根本没被列为目标。',
        reading=None,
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
    """Each series the groups' recording rules write, and the expression it is written from.

    A series several rules write, each under labels of its own, is written
    from all of their expressions, joined by `or`.
    """
    found: dict[str, list[str]] = {}
    for group in groups:
        for rule in group.rules:
            if isinstance(rule, RecordingRule):
                found.setdefault(rule.record, []).append(rule.expr)
    return {
        record: ' or '.join(f'({expr})' if len(exprs) > 1 else expr for expr in exprs)
        for record, exprs in found.items()
    }


def inputs(expr: str, jobs: Sequence[ScrapeJob], records: Mapping[str, str] = MappingProxyType({})) -> frozenset[str]:
    """The jobs whose series an expression reads, refusing a metric it reads by name alone that no job exports.

    A series one of `records` writes is read through the expression it is
    written from, so an alert over a reading reads the jobs the reading does.
    One of `IMPORTED` is read from no job, and neither is `up` where the
    selector names none: vmagent writes it for every target, so it is no one
    job's. An expression that reads such an `up` and no job is refused, since
    a job that leaves service discovery would silence it with nothing
    watching. A series of kube-state-metrics --
    one the selector reads from `KUBE_STATE_METRICS_JOB`, by its `job` or by
    that job's `exports` -- read at an instant, or over a range shorter than
    `TARGET_DOWN_PENDING`, is refused: each restart of kube-state-metrics
    leaves a gap in it (`jobs.SERIES_BRIDGE`), and a gap may last that long
    before `ScrapeTargetDown` reports it, so a shorter read would change the
    verdict of the rule reading it in a gap nothing reports.
    """
    read: set[str] = set()
    every_target = False
    for selector in selectors(expr):
        if selector.metric in records:
            read |= inputs(records[selector.metric], jobs, records)
            continue
        if selector.jobs is not None:
            exporters = set(selector.jobs)
        elif selector.metric == 'up':
            every_target = True
            continue
        elif re.fullmatch(IMPORTED, selector.metric):
            continue
        else:
            exporters = {job.job for job in jobs if re.fullmatch(job.exports, selector.metric)}
        if not exporters:
            raise ValueError(
                f'{expr!r} reads {selector.metric!r}, which it selects by no {JOB_LABEL} and no scrape job exports'
            )
        if KUBE_STATE_METRICS_JOB in exporters and (selector.over is None or selector.over < TARGET_DOWN_PENDING):
            read_over = 'at an instant' if selector.over is None else f'over {conventions.duration(selector.over)}'
            raise ValueError(
                f'{expr!r} reads {selector.metric!r} of {KUBE_STATE_METRICS_JOB} {read_over}, '
                'shorter than a gap in it may last before `ScrapeTargetDown` reports it: read it over a range of at least '
                f'{conventions.duration(TARGET_DOWN_PENDING)}, through `jobs.bridged` for its value'
            )
        read |= exporters
    if every_target and not read:
        raise ValueError(
            f"{expr!r} reads 'up' under no {JOB_LABEL} and no job's series beside it, so no job is watched"
        )
    return frozenset(read)


def scrape_targets(groups: Sequence[RuleGroup], jobs: Sequence[ScrapeJob]) -> RuleGroup:
    """The scrape-target family over `groups`: `ScraperDown`, `CloudNodesUnreachable`, and an alert for each job some alert of them reads."""
    records = recorded(groups)
    alerts = [rule for group in groups for rule in group.rules if isinstance(rule, AlertRule)]
    read = {job for rule in alerts for job in inputs(rule.expr, jobs, records)}
    return RuleGroup(
        'scrape-targets', (SCRAPER_DOWN, CLOUD_NODES_UNREACHABLE, *(target_down(job) for job in sorted(read)))
    )


def rule_groups(jobs: Sequence[ScrapeJob]) -> tuple[RuleGroup, ...]:
    """The component's rules but the kubeconfig copy's, by group: `ALERT_GROUPS`, and the scrape-target family over them.

    The family is derived from `ALERT_GROUPS` alone, so a group of rules joins
    `ALERT_GROUPS` rather than this tuple, or the jobs it reads go unwatched.
    The kubeconfig copy's rule reads no series, so it has no job to add.
    """
    return (*ALERT_GROUPS, scrape_targets(ALERT_GROUPS, jobs))
