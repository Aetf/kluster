"""How a committed checkpoint reaches the forge's `main` (framework/pulumi.md §3.3).

**A run of a stack whose state is committed lands its own checkpoint.** It
starts only from a working copy whose checkpoint is byte for byte the forge's
`main`'s, with no landing standing (`Landing.standing`), and only where its
checkpoint could land (`Landing.require_ready`). It ends with its checkpoint
landing (`Landing.publish`) or with a refusal that names how to land it
(`NotLanded`). Landing is four steps, from `M`, the forge's `main` the run
started from:

1.  **A commit whose parent is `M`**, carrying the checkpoint with the
    working copy's bytes, and `meta.yaml` where `M` lacks it or holds other
    bytes, and nothing else. It is made beside the working copy rather than
    out of it, so the operator's `@` and its files are untouched, and work of
    the operator's in `@-` stays off a public branch.
2.  **The bookmark `checkpoint-<stack>`** on it
    (`stack_environment.landing_branch`), so it is a visible commit that
    survives every `jj` command.
3.  **The push**, made only where the forge holds no such branch, and the
    forge's head read back to equal it. The branch is named for the stack,
    so a landing that finds it there with another commit is refused.
    `jj git push` alone does not hold that: it compares the forge's branch
    with the repository's record of it (set by its last fetch or push), not
    with the commit pushed, so it moves a branch that is where that record
    says, sideways included.
4.  **The pull request**, its description held to the form dispatch.md
    §1.1 gives one (`prbody.lint`) before it is sent, and no auto-merge: no
    pull request merges reviewed by nobody but its author (dispatch.md §3).

**One landing runs at a time in one repository** (`Vcs.alone`), from before
it reads the working copy's checkpoint to its pull request, in every
workspace of the repository; framework/pulumi.md §3.3 says why, and what
two clones do.

The commit message and the pull request are built from `M`'s checkpoint, the
new one, the issue and the command alone (`describe`), so `land` writes what
the run would have.

What reaches the checkout's repository is `Vcs`, and what reaches GitHub is
`Forge`, each a `Protocol`; `Jj` and `Gh` reach the real ones.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import itertools
import json
import logging
import os
import re
import subprocess as sp
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from kluster.lib import Refused, dependency_sets, pulumi_engine, stack_environment
from kluster.scripts import manual_run
from kluster.scripts.dispatch import forge as dispatch_forge
from kluster.scripts.dispatch import prbody
from kluster.scripts.operator_stack.checkpoint import reconcile

log = logging.getLogger(__name__)

#: The backend's metadata file, which travels with the first checkpoint it
#: serves (framework/pulumi.md §3.3).
META = f'{stack_environment.CHECKPOINTS}/.pulumi/meta.yaml'

#: How long one `git` or `jj` command may take. A push and `ls-remote` talk
#: to the forge; the rest are local.
TIMEOUT = 120

#: The file a landing locks (`Jj.alone`), in a directory where neither `jj`
#: nor `git` tracks anything.
LOCK = 'kluster-checkpoint-landing.lock'

#: The merge chain's workflow, `.github/workflows/deploy.yml`.
DEPLOY = 'deploy.yml'

#: How long after it was made a workflow run can still be going: GitHub
#: cancels one at 35 days, its waits for approval among them
#: (https://docs.github.com/en/actions/reference/limits, "Workflow run time").
RUN_LIFE = dt.timedelta(days=35)


class VcsError(Exception):
    """A `git` or `jj` command in the checkout failed; the message quotes the command and its error."""


class NotLanded(Exception):
    """The checkpoint was written and checked and is not landing: what stands, and the command that lands it."""


@dataclass(frozen=True)
class Commit:
    """A commit, by its `jj` change id and its commit id."""

    change: str
    commit: str


@dataclass(frozen=True)
class DeployRun:
    """A run of the merge chain that is not over: its page, and its status as GitHub words it."""

    url: str
    status: str

    def __str__(self) -> str:
        return f'{self.url} ({self.status})'


class Vcs(Protocol):
    """The checkout's repository, as the landing reads and writes it."""

    def alone(self) -> AbstractContextManager[None]:
        """Holds off every other landing in this repository, from any of its workspaces, waiting for one that runs."""
        ...

    def read(self, commit: str, path: str) -> bytes | None:
        """The bytes of `path` at `commit`, or None where `commit` holds no such file."""
        ...

    def bookmark(self, name: str) -> Commit | None:
        """The commit the local bookmark `name` points at, or None where there is no such bookmark."""
        ...

    def on_forge(self, branch: str) -> str | None:
        """The commit the forge's `branch` holds, read without writing a ref; None where it is absent."""
        ...

    def push_allowed(self, commit: str, branch: str) -> None:
        """Raise `VcsError` unless the forge would take `commit` pushed to `branch` (a push's dry run)."""
        ...

    def commit(self, parent: str, paths: Sequence[str], message: str, *, bookmark: str) -> Commit:
        """A commit on `parent` holding `paths` as the working copy does, described `message`, with a new `bookmark` on it.

        The working copy is not edited, nor is any commit it rests on. A
        `bookmark` that exists is another run's landing: it stays where it
        is, no commit is left, and the `VcsError` names the one it holds.
        """
        ...

    def message(self, commit: str) -> str:
        """`commit`'s full message."""
        ...

    def push(self, bookmark: str) -> None:
        """Push `bookmark` to the forge, not forced."""
        ...

    def grep(self, commit: str, needle: str, *, outside: str) -> tuple[int, int]:
        """How many of `commit`'s files outside the directory `outside` hold `needle` literally, and how many were read."""
        ...


