"""The readings: what the control planes and the workloads are measured by, each defined once, as data (Aetf/kluster-ops#790 §5).

**A reading is a name, a window, an expression of its window, a unit, and
the budget the canon gives it, where it has one.** The expression is PromQL
over the history store's series (`components.monitoring.stores.HISTORY_CLASS`),
a function of the window it computes over (`Reading.compute`), and
`Reading.expr` is that function at the reading's own window. The history keeps
a reading's inputs rather than its result, so a reading whose definition
changes is computed again, the same way, over every period on record, and two
periods always compare under one definition.

**A budget is a bound of the per-wave gate** (cluster/migration.md §0 rule 6),
with the phrase that states it there. It holds at every point of the reading,
so a single window can breach it (`Budget.breach`). It says how it holds over
a wave's window (`Over`): in `EVERY` window of the reading, or, for an absence
of what the reading counts, over the `WHOLE` of the window; whether it holds
through the window's peaks and planned stops (`Budget.throughout`); and what
glitch past its limit the gate lets pass (`Budget.glitch`): spells of the
reading outside it, each no longer than it allows and none soon after
another, which rule 6 states beside the budget's own phrase.

**A reading with no budget is a diagnostic** (cluster/nodes.md §1): it is
recorded, drawn and printed beside its baseline, it explains a breach of an
objective when one comes, and it stops nothing. etcd's readings but its
quorum, the boot volume's and OCI's, CPU and I/O pressure, the network's, the
portal's and hath's are diagnostics.

Everything else reads this table:

- **the recording rules** (`components.monitoring.rules`): one per reading,
  under `record`, `kluster:<name>:<window>`, which vmalert writes through
  vmagent to both stores, and which the history keeps by its prefix;
- **the SLO alerts** (`components.monitoring.rules`): each compares a
  reading's recorded series with the reading's budget, so an alert's
  threshold is its budget by construction;
- **the dashboard** (`components.monitoring.dashboard`): a row per
  `Resource`, a panel per reading, each drawing `Reading.history_query` over
  the history, so it draws every period the history holds, imported ones
  among them, under one definition;
- **the per-wave gate** of rule 6, which reads the same series over a wave's
  window: each budget by its `Over` and its `glitch`, the reading over a
  whole stretch of the window as `Reading.compute` at the stretch's length,
  and each diagnostic beside its baseline.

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
etcd's from above (nodes.md §1.2 rule 2), which is the side that rule's
figures are read on: every WAL fsync and backend commit is at least one write
of etcd's.

**A pod left unscheduled is read from kube-state-metrics' `PodScheduled`
condition**, whatever holds it there: a node short of CPU or memory, an
affinity, a claim on a node that is down. Neither the scheduler's event nor
its message is kept anywhere, and the condition says only that the pod is
unscheduled, not why, so the cause is read off the pod the reading names.

**The workloads are read across the cluster, from kube-state-metrics and
Envoy**, each over every namespace, the platform's among them: a container's
restarts and its kills for memory, each Deployment, StatefulSet and DaemonSet
short of its ready replicas, and the gate's ExternalAuth check: the errors
each Envoy counts of it, and the 99th percentile of the time to the portal's
answer, read at the check's own clusters (`EXTERNAL_AUTH`), every one
together. Each carries a budget of rule 6's workload item, and
the restarts' binds an application's containers alone (`APPLICATIONS`). A
platform container's restarts are a diagnostic: one that reaches an
objective, as Envoy's does, is read where that objective is read, at the
front door, in the backups' freshness, at the check-in, and a controller that
holds a lease reaches none. Where a
reading counts what is wrong, a series of 0 stands beside it while its
exporter reports, so an exporter gone silent reads as no value rather than
as nothing wrong.

**A series of kube-state-metrics is read over a range**, so a gap in it, as
each restart of kube-state-metrics leaves, leaves the reading standing: over
the reading's window, or, where a reading reads the series' value at a
moment -- a workload or a pod present at the window's start, or the series
of 0 beside a reading -- its last value within `jobs.SERIES_BRIDGE`
(`jobs.bridged`). A move of kube-state-metrics to a new pod puts its series
under a new `instance`, so a reading joins or aggregates them on the
object's own labels and never on the whole label set, which would leave the
new pod's series with nothing to pair with a window back. An alert over a
reading that reads one at an instant is
refused (`components.monitoring.rules.inputs`). The pods' limits are the
exception, and no alert reads them: a pod counts there until its series
ends.

**The front door is read per route, at Envoy**, by the cluster each route
forwards to (`ROUTES`), each reading budgeted by rule 6's routes item: a
route's errors, a `5xx` other than `501`, and the 99th percentile of the time
to its backend's answer, which binds a route of single requests and answers
and leaves out one whose row says it holds a request open (`HELD_OPEN`). The
gate's check is the workloads', so the routes leave its clusters out, and its
latency is the same percentile over them. A cluster is selected by the name
Cilium gives a backend, never by an application's, but for a route held open,
whose cluster is selected by the namespace of its Service, read as its
application's key in `conventions.routes.EXPOSURES`.

**The control plane is read across the cluster, at every moment**, by rule 6's
control-plane item: quorum, from the `etcd_server_has_leader` of the members
that are read (`QUORUM_HELD`), and an API server answering, from the `up`
vmagent writes of each server's scrape, which reads the servers rather than
the balancer, since no store holds the balancer's view. Each budget holds
`throughout`: the control plane's objective holds through a peak and a planned
stop, so neither suspends it.
Both are read by vmagent, which is held at the home site; from there a spell
of the home uplink down reads nothing of the control plane: every server's
`up` is 0, and every member's series is stale, which leaves the quorum no
value. The gate leaves such a spell out of these lines as out of every other.

**The portal is read for what it spends** (`Resource.PORTAL`): the gate's
checks by outcome, the requests to each route, and the passwords the portal
verifies, whose count beside a route's requests says whether the Basic
cache holds. None carries a budget.

**hath is read for its session at the H@H network** (`Resource.HATH`): the
contacts the network answers, the calls to it that failed, and the requests
the client answers, each counted off the client's log by its exporter. None
carries a budget. The exporter's counter has no series until the client writes
a line of it, so a 0 stands beside each reading, and a line the client never
wrote reads as 0. Each reading, its 0 included, stands only where the exporter
answered its scrape at both ends of the window, so no value at all is an
exporter that was not read, which says nothing of the client.

**KubeSpan's paths are read through what crosses them**, since KubeSpan
exports no peer's state as a series: between control planes, each etcd member's connected peers;
from each node to every other, its Cilium agent's health probes of every
node's host. A member that is down, or an agent whose scrape fails or that
publishes no count, reads as its paths down, which errs on the side of a path
lost.

**Where the history does not keep a reading's inputs** (`inputs_kept`), it
keeps its recorded result alone: the API server's latency, whose duration
histogram is the largest family the store holds; each node's paths to every
other, which read the Cilium agent's probe counts and its `up`; and the
routes' and the gate's check's latency, which read Envoy's histogram of every
cluster on every Envoy. A change to such a reading's definition applies from
the change on, and a reading over a stretch, which computes the expression
again, is held off them: none takes a `WHOLE` budget.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from kluster import conventions
from kluster.conventions.routes import EXPOSURES, Answers, Route, unwrapped
from kluster.conventions.schedule import OCI_METRICS_PULL
from kluster.lib.monitoring.jobs import (
    APISERVER_JOB,
    AUTHELIA_JOB,
    CILIUM_AGENT_JOB,
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    HATH_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    NODE_EXPORTER_JOB,
    SCRAPE_INTERVAL,
    bridged,
)

__all__ = (
    'APPLICATIONS',
    'APPLY_SECOND',
    'BOND',
    'BOOT_DEVICE',
    'CLASS_LABEL',
    'CLUSTER_LABEL',
    'CONTROL_PLANE',
    'CONTROL_PLANE_PODS',
    'ENVOY_PODS',
    'ETHERNET',
    'EXTERNAL_AUTH',
    'FORWARDED',
    'HELD_OPEN',
    'KUBESPAN',
    'LEADERS',
    'MEMBERS',
    'MEMBERS_READ',
    'NODE_HEALTH',
    'OCI_WINDOW',
    'PLATFORM_NAMESPACES',
    'POD_CGROUP',
    'QUORUM_HELD',
    'READINGS',
    'RECORD_PREFIX',
    'REPLICAS',
    'ROUTER_TOOK',
    'ROUTES',
    'THIS_CLUSTER',
    'WAL_FSYNC_SECOND',
    'Bound',
    'Budget',
    'Glitch',
    'LoadClass',
    'Over',
    'Reading',
    'Resource',
    'answered',
    'route_cluster',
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
    conventions.CNPG_NAMESPACE,
    conventions.RELOADER_NAMESPACE,
    conventions.RUNNER_CONTROLLER_NAMESPACE,
    conventions.SNAPSHOT_CONTROLLER_NAMESPACE,
    conventions.STATE_UPKEEP_NAMESPACE,
    conventions.TOPOLVM_NAMESPACE,
    conventions.VOLSYNC_NAMESPACE,
    conventions.WORKER_GUA_SYNC_NAMESPACE,
)

#: The applications' namespaces, as a matcher of the `namespace` label: every
#: namespace outside the platform's, where `apps` places each application.
APPLICATIONS = f'namespace!~"{"|".join(PLATFORM_NAMESPACES)}"'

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
    PORTAL = 'portal'
    HATH = 'hath-readings'
    """The group holds the recording rules of hath's readings; the group `hath`, named after its job, holds hath's own alerts."""
    API_SERVER = 'apiserver'


class Bound(StrEnum):
    """Which side of its limit a reading stays on, as the comparison that breaches it."""

    AT_MOST = '>'
    AT_LEAST = '<'


class Over(StrEnum):
    """How a budget holds over a wave's window."""

    EVERY = 'every'
    """Each window of the reading inside it is within the limit: the worst one is judged."""
    WHOLE = 'whole'
    """The reading computed over the whole of each stretch of it is within the
    limit: an absence of what the reading counts, which an absence in every
    window of it is too."""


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
class Budget:
    """A bound the canon gives a reading, which holds at every point of it: its limit, the phrase stating it and where, the series it binds, and how it holds over a wave's window."""

    limit: float
    bound: Bound
    stated: str
    """The canon's own phrase, in the section `source` names, with the window
    it states the limit over where it states one beside the number."""
    source: conventions.alert.Citation
    scope: str = CONTROL_PLANE
    """A matcher selecting the reading's series the limit binds."""
    over: Over = Over.EVERY
    glitch: Glitch | None = None
    """What the per-wave gate lets past the limit; `None` passes nothing. The
    limit stays what a single window breaches (`breach`), which no glitch
    changes."""
    throughout: bool = False
    """Whether it holds through a wave's peaks and planned stops, which suspend
    no objective of the control plane. A spell of the home uplink down is left
    out of it all the same: while the scraper runs at the home site, the store
    holds nothing of the control plane there."""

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
    """The per-wave gate's bound on the reading; `None` makes it a diagnostic."""
    inputs_kept: bool = True
    """Whether the history keeps the series the expression reads."""
    note: str = ''
    """What a reader of the reading's panel needs beside its title: how it is
    biased, where it is."""

    def __post_init__(self) -> None:
        whole = self.budget is not None and self.budget.over is Over.WHOLE
        if not self.inputs_kept and whole:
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


