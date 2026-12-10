"""The readings: what the control planes and the workloads are measured by, each defined once, as data (Aetf/kluster-ops#790 §5).

**A reading is a name, a window, an expression of its window, a unit, and the
bounds the canon gives it.** The expression is PromQL over the history store's
series (`components.monitoring.stores.HISTORY_CLASS`), a function of the window
it computes over (`Reading.compute`), and `Reading.expr` is that function at the
reading's own window. The history keeps a reading's inputs rather than its
result, so a reading whose definition changes is computed again, the same way,
over every period on record, and two periods always compare under one
definition. The bounds are the canon's (cluster/nodes.md §1.1 and §1.2, and the
per-wave gate of cluster/migration.md §0 rule 6), each with the phrase that
states it and where, in one of two kinds:

- **a `Budget`** holds at every point of the reading, so a single window can
  breach it (`Budget.breach`). It says how it holds over a wave's window
  (`Over`): in `EVERY` window of the reading, or, for an absence of what the
  reading counts, over the `WHOLE` of the window; whether it binds through
  the peaks the window excludes (`Budget.peaks`), which rule 6's peak clause
  states budget by budget; and what glitch past its limit the per-wave gate
  lets pass (`Budget.glitch`): spells of the reading outside it, each no
  longer than it allows and none soon after another, which rule 6 states
  beside the budget's own phrase;
- **a `Summary`** holds over a wave's window as a whole, the mean over it or
  the 99th percentile of the reading's windows (`Statistic`), and no single
  window breaches it, so it has no breach to alert or draw on.

Everything else reads this table:

- **the recording rules** (`components.monitoring.rules`): one per reading,
  under `record`, `kluster:<name>:<window>`, which vmalert writes through
  vmagent to both stores, and which the history keeps by its prefix;
- **the SLO alerts** (`components.monitoring.rules`): each compares a
  reading's recorded series with the reading's budget, so an alert's
  threshold is its budget by construction, and none can be written over a
  summary;
- **the dashboard** (`components.monitoring.dashboard`): a row per
  `Resource`, a panel per reading, each drawing `Reading.history_query` over
  the history, so it draws every period the history holds, imported ones
  among them, under one definition;
- **the per-wave gate** of rule 6, which reads the same series over a wave's
  window: each budget by its `Over`, its `peaks` and its `glitch`, each
  summary by its statistic, and the reading over a whole stretch of the
  window as `Reading.compute` at the stretch's length.

**Every selector names its scrape job and selects this cluster** (`series`):
the job, so that a reading reads one exporter's series of a name and the
scrape-target family watches exactly what it reads; and `cluster=""`, since
the history also holds the legacy cluster's series under `cluster="legacy"`
(cluster/migration.md §2.1), which a sum by node, pod or namespace would
otherwise add to this cluster's.

**A reading of a node groups by `node`**, which every source here labels its
series with: the operator's node scrapes, the kubelet's and etcd's, and the
node exporter's and the Cilium agent's scrapes
(`components.monitoring.NODE_EXPORTER_ENDPOINT`, `CILIUM_AGENT_ENDPOINT`). An
etcd member is its node, and a Cilium agent the node it runs on. A reading is
recorded for every node its series come from; a budget
binds the control planes alone (`CONTROL_PLANE`), and the dashboard shows
them.

**The load classes are nodes.md §1.1's**, each read where that
table reads it: the control-plane slice is etcd's own series and the API
server's, the controller manager's and the scheduler's pods by name;
the pods are Envoy's pods and every pod outside the namespaces the
platform's components run in (`PLATFORM_NAMESPACES`); the platform is the
node's total less the other two, which is everything Talos, the kubelet,
containerd and the platform's pods take. The pods' limits are summed over
those outside the platform's namespaces, so Envoy, which runs in Cilium's
namespace with no limit, is left out of the sum. The classes carry no
budget: a control plane is budgeted by its allocatable, which the scheduler
holds every pod's requests to, and a plan checks the pods against it by
their requests (nodes.md §1.1), so the classes and the pods' limits are
read, not bound.
etcd's own series give its CPU and its memory whole, and of its I/O its
WAL's bytes alone: no count of its backend's bytes exists, so its I/O is a
lower bound and the platform's, the rest of the boot volume's writes, takes
the difference. The same sources bound the boot volume's writes other than
etcd's from above (nodes.md §1.2 rule 2), which is the side a budget can be
held on: every WAL fsync and backend commit is at least one write of etcd's.

**A pod left unscheduled is read from kube-state-metrics' `PodScheduled`
condition**, whatever holds it there: a node short of CPU or memory, an
affinity, a claim on a node that is down. Neither the scheduler's event nor
its message is kept anywhere, and the condition says only that the pod is
unscheduled, not why, so the cause is read off the pod the reading names.

**The workloads are read across the cluster, from kube-state-metrics and
Envoy**, each reading a budget of rule 6's item 7 over every namespace, the
platform's among them: a container's restarts and its kills for memory,
each Deployment, StatefulSet and DaemonSet short of its ready replicas, and
the errors of the gate's ExternalAuth check that each Envoy counts. Where a
reading counts what is wrong, a series of 0 stands beside it while its
exporter reports, so an exporter gone silent reads as no value rather than
as nothing wrong.

**KubeSpan's paths are read through what crosses them**, since KubeSpan
exports no peer's state as a series: between control planes, each etcd member's connected peers;
from each node to every other, its Cilium agent's health probes of every
node's host. A member that is down, or an agent whose scrape fails or that
publishes no count, reads as its paths down, which is the side a gate errs on.

**Two readings' inputs the history does not keep** (`inputs_kept`): the API
server's latency, whose duration histogram is the largest family the store
holds, and each node's paths to every other, which read the Cilium agent's
probe counts and its `up`. The history keeps their recorded results alone, so
a change to either's definition applies from the change on, and a reading over
a stretch, which computes the expression again, is held off them: neither
takes a `WHOLE` budget or a mean.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from kluster import conventions
from kluster.conventions.schedule import OCI_METRICS_PULL
from kluster.lib.monitoring.jobs import (
    APISERVER_JOB,
    CILIUM_AGENT_JOB,
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    NODE_EXPORTER_JOB,
    SCRAPE_INTERVAL,
)

__all__ = (
    'APPLY_SECOND',
    'BOND',
    'BOOT_DEVICE',
    'CLASS_LABEL',
    'CLUSTER_LABEL',
    'CONTROL_PLANE',
    'CONTROL_PLANE_PODS',
    'ENVOY_PODS',
    'ETHERNET',
    'KUBESPAN',
    'NODE_HEALTH',
    'OCI_WINDOW',
    'PLATFORM_NAMESPACES',
    'POD_CGROUP',
    'READINGS',
    'RECORD_PREFIX',
    'THIS_CLUSTER',
    'WAL_FSYNC_SECOND',
    'Bound',
    'Budget',
    'Citation',
    'Glitch',
    'LoadClass',
    'Over',
    'Reading',
    'Resource',
    'Statistic',
    'Summary',
    'series',
)

#: The prefix every recorded series carries, which the history keeps whole.
RECORD_PREFIX = 'kluster'

#: The label the history's series of another cluster carry, and this
#: cluster's selection by it: its own series carry no such label.
CLUSTER_LABEL = 'cluster'
THIS_CLUSTER = f'{CLUSTER_LABEL}=""'

#: The control planes, as a matcher of the `node` label: the cloud nodes,
#: which are the control plane (nodes.md §4.2).
CONTROL_PLANE = f'node=~"{"|".join(conventions.CLOUD_NODES)}"'

#: The control-plane slice's pods, by name: Talos runs each as a static pod
#: named after its component and its node.
CONTROL_PLANE_PODS = 'kube-apiserver-.+|kube-controller-manager-.+|kube-scheduler-.+'

#: Envoy's pods, which answer `internet-gw`: the pods of Cilium's `cilium-envoy`
#: DaemonSet, in Cilium's namespace.
ENVOY_PODS = 'cilium-envoy-.+'

#: The namespaces `k8s-base` places its objects in: every pod there is the
#: platform's, Envoy's apart, and every pod elsewhere is a workload's. A test
#: holds the set to the namespaces the `k8s-base` program declares objects in,
#: so a namespace it adds is never read as a workload's.
PLATFORM_NAMESPACES: tuple[str, ...] = (
    conventions.CILIUM_NAMESPACE,
    conventions.CERT_MANAGER_NAMESPACE,
    conventions.ETCD_BACKUP_NAMESPACE,
    conventions.GATEWAY_NAMESPACE,
    conventions.MONITORING_NAMESPACE,
    conventions.INTEL_DEVICE_PLUGINS_NAMESPACE,
    conventions.NFD_NAMESPACE,
    conventions.LOCAL_PATH_NAMESPACE,
    conventions.CNPG_NAMESPACE,
    conventions.RELOADER_NAMESPACE,
    conventions.STATE_UPKEEP_NAMESPACE,
    conventions.VOLSYNC_NAMESPACE,
)

#: The label a reading by load class carries its class under.
CLASS_LABEL = 'class'


class LoadClass(StrEnum):
    """A load class of nodes.md §1.1, as the `class` label carries it.

    `WORKLOADS` is the table's pods class; its value is the label the
    history already records it under.
    """

    CONTROL_PLANE = 'control-plane'
    PLATFORM = 'platform'
    WORKLOADS = 'workloads'


class Resource(StrEnum):
    """What a reading measures: the dashboard's row, and the rule group its recording rule is in."""

    ETCD = 'etcd'
    CPU = 'cpu'
    MEMORY = 'memory'
    DISK = 'disk'
    NETWORK = 'network'
    LOAD_CLASSES = 'load-classes'
    WORKLOADS = 'workloads'
    API_SERVER = 'apiserver'