class Forge(Protocol):
    """GitHub, as the landing reads and writes it."""

    def issue_open(self, number: int) -> bool:
        """Whether ledger issue `number` is open."""
        ...

    def can_push(self) -> bool:
        """Whether the account `gh` runs as may push to the code repository."""
        ...

    def pull_request_from(self, branch: str) -> str | None:
        """The URL of the open pull request from `branch`, or None where none is open."""
        ...

    def open_pull_request(self, *, branch: str, title: str, body: Path) -> str:
        """Open a pull request from `branch` into `main`, its description the file `body`; its URL."""
        ...

    def deploys(self) -> list[DeployRun]:
        """Every run of `DEPLOY` that is not over, newest first; `ForgeError` where the forge does not say."""
        ...


# --------------------------------------------------------------------------
# The real repository and forge.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Jj:
    """The checkout's repository through the pinned `jj` and `git`, the forge being the remote `origin`.

    Every command runs with this process's environment, in the checkout,
    with `jj`'s colors off so what it prints is read as written.
    """

    checkout: Path

    def _run(self, command: Sequence[str], *, text: bool = True) -> sp.CompletedProcess[Any]:
        try:
            return sp.run(
                list(command), cwd=self.checkout, capture_output=True, text=text, timeout=TIMEOUT, check=False
            )
        except (OSError, sp.TimeoutExpired) as exc:
            raise VcsError(f'`{" ".join(command)}` did not run: {exc}') from exc

    def _out(self, command: Sequence[str]) -> str:
        done = self._run(command)
        if done.returncode != 0:
            raise VcsError(f'`{" ".join(command)}` failed: {str(done.stderr).strip() or done.returncode}')
        return str(done.stdout)

    def _jj(self, *args: str, stderr: bool = False) -> str:
        """`jj`'s standard output, or its standard error where `stderr`; a failure is a `VcsError`."""
        command = ['jj', '--color=never', *args]
        done = self._run(command)
        if done.returncode != 0:
            raise VcsError(f'`{" ".join(command)}` failed: {str(done.stderr).strip() or done.returncode}')
        return str(done.stderr if stderr else done.stdout)

    @contextmanager
    def alone(self) -> Generator[None]:
        """An exclusive `flock` on `LOCK` in the directory `jj git root` prints, which every workspace shares.

        The kernel drops it with the process that holds it, and the commands
        the landing starts do not inherit it (framework/pulumi.md §3.3). The
        file names the last process to take it, for one that waits to name.
        """
        path = Path(self._jj('git', 'root').strip()) / LOCK
        try:
            held = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as exc:
            raise VcsError(f'the lock {path} cannot be opened: {exc}') from exc
        try:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                holder = os.pread(held, 32, 0).decode().strip() or 'unknown'
                log.info('another landing (process %s) holds %s; waiting for it to end', holder, path)
                fcntl.flock(held, fcntl.LOCK_EX)
            os.ftruncate(held, 0)
            _ = os.pwrite(held, f'{os.getpid()}\n'.encode(), 0)
            yield
        finally:
            os.close(held)

    def read(self, commit: str, path: str) -> bytes | None:
        if not self._out(['git', 'ls-tree', commit, '--', path]).strip():
            return None
        done = self._run(['git', 'cat-file', 'blob', f'{commit}:{path}'], text=False)
        if done.returncode != 0:
            raise VcsError(f'`git cat-file blob {commit}:{path}` failed: {bytes(done.stderr).decode().strip()}')
        return bytes(done.stdout)

    def bookmark(self, name: str) -> Commit | None:
        listed = self._jj(
            'log',
            '--no-graph',
            '-r',
            f'present(bookmarks(exact:{json.dumps(name)}))',
            '-T',
            'change_id ++ " " ++ commit_id ++ "\\n"',
        ).split()
        if not listed:
            return None
        if len(listed) != 2:
            raise VcsError(f'the bookmark {name} is conflicted: `jj bookmark list {name}` names its targets')
        return Commit(change=listed[0], commit=listed[1])

    def on_forge(self, branch: str) -> str | None:
        listed = self._out(['git', 'ls-remote', manual_run.REMOTE, f'refs/heads/{branch}']).split()
        return listed[0] if listed else None

    def push_allowed(self, commit: str, branch: str) -> None:
        _ = self._out(['git', 'push', '--dry-run', manual_run.REMOTE, f'{commit}:refs/heads/{branch}'])

    def commit(self, parent: str, paths: Sequence[str], message: str, *, bookmark: str) -> Commit:
        # `jj new` names the change it made in the line it prints, whose
        # summary the template makes the change id alone: the one handle on
        # this run's change that another run with the same message cannot share.
        created = self._jj(
            '--config', 'templates.commit_summary="change_id"', 'new', parent, '--no-edit', '-m', message, stderr=True
        )
        lines = [line for line in created.splitlines() if line.startswith('Created new commit ')]
        if len(lines) != 1:
            made = f'children({parent}) & empty() & description(substring:{json.dumps(message.splitlines()[0])})'
            raise VcsError(
                f'`jj new {parent} --no-edit` exited 0 and named no change it made, so this landing cannot tell which '
                f'is its own: `jj log -r {json.dumps(made)}` lists the candidates'
            )
        change = lines[0].split()[-1]
        try:
            _ = self._jj('restore', '--from', '@', '--into', change, *(f'root-file:{json.dumps(p)}' for p in paths))
        except VcsError:
            self._abandon(change)
            raise
        try:
            # `create` refuses a bookmark that exists. From `jj` 0.48, `set`
            # moves it off another run's landing with only a warning.
            _ = self._jj('bookmark', 'create', bookmark, '-r', change)
        except VcsError as exc:
            self._abandon(change)
            refused = self._in_the_way(bookmark)
            if refused is not None:
                raise VcsError(refused) from exc
            raise
        return Commit(change=change, commit=self._jj('log', '--no-graph', '-r', change, '-T', 'commit_id').strip())

    def _abandon(self, change: str) -> None:
        """Abandon this run's own `change`, which no bookmark holds; a failure leaves it, and is not raised."""
        _ = self._run(['jj', '--color=never', 'abandon', change])

    def _in_the_way(self, name: str) -> str | None:
        """What stands in the way of a new bookmark `name`, and what clears it; None where neither thing it knows does.

        `jj`'s own refusals hint at `jj bookmark set`, which lands nothing in
        either state: from 0.48 it takes the bookmark off another run's
        landing, and beside a stale remote bookmark its push is refused.
        """
        theirs = self.bookmark(name)
        if theirs is not None:
            return f"another run's landing ({theirs.commit}) is on the bookmark {name}"
        remote = f'exact:{json.dumps(name)}, remote=exact:{json.dumps(manual_run.REMOTE)}'
        if self._jj('log', '--no-graph', '-r', f'tracked_remote_bookmarks({remote})', '-T', 'commit_id').strip():
            return (
                f'the bookmark {name} was deleted here while {name}@{manual_run.REMOTE} is still tracked, which '
                '`jj git fetch` clears once the forge holds no such branch'
            )
        return None

    def message(self, commit: str) -> str:
        return self._out(['git', 'show', '-s', '--format=%B', commit])

    def push(self, bookmark: str) -> None:
        _ = self._jj('git', 'push', '--remote', manual_run.REMOTE, '--bookmark', f'exact:{json.dumps(bookmark)}')

    def grep(self, commit: str, needle: str, *, outside: str) -> tuple[int, int]:
        read = [
            path
            for path in self._out(['git', 'ls-tree', '-r', '--name-only', '-z', commit]).split('\0')
            if path and not path.startswith(f'{outside}/')
        ]
        done = self._run(['git', 'grep', '-l', '-F', '-e', needle, commit, '--', '.', f':(exclude){outside}/'])
        if done.returncode not in (0, 1):
            raise VcsError(f'`git grep -F` over {commit} failed: {str(done.stderr).strip()}')
        return len(str(done.stdout).splitlines()), len(read)


