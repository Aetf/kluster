"""The application base's storage: a claim on a node, a claim on the NAS, and how a claim moves.

Two calls make a claim that outlives its pod, and a node volume takes a class
rather than a call (declarative/workloads.md §2, rfc-008 §4.2). A cache that
lives as long as its pod is the pod's own to declare, as a generic ephemeral
volume (cluster/storage.md §2):

-   **`claim`** is the one call for a claim on a node, of `local` unless it
    names another class. Its `retention` is required:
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
to the repository at `conventions.volsync_repo_path` of its namespace and its
base name. The repository's password is generated into state, and its Secret
is a SealedSecret under the base name that carries the namespace's sealed
writer key, with the password and the repository in its template: in state,
and in clear in the SealedSecret object, which is the residual the security
audit records. The password is protected, since restic opens a repository
under no other password; a land retried after a revert, whose password is a
new one, initializes the path its rollback hid (storage.md §3.3, §5).

**A backed claim's form follows its class** (cluster/storage.md §3.1): a
backed claim of `local` restores itself each time it is made, and a backed
claim of `local-path` is restored by hand (operations.md §3.8) until it is
made again on `local`.

**A backed claim of `local` starts from a copy of itself.** Its data source is
a `ReplicationDestination` of its own name (`_restore`), which restores the
repository's newest copy, or the one `backed`'s `restore_as_of` names, into a
volume of its own and takes a snapshot of it; VolSync's volume populator fills
the claim from that image, and the claim is `Pending` until it has. **There is
one restore and one release for each making of a claim**, keyed by its uid:
the destination's manual tag carries it, so VolSync restores once, and so does
the Job that deletes the image (`_release`), whose template cannot change.
Both are owned by the claim and go ahead of it where it is deleted in the
foreground (`_owned_by`), so a claim made again is restored again, and from no
image of the making before. The claim binds empty where the repository holds no copy, which is a
first land, and where it holds none that `restore_as_of` names.

The restore's mover runs beside the workload's pod: it requires the node of a
pod that carries the claim's label (`Claim.pod_labels`), so the workload's
placement decides where the claim is bound, and no mover is its first
consumer. A mover made ahead of that pod is refused, and the release Job has
VolSync make it again once the claim names its node (`_MOVER_AGAIN`). The
source copies a clone, and none can be made of a claim that is not bound, so
no copy is taken of a claim that is still being restored. The claim keeps its pod as any volume does (`kluster.lib.k8s.Keeper.VOLUME`), so a
pod may mount it beside a node volume's claim or one under `off`. It mounts no
second claim that restores itself: `Claim.pod` writes one claim's label.

**A restic mover of a `local-path` claim runs where the workload may.** Its
source copies `Direct`, since `local-path` has no snapshots: the mover mounts
the claim itself. The claim binds on the node its first consumer is scheduled
to, and VolSync places a `Direct` mover beside the claim's running consumer
and anywhere at all while it has none. So a source that reaches the claim
before the workload's pod would bind it wherever its mover landed, which may
be a node the workload can never run on. `claim` takes the workload's
`constraints` (`kluster.lib.k8s.Constraints`), and this mover carries their
node affinity as a pod that binds the claim in the workload's stead
(`Constraints.binder_requirements`): the workload's own requirements, and
the label of the nodes that offer each device the workload requests, which
the mover does not request. So whichever of the mover and the pod is
scheduled first, the claim binds on a node the workload's constraints and
its devices admit. A workload mounts at most one backed claim of
`local-path`, and none beside a node volume's claim: a mover, placed apart
from the pod's other claim, could bind its claim on another node than that
claim's, and the pod, which needs both, would run on neither. `claim_hold`
records which kind of claim keeps the pod, and for a claim with such a mover
the requirements it was given, so the composition is refused
(`kluster.lib.k8s.TwoBackedVolumes`, `BackedVolumeBesideNodeVolume`), and so
is a constraint composed onto the claim's constraints that its mover was not
given: a site, an architecture or a device the claim was not handed
(`kluster.lib.k8s.Constraints`; cluster/storage.md §3.1).

**`Claim.pod` writes the workload's pod that mounts a claim.** It takes what the
workload writes of its own pod, its containers, its other volumes and its
labels, and returns the template with the five things the claim makes the
pod carry: the claim's volume, its placement, its blockio annotation, the
`fsGroup` its root opens to, and the label its restore finds the pod's node
by. A backed claim's volume reaches a pod through that call alone
(declarative/workloads.md §2). A workload's pod that mounts a claim under
`off`, which nothing restores, carries the first four, through the call or
written by hand. The placement is the
`Claim`'s `constraints`, the workload's with the claim's own hold composed
in (`kluster.lib.k8s.kept`): a bound claim keeps its pod to its node, which
the scheduler reads from the volume, so the pod states no affinity for it
and runs at the held priority, ahead of free pods that could otherwise fill
the node it can run nowhere else than. The annotation is its
`pod_annotations`: the pod of a claim on a node's shared disk
(`kluster.lib.k8s.SHARED_DISK_CLASSES`) writes in the blockio class
`conventions.ETCD_DISK_WRITER`, which caps what it writes to the disk etcd
shares where its node is a control plane (cluster/nodes.md §1.2), and a node
volume is a disk of its own and takes no class. A mover carries no class:
VolSync gives it labels alone.

**A move is asked for, and it backs nothing up.** It is what carries a claim
whose data nothing else holds to another node: a claim under `off`, or a
backed one of `local-path`. A backed claim of `local` is not moved: made again
where its pod is placed, it restores itself there. A claim's name and its
restic source's carry a generation, the move generation, while its
repository, its password and its Secret are keyed by the base name, and
survive every move. Raising the generation with `moving_to` set is the copy: the claim of the generation before stays where it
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

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.conventions.sealed import SealingScope
from kluster.lib.k8s import (
    HOME_NODE_SELECTOR,
    HOME_NODE_SELECTOR_JSON,
    SHARED_DISK_CLASSES,
    UNCONSTRAINED,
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
    restricted_container,
    restricted_pod,
    sealed_secret,
    writer_annotations,
)
from kluster.lib.versions import versions

__all__ = (
    'CLAIM_LABEL',
    'COPY_SECONDS_PER_GIB',
    'KUBERNETES_READ',
    'MOVER_LABEL',
    'MOVER_RESOURCES',
    'RSYNC_TLS_PORT',
    'VOLSYNC_READ',
    'AsOf',
    'Backed',
    'Claim',
    'Move',
    'NasClaim',
    'Off',
    'Seed',
    'Seeding',
    'backed',
    'claim',
    'claim_hold',
    'claim_name',
    'copy_timeout',
    'nas_claim',
    'off',
)

#: The label every mover of a claim carries, with the claim's base name as its
#: value: what the allow for its traffic selects.
MOVER_LABEL = f'{conventions.LABEL_DOMAIN}/volsync-mover'

#: The label of a pod that mounts a claim which restores itself, with the
#: claim's name as its value: what the restore's mover finds its node by.
CLAIM_LABEL = f'{conventions.LABEL_DOMAIN}/claim'

#: The VolSync releases whose source these two layers were read at, which
#: `tests/test_volsync_layers.py` holds the chart's pin to. Each layer answers
#: something VolSync lacks, and is whole in its one place here:
#:
#: -   **The clone's class** (`_restic`): the two storage classes a source
#:     names. VolSync places the mover of a clone nowhere in particular
#:     (backube/volsync#1019), and a clone of `local` is made on the node its
#:     mover is placed on, which may be one without the claim. So the clone is
#:     of `conventions.SC_LOCAL_CLONE`, which binds at once on the claim's
#:     node. Removed once VolSync places the mover of a clone beside the claim
#:     it copies: the two fields go, and the class with them.
#: -   **The release Job** (`_release`): the Job with its account, role and
#:     binding, its image's pin `versions:image-claim-release`, and what
#:     admits it to the API in `kluster.lib.k8s`: the reason
#:     `_CLAIM_RELEASES`, the statement of `application_namespace` that adds
#:     it, and the sequence `_egress_block` takes its `api_clients` as, which
#:     one declaration then stands for. VolSync's populator keeps the image
#:     it filled a claim from, which holds the claim's size in the node's
#:     pool. Removed once VolSync deletes a consumed image, or a
#:     destination can be told not to keep one, but for what the layer of
#:     `KUBERNETES_READ` needs of it while that one stands.
VOLSYNC_READ = ('0.16.0', '0.17.0')

#: The Kubernetes minor versions whose scheduler was read for the layer below,
#: which `tests/test_volsync_layers.py` holds `versions:kubernetes` to:
#:
#: -   **The mover made again** (`_MOVER_AGAIN`). The scheduler refuses a
#:     restore's mover while no pod of the workload has a node, and looks at
#:     a refused pod again when another pod is bound. The workload's pod is
#:     bound only after its claim, which waits for the restore, and the
#:     scheduler raises no event for a pod it has placed and not yet bound,
#:     so the mover would stand until the scheduler's sweep of the pods it
#:     refused, up to five and a half minutes later. The layer is those lines
#:     of the release Job's script with their test; in `_release` the rights
#:     `mover_rights` and the variables `mover_names`; `_mover_volume`; and
#:     the two passages that describe it, the rule in cluster/storage.md §3.1
#:     and the third reading of operations.md §12.2. Removed once the
#:     scheduler raises that event, or VolSync places a destination's mover
#:     by the node its claim names.
KUBERNETES_READ = ('v1.36',)


#: The window the readings the basis below quotes were taken over.
_READ_OVER = '2026-12-06 08:17Z to 2026-12-09 08:17Z'

#: What every mover asks for and is held to, restic's and rsync-tls's alike.
MOVER_RESOURCES = Resources(
    Memory(request=256, limit=1024),
    Cpu(request=100, limit=500),
    Estimate(
        f'most restic runs span fewer than two of the 30-second scrapes, which a rate needs: over {_READ_OVER}, a '
        "scrape caught 5 runs, and two scrapes one of them, the WebDAV claim's, which used 7.2 CPU-seconds in the "
        '30 seconds between them, 0.238 cores, and was throttled in 118 of its 301 CFS periods at the 500m limit. '
        'That stretches a backup that its retention class runs daily or weekly (`conventions.backup`), and on a '
        "control plane the limit leaves the rest of that node's two cores to etcd, so the throttling is no reason "
        'for a higher limit. All were backups and ran on the worker, their working set peaked at 277.8 MiB, and none '
        'was killed for memory. A restore can run into the memory limit and still finish: one of 16 GiB on the worker, '
        'from a repository served in the cluster (2026-12-19), took 136 seconds in two pods. The first was killed with '
        'a working set that had peaked at 207 MiB, the rest of the limit being page cache on its way to the disk, and '
        'the second kept what the first had written and completed. Such a kill costs a retry, and no data while the '
        "mover's Job has retries left. No rsync-tls move has run on this cluster, so no reading covers a move, whose "
        "workload is down for the copy: the first move's throttled share decides whether the limit stands for it. "
        "restic's memory grows with the repository's index and the claim's files, and the claims still to land are "
        'larger than the ones backed today, so their first backups and moves are the reading'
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


@dataclass(frozen=True)
class Off:
    """A claim that nothing backs up, and why: the decision on record."""

    reason: str


def off(reason: str) -> Off:
    """No backup for a claim, with the reason, which is refused empty."""
    if not reason.strip():
        raise ValueError('a claim that nothing backs up says why: `off` takes a reason')
    return Off(reason)


@dataclass(frozen=True)
class AsOf:
    """One copy in a repository: the newest taken at or before `time`, or the `previous`-th before that one.

    A count takes its time with it, because a count from the newest copy
    names another copy once the claim is backed up again. Where the
    repository holds no such copy, a claim restored from it binds empty.
    """

    time: datetime
    previous: int = 0

    def __post_init__(self) -> None:
        if self.time.utcoffset() is None:
            raise ValueError(f'a copy is named by a time with its zone, and {self.time.isoformat()} has none')
        if self.previous < 0:
            raise ValueError(f'a copy is named by how many copies before it are passed over, not by {self.previous}')

    @property
    def moment(self) -> str:
        """`time` as the destination takes it: in UTC, to the second restic lists a copy's time to."""
        return self.time.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


