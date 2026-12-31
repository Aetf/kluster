"""`gate-run`: a heavy command, started once the machine has room for it beside the others that run.

    mise x uv -- uv run gate-run <command> …

What the gate runs so, and why, is docs/framework/testing.md §1. A command has
a need, the memory and the cores that it may come to take, read off its command
line (`need_of`). It starts once what the machine has left covers that need
and all that the running commands may still take (`lacks`), so of two that
start in the same second the later one counts what the first has not taken yet,
and none starts while the machine stalls (`STALL`).
A command that waits and has room is kept that room until it starts, and one
that there is no room for is passed, until it has waited `PATIENCE`. A command alone on the machine starts
whatever state the machine is in, so a machine too small for two, or one whose
memory cannot be read, runs them one after another.

The commands of the machine, those that run and those that wait, are the files
of one directory that its checkouts share (`Ticket`). Each file is locked by
its command, and a file without a lock is of a command that is gone.

Once it may start, this process becomes the command, which keeps the locks'
descriptors. The exit status is therefore the command's, a signal reaches the
command, and the kernel gives the locks back when the command ends, however it
ends. A `gate-run` under such a command runs in its parent's room (`HELD`),
since one that waited for room of its own would wait on its own end.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import re
import shlex
import signal
import sys
import tempfile
import time
import tomllib
from collections.abc import Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from kluster.scripts.dispatch import products

log = logging.getLogger(__name__)

#: Set for the command, to the directory it runs by, where a `gate-run` under it reads it.
HELD = 'GATE_RUN_HELD'

#: What a heavy command may come to hold, in GiB: the type check, which holds
#: the most, as it nears its heap's limit (`kluster.scripts.typecheck`).
HEAVY_GIB = 11

#: What one process that runs the suite's cases may come to hold, in GiB, with the
#: programs and the containers its case started: a whole suite peaks near 1.5 for
#: each of its workers, and a module that runs a control plane in containers near 1.2.
WORKER_GIB = 1.75

#: What is left to the rest of the machine, in GiB, whatever runs: the page
#: cache its services read through, and what they grow by while a command runs.
SPARE_GIB = 4

#: The share of the last ten seconds, in percent, in which something waited for
#: cores or for memory, past which the machine stalls whatever it has left: the
#: kernel's `some` in `/proc/pressure`, a mean over the cores in use.
#:
#: -   A process waits for a core only where another has it. Many short ones do
#:     so for a quarter of the time while half the cores idle, and past a third
#:     hardly a core idles.
#: -   A process waits for memory only while the kernel takes some back first,
#:     for the machine or at a limit of the process's own, which is next to
#:     never on a machine that has enough.
#:
#: The disks are not asked, nor is the load average, which counts them: a process
#: that reads a slow disk waits for it all the time, and takes nothing that a
#: command here needs.
STALL = {'cores': 40, 'memory': 20}

#: The seconds after which no newer command starts ahead of one that waits, about what a whole suite takes.
PATIENCE = 600

#: The seconds without a try after which a command that waits is passed over until it tries again, as when it is stopped.
LAPSE = 60

#: Seconds between two tries to start, and from one line that says what the wait is for to the next.
PAUSE = 5
SAY_AGAIN = 600


class Need(NamedTuple):
    """What a command may come to take: memory, in GiB, and cores."""

    gib: float
    cores: int


#: The need of the type check, and of every command that is not known to need less.
HEAVY = Need(HEAVY_GIB, 4)

#: A word that may stand ahead of `pytest` in a command that runs nothing else, and says nothing of its workers.
_LAUNCHER = re.compile(r'timeout|mise|x|exec|uv|run|python[\d.]*|-.*|\d+[smh]?')


def need_of(command: Sequence[str]) -> Need:
    """The need of `command`: a run of `pytest` by its workers, and any other command heavy."""
    for at, word in enumerate(command):
        if Path(word).name in ('pytest', 'py.test'):
            processes = max(1, _workers(command[at + 1 :]))
            return Need(processes * WORKER_GIB, processes)
        if not _LAUNCHER.fullmatch(Path(word).name):
            break
    return HEAVY


def _workers(arguments: Sequence[str]) -> int:
    """The workers `pytest` starts under `arguments`, by the last word on it of the places it reads options from."""
    project = Path(__file__).resolve().parents[3] / 'pyproject.toml'
    configured: str = tomllib.loads(project.read_text())['tool']['pytest']['ini_options']['addopts']
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    _ = parser.add_argument('-n', '--numprocesses', default='0')
    words = [*shlex.split(configured), *shlex.split(os.environ.get('PYTEST_ADDOPTS', '')), *arguments]
    said: str = parser.parse_known_args(words)[0].numprocesses
    # What is no number is `auto` or `logical`, a worker for each core.
    return int(said) if said.isdecimal() else os.cpu_count() or 1


class Command(NamedTuple):
    """A command that runs or waits, as its file says it.

    Checkouts of different ages read each other's files, so a field keeps its
    name and its meaning, and one that is added has a default.
    """

    who: str
    #: 0 where it is not known.
    pid: int
    gib: float
    cores: int
    #: When it came, and when it last tried to start, in seconds since the epoch.
    came: float
    tried: float
    #: Whether it has started.
    runs: bool = False


class Host(NamedTuple):
    """What the machine has left."""

    #: GiB a process could get without swapping; None where the system does not say.
    available: float | None
    cores: int
    #: The percent of the last ten seconds in which something waited for each of these.
    stalled: Mapping[str, float]
    #: GiB that the running commands hold, by process id.
    held: Mapping[int, float]


class Machine(Protocol):
    """The machine as this program sees it, and its clock."""

    def read(self, pids: Collection[int]) -> Host:
        """The machine's state now, with what the commands of `pids` hold."""
        ...

    def now(self) -> float: ...

    def pause(self) -> None: ...


