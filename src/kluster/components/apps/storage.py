"""The application base's storage: a claim on a node, a claim on the NAS, and how a claim moves.

Two calls make a claim, and a node volume takes a class rather than a call
(declarative/workloads.md §2, rfc-008 §4.2):

-   **`claim`** is the one claim on a node. Its `retention` is required:
    `backed(<class>, <key>)`, a retention class (`conventions.backup`) with
    the namespace's writer key, which backs the claim up to the bucket on the
    class's schedule, or `off('<reason>')`, which emits the claim alone and
    takes no key, so that an unbacked claim is a decision on record rather
    than an omission. A claim of a node volume is an ordinary `claim` whose
    `storage_class` is `conventions.node_volume_class(row)`.
-   **`nas_claim`** is a static PersistentVolume over a path of the host's one
    export and its claim, for data the cluster does not own, scheduled to the
    home site alone, since no node elsewhere can reach the export. The two
    are named with a digest of what neither can change once it exists, so a
    change to any of it is a new volume and claim.

**A backed claim** carries a VolSync `ReplicationSource` with the restic mover,
`copyMethod: Direct` since `local-path` has no snapshots, to the repository at
`conventions.volsync_repo_path` of its namespace and its base name. The
repository's password is generated into state, and its Secret is a
SealedSecret under the base name that carries the namespace's sealed writer
key, with the password and the repository in its template: in state, and in
clear in the SealedSecret object, which is the residual the security audit
records. The password is protected, since restic opens a repository
under no other password; a land retried after a revert, whose password is a
new one, initializes the path its rollback hid (storage.md §3.3, §5).

**A backed claim is drilled weekly, and its application is the judge.**
`Claim.pod` renders the drill from the pod it is handed, so the drill is
always of the pod that runs (cluster/storage.md §3.1, operations.md §4): a
CronJob, `<name>-spot-restore`, on the class's weekly line
(`RetentionClass.spot_restore`), its allow, and the scheduled-job family's
rules over it (`spot_restore_job`, operations.md §12.1). Its pod is the
workload's pod with the changes the drill forces, in this order:

1.  the newest copy, restored whole with `--verify` into an `emptyDir` in
    the claim's place, as a `ReplicationDestination`'s restic mover restores,
    with VolSync's image, script, action and environment;
2.  a refusal of an empty restore, which is a repository with no copy;
3.  while the claim declares SQLite databases (`Database`), the copy before's
    databases restored beside it and the judge (`spot_restore`), which opens
    both copies of each with SQLite's own check and holds no Secret;
4.  the workload's init containers, in their order;
5.  the workload's containers, each a sidecar whose startup probe is its
    readiness probe, so the kubelet starts what follows only once the
    application is ready on the copy;
6.  `restic check --with-cache`, the pod's one regular container, whose exit
    is the Job's.

A claim whose workload cannot become ready alone declares, with its reason,
that its drill reads the bytes alone (`backed`'s `bytes_alone`): steps 1, 2
and 6. Only the restores and the check hold the repository Secret. The pod
carries the drill's label alone, `SPOT_RESTORE_LABEL`, and the drill's allow
selects it: the bucket's endpoint, the cluster's DNS and the destinations
the claim declares its workload's start needs (`Destination`), and nothing
else. It mounts no claim, requests no device, and is held at home, where it
restores onto the worker's disk, whatever the claim's placement.

**A restic mover runs where the workload may.** A `local-path` claim binds
on the node its first consumer is scheduled to, and VolSync places a `Direct`
mover beside the claim's running consumer and anywhere at all while it has
none. So a source that reaches the claim before the workload's pod would bind
it wherever its mover landed, which may be a node the workload can never run
on. `claim` takes the workload's `constraints`
(`kluster.lib.k8s.Constraints`), and the restic mover carries their node
affinity as a pod that binds the claim in the workload's stead
(`Constraints.binder_requirements`): the workload's own requirements, and
the label of the nodes that offer each device the workload requests, which
the mover does not request. So whichever of the mover and the pod is
scheduled first, the claim binds on a node the workload's constraints and
its devices admit. A workload mounts at most one backed claim, and none
beside a node volume's claim: a mover, placed apart from the pod's other
claim, could bind its claim on another node than that claim's, and the pod,
which needs both, would run on neither. `claim_hold` records which kind of
claim keeps the pod, and for a backed claim the requirements its mover was
given, so the composition is refused (`kluster.lib.k8s.TwoBackedVolumes`,
`BackedVolumeBesideNodeVolume`), and so is a constraint composed onto a
backed claim's constraints that its mover was not given: a site, an
architecture or a device the claim was not handed
(`kluster.lib.k8s.Constraints`; cluster/storage.md §3.1).

**`Claim.pod` writes the workload's pod that mounts a claim.** It takes what the
workload writes of its own pod, its containers, its other volumes and its
labels, and returns the template with the four things the claim makes the
pod carry: the claim's volume, its placement, its blockio annotation and the
`fsGroup` its root opens to. A backed claim's volume reaches a pod through
that call alone (declarative/workloads.md §2). A workload's pod that mounts
a claim under `off` carries the same four things, through the call or
written by hand. The placement is the
`Claim`'s `constraints`, the workload's with the claim's own hold composed
in (`kluster.lib.k8s.kept`): a bound claim keeps its pod to its node, which
the scheduler reads from the volume, so the pod states no affinity for it
and runs at the held priority, ahead of free pods that could otherwise fill
the node it can run nowhere else than. The annotation is its
`pod_annotations`: a `local-path` claim's pod writes in the blockio class
`conventions.ETCD_DISK_WRITER`, which caps what it writes to the disk etcd
shares where its node is a control plane (cluster/nodes.md §1.2), and a node
volume is a disk of its own and takes no class. A mover carries no class:
VolSync gives it labels alone. Nor does a spot-restore, which writes to no
claim.

**A move is asked for, and it backs nothing up.** A claim's name and its restic
source's carry a generation, the move generation, while its repository, its
password and its Secret are keyed by the base name, and survive every move.
Raising the generation with
`moving_to` set is the copy: the claim of the generation before stays where it
is, the claim of the new one is added, and an `rsync-tls` source and
destination copy the one into the other over a Service in the namespace,
started by hand and waited for by the apply. The copy reads the claim once
the workload's pods are gone, not once the apply that scales the workload
down is done, since a pod can still write its shutdown inside its grace
period: the source's mover carries a required pod anti-affinity against
`stopped`, the match labels of the workload's pod selector, on the node's
hostname, which the scheduler holds against a terminating pod as against a
running one, and the old claim, on a node's disk, admits that node alone.
The destination's mover is the
new claim's first consumer, so it binds the claim in the workload's stead,
and it carries `moving_to` beside the claim's binder requirements; a
`moving_to` that gives one of their labels another value is refused, since
no node admits both. Whatever its class and retention,
the new claim's hold is a moving volume's
(`kluster.lib.k8s.Keeper.MOVING_VOLUME`), which records what the destination
was given, so a constraint composed onto the `Claim`'s constraints that the
destination was not given is refused (`kluster.lib.k8s.Constraints`). **A claim is moved only while it is
the one claim on a node its pod mounts**, and two claims of one pod are not
moved together: the pod's second claim stays bound where it is, and a second
move's destination is placed apart from the first's, so after the finish
the pod could find its claims on two nodes and run on neither
(`kluster.lib.k8s.MovingVolumeBesideVolume`). Restic has no retention of zero,
so a copy through the bucket would leave a snapshot behind; `rsync-tls` needs
no bucket, repository or credential. The finish is a claim of the new
generation without `moving_to`, whose source, under a class, syncs to the same
repository on its first reconcile (storage.md §3.1).

**A seed fills a claim from data the cluster does not own.** `seeded_from`
(`Seeding`) is a second origin of an `rsync-tls` copy into a claim, beside the
move, sharing the move's rendering of the pair (`_pair`) and nothing else: it
raises no generation, names no node labels, waits out no workload's pods,
and leaves the claim's hold as it is. Its source reads a `nas_claim`, and its
destination writes the claim, each started by the seed's tag, and the apply
waits for the pass where the seed asks it to. A seed is admitted only into a
node volume's claim, under `off`, that is not moving: a node volume's class
places the claim through its allowed topology, so the destination, which is
the claim's first consumer, binds nothing in the workload's stead and states
no affinity; a restic source would back the half-filled claim up on its first
reconcile; and a move is a second copy into the claim (storage.md §3.1).

**A pod writes to the NAS as the export's anonymous user.** The export squashes
every client (`conventions.NAS_EXPORT`), so every write arrives as one user
whatever the pod runs as, `restricted` needs nothing of it, and a path a pod
writes to is that user's. A path written as anything else is re-owned on the
host before the application that writes it lands (rfc-008 §4.2).
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv4Address, IPv6Address, ip_network
from pathlib import PurePosixPath
from typing import Any, cast
from urllib.parse import urlsplit

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Playbook
from kluster.conventions.schedule import ScheduledJob
from kluster.conventions.sealed import SealingScope
from kluster.lib import templates
from kluster.lib.k8s import (
    HOME_NODE_SELECTOR,
    HOME_NODE_SELECTOR_JSON,
    BackedVolumeBesideNodeVolume,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Keeper,
    Memory,
    MovingVolumeBesideVolume,
    NodeRequirement,
    Resources,
    SecretTemplate,
    TwoBackedVolumes,
    at_home,
    kept,
    restricted_pod,
    sealed_secret,
    writer_annotations,
)
from kluster.lib.versions import ImagePin

__all__ = (
    'COPY_SECONDS_PER_GIB',
    'MOVER_LABEL',
    'MOVER_RESOURCES',
    'RSYNC_TLS_PORT',
    'SPOT_RESTORE_LABEL',
    'SPOT_RESTORE_PLAYBOOK',
    'SPOT_RESTORE_SUFFIX',
    'Backed',
    'Claim',
    'Database',
    'Destination',
    'Engine',
    'Move',
    'NasClaim',
    'Off',
    'Seed',
    'Seeding',
    'SpotRestoreImages',
    'backed',
    'claim',
    'claim_hold',
    'claim_name',
    'copy_timeout',
    'nas_claim',
    'off',
    'spot_restore_job',
)

#: The label every mover of a claim carries, with the claim's base name as its
#: value: what the allow for its traffic selects.
MOVER_LABEL = f'{conventions.LABEL_DOMAIN}/volsync-mover'
#: The label a backed claim's spot-restore carries, alone, with the claim's
#: base name as its value: what the drill's allow selects.
SPOT_RESTORE_LABEL = f'{conventions.LABEL_DOMAIN}/spot-restore'


#: The window the readings the bases below quote were taken over.
_READ_OVER = '2026-12-06 08:17Z to 2026-12-09 08:17Z'

#: What every mover asks for and is held to, restic's and rsync-tls's alike,
#: and a spot-restore's restores.
MOVER_RESOURCES = Resources(
    Memory(request=256, limit=1024),
    Cpu(request=100, limit=500),
    Estimate(
        f'most restic runs span fewer than two of the 30-second scrapes, which a rate needs: over {_READ_OVER}, a '
        "scrape caught 5 runs, and two scrapes one of them, the WebDAV claim's, which used 7.2 CPU-seconds in the "
        '30 seconds between them, 0.238 cores, and was throttled in 118 of its 301 CFS periods at the 500m limit. '
        'That stretches a backup that its retention class runs daily or weekly (`conventions.backup`), and on a '
        "control plane the limit leaves the rest of that node's two cores to etcd, so the throttling is no reason "
        'for a higher limit. All ran on the worker, their working set peaked at 277.8 MiB, and none was killed for '
        'memory. No rsync-tls move has run on this cluster and no spot-restore ran in the window, so no reading '
        "covers a move, whose workload is down for the copy, or a restore: the first move's throttled share "
        "decides whether the limit stands for it. restic's memory grows with the repository's index and the "
        "claim's files, and the claims still to land are larger than the ones backed today, so their first "
        'backups and moves are the reading'
    ),
)

#: How long a copy is waited for per GiB of its claim, beside `_COPY_FLOOR`,
#: which admits a copy as slow as about 8.5 MiB/s. A bound rather than a
#: measurement: what a copy across the KubeSpan link sustains is read on the
#: first move.
COPY_SECONDS_PER_GIB = 120
#: The least a copy is waited for, which also holds the wait for the
#: workload's pods to end inside their grace period before the copy's source
#: is placed (`_pair`); a grace period that, with the copy, outlasts the
#: timeout is a red run, never a torn copy.
_COPY_FLOOR = 600

#: The label the kubelet puts on every node with its name: the topology the
#: copy's source is kept apart from the stopped workload's pods on.
_HOSTNAME_LABEL = 'kubernetes.io/hostname'

#: The cluster's DNS, the CoreDNS Talos bootstraps, as Cilium names its pods:
#: its namespace, and the label upstream's manifest gives them, which Talos's
#: keeps.
_CLUSTER_DNS = {'io.kubernetes.pod.namespace': 'kube-system', 'k8s-app': 'kube-dns'}

#: The port the `rsync-tls` destination's Service listens on, VolSync's default.
RSYNC_TLS_PORT = 8000

#: What a backed claim's base name takes to name its spot-restore's CronJob,
#: its ConfigMap and its rules.
SPOT_RESTORE_SUFFIX = '-spot-restore'
#: Where the response to a spot-restore's alerts is written.
SPOT_RESTORE_PLAYBOOK = Playbook('docs/operations.md', '12.1')
#: A spot-restore restores one copy whole, starts its application on it and
#: checks the repository, from a bucket across the uplink, so it is cut off at
#: an hour; a run the controller could not start within the hour is left to
#: the next week's. The hour also ends a start that never becomes ready.
_SPOT_RESTORE_DEADLINE = dt.timedelta(hours=1)
_SPOT_RESTORE_STARTING_DEADLINE = dt.timedelta(hours=1)
#: Where every spot-restore runs, whatever its claim's placement: at home, on
#: the worker's disk. The drill mounts no claim, so the hold says nothing
#: about where the claim binds.
_SPOT_RESTORE_HOLD = at_home(
    "restores a whole copy, as large as its claim's declared size, which a cloud node has no room for: its disk "
    "is the boot volume etcd writes to, and its memory a control plane's allocatable (operations.md §4)"
)
#: The bound on a spot-restore's restic cache, in MiB: the repository's index
#: and the trees of the snapshots it reads, never the data.
_CACHE_SIZE_MIB = 256
#: The bound on the `/tmp` each restic container of a spot-restore has, in
#: memory, as VolSync gives its movers one, in MiB.
_TMP_SIZE_MIB = 64
#: What the judge asks for and is held to: SQLite's check runs in its page
#: cache.
_JUDGE_RESOURCES = Resources(
    Memory(request=64, limit=256),
    Cpu(request=50, limit=500),
    Estimate(
        f'no spot-restore ran over {_READ_OVER}: the weekly run before it ran at 2026-12-06 05:00Z, so no reading '
        "covers the judge, and a later run's is the reading"
    ),
)
#: Where VolSync's restic mover reads and writes the claim, its cache and its
#: temporary files (`mountPath`, `resticCacheMountPath` and the `tempdir`
#: volume in `internal/controller/mover/restic/mover.go`, VolSync 0.16.0).
_MOVER_DATA = '/data'
_MOVER_CACHE = '/cache'
_TMP = '/tmp'
#: VolSync's restic mover's script and the action a destination runs.
_MOVER_SCRIPT = '/mover-restic/entry.sh'
#: Where the judge reads the newest copy, the copy before and its own script.
_JUDGE_LATEST = '/latest'
_JUDGE_BEFORE = '/before'
_JUDGE_DIR = '/judge'
_JUDGE_SCRIPT = 'spot_restore.py'
#: The interpreter the judge runs under, the judge image's own on its `PATH`.
_JUDGE_PYTHON = 'python3'
#: The judge, run by the judge image's `python3` (`spot_restore`).
_JUDGE_PY = templates.load('kluster.components.apps', _JUDGE_SCRIPT)
#: What SQLite writes beside a database it holds open, which a copy restores
#: with it: the write-ahead log, which it replays, and the rollback journal.
_SQLITE_SIBLINGS = ('-wal', '-journal')
#: The volumes of a spot-restore's own, beside the workload's, under a prefix
#: no workload's volume carries: the copy before, the restic cache, each
#: restic container's `/tmp`, and the judge's script.
_BEFORE_VOLUME = 'spot-restore-before'
_CACHE_VOLUME = 'spot-restore-cache'
_TMP_VOLUME = 'spot-restore-tmp'
_JUDGE_VOLUME = 'spot-restore-judge'
#: The refusal of an empty restore, run by the mover image's shell: VolSync's
#: script restores nothing and exits 0 from a repository with no snapshot, so
#: a directory left empty is a repository with no copy.
_REFUSE_EMPTY = (
    f'if [ -z "$(ls -A {_MOVER_DATA})" ]; then '
    f"echo 'failed: no copy: the newest copy restored nothing into {_MOVER_DATA}'; exit 1; fi; "
    "echo 'a copy restored'"
)
#: The check of the repository, by the mover image's own restic, over the
#: cache the restore filled (`restic check`, restic 0.18.1).
_CHECK = ('restic', 'check', '--with-cache')
#: The kubelet's defaults for a probe's period, in seconds, and for the tries
#: it fails before the kubelet gives up on it.
_PROBE_PERIOD = 10
_PROBE_FAILURES = 3
#: The resources a drill's container keeps of its workload container's: its
#: memory and CPU, and no device.
_UNDEVICED = frozenset({'cpu', 'memory'})


@dataclass(frozen=True)
class Off:
    """A claim that nothing backs up, and why: the decision on record."""

    reason: str


def off(reason: str) -> Off:
    """No backup for a claim, with the reason, which is refused empty."""
    if not reason.strip():
        raise ValueError('a claim that nothing backs up says why: `off` takes a reason')
    return Off(reason)


class Engine(StrEnum):
    """The engine of an embedded database a backed claim declares: one its spot-restore reads with the engine's own check."""

    SQLITE = 'sqlite'


