"""`stack-up`'s release of a lock against a scratch Postgres, over locks the pinned `pulumi` left.

Each lock here is the real thing: a `pulumi up` run as a role that may write
the state table but may not delete from it. That is how a backend that stops
answering at the end of a run leaves one -- `pulumi` cannot delete its lock,
says so, and exits as the update made it -- so the value the command reads is
the one the pinned CLI writes, and the pid and start time it is held to are
the ones the module recorded of the `pulumi` it started. The release is run
the way `stack-up` runs it, through `stack_up.release`, over a client bundle
whose connection string reaches the box.

The box is the image the appliance pins, with nothing in front of it: what is
held here is the lock's format and the proof read from it, and the role the
command connects as is the image's superuser. How the appliance's own roles
and pooler carry the lock release's `psycopg` statements is
`tests/test_state_roles.py`'s.

Skipped where the image is not local, or `pulumi` or `podman` is not on
`PATH`, with the reason named.
"""

from __future__ import annotations

import datetime as dt
import math
import shutil
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import dormant_timer
import held_ports
import process_sessions
import psycopg
import pytest
import waiting
from scratch_projects import scratch_project

from kluster.lib import bundle, stack_environment
from kluster.lib.state_backend import settings, state, table
from kluster.scripts import stack_up
from kluster.scripts.state_backend import locks

IMAGE = settings.POSTGRES_IMAGE
ADDRESS = '127.0.0.1'

#: The role a case's `pulumi` writes the state as, which may not delete.
WRITER = 'writer'

#: The bound on each command a case starts: a stop-loss, which nothing
#: asserts on. Every one is local.
COMMAND_TIMEOUT = 60
#: The bound on a case, the module's container start included.
CASE_TIMEOUT = 240
#: How long the module's container may run: the run's outer bound.
CONTAINER_TIMEOUT = 3600

#: The label the module's container carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=<module>`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: What `pulumi` prints when its delete of its own lock failed (`Unlock` in
#: `pkg/backend/diy/lock.go` at the pinned CLI).
UNLOCK_FAILED = 'there was a problem deleting the lock'

pytestmark = [
    pytest.mark.skipif(shutil.which('pulumi') is None, reason='pulumi is not on PATH (mise x -- ...)'),
    pytest.mark.timeout(CASE_TIMEOUT),
]


@dataclass(frozen=True)
class Box:
    """The scratch Postgres: its container, and the host port it is published on."""

    name: str
    port: int

    def url(self, role: str) -> str:
        return f'postgres://{role}@{ADDRESS}:{self.port}/{settings.DATABASE}?sslmode=disable'

    def sql(self, statement: str) -> str:
        """`statement` as the superuser, its rows printed unaligned."""
        try:
            with (
                psycopg.connect(self.url('postgres'), autocommit=True, connect_timeout=COMMAND_TIMEOUT) as conn,
                conn.cursor() as cur,
            ):
                cur.execute(statement.encode())
                if cur.description is None:
                    return ''
                return '\n'.join('|'.join(str(column) for column in row) for row in cur.fetchall())
        except (psycopg.Error, OSError) as exc:
            raise table.StateError(str(exc)) from exc

    def state_keys(self) -> set[str]:
        return set(self.sql(f'SELECT key FROM {table.STATE_TABLE}').splitlines())


def _podman(*args: str) -> str:
    done = process_sessions.run(['podman', *args], text=True, timeout=COMMAND_TIMEOUT)
    if done.returncode != 0:
        raise AssertionError(f'podman {" ".join(args[:2])} failed: {done.stderr.strip()}')
    return done.stdout


def _answers(box: Box) -> bool:
    try:
        _ = box.sql('SELECT 1')
    except table.StateError:
        return False
    return True


