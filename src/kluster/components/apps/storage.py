"""The application base's storage: a claim on a node, a claim on the NAS, and a claim on a node volume.

Each kind of claim that outlives its pod has a call (declarative/workloads.md
§2). A cache that lives as long as its pod is the pod's own to declare, as a
generic ephemeral volume (cluster/storage.md §2):

-   **`claim`** is the one call for a claim on a node, which is of `local`.
    Its `retention` is required: `backed(<class>, <key>)`, a retention class
    (`conventions.backup`) with the namespace's writer key, which backs the
    claim up to the bucket on the class's schedule, or `off('<reason>')`,
    which emits the claim alone and takes no key, so that an unbacked claim is
    a decision on record rather than an omission.
-   **`nas_claim`** is a static PersistentVolume over a path of the host's one
    export and its claim, for data the cluster does not own, scheduled to the
    home site alone, since no node elsewhere can reach the export. A read-only
    one takes a `retention`, `backed(<class>, <key>)`, which backs up what is
    at the path.
-   **`node_volume_claim`** is a static PersistentVolume over the dataset of a
    node volume and its claim, on the node that carries the volume, for data
    that outlives the cluster's record of it. The volume's row says where the
    dataset lies.

The volume and the claim of a static pair are named with a digest of what
neither can change once it exists, so a change to any of it is a new volume
and claim.

**A backed claim** carries a VolSync `ReplicationSource` with the restic mover,
to the repository at `conventions.repo_path` of its namespace and its
base name. The repository's password is generated into state, and its Secret
is a SealedSecret under the base name that carries the namespace's sealed
writer key, with the password and the repository in its template: in state,
and in clear in the SealedSecret object, which is the residual the security
audit records. The password is protected, since restic opens a repository
under no other password; a land retried after a revert, whose password is a
new one, initializes the path its rollback hid (storage.md §3.3, §5).

**A backed claim starts from a copy of itself**, through the snapshots of
`local`, which its backup goes through as well. Its data source is a
`ReplicationDestination` of its own name (`_restore`), which restores the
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
no copy is taken of a claim that is still being restored. The claim keeps its
pod as any volume does (`kluster.lib.k8s.Keeper.VOLUME`), so a pod may mount it
beside a node volume's claim. It mounts no second `Claim`: it carries one
claim's label, and runs as the user of one claim's movers.

**A claim on the NAS is backed up by the same means**, a source with the
restic mover, a protected password and a Secret, to the archive bucket
(`kluster.components.backup.archive`) in place of the backup bucket. What its
source does otherwise, and why, is `_COPIES_OF_NAS`. It restores nothing by
itself, since the bucket hands a file out hours after it is asked for it, so
a person does (operations.md §12.6). Once a year a job drops from its
repository what nothing uses any more (`_cleaning`).

**A claim's name carries a generation, and so do the objects that back it up
and restore it**, while its repository, its password and its Secret are keyed
by the base name. Raising it makes a claim of a new name in place of the one
before, for a change a bound claim does not take, such as a smaller size: the
new claim starts from the newest copy the repository holds, or empty under
`off`, and the one before is deleted with its data.

**What a claim asks of the pod that mounts it is recorded on it**, and
`kluster.components.apps.pod` writes it into the pod. Each kind of claim
records its hold (`constraints`). A claim on the NAS holds its pod to the home
site, which the pod states. A claim bound on a node keeps its pod to that node,
which the scheduler reads from the volume, so the pod states no affinity for
it and runs at the held priority, ahead of free pods that could otherwise fill
the node it can run nowhere else than (`kluster.lib.k8s.kept`). A `Claim`
records two things more: the user the pod runs as (`uid`), whose number is the
`fsGroup` the claim's root opens to; and the label its restore finds the pod's
node by, where it is backed. The pod of a `Claim` writes in a blockio class,
which `pod` gives it, and a mover carries none: VolSync gives its pod labels
alone, and no annotation.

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
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Citation
from kluster.conventions.schedule import ScheduledJob
from kluster.conventions.sealed import SealingScope
from kluster.lib.k8s import (
    HOME_NODE_SELECTOR,
    HOME_NODE_SELECTOR_JSON,
    UNCONSTRAINED,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Keeper,
    Memory,
    Resources,
    SecretTemplate,
    at_home,
    kept,
    node_selector,
    restricted_container,
    restricted_pod,
    sealed_secret,
)
from kluster.lib.versions import versions

__all__ = (
    'CLAIM_LABEL',
    'CLEANING',
    'CLEANING_PLAYBOOK',
    'KUBERNETES_READ',
    'MOVER_LABEL',
    'MOVER_RESOURCES',
    'NAS_MOVER_RESOURCES',
    'VOLSYNC_READ',
    'AsOf',
    'Backed',
    'Claim',
    'NasClaim',
    'NodeVolumeClaim',
    'Off',
    'backed',
    'claim',
    'claim_name',
    'cleaning_job',
    'nas_claim',
    'node_volume_claim',
    'off',
)

#: The label every mover of a claim carries, with the claim's base name as its
#: value: what the allow for its traffic selects.
MOVER_LABEL = f'{conventions.LABEL_DOMAIN}/volsync-mover'

#: The label of a pod that mounts a claim which restores itself, with the
#: claim's name as its value: what the restore's mover finds its node by.
CLAIM_LABEL = f'{conventions.LABEL_DOMAIN}/claim'

#: The VolSync releases whose source the layers over it were read at, which
#: `tests/test_volsync_layers.py` holds the chart's pin to. Each layer answers
#: something VolSync lacks. Two are here, each whole in its one place:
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
#:
#: The third is **a mover's class**, which `kluster.components.backup.volsync`
#: sets on the Job of every mover asked for here (`_mover_priority`). Removed
#: once VolSync takes a mover's priority class, which `_restic` and
#: `_restore` then set.
#:
#: A runbook step leans on the same releases and has no layer here: a source
#: resumed from a hold has its clone deleted first (operations.md §3.8, "A
#: source is held"), because `paused` only sets the mover's Job to no pods, so
#: a sync that comes due still makes the clone, and a clone that exists is
#: used as it is. The step goes once a held source makes no clone, or a
#: resumed one makes its clone again. The backup of a claim on the NAS leans on
#: what VolSync makes of a prune's interval and has no layer either
#: (`_COPIES_OF_NAS`).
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

#: What the movers of a claim of `local` ask for and are held to.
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
        "mover's Job has retries left. restic's memory grows with the repository's index and the claim's files, and "
        'the claims still to land are larger than the ones backed today, so their first backups are the reading'
    ),
)

#: What the movers of a claim on the NAS ask for and are held to.
NAS_MOVER_RESOURCES = Resources(
    Memory(request=256, limit=2048),
    Cpu(request=100, limit=500),
    Estimate(
        "no copy has been read on this cluster. The limit is over the other movers' because restic holds the packs it "
        'has yet to send in `/tmp`, which VolSync has in memory, and these are four times as large. Its first copy of '
        '1.3 GiB of files, by the image of VolSync 0.17.0 at a CPU limit of 500m and over a link held to the 14 MB/s of '
        'the uplink, held 1,048 MiB that the kernel cannot take back, which a limit of 1 GiB kills. A copy of what '
        'changed since took 50 to 80 MiB. The index of the whole library adds some 50 MiB. On the worker, the one node '
        'such a claim is mounted on, two such movers at their limit are 4 GiB of the 27 GiB that are left there with '
        'immich at its limits and every other peak at once (cluster/nodes.md §4.2). The first copy took 11 CPU-seconds '
        "a gigabyte, which is a sixth of a core at that rate, so the CPU limit is the other movers'"
    ),
)

#: The label the kubelet puts on every node with its name: the topology a
#: restore's mover joins a pod that mounts its claim on.
_HOSTNAME_LABEL = 'kubernetes.io/hostname'

#: The cluster's DNS, the CoreDNS Talos bootstraps, as Cilium names its pods:
#: its namespace, and the label upstream's manifest gives them, which Talos's
#: keeps.
_CLUSTER_DNS = {'io.kubernetes.pod.namespace': 'kube-system', 'k8s-app': 'kube-dns'}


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
class Claim:
    """What `claim` emitted, under the `name` the workload mounts it by."""

    name: str
    claim: k8s.core.v1.PersistentVolumeClaim
    source: crds.volsync.v1alpha1.ReplicationSource | None
    """The restic source of a claim under a retention class."""
    password: random.RandomPassword | None
    repository: crds.bitnami.v1alpha1.SealedSecret | None
    movers: crds.cilium.v2.CiliumNetworkPolicy | None
    """The allow for the traffic of a backed claim's movers."""
    uid: int
    """The user the workload runs as, and the group its pod gives the claim's root to, which its movers share."""
    constraints: Constraints
    """The claim's own hold, which a pod that mounts it states: the node the claim is bound on."""
    pod_labels: Mapping[str, str]
    """The labels the workload's pod carries for the claim: the one its restore's mover finds its node by, or nothing."""