@dataclass(frozen=True)
class Database:
    """An embedded database a backed claim holds that its application can start on torn (cluster/storage.md §3.1): its engine and where it is.

    `path` is relative to the claim's root, the same path the component
    configures its application with, and `.` for the root itself. A SQLite
    `path` may be a directory, which stands for every file under it that
    carries SQLite's header.
    """

    engine: Engine
    path: str


@dataclass(frozen=True)
class Destination:
    """An address and a TCP port a workload's start reaches beyond its claim, and why.

    A backed claim declares each one without which its workload cannot become
    ready (`backed`'s `start_needs`), and its drill's allow admits it beside
    the bucket's endpoint and the cluster's DNS, so that the application
    starts on the restored copy. The drill's pod holds its workload's
    Secrets, so a destination is one more place they reach while it runs
    (cluster/security-audit.md). Refused on a port no socket listens on, and
    with no reason.
    """

    address: IPv4Address | IPv6Address
    port: int
    reason: str

    def __post_init__(self) -> None:
        if not 1 <= self.port <= 65535:
            raise ValueError(f'the destination {self.address} is on port {self.port}, which no socket listens on')
        if not self.reason.strip():
            raise ValueError(f'the destination {self.address} says why the start needs it, and its reason is empty')


@dataclass(frozen=True)
class SpotRestoreImages:
    """The two images a backed claim's spot-restore runs, as `database` takes its drill's."""

    mover: ImagePin
    """VolSync's own restic mover, the image the chart runs every restic mover in (`versions:image-volsync-mover`)."""
    judge: ImagePin
    """The judge's interpreter, which holds no bucket credential (`versions:image-volume-judge`)."""


@dataclass(frozen=True)
class Backed:
    """A claim backed up under a retention class: the writer key its repository Secret carries, what its drill reads, and its drill's images."""

    retention: conventions.RetentionClass
    writer_key: Ciphertext
    """The ciphertext of the namespace's sealed writer key of the VolSync family, as the program read it."""
    databases: tuple[Database, ...]
    """The SQLite databases the claim holds, which its spot-restore's judge opens; none for a claim that holds none."""
    images: SpotRestoreImages
    bytes_alone: str | None
    """Why the claim's drill reads the bytes alone, its workload starting nowhere but beside what it needs; none where its drill starts it."""
    start_needs: tuple[Destination, ...]
    """What the workload's start reaches beyond its claim, which the drill's allow admits."""


