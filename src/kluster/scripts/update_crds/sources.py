"""Getting CRD YAML out of the pinned sources, without a cluster.

Three shapes, because upstream ships CRDs three ways: inside a chart, as a
release asset, and as YAML that exists only in a source tree.
None of them reads a live cluster: what the script writes describes the
releases this repository pins, not whatever happens to be installed somewhere.

The pins are read out of `versions/` (`kluster.lib.versions.read_versions`),
through the parser the stack program reads them with, so the script and the program cannot
disagree on a pin's shape.
"""

# `ruamel.yaml` and `tqdm` are only partially typed, and this module is mostly
# glue over both.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess as sp
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any, cast

from ruamel.yaml import YAML
from tqdm import tqdm

from kluster.lib import Refused, release_assets, stack_environment, workstation
from kluster.lib.versions import ChartPin
from kluster.scripts import manual_run
from kluster.scripts.update_crds import pins, schemas, spellings
from kluster.scripts.update_crds.pins import SourceTree
from kluster.scripts.update_crds.values import ValuePaths, read_chart

log = logging.getLogger(__name__)

#: Anything else in a rendered chart is a workload, and not our business.
CRD_KIND = 'CustomResourceDefinition'

#: The file names a source tree contributes. Anything else in a definitions
#: directory is a README or a script.
YAML_SUFFIXES = ('.yaml', '.yml')

_GITHUB_API = 'https://api.github.com'
_GITHUB_RAW = 'https://raw.githubusercontent.com'


@dataclass(frozen=True)
class Definition:
    """One CustomResourceDefinition, with the two fields the selection turns on.

    The document is carried whole because the bundle carries it whole, but
    nothing downstream indexes it again: what the pipeline decides with —
    which group a definition belongs to, and which name makes it a duplicate —
    is read once, where the YAML stops being untyped.
    """

    name: str
    group: str
    document: dict[str, Any]


#: Wider than any line a definition holds, so the dumper never folds one, and
#: the widest the C emitter takes: it hands the width to libyaml as a C `int`,
#: and anything wider overflows.
UNFOLDED = 2**31 - 1


def _yaml() -> YAML:
    """A loader that keeps key order and refuses the round-trip machinery, and a dumper that folds nothing.

    CRD schemas are large and nothing here edits them in place, so the
    round-trip representer's comment bookkeeping is pure cost. Both halves are
    libyaml's, from `ruamel.yaml.clib` (the `oldlibyaml` extra):
    `YAML(typ='safe')` uses it when it imports, and falls back to pure Python
    without a word when it does not. The parser is why: the bundle is several
    megabytes, which the pure-Python parser takes seconds over. The emitter
    follows from it: the committed bundle is laid out as the C emitter lays it
    out -- a multi-line description single-quoted, each line break written as
    a blank line -- which the pure emitter's layout is not, so a dump without
    the extension is not the text the script writes. A test holds that both are
    the C ones, so a missing extension fails by name rather than as a slow run
    or a bundle that is no longer its own output.

    The width keeps the emitter from folding a scalar at its spaces, so a
    change to a description is the lines that changed rather than a refolded
    paragraph.
    """
    yaml = YAML(typ='safe')
    yaml.default_flow_style = False
    yaml.width = UNFOLDED
    return yaml


# --- Tools ----------------------------------------------------------------

#: The `[tools]` key `mise.toml` pins Helm under, which is also the binary's name.
HELM = 'helm'


def pinned_helm_version() -> str:
    """The Helm release `mise.toml` pins, as `helm version` spells it: with its leading `v`.

    The entry is a version, or a table carrying one under `version`, the two
    forms `mise.toml` writes a pin in; any other shape is refused by name.
    """
    path = workstation.repo_root() / stack_environment.MISE_TOML
    pinned: object = tomllib.loads(path.read_text())['tools'].get(HELM)
    version = cast('dict[str, object]', pinned).get('version') if isinstance(pinned, dict) else pinned
    if not isinstance(version, str) or not version:
        raise Refused(f'the `{HELM}` entry of {path} is {pinned!r}, neither a version nor a table carrying one')
    return f'v{version}'