class Bound(StrEnum):
    """Which side of its limit a reading stays on, as the comparison that breaches it."""

    AT_MOST = '>'
    AT_LEAST = '<'


@dataclass(frozen=True)
class Citation:
    """A numbered section of a document of this repository: where the canon states something."""

    document: str
    """The document, from the repository's root."""
    section: str


class Over(StrEnum):
    """How a budget holds over a wave's window."""

    EVERY = 'every'
    """Each window of the reading inside it is within the limit: the worst one is judged."""
    WHOLE = 'whole'
    """The reading computed over the whole of each stretch of it is within the
    limit: an absence of what the reading counts, which an absence in every
    window of it is too."""


class Statistic(StrEnum):
    """What a summary takes of a reading over a wave's window."""

    MEAN = 'mean'
    """The reading over the whole of the window."""
    P99 = 'p99'
    """The 99th percentile of the reading's windows, laid end to end."""


@dataclass(frozen=True, kw_only=True)
class _Bounded:
    """A limit the canon gives a reading: the limit, the phrase stating it and where, and the series it binds."""

    limit: float
    bound: Bound
    stated: str
    """The canon's own phrase, in the section `source` names, with the window
    it states the limit over where it states one beside the number."""
    source: Citation
    scope: str = CONTROL_PLANE
    """A matcher selecting the reading's series the limit binds."""


@dataclass(frozen=True, kw_only=True)
class Glitch:
    """What a budget lets past its limit over a wave's window: spells of the reading outside it, each short, none soon after another.

    A spell is measured in the reading's own time, not the event's: a reading
    over a window holds an event in every window the event lies in, so an
    event outside the limit for any length reads as a spell of that length
    plus the window, where the reading marks every window it lies in.
    """

    lasting: dt.timedelta
    """The longest spell that passes: its first point outside the limit to its last, plus a scrape interval."""
    apart: dt.timedelta
    """The least time between two spells' starts on one member; a second spell sooner is a repeat."""
    stated: str
    """The canon's phrase for it, in its budget's `source`."""


@dataclass(frozen=True, kw_only=True)
class Budget(_Bounded):
    """A bound that holds at every point of the reading: how it holds over a wave's window, through its peaks, and past a glitch."""

    over: Over = Over.EVERY
    peaks: bool = False
    """Whether it holds over the wave's whole span, the windows the gate
    excludes from it included: rule 6's peak clause names each such budget."""
    glitch: Glitch | None = None
    """What the per-wave gate lets past the limit; `None` passes nothing. The
    limit stays what a single window breaches (`breach`), which no glitch
    changes."""

    def __post_init__(self) -> None:
        if self.over is Over.WHOLE and (self.limit != 0 or self.bound is not Bound.AT_MOST):
            raise ValueError(f'a budget over the whole window is an absence, at most 0: {self.stated!r}')
        if self.glitch is not None and self.over is not Over.EVERY:
            raise ValueError(
                f'a glitch is a spell of windows, which a whole-window absence has none of: {self.stated!r}'
            )

    def breach(self, series: str) -> str:
        """The expression that holds wherever `series`, recorded for this budget's reading, is outside it."""
        return f'{series}{{{self.scope}}} {self.bound} {_number(self.limit)}'


@dataclass(frozen=True, kw_only=True)
class Summary(_Bounded):
    """A bound over a wave's window as a whole, which no single window of the reading breaches."""

    statistic: Statistic


@dataclass(frozen=True, kw_only=True)
class Reading:
    """One reading: what it is called, over what window, how it is computed, and what bounds it."""

    name: str
    window: dt.timedelta
    compute: Callable[[dt.timedelta], str]
    """The reading's expression over a window of the given length."""
    unit: str
    """Grafana's identifier of the unit the value is in."""
    title: str
    """What the reading is, in a few words: its panel's title."""
    resource: Resource
    per: tuple[str, ...]
    """The labels that tell the reading's series apart."""
    budget: Budget | None = None
    summaries: tuple[Summary, ...] = ()
    inputs_kept: bool = True
    """Whether the history keeps the series the expression reads."""
    note: str = ''
    """What a reader of the reading's panel needs beside its title: how it is
    biased, where it is."""

    def __post_init__(self) -> None:
        whole = self.budget is not None and self.budget.over is Over.WHOLE
        mean = any(summary.statistic is Statistic.MEAN for summary in self.summaries)
        if not self.inputs_kept and (whole or mean):
            raise ValueError(f'{self.record}: the history keeps none of its inputs to compute it over a stretch')
        glitch = self.budget.glitch if self.budget is not None else None
        if glitch is not None and glitch.lasting <= self.window:
            raise ValueError(
                f'{self.record}: every spell lasts at least its window, so a glitch this short passes none'
            )

    @property
    def record(self) -> str:
        """The name of the reading's recorded series."""
        return f'{RECORD_PREFIX}:{self.name}:{conventions.duration(self.window)}'

    @property
    def expr(self) -> str:
        """The reading's expression over its own window: what its recording rule records."""
        return self.compute(self.window)

    @property
    def history_query(self) -> str:
        """The reading over any period of the history: its expression, or its record where none of its inputs is kept."""
        return self.expr if self.inputs_kept else self.record


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)


def series(metric: str, *matchers: str, job: str | None) -> str:
    """A selector of this cluster's series of `metric`, from `job` where the series has one, under `matchers`."""
    named = (f'job="{job}"',) if job is not None else ()
    return f'{metric}{{{", ".join((*named, THIS_CLUSTER, *matchers))}}}'


