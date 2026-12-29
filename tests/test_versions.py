"""Version pins: one namespace, the kind in the key, a parsed value out.

What is under test is the boundary (docs/framework/pulumi.md §3.2). Every pin
is a string or an object an operator or a renovate branch edited, and the
parser is the one place that turns it into something typed and refuses a
missing or malformed one by naming the key rather than failing further in. It
reads two sources -- a program's configuration and the `Pulumi.yaml` a script
opens -- and they have to agree.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import cast

import pulumi
import pytest
from renovate_config import (
    Pin,
    as_version,
    effective,
    enabled,
    looked_up,
    merged,
    pins_off,
    presented,
    reaches,
    renovate_config,
    versioning,
)

from kluster.lib.versions import (
    CHART,
    IMAGE,
    MANIFEST,
    ChartPin,
    Floor,
    ImagePin,
    ManifestPin,
    ProgramConfig,
    ProjectFile,
    Versions,
    read_project,
    versions,
)
from kluster.scripts.update_crds import sources

ROOT = Path(__file__).parent.parent

DIGEST = f'sha256:{"a" * 64}'
REPOSITORY = 'ghcr.io/aetf/homelab-containers/caddy'

OCI_CHART = {
    'repository': 'oci://registry.example.invalid/charts',
    'version': 'v1.21.1',
    'digest': DIGEST,
    'definitions': True,
    'render-values': {'crds.enabled': 'true'},
}
HTTP_CHART = {
    'repository': 'https://charts.example.invalid/',
    'version': '0.29.0',
    'definitions': False,
    'floor': {'operator': '1.26', 'document': 'cluster-infra.md §1 item 5'},
}
MANIFEST_PIN = {
    'repository': 'kubernetes-sigs/gateway-api',
    'release': 'v1.6.1',
    'asset': 'experimental-install.yaml',
    'sha256': 'b' * 64,
}

#: The configuration a program is handed: a plain pin as itself, an object as
#: the JSON text of its `value:`, which is how the engine passes a
#: project-level object to the language host and what `Config.get_object`
#: decodes.
PINS = {
    'versions:talos': 'v1.13.9',
    'versions:chart-cert-manager': json.dumps(OCI_CHART),
    'versions:chart-cloudnative-pg': json.dumps(HTTP_CHART),
    'versions:manifest-gateway-api': json.dumps(MANIFEST_PIN),
    'versions:image-gateway-caddy': f'{REPOSITORY}:3@{DIGEST}',
}


@pytest.fixture(autouse=True)
def pinned() -> Iterator[None]:
    """The pins every case starts from, and whatever was configured before restored once it ends.

    The cases here set program configuration in pytest's main context, which
    pytest-asyncio copies into every async case after them, so a pin a case
    breaks on purpose would otherwise be what those read.
    """
    before = dict(pulumi.runtime.config.CONFIG.get())
    pulumi.runtime.set_all_config(dict(PINS))
    yield
    pulumi.runtime.set_all_config(before)


def project_block() -> dict[str, object]:
    """The `config:` block of the repository's own `Pulumi.yaml`, loaded as `update_crds` loads it."""
    return sources.read_config(ROOT / 'Pulumi.yaml')


def test_a_project_file_with_no_config_block_is_refused_by_name(tmp_path: Path) -> None:
    # Read as a block that pins nothing, it would send its reader to the pin
    # the refusal names rather than to the file.
    project = tmp_path / 'Pulumi.yaml'
    _ = project.write_text('name: kluster\nruntime: python\n')

    with pytest.raises(RuntimeError, match=re.escape(str(project))):
        _ = read_project(project)


def test_every_kind_shares_one_namespace_and_differs_by_key_prefix() -> None:
    """Which is what lets one renovate manager per kind match its own entries.

    Every kind in one `versions:` namespace, read the same way from any stack
    because the keys are project-level configuration rather than one copy of
    the same value per stack.
    """
    assert versions.talos == 'v1.13.9'
    assert versions.image['gateway-caddy'] == ImagePin(REPOSITORY, '3', DIGEST)
    assert versions.chart['cert-manager'] == ChartPin(
        name='cert-manager',
        repository='oci://registry.example.invalid/charts',
        version='v1.21.1',
        digest=DIGEST,
        definitions=True,
        render_values={'crds.enabled': 'true'},
    )
    assert versions.chart['cloudnative-pg'] == ChartPin(
        name='cloudnative-pg',
        repository='https://charts.example.invalid/',
        version='0.29.0',
        digest=None,
        definitions=False,
        floor=Floor(operator='1.26', document='cluster-infra.md §1 item 5'),
    )
    assert versions.manifest['gateway-api'] == ManifestPin(name='gateway-api', **MANIFEST_PIN)