def find_helm() -> Path:
    """The Helm `mise.toml` pins, from `PATH`, refused by name when it is missing or is another release.

    `mise x` puts the pinned release on `PATH`, installed from `mise.lock`,
    which holds the archive to its sha256. A run outside `mise x` finds
    whichever `helm` the host has, if any, so the binary is asked its version
    and held to the pin's: the pin is the Helm release the kubernetes
    provider renders charts with (`mise.toml`, the pin's comment), and any
    other release renders as no cluster here does. Asked before anything is
    fetched, so a wrong binary costs no download.
    """
    pinned = pinned_helm_version()
    located = shutil.which(HELM)
    if located is None:
        raise Refused(f'no `{HELM}` on PATH; run under `mise x --`, which puts the {pinned} mise.toml pins there')
    found = sp.check_output([located, 'version', '--template', '{{.Version}}'], text=True).strip()
    if found != pinned:
        raise Refused(
            f'the `{HELM}` on PATH, {located}, is {found}, not the {pinned} mise.toml pins; run under `mise x --`'
        )
    log.info(f'{HELM} {found}: {located}')
    return Path(located)


# --- The project file -------------------------------------------------------


def read_config(path: Path, *, required: bool = True) -> dict[str, object]:
    """The `config:` block of the Pulumi project or stack file at `path`, loaded.

    A stack file `pulumi stack init` has just written holds no block yet,
    which is a file configuring nothing rather than a broken one: `required`
    says which reading the caller wants.
    """
    document = _yaml().load(path.read_text())
    config = document.get('config') if isinstance(document, dict) else None
    if config is None and not required:
        return {}
    if not isinstance(config, dict):
        raise Refused(f'{path} has no `config:` block')
    return cast('dict[str, object]', config)


#: The `packages:` entry of `Pulumi.yaml` that generates the SDK, and the
#: extension parameter of that entry that names the manifest's path.
EXTENSION = 'crds'
MANIFEST_PARAMETER = 'crd-manifest'

#: The bundle's file name, beside the SDK's manifest.
BUNDLE_NAME = 'crds.yaml'


def bundle_path(path: Path) -> Path:
    """Where the bundle of the project whose `Pulumi.yaml` is at `path` stands: beside the SDK's manifest."""
    return sdk_manifest_path(path).with_name(BUNDLE_NAME)


def sdk_manifest_path(path: Path) -> Path:
    """The CRD manifest the `packages:` entry of the `Pulumi.yaml` at `path` generates its SDK from.

    The entry is the one place that names it: `pulumi install` reads the
    manifest from there, relative to the project, so the script writes it to
    that path rather than to one of its own. Refused by name when the entry is
    missing or names no manifest, or more than one.
    """
    document = _yaml().load(path.read_text())
    packages = document.get('packages') if isinstance(document, dict) else None
    entry = packages.get(EXTENSION) if isinstance(packages, dict) else None
    extensions = entry.get('extensions') if isinstance(entry, dict) else None
    if not isinstance(extensions, list):
        raise Refused(f'{path} has no `packages:` entry `{EXTENSION}` carrying `extensions:`')
    manifests = [
        value
        for item in extensions
        if isinstance(item, str)
        for key, separator, value in [item.partition('=')]
        if key == MANIFEST_PARAMETER and separator and value
    ]
    if len(manifests) != 1:
        raise Refused(
            f'the `packages:` entry `{EXTENSION}` of {path} names {len(manifests)} `{MANIFEST_PARAMETER}=` paths, not one'
        )
    return path.parent / manifests[0]


# --- Charts ---------------------------------------------------------------


@dataclass(frozen=True)
class AppVersions:
    """The `appVersion` a pinned chart declares, and the one each of its recorded subcharts does, by name."""

    chart: str
    subcharts: Mapping[str, str]


def _chart_location(pin: ChartPin) -> list[str]:
    """The arguments that make Helm fetch exactly the pinned chart.

    An OCI chart by its digest-pinned reference, which Helm pulls by digest and
    refuses if the version's tag names any other; an HTTP chart by name within
    its repository, at its version.
    """
    location = [pin.reference, '--version', pin.version]
    if not pin.oci:
        location += ['--repo', pin.repository]
    return location


