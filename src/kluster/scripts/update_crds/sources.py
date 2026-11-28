"""Getting CRD YAML out of the pinned sources, without a cluster.

Three shapes, because upstream ships CRDs three ways: inside a chart, as a
release asset, and — Cilium — as YAML that exists only in the source tree.
None of them reads a live cluster: what the bundle describes is the chart set
this repository pins, not whatever happens to be installed somewhere.

The pins are read out of `Pulumi.yaml` (`read_project`), through the parser
the stack program reads them with, so the script and the program cannot
disagree on a pin's shape.
"""

# `ruamel.yaml` and `tqdm` are only partially typed, and this module is mostly
# glue over both.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false

from __future__ import annotations

import enum
import logging
import os
import re
import shutil
import subprocess as sp
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any, cast

import requests
from ruamel.yaml import YAML
from tqdm import tqdm

from kluster.lib import stack_environment, workstation
from kluster.lib.versions import ChartPin, ProjectFile
from kluster.scripts import manual_run
from kluster.scripts.update_crds import pins, spellings
from kluster.scripts.update_crds.pins import SourceTree
from kluster.scripts.update_crds.values import ValuePaths, read_chart

log = logging.getLogger(__name__)

#: Anything else in a rendered chart is a workload, and not our business.
CRD_KIND = 'CustomResourceDefinition'

#: The file names a source tree contributes. Anything else in a definitions
#: directory is a README or a script.
YAML_SUFFIXES = ('.yaml', '.yml')

_GITHUB_API = 'https://api.github.com'


class Malformed(enum.Enum):
    """What a fetched document lacks, or holds in the wrong shape."""

    #: A project or stack file with no `config:` block.
    NO_CONFIG = enum.auto()
    #: A project file with no `packages:` entry carrying `extensions:`.
    NO_PACKAGES_ENTRY = enum.auto()
    #: A `packages:` entry naming other than one manifest; `count` says how many.
    MANIFEST_COUNT = enum.auto()
    #: A chart that declares no `appVersion`.
    NO_APP_VERSION = enum.auto()
    #: A chart that unpacked into other than one chart.
    CHART_COUNT = enum.auto()
    #: A contents-API answer that is not a listing.
    NOT_A_LISTING = enum.auto()
    #: A listing entry with no name.
    NO_ENTRY_NAME = enum.auto()
    #: A YAML entry with no `download_url`.
    NO_DOWNLOAD_URL = enum.auto()
    #: A CRD document with no `metadata.name`.
    NO_NAME = enum.auto()
    #: A CRD document with no `spec.group`.
    NO_GROUP = enum.auto()
    #: A `mise.toml` whose `helm` entry is neither a version nor a table carrying one.
    NO_HELM_VERSION = enum.auto()
    #: A `talosctl images default` listing that names no `kube-apiserver` image.
    NO_KUBE_APISERVER = enum.auto()


class SourceError(RuntimeError):
    """A fetched document is not shaped the way the thing it claims to be is: `reason` says how.

    `count` is the number found where a `MANIFEST_COUNT` or a `CHART_COUNT`
    wanted one, and `None` for every other reason.
    """

    def __init__(self, message: str, *, reason: Malformed, count: int | None = None) -> None:
        super().__init__(message)
        self.reason: Malformed = reason
        self.count: int | None = count


class BelowFloor(RuntimeError):
    """A chart pin ships an operator older than the floor its design document states."""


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


class NotThePinnedHelm(RuntimeError):
    """The `helm` on `PATH` is not the release `mise.toml` pins, or there is none.

    `found` is the version the binary on `PATH` reports, and `None` when
    `PATH` holds no `helm` at all.
    """

    def __init__(self, message: str, *, found: str | None) -> None:
        super().__init__(message)
        self.found: str | None = found


def pinned_helm_version() -> str:
    """The Helm release `mise.toml` pins, as `helm version` spells it: with its leading `v`.

    The entry is a version, or a table carrying one under `version`, the two
    forms `mise.toml` writes a pin in; any other shape is refused by name.
    """
    path = workstation.repo_root() / stack_environment.MISE_TOML
    pinned: object = tomllib.loads(path.read_text())['tools'].get(HELM)
    version = cast('dict[str, object]', pinned).get('version') if isinstance(pinned, dict) else pinned
    if not isinstance(version, str) or not version:
        raise SourceError(
            f'the `{HELM}` entry of {path} is {pinned!r}, neither a version nor a table carrying one',
            reason=Malformed.NO_HELM_VERSION,
        )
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
        raise NotThePinnedHelm(
            f'no `{HELM}` on PATH; run under `mise x --`, which puts the {pinned} mise.toml pins there', found=None
        )
    found = sp.check_output([located, 'version', '--template', '{{.Version}}'], text=True).strip()
    if found != pinned:
        raise NotThePinnedHelm(
            f'the `{HELM}` on PATH, {located}, is {found}, not the {pinned} mise.toml pins; run under `mise x --`',
            found=found,
        )
    log.info(f'{HELM} {found}: {located}')
    return Path(located)


