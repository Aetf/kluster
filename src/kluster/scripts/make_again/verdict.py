"""Whether a database's recovery reached the end of its archive.

A recovery replays the archive and then opens a timeline of its own. The
history file that timeline begins with has a line for each timeline before
it: its number and where it was left. The archive still lists those earlier
timelines, so the two are compared.

**The end of a timeline is its last whole segment.** A recovery that left it
inside that segment, or at the segment's end, replayed all the archive holds
of it. One that left it earlier stopped short. One that left it later, or
where it began, did not follow it: it went on along the timeline before, and
so did one whose history does not name a timeline the archive lists segments
of. Each of those is short as well.

**Every line is compared, and not the last alone.** A recovery made again
before the short one's timeline was hidden follows that timeline to its end,
so its last line is true and one before it is not.

**A timeline the archive lists no whole segment of holds nothing to replay.**
PostgreSQL goes on past where it opened, along the timeline before it. So such
a timeline is taken with the one before it, and the two end where the last of
them was left.

**Ahead of its database** is an archive that lists what the database has not
written: a later timeline, a segment at or past its position, or a name of
its own timeline from before the database was made. Another instance wrote
those, or the number of the timeline is taken for the second time. What the
database archives then collides with them.

**What is not compared is no reading**, and is refused: a history file that
does not say where the timelines before it were left, an archive that lists
nothing, and one whose base backup is of an earlier timeline that it lists no
segment of.

**This module is part of a layer** for what CloudNativePG lacks: it takes a
WAL file that could not be fetched for the end of the archive, and opens the
database there (cloudnative-pg/cloudnative-pg#12106). The layer's part here is
this module, the `--keep` of `cli`, and the reading `run` makes between a
database's recovery and its application's return; `backup_bucket.timeline` is
the rest. It goes once a recovery fails where a fetch failed.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from kluster.lib import Refused
from kluster.scripts.backup_bucket.archive import Archive, WalName

#: The size of a WAL segment: `initdb`'s default, which CloudNativePG leaves
#: as it is where a `Cluster` names no `walSegmentSize`.
SEGMENT_BYTES = 16 * 1024 * 1024

#: The segments one file name's middle eight digits cover.
SEGMENTS_PER_LOG = 2**32 // SEGMENT_BYTES

#: One line of a history file: the timeline, where it was left, and why
#: (`readTimeLineHistory`, in PostgreSQL).
FORK = re.compile(r'\s*(?P<timeline>\d+)\s+(?P<left>[0-9A-Fa-f]+/[0-9A-Fa-f]+)(?:\s.*)?')


class Position(NamedTuple):
    """Where a database writes: its timeline, as a WAL name begins, and its place in the log, in bytes."""

    timeline: str
    lsn: int


@dataclass(frozen=True)
class Whole:
    """The recovery reached the end of the archive, or the archive has nothing left to compare it with."""

    said: str


@dataclass(frozen=True)
class Short:
    """The recovery, or one before it, stopped ahead of the archive's end."""

    said: str
    began: tuple[str, ...]
    """The timeline that began where each was left early, the oldest first."""

    @property
    def newest(self) -> str:
        """The last of `began`: hidden with every later one, it leaves the archive as it was before the latest stop."""
        return self.began[-1]


@dataclass(frozen=True)
class Ahead:
    """The archive lists what the database has not written."""

    said: str


Verdict = Whole | Short | Ahead


def lsn(text: str) -> int:
    """`text`, a position as PostgreSQL prints one (`0/3000000`), in bytes."""
    high, _, low = text.partition('/')
    try:
        return (int(high, 16) << 32) + int(low, 16)
    except ValueError as exc:
        raise Refused(f'{text!r} is no position in the WAL') from exc


def segment_of(name: str) -> int:
    """The number of the segment `name`, the sixteen digits of a WAL name after its timeline."""
    return int(name[:8], 16) * SEGMENTS_PER_LOG + int(name[8:], 16)