def _helm(helm: Path, arguments: list[str], *, workdir: Path) -> str:
    """Run `helm` under CI's Helm environment, its homes under `workdir`, and return what it prints.

    Helm writes its repository cache and its configuration under its homes;
    left to the caller's, it would read, and dirty, the caller's own Helm
    state, and a variable of the caller's naming one of its paths would win
    over any home (`manual_run.ci_helm`).
    """
    environment = manual_run.ci_helm(os.environ, workdir / 'helm')
    return sp.check_output([str(helm), *arguments], env=environment, text=True)


def render_chart(helm: Path, pin: ChartPin, *, workdir: Path, kube_version: str) -> str:
    """A chart's manifests, rendered offline, for the Kubernetes release `kube_version` names.

    `--include-crds` is what reaches the chart's `crds/` directory, which Helm
    otherwise never templates; CRDs a chart ships as ordinary templates
    (cert-manager) come out of the same render as everything else, once the
    pin's `render-values` ask for them. Both forms end up in this one document
    stream.

    The render is values-aware, so a subchart the values disable contributes
    nothing — which is the reason to prefer it over `helm show crds`.

    `--kube-version` is what the chart sees as `.Capabilities.KubeVersion` and
    checks its `Chart.yaml` `kubeVersion` against; left out, it is the release
    the Helm binary was built with, which is no cluster's: a chart that
    branches on the first, or is gated by the second, would render for a
    release the cluster does not run.
    """
    command = ['template', pin.name, *_chart_location(pin), '--namespace', 'render', '--include-crds']
    command += ['--kube-version', kube_version]
    for key, value in pin.render_values.items():
        command += ['--set', f'{key}={value}']

    log.info(f'Rendering chart {pin.name} {pin.version} from {pin.repository} (downloads the chart)')
    return _helm(helm, command, workdir=workdir)


def chart_app_version(helm: Path, pin: ChartPin, *, workdir: Path) -> str:
    """The operator version a pinned chart declares, its `Chart.yaml`'s `appVersion`."""
    log.info(f'Reading the operator version chart {pin.name} {pin.version} declares (downloads the chart)')
    printed = _helm(helm, ['show', 'chart', *_chart_location(pin)], workdir=workdir)
    return _app_version(printed, what=f'chart {pin.name} {pin.version}')


def _app_version(chart_yaml: str, *, what: str) -> str:
    """The `appVersion` of a `Chart.yaml`'s text, refused by `what` it is the metadata of when it declares none."""
    metadata = _yaml().load(chart_yaml)
    app_version = metadata.get('appVersion') if isinstance(metadata, dict) else None
    if not isinstance(app_version, str) or not app_version:
        raise Refused(f'{what} declares no appVersion')
    return app_version


def _unpacked(helm: Path, pin: ChartPin, destination: Path, *, workdir: Path) -> Path:
    """The pinned chart, unpacked into `destination`: the one directory there that is a chart."""
    destination.mkdir(parents=True)
    _ = _helm(helm, ['pull', *_chart_location(pin), '--untar', '--untardir', str(destination)], workdir=workdir)
    unpacked = [path for path in destination.iterdir() if (path / 'Chart.yaml').is_file()]
    if len(unpacked) != 1:
        raise Refused(f'chart {pin.name} {pin.version} unpacked into {len(unpacked)} charts, not one')
    return unpacked[0]


def subchart_app_versions(helm: Path, pin: ChartPin, names: Sequence[str], *, workdir: Path) -> dict[str, str]:
    """The `appVersion` each subchart in `names` declares, read off the pinned chart, which carries them.

    `helm show chart` prints the pinned chart's own metadata and names a
    dependency by a version range, so the subchart's `Chart.yaml` is read out
    of the chart unpacked. A name the chart does not ship is refused.
    """
    log.info(f'Reading the versions subcharts of {pin.name} {pin.version} declare (downloads the chart)')
    chart = _unpacked(helm, pin, workdir / 'subcharts' / pin.name, workdir=workdir)
    declared: dict[str, str] = {}
    for name in names:
        metadata = chart / 'charts' / name / 'Chart.yaml'
        if not metadata.is_file():
            raise Refused(f'chart {pin.name} {pin.version} ships no subchart {name}')
        declared[name] = _app_version(metadata.read_text(), what=f'subchart {name} of chart {pin.name} {pin.version}')
    return declared