@dataclass(frozen=True)
class Gh(dispatch_forge.Gh):
    """The forge through the pinned `gh`, naming the repository on every call (`dispatch.forge.Gh`)."""

    #: The date the runs of `deploy` are listed back from.
    now: Callable[[], dt.datetime] = field(default=lambda: dt.datetime.now(dt.UTC))

    def issue_open(self, number: int) -> bool:
        return self.issue(number).open

    def can_push(self) -> bool:
        permissions = cast('dict[str, Any]', self._json(['api', f'repos/{dispatch_forge.CODE}'])).get('permissions')
        return isinstance(permissions, dict) and cast('dict[str, object]', permissions).get('push') is True

    def pull_request_from(self, branch: str) -> str | None:
        listed = cast(
            'list[dict[str, Any]]',
            self._json(
                ['pr', 'list', '--repo', dispatch_forge.CODE, '--head', branch, '--state', 'open', '--json', 'url']
            ),
        )
        return str(listed[0]['url']) if listed else None

    def open_pull_request(self, *, branch: str, title: str, body: Path) -> str:
        printed = self._run(
            [
                'pr',
                'create',
                '--repo',
                dispatch_forge.CODE,
                '--head',
                branch,
                '--base',
                dispatch_forge.MAIN,
                '--title',
                title,
                '--body-file',
                str(body),
            ]
        )
        return printed.strip().splitlines()[-1]

    def deploys(self) -> list[DeployRun]:
        # A run that is not over has any status but `completed`. The listing
        # narrows to one status and never to every other, so it is read whole
        # over the time a run can last, and filtered here. It is not narrowed
        # by date either: GitHub lists a thousand runs of a narrowed listing
        # at most, and every run of this one, newest first.
        since = self.now() - RUN_LIFE
        runs: dict[int, dict[str, Any]] = {}
        for page in itertools.count(1):
            listing = f'repos/{dispatch_forge.CODE}/actions/workflows/{DEPLOY}/runs?per_page=100&page={page}'
            listed = cast('list[dict[str, Any]]', self._json(['api', listing])['workflow_runs'])
            if not listed:
                raise dispatch_forge.ForgeError(f'`gh api {listing}` lists no run, short of {since:%Y-%m-%d}')
            runs |= {int(run['id']): run for run in listed}
            if dt.datetime.fromisoformat(str(listed[-1]['created_at'])) < since:
                break
        return [
            DeployRun(url=str(run['html_url']), status=str(run['status']))
            for run in runs.values()
            if run['status'] != 'completed'
        ]


