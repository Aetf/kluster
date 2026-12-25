"""A ledger and a code repository of the cases' own: the forge `dispatch` reads and writes.

Its own named module because the cases of `dispatch` and of `dispatch-hook`
both run against it, and a test module is not imported by another
(`tests/test_suite_imports.py`). A record `dispatch claim` writes into it is
read back through the same calls `dispatch` makes of GitHub. `requests` holds
each pull request as `Gh.pull_request` reads it whole.

`MemoryForge` holds the code repository in memory. `RemoteForge` holds it in a
bare git repository beside it, `Remote`, for the cases that push: a pull
request reads its head from there, so what `dispatch merge` pushes is what the
forge then reports. `repositories` makes that repository and the dispatcher's
checkout of it, `cloned` a checkout on another machine, and `Clock` is what
every wait and every run runs on.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts.dispatch import ledger, record
from kluster.scripts.dispatch.forge import (
    MAIN,
    QUEUE,
    Bucket,
    Check,
    Comment,
    ForgeError,
    Issue,
    Milestone,
    Pull,
    PullRequest,
    Run,
    Update,
    Wait,
    said,
)

#: The bound on each command `run` starts: a stop-loss, which nothing asserts on.
TIMEOUT = 60

#: The contexts `main`'s protection requires.
CONTEXTS = frozenset({'checks', 'changes'})
#: The page of a run, which the forge names beside its checks.
RUN = 'https://github.com/Aetf/kluster/actions/runs/7/job/9'
#: How long a run takes on `RemoteForge`, in seconds.
TAKES = 20 * 60


@dataclass
class _Issue:
    number: int
    title: str
    milestone: str | None
    labels: set[str] = field(default_factory=set[str])
    open: bool = True
    comments: list[Comment] = field(default_factory=list[Comment])


@dataclass
class MemoryForge:
    """A ledger and a code repository held in memory."""

    issues_: dict[int, _Issue] = field(default_factory=dict[int, _Issue])
    milestones_: dict[str, Milestone] = field(default_factory=dict[str, Milestone])
    pulls_: list[Pull] = field(default_factory=list[Pull])
    #: Each pull request, by number, as `Gh.pull_request` reads it whole.
    requests: dict[int, PullRequest] = field(default_factory=dict[int, PullRequest])
    #: The pull requests in the queue, in the order in which the label went on.
    queue: list[int] = field(default_factory=list[int])
    #: Called after each write to an issue, with what it was: the command that made it dying there, say.
    after_write: Callable[[str], object] | None = None

    def _wrote(self, what: str) -> None:
        if self.after_write is not None:
            _ = self.after_write(what)

    def add(self, number: int, milestone: str | None, *labels: str, title: str = 'a task', open_: bool = True) -> None:
        self.issues_[number] = _Issue(number, title, milestone, set(labels), open_)

    def issue(self, number: int) -> Issue:
        i = self.issues_[number]
        return Issue(i.number, i.title, i.open, frozenset(i.labels), i.milestone)

    def issues(self, *, label: str | None = None, milestone: str | None = None, closed: bool = False) -> list[Issue]:
        return [
            self.issue(i.number)
            for i in self.issues_.values()
            if (closed or i.open) and (label is None or label in i.labels) and (milestone in (None, i.milestone))
        ]

    def milestones(self) -> list[Milestone]:
        return list(self.milestones_.values())

    def comments(self, number: int) -> list[Comment]:
        return list(self.issues_[number].comments)

    def comment(self, number: int, body: str) -> None:
        self.issues_[number].comments.append(Comment(body, mine=True))
        self._wrote(f'comment on #{number}: {body}')

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        labels = self.issues_[number].labels
        assert not set(remove) - labels, 'GitHub refuses to remove a label the issue does not carry'
        if add:
            labels.update(add)
            self._wrote(f'label #{number}: {", ".join(add)}')
        for label in remove:
            labels.remove(label)
            self._wrote(f'unlabel #{number}: {label}')

    def _turn(self, number: int, comment: str, *, open_: bool) -> None:
        """Open or close an issue once `comment` stands on it, a write each, as `Gh` does."""
        if not said(self, number, comment):
            self.comment(number, comment)
        self.issues_[number].open = open_
        self._wrote(f'{"open" if open_ else "close"} #{number}')

    def reopen(self, number: int, comment: str) -> None:
        self._turn(number, comment, open_=True)

    def close(self, number: int, comment: str) -> None:
        self._turn(number, comment, open_=False)

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str) -> str:
        number = max(self.issues_, default=0) + 1
        self.add(number, milestone, *labels, title=title)
        return f'https://github.com/Aetf/kluster-ops/issues/{number}'

    def pulls(self) -> list[Pull]:
        return list(self.pulls_)

    def pull_request(self, number: int) -> PullRequest:
        return self.requests[number]

    def queued(self) -> list[int]:
        return list(self.queue)

    def label_pull(self, number: int, label: str) -> None:
        assert label == QUEUE
        if number not in self.queue:
            self.queue.append(number)
            self._wrote(f'label pull request #{number}')

    def unlabel_pull(self, number: int, label: str) -> None:
        assert label == QUEUE
        if number not in self.queue:
            raise ForgeError('Label does not exist (HTTP 404)')
        self.queue.remove(number)
        self._wrote(f'unlabel pull request #{number}')


#: A pull request's description, but for its ledger line.
BODY = """{line}