def chart_value_paths(helm: Path, pin: ChartPin, *, workdir: Path) -> ValuePaths:
    """The value paths a pinned chart has, read off the chart unpacked at its pinned version (`values`)."""
    log.info(f'Reading the value paths chart {pin.name} {pin.version} has (downloads the chart)')
    return read_chart(_unpacked(helm, pin, workdir / 'values' / pin.name, workdir=workdir))


def version_tuple(version: str) -> tuple[int, ...]:
    """The numeric components of a version, for comparing one against a floor.

    Upstream is not consistent about the leading `v` (`v1.21.1` and `1.20.4`
    are both pinned), and a floor is written as far as it is meaningful —
    `1.26` covers every `1.26.x`. Comparing tuples handles both, and stops at
    the first non-numeric component so a pre-release suffix cannot make a
    version sort below the release it precedes.
    """
    components: list[int] = []
    for part in version.lstrip('vV').split('.'):
        match = re.match(r'\d+', part)
        if match is None:
            break
        components.append(int(match.group()))
    return tuple(components)


def check_floor(pin: ChartPin, app_version: str) -> None:
    """Refuse a chart whose operator is older than the floor its pin states.

    Checked against the version the chart itself declares rather than one
    written beside the pin, so a bump cannot leave a hand-kept operator version
    stale and pass on it.
    """
    floor = pin.floor
    if floor is None:
        return
    if version_tuple(app_version) < version_tuple(floor.operator):
        raise Refused(
            f'versions:chart-{pin.name} {pin.version} ships operator {app_version}, '
            f'below its floor {floor.operator}: {floor.document}'
        )
    log.info(f'Chart {pin.name} {pin.version} ships operator {app_version}, clearing its floor {floor.operator}')


# --- Source trees -----------------------------------------------------------


def fetch_source_tree(tree: SourceTree, ref: str) -> list[str]:
    """Every YAML file under the pinned directories of a source repository, at `ref`.

    Listed through the contents API rather than by a hard-coded file list: the
    set of definitions changes between releases, and a stale list would drop
    one silently.
    """
    documents: list[str] = []
    for path in tree.paths:
        log.info(f'Listing {tree.repo}@{ref}:{path}')
        listing = release_assets.fetch(
            f'{_GITHUB_API}/repos/{tree.repo}/contents/{path}',
            params={'ref': ref},
            headers={'Accept': 'application/vnd.github+json'},
        )
        urls = yaml_file_urls(listing.json(), what=f'{tree.repo}@{ref}:{path}')

        log.info(f'Downloading {len(urls)} CRD files from {tree.repo}@{ref}:{path}')
        for url in tqdm(urls, desc=f'{tree.repo}:{path}'):
            documents.append(release_assets.fetch(url).content.decode())
    return documents


def fetch_files(repo: str, ref: str, paths: Sequence[str]) -> list[str]:
    """Each file at its path in a repository's tree, at `ref`, in the order given; one the tree does not hold raises."""
    documents: list[str] = []
    for path in paths:
        log.info(f'Downloading {repo}@{ref}:{path}')
        documents.append(release_assets.fetch(f'{_GITHUB_RAW}/{repo}/{ref}/{path}').content.decode())
    return documents


def yaml_file_urls(listing: object, *, what: str) -> list[str]:
    """The download URLs of the YAML files in a GitHub contents listing.

    The boundary for that API: `what` names the directory that was listed, so
    a listing that is not a listing — a rate-limit object, a file where a
    directory was expected — is refused by name here rather than raising a
    `KeyError` over an entry nobody can identify.

    **The suffix decides before the URL is required.** A contents listing
    holds directories and submodules as well as files, and those carry
    `download_url: null` — a legitimate shape, and one this function wants
    none of. So the name is what every entry must have, and the URL is
    demanded only of the entries that survive the filter.
    """
    if not isinstance(listing, list):
        raise Refused(f'{what}: the contents API answered a {type(listing).__name__}, not a list of entries')
    urls: list[str] = []
    for entry in cast('list[Any]', listing):
        name = entry.get('name') if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            raise Refused(f'{what}: an entry carries no name, and is {entry!r}')
        if not name.endswith(YAML_SUFFIXES):
            continue
        url = entry.get('download_url')
        if not isinstance(url, str) or not url:
            raise Refused(f'{what}: the entry {name} carries no download_url, and is {entry!r}')
        urls.append(url)
    return urls


