"""The tripwires of the layers over what VolSync and the scheduler lack.

`kluster.components.apps.storage` keeps all of them but one, the movers'
class, which is `kluster.components.backup.volsync`'s.

Each layer answers the behavior of a release, of VolSync (`VOLSYNC_READ`) or
of Kubernetes (`KUBERNETES_READ`), and goes once a release has what it stands
in for. Renovate moves either pin in a pull request that shows no layer, so a
pin whose source nobody read fails here, and names what to read.
"""

from __future__ import annotations

from pinned_image import ROOT

from kluster.components.apps import storage
from kluster.lib.versions import Versions, read_project

#: What a reader of another release of VolSync looks for, in its source, and
#: what each finding decides.
TO_READ = """\
Read each passage in the release's source, then add the release to `VOLSYNC_READ`, or remove the layer it no longer needs.

-   The clone's class (`_restic`): whether the mover of a source that copies `Clone` is still placed by nothing
    (`internal/controller/mover/restic/mover.go`, where `AffinityFromVolume` is asked for a `Direct` copy alone;
    backube/volsync#1019). Once it is placed beside the claim it copies, the source's two class fields go, and the
    `local-clone` class with them.
-   The release Job (`_release`): whether the volume populator still keeps the snapshot it filled a claim from
    (`internal/controller/volumepopulator_controller.go`, `cleanup`), and whether a ReplicationDestination has an
    option not to keep one. Once either holds, the Job goes, with its pin and what admits it in
    `kluster.lib.k8s`: `_CLAIM_RELEASES`, the statement of `application_namespace` that adds it, and the sequence
    `_egress_block` takes its `api_clients` as, which one declaration then stands for. While the mover made again
    (`KUBERNETES_READ`) stands, only the release goes, `_RELEASE` with its rights, and the Job stays.
-   What a claim's restore leans on, which no layer answers: a sync runs exactly when the manual tag differs from the
    recorded one (`internal/controller/statemachine/machine.go`, `shouldSync`); a cache takes the class it names, and
    the data volume's where it names none (`mover/restic/mover.go`, `ensureCache`); and the mover restores the first
    copy at or before `restoreAsOf`, then `previous` further, and nothing where there is none
    (`mover-restic/entry.sh`, `select_restic_snapshot_to_restore`).
-   What the mover made again (`_MOVER_AGAIN`) leans on, whose own tripwire is the Kubernetes one: the mover's Job is
    named `volsync-dst-<destination>` and its volume `volsync-<destination>-dest` (`mover/restic/mover.go`,
    `ensureJob` and `getDestinationPVCName`), and a Job that is gone is made again at once, the controller watching
    the Jobs it owns (`internal/controller/replicationdestination_controller.go`, `Owns`). Where a destination's mover
    is placed by the node its claim names, the layer goes (`KUBERNETES_READ`).
-   The movers' class (`_mover_priority` of `kluster.components.backup.volsync`), first whether `MoverConfig` takes a
    priority class (`api/v1alpha1/common_types.go`); once it does, the layer goes. Until then, what it leans on:
    whether each mover's Job is still made with the label `app.kubernetes.io/created-by: volsync`
    (`internal/controller/utils/labels.go`, `SetOwnedByVolSync`, called in the `ensureJob` of
    `mover/restic/mover.go`), and no Job but a mover's is; and whether `ensureJob` still sets the fields of the
    pod it knows one by one, `priorityClassName` none of them. One that wrote the pod's spec whole, or that field,
    would change the template of a Job that stands, and VolSync deletes a Job whose update is refused as immutable
    (`utils/reconcile.go`, `CreateOrUpdateDeleteOnImmutableErr`), which ends the mover.
-   What the resume of a held source leans on, which no layer answers (docs/operations.md §3.8, "A source is held"):
    `paused` only sets the mover's Job to no pods (`mover/restic/mover.go`, `ensureJob`), which `Synchronize` reaches
    after it has made the clone; a clone that exists is used and compared with nothing
    (`internal/controller/volumehandler/volumehandler.go`, `ensureClone`); and one that is deleted is made again at
    once, the controller watching the claims it owns (`internal/controller/replicationsource_controller.go`, `Owns`).
    Once a held source makes no clone, or a resumed one makes its clone again, the delete goes from the runbook.
"""

#: What a reader of another minor version of Kubernetes looks for, in the
#: scheduler's source, and what it decides.
SCHEDULER_TO_READ = """\
Read each passage in the version's source, under `pkg/scheduler`, then add the version to `KUBERNETES_READ`, or remove
the layer.

-   Which events bring back a pod that `InterPodAffinity` refused: `framework/plugins/interpodaffinity/plugin.go`,
    `EventsToRegister`.
-   Whether a pod the scheduler has placed and not yet bound raises one of them: `eventhandlers.go`, where an added
    pod's event waits for its `nodeName`, and an update of an assumed pod ends early. Once one is raised, the mover
    made again (`_MOVER_AGAIN`) goes, with everything `KUBERNETES_READ` names beside it.
-   Whether a claim is still given its node, `volume.kubernetes.io/selected-node`, only for a pod that has been placed:
    `framework/plugins/volumebinding/binder.go`, `AssumePodVolumes` and `BindPodVolumes`. The layer waits on it.
-   Whether the scheduler still tries a refused pod again by itself: `backend/queue/scheduling_queue.go`, where
    `flushUnschedulablePodsLeftover` runs every 30 s over the pods refused for longer than
    `DefaultPodMaxInUnschedulablePodsDuration`, five minutes. Without it a mover nothing makes again is never placed,
    and a restore depends on the release Job, which docs/cluster/storage.md §3.1 says it does not.
"""


def test_the_layers_for_what_volsync_lacks_were_read_at_the_release_the_chart_installs() -> None:
    """A release that fixed the defect would leave a layer standing for nothing, and one that moved what it leans on would break it unseen."""
    installed = Versions(read_project(ROOT / 'Pulumi.yaml')).chart['volsync'].version

    assert installed in storage.VOLSYNC_READ, (
        f'VolSync {installed} is none of the releases the layers were read at, {", ".join(storage.VOLSYNC_READ)}.\n'
        f'{TO_READ}'
    )


def test_the_layer_for_what_the_scheduler_lacks_was_read_at_the_version_the_nodes_run() -> None:
    """A scheduler that raises the event would leave the layer standing for nothing, and one that names a claim's node earlier would have it act too soon."""
    installed = Versions(read_project(ROOT / 'Pulumi.yaml')).kubernetes
    minor = installed.rpartition('.')[0]

    assert minor in storage.KUBERNETES_READ, (
        f'Kubernetes {installed} is of none of the versions whose scheduler was read, '
        f'{", ".join(storage.KUBERNETES_READ)}.\n{SCHEDULER_TO_READ}'
    )
