"""The media library, declared against mocks.

The row is the test's own, a gated route at the home site's front under a name
no census row carries, and so are the roots (`ROOTS`): what is held is how
the map decides what the server is given, never what it says today.

Literals written here are the Gateway API's spellings.
"""

from __future__ import annotations

from pathlib import PurePosixPath

import apps_library
import pytest
from apps_library import SHARED
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from rendered_pods import container_of, mounts, pod_of, the_one

from kluster import conventions
from kluster.components.apps import library
from kluster.components.apps.exposure import PORTAL
from kluster.conventions.routes import Gate
from kluster.lib.versions import set_pins

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
SERVICE = 'kubernetes:core/v1:Service'
VOLUME = 'kubernetes:core/v1:PersistentVolume'

#: One root directly under the export, and one deeper in it.
ROOTS = {'one': 'First', 'two': 'Second/deeper'}


async def _declared(monkeypatch: pytest.MonkeyPatch, roots: dict[str, str]) -> Recorder:
    """The library sharing `roots`."""
    monkeypatch.setattr(library, 'ROOTS', roots)
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = apps_library.declared()
    return monitor


@pytest.mark.asyncio
async def test_the_server_is_given_each_root_under_its_name_read_only_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every mount of the pod is a volume over a root's own path, read-only at the volume and at the mount, right under the directory the server serves."""
    monitor = await _declared(monkeypatch, ROOTS)
    pod = pod_of(monitor)
    server = container_of(pod)
    volumes = {it.inputs['spec']['claimRef']['name']: it.inputs['spec']['nfs'] for it in monitor.of_type(VOLUME)}
    given = {
        PurePosixPath(path): volumes[mount.volume['persistentVolumeClaim']['claimName']]
        for path, mount in mounts(pod, server).items()
    }

    served = PurePosixPath(server['args'][-1])
    assert {path: nfs['path'] for path, nfs in given.items()} == {
        served / root: f'{conventions.NAS_EXPORT}/{path}' for root, path in ROOTS.items()
    }
    assert all(nfs['readOnly'] for nfs in given.values())
    assert all(mount['readOnly'] for mount in server['volumeMounts'])


@pytest.mark.asyncio
async def test_a_root_with_no_path_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """`nas_claim` takes the empty path for the whole export, which here is everything on the NAS, shared."""
    with pytest.raises(ValueError, match='whole'):
        _ = await _declared(monkeypatch, {**ROOTS, 'all': ''})


@pytest.mark.asyncio
async def test_the_route_reaches_the_server_at_the_home_front_behind_the_portals_basic_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route attaches to the home site's Gateway alone, asks the portal, and forwards to the port the server listens on and is probed at."""
    monitor = await _declared(monkeypatch, ROOTS)
    route = the_one(monitor, HTTP_ROUTE)
    service = the_one(monitor, SERVICE)
    pod = pod_of(monitor)
    server = container_of(pod)
    (port,) = service['spec']['ports']
    named = {it['name']: it['containerPort'] for it in server['ports']}
    (rule,) = route['spec']['rules']
    (gate,) = [it for it in rule['filters'] if it['type'] == 'ExternalAuth']

    assert [ref['name'] for ref in route['spec']['parentRefs']] == [conventions.GATEWAY_WAN]
    assert route['spec']['hostnames'] == [f'{SHARED.host}.{conventions.ZONE_PRIMARY}']
    assert gate['externalAuth']['http']['path'] == PORTAL.paths[Gate.BASIC]
    assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert named[port['targetPort']] == port['port']
    assert all(server[probe]['httpGet']['port'] in named for probe in ('readinessProbe', 'livenessProbe'))