#: What a database's path may not carry: VolSync's script hands the drill's
#: restore options to restic split on whitespace and unquoted, so a blank
#: splits a path and a glob character is expanded by the shell.
_UNCARRIED = frozenset(' \t\n*?[]\\')


def backed(
    retention: conventions.RetentionClass,
    writer_key: Ciphertext,
    *,
    databases: Sequence[Database],
    images: SpotRestoreImages,
    bytes_alone: str | None = None,
    start_needs: Sequence[Destination] = (),
) -> Backed:
    """A backup under `retention`, written with `writer_key`, holding `databases`, drilled in `images`.

    The claim's drill starts the workload's own pod on the restored copy,
    which `Claim.pod` renders it from, unless `bytes_alone` gives the reason
    the workload cannot become ready there, alone, and the drill reads the
    bytes alone (cluster/storage.md §3.1). `start_needs` are the destinations
    without which the workload's start does not become ready, which the
    drill's allow admits beside the bucket's endpoint and the cluster's DNS.

    Refused:

    -   a database whose path is not one under the claim's root the drill can
        name: absolute, climbing out with `..`, or carrying a blank or a glob
        character;
    -   a `bytes_alone` that is empty, as `off`'s reason is;
    -   a `bytes_alone` beside a database, since a claim whose application the
        drill does not start holds no embedded database, or beside a
        destination, since no start reaches it.

    `databases` is required, and empty for a claim that holds none, so that
    each backed claim states what its drill reads.
    """
    if bytes_alone is not None:
        if not bytes_alone.strip():
            raise ValueError(
                f'a claim under {retention.name!r} whose drill reads the bytes alone says why: `bytes_alone` takes a '
                'reason'
            )
        if databases or start_needs:
            raise ValueError(
                f'a claim under {retention.name!r} whose drill reads the bytes alone starts no application, so it '
                'holds no embedded database and its start reaches nothing'
            )
    declared: list[Database] = []
    for database in databases:
        path = PurePosixPath(database.path)
        given = database.path
        if path.is_absolute() or '..' in path.parts or not given or _UNCARRIED & set(given):
            raise ValueError(
                f'a {database.engine} database under {retention.name!r} names {given!r}, and a database '
                "is at a path under its claim's root, with no blank and no glob character"
            )
        declared.append(Database(database.engine, str(path)))
    return Backed(retention, writer_key, tuple(declared), images, bytes_alone, tuple(start_needs))


def claim_name(name: str, generation: int) -> str:
    """The name of a claim of one generation, which its restic source shares."""
    return f'{name}-g{generation}'


@dataclass(frozen=True)
class Move:
    """What a copy adds: the claim being copied, and the source and destination that copy it."""

    copied: k8s.core.v1.PersistentVolumeClaim
    source: crds.volsync.v1alpha1.ReplicationSource
    destination: crds.volsync.v1alpha1.ReplicationDestination


@dataclass(frozen=True)
class Seeding:
    """A copy into the claim from data the cluster does not own: the NAS claim it reads, and one pass of it.

    A pass is asked for by its tag, which the source and the destination
    carry as `trigger.manual`. VolSync records, when a pass ends, the tag the
    spec holds at that moment, not the one the pass started under, so the tag
    of a waited pass is set only while the pass before it is idle, and every
    tag is one the pair has not yet recorded: a recorded tag asks for no pass,
    and the wait on it would pass on the data already there (storage.md §3.1).
    """

    source: NasClaim
    tag: str
    """The pass's `trigger.manual`."""
    waited: bool
    """Whether the apply waits for the pass, through the source's `lastManualSync`."""


@dataclass(frozen=True)
class Seed:
    """What a seed adds: the source on the NAS claim and the destination into the claim."""

    source: crds.volsync.v1alpha1.ReplicationSource
    destination: crds.volsync.v1alpha1.ReplicationDestination


def spot_restore_job(namespace: str, name: str) -> ScheduledJob:
    """A backed claim's spot-restore as the scheduled-job family reads it: its CronJob, its cadence, its deadlines and its playbook."""
    return ScheduledJob(
        alert='VolumeSpotRestore',
        namespace=namespace,
        cronjob=f'{name}{SPOT_RESTORE_SUFFIX}',
        period=conventions.SPOT_RESTORE_PERIOD,
        deadline=_SPOT_RESTORE_DEADLINE,
        starting_deadline=_SPOT_RESTORE_STARTING_DEADLINE,
        playbook=SPOT_RESTORE_PLAYBOOK,
    )


@dataclass(frozen=True)
class _Drill:
    """What a backed claim's drill is rendered from beside the pod `Claim.pod` is handed: what `claim` was."""

    resource_name: str
    name: str
    """The claim's base name, which its repository, its Secret and its drill's objects are named by."""
    size: int
    backing: Backed
    namespace: str
    repository: crds.bitnami.v1alpha1.SealedSecret
    opts: pulumi.ResourceOptions | None


@dataclass(frozen=True)
class Claim:
    """What `claim` emitted.

    `name` is the claim the workload mounts, which is `claim`'s: of the new
    generation during a copy, whose workload is scaled to zero.
    """

    name: str
    claim: k8s.core.v1.PersistentVolumeClaim
    sources: tuple[crds.volsync.v1alpha1.ReplicationSource, ...]
    """The restic sources: the claim's own, or during a copy the one of the claim being copied."""
    password: random.RandomPassword | None
    repository: crds.bitnami.v1alpha1.SealedSecret | None
    move: Move | None
    seed: Seed | None
    movers: crds.cilium.v2.CiliumNetworkPolicy | None
    """The allow for the movers' traffic, emitted wherever a mover is: a restic source, a move's pair or a seed's."""
    drill: _Drill | None
    """What `pod` renders the claim's weekly drill from, for every claim under a class; none under `off`."""
    uid: int
    """The user the workload runs as, and the group its pod gives the claim's root to, which its movers share."""
    constraints: Constraints
    """What the workload's pod states: the constraints `claim` was handed, with the claim's hold composed in."""
    pod_annotations: Mapping[str, str]
    """What the workload's pod carries in its metadata for the claim: a `local-path` claim's blockio class, or nothing."""

    def pod(
        self,
        *,
        volume: str,
        labels: Mapping[str, str],
        containers: Sequence[k8s.core.v1.ContainerArgs],
        volumes: Sequence[k8s.core.v1.VolumeArgs | Claim],
        init_containers: Sequence[k8s.core.v1.ContainerArgs] | None = None,
        group: int | None = None,
        automount_service_account_token: bool | None = None,
        enable_service_links: bool | None = None,
        host_aliases: Sequence[k8s.core.v1.HostAliasArgs] | None = None,
        resource_claims: Sequence[k8s.core.v1.PodResourceClaimArgs] | None = None,
    ) -> k8s.core.v1.PodTemplateSpecArgs:
        """The template of the workload's pod that mounts the claim: what the workload writes of its own, and what the claim makes it carry.

        The claim makes the pod carry four things. Its volume is named
        `volume` and stands in `volumes`, the pod's volumes in their order,
        where the `Claim` itself does. Its placement is `constraints`, the
        hold that keeps the pod to the claim's node composed in. Its
        metadata carries `pod_annotations` beside `labels`. Its security
        context is `restricted_pod`'s, running as `uid`, in `group` where
        one is named, and with `uid` as the `fsGroup` the claim's root
        opens to, which the claim's movers state too (cluster/storage.md
        §2). The rest of the pod is passed on as it is given: `containers`
        and `init_containers`, the other volumes, and the fields
        `k8s.core.v1.PodSpecArgs` takes under the same names.

        The fields it passes on are named one by one rather than taken as
        free keyword arguments: the call stays strictly typed, and a pod
        field reaches the template only once the call names it.

        **A backed claim's drill is rendered from the same arguments**, so
        the drill is always of the pod that runs: the workload's containers
        start on the restored copy as sidecars, each held until its
        readiness probe passes, unless the claim's drill reads the bytes
        alone (`backed`, `_spot_restore`). So the call is made once for a
        backed claim, by the one pod that mounts it.

        Refused unless `volumes` holds this `Claim` exactly once and no
        other `Claim`: the call writes one claim's volume, and the pod's
        other volumes are the workload's to write. A backed claim's pod is
        refused where none of its `containers` declares a readiness probe,
        unless the claim declares that its drill reads the bytes alone: the
        drill would read such a workload as ready the moment it runs.
        """
        if sum(it is self for it in volumes) != 1 or any(isinstance(it, Claim) and it is not self for it in volumes):
            raise ValueError(
                f'the pod that mounts {self.name!r} lists its volumes with that claim standing once where its own '
                'goes, and no other claim'
            )
        if self.drill is not None:
            _spot_restore(
                self.drill,
                uid=self.uid,
                group=group,
                volume=volume,
                containers=containers,
                init_containers=init_containers or (),
                volumes=[it for it in volumes if not isinstance(it, Claim)],
                enable_service_links=enable_service_links,
                host_aliases=host_aliases,
            )
        mounted = k8s.core.v1.VolumeArgs(
            name=volume,
            persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                claim_name=self.claim.metadata.name
            ),
        )
        return k8s.core.v1.PodTemplateSpecArgs(
            metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(labels), annotations=dict(self.pod_annotations)),
            spec=k8s.core.v1.PodSpecArgs(
                automount_service_account_token=automount_service_account_token,
                enable_service_links=enable_service_links,
                **self.constraints.pod_fields(),
                host_aliases=host_aliases,
                resource_claims=resource_claims,
                security_context=restricted_pod(self.uid, group=group, fs_group=self.uid),
                init_containers=init_containers,
                containers=containers,
                volumes=[mounted if isinstance(it, Claim) else it for it in volumes],
            ),
        )


