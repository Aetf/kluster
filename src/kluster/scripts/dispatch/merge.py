"""The queue at `main`: what puts a pull request in it, what may land from it, and the end of a merged one's dispatch.

`dispatch merge <pr> <head>` posts a ready record, the holder's word that the
head was reviewed and may land (`ready`), and puts `forge.QUEUE` on the pull
request, the label last (`queue`). `dispatch land` — and `--land` on
`dispatch merge`, for that pull request — lands what carries it, whoever
queued it (`train`); dispatch.md §2.1 gives both commands.

**What may land** is one function, `check`, over the forge, the ledger and the
ready record. `queue` asks it before it writes anything, and a lander asks it
of each member at every round and once more right before `main` moves, so
nothing that stood only when the record was posted decides.

**What lands is an exact rebase of the reviewed commits**: the same number of
them, giving the tree that the reviewed ones give on what they stand on now
(`Repository.base`). A branch that holds anything else does not land, a fold
that no review names among it. Where the branch is built on another pull
request, the commits after that one's reviewed head are its own, and the
record names both (`built_on`); it waits for that one, and goes back to its
agent where that one landed as another change (`parted`).

**A bump is a pull request of Renovate's that no live dispatch names and that
holds no commit of anybody else** (`strangers`). Its ready record stands on the
pull request itself (`Thread`), any review there that names the head is its
review, and nothing of its description is read, which is a stranger's text
(dispatch.md §1). Its merge ends nothing, so its close-out is the label coming
off.

**The close-out** (`close_out`) makes each of its writes only where it is not
made already, so any session finishes one that stopped. What it removes from a
disk is what this machine has, and never what holds work that has not landed.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, Self, cast

from . import claim, hooks, ledger, prbody, products, ready, record
from .brief import FrontMatter
from .forge import (
    ACTIONS,
    CODE,
    GITHUB,
    LEDGER,
    MAIN,
    MERGED,
    QUEUE,
    Comment,
    ForgeError,
    PullForge,
    PullRequest,
    Wait,
    run_local,
    said,
)
from .gates.tags import AT
from .prcheck import Dispatched, NotOpened, dispatched
from .ready import FULL_SHA, Ready, Word
from .record import Event, Record, RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: The fewest leading characters of a head a review may name it by.
SHORT_SHA = 12
#: A review comment's first line (dispatch.md §3): a heading whose text is `Review` and then `(`, `:` or a dash, or
#: the end of the line, as `## Review (round 2)`, `## Review: style` or `## Review — head …`; `## Review answers`
#: is none. `harvest` reads a review by it too.
REVIEW_HEADING = re.compile(r'\A#{1,6}[ \t]+Review[ \t]*(?:[(:\-–—]|$)', re.M)
#: A commit a comment names, by twelve characters or more.
_SHA = re.compile(r'(?<![0-9a-f])[0-9a-f]{12,40}(?![0-9a-f])')
#: What the comment on an issue left open says before what remains.
REMAINS = 'What remains:'
#: The file a landing locks (`Jj.alone`), in a directory where neither `jj` nor `git` tracks anything.
LOCK = 'kluster-dispatch-merge.lock'
#: Advisory status of the current lock holder, written beside `LOCK` as single-line JSON (`Holder`).
HOLDER = 'kluster-dispatch-merge.holder'
#: The file an approval prompt locks (`Jj.asking`), independent of `LOCK` so deploy watchers never wait on a landing.
LOCK_ASK = 'kluster-dispatch-ask.lock'
#: Approval issues recorded on this machine, keyed by their opening line (`Jj.asking`), beside `LOCK_ASK`.
ASKED = 'kluster-dispatch-ask.json'
#: Most recent entries kept in `ASKED`: bounds the file over the repository's life.
_MAX_ASKED = 64
#: Sentinel distinct from every `Holder | None` value, so the first contention always logs.
_UNSEEN = object()
#: Where the rules of a landing are in the repository: this package with all below it, and beside it what names the
#: labels, the account and the marker by which a hold, a bump and the alert of a failed deploy are told on the forge.
PACKAGE = 'src/kluster/scripts/dispatch'
BESIDE = ('src/kluster/conventions/forge.py', 'src/kluster/scripts/alert.py')
#: A commit's id and its change id, in `git log --format=raw`, whose message lines alone are indented.
_COMMIT = re.compile(r'^commit ([0-9a-f]{40})', re.M)
_CHANGE = re.compile(r'^change-id (\S+)', re.M)
#: The lines of a commit a rebase does not carry over: its tree and its parents, and a signature, which signs them.
_REBASED = re.compile(r'(?m)^(?:tree|parent|gpgsig|gpgsig-sha256) .*\n(?: .*\n)*')
#: What a user or a repository can set that changes what `git merge-tree` gives, each at git's own default, so that
#: every machine builds the same trees.
AS_GIT_SHIPS = tuple(
    word
    for setting in (
        'merge.renames=true',
        'merge.directoryRenames=conflict',
        'merge.renameLimit=7000',
        'merge.renormalize=false',
    )
    for word in ('-c', setting)
)


def rules() -> dict[str, str]:
    """The rules this process judges by: git's id of each module of `PACKAGE` and `BESIDE`, by its path, as on disk.

    Read as a command starts, they are what it loaded. Later the checkout may
    have been moved under it.
    """
    root = Path(__file__).parents[4]
    modules = [*(root / PACKAGE).rglob('*.py'), *(root / path for path in BESIDE)]
    read = {str(module.relative_to(root)): module.read_bytes() for module in modules}
    return {path: hashlib.sha1(b'blob %d\0' % len(text) + text).hexdigest() for path, text in read.items()}


class StackUntold(Exception):
    """Nothing says where a branch's own commits begin, though it holds another pull request's."""


class NoWord(ValueError):
    """Previews to go past, or a step of `physical`, named with no operator's word on them; nothing was read or changed."""


