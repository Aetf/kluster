"""Version pins: stack-scoped YAML under `versions/`, one kind per key prefix.

What is under test is the boundary (docs/framework/pulumi.md §3.2). Every pin
is a string or a YAML mapping an operator or a renovate branch edited, and the
parser is the one place that turns it into something typed and refuses a
missing or malformed one by naming the key rather than failing further in.
Stack-scoped loading guarantees non-`apps` stacks cannot read `versions/apps.yaml`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pulumi
import pytest
from renovate_config import (
    Json5Object,
    Pin,
    as_version,
    effective,
    enabled,
    looked_up,
    merged,
    pins_off,
    pins_read,
    presented,
    reaches,
    reads,
    renovate_config,
    versioning,
)

from kluster.lib.versions import (
    CHART,
    IMAGE,
    MANIFEST,
    VERSIONS_DIR,
    ChartPin,
    Floor,
    ImagePin,
    ManifestPin,
    VersionFiles,
    Versions,
    override,
    read_versions,
    set_pins,
    versions,
)

ROOT = Path(__file__).parent.parent

DIGEST = f'sha256:{"a" * 64}'
REPOSITORY = 'ghcr.io/aetf/homelab-containers/caddy'

OCI_CHART: dict[str, object] = {
    'repository': 'oci://registry.example.invalid/charts',
    'version': 'v1.21.1',
    'digest': DIGEST,
    'definitions': True,
    'render-values': {'crds.enabled': 'true'},
}
HTTP_CHART: dict[str, object] = {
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

PINS: dict[str, object] = {
    'versions:talos': 'v1.13.9',
    'versions:chart-cert-manager': dict(OCI_CHART),
    'versions:chart-cloudnative-pg': dict(HTTP_CHART),
    'versions:manifest-gateway-api': dict(MANIFEST_PIN),
    'versions:image-gateway-caddy': f'{REPOSITORY}:3@{DIGEST}',
}


@pytest.fixture(autouse=True)
def pinned() -> Iterator[None]:
    """The pins every case starts from, restored once the case ends."""
    with override(dict(PINS)):
        yield


def _version_files() -> list[str]:
    """Repository-relative paths of every committed `versions/*.yaml` file."""
    return [str(path.relative_to(ROOT)) for path in sorted(VERSIONS_DIR.glob('*.yaml'))]


def test_read_versions_refuses_missing_or_empty_directory(tmp_path: Path) -> None:
    missing = tmp_path / 'does-not-exist'
    with pytest.raises(RuntimeError, match=re.escape(str(missing))):
        _ = read_versions(missing)

    empty = tmp_path / 'empty'
    empty.mkdir()
    with pytest.raises(RuntimeError, match=re.escape(str(empty))):
        _ = read_versions(empty)


def test_read_versions_refuses_non_mapping_file(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.yaml'
    _ = bad.write_text('- just\n- a-list\n', encoding='utf-8')
    with pytest.raises(RuntimeError, match=re.escape(str(bad))):
        _ = read_versions(tmp_path)


def test_read_versions_refuses_duplicate_keys_naming_both_files(tmp_path: Path) -> None:
    first = tmp_path / 'a.yaml'
    second = tmp_path / 'b.yaml'
    _ = first.write_text('versions:talos: v1.13.9\n', encoding='utf-8')
    _ = second.write_text('versions:talos: v1.13.10\n', encoding='utf-8')
    with pytest.raises(ValueError, match='versions:talos') as exc:
        _ = read_versions(tmp_path)
    assert str(first) in str(exc.value)
    assert str(second) in str(exc.value)


def test_stack_scoped_loading_isolates_apps_pins_from_other_stacks() -> None:
    """`physical`, `dns`, and `k8s-base` load `shared.yaml` and their own file, never `versions/apps.yaml`."""
    all_files = read_versions(VERSIONS_DIR)
    assert all_files.names(CHART)
    assert all_files.names(MANIFEST)
    assert all_files.names(IMAGE)

    apps = Versions(read_versions(VERSIONS_DIR, stack='apps'))
    assert apps.image['immich-server'].repository
    assert apps.image['claim-release'].repository

    k8s_base = Versions(read_versions(VERSIONS_DIR, stack='k8s-base'))
    assert k8s_base.chart['cilium'].version
    assert k8s_base.image['claim-release'].repository
    with pytest.raises(KeyError, match='versions:image-immich-server'):
        _ = k8s_base.image['immich-server']

    physical = Versions(read_versions(VERSIONS_DIR, stack='physical'))
    assert physical.talos
    assert physical.kubernetes
    with pytest.raises(KeyError, match='versions:image-immich-server'):
        _ = physical.image['immich-server']
    with pytest.raises(KeyError, match='versions:chart-cilium'):
        _ = physical.chart['cilium']

    dns = Versions(read_versions(VERSIONS_DIR, stack='dns'))
    with pytest.raises(KeyError, match='versions:image-immich-server'):
        _ = dns.image['immich-server']


def test_active_pins_reads_stack_scoped_versions_when_no_override_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a test override, the module-level `versions` loads `versions/<stack>.yaml` + `shared.yaml`."""
    monkeypatch.setattr(pulumi, 'get_stack', lambda: 'k8s-base')
    with override(None):
        assert versions.chart['cilium'].version == Versions(read_versions(VERSIONS_DIR)).chart['cilium'].version
        assert versions.image['claim-release'].repository
        with pytest.raises(KeyError, match='versions:image-immich-server'):
            _ = versions.image['immich-server']