# --------------------------------------------------------------------------
# What the commit and the pull request say.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Moved:
    """A resource two checkpoints both hold, recorded differently: its URN, and its id in each."""

    urn: str
    before: str | None
    after: str | None


@dataclass(frozen=True)
class Difference:
    """The resource-level difference between two checkpoints, read from each file's `latest`."""

    created: tuple[tuple[str, str | None], ...]
    deleted: tuple[tuple[str, str | None], ...]
    changed: tuple[Moved, ...]
    count_before: int
    count_after: int
    #: Each operation the new checkpoint holds pending: its type and its resource's URN.
    pending: tuple[str, ...]

    @property
    def left(self) -> list[str]:
        """Each resource id the old checkpoint holds and the new one does not."""
        kept = {moved.after for moved in self.changed} | {id_ for _, id_ in self.created}
        gone = [id_ for _, id_ in self.deleted] + [moved.before for moved in self.changed]
        return list(dict.fromkeys(id_ for id_ in gone if id_ is not None and id_ not in kept))


def _latest(document: Mapping[str, Any] | None, key: str) -> list[dict[str, Any]]:
    held = cast('dict[str, Any]', (document or {}).get('checkpoint') or {})
    latest = cast('dict[str, Any]', held.get('latest') or {})
    return cast('list[dict[str, Any]]', latest.get(key) or [])


def _comparable(resource: Mapping[str, Any]) -> object:
    """A resource state as a change is judged: every secret alike, dependencies by their members, no time of the last write, no positions.

    Every write encrypts each secret again under a fresh nonce and lists
    dependencies in a fresh order, so neither is a change; a secret whose
    value alone changed is not seen either, since the file holds no value.
    Where the program declared the resource (`pulumi_engine.POSITIONS`) is no
    change of it. `id` and `outputs` are what the resource is, and are
    compared. So is `created`, which the engine sets only where it makes or
    imports the resource.
    """

    def blind(value: object) -> object:
        if pulumi_engine.is_secret(value):
            return pulumi_engine.SECRET_SIGNATURE
        if isinstance(value, dict):
            return {key: blind(item) for key, item in cast('dict[str, object]', value).items()}
        if isinstance(value, list):
            return [blind(item) for item in cast('list[object]', value)]
        return value

    state = {key: value for key, value in resource.items() if key not in {'modified'} | pulumi_engine.POSITIONS}
    return blind(dict(dependency_sets.by_members(state)))