def claim(
    resource_name: str,
    name: str,
    size: int,
    retention: Backed | Off,
    *,
    namespace: str,
    uid: int,
    constraints: Constraints,
    generation: int = 0,
    moving_to: Mapping[str, str] | None = None,
    stopped: Mapping[str, str] | None = None,
    seeded_from: Seeding | None = None,
    storage_class: str = conventions.SC_LOCAL_PATH,
    protect: bool = False,
    opts: pulumi.ResourceOptions | None = None,
) -> Claim:
    """A claim on a node, backed up by its retention class or `off`, and moved or seeded when it is asked to.

    Under a class it emits, beside the claim, the restic source, the password
    generated in state and the repository Secret, and the claim's weekly
    spot-restore is rendered by `Claim.pod` from the pod that mounts it;
    under `off`, the claim alone.
    With `moving_to` it is the copy of a move instead: the claim of the
    generation before, the claim of this one, and the `rsync-tls` pair from the
    one to the other. With `seeded_from` it adds the `rsync-tls` pair from a
    NAS claim into this one. Every claim with a mover emits the allow for the
    movers' traffic.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The base name, which the claim's of each generation, the
        repository's path and its Secret are derived from.
    :param size: The claim's size, in GiB.
    :param retention: `backed(<class>, <key>, databases=…, images=…)`, with
        `bytes_alone` or `start_needs` where the drill takes them, or
        `off('<reason>')`. Under
        `backed`, the key is the ciphertext of the namespace's sealed writer
        key, as the program read it, sealed namespace-wide so that it opens
        under the repository Secret's name
        (`kluster.lib.k8s.sealed_ciphertext`). The class and the key are one
        value because each is correct only with the other: a claim under a
        class with no key, and a claim under `off` with one, do not
        type-check. `off` has no writer scope, so a namespace's `volsync`
        family is minted only where a claim of it is under a class
        (`conventions.backup.BACKED_NAMESPACES`), and the key a namespace
        whose claims are all `off` could hand is one of another family. A
        move changes neither: its pair copies over `rsync-tls` with the key
        VolSync generates for it (`_pair`), and reaches no bucket, so a
        moving claim takes what its retention does.
    :param namespace: The application's namespace, which the repository's
        path is under; the caller's `opts` carries the dependency on the
        Namespace resource, since this is a plain name.
    :param uid: The user the workload runs as, and so every mover, which has
        to read and write the data as the workload does; the mover's group
        and its volumes' group take the same number. The claim's root opens
        to the `fsGroup` of the pod that mounts it alone (cluster/storage.md
        §2), so the pod that mounts the claim states this number as its
        `fs_group`, which `Claim.pod` writes
        (`kluster.lib.k8s.restricted_pod`), and the workload and its movers
        give the volume to one group.
    :param constraints: Every node constraint the workload is under: a pod
        that mounts a `nas_claim` beside this claim states its home site
        (`NasClaim.constraints`), a pod that mounts a second claim hands
        it the first's (`<first>.constraints`), and a pod that requests a
        device hands it the device's hold (`kluster.components.apps.GPU_HOLD`).
        Every restic mover of the claim carries their node affinity with the
        label of the nodes that offer each device
        (`Constraints.binder_requirements`), so that it binds the claim only on
        a node they admit. The `Claim` records them with its own hold
        composed in, and the workload's pod states them from there, so the
        two are one value. A backed claim handed the constraints of another
        backed claim, or of a node volume's claim, is refused: its mover
        could bind it on another node than the other claim's. During a copy
        they are the workload's on the claim being copied: the workload moves
        to the target in the finish. The copy's destination, under any
        retention, binds the new claim, and carries the same requirements
        beside `moving_to`; the `Claim` records them in the claim's hold, so
        a constraint composed onto its constraints afterwards that they
        leave out is refused, and so is a claim moved beside a second claim
        on a node of its pod, whichever of the two is made first.
    :param generation: The claim's generation, raised by one for each move.
        The repository is the same across moves.
    :param moving_to: The node labels the new generation's claim is made on,
        which the destination's mover selects beside the binder requirements
        of `constraints`; set for the copy alone. A label those requirements
        fix to another value is refused.
    :param stopped: The match labels of the workload's pod selector, the
        value its `spec.selector.match_labels` is built from; required with
        `moving_to`, and refused empty, which would select every pod of the
        namespace. The copy's source carries a required pod anti-affinity
        against them on the node's hostname, so its mover is placed on the
        old claim's node only once no pod of the workload is there, a
        terminating one included: the copy reads the claim after the pods
        have written their shutdown, not merely after the apply that scales
        the workload down.
    :param seeded_from: The NAS claim the claim is filled from, and the pass
        asked for (`Seeding`). Admitted only into a node volume's claim, under
        `off`, without `moving_to`, and with a tag that is not empty, which
        VolSync would read as no trigger at all and sync in a loop. The pair is
        named after the claim's generation (`<name>-seed-g<generation>`), its
        destination states no affinity, since the claim's class places it, and
        its source none either, since the NAS volume's node affinity places
        it. The claim, its hold and the `Claim`'s constraints are what the same
        call renders without it.
    :param storage_class: `local-path`, or a node volume's class.
    :param protect: Whether a claim is protected: a precious claim, and a node
        volume's, whose class retains its data (storage.md §3.3). A protected
        claim of the generation before is unprotected by a merge of its own
        ahead of the finish.
    """
    if size < 1:
        raise ValueError(f'{resource_name}: a claim is at least 1 GiB, and {name!r} asks for {size}')
    _seed(resource_name, name, generation, storage_class, retention, moving_to, seeded_from)
    copy = _copy(resource_name, name, generation, moving_to, stopped, constraints.binder_requirements)
    backing = retention if isinstance(retention, Backed) else None

    backed = backing is not None
    mover = constraints.binder_requirements if backed else ()
    try:
        held = constraints & claim_hold(
            f'its claim {claim_name(name, generation)!r}',
            storage_class,
            backed=backed,
            # The claim the pod mounts during a copy is the new one, which the
            # destination binds, held to what `_copy` gave it.
            binder_held_to=mover if copy is None else copy[0],
            moving=copy is not None,
        )
    except (TwoBackedVolumes, BackedVolumeBesideNodeVolume, MovingVolumeBesideVolume) as refused:
        raise type(refused)(f'{resource_name}: {refused}') from None
    affinity = _mover_affinity(mover) if backed else None

    child = pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(protect=protect))
    target = _claim(resource_name, name, generation, size, storage_class, namespace=namespace, opts=child)

    sources: list[crds.volsync.v1alpha1.ReplicationSource] = []
    password: random.RandomPassword | None = None
    repository: crds.bitnami.v1alpha1.SealedSecret | None = None
    move: Move | None = None

    if backing is not None:
        password = random.RandomPassword(
            f'{resource_name}-restic-password',
            length=64,
            # A Go template carries it in the SealedSecret, so it holds nothing
            # a template would read as an action.
            special=False,
            # The repository's only key, escrowed nowhere (credentials.md §3):
            # a new one would leave every snapshot taken so far unopened.
            opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(protect=True)),
        )
        repository = _repository(
            resource_name,
            name,
            namespace=namespace,
            password=password,
            writer_key=backing.writer_key,
            opts=opts,
        )

    if copy is not None:
        requirements, repelled = copy
        # The claim that holds the data, as it was made: this call's size and
        # class are the new claim's, and a class changed here would otherwise
        # replace this one, which empties it.
        as_made = pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(ignore_changes=['spec']))
        copied = _claim(resource_name, name, generation - 1, size, storage_class, namespace=namespace, opts=as_made)
        source, destination = _pair(
            f'{resource_name}-move-g{generation}',
            _move_name(name, generation),
            name,
            source_claim=claim_name(name, generation - 1),
            destination_claim=claim_name(name, generation),
            tag=f'copy-g{generation}',
            timeout=copy_timeout(size),
            namespace=namespace,
            uid=uid,
            requirements=requirements,
            repelled=repelled,
            claims=(copied, target),
            opts=opts,
        )
        move = Move(copied=copied, source=source, destination=destination)
        # The copied claim keeps its own source until the finish removes both:
        # a source on the new claim would back up a claim the copy has not
        # filled, on its first reconcile.
        if backing is not None:
            sources.append(
                _restic(
                    resource_name,
                    name,
                    generation - 1,
                    backing.retention,
                    namespace=namespace,
                    uid=uid,
                    affinity=affinity,
                    opts=opts,
                )
            )
    elif backing is not None:
        sources.append(
            _restic(
                resource_name,
                name,
                generation,
                backing.retention,
                namespace=namespace,
                uid=uid,
                affinity=affinity,
                opts=opts,
            )
        )

    seed: Seed | None = None
    if seeded_from is not None:
        source, destination = _pair(
            f'{resource_name}-seed-g{generation}',
            _seed_name(name, generation),
            name,
            source_claim=seeded_from.source.claim.metadata.name,
            destination_claim=claim_name(name, generation),
            tag=seeded_from.tag,
            timeout=copy_timeout(size) if seeded_from.waited else None,
            namespace=namespace,
            uid=uid,
            requirements=(),
            repelled=None,
            claims=(target, seeded_from.source.claim),
            opts=opts,
        )
        seed = Seed(source=source, destination=destination)

    # By definition rather than by list: wherever a mover is rendered, and to
    # the bucket where a restic one is.
    movers = (
        _movers(resource_name, name, namespace=namespace, bucket=bool(sources), opts=opts)
        if sources or move is not None or seed is not None
        else None
    )
    drill = (
        _Drill(resource_name, name, size, backing, namespace, repository, opts)
        if backing is not None and repository is not None
        else None
    )
    return Claim(
        name=claim_name(name, generation),
        claim=target,
        sources=tuple(sources),
        password=password,
        repository=repository,
        move=move,
        seed=seed,
        movers=movers,
        drill=drill,
        uid=uid,
        constraints=held,
        pod_annotations=writer_annotations(storage_class),
    )


def claim_hold(
    what: str,
    storage_class: str,
    *,
    backed: bool,
    binder_held_to: tuple[NodeRequirement, ...] = (),
    moving: bool = False,
) -> Constraints:
    """The hold of a pod to the node a claim of `storage_class` is bound on, saying `what` the claim is.

    The new claim of a move's copy, `moving`, is bound by the copy's
    destination (`Keeper.MOVING_VOLUME`), whatever its class and retention.
    Otherwise, a node volume's claim is on its node before any pod is placed
    (`Keeper.NODE_VOLUME`), and a `local-path` claim binds on the node its
    first consumer is placed on: the pod's, or, for a backed claim, a restic
    mover's (`Keeper.BACKED_VOLUME`), since VolSync places a mover of a
    claim no running pod uses wherever its own affinity admits. The hold of
    a claim with a binder records `binder_held_to`, the requirements the
    binder carries, so a constraint whose requirement they leave out is
    refused beside it (`kluster.lib.k8s.Constraints`).
    """
    if moving:
        return kept(
            Keeper.MOVING_VOLUME,
            f"{what} is bound on the node its copy's destination is placed on",
            binder_held_to=binder_held_to,
        )
    if storage_class != conventions.SC_LOCAL_PATH:
        return kept(Keeper.NODE_VOLUME, f'{what} is on the node its node volume is attached to')
    if backed:
        return kept(
            Keeper.BACKED_VOLUME,
            f'{what} is bound on the node it or its mover is first placed on',
            binder_held_to=binder_held_to,
        )
    return kept(Keeper.VOLUME, f'{what} is bound on the node it is first placed on')