class ThisMachine:
    """The machine this runs on, read from `/proc`."""

    def __init__(self, proc: Path = Path('/proc')) -> None:
        self._proc = proc

    def read(self, pids: Collection[int]) -> Host:
        available = re.search(r'^MemAvailable:\s+(\d+) kB$', self._text('meminfo'), re.M)
        return Host(
            available=int(available[1]) / 2**20 + self._arc_above_floor() / 2**30 if available else None,
            cores=os.cpu_count() or 1,
            stalled={
                what: float(some)
                for what, file in (('cores', 'cpu'), ('memory', 'memory'))
                for some in re.findall(r'^some avg10=([\d.]+)', self._text(f'pressure/{file}'), re.M)
            },
            held=self._held(pids),
        )

    def now(self) -> float:
        return time.time()

    def pause(self) -> None:
        time.sleep(PAUSE)

    def _text(self, name: str) -> str:
        """The file `name` of `/proc`; empty where the system has none, or its process has ended."""
        try:
            return (self._proc / name).read_text()
        except (FileNotFoundError, ProcessLookupError):
            return ''

    def _arc_above_floor(self) -> int:
        """The bytes ZFS's cache, the ARC, gives back when memory runs short, which `MemAvailable` leaves out."""
        arcstats = self._text('spl/kstat/zfs/arcstats')
        if not arcstats:
            return 0
        size, floor = (int(re.findall(rf'^{name}\s+\d+\s+(\d+)$', arcstats, re.M)[0]) for name in ('size', 'c_min'))
        return max(0, size - floor)

    def _held(self, pids: Collection[int]) -> dict[int, float]:
        """The GiB of memory of its own that the tree of processes under each of `pids` holds.

        It is read from `status`, which any process may read of any other. A
        container is in no such tree, so what a command's containers hold is
        counted as still to be taken as well.
        """
        children: dict[int, list[int]] = {}
        own: dict[int, int] = {}
        for directory in self._proc.glob('[0-9]*'):
            status = self._text(f'{directory.name}/status')
            parent = re.search(r'^PPid:\s+(\d+)$', status, re.M)
            anonymous = re.search(r'^RssAnon:\s+(\d+) kB$', status, re.M)
            if parent and anonymous:
                pid = int(directory.name)
                children.setdefault(int(parent[1]), []).append(pid)
                own[pid] = int(anonymous[1])

        def tree(pid: int) -> int:
            return own.get(pid, 0) + sum(tree(child) for child in children.get(pid, []))

        return {pid: tree(pid) / 2**20 for pid in pids}