def answered(job: str, before: dt.timedelta | None = None) -> str:
    """1 where a target of `job` answered its scrape, at the evaluation or `before` it, and no value where none did."""
    shift = '' if before is None else f' offset {conventions.duration(before)}'
    return f'max({series("up", job=job)}{shift}) == 1'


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

#: How far apart two spells of one budget on one member start for the second
#: to be a glitch of its own rather than a repeat: wider than the platform's
#: hourly jobs, so a glitch that rides one of them repeats.
_GLITCHES_APART = dt.timedelta(hours=2)

#: Where migration.md states the budgets.
_GATE = conventions.alert.Citation('docs/cluster/migration.md', '0')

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


#: etcd's members, one on each control plane, and how many of them make a
#: quorum: a majority.
MEMBERS = len(conventions.CLOUD_NODES)
_QUORUM = MEMBERS // 2 + 1

#: Whether each member that is read has a leader, once by its node, whatever
#: series it is read under. A member that is down or out of vmagent's sight has
#: no value.
_LED = f'max by (node) ({series("etcd_server_has_leader", job=ETCD_JOB)})'

#: How many of etcd's members are read, and how many of those have a leader, at
#: an instant; where none is read, neither has a value.
MEMBERS_READ = f'count({_LED})'
LEADERS = f'sum({_LED})'

