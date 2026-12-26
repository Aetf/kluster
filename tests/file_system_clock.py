"""The clock a file system stamps a status change from, in a case's hands.

The kernel sets a file's status-change time and lets nobody else set one. So
a case whose subject reads that time hands it each status through a
`FileSystemClock`, rather than writing until the kernel's own clock moves.
"""

import os
from dataclasses import dataclass, field


@dataclass
class FileSystemClock:
    """A clock that moves only as the case moves it, and the last status change of each file by it."""

    #: In whole seconds, so that every field a status gives the time in tells two moments apart.
    now: int = 0
    #: By the file's number; a file not in it was changed at zero.
    changed: dict[int, int] = field(default_factory=dict[int, int])

    def mark(self, status: os.stat_result) -> None:
        """The file `status` is of was changed now."""
        self.changed[status.st_ino] = self.now

    def read(self, status: os.stat_result) -> os.stat_result:
        """`status` with this clock's status-change time in place of the kernel's."""
        changed = self.changed.get(status.st_ino, 0)
        # The last item of the ten is the status-change time as well.
        return os.stat_result(
            (*tuple(status)[:9], changed),
            {
                'st_atime_ns': status.st_atime_ns,
                'st_mtime_ns': status.st_mtime_ns,
                'st_ctime': float(changed),
                'st_ctime_ns': changed * 10**9,
            },
        )
