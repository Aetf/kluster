"""The record of the pins the CRD bundle in `packages/crds` was rendered from.

Renovate moves a chart or manifest pin in `Pulumi.yaml`, and cannot run
`update_crds`, so a bump arrives with the bundle and the SDK generated from it
still describing the release before it. The record is what makes that visible:
`update_crds` writes beside the bundle every chart and manifest pin it read, as
the file held it, with the minor of the Kubernetes release it rendered for and
the tag it read the volume snapshot definitions at, and a test holds the record
to the block. A bump of one of those pins, a move of `versions:kubernetes` onto
another minor, or a new release of the snapshot controller is therefore red in
`checks` until someone runs `update_crds` on the branch, and a bump of a chart
pin the script reads nothing else from leaves this record as it is.

The chart and manifest pins are the kinds that carry what the bundle is
rendered from (`READ_KINDS`): the chart pins it renders definitions from, the
chart pins whose version names a source tree's ref, the chart pins carrying a
floor it checks, the chart pins it records a subchart of
(`pins.RECORDED_SUBCHARTS`), and every manifest pin.

`versions:kubernetes` is recorded by its minor alone, under a key of its own
(`KUBERNETES_MINOR`) outside the `versions:` namespace, where an entry is a
pin as the block holds it. A move within the minor leaves the record as it is
(docs/framework/pulumi.md §4 says why the minor). The snapshot controller's
image is recorded by its tag alone, under `SNAPSHOT_CONTROLLER_TAG`: the tag is
what the definitions are read at, so a digest that moves under it leaves the
record as it is.

Beside the pin record, in a file of its own, the script records the operator
version each chart it reads declares, its `Chart.yaml`'s `appVersion`, at the
version the pin names. That is a fact of the chart rather than of the block,
so it cannot live in the pin record, which a test rebuilds from the block
alone; it is what a pin elsewhere that has to agree with a chart's operator is
held to -- `kubeseal` in `mise.toml`, which seals for the sealed-secrets
controller the chart installs. A chart's entry also holds the `appVersion` of
each of its subcharts that something here is held to, which
`pins.RECORDED_SUBCHARTS` names: the chart's own `appVersion` says nothing of
an operator a subchart installs.

In a third file, the value paths every chart pin's chart has at the pinned
version (`values`). Helm ignores a value a chart does not have, so a component
handing its chart a key the chart dropped installs as before and says nothing;
a test holds every path a component sets to this record. It covers every chart
pin rather than the ones the script reads for definitions, since a component
can install a chart that has none, and each entry carries the version it was
read at, so any chart bump leaves it visibly stale.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from kluster.lib.versions import CHART, MANIFEST, NAMESPACE, ProjectFile, Versions
from kluster.scripts.update_crds import pins, sources
from kluster.scripts.update_crds.values import ValuePaths

#: Beside the bundle, in the directory the `packages:` entry names it in.
FILE_NAME = 'rendered-from.json'

#: The kinds of pin whose artifact the bundle is rendered from, or a chart
#: whose facts the run checks. Of the kinds outside it the script reads the
#: Kubernetes release, which the record holds by its minor
#: (`KUBERNETES_MINOR`), and the snapshot controller's image, which it holds by
#: its tag (`SNAPSHOT_CONTROLLER_TAG`); no other pin reaches a file the script
#: writes, so no stack file overriding one can part such a file from what is
#: installed.
READ_KINDS = (CHART, MANIFEST)

#: The record's key for the minor of `versions:kubernetes`, written `v<major>.<minor>`.
KUBERNETES_MINOR = 'kubernetes-minor'

#: The record's key for the tag the volume snapshot definitions were read at.
SNAPSHOT_CONTROLLER_TAG = 'snapshot-controller-tag'

#: Beside the pin record: the operator version each chart it reads declares.
APP_VERSIONS_FILE_NAME = 'app-versions.json'

#: Beside the pin record: the value paths each chart pin's chart has.
CHART_VALUES_FILE_NAME = 'chart-values.json'


def read_charts(project: ProjectFile) -> list[str]:
    """The `<name>` of every chart pin the script reads, in the file's order."""
    versions = Versions(project)
    trees = {tree.chart for tree in pins.SOURCE_TREES}
    read: list[str] = []
    for name in project.names(CHART):
        pin = versions.chart[name]
        if pin.definitions or pin.floor is not None or name in trees or name in pins.RECORDED_SUBCHARTS:
            read.append(name)
    return read


