"""The sessions of one provider process: one to each device, shared by every operation on it.

A handshake costs many times what a question does, and a preview asks one
question of each resource. So the operations of a provider process share an SSH
connection, and each command of theirs is a channel of its own on it: two round
trips, one that opens the channel and one that runs the command and answers.

**A session is shared by those that name the same device, and nobody else.**
What it is kept under is every field of `ssh.Device`, the private key and the
pinned host key among them. An operation that names another key, another pin or
another address opens a session of its own, so none runs over a session opened
under other trust than it declares.

**An operation begins on a connection that is open, or on a new one, and is
never moved to another.** One that is lost under a command fails the operation
the command belongs to, and nothing is sent again: nobody knows whether a write
landed whose answer did not arrive. A device that goes away in silence is found
by `asyncssh`, which closes the connection (`ssh.KEEPALIVE_INTERVAL`).

**Everything here runs on one event loop, in a thread of its own**
(`run_sync`). A connection belongs to the loop it was opened on, while the host
of a dynamic provider serves several operations at once, on threads that have
none (framework/pulumi.md §5.3 E12). With a channel each, and one kept by each
command that timed out, they are well inside what an OpenSSH server admits on
one connection by default (`MaxSessions`). The thread is a daemon and nothing
says goodbye to the device: a process that ends closes its sockets, and an idle
session holds nothing that the device has to be told of.

The sessions are state of the module, which is where a pickle does not reach. A
provider is pickled as the name of its class (framework/pulumi.md §5.2), and no
provider holds a session.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import astuple
from typing import Any, final

import asyncssh

from kluster.providers.device_files import ssh

__all__ = (
    'Sessions',
    'run_sync',
    'shared',
)


def _over(dial: asyncio.Task[asyncssh.SSHClientConnection]) -> bool:
    """Whether a dial has failed, or the connection it came to has closed."""
    return dial.done() and (dial.exception() is not None or dial.result().is_closed())


@final
class Sessions:
    """The connections held open, one to a device. Every call is made on the one loop they belong to."""

    def __init__(self) -> None:
        # The dial of each device, which operations that ask at the same moment
        # wait for together: they share its connection, and its failure too,
        # rather than each dialing a device that is not there.
        self._dials: dict[tuple[object, ...], asyncio.Task[asyncssh.SSHClientConnection]] = {}

    @asynccontextmanager
    async def operation(self, device: ssh.Device) -> AsyncGenerator[ssh.Transport]:
        """The transport of one operation on `device`, over the connection it shares."""
        # A tuple of every field, since the class leaves its key out of its
        # own equality.
        key = astuple(device)
        dial = self._dials.get(key)
        if dial is None or _over(dial):
            dial = self._dials[key] = asyncio.create_task(ssh.connect(device))
        # Shielded, because an operation that is cancelled while it waits is
        # not the only one waiting.
        yield ssh.SshTransport(await asyncio.shield(dial))


#: The sessions of this process.
_SESSIONS = Sessions()


def shared(device: ssh.Device) -> AbstractAsyncContextManager[ssh.Transport]:
    """The transport of one operation on `device`, over this process's session to it."""
    return _SESSIONS.operation(device)


_starting = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None


def _process_loop() -> asyncio.AbstractEventLoop:
    """The loop of this process, started in its own thread the first time it is asked for."""
    global _loop
    with _starting:
        if _loop is None:
            loop = asyncio.new_event_loop()
            threading.Thread(target=loop.run_forever, name='device-sessions', daemon=True).start()
            # Kept only once it runs: a call handed a loop that nobody runs
            # would wait for good.
            _loop = loop
        return _loop


def run_sync[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Drive one coroutine to completion from a provider's synchronous method.

    It runs on this process's loop, where the sessions are, while the calling
    thread waits. A wait that is interrupted cancels the coroutine.
    """
    running = asyncio.run_coroutine_threadsafe(coroutine, _process_loop())
    try:
        return running.result()
    except BaseException:
        # No effect on a coroutine that has ended, whose own exception this is.
        _ = running.cancel()
        raise
