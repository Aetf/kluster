"""What a claim's restic repository lists under `snapshots/`, current and hidden versions alike.

VolSync initializes a restic repository during restore before any backup runs
and skips empty directories during backup, so objects appear under `snapshots/`
if and only if a non-empty backup saved a snapshot. Because the writer key
holds no `deleteFiles`, automated removals (`restic forget`, `restic prune`,
`backup-bucket hide`) become B2 hides that remain visible to `--s3-versions`
until the bucket's lifecycle rule purges them.

**What cannot be read is refused**: a listing that fails, output that is not
a JSON list of objects, or an entry whose `Path` or timezone-aware `ModTime`
is missing or malformed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from kluster.lib import Refused

from . import rclone
from .hide import Prefix

#: The snapshots tree of a restic repository.
SNAPSHOTS = 'snapshots/'

#: What a listing with `--s3-versions` appends to an extensionless restic
#: snapshot name when the version is hidden: the UTC upload moment to the
#: millisecond.
VERSION_SUFFIX = re.compile(r'-v\d{4}-\d{2}-\d{2}-\d{6}-\d{3}$')


@dataclass(frozen=True)
class Snapshot:
    """One version of a snapshot under `snapshots/`."""

    name: str
    """The object's name under `snapshots/`, without rclone's version suffix."""
    hidden: bool
    """Whether this version is hidden (non-current)."""
    stored: datetime
    """When the bucket took this version."""


def _entry(raw: object, *, what: str) -> Snapshot:
    """One entry of `rclone lsjson --s3-versions` under `snapshots/`; refused where malformed."""
    if not isinstance(raw, dict):
        raise Refused(f'`{rclone.RCLONE} lsjson` listed a {type(raw).__name__}, not an object, for {what}')
    fields = cast('dict[str, object]', raw)
    listed, modified = fields.get('Path'), fields.get('ModTime')
    if not isinstance(listed, str) or not listed or not isinstance(modified, str):
        raise Refused(
            f'`{rclone.RCLONE} lsjson` listed an entry with no `Path` or no `ModTime` for {what}: {sorted(fields)}'
        )
    name, hidden_count = VERSION_SUFFIX.subn('', listed, count=1)
    if not name:
        raise Refused(f'`{rclone.RCLONE} lsjson` listed a nameless version {listed!r} for {what}')
    try:
        stored = datetime.fromisoformat(modified)
    except ValueError as exc:
        raise Refused(f'`{rclone.RCLONE} lsjson` listed {listed} with the time {modified!r} for {what}') from exc
    if stored.tzinfo is None:
        raise Refused(f'`{rclone.RCLONE} lsjson` listed {listed} with a timezone-naive time {modified!r} for {what}')
    return Snapshot(name=name, hidden=bool(hidden_count), stored=stored.astimezone(UTC))


def snapshots(prefix: Prefix, environment: Mapping[str, str]) -> tuple[Snapshot, ...]:
    """Every current and hidden snapshot version under `prefix`'s `snapshots/` directory."""
    what = f'the snapshots under {prefix.address}{SNAPSHOTS}'
    printed = rclone.run(
        [
            'lsjson',
            '--files-only',
            '--no-mimetype',
            '--use-server-modtime',
            '--s3-versions',
            f'{prefix.source}{SNAPSHOTS}',
        ],
        environment,
        scope=prefix.scope,
        what=what,
    )
    try:
        parsed: object = json.loads(printed)
    except json.JSONDecodeError as exc:
        raise Refused(f'`{rclone.RCLONE} lsjson` printed no JSON for {what}') from exc
    if not isinstance(parsed, list):
        raise Refused(f'`{rclone.RCLONE} lsjson` printed a {type(parsed).__name__}, not a list, for {what}')
    return tuple(_entry(item, what=what) for item in cast('list[object]', parsed))