def difference(before: Mapping[str, Any] | None, after: Mapping[str, Any]) -> Difference:
    """What `after` records differently from `before`, by URN; `before` None is a stack `main` holds no checkpoint of."""
    old = {str(resource.get('urn')): resource for resource in _latest(before, 'resources')}
    new = {str(resource.get('urn')): resource for resource in _latest(after, 'resources')}

    def id_of(resource: Mapping[str, Any]) -> str | None:
        found = resource.get('id')
        return str(found) if found else None

    changed = tuple(
        Moved(urn, id_of(old[urn]), id_of(new[urn]))
        for urn in new
        if urn in old and _comparable(old[urn]) != _comparable(new[urn])
    )
    pending = tuple(
        f'{operation.get("type", "?")} {cast("dict[str, Any]", operation.get("resource") or {}).get("urn", "?")}'
        for operation in _latest(after, 'pending_operations')
    )
    return Difference(
        created=tuple((urn, id_of(resource)) for urn, resource in new.items() if urn not in old),
        deleted=tuple((urn, id_of(resource)) for urn, resource in old.items() if urn not in new),
        changed=changed,
        count_before=len(old),
        count_after=len(new),
        pending=pending,
    )


def _date(document: Mapping[str, Any]) -> str:
    """The UTC date of the checkpoint's last write, from its manifest; the manifest's own text where it is no timestamp."""
    latest = cast('dict[str, Any]', cast('dict[str, Any]', document.get('checkpoint') or {}).get('latest') or {})
    written = str(cast('dict[str, Any]', latest.get('manifest') or {}).get('time', ''))
    try:
        return dt.datetime.fromisoformat(written).astimezone(dt.UTC).date().isoformat()
    except ValueError:
        return written or 'an unrecorded time'


@dataclass(frozen=True)
class Swept:
    """One string the sweep searched `main`'s tree for, and what it found."""

    needle: str
    found: int
    #: Which checkpoint holds it, the control the search fires on.
    held_by: str


def _live(stack: str, command: str | None, status: int | None, change: Difference) -> str:
    lines = [
        f'$ operator-stack {stack} {command}'
        if command is not None
        else f'# written by a run of {stack} that `land` does not name',
        *([f'exit {status}'] if status is not None else []),
        *(f'created  {urn}' + (f'  {id_}' if id_ else '') for urn, id_ in change.created),
        *(f'deleted  {urn}' + (f'  {id_}' if id_ else '') for urn, id_ in change.deleted),
        *(
            f'changed  {moved.urn}' + (f'  {moved.before} -> {moved.after}' if moved.before != moved.after else '')
            for moved in change.changed
        ),
        f'resources: {change.count_after} (main holds {change.count_before})',
        f'pending operations: {"; ".join(change.pending) if change.pending else "none"}',
    ]
    return '\n'.join(['```', *lines, '```'])


def _sweep(swept: Sequence[Swept], read: int, *, left: bool) -> str:
    what = (
        'Each resource id that left the state'
        if left
        else 'No resource id left the state, so each one the change names instead, or its URN where it has none'
    )
    items = [
        f'- `{re.escape(item.needle)}`: in {item.found} files. Control: "{item.needle}", which {item.held_by} holds.'
        for item in swept
    ]
    return '\n'.join(
        [
            f"{what}, searched for literally (`git grep -F`) in main's tracked tree outside "
            f'`{stack_environment.CHECKPOINTS}/`, {read} files read.',
            '',
            *items,
        ]
    )


def _needles(change: Difference, path: str) -> list[tuple[str, str]]:
    """What the sweep searches `main`'s tree for, each with the checkpoint that holds it.

    Each resource id that left the state; where none did, each id the change
    names; where it names none, each URN it names; and where it names no
    resource, the checkpoint's own path.
    """
    if change.left:
        return [(id_, "main's checkpoint") for id_ in change.left]
    ids = [id_ for _, id_ in change.created] + [moved.after for moved in change.changed]
    named = [(id_, 'the new checkpoint') for id_ in dict.fromkeys(ids) if id_ is not None]
    if named:
        return named
    urns = [(urn, 'the new checkpoint') for urn, _ in change.created]
    urns += [(moved.urn, 'the new checkpoint') for moved in change.changed]
    urns += [(urn, "main's checkpoint") for urn, _ in change.deleted]
    return urns or [(path, 'the change')]