def test_a_chart_is_located_by_its_digest_where_its_registry_serves_one() -> None:
    """An OCI chart is pulled by its digest-pinned reference; an HTTP chart by its name in the repository."""
    assert versions.chart['cert-manager'].reference == f'oci://registry.example.invalid/charts/cert-manager@{DIGEST}'
    assert versions.chart['cloudnative-pg'].reference == 'cloudnative-pg'


def test_the_parser_reads_the_same_pins_from_a_program_and_from_the_file() -> None:
    """The program and `update_crds` read one block through one parser, and cannot disagree on a pin.

    Every pin in the repository's own `Pulumi.yaml`, read the way a script
    reads it -- the file's `config:` block -- and the way a program is handed
    it: a structured pin's `value:` as JSON text, a plain one as itself
    (`pulumi.Config.get_object` is the SDK's own decoder of that text). The
    two sources hand over different shapes and each undoes its own, so a
    source that did not would give a different pin or none.
    """
    block = project_block()
    project = ProjectFile(block)
    program: dict[str, str] = {}
    for key, value in block.items():
        if not key.startswith('versions:'):
            continue
        inner = cast('dict[str, object]', value)['value'] if isinstance(value, dict) else value
        program[key] = json.dumps(inner) if isinstance(inner, dict) else cast('str', inner)
    pulumi.runtime.set_all_config(program)
    from_file = Versions(project)
    from_program = Versions(ProgramConfig())

    charts = project.names(CHART)
    manifests = project.names(MANIFEST)
    images = project.names(IMAGE)
    # Not vacuous: the block pins every kind.
    assert charts
    assert manifests
    assert images
    for name in charts:
        assert from_program.chart[name] == from_file.chart[name], name
    for name in manifests:
        assert from_program.manifest[name] == from_file.manifest[name], name
    for name in images:
        assert from_program.image[name] == from_file.image[name], name
    assert from_program.talos == from_file.talos


def test_a_structured_pin_written_outside_value_is_refused_by_name() -> None:
    """Pulumi refuses an object written directly under a key, so a script reading the file does too.

    Otherwise the script would read a pin no program can ever be handed: the
    CLI fails the whole project file over it, `additionalProperties ...
    not allowed` against its config type declaration.
    """
    project = ProjectFile({'versions:chart-cert-manager': dict(OCI_CHART)})

    with pytest.raises(ValueError, match='versions:chart-cert-manager'):
        _ = Versions(project).chart['cert-manager']


@pytest.mark.parametrize(
    ('missing', 'read'),
    [
        ('versions:talos', lambda: versions.talos),
        ('versions:kubernetes', lambda: versions.kubernetes),
        ('versions:chart-nowhere', lambda: versions.chart['nowhere']),
        ('versions:manifest-nowhere', lambda: versions.manifest['nowhere']),
        ('versions:image-nowhere', lambda: versions.image['nowhere']),
    ],
    ids=['talos', 'kubernetes', 'chart', 'manifest', 'image'],
)
def test_a_pin_nothing_configures_is_refused_by_name(missing: str, read: Callable[[], object]) -> None:
    """A half-filled configuration is the ordinary state of a first run.

    So what matters is that the run stops naming the key an operator has to go
    and write, rather than somewhere downstream holding an empty string.
    """
    pulumi.runtime.set_all_config({})

    with pytest.raises(KeyError, match=missing):
        _ = read()


@pytest.mark.parametrize(
    'pin',
    [
        OCI_CHART | {'digest': None},
        OCI_CHART | {'digest': DIGEST.upper()},
        HTTP_CHART | {'digest': DIGEST},
        HTTP_CHART | {'repository': 'charts.example.invalid'},
        HTTP_CHART | {'version': 1.2},
        HTTP_CHART | {'definitions': 'yes'},
        HTTP_CHART | {'render-values': {'crds.enabled': 'true'}},
        OCI_CHART | {'render-values': {'crds.enabled': True}},
        HTTP_CHART | {'floor': {'operator': '1.26'}},
        HTTP_CHART | {'versoin': '0.30.0'},
        'https://charts.example.invalid:0.29.0',
    ],
    ids=[
        'oci without digest',
        'upper-case digest',
        'http with digest',
        'no scheme',
        'unquoted version',
        'definitions not a flag',
        'values without definitions',
        'value not a string',
        'floor without document',
        'misspelled field',
        'the old one-line form',
    ],
)
def test_a_chart_pin_of_the_wrong_shape_is_refused_by_name(pin: object) -> None:
    """Checked where the pin is read, so a mistake is a configuration error with a key on it.

    The repository decides the digest: an OCI registry serves one and Helm
    checks it, so an OCI pin without one would install whatever the tag names
    today, while an HTTP repository offers none, so a digest on one would read
    as a check that nothing makes.

    Each row is a pin that parses with one thing changed, so only the check
    of what changed can refuse it.
    """
    pulumi.runtime.set_all_config(
        dict(PINS)
        | {
            'versions:chart-cert-manager': pin
            if isinstance(pin, str)
            else json.dumps({key: value for key, value in cast('dict[str, object]', pin).items() if value is not None})
        }
    )

    with pytest.raises(ValueError, match='versions:chart-cert-manager'):
        _ = versions.chart['cert-manager']