@pytest.fixture(scope='module')
def box() -> Iterator[Box]:
    """The pinned image, serving on a port of its own, with a role that writes the state and cannot delete it.

    Once started, `--timeout` has conmon end the container at
    `CONTAINER_TIMEOUT` and `--rm` removes it then, however this process
    ended. One a `podman run` killed before the start leaves `Created` is
    removed by name in the teardown, armed before the `podman run`
    (`process_sessions.removing`), which a test process killed outright
    never runs. The data directory, the
    image's one `VOLUME`, is a tmpfs, so the container has no anonymous
    volume to leave. `podman run` creates and starts it in one command, so
    the port it publishes is bound before the hold on it is let go: the
    port is one `held_ports` holds, never one podman picks
    (framework/testing.md §1.2).
    """
    if shutil.which('podman') is None:
        pytest.skip('podman is not on PATH')
    if process_sessions.run(['podman', 'image', 'exists', IMAGE], timeout=COMMAND_TIMEOUT).returncode != 0:
        pytest.skip(f'there is no local copy of {IMAGE}')
    name = f'kluster-test-release-lock-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        with held_ports.held() as port:
            _ = _podman(
                'run',
                '--detach',
                '--rm',
                '--timeout',
                str(CONTAINER_TIMEOUT),
                '--label',
                LABEL,
                process_sessions.LOG_TO_FILE,
                '--name',
                name,
                '--tmpfs=/var/lib/postgresql/data',
                '--network',
                'pasta',
                '--publish',
                f'{ADDRESS}:{port}:{settings.PORT}',
                '--env',
                f'POSTGRES_DB={settings.DATABASE}',
                '--env',
                'POSTGRES_HOST_AUTH_METHOD=trust',
                IMAGE,
            )
        found = Box(name=name, port=port)
        # The entrypoint's initialization runs a server that listens on its
        # socket alone, so an answer over TCP is the serving one.
        _ = waiting.until(lambda: _answers(found), f'{name} answers', within=COMMAND_TIMEOUT)
        _ = found.sql(f'CREATE ROLE {WRITER} LOGIN; GRANT CREATE ON SCHEMA public TO {WRITER}')
        yield found


@dataclass(frozen=True)
class Left:
    """A lock `pulumi` left, and what `stack-up` would have recorded of the `pulumi` that took it.

    `started` is a time read before that `pulumi` started, in whole
    seconds; `taken` is the time the lock names, read off the stored value
    here rather than through the code under test.
    """

    stack: str
    pid: int
    started: int
    key: str
    taken: dt.datetime


def _leave_lock(box: Box, root: Path) -> Left:
    """Run `pulumi up` on a stack of its own as `WRITER`, which leaves the run's lock behind.

    The revoke between the stack's creation and its update is what makes the
    lock's delete the one statement of the update that fails.
    """
    stack = f'release-{uuid.uuid4().hex[:8]}'
    (root / stack).mkdir(parents=True)
    scratch = scratch_project(root / stack, 'import pulumi\n')
    project = scratch.directory
    env = scratch.env | stack_environment.state_switches() | {'PULUMI_BACKEND_URL': bundle.pulumi_url(box.url(WRITER))}
    pulumi = shutil.which('pulumi')
    assert pulumi is not None
    # `stack init` takes the stack's lock too, so it runs while the role may
    # still delete; the table is the role's once its first `pulumi` has
    # created it.
    _ = box.sql(f'GRANT DELETE ON ALL TABLES IN SCHEMA public TO {WRITER}')
    _ = process_sessions.run(
        [pulumi, 'stack', 'init', stack], cwd=project, env=env, timeout=COMMAND_TIMEOUT, check=True
    )
    _ = box.sql(f'REVOKE DELETE ON {table.STATE_TABLE} FROM {WRITER}')
    started = int(time.time())  # noqa: TID251 -- the date: `pulumi` stamps its lock from the real one
    with process_sessions.started(
        [pulumi, 'up', '--yes', '--skip-preview', '--stack', stack],
        cwd=project,
        env=env,
        stdout=process_sessions.PIPE,
        stderr=process_sessions.STDOUT,
        text=True,
    ) as up:
        output, _ = up.communicate(timeout=COMMAND_TIMEOUT)
        pid = up.pid
    # The behavior the step is built on: a run whose own delete failed says
    # so and exits 0, the status its update earned.
    assert up.returncode == 0, output
    assert UNLOCK_FAILED in output, output
    held = [
        key for key in box.state_keys() if key.startswith(f'{settings.DATABASE}/{locks.LOCKS}') and f'/{stack}/' in key
    ]
    assert len(held) == 1, held
    taken = box.sql(
        f"SELECT convert_from(decode(data->>'data', 'base64'), 'UTF8')::json->>'timestamp' "
        f"FROM {table.STATE_TABLE} WHERE key = '{held[0]}'"
    )
    return Left(stack=stack, pid=pid, started=started, key=held[0], taken=dt.datetime.fromisoformat(taken))