#: 1 where every member of etcd that is read has a leader, or a majority of all
#: of them has one, which reads as a quorum held, and 0 where neither is so, at
#: an instant. A member that is not read says nothing of the quorum, and where
#: none is read there is no value.
#:
#: A member that reads 0 is believed over one that reads 1. A voter whose raft
#: loop runs loses its leader within two election timeouts of losing the
#: majority (`components.talos`, `ETCD_ELECTION_TIMEOUT_MS`): etcd sets raft's
#: `CheckQuorum` (`raftConfig`, `server/etcdserver/bootstrap.go` at etcd
#: v3.6.14), under which a leader that a majority has not answered steps down,
#: and a follower that has not heard its leader stands for election
#: (`stepLeader` and `tickElection`, `raft.go` at raft v3.6.0), and either sets
#: the gauge to 0. A 1 can outlast the quorum in a member whose disk hangs,
#: since the loop that sets the gauge is the one that writes the WAL
#: (`raftNode.start`, `server/etcdserver/raft.go`), and in a learner, which
#: never stands for election (`promotable`). So a 1 settles nothing beside a 0,
#: unless a majority reads it.
QUORUM_HELD = f'{LEADERS} >= bool clamp_max({MEMBERS_READ}, {_QUORUM})'


def _at_every_scrape(expr: str, window: dt.timedelta) -> str:
    """1 where `expr`, which is 1 or 0, was 1 at every scrape interval of the window, and 0 where it was 0 at one.

    A step at which `expr` has no value, as across a gap in the store, is no
    step of the window.
    """
    return f'min_over_time(({expr})[{conventions.duration(window)}:{conventions.duration(SCRAPE_INTERVAL)}])'


def _quorum(window: dt.timedelta) -> str:
    """1 where etcd held its quorum at every scrape interval of the window (`QUORUM_HELD`), and 0 where it did not at one.

    A scrape interval at which no member has a value is none of the window, so
    a window in which every member is silent reads none.
    """
    return _at_every_scrape(QUORUM_HELD, window)


def _largest(gauge: str, window: dt.timedelta) -> str:
    """The largest value of one of etcd's gauges over the window, per member."""
    return f'max by (node) (max_over_time({series(gauge, job=ETCD_JOB)}[{conventions.duration(window)}]))'


