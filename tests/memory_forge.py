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
every wait and every run runs on. `World` puts them together: a queue whose
members each have an issue, a record, a branch and a review.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import process_sessions
import pytest

from kluster.scripts.dispatch import brief, claim, ledger, merge, record, train
from kluster.scripts.dispatch.forge import (
    CODE,
    LEDGER,
    MAIN,
    QUEUE,
    Bucket,
    Check,
    Comment,
    Deploy,
    ForgeError,
    Gone,
    Issue,
    Merge,
    Milestone,
    Posted,
    Pull,
    PullRequest,
    Relabeled,
    Run,
    Update,
    Wait,
    said,
)
from kluster.scripts.dispatch.merge import Asked, Jj
from kluster.scripts.dispatch.products import Products

#: The session that holds every member's dispatch in a `World`.
SESSION = 'session-of-the-dispatcher'

#: The account that every session of the ledger writes as.
ACCOUNT = 'operator'

#: What the forge's repository and the dispatcher's checkout are called in a case's directory.
BARE, CHECKOUT = 'remote.git', 'checkout'
#: The configuration home in a case's directory, where `jj` keeps what is configured for each repository.
CONFIG = '.config'

#: The bound on each command `run` starts: a stop-loss, which nothing asserts on.
TIMEOUT = 60

#: The contexts `main`'s protection requires.
CONTEXTS = frozenset({'checks', 'changes'})
#: The page of a run, which the forge names beside its checks.
RUN = 'https://github.com/Aetf/kluster/actions/runs/7/job/9'
#: The body of the deploy chain's alert issue, as the alert producer writes one (`kluster.scripts.alert`).
ALERT = (
    'the deploy chain failed on main\n\nPlaybook: `docs/framework/ci.md §3.4`.\n\n<!-- alert-key: kluster/deploy -->\n'
)
#: How long a run takes on `RemoteForge`, in seconds.
TAKES = 20 * 60


@dataclass
class Clock:
    """A clock only a pause advances."""

    now: datetime = datetime(2026, 12, 24, 12, tzinfo=UTC)
    #: How long a landing pauses between two readings, in seconds.
    poll: float = Wait.poll
    #: Each called once, in a pause of its own, the first of them first.
    in_pause: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        if self.in_pause:
            self.in_pause.pop(0)()

    def wait(self) -> Wait:
        return Wait(poll=self.poll, sleep=self.sleep, now=lambda: self.now)


