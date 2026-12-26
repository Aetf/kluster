"""The scrape jobs: the `job` label each gives its series, which the rules and the readings select a series's source by, the interval every one is scraped at, and how a gap in a job's series is read across.

A selector that names its job reads that job alone, so a reading is never
summed with a same-named series of another exporter -- the API server's and
etcd's `process_*` among them -- and the scrape-target family watches exactly
the jobs a rule names (`components.monitoring.rules.inputs`).

**An alert reads a series of kube-state-metrics over a range, never at an
instant**, so that a gap in it shorter than the range, as each restart of
kube-state-metrics leaves, leaves what the alert reads of it standing: over a
reading's window, or, where a rule reads the series' value at a moment, over
`SERIES_BRIDGE` (`bridged`). `components.monitoring.rules.inputs` refuses an
alert of `ALERT_GROUPS` that reads one at an instant or over a range shorter
than `TARGET_DOWN_PENDING`, through the recording rules it reads too. A
reading no alert reads may read one at an instant: the pods' limits do, so
that a pod counts until its series ends
(`readings`).
"""

from __future__ import annotations

import datetime as dt

from kluster import conventions

__all__ = (
    'APISERVER_JOB',
    'AUTHELIA_JOB',
    'CILIUM_AGENT_JOB',
    'CILIUM_ENVOY_JOB',
    'ETCD_JOB',
    'HATH_JOB',
    'KUBELET_JOB',
    'KUBE_STATE_METRICS_JOB',
    'LOG_AGENT_JOB',
    'LOG_STORE_JOB',
    'NODE_EXPORTER_JOB',
    'SCRAPE_INTERVAL',
    'SERIES_BRIDGE',
    'TARGET_DOWN_PENDING',
    'TOPOLVM_NODE_JOB',
    'bridged',
)

#: How often vmagent scrapes every job, the chart's kubelet scrapes and
#: etcd's included: one interval, so that a rate over a window reads the same
#: number of samples whichever source it is computed from. `perf import`
#: judges where the cluster scraped a node by it.
SCRAPE_INTERVAL = dt.timedelta(seconds=30)

#: The `job` etcd's series carry. Stated, because the operator's default is the
#: scrape object's namespace and name, and the object's name is autonamed.
ETCD_JOB = 'etcd'

#: The `job` of every one of the chart's kubelet scrapes, the kubelet's own
#: metrics and cAdvisor's alike, which the monitoring component's relabeling
#: writes (`components.monitoring.KUBELET_RELABELING`) as the chart's own does.
KUBELET_JOB = 'kubelet'

#: The `job` the Cilium agent's own series carry, which its scrape writes along
#: with each series' node (`components.monitoring.CILIUM_AGENT_ENDPOINT`).
#: Stated, because the operator's default is the scrape object's namespace and
#: name, and the object's name is autonamed.
CILIUM_AGENT_JOB = 'cilium-agent'

#: The `job` the series of Envoy, Cilium's `cilium-envoy` DaemonSet, carry,
#: which its scrape writes (`components.monitoring.CILIUM_SCRAPES`). Stated
#: for the reason the agent's is.
CILIUM_ENVOY_JOB = 'cilium-envoy'

#: The `job` the node exporter's series carry: the chart's scrape of it takes
#: the job from its Service's `jobLabel` label (`values.yaml` L2201 at stack
#: chart 0.91.2), which the chart's values set to this (L2190).
NODE_EXPORTER_JOB = 'node-exporter'

#: The `job` the API server's series carry: the chart's scrape of it takes the
#: job from the `component` label of the `kubernetes` Service it selects by
#: that label's value (`values.yaml` L2298-2304 at 0.91.2).
APISERVER_JOB = 'apiserver'

