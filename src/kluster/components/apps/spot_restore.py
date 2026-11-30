"""A backed claim's spot-restore judge: open each declared database of the restored copies with its engine's own check.

Run as the spot-restore CronJob's last container by the judge image's own
`python3`, with its standard library alone, so it imports nothing of this
repository: `components.apps.storage` mounts this file's text from the
drill's ConfigMap, and everything else it reads is the pod's environment and
the directories VolSync's mover restored into ahead of it. It holds no
bucket credential and reads nothing but those directories.

`LATEST` is the claim's newest copy, restored whole. `BEFORE` is the copy
before it, restored for the declared databases alone, and empty where the
claim declares none. `DATABASES` is one declared database per line, its
engine and its path relative to the claim's root, separated by a space.

The verdict, in order:

-   **No copy**: the newest copy restored nothing. VolSync never backs up an
    empty directory, so an empty restore is a repository with no snapshot,
    which a recovery would restore as an empty claim and call a success.
-   **A declared database missing** from the newest copy, or one **no judge
    here can judge**, fails the run naming it: either would otherwise pass
    on the restore alone.
-   Each SQLite database is opened beside its `-wal`, which SQLite replays,
    and passes when `PRAGMA integrity_check` returns the one row `ok`. A
    directory declared for SQLite stands for every file under it that
    carries SQLite's header, and at least one has to.
-   A database the engine refuses, as malformed or as no database, is
    **torn**, and the other copy tells how far: whether it opens there, is
    absent there, or is refused there too. An error that is no refusal of
    the file, such as a directory the open cannot write its `-shm` into,
    fails the run as a judge error naming the database, since it says
    nothing about the copy.

Each check that fails writes a `FAIL:` line of its own to stderr, and the run
ends in one last line, `passed` with exit 0 or the most severe finding with
exit 1, which the playbook (operations.md §12.1) is keyed on.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

#: The first bytes of every SQLite database file, its format's magic string.
SQLITE_HEADER = b'SQLite format 3\x00'
#: The engine a database is declared with that this judge opens.
SQLITE = 'sqlite'


def say(message: str) -> None:
    print(message, flush=True)


def fail(message: str) -> None:
    print(f'FAIL: {message}', file=sys.stderr, flush=True)


@dataclass(frozen=True)
class Declared:
    """One declared database: its engine, and its path relative to the claim's root."""

    engine: str
    path: str


def declared(text: str) -> list[Declared]:
    """The databases `DATABASES` declares, one `<engine> <path>` per line."""
    found: list[Declared] = []
    for line in text.splitlines():
        if line.strip():
            engine, _, path = line.strip().partition(' ')
            found.append(Declared(engine, path))
    return found


def is_sqlite(path: Path) -> bool:
    """Whether `path` is a regular file that opens with SQLite's header."""
    if not path.is_file() or path.is_symlink():
        return False
    with path.open('rb') as file:
        return file.read(len(SQLITE_HEADER)) == SQLITE_HEADER


def sqlite_files(root: Path, database: Declared) -> list[str] | None:
    """The files `database` stands for under `root`, as paths relative to it; `None` where it is not there.

    A declared file is itself, whatever its header says, so the engine judges
    a file that lost its header rather than the judge passing over it. A
    declared directory is every file under it that carries the header, which
    a write-ahead log or a journal does not, and is not there where it holds
    none.
    """
    target = root / database.path
    if target.is_file():
        return [database.path]
    if not target.is_dir():
        return None
    files = sorted(str(it.relative_to(root)) for it in target.rglob('*') if is_sqlite(it))
    return files or None


#: What SQLite answers about a file it refuses, by the primary result code:
#: a database image that is malformed, or a file that is no database. Any
#: other error is one the judge met opening the copy, which says nothing of it.
REFUSALS = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
#: The bits of an extended result code that hold its primary one.
_PRIMARY = 0xFF


class Unjudged(Exception):
    """A database the judge could not check, for a reason that is not the database's."""