def _copy(
    resource_name: str,
    name: str,
    generation: int,
    moving_to: Mapping[str, str] | None,
    stopped: Mapping[str, str] | None,
    binder: tuple[NodeRequirement, ...],
) -> tuple[tuple[NodeRequirement, ...], Mapping[str, str]] | None:
    """What a copy's destination requires of its node and the labels of the pods its source waits out, refused where a copy cannot be made.

    The destination binds the new claim, so it is held as every binder of
    the claim is, to `binder`, the workload's binder requirements, and to
    `moving_to` beside them. Taken together, `moving_to` narrows the nodes
    the workload admits, which is the move: a disk label, a node by name.
    A `moving_to` that sets a label of `binder` to another value narrows
    them to none, and a destination no node admits is never scheduled,
    which the apply would wait out to the copy's timeout; so that one case
    is refused here. So is a copy handed no labels of the workload's pods,
    or an empty set of them, which selects every pod of the namespace and
    would hold the source off the claim's node until the copy's timeout.
    """
    if moving_to is None:
        return None
    if generation < 1:
        raise ValueError(f'{resource_name}: a move raises the generation, and {name!r} is at generation 0')
    if not moving_to:
        raise ValueError(f'{resource_name}: a move names the node labels it moves {name!r} to')
    if not stopped:
        raise ValueError(
            f"{resource_name}: a move waits out the pods of {name!r}'s workload, and is handed no labels of them"
        )
    contrary = [
        f'{it.key}={moving_to[it.key]} where its workload requires {it.value}'
        for it in binder
        if it.key in moving_to and moving_to[it.key] != it.value
    ]
    if contrary:
        raise ValueError(
            f'{resource_name}: {name!r} is moved to {"; ".join(contrary)}, so no node admits the destination '
            'that binds its new claim'
        )
    _refuse_long_service(resource_name, f'the copy of {name!r}', _move_name(name, generation))
    target = tuple(NodeRequirement(key, value) for key, value in sorted(moving_to.items()))
    return tuple(dict.fromkeys((*binder, *target))), dict(stopped)


def _seed(
    resource_name: str,
    name: str,
    generation: int,
    storage_class: str,
    retention: Backed | Off,
    moving_to: Mapping[str, str] | None,
    seeding: Seeding | None,
) -> None:
    """Refuse a seed where it cannot be made: anywhere but a node volume's claim, under `off`, that is not moving.

    On `local-path` the destination, the claim's first consumer, would bind
    the claim wherever it landed, in the workload's stead; a node volume's
    class places the claim through its allowed topology, so being first
    decides nothing there. A restic source syncs on its first reconcile, so
    it would keep a snapshot of the half-filled claim for its class's whole
    retention. A move is a second copy into the claim at the same time. And
    an empty tag with no schedule is VolSync's `noTrigger`, which syncs again
    as soon as each sync ends.
    """
    if seeding is None:
        return
    if storage_class == conventions.SC_LOCAL_PATH:
        raise ValueError(
            f"{resource_name}: a seed fills a node volume's claim, and {name!r} is on {storage_class!r}, where the "
            "seed's destination would bind it wherever it landed"
        )
    if isinstance(retention, Backed):
        raise ValueError(
            f'{resource_name}: a seed fills a claim nothing backs up, and {name!r} is under {retention.retention.name!r}, '
            'whose source would back the half-filled claim up on its first reconcile'
        )
    if moving_to is not None:
        raise ValueError(f'{resource_name}: {name!r} is seeded and moved at once, two copies into one claim')
    if not seeding.tag:
        raise ValueError(
            f"{resource_name}: the seed of {name!r} names its pass by a tag, and an empty one is VolSync's "
            'trigger-less sync, which runs again as soon as it ends'
        )
    _refuse_long_service(resource_name, f'the seed of {name!r}', _seed_name(name, generation))


def _refuse_long_service(resource_name: str, what: str, pair: str) -> None:
    """Refuse a pair whose destination's Service would be named past what a name may have."""
    service = _destination_service(pair)
    if len(service) > _NAME_LIMIT:
        raise ValueError(
            f'{resource_name}: {what} would be served as {service!r}, past the {_NAME_LIMIT} characters '
            'a name may have, which VolSync then replaces with a hash the source cannot name'
        )


#: The longest name an object VolSync names after its owner may have before
#: VolSync replaces it with a hash: a Service's, a DNS label.
_NAME_LIMIT = 63


def _move_name(name: str, generation: int) -> str:
    """The one name of a move's source and destination."""
    return f'{name}-move-g{generation}'


def _seed_name(name: str, generation: int) -> str:
    """The one name of a seed's source and destination, after the claim's generation, which a seed leaves as it is."""
    return f'{name}-seed-g{generation}'


def _destination_service(pair: str) -> str:
    """The Service VolSync serves an `rsync-tls` destination at, named after it."""
    return f'volsync-rsync-tls-dst-{pair}'


def _claim(
    resource_name: str,
    name: str,
    generation: int,
    size: int,
    storage_class: str,
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> k8s.core.v1.PersistentVolumeClaim:
    return k8s.core.v1.PersistentVolumeClaim(
        f'{resource_name}-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=claim_name(name, generation), namespace=namespace),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=['ReadWriteOnce'],
            storage_class_name=storage_class,
            resources=k8s.core.v1.VolumeResourceRequirementsArgs(requests={'storage': f'{size}Gi'}),
        ),
        opts=opts,
    )


def _repository_url(namespace: str, name: str) -> str:
    """The repository of a claim's base name: the bucket's S3 endpoint, the bucket and the path."""
    endpoint = conventions.B2_ACCOUNT.s3_endpoint
    path = conventions.volsync_repo_path(namespace, name)
    return f's3:{endpoint}/{conventions.BUCKET_BACKUP}/{path}'


def _repository(
    resource_name: str,
    name: str,
    *,
    namespace: str,
    password: random.RandomPassword,
    writer_key: Ciphertext,
    opts: pulumi.ResourceOptions | None,
) -> crds.bitnami.v1alpha1.SealedSecret:
    """The repository Secret: the namespace's writer key, sealed, with the repository and its password in the template.

    Named for the claim rather than for the value's row, so it is declared
    here rather than through `kluster.lib.k8s.sealed_value`; `writer_key` is
    refused unless it was read for the namespace's VolSync row
    (`Ciphertext.of`).
    """
    return sealed_secret(
        f'{resource_name}-restic',
        name=name,
        namespace=namespace,
        encrypted_data=writer_key.of(conventions.sealed.writer_key(namespace, conventions.BackupFamily.VOLSYNC)),
        template=SecretTemplate(
            data={
                'RESTIC_REPOSITORY': _repository_url(namespace, name),
                'RESTIC_PASSWORD': password.result,
            }
        ),
        scope=SealingScope.NAMESPACE_WIDE,
        opts=opts,
    )


def _security_context(cls: Any, seccomp: Any, uid: int) -> Any:
    """A VolSync mover's pod security context, which `restricted` admits, as the workload's user, in the workload's `fsGroup`.

    `restricted_pod`'s fields, in the mover's own type: each of VolSync's
    resources declares its own class for it, which `restricted_pod` does not
    build. Its `fsGroup` opens the claim's root to the mover, and the root of
    the restic cache VolSync makes for it, a claim nothing of ours reaches but
    the mover's pod (cluster/storage.md §2).
    """
    return cls(
        run_as_user=uid,
        run_as_group=uid,
        fs_group=uid,
        fs_group_change_policy='OnRootMismatch',
        run_as_non_root=True,
        seccomp_profile=seccomp(type='RuntimeDefault'),
    )


def _resources(cls: Any) -> Any:
    return cls(**MOVER_RESOURCES.rendered())


def _restic(
    resource_name: str,
    name: str,
    generation: int,
    retention: conventions.RetentionClass,
    *,
    namespace: str,
    uid: int,
    affinity: crds.volsync.v1alpha1.ReplicationSourceSpecResticMoverAffinityArgs | None,
    opts: pulumi.ResourceOptions | None,
) -> crds.volsync.v1alpha1.ReplicationSource:
    """A claim's restic source, scheduled by its class, to the repository of its base name, its mover held by `affinity`."""
    v = crds.volsync.v1alpha1
    return v.ReplicationSource(
        f'{resource_name}-restic-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=claim_name(name, generation), namespace=namespace, labels={conventions.RETENTION_LABEL: retention.name}
        ),
        spec=v.ReplicationSourceSpecArgs(
            source_pvc=claim_name(name, generation),
            trigger=v.ReplicationSourceSpecTriggerArgs(schedule=retention.schedule),
            restic=v.ReplicationSourceSpecResticArgs(
                repository=name,
                copy_method='Direct',
                retain=v.ReplicationSourceSpecResticRetainArgs(
                    hourly=retention.hourly,
                    daily=retention.daily,
                    weekly=retention.weekly,
                    monthly=retention.monthly,
                ),
                mover_security_context=_security_context(
                    v.ReplicationSourceSpecResticMoverSecurityContextArgs,
                    v.ReplicationSourceSpecResticMoverSecurityContextSeccompProfileArgs,
                    uid,
                ),
                mover_resources=_resources(v.ReplicationSourceSpecResticMoverResourcesArgs),
                mover_pod_labels={MOVER_LABEL: name},
                mover_affinity=affinity,
            ),
        ),
        opts=opts,
    )