def _quantile(metric: str, by: str, window: dt.timedelta, *matchers: str, job: str) -> str:
    """The 99th percentile of a histogram's observations over the window, per `by`."""
    buckets = series(f'{metric}_bucket', *matchers, job=job)
    return f'histogram_quantile(0.99, sum by ({by}, le) (rate({buckets}[{conventions.duration(window)}])))'


def _increase(metric: str, by: str, window: dt.timedelta, *matchers: str, job: str | None) -> str:
    return f'sum by ({by}) (increase({series(metric, *matchers, job=job)}[{conventions.duration(window)}]))'


def _changes(metric: str, window: dt.timedelta, *, job: str) -> str:
    """How much a slow counter grew over the window, per node, where the counter was read at the window's start.

    `increase` reads a counter's first sample in a window that holds no
    sample before it as growth from 0, so a counter that sits above 0 and is
    read again after a scrape gap would count its whole value: every member's
    leader changes after vmagent comes back, say. Holding the
    window to a counter read at its start drops that window rather than
    counting it. What that gives up, window by window, is a change inside a
    gap longer than the window: every window after such a gap starts either
    inside it, which is dropped, or past the change. A reading over a whole
    stretch (`Reading.compute` at the stretch's length, `Over.WHOLE`) is the
    counter's increase over all of it where the counter was read at its
    start, so a change inside a gap is counted.
    """
    selected = series(metric, job=job)
    return f'sum by (node) (increase({selected}[{conventions.duration(window)}]) and {selected} offset {conventions.duration(window)})'


def _rate(metric: str, by: str, window: dt.timedelta, *matchers: str, job: str | None) -> str:
    return f'sum by ({by}) (rate({series(metric, *matchers, job=job)}[{conventions.duration(window)}]))'


_FIVE = dt.timedelta(minutes=5)
_TEN = dt.timedelta(minutes=10)
_HOUR = dt.timedelta(hours=1)

#: How far apart two spells of one budget on one control plane start for the
#: second to be a glitch of its own rather than a repeat: wider than the
#: platform's hourly jobs, so a glitch that rides one of them repeats.
_GLITCHES_APART = dt.timedelta(hours=2)

#: Where nodes.md and migration.md state the budgets.
_NODES_DISK = Citation('docs/cluster/nodes.md', '1.2')
_GATE = Citation('docs/cluster/migration.md', '0')

# -- etcd ---------------------------------------------------------------------------

#: The upper edge of etcd's WAL fsync bucket nearest one second: its buckets
#: double from a millisecond (`ExponentialBuckets(0.001, 2, 14)`,
#: `server/storage/wal/metrics.go` at etcd v3.6), so the bucket ending at
#: 1.024 s holds every fsync up to it, and the count less that bucket is the
#: fsyncs over it, which is what etcd's own `slow fdatasync` warning reports.
WAL_FSYNC_SECOND = '1.024'

#: The upper edge of etcd's apply bucket nearest under one second: its
#: buckets double from a tenth of a millisecond (`ExponentialBuckets(0.0001, 2,
#: 20)`, `server/etcdserver/txn/metrics.go` at etcd v3.6.12), so its edges near a
#: second are 0.8192 s and 1.6384 s and none is at 1 s. The count less the
#: bucket ending here holds every apply over a second, and some under it.
APPLY_SECOND = '0.8192'

_WAL_FSYNC = 'etcd_disk_wal_fsync_duration_seconds'
_BACKEND_COMMIT = 'etcd_disk_backend_commit_duration_seconds'
_APPLY = 'etcd_server_apply_duration_seconds'

#: The bytes etcd writes to its WAL, a gauge by type that only grows: the one
#: count of etcd's own I/O its listener serves.
_WAL_BYTES = 'etcd_disk_wal_write_bytes_total'


def _past(histogram: str, edge: str, window: dt.timedelta) -> str:
    """How many of an etcd histogram's observations over the window fell past the bucket ending at `edge`, per member."""
    return (
        f'{_increase(f"{histogram}_count", "node", window, job=ETCD_JOB)}'
        f' - {_increase(f"{histogram}_bucket", "node", window, f'le="{edge}"', job=ETCD_JOB)}'
    )


def _etcd() -> tuple[Reading, ...]:
    member = ('node',)
    leader_window = dt.timedelta(minutes=15)
    return (
        Reading(
            name='etcd_wal_fsync_p99',
            window=_FIVE,
            compute=lambda window: _quantile(_WAL_FSYNC, 'node', window, job=ETCD_JOB),
            unit='s',
            title='WAL fsync, p99',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0.010,
                bound=Bound.AT_MOST,
                stated='WAL fsync p99 under 10 ms in every 5 minutes',
                source=_GATE,
                peaks=True,
            ),
        ),
        Reading(
            name='etcd_wal_fsyncs_over_1s',
            window=_FIVE,
            compute=lambda window: _past(_WAL_FSYNC, WAL_FSYNC_SECOND, window),
            unit='short',
            title='WAL fsyncs over 1 s',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='no WAL fsync over 1 s',
                source=_NODES_DISK,
                over=Over.WHOLE,
                peaks=True,
            ),
        ),
        Reading(
            name='etcd_backend_commit_p99',
            window=_FIVE,
            compute=lambda window: _quantile(_BACKEND_COMMIT, 'node', window, job=ETCD_JOB),
            unit='s',
            title='Backend commit, p99',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0.025,
                bound=Bound.AT_MOST,
                stated='backend commit p99 under 25 ms over every 5 minutes',
                source=_NODES_DISK,
                peaks=True,
            ),
        ),
        Reading(
            name='etcd_apply_mean',
            window=_FIVE,
            compute=lambda window: (
                f'{_rate(f"{_APPLY}_sum", "node", window, job=ETCD_JOB)}'
                f' / {_rate(f"{_APPLY}_count", "node", window, job=ETCD_JOB)}'
            ),
            unit='s',
            title='Apply, mean',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(limit=0.1, bound=Bound.AT_MOST, stated='mean apply at most 100 ms', source=_GATE),
        ),
        Reading(
            name='etcd_apply_p99',
            window=_FIVE,
            compute=lambda window: _quantile(_APPLY, 'node', window, job=ETCD_JOB),
            unit='s',
            title='Apply, p99',
            resource=Resource.ETCD,
            per=member,
        ),
        Reading(
            name='etcd_applies_over_1s',
            window=_FIVE,
            compute=lambda window: _past(_APPLY, APPLY_SECOND, window),
            unit='short',
            title='Applies over 1 s (at most)',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0, bound=Bound.AT_MOST, stated='no apply over 1 s', source=_GATE, over=Over.WHOLE, peaks=True
            ),
            note=(
                f"An upper bound: the applies past {APPLY_SECOND} s, the edge of etcd's bucket nearest under a"
                ' second, so some under a second are counted too.'
            ),
        ),
        Reading(
            name='etcd_leader_changes',
            window=leader_window,
            compute=lambda window: _changes('etcd_server_leader_changes_seen_total', window, job=ETCD_JOB),
            unit='short',
            title='Leader changes',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0, bound=Bound.AT_MOST, stated='no leader change', source=_GATE, over=Over.WHOLE, peaks=True
            ),
        ),
        Reading(
            name='etcd_heartbeat_send_failures',
            window=_FIVE,
            compute=lambda window: _changes('etcd_server_heartbeat_send_failures_total', window, job=ETCD_JOB),
            unit='short',
            title='Heartbeat send failures',
            resource=Resource.ETCD,
            per=member,
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='heartbeat send failures not increasing',
                source=_GATE,
                # A burst of failures up to 5 minutes long, `lasting` less the
                # window. etcd sends each peer a heartbeat every heartbeat
                # interval, 100 ms (`components.talos.ETCD_HEARTBEAT_INTERVAL_MS`),
                # and counts one failed when it leaves more than two intervals
                # after the last (`server/etcdserver/raft.go` at etcd v3.6.12),
                # so a burst's count is bounded by its length, and the limit
                # stays 0. A leader change is a budget of its own, which binds
                # through the peaks whatever the spell.
                glitch=Glitch(
                    lasting=_TEN,
                    apart=_GLITCHES_APART,
                    stated='for at most 10 minutes at a stretch and at most once in any 2 hours',
                ),
            ),
        ),
        Reading(
            name='etcd_proposals_failed',
            window=_FIVE,
            compute=lambda window: _changes('etcd_server_proposals_failed_total', window, job=ETCD_JOB),
            unit='short',
            title='Failed proposals',
            resource=Resource.ETCD,
            per=member,
        ),
        Reading(
            name='etcd_peer_round_trip_p99',
            window=_FIVE,
            compute=lambda window: _quantile(
                'etcd_network_peer_round_trip_time_seconds', 'node, To', window, job=ETCD_JOB
            ),
            unit='s',
            title='Peer round trip, p99',
            resource=Resource.ETCD,
            per=('node', 'To'),
        ),
    )


