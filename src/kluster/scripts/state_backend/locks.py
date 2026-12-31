"""The release `stack-up` runs: a deploy deletes the lock its own `pulumi up` left, and no other.

A `pulumi` that holds a stack's lock deletes it on the way out, and reports a
delete that failed as a diagnostic alone: `Unlock` prints `there was a
problem deleting the lock at <key>` and leaves the command's exit status as
the update made it (`pkg/backend/diy/lock.go` at the pinned CLI). So a backend
that stops answering at the end of a run -- the Postgres behind it killed and
recovering -- leaves the stack locked after an `up` that failed and after one
that succeeded alike, and every later `up` refuses on it (framework/ci.md
§3.3).

**What proves a lock is the run's own is what `pulumi` writes into it.** The
lock is a key of its own under `.pulumi/locks/<stack's qualified name>/`,
named for an identifier its process drew at start, and its value is
`lockContent` -- `pid`, `username`, `hostname` and `timestamp`, the process's
own `os.Getpid()`, `os.Hostname()` and `time.Now()` among them
(`newLockContent`). The Postgres backend stores each value as
`{"data": "<base64 of the bytes>"}` (`blobData` in
`pkg/backend/diy/postgres/bucket.go`), and a lock is written uncompressed
whatever the checkpoints' format. The caller records the pid its `pulumi`
runs as and a time no later than its start (`Start`). A lock that names this
machine's hostname and that pid, taken no earlier than that time, is that
process's: a hosted runner runs one job, the commands of a deploy job that
take a lock run one after another, each started by the command that releases
its lock -- each `up`, and in `up-physical` the refresh ahead of it, which
`refresh-before-update` releases the same way -- and a lock an earlier run
left on a machine that happened to share both names was taken before this
run started.

**Only that one key is deleted.** `pulumi cancel` is no substitute: it
deletes every lock the stack holds (`CancelCurrentUpdate` in
`pkg/backend/diy/backend.go`), and a process whose `Lock` raced it can lose
its own row between writing it and reading the directory again, then go on
unlocked. A lock this cannot prove is the run's -- another run's, a
workstation's, an unreadable one -- is named and left where it is.

**The backend is waited for.** The failure this exists for is a backend that
is not answering, so the read is tried again until it answers or `WAIT`
runs out, and the status says which.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import logging
import os
import re
import socket
import threading
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any, cast

import psycopg
from psycopg import sql

from kluster.lib import bundle
from kluster.lib.state_backend import settings, table

log = logging.getLogger(__name__)

#: How long the backend is given to answer, and the pause between attempts.
#: What the wait outlasts is a Postgres recovering from a kill. When the
#: kernel kills one server process for memory, Postgres ends every session
#: and replays its log inside the running container. A container that ends
#: instead is started again 10 s later by its unit (`RestartSec` in
#: `machine/butane.yaml.j2`), with the pooler's unit waiting until it serves.
#: Ten minutes is far above that restart; how long a replay takes is not
#: established. What bounds it from above is the `Up` step that runs it: the
#: worst case, the wait and then one last attempt of two
#: `table.LISTING_TIMEOUT`s, stays well inside that step's bound.
WAIT = 600
INTERVAL = 15


def duration(seconds: float) -> str:
    """A span of seconds the way the wait's progress lines say it: `4m05s`, or `45s`."""
    minutes, secs = divmod(int(seconds), 60)
    return f'{minutes}m{secs:02d}s' if minutes else f'{secs}s'


#: The directory, under the database's own prefix, that holds every lock.
LOCKS = f'{table.BOOKKEEPING}{table.Kind.LOCKS.value}'

#: Every lock key under the database's lock prefix and its stored value. A
#: lock's value is a few hundred bytes, so `->>` here costs the backend
#: nothing, unlike the same expression over a checkpoint.
LISTING_QUERY = sql.SQL(
    "SELECT key, data->>'data' FROM {} WHERE starts_with(key, %s) ORDER BY key",
).format(sql.Identifier(table.STATE_TABLE))

#: The delete of each key in the parameter array, answering with the keys it
#: deleted. A lock's key names the one process that drew its identifier, and
#: that process has exited before this runs, so nothing writes a key between
#: its read and its delete.
DELETE_STATEMENT = sql.SQL(
    'WITH gone AS (DELETE FROM {} WHERE key = ANY(%s) RETURNING key) SELECT key FROM gone ORDER BY key',
).format(sql.Identifier(table.STATE_TABLE))


@dataclass(frozen=True)
class Start:
    """What the caller recorded of its `pulumi`: the pid it runs as, and a time no later than its start."""

    pid: int
    at: dt.datetime


@dataclass(frozen=True)
class Holder:
    """The process a lock names: `lockContent` at the pinned CLI."""

    pid: int
    username: str
    hostname: str
    timestamp: dt.datetime

    def __str__(self) -> str:
        """The holder the way `pulumi` names one in its refusal."""
        return f'{self.username}@{self.hostname} (pid {self.pid}) at {self.timestamp.isoformat()}'