def refusal(path: Path) -> str | None:
    """What SQLite says opening `path` and checking it, or `None` where the check returns the one row `ok`.

    The file is opened read-write, as the application opens it: its `-wal`
    beside it is replayed, and a hot `-journal` rolled back, on the copy
    alone. `quick_check` is not used, because it skips checking each index
    against its table. An error SQLite raises that is not a refusal of the
    file (`REFUSALS`) raises `Unjudged`.
    """
    try:
        connection = sqlite3.connect(f'file:{path}?mode=rw', uri=True)
        try:
            rows = connection.execute('PRAGMA integrity_check').fetchall()
        finally:
            connection.close()
    except sqlite3.DatabaseError as refused:
        if refused.sqlite_errorcode & _PRIMARY in REFUSALS:
            return str(refused)
        raise Unjudged(f'{refused} ({refused.sqlite_errorname})') from refused
    if rows == [('ok',)]:
        return None
    return '; '.join(str(row[0]) for row in rows[:5])


#: The outcomes the run can end in, most severe first, each with the finding
#: of its last line; the run ends in the first that holds.
TORN_TWICE = 'torn twice: {path} refused in the newest copy and in the copy before'
TORN_ALONE = 'torn: {path} refused in the newest copy, and there is no copy before it'
TORN = 'torn: {path} refused in the newest copy; the copy before opens'
TORN_BEFORE = 'torn: {path} refused in the copy before; the newest copy opens'


def judge(latest: Path, before: Path | None, databases: list[Declared]) -> str:
    """The run's last line, having written a `FAIL:` line for each finding."""
    if not latest.is_dir() or not any(latest.iterdir()):
        fail(f'the newest copy restored nothing into {latest}')
        return 'failed: no copy'
    failed: list[str] = []
    newest: list[str] = []
    for database in databases:
        if database.engine != SQLITE:
            fail(f'no judge for {database.engine} at {database.path}')
            failed.append(f'no judge for {database.engine} at {database.path}')
            continue
        files = sqlite_files(latest, database)
        if files is None:
            fail(f'{database.path} is declared and missing from the newest copy')
            failed.append(f'{database.path} missing')
            continue
        newest.extend(files)
    if failed:
        return f'failed: {"; ".join(failed)}'

    found: list[tuple[int, str]] = []
    unjudged: list[str] = []
    for path in newest:
        earlier = before / path if before is not None else None
        held = earlier is not None and earlier.is_file()
        try:
            refused = refusal(latest / path)
            refused_before = refusal(earlier) if earlier is not None and held else None
        except Unjudged as error:
            fail(f'{path} could not be judged: {error}')
            unjudged.append(path)
            continue
        if refused is None and refused_before is None:
            say(f'ok: {path}' + (' in both copies' if held else ' in the newest copy'))
            continue
        if refused is not None:
            fail(f'{path} is refused in the newest copy: {refused}')
        if refused_before is not None:
            fail(f'{path} is refused in the copy before: {refused_before}')
        if refused is None:
            found.append((3, TORN_BEFORE.format(path=path)))
        elif refused_before is not None:
            found.append((0, TORN_TWICE.format(path=path)))
        elif not held:
            found.append((1, TORN_ALONE.format(path=path)))
        else:
            found.append((2, TORN.format(path=path)))
    if unjudged:
        return f'failed: judge error at {"; ".join(unjudged)}'
    if found:
        return min(found)[1]
    return 'passed'


def main() -> int:
    say(f'sqlite_version {sqlite3.sqlite_version}')
    before = os.environ.get('BEFORE', '')
    try:
        outcome = judge(
            Path(os.environ['LATEST']), Path(before) if before else None, declared(os.environ.get('DATABASES', ''))
        )
    except Exception as error:  # noqa: BLE001 -- any error of the judge's own is a run that failed, named
        fail(f'the judge could not finish: {error!r}')
        outcome = 'failed: judge error'
    say(outcome)
    return 0 if outcome == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