## Live

Not provider-facing.

## Fails without

`test_the_work`, which reddens without it.

## Sweep

- `the work`: control: "the work". Over 2 files.

## Gate

Passed.
"""


def run(cwd: Path, *argv: str) -> str:
    """The standard output of a command run in `cwd`, which must succeed."""
    # Through a POSIX session of its own: `jj git fetch` and `push` run git,
    # which starts processes of its own.
    return process_sessions.run(argv, cwd=cwd, text=True, check=True, timeout=TIMEOUT).stdout


@dataclass
class Remote:
    """The bare repository the forge holds, and a clone of it that is anyone else."""

    bare: Path
    other: Path

    def ref(self, name: str) -> str:
        return run(self.bare, 'git', 'rev-parse', f'refs/heads/{name}').strip()

    def commit(self, branch: str, path: str, text: str) -> str:
        """Commit `path` onto the remote's `branch` from the other clone, as another session would."""
        _ = run(self.other, 'git', 'fetch', '-q', 'origin')
        _ = run(self.other, 'git', 'checkout', '-q', '-B', branch, f'origin/{branch}')
        _ = (self.other / path).write_text(text)
        _ = run(self.other, 'git', 'add', '--', path)
        _ = run(self.other, 'git', 'commit', '-q', '-m', f'{path} from elsewhere')
        _ = run(self.other, 'git', 'push', '-q', '-f', 'origin', f'HEAD:{branch}')
        return self.ref(branch)


@dataclass
class Clock:
    """A clock only a pause advances."""

    now: datetime = datetime(2026, 12, 24, 12, tzinfo=UTC)
    #: Each called once, in a pause of its own, the first of them first.
    in_pause: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        if self.in_pause:
            self.in_pause.pop(0)()

    def wait(self) -> Wait:
        return Wait(sleep=self.sleep, now=lambda: self.now)


@dataclass
class _Started:
    """A run of every check at one head."""

    id: int
    head: str
    started: datetime
    cancelled: bool = False


