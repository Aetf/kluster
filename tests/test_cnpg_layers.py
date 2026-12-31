"""The releases that the layers of `kluster.components.apps.database` below a database's archive were read at.

`_STORE_RETRIES` answers the behavior of a release of CloudNativePG
(`CNPG_READ`) through the sidecar of a release of the Barman Cloud plugin
(`BARMAN_PLUGIN_READ`), and goes once CloudNativePG has what it stands in for.
Renovate moves either chart in a pull request that shows no layer, so a pin
whose source nobody read fails here, and names what to read.

`_STORE_CHECKSUMS`, for a defect of the sidecar's S3 client, needs no reading:
`tests/test_apps_database.py` runs the client itself, in the sidecar's image,
which is held here to the release the plugin's chart installs.
"""

from __future__ import annotations

import json

import pinned_image
from pinned_image import ROOT

from kluster.components.apps import database
from kluster.lib.versions import CHART, NAMESPACE, Versions, read_versions

#: What a reader of another release of CloudNativePG looks for, in its source,
#: and what each finding decides.
CNPG_TO_READ = """\
Read each passage in the release's source, then add the chart to `CNPG_READ`, or remove the layer.

-   Whether a WAL file that could not be fetched still reads to PostgreSQL as one that does not exist
    (cloudnative-pg/cloudnative-pg#12106). In `internal/cmd/manager/walrestore/cmd.go`, `run` writes the plugin's error
    to the log's trace level and goes on to `ErrNoBackupConfigured`, and `cmd/manager/main.go` exits 1 for that as for
    every error. PostgreSQL stops a recovery only at a status above 125 or a signal, and takes any other failure for
    the archive's end. The plugin does tell the two apart, by the code of its answer (its
    `internal/cnpgi/common/errors.go`, `classifyWALRestoreError`).
    -   Both still end alike: the retries stay.
    -   A failed fetch stops the recovery, or is tried again until the store answers: the retries go, with
        everything the comment on `_STORE_RETRIES` names. So does what stands for the same defect in the documents, the
        comparison of the new timeline with the archive after each recovery, which
        `kluster.scripts.make_again.verdict` makes (docs/cluster/storage.md §5, docs/operations.md §3.8).
-   Whether a call to the sidecar still has no bound in time: `internal/cnpi/plugin/connection`, where `unix.go` sets
    none and `remote.go` gives a plugin in another pod 30 seconds. Under a bound shorter than the retries last, a fetch
    ends at the bound: the retries stay, and reach no further than it.
-   Whether the `Cluster`'s `stopDelay` still bounds how long a stop of the instance waits for its last segments to be
    archived: `pkg/management/postgres/instance.go`, `TryShuttingDownSmartFast`, which gives it to the fast shutdown as
    its timeout, and the pod's grace period in `pkg/specs/pods.go`. Without it, a stop while the store is away lasts as
    many failed uploads as PostgreSQL tries, each as long as the retries last: weigh `AWS_MAX_ATTEMPTS` against it.
-   Whether a restore that CloudNativePG fails on purpose still spares a recovery, which would end there:
    `internal/cmd/manager/walrestore/streaming.go`, `checkStreamingRetry`, which fails one only where `standby.signal`
    stands, and a recovery is given `recovery.signal`.
-   Where a recovery runs, and what the operator says of one that fails, which `kluster.scripts.make_again.live` reads:
    `internal/controller/cluster_controller.go`, `reconcileFailedBootstrapPods`, which sets the phase
    `PhaseUnrecoverable` (`api/v1/cluster_types.go`) while the init container `bootstrap-instance` of the instance's pod
    has failed and not yet succeeded. The runbooks name the container too (docs/operations.md §3.8 and §9.1).
"""

#: What a reader of another release of the plugin looks for, in its source and
#: its sidecar's, and what each finding decides.
PLUGIN_TO_READ = """\
Move `BARMAN_CLOUD_SIDECAR` in `tests/pinned_image.py` to the release, by its tag and the digest the registry serves for
it. Read each passage in the release's source, then add the chart to `BARMAN_PLUGIN_READ`.

-   How long the tries last, which the sidecar's `botocore` decides (`containers/sidecar-requirements.txt`; in that
    release of it, `retries/standard.py`, `ExponentialBackoff`). At 1.43.126 the bound of the waits doubles from one
    second, and thirty tries last 255 seconds on average. At 1.45.5 it doubles from 50 milliseconds, and they last 213.
    There each retry also takes 14 from a quota of 500 (`RetryQuotaChecker`), which the listing and the download of one
    fetch share, so `AWS_MAX_ATTEMPTS` can be no more than 36. Where thirty last much under three minutes, raise it
    within what the quota allows.
-   Whether barman now asks again for a file cut off while it comes down, which it reads outside the client's tries: in
    the release of it the same file pins, `barman/cloud_providers/aws_s3.py`, `download_file`. Once it does, the
    sentence of docs/cluster/storage.md §5 on such a file goes, and the item on it beside `_STORE_RETRIES`.
-   Whether barman still sets no retries of its own, which would win over the variables: the same module, the
    `Config` of `_reinit_session`.
-   Whether the variables still reach barman: the plugin puts an `ObjectStore`'s
    `spec.instanceSidecarConfiguration.env` into the sidecar of each instance's pod, where its recovery runs too
    (`internal/cnpgi/operator/lifecycle_envs.go`, `collectAdditionalEnvs`), and runs barman with its own environment
    (`internal/cnpgi/common/wal.go`, `os.Environ`).
"""


def test_the_layer_for_what_cloudnativepg_lacks_was_read_at_the_release_the_chart_installs() -> None:
    """A release that fixed the defect would leave the retries standing for nothing, and one that bounds the sidecar's calls would cut them short unseen."""
    installed = Versions(read_versions(ROOT / 'versions')).chart['cloudnative-pg'].version

    assert installed in database.CNPG_READ, (
        f'the cloudnative-pg chart {installed} is none of those whose release was read, {database.CNPG_READ}.\n'
        f'{CNPG_TO_READ}'
    )


def test_the_retries_were_read_at_the_release_of_the_plugin_the_chart_installs() -> None:
    """The sidecar's client decides how long the declared tries last, so a release of the plugin can shorten them with nothing here changed."""
    installed = Versions(read_versions(ROOT / 'versions')).chart['plugin-barman-cloud'].version

    assert installed in database.BARMAN_PLUGIN_READ, (
        f'the plugin-barman-cloud chart {installed} is none of those whose release was read, '
        f'{database.BARMAN_PLUGIN_READ}.\n{PLUGIN_TO_READ}'
    )


def test_the_sidecar_the_suite_runs_is_the_release_the_plugins_chart_installs() -> None:
    """An older sidecar would hold the defect of its S3 client past the release that mends it, and pass over one that no longer heeds the setting."""
    recorded = json.loads((ROOT / 'packages' / 'crds' / 'app-versions.json').read_text())
    release = recorded[f'{NAMESPACE}:{CHART}-plugin-barman-cloud']['appVersion']

    assert pinned_image.BARMAN_CLOUD_SIDECAR.tag == release, (
        f'move BARMAN_CLOUD_SIDECAR, in tests/pinned_image.py, to {release} and the digest the registry serves for it'
    )
