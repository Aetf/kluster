"""`dispatch merge --land`: what waits in the queue at `main` lands, whoever queued it, and each dispatch ends.

The queue is `forge.QUEUE` on a pull request, and what a member of it lands by
is its ready record (`ready`), which names commits. `land` goes round until
nothing in the queue can move (`_Lander.round`), and each round reads it whole
from the forge:

1.  It closes out what has merged and carries the label still, whoever landed
    it, and leaves out what its record no longer covers (`merge.check`).
2.  It takes the train that stands on `main`'s tip already, or builds one: the
    members whose own runs were green, from the front of the queue, each
    rebased onto the one below it. A member none of whose runs says anything is
    given one, on `main` alone.
3.  It pushes them, waits for the checks of the train's top, whose tree holds
    every member, and moves `main` to it: by a fast-forward, which the
    protection of `main` takes only to a commit whose required checks passed
    (github.md §3).

**What lands was built here, from the records as they stand.** No commit is
taken because it is on a branch: each is made again from the reviewed ones
(`merge.Repository.rebuild`), and right before `main` moves each member is
read again. The same commits on the same `main` come out with the same ids,
so a train that stands is recognized by building it, whoever pushed it: a
lander that died is taken up, and two landers on two machines watch one run
where each would have started its own. Nothing else rests on that. Two that
read the queue at different moments build different trains; a push names the
commit each branch had and lands whole or not at all, so one of them goes
round again, and what each may move `main` to is the same in either case.

**A lander that stops leaves nothing to undo.** The branches of a train stand
on one another until somebody lands next, and the label says what waits. So
there is no handler here, and no state but the forge's, save two things a
round tells the next: what a red top was made of, and what landed.

**After a red top** the front member lands by itself before another train is
built, and each other gets a run of its own on `main`. One that is red by
itself is left out; so of two that are green apart and red together, the
second is, once `main` holds the first.

A call the forge fails starts the round again, since each of its writes is
skipped where it is made. One that goes on failing for a single pull request
(`_for_one`) leaves that one in the queue, and the landing goes on without it.
No wait is for longer than `Wait` says, and the one for a run counts from the
forge's own times, so a command that is stopped and started does not wait anew.
"""

from __future__ import annotations

import enum
import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import wraps
from typing import Concatenate, Protocol

from . import products, ready
from .claim import Precondition
from .forge import MAIN, MERGED, QUEUE, Bucket, Check, ForgeError, PullRequest, Run, Wait
from .merge import MergeForge, Repository, check, close_out, closing_as_described
from .prcheck import Dispatched, PullUnreadable, dispatched
from .ready import Ready
from .record import RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: The most pull requests one train holds: what a person can read of one
#: deploy, and what one red top sends back.
TRAIN = 8

#: The name of a stack preview's check: preview.yml's `preview` job, a matrix
#: over the stacks a change touches, reports `preview (<stack>)` for each, or
#: `preview` alone where no stack is touched and the job is skipped whole.
PREVIEW = re.compile(r'preview(?: \(.+\))?')
#: The workflows whose runs a landing reads: the required contexts are jobs of theirs, and so are the previews.
JUDGING = frozenset({'checks', 'preview'})


class Stopped(Exception):
    """A landing ended with something in the queue that it could not move, or a close-out that is still owed."""


def _refused(branch: str, why: ForgeError) -> bool:
    """Whether git says in `why` that `branch` is what kept a push of several from being made.

    It gives each of them as rejected, and says of the others that the push was atomic.
    """
    return (
        re.search(rf'(?m)^ ! \[[a-z ]+\] +\S+ -> (?:refs/heads/)?{re.escape(branch)} \((?!atomic )', str(why))
        is not None
    )


