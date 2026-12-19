"""The tripwire of the two layers `kluster.components.apps.storage` keeps for what VolSync lacks.

Each layer answers the behavior of a release of VolSync, and goes once a
release has what it stands in for (`VOLSYNC_READ`). Renovate moves the
chart's pin in a pull request that shows neither, so a pin whose source
nobody read fails here, and names what to read.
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
    `_egress_block` takes its `api_clients` as, which one declaration then stands for.
-   What a claim's restore leans on, which no layer answers: a sync runs exactly when the manual tag differs from the
    recorded one (`internal/controller/statemachine/machine.go`, `shouldSync`); a cache takes the class it names, and
    the data volume's where it names none (`mover/restic/mover.go`, `ensureCache`); and the mover restores the first
    copy at or before `restoreAsOf`, then `previous` further, and nothing where there is none
    (`mover-restic/entry.sh`, `select_restic_snapshot_to_restore`).
"""


def test_the_layers_for_what_volsync_lacks_were_read_at_the_release_the_chart_installs() -> None:
    """A release that fixed the defect would leave a layer standing for nothing, and one that moved what it leans on would break it unseen."""
    installed = Versions(read_project(ROOT / 'Pulumi.yaml')).chart['volsync'].version

    assert installed in storage.VOLSYNC_READ, (
        f'VolSync {installed} is none of the releases the layers were read at, {", ".join(storage.VOLSYNC_READ)}.\n'
        f'{TO_READ}'
    )