@dataclass
class _Issue:
    number: int
    title: str
    milestone: str | None
    labels: set[str] = field(default_factory=set[str])
    open: bool = True
    comments: list[Comment] = field(default_factory=list[Comment])
    body: str = ''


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
    #: When the label last went on each pull request.
    queued_at: dict[int, datetime] = field(default_factory=dict[int, datetime])
    #: The runs of the deploy chain, the latest first.
    deploys: list[Deploy] = field(default_factory=list[Deploy])
    #: The issues that block each issue, by the forge's link.
    links: dict[int, list[int]] = field(default_factory=dict[int, list[int]])
    #: What the comments and the labels are dated by.
    clock: Clock = field(default_factory=Clock)
    #: Every comment `write` wrote, on either repository, and every label put on or taken off, the oldest first.
    posts: list[Posted] = field(default_factory=list[Posted])
    relabels: list[Relabeled] = field(default_factory=list[Relabeled])
    #: When each comment that was edited was last, by its id.
    edited: dict[int, datetime] = field(default_factory=dict[int, datetime])
    #: Each move of a branch, `main`'s among them, the latest first.
    moves: dict[str, list[Update]] = field(default_factory=dict[str, list[Update]])
    #: How long after an issue was filed the listing by label lacks it, in seconds, and when each was filed.
    late: float = 0
    filed: dict[int, datetime] = field(default_factory=dict[int, datetime])
    #: Where `main` stands on the forge; empty where a case does not care.
    main_head: str = ''
    #: Called after each write to an issue, with what it was: the command that made it dying there, say.
    after_write: Callable[[str], object] | None = None

    def _wrote(self, what: str) -> None:
        if self.after_write is not None:
            _ = self.after_write(what)

    def add(
        self, number: int, *labels: str, title: str = 'a task', milestone: str | None = None, open_: bool = True
    ) -> None:
        self.issues_[number] = _Issue(number, title, milestone, set(labels), open_)

    def _issue(self, number: int) -> _Issue:
        if number not in self.issues_:
            raise Gone('Not Found (HTTP 404)')
        return self.issues_[number]

    def issue(self, number: int) -> Issue:
        i = self._issue(number)
        return Issue(i.number, i.title, i.open, frozenset(i.labels), i.milestone, i.body, comments=len(i.comments))

    def issues(self, *, label: str | None = None, closed: bool = False) -> list[Issue]:
        return [
            self.issue(i.number)
            for i in self.issues_.values()
            if (closed or i.open) and (label is None or (label in i.labels and self._listed(i.number)))
        ]

    def _listed(self, number: int) -> bool:
        return number not in self.filed or self.clock.now - self.filed[number] >= timedelta(seconds=self.late)

    def milestones(self) -> list[Milestone]:
        return list(self.milestones_.values())

    def comments(self, number: int) -> list[Comment]:
        return list(self._issue(number).comments)

    def comment(self, number: int, body: str) -> None:
        _ = self.tell(LEDGER, number, body)

    def tell(self, repository: str, number: int, body: str) -> str:
        url = self.write(repository, number, body)
        self._wrote(f'comment on #{number}: {body}')
        return url

    def write(self, repository: str, number: int, body: str, author: str = ACCOUNT) -> str:
        """A comment by `author` on an issue of either repository, or on a pull request; its URL."""
        id_, on_pull = len(self.posts) + 1, repository != LEDGER and number in self.requests
        if repository == LEDGER:
            self.issues_[number].comments.append(Comment(body, mine=author == ACCOUNT))
        elif on_pull:
            held = self.requests[number]
            self.requests[number] = replace(held, comments=(*held.comments, Comment(body, mine=author == ACCOUNT)))
        kind = 'pull' if on_pull else 'issues'
        url = f'https://github.com/{repository}/{kind}/{number}#issuecomment-{id_}'
        # GitHub's times are to the second.
        at = self.clock.now.replace(microsecond=0)
        self.posts.append(Posted(body, author == ACCOUNT, id_, at, author, repository, number, on_pull, url))
        return url

    def amend(self, id_: int, body: str) -> None:
        """Edit the comment `write` gave `id_`."""
        old = self.posts[id_ - 1]
        self.posts[id_ - 1] = replace(old, body=body)
        self.edited[id_] = self.clock.now
        if old.repository == LEDGER:
            held = self.issues_[old.number].comments
            held[held.index(Comment(old.body, old.mine))] = Comment(body, old.mine)

    def posted(self, repository: str, since: datetime) -> list[Posted]:
        # GitHub goes by the last edit.
        return [c for c in self.posts if c.repository == repository and self.edited.get(c.id, c.at) >= since]

    def thread(self, number: int) -> list[Posted]:
        _ = self._issue(number)
        return [comment for comment in self.posts if (comment.repository, comment.number) == (LEDGER, number)]

    def relabeled(self, since: datetime) -> list[Relabeled]:
        return [change for change in self.relabels if change.at >= since]

    def _relabeled(self, number: int, label: str, *, on: bool) -> None:
        self.relabels.append(Relabeled(len(self.relabels) + 1, self.clock.now, number, label, on))

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        labels = self.issues_[number].labels
        assert not set(remove) - labels, 'GitHub refuses to remove a label the issue does not carry'
        if add:
            for label in sorted(set(add) - labels):
                self._relabeled(number, label, on=True)
            labels.update(add)
            self._wrote(f'label #{number}: {", ".join(add)}')
        for label in remove:
            labels.remove(label)
            self._relabeled(number, label, on=False)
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

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str | None = None) -> str:
        number = max(self.issues_, default=0) + 1
        self.add(number, *labels, title=title, milestone=milestone)
        self.issues_[number].body = body
        self.filed[number] = self.clock.now
        self._wrote(f'file #{number}')
        return f'https://github.com/Aetf/kluster-ops/issues/{number}'

    def blockers(self, number: int) -> list[Issue]:
        return [self.issue(blocker) for blocker in self.links.get(number, [])]

    def link(self, blocker: int, blocked: int) -> None:
        self.links.setdefault(blocked, []).append(blocker)

    def raise_alert(self) -> int:
        """The deploy chain's alert issue, opened as the chain opens it, or the one that is open already."""
        found = next((i.number for i in self.issues() if i.deploy_alert), None)
        if found is None:
            found = max(self.issues_, default=0) + 1
            self.issues_[found] = _Issue(
                found, 'kluster/deploy: the deploy chain failed on main', None, {ledger.ALERT}, body=ALERT
            )
        return found

    def pulls(self) -> list[Pull]:
        return [replace(p, queued=p.queued or p.number in self.queue) for p in self.pulls_]

    def pull_request(self, number: int) -> PullRequest:
        if number not in self.requests:
            raise Gone('Not Found (HTTP 404)')
        return replace(self.requests[number], queued=number in self.queue)

    def open_pull(self, *, head: str, title: str, body: str, base: str = MAIN) -> str:
        number = max((*self.requests, *(p.number for p in self.pulls_)), default=0) + 1
        pull = PullRequest(
            number=number,
            title=title,
            body=body,
            state='OPEN',
            branch=head,
            head='',
            base=self.main_head,
            comments=(),
            into=base,
            author=ACCOUNT,
        )
        self.requests[number] = pull
        self.pulls_.append(Pull(number=number, body=body, files=frozenset(), by_bot=False, branch=head))
        self._wrote(f'open pull request #{number}')
        return f'https://github.com/{CODE}/pull/{number}'

    def edit_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> str:
        if number not in self.requests:
            raise Gone('Not Found (HTTP 404)')
        held = self.requests[number]
        updated = replace(
            held,
            title=held.title if title is None else title,
            body=held.body if body is None else body,
        )
        self.requests[number] = updated
        if body is not None:
            self.pulls_ = [replace(p, body=body) if p.number == number else p for p in self.pulls_]
        self._wrote(f'edit pull request #{number}')
        return f'https://github.com/{CODE}/pull/{number}'

    def main(self) -> str:
        return self.main_head

    def updates(self, branch: str = MAIN) -> list[Update]:
        return list(self.moves.get(branch, []))

    def queued(self) -> list[int]:
        return list(self.queue)

    def queued_since(self, number: int) -> datetime | None:
        return self.queued_at.get(number)

    def opened_from(self, branch: str) -> list[int]:
        return sorted((number for number, pull in self.requests.items() if pull.branch == branch), reverse=True)

    def described(self) -> list[tuple[int, str]]:
        return [(pull.number, pull.body) for pull in self.pulls_]

    def merges(self) -> list[Merge]:
        return [
            Merge(number, pull.body, pull.branch, pull.head, pull.landed, pull.by_renovate)
            for number, pull in self.requests.items()
            if pull.state == 'MERGED'
        ]

    def chain_runs(self) -> list[Deploy]:
        return list(self.deploys)

    def label_pull(self, number: int, label: str) -> None:
        assert label == QUEUE
        if number not in self.queue:
            self.queue.append(number)
            self.queued_at[number] = self.clock.now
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
    #: The paths of the tree of each commit that was read, which never change.
    _files: dict[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])

    def ref(self, name: str) -> str:
        """The commit of the branch `name`, read off the file git keeps it in, since every poll of a wait asks for one.

        A branch that git has packed, or that there is none of, is git's to answer for.
        """
        ref = f'refs/heads/{name}'
        loose = self.bare / ref
        return (loose.read_text() if loose.is_file() else run(self.bare, 'git', 'rev-parse', '--verify', ref)).strip()

    def files(self, commit: str) -> frozenset[str]:
        """The paths of the tree of `commit`, which is named by its SHA."""
        if commit not in self._files:
            self._files[commit] = frozenset(run(self.bare, 'git', 'ls-tree', '-r', '--name-only', commit).split())
        return self._files[commit]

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
class _Started:
    """A run of every check at one head."""

    id: int
    head: str
    started: datetime
    cancelled: bool = False