def test_every_kind_shares_one_namespace_and_differs_by_key_prefix() -> None:
    """Which is what lets one renovate manager per kind match its own entries."""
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


def test_every_committed_pin_under_versions_parses_cleanly() -> None:
    """Every pin committed across `versions/*.yaml` passes its kind's parser."""
    files = read_versions(VERSIONS_DIR)
    parsed = Versions(files)
    assert parsed.talos
    assert parsed.kubernetes
    charts = files.names(CHART)
    manifests = files.names(MANIFEST)
    images = files.names(IMAGE)
    assert charts
    assert manifests
    assert images
    for name in charts:
        assert parsed.chart[name].version
    for name in manifests:
        assert parsed.manifest[name].release
    for name in images:
        assert parsed.image[name].digest


def test_a_structured_pin_wrapped_under_value_is_refused_by_name() -> None:
    """Chart and manifest pins are direct mappings under `versions/`; a stray `value:` wrapper is refused."""
    wrapped = VersionFiles({'versions:chart-cert-manager': {'value': dict(OCI_CHART)}})

    with pytest.raises(ValueError, match='versions:chart-cert-manager') as exc:
        _ = Versions(wrapped).chart['cert-manager']
    assert 'value:' in str(exc.value)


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
    """A half-filled configuration stops naming the key an operator has to write."""
    set_pins({})

    with pytest.raises(KeyError, match=missing):
        _ = read()


@pytest.mark.parametrize(
    'pin',
    [
        OCI_CHART | {'digest': None},
        OCI_CHART | {'digest': DIGEST.upper()},
        OCI_CHART | {'digest': 'a' * 64},
        HTTP_CHART | {'digest': DIGEST},
        OCI_CHART | {'repository': 'http://charts.example.invalid/'},
        OCI_CHART | {'version': 1.21},
        OCI_CHART | {'definitions': 'true'},
        HTTP_CHART | {'render-values': {'crds.enabled': 'true'}},
        OCI_CHART | {'render-values': {'crds.enabled': True}},
        OCI_CHART | {'floor': {'operator': '1.26'}},
        OCI_CHART | {'unknown': 'field'},
        'not-a-mapping',
    ],
    ids=[
        'oci without digest',
        'oci upper-case digest',
        'oci unqualified digest',
        'http with digest',
        'plain http repository',
        'numeric version',
        'string definitions',
        'render-values without definitions',
        'non-string render-value',
        'floor without document',
        'unknown field',
        'not a mapping',
    ],
)
def test_a_chart_pin_of_the_wrong_shape_is_refused_by_name(pin: object) -> None:
    set_pins(dict(PINS) | {'versions:chart-cert-manager': pin})

    with pytest.raises(ValueError, match='versions:chart-cert-manager'):
        _ = versions.chart['cert-manager']


@pytest.mark.parametrize(
    'pin',
    [
        MANIFEST_PIN | {'sha256': f'sha256:{"b" * 64}'},
        MANIFEST_PIN | {'sha256': 'B' * 64},
        MANIFEST_PIN | {'repository': 'not-an-owner-repo'},
        MANIFEST_PIN | {'asset': ''},
    ],
    ids=['prefixed sha256', 'upper-case sha256', 'no owner', 'no asset'],
)
def test_a_manifest_pin_of_the_wrong_shape_is_refused_by_name(pin: dict[str, str]) -> None:
    set_pins(dict(PINS) | {'versions:manifest-gateway-api': pin})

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
    set_pins(dict(PINS) | {'versions:image-gateway-caddy': value})

    with pytest.raises(ValueError, match='versions:image-gateway-caddy'):
        _ = versions.image['gateway-caddy']