def describe(
    stack: str,
    issue: int,
    *,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    path: str,
    command: str | None,
    status: int | None,
    sweep: Callable[[str], tuple[int, int]],
) -> tuple[str, str]:
    """The title and the description of the landing of `after` over `before`, for ledger issue `issue`.

    `path` is the checkpoint's, relative to the checkout.
    `command` is the driver's command that wrote it, and `status` its exit;
    either None where they are not known. `sweep` searches `main`'s tree for
    a string, answering how many files hold it and how many were read.
    """
    change = difference(before, after)
    title = f'checkpoints: {stack} records {command or "a write"} of {_date(after)}'
    swept: list[Swept] = []
    read = 0
    for needle, held in _needles(change, path):
        found, read = sweep(needle)
        swept.append(Swept(needle, found, held))
    body = '\n'.join(
        [
            f'Refs {dispatch_forge.LEDGER}#{issue}',
            '',
            f'## {prbody.Section.LIVE}',
            '',
            _live(stack, command, status, change),
            '',
            f'## {prbody.Section.FAILS_WITHOUT}',
            '',
            f"{prbody.NO_TEST} a checkpoint is the stack's state, not code; the driver's checks ran over it before "
            'the push.',
            '',
            f'## {prbody.Section.SWEEP}',
            '',
            _sweep(swept, read, left=bool(change.left)),
            '',
            f'## {prbody.Section.GATE}',
            '',
            "Data file only: the driver's checks passed (no secret in the clear, every property the engine marks "
            'secret is ciphertext, no stray file).',
            '',
        ]
    )
    return title, body


# --------------------------------------------------------------------------
# The landing.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Landed:
    """A checkpoint that is landing: its branch, its commit on the forge, and its pull request."""

    stack: str
    branch: str
    commit: str
    url: str
    issue: int

    def __str__(self) -> str:
        return (
            f'the {self.stack} checkpoint is landing: branch {self.branch} at {self.commit}, {self.url}, '
            f'Refs {dispatch_forge.LEDGER}#{self.issue}. main records it once that pull request merges '
            f'(dispatch.md §2.1, §3); until then every run of {self.stack} that can write refuses, and plan names '
            'the landing.'
        )