def forks(history: str) -> dict[str, int]:
    """Where `history`, a history file's text, says each earlier timeline was left, the oldest first."""
    left: dict[str, int] = {}
    for line in history.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        read = FORK.fullmatch(line)
        if read is None:
            raise Refused(f'the history file has a line that names no timeline and where it was left: {line!r}')
        left[f'{int(read["timeline"]):08X}'] = lsn(read['left'])
    return left


def judge(archive: Archive, *, at_making: Sequence[WalName], history: str | None, position: Position) -> Verdict:
    """What the recovery that opened the timeline of `position` came to; refused where that cannot be read.

    `archive` is read before `position`, so a segment the database archived
    meanwhile is not taken for another's. `at_making` is what the archive
    listed of that timeline when the database was made, and `history` is the
    timeline's history file, which the first timeline has none of.
    """
    current = position.timeline
    if not archive.wal:
        raise Refused('the archive lists no WAL')
    ends: dict[str, int] = {}
    for it in archive.wal:
        if it.segment is not None:
            ends[it.timeline] = max(ends.get(it.timeline, -1), segment_of(it.segment))

    if ahead := _ahead(archive, at_making, ends, position):
        return Ahead(f'the archive is ahead of timeline {current}, which the database writes: {ahead}')

    held = sorted(it for it in ends if it < current)
    if not held:
        if earlier := [it.id for it in archive.backups if it.completed and (it.timeline or current) < current]:
            raise Refused(
                f'the archive lists no segment of a timeline before {current}, and the base backup(s) '
                f'{", ".join(earlier)} of one'
            )
        return Whole(f'timeline {current}: the archive holds nothing from before it to compare it with')

    left = forks(history) if history is not None else {}
    if not left:
        raise Refused(f'the history file of timeline {current} names no timeline before it')
    chain = [*left, current]
    short = [
        (min(it for it in chain if it > missed), f'timeline {missed} was not followed')
        for missed in held
        if missed not in left
    ]
    followed = [it for it in held if it in left]
    for timeline, following in itertools.pairwise([*followed, current]):
        # The end of a timeline with those after it that hold nothing to replay.
        end = left[chain[chain.index(following) - 1]]
        place = chain.index(timeline)
        reached = (end - 1) // SEGMENT_BYTES
        if place and end == left[chain[place - 1]]:
            said = f'timeline {timeline} was not followed: it was left where it began'
        elif reached > ends[timeline]:
            said = (
                f'timeline {timeline} was not followed: it was left in segment {_named(reached)}, past the last the '
                f'archive holds of it, {_named(ends[timeline])}'
            )
        elif reached < ends[timeline]:
            said = (
                f'timeline {timeline} was left in segment {_named(reached)}, and the archive holds it to '
                f'{_named(ends[timeline])}'
            )
        else:
            continue
        short.append((chain[place + 1], said))
    if short:
        short.sort()
        return Short('; '.join(said for _, said in short), tuple(dict.fromkeys(timeline for timeline, _ in short)))
    return Whole(
        f'timeline {current} began after the last segment the archive holds of timeline {held[-1]}, '
        f'{_named(ends[held[-1]])}'
    )


def _named(segment: int) -> str:
    """A segment's number as the sixteen digits a WAL name carries."""
    return f'{segment // SEGMENTS_PER_LOG:08X}{segment % SEGMENTS_PER_LOG:08X}'


def _ahead(archive: Archive, at_making: Sequence[WalName], ends: dict[str, int], position: Position) -> str | None:
    """What the archive lists that the database has not written, or None."""
    later = [it for it in archive.timelines if it > position.timeline]
    if later:
        return f'it lists timeline(s) {", ".join(later)}'
    if at_making:
        first = min(it.stored for it in at_making)
        return (
            f'it listed {len(at_making)} name(s) of that timeline when the database was made, '
            f'the first stored at {first:%Y-%m-%d %H:%M:%SZ}'
        )
    writing = position.lsn // SEGMENT_BYTES
    if ends.get(position.timeline, -1) >= writing:
        return f'it holds segment {_named(ends[position.timeline])}, and the database writes {_named(writing)}'
    return None