def _mover_affinity(
    requirements: tuple[NodeRequirement, ...],
) -> crds.volsync.v1alpha1.ReplicationSourceSpecResticMoverAffinityArgs | None:
    """The restic mover's affinity: the requirements of a binder in the workload's stead, as one required term; none where there are none."""
    v = crds.volsync.v1alpha1
    if not requirements:
        return None
    return v.ReplicationSourceSpecResticMoverAffinityArgs(
        node_affinity=v.ReplicationSourceSpecResticMoverAffinityNodeAffinityArgs(
            required_during_scheduling_ignored_during_execution=v.ReplicationSourceSpecResticMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionArgs(
                node_selector_terms=[
                    v.ReplicationSourceSpecResticMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionNodeSelectorTermsArgs(
                        match_expressions=[
                            v.ReplicationSourceSpecResticMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionNodeSelectorTermsMatchExpressionsArgs(
                                key=it.key, operator='In', values=[it.value]
                            )
                            for it in requirements
                        ]
                    )
                ]
            )
        )
    )


def _spot_restore(
    drill: _Drill,
    *,
    uid: int,
    group: int | None,
    volume: str,
    containers: Sequence[k8s.core.v1.ContainerArgs],
    init_containers: Sequence[k8s.core.v1.ContainerArgs],
    volumes: Sequence[k8s.core.v1.VolumeArgs],
    enable_service_links: bool | None,
    host_aliases: Sequence[k8s.core.v1.HostAliasArgs] | None,
) -> None:
    """A backed claim's weekly drill, rendered from the pod that mounts it: its CronJob, its allow, its judge's ConfigMap where it has one, and its rules.

    The pod is the workload's, with what the drill forces changed
    (cluster/storage.md §3.1):

    -   the claim's volume, `volume`, is an `emptyDir` on the node's disk,
        bounded by the claim's declared size, which the newest copy is
        restored into, and every other claim the pod mounts is an empty
        `emptyDir`, so that a second instance writes to nothing the first
        owns;
    -   it carries `SPOT_RESTORE_LABEL` alone, so no Service routes to it and
        nothing written for the workload selects it, and the drill's allow
        (`_drill_allow`) is what it reaches;
    -   its containers request no device, and the pod states the drill's
        hold, at home at no held priority (`_SPOT_RESTORE_HOLD`, operations.md
        §4), whatever the workload's placement;
    -   each of `containers` runs as a sidecar whose startup probe is its
        readiness probe (`_started_when_ready`), with no other probe.

    Everything else is the workload's: its images, commands and arguments,
    its environment and the Secrets and ConfigMaps it names, `init_containers`
    in their order, its user and group, its memory and CPU, its host aliases.
    The repository Secret is in the environment of the restores and the
    check alone.

    The init containers run in order: the newest copy restored with
    `--verify` by VolSync's script, the refusal of an empty restore, where
    the claim declares a database the copy before's databases and the judge
    (`spot_restore`), the workload's init containers, and its containers as
    sidecars. The kubelet starts the pod's one regular container, `restic
    check --with-cache`, once every sidecar has started, and its exit is the
    Job's. A claim whose drill reads the bytes alone runs the restore, the
    refusal and the check. The hold's toleration keeps a run on the worker
    through an uplink that drops.

    Refused, before anything is registered, where none of `containers`
    declares a readiness probe and the claim's drill does not read the bytes
    alone.
    """
    backing = drill.backing
    alone = backing.bytes_alone is not None
    if not alone and not any(it.readiness_probe is not None for it in containers):
        raise ValueError(
            f'{drill.resource_name}: the pod that mounts {drill.name!r} declares no readiness probe, so its drill would '
            'read the workload as ready the moment it runs: a workload that cannot become ready alone declares '
            "`bytes_alone` on its claim's `backed`, with the reason"
        )
    name, namespace, opts = drill.name, drill.namespace, drill.opts
    job = spot_restore_job(namespace, name)
    resource = f'{drill.resource_name}-spot-restore'
    metadata = k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace)
    databases = backing.databases
    judge = (
        k8s.core.v1.ConfigMap(resource, metadata=metadata, data={_JUDGE_SCRIPT: _JUDGE_PY}, opts=opts)
        if databases
        else None
    )
    allow = _drill_allow(resource, name, backing.start_needs, namespace=namespace, opts=opts)

    def bounded(named: str, bound: str, medium: str | None = None) -> k8s.core.v1.VolumeArgs:
        return k8s.core.v1.VolumeArgs(
            name=named, empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(medium=medium, size_limit=bound)
        )

    own = [
        bounded(volume, f'{drill.size}Gi'),
        bounded(_CACHE_VOLUME, f'{_CACHE_SIZE_MIB}Mi'),
        bounded(_TMP_VOLUME, f'{_TMP_SIZE_MIB}Mi', 'Memory'),
    ]
    if databases:
        own += [
            bounded(_BEFORE_VOLUME, f'{drill.size}Gi'),
            k8s.core.v1.VolumeArgs(
                name=_JUDGE_VOLUME,
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=job.cronjob, default_mode=0o444),
            ),
        ]
    # The container context VolSync gives its restic mover, `privileged=False`
    # included, which `restricted_container` does not set: the restores run as
    # that mover does, and the refusal, the judge and the check as they do.
    hardened = k8s.core.v1.SecurityContextArgs(
        allow_privilege_escalation=False,
        privileged=False,
        read_only_root_filesystem=True,
        capabilities=k8s.core.v1.CapabilitiesArgs(drop=['ALL']),
    )
    secret = [
        k8s.core.v1.EnvVarArgs(
            name=key,
            value_from=k8s.core.v1.EnvVarSourceArgs(
                secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=name, key=key)
            ),
        )
        for key in ('RESTIC_REPOSITORY', 'RESTIC_PASSWORD', *sorted(conventions.WRITER_KEY_FIELDS))
    ]
    restic_mounts = [
        k8s.core.v1.VolumeMountArgs(name=_CACHE_VOLUME, mount_path=_MOVER_CACHE),
        k8s.core.v1.VolumeMountArgs(name=_TMP_VOLUME, mount_path=_TMP),
    ]

    def restore(container: str, into: str, previous: int, options: str) -> k8s.core.v1.ContainerArgs:
        environment = {
            'DATA_DIR': _MOVER_DATA,
            'RESTIC_CACHE_DIR': _MOVER_CACHE,
            'RESTORE_AS_OF': '',
            'SELECT_PREVIOUS': str(previous),
            'RESTORE_OPTIONS': options,
            'PRIVILEGED_MOVER': '0',
        }
        return k8s.core.v1.ContainerArgs(
            name=container,
            image=str(backing.images.mover),
            command=[_MOVER_SCRIPT],
            args=['restore'],
            env=[*(k8s.core.v1.EnvVarArgs(name=key, value=value) for key, value in environment.items()), *secret],
            resources=MOVER_RESOURCES.requirements(),
            security_context=hardened,
            volume_mounts=[k8s.core.v1.VolumeMountArgs(name=into, mount_path=_MOVER_DATA), *restic_mounts],
        )

    refusal = k8s.core.v1.ContainerArgs(
        name='refuse-empty',
        image=str(backing.images.mover),
        command=['sh', '-c', _REFUSE_EMPTY],
        resources=MOVER_RESOURCES.requirements(),
        security_context=hardened,
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name=volume, mount_path=_MOVER_DATA, read_only=True)],
    )
    reader: list[k8s.core.v1.ContainerArgs] = []
    if databases:
        reader = [
            restore('restore-before', _BEFORE_VOLUME, 1, _includes(databases)),
            k8s.core.v1.ContainerArgs(
                name='sqlite-judge',
                image=str(backing.images.judge),
                command=[_JUDGE_PYTHON, f'{_JUDGE_DIR}/{_JUDGE_SCRIPT}'],
                env=[
                    k8s.core.v1.EnvVarArgs(name='LATEST', value=_JUDGE_LATEST),
                    k8s.core.v1.EnvVarArgs(name='BEFORE', value=_JUDGE_BEFORE),
                    k8s.core.v1.EnvVarArgs(name='DATABASES', value='\n'.join(it.path for it in databases)),
                ],
                resources=_JUDGE_RESOURCES.requirements(),
                security_context=hardened,
                volume_mounts=[
                    k8s.core.v1.VolumeMountArgs(name=volume, mount_path=_JUDGE_LATEST),
                    k8s.core.v1.VolumeMountArgs(name=_BEFORE_VOLUME, mount_path=_JUDGE_BEFORE),
                    k8s.core.v1.VolumeMountArgs(name=_JUDGE_VOLUME, mount_path=_JUDGE_DIR, read_only=True),
                    k8s.core.v1.VolumeMountArgs(name=_TMP_VOLUME, mount_path=_TMP),
                ],
            ),
        ]
    check = k8s.core.v1.ContainerArgs(
        name='check',
        image=str(backing.images.mover),
        command=list(_CHECK),
        env=[k8s.core.v1.EnvVarArgs(name='RESTIC_CACHE_DIR', value=_MOVER_CACHE), *secret],
        resources=MOVER_RESOURCES.requirements(),
        security_context=hardened,
        volume_mounts=restic_mounts,
    )
    application: list[k8s.core.v1.ContainerArgs] = (
        [] if alone else [*(_undeviced(it) for it in init_containers), *(_sidecar(it) for it in containers)]
    )
    pod = k8s.core.v1.PodSpecArgs(
        restart_policy='Never',
        # It reads the bucket, its own directories and what its workload
        # reads, and never Kubernetes.
        automount_service_account_token=False,
        enable_service_links=None if alone else enable_service_links,
        host_aliases=None if alone else host_aliases,
        affinity=_SPOT_RESTORE_HOLD.affinity,
        tolerations=_SPOT_RESTORE_HOLD.tolerations,
        security_context=restricted_pod(uid, group=group, fs_group=uid),
        init_containers=[
            restore('restore-latest', volume, 0, '--verify'),
            refusal,
            *reader,
            *application,
        ],
        containers=[check],
        volumes=[*own, *([] if alone else (_unclaimed(it) for it in volumes))],
    )
    starting = job.starting_deadline
    _ = k8s.batch.v1.CronJob(
        resource,
        metadata=metadata,
        spec=k8s.batch.v1.CronJobSpecArgs(
            schedule=backing.retention.spot_restore,
            concurrency_policy='Forbid',
            starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
            successful_jobs_history_limit=1,
            failed_jobs_history_limit=1,
            job_template=k8s.batch.v1.JobTemplateSpecArgs(
                spec=k8s.batch.v1.JobSpecArgs(
                    # A failed drill is reported, not retried behind the alert.
                    backoff_limit=0,
                    active_deadline_seconds=int(job.deadline.total_seconds()),
                    template=k8s.core.v1.PodTemplateSpecArgs(
                        metadata=k8s.meta.v1.ObjectMetaArgs(labels={SPOT_RESTORE_LABEL: name}),
                        spec=pod,
                    ),
                )
            ),
        ),
        opts=pulumi.ResourceOptions.merge(
            opts,
            pulumi.ResourceOptions(depends_on=[*([judge] if judge is not None else []), drill.repository, allow]),
        ),
    )
    _ = operator_object(
        resource,
        kind='VMRule',
        metadata=metadata,
        spec={'groups': [rule_group_spec(RuleGroup(job.cronjob, scheduled_job_rules(job)))]},
        opts=opts,
    )