# -- The node: CPU, memory, disk, network ----------------------------------------------

#: The modes in which a CPU does no work: `iowait` is idle time spent waiting
#: on I/O, which the I/O pressure readings count.
_IDLE = 'mode!~"idle|iowait"'


def _node_cpu(window: dt.timedelta, *matchers: str) -> str:
    """The cores a node's CPUs spent working over the window."""
    return _rate('node_cpu_seconds_total', 'node', window, _IDLE, *matchers, job=NODE_EXPORTER_JOB)


def _cpu() -> tuple[Reading, ...]:
    node = ('node',)

    def pressure(window: dt.timedelta, budget: Budget | None, *summaries: Summary) -> Reading:
        return Reading(
            name='node_cpu_pressure_some',
            window=window,
            compute=lambda length: _rate(
                'node_pressure_cpu_waiting_seconds_total', 'node', length, job=NODE_EXPORTER_JOB
            ),
            unit='percentunit',
            title=f'CPU pressure (some), {conventions.duration(window)}',
            resource=Resource.CPU,
            per=node,
            budget=budget,
            summaries=summaries,
        )

    return (
        Reading(
            name='node_cpu_used',
            window=_FIVE,
            compute=_node_cpu,
            unit='short',
            title='CPU used (cores)',
            resource=Resource.CPU,
            per=node,
        ),
        pressure(dt.timedelta(minutes=1), None),
        pressure(
            _TEN,
            Budget(
                limit=0.2,
                bound=Bound.AT_MOST,
                stated='CPU pressure (some) at most 20 % in every 10 minutes',
                source=_GATE,
            ),
            Summary(
                statistic=Statistic.MEAN,
                limit=0.1,
                bound=Bound.AT_MOST,
                stated='at most 10 % over the window',
                source=_GATE,
            ),
        ),
    )


def _memory() -> tuple[Reading, ...]:
    node = ('node',)
    available = series('node_memory_MemAvailable_bytes', job=NODE_EXPORTER_JOB)
    return (
        Reading(
            name='node_memory_available',
            window=_FIVE,
            compute=lambda window: f'min by (node) (min_over_time({available}[{conventions.duration(window)}]))',
            unit='bytes',
            title='Memory available, lowest',
            resource=Resource.MEMORY,
            per=node,
            budget=Budget(
                limit=2**30, bound=Bound.AT_LEAST, stated='available memory at least 1 GiB at its lowest', source=_GATE
            ),
        ),
        Reading(
            name='node_memory_pressure_full',
            window=_FIVE,
            compute=lambda window: _rate(
                'node_pressure_memory_stalled_seconds_total', 'node', window, job=NODE_EXPORTER_JOB
            ),
            unit='percentunit',
            title='Memory pressure (full)',
            resource=Resource.MEMORY,
            per=node,
            # 0.1 % of 5 minutes is 300 ms of full stall in a window, under
            # etcd's election timeout of 5 s
            # (`components.talos.ETCD_ELECTION_TIMEOUT_MS`,
            # declarative/physical.md §2), so no window inside the limit
            # holds a stall that alone outlasts it.
            budget=Budget(
                limit=0.001,
                bound=Bound.AT_MOST,
                stated='memory pressure (full) at most 0.1 % in every 5 minutes',
                source=_GATE,
            ),
        ),
    )


#: The control planes' boot volume as the kernel names it: every control
#: plane's boot volume is attached first, as `sda` (Aetf/kluster-ops#790 §1).
BOOT_DEVICE = 'device="sda"'

#: How far back a reading of OCI's series looks: as far as the pull may lag,
#: which is the one rule for stale over its hourly period, the age past which
#: `OciMetricsPullStale` reports it. A sample OCI's pull writes is stamped
#: with its own minute, up to a period after that minute, and a window this
#: long reads it for at least half a period after it lands.
OCI_WINDOW = conventions.max_age(OCI_METRICS_PULL.period)


def _oci(metric: str, over: str, window: dt.timedelta) -> str:
    """A per-volume reading of one of OCI's series, over the window."""
    selected = series(f'{conventions.OCI_BLOCKSTORE_METRICS}_{metric}', job=None)
    return f'{over} by (node, volume) ({over}_over_time({selected}[{conventions.duration(window)}]))'


def _boot_volume(metric: str, window: dt.timedelta, *matchers: str) -> str:
    """The rate of one of the node exporter's counters of the boot volume, per node."""
    return _rate(metric, 'node', window, BOOT_DEVICE, *matchers, job=NODE_EXPORTER_JOB)