@dataclass(frozen=True)
class Lock:
    """One lock row: its key, and the process its value names, or None where it names none."""

    key: str
    holder: Holder | None

    def __str__(self) -> str:
        return f'{self.key}, held by {self.holder or "a process its value does not name"}'


def holder(content: str) -> Holder | None:
    """The process a stored lock value names; None for a value that is no `lockContent`.

    `timestamp` is Go's `time.Time` in JSON, RFC 3339 with up to nine
    fractional digits and an offset, which `datetime.fromisoformat` reads.
    """
    try:
        found = cast('object', json.loads(base64.b64decode(content, validate=True)))
    except (binascii.Error, ValueError):
        return None
    if not isinstance(found, dict):
        return None
    fields = cast('dict[str, object]', found)
    pid, username, hostname, timestamp = (fields.get(name) for name in ('pid', 'username', 'hostname', 'timestamp'))
    if not isinstance(pid, int) or isinstance(pid, bool):
        return None
    if not (isinstance(username, str) and isinstance(hostname, str) and isinstance(timestamp, str)):
        return None
    try:
        taken = dt.datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    if taken.tzinfo is None:
        return None
    return Holder(pid=pid, username=username, hostname=hostname, timestamp=taken)


def stack_locks(rows: Sequence[tuple[str, str]], stack: str, database: str) -> list[Lock]:
    """The locks among `rows` held on `stack`, named as `pulumi --stack` names it.

    A lock's directory is the stack's qualified name (`stackLockDir`), so
    the stack is its last element, and a qualified `stack` matches it whole.
    """
    pattern = re.compile(rf'{re.escape(f"{database}/{LOCKS}")}(?:[^/]+/)*{re.escape(stack)}/[^/]+\.json')
    return [Lock(key=key, holder=holder(content)) for key, content in rows if pattern.fullmatch(key)]


def ours(lock: Lock, *, start: Start, hostname: str) -> bool:
    """Whether `lock` was taken by the process `start` names on `hostname`, no earlier than `start`."""
    if lock.holder is None:
        return False
    found = lock.holder
    return (found.pid, found.hostname) == (start.pid, hostname) and found.timestamp >= start.at


def _diagnostic(exc: psycopg.Error | OSError) -> str:
    """One concise diagnostic line from `exc`, carrying no query values or secrets."""
    if isinstance(exc, psycopg.Error) and exc.diag.message_primary:
        return exc.diag.message_primary.strip()
    lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
    return lines[0] if lines else type(exc).__name__


def _timeout_text(seconds: float) -> str:
    """Format a timeout bound as whole seconds when integral, matching `table.execute`."""
    return f'{int(seconds)}s' if seconds.is_integer() else f'{seconds:g}s'


def _duplicate_socket(conn: psycopg.Connection[tuple[Any, ...]]) -> socket.socket | None:
    """Pin a duplicate handle to `conn`'s socket before any query can drop it.

    Holding a duplicate socket keeps the kernel open file description bound to
    this connection even if `libpq`'s `pqDropConnection()` closes `conn->sock`
    mid-query, eliminating cross-thread `pgconn.socket` access and fd-reuse
    races.
    """
    fd = conn.pgconn.socket
    if fd < 0:
        return None
    dup_fd = os.dup(fd)
    try:
        return socket.socket(fileno=dup_fd)
    except BaseException:
        os.close(dup_fd)
        raise


@contextmanager
def session(
    target: table.Connection,
    *,
    what: str,
    read_only: bool,
    timeout: float | None = None,
) -> Generator[psycopg.Cursor[tuple[Any, ...]]]:
    """One bounded transaction over `target`, mapping `psycopg` failures into `table.StateError`.

    `prepare_threshold=None` keeps every statement unnamed for PgBouncer's
    transaction pooling with `max_prepared_statements = 0`
    (`machine/butane.yaml.j2`). SSL variables from `target.env` are passed as
    explicit keyword arguments so a bundle overrides ambient `PGSSL*` without
    mutating `os.environ`. Read-only mode travels as a startup option that
    PgBouncer tracks; `statement_timeout` is applied transaction-locally via
    `set_config(..., true)` so no session state leaks across pooled backends;
    and a client-side cancel timer bounds waits in the pooler's queue before
    Postgres begins executing.
    """
    bound = float(table.LISTING_TIMEOUT if timeout is None else timeout)
    timed_out = threading.Event()
    try:
        conn = psycopg.connect(
            target.url,
            prepare_threshold=None,
            connect_timeout=table.CONNECT_TIMEOUT,
            sslrootcert=target.env.get(bundle.CA_ENV),
            sslcert=target.env.get(bundle.CERT_ENV),
            sslkey=target.env.get(bundle.KEY_ENV),
            # PgBouncer tracks `default_transaction_read_only` as a startup
            # parameter and refuses untracked parameters such as
            # `statement_timeout` at connection startup (machine/butane.yaml.j2).
            options='-c default_transaction_read_only=on' if read_only else None,
        )
        lock = threading.Lock()
        done = threading.Event()
        dup_sock: socket.socket | None = None
        timer: threading.Timer | None = None
        try:
            dup_sock = _duplicate_socket(conn)

            def _cancel() -> None:
                with lock:
                    if done.is_set():
                        return
                    timed_out.set()
                    with suppress(psycopg.Error, OSError):
                        conn.cancel_safe(timeout=float(table.CONNECT_TIMEOUT))
                    if not done.is_set() and dup_sock is not None:
                        # PgBouncer drops a CancelRequest for a client waiting
                        # in its pool queue (`cl_waiting`) before a server is
                        # assigned, and a blackholed socket never delivers a
                        # server error. Shutting down our pinned duplicate wakes
                        # libpq's wait immediately without touching libpq's own
                        # fd before `conn.close()`.
                        with suppress(OSError):
                            dup_sock.shutdown(socket.SHUT_RDWR)

            timer = threading.Timer(bound, _cancel)
            timer.daemon = True
            timer.start()
            with conn.transaction(), conn.cursor() as cur:
                timeout_ms = max(1, round(bound * 1000))
                cur.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout_ms),))
                yield cur
        finally:
            done.set()
            if timer is not None:
                timer.cancel()
            with lock:
                try:
                    conn.close()
                finally:
                    if dup_sock is not None:
                        dup_sock.close()
    except (psycopg.Error, OSError) as exc:
        if timed_out.is_set() or (
            isinstance(exc, psycopg.errors.QueryCanceled)
            and 'statement timeout' in (exc.diag.message_primary or '').lower()
        ):
            raise table.StateError(f'{what} did not finish within {_timeout_text(bound)}') from exc
        raise table.StateError(f'{what} failed: {_diagnostic(exc)}') from exc


