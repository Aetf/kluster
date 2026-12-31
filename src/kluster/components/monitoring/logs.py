"""The log store and its agents: one VictoriaLogs, a `VLSingle`, keeping for a month each line an agent on every node sends it.

**What it holds to** is the requirement of declarative/cluster-infra.md §1
item 6: a line a container writes to its output is readable for 31 days
after it is written, whatever became of its pod or its run, from one place
and by time span. It holds each node's kernel log beside them, for as long.
Both pieces are resources of the operator the stack chart installs.

**The store** is a free pod on a claim of `local`, of `SIZE_GIB`: the claim
binds on the node the store is first placed on and keeps it there, at the
held priority, and the pod writes in the blockio class
`conventions.ETCD_DISK_WRITER`, which caps what it writes to the disk etcd
shares where that node is a control plane (cluster/nodes.md §1.2;
`stores.store_pod`). It keeps each line for `RETENTION`, the recent metrics
store's retention, so a line is readable for as long as the full-resolution
series beside it are.

**Retention is two bounds**, the period and the disk the store may take,
`max_disk_bytes`. The claim is a volume of exactly its size
(cluster/storage.md §3.4), which keeps the store out of every other claim's
room, and the disk bound decides what the store does as that volume fills:
past it VictoriaLogs drops its oldest per-day partition and goes on taking
lines. A full volume would stop it instead: with less than 10 MB free it
takes no line until there is room again (`-storage.minFreeDiskSpaceBytes`,
`app/vlstorage/main.go` L57-58 at VictoriaLogs v1.55.0), so it would keep the
old lines and refuse the new. The bound is derived from the claim's size,
leaving free the share of it that VictoriaLogs asks for to merge its parts in
(`FREE_SHARE`), so the two cannot part. VictoriaLogs keeps its two newest
days whatever they take (`docs/victorialogs/README.md` L187-189 at v1.55.0),
so the disk bound holds only while two days' lines fit in it, and the free
share is what takes a burst past it.

**Its caches are a bound of their own**, `memory.LOG_STORE_CACHES`, which
the store is given as `-memory.allowedBytes` rather than left to take its
default share of the container's memory limit, so that the limit's room
above them is what a burst of lines has: the agents' backlog at their first
start on a node, or what they buffered while the store was away. Its row
says how the two figures were read (`memory.LOG_STORE`).

**Who reaches its port** is a policy of its own (`policy_spec`): the scraper,
the namespace's log agents and every other node, which is how an API server on
another node arrives with a request of someone at the workstation, through its
service proxy; and the pods the component names as its readers, to the paths
that read alone (`READING_PATHS`). Every other pod is refused, the other pods
of the monitoring namespace among them. The store's own node is the one peer no
policy decides: Cilium admits it whatever the policies say
(`kluster.lib.k8s.application_namespace`), which is how the kubelet's probes,
and an API server on that node, arrive.

**A reader reads and does nothing else.** The store's port takes lines under
any pod's name (`/insert/`) and has endpoints that manage it (`/internal/`),
which detach a day's partition among other things and which this store sets no
key on. Grafana passes on what its people ask it for, by rules of its own and
its plugin's, and the policy is what holds whatever they let through. So a
reader's request is read by the Envoy of the store's node, which answers `403`
for any path outside `READING_PATHS`, while the scraper's, the agents' and the
nodes' requests go to the store as they are: Cilium redirects by peer
(`makeMapStateEntry`, `pkg/policy/l4.go` L672-701 at v1.20.4). So while that
Envoy is away, or cannot read Cilium's maps, the readers get no answer, and
the others notice nothing (operations.md §12.5). Nothing under
those paths writes or deletes (`selectHandler`, `app/vlselect/main.go`
L189-277 at VictoriaLogs v1.56.0), and a query cannot either, since the
language it is written in only reads. Deleting is an endpoint of its own,
`/delete/`, which the store refuses to everybody unless it is started with
`-delete.enable`, which this one is not.

**What a query costs is bounded at the store**, at VictoriaLogs' own defaults
and by the container's limits, whoever asks. The store sees one CPU
(`memory.LOG_STORE_CACHES`), so it runs two queries at once
(`-search.maxConcurrentRequests`), a third waits up to 10 seconds for its turn,
and each ends after 30 (`-search.maxQueryDuration`); their state in memory is
half the bound on the caches (`memory.LOG_STORE_CACHES`), past which a query is
refused. Those times are each try's for a reader the policy holds to
`READING_PATHS`: Envoy sends a request that was answered `5xx` up to three
times more (`http-retry-count`, `pkg/envoy/model.go` L1048-1052 at v1.20.4),
and a query past its time is answered so. Together they take no more than the
container's half a core, on whichever node the store stands. Lines followed as
they arrive (`/select/logsql/tail`) count as no query and share that CPU. The
store ends them with their reader alone, and Envoy after five minutes with no
line and after an hour in any case (`http-stream-idle-timeout` and
`http-request-timeout`, `pkg/envoy/config/config.go` L115-120 there). A query that reads much from the disk reads it uncapped, since
the pod's blockio class caps writes alone. While queries take the CPU, the
store takes the agents' lines more slowly, which they buffer.

**An API server arrives as its node**, `REMOTE_NODE_ENTITY`, and not as the
`kube-apiserver` identity. Under the cluster's tunnel routing
(`components.cilium`) its request to a pod leaves its control plane from the
node's address in the pod range, which Cilium identifies as its node, while
the `kube-apiserver` identity is given only to the addresses that back the
`default/kubernetes` Service, the control planes' addresses in the cloud
network
([`apiserver_watcher.go` L36-76](https://github.com/cilium/cilium/blob/v1.20.4/pkg/ipcache/cell/apiserver_watcher.go#L36-L76)).
So every process in another node's host network namespace reaches the port,
which is accepted under threat-model.md §4 on its second clause: such a
process already holds its node. Nothing narrower exists without a change to Cilium's configuration: a rule
that selects one node by its labels needs `enable-node-selector-labels`, and
one that selects it by its address needs `policy-cidr-match-mode`, and the
cilium component leaves both at their defaults, off
([`layer3.rst` L354-357 and L466-468](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/security/policy/layer3.rst#L354-L357)).

**Its scrape** is the one the operator declares for a `VLSingle`, at the
store's Service, under a stated job (`LOG_STORE_JOB`), and it keeps the
store's counters of the lines it was sent and dropped alone
(`STORE_DROPPED`), the series `LogsDropped` reads (`rules`).

**It is backed up nowhere.** What it holds is a diagnostic's keep. A lost
node's claim of `local` is deleted with its `Node` (cluster/storage.md §3.4),
the operator makes it again, and the store starts empty where it is next
placed, with nothing done by hand (operations.md §15.2). Each node that stands
still holds the files its kubelet keeps of its pods. **The claim is the
`VLSingle`'s**: the operator makes it with the object as its owner
(`factory/vlsingle/vlsingle.go` L49-58 of `internal/controller/operator/` at
operator v0.74.0). Of one that exists it changes the size alone, upward
(`modifyPVC`, `factory/reconcile/statefulset_pvc_expand.go` there), so a class
or a smaller size declared here reaches the store once its claim is deleted.
The operator takes the owner reference off the claim when the object is
deleted, unless the object sets `removePvcAfterDelete`, which this one does not
(`factory/finalize/vlsingle.go` L42-43 at operator v0.76.0). So the claim, its
volume and every line the store holds outlive the object, and an object made
again under its name takes them up.

**The agents** are one `VLAgent` with its Kubernetes collector, which the
operator runs as a DaemonSet (`agent_spec`): on each node a `vlagent` reads
the file the kubelet writes of each run of each container of each pod the
node runs, init containers' among them, and sends every line that holds text
to the store, at the time the runtime stamped on it, or at a JSON line's own
time field where one parses. It learns of each run from the API server, and its
release is a pin of its own beside the store's. Beside the containers it reads
the node's kernel log (below).

-   **Its position and its buffer are on the node's disk**, in the host
    directory the operator gives a collector, `/var/lib/vlagent-data`
    (`vlagent.go` L35-36 and L369-382 of
    `internal/controller/operator/factory/vlagent/` at operator v0.74.0),
    so both outlive the agent's pod. The position is a file of what each
    container's file has been read to, and another of the kernel log's, each
    saved once a minute and at a graceful stop
    (`app/vlagent/tail/checkpoints_db.go` L142-161 at VictoriaLogs
    v1.55.0), so a restarted agent goes on from there, and one that was
    killed sends the lines since its last save again; the buffer holds what
    the store has not taken, bounded at `BUFFER_GIB`
    (`remoteWrite.maxDiskUsagePerURL`), past which the agent drops its oldest
    lines (`docs/victorialogs/vlagent.md` L67-74 at VictoriaLogs v1.55.0).
    Nothing deletes the directory but the loss of its node's disk.
-   **What it reads**: the operator mounts the host's `/var/log` and
    `/var/lib` read-only beside that directory (`vlagent.go` L337-365
    there), and the image's Dockerfile names no user, so the agent runs as
    root, which the files of every pod are readable by,
    and the pods' mounted Secrets with them
    (`app/vlagent/multiarch/Dockerfile` at VictoriaLogs v1.55.0). That is
    the monitoring namespace's `privileged` level, which the node
    exporter's host paths already need, and it is accepted under
    threat-model.md §4 on its second clause: the actor is a poisoned
    release (§2.5), and the operator from the same publisher already holds
    every Secret of the cluster through its `ClusterRole`.
-   **It reads the node's kernel log by its file collector**
    (`-fileCollector.glob`), from `KERNEL_LOG`, in the host's `/var/log` it
    has mounted for the containers' files. Talos writes the file within 15 s
    of a line and at 5 MiB renames it to `kernel.log.1` and starts another
    (`internal/app/machined/pkg/controllers/runtime/internal/logfile/logfile.go`
    L36-75 at Talos v1.13.14), which the agent follows as it follows the
    kubelet's rotation, by the same reader (`app/vlagent/tail/`). A line
    carries `file` and `node`, the two fields of its stream, and none of a
    pod's. **Its time is the moment the agent read it**, since the collector
    takes a time from a JSON line's fields alone
    (`app/vlagent/filecollector/processor.go` L111-115 at VictoriaLogs
    v1.56.0); the kernel's own is in the text. So an agent that holds no
    position in the file, as at its first start on a node, stamps the whole
    of it with the present. **A start that cannot reach the API server sends
    lines again**: the file is read from before the Kubernetes collector
    asks that server for its node, and the agent exits where it gets no
    answer, saving no position (`app/vlagent/main.go` L58-59 and
    `app/vlagent/kubernetescollector/kubernetes.go` L51-54 at v1.56.0), so
    each try sends every line since the last save. operations.md §8.7 is how
    the log is read.
-   **It takes no lines but its collectors'**: `-insert.disable` turns off
    the ingestion handlers the agent otherwise serves on its port, which
    would relay into the store whatever any pod that reaches the port
    pushes, under any pod's name. The collectors hand their rows to the
    agent's remote write directly, not through those handlers
    (`app/vlagent/kubernetescollector/collector.go` L199 and
    `app/vlinsert/main.go` L25 at VictoriaLogs v1.55.0,
    `app/vlagent/filecollector/processor.go` L125 at v1.56.0), and the
    port still serves the agent's health and metrics.
-   **It writes to the node's system disk**, so its pod runs in the blockio
    class `conventions.ETCD_DISK_WRITER`, as a pod that writes to a claim
    on its node's shared disk does (cluster/nodes.md §1.2 rule 5), and at the
    class per-node agents run at (`conventions.NODE_AGENT_PRIORITY_CLASS`),
    since its DaemonSet keeps it on the node it serves.
-   **It reaches the store as its own pod**: the store's policy admits the
    namespace's pods carrying `AGENT_LABELS`, and an agent on another node
    arrives with its identity, which Cilium carries in the tunnel's header
    under the cluster's tunnel routing
    ([`routing.rst` L63-67](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/network/concepts/routing.rst#L63-L67)).
-   **Its scrape** is the pod scrape the operator declares for a `VLAgent`,
    under a stated job (`LOG_AGENT_JOB`), each series labeled with the node
    its agent runs on, keeping the agent's counters of the lines it read and
    dropped alone (`AGENT_DROPPED`), the series `LogsDropped` reads.

**While the store is away**, through an uplink loss or a restart of the
store, the agents on the far side keep what they read in their buffers and
deliver it when the store answers again, each line at its time, which the
store takes out of order. So a loss shorter than the buffer's bound leaves
no gap in what the agents read; a longer one drops the oldest lines, which
`LogsDropped` reports.

**The counters cover a line an agent or the store held and then dropped**
under a rule that counts it, each named beside its constant (`AGENT_DROPPED`,
`STORE_DROPPED`). They do not move for the rest, so `LogsDropped` reading
zero does not show a span whole. operations.md §8.7 holds the cases; their
classes, with their source at VictoriaLogs v1.55.0:

-   a line no agent read: of a run the API server no longer names when the
    agent looks (`app/vlagent/kubernetescollector/collector.go` L83-92 and
    L201-237), or of a file rotated past the agent while it was stopped
    (`app/vlagent/tail/tailer.go` L95-164 and L288);
-   a line lost with the memory of a process that was killed: an agent's
    between its read and its buffer or the store's answer
    (`app/vlagent/remotewrite/client.go` L234-277), and the store's up to its
    next write to disk (`-inmemoryDataFlushInterval`,
    `app/vlstorage/main.go` L49-52);
-   a line ignored with a warning alone, for its fields
    (`lib/logstorage/log_rows.go` L428-451 and `lib/logstorage/block.go`
    L254-265).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from fractions import Fraction
from types import MappingProxyType

import pulumi_crds as crds

from kluster import conventions
from kluster.components.monitoring import memory, stores
from kluster.lib.k8s import REMOTE_NODE_ENTITY
from kluster.lib.monitoring.jobs import LOG_AGENT_JOB, LOG_STORE_JOB
from kluster.lib.versions import ImagePin

__all__ = (
    'AGENT_DROPPED',
    'AGENT_LABELS',
    'BUFFER_DROPPED',
    'BUFFER_GIB',
    'FREE_SHARE',
    'KERNEL_LOG',
    'NAME',
    'PORT',
    'READING_PATHS',
    'REFUSED',
    'RETENTION',
    'ROWS_DROPPED',
    'SIZE_GIB',
    'STORE_DROPPED',
    'STORE_LABELS',
    'TOO_LONG_LINES',
    'URL',
    'WORKLOAD',
    'agent_spec',
    'max_disk_bytes',
    'policy_spec',
    'store_spec',
)

#: The name of the store's `VLSingle` object.
NAME = 'logs'

#: The name the operator gives the store's Deployment, Service and claim: its
#: `PrefixedName` (`api/operator/v1/vlsingle_types.go` L282-287 at operator
#: v0.74.0).
WORKLOAD = f'vlsingle-{NAME}'

#: The port the store serves its API, its queries, its ingestion and its own
#: metrics at: VictoriaLogs' default, stated so that the policy and the store
#: read one spelling of it.
PORT = 9428

#: Where the store answers, inside the cluster: its Service, at its port.
URL = f'http://{WORKLOAD}.{conventions.MONITORING_NAMESPACE}.svc:{PORT}'

#: The paths the store answers its readers at, as a policy writes them: an
#: expression the whole of a request's path matches, its query string with it.
#: Everything VictoriaLogs serves under `/select/` reads.
READING_PATHS = '/select/.*'

#: How long the store keeps a line: the recent metrics store's retention.
RETENTION = stores.RECENT_RETENTION

#: The store's claim, in GiB: its reservation in its node's pool and the size
#: of its volume (cluster/storage.md §2). On 2026-12-20 the store held 41 MB
#: after its first 8 days, its index counted, so about 5 MB a day and 160 MB at
#: its full `RETENTION`. `max_disk_bytes` leaves it about ten times that, the
#: room for what the workloads to come write. Its two newest days, which it
#: never drops, stay within that bound up to some 160 times today's rate. An
#: outage asks for no more, however much the agents buffered through it: what
#: they then deliver is lines of the same 31 days, and the store refuses any
#: older.
#:
#: A store at `max_disk_bytes` has about 83 % of the volume in use, an estimate
#: that counts what the filesystem keeps for itself, which is under the 85 % at
#: which `ClaimFilling` is raised. So growth never raises it: the store drops
#: days younger than `RETENTION` and nothing says so but its oldest line
#: (operations.md §8.7). Raised for this claim, it says that the two newest
#: days have outgrown the bound (operations.md §12.4).
SIZE_GIB = 2

#: The share of its disk VictoriaLogs asks to find free, below which ingestion
#: and queries slow down (`docs/victorialogs/README.md` L318-319 at
#: VictoriaLogs v1.55.0, "Capacity planning").
FREE_SHARE = Fraction(1, 5)

#: The labels the operator puts on the store's pods (`SelectorLabels`,
#: `api/operator/v1/vlsingle_types.go` L249-256 at operator v0.74.0), by which
#: the policy selects them: the kind's and the object's.
STORE_LABELS = MappingProxyType({'app.kubernetes.io/name': 'vlsingle', 'app.kubernetes.io/instance': NAME})

#: The label the operator puts on the pods of every `VLAgent`
#: (`SelectorLabels`, `api/operator/v1/vlagent_types.go` L404-411 at operator
#: v0.74.0), by which the policy admits the agents of the store's namespace.
AGENT_LABELS = MappingProxyType({'app.kubernetes.io/name': 'vlagent'})

#: The name of the port the operator gives the store's container and Service,
#: and the agent's container, which each scrape reads (`vlsingle.go` L227 of
#: `internal/controller/operator/factory/vlsingle/`, and `vlagent.go` L400 of
#: `factory/vlagent/` there, at operator v0.74.0).
_PORT_NAME = 'http'

#: The disk each agent's buffer may take on its node, in GiB, past which it
#: drops its oldest lines: some 57 days of the worker's output at the 18 MiB a
#: day its containers write, and written only while the store is away.
BUFFER_GIB = 1

#: The file Talos writes a node's kernel log to (`KmsgLogStorageController`,
#: under `constants.LogMountPoint`, at Talos v1.13.14), and the value of the
#: `file` field each line of it carries in the store.
KERNEL_LOG = '/var/log/kernel.log'

#: The counters of lines an agent or the store held and dropped, each a series
#: `LogsDropped` reads (`rules`). VictoriaLogs registers each at its start, so
#: each exists from then and reads zero until it counts.
#:
#: Rows read or received and not kept, by `reason`: a line past the fields a
#: row may carry, stamped outside the store's retention, or that is no line
#: of the container runtime's format (`app/vlagent/kubernetescollector/processor.go`
#: L716-717, `app/vlagent/tail/tailer.go` L410, `app/vlinsert/insertutil/common_params.go`
#: L374-375 and `app/vlstorage/main.go` L762-763 at VictoriaLogs v1.55.0). The
#: `debug` reason counts rows a request asked to have parsed and not stored.
ROWS_DROPPED = 'vl_rows_dropped_total'
#: Lines past the length a line may have, skipped whole
#: (`app/vlagent/kubernetescollector/processor.go` L715 and
#: `app/vlinsert/insertutil/line_reader.go` L127 there).
TOO_LONG_LINES = 'vl_too_long_lines_skipped_total'
#: Bytes an agent dropped from its buffer at its bound
#: (`lib/persistentqueue/persistentqueue.go` L160 at VictoriaMetrics v1.156.0,
#: which VictoriaLogs v1.55.0 builds on).
BUFFER_DROPPED = 'vm_persistentqueue_bytes_dropped_total'
#: Blocks of lines the store refused and the agent dropped rather than sent
#: again (`app/vlagent/remotewrite/client.go` L151 at VictoriaLogs v1.55.0).
REFUSED = 'vlagent_remotewrite_packets_dropped_total'

#: The counters the store exports of them, which its scrape keeps alone.
STORE_DROPPED = (ROWS_DROPPED, TOO_LONG_LINES)

#: The counters an agent exports of them, which its scrape keeps alone.
AGENT_DROPPED = (*STORE_DROPPED, BUFFER_DROPPED, REFUSED)


def _kept_alone(metrics: tuple[str, ...]) -> dict[str, object]:
    """A metric relabeling that keeps the series named `metrics` and drops every other the target exports."""
    return {'action': 'keep', 'sourceLabels': ['__name__'], 'regex': '|'.join(metrics)}


def max_disk_bytes() -> int:
    """The disk the store may take, in bytes: its claim, less the share VictoriaLogs asks to find free."""
    return int(SIZE_GIB * 2**30 * (1 - FREE_SHARE))


def store_spec(*, image: ImagePin) -> dict[str, object]:
    """The store's `VLSingle`: its pinned release, its port, its two bounds, its pod, its resources, its claim, its scrape.

    The release is pinned by the component, since the operator otherwise runs
    a `VLSingle` at its own default; a tag carrying the digest is pulled as
    tag and digest, as a `VMSingle`'s is.

    Its caches are bounded below its memory limit, and a bound that leaves
    the limit nothing beside it is refused: VictoriaLogs exits at its start
    under one (`lib/memory/memory.go` L68-71 of VictoriaMetrics v1.156.0,
    which VictoriaLogs v1.55.0 builds on).

    The scrape is the operator's, which merges an endpoint stated here into
    the one it generates for the same port (`build/vmscrape.go` L106-121 of
    `internal/controller/operator/factory/` at operator v0.74.0), and runs
    the endpoint's relabeling after the job it takes from the Service's name
    (`vmscrapes/servicescrape.go` L216-244 there), so the stated job stands.
    """
    caches, limit = memory.LOG_STORE_CACHES, memory.LOG_STORE.resources.memory.limit
    if caches >= limit:
        raise ValueError(
            f"the log store's caches, bounded at {caches} MiB, leave nothing beside them of its {limit} MiB limit"
        )
    return {
        'image': {'repository': image.repository, 'tag': f'{image.tag}@{image.digest}'},
        'port': str(PORT),
        'extraArgs': {'memory.allowedBytes': f'{caches}MiB'},
        'retentionPeriod': conventions.duration(RETENTION),
        'retentionMaxDiskSpaceUsageBytes': str(max_disk_bytes()),
        **stores.store_pod(),
        'resources': memory.LOG_STORE.resources.rendered(),
        # Stated rather than left to the cluster's default class: a claim made
        # before any class is the default would be made with none, and never
        # bind.
        'storage': {
            'storageClassName': conventions.SC_LOCAL,
            'accessModes': ['ReadWriteOnce'],
            'resources': {'requests': {'storage': f'{SIZE_GIB}Gi'}},
        },
        'serviceScrapeSpec': {
            'endpoints': [
                {
                    'port': _PORT_NAME,
                    'relabelConfigs': [{'targetLabel': 'job', 'replacement': LOG_STORE_JOB}],
                    'metricRelabelConfigs': [_kept_alone(STORE_DROPPED)],
                },
            ],
        },
    }


def agent_spec(*, image: ImagePin) -> dict[str, object]:
    """The agents' `VLAgent`: its pinned release, its collector, the store it sends to, its buffer's bound, its pod, its scrape.

    The release is pinned by the component, as the store's is; a tag carrying
    the digest is pulled as tag and digest. The agent's ingestion handlers
    are off (`-insert.disable`), so its port takes no pushed lines (the
    module's docstring). The Kubernetes collector reads the kubelet's
    log directory where the kubelet writes it, so the operator mounts the
    host's paths and its own host directory for the positions and the buffer,
    and the file collector reads the node's kernel log under the same mount
    (the module's docstring). The agent sends to the store's Service at
    `/insert/native`, VictoriaLogs' endpoint for an agent
    (`docs/victorialogs/vlagent.md` L49 at v1.55.0). The operator puts
    `podMetadata`'s annotations on the agent's pod template.

    The scrape is the operator's pod scrape, which replaces the relabeling
    of its endpoint by the one stated here for the same port, and runs it
    after the job it takes from the scrape's own name (`build/vmscrape.go`
    L204-215 and `vmscrapes/podscrape.go` L150-177 of
    `internal/controller/operator/factory/` at operator v0.74.0), so the
    stated job stands.
    """
    return {
        'image': {'repository': image.repository, 'tag': f'{image.tag}@{image.digest}'},
        'k8sCollector': {'enabled': True},
        'extraArgs': {
            # No ingestion surface on the agent's port: the collectors do not
            # pass through these handlers, and any pod could push through them.
            'insert.disable': 'true',
            'fileCollector.glob': KERNEL_LOG,
            # The agent replaces a `%{…}` in its flags by the variable of its
            # environment, at its start (`expandArgs`, VictoriaMetrics'
            # `lib/envflag/envflag.go`).
            'fileCollector.extraFields': json.dumps({'node': '%{NODE_NAME}'}),
            'fileCollector.streamFields': 'file,node',
            # Empty adds no field. The default adds the container's host name,
            # which is the pod's name and no node's.
            'fileCollector.hostnameField': '',
        },
        'extraEnvs': [{'name': 'NODE_NAME', 'valueFrom': {'fieldRef': {'fieldPath': 'spec.nodeName'}}}],
        'remoteWrite': [{'url': f'{URL}/insert/native'}],
        'remoteWriteSettings': {'maxDiskUsagePerURL': f'{BUFFER_GIB}GiB'},
        'priorityClassName': conventions.NODE_AGENT_PRIORITY_CLASS,
        'podMetadata': {'annotations': dict(conventions.ETCD_DISK_WRITER.pod_annotation)},
        'resources': memory.LOG_AGENT.resources.rendered(),
        'serviceScrapeSpec': {
            'endpoints': [
                {
                    'port': _PORT_NAME,
                    'relabelConfigs': [
                        {'sourceLabels': ['__meta_kubernetes_pod_node_name'], 'targetLabel': 'node'},
                        {'targetLabel': 'job', 'replacement': LOG_AGENT_JOB},
                    ],
                    'metricRelabelConfigs': [_kept_alone(AGENT_DROPPED)],
                },
            ],
        },
    }


def _endpoints(
    *peers: conventions.PolicyPeer,
) -> list[crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs]:
    return [crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs(match_labels=it.selector) for it in peers]


def policy_spec(*, readers: Sequence[conventions.PolicyPeer]) -> crds.cilium.v2.CiliumNetworkPolicySpecArgs:
    """The policy on the store's pods: its port, over TCP, to the scraper, the namespace's log agents and every other node, and its reading paths there to `readers`.

    `readers` are pods that query the store, each held to `READING_PATHS` by
    a rule on its requests (the module's docstring). Another node is how an API server
    there arrives with a request made at the workstation, and with it every
    process in that node's host network namespace (the module's docstring says
    why nothing narrower exists). Each policy peer is matched on its label and
    on its namespace, the label Cilium gives every endpoint for it, so a pod of
    another namespace carrying the same label gains nothing. Default-deny on
    ingress is stated, since imposing it is what the policy is for; on egress
    it is left off.
    """
    agents = conventions.PolicyPeer(conventions.MONITORING_NAMESPACE, AGENT_LABELS)
    ports = [crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(port=str(PORT), protocol='TCP')]
    port = [crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(ports=ports)]
    reading = [
        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
            ports=ports,
            rules=crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsRulesArgs(
                http=[crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsRulesHttpArgs(path=READING_PATHS)]
            ),
        )
    ]
    return crds.cilium.v2.CiliumNetworkPolicySpecArgs(
        description='Admit the scraper, the log agents and every other node to the port of the log store, and the readers to its reading paths there.',
        endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(STORE_LABELS)),
        ingress=[
            crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                from_endpoints=_endpoints(conventions.SCRAPER, agents), to_ports=port
            ),
            crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(from_endpoints=_endpoints(*readers), to_ports=reading),
            crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(from_entities=[REMOTE_NODE_ENTITY], to_ports=port),
        ],
        enable_default_deny=crds.cilium.v2.CiliumNetworkPolicySpecEnableDefaultDenyArgs(ingress=True, egress=False),
    )