class LandForge(MergeForge, Protocol):
    """The forge, with what landing the queue takes."""

    def checks(self, number: int) -> list[Check]:
        """Every check reported at the pull request's head, required or not; empty while none is."""
        ...

    def required_checks(self, number: int) -> list[Check]:
        """Every check the protection of `forge.MAIN` requires, at the pull request's head: pending while not reported."""
        ...

    def runs(self, head: str) -> list[Run]:
        """The workflow runs at `head` that a pull request started."""
        ...

    def cancel(self, run: int) -> None:
        """Ask for a run to be cancelled."""
        ...

    def rerun(self, run: int) -> None:
        """Ask for a run that has ended to be run again, at the same head."""
        ...

    def main(self) -> str:
        """The full SHA of `forge.MAIN`'s tip."""
        ...

    def fast_forward(self, commit: str) -> None:
        """Move `forge.MAIN` to `commit`, never by force: a `ForgeError` where its protection or its tip refuses it."""
        ...


class Verdict(enum.Enum):
    """What the runs at a head say of it."""

    GREEN = enum.auto()
    RED = enum.auto()
    #: They are under way, or not reported yet.
    PENDING = enum.auto()
    #: Nothing, and none is under way: one was cancelled.
    SILENT = enum.auto()
    #: They have been under way, or not reported, for longer than a run takes.
    LATE = enum.auto()


@dataclass(frozen=True)
class _Judged:
    verdict: Verdict
    #: Each check that failed and nothing goes past, by its name and its run.
    red: tuple[str, ...] = ()


#: What is taken of a member that stands on others' commits, where a lander put it once its own run was green.
_PLACED = _Judged(Verdict.GREEN)


@dataclass(frozen=True, eq=False)
class _Member:
    """An open pull request of the queue that may land by its record."""

    pull: PullRequest
    dispatch: Dispatched
    stands: Ready
    #: Its own commits as they were reviewed, the lowest first.
    own: tuple[str, ...]
    #: What they stand on at its head.
    on: str
    #: The pull request it is built on, while that one is open.
    lower: int | None

    @property
    def number(self) -> int:
        return self.pull.number

    @property
    def head(self) -> str:
        return self.pull.head

    @property
    def past(self) -> frozenset[str]:
        """The previews its record goes past, which would stop every other member of a train: it lands by itself."""
        return self.stands.word.past if self.stands.word is not None else frozenset()


def _numbers(numbers: Collection[int]) -> str:
    return ', '.join(f'#{number}' for number in numbers)


def _named(checks: Sequence[Check]) -> tuple[str, ...]:
    return tuple(c.name + (f' ({c.link})' if c.link else '') for c in checks)


def _red_previews(checks: Sequence[Check]) -> list[Check]:
    return [c for c in checks if PREVIEW.fullmatch(c.name) and c.bucket is Bucket.FAIL]


class _About(ForgeError):
    """A call that failed for one pull request of the queue, which the others need not wait for."""

    def __init__(self, number: int, why: ForgeError) -> None:
        super().__init__(f'#{number}: {why}')
        self.number = number
        self.why = why


