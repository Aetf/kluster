"""The wait ahead of a pod's containers, run under the tools of the image it runs in.

The rendered command runs here as the container runs it. For a connection, its
`/bin/sh` and its `nc` are read out of the pinned image (`image_busybox`); for
the portal's document it runs in a container of that image, whose `curl` links
libraries of the image's own. Its `sleep` is the case's own, which makes the
need ready, so a run goes from a need that is not ready to one that is with no
time passing.
"""

from __future__ import annotations

import socket
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import image_busybox
import process_sessions
import pulumi
import pytest
from k8s_base_installation import VERSIONS_CONFIG
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.apps.database import Database
from kluster.components.apps.startup import starts_after
from kluster.conventions.sso import Issuer

#: The `sleep` between two attempts: it opens the port, whose bound socket is
#: the command's standard input, and returns at once.
SLEEP = f"""#!{sys.executable}
import socket
socket.socket(fileno=0).listen()
"""


@pytest.fixture(name='path')
def path_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, tmp_path: Path) -> Path:
    """The image's applets, `sleep` replaced by `SLEEP`."""
    files = image_busybox.extracted(
        image_busybox.pinned('start-wait'), image_busybox.cache_directory(request.config, tmp_path_factory)
    )
    into = tmp_path / 'bin'
    into.mkdir()
    applets = image_busybox.applets(files, into)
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
async def test_a_wait_ends_once_its_need_takes_a_connection(path: Path, bound: socket.socket) -> None:
    host, port = cast('tuple[str, int]', bound.getsockname())
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    (wait,) = starts_after(Database(host=host, port=port, owner_secret='unread'))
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
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    (wait,) = starts_after(Issuer('http://127.0.0.1:8080'))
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
                pulled(pinned('start-wait')),
                '-c',
                BESIDE_THE_PORTAL,
                'sh',
                *cast('list[str]', wait.command),
            ],
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    assert done.returncode == 0, done.stderr