@pytest.mark.parametrize(
    'pin',
    [
        MANIFEST_PIN | {'sha256': f'sha256:{"b" * 64}'},
        MANIFEST_PIN | {'repository': 'gateway-api'},
        {key: value for key, value in MANIFEST_PIN.items() if key != 'asset'},
    ],
    ids=['prefixed digest', 'no owner', 'no asset'],
)
def test_a_manifest_pin_of_the_wrong_shape_is_refused_by_name(pin: dict[str, str]) -> None:
    pulumi.runtime.set_all_config(dict(PINS) | {'versions:manifest-gateway-api': json.dumps(pin)})

    with pytest.raises(ValueError, match='versions:manifest-gateway-api'):
        _ = versions.manifest['gateway-api']


@pytest.mark.parametrize(
    'value',
    [
        f'{REPOSITORY}:3',
        f'{REPOSITORY}:3@{DIGEST[:16]}',
        f'{REPOSITORY}:3@{DIGEST.upper()}',
        f'{REPOSITORY}@{DIGEST}',
        f'{REPOSITORY}:3@{"a" * 64}',
        f':3@{DIGEST}',
    ],
    ids=['no digest', 'truncated', 'upper case', 'no tag', 'unqualified digest', 'no repository'],
)
def test_an_image_pin_that_is_not_a_whole_reference_is_refused(value: str) -> None:
    """Checked here rather than at apply time.

    A truncated paste is then a configuration error with a key on it, instead
    of a pull that reaches a registry and is refused there. The digest has to
    carry its algorithm and be lower case, because that is the spelling a
    registry serves and the one a device's marker is compared byte for byte
    against — a differently-spelled digest is a pin that never matches.
    """
    pulumi.runtime.set_all_config(dict(PINS) | {'versions:image-gateway-caddy': value})

    with pytest.raises(ValueError, match='versions:image-gateway-caddy'):
        _ = versions.image['gateway-caddy']


def test_a_registry_named_with_a_port_keeps_it_out_of_the_tag() -> None:
    """The tag is what follows the *last* colon, and never contains a slash."""
    pulumi.runtime.set_all_config(
        dict(PINS) | {'versions:image-gateway-caddy': f'registry.invalid:5000/installation/caddy:3@{DIGEST}'}
    )

    assert versions.image['gateway-caddy'] == ImagePin('registry.invalid:5000/installation/caddy', '3', DIGEST)


@pytest.mark.parametrize(
    'value',
    ['1.13.9', 'v1.13', 'latest', 'v1.13.9 ', '', 'v1.14.0-beta.1'],
    ids=['no v', 'minor line', 'not a version', 'trailing space', 'empty', 'pre-release'],
)
def test_a_talos_pin_that_is_not_a_release_tag_is_refused_by_name(value: str) -> None:
    """The tag is what the image factory's paths and the image names carry.

    So a value in any other spelling is refused where it is read, naming the
    key, rather than reaching the factory as a release it does not serve. A
    pre-release is refused as well, because the renovate manager for the key
    would track it as the release it precedes.
    """
    pulumi.runtime.set_all_config(dict(PINS) | {'versions:talos': value})

    with pytest.raises(ValueError, match='versions:talos'):
        _ = versions.talos


# --------------------------------------------------------------------------
# Renovate moves every image pin.

#: An image pin's key in `Pulumi.yaml`, whose `<name>` renovate does not capture.
IMAGE_KEY = re.compile(r'versions:image-([\w-]+):')


def _read_by_renovate() -> list[tuple[str, Pin]]:
    """Every image pin the custom managers read off `Pulumi.yaml`, beside the name in its key."""
    read = pins_off(renovate_config(), 'Pulumi.yaml')
    return [(key[1], pin) for pin in read if (key := IMAGE_KEY.search(pin.text))]