def claim(
    resource_name: str,
    name: str,
    size: int,
    retention: Backed | Off,
    *,
    namespace: str,
    uid: int,
    generation: int = 0,
    protect: bool = False,
    opts: pulumi.ResourceOptions | None = None,
) -> Claim:
    """A claim on a node, of `local`, backed up by its retention class or `off`.

    Under a class it emits, beside the claim, the restic source, the password
    generated in state, the repository Secret, and what restores the claim:
    the destination its data source names, and the Job that has a refused
    mover made again and deletes the restore's image once the claim is
    filled, with the allow for the movers' traffic. Under `off` it emits the
    claim alone.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The base name, which the claim's of each generation, the
        repository's path and its Secret are derived from.
    :param size: The claim's size, in GiB.
    :param retention: `backed(<class>, <key>)` or `off('<reason>')`.
        The copy a backed claim starts from is the newest, or
        `backed`'s `restore_as_of`. Under `backed`, the key is the ciphertext
        of the namespace's sealed writer key, as the program read it, sealed
        namespace-wide so that it opens under the repository Secret's name
        (`kluster.lib.k8s.sealed_ciphertext`). The class and the key are one
        value because each is correct only with the other: a claim under a
        class with no key, and a claim under `off` with one, do not
        type-check. `off` has no writer scope, so a namespace's `volsync`
        family is minted only where a claim of it is under a class
        (`conventions.backup.BACKED_NAMESPACES`), and the key a namespace
        whose claims are all `off` could hand is one of another family.
    :param namespace: The application's namespace, which the repository's
        path is under; the caller's `opts` carries the dependency on the
        Namespace resource, since this is a plain name.
    :param uid: The user the workload runs as, and so every mover, which has
        to read and write the data as the workload does; the mover's group
        and its volumes' group take the same number. The claim's root opens
        to the `fsGroup` of the pod that mounts it alone (cluster/storage.md
        §2), so the pod that mounts the claim runs as this number and states
        it as its `fs_group` (`kluster.lib.k8s.restricted_pod`), and the
        workload and its movers give the volume to one group.
    :param generation: The claim's generation, which its name carries. A
        raised one is a claim of a new name in place of the one before, which
        is deleted, for a change a bound claim does not take, such as a
        smaller size. The repository is the same under every generation, so a
        backed claim starts from its newest copy, without what was written
        since, and one under `off` starts empty.
    :param protect: Whether a claim is protected: a precious claim
        (storage.md §3.3). One is unprotected by a merge of its own ahead of
        the merge that raises its generation.
    """
    if size < 1:
        raise ValueError(f'{resource_name}: a claim is at least 1 GiB, and {name!r} asks for {size}')
    backing = retention if isinstance(retention, Backed) else None
    if backing is not None:
        _refuse_long_job(resource_name, name, generation)

    # One value for the workload's pod and for the restore's mover, which runs
    # on the node of a pod that carries it.
    label = {CLAIM_LABEL: claim_name(name, generation)}

    child = pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(protect=protect))
    target = _claim(
        resource_name,
        name,
        generation,
        size,
        restored=backing is not None,
        namespace=namespace,
        opts=child,
    )

    source: crds.volsync.v1alpha1.ReplicationSource | None = None
    password: random.RandomPassword | None = None
    repository: crds.bitnami.v1alpha1.SealedSecret | None = None
    movers: crds.cilium.v2.CiliumNetworkPolicy | None = None

    if backing is not None:
        password = _password(resource_name, opts)
        repository = _repository(
            resource_name,
            name,
            _COPIES_OF_LOCAL,
            namespace=namespace,
            password=password,
            writer_key=backing.writer_key.of(
                conventions.sealed.writer_key(namespace, conventions.BackupFamily.VOLSYNC)
            ),
            opts=opts,
        )
        source = _restic(
            f'{resource_name}-restic-g{generation}',
            claim_name(name, generation),
            claim_name(name, generation),
            name,
            _COPIES_OF_LOCAL,
            backing,
            namespace=namespace,
            uid=uid,
            opts=opts,
        )
        _restore(
            resource_name,
            name,
            generation,
            size,
            target,
            backing.restore_as_of,
            label,
            namespace=namespace,
            uid=uid,
            opts=opts,
        )
        _release(resource_name, name, generation, target, namespace=namespace, opts=opts)
        movers = _movers(resource_name, name, _COPIES_OF_LOCAL, namespace=namespace, opts=opts)

    return Claim(
        name=claim_name(name, generation),
        claim=target,
        source=source,
        password=password,
        repository=repository,
        movers=movers,
        uid=uid,
        constraints=kept(
            Keeper.VOLUME, f'its claim {claim_name(name, generation)!r} is bound on the node it is first placed on'
        ),
        pod_labels=label if backing is not None else {},
    )


