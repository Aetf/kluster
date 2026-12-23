"""The wait ahead of a pod's containers, run under the shell and the `nc` of the image it runs in.

The rendered command runs here as the container runs it, its `/bin/sh` and its
`nc` read out of the pinned image (`image_busybox`). Its `sleep` is the case's
own, which opens the port the wait dials, so a run goes from a closed port to
an open one with no time passing.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import image_busybox
import process_sessions
import pulumi
import pytest
from k8s_base_installation import VERSIONS_CONFIG
from pinned_image import COMMAND_TIMEOUT, PULL_TIMEOUT

from kluster.components.apps.database import Database
from kluster.components.apps.startup import starts_after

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
