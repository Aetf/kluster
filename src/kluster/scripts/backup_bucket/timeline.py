"""One timeline of a database's archive, and each later one, hidden: how a recovery that stopped short is taken back.

A recovery that ends before its archive does opens a timeline at the point
it reached, and the archive lists that timeline from then on. PostgreSQL
recovers along the newest timeline its archive lists, so every later recovery
follows the short one, and never reads what the timeline before it goes on
to hold. Hidden, the short timeline is missing from every listing, and the
next recovery takes the one before it to its end (cluster/storage.md §5).

**What is hidden** is what the archive holds of the timeline named and of
every later one, which came out of it: their base backups and their names
under `wals/`. It is hidden as `hide` hides a prefix, so every version stays
stored for `BACKUP_VERSION_RETENTION_DAYS`. It is shown, each timeline on a
line of its own, before anything is hidden.

**The order is what lets a run cut off be run again**, with the same
arguments. The base backups go first, the newest first, and the data of each
before its record, since a directory without a record is no base backup and
nothing would find it again. Then the WAL goes, the newest timeline first, so
the archive lists the timeline named until every other one is gone.

**The refusals.** While the `Cluster` stands, what runs archives on
(`hide.cluster_gone`). Where the archive lists nothing of the timeline, the
name is taken for a mistake. And where no completed base backup from before
the timeline is left, nothing would be left to recover from.

**This module is part of a layer** for what CloudNativePG lacks: it takes
a WAL file the store did not answer for as the end of the archive, and opens
the database there (cloudnative-pg/cloudnative-pg#12106). The layer's part
here is this module with `hide.cluster_gone` and the `--timeline` of `cli`,
and it goes once a recovery fails where a fetch failed. `archive` reads
whatever archive there is, and stays.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from kluster.lib import Refused

from . import hide as bucket_hide
from . import rclone
from .archive import BASE, RECORD, WALS, Archive, BaseBackup, WalName, read

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Later:
    """What an archive holds of one timeline and of every later one, and what is left to recover from."""

    archive: Archive
    timelines: tuple[str, ...]
    """The newest first, the timeline named the last."""
    start: BaseBackup
    """The base backup the next recovery starts from: the newest completed one that is left."""
    end: str
    """The newest timeline that is left, which the next recovery follows to its end."""

    def backups_of(self, timeline: str) -> tuple[BaseBackup, ...]:
        """The base backups on `timeline`, the newest first, completed or not."""
        return tuple(it for it in reversed(self.archive.backups) if it.timeline == timeline)

    @property
    def backups(self) -> tuple[BaseBackup, ...]:
        """Every base backup to hide, the newest first."""
        return tuple(it for it in reversed(self.archive.backups) if it.timeline in self.timelines)

    def wal_of(self, timeline: str) -> tuple[WalName, ...]:
        return tuple(it for it in self.archive.wal if it.timeline == timeline)

    def lines(self) -> Iterator[str]:
        """What a person reads ahead of the answer: each timeline, the oldest first, and where the next recovery starts and ends.

        A short timeline begins before the last segment of the newest one
        left, so both lines carry their segments.
        """
        for timeline in reversed(self.timelines):
            backups = [f'{it.id}{"" if it.completed else " (not completed)"}' for it in self.backups_of(timeline)]
            yield f'timeline {timeline}: base backups {", ".join(backups) or "none"}; {_wal_line(self.wal_of(timeline))}'
        yield (
            f'left to recover from: base backup {self.start.id}, on timeline {self.start.timeline}; '
            f'the newest timeline left is {self.end}: {_wal_line(self.wal_of(self.end))}'
        )


def _wal_line(wal: tuple[WalName, ...]) -> str:
    if not wal:
        return 'no names under wals/'
    times = sorted(it.stored for it in wal)
    segments = sorted(it.segment for it in wal if it.segment is not None)
    held = f', segments {segments[0]} to {segments[-1]}' if segments else ', no whole segment'
    return (
        f'{len(wal)} name(s) under wals/, stored {times[0]:%Y-%m-%d %H:%M:%SZ} to {times[-1]:%Y-%m-%d %H:%M:%SZ}{held}'
    )


def later(archive: Archive, timeline: str) -> Later:
    """What `archive` holds of `timeline` and of every later one; refused where it holds nothing of `timeline`, or no completed base backup from before it."""
    held = archive.timelines
    if timeline not in held:
        raise Refused(
            f'the archive lists nothing of timeline {timeline}, so nothing is hidden; '
            f'it lists {", ".join(held) or "no timeline"}'
        )
    before = [it for it in archive.backups if it.completed and it.timeline is not None and it.timeline < timeline]
    if not before:
        raise Refused(
            f'the archive holds no completed base backup from before timeline {timeline}, '
            'so nothing would be left to recover from, and nothing is hidden'
        )
    taken = tuple(it for it in reversed(held) if it >= timeline)
    return Later(archive, taken, before[-1], max(it for it in held if it < timeline))


def hide(prefix: bucket_hide.Prefix, taken: Later, environment: Mapping[str, str]) -> None:
    """Hide everything of `taken`, read from the archive under `prefix`; refused where the archive still lists any of it after."""

    def delete(tree: str, *arguments: str, what: str) -> None:
        try:
            _ = rclone.run(
                ['delete', '--fast-list', *arguments, f'{prefix.source}{tree}'],
                environment,
                scope=prefix.scope,
                what=f'the hide of {what} under {prefix.address}',
            )
        except Refused as exc:
            raise Refused(f'{exc}; the hide is not complete: run it again with the same arguments') from exc

    for backup in taken.backups:
        what = f'the base backup {backup.id}'
        log.info('hiding %s, on timeline %s', what, backup.timeline)
        delete(f'{BASE}{backup.id}/', '--exclude', f'/{RECORD}', what=what)
        delete(f'{BASE}{backup.id}/', what=what)
    for timeline in taken.timelines:
        what = f'the {len(taken.wal_of(timeline))} name(s) of timeline {timeline}'
        log.info('hiding %s under %s%s, one request for each', what, prefix.address, WALS)
        delete(WALS, '--include', f'{timeline}*', what=what)
    log.info('reading %s again, which the hide leaves listing none of them', prefix.address)
    if left := set(taken.timelines) & set(read(prefix, environment).timelines):
        raise Refused(
            f'{prefix.address} still lists timeline(s) {", ".join(sorted(left))} after the hide: '
            'run it again with the same arguments'
        )