def _refuse_long_job(resource_name: str, name: str, generation: int) -> None:
    """Refuse a backed claim whose restore's Job would be named past what a label holds.

    VolSync names the Job after the claim, and past that length the API
    refuses every pod of it, so the claim would wait for good.
    """
    job = _mover_job(claim_name(name, generation))
    if len(job) > _NAME_LIMIT:
        raise ValueError(
            f'{resource_name}: {name!r} would be restored by the Job {job!r}, past the {_NAME_LIMIT} characters a '
            'label of its pods may have, so the API would admit none of them'
        )


#: The longest name a Job may have whose pods the API admits: they carry it as
#: a label's value.
_NAME_LIMIT = 63


def _claim(
    resource_name: str,
    name: str,
    generation: int,
    size: int,
    *,
    restored: bool,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> k8s.core.v1.PersistentVolumeClaim:
    """The claim of one generation, whose data source, where it is `restored`, is the destination of its own name (`_restore`)."""
    # A bound claim's data source cannot change, so a claim takes the one its
    # retention gives it, or none, at a making alone. The API server writes
    # `dataSource` beside `dataSourceRef`.
    opts = pulumi.ResourceOptions.merge(
        opts, pulumi.ResourceOptions(ignore_changes=['spec.dataSourceRef', 'spec.dataSource'])
    )
    return k8s.core.v1.PersistentVolumeClaim(
        f'{resource_name}-g{generation}',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=claim_name(name, generation), namespace=namespace),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=list(_ACCESS_MODES),
            storage_class_name=conventions.SC_LOCAL,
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


@dataclass(frozen=True, kw_only=True)
class _Copies:
    """Where a claim's copies are kept and how its source makes them: all that differs by where the claim is."""

    bucket: str
    endpoint: str
    """The S3 endpoint the repository's address names."""
    host: str | None
    """The host restic speaks to for that address, and the one its movers are let out to."""
    called: str
    """What the bucket is called, in the allow's description."""
    settings: Mapping[str, str] = field(default_factory=dict[str, str])
    """restic's settings beside the repository and its password."""
    copy_method: str
    storage_class: str | None = None
    """The class of the volume a copy is made of, where one is made."""
    cache_access_modes: Sequence[str] | None = None
    """How the mover's cache is mounted, or `None` for as the claim is."""
    prune_interval_days: int | None = None
    """How often VolSync prunes, or `None` for its weekly default."""
    resources: Resources


#: A claim of `local`, copied to the backup bucket on B2.
_COPIES_OF_LOCAL = _Copies(
    bucket=conventions.BackupFamily.VOLSYNC.bucket,
    endpoint=conventions.B2_ACCOUNT.s3_endpoint,
    host=urlsplit(conventions.B2_ACCOUNT.s3_endpoint).hostname,
    called='the backup bucket',
    copy_method='Clone',
    # The clone class's layer (`VOLSYNC_READ`): the clone is of a class that
    # binds it on the claim's node before its mover is placed.
    storage_class=conventions.SC_LOCAL_CLONE,
    resources=MOVER_RESOURCES,
)

#: A read-only claim on the NAS, copied to the archive bucket on AWS:
#:
#: -   **Its packs are of the size the bucket tells them apart by**
#:     (`kluster.components.backup.archive`).
#: -   **VolSync's prune never comes due.** It reads whichever packs it wants to
#:     write anew, and on one that is archived it hangs until it is cut off.
#:     What is due is counted from the source's making, in hours of a 64-bit
#:     count of nanoseconds, which holds 106,751 days: a hundred years are
#:     inside it, and one that is past it would be due at once. `_cleaning`
#:     prunes in its place.
#: -   **It is copied as it is**, since a static volume has no clone. Files are
#:     read while immich may write beside them, so it is for files that are
#:     written once.
#: -   **Its cache is mounted for writing**, which VolSync would take from the
#:     claim, a read-only one.
#:
#: restic speaks to the bucket's own name at the region's dual-stack endpoint,
#: whatever endpoint the address names.
_COPIES_OF_NAS = _Copies(
    bucket=conventions.BUCKET_ARCHIVE,
    endpoint=f'https://s3.{conventions.BUCKET_ARCHIVE_REGION}.amazonaws.com',
    host=f'{conventions.BUCKET_ARCHIVE}.s3.dualstack.{conventions.BUCKET_ARCHIVE_REGION}.amazonaws.com',
    called='the archive bucket',
    settings={'RESTIC_PACK_SIZE': str(conventions.ARCHIVE_PACK_MIB)},
    copy_method='Direct',
    cache_access_modes=('ReadWriteOnce',),
    prune_interval_days=36500,
    resources=NAS_MOVER_RESOURCES,
)


def _password(resource_name: str, opts: pulumi.ResourceOptions | None) -> random.RandomPassword:
    """The password of a claim's repository."""
    return random.RandomPassword(
        f'{resource_name}-restic-password',
        length=64,
        # A Go template carries it in the SealedSecret, so it holds nothing
        # a template would read as an action.
        special=False,
        # The repository's only key, escrowed nowhere (credentials.md §3):
        # a new one would leave every snapshot taken so far unopened.
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(protect=True)),
    )