@dataclass
class _Chained:
    """A run of the deploy chain: made at a move of `main`, and waiting for its turn until it `began`."""

    id: int
    head: str
    made: datetime
    began: datetime | None = None
    bucket: Bucket = Bucket.PENDING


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

    A move of `main` starts a run of the deploy chain, which takes `deploying`
    seconds on `clock` once it has its turn, one at a time, and a newer one
    replaces one that waits for its turn. It fails at a head whose tree holds
    a file `undeployable` names, and raises the chain's alert then, and waits
    at the approval at one that holds a file `stepping` does.

    `fail` names calls that fail, each once: `relabel`, `end-record` (the
    comment that posts one), `checks-read`, `pull-request`. `blocked` stands
    for a requirement other than the checks, which keeps every move refused.
    """

    remote: Remote | None = None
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
    started: list[_Started] = field(default_factory=list[_Started])
    chain: list[_Chained] = field(default_factory=list[_Chained])
    deploying: float = 0
    undeployable: set[str] = field(default_factory=set[str])
    stepping: set[str] = field(default_factory=set[str])
    #: How long after a move of `main` its run of the chain is not listed yet, in seconds; None for one that starts none.
    unlisted: float | None = 0

    def _failing(self, call: str) -> None:
        if call in self.fail:
            self.fail.discard(call)
            raise ForgeError(f'{call} failed')

    def _git(self, *args: str) -> str:
        assert self.remote is not None
        return run(self.remote.bare, 'git', *args)

    def _files(self, commit: str) -> frozenset[str]:
        assert self.remote is not None
        return self.remote.files(commit)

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
        queued = number in self.queue
        if held.head:
            return replace(held, queued=queued)
        assert self.remote is not None
        pull = replace(held, head=self.remote.ref(held.branch), base=self.remote.ref('main'), queued=queued)
        moves = self.moves.setdefault(held.branch, [])
        if not moves or moves[0].after != pull.head:
            before = moves[0].after if moves else '0' * 40
            moves.insert(0, Update(before=before, after=pull.head, at=self.clock.now, mine=True))
            if self.runs_at_all:
                self.started.append(_Started(len(self.started) + 1, pull.head, self.clock.now))
        return pull

    def accounts(self, commit: str) -> tuple[str, str]:
        """The account of each name is the name itself."""
        author, committer = self._git('show', '-s', '--format=%an%n%cn', commit).splitlines()
        return author, committer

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
        return self.fails(self._files(head))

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
        if self.unlisted is not None:
            _ = self.chain_runs()
            for waits in self.chain:
                if waits.bucket is Bucket.PENDING and waits.began is None:
                    waits.bucket = Bucket.CANCEL
            self.chain.append(_Chained(len(self.chain) + 1, commit, self.clock.now))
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

    def merge_by_hand(self, number: int) -> None:
        """Have the pull request read as merged at the tip of `main`, which a run of the deploy chain carries."""
        self.requests[number] = replace(self._pull(number), state='MERGED', landed=self.main())
        self.chain.append(_Chained(len(self.chain) + 1, self.main(), self.clock.now))

    def chain_runs(self) -> list[Deploy]:
        turn: datetime | None = None
        for one in self.chain:
            if one.bucket is Bucket.CANCEL:
                continue
            one.began = one.began or max(one.made, turn or one.made)
            if one.bucket is Bucket.PENDING:
                files = self._files(one.head)
                ends = one.began + timedelta(seconds=self.deploying)
                if self.stepping & files or self.clock.now < ends:
                    break
                one.bucket = Bucket.FAIL if self.undeployable & files else Bucket.PASS
                if one.bucket is Bucket.FAIL:
                    _ = self.raise_alert()
            turn = one.began + timedelta(seconds=self.deploying)
        listed = self.clock.now - timedelta(seconds=self.unlisted or 0)
        return [
            Deploy(one.id, one.head, one.bucket, one.made, one.bucket is Bucket.PENDING and self._steps(one))
            for one in reversed(self.chain)
            if one.made <= listed
        ]

    def _steps(self, one: _Chained) -> bool:
        return one.began is not None and bool(self.stepping & self._files(one.head))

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


def made_once(directory: Path, name: str, make: Callable[[Path], object]) -> tuple[Remote, Path]:
    """The forge's repository and the dispatcher's checkout in `directory`, a case's own, as `make` leaves them.

    `make` is given a directory beside that one, in the worker's own, and
    runs once for each `name`: it starts the processes, and the copy that each
    case works in starts none. What `git` and `jj` write finds the rest by
    relative paths, but for two things. The `origin` of a clone is written
    anew in the copy. The configuration that `jj` keeps for each repository is
    under `CONFIG` in the same directory, so it is copied with the repository
    that names it, and `jj` makes it the copy's own as it first runs there.
    """
    kept = directory.parent / f'made-{name}'
    if not kept.is_dir():
        kept.mkdir()
        try:
            with pytest.MonkeyPatch.context() as making:
                making.setenv('XDG_CONFIG_HOME', str(kept / CONFIG))
                _ = make(kept)
        except BaseException:
            shutil.rmtree(kept)
            raise
    _ = shutil.copytree(kept, directory, symlinks=True, dirs_exist_ok=True)
    for config in directory.glob('*/.git/config'):
        _ = config.write_text(re.sub(r'(?m)^\turl = .*$', f'\turl = {directory / BARE}', config.read_text()))
    return Remote(directory / BARE, directory / 'other'), directory / CHECKOUT


def alone(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have `git` and `jj` read no configuration but the one this sets, and write none outside `home`, for the case."""
    for name in [name for name in os.environ if name.startswith(('GIT_', 'JJ_'))]:
        monkeypatch.delenv(name)
    environment = {
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
        'HOME': str(home),
        'XDG_CONFIG_HOME': str(home / CONFIG),
        'JJ_CONFIG': os.devnull,
        'JJ_USER': 'merge probe',
        'JJ_EMAIL': 'probe@example.invalid',
    }
    for role in ('AUTHOR', 'COMMITTER'):
        environment |= {f'GIT_{role}_NAME': 'merge probe', f'GIT_{role}_EMAIL': 'probe@example.invalid'}
    for name, value in environment.items():
        monkeypatch.setenv(name, value)