def _etcd() -> tuple[Reading, ...]:
    member = ('node',)
    leader_window = dt.timedelta(minutes=15)
    return (
        Reading(
            name='etcd_quorum',
            window=_FIVE,
            compute=_quorum,
            unit='short',
            title='Quorum',
            resource=Resource.ETCD,
            per=(),
            budget=Budget(
                limit=1,
                bound=Bound.AT_LEAST,
                stated="no moment without a quorum of etcd's members that have a leader",
                source=_GATE,
                scope='',
                throughout=True,
            ),
            note=(
                "1 where, at every scrape of the five minutes, every member that is read or a majority of etcd's "
                'members had a leader, and 0 where at one neither did; a member down or unscraped says nothing, and '
                'where none is read, as while the home uplink is down, there is no value.'
            ),
        ),
        Reading(
            name='etcd_wal_fsync_p99',
            window=_FIVE,
            compute=lambda window: _quantile(_WAL_FSYNC, 'node', window, job=ETCD_JOB),
            unit='s',
            title='WAL fsync, p99',
            resource=Resource.ETCD,
            per=member,
        ),
        Reading(
            name='etcd_wal_fsyncs_over_1s',
            window=_FIVE,
            compute=lambda window: _past(_WAL_FSYNC, WAL_FSYNC_SECOND, window),
            unit='short',
            title='WAL fsyncs over 1 s',
            resource=Resource.ETCD,
            per=member,
        ),
        Reading(
            name='etcd_backend_commit_p99',
            window=_FIVE,
            compute=lambda window: _quantile(_BACKEND_COMMIT, 'node', window, job=ETCD_JOB),
            unit='s',
            title='Backend commit, p99',
            resource=Resource.ETCD,
            per=member,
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
        ),
        Reading(
            name='etcd_heartbeat_send_failures',
            window=_FIVE,
            compute=lambda window: _changes('etcd_server_heartbeat_send_failures_total', window, job=ETCD_JOB),
            unit='short',
            title='Heartbeat send failures',
            resource=Resource.ETCD,
            per=member,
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
        Reading(
            name='etcd_store_file',
            window=_FIVE,
            compute=lambda window: _largest('etcd_mvcc_db_total_size_in_bytes', window),
            unit='bytes',
            title='Store, the database file',
            resource=Resource.ETCD,
            per=member,
            note=(
                'The file etcd counts against its quota, the free pages inside it included; a defragmentation alone'
                ' makes it smaller.'
            ),
        ),
        Reading(
            name='etcd_store_in_use',
            window=_FIVE,
            compute=lambda window: _largest('etcd_mvcc_db_total_size_in_use_in_bytes', window),
            unit='bytes',
            title='Store, in use',
            resource=Resource.ETCD,
            per=member,
            note='The file less its free pages, which a compaction frees and later writes use again.',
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

    def pressure(window: dt.timedelta) -> Reading:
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
        pressure(dt.timedelta(minutes=1)),
        pressure(_TEN),
    )


#: The API server's container among `cAdvisor`'s series, one on each control plane.
_APISERVER = ('namespace="kube-system"', 'container="kube-apiserver"')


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
            # The API server's own control group rather than the node's
            # figure, which counts the wait of any container held at its own
            # `memory.high`. The API server has a request and no limit, so its
            # threshold lies near the node's allocatable memory
            # (declarative/physical.md §2).
            name='apiserver_memory_pressure_full',
            window=_FIVE,
            compute=lambda window: _rate(
                'container_pressure_memory_stalled_seconds_total', 'node', window, *_APISERVER, job=KUBELET_JOB
            ),
            unit='percentunit',
            title="Memory pressure (full), the API server's",
            resource=Resource.MEMORY,
            per=node,
            # 0.1 % of 5 minutes is 300 ms of full stall in a window, under
            # the 10 s the holder of a lease keeps trying to renew it
            # (declarative/physical.md §2), so no window inside the limit
            # holds a stall of the API server that alone costs a lease.
            budget=Budget(
                limit=0.001,
                bound=Bound.AT_MOST,
                stated="the API server's memory pressure (full) at most 0.1 % in every 5 minutes",
                source=_GATE,
            ),
            note=(
                "The share of time in which every task of `kube-apiserver`'s container waited for memory. Another "
                "container held at its own memory threshold is not in it. Nor is etcd's, which runs in a control group "
                'of its own.'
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

    def io_pressure(kind: str, metric: str) -> Reading:
        return Reading(
            name=f'node_io_pressure_{kind}',
            window=_TEN,
            compute=lambda window: _rate(metric, 'node', window, job=NODE_EXPORTER_JOB),
            unit='percentunit',
            title=f'I/O pressure ({kind})',
            resource=Resource.DISK,
            per=node,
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
            note="An upper bound: only the WAL's bytes are etcd's here; its backend's, which etcd counts nowhere, are not.",
        ),
        io_pressure('some', 'node_pressure_io_waiting_seconds_total'),
        io_pressure('full', 'node_pressure_io_stalled_seconds_total'),
        Reading(
            name='volume_throttled_ios',
            window=OCI_WINDOW,
            compute=lambda window: _oci('VolumeThrottledIOs', 'sum', window),
            unit='short',
            title='Throttled I/O (OCI)',
            resource=Resource.DISK,
            per=volume,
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
    control_plane = (
        f'sum by (node) ({function}({series(etcd, CONTROL_PLANE, job=ETCD_JOB)}[{conventions.duration(window)}]))'
        f' + sum by (node) ({_pods(metric, function, window, 'namespace="kube-system"', f'pod=~"{CONTROL_PLANE_PODS}"')})'
    )
    envoy = _pods(metric, function, window, f'namespace="{conventions.CILIUM_NAMESPACE}"', f'pod=~"{ENVOY_PODS}"')
    workloads = f'(sum by (node) ({_pods(metric, function, window, APPLICATIONS)} or {envoy}) or 0 * {node})'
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
    limits = series(
        'kube_pod_container_resource_limits',
        f'resource="{resource}"',
        CONTROL_PLANE,
        APPLICATIONS,
        job=KUBE_STATE_METRICS_JOB,
    )
    holding = series('kube_pod_status_phase', 'phase=~"Pending|Running"', job=KUBE_STATE_METRICS_JOB)
    return (
        f'sum by (node) (last_over_time({limits}[{conventions.duration(window)}])'
        f' * on (namespace, pod) group_left () max by (namespace, pod) ({holding} == 1))'
    )


def _unscheduled(window: dt.timedelta) -> str:
    """1 for each pod left unscheduled over the whole window, and one series of 0 while kube-state-metrics reports a pod (`bridged`).

    kube-state-metrics publishes a pod's `PodScheduled` condition as one
    series per status, 1 on the condition's current status and 0 on the
    others (`createPodStatusScheduledFamilyGenerator`, `internal/store/pod.go`,
    and `addConditionMetrics`, `internal/store/utils.go`, at kube-state-metrics
    v2.19.1). A pod counts where its condition was false at every sample of
    the window and it was read at the window's start, so a pod created inside
    the window counts only once a whole window of it has passed. The read at
    the window's start is the last value before a gap in the series, as each
    restart of kube-state-metrics leaves (`bridged`), and it is joined on the
    pod's own `namespace`, `pod` and `uid`, so a move of kube-state-metrics,
    which puts the series under a new `instance`, pairs the new pod's series
    with the old one's read; `uid` keeps a pod created again under its name
    apart from the one before it. The series of 0 is what makes a
    kube-state-metrics gone silent read as no value rather than as no pod left
    unscheduled.
    """
    unscheduled = series('kube_pod_status_scheduled', 'condition="false"', job=KUBE_STATE_METRICS_JOB)
    over = conventions.duration(window)
    return (
        f'(max by (namespace, pod) (min_over_time({unscheduled}[{over}])'
        f' and on (namespace, pod, uid) max by (namespace, pod, uid) ({bridged(unscheduled, window)})) == 1)'
        f' or (0 * count({bridged(unscheduled)}))'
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
    """How many times each container that restarted over the window did: its newest count less its least; and one series of 0 while kube-state-metrics reports a container (`bridged`).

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
        f' or (0 * count({bridged(counts)}))'
    )


def _oom_killed(window: dt.timedelta) -> str:
    """1 for each container killed for its memory within the window, and one series of 0 while kube-state-metrics reports a container (`bridged`).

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
        f') or (0 * count({bridged(restarts)}))'
    )


#: Each kind of workload, by the label kube-state-metrics names one of it
#: under, with the series of the replicas it asks for and of those ready
#: (`docs/metrics/workload/deployment-metrics.md`, `statefulset-metrics.md`
#: and `daemonset-metrics.md` at kube-state-metrics v2.19.1). A DaemonSet asks
#: for a pod on every node it is scheduled to.
REPLICAS: tuple[tuple[str, str, str], ...] = (
    ('deployment', 'kube_deployment_spec_replicas', 'kube_deployment_status_replicas_ready'),
    ('statefulset', 'kube_statefulset_replicas', 'kube_statefulset_status_replicas_ready'),
    ('daemonset', 'kube_daemonset_status_desired_number_scheduled', 'kube_daemonset_status_number_ready'),
)


def _short(window: dt.timedelta) -> str:
    """1 for each workload short of its ready replicas at every sample of the window, and one series of 0 while kube-state-metrics reports a Deployment (`bridged`).

    A workload counts where its ready replicas were under those it asks for at
    each scrape of the window and it was read at the window's start, so one
    created inside the window counts only once a whole window of it has
    passed. A scrape with no sample, as across a restart of
    kube-state-metrics, is no sample of the window, and the read at the
    window's start is its last value before such a gap (`bridged`). A
    workload scaled to zero asks for none, and is never short.
    """
    over = conventions.duration(window)
    step = conventions.duration(SCRAPE_INTERVAL)
    kinds: list[str] = []
    for kind, asked, ready in REPLICAS:
        by = f'namespace, {kind}'
        wanted = series(asked, job=KUBE_STATE_METRICS_JOB)
        held = series(ready, job=KUBE_STATE_METRICS_JOB)
        short = f'max by ({by}) ({wanted}) > bool max by ({by}) ({held})'
        kinds.append(
            f'(min_over_time(({short})[{over}:{step}]) == 1 and on ({by}) max by ({by}) ({bridged(wanted, window)}))'
        )
    deployments = series(REPLICAS[0][1], job=KUBE_STATE_METRICS_JOB)
    return f'{" or ".join(kinds)} or (0 * count({bridged(deployments)}))'


#: The errors Envoy counts of the gate's ExternalAuth check: a check whose
#: call to the portal failed or was answered a `5xx`, under the connection
#: manager's scope, `http.<prefix>.ext_authz.error`
#: (`source/extensions/filters/http/ext_authz/ext_authz.cc` L1100, and
#: `source/extensions/filters/common/ext_authz/ext_authz_http_impl.cc` L404
#: and L425, at Envoy v1.39.5).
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


#: The label Envoy names the cluster a series counts under.
_CLUSTER = 'envoy_cluster_name'

#: Every cluster a Gateway's Envoy forwards to, as Envoy names it: Cilium
#: names a route's backend `<namespace>:<service>:<port>` and an HTTP
#: ExternalAuth backend `http:<namespace>:<service>:<port>`
#: (`operator/pkg/model/translation/envoy_cluster.go` L170-189 at Cilium
#: v1.20.4), and its agent qualifies each with the namespace and name of the
#: Gateway's CiliumEnvoyConfig (`pkg/ciliumenvoyconfig/cec_resource_parser.go`
#: L381), which Cilium names `cilium-gateway-<gateway>` in the Gateway's own
#: namespace. Envoy's Prometheus output writes each `:` as `_`, so the gate's
#: check of `internet-gw` reads as
#: `gateways/cilium-gateway-internet-gw/http_serving-system_authelia_9091`.
_GATEWAYS = f'{_CLUSTER}=~"{conventions.GATEWAY_NAMESPACE}/cilium-gateway-[^/]+/.+"'


def route_cluster(gateway: str, namespace: str, service: str, port: int) -> str:
    """The matcher of the one cluster `gateway`'s Envoy forwards a route's backend to: `port` of `service` in `namespace`, by the name `_GATEWAYS` states.

    The port is the Service's own, the one the route's backend names
    (`operator/pkg/model/translation/envoy_virtual_host.go` L536 and L557 at
    Cilium v1.20.4), not the container's behind it.
    """
    return f'{_CLUSTER}="{conventions.GATEWAY_NAMESPACE}/cilium-gateway-{gateway}/{namespace}_{service}_{port}"'


#: The clusters of the gate's ExternalAuth check, by the prefix Cilium gives
#: an HTTP ExternalAuth backend rather than by the portal's name.
EXTERNAL_AUTH = (_GATEWAYS, f'{_CLUSTER}=~".+/http_.+"')

#: The clusters a Gateway forwards requests to: every one of its clusters but
#: the gate's check, which Envoy asks for itself.
FORWARDED = (_GATEWAYS, f'{_CLUSTER}!~".+/http_.+"')

#: The clusters of the routes: every backend a Gateway forwards to but the
#: gate's check and a Service of the Gateways' own namespace, such as the
#: balancer's node check, which answers for a node rather than for a route's
#: users. A namespace holds no `_`, so the first `_` after the qualifier ends
#: it.
ROUTES = (_GATEWAYS, f'{_CLUSTER}!~".+/(http|{conventions.GATEWAY_NAMESPACE})_.+"')


def _held_open() -> tuple[str, ...]:
    """The applications with a route whose row says it holds a request open (`conventions.routes.Answers`)."""
    return tuple(
        application
        for application, exposure in EXPOSURES.items()
        if any(isinstance(row := unwrapped(it), Route) and row.answers is Answers.HELD_OPEN for it in exposure.routes)
    )


#: The routes' clusters a latency binds: those of every application but one
#: whose route holds a request open, which is held to its errors alone. This is
#: the one selection by an application: such a route's cluster is selected by
#: the namespace of its Service, read as its application's key in
#: `conventions.routes.EXPOSURES` (`conventions.routes.Route.answers`), so the
#: latency leaves out every route into that namespace, whichever Service it
#: forwards to: the census says which route holds a request open and no
#: Service's name, so a namespace is as fine as the two can be held together.
#: A test holds them so over the routes the `apps` and `k8s-base` programs
#: declare.
_HELD = _held_open()
HELD_OPEN = f'{_CLUSTER}!~".+/({"|".join(_HELD)})_.+"' if _HELD else ''

#: Envoy's count of a cluster's requests by the code of the response the client
#: got, one of its dynamic statistics, a series for each code from the first
#: response that carries it; under `_total`, its count of those it sent to an
#: endpoint, which leaves out one it answered for want of an endpoint; and its
#: histogram of their time to the end of the upstream's answer, in milliseconds
#: (`upstream_rq_<*>`, `upstream_rq_total` and `upstream_rq_time`,
#: `configuration/upstream/cluster_manager/cluster_stats` in Envoy's
#: documentation, and `Filter::onUpstreamComplete` in
#: `source/common/router/router.cc`, at v1.39.5).
_REQUESTS = 'envoy_cluster_upstream_rq'
_REQUEST_TIME = 'envoy_cluster_upstream_rq_time'

#: What Envoy counts, on a cluster, of the requests its router takes for it:
#: one sent on a connection to an endpoint, one that waits for a connection,
#: and one with no endpoint to choose (`source/common/conn_pool/conn_pool_base.cc`
#: L276 and L708, and `source/common/upstream/cluster_manager_impl.cc` L2145,
#: at Envoy v1.39.5). A request that waits and is then sent is in two of them.
#: A request that a filter ahead of the router answers is in none.
ROUTER_TOOK = (
    f'{_REQUESTS}_total',
    f'{_REQUESTS}_pending_total',
    'envoy_cluster_upstream_cx_none_healthy',
)

#: A response that is an error: a `5xx` other than `501`, which an
#: application answers to a call it does not implement and which is no
#: failure to serve (declarative/workloads.md §1).
_SERVER_ERROR = ('envoy_response_code=~"5.."', 'envoy_response_code!="501"')


def _route_errors(window: dt.timedelta) -> str:
    """The errors each route's cluster answered over the window, of each Envoy whose count of the cluster's requests was read at the window's start, summed; and a series of 0 for each route Envoy counts requests of.

    The window is held as `_gate_errors` holds a slow counter, since a count
    read again after a gap in Envoy's scrape would read whole as errors within
    the window, as a gap across a loss of the home uplink would. It is held to
    the cluster's count of the requests sent rather than to the code's own series,
    which starts at the first response that carries the code: the one exists
    from the cluster's creation, so a code's first error on an Envoy is read.
    What the hold gives up is a new cluster's errors in its first window, and
    errors inside a gap longer than the window.
    """
    errors = series(_REQUESTS, *ROUTES, *_SERVER_ERROR, job=CILIUM_ENVOY_JOB)
    counted = series(f'{_REQUESTS}_total', *ROUTES, job=CILIUM_ENVOY_JOB)
    over = conventions.duration(window)
    return (
        f'sum by ({_CLUSTER}) (increase({errors}[{over}]) and ignoring (envoy_response_code) ({counted} offset {over}))'
        f' or (0 * sum by ({_CLUSTER}) ({counted}))'
    )


def _latency(window: dt.timedelta, by: str, *matchers: str) -> str:
    """The 99th percentile of the upstream time of the clusters `matchers` select, per `by`, in seconds; 0 where the window holds no request.

    A percentile over a window with no request has no observation to take,
    so where Envoy publishes a cluster's histogram the reading stands at 0
    rather than at no value, which the gate would read as unread. The 0
    stands on the same selection as the percentile, so a matcher that selects
    no cluster reads as no value, never as 0.
    """
    over = conventions.duration(window)
    buckets = series(f'{_REQUEST_TIME}_bucket', *matchers, job=CILIUM_ENVOY_JOB)
    counts = series(f'{_REQUEST_TIME}_count', *matchers, job=CILIUM_ENVOY_JOB)
    grouped = f'sum by ({by}, le)' if by else 'sum by (le)'
    published = f'sum by ({by})' if by else 'sum'
    return (
        f'(histogram_quantile(0.99, {grouped} (rate({buckets}[{over}]))) / 1000 >= 0) or (0 * {published} ({counts}))'
    )


#: The bound a route of single requests and answers is held to, and the gate's
#: check, each stated in its own item of cluster/migration.md §0 rule 6.
_ANSWERED = 'within 1 s at the 99th percentile over every 5 minutes'
_CHECKED = 'within 1 s at the 99th percentile in every 5 minutes'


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
                stated='no container of an application restarted twice within 2 hours',
                source=_GATE,
                scope=APPLICATIONS,
            ),
            note=(
                'Any container: its restarts within two hours where it restarted, and one series of 0 beside them '
                "while kube-state-metrics reports a container. The budget binds an application's containers alone; "
                "a platform container's restarts are a diagnostic."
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
                stated='no container killed for exceeding its memory limit',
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
            per=('namespace', *(kind for kind, _, _ in REPLICAS)),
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
        Reading(
            name='route_errors',
            window=_FIVE,
            compute=_route_errors,
            unit='short',
            title="Errors of each route's backend",
            resource=Resource.WORKLOADS,
            per=(_CLUSTER,),
            # A spell of errors up to 5 minutes long, `lasting` less the
            # window: a rollout that replaces a backend's one pod, as the
            # gate's check's does.
            budget=Budget(
                limit=0,
                bound=Bound.AT_MOST,
                stated='no error of a route',
                source=_GATE,
                scope='',
                glitch=Glitch(
                    lasting=_TEN,
                    apart=_GLITCHES_APART,
                    stated='for at most 10 minutes at a stretch and at most once in any 2 hours',
                ),
            ),
            note=(
                "Each application's route, by the cluster Envoy forwards it to: its responses that are a 5xx other "
                'than 501, summed over every Envoy, and a series of 0 for each route Envoy counts requests of.'
            ),
        ),
        Reading(
            name='route_seconds',
            window=_FIVE,
            compute=lambda window: _latency(window, _CLUSTER, *ROUTES),
            unit='s',
            title="Each route's backend, p99",
            resource=Resource.WORKLOADS,
            per=(_CLUSTER,),
            # A spell of slow answers up to 5 minutes long, `lasting` less the
            # window: a window whose few requests held one slow one.
            budget=Budget(
                limit=1,
                bound=Bound.AT_MOST,
                stated=_ANSWERED,
                source=_GATE,
                scope=HELD_OPEN,
                glitch=Glitch(
                    lasting=_TEN,
                    apart=_GLITCHES_APART,
                    stated='for at most 10 minutes at a stretch and at most once in any 2 hours',
                ),
            ),
            inputs_kept=False,
            note=(
                "Each application's route, by the cluster Envoy forwards it to: the 99th percentile of the time to "
                "the backend's answer, 0 where no request came. The budget binds every route but one that holds a "
                'request open, whose line here is the wait for news.'
            ),
        ),
        Reading(
            name='gate_check_seconds',
            window=_FIVE,
            compute=lambda window: _latency(window, '', *EXTERNAL_AUTH),
            unit='s',
            title="The gate's ExternalAuth check, p99",
            resource=Resource.WORKLOADS,
            per=(),
            # A spell of slow checks up to 5 minutes long, `lasting` less the
            # window: the first checks after the portal's `Recreate` rollout.
            budget=Budget(
                limit=1,
                bound=Bound.AT_MOST,
                stated=_CHECKED,
                source=_GATE,
                scope='',
                glitch=Glitch(
                    lasting=_TEN,
                    apart=_GLITCHES_APART,
                    stated='for at most 10 minutes at a stretch and at most once in any 2 hours',
                ),
            ),
            inputs_kept=False,
            note=(
                "Every Envoy's checks of the gate together: the 99th percentile of the time to the portal's answer, "
                '0 where no check came.'
            ),
        ),
    )


# -- The portal -------------------------------------------------------------------

#: The checks of the gate Envoy counts by their outcome: allowed, and refused,
#: under the connection manager's scope, `http.<prefix>.ext_authz.ok` and
#: `.denied` (`source/extensions/filters/http/ext_authz/ext_authz.cc` L1007 and
#: L1015 at Envoy v1.39.5). A check that failed is `_GATE_ERRORS`.
_GATE_OUTCOMES = (('ok', 'envoy_http_ext_authz_ok'), ('denied', 'envoy_http_ext_authz_denied'))


def _gate_checks(window: dt.timedelta) -> str:
    """The gate's checks per second over the window, by outcome, summed over every Envoy and listener."""
    over = conventions.duration(window)
    return ' or '.join(
        f'label_replace(sum(rate({series(metric, job=CILIUM_ENVOY_JOB)}[{over}])), "outcome", "{outcome}", "", "")'
        for outcome, metric in _GATE_OUTCOMES
    )


def _portal() -> tuple[Reading, ...]:
    return (
        Reading(
            name='gate_checks',
            window=_FIVE,
            compute=_gate_checks,
            unit='reqps',
            title="The gate's checks, by outcome",
            resource=Resource.PORTAL,
            per=('outcome',),
            note="Allowed and refused; a check whose call to the portal failed is the Workloads row's errors.",
        ),
        Reading(
            name='gated_requests',
            window=_FIVE,
            compute=lambda window: _rate(f'{_REQUESTS}_total', _CLUSTER, window, *ROUTES, job=CILIUM_ENVOY_JOB),
            unit='reqps',
            title='Requests to each route, gated or not',
            resource=Resource.PORTAL,
            per=(_CLUSTER,),
            note="Every application's route, by the cluster Envoy forwards it to, the gated ones among them.",
        ),
        Reading(
            # Each is one hash of a password the portal computed: a sign-in,
            # or a Basic check its cache did not hold.
            name='portal_verifications',
            window=_FIVE,
            compute=lambda window: f'60 * {_rate("authelia_authn", "success", window, job=AUTHELIA_JOB)}',
            unit='short',
            title='Password verifications per minute',
            resource=Resource.PORTAL,
            per=('success',),
            note="The portal's first-factor verifications, by success: its sign-ins and the Basic checks its cache missed.",
        ),
    )


# -- hath -----------------------------------------------------------------------------


def _hath_lines(metric: str, by: str, window: dt.timedelta) -> str:
    """The lines of the client's log hath's exporter counted under `metric` over the window, per `by`, and a series of 0; no value where the exporter did not answer its scrape at the window's start or at its end.

    A counter starts at the first line of it the exporter reads, and a start
    of the exporter starts each anew, so one with no series is a line not
    written since. Where `by` is empty the 0 stands only while the counter
    has no value.

    The counters are slow ones, so they are held to the window as
    `_route_errors` holds a route's, to a series read at the window's start
    rather than to their own, which start at the first line: the exporter's
    `up`. A count read again after a gap would otherwise read whole as lines
    of the window. The window's end is held too, since a count falls to 0
    over the window after the last scrape, as a client that lost its session
    does. What the hold gives up is the first window after the exporter is
    back, and each window that starts inside an absence. `increase` gives up
    one thing more: a counter whose first sample is 10 or more, and whose next
    does not move, reads as no growth, so a first block of that many lines is
    not counted.
    """
    read = f'({answered(HATH_JOB)} and {answered(HATH_JOB, window)})'
    return f'({_increase(metric, by, window, job=HATH_JOB)} or (0 * {read})) and on () {read}'


#: What no value of a reading of hath means, which each panel's note ends on.
_HATH_UNREAD = (
    'No value is an exporter that was not read at both ends of the ten minutes, and says nothing of the client.'
)


def _hath() -> tuple[Reading, ...]:
    return (
        Reading(
            name='hath_server_contacts',
            window=_TEN,
            compute=lambda window: _hath_lines('hath_server_contacts_total', '', window),
            unit='short',
            title='Contacts with the H@H network',
            resource=Resource.HATH,
            per=(),
            note=(
                "About 5 is a client online: the network's OK to its regular call, one about every two minutes, or to a "
                'start, counted over ten minutes. A stretch at 0 is a client offline, out of contact with the network. '
                f'{_HATH_UNREAD}'
            ),
        ),
        Reading(
            name='hath_still_alive_failures',
            window=_TEN,
            compute=lambda window: _hath_lines('hath_still_alive_failures_total', 'kind', window),
            unit='short',
            title='Failed calls to the H@H network, by kind',
            resource=Resource.HATH,
            per=('kind',),
            note=(
                "0 is normal: the client's regular calls to the network that failed, counted over ten minutes. "
                '`no_response` is a call the network left unanswered, and `refused` one it answered with a failure '
                'code. One alone passes with the next call; a stretch of about 5 is a client that reaches the network '
                "with none. A kind has a line from its first failure after the exporter's start, and the line with no "
                f'kind is always 0. {_HATH_UNREAD}'
            ),
        ),
        Reading(
            name='hath_requests',
            window=_TEN,
            compute=lambda window: _hath_lines('hath_requests_total', 'kind, code', window),
            unit='short',
            title='Requests hath answered, by kind and code',
            resource=Resource.HATH,
            per=('kind', 'code'),
            note=(
                '`file` with `200` above 0 is normal: the requests the client answered, counted over ten minutes. '
                "`file` is a file asked of the cache, `test` a peer's test of the port, and `servercmd` a command of the "
                'network. `200` is a request served, and `403` one refused, as for a key that is wrong or out of '
                'date. A stretch of every line at 0 beside normal contacts is a client online that nothing reaches. '
                "A kind and code has a line from its first request after the exporter's start, and the line with "
                f'neither is always 0. {_HATH_UNREAD}'
            ),
        ),
    )


# -- The API server -------------------------------------------------------------------


def _answering(window: dt.timedelta) -> str:
    """1 where at least one API server answered its scrape at every scrape interval of the window, and 0 where none did at one."""
    return _at_every_scrape(f'max({series("up", job=APISERVER_JOB)})', window)


def _api_server() -> tuple[Reading, ...]:
    return (
        Reading(
            name='apiserver_answering',
            window=_FIVE,
            compute=_answering,
            unit='short',
            title='An API server answering',
            resource=Resource.API_SERVER,
            per=(),
            budget=Budget(
                limit=1,
                bound=Bound.AT_LEAST,
                stated='no moment without an API server answering its scrape',
                source=_GATE,
                scope='',
                throughout=True,
            ),
            note=(
                '1 where at least one API server answered its scrape at every scrape of the five minutes, and 0 where '
                'none did: the servers, not the balancer, whose view no store holds. A scrape made from the home site '
                'reads every server as unanswered while the home uplink is down.'
            ),
        ),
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
    *_portal(),
    *_hath(),
    *_api_server(),
)
