"""Version pins: stack-scoped YAML files under `versions/`, one kind per key prefix.

Every pin a stack program or script reads is the same kind of fact — a build
somebody else produced, selected by version — so the Talos and Kubernetes
releases, the Helm charts, the release manifests and the container images share
one `versions:` namespace and differ by a prefix on the key
(docs/framework/pulumi.md §3.2):

    versions:talos: v1.13.9
    versions:kubernetes: v1.36.0
    versions:image-gateway-caddy: ghcr.io/aetf/homelab-containers/caddy:3@sha256:8258d234…
    versions:chart-cert-manager:
      repository: oci://quay.io/jetstack/charts
      version: v1.21.1
      digest: sha256:15c0b46d…
      definitions: true
    versions:manifest-gateway-api:
      repository: kubernetes-sigs/gateway-api
      release: v1.6.1
      asset: experimental-install.yaml
      sha256: d7fa7765…

The gateway's container root filesystems are in the image kind rather than a
kind of their own: they are published as registry images, so an image reference
is what pins them and there is nothing left that made them special.

The prefix is what lets one renovate manager per kind match its own entries and
nothing else. Pins live in stack-scoped files under `versions/` (`physical.yaml`,
`k8s-base.yaml`, `apps.yaml`) plus `shared.yaml` for pins shared across stacks.

**One parser, stack-scoped loading.** `read_versions` loads the YAML mappings
directly: when called with a stack name, it loads only `shared.yaml` and
`<stack>.yaml`, structurally preventing any other stack from reading
`versions/apps.yaml`. When called without a stack name, it loads every `*.yaml`
file in the directory. Duplicate keys across files are refused, naming both
files.

Each accessor checks the pin's shape and returns it parsed, and each refuses a
missing or malformed pin by naming the key.
"""

from __future__ import annotations

import re
from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import NamedTuple, Protocol, cast, final

import pulumi
from ruamel.yaml import YAML

#: The one namespace every pin a stack program reads lives in.
NAMESPACE = 'versions'

#: The repository-root directory holding stack-scoped version pin files.
VERSIONS_DIR = Path(__file__).resolve().parents[3] / 'versions'

#: The filename loaded alongside every stack's own pin file.
SHARED_FILE = 'shared.yaml'

#: The whole keys of the pins there is exactly one of.
TALOS = 'talos'
KUBERNETES = 'kubernetes'

#: The key prefix of each kind with a name after it: `versions:<kind>-<name>`.
CHART = 'chart'
IMAGE = 'image'
MANIFEST = 'manifest'

#: A Talos release as upstream tags one: `v<major>.<minor>.<patch>`. That
#: spelling is what the image factory's paths and the image names built from the
#: pin carry, so a bare `1.13.9` or a minor line such as `v1.13` names nothing
#: the factory serves. A pre-release is refused too: the renovate manager for
#: this key reads `v[\d.]+`, so it would track a pre-release as the release it
#: precedes and rewrite the pin into a tag that does not exist.
_TALOS_RELEASE = re.compile(r'v\d+\.\d+\.\d+')

#: A Kubernetes release as upstream tags one, and as the tags of the images a
#: machine configuration names carry it: `v<major>.<minor>.<patch>`. A
#: pre-release is refused, since the release a fleet runs is a release.
_KUBERNETES_RELEASE = re.compile(r'v\d+\.\d+\.\d+')

#: A registry digest, in the one form a reference carries it: algorithm-qualified
#: and lower case, because that is what a registry serves and what a comparison
#: against a device's marker is made byte for byte against.
_DIGEST = re.compile(r'sha256:[0-9a-f]{64}')

#: A file's sha256 as a release's checksum file and `sha256sum` print it: bare,
#: lower-case hex, which is the spelling renovate's `github-release-attachments`
#: data source writes back on a bump.
_SHA256 = re.compile(r'[0-9a-f]{64}')

#: A GitHub repository, `<owner>/<name>`.
_GITHUB_REPOSITORY = re.compile(r'[\w.-]+/[\w.-]+')

#: The two schemes a chart repository is reached by. An OCI registry serves a
#: chart by digest, and Helm checks one written into the reference; an HTTP
#: repository serves an archive Helm checks against nothing it can be pinned
#: to.
OCI_SCHEME = 'oci://'
HTTP_SCHEME = 'https://'