def repositories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Remote, Path]:
    """The forge's repository with one commit on `main`, and the dispatcher's checkout of it, which `jj` colocates."""
    alone(tmp_path, monkeypatch)
    return plain(tmp_path)


def plain(directory: Path) -> tuple[Remote, Path]:
    """What `repositories` gives, for a `make` of `made_once`, which runs with the configuration of its case."""
    return made_once(directory, 'plain', _plain)


def _plain(directory: Path) -> None:
    bare, other = directory / BARE, directory / 'other'
    _ = run(directory, 'git', 'init', '-q', '--bare', '-b', 'main', str(bare))
    _ = run(directory, 'git', 'clone', '-q', str(bare), str(other))
    for path in ('base.txt', 'shared.txt'):
        _ = (other / path).write_text(f'{path} at the base\n')
    _ = run(other, 'git', 'add', '-A')
    _ = run(other, 'git', 'commit', '-q', '-m', 'the base')
    _ = run(other, 'git', 'push', '-q', 'origin', 'HEAD:main')
    _ = cloned(Remote(bare, other), CHECKOUT)


def cloned(remote: Remote, name: str) -> Path:
    """A checkout of the forge's repository on another machine, which shares nothing with the first."""
    checkout = remote.bare.parent / name
    _ = run(remote.bare.parent, 'jj', 'git', 'clone', '--colocate', str(remote.bare), str(checkout))
    (checkout / '.claude' / 'workspaces').mkdir(parents=True)
    return checkout