def lacks(need: Need, host: Host, running: Sequence[Command]) -> str:
    """What the machine lacks for `need` beside the `running` commands; empty where it has room."""
    if not running:
        return ''
    if host.available is None:
        return 'the end of what runs, since this system does not say how much memory is available'
    for what, share in host.stalled.items():
        if share > STALL[what]:
            return f'{what}, for which something waited in {share:.0f}% of the last ten seconds'
    untaken = sum(max(0, command.gib - host.held.get(command.pid, 0)) for command in running)
    if host.available - untaken - SPARE_GIB < need.gib:
        return (
            f'memory: it may take {need.gib:g} GiB, and of the {host.available:.0f} available '
            f'what runs may still take {untaken:.0f}, and {SPARE_GIB} stay free'
        )
    taken = sum(command.cores for command in running)
    if taken + need.cores > host.cores:
        return f'cores: it may take {need.cores}, and what runs {taken} of the {host.cores}'
    return ''


#: How the name of each command's file begins (`Ticket`). Checkouts of different ages read these.
FILES = 'gate.command.'


class Ticket:
    """One command's file among those of the machine's commands, under the lock that says the command lives.

    The files are read and written under one lock (`_alone`), held for an
    instant. So a decision to start is written before the next one is made, and
    a file without a lock is never one whose command has yet to take it.
    """

    #: The descriptors whose locks the command holds: its file's, and those `Places.keep` adds as it starts.
    locks: list[int]

    def __init__(self, directory: Path, who: str, need: Need, machine: Machine) -> None:
        self._directory = directory
        self._machine = machine
        self._places = Places(directory)
        with self._alone():
            lock, file = tempfile.mkstemp(dir=directory, prefix=FILES)
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Another user of the machine reads it as well.
            os.fchmod(lock, 0o644)
            self.locks = [lock]
            self._file = Path(file)
            now = machine.now()
            self._write(Command(who, os.getpid(), need.gib, need.cores, came=now, tried=now))

    def start(self) -> str:
        """Start the command if it may, its locks then kept across an `exec`; otherwise say what it waits for."""
        with self._alone():
            commands = self._commands()
            own = commands[self._file] = commands[self._file]._replace(tried=self._machine.now())
            running = [command for command in commands.values() if command.runs]
            running += self._places.look()
            waits = self._waits_for(commands, running)
            if waits:
                self._write(own)
                self._places.give_back()
                return waits
            self._write(own._replace(runs=True))
            self.locks += self._places.keep(own.gib + sum(command.gib for command in running))
            for lock in self.locks:
                os.set_inheritable(lock, True)
            return ''

    def _waits_for(self, commands: Mapping[Path, Command], running: Sequence[Command]) -> str:
        """What keeps this command from being the next to start; empty where nothing does."""
        host = self._machine.read({command.pid for command in running if command.pid})
        now = commands[self._file].tried
        lacking = ''
        for file in sorted(commands, key=lambda file: (commands[file].came, file)):
            command = commands[file]
            if command.runs or now - command.tried > LAPSE:
                continue
            lacking = lacks(Need(command.gib, command.cores), host, running)
            if file == self._file:
                break
            if not lacking:
                # It starts at its next try, and what it may take is kept for it until then.
                running = [*running, command]
            elif now - command.came > PATIENCE:
                lacking = f'one that came first, {command.who}, which waits for {lacking}'
                break
        return (
            f'{lacking}. What runs or starts next: {"; ".join(command.who for command in running)}' if lacking else ''
        )

    @contextmanager
    def _alone(self) -> Generator[None]:
        lock = _lock_file(self._directory / 'gate.lock.commands')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        finally:
            os.close(lock)

    def _write(self, command: Command) -> None:
        os.ftruncate(self.locks[0], 0)
        _ = os.pwrite(self.locks[0], json.dumps(command._asdict()).encode(), 0)

    def _commands(self) -> dict[Path, Command]:
        """The commands that live, by their files; the file of one that is gone is removed."""
        found: dict[Path, Command] = {}
        for file in list(self._directory.glob(f'{FILES}*')):
            with file.open() as opened:
                if _shared(opened.fileno()):
                    file.unlink()
                else:
                    said: dict[str, Any] = json.load(opened)
                    found[file] = Command(**{name: said[name] for name in Command._fields if name in said})
        return found


#: The lock file of each place (`Places`). Checkouts of different ages lock
#: these names, and so does the workstation's own script, so a rename parts them.
PLACES = ('gate.lock.heavy.1', 'gate.lock.heavy.2')