def is_digest(value: str) -> bool:
    """Whether `value` is a registry digest, in the one spelling a registry uses.

    Held to one function across pin parsing and pull validation so the shape a
    pin is accepted in and the shape a pull is performed by cannot drift apart.
    """
    return _DIGEST.fullmatch(value) is not None


# --- Pin sources --------------------------------------------------------------


class PinSource(Protocol):
    """Where `versions:*` pins are read from, keyed by the name inside the namespace."""

    def get(self, key: str) -> object | None:
        """The raw value of `versions:<key>`, or `None` when absent."""
        ...


@final
class VersionFiles:
    """Loaded `versions:*` mappings from one or more YAML files, or an in-memory mapping."""

    def __init__(self, entries: Mapping[str, object]) -> None:
        self._entries = entries

    def names(self, kind: str) -> list[str]:
        """The `<name>` of every `versions:<kind>-<name>` key, preserving load order."""
        prefix = f'{NAMESPACE}:{kind}-'
        return [key.removeprefix(prefix) for key in self._entries if key.startswith(prefix)]

    def keys(self) -> tuple[str, ...]:
        """Every key loaded, preserving load order."""
        return tuple(self._entries)

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries)

    def get(self, key: str) -> object | None:
        """The raw scalar or mapping for `versions:<key>`, or `None` when absent."""
        return self._entries.get(f'{NAMESPACE}:{key}')


def _load_yaml_mapping(path: Path) -> Mapping[str, object]:
    # ruamel.yaml ships no annotation for what `load` returns; the document is
    # narrowed below, as any parsed document is.
    document: object = YAML(typ='safe').load(path.read_text(encoding='utf-8'))  # pyright: ignore[reportUnknownMemberType]
    if not isinstance(document, Mapping):
        raise RuntimeError(f'{path} is not a YAML mapping')
    raw = cast('Mapping[object, object]', document)
    for key in raw:
        if not isinstance(key, str):
            raise RuntimeError(f'{path} has non-string key {key!r}')
    return cast('Mapping[str, object]', raw)


def read_versions(directory: Path = VERSIONS_DIR, *, stack: str | None = None) -> VersionFiles:
    """Load `versions:*` pins from `directory`.

    When `stack` is `None`, loads every `*.yaml` file in `directory` in sorted
    order and refuses an empty directory. When `stack` is given, loads only
    `shared.yaml` (if present) and `<stack>.yaml` (if present), so a stack can
    never read another stack's pin file. Every loaded file must be a YAML
    mapping, and duplicate keys across files are refused naming both files.
    """
    if not directory.is_dir():
        raise RuntimeError(f'{directory} is not a directory')

    if stack is None:
        paths = sorted(directory.glob('*.yaml'))
        if not paths:
            raise RuntimeError(f'{directory} has no `*.yaml` version files')
    else:
        candidates = [directory / SHARED_FILE]
        stack_file = f'{stack}.yaml'
        if stack_file != SHARED_FILE:
            candidates.append(directory / stack_file)
        paths = [path for path in candidates if path.is_file()]

    merged: dict[str, object] = {}
    origin: dict[str, Path] = {}
    for path in paths:
        mapping = _load_yaml_mapping(path)
        for key, value in mapping.items():
            if key in origin:
                raise ValueError(f'duplicate version pin {key!r} in {origin[key]} and {path}')
            origin[key] = path
            merged[key] = value
    return VersionFiles(merged)


@cache
def _cached_versions(directory: Path, stack: str) -> VersionFiles:
    return read_versions(directory, stack=stack)


_PINS_OVERRIDE: ContextVar[PinSource | None] = ContextVar('kluster_versions_override', default=None)


def set_pins(pins: PinSource | Mapping[str, object] | None) -> Token[PinSource | None]:
    """Override the module-level `versions` source in the current context.

    Passing a mapping wraps it in `VersionFiles`; passing `None` clears the
    override so `versions` reads stack-scoped `versions/*.yaml` again.
    """
    source: PinSource | None
    if pins is None:
        source = None
    elif isinstance(pins, Mapping):
        source = VersionFiles(pins)
    else:
        source = pins
    return _PINS_OVERRIDE.set(source)


def reset_pins(token: Token[PinSource | None]) -> None:
    """Restore the previous `versions` override from a token returned by `set_pins`."""
    _PINS_OVERRIDE.reset(token)