@dataclass(frozen=True)
class Asked:
    """A pull request `dispatch merge` is given to queue, with what its ready record says of it."""

    number: int
    #: The full SHA of the head the latest report of the agent that opened it names.
    head: str
    #: What is left of an issue its merge leaves open.
    remains: str | None = None
    word: Word | None = None

    @classmethod
    def of(
        cls,
        number: int,
        head: str,
        *,
        remains: str | None = None,
        operator_word: str | None = None,
        past: Collection[str] = (),
        step: str | None = None,
    ) -> Self:
        """The pull request as a command line gives it.

        Raises `WordRefused` for a blank word, and `NoWord` for previews or a
        step named with none.
        """
        claim.refuse_blank_word(operator_word)
        if operator_word is None and (past or step is not None):
            named = ', '.join(past) or 'a step of `physical`'
            raise NoWord(f"{named} is named with no operator's word on it: quote it with `--operator-word`")
        word = Word(operator_word, frozenset(past), step) if operator_word is not None else None
        return cls(number, head, remains, word)


class MergeForge(PullForge, Protocol):
    """The forge, with what judging a pull request and ending its dispatch take."""

    def close(self, number: int, comment: str) -> None:
        """Close a ledger issue, once `comment` stands on it, which a call that stopped before may have posted."""
        ...

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        """Each comment on a pull request updated `since` then, whoever wrote it: the pull request, and the body."""
        ...

    def tell(self, repository: str, number: int, body: str) -> str:
        """Comment on an issue or a pull request of `repository`; the comment's URL."""
        ...

    def accounts(self, commit: str) -> tuple[str, str]:
        """The logins of the author and the committer of `commit`, each empty where the forge knows no account of theirs."""
        ...

    def label_pull(self, number: int, label: str) -> None:
        """Put `label` on pull request `number`: no event where it is on already."""
        ...

    def unlabel_pull(self, number: int, label: str) -> None:
        """Take `label` off pull request `number`; a `ForgeError` where it is not on."""
        ...


@dataclass(frozen=True)
class Holder:
    """Who holds the landing lock on this machine, and what it is doing or waiting for."""

    pid: int
    session: str
    #: The pull request the holder was asked for; None for a queue-wide landing.
    pull: int | None = None
    #: Current phase or wait condition of the holder.
    waiting: str = ''

    def describe(self) -> str:
        scope = f'for #{self.pull}' if self.pull is not None else 'for the queue'
        phase = f': {self.waiting}' if self.waiting else ''
        return f'pid {self.pid}, session {self.session}, {scope}{phase}'