class Places:
    """The layer for programs that know no `Ticket`, older checkouts and a workstation's script, and have two places.

    Such an elder takes a place, the exclusive lock of a file of `PLACES`, for
    whatever command it runs. It starts at once where both are free, and
    beside a taken one only where `HEAVY_GIB` is available twice over. So:

    -   A place that an elder holds counts here as a heavy command. An elder
        that follows it into the place finds room, which is what the first
        gave back and what was kept for it here.
    -   A command here shares the lock of a free place as long as it runs, so
        that no elder takes the machine to be idle. Where those that run may
        take more than one heavy command does, it shares each free place, and
        no elder starts until it ends. An elder can therefore wait for as
        long as commands here fill the machine.

    The layer is this class, `PLACES`, `_locker`, each use of `Ticket._places`,
    and the cases of `tests/test_gate_run.py` that name an elder. It goes once no
    checkout on any machine is of an age without `Ticket`, and no script of
    the workstation's locks `PLACES`.
    """

    def __init__(self, directory: Path) -> None:
        self._files = {name: _lock_file(directory / name) for name in PLACES}
        self._free: list[int] = []

    def look(self) -> list[Command]:
        """The elders that hold a place; each free place is shared until `keep` or `give_back`, so that none follows."""
        self._free = [file for file in self._files.values() if _shared(file)]
        return [
            Command(
                f'a command of an older checkout, which `fuser -v` on {name} names',
                _locker(file),
                *HEAVY,
                came=0,
                tried=0,
            )
            for name, file in self._files.items()
            if file not in self._free
        ]

    def give_back(self) -> None:
        """Give each free place back that `keep` does not keep."""
        for file in self._free:
            fcntl.flock(file, fcntl.LOCK_UN)

    def keep(self, together: float) -> list[int]:
        """The descriptors of the places to share while the command runs, where all that run may take `together` GiB."""
        count = 1 if together <= HEAVY_GIB else len(self._free)
        kept, self._free = self._free[:count], self._free[count:]
        self.give_back()
        return kept


def _locker(file: int) -> int:
    """The process that took the exclusive lock of the open `file`; 0 where the kernel does not say.

    By it, an elder's memory is counted once. Counted whole beside what they
    hold, two suites of elders leave no room for a type check on a machine
    that has it, for as long as elders follow each other into the places.
    """
    try:
        locks = Path('/proc/locks').read_text()
    except FileNotFoundError:  # no Linux
        return 0
    of = os.fstat(file)
    name = f'{os.major(of.st_dev):02x}:{os.minor(of.st_dev):02x}:{of.st_ino}'
    said = re.search(rf'^\d+: FLOCK +ADVISORY +WRITE +(\d+) {name} ', locks, re.M)
    return int(said[1]) if said else 0


def _lock_file(path: Path) -> int:
    """The lock file at `path`, open to be read, which is all a lock needs and what another user may do."""
    return os.open(path, os.O_RDONLY | os.O_CREAT, 0o666)


def _shared(file: int) -> bool:
    """Whether this process now shares the lock of the open `file`, which it does not wait for."""
    try:
        fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def lock_directory() -> Path:
    """Where the commands are: beside the dispatches' directories, or in the user's home on a machine without those.

    The users who may write the directory share its commands. In the home, they
    are those of the checkouts of that user alone.
    The home directory rather than `/tmp`, which a session may have to itself,
    and its plain path rather than `XDG_CACHE_HOME`, which a session may set.
    """
    shared = products.ROOT.parent
    if shared.is_dir():
        return shared
    own = Path.home() / '.cache' / 'kluster'
    own.mkdir(parents=True, exist_ok=True)
    return own


def wait(ticket: Ticket, machine: Machine) -> None:
    """Return once the command of `ticket` has started, and say every `SAY_AGAIN` seconds what it waits for."""
    said: float | None = None
    while waits := ticket.start():
        if said is None or machine.now() - said >= SAY_AGAIN:
            said = machine.now()
            log.info('waiting for %s', waits)
        machine.pause()


def run(directory: Path, command: list[str]) -> int:
    """Become `command` once the machine has room for it; return only where there is no such command to run."""
    if os.environ.get(HELD) != str(directory):
        machine = ThisMachine()
        who = f'{shlex.join(command)[:120]} (process {os.getpid()} in {Path.cwd()})'
        wait(Ticket(directory, who, need_of(command), machine), machine)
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
        description='Run a heavy command, waiting until the machine has room for it beside the others that run.',
    )
    _ = parser.add_argument('command', nargs=argparse.REMAINDER, help='the command, and its arguments')
    command: list[str] = parser.parse_args(argv).command
    if not command:
        parser.error('name a command to run')
    return run(lock_directory(), command)


if __name__ == '__main__':
    sys.exit(main())
