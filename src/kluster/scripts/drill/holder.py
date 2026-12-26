"""The process that holds what a rebuild opened with the kit, in its memory alone, while the drill's own processes come and go.

`kept.Holder` starts it, as
`python -I -m kluster.scripts.drill.holder <directory> <seconds>`, with the
value on its standard input. It hands the value to whoever connects to the
socket `SOCKET` in the run's directory, which only the operator's user and
root can, the socket's mode being `0600`. It writes the value to no file, and
it cannot open the kit.

**It outlives the drill that started it, and not the run.** It is in a session
of its own, which has no terminal and whose leader has gone, so neither a ^C,
nor a terminal that closes, nor the drill's exit reaches it. It ends when it is
told to, after `<seconds>`, and once its socket is gone from the run's
directory, which deleting the run's record does.

The module imports the standard library alone, so that what stays running for
hours is small.
"""

from __future__ import annotations

import ctypes
import os
import select
import socket
import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path

#: The socket's name in the run's directory.
SOCKET = 'holder.sock'
#: How often it looks whether its time is over or its socket gone.
LOOK_SECONDS = 5.0
#: How long one exchange over the socket may take.
EXCHANGE_SECONDS = 5.0

_PR_SET_DUMPABLE = 4


def address(directory: int) -> str:
    """The socket in the directory open as `directory`, by a path that fits a socket's address however deep the checkout is."""
    return f'/proc/self/fd/{directory}/{SOCKET}'


def _is(path: str, inode: int) -> bool:
    """Whether `path` is still the socket that has `inode`."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISSOCK(found.st_mode) and found.st_ino == inode


def _since_boot() -> float:
    """Seconds on a clock that runs on while the host is suspended."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def next_connection(server: socket.socket, seconds: float) -> socket.socket | None:
    """The next connection to `server`, None where none comes within `seconds`; at zero it looks once."""
    ready, _, _ = select.select([server], [], [], seconds)
    if not ready:
        return None
    asked, _ = server.accept()
    return asked


def serve(
    value: bytes,
    server: socket.socket,
    path: str,
    inode: int,
    seconds: float,
    *,
    now: Callable[[], float] = _since_boot,
    connection: Callable[[socket.socket, float], socket.socket | None] = next_connection,
) -> None:
    """Hand `value` to each that connects to `server`, until `seconds` have passed on `now` or `path` is no longer the socket that has `inode`.

    `connection` waits for the next one, for as many seconds as it is given at most.
    """
    ends = now() + seconds
    while (left := ends - now()) > 0 and _is(path, inode):
        if (asked := connection(server, min(left, LOOK_SECONDS))) is None:
            continue
        with asked:
            asked.settimeout(EXCHANGE_SECONDS)
            try:
                asked.sendall(value)
            except OSError:
                # Whoever asked is gone, or reads nothing; the next one is answered.
                continue
    if _is(path, inode):
        os.unlink(path)


def hold(value: bytes, directory: int, seconds: float) -> None:
    """Hand `value` to each that connects, for `seconds` at most; says its pid on standard output once it answers."""
    path = address(directory)
    with socket.socket(socket.AF_UNIX) as server:
        # The mode is on the socket from its first moment.
        _ = os.umask(0o177)
        Path(path).unlink(missing_ok=True)
        server.bind(path)
        inode = os.lstat(path).st_ino
        server.listen()
        print(os.getpid(), flush=True)
        # The drill reads that line to its end, and holds a terminal this process must not.
        null = os.open(os.devnull, os.O_RDWR)
        for stream in (0, 1, 2):
            _ = os.dup2(null, stream)
        serve(value, server, path, inode, seconds)


def main() -> None:
    # A crash leaves no image of the memory on a disk.
    _ = ctypes.CDLL(None).prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0)
    value = sys.stdin.buffer.read()
    # The drill waits for the process it started, and this one is not its child.
    if os.fork():
        os._exit(0)
    hold(value, os.open(sys.argv[1], os.O_PATH | os.O_DIRECTORY), float(sys.argv[2]))


if __name__ == '__main__':
    main()