def test_renovate_reads_every_image_pin_whole() -> None:
    """Every image pin is one renovate reads, once, as the reference the program pulls by.

    Renovate reads its configuration from the default branch, so a pin its
    pattern does not reach, or reaches only in part, sits on its release
    without a word: a pin with no digest is not read at all, and one whose
    repository the pattern cut short would be looked up as another image.
    """
    project = ProjectFile(project_block())
    pins = Versions(project).image
    names = project.names(IMAGE)
    assert names

    read = [(name, pin.datasource, pin.name, pin.package, pin.value, pin.digest) for name, pin in _read_by_renovate()]
    assert sorted(read, key=lambda pin: pin[0]) == [
        (name, 'docker', pins[name].repository, pins[name].repository, pins[name].tag, pins[name].digest)
        for name in sorted(names)
    ]


#: The name in the key of each image pin. They are read off the file alone, so
#: that a manager renovate's reading refuses fails the cases that read by it,
#: and not the module's collection.
IMAGE_PINS = ProjectFile(project_block()).names(IMAGE)


@pytest.mark.parametrize('name', IMAGE_PINS)
def test_every_image_pin_is_a_release_renovate_can_replace(name: str) -> None:
    """The pinned tag is a release under the versioning renovate looks it up by, and a suffix in it is accounted for.

    Renovate reports neither fault: a tag its versioning reads no version in
    has its digest refreshed and nothing more, and one whose suffix no later
    tag repeats looks like a pin on its newest release. Whether a suffix
    repeats is its publisher's to say, so a package rule that names the
    dependency says it (framework/pulumi.md §3.2). The case holds that rule
    to be there, and to say it of no image it does not name, and not to be
    right.
    """
    config = renovate_config()
    (pin,) = [pin for key, pin in _read_by_renovate() if key == name]
    assert pin.value is not None
    read = as_version(versioning(config, pin, 'Pulumi.yaml'), pin.value)

    assert read is not None, f'{pin.value} is no version'
    assert not read.prerelease, f'{pin.value} is a prerelease'
    if '-' in pin.value:
        rule = effective(config, looked_up(pin, 'Pulumi.yaml'), 'versioning')
        assert rule is not None, f'no rule says how the suffix of {pin.value} moves'
        another = f'{pin.name}-by-another-name'
        beside = looked_up(replace(pin, name=another, package=another), 'Pulumi.yaml')
        assert not reaches(rule, beside), f'the versioning of {pin.value} is stated of other images as well:\n{rule}'


def test_immichs_two_images_are_one_release() -> None:
    """immich's server and its machine-learning service are one release, and renovate looks each up by itself.

    Their group's pull request leaves them at different releases where the
    lookup of one finds nothing, or where upstream has published a release for
    one image and not for the other. The machine-learning tag is its release
    and then its flavour, after the last hyphen.
    """
    pins = Versions(ProjectFile(project_block())).image
    release, _, _ = pins['immich-machine-learning'].tag.rpartition('-')

    assert release == pins['immich-server'].tag


def test_immichs_database_and_vchord_share_one_postgres_major() -> None:
    """immich's operand and its `ImageVolume` `vchord` extension are pinned to one PostgreSQL major.

    Renovate looks each image up by itself: `immich-database` leads with
    `<major>.<minor>-…` and `immich-vchord` ends with `-<major>`.
    """
    pins = Versions(ProjectFile(project_block())).image
    database_major, dot, _ = pins['immich-database'].tag.partition('.')
    _, sep, vchord_major = pins['immich-vchord'].tag.rpartition('-')

    assert dot
    assert sep
    assert database_major.isdecimal()
    assert vchord_major == database_major


@pytest.mark.parametrize('image', sorted(path.stem for path in (ROOT / 'docker').glob('*.Containerfile')))
def test_a_rebuild_of_a_self_built_image_is_proposed_of_its_own_accord(image: str) -> None:
    """A digest that moves under a pin's tag is a pull request, whatever else is open and with nobody asking for it.

    What else would hold it back, none of which renovate reports as a fault:
    the group every image pin is in unless a rule takes it out, whose pull
    request waits on each of its members; a limit on how many pull requests
    are open or opened in an hour, which renovate sets by default; a window;
    and an approval on the dashboard.
    """
    config = renovate_config()
    rebuild = {**presented(config, 'Pulumi.yaml', f'ghcr.io/aetf/{image}'), 'matchUpdateTypes': ('digest',)}
    unnamed = ('registry.example.invalid/image',)
    in_no_rule = {**rebuild, 'matchDepNames': unnamed, 'matchPackageNames': unnamed}

    assert enabled(config, rebuild)
    assert merged(config, rebuild, 'groupSlug') != merged(config, in_no_rule, 'groupSlug')
    # 0 is renovate's "no limit".
    assert {key: merged(config, rebuild, key) for key in ('prConcurrentLimit', 'prHourlyLimit')} == {
        'prConcurrentLimit': 0,
        'prHourlyLimit': 0,
    }
    assert merged(config, rebuild, 'schedule') is None
    assert not merged(config, rebuild, 'dependencyDashboardApproval')
