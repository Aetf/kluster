"""`gate-run`: a heavy command, kept from running on top of the others of this machine.

    mise x uv -- uv run gate-run <command> …

A command is heavy because it is run through here: what the gate runs so, and
why, is docs/framework/testing.md §1. A machine has two places for heavy
commands, each a lock file (`PLACES`) in one directory that the checkouts of
the machine share (`lock_directory`). A command alone on the machine starts
at once, whatever state the machine is in. Beside another one it starts only
while a place is free and the machine has room for both (`Host.lacks`). So a
machine too small for two, or one whose memory cannot be read, runs them one
after another, and what a command waits on is always another command's end. A
`gate-run` under such a command shares its place (`HELD`), since one that
waited for a place of its own would wait on its own end.

Once it has a place, this process becomes the command, which keeps the lock's
descriptor. The exit status is therefore the command's, a signal reaches the
command, and the kernel gives the place back when the command ends, however it
ends.
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import os
import re
import shlex
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from kluster.scripts.dispatch import products

log = logging.getLogger(__name__)

#: The lock file of each place. Checkouts of different ages lock these names,
#: and so does the workstation's own script, so a rename parts them.
PLACES = ('gate.lock.heavy.1', 'gate.lock.heavy.2')

#: Set for the command, to the directory it holds a place in, where a `gate-run` under it reads it.
HELD = 'GATE_RUN_HELD'

#: What a heavy command may come to hold, in GiB: the type check, which holds
#: the most, as it nears its heap's limit (`kluster.scripts.typecheck`).
HEAVY_GIB = 11

#: Seconds between two tries for a place, and the tries from one line that
#: says what the wait is for to the next, ten minutes.
PAUSE = 5
TRIES_PER_LINE = 120


class Host(NamedTuple):
    """What the machine has left."""

    #: Bytes a process could get without swapping; None where the system does not say.
    available: int | None
    #: The one-minute load average, and the cores it is spread over.
    load: float
    cores: int

    def lacks(self) -> str:
        """What the machine lacks for two heavy commands at once; empty where it has room.

        The room asked for is two commands' whole, since the one that runs
        may have taken none of its own yet.
        """
        if self.available is None:
            return 'this system does not say how much memory is available'
        if self.available < 2 * HEAVY_GIB * 2**30:
            return f'{self.available / 2**30:.0f} GiB of memory is available, and two may take {2 * HEAVY_GIB}'
        if self.load > self.cores:
            return f'the load is {self.load:.0f} on {self.cores} cores'
        return ''


def _arc_above_floor(proc: Path) -> int:
    """The bytes ZFS's cache, the ARC, gives back when memory runs short; none on a machine without ZFS."""
    try:
        arcstats = (proc / 'spl/kstat/zfs/arcstats').read_text()
    except FileNotFoundError:
        return 0
    size, floor = (int(re.findall(rf'^{name}\s+\d+\s+(\d+)$', arcstats, re.M)[0]) for name in ('size', 'c_min'))
    return max(0, size - floor)


def read_host(proc: Path = Path('/proc')) -> Host:
    """The machine's state now, with what the ARC gives back, which the kernel's `MemAvailable` leaves out."""
    load = os.getloadavg()[0]
    cores = os.cpu_count() or 1
    try:
        meminfo = (proc / 'meminfo').read_text()
    except FileNotFoundError:  # no Linux
        return Host(None, load, cores)
    said = re.search(r'^MemAvailable:\s+(\d+) kB$', meminfo, re.M)
    return Host(int(said[1]) * 1024 + _arc_above_floor(proc) if said else None, load, cores)


def lock_directory() -> Path:
    """Where the lock files are: beside the dispatches' directories, or in the user's home on a machine without those.

    In the home, the places are shared by the checkouts of that user alone.
    The home directory rather than `/tmp`, which a session may have to itself,
    and its plain path rather than `XDG_CACHE_HOME`, which a session may set.
    """
    shared = products.ROOT.parent
    if shared.is_dir():
        return shared
    own = Path.home() / '.cache' / 'kluster'
    own.mkdir(parents=True, exist_ok=True)
    return own


def _locked(place: int) -> bool:
    """Whether this process now holds the lock of the file open at `place`, which it does not wait for."""
    try:
        fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def take(directory: Path, read: Callable[[], Host] = read_host) -> int:
    """Wait for a place in `directory`, and return the descriptor that holds its lock."""
    # Opened to read, all a lock needs, so that one who may only read the directory shares its places.
    places = [os.open(directory / name, os.O_RDONLY | os.O_CREAT, 0o666) for name in PLACES]
    tries = 0
    while True:
        lacks = read().lacks()
        free = [place for place in places if _locked(place)]
        if len(free) == len(places) or (free and not lacks):
            for place in free[1:]:
                fcntl.flock(place, fcntl.LOCK_UN)
            if lacks:
                log.info('no other heavy command runs, so this one starts, although %s', lacks)
            return free[0]
        # A free place is not kept through the wait: two that wait would keep each other from being alone.
        for place in free:
            fcntl.flock(place, fcntl.LOCK_UN)
        if tries % TRIES_PER_LINE == 0:
            log.info(
                'waiting for another heavy command to end, which takes some ten minutes for a whole suite: %s; '
                '`fuser -v %s/gate.lock.heavy.*` names what runs, and what waits as gate-run',
                f'one runs, and there is no room for a second beside it ({lacks})' if free else 'every place is taken',
                directory,
            )
        tries += 1
        time.sleep(PAUSE)


def run(directory: Path, command: list[str]) -> int:
    """Become `command` once a place in `directory` is held for it; return only where there is no such command to run."""
    if os.environ.get(HELD) != str(directory):
        os.set_inheritable(take(directory), True)
        os.environ[HELD] = str(directory)
    log.info('running %s', shlex.join(command))
    # Python ignores this signal, and what is ignored stays so in the command.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        os.execvp(command[0], command)
    except OSError as refused:
        log.error('%s cannot be run: %s', command[0], refused.strerror)
        return 127


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='gate-run: %(message)s')
    parser = argparse.ArgumentParser(
        prog='gate-run',
        description='Run a heavy command, waiting while another one runs on this machine and there is no room for both.',
    )
    _ = parser.add_argument('command', nargs=argparse.REMAINDER, help='the command, and its arguments')
    command: list[str] = parser.parse_args(argv).command
    if not command:
        parser.error('name a command to run')
    return run(lock_directory(), command)


if __name__ == '__main__':
    sys.exit(main())