# --- Selection ------------------------------------------------------------


def definition(document: dict[str, Any]) -> Definition:
    """A parsed CRD document as a `Definition`, or a refusal naming what it lacks.

    The boundary between YAML and this program: a definition without a name
    or a group cannot be deduplicated, filtered or generated from, so it is
    rejected here rather than three steps later where the traceback would
    name a dictionary instead of a document.
    """
    metadata = document.get('metadata')
    spec = document.get('spec')
    name = metadata.get('name') if isinstance(metadata, dict) else None
    group = spec.get('group') if isinstance(spec, dict) else None
    if not isinstance(name, str) or not name:
        raise Refused(f'a {CRD_KIND} document has no metadata.name, and holds {sorted(document)}')
    if not isinstance(group, str) or not group:
        raise Refused(f'{CRD_KIND} {name} has no spec.group')
    return Definition(name=name, group=group, document=document)


def select_crds(documents: Iterable[str]) -> list[Definition]:
    """The CustomResourceDefinitions the bundle carries, in the order it carries them.

    Pure, so what it decides is testable without the network: keep only CRDs,
    drop the groups `pins.DROPPED_GROUPS` names, drop the `status` a cluster
    would have written, drop each property whose Python name another property
    of its schema takes (`spellings`), and keep the first definition of any
    name — the same CRD can legitimately arrive from two sources, and the
    bundle holds each once. Ordered by name, so the bundle is a function of
    what was selected and not of the order the sources were fetched in.
    """
    yaml = _yaml()
    selected: dict[str, Definition] = {}
    for document in documents:
        for item in yaml.load_all(document):
            if not isinstance(item, dict) or item.get('kind') != CRD_KIND:
                continue
            crd = definition(cast('dict[str, Any]', item))
            if crd.group in pins.DROPPED_GROUPS or crd.name in selected:
                continue
            _ = crd.document.pop('status', None)
            spellings.drop_extra_spellings(crd.document, definition=crd.name)
            selected[crd.name] = crd
    return [selected[name] for name in sorted(selected)]


def sdk_definitions(crds: Iterable[Definition]) -> list[Definition]:
    """The definitions of `crds` that the SDK is generated from, without the prose of their schemas.

    They are the ones `pins.SDK_DEFINITIONS` names, in the order given, and a
    name that `crds` lacks is refused. Left out of each is the `description`
    of every schema, which the generator turns into comments and which the
    state of each stack would keep (`pins.SDK_DEFINITIONS`); the bundle has
    the text. `crds` is left as it was.
    """
    chosen = [deepcopy(crd) for crd in crds if crd.name in pins.SDK_DEFINITIONS]
    missing = sorted(pins.SDK_DEFINITIONS - {crd.name for crd in chosen})
    if missing:
        raise Refused(f'pins.SDK_DEFINITIONS names definitions the bundle does not hold: {", ".join(missing)}')
    for crd in chosen:
        for _, schema in schemas.walk(crd.document):
            _ = schema.pop('description', None)
    return chosen


def dump_definitions(crds: Iterable[Definition]) -> str:
    """The definitions as one multi-document YAML stream: the text of the bundle, and of the SDK's manifest.

    `select_crds` of what this returns selects the same definitions and dumps
    to the same text, so a bundle this wrote is a fixed point of the script; a
    test holds the committed bundle to that, and the committed manifest to what
    `sdk_definitions` takes of the bundle.
    """
    yaml = _yaml()
    buffer = StringIO()
    yaml.dump_all([crd.document for crd in crds], buffer)
    return buffer.getvalue()