def test_a_registry_named_with_a_port_keeps_it_out_of_the_tag() -> None:
    """The tag is what follows the *last* colon, and never contains a slash."""
    set_pins(dict(PINS) | {'versions:image-gateway-caddy': f'registry.invalid:5000/installation/caddy:3@{DIGEST}'})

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
    set_pins(dict(PINS) | {'versions:talos': value})

    with pytest.raises(ValueError, match='versions:talos'):
        _ = versions.talos


# --------------------------------------------------------------------------
# Renovate moves every image pin.

#: An image pin's key under `versions/`, whose `<name>` renovate does not capture.
IMAGE_KEY = re.compile(r'versions:image-([\w-]+):')


def _read_by_renovate() -> list[tuple[str, str, Pin]]:
    """Every image pin the custom managers read off `versions/*.yaml`, beside its key name and file path."""
    config = renovate_config()
    found: list[tuple[str, str, Pin]] = []
    for rel in _version_files():
        for pin in pins_off(config, rel):
            if key := IMAGE_KEY.search(pin.text):
                found.append((key[1], rel, pin))
    return found


def test_renovate_reads_every_image_pin_whole() -> None:
    """Every image pin is one renovate reads, once, as the reference the program pulls by.

    Renovate reads its configuration from the default branch, so a pin its
    pattern does not reach, or reaches only in part, sits on its release
    without a word: a pin with no digest is not read at all, and one whose
    repository the pattern cut short would be looked up as another image.
    """
    files = read_versions(VERSIONS_DIR)
    pins = Versions(files).image
    names = files.names(IMAGE)
    assert names

    read = [
        (name, pin.datasource, pin.name, pin.package, pin.value, pin.digest) for name, _, pin in _read_by_renovate()
    ]
    assert sorted(read, key=lambda pin: pin[0]) == [
        (name, 'docker', pins[name].repository, pins[name].repository, pins[name].tag, pins[name].digest)
        for name in sorted(names)
    ]


#: The name in the key of each image pin. They are read off the files alone, so
#: that a manager renovate's reading refuses fails the cases that read by it,
#: and not the module's collection.
IMAGE_PINS = read_versions(VERSIONS_DIR).names(IMAGE)


def _assert_pin_is_a_release_renovate_can_replace(
    config: Json5Object,
    rel: str,
    pin: Pin,
    *,
    hinted_versioning: bool = False,
) -> None:
    """Assert `pin` at `rel` is a non-prerelease version under its effective versioning, with any suffix declared."""
    assert pin.value is not None, f'{rel} ({pin.name}) has no tag'
    read = as_version(versioning(config, pin, rel), pin.value)

    assert read is not None, f'{rel} ({pin.name}): {pin.value} is no version'
    assert not read.prerelease, f'{rel} ({pin.name}): {pin.value} is a prerelease'
    if '-' in pin.value:
        rule = effective(config, looked_up(pin, rel), 'versioning')
        if rule is not None:
            another = f'{pin.name}-by-another-name'
            beside = looked_up(replace(pin, name=another, package=another), rel)
            assert not reaches(rule, beside), (
                f'{rel} ({pin.name}): the versioning of {pin.value} is stated of other images as well:\n{rule}'
            )
        else:
            assert hinted_versioning, f'{rel} ({pin.name}): no rule or hint says how the suffix of {pin.value} moves'


def _docker_conf_pins(config: Json5Object) -> list[tuple[str, Pin, bool]]:
    """Every `docker`-datasource pin the custom managers read off `docker/*.conf`, with whether its versioning is hinted."""
    found: list[tuple[str, Pin, bool]] = []
    for path in sorted((ROOT / 'docker').glob('*.conf')):
        rel = str(path.relative_to(ROOT))
        text = path.read_text()
        for manager in config['customManagers']:
            if not reads(manager, rel):
                continue
            for pin in pins_read(manager, text):
                if pin.datasource == 'docker':
                    hinted = pin.versioning is not None and 'versioningTemplate' not in manager
                    found.append((rel, pin, hinted))
    return found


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
    (rel, pin) = next((rel, pin) for key, rel, pin in _read_by_renovate() if key == name)
    assert sum(1 for key, _, _ in _read_by_renovate() if key == name) == 1
    _assert_pin_is_a_release_renovate_can_replace(config, rel, pin)


