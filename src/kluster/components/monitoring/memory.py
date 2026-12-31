"""Monitoring's resources: the memory and CPU each container is given.

Every container the component runs for as long as the stack runs, the
charts', the history store's, the log store's, the log agents', the two
of the issue receiver's pod and the backup-sizes reader's, is a row of
`CONTAINERS`: each chart takes its rows' requests and limits from there
(`chart_values`), and the history store, the log store, the log agents, the
issue receiver, the commenter and the reader, which the component declares
itself, each its own (`HISTORY_STORE`, `LOG_STORE`, `LOG_AGENT`,
`ISSUE_RECEIVER`, `ISSUE_COMMENTER`, `BACKUP_SIZES`), the log store with the
bound on its caches beside its row (`LOG_STORE_CACHES`), and the recent
store's row with the bound on a query beside it (`RECENT_QUERY_BOUND`). A
job's container is no row: its resources are declared here beside the rows
(`OCI_PULL`, `STATE_BACKEND_DUMPS`, `STATE_BACKEND_CERTIFICATE`,
`STATE_BACKEND_CHECKPOINT`, `NODE_DISK_CHECK`, `VMBACKUP`, `BUCKET_STEP`,
`SNAPSHOT_STEP`, and `VMRESTORE` for the restore that runs ahead of each
store).
Every container carries a request and a limit of both, since the scheduler
may place most of these pods on a cloud node (workloads.md §1), each built as
`kluster.lib.k8s.Resources` on the basis it rests on. How the figures are
sized, and the memory monitoring is planned to take at the home site, are
nodes.md §4.4.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from kluster.lib.k8s import Cpu, Estimate, Measured, Memory, NodeClass, Resources, Start, Unprobed
from kluster.lib.monitoring.vmsingle import STACK_CHART

__all__ = (
    'BACKUP_SIZES',
    'BUCKET_STEP',
    'CONTAINERS',
    'GRAFANA',
    'GRAFANA_GOGC',
    'HISTORY_STORE',
    'ISSUE_COMMENTER',
    'ISSUE_RECEIVER',
    'LOG_AGENT',
    'LOG_STORE',
    'LOG_STORE_CACHES',
    'METRICS_SERVER_CHART',
    'NODE_DISK_CHECK',
    'OCI_PULL',
    'RECENT_QUERIES_AT_ONCE',
    'RECENT_QUERY_BOUND',
    'RECENT_QUERY_LOGGED',
    'SNAPSHOT_STEP',
    'STATE_BACKEND_CERTIFICATE',
    'STATE_BACKEND_CHECKPOINT',
    'STATE_BACKEND_DUMPS',
    'VMBACKUP',
    'VMRESTORE',
    'Container',
    'chart_values',
    'merged',
)

#: The name of the metrics-server chart the component installs, as its pin
#: names it (`versions.chart`). The stack chart's is `STACK_CHART`.
METRICS_SERVER_CHART = 'metrics-server'

#: Grafana's `GOGC`: the percentage of its live heap its heap grows by before
#: the runtime collects. Grafana idles between the queries of whoever has it
#: open, and the garbage between two collections is memory it holds for
#: nothing; at 50 its heap peaks at one and a half times its live heap rather
#: than twice it, which keeps it near its request.
GRAFANA_GOGC = 50


#: Where and over what the readings below were taken: each container's raw
#: working-set peak, the peak of its five-minute CPU rate, the share of its
#: CFS periods the kernel throttled and its kills for memory, the limits it
#: was read under, with the node classes its pods ran on. A row that several
#: containers share states the highest of their readings.
_READ_IN = "this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`"
_READ_OVER = '2026-11-28 01:15Z to 2026-12-05 01:15Z'

#: The day the standing containers were read again over. A row on it requests
#: what the container ran at then (cluster/nodes.md §4.4): the median of its
#: own memory and its 99th percentile CPU rate, each the highest of its pods
#: and rounded up. Its note states both, and any request that is not one.
_DAY_OVER = '2026-12-24 14:10Z to 2026-12-25 14:10Z'

_JOB_START = Unprobed("a job's container, which no probe watches")

#: Both node classes, which a reading covers where the scheduler placed its pods on each.
_BOTH = (NodeClass.CONTROL_PLANE, NodeClass.WORKER)

#: The basis of a job's container.
_JOB = Estimate(
    'no reading on this cluster has a rate of its CPU, which needs a run that spans two of the 30-second scrapes, '
    'and a scrape catches its memory at one moment of a run at most'
)


@dataclass(frozen=True)
class Container:
    """One container the component runs for as long as the stack does: which chart runs it, where that chart reads its resources.

    `chart` is `None` for a container the component declares itself, whose
    declaration reads its resources at `path`: below an operator object's
    inputs, or below the container's own entry in a workload's pod.
    """

    name: str
    chart: str | None
    path: tuple[str, ...]
    resources: Resources


_GRAFANA_START = (
    'a start of Grafana 13.4.1 with the plugin of the log store, 0.36.1, under podman on the i9 host the worker '
    'runs on, read 2026-12-31 with a database of its own made afresh, its files charged to it, under a memory limit '
    'it did not reach, and timed to its first `/api/health` 200'
)

#: Grafana itself, its Go runtime collecting at `GRAFANA_GOGC`. The chart sets
#: its `GOMEMLIMIT` to nine tenths of the container's limit (`goMemLimit`,
#: grafana chart 15.5.1, `templates/_pod.tpl` L1636-1650), 691 MiB, which is
#: under the 713 MiB from which the kernel all but stops it
#: (declarative/physical.md §2). The runtime counts the memory of its own
#: process alone, and not the plugins' beside it. The readings stay under the
#: threshold. Its CPU comes in bursts of queries while a dashboard is open;
#: between them it idles. A start maps its 480.7 MiB binary and runs the
#: bundled plugins' own processes and that of the log store's plugin
#: (`grafana.plugin_values`), whose pages the kernel charges to it beside its
#: heap.
#:
#: What a query of the log store returns is held whole here, by the plugin's
#: process and by Grafana's. A page asks for 1,000 lines unless its options
#: say otherwise, and for 10,000 at the most (`LOGS_LIMIT_HARD_CAP`,
#: `src/constants.ts` of the plugin at v0.36.1), which is far inside the
#: limit: an answer of 20,000 took the container's own memory to 304 MiB. The
#: plugin's download of a whole answer passes in pieces and is not held. Only
#: a request written by hand asks for more: 100,000 lines, 75 MB, took it to
#: 469 MiB, so several times that is stopped at the limit. That ends the
#: container, which starts again, and nothing but the pages open in it is
#: lost: no alert is evaluated here. The two answers were read on Grafana
#: 13.1.1, whose own memory is about 62 MiB less.
GRAFANA = Container(
    'grafana',
    STACK_CHART,
    ('grafana', 'resources'),
    Resources(
        Memory(
            request=220,
            limit=768,
            reason=(
                f'{_GRAFANA_START}, it peaked at 601 MiB, most of it pages of its binary and of the bundled plugins, where '
                '13.1.1 peaked at 484 MiB beside it. Under the 640Mi limit its running reading was taken under, that is '
                'past the 592 MiB from which the kubelet has the kernel reclaim those pages as they are read. 768Mi '
                'holds the peak with a fifth of it to spare, and puts the threshold at 713 MiB'
            ),
        ),
        Cpu(request=15, limit=750),
        Measured(
            working_set=484.7,
            memory_limit=640,
            cpu=0.0154,
            cpu_limit=750,
            throttled=0,
            kills=0,
            nodes=(NodeClass.WORKER,),
            window=_DAY_OVER,
            source=_READ_IN,
            start=Start(
                memory=601,
                cpu_limit=750,
                seconds=9,
                window=150,
                nodes=(NodeClass.WORKER,),
                source=_GRAFANA_START,
                note=(
                    'under a 750m limit; its liveness probe waits 60 seconds and then allows ten failures ten seconds apart'
                ),
            ),
            note=(
                'the reading is of Grafana 13.1.1, whose own memory had a median of 141.4 MiB, so most of the working set '
                "is page cache. That is without the log store's plugin, whose process adds about 15 MiB of its own while "
                'it idles. Read beside the start, idle and with the plugin, 13.4.1 holds 62 MiB more than 13.1.1 does, so '
                'the request is the sum of the three. Its CPU rate had '
                f'a 99th percentile of 0.0138 cores. Its pod is held to no node class: over {_READ_OVER} it ran on '
                'both under the same CPU limit, and its rate peaked at 0.0537 cores'
            ),
        ),
    ),
)

#: The CPU of each vmsingle, the same process in both stores. The limit leaves
#: a merge or a long query room.
_STORE_CPU = Cpu(request=115, limit=500)

#: The node classes a store's reading covers, and those it does not.
_STORE_NODES = (
    'its claim keeps it to the worker, where it was read. A claim made afresh binds where the store is next '
    'placed, which may be a control plane, where no reading covers its CPU'
)

#: The history store's vmsingle, which the component declares itself: the
#: recent store's process, whose caches are sized from its limit, over the few
#: thousand series it keeps. Its memory request is the process's floor
#: (cluster/nodes.md §4.4), and its limit leaves a query over a long period of
#: the history room: its working set peaked at about half of it. It is given no
#: bound on a query (`RECENT_QUERY_BOUND`): the store refuses the queries under
#: way past a quarter of what it allows its caches, 76.8 MiB at this limit,
#: which fits under its threshold beside that peak.
HISTORY_STORE = Container(
    'vmsingle-history',
    None,
    ('spec', 'resources'),
    Resources(
        Memory(150, 512),
        _STORE_CPU,
        Measured(
            working_set=273.1,
            memory_limit=512,
            cpu=0.0132,
            cpu_limit=500,
            throttled=0.02,
            kills=0,
            nodes=(NodeClass.WORKER,),
            window=_READ_OVER,
            source=_READ_IN,
            start=Start.bounded(
                binary=26.4,
                heap=148.8,
                cpu_limit=500,
                seconds=1,
                nodes=(NodeClass.WORKER,),
                window=600,
                source='the start on the worker at 2026-12-07 05:19Z',
            ),
            note=_STORE_NODES,
        ),
    ),
)

#: The bound on the log store's caches, in MiB, which the store is given as
#: `-memory.allowedBytes` (`logs.store_spec`). Left unset, the bound is 60 %
#: of the container's memory limit (`-memory.allowedPercent`,
#: `lib/memory/memory.go` L14 and L51-63 of VictoriaMetrics v1.156.0, which
#: VictoriaLogs v1.55.0 builds on), so a limit raised to give a burst room
#: would give three fifths of the rise to the caches. Stated, it holds
#: whatever the limit, and the limit's room above it is the burst's.
#:
#: The store sizes several things from it, each a share of it, so their sum
#: may pass it: the in-memory parts of each day's partition it is writing to, a
#: tenth of it for each (`lib/logstorage/datadb.go` L1142-1146 at VictoriaLogs
#: v1.55.0), and the in-memory parts of that partition's own index, a
#: twentieth of it for each (`lib/logstorage/partition.go` L95 there, and
#: `lib/mergeset/table.go` L1070-1074 of VictoriaMetrics v1.156.0), which a
#: backlog reaching back several days fills for each of those days at once;
#: the index's block caches, two fifths of it (`lib/mergeset/part.go` L27, L46
#: and L60 there); and the state its queries may hold at once, half of it
#: (`lib/logstorage/memory_limiter.go` L60-63 at VictoriaLogs v1.55.0).
#:
#: Outside the bound is whatever the store holds of lines that no share of it
#: sizes: lines on their way from a block it has received to a part. Today
#: that is the blocks it is being sent, up to two requests at once for each
#: CPU it sees (`-maxConcurrentInserts`,
#: `lib/writeconcurrencylimiter/concurrencylimiter.go` L20 of VictoriaMetrics
#: v1.156.0), which is its CPU limit rounded down and at least one, whatever
#: the node has (`lib/cgroup/cpu.go` L61-84 there), each an agent's block of
#: up to 8 MiB unpacked (`app/vlagent/remotewrite/pendinglogrows.go` L22 at
#: VictoriaLogs v1.55.0), the rows parsed out of them, and the garbage the Go
#: runtime lets its heap grow by between two collections. Its reading shows
#: that this alone can pass 512 MiB. The limit less the bound also sizes the
#: parts the store expects the page cache to keep (`lib/logstorage/datadb.go`
#: L1172-1183 at VictoriaLogs v1.55.0, and `lib/mergeset/table.go` L61-70 of
#: VictoriaMetrics v1.156.0), cache the kernel reclaims (cluster/nodes.md §4.4).
#:
#: The bound is the one the store's reading was taken under, 60 % of its
#: 512Mi limit then, so the whole of the limit's rise since lies outside it.
LOG_STORE_CACHES = 307

#: The log store's VictoriaLogs, which the component declares itself
#: (`logs`): one process that takes the lines it is sent and answers queries
#: over them by time span. Its caches are bounded at `LOG_STORE_CACHES`.
LOG_STORE = Container(
    'vlsingle-logs',
    None,
    ('spec', 'resources'),
    Resources(
        Memory(
            request=64,
            limit=1024,
            reason=(
                'its reading ran into the 512Mi limit it was taken under: the agents killed it with the backlog they '
                'sent at their first start. It held no line before that backlog, so its caches held nothing, and the '
                'burst alone ran past the whole limit, its height falling between two of the 30-second scrapes; '
                'taking the same backlog again after its restart, it peaked at 341.9 MiB. 1024Mi is twice the limit '
                f'the burst ran past and three times that peak. Its caches are held at {LOG_STORE_CACHES} MiB whatever '
                'the limit, so the room a later burst finds does not shrink as they fill. The request and the limit are '
                'for a control plane as well, where a claim made afresh may bind: what the store holds follows its '
                'lines, the bound on its caches and the one CPU it sees under its CPU limit, the same on every node, '
                'and what a control plane leaves its pods has room for the whole limit beside their requests '
                '(cluster/nodes.md §1.1). No reading covers its arm64 build, nor a store whose writes are capped, as its '
                'blockio class caps them on a control plane and not on the worker. An estimate until a backlog is read '
                'again'
            ),
        ),
        Cpu(request=20, limit=500),
        Measured(
            working_set=341.9,
            memory_limit=512,
            cpu=0.0095,
            cpu_limit=500,
            throttled=0.32,
            kills=1,
            nodes=(NodeClass.WORKER,),
            window='2026-12-12 08:45Z to 2026-12-12 09:15Z',
            source=_READ_IN,
            start=Start.bounded(
                binary=24.0,
                heap=9.8,
                cpu_limit=500,
                seconds=0,
                nodes=(NodeClass.WORKER,),
                window=600,
                source='the start on the worker at 2026-12-12 10:31Z',
            ),
            note=(
                "the window holds the agents' first start, at 08:48Z, and the backlog they sent, the lines the "
                "worker's agent and one control plane's found on their nodes, reaching back to 2026-11-28 on the "
                'worker and to 2026-12-07 on the control plane, about 184 MiB unpacked: the store was killed for '
                'memory at 08:48:38Z, took the backlog again after its restart, its working set peaking at 341.9 MiB, '
                'and ran at 63.1 MiB of anonymous memory at most once it was in, the reading its memory request rests '
                "on. The CPU peak and the throttled share are the pass after the restart alone: the killed container's "
                'series ended with it, so its last seconds are in no rate. Its CPU request is no reading of this '
                "window's, which is under an hour where a request is a day's 99th percentile (cluster/nodes.md §4.4): "
                'the 20m is an estimate, twice the 10m floor a request takes, until a day is read. ' + _STORE_NODES
            ),
        ),
    ),
)

#: Each log agent, the one container of the DaemonSet the operator runs for
#: the component's `VLAgent` (`logs`): one process on every node that reads
#: the files the kubelet writes of every container there and sends their
#: lines on.
LOG_AGENT = Container(
    'vlagent-logs',
    None,
    ('spec', 'resources'),
    Resources(
        Memory(request=48, limit=128),
        Cpu(request=10, limit=200),
        Estimate(
            'a reading on this cluster holds its requests and not its limits, since its start is unread. Over '
            f'{_DAY_OVER} its own memory had a median of 23.4 MiB, and its CPU rate a 99th percentile of 0.0141 cores '
            'on the worker and 0.0028 on a control plane, each the highest of its pods. One figure serves every node, '
            "so the CPU request is the 10m floor a request takes (cluster/nodes.md §4.4): the worker's would take 5m "
            'more from each control plane. The memory request is about twice the median, since what it holds while it '
            'sends a backlog is unread. Its limits leave room for the backlog it reads at its first start on a node '
            'and sends after a time the store was away'
        ),
    ),
)

#: The issue receiver, a container of its Deployment's pod beside the
#: commenter (`issues`): a Go server
#: holding a GitHub client, which answers a post every few minutes, each a
#: search and a write or two at GitHub, and a scrape every 30 seconds.
ISSUE_RECEIVER = Container(
    'issue-receiver',
    None,
    ('resources',),
    Resources(
        Memory(request=32, limit=128),
        Cpu(request=10, limit=100),
        Estimate(
            'no reading on this cluster covers it, since the receiver is new to it. Its figures are those of a '
            "small Go web server and its runtime, with the limit four times the request for the client's buffers "
            'during a burst of posts'
        ),
    ),
)

#: The commenter, the issue receiver's pod's second container (`issues`,
#: `commenter`): the interpreter with PyGithub loaded, serving one post at a
#: time, each a relay and, on a recurrence, a search, two reads and a comment
#: at GitHub.
ISSUE_COMMENTER = Container(
    'commenter',
    None,
    ('resources',),
    Resources(
        Memory(request=56, limit=128),
        Cpu(request=10, limit=200),
        Estimate(
            'no reading on this cluster covers it, since the commenter is new to it. Run in its pinned image '
            'under podman on a workstation, as user 65534 with a read-only root and every capability dropped, '
            'between local stand-ins of the receiver and of GitHub, the latter over TLS with a CA bundle of '
            "the image's certifi and the stand-in's certificate, it held 46.5 MiB resident at start, 52.0 MiB "
            'after its first recurrence, which minted the token, searched, read the issue and its comments and '
            'commented, and 52.1 MiB after 20 more recurrences, each commented. The request is that reading '
            'with a margin, and the limit leaves room for larger answers from GitHub. Its CPU is a '
            "start's imports and a post's handful of requests, with the limit room for the start"
        ),
    ),
)

#: The backup-sizes reader, a Deployment's one container (`backup_sizes`): the
#: interpreter serving a scrape every 30 seconds, each a listing of the VolSync
#: sources, a few dozen objects, and their text turned into series.
BACKUP_SIZES = Container(
    'backup-sizes',
    None,
    ('resources',),
    Resources(
        Memory(request=40, limit=128),
        Cpu(request=10, limit=100),
        Estimate(
            'no reading on this cluster covers it, since the reader is new to it. Its memory is the interpreter in '
            "the same image, about 25 MiB resident as the state backend's certificate check reads it, with room "
            'for a listing of the sources; its CPU is a listing and a parse every 30 seconds, at the 10m floor a '
            'request takes'
        ),
    ),
)

#: The most memory the recent store lends one selector of a query, in MiB,
#: which it is given as `-search.maxMemoryPerQuery`; unset, there is no such
#: bound. A query past it is refused with a 422 whose message names the flag,
#: after the search for its series and before a sample is read.
#:
#: What it bounds is an estimate the store makes: for each series the selector
#: keeps, 1000 bytes and 16 for each point (`evalRollupFuncNoCache`,
#: `app/vmselect/promql/eval.go` L1845-1883 at VictoriaMetrics v1.150.0). An
#: aggregate the store computes as it reads, such as a `sum` over a selector,
#: counts as a thousand series at most for each CPU, so one that groups is
#: refused past 2,034 points a series, which a wide Explore window asks for
#: over a day. A selector takes about a tenth more than its estimate, and each
#: counts alone, so a query of several may take the bound several times over.
#:
#: It is the largest power of two at which two queries of one selector each fit
#: under the store's threshold beside its caches (`_RECENT_STORE`): at 64 MiB
#: they would take about 170 MiB and pass it. Queries of several selectors are
#: not held to that fit. What they take at once stops at the store's own
#: ceiling, a quarter of what it allows its caches, 153.6 MiB at this limit. A
#: rule past the bound is an alert gone silent, so `tests/test_monitoring.py`
#: holds every declared rule under it.
RECENT_QUERY_BOUND = 32

#: How many requests the recent store runs at once, which it is given as
#: `-search.maxConcurrentRequests`: the fit of `RECENT_QUERY_BOUND` counts this
#: many queries. It is what the store takes by itself at its CPU limit, twice
#: the CPUs it sees (`app/victoria-metrics/main.go` L43-49 at v1.150.0), stated
#: so that a raised CPU limit does not raise what its queries take.
RECENT_QUERIES_AT_ONCE = 2

#: The estimate from which the recent store logs a query and counts it in
#: `vm_memory_intensive_queries_total`, in MiB, which it is given as
#: `-search.logQueryMemoryUsage`: a quarter of the bound, so a query in service
#: that grows toward the bound is seen before it is refused.
RECENT_QUERY_LOGGED = RECENT_QUERY_BOUND // 4

#: The recent store's vmsingle, in the stack chart. Its caches, about half of
#: its memory, are each sized as a share of 60 % of its limit (the
#: `-memory.allowedPercent` default) and follow the limit up, so its request
#: holds at this limit alone.
#:
#: The reason its limit is no lower: memory of its own cannot be reclaimed, so
#: past the kubelet's threshold under the limit, 974 MiB, the kernel would all
#: but stop the store for as long as it held it (declarative/physical.md §2),
#: and every alert is evaluated from this store. No bound holds the sum of its
#: caches: the shares sum to over 840 MiB (`vm_cache_size_max_bytes`). So the
#: fit rests on what they are read to hold, which wide queries asked by hand
#: took from 385 to 520 MiB on 2026-12-20. That rise, beside the highest peak
#: of its own memory read, 678 MiB over the 7 days to 2026-12-19 18:00Z
#: under a 768Mi limit, and the 89 MiB that `RECENT_QUERIES_AT_ONCE` queries of
#: one selector at `RECENT_QUERY_BOUND` took of the same release over 61,000
#: synthetic series, come to about 900 MiB.
_RECENT_STORE = Container(
    'vmsingle',
    STACK_CHART,
    ('vmsingle', 'spec', 'resources'),
    Resources(
        Memory(request=528, limit=1024),
        _STORE_CPU,
        Measured(
            working_set=799.8,
            memory_limit=1024,
            cpu=0.0750,
            cpu_limit=500,
            throttled=1.54,
            kills=0,
            nodes=(NodeClass.WORKER,),
            window=_DAY_OVER,
            source=_READ_IN,
            start=Start.bounded(
                binary=26.4,
                heap=511.0,
                cpu_limit=500,
                seconds=1,
                nodes=(NodeClass.WORKER,),
                window=600,
                source='the start on the worker at 2026-12-25 09:17Z',
            ),
            note=(
                'its own memory had a median of 520.8 MiB and a peak of 607.8 MiB. Its CPU request is not this '
                "window's, whose 99th percentile was 0.0606 cores, but the one it shares with the history store. "
                + _STORE_NODES
            ),
        ),
    ),
)

#: The CPU of a job's container that no reading covers: a run spans fewer
#: than two of the 30-second scrapes, which a rate needs. It is the state
#: table's upkeep's, another interpreter calling an API
#: (`components.state_upkeep.CPU`), an estimate.
_JOB_CPU = Cpu(request=50, limit=250)

#: The pull of OCI's volume and VNIC series, a job's one container: the
#: interpreter with the `oci` SDK imported and a request made is about 55 MiB,
#: read in the image, and a run holds one day of one series at a time, which
#: for four volumes is a few MiB of the SDK's objects on a workstation; a
#: VNIC series is one per cloud node, fewer than the volumes.
OCI_PULL = Resources(
    Memory(request=96, limit=256),
    _JOB_CPU,
    Estimate(
        'no run spans two of the 30-second scrapes, so a run lasts under a minute and no five-minute rate of it '
        f'is read, and a scrape catches its working set at one moment of a run: at most 57.7 MiB over {_READ_OVER}. '
        '56 % of its CFS periods were throttled at the 250m limit, which stretches a run that still ends within '
        'a minute, of an hourly run cut off at 25 minutes (`conventions.schedule.OCI_METRICS_PULL`), so the '
        'throttling is no reason for a higher limit'
    ),
)

#: The state backend's dump-age check, a job's one container: rclone's
#: recursive listing of the dump prefix peaks at about 24 MiB of anonymous
#: memory, read in its image against a local S3 server, whether the prefix
#: holds the few dozen names the retention window holds or a thousand. Its
#: resident peak, about 77 MiB with the pages of its binary, sits under the
#: limit. The shell around it, and the listing it writes to a directory in
#: memory, add a few KiB.
STATE_BACKEND_DUMPS = Resources(Memory(request=32, limit=128), _JOB_CPU, _JOB)

#: The state backend's certificate check, a job's one container: the
#: interpreter, about 25 MiB resident, and the `openssl` it waits on beside it,
#: about 11 MiB, read in the image.
STATE_BACKEND_CERTIFICATE = Resources(Memory(request=40, limit=128), _JOB_CPU, _JOB)

#: The state backend's checkpoint reading, a job's one container: the
#: interpreter with the `oci` SDK imported and a request made, about 55 MiB as
#: `OCI_PULL` reads it in the same image, and the checkpoint on `main` parsed,
#: a document of a few hundred KiB. Its own memory is unread: the request is
#: that reading with room for the parse, and the limit `OCI_PULL`'s, an
#: estimate.
STATE_BACKEND_CHECKPOINT = Resources(Memory(request=72, limit=256), _JOB_CPU, _JOB)

#: The nodes' disk check, a job's one container: the interpreter and the
#: standard library's HTTP client, about 26 MiB resident at the end of a run,
#: read in the image. The store holds what it answers to a few lines a node.
NODE_DISK_CHECK = Resources(Memory(request=32, limit=128), _JOB_CPU, _JOB)

#: `vmbackup`, in a store's backup job: it streams the snapshot's parts to the
#: bucket over TLS. The request is VictoriaMetrics' tools' floor and the limit
#: leaves its upload buffers room. Each store's job runs it, and a run spans
#: enough scrapes to be read.
VMBACKUP = Resources(
    Memory(request=64, limit=512),
    Cpu(
        request=15,
        limit=250,
        reason=(
            "a run's busiest five minutes averaged 0.0389 cores, under 12 CPU-seconds, which at the 250m limit take "
            'at most 47 of those 300 seconds, so throttling adds at most that to each five minutes of an hourly run '
            'cut off at 25 minutes (`conventions.schedule.METRICS_BACKUPS`), and is no reason for a higher limit'
        ),
    ),
    Measured(
        working_set=49.9,
        memory_limit=512,
        cpu=0.0389,
        cpu_limit=250,
        throttled=30.30,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window=_READ_OVER,
        source=_READ_IN,
        start=_JOB_START,
        note=(
            "the peaks are the recent store's run's, and the throttled share the history store's, 30.30 % against "
            "the recent's 13.09 %; the history's run peaked at 20.1 MiB and 0.0120 cores. A run mounts its store's "
            'claim, so it runs where the store does: on the worker, where it was read, or on a control plane, where '
            "a claim made afresh may bind and no reading covers its CPU. Its limits are cAdvisor's "
            '`container_spec_memory_limit_bytes` and `container_spec_cpu_quota`, a run living shorter than a '
            'scrape of `kube_pod_container_resource_limits`'
        ),
    ),
)

#: A step in the bucket client's image, busybox's shell and one `rclone` at a
#: time: the check ahead of a store's restore, and the history store's check
#: ahead of its backup and record after it. Each of rclone's calls there, the
#: listing of a backup's prefix, the read of the record and its write, peaks
#: at about 16 to 18 MiB of anonymous memory, read in its image against a
#: local S3 server; its resident peak, about 70 MiB with the pages of its
#: binary, sits under the limit. The shell, `wget` and the few files the step
#: writes to the work volume in memory add under a MiB. Its CPU is unread, a
#: run spanning fewer than two of the 30-second scrapes, which a rate needs:
#: an estimate.
BUCKET_STEP = Resources(Memory(request=24, limit=128), Cpu(request=10, limit=100), _JOB)

#: A step that takes or deletes a store's snapshot, in curl's image: busybox's
#: shell and one `curl`. Its CPU is unread, a run spanning fewer than two of
#: the 30-second scrapes, which a rate needs, and its memory is caught by a
#: scrape at one moment of a run at most: both are a shell's and a client's
#: few MiB with room, estimates.
SNAPSHOT_STEP = Resources(Memory(request=16, limit=64), Cpu(request=10, limit=100), _JOB)

#: `vmrestore`, ahead of each store: it runs before the store, on the node the
#: store is then given. Its memory limit is the lower of the two stores'
#: limits, and its CPU limit theirs, so whatever node can hold either store at
#: its peak can hold it, and it can fail no start the store itself would pass. Its request is `VMBACKUP`'s, the other VictoriaMetrics
#: tool. Unread, estimates.
VMRESTORE = Resources(
    Memory(
        request=64,
        limit=min(store.resources.memory.limit for store in (_RECENT_STORE, HISTORY_STORE)),
    ),
    Cpu(request=25, limit=_STORE_CPU.limit),
    _JOB,
)

_METRICS_SERVER_START = (
    'a start of metrics-server v0.9.0 under podman on the i9 host the worker runs on, read 2026-12-13 with its '
    "binary's pages out of the page cache and timed to its first `/livez` 200 against a local API server holding "
    'four nodes and 130 pods'
)

_RELOADER_START = (
    'starts of config-reloader v0.74.0 under podman on the i9 host the worker runs on, read 2026-12-13 watching a '
    "directory, as vmalert's reloader does, its binary charged to it, each timed to its first `/health` 200"
)

#: Every container the component runs for as long as the stack runs. The
#: node exporter runs on every node, and its row is each copy's. The stack's
#: operator also runs an init container beside each config reloader, from the
#: reloader's resources, which counts toward its pod only while it runs.
#: Every config reloader takes the same resources. Its start faults in the
#: pages of its 39.4 MiB binary, and it must answer `/health` before its
#: liveness probe kills it: three failures ten seconds apart with no initial
#: delay, which leave a start 20 seconds.
_RELOADER = Resources(
    Memory(
        12,
        64,
        reason=(
            f'in {_RELOADER_START}, it peaked at 38.7 to 39.6 MiB with no limit. Under the 32Mi limit its running '
            'reading was taken under, it ran into that limit on every start and read 2,236 to 10,213 pages of its '
            'binary back, though it answered within 2.7 seconds at 50m. A reloader that reads its configuration '
            "from a Secret holds the API's client beside it, which shows in its heap, 1.4 MiB over vmalert's "
            "reloader's. 64Mi holds the binary and the highest of the three heaps with over a third to spare"
        ),
    ),
    Cpu(request=10, limit=50),
    Measured(
        working_set=13.9,
        memory_limit=32,
        cpu=0.0007,
        cpu_limit=50,
        throttled=1.54,
        kills=0,
        nodes=_BOTH,
        window=_READ_OVER,
        source=_READ_IN,
        start=Start(
            memory=46.7,
            cpu_limit=50,
            seconds=1.3,
            nodes=(NodeClass.WORKER,),
            window=20,
            source=_RELOADER_START,
            note=(
                'its memory is bounded as `Start.bounded` bounds it: the 39.4 MiB of its binary beside 7.3 MiB, '
                "the highest peak of the three reloaders' heaps over their starts on the worker. It answered in 0.3 "
                'to 1.3 seconds under a 64Mi and a 50m limit'
            ),
        ),
        note=(
            "the highest of the three reloaders' readings: the working set and the throttled share alertmanager's, "
            "the CPU peak each one's. vmagent's and vmalert's ran on both classes, alertmanager's on the worker"
        ),
    ),
)

CONTAINERS: tuple[Container, ...] = (
    GRAFANA,
    # The dashboard sidecar, a Python process: the interpreter and the
    # Kubernetes client are its memory, whatever it watches.
    Container(
        'grafana-sc-dashboard',
        STACK_CHART,
        ('grafana', 'sidecar', 'resources'),
        Resources(
            Memory(76, 128),
            Cpu(
                request=10,
                limit=200,
                reason=(
                    'its reading was taken under a 100m limit, and its five-minute rate peaked at 94 % of it, which '
                    'it reaches only by running at that limit for most of those five minutes. Its CPU comes in '
                    'bursts of work of a given size, the dashboards it lists and writes, so a higher limit shortens '
                    'a burst rather than adding to it: 200m is twice that one, which halves a burst that ran at the '
                    'old limit, an estimate until it is read again'
                ),
            ),
            Measured(
                working_set=109.6,
                memory_limit=128,
                cpu=0.0941,
                cpu_limit=100,
                throttled=4.36,
                kills=0,
                nodes=_BOTH,
                window=_READ_OVER,
                source=_READ_IN,
                start=Unprobed('the chart gives the dashboard sidecar no probe'),
                note=(
                    "the reading is of the sidecar's 2.8.1. Under podman on the i9 host the worker runs on, read "
                    '2026-12-31 under a 128 MiB and a 0.2 CPU limit and with no reload of Grafana, 2.18.0 held 76 MiB '
                    'of its own at idle and at a change of a dashboard, where 2.8.1 held 73, and its working set '
                    'peaked at 110 MiB at its start, where that of 2.8.1 peaked at 113'
                ),
            ),
        ),
    ),
    _RECENT_STORE,
    Container(
        'vmagent',
        STACK_CHART,
        ('vmagent', 'spec', 'resources'),
        Resources(
            Memory(96, 256),
            Cpu(
                request=55,
                limit=200,
                reason=(
                    'its throttled periods are the bursts in which it parses a scrape. Its busiest five minutes '
                    'averaged 0.0548 cores, under 17 CPU-seconds, which at the 200m limit take at most 83 of those '
                    '300 seconds, so a burst is stretched by seconds within the 30-second interval its scrapes '
                    'repeat at. Nor does it cost a scrape: of the 28 that timed out in the window, 27 fell in one '
                    "half hour, on the control planes' targets, which the worker reaches between the two sites. So "
                    'the throttling is no reason for a higher limit'
                ),
            ),
            Measured(
                working_set=140.4,
                memory_limit=256,
                cpu=0.0548,
                cpu_limit=200,
                throttled=16.21,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=21.2,
                    heap=59.8,
                    cpu_limit=200,
                    seconds=11,
                    nodes=(NodeClass.WORKER,),
                    window=45,
                    source='the start on the worker at 2026-11-29 11:11Z',
                ),
                note=(
                    'its own memory had a median of 90.9 MiB, and its CPU rate a 99th percentile of 0.0534 cores. Its '
                    'pod is held to the home site, where the worker is'
                ),
            ),
        ),
    ),
    Container('vmagent config-reloader', STACK_CHART, ('vmagent', 'spec', 'configReloaderResources'), _RELOADER),
    Container(
        'vmalert',
        STACK_CHART,
        ('vmalert', 'spec', 'resources'),
        Resources(
            Memory(32, 64),
            Cpu(request=10, limit=200),
            Measured(
                working_set=52.5,
                memory_limit=64,
                cpu=0.0042,
                cpu_limit=200,
                throttled=0,
                kills=0,
                nodes=(NodeClass.CONTROL_PLANE,),
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=25.7,
                    heap=14.9,
                    cpu_limit=200,
                    seconds=12,
                    nodes=_BOTH,
                    window=45,
                    source=(
                        'the start on the worker at 2026-12-13 01:33Z, and the one on cp1 at 2026-12-21 01:34Z, in '
                        "12 s each; its heap the worker's start's"
                    ),
                ),
                note=(
                    'its own memory had a median of 28.8 MiB, and its CPU rate a 99th percentile of 0.0039 cores. Its '
                    f'pod is held to the home site, where the worker is: over {_READ_OVER} it ran on both classes '
                    'under the same limits, its working set peaking at 49.7 MiB and its rate at 0.0042 cores'
                ),
            ),
        ),
    ),
    Container('vmalert config-reloader', STACK_CHART, ('vmalert', 'spec', 'configReloaderResources'), _RELOADER),
    # The alerting spine (cluster-infra.md §1 item 6), given room for a storm.
    Container(
        'alertmanager',
        STACK_CHART,
        ('alertmanager', 'spec', 'resources'),
        Resources(
            Memory(24, 128),
            Cpu(request=10, limit=100),
            Measured(
                working_set=53.7,
                memory_limit=128,
                cpu=0.0013,
                cpu_limit=100,
                throttled=0.77,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=39.4,
                    heap=12.7,
                    cpu_limit=100,
                    seconds=11,
                    nodes=(NodeClass.WORKER,),
                    window=45,
                    source='the start on the worker at 2026-11-29 11:11Z',
                ),
                note=(
                    'its own memory had a median of 19.1 MiB, and its CPU rate a 99th percentile of 0.0012 cores. Its '
                    'pod is held to the home site, where the worker is'
                ),
            ),
        ),
    ),
    Container(
        'alertmanager config-reloader', STACK_CHART, ('alertmanager', 'spec', 'configReloaderResources'), _RELOADER
    ),
    Container(
        'operator',
        STACK_CHART,
        ('victoria-metrics-operator', 'resources'),
        Resources(
            Memory(56, 192),
            Cpu(request=20, limit=100),
            Measured(
                working_set=73.1,
                memory_limit=192,
                cpu=0.0079,
                cpu_limit=100,
                throttled=3.70,
                kills=0,
                nodes=(NodeClass.CONTROL_PLANE,),
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=84.8,
                    heap=49.9,
                    cpu_limit=100,
                    seconds=16,
                    nodes=_BOTH,
                    window=35,
                    source=(
                        'the start on the worker at 2026-12-13 05:42Z, in 15 s, and its starts on cp2 at 2026-11-21 '
                        "07:55Z and 2026-11-29 11:11Z, in 16 s each, under the same limits; its heap the worker's "
                        "start's"
                    ),
                ),
                note=(
                    'its own memory had a median of 55.5 MiB. Its CPU request stands above the 99th percentile of its '
                    'rate, 0.0058 cores. Its pod is held to no node class, and the reading covers the control planes '
                    'alone. On the worker its memory is unread too: what it holds is the objects it watches, which do '
                    "not depend on its node, beside what its Go runtime adds for the worker's sixteen CPUs where a "
                    'control plane has two (cluster/nodes.md §4.4), and its limit leaves that room at over twice its '
                    'peak. Its CPU there is unread, and its limit stands over ten times its peak on a control plane'
                ),
            ),
        ),
    ),
    Container(
        'kube-state-metrics',
        STACK_CHART,
        ('kube-state-metrics', 'resources'),
        Resources(
            Memory(56, 160),
            Cpu(request=10, limit=400),
            Measured(
                working_set=68.8,
                memory_limit=160,
                cpu=0.0075,
                cpu_limit=400,
                throttled=0,
                kills=0,
                nodes=(NodeClass.CONTROL_PLANE,),
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=57.3,
                    heap=65.6,
                    cpu_limit=400,
                    seconds=11,
                    nodes=_BOTH,
                    window=25,
                    source=(
                        "the slower of its two starts, the worker's at 2026-12-08 17:55Z, beside cp2's at 2026-12-24 "
                        '09:13Z in 10 s, whose heap is the higher; its binary the amd64 one, the larger'
                    ),
                ),
                note=(
                    'its own memory had a median of 52.4 MiB, and its CPU rate a 99th percentile of 0.0028 cores. Its '
                    'pod is held to no node class: from 2026-12-04 04:47Z to 2026-12-05 01:26Z it ran on the worker '
                    'under the same limits, its working set peaking at 59.9 MiB and its rate at 0.0042 cores'
                ),
            ),
        ),
    ),
    # Its CPU comes in a burst at each scrape, which reads every collector at
    # once.
    Container(
        'node-exporter',
        STACK_CHART,
        ('prometheus-node-exporter', 'resources'),
        Resources(
            Memory(12, 48),
            Cpu(
                request=10,
                limit=200,
                reason=(
                    "its throttled periods are the bursts of its scrapes. Over its busiest five minutes, the worker's, "
                    'a scrape cost under 0.18 CPU-seconds, which at the 200m limit take under a second of the ten a '
                    "scrape is given, and the worker's longest took 0.93 s. The longest on cp1 and cp3 took 10.0 and "
                    "9.8 s, and not by the limit: a control plane's busiest five minutes hold 0.51 CPU-seconds, which "
                    'take 2.6 s at 200m were they all one scrape. A scrape has nobody waiting on it, and '
                    "200m is a tenth of a control plane's two cores, which etcd shares, so the throttling is no "
                    'reason for a higher limit'
                ),
            ),
            Measured(
                working_set=35.5,
                memory_limit=48,
                cpu=0.0057,
                cpu_limit=200,
                throttled=22.20,
                kills=0,
                nodes=_BOTH,
                window=_DAY_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=22.6,
                    heap=8.7,
                    cpu_limit=200,
                    seconds=11,
                    nodes=_BOTH,
                    window=20,
                    source=(
                        "the slowest of its four pods' starts, on cp1 at 2026-12-13 05:41Z, and the highest of "
                        "their heaps, the worker's start's at 2026-12-05 10:43Z"
                    ),
                ),
                note=(
                    'its own memory had a median of 11.5 MiB, and its CPU rate a 99th percentile of 0.0042 cores. '
                    "Every figure is the worker's; a control plane's highest were 14.4 MiB, 0.0017 cores and 18.24 % "
                    'of the periods throttled'
                ),
            ),
        ),
    ),
    # A start faults in the pages of its 78 MiB binary, which the kernel
    # charges to the container wherever no other cgroup already holds them,
    # and it must answer `/livez` before the chart's liveness probe kills it:
    # three failures ten seconds apart with no initial delay, which leave a
    # start 20 seconds at least (chart 3.14.0, `values.yaml` L106-113).
    Container(
        'metrics-server',
        METRICS_SERVER_CHART,
        ('resources',),
        Resources(
            Memory(
                32,
                128,
                reason=(
                    f'in {_METRICS_SERVER_START}, its memory peaked at 87.4 to 92.4 MiB, the pages of its binary most '
                    'of it. Under the 64Mi limit its running reading was taken under, the start ran into that limit '
                    'thousands of times and read its binary back from disk as fast as the kernel reclaimed it, '
                    '152,194 pages on a start at a 50m limit and 188,120 at 200m. At 50m a start took 2.6 to 3.0 '
                    'CPU-seconds and 51 to 60 seconds, past the probe: the crash loop on this cluster, each of its '
                    "attempts throttled at that limit for its whole life. 128Mi holds the start's peak with over a "
                    'third of it to spare'
                ),
            ),
            Cpu(
                request=10,
                limit=100,
                reason=(
                    f'in {_METRICS_SERVER_START}, under a 128Mi limit, it answered `/livez` in 4.7 to 5.0 seconds at '
                    '100m, 0.45 to 0.48 CPU-seconds, a quarter of the 20 seconds its probe allows, and in 12.9 to '
                    '18.4 seconds at 50m; with no limit, in 0.6 seconds on 0.29 to 0.37 CPU-seconds. Its running '
                    'reading, whose throttled periods are the bursts in which it reads every kubelet, rests '
                    'within either limit'
                ),
            ),
            Measured(
                working_set=29.1,
                memory_limit=64,
                cpu=0.0114,
                cpu_limit=50,
                throttled=9.37,
                kills=0,
                nodes=(NodeClass.CONTROL_PLANE,),
                window=_READ_OVER,
                source=_READ_IN,
                start=Start(
                    memory=92.4,
                    cpu_limit=100,
                    seconds=5.0,
                    window=20,
                    nodes=(NodeClass.WORKER,),
                    source=_METRICS_SERVER_START,
                    note=(
                        'it answered in 4.7 to 5.0 seconds under a 128Mi and a 100m limit, and peaked at 87.4 to '
                        '92.4 MiB with no limit and under 128Mi'
                    ),
                ),
                note=(
                    'its pod is held to no node class, and the reading covers the control planes alone. On '
                    'the worker its memory is unread too: what it holds is the latest metrics of each node and pod, '
                    "which do not depend on its node, beside what its Go runtime adds for the worker's sixteen CPUs "
                    'where a control plane has two (cluster/nodes.md §4.4). Its CPU there is unread, and its start '
                    'is read on the host the worker runs on, on no control plane'
                ),
            ),
        ),
    ),
    HISTORY_STORE,
    LOG_STORE,
    LOG_AGENT,
    ISSUE_RECEIVER,
    ISSUE_COMMENTER,
    BACKUP_SIZES,
)


def chart_values(chart: str) -> dict[str, object]:
    """The resources of every container `chart` runs, as that chart's values: each row's `resources` at its path."""
    values: dict[str, object] = {}
    for container in CONTAINERS:
        if container.chart != chart:
            continue
        *parents, leaf = container.path
        nested: dict[str, object] = {leaf: container.resources.rendered()}
        for key in reversed(parents):
            nested = {key: nested}
        values = merged(values, nested)
    return values


def merged(base: Mapping[str, object], overlay: Mapping[str, object]) -> dict[str, object]:
    """`base` with `overlay` laid over it: maps merged key by key, anything else replaced."""
    result = dict(base)
    for key, value in overlay.items():
        below = result.get(key)
        if isinstance(below, Mapping) and isinstance(value, Mapping):
            result[key] = merged(below, value)  # pyright: ignore[reportUnknownArgumentType] -- values maps of str keys
        else:
            result[key] = value
    return result
