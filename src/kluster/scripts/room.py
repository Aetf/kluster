"""The room that the heavy commands of this machine share: a pool of units of memory, each of them a lock file.

A command that takes much memory calls `take` for the units that it may come to
hold, and has them until its process ends, however it ends, since the locks are
the kernel's. The gate's two such commands do so themselves: `pytest`, a unit
for each worker (`tests/conftest.py`), and `typecheck`. A run of one process
takes none. Why there is a pool is docs/framework/testing.md §1.

One command at a time collects its units, under the lock `room.queue`, and
starts once they are free and the kernel calls as much memory available as all
the units that are taken stand for, its own and the others'. That counts twice
what the others have taken already, which is gone from the kernel's figure. How
much that is, no lock says, and a command that has just started has taken
nothing: were it left out, commands that start together would each be shown the
same memory. A wait that is too long costs time, and a machine out of memory
takes down everything on it.

The command that collects keeps the queue's lock until it starts, and Linux
hands a lock on in the order in which it was asked for, so nobody is passed.
`flock(2)` promises no such order: where it does not hold, a command loses its
turn, and the room is as safe as before. What the order costs is idle room: a
small command waits behind a large one even where there are units for it, and
all wait behind a first in line that is stopped, until it is continued.

A command alone on the machine starts at once, whatever memory there is: no
other command's end would give it more. Where that is less than it needs, the
kernel swaps, and what holds then is what holds for any other program.
"""

from __future__ import annotations

import fcntl
import os
import re
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from kluster.scripts.dispatch import products

#: What a unit stands for, in GiB: what one process that runs the suite's cases
#: may come to hold, with the programs and the containers its case started.
UNIT_GIB = 1.75

#: Set by a command for what it starts, which runs in that command's room and takes none of its own.
HELD = 'KLUSTER_ROOM_HELD'

#: The layer for a `gate-run`, that of an older checkout or a script of the workstation's. It shares one or both of
#: these locks for as long as its command runs, and counts a command here as a heavy one while that holds one.
GATE_RUN = ('gate.lock.heavy.1', 'gate.lock.heavy.2')
#: What it sets for its command, which runs in the room that `gate-run` has made for it. One that took room here as
#: well would never find itself alone, and where memory is short would wait for its own end, first in line. The layer
#: is these two names and what reads them, here and in `tests/test_room.py`. It goes once no `gate-run` is left.
GATE_RUN_HELD = 'GATE_RUN_HELD'

#: Seconds between two looks at what is free, and between two lines that say what the wait is for.
PAUSE = 5
SAY_AGAIN = 300


def take(units: int) -> list[int]:
    """Wait for `units` of the room and return the descriptors that hold them.

    One that asks for more than there are waits until it is alone, and has all.
    They are not passed on to what the command starts, and closing them gives the units back early.
    """
    if HELD in os.environ or GATE_RUN_HELD in os.environ:
        return []
    directory = lock_directory()
    pool = pool_size()
    with _saying(f'{units} units of {UNIT_GIB} GiB, of the {pool} in {directory}'):
        queue = _opened(directory / 'room.queue')
        fcntl.flock(queue, fcntl.LOCK_EX)
        room = [_opened(directory / f'room.unit.{number}') for number in range(pool)]
        older = [_opened(directory / name) for name in GATE_RUN]
        while True:
            free = [file for file in room if _locked(file)]
            free_older = [file for file in older if _locked(file)]
            alone = free + free_older == room + older
            taken = len(room) - len(free)
            if alone or (len(free) >= units and available_gib() >= (taken + units) * UNIT_GIB):
                break
            for file in free + free_older:
                fcntl.flock(file, fcntl.LOCK_UN)
            time.sleep(PAUSE)
        kept = free[:units] + free_older[:1]
        for file in {queue, *room, *older} - set(kept):
            os.close(file)
        return kept


def pool_size() -> int:
    """The units there are: a quarter of the machine's memory, and one at least."""
    memory = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') / 2**30
    return max(1, int(memory / 4 / UNIT_GIB))


def available_gib() -> float:
    """What the kernel calls available, and nothing where it does not say, so that one command runs at a time."""
    try:
        said = re.search(r'^MemAvailable:\s+(\d+) kB$', Path('/proc/meminfo').read_text(), re.M)
    except FileNotFoundError:  # no Linux
        return 0
    return int(said[1]) / 2**20 if said else 0


def lock_directory() -> Path:
    """Where the locks are: beside the dispatches' directories, or in the user's home on a machine without those.

    The home directory rather than `/tmp`, which a session may have to itself,
    and its plain path rather than `XDG_CACHE_HOME`, which a session may set.
    """
    shared = products.ROOT.parent
    if shared.is_dir():
        return shared
    own = Path.home() / '.cache' / 'kluster'
    own.mkdir(parents=True, exist_ok=True)
    return own


def _opened(path: Path) -> int:
    """The lock file at `path`, open to be read, which is all that a lock needs."""
    return os.open(path, os.O_RDONLY | os.O_CREAT, 0o666)


def _locked(file: int) -> bool:
    """Whether this process now has the lock of the open `file`, which it does not wait for."""
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextmanager
def _saying(what: str) -> Generator[None]:
    """Say on standard error that this process waits for `what`, after a second and then every `SAY_AGAIN`, and its end.

    So one that is killed while it waits has said so last. It says it from a
    thread, since the wait for the queue is the kernel's.
    """
    came = time.monotonic()
    done = threading.Event()

    def say() -> None:
        pause = 1
        while not done.wait(pause):
            pause = SAY_AGAIN
            _print(
                f'has waited {time.monotonic() - came:.0f} s for {what}, and for the memory of all that are taken: '
                f'{available_gib():.1f} GiB is available. Commands start in the order they came. `fuser -v` on '
                'room.unit.* there names what runs and the first in line, and on room.queue all that wait'
            )
        if pause == SAY_AGAIN:
            _print(f'the wait is over after {time.monotonic() - came:.0f} s')

    thread = threading.Thread(target=say, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def _print(line: str) -> None:
    print(f'room: {line}', file=sys.stderr, flush=True)