@dataclass(frozen=True)
class Held:
    """The two locks the table holds as a case begins, each of a stack and of a `pulumi` of its own."""

    mine: Left
    theirs: Left


#: Where the rows the two runs left are kept, for each case to begin from.
KEPT = 'kept_state'


@pytest.fixture(scope='module')
def left(box: Box, tmp_path_factory: pytest.TempPathFactory) -> Held:
    """The locks two runs of the pinned `pulumi` left, made once: each costs a stack, and a case only reads or deletes its row."""
    root = tmp_path_factory.mktemp('left')
    held = Held(mine=_leave_lock(box, root), theirs=_leave_lock(box, root))
    _ = box.sql(f'CREATE TABLE {KEPT} AS SELECT * FROM {table.STATE_TABLE}')
    return held


@pytest.fixture
def held(box: Box, left: Held) -> Held:
    """The table as the two runs left it, whatever the case before did to it."""
    _ = box.sql(f'TRUNCATE {table.STATE_TABLE}; INSERT INTO {table.STATE_TABLE} SELECT * FROM {KEPT}')
    return left


@pytest.fixture
def release(box: Box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The bundle the release reads the box over, and each of its lock statements bounded below the case."""
    directory = tmp_path / 'bundle'
    directory.mkdir()
    _ = (directory / bundle.URL_FILE).write_text(f'{box.url("postgres")}\n')
    monkeypatch.setattr(table, 'LISTING_TIMEOUT', COMMAND_TIMEOUT)
    return directory


def _start_at(pid: int, started: int) -> locks.Start:
    """What `stack-up` records of a `pulumi`: the pid it runs as, and a time no later than its start."""
    return locks.Start(pid=pid, at=dt.datetime.fromtimestamp(started, tz=dt.UTC))


#: An image the store does not hold. A `podman create` of it with
#: `--pull=never` fails before it creates a container.
ABSENT_IMAGE = 'localhost/kluster-test-absent:none'


@pytest.mark.parametrize(
    ('named', 'refusal'),
    [(False, 'names no container'), (True, 'before the teardown that removes it is armed')],
    ids=['no-name', 'unarmed'],
)
def test_a_container_no_armed_teardown_removes_by_name_is_refused_before_podman_runs(named: bool, refusal: str) -> None:
    """A `podman create` this module issues with no name, or with one no `removing` block is armed to remove, fails before podman runs.

    The module's containers are started through `_podman`, so this is the
    path the box's own create takes. The image is one the store does not
    hold, so a create that reached podman fails there, naming podman rather
    than the refusal, and leaves no container behind.
    """
    name = ['--name', f'kluster-test-unarmed-{uuid.uuid4().hex[:12]}'] if named else []
    with pytest.raises(AssertionError, match=refusal):
        _ = _podman('create', '--pull=never', '--label', LABEL, *name, ABSENT_IMAGE)


def test_the_lock_the_runs_own_pulumi_left_is_deleted_and_nothing_else(box: Box, release: Path, held: Held) -> None:
    """Beside it, another stack's lock, and one another process holds on the same stack.

    The second is the row a `pulumi` whose `Lock` raced the run's would hold
    until it read the directory again: the value another process's `pulumi`
    wrote, under the run's stack.
    """
    mine, theirs = held.mine, held.theirs
    racing = f'{mine.key.rsplit("/", 1)[0]}/{uuid.uuid4()}.json'
    _ = box.sql(
        f"INSERT INTO {table.STATE_TABLE} (key, data) SELECT '{racing}', data FROM {table.STATE_TABLE} "
        f"WHERE key = '{theirs.key}'"
    )
    before = box.state_keys()

    assert stack_up.release(mine.stack, _start(mine), release)

    assert box.state_keys() == before - {mine.key}


def test_a_lock_another_process_took_on_the_stack_is_left(box: Box, release: Path, held: Held) -> None:
    before = box.state_keys()

    assert stack_up.release(held.theirs.stack, _start_at(held.mine.pid, held.theirs.started), release)

    assert box.state_keys() == before


def test_a_lock_naming_the_pid_on_another_machine_is_left(box: Box, release: Path, held: Held) -> None:
    left = held.mine
    before = box.state_keys()

    status = locks.release(
        state.connection(release),
        stack=left.stack,
        start=_start(left),
        hostname=f'not-{socket.gethostname()}',
        wait=0,
    )

    assert status == 0
    assert box.state_keys() == before


def test_a_lock_taken_before_the_step_started_is_left(box: Box, release: Path, held: Held) -> None:
    """An earlier run's lock, on a machine that shared this one's hostname and drew the same pid."""
    left = held.mine
    before = box.state_keys()

    after = math.floor(left.taken.timestamp()) + 1
    assert stack_up.release(left.stack, _start_at(left.pid, after), release)

    assert box.state_keys() == before


def _start(left: Left) -> locks.Start:
    """What `stack-up` would have recorded of `left`'s `pulumi`."""
    return _start_at(left.pid, left.started)


class Clock:
    """A monotonic clock that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_a_backend_that_answers_after_refusing_has_the_lock_deleted(
    box: Box, release: Path, held: Held, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = held.mine
    answered = locks.listing
    refusals = [table.StateError('the database system is not yet accepting connections')]

    def refusing_once(target: table.Connection) -> list[tuple[str, str]]:
        if refusals:
            raise refusals.pop()
        return answered(target)

    monkeypatch.setattr(locks, 'listing', refusing_once)
    clock = Clock()

    status = locks.release(
        state.connection(release),
        stack=left.stack,
        start=_start(left),
        hostname=socket.gethostname(),
        clock=clock,
        sleep=clock.sleep,
    )

    assert status == 0
    assert left.key not in box.state_keys()


def test_a_backend_that_never_answers_fails_once_the_wait_is_spent(tmp_path: Path) -> None:
    with socket.socket() as bound:
        # Bound and never listening: every connection to it is refused.
        bound.bind((ADDRESS, 0))
        port = bound.getsockname()[1]
        target = table.Connection(url=f'postgres://postgres@{ADDRESS}:{port}/{settings.DATABASE}', env={})
        clock = Clock()

        status = locks.release(
            target,
            stack='any',
            start=locks.Start(pid=1, at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC)),
            hostname=socket.gethostname(),
            wait=60,
            clock=clock,
            sleep=clock.sleep,
        )

    assert status == 1
    assert clock.now >= 60


def test_listing_session_is_read_only_and_sets_statement_timeout(box: Box, release: Path) -> None:
    target = state.connection(release)
    with locks.session(target, what='the read-only probe', read_only=True, timeout=30) as cur:
        cur.execute('SHOW default_transaction_read_only')
        assert cur.fetchone() == ('on',)
        cur.execute("SELECT setting FROM pg_settings WHERE name = 'statement_timeout'")
        assert cur.fetchone() == ('30000',)

    with (
        pytest.raises(table.StateError, match=r'the read-only write probe failed:.*read-only'),
        locks.session(target, what='the read-only write probe', read_only=True) as cur,
    ):
        cur.execute('CREATE TABLE read_only_probe (id int)')


def test_listing_and_delete_surface_sql_errors_as_state_error(box: Box) -> None:
    missing = table.Connection(
        url=box.url('postgres').replace(f'/{settings.DATABASE}', '/postgres', 1),
        env={},
    )

    with pytest.raises(table.StateError, match=rf'the listing of the locks in {table.STATE_TABLE} failed:.*exist'):
        _ = locks.listing(missing)

    with pytest.raises(table.StateError, match=rf'the delete of 1 lock\(s\) from {table.STATE_TABLE} failed:.*exist'):
        _ = locks.delete(missing, ['pulumi_state/.pulumi/locks/missing.json'])


@pytest.mark.usefixtures('held')
def test_listing_surfaces_server_statement_timeout_as_state_error(
    box: Box, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the client timer dormant, the transaction-local `statement_timeout` alone bounds `locks.listing`."""
    timers = dormant_timer.install(monkeypatch, locks.threading)
    with psycopg.connect(box.url('postgres'), connect_timeout=COMMAND_TIMEOUT) as holder, holder.transaction():
        holder.execute(f'LOCK TABLE {table.STATE_TABLE} IN ACCESS EXCLUSIVE MODE'.encode())
        with pytest.raises(
            table.StateError,
            match=rf'the listing of the locks in {table.STATE_TABLE} did not finish within 0\.001s',
        ):
            _ = locks.listing(state.connection(release), timeout=0.001)

    assert len(timers) == 1
    assert timers[0].started
    assert timers[0].cancelled


@pytest.mark.usefixtures('held')
def test_listing_cancels_a_blocked_query_when_the_timer_fires(
    box: Box, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Firing the cancel callback sends a real cancellation to Postgres and surfaces `table.StateError`."""
    timers = dormant_timer.install(monkeypatch, locks.threading)
    target = state.connection(release)
    caught: list[BaseException] = []

    def blocked() -> None:
        try:
            _ = locks.listing(target, timeout=COMMAND_TIMEOUT)
        except BaseException as exc:  # noqa: BLE001 -- re-asserted on the main thread
            caught.append(exc)

    with psycopg.connect(box.url('postgres'), connect_timeout=COMMAND_TIMEOUT) as holder, holder.transaction():
        holder.execute(f'LOCK TABLE {table.STATE_TABLE} IN ACCESS EXCLUSIVE MODE'.encode())
        worker = threading.Thread(target=blocked, daemon=True)
        worker.start()
        _ = waiting.until(
            lambda: bool(
                timers
                and timers[0].started
                and box.sql(
                    'SELECT count(*) FROM pg_stat_activity '
                    f"WHERE wait_event = 'relation' AND query LIKE '%{table.STATE_TABLE}%'"
                )
                == '1'
            ),
            'locks.listing waits on the table lock',
            within=COMMAND_TIMEOUT,
        )
        timers[0].callback()
        worker.join(timeout=COMMAND_TIMEOUT)
        assert not worker.is_alive()
        # `cancel_safe` cancels the server-side statement too, so Postgres
        # releases the blocked query while `holder` still holds the table lock.
        _ = waiting.until(
            lambda: (
                box.sql(
                    'SELECT count(*) FROM pg_stat_activity '
                    f"WHERE wait_event = 'relation' AND query LIKE '%{table.STATE_TABLE}%'"
                )
                == '0'
            ),
            'Postgres clears the cancelled locks.listing query',
            within=COMMAND_TIMEOUT,
        )

    assert len(caught) == 1
    assert isinstance(caught[0], table.StateError)
    assert f'the listing of the locks in {table.STATE_TABLE} did not finish within {COMMAND_TIMEOUT}s' in str(caught[0])
    assert timers[0].cancelled


def test_session_cancel_after_dropped_connection_raises_no_unhandled_error(
    box: Box, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Firing the cancel callback after `libpq` has dropped `conn->sock` does not raise and surfaces `table.StateError`."""
    timers = dormant_timer.install(monkeypatch, locks.threading)
    target = state.connection(release)
    callback_finished = False

    with (
        pytest.raises(table.StateError, match=rf'the dropped probe did not finish within {COMMAND_TIMEOUT}s'),
        locks.session(target, what='the dropped probe', read_only=True, timeout=COMMAND_TIMEOUT) as cur,
    ):
        cur.execute('SELECT pg_backend_pid()')
        row = cur.fetchone()
        assert row is not None
        backend_pid = row[0]
        _ = box.sql(f'SELECT pg_terminate_backend({backend_pid})')
        try:
            cur.execute('SELECT 1')
        except psycopg.OperationalError:
            # `pqDropConnection()` has already closed `conn->sock`, while
            # `session`'s `finally:` has not yet set `done`: the exact
            # window where a timer thread can run `_cancel()`.
            assert len(timers) == 1
            try:
                timers[0].callback()
                callback_finished = True
            except BaseException as exc:  # noqa: BLE001 -- fail directly instead of letting locks.session catch it
                pytest.fail(f'_cancel() raised {exc!r}')
            raise

    assert callback_finished
    # Calling again after `finally:` has set `done` and closed both handles is a no-op.
    timers[0].callback()
    assert timers[0].cancelled