@contextmanager
def override(pins: PinSource | Mapping[str, object] | None) -> Generator[None]:
    """Temporarily override the module-level `versions` source for this context."""
    token = set_pins(pins)
    try:
        yield
    finally:
        reset_pins(token)


@final
class ActivePins:
    """Pin source for a running stack program: context override if set, else stack-scoped `versions/*.yaml`."""

    def get(self, key: str) -> object | None:
        active = _PINS_OVERRIDE.get()
        if active is not None:
            return active.get(key)
        return _cached_versions(VERSIONS_DIR, pulumi.get_stack()).get(key)


# --- The kinds ----------------------------------------------------------------


class ImagePin(NamedTuple):
    """A container image, pinned as the whole reference it is pulled by.

    The digest is the identity and the repository and tag are where those bytes
    were found, but the pin carries all three, because a reference is what an
    image *is* — it is the form renovate maintains natively, the form a reader
    recognizes, and the form a third-party image can be pinned in at all. An
    installation that also decides where its own builds are published
    expresses that as a check against the pin rather than as a value the pin
    has to omit.
    """

    repository: str
    tag: str
    digest: str

    def __str__(self) -> str:
        return f'{self.repository}:{self.tag}@{self.digest}'


@dataclass(frozen=True, kw_only=True)
class Floor:
    """The operator version a chart may not fall below, and the document that says so."""

    operator: str
    """The lowest operator version, checked against the `appVersion` the chart
    itself declares: several charts are versioned apart from what they ship
    (`cloudnative-pg` 0.29.0 ships CNPG 1.30.0)."""

    document: str
    """The section that states the floor, and why."""


@dataclass(frozen=True, kw_only=True)
class ChartPin:
    """A Helm chart: where it is served, the version to install, and what `update_crds` renders of it."""

    name: str
    """The chart's name in its repository, which is the `<name>` of its key."""

    repository: str
    """An `oci://` registry path or an `https://` chart repository."""

    version: str

    digest: str | None
    """The OCI manifest's digest, which Helm checks the pulled chart against;
    `None` exactly when the repository is an HTTP one, which offers nothing to
    check."""

    definitions: bool
    """Whether `update_crds` renders the chart for CustomResourceDefinitions."""

    render_values: Mapping[str, str] = field(default_factory=dict[str, str])
    """`--set` values that make the chart render its definitions. They are what
    `update_crds` renders with, and nothing the stack installs with."""

    floor: Floor | None = None

    @property
    def oci(self) -> bool:
        return self.repository.startswith(OCI_SCHEME)

    @property
    def reference(self) -> str:
        """The chart as Helm locates it: the full digest-pinned reference, or the name within the repository."""
        return f'{self.repository}/{self.name}@{self.digest}' if self.oci else self.name


@dataclass(frozen=True, kw_only=True)
class ManifestPin:
    """A YAML bundle published as a GitHub release asset, with the asset's sha256."""

    name: str
    repository: str
    """The GitHub repository, `<owner>/<name>`."""

    release: str
    """The release tag."""

    asset: str
    sha256: str

    @property
    def key(self) -> str:
        return f'{NAMESPACE}:{MANIFEST}-{self.name}'

    @property
    def url(self) -> str:
        return f'https://github.com/{self.repository}/releases/download/{self.release}/{self.asset}'


class _Fields:
    """One structured pin's fields, each read once and refused by key and field name."""

    def __init__(self, key: str, value: object) -> None:
        self.key = key
        if not isinstance(value, Mapping):
            raise ValueError(f'{key} is not a YAML mapping')
        mapping = cast('Mapping[str, object]', value)
        if set(mapping) == {'value'}:
            raise ValueError(f'{key} wraps its fields under `value:`; write the fields directly under {key}')
        self._value = mapping
        self._read: set[str] = set()

    def malformed(self, why: str) -> ValueError:
        return ValueError(f'{self.key} {why}')

    def text(self, name: str, *, required: bool = True) -> str | None:
        self._read.add(name)
        value = self._value.get(name)
        if value is None and not required:
            return None
        # A YAML scalar such as `1.20` arrives as a number, so a version that
        # was not quoted is refused rather than compared as `1.2`.
        if not isinstance(value, str) or not value:
            raise self.malformed(f'has no `{name}` string')
        return value

    def flag(self, name: str) -> bool:
        self._read.add(name)
        value = self._value.get(name)
        if not isinstance(value, bool):
            raise self.malformed(f'has no `{name}` boolean')
        return value

    def mapping(self, name: str) -> Mapping[str, object] | None:
        self._read.add(name)
        value = self._value.get(name)
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise self.malformed(f'`{name}` is not an object')
        return cast('Mapping[str, object]', value)

    def done(self) -> None:
        """Refuse a field nothing read, which is a misspelling or a field this kind has not got."""
        unknown = sorted(set(self._value) - self._read)
        if unknown:
            raise self.malformed(f'carries fields this kind has not got: {", ".join(unknown)}')