@dataclass
class Member:
    """A pull request ready to land: its issue, its number, its branch, and the head its review read."""

    issue: int
    number: int
    branch: str
    reviewed: str


@dataclass
class World:
    """The forge, the dispatcher's checkout, and the members."""

    checkout: Path
    forge: RemoteForge
    built: Products
    members: dict[str, Member] = field(default_factory=dict[str, Member])

    @classmethod
    def made(cls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
        remote, checkout = repositories(tmp_path, monkeypatch)
        forge = RemoteForge(remote=remote)
        return cls(checkout, forge, Products(tmp_path / 'dispatch'))

    def add(
        self,
        name: str,
        files: dict[str, str] | None = None,
        on: str = 'main@origin',
        *,
        closes: bool = True,
        refs: int | None = None,
    ) -> None:
        """A reviewed pull request that adds `<name>.txt` and `files`, in one commit on `on`, under a claim.

        Its description closes its issue, or refers to it, and refers to `refs` too.
        """
        index = len(self.members)
        issue, number, branch, workspace = 900 + index, 4900 + index, f'the-{name}', f'b-{name}'
        place = self.place(name)
        _ = run(self.checkout, 'jj', 'workspace', 'add', '-r', on, str(place))
        self.members[name] = Member(issue, number, branch, '')
        for path, text in ({f'{name}.txt': f'the work of {name}\n'} | (files or {})).items():
            (place / path).parent.mkdir(parents=True, exist_ok=True)
            _ = (place / path).write_text(text)
        _ = run(place, 'jj', 'commit', '-m', f'the work of {name}')
        _ = run(place, 'jj', 'git', 'push', '--named', f'{branch}=@-')

        self.forge.add(issue, 'area/ops', 'kind/task')
        front = f'issue: {issue}\ndone: It lands.\nworkspace: {workspace}\n'
        self.claim(
            issue, f'{front}role: builder\nowned: [{name}.txt]\ncloses: {str(closes).lower()}\nbranch: {branch}\n'
        )
        line = f'{"Closes" if closes else "Refs"} Aetf/kluster-ops#{issue}'
        body = BODY.format(line=line if refs is None else f'{line}\nRefs Aetf/kluster-ops#{refs}')
        self.forge.requests[number] = PullRequest(number, f'the {name}', body, 'OPEN', branch, '', '', ())
        self.review(name)
        self.claim(issue, f'{front}role: review\nowned: []\npr: {number}\n')

    def place(self, name: str) -> Path:
        """The member's workspace."""
        return self.checkout / '.claude' / 'workspaces' / f'b-{name}'

    def build(self, name: str, files: dict[str, str], on: str) -> None:
        """Commit `files` on `on` in the member's workspace, and have its bookmark name that commit."""
        place = self.place(name)
        _ = run(place, 'jj', 'workspace', 'update-stale')
        _ = run(place, 'jj', 'new', on, '-m', f'the work of {name}')
        for path, text in files.items():
            _ = (place / path).write_text(text)
        _ = run(place, 'jj', 'bookmark', 'set', '--allow-backwards', self.members[name].branch, '-r', '@')
        _ = run(place, 'jj', 'new')

    def push(self, name: str) -> None:
        _ = run(self.checkout, 'jj', 'git', 'push', '--bookmark', self.members[name].branch)

    def review(self, name: str) -> None:
        """A review reads the member's branch as the forge has it."""
        member = self.members[name]
        member.reviewed = self.head(name)
        review = Comment(f'## Review\n\nReviewed head: `{member.reviewed}`.\n\n**Verdict: approve.**', mine=True)
        held = self.forge.requests[member.number]
        self.forge.requests[member.number] = replace(held, comments=(*held.comments, review))

    def becomes(self, name: str, **change: Any) -> None:
        """The member's pull request, changed on the forge."""
        number = self.members[name].number
        self.forge.requests[number] = replace(self.forge.requests[number], **change)

    def claim(self, issue: int, front: str) -> None:
        path = self.checkout.parent / 'brief.md'
        _ = path.write_text(f'---\n{front}---\n')
        dispatch = claim.Dispatch(brief.read(path.read_bytes()), SESSION)
        _ = claim.claim(self.forge, dispatch, issue)

    def queue(
        self,
        *names: str,
        word: str | None = None,
        past: Sequence[str] = (),
        step: str | None = None,
        remains: str | None = None,
    ) -> None:
        for name in names:
            member = self.members[name]
            asked = Asked.of(member.number, member.reviewed, remains=remains, operator_word=word, past=past, step=step)
            merge.queue(self.forge, Jj(self.checkout), asked, SESSION)

    def withdraw(self, name: str) -> None:
        self.forge.unlabel_pull(self.members[name].number, 'merge-ready')

    def land(self, repository: Jj | None = None, session: str = SESSION, *, asked: str | None = None) -> dict[str, str]:
        """Land the queue, and stay for the member `asked`; why each member that did not land did not, by its name."""
        pull = self.members[asked].number if asked is not None else None
        checkout = repository or Jj(self.checkout)
        wait = self.forge.clock.wait()
        # Its `main` holds none of the modules a landing judges by.
        out = train.land(self.forge, checkout, session, pull=pull, wait=wait, built=self.built, rules={})
        return {name: out[member.number] for name, member in self.members.items() if member.number in out}

    def elsewhere(self, name: str = 'elsewhere') -> Path:
        """A checkout on another machine, which has none of the members' workspaces."""
        assert self.forge.remote is not None
        return cloned(self.forge.remote, name)

    def head(self, name: str) -> str:
        return self.forge.pull_request(self.members[name].number).head

    def queued(self) -> list[str]:
        return [name for name, member in self.members.items() if member.number in self.forge.queue]

    def git(self, *args: str) -> str:
        """What git says in the forge's own repository."""
        assert self.forge.remote is not None
        return run(self.forge.remote.bare, 'git', *args).strip()

    def moves(self) -> int:
        """How many times a lander moved `main`."""
        return len(self.forge.moves.get('main', []))

    def pushes(self, name: str) -> int:
        """How many heads the member's branch has had on the forge, the one its builder pushed among them."""
        return len(self.forge.moves[self.members[name].branch])

    def main(self) -> list[str]:
        """The members whose work is on `main`, the first to land first, each by the one commit that adds its file."""
        landed = self.git('log', '--reverse', '--format=', '--name-only', '--diff-filter=A', 'main').split()
        return [path.removesuffix('.txt') for path in landed if path.removesuffix('.txt') in self.members]

    def ended(self, *names: str, elsewhere: bool = False) -> None:
        """Each member merged, with its dispatch ended and its workspace gone, and every other one is open and live."""
        assert sorted(self.main()) == sorted(names)
        for name, member in self.members.items():
            live = record.dispatches(member.issue, self.forge.comments(member.issue))
            state, issue = self.forge.requests[member.number].state, self.forge.issue(member.issue)
            merged = name in names
            assert (state, bool(live), issue.open) == (('MERGED', False, False) if merged else (state, True, True)), (
                name
            )
            assert self.place(name).exists() is (elsewhere or not merged)
        assert not set(names) & set(self.queued())

    def answers(self, name: str) -> list[str]:
        """The comments that left the member out of the queue."""
        comments = self.forge.comments(self.members[name].issue)
        return [c.body for c in comments if c.body.startswith('**Left out of the queue**')]

    def end_record(self, name: str) -> record.Record:
        issue = self.members[name].issue
        records = [record.parse(issue, comment) for comment in self.forge.comments(issue)]
        [ended] = [read for read in records if read is not None and read.event is record.Event.END]
        return ended
