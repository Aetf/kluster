"""The tripwire of the layer that replaces `hubble-peer` when its ports change (`components.cilium.replace_hubble_peer`).

A program that declares one Service, named as the layer looks it up, runs
under the pinned `pulumi`, with the Kubernetes provider plugin the locked
`pulumi-kubernetes` registers, against the control plane's API server in
containers (`tests/control_plane.py`). The CLI runs on the host and reaches
the server on its published port (`ApiServer.host_kubeconfig`). An `up`
creates the Service with one port, and each case previews the same program
with that port's number changed under the same name, as the chart changes it
when Hubble's TLS is turned on or off.

-   **The defect**: the preview is refused for the duplicate name. Red once
    the provider previews the change as its update applies it, which is the
    layer's removal condition.
-   **The detour**: under the layer, the same change previews as a
    replacement. Red once what the layer leans on moves.

What the two cases share is the module's fixture: the plugin's install, the
server and the `up`. Each is asserted on there, so a plugin that was not
fetched or a server that did not start is an error in a case's set-up, never a
case's failure. So is a release that creates the Service under another field
ownership than a plain create leaves: its own Service would preview cleanly
while the cluster's, which a plain create made, is still refused. The provider
previews without the server where it cannot reach it, and such a preview
passes; so a preview counts only where the server answered a dry run of the
Service during it (`Created.previewed`). A preview refused for anything else
than the duplicate name fails the case of the defect in words of its own.

The suite fetches the plugin, an exception to the engine suites' fetching
nothing (framework/testing.md §8), and the control plane's images. Both
happen once for each worker that runs one of the cases. A preview writes
nothing to the server or to the state, so the cases read one `up`.
"""

from __future__ import annotations

import json
import shutil
import site
import subprocess as sp
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast

import control_plane
import pinned_image
import process_sessions
import pytest
from scratch_projects import ScratchProject, scratch_project

from kluster.components.cilium import HUBBLE_PEER_SERVICE

#: The provider plugin the program runs: the one the locked `pulumi-kubernetes` registers.
PLUGIN = version('pulumi-kubernetes')

#: How long installing the plugin may take, a download and its unpacking, and
#: how long one other `pulumi` command may, before the set-up or the case
#: fails naming the command: stop-losses, which nothing asserts on. On four
#: cores the set-up took 13 s and each case 4 s, and 20 s and 4 s with eight
#: busy processes beside them, the plugin's download included.
PLUGIN_TIMEOUT = 240
COMMAND_TIMEOUT = 120
#: The bound on a case, the module's set-up included for the first a worker
#: runs: above every bound inside it.
CASE_TIMEOUT = control_plane.CASE_TIMEOUT + PLUGIN_TIMEOUT + 2 * COMMAND_TIMEOUT

pytestmark = [
    pytest.mark.images(*control_plane.SERVER_PINS),
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

#: The label a container started here carries, the census of what a run left.
LABEL = 'kluster-test=test_hubble_peer_layer'
STACK = 'scratch'

#: The Service with its one port at `PROBE_PORT`, under the layer where
#: `PROBE_LAYERED` is `true`. It selects no pod, since no node runs one here
#: and the provider would wait for the Service's endpoints.
PROGRAM = f"""\
import os

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.cilium import replace_hubble_peer

layered = os.environ['PROBE_LAYERED'] == 'true'
k8s.core.v1.Service(
    'peer',
    metadata={{'name': {HUBBLE_PEER_SERVICE!r}, 'namespace': 'default'}},
    spec={{'ports': [{{'name': 'peer-service', 'port': int(os.environ['PROBE_PORT'])}}]}},
    opts=pulumi.ResourceOptions(transforms=[replace_hubble_peer] if layered else []),
)
"""
#: The chart's port with Hubble's TLS on, which the `up` creates the Service
#: with, and with it off, which the cases preview.
CREATED, CHANGED = 443, 80


@dataclass(frozen=True)
class Created:
    """The stack whose `up` created the Service at `CREATED`, and the server that holds it."""

    apiserver: control_plane.ApiServer
    scratch: ScratchProject

    def pulumi(self, *args: str, port: int, layered: bool) -> sp.CompletedProcess[str]:
        """One `pulumi` command against the server, with the Service's port at `port`."""
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args, '--stack', STACK],
            cwd=self.scratch.directory,
            env=self.scratch.env
            | {
                'KUBECONFIG': str(self.apiserver.host_kubeconfig),
                'PROBE_PORT': str(port),
                'PROBE_LAYERED': 'true' if layered else 'false',
            },
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    def previewed(self, *args: str, layered: bool) -> sp.CompletedProcess[str]:
        """A preview with the Service's port at `CHANGED`, which the server judged."""
        before = self.judged()
        done = self.pulumi('preview', *args, port=CHANGED, layered=layered)
        assert self.judged() > before, f'the preview sent the API server no dry run of the Service\n{_ran(done)}'
        return done

    def judged(self) -> int:
        """How many dry-run writes of a Service the server has answered, by its own count."""
        return sum(
            int(line.rpartition(' ')[2])
            for line in self.apiserver.must('get', '--raw', '/metrics').splitlines()
            if line.startswith('apiserver_request_total{') and 'dry_run="All"' in line and 'resource="services"' in line
        )


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _project(root: Path) -> ScratchProject:
    """The program's project, with an initialized stack and the provider's plugin in its home."""
    scratch = scratch_project(root, PROGRAM)
    # The program imports this repository's code, and `pulumi_crds` through
    # it, both installed editable: `addsitedir` reads the `.pth` files that
    # reach them, which the project's own `.pth` does not.
    (site_packages,) = (root / 'venv').glob('lib/python*/site-packages')
    _ = (site_packages / 'editable.pth').write_text(
        ''.join(f'import site; site.addsitedir({directory!r})\n' for directory in site.getsitepackages())
    )

    def pulumi(*args: str, timeout: int = COMMAND_TIMEOUT) -> str:
        done = process_sessions.run(
            ['pulumi', '--non-interactive', *args], cwd=scratch.directory, env=scratch.env, text=True, timeout=timeout
        )
        assert done.returncode == 0, _ran(done)
        return done.stdout

    # The backend in hand is the module's own, and holds nothing yet
    # (framework/testing.md §5.1).
    assert json.loads(pulumi('stack', 'ls', '--all', '--json')) == []
    _ = pulumi('stack', 'init', STACK)
    _ = pulumi('plugin', 'install', 'resource', 'kubernetes', PLUGIN, timeout=PLUGIN_TIMEOUT)
    return scratch