def _alive(pid: int) -> bool:
    """Whether a process with `pid` exists on this machine."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def _read_holder(path: Path) -> Holder | None:
    """Read and validate `Holder` from `path`; None if missing, unreadable, malformed, or dead."""
    try:
        raw: object = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, object], raw)
    pid = data.get('pid')
    session = data.get('session')
    pull = data.get('pull')
    waiting = data.get('waiting')
    if (
        not isinstance(pid, int)
        or isinstance(pid, bool)
        or pid <= 0
        or not isinstance(session, str)
        or (pull is not None and (not isinstance(pull, int) or isinstance(pull, bool)))
        or not isinstance(waiting, str)
    ):
        return None
    if not _alive(pid):
        return None
    return Holder(pid=pid, session=session, pull=pull, waiting=waiting)


def _write_holder(path: Path, holder: Holder) -> None:
    """Atomically write `holder` as single-line UTF-8 JSON to `path`, logging a warning on failure."""
    payload = (
        json.dumps({'pid': holder.pid, 'session': holder.session, 'pull': holder.pull, 'waiting': holder.waiting})
        + '\n'
    )
    staging = path.with_name(f'{path.name}.new')
    try:
        _ = staging.write_text(payload, encoding='utf-8')
        os.replace(staging, path)
    except OSError as exc:
        log.warning('could not update lock holder status at %s: %s', path, exc)


def _read_asked(path: Path) -> dict[str, int]:
    """Read `{opening: issue_number}` from `path`; empty if missing, unreadable, or malformed."""
    try:
        raw: object = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    data = cast(dict[object, object], raw)
    return {
        key: value
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool) and value > 0
    }


def _write_asked(path: Path, recorded: Mapping[str, int]) -> None:
    """Atomically write the most recent `_MAX_ASKED` entries of `recorded` to `path`, logging on failure."""
    trimmed = dict(list(recorded.items())[-_MAX_ASKED:])
    payload = json.dumps(trimmed) + '\n'
    staging = path.with_name(f'{path.name}.new')
    try:
        _ = staging.write_text(payload, encoding='utf-8')
        os.replace(staging, path)
    except OSError as exc:
        log.warning('could not update approval prompt record at %s: %s', path, exc)


class Repository(Protocol):
    """The `jj` repository the dispatcher's checkout and every workspace share."""

    #: The root of the checkout the dispatcher runs in.
    @property
    def root(self) -> Path: ...

    def alone(
        self,
        session: str,
        *,
        pull: int | None = None,
        wait: Wait | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> AbstractContextManager[Callable[[str], None] | None]:
        """Hold off every other landing on this machine, in any workspace of the repository, waiting for one that runs.

        Yields a callback that updates the holder's current phase while the lock
        is held, or None when `stop` returns True before the lock is acquired or
        when a queue-wide landing (`pull is None`) finds another live queue-wide
        landing already holding the lock.
        """
        ...

    def asking(self) -> AbstractContextManager[dict[str, int]]:
        """Serialize approval prompting on this machine, independent of `alone`, yielding the local `{opening: issue}` map.

        Updates made to the yielded mapping are written atomically before the
        lock is released.
        """
        ...

    def fetch(self) -> None:
        """Fetch from the forge, once the commits `main` does not contain are logged (dispatch.md §1.2)."""
        ...

    def have(self, commit: str) -> None:
        """Bring `commit` into the store from the forge where it is not in it, though no branch names it."""
        ...

    def main(self) -> str:
        """The forge's `main`, as the last fetch left it here."""
        ...

    def rules(self, commit: str) -> dict[str, str]:
        """The rules `commit` holds, as `rules` gives those of this process."""
        ...

    def contains(self, commit: str, ancestor: str) -> bool:
        """Whether `ancestor` is `commit` or below it."""
        ...

    def forked_at(self, commit: str, main: str) -> datetime:
        """When the commit was committed at which `commit` leaves `main`."""
        ...

    def own(self, head: str, start: str) -> list[str]:
        """The commits of `head` that `start` does not hold, the lowest first.

        `start` is the head of the pull request that `head` is built on, or
        the forge's `main` where it is built on that alone.

        Raises `NotLinear` where one of them is a merge.
        """
        ...

    def rebuild(self, commits: Collection[str], onto: str) -> str | None:
        """`commits`, the lowest first, rebased onto `onto`: the last of them; None where one conflicts there.

        A commit keeps its author, its committer, both their dates, its
        message and `jj`'s change id, and takes the tree of a three-way merge
        and the parent below it. It loses a signature, which signs both. So
        the same commits on the same `onto` have the same ids, whoever
        rebuilds them. Whether a commit conflicts is `git merge-tree`'s
        answer. Nothing of the checkout or of its bookmarks moves.
        """
        ...

    def base(self, head: str, start: str, there: str) -> str | None:
        """What the own commits of `head` after `start` stand on at `there`; None where `there` is no exact rebase of them.

        It is one where the same number of commits up to it, rebuilt on what
        those stand on, give its tree.
        """
        ...

    def held_by(self, head: str, start: str, branch: str, main: str) -> list[str]:
        """The branches on the forge, `main` and others than `branch`, that hold a commit of `head`'s own, and not `head`.

        A commit is told by its change id, which a rebase keeps. A branch that
        holds `head` too is stacked on it.
        """
        ...

    def push(self, moves: Mapping[str, tuple[str, str]]) -> None:
        """Move each branch on the forge from the first commit beside it to the second, all of them or none.

        A `ForgeError` where one of them is at another commit by then.
        """
        ...

    def workspaces(self) -> list[str]: ...

    def workspace_root(self, name: str) -> Path: ...

    def stands_on(self, name: str) -> str | None:
        """The commit the workspace `name` stands on; None where it holds an edit beside it, or stands on several.

        Its files as they are on disk are read into its `@` first.
        """
        ...

    def forget(self, name: str) -> None: ...


class NotLinear(ValueError):
    """The commits of a branch hold a merge, which no rebase carries."""


def _symbol(name: str) -> str:
    """`name` as a `jj` revset string literal, which no character in a name can break out of."""
    return '"' + name.replace('\\', '\\\\').replace('"', '\\"') + '"'


@dataclass(frozen=True)
class Jj:
    """`Repository` through the `jj` and `git` on `PATH`, run in the checkout at `root`, which `jj` colocates.

    What lands is built, compared and pushed with `git` alone, which reads a
    commit no branch names, as `jj` does not. `jj` takes in what was pushed at
    its next command: a bookmark that stood where its branch did follows it,
    and so does what stands on it, by the change ids. The workspaces are listed
    by `hooks.Jj`, which reads the store without snapshotting a working copy.
    """

    root: Path
    #: How long one call may take; a fetch or a push is network work.
    timeout: float = 300

    def _run(self, *args: str, program: str = 'jj', answers: Collection[int] = (0,)) -> str:
        return run_local([program, *args], self.root, timeout=self.timeout, answers=answers)

    def _git(self, *args: str, answers: Collection[int] = (0,)) -> str:
        return self._run(*args, program='git', answers=answers)

    @contextmanager
    def alone(
        self,
        session: str,
        *,
        pull: int | None = None,
        wait: Wait | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> Generator[Callable[[str], None] | None]:
        # The kernel drops the lock with the process that holds it.
        root = Path(self._run('git', 'root').strip())
        lock_path = root / LOCK
        holder_path = root / HOLDER
        timing = wait if wait is not None else Wait()
        with lock_path.open('a') as held:
            last: object = _UNSEEN
            while True:
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    current = _read_holder(holder_path)
                    if pull is None and current is not None and current.pull is None:
                        log.info(
                            'another queue-wide landing on this machine already holds %s (%s); exiting',
                            lock_path,
                            current.describe(),
                        )
                        yield None
                        return
                    if current != last:
                        if current is not None:
                            log.info(
                                'another landing on this machine holds %s (%s); waiting',
                                lock_path,
                                current.describe(),
                            )
                        else:
                            log.info(
                                'another landing on this machine holds %s (holder details unavailable); '
                                'waiting for it to end',
                                lock_path,
                            )
                        last = current
                    timing.sleep(timing.poll)
                    if stop is not None and stop():
                        yield None
                        return
            state = Holder(pid=os.getpid(), session=session, pull=pull, waiting='reading the queue')

            def note(waiting: str) -> None:
                nonlocal state
                if waiting != state.waiting:
                    state = replace(state, waiting=waiting)
                    _write_holder(holder_path, state)

            try:
                _write_holder(holder_path, state)
                yield note
            finally:
                try:
                    holder_path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning('could not remove lock holder status at %s: %s', holder_path, exc)

    @contextmanager
    def asking(self) -> Generator[dict[str, int]]:
        # The kernel drops the lock with the process that holds it.
        root = Path(self._run('git', 'root').strip())
        lock_path = root / LOCK_ASK
        record_path = root / ASKED
        with lock_path.open('a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            recorded = _read_asked(record_path)
            before = dict(recorded)
            try:
                yield recorded
            finally:
                if recorded != before:
                    _write_asked(record_path, recorded)

    def fetch(self) -> None:
        unmerged = self._run('log', '-r', 'mutable() & ~::main & ~empty()', '--no-graph', '-T', 'builtin_log_oneline')
        log.info('the commits main does not contain, before the fetch:\n%s', unmerged.rstrip() or '  none')
        _ = self._run('git', 'fetch')

    def have(self, commit: str) -> None:
        try:
            _ = self._git('cat-file', '-e', f'{commit}^{{commit}}')
        except ForgeError:
            log.info('fetching %s, which no branch here names', commit[:12])
            _ = self._git('fetch', '--no-tags', '--no-write-fetch-head', 'origin', commit)

    def main(self) -> str:
        return self._run('log', '-r', f'{MAIN}@origin', '--no-graph', '-T', 'commit_id').strip()

    def rules(self, commit: str) -> dict[str, str]:
        shape = '--format=%(objectname) %(path)'
        listed = self._git('ls-tree', '-r', '--full-tree', shape, commit, PACKAGE, *BESIDE)
        held = (line.split(' ', 1) for line in listed.splitlines())
        return {path: blob for blob, path in held if path.endswith('.py')}

    def contains(self, commit: str, ancestor: str) -> bool:
        return self._git('merge-base', ancestor, commit, answers=(0, 1)).strip() == ancestor

    def forked_at(self, commit: str, main: str) -> datetime:
        fork = self._git('merge-base', main, commit).strip()
        return datetime.fromtimestamp(int(self._git('show', '-s', '--format=%ct', fork)), UTC)

    def own(self, head: str, start: str) -> list[str]:
        listed = self._git('rev-list', '--reverse', '--parents', head, f'^{start}').splitlines()
        commits = [line.split() for line in listed]
        merge = next((commit for commit, *parents in commits if len(parents) != 1), None)
        if merge is not None:
            raise NotLinear(f'{merge}, under {head}, is a merge commit')
        return [commit for commit, _ in commits]

    def rebuild(self, commits: Collection[str], onto: str) -> str | None:
        for commit in commits:
            # It exits 1 where the merge conflicts.
            merged = self._git(
                *AS_GIT_SHIPS,
                'merge-tree',
                '--write-tree',
                f'--merge-base={commit}^',
                onto,
                commit,
                answers=(0, 1),
            )
            tree, _, conflicts = merged.partition('\n')
            if conflicts:
                return None
            headers, _, message = self._git('cat-file', 'commit', commit).partition('\n\n')
            kept = _REBASED.sub('', f'{headers}\n')
            rebased = f'tree {tree}\nparent {onto}\n{kept}\n{message}'
            onto = run_local(
                ['git', 'hash-object', '-t', 'commit', '-w', '--stdin'], self.root, timeout=self.timeout, stdin=rebased
            ).strip()
        return onto

    def base(self, head: str, start: str, there: str) -> str | None:
        commits = self.own(head, start)
        if not commits:
            return None
        if there == head:
            return self._git('rev-parse', f'{commits[0]}^').strip()
        try:
            on = self._git('rev-parse', '--verify', f'{there}~{len(commits)}').strip()
        except ForgeError:
            return None  # `there` has fewer commits
        rebuilt = self.rebuild(commits, on)
        return on if rebuilt is not None and self._tree(rebuilt) == self._tree(there) else None

    def _tree(self, commit: str) -> str:
        return self._git('rev-parse', f'{commit}^{{tree}}')

    def _changes(self, *revisions: str) -> set[str]:
        """The change id of each commit of `git log`'s `revisions`, or its own id where it carries none."""
        raw = _COMMIT.split(self._git('log', '--format=raw', *revisions))[1:]
        changes = ((commit, _CHANGE.search(rest)) for commit, rest in zip(raw[::2], raw[1::2], strict=True))
        return {found[1] if found is not None else commit for commit, found in changes}

    def held_by(self, head: str, start: str, branch: str, main: str) -> list[str]:
        own, top = self._changes(head, f'^{start}'), self._changes('-1', head)
        others = {MAIN: self._changes(main, f'^{head}')}
        listed = self._git('for-each-ref', '--format=%(objectname) %(refname:lstrip=3)', 'refs/remotes/origin')
        for tip, name in map(str.split, listed.splitlines()):
            if name not in {MAIN, 'HEAD', branch}:
                others[name] = self._changes(tip, f'^{main}')
        return sorted(name for name, held in others.items() if held & own and not held & top)

    def push(self, moves: Mapping[str, tuple[str, str]]) -> None:
        leases = [f'--force-with-lease=refs/heads/{branch}:{was}' for branch, (was, _) in moves.items()]
        refs = [f'{now}:refs/heads/{branch}' for branch, (_, now) in moves.items()]
        _ = self._git('push', '--atomic', *leases, 'origin', *refs)

    def workspaces(self) -> list[str]:
        return hooks.Jj(self.root).workspaces()

    def workspace_root(self, name: str) -> Path:
        return Path(self._run('workspace', 'root', '--name', name).strip())

    def stands_on(self, name: str) -> str | None:
        root = self.workspace_root(name)
        there = replace(self, root=root) if root.is_dir() else self
        if there is not self:
            # What rewrote its commits elsewhere leaves this workspace stale. Bringing it up to date snapshots its
            # files first, and an edit among them leaves the `@` it was made in divergent.
            _ = there._run('workspace', 'update-stale')
        clean = f'parents({_symbol(name)}@ & empty() ~ divergent())'
        parents = there._run('log', '-r', clean, '--no-graph', '-T', 'commit_id ++ "\\n"').split()
        return parents[0] if len(parents) == 1 else None

    def forget(self, name: str) -> None:
        _ = self._run('workspace', 'forget', name)


def own_shas(body: str) -> list[str]:
    """The commits a comment names by twelve characters or more, in order, outside the places it names at another head."""
    return _SHA.findall(AT.sub(' ', body))


def head_read(body: str) -> str | None:
    """The head a review read, as it names it: the first commit it names, whether or not the local store holds it.

    A commit it names after that is only cited, so where the store lacks the
    first, no other stands in for it. None where the review names no commit.
    """
    return next(iter(own_shas(body)), None)


def _read(body: str, head: str) -> bool:
    """Whether `body` is a review comment, and the head it read is `head`."""
    named = head_read(body) if REVIEW_HEADING.match(body.lstrip()) else None
    return named is not None and head.startswith(named)


@dataclass(frozen=True)
class Lower:
    """The pull request a branch is built on, and the head of it after which the branch's own commits begin."""

    number: int
    head: str


def built_on(forge: MergeForge, repository: Repository, pull: PullRequest, head: str, main: str) -> Lower | None:
    """The pull request `pull` is built on at `head`; None where it is built on `main` alone.

    That is the one whose review read the nearest commit below `head`: the
    lower pull request may have been rebased and merged since, and its
    branch deleted, and what still names the head it had is its reviews
    (dispatch.md §3). Raises `StackUntold` where the commits above that one
    are another's in part (`Repository.held_by`), as they are where the branch
    was built on a head of the lower one that no review read. Landed whole,
    they would land that one's too.
    """
    below = repository.own(head, main)[:-1]
    if not below:
        return None
    since = repository.forked_at(head, main)
    log.info("listing the pull requests' comments since %s, for what is under #%d", since.date(), pull.number)
    discussed = forge.discussed(since)
    found = next(
        (
            Lower(number, commit)
            for commit in reversed(below)
            for number in sorted({n for n, body in discussed if n != pull.number and _read(body, commit)})
            if any(c.mine and _read(c.body, commit) for c in forge.pull_request(number).comments)
        ),
        None,
    )
    others = repository.held_by(head, found.head if found is not None else main, pull.branch, main)
    if others:
        raise StackUntold(
            f'{head} holds a commit of {", ".join(others)} that no review of a head it is built on names, so nothing '
            'says where the commits of its own begin: it goes back to the agent that opened it, to be rebased onto '
            'main, or onto the reviewed head of the pull request under it, as a fix cycle (§2 rule 3)'
        )
    return found


def parted(forge: MergeForge, repository: Repository, on: int, start: str, main: str) -> str | None:
    """Why a branch built on `start`, a head of pull request `on`, does not land on what `on` came to; None where it may.

    It may where `on` landed as an exact rebase of `start`, and it waits while `on` is open. `main` may be
    older than that landing.
    """
    lower = forge.pull_request(on)
    if lower.state == 'OPEN':
        return None
    if lower.state == MERGED:
        repository.have(lower.landed)
        if repository.contains(lower.landed, start) or repository.base(start, main, lower.landed) is not None:
            return None
    came_to = 'landed as another change' if lower.state == MERGED else 'is closed without a merge'
    return (
        f'it is built on {start}, and #{on} {came_to}: it goes back to the agent that opened it, to be rebased onto '
        'main as a fix cycle (§2 rule 3)'
    )


def not_landing(pull: PullRequest) -> str | None:
    """Why `pull` may not land as it stands on the forge, whatever its head; None where it may.

    The forge refuses its own merge of a closed pull request and of a draft,
    and a move of `main` it is asked for by commit says nothing of either.
    """
    if pull.state == MERGED:
        return f'#{pull.number} is merged already'
    if pull.state != 'OPEN':
        return f'#{pull.number} is closed without a merge'
    if pull.draft:
        return f'#{pull.number} is a draft, which is not to merge'
    if pull.into != MAIN:
        return f'#{pull.number} asks to merge into {pull.into}, where no required check runs, and not into {MAIN}'
    return None


def strangers(forge: MergeForge, repository: Repository, pull: PullRequest, head: str, main: str) -> list[str]:
    """What the commits of `head` hold that neither the account that opened `pull` nor a workflow of the repository made.

    The committer is read beside the author, since a commit somebody amends
    keeps its author. A lander's rebase keeps both (`Repository.rebuild`).
    """
    own = {pull.author, ACTIONS}
    try:
        commits = repository.own(head, main)
    except NotLinear as exc:
        return [str(exc)]
    found: list[str] = []
    for commit in commits:
        author, committer = forge.accounts(commit)
        others = {author} - own | {committer} - own - {GITHUB}
        if others:
            by = ' and '.join(sorted(other or 'somebody without an account' for other in others))
            found.append(f'{commit[:SHORT_SHA]} is by {by}')
    return found


def opener(forge: PullForge, pull: PullRequest) -> Dispatched | None:
    """The dispatch `pull` lands under, live, or, once it has merged, one that ended; None for Renovate's that has none.

    Renovate names the branch of each version alike, so an ended dispatch that
    names it is of this one only where its issue holds a ready record of it.
    Raises `prcheck.PullUnreadable` where nothing says which dispatch opened
    one, and `record.RecordUnreadable`.
    """
    try:
        found = dispatched(forge, pull, ended=pull.state == MERGED)
    except NotOpened:
        if pull.by_renovate:
            return None
        raise
    issue = found.issue.number
    if pull.by_renovate and found.ended and ready.latest(issue, forge.comments(issue), pull.number) is None:
        return None
    return found


@dataclass(frozen=True)
class Thread:
    """Where the ready records of a pull request stand, and what answers them."""

    #: `LEDGER` and the number of its dispatch's issue, or `CODE` and its own where it is a bump.
    repository: str
    number: int

    @classmethod
    def of(cls, pull: PullRequest, dispatch: Dispatched | None) -> Self:
        return cls(CODE, pull.number) if dispatch is None else cls(LEDGER, dispatch.issue.number)

    def comments(self, forge: PullForge) -> Sequence[Comment]:
        return forge.pull_request(self.number).comments if self.repository == CODE else forge.comments(self.number)

    def say(self, forge: MergeForge, body: str) -> None:
        _ = forge.tell(self.repository, self.number, body)


def unreviewed(pull: PullRequest, dispatch: Dispatched | None, head: str) -> str | None:
    """Why `head` of `pull` counts as read by no review; None where one read it.

    `dispatch` is what `opener` gives of it: a bump's review is dispatched on no issue.
    """
    if dispatch is not None and not dispatch.reviewed:
        return f'no review of #{pull.number} was dispatched on #{dispatch.issue.number} (§3)'
    if not any(comment.mine and _read(comment.body, head) for comment in pull.comments):
        return (
            f'no review comment on #{pull.number}, a heading `## Review …` first, names the reviewed head {head} '
            f'by its first {SHORT_SHA} characters or more, before any other commit (§3)'
        )
    return None


def closing(pull: PullRequest, dispatch: Dispatched | None) -> set[int]:
    """The issues the merge closes: each the description closes, and the dispatch's own where its front says so.

    A bump, which has no dispatch, closes none.
    """
    if dispatch is None:
        return set()
    own = {dispatch.issue.number} if dispatch.front.closes else set[int]()
    return {int(n) for n in ledger.CLOSES.findall(pull.body)} | own


@dataclass(frozen=True)
class Standing:
    """An issue the merge closes, and what on it the merge does not end."""

    issue: int
    #: Its live dispatches the merge does not end.
    live: tuple[record.Dispatch, ...] = ()
    #: Why its records do not read, where they do not.
    unreadable: RecordUnreadable | None = None


def _standing(forge: MergeForge, pull: PullRequest, dispatch: Dispatched) -> list[Standing]:
    """Each issue the merge closes that carries a live dispatch the merge does not end, or records that do not read.

    The merge ends dispatches on its own issue only, so on its own issue the
    ones it does not end are those beside the pull request's, and on any
    other issue every live one. A dispatch is live only while its issue
    carries a claim label, so an issue without one is not read further.
    """
    number = dispatch.issue.number
    found: list[Standing] = []
    for issue in sorted(closing(pull, dispatch)):
        if issue == number:
            if dispatch.others:
                found.append(Standing(issue, live=dispatch.others))
            continue
        if not ledger.claimed(forge.issue(issue)):
            continue
        try:
            live = record.dispatches(issue, forge.comments(issue))
        except RecordUnreadable as exc:
            found.append(Standing(issue, unreadable=exc))
            continue
        if live:
            found.append(Standing(issue, live=live))
    return found


def _refusal(pull: PullRequest, dispatch: Dispatched, standing: Standing) -> claim.Refusal:
    """The refusal of a merge that would close `standing`'s issue, with its remedy."""
    issue = standing.issue
    if standing.unreadable is not None:
        return claim.Refusal(
            claim.Precondition.RECORD_UNREADABLE,
            f'the description closes #{issue}, which carries a claim label and records that do not read, so '
            f'nothing says no dispatch on it is live: {standing.unreadable}. End its claim with '
            f"`dispatch abandon {issue}` on the operator's word, or name #{issue} with `Refs` instead",
        )
    names = '; '.join(str(d.name) for d in standing.live)
    abandon = (
        f"End each that has no pull request to merge with `dispatch abandon {issue} --dispatch '<name>'`, "
        'merge the others first, or '
    )
    if issue == dispatch.issue.number and dispatch.front.closes:
        return claim.Refusal(
            claim.Precondition.OTHERS_LIVE,
            f'the record closes #{issue}, and these dispatches on it are live: {names}. '
            f'{abandon}brief this one to leave the issue open',
        )
    return claim.Refusal(
        claim.Precondition.OTHERS_LIVE,
        f'the description closes #{issue}, and these dispatches on it are live, which merging #{pull.number} does '
        f'not end: {names}. {abandon}name #{issue} with `Refs` instead',
    )


def check(
    forge: MergeForge, repository: Repository, pull: PullRequest, dispatch: Dispatched | None, stands: Ready, main: str
) -> list[claim.Refusal]:
    """Every precondition `pull`, which has not merged, fails to land by the ready record `stands`.

    `dispatch` is what `opener` gives of it. The commits both name are in the
    store (`Repository.have`). `main` is the forge's as the caller read it
    last, after `pull` and `stands`, since either may stand on what landed a
    moment before.
    """
    refusals: list[claim.Refusal] = []
    unfit = not_landing(pull)
    if unfit is not None:
        refusals.append(claim.Refusal(claim.Precondition.CLOSED, unfit))
    if dispatch is not None:
        refusals += _by_dispatch(forge, pull, dispatch, stands)
    else:
        others = strangers(forge, repository, pull, stands.head, main)
        refusals += [_no_bump(pull, others)] if others else []
    head = _moved(forge, repository, pull, stands, main)
    if head is not None:
        refusals.append(claim.Refusal(claim.Precondition.HEAD, head))
    unread = unreviewed(pull, dispatch, stands.head)
    if unread is not None:
        refusals.append(claim.Refusal(claim.Precondition.REVIEW, unread))
    return refusals


def _no_bump(pull: PullRequest, others: Collection[str]) -> claim.Refusal:
    return claim.Refusal(
        claim.Precondition.BUMP,
        f"#{pull.number} holds what is not Renovate's: {'; '.join(others)}. It lands under a dispatch whose brief names "
        f'the branch {pull.branch}, or once Renovate has written that anew, which its rebase box asks for (§2.1)',
    )


def _by_dispatch(forge: MergeForge, pull: PullRequest, dispatch: Dispatched, stands: Ready) -> list[claim.Refusal]:
    """What `pull` fails of what its dispatch and its description have to say."""
    number, issue = pull.number, dispatch.issue.number
    refusals: list[claim.Refusal] = []
    holder = dispatch.opener.live.session
    if dispatch.ended:
        refusals.append(
            claim.Refusal(claim.Precondition.NOT_HELD, f'the dispatch on #{issue} that opened #{number} has ended')
        )
    elif holder != stands.session:
        refusals.append(
            claim.Refusal(
                claim.Precondition.NOT_HELD,
                f'#{issue} is claimed by dispatcher session {holder} (dispatch.md §2.1, "Taking over")',
            )
        )
    refusals += _lacking(dispatch, stands)
    refusals += [_refusal(pull, dispatch, standing) for standing in _standing(forge, pull, dispatch)]
    refusals += [
        claim.Refusal(
            claim.Precondition.DESCRIPTION,
            f'the merge closes #{closed}, the alert issue of a failed deploy, which holds the queue until a deploy has '
            'succeeded: name it with `Refs`, and brief a dispatch on it with `closes: false` (ci.md §3.4)',
        )
        for closed in sorted(closing(pull, dispatch))
        if forge.issue(closed).deploy_alert
    ]
    rfc, closes = dispatch.front.rfc, dispatch.front.closes
    if rfc is not None and not pull.title.startswith(f'{rfc}:'):
        refusals.append(
            claim.Refusal(claim.Precondition.RFC_TITLE, f'the title of #{number} does not lead with `{rfc}:`')
        )
    if closes is not None:
        refusals += [
            claim.Refusal(claim.Precondition.DESCRIPTION, problem)
            for problem in prbody.lint(pull.body, issue=issue, closes=closes)
        ]
    return refusals


def _lacking(dispatch: Dispatched, stands: Ready) -> list[claim.Refusal]:
    """What `stands` or the dispatch's own record leaves unsaid of the issue a merge would leave open or close."""
    issue, closes = dispatch.issue.number, dispatch.front.closes
    if closes is None:
        return [claim.Refusal(claim.Precondition.DESCRIPTION, f'the record of #{issue} says nothing of `closes`')]
    if closes and stands.word is not None and stands.word.step is not None:
        return [
            claim.Refusal(
                claim.Precondition.APPROVAL,
                f'its deploy waits for the approval of `physical`, which is asked for on #{issue}, and the merge closes '
                'that: brief the dispatch with `closes: false`',
            )
        ]
    if closes or (stands.remains and stands.remains.strip()):
        return []
    return [
        claim.Refusal(
            claim.Precondition.REMAINS,
            f"the merge leaves #{issue} open, and its comment says what remains: pass `--remains '<what remains>'`",
        )
    ]


def _moved(forge: MergeForge, repository: Repository, pull: PullRequest, stands: Ready, main: str) -> str | None:
    """Why what the forge holds of `pull` is not what `stands` names; None where it is."""
    try:
        if repository.base(stands.head, stands.start or main, pull.head) is None:
            return (
                f"#{pull.number}'s head on the forge is {pull.head}, neither the reviewed {stands.head} nor an exact "
                "rebase of it: someone else moved the branch (§2 rule 7), and the forge's timeline names when"
            )
    except NotLinear as exc:
        return f'{exc}, and what lands is rebased commit by commit'
    if stands.start is None:
        return None
    if stands.on is None:
        return f'its ready record names {stands.start}, which it is built on, and not the pull request of it'
    return parted(forge, repository, stands.on, stands.start, main)


def closing_as_described(pull: PullRequest, dispatch: Dispatched) -> Dispatched:
    """`dispatch`, of the merged `pull`, with the `closes` its description says of the issue.

    The merge held that line to the record of the dispatch that opened the
    pull request, and nothing on the ledger says which of the ended
    dispatches that was: one abandoned on the same branch reads the same, and
    its `closes` can differ.
    """
    closes = dispatch.issue.number in {int(n) for n in ledger.CLOSES.findall(pull.body)}
    return replace(dispatch, front=replace(dispatch.front, closes=closes))


def queue(forge: MergeForge, repository: Repository, asked: Asked, session: str) -> int | None:
    """Post the ready record of a pull request, and put it in the queue at `main`, the label last.

    Returns the ledger issue number of an open dispatched pull request, and
    None for a bump or a pull request merged already. Raises `claim.Refused` with
    every precondition its landing would fail by that record, and nothing
    written. A record that says the same and that no lander has answered since
    is not posted again. Of a pull request merged already, what is queued is
    its close-out: by its ready record, whichever session asks, or, where no
    holder of its dispatch posted one, by the one that a holder's words here
    make. A merged bump has none, and is not queued.
    """
    number = asked.number
    log.info('reading #%d', number)
    pull = forge.pull_request(number)
    merged = pull.state == MERGED
    dispatch = opener(forge, pull)
    if merged:
        if dispatch is None:
            log.info('#%d is merged, and a bump has no dispatch to end', number)
            return None
        dispatch = closing_as_described(pull, dispatch)
    thread = Thread.of(pull, dispatch)
    comments = thread.comments(forge)
    try:
        latest = ready.latest(thread.number, comments, number)
    except RecordUnreadable as exc:
        log.warning('a ready record that does not read is replaced by the one posted now: %s', exc)
        latest = None
    if FULL_SHA.fullmatch(asked.head) is None:
        raise claim.Refused([claim.Refusal(claim.Precondition.HEAD, f'{asked.head!r} is not a full 40-character SHA')])
    stands = Ready(
        session=session,
        pull=number,
        head=asked.head,
        remains=None if dispatch is None or dispatch.front.closes else asked.remains,
        word=asked.word,
    )
    refusals: list[claim.Refusal] = []
    if dispatch is None or not merged:
        repository.fetch()
        main = repository.main()
        repository.have(pull.head)
        try:
            repository.have(asked.head)
        except ForgeError as exc:
            raise claim.Refused(
                [claim.Refusal(claim.Precondition.HEAD, f'the forge has no commit {asked.head}: {exc}')]
            ) from exc
        if dispatch is None:
            refusals += _public(asked)
        else:
            try:
                lower = built_on(forge, repository, pull, asked.head, main)
            except StackUntold as exc:
                refusals.append(claim.Refusal(claim.Precondition.HEAD, str(exc)))
            except NotLinear:
                pass  # which `check` refuses
            else:
                stands = replace(stands, start=lower.head, on=lower.number) if lower is not None else stands
        refusals += check(forge, repository, pull, dispatch, stands, main)
    elif latest is not None and latest.session in dispatch.holders and (asked.remains, asked.word) == (None, None):
        stands = latest
    elif session in dispatch.holders:
        refusals += _lacking(dispatch, stands)
    else:
        held = ' and '.join(sorted(dispatch.holders))
        why = (
            f'#{thread.number} was claimed by dispatcher session {held}, and no ready record of it lets another close '
            f'#{number} out'
        )
        refusals.append(claim.Refusal(claim.Precondition.NOT_HELD, why))
    if refusals:
        raise claim.Refused(refusals)
    if stands != latest or ready.answered(thread.number, comments, number):
        log.info('posting the ready record of #%d on #%d', number, thread.number)
        thread.say(forge, stands.render())
    log.info('putting `%s` on #%d', QUEUE, number)
    forge.label_pull(number, QUEUE)
    return dispatch.issue.number if dispatch is not None and not merged else None


def _public(asked: Asked) -> list[claim.Refusal]:
    """What a bump is given that only an issue of the ledger may hold, since its own ready record is public."""
    given = [("the operator's word", asked.word), ('what remains', asked.remains)]
    return [
        claim.Refusal(
            claim.Precondition.BUMP,
            f'#{asked.number} has no dispatch, so no issue holds {what}, and a pull request is public: what needs it '
            'lands under a dispatch, from a branch of its own (§2.1)',
        )
        for what, said_of in given
        if said_of is not None
    ]


def last_landed(forge: PullForge) -> datetime | None:
    """When a session last moved `main`, which is when one last read the queue; None where no listed move is one's."""
    return next((update.at for update in forge.updates() if update.mine), None)


def _under_workspaces(root: Path) -> bool:
    return root.parent.name == 'workspaces' and root.parent.parent.name == '.claude'


def to_end(dispatch: Dispatched) -> tuple[record.Name, ...]:
    """The live dispatches a merge of the pull request ends, which its `end` record names; empty once it is posted."""
    live = {d.name for d in dispatch.live}
    return tuple(d.name for d in dispatch.ending if d.name in live)


def _why(standing: Standing) -> str:
    """Why the merge leaves `standing`'s issue open."""
    if standing.unreadable is not None:
        return f'its records do not read: {standing.unreadable}'
    return '; '.join(f'{d.name} is live on it' for d in standing.live)


def close_out(
    forge: MergeForge,
    repository: Repository,
    pull: PullRequest,
    front: FrontMatter,
    session: str,
    stands: Ready,
    waiver: Waiver | None = None,
    *,
    built: products.Products,
) -> None:
    """End the dispatches of a merged pull request, making each write that is not made already.

    `stands` is the ready record the pull request landed by. `front` is its
    dispatch's front matter, which says whether the merge closes the issue.
    The dispatches are read here, and once more after the `end` record, so one
    claimed since the check that the merge does not end keeps the label on,
    its workspace standing and its issue open, whichever of the two readings
    finds it. Raises `PullUnreadable` where a record posted since does not
    read, with the label left on.

    The steps: each issue the merge closes (`closing`) closed where the
    merge left it open, except one a live dispatch the merge does not end
    stands on or whose records do not read (`_standing`); or the comment on
    what remains; the `end` record naming the dispatches it ends, and quoting
    `waiver`; each issue excepted above, as the second reading finds them,
    reopened where the description's keyword or this close-out closed it; and
    last on the forge the claim label, once no dispatch on the issue is live.
    What this machine has of each dispatch that it ends and no live dispatch
    names goes after that (`_remove`).
    """
    dispatch = replace(dispatched(forge, pull, ended=True, on=front.issue), front=front)
    number = dispatch.issue.number
    to_close = closing(pull, dispatch)
    for standing in _standing(forge, pull, dispatch):
        log.warning('not closing #%d: %s', standing.issue, _why(standing))
        to_close.discard(standing.issue)
    for issue in sorted(to_close):
        if forge.issue(issue).open:
            log.info('closing #%d, which the merge left open', issue)
            forge.close(issue, f'Closed by {pull.url}, merged through `dispatch merge`.')
    if not dispatch.front.closes:
        merged = f'{pull.url} merged, and leaves this issue open.'
        if not said(forge, number, merged):
            log.info('commenting on #%d what remains', number)
            forge.comment(number, f'**{session}**\n\n{merged} {REMAINS} {stands.remains}')
    ending = to_end(dispatch)
    if ending:
        log.info('posting the end record on #%d for %s', number, '; '.join(map(str, ending)))
        forge.comment(number, Record(event=Event.END, session=session, waiver=waiver, ends=ending).render())
    last = replace(dispatched(forge, pull, ended=True, on=number), front=front)
    for left in _standing(forge, pull, last):
        if not forge.issue(left.issue).open:
            log.warning('reopening #%d, which is closed: %s', left.issue, _why(left))
            forge.reopen(left.issue, f'Reopened at the merge of {pull.url}: {_why(left)}.')
    if last.live:
        log.info('leaving `%s` on #%d, where %d dispatches stay live', ledger.CLAIMED, number, len(last.live))
    elif ledger.claimed(last.issue):
        forge.relabel(number, remove=[ledger.CLAIMED])
    kept = {d.name.workspace for d in last.live}
    names = dict.fromkeys(d.name.workspace for d in dispatch.ending if d.name.workspace not in kept)
    standing_here = repository.workspaces()
    for name in names:
        if name is not None:
            _remove(repository, built, name, stands, pull.head, standing=name in standing_here)


def _landed(repository: Repository, name: str, stands: Ready, head: str) -> bool:
    """Whether the workspace `name` holds nothing beside what landed by `stands`, as the commit `head`, and `main`.

    `jj` rebases what stands on a commit that another machine rebuilt, so a
    workspace may stand on a copy of the reviewed commits that is on no branch
    of the forge, and holds no more than they do.
    """
    on = repository.stands_on(name)
    if on is None:
        return False
    for commit in (stands.head, head):
        repository.have(commit)
    # Read here, since any session of this machine may have fetched, and moved the workspace onto, a later one than
    # the landing went by.
    main = repository.main()
    if any(repository.contains(commit, on) for commit in (stands.head, head, main)):
        return True
    return repository.base(stands.head, stands.start or main, on) is not None


def _remove(
    repository: Repository, built: products.Products, name: str, stands: Ready, head: str, *, standing: bool
) -> None:
    """Remove the ended dispatch's workspace `name` and its directory under `built`'s root, where this machine has them.

    `standing` says whether `repository` has the workspace. One that holds
    more than what landed (`_landed`) is left with its directory, and so is
    one that cannot be read. A directory that cannot be removed is left with a
    warning, and the workspace goes all the same. Of a workspace that is
    forgotten already, by a run that stopped there, what is left on disk goes.
    """
    root = repository.workspace_root(name) if standing else repository.root / '.claude' / 'workspaces' / name
    if standing:
        try:
            unlanded = None if _landed(repository, name, stands, head) else 'it holds what has not landed'
        except ForgeError as exc:
            unlanded = f'what it holds does not read: {exc}'
        if unlanded is not None:
            log.warning('left the workspace %s standing, at %s, with its directory: %s', name, root, unlanded)
            return
    try:
        built.remove(name)
    except products.NameRefused as exc:
        log.warning('left the workspace %s and its directory standing: %s', name, exc)
        return
    except products.NotRemoved as exc:
        log.warning('%s', exc)
    if standing:
        if root.resolve() == repository.root.resolve() or not _under_workspaces(root):
            log.warning(
                'left the workspace %s standing: %s is the checkout this runs in, or not a workspace', name, root
            )
            return
        log.info('forgetting the workspace %s', name)
        repository.forget(name)
    products.remove(root, f'the workspace {name}')