def record(project: ProjectFile) -> dict[str, object]:
    """Every chart and manifest pin the script reads, as the file holds it, the Kubernetes minor and the controller's tag.

    A pin is keyed as the file keys it. Each value is parsed on the way in, so
    a record is only ever written of a pin the program would accept.
    """
    versions = Versions(project)
    major, minor, _ = sources.version_tuple(versions.kubernetes)
    entries: dict[str, object] = {
        KUBERNETES_MINOR: f'v{major}.{minor}',
        SNAPSHOT_CONTROLLER_TAG: versions.image[pins.SNAPSHOT_CONTROLLER].tag,
    }
    for name in read_charts(project):
        entries[f'{NAMESPACE}:{CHART}-{name}'] = project.structured(f'{CHART}-{name}')
    for name in project.names(MANIFEST):
        _ = versions.manifest[name]
        entries[f'{NAMESPACE}:{MANIFEST}-{name}'] = project.structured(f'{MANIFEST}-{name}')
    return entries


def app_versions(project: ProjectFile, declared: Mapping[str, sources.AppVersions]) -> dict[str, object]:
    """Each chart the script reads, keyed as the pin record keys it, with the `appVersion` it declares.

    `declared` is chart name to what the run read off that chart's
    `Chart.yaml` and its recorded subcharts', which an entry holds under
    `subcharts` where the chart has any. Each entry carries the chart version
    it was read at, so a test can hold the file to the block's versions and a
    bump leaves it visibly stale, as it does the pin record.
    """
    versions = Versions(project)
    entries: dict[str, object] = {}
    for name in read_charts(project):
        entry: dict[str, object] = {'version': versions.chart[name].version, 'appVersion': declared[name].chart}
        if declared[name].subcharts:
            entry['subcharts'] = dict(declared[name].subcharts)
        entries[f'{NAMESPACE}:{CHART}-{name}'] = entry
    return entries


def chart_values(project: ProjectFile, read: Mapping[str, ValuePaths]) -> dict[str, object]:
    """Every chart pin, keyed as the pin record keys it, with the value paths its chart has.

    `read` is chart name to the paths the run read off that chart. Each entry
    carries the chart version it was read at, as `app_versions` does.
    """
    versions = Versions(project)
    return {
        f'{NAMESPACE}:{CHART}-{name}': read[name].entry(versions.chart[name].version) for name in project.names(CHART)
    }


def render(entries: dict[str, object]) -> str:
    """The record's text: sorted, indented JSON, so a diff of it reads entry by entry."""
    return json.dumps(entries, indent=2, sort_keys=True, ensure_ascii=False) + '\n'


def write(project: ProjectFile, directory: Path) -> Path:
    """Write the record into `directory`, the bundle's."""
    path = directory / FILE_NAME
    _ = path.write_text(render(record(project)), encoding='utf-8')
    return path


def write_app_versions(project: ProjectFile, declared: Mapping[str, sources.AppVersions], directory: Path) -> Path:
    """Write the operator versions the charts declare into `directory`, beside the pin record."""
    path = directory / APP_VERSIONS_FILE_NAME
    _ = path.write_text(render(app_versions(project, declared)), encoding='utf-8')
    return path


def write_chart_values(project: ProjectFile, read: Mapping[str, ValuePaths], directory: Path) -> Path:
    """Write the value paths every chart pin's chart has into `directory`, beside the pin record."""
    path = directory / CHART_VALUES_FILE_NAME
    _ = path.write_text(render(chart_values(project, read)), encoding='utf-8')
    return path
