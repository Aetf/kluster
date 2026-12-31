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

**An operation begins on a session that is there, or on a new one.** One that
has closed is replaced. One whose device went away in silence, with a power cut
or an address that moved, still looks open, and a command sent on it is
answered by nothing. So a session whose last answer is older than `QUIET` is
asked whether it answers, within `ANSWER_TIMEOUT`, and is replaced where it
does not. Nothing of the operation has been sent by then.

**An operation that has begun is never moved to another session.** A session
lost under a command fails the operation the command belongs to, and nothing is
sent again: nobody knows whether a write landed whose answer did not arrive.

**A command that ends without an answer retires its session**, whether it was
lost, timed out or was cancelled, since what became of it on the device is not
known. No operation begins on a retired session, and those already on it go on
as if nothing had happened. Nothing closes it: it ends with the process, which
lives for one phase of a run. So the connections a process holds to a device
are the one it uses, one for each command that ended without an answer, whose
operation has failed, and one for each silence that `QUIET` found.

**Everything here runs on one event loop, in a thread of its own** (`run_sync`).
A connection belongs to the loop it was opened on, while the host of a dynamic
provider serves several operations at once, on threads that have none
(framework/pulumi.md §5.3 E12). With a channel each, they are well inside what
an OpenSSH server admits on one connection by default (`MaxSessions`). The
thread is a daemon and nothing says goodbye to the device: a process that ends
closes its sockets, and an idle session holds nothing that the device has to be
told of.

The sessions are state of the module, which is where a pickle does not reach. A
provider is pickled as the name of its class (framework/pulumi.md §5.2), and no
provider holds a session.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import astuple
from typing import Any, final

import asyncssh

from kluster.providers.device_files import ssh

__all__ = (
    'ANSWER_TIMEOUT',
    'QUIET',
    'Sessions',
    'run_sync',
    'shared',
)

#: How long after its last answer a session is used without being asked whether
#: it still answers, in seconds. Longer than the pause between two operations of
#: a preview, which then pays for its own questions alone. A device that goes
#: silent within it is not found out: the next operation then waits out the
#: bound of its command (`ssh.DEFAULT_TIMEOUT`) and fails.
QUIET = 5.0

#: How long a quiet session has to answer in, in seconds. A device too busy to
#: answer in that time is dialed again, which costs a handshake and loses
#: nothing.
ANSWER_TIMEOUT = 10.0


@final
class _Session:
    """One connection, and whether another operation may begin on it.

    It is the `ssh.Runner` that the transport of every operation on it runs
    its commands through, which is how it learns of each answer.
    """

    def __init__(self, connection: asyncssh.SSHClientConnection, now: Callable[[], float]) -> None:
        self._connection: asyncssh.SSHClientConnection = connection
        self._now: Callable[[], float] = now
        self._answered: float = now()
        self._retired: bool = False

    @property
    def usable(self) -> bool:
        """Whether an operation may begin here, as far as this end can tell."""
        return not self._retired and not self._connection.is_closed()

    @property
    def quiet(self) -> bool:
        return self._now() - self._answered > QUIET

    def transport(self, timeout: float = ssh.DEFAULT_TIMEOUT) -> ssh.Transport:
        return ssh.SshTransport(self, timeout=timeout)

    async def answers(self) -> bool:
        """Ask the device whether it still answers here, and say whether an operation may begin here after that.

        Which the answer alone does not settle: a command of another operation
        may have retired the session in the meantime.
        """
        with suppress(OSError, asyncssh.Error):
            _ = await self.transport(ANSWER_TIMEOUT).run('true')
        return self.usable

    async def run(
        self,
        command: str,
        *,
        input: bytes,  # noqa: A002 -- asyncssh's parameter name
        encoding: None,
        check: bool,
        timeout: float,
    ) -> asyncssh.SSHCompletedProcess:
        """`asyncssh`'s own `run`, with the opening of the channel bounded as the command is.

        `asyncssh` bounds the command alone, which is enough where the
        handshake has only just ended. A session shared for as long as the
        process lives can have lost its device by the time a channel is asked
        for.
        """
        try:
            try:
                async with asyncio.timeout(timeout):
                    process = await self._connection.create_process(command, input=input, encoding=encoding)
            except TimeoutError:
                raise TimeoutError(f'the device opened no channel for a command within {timeout:g} s') from None
            completed = await process.wait(check, timeout)
        except BaseException:
            self._retired = True
            raise
        self._answered = self._now()
        return completed


def _opened(opening: asyncio.Task[_Session]) -> _Session | None:
    """The session an opening that has ended came to, if it came to one."""
    return None if opening.cancelled() or opening.exception() is not None else opening.result()


@final
class Sessions:
    """The sessions held open, one to a device. Every call is made on the one loop they belong to."""

    def __init__(self, *, now: Callable[[], float] = time.monotonic) -> None:
        self._now: Callable[[], float] = now
        # The opening of each device's session, which operations that ask at
        # the same moment wait for together: they share its session, and its
        # failure too, rather than each dialing a device that is not there.
        self._openings: dict[tuple[object, ...], asyncio.Task[_Session]] = {}

    @asynccontextmanager
    async def operation(self, device: ssh.Device) -> AsyncGenerator[ssh.Transport]:
        """The transport of one operation on `device`, over the session it shares."""
        yield (await self._session(device)).transport()

    async def _session(self, device: ssh.Device) -> _Session:
        # A tuple of every field, since the class leaves its key out of its
        # own equality.
        key = astuple(device)
        opening = self._openings.get(key)
        if opening is None or (opening.done() and not self._at_hand(opening)):
            held = None if opening is None else _opened(opening)
            opening = asyncio.create_task(self._ready(device, held))
            self._openings[key] = opening
        # Shielded, because an operation that is cancelled while it waits is
        # not the only one waiting.
        return await asyncio.shield(opening)

    @staticmethod
    def _at_hand(opening: asyncio.Task[_Session]) -> bool:
        session = _opened(opening)
        return session is not None and session.usable and not session.quiet

    async def _ready(self, device: ssh.Device, held: _Session | None) -> _Session:
        """The session `held`, where it is there and answers, or a new one."""
        if held is not None and held.usable and await held.answers():
            return held
        return _Session(await ssh.connect(device), self._now)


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