def _disk() -> tuple[Reading, ...]:
    node = ('node',)
    volume = ('node', 'volume')

    def io_pressure(kind: str, metric: str, budget: Budget | None) -> Reading:
        return Reading(
            name=f'node_io_pressure_{kind}',
            window=_TEN,
            compute=lambda window: _rate(metric, 'node', window, job=NODE_EXPORTER_JOB),
            unit='percentunit',
            title=f'I/O pressure ({kind})',
            resource=Resource.DISK,
            per=node,
            budget=budget,
        )

    return (
        Reading(
            name='boot_volume_write_iops',
            window=_FIVE,
            compute=lambda window: _boot_volume('node_disk_writes_completed_total', window),
            unit='iops',
            title='Boot volume, writes',
            resource=Resource.DISK,
            per=node,
        ),
        Reading(
            name='boot_volume_write_bytes',
            window=_FIVE,
            compute=lambda window: _boot_volume('node_disk_written_bytes_total', window),
            unit='Bps',
            title='Boot volume, bytes written',
            resource=Resource.DISK,
            per=node,
        ),
        Reading(
            name='boot_volume_write_latency',
            window=_FIVE,
            compute=lambda window: (
                f'{_boot_volume("node_disk_write_time_seconds_total", window)}'
                f' / {_boot_volume("node_disk_writes_completed_total", window)}'
            ),
            unit='s',
            title='Boot volume, mean write latency',
            resource=Resource.DISK,
            per=node,
        ),
        Reading(
            # The time-weighted count of requests in flight, over the window:
            # the mean queue the volume held.
            name='boot_volume_io_in_flight',
            window=_FIVE,
            compute=lambda window: _boot_volume('node_disk_io_time_weighted_seconds_total', window),
            unit='short',
            title='Boot volume, I/O in flight',
            resource=Resource.DISK,
            per=node,
        ),
        Reading(
            # An upper bound: every WAL fsync and every backend commit asks
            # the volume for at least one write, so the rest is at most this.
            name='boot_volume_other_write_iops',
            window=_HOUR,
            compute=lambda window: (
                f'{_boot_volume("node_disk_writes_completed_total", window)}'
                f' - {_rate(f"{_WAL_FSYNC}_count", "node", window, job=ETCD_JOB)}'
                f' - {_rate(f"{_BACKEND_COMMIT}_count", "node", window, job=ETCD_JOB)}'
            ),
            unit='iops',
            title="Boot volume, writes other than etcd's (at most)",
            resource=Resource.DISK,
            per=node,
            budget=Budget(
                limit=300,
                bound=Bound.AT_MOST,
                stated='300 IOPS and 2.4 MB/s, averaged over an hour',
                source=_NODES_DISK,
            ),
            note="An upper bound: every WAL fsync and backend commit is counted as one write of etcd's, the least it takes.",
        ),
        Reading(
            # An upper bound: the WAL's bytes are at most the bytes they
            # cost the volume, and the backend's bytes, which etcd counts
            # nowhere, stay on this side.
            name='boot_volume_other_write_bytes',
            window=_HOUR,
            compute=lambda window: (
                f'{_boot_volume("node_disk_written_bytes_total", window)}'
                f' - {_rate(_WAL_BYTES, "node", window, job=ETCD_JOB)}'
            ),
            unit='Bps',
            title="Boot volume, bytes other than etcd's (at most)",
            resource=Resource.DISK,
            per=node,
            budget=Budget(
                limit=2.4e6, bound=Bound.AT_MOST, stated='2.4 MB/s, averaged over an hour', source=_NODES_DISK
            ),
            note="An upper bound: only the WAL's bytes are etcd's here; its backend's, which etcd counts nowhere, are not.",
        ),
        io_pressure(
            'some',
            'node_pressure_io_waiting_seconds_total',
            Budget(
                limit=0.1,
                bound=Bound.AT_MOST,
                stated='I/O pressure (some) at most 10 % in every 10 minutes',
                source=_GATE,
            ),
        ),
        io_pressure('full', 'node_pressure_io_stalled_seconds_total', None),
        Reading(
            name='volume_throttled_ios',
            window=OCI_WINDOW,
            compute=lambda window: _oci('VolumeThrottledIOs', 'sum', window),
            unit='short',
            title='Throttled I/O (OCI)',
            resource=Resource.DISK,
            per=volume,
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated="OCI's throttled I/O is 0 on every boot volume",
                source=_GATE,
                scope='volume="boot"',
                over=Over.WHOLE,
                peaks=True,
            ),
        ),
        Reading(
            name='volume_guaranteed_iops',
            window=OCI_WINDOW,
            compute=lambda window: _oci('VolumeGuaranteedIOPS', 'max', window),
            unit='iops',
            title='Guaranteed IOPS (OCI)',
            resource=Resource.DISK,
            per=volume,
        ),
        Reading(
            name='volume_guaranteed_throughput',
            window=OCI_WINDOW,
            compute=lambda window: _oci('VolumeGuaranteedThroughput', 'max', window),
            unit='MBs',
            title='Guaranteed throughput (OCI)',
            resource=Resource.DISK,
            per=volume,
        ),
    )


#: A node's uplink, the link its traffic leaves by, as the kernel names it: a
#: bond where the node has one, `bond0` on a control plane, and otherwise its
#: physical Ethernet link, `eth<n>` or, under predictable naming, `en…`. A
#: bond's member links carry what it does, so a node with a bond is read by
#: the bond alone. The names are the platform's to give, and the program
#: addresses the link by an alias of its own (`components.talos.UPLINK`);
#: `dummy0` and the CNI's links are none of these. On a control plane the
#: uplink carries the public traffic, and KubeSpan's too, encrypted.
BOND = 'bond[0-9]+'
ETHERNET = 'en.+|eth[0-9]+'

#: KubeSpan's WireGuard link, which Talos names `kubespan`.
KUBESPAN = 'kubespan'

#: The Cilium agent's count of health-probe paths by kind and by state, which
#: `kubespan_paths_reachable` reads.
NODE_HEALTH = 'cilium_node_health_connectivity_status'


def _both_ways(kind: str, link: str, by: str, function: str, window: dt.timedelta) -> str:
    """Received and transmitted together, over the links `link` matches, per `by`."""
    received, transmitted = (
        series(f'node_network_{direction}_{kind}', f'device=~"{link}"', job=NODE_EXPORTER_JOB)
        for direction in ('receive', 'transmit')
    )
    over = conventions.duration(window)
    return f'sum by ({by}) ({function}({received}[{over}]) + {function}({transmitted}[{over}]))'


def _scraped(window: dt.timedelta) -> str:
    """The lowest `up` of each node's Cilium agent over the window."""
    return f'min by (node) (min_over_time({series("up", job=CILIUM_AGENT_JOB)}[{conventions.duration(window)}]))'


def _paths_reachable(window: dt.timedelta) -> str:
    """1 where every path from the node held over the window, 0 where one did not or its agent went unread."""
    unreachable = series(NODE_HEALTH, 'type="node"', 'status="unreachable"', job=CILIUM_AGENT_JOB)
    return (
        f'({_scraped(window)} == 0)'
        f' or (max by (node) (max_over_time({unreachable}[{conventions.duration(window)}])) == bool 0)'
        f' or ({_scraped(window)} * 0)'
    )


def _active_peers(window: dt.timedelta) -> str:
    """Each member's peers connected over the window, of those whose own listener reported its ID over it."""
    active = series('etcd_network_active_peers', job=ETCD_JOB)
    server_id = series('etcd_server_id', job=ETCD_JOB)
    over = conventions.duration(window)
    return (
        f'min by (node, Remote) (min_over_time({active}[{over}]))'
        f' and on (Remote) label_replace(max by (server_id) (max_over_time('
        f'{server_id}[{over}])), "Remote", "$1", "server_id", "(.+)")'
    )


#: Rule 6's KubeSpan budget, which each of its two readings holds at 1: a path
#: up, a peer connected. Each reading turns a loss of any length into that
#: length plus its 5-minute window of 0, so one glitch serves both. It passes
#: a loss of up to two of the Cilium agent's probe rounds and stops one of
#: three. The agent probes each address once a round, and a round is
#: `(10 + 100 * ratio) s * ln(1 + n)` for the `n` addresses it probes, at the
#: default ratio of 0.5, which `components.cilium` leaves alone
#: (`setProbeInterval`, `pkg/health/server/prober.go`, and
#: `ClusterSizeDependantInterval`, `pkg/backoff/backoff.go`, at Cilium
#: v1.20.4): 132 to 170 s for the 8 to 16 host and health addresses of four
#: dual-stack nodes. A lost probe holds its path unreachable until the next
#: round. A state of `d` seconds is seen at no more than `⌈d / 30⌉` scrapes
#: and no fewer than `⌊d / 30⌋`, so two rounds of 170 s read as a spell of at
#: most 10.5 minutes and three of 132 s as one of at least 11.
_NO_PEER_DOWN = Budget(
    limit=1,
    bound=Bound.AT_LEAST,
    stated='no KubeSpan peer down',
    source=_GATE,
    glitch=Glitch(
        lasting=dt.timedelta(minutes=10.5),
        apart=_GLITCHES_APART,
        stated='for at most 10.5 minutes at a stretch and at most once in any 2 hours',
    ),
)