class _Kind:
    """One kind of pin, read as `versions:<kind>-<name>`."""

    def __init__(self, source: PinSource, kind: str) -> None:
        self._source = source
        self._kind = kind

    def key(self, name: str) -> str:
        return f'{NAMESPACE}:{self._kind}-{name}'

    def _missing(self, name: str) -> KeyError:
        return KeyError(f'nothing pins {name}: set {self.key(name)} under versions/')

    def malformed(self, name: str, why: str) -> ValueError:
        """A refusal that names the key, so the operator knows which line to fix."""
        return ValueError(f'{self.key(name)} {why}')

    def plain(self, name: str) -> str:
        """The pin as configured, or a `KeyError` naming the key that is absent."""
        value = self._source.get(f'{self._kind}-{name}')
        if value is None:
            raise self._missing(name)
        if not isinstance(value, str):
            raise self.malformed(name, 'is not a string')
        return value

    def structured(self, name: str) -> _Fields:
        value = self._source.get(f'{self._kind}-{name}')
        if value is None:
            raise self._missing(name)
        return _Fields(self.key(name), value)


@final
class ImageVersions(_Kind):
    """Container images, pinned as `<repository>:<tag>@sha256:<digest>`.

    The whole reference, because that is what an image is named by everywhere
    else and what one renovate data source maintains end to end: it bumps the
    tag and the digest together and reads the repository out of the same line.
    A tag alone would be a moving pin, a digest alone a pin nobody can read,
    and a reference without its repository would be a kind that only an image
    this installation publishes could belong to.

    Where a build *should* come from is a separate question with a separate
    answer: a caller that has an opinion — the gateway does, since two of its
    services must run one build — checks this pin against it and refuses a
    mismatch by name. That keeps a change of publisher a reviewed edit to a
    rule and a pin together, without making the pin unable to say where it
    points.

    The shape is checked here, at the boundary, so a truncated paste is a
    configuration error naming its key instead of a pull that reaches a
    registry and is refused there.
    """

    def __init__(self, source: PinSource) -> None:
        super().__init__(source, IMAGE)

    def __getitem__(self, name: str) -> ImagePin:
        reference, separator, digest = self.plain(name).partition('@')
        if not separator:
            raise self.malformed(name, 'is not a `<repository>:<tag>@sha256:<digest>` reference')
        if not is_digest(digest):
            raise self.malformed(name, 'does not end in a lower-case `sha256:` digest')
        # The last colon, so a registry named with a port keeps it: the tag is
        # the part after it, and a tag never contains a slash.
        repository, colon, tag = reference.rpartition(':')
        if not colon or not repository or not tag or '/' in tag:
            raise self.malformed(name, 'names no `<repository>:<tag>` before its digest')
        return ImagePin(repository, tag, digest)


