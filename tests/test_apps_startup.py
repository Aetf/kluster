"""The wait ahead of a pod's containers, run under the tools of the image it runs in, and what it orders in an apply.

The rendered command runs here as the container runs it. For a connection, its
`/bin/sh` and its `nc` are read out of the pinned image (`image_busybox`); for
the portal's document it runs in a container of that image, whose `curl` links
libraries of the image's own. The image is the one the container names, by the
pin it is configured with (`image_busybox.pins_of`). Its `sleep` is the case's
own, which makes the need ready, so a run goes from a need that is not ready
to one that is with no time passing. The order is read off the registrations
of a run against mocks, as the engine is given them.
"""

from __future__ import annotations

import socket
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import apps_program
import image_busybox
import process_sessions
import pulumi
import pulumi_kubernetes as k8s
import pytest
import sso_portal
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.apps.database import Database
from kluster.components.apps.exposure import PORTAL
from kluster.components.apps.startup import Need, Store, starts_after
from kluster.conventions.sso import Issuer
from kluster.lib.versions import ImagePin

#: The `sleep` between two attempts: it opens the port, whose bound socket is
#: the command's standard input, and returns at once.
SLEEP = f"""#!{sys.executable}
import socket
socket.socket(fileno=0).listen()
"""


def image_of(wait: k8s.core.v1.ContainerArgs) -> ImagePin:
    """The pin of the image `wait` runs in."""
    return pinned(image_busybox.pins_of(VERSIONS_CONFIG)[cast('str', wait.image)])


def path_of(wait: k8s.core.v1.ContainerArgs, cache: Path, into: Path) -> Path:
    """The applets of the image `wait` runs in, laid out under `into`, `sleep` replaced by `SLEEP`."""
    applets = image_busybox.applets(image_busybox.extracted(image_of(wait), cache), into)
    _ = (applets / 'sleep').write_text(SLEEP)
    return applets


@pytest.fixture(name='bound')
def bound_fixture() -> Iterator[socket.socket]:
    """A port that refuses connections until its socket listens."""
    with socket.socket() as bound:
        bound.bind(('127.0.0.1', 0))
        yield bound


@pytest.mark.timeout(PULL_TIMEOUT + 6 * COMMAND_TIMEOUT)
@pytest.mark.asyncio
async def test_a_wait_ends_once_its_need_takes_a_connection(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, bound: socket.socket
) -> None:
    host, port = cast('tuple[str, int]', bound.getsockname())
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    (wait,) = starts_after(Database(host=host, port=port, owner_secret='unread'))
    path = path_of(wait, image_busybox.cache_directory(request.config, tmp_path_factory), tmp_path)
    shell, *arguments = cast('list[str]', wait.command)

    with bound.makefile('rb') as stdin:
        done = process_sessions.run(
            [str(path / Path(shell).name), *arguments],
            env={'PATH': str(path)},
            stdin=stdin,
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    assert done.returncode == 0, done.stderr
    assert bound.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN), 'the wait ended with the port still closed'


#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_startup`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Runs the command it is given beside a stand-in for the portal behind its
#: Gateway: a connection is taken from the start, and the discovery document
#: is answered with a 503 until the command's first `sleep`, and with a 200
#: from then on. Any other path is a 404. It ends as the command does, or with
#: 9 where the command never slept, and so took the 503 for an answer.
BESIDE_THE_PORTAL = r"""cd /tmp
cat > answer <<'EOF'
#!/bin/sh
read -r _ path _
while read -r header && [ "$header" != "$(printf '\r')" ]; do :; done
status=404
if [ "$path" = /.well-known/openid-configuration ]; then status=503; [ ! -e /tmp/up ] || status=200; fi
printf 'HTTP/1.1 %s Stand-in\r\nContent-Length: 0\r\nConnection: close\r\n\r\n' "$status"
EOF
printf '#!/bin/sh\ntouch /tmp/up\n' > sleep
chmod +x answer sleep
nc -lk -p 8080 -e /tmp/answer &
until nc -z 127.0.0.1 8080; do :; done
PATH="/tmp:$PATH" "$@" || exit
[ -e up ] || exit 9
"""