@dataclass
class RemoteForge(MemoryForge):
    """The forge, with pull requests whose heads are the remote's branches, and `main` theirs to land on.

    It moves `main` as GitHub does under this repository's protection
    (github.md §3): only forward, and only to a commit every required context
    has passed at. Each open pull request whose head `main` then holds reads
    as merged at it, and its branch is gone. It leaves the ledger issues open,
    as a description whose closing keyword did not fire does, except where a
    case has its keywords close them.

    A head pushed to a pull request starts a run of every check, which ends
    `TAKES` later on `clock` as `fails` says of the files at that head, or
    says nothing once it was cancelled.

    `fail` names calls that fail, each once: `relabel`, `end-record` (the
    comment that posts one), `checks-read`, `pull-request`. `blocked` stands
    for a requirement other than the checks, which keeps every move refused.
    """

    remote: Remote | None = None
    clock: Clock = field(default_factory=Clock)
    #: The checks that fail at a head whose tree holds these files.
    fails: Callable[[frozenset[str]], Collection[str]] = lambda files: ()
    #: Whether a head that is pushed starts a run.
    runs_at_all: bool = True
    #: How long after a push nothing is reported at its head yet, in seconds.
    unreported: float = 0
    #: How long after the required checks the previews are reported, in seconds.
    previewing: float = 0
    fail: set[str] = field(default_factory=set[str])
    blocked: bool = False
    #: Whether the merge closes each issue the description closes, as GitHub does by the description's keywords.
    keywords: bool = False
    #: Called once, as the first move of `main` is asked for: another merge landing on it first, or a claim then.
    before_merge: Callable[[], object] | None = None
    #: Called once, as an `end` record has been posted: another claim landing while the merge closes out.
    after_end: Callable[[], object] | None = None
    closed: list[str] = field(default_factory=list[str])
    #: Each move of a branch, `main`'s among them, the latest first.
    moves: dict[str, list[Update]] = field(default_factory=dict[str, list[Update]])
    started: list[_Started] = field(default_factory=list[_Started])

    def _failing(self, call: str) -> None:
        if call in self.fail:
            self.fail.discard(call)
            raise ForgeError(f'{call} failed')

    def _git(self, *args: str) -> str:
        assert self.remote is not None
        return run(self.remote.bare, 'git', *args)

    def _holds(self, commit: str, ancestor: str) -> bool:
        assert self.remote is not None
        cmd = ['git', 'merge-base', '--is-ancestor', ancestor, commit]
        return process_sessions.run(cmd, cwd=self.remote.bare, timeout=TIMEOUT).returncode == 0

    def pull_request(self, number: int) -> PullRequest:
        self._failing('pull-request')
        return self._pull(number)

    def _pull(self, number: int) -> PullRequest:
        """The pull request as the remote has it, once what was pushed to it since the last reading has started its run."""
        held = self.requests[number]
        if held.head:
            return held
        assert self.remote is not None
        pull = replace(held, head=self.remote.ref(held.branch), base=self.remote.ref('main'))
        moves = self.moves.setdefault(held.branch, [])
        if not moves or moves[0].after != pull.head:
            before = moves[0].after if moves else '0' * 40
            moves.insert(0, Update(before=before, after=pull.head, at=self.clock.now, mine=True))
            if self.runs_at_all:
                self.started.append(_Started(len(self.started) + 1, pull.head, self.clock.now))
        return pull

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        return [(number, comment.body) for number, pull in self.requests.items() for comment in pull.comments]

    def _at(self, head: str) -> _Started | None:
        """The latest run at `head` that is reported."""
        return next(iter(reversed(self._reported(head))), None)

    def _reported(self, head: str) -> list[_Started]:
        reported = self.clock.now - timedelta(seconds=self.unreported)
        return [one for one in self.started if one.head == head and one.started <= reported]

    def _bucket(self, one: _Started) -> Bucket:
        if one.cancelled:
            return Bucket.CANCEL
        if self.clock.now - one.started < timedelta(seconds=TAKES):
            return Bucket.PENDING
        return Bucket.FAIL if self._red(one.head) else Bucket.PASS

    def _red(self, head: str) -> Collection[str]:
        return self.fails(frozenset(self._git('ls-tree', '-r', '--name-only', head).split()))

    def checks(self, number: int) -> list[Check]:
        self._failing('checks-read')
        head = self._pull(number).head
        one = self._at(head)
        if one is None:
            return []
        bucket = self._bucket(one)
        # A cancelled run still owes its `checks`, and one under way reports them last.
        static, preview = Check('static', bucket, workflow='checks'), Check('preview', bucket, workflow='preview')
        if bucket in {Bucket.CANCEL, Bucket.PENDING}:
            return [static, Check('changes', Bucket.PASS, workflow='preview'), preview]
        red = self._red(head)
        # A head that touches no stack reports its previews as one job, skipped.
        reported = dict.fromkeys(CONTEXTS, Bucket.PASS) | {'preview': Bucket.SKIPPING} | dict.fromkeys(red, Bucket.FAIL)
        if self.clock.now - one.started < timedelta(seconds=TAKES + self.previewing):
            reported = {name: state for name, state in reported.items() if name in CONTEXTS}
        return [Check(name, state, RUN) for name, state in reported.items()]

    def required_checks(self, number: int) -> list[Check]:
        reported = [c for c in self.checks(number) if c.name in CONTEXTS]
        return [*reported, *(Check(name, Bucket.PENDING) for name in CONTEXTS - {c.name for c in reported})]

    def runs(self, head: str) -> list[Run]:
        return [Run(one.id, 'checks', self._bucket(one), one.started) for one in self._reported(head)]

    def cancel(self, run: int) -> None:
        one = self.started[run - 1]
        assert self._bucket(one) is Bucket.PENDING, 'GitHub refuses to cancel a run that has ended'
        one.cancelled = True
        self._wrote(f'cancel {run}')

    def rerun(self, run: int) -> None:
        one = self.started[run - 1]
        assert self._bucket(one) is not Bucket.PENDING, 'GitHub refuses to run again a run that is under way'
        one.cancelled, one.started = False, self.clock.now
        self._wrote(f'rerun {run}')

    def main(self) -> str:
        assert self.remote is not None
        return self.remote.ref('main')

    def fast_forward(self, commit: str) -> None:
        if self.before_merge is not None:
            before, self.before_merge = self.before_merge, None
            before()
        main = self.main()
        if not self._holds(commit, main):
            raise ForgeError('Update is not a fast forward')
        one = self._at(commit)
        if self.blocked or one is None or self._bucket(one) is Bucket.PENDING or one.cancelled:
            raise ForgeError('Branch is protected')
        if CONTEXTS & set(self._red(commit)):
            raise ForgeError('Branch is protected')
        _ = self._git('update-ref', 'refs/heads/main', commit)
        self.moves.setdefault(MAIN, []).insert(0, Update(before=main, after=commit, at=self.clock.now, mine=True))
        for number, held in list(self.requests.items()):
            if held.state != 'OPEN':
                continue
            pull = self._pull(number)
            if not self._holds(commit, pull.head):
                continue
            self.requests[number] = replace(pull, state='MERGED', landed=pull.head)
            _ = self._git('update-ref', '-d', f'refs/heads/{pull.branch}')
            if self.keywords:
                for issue in ledger.CLOSES.findall(pull.body):
                    self.issues_[int(issue)].open = False
        self._wrote(f'move main to {commit}')

    def updates(self, branch: str = MAIN) -> list[Update]:
        return list(self.moves.get(branch, []))

    def comment(self, number: int, body: str) -> None:
        ends = body.startswith(record.HEADING) and '"event": "end"' in body
        if ends:
            self._failing('end-record')
        super().comment(number, body)
        if ends and self.after_end is not None:
            after, self.after_end = self.after_end, None
            after()

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        self._failing('relabel')
        super().relabel(number, add=add, remove=remove)

    def close(self, number: int, comment: str) -> None:
        super().close(number, comment)
        self.closed.append(comment)


