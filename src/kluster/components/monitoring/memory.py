"""Monitoring's resources: the memory and CPU each container is given.

Every container the component runs for as long as the stack runs, the
charts' and the history store's, is a row of `CONTAINERS`: each chart takes
its rows' requests and limits from there (`chart_values`), and the history
store, which the component declares itself, its own (`HISTORY_STORE`). A job's
container is no row: its resources are declared here beside the rows
(`OCI_PULL`, `STATE_BACKEND_DUMPS`, `STATE_BACKEND_CERTIFICATE`,
`STATE_BACKEND_CHECKPOINT`, `VMBACKUP`, `BUCKET_STEP`, `SNAPSHOT_STEP`, and
`VMRESTORE` for the restore that runs ahead of each store).
Every container carries a request and a limit of both, since the scheduler
may place any of these pods on a cloud node (workloads.md §1), each built as
`kluster.lib.k8s.Resources` on the basis it rests on. How the figures are
sized, and the memory monitoring is planned to take at the home site, are
nodes.md §4.4.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from kluster.lib.k8s import Cpu, Estimate, Measured, Memory, NodeClass, Resources

__all__ = (
    'BUCKET_STEP',
    'CONTAINERS',
    'GRAFANA',
    'GRAFANA_GOGC',
    'HISTORY_STORE',
    'METRICS_SERVER_CHART',
    'OCI_PULL',
    'SNAPSHOT_STEP',
    'STACK_CHART',
    'STATE_BACKEND_CERTIFICATE',
    'STATE_BACKEND_CHECKPOINT',
    'STATE_BACKEND_DUMPS',
    'VMBACKUP',
    'VMRESTORE',
    'Container',
    'chart_values',
    'merged',
)

#: The names of the two charts the component installs, as their pins name
#: them (`versions.chart`).
STACK_CHART = 'victoria-metrics-k8s-stack'
METRICS_SERVER_CHART = 'metrics-server'

#: Grafana's `GOGC`: the percentage of its live heap its heap grows by before
#: the runtime collects. Grafana idles between the queries of whoever has it
#: open, and the garbage between two collections is memory it holds for
#: nothing; at 50 its heap peaks at one and a half times its live heap rather
#: than twice it, which keeps it near its request.
GRAFANA_GOGC = 50


#: The basis of a container that runs for as long as the stack does, read on
#: this cluster with no record of its peaks.
_UNRECORDED = Estimate(
    'its requests are what it ran at on this cluster (cluster/nodes.md §4.4), and no peak of it is recorded '
    'with its window and the node classes it ran on, so its limits are an estimate'
)

#: The basis of a job's container.
_JOB = Estimate(
    'a run is shorter than the five-minute rate a scrape reads, so no reading on this cluster covers its peaks'
)


@dataclass(frozen=True)
class Container:
    """One container the component runs for as long as the stack does: which chart runs it, where that chart reads its resources.

    `chart` is `None` for an object the component declares itself, whose spec
    reads its resources at `path`.
    """

    name: str
    chart: str | None
    path: tuple[str, ...]
    resources: Resources


#: Grafana itself, its Go runtime collecting at `GRAFANA_GOGC`. The chart sets
#: its `GOMEMLIMIT` to the container's limit (grafana chart 12.7.3,
#: `templates/_pod.tpl` L1482-1488), so under a query that needs more the
#: runtime collects harder before the kernel stops it. Its CPU comes in bursts
#: of queries while a dashboard is open; between them it idles.
GRAFANA = Container(
    'grafana',
    STACK_CHART,
    ('grafana', 'resources'),
    Resources(Memory(request=128, limit=384), Cpu(request=80, limit=750), _UNRECORDED),
)

#: The CPU of each vmsingle, the same process in both stores. The limit leaves
#: a merge or a long query room.
_STORE_CPU = Cpu(request=115, limit=500)

#: The history store's vmsingle, which the component declares itself. Its
#: memory limit is the recent store's: the same process, whose
#: caches are sized from it, and which a query over a long period of the
#: history needs room for.
HISTORY_STORE = Container(
    'vmsingle-history',
    None,
    ('spec', 'resources'),
    Resources(
        Memory(150, 512),
        _STORE_CPU,
        Estimate(
            "its memory request is the process's floor, derived from the recent store's reading "
            "(cluster/nodes.md §4.4), and its limits are the recent store's; no reading of its own is recorded"
        ),
    ),
)

#: The CPU of a job's container that no reading covers: a run is shorter than
#: the five-minute rate a scrape reads. It is the state table's upkeep's,
#: another interpreter calling an API (`components.state_upkeep.CPU`), an
#: estimate.
_JOB_CPU = Cpu(request=50, limit=250)

#: The pull of OCI's block-volume series, a job's one container: the
#: interpreter with the `oci` SDK imported and a request made is about 55 MiB,
#: read in the image, and a run holds one day of one series at a time, which
#: for four volumes is a few MiB of the SDK's objects on a workstation.
OCI_PULL = Resources(Memory(request=96, limit=256), _JOB_CPU, _JOB)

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

#: `vmbackup`, in a store's backup job: it streams the snapshot's parts to the
#: bucket over TLS. Its memory is unread, an estimate: the request is
#: VictoriaMetrics' tools' floor and the limit leaves its upload buffers room.
VMBACKUP = Resources(Memory(request=64, limit=512), Cpu(request=15, limit=250), _JOB)

#: A step in the bucket client's image, busybox's shell and one `rclone` at a
#: time: the check ahead of a store's restore, and the history store's check
#: ahead of its backup and record after it. Each of rclone's calls there, the
#: listing of a backup's prefix, the read of the record and its write, peaks
#: at about 16 to 18 MiB of anonymous memory, read in its image against a
#: local S3 server; its resident peak, about 70 MiB with the pages of its
#: binary, sits under the limit. The shell, `wget` and the few files the step
#: writes to the work volume in memory add under a MiB. Its CPU is unread, a
#: run being shorter than a scrape's rate: an estimate.
BUCKET_STEP = Resources(Memory(request=24, limit=128), Cpu(request=10, limit=100), _JOB)

#: A step that takes or deletes a store's snapshot, in curl's image: busybox's
#: shell and one `curl`. Neither its CPU nor its memory is read, a run being
#: shorter than a scrape's rate: both are a shell's and a client's few MiB
#: with room, estimates.
SNAPSHOT_STEP = Resources(Memory(request=16, limit=64), Cpu(request=10, limit=100), _JOB)

#: `vmrestore`, ahead of each store: it runs before the store, on the node the
#: store is then given, so its limit is the store's own, which whatever node
#: can hold the store at its peak can hold, and which can fail no start the
#: store itself would pass. Its request is `VMBACKUP`'s, the other
#: VictoriaMetrics tool. Unread, estimates.
VMRESTORE = Resources(Memory(request=64, limit=512), Cpu(request=25, limit=_STORE_CPU.limit), _JOB)

#: Every container the component runs for as long as the stack runs. The
#: node exporter runs on every node, and its row is each copy's. The stack's
#: operator also runs an init container beside each config reloader, from the
#: reloader's resources, which counts toward its pod only while it runs.
#: Every config reloader takes the same resources.
_RELOADER = Resources(Memory(12, 32), Cpu(request=10, limit=50), _UNRECORDED)

CONTAINERS: tuple[Container, ...] = (
    GRAFANA,
    # The dashboard sidecar, a Python process: the interpreter and the
    # Kubernetes client are its memory, whatever it watches.
    Container(
        'grafana-sc-dashboard',
        STACK_CHART,
        ('grafana', 'sidecar', 'resources'),
        Resources(Memory(72, 128), Cpu(request=10, limit=100), _UNRECORDED),
    ),
    # Its caches, about half of its memory, may take up to 60 % of its limit
    # (the `-memory.allowedPercent` default), so its request is met through its
    # limit.
    Container(
        'vmsingle', STACK_CHART, ('vmsingle', 'spec', 'resources'), Resources(Memory(256, 512), _STORE_CPU, _UNRECORDED)
    ),
    Container(
        'vmagent',
        STACK_CHART,
        ('vmagent', 'spec', 'resources'),
        Resources(Memory(64, 256), Cpu(request=55, limit=200), _UNRECORDED),
    ),
    Container('vmagent config-reloader', STACK_CHART, ('vmagent', 'spec', 'configReloaderResources'), _RELOADER),
    Container(
        'vmalert',
        STACK_CHART,
        ('vmalert', 'spec', 'resources'),
        Resources(Memory(12, 64), Cpu(request=10, limit=200), _UNRECORDED),
    ),
    Container('vmalert config-reloader', STACK_CHART, ('vmalert', 'spec', 'configReloaderResources'), _RELOADER),
    # The alerting spine (cluster-infra.md §1 item 6), given room for a storm.
    Container(
        'alertmanager',
        STACK_CHART,
        ('alertmanager', 'spec', 'resources'),
        Resources(Memory(16, 128), Cpu(request=10, limit=100), _UNRECORDED),
    ),
    Container(
        'alertmanager config-reloader', STACK_CHART, ('alertmanager', 'spec', 'configReloaderResources'), _RELOADER
    ),
    Container(
        'operator',
        STACK_CHART,
        ('victoria-metrics-operator', 'resources'),
        Resources(Memory(48, 128), Cpu(request=20, limit=100), _UNRECORDED),
    ),
    # Its CPU is a relist of every object it reports on.
    Container(
        'kube-state-metrics',
        STACK_CHART,
        ('kube-state-metrics', 'resources'),
        Resources(
            Memory(48, 160),
            Cpu(request=270, limit=400),
            Measured(
                working_set=59.9,
                cpu=0.0042,
                throttled=0.02,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window='2026-12-04 04:47Z to 2026-12-05 01:26Z',
                source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
                note=(
                    'the window opens at the rollout of the 160Mi limit; under the 64Mi limit before it, its working '
                    'set reached 62.9 MiB and it was killed for memory there, a peak its limit censored. Its pod is '
                    'held to no node class, so it may run on the control planes, and the reading covers the worker '
                    'alone, which holds there too: its working set is the cluster objects it keeps, which do not '
                    'depend on the node it runs on, and its CPU peak is about a hundredth of its limit'
                ),
            ),
        ),
    ),
    Container(
        'node-exporter',
        STACK_CHART,
        ('prometheus-node-exporter', 'resources'),
        Resources(Memory(12, 48), Cpu(request=10, limit=50), _UNRECORDED),
    ),
    Container(
        'metrics-server',
        METRICS_SERVER_CHART,
        ('resources',),
        Resources(
            Memory(32, 64),
            Cpu(request=10, limit=50),
            Estimate('its memory is unread, and its memory limit is twice its request'),
        ),
    ),
    HISTORY_STORE,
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
