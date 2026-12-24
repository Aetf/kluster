"""The doors, declared against mocks, with their server run from its pin.

The rows here are the test's own, in zones no census row carries: an apex, and
`game` and `games` in a second zone, as the doors' rows are shaped. So what is
held is how the doors read the rows they are handed, never what the census
happens to say. The pin is the test's own too, and the case that runs the
server runs the pinned one.

Literals written here are the upstream projects' contracts (Kubernetes'
volume fields, nginx's answers), and the legacy server's webroot: which
directory it served each name from, as kluster-code's `src/index.ts` declares
its `staticSites`, which is the content the doors are copied from.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import process_sessions
import pytest
import pytest_asyncio
from apps_doors import APEX, COHOST, FRONTS, LAND, SERVER
from mock_monitor import Autonaming, Recorder, declaring, run_with
from node_selection import CLOUD, NODES, schedulable
from pinned_image import COMMAND_TIMEOUT, pinned, pulled, require_podman
from pod_containers import create, podman
from rendered_pods import DEPLOYMENT, config_files, container_of, mount_path, mounts, pod_of, the_one

from kluster.components.apps.doors import directories, doors
from kluster.conventions.routes import PROXIED, Apex, Exposure, Route

VOLUME = 'kubernetes:core/v1:PersistentVolume'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'


#: The doors once cut.
CUT = Exposure(
    routes=(
        Apex((APEX,)),
        Route('games', internet=PROXIED, zones=(COHOST,)),
        Route('game', internet=PROXIED, zones=(COHOST,)),
    )
)

#: The legacy webroot's directory each name was served from, which the copy
#: onto the NAS keeps.
LEGACY_WEBROOT = {APEX: 'door-jiahui', f'games.{COHOST}': 'door-shiyu', f'game.{COHOST}': 'door'}


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The doors as their land declares them."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        _ = doors(exposure=LAND, image=SERVER, fronts=FRONTS)
    return monitor


# -- the rows ----------------------------------------------------------------------


@pytest.mark.parametrize('exposure', [LAND, CUT], ids=['held', 'cut'])
def test_each_name_reads_its_legacy_directory_held_or_not(exposure: Exposure) -> None:
    assert directories(exposure) == LEGACY_WEBROOT


def test_a_row_the_doors_hold_no_directory_for_is_refused_before_anything_registers() -> None:
    """A name with no directory of its own would read the content's root, the three sites side by side."""
    stray = Exposure(routes=(*CUT.routes, Route('www', internet=PROXIED, zones=(APEX,))))

    with pytest.raises(ValueError, match="'www'"):
        _ = doors(exposure=stray, image=SERVER, fronts=FRONTS)


# -- the content -------------------------------------------------------------------


def test_the_content_is_the_nas_read_only_and_nothing_is_backed_up(declared: Recorder) -> None:
    """The files are edited on the NAS, which keeps them; the cluster holds no copy to restore."""
    pod = pod_of(declared)
    server = container_of(pod)
    content = mounts(pod, server)[mount_path(server, 'content')]
    claim = content.volume['persistentVolumeClaim']
    persistent = the_one(declared, VOLUME)

    assert content.read_only
    assert claim['readOnly'] is True
    assert persistent['spec']['nfs']['readOnly'] is True
    assert persistent['spec']['claimRef']['name'] == claim['claimName']
    assert the_one(declared, CLAIM)['metadata']['name'] == claim['claimName']
    assert not declared.of_type(SOURCE)


def test_the_one_pod_runs_at_the_home_site(declared: Recorder) -> None:
    """The export is reachable from home alone."""
    assert the_one(declared, DEPLOYMENT)['spec']['replicas'] == 1
    assert schedulable(pod_of(declared)['spec']) == set(NODES) - CLOUD


# -- the pinned server, run as the pod runs it -------------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_doors`.
LABEL = f'kluster-test={Path(__file__).stem}'


def ask(name: str, host: str) -> tuple[int, str]:
    """The server's answer to `/` under `host`: its status and its body."""
    written = podman(
        'exec', name, 'curl', '--silent', '--retry', '20', '--retry-connrefused', '--retry-delay', '1',
        '--header', f'Host: {host}', '--write-out', '\n%{http_code}', 'http://127.0.0.1:8080/',
    )  # fmt: skip
    body, _, code = written.rpartition('\n')
    return int(code), body


def test_the_pinned_server_serves_each_name_the_page_the_legacy_server_did(declared: Recorder) -> None:
    """The legacy webroot's directories, laid under the content as the copy lays them, answer each name with its own page.

    An alias of the apex that reached the server would be answered 404: no
    server lists it.
    """
    require_podman('the server is run from the image it is pinned to')
    pod = pod_of(declared)
    server = container_of(pod)
    content = mount_path(server, 'content')
    pages = {f'{content}/{directory}/index.html': directory for directory in LEGACY_WEBROOT.values()}
    image = pulled(pinned('static-site'))
    name = f'kluster-test-doors-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        create(image, pod, server, name=name, label=LABEL, files=config_files(declared, pod, server) | pages)
        _ = podman('start', name)
        answers = {host: ask(name, host) for host in LEGACY_WEBROOT}
        alias = ask(name, f'www.{APEX}')

    assert answers == {host: (200, directory) for host, directory in LEGACY_WEBROOT.items()}
    assert alias[0] == 404