@dataclass
class Landing:
    """The landing of one committed stack's checkpoint, from one checkout."""

    stack: str
    checkout: Path
    vcs: Vcs
    forge: Forge = field(default_factory=Gh)

    @property
    def branch(self) -> str:
        return stack_environment.landing_branch(self.stack)

    def _land_command(self, issue: int | None) -> str:
        return f'`operator-stack {self.stack} land --issue {issue if issue is not None else "N"}`'

    def _paths(self, main: str) -> list[str]:
        """The checkpoint, and `meta.yaml` where `main` lacks it or holds other bytes, each where the working copy differs from `main`."""
        found = stack_environment.checkpoint(self.checkout, self.stack)
        if found is None:
            return []
        relative = found.relative_to(self.checkout).as_posix()
        if self.vcs.read(main, relative) == found.read_bytes():
            return []
        meta = self.checkout / META
        travels = meta.is_file() and self.vcs.read(main, META) != meta.read_bytes()
        return [relative, *([META] if travels else [])]

    def standing(self, main: str, issue: int | None, *, unchecked: bool) -> str | None:
        """The landing that stands, as the sentence naming it and what clears it; None where none does.

        In order: a local bookmark the forge does not hold at the same
        commit, an earlier run's landing that has not reached the forge; the
        forge's branch, an earlier run's landing whose pull request is open,
        from this workstation or any other; and a working copy whose
        checkpoint differs from `main`'s with neither, a run stopped between
        its write and its landing. The last does not stand where `unchecked`,
        the record of a write whose checks failed or never ran: that
        record's remedy is a write, which checks the file again and lands
        what passes.
        """
        local = self.vcs.bookmark(self.branch)
        on_forge = self.vcs.on_forge(self.branch)
        if local is not None and local.commit != on_forge:
            return (
                f"an earlier run's landing ({local.commit}) is on the bookmark {self.branch} and not on the forge: "
                f'{self._land_command(issue)}'
            )
        if on_forge is not None:
            return (
                f'the checkpoint of an earlier run is landing on {self.branch} ({self._pull_request_named()}): '
                'merge it, fetch, rebase @ onto main, and run again'
            )
        if not unchecked and self._paths(main):
            return f'the working copy holds a checkpoint main does not: {self._land_command(issue)}'
        return None

    def _pull_request_named(self) -> str:
        """The open pull request from the branch, or the branch where `gh` cannot say."""
        try:
            url = self.forge.pull_request_from(self.branch)
        except dispatch_forge.ForgeError:
            url = None
        return url or f'no open pull request found from {self.branch}'

    def require_ready(self, main: str, issue: int) -> None:
        """Refuse, before anything is applied, a write whose checkpoint could not land.

        The issue is open on the ledger, which also proves `gh` reaches it;
        the account `gh` runs as may push to the code repository; and a dry
        run of `main` pushed to the landing's branch passes, which proves the
        push's credentials on the remote as its URL names it.
        """
        log.info('checking that a checkpoint of %s could land: the ledger, the push rights, a dry-run push', self.stack)
        try:
            if not self.forge.issue_open(issue):
                raise manual_run.CheckRefused(
                    f'{dispatch_forge.LEDGER}#{issue} is not open: a landing belongs to the open issue its run is made '
                    'under'
                )
            if not self.forge.can_push():
                raise manual_run.CheckRefused(
                    f'the account `gh` runs as cannot push to {dispatch_forge.CODE}, so the checkpoint could not '
                    'land: `gh auth status` names it'
                )
        except dispatch_forge.ForgeError as exc:
            raise manual_run.CheckRefused(f'the forge cannot be read, so the checkpoint could not land: {exc}') from exc
        try:
            self.vcs.push_allowed(main, self.branch)
        except VcsError as exc:
            raise manual_run.CheckRefused(f'the checkpoint could not be pushed to {self.branch}: {exc}') from exc

    def publish(self, main: str, issue: int, *, command: str | None, status: int | None) -> Landed | None:
        """Land what a checked write left in the working copy; None where it holds `main`'s checkpoint.

        Raises `NotLanded` naming what stands and how it lands.
        """
        try:
            with self.vcs.alone():
                return self._publish(main, issue, command=command, status=status)
        except VcsError as exc:
            # The lock could not be taken; `_publish` raises none.
            raise self._uncommitted(issue, str(exc)) from exc

    def _publish(self, main: str, issue: int, *, command: str | None, status: int | None) -> Landed | None:
        try:
            paths = self._paths(main)
            theirs = self.vcs.bookmark(self.branch) if paths else None
            if theirs is not None and self._differs(main, theirs):
                raise self._raced(None, theirs.commit, issue)
        except VcsError as exc:
            raise self._uncommitted(issue, str(exc)) from exc
        if not paths:
            log.info("the %s checkpoint is main's; nothing to land", self.stack)
            return None
        log.info('committing the %s checkpoint on main (%s) as the bookmark %s', self.stack, main[:12], self.branch)
        try:
            commit = self._commit(main, issue, paths, command=command, status=status)
        except (VcsError, ValueError) as exc:
            raise self._uncommitted(issue, str(exc)) from exc
        return self._send(commit, issue)

    def land(self, main: str, issue: int, *, check: Callable[[], None]) -> Landed | None:
        """Finish a landing: commit what the working copy holds where no commit is made, push it, open its pull request.

        Idempotent: a commit on the bookmark is pushed where the forge lacks
        it, a pull request is opened where none is, and an open one is named.
        `check` runs the post-write checks again over the working copy, and
        is called before anything is published.
        """
        with self.vcs.alone():
            return self._land(main, issue, check=check)

    def _land(self, main: str, issue: int, *, check: Callable[[], None]) -> Landed | None:
        local = self.vcs.bookmark(self.branch)
        on_forge = self.vcs.on_forge(self.branch)
        path = stack_environment.checkpoint(self.checkout, self.stack)
        if local is None:
            if on_forge is not None:
                raise Refused(
                    f'{self.branch} on the forge holds the landing of another run ({self._pull_request_named()}), '
                    'and no bookmark here does: land it there, or merge it, fetch, rebase @ onto main, and run again'
                )
            paths = self._paths(main)
            if not paths:
                log.info("the %s checkpoint is main's; nothing to land", self.stack)
                return None
            self.require_ready(main, issue)
            check()
            log.info('committing the %s checkpoint on main (%s) as the bookmark %s', self.stack, main[:12], self.branch)
            try:
                local = self._commit(main, issue, paths, command=None, status=None)
            except (VcsError, ValueError) as exc:
                raise self._uncommitted(issue, str(exc)) from exc
        elif on_forge in (None, local.commit) and self._differs(main, local):
            raise self._raced(None, local.commit, issue)
        elif on_forge is None:
            if path is None:
                # The stack's first landing, and `@` has moved off what it was committed from.
                fileset = f'root-glob:{stack_environment.CHECKPOINTS}/.pulumi/stacks/*/{self.stack}.json'
                raise self._not_here(local, fileset)
            relative = path.relative_to(self.checkout).as_posix()
            if self.vcs.read(main, relative) != self.vcs.read(f'{local.commit}^', relative):
                raise Refused(
                    f"main's {self.stack} checkpoint has moved since the commit on the bookmark {self.branch} was made, "
                    f'so that commit cannot merge. Take the bookmark off it (`jj bookmark delete {self.branch}`), which '
                    f'leaves the commit {local.commit} reachable by its id. {reconcile(relative)} Where the side kept '
                    "is that commit's, `land` commits it on main"
                )
            if self.vcs.read(local.commit, relative) != path.read_bytes():
                raise self._not_here(local, relative)
            self.require_ready(main, issue)
            check()
        return self._send(local, issue)

    def _not_here(self, landing: Commit, checkpoint: str) -> Refused:
        """The refusal of a `landing` whose checkpoint, the fileset `checkpoint`, the working copy does not hold."""
        bring = ('jj', 'restore', '--from', landing.commit, checkpoint)
        return Refused(
            f'the bookmark {self.branch} holds a {self.stack} checkpoint the working copy does not, so the checks '
            f'cannot be run over it: bring it into the working copy ({manual_run.spelled(bring)}), and land again'
        )

    def _differs(self, main: str, landing: Commit) -> bool:
        """Whether the working copy holds a checkpoint that is neither `main`'s nor the one `landing` carries: another run's."""
        paths = self._paths(main)
        return bool(paths) and self.vcs.read(landing.commit, paths[0]) != (self.checkout / paths[0]).read_bytes()

    def _commit(
        self, main: str, issue: int, paths: Sequence[str], *, command: str | None, status: int | None
    ) -> Commit:
        checkpoint = paths[0]
        before = self.vcs.read(main, checkpoint)
        title, body = describe(
            self.stack,
            issue,
            before=cast('dict[str, Any]', json.loads(before)) if before is not None else None,
            after=cast('dict[str, Any]', json.loads((self.checkout / checkpoint).read_bytes())),
            path=checkpoint,
            command=command,
            status=status,
            sweep=lambda needle: self.vcs.grep(main, needle, outside=stack_environment.CHECKPOINTS),
        )
        return self.vcs.commit(main, paths, f'{title}\n\n{body}', bookmark=self.branch)

    def _send(self, commit: Commit, issue: int) -> Landed:
        """Push `commit` where the forge lacks it, read the forge's head back, and open its pull request or name the open one."""
        try:
            on_forge = self.vcs.on_forge(self.branch)
            if on_forge is None:
                log.info('pushing %s to the forge', self.branch)
                try:
                    self.vcs.push(self.branch)
                except VcsError as exc:
                    raced = self.vcs.on_forge(self.branch)
                    if raced is not None and raced != commit.commit:
                        raise self._raced(commit, raced, issue) from exc
                    raise
                on_forge = self.vcs.on_forge(self.branch)
            if on_forge != commit.commit:
                if on_forge is not None:
                    raise self._raced(commit, on_forge, issue)
                raise VcsError(f'the forge holds no {self.branch} after the push')
            url = self.forge.pull_request_from(self.branch)
            if url is None:
                url = self._open(commit, issue)
        except (VcsError, dispatch_forge.ForgeError) as exc:
            raise NotLanded(
                f'the {self.stack} checkpoint is committed as {commit.change} ({commit.commit}) on the bookmark '
                f'{self.branch} and has not landed: {exc}. {self._land_command(issue)} pushes it and opens its pull '
                'request.'
            ) from exc
        return Landed(self.stack, self.branch, commit.commit, url, issue)

    def _open(self, commit: Commit, issue: int) -> str:
        message = self.vcs.message(commit.commit)
        title, _, body = message.partition('\n')
        body = body.strip() + '\n'
        problems = prbody.lint(body, issue=issue, closes=False)
        if problems:
            raise VcsError(f"the commit's message is not a pull request's description: {'; '.join(problems)}")
        log.info('opening the pull request of %s', self.branch)
        with tempfile.TemporaryDirectory(prefix='operator-stack-landing-') as directory:
            written = Path(directory) / 'body.md'
            _ = written.write_text(body)
            return self.forge.open_pull_request(branch=self.branch, title=title.strip(), body=written)

    def _raced(self, commit: Commit | None, theirs: str, issue: int) -> NotLanded:
        """The refusal of a run whose checkpoint is not the one landing, `theirs`; `commit` None where it made no commit."""
        path = stack_environment.checkpoint(self.checkout, self.stack)
        relative = path.relative_to(self.checkout).as_posix() if path is not None else 'the checkpoint'
        where, stands = (
            ('the bookmark', "This run's checkpoint stands in the working copy's @ and nowhere else")
            if commit is None
            else ("the forge's", f'This run is committed as {commit.change} ({commit.commit})')
        )
        return NotLanded(
            f"{where} {self.branch} holds another run's commit {theirs} ({self._pull_request_named()}): two "
            f'runs started from one base. {stands}. The rest waits until that commit has landed. '
            f'{reconcile(relative)} Ledger: {dispatch_forge.LEDGER}#{issue}.'
        )

    def _uncommitted(self, issue: int, cause: str) -> NotLanded:
        return NotLanded(
            f"the {self.stack} checkpoint stands in the working copy's @ and nowhere else: {cause}. "
            f'{self._land_command(issue)}'
        )