@final
class ChartVersions(_Kind):
    """Helm charts, each a YAML mapping.

    The repository decides what the pin can hold. An `oci://` registry serves
    the chart by digest, and Helm refuses a pulled chart whose digest is not
    the one written into its reference, so an OCI pin carries the digest and
    is refused without it. An `https://` repository serves an archive Helm
    checks against nothing but an optional provenance signature, so there is
    no digest to write and a pin naming one is refused as a mistake.
    """

    def __init__(self, source: PinSource) -> None:
        super().__init__(source, CHART)

    def __getitem__(self, name: str) -> ChartPin:
        fields = self.structured(name)
        repository = cast('str', fields.text('repository'))
        version = cast('str', fields.text('version'))
        digest = fields.text('digest', required=False)
        definitions = fields.flag('definitions')
        render_values = fields.mapping('render-values') or {}
        floor = fields.mapping('floor')
        fields.done()

        if repository.startswith(OCI_SCHEME):
            if digest is None or not is_digest(digest):
                raise fields.malformed('is served from an OCI registry and carries no lower-case `sha256:` digest')
        elif repository.startswith(HTTP_SCHEME):
            if digest is not None:
                raise fields.malformed('is served from an HTTP repository, which offers no digest to check')
        else:
            raise fields.malformed(f'names a repository that is neither `{OCI_SCHEME}` nor `{HTTP_SCHEME}`')

        if render_values and not definitions:
            raise fields.malformed('carries `render-values` for definitions it does not render')
        if not all(isinstance(value, str) for value in render_values.values()):
            raise fields.malformed('carries a `render-values` value that is not a string')

        return ChartPin(
            name=name,
            repository=repository,
            version=version,
            digest=digest,
            definitions=definitions,
            render_values=cast('Mapping[str, str]', render_values),
            floor=self._floor(fields, floor),
        )

    @staticmethod
    def _floor(fields: _Fields, floor: Mapping[str, object] | None) -> Floor | None:
        if floor is None:
            return None
        inner = _Fields(f'{fields.key} floor', floor)
        parsed = Floor(operator=cast('str', inner.text('operator')), document=cast('str', inner.text('document')))
        inner.done()
        return parsed


@final
class ManifestVersions(_Kind):
    """Release manifests, each a YAML mapping: the repository, release, asset and its sha256."""

    def __init__(self, source: PinSource) -> None:
        super().__init__(source, MANIFEST)

    def __getitem__(self, name: str) -> ManifestPin:
        fields = self.structured(name)
        pin = ManifestPin(
            name=name,
            repository=cast('str', fields.text('repository')),
            release=cast('str', fields.text('release')),
            asset=cast('str', fields.text('asset')),
            sha256=cast('str', fields.text('sha256')),
        )
        fields.done()
        if _GITHUB_REPOSITORY.fullmatch(pin.repository) is None:
            raise fields.malformed('names no `<owner>/<name>` GitHub repository')
        if _SHA256.fullmatch(pin.sha256) is None:
            raise fields.malformed('carries no lower-case hexadecimal sha256')
        return pin


@final
class Versions:
    """Every pin in the `versions:` namespace, by kind, read from one source."""

    def __init__(self, source: PinSource) -> None:
        self._source = source
        self.chart = ChartVersions(source)
        self.image = ImageVersions(source)
        self.manifest = ManifestVersions(source)

    @property
    def talos(self) -> str:
        """The Talos release the whole fleet runs.

        One pin and not one per node: the image a cluster's nodes boot, the
        installer each node's machine configuration names and the worker's
        disk image are one version by construction, and a second key would be
        a second place for it to be wrong. The minor a configuration is
        written for is no pin: the component that renders it states it
        (declarative/physical.md §2). It has no `<name>` because there is one
        of it, which is also why its key is a whole key rather than a prefix.

        The value is the release tag itself, since that is what every reader
        passes on, and it is checked to be one before any of them does.
        """
        release = self._source.get(TALOS)
        if release is None:
            raise KeyError(f'nothing pins the Talos release: set {NAMESPACE}:{TALOS} under versions/')
        if not isinstance(release, str) or _TALOS_RELEASE.fullmatch(release) is None:
            raise ValueError(f'{NAMESPACE}:{TALOS} is not a Talos release tag (`v<major>.<minor>.<patch>`)')
        return release

    @property
    def kubernetes(self) -> str:
        """The Kubernetes release every node's machine configuration names.

        A pin apart from `talos` rather than that release's default: a Talos
        release onto the next minor rolls out to the nodes while Kubernetes
        stays where it is, and Kubernetes moves in a change of its own once
        every node runs it (declarative/physical.md §2). One pin for the whole
        fleet, for the reason `talos` is one.

        The value is the release tag, `v<major>.<minor>.<patch>`, the spelling
        the tags of the component images carry, and it is checked to be one.
        """
        release = self._source.get(KUBERNETES)
        if release is None:
            raise KeyError(f'nothing pins the Kubernetes release: set {NAMESPACE}:{KUBERNETES} under versions/')
        if not isinstance(release, str) or _KUBERNETES_RELEASE.fullmatch(release) is None:
            raise ValueError(f'{NAMESPACE}:{KUBERNETES} is not a Kubernetes release tag (`v<major>.<minor>.<patch>`)')
        return release


#: The pins a running stack program reads.
versions = Versions(ActivePins())