def _seconds(value: object, default: int, what: str) -> int:
    """A probe's field as the kubelet reads it: `value`, or the kubelet's `default` where it is not set."""
    if value is None:
        return default
    if not isinstance(value, int):
        raise TypeError(f"a drill reads a probe's {what} as a number, and it is given {value!r}")
    return value


def _started_when_ready(container: k8s.core.v1.ContainerArgs) -> k8s.core.v1.ProbeArgs | None:
    """The startup probe a workload's container runs under in its drill: its readiness probe, until the start's budget runs out.

    The probe is the readiness probe's handler, initial delay, period and
    timeout. Its tries cover the budget the workload's own startup probe
    gives a start, its initial delay and its period times its tries, where
    the container declares one, and otherwise the drill's deadline, which
    ends a start that never comes. None for a container with no readiness
    probe, which the kubelet reads as started once it runs.
    """
    ready = container.readiness_probe
    if ready is None:
        return None
    if not isinstance(ready, k8s.core.v1.ProbeArgs):
        raise TypeError(f'a drill reads the readiness probe of {container.name!r} as written, and it is an output')
    started = container.startup_probe
    if started is None:
        budget = int(_SPOT_RESTORE_DEADLINE.total_seconds())
    elif isinstance(started, k8s.core.v1.ProbeArgs):
        budget = _seconds(started.initial_delay_seconds, 0, 'initial delay') + _seconds(
            started.period_seconds, _PROBE_PERIOD, 'period'
        ) * _seconds(started.failure_threshold, _PROBE_FAILURES, 'failure threshold')
    else:
        raise TypeError(f'a drill reads the startup probe of {container.name!r} as written, and it is an output')
    probe = copy.copy(ready)
    probe.failure_threshold = math.ceil(budget / _seconds(ready.period_seconds, _PROBE_PERIOD, 'period'))
    # A startup probe passes on one success, and carries no grace period of its own.
    probe.success_threshold = None
    probe.termination_grace_period_seconds = None
    return probe


def _undeviced(container: k8s.core.v1.ContainerArgs) -> k8s.core.v1.ContainerArgs:
    """A workload's container as its drill runs it: requesting its memory and CPU and no device."""
    resources = container.resources
    if resources is None:
        return container
    if not isinstance(resources, k8s.core.v1.ResourceRequirementsArgs):
        raise TypeError(f'a drill reads the resources of {container.name!r} as written, and they are an output')

    def kept(amounts: object) -> dict[str, Any] | None:
        if amounts is None:
            return None
        if not isinstance(amounts, Mapping):
            raise TypeError(f'a drill reads the resources of {container.name!r} as written, and they are an output')
        return {key: value for key, value in cast('Mapping[str, Any]', amounts).items() if key in _UNDEVICED}

    drilled = copy.copy(container)
    drilled.resources = k8s.core.v1.ResourceRequirementsArgs(
        limits=kept(resources.limits), requests=kept(resources.requests)
    )
    return drilled


def _sidecar(container: k8s.core.v1.ContainerArgs) -> k8s.core.v1.ContainerArgs:
    """A workload's container as its drill runs it: a sidecar, started once its readiness probe passes, requesting no device, under no other probe."""
    drilled = _undeviced(container)
    if drilled is container:
        drilled = copy.copy(container)
    drilled.restart_policy = 'Always'
    drilled.startup_probe = _started_when_ready(container)
    drilled.readiness_probe = None
    drilled.liveness_probe = None
    return drilled


def _unclaimed(volume: k8s.core.v1.VolumeArgs) -> k8s.core.v1.VolumeArgs:
    """A workload's volume as its drill mounts it: an empty `emptyDir` in the place of a claim, and anything else as it is."""
    if volume.persistent_volume_claim is None:
        return volume
    return k8s.core.v1.VolumeArgs(name=volume.name, empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs())


def _includes(databases: tuple[Database, ...]) -> str:
    """The restore options that restore `databases` alone from a copy, with SQLite's files beside each.

    VolSync's script restores a snapshot it took of `.` in the claim, whose
    paths start at its root, so each pattern is anchored there. A database
    at the root includes everything, so no include is named where one is.
    """
    if any(it.path == '.' for it in databases):
        return ''
    return ' '.join(f'--include /{it.path}{sibling}' for it in databases for sibling in ('', *_SQLITE_SIBLINGS))


def copy_timeout(size: int) -> int:
    """How long, in seconds, the apply waits for the copy of a claim of `size` GiB."""
    return _COPY_FLOOR + size * COPY_SECONDS_PER_GIB


def _pair(
    resource_name: str,
    pair: str,
    name: str,
    *,
    source_claim: pulumi.Input[str],
    destination_claim: str,
    tag: str,
    timeout: int | None,
    namespace: str,
    uid: int,
    requirements: tuple[NodeRequirement, ...],
    repelled: Mapping[str, str] | None,
    claims: tuple[pulumi.Resource, ...],
    opts: pulumi.ResourceOptions | None,
) -> tuple[crds.volsync.v1alpha1.ReplicationSource, crds.volsync.v1alpha1.ReplicationDestination]:
    """An `rsync-tls` pair from `source_claim` into `destination_claim`, both started by hand with `tag`.

    The two take one name, `pair`, so that the source finds the destination's
    Service and its generated key by it, and their movers carry the label of
    the claim's base name, `name`, which its allow selects. Both are applied
    after `claims`, and the source after the destination. With a `timeout`,
    the apply waits for the pass, through the source's `lastManualSync`, that
    long; with none, it waits for nothing. The destination's mover is held to
    `requirements`, as one required term, and to nothing where there are none.
    The source's mover is kept off every node that a pod carrying the labels
    of `repelled` is on, by one required pod anti-affinity term in its own
    namespace, and is held by nothing where `repelled` is `None`.
    """
    v = crds.volsync.v1alpha1
    affinity = (
        v.ReplicationDestinationSpecRsyncTLSMoverAffinityArgs(
            node_affinity=v.ReplicationDestinationSpecRsyncTLSMoverAffinityNodeAffinityArgs(
                required_during_scheduling_ignored_during_execution=v.ReplicationDestinationSpecRsyncTLSMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionArgs(
                    node_selector_terms=[
                        v.ReplicationDestinationSpecRsyncTLSMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionNodeSelectorTermsArgs(
                            match_expressions=[
                                v.ReplicationDestinationSpecRsyncTLSMoverAffinityNodeAffinityRequiredDuringSchedulingIgnoredDuringExecutionNodeSelectorTermsMatchExpressionsArgs(
                                    key=it.key, operator='In', values=[it.value]
                                )
                                for it in requirements
                            ]
                        )
                    ]
                )
            )
        )
        if requirements
        else None
    )
    # The scheduler counts every pod assigned to a node against the term,
    # whatever its deletion timestamp, until it reaches a terminal phase or
    # its object is gone; VolSync's own placement of a `Direct` mover beside
    # the claim's consumer takes a terminating pod as one to join.
    apart = (
        v.ReplicationSourceSpecRsyncTLSMoverAffinityArgs(
            pod_anti_affinity=v.ReplicationSourceSpecRsyncTLSMoverAffinityPodAntiAffinityArgs(
                required_during_scheduling_ignored_during_execution=[
                    v.ReplicationSourceSpecRsyncTLSMoverAffinityPodAntiAffinityRequiredDuringSchedulingIgnoredDuringExecutionArgs(
                        label_selector=v.ReplicationSourceSpecRsyncTLSMoverAffinityPodAntiAffinityRequiredDuringSchedulingIgnoredDuringExecutionLabelSelectorArgs(
                            match_labels=dict(repelled)
                        ),
                        topology_key=_HOSTNAME_LABEL,
                    )
                ]
            )
        )
        if repelled is not None
        else None
    )
    destination = v.ReplicationDestination(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=pair, namespace=namespace),
        spec=v.ReplicationDestinationSpecArgs(
            trigger=v.ReplicationDestinationSpecTriggerArgs(manual=tag),
            rsync_tls=v.ReplicationDestinationSpecRsyncTLSArgs(
                destination_pvc=destination_claim,
                copy_method='Direct',
                service_type='ClusterIP',
                mover_affinity=affinity,
                mover_security_context=_security_context(
                    v.ReplicationDestinationSpecRsyncTLSMoverSecurityContextArgs,
                    v.ReplicationDestinationSpecRsyncTLSMoverSecurityContextSeccompProfileArgs,
                    uid,
                ),
                mover_resources=_resources(v.ReplicationDestinationSpecRsyncTLSMoverResourcesArgs),
                mover_pod_labels={MOVER_LABEL: name},
            ),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=list(claims))),
    )
    source = v.ReplicationSource(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=pair,
            namespace=namespace,
            annotations=None
            if timeout is None
            else {
                'pulumi.com/waitFor': f'jsonpath={{.status.lastManualSync}}={tag}',
                'pulumi.com/timeoutSeconds': str(timeout),
            },
        ),
        spec=v.ReplicationSourceSpecArgs(
            source_pvc=source_claim,
            trigger=v.ReplicationSourceSpecTriggerArgs(manual=tag),
            rsync_tls=v.ReplicationSourceSpecRsyncTLSArgs(
                address=f'{_destination_service(pair)}.{namespace}.svc',
                port=RSYNC_TLS_PORT,
                copy_method='Direct',
                mover_affinity=apart,
                mover_security_context=_security_context(
                    v.ReplicationSourceSpecRsyncTLSMoverSecurityContextArgs,
                    v.ReplicationSourceSpecRsyncTLSMoverSecurityContextSeccompProfileArgs,
                    uid,
                ),
                mover_resources=_resources(v.ReplicationSourceSpecRsyncTLSMoverResourcesArgs),
                mover_pod_labels={MOVER_LABEL: name},
            ),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[destination, *claims])),
    )
    return source, destination