#: The `job` kube-state-metrics' series carry: the chart's scrape of it takes
#: the job from its Service's `app.kubernetes.io/name` (`jobLabel`,
#: `values.yaml` L2228 at stack chart 0.91.2), which the kube-state-metrics
#: chart sets to its own name (`kube-state-metrics.selectorLabels` at 7.5.3).
#: `components.monitoring.KUBE_STATE_METRICS_ENDPOINT` replaces the scrape's
#: endpoints, relabels no `job`, and leaves the `jobLabel` in place. Its
#: `honorLabels` bears on the series kube-state-metrics publishes, not on
#: `up`, which vmagent writes with the target's own labels
#: (`docs/victoriametrics/vmagent.md`, "Automatically generated metrics", at
#: VictoriaMetrics v1.150.0).
KUBE_STATE_METRICS_JOB = 'kube-state-metrics'

#: The `job` the portal's own series carry, Authelia's, which its scrape
#: writes (`components.apps.authelia.METRICS`, through `scraped`).
AUTHELIA_JOB = 'authelia'

#: The `job` hath's own series carry, its exporter's, which its scrape writes
#: (`components.apps.hath.METRICS`, through `scraped`).
HATH_JOB = 'hath'

#: The `job` the log store's own series carry, which its scrape writes
#: (`components.monitoring.logs`). Stated, because the operator's default is
#: the name of the Service it scrapes (`servicescrape.go` L216-220 of
#: `internal/controller/operator/factory/vmscrapes/` at operator v0.74.0),
#: which it names after the store's object.
LOG_STORE_JOB = 'log-store'

#: The `job` the log agents' own series carry, which their scrape writes
#: (`components.monitoring.logs`). Stated, because the operator's default is
#: the namespace and the name of the pod scrape it declares
#: (`podscrape.go` L150-153 of
#: `internal/controller/operator/factory/vmscrapes/` at operator v0.74.0).
LOG_AGENT_JOB = 'log-agent'

#: The `job` the series of TopoLVM's node pods carry, each node's thin pool
#: among them, which their scrape writes along with each series' node
#: (`components.monitoring.TOPOLVM_NODE_ENDPOINT`). Stated for the reason the
#: Cilium agent's is.
TOPOLVM_NODE_JOB = 'topolvm-node'

#: How long a job reports nothing before the scrape-target family's alert for
#: it fires (`components.monitoring.rules.target_down`): past a single failed
#: scrape and a restart, each a scrape interval or two. A target that leaves
#: service discovery is marked stale, so its job is absent at the next
#: evaluation and the alert fires this long after. A series that ends with no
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

#: How far back a rule reads a series of kube-state-metrics for its value at a
#: moment (`bridged`), so that a gap in it leaves the rule's verdict standing:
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
#: starts at the first failed scrape, a scrape interval after the last sample,
#: but where no cloud node answers: the rules' alerts then resolve unreported,
#: and `CloudNodesUnreachable` fires ten minutes in, or nothing does where the
#: home has no internet (operations.md §6.4);
#: one where vmagent stopped, which writes no marker, is `ScraperDown`'s, about
#: ten minutes after it, and the rules' alerts resolve in between. The window
#: delays nothing the series say, since the value read is the newest one, so a
#: success clears a job's failed alert at the scrape that publishes it; an
#: object deleted for good is read for this long after its last sample, and
#: then not at all. A restart that moves kube-state-metrics to a new pod
#: changes the target's `instance`, so for the window the old series is read
#: beside the new. A rule reads them as one by aggregating or joining on the
#: object's own labels, never on the whole label set, which holds the target's
#: `instance`: a join on it would pair the new pod's series with nothing read
#: before the move. Where the two pods' values differ, the aggregation decides
#: which is read, which delays a change by no more than the window.
SERIES_BRIDGE = TARGET_DOWN_PENDING + SCRAPE_INTERVAL


def bridged(selector: str, offset: dt.timedelta | None = None) -> str:
    """The newest value within `SERIES_BRIDGE` of each series `selector` selects, as of `offset` before the evaluation.

    A series of kube-state-metrics read at a moment is read through this, so
    that a gap in it the bridge spans reads as its last value before the gap.
    """
    shift = '' if offset is None else f' offset {conventions.duration(offset)}'
    return f'last_over_time({selector}[{conventions.duration(SERIES_BRIDGE)}]{shift})'
