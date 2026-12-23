"""What a rebuild opens with the kit and step 8 needs, and how a later process of the same run has it without the kit.

Step 8 needs the sealing key's generations and nothing else the kit opens
(`Generations`), so the opening takes those and lets go of the kit's password
and of the recovery key. They stay in memory: in the drill's, and in that of a
process it leaves behind (`Holder`, `holder.py`), which a run gone on from
later asks before it asks the operator (operations.md §3.5, "A run asks for
the kit's password once").
"""

from __future__ import annotations

import datetime as dt
import json
import os
import socket
import struct
import subprocess as sp
import sys
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, cast

from kluster.lib import Refused
from kluster.lib.secret import Secret
from kluster.scripts.credentials import sealing
from kluster.scripts.drill import holder
from kluster.scripts.drill.tools import started_at, stop_left

#: How long a holder lives at most, counted from the kit's opening. A run gone
#: on from later than that asks for the password again.
LASTS = dt.timedelta(hours=24)
#: How long the holder may take to answer once it is started.
START_SECONDS = 30.0


class NotKept(Refused):
    """The holder gives nothing this run can use, for the reason it says."""


@dataclass(frozen=True)
class Generations:
    """The sealing key's escrowed generations, opened, each by its number."""

    keys: Annotated[Mapping[int, sealing.SealingKey], Secret] = field(repr=False, compare=False)

    def numbered(self, generations: Sequence[int]) -> dict[int, sealing.SealingKey]:
        """The generations named; refused where one of them is not here, since a restore without it would say nothing."""
        if missing := sorted(set(generations) - set(self.keys)):
            raise NotKept(
                f'the sealing key was opened at generations {sorted(self.keys)}, and the escrow holds {missing} as '
                'well now: another run opens them all'
            )
        return {number: self.keys[number] for number in generations}

    def packed(self) -> bytes:
        return json.dumps({str(number): key.value for number, key in self.keys.items()}).encode()

    @classmethod
    def unpacked(cls, value: bytes) -> Generations:
        """What `packed` gave; anything else is refused, with nothing of it quoted."""
        try:
            found = cast('dict[str, str]', json.loads(value))
            return cls({int(number): sealing.SealingKey.parse(key) for number, key in found.items()})
        except (ValueError, TypeError, AttributeError, Refused):
            raise NotKept('what the holder gave is not the generations of a sealing key') from None


#: A process by its pid and start time (`tools.started_at`), which no other has.
type Identity = tuple[int, str]


class Holder:
    """The process that holds a value for the run whose directory it is started over."""

    def start(self, directory: Path, value: bytes, *, lasts: dt.timedelta = LASTS) -> Identity:
        """Start one that gives `value` to whoever asks in `directory`; raises `NotKept` where it does not come up."""
        argv = [sys.executable, '-I', '-m', holder.__name__, str(directory), str(lasts.total_seconds())]
        try:
            # The value goes by a pipe, and the environment, which holds the
            # stacks' passphrases, not at all.
            done = sp.run(
                argv, input=value, env={}, cwd='/', capture_output=True, start_new_session=True, timeout=START_SECONDS
            )
        except (OSError, sp.TimeoutExpired) as exc:
            # One that is only late ends as well: with nobody left to read its
            # pid, or, past that line, with its socket gone.
            with suppress(OSError):
                (directory / holder.SOCKET).unlink(missing_ok=True)
            raise NotKept(f'the holder did not start: {exc}') from exc
        if not done.stdout.strip().isdigit() or (started := started_at(pid := int(done.stdout))) is None:
            said = done.stderr.decode(errors='replace').strip().splitlines()
            raise NotKept(f'the holder did not come up{f": {said[-1]}" if said else ""}')
        return pid, started

    def ask(self, directory: Path, identity: Identity) -> bytes:
        """The value the process `identity` holds; raises `NotKept` where it is gone, or another answers in its place."""
        try:
            with _opened(directory) as there, socket.socket(socket.AF_UNIX) as asking:
                asking.settimeout(holder.EXCHANGE_SECONDS)
                asking.connect(holder.address(there))
                # The kernel's word for the process that listens, whatever it sends.
                credentials = asking.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
                pid, _, _ = struct.unpack('3i', credentials)
                if (pid, started_at(pid)) != identity:
                    raise NotKept(f"process {pid} answers in the run's directory, and it is not the one this run left")
                return b''.join(iter(lambda: asking.recv(65536), b''))
        except OSError as exc:
            raise NotKept(
                f'the process that held it, pid {identity[0]}, does not answer ({exc.strerror or exc}): it ends '
                f'{LASTS.total_seconds() / 3600:.0f} h after the kit was opened, and with the host'
            ) from exc

    def end(self, directory: Path, identity: Identity) -> None:
        """End it, where it still runs; raises `NotKept` where that is not done."""
        try:
            _ = stop_left(*identity)
        except OSError as exc:
            raise NotKept(
                f'the process that holds the sealing key, pid {identity[0]}, is not ended ({exc.strerror or exc}): '
                f'`kill {identity[0]}` ends it, and it ends by itself {LASTS.total_seconds() / 3600:.0f} h after the '
                'kit was opened'
            ) from exc
        # Where nobody listens on it any more, a socket left behind is refused at `connect`.
        with suppress(OSError):
            (directory / holder.SOCKET).unlink(missing_ok=True)


@contextmanager
def _opened(directory: Path) -> Generator[int]:
    there = os.open(directory, os.O_PATH | os.O_DIRECTORY)
    try:
        yield there
    finally:
        os.close(there)
