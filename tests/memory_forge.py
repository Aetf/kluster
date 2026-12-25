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
checkout of it, and `Clock` is what every wait runs on.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import process_sessions
import pytest

from kluster.scripts.dispatch import ledger, record
from kluster.scripts.dispatch.forge import (
    Bucket,
    Carrier,
    Check,
    Comment,
    ForgeError,
    Issue,
    LabelEvent,
    Landing,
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
PASSED = [Check('checks', Bucket.PASS), Check('changes', Bucket.PASS)]
#: A preview's run, which the forge names beside its check.
RUN = 'https://github.com/Aetf/kluster/actions/runs/7/job/9'
PREVIEWED = [Check('preview (dns)', Bucket.PASS, RUN)]
#: What a head whose runs were cancelled reports: `checks` is missing until every job it needs has ended.
CUT_SHORT = [Check('changes', Bucket.PASS, workflow='preview')]
CANCELLED = [Check('static', Bucket.CANCEL, workflow='checks'), Check('preview', Bucket.SKIPPING, workflow='preview')]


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
    #: The labels the code repository has.
    defined: set[str] = field(default_factory=set[str])
    #: Each label on a pull request, by both, with the event that put it on.
    carried: dict[tuple[int, str], LabelEvent] = field(default_factory=dict[tuple[int, str], LabelEvent])
    _label_events: int = 0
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

    def defines_label(self, label: str) -> bool:
        return label in self.defined

    def carriers(self, label: str) -> list[Carrier]:
        return [
            Carrier(number, self.pull_request(number).head, updated=f'by event {event.id}')
            for (number, carried), event in self.carried.items()
            if carried == label and self.requests[number].state == 'OPEN'
        ]

    def labeled(self, number: int, label: str) -> LabelEvent | None:
        return self.carried.get((number, label))

    def label_pull(self, number: int, label: str) -> None:
        # GitHub creates a label the repository does not have.
        self.defined.add(label)
        if (number, label) not in self.carried:
            self._label_events += 1
            # All in one second, which the event's id orders.
            self.carried[number, label] = LabelEvent('2026-12-23T12:00:00Z', self._label_events)

    def unlabel_pull(self, number: int, label: str) -> None:
        if self.carried.pop((number, label), None) is None:
            raise ForgeError('Label does not exist (HTTP 404)')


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
class RemoteForge(MemoryForge):
    """The forge, with pull requests whose heads are the remote's branches, and `main` theirs to land on.

    It moves `main` as GitHub does under this repository's protection
    (github.md §3): only forward, and only to a commit every required context
    last read there has passed at. Each open pull request whose head `main`
    then holds reads as merged at it, and its branch is gone. It leaves the
    ledger issues open, as a description whose closing keyword did not fire
    does, except where a case has its keywords close them.

    `reports` is what each read of the required checks returns in turn, the
    last for every read after it, and `previews` likewise the checks beside
    them, read with every check; `stale`, where set, is what every check read
    finds instead while the forge's head is still the reported one, before
    the rebase. `fail` names calls that fail, each once:
    `relabel`, `end-record` (the comment that posts one), `checks-read`,
    `pull-request`, and `contexts`, which fails every time. `blocked` stands for a requirement
    other than the checks, which keeps every move refused. A head whose run was
    cancelled reports `CUT_SHORT` and `CANCELLED` instead, whatever `reports`
    and `previews` hold.
    """

    remote: Remote | None = None
    reports: list[list[Check]] = field(default_factory=lambda: [PASSED])
    previews: list[list[Check]] = field(default_factory=lambda: [PREVIEWED])
    stale: list[Check] | None = None
    #: The head the builder reported, which `stale` stands for.
    reported_head: str = ''
    fail: set[str] = field(default_factory=set[str])
    blocked: bool = False
    #: Whether the merge closes each issue the description closes, as GitHub does by the description's keywords.
    keywords: bool = False
    #: Called once, as the required checks are first read: a claim landing in the wait.
    in_wait: Callable[[], object] | None = None
    #: Called once, as the first move of `main` is asked for: another merge landing on it first, or a claim then.
    before_merge: Callable[[], object] | None = None
    #: Called once, as an `end` record has been posted: another claim landing while the merge closes out.
    after_end: Callable[[], object] | None = None
    closed: list[str] = field(default_factory=list[str])
    #: How many times a move of `main` was asked for.
    merges: int = 0
    #: What the required checks last read at each head were.
    reported: dict[str, list[Check]] = field(default_factory=dict[str, list[Check]])
    #: Where each pull request merged by hand landed, its branch deleted.
    landings: dict[int, Landing] = field(default_factory=dict[int, Landing])
    #: Each move of `main` the forge was asked for and made, the latest first.
    moves: list[Update] = field(default_factory=list[Update])
    #: Each head the forge started a run at, by the run's id, and those cancelled.
    started: dict[int, str] = field(default_factory=dict[int, str])
    cancelled: list[str] = field(default_factory=list[str])

    def _failing(self, call: str) -> None:
        if call in self.fail:
            self.fail.discard(call)
            raise ForgeError(f'{call} failed')

    def _holds(self, commit: str, ancestor: str) -> bool:
        assert self.remote is not None
        cmd = ['git', 'merge-base', '--is-ancestor', ancestor, commit]
        return process_sessions.run(cmd, cwd=self.remote.bare, timeout=TIMEOUT).returncode == 0

    def pull_request(self, number: int) -> PullRequest:
        self._failing('pull-request')
        return self._pull(number)

    def _pull(self, number: int) -> PullRequest:
        held = self.requests[number]
        if held.head:
            return held
        assert self.remote is not None
        return replace(held, head=self.remote.ref(held.branch), base=self.remote.ref('main'))

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        return [(number, comment.body) for number, pull in self.requests.items() for comment in pull.comments]

    def landing(self, number: int) -> Landing | None:
        return self.landings.get(number)

    def required_checks(self, number: int) -> list[Check]:
        self._failing('checks-read')
        if self.in_wait is not None:
            landing, self.in_wait = self.in_wait, None
            landing()
        head = self._pull(number).head
        if head in self.cancelled:
            reported = CUT_SHORT
        else:
            reported = self.reported[head] = self.reports.pop(0) if len(self.reports) > 1 else self.reports[0]
        return [*reported, *(Check(name, Bucket.PENDING) for name in CONTEXTS - {c.name for c in reported})]

    def checks(self, number: int) -> list[Check]:
        head = self._pull(number).head
        if head in self.cancelled:
            return [*CUT_SHORT, *CANCELLED]
        reported = self.reported.get(head, [])
        if self.stale is not None and head == self.reported_head:
            return [*reported, *self.stale]
        previews = self.previews.pop(0) if len(self.previews) > 1 else self.previews[0]
        return [*reported, *previews]

    def main(self) -> str:
        assert self.remote is not None
        return self.remote.ref('main')

    def fast_forward(self, commit: str) -> None:
        assert self.remote is not None
        self.merges += 1
        if self.before_merge is not None:
            before, self.before_merge = self.before_merge, None
            before()
        main = self.main()
        if not self._holds(commit, main):
            raise ForgeError('Update is not a fast forward')
        passed = {c.name for c in self.reported.get(commit, []) if c.bucket is Bucket.PASS}
        if self.blocked or not passed >= CONTEXTS:
            raise ForgeError('Branch is protected')
        _ = run(self.remote.bare, 'git', 'update-ref', 'refs/heads/main', commit)
        self.moves.insert(0, Update(before=main, after=commit))
        for number, held in list(self.requests.items()):
            pull = self._pull(number)
            if held.state != 'OPEN' or not self._holds(commit, pull.head):
                continue
            self.requests[number] = replace(pull, state='MERGED')
            self.landings[number] = Landing(base=main, tip=pull.head)
            _ = run(self.remote.bare, 'git', 'update-ref', '-d', f'refs/heads/{pull.branch}')
            if self.keywords:
                for issue in ledger.CLOSES.findall(pull.body):
                    self.issues_[int(issue)].open = False

    def updates(self) -> list[Update]:
        return list(self.moves)

    def holds(self, commit: str, ancestor: str) -> bool:
        return self._holds(commit, ancestor)

    def headed(self, commit: str) -> int | None:
        return next((number for number in self.requests if self._pull(number).head == commit), None)

    def running(self, heads: Collection[str]) -> list[Run]:
        for head in sorted(set(heads) - set(self.started.values())):
            self.started[len(self.started) + 1] = head
        return [
            Run(run, 'checks', head)
            for run, head in self.started.items()
            if head in heads and head not in self.cancelled
        ]

    def cancel(self, run: int) -> None:
        self.cancelled.append(self.started[run])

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


@dataclass
class Clock:
    """A clock only a pause advances."""

    now: float = 0
    #: Called once, in the first pause.
    in_pause: Callable[[], object] | None = None

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.in_pause is not None:
            during, self.in_pause = self.in_pause, None
            during()

    def wait(self) -> Wait:
        return Wait(head=60, checks=600, poll=10, sleep=self.sleep, clock=lambda: self.now)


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