def _network() -> tuple[Reading, ...]:
    link = ('node', 'device')
    every_link = f'{BOND}|{ETHERNET}|{KUBESPAN}'
    return (
        Reading(
            # The uplink alone: KubeSpan's traffic crosses it encrypted,
            # so it holds the public traffic and KubeSpan's together, a request
            # to a home backend twice, as nodes.md §1.1 counts it.
            name='node_network_bytes',
            window=_FIVE,
            compute=lambda window: (
                f'{_both_ways("bytes_total", BOND, "node", "rate", window)}'
                f' or {_both_ways("bytes_total", ETHERNET, "node", "rate", window)}'
            ),
            unit='Bps',
            title='Network, public link and KubeSpan',
            resource=Resource.NETWORK,
            per=('node',),
            summaries=(
                Summary(
                    statistic=Statistic.P99,
                    limit=62.5e6,
                    bound=Bound.AT_MOST,
                    stated='at most 62.5 MB/s at the 99th percentile of 5-minute rates',
                    source=_GATE,
                ),
            ),
        ),
        Reading(
            name='node_link_bytes',
            window=_FIVE,
            compute=lambda window: _both_ways('bytes_total', every_link, 'node, device', 'rate', window),
            unit='Bps',
            title='Bytes, by link',
            resource=Resource.NETWORK,
            per=link,
        ),
        Reading(
            # etcd's members reach one another over KubeSpan, so a member
            # that keeps its peers connected has a path to each; one that
            # loses a peer reads it here, a member down as a path down. etcd
            # keeps a removed member's series at its last value for as long
            # as the process runs (`Transport.removePeer` deletes no label,
            # `rafthttp` at etcd v3.6.12), so a peer counts only while its own
            # listener reports its ID: a replaced member drops out with its
            # instance, and a member that is down drops out five minutes
            # later, once its own `etcd_server_id` leaves the window.
            name='etcd_active_peers',
            window=_FIVE,
            compute=_active_peers,
            unit='short',
            title='etcd peers connected, between control planes',
            resource=Resource.NETWORK,
            per=('node', 'Remote'),
            budget=_NO_PEER_DOWN,
            note='Stands for KubeSpan between control planes: a member down reads as its path down.',
        ),
        Reading(
            # Each node's Cilium agent probes the host of every node of the
            # cluster, its own among them, at the node's address of each family
            # (`healthNode.PrimaryIP` and `SecondaryIPs`,
            # `pkg/health/server/node.go` L38-63 at Cilium v1.20.4); a node with
            # no health endpoint is left out of the count
            # (`pkg/health/server/server.go` L176-178). A path is unreachable where its ICMP or its HTTP
            # probe failed for a stated reason, and unknown where neither has
            # a result yet, a node joining rather than a path lost
            # (`GetConnectivityStatusType` and `GetPathConnectivityStatusType`,
            # `pkg/health/client/client.go` L127-167). The agent publishes the
            # count of host paths in each state under `type="node"`, summed
            # over every node it has a result for (`collectNodeConnectivityMetrics`,
            # `pkg/health/server/server.go` L168-278). Every path to another
            # node rides KubeSpan, which carries every packet addressed to a
            # node's address in both families (`components.talos.kubespan_document`),
            # so a node that keeps every path reachable has KubeSpan to every
            # other. The count names no peer: a cut between the worker and the
            # control planes reads on both sides of it. An agent its own scrape
            # missed reads as its paths down, since its count is then absent,
            # not zero; so does one that answers its scrape and publishes no
            # count, as an agent does until its first probe report
            # (`server.go` L169-171). The history keeps neither series, so
            # this reading's record is all it keeps of it.
            name='kubespan_paths_reachable',
            window=_FIVE,
            compute=_paths_reachable,
            unit='short',
            title="Every node's host reachable from the node",
            resource=Resource.NETWORK,
            per=('node',),
            budget=_NO_PEER_DOWN,
            inputs_kept=False,
            note=(
                'Stands for KubeSpan from the node to every other: 0 where a path to any node missed a probe of its '
                'Cilium agent, or the agent went unscraped or published no count. It names no peer, so a cut reads '
                'on both of its sides.'
            ),
        ),
        Reading(
            name='node_link_drops',
            window=_FIVE,
            compute=lambda window: _both_ways('drop_total', every_link, 'node, device', 'increase', window),
            unit='short',
            title='Drops, by link',
            resource=Resource.NETWORK,
            per=link,
        ),
    )


# -- The load classes -----------------------------------------------------------------


#: The selection of a pod's own control group among `cAdvisor`'s series: no
#: container, and no image. Under containerd `cAdvisor` reports the pod's
#: sandbox, the pause container, with no container too, under the pause
#: image, and that series is a child of the pod's own, which counts it.
POD_CGROUP = ('container=""', 'image=""', 'pod!=""')


def _pods(metric: str, function: str, window: dt.timedelta, *matchers: str) -> str:
    """The pods' own control groups, as `cAdvisor` reports each pod on a control plane, over the window."""
    pods = series(metric, *POD_CGROUP, CONTROL_PLANE, *matchers, job=KUBELET_JOB)
    return f'{function}({pods}[{conventions.duration(window)}])'


def _by_class(metric: str, function: str, etcd: str, node: str, window: dt.timedelta) -> str:
    """A resource by load class on each control plane, from `cAdvisor`'s `metric` and etcd's and the node's totals.

    The control-plane slice is etcd's own series and its three pods; the
    pods are Envoy's pods and every pod outside the platform's namespaces,
    nothing where none runs; the platform is the node's total less the two.
    """
    platform = '|'.join(PLATFORM_NAMESPACES)
    control_plane = (
        f'sum by (node) ({function}({series(etcd, CONTROL_PLANE, job=ETCD_JOB)}[{conventions.duration(window)}]))'
        f' + sum by (node) ({_pods(metric, function, window, 'namespace="kube-system"', f'pod=~"{CONTROL_PLANE_PODS}"')})'
    )
    envoy = _pods(metric, function, window, f'namespace="{conventions.CILIUM_NAMESPACE}"', f'pod=~"{ENVOY_PODS}"')
    workloads = (
        f'(sum by (node) ({_pods(metric, function, window, f'namespace!~"{platform}"')} or {envoy}) or 0 * {node})'
    )
    classes = {
        LoadClass.CONTROL_PLANE: control_plane,
        LoadClass.WORKLOADS: workloads,
        LoadClass.PLATFORM: f'{node} - ({control_plane}) - {workloads}',
    }
    return ' or '.join(f'label_replace({expr}, "{CLASS_LABEL}", "{name}", "", "")' for name, expr in classes.items())


def _limits(resource: str, window: dt.timedelta) -> str:
    """The limits of the pods class on each control plane, of the pods that hold them.

    kube-state-metrics publishes each container's limits whatever its pod's
    phase, a finished Job's pod among them, which the scheduler no longer
    reserves anything for; so a pod counts while it is pending or running.
    A pod a rollout replaced counts until its series ends, not for a window
    after.
    """
    platform = '|'.join(PLATFORM_NAMESPACES)
    limits = series(
        'kube_pod_container_resource_limits',
        f'resource="{resource}"',
        CONTROL_PLANE,
        f'namespace!~"{platform}"',
        job=KUBE_STATE_METRICS_JOB,
    )
    holding = series('kube_pod_status_phase', 'phase=~"Pending|Running"', job=KUBE_STATE_METRICS_JOB)
    return (
        f'sum by (node) (last_over_time({limits}[{conventions.duration(window)}])'
        f' * on (namespace, pod) group_left () max by (namespace, pod) ({holding} == 1))'
    )


