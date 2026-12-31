"""Talos, and the provider the deploy asks, accept the machine configuration the Talos component renders.

`test_talos_config.py` holds the component's patches to the design; this
holds what they add up to against Talos itself. A patch can say exactly what
the design asks for and still be refused by the release that has to boot it
-- a `LinkConfig` route written as `destination: 0.0.0.0/0` is one, which
Talos rejects as an unspecified prefix -- and nothing short of Talos' own
validation sees that before the first `up`.

Two programs judge what the component renders, and each refuses what the
other lets through (declarative/physical.md §2): the fleet's `talosctl`
validates the finished document, whose values the provider only decodes, and
the provider decodes the patches with the machinery it was built with, an
older release than the fleet's, which refuses forms the newer one reads.

For `talosctl`, a shape is rendered the way the provider renders it: the base
configuration `talosctl gen config` generates for the contract the component
writes for (`talos.CONFIGURATION_CONTRACT`), which is not the release that
judges it, from one secrets bundle, with the component's patches applied in
the order `talos.patches` lists them, with the generation options of the
provider's `talos_machine_configuration` data source (cluster discovery on, no
documentation or examples in the output). The result then goes through
`talosctl validate --strict`, in the mode the node's platform runs in, and
some warnings are accepted, each by all that it says (`ACCEPTED_WARNINGS`).

The provider is asked itself, with the program's own call: the physical
program runs against the stand-ins of `physical_installation`, and the
arguments it hands the provider for each node go to the plugin the locked
`pulumiverse-talos` registers, which `talos_provider` runs. The case
downloads the plugin (framework/testing.md §8).

`talosctl` is the one `mise.toml` pins, and it has to be the fleet's release
(`versions:talos` in `versions/physical.yaml`): the validation is the fleet release's only
if that release does it. It is stricter than a node on warnings, which a
node's apply returns without refusing the document, and it does not reach the
checks a node makes against its own running state on top of the document.
A missing binary fails rather than skips
-- a skip would leave `checks` green with nothing validated, and the test
jobs of `checks` install the tools the test suite runs.

The shapes `talosctl` judges are built here, from the inputs the physical
stack passes, and rendered through `talos.patches`, the component's public
function; `test_talos_config.py` keeps a table of its own. A table the two
shared would live in a named module under `tests/`, since no test module
imports another (framework/testing.md §2).
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

import physical_installation
import pinned_tools
import process_sessions
import pytest
import talos_provider
import yaml
from mock_monitor import declaring
from renovate_config import looked_up, matchers, pins_off, reaches, renovate_config
from ruamel.yaml import YAML

from kluster import conventions
from kluster.components import talos
from kluster.components.talos import image
from kluster.lib import versions
from kluster.stacks import physical

ROOT = Path(__file__).parent.parent

#: The `[tools]` key `mise.toml` pins talosctl under, which is also the name
#: renovate's mise manager gives the dependency.
TOOL = 'talosctl'

#: The Pulumi config keys holding the fleet's Talos and Kubernetes releases.
TALOS_KEY = 'versions:talos'
KUBERNETES_KEY = 'versions:kubernetes'

#: The warnings a configuration may draw. Talos v1.14 deprecates
#: `machine.files`, in which the blockio class travels, and v1.15
#: `machine.seccompProfiles`, which holds the CI runners' profile, each for
#: documents that `talos.CONFIGURATION_CONTRACT`'s release does not have. Each
#: is compared whole, so any other warning is still a refusal, and it goes
#: with the contract's move onto a release that has its document.
ACCEPTED_WARNINGS = (
    'warning: .machine.files is deprecated; use dedicated configuration documents instead',
    'warning: .machine.seccompProfiles is deprecated; use SeccompProfileConfig documents instead',
)

#: What the cluster endpoint and the balancer's SAN stand in for: the address
#: the cloud assigns the balancer, which no configuration here names. Any
#: address serves, since validation checks that the endpoint is a URL and the
#: SAN an address, not which ones.
BALANCER = '203.0.113.10'

#: The address reserved for the balancer's next creation, which a control plane
#: lists beside the balancer's in its SANs. Any address serves here too.
RESERVED = '203.0.113.20'

#: What a node's installer is built from: a schematic id, in the factory's
#: shape for one (64 hex digits). Any id serves: validation does not read
#: `machine.install.image`.
SCHEMATIC = '0' * 64

#: How `talosctl validate` is told which platform checks to apply.
Mode = Literal['cloud', 'metal']

#: The mode each Talos platform a node boots runs in, as Talos' own platform
#: code reports it (each platform's `Mode()` under
#: `internal/app/machined/pkg/runtime/v1alpha1/platform/`). A shape looks its
#: mode up by the platform its image is built for, so a node moved to a
#: platform missing here fails by name rather than validating in a mode it no
#: longer runs in.
PLATFORM_MODES: dict[str, Mode] = {'oracle': 'cloud', 'nocloud': 'cloud'}


@dataclass(frozen=True)
class Shape:
    """One node shape: its role, the site it is at, the platform it boots, and the inputs `talos.patches` renders it from."""

    role: talos.Role
    site: conventions.Site
    platform: str
    inputs: dict[str, Any] = field(default_factory=dict[str, Any])

    @property
    def mode(self) -> Mode:
        return PLATFORM_MODES[self.platform]


def volume_on_the_dedicated_vip_node() -> str:
    """The name of a census volume on the dedicated-VIP node.

    Read from `conventions.NODE_VOLUMES` so that the name validated is one the
    fleet renders; a census with no such row fails here by name.
    """
    names = [
        name
        for name, entry in sorted(conventions.NODE_VOLUMES.items())
        if entry.attached_node == conventions.DEDICATED_VIP_NODE
    ]
    assert names, 'no node volume is on the dedicated-VIP node'
    return names[0]


def plain_control_plane() -> str:
    """The name of a cloud node that holds no dedicated VIP, which a plain control plane is rendered as."""
    plain = [node for node in conventions.CLOUD_NODES if node != conventions.DEDICATED_VIP_NODE]
    assert plain, 'every cloud node holds the dedicated VIP'
    return plain[0]


#: Every node shape the component renders, with the inputs the physical stack
#: gives it, each under the name of a node the fleet renders it for, which is
#: the node's hostname, which also gives it its thin pool (`talos.THIN_POOLS`).
#: A plain control plane is a cloud node with nothing else of its own, its
#: thin pool beside a capped EPHEMERAL on its boot volume; the dedicated-VIP
#: control plane carries the volume that follows the VIP too; the homelab
#: worker states its own address, takes BGP from its gateway, and fills a
#: disk of its own with its thin pool.
SHAPES: dict[str, Shape] = {
    'control-plane': Shape(
        'controlplane', conventions.Site.CLOUD, image.CLOUD_PLATFORM, {'hostname': plain_control_plane()}
    ),
    'dedicated-vip': Shape(
        'controlplane',
        conventions.Site.CLOUD,
        image.CLOUD_PLATFORM,
        {'hostname': conventions.DEDICATED_VIP_NODE, 'volume': volume_on_the_dedicated_vip_node()},
    ),
    'homelab-worker': Shape(
        'worker',
        conventions.Site.HOME,
        image.HOMELAB_PLATFORM,
        {
            'hostname': conventions.HOMELAB_NODE,
            'static_address': talos.STATIC_ADDRESSES[conventions.HOMELAB_NODE],
            'bgp_peer': f'{conventions.CLUSTER_VLAN.require_gateway()}/32',
        },
    ),
}

#: The one bound a `talosctl` call runs under: each takes under a second in a
#: loaded run, and the first case makes at most four -- the module's version
#: check and secrets, its own render and validate -- so summed they stay below
#: the 60 s case bound and a hung call is named by its own timeout.
TIMEOUT = 12

#: The bound on the case that asks the provider: above the plugin's download, a
#: call for the bundle and one for each node, and the program's run, which
#: takes a few seconds.
PROVIDER_CASE_TIMEOUT = talos_provider.INSTALL_TIMEOUT + 10 * talos_provider.CALL_TIMEOUT


def pinned(key: str) -> str:
    """The release `versions/physical.yaml` pins under `key`."""
    return str(yaml.safe_load((ROOT / 'versions' / 'physical.yaml').read_text())[key])


def pinned_release() -> str:
    """The fleet's Talos release."""
    return pinned(TALOS_KEY)