def _repository_url(copies: _Copies, namespace: str, name: str) -> str:
    """The repository of a claim's base name: the bucket's S3 endpoint, the bucket and the path."""
    path = conventions.repo_path(conventions.BackupFamily.VOLSYNC, namespace, name)
    return f's3:{copies.endpoint}/{copies.bucket}/{path}'


def _repository(
    resource_name: str,
    name: str,
    copies: _Copies,
    *,
    namespace: str,
    password: random.RandomPassword,
    writer_key: Mapping[str, str],
    opts: pulumi.ResourceOptions | None,
) -> crds.bitnami.v1alpha1.SealedSecret:
    """The repository Secret: the bucket's writer key, sealed, with the repository, its password and restic's settings in the template.

    Named for the claim rather than for the value's row, so it is declared
    here rather than through `kluster.lib.k8s.sealed_value`; `writer_key` is
    refused unless it was read for the namespace's VolSync row
    (`Ciphertext.of`).
    """
    return sealed_secret(
        f'{resource_name}-restic',
        name=name,
        namespace=namespace,
        encrypted_data=writer_key,
        template=SecretTemplate(
            data={
                'RESTIC_REPOSITORY': _repository_url(copies, namespace, name),
                'RESTIC_PASSWORD': password.result,
                **copies.settings,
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


def _resources(cls: Any, resources: Resources) -> Any:
    return cls(**resources.rendered())


def _restic(
    resource_name: str,
    source_name: str,
    claimed: pulumi.Input[str],
    name: str,
    copies: _Copies,
    backing: Backed,
    *,
    namespace: str,
    uid: int,
    cache: int | None = None,
    opts: pulumi.ResourceOptions | None,
) -> crds.volsync.v1alpha1.ReplicationSource:
    """The restic source `source_name` of the claim `claimed`, scheduled by its class, to the repository `name`, and annotated where the claim may be empty.

    Its mover mounts a clone of the claim, made for the sync and removed after
    it, or the claim itself, as `copies` has it.
    """
    v = crds.volsync.v1alpha1
    retention = backing.retention
    return v.ReplicationSource(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=source_name,
            namespace=namespace,
            labels={conventions.RETENTION_LABEL: retention.name},
            annotations=None if backing.may_be_empty is None else {conventions.MAY_BE_EMPTY: backing.may_be_empty},
        ),
        spec=v.ReplicationSourceSpecArgs(
            source_pvc=claimed,
            trigger=v.ReplicationSourceSpecTriggerArgs(schedule=retention.schedule),
            restic=v.ReplicationSourceSpecResticArgs(
                repository=name,
                copy_method=copies.copy_method,
                storage_class_name=copies.storage_class,
                # `local`, which binds the cache where its mover runs. VolSync
                # gives one that names no class the clone's, which would bind
                # it on a node of its own, and where nothing is cloned the
                # claim's, which provisions nothing.
                cache_storage_class_name=conventions.SC_LOCAL,
                cache_capacity=None if cache is None else _quantity(cache),
                cache_access_modes=None if copies.cache_access_modes is None else list(copies.cache_access_modes),
                prune_interval_days=copies.prune_interval_days,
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
                mover_resources=_resources(v.ReplicationSourceSpecResticMoverResourcesArgs, copies.resources),
                mover_pod_labels={MOVER_LABEL: name},
            ),
        ),
        opts=opts,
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
    label: Mapping[str, str],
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

    The mover requires the node of a pod that carries `label`, which a pod
    that mounts the claim does (`Claim.pod_labels`), so the image is made
    where the claim will be bound, and nothing is restored for a workload
    that has no pod. The scheduler does not look again by itself at a mover
    it refused for want of that pod, so the release Job has such a mover made
    again (`_MOVER_AGAIN`).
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
                mover_resources=_resources(v.ReplicationDestinationSpecResticMoverResourcesArgs, MOVER_RESOURCES),
                mover_pod_labels={MOVER_LABEL: name},
                mover_affinity=v.ReplicationDestinationSpecResticMoverAffinityArgs(
                    pod_affinity=v.ReplicationDestinationSpecResticMoverAffinityPodAffinityArgs(
                        required_during_scheduling_ignored_during_execution=[
                            v.ReplicationDestinationSpecResticMoverAffinityPodAffinityRequiredDuringSchedulingIgnoredDuringExecutionArgs(
                                label_selector=v.ReplicationDestinationSpecResticMoverAffinityPodAffinityRequiredDuringSchedulingIgnoredDuringExecutionLabelSelectorArgs(
                                    match_labels=label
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


def _movers(
    resource_name: str,
    name: str,
    copies: _Copies,
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The allow for a claim's movers: inside the namespace, to the cluster's DNS, and to the bucket of its copies.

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
        c.CiliumNetworkPolicySpecEgressArgs(
            to_fqdns=[c.CiliumNetworkPolicySpecEgressToFQDNsArgs(match_name=copies.host)],
            to_ports=[
                c.CiliumNetworkPolicySpecEgressToPortsArgs(
                    ports=[c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(port='443', protocol='TCP')]
                )
            ],
        ),
    ]
    return c.CiliumNetworkPolicy(
        f'{resource_name}-movers',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{name}-movers', namespace=namespace),
        spec=c.CiliumNetworkPolicySpecArgs(
            description=f"Let the movers of {name!r} reach the namespace, the cluster's DNS and {copies.called}.",
            endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels={MOVER_LABEL: name}),
            egress=egress,
        ),
        opts=opts,
    )


#: What a static volume and its claim state as their size, which neither NFS nor
#: a `local` volume enforces: the claim's request has only to fit the volume's
#: capacity.
_NOMINAL_SIZE = '1Gi'

#: How many hex digits of the digest the name of a static pair carries.
_DIGEST_DIGITS = 8


def _static_pair(
    logical_name: str,
    name: str,
    source: k8s.core.v1.NFSVolumeSourceArgs | k8s.core.v1.LocalVolumeSourceArgs,
    selector: tuple[k8s.core.v1.NodeSelectorArgs, Mapping[str, Any]],
    *,
    namespace: str,
    access: str,
    storage_class: str,
    opts: pulumi.ResourceOptions | None,
) -> tuple[k8s.core.v1.PersistentVolume, k8s.core.v1.PersistentVolumeClaim]:
    """A static PersistentVolume over `source`, on the nodes `selector` admits, and the one claim it is bound to.

    The two are bound by name, each naming the other, under a class no
    StorageClass answers to, so no provisioner touches either. The volume
    reclaims `Retain`, so deleting either object never touches the data.

    **Their name carries what neither can change.** The API server refuses a
    change to a volume's source and node affinity once it exists, and to a
    claim's spec, whose request only a class that allows expansion may grow;
    so `name` is a base name, and both objects carry it with a digest of those
    fields as declared. A change to any of them is a volume and a claim
    of a new name: both are created, the workload, which mounts the claim by
    its name, rolls onto the new one, and the old claim and volume are deleted
    after it, unmounted and then unbound.
    """
    typed_selector, json_selector = selector
    nfs = source if isinstance(source, k8s.core.v1.NFSVolumeSourceArgs) else None
    local = source if isinstance(source, k8s.core.v1.LocalVolumeSourceArgs) else None
    requests = {'storage': _NOMINAL_SIZE}
    # Each value below is the one the specs further down declare, as the
    # Kubernetes API spells the field: the volume's source and node affinity,
    # and the claim's spec but its `volumeName`, which is this name itself.
    fixed = {
        'volume': {
            **({'nfs': {'server': nfs.server, 'path': nfs.path, 'readOnly': nfs.read_only}} if nfs else {}),
            **({'local': {'path': local.path}} if local else {}),
            'nodeAffinity': {'required': json_selector},
        },
        'claim': {
            'accessModes': [access],
            'storageClassName': storage_class,
            'resources': {'requests': requests},
        },
    }
    canonical = json.dumps(fixed, sort_keys=True, separators=(',', ':'))
    pair_name = f'{name}-{hashlib.sha256(canonical.encode()).hexdigest()[:_DIGEST_DIGITS]}'
    volume = k8s.core.v1.PersistentVolume(
        logical_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{namespace}-{pair_name}'),
        spec=k8s.core.v1.PersistentVolumeSpecArgs(
            capacity={'storage': _NOMINAL_SIZE},
            access_modes=[access],
            persistent_volume_reclaim_policy='Retain',
            storage_class_name=storage_class,
            claim_ref=k8s.core.v1.ObjectReferenceArgs(namespace=namespace, name=pair_name),
            nfs=nfs,
            local=local,
            node_affinity=k8s.core.v1.VolumeNodeAffinityArgs(required=typed_selector),
        ),
        opts=opts,
    )
    bound = k8s.core.v1.PersistentVolumeClaim(
        logical_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=pair_name, namespace=namespace),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=[access],
            storage_class_name=storage_class,
            volume_name=volume.metadata.name,
            resources=k8s.core.v1.VolumeResourceRequirementsArgs(requests=requests),
        ),
        opts=opts,
    )
    return volume, bound


#: What a pod that mounts the NAS states: the home site, which alone reaches
#: the export. The volume's node affinity already places the pod there; the
#: pod states it too, so that it is held as a pod at home is.
_ON_THE_NAS = at_home("mounts the NAS's export, which only the home site reaches (physical/homelab-host.md §5)")


@dataclass(frozen=True)
class NasClaim:
    """What `nas_claim` emitted: the volume, bound to its claim alone, and the claim."""

    volume: k8s.core.v1.PersistentVolume
    claim: k8s.core.v1.PersistentVolumeClaim
    read_only: bool
    """Whether the volume is mounted read-only, which a pod that mounts the claim carries onto its volume and every container mount of it."""

    @property
    def constraints(self) -> Constraints:
        """What a pod that mounts it states: the home site."""
        return _ON_THE_NAS


def nas_claim(
    resource_name: str,
    name: str,
    path: str,
    *,
    namespace: str,
    read_only: bool,
    retention: Backed | None = None,
    cache: int = 1,
    opts: pulumi.ResourceOptions | None = None,
) -> NasClaim:
    """A static PersistentVolume over `path` under the host's one export, and its claim, at the home site alone.

    For data the cluster does not own, whose safety net is the source's own
    regime unless it takes a `retention`. The export is reachable from the worker
    and from no other node (physical/homelab-host.md §5), so the volume's node
    affinity is the home site's (`kluster.lib.k8s.HOME_NODE_SELECTOR`), and
    the scheduler places every pod that mounts it there. The volume and its
    claim are a static pair (`_static_pair`): removing either never touches
    the data, and a change to what neither can change is a pair of a new name.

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
    :param retention: `backed(<class>, <key>)`, for a read-only claim alone,
        whose movers read it and write to nothing: what is at `path` is backed
        up to the archive bucket, as `claim` backs up one on a node, in the
        repository of `name`. The key is the archive bucket's sealed writer
        key. `restore_as_of` is refused, since no claim on the NAS is
        restored by being made. The bucket is the caller's to declare ahead
        of it, by `opts`, and to have archive that repository
        (`kluster.components.backup.archive`).
    :param cache: The size of the volume its mover keeps the repository's
        index and trees in, in GiB, which a copy fails on once it is full. It
        has to hold every tree written between two cleanings, and the pool it
        is of counts it at this size (`conventions.HOMELAB_POOL_DISK_GIB`).
    """
    parts = [part for part in path.split('/') if part]
    if path.startswith('/') or '..' in parts or '.' in parts:
        raise ValueError(f'{resource_name}: a NAS path is relative to the export and stays under it, not {path!r}')
    volume, bound = _static_pair(
        f'{resource_name}-nas',
        name,
        k8s.core.v1.NFSVolumeSourceArgs(
            server=str(conventions.HOMELAB_HOST_LEG_IPV4),
            path='/'.join([conventions.NAS_EXPORT, *parts]),
            read_only=read_only,
        ),
        (HOME_NODE_SELECTOR, HOME_NODE_SELECTOR_JSON),
        namespace=namespace,
        access='ReadOnlyMany' if read_only else 'ReadWriteMany',
        storage_class=conventions.SC_NAS,
        opts=opts,
    )
    if retention is not None:
        if not read_only:
            raise ValueError(f'{resource_name}: a claim on the NAS is backed up through a read-only claim of its own')
        if retention.restore_as_of is not None:
            raise ValueError(
                f'{resource_name}: a claim on the NAS restores nothing when it is made, so it names no copy'
            )
        _back_up(resource_name, name, bound.metadata.name, retention, namespace=namespace, cache=cache, opts=opts)
    return NasClaim(volume=volume, claim=bound, read_only=read_only)


#: The user of the movers of a claim on the NAS, `nobody`: the export reads
#: every client's files as its anonymous user (`conventions.NAS_EXPORT`).
_NAS_MOVER_USER = 65534


def _back_up(
    resource_name: str,
    name: str,
    claimed: pulumi.Input[str],
    backing: Backed,
    *,
    namespace: str,
    cache: int,
    opts: pulumi.ResourceOptions | None,
) -> None:
    """The backup of the claim `claimed` on the NAS: its source, its repository's password and Secret, its movers' allow, and its cleaning."""
    row = conventions.sealed.ARCHIVE_WRITER_KEY
    if namespace != row.namespace:
        raise ValueError(
            f"{resource_name}: the archive bucket's writer key is sealed to {row.namespace!r}, so no Secret opens it "
            f'in {namespace!r}'
        )
    repository = _repository(
        resource_name,
        name,
        _COPIES_OF_NAS,
        namespace=namespace,
        password=_password(resource_name, opts),
        writer_key=backing.writer_key.of(row),
        opts=opts,
    )
    movers = _movers(resource_name, name, _COPIES_OF_NAS, namespace=namespace, opts=opts)
    behind = pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[repository, movers]))
    _ = _restic(
        f'{resource_name}-restic-source',
        name,
        claimed,
        name,
        _COPIES_OF_NAS,
        backing,
        namespace=namespace,
        uid=_NAS_MOVER_USER,
        cache=cache,
        opts=behind,
    )
    _cleaning(resource_name, name, namespace=namespace, opts=behind)


# -- The yearly cleaning of a repository in the archive bucket -----------------

#: What the cleaning runs. **It drops whole packs alone**, those in which
#: nothing is used any more, and reads none that is archived. By its defaults
#: restic writes the packs that are partly used anew, once over 5 % of the
#: repository is unused, and reads each of them for that:
#:
#: -   `--repack-cacheable-only` keeps every pack of files in which anything is
#:     used, whatever reason there is to write it anew. Those of trees, which
#:     are read at once, it may write anew.
#: -   `--max-unused unlimited` takes the 5 % away, so that unused space is no
#:     reason to begin with.
#: -   `--pack-size 16`, in MiB, is for the packs of trees it does write anew,
#:     since it gathers small ones into packs of the size it is given. At the
#:     repository's own size, a year's trees could fill one, and the bucket
#:     would archive it. So every prune of such a repository has this option,
#:     the one a person runs (operations.md §12.6) among them.
CLEANING = ('restic', 'prune', '--max-unused', 'unlimited', '--repack-cacheable-only', '--pack-size', '16')

#: On January 10th at 23:00 UTC, eleven hours and more from the copies of every
#: class: a prune holds the repository alone, and a copy that meets it fails. A
#: run that its deadline ends takes its lock with it.
_CLEANING_SCHEDULE = '0 23 10 1 *'
_CLEANING_PERIOD = timedelta(days=365)
_CLEANING_DEADLINE = timedelta(hours=1)

#: Where the response to a cleaning's alerts is written.
CLEANING_PLAYBOOK = Citation('docs/operations.md', '12.6')

#: The cleaning's. It reads the index and the trees.
_CLEANING_RESOURCES = Resources(
    Memory(request=256, limit=1024),
    Cpu(request=100, limit=500),
    Estimate(
        'no run has been read on this cluster. The image of VolSync 0.17.0, over a repository with the directories of the '
        'whole library and one blob for each of its 96,761 files, peaked at 62 MiB and took 2 CPU-seconds. The library '
        'has some six blobs a file, and the memory grows with them. The limit stops a run that grows without end'
    ),
)


def cleaning_job(namespace: str, name: str) -> ScheduledJob:
    """The cleaning of the repository `name` as the scheduled-job family reads it.

    Its *stale* alert is over the last success, or the CronJob's making where
    it has none, so a CronJob that is made again is given its year and a half
    anew. Its *failed* alert stands until a run succeeds, which the next one
    by the schedule is a year away from: one is run by hand.
    """
    return ScheduledJob(
        alert='ArchiveCleaning',
        does='归档仓库的年度清理',
        means='已删除照片占的空间没有释放，归档桶会一直为它们付费；照片的备份本身不受影响。',
        namespace=namespace,
        cronjob=f'{name}-archive-cleaning',
        period=_CLEANING_PERIOD,
        deadline=_CLEANING_DEADLINE,
        playbook=CLEANING_PLAYBOOK,
    )


def _cleaning(resource_name: str, name: str, *, namespace: str, opts: pulumi.ResourceOptions | None) -> None:
    """The CronJob that runs `CLEANING` over the repository `name`, as its movers reach it, and the family's rules over it.

    One for each repository, so that one that fails keeps none of the others
    from being cleaned, and its alert says which it is.
    """
    job = cleaning_job(namespace, name)
    resource = f'{resource_name}-cleaning'
    metadata = k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=namespace)
    pod = k8s.core.v1.PodSpecArgs(
        automount_service_account_token=False,
        restart_policy='Never',
        **UNCONSTRAINED.pod_fields(),
        security_context=restricted_pod(_NAS_MOVER_USER),
        containers=[
            k8s.core.v1.ContainerArgs(
                name='restic',
                # The movers' own, so what reads the repository is what wrote it.
                image=str(versions.image['volsync-mover']),
                command=list(CLEANING),
                env=[k8s.core.v1.EnvVarArgs(name='RESTIC_CACHE_DIR', value='/tmp/cache')],
                env_from=[
                    k8s.core.v1.EnvFromSourceArgs(secret_ref=k8s.core.v1.SecretEnvSourceArgs(name=name)),
                ],
                resources=_CLEANING_RESOURCES.requirements(),
                security_context=restricted_container(),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='scratch', mount_path='/tmp')],
            )
        ],
        volumes=[
            # The index, and the trees of every snapshot that is kept: at most
            # 42, and 22 MB each of the whole library, so under 1 GB.
            k8s.core.v1.VolumeArgs(name='scratch', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='4Gi'))
        ],
    )
    _ = k8s.batch.v1.CronJob(
        resource,
        metadata=metadata,
        spec=k8s.batch.v1.CronJobSpecArgs(
            schedule=_CLEANING_SCHEDULE,
            concurrency_policy='Forbid',
            successful_jobs_history_limit=1,
            failed_jobs_history_limit=1,
            job_template=k8s.batch.v1.JobTemplateSpecArgs(
                spec=k8s.batch.v1.JobSpecArgs(
                    # A failed run is reported, not retried behind the alert.
                    backoff_limit=0,
                    active_deadline_seconds=int(job.deadline.total_seconds()),
                    template=k8s.core.v1.PodTemplateSpecArgs(
                        metadata=k8s.meta.v1.ObjectMetaArgs(labels={MOVER_LABEL: name}), spec=pod
                    ),
                )
            ),
        ),
        opts=opts,
    )
    _ = operator_object(
        resource,
        kind='VMRule',
        metadata=metadata,
        spec={'groups': [rule_group_spec(RuleGroup(job.cronjob, scheduled_job_rules(job)))]},
        opts=opts,
    )