def _unscheduled(window: dt.timedelta) -> str:
    """1 for each pod left unscheduled over the whole window, and one series of 0 while kube-state-metrics reports a pod.

    kube-state-metrics publishes a pod's `PodScheduled` condition as one
    series per status, 1 on the condition's current status and 0 on the
    others (`createPodStatusScheduledFamilyGenerator`, `internal/store/pod.go`,
    and `addConditionMetrics`, `internal/store/utils.go`, at kube-state-metrics
    v2.19.1). A pod counts where its condition was false at every sample of
    the window and it was read at the window's start, so a pod created inside
    the window counts only once a whole window of it has passed. The series
    of 0 is what makes a kube-state-metrics gone silent read as no value
    rather than as no pod left unscheduled.
    """
    unscheduled = series('kube_pod_status_scheduled', 'condition="false"', job=KUBE_STATE_METRICS_JOB)
    over = conventions.duration(window)
    return (
        f'(max by (namespace, pod) (min_over_time({unscheduled}[{over}]) and {unscheduled} offset {over}) == 1)'
        f' or (0 * count({unscheduled}))'
    )


def _memory_used(window: dt.timedelta) -> str:
    """Each control plane's memory in use over the window: its total less its available, each its mean."""
    total = series('node_memory_MemTotal_bytes', CONTROL_PLANE, job=NODE_EXPORTER_JOB)
    available = series('node_memory_MemAvailable_bytes', CONTROL_PLANE, job=NODE_EXPORTER_JOB)
    over = conventions.duration(window)
    return f'sum by (node) (avg_over_time({total}[{over}]) - avg_over_time({available}[{over}]))'


def _load_classes() -> tuple[Reading, ...]:
    by_class = ('node', CLASS_LABEL)
    return (
        Reading(
            name='load_class_cpu',
            window=_FIVE,
            compute=lambda window: _by_class(
                'container_cpu_usage_seconds_total',
                'rate',
                'process_cpu_seconds_total',
                _node_cpu(window, CONTROL_PLANE),
                window,
            ),
            unit='short',
            title='CPU used by class (cores)',
            resource=Resource.LOAD_CLASSES,
            per=by_class,
        ),
        Reading(
            name='load_class_memory',
            window=_FIVE,
            compute=lambda window: _by_class(
                'container_memory_working_set_bytes',
                'avg_over_time',
                'process_resident_memory_bytes',
                _memory_used(window),
                window,
            ),
            unit='bytes',
            title='Memory used by class',
            resource=Resource.LOAD_CLASSES,
            per=by_class,
        ),
        Reading(
            name='load_class_io',
            window=_FIVE,
            compute=lambda window: _by_class(
                'container_fs_writes_bytes_total',
                'rate',
                _WAL_BYTES,
                _boot_volume('node_disk_written_bytes_total', window, CONTROL_PLANE),
                window,
            ),
            unit='Bps',
            title='Bytes written by class',
            resource=Resource.LOAD_CLASSES,
            per=by_class,
            note=(
                "etcd's share is its WAL's bytes alone, a lower bound; its backend's bytes, and containerd's"
                " unpacks and logs, are the platform's, which is the boot volume's writes less the other two."
                " A pod's writes to a volume of its own are subtracted from the boot volume's all the same."
            ),
        ),
        Reading(
            name='workloads_cpu_limits',
            window=_FIVE,
            compute=lambda window: _limits('cpu', window),
            unit='short',
            title='CPU limits of the pods (cores)',
            resource=Resource.LOAD_CLASSES,
            per=('node',),
        ),
        Reading(
            name='workloads_memory_limits',
            window=_FIVE,
            compute=lambda window: _limits('memory', window),
            unit='bytes',
            title='Memory limits of the pods',
            resource=Resource.LOAD_CLASSES,
            per=('node',),
        ),
        Reading(
            # Five minutes is the scheduler's own bound on how long a pod
            # waits between tries once it was found unschedulable
            # (`DefaultPodMaxInUnschedulablePodsDuration`,
            # `pkg/scheduler/backend/queue/scheduling_queue.go` at Kubernetes
            # v1.34.0), so a pod read here was refused again on a retry,
            # where one that waited out another pod's termination was not.
            name='pods_unscheduled',
            window=_FIVE,
            compute=_unscheduled,
            unit='short',
            title='Pods left unscheduled',
            resource=Resource.LOAD_CLASSES,
            per=('namespace', 'pod'),
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='no pod left unscheduled for 5 minutes',
                source=_GATE,
                scope='',
            ),
            note=(
                'Any pod, for any cause: 1 for a pod unscheduled at every sample of five minutes, and one series '
                'of 0 beside them while kube-state-metrics reports a pod. Read the cause off the pod it names.'
            ),
        ),
    )


# -- The workloads --------------------------------------------------------------------

#: The labels kube-state-metrics publishes a pod's container under.
_CONTAINER = 'namespace, pod, container'

#: How far apart two of one container's restarts are for the second to be a
#: loop: rule 6's repeat, as a second glitch is.
_RESTART_REPEAT = _GLITCHES_APART


def _restarts(window: dt.timedelta) -> str:
    """How many times each container that restarted over the window did: its newest count less its least; and one series of 0 while kube-state-metrics reports a container.

    `kube_pod_container_status_restarts_total` counts the restarts of one
    container of one pod (`docs/metrics/workload/pod-metrics.md` at
    kube-state-metrics v2.19.1), under the pod's name and not its `uid`, which
    the scrape drops. So a StatefulSet's pod recreated under its name carries
    on the same series from 0, and the least is that 0, which counts the new
    pod's restarts alone. A move of kube-state-metrics to a new pod starts a
    second series of each container under a new `instance`, and the two are
    read as one container's: the newest count is the new series', the least
    the old one's. A range function on the counter reads neither case:
    `increase` takes the first sample of the new target's series, a
    container's whole count, as restarts within the window (`rollupDelta` in
    `app/vmselect/promql/rollup.go` at VictoriaMetrics v1.150.0), and the
    window's greatest less its least counts a recreated pod's predecessor's
    total.
    """
    counts = series('kube_pod_container_status_restarts_total', job=KUBE_STATE_METRICS_JOB)
    over = conventions.duration(window)
    return (
        f'((max by ({_CONTAINER}) (last_over_time({counts}[{over}]))'
        f' - min by ({_CONTAINER}) (min_over_time({counts}[{over}]))) > 0)'
        f' or (0 * count({counts}))'
    )


def _oom_killed(window: dt.timedelta) -> str:
    """1 for each container killed for its memory within the window, and one series of 0 while kube-state-metrics reports a container.

    kube-state-metrics publishes a container's last termination as two
    series: its reason, one series valued 1 under the reason's own label, and
    its time (`internal/store/pod.go` at kube-state-metrics v2.19.1). A kill
    is read where, at a step of the window, the reason is `OOMKilled` and the
    time lies inside the window: the two are joined at every scrape interval
    of the window, so a kill before the window, followed by a termination of
    another reason inside it, is not read as one. Across a move of kube-state-metrics each
    is read as one container's series.
    """
    over = conventions.duration(window)
    killed = series(
        'kube_pod_container_status_last_terminated_reason', 'reason="OOMKilled"', job=KUBE_STATE_METRICS_JOB
    )
    at = series('kube_pod_container_status_last_terminated_timestamp', job=KUBE_STATE_METRICS_JOB)
    restarts = series('kube_pod_container_status_restarts_total', job=KUBE_STATE_METRICS_JOB)
    joined = f'max by ({_CONTAINER}) ({at}) and on ({_CONTAINER}) {killed}'
    return (
        f'count by ({_CONTAINER}) ('
        f'max_over_time(({joined})[{over}:{conventions.duration(SCRAPE_INTERVAL)}]) > time() - {int(window.total_seconds())}'
        f') or (0 * count({restarts}))'
    )