@dataclass(frozen=True)
class Backed:
    """A claim backed up under a retention class, with the writer key its repository Secret carries."""

    retention: conventions.RetentionClass
    writer_key: Ciphertext
    """The ciphertext of the namespace's sealed writer key of the VolSync family, as the program read it."""
    restore_as_of: AsOf | None = None
    """The copy the claim starts from when it is next made, or `None` for the newest."""
    may_be_empty: str | None = None
    """Why the claim may hold no file, or `None` for one whose empty copy is a finding."""


def backed(
    retention: conventions.RetentionClass,
    writer_key: Ciphertext,
    restore_as_of: AsOf | None = None,
    *,
    may_be_empty: str | None = None,
) -> Backed:
    """A backup under `retention`, written with `writer_key`, and the copy the claim starts from when it is made.

    `restore_as_of` is read at a claim's making and at no other time, so it
    does nothing to a claim that is bound. It is set for one making and
    dropped by the merge after it, since a value left set restores that old
    copy at every later making, a lost node's included: while a claim carries
    one, every run of the program warns, naming the claim and the copy
    (declarative/workloads.md §2).

    Copies that stay empty raise an alert, since they are what a backup of the
    wrong place makes (operations.md §12.1). `may_be_empty` is for a claim that
    is empty in its ordinary course, and says why: no copy of it is judged by
    what it holds. A blank reason is refused.
    """
    if may_be_empty is not None and not may_be_empty.strip():
        raise ValueError('a claim that may be empty says why: `may_be_empty` takes a reason')
    return Backed(retention, writer_key, restore_as_of, may_be_empty)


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
    uid: int
    """The user the workload runs as, and the group its pod gives the claim's root to, which its movers share."""
    constraints: Constraints
    """What the workload's pod states: the constraints `claim` was handed, with the claim's hold composed in."""
    pod_annotations: Mapping[str, str]
    """The annotations the workload's pod carries for the claim: the blockio class of a claim on a node's shared disk, or nothing."""
    pod_labels: Mapping[str, str]
    """The labels the workload's pod carries for the claim: the one its restore's mover finds its node by, or nothing."""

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

        The claim makes the pod carry five things. Its volume is named
        `volume` and stands in `volumes`, the pod's volumes in their order,
        where the `Claim` itself does. Its placement is `constraints`, the
        hold that keeps the pod to the claim's node composed in. Its
        metadata carries `pod_annotations`, and `pod_labels` beside `labels`,
        on the template alone: a workload's selector cannot change, so it
        never names them. Its security context is `restricted_pod`'s, running as `uid`, in `group` where
        one is named, and with `uid` as the `fsGroup` the claim's root
        opens to, which the claim's movers state too (cluster/storage.md
        §2). The rest of the pod is passed on as it is given: `containers`
        and `init_containers`, the other volumes, and the fields
        `k8s.core.v1.PodSpecArgs` takes under the same names.

        The fields it passes on are named one by one rather than taken as
        free keyword arguments: the call stays strictly typed, and a pod
        field reaches the template only once the call names it.

        Refused unless `volumes` holds this `Claim` exactly once and no
        other `Claim`: the call writes one claim's volume, and the pod's
        other volumes are the workload's to write.
        """
        if sum(it is self for it in volumes) != 1 or any(isinstance(it, Claim) and it is not self for it in volumes):
            raise ValueError(
                f'the pod that mounts {self.name!r} lists its volumes with that claim standing once where its own '
                'goes, and no other claim'
            )
        mounted = k8s.core.v1.VolumeArgs(
            name=volume,
            persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                claim_name=self.claim.metadata.name
            ),
        )
        return k8s.core.v1.PodTemplateSpecArgs(
            metadata=k8s.meta.v1.ObjectMetaArgs(
                labels={**labels, **self.pod_labels}, annotations=dict(self.pod_annotations)
            ),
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
    storage_class: str = conventions.SC_LOCAL,
    protect: bool = False,
    opts: pulumi.ResourceOptions | None = None,
) -> Claim:
    """A claim on a node, backed up by its retention class or `off`, and moved or seeded when it is asked to.

    Under a class it emits, beside the claim, the restic source, the password
    generated in state and the repository Secret, and on `local` what restores
    the claim: the destination its data source names, and the Job that has a
    refused mover made again and deletes the restore's image once the claim
    is filled. Under `off` it emits the claim alone. With `moving_to` it is the copy of a move instead: the claim of the
    generation before, the claim of this one, and the `rsync-tls` pair from the
    one to the other. With `seeded_from` it adds the `rsync-tls` pair from a
    NAS claim into this one. Every claim with a mover emits the allow for the
    movers' traffic.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The base name, which the claim's of each generation, the
        repository's path and its Secret are derived from.
    :param size: The claim's size, in GiB.
    :param retention: `backed(<class>, <key>)` or `off('<reason>')`. A class
        is refused where the claim's own class has no snapshots to restore or
        copy it through, a node volume's, and with `moving_to` on `local`.
        The copy a claim of `local` starts from is the newest, or `backed`'s
        `restore_as_of`, which is refused on `local-path`. Under `backed`, the key is the ciphertext of the namespace's sealed writer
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
        The restic mover of a claim of `local-path` carries their node
        affinity with the label of the nodes that offer each device
        (`Constraints.binder_requirements`), so that it binds the claim only on
        a node they admit. The `Claim` records them with its own hold
        composed in, and the workload's pod states them from there, so the
        two are one value. A backed claim of `local-path` handed the
        constraints of another, or of a node volume's claim, is refused: its
        mover could bind it on another node than the other claim's. During a copy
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
    :param storage_class: `local`, the default; `local-path`, for a claim that
        has not crossed to `local`; or a node volume's class.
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
    if backing is not None:
        _refuse_backing(resource_name, name, generation, storage_class, backing, moving=copy is not None)

    # The two forms of a backed claim: one that restores itself, and one
    # whose source's mover mounts the claim.
    restored = backing is not None and storage_class == conventions.SC_LOCAL
    mounted_by_its_mover = backing is not None and not restored
    mover = constraints.binder_requirements if mounted_by_its_mover else ()
    try:
        held = constraints & claim_hold(
            f'its claim {claim_name(name, generation)!r}',
            storage_class,
            backed=backing is not None,
            # The claim the pod mounts during a copy is the new one, which the
            # destination binds, held to what `_copy` gave it.
            binder_held_to=mover if copy is None else copy[0],
            moving=copy is not None,
        )
    except (TwoBackedVolumes, BackedVolumeBesideNodeVolume, MovingVolumeBesideVolume) as refused:
        raise type(refused)(f'{resource_name}: {refused}') from None
    affinity = _mover_affinity(mover)

    child = pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(protect=protect))
    target = _claim(
        resource_name, name, generation, size, storage_class, restored=restored, namespace=namespace, opts=child
    )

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
        copied = _claim(
            resource_name, name, generation - 1, size, storage_class, restored=False, namespace=namespace, opts=as_made
        )
        source, receiver = _pair(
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
        move = Move(copied=copied, source=source, destination=receiver)
        # The copied claim keeps its own source until the finish removes both:
        # a source on the new claim would back up a claim the copy has not
        # filled, on its first reconcile.
        if backing is not None:
            sources.append(
                _restic(
                    resource_name,
                    name,
                    generation - 1,
                    backing,
                    namespace=namespace,
                    uid=uid,
                    cloned=restored,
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
                backing,
                namespace=namespace,
                uid=uid,
                cloned=restored,
                affinity=affinity,
                opts=opts,
            )
        )

    if backing is not None and restored:
        _restore(
            resource_name,
            name,
            generation,
            size,
            target,
            backing.restore_as_of,
            namespace=namespace,
            uid=uid,
            opts=opts,
        )
        _release(resource_name, name, generation, target, namespace=namespace, opts=opts)

    seed: Seed | None = None
    if seeded_from is not None:
        source, receiver = _pair(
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
        seed = Seed(source=source, destination=receiver)

    # By definition rather than by list: wherever a mover is rendered, and to
    # the bucket where a restic one is.
    movers = (
        _movers(resource_name, name, namespace=namespace, bucket=bool(sources), opts=opts)
        if sources or move is not None or seed is not None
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
        uid=uid,
        constraints=held,
        pod_annotations=writer_annotations(storage_class),
        pod_labels={CLAIM_LABEL: claim_name(name, generation)} if restored else {},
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
    (`Keeper.NODE_VOLUME`), and a claim on a node's shared disk binds on the
    node its first consumer is placed on. That is the pod's
    (`Keeper.VOLUME`), whether the claim is backed or not, except for a
    backed claim of `local-path`, whose restic mover mounts the claim itself
    (`Keeper.BACKED_VOLUME`): VolSync places a mover of a claim no running
    pod uses wherever its own affinity admits. The hold of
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
    if storage_class not in SHARED_DISK_CLASSES:
        return kept(Keeper.NODE_VOLUME, f'{what} is on the node its node volume is attached to')
    if backed and storage_class == conventions.SC_LOCAL_PATH:
        return kept(
            Keeper.BACKED_VOLUME,
            f'{what} is bound on the node it or its mover is first placed on',
            binder_held_to=binder_held_to,
        )
    return kept(Keeper.VOLUME, f'{what} is bound on the node it is first placed on')


def _refuse_backing(
    resource_name: str, name: str, generation: int, storage_class: str, backing: Backed, *, moving: bool
) -> None:
    """Refuse a retention class where the claim's class cannot take it, and what a claim of that class cannot be asked.

    A backed claim of `local` is moved by being made again where its pod is
    placed, so a copy of it beside a restore would fill one claim twice. A
    claim of `local-path` has no destination, so a copy it names would be
    read by nothing. VolSync names the restore's Job after the claim, and
    past what a label holds the API refuses every pod of it, so the claim
    would wait for good.
    """
    if storage_class not in SHARED_DISK_CLASSES:
        raise ValueError(
            f'{resource_name}: {name!r} is under {backing.retention.name!r} on {storage_class!r}, which has no '
            'snapshots to back a claim up or restore it through'
        )
    if storage_class == conventions.SC_LOCAL_PATH:
        if backing.restore_as_of is not None:
            raise ValueError(
                f'{resource_name}: {name!r} is on {storage_class!r}, which nothing restores when it is made, so no '
                'making reads its `restore_as_of`; it is restored by hand (operations.md §3.8)'
            )
        return
    if moving:
        raise ValueError(
            f'{resource_name}: {name!r} restores itself when it is made, so it is moved by being made again where '
            'its pod is placed, not by `moving_to`'
        )
    job = _mover_job(claim_name(name, generation))
    if len(job) > _NAME_LIMIT:
        raise ValueError(
            f'{resource_name}: {name!r} would be restored by the Job {job!r}, past the {_NAME_LIMIT} characters a '
            'label of its pods may have, so the API would admit none of them'
        )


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

    On a node's shared disk the destination, the claim's first consumer, would
    bind the claim wherever it landed, in the workload's stead; a node volume's
    class places the claim through its allowed topology, so being first
    decides nothing there. A restic source syncs on its first reconcile, so
    it would keep a snapshot of the half-filled claim for its class's whole
    retention. A move is a second copy into the claim at the same time. And
    an empty tag with no schedule is VolSync's `noTrigger`, which syncs again
    as soon as each sync ends.
    """
    if seeding is None:
        return
    if storage_class in SHARED_DISK_CLASSES:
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


#: The longest name an object VolSync names after its owner may have: a
#: Service's, a DNS label, which VolSync replaces with a hash past it, and a
#: Job's, which the Job's pods carry as a label's value.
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
    restored: bool,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> k8s.core.v1.PersistentVolumeClaim:
    """The claim of one generation, whose data source, where it is `restored`, is the destination of its own name (`_restore`)."""
    if storage_class == conventions.SC_LOCAL:
        # A bound claim's data source cannot change, so a claim of `local`
        # takes the one its retention gives it, or none, at a making alone.
        # The API server writes `dataSource` beside `dataSourceRef`.
        opts = pulumi.ResourceOptions.merge(
            opts, pulumi.ResourceOptions(ignore_changes=['spec.dataSourceRef', 'spec.dataSource'])
        )
    return k8s.core.v1.PersistentVolumeClaim(
        f'{resource_name}-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=claim_name(name, generation), namespace=namespace),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=list(_ACCESS_MODES),
            storage_class_name=storage_class,
            resources=k8s.core.v1.VolumeResourceRequirementsArgs(requests={'storage': _quantity(size)}),
            data_source_ref=k8s.core.v1.TypedObjectReferenceArgs(
                api_group='volsync.backube', kind='ReplicationDestination', name=claim_name(name, generation)
            )
            if restored
            else None,
        ),
        opts=opts,
    )


#: How a claim on a node is mounted, which its restore's volume takes too.
_ACCESS_MODES = ('ReadWriteOnce',)


def _quantity(size: int) -> str:
    """`size` GiB as Kubernetes writes it."""
    return f'{size}Gi'


def _repository_url(namespace: str, name: str) -> str:
    """The repository of a claim's base name: the bucket's S3 endpoint, the bucket and the path."""
    endpoint = conventions.B2_ACCOUNT.s3_endpoint
    path = conventions.volsync_repo_path(namespace, name)
    return f's3:{endpoint}/{conventions.BackupFamily.VOLSYNC.bucket}/{path}'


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
    backing: Backed,
    *,
    namespace: str,
    uid: int,
    cloned: bool,
    affinity: crds.volsync.v1alpha1.ReplicationSourceSpecResticMoverAffinityArgs | None,
    opts: pulumi.ResourceOptions | None,
) -> crds.volsync.v1alpha1.ReplicationSource:
    """A claim's restic source, scheduled by its class, to the repository of its base name, and annotated where the claim may be empty.

    `cloned`, its mover mounts a clone of the claim, made for the sync and
    removed after it; otherwise it mounts the claim itself, held by
    `affinity`.
    """
    v = crds.volsync.v1alpha1
    retention = backing.retention
    return v.ReplicationSource(
        f'{resource_name}-restic-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=claim_name(name, generation),
            namespace=namespace,
            labels={conventions.RETENTION_LABEL: retention.name},
            annotations=None if backing.may_be_empty is None else {conventions.MAY_BE_EMPTY: backing.may_be_empty},
        ),
        spec=v.ReplicationSourceSpecArgs(
            source_pvc=claim_name(name, generation),
            trigger=v.ReplicationSourceSpecTriggerArgs(schedule=retention.schedule),
            restic=v.ReplicationSourceSpecResticArgs(
                repository=name,
                copy_method='Clone' if cloned else 'Direct',
                # The clone class's layer (`VOLSYNC_READ`): the clone is of a
                # class that binds it on the claim's node before its mover is
                # placed. The cache names `local`, which binds it beside the
                # clone, because VolSync gives a cache that names no class the
                # clone's, which would bind it on a node of its own.
                storage_class_name=conventions.SC_LOCAL_CLONE if cloned else None,
                cache_storage_class_name=conventions.SC_LOCAL if cloned else None,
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


def _mover_job(claim: str) -> str:
    """The Job VolSync runs the mover of `claim`'s restore in."""
    return f'volsync-dst-{claim}'


def _mover_volume(claim: str) -> str:
    """The claim VolSync makes for the mover of `claim`'s restore to write the copy into."""
    return f'volsync-{claim}-dest'


def _restore(
    resource_name: str,
    name: str,
    generation: int,
    size: int,
    target: k8s.core.v1.PersistentVolumeClaim,
    copy: AsOf | None,
    *,
    namespace: str,
    uid: int,
    opts: pulumi.ResourceOptions | None,
) -> None:
    """The destination `target`'s data source names: one restore of `copy`, or of the newest one, for each making of the claim.

    It restores into a volume and a cache of its own, both removed after the
    sync, and keeps a snapshot of the volume, which the claim is filled from.
    `trigger.manual` is the claim's uid, so a claim made again is restored
    again even where the destination outlived the one before it; with no
    trigger VolSync would restore in a loop. The claim owns it.

    The mover requires the node of a pod that mounts the claim
    (`CLAIM_LABEL`), so the image is made where the claim will be bound, and
    nothing is restored for a workload that has no pod. The scheduler does
    not look again by itself at a mover it refused for want of that pod, so
    the release Job has such a mover made again (`_MOVER_AGAIN`).
    """
    v = crds.volsync.v1alpha1
    own_name = claim_name(name, generation)
    if copy is not None:
        named = f'the newest copy at or before {copy.moment}'
        if copy.previous:
            named = f'the copy {copy.previous} before {named}'
        pulumi.log.warn(
            f'{resource_name}: the claim {namespace}/{own_name} is restored from {named} whenever it is made. '
            '`restore_as_of` is set for one making: drop it once that making is judged.'
        )
    _ = v.ReplicationDestination(
        f'{resource_name}-restore-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=own_name, namespace=namespace, owner_references=[_owned_by(target, own_name)]
        ),
        spec=v.ReplicationDestinationSpecArgs(
            trigger=v.ReplicationDestinationSpecTriggerArgs(manual=target.metadata.uid),
            restic=v.ReplicationDestinationSpecResticArgs(
                repository=name,
                copy_method='Snapshot',
                capacity=_quantity(size),
                access_modes=list(_ACCESS_MODES),
                storage_class_name=conventions.SC_LOCAL,
                volume_snapshot_class_name=conventions.SC_LOCAL,
                cleanup_temp_pvc=True,
                cleanup_cache_pvc=True,
                restore_as_of=copy.moment if copy is not None else None,
                previous=copy.previous if copy is not None else None,
                mover_security_context=_security_context(
                    v.ReplicationDestinationSpecResticMoverSecurityContextArgs,
                    v.ReplicationDestinationSpecResticMoverSecurityContextSeccompProfileArgs,
                    uid,
                ),
                mover_resources=_resources(v.ReplicationDestinationSpecResticMoverResourcesArgs),
                mover_pod_labels={MOVER_LABEL: name},
                mover_affinity=v.ReplicationDestinationSpecResticMoverAffinityArgs(
                    pod_affinity=v.ReplicationDestinationSpecResticMoverAffinityPodAffinityArgs(
                        required_during_scheduling_ignored_during_execution=[
                            v.ReplicationDestinationSpecResticMoverAffinityPodAffinityRequiredDuringSchedulingIgnoredDuringExecutionArgs(
                                label_selector=v.ReplicationDestinationSpecResticMoverAffinityPodAffinityRequiredDuringSchedulingIgnoredDuringExecutionLabelSelectorArgs(
                                    match_labels={CLAIM_LABEL: own_name}
                                ),
                                topology_key=_HOSTNAME_LABEL,
                            )
                        ]
                    )
                ),
            ),
        ),
        opts=opts,
    )


def _owned_by(target: k8s.core.v1.PersistentVolumeClaim, name: str) -> k8s.meta.v1.OwnerReferenceArgs:
    """The reference that has an object deleted with `target`, the claim named `name`, and ahead of it.

    `block_owner_deletion` has a delete of the claim in the foreground keep
    the claim until the object is gone. So a claim's name is free only once
    nothing of its last making is left, the image its destination names
    above all, which VolSync would fill a claim made again from
    (cluster/storage.md §3.1).
    """
    return k8s.meta.v1.OwnerReferenceArgs(
        api_version='v1',
        kind='PersistentVolumeClaim',
        name=name,
        uid=target.metadata.uid,
        block_owner_deletion=True,
    )


#: What the release Job does ahead of the release (`KUBERNETES_READ`). The
#: scheduler names a node on a claim only for a pod it has placed, so once
#: `CLAIM` names one, a mover made again is placed at its first try. A mover
#: whose volume names a node is placed already and is left alone, since
#: deleting its Job would end a restore that runs. Each line that fails ends
#: the run before the delete, which the shell's `-e` holds, and the next run
#: looks again.
_MOVER_AGAIN = r"""node='{.metadata.annotations.volume\.kubernetes\.io/selected-node}'
kubectl wait "pvc/$CLAIM" --for=jsonpath="$node" --timeout=-1s
placed=$(kubectl get "pvc/$MOVER_VOLUME" --ignore-not-found -o jsonpath="$node")
test -n "$placed" || kubectl delete "job.batch/$MOVER_JOB" --ignore-not-found --wait=false
"""

#: The release of the image (`VOLSYNC_READ`). It succeeds only once the
#: destination has named an image: a claim that was bound under `off` is
#: bound before its destination has restored anything, and the Job then fails
#: and is run again. `kubectl` takes a negative timeout as a week, after which the Job
#: is run again too.
_RELEASE = """\
kubectl wait "pvc/$CLAIM" --for=jsonpath='{.status.phase}'=Bound --timeout=-1s
image=$(kubectl get "replicationdestination.volsync.backube/$CLAIM" -o jsonpath='{.status.latestImage.name}')
test -n "$image"
kubectl delete volumesnapshot.snapshot.storage.k8s.io "$image" --ignore-not-found --wait=false
"""

#: What the release Job asks for and is held to: one `kubectl` at a time.
_RELEASE_RESOURCES = Resources(
    Memory(request=64, limit=256),
    Cpu(request=10, limit=100),
    Estimate(
        'only its memory has been read on this cluster: over eight releases (2026-12-19) it peaked at 14 MB, well '
        'under the limit. No reading covers its CPU, and the figures bound one `kubectl`, which spends most of its '
        'life waiting on a watch'
    ),
)

#: The user the release Job runs as, `nobody`: it owns no file it reads.
_RELEASE_USER = 65534

#: Where the release Job's `HOME` is, for the cache `kubectl` keeps there.
_RELEASE_HOME = '/scratch'


def _release(
    resource_name: str,
    name: str,
    generation: int,
    target: k8s.core.v1.PersistentVolumeClaim,
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> None:
    """The Job that has a refused mover of `target`'s restore made again, and deletes the restore's image once the claim is bound.

    The first is `_MOVER_AGAIN` and the second `_RELEASE`. No restore depends
    on the Job: without it the scheduler's own sweep places the mover.

    One run for each making of the claim: the claim's uid is in the pod's
    environment, and a Job's template cannot change, so a claim made again
    has its Job replaced. The claim owns the Job.

    It never gives up, since an image left behind holds the claim's size in
    the node's pool with nothing to say so: it has no deadline, and its
    failures are retried past any number it reaches. Nothing waits on it, and
    it waits as long as the claim is not bound, so for good where the
    workload has no pod. Its pod calls the API, which the namespace admits
    from `conventions.API_CLIENT_LABEL`
    (`kluster.lib.k8s.application_namespace`). What it may delete is every
    snapshot of the namespace, since the image has no name before the
    restore; a namespace holds no other, a source copying a clone. What it
    may read and delete of the mover is one object each, by name.
    """
    resource = f'{resource_name}-release-g{generation}'
    own_name = claim_name(name, generation)
    job_name = f'{own_name}-release'
    metadata = k8s.meta.v1.ObjectMetaArgs(name=job_name, namespace=namespace)
    mover_names = {'MOVER_JOB': _mover_job(own_name), 'MOVER_VOLUME': _mover_volume(own_name)}
    mover_rights = [
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=[''],
            resources=['persistentvolumeclaims'],
            resource_names=[_mover_volume(own_name)],
            verbs=['get'],
        ),
        k8s.rbac.v1.PolicyRuleArgs(
            api_groups=['batch'], resources=['jobs'], resource_names=[_mover_job(own_name)], verbs=['delete']
        ),
    ]
    account = k8s.core.v1.ServiceAccount(resource, metadata=metadata, opts=opts)
    role = k8s.rbac.v1.Role(
        resource,
        metadata=metadata,
        rules=[
            k8s.rbac.v1.PolicyRuleArgs(
                api_groups=[''],
                resources=['persistentvolumeclaims'],
                resource_names=[own_name],
                verbs=['get', 'list', 'watch'],
            ),
            k8s.rbac.v1.PolicyRuleArgs(
                api_groups=['volsync.backube'],
                resources=['replicationdestinations'],
                resource_names=[own_name],
                verbs=['get'],
            ),
            k8s.rbac.v1.PolicyRuleArgs(
                api_groups=['snapshot.storage.k8s.io'], resources=['volumesnapshots'], verbs=['delete']
            ),
            *mover_rights,
        ],
        opts=opts,
    )
    binding = k8s.rbac.v1.RoleBinding(
        resource,
        metadata=metadata,
        role_ref=k8s.rbac.v1.RoleRefArgs(api_group='rbac.authorization.k8s.io', kind='Role', name=job_name),
        subjects=[k8s.rbac.v1.SubjectArgs(kind='ServiceAccount', name=job_name, namespace=namespace)],
        opts=opts,
    )
    _ = k8s.batch.v1.Job(
        resource,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=job_name,
            namespace=namespace,
            owner_references=[_owned_by(target, own_name)],
            annotations={'pulumi.com/skipAwait': 'true'},
        ),
        spec=k8s.batch.v1.JobSpecArgs(
            # The field's largest value, which a run never reaches.
            backoff_limit=2**31 - 1,
            template=k8s.core.v1.PodTemplateSpecArgs(
                metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(conventions.API_CLIENT_LABEL)),
                spec=k8s.core.v1.PodSpecArgs(
                    service_account_name=job_name,
                    restart_policy='OnFailure',
                    **UNCONSTRAINED.pod_fields(),
                    security_context=restricted_pod(_RELEASE_USER),
                    containers=[
                        k8s.core.v1.ContainerArgs(
                            name='release',
                            image=str(versions.image['claim-release']),
                            command=['/bin/sh', '-ec', _MOVER_AGAIN + _RELEASE],
                            env=[
                                k8s.core.v1.EnvVarArgs(name='CLAIM', value=own_name),
                                k8s.core.v1.EnvVarArgs(name='CLAIM_UID', value=target.metadata.uid),
                                k8s.core.v1.EnvVarArgs(name='HOME', value=_RELEASE_HOME),
                                *(k8s.core.v1.EnvVarArgs(name=key, value=value) for key, value in mover_names.items()),
                            ],
                            resources=_RELEASE_RESOURCES.requirements(),
                            security_context=restricted_container(),
                            volume_mounts=[k8s.core.v1.VolumeMountArgs(name='scratch', mount_path=_RELEASE_HOME)],
                        )
                    ],
                    volumes=[
                        k8s.core.v1.VolumeArgs(
                            name='scratch', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi')
                        )
                    ],
                ),
            ),
        ),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[account, role, binding])),
    )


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
    all they reach. The DNS rule goes through Cilium's proxy, which is what
    lets the bucket's rule name the endpoint's host rather than its addresses.
    """
    c = crds.cilium.v2
    egress = [
        c.CiliumNetworkPolicySpecEgressArgs(to_endpoints=[c.CiliumNetworkPolicySpecEgressToEndpointsArgs()]),
        c.CiliumNetworkPolicySpecEgressArgs(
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
        ),
    ]
    if bucket:
        host = urlsplit(conventions.B2_ACCOUNT.s3_endpoint).hostname
        egress.append(
            c.CiliumNetworkPolicySpecEgressArgs(
                to_fqdns=[c.CiliumNetworkPolicySpecEgressToFQDNsArgs(match_name=host)],
                to_ports=[
                    c.CiliumNetworkPolicySpecEgressToPortsArgs(
                        ports=[c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port='443', protocol='TCP')]
                    )
                ],
            )
        )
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
