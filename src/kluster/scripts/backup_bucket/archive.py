"""What a database's barman archive holds, read from its names: its timelines, its segments and its base backups.

An archive is two trees under its prefix (barman-cloud 3.19.1, in the
sidecar of the CNPG plugin):

-   **`wals/`**, one object for each file PostgreSQL archived, named as
    PostgreSQL names it, with the compression's suffix after it. Every name
    begins with its timeline, eight hexadecimal digits: a segment, the
    partial segment a timeline was left in, the label of a base backup, or
    the history file a timeline begins with.
-   **`base/<backup id>/`**, one directory for each base backup: its data,
    and its record, `backup.info`, which says in `status` whether it
    completed and in `timeline`, as a decimal number, where it was taken. A
    directory without a record is what a backup cut off left. No recovery
    starts from one, and it is no base backup here.

A timeline is written one way everywhere, as the WAL names write it, so that
two of them compare as their numbers do.

**What cannot be read is refused**: a listing that fails, a name under
`wals/` that is none of the four, and a record that cannot be fetched or
says no status. An archive read in part would miss a timeline or a base
backup with no sign.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kluster.lib import Refused

from . import hide, rclone

#: The two trees of an archive, and the record of a base backup.
WALS = 'wals/'
BASE = 'base/'
RECORD = 'backup.info'

#: A timeline, as the name of a WAL file begins.
TIMELINE = re.compile(r'[0-9A-F]{8}')

#: A name under `wals/`, its directories aside (`xlog.py`, `_xlog_re`, in
#: barman), with the compression's suffix barman adds.
WAL_NAME = re.compile(
    r'(?P<timeline>[0-9A-F]{8})'
    r'(?:(?P<segment>[0-9A-F]{16})(?P<beside>\.[0-9A-F]{8}\.backup|\.partial)?|\.history)'
    r'(?:\.(?:gz|bz2|xz|snappy|zst|lz4))?'
)

#: A base backup's identifier: when it was begun.
BACKUP_ID = re.compile(r'[0-9]{8}T[0-9]{6}')

#: The status of a base backup a recovery can start from (`infofile.py`,
#: `BackupInfo`, in barman).
DONE = 'DONE'


@dataclass(frozen=True)
class WalName:
    """One name under `wals/`."""

    timeline: str
    segment: str | None
    """The sixteen digits after the timeline, where the name is a whole segment's; the partial one a timeline was left in and a backup's label are none."""
    stored: datetime
    """When the bucket took the name's current version."""


@dataclass(frozen=True)
class BaseBackup:
    """One base backup, by its record."""

    id: str
    timeline: str | None
    """None where the record names none, as that of a backup that failed at its start."""
    completed: bool


@dataclass(frozen=True)
class Archive:
    """What an archive lists."""

    wal: tuple[WalName, ...]
    backups: tuple[BaseBackup, ...]
    """Oldest first."""

    @property
    def timelines(self) -> tuple[str, ...]:
        """Every timeline a WAL name or a base backup is of, the oldest first."""
        of_backups = {it.timeline for it in self.backups if it.timeline is not None}
        return tuple(sorted({it.timeline for it in self.wal} | of_backups))


def wal_name(path: str, stored: datetime) -> WalName:
    """The name `path`, under `wals/`; refused where PostgreSQL archives nothing by it."""
    read = WAL_NAME.fullmatch(path.rpartition('/')[2])
    if read is None:
        raise Refused(f'the archive lists {WALS}{path}, which is the name of no WAL file, so its timeline is not read')
    return WalName(read['timeline'], read['segment'] if read['beside'] is None else None, stored)


def base_backup(backup_id: str, record: str) -> BaseBackup:
    """The base backup `backup_id` by its `record`, the text of its `backup.info`; refused where that says no status or no number."""
    fields = dict(line.split('=', 1) for line in record.splitlines() if '=' in line)
    timeline, status = fields.get('timeline'), fields.get('status')
    if not status or timeline is None or not (timeline == 'None' or timeline.isdecimal()):
        raise Refused(
            f'the record of the base backup {backup_id} reads status {status!r} and timeline {timeline!r}, '
            'so it does not say what the backup is'
        )
    return BaseBackup(backup_id, None if timeline == 'None' else f'{int(timeline):08X}', status == DONE)


def _records(prefix: hide.Prefix, environment: Mapping[str, str], ids: frozenset[str]) -> dict[str, str]:
    """The record of each base backup in `ids`, by its identifier, read in one run."""
    if not ids:
        return {}
    with tempfile.TemporaryDirectory(prefix='kluster-archive-') as directory:
        _ = rclone.run(
            [
                'copy', '--fast-list', '--use-server-modtime', '--error-on-no-transfer',
                '--include', f'/*/{RECORD}', f'{prefix.source}{BASE}', directory,
            ],
            environment,
            scope=prefix.scope,
            what=f'the records of the base backups under {prefix.address}{BASE}',
        )  # fmt: skip
        records = {path.parent.name: path.read_text() for path in Path(directory).glob(f'*/{RECORD}')}
    if missing := ids - records.keys():
        raise Refused(f'the record of the base backup(s) {", ".join(sorted(missing))} was listed and not read')
    return records


def _listed(
    prefix: hide.Prefix, environment: Mapping[str, str], tree: str, *arguments: str, what: str
) -> dict[str, datetime]:
    """Every name under `tree` of the archive, relative to it, by when the bucket took it."""
    # A name's time is the bucket's own: rclone's, and the type `lsjson` adds, each take a request for the name.
    printed = rclone.run(
        [
            'lsjson', '-R', '--files-only', '--fast-list', '--no-mimetype', '--use-server-modtime',
            *arguments, f'{prefix.source}{tree}',
        ],
        environment,
        scope=prefix.scope,
        what=what,
    )  # fmt: skip
    return {str(it['Path']): datetime.fromisoformat(it['ModTime']) for it in json.loads(printed)}


def read(prefix: hide.Prefix, environment: Mapping[str, str]) -> Archive:
    """What the archive under `prefix` lists, its current names alone."""
    stored = _listed(prefix, environment, '', what=f'the listing of {prefix.address}')
    wal = tuple(wal_name(path.removeprefix(WALS), at) for path, at in stored.items() if path.startswith(WALS))
    ids = frozenset(
        backup_id
        for path in stored
        for tree, _, rest in [path.partition('/')]
        for backup_id, _, name in [rest.partition('/')]
        if f'{tree}/' == BASE and name == RECORD and BACKUP_ID.fullmatch(backup_id)
    )
    records = _records(prefix, environment, ids)
    return Archive(wal, tuple(base_backup(it, records[it]) for it in sorted(ids)))


def names_at(
    prefix: hide.Prefix, environment: Mapping[str, str], *, timeline: str, moment: datetime
) -> tuple[WalName, ...]:
    """The names under `wals/` of `timeline` that were current at `moment`, hidden since or not.

    The bucket answers for a moment no older than its version retention,
    `BACKUP_VERSION_RETENTION_DAYS`: past that, a name hidden since is gone
    from the answer, and one that stands still is in it.
    """
    stored = _listed(
        prefix, environment, WALS, '--s3-version-at', moment.isoformat(), '--include', f'{timeline}*',
        what=f'the listing of {prefix.address}{WALS} as it stood at {moment:%Y-%m-%d %H:%M:%SZ}',
    )  # fmt: skip
    return tuple(wal_name(path, at) for path, at in stored.items())