def run(argv: Sequence[str], cwd: Path) -> str:
    """Run one `talosctl` command; a non-zero exit fails the case with what Talos said."""
    proc = process_sessions.run(argv, cwd=cwd, text=True, timeout=TIMEOUT, check=False)
    if proc.returncode != 0:
        pytest.fail(f'`{" ".join(argv)}` exited {proc.returncode}:\n{proc.stderr.strip() or proc.stdout.strip()}')
    return proc.stdout


@pytest.fixture(scope='module')
def talosctl() -> str:
    """The pinned `talosctl`, refused if it is missing or is some other release."""
    binary = pinned_tools.located(TOOL)
    reported = process_sessions.run(
        [binary, 'version', '--client', '--short'], text=True, timeout=TIMEOUT, check=True
    ).stdout
    release = pinned_release()
    found = re.search(r'Talos (v\S+)', reported)
    assert found is not None, f'{binary} reported no release: {reported!r}'
    assert found[1] == release, (
        f'{binary} is Talos {found[1]} and the fleet runs {release}: '
        f'the suite runs under `mise x` after `mise install`, and mise.toml pins the fleet release'
    )
    return binary


@pytest.fixture(scope='module')
def secrets(talosctl: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One secrets bundle every shape is rendered from, as the provider's `Secrets` resource is."""
    bundle = tmp_path_factory.mktemp('talos') / 'secrets.yaml'
    run([talosctl, 'gen', 'secrets', '--talos-version', pinned_release(), '--output-file', str(bundle)], bundle.parent)
    return bundle


def secretbox_secret(bundle: Path) -> str:
    """The generated key the component states in a control plane's patch."""
    document = cast('dict[str, Any]', yaml.safe_load(bundle.read_text()))
    return str(document['secrets']['secretboxencryptionsecret'])


def patches(shape: Shape, bundle: Path) -> list[str]:
    """The patch list the component gives one node shape, as the provider receives it."""
    return talos.patches(
        installer=f'factory.talos.dev/{shape.platform}-installer/{SCHEMATIC}:{pinned_release()}',
        role=shape.role,
        site=shape.site,
        cert_sans=[BALANCER, RESERVED],
        secretbox_secret=secretbox_secret(bundle) if shape.role == 'controlplane' else None,
        **shape.inputs,
    )


def render(talosctl: str, bundle: Path, shape: Shape, patches: Sequence[str], directory: Path) -> Path:
    """One node's machine configuration, generated and patched as the provider does it."""
    flags: list[str] = []
    for index, patch in enumerate(patches):
        path = directory / f'patch-{index}.json'
        _ = path.write_text(patch)
        flags += ['--config-patch', f'@{path}']
    output = directory / f'{shape.role}.yaml'
    run(
        [
            talosctl,
            'gen',
            'config',
            conventions.CLUSTER_NAME,
            f'https://{BALANCER}:{conventions.MANAGEMENT_PORTS.kubernetes}',
            '--talos-version',
            talos.CONFIGURATION_CONTRACT,
            '--with-secrets',
            str(bundle),
            '--output-types',
            shape.role,
            '--with-docs=false',
            '--with-examples=false',
            *flags,
            '--output',
            str(output),
        ],
        directory,
    )
    return output


def complaints(talosctl: str, configuration: Path, mode: Mode) -> list[str]:
    """What the release has against a configuration, its warnings among it, but for `ACCEPTED_WARNINGS`; a line each."""
    argv = [talosctl, 'validate', '--config', str(configuration), '--mode', mode, '--strict']
    proc = process_sessions.run(argv, cwd=configuration.parent, text=True, timeout=TIMEOUT, check=False)
    # `--strict` makes errors of the `v1alpha1` document's warnings alone:
    # another document's are printed, and the exit stays 0.
    said = [line.strip().removeprefix('* ') for line in proc.stderr.splitlines() if line.strip()]
    # Each list of errors is headed by its count, under the section it is of.
    held = [line for line in said if re.fullmatch(r'(.+: )?\d+ errors? occurred:', line) is None]
    assert held or proc.returncode == 0, (
        f'`{" ".join(argv)}` exited {proc.returncode} and named no error:\n{proc.stderr}{proc.stdout}'
    )
    return [line for line in held if line not in ACCEPTED_WARNINGS]


def identity(document: dict[str, Any]) -> tuple[str, str | None]:
    """Which rendered document a patch lands in.

    A patch of its own kind is appended as a document of that kind, which a
    `name` tells apart from others of the same kind where it has one; a patch
    with no kind is a strategic merge into the `v1alpha1` document.
    """
    if 'kind' not in document:
        return ('v1alpha1', None)
    name = document.get('name')
    return (str(document['kind']), None if name is None else str(name))


def missing(patch: object, rendered: object, path: str = '') -> list[str]:
    """The paths of what `patch` sets that `rendered` does not carry.

    A mapping is contained key by key, a list item by item -- each item of the
    patch present somewhere in the rendered list, which holds whether Talos
    appended the patch's list to the base's or replaced the base's with it --
    and a scalar by equality.
    """
    if isinstance(patch, dict):
        if not isinstance(rendered, dict):
            return [path or '.']
        found = cast('dict[str, object]', rendered)
        lost: list[str] = []
        for key, value in cast('dict[str, object]', patch).items():
            at = f'{path}.{key}'
            lost += [at] if key not in found else missing(value, found[key], at)
        return lost
    if isinstance(patch, list):
        if not isinstance(rendered, list):
            return [path]
        items = cast('list[object]', rendered)
        return [
            f'{path}[{index}]'
            for index, item in enumerate(cast('list[object]', patch))
            if not any(missing(item, candidate) == [] for candidate in items)
        ]
    return [] if patch == rendered else [path]


def assert_landed(applied: Sequence[str], configuration: str) -> None:
    """`configuration` carries everything each patch of `applied` sets."""
    # A configuration that silently dropped a patch would be accepted while
    # describing some other node. Read as YAML 1.2, the version Talos writes:
    # a file's `permissions` render as `0o644`, which 1.2 reads as the integer
    # the patch states and 1.1 as a string.
    loaded = YAML(typ='safe', pure=True).load_all(configuration)  # pyright: ignore[reportUnknownMemberType] -- ruamel's `load_all` is untyped
    rendered = {
        identity(document): document for document in cast('list[dict[str, Any] | None]', list(loaded)) if document
    }
    for patch in applied:
        document = cast('dict[str, Any]', json.loads(patch))
        key = identity(document)
        assert key in rendered, f'{key} is not in the rendered configuration'
        lost = missing(document, rendered[key])
        assert lost == [], f'{key} does not carry what its patch sets: {lost}'


@pytest.mark.parametrize('name', list(SHAPES))
def test_talos_accepts_every_node_shape(name: str, talosctl: str, secrets: Path, tmp_path: Path) -> None:
    shape = SHAPES[name]
    applied = patches(shape, secrets)
    configuration = render(talosctl, secrets, shape, applied, tmp_path)
    assert_landed(applied, configuration.read_text())
    assert complaints(talosctl, configuration, shape.mode) == []


#: Patches that Talos v1.14 and v1.15 both warn of, by what the warning says: a
#: deprecated field of `v1alpha1`, whose warning `--strict` makes an error, and
#: a document beside it, whose warning is printed and leaves the exit at 0.
WARNED: dict[str, dict[str, Any]] = {
    '.machine.install.extensions is deprecated': {
        'machine': {'install': {'extensions': [{'image': 'ghcr.io/siderolabs/example:v1'}]}}
    },
    'hostnames: name "two words"': {
        'apiVersion': 'v1alpha1',
        'kind': 'StaticHostConfig',
        'name': '192.0.2.7',
        'hostnames': ['two words'],
    },
}


@pytest.mark.parametrize('said', list(WARNED), ids=['a-deprecated-field', 'a-document-beside'])
def test_a_warning_that_is_not_accepted_is_a_complaint(said: str, talosctl: str, secrets: Path, tmp_path: Path) -> None:
    """The accepted warnings take no other with them, whichever document the other is of."""
    shape = SHAPES['control-plane']
    applied = [*patches(shape, secrets), json.dumps(WARNED[said])]
    (complaint,) = complaints(talosctl, render(talosctl, secrets, shape, applied, tmp_path), shape.mode)
    assert said in complaint


@pytest.fixture
def provider(tmp_path: Path) -> Iterator[talos_provider.Provider]:
    root = tmp_path / 'provider'
    try:
        with talos_provider.running(talos_provider.installed(root)) as provider:
            yield provider
    finally:
        # Unpacked, the plugin is a hundred megabytes: gone with the case.
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(shutil.which('pulumi') is None, reason='the pinned pulumi CLI is not on PATH')
@pytest.mark.timeout(PROVIDER_CASE_TIMEOUT)
@pytest.mark.asyncio
async def test_the_provider_accepts_every_nodes_configuration(
    provider: talos_provider.Provider, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The provider answers each call the program makes with a configuration; a refusal raises with its own words.

    The pinned provider's machinery is older than the fleet's, and a deploy
    whose configuration it refuses stops there. The arguments are the
    program's, so whatever the component comes to hand the provider is put
    to it here too.
    """
    releases = {key: pinned(key) for key in (TALOS_KEY, KUBERNETES_KEY)}
    # The program takes the bundle the provider generated: the invented one
    # holds no certificate the provider could read.
    generated = provider.secrets(talos_version=releases[TALOS_KEY])
    monkeypatch.setattr(physical_installation, 'generated_secrets', lambda: generated)
    installation = await physical_installation.install(monkeypatch, tmp_path)
    versions.set_pins(physical_installation.VERSIONS_CONFIG | releases)
    async with declaring():
        await physical.main()

    assert len(installation.configurations) == len(conventions.ALL_NODES)
    for arguments in installation.configurations:
        # The base `talosctl` judges above is the one the program asks for.
        assert arguments['talosVersion'] == talos.CONFIGURATION_CONTRACT
        # The program ran on the committed pins, and not on the stand-ins'.
        assert arguments['kubernetesVersion'] == releases[KUBERNETES_KEY]
        assert_landed(arguments['configPatches'], provider.configuration(arguments))


def test_talosctl_is_the_fleets_release() -> None:
    """The verdict above is the pinned release's only while the two pins agree.

    `mise.toml`'s talosctl is what validates; `versions:talos` is what every
    node runs. A validator a minor behind the fleet would accept a document
    the fleet's release refuses, or the other way round.
    """
    tools = tomllib.loads((ROOT / 'mise.toml').read_text())['tools']
    assert f'v{tools[TOOL]}' == pinned_release()


def test_renovate_moves_both_pins_in_one_pull_request() -> None:
    """The pair the test above holds equal has to move together, from one list of releases.

    Two managers read them: the custom manager for `versions/*.yaml` reads
    `versions:talos`, and the mise manager reads `mise.toml`. The rule that
    groups the Talos release has to name both dependencies, so one pull
    request carries both halves under one approval, and it has to sit after
    the rule grouping the whole mise manager as the toolchain, since the last
    matching rule wins a field, and no rule after it that sets a group may be
    able to match either half, by dependency, package, manager, file or data
    source. It names the data source both halves read, so neither sees a
    release the other does not. Nothing goes red on a pull
    request that breaks this in renovate itself -- renovate reads its
    configuration from the default branch -- so it is held here.
    """
    config = renovate_config()

    (pin,) = [pin for pin in pins_off(config, 'versions/physical.yaml') if pin.text.startswith('versions:talos:')]
    assert pin.value == pinned_release()
    depname = pin.name
    datasource = pin.datasource

    rules = config['packageRules']
    (toolchain,) = [
        index
        for index, rule in enumerate(rules)
        if rule.get('matchManagers') == ['mise'] and 'matchDepNames' not in rule
    ]
    (fleet,) = [index for index, rule in enumerate(rules) if depname in rule.get('matchDepNames', [])]
    rule = rules[fleet]
    assert toolchain < fleet
    assert sorted(rule['matchDepNames']) == sorted([depname, TOOL])
    assert matchers(rule) == ['matchDepNames']
    assert rule.get('overrideDatasource') == datasource
    assert rule.get('groupSlug') is not None
    # No later rule that sets a group can match either half, by any matcher.
    halves = {
        depname: looked_up(pin, 'versions/physical.yaml'),
        # Renovate's mise manager resolves `talosctl` to that same repository.
        TOOL: {
            'matchDepNames': (TOOL,),
            'matchPackageNames': (depname,),
            'matchManagers': ('mise',),
            'matchFileNames': ('mise.toml',),
            'matchDatasources': (datasource,),
        },
    }
    for later in rules[fleet + 1 :]:
        if 'groupName' not in later and 'groupSlug' not in later:
            continue
        for half, presents in halves.items():
            assert not reaches(later, presents), f'a later rule regroups {half}:\n{later}'