def listing(target: table.Connection, *, timeout: float | None = None) -> list[tuple[str, str]]:
    """Every lock key of the state table and its stored value."""
    what = f'the listing of the locks in {table.STATE_TABLE}'
    with session(target, what=what, read_only=True, timeout=timeout) as cur:
        cur.execute(LISTING_QUERY, (f'{settings.DATABASE}/{LOCKS}',))
        found = cur.fetchall()
    rows: list[tuple[str, str]] = []
    for entry in found:
        if len(entry) != 2 or not isinstance(entry[0], str) or not isinstance(entry[1], str):
            types = tuple(type(value).__name__ for value in entry)
            raise table.StateError(f'{what} returned an entry that is no key and value: {types}')
        rows.append((entry[0], entry[1]))
    return rows


def delete(target: table.Connection, keys: Sequence[str], *, timeout: float | None = None) -> list[str]:
    """Delete the lock rows `keys` name, returning the keys deleted."""
    if not keys:
        return []
    what = f'the delete of {len(keys)} lock(s) from {table.STATE_TABLE}'
    with session(target, what=what, read_only=False, timeout=timeout) as cur:
        cur.execute(DELETE_STATEMENT, (list(keys),))
        found = cur.fetchall()
    deleted: list[str] = []
    for entry in found:
        if len(entry) != 1 or not isinstance(entry[0], str):
            types = tuple(type(value).__name__ for value in entry)
            raise table.StateError(f'{what} answered something other than the keys it deleted: {types}')
        deleted.append(entry[0])
    return deleted


def _attempt(target: table.Connection, *, stack: str, start: Start, hostname: str) -> None:
    """One read of the stack's locks, and the delete of the one this run took."""
    log.info('reading the locks held on %s from %s', stack, table.endpoint(target.url))
    held = stack_locks(listing(target), stack, settings.DATABASE)
    own = [lock for lock in held if ours(lock, start=start, hostname=hostname)]
    for lock in held:
        if lock not in own:
            log.warning("left alone, since nothing proves it is this run's: %s", lock)
    if not own:
        log.info('%s holds no lock this run took', stack)
        return
    log.info('deleting the lock this run took on %s: %s', stack, ', '.join(map(str, own)))
    deleted = set(delete(target, [lock.key for lock in own]))
    for lock in own:
        log.info('%s %s', 'deleted' if lock.key in deleted else 'already gone:', lock.key)


def release(
    target: table.Connection,
    *,
    stack: str,
    start: Start,
    hostname: str,
    wait: float = WAIT,
    interval: float = INTERVAL,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Delete the lock on `stack` that the process `start` names took on `hostname`; the exit status.

    0 once the backend has answered: the lock is deleted, or there was none
    of this run's to delete. 1 when it did not answer within `wait`, so a
    lock of this run's may still be there.
    """
    deadline = clock() + wait
    while True:
        try:
            _attempt(target, stack=stack, start=start, hostname=hostname)
        except table.StateError as refusal:
            left = deadline - clock()
            if left <= 0:
                log.error('%s', refusal)
                log.error(
                    'the backend did not answer within %s, so a lock this run took on %s may be left',
                    duration(wait),
                    stack,
                )
                return 1
            log.warning('%s', refusal)
            log.info(
                'waiting for the backend to answer: a Postgres that was killed recovers before it serves '
                '(trying again in %s, for up to %s more)',
                duration(min(interval, left)),
                duration(left),
            )
            sleep(min(interval, left))
        else:
            return 0