@dataclass(frozen=True)
class NodeVolumeClaim:
    """What `node_volume_claim` emitted: the volume, bound to its claim alone, and the claim."""

    volume: k8s.core.v1.PersistentVolume
    claim: k8s.core.v1.PersistentVolumeClaim
    constraints: Constraints
    """What a pod that mounts it states: the hold of the node volume."""


def node_volume_claim(
    resource_name: str,
    name: str,
    row: str,
    *,
    namespace: str,
    opts: pulumi.ResourceOptions | None = None,
) -> NodeVolumeClaim:
    """A static PersistentVolume over the dataset of the node volume `row`, and its claim, on the node that carries it.

    For a dataset that outlives the cluster's record of it, which nothing
    backs up, so it takes no retention (cluster/storage.md §6). The volume's
    node affinity is the label of the node carrying the row
    (`conventions.NODE_VOLUME_LABEL`), so the scheduler places every pod that
    mounts it there, and the pair stays as it is where the row moves to
    another node. The volume and its claim are a static pair
    (`_static_pair`): removing either never touches the data, and a change to
    what neither can change is a pair of a new name.

    **The row says where the dataset lies** (`conventions.node_volume_directory`),
    and nothing makes the directory. Where it is absent, because the volume is
    not mounted or its disk is new, the kubelet refuses the volume and the pod
    waits, with nothing written.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The claim's base name in its namespace; the claim is named
        `NodeVolumeClaim.claim`'s `metadata.name`, which a pod mounts.
    :param row: The row of `conventions.NODE_VOLUMES`; any other is refused.
    :param namespace: The claim's namespace; the caller's `opts` carries the
        dependency on the Namespace resource, since this is a plain name.
    """
    volume, bound = _static_pair(
        f'{resource_name}-node-volume',
        name,
        k8s.core.v1.LocalVolumeSourceArgs(path=conventions.node_volume_directory(row)),
        node_selector(conventions.NODE_VOLUME_LABEL, row),
        namespace=namespace,
        access='ReadWriteOnce',
        storage_class=conventions.SC_NODE_VOLUME,
        opts=opts,
    )
    return NodeVolumeClaim(
        volume=volume,
        claim=bound,
        constraints=kept(Keeper.NODE_VOLUME, f'its data is on the node that carries the node volume {row!r}'),
    )