#: The binary the Kubernetes release is read from, by the name `mise.toml` pins it under.
TALOSCTL = 'talosctl'

#: The line of `talosctl version --client --short` naming the client's release.
_TALOS_CLIENT = re.compile(r'^Talos (v\S+)$', re.MULTILINE)

#: The image line of `talosctl images default` whose tag is the Kubernetes release.
_KUBE_APISERVER = re.compile(r'/kube-apiserver:(v\d+\.\d+\.\d+)$', re.MULTILINE)


class NotTheFleetsTalosctl(RuntimeError):
    """The `talosctl` on `PATH` is not the fleet's Talos release, or there is none.

    `found` is the release the binary on `PATH` reports, and `None` when
    `PATH` holds no `talosctl` or the binary names no release.
    """

    def __init__(self, message: str, *, found: str | None) -> None:
        super().__init__(message)
        self.found: str | None = found


def kube_version(*, talos: str) -> str:
    """The Kubernetes release the cluster runs, which every chart is rendered for.

    The release the fleet's Talos, `talos` (`versions:talos`), defaults to,
    which is the one the cluster runs (operations.md §1, the Kubernetes
    version row): the tag of the `kube-apiserver` image `talosctl images
    default` names, read off the release itself with no network. `mise x`
    puts the `talosctl` `mise.toml` pins on `PATH`, which a test holds to
    `versions:talos`; a run outside it finds whichever `talosctl` the host
    has, so the binary is asked its own release and held to `talos` first,
    as `find_helm` holds Helm to its pin. Without the release, `helm template`
    renders for the one its own build names, which is no cluster's, and a
    chart that branches on `.Capabilities.KubeVersion` or gates on
    `kubeVersion` renders as the cluster would not. Asked before anything is
    fetched.
    """
    located = shutil.which(TALOSCTL)
    if located is None:
        raise NotTheFleetsTalosctl(
            f'no `{TALOSCTL}` on PATH to read the Kubernetes release from; run under `mise x --`, '
            f'which puts the {talos} mise.toml pins there',
            found=None,
        )
    client = sp.check_output([located, 'version', '--client', '--short'], text=True)
    reported = _TALOS_CLIENT.search(client)
    found = None if reported is None else reported[1]
    if found != talos:
        raise NotTheFleetsTalosctl(
            f"the `{TALOSCTL}` on PATH, {located}, is {found or 'no Talos release'}, not the fleet's {talos} "
            f'(versions:talos); run under `mise x --`',
            found=found,
        )
    images = sp.check_output([located, 'images', 'default'], text=True)
    default = _KUBE_APISERVER.search(images)
    if default is None:
        raise SourceError(
            f'`{located} images default` names no kube-apiserver image:\n{images}', reason=Malformed.NO_KUBE_APISERVER
        )
    log.info(f'Rendering for Kubernetes {default[1]}, the release Talos {talos} defaults to')
    return default[1]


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
        raise SourceError(f'{path} has no `config:` block', reason=Malformed.NO_CONFIG)
    return cast('dict[str, object]', config)


def read_project(path: Path) -> ProjectFile:
    """The `versions:` block of the `Pulumi.yaml` at `path`, as `kluster.lib.versions` reads it.

    The file rather than `pulumi config`: the CLI answers only for a selected
    stack, which means reaching the state backend and holding its passphrase,
    and a pin needs neither.
    """
    return ProjectFile(read_config(path))


#: The `packages:` entry of `Pulumi.yaml` the bundle is the manifest of, and
#: the extension parameter of that entry that names the manifest's path.
EXTENSION = 'crds'
MANIFEST_PARAMETER = 'crd-manifest'