#: Each kind of workload, by the label kube-state-metrics names one of it
#: under, with the series of the replicas it asks for and of those ready
#: (`docs/metrics/workload/deployment-metrics.md`, `statefulset-metrics.md`
#: and `daemonset-metrics.md` at kube-state-metrics v2.19.1). A DaemonSet asks
#: for a pod on every node it is scheduled to.
_REPLICAS: tuple[tuple[str, str, str], ...] = (
    ('deployment', 'kube_deployment_spec_replicas', 'kube_deployment_status_replicas_ready'),
    ('statefulset', 'kube_statefulset_replicas', 'kube_statefulset_status_replicas_ready'),
    ('daemonset', 'kube_daemonset_status_desired_number_scheduled', 'kube_daemonset_status_number_ready'),
)


def _short(window: dt.timedelta) -> str:
    """1 for each workload short of its ready replicas at every sample of the window, and one series of 0 while kube-state-metrics reports a Deployment.

    A workload counts where its ready replicas were under those it asks for at
    each scrape of the window and it was read at the window's start, so one
    created inside the window counts only once a whole window of it has
    passed. A scrape with no sample, as across a restart of
    kube-state-metrics, is no sample of the window. A workload scaled to zero
    asks for none, and is never short.
    """
    over = conventions.duration(window)
    step = conventions.duration(SCRAPE_INTERVAL)
    kinds: list[str] = []
    for kind, asked, ready in _REPLICAS:
        by = f'namespace, {kind}'
        wanted = series(asked, job=KUBE_STATE_METRICS_JOB)
        held = series(ready, job=KUBE_STATE_METRICS_JOB)
        short = f'max by ({by}) ({wanted}) > bool max by ({by}) ({held})'
        kinds.append(
            f'(min_over_time(({short})[{over}:{step}]) == 1 and on ({by}) max by ({by}) ({wanted} offset {over}))'
        )
    deployments = series(_REPLICAS[0][1], job=KUBE_STATE_METRICS_JOB)
    return f'{" or ".join(kinds)} or (0 * count({deployments}))'


#: The errors Envoy counts of the gate's ExternalAuth check: a check whose
#: call to the portal failed, under the connection manager's scope,
#: `http.<prefix>.ext_authz.error` (`source/extensions/filters/http/ext_authz/ext_authz.cc`
#: at Envoy v1.35.0).
_GATE_ERRORS = 'envoy_http_ext_authz_error'


def _gate_errors(window: dt.timedelta) -> str:
    """The errors every Envoy counted of the gate's check over the window, of each Envoy read at the window's start.

    The counter is a slow one, so it is held to the window `_changes` holds a
    counter to. Where a series holds no sample the store reaches back to,
    `increase` reads a small first sample, one under 10 at VictoriaMetrics
    v1.150.0, as growth from 0: so an Envoy's small count read again after a
    gap in its scrape of ten minutes or more, or first scraped under labels
    it did not carry before, as at the apply that relabels its `job`, would
    read whole as errors within the window. What the hold gives up is the
    same: a new Envoy's errors in its first window, and errors inside a gap
    longer than the window.
    """
    errors = series(_GATE_ERRORS, job=CILIUM_ENVOY_JOB)
    over = conventions.duration(window)
    return f'sum(increase({errors}[{over}]) and {errors} offset {over})'


def _workloads() -> tuple[Reading, ...]:
    container = tuple(_CONTAINER.split(', '))
    return (
        Reading(
            name='container_restarts',
            window=_RESTART_REPEAT,
            compute=_restarts,
            unit='short',
            title='Restarts, by container',
            resource=Resource.WORKLOADS,
            per=container,
            budget=Budget(
                limit=1,
                bound=Bound.AT_MOST,
                stated='no container restarted twice within 2 hours',
                source=_GATE,
                scope='',
            ),
            note=(
                'Any container: its restarts within two hours where it restarted, and one series of 0 beside them '
                'while kube-state-metrics reports a container.'
            ),
        ),
        Reading(
            name='containers_oom_killed',
            window=_FIVE,
            compute=_oom_killed,
            unit='short',
            title='Containers killed for their memory',
            resource=Resource.WORKLOADS,
            per=container,
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='none killed for exceeding its memory limit',
                source=_GATE,
                scope='',
                over=Over.WHOLE,
            ),
            note=(
                'Any container, for a kill by its limit or by its node: 1 for a container whose last termination '
                'inside the five minutes was an OOM kill, and one series of 0 beside them while kube-state-metrics '
                'reports a container.'
            ),
        ),
        Reading(
            # Ten minutes is a Deployment's default progress deadline,
            # `progressDeadlineSeconds` at 600 (the `apps/v1` API reference,
            # `DeploymentSpec`), past which its controller reports a rollout
            # that has made no progress as failed. A StatefulSet and a
            # DaemonSet have none, and their rolling updates wait on each pod
            # as a Deployment's waits on each new replica.
            name='workloads_short',
            window=_TEN,
            compute=_short,
            unit='short',
            title='Workloads short of their ready replicas',
            resource=Resource.WORKLOADS,
            per=('namespace', *(kind for kind, _, _ in _REPLICAS)),
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='no Deployment, StatefulSet or DaemonSet short of its ready replicas for 10 minutes',
                source=_GATE,
                scope='',
            ),
            note=(
                'Deployments, StatefulSets and DaemonSets: 1 for a workload short of its ready replicas at every '
                'sample of ten minutes, and one series of 0 beside them while kube-state-metrics reports a Deployment.'
            ),
        ),
        Reading(
            name='gate_check_errors',
            window=_FIVE,
            compute=_gate_errors,
            unit='short',
            title="Errors of the gate's ExternalAuth check",
            resource=Resource.WORKLOADS,
            per=(),
            # A spell of errors up to 5 minutes long, `lasting` less the
            # window: the portal's rollout is `Recreate`, its one server down
            # while its successor's startup probe waits at most a minute.
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated="no error of the gate's ExternalAuth check",
                source=_GATE,
                scope='',
                glitch=Glitch(
                    lasting=_TEN,
                    apart=_GLITCHES_APART,
                    stated='for at most 10 minutes at a stretch and at most once in any 2 hours',
                ),
            ),
            note="Every Envoy's count of the checks whose call to the portal failed, summed.",
        ),
    )


# -- The API server -------------------------------------------------------------------


def _api_server() -> tuple[Reading, ...]:
    return (
        Reading(
            # A watch or a connection lasts as long as its client holds it,
            # so its duration says nothing of the server's.
            name='apiserver_request_p99',
            window=_FIVE,
            compute=lambda window: _quantile(
                'apiserver_request_duration_seconds', 'verb', window, 'verb!~"WATCH|CONNECT"', job=APISERVER_JOB
            ),
            unit='s',
            title='Request duration, p99, by verb',
            resource=Resource.API_SERVER,
            per=('verb',),
            inputs_kept=False,
        ),
    )


#: Every reading, by resource in the dashboard's order.
READINGS: Sequence[Reading] = (
    *_etcd(),
    *_cpu(),
    *_memory(),
    *_disk(),
    *_network(),
    *_load_classes(),
    *_workloads(),
    *_api_server(),
)