def test_every_docker_conf_image_pin_is_a_release_renovate_can_replace() -> None:
    """Every `docker`-datasource pin in `docker/*.conf` is a release under its versioning, with any suffix declared.

    A suffixed tag declares its versioning in a package rule naming its
    dependency or in an inline `versioning=` hint on the pin itself, never
    through the `docker` default, a blanket rule or a manager template
    (framework/pulumi.md §3.2, framework/ci.md §4).
    """
    config = renovate_config()
    pins = _docker_conf_pins(config)
    assert pins, 'no docker-datasource pins read off docker/*.conf'
    for rel, pin, hinted in pins:
        _assert_pin_is_a_release_renovate_can_replace(config, rel, pin, hinted_versioning=hinted)


def test_immichs_two_images_are_one_release() -> None:
    """immich's server and its machine-learning service are one release, and renovate looks each up by itself.

    Their group's pull request leaves them at different releases where the
    lookup of one finds nothing, or where upstream has published a release for
    one image and not for the other. The machine-learning tag is its release
    and then its flavour, after the last hyphen.
    """
    pins = Versions(read_versions(VERSIONS_DIR)).image
    release, _, _ = pins['immich-machine-learning'].tag.rpartition('-')

    assert release == pins['immich-server'].tag


def test_immichs_database_and_vchord_share_one_postgres_major() -> None:
    """immich's operand and its `ImageVolume` `vchord` extension are pinned to one PostgreSQL major.

    Renovate looks each image up by itself: `immich-database` leads with
    `<major>.<minor>-…` and `immich-vchord` ends with `-<major>`.
    """
    pins = Versions(read_versions(VERSIONS_DIR)).image
    database_major, dot, _ = pins['immich-database'].tag.partition('.')
    _, sep, vchord_major = pins['immich-vchord'].tag.rpartition('-')

    assert dot
    assert sep
    assert database_major.isdecimal()
    assert vchord_major == database_major


def test_the_runners_set_and_its_controller_are_of_one_minor() -> None:
    """The controller deletes a scale set whose chart is of another minor than its own (cluster-infra.md §1 item 15).

    Renovate looks each chart up by itself, and the two are in two stacks'
    files.
    """
    charts = Versions(read_versions(VERSIONS_DIR)).chart
    controller, runners = (
        charts[name].version.split('.')[:2] for name in ('gha-runner-scale-set-controller', 'gha-runner-scale-set')
    )

    assert runners == controller


def test_the_runners_pins_wait_on_no_other_pin() -> None:
    """The runners' two charts travel together, and their image by itself, outside the group of every other pin of the cluster's.

    A group's pull request waits on each of its members, and GitHub sets a day
    by which a release has to reach the runners (framework/ci.md §4). Renovate
    reports none of this as a fault.
    """
    config = renovate_config()
    release = {'matchUpdateTypes': ('minor',)}

    def group(path: str, name: str) -> object:
        return merged(config, {**presented(config, path, name), **release}, 'groupSlug')

    controller = group('versions/k8s-base.yaml', 'gha-runner-scale-set-controller')
    chart = group('versions/apps.yaml', 'gha-runner-scale-set')
    image = group('versions/apps.yaml', 'ghcr.io/aetf/actions-runner')
    others = {group('versions/k8s-base.yaml', 'reloader'), group('versions/apps.yaml', 'docker.io/devture/exim-relay')}

    assert controller == chart
    assert len({chart, image, *others}) == 2 + len(others)


#: The images that no pin names yet: an image lands ahead of its first pin,
#: whose digest is there only once it is published. The change that pins one
#: takes its name out.
AWAITING_A_PIN: frozenset[str] = frozenset({'victorialogs-datasource'})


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
    dep = f'ghcr.io/aetf/{image}'
    matches = [rel for _, rel, pin in _read_by_renovate() if pin.name == dep]
    if image in AWAITING_A_PIN:
        assert not matches, f'{dep} is pinned: take {image} out of AWAITING_A_PIN'
        pytest.skip(f'{dep} awaits its first pin')
    assert matches, f'no versions/*.yaml pin references {dep}'
    rel = matches[0]
    rebuild = {**presented(config, rel, dep), 'matchUpdateTypes': ('digest',)}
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