def _for_one[One: int | PullRequest | _Member, **P, R](
    step: Callable[Concatenate[_Lander, One, P], R],
) -> Callable[Concatenate[_Lander, One, P], R]:
    """Have a call that fails in `step` name the pull request that `step` is given.

    Every step of a landing that is for one pull request is a method that
    takes it first, under this. So what fails outside of one is a call for the
    queue, for `main` or for several at once, which nothing can go on without,
    but for a push that git says one branch kept from being made (`_push`).
    """

    @wraps(step)
    def named(lander: _Lander, one: One, /, *args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return step(lander, one, *args, **kwargs)
        except _About:
            raise
        except ForgeError as exc:
            raise _About(one if isinstance(one, int) else one.number, exc) from exc

    return named


@dataclass
class _Lander:
    """One run of `land`."""

    forge: LandForge
    repository: Repository
    #: The dispatcher session that lands, which the `end` records name.
    session: str
    wait: Wait
    built: products.Products
    #: The commit of `main` this round builds on.
    main: str = ''
    #: The front of a train whose top was red, until it has landed or is left out.
    first: int | None = None
    #: The members of such a train that have had no run of their own since.
    apart: set[int] = field(default_factory=set[int])
    #: What `main` was moved to for each member, by this run.
    landed: dict[int, str] = field(default_factory=dict[int, str])
    #: Why each pull request that this run left out was, or stays in the queue for another it is built on.
    out: dict[int, str] = field(default_factory=dict[int, str])
    #: What the last round could not do for a pull request, which another try may.
    owed: dict[int, str] = field(default_factory=dict[int, str])
    #: The pull requests this run goes on without, each with what went on failing for it.
    aside: dict[int, str] = field(default_factory=dict[int, str])
    #: Since when calls have been failing, with no round ended and no reading of a wait answered between them.
    failing: datetime | None = None
    #: The runs this run asked to be cancelled.
    cancelled: set[int] = field(default_factory=set[int])
    #: When this run first saw each head, for one whose push the forge does not list.
    seen: dict[str, datetime] = field(default_factory=dict[str, datetime])

    def land(self) -> None:
        """Go round until nothing in the queue can move, a round the forge fails run again for as long as `Wait.head`.

        What goes on failing for one pull request alone is then gone on
        without, and what fails otherwise is `Stopped`.
        """
        while True:
            try:
                again = self.round()
                self.failing = None
            except ForgeError as exc:
                self.failing = self.failing or self.wait.now()
                if self.wait.now() - self.failing >= timedelta(seconds=self.wait.head):
                    if isinstance(exc, _About):
                        self._set_aside(exc.number, str(exc.why))
                        self.failing = None
                        continue
                    raise Stopped(f'{exc}. What waits is still queued, and `dispatch merge --land` goes on') from exc
                log.warning('the round failed, going round again: %s', exc)
                self.wait.sleep(self.wait.poll)
                continue
            if not again:
                break
        if self.owed:
            raise Stopped('. '.join(f'#{number}: {why}' for number, why in self.owed.items()))

    def round(self) -> bool:
        """One round, from the reading of the queue; whether another may move what this one did not."""
        queued = self.forge.queued()
        self.owed = {number: self.aside[number] for number in queued if number in self.aside}
        members = self._queue([number for number in queued if number not in self.aside])
        judged = {m.number: self._judge(m, m.head, m.past) for m in members if self._own_position(m, members)}
        self.apart -= judged.keys()
        for member in list(members):
            verdict = judged.get(member.number, _PLACED)
            if verdict.verdict is Verdict.RED:
                members.remove(member)
                self._leave_out(member, f'Its own run at {member.head} failed: {", ".join(verdict.red)}.')
        late = {number for number, verdict in judged.items() if verdict.verdict is Verdict.LATE}
        if self.first not in {m.number for m in members} - late:
            self.first = None
        train = self._standing(members) if self.first is None else {}
        if any(commit != m.head for m, commit in train.items()):
            top = list(train)[-1]
            if self._judge(top, top.head).verdict is Verdict.PENDING:
                log.info(
                    'waiting for the checks of another lander at the head of #%d, built otherwise than here', top.number
                )
                self.wait.sleep(self.wait.poll)
                return True
            train = {}
        train = train or self._train(members, judged)
        alone = self._alone([m for m in members if m not in train], judged)
        if not self._push({**train, **alone}):
            return True
        for member, commit in alone.items():
            self._run_again(member, commit)
        if train:
            self._land(train)
            return True
        waiting = alone | {m: m.head for m in members if judged.get(m.number, _PLACED).verdict is Verdict.PENDING}
        if not waiting:
            for member in members:
                if member.lower is not None:
                    self.out[member.number] = (
                        f'it stays in the queue, and waits for #{member.lower}, which it is built on'
                    )
                    log.info('#%d: %s', member.number, self.out[member.number])
            # The front of a red train that could not go by itself is out of the way of the others now.
            return self.first is not None
        log.info('waiting for the own runs of %s', _numbers([m.number for m in waiting]))
        while all(self._judge(m, head, m.past).verdict is Verdict.PENDING for m, head in waiting.items()):
            self.failing = None
            self.wait.sleep(self.wait.poll)
        return True

    # -- the queue -------------------------------------------------------------

    def _queue(self, numbers: Sequence[int]) -> list[_Member]:
        """Those of `numbers` that wait to land, in that order, once `main` is fetched.

        One that merged is closed out, and one that cannot land is left out.
        """
        pulls = [self._pull(number) for number in numbers]
        if any(pull.state != MERGED for pull in pulls):
            self.repository.fetch()
            self.main = self.repository.main()
            pulls = [self._settled(pull) for pull in pulls]
        for pull in pulls:
            if pull.state == MERGED:
                self._close(pull)
        members: list[_Member] = []
        for pull in pulls:
            if pull.state == MERGED:
                continue
            try:
                member = self._member(pull)
            except RecordUnreadable as exc:
                self.owed[pull.number] = f'it stays in the queue, since a record of its issue does not read: {exc}'
                continue
            if member is not None:
                members.append(member)
        return members

    @_for_one
    def _pull(self, number: int) -> PullRequest:
        return self.forge.pull_request(number)

    @_for_one
    def _settled(self, pull: PullRequest) -> PullRequest:
        """`pull`, once the forge reads it as merged where `main` holds its head."""
        if pull.state != 'OPEN' or pull.into != MAIN:
            return pull
        self.repository.have(pull.head)
        if not self.repository.contains(self.main, pull.head):
            return pull
        self.landed[pull.number] = pull.head
        log.info('waiting for the forge to read #%d as merged (usually seconds)', pull.number)
        seen = [pull]

        def settled() -> bool:
            seen.append(self.forge.pull_request(pull.number))
            return seen[-1].state == MERGED or seen[-1].head != pull.head

        self._until(pull.number, f'the forge to read #{pull.number} as merged', settled)
        self.repository.have(seen[-1].head)
        return seen[-1]

    @_for_one
    def _member(self, pull: PullRequest) -> _Member | None:
        """`pull` as a member of the queue; None where it is not one any longer, and is left out, or has landed."""
        number = pull.number
        try:
            dispatch = self._dispatch(pull)
        except PullUnreadable as exc:
            log.warning('taking `%s` off #%d, which nothing on the ledger speaks for: %s', QUEUE, number, exc)
            self.out[number] = str(exc)
            self.forge.unlabel_pull(number, QUEUE)
            return None
        issue = dispatch.issue.number
        landed = self.landed.pop(number, None)
        if landed is not None:
            newer = (
                f'Its reviewed change landed on `main` as {landed}. It stays open at {pull.head}, pushed as '
                '`main` moved, and the commits after the reviewed ones have not landed.'
            )
            self._answer(pull, issue, newer)
            return None
        stands = ready.latest(issue, self.forge.comments(issue), number)
        if stands is None:
            self._answer(pull, issue, f'No ready record of it stands on #{issue}.')
            return None
        self.repository.have(stands.head)
        refusals = check(self.forge, self.repository, pull, dispatch, stands)
        why = '\n'.join(f'- {refusal}' for refusal in refusals)
        if any(refusal.precondition in {Precondition.HEAD, Precondition.CLOSED} for refusal in refusals):
            self._answer(pull, issue, why)
            return None
        on = self.repository.base(stands.head, stands.start, pull.head)
        assert on is not None, '`check` refuses a head that is no rebase of the reviewed one'
        on_open = stands.on if stands.on is not None and self.forge.pull_request(stands.on).state != MERGED else None
        member = _Member(
            pull=pull,
            dispatch=dispatch,
            stands=stands,
            own=tuple(self.repository.own(stands.head, stands.start)),
            on=on,
            lower=on_open,
        )
        if refusals:
            self._leave_out(member, why)
            return None
        return member

    def _dispatch(self, pull: PullRequest) -> Dispatched:
        """The dispatch that opened the open `pull`: a live one, or else the ended one whose issue is to be answered on."""
        try:
            return dispatched(self.forge, pull)
        except (PullUnreadable, RecordUnreadable):
            return dispatched(self.forge, pull, ended=True)

    def _set_aside(self, number: int, why: str) -> None:
        """Have the rounds from here on go without pull request `number`, which keeps its place in the queue."""
        log.warning('going on without #%d: %s', number, why)
        self.aside[number] = f'it stays in the queue, and this landing went on without it: {why}'

    def _until(self, number: int, what: str, done: Callable[[], bool]) -> None:
        """Read `done` until it holds; where the forge does not come to it within `Wait.head`, go on without `number`."""
        deadline = self.wait.now() + timedelta(seconds=self.wait.head)
        while not done():
            if self.wait.now() >= deadline:
                ran_out = f'the wait for {what} ran out'
                self._set_aside(number, ran_out)
                raise ForgeError(ran_out)
            self.wait.sleep(self.wait.poll)

    @_for_one
    def _leave_out(self, member: _Member, why: str) -> None:
        """Leave `member` out, its branch back at its reviewed head where other pull requests' commits are under it."""
        if not self._own_position(member):
            self.repository.push({member.pull.branch: (member.head, member.stands.head)})
        self._answer(member.pull, member.dispatch.issue.number, why)

    @_for_one
    def _answer(self, pull: PullRequest, issue: int, why: str) -> None:
        """Say on `issue` why `pull` leaves the queue, once for each ready record, and take the label off last."""
        log.warning('#%d is left out: %s', pull.number, why)
        self.out[pull.number] = why
        if not ready.answered(issue, self.forge.comments(issue), pull.number):
            self.forge.comment(issue, ready.left_out(pull.number, why))
        self.forge.unlabel_pull(pull.number, QUEUE)

    # -- the train -------------------------------------------------------------

    @_for_one
    def _own_position(self, member: _Member, members: Sequence[_Member] = ()) -> bool:
        """Whether what ran at the member's head was a run of its own.

        Nothing stands under its commits but `main`, or what it was reviewed
        on, and it is not the bottom one of a train that a lander put under
        another of `members`, whose run was cancelled for the top's.
        """
        if member.head == member.stands.head:
            return True
        return member.head not in {m.on for m in members} and self.repository.contains(self.main, member.on)

    @_for_one
    def _rebuild(self, member: _Member, onto: str) -> str | None:
        return self.repository.rebuild(member.own, onto)

    def _standing(self, members: Sequence[_Member]) -> dict[_Member, str]:
        """The longest train of `members` that stands on the tip of `main`, each as it is built here; empty for none.

        One that is built on another stands in it above that one alone.
        """

        def above(commit: str, under: frozenset[int]) -> list[_Member]:
            stacked = [
                [m, *above(m.head, under | {m.number})]
                for m in members
                if m.on == commit and (m.lower is None or m.lower in under)
            ]
            return max(stacked, key=len) if stacked else []

        chain = above(self.main, frozenset())
        train: dict[_Member, str] = {}
        for member in chain if len(chain) > 1 else []:
            train[member] = self._rebuild(member, list(train.values())[-1] if train else self.main) or ''
        return train

    def _train(self, members: Sequence[_Member], judged: Mapping[int, _Judged]) -> dict[_Member, str]:
        """The next train, the bottom member first, each with the commit it is built as; empty where none can go.

        A member that stands on others' commits was green before it was put
        there. One that conflicts with a member below it, which may not land,
        keeps its place, and is judged against `main` alone.
        """
        train: dict[_Member, str] = {}
        for member in members:
            if self.first not in (None, member.number):
                continue
            green = judged.get(member.number, _PLACED).verdict is Verdict.GREEN and member.number not in self.apart
            under = {m.number: m.stands.head for m in train}
            if member.lower is not None and under.get(member.lower) != member.stands.start:
                log.info('#%d waits for #%d, which it is built on', member.number, member.lower)
            elif self.first is None and not green:
                log.info('the train goes without #%d, whose own run is not green', member.number)
            elif train and member.past:
                break
            else:
                commit = self._rebuild(member, list(train.values())[-1] if train else self.main)
                if commit is not None:
                    train[member] = commit
                else:
                    log.info('#%d conflicts with %s', member.number, _numbers(under) or 'main')
                if member.past or len(train) == TRAIN:
                    break
        return train

    def _alone(self, members: Sequence[_Member], judged: Mapping[int, _Judged]) -> dict[_Member, str]:
        """Each of `members` that has to have a run of its own, with the commit to run at; one that conflicts is left out."""
        alone: dict[_Member, str] = {}
        for member in members:
            verdict = judged.get(member.number, _PLACED).verdict
            if member.lower is not None:
                # It is judged on that one until it has landed.
                if verdict is Verdict.SILENT:
                    alone[member] = member.head
                continue
            commit = self._rebuild(member, self.main)
            if commit is None:
                self._leave_out(
                    member,
                    f'It conflicts with `main` at {self.main}: it goes back to the agent that opened it as a fix cycle '
                    '(dispatch.md §2 rule 4).',
                )
            elif member.number in self.apart or verdict is Verdict.SILENT:
                alone[member] = commit
            elif verdict is Verdict.LATE:
                if commit != member.head:
                    alone[member] = commit
                else:
                    self.owed[member.number] = (
                        f'its checks at {commit} have been under way, or were not reported, for longer than a run '
                        'takes: run them again on the forge, or close it and reopen it'
                    )
        return alone

    def _push(self, placed: Mapping[_Member, str]) -> bool:
        """Have the forge hold each member's branch at the commit beside it; False where somebody else moved one first."""
        moving = {m: commit for m, commit in placed.items() if commit != m.head}
        if not moving:
            return True
        log.info('pushing %s', _numbers([m.number for m in moving]))
        try:
            self.repository.push({m.pull.branch: (m.head, commit) for m, commit in moving.items()})
        except ForgeError as exc:
            if all(self._pull(m.number).head == m.head for m in moving):
                refused = [m for m in moving if _refused(m.pull.branch, exc)]
                if refused and (len(refused) < len(moving) or len(moving) == 1):
                    raise _About(refused[0].number, exc) from exc
                raise
            log.info('a branch was moved meanwhile, so nothing was pushed: %s', exc)
            return False
        for member, commit in moving.items():
            self._reported(member, commit)
        return True

    @_for_one
    def _reported(self, member: _Member, commit: str) -> None:
        """Wait until the forge reports `commit`, which was pushed, as the member's head."""
        self._until(
            member.number,
            f'the forge to report {commit} as its head',
            lambda: self.forge.pull_request(member.number).head == commit,
        )

    # -- the checks ------------------------------------------------------------

    @_for_one
    def _judge(self, member: _Member, head: str, past: Collection[str] = ()) -> _Judged:
        """What the runs at `head`, which is `member`'s on the forge, say; a red preview that `past` names is not red.

        A run with a job that was cancelled says nothing, whatever it ends in:
        `checks` is reported once every job it needs has ended. preview.yml
        reports a preview on every pull request, the skipped job included, so
        a head that reports none yet is waited on.
        """
        checks = self.forge.checks(member.number)
        runs = self._runs(head)
        if any(c.bucket is Bucket.CANCEL and c.workflow in JUDGING for c in checks):
            if all(run.bucket is not Bucket.PENDING for run in runs):
                return _Judged(Verdict.SILENT)
        else:
            required = self.forge.required_checks(member.number)
            previews = [c for c in checks if PREVIEW.fullmatch(c.name)]
            red = [c for c in required if c.bucket is Bucket.FAIL]
            red += [c for c in _red_previews(previews) if c.name not in past]
            if red:
                return _Judged(Verdict.RED, _named(red))
            if previews and all(c.bucket is not Bucket.PENDING for c in (*required, *previews)):
                return _Judged(Verdict.GREEN)
        started = [run.started for run in runs]
        started += [update.at for update in self.forge.updates(member.pull.branch) if update.after == head]
        since = max(started, default=self.seen.setdefault(head, self.wait.now()))
        late = self.wait.now() - since >= timedelta(seconds=self.wait.round)
        return _Judged(Verdict.LATE if late else Verdict.PENDING)

    def _runs(self, head: str) -> list[Run]:
        return [run for run in self.forge.runs(head) if run.name in JUDGING]

    @_for_one
    def _run_again(self, member: _Member, head: str) -> None:
        """Run again what was cancelled at `head`, where nothing there says anything and none is under way."""
        if self._judge(member, head).verdict is not Verdict.SILENT:
            return
        log.info('running the cancelled checks of #%d again at %s', member.number, head[:12])
        for run in self._runs(head):
            if run.bucket not in {Bucket.PASS, Bucket.SKIPPING}:
                self.forge.rerun(run.id)
        self._until(
            member.number,
            'its checks to start again',
            lambda: self._judge(member, head).verdict is not Verdict.SILENT,
        )

    def _thin(self, below: Collection[str]) -> None:
        """Cancel what still runs at the heads `below`, whose checks the train's top stands for."""
        try:
            for run in (run for head in below for run in self._runs(head)):
                if run.bucket is Bucket.PENDING and run.id not in self.cancelled:
                    self.cancelled.add(run.id)
                    self.forge.cancel(run.id)
        except ForgeError as exc:
            log.warning('a run below the top goes on, which costs its runners alone: %s', exc)

    # -- the landing -----------------------------------------------------------

    def _land(self, train: Mapping[_Member, str]) -> None:
        """Move `main` to the train's top once its checks pass; the next round reads what came of it, whatever that is."""
        *below, top = train
        commit, numbers = train[top], [m.number for m in train]
        past = () if below else top.past
        self._run_again(top, commit)
        log.info(
            'waiting for the checks at %s, the head of #%d, which stand for %s (usually ten to twenty minutes)',
            commit[:12],
            top.number,
            _numbers(numbers),
        )
        while (judged := self._judge(top, commit, past)).verdict is Verdict.PENDING:
            self.failing = None
            self._thin([train[m] for m in below])
            self.wait.sleep(self.wait.poll)
        if judged.verdict is not Verdict.GREEN:
            log.warning('#%d is %s at %s: %s', top.number, judged.verdict.name, commit, ', '.join(judged.red))
            if below and judged.verdict is not Verdict.SILENT:
                self.first = numbers[0]
                self.apart |= set(numbers)
            return
        onto = self.main
        now = {m.number: m for m in self._queue([n for n in self.forge.queued() if n in numbers])}
        stands = all(
            n in now and (now[n].head, now[n].stands) == (train[m], m.stands)
            for m, n in zip(train, numbers, strict=True)
        )
        if not stands or self.main != onto:
            log.info('main, or a member of the train, moved in the wait')
            return
        log.info('moving main to %s, the head of #%d, which lands %s', commit, top.number, _numbers(numbers))
        try:
            self.forge.fast_forward(commit)
        except ForgeError as exc:
            if self.forge.main() == onto:
                raise
            log.info('main moved first: %s', exc)
            return
        self.landed |= {m.number: head for m, head in train.items()}

    def _close(self, pull: PullRequest) -> None:
        """Close out the merged `pull`, its label last; what stops it is said at the end, and stops no landing."""
        number = pull.number
        try:
            dispatch = closing_as_described(pull, dispatched(self.forge, pull, ended=True))
            issue = dispatch.issue.number
            stands = ready.latest(issue, self.forge.comments(issue), number)
            if stands is None or stands.session not in dispatch.holders:
                self.owed[number] = (
                    f'it is merged, and no ready record on #{issue} says how to close it out: '
                    f'`dispatch merge {number} {pull.head} --queue`, from the session that held its dispatch, posts one'
                )
                return
            waiver = None
            if stands.word is not None:
                went_past = [c for c in _red_previews(self.forge.checks(number)) if c.name in stands.word.past]
                waiver = Waiver(quote=stands.word.quote, passed=_named(went_past)) if went_past else None
            close_out(self.forge, self.repository, pull, dispatch.front, self.session, stands, waiver, built=self.built)
            self.forge.unlabel_pull(number, QUEUE)
        except (ForgeError, OSError, PullUnreadable, RecordUnreadable) as exc:
            if number not in self.forge.queued():
                log.info('#%d was closed out by another landing meanwhile', number)
                return
            self.owed[number] = f'it is merged, and its close-out stopped: {exc}'
            return
        log.info('#%d is merged, and its dispatch ended', number)


def land(
    forge: LandForge,
    repository: Repository,
    session: str,
    *,
    wait: Wait | None = None,
    built: products.Products,
) -> dict[int, str]:
    """Land what is in the queue, and close out what of it has merged; each pull request that did not land, with why.

    One landing runs at a time on a machine. `built` is where a close-out
    finds the directory of each dispatch it ends. Raises `Stopped` where the
    queue still holds what this could not move, or a close-out is owed.
    """
    with repository.alone():
        lander = _Lander(forge, repository, session, wait or Wait(), built)
        lander.land()
    return {number: why for number, why in lander.out.items() if number not in lander.landed}
