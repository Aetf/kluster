"""The UniFi pre-window probe, as the cutover runbook writes it (physical/gateway-cutover.md §3).

The probe is a throwaway Pulumi project the operator writes out of two
heredocs in the runbook and runs from the checkout root. Nothing else in the
repository holds it, so these cases read both files out of the runbook itself,
and a change to either is a change to what they run:

-   **its project file runs a program in the checkout's environment.** The
    `.venv` that `uv sync` makes holds no `pip`, which the language host asks
    for unless the toolchain is `uv`; under `uv` it asks for the checkout's
    `pyproject.toml` instead, two directories up. The project file names
    `uv`, as the root one does. The language host also picks `uv` on its own
    when it finds a `uv.lock` above the project, which a checkout has, so
    the case holds what the file and the tree do together rather than which
    of the two chose the toolchain. The case runs the pinned CLI
    on that file, verbatim, in a tree of the checkout's shape, against a
    `file://` backend and a home and `TMPDIR` of its own
    (`scratch_projects.cli_directories`). The program is a stand-in: the
    probe's own one configures the UniFi provider, which dials the controller,
    and fetches that provider's plugin to do it.
-   **its program declares what the runbook's pass reading names**, under the
    mocks, so no controller is dialed: every object through the provider the
    window's own `SiteFirewall` construction builds, and every object the
    console shows carrying the name the runbook's cleanup finds it by;
-   **its policies read every zone pair the census declares on the cluster
    zone**, its scratch zone standing in for the cluster's: an allow on each
    and an order on each, so that a pair the census gains is a pair the probe misses until
    the runbook covers it, and each allow's return flag the one the
    controller accepts on that pair.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import site
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import process_sessions
import pulumi
import pytest
from mock_monitor import declaring, run_with
from scratch_projects import PASSPHRASE, PYPROJECT, SETUP_TIMEOUT, cli_directories, scrubbed
from unifi_controller import Controller, zone_id

import kluster.components.gateway.unifi as unifi
from kluster import conventions

RUNBOOK = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway-cutover.md'
TRIPWIRE = Path(__file__).parent.parent / 'docs' / 'declarative' / 'physical.md'

#: Where the runbook puts the probe, relative to the checkout root it runs
#: from (`PROBE=$PWD/.claude/unifi-probe`), and the project's name in it.
PROBE = Path('.claude') / 'unifi-probe'
PROJECT = 'unifi-probe'

#: The bound of each `pulumi` command. The whole engine case, three commands
#: and the environment's set-up, took under 2 s on an idle 24-core machine;
#: the slowest real-CLI case testing.md §8 measured took 39 s with four busy
#: processes per core, and this is three times that. A stop-loss, which
#: nothing asserts on.
COMMAND_TIMEOUT = 120

#: The case bound, above the three commands and the environment's two `uv`
#: steps, each at its own bound; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 3 * COMMAND_TIMEOUT + 2 * SETUP_TIMEOUT


def heredoc(name: str, document: Path = RUNBOOK) -> str:
    """The file `document` writes into the probe's directory as `name`, as it lands there."""
    match = re.search(
        r'cat > "\$PROBE/' + re.escape(name) + r"\" <<'EOF'\n(?P<body>.*?)\n[ ]*EOF\n",
        document.read_text(),
        re.DOTALL,
    )
    assert match is not None, f'{document} writes no {name} for the probe'
    return textwrap.dedent(match['body']) + '\n'


# -- the project file ---------------------------------------------------------


#: Stands in for the probe's program: it runs, and says which environment it
#: ran in, without configuring a provider.
STAND_IN = """\
import os
import pathlib
import sys

_ = pathlib.Path(os.environ['PROBE_RAN_IN']).write_text(sys.prefix)
"""


def checkout(root: Path) -> Path:
    """A tree of the checkout's shape under `root`: a `uv` project, its `.venv`, and the probe's directory.

    The `.venv` is a `uv` environment, so it holds no `pip`, and its `.pth`
    file reaches the test run's packages, so nothing is fetched. The project
    is the scratch one rather than this repository's, which would lock and
    sync every dependency the repository has.
    """
    root.mkdir()
    _ = (root / 'pyproject.toml').write_text(
        PYPROJECT.format(major=sys.version_info.major, minor=sys.version_info.minor)
    )
    _ = process_sessions.run(['uv', 'lock', '-q', '--offline'], cwd=root, timeout=SETUP_TIMEOUT, check=True)
    venv = root / '.venv'
    _ = process_sessions.run(
        ['uv', 'venv', '-q', '--python', sys.executable, str(venv)], timeout=SETUP_TIMEOUT, check=True
    )
    (site_packages,) = venv.glob('lib/python*/site-packages')
    _ = (site_packages / 'test_run.pth').write_text('\n'.join(site.getsitepackages()) + '\n')
    probe = root / PROBE
    probe.mkdir(parents=True)
    return probe


@pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None,
    reason='the pinned pulumi CLI or uv is not on PATH',
)
@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_probes_project_runs_its_program_from_a_checkout(tmp_path: Path) -> None:
    probe = checkout(tmp_path / 'checkout')
    _ = (probe / 'Pulumi.yaml').write_text(heredoc('Pulumi.yaml'))
    _ = (probe / '__main__.py').write_text(STAND_IN)
    (tmp_path / 'state').mkdir()
    ran_in = tmp_path / 'ran-in'
    env = (
        scrubbed(os.environ)
        | cli_directories(tmp_path)
        | {
            'PULUMI_BACKEND_URL': (tmp_path / 'state').as_uri(),
            'PULUMI_CONFIG_PASSPHRASE': PASSPHRASE,
            'PULUMI_SKIP_UPDATE_CHECK': 'true',
            'UV_OFFLINE': '1',
            'PROBE_RAN_IN': str(ran_in),
        }
    )

    def pulumi_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args], cwd=probe, env=env, text=True, timeout=COMMAND_TIMEOUT
        )

    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = pulumi_cli('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = pulumi_cli('stack', 'init', 'probe')
    assert initialized.returncode == 0, initialized.stderr

    previewed = pulumi_cli('preview', '--json')

    # Planned, by a program that ran in the checkout's own environment.
    assert previewed.returncode == 0, previewed.stdout + previewed.stderr
    steps: list[dict[str, Any]] = json.loads(previewed.stdout)['steps']
    (stack,) = [step for step in steps if step['urn'].endswith(f'::{PROJECT}-probe')]
    assert stack['op'] == 'create'
    assert Path(ran_in.read_text()) == probe.parent.parent / '.venv'


# -- the program --------------------------------------------------------------


#: Where the probe's provider dials, which no case reaches: a documentation
#: address (RFC 5737).
GATEWAY_HOST = '192.0.2.1'

#: The objects the runbook's pass reading names, each by the type its
#: program declares it as: the provider, then the zone, the groups, the
#: policies, the order and the forward.
PROVIDER = 'pulumi:providers:unifi'
NAMED = {
    'unifi:index/firewallZone:FirewallZone',
    'unifi:index/firewallGroup:FirewallGroup',
    'unifi:index/firewallZonePolicy:FirewallZonePolicy',
    'unifi:index/portForward:PortForward',
}
ORDER = 'pulumi-python:dynamic/unifi_zone_policy_order:ZonePolicyOrder'
BRIDGED_ORDER = 'unifi:index/firewallZonePolicyOrder:FirewallZonePolicyOrder'


POLICY = 'unifi:index/firewallZonePolicy:FirewallZonePolicy'
ZONE = 'unifi:index/firewallZone:FirewallZone'


async def run_probe(document: Path = RUNBOOK) -> Controller:
    """The probe's program, as `document` writes it, declared under the mocks."""
    controller = await run_with(Controller(site=conventions.gateway.UNIFI_SITE), stack='probe', project=PROJECT)
    pulumi.runtime.set_all_config(
        {f'{PROJECT}:gatewayHost': GATEWAY_HOST, f'{PROJECT}:unifiApiKey': 'not-a-key'},
        secret_keys=[f'{PROJECT}:unifiApiKey'],
    )

    async with declaring():
        exec(compile(heredoc('__main__.py', document), str(PROBE / '__main__.py'), 'exec'), {'__name__': '__main__'})
    return controller


@pytest.mark.asyncio
async def test_the_probes_program_declares_what_the_runbook_reads_back() -> None:
    controller = await run_probe()

    # The pass reading: one provider, and one create for each object of the
    # kinds it names -- and nothing else.
    assert controller.types == {PROVIDER, ORDER, *NAMED}
    (provider,) = controller.of_type(PROVIDER)
    # The construction `SiteFirewall` builds its own provider with, which is
    # what makes the probe's answer the window's (`controller_provider`).
    assert provider.inputs['apiUrl'] == f'https://{GATEWAY_HOST}'
    for declaration in controller.declared:
        # An order dials the controller itself, through the construction
        # `SiteFirewall` builds its own with (`policy_order`).
        if declaration.typ not in (PROVIDER, ORDER):
            # A provider reference is the provider's URN, then its id.
            assert declaration.provider.rsplit('::', 1)[0].endswith(f'{PROVIDER}::{provider.name}'), declaration
        # The cleanup after a failure removes, in the console, whatever
        # `destroy` could not, by this name.
        if declaration.typ in NAMED:
            assert str(declaration.inputs['name']).startswith('kluster-probe'), declaration


@pytest.mark.asyncio
async def test_the_probe_reads_every_zone_pair_the_census_declares_on_the_cluster_zone() -> None:
    """A rerun that passes says the window's every pair will take its allows.

    The controller decides per pair, not per resource type: it refuses the
    return flag on an allow to `External` and accepts it everywhere else the
    census goes (Aetf/kluster-ops#709). So the probe answers for the window
    only on the pairs it holds an allow on, each flagged the way the
    controller accepts. An order is per pair too, so each carries one, ranking
    only that pair's policies, and one on a pair a flagged allow derives a
    `(Return)` onto runs after that allow, which is what lets a pass say the
    derivative needs no place in a batch.

    The pairs are the census's with the cluster zone on one side. Every census
    pair of stock zones is the exception, `Internal → External` and
    `External → Gateway` among them: a census pair holds no custom policy but
    the census's, so the probe has none to put there, and the census's own
    stand on it once the window has run.
    """
    controller = await run_probe()

    (scratch,) = controller.names(ZONE)
    zones = {
        unifi.Zone.INTERNAL: zone_id(unifi.ZONE_INTERNAL),
        unifi.Zone.EXTERNAL: zone_id(unifi.ZONE_EXTERNAL),
        unifi.Zone.GATEWAY: zone_id(unifi.ZONE_GATEWAY),
        unifi.Zone.CLUSTER: f'{scratch}_id',
    }
    rows = unifi.census()
    census = {
        (zones[row.source], zones[row.destination])
        for row in rows
        if isinstance(row, unifi.Pair) and unifi.Zone.CLUSTER in (row.source, row.destination)
    }
    allows = [inputs for inputs in controller.by_name(POLICY).values() if inputs['action'] == 'ALLOW']
    probed = {(inputs['source']['zoneId'], inputs['destination']['zoneId']) for inputs in allows}
    assert census <= probed, sorted(census - probed)
    stock = {
        (zones[row.source], zones[row.destination])
        for row in rows
        if isinstance(row, unifi.Pair) and unifi.Zone.CLUSTER not in (row.source, row.destination)
    }
    assert stock, 'the census orders no pair of stock zones'
    assert not stock & probed, f'the probe holds a policy on a census pair of stock zones: {sorted(stock & probed)}'
    for inputs in allows:
        toward_external = inputs['destination']['zoneId'] == zones[unifi.Zone.EXTERNAL]
        assert inputs.get('autoAllowReturnTraffic') is (None if toward_external else True), inputs['name']

    policies = controller.by_name(POLICY)
    pair_of = {
        f'{name}_id': (inputs['source']['zoneId'], inputs['destination']['zoneId']) for name, inputs in policies.items()
    }
    orders = controller.by_name(ORDER)
    ordered = {(inputs['source_zone_id'], inputs['destination_zone_id']) for inputs in orders.values()}
    assert census <= ordered, sorted(census - ordered)
    for name, inputs in orders.items():
        ranked = {pair_of[policy] for policy in inputs['policy_ids']}
        assert ranked == {(inputs['source_zone_id'], inputs['destination_zone_id'])}, name

    flagged = {name: pair_of[f'{name}_id'] for name, inputs in policies.items() if inputs.get('autoAllowReturnTraffic')}
    assert flagged, 'the probe flags no allow, so no order meets a `(Return)`'
    for name, inputs in orders.items():
        origins = {
            allow
            for allow, (source, destination) in flagged.items()
            if (destination, source) == (inputs['source_zone_id'], inputs['destination_zone_id'])
        }
        waits_on = {urn.rsplit('::', 1)[1] for urn in controller.depends_on(name, ORDER)}
        assert origins <= waits_on, name


@pytest.mark.asyncio
async def test_the_orders_tripwire_leaves_a_policy_of_its_pair_unlisted() -> None:
    """What the tripwire asks is whether a bridged batch short of its pair applies.

    So the program holds one more policy on the pair than its bridged order
    lists, and the order runs with that policy on the pair.
    """
    controller = await run_probe(TRIPWIRE)

    (order,) = controller.by_name(BRIDGED_ORDER).items()
    name, inputs = order
    pair = (inputs['sourceZoneId'], inputs['destinationZoneId'])
    on_pair = {
        policy
        for policy, held in controller.by_name(POLICY).items()
        if (held['source']['zoneId'], held['destination']['zoneId']) == pair
    }
    listed = {str(policy).removesuffix('_id') for policy in inputs['beforePredefinedIds']}
    (unlisted,) = on_pair - listed
    assert listed < on_pair
    assert unlisted in {urn.rsplit('::', 1)[1] for urn in controller.depends_on(name, BRIDGED_ORDER)}