def _dns_rule() -> crds.cilium.v2.CiliumNetworkPolicySpecEgressArgs:
    """The egress rule to the cluster's DNS, through Cilium's proxy, which lets a rule name a host rather than its addresses."""
    c = crds.cilium.v2
    return c.CiliumNetworkPolicySpecEgressArgs(
        to_endpoints=[c.CiliumNetworkPolicySpecEgressToEndpointsArgs(match_labels=dict(_CLUSTER_DNS))],
        to_ports=[
            c.CiliumNetworkPolicySpecEgressToPortsArgs(
                ports=[
                    c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port='53', protocol=protocol)
                    for protocol in ('UDP', 'TCP')
                ],
                rules=c.CiliumNetworkPolicySpecEgressToPortsRulesArgs(
                    dns=[c.CiliumNetworkPolicySpecEgressToPortsRulesDnsArgs(match_pattern='*')]
                ),
            )
        ],
    )


def _bucket_rule() -> crds.cilium.v2.CiliumNetworkPolicySpecEgressArgs:
    """The egress rule to the bucket's S3 endpoint, by its host, on HTTPS."""
    c = crds.cilium.v2
    host = urlsplit(conventions.B2_ACCOUNT.s3_endpoint).hostname
    return c.CiliumNetworkPolicySpecEgressArgs(
        to_fqdns=[c.CiliumNetworkPolicySpecEgressToFQDNsArgs(match_name=host)],
        to_ports=[
            c.CiliumNetworkPolicySpecEgressToPortsArgs(
                ports=[c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port='443', protocol='TCP')]
            )
        ],
    )


def _movers(
    resource_name: str,
    name: str,
    *,
    namespace: str,
    bucket: bool,
    opts: pulumi.ResourceOptions | None,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The allow for a claim's movers: inside the namespace, to the cluster's DNS, and for restic, to the bucket.

    Its egress rules switch the movers to default-deny on egress, so this is
    all they reach.
    """
    c = crds.cilium.v2
    egress = [
        c.CiliumNetworkPolicySpecEgressArgs(to_endpoints=[c.CiliumNetworkPolicySpecEgressToEndpointsArgs()]),
        _dns_rule(),
        *((_bucket_rule(),) if bucket else ()),
    ]
    return c.CiliumNetworkPolicy(
        f'{resource_name}-movers',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{name}-movers', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=(
                f"Let the movers of {name!r} reach the namespace, the cluster's DNS"
                + (' and the backup bucket.' if bucket else '.')
            ),
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels={MOVER_LABEL: name}),
            egress=egress,
        ),
        opts=opts,
    )


def _drill_allow(
    resource_name: str,
    name: str,
    destinations: tuple[Destination, ...],
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The allow for a claim's drill: the bucket's endpoint, the cluster's DNS and each of `destinations`, and nothing else.

    Its egress rules switch the drill's pod to default-deny on egress. The pod
    holds its workload's Secrets and a copy of the application's identity, and
    reaches no peer the application would act as itself towards: not the
    namespace, and not the internet. A destination is its address alone, on
    its port over TCP.
    """
    c = crds.cilium.v2
    reasons = ''.join(f' {it.address} on {it.port}/TCP: {it.reason}.' for it in destinations)
    return c.CiliumNetworkPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{name}{SPOT_RESTORE_SUFFIX}', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=(
                f"Let the drill of {name!r} reach the backup bucket and the cluster's DNS"
                + (f", and what its workload's start needs.{reasons}" if destinations else ', and nothing else.')
            ),
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels={SPOT_RESTORE_LABEL: name}),
            egress=[
                _dns_rule(),
                _bucket_rule(),
                *(
                    c.CiliumNetworkPolicySpecEgressArgs(
                        to_cidr=[str(ip_network(it.address))],
                        to_ports=[
                            c.CiliumNetworkPolicySpecEgressToPortsArgs(
                                ports=[
                                    c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port=str(it.port), protocol='TCP')
                                ]
                            )
                        ],
                    )
                    for it in destinations
                ),
            ],
        ),
        opts=opts,
    )


#: What a NAS volume and its claim state as their size, which NFS does not
#: enforce: the claim's request has only to fit the volume's capacity.
_NAS_NOMINAL_SIZE = '1Gi'


#: What a pod that mounts the NAS states: the home site, which alone reaches
#: the export. The volume's node affinity already places the pod there; the
#: pod states it too, so that it is held as a pod at home is, and so that a
#: backed claim mounted beside it binds where the pod can run.
_ON_THE_NAS = at_home("mounts the NAS's export, which only the home site reaches (physical/homelab-host.md §5)")


#: How many hex digits of the digest a NAS claim's name carries.
_NAS_DIGEST_DIGITS = 8


def _nas_claim_name(name: str, fixed: Mapping[str, Any]) -> str:
    """The name of a NAS claim: its base name and a digest of the fields its volume and it cannot change."""
    canonical = json.dumps(fixed, sort_keys=True, separators=(',', ':'))
    return f'{name}-{hashlib.sha256(canonical.encode()).hexdigest()[:_NAS_DIGEST_DIGITS]}'


@dataclass(frozen=True)
class NasClaim:
    """What `nas_claim` emitted: the volume, bound to its claim alone, and the claim."""

    volume: k8s.core.v1.PersistentVolume
    claim: k8s.core.v1.PersistentVolumeClaim

    @property
    def constraints(self) -> Constraints:
        """What a pod that mounts it states, and a claim mounted beside it is handed: the home site."""
        return _ON_THE_NAS


def nas_claim(
    resource_name: str,
    name: str,
    path: str,
    *,
    namespace: str,
    read_only: bool,
    opts: pulumi.ResourceOptions | None = None,
) -> NasClaim:
    """A static PersistentVolume over `path` under the host's one export, and its claim, at the home site alone.

    For data the cluster does not own, so it takes no retention: the source's
    own regime is its safety net. The export is reachable from the worker and
    from no other node (physical/homelab-host.md §5), so the volume's node
    affinity is the home site's (`kluster.lib.k8s.HOME_NODE_SELECTOR`), and
    the scheduler places every pod that mounts it there. The volume is bound to its claim by name and to no other, under a
    class no StorageClass answers to, so no provisioner touches either, and it
    reclaims `Retain`: removing the claim never touches the data.

    **Its name carries what neither object can change.** The API server
    refuses a change to a volume's source and node affinity once it exists,
    and to a claim's spec, whose request only a class that allows expansion
    may grow, and no StorageClass answers to the NAS's; so `name` is a base
    name, and the claim and the volume carry it with a digest of those fields
    as declared (`_nas_claim_name`), as a claim moved to a new generation
    carries the generation (`claim_name`). A change to any of them is a volume and a claim
    of a new name: both are created, the workload, which mounts the claim by
    its name, rolls onto the new one, and the old claim and volume are
    deleted after it, unmounted and then unbound.

    A pod writes through it as the export's anonymous user, whatever it runs as
    (`conventions.NAS_EXPORT`).

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The claim's base name in its namespace; the claim is named
        `NasClaim.claim`'s `metadata.name`, which a pod mounts.
    :param namespace: The claim's namespace; the caller's `opts` carries the
        dependency on the Namespace resource, since this is a plain name.
    :param path: The path under the export, relative, the empty string for the
        whole export.
    :param read_only: Whether the volume is mounted read-only.
    """
    parts = [part for part in path.split('/') if part]
    if path.startswith('/') or '..' in parts or '.' in parts:
        raise ValueError(f'{resource_name}: a NAS path is relative to the export and stays under it, not {path!r}')
    access = 'ReadOnlyMany' if read_only else 'ReadWriteMany'
    server = str(conventions.HOMELAB_HOST_LEG_IPV4)
    export_path = '/'.join([conventions.NAS_EXPORT, *parts])
    requests = {'storage': _NAS_NOMINAL_SIZE}
    # Each value below is the one the specs further down declare, as the
    # Kubernetes API spells the field: the volume's source and node affinity,
    # and the claim's spec but its `volumeName`, which is this name itself.
    # `HOME_NODE_SELECTOR_JSON` is the typed selector's JSON, written with it.
    claim_name = _nas_claim_name(
        name,
        {
            'volume': {
                'nfs': {'server': server, 'path': export_path, 'readOnly': read_only},
                'nodeAffinity': {'required': HOME_NODE_SELECTOR_JSON},
            },
            'claim': {
                'accessModes': [access],
                'storageClassName': conventions.SC_NAS,
                'resources': {'requests': requests},
            },
        },
    )
    volume = k8s.core.v1.PersistentVolume(
        f'{resource_name}-nas',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{namespace}-{claim_name}'),
        spec=k8s.core.v1.PersistentVolumeSpecArgs(
            capacity={'storage': _NAS_NOMINAL_SIZE},
            access_modes=[access],
            persistent_volume_reclaim_policy='Retain',
            storage_class_name=conventions.SC_NAS,
            claim_ref=k8s.core.v1.ObjectReferenceArgs(namespace=namespace, name=claim_name),
            nfs=k8s.core.v1.NFSVolumeSourceArgs(server=server, path=export_path, read_only=read_only),
            node_affinity=k8s.core.v1.VolumeNodeAffinityArgs(required=HOME_NODE_SELECTOR),
        ),
        opts=opts,
    )
    volume_claim = k8s.core.v1.PersistentVolumeClaim(
        f'{resource_name}-nas',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=claim_name, namespace=namespace),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=[access],
            storage_class_name=conventions.SC_NAS,
            volume_name=volume.metadata.name,
            resources=k8s.core.v1.VolumeResourceRequirementsArgs(requests=requests),
        ),
        opts=opts,
    )
    return NasClaim(volume=volume, claim=volume_claim)