def bundle_path(path: Path) -> Path:
    """The CRD manifest the `packages:` entry of the `Pulumi.yaml` at `path` generates its SDK from.

    The entry is the one place that names it: `pulumi install` reads the
    manifest from there, relative to the project, so the script writes the
    bundle to that path rather than to one of its own. Refused by name when the
    entry is missing or names no manifest, or more than one.
    """
    document = _yaml().load(path.read_text())
    packages = document.get('packages') if isinstance(document, dict) else None
    entry = packages.get(EXTENSION) if isinstance(packages, dict) else None
    extensions = entry.get('extensions') if isinstance(entry, dict) else None
    if not isinstance(extensions, list):
        raise SourceError(
            f'{path} has no `packages:` entry `{EXTENSION}` carrying `extensions:`', reason=Malformed.NO_PACKAGES_ENTRY
        )
    manifests = [
        value
        for item in extensions
        if isinstance(item, str)
        for key, separator, value in [item.partition('=')]
        if key == MANIFEST_PARAMETER and separator and value
    ]
    if len(manifests) != 1:
        raise SourceError(
            f'the `packages:` entry `{EXTENSION}` of {path} names {len(manifests)} `{MANIFEST_PARAMETER}=` paths, not one',
            reason=Malformed.MANIFEST_COUNT,
            count=len(manifests),
        )
    return path.parent / manifests[0]


# --- Charts ---------------------------------------------------------------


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
    the Helm binary was built with (`kube_version`).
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
    metadata = _yaml().load(_helm(helm, ['show', 'chart', *_chart_location(pin)], workdir=workdir))
    app_version = metadata.get('appVersion') if isinstance(metadata, dict) else None
    if not isinstance(app_version, str) or not app_version:
        raise SourceError(f'chart {pin.name} {pin.version} declares no appVersion', reason=Malformed.NO_APP_VERSION)
    return app_version


def chart_value_paths(helm: Path, pin: ChartPin, *, workdir: Path) -> ValuePaths:
    """The value paths a pinned chart has, read off the chart unpacked at its pinned version (`values`)."""
    log.info(f'Reading the value paths chart {pin.name} {pin.version} has (downloads the chart)')
    destination = workdir / 'values' / pin.name
    destination.mkdir(parents=True)
    _ = _helm(helm, ['pull', *_chart_location(pin), '--untar', '--untardir', str(destination)], workdir=workdir)
    unpacked = [path for path in destination.iterdir() if (path / 'Chart.yaml').is_file()]
    if len(unpacked) != 1:
        raise SourceError(
            f'chart {pin.name} {pin.version} unpacked into {len(unpacked)} charts, not one',
            reason=Malformed.CHART_COUNT,
            count=len(unpacked),
        )
    return read_chart(unpacked[0])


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
        raise BelowFloor(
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
        listing = requests.get(
            f'{_GITHUB_API}/repos/{tree.repo}/contents/{path}',
            params={'ref': ref},
            headers={'Accept': 'application/vnd.github+json'},
            timeout=60,
        )
        _ = listing.raise_for_status()
        urls = yaml_file_urls(listing.json(), what=f'{tree.repo}@{ref}:{path}')

        log.info(f'Downloading {len(urls)} CRD files from {tree.repo}@{ref}:{path}')
        for url in tqdm(urls, desc=f'{tree.repo}:{path}'):
            file = requests.get(url, timeout=60)
            _ = file.raise_for_status()
            documents.append(file.text)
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
        raise SourceError(
            f'{what}: the contents API answered a {type(listing).__name__}, not a list of entries',
            reason=Malformed.NOT_A_LISTING,
        )
    urls: list[str] = []
    for entry in cast('list[Any]', listing):
        name = entry.get('name') if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            raise SourceError(f'{what}: an entry carries no name, and is {entry!r}', reason=Malformed.NO_ENTRY_NAME)
        if not name.endswith(YAML_SUFFIXES):
            continue
        url = entry.get('download_url')
        if not isinstance(url, str) or not url:
            raise SourceError(
                f'{what}: the entry {name} carries no download_url, and is {entry!r}', reason=Malformed.NO_DOWNLOAD_URL
            )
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
        raise SourceError(
            f'a {CRD_KIND} document has no metadata.name, and holds {sorted(document)}', reason=Malformed.NO_NAME
        )
    if not isinstance(group, str) or not group:
        raise SourceError(f'{CRD_KIND} {name} has no spec.group', reason=Malformed.NO_GROUP)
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


def dump_bundle(crds: Iterable[Definition]) -> str:
    """The selected CRDs as one multi-document YAML stream: the manifest the extension is generated from.

    `select_crds` of what this returns selects the same definitions and dumps
    to the same text, so a bundle this wrote is a fixed point of the script; a
    test holds the committed bundle to that.
    """
    yaml = _yaml()
    buffer = StringIO()
    yaml.dump_all([crd.document for crd in crds], buffer)
    return buffer.getvalue()