def repositories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Remote, Path]:
    """The forge's repository with one commit on `main`, and the dispatcher's checkout of it, which `jj` colocates.

    `git` and `jj` read no configuration but the one this sets, for the case.
    """
    for name in [name for name in os.environ if name.startswith(('GIT_', 'JJ_'))]:
        monkeypatch.delenv(name)
    environment = {
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
        'HOME': str(tmp_path),
        'JJ_CONFIG': os.devnull,
        'JJ_USER': 'merge probe',
        'JJ_EMAIL': 'probe@example.invalid',
    }
    for role in ('AUTHOR', 'COMMITTER'):
        environment |= {f'GIT_{role}_NAME': 'merge probe', f'GIT_{role}_EMAIL': 'probe@example.invalid'}
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    bare, other, checkout = tmp_path / 'remote.git', tmp_path / 'other', tmp_path / 'checkout'
    _ = run(tmp_path, 'git', 'init', '-q', '--bare', '-b', 'main', str(bare))
    _ = run(tmp_path, 'git', 'clone', '-q', str(bare), str(other))
    for path in ('base.txt', 'shared.txt'):
        _ = (other / path).write_text(f'{path} at the base\n')
    _ = run(other, 'git', 'add', '-A')
    _ = run(other, 'git', 'commit', '-q', '-m', 'the base')
    _ = run(other, 'git', 'push', '-q', 'origin', 'HEAD:main')
    _ = run(tmp_path, 'jj', 'git', 'clone', '--colocate', str(bare), str(checkout))
    (checkout / '.claude' / 'workspaces').mkdir(parents=True)
    return Remote(bare, other), checkout


def cloned(remote: Remote, name: str) -> Path:
    """A checkout of the forge's repository on another machine, which shares nothing with the first."""
    checkout = remote.bare.parent / name
    _ = run(remote.bare.parent, 'jj', 'git', 'clone', '--colocate', str(remote.bare), str(checkout))
    (checkout / '.claude' / 'workspaces').mkdir(parents=True)
    return checkout