@pytest.mark.timeout(PULL_TIMEOUT + 6 * COMMAND_TIMEOUT)
@pytest.mark.asyncio
async def test_a_wait_for_the_portal_outlasts_an_error_and_ends_at_the_document() -> None:
    require_podman('the wait runs in the image it is pinned to')
    _ = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        (wait,) = starts_after(sso_portal.portal(Issuer('http://127.0.0.1:8080')))
    name = f'kluster-test-startup-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman',
                'run',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={name}',
                '--network=none',
                '--entrypoint=/bin/sh',
                pulled(image_of(wait)),
                '-c',
                BESIDE_THE_PORTAL,
                'sh',
                *cast('list[str]', wait.command),
            ],
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    assert done.returncode == 0, done.stderr


# -- the order in an apply -------------------------------------------------------

DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
SERVICE = 'kubernetes:core/v1:Service'


def deployment(name: str, *, init: list[k8s.core.v1.ContainerArgs] | None = None) -> k8s.apps.v1.Deployment:
    """A Deployment named `name`, its pod's init containers `init`."""
    labels = {'app.kubernetes.io/name': name}
    return k8s.apps.v1.Deployment(
        name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=name, namespace='application'),
        spec=k8s.apps.v1.DeploymentSpecArgs(
            selector=k8s.meta.v1.LabelSelectorArgs(match_labels=labels),
            template=k8s.core.v1.PodTemplateSpecArgs(
                metadata=k8s.meta.v1.ObjectMetaArgs(labels=labels),
                spec=k8s.core.v1.PodSpecArgs(init_containers=init, containers=[]),
            ),
        ),
    )


def store() -> Store:
    """A store whose Service carries its Deployment's name, as every one declared does."""
    return Store(
        service=k8s.core.v1.Service(
            'store',
            metadata=k8s.meta.v1.ObjectMetaArgs(name='store', namespace='application'),
            spec=k8s.core.v1.ServiceSpecArgs(ports=[k8s.core.v1.ServicePortArgs(port=6379)]),
        ),
        workload=deployment('store'),
    )


@pytest.mark.parametrize(('need', 'workload'), [(store, 'store'), (sso_portal.portal, 'portal')])
@pytest.mark.asyncio
async def test_a_pod_that_waits_is_declared_behind_the_workload_of_its_need(
    need: Callable[[], Need], workload: str
) -> None:
    """The wait is all it states, so nothing but the edge itself would show that an apply no longer rolls the need first."""
    monitor = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = deployment('dependent', init=starts_after(need()))

    behind = monitor.depends_on('dependent', DEPLOYMENT)
    assert [urn for urn in behind if urn.endswith(f'{DEPLOYMENT}::{workload}')], behind


@pytest.mark.asyncio
async def test_apps_declares_what_waits_for_the_portal_behind_the_deployment_the_portals_service_selects() -> None:
    """The program hands a client the portal's workload, which the homeserver's component takes as it comes."""
    monitor = await apps_program.declared()
    (selector,) = [
        it.inputs['spec']['selector']
        for it in monitor.of_type(SERVICE)
        if (it.inputs['metadata']['namespace'], it.inputs['metadata']['name']) == (PORTAL.namespace, PORTAL.service)
    ]
    (portal,) = [
        it.name
        for it in monitor.of_type(DEPLOYMENT)
        if selector.items() <= it.inputs['spec']['template']['metadata']['labels'].items()
    ]
    waiting = [
        it.name
        for it in monitor.of_type(DEPLOYMENT)
        for init in it.inputs['spec']['template']['spec'].get('initContainers', [])
        if init.get('command', [''])[-1].endswith('/.well-known/openid-configuration')
    ]

    assert waiting
    for name in waiting:
        behind = monitor.depends_on(name, DEPLOYMENT)
        assert [urn for urn in behind if urn.endswith(f'{DEPLOYMENT}::{portal}')], (name, behind)