@pytest.fixture(scope='module')
def created(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Created]:
    pinned_image.require_podman('the tripwire runs the API server the cluster runs')
    root = tmp_path_factory.mktemp('stack')
    files = tmp_path_factory.mktemp('apiserver')
    try:
        scratch = _project(root)
        with control_plane.running(LABEL, files) as apiserver:
            stack = Created(apiserver, scratch)
            applied = stack.pulumi('up', '--yes', '--skip-preview', port=CREATED, layered=False)
            assert applied.returncode == 0, _ran(applied)
            stored = json.loads(
                apiserver.must('get', 'service', HUBBLE_PEER_SERVICE, '--show-managed-fields', '-o', 'json')
            )
            assert [port['port'] for port in stored['spec']['ports']] == [CREATED], stored
            # The cluster's Service is one a plain create made, its fields
            # under the provider's static manager. A release that creates
            # otherwise previews its own Service cleanly and leaves the
            # cluster's refused.
            owners = [(entry['manager'], entry['operation']) for entry in stored['metadata']['managedFields']]
            assert owners == [('pulumi-kubernetes', 'Update')], (
                f"pulumi-kubernetes {PLUGIN} creates a Service under {owners}, not as the cluster's `hubble-peer` was "
                'created: what this module previews is no longer what the cluster holds. That Service keeps the defect '
                'until an `up` has updated it, and the layer goes with this module once it has'
            )
            yield stack
    finally:
        # Unpacked, the plugin is hundreds of megabytes: gone with the module.
        shutil.rmtree(root / 'pulumi-home', ignore_errors=True)


def test_a_preview_of_a_changed_port_is_refused_for_the_duplicate_name(created: Created) -> None:
    """The defect: without the layer, the preview keeps the port the program drops, and the API server refuses the pair.

    Red once the provider previews the change: `replace_hubble_peer` then goes.
    """
    previewed = created.previewed(layered=False)

    assert previewed.returncode != 0, (
        f'pulumi-kubernetes {PLUGIN} previews a changed port in place, so the layer `replace_hubble_peer` has no '
        f'reason left: remove it, with everything its docstring lists\n{_ran(previewed)}'
    )
    assert 'Duplicate value: "peer-service"' in _ran(previewed), (
        f'the preview failed for something other than the duplicate port name\n{_ran(previewed)}'
    )


def test_under_the_layer_a_changed_port_previews_as_a_replacement(created: Created) -> None:
    """The detour: the same change under the layer's transform previews cleanly, the Service replaced."""
    previewed = created.previewed('--json', layered=True)

    assert previewed.returncode == 0, _ran(previewed)
    steps = cast('list[dict[str, Any]]', json.loads(previewed.stdout)['steps'])
    planned = [str(step['op']) for step in steps if str(step['urn']).endswith('::peer')]
    assert planned == ['replace']
